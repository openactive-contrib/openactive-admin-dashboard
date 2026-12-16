"""Navigation.

Streamlit's own sidebar nav renders a plain-text label per page, so it cannot show the
count pill the design calls for. The built-in nav is therefore hidden and the sidebar is
drawn here from the registry: `st.page_link` for the row, `st.badge` for the count. Both are
native widgets, and the badge colours resolve through the RAG slots in `config.toml`.

The page objects are held in this module so the overview tiles can link to a monitor by id
without `app.py` having to pass them down.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import streamlit as st
from streamlit.navigation.page import StreamlitPage

from stewards.components import theme
from stewards.config import get_settings
from stewards.monitors import sections
from stewards.monitors.overview import NavBadge
from stewards.monitors.registry import GROUP_PAGES, Monitor, groups

#: Page paths are resolved against the package, not the working directory, so the
#: navigation builds identically however the app was launched.
APP_DIR = Path(__file__).resolve().parent.parent

#: The OpenActive lockup. Its wordmark is navy on transparency, which reads on the light
#: canvas but not on the dark sidebar — `surface.py` puts a light plaque behind the sidebar
#: copy rather than altering the artwork.
ASSET_DIR = APP_DIR / "assets"
LOGO = ASSET_DIR / "openactive-logo.png"

OVERVIEW_PAGE = "views/00_overview.py"
PUBLISHER_NOTIFICATIONS_PAGE = "views/01_publisher_notifications.py"
ECOSYSTEM_GROWTH_PAGE = "views/05_ecosystem_growth.py"
KPIS_PAGE = "views/06_kpis.py"
NOTEBOOKS_PAGE = "views/90_notebooks.py"

OVERVIEW_SECTION = "Overview"

#: One row per section question, not per check: the checks inside a question share a page
#: and a switch. `components.group_page` draws them.
MONITORS_SECTION = "Monitors"

#: Pages about the ecosystem as a whole rather than faults in it. They are not monitors: no
#: registry entry, no card on the overview and no count pill, so they are listed here.
ECOSYSTEM_SECTION = "Ecosystem"

#: The last section. Besides its in-app pages it carries the runbooks, which live on GitHub
#: Pages, outside the app: `st.page_link` renders a URL as an external link, which opens in a
#: new tab; the URL comes from `STEWARDS_DOCS_URL`.
REFERENCE_SECTION = "Reference"
DOCS_LABEL = "Documentation"

_pages: dict[str, StreamlitPage] = {}
_sections: dict[str, list[tuple[str, StreamlitPage]]] = {}
#: Checks by id, so `switch_to` can name the section a check belongs to.
_monitors: dict[str, Monitor] = {}
#: The counts this run read, so a section page can put them on its switch without asking
#: the API again. `app.main` fills them in through `render_sidebar`.
_badges: dict[str, NavBadge] = {}


def badges() -> dict[str, NavBadge]:
    """The counts for this run; empty until the sidebar has been drawn."""
    return _badges


def build_navigation() -> StreamlitPage:
    """Build the page set and return the selected page.

    The sidebar itself is drawn by `render_sidebar`, which needs the counts; keeping the two
    apart means the navigation still resolves when the summary endpoint is unavailable.
    """
    _pages.clear()
    _sections.clear()
    _monitors.clear()
    _badges.clear()

    _pages["overview"] = st.Page(
        APP_DIR / OVERVIEW_PAGE, title="Monitor overview", default=True
    )
    _pages["publisher_notifications"] = st.Page(
        APP_DIR / PUBLISHER_NOTIFICATIONS_PAGE, title="Publisher notification list"
    )
    _sections[OVERVIEW_SECTION] = [
        ("overview", _pages["overview"]),
        ("publisher_notifications", _pages["publisher_notifications"]),
    ]

    _pages["ecosystem_growth"] = st.Page(
        APP_DIR / ECOSYSTEM_GROWTH_PAGE, title="Ecosystem over time"
    )
    _pages["kpis"] = st.Page(APP_DIR / KPIS_PAGE, title="KPIs")
    _sections[ECOSYSTEM_SECTION] = [
        ("ecosystem_growth", _pages["ecosystem_growth"]),
        ("kpis", _pages["kpis"]),
    ]

    monitors_section: list[tuple[str, StreamlitPage]] = []
    for group in groups():
        page = st.Page(APP_DIR / GROUP_PAGES[group], title=group.value)
        # Every check in the section resolves to its page, so an overview tile still links
        # to a check by id; `switch_to` opens the page with that check showing.
        for monitor in sections.checks(group):
            _pages[monitor.id] = page
            _monitors[monitor.id] = monitor
        monitors_section.append((group.name.lower(), page))
    _sections[MONITORS_SECTION] = monitors_section

    _pages["notebooks"] = st.Page(APP_DIR / NOTEBOOKS_PAGE, title="Notebooks")
    _sections[REFERENCE_SECTION] = [("notebooks", _pages["notebooks"])]

    return st.navigation(
        {name: [page for _, page in items] for name, items in _sections.items()},
        position="hidden",
    )


def render_logo() -> None:
    """Pin the OpenActive mark above everything else in the sidebar.

    `st.logo` is app chrome rather than a flow element, so it lands at the top of the
    sidebar whatever order it is called in. No `icon_image`: the same lockup is what
    Streamlit shows in the app's top-left while the sidebar is collapsed, and the navy
    wordmark has 9.4:1 against the canvas there.
    """
    st.logo(str(LOGO), size="medium")


def render_sidebar(counts: Mapping[str, NavBadge]) -> None:
    """The grouped sidebar: logo, section heading, page link, count pill.

    A section row carries no pill: its checks share the row, so one number there could
    only be a total. The counts go on the section page's switch instead, one per check.
    """
    _badges.clear()
    _badges.update(counts)
    render_logo()
    with st.sidebar:
        for section, items in _sections.items():
            st.caption(section.upper())
            for key, page in items:
                badge = counts.get(key)
                row = st.container(
                    horizontal=True,
                    horizontal_alignment="distribute",
                    vertical_alignment="center",
                )
                with row:
                    st.page_link(page, label=page.title)
                    if badge is not None:
                        st.badge(badge.text, color=theme.markdown_colour(badge.tone))
            if section == REFERENCE_SECTION:
                st.page_link(
                    get_settings().docs_url,
                    label=DOCS_LABEL,
                    icon=":material/open_in_new:",
                )


def page_for(key: str) -> StreamlitPage | None:
    """Look up a built page by monitor id, or by `overview`/`publisher_notifications`/
    `ecosystem_growth`/`kpis`/`notebooks`. A monitor id gives its section's page."""
    return _pages.get(key)


def switch_to(key: str) -> None:
    """Navigate to a page built in this run. A missing key is a no-op, not a crash.

    For a monitor id this also tells the section page which check to show, so the steward
    lands on the one they asked for rather than the section's first.
    """
    page = page_for(key)
    if page is None:
        return
    monitor = _monitors.get(key)
    if monitor is not None:
        st.session_state[sections.state_key(monitor.group)] = monitor.id
    st.switch_page(page)
