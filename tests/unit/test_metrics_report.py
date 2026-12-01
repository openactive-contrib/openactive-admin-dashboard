from __future__ import annotations

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import httpx
import pytest

from stewards.api.models import MetricSnapshotRow
from stewards.metrics import report
from stewards.metrics.evaluate import evaluate
from stewards.metrics.register import Unit, get_measure

NOV = date(2026, 11, 1)
OCT = date(2026, 10, 1)
ENV = {"ADMIN_API_BASE_URL": "https://api.example", "ADMIN_API_TOKEN": "t"}


def row(period, source, field, value, denominator=None):
    return MetricSnapshotRow(
        period=period,
        source=source,
        field=field,
        value=value,
        denominator=denominator,
        snapshot_date=period,
    )


ROWS = [
    row(NOV, "schema_compliance", "feeds_no_missing_required", 362, 382),
    row(NOV, "schema_compliance", "feeds_checked", 382),
    row(OCT, "schema_compliance", "feeds_no_missing_required", 340, 380),
    row(OCT, "schema_compliance", "feeds_checked", 380),
    row(NOV, "summary", "feeds", 446),
]


@pytest.fixture
def results():
    return evaluate(ROWS, NOV)


def test_formatting():
    assert report.fmt_value(None, Unit.COUNT) == "n/a"
    assert report.fmt_value(7086000, Unit.COUNT) == "7,086,000"
    assert report.fmt_value(94.76, Unit.PERCENT) == "94.8%"
    assert report.fmt_change(5.29, Unit.PERCENT) == "+5.3 pts"
    assert report.fmt_change(-12, Unit.COUNT) == "-12"
    assert report.fmt_change(None, Unit.COUNT) == "-"


def test_markdown_has_both_tables_and_the_waiting_list(results):
    text = report.build_markdown(NOV, results)
    assert "# KPI report for November 2026" in text
    assert "## KPIs" in text
    assert "## Critical measures" in text
    assert "## Not tracked yet" in text
    kpi6 = next(line for line in text.splitlines() if line.startswith("| KPI6 "))
    assert "94.8%" in kpi6
    assert "off target" in kpi6
    cm6 = next(line for line in text.splitlines() if line.startswith("| CM6 "))
    assert "446" in cm6


def test_missing_measure_says_not_available(results):
    kpi1 = next(r for r in results if r.measure.ref == "KPI1")
    assert report.fmt_status(kpi1) == "not available"


def test_csv_row_matches_header_and_leaves_gaps_blank(results):
    header = report.csv_header(results)
    values = report.csv_row(NOV, results)
    assert len(header) == len(values)
    by_ref = dict(zip(header, values, strict=True))
    assert by_ref["period"] == "2026-11-01"
    assert by_ref["CM6"] == "446"
    assert by_ref["KPI1"] == ""
    assert report._plain(7086000.0) == "7086000"
    assert report._plain(94.7644) == "94.76"


def test_slack_summary(results):
    payload = report.build_slack(NOV, results, "https://dash.example/")
    assert "1 off target" in payload["text"]
    body = json.dumps(payload["blocks"])
    assert "KPI6" in body
    assert "https://dash.example/" in body


def test_kpi6_line_is_flagged():
    line = report._slack_line(evaluate(ROWS, NOV, [get_measure("KPI6")])[0])
    assert line.startswith(":warning:")


def _fake_store(monkeypatch) -> None:
    monkeypatch.setattr(
        report, "_fetch_metric_snapshots", lambda *a, **k: SimpleNamespace(data=tuple(ROWS))
    )


def test_dry_run_posts_nothing(monkeypatch, capsys):
    _fake_store(monkeypatch)
    code = report.run(ENV, now=datetime(2026, 12, 2, tzinfo=UTC), dry_run=True)
    assert code == 0
    out = capsys.readouterr().out
    assert "KPI report for November 2026" in out
    assert "period," in out


def test_run_posts_to_slack(monkeypatch):
    _fake_store(monkeypatch)
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, text="ok")

    code = report.run(
        {**ENV, "SLACK_WEBHOOK_URL": "https://hooks.example/x"},
        now=datetime(2026, 12, 2, tzinfo=UTC),
        slack_transport=httpx.MockTransport(handler),
    )
    assert code == 0
    assert len(sent) == 1


def test_needs_a_webhook_unless_dry_run(monkeypatch):
    _fake_store(monkeypatch)
    with pytest.raises(report.MissingConfig):
        report.run(ENV, now=datetime(2026, 12, 2, tzinfo=UTC))
