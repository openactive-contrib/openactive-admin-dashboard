"""The measure register: complete, consistent, and only reading fields the capture stores."""

from __future__ import annotations

from datetime import date

import pytest

from fixture_loader import load_sample
from stewards.api.models import (
    ActivityCoverageSummaryResponse,
    AnalyticsSummary,
    CatalogRequestPage,
    DataQualitySummaryResponse,
    FeedQualityResponse,
    SummaryResponse,
)
from stewards.metrics import measurements
from stewards.metrics.register import (
    MEASURES,
    Combine,
    Kind,
    Measure,
    Status,
    Unit,
    get_measure,
    of_kind,
)

PERIOD = date(2026, 11, 1)


def _stored_fields() -> set[tuple[str, str]]:
    """Every (source, field) a capture of the sample snapshots would store."""
    quality = FeedQualityResponse.model_validate(load_sample("feed_quality_quality"))
    rows = (
        *measurements.feed_quality_measurements(PERIOD, quality),
        *measurements.schema_compliance_measurements(PERIOD, quality),
        *measurements.activity_measurements(
            PERIOD,
            ActivityCoverageSummaryResponse.model_validate(
                load_sample("activity_coverage_summary")
            ),
        ),
        *measurements.summary_measurements(
            PERIOD, SummaryResponse.model_validate(load_sample("summary"))
        ),
        *measurements.analytics_measurements(
            PERIOD, AnalyticsSummary.model_validate(load_sample("analytics_summary"))
        ),
        *measurements.data_quality_measurements(
            PERIOD,
            DataQualitySummaryResponse.model_validate(load_sample("data_quality_summary")),
        ),
        *measurements.catalog_request_measurements(
            PERIOD, CatalogRequestPage.model_validate(load_sample("catalog_requests"))
        ),
    )
    return {(row.source, row.field) for row in rows}


TRACKED = [measure for measure in MEASURES if measure.tracked]


@pytest.mark.parametrize("measure", TRACKED, ids=[m.ref for m in TRACKED])
def test_a_tracked_measure_reads_only_fields_the_capture_stores(measure: Measure) -> None:
    stored = _stored_fields()
    for source in measure.fields:
        assert (source.source, source.field) in stored, f"{measure.ref}: {source}"


def test_the_register_holds_all_twenty_measures_once() -> None:
    refs = [measure.ref for measure in MEASURES]
    assert len(refs) == 20
    assert len(set(refs)) == 20


def test_there_are_eight_kpis_and_twelve_critical_measures() -> None:
    assert len(of_kind(Kind.KPI)) == 8
    assert len(of_kind(Kind.CRITICAL)) == 12


@pytest.mark.parametrize("measure", MEASURES, ids=[m.ref for m in MEASURES])
def test_a_measure_reads_fields_exactly_when_it_is_tracked(measure: Measure) -> None:
    assert bool(measure.fields) is measure.tracked


@pytest.mark.parametrize("measure", MEASURES, ids=[m.ref for m in MEASURES])
def test_a_measure_not_tracked_says_why(measure: Measure) -> None:
    if not measure.tracked:
        assert measure.note


@pytest.mark.parametrize("measure", TRACKED, ids=[m.ref for m in TRACKED])
def test_the_combination_suits_the_number_of_fields(measure: Measure) -> None:
    counts = {Combine.VALUE: 1, Combine.RATIO: 2}
    if measure.combine in counts:
        assert len(measure.fields) == counts[measure.combine]
    else:
        assert len(measure.fields) >= 2


def test_kpi4_reads_the_nine_key_fields_the_compliance_page_shows() -> None:
    from stewards.monitors.schema_compliance import KEY_FIELDS

    fields = [source.field for source in get_measure("KPI4").fields]
    assert fields == [f"completeness_{field}_weighted" for field in KEY_FIELDS]


def test_cm13_counts_down() -> None:
    assert get_measure("CM13").higher_is_better is False


def test_cm2_is_in_days_and_counts_down() -> None:
    cm2 = get_measure("CM2")
    assert cm2.unit is Unit.DAYS
    assert cm2.higher_is_better is False


def test_an_unknown_measure_is_a_clear_error() -> None:
    with pytest.raises(KeyError, match="KPI99"):
        get_measure("KPI99")


def test_the_measures_waiting_on_something_are_the_documented_ones() -> None:
    waiting = {m.ref: m.status for m in MEASURES if not m.tracked}
    assert waiting == {
        "KPI2": Status.BLOCKED,
        "KPI3": Status.BLOCKED,
        "KPI5": Status.BLOCKED,
        "KPI11": Status.BLOCKED,
        "CM3": Status.NEEDS_LIST,
        "CM4": Status.NEEDS_LIST,
        "CM16": Status.BLOCKED,
        "CM19": Status.BLOCKED,
    }
