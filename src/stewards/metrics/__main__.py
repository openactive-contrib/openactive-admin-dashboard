"""`python -m stewards.metrics [--period YYYY-MM-01] [--dry-run]`: capture one month.

Reads the day's figures from five endpoints and stores them against a month, so the
measures defined as a trend have a series to read. The endpoints keep no history, so a
month nobody captures cannot be recovered afterwards. Defaults to the month just ended.

Only what is missing is sent. The run begins by reading what the store already holds for
the period and leaves those measurements alone, so a month captured in part — a read that
failed the first time — is completed by the next run rather than refused as a duplicate.
A month already captured in full writes nothing and exits 0; that is what the repeated
schedule is for.

Reads `ADMIN_API_BASE_URL` and `ADMIN_API_TOKEN` from the environment, the same two the
other jobs use, and `ANALYTICS_API_TOKEN` for the public `/summary`. That last one holds a
different value and only the facility count needs it, so a run without it captures
everything else and names the gap rather than abandoning the month. Writes a markdown
report to `$GITHUB_STEP_SUMMARY` when that is set. Exits 1 when a read failed, when a write
was rejected, or when the period is one that cannot be captured.

The run that completes a month posts its KPI summary to `SLACK_WEBHOOK_URL`, linking to the
KPI page on `DASHBOARD_URL`. Without a webhook the post is skipped, not treated as a fault.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from stewards.alerts import slack
from stewards.alerts.__main__ import TIMEOUT, MissingConfig, _require, admin_settings
from stewards.alerts.evaluate import uk_today
from stewards.api.client import StewardsClient
from stewards.api.endpoints import Style
from stewards.api.errors import ApiConflict, ApiError
from stewards.api.models import MetricMeasurement
from stewards.api.repository import (
    QUALITY_MONITOR_ID,
    _capture_metrics,
    _fetch_activity_summary,
    _fetch_analytics_summary,
    _fetch_catalog_requests,
    _fetch_data_quality_summary,
    _fetch_ecosystem_growth,
    _fetch_metric_snapshots,
    _fetch_quality,
    _fetch_summary,
)
from stewards.config import Settings
from stewards.metrics import measurements
from stewards.metrics import report as kpi_report
from stewards.metrics.evaluate import evaluate, previous_period

ACTIVITY_MONITOR_ID = "activity_coverage"

#: The oldest snapshot a run will store, in days before the run. The batch lands daily
#: around 07:00 UTC and the API caches, so a day or two behind is normal; older than this
#: means the batch has stopped, and the figures would be stored as the month's for good.
MAX_SNAPSHOT_AGE_DAYS = 2


def stale_since(
    rows: Sequence[MetricMeasurement], today: date, max_age_days: int = MAX_SNAPSHOT_AGE_DAYS
) -> date | None:
    """The oldest snapshot date among `rows` when it is too old to store, else `None`.

    Rows with no snapshot date are not judged: there is nothing to judge them by.
    """
    dates = [row.snapshot_date for row in rows if row.snapshot_date is not None]
    if not dates:
        return None
    oldest = min(dates)
    return oldest if (today - oldest).days > max_age_days else None


class PeriodRefused(RuntimeError):
    """The month asked for is not one that can be captured."""


def analytics_settings(env: Mapping[str, str]) -> Settings:
    """The public surface: the same service, a different token.

    The API checks `/summary` against `Api:AccessToken` and the `/admin` routes against
    `Api:AdminToken`. They are two settings holding two values, so the public read needs a
    client of its own rather than a parameter on the admin one.
    """
    return Settings(
        api_base_url=_require(env, "ADMIN_API_BASE_URL").rstrip("/"),
        api_token=_require(env, "ANALYTICS_API_TOKEN"),
        api_style=Style.ADMIN,
        api_token_param="token",
    )


def analytics_client(
    env: Mapping[str, str], api_transport: httpx.BaseTransport | None = None
) -> StewardsClient | None:
    """The client for the public surface, or `None` when its token is not configured.

    A missing token is not fatal. It costs the facility count and nothing else, named in
    the report, rather than abandoning a month whose other figures read perfectly well —
    and a month that goes uncaptured cannot be recovered afterwards.
    """
    try:
        settings = analytics_settings(env)
    except MissingConfig:
        return None
    return StewardsClient(settings, api_transport, TIMEOUT)


def previous_month(today: date) -> date:
    """The first day of the month before the one `today` falls in."""
    first = today.replace(day=1)
    if first.month == 1:
        return first.replace(year=first.year - 1, month=12)
    return first.replace(month=first.month - 1)


def check_period(period: date, today: date) -> None:
    """A period is the first of a month, and that month has ended.

    A month still running has no month-end figures to record, and a measurement cannot be
    corrected once captured — so a mistyped period would be permanent.
    """
    if period.day != 1:
        raise PeriodRefused(f"{period.isoformat()} is not the first of a month")
    if period >= today.replace(day=1):
        raise PeriodRefused(f"{period:%B %Y} has not ended yet")


@dataclass(frozen=True, slots=True)
class Collected:
    """What a run found: the month's measurements, and the reads that did not answer."""

    measurements: tuple[MetricMeasurement, ...]
    failures: tuple[str, ...]


def collect(
    client: StewardsClient,
    period: date,
    today: date,
    analytics: StewardsClient | None = None,
) -> Collected:
    """Every measurement the month needs, carrying on past a read that fails.

    A failed read costs its own measurements and nothing else: the rest are still captured,
    and the next run fills the gap. The alternative — abandoning the month because one
    endpoint was down — risks losing it altogether.

    `analytics` is the public surface's client, which only the facility count needs. Pass
    `None` when its token is not configured and that one read is recorded as a failure.

    A read whose snapshot is older than `MAX_SNAPSHOT_AGE_DAYS` counts as failed too: its
    rows are not stored, so a later run can capture fresh ones. A stored row cannot be
    corrected, so stale figures would otherwise stand as the month's for good. The public
    summary is not judged, as it updates on its own slower schedule.
    """
    rows: list[MetricMeasurement] = []
    failures: list[str] = []

    def read(
        name: str,
        build: Callable[[], tuple[MetricMeasurement, ...]],
        *,
        check_freshness: bool = True,
    ) -> None:
        try:
            found = build()
        except ApiError as exc:
            failures.append(f"{name}: {exc}")
            return
        stale = stale_since(found, today) if check_freshness else None
        if stale is not None:
            failures.append(
                f"{name}: stale, snapshot from {stale.isoformat()} "
                f"(more than {MAX_SNAPSHOT_AGE_DAYS} days old), not stored"
            )
            return
        rows.extend(found)

    def quality_measurements() -> tuple[MetricMeasurement, ...]:
        # One read serves both: the compliance verdicts are judged from the same quality
        # snapshot, so reading it twice could only let the two disagree.
        response = _fetch_quality(QUALITY_MONITOR_ID, client, as_of=today)
        return (
            *measurements.feed_quality_measurements(period, response),
            *measurements.schema_compliance_measurements(period, response),
        )

    read("feed quality", quality_measurements)

    read(
        "activity coverage",
        lambda: measurements.activity_measurements(
            period, _fetch_activity_summary(ACTIVITY_MONITOR_ID, client, as_of=today)
        ),
    )
    read(
        "fleet summary",
        lambda: measurements.summary_measurements(period, _fetch_summary(client, as_of=today)),
    )
    # The public surface, not `/admin`, and it answers to the other token. Named as a
    # failure when that token is absent, so the report says the facility count is missing
    # instead of quietly leaving it out.
    if analytics is None:
        failures.append("analytics summary: ANALYTICS_API_TOKEN is not set")
    else:
        public = analytics
        read(
            "analytics summary",
            lambda: measurements.analytics_measurements(
                period, _fetch_analytics_summary(public)
            ),
            check_freshness=False,
        )
    read(
        "ecosystem growth",
        lambda: measurements.ecosystem_measurements(
            period, _fetch_ecosystem_growth(client, as_of=today)
        ),
    )
    read(
        "data quality summary",
        lambda: measurements.data_quality_measurements(
            period, _fetch_data_quality_summary(client)
        ),
    )
    read(
        "catalog requests",
        lambda: measurements.catalog_request_measurements(
            period, _fetch_catalog_requests(client)
        ),
    )
    return Collected(tuple(rows), tuple(failures))


def key(measurement: MetricMeasurement) -> str:
    """How the store identifies a measurement: one per period, source and field."""
    return f"{measurement.period.isoformat()}|{measurement.source}|{measurement.field}"


def unstored(
    found: Sequence[MetricMeasurement], stored: Sequence[MetricMeasurement]
) -> tuple[MetricMeasurement, ...]:
    """The measurements the store does not hold yet, in the order they were built."""
    held = {key(measurement) for measurement in stored}
    return tuple(m for m in found if key(m) not in held)


def capture(client: StewardsClient, batch: Sequence[MetricMeasurement]) -> list[str]:
    """Write the batch. Returns the problems, empty when it landed.

    A refusal naming every measurement sent is not a problem: it is what a second run looks
    like when another has just captured the month. One naming only some is, because the
    store refuses in full and the rest went unwritten.
    """
    try:
        _capture_metrics(batch, client)
    except ApiConflict as exc:
        clashes = _clashes(exc)
        if len(clashes) == len(batch):
            return []
        return [f"already captured: {', '.join(clashes)}"] if clashes else [str(exc)]
    except ApiError as exc:
        return [str(exc)]
    return []


def _clashes(exc: ApiConflict) -> list[str]:
    """The measurements a refusal named, where it named any."""
    detail = exc.detail
    if not isinstance(detail, dict):
        return []
    listed = detail.get("measurements")
    return [str(item) for item in listed] if isinstance(listed, list) else []


def report(
    period: date,
    collected: Collected,
    batch: Sequence[MetricMeasurement],
    *,
    dry_run: bool,
    problems: Sequence[str] = (),
) -> str:
    """The run as markdown, for the job log and the step summary."""
    held = len(collected.measurements) - len(batch)
    title = f"Metric capture for {period:%B %Y}" + (" (dry run)" if dry_run else "")
    lines = [
        f"## {title}",
        "",
        f"{len(batch)} measurement(s) to capture, {held} already stored, "
        f"{len(collected.failures)} read(s) failed.",
    ]
    if batch:
        lines += [
            "",
            "| Source | Field | Value | Denominator | Snapshot |",
            "|---|---|---|---|---|",
        ]
        for m in batch:
            value = "null" if m.value is None else f"{m.value:,.4g}"
            denominator = "" if m.denominator is None else f"{m.denominator:,.0f}"
            snapshot = m.snapshot_date.isoformat() if m.snapshot_date else ""
            lines.append(f"| {m.source} | {m.field} | {value} | {denominator} | {snapshot} |")

    missing = [m for m in batch if m.value is None]
    if missing:
        lines += [
            "",
            f"{len(missing)} measurement(s) have no value and are stored as null, which "
            "the report reads as not available rather than as zero.",
        ]
    if collected.failures:
        lines += ["", "**Reads that failed**", "", *(f"- {f}" for f in collected.failures)]
    if problems:
        lines += ["", "**Not captured**", "", *(f"- {p}" for p in problems)]
    return "\n".join(lines) + "\n"


def kpi_page_url(dashboard_url: str) -> str:
    """The KPI page, served at `/kpis` from `views/06_kpis.py`."""
    return f"{dashboard_url.rstrip('/')}/kpis"


def announce(
    client: StewardsClient,
    month: date,
    env: Mapping[str, str],
    slack_transport: httpx.BaseTransport | None = None,
) -> list[str]:
    """Post the month's KPI summary to Slack. Returns the problems, empty when it posted.

    Called only by the run that completes the month, so the later scheduled days, which
    write nothing, do not post it again. Reads the month back from the store rather than
    using what this run collected, so the message shows what the KPI page will show.
    No `SLACK_WEBHOOK_URL` skips the post: the capture matters, the message does not.
    """
    webhook = env.get("SLACK_WEBHOOK_URL", "").strip()
    if not webhook:
        print("No SLACK_WEBHOOK_URL, so the KPI summary was not posted.")
        return []
    dashboard = env.get("DASHBOARD_URL", "").strip() or slack.DEFAULT_DASHBOARD_URL
    try:
        rows = _fetch_metric_snapshots(client, start=previous_period(month), end=month).data
        payload = kpi_report.build_slack(month, evaluate(rows, month), kpi_page_url(dashboard))
        slack.post(webhook, payload, slack_transport)
    except ApiError as exc:
        return [f"KPI summary not posted, the store would not answer: {exc}"]
    except slack.SlackError as exc:
        return [f"KPI summary not posted: {exc}"]
    return []


def run(
    env: Mapping[str, str],
    *,
    now: datetime,
    period: date | None = None,
    dry_run: bool = False,
    api_transport: httpx.BaseTransport | None = None,
    slack_transport: httpx.BaseTransport | None = None,
) -> int:
    today = uk_today(now)
    month = period or previous_month(today)
    check_period(month, today)

    client = StewardsClient(admin_settings(env), api_transport, TIMEOUT)
    analytics = analytics_client(env, api_transport)
    problems: list[str] = []
    unposted: list[str] = []
    try:
        collected = collect(client, month, today, analytics)
        try:
            stored = _fetch_metric_snapshots(client, start=month, end=month).data
        except ApiError as exc:
            print(f"Nothing captured, the store would not answer: {exc}", file=sys.stderr)
            _summarise(env, f"## Metric capture for {month:%B %Y}\n\nNothing captured: {exc}\n")
            return 1

        batch = unstored(collected.measurements, stored)
        if batch and not dry_run:
            problems = capture(client, batch)
            # Only once the month is whole, so a partial month is never announced.
            if not problems and not collected.failures:
                unposted = announce(client, month, env, slack_transport)
    finally:
        client.close()
        if analytics is not None:
            analytics.close()

    text = report(month, collected, batch, dry_run=dry_run, problems=problems)
    if unposted:
        # The month is stored; only the message is missing, so say that and not more.
        text += "\n**Slack**\n\n" + "".join(f"- {u}\n" for u in unposted)
    print(text)
    _summarise(env, text)
    return 1 if problems or collected.failures or unposted else 0


def _summarise(env: Mapping[str, str], text: str) -> None:
    path = env.get("GITHUB_STEP_SUMMARY", "").strip()
    if path:
        with Path(path).open("a", encoding="utf-8") as summary:
            summary.write(text)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m stewards.metrics")
    parser.add_argument(
        "--period",
        help="first day of the month to capture, e.g. 2026-11-01; "
        "defaults to the month just ended",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print the measurements, write nothing"
    )
    args = parser.parse_args(argv)
    try:
        period = date.fromisoformat(args.period) if args.period else None
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        return run(os.environ, now=datetime.now(UTC), period=period, dry_run=args.dry_run)
    except (MissingConfig, PeriodRefused) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
