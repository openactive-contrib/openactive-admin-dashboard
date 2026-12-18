"""Overview tiles and sidebar labels."""

from __future__ import annotations

from datetime import date

import pytest

from stewards.api.models import MonitorCount, Summary, SummaryResponse, TrendPoint
from stewards.monitors.health import Direction, HealthPolicy, HealthState
from stewards.monitors.overview import (
    MINUS,
    Fact,
    NavBadge,
    TileCard,
    build_tiles,
    format_badge,
    format_count,
    format_delta,
    group_tiles,
    monitor_health,
    nav_badges,
    series_from_counts,
    series_from_trend,
    sidebar_counts,
    tile_label,
    tile_note,
    tile_state,
)
from stewards.monitors.registry import MONITOR_REGISTRY, Group, Severity, get_monitor
from stewards.monitors.thresholds import Tone
from stewards.monitors.tile_viz import Gauge, Sparkline


def counts(
    count: int | None,
    past: int | None = 0,
    sparkline: tuple[float | None, ...] = (),
    monitor_id: str = "single_feed_stall",
) -> MonitorCount:
    return MonitorCount(
        monitor_id=monitor_id, count=count, past_threshold_count=past, sparkline=sparkline
    )


def trend(
    open_counts: tuple[int, ...], past_counts: tuple[int, ...] = ()
) -> tuple[TrendPoint, ...]:
    """A daily series ending on 2026-08-21, the snapshot the fixtures describe."""
    past_counts = past_counts or (0,) * len(open_counts)
    start = date(2026, 8, 21).toordinal() - len(open_counts) + 1
    days = zip(open_counts, past_counts, strict=True)
    return tuple(
        TrendPoint(
            date=date.fromordinal(start + index),
            open_count=open_count,
            past_threshold_count=past_count,
        )
        for index, (open_count, past_count) in enumerate(days)
    )


@pytest.mark.parametrize(
    ("count", "past", "sparkline", "expected"),
    [
        (0, 0, (), Tone.GREEN),
        (1, 0, (1, 1, 1, 1, 1, 1, 1), Tone.AMBER),
        (1, 1, (1, 1, 1, 1, 1, 1, 1), Tone.RED),
        (23, 7, (12, 14, 15, 18, 20, 22, 23), Tone.RED),
        (23, 0, (23, 23, 23, 23, 23, 23, 23), Tone.AMBER),
        (-1, 0, (), Tone.GREEN),
        # A count the API did not report is not an all-clear, and an unknown past-threshold
        # figure does not turn a non-zero count red on its own.
        (None, None, (), Tone.GREY),
        (None, 4, (), Tone.GREY),
        (5, None, (5, 5, 5, 5, 5, 5, 5), Tone.AMBER),
        (0, None, (), Tone.GREEN),
    ],
)
def test_tile_state(
    count: int | None, past: int | None, sparkline: tuple[float, ...], expected: Tone
) -> None:
    monitor = get_monitor("single_feed_stall")
    health = monitor_health(monitor, counts(count, past, sparkline))
    assert tile_state(monitor, health) is expected


def test_a_rising_monitor_is_critical_before_anything_passes_the_threshold() -> None:
    """The whole point of judging on the series: deterioration shows before the backlog."""
    monitor = get_monitor("single_feed_stall")
    health = monitor_health(monitor, counts(19, 0), trend((10, 11, 12, 13, 14, 15, 17, 19)))
    assert health.state is HealthState.CRITICAL
    assert tile_state(monitor, health) is Tone.RED


def test_the_trend_series_is_preferred_over_the_summary_sparkline() -> None:
    """The sparkline is a week; the trend endpoint is the whole window the API keeps."""
    monitor = get_monitor("single_feed_stall")
    flat_week = (9, 9, 9, 9, 9, 9, 9)
    health = monitor_health(monitor, counts(9, 0, flat_week), trend((2, 3, 4, 5, 6, 7, 8, 9)))
    assert health.points == 8
    assert health.state is HealthState.CRITICAL


def test_a_series_the_api_orders_backwards_still_reads_left_to_right() -> None:
    points = tuple(reversed(trend((2, 3, 4, 5, 6, 7, 8, 9), (0, 0, 0, 0, 1, 1, 2, 3))))
    assert series_from_trend(points) == (
        (2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0),
        (0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 2.0, 3.0),
    )


def test_series_from_trend_of_no_points_is_empty() -> None:
    assert series_from_trend(()) == ((), ())


def test_the_count_is_appended_to_the_sparkline_only_when_it_is_newer() -> None:
    """The live API ends the sparkline on the count; a deployment need not."""
    assert series_from_counts(counts(23, 7, (20, 22, 23)))[0] == (20.0, 22.0, 23.0)
    assert series_from_counts(counts(23, 7, (20, 21, 22)))[0] == (20.0, 21.0, 22.0, 23.0)
    assert series_from_counts(counts(23, 7))[0] == (23.0,)


def test_series_from_counts_carries_the_threshold_figure_as_a_single_point() -> None:
    assert series_from_counts(counts(23, 7))[1] == (7.0,)
    assert series_from_counts(counts(23, None))[1] == ()


def informational_monitor() -> object:
    monitor = get_monitor("single_feed_stall")
    return type(monitor)(
        id="drift",
        name="Data schema drift",
        group=monitor.group,
        severity=Severity.INFORMATIONAL,
        blurb=monitor.blurb,
        unit="feeds drifted",
        columns=monitor.columns,
    )


def test_informational_monitor_stays_grey_until_past_threshold() -> None:
    monitor = informational_monitor()
    steady = monitor_health(monitor, counts(4, 0, (4, 4, 4, 4, 4, 4, 4)))
    backlog = monitor_health(monitor, counts(4, 1, (4, 4, 4, 4, 4, 4, 4)))
    assert tile_state(monitor, steady) is Tone.GREY
    assert tile_label(monitor, steady) == "Info"
    assert tile_state(monitor, backlog) is Tone.RED
    assert tile_label(monitor, backlog) == "Critical"


def test_a_monitor_declares_which_way_is_bad() -> None:
    """A volume monitor is judged on the same arithmetic, read the other way up."""
    monitor = get_monitor("single_feed_stall")
    volume = type(monitor)(
        id="opportunity_volume",
        name="Opportunity volume",
        group=monitor.group,
        severity=Severity.HIGH,
        blurb=monitor.blurb,
        unit="opportunities",
        columns=monitor.columns,
        health=HealthPolicy(
            direction=Direction.DOWN_IS_BAD, clear_level=None, secondary_escalates=False
        ),
    )
    falling = trend(tuple(round(400_000 * 0.95**i) for i in range(30)))
    assert monitor_health(volume, counts(280_000, 0), falling).state is HealthState.CRITICAL
    assert tile_state(volume, monitor_health(volume, counts(280_000, 0), falling)) is Tone.RED


@pytest.mark.parametrize(
    ("count", "past", "fragment"),
    [
        (0, 0, "no open incidents"),
        (23, 7, "7 past the 7-day threshold"),
        (5, 0, "none past the 7-day threshold yet"),
        (None, None, "count not reported"),
        (5, None, "7-day threshold count not reported"),
    ],
)
def test_tile_note(count: int | None, past: int | None, fragment: str) -> None:
    assert fragment in tile_note(get_monitor("feed_ingestion_error"), count, past)


def test_nav_badges_carry_the_count_and_the_tile_tone(summary: SummaryResponse) -> None:
    badges = nav_badges(summary.data)
    assert badges["single_feed_stall"] == NavBadge("23", Tone.RED)
    assert badges["feed_ingestion_error"] == NavBadge("9", Tone.RED)
    assert "contact_queue" not in badges


def test_a_monitor_with_nothing_open_gets_no_badge() -> None:
    summary = Summary(
        publishers_monitored=170,
        monitors=(
            MonitorCount(monitor_id="single_feed_stall", count=0),
            MonitorCount(monitor_id="feed_ingestion_error", count=4, past_threshold_count=0),
        ),
    )
    badges = nav_badges(summary)
    assert "single_feed_stall" not in badges
    assert badges["feed_ingestion_error"] == NavBadge("4", Tone.AMBER)


def test_an_all_clear_snapshot_has_no_badges_at_all(payload) -> None:
    summary = SummaryResponse.model_validate(payload("summary_zero")).data
    assert nav_badges(summary) == {}


def test_a_count_the_api_did_not_report_gets_no_badge() -> None:
    """A null count carries no number, so there is nothing to put in the pill."""
    summary = Summary(
        publishers_monitored=170,
        past_threshold=None,
        monitors=(MonitorCount(monitor_id="single_feed_stall", count=None),),
    )
    assert nav_badges(summary) == {}


def test_a_monitor_the_api_does_not_report_gets_no_badge() -> None:
    assert nav_badges(Summary(publishers_monitored=170)) == {}


def test_badge_tone_agrees_with_the_tile_tone(summary: SummaryResponse) -> None:
    """The sidebar and the overview must never disagree about a monitor's state."""
    badges = nav_badges(summary.data)
    for tile in build_tiles(summary.data):
        if tile.count is not None and tile.count > 0:
            assert badges[tile.monitor.id].tone is tile.state


def test_tiles_cover_the_whole_registry_in_order(summary: SummaryResponse) -> None:
    tiles = build_tiles(summary.data)
    assert [t.monitor.id for t in tiles] == [m.id for m in MONITOR_REGISTRY]


def test_a_tile_with_no_history_says_nothing_about_a_trend(summary: SummaryResponse) -> None:
    """One point is not a trend, and the count line above already says what there is."""
    tiles = {t.monitor.id: t for t in build_tiles(Summary(publishers_monitored=170))}
    assert tiles["single_feed_stall"].trend_note == ""
    stalls = next(t for t in build_tiles(summary.data) if t.monitor.id == "single_feed_stall")
    assert "across 7 snapshots" in stalls.trend_note


def test_tile_values_come_from_the_summary(summary: SummaryResponse) -> None:
    stalls = next(t for t in build_tiles(summary.data) if t.monitor.id == "single_feed_stall")
    assert stalls.count == 23
    assert stalls.past_threshold_count == 7
    assert stalls.value == "23"
    assert stalls.state is Tone.RED
    assert stalls.state_label == "Critical"
    assert stalls.sparkline == (12, 14, 15, 18, 20, 22, 23)


def test_a_monitor_the_api_does_not_report_is_shown_at_zero() -> None:
    summary = Summary(
        publishers_monitored=170,
        monitors=(MonitorCount(monitor_id="single_feed_stall", count=3),),
    )
    tiles = {t.monitor.id: t for t in build_tiles(summary)}
    assert tiles["feed_ingestion_error"].count == 0
    assert tiles["feed_ingestion_error"].state is Tone.GREEN
    assert tiles["feed_ingestion_error"].sparkline == ()


def test_a_null_count_reads_as_unknown_rather_than_zero() -> None:
    """The live admin API sends null for a figure it has not computed for this snapshot."""
    summary = Summary(
        monitors=(
            MonitorCount(monitor_id="single_feed_stall", count=None, sparkline=(1, None, 3)),
        ),
    )
    tile = next(t for t in build_tiles(summary) if t.monitor.id == "single_feed_stall")
    assert tile.count is None
    assert tile.value == "—"
    assert tile.state is Tone.GREY
    assert "not reported" in tile.note
    # Nulls are dropped from the line, not drawn as zeros.
    assert tile.sparkline == (1, 3)


def test_an_all_clear_snapshot_reads_green(payload) -> None:
    summary = SummaryResponse.model_validate(payload("summary_zero")).data
    assert all(t.state is Tone.GREEN for t in build_tiles(summary))
    assert all("no open incidents" in t.note for t in build_tiles(summary))


def test_sidebar_counts_maps_every_reported_monitor(summary: SummaryResponse) -> None:
    assert sidebar_counts(summary.data) == {
        "dataset_stall": 4,
        "single_feed_stall": 23,
        "feed_ingestion_error": 9,
        "dataset_orphaned_children": 590056,
        "dataset_future_decline": 9,
    }


def test_sidebar_counts_skips_a_monitor_whose_count_is_null() -> None:
    summary = Summary(
        monitors=(
            MonitorCount(monitor_id="single_feed_stall", count=None),
            MonitorCount(monitor_id="feed_ingestion_error", count=9),
        )
    )
    assert sidebar_counts(summary) == {"feed_ingestion_error": 9}


def test_sidebar_counts_of_an_empty_summary_is_empty() -> None:
    assert sidebar_counts(Summary()) == {}


# --- deltas -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (None, None),  # the API has not sent it: render nothing, never a made-up zero
        (0, "0"),
        (3, "+3"),
        (-2, f"{MINUS}2"),
        (1500, "+1,500"),
        (-1500, f"{MINUS}1,500"),
        (1, "+1"),
        (-1, f"{MINUS}1"),
    ],
)
def test_format_delta(change: int | None, expected: str | None) -> None:
    assert format_delta(change) == expected


def test_a_negative_delta_uses_a_true_minus_not_a_hyphen() -> None:
    rendered = format_delta(-4)
    assert rendered is not None
    assert "-" not in rendered
    assert rendered.startswith(MINUS)


def test_deltas_default_to_absent_on_the_contract() -> None:
    summary = Summary()
    assert summary.publishers_with_issues_delta is None
    assert summary.open_incidents_delta is None
    assert summary.past_threshold_delta is None


def test_the_sample_summary_supplies_deltas(summary: SummaryResponse) -> None:
    assert format_delta(summary.data.publishers_with_issues_delta) == "+3"
    assert format_delta(summary.data.open_incidents_delta) == "+5"
    assert format_delta(summary.data.past_threshold_delta) == "+2"


# --- counts the API does not report -------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (None, "—"),  # not reported: never rendered as a zero
        (0, "0"),
        (7, "7"),
        (1500, "1,500"),
    ],
)
def test_format_count(count: int | None, expected: str) -> None:
    assert format_count(count) == expected


def test_counts_default_to_absent_on_the_contract() -> None:
    """An absent count means the same as a null one: unknown, not zero."""
    summary = Summary()
    assert summary.publishers_monitored is None
    assert summary.open_incidents is None
    assert summary.past_threshold is None
    assert summary.feeds is None
    assert summary.datasets is None


def test_the_live_admin_summary_parses_with_its_nulls(payload) -> None:
    summary = SummaryResponse.model_validate(payload("admin_summary_partial")).data
    assert summary.open_incidents is None
    assert format_count(summary.open_incidents) == "—"
    assert format_count(summary.publishers_monitored) == "179"
    assert format_delta(summary.open_incidents_delta) is None
    assert format_delta(summary.past_threshold_delta) == "+2"


# --- a monitor judged on a benchmark rather than on a series -------------------------------

ORPHANS = get_monitor("dataset_orphaned_children")
BENCHMARK = 785_000


def test_a_gauge_monitor_is_judged_on_its_benchmark_not_on_its_sparkline() -> None:
    """It has no sparkline to be judged on: the batch sends an empty one."""
    assert isinstance(ORPHANS.viz, Gauge)
    health = monitor_health(ORPHANS, counts(BENCHMARK, monitor_id=ORPHANS.id))
    assert health.state is HealthState.WARNING
    assert "benchmark" in health.reason


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, HealthState.HEALTHY),
        (700_000, HealthState.HEALTHY),
        (784_293, HealthState.WARNING),
        (2_000_000, HealthState.CRITICAL),
    ],
)
def test_the_gauge_bands_decide_the_card_state(count: int, expected: HealthState) -> None:
    health = monitor_health(ORPHANS, counts(count, monitor_id=ORPHANS.id))
    assert health.state is expected


def test_a_gauge_monitor_ignores_a_trend_the_deployment_later_starts_serving() -> None:
    """Deliberate: the benchmark is the one reference, so the chip and the meter agree.

    Switching the entry back to `Sparkline` is what returns it to trend-based judgement,
    and that is asserted below so the two paths cannot silently converge.
    """
    rising = trend((1, 2, 3, 4, 5, 6, 7))
    with_trend = monitor_health(ORPHANS, counts(700_000, monitor_id=ORPHANS.id), rising)
    without = monitor_health(ORPHANS, counts(700_000, monitor_id=ORPHANS.id))
    assert with_trend == without
    assert with_trend.state is HealthState.HEALTHY


def test_a_sparkline_monitor_is_still_judged_on_its_series() -> None:
    stalls = get_monitor("single_feed_stall")
    assert isinstance(stalls.viz, Sparkline)
    rising = trend((5, 8, 12, 18, 26, 38, 55))
    assert monitor_health(stalls, counts(55), rising).state is HealthState.CRITICAL


def test_a_null_count_is_unknown_even_for_a_gauge_monitor() -> None:
    """An unreported figure is decisive whatever reference the monitor uses."""
    health = monitor_health(ORPHANS, counts(None, monitor_id=ORPHANS.id))
    assert health.state is HealthState.UNKNOWN


def test_a_gauge_tile_says_where_it_stands_instead_of_naming_a_day_threshold() -> None:
    """The contact threshold counts days, which this monitor's incidents do not have."""
    note = tile_note(ORPHANS, 784_293, 0)
    assert "785,000 benchmark" in note
    assert "7-day" not in note
    assert "threshold" not in note


def test_a_gauge_tile_still_reports_an_empty_snapshot_as_all_clear() -> None:
    assert tile_note(ORPHANS, 0, 0) == "no open incidents in this snapshot"


def test_a_gauge_tile_carries_no_trend_line_it_cannot_support(summary) -> None:
    tile = next(t for t in build_tiles(summary.data) if t.monitor.id == ORPHANS.id)
    assert tile.sparkline == ()
    assert tile.trend_note == ""
    assert "benchmark" in tile.note


# --- the sidebar pill ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, "0"),
        (1, "1"),
        (29, "29"),
        (9_999, "9999"),
        (10_000, "10k"),
        (784_293, "784k"),
        (999_999, "999k"),
        (1_000_000, "1.0M"),
        (1_640_000, "1.6M"),
    ],
)
def test_format_badge_abbreviates_a_large_count(count: int, expected: str) -> None:
    """A six-figure count has to stay a pill; the exact figure is on the card."""
    assert format_badge(count) == expected


def test_the_sidebar_pill_for_a_six_figure_monitor_is_abbreviated(summary) -> None:
    badges = nav_badges(summary.data)
    assert badges[ORPHANS.id].text == "590k"
    # The two smaller monitors are unaffected: below the cutoff, the figure is exact.
    assert badges["single_feed_stall"].text == "23"
    assert badges["feed_ingestion_error"].text == "9"


def test_the_sidebar_pill_takes_its_tone_from_the_same_verdict_as_the_card(summary) -> None:
    badges = nav_badges(summary.data)
    tiles = {tile.monitor.id: tile for tile in build_tiles(summary.data)}
    for monitor_id, badge in badges.items():
        if monitor_id in tiles:
            assert badge.tone is tiles[monitor_id].state


# --- a monitor that supplies its own card -------------------------------------------------
#
# A quality snapshot has no open count and no daily series, so neither the count path nor the
# trend arithmetic has anything to say about it. Such a monitor hands the card over ready
# made; these assert that the rest of the overview then leaves it alone.

QUALITY_ID = "feed_quality"


def quality_card(state: HealthState = HealthState.HEALTHY, badge: int | None = 4) -> TileCard:
    from stewards.monitors.health import Health, Movement

    return TileCard(
        value="73.4",
        unit="average quality score",
        health=Health(state, Movement.UNKNOWN, "73.4 average score"),
        facts=(Fact("Errors", "4", Tone.RED), Fact("Feeds OK", "300", Tone.GREEN)),
        note="258 of 460 feeds scored in this snapshot",
        badge=badge,
    )


def tile_for(tiles: tuple, monitor_id: str):
    return next(tile for tile in tiles if tile.monitor.id == monitor_id)


def test_a_supplied_card_decides_the_tile_rather_than_the_summary_counts(
    summary: SummaryResponse,
) -> None:
    tiles = build_tiles(summary.data, {}, {QUALITY_ID: quality_card()})
    tile = tile_for(tiles, QUALITY_ID)
    assert tile.value == "73.4"
    assert tile.unit == "average quality score"
    assert tile.state is Tone.GREEN
    assert tile.note == "258 of 460 feeds scored in this snapshot"
    assert [fact.label for fact in tile.facts] == ["Errors", "Feeds OK"]


def test_a_supplied_card_claims_no_trend_and_draws_no_sparkline(
    summary: SummaryResponse,
) -> None:
    """One snapshot says nothing about movement, so the card states none."""
    tile = tile_for(build_tiles(summary.data, {}, {QUALITY_ID: quality_card()}), QUALITY_ID)
    assert tile.trend_note == ""
    assert tile.sparkline == ()
    assert tile.count is None


def test_a_monitor_with_no_supplied_card_is_unaffected(summary: SummaryResponse) -> None:
    with_card = build_tiles(summary.data, {}, {QUALITY_ID: quality_card()})
    without = build_tiles(summary.data, {})
    for monitor_id in ("single_feed_stall", "feed_ingestion_error"):
        assert tile_for(with_card, monitor_id).value == tile_for(without, monitor_id).value


def test_a_registered_monitor_whose_card_did_not_load_still_gets_a_tile(
    summary: SummaryResponse,
) -> None:
    """The quality endpoint 404ing costs that card its figures, never the overview."""
    tile = tile_for(build_tiles(summary.data, {}, {}), QUALITY_ID)
    assert tile.facts == ()
    assert tile.value == "0"


def test_a_supplied_card_badges_the_sidebar_with_its_own_tone(
    summary: SummaryResponse,
) -> None:
    badges = nav_badges(summary.data, {}, {QUALITY_ID: quality_card()})
    assert badges[QUALITY_ID] == NavBadge("4", Tone.GREEN)


def test_a_card_with_nothing_to_report_gets_no_pill(summary: SummaryResponse) -> None:
    assert QUALITY_ID not in nav_badges(summary.data, {}, {QUALITY_ID: quality_card(badge=0)})
    assert QUALITY_ID not in nav_badges(
        summary.data, {}, {QUALITY_ID: quality_card(badge=None)}
    )


# --- the front page's grouping -------------------------------------------------------------


def test_every_tile_lands_under_the_question_its_monitor_answers(
    summary: SummaryResponse,
) -> None:
    grouped = group_tiles(build_tiles(summary.data))
    for group, tiles in grouped:
        assert tiles
        assert all(tile.monitor.group is group for tile in tiles)


def test_the_groups_come_in_registry_order(summary: SummaryResponse) -> None:
    """The sidebar's order, so the two read as one map rather than two."""
    grouped = group_tiles(build_tiles(summary.data))
    seen = [group for group, _ in grouped]
    expected = list(dict.fromkeys(monitor.group for monitor in MONITOR_REGISTRY))
    assert seen == expected


def test_no_tile_is_lost_or_repeated(summary: SummaryResponse) -> None:
    tiles = build_tiles(summary.data)
    flattened = [tile for _, group in group_tiles(tiles) for tile in group]
    assert flattened == list(tiles)


def test_a_question_nothing_answers_is_left_out(summary: SummaryResponse) -> None:
    """Group.OVERVIEW holds no monitors, so it must not appear as an empty heading."""
    assert Group.OVERVIEW not in [group for group, _ in group_tiles(build_tiles(summary.data))]


def test_no_tiles_at_all_gives_no_groups() -> None:
    assert group_tiles([]) == ()
