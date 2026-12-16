"""One page per sidebar section: a switch across its checks, then the one on show.

A section answers one question and its checks answer it from different angles, so they
share a page instead of taking a sidebar row each. Which renderer draws a check is still
its backing read, exactly as it was when every check had a page of its own.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

import streamlit as st

from stewards.components import nav
from stewards.components.activity_coverage_page import render_activity_coverage_page
from stewards.components.coverage_page import render_coverage_page
from stewards.components.monitor_page import render_monitor_page
from stewards.components.quality_page import render_quality_page
from stewards.components.schema_compliance_page import render_schema_compliance_page
from stewards.components.surface import card
from stewards.monitors import sections
from stewards.monitors.registry import Group, Monitor, Source

#: Which renderer draws a check. The same mapping the view stubs used to spell out one
#: file at a time; a sixth backing read adds a line here and nothing else on this page.
RENDERERS: Mapping[Source, Callable[[Monitor], None]] = {
    Source.INCIDENTS: render_monitor_page,
    Source.QUALITY: render_quality_page,
    Source.COVERAGE: render_coverage_page,
    Source.SCHEMA_COMPLIANCE: render_schema_compliance_page,
    Source.ACTIVITY_COVERAGE: render_activity_coverage_page,
}

SWITCH_LABEL = "Which check"


def render_switch(group: Group, current: Monitor) -> Monitor:
    """The control at the top of the page. Returns the check to draw below it.

    The counts ride on the labels, so the switch says which check needs opening before it
    is opened. That is the job the sidebar pills used to do, one row per check.
    """
    options = sections.options(group, nav.badges())
    current_label = next(o.label for o in options if o.monitor is current)
    with card(f"switch_{group.name.lower()}"):
        chosen = st.segmented_control(
            SWITCH_LABEL,
            [option.label for option in options],
            default=current_label,
        )
    picked = next((o.monitor for o in options if o.label == chosen), None)
    return picked if picked is not None else current


def render_group_page(group: Group) -> None:
    """Pick the check, remember it, draw it."""
    key = sections.state_key(group)
    requested = st.query_params.get(sections.CHECK_PARAM)
    if requested is not None:
        # Consumed on arrival: from here the switch owns the choice, not the URL.
        del st.query_params[sections.CHECK_PARAM]
    current = sections.opening_choice(group, requested, st.session_state.get(key))
    current = render_switch(group, current)
    st.session_state[key] = current.id
    RENDERERS[current.source](current)
