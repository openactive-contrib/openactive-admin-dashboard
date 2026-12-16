"""A sidebar section as one page: which checks it holds, which one opens, and the counts
that ride on its switch."""

from __future__ import annotations

import pytest

from stewards.monitors import sections
from stewards.monitors.overview import NavBadge
from stewards.monitors.registry import Group
from stewards.monitors.thresholds import Tone

AVAILABILITY_CHECKS = ("dataset_stall", "single_feed_stall", "feed_ingestion_error")


def test_a_section_holds_its_checks_in_registry_order() -> None:
    assert [m.id for m in sections.checks(Group.AVAILABILITY)] == list(AVAILABILITY_CHECKS)
    assert [m.id for m in sections.checks(Group.QUALITY)] == [
        "feed_quality",
        "schema_compliance",
    ]


@pytest.mark.parametrize("group", list(Group))
def test_every_section_with_checks_opens_on_one(group: Group) -> None:
    """Group.OVERVIEW holds no checks; every other section must open on something."""
    held = sections.checks(group)
    if not held:
        assert group is Group.OVERVIEW
        return
    assert sections.opening_choice(group, None, None) is held[0]


def test_a_link_names_the_check_to_open() -> None:
    chosen = sections.opening_choice(Group.AVAILABILITY, "feed_ingestion_error", None)
    assert chosen.id == "feed_ingestion_error"


def test_the_last_check_looked_at_wins_when_no_link_names_one() -> None:
    chosen = sections.opening_choice(Group.AVAILABILITY, None, "single_feed_stall")
    assert chosen.id == "single_feed_stall"


def test_a_link_beats_what_the_session_remembers() -> None:
    chosen = sections.opening_choice(
        Group.AVAILABILITY, "feed_ingestion_error", "single_feed_stall"
    )
    assert chosen.id == "feed_ingestion_error"


@pytest.mark.parametrize("stale", ["feed_quality", "no_such_check", ""])
def test_a_check_from_another_section_is_ignored(stale: str) -> None:
    """A stale link should open the section, not raise."""
    assert sections.opening_choice(Group.AVAILABILITY, stale, None).id == "dataset_stall"
    assert sections.opening_choice(Group.AVAILABILITY, None, stale).id == "dataset_stall"


def test_the_switch_carries_a_count_only_where_there_is_one() -> None:
    options = sections.options(
        Group.AVAILABILITY, {"single_feed_stall": NavBadge("23", Tone.RED)}
    )
    labels = {option.monitor.id: option.label for option in options}
    assert labels["single_feed_stall"] == "Single-feed stalls (23)"
    assert labels["dataset_stall"] == "Dataset-wide stalls"
    tones = {option.monitor.id: option.tone for option in options}
    assert tones["single_feed_stall"] is Tone.RED
    assert tones["dataset_stall"] is None


def test_no_counts_at_all_still_gives_a_choice_per_check() -> None:
    options = sections.options(Group.AVAILABILITY, {})
    assert [option.label for option in options] == [
        "Dataset-wide stalls",
        "Single-feed stalls",
        "Feed ingestion errors",
    ]
    assert all(option.tone is None for option in options)


def test_each_section_remembers_its_own_choice() -> None:
    keys = {sections.state_key(group) for group in Group}
    assert len(keys) == len(list(Group))


def test_the_dot_takes_the_worst_state_among_a_sections_checks() -> None:
    """One red check lights the whole section red, whatever else is in it."""
    tone = sections.attention(
        Group.AVAILABILITY,
        {
            "single_feed_stall": NavBadge("23", Tone.AMBER),
            "feed_ingestion_error": NavBadge("9", Tone.RED),
        },
    )
    assert tone is Tone.RED


def test_amber_on_its_own_stays_amber() -> None:
    tone = sections.attention(
        Group.AVAILABILITY, {"single_feed_stall": NavBadge("3", Tone.AMBER)}
    )
    assert tone is Tone.AMBER


def test_a_section_with_nothing_open_has_no_dot() -> None:
    assert sections.attention(Group.AVAILABILITY, {}) is None


def test_a_count_from_another_section_does_not_light_this_one() -> None:
    """Counts are keyed by check id across the whole fleet, so the section must filter."""
    badges = {"feed_quality": NavBadge("4", Tone.RED)}
    assert sections.attention(Group.AVAILABILITY, badges) is None
    assert sections.attention(Group.QUALITY, badges) is Tone.RED


def test_green_and_grey_are_not_calls_for_attention() -> None:
    """Green is open items with a healthy trend; grey is a figure the batch never sent."""
    assert (
        sections.attention(Group.AVAILABILITY, {"dataset_stall": NavBadge("2", Tone.GREEN)})
        is None
    )
    assert (
        sections.attention(Group.AVAILABILITY, {"dataset_stall": NavBadge("—", Tone.GREY)})
        is None
    )


def test_a_section_with_no_checks_has_no_dot() -> None:
    """Group.OVERVIEW holds no checks, so `attention` must not reach for a first one."""
    assert sections.attention(Group.OVERVIEW, {}) is None
