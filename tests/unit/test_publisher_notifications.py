"""The notification alert rule, matching the API's `alerts` count."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import unquote

import pytest

from stewards.api.models import PublisherNotification, PublisherNotificationSummary
from stewards.monitors.overview import NavBadge
from stewards.monitors.publisher_notifications import (
    COLUMNS,
    FOLLOW_UP_DAYS,
    NOTES_MAX,
    PLATFORM_NAMES,
    PUBLISHER_LINK_TEXT,
    REPLY,
    REPLY_DUE_DAYS,
    REPLY_FILTERS,
    STATUSES,
    alert_reasons,
    apply_edits,
    apply_filters,
    attention_label,
    created_text,
    filter_options,
    has_alert,
    has_reply,
    help_reason,
    importance_text,
    needs_seasonal_check,
    open_badge,
    organisation_mismatch,
    platform_label,
    problem_alert,
    problem_frame,
    problems_json,
    promised_fix_ahead,
    promised_fix_overdue,
    publisher_link,
    reply_answer_frame,
    reply_facts,
    reply_filter_label,
    reply_label,
    reply_stats,
    reply_tone,
    reply_unreadable,
    resolution_alert,
    sort_rows,
    summary_stats,
    to_dataframe,
    tone_frame,
)
from stewards.monitors.thresholds import Tone
from stewards.monitors.transforms import EMPTY

TODAY = date(2026, 10, 13)


def row(**overrides: Any) -> PublisherNotification:
    """A contacted, in-progress row with no problems: no alert unless a test adds one."""
    payload: dict[str, Any] = {
        "id": "pn_dummy",
        "publisher_name": "Dummy Leisure",
        "status": "in_progress",
        "date_contacted": TODAY.isoformat(),
        "problems": [],
    }
    return PublisherNotification.model_validate({**payload, **overrides})


def replied(**overrides: Any) -> PublisherNotification:
    """A row whose publisher answered: fixing, acknowledged, from their own organisation."""
    payload: dict[str, Any] = {
        "responded_at": "2026-10-11T09:14:02Z",
        "response_status": "fixing",
        "acknowledged": True,
        "fix_by": "2026-10-20",
        "response_organisation": "Dummy Leisure",
        "jira_key": "OAT-9",
        "jira_url": "https://theodi.atlassian.net/browse/OAT-9",
    }
    return row(**{**payload, **overrides})


def problem(monitor_id: str, days_open: int, feed_type: str = "Slot") -> dict[str, Any]:
    return {"monitor_id": monitor_id, "days_open": days_open, "feed_type": feed_type}


def test_seasonal_check_only_for_a_future_decline() -> None:
    assert needs_seasonal_check(row(problems=[problem("dataset_future_decline", 15)]))
    assert not needs_seasonal_check(row(problems=[problem("dataset_stall", 6)]))
    assert not needs_seasonal_check(row())


def test_quiet_row_has_no_alert() -> None:
    assert alert_reasons(row(), TODAY) == ()


def test_never_contacted_alerts() -> None:
    assert alert_reasons(row(date_contacted=None), TODAY) == ("Never contacted",)


@pytest.mark.parametrize(
    ("days_ago", "expected"),
    [(FOLLOW_UP_DAYS, False), (FOLLOW_UP_DAYS + 1, True)],
)
def test_follow_up_is_strictly_older_than_five_days(days_ago: int, expected: bool) -> None:
    contacted = date.fromordinal(TODAY.toordinal() - days_ago).isoformat()
    assert has_alert(row(date_contacted=contacted), TODAY) is expected


@pytest.mark.parametrize("status", ["closed", "Closed", "something_else"])
def test_inactive_rows_never_alert(status: str) -> None:
    stale = row(status=status, date_contacted=None, problems=[problem("dataset_stall", 30)])
    assert alert_reasons(stale, TODAY) == ()


def test_status_is_read_case_insensitively() -> None:
    assert has_alert(row(status=" Open ", date_contacted=None), TODAY)


@pytest.mark.parametrize(
    ("monitor_id", "threshold"),
    [("dataset_stall", 5), ("single_feed_stall", 10), ("feed_ingestion_error", 10)],
)
def test_problem_alerts_at_its_slack_threshold(monitor_id: str, threshold: int) -> None:
    assert not has_alert(row(problems=[problem(monitor_id, threshold - 1)]), TODAY)
    assert has_alert(row(problems=[problem(monitor_id, threshold)]), TODAY)


def test_single_feed_stall_only_counts_slot_and_scheduled_session() -> None:
    facility = problem("single_feed_stall", 30, feed_type="FacilityUse")
    session = problem("single_feed_stall", 30, feed_type="ScheduledSession")
    assert not has_alert(row(problems=[facility]), TODAY)
    assert has_alert(row(problems=[session]), TODAY)


def test_monitor_without_a_slack_check_never_alerts() -> None:
    assert not has_alert(row(problems=[problem("feed_quality", 99)]), TODAY)


def test_reasons_name_every_cause() -> None:
    busy = row(date_contacted=None, problems=[problem("dataset_stall", 7)])
    assert alert_reasons(busy, TODAY) == (
        "Never contacted",
        "Dataset-wide stalls: 7 days without new data",
    )


# --- table, filters and KPIs --------------------------------------------------------------


def listing() -> list[PublisherNotification]:
    return [
        row(id="pn_a", publisher_name="Alpha", oldest_days_open=3),
        row(id="pn_b", publisher_name="Bravo", oldest_days_open=20),
        row(id="pn_c", publisher_name="Charlie", date_contacted=None, oldest_days_open=1),
        row(
            id="pn_d",
            publisher_name="Delta",
            status="closed",
            stakeholder="Council",
            provider="app.bookteq.com",
        ),
    ]


def test_sort_puts_alerts_first_then_oldest() -> None:
    ordered = sort_rows(listing(), TODAY)
    assert [r.id for r in ordered] == ["pn_c", "pn_b", "pn_a", "pn_d"]


def test_closed_rows_are_hidden_unless_asked_for() -> None:
    assert "pn_d" not in [r.id for r in apply_filters(listing())]
    assert "pn_d" in [r.id for r in apply_filters(listing(), show_closed=True)]


def test_filters_combine() -> None:
    kept = apply_filters(listing(), search="  BRA ", status="in_progress")
    assert [r.id for r in kept] == ["pn_b"]
    assert apply_filters(listing(), stakeholder="Council", show_closed=True)[0].id == "pn_d"


def test_filter_options_skip_blanks() -> None:
    assert filter_options(listing()) == (["closed", "in_progress"], ["Council"], ["Bookteq"])


def test_filter_options_of_an_empty_list_are_empty() -> None:
    assert filter_options([]) == ([], [], [])


def test_the_platform_filter_matches_the_label_and_skips_rows_without_one() -> None:
    rows = [
        row(id="pn_a", provider="app.bookteq.com"),
        row(id="pn_b", provider="opendata.leisurecloud.live"),
        row(id="pn_c"),
    ]
    assert [r.id for r in apply_filters(rows, platform="Bookteq")] == ["pn_a"]
    assert apply_filters(rows, platform="Legend") == []
    assert [r.id for r in apply_filters(rows)] == ["pn_a", "pn_b", "pn_c"]


def test_search_also_matches_the_platform() -> None:
    rows = [row(id="pn_a", provider="opendata.leisurecloud.live"), row(id="pn_b")]
    assert [r.id for r in apply_filters(rows, search="leisurecloud")] == ["pn_a"]


# --- publisher size and platform ----------------------------------------------------------


def test_a_known_host_reads_as_its_platform_name() -> None:
    assert platform_label("app.bookteq.com") == "Bookteq"
    assert set(PLATFORM_NAMES.values()) >= {"Bookteq", "LeisureCloud", "Legend"}


def test_an_unknown_host_shows_as_is_and_none_is_em_dash() -> None:
    assert platform_label("new.platform.example") == "new.platform.example"
    assert platform_label(None) == EMPTY
    assert platform_label("") == EMPTY


def test_importance_text_gives_the_size_and_share() -> None:
    sized = row(typical_opportunities=78929, opportunity_share=0.0908)
    assert importance_text(sized) == (
        "Typical opportunities: 78,929 (9.1% of all publishers), median of the last 120 days"
    )


def test_importance_text_without_a_share_leaves_it_out() -> None:
    assert importance_text(row(typical_opportunities=0)) == (
        "Typical opportunities: 0, median of the last 120 days"
    )


def test_no_importance_text_without_a_figure() -> None:
    assert importance_text(row(opportunity_share=0.5)) is None


def test_the_size_cell_is_numeric_and_blank_when_unknown() -> None:
    rows = [
        row(id="pn_a", typical_opportunities=12500, provider="app.bookteq.com"),
        row(id="pn_b"),
    ]
    frame = to_dataframe(rows, TODAY)
    assert frame.iloc[0]["Typical opportunities"] == 12500
    assert frame["Typical opportunities"].isna().tolist() == [False, True]
    assert list(frame["Platform"]) == ["Bookteq", EMPTY]
    assert list(tone_frame(rows, TODAY)["Typical opportunities"]) == ["", ""]


def test_table_and_tones_line_up() -> None:
    rows = sort_rows(listing(), TODAY)
    frame, tones = to_dataframe(rows, TODAY), tone_frame(rows, TODAY)

    assert list(frame.columns) == list(COLUMNS) == list(tones.columns)
    assert list(frame.columns)[:4] == [
        "Publisher",
        "Typical opportunities",
        "Platform",
        "Needs attention",
    ]
    assert "Responsible" in frame.columns
    assert len(frame) == len(tones) == 4
    assert tones.iloc[1]["Oldest open"] == Tone.RED.value
    assert tones.iloc[3]["Status"] == Tone.GREEN.value


def test_the_attention_cell_names_each_kind_of_alert_once_and_is_red() -> None:
    busy = row(
        date_contacted=None,
        problems=[
            problem("dataset_stall", 7),
            problem("feed_ingestion_error", 12),
            {**problem("dataset_stall", 3), "resolved_on": "2026-10-12"},
        ],
    )
    quiet = row()
    frame, tones = to_dataframe([busy, quiet], TODAY), tone_frame([busy, quiet], TODAY)
    assert list(frame["Needs attention"]) == [
        "Never contacted · Past threshold · Tell publisher",
        EMPTY,
    ]
    assert list(tones["Needs attention"]) == [Tone.RED.value, ""]


def test_the_attention_cell_reads_follow_up_and_ignores_closed_rows() -> None:
    stale = row(date_contacted=(TODAY - timedelta(days=FOLLOW_UP_DAYS + 1)).isoformat())
    assert attention_label(stale, TODAY) == "Follow up"
    on_the_day = row(date_contacted=(TODAY - timedelta(days=FOLLOW_UP_DAYS)).isoformat())
    assert attention_label(on_the_day, TODAY) == EMPTY
    assert attention_label(row(status="closed", date_contacted=None), TODAY) == EMPTY


def test_the_publisher_cell_links_the_dataset_and_shows_the_name() -> None:
    linked = row(publisher_name="Ice Leisure (harlow)", dataset_url="https://ice.example/oa")
    cell = to_dataframe([linked], TODAY).iloc[0]["Publisher"]
    assert cell == "https://ice.example/oa#Ice%20Leisure%20%28harlow%29"
    [shown] = re.fullmatch(PUBLISHER_LINK_TEXT, cell).groups()  # type: ignore[union-attr]
    assert unquote(shown) == "Ice Leisure (harlow)"


def test_a_name_with_a_hash_still_shows_whole() -> None:
    cell = publisher_link(row(publisher_name="Club #1", dataset_url="https://x.example/#a"))
    [shown] = re.fullmatch(PUBLISHER_LINK_TEXT, cell).groups()  # type: ignore[union-attr]
    assert unquote(shown) == "Club #1"


def test_created_reads_in_uk_time() -> None:
    assert created_text(datetime(2026, 10, 1, 9, 0, tzinfo=UTC)) == "2026-10-01 10:00"
    assert created_text(datetime(2026, 11, 2, 8, 7, tzinfo=UTC)) == "2026-11-02 08:07"


def test_created_without_a_zone_is_read_as_utc_and_missing_is_em_dash() -> None:
    assert created_text(datetime(2026, 7, 1, 23, 30)) == "2026-07-02 00:30"
    assert created_text(None) == EMPTY


def test_problems_json_is_the_stored_problems_verbatim() -> None:
    raw = [{"monitor_id": "dataset_stall", "days_open": 7, "note": "typed by hand"}, "free"]
    assert json.loads(problems_json(row(problems=raw)) or "") == raw
    assert problems_json(row(problems=None)) is None
    assert problems_json(row(problems=[])) == "[]"


def test_the_json_column_is_last_and_created_comes_before_it() -> None:
    frame = to_dataframe([row(problems=[], created_at="2026-10-01T09:00:00Z")], TODAY)
    assert list(frame.columns)[-2:] == ["Created", "Problems (JSON)"]
    assert frame.iloc[0]["Created"] == "2026-10-01 10:00"
    assert frame.iloc[0]["Problems (JSON)"] == "[]"


def test_a_row_with_no_dataset_url_is_a_bare_fragment_of_its_name() -> None:
    assert publisher_link(row(publisher_name="", publisher_id="pub_x")) == "#pub_x"


def test_summary_nulls_read_as_em_dash_not_zero() -> None:
    stats = summary_stats(PublisherNotificationSummary(open=0))
    assert stats[0] == ("open", "0", Tone.GREY)
    assert stats[1][1] == EMPTY


def test_summary_cards_are_the_statuses_without_need_attention() -> None:
    stats = summary_stats(PublisherNotificationSummary(resolved=3, alerts=9))
    assert [label for label, _, _ in stats] == [
        "open",
        "in progress",
        "resolved",
        "never contacted",
        "closed",
        "excluded",
    ]
    assert stats[2] == ("resolved", "3", Tone.GREEN)


def test_every_status_has_a_card_so_the_cards_add_up_to_the_publishers() -> None:
    summary = PublisherNotificationSummary(
        publishers=30, open=12, in_progress=7, resolved=0, closed=10, excluded=1
    )
    counted = {label for label, _, _ in summary_stats(summary)} - {"never contacted"}
    assert counted == {"open", "in progress", "resolved", "closed", "excluded"}
    assert summary.open + summary.in_progress + summary.resolved == 19


def test_problem_frame_marks_past_threshold() -> None:
    busy = row(problems=[problem("dataset_stall", 7), problem("dataset_stall", 2)])
    frame = problem_frame(busy)
    assert list(frame["Past threshold"]) == ["Yes", "No"]


def test_problem_frame_of_an_empty_row_is_empty() -> None:
    assert problem_frame(row()).empty


def test_problem_frame_shows_when_a_problem_was_resolved() -> None:
    busy = row(
        problems=[resolved("dataset_stall", 7, "2026-10-12"), problem("dataset_stall", 7)]
    )
    frame = problem_frame(busy)
    assert list(frame["Resolved"]) == ["2026-10-12", EMPTY]
    assert list(frame["Past threshold"]) == ["No", "Yes"]


# --- resolved problems --------------------------------------------------------------------


def resolved(monitor_id: str, days_open: int, on: str) -> dict[str, Any]:
    return {**problem(monitor_id, days_open), "resolved_on": on}


def test_a_resolved_problem_is_past_no_threshold() -> None:
    parsed = row(problems=[resolved("dataset_stall", 30, "2026-10-12")]).problems[0]
    assert parsed.resolved_on == date(2026, 10, 12)
    assert "resolved_on" not in parsed.detail
    assert problem_alert(parsed) is None


@pytest.mark.parametrize(
    ("contacted", "expected"),
    [
        (None, True),
        ("2026-10-11", True),
        ("2026-10-12", False),
        ("2026-10-13", False),
    ],
)
def test_a_resolved_problem_alerts_until_the_publisher_is_told(
    contacted: str | None, expected: bool
) -> None:
    told = row(problems=[resolved("dataset_stall", 30, "2026-10-12")], date_contacted=contacted)
    reason = resolution_alert(told.problems[0], told)
    assert (reason is not None) is expected
    reasons = alert_reasons(told, TODAY)
    assert (
        "Dataset-wide stalls resolved on 2026-10-12: let the publisher know" in reasons
    ) is expected


def test_a_resolved_problem_on_an_open_row_does_not_ask_to_tell_the_publisher() -> None:
    waiting = row(
        status="open",
        problems=[resolved("dataset_stall", 30, "2026-10-12")],
        date_contacted="2026-10-11",
    )
    assert resolution_alert(waiting.problems[0], waiting) is None
    assert alert_reasons(waiting, TODAY) == ()


@pytest.mark.parametrize(
    ("contacted", "expected"),
    [
        (None, False),
        ("2026-10-11", True),
        ("2026-10-12", False),
    ],
)
def test_a_resolved_row_asks_to_tell_the_publisher_only_once_they_were_contacted(
    contacted: str | None, expected: bool
) -> None:
    waiting = row(
        status="resolved",
        problems=[resolved("dataset_stall", 30, "2026-10-12")],
        date_contacted=contacted,
    )
    assert (resolution_alert(waiting.problems[0], waiting) is not None) is expected
    assert has_alert(waiting, TODAY) is expected


def test_a_resolved_row_is_never_due_for_contact_or_follow_up() -> None:
    for contacted in (None, "2026-09-01"):
        quiet = row(status="resolved", date_contacted=contacted)
        assert alert_reasons(quiet, TODAY) == ()


def test_a_resolved_row_is_listed_without_show_closed() -> None:
    rows = [row(id="pn_r", status="resolved"), row(id="pn_c", status="closed")]
    assert [r.id for r in apply_filters(rows)] == ["pn_r"]
    assert [r.id for r in apply_filters(rows, status="resolved")] == ["pn_r"]


def test_a_steward_can_choose_resolved() -> None:
    assert STATUSES == ("open", "in_progress", "resolved", "closed", "excluded")
    body, errors = edit(status="resolved")
    assert errors == []
    assert body is not None
    assert body.status == "resolved"


def test_an_excluded_row_is_hidden_like_a_closed_one() -> None:
    rows = [row(id="pn_x", status="excluded"), row(id="pn_o", status="open")]
    assert [r.id for r in apply_filters(rows)] == ["pn_o"]
    assert [r.id for r in apply_filters(rows, show_closed=True)] == ["pn_x", "pn_o"]
    assert [r.id for r in apply_filters(rows, status="excluded", show_closed=True)] == ["pn_x"]


def test_an_excluded_row_never_alerts() -> None:
    quiet = row(
        status="excluded",
        date_contacted=None,
        problems=[problem("dataset_stall", 30), resolved("dataset_stall", 3, "2026-10-12")],
    )
    assert alert_reasons(quiet, TODAY) == ()


def test_a_steward_can_choose_excluded() -> None:
    body, errors = edit(status="excluded")
    assert errors == []
    assert body is not None
    assert body.status == "excluded"


def test_an_unresolved_problem_has_no_resolution_alert() -> None:
    busy = row(problems=[problem("dataset_stall", 30)])
    assert resolution_alert(busy.problems[0], busy) is None


def test_a_row_waiting_to_tell_the_publisher_sorts_first() -> None:
    waiting = row(
        id="pn_waiting",
        problems=[resolved("dataset_stall", 3, "2026-10-12")],
        date_contacted="2026-10-10",
    )
    quiet = row(id="pn_quiet", oldest_days_open=40)
    assert [r.id for r in sort_rows([quiet, waiting], TODAY)] == ["pn_waiting", "pn_quiet"]


# --- editing ------------------------------------------------------------------------------


def edit(target: PublisherNotification | None = None, **changes: Any) -> Any:
    """`apply_edits` with valid defaults, so each test changes only what it is about."""
    fields: dict[str, Any] = {
        "status": "in_progress",
        "stakeholder": "Council",
        "contact": "bookings@example.org",
        "date_contacted": TODAY,
        "notes": "Emailed about the stalled feed.",
        "today": TODAY,
    }
    return apply_edits(target or row(), **{**fields, **changes})


def test_valid_edit_returns_a_body_and_no_errors() -> None:
    body, errors = edit()
    assert errors == []
    assert body is not None
    assert (body.status, body.contact) == ("in_progress", "bookings@example.org")


def test_edit_keeps_every_field_the_form_does_not_show() -> None:
    original = row(
        publisher_id="dummy-leisure",
        problem_count=2,
        monitors=["dataset_stall"],
        oldest_days_open=12,
        problems=[problem("dataset_stall", 7)],
    )
    body, _ = edit(original, status="closed")

    assert body is not None
    assert body.problems == original.problems_raw
    assert body.monitors == ("dataset_stall",)
    assert (body.problem_count, body.oldest_days_open) == (2, 12)
    assert body.publisher_id == "dummy-leisure"


def test_edit_keeps_the_stored_outcomes_unless_given_new_ones() -> None:
    stored = [{"incident_key": "dataset_stall:dataset:https://a", "resolution": "fixed"}]
    original = row(outcomes=stored)

    kept, _ = edit(original, status="in_progress")
    assert kept is not None
    assert kept.outcomes == stored

    replaced = [{"incident_key": "dataset_stall:dataset:https://a", "resolution": "not_fixed"}]
    body, _ = edit(original, status="closed", outcomes=replaced)
    assert body is not None
    assert body.outcomes == replaced
    assert body.status == "closed"


def test_blank_boxes_are_saved_as_null() -> None:
    body, _ = edit(stakeholder="   ", contact="", notes=None)
    assert body is not None
    assert (body.stakeholder, body.contact, body.notes) == (None, None, None)


def test_text_is_trimmed() -> None:
    body, _ = edit(contact="  bookings@example.org ")
    assert body is not None
    assert body.contact == "bookings@example.org"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"status": "done"}, "Status must be one of"),
        ({"contact": "Jo Bloggs"}, "Contact must be an email address"),
        ({"contact": "a@b"}, "Contact must be an email address"),
        ({"date_contacted": date(2026, 10, 14)}, "cannot be in the future"),
        ({"notes": "x" * (NOTES_MAX + 1)}, "2,000 characters or fewer"),
    ],
)
def test_invalid_edit_is_refused(changes: dict[str, Any], message: str) -> None:
    body, errors = edit(**changes)
    assert body is None
    assert len(errors) == 1
    assert message in errors[0]


def test_every_problem_is_reported_at_once() -> None:
    _, errors = edit(status="done", contact="nope", notes="x" * (NOTES_MAX + 1))
    assert len(errors) == 3


def test_notes_at_the_limit_are_allowed() -> None:
    body, errors = edit(notes="x" * NOTES_MAX)
    assert errors == []
    assert body is not None


# --- sidebar ------------------------------------------------------------------------------


def test_open_badge_is_a_red_count_of_open_rows() -> None:
    badge = open_badge(PublisherNotificationSummary(open=1200, alerts=3))
    assert badge == NavBadge("1,200", Tone.RED)


@pytest.mark.parametrize("count", [0, None])
def test_no_badge_when_no_row_is_open(count: int | None) -> None:
    assert open_badge(PublisherNotificationSummary(open=count, alerts=5)) is None


# --- the publisher's reply ------------------------------------------------------------------


def test_a_row_nobody_answered_has_no_reply() -> None:
    quiet = row()
    assert not has_reply(quiet)
    assert reply_label(quiet) == EMPTY
    # Unshaded rather than grey: a blank cell is not a state.
    assert reply_tone(quiet) is None
    assert reply_facts(quiet) == ()


def test_the_reply_cell_names_what_the_publisher_said() -> None:
    answered = replied()
    assert has_reply(answered)
    assert reply_label(answered) == "Fixing"
    assert reply_tone(answered) is Tone.AMBER
    assert reply_label(replied(response_status="fixed")) == "Fixed"
    assert reply_tone(replied(response_status="fixed")) is Tone.GREEN
    assert reply_tone(replied(response_status="need_help")) is Tone.RED
    assert reply_label(replied(response_status="not_an_issue")) == "Not an issue"


def test_a_reply_the_api_could_not_classify_still_reads_as_a_reply() -> None:
    """The form can be reworded without a release, and then `response_status` is null."""
    vague = replied(response_status=None)
    assert reply_label(vague) == "Replied"
    assert reply_tone(vague) is Tone.GREY
    assert reply_facts(vague)[0] == (REPLY, "Replied")


def test_a_reply_from_another_organisation_is_named_and_red() -> None:
    elsewhere = replied(response_organisation="Example Software Ltd")
    assert organisation_mismatch(elsewhere) == (
        "The reply came from Example Software Ltd, not Dummy Leisure"
    )
    assert reply_label(elsewhere) == "Fixing · other organisation"
    # Red whatever the reply says: the publisher may never have seen the email.
    good_news = replied(response_status="fixed", response_organisation="Acme")
    assert reply_tone(good_news) is Tone.RED


@pytest.mark.parametrize(
    "organisation",
    [
        "Dummy Leisure",
        "dummy leisure",
        "Dummy Leisure Ltd",
        "The Dummy Leisure Trust",
        "Dummy  Leisure!",
    ],
)
def test_a_legal_suffix_or_a_typo_is_not_another_organisation(organisation: str) -> None:
    assert organisation_mismatch(replied(response_organisation=organisation)) is None


@pytest.mark.parametrize(
    ("organisation", "publisher"),
    [("", "Dummy Leisure"), ("Acme", ""), ("Ltd", "Dummy Leisure"), ("Acme", "The Ltd")],
)
def test_no_mismatch_without_two_names_to_compare(organisation: str, publisher: str) -> None:
    """A blank on either side, or a name that is nothing but noise words, says nothing."""
    assert (
        organisation_mismatch(
            replied(response_organisation=organisation, publisher_name=publisher)
        )
        is None
    )


def test_an_ampersand_reads_as_a_word() -> None:
    assert (
        organisation_mismatch(
            replied(response_organisation="Pools & Parks", publisher_name="Pools and Parks")
        )
        is None
    )


def test_reply_facts_read_in_order_and_skip_what_the_form_did_not_fill() -> None:
    facts = reply_facts(replied())
    assert facts == (
        (REPLY, "Fixing"),
        ("Acknowledged", "Yes"),
        ("Fix by", "2026-10-20"),
        ("Organisation", "Dummy Leisure"),
        # UK time, from a UTC timestamp: 09:14 UTC in October is 10:14 in London.
        ("Replied", "2026-10-11 10:14"),
        ("Ticket", "OAT-9"),
    )
    bare = reply_facts(
        replied(acknowledged=None, fix_by=None, response_organisation=None, jira_key=None)
    )
    assert [label for label, _ in bare] == [REPLY, "Replied"]


def test_a_promised_date_and_a_met_one_are_named_differently() -> None:
    assert ("Fix by", "2026-10-20") in reply_facts(replied())
    assert ("Fixed on", "2026-10-20") in reply_facts(replied(response_status="fixed"))
    assert ("Acknowledged", "No") in reply_facts(replied(acknowledged=False))


def test_the_other_answers_are_shown_as_they_arrived() -> None:
    frame = reply_answer_frame(replied(response_answers={"Anything else?": "Dev is away."}))
    assert list(frame.columns) == ["Question", "Answer"]
    assert frame.iloc[0].tolist() == ["Anything else?", "Dev is away."]


def test_a_row_with_no_other_answers_has_an_empty_frame() -> None:
    frame = reply_answer_frame(replied())
    assert frame.empty
    assert list(frame.columns) == ["Question", "Answer"]


def test_the_reply_column_sits_after_the_contact_date() -> None:
    rows = [replied(id="pn_r"), row(id="pn_q")]
    frame, tones = to_dataframe(rows, TODAY), tone_frame(rows, TODAY)

    assert list(COLUMNS).index(REPLY) == list(COLUMNS).index("Last contacted") + 1
    assert list(frame[REPLY]) == ["Fixing", EMPTY]
    assert list(tones[REPLY]) == [Tone.AMBER.value, ""]


# --- the reply filter -----------------------------------------------------------------------


def reply_listing() -> list[PublisherNotification]:
    return [
        replied(id="pn_fixing"),
        replied(id="pn_help", response_status="need_help"),
        replied(id="pn_other", response_organisation="Example Software Ltd"),
        row(id="pn_silent"),
    ]


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("", ["pn_fixing", "pn_help", "pn_other", "pn_silent"]),
        ("replied", ["pn_fixing", "pn_help", "pn_other"]),
        ("no_reply", ["pn_silent"]),
        ("fixing", ["pn_fixing", "pn_other"]),
        ("need_help", ["pn_help"]),
        ("fixed", []),
        ("other_organisation", ["pn_other"]),
    ],
)
def test_the_reply_filter_keeps_what_it_names(token: str, expected: list[str]) -> None:
    assert [r.id for r in apply_filters(reply_listing(), reply=token)] == expected


def test_the_reply_filter_choices_are_the_form_plus_the_two_states() -> None:
    assert [token for token, _ in REPLY_FILTERS] == [
        "replied",
        "no_reply",
        "fixed",
        "fixing",
        "need_help",
        "not_an_issue",
        "other_organisation",
    ]
    assert reply_filter_label("need_help") == "Need help"
    assert reply_filter_label("") == "Any"


def test_the_search_box_also_finds_the_organisation_that_replied() -> None:
    rows = reply_listing()
    assert [r.id for r in apply_filters(rows, search="example software")] == ["pn_other"]


def test_the_reply_filter_combines_with_the_others() -> None:
    rows = [replied(id="pn_open", status="open"), replied(id="pn_prog", status="in_progress")]
    assert [r.id for r in apply_filters(rows, reply="replied", status="open")] == ["pn_open"]


# --- the reply cards ------------------------------------------------------------------------


def test_the_reply_cards_keep_the_three_counters_apart() -> None:
    stats = reply_stats(
        PublisherNotificationSummary(responded=4, awaiting_response=7, need_help=2)
    )
    assert stats == (
        # A measurement of how well the emails land, not a queue, so it carries no colour.
        ("responded", "4", Tone.GREY),
        ("awaiting response", "7", Tone.AMBER),
        ("need help", "2", Tone.RED),
    )


def test_a_reply_counter_the_api_did_not_send_reads_as_em_dash() -> None:
    stats = reply_stats(PublisherNotificationSummary(responded=0))
    assert stats[0] == ("responded", "0", Tone.GREY)
    assert [value for _, value, _ in stats[1:]] == [EMPTY, EMPTY]


# --- the reply alerts -----------------------------------------------------------------------
#
# Mirrored by the API's `alerts` SQL. These tests are this side of that pair.


def _contacted(days_ago: int, **overrides: Any) -> PublisherNotification:
    contacted = date.fromordinal(TODAY.toordinal() - days_ago).isoformat()
    return row(date_contacted=contacted, **overrides)


@pytest.mark.parametrize(
    ("days_ago", "expected"),
    [
        (REPLY_DUE_DAYS, "No follow-up for 10 days"),
        (REPLY_DUE_DAYS + 1, "No reply 11 days after contact"),
    ],
)
def test_silence_escalates_from_a_chase_to_no_reply(days_ago: int, expected: str) -> None:
    """Strictly older than the threshold, and one alert at a time: a row past the reply
    threshold raises "No reply" instead of "Follow up", not as well as it."""
    assert alert_reasons(_contacted(days_ago), TODAY) == (expected,)


def test_a_publisher_who_answered_is_never_chased_for_silence() -> None:
    answered = replied(
        date_contacted=_contacted(30).date_contacted, response_status="not_an_issue"
    )
    assert "No reply" not in attention_label(answered, TODAY)


def test_asking_for_help_raises_an_alert() -> None:
    assert alert_reasons(replied(response_status="need_help"), TODAY) == (
        "The publisher asked for help",
    )


def test_an_unreadable_status_asks_for_help_just_as_plainly() -> None:
    """A renamed dropdown option would otherwise drop the publisher out of every queue."""
    degraded = replied(
        response_status=None, response_answers={"Response status": "Please call us"}
    )
    assert reply_unreadable(degraded)
    assert alert_reasons(degraded, TODAY) == (
        "The publisher answered with a status we could not read: Please call us",
    )


def test_an_unanswered_dropdown_is_not_an_unreadable_one() -> None:
    """The quiet half of a null status: they skipped the question, which needs nobody."""
    skipped = replied(response_status=None)
    assert not reply_unreadable(skipped)
    assert help_reason(skipped) is None
    assert alert_reasons(skipped, TODAY) == ()


@pytest.mark.parametrize(
    ("fix_by", "expected"),
    [("2026-10-14", None), ("2026-10-13", None), ("2026-10-12", 1)],
)
def test_a_promised_fix_is_overdue_only_once_the_day_has_gone_by(
    fix_by: str, expected: int | None
) -> None:
    assert promised_fix_overdue(replied(fix_by=fix_by), TODAY) == expected


def test_a_date_they_say_they_fixed_on_is_not_a_promise_to_chase() -> None:
    assert (
        promised_fix_overdue(replied(response_status="fixed", fix_by="2026-09-01"), TODAY)
        is None
    )


def test_an_overdue_promise_names_the_date_and_the_delay() -> None:
    late = replied(fix_by="2026-10-06")
    assert alert_reasons(late, TODAY) == ("Promised a fix by 2026-10-06, 7 days ago",)


def test_a_promise_still_ahead_holds_back_the_chase() -> None:
    waiting = replied(date_contacted=_contacted(30).date_contacted)
    assert promised_fix_ahead(waiting, TODAY)
    assert alert_reasons(waiting, TODAY) == ()


def test_a_request_for_help_is_not_a_promise_so_the_chase_stands() -> None:
    """They gave a date while asking us for help. We owe them a reply, not silence."""
    stuck = replied(date_contacted=_contacted(30).date_contacted, response_status="need_help")
    assert not promised_fix_ahead(stuck, TODAY)
    assert attention_label(stuck, TODAY) == "Follow up · Needs help"


def test_a_resolved_row_raises_no_reply_alerts() -> None:
    """A Resolved row is waiting to be closed. The API's counters scope the same way."""
    settled = replied(status="resolved", response_status="need_help", fix_by="2026-01-01")
    assert alert_reasons(settled, TODAY) == ()


def test_the_table_cell_names_each_new_alert() -> None:
    busy = replied(
        date_contacted=_contacted(30).date_contacted,
        response_status="need_help",
        fix_by=None,
        problems=[problem("dataset_stall", 7)],
    )
    assert attention_label(busy, TODAY) == "Follow up · Needs help · Past threshold"
