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


def _alerts(row: PublisherNotification, today: date) -> list[tuple[str, str]]:
    """Every alert on the row today, as (short name, full reason). Empty means no alert."""
    if not is_active(row):
        return []
    alerts: list[tuple[str, str]] = []
    # A Resolved row is waiting to be closed, not to be contacted.
    if status_token(row) in WORKING_STATUSES:
        if row.date_contacted is None:
            alerts.append((NEVER_CONTACTED, "Never contacted"))
        elif (days_since := (today - row.date_contacted).days) > FOLLOW_UP_DAYS:
            alerts.append((FOLLOW_UP, f"No follow-up for {days_since} days"))
    for problem in row.problems:
        if (reason := problem_alert(problem)) is not None:
            alerts.append((PAST_THRESHOLD, reason))
        elif (reason := resolution_alert(problem, row)) is not None:
            alerts.append((TELL_PUBLISHER, reason))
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
        haystack = " ".join((row.publisher_name, row.publisher_id, row.contact or "", label))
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
