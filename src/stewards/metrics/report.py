"""The monthly KPI report: Markdown, a CSV row and a Slack message.

   python -m stewards.metrics.report [--period YYYY-MM-DD] [--dry-run]

Reads only the snapshot store (what `python -m stewards.metrics` captured), so it
can be rerun for any past month and always gives the same figures.
Needs `ADMIN_API_BASE_URL`, `ADMIN_API_TOKEN`, and `SLACK_WEBHOOK_URL` unless
`--dry-run`. `DASHBOARD_URL` is optional.
"""

from __future__ import annotations

import argparse
import csv
import io
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

import httpx

from stewards.alerts import slack
from stewards.alerts.__main__ import TIMEOUT, MissingConfig, _require, admin_settings
from stewards.alerts.evaluate import uk_today
from stewards.api.client import StewardsClient
from stewards.api.errors import ApiError
from stewards.api.repository import _fetch_metric_snapshots
from stewards.metrics.__main__ import _summarise, previous_month
from stewards.metrics.evaluate import Result, evaluate, previous_period
from stewards.metrics.register import Kind, Unit

NOT_AVAILABLE = "n/a"


# --- formatting -----------------------------------------------------------------------


def fmt_value(value: float | None, unit: Unit) -> str:
    if value is None:
        return NOT_AVAILABLE
    if unit is Unit.PERCENT:
        return f"{value:.1f}%"
    return f"{value:,.0f}"


def fmt_change(change: float | None, unit: Unit) -> str:
    if change is None:
        return "-"
    if unit is Unit.PERCENT:
        return f"{change:+.1f} pts"
    return f"{change:+,.0f}"


def fmt_target(result: Result) -> str:
    target = result.measure.target
    if target is None:
        return "-"
    sign = "≥" if result.measure.higher_is_better else "≤"
    return f"{sign} {fmt_value(target, result.measure.unit)}"


def fmt_status(result: Result) -> str:
    if not result.available:
        return "not available"
    match result.on_target:
        case True:
            return "on target"
        case False:
            return "off target"
        case None:
            return "-"


# --- Markdown -------------------------------------------------------------------------


def _table(results: Sequence[Result]) -> list[str]:
    lines = [
        "| Ref | Measure | Value | Change | Target | Status | Data from |",
        "|---|---|---:|---:|---:|---|---|",
    ]
    for r in results:
        unit = r.measure.unit
        snap = f"{r.snapshot_date:%d %b %Y}" if r.snapshot_date else "-"
        lines.append(
            f"| {r.measure.ref} | {r.measure.name} | {fmt_value(r.value, unit)} "
            f"| {fmt_change(r.change, unit)} | {fmt_target(r)} | {fmt_status(r)} | {snap} |"
        )
    return lines


def build_markdown(period: date, results: Sequence[Result]) -> str:
    tracked = [r for r in results if r.measure.tracked]
    waiting = [r for r in results if not r.measure.tracked]
    out = [f"# KPI report for {period:%B %Y}", ""]
    for kind, title in ((Kind.KPI, "KPIs"), (Kind.CRITICAL, "Critical measures")):
        rows = [r for r in tracked if r.measure.kind is kind]
        if rows:
            out += [f"## {title}", "", *_table(rows), ""]
    if waiting:
        out += ["## Not tracked yet", ""]
        out += ["| Ref | Measure | Status | Why |", "|---|---|---|---|"]
        out += [
            f"| {r.measure.ref} | {r.measure.name} | {r.measure.status} | {r.measure.note} |"
            for r in waiting
        ]
        out.append("")
    return "\n".join(out)


# --- CSV ------------------------------------------------------------------------------


def _plain(value: float) -> str:
    """Up to 2 decimals, no trailing zeros, never scientific: 446, 94.76, 7086000."""
    return f"{value:.2f}".rstrip("0").rstrip(".")


def csv_header(results: Sequence[Result]) -> list[str]:
    return ["period", *(r.measure.ref for r in results if r.measure.tracked)]


def csv_row(period: date, results: Sequence[Result]) -> list[str]:
    values = ["" if r.value is None else _plain(r.value) for r in results if r.measure.tracked]
    return [period.isoformat(), *values]


def csv_text(period: date, results: Sequence[Result]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(csv_header(results))
    writer.writerow(csv_row(period, results))
    return buffer.getvalue()


# --- Slack ----------------------------------------------------------------------------


def _slack_line(r: Result) -> str:
    unit = r.measure.unit
    mark = {True: ":white_check_mark:", False: ":warning:"}.get(r.on_target, "•")  # type: ignore[arg-type]
    change = "" if r.change is None else f" ({fmt_change(r.change, unit)})"
    return f"{mark} *{r.measure.ref}* {r.measure.name}: {fmt_value(r.value, unit)}{change}"


def build_slack(
    period: date, results: Sequence[Result], dashboard_url: str = slack.DEFAULT_DASHBOARD_URL
) -> dict[str, Any]:
    tracked = [r for r in results if r.measure.tracked]
    off = sum(1 for r in tracked if r.on_target is False)
    missing = sum(1 for r in tracked if not r.available)
    intro = f"*KPI report for {period:%B %Y}*: {len(tracked)} measures tracked"
    if off:
        intro += f", {off} off target"
    if missing:
        intro += f", {missing} not available"
    first = {"type": "section", "text": {"type": "mrkdwn", "text": intro}}
    blocks: list[dict[str, Any]] = [first]
    for kind, title in ((Kind.KPI, "KPIs"), (Kind.CRITICAL, "Critical measures")):
        lines = [_slack_line(r) for r in tracked if r.measure.kind is kind]
        if lines:
            text = f"*{title}*\n" + "\n".join(lines)
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": text}})
    waiting = len(results) - len(tracked)
    footer = f"{waiting} more measures not tracked yet. <{dashboard_url}|Dashboard>"
    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": footer,
                }
            ],
        }
    )
    return {"text": intro.replace("*", ""), "blocks": blocks}


# --- run ------------------------------------------------------------------------------


def run(
    env: Mapping[str, str],
    *,
    now: datetime,
    period: date | None = None,
    dry_run: bool = False,
    api_transport: httpx.BaseTransport | None = None,
    slack_transport: httpx.BaseTransport | None = None,
) -> int:
    month = period or previous_month(uk_today(now))
    webhook = "" if dry_run else _require(env, "SLACK_WEBHOOK_URL")
    dashboard = env.get("DASHBOARD_URL", "").strip() or slack.DEFAULT_DASHBOARD_URL

    client = StewardsClient(admin_settings(env), api_transport, TIMEOUT)
    try:
        rows = _fetch_metric_snapshots(client, start=previous_period(month), end=month).data
    except ApiError as exc:
        print(f"No report, the store would not answer: {exc}", file=sys.stderr)
        return 1
    finally:
        client.close()

        results = evaluate(rows, month)
    text = build_markdown(month, results) + f"\n```csv\n{csv_text(month, results)}```\n"
    print(text)
    _summarise(env, text)

    if dry_run:
        return 0
    try:
        slack.post(webhook, build_slack(month, results, dashboard), slack_transport)
    except slack.SlackError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m stewards.metrics.report")
    parser.add_argument(
        "--period", help="first day of the month, e.g. 2026-11-01; defaults to last month"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print the report, post and write nothing"
    )
    args = parser.parse_args(argv)
    try:
        period = date.fromisoformat(args.period) if args.period else None
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        return run(
            os.environ,
            now=datetime.now(UTC),
            period=period,
            dry_run=args.dry_run,
        )
    except MissingConfig as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
