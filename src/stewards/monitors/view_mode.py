"""Summary or Full: how much of a page to draw.

Summary keeps the page's paragraph, its headline figures and its chart, and leaves the
table out. Both modes read the same snapshot and show the same figures, so two people
looking at one page in different modes can never quote different numbers at each other.
"""

from __future__ import annotations

from enum import StrEnum

from stewards.monitors.registry import Group

#: Where the choice is remembered, so it holds as the steward moves between pages.
STATE_KEY = "view_mode"


class ViewMode(StrEnum):
    SUMMARY = "Summary"
    FULL = "Full"


#: Summary is the default: the dashboard is read by more people than it is worked in,
#: and anyone who needs the tables switches once and is remembered.
DEFAULT = ViewMode.SUMMARY


def options() -> tuple[str, ...]:
    """The switch's options, in order."""
    return tuple(mode.value for mode in ViewMode)


def chosen(remembered: str | None) -> ViewMode:
    """The mode to draw. An unset or unrecognised value falls back to the default."""
    if remembered is None:
        return DEFAULT
    try:
        return ViewMode(remembered)
    except ValueError:
        return DEFAULT


def shows_table(mode: ViewMode) -> bool:
    """Whether the page draws its table. The one thing the switch decides."""
    return mode is ViewMode.FULL


#: The sections Summary leaves out: the fault and quality checks, which are read by the
#: people who work in them. Coverage stays — both its monitors are informational, and its
#: pages are maps and headline figures rather than a queue of things to fix.
TECHNICAL_GROUPS = frozenset({Group.AVAILABILITY, Group.CONTENT, Group.QUALITY})


def shows_group(group: Group, mode: ViewMode) -> bool:
    """Whether a sidebar section is built at all.

    Summary leaves the technical sections out, so a reader is not offered pages they have
    no use for. Nothing else is hidden, and Full restores every one of them.
    """
    return mode is ViewMode.FULL or group not in TECHNICAL_GROUPS
