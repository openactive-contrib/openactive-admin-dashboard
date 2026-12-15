"""The 20 dashboard-sourced measures of the KPI framework, as data. No I/O.

One entry per measure, fixing which stored fields it reads and how they combine, so the
report and the KPI page cannot work a measure out two different ways. The definitions
follow `docs/metric-definitions.md` in the monitor API repository.

Every entry reads fields the monthly capture stores (see `metrics.measurements`), never
an endpoint. A measure the dashboard cannot produce yet is still listed, with the reason,
so the report covers the whole framework rather than quietly leaving it out.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from stewards.metrics import measurements as m
from stewards.monitors.schema_compliance import KEY_FIELDS


class Kind(StrEnum):
    KPI = "kpi"
    CRITICAL = "critical"


class Unit(StrEnum):
    COUNT = "count"
    PERCENT = "percent"
    DAYS = "days"


class Status(StrEnum):
    TRACKED = "tracked"
    NEEDS_LIST = "needs a list"
    NEEDS_API = "needs API work"
    BLOCKED = "blocked"


class Combine(StrEnum):
    """How a measure's fields become one figure."""

    VALUE = "value"  # one field, as stored
    SUM = "sum"  # every field added up
    MEAN = "mean"  # the plain mean of the fields
    RATIO = "ratio"  # the first field over the second, as a percentage


@dataclass(frozen=True, slots=True)
class Source:
    """One stored field: the `source` and `field` of a row in the snapshot store."""

    source: str
    field: str


@dataclass(frozen=True, slots=True)
class Measure:
    ref: str
    name: str
    kind: Kind
    unit: Unit
    status: Status
    fields: tuple[Source, ...] = ()
    combine: Combine = Combine.VALUE
    target: float | None = None
    higher_is_better: bool = True
    baseline: str = ""
    note: str = ""

    @property
    def tracked(self) -> bool:
        return self.status is Status.TRACKED


def _not_tracked(ref: str, name: str, kind: Kind, status: Status, note: str) -> Measure:
    return Measure(ref, name, kind, Unit.COUNT, status, note=note)


MEASURES: tuple[Measure, ...] = (
    # --- KPIs ------------------------------------------------------------------------------
    Measure(
        "KPI1",
        "Future opportunities",
        Kind.KPI,
        Unit.COUNT,
        Status.TRACKED,
        (Source(m.FEED_QUALITY, "total_future_opportunity_items"),),
        baseline="6,926,511",
        # The KPI page shows the public dashboard's narrower count beside this one:
        # see `monitors.kpis.COMPARISONS`. That figure is context, not a measure.
        note="Future items across assessed feeds, every bookable time slot included.",
    ),
    _not_tracked(
        "KPI2",
        "Organisations published",
        Kind.KPI,
        Status.BLOCKED,
        "No organisation feeds exist yet.",
    ),
    _not_tracked(
        "KPI3", "Trails published", Kind.KPI, Status.BLOCKED, "No routes feeds exist yet."
    ),
    Measure(
        "KPI4",
        "Key fields filled in",
        Kind.KPI,
        Unit.PERCENT,
        Status.TRACKED,
        tuple(Source(m.FEED_QUALITY, f"completeness_{f}_weighted") for f in KEY_FIELDS),
        Combine.MEAN,
        target=90.0,
        baseline="73% (to restate as 46.6%)",
        note=(
            "An average across the nine key fields, with busier feeds counting for more. "
            "The Feed data quality page measures the same thing but counts every feed "
            "once, so the two figures differ."
        ),
    ),
    _not_tracked(
        "KPI5",
        "Completeness of organisation feeds",
        Kind.KPI,
        Status.BLOCKED,
        "No organisation feeds exist yet.",
    ),
    Measure(
        "KPI6",
        "Required fields filled in",
        Kind.KPI,
        Unit.PERCENT,
        Status.TRACKED,
        (Source(m.DATA_QUALITY, "required_properties_completeness"),),
        target=95.0,
        baseline="89%",
        note=(
            "How completely feeds fill in the fields the standard requires, with busier "
            "feeds counting for more. Required fields only. KPI4 covers the recommended "
            "ones."
        ),
    ),
    Measure(
        "KPI7",
        "Activity list adherence",
        Kind.KPI,
        Unit.PERCENT,
        Status.TRACKED,
        (Source(m.ACTIVITY_COVERAGE, "labelled_percentage"),),
        target=100.0,
        baseline="77%",
        note="Share of future activity opportunities carrying an activity label.",
    ),
    _not_tracked(
        "KPI11",
        "Opportunities healthcare will signpost to",
        Kind.KPI,
        Status.BLOCKED,
        "No agreed list of the fields healthcare needs.",
    ),
    # --- critical measures -----------------------------------------------------------------
    Measure(
        "CM1",
        "Dataset addition requests",
        Kind.CRITICAL,
        Unit.COUNT,
        Status.TRACKED,
        (Source(m.GITHUB, "requests_last_six_months"),),
        note="Catalogue requests opened in the six months to the end of the month.",
    ),
    Measure(
        "CM2",
        "Time to merge a dataset request",
        Kind.CRITICAL,
        Unit.DAYS,
        Status.TRACKED,
        (Source(m.GITHUB, "merge_days_last_six_months"),),
        higher_is_better=False,
        note=(
            "Mean days from opened to merged, over requests merged in the last six "
            "months. Measured from opened: the API records no approval time."
        ),
    ),
    _not_tracked(
        "CM3",
        "Opportunities in priority activities",
        Kind.CRITICAL,
        Status.NEEDS_LIST,
        "Waiting on the priority activity list.",
    ),
    _not_tracked(
        "CM4",
        "Opportunities in Sport England priority places",
        Kind.CRITICAL,
        Status.NEEDS_LIST,
        "Waiting on the priority places, as ONS district codes.",
    ),
    Measure(
        "CM5",
        "Opportunities with accessibility information",
        Kind.CRITICAL,
        Unit.PERCENT,
        Status.TRACKED,
        (Source(m.FEED_QUALITY, "completeness_accessibility_support_weighted"),),
        note=(
            "How many future opportunities fill in the accessibility support field, with "
            "busier feeds counting for more. Just that one field, not accessibility "
            "information anywhere else in the feed."
        ),
    ),
    Measure(
        "CM6",
        "Data feeds",
        Kind.CRITICAL,
        Unit.COUNT,
        Status.TRACKED,
        (Source(m.SUMMARY, "feeds"),),
        baseline="446",
        note="Feeds crawled.",
    ),
    Measure(
        "CM7",
        "Data publishers",
        Kind.CRITICAL,
        Unit.COUNT,
        Status.TRACKED,
        (Source(m.SUMMARY, "publishers_monitored"),),
        baseline="172",
    ),
    Measure(
        "CM8",
        "Activities from the standard list",
        Kind.CRITICAL,
        Unit.COUNT,
        Status.TRACKED,
        (Source(m.ACTIVITY_COVERAGE, "activities_offered"),),
        baseline="277",
        note="Concepts on offer, out of the 768 in the activity list.",
    ),
    Measure(
        "CM9",
        "Facilities",
        Kind.CRITICAL,
        Unit.COUNT,
        Status.TRACKED,
        (Source(m.ANALYTICS_SUMMARY, "number_of_facilities"),),
        baseline="7,670",
        note="From the public analytics surface, which updates less often.",
    ),
    Measure(
        "CM13",
        "Critical errors past threshold",
        Kind.CRITICAL,
        Unit.COUNT,
        Status.TRACKED,
        tuple(Source(m.SUMMARY, f"past_threshold_{mid}") for mid in m.CRITICAL_ERROR_MONITORS),
        Combine.SUM,
        higher_is_better=False,
        baseline="22 (to restate)",
        note="Incidents past threshold across the three named monitors.",
    ),
    _not_tracked(
        "CM16",
        "Opportunities with healthcare information",
        Kind.CRITICAL,
        Status.BLOCKED,
        "No agreed list of the fields healthcare needs.",
    ),
    _not_tracked(
        "CM19",
        "Automated validation pipeline",
        Kind.CRITICAL,
        Status.BLOCKED,
        "A process audit, not a figure the API can produce.",
    ),
)

_BY_REF = {measure.ref: measure for measure in MEASURES}


def get_measure(ref: str) -> Measure:
    try:
        return _BY_REF[ref]
    except KeyError as exc:
        raise KeyError(f"unknown measure {ref!r}") from exc


def of_kind(kind: Kind) -> tuple[Measure, ...]:
    return tuple(measure for measure in MEASURES if measure.kind is kind)
