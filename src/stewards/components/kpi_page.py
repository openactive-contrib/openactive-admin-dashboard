"""The KPI page: a month picker, KPI and critical measure tiles, history and downloads.

A thin renderer, as the hard rules require: every figure, frame and exports comes from
`monitors.kpis`. Like the growth page it judges nothing on its own, so it lives in the
sidebar's Ecosystem section with no overview card and no count pill.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

import streamlit as st

from stewards.api import repository
from stewards.api.errors import ApiError
from stewards.api.models import MetricSnapshotRow
from stewards.components import layout
from stewards.components.errors import render_api_error
from stewards.components.loading import loading
from stewards.components.surface import card
from stewards.metrics.evaluate import Result, evaluate
from stewards.metrics.register import get_measure
from stewards.monitors import kpis

CRUMB = "Ecosystem"
TITLE = "KPIs"
KEY = "kpis"


@st.dialog("Measure history", width="large")
def _history_dialog(ref: str) -> None:
    measure = get_measure(ref)
    rows = repository.fetch_metric_snapshots().data
    st.subheader(f"{measure.ref} · {measure.name}", anchor=False, divider=False)
    if measure.note:
        st.caption(measure.note)
    frame = kpis.history(rows, measure)
    if frame.empty or frame["Value"].isna().all():
        st.caption(kpis.NO_HISTORY)
        return
    st.line_chart(frame, x="Month", y="Value")
    st.dataframe(kpis.history_table(frame), hide_index=True, width="stretch")


def _tile(result: Result) -> None:
    """Every card has the same rows in the same order, so each row lines up across cards."""
    measure = result.measure
    with st.container(border=True, height="stretch"):
        ref, pill = st.columns(2, vertical_alignment="center")
        with ref:
            st.badge(measure.ref, color="gray")
        badge = kpis.status_badge(result)
        if badge is not None:
            label, colour = badge
            with pill, st.container(horizontal_alignment="right"):
                st.badge(label, color=colour)
        st.metric(measure.name, kpis.tile_value(result))
        st.caption(kpis.change_line(result))
        st.progress(kpis.bar_fill(result))
        st.caption(kpis.target_text(result))
        st.caption(kpis.footer_text(result))
        if st.button(
            "View history",
            key=f"history_{KEY}_{measure.ref}",
            icon=":material/show_chart:",
            width="stretch",
        ):
            _history_dialog(measure.ref)


def _tiles(results: Sequence[Result]) -> None:
    per_row = kpis.columns_for(len(results))
    for start in range(0, len(results), per_row):
        columns = st.columns(per_row)
        for column, result in zip(columns, results[start : start + per_row], strict=False):
            with column:
                _tile(result)


def render_measures(results: Sequence[Result]) -> None:
    with card(f"tiles_{KEY}"):
        tabs = st.tabs([title for _, title in kpis.TABS])
        for tab, (kind, _) in zip(tabs, kpis.TABS, strict=True):
            with tab:
                _tiles(kpis.tracked_of(results, kind))
        waiting = kpis.not_tracked_frame(results)
        if not waiting.empty:
            with st.expander(f"{len(waiting)} measures not tracked yet"):
                st.dataframe(waiting, hide_index=True, width="stretch")


def render_downloads(rows: Sequence[MetricSnapshotRow], period: date) -> None:
    """A small menu with the two exports, next to the month picker."""
    with st.popover("Download", icon=":material/download:", width="stretch"):
        st.download_button(
            "History (CSV)",
            kpis.history_csv(rows),
            file_name="kpi-history.csv",
            mime="text/csv",
            icon=":material/table:",
            key=f"csv_{KEY}",
            width="stretch",
        )
        st.caption("Every month so far, for a spreadsheet.")
        st.download_button(
            f"{kpis.month_label(period)} report (Markdown)",
            kpis.markdown(rows, period),
            file_name=f"kpi-report-{period:%Y-%m}.md",
            mime="text/markdown",
            icon=":material/description:",
            key=f"md_{KEY}",
            width="stretch",
        )
        st.caption("This month's figures, to paste into a document.")


def render_kpi_page() -> None:
    try:
        with loading("Loading KPIs"):
            response = repository.fetch_metric_snapshots()
    except ApiError as exc:
        layout.render_error_header(CRUMB, TITLE)
        render_api_error(exc)
        return

    rows = response.data
    layout.render_header(CRUMB, TITLE, response.meta)
    with card(f"blurb_{KEY}"):
        st.markdown(kpis.BLURB)

    months = kpis.periods(rows)
    if not months:
        st.info(kpis.NO_DATA)
        layout.render_footer("", actions="none")
        return

    picker, _, download = st.columns([1, 2, 1], vertical_alignment="bottom")
    with picker:
        period = st.selectbox("Month", months, format_func=kpis.month_label, key=f"month_{KEY}")
    with download:
        render_downloads(rows, period)
    render_measures(evaluate(rows, period))
    layout.render_footer("", actions="none")
