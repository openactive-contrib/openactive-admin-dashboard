"""The two model-level rules that let a monitor's own payload through unchanged.

`Incident` folds top-level keys it does not declare into `detail`, and `DetailModel` lets an
explicit null fall back to a field's default. Both exist so that adding a monitor is a
registry entry rather than an edit to the shared incident model.
"""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest
from pydantic import ValidationError

from fixture_loader import load_sample
from stewards.api.models import (
    ActivityCoverageSummary,
    AnalyticsSummary,
    CoverageSnapshot,
    DetailModel,
    Incident,
    MetricMeasurement,
    MetricSnapshotPage,
    NotificationOutcome,
    NotificationProblem,
    OrphanedChildrenDetail,
    OrphanKind,
    PublisherNotification,
    PublisherNotificationSummary,
    StallDetail,
)


def incident(**overrides: object) -> Incident:
    base: dict[str, object] = {
        "monitor_id": "m",
        "publisher_id": "pub_x",
        "publisher_name": "Publisher X",
        "past_threshold": False,
        "status": "open",
    }
    return Incident.model_validate(base | overrides)


# --- folding a monitor's own measurements into detail -------------------------------------


def test_an_undeclared_top_level_key_is_kept_in_detail() -> None:
    assert incident(orphan_count=7).detail == {"orphan_count": 7}


def test_a_declared_field_is_not_also_folded_in() -> None:
    row = incident(status="open", feed_name="events")
    assert row.detail == {}
    assert row.feed_name == "events"


def test_a_payload_with_no_extras_keeps_the_detail_it_was_given() -> None:
    assert incident(detail={"last_modified": "2026-08-01"}).detail == {
        "last_modified": "2026-08-01"
    }
    assert incident().detail == {}


def test_the_nested_value_wins_where_both_carry_the_same_name() -> None:
    """The nested one is the explicit one; folding must never overwrite it."""
    assert incident(orphan_count=1, detail={"orphan_count": 9}).detail["orphan_count"] == 9


@pytest.mark.parametrize("detail", [["not", "an", "object"], "a string", 7])
def test_a_detail_that_is_not_an_object_is_left_for_the_field_to_reject(detail: object) -> None:
    """The fold must not disguise a malformed payload as a plausible one.

    Dropping the bad value and keeping the extras would hand the page a half-real row where
    it should be told the API's shape is wrong.
    """
    with pytest.raises(ValidationError):
        incident(orphan_count=1, detail=detail)
    with pytest.raises(ValidationError):
        incident(detail=detail)


def test_an_explicit_null_detail_reads_as_an_empty_one() -> None:
    """The batch sends null for what it did not compute, here as everywhere else."""
    assert incident(detail=None).detail == {}
    assert incident(detail=None, orphan_count=3).detail == {"orphan_count": 3}


def test_a_payload_that_is_not_an_object_at_all_is_rejected_not_folded() -> None:
    with pytest.raises(ValidationError):
        Incident.model_validate(["not", "an", "object"])


def test_folding_survives_a_round_trip_through_the_model() -> None:
    """Re-validating a dumped incident must not fold `detail` into itself."""
    once = incident(orphan_count=7)
    twice = Incident.model_validate(once.model_dump())
    assert twice.detail == {"orphan_count": 7}


# --- an incident that reports no age ------------------------------------------------------


def test_the_age_fields_are_optional() -> None:
    row = incident()
    assert row.days_open is None
    assert row.first_detected is None


def test_the_age_fields_still_parse_where_the_api_sends_them() -> None:
    row = incident(first_detected="2026-08-14", days_open=7)
    assert row.first_detected == date(2026, 8, 14)
    assert row.days_open == 7


@pytest.mark.parametrize("field", ["monitor_id", "publisher_id", "publisher_name", "status"])
def test_the_fields_that_identify_an_incident_are_still_required(field: str) -> None:
    """Optional age must not have loosened the model into accepting anything."""
    payload = {
        "monitor_id": "m",
        "publisher_id": "pub_x",
        "publisher_name": "Publisher X",
        "past_threshold": False,
        "status": "open",
    }
    del payload[field]
    with pytest.raises(ValidationError):
        Incident.model_validate(payload)


# --- an explicit null in a detail payload -------------------------------------------------


def test_a_null_collection_falls_back_to_the_empty_default() -> None:
    """The regression: a null `by_kind` raised where an absent key simply defaulted.

    The batch sends null for a figure it did not compute, and a detail model declares a
    collection as an empty tuple rather than as optional.
    """
    assert OrphanedChildrenDetail.model_validate({"by_kind": None}).by_kind == ()
    assert (
        OrphanedChildrenDetail.model_validate({"missing_parents": None}).missing_parents == ()
    )


def test_a_null_optional_field_still_reads_as_none() -> None:
    assert StallDetail.model_validate({"last_modified": None}).last_modified is None
    assert OrphanKind.model_validate({"orphan_count": None}).orphan_count is None


def test_an_absent_key_and_an_explicit_null_agree() -> None:
    assert OrphanedChildrenDetail.model_validate({"orphan_count": None}) == (
        OrphanedChildrenDetail.model_validate({})
    )


def test_a_detail_payload_that_is_not_an_object_is_still_rejected() -> None:
    with pytest.raises(ValidationError):
        DetailModel.model_validate("not an object")


def test_a_real_value_is_untouched() -> None:
    detail = OrphanedChildrenDetail.model_validate(
        {"orphan_count": 5, "by_kind": [{"kind": "Slot", "orphan_count": 5}]}
    )
    assert detail.orphan_count == 5
    assert detail.by_kind[0].kind == "Slot"


# --- the two shares -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("orphans", "children", "expected"),
    [(0, 100, 0.0), (50, 100, 50.0), (100, 100, 100.0), (5, 0, None), (None, 10, None)],
)
def test_a_breakdown_reports_its_share_of_the_children_it_holds(
    orphans: int | None, children: int, expected: float | None
) -> None:
    """No children is not zero orphaned: there is no share, rather than a share of 0%."""
    kind = OrphanKind(orphan_count=orphans, child_count=children)
    if expected is None:
        assert kind.orphan_percent is None
    else:
        assert kind.orphan_percent == pytest.approx(expected)


@pytest.mark.parametrize(
    ("share", "expected"), [(None, None), (0.0, 0.0), (0.397, 39.7), (1.0, 100.0)]
)
def test_a_dataset_reports_the_api_fraction_as_a_percentage(
    share: float | None, expected: float | None
) -> None:
    """Named to match `OrphanKind`, so a dataset with no breakdown falls back onto it."""
    detail = OrphanedChildrenDetail(orphan_share=share)
    if expected is None:
        assert detail.orphan_percent is None
    else:
        assert detail.orphan_percent == pytest.approx(expected)


# --- publisher notifications --------------------------------------------------------------


def notification(**overrides: object) -> PublisherNotification:
    base: dict[str, object] = {
        "id": "pn_dummy-leisure",
        "publisher_id": "pub_dummy-leisure",
        "publisher_name": "Dummy Leisure",
        "problem_count": 2,
        "monitors": ["single_feed_stall", "feed_ingestion_error"],
        "oldest_days_open": 12,
        "status": "open",
        "contact": "dummy.publisher@example.org",
        "date_contacted": "2026-10-01",
        "problems": [
            {
                "monitor_id": "single_feed_stall",
                "feed_name": "scheduled-sessions",
                "feed_type": "ScheduledSessions",
                "days_open": 12,
                "detail": {"last_modified": "2026-09-24"},
            }
        ],
    }
    return PublisherNotification.model_validate({**base, **overrides})


def test_a_problem_folds_its_undeclared_evidence_into_detail() -> None:
    problem = NotificationProblem.model_validate(
        {"monitor_id": "feed_ingestion_error", "last_completed": "2026-10-01"}
    )
    assert problem.detail == {"last_completed": "2026-10-01"}


def test_a_problem_reads_as_an_incident_of_its_own_monitor() -> None:
    row = notification()
    incident = row.problems[0].as_incident(row.publisher_id, row.publisher_name)

    assert incident.monitor_id == "single_feed_stall"
    assert incident.publisher_name == "Dummy Leisure"
    assert incident.days_open == 12
    assert StallDetail.model_validate(incident.detail).last_modified == date(2026, 9, 24)


@pytest.mark.parametrize(
    "problems",
    [None, "not json", {"not": "a list"}, 42],
    ids=["null", "bad-string", "object", "number"],
)
def test_unusable_problems_leave_the_row_readable(problems: object) -> None:
    row = notification(problems=problems)
    assert row.problems == ()
    assert row.publisher_name == "Dummy Leisure"


def test_problems_sent_as_a_json_string_are_decoded() -> None:
    row = notification(problems='[{"monitor_id": "dataset_stall", "days_open": 5}]')
    assert [p.monitor_id for p in row.problems] == ["dataset_stall"]


def test_items_in_problems_that_are_not_objects_are_skipped() -> None:
    row = notification(problems=[{"monitor_id": "dataset_stall"}, "stray", 7])
    assert len(row.problems) == 1


def test_null_columns_fall_back_to_their_defaults() -> None:
    row = notification(monitors=None, publisher_name=None, status=None)
    assert row.monitors == ()
    assert row.publisher_name == ""
    assert row.status == ""


def test_a_row_without_an_id_is_rejected() -> None:
    with pytest.raises(ValidationError):
        PublisherNotification.model_validate({"publisher_name": "No Id"})


def test_the_save_body_carries_every_field_and_the_evidence_untouched() -> None:
    raw = [{"monitor_id": "single_feed_stall", "unknown_to_us": {"kept": True}}]
    row = notification(problems=raw)

    payload = row.to_body().to_payload()

    assert payload["problems"] == raw
    assert payload["monitors"] == ["single_feed_stall", "feed_ingestion_error"]
    assert payload["date_contacted"] == "2026-10-01"
    assert payload["contact"] == "dummy.publisher@example.org"
    assert set(payload) == {
        "id",
        "publisher_id",
        "publisher_name",
        "dataset_url",
        "problem_count",
        "monitors",
        "oldest_days_open",
        "status",
        "stakeholder",
        "contact",
        "date_contacted",
        "notes",
        "problems",
        "outcomes",
    }


OUTCOME = {
    "incident_key": "dataset_orphaned_children:dataset:https://example.org/ds",
    "monitor_id": "dataset_orphaned_children",
    "resolution": "fixed",
    "recorded_on": "2026-12-01",
    "metrics": [
        {"metric": "orphan_items_recovered", "before": 1500, "after": 100, "value": 1400}
    ],
}


def test_outcomes_parse_and_go_back_exactly_as_read() -> None:
    raw = [{**OUTCOME, "unknown_to_us": 1}]
    row = notification(outcomes=raw)

    assert [o.resolution for o in row.outcomes] == ["fixed"]
    assert row.outcomes[0].metrics[0].value == 1400
    assert row.to_body().to_payload()["outcomes"] == raw


def test_outcomes_sent_as_a_json_string_are_decoded() -> None:
    row = notification(outcomes=json.dumps([OUTCOME]))
    assert row.outcomes[0].recorded_on == date(2026, 12, 1)


def test_a_row_without_outcomes_has_none_and_sends_null() -> None:
    row = notification(outcomes=None)
    assert row.outcomes == ()
    assert row.to_body().to_payload()["outcomes"] is None


def test_malformed_outcomes_are_skipped_not_fatal() -> None:
    bad_figure = {**OUTCOME, "recorded_on": "not a date"}
    stray_metric = {**OUTCOME, "metrics": ["stray", {"metric": "orphan_items_recovered"}]}
    row = notification(outcomes=[bad_figure, stray_metric, "stray", 7])

    assert len(row.outcomes) == 1
    assert [m.metric for m in row.outcomes[0].metrics] == ["orphan_items_recovered"]
    assert row.outcomes_raw == [bad_figure, stray_metric, "stray", 7]


def test_outcome_metrics_that_are_not_a_list_read_as_none() -> None:
    row = notification(outcomes=[{**OUTCOME, "metrics": "oops"}])
    assert row.outcomes[0].metrics == ()


def test_an_outcome_that_is_not_an_object_is_rejected() -> None:
    with pytest.raises(ValidationError):
        NotificationOutcome.model_validate("fixed")


def test_outcomes_that_are_not_a_list_read_as_none() -> None:
    row = notification(outcomes={"not": "a list"})
    assert row.outcomes == ()


def test_the_read_only_profile_parses_and_is_never_saved() -> None:
    row = notification(
        typical_opportunities=12500, opportunity_share=0.021, provider="app.bookteq.com"
    )
    assert row.typical_opportunities == 12500
    assert row.opportunity_share == pytest.approx(0.021)
    assert row.provider == "app.bookteq.com"
    payload = row.to_body().to_payload()
    assert not {"typical_opportunities", "opportunity_share", "provider"} & set(payload)


def test_a_row_from_an_api_without_the_profile_reads_it_as_unknown() -> None:
    row = notification(typical_opportunities=None)
    assert row.typical_opportunities is None
    assert row.opportunity_share is None
    assert row.provider is None


def test_summary_counts_stay_unknown_when_not_reported() -> None:
    summary = PublisherNotificationSummary.model_validate({"publishers": 7})
    assert summary.publishers == 7
    assert summary.alerts is None


# --- the coverage breakdown by local authority --------------------------------------------


def test_the_local_authority_breakdown_parses_with_nulls_kept() -> None:
    snapshot = CoverageSnapshot.model_validate(
        {
            "coverage_by_local_authority": [
                {
                    "local_authority_code": "E07000063",
                    "local_authority_name": "Lewes",
                    "sites_total": 62,
                    "coverage_pct": None,
                    "oa_venues": 6,
                    "undeclared": "ignored",
                }
            ]
        }
    )
    (lewes,) = snapshot.coverage_by_local_authority
    assert lewes.local_authority_code == "E07000063"
    assert lewes.sites_total == 62
    assert lewes.coverage_pct is None
    assert lewes.sites_matched is None


def test_a_snapshot_without_the_breakdown_has_none() -> None:
    assert CoverageSnapshot.model_validate({}).coverage_by_local_authority == ()


def test_a_null_breakdown_reads_as_none_rather_than_failing() -> None:
    snapshot = CoverageSnapshot.model_validate({"coverage_by_local_authority": None})
    assert snapshot.coverage_by_local_authority == ()


# --- the activity coverage figures --------------------------------------------------------


def test_both_the_labelled_and_the_linked_share_are_read() -> None:
    """They move independently, and which one the measure means is still unsettled."""
    summary = ActivityCoverageSummary.model_validate(
        load_sample("activity_coverage_summary")["data"]
    )
    assert summary.labelled_percentage == 65.5
    assert summary.linked_percentage == 53.6
    assert summary.linked_opportunities is not None


# --- the analytics summary ----------------------------------------------------------------


def test_the_analytics_summary_parses_its_flat_payload() -> None:
    summary = AnalyticsSummary.model_validate(load_sample("analytics_summary"))
    assert summary.number_of_facilities == 7708
    assert summary.number_of_publishers == 172
    assert summary.percentage_of_local_authorities == 68


def test_the_analytics_dateline_arrives_as_date_and_is_read_as_a_day() -> None:
    """That surface has no `meta`, so `date` is the whole provenance of its figures."""
    summary = AnalyticsSummary.model_validate(load_sample("analytics_summary"))
    assert summary.generated_at == datetime.fromisoformat("2026-11-25T03:19:42+00:00")
    assert summary.snapshot_date == date(2026, 11, 25)


def test_an_analytics_summary_with_no_dateline_has_no_day() -> None:
    assert AnalyticsSummary.model_validate({}).snapshot_date is None


def test_a_missing_analytics_figure_is_none_rather_than_zero() -> None:
    summary = AnalyticsSummary.model_validate({"number_of_facilities": None})
    assert summary.number_of_facilities is None


# --- metric snapshots ---------------------------------------------------------------------


def test_a_snapshot_page_parses_and_ignores_undeclared_keys() -> None:
    page = MetricSnapshotPage.model_validate(load_sample("metric_snapshots"))
    assert len(page.data) == 3
    assert page.meta.total == 3

    feeds, completeness, crawled = page.data
    assert (feeds.period, feeds.source, feeds.field) == (date(2026, 11, 1), "summary", "feeds")
    assert feeds.denominator is None
    assert completeness.value == 88.4231
    assert completeness.denominator == 242
    assert crawled.captured_at == datetime.fromisoformat("2026-12-01T07:14:02+00:00")


def test_a_captured_null_stays_null() -> None:
    """A figure the batch did not compute is stored as null, and null is not zero."""
    page = MetricSnapshotPage.model_validate(load_sample("metric_snapshots"))
    assert page.data[-1].value is None


def test_a_count_shares_the_column_with_a_rate_and_so_reads_as_a_float() -> None:
    page = MetricSnapshotPage.model_validate(load_sample("metric_snapshots"))
    assert page.data[0].value == 446


def test_an_empty_snapshot_page_has_no_rows() -> None:
    sample = load_sample("metric_snapshots")
    page = MetricSnapshotPage.model_validate({"data": [], "meta": sample["meta"]})
    assert page.data == ()


def test_a_measurement_sends_iso_dates_and_keeps_a_null_value() -> None:
    payload = MetricMeasurement(
        period=date(2026, 11, 1),
        source="ecosystem_growth",
        field="datasets_crawled",
        value=None,
        snapshot_date=date(2026, 11, 30),
    ).to_payload()

    assert payload["period"] == "2026-11-01"
    assert payload["snapshot_date"] == "2026-11-30"
    assert payload["value"] is None


def test_a_measurement_does_not_send_captured_at() -> None:
    """The store sets it on insert, and the API ignores it if a caller supplies one."""
    payload = MetricMeasurement(
        period=date(2026, 11, 1), source="summary", field="feeds", value=446
    ).to_payload()
    assert "captured_at" not in payload


def test_a_measurement_needs_a_period_a_source_and_a_field() -> None:
    with pytest.raises(ValidationError):
        MetricMeasurement.model_validate({"source": "summary", "field": "feeds", "value": 1})
