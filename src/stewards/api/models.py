"""Pydantic models mirroring the stewards API contract.

Nothing past `client.py` sees a raw dict. `Incident.detail` is the one exception: it is
monitor-specific, so it stays untyped here and is validated against the detail model each
monitor declares in the registry (see `monitors.registry.Monitor.detail_model`).
"""

from __future__ import annotations

import json
from collections.abc import Container
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ApiModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class Meta(ApiModel):
    snapshot_date: date
    generated_at: datetime
    total: int = 0
    page: int = 1
    page_size: int = 0


class NullTolerantModel(ApiModel):
    """An API model where an explicit null falls back to the field's own default.

    The batch sends null for a figure it did not compute, and these models declare a
    collection as an empty tuple rather than as optional. Without this, one null list
    raises where an absent key would simply have defaulted — and the whole point is that a
    field the API has not started sending yet renders as em dash instead of taking the page
    down.
    """

    @model_validator(mode="before")
    @classmethod
    def _drop_nulls(cls, payload: Any) -> Any:
        if not isinstance(payload, dict):
            return payload
        return {k: v for k, v in payload.items() if v is not None}


class DetailModel(NullTolerantModel):
    """Base for monitor-specific `detail` payloads."""


class StallDetail(DetailModel):
    last_modified: date | None = None

    #: The dataset the feed belongs to, so a feed incident lines up with the dataset-level
    #: ones. Sent beside the shared fields and folded in here; absent from an older API.
    dataset_url: str | None = None
    dataset_name: str | None = None


class FeedIngestionErrorDetail(DetailModel):
    error_code: str | None = None
    error_message: str | None = None
    last_completed: date | None = None

    #: As on `StallDetail`.
    dataset_url: str | None = None
    dataset_name: str | None = None


class DatasetStallFeed(DetailModel):
    """One feed inside a stalled dataset, and when it last published."""

    feed_id: str | None = None
    feed_name: str | None = None
    feed_type: str | None = None
    #: The feed's endpoint; absent from an older API, and from problems stored before it.
    feed_url: str | None = None
    last_published: date | None = None
    consecutive_days: int | None = None


class DatasetStallDetail(DetailModel):
    last_modified: date | None = None
    dataset_name: str | None = None
    dataset_url: str | None = None
    feed_count: int | None = None
    feeds: tuple[DatasetStallFeed, ...] = ()


class OrphanKind(DetailModel):
    """One `by_kind` breakdown row: the orphans of a single child type in one dataset."""

    kind: str | None = None
    child_count: int | None = None
    checked_count: int | None = None
    orphan_count: int | None = None
    missing_parent_count: int | None = None

    @property
    def orphan_percent(self) -> float | None:
        """Orphans as a percentage of the children of this kind, for the table's bar.

        None rather than zero when the dataset holds none: a kind the crawl did not reach
        has no share to report, and a zero would read as "none orphaned".
        """
        if not self.child_count or self.orphan_count is None:
            return None
        return 100.0 * self.orphan_count / self.child_count


class MissingParent(DetailModel):
    """A parent id children point at that is absent from the parent feed."""

    missing_id: str | None = None
    child_count: int | None = None


class OrphanedChildrenDetail(DetailModel):
    dataset_name: str | None = None
    dataset_url: str | None = None
    child_count: int | None = None
    checked_count: int | None = None
    orphan_count: int | None = None

    #: The API reports the share as a fraction; `orphan_percent` below is the 0-100 figure
    #: the table's bar column wants, named to match `OrphanKind` so a dataset with no
    #: breakdown falls back onto the same column.
    orphan_share: float | None = None

    missing_parent_count: int | None = None
    by_kind: tuple[OrphanKind, ...] = ()
    missing_parents: tuple[MissingParent, ...] = ()

    @property
    def orphan_percent(self) -> float | None:
        return None if self.orphan_share is None else 100.0 * self.orphan_share


#: How the batch describes why a dataset or feed was flagged, in the copy the table shows.
FUTURE_DECLINE_REASONS = {
    "monotonic_decline": "Monotonic decline",
    "sharp_drop": "Sharp drop",
    "both": "Both",
}


class FutureDeclineWindow(DetailModel):
    """What a declining dataset and one of its feeds both report for the window.

    The two levels name their figures alike so a dataset the batch reported without a feed
    breakdown still fills the same columns from its own totals.
    """

    reason: str | None = None
    drop: int | None = None
    drop_percent: float | None = None

    #: Item counts the crawl saw in the window. The batch reports these per feed; a
    #: dataset-level row has none, and the delta below is then absent rather than zero.
    updated_in_window: int | None = None
    deletes_in_window: int | None = None

    @property
    def reason_label(self) -> str | None:
        """The reason token as prose. An unrecognised token still reads, de-slugged."""
        if not self.reason:
            return None
        deslugged = self.reason.replace("_", " ").capitalize()
        return FUTURE_DECLINE_REASONS.get(self.reason, deslugged)

    @property
    def delta_in_window(self) -> int | None:
        """Items updated minus items deleted over the window.

        Negative is the finding: the feed removed more than it refreshed, which is what
        pulls a dataset's future count down. None rather than zero where either figure is
        missing, because an unreported count is not a balanced one.
        """
        if self.updated_in_window is None or self.deletes_in_window is None:
            return None
        return self.updated_in_window - self.deletes_in_window

    @property
    def deficit_in_window(self) -> int | None:
        """`delta_in_window` the other way up, so descending order is worst first.

        The table sorts on this rather than on the delta itself: the row a steward wants at
        the top is the one deleting hardest, which is the *most negative* delta.
        """
        delta = self.delta_in_window
        return None if delta is None else -delta


class FutureDeclineFeed(FutureDeclineWindow):
    """One feed inside a declining dataset, and what the window did to it."""

    feed_id: str | None = None
    feed_name: str | None = None

    #: Never `Slot`: the batch leaves Slot feeds out of this monitor.
    feed_type: str | None = None
    start_future: int | None = None
    current_future: int | None = None
    consecutive_declining_days: int | None = None
    largest_daily_drop_percent: float | None = None


class FutureDeclineDetail(FutureDeclineWindow):
    dataset_name: str | None = None
    dataset_url: str | None = None
    feed_count: int | None = None
    window_days: int | None = None
    start_total: int | None = None
    current_total: int | None = None
    feeds: tuple[FutureDeclineFeed, ...] = ()

    #: The dataset's own totals under the names its feeds use, so a dataset reported
    #: without a breakdown fills the same two columns instead of leaving them blank.
    @property
    def start_future(self) -> int | None:
        return self.start_total

    @property
    def current_future(self) -> int | None:
        return self.current_total


def fold_extras_into_detail(payload: Any, declared: Container[str]) -> Any:
    """Move top-level keys a model does not declare into its `detail` dict.

    A monitor's own measurements arrive beside the shared incident fields rather than
    nested, and `extra="ignore"` would drop them silently. Folding them in means a
    registry entry reaches them through the ordinary `detail.<name>` column path,
    validated by the monitor's own detail model, so no shared code learns their names.
    Keys already present in `detail` win: the nested value is the explicit one.
    """
    if not isinstance(payload, dict):
        return payload
    detail = payload.get("detail")
    if detail is not None and not isinstance(detail, dict):
        # Malformed rather than absent. Replacing it here would turn a broken payload
        # into a plausible one; the field rejects it and the page says the shape is off.
        return payload
    extras = {k: v for k, v in payload.items() if k not in declared}
    if not extras and detail is not None:
        return payload
    return {**payload, "detail": {**extras, **(detail or {})}}


class Incident(ApiModel):
    monitor_id: str
    publisher_id: str
    publisher_name: str

    #: A monitor that measures a snapshot rather than an ageing fault reports no age, so
    #: both are optional. Everything that displays them renders em dash instead, and
    #: nothing recomputes `past_threshold` from them — the API owns that.
    first_detected: date | None = None
    days_open: int | None = None

    past_threshold: bool
    status: str
    feed_id: str | None = None
    feed_name: str | None = None
    feed_type: str | None = None
    feed_url: str | None = None
    consecutive_days: int | None = None
    last_contacted: date | None = None

    #: Percentage-style figures arrive fractional (`72.1`), so this is a float, not an int.
    quality_score: float | None = None

    #: The row sparkline. A snapshot the batch has no figure for arrives as null, so the
    #: series is optional per point: dropping the gaps would silently reshape the line.
    trend: tuple[float | None, ...] = ()

    detail: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _fold_extras_into_detail(cls, payload: Any) -> Any:
        return fold_extras_into_detail(payload, cls.model_fields)


class IncidentPage(ApiModel):
    data: tuple[Incident, ...]
    meta: Meta


class MonitorCount(ApiModel):
    monitor_id: str

    #: Counts a deployment does not compute for this snapshot arrive as null, so the tile
    #: reads "not reported" rather than the zero that means "all clear".
    count: int | None = None
    past_threshold_count: int | None = None

    #: A snapshot the batch has no figure for arrives as null, as on `Incident.trend`.
    sparkline: tuple[float | None, ...] = ()


class Summary(ApiModel):
    #: Every fleet count is optional for the same reason as the deltas below: a figure the
    #: batch has not computed yet arrives as null, and the KPI says so instead of showing a
    #: zero that would read as "nothing is wrong".
    publishers_monitored: int | None = None
    publishers_with_issues: int | None = None
    open_incidents: int | None = None
    past_threshold: int | None = None
    feeds: int | None = None
    datasets: int | None = None
    monitors: tuple[MonitorCount, ...] = ()

    #: Change against the previous snapshot. Optional: the KPI renders without a delta
    #: until the API supplies these, rather than showing a made-up zero.
    publishers_with_issues_delta: int | None = None
    open_incidents_delta: int | None = None
    past_threshold_delta: int | None = None

    def count_for(self, monitor_id: str) -> MonitorCount | None:
        return next((m for m in self.monitors if m.monitor_id == monitor_id), None)


class SummaryResponse(ApiModel):
    data: Summary
    meta: Meta


class TrendPoint(ApiModel):
    date: date
    open_count: int
    past_threshold_count: int


class TrendResponse(ApiModel):
    data: tuple[TrendPoint, ...]
    meta: Meta


# --- feed quality -------------------------------------------------------------------------
#
# The quality endpoint is not an incident feed: it reports one row per feed with this
# snapshot's measurements, plus a fleet-wide `summary` block beside them, and it has no
# history at all. It therefore gets its own response models rather than being folded into
# `Incident`, which would mean inventing a `first_detected` and a `past_threshold` the batch
# never reported.


class CompletenessStat(NullTolerantModel):
    """Fleet-wide average for one recommended field, and how many feeds reported it."""

    average: float | None = None
    feeds_reporting: int | None = None


#: A true en dash, for the score band labels. Written as an escape so the source stays
#: unambiguously ASCII, as `monitors.overview.MINUS` does for its sign.
EN_DASH = "\u2013"


class ScoreBucket(NullTolerantModel):
    """One column of the score histogram: the band `[lower, upper)` and the feeds in it."""

    lower: float = 0.0
    upper: float = 0.0
    feed_count: int = 0

    @property
    def label(self) -> str:
        return f"{self.lower:.0f}{EN_DASH}{self.upper:.0f}"


class QualityBreakdown(NullTolerantModel):
    """How many feeds and datasets carry one value of a categorical field."""

    value: str = ""
    feed_count: int = 0
    dataset_count: int = 0
    share: float | None = None


class FeedQualitySummary(NullTolerantModel):
    """The fleet-wide block the quality endpoint sends beside its rows.

    Every figure is optional for the same reason as `/summary`: a batch that does not
    compute one sends null, and null is not zero.
    """

    total_feeds: int | None = None
    total_datasets: int | None = None
    total_publishers: int | None = None
    regular_feeds: int | None = None
    irregular_feeds: int | None = None
    regularity_unknown: int | None = None
    feeds_ok: int | None = None
    feeds_with_warnings: int | None = None
    feeds_with_errors: int | None = None
    feeds_status_unknown: int | None = None
    datasets_with_errors: int | None = None
    feeds_with_future_data: int | None = None
    datasets_with_future_data: int | None = None
    total_future_opportunity_items: int | None = None
    feeds_scored: int | None = None
    average_score: float | None = None
    median_score: float | None = None
    min_score: float | None = None
    max_score: float | None = None
    score_buckets: tuple[ScoreBucket, ...] = ()

    #: Recommended field -> its fleet-wide average. The set of fields is the batch's to
    #: decide, so it stays a mapping rather than becoming nine declared attributes.
    completeness: dict[str, CompletenessStat] = Field(default_factory=dict)

    status_breakdown: tuple[QualityBreakdown, ...] = ()
    grade_breakdown: tuple[QualityBreakdown, ...] = ()
    feed_type_breakdown: tuple[QualityBreakdown, ...] = ()
    feed_version_breakdown: tuple[QualityBreakdown, ...] = ()
    oldest_assessment: datetime | None = None
    newest_assessment: datetime | None = None


class VocabularyAdherence(NullTolerantModel):
    """How far one feed's activities or facilities use a controlled vocabulary.

    Sparse by design, and that is the point: the nightly job assesses a rolling five-day
    window, so a feed it did not reach carries no figure at all rather than a zero. Every
    count is optional for the same reason the `/summary` counts are — a batch that does not
    compute one sends null, and null is not zero.

    `top_unmatched` names up to ten of the terms that did not match. It is the only field
    here that says what to fix rather than how badly the feed did, and the counts beside it
    are what tell the three cases apart: a term matched by label alone is the right activity
    in the wrong encoding, while an unrecognised one is a name the vocabulary has never
    heard of. A vocabulary short of 100% sometimes names nothing at all, so an empty list is
    not the same as nothing to fix.
    """

    #: Share of the feed's sampled items whose terms matched the vocabulary, 0-100.
    adherence_pct: float | None = None

    items: int | None = None

    #: Matched by identifier — the standard's own way of referring to a term.
    valid_id: int | None = None

    #: An identifier was given but is not in the vocabulary.
    invalid_id: int | None = None

    #: Matched on label alone, so the term is right but the reference is not.
    label_match_only: int | None = None

    #: Referred to a vocabulary other than the expected one.
    other_scheme: int | None = None

    #: No match of any kind. These are the items a search will not surface.
    unrecognised: int | None = None

    #: Up to ten of the terms that did not match, as the feed published them. Empty when the
    #: assessment named none, which a shortfall does not rule out.
    top_unmatched: tuple[str, ...] = ()


class FeedQualityFeed(NullTolerantModel):
    """One feed's quality assessment in this snapshot."""

    feed_id: str = ""
    feed_url: str = ""
    feed_type: str = ""
    feed_version: str = ""
    is_regular: bool | None = None
    dataset_url: str = ""
    dataset_name: str = ""
    publisher_id: str = ""
    publisher_name: str = ""

    #: `OK`, `WARNING` or `ERROR` from this API; `monitors.thresholds` tones it.
    status: str = ""

    grade: str | None = None

    #: The 0-100 quality score, absent for a feed the batch could not score.
    score: float | None = None

    num_future_opportunity_items: int | None = None

    #: Recommended field -> the share of this feed's items carrying it, 0-100. A field the
    #: assessment did not reach is null, which is not the same as zero coverage.
    completeness: dict[str, float | None] = Field(default_factory=dict)

    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    #: Opportunity type -> the required fields missing from it.
    missing_required_fields: dict[str, tuple[str, ...]] = Field(default_factory=dict)

    last_assessed: datetime | None = None

    #: Vocabulary adherence for the feed's activities and facilities. None for a feed the
    #: five-day assessment window did not reach, which is not zero adherence.
    activity_vocabulary_adherence: VocabularyAdherence | None = None
    facility_vocabulary_adherence: VocabularyAdherence | None = None


class FeedQualityResponse(ApiModel):
    data: tuple[FeedQualityFeed, ...] = ()
    summary: FeedQualitySummary = Field(default_factory=FeedQualitySummary)
    meta: Meta


# --- active places coverage ---------------------------------------------------------------
#
# The third backing read. Like the quality snapshot it reports this run's measurements with
# no history, so it is not an incident feed; unlike the quality snapshot its figures and its
# rows are two endpoints, and the rows are paginated. Only the fields the page renders are
# declared — `extra="ignore"` carries the rest of the payload, and a field earns a line here
# when something draws it.


class CoverageHeadline(NullTolerantModel):
    """The run's top-line figures, both ways round: sites covered, and venues not."""

    coverage_pct: float | None = None
    sites_total: int | None = None
    sites_matched: int | None = None
    sites_missing: int | None = None
    local_authorities: int | None = None
    venues_total: int | None = None
    venues_matched: int | None = None
    venues_unmatched: int | None = None
    venues_unmatched_pct: float | None = None


class CoverageGroup(NullTolerantModel):
    """One row of a coverage breakdown — by region here.

    The same shape backs the ownership, management and facility-type breakdowns, so a second
    chart over any of them needs a field on `CoverageSnapshot` and nothing else.
    """

    region_name: str = ""
    sites_total: int | None = None
    sites_matched: int | None = None
    sites_missing: int | None = None
    coverage_pct: float | None = None


class CoverageLocalAuthority(NullTolerantModel):
    """One local authority district's coverage, keyed by its ONS code (`E07000063`).

    The code, not the name, is what joins a row to its boundary on the map: names are
    respelled between boundary releases, codes are not.
    """

    local_authority_code: str = ""
    local_authority_name: str = ""
    sites_total: int | None = None
    sites_matched: int | None = None
    sites_missing: int | None = None
    coverage_pct: float | None = None
    oa_venues: int | None = None
    oa_venues_unmatched: int | None = None


class CoverageParameters(NullTolerantModel):
    """The thresholds the run was computed at, for the page's own copy."""

    buffer_metres: float | None = None
    postcode_max_metres: float | None = None
    name_max_metres: float | None = None


class CoverageSource(NullTolerantModel):
    active_places_data_version: str = ""
    geography_scope: str = ""
    excluded_kinds: tuple[str, ...] = ()


class CoverageSnapshot(NullTolerantModel):
    run_date: date | None = None
    headline: CoverageHeadline = Field(default_factory=CoverageHeadline)
    parameters: CoverageParameters = Field(default_factory=CoverageParameters)
    source: CoverageSource = Field(default_factory=CoverageSource)
    coverage_by_region: tuple[CoverageGroup, ...] = ()
    coverage_by_local_authority: tuple[CoverageLocalAuthority, ...] = ()


class CoverageResponse(ApiModel):
    data: CoverageSnapshot = Field(default_factory=CoverageSnapshot)
    meta: Meta


class SiteMapping(NullTolerantModel):
    """One site-venue pair: an Active Places site and an OpenActive venue matched to it.

    The coordinates and the raw `oa_location_json` are deliberately not declared: the page's
    map is drawn per local authority from the snapshot's breakdown, not per pair, and the
    distance the batch already computed is the figure a reader of a pair needs.
    """

    site_id: str = ""
    site_name: str = ""
    postcode: str = ""
    local_authority_name: str = ""
    ownership_type_group: str = ""
    ap_facility_count: int | None = None
    oa_location_names: tuple[str, ...] = ()
    oa_dataset_urls: tuple[str, ...] = ()
    oa_publisher_names: tuple[str, ...] = ()
    oa_postal_codes: tuple[str, ...] = ()
    oa_kinds: tuple[str, ...] = ()
    oa_opportunity_count: int | None = None
    distance_metres: float | None = None

    #: `spatial`, `spatial_and_postcode`, `spatial_centroid_only`, `postcode` or `name`.
    match_method: str = ""

    #: 0-1, and only the name channel reports one.
    name_similarity: float | None = None

    is_primary_for_venue: bool = False
    is_mutual_best: bool = False


class SiteMappingPage(ApiModel):
    data: tuple[SiteMapping, ...] = ()
    meta: Meta


# --- activity coverage --------------------------------------------------------------------
#
# The fifth backing read: which activities the fleet's opportunities name, from three
# resources. A summary object of national figures, the nationally ranked activities, and one
# paginated row per local authority district and activity. None has history. A district row's
# `opportunity_count` counts opportunities tagged with that activity there, so an opportunity
# tagged with two activities counts once under each — the rows do not add up to an
# opportunity total, and nothing here pretends they do.


class ActivityCoverageSummary(NullTolerantModel):
    """The national figures.

    `labelled_*` and `linked_*` answer different questions — whether an opportunity carries
    an activity label at all, and whether that label matches the OpenActive activity list —
    and they move independently. The page draws only the labelled share, but both are
    declared because the monthly metric capture records both: which of the two the measure
    means is unsettled, and keeping one would decide it by accident.
    """

    activity_opportunities: int | None = None
    labelled_opportunities: int | None = None
    labelled_percentage: float | None = None
    linked_opportunities: int | None = None
    linked_percentage: float | None = None
    activities_offered: int | None = None
    vocabulary_size: int | None = None


class ActivityCoverageSummaryResponse(ApiModel):
    data: ActivityCoverageSummary = Field(default_factory=ActivityCoverageSummary)
    meta: Meta


class TopActivity(NullTolerantModel):
    """One activity in the national ranking."""

    rank: int | None = None
    activity: str = ""
    activity_id: str = ""
    opportunity_count: int | None = None
    district_count: int | None = None


class TopActivityPage(ApiModel):
    data: tuple[TopActivity, ...] = ()
    meta: Meta


class ActivityDistrict(NullTolerantModel):
    """One activity in one local authority district, keyed by the district's ONS code."""

    district_code: str = ""
    district_name: str = ""
    region_name: str = ""
    country_name: str = ""
    activity: str = ""
    activity_id: str = ""
    opportunity_count: int | None = None


class ActivityDistrictPage(ApiModel):
    data: tuple[ActivityDistrict, ...] = ()
    meta: Meta


# --- feed custom properties (schema drift) ------------------------------------------------
#
# The fourth backing read. Like the quality snapshot it arrives as one envelope with a
# fleet-wide `summary` block beside its rows and no history, but nothing in it is a score:
# each row is a feed and the properties it publishes that the OpenActive vocabulary does not
# define. It is therefore not a quality snapshot with different field names, and gets models
# of its own.


class CustomPropertyUse(NullTolerantModel):
    """One property on one entity type in one feed.

    A property used on two entity types is two of these, which is why a feed's usage count
    can exceed its property count.
    """

    property: str = ""

    #: `beta` for the OpenActive beta namespace, a publisher's own prefix, or null for an
    #: unprefixed property.
    namespace: str | None = None

    entity_type: str = ""

    #: Share of the feed's sampled items carrying the property, 0-100.
    presence_pct: float | None = None


class CustomPropertyFeed(NullTolerantModel):
    """One feed that publishes at least one custom property in this snapshot."""

    feed_id: str = ""
    feed_url: str = ""
    feed_type: str = ""
    is_regular: bool | None = None
    dataset_url: str = ""
    dataset_name: str = ""
    publisher_id: str = ""
    publisher_name: str = ""

    #: How many of the feed's items the analysis read.
    sampled_items: int | None = None

    #: Distinct property names, and property-entity type pairs.
    num_custom_properties: int | None = None
    num_custom_property_usages: int | None = None

    custom_properties: tuple[CustomPropertyUse, ...] = ()


class NamespaceUsage(NullTolerantModel):
    """How many properties one namespace contributes, and how widely they are used."""

    namespace: str | None = None
    property_count: int | None = None
    feed_count: int | None = None
    dataset_count: int | None = None


class EntityTypeUsage(NullTolerantModel):
    """How many custom properties one entity type carries, and how widely."""

    entity_type: str = ""
    property_count: int | None = None
    feed_count: int | None = None
    dataset_count: int | None = None


class PropertyUsage(NullTolerantModel):
    """One custom property across the fleet: where it appears and how widely."""

    property: str = ""
    namespace: str | None = None
    entity_types: tuple[str, ...] = ()
    feed_count: int | None = None
    dataset_count: int | None = None


class CustomPropertySummary(NullTolerantModel):
    """The fleet-wide block the custom-properties endpoint sends beside its rows.

    Every figure is optional for the reason `/summary` gives: a batch that does not compute
    one sends null, and null is not zero.
    """

    feeds_assessed: int | None = None
    datasets_assessed: int | None = None
    feeds_with_custom_properties: int | None = None
    datasets_with_custom_properties: int | None = None
    publishers_with_custom_properties: int | None = None

    #: Feeds with custom properties over feeds assessed, 0-1.
    feed_share: float | None = None

    distinct_custom_properties: int | None = None
    total_custom_property_usages: int | None = None
    namespace_breakdown: tuple[NamespaceUsage, ...] = ()
    entity_type_breakdown: tuple[EntityTypeUsage, ...] = ()
    property_breakdown: tuple[PropertyUsage, ...] = ()


class CustomPropertyResponse(ApiModel):
    data: tuple[CustomPropertyFeed, ...] = ()
    summary: CustomPropertySummary = Field(default_factory=CustomPropertySummary)
    meta: Meta


class SchemaComplianceSnapshot(BaseModel):
    """The two reads the schema compliance page joins, fetched together.

    Not an API response: the page has no endpoint of its own, it combines the quality
    snapshot (version, missing required fields, completeness) with the custom-property
    snapshot (non-standard properties). The quality read is required. The custom-property
    read is `None` when it failed, so the page can still show compliance and say the
    properties are not available, rather than losing the whole view.
    """

    model_config = ConfigDict(frozen=True)

    quality: FeedQualityResponse
    custom_properties: CustomPropertyResponse | None = None


# --- publisher notifications --------------------------------------------------------------
#
# Stored steward work rows, read and written through `/admin/publisher-notifications`. One
# row is one publisher. `problems` is the evidence the email draft is built from: JSON that
# looks like monitor incidents, typed by hand in v1, so it is parsed tolerantly.


class NotificationProblem(ApiModel):
    """One problem on a publisher's row: the incident fields the email needs, plus evidence."""

    monitor_id: str = ""
    feed_id: str | None = None
    feed_name: str | None = None
    feed_type: str | None = None
    feed_url: str | None = None
    first_detected: date | None = None
    days_open: int | None = None

    #: Written by the daily notification job (`stewards.outreach`): which rule raised the
    #: problem, the incident it stands for, and the day it was first recorded. A problem a
    #: steward typed by hand has none of them.
    rule_id: str | None = None
    incident_key: str | None = None
    recorded_on: date | None = None
    #: Also written by the job: the day it first saw the incident closed. See
    #: `stewards.outreach.reconcile` for how long the problem then stays on the row.
    resolved_on: date | None = None

    detail: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _fold_extras_into_detail(cls, payload: Any) -> Any:
        return fold_extras_into_detail(payload, cls.model_fields)

    def as_incident(self, publisher_id: str, publisher_name: str) -> Incident:
        """This problem as an `Incident`, so the existing email and field code read it.

        A problem carries no workflow flags, the row owns those, so the two that
        `Incident` requires are filled with neutral values the email never prints.
        """
        return Incident(
            monitor_id=self.monitor_id,
            publisher_id=publisher_id,
            publisher_name=publisher_name,
            first_detected=self.first_detected,
            days_open=self.days_open,
            past_threshold=False,
            status="open",
            feed_id=self.feed_id,
            feed_name=self.feed_name,
            feed_type=self.feed_type,
            feed_url=self.feed_url,
            detail=self.detail,
        )


class OutcomeMetricValue(NullTolerantModel):
    """One measured result of the outreach: a figure before and after, and what was recovered.

    `metric` names an entry of `monitors.notification_outcomes.OUTCOME_METRICS`. `value` is
    worked out by the dashboard from the metric's direction, so it is never typed and is
    positive when things improved.
    """

    metric: str = ""
    before: float | None = None
    after: float | None = None
    value: float | None = None


class NotificationOutcome(NullTolerantModel):
    """What came of one problem on a row, recorded by a steward. Keyed by `incident_key`, and
    kept beside `problems` rather than in them, so it outlives the problem: the daily job
    rewrites an open problem every day and removes a resolved one once the publisher is told.
    """

    incident_key: str = ""
    monitor_id: str = ""
    rule_id: str | None = None
    resolution: str = ""
    #: Copied from the problem, so days to fix and "fixed after contact" can still be worked
    #: out once the problem has left the row.
    resolved_on: date | None = None
    recorded_on: date | None = None
    note: str | None = None
    metrics: tuple[OutcomeMetricValue, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def _keep_metric_objects(cls, payload: Any) -> Any:
        if not isinstance(payload, dict):
            return payload
        metrics = payload.get("metrics")
        if isinstance(metrics, list):
            return {**payload, "metrics": [item for item in metrics if isinstance(item, dict)]}
        return {key: value for key, value in payload.items() if key != "metrics"}


def _valid_outcomes(raw: Any) -> list[NotificationOutcome]:
    """Every entry of `outcomes` that parses; anything else is skipped, never fatal."""
    outcomes: list[NotificationOutcome] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            outcomes.append(NotificationOutcome.model_validate(item))
        except ValueError:
            continue
    return outcomes


def _decode_problems(raw: Any) -> Any:
    """`problems` as JSON data: decoded if it arrived as a string, None if that fails."""
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return None
    return raw


class PublisherNotification(ApiModel):
    """One publisher on the notification list."""

    id: str
    publisher_id: str = ""
    publisher_name: str = ""
    #: The publisher's dataset site, which the Publisher cell links to. Set by the job.
    dataset_url: str | None = None
    problem_count: int | None = None
    monitors: tuple[str, ...] = ()
    oldest_days_open: int | None = None
    status: str = ""
    stakeholder: str | None = None
    contact: str | None = None
    date_contacted: date | None = None
    notes: str | None = None
    problems: tuple[NotificationProblem, ...] = ()

    #: `problems` exactly as the API sent it. A save sends this back untouched, because the
    #: API overwrites every column on PATCH and the evidence must survive a status change.
    problems_raw: Any = None

    #: What came of the outreach, one entry per problem, recorded by a steward. Unlike
    #: `problems` it is the stewards' alone: the daily job sends it back untouched.
    outcomes: tuple[NotificationOutcome, ...] = ()
    #: `outcomes` exactly as the API sent it, sent back on every PATCH for the same reason as
    #: `problems_raw`. A steward's save replaces it; nothing else does.
    outcomes_raw: Any = None

    created_at: datetime | None = None
    updated_at: datetime | None = None

    #: Read-only, computed by the API when the row is read and never stored, so they are
    #: not on `PublisherNotificationBody` and a save never sends them. The median daily
    #: future opportunities across the publisher's feeds over 120 days, Slots included;
    #: that figure's share of every publisher's (0-1); and the host of the platform
    #: publishing the catalogue. None when the API does not know them, or predates them.
    typical_opportunities: int | None = None
    opportunity_share: float | None = None
    provider: str | None = None

    #: The publisher's own reply, written only by the Jira webhook behind
    #: `POST /admin/publisher-notifications/replies`. Read-only here: none of them is on
    #: `PublisherNotificationBody`, so a steward's save can never erase a reply and a reply
    #: can never touch the steward's columns. All None until they answer; `responded_at` is
    #: the field that says a reply exists, matching the API's own `responded` counter.
    jira_key: str | None = None
    jira_url: str | None = None
    acknowledged: bool | None = None
    response_status: str | None = None
    fix_by: date | None = None
    response_details: str | None = None
    response_organisation: str | None = None
    responded_at: datetime | None = None

    #: Answers to any other form question, as `{label: text}`. Display only: nothing
    #: filters or counts on it, and the values stay untyped so a reworded form question
    #: cannot fail the whole list.
    response_answers: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _tolerate_nulls_and_problems(cls, payload: Any) -> Any:
        """Nulls fall back to defaults, and `problems` and `outcomes` never take the page down.

        A null, a JSON string, or anything that is not a list of objects leaves the row
        with no parsed problems rather than failing the whole list. An outcome that does not
        parse is skipped, and kept in `outcomes_raw`.
        """
        if not isinstance(payload, dict):
            return payload
        raw = _decode_problems(payload.get("problems"))
        listed = raw if isinstance(raw, list) else []
        items = [item for item in listed if isinstance(item, dict)]
        outcomes_raw = _decode_problems(payload.get("outcomes"))
        return {
            **{key: value for key, value in payload.items() if value is not None},
            "problems": items,
            "problems_raw": raw,
            "outcomes": _valid_outcomes(outcomes_raw),
            "outcomes_raw": outcomes_raw,
        }

    def to_body(self) -> PublisherNotificationBody:
        """Every writable field, as the API expects it on PATCH. Edits are applied on top."""
        return PublisherNotificationBody(
            id=self.id,
            publisher_id=self.publisher_id or None,
            publisher_name=self.publisher_name or None,
            dataset_url=self.dataset_url,
            problem_count=self.problem_count,
            monitors=self.monitors,
            oldest_days_open=self.oldest_days_open,
            status=self.status or None,
            stakeholder=self.stakeholder,
            contact=self.contact,
            date_contacted=self.date_contacted,
            notes=self.notes,
            problems=self.problems_raw,
            outcomes=self.outcomes_raw,
        )


class PublisherNotificationPage(ApiModel):
    data: tuple[PublisherNotification, ...] = ()
    meta: Meta


class PublisherNotificationDocument(ApiModel):
    """One row, as POST and PATCH return it."""

    data: PublisherNotification
    meta: Meta


class PublisherNotificationSummary(ApiModel):
    """Count across the whole list, from its own endpoint. Null is not zero."""

    publishers: int | None = None
    open: int | None = None
    in_progress: int | None = None
    resolved: int | None = None
    closed: int | None = None
    excluded: int | None = None
    never_contacted: int | None = None

    #: The reply counters, deliberately not scoped alike. `responded` counts every
    #: publisher who has ever answered, whatever state their row is in now, because it
    #: measures how well the emails land. `awaiting_response` (contacted, no reply) and
    #: `need_help` (replied asking for help) count only Open and In progress rows, because
    #: they are queues to act on and a closed row is nobody's queue.
    responded: int | None = None
    awaiting_response: int | None = None
    need_help: int | None = None

    alerts: int | None = None


class PublisherNotificationSummaryResponse(ApiModel):
    data: PublisherNotificationSummary = Field(default_factory=PublisherNotificationSummary)
    meta: Meta


class PublisherNotificationBody(ApiModel):
    """The whole writable row, sent on POST and PATCH. Every field is sent; omitted is NULL."""

    id: str
    publisher_id: str | None = None
    publisher_name: str | None = None
    dataset_url: str | None = None
    problem_count: int | None = None
    monitors: tuple[str, ...] = ()
    oldest_days_open: int | None = None
    status: str | None = None
    stakeholder: str | None = None
    contact: str | None = None
    date_contacted: date | None = None
    notes: str | None = None
    problems: Any = None
    outcomes: Any = None

    def to_payload(self) -> dict[str, Any]:
        """JSON-ready: dates as ISO strings, tuples as lists, `problems` and `outcomes`
        untouched."""
        return self.model_dump(mode="json")


# --- ecosystem growth ---------------------------------------------------------------------
#
# Not a monitor: one row per calendar month describing the size of the ecosystem, with no
# incidents, no verdict and no `/summary` entry. The current month arrives with
# `in_progress` set. A figure the batch did not compute for a month is null, and stays None
# here rather than becoming a zero. Most counts carry a `*_list` of the datasets behind
# them; a list is null exactly where its count is, and empty where its count is zero.


class GrowthDataset(ApiModel):
    """One dataset named in a month's list. A publisher the catalogue could not identify
    arrives as `pub_unknown` with an empty name."""

    dataset_url: str
    dataset_name: str = ""
    publisher_id: str = ""
    publisher_name: str = ""


class EcosystemGrowthPeriod(ApiModel):
    period_start: date
    period_end: date
    in_progress: bool = False
    days_with_data: int | None = None
    datasets_crawled: int | None = None
    datasets_added: int | None = None
    datasets_added_list: tuple[GrowthDataset, ...] | None = None
    datasets_removed: int | None = None
    datasets_removed_list: tuple[GrowthDataset, ...] | None = None
    datasets_with_future: int | None = None
    datasets_without_future: int | None = None
    datasets_without_future_list: tuple[GrowthDataset, ...] | None = None
    datasets_stopped: int | None = None
    datasets_stopped_list: tuple[GrowthDataset, ...] | None = None
    datasets_stopped_all_runs_failed: int | None = None
    datasets_stopped_all_runs_failed_list: tuple[GrowthDataset, ...] | None = None
    datasets_not_ingested: int | None = None
    datasets_not_ingested_list: tuple[GrowthDataset, ...] | None = None


class EcosystemGrowthResponse(ApiModel):
    data: tuple[EcosystemGrowthPeriod, ...]
    meta: Meta


# --- the analytics summary ----------------------------------------------------------------
#
# The public surface rather than `/admin`, and the one read this app makes outside it. A flat
# object: no `data`/`meta` envelope, no paging, and its own `date` instead of a snapshot. The
# monthly metric capture is its only caller — `number_of_facilities` lives here and nowhere
# else — so it is modelled for what that needs rather than for a page.


class AnalyticsSummary(NullTolerantModel):
    """The national figures the public API publishes."""

    number_of_opportunities: int | None = None
    number_of_publishers: int | None = None
    number_of_activities: int | None = None
    number_of_facility_types: int | None = None
    number_of_facilities: int | None = None
    number_of_activity_providers: int | None = None
    percentage_of_local_authorities: float | None = None

    #: When the service last rebuilt these figures, under the key `date`. Renamed here
    #: because a field called `date` would shadow the date type the rest of this file uses.
    generated_at: datetime | None = Field(default=None, alias="date")

    @property
    def snapshot_date(self) -> date | None:
        """The day of `generated_at`, to store beside a captured measurement."""
        return self.generated_at.date() if self.generated_at else None


# --- metric snapshots ---------------------------------------------------------------------
#
# The one read on this API that is a history, and the second resource the app writes to. A row
# is a source field recorded for a month — `completeness_location`, never "KPI4" — so a measure
# whose definition changes later can still be recomputed for every period already captured.
#
# `meta.snapshot_date` on these responses is just the day the request was served. The rows are a
# history and there is no daily batch behind them to date, so a row carries its own
# `snapshot_date`: the day's data the figure was read from.


class MetricMeasurement(ApiModel):
    """One measurement, as the monthly capture POSTs it.

    No `captured_at`: BigQuery sets it on insert and the API ignores it if sent.
    """

    #: The month this figure describes, given as its first day.
    period: date
    source: str
    field: str

    #: Counts and rates share this column, so a count comes back as a float. Null means the
    #: figure was not computed, which is not the same as zero.
    value: float | None = None

    #: What `value` is out of, for a rate or a volume-weighted mean. Null for a plain count.
    denominator: float | None = None

    #: The `meta.snapshot_date` of the response the figure was read from.
    snapshot_date: date | None = None

    def to_payload(self) -> dict[str, Any]:
        """JSON-ready: dates as ISO strings. A null value is sent rather than dropped — the
        store keeps it, and reads it back as "not computed" rather than as zero."""
        return self.model_dump(mode="json")


class MetricSnapshotRow(MetricMeasurement):
    """One captured measurement as the store returns it."""

    captured_at: datetime | None = None


class MetricSnapshotPage(ApiModel):
    data: tuple[MetricSnapshotRow, ...] = ()
    meta: Meta


# --- data quality summary ----------------------------------------------------------------


class DataQualitySummary(ApiModel):
    #: Item-weighted share of spec-required properties present (KPI6).
    required_properties_completeness: float | None = None
    required_properties_completeness_per_feed: float | None = None
    accessibility_support_completeness: float | None = None


class DataQualitySummaryResponse(ApiModel):
    data: DataQualitySummary
    meta: Meta


# --- catalog requests (GitHub) -----------------------------------------------------------


class CatalogRequest(ApiModel):
    number: int
    created_at: datetime
    status: str
    first_contact_hours: float | None = None
    completed_at: datetime | None = None
    completion_hours: float | None = None


class CatalogRequestSummary(ApiModel):
    total: int = 0
    open: int = 0
    merged: int = 0
    closed: int = 0
    awaiting_first_contact: int = 0
    median_first_contact_hours: float | None = None
    median_merge_hours: float | None = None
    median_close_hours: float | None = None


class CatalogRequestPage(ApiModel):
    data: tuple[CatalogRequest, ...] = ()
    summary: CatalogRequestSummary
    meta: Meta
