"""Threshold and RAG classification.

The API owns `days_open` and `past_threshold`; this module owns only how they are displayed.
`days_open == threshold` is past threshold — that boundary is the thing most likely to be
quietly wrong, so it is asserted directly in `tests/unit/test_thresholds.py`.
"""

from __future__ import annotations

from enum import StrEnum
from math import ceil


class Tone(StrEnum):
    RED = "red"
    AMBER = "amber"
    GREEN = "green"
    GREY = "grey"


def is_past_threshold(days_open: int, threshold_days: int) -> bool:
    """True when an incident has reached the contact threshold (inclusive)."""
    return days_open >= threshold_days


def days_tone(days_open: int, threshold_days: int) -> Tone:
    """Red at or past the threshold, amber from halfway, grey below that."""
    if days_open >= threshold_days:
        return Tone.RED
    if days_open >= ceil(threshold_days / 2):
        return Tone.AMBER
    return Tone.GREY


def days_label(days_open: int) -> str:
    return f"{days_open}d"


_STATUS_TONES = {
    "contact_due": Tone.RED,
    "not_contacted": Tone.RED,
    "overdue": Tone.RED,
    "awaiting_reply": Tone.AMBER,
    "contacted": Tone.AMBER,
    "monitoring": Tone.AMBER,
    "resolved": Tone.GREEN,
    "on_target": Tone.GREEN,
    "new": Tone.GREY,
    # The admin API reports every incident as simply `open`: it tracks detection, not the
    # contact conversation, so the token carries no workflow state and stays grey.
    "open": Tone.GREY,
    # The publisher notification list's own workflow: a steward is working the row, or
    # has finished with it.
    "in_progress": Tone.AMBER,
    "closed": Tone.GREEN,
    "excluded": Tone.GREY,
    # The quality assessment reports the state of the feed itself rather than of a contact
    # conversation, and sends its tokens upper case — see the case folding below.
    "ok": Tone.GREEN,
    "warning": Tone.AMBER,
    "error": Tone.RED,
    # Schema compliance: a feed meets the standard, falls short of it, or breaks it.
    "pass": Tone.GREEN,
    "fail": Tone.RED,
    # What a publisher said on the reply form. `need_help` is red because it is a queue to
    # act on; `not_an_issue` is grey because it is their judgement, not a state of the feed.
    "fixed": Tone.GREEN,
    "fixing": Tone.AMBER,
    "need_help": Tone.RED,
    "not_an_issue": Tone.GREY,
}

_STATUS_LABELS = {
    "contact_due": "Contact due",
    "not_contacted": "Not contacted",
    "overdue": "Overdue",
    "awaiting_reply": "Awaiting reply",
    "contacted": "Contacted",
    "monitoring": "Monitoring",
    "resolved": "Resolved",
    "on_target": "On target",
    "new": "New",
    "open": "Open",
    "in_progress": "In progress",
    "closed": "Closed",
    "excluded": "Excluded",
    "ok": "OK",
    "warning": "Warning",
    "error": "Error",
    "pass": "Pass",
    "fail": "Fail",
    "fixed": "Fixed",
    "fixing": "Fixing",
    "need_help": "Need help",
    "not_an_issue": "Not an issue",
}


def _token(status: str) -> str:
    """The vocabulary is case-insensitive: the admin API sends `open`, the quality
    assessment sends `OK`, and both name a status this module already knows."""
    return status.strip().lower()


def status_label(status: str) -> str:
    """Human label for an API status token, falling back to a de-slugged form."""
    fallback = status.replace("_", " ").capitalize() or "Unknown"
    return _STATUS_LABELS.get(_token(status), fallback)


def status_tone(status: str) -> Tone:
    return _STATUS_TONES.get(_token(status), Tone.GREY)


def score_tone(score: float | None) -> Tone:
    """Coverage and quality percentages: on target at 80, watch from 60."""
    if score is None:
        return Tone.GREY
    if score >= 80:
        return Tone.GREEN
    if score >= 60:
        return Tone.AMBER
    return Tone.RED


def band_tone(value: float | None, warn_below: float) -> Tone:
    """A percentage shaded against one declared bar: green at or above it, amber below.

    For a figure whose rule is its own rather than the score's. `score_tone` bands at 80 and
    60, so a measure that warns at 90 would read green at 85 — the table shading a cell green
    while the row carrying it warns. Two bands, not three: a bar says met or not met, and
    there is no second cut-off to call red.
    """
    if value is None:
        return Tone.GREY
    return Tone.GREEN if value >= warn_below else Tone.AMBER


#: Where a risk share stops being noise, and where it becomes the dataset's whole story.
RISK_AMBER = 20.0
RISK_RED = 50.0


def risk_tone(share: float | None) -> Tone:
    """The mirror of `score_tone`, for a percentage where high is bad.

    A share of something broken cannot be shaded on the score scale: 100% orphaned would
    render green. Red from half the items, amber from a fifth.
    """
    if share is None:
        return Tone.GREY
    if share >= RISK_RED:
        return Tone.RED
    if share >= RISK_AMBER:
        return Tone.AMBER
    return Tone.GREEN
