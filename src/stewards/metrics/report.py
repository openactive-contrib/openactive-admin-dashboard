"""The monthly KPI report as Markdown, CSV and a Slack message. Pure functions, no I/O.

The KPI page offers the Markdown and CSV as downloads. The capture job posts the Slack
message once a month is stored. Both pass in results from `metrics.evaluate`, so every
output shows the same figures.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from datetime import date
from typing import Any

from stewards.alerts import slack
from stewards.metrics.evaluate import Result
from stewards.metrics.register import Kind, Unit

NOT_AVAILABLE = "n/a"


# --- formatting -----------------------------------------------------------------------


def fmt_value(value: float | None, unit: Unit) -> str:
    if value is None:
        return NOT_AVAILABLE
    if unit is Unit.PERCENT:
        return f"{value:.1f}%"
    if unit is Unit.DAYS:
        return f"{value:.1f} days"
    return f"{value:,.0f}"


def fmt_change(change: float | None, unit: Unit) -> str:
    if change is None:
        return "-"
    if unit is Unit.PERCENT:
        return f"{change:+.1f} pts"
    if unit is Unit.DAYS:
        return f"{change:+.1f} days"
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
