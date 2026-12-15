"""Findings against the notification list: create, append, refresh, drop, and leave alone."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from outreach_factory import dataset_incident, feed_incident, row
from stewards.api.models import Incident, PublisherNotification
from stewards.outreach.decide import Finding, Snapshot, decide
from stewards.outreach.keys import incident_key, problem_payload
from stewards.outreach.reconcile import Create, Plan, Update, new_row_id, reconcile
from stewards.outreach.rules import RULES

TODAY = date(2026, 10, 6)
EARLIER = date(2026, 9, 30)
RULE = {rule.id: rule for rule in RULES}
STALL = dataset_incident("dataset_stall", 6)
STALL_KEY = "dataset_stall:dataset:https://alpha.example/opendata"
ALPHA_URL = "https://alpha.example/opendata"


def snap(*incidents: Incident) -> Snapshot:
    """Every monitor the rules read is present, as in a real run."""
    grouped: dict[str, list[Incident]] = {rule.monitor_id: [] for rule in RULES}
    for incident in incidents:
        grouped[incident.monitor_id].append(incident)
    return Snapshot({monitor: tuple(items) for monitor, items in grouped.items()})


def plan_for(snapshot: Snapshot, *rows: PublisherNotification) -> Plan:
    return reconcile(snapshot, decide(snapshot), rows, TODAY)


def stored(
    incident: Incident, *, on: date = EARLIER, rule_id: str | None = "r"
) -> dict[str, Any]:
    key = incident_key(incident)
    assert key is not None
    return problem_payload(incident, key=key, recorded_on=on, rule_id=rule_id)


def only(plan: Plan) -> Create | Update:
    [action] = plan.actions
    return action


# --- creating ------------------------------------------------------------------------------


def test_no_findings_and_no_rows_plan_nothing() -> None:
    assert plan_for(snap()) == Plan()


def test_a_new_publisher_gets_a_new_open_row() -> None:
    action = only(plan_for(snap(STALL)))
    assert isinstance(action, Create)
    body = action.body
    assert body.id == "pn_alpha-20261006"
    assert body.status == "open"
    assert body.publisher_id == "pub_alpha"
    assert body.publisher_name == "Alpha Leisure"
    assert body.notes is None
    assert body.dataset_url == "https://alpha.example/opendata"
    assert body.problem_count == 1
    assert body.monitors == ("dataset_stall",)
    assert body.oldest_days_open == 6
    assert body.contact is None
    [problem] = body.problems
    assert problem["incident_key"] == STALL_KEY
    assert problem["rule_id"] == "dataset_stall"
    assert problem["recorded_on"] == "2026-10-06"
    assert [f.rule.id for f in action.added] == ["dataset_stall"]


def test_two_findings_for_one_publisher_share_one_new_row() -> None:
    error = feed_incident(
        "feed_ingestion_error", "f1", 12, dataset_url="https://alpha.example/b"
    )
    action = only(plan_for(snap(STALL, error)))
    assert isinstance(action, Create)
    assert action.body.problem_count == 2
    assert action.body.monitors == ("feed_ingestion_error", "dataset_stall")
    assert action.body.oldest_days_open == 12


def test_a_closed_row_is_ignored_and_its_id_is_not_reused() -> None:
    closed = row("pn_alpha-20261006", status="closed", problems=[stored(STALL)])
    action = only(plan_for(snap(STALL), closed))
    assert isinstance(action, Create)
    assert action.body.id == "pn_alpha-20261006-2"


def test_new_row_ids_strip_the_publisher_prefix_and_count_up() -> None:
    assert new_row_id("pub_x", TODAY, set()) == "pn_x-20261006"
    assert new_row_id("x", TODAY, {"pn_x-20261006", "pn_x-20261006-2"}) == "pn_x-20261006-3"


# --- appending and refreshing --------------------------------------------------------------


def test_a_new_finding_is_appended_to_the_active_row() -> None:
    error = feed_incident(
        "feed_ingestion_error", "f1", 12, dataset_url="https://alpha.example/b"
    )
    active = row(problems=[stored(STALL)], notes="Called on Monday.")
    action = only(plan_for(snap(STALL, error), active))
    assert isinstance(action, Update)
    assert action.row is active
    assert [f.rule.id for f in action.added] == ["http_endpoint_failure"]
    assert action.refreshed == 1
    assert action.body.problem_count == 2
    assert action.body.notes == "Called on Monday."
    assert action.body.contact == "someone@alpha.example"
    assert action.body.status == "open"


def test_an_incident_already_on_an_active_row_is_not_raised_again() -> None:
    yesterday = dataset_incident("dataset_stall", 5)
    plan = plan_for(snap(STALL), row(problems=[stored(yesterday, rule_id="dataset_stall")]))
    [skipped] = plan.skipped
    assert skipped.reason == "already on pn_alpha"
    action = only(plan)
    assert isinstance(action, Update)
    assert action.added == ()
    [problem] = action.body.problems
    assert problem["days_open"] == 6
    assert problem["recorded_on"] == EARLIER.isoformat()
    assert problem["rule_id"] == "dataset_stall"


def test_an_unchanged_row_is_not_written() -> None:
    same = stored(STALL, rule_id="dataset_stall")
    plan = plan_for(snap(STALL), row(problems=[same], dataset_url=ALPHA_URL))
    assert plan.actions == ()
    assert len(plan.skipped) == 1


def test_an_open_incident_below_its_trigger_is_still_refreshed_not_dropped() -> None:
    young = dataset_incident("dataset_stall", 2)
    older = dataset_incident("dataset_stall", 1)
    action = only(plan_for(snap(young), row(problems=[stored(older)])))
    assert isinstance(action, Update)
    assert action.dropped == 0
    assert action.body.problems[0]["days_open"] == 2


def test_new_findings_go_to_the_earliest_active_row() -> None:
    old = row("pn_old", created_at=datetime(2026, 1, 1, tzinfo=UTC), problems=[])
    new = row("pn_new", created_at=datetime(2026, 5, 1, tzinfo=UTC), problems=[])
    undated = row("pn_undated", problems=[])
    action = only(plan_for(snap(STALL), undated, new, old))
    assert isinstance(action, Update)
    assert action.row is old


# --- dropping ------------------------------------------------------------------------------


def test_a_row_whose_problems_all_close_keeps_them_marked_and_is_flagged_once() -> None:
    problem = stored(STALL)
    active = row(problems=[problem], notes="Emailed.", dataset_url=ALPHA_URL)
    action = only(plan_for(snap(), active))
    assert isinstance(action, Update)
    assert action.dropped == 0
    assert action.stamped == 1
    assert action.resolved
    marked = {**problem, "resolved_on": "2026-10-06"}
    assert action.body.problems == [marked]
    assert action.body.problem_count == 1
    assert action.body.monitors == ("dataset_stall",)
    assert action.body.oldest_days_open is None
    assert (
        action.body.notes
        == "Emailed.\nAll problems resolved as of 2026-10-06; review and close."
    )
    assert action.body.status == "resolved"
    assert not action.reopened

    again = row(
        status="resolved",
        problems=[marked],
        notes=action.body.notes,
        dataset_url=ALPHA_URL,
        problem_count=1,
        monitors=["dataset_stall"],
    )
    assert plan_for(snap(), again).actions == ()


def test_a_row_with_no_problems_is_not_flagged() -> None:
    assert plan_for(snap(), row(problems=[])).actions == ()


def test_an_open_row_drops_a_closed_problem_while_another_is_still_open() -> None:
    error = feed_incident("feed_ingestion_error", "f1", 12, dataset_url=ALPHA_URL)
    active = row(problems=[stored(STALL), stored(error)], dataset_url=ALPHA_URL)
    action = only(plan_for(snap(error), active))
    assert isinstance(action, Update)
    assert action.dropped == 1
    assert action.stamped == 0
    assert action.refreshed == 1
    assert not action.resolved
    assert [p["monitor_id"] for p in action.body.problems] == ["feed_ingestion_error"]


def test_a_new_problem_on_an_all_resolved_open_row_drops_the_resolved_ones() -> None:
    gone = dataset_incident("dataset_stall", 6, dataset_url="https://alpha.example/old")
    marked = {**stored(gone), "resolved_on": "2026-10-01"}
    waiting = row(problems=[marked], dataset_url=ALPHA_URL)
    action = only(plan_for(snap(STALL), waiting))
    assert isinstance(action, Update)
    assert action.dropped == 1
    assert not action.resolved
    assert [f.rule.id for f in action.added] == ["dataset_stall"]
    assert [p["incident_key"] for p in action.body.problems] == [STALL_KEY]


def test_a_hand_typed_problem_keeps_the_row_open() -> None:
    unmanaged = {"monitor_id": "feed_quality", "feed_id": "q1"}
    action = only(plan_for(snap(), row(problems=[unmanaged, stored(STALL)])))
    assert isinstance(action, Update)
    assert action.dropped == 1
    assert not action.resolved
    assert action.body.problems == [unmanaged]


def test_the_resolved_note_starts_the_notes_when_there_were_none() -> None:
    action = only(plan_for(snap(), row(problems=[stored(STALL)])))
    assert isinstance(action, Update)
    assert action.body.notes == "All problems resolved as of 2026-10-06; review and close."


def test_an_in_progress_row_marks_a_closed_problem_resolved_and_keeps_it() -> None:
    problem = stored(STALL)
    working = row(
        status="in_progress", problems=[problem], notes="Emailed.", dataset_url=ALPHA_URL
    )
    action = only(plan_for(snap(), working))
    assert isinstance(action, Update)
    assert action.stamped == 1
    assert action.dropped == 0
    assert action.resolved
    assert action.body.problems == [{**problem, "resolved_on": "2026-10-06"}]
    assert action.body.problem_count == 1
    assert action.body.monitors == ("dataset_stall",)
    assert action.body.oldest_days_open is None
    assert (
        action.body.notes
        == "Emailed.\nAll problems resolved as of 2026-10-06; review and close."
    )
    assert action.body.status == "resolved"


def test_the_job_sends_the_stewards_outcomes_back_untouched() -> None:
    outcomes = [
        {
            "incident_key": STALL_KEY,
            "resolution": "fixed",
            "metrics": [{"metric": "failing_feeds_recovered", "before": 1, "after": 0}],
            "unknown_to_us": True,
        }
    ]
    working = row(
        status="in_progress",
        problems=[stored(STALL)],
        dataset_url=ALPHA_URL,
        outcomes=outcomes,
    )
    action = only(plan_for(snap(), working))
    assert isinstance(action, Update)
    assert action.body.status == "resolved"
    assert action.body.outcomes == outcomes


def test_an_already_all_resolved_in_progress_row_is_set_resolved_without_rewriting() -> None:
    marked = {**stored(STALL), "resolved_on": "2026-10-01"}
    working = row(
        status="in_progress",
        problems=[marked],
        dataset_url=ALPHA_URL,
        date_contacted="2026-09-30",
        oldest_days_open=None,
        problem_count=1,
        monitors=["dataset_stall"],
    )
    action = only(plan_for(snap(), working))
    assert isinstance(action, Update)
    assert action.resolved
    assert action.stamped == 0
    assert action.body.problems == [marked]
    assert action.body.status == "resolved"
    assert action.body.notes == "All problems resolved as of 2026-10-06; review and close."


def test_a_resolved_problem_is_dropped_once_the_publisher_has_been_told() -> None:
    marked = {**stored(STALL), "resolved_on": "2026-10-01"}
    error = feed_incident("feed_ingestion_error", "f1", 12, dataset_url=ALPHA_URL)
    for contacted in ("2026-10-01", "2026-10-03"):
        working = row(
            status="in_progress",
            problems=[marked, stored(error)],
            dataset_url=ALPHA_URL,
            date_contacted=contacted,
        )
        action = only(plan_for(snap(error), working))
        assert isinstance(action, Update)
        assert action.dropped == 1
        assert action.stamped == 0
        assert not action.resolved
        assert [p["monitor_id"] for p in action.body.problems] == ["feed_ingestion_error"]
        assert action.body.status == "in_progress"


def test_a_resolved_row_keeps_its_problems_after_the_publisher_is_told() -> None:
    marked = {**stored(STALL), "resolved_on": "2026-10-01"}
    waiting = row(
        status="resolved",
        problems=[marked],
        dataset_url=ALPHA_URL,
        date_contacted="2026-10-03",
        problem_count=1,
        monitors=["dataset_stall"],
    )
    assert plan_for(snap(), waiting).actions == ()


def test_a_status_the_steward_chose_is_left_alone_when_nothing_changes() -> None:
    marked = {**stored(STALL), "resolved_on": "2026-10-01"}
    for status in ("closed", " Resolved "):
        kept = row(
            status=status,
            problems=[marked],
            dataset_url=ALPHA_URL,
            problem_count=1,
            monitors=["dataset_stall"],
        )
        assert plan_for(snap(), kept).actions == ()


@pytest.mark.parametrize(
    ("contacted", "status", "dropped"),
    # Contacted before the other problem resolved: it stays until the publisher is told.
    [(None, "open", 1), ("2026-09-30", "in_progress", 0)],
)
def test_a_resolved_row_with_a_problem_back_returns_to_work(
    contacted: str | None, status: str, dropped: int
) -> None:
    other = dataset_incident("dataset_stall", 6, dataset_url="https://alpha.example/old")
    back = {**stored(STALL), "resolved_on": "2026-10-01"}
    still = {**stored(other), "resolved_on": "2026-10-01"}
    waiting = row(
        status="resolved",
        problems=[back, still],
        dataset_url=ALPHA_URL,
        date_contacted=contacted,
    )
    action = only(plan_for(snap(STALL), waiting))
    assert isinstance(action, Update)
    assert action.reopened
    assert not action.resolved
    assert action.refreshed == 1
    assert action.dropped == dropped
    assert action.body.status == status
    assert "resolved_on" not in action.body.problems[0]
    assert action.body.notes is None


def test_a_new_problem_for_a_resolved_publisher_goes_on_its_row_and_reopens_it() -> None:
    gone = dataset_incident("dataset_stall", 6, dataset_url="https://alpha.example/old")
    waiting = row(
        status="resolved",
        problems=[{**stored(gone), "resolved_on": "2026-10-01"}],
        dataset_url=ALPHA_URL,
    )
    action = only(plan_for(snap(STALL), waiting))
    assert isinstance(action, Update)
    assert action.reopened
    assert [f.rule.id for f in action.added] == ["dataset_stall"]
    assert action.body.status == "open"
    assert [p["incident_key"] for p in action.body.problems] == [STALL_KEY]


def test_a_resolved_problem_reopening_is_refreshed_and_loses_its_mark() -> None:
    marked = {**stored(STALL), "resolved_on": "2026-10-01"}
    working = row(status="in_progress", problems=[marked], dataset_url=ALPHA_URL)
    action = only(plan_for(snap(STALL), working))
    assert isinstance(action, Update)
    assert action.refreshed == 1
    assert action.stamped == 0
    [problem] = action.body.problems
    assert "resolved_on" not in problem
    assert problem["recorded_on"] == EARLIER.isoformat()
    assert action.body.oldest_days_open == 6


def test_an_in_progress_row_still_refreshes_open_problems_and_takes_new_ones() -> None:
    gone = feed_incident("single_feed_stall", "f9", 30, dataset_url="https://alpha.example/c")
    error = feed_incident(
        "feed_ingestion_error", "f1", 12, dataset_url="https://alpha.example/b"
    )
    older = dataset_incident("dataset_stall", 5)
    kept = stored(gone)
    working = row(status=" In_Progress ", problems=[kept, stored(older)])
    action = only(plan_for(snap(STALL, error), working))
    assert isinstance(action, Update)
    assert action.dropped == 0
    assert action.refreshed == 1
    assert action.stamped == 1
    assert not action.resolved
    assert [f.rule.id for f in action.added] == ["http_endpoint_failure"]
    assert action.body.problems[0] == {**kept, "resolved_on": "2026-10-06"}
    assert action.body.problems[1]["days_open"] == 6
    assert action.body.problem_count == 3
    # The resolved stall stopped at 30 days; the row is as old as its open problems.
    assert action.body.oldest_days_open == 12
    assert action.body.status == " In_Progress "


# --- dataset url ---------------------------------------------------------------------------


def test_a_row_without_a_dataset_url_has_it_filled_from_its_problems() -> None:
    same = stored(STALL, rule_id="dataset_stall")
    action = only(plan_for(snap(STALL), row(problems=[same], notes="Emailed.")))
    assert isinstance(action, Update)
    assert action.body.dataset_url == ALPHA_URL
    assert action.body.problems == [same]
    assert action.body.notes == "Emailed."


def test_a_stored_dataset_url_is_kept_when_the_problems_point_elsewhere() -> None:
    action = only(plan_for(snap(STALL), row(dataset_url="https://alpha.example/other")))
    assert isinstance(action, Update)
    assert action.body.dataset_url == "https://alpha.example/other"


def test_a_row_whose_problems_name_no_dataset_stays_without_one() -> None:
    unmanaged = {"monitor_id": "feed_quality", "feed_id": "q1"}
    assert plan_for(snap(), row(problems=[unmanaged, "free text"])).actions == ()


def test_a_new_row_with_no_dataset_url_leaves_it_empty() -> None:
    error = feed_incident("feed_ingestion_error", "f1", 12, dataset_url=None)
    action = only(plan_for(snap(error)))
    assert isinstance(action, Create)
    assert action.body.dataset_url is None


# --- excluded --------------------------------------------------------------------------------


def test_an_excluded_dataset_is_not_raised_again() -> None:
    held = row("pn_alpha-20261001", status="excluded", problems=[stored(STALL)])
    plan = plan_for(snap(STALL), held)
    assert plan.actions == ()
    [skipped] = plan.skipped
    assert skipped.reason == "excluded on pn_alpha-20261001"


def test_an_excluded_dataset_holds_back_other_monitors_too() -> None:
    held = row("pn_held", status="excluded", dataset_url=ALPHA_URL, problems=[])
    error = feed_incident("feed_ingestion_error", "f1", 12, dataset_url=ALPHA_URL)
    plan = plan_for(snap(error), held)
    assert plan.actions == ()
    assert [s.reason for s in plan.skipped] == ["excluded on pn_held"]


def test_an_excluded_row_holds_back_only_its_own_datasets() -> None:
    held = row("pn_held", status="excluded", problems=[stored(STALL)])
    other = feed_incident(
        "feed_ingestion_error", "f1", 12, dataset_url="https://alpha.example/other"
    )
    plan = plan_for(snap(STALL, other), held)
    action = only(plan)
    assert isinstance(action, Create)
    assert [f.rule.id for f in action.added] == ["http_endpoint_failure"]
    assert [s.reason for s in plan.skipped] == ["excluded on pn_held"]


def test_an_excluded_problem_with_no_dataset_is_matched_by_its_key() -> None:
    error = feed_incident("feed_ingestion_error", "f1", 12, dataset_url=None)
    held = row("pn_held", status=" Excluded ", problems=[stored(error), "free text"])
    plan = plan_for(snap(error), held)
    assert plan.actions == ()
    assert [s.reason for s in plan.skipped] == ["excluded on pn_held"]


def test_an_excluded_row_with_unreadable_problems_still_holds_its_dataset() -> None:
    held = row("pn_held", status="excluded", dataset_url=ALPHA_URL, problems={"x": 1})
    assert plan_for(snap(STALL), held).actions == ()


def test_lifting_the_exclusion_raises_the_dataset_again() -> None:
    for status in ("closed", "Closed"):
        lifted = row("pn_alpha-20261001", status=status, problems=[stored(STALL)])
        action = only(plan_for(snap(STALL), lifted))
        assert isinstance(action, Create)


def test_a_closed_row_is_never_touched() -> None:
    assert plan_for(snap(), row(status="closed", problems=[stored(STALL)])) == Plan()


# --- leaving alone -------------------------------------------------------------------------


def test_problems_the_job_cannot_recognise_are_kept_verbatim() -> None:
    unmanaged = {"monitor_id": "feed_quality", "feed_id": "q1", "note": "typed by hand"}
    no_key = {"monitor_id": "dataset_stall", "note": "no url"}
    problems = [unmanaged, no_key, "free text", stored(STALL)]
    action = only(plan_for(snap(), row(problems=problems)))
    assert isinstance(action, Update)
    assert action.body.problems == [unmanaged, no_key, "free text"]
    assert action.body.problem_count == 2
    assert action.body.monitors == ("feed_quality", "dataset_stall")
    assert not action.resolved


def test_a_hand_typed_problem_is_recognised_and_refreshed() -> None:
    error = feed_incident("feed_ingestion_error", "f1", 12)
    typed = {"monitor_id": "feed_ingestion_error", "feed_id": "f1", "days_open": 3}
    plan = plan_for(snap(error), row(problems=[typed]))
    assert [s.reason for s in plan.skipped] == ["already on pn_alpha"]
    action = only(plan)
    assert isinstance(action, Update)
    [problem] = action.body.problems
    assert problem["days_open"] == 12
    assert problem["recorded_on"] == TODAY.isoformat()
    assert "rule_id" not in problem


def test_a_row_whose_problems_are_unreadable_holds_back_its_publisher() -> None:
    broken = row(problems={"not": "a list"})
    plan = plan_for(snap(STALL), broken)
    assert plan.actions == ()
    assert plan.unreadable == ("pn_alpha",)
    assert plan.skipped[0].reason == "the publisher's active row has unreadable problems"


def test_a_row_with_null_problems_reads_as_empty() -> None:
    action = only(plan_for(snap(STALL), row(problems=None)))
    assert isinstance(action, Update)
    assert action.body.problem_count == 1


# --- findings that are not raised ----------------------------------------------------------


def test_suppressed_and_unkeyed_findings_are_reported_not_raised() -> None:
    orphans = dataset_incident("dataset_orphaned_children", orphan_share=0.4)
    error = feed_incident("feed_ingestion_error", "f1", 10)
    unkeyed = dataset_incident("dataset_stall", 9, dataset_url=None)
    plan = plan_for(snap(orphans, error, unkeyed))
    reasons = {s.finding.rule.id: s.reason for s in plan.skipped}
    assert reasons == {
        "orphaned_children": "suppressed by http_endpoint_failure on the same dataset",
        "dataset_stall": "no feed id or dataset URL to recognise it by",
    }
    action = only(plan)
    assert action.body.monitors == ("feed_ingestion_error",)


def test_a_finding_for_an_unnamed_publisher_is_not_raised() -> None:
    unnamed = dataset_incident(
        "dataset_stall", 6, publisher_id="pub_unknown", publisher_name=""
    )
    blank = dataset_incident(
        "dataset_stall", 6, dataset_url="https://b.example", publisher_id=""
    )
    plan = plan_for(snap(unnamed, blank))
    assert plan.actions == ()
    assert [s.reason for s in plan.skipped] == ["the publisher is not identified"] * 2


def test_the_same_incident_twice_in_one_run_is_raised_once() -> None:
    finding = Finding(RULE["dataset_stall"], STALL, STALL_KEY, None)
    plan = reconcile(snap(STALL), (finding, finding), (), TODAY)
    assert only(plan).body.problem_count == 1
    assert plan.skipped[0].reason == "already on the new row for Alpha Leisure"


def test_actions_are_ordered_by_publisher_name() -> None:
    def stall(publisher: str, name: str) -> Incident:
        return dataset_incident(
            "dataset_stall",
            6,
            dataset_url=f"https://{publisher}.example",
            publisher_id=f"pub_{publisher}",
            publisher_name=name,
        )

    bravo = row("pn_b", publisher_id="pub_b", publisher_name="Bravo", problems=[])
    plan = plan_for(snap(stall("z", "zed"), stall("b", "Bravo"), STALL), bravo)
    assert [a.publisher_name for a in plan.actions] == ["Alpha Leisure", "Bravo", "zed"]


# --- the publisher's own reply ---------------------------------------------------------------
#
# The reply columns are read-only to the job, as they are to a steward: `to_body()` sends
# none of them. The note is the only way what the publisher claimed reaches the row's notes.


def fixed_reply(**fields: Any) -> dict[str, Any]:
    return {
        "responded_at": "2026-10-05T09:14:02Z",
        "response_status": "fixed",
        "fix_by": "2026-10-04",
        **fields,
    }


def test_a_publisher_reported_fix_is_noted_on_the_row() -> None:
    working = row(status="in_progress", problems=[stored(STALL)], **fixed_reply())
    action = only(plan_for(snap(STALL), working))
    assert isinstance(action, Update)
    assert action.body.notes == "Publisher said fixed on 2026-10-04."


def test_the_note_is_added_once_and_not_on_every_run() -> None:
    """The second run has nothing else to change either, so it plans no action at all."""
    said = "Publisher said fixed on 2026-10-04."
    settled = row(
        status="in_progress",
        problems=[stored(STALL)],
        notes=said,
        dataset_url=ALPHA_URL,
        problem_count=1,
        monitors=["dataset_stall"],
        oldest_days_open=6,
        **fixed_reply(),
    )
    assert plan_for(snap(STALL), settled).actions == ()


def test_the_note_joins_the_steward_s_own_notes() -> None:
    working = row(
        status="in_progress", problems=[stored(STALL)], notes="Emailed.", **fixed_reply()
    )
    action = only(plan_for(snap(STALL), working))
    assert isinstance(action, Update)
    assert action.body.notes == "Emailed.\nPublisher said fixed on 2026-10-04."


def test_a_reported_fix_with_no_date_is_not_noted() -> None:
    """ "Fixed" with no date is a claim about nothing in particular, and the day we heard
    it is not the day they fixed it."""
    working = row(
        status="in_progress",
        problems=[stored(STALL)],
        dataset_url=ALPHA_URL,
        problem_count=1,
        monitors=["dataset_stall"],
        oldest_days_open=6,
        **fixed_reply(fix_by=None),
    )
    assert plan_for(snap(STALL), working).actions == ()


def test_a_promise_to_fix_is_not_a_report_of_one() -> None:
    working = row(
        status="in_progress",
        problems=[stored(STALL)],
        dataset_url=ALPHA_URL,
        problem_count=1,
        monitors=["dataset_stall"],
        oldest_days_open=6,
        **fixed_reply(response_status="fixing", fix_by="2026-11-01"),
    )
    assert plan_for(snap(STALL), working).actions == ()


def test_the_note_never_sends_a_reply_column_back() -> None:
    working = row(status="in_progress", problems=[stored(STALL)], **fixed_reply())
    action = only(plan_for(snap(STALL), working))
    assert isinstance(action, Update)
    sent = action.body.model_dump()
    assert not [key for key in sent if key.startswith(("jira_", "response_"))]
    assert "fix_by" not in sent
