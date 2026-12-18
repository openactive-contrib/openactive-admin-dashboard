"""Renders of the components a page cannot reach from AppTest alone.

Row selection, error states and the login screen are all real UI states that no unit test
can exercise, so they are driven here through `AppTest.from_function`.
"""

from __future__ import annotations

from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from fixture_loader import load_sample
from stewards.api.errors import (
    ApiContractError,
    ApiError,
    ApiNotFound,
    ApiUnauthorized,
    ApiUnavailable,
)
from stewards.api.models import (
    Meta,
    SchemaComplianceSnapshot,
    Summary,
    SummaryResponse,
)
from stewards.monitors.view_mode import STATE_KEY, ViewMode, chosen

SNAPSHOT = date(2026, 8, 21)


def run(script, *args: object, view: str | None = ViewMode.FULL.value) -> AppTest:
    """Run a component as a one-off Streamlit script.

    `from_function` re-executes the function's own source, so its body must import what it
    needs and its signature annotations must be strings.

    Full by default: these tests assert on tables, and the app's own default is Summary,
    which draws none. Pass `view=None` to let the switch itself decide, as the sidebar
    tests do.
    """
    app = AppTest.from_function(script, args=args, default_timeout=30)
    if view is not None:
        app.session_state[STATE_KEY] = view
    app.run()
    assert not app.exception, [e.value for e in app.exception]
    return app


# --- the draft-email popover ------------------------------------------------------------


def _email_script() -> None:
    from fixture_loader import load_sample
    from stewards.api.models import IncidentPage
    from stewards.components.email_draft import render_email_draft
    from stewards.monitors.registry import get_monitor

    page = IncidentPage.model_validate(load_sample("single_feed_stall_incidents"))
    render_email_draft(get_monitor("single_feed_stall"), page.data[0], page.meta.snapshot_date)


def test_email_popover_renders_a_copyable_draft() -> None:
    app = run(_email_script)
    assert app.code
    body = app.code[0].value
    assert "Freedom Leisure" in body
    assert "22 days" in body


def _editable_draft_script(draft: str) -> None:
    from stewards.components.email_draft import render_editable_draft

    render_editable_draft(draft, key="notification-draft-test")


def test_editable_draft_shows_the_draft_in_a_text_box() -> None:
    app = run(_editable_draft_script, "Hello Dummy Leisure team,")
    assert app.text_area[0].value == "Hello Dummy Leisure team,"


def test_editable_draft_keeps_the_stewards_edits() -> None:
    app = run(_editable_draft_script, "Hello Dummy Leisure team,")
    app.text_area[0].input("Hi Sam,").run()
    assert app.text_area[0].value == "Hi Sam,"


def test_an_empty_draft_says_why_instead_of_an_empty_box() -> None:
    app = run(_editable_draft_script, "")
    assert not app.text_area
    assert "No email to draft" in app.info[0].value


# --- error states -----------------------------------------------------------------------


def _error_script(exc: object) -> None:
    from stewards.api.errors import ApiError
    from stewards.components.errors import guarded, render_api_error

    assert isinstance(exc, ApiError)
    render_api_error(exc)

    def failing() -> None:
        raise exc

    assert guarded(failing) is None


@pytest.mark.parametrize(
    ("exc", "fragment"),
    [
        (ApiUnauthorized("token expired"), "rejected this deployment's credentials"),
        (ApiUnavailable("timed out"), "unavailable"),
        (ApiNotFound("no endpoint"), "no data for this view yet"),
        (ApiContractError("bad shape"), "unexpected shape"),
        (ApiError("something else"), "could not be read"),
    ],
)
def test_each_failure_type_gets_its_own_message(exc: ApiError, fragment: str) -> None:
    app = run(_error_script, exc)
    assert any(fragment in error.value for error in app.error)


def _guarded_success_script() -> None:
    from stewards.components.errors import guarded

    assert guarded(lambda: 42) == 42


def test_guarded_returns_the_value_when_the_read_succeeds() -> None:
    run(_guarded_success_script)


def _monitor_page_error_script() -> None:
    import streamlit as st

    from stewards.api import repository
    from stewards.api.errors import ApiUnavailable
    from stewards.components.monitor_page import render_monitor_page
    from stewards.monitors.registry import get_monitor

    def boom(*_args: object, **_kwargs: object) -> None:
        raise ApiUnavailable("the API is down")

    st.cache_data.clear()
    original = repository.fetch_incidents
    repository.fetch_incidents = boom  # type: ignore[assignment]
    try:
        render_monitor_page(get_monitor("single_feed_stall"))
    finally:
        repository.fetch_incidents = original
        st.cache_data.clear()


def test_a_monitor_page_reports_the_failure_instead_of_an_empty_table() -> None:
    app = run(_monitor_page_error_script)
    assert any("unavailable" in error.value for error in app.error)
    assert not app.dataframe
    assert any("Single-feed stalls" in m.value for m in app.markdown)


def _overview_error_script() -> None:
    import streamlit as st

    from stewards.api import repository
    from stewards.api.errors import ApiContractError
    from stewards.components.overview_page import render_overview_page

    def boom(*_args: object, **_kwargs: object) -> None:
        raise ApiContractError("unexpected shape")

    st.cache_data.clear()
    original = repository.fetch_summary
    repository.fetch_summary = boom  # type: ignore[assignment]
    try:
        render_overview_page()
    finally:
        repository.fetch_summary = original
        st.cache_data.clear()


def test_the_overview_reports_a_contract_mismatch() -> None:
    app = run(_overview_error_script)
    assert any("unexpected shape" in error.value for error in app.error)


# --- the overview's fleet KPIs ----------------------------------------------------------


def _unknown_fleet_size_script() -> None:
    from stewards.api.models import PublisherNotificationSummary, Summary
    from stewards.components.overview_page import render_fleet_kpis

    render_fleet_kpis(Summary(), PublisherNotificationSummary())


def test_a_summary_with_no_figures_renders_three_em_dash_kpis() -> None:
    app = run(_unknown_fleet_size_script)
    markdown = [m.value for m in app.markdown]
    assert markdown.count("—") == 3
    assert "PUBLISHERS WITH ISSUES" not in markdown


def _partial_summary_script(response: object) -> None:
    from stewards.api.models import PublisherNotificationSummary, SummaryResponse
    from stewards.components.overview_page import render_fleet_kpis

    assert isinstance(response, SummaryResponse)
    render_fleet_kpis(response.data, PublisherNotificationSummary())


def test_counts_the_api_does_not_report_render_as_unknown(payload) -> None:
    """A null count must not read as an all-clear zero, or as a contract error."""
    response = SummaryResponse.model_validate(payload("admin_summary_partial"))
    app = run(_partial_summary_script, response)
    markdown = " ".join(m.value for m in app.markdown)

    assert "179" in markdown
    assert "—" in markdown
    assert not app.success
    assert not app.warning
    assert not app.info  # the "does not report" banner is gone


def _notification_kpis_script(response: object) -> None:
    from stewards.api.models import PublisherNotificationSummary, SummaryResponse
    from stewards.components.overview_page import render_fleet_kpis

    assert isinstance(response, SummaryResponse)
    render_fleet_kpis(response.data, PublisherNotificationSummary(open=12, alerts=5))


def test_open_and_past_threshold_kpis_read_the_notification_list(payload) -> None:
    """The /summary nulls for these two figures are ignored; the list's counts are shown."""
    response = SummaryResponse.model_validate(payload("admin_summary_partial"))
    app = run(_notification_kpis_script, response)
    markdown = " ".join(m.value for m in app.markdown)

    assert "12" in markdown
    assert "5" in markdown
    assert "open rows on the notification list · updates straight away" in markdown
    assert "rows needing attention · updates straight away" in markdown


def _notification_failure_script() -> None:
    from unittest.mock import patch

    from stewards.api import repository
    from stewards.api.errors import ApiUnavailable
    from stewards.components.overview_page import notification_counts

    with patch.object(
        repository, "fetch_publisher_notification_summary", side_effect=ApiUnavailable("down")
    ):
        counts = notification_counts()
    assert counts.open is None
    assert counts.alerts is None


def test_a_failing_notification_list_costs_only_its_two_figures() -> None:
    run(_notification_failure_script)


# --- the layout header ------------------------------------------------------------------


def _header_script() -> None:
    from stewards.api.models import Meta
    from stewards.components import layout

    meta = Meta(snapshot_date="2026-08-21", generated_at="2026-08-21T06:12:04Z")
    layout.render_header("Overview", "Health of the publisher fleet", meta)
    layout.render_footer("view_monitor_overview", note="Nothing is sent from here.")


def test_the_header_renders_no_download_button() -> None:
    """CSV export was removed from the header; provenance is all that sits on the right."""
    app = run(_header_script)
    assert not app.get("download_button")
    markdown = " ".join(m.value for m in app.markdown)
    assert "Snapshot `2026-08-21 06:00`" in markdown
    assert "BigQuery · daily batch" in markdown


def _stored_source_header_script() -> None:
    from stewards.api.models import Meta
    from stewards.components import layout

    meta = Meta(snapshot_date="2026-10-13", generated_at="2026-10-13T09:30:00Z")
    layout.render_header(
        "Publishers",
        "Publisher notification list",
        meta,
        source="Stored work list · updated as you save",
    )


def test_the_header_names_a_stored_source_instead_of_the_daily_batch() -> None:
    app = run(_stored_source_header_script)
    markdown = " ".join(m.value for m in app.markdown)
    assert "Stored work list · updated as you save" in markdown
    assert "daily batch" not in markdown


# --- the empty trend chart --------------------------------------------------------------


def _empty_trend_script() -> None:
    from stewards.components.trend_chart import render_trend
    from stewards.monitors.registry import get_monitor

    render_trend(get_monitor("feed_ingestion_error"), [])


def test_an_empty_trend_says_so_instead_of_charting_nothing() -> None:
    app = run(_empty_trend_script)
    assert any("No trend history" in c.value for c in app.caption)


# --- the auth gate ----------------------------------------------------------------------


def _login_screen_script() -> None:
    from stewards.auth.google import (
        render_denied,
        render_identity_footer,
        render_login_screen,
    )

    render_login_screen("theodi.org")
    render_denied("theodi.org")
    render_identity_footer(None)  # a dev-bypass session has no identity block at all
    render_identity_footer("huseyin.kir@theodi.org")


def test_the_login_screen_names_the_workspace_and_never_shows_a_full_address() -> None:
    app = run(_login_screen_script)
    assert any("Continue with Google" in b.label for b in app.button)
    assert any("theodi.org" in e.value for e in app.error)
    body = " ".join(m.value for m in app.markdown)
    assert "SIGN IN" in body
    assert "Continue with your work account" in body
    assert "**theodi.org** Google Workspace" in body
    assert "never sees or stores your password" in body
    captions = " ".join(c.value for c in app.caption)
    assert "h…@theodi.org" in captions
    assert "huseyin.kir@theodi.org" not in captions


def _disabled_auth_script() -> None:
    from stewards.auth.google import require_login
    from stewards.config import Settings

    settings = Settings(api_base_url="https://api.test", env="dev", disable_auth=True)
    assert require_login(settings) is None


def test_disabled_auth_warns_loudly_on_every_run() -> None:
    app = run(_disabled_auth_script)
    assert any("Authentication is disabled" in w.value for w in app.warning)


# --- navigation -------------------------------------------------------------------------


def _navigation_script() -> None:
    from stewards.components import nav
    from stewards.monitors.registry import MONITOR_REGISTRY

    nav.build_navigation()
    assert nav.page_for("overview") is not None
    assert nav.page_for("publisher_notifications") is not None
    assert nav.page_for("ecosystem_growth") is not None
    assert nav.page_for("no_such_monitor") is None
    for monitor in MONITOR_REGISTRY:
        page = nav.page_for(monitor.id)
        assert page is not None
        assert str(page._page).endswith(monitor.page.removeprefix("views/"))
    nav.switch_to("no_such_monitor")  # a missing key must be a no-op


def _url_path_script() -> None:
    from stewards.components import nav

    nav.build_navigation()
    # Streamlit strips the numeric ordering prefix, so these are the real deep links.
    expected = {
        "overview": "",
        "publisher_notifications": "publisher_notifications",
        "ecosystem_growth": "ecosystem_growth",
        # Both checks live in the same section, so both resolve to its page.
        "single_feed_stall": "data_arriving",
        "feed_ingestion_error": "data_arriving",
    }
    actual = {key: nav.page_for(key).url_path for key in expected}
    assert actual == expected, actual


def test_navigation_builds_a_page_per_registry_entry_with_count_badges() -> None:
    run(_navigation_script)


def test_the_page_url_paths_drop_the_numeric_prefix() -> None:
    """The nav filenames are ordered `10_data_arriving.py`; the route is `/data_arriving`,
    and every check in that section resolves to it."""
    run(_url_path_script)


def _sidebar_script() -> None:
    from stewards.components import nav
    from stewards.monitors.overview import NavBadge
    from stewards.monitors.thresholds import Tone

    nav.build_navigation()
    nav.render_sidebar(
        {
            "publisher_notifications": NavBadge("10", Tone.RED),
            "single_feed_stall": NavBadge("23", Tone.RED),
            "feed_ingestion_error": NavBadge("9", Tone.AMBER),
        }
    )
    # The section pages read the same counts back, to put on their switches.
    assert nav.badges()["single_feed_stall"].text == "23"
    assert nav.view() is not None


def _amber_sidebar_script() -> None:
    from stewards.components import nav
    from stewards.monitors.overview import NavBadge
    from stewards.monitors.thresholds import Tone

    nav.build_navigation()
    nav.render_sidebar({"feed_ingestion_error": NavBadge("9", Tone.AMBER)})


def test_a_section_with_only_warnings_shows_an_amber_dot() -> None:
    app = run(_amber_sidebar_script)
    dots = [m.value for m in app.markdown if m.value.endswith("[●]")]
    assert dots == [":orange[●]"]


def test_the_sidebar_offers_both_views_and_opens_on_summary() -> None:
    app = run(_sidebar_script, view=None)
    switch = app.sidebar.segmented_control[0]
    assert list(switch.options) == ["Summary", "Full"]
    assert switch.value == "Summary"


def test_choosing_full_is_what_the_pages_read_back() -> None:
    """The switch owns the choice; `nav.view` is how a page asks what it was."""
    app = run(_sidebar_script, view=None)
    app.sidebar.segmented_control[0].set_value("Full").run()
    assert app.session_state[STATE_KEY] == "Full"


def test_a_page_with_no_sidebar_yet_gets_the_default() -> None:
    """A page renderer called on its own — as the page smoke tests do — has no switch."""
    assert chosen(None) is ViewMode.SUMMARY


def test_the_sidebar_shows_an_icon_per_row_and_a_dot_where_attention_is_needed() -> None:
    app = run(_sidebar_script)
    captions = [c.value for c in app.caption]
    for section in ("OVERVIEW", "ECOSYSTEM", "MONITORS", "REFERENCE"):
        assert section in captions
    # Ecosystem sits between the overview and the monitor sections.
    assert captions.index("OVERVIEW") < captions.index("ECOSYSTEM") < captions.index("MONITORS")

    links = {link.label: link for link in app.get("page_link")}
    assert "Is data arriving?" in links
    assert links["Monitor overview"].proto.icon == ":material/dashboard:"
    assert links["Is data arriving?"].proto.icon == ":material/cloud_download:"

    # A dot, never a number: one number over several checks could only be a total.
    dots = [m.value for m in app.markdown if m.value.endswith("[●]")]
    # The notification list, and "Is data arriving?" — red there because one of its three
    # checks is red, which beats the amber one beside it.
    assert dots == [":red[●]", ":red[●]"]
    assert "-badge[" not in " ".join(m.value for m in app.markdown)


def test_no_sidebar_row_opens_a_new_tab() -> None:
    """Every row is an in-app page now. The runbooks link moved onto the Documentation
    page, where `test_the_documentation_page_links_out_to_the_runbooks` covers it."""
    app = run(_sidebar_script)
    assert not any(link.proto.external for link in app.get("page_link"))


def _sidebar_without_badges_script() -> None:
    from stewards.components import nav

    nav.build_navigation()
    nav.render_sidebar({})
    assert nav.page_for("single_feed_stall") is not None


def test_the_sidebar_still_renders_when_the_summary_is_unavailable() -> None:
    app = run(_sidebar_without_badges_script)
    # AppTest exposes no page_link accessor, so the section headings stand in for "the
    # sidebar still rendered" — the point of the test is the absent pills.
    assert "OVERVIEW" in [c.value for c in app.caption]
    # No dot anywhere when the summary supplied no counts.
    assert not [m.value for m in app.markdown if m.value.endswith("[●]")]


def test_meta_and_summary_models_are_importable_here() -> None:
    """Guards the imports this module shares with the scripts above."""
    assert (
        Meta(snapshot_date=SNAPSHOT, generated_at="2026-08-21T06:12:04Z").snapshot_date
        == SNAPSHOT
    )
    assert Summary().monitors == ()
    assert load_sample("summary")["data"]["publishers_monitored"] == 170


def _gate_before_login_script() -> None:
    from stewards.auth.google import require_login
    from stewards.config import Settings

    require_login(Settings(api_base_url="https://api.test"))
    raise AssertionError("the gate must stop the script before this line")


def test_the_gate_renders_the_login_screen_when_nobody_is_signed_in() -> None:
    """Regression: with the gate on, `st.user` carries no usable identity keys yet."""
    app = run(_gate_before_login_script)
    assert any("Continue with Google" in b.label for b in app.button)


# --- a monitor page whose trend endpoint is not live ---------------------------------------


def _monitor_page_missing_trend_script() -> None:
    import streamlit as st

    from stewards.api import repository
    from stewards.api.errors import ApiNotFound
    from stewards.components.monitor_page import render_monitor_page
    from stewards.monitors.registry import get_monitor

    def missing(*_args: object, **_kwargs: object) -> None:
        raise ApiNotFound("no trend endpoint here")

    st.cache_data.clear()
    original = repository._fetch_trend
    repository._fetch_trend = missing  # type: ignore[assignment]
    try:
        render_monitor_page(get_monitor("single_feed_stall"))
    finally:
        repository._fetch_trend = original
        st.cache_data.clear()


def test_a_monitor_page_survives_a_trend_endpoint_that_is_not_live() -> None:
    """The regression this guards: the trend read used to share the incidents' try block,
    so a 404 on the chart took the KPIs, filters and table down with it — on a page whose
    incidents had loaded perfectly well."""
    app = run(_monitor_page_missing_trend_script)
    assert not app.error
    # The page is whole: header with its snapshot, three KPIs, the filters, the table.
    assert len(app.dataframe) == 1
    assert len(app.dataframe[0].value) == 23
    assert len(app.text_input) == 1
    assert any("Snapshot" in m.value for m in app.markdown)
    # Only the chart is missing, and the page says so rather than showing an empty axis.
    assert not app.get("vega_lite_chart")
    assert any("No trend history" in caption.value for caption in app.caption)


def _orphan_page_script() -> None:
    from stewards.components.monitor_page import render_monitor_page
    from stewards.monitors.registry import get_monitor

    render_monitor_page(get_monitor("dataset_orphaned_children"))


def test_a_gauge_monitor_shows_its_benchmark_where_the_trend_chart_would_be() -> None:
    """Its trend endpoint 404s in this deployment — see tests/smoke/conftest.py."""
    app = run(_orphan_page_script)
    text = " ".join(
        [
            *(c.value for c in app.caption),
            *(m.value for m in app.markdown),
            *(h.value for h in app.subheader),
        ]
    )
    assert "benchmark of 785,000" in text
    assert "no trend to judge" in text
    # The meter is drawn, unlike the empty trend chart it stands in for.
    assert len(app.get("vega_lite_chart")) == 1


def test_the_orphan_page_leads_with_the_orphan_count_not_the_dataset_count() -> None:
    app = run(_orphan_page_script)
    text = " ".join(m.value for m in app.markdown)
    # The quantity, matching the summary card, not the seven datasets carrying it.
    assert "590,056" in text
    assert "orphaned children" in text.lower()
    assert "PUBLISHERS AFFECTED" in text


def test_selecting_an_orphan_row_offers_the_email_draft_and_the_missing_parents() -> None:
    app = run(_orphan_page_script)
    frame = app.dataframe[0].value
    assert list(frame.columns)[:3] == ["Publisher", "Dataset", "Child type"]
    # Two rows for a dataset the batch broke down by both child types.
    assert list(frame["Publisher"]).count("Played") == 2


# --- the missing-parents table a selected row opens ---------------------------------------


def _row_detail_script(monitor_id: str, fixture: str) -> None:
    from fixture_loader import load_sample
    from stewards.api.models import IncidentPage
    from stewards.components.monitor_page import render_row_detail
    from stewards.monitors.registry import get_monitor

    page = IncidentPage.model_validate(load_sample(fixture))
    render_row_detail(get_monitor(monitor_id), page.data[0])


def test_the_missing_parents_table_names_the_parents_and_their_children() -> None:
    app = run(
        _row_detail_script, "dataset_orphaned_children", "dataset_orphaned_children_incidents"
    )
    frame = app.dataframe[0].value
    assert list(frame.columns) == ["Missing parent id", "Children affected"]
    assert len(frame) == 3
    # Worst first, as the API reports them.
    assert list(frame["Children affected"]) == sorted(frame["Children affected"], reverse=True)
    assert all("facility-uses" in value for value in frame["Missing parent id"])
    # The caption states the true total, not merely how many rows it could show.
    assert any("59 it counted" in caption.value for caption in app.caption)


def test_the_frozen_feeds_table_lists_every_feed_and_when_it_last_published() -> None:
    """The same renderer, a different monitor, no component change — that is the point."""
    app = run(_row_detail_script, "dataset_stall", "dataset_stall_incidents")
    frame = app.dataframe[0].value
    assert list(frame.columns) == ["Feed", "Last published", "Days silent", "Feed id"]
    assert list(frame["Feed"]) == ["slots", "facility-uses"]
    # A feed that never published inside the window has no date and no silence to count.
    assert list(frame["Last published"]) == ["2026-09-01", "—"]
    assert list(frame["Days silent"]) == ["9d", "—"]


def _row_detail_absent_script() -> None:
    import streamlit as st

    from stewards.api.models import Incident
    from stewards.components.monitor_page import render_row_detail
    from stewards.monitors.registry import get_monitor

    incident = Incident.model_validate(
        {
            "monitor_id": "dataset_orphaned_children",
            "publisher_id": "pub_x",
            "publisher_name": "Publisher X",
            "past_threshold": False,
            "status": "open",
            "detail": {"missing_parents": [], "feeds": []},
        }
    )
    # An empty list, and a monitor that declares no row detail at all.
    render_row_detail(get_monitor("dataset_orphaned_children"), incident)
    render_row_detail(get_monitor("dataset_stall"), incident)
    render_row_detail(get_monitor("single_feed_stall"), incident)
    st.write("done")


def test_a_row_with_nothing_to_show_renders_no_table_at_all() -> None:
    """And neither does a monitor that declares no row detail — no id branching anywhere."""
    app = run(_row_detail_absent_script)
    assert not app.dataframe
    assert not app.expander


def _benchmark_unreported_script() -> None:
    from stewards.components.trend_chart import render_figure
    from stewards.monitors.registry import get_monitor

    render_figure(get_monitor("dataset_orphaned_children"), (), None)


def test_a_benchmark_with_no_figure_says_so_rather_than_drawing_an_empty_meter() -> None:
    app = run(_benchmark_unreported_script)
    assert not app.get("vega_lite_chart")
    assert any("does not report a figure" in caption.value for caption in app.caption)


def _selected_row_script() -> None:
    import streamlit as st

    from stewards.components import monitor_page
    from stewards.components.monitor_page import render_monitor_page
    from stewards.monitors.registry import get_monitor

    def first_row(*_args: object, **_kwargs: object) -> int:
        """Stand in for the click AppTest cannot make on an `st.dataframe`."""
        return 0

    st.cache_data.clear()
    original = monitor_page.render_monitor_table
    monitor_page.render_monitor_table = first_row  # type: ignore[assignment]
    try:
        render_monitor_page(get_monitor("dataset_orphaned_children"))
    finally:
        monitor_page.render_monitor_table = original
        st.cache_data.clear()


def test_a_selected_row_opens_its_email_draft_and_its_missing_parents() -> None:
    """The whole point of selecting a row: who to write to, and what to tell them."""
    app = run(_selected_row_script)
    draft = " ".join(code.value for code in app.code)
    assert "Subject: OpenActive data check" in draft
    assert "orphaned children" in draft
    # The worst dataset sorts first, so that is the row the draft is for.
    assert "Loughborough University" in draft
    assert "432,823 items" in draft
    # And its missing parents, in their own table.
    frame = app.dataframe[0].value
    assert list(frame.columns) == ["Missing parent id", "Children affected"]
    assert len(frame) == 3


# --- the quality page ---------------------------------------------------------------------


def _quality_page_error_script() -> None:
    import streamlit as st

    from stewards.api import repository
    from stewards.api.errors import ApiNotFound
    from stewards.components.quality_page import render_quality_page
    from stewards.monitors.registry import get_monitor

    def boom(*_args: object, **_kwargs: object) -> None:
        raise ApiNotFound("no endpoint")

    st.cache_data.clear()
    original = repository.fetch_quality
    repository.fetch_quality = boom  # type: ignore[assignment]
    try:
        render_quality_page(get_monitor("feed_quality"))
    finally:
        repository.fetch_quality = original
        st.cache_data.clear()


def test_a_quality_page_whose_endpoint_is_not_live_says_so_and_shows_no_snapshot() -> None:
    app = run(_quality_page_error_script)
    assert any("no data for this view yet" in error.value for error in app.error)
    assert not app.dataframe
    assert not any("Snapshot" in m.value for m in app.markdown)


def _quality_row_detail_script() -> None:
    from fixture_loader import load_sample
    from stewards.api.models import FeedQualityResponse
    from stewards.components.quality_page import render_row_detail
    from stewards.monitors import quality
    from stewards.monitors.registry import get_monitor

    payload = FeedQualityResponse.model_validate(load_sample("feed_quality_quality"))
    rows = quality.build_rows(payload.data)
    flagged = next(row for row in rows if row.issue_count and row.missing_required_fields)
    render_row_detail(get_monitor("feed_quality"), flagged)


def test_selecting_a_flagged_feed_shows_its_issues_and_its_field_coverage() -> None:
    app = run(_quality_row_detail_script)
    markdown = " ".join(m.value for m in app.markdown)
    assert "Error" in markdown or "Warning" in markdown
    assert "Missing required fields" in markdown
    assert list(app.dataframe[0].value.columns) == ["Field", "Coverage"]


def _quality_clean_row_script() -> None:
    from stewards.api.models import FeedQualityFeed
    from stewards.components.quality_page import render_row_detail
    from stewards.monitors import quality
    from stewards.monitors.registry import get_monitor

    clean = FeedQualityFeed.model_validate(
        {
            "feed_id": "clean",
            "feed_url": "https://example.test/api/feeds/slots",
            "publisher_name": "Example",
            "dataset_name": "Example Sessions",
            "status": "OK",
            "completeness": {},
        }
    )
    render_row_detail(get_monitor("feed_quality"), quality.build_rows((clean,))[0])


def test_a_clean_feed_with_no_coverage_figures_renders_a_caption_not_a_table() -> None:
    app = run(_quality_clean_row_script)
    assert any("No errors or warnings" in m.value for m in app.markdown)
    assert not app.dataframe
    assert any("reports no field completeness" in c.value for c in app.caption)


def _quality_charts_without_figures_script() -> None:
    from stewards.api.models import FeedQualitySummary
    from stewards.components.quality_page import render_summary_charts
    from stewards.monitors.registry import get_monitor

    render_summary_charts(get_monitor("feed_quality"), FeedQualitySummary())


def test_a_snapshot_with_no_summary_block_captions_each_chart_instead_of_drawing_one() -> None:
    app = run(_quality_charts_without_figures_script)
    assert not app.get("vega_lite_chart")
    assert sum("does not report the figures" in c.value for c in app.caption) == 4


def _unreported_facts_script() -> None:
    from stewards.api.models import FeedQualitySummary
    from stewards.components.overview_page import render_facts, tile_chart
    from stewards.monitors.overview import Tile
    from stewards.monitors.quality import tile_card
    from stewards.monitors.registry import get_monitor
    from stewards.monitors.thresholds import Tone

    monitor = get_monitor("feed_quality")
    card = tile_card(FeedQualitySummary())
    tile = Tile(
        monitor=monitor,
        count=None,
        past_threshold_count=None,
        health=card.health,
        state=Tone.GREY,
        state_label=card.health.label,
        note=card.note,
        sparkline=(),
        card=card,
    )
    render_facts(tile)
    # A facts card draws no chart even where its figures did not load.
    assert tile_chart(tile) is None


def test_a_card_whose_figures_were_not_reported_renders_them_without_a_tone() -> None:
    app = run(_unreported_facts_script)
    markdown = " ".join(m.value for m in app.markdown)
    assert "Errors" in markdown
    assert "—" in markdown
    assert "red[" not in markdown


# --- the coverage page ---------------------------------------------------------------------


def _coverage_page_error_script() -> None:
    import streamlit as st

    from stewards.api import repository
    from stewards.api.errors import ApiNotFound
    from stewards.components.coverage_page import render_coverage_page
    from stewards.monitors.registry import get_monitor

    def boom(*_args: object, **_kwargs: object) -> None:
        raise ApiNotFound("no endpoint")

    st.cache_data.clear()
    original = repository.fetch_coverage
    repository.fetch_coverage = boom  # type: ignore[assignment]
    try:
        render_coverage_page(get_monitor("active_places_coverage"))
    finally:
        repository.fetch_coverage = original
        st.cache_data.clear()


def test_a_coverage_page_whose_endpoint_is_not_live_says_so_and_shows_no_snapshot() -> None:
    app = run(_coverage_page_error_script)
    assert any("no data for this view yet" in error.value for error in app.error)
    assert not app.dataframe
    assert not any("Snapshot" in m.value for m in app.markdown)


def _coverage_rows_missing_script() -> None:
    import streamlit as st

    from fixture_loader import load_sample
    from stewards.api import repository
    from stewards.api.errors import ApiNotFound
    from stewards.api.models import CoverageResponse
    from stewards.components.coverage_page import render_coverage_page
    from stewards.monitors.registry import get_monitor

    def snapshot(*_args: object, **_kwargs: object) -> CoverageResponse:
        return CoverageResponse.model_validate(load_sample("active_places_coverage_coverage"))

    def boom(*_args: object, **_kwargs: object) -> None:
        raise ApiNotFound("no rows endpoint")

    st.cache_data.clear()
    coverage_read = repository.fetch_coverage
    mappings_read = repository.fetch_site_mappings
    repository.fetch_coverage = snapshot  # type: ignore[assignment]
    repository.fetch_site_mappings = boom  # type: ignore[assignment]
    # As though the steward had already asked for the pairs.
    st.session_state["pairs_loaded_active_places_coverage"] = True
    try:
        render_coverage_page(get_monitor("active_places_coverage"))
    finally:
        repository.fetch_coverage = coverage_read
        repository.fetch_site_mappings = mappings_read
        st.cache_data.clear()


def test_a_rows_endpoint_that_is_not_live_costs_the_table_and_not_the_figures() -> None:
    """The pairs are a second endpoint. One that is missing must leave the figures and the
    chart standing, the way a missing trend leaves a monitor page its incidents."""
    app = run(_coverage_rows_missing_script)
    text = " ".join(m.value for m in app.markdown)
    assert any("no data for this view yet" in error.value for error in app.error)
    assert "26.4%" in text
    assert any("Snapshot" in m.value for m in app.markdown)
    assert len(app.get("vega_lite_chart")) == 2
    assert not app.dataframe


def _coverage_no_region_script() -> None:
    from stewards.api.models import CoverageHeadline, CoverageSnapshot
    from stewards.components.coverage_page import render_summary_chart
    from stewards.monitors.registry import get_monitor

    render_summary_chart(
        get_monitor("active_places_coverage"),
        CoverageSnapshot(headline=CoverageHeadline(coverage_pct=26.4)),
    )


def test_a_snapshot_with_no_regional_breakdown_says_so_rather_than_drawing_an_empty_axis() -> (
    None
):
    app = run(_coverage_no_region_script)
    assert not app.get("vega_lite_chart")
    assert any("does not report a regional breakdown" in c.value for c in app.caption)


def _coverage_row_detail_script() -> None:
    from fixture_loader import load_sample
    from stewards.api.models import SiteMappingPage
    from stewards.components.coverage_page import render_row_detail
    from stewards.monitors import coverage

    payload = SiteMappingPage.model_validate(load_sample("active_places_coverage_mappings"))
    rows = coverage.build_rows(payload.data)
    named = next(row for row in rows if row.name_similarity_percent is not None)
    render_row_detail(named)


def test_selecting_a_pair_shows_the_openactive_side_and_the_matching_evidence() -> None:
    app = run(_coverage_row_detail_script)
    markdown = " ".join(m.value for m in app.markdown)
    assert "Matched by" in markdown
    assert "Name similarity" in markdown
    assert "Publishers" in markdown
    assert "https://" in markdown or "http://" in markdown


def _coverage_table_selection_script() -> None:
    """`AppTest` cannot click a dataframe row, so the selection is the one thing stubbed:
    everything below it — sorting, the frame, the panel — is the real code path."""
    from fixture_loader import load_sample
    from stewards.api.models import SiteMappingPage
    from stewards.components import coverage_page
    from stewards.monitors import coverage
    from stewards.monitors.registry import get_monitor

    payload = SiteMappingPage.model_validate(load_sample("active_places_coverage_mappings"))
    original = coverage_page.render_table

    def first_row(*args: object, **kwargs: object) -> int:
        original(*args, **kwargs)  # type: ignore[arg-type]
        return 0

    coverage_page.render_table = first_row  # type: ignore[assignment]
    try:
        coverage_page.render_table_section(
            get_monitor("active_places_coverage"), coverage.build_rows(payload.data)
        )
    finally:
        coverage_page.render_table = original


def test_selecting_a_row_in_the_pairs_table_opens_that_pair() -> None:
    app = run(_coverage_table_selection_script)
    markdown = " ".join(m.value for m in app.markdown)
    assert "Matched by" in markdown


# --- the schema compliance page --------------------------------------------------------------


def _schema_compliance_snapshot(with_properties: bool = True) -> SchemaComplianceSnapshot:
    """The joined snapshot the compliance page reads, built from the two sample payloads."""
    from fixture_loader import load_sample
    from stewards.api.models import CustomPropertyResponse, FeedQualityResponse

    custom = None
    if with_properties:
        custom = CustomPropertyResponse.model_validate(
            load_sample("feed_custom_properties_properties")
        )
    return SchemaComplianceSnapshot(
        quality=FeedQualityResponse.model_validate(load_sample("feed_quality_quality")),
        custom_properties=custom,
    )


def _schema_compliance_page_error_script() -> None:
    import streamlit as st

    from stewards.api import repository
    from stewards.api.errors import ApiNotFound
    from stewards.components.schema_compliance_page import render_schema_compliance_page
    from stewards.monitors.registry import SCHEMA_COMPLIANCE

    def boom(*_args: object, **_kwargs: object) -> None:
        raise ApiNotFound("no endpoint")

    st.cache_data.clear()
    original = repository.fetch_schema_compliance
    repository.fetch_schema_compliance = boom  # type: ignore[assignment]
    try:
        render_schema_compliance_page(SCHEMA_COMPLIANCE)
    finally:
        repository.fetch_schema_compliance = original
        st.cache_data.clear()


def test_a_compliance_page_whose_quality_read_fails_says_so_and_shows_no_snapshot() -> None:
    app = run(_schema_compliance_page_error_script)
    assert any("no data for this view yet" in error.value for error in app.error)
    assert not app.dataframe
    assert not any("Snapshot" in m.value for m in app.markdown)


def _schema_compliance_page_script() -> None:
    """`AppTest` cannot click a dataframe row, so the selection is the one thing stubbed:
    everything below it — the join, the figures, the chart, the pop-up — is the real path."""
    import streamlit as st
    from test_components import _schema_compliance_snapshot

    from stewards.api import repository
    from stewards.components import schema_compliance_page
    from stewards.monitors.registry import SCHEMA_COMPLIANCE

    snapshot = _schema_compliance_snapshot()
    original_fetch = repository.fetch_schema_compliance
    original_table = schema_compliance_page.render_table

    def first_row(*args: object, **kwargs: object) -> int:
        original_table(*args, **kwargs)  # type: ignore[arg-type]
        return 0

    st.cache_data.clear()
    repository.fetch_schema_compliance = lambda: snapshot  # type: ignore[assignment]
    schema_compliance_page.render_table = first_row  # type: ignore[assignment]
    try:
        schema_compliance_page.render_schema_compliance_page(SCHEMA_COMPLIANCE)
    finally:
        repository.fetch_schema_compliance = original_fetch
        schema_compliance_page.render_table = original_table
        st.cache_data.clear()


def test_the_compliance_page_renders_the_join_and_opens_the_worst_feed() -> None:
    from stewards.monitors import schema_compliance, schema_drift

    app = run(_schema_compliance_page_script)
    markdown = " ".join(m.value for m in app.markdown)
    captions = [c.value for c in app.caption]

    # The header dates the quality read, which is the snapshot that decides the rows.
    assert "2026-08-21" in markdown
    # The key field chart where a trend would be, and the property chart in the other tab.
    assert len(app.get("vega_lite_chart")) == 2
    assert any("of 15 feeds shown" in c for c in captions)
    # Worst first, so the pop-up opens the feed that is missing a required field.
    assert "required field missing" in markdown
    assert "Missing required fields" in markdown
    # The feeds table, the selected feed's key fields and how its terms matched, then the
    # Properties tab: every property, and the feeds using the one the stub selects.
    # The feeds table, then the Properties tab's own table and the feeds using the property
    # the stub selects, then the pop-up, which `AppTest` renders last.
    columns = [list(frame.value.columns) for frame in app.dataframe]
    assert len(columns) == 5
    assert columns[1] == [col.label for col in schema_drift.PROPERTY_COLUMNS]
    assert columns[2] == ["Publisher", "Dataset", "Feed", "Entity type", "Presence"]
    assert columns[3] == ["Field", "Completeness"]
    assert columns[4] == list(schema_compliance.VOCABULARY_COLUMNS)
    assert "Vocabulary match" in markdown


def _schema_compliance_no_properties_script() -> None:
    import streamlit as st
    from test_components import _schema_compliance_snapshot

    from stewards.api import repository
    from stewards.components import schema_compliance_page
    from stewards.monitors.registry import SCHEMA_COMPLIANCE

    snapshot = _schema_compliance_snapshot(False)
    original = repository.fetch_schema_compliance

    st.cache_data.clear()
    repository.fetch_schema_compliance = lambda: snapshot  # type: ignore[assignment]
    try:
        schema_compliance_page.render_schema_compliance_page(SCHEMA_COMPLIANCE)
    finally:
        repository.fetch_schema_compliance = original
        st.cache_data.clear()


def _schema_compliance_clean_feed_script() -> None:
    from stewards.api.models import FeedQualityFeed
    from stewards.components.schema_compliance_page import (
        render_row_detail,
        render_summary_chart,
    )
    from stewards.monitors import quality, schema_compliance
    from stewards.monitors.registry import SCHEMA_COMPLIANCE

    # No rows at all: every key field is unreported, so there is nothing to chart.
    render_summary_chart(SCHEMA_COMPLIANCE, ())

    feed = FeedQualityFeed.model_validate(
        {
            "feed_id": "clean",
            "feed_name": "Clean feed",
            "publisher_name": "Example Publisher",
            "dataset_name": "Example dataset",
            "feed_type": "SessionSeries",
            "feed_version": "V2.0",
            "completeness": dict.fromkeys(schema_compliance.KEY_FIELDS, 100),
        }
    )
    passing = schema_compliance.ComplianceRow(
        quality=quality.build_rows((feed,))[0],
        properties=None,
        properties_reported=True,
    )
    render_row_detail(SCHEMA_COMPLIANCE, passing)


def test_a_passing_feed_says_so_and_an_unreported_chart_is_a_caption() -> None:
    app = run(_schema_compliance_clean_feed_script)
    captions = [c.value for c in app.caption]
    markdown = " ".join(m.value for m in app.markdown)
    assert sum("does not report the figures" in c for c in captions) == 1
    assert not app.get("vega_lite_chart")
    assert "Every required field is present" in markdown
    # The verdict still renders, and the key fields still tabulate.
    assert len(app.dataframe) == 1
    # The third custom-property state: the snapshot covers this feed and found nothing.
    from stewards.components.schema_compliance_page import NO_FEED_PROPERTIES

    assert NO_FEED_PROPERTIES in captions


def test_a_failed_custom_property_read_is_said_rather_than_shown_as_zero() -> None:
    from stewards.components.schema_compliance_page import NO_PROPERTIES_SNAPSHOT

    app = run(_schema_compliance_no_properties_script)
    captions = [c.value for c in app.caption]
    markdown = " ".join(m.value for m in app.markdown)
    assert any("blank rather than zero" in c for c in captions)
    # The figure above the table says the same thing, so it is not read as a real zero.
    assert "custom properties not reported" in markdown
    # And the Properties tab has nothing at all to draw, so it says so rather than
    # rendering an empty table that would read as "the fleet uses none".
    assert NO_PROPERTIES_SNAPSHOT in captions
    # Only the Feeds tab draws: its table and its key field chart, and nothing beside them.
    assert [frame.key for frame in app.dataframe] == ["table_schema_compliance"]
    assert len(app.get("vega_lite_chart")) == 1


def _schema_compliance_feed_properties_script() -> None:
    from stewards.api.models import CustomPropertyFeed, FeedQualityFeed
    from stewards.components.schema_compliance_page import render_feed_properties
    from stewards.monitors import quality, schema_compliance, schema_drift
    from stewards.monitors.registry import SCHEMA_COMPLIANCE

    base = quality.build_rows(
        (FeedQualityFeed.model_validate({"feed_id": "f", "feed_name": "A feed"}),)
    )[0]

    # The custom-property read failed, so nothing can be said about this feed either way.
    render_feed_properties(
        SCHEMA_COMPLIANCE,
        schema_compliance.ComplianceRow(
            quality=base, properties=None, properties_reported=False
        ),
    )
    # The read arrived and carries this feed.
    properties = schema_drift.build_row(
        CustomPropertyFeed.model_validate(
            {
                "feed_id": "f",
                "sampled_items": 100,
                "custom_properties": [
                    {
                        "property": "beta:attendeeCount",
                        "namespace": "beta",
                        "entity_type": "Event",
                        "presence_pct": 80,
                    }
                ],
            }
        )
    )
    render_feed_properties(
        SCHEMA_COMPLIANCE,
        schema_compliance.ComplianceRow(
            quality=base, properties=properties, properties_reported=True
        ),
    )


def test_the_pop_up_tells_a_failed_property_read_from_a_feed_that_publishes_none() -> None:
    """Two different statements, so two different messages, and the second feed gets its
    properties listed rather than a caption."""
    from stewards.components.schema_compliance_page import (
        NO_FEED_PROPERTIES,
        NO_FEED_PROPERTIES_SNAPSHOT,
    )

    app = run(_schema_compliance_feed_properties_script)
    captions = [c.value for c in app.caption]
    assert captions == [NO_FEED_PROPERTIES_SNAPSHOT]
    assert NO_FEED_PROPERTIES not in captions
    assert len(app.dataframe) == 1
    frame = app.dataframe[0].value
    assert list(frame.columns) == ["Property", "Namespace", "Entity type", "Presence"]
    assert list(frame["Property"]) == ["beta:attendeeCount"]


def _schema_compliance_unmatched_terms_script() -> None:
    from stewards.api.models import FeedQualityFeed
    from stewards.components.schema_compliance_page import render_unmatched_terms
    from stewards.monitors import quality, schema_compliance

    def row(**vocabularies: object) -> object:
        feed = FeedQualityFeed.model_validate({"feed_id": "f", **vocabularies})
        return schema_compliance.ComplianceRow(
            quality=quality.build_rows((feed,))[0],
            properties=None,
            properties_reported=True,
        )

    # Named: the live shape of a feed publishing the right activities, wrongly encoded.
    render_unmatched_terms(
        row(
            activity_vocabulary_adherence={
                "adherence_pct": 0.0,
                "items": 5448,
                "label_match_only": 5448,
                "top_unmatched": ["table tennis", "badminton"],
            }
        )
    )
    # Short of full, nothing named.
    render_unmatched_terms(
        row(activity_vocabulary_adherence={"adherence_pct": 49.52, "top_unmatched": []})
    )
    # At full adherence: nothing to draw at all.
    render_unmatched_terms(row(activity_vocabulary_adherence={"adherence_pct": 100.0}))


def test_the_pop_up_names_the_unmatched_terms_and_says_when_it_cannot() -> None:
    """The terms go in a code block, not markdown: they are publisher strings, and one
    containing an asterisk would otherwise come out as formatting."""
    from stewards.monitors.schema_compliance import NONE_NAMED

    app = run(_schema_compliance_unmatched_terms_script)
    markdown = [m.value for m in app.markdown]
    captions = [c.value for c in app.caption]

    assert [c.value for c in app.code] == ["table tennis\nbadminton"]
    assert any(NONE_NAMED in caption for caption in captions)
    # The vocabulary at full adherence draws no heading, so there are two, not three.
    assert markdown.count("**Terms that did not match**") == 2


def _schema_compliance_unused_property_script() -> None:
    from stewards.api.models import CustomPropertyFeed, CustomPropertySummary, PropertyUsage
    from stewards.components import schema_compliance_page
    from stewards.components.schema_compliance_page import render_property_table
    from stewards.monitors import schema_drift
    from stewards.monitors.registry import SCHEMA_COMPLIANCE

    bare = schema_drift.build_row(
        CustomPropertyFeed.model_validate({"feed_id": "bare", "custom_properties": []})
    )
    original = schema_compliance_page.render_table
    schema_compliance_page.render_table = lambda *a, **k: 0  # type: ignore[assignment]
    try:
        unused = CustomPropertySummary(property_breakdown=(PropertyUsage(property="x:y"),))
        render_property_table(SCHEMA_COMPLIANCE, unused, (bare,))
    finally:
        schema_compliance_page.render_table = original


def test_a_property_no_feed_in_the_snapshot_lists_is_a_caption_not_an_empty_table() -> None:
    """The summary block and the rows are two halves of one read, but a property the block
    names need not appear on a row the filters left in hand."""
    app = run(_schema_compliance_unused_property_script)
    captions = [c.value for c in app.caption]
    assert any("None of the feeds in this snapshot lists this property" in c for c in captions)
    assert not app.dataframe


# --- the loading card ----------------------------------------------------------------------


def _slow_read_script() -> None:
    import time

    import streamlit as st

    from stewards.components.loading import loading

    with loading("Loading the latest snapshot"):
        time.sleep(0.7)  # past the spinner's half-second delay, so it does appear
    st.markdown("loaded")


def test_the_loading_card_is_gone_once_the_reads_return() -> None:
    app = run(_slow_read_script)
    assert not app.get("spinner")
    assert [m.value for m in app.markdown] == ["loaded"]


def _failed_read_script() -> None:
    import streamlit as st

    from stewards.api.errors import ApiNotFound
    from stewards.components.loading import loading

    try:
        with loading("Loading monitor health"):
            raise ApiNotFound("no endpoint")
    except ApiNotFound:
        st.error("failed")
    # A second card in the same run takes its own key.
    with loading("Loading the latest snapshot"):
        pass


def test_a_read_that_raises_still_clears_the_card_and_a_second_card_can_open() -> None:
    app = run(_failed_read_script)
    assert [e.value for e in app.error] == ["failed"]
    assert not app.get("spinner")


# --- the notification edit form -----------------------------------------------------------


def _edit_form_script(fail: bool) -> None:
    from datetime import date

    import streamlit as st

    from fixture_loader import load_sample
    from stewards.api import repository
    from stewards.api.errors import ApiUnavailable
    from stewards.api.models import PublisherNotificationBody, PublisherNotificationPage
    from stewards.components.publisher_notifications_page import render_edit_form

    page = PublisherNotificationPage.model_validate(
        load_sample("publisher_notifications_page1")
    )
    row = page.data[0]

    def save(body: PublisherNotificationBody) -> object:
        if fail:
            raise ApiUnavailable("down")
        st.session_state["saved_body"] = body.to_payload()
        return row

    original = repository.update_publisher_notification
    repository.update_publisher_notification = save  # type: ignore[assignment]
    try:
        render_edit_form(row, date(2026, 10, 13))
    finally:
        repository.update_publisher_notification = original


def _field(widgets: object, label: str) -> object:
    return next(w for w in widgets if w.label == label)  # type: ignore[attr-defined]


def test_saving_sends_the_edit_and_keeps_the_evidence() -> None:
    app = run(_edit_form_script, False)
    _field(app.selectbox, "Status").set_value("in_progress")
    _field(app.text_input, "Responsible").input("Council")
    app.button[0].click().run()

    sent = app.session_state["saved_body"]
    assert sent["status"] == "in_progress"
    assert sent["stakeholder"] == "Council"
    assert sent["problems"]  # the evidence went back with the edit
    assert app.session_state["pn_saved"] == "Saved Dummy Leisure."


def test_an_invalid_edit_is_refused_and_not_sent() -> None:
    app = run(_edit_form_script, False)
    _field(app.text_input, "Contact").input("not an email")
    app.button[0].click().run()

    assert any("email address" in e.value for e in app.error)
    assert "saved_body" not in app.session_state


def test_a_failed_save_says_so_and_does_not_confirm() -> None:
    app = run(_edit_form_script, True)
    app.button[0].click().run()

    assert app.error
    assert "pn_saved" not in app.session_state


# --- the publisher's reply ------------------------------------------------------------------


def _reply_script(sample: str, index: int) -> None:
    from fixture_loader import load_sample
    from stewards.api.models import PublisherNotificationPage
    from stewards.components.publisher_notifications_page import render_reply

    page = PublisherNotificationPage.model_validate(load_sample(sample))
    render_reply(page.data[index])


def test_the_reply_block_shows_what_the_publisher_said() -> None:
    app = run(_reply_script, "publisher_notifications_page1", 0)

    caption = app.caption[0].value
    assert "Reply: Need help" in caption
    assert "Acknowledged: Yes" in caption
    assert "Fix by: 2026-10-20" in caption
    assert "Ticket: OAT-9" in caption
    # 09:14 UTC in October is 10:14 in London, and the page says UK time everywhere else.
    assert "Replied: 2026-10-11 10:14" in caption
    assert "We need help working out why." in app.get("text")[0].value
    # Any other form answer is shown as it arrived, question and all.
    answers = app.dataframe[0].value
    assert answers.iloc[0].tolist() == [
        "Anything else we should know?",
        "Our developer is away until the 19th.",
    ]
    link = app.main.get("link_button")[0]
    assert link.proto.url == "https://theodi.atlassian.net/browse/OAT-9"


def test_a_row_nobody_answered_says_so_and_links_nowhere() -> None:
    app = run(_reply_script, "publisher_notifications_page1", 1)

    assert "No reply yet" in app.caption[0].value
    assert not app.dataframe
    assert not app.main.get("link_button")


def test_a_reply_with_no_further_answers_draws_no_empty_table() -> None:
    """The steady state, not an edge case: the API's `Jira:Questions` allowlist is empty,
    so every reply arrives with `response_answers` empty until a sixth question is added
    to the form and allowed through. An empty Question/Answer table would be on screen for
    every reply."""
    app = run(_reply_script, "publisher_notifications_page2", 0)

    assert "Fixed" in app.caption[0].value  # the reply itself still renders
    assert not app.dataframe


def _detail_script(sample: str, index: int) -> None:
    from datetime import date

    from fixture_loader import load_sample
    from stewards.api.models import PublisherNotificationPage
    from stewards.components.publisher_notifications_page import render_detail

    page = PublisherNotificationPage.model_validate(load_sample(sample))
    render_detail(page.data[index], date(2026, 10, 13))


def test_the_pop_up_warns_when_the_reply_came_from_another_organisation() -> None:
    app = run(_detail_script, "publisher_notifications_page2", 0)

    warnings = [w.value for w in app.warning]
    assert "The reply came from Example Software Ltd, not Dummy Pools" in warnings
    # The reply is read out in full under the steward's own fields, not instead of them.
    assert any("Reply: Fixed" in c.value for c in app.caption)
    assert _field(app.text_input, "Responsible")


def test_the_pop_up_of_a_row_with_no_reply_carries_no_reply_warning() -> None:
    app = run(_detail_script, "publisher_notifications_page1", 1)

    assert not any("came from" in w.value for w in app.warning)
    assert any("No reply yet" in c.value for c in app.caption)


# --- deleting a notification ----------------------------------------------------------------


def _delete_script(fail: bool) -> None:
    import streamlit as st

    from fixture_loader import load_sample
    from stewards.api import repository
    from stewards.api.errors import ApiNotFound
    from stewards.api.models import PublisherNotificationPage
    from stewards.components.publisher_notifications_page import delete_row

    row = PublisherNotificationPage.model_validate(
        load_sample("publisher_notifications_page1")
    ).data[0]

    def remove(notification_id: str) -> None:
        if fail:
            raise ApiNotFound("gone")
        st.session_state.setdefault("deleted", []).append(notification_id)

    original = repository.delete_publisher_notification
    repository.delete_publisher_notification = remove  # type: ignore[assignment]
    try:
        # A button stands in for the dialog's Delete, so the rerun does not delete again.
        if st.button("Delete"):
            delete_row(row)
    finally:
        repository.delete_publisher_notification = original


def test_deleting_removes_the_row_once_and_confirms() -> None:
    app = run(_delete_script, False)
    assert "deleted" not in app.session_state  # nothing happens until confirmed

    app.button[0].click().run()

    assert app.session_state["deleted"] == ["pn_dummy-leisure"]
    assert app.session_state["pn_flash"] == "Deleted Dummy Leisure."


def test_a_failed_delete_says_so_and_does_not_confirm() -> None:
    app = run(_delete_script, True)
    app.button[0].click().run()

    assert app.error
    assert "pn_flash" not in app.session_state


# --- the notebooks page ------------------------------------------------------------------


def _notebooks_script(manifest: object) -> None:
    from pathlib import Path

    from stewards.components.notebooks_page import render_notebooks_page

    render_notebooks_page(Path(str(manifest)))


def test_a_missing_notebook_manifest_renders_an_error_not_an_exception(tmp_path) -> None:
    app = run(_notebooks_script, str(tmp_path / "notebooks.yaml"))
    assert "could not be read" in app.error[0].value
    assert not app.get("link_button")


def test_an_empty_notebook_manifest_says_so(tmp_path) -> None:
    manifest = tmp_path / "notebooks.yaml"
    manifest.write_text("repository: o/r\nnotebooks: []\n")
    app = run(_notebooks_script, str(manifest))
    assert "No notebooks are listed" in app.info[0].value
    assert not app.get("link_button")


# --- the ecosystem growth page ----------------------------------------------------------


def _growth_error_script(exc: object) -> None:
    import streamlit as st

    from stewards.api import repository
    from stewards.components.ecosystem_page import render_ecosystem_growth_page

    def boom(*_args: object, **_kwargs: object) -> None:
        raise exc  # type: ignore[misc]

    st.cache_data.clear()
    original = repository.fetch_ecosystem_growth
    repository.fetch_ecosystem_growth = boom  # type: ignore[assignment]
    try:
        render_ecosystem_growth_page()
    finally:
        repository.fetch_ecosystem_growth = original
        st.cache_data.clear()


@pytest.mark.parametrize(
    "exc",
    [ApiNotFound("not deployed"), ApiUnavailable("the API is down")],
    ids=["not_found", "unavailable"],
)
def test_the_growth_page_reports_a_failure_with_no_snapshot(exc: ApiError) -> None:
    app = run(_growth_error_script, exc)
    assert app.error
    assert not app.dataframe
    assert not app.get("vega_lite_chart")
    markdown = " ".join(m.value for m in app.markdown)
    assert "Ecosystem over time" in markdown
    assert "Snapshot" not in markdown


def _empty_growth_script() -> None:
    import streamlit as st

    from fixture_loader import load_sample
    from stewards.api import repository
    from stewards.api.models import EcosystemGrowthResponse
    from stewards.components.ecosystem_page import render_ecosystem_growth_page

    payload = load_sample("ecosystem_growth")
    response = EcosystemGrowthResponse.model_validate({"data": [], "meta": payload["meta"]})
    st.cache_data.clear()
    original = repository.fetch_ecosystem_growth
    repository.fetch_ecosystem_growth = lambda: response  # type: ignore[assignment]
    try:
        render_ecosystem_growth_page()
    finally:
        repository.fetch_ecosystem_growth = original
        st.cache_data.clear()


def test_a_growth_series_with_no_months_says_so() -> None:
    app = run(_empty_growth_script)
    assert not app.dataframe
    assert not app.get("vega_lite_chart")
    captions = " ".join(c.value for c in app.caption)
    assert "no figures for the chosen series" in captions
    assert any("no months" in info.value for info in app.info)


def _growth_selection_script(position: int) -> None:
    """`AppTest` cannot click a dataframe row, so the selection is the one thing stubbed:
    everything below it — the month lookup, the pop-up, its tabs and tables — is real."""
    from fixture_loader import load_sample
    from stewards.api.models import EcosystemGrowthResponse
    from stewards.components import ecosystem_page

    response = EcosystemGrowthResponse.model_validate(load_sample("ecosystem_growth"))
    original = ecosystem_page.render_table

    def select(*args: object, **kwargs: object) -> int:
        original(*args, **kwargs)  # type: ignore[arg-type]
        return position

    ecosystem_page.render_table = select  # type: ignore[assignment]
    try:
        ecosystem_page.render_months(response.data)
    finally:
        ecosystem_page.render_table = original


def test_selecting_a_month_opens_its_dataset_lists() -> None:
    app = run(_growth_selection_script, 0)  # the newest month, 2026-11
    assert not app.exception
    assert [tab.label for tab in app.tabs] == [
        "Added · 0",
        "Removed · 1",
        "Without future · 18",
        "Not ingested · 6",
        "Stopped · 14",
        "Stopped (all runs failed) · 8",
    ]
    captions = " ".join(c.value for c in app.caption)
    assert "In progress · 13 days with data" in captions
    assert "None this month." in captions  # nothing was added
    # The months table, then one table per non-empty list.
    assert len(app.dataframe) == 1 + 5
    removed = app.dataframe[1].value
    assert list(removed.columns) == ["Publisher", "Dataset", "URL"]
    assert list(removed["Publisher"]) == ["Leisure SK"]


def test_a_month_whose_lists_were_not_computed_says_so() -> None:
    app = run(_growth_selection_script, 6)  # the oldest month, 2026-05
    assert not app.exception
    assert app.tabs[0].label == "Added · —"
    captions = [c.value for c in app.caption]
    assert captions.count("Not computed for this month.") == 6
    assert len(app.dataframe) == 1


# --- the map card -------------------------------------------------------------------------


def _map_script(with_chart: bool) -> None:
    from fixture_loader import load_sample
    from stewards.api.models import CoverageResponse
    from stewards.components import map_chart
    from stewards.geography import uk_local_authority_districts
    from stewards.monitors import coverage

    snapshot = CoverageResponse.model_validate(
        load_sample("active_places_coverage_coverage")
    ).data
    boundaries = uk_local_authority_districts()
    style = map_chart.map_style("Coverage %")
    map_chart.render_map(
        "map_test",
        "A map",
        lambda focus: (
            coverage.local_authority_map(snapshot, boundaries, style, focus)
            if with_chart
            else None
        ),
        areas=coverage.map_areas(boundaries),
        height=style.height,
        caption="A note.",
        attribution="Boundaries: somebody.",
        empty_message="Nothing to draw.",
    )


def _view_of(app: AppTest) -> dict:
    import json

    return json.loads(app.get("deck_gl_json_chart")[0].proto.json)["initialViewState"]


def test_a_map_card_draws_legend_map_controls_and_attribution() -> None:
    from stewards.components.map_chart import MAP_HELP

    app = run(_map_script, True)
    assert [h.value for h in app.subheader] == ["A map"]
    assert app.subheader[0].help == MAP_HELP
    assert len(app.get("vega_lite_chart")) == 1  # the legend
    assert len(app.get("deck_gl_json_chart")) == 1
    assert [c.value for c in app.caption] == ["A note.", "Boundaries: somebody."]
    assert len(app.selectbox) == 1
    assert len(app.selectbox[0].options) == 296
    # Zooming is the mouse's job; the one button is "show the whole map".
    assert [b.key for b in app.button] == ["map_test_whole"]


def test_centring_on_a_district_opens_the_map_on_it_and_clearing_it_opens_on_england() -> None:
    app = run(_map_script, True)
    england = _view_of(app)
    app.selectbox[0].select("E09000033").run()  # Westminster
    assert not app.exception
    close = _view_of(app)
    assert close["zoom"] > england["zoom"] + 3
    assert app.session_state["map_test_view"] == 1

    app.selectbox[0].select(None).run()
    assert _view_of(app) == england
    assert app.session_state["map_test_view"] == 2


def test_showing_the_whole_map_clears_the_focus_and_remounts_the_map() -> None:
    """The map is in a container keyed on the view revision, so a press mounts a fresh map at
    its opening view even when that view has not changed."""
    app = run(_map_script, True)
    england = _view_of(app)
    app.selectbox[0].select("E09000033").run()
    app.button(key="map_test_whole").click().run()
    assert not app.exception
    assert app.session_state["map_test_focus"] is None
    assert app.session_state["map_test_view"] == 2
    assert _view_of(app) == england

    app.button(key="map_test_whole").click().run()
    assert app.session_state["map_test_view"] == 3
    assert _view_of(app) == england


def test_a_map_card_with_no_chart_says_so_and_draws_nothing_else() -> None:
    app = run(_map_script, False)
    assert len(app.get("vega_lite_chart")) == 0
    assert len(app.get("deck_gl_json_chart")) == 0
    assert len(app.selectbox) == 0
    assert len(app.button) == 0
    assert [c.value for c in app.caption] == ["Nothing to draw."]


# --- the activity coverage page -------------------------------------------------------------


def _activity_page_with_a_failing_read(failing: str) -> None:
    import streamlit as st

    from stewards.api import repository
    from stewards.api.errors import ApiNotFound
    from stewards.components.activity_coverage_page import render_activity_coverage_page
    from stewards.monitors.registry import get_monitor

    def boom(*_args: object, **_kwargs: object) -> None:
        raise ApiNotFound("no endpoint")

    st.cache_data.clear()
    original = getattr(repository, failing)
    setattr(repository, failing, boom)
    try:
        render_activity_coverage_page(get_monitor("activity_coverage"))
    finally:
        setattr(repository, failing, original)
        st.cache_data.clear()


def test_an_activity_page_whose_summary_is_not_live_says_so_and_shows_no_snapshot() -> None:
    app = run(_activity_page_with_a_failing_read, "fetch_activity_summary")
    assert any("no data for this view yet" in error.value for error in app.error)
    assert not app.dataframe
    assert not app.get("vega_lite_chart")
    assert not any("Snapshot" in m.value for m in app.markdown)


def test_a_ranking_that_is_not_live_costs_the_chart_and_not_the_map() -> None:
    app = run(_activity_page_with_a_failing_read, "fetch_top_activities")
    assert any("no data for this view yet" in error.value for error in app.error)
    assert any("Snapshot" in m.value for m in app.markdown)
    assert "Top 20 activities" not in [h.value for h in app.subheader]
    # The map's legend only; the ranking is gone.
    assert len(app.get("vega_lite_chart")) == 1
    assert len(app.get("deck_gl_json_chart")) == 1
    assert len(app.dataframe) == 1


def test_district_rows_that_are_not_live_cost_the_map_and_not_the_figures() -> None:
    app = run(_activity_page_with_a_failing_read, "fetch_activity_districts")
    assert any("no data for this view yet" in error.value for error in app.error)
    assert "683,255" in " ".join(m.value for m in app.markdown)
    assert len(app.get("vega_lite_chart")) == 1
    assert not app.get("deck_gl_json_chart")
    assert not app.dataframe


def _activity_empty_ranking_script() -> None:
    from stewards.components.activity_coverage_page import render_top_activities
    from stewards.monitors.registry import get_monitor

    render_top_activities(get_monitor("activity_coverage"), ())


def test_an_empty_ranking_says_so_rather_than_drawing_an_empty_axis() -> None:
    app = run(_activity_empty_ranking_script)
    assert not app.get("vega_lite_chart")
    assert any("does not report a national ranking" in c.value for c in app.caption)


def _activity_empty_map_script() -> None:
    from stewards.components.activity_coverage_page import render_map_section
    from stewards.monitors.registry import get_monitor

    render_map_section(get_monitor("activity_coverage"), ())


def test_no_district_rows_draw_a_caption_and_an_empty_table_not_a_grey_country() -> None:
    app = run(_activity_empty_map_script)
    assert not app.get("deck_gl_json_chart")
    assert any("No local authority reports this activity" in c.value for c in app.caption)
    assert any("No activity is reported" in i.value for i in app.info)


def _open_tile_script() -> None:
    import streamlit as st

    from stewards.components import nav
    from stewards.components.overview_page import render_overview_page
    from stewards.monitors import sections
    from stewards.monitors.registry import Group

    nav.build_navigation()
    render_overview_page()
    st.markdown(f"chosen={st.session_state.get(sections.state_key(Group.QUALITY))}")


def test_opening_a_tile_lands_on_that_check() -> None:
    """Several checks share a section page, so the tile must say which one to show."""
    app = run(_open_tile_script)
    app.button(key="open_schema_compliance").click().run()
    assert "chosen=schema_compliance" in [m.value for m in app.markdown]


def test_the_overview_routes_into_the_notification_list() -> None:
    """Two of its three figures are that list's own, so the page says where to act."""
    app = run(_open_tile_script)
    links = {link.proto.label: link.proto for link in app.get("page_link")}
    assert "Open the notification list" in links
    assert links["Open the notification list"].page.endswith("publisher_notifications")


def test_summary_builds_a_sidebar_without_the_technical_sections() -> None:
    """The switch changes the page set, not just what each page draws."""
    summary = run(_sidebar_script, view=ViewMode.SUMMARY.value)
    full = run(_sidebar_script, view=ViewMode.FULL.value)
    labels = {link.proto.label for link in summary.get("page_link")}
    assert "Is data arriving?" not in labels
    assert "Is the data sound?" not in labels
    assert "Is the data good?" not in labels
    # What do we cover? is a measurement, so it stays; so does everything outside Monitors.
    assert "What do we cover?" in labels
    assert "Monitor overview" in labels
    assert "Documentation" in labels
    assert {link.proto.label for link in full.get("page_link")} > labels
