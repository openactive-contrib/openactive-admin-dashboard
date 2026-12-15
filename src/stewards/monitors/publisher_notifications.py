"""Rules for the publisher notification list. Pure: no Streamlit, no I/O, no clock.

`today` is always passed in, so the tests can pin the date.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote

import pandas as pd

from stewards.alerts.checks import CHECKS, Check
from stewards.alerts.evaluate import UK
from stewards.api.models import (
    NotificationProblem,
    PublisherNotification,
    PublisherNotificationBody,
    PublisherNotificationSummary,
)
from stewards.monitors.overview import NavBadge
from stewards.monitors.registry import RAG_KINDS, Col, ColKind, get_monitor
from stewards.monitors.thresholds import Tone, days_label, days_tone, status_label, status_tone
from stewards.monitors.transforms import EMPTY

#: A contacted row needs chasing once the last contact is strictly older than this.
FOLLOW_UP_DAYS = 5

#: A contacted row with no reply at all escalates once the contact is older than this.
#: Beside `FOLLOW_UP_DAYS` rather than in `thresholds.py`, which owns how a figure is
#: displayed, not when a row needs a steward.
REPLY_DUE_DAYS = 10

OPEN_STATUS = "open"
IN_PROGRESS_STATUS = "in_progress"
#: Set by the daily job on an Open or In progress row once every problem on it has cleared
#: by itself, and taken back off if one comes back. A steward reviews the row and closes it.
RESOLVED_STATUS = "resolved"
CLOSED_STATUS = "closed"
#: Chosen by a steward instead of Closed when a problem will not be fixed, such as a dataset
#: being offboarded but left in the catalogue. The daily job raises nothing for the datasets
#: on such a row until the status is changed.
EXCLUDED_STATUS = "excluded"
#: Statuses hidden from the list unless the steward asks for them.
FINISHED_STATUSES = frozenset({CLOSED_STATUS, EXCLUDED_STATUS})
#: Statuses a steward is working, which can be overdue for contact.
WORKING_STATUSES = frozenset({OPEN_STATUS, IN_PROGRESS_STATUS})
ACTIVE_STATUSES = WORKING_STATUSES | {RESOLVED_STATUS}

_CHECKS_BY_MONITOR: dict[str, Check] = {check.monitor_id: check for check in CHECKS}


def status_token(row: PublisherNotification) -> str:
    return row.status.strip().lower()


def is_active(row: PublisherNotification) -> bool:
    """Not closed: the daily job still keeps the row's problems up to date."""
    return status_token(row) in ACTIVE_STATUSES


def problem_alert(problem: NotificationProblem) -> str | None:
    """Why this problem is past its Slack threshold, or None if it is not.

    A resolved problem is past nothing: its `days_open` stopped the day it closed.
    """
    if problem.resolved_on is not None:
        return None
    check = _CHECKS_BY_MONITOR.get(problem.monitor_id)
    if check is None or problem.days_open is None:
        return None
    if not check.matches_feed_type(problem.feed_type):
        return None
    if problem.days_open < check.threshold:
        return None
    return f"{check.label}: {check.describe(problem.days_open)}"


def resolution_alert(problem: NotificationProblem, row: PublisherNotification) -> str | None:
    """Why the steward should tell the publisher this problem is fixed, or None.

    The daily job stamps `resolved_on` on a problem it sees closed. The publisher is due to
    be told when they have heard about the problem: always on an In progress row, and on a
    Resolved row when it carries a contact date. On an Open row nobody has spoken to them
    yet. Saving the row with a contact date on or after `resolved_on` says they have been
    told.
    """
    resolved_on = problem.resolved_on
    if resolved_on is None:
        return None
    contacted = row.date_contacted
    status = status_token(row)
    heard = status == IN_PROGRESS_STATUS or (
        status == RESOLVED_STATUS and contacted is not None
    )
    if not heard or (contacted is not None and contacted >= resolved_on):
        return None
    return (
        f"{monitor_name(problem.monitor_id)} resolved on {resolved_on.isoformat()}: "
        "let the publisher know"
    )


#: Short names for each kind of alert, for the table's "Needs attention" cell. The detail
#: card shows the full reasons.
NEVER_CONTACTED = "Never contacted"
FOLLOW_UP = "Follow up"
PAST_THRESHOLD = "Past threshold"
TELL_PUBLISHER = "Tell publisher"
NO_REPLY = "No reply"
NEEDS_HELP = "Needs help"
FIX_OVERDUE = "Fix overdue"


def _alerts(row: PublisherNotification, today: date) -> list[tuple[str, str]]:
    """Every alert on the row today, as (short name, full reason). Empty means no alert.

    This rule is mirrored by the API's `alerts` counter, which the overview's "Past contact
    threshold" KPI reads — see `Services/Admin/PublisherNotificationsQuery.cs` in
    openactive-monitor-api. The two must change together or the KPI and the table disagree.
    """
    if not is_active(row):
        return []
    alerts: list[tuple[str, str]] = []
    # A Resolved row is waiting to be closed, not to be contacted.
    if status_token(row) in WORKING_STATUSES:
        alerts.extend(_contact_alerts(row, today))
        alerts.extend(_reply_alerts(row, today))
    for problem in row.problems:
        if (reason := problem_alert(problem)) is not None:
            alerts.append((PAST_THRESHOLD, reason))
        elif (reason := resolution_alert(problem, row)) is not None:
            alerts.append((TELL_PUBLISHER, reason))
    return alerts


def _contact_alerts(row: PublisherNotification, today: date) -> list[tuple[str, str]]:
    """The one contact alert the row has earned, if any.

    Escalating rather than cumulative: a publisher who has not answered in more than
    `REPLY_DUE_DAYS` is past chasing, so that row raises "No reply" instead of "Follow up"
    rather than both. A promised fix date still ahead holds the chase back entirely: we are
    waiting on them by agreement, and chasing before the date is noise.
    """
    if row.date_contacted is None:
        return [(NEVER_CONTACTED, "Never contacted")]
    days_since = (today - row.date_contacted).days
    if not has_reply(row) and days_since > REPLY_DUE_DAYS:
        return [(NO_REPLY, f"No reply {days_since} days after contact")]
    if days_since > FOLLOW_UP_DAYS and not promised_fix_ahead(row, today):
        return [(FOLLOW_UP, f"No follow-up for {days_since} days")]
    return []


def _reply_alerts(row: PublisherNotification, today: date) -> list[tuple[str, str]]:
    """What the publisher's own answer asks of a steward."""
    alerts: list[tuple[str, str]] = []
    if (reason := help_reason(row)) is not None:
        alerts.append((NEEDS_HELP, reason))
    if (late := promised_fix_overdue(row, today)) is not None:
        fix_by = row.fix_by.isoformat() if row.fix_by else ""
        alerts.append((FIX_OVERDUE, f"Promised a fix by {fix_by}, {late} days ago"))
    return alerts


def alert_reasons(row: PublisherNotification, today: date) -> tuple[str, ...]:
    """Every reason this row needs attention today. Empty means no alert."""
    return tuple(reason for _, reason in _alerts(row, today))


def attention_label(row: PublisherNotification, today: date) -> str:
    """The table cell: each kind of alert once, in the order raised; em dash for none."""
    names = dict.fromkeys(name for name, _ in _alerts(row, today))
    return " · ".join(names) or EMPTY


def has_alert(row: PublisherNotification, today: date) -> bool:
    return bool(alert_reasons(row, today))


#: Shown on a row with a future decline. We only have data since May, so we can't tell a
#: seasonal dip from a real problem yet; a steward has to look before emailing.
SEASONAL_CHECK_TEXT = (
    "This row includes a decline in future sessions. Check it isn't seasonal "
    "(e.g. winter activities) before you send the email."
)


def needs_seasonal_check(row: PublisherNotification) -> bool:
    return any(p.monitor_id == "dataset_future_decline" for p in row.problems)


#: The oldest problem goes amber from halfway to, and red at, the lowest Slack threshold.
OLDEST_TONE_DAYS = min(check.threshold for check in CHECKS)

#: The Publisher cell holds `<dataset url>#<url-encoded name>`. Streamlit's link column opens
#: the whole value and shows only this regex's capture, URL-decoded: the publisher's name.
PUBLISHER_LINK_TEXT = r"^.*#(.*)$"

#: What the steward-owned `stakeholder` field is called on the page.
RESPONSIBLE = "Responsible"

#: What the API's `provider` (the host publishing the publisher's catalogue) is called.
PLATFORM = "Platform"

#: What the publisher's own answer is called on the page.
REPLY = "Reply"

#: Short names for the catalogue hosts `provider` holds. A host missing here shows as is.
PLATFORM_NAMES: dict[str, str] = {
    "app.bookteq.com": "Bookteq",
    "opendata.leisurecloud.live": "LeisureCloud",
    "openactivedatacatalog.legendonlineservices.co.uk": "Legend",
    "admin.rinktix.com": "Rinktix",
    "openactive.io": "Direct (openactive.io)",
}

#: How many days the API takes the median of for `typical_opportunities`.
TYPICAL_WINDOW_DAYS = 120

COLUMN_SPECS: tuple[Col, ...] = (
    Col(
        "publisher_name",
        "Publisher",
        ColKind.LINK,
        primary=True,
        help="Opens the publisher's dataset site in a new tab",
        link_text=PUBLISHER_LINK_TEXT,
    ),
    Col(
        "typical_opportunities",
        "Typical opportunities",
        ColKind.NUMBER,
        help=(
            f"Median daily upcoming opportunities over the last {TYPICAL_WINDOW_DAYS} days, "
            "slots included. Blank when not known"
        ),
    ),
    Col("provider", PLATFORM, ColKind.TEXT, help="The platform publishing the catalogue"),
    Col(
        "attention",
        "Needs attention",
        ColKind.STATUS,
        help="Why the row is flagged today. Select it to see the full reasons",
    ),
    Col("problem_count", "Problems", ColKind.NUMBER),
    Col("monitors", "Monitors", ColKind.TEXT),
    Col("oldest_days_open", "Oldest open", ColKind.DAYS),
    Col("status", "Status", ColKind.STATUS),
    Col("stakeholder", RESPONSIBLE, ColKind.TEXT),
    Col("date_contacted", "Last contacted", ColKind.DATE),
    Col(
        "reply",
        REPLY,
        ColKind.STATUS,
        help=(
            "What the publisher said on the reply form. Red when the reply came from "
            "another organisation, whatever it says. Select the row to read it"
        ),
    ),
    Col("created_at", "Created", ColKind.TEXT, help="When the row was created, UK time"),
    Col(
        "problems",
        "Problems (JSON)",
        ColKind.JSON,
        help="The row's problems exactly as stored. Click a cell to expand it",
    ),
)

COLUMNS: tuple[str, ...] = tuple(col.label for col in COLUMN_SPECS)
RAG_COLUMNS: tuple[str, ...] = tuple(col.label for col in COLUMN_SPECS if col.kind in RAG_KINDS)


def monitor_name(monitor_id: str) -> str:
    """The registry's name for a monitor; the raw id for one this build does not know."""
    try:
        return get_monitor(monitor_id).name
    except KeyError:
        return monitor_id


def sort_rows(
    rows: Sequence[PublisherNotification], today: date
) -> list[PublisherNotification]:
    """Alerts first, then the oldest problem, then publisher name."""
    return sorted(
        rows,
        key=lambda row: (
            not has_alert(row, today),
            -(row.oldest_days_open or 0),
            row.publisher_name.lower(),
        ),
    )


def platform_label(provider: str | None) -> str:
    """The short name for a catalogue host; the host itself for one not in `PLATFORM_NAMES`."""
    if not provider:
        return EMPTY
    return PLATFORM_NAMES.get(provider, provider)


def importance_text(row: PublisherNotification) -> str | None:
    """The row's typical size for the pop-up; None when the API sent no figure."""
    if row.typical_opportunities is None:
        return None
    share = (
        ""
        if row.opportunity_share is None
        else f" ({row.opportunity_share:.1%} of all publishers)"
    )
    return (
        f"Typical opportunities: {row.typical_opportunities:,}{share}, "
        f"median of the last {TYPICAL_WINDOW_DAYS} days"
    )


def filter_options(
    rows: Sequence[PublisherNotification],
) -> tuple[list[str], list[str], list[str]]:
    """The statuses, responsible people and platforms on the list, for the filter dropdowns."""
    statuses = sorted({row.status for row in rows if row.status})
    stakeholders = sorted({row.stakeholder for row in rows if row.stakeholder})
    platforms = sorted({platform_label(row.provider) for row in rows if row.provider})
    return statuses, stakeholders, platforms


def apply_filters(
    rows: Sequence[PublisherNotification],
    *,
    search: str = "",
    status: str = "",
    stakeholder: str = "",
    platform: str = "",
    reply: str = "",
    show_closed: bool = False,
) -> list[PublisherNotification]:
    """The rows the steward asked for. An empty filter means "any"."""
    needle = search.strip().lower()
    kept = []
    for row in rows:
        if not show_closed and status_token(row) in FINISHED_STATUSES:
            continue
        if status and row.status != status:
            continue
        if stakeholder and row.stakeholder != stakeholder:
            continue
        label = platform_label(row.provider) if row.provider else ""
        if platform and label != platform:
            continue
        if not matches_reply(row, reply):
            continue
        haystack = " ".join(
            (
                row.publisher_name,
                row.publisher_id,
                row.contact or "",
                label,
                row.response_organisation or "",
            )
        )
        haystack = haystack.lower()
        if needle and needle not in haystack:
            continue
        kept.append(row)
    return kept


def _date_text(value: date | None) -> str:
    return value.isoformat() if value else EMPTY


def created_text(value: datetime | None) -> str:
    """`YYYY-MM-DD HH:MM` in UK time. A timestamp with no zone is read as UTC."""
    if value is None:
        return EMPTY
    aware = value if value.tzinfo else value.replace(tzinfo=UTC)
    return aware.astimezone(UK).strftime("%Y-%m-%d %H:%M")


# --- the publisher's reply ------------------------------------------------------------------
#
# Read-only here: the Jira webhook writes these columns and a steward's save sends none of
# them. `responded_at` is what says a reply exists, which is the API's own test for its
# `responded` counter, so the page and that figure cannot disagree.

FIXED_STATUS = "fixed"
FIXING_STATUS = "fixing"
NEED_HELP_STATUS = "need_help"
NOT_AN_ISSUE_STATUS = "not_an_issue"

#: The four states the reply form offers, in the order the filter lists them.
RESPONSE_STATUSES: tuple[str, ...] = (
    FIXED_STATUS,
    FIXING_STATUS,
    NEED_HELP_STATUS,
    NOT_AN_ISSUE_STATUS,
)

#: The key the API files an answer under when the publisher picked a "Response status" it
#: could not match to one of the four. Its presence is the only positive marker that a
#: reply was answered but unreadable: a null `response_status` on its own also covers the
#: publisher who simply left the dropdown blank, which needs nobody.
#:
#: A literal shared with the API, written at `JiraReplyParser.cs:166` in
#: openactive-monitor-api, with nothing enforcing agreement. Change it there and the
#: "Needs help" alert below silently stops firing for these replies.
UNREADABLE_STATUS_KEY = "Response status"

#: A reply whose dropdown value the API did not recognise: they answered, but not with one
#: of the four states. The form can be reworded without a release, so this is expected.
REPLIED = "Replied"

#: Added to the Reply cell when the organisation on the reply is not the publisher's.
OTHER_ORGANISATION = "other organisation"

#: Dropped before two organisation names are compared: legal and structural words that
#: differ between what a publisher types on the form and what the catalogue calls them.
_ORG_NOISE = frozenset(
    {
        "the",
        "and",
        "ltd",
        "limited",
        "plc",
        "llp",
        "cic",
        "cio",
        "co",
        "company",
        "group",
        "holdings",
        "trust",
        "uk",
    }
)

_ORG_SPLIT = re.compile(r"[^a-z0-9]+")


def has_reply(row: PublisherNotification) -> bool:
    """The publisher has answered this notification."""
    return row.responded_at is not None


def reply_unreadable(row: PublisherNotification) -> bool:
    """They chose a response status the API could not match to one of the four states."""
    return has_reply(row) and UNREADABLE_STATUS_KEY in row.response_answers


def help_reason(row: PublisherNotification) -> str | None:
    """Why this reply needs a steward, or None.

    Two cases, because a publisher who asked for help in words the form no longer offers
    has asked just as plainly as one who ticked the box. Without the second, a renamed
    dropdown option drops them out of every queue: counted as responded, so not awaiting a
    reply, and not `need_help` either.
    """
    if row.response_status == NEED_HELP_STATUS:
        return "The publisher asked for help"
    if reply_unreadable(row):
        answer = str(row.response_answers[UNREADABLE_STATUS_KEY])
        return f"The publisher answered with a status we could not read: {answer}"
    return None


#: Replies that are a promise of work: these, and only these, hold a chase back.
_WORKING_ON_IT = frozenset({FIXED_STATUS, FIXING_STATUS})


def promised_fix_ahead(row: PublisherNotification, today: date) -> bool:
    """They are working on it, have given a date, and the date has not arrived.

    Only a promise counts. A publisher who asked for help and happened to give a date has
    promised nothing — they are waiting on us — so a chase is still owed. Today counts as
    ahead: the date has not gone by until it has.
    """
    if row.response_status not in _WORKING_ON_IT or row.fix_by is None:
        return False
    return row.fix_by >= today


def promised_fix_overdue(row: PublisherNotification, today: date) -> int | None:
    """Days since a promised fix date went by, or None.

    Only a promise is overdue. A row whose reply says `fixed` carries the date they say
    they fixed it on, which is meant to be in the past and is not a thing to chase.
    """
    if row.response_status != FIXING_STATUS or row.fix_by is None:
        return None
    days = (today - row.fix_by).days
    return days if days > 0 else None


def _org_words(name: str) -> frozenset[str]:
    """An organisation name as comparable words: lower case, no punctuation, no legal
    suffix. `&` is read as "and", which is then dropped with the rest of the noise."""
    cleaned = name.casefold().replace("&", " and ")
    return frozenset(
        word for word in _ORG_SPLIT.split(cleaned) if word and word not in _ORG_NOISE
    )


def organisation_mismatch(row: PublisherNotification) -> str | None:
    """Why this reply looks like it came from somewhere else, or None.

    The form asks the publisher to type their organisation. A name that is nothing like
    the one we hold usually means the email reached someone at a different organisation —
    their software supplier, say, rather than the publisher. One name being the other plus
    a legal suffix is the same organisation, so only a real difference is reported.
    """
    organisation = (row.response_organisation or "").strip()
    publisher = (row.publisher_name or "").strip()
    if not organisation or not publisher:
        return None
    theirs, ours = _org_words(organisation), _org_words(publisher)
    if not theirs or not ours or theirs <= ours or ours <= theirs:
        return None
    return f"The reply came from {organisation}, not {publisher}"


def reply_state(row: PublisherNotification) -> str:
    """What the publisher said, as the table and the pop-up both name it."""
    return status_label(row.response_status) if row.response_status else REPLIED


def reply_label(row: PublisherNotification) -> str:
    """The Reply cell; em dash for a publisher who has not answered."""
    if not has_reply(row):
        return EMPTY
    if organisation_mismatch(row) is None:
        return reply_state(row)
    return f"{reply_state(row)} · {OTHER_ORGANISATION}"


def reply_tone(row: PublisherNotification) -> Tone | None:
    """The Reply cell's colour, or None for a row with no reply, which is left unshaded
    like every other blank cell.

    A reply from another organisation is red whatever it says: the publisher themselves
    may never have seen the email, and that is a steward's problem to fix.
    """
    if not has_reply(row):
        return None
    if organisation_mismatch(row) is not None:
        return Tone.RED
    return status_tone(row.response_status) if row.response_status else Tone.GREY


def reply_facts(row: PublisherNotification) -> tuple[tuple[str, str], ...]:
    """The reply's figures for the pop-up, as (label, value).

    Empty when nobody has answered. A question the form did not fill is left out rather
    than shown blank, and the promised date is named for what it is: a date already met
    once they say the problem is fixed, a promise while they are still working on it.
    """
    if not has_reply(row):
        return ()
    facts: list[tuple[str, str]] = [(REPLY, reply_state(row))]
    if row.acknowledged is not None:
        facts.append(("Acknowledged", "Yes" if row.acknowledged else "No"))
    if row.fix_by is not None:
        fix_label = "Fixed on" if row.response_status == "fixed" else "Fix by"
        facts.append((fix_label, row.fix_by.isoformat()))
    if row.response_organisation:
        facts.append(("Organisation", row.response_organisation))
    facts.append(("Replied", created_text(row.responded_at)))
    if row.jira_key:
        facts.append(("Ticket", row.jira_key))
    return tuple(facts)


ANSWER_COLUMNS: tuple[str, ...] = ("Question", "Answer")


def reply_answer_frame(row: PublisherNotification) -> pd.DataFrame:
    """Any further answers on the form, one line each.

    Display only. The form can gain a question without a release, so both sides are shown
    as they arrived rather than mapped onto anything this build knows.
    """
    lines = [
        {"Question": str(question), "Answer": str(answer)}
        for question, answer in row.response_answers.items()
    ]
    return pd.DataFrame(lines, columns=list(ANSWER_COLUMNS))


#: The reply filter's choices, in the order the dropdown lists them. The first two are
#: states of the conversation rather than of the reply, and the last is the mismatch above.
REPLY_ANY = "replied"
REPLY_NONE = "no_reply"
REPLY_OTHER_ORGANISATION = "other_organisation"

REPLY_FILTERS: tuple[tuple[str, str], ...] = (
    (REPLY_ANY, "Any reply"),
    (REPLY_NONE, "No reply"),
    *((status, status_label(status)) for status in RESPONSE_STATUSES),
    (REPLY_OTHER_ORGANISATION, "Other organisation"),
)


def reply_filter_label(token: str) -> str:
    """The dropdown's text for a reply filter token; "Any" for the empty choice."""
    return dict(REPLY_FILTERS).get(token, "Any")


def matches_reply(row: PublisherNotification, token: str) -> bool:
    """Whether the row matches the reply filter. An empty token means "any"."""
    if not token:
        return True
    if token == REPLY_ANY:
        return has_reply(row)
    if token == REPLY_NONE:
        return not has_reply(row)
    if token == REPLY_OTHER_ORGANISATION:
        return organisation_mismatch(row) is not None
    return has_reply(row) and row.response_status == token


def problems_json(row: PublisherNotification) -> str | None:
    """`problems` as the API stored it, as one JSON string; None when it sent none."""
    raw = row.problems_raw
    return None if raw is None else json.dumps(raw, ensure_ascii=False)


def publisher_link(row: PublisherNotification) -> str:
    """The Publisher cell: see `PUBLISHER_LINK_TEXT`.

    A row with no dataset URL is a bare fragment, so the name still shows; opening it
    opens this page again rather than somewhere wrong.
    """
    name = row.publisher_name or row.publisher_id
    return f"{row.dataset_url or ''}#{quote(name, safe='')}"


def to_dataframe(rows: Sequence[PublisherNotification], today: date) -> pd.DataFrame:
    """One line per row, in the order given. The page sorts and filters first."""
    lines = [
        {
            "Publisher": publisher_link(row),
            "Typical opportunities": row.typical_opportunities,
            PLATFORM: platform_label(row.provider),
            "Needs attention": attention_label(row, today),
            "Problems": row.problem_count,
            "Monitors": ", ".join(monitor_name(m) for m in row.monitors) or EMPTY,
            "Oldest open": (
                EMPTY if row.oldest_days_open is None else days_label(row.oldest_days_open)
            ),
            "Status": status_label(row.status) if row.status else EMPTY,
            RESPONSIBLE: row.stakeholder or EMPTY,
            "Last contacted": _date_text(row.date_contacted),
            REPLY: reply_label(row),
            "Created": created_text(row.created_at),
            "Problems (JSON)": problems_json(row),
        }
        for row in rows
    ]
    return pd.DataFrame(lines, columns=list(COLUMNS))


def tone_frame(rows: Sequence[PublisherNotification], today: date) -> pd.DataFrame:
    """Colour per cell for the coloured columns, aligned line for line with `to_dataframe`."""
    lines = [
        {
            **dict.fromkeys(COLUMNS, ""),
            "Needs attention": Tone.RED.value if has_alert(row, today) else "",
            "Oldest open": (
                ""
                if row.oldest_days_open is None
                else days_tone(row.oldest_days_open, OLDEST_TONE_DAYS).value
            ),
            "Status": status_tone(row.status).value,
            REPLY: tone.value if (tone := reply_tone(row)) else "",
        }
        for row in rows
    ]
    return pd.DataFrame(lines, columns=list(COLUMNS))


def _count(value: int | None) -> str:
    return EMPTY if value is None else f"{value:,}"


def summary_stats(summary: PublisherNotificationSummary) -> tuple[tuple[str, str, Tone], ...]:
    """The KPI tiles: label, figure, colour. A figure the API did not send reads as em dash."""
    return (
        ("open", _count(summary.open), Tone.GREY),
        ("in progress", _count(summary.in_progress), Tone.AMBER),
        ("resolved", _count(summary.resolved), Tone.GREEN),
        ("never contacted", _count(summary.never_contacted), Tone.GREY),
        ("closed", _count(summary.closed), Tone.GREEN),
        ("excluded", _count(summary.excluded), Tone.GREY),
    )


def reply_stats(summary: PublisherNotificationSummary) -> tuple[tuple[str, str, Tone], ...]:
    """The reply counters, which the page draws as a row of their own.

    They are deliberately not scoped alike, so they do not belong beside the statuses:
    `responded` counts every publisher who has ever answered, whatever state their row is
    in now, because it measures how well the emails land. The other two count only Open
    and In progress rows, because they are queues to act on. `responded` is therefore a
    measurement rather than a state, and carries no colour.
    """
    return (
        ("responded", _count(summary.responded), Tone.GREY),
        ("awaiting response", _count(summary.awaiting_response), Tone.AMBER),
        ("need help", _count(summary.need_help), Tone.RED),
    )


PROBLEM_COLUMNS: tuple[str, ...] = (
    "Monitor",
    "Feed",
    "Feed type",
    "Days open",
    "First detected",
    "Past threshold",
    "Resolved",
)


def problem_frame(row: PublisherNotification) -> pd.DataFrame:
    """The selected publisher's problems, one line each."""
    lines = [
        {
            "Monitor": monitor_name(problem.monitor_id),
            "Feed": problem.feed_name or problem.feed_id or EMPTY,
            "Feed type": problem.feed_type or EMPTY,
            "Days open": EMPTY if problem.days_open is None else days_label(problem.days_open),
            "First detected": _date_text(problem.first_detected),
            "Past threshold": "Yes" if problem_alert(problem) else "No",
            "Resolved": _date_text(problem.resolved_on),
        }
        for problem in row.problems
    ]
    return pd.DataFrame(lines, columns=list(PROBLEM_COLUMNS))


# --- editing ------------------------------------------------------------------------------

#: The statuses a steward can choose, in the order the dropdown shows them.
STATUSES: tuple[str, ...] = (
    OPEN_STATUS,
    IN_PROGRESS_STATUS,
    RESOLVED_STATUS,
    CLOSED_STATUS,
    EXCLUDED_STATUS,
)

NOTES_MAX = 2000

#: Deliberately loose: something@something.something, with no spaces. Real checking is
#: sending the email; this only catches a name typed into the wrong box.
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def _clean(value: str | None) -> str | None:
    """Trimmed text, or None for a blank box, so the API stores NULL, not an empty string."""
    if value is None:
        return None
    return value.strip() or None


def apply_edits(
    row: PublisherNotification,
    *,
    status: str,
    stakeholder: str | None,
    contact: str | None,
    date_contacted: date | None,
    notes: str | None,
    today: date,
    outcomes: list[Any] | None = None,
) -> tuple[PublisherNotificationBody | None, list[str]]:
    """The full PATCH body with the form's five fields applied, or the reasons it is invalid.

    `outcomes`, when given, replaces the row's stored outcomes (built and checked by
    `notification_outcomes.build_outcomes`); None leaves them as stored. Every other field
    is copied from `row`, because the API overwrites every column.
    """
    errors: list[str] = []
    contact = _clean(contact)
    notes = _clean(notes)

    if status not in STATUSES:
        errors.append(f"Status must be one of: {', '.join(STATUSES)}.")
    if contact is not None and not _EMAIL.fullmatch(contact):
        errors.append("Contact must be an email address.")
    if date_contacted is not None and date_contacted > today:
        errors.append("Date contacted cannot be in the future.")
    if notes is not None and len(notes) > NOTES_MAX:
        errors.append(f"Notes must be {NOTES_MAX:,} characters or fewer (now {len(notes):,}).")

    if errors:
        return None, errors

    update: dict[str, Any] = {
        "status": status,
        "stakeholder": _clean(stakeholder),
        "contact": contact,
        "date_contacted": date_contacted,
        "notes": notes,
    }
    if outcomes is not None:
        update["outcomes"] = outcomes
    return row.to_body().model_copy(update=update), []


# --- sidebar ------------------------------------------------------------------------------


def open_badge(summary: PublisherNotificationSummary) -> NavBadge | None:
    """The sidebar pill: rows with status Open. None when there are none to show."""
    if summary.open is None or summary.open <= 0:
        return None
    return NavBadge(f"{summary.open:,}", Tone.RED)
