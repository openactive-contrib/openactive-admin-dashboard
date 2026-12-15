"""The publisher notification list: stored steward work rows, one per publisher."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

import streamlit as st

from stewards.api import repository
from stewards.api.errors import ApiError
from stewards.api.models import PublisherNotification, PublisherNotificationSummary
from stewards.components import layout
from stewards.components.email_draft import draft_key, render_editable_draft
from stewards.components.errors import render_api_error
from stewards.components.incident_table import render_table
from stewards.components.loading import loading
from stewards.components.row_dialog import render_row_dialog
from stewards.components.surface import DANGER_PREFIX, card
from stewards.monitors import notification_outcomes as oc
from stewards.config import get_settings
from stewards.monitors import publisher_notifications as pn
from stewards.monitors.email_draft import draft_publisher_email
from stewards.monitors.thresholds import Tone, status_label

CRUMB = "Publishers"
TITLE = "Publisher notification list"
QUERY = "publisher_notifications"
SOURCE = "Stored work list · updated as you save"

#: The "no filter" choice in a dropdown. `apply_filters` reads an empty string as "any".
ANY = ""

#: Widget key of the table, so a save can clear the selection: the row may move.
TABLE_KEY = "table_publisher_notifications"

#: Survives the rerun after a save, so the confirmation is shown on the fresh page.
FLASH_KEY = "pn_flash"

#: The "Saved" message, shown inside the pop-up that stays open after a save.
SAVED_KEY = "pn_saved"

#: Save is the main action in the pop-up, so it is wider than Delete beside it (pixels).
SAVE_WIDTH = 140

UNMATCHED_TITLE = "Replies that matched no row"
UNMATCHED_TEXT = (
    "A reply only reaches this list if it carries the reference from the link in our email. "
    "One sent without it, or naming a row that has since been deleted, is refused and stays "
    "in the Jira queue instead, so it appears nowhere on this page. Check the queue if a "
    "publisher says they have answered and their row still shows no reply."
)


def render_publisher_notifications_page() -> None:
    try:
        with loading("Loading the notification list"):
            listing = repository.fetch_publisher_notifications()
            summary = repository.fetch_publisher_notification_summary()
    except ApiError as exc:
        layout.render_error_header(CRUMB, TITLE)
        render_api_error(exc)
        return

    today = date.today()
    layout.render_header(CRUMB, TITLE, summary.meta, source=SOURCE)
    flash = st.session_state.pop(FLASH_KEY, None)
    if flash:
        st.success(flash, icon=":material/check_circle:")
    _render_blurb()
    _render_kpis(summary.data)
    _render_impact(listing.data, today)
    rows = _render_filters(list(listing.data))
    ordered = pn.sort_rows(rows, today)
    position = _render_table(ordered, today)
    render_row_dialog(
        ordered,
        lambda row: row.id,
        position,
        key="pn_dialog",
        table_key=TABLE_KEY,
        title=lambda row: row.publisher_name or row.publisher_id or row.id,
        render=lambda row: render_detail(row, today),
        actions=lambda row: _render_actions(row, today),
    )
    _render_unmatched_replies()
    layout.render_footer(
        QUERY,
        note="These rows are stored; the daily batch does not rewrite them.",
        actions="draft publisher email, update row, delete row",
    )


def _render_blurb() -> None:
    with card("blurb_publisher_notifications"):
        st.markdown(
            "One row per publisher with open problems, kept by the stewards team. Rows that "
            "need attention today come first: never contacted, no follow-up for more than "
            f"{pn.FOLLOW_UP_DAYS} days, no reply more than {pn.REPLY_DUE_DAYS} days after "
            "contact, a publisher asking for help, a promised fix date gone by, a problem "
            "past its Slack alert threshold, or a "
            "problem resolved since the publisher was last contacted. Once you have told "
            "the publisher, save the row with that day's date contacted. Set a row to "
            "Excluded instead of Closed when its problems will not be fixed, for example a "
            "dataset being offboarded: the daily job then stops raising its datasets. "
            "Publishers answer through the form linked in the email; what they said shows "
            "in the Reply column, and in full when you open the row."
        )


def _render_kpis(summary: PublisherNotificationSummary) -> None:
    """The statuses on one row, the reply counters on another.

    Two rows rather than one long one, because the two sets do not mean the same kind of
    thing and the caption has to be able to say so: the statuses describe every row on the
    list, while two of the three reply counters describe only the rows still being worked.
    """
    statuses, replies = pn.summary_stats(summary), pn.reply_stats(summary)
    width = max(len(statuses), len(replies))
    _render_stat_row(statuses, "status", width)
    _render_stat_row(replies, "reply", width)
    st.caption(
        "Responded counts every publisher who has ever answered, whatever state their row "
        "is in now. Awaiting response counts Open and In progress rows contacted with no "
        "reply yet. Need help counts Open and In progress rows whose reply asked for help."
    )


def _render_stat_row(stats: Sequence[tuple[str, str, Tone]], group: str, width: int) -> None:
    """One row of KPI cards, laid out on `width` columns so both rows line up."""
    columns = st.columns(width)
    for index, (label, value, tone) in enumerate(stats):
        with columns[index], card(f"kpi_notifications_{group}_{index}"):
            layout.tone_metric(label, value, tone, slug=f"notifications{group}{index}")


def _render_impact(rows: Sequence[PublisherNotification], today: date) -> None:
    stats = oc.impact_stats(rows, today)
    for index, (column, (label, value)) in enumerate(
        zip(st.columns(len(stats)), stats, strict=True)
    ):
        with column, card(f"kpi_impact_{index}"):
            layout.tone_metric(label, value, None, slug=f"impact{index}")
    st.caption(
        f"Recovered over the last {oc.IMPACT_WINDOW_DAYS} days, from the outcomes stewards "
        "record on fixed and partly fixed problems."
    )


def _render_filters(rows: list[PublisherNotification]) -> list[PublisherNotification]:
    statuses, stakeholders, platforms = pn.filter_options(rows)
    columns = st.columns([2.6, 2, 2, 2, 2, 1.4], vertical_alignment="bottom")
    search_col, status_col, stakeholder_col, platform_col, reply_col, closed_col = columns
    search = search_col.text_input(
        "Search", placeholder="Publisher, id, contact or platform", key="pn_search"
    )
    status = status_col.selectbox(
        "Status",
        [ANY, *statuses],
        format_func=lambda value: status_label(value) if value else "Any",
        key="pn_status",
    )
    stakeholder = stakeholder_col.selectbox(
        pn.RESPONSIBLE,
        [ANY, *stakeholders],
        format_func=lambda value: value or "Any",
        key="pn_stakeholder",
    )
    platform = platform_col.selectbox(
        pn.PLATFORM,
        [ANY, *platforms],
        format_func=lambda value: value or "Any",
        key="pn_platform",
    )
    reply = reply_col.selectbox(
        pn.REPLY,
        [ANY, *(token for token, _ in pn.REPLY_FILTERS)],
        format_func=pn.reply_filter_label,
        key="pn_reply",
    )
    show_closed = closed_col.toggle("Show closed and excluded", key="pn_show_closed")
    return pn.apply_filters(
        rows,
        search=search,
        status=status or ANY,
        stakeholder=stakeholder or ANY,
        platform=platform or ANY,
        reply=reply or ANY,
        # Choosing "Closed" or "Excluded" in the dropdown is asking to see those rows.
        show_closed=show_closed or status in pn.FINISHED_STATUSES,
    )


def _render_table(ordered: list[PublisherNotification], today: date) -> int | None:
    st.caption(f"{len(ordered):,} publishers. Select a row to open it.")
    return render_table(
        pn.to_dataframe(ordered, today),
        pn.tone_frame(ordered, today),
        columns=pn.COLUMN_SPECS,
        rag_columns=pn.RAG_COLUMNS,
        key=TABLE_KEY,
        empty_message="No publishers match these filters.",
    )


def _render_unmatched_replies() -> None:
    """Where a reply goes when the API cannot match it to a row.

    There is nothing to list here: such a reply is refused and never stored, so the
    dashboard never sees it. The panel exists to say so, because the alternative is a
    steward reading an empty Reply column as proof that a publisher never answered.
    """
    with card("unmatched_replies"):
        st.markdown(f"**{UNMATCHED_TITLE}**")
        st.caption(UNMATCHED_TEXT)
        st.link_button(
            "Open the Jira queue",
            get_settings().jira_queue_url,
            icon=":material/open_in_new:",
        )


def render_detail(row: PublisherNotification, today: date) -> None:
    """The pop-up's body: why the row is flagged, what we know, what they said, the edit
    fields and the email draft."""
    with card("notification_detail"):
        saved = st.session_state.pop(SAVED_KEY, None)
        if saved:
            st.success(saved, icon=":material/check_circle:")
        reasons = pn.alert_reasons(row, today)
        if reasons:
            st.warning(" · ".join(reasons), icon=":material/notifications:")
        if pn.needs_seasonal_check(row):
            st.warning(pn.SEASONAL_CHECK_TEXT, icon=":material/calendar_month:")
        if (mismatch := pn.organisation_mismatch(row)) is not None:
            st.warning(mismatch, icon=":material/warning:")
        st.caption(
            " · ".join(
                [
                    f"Status: {status_label(row.status) if row.status else '—'}",
                    f"{pn.RESPONSIBLE}: {row.stakeholder or '—'}",
                    f"Contact: {row.contact or '—'}",
                    f"Last contacted: {row.date_contacted or '—'}",
                    f"{pn.PLATFORM}: {pn.platform_label(row.provider)}",
                ]
            )
        )
        importance = pn.importance_text(row)
        if importance:
            st.caption(importance)
        if row.notes:
            st.text(row.notes)
        render_reply(row)

        problems = pn.problem_frame(row)
        if problems.empty:
            st.info("No problems are recorded on this row.")
        else:
            st.dataframe(problems, hide_index=True, width="stretch")
        render_edit_fields(row, today)
        render_outcome_fields(row)
       
        draft = draft_publisher_email(row, today, form_url=get_settings().response_form_url)
        render_editable_draft(draft_publisher_email(row, today), key=draft_key(row))


def render_reply(row: PublisherNotification) -> None:
    """What the publisher said on the form, and a link to the ticket holding it.

    Read-only, like everything else about a reply: the steward's fields below it are the
    only part of the row this page can write.
    """
    st.markdown(f"**{pn.REPLY}**")
    if not pn.has_reply(row):
        st.caption("No reply yet. The email links to the form, and an answer lands here.")
        return
    st.caption(" · ".join(f"{label}: {value}" for label, value in pn.reply_facts(row)))
    if row.response_details:
        st.text(row.response_details)
    answers = pn.reply_answer_frame(row)
    if not answers.empty:
        st.dataframe(answers, hide_index=True, width="stretch")
    if row.jira_url:
        st.link_button("Open the ticket", row.jira_url, icon=":material/open_in_new:")


def _prefix(row: PublisherNotification) -> str:
    # Keyed by row and last save: a new row, or a saved one, starts from its stored values.
    return f"pn_edit_{draft_key(row)}"


def render_edit_form(row: PublisherNotification, today: date) -> None:
    """The edit fields and outcomes with Save under them."""
    render_edit_fields(row, today)
    render_outcome_fields(row)
    render_save_button(row, today)


def render_edit_fields(row: PublisherNotification, today: date) -> None:
    """The five steward fields. Not an `st.form`, so Save can sit outside them, in the
    pop-up's fixed footer; Save reads the values back from session state."""
    prefix = _prefix(row)
    st.markdown("**Update this row**")
    status_col, stakeholder_col, contact_col, date_col = st.columns(4)
    status_col.selectbox(
        "Status",
        pn.STATUSES,
        index=pn.STATUSES.index(row.status) if row.status in pn.STATUSES else None,
        format_func=status_label,
        placeholder="Choose a status",
        key=f"{prefix}_status",
    )
    stakeholder_col.text_input(
        pn.RESPONSIBLE, value=row.stakeholder or "", key=f"{prefix}_stakeholder"
    )
    contact_col.text_input("Contact", value=row.contact or "", key=f"{prefix}_contact")
    date_col.date_input(
        "Date contacted",
        value=row.date_contacted,
        max_value=today,
        format="YYYY-MM-DD",
        key=f"{prefix}_date",
    )
    st.text_area("Notes", value=row.notes or "", max_chars=pn.NOTES_MAX, key=f"{prefix}_notes")


def _outcome_lines_key(prefix: str) -> str:
    """Where the outcome editor's current lines are kept for Save, which is drawn later."""
    return f"{prefix}_outcome_lines"


def render_outcome_fields(row: PublisherNotification) -> None:
    """What came of each problem. Shown on closing, once a problem has resolved, or when
    outcomes are already recorded; the lines are kept in session state for Save."""
    prefix = _prefix(row)
    status = st.session_state.get(f"{prefix}_status", row.status) or ""
    if not oc.show_outcomes(row, status):
        st.session_state.pop(_outcome_lines_key(prefix), None)
        return

    st.markdown("**Outcomes**")
    st.caption(
        "Record what came of each problem. Every problem needs a resolution when the row "
        "is closed or excluded, and a resolved problem needs one once the publisher has "
        "been told. Figures are optional: enter the after figure to record a metric. The "
        "before figure starts as the last figure seen."
    )
    contacted = st.session_state.get(f"{prefix}_date", row.date_contacted)
    required = oc.required_keys(
        row, status=status, date_contacted=contacted if isinstance(contacted, date) else None
    )
    labels = [target.label for target in oc.targets(row)]
    needed = [target.label for target in oc.targets(row) if target.key in required]
    if needed:
        st.caption("Needs a resolution: " + "; ".join(needed))
    with st.expander("Where to read the figures"):
        st.markdown(oc.metric_help())
    edited = st.data_editor(
        oc.editor_frame(row),
        key=f"{prefix}_outcomes",
        num_rows="dynamic",
        hide_index=True,
        width="stretch",
        disabled=[oc.RECOVERED],
        column_config={
            oc.PROBLEM: st.column_config.SelectboxColumn(
                oc.PROBLEM, options=labels, required=True, width="large"
            ),
            oc.RESOLUTION: st.column_config.SelectboxColumn(
                oc.RESOLUTION, options=list(oc.RESOLUTION_OPTIONS)
            ),
            oc.METRIC: st.column_config.SelectboxColumn(
                oc.METRIC, options=list(oc.METRIC_OPTIONS), width="medium"
            ),
            oc.BEFORE: st.column_config.NumberColumn(oc.BEFORE, min_value=0),
            oc.AFTER: st.column_config.NumberColumn(oc.AFTER, min_value=0),
            oc.RECOVERED: st.column_config.NumberColumn(
                oc.RECOVERED, help="Worked out from before and after when you save."
            ),
            oc.NOTE: st.column_config.TextColumn(oc.NOTE, max_chars=500),
        },
    )
    st.session_state[_outcome_lines_key(prefix)] = edited.to_dict("records")


def render_save_button(row: PublisherNotification, today: date) -> None:
    """Save the edit fields and save the whole row back."""
    if not st.button("Save", type="primary", key=f"pn_save_{row.id}", width=SAVE_WIDTH):
        return

    prefix = _prefix(row)
    state = st.session_state
    # `date_input` can in principle return a range; this one is a single date or empty.
    picked = state.get(f"{prefix}_date", row.date_contacted)
    contacted = picked if isinstance(picked, date) else None
    status = state.get(f"{prefix}_status", row.status) or ""
    outcomes: list[Any] | None = None
    outcome_errors: list[str] = []
    lines = state.get(_outcome_lines_key(prefix))
    if lines is not None:
        outcomes, outcome_errors = oc.build_outcomes(
            row, lines, status=status, date_contacted=contacted, today=today
        )
    body, errors = pn.apply_edits(
        row,
        status=status,
        stakeholder=state.get(f"{prefix}_stakeholder", row.stakeholder or ""),
        contact=state.get(f"{prefix}_contact", row.contact or ""),
        date_contacted=contacted,
        notes=state.get(f"{prefix}_notes", row.notes or ""),
        today=today,
        outcomes=outcomes,
    )
    if body is None or outcome_errors:
        for error in [*errors, *outcome_errors]:
            st.error(error)
        return

    try:
        repository.update_publisher_notification(body)
    except ApiError as exc:
        render_api_error(exc)
        return

    st.session_state[SAVED_KEY] = f"Saved {row.publisher_name or row.id}."
    # The table selection is kept, so the pop-up reopens on this publisher after the reload.
    st.rerun()


def delete_row(row: PublisherNotification) -> bool:
    """Delete the row, then reload the page. False, with the error shown, if it failed."""
    try:
        repository.delete_publisher_notification(row.id)
    except ApiError as exc:
        render_api_error(exc)
        return False

    st.session_state[FLASH_KEY] = f"Deleted {row.publisher_name or row.id}."
    st.session_state.pop(TABLE_KEY, None)
    st.rerun()
    return True


def _render_actions(row: PublisherNotification, today: date) -> None:
    """The pop-up's fixed footer: Save on the left, Delete on the right."""
    if st.session_state.get(f"pn_confirm_delete_{row.id}"):
        _render_delete(row)
        return
    # Right-aligned row: Delete, then Save at the far right.
    with st.container(horizontal=True, horizontal_alignment="right"):
        _render_delete(row)
        render_save_button(row, today)


def _render_delete(row: PublisherNotification) -> None:
    """Delete, with a confirm step in the same pop-up (Streamlit can't open one pop-up
    inside another). Nothing is removed until the steward confirms."""
    asking = f"pn_confirm_delete_{row.id}"
    if not st.session_state.get(asking):
        if st.button(
            "Delete row", icon=":material/delete:", key=f"{DANGER_PREFIX}_pn_delete_{row.id}"
        ):
            st.session_state[asking] = True
            st.rerun(scope="fragment")
        return

    st.error(
        f"This permanently removes **{row.publisher_name or row.id}** from the notification "
        "list, including its problems and notes. It cannot be undone.",
        icon=":material/warning:",
    )
    cancel_col, delete_col = st.columns(2)
    if cancel_col.button("Cancel", key="pn_delete_cancel", width="stretch"):
        st.session_state.pop(asking, None)
        st.rerun(scope="fragment")
    if delete_col.button("Delete", key=f"{DANGER_PREFIX}_pn_delete_confirm", width="stretch"):
        st.session_state.pop(asking, None)
        delete_row(row)
