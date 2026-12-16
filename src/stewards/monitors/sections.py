"""A sidebar section as one page: which checks it holds, and which one is on show.

Each section answers one question, and the checks inside it answer it from different
angles, so they share a page and a switch rather than taking a sidebar row each. Nothing
here touches Streamlit: the page component asks these functions what to draw.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from stewards.monitors.overview import NavBadge
from stewards.monitors.registry import Group, Monitor, monitors_in_group
from stewards.monitors.thresholds import Tone

#: The query parameter naming the check to open, so a link from a Slack digest or a
#: shared URL lands on the right one. The page consumes it on arrival and the switch
#: owns the choice from then on.
CHECK_PARAM = "check"


@dataclass(frozen=True, slots=True)
class Option:
    """One choice on a section's switch: the check, its label, and the tone of its count."""

    monitor: Monitor
    label: str
    tone: Tone | None


def checks(group: Group) -> tuple[Monitor, ...]:
    """The checks in this section, in registry order."""
    return tuple(monitors_in_group(group))


def state_key(group: Group) -> str:
    """Where the page remembers which check the steward last looked at."""
    return f"section_check_{group.name.lower()}"


def opening_choice(group: Group, requested: str | None, remembered: str | None) -> Monitor:
    """The check to show: the one the link names, else the last one looked at, else the
    first in the section.

    An id this section does not hold is ignored rather than raised on. A stale link should
    open the section, not an error page.
    """
    held = checks(group)
    by_id = {monitor.id: monitor for monitor in held}
    for candidate in (requested, remembered):
        if candidate is not None and candidate in by_id:
            return by_id[candidate]
    return held[0]


def options(group: Group, badges: Mapping[str, NavBadge]) -> tuple[Option, ...]:
    """A choice per check, carrying its count where it has one.

    The counts used to sit in the sidebar, one per row. With several checks to a row they
    belong here instead, where they say which check to open before it is opened.
    """
    built: list[Option] = []
    for monitor in checks(group):
        badge = badges.get(monitor.id)
        label = f"{monitor.name} ({badge.text})" if badge is not None else monitor.name
        built.append(Option(monitor, label, badge.tone if badge is not None else None))
    return tuple(built)


#: Worst first, and only the states that want a steward. Green means open items with a
#: healthy trend, and grey means the batch reported nothing — neither is a call for help.
_SEVERITY = (Tone.RED, Tone.AMBER)


def attention(group: Group, badges: Mapping[str, NavBadge]) -> Tone | None:
    """The worst tone among this section's checks; None when nothing needs attention."""
    found = {o.tone for o in options(group, badges) if o.tone is not None}
    return next((tone for tone in _SEVERITY if tone in found), None)
