"""FactSet layout and wording changes seen in the 2026-11-20 and 2026-12-04 reports (fixed 2026-12-07)."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from ats.data.sources.factset_chart_values import GridCandidates, GridValue
from ats.data.sources.factset_earnings_insight import FactSetPDF, PDFPage
from ats.data.sources.factset_earnings_text import extract_index_text_semantic, extract_valuation, new_extraction_run
from ats.data.sources.factset_report_layout import ChartLocation, _inherit_guidance_page_period, load_layout_policy
from ats.data.sources.factset_table_mapping import map_table

KNOWN = datetime(2026, 12, 7, tzinfo=timezone.utc)


def _doc(*texts: str) -> FactSetPDF:
    pages, start = [], 0
    for n, text in enumerate(texts, 1):
        pages.append(PDFPage(n, text, start, start + len(text), text[:30]))
        start += len(text) + 2
    return FactSetPDF(report_date=date(2026, 12, 4), title="FactSet Earnings Insight", page_count=len(pages),
                      pages=tuple(pages), images=(), text="\n\n".join(texts), text_hash="t", pdf_hash="p")


def test_trailing_pe_average_equal_to_is_read():
    text = ("EARNINGS INSIGHT FactSet December 4, 2026 Key Metrics The trailing 12-month P/E ratio is 23.7, which is "
            "below the 5-year average of 24.4 but equal to the 10-year average of 23.7.")
    doc = _doc(text)
    run = new_extraction_run(doc, document_id="d", version_id="d@1", known_at=KNOWN)
    metrics = {c.metric_id: c.value for c in extract_valuation(doc, run).candidates}
    assert metrics["valuation.trailing_pe.average_5y"] == pytest.approx(24.4)
    assert metrics["valuation.trailing_pe.average_10y"] == pytest.approx(23.7)


def test_a_closed_historical_window_is_not_the_current_bottom_up_eps():
    title = ("EARNINGS INSIGHT FactSet December 4, 2026 Key Metrics Earnings Scorecard: For Q3 2026 "
             "Earnings Growth: For Q4 2026, the estimated earnings growth rate is 8.1%.")
    topic = ("EARNINGS INSIGHT Topic of the Week The Q4 bottom-up EPS estimate (which is an "
             "aggregation of the median EPS estimates for Q 4 for all the companies in the index) increased by 1.6% "
             "(to $95.05 from $93.52) from September 30 to November 30. In a typical quarter analysts cut.")
    current = ("Q4 Bottom-Up EPS Estimate: 1.5% Increase Since September 30 The Q4 bottom-up EPS estimate (which is "
               "an aggregation of the median Q 4 earnings estimates) has increased by 1.5% (to $94.94 from $93.52) "
               "since September 30.")
    run = extract_index_text_semantic(_doc(title, topic, current), document_id="d", version_id="d@1", known_at=KNOWN)
    values = [c.value for c in run.candidates if c.metric_id == "earnings.bottom_up_eps"]
    assert values == [pytest.approx(94.94)]


def test_a_swatch_read_as_hash_does_not_hide_the_current_quarter_margin():
    chart = ChartLocation(21, 1, 'a' * 64, 'S&P 500 Net Profit Margins: Q326 vs. Q325', (.1, .1, .8, .2),
                          ('net_profit_margin',), ('2026Q3',), 'target_quarter', '', 'located', (), ())
    cells = (GridValue('GICS_45', 'Information Tech.', '| #Q326', '32.9%', '32.9', 'percent', (0, 0, 1, 1), (0, 0, 1, 1)),
             GridValue('GICS_45', 'Information Tech.', '| Q325', '27.5%', '27.5', 'percent', (0, 0, 1, 1), (0, 0, 1, 1)))
    values, reasons = map_table(GridCandidates(chart, cells, ()), load_layout_policy())
    assert not reasons and [(v.column, v.value) for v in values] == [('net_margin', Decimal('32.9'))]


def _guidance(page, title, periods, status='located', reasons=()):
    return ChartLocation(page, 1, 'h', title, (0, 0, 0, 0), ('eps_guidance',), periods,
                         'target_quarter' if periods else '', '', status, reasons, ())


def test_the_fy_titled_share_chart_on_the_quarter_page_takes_the_quarter():
    count = _guidance(22, 'Number (#) of S&P 500 Cos. with Q4 Positive & Negative Guidance', ('2026Q4',))
    share = _guidance(22, 'Percentage (%) of S&P 500 Cos. with FY Positive & Negative Guidance', (),
                      status='pending_review', reasons=('target_period_unresolved',))
    out = _inherit_guidance_page_period([count, share], {22: 'EARNINGS INSIGHT Q4 2026: Guidance ...'})
    assert (out[1].status, out[1].periods, out[1].period_basis) == ('located', ('2026Q4',), 'target_quarter')
    # without the page heading naming the quarter it stays unresolved
    kept = _inherit_guidance_page_period([count, share], {22: 'EARNINGS INSIGHT Guidance ...'})
    assert kept[1].status == 'pending_review'


def test_reporting_coverage_takes_the_scorecard_quarter_not_the_growth_quarter():
    # 2026-12-04: the scorecard still covers Q3 while growth has moved on to Q4.
    title = ("EARNINGS INSIGHT FactSet December 4, 2026 Key Metrics Earnings Scorecard: For Q3 2026 (with 99% of "
             "S&P 500 companies reporting actual results), 85% of S&P 500 companies have reported a positive EPS "
             "surprise. Earnings Growth: For Q4 2026, the estimated earnings growth rate is 8.1%.")
    contents = "Table of Contents Earnings & Revenue Scorecard Earnings Growth Forward Estimates & Valuation"
    run = extract_index_text_semantic(_doc(title, contents), document_id="d", version_id="d@1", known_at=KNOWN)
    coverage = [(c.period.value, c.value) for c in run.candidates if c.metric_id == "earnings.reporting.coverage"]
    assert coverage == [("2026Q3", pytest.approx(0.99))]


def test_the_macro_backdrop_reads_the_current_quarter_not_a_calendar_year():
    # 2026-12-04: "2027" sorts above "2026Q4" as text, so the backdrop read CY27 growth 16.5% as the quarter's 29.5%.
    from ats.data.products.earnings_insight import (
        EarningsInsightObservation, EarningsInsightReport, EarningsInsightSnapshot, to_earnings_backdrop)

    def obs(metric, period, value, basis="target_quarter"):
        return EarningsInsightObservation(observation_id=f"{metric}:{period}", entity_id="SP500", metric_id=metric,
                                          period=period, period_basis=basis, value=value, unit="ratio",
                                          estimate_state="estimated", known_at=KNOWN)

    index = {}
    for item in (obs("earnings.eps.yoy_growth", "2026Q3", 0.334), obs("earnings.eps.yoy_growth", "2026Q4", 0.295),
                 obs("earnings.eps.yoy_growth", "2026", 0.344, "calendar_year"),
                 obs("earnings.eps.yoy_growth", "2027", 0.165, "calendar_year"),
                 obs("earnings.reporting.coverage", "2026Q3", 0.99)):
        index.setdefault(item.period, {})[item.metric_id] = item
    snapshot = EarningsInsightSnapshot(report=EarningsInsightReport(report_date=date(2026, 12, 4)), index=index)
    backdrop = to_earnings_backdrop(snapshot)
    assert (backdrop.quarter, backdrop.growth_pct) == ("Q4 2026", pytest.approx(29.5))
    assert backdrop.pct_reported == pytest.approx(99.0)
