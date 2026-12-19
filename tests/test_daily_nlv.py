"""Unit tests for daily closing NLV series (account-allocation-layer tasks 1.1-1.4)."""

from __future__ import annotations

import pytest

from ats.execution import state_api
from ats.memory.store import TradingMemory
from ats.trader import daily_nlv


def _store(tmp_path) -> TradingMemory:
    return TradingMemory(tmp_path / "nlv.sqlite")


_SAMPLE_FLEX_XML = """<?xml version="1.0" encoding="UTF-8"?>
<FlexQueryResponse queryName="ats-nav" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U13198981" fromDate="20251201" toDate="20261208">
      <EquitySummaryInBase>
        <EquitySummaryByReportDateInBase accountId="U13198981" currency="USD" reportDate="20251201" total="210000.00" />
        <EquitySummaryByReportDateInBase accountId="U13198981" currency="USD" reportDate="20260602" total="258000.50" />
        <EquitySummaryByReportDateInBase accountId="U13198981" currency="USD" reportDate="20261207" total="200100.00" />
        <EquitySummaryByReportDateInBase accountId="U13198981" currency="USD" reportDate="20261208" total="199546.00" />
      </EquitySummaryInBase>
      <CashTransactions>
        <CashTransaction accountId="U13198981" type="Deposits/Withdrawals" reportDate="20261207" amount="-10000" fxRateToBase="1" />
      </CashTransactions>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>
"""


def test_parse_and_idempotent_import_flex_xml(tmp_path):
    store = _store(tmp_path)
    rows = daily_nlv.parse_flex_nav_xml(_SAMPLE_FLEX_XML)
    assert len(rows) == 4
    assert rows[1]["trade_date"] == "2026-06-02"
    assert rows[1]["nlv"] == 258000.50
    assert rows[2]["has_cash_flow"] is True
    assert rows[2]["cash_flow_usd"] == -10000.0
    assert rows[3]["nlv"] == 199546.00

    first = daily_nlv.import_rows(store, rows, source="flex_xml")
    assert first["inserted"] == 4
    assert first["updated"] == 0
    assert first["skipped"] == 0

    # Re-importing the exact same statement creates zero duplicates.
    second = daily_nlv.import_rows(store, rows, source="flex_xml")
    assert second["inserted"] == 0
    assert second["updated"] == 0
    assert second["skipped"] == 4
    assert len(daily_nlv.daily_nlv_series(store, account_id="U13198981")) == 4


def test_missing_day_never_forward_filled(tmp_path):
    store = _store(tmp_path)
    daily_nlv.record_close_nlv(store, trade_date="2026-12-07", nlv=200000.0, account_id="U1")
    miss = daily_nlv.record_close_nlv(store, trade_date="2026-12-08", nlv=None, account_id="U1")
    assert miss["status"] == "missing"
    assert miss["nlv"] is None

    summary = state_api.daily_nlv_summary(store, as_of_date="2026-12-08", account_id="U1")
    assert summary["current_status"] == "missing"
    assert summary["current_nlv"] is None
    assert summary["drawdown_frac"] is None
    assert summary["peak_nlv"] == 200000.0
    assert summary["peak_date"] == "2026-12-07"

    # Re-recording missing does not overwrite an existing ok row on 12-07.
    daily_nlv.record_close_nlv(store, trade_date="2026-12-07", nlv=None, account_id="U1")
    s07 = state_api.daily_nlv_summary(store, as_of_date="2026-12-07", account_id="U1")
    assert s07["current_status"] == "ok"
    assert s07["current_nlv"] == 200000.0


def test_peak_rolls_out_after_52_weeks(tmp_path):
    store = _store(tmp_path)
    # Peak on 2025-11-30 is > 364 days before 2026-12-08 (373 days ago -> 53+ weeks).
    daily_nlv.record_close_nlv(store, trade_date="2025-11-30", nlv=300000.0, account_id="U1")
    # In-window peak on 2026-06-02 (189 days ago)
    daily_nlv.record_close_nlv(store, trade_date="2026-06-02", nlv=250000.0, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2026-12-08", nlv=225000.0, account_id="U1")

    summary = state_api.daily_nlv_summary(store, as_of_date="2026-12-08", window_days=364, account_id="U1")
    assert summary["peak_nlv"] == 250000.0
    assert summary["peak_date"] == "2026-06-02"
    assert summary["drawdown_frac"] == pytest.approx(0.10, rel=1e-6)
    assert summary["drawdown_pct"] == pytest.approx(-10.0, rel=1e-6)

    # Exact boundary: 364 days earlier (2025-12-09) is NOT in (t - 364, t]; 363 days earlier (2025-12-10) IS.
    daily_nlv.record_close_nlv(store, trade_date="2025-12-09", nlv=290000.0, account_id="U1")
    s_excl = state_api.daily_nlv_summary(store, as_of_date="2026-12-08", window_days=364, account_id="U1")
    assert s_excl["peak_nlv"] == 250000.0

    daily_nlv.record_close_nlv(store, trade_date="2025-12-10", nlv=280000.0, account_id="U1")
    s_incl = state_api.daily_nlv_summary(store, as_of_date="2026-12-08", window_days=364, account_id="U1")
    assert s_incl["peak_nlv"] == 280000.0
    assert s_incl["peak_date"] == "2025-12-10"


def test_parse_flat_csv_and_activity_csv(tmp_path):
    store = _store(tmp_path)
    flat_csv = "ClientAccountID,ReportDate,Total,DepositsWithdrawals\nU1,20261207,210000,5000\nU1,20261208,199546,0\n"
    f = tmp_path / "nav.csv"
    f.write_text(flat_csv, encoding="utf-8")
    res = daily_nlv.import_statement_file(store, f)
    assert res["inserted"] == 2
    s07 = state_api.daily_nlv_summary(store, as_of_date="2026-12-07", account_id="U1")
    assert s07["has_cash_flow"] is True
    assert s07["cash_flow_usd"] == 5000.0
    s08 = state_api.daily_nlv_summary(store, as_of_date="2026-12-08", account_id="U1")
    assert s08["has_cash_flow"] is False
    assert s08["current_nlv"] == 199546.0


def test_floor_start_date_anchors_first_52w_then_rolls(tmp_path):
    """Scheme 1A: floor_start_date excludes pre-launch peaks during first 52w, then auto-rolls."""
    store = _store(tmp_path)
    # Pre-launch peak on 2026-10-06 ($269,440), strategy launch on 2026-12-18 ($218,971)
    daily_nlv.record_close_nlv(store, trade_date="2026-10-06", nlv=269440.36, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2026-12-18", nlv=218970.93, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2027-03-01", nlv=250000.00, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2027-06-01", nlv=225000.00, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2028-04-01", nlv=235000.00, account_id="U1")

    # 1. On launch day 2026-12-18 with floor_start_date=2026-12-18 -> peak is $218,970.93 (0% dd, NO cash-lock!)
    s_launch = state_api.daily_nlv_summary(
        store, as_of_date="2026-12-18", window_days=364, account_id="U1", floor_start_date="2026-12-18"
    )
    assert s_launch["floor_start_anchor_active"] is True
    assert s_launch["peak_nlv"] == pytest.approx(218970.93)
    assert s_launch["peak_date"] == "2026-12-18"
    assert s_launch["drawdown_frac"] == pytest.approx(0.0)

    # Without floor_start_date (used by Risk L4!) -> still sees full 52w peak $269,440.36 (-18.73%)!
    s_l4 = state_api.daily_nlv_summary(store, as_of_date="2026-12-18", window_days=364, account_id="U1")
    assert s_l4["floor_start_anchor_active"] is False
    assert s_l4["peak_nlv"] == pytest.approx(269440.36)
    assert s_l4["peak_date"] == "2026-10-06"

    # 2. Within first 52w (2027-06-01): uses max over [2026-12-18, 2027-06-01] = $250,000 (ignores 2026-10-06!)
    s_mid = state_api.daily_nlv_summary(
        store, as_of_date="2027-06-01", window_days=364, account_id="U1", floor_start_date="2026-12-18"
    )
    assert s_mid["floor_start_anchor_active"] is True
    assert s_mid["peak_nlv"] == pytest.approx(250000.0)
    assert s_mid["peak_date"] == "2027-03-01"
    assert s_mid["drawdown_frac"] == pytest.approx(0.10)

    # 3. After >52w (2028-04-01): 2027-03-01 peak ($250k) rolls OUT of 364-day window!
    s_roll = state_api.daily_nlv_summary(
        store, as_of_date="2028-04-01", window_days=364, account_id="U1", floor_start_date="2026-12-18"
    )
    assert s_roll["floor_start_anchor_active"] is False
    assert s_roll["peak_nlv"] == pytest.approx(235000.0)
    assert s_roll["peak_date"] == "2028-04-01"
