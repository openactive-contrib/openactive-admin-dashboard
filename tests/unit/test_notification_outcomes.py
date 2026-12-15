"""Outcomes of publisher outreach: the catalogue, the form's lines and what a save stores."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from outreach_factory import row
from stewards.api.models import NotificationProblem, PublisherNotification
from stewards.monitors import notification_outcomes as oc

TODAY = date(2026, 12, 14)
DATASET = "https://alpha.example/opendata"

ORPHANS: dict[str, Any] = {
    "monitor_id": "dataset_orphaned_children",
    "rule_id": "orphaned_children",
    "incident_key": f"dataset_orphaned_children:dataset:{DATASET}",
    "dataset_url": DATASET,
    "dataset_name": "Alpha data",
    "orphan_count": 1500,
    "missing_parent_count": 40,
}
STALL: dict[str, Any] = {
    "monitor_id": "single_feed_stall",
    "rule_id": "single_feed_stall",
    "incident_key": "single_feed_stall:feed:f1",
    "feed_id": "f1",
    "feed_name": "sessions",
    "feed_type": "ScheduledSession",
    "first_detected": "2026-11-01",
    "days_open": 12,
}
ORPHAN_LABEL = "Orphaned children · Alpha data"
STALL_LABEL = "Single-feed stalls · sessions"


def notification(*problems: dict[str, Any], **fields: Any) -> PublisherNotification:
    return row(problems=list(problems), **fields)


def line(label: str, **values: Any) -> dict[str, Any]:
    return {
        oc.PROBLEM: label,
        oc.RESOLUTION: values.get("resolution"),
        oc.METRIC: values.get("metric"),
        oc.BEFORE: values.get("before"),
        oc.AFTER: values.get("after"),
        oc.RECOVERED: None,
        oc.NOTE: values.get("note"),
    }


def build(
    target: PublisherNotification,
    *lines: dict[str, Any],
    status: str = "closed",
    contacted: date | None = None,
) -> tuple[list[Any] | None, list[str]]:
    return oc.build_outcomes(
        target, lines, status=status, date_contacted=contacted, today=TODAY
    )


# --- the catalogue -------------------------------------------------------------------------


def test_metric_ids_are_unique_and_name_what_was_recovered() -> None:
    ids = [metric.id for metric in oc.OUTCOME_METRICS]
    assert len(ids) == len(set(ids))
    assert all(metric_id.endswith("_recovered") for metric_id in ids)


def test_every_metric_is_offered_for_a_registered_monitor() -> None:
    from stewards.monitors.registry import get_monitor

    for metric in oc.OUTCOME_METRICS:
        for monitor_id in metric.monitors:
            get_monitor(monitor_id)


@pytest.mark.parametrize(
    ("metric_id", "before", "after", "recovered"),
    [
        ("failing_feeds_recovered", 3, 1, 2),
        ("orphan_items_recovered", 1500, 100, 1400),
        ("future_opportunities_recovered", 200, 950, 750),
        ("future_opportunities_recovered", 200, 200, 0),
    ],
)
def test_recovered_follows_the_metric_direction(
    metric_id: str, before: float, after: float, recovered: float
) -> None:
    metric = oc.get_metric(metric_id)
    assert metric is not None
    assert metric.recovered(before, after) == recovered


def test_the_metrics_offered_depend_on_the_monitor() -> None:
    assert [m.id for m in oc.metrics_for("dataset_orphaned_children")] == [
        "orphan_items_recovered",
        "missing_parents_recovered",
    ]
    assert [m.id for m in oc.metrics_for("dataset_future_decline")] == [
        "future_opportunities_recovered"
    ]
    assert oc.metrics_for("unknown_monitor") == ()


def test_before_is_prefilled_from_the_last_seen_figures() -> None:
    orphans = NotificationProblem.model_validate(ORPHANS)
    stall = NotificationProblem.model_validate(STALL)
    dataset_stall = NotificationProblem.model_validate(
        {"monitor_id": "dataset_stall", "dataset_url": DATASET, "feed_count": 4}
    )
    decline = NotificationProblem.model_validate(
        {"monitor_id": "dataset_future_decline", "dataset_url": DATASET, "current_total": 300}
    )
    get = oc.get_metric
    assert get("orphan_items_recovered").prefill(orphans) == 1500  # type: ignore[union-attr]
    assert get("missing_parents_recovered").prefill(orphans) == 40  # type: ignore[union-attr]
    assert get("failing_feeds_recovered").prefill(stall) == 1  # type: ignore[union-attr]
    assert get("failing_feeds_recovered").prefill(dataset_stall) == 4  # type: ignore[union-attr]
    future = get("future_opportunities_recovered")
    assert future is not None
    assert future.prefill(decline) == 300
    assert future.prefill(stall) is None


def test_a_prefill_for_an_unknown_monitor_or_missing_figure_is_blank() -> None:
    metric = oc.get_metric("orphan_items_recovered")
    assert metric is not None
    unknown = NotificationProblem.model_validate({"monitor_id": "gone", "orphan_count": 5})
    assert metric.prefill(unknown) is None
    no_count = NotificationProblem.model_validate({"monitor_id": "dataset_orphaned_children"})
    assert metric.prefill(no_count) is None


def test_metric_help_names_every_metric() -> None:
    text = oc.metric_help()
    assert all(metric.label in text for metric in oc.OUTCOME_METRICS)


# --- targets and the form --------------------------------------------------------------------


def test_targets_are_the_problems_then_outcomes_whose_problem_has_gone() -> None:
    gone = {
        "incident_key": "dataset_stall:dataset:https://b",
        "monitor_id": "dataset_stall",
        "resolution": "fixed",
    }
    target = notification(ORPHANS, STALL, outcomes=[gone])
    found = oc.targets(target)
    assert [t.label for t in found] == [
        ORPHAN_LABEL,
        STALL_LABEL,
        "Dataset-wide stalls · https://b (no longer on the row)",
    ]
    assert found[2].problem is None


def test_a_row_with_no_problems_has_no_targets_and_an_empty_form() -> None:
    target = notification()
    assert oc.targets(target) == ()
    assert oc.editor_frame(target).empty
    assert list(oc.editor_frame(target).columns) == list(oc.EDITOR_COLUMNS)


def test_two_problems_with_the_same_name_get_distinct_labels() -> None:
    other = {**STALL, "incident_key": "single_feed_stall:feed:f2", "feed_id": "f2"}
    labels = [t.label for t in oc.targets(notification(STALL, other))]
    assert labels == [STALL_LABEL, f"{STALL_LABEL} (2)"]


def test_a_problem_with_nothing_to_key_on_is_not_a_target() -> None:
    assert oc.targets(notification({"monitor_id": "dataset_stall"})) == ()


def test_the_form_starts_with_one_line_per_offered_metric() -> None:
    frame = oc.editor_frame(notification(ORPHANS, STALL))
    assert frame[oc.PROBLEM].tolist() == [ORPHAN_LABEL, ORPHAN_LABEL, STALL_LABEL, STALL_LABEL]
    assert frame[oc.METRIC].tolist() == [
        "Orphan items recovered",
        "Missing parents recovered",
        "Failing feeds recovered",
        "Future opportunities recovered",
    ]
    assert frame[oc.BEFORE].tolist()[:3] == [1500, 40, 1]
    assert frame[oc.RESOLUTION].isna().all()


def test_a_problem_with_no_metric_gets_one_blank_line() -> None:
    hand_typed = {"monitor_id": "gone_monitor", "feed_id": "x"}
    frame = oc.editor_frame(notification(hand_typed))
    assert len(frame) == 1
    assert frame[oc.METRIC].isna().all()


def test_the_form_shows_stored_outcomes_instead_of_the_defaults() -> None:
    stored = {
        "incident_key": ORPHANS["incident_key"],
        "monitor_id": "dataset_orphaned_children",
        "resolution": "fixed",
        "note": "parents restored",
        "metrics": [
            {"metric": "orphan_items_recovered", "before": 1500, "after": 100, "value": 1400},
            {"metric": "retired_metric", "before": 1, "after": 0, "value": 1},
        ],
    }
    bare = {
        "incident_key": STALL["incident_key"],
        "monitor_id": STALL["monitor_id"],
        "resolution": "no_response",
    }
    frame = oc.editor_frame(notification(ORPHANS, STALL, outcomes=[stored, bare]))
    assert frame[oc.RESOLUTION].tolist() == ["Fixed", "No response"]
    assert frame[oc.METRIC].tolist()[0] == "Orphan items recovered"
    assert frame[oc.RECOVERED].tolist()[0] == 1400
    assert frame[oc.NOTE].tolist()[0] == "parents restored"


# --- when outcomes are shown and required ---------------------------------------------------


def test_outcomes_are_shown_on_closing_once_resolved_or_when_recorded() -> None:
    open_row = notification(STALL)
    assert not oc.show_outcomes(open_row, "open")
    assert oc.show_outcomes(open_row, "closed")
    assert oc.show_outcomes(open_row, "excluded")
    resolved = notification({**STALL, "resolved_on": "2026-12-01"})
    assert oc.show_outcomes(resolved, "in_progress")
    recorded = notification(STALL, outcomes=[{"incident_key": "k", "resolution": "fixed"}])
    assert oc.show_outcomes(recorded, "open")


def test_closing_requires_every_problem_on_the_row() -> None:
    target = notification(ORPHANS, STALL)
    assert oc.required_keys(target, status="closed", date_contacted=None) == {
        ORPHANS["incident_key"],
        STALL["incident_key"],
    }
    assert oc.required_keys(target, status="open", date_contacted=TODAY) == frozenset()


def test_a_problem_that_has_left_the_row_is_never_required() -> None:
    gone = {"incident_key": "dataset_stall:dataset:https://b", "resolution": "fixed"}
    target = notification(outcomes=[gone])
    assert oc.required_keys(target, status="closed", date_contacted=None) == frozenset()


@pytest.mark.parametrize(
    ("contacted", "status", "required"),
    [
        (date(2026, 12, 1), "in_progress", True),  # told on the day it resolved
        (date(2026, 12, 5), "resolved", True),
        (date(2026, 11, 30), "in_progress", False),  # told before it resolved
        (None, "in_progress", False),
        (date(2026, 12, 5), "open", False),  # the job drops it unasked on an Open row
    ],
)
def test_a_resolved_problem_is_required_once_the_publisher_is_told(
    contacted: date | None, status: str, required: bool
) -> None:
    target = notification({**STALL, "resolved_on": "2026-12-01"}, ORPHANS)
    keys = oc.required_keys(target, status=status, date_contacted=contacted)
    assert keys == ({STALL["incident_key"]} if required else frozenset())


# --- building the stored outcomes -----------------------------------------------------------


def test_a_closing_save_stores_one_outcome_per_problem() -> None:
    target = notification(ORPHANS, {**STALL, "resolved_on": "2026-12-01"})
    outcomes, errors = build(
        target,
        line(
            ORPHAN_LABEL,
            resolution="Fixed",
            metric="Orphan items recovered",
            before=1500,
            after=100,
            note="parents restored",
        ),
        line(ORPHAN_LABEL, metric="Missing parents recovered", before=40),
        line(STALL_LABEL, resolution="Not fixed"),
    )
    assert errors == []
    assert outcomes == [
        {
            "incident_key": ORPHANS["incident_key"],
            "monitor_id": "dataset_orphaned_children",
            "rule_id": "orphaned_children",
            "resolution": "fixed",
            "note": "parents restored",
            "recorded_on": "2026-12-14",
            "metrics": [
                {
                    "metric": "orphan_items_recovered",
                    "before": 1500.0,
                    "after": 100.0,
                    "value": 1400.0,
                }
            ],
        },
        {
            "incident_key": STALL["incident_key"],
            "monitor_id": "single_feed_stall",
            "rule_id": "single_feed_stall",
            "resolution": "not_fixed",
            "resolved_on": "2026-12-01",
            "recorded_on": "2026-12-14",
            "metrics": [],
        },
    ]


def test_closing_without_a_resolution_is_refused() -> None:
    target = notification(ORPHANS, STALL)
    outcomes, errors = build(target, *oc.editor_frame(target).to_dict("records"))
    assert outcomes is None
    assert errors == [
        f"{ORPHAN_LABEL}: choose a resolution.",
        f"{STALL_LABEL}: choose a resolution.",
    ]


def test_excluding_defaults_every_problem_to_wont_fix() -> None:
    target = notification(STALL)
    outcomes, errors = build(target, status="excluded")
    assert errors == []
    assert outcomes is not None
    assert [o["resolution"] for o in outcomes] == ["wont_fix"]


def test_an_ordinary_save_with_nothing_recorded_stores_nothing() -> None:
    target = notification(ORPHANS, STALL)
    outcomes, errors = build(
        target, *oc.editor_frame(target).to_dict("records"), status="in_progress"
    )
    assert (outcomes, errors) == ([], [])


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        (
            [line("Not a problem", resolution="Fixed")],
            "Choose a problem on every outcome line.",
        ),
        (
            [line(STALL_LABEL, resolution="Mended")],
            f"{STALL_LABEL}: unknown resolution 'Mended'.",
        ),
        (
            [line(STALL_LABEL, resolution="Fixed", after=0, before=1)],
            f"{STALL_LABEL}: choose a metric for the figures 0.",
        ),
        (
            [
                line(
                    STALL_LABEL,
                    resolution="Fixed",
                    metric="Orphan items recovered",
                    before=1,
                    after=0,
                )
            ],
            f"{STALL_LABEL}: Orphan items recovered does not apply to this problem.",
        ),
        (
            [line(STALL_LABEL, resolution="Fixed", metric="Failing feeds recovered", after=0)],
            f"{STALL_LABEL}: enter the before figure for Failing feeds recovered.",
        ),
        (
            [
                line(
                    STALL_LABEL,
                    resolution="Fixed",
                    metric="Failing feeds recovered",
                    before=-1,
                    after=0,
                )
            ],
            f"{STALL_LABEL}: Failing feeds recovered figures cannot be negative.",
        ),
        (
            [
                line(
                    STALL_LABEL,
                    resolution="Fixed",
                    metric="Failing feeds recovered",
                    before=1,
                    after=0,
                ),
                line(STALL_LABEL, metric="Failing feeds recovered", before=1, after=1),
            ],
            f"{STALL_LABEL}: Failing feeds recovered is entered twice.",
        ),
        (
            [line(STALL_LABEL, resolution="Fixed"), line(STALL_LABEL, resolution="Not fixed")],
            f"{STALL_LABEL}: give one resolution, not several.",
        ),
        (
            [line(STALL_LABEL, metric="Failing feeds recovered", before=1, after=0)],
            f"{STALL_LABEL}: choose a resolution for these figures.",
        ),
        (
            [line(STALL_LABEL, note="chased twice")],
            f"{STALL_LABEL}: choose a resolution for these figures.",
        ),
    ],
)
def test_invalid_lines_are_refused_with_a_reason(
    lines: list[dict[str, Any]], message: str
) -> None:
    outcomes, errors = build(notification(STALL), *lines, status="in_progress")
    assert outcomes is None
    assert message in errors


def test_a_metric_line_without_an_after_figure_is_left_out() -> None:
    outcomes, errors = build(
        notification(STALL),
        line(STALL_LABEL, resolution="Fixed", metric="Failing feeds recovered", before=1),
    )
    assert errors == []
    assert outcomes is not None
    assert outcomes[0]["metrics"] == []


def test_a_zero_after_figure_is_recorded_not_treated_as_blank() -> None:
    outcomes, _ = build(
        notification(STALL),
        line(
            STALL_LABEL, resolution="Fixed", metric="Failing feeds recovered", before=1, after=0
        ),
    )
    assert outcomes is not None
    assert outcomes[0]["metrics"][0]["value"] == 1


def test_blank_lines_and_not_a_number_cells_are_ignored() -> None:
    blank = dict.fromkeys(oc.EDITOR_COLUMNS)
    nan_line = line(STALL_LABEL, resolution="Fixed", before=float("nan"), after="n/a")
    outcomes, errors = build(notification(STALL), blank, nan_line)
    assert errors == []
    assert outcomes is not None
    assert outcomes[0]["metrics"] == []


def test_an_unchanged_outcome_keeps_the_day_it_was_recorded() -> None:
    stored = {
        "incident_key": STALL["incident_key"],
        "monitor_id": "single_feed_stall",
        "resolution": "fixed",
        "recorded_on": "2026-12-01",
        "metrics": [{"metric": "failing_feeds_recovered", "before": 1, "after": 0, "value": 1}],
    }
    target = notification(STALL, outcomes=[stored])
    outcomes, _ = build(target, *oc.editor_frame(target).to_dict("records"))
    assert outcomes is not None
    assert outcomes[0]["recorded_on"] == "2026-12-01"

    changed = line(
        STALL_LABEL,
        resolution="Partly fixed",
        metric="Failing feeds recovered",
        before=1,
        after=0,
    )
    outcomes, _ = build(target, changed)
    assert outcomes is not None
    assert outcomes[0]["recorded_on"] == "2026-12-14"


def test_an_outcome_whose_problem_has_left_the_row_survives_a_save() -> None:
    gone = {
        "incident_key": "dataset_stall:dataset:https://b",
        "monitor_id": "dataset_stall",
        "resolution": "fixed",
        "recorded_on": "2026-11-20",
        "metrics": [],
    }
    stray = {"no_key": True}
    target = notification(STALL, outcomes=[stray, gone])
    outcomes, errors = build(
        target,
        *oc.editor_frame(target).to_dict("records"),
        line(STALL_LABEL, resolution="Fixed"),
    )
    assert errors == []
    assert outcomes is not None
    assert outcomes[0] == stray  # not the form's to change
    assert [o.get("incident_key") for o in outcomes[1:]] == [
        STALL["incident_key"],
        "dataset_stall:dataset:https://b",
    ]
    assert outcomes[2]["recorded_on"] == "2026-11-20"


def test_clearing_an_outcome_in_the_form_removes_it() -> None:
    stored = {
        "incident_key": STALL["incident_key"],
        "monitor_id": "single_feed_stall",
        "resolution": "fixed",
    }
    outcomes, errors = build(notification(STALL, outcomes=[stored]), status="in_progress")
    assert (outcomes, errors) == ([], [])


# --- impact -----------------------------------------------------------------------------------


def recorded(resolution: str, on: str, **values: float) -> dict[str, Any]:
    return {
        "incident_key": f"k-{resolution}-{on}",
        "resolution": resolution,
        "recorded_on": on,
        "metrics": [{"metric": metric, "value": value} for metric, value in values.items()],
    }


def test_impact_totals_count_fixed_problems_recorded_in_the_window() -> None:
    rows = [
        notification(
            outcomes=[
                recorded("fixed", "2026-12-14", orphan_items_recovered=1400),
                recorded(
                    "partly_fixed",
                    "2026-09-16",
                    orphan_items_recovered=100,
                    failing_feeds_recovered=1,
                ),  # the window's first day
                recorded("fixed", "2026-09-15", orphan_items_recovered=999),  # a day too early
                recorded("not_fixed", "2026-12-01", orphan_items_recovered=50),
                recorded("fixed", "2026-12-15", orphan_items_recovered=7),  # after today
                recorded("fixed", "2026-12-02", missing_parents_recovered=30),  # not a headline
            ]
        ),
        notification(outcomes=[{"incident_key": "k", "resolution": "fixed"}]),  # no date
    ]
    assert oc.impact_totals(rows, TODAY) == {
        "failing_feeds_recovered": 1,
        "future_opportunities_recovered": 0,
        "orphan_items_recovered": 1500,
    }


def test_impact_with_no_outcomes_is_zero_for_every_headline_metric() -> None:
    assert oc.impact_stats([], TODAY) == (
        ("failing feeds recovered", "0"),
        ("future opportunities recovered", "0"),
        ("orphan items recovered", "0"),
    )


def test_impact_stats_format_the_totals() -> None:
    rows = [
        notification(
            outcomes=[recorded("fixed", "2026-12-10", future_opportunities_recovered=12400)]
        )
    ]
    assert ("future opportunities recovered", "12,400") in oc.impact_stats(rows, TODAY)


def test_a_metric_declared_without_a_prefill_starts_blank() -> None:
    metric = oc.OutcomeMetric(
        id="x_recovered",
        label="X recovered",
        direction=oc.Direction.MORE,
        monitors=frozenset({"single_feed_stall"}),
        help="",
    )
    assert metric.prefill(NotificationProblem.model_validate(STALL)) is None


def test_a_dataset_problem_with_no_name_is_labelled_by_its_url() -> None:
    nameless = {"monitor_id": "dataset_stall", "dataset_url": DATASET}
    [target] = oc.targets(notification(nameless))
    assert target.label == f"Dataset-wide stalls · {DATASET}"
