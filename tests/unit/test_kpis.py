from __future__ import annotations

import csv
import io
from datetime import date

import pytest

from stewards.api.models import MetricSnapshotRow
from stewards.metrics import report
from stewards.metrics.evaluate import evaluate
from stewards.metrics.register import Kind, get_measure
from stewards.monitors import kpis

NOV = date(2026, 11, 1)
OCT = date(2026, 10, 1)


def row(period, source, field, value, denominator=None):
    return MetricSnapshotRow(
        period=period,
        source=source,
        field=field,
        value=value,
        denominator=denominator,
        snapshot_date=period,
    )


ROWS = (
    row(NOV, "data_quality", "required_properties_completeness", 94.7644),
    row(OCT, "data_quality", "required_properties_completeness", 89.4737),
    row(NOV, "summary", "feeds", 446),
)


def test_periods_newest_first_and_unique():
    assert kpis.periods(ROWS) == (NOV, OCT)
    assert kpis.periods(()) == ()


def test_tabs_hold_only_tracked_measures_of_their_kind():
    results = evaluate(ROWS, NOV)
    for kind, _ in kpis.TABS:
        picked = kpis.tracked_of(results, kind)
        assert picked
        assert all(r.measure.tracked for r in picked)
        assert all(r.measure.kind is kind for r in picked)


def kpi(ref, rows=ROWS):
    return evaluate(rows, NOV, [get_measure(ref)])[0]


def test_kpi6_card_reads_plainly():
    r = kpi("KPI6")
    assert kpis.tile_value(r) == "94.8%"
    assert kpis.status_badge(r) == ("Below target", "orange")
    assert kpis.change_line(r) == ":green[▲ +5.3 points since October]"
    assert kpis.bar_fill(r) == pytest.approx(0.9975, abs=0.001)
    assert kpis.target_text(r) == "Target 95.0% · 0.2 points to go"
    assert kpis.footer_text(r) == "Recorded 1 Nov 2026 · does not change"


def test_a_missing_figure_says_so_and_draws_an_empty_bar():
    r = kpi("KPI1")
    assert kpis.tile_value(r) == "—"
    assert kpis.status_badge(r) == ("No data yet", "gray")
    assert kpis.change_line(r) == "Not recorded this month"
    assert kpis.bar_fill(r) == 0.0
    assert kpis.footer_text(r) == "Not recorded yet"


def test_no_target_draws_an_empty_bar():
    r = kpi("CM6")
    assert kpis.change_line(r) == "First month recorded"
    assert kpis.status_badge(r) is None
    assert kpis.bar_fill(r) == 0.0
    assert kpis.target_text(r) == "No target set"


def test_a_fall_is_good_news_when_lower_is_better():
    cm13 = get_measure("CM13")
    rows = [row(p, s.source, s.field, v) for p, v in ((NOV, 1), (OCT, 2)) for s in cm13.fields]
    assert kpis.change_line(evaluate(rows, NOV, [cm13])[0]).startswith(":green[▼")


def test_four_kpis_fit_one_row():
    assert kpis.columns_for(4) == 4
    assert kpis.columns_for(6) == 3


def test_not_tracked_frame_lists_every_waiting_measure():
    results = evaluate(ROWS, NOV)
    frame = kpis.not_tracked_frame(results)
    assert len(frame) == sum(1 for r in results if not r.measure.tracked)
    assert frame["Why"].map(bool).all()


def test_history_keeps_gaps_and_runs_oldest_first():
    frame = kpis.history(ROWS, get_measure("CM6"))
    assert [m.date() for m in frame["Month"]] == [OCT, NOV]
    assert frame["Value"].isna().tolist() == [True, False]
    assert frame["Figure"].tolist() == ["n/a", "446"]
    table = kpis.history_table(frame)
    assert table["Month"].tolist() == ["November 2026", "October 2026"]


def test_history_csv_has_a_row_per_month_and_matches_the_report_header():
    lines = list(csv.reader(io.StringIO(kpis.history_csv(ROWS))))
    assert lines[0] == kpis.csv_header()
    assert lines[0] == report.csv_header(evaluate(ROWS, NOV))
    assert [line[0] for line in lines[1:]] == ["2026-10-01", "2026-11-01"]


def test_history_csv_with_no_data_is_just_the_header():
    assert kpis.history_csv(()).strip() == ",".join(kpis.csv_header())


def test_markdown_is_the_report_for_that_month():
    assert kpis.markdown(ROWS, NOV) == report.build_markdown(NOV, evaluate(ROWS, NOV))
    assert Kind.KPI  # register import stays in use


def test_months_with_only_untracked_figures_are_left_out():
    crawl_only = row(date(2026, 9, 1), "ecosystem_growth", "datasets_crawled", 1200)
    assert kpis.periods((*ROWS, crawl_only)) == (NOV, OCT)


PUBLIC = (
    row(NOV, "feed_quality", "total_future_opportunity_items", 7068622),
    row(NOV, "analytics_summary", "number_of_opportunities", 678261),
)


def test_the_public_view_swaps_the_figure():
    own = kpi("KPI1", PUBLIC)
    assert kpis.tile_value(own) == "7,068,622"
    other = kpis.viewed(PUBLIC, own, kpis.OTHER_VIEW)
    assert kpis.tile_value(other) == "678,261"
    assert other.measure.ref == "Public"
    assert other.measure.target is None


def test_an_untouched_control_leaves_the_measure_alone():
    own = kpi("KPI1", PUBLIC)
    assert kpis.viewed(PUBLIC, own, None) is own
    assert kpis.viewed(PUBLIC, own, kpis.OWN_VIEW) is own
    assert kpis.viewed(PUBLIC, kpi("KPI6"), kpis.OTHER_VIEW) is not None


def test_only_a_measure_with_a_comparison_offers_views():
    assert kpis.view_options(kpi("KPI1", PUBLIC)) == (kpis.OWN_VIEW, kpis.OTHER_VIEW)
    assert kpis.view_options(kpi("KPI6")) == ()


def test_only_the_other_count_names_itself():
    own = kpi("KPI1", PUBLIC)
    assert kpis.scope_note(own, kpis.OWN_VIEW) is None
    assert kpis.scope_note(own, None) is None
    expected = "One per session or facility use"
    assert kpis.scope_note(own, kpis.OTHER_VIEW) == expected
    assert kpis.scope_note(kpi("KPI6"), kpis.OTHER_VIEW) is None


def test_the_control_explains_each_option():
    own = kpi("KPI1", PUBLIC)
    assert len(kpis.view_captions(own)) == len(kpis.view_options(own))
    assert kpis.view_captions(kpi("KPI6")) == ()


def test_the_public_view_shows_a_dash_when_the_figure_is_missing():
    own = kpi("KPI1", PUBLIC)
    assert kpis.tile_value(kpis.viewed((), own, kpis.OTHER_VIEW)) == kpis.NO_FIGURE
    nulled = (PUBLIC[0], row(NOV, "analytics_summary", "number_of_opportunities", None))
    assert kpis.viewed(nulled, kpi("KPI1", nulled), kpis.OTHER_VIEW).value is None


def test_the_history_popup_can_find_the_stand_in():
    assert kpis.measure_for("Public").ref == "Public"
    assert kpis.measure_for("KPI1").ref == "KPI1"


def test_the_tooltip_explains_both_figures():
    explain = kpis.figure_help(kpi("KPI1", PUBLIC))
    assert explain is not None
    assert "time slots" in explain


def test_a_card_with_no_comparison_falls_back_to_its_own_definition():
    """Every figure says what it counts; three of them would otherwise differ by name
    alone."""
    explain = kpis.figure_help(kpi("KPI6"))
    assert explain is not None
    assert "Required fields only" in explain
