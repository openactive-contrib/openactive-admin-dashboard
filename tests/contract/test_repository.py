"""The repository layer: models out, pagination inside, contract errors surfaced.

Every test exercises the plain `_fetch_*` function, which needs no Streamlit runtime.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import httpx
import pytest
import respx

from fixture_loader import load_sample
from stewards.api import repository
from stewards.api.client import StewardsClient
from stewards.api.endpoints import Style, prefix
from stewards.api.errors import (
    ApiConflict,
    ApiContractError,
    ApiNotFound,
    ApiUnauthorized,
    ApiUnavailable,
)
from stewards.api.models import (
    AnalyticsSummary,
    CoverageResponse,
    CustomPropertyResponse,
    EcosystemGrowthResponse,
    FeedQualityResponse,
    GrowthDataset,
    IncidentPage,
    MetricMeasurement,
    PublisherNotification,
    PublisherNotificationBody,
    PublisherNotificationPage,
    SiteMappingPage,
    SummaryResponse,
    TrendResponse,
)
from stewards.api.repository import (
    CUSTOM_PROPERTIES_MONITOR_ID,
    MAPPING_PAGE_SIZE,
    PAGE_SIZE,
    TOP_ACTIVITY_LIMIT,
    _capture_metrics,
    _create_publisher_notification,
    _delete_publisher_notification,
    _fetch_activity_districts,
    _fetch_activity_summaries,
    _fetch_activity_summary,
    _fetch_analytics_summary,
    _fetch_coverage,
    _fetch_coverage_snapshots,
    _fetch_custom_properties,
    _fetch_ecosystem_growth,
    _fetch_incidents,
    _fetch_metric_snapshots,
    _fetch_monitor_trends,
    _fetch_publisher_notification_summary,
    _fetch_publisher_notifications,
    _fetch_quality,
    _fetch_quality_summaries,
    _fetch_schema_compliance,
    _fetch_schema_compliance_snapshots,
    _fetch_site_mappings,
    _fetch_summary,
    _fetch_top_activities,
    _fetch_trend,
    _fetch_trend_points,
    _update_publisher_notification,
)
from stewards.config import Settings

API_PREFIX = prefix(Style.CONTRACT)
BASE = f"https://api.test{API_PREFIX}"
INCIDENTS = f"{BASE}/monitors/single_feed_stall/incidents"
NOTIFICATIONS = f"{BASE}/publisher-notifications"
ANALYTICS = f"{BASE}/analytics/summary"
SNAPSHOTS = f"{BASE}/metric-snapshots"


@pytest.fixture
def client(settings: Settings) -> StewardsClient:
    return StewardsClient(settings)


# --- summary ---------------------------------------------------------------------------


@respx.mock
def test_summary_returns_a_model(client: StewardsClient) -> None:
    respx.get(f"{BASE}/summary").mock(
        return_value=httpx.Response(200, json=load_sample("summary"))
    )
    response = _fetch_summary(client)
    assert isinstance(response, SummaryResponse)
    assert response.data.publishers_monitored == 170
    assert response.meta.snapshot_date == date(2026, 8, 21)
    assert response.data.count_for("feed_ingestion_error").count == 9
    assert response.data.count_for("orphan_children") is None


@respx.mock
def test_summary_with_no_monitors_still_parses(client: StewardsClient) -> None:
    payload = {
        "data": {},
        "meta": {"snapshot_date": "2026-08-21", "generated_at": "2026-08-21T06:12:04Z"},
    }
    respx.get(f"{BASE}/summary").mock(return_value=httpx.Response(200, json=payload))
    assert _fetch_summary(client).data.monitors == ()


@respx.mock
def test_summary_missing_meta_is_a_contract_error(client: StewardsClient) -> None:
    respx.get(f"{BASE}/summary").mock(return_value=httpx.Response(200, json={"data": {}}))
    with pytest.raises(ApiContractError, match="/summary"):
        _fetch_summary(client)


@respx.mock
def test_summary_propagates_transport_failures(client: StewardsClient) -> None:
    respx.get(f"{BASE}/summary").mock(return_value=httpx.Response(503))
    with pytest.raises(ApiUnavailable):
        _fetch_summary(client)


# --- incidents -------------------------------------------------------------------------


@respx.mock
def test_incidents_returns_models_not_dicts(client: StewardsClient) -> None:
    respx.get(INCIDENTS).mock(
        return_value=httpx.Response(200, json=load_sample("single_feed_stall_incidents"))
    )
    page = _fetch_incidents("single_feed_stall", client)
    assert isinstance(page, IncidentPage)
    assert len(page.data) == 23
    incident = page.data[0]
    assert incident.publisher_name == "Freedom Leisure"
    assert incident.first_detected == date(2026, 7, 30)
    assert incident.past_threshold is True


@respx.mock
def test_incidents_requests_a_large_page_size(client: StewardsClient) -> None:
    route = respx.get(INCIDENTS).mock(
        return_value=httpx.Response(200, json=load_sample("single_feed_stall_incidents"))
    )
    _fetch_incidents("single_feed_stall", client)
    assert route.calls.last.request.url.params["page_size"] == str(PAGE_SIZE)


@respx.mock
def test_incidents_pages_until_exhausted(client: StewardsClient, payload) -> None:
    respx.get(INCIDENTS).mock(
        side_effect=[
            httpx.Response(200, json=payload("incidents_page1")),
            httpx.Response(200, json=payload("incidents_page2")),
        ]
    )
    page = _fetch_incidents("single_feed_stall", client)
    assert [i.publisher_name for i in page.data] == ["Publisher A", "Publisher B"]
    assert page.meta.total == 2


@respx.mock
def test_paging_stops_when_a_page_comes_back_empty(client: StewardsClient, payload) -> None:
    """A total that overstates the data must not loop forever."""
    respx.get(INCIDENTS).mock(
        side_effect=[
            httpx.Response(200, json=payload("incidents_page1")),
            httpx.Response(200, json=payload("incidents_empty")),
        ]
    )
    assert len(_fetch_incidents("single_feed_stall", client).data) == 1


@respx.mock
def test_empty_incidents_is_an_empty_page_not_an_error(client: StewardsClient, payload) -> None:
    respx.get(INCIDENTS).mock(return_value=httpx.Response(200, json=payload("incidents_empty")))
    page = _fetch_incidents("single_feed_stall", client)
    assert page.data == ()
    assert page.meta.snapshot_date == date(2026, 8, 21)


@respx.mock
def test_a_payload_missing_a_required_field_is_a_contract_error(
    client: StewardsClient, payload
) -> None:
    respx.get(INCIDENTS).mock(
        return_value=httpx.Response(200, json=payload("incidents_malformed"))
    )
    with pytest.raises(ApiContractError, match="incidents"):
        _fetch_incidents("single_feed_stall", client)


@respx.mock
def test_a_null_optional_field_parses(client: StewardsClient, payload) -> None:
    respx.get(INCIDENTS).mock(return_value=httpx.Response(200, json=payload("incidents_page2")))
    incident = _fetch_incidents("single_feed_stall", client).data[0]
    assert incident.quality_score is None
    assert incident.last_contacted is None
    assert incident.detail == {"last_modified": None}


@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, ApiUnauthorized), (403, ApiUnauthorized), (404, ApiNotFound), (500, ApiUnavailable)],
)
@respx.mock
def test_incident_transport_failures_are_typed(
    client: StewardsClient, status: int, expected: type[Exception]
) -> None:
    respx.get(INCIDENTS).mock(return_value=httpx.Response(status))
    with pytest.raises(expected):
        _fetch_incidents("single_feed_stall", client)


@respx.mock
def test_incident_timeout_is_unavailable(client: StewardsClient) -> None:
    respx.get(INCIDENTS).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ApiUnavailable):
        _fetch_incidents("single_feed_stall", client)


# --- trend -----------------------------------------------------------------------------


@respx.mock
def test_trend_returns_thirty_points_and_asks_for_thirty_days(client: StewardsClient) -> None:
    route = respx.get(f"{BASE}/monitors/single_feed_stall/trend").mock(
        return_value=httpx.Response(200, json=load_sample("single_feed_stall_trend"))
    )
    response = _fetch_trend("single_feed_stall", client=client)
    assert isinstance(response, TrendResponse)
    assert len(response.data) == 30
    assert route.calls.last.request.url.params["days"] == "30"


@respx.mock
def test_trend_day_count_is_overridable(client: StewardsClient) -> None:
    route = respx.get(f"{BASE}/monitors/single_feed_stall/trend").mock(
        return_value=httpx.Response(200, json=load_sample("single_feed_stall_trend"))
    )
    _fetch_trend("single_feed_stall", 7, client)
    assert route.calls.last.request.url.params["days"] == "7"


@respx.mock
def test_empty_trend_parses(client: StewardsClient, payload) -> None:
    respx.get(f"{BASE}/monitors/feed_ingestion_error/trend").mock(
        return_value=httpx.Response(200, json=payload("trend_empty"))
    )
    assert _fetch_trend("feed_ingestion_error", client=client).data == ()


@respx.mock
def test_malformed_trend_is_a_contract_error(client: StewardsClient) -> None:
    respx.get(f"{BASE}/monitors/feed_ingestion_error/trend").mock(
        return_value=httpx.Response(200, json={"data": [{"date": "2026-08-21"}], "meta": {}})
    )
    with pytest.raises(ApiContractError):
        _fetch_trend("feed_ingestion_error", client=client)


# --- every monitor's trend, for the overview card states -------------------------------


@respx.mock
def test_monitor_trends_returns_a_series_per_monitor(client: StewardsClient) -> None:
    for monitor_id in ("single_feed_stall", "feed_ingestion_error"):
        respx.get(f"{BASE}/monitors/{monitor_id}/trend").mock(
            return_value=httpx.Response(200, json=load_sample(f"{monitor_id}_trend"))
        )
    trends = _fetch_monitor_trends(("single_feed_stall", "feed_ingestion_error"), client)
    assert set(trends) == {"single_feed_stall", "feed_ingestion_error"}
    assert len(trends["single_feed_stall"]) == 30
    assert trends["feed_ingestion_error"][0].open_count == 9


@respx.mock
def test_a_monitor_whose_trend_is_not_deployed_is_left_out(client: StewardsClient) -> None:
    """A registry entry landing before its endpoint must not cost the whole overview."""
    respx.get(f"{BASE}/monitors/single_feed_stall/trend").mock(
        return_value=httpx.Response(200, json=load_sample("single_feed_stall_trend"))
    )
    respx.get(f"{BASE}/monitors/feed_ingestion_error/trend").mock(
        return_value=httpx.Response(404)
    )
    trends = _fetch_monitor_trends(("single_feed_stall", "feed_ingestion_error"), client)
    assert set(trends) == {"single_feed_stall"}


@respx.mock
def test_a_failing_trend_endpoint_does_not_raise(client: StewardsClient) -> None:
    respx.get(f"{BASE}/monitors/single_feed_stall/trend").mock(return_value=httpx.Response(500))
    assert _fetch_monitor_trends(("single_feed_stall",), client) == {}


def test_no_monitors_means_no_requests(client: StewardsClient) -> None:
    assert _fetch_monitor_trends((), client) == {}


# --- a trend endpoint a deployment has not built ------------------------------------------

ORPHAN_TREND = f"{BASE}/monitors/dataset_orphaned_children/trend"


@respx.mock
def test_trend_points_returns_the_series(client: StewardsClient) -> None:
    respx.get(f"{BASE}/monitors/single_feed_stall/trend").mock(
        return_value=httpx.Response(200, json=load_sample("single_feed_stall_trend"))
    )
    points = _fetch_trend_points("single_feed_stall", client=client)
    assert len(points) == 30
    assert points[-1].date == date(2026, 8, 21)


@pytest.mark.parametrize("status", [404, 401, 500])
@respx.mock
def test_a_trend_endpoint_that_is_not_live_is_an_empty_series_not_an_error(
    client: StewardsClient, status: int
) -> None:
    """A monitor page must lose its chart, never its incidents. The overview already did
    this per monitor; this is the same tolerance for the monitor's own page."""
    respx.get(ORPHAN_TREND).mock(return_value=httpx.Response(status))
    assert _fetch_trend_points("dataset_orphaned_children", client=client) == ()


@respx.mock
def test_a_trend_timeout_is_an_empty_series(client: StewardsClient) -> None:
    respx.get(ORPHAN_TREND).mock(side_effect=httpx.ReadTimeout("slow"))
    assert _fetch_trend_points("dataset_orphaned_children", client=client) == ()


@respx.mock
def test_a_malformed_trend_is_an_empty_series_rather_than_a_broken_page(
    client: StewardsClient,
) -> None:
    respx.get(ORPHAN_TREND).mock(
        return_value=httpx.Response(200, json={"data": [{"date": "2026-08-21"}], "meta": {}})
    )
    assert _fetch_trend_points("dataset_orphaned_children", client=client) == ()


# --- the orphan payload's own shape --------------------------------------------------------

ORPHAN_INCIDENTS = f"{BASE}/monitors/dataset_orphaned_children/incidents"


@respx.mock
def test_the_orphan_payload_parses_with_no_incident_age(client: StewardsClient) -> None:
    """This monitor measures a snapshot, so it reports neither field."""
    respx.get(ORPHAN_INCIDENTS).mock(
        return_value=httpx.Response(
            200, json=load_sample("dataset_orphaned_children_incidents")
        )
    )
    page = _fetch_incidents("dataset_orphaned_children", client)
    assert len(page.data) == 7
    assert all(i.days_open is None for i in page.data)
    assert all(i.first_detected is None for i in page.data)
    assert page.meta.snapshot_date == date(2026, 8, 21)


@respx.mock
def test_measurements_beside_the_shared_fields_are_folded_into_detail(
    client: StewardsClient,
) -> None:
    """`extra="ignore"` would drop them, and the table would read empty with no error."""
    payload = {
        "data": [
            {
                "monitor_id": "dataset_orphaned_children",
                "publisher_id": "pub_x",
                "publisher_name": "Publisher X",
                "past_threshold": True,
                "status": "open",
                "orphan_count": 41,
                "dataset_name": "X Sessions",
                "detail": {"by_kind": []},
            }
        ],
        "meta": {"snapshot_date": "2026-08-21", "generated_at": "2026-08-21T06:12:04Z"},
    }
    respx.get(ORPHAN_INCIDENTS).mock(return_value=httpx.Response(200, json=payload))
    incident = _fetch_incidents("dataset_orphaned_children", client).data[0]
    assert incident.detail["orphan_count"] == 41
    assert incident.detail["dataset_name"] == "X Sessions"
    assert incident.detail["by_kind"] == []
    # A declared field stays where it belongs rather than being folded in twice.
    assert "monitor_id" not in incident.detail
    assert incident.monitor_id == "dataset_orphaned_children"


@respx.mock
def test_a_nested_detail_value_wins_over_a_top_level_one_of_the_same_name(
    client: StewardsClient,
) -> None:
    payload = {
        "data": [
            {
                "monitor_id": "dataset_orphaned_children",
                "publisher_id": "pub_x",
                "publisher_name": "Publisher X",
                "past_threshold": False,
                "status": "open",
                "orphan_count": 1,
                "detail": {"orphan_count": 99},
            }
        ],
        "meta": {"snapshot_date": "2026-08-21", "generated_at": "2026-08-21T06:12:04Z"},
    }
    respx.get(ORPHAN_INCIDENTS).mock(return_value=httpx.Response(200, json=payload))
    incident = _fetch_incidents("dataset_orphaned_children", client).data[0]
    assert incident.detail["orphan_count"] == 99


@respx.mock
def test_a_payload_with_nothing_but_the_required_fields_still_parses(
    client: StewardsClient,
) -> None:
    """The fold must not invent a `detail` key where the payload carries no extras."""
    payload = {
        "data": [
            {
                "monitor_id": "dataset_orphaned_children",
                "publisher_id": "pub_x",
                "publisher_name": "Publisher X",
                "past_threshold": False,
                "status": "open",
            }
        ],
        "meta": {"snapshot_date": "2026-08-21", "generated_at": "2026-08-21T06:12:04Z"},
    }
    respx.get(ORPHAN_INCIDENTS).mock(return_value=httpx.Response(200, json=payload))
    assert _fetch_incidents("dataset_orphaned_children", client).data[0].detail == {}


# --- quality -------------------------------------------------------------------------------

QUALITY = f"{BASE}/monitors/feed_quality/quality"


@respx.mock
def test_quality_returns_rows_and_the_summary_block(client: StewardsClient) -> None:
    respx.get(QUALITY).mock(
        return_value=httpx.Response(200, json=load_sample("feed_quality_quality"))
    )
    response = _fetch_quality("feed_quality", client)
    assert isinstance(response, FeedQualityResponse)
    assert response.meta.snapshot_date == date(2026, 8, 21)
    assert len(response.data) == 15
    assert response.summary.total_feeds == 15
    assert response.summary.completeness["location"].feeds_reporting


@respx.mock
def test_quality_rejects_a_payload_of_the_wrong_shape(client: StewardsClient) -> None:
    respx.get(QUALITY).mock(return_value=httpx.Response(200, json={"data": []}))
    with pytest.raises(ApiContractError):
        _fetch_quality("feed_quality", client)


@respx.mock
def test_quality_tolerates_a_snapshot_with_no_summary_block(client: StewardsClient) -> None:
    """A batch that sends only rows still renders: the figures read em dash, not zero."""
    meta = load_sample("feed_quality_quality")["meta"]
    respx.get(QUALITY).mock(return_value=httpx.Response(200, json={"data": [], "meta": meta}))
    response = _fetch_quality("feed_quality", client)
    assert response.data == ()
    assert response.summary.average_score is None


@respx.mock
def test_quality_summaries_skip_a_monitor_whose_endpoint_is_not_live(
    client: StewardsClient,
) -> None:
    """The overview must survive an endpoint this deployment has not built, as it does for
    a missing trend."""
    respx.get(QUALITY).mock(return_value=httpx.Response(404))
    assert _fetch_quality_summaries(("feed_quality",), client) == {}


@respx.mock
def test_quality_summaries_return_one_entry_per_monitor(client: StewardsClient) -> None:
    respx.get(QUALITY).mock(
        return_value=httpx.Response(200, json=load_sample("feed_quality_quality"))
    )
    summaries = _fetch_quality_summaries(("feed_quality",), client)
    assert set(summaries) == {"feed_quality"}
    assert summaries["feed_quality"].feeds_with_errors == 3


def test_quality_summaries_of_nothing_is_an_empty_mapping(client: StewardsClient) -> None:
    assert _fetch_quality_summaries((), client) == {}


# --- coverage ------------------------------------------------------------------------------

COVERAGE = f"{BASE}/monitors/active_places_coverage/coverage"
MAPPINGS = f"{BASE}/monitors/active_places_coverage/mappings"
ROWS_ID = "active_places_site_mappings"


@respx.mock
def test_coverage_returns_the_snapshot_figures(client: StewardsClient) -> None:
    respx.get(COVERAGE).mock(
        return_value=httpx.Response(200, json=load_sample("active_places_coverage_coverage"))
    )
    response = _fetch_coverage("active_places_coverage", client)
    assert isinstance(response, CoverageResponse)
    assert response.data.headline.coverage_pct == 26.4
    assert response.data.headline.sites_matched == 7351
    assert len(response.data.coverage_by_region) == 9
    assert response.meta.snapshot_date == date(2026, 8, 21)


@respx.mock
def test_coverage_rejects_a_payload_of_the_wrong_shape(client: StewardsClient) -> None:
    respx.get(COVERAGE).mock(return_value=httpx.Response(200, json={"data": {}}))
    with pytest.raises(ApiContractError):
        _fetch_coverage("active_places_coverage", client)


@respx.mock
def test_coverage_tolerates_a_snapshot_reporting_no_figures(client: StewardsClient) -> None:
    """A batch that computed nothing this run is not a broken contract: the page says so."""
    meta = load_sample("active_places_coverage_coverage")["meta"]
    respx.get(COVERAGE).mock(return_value=httpx.Response(200, json={"data": {}, "meta": meta}))
    response = _fetch_coverage("active_places_coverage", client)
    assert response.data.headline.coverage_pct is None
    assert response.data.coverage_by_region == ()


@respx.mock
def test_site_mappings_follow_every_page(client: StewardsClient) -> None:
    page1, page2 = load_sample("mappings_page1"), load_sample("mappings_page2")
    route = respx.get(MAPPINGS)
    route.side_effect = [
        httpx.Response(200, json=page1),
        httpx.Response(200, json=page2),
    ]
    response = _fetch_site_mappings("active_places_coverage", ROWS_ID, client)
    assert isinstance(response, SiteMappingPage)
    assert len(response.data) == len(page1["data"]) + len(page2["data"])
    assert response.meta.total == page1["meta"]["total"]
    assert route.call_count == 2
    assert route.calls[0].request.url.params["page"] == "1"
    assert route.calls[1].request.url.params["page"] == "2"


@respx.mock
def test_site_mappings_ask_for_the_larger_page(client: StewardsClient) -> None:
    """There are far more pairs than incidents, and the resource caps the page at this."""
    route = respx.get(MAPPINGS).mock(
        return_value=httpx.Response(200, json=load_sample("active_places_coverage_mappings"))
    )
    _fetch_site_mappings("active_places_coverage", ROWS_ID, client)
    assert route.calls[0].request.url.params["page_size"] == str(MAPPING_PAGE_SIZE)
    assert MAPPING_PAGE_SIZE > PAGE_SIZE


@respx.mock
def test_site_mappings_stop_rather_than_loop_on_an_empty_page(
    client: StewardsClient,
) -> None:
    """A `total` the rows never reach must end the loop, not spin to `MAX_PAGES`."""
    first = load_sample("mappings_page1")
    first["meta"] = {**first["meta"], "total": 10_000}
    route = respx.get(MAPPINGS)
    route.side_effect = [
        httpx.Response(200, json=first),
        httpx.Response(200, json={"data": [], "meta": first["meta"]}),
    ]
    response = _fetch_site_mappings("active_places_coverage", ROWS_ID, client)
    assert len(response.data) == len(first["data"])
    assert route.call_count == 2


@respx.mock
def test_site_mappings_return_an_empty_page_rather_than_raising(
    client: StewardsClient,
) -> None:
    meta = load_sample("active_places_coverage_mappings")["meta"]
    respx.get(MAPPINGS).mock(
        return_value=httpx.Response(200, json={"data": [], "meta": {**meta, "total": 0}})
    )
    assert _fetch_site_mappings("active_places_coverage", ROWS_ID, client).data == ()


@respx.mock
def test_coverage_snapshots_skip_a_monitor_whose_endpoint_is_not_live(
    client: StewardsClient,
) -> None:
    """One undeployed endpoint must not cost the whole overview."""
    respx.get(COVERAGE).mock(return_value=httpx.Response(404))
    assert _fetch_coverage_snapshots(("active_places_coverage",), client) == {}


@respx.mock
def test_coverage_snapshots_return_one_entry_per_monitor(client: StewardsClient) -> None:
    respx.get(COVERAGE).mock(
        return_value=httpx.Response(200, json=load_sample("active_places_coverage_coverage"))
    )
    snapshots = _fetch_coverage_snapshots(("active_places_coverage",), client)
    assert set(snapshots) == {"active_places_coverage"}
    assert snapshots["active_places_coverage"].headline.coverage_pct == 26.4


# --- activity coverage ---------------------------------------------------------------------

ACTIVITY_SUMMARY = f"{BASE}/monitors/activity_coverage/summary"
TOP_ACTIVITIES = f"{BASE}/monitors/activity_coverage/top-activities"
ACTIVITY_DISTRICTS = f"{BASE}/monitors/activity_coverage/districts"


@respx.mock
def test_activity_summary_returns_the_national_figures(client: StewardsClient) -> None:
    respx.get(ACTIVITY_SUMMARY).mock(
        return_value=httpx.Response(200, json=load_sample("activity_coverage_summary"))
    )
    response = _fetch_activity_summary("activity_coverage", client)
    assert response.data.activity_opportunities == 683255
    assert response.data.labelled_percentage == 65.5
    assert response.meta.snapshot_date == date(2026, 8, 21)


@respx.mock
def test_activity_summary_rejects_a_payload_of_the_wrong_shape(client: StewardsClient) -> None:
    respx.get(ACTIVITY_SUMMARY).mock(return_value=httpx.Response(200, json={"data": {}}))
    with pytest.raises(ApiContractError):
        _fetch_activity_summary("activity_coverage", client)


@respx.mock
def test_activity_summary_tolerates_null_figures(client: StewardsClient) -> None:
    """A null is a figure the batch did not compute: em dash on the page, never a crash."""
    body = load_sample("activity_coverage_summary")
    body["data"] = dict.fromkeys(body["data"])
    respx.get(ACTIVITY_SUMMARY).mock(return_value=httpx.Response(200, json=body))
    response = _fetch_activity_summary("activity_coverage", client)
    assert response.data.activity_opportunities is None
    assert response.data.labelled_percentage is None


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, ApiUnauthorized), (404, ApiNotFound), (500, ApiUnavailable)],
)
@respx.mock
def test_activity_summary_errors_map_to_typed_errors(
    client: StewardsClient, status: int, error: type[Exception]
) -> None:
    respx.get(ACTIVITY_SUMMARY).mock(return_value=httpx.Response(status))
    with pytest.raises(error):
        _fetch_activity_summary("activity_coverage", client)


@respx.mock
def test_activity_summary_timeout_is_unavailable(client: StewardsClient) -> None:
    respx.get(ACTIVITY_SUMMARY).mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(ApiUnavailable):
        _fetch_activity_summary("activity_coverage", client)


@respx.mock
def test_top_activities_ask_for_one_page_of_the_ranking(client: StewardsClient) -> None:
    route = respx.get(TOP_ACTIVITIES).mock(
        return_value=httpx.Response(200, json=load_sample("activity_coverage_top_activities"))
    )
    response = _fetch_top_activities("activity_coverage", client=client)
    assert len(response.data) == TOP_ACTIVITY_LIMIT == 20
    assert response.data[0].activity == "Swimming"
    # The ranking's total is every activity; the chart wants only its head.
    assert response.meta.total == 288
    assert route.call_count == 1
    assert route.calls[0].request.url.params["page_size"] == str(TOP_ACTIVITY_LIMIT)


@respx.mock
def test_activity_districts_follow_every_page(client: StewardsClient) -> None:
    page1 = load_sample("activity_districts_page1")
    page2 = load_sample("activity_districts_page2")
    route = respx.get(ACTIVITY_DISTRICTS)
    route.side_effect = [httpx.Response(200, json=page1), httpx.Response(200, json=page2)]
    response = _fetch_activity_districts("activity_coverage", client)
    assert len(response.data) == len(page1["data"]) + len(page2["data"])
    assert route.call_count == 2
    assert route.calls[0].request.url.params["page"] == "1"
    assert route.calls[1].request.url.params["page"] == "2"
    assert route.calls[0].request.url.params["page_size"] == str(MAPPING_PAGE_SIZE)


@respx.mock
def test_activity_districts_stop_rather_than_loop_on_an_empty_page(
    client: StewardsClient,
) -> None:
    first = load_sample("activity_districts_page1")
    first["meta"] = {**first["meta"], "total": 10_000}
    route = respx.get(ACTIVITY_DISTRICTS)
    route.side_effect = [
        httpx.Response(200, json=first),
        httpx.Response(200, json={"data": [], "meta": first["meta"]}),
    ]
    response = _fetch_activity_districts("activity_coverage", client)
    assert len(response.data) == len(first["data"])
    assert route.call_count == 2


@respx.mock
def test_activity_districts_of_nothing_are_an_empty_page(client: StewardsClient) -> None:
    meta = load_sample("activity_coverage_districts")["meta"]
    respx.get(ACTIVITY_DISTRICTS).mock(
        return_value=httpx.Response(200, json={"data": [], "meta": {**meta, "total": 0}})
    )
    assert _fetch_activity_districts("activity_coverage", client).data == ()


@respx.mock
def test_activity_districts_reject_a_malformed_row(client: StewardsClient) -> None:
    body = load_sample("activity_coverage_districts")
    body["data"][0]["opportunity_count"] = "many"
    respx.get(ACTIVITY_DISTRICTS).mock(return_value=httpx.Response(200, json=body))
    with pytest.raises(ApiContractError):
        _fetch_activity_districts("activity_coverage", client)


@respx.mock
def test_activity_summaries_skip_a_monitor_whose_endpoint_is_not_live(
    client: StewardsClient,
) -> None:
    respx.get(ACTIVITY_SUMMARY).mock(return_value=httpx.Response(404))
    assert _fetch_activity_summaries(("activity_coverage",), client) == {}


@respx.mock
def test_activity_summaries_return_one_entry_per_monitor(client: StewardsClient) -> None:
    respx.get(ACTIVITY_SUMMARY).mock(
        return_value=httpx.Response(200, json=load_sample("activity_coverage_summary"))
    )
    summaries = _fetch_activity_summaries(("activity_coverage",), client)
    assert set(summaries) == {"activity_coverage"}
    assert summaries["activity_coverage"].activities_offered == 288


# --- custom properties ---------------------------------------------------------------------

PROPERTIES = f"{BASE}/monitors/feed_custom_properties/properties"
#: The endpoint slug, not a monitor: nothing is named after it since the drift page was
#: retired, but the compliance join still reads it.
PROPERTIES_ID = CUSTOM_PROPERTIES_MONITOR_ID


def _properties_page(page: int, rows: slice, total: int) -> dict[str, object]:
    """One page of the sample snapshot. Every page carries the summary block, as the live
    endpoint does."""
    sample = load_sample("feed_custom_properties_properties")
    meta = {**sample["meta"], "page": page, "page_size": PAGE_SIZE, "total": total}
    return {"data": sample["data"][rows], "summary": sample["summary"], "meta": meta}


@respx.mock
def test_custom_properties_return_rows_and_the_summary_block(client: StewardsClient) -> None:
    route = respx.get(PROPERTIES).mock(
        return_value=httpx.Response(200, json=load_sample("feed_custom_properties_properties"))
    )
    response = _fetch_custom_properties(PROPERTIES_ID, client)
    assert isinstance(response, CustomPropertyResponse)
    assert response.meta.snapshot_date == date(2026, 8, 21)
    assert len(response.data) == 12
    assert response.summary.datasets_with_custom_properties == 62
    assert response.summary.distinct_custom_properties == 57
    assert route.call_count == 1
    assert route.calls.last.request.url.params["page_size"] == str(PAGE_SIZE)


@respx.mock
def test_custom_properties_follow_the_total_across_pages(client: StewardsClient) -> None:
    """The rows page; the summary describes the whole fleet, so the first page's is kept."""
    first = _properties_page(1, slice(0, 7), 12)
    second = _properties_page(2, slice(7, None), 12)
    second["summary"] = {}  # a later page's summary is not read
    route = respx.get(PROPERTIES).mock(
        side_effect=[httpx.Response(200, json=first), httpx.Response(200, json=second)]
    )
    response = _fetch_custom_properties(PROPERTIES_ID, client)
    assert len(response.data) == 12
    assert route.call_count == 2
    assert route.calls.last.request.url.params["page"] == "2"
    assert response.summary.feeds_with_custom_properties == 161


@respx.mock
def test_custom_properties_stop_on_an_empty_page_short_of_the_total(
    client: StewardsClient, caplog: pytest.LogCaptureFixture
) -> None:
    first, empty = _properties_page(1, slice(0, 7), 20), _properties_page(2, slice(0, 0), 20)
    respx.get(PROPERTIES).mock(
        side_effect=[httpx.Response(200, json=first), httpx.Response(200, json=empty)]
    )
    response = _fetch_custom_properties(PROPERTIES_ID, client)
    assert len(response.data) == 7
    assert "Fetched 7 of 20" in caplog.text


@respx.mock
def test_custom_properties_reject_a_payload_of_the_wrong_shape(client: StewardsClient) -> None:
    respx.get(PROPERTIES).mock(return_value=httpx.Response(200, json={"data": []}))
    with pytest.raises(ApiContractError):
        _fetch_custom_properties(PROPERTIES_ID, client)


@respx.mock
def test_custom_properties_tolerate_a_snapshot_with_no_summary_block(
    client: StewardsClient,
) -> None:
    """A batch that sends only rows still renders: the figures read em dash, not zero."""
    meta = load_sample("feed_custom_properties_properties")["meta"]
    respx.get(PROPERTIES).mock(
        return_value=httpx.Response(200, json={"data": [], "meta": {**meta, "total": 0}})
    )
    response = _fetch_custom_properties(PROPERTIES_ID, client)
    assert response.data == ()
    assert response.summary.datasets_with_custom_properties is None


@respx.mock
def test_schema_compliance_reads_quality_and_custom_properties_together(
    client: StewardsClient,
) -> None:
    respx.get(QUALITY).mock(
        return_value=httpx.Response(200, json=load_sample("feed_quality_quality"))
    )
    respx.get(PROPERTIES).mock(
        return_value=httpx.Response(200, json=load_sample("feed_custom_properties_properties"))
    )
    snapshot = _fetch_schema_compliance(client)
    assert isinstance(snapshot.quality, FeedQualityResponse)
    assert len(snapshot.quality.data) == 15
    assert snapshot.custom_properties is not None
    assert len(snapshot.custom_properties.data) == 12


@respx.mock
def test_schema_compliance_survives_a_missing_custom_properties_endpoint(
    client: StewardsClient,
) -> None:
    """The properties only add detail: losing them must not cost the compliance checks."""
    respx.get(QUALITY).mock(
        return_value=httpx.Response(200, json=load_sample("feed_quality_quality"))
    )
    respx.get(PROPERTIES).mock(return_value=httpx.Response(404))
    snapshot = _fetch_schema_compliance(client)
    assert len(snapshot.quality.data) == 15
    assert snapshot.custom_properties is None


@respx.mock
def test_schema_compliance_fails_when_quality_fails(client: StewardsClient) -> None:
    """Quality carries the checks themselves, so without it there is no page to show."""
    respx.get(QUALITY).mock(return_value=httpx.Response(404))
    properties = respx.get(PROPERTIES).mock(
        return_value=httpx.Response(200, json=load_sample("feed_custom_properties_properties"))
    )
    with pytest.raises(ApiNotFound):
        _fetch_schema_compliance(client)
    assert properties.call_count == 0


@respx.mock
def test_compliance_snapshots_return_one_entry_per_monitor(client: StewardsClient) -> None:
    respx.get(QUALITY).mock(
        return_value=httpx.Response(200, json=load_sample("feed_quality_quality"))
    )
    respx.get(PROPERTIES).mock(
        return_value=httpx.Response(200, json=load_sample("feed_custom_properties_properties"))
    )
    snapshots = _fetch_schema_compliance_snapshots(("schema_compliance",), client)
    assert set(snapshots) == {"schema_compliance"}
    assert len(snapshots["schema_compliance"].quality.data) == 15


@respx.mock
def test_compliance_snapshots_skip_a_monitor_whose_quality_endpoint_is_not_live(
    client: StewardsClient,
) -> None:
    """The overview must survive it, as it does a missing trend."""
    respx.get(QUALITY).mock(return_value=httpx.Response(404))
    assert _fetch_schema_compliance_snapshots(("schema_compliance",), client) == {}


def test_compliance_snapshots_of_nothing_is_an_empty_mapping(client: StewardsClient) -> None:
    assert _fetch_schema_compliance_snapshots((), client) == {}


# --- publisher notifications --------------------------------------------------------------


@respx.mock
def test_notifications_reads_every_page(client: StewardsClient) -> None:
    route = respx.get(NOTIFICATIONS).mock(
        side_effect=[
            httpx.Response(200, json=load_sample("publisher_notifications_page1")),
            httpx.Response(200, json=load_sample("publisher_notifications_page2")),
        ]
    )
    page = _fetch_publisher_notifications(client=client)

    assert isinstance(page, PublisherNotificationPage)
    assert [row.id for row in page.data] == [
        "pn_dummy-leisure",
        "pn_dummy-never-contacted",
        "pn_dummy-closed",
    ]
    pages = [call.request.url.params["page"] for call in route.calls]
    assert pages == ["1", "2"]
    assert "as_of" not in route.calls[0].request.url.params
    sized, unknown, _closed = page.data
    assert sized.typical_opportunities == 12500
    assert sized.opportunity_share == 0.021
    assert sized.provider == "opendata.leisurecloud.live"
    assert (unknown.typical_opportunities, unknown.opportunity_share) == (None, None)


@respx.mock
def test_notification_with_no_problems_still_loads(client: StewardsClient) -> None:
    respx.get(NOTIFICATIONS).mock(
        side_effect=[
            httpx.Response(200, json=load_sample("publisher_notifications_page1")),
            httpx.Response(200, json=load_sample("publisher_notifications_page2")),
        ]
    )
    closed = _fetch_publisher_notifications(client=client).data[-1]

    assert closed.problems == ()
    assert closed.problems_raw is None


@respx.mock
def test_a_row_carries_the_publishers_reply(client: StewardsClient) -> None:
    respx.get(NOTIFICATIONS).mock(
        side_effect=[
            httpx.Response(200, json=load_sample("publisher_notifications_page1")),
            httpx.Response(200, json=load_sample("publisher_notifications_page2")),
        ]
    )
    replied, unanswered, closed = _fetch_publisher_notifications(client=client).data

    assert replied.jira_key == "OAT-9"
    assert replied.jira_url == "https://theodi.atlassian.net/browse/OAT-9"
    assert replied.acknowledged is True
    assert replied.response_status == "need_help"
    assert replied.fix_by == date(2026, 10, 20)
    assert replied.response_organisation == "Dummy Leisure Trust"
    assert replied.responded_at == datetime(2026, 10, 11, 9, 14, 2, tzinfo=UTC)
    assert replied.response_answers == {
        "Anything else we should know?": "Our developer is away until the 19th."
    }
    # Nobody has answered this one, and a null answers map reads as an empty one.
    assert (unanswered.responded_at, unanswered.jira_key) == (None, None)
    assert unanswered.response_answers == {}
    # A reply outlives the row being closed: `responded` counts it whatever the status.
    assert closed.response_status == "fixed"


@respx.mock
def test_notifications_malformed_row_is_a_contract_error(client: StewardsClient) -> None:
    respx.get(NOTIFICATIONS).mock(
        return_value=httpx.Response(200, json=load_sample("publisher_notifications_malformed"))
    )
    with pytest.raises(ApiContractError, match="publisher-notifications"):
        _fetch_publisher_notifications(client=client)


@respx.mock
def test_notifications_bad_token_is_unauthorised(client: StewardsClient) -> None:
    respx.get(NOTIFICATIONS).mock(return_value=httpx.Response(403))
    with pytest.raises(ApiUnauthorized):
        _fetch_publisher_notifications(client=client)


@respx.mock
def test_notification_summary_returns_counts(client: StewardsClient) -> None:
    respx.get(f"{NOTIFICATIONS}/summary").mock(
        return_value=httpx.Response(200, json=load_sample("publisher_notifications_summary"))
    )
    counts = _fetch_publisher_notification_summary(client=client).data

    assert (counts.publishers, counts.never_contacted, counts.alerts) == (3, 1, 2)
    # Every status is counted now, so the five add up to `publishers`.
    statuses = (
        counts.open,
        counts.in_progress,
        counts.resolved,
        counts.closed,
        counts.excluded,
    )
    assert statuses == (2, 0, 0, 1, 0)
    assert sum(count or 0 for count in statuses) == counts.publishers
    assert (counts.responded, counts.awaiting_response, counts.need_help) == (2, 0, 1)


@respx.mock
def test_save_sends_the_evidence_back_untouched(client: StewardsClient) -> None:
    respx.get(NOTIFICATIONS).mock(
        side_effect=[
            httpx.Response(200, json=load_sample("publisher_notifications_page1")),
            httpx.Response(200, json=load_sample("publisher_notifications_page2")),
        ]
    )
    row = _fetch_publisher_notifications(client=client).data[0]
    route = respx.patch(f"{NOTIFICATIONS}/{row.id}").mock(
        return_value=httpx.Response(200, json=load_sample("publisher_notification_row"))
    )
    body = row.to_body().model_copy(update={"status": "in_progress"})

    saved = _update_publisher_notification(body, client=client)

    sent = json.loads(route.calls[0].request.content)
    assert sent["problems"] == row.problems_raw
    assert sent["monitors"] == list(row.monitors)
    assert sent["status"] == "in_progress"
    assert sent["outcomes"] is None  # none stored on this row: sent back as null
    # The reply is read-only: a save sends none of its fields, so it cannot be overwritten.
    assert not [key for key in sent if key.startswith(("jira_", "response_"))]
    assert "acknowledged" not in sent
    assert "fix_by" not in sent
    assert saved.status == "in_progress"
    assert saved.response_status == "need_help"


@respx.mock
def test_save_sends_the_outcomes_and_reads_them_back(client: StewardsClient) -> None:
    payload = load_sample("publisher_notification_row")
    outcomes = [
        {
            "incident_key": "single_feed_stall:feed:f1",
            "monitor_id": "single_feed_stall",
            "resolution": "fixed",
            "recorded_on": "2026-12-14",
            "metrics": [
                {"metric": "failing_feeds_recovered", "before": 1, "after": 0, "value": 1}
            ],
        }
    ]
    stored = {**payload, "data": {**payload["data"], "outcomes": outcomes}}
    route = respx.patch(f"{NOTIFICATIONS}/{payload['data']['id']}").mock(
        return_value=httpx.Response(200, json=stored)
    )
    row = PublisherNotification.model_validate(payload["data"])
    body = row.to_body().model_copy(update={"outcomes": outcomes})

    saved = _update_publisher_notification(body, client=client)

    assert json.loads(route.calls[0].request.content)["outcomes"] == outcomes
    assert saved.outcomes[0].metrics[0].value == 1
    assert saved.outcomes_raw == outcomes


@respx.mock
def test_create_posts_the_whole_body_to_the_list_and_returns_the_stored_row(
    client: StewardsClient,
) -> None:
    route = respx.post(NOTIFICATIONS).mock(
        return_value=httpx.Response(201, json=load_sample("publisher_notification_row"))
    )
    body = PublisherNotificationBody(
        id="pn_dummy-leisure",
        publisher_id="pub_dummy-leisure",
        monitors=("single_feed_stall",),
        status="open",
        date_contacted=date(2026, 10, 13),
        problems=[{"monitor_id": "single_feed_stall", "feed_id": "f1"}],
    )

    created = _create_publisher_notification(body, client=client)

    request = route.calls.last.request
    # The list's own path, with no paging: a POST is not a page read.
    assert "page" not in request.url.params
    sent = json.loads(request.content)
    assert sent["monitors"] == ["single_feed_stall"]
    assert sent["date_contacted"] == "2026-10-13"
    assert sent["problems"] == [{"monitor_id": "single_feed_stall", "feed_id": "f1"}]
    assert created.id == "pn_dummy-leisure"


@respx.mock
def test_create_of_an_existing_id_is_a_conflict(client: StewardsClient) -> None:
    respx.post(NOTIFICATIONS).mock(return_value=httpx.Response(409))
    with pytest.raises(ApiConflict):
        _create_publisher_notification(PublisherNotificationBody(id="pn_x"), client=client)


@respx.mock
def test_create_with_a_malformed_reply_is_a_contract_error(client: StewardsClient) -> None:
    respx.post(NOTIFICATIONS).mock(return_value=httpx.Response(201, json={"data": {}}))
    with pytest.raises(ApiContractError, match="publisher-notifications"):
        _create_publisher_notification(PublisherNotificationBody(id="pn_x"), client=client)


@respx.mock
def test_delete_sends_one_request(client: StewardsClient) -> None:
    route = respx.delete(f"{NOTIFICATIONS}/pn_dummy-leisure").mock(
        return_value=httpx.Response(204)
    )
    _delete_publisher_notification("pn_dummy-leisure", client=client)

    assert route.call_count == 1


@respx.mock
def test_delete_missing_row_is_not_found(client: StewardsClient) -> None:
    respx.delete(f"{NOTIFICATIONS}/pn_gone").mock(return_value=httpx.Response(404))
    with pytest.raises(ApiNotFound):
        _delete_publisher_notification("pn_gone", client=client)


def test_save_clears_the_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    cleared: list[str] = []
    saved_row = PublisherNotificationPage.model_validate(
        load_sample("publisher_notifications_page1")
    ).data[0]
    monkeypatch.setattr(repository, "_update_publisher_notification", lambda body: saved_row)
    monkeypatch.setattr(
        repository, "clear_publisher_notification_cache", lambda: cleared.append("yes")
    )

    repository.update_publisher_notification(PublisherNotificationBody(id=saved_row.id))

    assert cleared == ["yes"]


def test_failed_save_keeps_the_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    cleared: list[str] = []

    def boom(body: PublisherNotificationBody) -> None:
        raise ApiUnavailable("down")

    monkeypatch.setattr(repository, "_update_publisher_notification", boom)
    monkeypatch.setattr(
        repository, "clear_publisher_notification_cache", lambda: cleared.append("yes")
    )

    with pytest.raises(ApiUnavailable):
        repository.update_publisher_notification(PublisherNotificationBody(id="pn_x"))
    assert cleared == []


# --- ecosystem growth ---------------------------------------------------------------------

GROWTH = f"{BASE}/ecosystem/growth"


@respx.mock
def test_ecosystem_growth_returns_every_month(client: StewardsClient) -> None:
    respx.get(GROWTH).mock(
        return_value=httpx.Response(200, json=load_sample("ecosystem_growth"))
    )
    response = _fetch_ecosystem_growth(client)
    assert isinstance(response, EcosystemGrowthResponse)
    assert response.meta.snapshot_date == date(2026, 11, 13)
    assert len(response.data) == 7
    assert [p.in_progress for p in response.data] == [False] * 6 + [True]


@respx.mock
def test_ecosystem_growth_keeps_a_null_figure_as_none(client: StewardsClient) -> None:
    respx.get(GROWTH).mock(
        return_value=httpx.Response(200, json=load_sample("ecosystem_growth"))
    )
    first = _fetch_ecosystem_growth(client).data[0]
    assert first.datasets_added is None
    assert first.datasets_added_list is None
    assert first.datasets_not_ingested_list is None
    assert first.datasets_crawled == 179


@respx.mock
def test_ecosystem_growth_parses_the_dataset_lists(client: StewardsClient) -> None:
    respx.get(GROWTH).mock(
        return_value=httpx.Response(200, json=load_sample("ecosystem_growth"))
    )
    november = _fetch_ecosystem_growth(client).data[-1]
    assert november.datasets_added_list == ()  # reported empty, not null
    assert november.datasets_removed_list == (
        GrowthDataset(
            dataset_url="https://leisuresk.leisurecloud.net/OpenActive/",
            dataset_name="Leisure SK Sessions and Facilities",
            publisher_id="pub_leisure-sk",
            publisher_name="Leisure SK",
        ),
    )
    assert november.datasets_not_ingested_list is not None
    assert len(november.datasets_not_ingested_list) == november.datasets_not_ingested == 6


@respx.mock
def test_ecosystem_growth_without_lists_still_parses(client: StewardsClient) -> None:
    """A deployment that predates the lists sends only the counts."""
    month = {"period_start": "2026-11-01", "period_end": "2026-11-30", "datasets_added": 2}
    meta = load_sample("ecosystem_growth")["meta"] | {"total": 1}
    respx.get(GROWTH).mock(
        return_value=httpx.Response(200, json={"data": [month], "meta": meta})
    )
    only = _fetch_ecosystem_growth(client).data[0]
    assert only.datasets_added == 2
    assert only.datasets_added_list is None
    assert only.datasets_not_ingested is None


@respx.mock
def test_ecosystem_growth_rejects_a_list_entry_without_a_url(client: StewardsClient) -> None:
    payload = load_sample("ecosystem_growth")
    payload["data"][-1]["datasets_removed_list"] = [{"dataset_name": "No URL"}]
    respx.get(GROWTH).mock(return_value=httpx.Response(200, json=payload))
    with pytest.raises(ApiContractError):
        _fetch_ecosystem_growth(client)


@respx.mock
def test_ecosystem_growth_of_no_months_is_empty(client: StewardsClient) -> None:
    meta = load_sample("ecosystem_growth")["meta"] | {"total": 0}
    respx.get(GROWTH).mock(return_value=httpx.Response(200, json={"data": [], "meta": meta}))
    assert _fetch_ecosystem_growth(client).data == ()


@respx.mock
def test_ecosystem_growth_warns_when_the_api_reports_more_months_than_it_sent(
    client: StewardsClient, caplog: pytest.LogCaptureFixture
) -> None:
    payload = load_sample("ecosystem_growth")
    payload["meta"]["total"] = 600
    respx.get(GROWTH).mock(return_value=httpx.Response(200, json=payload))
    assert len(_fetch_ecosystem_growth(client).data) == 7
    assert "Fetched 7 of 600 ecosystem growth periods" in caplog.text


@respx.mock
def test_ecosystem_growth_rejects_a_payload_of_the_wrong_shape(client: StewardsClient) -> None:
    respx.get(GROWTH).mock(return_value=httpx.Response(200, json={"data": [{"month": 1}]}))
    with pytest.raises(ApiContractError):
        _fetch_ecosystem_growth(client)


@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, ApiUnauthorized), (404, ApiNotFound), (500, ApiUnavailable)],
)
@respx.mock
def test_ecosystem_growth_transport_failures_are_typed(
    client: StewardsClient, status: int, expected: type[Exception]
) -> None:
    respx.get(GROWTH).mock(return_value=httpx.Response(status))
    with pytest.raises(expected):
        _fetch_ecosystem_growth(client)


@respx.mock
def test_ecosystem_growth_timeout_is_unavailable(client: StewardsClient) -> None:
    respx.get(GROWTH).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ApiUnavailable):
        _fetch_ecosystem_growth(client)


# --- the analytics summary -----------------------------------------------------------


@respx.mock
def test_the_analytics_summary_returns_a_model(client: StewardsClient) -> None:
    respx.get(ANALYTICS).mock(
        return_value=httpx.Response(200, json=load_sample("analytics_summary"))
    )
    summary = _fetch_analytics_summary(client)
    assert isinstance(summary, AnalyticsSummary)
    assert summary.number_of_facilities == 7708
    assert summary.snapshot_date == date(2026, 11, 25)


@respx.mock
def test_the_analytics_summary_asks_for_no_snapshot(client: StewardsClient) -> None:
    """It is a different surface, with no daily batch to name a day of."""
    route = respx.get(ANALYTICS).mock(
        return_value=httpx.Response(200, json=load_sample("analytics_summary"))
    )
    _fetch_analytics_summary(client)
    assert "as_of" not in route.calls.last.request.url.params


@respx.mock
def test_a_malformed_analytics_summary_is_a_contract_error(client: StewardsClient) -> None:
    respx.get(ANALYTICS).mock(
        return_value=httpx.Response(200, json={"number_of_facilities": "lots"})
    )
    with pytest.raises(ApiContractError, match="/analytics/summary"):
        _fetch_analytics_summary(client)


# --- metric snapshots ----------------------------------------------------------------


def snapshot_payload(rows: list[dict[str, object]], total: int) -> dict[str, object]:
    sample = load_sample("metric_snapshots")
    return {"data": rows, "meta": {**sample["meta"], "total": total}}


@respx.mock
def test_metric_snapshots_return_rows(client: StewardsClient) -> None:
    respx.get(SNAPSHOTS).mock(
        return_value=httpx.Response(200, json=load_sample("metric_snapshots"))
    )
    page = _fetch_metric_snapshots(client)
    assert len(page.data) == 3
    assert page.data[0].field == "feeds"
    assert page.data[-1].value is None


@respx.mock
def test_an_unfiltered_snapshot_read_sends_no_filters_and_no_snapshot_date(
    client: StewardsClient,
) -> None:
    route = respx.get(SNAPSHOTS).mock(
        return_value=httpx.Response(200, json=load_sample("metric_snapshots"))
    )
    _fetch_metric_snapshots(client)

    params = route.calls.last.request.url.params
    assert set(params) == {"page", "page_size"}
    assert "as_of" not in params


@respx.mock
def test_snapshot_filters_reach_the_request(client: StewardsClient) -> None:
    route = respx.get(SNAPSHOTS).mock(
        return_value=httpx.Response(200, json=load_sample("metric_snapshots"))
    )
    _fetch_metric_snapshots(
        client,
        sources=("ecosystem_growth",),
        fields=("datasets_crawled",),
        start=date(2026, 5, 1),
        end=date(2026, 11, 1),
    )

    params = route.calls.last.request.url.params
    assert params["source"] == "ecosystem_growth"
    assert params["field"] == "datasets_crawled"
    assert params["from"] == "2026-05-01"
    assert params["to"] == "2026-11-01"


@respx.mock
def test_a_long_series_is_paged_through(client: StewardsClient) -> None:
    rows = load_sample("metric_snapshots")["data"]
    respx.get(SNAPSHOTS).mock(
        side_effect=[
            httpx.Response(200, json=snapshot_payload(rows[:2], total=3)),
            httpx.Response(200, json=snapshot_payload(rows[2:], total=3)),
        ]
    )
    page = _fetch_metric_snapshots(client)
    assert [row.field for row in page.data] == [
        "feeds",
        "completeness_location_weighted",
        "datasets_crawled",
    ]


@respx.mock
def test_an_empty_series_reads_as_no_rows(client: StewardsClient) -> None:
    respx.get(SNAPSHOTS).mock(
        return_value=httpx.Response(200, json=snapshot_payload([], total=0))
    )
    assert _fetch_metric_snapshots(client).data == ()


@respx.mock
def test_a_malformed_snapshot_list_is_a_contract_error(client: StewardsClient) -> None:
    respx.get(SNAPSHOTS).mock(return_value=httpx.Response(200, json={"data": [{}]}))
    with pytest.raises(ApiContractError, match="metric-snapshots"):
        _fetch_metric_snapshots(client)


# --- capturing a month ---------------------------------------------------------------


def measurement(**overrides: object) -> MetricMeasurement:
    base: dict[str, object] = {
        "period": date(2026, 11, 1),
        "source": "summary",
        "field": "feeds",
        "value": 446,
    }
    return MetricMeasurement.model_validate(base | overrides)


@respx.mock
def test_a_capture_posts_a_flat_array_and_returns_what_was_stored(
    client: StewardsClient,
) -> None:
    route = respx.post(SNAPSHOTS).mock(
        return_value=httpx.Response(201, json=load_sample("metric_snapshots"))
    )
    stored = _capture_metrics([measurement(), measurement(field="datasets")], client=client)

    sent = json.loads(route.calls.last.request.content)
    assert [row["field"] for row in sent] == ["feeds", "datasets"]
    assert sent[0]["period"] == "2026-11-01"
    # A capture is not a page read, so it carries no paging.
    assert "page" not in route.calls.last.request.url.params
    assert stored[0].captured_at is not None


@respx.mock
def test_a_capture_keeps_a_null_value_rather_than_dropping_it(
    client: StewardsClient,
) -> None:
    """Null means the batch did not compute the figure. Dropping it would make the store
    silently miss a field rather than record that it was not available."""
    route = respx.post(SNAPSHOTS).mock(
        return_value=httpx.Response(201, json=load_sample("metric_snapshots"))
    )
    _capture_metrics([measurement(value=None)], client=client)

    sent = json.loads(route.calls.last.request.content)
    assert sent[0]["value"] is None


@respx.mock
def test_an_already_captured_measurement_is_a_conflict_that_names_itself(
    client: StewardsClient,
) -> None:
    body = {
        "message": "These measurements have already been captured. Nothing was written.",
        "measurements": ["2026-11-01|summary|feeds"],
    }
    respx.post(SNAPSHOTS).mock(return_value=httpx.Response(409, json=body))

    with pytest.raises(ApiConflict) as caught:
        _capture_metrics([measurement()], client=client)
    assert caught.value.detail == body


@respx.mock
def test_a_malformed_capture_reply_is_a_contract_error(client: StewardsClient) -> None:
    respx.post(SNAPSHOTS).mock(return_value=httpx.Response(201, json={"data": [{}]}))
    with pytest.raises(ApiContractError, match="metric-snapshots"):
        _capture_metrics([measurement()], client=client)


@respx.mock
def test_ecosystem_growth_can_ask_for_more_months(client: StewardsClient) -> None:
    route = respx.get(f"{BASE}/ecosystem/growth").mock(
        return_value=httpx.Response(200, json=load_sample("ecosystem_growth"))
    )
    _fetch_ecosystem_growth(client, months=60)
    assert route.calls.last.request.url.params["months"] == "60"
