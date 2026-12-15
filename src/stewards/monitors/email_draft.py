"""The publisher email draft.

Publisher-facing copy, so it is a golden-file test in `tests/unit/test_email_draft.py`.
The app never sends: this string exists only to be copied out of the row pop-up.
"""

from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import quote

from stewards.api.models import (
    DatasetStallDetail,
    Incident,
    NotificationProblem,
    PublisherNotification,
    StallDetail,
)
from stewards.monitors.registry import Monitor, get_monitor
from stewards.monitors.transforms import EMPTY, parse_detail, resolve_field

REPLY_WINDOW_DAYS = 5

_OBSERVATIONS = {
    "dataset_stall": (
        "every feed in this dataset has stopped publishing new or updated items, and has "
        "been silent for {days} days. The last change we recorded on any of them was "
        "{evidence}. Nothing new is reaching the services that consume your data."
    ),
    "dataset_orphaned_children": (
        "{evidence} items in this dataset reference a parent that the feed does not "
        "contain: ScheduledSessions whose superEvent is missing from the SessionSeries "
        "feed, or Slots without their FacilityUse. A consumer cannot display these items "
        "at all, because the parent carries the name, location and activity."
    ),
    "dataset_future_decline": (
        "we have recorded a falling count of opportunities starting in the future for "
        "{days} days: {evidence} fewer items are visible to consumers now than at the start "
        "of the window we compare against. A decline of this shape usually means items are "
        "being deleted or allowed to expire faster than new ones are published."
    ),
    "single_feed_stall": (
        "the feed still responds with HTTP 200, but the most recent modified timestamp "
        "has not advanced for {days} days. The last change we recorded was {evidence}."
    ),
    "feed_ingestion_error": (
        "our daily crawl has failed to ingest the feed on {days} consecutive days, either "
        "because the endpoint did not respond correctly or because the page it returned "
        "could not be parsed. The last successful ingestion was {evidence}."
    ),
}

_DEFAULT_OBSERVATION = (
    "this {entity} has been failing the {monitor} check for {days} days. "
    "First detected {evidence}."
)

_EVIDENCE_FIELDS = {
    "single_feed_stall": "last_modified",
    "feed_ingestion_error": "last_completed",
    "dataset_orphaned_children": "orphan_count",
    "dataset_stall": "last_modified",
    "dataset_future_decline": "drop",
}


# --- stalls: the steward's personal letter ----------------------------------------------

#: Left for the steward to fill in: the stall letter is written in their own name.
STEWARD_PLACEHOLDER = "[[STEWARD NAME]]"

#: What one stall is called in the subject, per monitor. These monitors get `_stall_letter`.
_STALL_SUBJECTS = {
    "dataset_stall": "dataset-wide stall",
    "single_feed_stall": "feed stall",
}


def _days(days: int | None) -> str:
    if days is None:
        return ""
    return f" ({days} day)" if days == 1 else f" ({days} days)"


def _since(day: date | None, days: int | None) -> str:
    if day is None:
        return " in the period we monitor."
    return f" since {day.isoformat()}{_days(days)}."


def _stall_lines(monitor: Monitor, incident: Incident) -> list[str]:
    """One sentence per silent feed, naming it by its endpoint where we know it.

    "Has not published new or updated data" holds whether the feed stopped changing or
    stopped answering, which is all a stall can tell us.
    """
    detail = parse_detail(monitor, incident)
    if isinstance(detail, DatasetStallDetail):
        if not detail.feeds:
            return [
                "None of the feeds in this dataset has published new or updated data"
                + _since(detail.last_modified, incident.days_open)
            ]
        return [
            f"{feed.feed_url or feed.feed_name or feed.feed_id or 'One'} feed has not "
            "published new or updated data" + _since(feed.last_published, feed.consecutive_days)
            for feed in detail.feeds
        ]
    last_modified = detail.last_modified if isinstance(detail, StallDetail) else None
    name = incident.feed_url or incident.feed_name or "One"
    return [
        f"{name} feed has not published new or updated data"
        + _since(last_modified or incident.first_detected, incident.days_open)
    ]


def _dataset_url(monitor: Monitor, incident: Incident) -> str | None:
    url = getattr(parse_detail(monitor, incident), "dataset_url", None)
    return url if isinstance(url, str) and url else None


def _stall_subject(monitor: Monitor, incident: Incident) -> str:
    """The dataset's name where we have it: a feed's own name ("events") says little."""
    name = getattr(parse_detail(monitor, incident), "dataset_name", None) or (
        resolve_field(monitor, incident, monitor.summary_field) or incident.publisher_name
    )
    return f"OpenActive data check: {name} — {_STALL_SUBJECTS[monitor.id]}"


def _stall_letter(
    subject: str, publisher_name: str, stalls: list[tuple[Monitor, Incident]]
) -> str:
    """The steward's letter for one or more stalls, grouped under the dataset they are in."""
    by_dataset: dict[str | None, list[str]] = {}
    for monitor, incident in stalls:
        by_dataset.setdefault(_dataset_url(monitor, incident), []).extend(
            _stall_lines(monitor, incident)
        )
    issues = sum(len(lines) for lines in by_dataset.values())
    what = (
        "a potential issue that our analytics systems have identified in one of your data feeds"
        if issues == 1
        else "potential issues that our analytics systems have identified in your data feeds"
    )
    body: list[str] = []
    if len(by_dataset) == 1:
        [(url, lines)] = by_dataset.items()
        body = [
            f"We are reaching out to make you aware of {what}" + (f" at {url}" if url else "."),
            "",
            *lines,
        ]
    else:
        body = [f"We are reaching out to make you aware of {what}:"]
        for url, lines in by_dataset.items():
            body += ["", url or "Other feeds", *lines]

    return "\n".join(
        [
            f"Subject: {subject}",
            "",
            f"Dear {publisher_name} team,",
            "",
            f"My name is {STEWARD_PLACEHOLDER}, I'm a data steward at OpenActive. "
            "First of all, thank you very much for your ongoing contribution to the "
            "OpenActive ecosystem. Your data plays an important role in making physical "
            "activity accessible across the community.",
            "",
            *body,
            "",
            "We wanted to flag this in case it's unintentional, and are happy to help however "
            "useful. Please let us know if you have any questions or need any support from us.",
            "",
            "Kind regards,",
            "",
            STEWARD_PLACEHOLDER,
            "Data Steward, OpenActive",
        ]
    )


def _evidence(monitor: Monitor, incident: Incident) -> str:
    """The figure or date the observation sentence cites.

    Falls back to when we first saw the incident, and to em dash for a monitor that measures
    a snapshot and so has no first-detected date either.
    """
    attr = _EVIDENCE_FIELDS.get(monitor.id)
    value = getattr(parse_detail(monitor, incident), attr, None) if attr else None
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, int):
        return f"{value:,}"
    if incident.first_detected is not None:
        return incident.first_detected.isoformat()
    return EMPTY


def _first_detected(incident: Incident) -> str:
    """When we first saw it and how long it has been open, where the monitor reports them.

    A monitor that measures a snapshot has neither, and an invented date in a publisher
    email is worse than an absent one.
    """
    if incident.first_detected is None:
        return f"{EMPTY} (this monitor reports a snapshot, not an age)"
    if incident.days_open is None:
        return incident.first_detected.isoformat()
    return f"{incident.first_detected.isoformat()} ({incident.days_open} days open)"


def _observation(monitor: Monitor, incident: Incident) -> str:
    """The sentence saying what we saw, in the monitor's own publisher-facing words."""
    template = _OBSERVATIONS.get(monitor.id, _DEFAULT_OBSERVATION)
    return template.format(
        days=incident.days_open,
        evidence=_evidence(monitor, incident),
        monitor=monitor.name.lower(),
        entity=monitor.entity,
    )


def subject_line(monitor: Monitor, incident: Incident) -> str:
    """Names whatever the monitor says identifies one of its incidents."""
    named = resolve_field(monitor, incident, monitor.summary_field)
    subject = str(named) if named not in (None, "") else f"OpenActive {monitor.entity}"
    return f"OpenActive data check: {subject} — {monitor.name.lower()}"


def _identifying_lines(monitor: Monitor, incident: Incident) -> list[str]:
    """The block naming what we are writing about, as the monitor declares it."""
    lines = []
    for label, path in monitor.email_fields:
        value = resolve_field(monitor, incident, path)
        lines.append(f"{label}: {value if value not in (None, '') else EMPTY}")
    return lines


def draft_email(
    monitor: Monitor,
    incident: Incident,
    snapshot_date: date,
    *,
    sender_name: str = "The ODI data stewards team",
) -> str:
    """A copyable message: what we observed, for how long, and what we need by when.

    A stall is the steward's own letter instead (`_stall_letter`), signed by them.
    """
    if monitor.id in _STALL_SUBJECTS:
        return _stall_letter(
            _stall_subject(monitor, incident), incident.publisher_name, [(monitor, incident)]
        )
    observation = _observation(monitor, incident)
    reply_by = (snapshot_date + timedelta(days=REPLY_WINDOW_DAYS)).isoformat()

    return "\n".join(
        [
            f"Subject: {subject_line(monitor, incident)}",
            "",
            f"Hello {incident.publisher_name} team,",
            "",
            "We monitor the OpenActive feeds you publish as part of the open data service.",
            f"In our snapshot of {snapshot_date.isoformat()}, {observation}",
            "",
            *_identifying_lines(monitor, incident),
            f"First detected: {_first_detected(incident)}",
            "",
            f"Could you confirm whether the export that populates this {monitor.entity} is "
            "still running,",
            f"and let us know by {reply_by} if you need help investigating.",
            "",
            f"No action is needed on our side once the {monitor.entity} resumes; the check "
            "clears itself",
            "on the next daily snapshot.",
            "",
            "Thank you,",
            sender_name,
        ]
    )


def _known_problems(
    row: PublisherNotification, *, resolved: bool
) -> list[tuple[Monitor, Incident, NotificationProblem]]:
    """The row's open or resolved problems with their monitors, skipping unknown monitors.

    An unknown monitor has no wording to describe it, and a guess in a publisher email is
    worse than leaving it out; the steward still sees it in the problem table.
    """
    known = []
    for problem in row.problems:
        if (problem.resolved_on is not None) != resolved:
            continue
        try:
            monitor = get_monitor(problem.monitor_id)
        except KeyError:
            continue
        incident = problem.as_incident(row.publisher_id, row.publisher_name)
        known.append((monitor, incident, problem))
    return known


def _issues(count: int) -> str:
    return f"{count} issue" if count == 1 else f"{count} issues"


def _resolved_sections(
    resolved: list[tuple[Monitor, Incident, NotificationProblem]],
) -> list[str]:
    lines: list[str] = []
    for number, (monitor, incident, problem) in enumerate(resolved, start=1):
        resolved_on = problem.resolved_on.isoformat() if problem.resolved_on else EMPTY
        lines += [
            f"{number}. {monitor.name}",
            *_identifying_lines(monitor, incident),
            f"Resolved: {resolved_on}",
            "",
        ]
    return lines


def _publisher_letter(
    row: PublisherNotification,
    snapshot_date: date,
    *,
    sender_name: str = "The ODI data stewards team",
) -> str:
    """One message covering every problem on the row; empty if none can be described.

    A single open problem reads exactly as the per-incident draft does, and a row whose
    open problems are all stalls gets the stall letter. Problems the daily job has marked
    resolved are reported as cleared, after any that are still open.
    """
    still_open = _known_problems(row, resolved=False)
    resolved = _known_problems(row, resolved=True)
    if not still_open and not resolved:
        return ""
    if len(still_open) == 1 and not resolved:
        monitor, incident, _ = still_open[0]
        return draft_email(monitor, incident, snapshot_date, sender_name=sender_name)
    if not resolved and all(monitor.id in _STALL_SUBJECTS for monitor, _, _ in still_open):
        return _stall_letter(
            f"OpenActive data check: {row.publisher_name} — "
            f"{_issues(len(still_open)).replace('issue', 'feed stall')}",
            row.publisher_name,
            [(monitor, incident) for monitor, incident, _ in still_open],
        )

    if not still_open:
        cleared = (
            "the issue we raised with you has cleared."
            if len(resolved) == 1
            else f"the {len(resolved)} issues we raised with you have cleared."
        )
        return "\n".join(
            [
                f"Subject: OpenActive data check: {row.publisher_name} — "
                f"{_issues(len(resolved))} resolved",
                "",
                f"Hello {row.publisher_name} team,",
                "",
                "We monitor the OpenActive feeds you publish as part of the open data service.",
                f"In our snapshot of {snapshot_date.isoformat()}, {cleared}",
                "",
                *_resolved_sections(resolved),
                "No further action is needed on your side.",
                "",
                "Thank you,",
                sender_name,
            ]
        )

    reply_by = (snapshot_date + timedelta(days=REPLY_WINDOW_DAYS)).isoformat()
    sections: list[str] = []
    for number, (monitor, incident, _) in enumerate(still_open, start=1):
        sections += [
            f"{number}. {monitor.name}: {_observation(monitor, incident)}",
            *_identifying_lines(monitor, incident),
            f"First detected: {_first_detected(incident)}",
            "",
        ]
    one = len(still_open) == 1
    subject = _issues(len(still_open))
    if resolved:
        subject = f"{len(still_open)} open, {len(resolved)} resolved"
    since: list[str] = []
    if resolved:
        since = [
            "Since we last wrote, this issue has cleared and needs no further action:"
            if len(resolved) == 1
            else "Since we last wrote, these issues have cleared and need no further action:",
            "",
            *_resolved_sections(resolved),
        ]

    return "\n".join(
        [
            f"Subject: OpenActive data check: {row.publisher_name} — {subject}",
            "",
            f"Hello {row.publisher_name} team,",
            "",
            "We monitor the OpenActive feeds you publish as part of the open data service.",
            f"In our snapshot of {snapshot_date.isoformat()}, we found "
            f"{_issues(len(still_open))} with your data.",
            "",
            *sections,
            "Could you look into this," if one else "Could you look into each of these,",
            f"and let us know by {reply_by} if you need help investigating.",
            "",
            *since,
            "No action is needed on our side once it is fixed; the check clears itself"
            if one
            else "No action is needed on our side once each is fixed; the checks clear "
            "themselves",
            "on the next daily snapshot.",
            "",
            "Thank you,",
            sender_name,
        ]
    )


_SIGN_OFFS = ("Thank you,", "Kind regards,")


def response_form_link(template: str, reference: str) -> str:
    """The reply form link for one notification row; empty if there's no template."""
    if not template or "{reference}" not in template:
        return ""
    return template.replace("{reference}", quote(reference, safe=""))


def _with_form_link(draft: str, link: str) -> str:
    """Put the reply form paragraph just above the sign-off."""
    if not draft or not link:
        return draft
    lines = draft.split("\n")
    ends = [i for i, line in enumerate(lines) if line in _SIGN_OFFS]
    at = ends[-1] if ends else len(lines)
    paragraph = [
        "Please use this short form to let us know you've received this,"
        "and what you're doing about it:",
        link,
        "",
    ]
    return "\n".join(lines[:at] + paragraph + lines[at:])


def draft_publisher_email(
    row: PublisherNotification,
    snapshot_date: date,
    *,
    sender_name: str = "The ODI data stewards team",
    form_url: str = "",
) -> str:
    """The publisher email for a row, with the reply form link when something is still open."""
    draft = _publisher_letter(row, snapshot_date, sender_name=sender_name)
    if not _known_problems(row, resolved=False):
        return draft
    return _with_form_link(draft, response_form_link(form_url, row.id))
