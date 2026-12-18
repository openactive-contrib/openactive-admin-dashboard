from __future__ import annotations

import pytest

from stewards.monitors.registry import Group
from stewards.monitors.view_mode import (
    DEFAULT,
    TECHNICAL_GROUPS,
    ViewMode,
    chosen,
    options,
    shows_group,
    shows_table,
)


def test_both_modes_are_offered_in_order() -> None:
    assert options() == ("Summary", "Full")


def test_a_remembered_choice_is_honoured() -> None:
    assert chosen("Summary") is ViewMode.SUMMARY
    assert chosen("Full") is ViewMode.FULL


@pytest.mark.parametrize("remembered", [None, "", "Detailed", "summary"])
def test_anything_else_falls_back_to_the_default(remembered: str | None) -> None:
    """Including a stale value from an older build, so a rename can never wedge a page."""
    assert chosen(remembered) is DEFAULT


def test_only_full_draws_the_table() -> None:
    assert shows_table(ViewMode.FULL)
    assert not shows_table(ViewMode.SUMMARY)


def test_the_default_is_the_simpler_view() -> None:
    assert DEFAULT is ViewMode.SUMMARY


# --- which sections each mode builds ------------------------------------------------------


@pytest.mark.parametrize("group", sorted(TECHNICAL_GROUPS, key=str))
def test_summary_leaves_the_technical_sections_out(group: Group) -> None:
    assert not shows_group(group, ViewMode.SUMMARY)
    assert shows_group(group, ViewMode.FULL)


def test_coverage_is_in_both_modes() -> None:
    """Both its monitors are informational: reach measured, not faults to work through."""
    assert shows_group(Group.COVERAGE, ViewMode.SUMMARY)
    assert shows_group(Group.COVERAGE, ViewMode.FULL)


def test_full_hides_nothing() -> None:
    assert all(shows_group(group, ViewMode.FULL) for group in Group)


def test_the_three_fault_sections_are_the_technical_ones() -> None:
    """Named here so a new section is a deliberate choice rather than a silent omission."""
    assert {Group.AVAILABILITY, Group.CONTENT, Group.QUALITY} == TECHNICAL_GROUPS
