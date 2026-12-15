"""The KPI page's figures and downloads. No I/O and no Streamlit.

Every figure comes from the register and `metrics.evaluate`, and every export from
`metrics.report`, so the page, the downloads and the Slack message cannot disagree.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

import pandas as pd

from stewards.api.models import MetricSnapshotRow
from stewards.metrics import measurements as m
from stewards.metrics import report
from stewards.metrics.evaluate import Result, evaluate, previous_period
from stewards.metrics.register import MEASURES, Kind, Measure, Source, Status, Unit, get_measure

BadgeColour = Literal["green", "orange", "gray"]

BLURB = (
    "How the OpenActive ecosystem is doing against its KPIs and critical measures, "
    "month by month. The figures are recorded at the start of each month and don't "
    "change afterwards, so you can compare months fairly. "
    "**—** means we couldn't get a figure for that month. It doesn't mean zero."
)
NO_FIGURE = "—"
NO_DATA = "No month has been captured yet. Figures appear after the monthly capture runs."
NO_HISTORY = "No captured month has a figure for this measure yet."

TABS: tuple[tuple[Kind, str], ...] = ((Kind.KPI, "KPIs"), (Kind.CRITICAL, "Critical measures"))


#: Every stored field a tracked measure reads. Months holding none of these (the
#: crawl-only months the backfill recovered) have nothing to show on this page.
TRACKED_FIELDS = frozenset((s.source, s.field) for m in MEASURES if m.tracked for s in m.fields)


def periods(rows: Iterable[MetricSnapshotRow]) -> tuple[date, ...]:
    """Every month with at least one tracked figure, newest first."""
    found = {r.period for r in rows if (r.source, r.field) in TRACKED_FIELDS}
    return tuple(sorted(found, reverse=True))


def month_label(period: date) -> str:
    return f"{period:%B %Y}"


def tracked_of(results: Sequence[Result], kind: Kind) -> tuple[Result, ...]:
    return tuple(r for r in results if r.measure.tracked and r.measure.kind is kind)


def columns_for(count: int) -> int:
    """Four in a row when that fits them all, otherwise three."""
    return 4 if count <= 4 else 3


def tile_value(result: Result) -> str:
    if result.value is None:
        return NO_FIGURE
    return report.fmt_value(result.value, result.measure.unit)


#: What the control on a card with a comparison offers. Short, because it sits in a
#: card about a quarter of the window wide.
OWN_VIEW = "All items"
OTHER_VIEW = "Public dashboard"


@dataclass(frozen=True, slots=True)
class Comparison:
    """The other way of counting a measure's figure.

    `other` is a stand-in measure that is deliberately not in the register: it has no
    target and no baseline, and exists so the card can draw the second figure with the
    same functions it draws the first one with.
    """

    own_scope: str
    other: Measure
    other_scope: str
    explain: str


#: KPI1 counts every future item in every feed, so a facility's bookable time slots
#: count one each. The public dashboard's "Opportunities" counts one per session,
#: class, event or facility use instead, which is why it is about a tenth of ours.
#: Both are right, so the card lets the steward pick which one it shows.
COMPARISONS: dict[str, Comparison] = {
    "KPI1": Comparison(
        own_scope="Every bookable time slot",
        other=Measure(
            "Public",
            "Opportunities",
            Kind.KPI,
            Unit.COUNT,
            Status.TRACKED,
            (Source(m.ANALYTICS_SUMMARY, "number_of_opportunities"),),
            note="The public dashboard's Opportunities figure.",
        ),
        other_scope="One per session or facility use",
        explain=(
            "Our figure counts every future item in every feed, so a facility's "
            "bookable time slots count one each. The public dashboard counts one per "
            "session, class, event or facility use instead — not the spots or time "
            "slots available — which is why it is about a tenth of ours. Neither is "
            "wrong; they answer different questions."
        ),
    ),
}


def view_options(result: Result) -> tuple[str, ...]:
    """The two choices on a card that can be counted another way; none on any other."""
    return (OWN_VIEW, OTHER_VIEW) if result.measure.ref in COMPARISONS else ()


def viewed(rows: Sequence[MetricSnapshotRow], result: Result, choice: str | None) -> Result:
    """The result the card should draw: its own figure, or the other way of counting it.

    Anything but the second choice gives the measure back untouched, so a card with no
    comparison and a control nobody has touched both come out right.
    """
    spec = COMPARISONS.get(result.measure.ref)
    if spec is None or choice != OTHER_VIEW:
        return result
    return evaluate(rows, result.period, [spec.other])[0]


def scope_note(result: Result, choice: str | None) -> str | None:
    """The line naming the other way of counting, while that is the one on show.

    None on a measure's own figure: the card's own title already names that one, and a
    line there would make the card taller than its neighbours for nothing.
    """
    spec = COMPARISONS.get(result.measure.ref)
    if spec is None or choice != OTHER_VIEW:
        return None
    return spec.other_scope


def view_captions(result: Result) -> tuple[str, ...]:
    """A line under each choice in the control, in the same order as `view_options`."""
    spec = COMPARISONS.get(result.measure.ref)
    return () if spec is None else (spec.own_scope, spec.other_scope)


def figure_help(result: Result) -> str | None:
    """The tooltip on the card's figure: what this number counts.

    A measure that can be counted another way explains the pair instead, the same on both
    views. Every other card shows its own definition, so each figure explains itself
    rather than leaving its name to do the work.
    """
    spec = COMPARISONS.get(result.measure.ref)
    return spec.explain if spec is not None else result.measure.note


def measure_for(ref: str) -> Measure:
    """The register's measure, or the stand-in a comparison draws instead."""
    for spec in COMPARISONS.values():
        if spec.other.ref == ref:
            return spec.other
    return get_measure(ref)


def status_badge(result: Result) -> tuple[str, BadgeColour] | None:
    """The pill in the card's corner. None for a count with no target: nothing to judge."""
    if not result.available:
        return "No data yet", "gray"
    match result.on_target:
        case True:
            return "On target", "green"
        case False:
            return "Below target", "orange"
        case None:
            return None


def _amount(value: float, unit: Unit) -> str:
    if unit is Unit.PERCENT:
        return f"{abs(value):.1f} points"
    if unit is Unit.DAYS:
        return f"{abs(value):.1f} days"
    return f"{abs(value):,.0f}"


def change_line(result: Result) -> str:
    """The change in words, coloured by whether it is good news. Always one line."""
    if not result.available:
        return "Not recorded this month"
    if result.change is None:
        return "First month recorded"
    before = f"{previous_period(result.period):%B}"
    if result.change == 0:
        return f"No change since {before}"
    good = (result.change > 0) == result.measure.higher_is_better
    colour = "green" if good else "red"
    arrow = "▲" if result.change > 0 else "▼"
    sign = "+" if result.change > 0 else "-"
    amount = _amount(result.change, result.measure.unit)
    return f":{colour}[{arrow} {sign}{amount} since {before}]"


def bar_fill(result: Result) -> float:
    """How far to the target, 0 to 1. Empty (0) when there is no target or no figure,
    so every card still draws the bar and the rows line up."""
    target = result.measure.target
    if result.value is None or not target or not result.measure.higher_is_better:
        return 0.0
    return max(0.0, min(1.0, result.value / target))


def target_text(result: Result) -> str:
    target = result.measure.target
    if target is None:
        return "No target set"
    label = f"Target {report.fmt_value(target, result.measure.unit)}"
    if result.value is None:
        return label
    if result.on_target:
        return f"{label} · met"
    return f"{label} · {_amount(target - result.value, result.measure.unit)} to go"


def footer_text(result: Result) -> str:
    snap = result.snapshot_date
    if snap is None:
        return "Not recorded yet"
    return f"Recorded {snap.day} {snap:%b %Y} · does not change"


def not_tracked_frame(results: Sequence[Result]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Ref": r.measure.ref,
                "Measure": r.measure.name,
                "Status": str(r.measure.status),
                "Why": r.measure.note,
            }
            for r in results
            if not r.measure.tracked
        ],
        columns=["Ref", "Measure", "Status", "Why"],
    )


def history(rows: Sequence[MetricSnapshotRow], measure: Measure) -> pd.DataFrame:
    """One row per captured month, oldest first. A month without the figure keeps a gap."""
    records = []
    for period in sorted(periods(rows)):
        value = evaluate(rows, period, [measure])[0].value
        records.append(
            {
                "Month": pd.Timestamp(period),
                "Value": value,
                "Figure": report.fmt_value(value, measure.unit),
            }
        )
    return pd.DataFrame(records, columns=["Month", "Value", "Figure"])


def history_table(frame: pd.DataFrame) -> pd.DataFrame:
    """The history as the pop-up lists it: newest first, months as words."""
    table = frame.iloc[::-1][["Month", "Figure"]].copy()
    table["Month"] = [month_label(m.date()) for m in table["Month"]]
    return table.reset_index(drop=True)


def csv_header() -> list[str]:
    return ["period", *(m.ref for m in MEASURES if m.tracked)]


def history_csv(rows: Sequence[MetricSnapshotRow]) -> str:
    """Every captured month, oldest first, one column per tracked measure."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(csv_header())
    for period in sorted(periods(rows)):
        writer.writerow(report.csv_row(period, evaluate(rows, period)))
    return buffer.getvalue()


def markdown(rows: Sequence[MetricSnapshotRow], period: date) -> str:
    return report.build_markdown(period, evaluate(rows, period))
