"""Work out each register measure for a month from stored snapshot rows. No I/O.

The caller fetches the rows (`repository._fetch_metric_snapshots`) and passes them in,
so the report and the KPI page read measures the same way and tests need no API.

A measure whose fields were not all captured is "not available" (`None`), never 0.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime

from stewards.api.models import MetricSnapshotRow
from stewards.metrics.register import MEASURES, Combine, Measure, Source

_Key = tuple[date, str, str]  # (period, source, field)


@dataclass(frozen=True, slots=True)
class Result:
    measure: Measure
    period: date
    value: float | None
    previous: float | None
    #: The oldest snapshot date among the rows used, so a stale input shows.
    snapshot_date: date | None

    @property
    def available(self) -> bool:
        return self.value is not None

    @property
    def change(self) -> float | None:
        if self.value is None or self.previous is None:
            return None
        return self.value - self.previous

    @property
    def on_target(self) -> bool | None:
        target = self.measure.target
        if target is None or self.value is None:
            return None
        if self.measure.higher_is_better:
            return self.value >= target
        return self.value <= target


def previous_period(period: date) -> date:
    if period.month == 1:
        return date(period.year - 1, 12, 1)
    return date(period.year, period.month - 1, 1)


def latest_rows(rows: Iterable[MetricSnapshotRow]) -> dict[_Key, MetricSnapshotRow]:
    """One row per (period, source, field): the newest capture wins."""
    oldest = datetime.min
    out: dict[_Key, MetricSnapshotRow] = {}
    for row in rows:
        key = (row.period, row.source, row.field)
        held = out.get(key)
        if held is None or (row.captured_at or oldest) >= (held.captured_at or oldest):
            out[key] = row
    return out


def _combine(measure: Measure, found: list[MetricSnapshotRow]) -> float | None:
    values = [r.value for r in found]
    if not values or any(v is None for v in values):
        return None
    nums = [v for v in values if v is not None]  # narrows the type for mypy
    match measure.combine:
        case Combine.VALUE:
            return nums[0]
        case Combine.SUM:
            return sum(nums)
        case Combine.MEAN:
            return sum(nums) / len(nums)
        case Combine.RATIO:
            numerator, denominator = nums[0], nums[1]
            return None if denominator == 0 else 100 * numerator / denominator


def _value_at(
    measure: Measure, period: date, rows: dict[_Key, MetricSnapshotRow]
) -> tuple[float | None, date | None]:
    found: list[MetricSnapshotRow] = []
    for src in measure.fields:
        row = rows.get(_key(period, src))
        if row is None:
            return None, None
        found.append(row)
    dates = [r.snapshot_date for r in found if r.snapshot_date is not None]
    return _combine(measure, found), min(dates) if dates else None


def _key(period: date, src: Source) -> _Key:
    return (period, src.source, src.field)


def evaluate(
    rows: Iterable[MetricSnapshotRow],
    period: date,
    measures: Iterable[Measure] = MEASURES,
) -> tuple[Result, ...]:
    """Every measure for `period`, with last month's figure for the change.

    Untracked measures come back too, with no value, so the caller can list
    them with their note instead of leaving them out.
    """
    latest = latest_rows(rows)
    before = previous_period(period)
    results: list[Result] = []
    for measure in measures:
        if not measure.tracked:
            results.append(Result(measure, period, None, None, None))
            continue
        value, snapshot = _value_at(measure, period, latest)
        previous, _ = _value_at(measure, before, latest)
        results.append(Result(measure, period, value, previous, snapshot))
    return tuple(results)
