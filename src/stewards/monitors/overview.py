"""Overview tiles and sidebar labels, derived from the registry plus the daily series.

A tile's state is `monitors.health` run over the monitor's own trend, not a hand-set count
threshold — see that module for the arithmetic. This one only decides which series the
verdict is taken from, and how it reads on a card.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from stewards.api.models import MonitorCount, Summary, TrendPoint
from stewards.monitors.gauge import assess_benchmark, gauge_caption
from stewards.monitors.health import Health, HealthState, Movement, assess_monitor
from stewards.monitors.registry import MONITOR_REGISTRY, Group, Monitor, Severity
from stewards.monitors.thresholds import Tone
from stewards.monitors.tile_viz import Gauge
from stewards.monitors.transforms import EMPTY

#: Trend series by monitor id, as the overview loads them. A monitor missing from the
#: mapping is judged on the sparkline `/summary` carries instead.
Trends = Mapping[str, Sequence[TrendPoint]]


@dataclass(frozen=True, slots=True)
class Fact:
    """One supporting figure on a card. `tone=None` leaves it in body ink."""

    label: str
    value: str
    tone: Tone | None = None


@dataclass(frozen=True, slots=True)
class TileCard:
    """A card supplied by the monitor itself, for a figure `/summary` cannot express.

    A quality snapshot has no single open count and no daily series, so neither the count
    nor the trend arithmetic has anything to say about it. Such a monitor hands its card
    over ready-made — including the verdict, already a `Health`, so the chip, the tone and
    the sidebar pill are still produced by exactly the code every other monitor uses. See
    `tile_viz.Facts` and `monitors.quality.tile_card`.
    """

    value: str
    unit: str
    health: Health
    facts: tuple[Fact, ...] = ()
    note: str = ""

    #: What the sidebar pill counts, where the monitor has a figure worth a pill at all.
    badge: int | None = None


#: Ready-made cards by monitor id, as the overview loads them.
Cards = Mapping[str, TileCard]

NOT_REPORTED = "count not reported in this snapshot"

#: Points below which a card says nothing about its trend, as with the tile sparkline.
MIN_TREND_POINTS = 2

#: What an informational monitor's tile says instead of "Warning": it has something open,
#: but the monitor is context rather than a fault to chase.
INFO_LABEL = "Info"


def format_count(count: int | None) -> str:
    """A count for display. None is a figure the API did not report, never a zero."""
    return EMPTY if count is None else f"{count:,}"


def series_from_trend(
    points: Sequence[TrendPoint],
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """The open series and the past-threshold series, oldest first."""
    ordered = sorted(points, key=lambda point: point.date)
    return (
        tuple(float(point.open_count) for point in ordered),
        tuple(float(point.past_threshold_count) for point in ordered),
    )


def series_from_counts(
    counts: MonitorCount,
) -> tuple[tuple[float | None, ...], tuple[float | None, ...]]:
    """The same two series taken from `/summary` alone, for a monitor with no trend endpoint.

    The sparkline is history and `count` is the authoritative figure for this snapshot, so
    the count is appended only when the sparkline does not already end on it. The
    past-threshold figure arrives as a single number, which carries a level but no movement —
    exactly what `assess_monitor` treats as "not falling".
    """
    history = tuple(counts.sparkline)
    latest = None if counts.count is None else float(counts.count)
    values = history if history and history[-1] == latest else (*history, latest)
    past = () if counts.past_threshold_count is None else (float(counts.past_threshold_count),)
    return values, past


def monitor_health(
    monitor: Monitor, counts: MonitorCount, trend: Sequence[TrendPoint] = ()
) -> Health:
    """A monitor's state, judged on its trend series where the deployment serves one.

    A null count is decisive whatever the history says: the snapshot did not report this
    monitor's figure, and an unknown figure is not an all-clear.
    """
    if counts.count is None:
        return Health(HealthState.UNKNOWN, Movement.UNKNOWN, NOT_REPORTED)
    if isinstance(monitor.viz, Gauge):
        # A monitor with no series has no trend to judge, so its declared benchmark decides
        # the state. One reference for both the chip and the meter, by construction.
        return assess_benchmark(counts.count, monitor.viz)
    values, past = series_from_trend(trend) if trend else series_from_counts(counts)
    return assess_monitor(values, past, monitor.health)


def counts_for(summary: Summary, monitor: Monitor) -> MonitorCount:
    """The summary's figures for a monitor, or zeros for one the API does not report yet."""
    return summary.count_for(monitor.id) or MonitorCount(
        monitor_id=monitor.id, count=0, past_threshold_count=0
    )


def tile_state(monitor: Monitor, health: Health) -> Tone:
    """The health tone, except that an informational monitor never colours amber.

    Its incidents are context rather than a queue to work through, so it stays grey until
    the arithmetic actually calls it critical.
    """
    if health.state is HealthState.WARNING and monitor.severity is Severity.INFORMATIONAL:
        return Tone.GREY
    return health.tone


def tile_label(monitor: Monitor, health: Health) -> str:
    if health.state is HealthState.WARNING and monitor.severity is Severity.INFORMATIONAL:
        return INFO_LABEL
    return health.label


def tile_note(monitor: Monitor, count: int | None, past_threshold_count: int | None) -> str:
    if count is None:
        return NOT_REPORTED
    if count <= 0:
        return "no open incidents in this snapshot"
    if isinstance(monitor.viz, Gauge):
        # The contact threshold counts days, which this monitor's incidents do not have.
        return gauge_caption(count, monitor.viz)
    if past_threshold_count is None:
        return f"{monitor.threshold_days}-day threshold count not reported"
    if past_threshold_count > 0:
        return f"{past_threshold_count} past the {monitor.threshold_days}-day threshold"
    return f"none past the {monitor.threshold_days}-day threshold yet"


#: A true minus sign (U+2212), not a hyphen: it aligns with the digits at this size.
MINUS = "\u2212"


def format_delta(change: int | None) -> str | None:
    """Signed change against the previous snapshot, or None when unknown.

    Zero is rendered explicitly: "no change" is information, whereas a missing field is not.
    """
    if change is None:
        return None
    if change == 0:
        return "0"
    return f"+{change:,}" if change > 0 else f"{MINUS}{abs(change):,}"


#: Above this a count is abbreviated: the sidebar pill has room for a figure, not a total.
BADGE_COMPACT_FROM = 10_000


def format_badge(count: int) -> str:
    """A count for the sidebar pill. Abbreviated at scale, exact below it."""
    if count < BADGE_COMPACT_FROM:
        return str(count)
    if count < 1_000_000:
        return f"{count // 1_000}k"
    return f"{count / 1_000_000:.1f}M"


@dataclass(frozen=True, slots=True)
class NavBadge:
    """The count pill beside a sidebar item."""

    text: str
    tone: Tone


def nav_badges(
    summary: Summary, trends: Trends | None = None, cards: Cards | None = None
) -> dict[str, NavBadge]:
    """Badge per sidebar item, keyed by monitor id.

    A monitor with nothing open gets no badge, so the sidebar shows only what needs
    attention. Tone comes from the same assessment as the tile, over the same series, so the
    sidebar and the overview never disagree — including for a monitor that supplies its own
    card, which supplies the verdict with it.
    """
    badges: dict[str, NavBadge] = {}
    for monitor in MONITOR_REGISTRY:
        card = (cards or {}).get(monitor.id)
        if card is not None:
            if card.badge:
                badges[monitor.id] = NavBadge(
                    format_badge(card.badge), tile_state(monitor, card.health)
                )
            continue
        counts = summary.count_for(monitor.id)
        if counts is None or counts.count is None or counts.count <= 0:
            continue
        health = monitor_health(monitor, counts, (trends or {}).get(monitor.id, ()))
        badges[monitor.id] = NavBadge(format_badge(counts.count), tile_state(monitor, health))
    return badges


@dataclass(frozen=True, slots=True)
class Tile:
    monitor: Monitor
    count: int | None
    past_threshold_count: int | None
    health: Health
    state: Tone
    state_label: str
    note: str
    sparkline: tuple[float, ...]

    #: Set where the monitor supplied its own card. Its figures then stand in for the count
    #: and the chart, which `/summary` reports nothing for.
    card: TileCard | None = None

    @property
    def value(self) -> str:
        return self.card.value if self.card is not None else format_count(self.count)

    @property
    def unit(self) -> str:
        return self.card.unit if self.card is not None else self.monitor.unit

    @property
    def facts(self) -> tuple[Fact, ...]:
        """The figures under the headline, for a card that summarises rather than counts."""
        return self.card.facts if self.card is not None else ()

    @property
    def trend_note(self) -> str:
        """The card's trend line: which way the series is moving, and how fast.

        Empty for a monitor with no history at all — a single point says nothing the count
        line above it has not already said, and the card is better without the row.
        """
        if self.card is not None:
            return ""
        return self.health.headline if self.health.points >= MIN_TREND_POINTS else ""


def build_tiles(
    summary: Summary, trends: Trends | None = None, cards: Cards | None = None
) -> tuple[Tile, ...]:
    """One tile per registered monitor, in registry order.

    A monitor the API does not yet report is shown at zero rather than hidden, so a registry
    entry landing before its API endpoint is visible instead of silently missing. `trends`
    supplies the daily series the state is judged on; without it each monitor is judged on
    the sparkline in `/summary`. `cards` carries the ready-made card of a monitor whose
    figure `/summary` does not describe at all — see `TileCard`.
    """
    tiles = []
    for monitor in MONITOR_REGISTRY:
        card = (cards or {}).get(monitor.id)
        if card is not None:
            tiles.append(
                Tile(
                    monitor=monitor,
                    count=None,
                    past_threshold_count=None,
                    health=card.health,
                    state=tile_state(monitor, card.health),
                    state_label=tile_label(monitor, card.health),
                    note=card.note,
                    sparkline=(),
                    card=card,
                )
            )
            continue
        counts = counts_for(summary, monitor)
        health = monitor_health(monitor, counts, (trends or {}).get(monitor.id, ()))
        # Nulls are dropped rather than drawn as zeros, as on an incident's row sparkline.
        sparkline = tuple(p for p in counts.sparkline if p is not None)
        tiles.append(
            Tile(
                monitor=monitor,
                count=counts.count,
                past_threshold_count=counts.past_threshold_count,
                health=health,
                state=tile_state(monitor, health),
                state_label=tile_label(monitor, health),
                note=tile_note(monitor, counts.count, counts.past_threshold_count),
                sparkline=sparkline,
            )
        )
    return tuple(tiles)


def sidebar_counts(summary: Summary) -> dict[str, int]:
    """Monitor id -> open incident count, for the navigation labels.

    A monitor whose count the API did not report is left out: there is no number to show.
    """
    return {m.monitor_id: m.count for m in summary.monitors if m.count is not None}


def group_tiles(tiles: Sequence[Tile]) -> tuple[tuple[Group, tuple[Tile, ...]], ...]:
    """Tiles under the question their monitor answers, in registry order.

    The same four questions the sidebar uses, so someone who learns the front page already
    knows where to look for a check. A question no monitor answers is left out rather than
    drawn with nothing under it.
    """
    grouped: dict[Group, list[Tile]] = {}
    for tile in tiles:
        grouped.setdefault(tile.monitor.group, []).append(tile)
    return tuple((group, tuple(items)) for group, items in grouped.items())
