"""The publisher email draft — publisher-facing copy, so it is a golden-file test."""

from __future__ import annotations

from datetime import date, datetime

from stewards.api.models import Incident, PublisherNotification
from stewards.monitors.email_draft import (
    REPLY_WINDOW_DAYS,
    STEWARD_PLACEHOLDER,
    draft_email,
    draft_publisher_email,
    response_form_link,
    subject_line,
)
from stewards.monitors.registry import get_monitor
from stewards.monitors.transforms import EMPTY

SNAPSHOT = date(2026, 8, 21)

STALL_GOLDEN = """\
Subject: OpenActive data check: Freedom Leisure Sessions — feed stall

Dear Freedom Leisure team,

My name is [[STEWARD NAME]], I'm a data steward at OpenActive. First of all, thank you \
very much for your ongoing contribution to the OpenActive ecosystem. Your data plays an \
important role in making physical activity accessible across the community.

We are reaching out to make you aware of a potential issue that our analytics systems have \
identified in one of your data feeds at https://opendata.freedom-leisure.example.org/openactive/

https://opendata.freedom-leisure.example.org/openactive/scheduled-sessions feed has not \
published new or updated data since 2026-07-30 (22 days).

We wanted to flag this in case it's unintentional, and are happy to help however useful. \
Please let us know if you have any questions or need any support from us.

Kind regards,

[[STEWARD NAME]]
Data Steward, OpenActive"""


def stall_incident(**overrides: object) -> Incident:
    return Incident.model_validate(
        {
            "monitor_id": "single_feed_stall",
            "publisher_id": "pub_freedom-leisure",
            "publisher_name": "Freedom Leisure",
            "feed_id": "feed_freedom",
            "feed_name": "scheduled-sessions",
            "feed_type": "ScheduledSession",
            "feed_url": "https://opendata.freedom-leisure.example.org/openactive/scheduled-sessions",
            "first_detected": "2026-07-30",
            "days_open": 22,
            "past_threshold": True,
            "status": "contact_due",
            "detail": {
                "last_modified": "2026-07-30",
                "dataset_url": "https://opendata.freedom-leisure.example.org/openactive/",
                "dataset_name": "Freedom Leisure Sessions",
            },
        }
        | overrides
    )


def test_stall_draft_matches_the_golden_copy() -> None:
    draft = draft_email(get_monitor("single_feed_stall"), stall_incident(), SNAPSHOT)
    assert draft == STALL_GOLDEN


def test_draft_names_the_monitor_and_the_days_open() -> None:
    draft = draft_email(get_monitor("feed_ingestion_error"), stall_incident(), SNAPSHOT)
    assert "22 consecutive days" in draft
    assert "feed ingestion errors" in draft


def test_ingestion_draft_uses_the_last_successful_ingestion() -> None:
    incident = stall_incident(
        monitor_id="feed_ingestion_error",
        days_open=11,
        detail={"error_code": "503", "last_completed": "2026-08-10"},
    )
    draft = draft_email(get_monitor("feed_ingestion_error"), incident, SNAPSHOT)
    assert "11 consecutive days" in draft
    assert "The last successful ingestion was 2026-08-10." in draft


def test_reply_window_is_measured_from_the_snapshot() -> None:
    draft = draft_email(get_monitor("feed_ingestion_error"), stall_incident(), SNAPSHOT)
    assert f"by {(SNAPSHOT.replace(day=SNAPSHOT.day + REPLY_WINDOW_DAYS)).isoformat()}" in draft


def test_missing_evidence_falls_back_to_first_detected() -> None:
    incident = stall_incident(monitor_id="feed_ingestion_error", detail={})
    draft = draft_email(get_monitor("feed_ingestion_error"), incident, SNAPSHOT)
    assert "The last successful ingestion was 2026-07-30." in draft


def test_a_stall_without_its_last_change_dates_from_first_detected() -> None:
    draft = draft_email(get_monitor("single_feed_stall"), stall_incident(detail={}), SNAPSHOT)
    assert "since 2026-07-30 (22 days)." in draft
    # No dataset to point at: the sentence ends rather than trailing off into "at".
    assert "one of your data feeds." in draft


def test_missing_optional_fields_render_as_em_dash() -> None:
    incident = stall_incident(
        monitor_id="feed_ingestion_error", feed_name=None, feed_type=None, feed_url=None
    )
    draft = draft_email(get_monitor("feed_ingestion_error"), incident, SNAPSHOT)
    assert f"Feed: {EMPTY}" in draft
    assert f"Endpoint: {EMPTY}" in draft
    assert "OpenActive feed" in draft


def test_boundary_incident_reads_naturally() -> None:
    monitor = get_monitor("feed_ingestion_error")
    draft = draft_email(monitor, stall_incident(days_open=7), SNAPSHOT)
    assert "on 7 consecutive days" in draft
    assert "(7 days open)" in draft


def test_a_one_day_stall_reads_in_the_singular() -> None:
    draft = draft_email(get_monitor("single_feed_stall"), stall_incident(days_open=1), SNAPSHOT)
    assert "since 2026-07-30 (1 day)." in draft
    monitor = get_monitor("single_feed_stall")
    unaged = draft_email(monitor, stall_incident(days_open=None), SNAPSHOT)
    assert "since 2026-07-30.\n" in unaged


def test_a_stall_feed_without_an_endpoint_is_named_and_the_subject_falls_back() -> None:
    incident = stall_incident(feed_url=None, detail={"last_modified": "2026-07-30"})
    draft = draft_email(get_monitor("single_feed_stall"), incident, SNAPSHOT)
    assert "scheduled-sessions feed has not published" in draft
    assert draft.startswith("Subject: OpenActive data check: scheduled-sessions — feed stall")
    nameless = stall_incident(feed_url=None, feed_name=None, detail={})
    draft = draft_email(get_monitor("single_feed_stall"), nameless, SNAPSHOT)
    assert "One feed has not published" in draft
    assert draft.startswith("Subject: OpenActive data check: Freedom Leisure — feed stall")


def test_copy_tone_has_no_exclamation_or_emoji() -> None:
    draft = draft_email(get_monitor("single_feed_stall"), stall_incident(), SNAPSHOT)
    assert "!" not in draft
    # Punctuation such as the em dash is fine; pictographs are not.
    assert all(ord(char) < 0x2500 for char in draft)


def test_sender_name_is_overridable() -> None:
    draft = draft_email(
        get_monitor("feed_ingestion_error"), stall_incident(), SNAPSHOT, sender_name="A Steward"
    )
    assert draft.endswith("A Steward")


def test_the_stall_letter_is_left_for_the_steward_to_sign() -> None:
    draft = draft_email(
        get_monitor("single_feed_stall"), stall_incident(), SNAPSHOT, sender_name="A Steward"
    )
    assert draft.count(STEWARD_PLACEHOLDER) == 2
    assert draft.endswith(f"{STEWARD_PLACEHOLDER}\nData Steward, OpenActive")
    assert "A Steward" not in draft


def test_subject_line_falls_back_when_the_feed_is_unnamed() -> None:
    subject = subject_line(get_monitor("feed_ingestion_error"), stall_incident(feed_name=None))
    assert subject == "OpenActive data check: OpenActive feed — feed ingestion errors"


# --- a monitor that reports a snapshot rather than an ageing fault -------------------------

ORPHAN_GOLDEN = """\
Subject: OpenActive data check: Played Sessions and Facilities — orphaned children

Hello Played team,

We monitor the OpenActive feeds you publish as part of the open data service.
In our snapshot of 2026-08-21, 91,748 items in this dataset reference a parent that the \
feed does not contain: ScheduledSessions whose superEvent is missing from the SessionSeries \
feed, or Slots without their FacilityUse. A consumer cannot display these items at all, \
because the parent carries the name, location and activity.

Dataset: Played Sessions and Facilities
Endpoint: https://openactive.played.co/openactive/
First detected: — (this monitor reports a snapshot, not an age)

Could you confirm whether the export that populates this dataset is still running,
and let us know by 2026-08-26 if you need help investigating.

No action is needed on our side once the dataset resumes; the check clears itself
on the next daily snapshot.

Thank you,
The ODI data stewards team"""


def orphan_incident(**overrides: object) -> Incident:
    return Incident.model_validate(
        {
            "monitor_id": "dataset_orphaned_children",
            "publisher_id": "pub_played",
            "publisher_name": "Played",
            "past_threshold": True,
            "status": "open",
            "orphan_count": 91748,
            "dataset_name": "Played Sessions and Facilities",
            "dataset_url": "https://openactive.played.co/openactive/",
            "detail": {"by_kind": []},
        }
        | overrides
    )


def test_orphan_draft_matches_the_golden_copy() -> None:
    monitor = get_monitor("dataset_orphaned_children")
    assert draft_email(monitor, orphan_incident(), SNAPSHOT) == ORPHAN_GOLDEN


def test_the_orphan_draft_cites_the_count_and_never_a_number_of_days() -> None:
    """There is no age to cite, and a fabricated one in a publisher email is worse than none."""
    monitor = get_monitor("dataset_orphaned_children")
    draft = draft_email(monitor, orphan_incident(), SNAPSHOT)
    assert "91,748 items" in draft
    assert "days open" not in draft
    assert "None" not in draft


def test_a_monitor_with_no_age_says_so_rather_than_inventing_a_date() -> None:
    monitor = get_monitor("dataset_orphaned_children")
    draft = draft_email(monitor, orphan_incident(), SNAPSHOT)
    assert f"First detected: {EMPTY} (this monitor reports a snapshot, not an age)" in draft


def test_a_first_detected_with_no_days_open_still_states_the_date() -> None:
    """A partial payload: the date is real, the age is not reported."""
    monitor = get_monitor("dataset_orphaned_children")
    draft = draft_email(monitor, orphan_incident(first_detected="2026-08-01"), SNAPSHOT)
    assert "First detected: 2026-08-01" in draft
    assert "days open" not in draft


def test_the_orphan_draft_falls_back_when_the_count_is_absent() -> None:
    monitor = get_monitor("dataset_orphaned_children")
    draft = draft_email(monitor, orphan_incident(detail={}, orphan_count=None), SNAPSHOT)
    assert f"In our snapshot of 2026-08-21, {EMPTY} items" in draft


# --- a monitor whose incident is a whole dataset -------------------------------------------

DATASET_STALL_GOLDEN = """\
Subject: OpenActive data check: Shirley High School Facilities — dataset-wide stall

Dear Shirley High School team,

My name is [[STEWARD NAME]], I'm a data steward at OpenActive. First of all, thank you \
very much for your ongoing contribution to the OpenActive ecosystem. Your data plays an \
important role in making physical activity accessible across the community.

We are reaching out to make you aware of a potential issue that our analytics systems have \
identified in one of your data feeds at https://shirleyhighschool.bookteq.com/api/open-active

None of the feeds in this dataset has published new or updated data since 2026-09-01 (9 days).

We wanted to flag this in case it's unintentional, and are happy to help however useful. \
Please let us know if you have any questions or need any support from us.

Kind regards,

[[STEWARD NAME]]
Data Steward, OpenActive"""


def dataset_stall_incident(**overrides: object) -> Incident:
    return Incident.model_validate(
        {
            "monitor_id": "dataset_stall",
            "publisher_id": "pub_shirley-high-school",
            "publisher_name": "Shirley High School",
            "dataset_url": "https://shirleyhighschool.bookteq.com/api/open-active",
            "dataset_name": "Shirley High School Facilities",
            "feed_count": 2,
            "first_detected": "2026-09-01",
            "days_open": 9,
            "past_threshold": True,
            "status": "open",
            "detail": {"last_modified": "2026-09-01", "feeds": []},
        }
        | overrides
    )


def test_dataset_stall_draft_matches_the_golden_copy() -> None:
    monitor = get_monitor("dataset_stall")
    assert draft_email(monitor, dataset_stall_incident(), SNAPSHOT) == DATASET_STALL_GOLDEN


def test_the_dataset_draft_never_calls_a_dataset_a_feed() -> None:
    """A publisher told "this feed has stopped" would go looking for the wrong thing."""
    monitor = get_monitor("dataset_stall")
    draft = draft_email(monitor, dataset_stall_incident(), SNAPSHOT)
    assert "this dataset" in draft
    assert "this feed" not in draft
    assert "Feed type:" not in draft


def test_the_subject_names_the_dataset_rather_than_a_missing_feed_name() -> None:
    monitor = get_monitor("dataset_stall")
    assert "Shirley High School Facilities" in subject_line(monitor, dataset_stall_incident())
    # The incident carries no feed name at all, so the old fallback would have read
    # "OpenActive feed" for every dataset in the fleet.
    assert dataset_stall_incident().feed_name is None
    assert "OpenActive feed —" not in subject_line(monitor, dataset_stall_incident())


def test_the_subject_falls_back_to_the_monitors_own_noun() -> None:
    monitor = get_monitor("dataset_stall")
    bare = dataset_stall_incident(dataset_name=None, detail={})
    assert subject_line(monitor, bare) == (
        "OpenActive data check: OpenActive dataset — dataset-wide stalls"
    )


def test_an_identifying_field_the_api_did_not_send_reads_em_dash() -> None:
    monitor = get_monitor("dataset_orphaned_children")
    draft = draft_email(monitor, orphan_incident(dataset_url=None), SNAPSHOT)
    assert f"Endpoint: {EMPTY}" in draft
    assert "Dataset: Played Sessions and Facilities" in draft


def test_a_dataset_stall_names_each_silent_feed() -> None:
    feeds = [
        {
            "feed_name": "slots",
            "feed_url": "https://shirleyhighschool.bookteq.com/api/open-active/slots",
            "last_published": "2026-09-01",
            "consecutive_days": 9,
        },
        # Stored before the API sent feed URLs: named by its short name instead.
        {"feed_name": "facility-uses", "last_published": "2026-08-20", "consecutive_days": 21},
        # Never seen to publish inside the window the monitor looks back over.
        {"feed_id": "feed_never", "last_published": None, "consecutive_days": None},
    ]
    incident = dataset_stall_incident(detail={"last_modified": "2026-09-01", "feeds": feeds})
    draft = draft_email(get_monitor("dataset_stall"), incident, SNAPSHOT)
    assert (
        "potential issues that our analytics systems have identified in your data feeds at "
        "https://shirleyhighschool.bookteq.com/api/open-active\n"
    ) in draft
    assert (
        "https://shirleyhighschool.bookteq.com/api/open-active/slots feed has not published "
        "new or updated data since 2026-09-01 (9 days).\n"
        "facility-uses feed has not published new or updated data since 2026-08-20 (21 days).\n"
        "feed_never feed has not published new or updated data in the period we monitor.\n"
    ) in draft


def test_the_ingestion_draft_still_names_a_feed() -> None:
    """The default entity and identifying block, unchanged for the feed-level monitors."""
    monitor = get_monitor("feed_ingestion_error")
    assert monitor.entity == "feed"
    draft = draft_email(monitor, stall_incident(), SNAPSHOT)
    assert "the feed" in draft
    assert "Feed type: ScheduledSession" in draft
    assert "Dataset:" not in draft


# --- a monitor whose finding is a falling count --------------------------------------------

FUTURE_DECLINE_GOLDEN = """\
Subject: OpenActive data check: Better Sessions and Facilities — future opportunity decline

Hello Better (better-admin) team,

We monitor the OpenActive feeds you publish as part of the open data service.
In our snapshot of 2026-08-21, we have recorded a falling count of opportunities starting \
in the future for 9 days: 12,981 fewer items are visible to consumers now than at the start \
of the window we compare against. A decline of this shape usually means items are being \
deleted or allowed to expire faster than new ones are published.

Dataset: Better Sessions and Facilities
Feeds: 1
Endpoint: https://better-admin.org.uk/api/openactive/better
Future opportunities at start: 190167
Future opportunities now: 177186
Drop (%): 6.83
First detected: 2026-08-12 (9 days open)

Could you confirm whether the export that populates this dataset is still running,
and let us know by 2026-08-26 if you need help investigating.

No action is needed on our side once the dataset resumes; the check clears itself
on the next daily snapshot.

Thank you,
The ODI data stewards team"""


def future_decline_incident(**overrides: object) -> Incident:
    return Incident.model_validate(
        {
            "monitor_id": "dataset_future_decline",
            "publisher_id": "pub_better-better-admin",
            "publisher_name": "Better (better-admin)",
            "dataset_url": "https://better-admin.org.uk/api/openactive/better",
            "dataset_name": "Better Sessions and Facilities",
            "feed_count": 1,
            "first_detected": "2026-08-12",
            "days_open": 9,
            "past_threshold": True,
            "status": "open",
            "detail": {
                "reason": "monotonic_decline",
                "window_days": 5,
                "start_total": 190167,
                "current_total": 177186,
                "drop": 12981,
                "drop_percent": 6.83,
                "feeds": [],
            },
        }
        | overrides
    )


def test_future_decline_draft_matches_the_golden_copy() -> None:
    monitor = get_monitor("dataset_future_decline")
    assert draft_email(monitor, future_decline_incident(), SNAPSHOT) == FUTURE_DECLINE_GOLDEN


def test_the_future_decline_draft_cites_the_drop_the_dataset_reported() -> None:
    """The evidence is the dataset's own figure, thousands-separated, not a feed's."""
    monitor = get_monitor("dataset_future_decline")
    draft = draft_email(monitor, future_decline_incident(), SNAPSHOT)
    assert "12,981 fewer items" in draft
    assert "None" not in draft


def test_the_future_decline_draft_falls_back_to_the_detection_date() -> None:
    """The degenerate path: `drop` is mandatory in the contract, so this is the shared
    fallback showing through — with no figure to cite, the draft names the date we first
    recorded the decline rather than raising or printing None."""
    monitor = get_monitor("dataset_future_decline")
    draft = draft_email(monitor, future_decline_incident(detail={}), SNAPSHOT)
    assert "2026-08-12 fewer items" in draft

    # --- one email per publisher --------------------------------------------------------------


NOTIFICATION_SNAPSHOT = date(2026, 10, 13)

PUBLISHER_GOLDEN = """\
Subject: OpenActive data check: Dummy Leisure — 2 issues

Hello Dummy Leisure team,

We monitor the OpenActive feeds you publish as part of the open data service.
In our snapshot of 2026-10-13, we found 2 issues with your data.

1. Single-feed stalls: the feed still responds with HTTP 200, but the most recent \
modified timestamp has not advanced for 12 days. The last change we recorded was 2026-09-30.
Feed: scheduled-sessions
Feed type: ScheduledSession
Endpoint: https://opendata.dummy-leisure.example.org/scheduled-sessions
First detected: 2026-09-30 (12 days open)

2. Feed ingestion errors: our daily crawl has failed to ingest the feed on 10 consecutive \
days, either because the endpoint did not respond correctly or because the page it returned \
could not be parsed. The last successful ingestion was 2026-10-02.
Feed: slots
Feed type: Slot
Endpoint: https://opendata.dummy-leisure.example.org/slots
First detected: 2026-10-03 (10 days open)

Could you look into each of these,
and let us know by 2026-10-18 if you need help investigating.

No action is needed on our side once each is fixed; the checks clear themselves
on the next daily snapshot.

Thank you,
The ODI data stewards team"""


def notification(*problems: dict[str, object]) -> PublisherNotification:
    return PublisherNotification.model_validate(
        {
            "id": "pn_dummy-leisure",
            "publisher_id": "dummy-leisure",
            "publisher_name": "Dummy Leisure",
            "status": "open",
            "problems": list(problems),
        }
    )


STALL_PROBLEM: dict[str, object] = {
    "monitor_id": "single_feed_stall",
    "feed_name": "scheduled-sessions",
    "feed_type": "ScheduledSession",
    "feed_url": "https://opendata.dummy-leisure.example.org/scheduled-sessions",
    "first_detected": "2026-09-30",
    "days_open": 12,
    "detail": {"last_modified": "2026-09-30"},
}

INGESTION_PROBLEM: dict[str, object] = {
    "monitor_id": "feed_ingestion_error",
    "feed_name": "slots",
    "feed_type": "Slot",
    "feed_url": "https://opendata.dummy-leisure.example.org/slots",
    "first_detected": "2026-10-03",
    "days_open": 10,
    # Top level rather than under `detail`, as hand-typed rows often are: it is folded in.
    "last_completed": "2026-10-02",
}


def test_publisher_draft_matches_the_golden_copy() -> None:
    row = notification(STALL_PROBLEM, INGESTION_PROBLEM)
    assert draft_publisher_email(row, NOTIFICATION_SNAPSHOT) == PUBLISHER_GOLDEN


def test_one_problem_reads_exactly_like_the_single_incident_draft() -> None:
    row = notification(STALL_PROBLEM)
    incident = row.problems[0].as_incident(row.publisher_id, row.publisher_name)
    expected = draft_email(get_monitor("single_feed_stall"), incident, NOTIFICATION_SNAPSHOT)
    assert draft_publisher_email(row, NOTIFICATION_SNAPSHOT) == expected


def test_unknown_monitors_are_left_out_of_the_email() -> None:
    mystery = {"monitor_id": "not_a_monitor", "days_open": 3}
    row = notification(STALL_PROBLEM, mystery)
    draft = draft_publisher_email(row, NOTIFICATION_SNAPSHOT)
    assert "not_a_monitor" not in draft
    assert "1." not in draft


def other_stall(dataset_url: str) -> dict[str, object]:
    return {
        **STALL_PROBLEM,
        "feed_name": "slots",
        "feed_url": f"{dataset_url}slots",
        "days_open": 6,
        "detail": {"last_modified": "2026-10-07", "dataset_url": dataset_url},
    }


def test_a_row_of_stalls_in_one_dataset_is_one_letter() -> None:
    site = "https://opendata.dummy-leisure.example.org/"
    first = {**STALL_PROBLEM, "detail": {"last_modified": "2026-09-30", "dataset_url": site}}
    draft = draft_publisher_email(notification(first, other_stall(site)), NOTIFICATION_SNAPSHOT)
    assert draft.startswith("Subject: OpenActive data check: Dummy Leisure — 2 feed stalls\n")
    assert (
        f"identified in your data feeds at {site}\n\n"
        f"{site}scheduled-sessions feed has not published new or updated data since "
        "2026-09-30 (12 days).\n"
        f"{site}slots feed has not published new or updated data since 2026-10-07 (6 days).\n"
    ) in draft
    assert draft.endswith("Data Steward, OpenActive")


def test_stalls_in_two_datasets_are_listed_under_each() -> None:
    one, two = "https://one.example.org/", "https://two.example.org/"
    draft = draft_publisher_email(
        notification(other_stall(one), other_stall(two)), NOTIFICATION_SNAPSHOT
    )
    assert "identified in your data feeds:\n\nhttps://one.example.org/\n" in draft
    assert "\n\nhttps://two.example.org/\nhttps://two.example.org/slots feed" in draft


def test_a_stall_beside_another_kind_of_problem_keeps_the_numbered_email() -> None:
    draft = draft_publisher_email(
        notification(STALL_PROBLEM, INGESTION_PROBLEM), NOTIFICATION_SNAPSHOT
    )
    assert STEWARD_PLACEHOLDER not in draft
    assert "1. Single-feed stalls:" in draft


def test_no_describable_problems_gives_no_draft() -> None:
    assert draft_publisher_email(notification(), NOTIFICATION_SNAPSHOT) == ""
    mystery = {"monitor_id": "not_a_monitor"}
    assert draft_publisher_email(notification(mystery), NOTIFICATION_SNAPSHOT) == ""


RESOLVED_STALL: dict[str, object] = {**STALL_PROBLEM, "resolved_on": "2026-10-12"}

RESOLVED_GOLDEN = """\
Subject: OpenActive data check: Dummy Leisure — 1 issue resolved

Hello Dummy Leisure team,

We monitor the OpenActive feeds you publish as part of the open data service.
In our snapshot of 2026-10-13, the issue we raised with you has cleared.

1. Single-feed stalls
Feed: scheduled-sessions
Feed type: ScheduledSession
Endpoint: https://opendata.dummy-leisure.example.org/scheduled-sessions
Resolved: 2026-10-12

No further action is needed on your side.

Thank you,
The ODI data stewards team"""

MIXED_GOLDEN = """\
Subject: OpenActive data check: Dummy Leisure — 1 open, 1 resolved

Hello Dummy Leisure team,

We monitor the OpenActive feeds you publish as part of the open data service.
In our snapshot of 2026-10-13, we found 1 issue with your data.

1. Feed ingestion errors: our daily crawl has failed to ingest the feed on 10 consecutive \
days, either because the endpoint did not respond correctly or because the page it returned \
could not be parsed. The last successful ingestion was 2026-10-02.
Feed: slots
Feed type: Slot
Endpoint: https://opendata.dummy-leisure.example.org/slots
First detected: 2026-10-03 (10 days open)

Could you look into this,
and let us know by 2026-10-18 if you need help investigating.

Since we last wrote, this issue has cleared and needs no further action:

1. Single-feed stalls
Feed: scheduled-sessions
Feed type: ScheduledSession
Endpoint: https://opendata.dummy-leisure.example.org/scheduled-sessions
Resolved: 2026-10-12

No action is needed on our side once it is fixed; the check clears itself
on the next daily snapshot.

Thank you,
The ODI data stewards team"""


def test_a_row_with_only_resolved_problems_drafts_the_all_clear() -> None:
    row = notification(RESOLVED_STALL)
    assert draft_publisher_email(row, NOTIFICATION_SNAPSHOT) == RESOLVED_GOLDEN


def test_open_and_resolved_problems_are_reported_in_their_own_sections() -> None:
    row = notification(INGESTION_PROBLEM, RESOLVED_STALL)
    assert draft_publisher_email(row, NOTIFICATION_SNAPSHOT) == MIXED_GOLDEN


def test_several_resolved_problems_are_counted() -> None:
    resolved_error = {**INGESTION_PROBLEM, "resolved_on": "2026-10-11"}
    only_resolved = draft_publisher_email(
        notification(RESOLVED_STALL, resolved_error), NOTIFICATION_SNAPSHOT
    )
    assert only_resolved.startswith(
        "Subject: OpenActive data check: Dummy Leisure — 2 issues resolved"
    )
    assert "the 2 issues we raised with you have cleared." in only_resolved
    assert "Resolved: 2026-10-11" in only_resolved

    mixed = draft_publisher_email(
        notification(STALL_PROBLEM, INGESTION_PROBLEM, RESOLVED_STALL, resolved_error),
        NOTIFICATION_SNAPSHOT,
    )
    assert "— 2 open, 2 resolved" in mixed
    assert "these issues have cleared and need no further action:" in mixed
    assert "Could you look into each of these," in mixed
    assert "the checks clear themselves" in mixed


def test_publisher_draft_keeps_the_house_tone() -> None:
    draft = draft_publisher_email(
        notification(STALL_PROBLEM, INGESTION_PROBLEM), NOTIFICATION_SNAPSHOT
    )
    assert "!" not in draft
    assert f"{REPLY_WINDOW_DAYS}" not in draft.split("\n")[0]


def test_draft_key_changes_with_the_row_and_with_a_save() -> None:
    from stewards.components.email_draft import draft_key

    first = notification(STALL_PROBLEM)
    saved = first.model_copy(update={"updated_at": datetime(2026, 10, 13, 9, 30)})
    other = first.model_copy(update={"id": "pn_other"})

    assert draft_key(first) != draft_key(saved)
    assert draft_key(first) != draft_key(other)
    assert draft_key(first) == draft_key(notification(STALL_PROBLEM))


FORM = "https://forms.test/create?ref={reference}"


def test_open_problems_get_the_reply_form_link_above_the_sign_off() -> None:
    draft = draft_publisher_email(
        notification(STALL_PROBLEM, INGESTION_PROBLEM), NOTIFICATION_SNAPSHOT, form_url=FORM
    )
    lines = draft.split("\n")
    link = lines.index("https://forms.test/create?ref=pn_dummy-leisure")
    assert lines[link + 2] == "Thank you,"


def test_a_single_problem_letter_gets_the_link_too() -> None:
    draft = draft_publisher_email(
        notification(STALL_PROBLEM), NOTIFICATION_SNAPSHOT, form_url=FORM
    )
    assert "ref=pn_dummy-leisure" in draft


def test_the_all_clear_has_no_form_link() -> None:
    draft = draft_publisher_email(
        notification(RESOLVED_STALL), NOTIFICATION_SNAPSHOT, form_url=FORM
    )
    assert "forms.test" not in draft


def test_the_reference_is_url_encoded() -> None:
    assert response_form_link(FORM, "pn_a b&c") == "https://forms.test/create?ref=pn_a%20b%26c"


def test_no_template_means_no_link() -> None:
    assert response_form_link("", "pn_x") == ""
    assert response_form_link("https://forms.test/create", "pn_x") == ""
