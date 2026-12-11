"""What to write to the notification list, given today's findings and its current rows. Pure.

One active row per publisher. A raised finding is appended to the publisher's active row,
or opens a new row if there is none; a finding whose incident is already on any active row
is not raised again. Every stored problem the job can recognise is refreshed with today's
evidence while its incident is open. Once the incident has closed, the problem is stamped
with `resolved_on`, the first day the job sees it closed, and what happens next depends on
the rest of the row:

- While every problem on the row is resolved, they are all kept, so the steward reviewing
  the row before closing it can see what the problems were. An Open or In progress row in
  that state is set to Resolved, with a note saying so.
- While something on the row is still open, a resolved problem is dropped from an Open row.
  On an In progress row, where a steward is already talking to the publisher, it is kept
  until the row's `date_contacted` is on or after `resolved_on`, so the steward knows to tell
  the publisher.

A Resolved row is still active: when a problem on it comes back, or a new one is raised for
the publisher, it goes back to In progress if it has a contact date and Open if not. Those two
moves are the only status changes the job makes.

Problems it cannot recognise — typed by hand for a monitor it does not read, or with nothing
to key on — are kept exactly as stored, and count as open.

Closed rows are never touched, so an incident that reopens after its row was closed is
raised again on a new row. Excluded rows are never touched either, but they hold their
datasets back: nothing is raised for a dataset an Excluded row names (its `dataset_url`, or
any of its problems'), nor for an incident stored on one, until a steward changes the status.

A row's `dataset_url` is its first problem's dataset. An active row stored without one has it
filled in; one that has it keeps it, even as the problems change.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from stewards.api.models import (
    Incident,
    NotificationProblem,
    PublisherNotification,
    PublisherNotificationBody,
)
from stewards.monitors.publisher_notifications import (
    EXCLUDED_STATUS,
    FIXED_STATUS,
    IN_PROGRESS_STATUS,
    OPEN_STATUS,
    RESOLVED_STATUS,
    WORKING_STATUSES,
    is_active,
    status_token,
)
from stewards.outreach.decide import Finding, Snapshot
from stewards.outreach.keys import dataset_url, problem_payload, stored_key

NEW_ROW_STATUS = OPEN_STATUS

#: The admin API's publisher id for a dataset whose publisher it could not name. A row for
#: it would gather unrelated datasets under no one to contact, so such a finding is reported
#: and not raised.
UNKNOWN_PUBLISHER_ID = "pub_unknown"


@dataclass(frozen=True, slots=True)
class Create:
    body: PublisherNotificationBody
    added: tuple[Finding, ...]

    @property
    def publisher_name(self) -> str:
        return self.body.publisher_name or ""


@dataclass(frozen=True, slots=True)
class Update:
    row: PublisherNotification
    body: PublisherNotificationBody
    added: tuple[Finding, ...] = ()
    refreshed: int = 0
    dropped: int = 0
    resolved: bool = False
    """Every problem on the row is resolved and the job set it to Resolved: review and close."""
    stamped: int = 0
    """Problems seen closed for the first time today and kept, marked resolved."""
    reopened: bool = False
    """A Resolved row has an open problem again and went back to Open or In progress."""

    @property
    def publisher_name(self) -> str:
        return self.body.publisher_name or self.row.id


Action = Create | Update


@dataclass(frozen=True, slots=True)
class Skipped:
    finding: Finding
    reason: str


@dataclass(frozen=True, slots=True)
class Plan:
    actions: tuple[Action, ...] = ()
    skipped: tuple[Skipped, ...] = ()
    unreadable: tuple[str, ...] = ()
    """Ids of active rows whose stored problems are not a list: left alone entirely."""


@dataclass(slots=True)
class _Draft:
    """An active row's problems as they will be saved, built up item by item."""

    row: PublisherNotification
    before: list[Any]
    after: list[Any] = field(default_factory=list)
    keys: set[str] = field(default_factory=set)
    added: list[Finding] = field(default_factory=list)
    refreshed: int = 0
    dropped: int = 0
    stamped: int = 0
    closed: dict[int, tuple[bool, bool]] = field(default_factory=dict)
    """Index in `after` of each problem whose incident has closed: (stamped today, told)."""


def reconcile(
    snapshot: Snapshot,
    findings: Iterable[Finding],
    rows: Sequence[PublisherNotification],
    today: date,
) -> Plan:
    open_by_key = snapshot.by_key()
    drafts: list[_Draft] = []
    unreadable: list[PublisherNotification] = []
    for row in rows:
        if not is_active(row):
            continue
        raw = [] if row.problems_raw is None else row.problems_raw
        if not isinstance(raw, list):
            unreadable.append(row)
            continue
        drafts.append(_refresh(row, raw, snapshot, open_by_key, today))

    claimed = {key: draft.row.id for draft in drafts for key in draft.keys}
    target = _target_rows(drafts)
    blocked = {row.publisher_id for row in unreadable}
    excluded = _exclusions(rows)
    new_rows: dict[str, list[Finding]] = {}
    skipped: list[Skipped] = []

    for finding in findings:
        reason = _skip_reason(finding, claimed, blocked, excluded)
        if reason is not None:
            skipped.append(Skipped(finding, reason))
            continue
        key = finding.key
        assert key is not None  # _skip_reason rejects a finding with no key
        publisher_id = finding.incident.publisher_id
        payload = problem_payload(
            finding.incident, key=key, recorded_on=today, rule_id=finding.rule.id
        )
        draft = target.get(publisher_id)
        if draft is not None:
            draft.after.append(payload)
            draft.added.append(finding)
            claimed[key] = draft.row.id
        else:
            new_rows.setdefault(publisher_id, []).append(finding)
            claimed[key] = f"the new row for {finding.incident.publisher_name}"

    taken = {row.id for row in rows}
    actions: list[Action] = [
        update for draft in drafts if (update := _update(draft, today)) is not None
    ]
    for added in new_rows.values():
        create = _create(added, today, taken)
        taken.add(create.body.id)
        actions.append(create)
    actions.sort(key=lambda action: action.publisher_name.casefold())
    return Plan(tuple(actions), tuple(skipped), tuple(row.id for row in unreadable))


def _refresh(
    row: PublisherNotification,
    raw: list[Any],
    snapshot: Snapshot,
    open_by_key: dict[str, Incident],
    today: date,
) -> _Draft:
    draft = _Draft(row, list(raw))
    for item in raw:
        problem = _parse(item)
        key = (
            None
            if problem is None
            else stored_key(problem, row.publisher_id, row.publisher_name)
        )
        if problem is None or key is None or problem.monitor_id not in snapshot.monitor_ids:
            draft.after.append(item)
            if key is not None:
                draft.keys.add(key)
            continue
        incident = open_by_key.get(key)
        if incident is None:
            told = _publisher_told(problem, row)
            stamped = problem.resolved_on is None
            if stamped:
                item = {**item, "resolved_on": today.isoformat()}
            draft.closed[len(draft.after)] = (stamped, told)
            draft.after.append(item)
            draft.keys.add(key)
            continue
        draft.after.append(
            problem_payload(
                incident,
                key=key,
                recorded_on=problem.recorded_on or today,
                rule_id=problem.rule_id,
            )
        )
        draft.keys.add(key)
        draft.refreshed += 1
    return draft


def _publisher_told(problem: NotificationProblem, row: PublisherNotification) -> bool:
    """A steward has contacted the publisher since the job marked this problem resolved."""
    return (
        problem.resolved_on is not None
        and row.date_contacted is not None
        and row.date_contacted >= problem.resolved_on
    )


def _parse(item: Any) -> NotificationProblem | None:
    """A stored item as a problem. The row model has already validated every dict in it."""
    return NotificationProblem.model_validate(item) if isinstance(item, dict) else None


def _target_rows(drafts: Sequence[_Draft]) -> dict[str, _Draft]:
    """Each publisher's earliest active row: the one new problems are appended to."""
    target: dict[str, _Draft] = {}
    for draft in sorted(drafts, key=lambda d: (_created(d.row), d.row.id)):
        if draft.row.publisher_id:
            target.setdefault(draft.row.publisher_id, draft)
    return target


def _created(row: PublisherNotification) -> datetime:
    return row.created_at.replace(tzinfo=None) if row.created_at else datetime.max


def _exclusions(rows: Sequence[PublisherNotification]) -> dict[str, str]:
    """Every dataset URL and incident key an Excluded row names, to that row's id."""
    excluded: dict[str, str] = {}
    for row in rows:
        if status_token(row) != EXCLUDED_STATUS:
            continue
        names: list[str | None] = [row.dataset_url]
        raw = row.problems_raw if isinstance(row.problems_raw, list) else []
        for item in raw:
            problem = _parse(item)
            if problem is None:
                continue
            names.append(dataset_url(problem.as_incident(row.publisher_id, row.publisher_name)))
            names.append(stored_key(problem, row.publisher_id, row.publisher_name))
        for name in names:
            if name and name.strip():
                excluded.setdefault(name.strip(), row.id)
    return excluded


def _skip_reason(
    finding: Finding, claimed: dict[str, str], blocked: set[str], excluded: dict[str, str]
) -> str | None:
    if finding.suppressed_by is not None:
        return f"suppressed by {finding.suppressed_by} on the same dataset"
    if finding.key is None:
        return "no feed id or dataset URL to recognise it by"
    publisher_id = finding.incident.publisher_id.strip()
    if not publisher_id or publisher_id == UNKNOWN_PUBLISHER_ID:
        return "the publisher is not identified"
    for name in (finding.dataset_url, finding.key):
        if name and name in excluded:
            return f"excluded on {excluded[name]}"
    if finding.key in claimed:
        return f"already on {claimed[finding.key]}"
    if finding.incident.publisher_id in blocked:
        return "the publisher's active row has unreadable problems"
    return None


def _settle(draft: _Draft) -> None:
    """Keep or drop each problem whose incident has closed, once the row's final shape is known.

    It runs after today's findings are appended, because a new problem makes the row open
    again.
    """
    still_open = any(index not in draft.closed for index in range(len(draft.after)))
    status = status_token(draft.row)
    # A Resolved row going back to work keeps them as the status it returns to would.
    keeps_until_told = status == IN_PROGRESS_STATUS or (
        status == RESOLVED_STATUS and draft.row.date_contacted is not None
    )
    kept: list[Any] = []
    for index, item in enumerate(draft.after):
        closed = draft.closed.get(index)
        if closed is None:
            kept.append(item)
            continue
        stamped, told = closed
        if still_open and (not keeps_until_told or told):
            draft.dropped += 1
            continue
        kept.append(item)
        draft.stamped += stamped
    draft.after = kept
    draft.closed = {}


def _all_resolved(problems: Sequence[Any]) -> bool:
    return bool(problems) and all(
        isinstance(item, dict) and item.get("resolved_on") for item in problems
    )


def _status_after(draft: _Draft) -> str:
    """The row's status once its problems are settled. Anything else is the steward's."""
    row = draft.row
    status = status_token(row)
    if status in WORKING_STATUSES and _all_resolved(draft.after):
        return RESOLVED_STATUS
    if status == RESOLVED_STATUS and draft.after and not _all_resolved(draft.after):
        return IN_PROGRESS_STATUS if row.date_contacted is not None else OPEN_STATUS
    return row.status


def _reply_note(row: PublisherNotification) -> str | None:
    """ "Publisher said fixed on <date>", or None.

    Written once. The reply columns are read-only to the job as they are to a steward, so
    the note is the only way what the publisher claimed reaches the row's own history and
    its exports. Skipped when the note is already there, so a run that changes nothing else
    does not write, and skipped when the reply gives no date: "fixed" with no date is a
    claim about nothing in particular, and inventing the day we heard it would be worse.
    """
    if row.response_status != FIXED_STATUS or row.fix_by is None:
        return None
    note = f"Publisher said fixed on {row.fix_by.isoformat()}."
    return None if note in (row.notes or "") else note


def _update(draft: _Draft, today: date) -> Update | None:
    _settle(draft)
    url = draft.row.dataset_url or _row_dataset_url(draft)
    status = _status_after(draft)
    reply_note = _reply_note(draft.row)
    unchanged = draft.after == draft.before and url == draft.row.dataset_url
    if unchanged and status == draft.row.status and reply_note is None:
        return None
    resolved = status == RESOLVED_STATUS and status != draft.row.status
    reopened = status_token(draft.row) == RESOLVED_STATUS and status != draft.row.status
    body = draft.row.to_body().model_copy(
        update={
            "problems": draft.after,
            "dataset_url": url,
            "status": status,
            **_derived(draft.after),
        }
    )
    if resolved:
        note = f"All problems resolved as of {today.isoformat()}; review and close."
        body = body.model_copy(update={"notes": _append_note(body.notes, note)})
    if reply_note is not None:
        body = body.model_copy(update={"notes": _append_note(body.notes, reply_note)})
    return Update(
        draft.row,
        body,
        tuple(draft.added),
        draft.refreshed,
        draft.dropped,
        resolved,
        draft.stamped,
        reopened,
    )


def _create(added: Sequence[Finding], today: date, taken: set[str]) -> Create:
    """A new Open row. `notes` is left empty: it belongs to the stewards."""
    incident = added[0].incident
    problems = [
        problem_payload(f.incident, key=f.key or "", recorded_on=today, rule_id=f.rule.id)
        for f in added
    ]
    body = PublisherNotificationBody(
        id=new_row_id(incident.publisher_id, today, taken),
        publisher_id=incident.publisher_id,
        publisher_name=incident.publisher_name,
        dataset_url=next((f.dataset_url for f in added if f.dataset_url), None),
        status=NEW_ROW_STATUS,
        problems=problems,
        **_derived(problems),
    )
    return Create(body, tuple(added))


def _row_dataset_url(draft: _Draft) -> str | None:
    """The first dataset named by the row's problems as they will be saved, if any."""
    row = draft.row
    for item in draft.after:
        problem = _parse(item)
        if problem is not None:
            url = dataset_url(problem.as_incident(row.publisher_id, row.publisher_name))
            if url:
                return url
    return None


def new_row_id(publisher_id: str, today: date, taken: set[str]) -> str:
    """`pn_<publisher>-<YYYYMMDD>`, suffixed `-2`, `-3`, … if that id is already used."""
    base = f"pn_{publisher_id.removeprefix('pub_')}-{today:%Y%m%d}"
    candidate, n = base, 1
    while candidate in taken:
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def _derived(problems: Sequence[Any]) -> dict[str, Any]:
    """The row's summary columns, recomputed from its problems.

    A resolved problem still counts and still names its monitor, because it is still on the
    row, but its `days_open` stopped at the day it closed, so it does not age the row.
    """
    items = [item for item in problems if isinstance(item, dict)]
    monitors = dict.fromkeys(
        m for item in items if isinstance(m := item.get("monitor_id"), str) and m
    )
    ages = [
        d
        for item in items
        if isinstance(d := item.get("days_open"), int)
        and not isinstance(d, bool)
        and not item.get("resolved_on")
    ]
    return {
        "problem_count": len(items),
        "monitors": tuple(monitors),
        "oldest_days_open": max(ages) if ages else None,
    }


def _append_note(notes: str | None, note: str) -> str:
    return f"{notes.rstrip()}\n{note}" if notes and notes.strip() else note
