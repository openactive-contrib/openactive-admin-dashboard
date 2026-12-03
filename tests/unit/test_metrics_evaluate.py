from __future__ import annotations

from datetime import date, datetime

import pytest

from stewards.api.models import MetricSnapshotRow
from stewards.metrics.evaluate import evaluate, latest_rows, previous_period
from stewards.metrics.register import (
    Combine,
    Kind,
    Measure,
    Source,
    Status,
    Unit,
    get_measure,
)

NOV = date(2026, 11, 1)
OCT = date(2026, 10, 1)


def row(period, source, field, value, *, denominator=None, snap=None, at=None):
    return MetricSnapshotRow(
        period=period,
        source=source,
        field=field,
        value=value,
        denominator=denominator,
        snapshot_date=snap or period,
        captured_at=at,
    )


def one(rows, ref, period=NOV):
    measure = RATIO if ref == RATIO.ref else get_measure(ref)
    return evaluate(rows, period, [measure])[0]


#: No register measure is a ratio now KPI6 reads the data quality summary, so the
#: ratio arithmetic is checked against one made here.
RATIO = Measure(
    "RATIO",
    "Feeds missing no required field",
    Kind.KPI,
    Unit.PERCENT,
    Status.TRACKED,
    (
        Source("schema_compliance", "feeds_no_missing_required"),
        Source("schema_compliance", "feeds_checked"),
    ),
    Combine.RATIO,
    target=95.0,
)


def kpi6_rows(period, ok, total):
    return [
        row(period, "schema_compliance", "feeds_no_missing_required", ok, denominator=total),
        row(period, "schema_compliance", "feeds_checked", total),
    ]


def test_previous_period_wraps_the_year():
    assert previous_period(date(2026, 1, 1)) == date(2025, 12, 1)
    assert previous_period(NOV) == OCT


def test_ratio_is_a_percentage_with_change_and_target():
    rows = kpi6_rows(NOV, 362, 382) + kpi6_rows(OCT, 340, 380)
    r = one(rows, "RATIO")
    assert r.value == pytest.approx(94.76, abs=0.01)
    assert r.change == pytest.approx(94.76 - 89.47, abs=0.01)
    assert r.on_target is False  # target 95


def test_missing_field_is_not_available_not_zero():
    rows = kpi6_rows(NOV, 362, 382)[:1]
    r = one(rows, "RATIO")
    assert r.value is None
    assert not r.available
    assert r.on_target is None


def test_kpi6_reads_the_data_quality_summary():
    rows = [row(NOV, "data_quality", "required_properties_completeness", 91.37)]
    assert one(rows, "KPI6").value == pytest.approx(91.37)


def test_null_value_is_not_available():
    rows = [row(NOV, "summary", "feeds", None)]
    assert one(rows, "CM6").value is None


def test_zero_denominator_is_not_available():
    assert one(kpi6_rows(NOV, 0, 0), "RATIO").value is None


def test_no_previous_month_gives_no_change():
    r = one(kpi6_rows(NOV, 362, 382), "RATIO")
    assert r.previous is None
    assert r.change is None


def test_sum_and_lower_is_better():
    cm13 = get_measure("CM13")
    values = [61, 13, 1]
    rows = [row(NOV, s.source, s.field, v) for s, v in zip(cm13.fields, values, strict=True)]
    r = evaluate(rows, NOV, [cm13])[0]
    assert r.value == 75
    assert cm13.higher_is_better is False


def test_mean_of_kpi4_fields():
    kpi4 = get_measure("KPI4")
    rows = [row(NOV, s.source, s.field, 50.0 + i) for i, s in enumerate(kpi4.fields)]
    expected = sum(50.0 + i for i in range(len(kpi4.fields))) / len(kpi4.fields)
    assert evaluate(rows, NOV, [kpi4])[0].value == pytest.approx(expected)


def test_newest_capture_wins():
    old = row(NOV, "summary", "feeds", 400, at=datetime(2026, 12, 1, 9))
    new = row(NOV, "summary", "feeds", 446, at=datetime(2026, 12, 2, 9))
    assert len(latest_rows([new, old])) == 1
    assert one([new, old], "CM6").value == 446


def test_snapshot_date_is_the_oldest_input():
    rows = kpi6_rows(NOV, 362, 382)
    rows[1] = row(NOV, "schema_compliance", "feeds_checked", 382, snap=date(2026, 10, 30))
    assert one(rows, "RATIO").snapshot_date == date(2026, 10, 30)


def test_untracked_measures_are_listed_without_a_value():
    results = evaluate([], NOV)
    assert len(results) == 18
    untracked = [r for r in results if not r.measure.tracked]
    assert untracked
    assert all(r.value is None for r in untracked)
