from __future__ import annotations

import pytest

from stewards.monitors.view_mode import DEFAULT, ViewMode, chosen, options, shows_table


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
