"""What came of publisher outreach: the outcomes a steward records on a notification row.

Pure: no Streamlit, no I/O, no clock. `today` is always passed in.

One outcome per problem, keyed by its `incident_key`: how the problem ended (a resolution)
and, optionally, what was recovered, as a figure before and after for each metric. They are
stored as the row's `outcomes` JSON, beside `problems` rather than in them, so an outcome
outlives its problem: the daily job rewrites an open problem every day and removes a
resolved one once the publisher has been told.

Adding a metric is one entry in `OUTCOME_METRICS`. The API stores the JSON as it is sent,
so a new metric needs no API or table change.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum
from typing import Any

import pandas as pd

from stewards.api.models import NotificationOutcome, NotificationProblem, PublisherNotification
from stewards.monitors.registry import get_monitor
from stewards.monitors.transforms import resolve_field
from stewards.outreach.keys import dataset_url, stored_key

# --- resolutions ---------------------------------------------------------------------------

FIXED = "fixed"
PARTLY_FIXED = "partly_fixed"
NOT_FIXED = "not_fixed"
#: The publisher will not fix it, or the dataset is being offboarded. The default on a row
#: set to Excluded.
WONT_FIX = "wont_fix"
#: Not a real problem: a monitor artefact, a seasonal drop or an intended change.
FALSE_POSITIVE = "false_positive"
NO_RESPONSE = "no_response"

#: How a problem ended, in the order the dropdown shows them, with their labels.
RESOLUTIONS: dict[str, str] = {
    FIXED: "Fixed",
    PARTLY_FIXED: "Partly fixed",
    NOT_FIXED: "Not fixed",
    WONT_FIX: "Won't fix",
    FALSE_POSITIVE: "False positive",
    NO_RESPONSE: "No response",
}

#: The resolutions whose recovered figures count towards the impact figures.
RECOVERED_RESOLUTIONS = frozenset({FIXED, PARTLY_FIXED})

#: The row statuses that end the outreach. Each problem on such a row needs a resolution.
_CLOSING_STATUSES = frozenset({"closed", "excluded"})
_EXCLUDED_STATUS = "excluded"
#: The statuses on which the daily job removes a resolved problem once the publisher is
#: told (`outreach.reconcile._settle`).
_TOLD_STATUSES = frozenset({"in_progress", "resolved"})

# --- metrics -------------------------------------------------------------------------------


class Direction(StrEnum):
    """Which way the measured figure improves."""

    FEWER = "fewer"
    """Fewer is better, e.g. failing feeds: recovered = before - after."""

    MORE = "more"
    """More is better, e.g. future opportunities: recovered = after - before."""


Prefill = Callable[[NotificationProblem], float | None]


def _blank(problem: NotificationProblem) -> float | None:
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _field(path: str) -> Prefill:
    """Read `path` off the problem with the registry's syntax, e.g. `detail.orphan_count`."""

    def read(problem: NotificationProblem) -> float | None:
        try:
            monitor = get_monitor(problem.monitor_id)
        except KeyError:
            return None
        return _number(resolve_field(monitor, problem.as_incident("", ""), path))

    return read


def _failing_feeds(problem: NotificationProblem) -> float | None:
    """One for a feed incident; a dataset-wide stall counts its feeds."""
    if problem.feed_id:
        return 1.0
    return _field("detail.feed_count")(problem)


@dataclass(frozen=True, slots=True)
class OutcomeMetric:
    id: str
    """Stable: it is stored on every outcome that records it."""

    label: str
    direction: Direction
    monitors: frozenset[str]
    """The monitors whose problems are offered this metric."""

    help: str
    """Where the steward reads the figures."""

    prefill: Prefill = field(default=_blank)
    """The "before" figure the form starts from: the problem's last-seen figure."""

    headline: bool = True
    """Shown as an impact figure on the notification list."""

    def recovered(self, before: float, after: float) -> float:
        return before - after if self.direction is Direction.FEWER else after - before


_FEED_MONITORS = frozenset({"feed_ingestion_error", "dataset_stall", "single_feed_stall"})

OUTCOME_METRICS: tuple[OutcomeMetric, ...] = (
    OutcomeMetric(
        id="failing_feeds_recovered",
        label="Failing feeds recovered",
        direction=Direction.FEWER,
        monitors=_FEED_MONITORS,
        help=(
            "Feeds failing or stalled when raised, and still failing now. A recovered feed "
            "is no longer listed on the feed ingestion error or stall pages."
        ),
        prefill=_failing_feeds,
    ),
    OutcomeMetric(
        id="future_opportunities_recovered",
        label="Future opportunities recovered",
        direction=Direction.MORE,
        monitors=_FEED_MONITORS | {"dataset_future_decline"},
        help=(
            "Future opportunities in the feed or dataset, at the low point and now. Read "
            "them on the Feed quality or Future session decline pages."
        ),
        prefill=_field("detail.current_total"),
    ),
    OutcomeMetric(
        id="orphan_items_recovered",
        label="Orphan items recovered",
        direction=Direction.FEWER,
        monitors=frozenset({"dataset_orphaned_children"}),
        help="Orphaned child items when raised and now, from the Orphaned child items page.",
        prefill=_field("detail.orphan_count"),
    ),
    OutcomeMetric(
        id="missing_parents_recovered",
        label="Missing parents recovered",
        direction=Direction.FEWER,
        monitors=frozenset({"dataset_orphaned_children"}),
        help="Missing parent items when raised and now, from the Orphaned child items page.",
        prefill=_field("detail.missing_parent_count"),
        headline=False,
    ),
)

_METRICS_BY_ID = {metric.id: metric for metric in OUTCOME_METRICS}
_METRICS_BY_LABEL = {metric.label: metric for metric in OUTCOME_METRICS}


def get_metric(metric_id: str) -> OutcomeMetric | None:
    return _METRICS_BY_ID.get(metric_id)


def metrics_for(monitor_id: str) -> tuple[OutcomeMetric, ...]:
    """The metrics offered for a problem from this monitor, in catalogue order."""
    return tuple(metric for metric in OUTCOME_METRICS if monitor_id in metric.monitors)


def metric_help() -> str:
    """One line per metric, for the form's caption."""
    return "\n".join(f"- **{metric.label}**: {metric.help}" for metric in OUTCOME_METRICS)


# --- the problems an outcome can be recorded for ------------------------------------------


@dataclass(frozen=True, slots=True)
class Target:
    """A problem an outcome can be recorded for: one on the row, or one that has left it
    but already has an outcome."""

    key: str
    label: str
    monitor_id: str
    rule_id: str | None
    resolved_on: date | None
    problem: NotificationProblem | None


def _monitor_name(monitor_id: str) -> str:
    try:
        return get_monitor(monitor_id).name
    except KeyError:
        return monitor_id or "Unknown monitor"


def _problem_name(problem: NotificationProblem, row: PublisherNotification) -> str:
    name = problem.feed_name or problem.feed_id
    if name:
        return name
    dataset = problem.detail.get("dataset_name")
    if isinstance(dataset, str) and dataset.strip():
        return dataset.strip()
    return dataset_url(problem.as_incident(row.publisher_id, row.publisher_name)) or "—"


def _unique(label: str, taken: set[str]) -> str:
    candidate, count = label, 1
    while candidate in taken:
        count += 1
        candidate = f"{label} ({count})"
    taken.add(candidate)
    return candidate


def targets(row: PublisherNotification) -> tuple[Target, ...]:
    """Every problem on the row with a key, then every outcome whose problem has gone."""
    found: list[Target] = []
    keys: set[str] = set()
    labels: set[str] = set()
    for problem in row.problems:
        key = stored_key(problem, row.publisher_id, row.publisher_name)
        if key is None or key in keys:
            continue
        keys.add(key)
        label = f"{_monitor_name(problem.monitor_id)} · {_problem_name(problem, row)}"
        found.append(
            Target(
                key=key,
                label=_unique(label, labels),
                monitor_id=problem.monitor_id,
                rule_id=problem.rule_id,
                resolved_on=problem.resolved_on,
                problem=problem,
            )
        )
    for outcome in row.outcomes:
        if not outcome.incident_key or outcome.incident_key in keys:
            continue
        keys.add(outcome.incident_key)
        tail = outcome.incident_key.split(":", 2)[-1]
        label = f"{_monitor_name(outcome.monitor_id)} · {tail} (no longer on the row)"
        found.append(
            Target(
                key=outcome.incident_key,
                label=_unique(label, labels),
                monitor_id=outcome.monitor_id,
                rule_id=outcome.rule_id,
                resolved_on=outcome.resolved_on,
                problem=None,
            )
        )
    return tuple(found)


def _stored(row: PublisherNotification) -> dict[str, NotificationOutcome]:
    return {outcome.incident_key: outcome for outcome in row.outcomes if outcome.incident_key}


def show_outcomes(row: PublisherNotification, status: str) -> bool:
    """Whether the form offers outcomes: on closing, once a problem has resolved, or when
    some are already recorded."""
    return (
        status in _CLOSING_STATUSES
        or bool(row.outcomes)
        or any(problem.resolved_on is not None for problem in row.problems)
    )


def required_keys(
    row: PublisherNotification, *, status: str, date_contacted: date | None
) -> frozenset[str]:
    """The problems a save must give a resolution.

    Every problem on a row being closed or excluded; and, on an In progress or Resolved
    row, every resolved problem the publisher has been told about, because the daily job
    removes it from the row on its next run and its outcome could not be recorded after.
    """
    found = targets(row)
    if status in _CLOSING_STATUSES:
        return frozenset(target.key for target in found if target.problem is not None)
    if status not in _TOLD_STATUSES or date_contacted is None:
        return frozenset()
    return frozenset(
        target.key
        for target in found
        if target.problem is not None
        and target.resolved_on is not None
        and date_contacted >= target.resolved_on
    )


# --- the form -------------------------------------------------------------------------------

PROBLEM = "Problem"
RESOLUTION = "Resolution"
METRIC = "Metric"
BEFORE = "Before"
AFTER = "After"
RECOVERED = "Recovered"
NOTE = "Note"

EDITOR_COLUMNS: tuple[str, ...] = (PROBLEM, RESOLUTION, METRIC, BEFORE, AFTER, RECOVERED, NOTE)

RESOLUTION_OPTIONS: tuple[str, ...] = tuple(RESOLUTIONS.values())
METRIC_OPTIONS: tuple[str, ...] = tuple(metric.label for metric in OUTCOME_METRICS)


def _line(
    target: Target,
    *,
    resolution: str | None = None,
    metric: OutcomeMetric | None = None,
    before: float | None = None,
    after: float | None = None,
    recovered: float | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    return {
        PROBLEM: target.label,
        RESOLUTION: RESOLUTIONS.get(resolution or ""),
        METRIC: metric.label if metric else None,
        BEFORE: before,
        AFTER: after,
        RECOVERED: recovered,
        NOTE: note,
    }


def editor_frame(row: PublisherNotification) -> pd.DataFrame:
    """The form's starting lines: what is stored, else one line per offered metric with the
    "before" figure filled in from the problem."""
    stored = _stored(row)
    lines: list[dict[str, Any]] = []
    for target in targets(row):
        outcome = stored.get(target.key)
        if outcome is not None:
            known = [
                (metric, value)
                for value in outcome.metrics
                if (metric := get_metric(value.metric)) is not None
            ]
            if not known:
                lines.append(_line(target, resolution=outcome.resolution, note=outcome.note))
            for metric, value in known:
                lines.append(
                    _line(
                        target,
                        resolution=outcome.resolution,
                        metric=metric,
                        before=value.before,
                        after=value.after,
                        recovered=value.value,
                        note=outcome.note,
                    )
                )
            continue
        offered = metrics_for(target.monitor_id)
        if not offered:
            lines.append(_line(target))
            continue
        for metric in offered:
            before = metric.prefill(target.problem) if target.problem else None
            lines.append(_line(target, metric=metric, before=before))
    frame = pd.DataFrame(lines, columns=list(EDITOR_COLUMNS))
    for column in (BEFORE, AFTER, RECOVERED):
        frame[column] = frame[column].astype("float64")
    return frame


def _text(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    return text or None


def _figure(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(number) else number


def _same(outcome: NotificationOutcome, entry: Mapping[str, Any]) -> bool:
    """The stored outcome says what the new entry says, so its `recorded_on` stands."""
    stored = [(value.metric, value.before, value.after) for value in outcome.metrics]
    new = [(item["metric"], item["before"], item["after"]) for item in entry["metrics"]]
    return (
        outcome.resolution == entry["resolution"]
        and outcome.note == entry.get("note")
        and stored == new
    )


@dataclass(slots=True)
class _Draft:
    target: Target
    resolutions: set[str] = field(default_factory=set)
    note: str | None = None
    metrics: list[dict[str, Any]] = field(default_factory=list)


def build_outcomes(
    row: PublisherNotification,
    records: Iterable[Mapping[str, Any]],
    *,
    status: str,
    date_contacted: date | None,
    today: date,
) -> tuple[list[Any] | None, list[str]]:
    """The row's new `outcomes` from the form's lines, or the reasons they are invalid.

    Every problem the form shows is replaced by what its lines say; an entry the form did
    not show (one with no key) is kept as stored. A metric line with no "after" figure is
    left out: the metrics are optional, and the "before" figure is filled in for every one.
    """
    by_label = {target.label: target for target in targets(row)}
    drafts = {target.key: _Draft(target) for target in by_label.values()}
    errors: list[str] = []
    resolution_by_label = {label: token for token, label in RESOLUTIONS.items()}

    for record in records:
        label = _text(record.get(PROBLEM))
        resolution = _text(record.get(RESOLUTION))
        metric_label = _text(record.get(METRIC))
        before = _figure(record.get(BEFORE))
        after = _figure(record.get(AFTER))
        note = _text(record.get(NOTE))
        blank_figures = before is None and after is None
        if blank_figures and not any((label, resolution, metric_label, note)):
            continue
        target = by_label.get(label or "")
        if target is None:
            errors.append("Choose a problem on every outcome line.")
            continue
        draft = drafts[target.key]
        if resolution is not None:
            token = resolution_by_label.get(resolution)
            if token is None:
                errors.append(f"{target.label}: unknown resolution {resolution!r}.")
            else:
                draft.resolutions.add(token)
        if note is not None and draft.note is None:
            draft.note = note
        if after is None:
            continue
        metric = _METRICS_BY_LABEL.get(metric_label or "")
        if metric is None:
            errors.append(f"{target.label}: choose a metric for the figures {after:g}.")
            continue
        if metric not in metrics_for(target.monitor_id):
            errors.append(f"{target.label}: {metric.label} does not apply to this problem.")
            continue
        if before is None:
            errors.append(f"{target.label}: enter the before figure for {metric.label}.")
            continue
        if before < 0 or after < 0:
            errors.append(f"{target.label}: {metric.label} figures cannot be negative.")
            continue
        if any(item["metric"] == metric.id for item in draft.metrics):
            errors.append(f"{target.label}: {metric.label} is entered twice.")
            continue
        draft.metrics.append(
            {
                "metric": metric.id,
                "before": before,
                "after": after,
                "value": metric.recovered(before, after),
            }
        )

    required = required_keys(row, status=status, date_contacted=date_contacted)
    stored = _stored(row)
    entries: list[dict[str, Any]] = []
    for key, draft in drafts.items():
        target = draft.target
        if len(draft.resolutions) > 1:
            errors.append(f"{target.label}: give one resolution, not several.")
            continue
        resolution = next(iter(draft.resolutions), None)
        if resolution is None and status == _EXCLUDED_STATUS and key in required:
            resolution = WONT_FIX
        if resolution is None:
            if key in required:
                errors.append(f"{target.label}: choose a resolution.")
            elif draft.metrics or draft.note:
                errors.append(f"{target.label}: choose a resolution for these figures.")
            continue
        entry: dict[str, Any] = {
            "incident_key": key,
            "monitor_id": target.monitor_id,
            "resolution": resolution,
            "metrics": draft.metrics,
        }
        if target.rule_id:
            entry["rule_id"] = target.rule_id
        if target.resolved_on:
            entry["resolved_on"] = target.resolved_on.isoformat()
        if draft.note:
            entry["note"] = draft.note
        previous = stored.get(key)
        recorded = today
        if previous is not None and previous.recorded_on and _same(previous, entry):
            recorded = previous.recorded_on
        entry["recorded_on"] = recorded.isoformat()
        entries.append(entry)

    if errors:
        return None, list(dict.fromkeys(errors))
    raw = row.outcomes_raw if isinstance(row.outcomes_raw, list) else []
    untouched = [
        item
        for item in raw
        if not (isinstance(item, dict) and item.get("incident_key") in drafts)
    ]
    return [*untouched, *entries], []


# --- impact ---------------------------------------------------------------------------------

#: The impact figures cover outcomes recorded in this many days, today included.
IMPACT_WINDOW_DAYS = 90


def impact_totals(
    rows: Sequence[PublisherNotification], today: date, days: int = IMPACT_WINDOW_DAYS
) -> dict[str, float]:
    """Recovered totals per headline metric, over fixed and partly fixed problems whose
    outcome was recorded in the window. A metric nobody recorded totals zero."""
    since = today - timedelta(days=days - 1)
    totals = {metric.id: 0.0 for metric in OUTCOME_METRICS if metric.headline}
    for row in rows:
        for outcome in row.outcomes:
            if outcome.resolution not in RECOVERED_RESOLUTIONS:
                continue
            if outcome.recorded_on is None or not since <= outcome.recorded_on <= today:
                continue
            for value in outcome.metrics:
                if value.metric in totals and value.value is not None:
                    totals[value.metric] += value.value
    return totals


def impact_stats(
    rows: Sequence[PublisherNotification], today: date, days: int = IMPACT_WINDOW_DAYS
) -> tuple[tuple[str, str], ...]:
    """The impact tiles: label and figure, one per headline metric."""
    totals = impact_totals(rows, today, days)
    return tuple(
        (metric.label.lower(), f"{totals[metric.id]:,.0f}")
        for metric in OUTCOME_METRICS
        if metric.headline
    )
