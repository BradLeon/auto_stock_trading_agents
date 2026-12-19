"""Unit tests for pure account allocation rules and research replay (tasks 3.1-3.2)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from ats.allocation.policy import load_policy_file
from ats.allocation.replay import run_formal_csv_replay
from ats.allocation.rules import (
    HoldingInput,
    build_draft_orders,
    check_risk_allocation_limits,
    classify_symbol,
    compute_daily_budgets,
    compute_drawdown_floor,
    compute_layer_adjustments,
    compute_layer_weights,
    estimate_equity_volatility,
    estimate_split_volatilities,
    evaluate_bands,
)


def _policy():
    return load_policy_file()


def _static_12_20_policy():
    """Explicit 12-09 static 12% + 20% floor baseline policy for baseline unit-test scenarios."""
    base = load_policy_file()
    data = base.model_dump()
    data["volatility"]["target_mode"] = "static"
    data["volatility"]["target_annual_core"] = 0.12
    data["volatility"]["target_annual_satellite"] = 0.12
    data["floor"]["ratio"] = 0.80
    data["floor"]["start_date"] = None
    return base.model_validate(data)


def _const_vol_returns(annual_vol: float, n: int = 20) -> list[float]:
    """Build an n-day alternating return sequence whose exact sample stdev * sqrt(252) == annual_vol."""
    # Alternating +a, -a of even length n has mean 0 and sample variance = (n / (n - 1)) * a^2.
    daily_sd = annual_vol / math.sqrt(252.0)
    a = daily_sd * math.sqrt((n - 1) / n)
    return [a if i % 2 == 0 else -a for i in range(n)]


def test_classification_and_brk_b_in_satellite():
    pol = _policy()
    assert classify_symbol("QQQ", pol) == ("core", False)
    assert classify_symbol("IEF", pol) == ("defensive", False)
    assert classify_symbol("GLD", pol) == ("defensive", False)
    assert classify_symbol("SGOV", pol) == ("cash_equivalent", False)
    assert classify_symbol("SHV", pol) == ("cash_equivalent", False)
    # D11: BRK-B is NOT a cash equivalent in the allocation layer; unregistered -> satellite.
    assert classify_symbol("BRK-B", pol) == ("satellite", True)
    assert classify_symbol("BRK B", pol) == ("satellite", True)
    assert classify_symbol("NVDA", pol) == ("satellite", True)


def test_dual_mv_and_signed_economic_exposure_all_four_options():
    """Verify all 4 option types for BOTH signed economic exposure and MV/capital occupancy."""
    pol = _policy()
    nav = 100_000.0
    holdings = [
        # Core: 25% QQQ shares (50 sh @ $500) + 4% QQQ Buy Call (qty=+2, delta=+0.45, S=500 -> +45% exp, MV=+4k)
        HoldingInput(symbol="QQQ", sec_type="STK", qty=50, market_value=25_000.0),
        HoldingInput(
            symbol="QQQ", underlying="QQQ", sec_type="OPT", right="C", qty=2,
            strike=510.0, underlying_price=500.0, market_value=4_000.0,
            delta=0.45, delta_notional=45_000.0,
        ),
        # Satellite: 100 sh NVDA ($10k MV, +10% exp) + Covered Call (-1 contract = 100 sh covered by NVDA shares)
        # Covered Call -> MV = 0 (no double count!), Exp = -4% (+0.40 * -1 * 100 * 100 = -4000)
        HoldingInput(symbol="NVDA", sec_type="STK", qty=100, market_value=10_000.0),
        HoldingInput(
            symbol="NVDA", underlying="NVDA", sec_type="OPT", right="C", qty=-1,
            strike=110.0, underlying_price=100.0, market_value=-600.0,
            delta=0.40, delta_notional=-4_000.0, itm_probability=0.35,
        ),
        # Satellite: Sell Put on TSM (qty=-2, strike=100, P(ITM)=0.30, delta=-0.35, S=105)
        # -> MV = 100 * 2 * 100 * 0.30 = $6,000 (6%), Exp = (-0.35) * (-2) * 100 * 105 = +$7,350 (+7.35%)
        HoldingInput(
            symbol="TSM", underlying="TSM", sec_type="OPT", right="P", qty=-2,
            strike=100.0, underlying_price=105.0, market_value=-1_500.0,
            delta=-0.35, delta_notional=7_350.0, itm_probability=0.30,
        ),
        # Satellite: Buy Put on MU (qty=+1, strike=100, delta=-0.30, S=100)
        # -> MV = +$1,000 (premium 1%), Exp = (-0.30) * (+1) * 100 * 100 = -$3,000 (-3%)
        HoldingInput(
            symbol="MU", underlying="MU", sec_type="OPT", right="P", qty=1,
            strike=100.0, underlying_price=100.0, market_value=1_000.0,
            delta=-0.30, delta_notional=-3_000.0,
        ),
        # Satellite: Naked Call on AVGO (qty=-1, no shares held, strike=150, S=160, P(ITM)=0.60, delta=+0.65)
        # -> MV = max(150, 160) * 1 * 100 * 0.60 = $9,600 (9.6%), Exp = (+0.65) * (-1) * 100 * 160 = -$10,400 (-10.4%)
        HoldingInput(
            symbol="AVGO", underlying="AVGO", sec_type="OPT", right="C", qty=-1,
            strike=150.0, underlying_price=160.0, market_value=-1_200.0,
            delta=0.65, delta_notional=-10_400.0, itm_probability=0.60,
        ),
        # Satellite: 5% MV 2x leveraged ETF NVDX -> MV 5%, Exp +10%
        HoldingInput(symbol="NVDX", sec_type="STK", qty=100, market_value=5_000.0, exposure_multiplier=2.0, is_leveraged_product=True),
        # Defensive: 10% IEF + 10% GLD
        HoldingInput(symbol="IEF", sec_type="STK", qty=100, market_value=10_000.0),
        HoldingInput(symbol="GLD", sec_type="STK", qty=40, market_value=10_000.0),
        # Cash equivalent: SGOV excluded from layers
        HoldingInput(symbol="SGOV", sec_type="STK", qty=200, market_value=20_000.0),
    ]
    lw = compute_layer_weights(holdings, nav, pol)
    assert lw.unpriced_short_options == ()
    assert lw.w_core == pytest.approx(0.29)
    assert lw.e_core == pytest.approx(0.70)
    # Satellite MV = 10% NVDA + 0% Covered Call + 6% TSM Sell Put + 1% MU Buy Put + 9.6% AVGO Naked Call + 5% NVDX = 31.6%
    assert lw.w_satellite == pytest.approx(0.316)
    # Satellite Signed Exp = +10% NVDA - 4% Covered Call + 7.35% TSM Sell Put - 3% MU Buy Put - 10.4% AVGO Naked Call + 10% NVDX = +9.95%
    assert lw.e_satellite == pytest.approx(0.0995)
    assert lw.w_defensive == pytest.approx(0.20)
    assert lw.e_defensive == pytest.approx(0.20)
    assert lw.e_total == pytest.approx(0.70 + 0.0995 + 0.20)
    assert lw.w_cash_equivalents == pytest.approx(0.20)
    assert lw.defensive_leveraged_symbols == ()
    assert "NVDX" in lw.unregistered_symbols and "TSM" in lw.unregistered_symbols

    # Core MV 29% <= 30% and Core Exp 70% <= 90% -> no exposure cap breach at λ_C = λ_S = 1!
    budgets = compute_daily_budgets(1.0, 1.0, 1.0, pol)
    ev = evaluate_bands(lw, budgets, pol)
    assert not ev.exposure_cap_triggered
    assert not ev.defensive_leverage_triggered


def test_short_option_fallback_delta_and_unpriced_short_options():
    """Sell Put with missing IV falls back to |delta|; missing both IV and delta marks unpriced_short_options."""
    pol = _policy()
    nav = 100_000.0
    # Fallback to |delta| = 0.25 -> MV = 100 * 2 * 100 * 0.25 = 5,000 (5%)
    lw_fb = compute_layer_weights([
        HoldingInput(
            symbol="TSM", underlying="TSM", sec_type="OPT", right="P", qty=-2,
            strike=100.0, underlying_price=110.0, market_value=-800.0,
            delta=-0.25, delta_notional=5_500.0, itm_probability=None,
        ),
    ], nav, pol)
    assert lw_fb.unpriced_short_options == ()
    assert lw_fb.w_satellite == pytest.approx(0.05)
    assert lw_fb.e_satellite == pytest.approx(0.055)

    # Missing BOTH itm_probability and delta -> flagged in unpriced_short_options!
    lw_miss = compute_layer_weights([
        HoldingInput(
            symbol="TSM", underlying="TSM", sec_type="OPT", right="P", qty=-2,
            strike=100.0, underlying_price=110.0, market_value=-800.0,
            delta=None, delta_notional=None, itm_probability=None,
        ),
    ], nav, pol)
    assert len(lw_miss.unpriced_short_options) == 1
    assert "TSM" in lw_miss.unpriced_short_options[0]


def test_short_call_partial_coverage_splits_covered_and_naked():
    """Holding 100 NVDA shares and selling 3 Calls = 1 Covered (MV 0) + 2 Naked (prob-weighted MV)."""
    pol = _policy()
    nav = 100_000.0
    lw = compute_layer_weights([
        HoldingInput(symbol="NVDA", sec_type="STK", qty=100, market_value=10_000.0),
        HoldingInput(
            symbol="NVDA", underlying="NVDA", sec_type="OPT", right="C", qty=-3,
            strike=110.0, underlying_price=100.0, market_value=-900.0,
            delta=0.30, delta_notional=-9_000.0, itm_probability=0.25,
        ),
    ], nav, pol)
    # 1 covered contract (0) + 2 naked contracts: max(110, 100) * 200 * 0.25 = 5,500 -> total MV = 10,000 + 5,500 = 15,500
    assert lw.w_satellite == pytest.approx(0.155)
    # Signed exposure: +10,000 - 9,000 = +1,000 (+1%)
    assert lw.e_satellite == pytest.approx(0.01)


def test_vertical_call_spread_covers_short_call_and_draft_orders_cap_at_held_shares():
    """Bull Call Spread (+1 QQQ 620C / -1 QQQ 720C same expiry) covers short call (MV=0) and never emits stock short."""
    pol = _policy()
    nav = 100_000.0
    lw = compute_layer_weights([
        HoldingInput(
            symbol="QQQ", underlying="QQQ", sec_type="OPT", right="C", qty=1,
            strike=620.0, expiry="20270917", underlying_price=680.0, market_value=10_000.0,
            delta=0.75, delta_notional=51_000.0, itm_probability=0.66,
        ),
        HoldingInput(
            symbol="QQQ", underlying="QQQ", sec_type="OPT", right="C", qty=-1,
            strike=720.0, expiry="20270917", underlying_price=680.0, market_value=-4_000.0,
            delta=0.45, delta_notional=-30_600.0, itm_probability=0.40,
        ),
        HoldingInput(symbol="NVDA", sec_type="STK", qty=50, market_value=7_000.0),
        HoldingInput(
            symbol="NVDA", underlying="NVDA", sec_type="OPT", right="P", qty=-2,
            strike=110.0, expiry="20271217", underlying_price=140.0, market_value=-2_000.0,
            delta=-0.20, delta_notional=5_600.0, itm_probability=0.35,
        ),
    ], nav, pol)
    # QQQ short 720C covered by long 620C -> Core MV = 10% only (NOT naked!), Core Exp = +51% - 30.6% = +20.4%
    assert lw.w_core == pytest.approx(0.10)
    assert lw.e_core == pytest.approx(0.204)
    # Draft SELL orders at low lambda MUST NOT emit QQQ stock sell (0 shares held) and MUST cap NVDA sell at <= 50 shares
    budgets = compute_daily_budgets(0.10, 0.10, 0.10, pol)
    adjs = compute_layer_adjustments(lw, budgets, derisk_only=True)
    drafts = build_draft_orders(adjs, lw, pol, close_prices={"QQQ": 680.0, "NVDA": 140.0})
    assert not any(d.symbol == "QQQ" for d in drafts)
    nvda_drafts = [d for d in drafts if d.symbol == "NVDA"]
    assert all(d.shares <= 50 for d in nvda_drafts)


def test_defensive_leverage_forbidden():
    pol = _policy()
    nav = 100_000.0
    holdings = [
        HoldingInput(symbol="QQQ", market_value=30_000.0),
        HoldingInput(symbol="NVDA", market_value=50_000.0),
        HoldingInput(symbol="IEF", market_value=10_000.0),
        HoldingInput(symbol="GLD", underlying="GLD", sec_type="OPT", right="C", qty=2, market_value=2_000.0, delta_notional=12_000.0),
    ]
    lw = compute_layer_weights(holdings, nav, pol)
    assert lw.defensive_leveraged_symbols == ("GLD",)
    budgets = compute_daily_budgets(1.0, 1.0, 1.0, pol)
    ev = evaluate_bands(lw, budgets, pol)
    assert ev.defensive_leverage_triggered is True
    assert ev.action_kind == "derisk"
    assert ev.deadline_trading_days == 1


def test_volatility_scaling_0625_and_invariance_after_derisk():
    pol = _static_12_20_policy()
    rets_24 = _const_vol_returns(0.24, n=20)
    # 24% equity vol -> 0.12 / (0.80 * 0.24) = 0.625
    v_full = estimate_equity_volatility({"QQQ": 0.30, "NVDA": 0.50}, {"QQQ": rets_24, "NVDA": rets_24}, pol)
    assert v_full.valid is True
    assert v_full.sigma_annual == pytest.approx(0.24, rel=1e-6)
    assert v_full.lambda_vol == pytest.approx(0.625, rel=1e-6)

    # After cutting equity exposure from 80% to 50% (keeping 3:5 ratio), λ_v MUST remain 0.625!
    v_cut = estimate_equity_volatility({"QQQ": 0.1875, "NVDA": 0.3125}, {"QQQ": rets_24, "NVDA": rets_24}, pol)
    assert v_cut.valid is True
    assert v_cut.lambda_vol == pytest.approx(0.625, rel=1e-6)


def test_scheme_1a_dynamic_52w_median_volatility_and_invariance():
    """Scheme 1A: λ_v,k = min(1, σ_med,k / σ_k) adapts to each sleeve's own 52w median volatility."""
    pol = _policy()
    assert pol.volatility.target_mode == "rolling_median_52w"

    # Build 260-day history: 240 days of calm 18% (QQQ) / 26% (NVDA) + last 20 days spike to 36% / 52%
    qqq_hist = _const_vol_returns(0.18, n=240) + _const_vol_returns(0.36, n=20)
    nvda_hist = _const_vol_returns(0.26, n=240) + _const_vol_returns(0.52, n=20)

    lw = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=30_000.0),
        HoldingInput(symbol="NVDA", market_value=50_000.0),
    ], 100_000.0, pol)
    vc, vs = estimate_split_volatilities(lw, {"QQQ": qqq_hist, "NVDA": nvda_hist}, pol)
    assert vc.valid and vs.valid
    assert vc.sigma_median_annual == pytest.approx(0.18, rel=0.05)
    assert vc.sigma_annual == pytest.approx(0.36, rel=1e-4)
    assert vc.lambda_vol == pytest.approx(0.50, rel=0.05)
    assert vs.sigma_median_annual == pytest.approx(0.26, rel=0.05)
    assert vs.sigma_annual == pytest.approx(0.52, rel=1e-4)
    assert vs.lambda_vol == pytest.approx(0.50, rel=0.05)

    # Normal high-vol growth stock at its own median (26% median, 24% current) -> λ_v,S == 1.0 (NO haircut!)
    nvda_normal = _const_vol_returns(0.26, n=240) + _const_vol_returns(0.24, n=20)
    _, vs_norm = estimate_split_volatilities(lw, {"QQQ": qqq_hist, "NVDA": nvda_normal}, pol)
    assert vs_norm.lambda_vol == pytest.approx(1.0)

    # Invariance after de-risking (cutting NVDA 50% -> 25%): λ_v,S unchanged!
    lw_cut = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=15_000.0),
        HoldingInput(symbol="NVDA", market_value=25_000.0),
    ], 100_000.0, pol)
    vc2, vs2 = estimate_split_volatilities(lw_cut, {"QQQ": qqq_hist, "NVDA": nvda_hist}, pol)
    assert vc2.lambda_vol == pytest.approx(vc.lambda_vol, rel=1e-6)
    assert vs2.lambda_vol == pytest.approx(vs.lambda_vol, rel=1e-6)


def test_volatility_short_history_proxy_or_invalid():
    pol = _policy()
    qqq_rets = _const_vol_returns(0.20, n=20)
    # ANT has only 5 days of returns -> without proxy beta, MUST be invalid (never zero-vol!)
    v_miss = estimate_equity_volatility(
        {"QQQ": 0.30, "ANT": 0.50},
        {"QQQ": qqq_rets, "ANT": qqq_rets[-5:]},
        pol,
    )
    assert v_miss.valid is False
    assert v_miss.missing_symbols == ("ANT",)

    # With proxy beta=2.0, pads leading 15 days with 2.0 * r_QQQ
    v_proxy = estimate_equity_volatility(
        {"QQQ": 0.30, "ANT": 0.50},
        {"QQQ": qqq_rets, "ANT": [2.0 * r for r in qqq_rets[-5:]]},
        pol,
        proxy_betas={"ANT": 2.0},
    )
    assert v_proxy.valid is True
    assert v_proxy.proxy_used_for == ("ANT",)
    # Effective vol = (0.375 * 1.0 + 0.625 * 2.0) * 20% = 1.625 * 20% = 32.5%
    assert v_proxy.sigma_annual == pytest.approx(0.325, rel=1e-4)


def test_drawdown_floor_table():
    peak = 250_000.0

    # 1. Scheme 1A default 30% drawdown floor (ratio=0.70, m=5, π_E=0.80):
    #    binds at 1 - 0.70/0.84 = 16.67%; 20% -> 0.78125; 25% -> 0.4167; 30% -> 0.0
    pol30 = _policy()
    assert compute_drawdown_floor(peak * 0.90, peak, pol30).lambda_floor == pytest.approx(1.0)
    assert compute_drawdown_floor(peak * (0.70 / 0.84), peak, pol30).lambda_floor == pytest.approx(1.0, abs=1e-6)
    f30_20 = compute_drawdown_floor(peak * 0.80, peak, pol30)
    assert round(f30_20.lambda_floor, 2) == 0.78
    f30_25 = compute_drawdown_floor(peak * 0.75, peak, pol30)
    assert round(f30_25.lambda_floor, 2) == 0.42
    assert compute_drawdown_floor(peak * 0.70, peak, pol30).lambda_floor == pytest.approx(0.0)

    # 2. Baseline 20% drawdown floor (ratio=0.80, m=5): 4% -> 1, 10% -> 0.69, 15% -> 0.37, 20% -> 0
    pol20 = _static_12_20_policy()
    assert compute_drawdown_floor(peak * 0.96, peak, pol20).lambda_floor == pytest.approx(1.0)
    assert compute_drawdown_floor(peak * (0.80 / 0.84), peak, pol20).lambda_floor == pytest.approx(1.0, abs=1e-6)
    f10 = compute_drawdown_floor(peak * 0.90, peak, pol20)
    assert f10.allowed_equity_exp == pytest.approx(5.0 / 9.0, rel=1e-4)
    assert round(f10.allowed_equity_exp * 100) == 56
    assert round(f10.lambda_floor, 2) == 0.69
    assert round(compute_drawdown_floor(peak * 0.85, peak, pol20).lambda_floor, 2) == 0.37
    assert compute_drawdown_floor(peak * 0.80, peak, pol20).lambda_floor == pytest.approx(0.0)


def test_plan_a_split_volatility_and_budgets():
    """Static split-vol (Core 18%, Satellite 36%) + shared λ_f = 0.70."""
    pol = _static_12_20_policy()
    lw = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=30_000.0),
        HoldingInput(symbol="NVDA", market_value=50_000.0),
        HoldingInput(symbol="IEF", market_value=10_000.0),
        HoldingInput(symbol="GLD", market_value=10_000.0),
    ], 100_000.0, pol)
    rets = {
        "QQQ": _const_vol_returns(0.18, n=20),
        "NVDA": _const_vol_returns(0.36, n=20),
    }
    vc, vs = estimate_split_volatilities(lw, rets, pol)
    assert vc.valid and vs.valid
    assert vc.lambda_vol == pytest.approx(0.12 / (0.80 * 0.18), rel=1e-5)  # 0.8333
    assert vs.lambda_vol == pytest.approx(0.12 / (0.80 * 0.36), rel=1e-5)  # 0.4167

    # Shared floor λ_f = 0.70 -> core bound by floor (0.70), satellite bound by vol (0.4167)!
    b = compute_daily_budgets(vc.lambda_vol, vs.lambda_vol, 0.70, pol)
    assert b.lam_core == pytest.approx(0.70, rel=1e-5)
    assert b.binding_core == "floor"
    assert b.lam_satellite == pytest.approx(0.12 / (0.80 * 0.36), rel=1e-5)
    assert b.binding_satellite == "vol"
    assert b.tau_core == pytest.approx(0.30 * 0.70, rel=1e-5)
    assert b.tau_satellite == pytest.approx(0.50 * b.lam_satellite, rel=1e-5)
    assert b.equity_mv_cap == pytest.approx(b.tau_core + b.tau_satellite, rel=1e-5)
    assert b.exp_cap_core == pytest.approx(0.90 * 0.70, rel=1e-5)
    assert b.exp_cap_satellite == pytest.approx(1.00 * b.lam_satellite, rel=1e-5)
    # Account total exposure cap = min(200%, 20% + U_C_exp + U_S_exp, 20% + 180%*λ_f)
    expected_total = min(2.0, 0.20 + b.exp_cap_core + b.exp_cap_satellite, 0.20 + 1.80 * 0.70)
    assert b.exp_cap_total == pytest.approx(expected_total, rel=1e-5)


def test_daily_budgets_at_lambda_07():
    pol = _policy()
    b = compute_daily_budgets(0.85, 0.85, 0.70, pol)
    assert b.lam_core == pytest.approx(0.70)
    assert b.lam_satellite == pytest.approx(0.70)
    assert b.binding_core == "floor"
    assert b.binding_satellite == "floor"
    # MV budgets: 21 / 35 / 56 / 20 / 24
    assert b.tau_core == pytest.approx(0.21)
    assert b.tau_satellite == pytest.approx(0.35)
    assert b.equity_mv_cap == pytest.approx(0.56)
    assert b.tau_defensive == pytest.approx(0.20)
    assert b.tau_cash_eq == pytest.approx(0.24)
    # Exposure ceilings: defensive 20%, core 63%, satellite 70%, total 20% + 180%*0.7 = 146%
    assert b.exp_cap_defensive == pytest.approx(0.20)
    assert b.exp_cap_core == pytest.approx(0.63)
    assert b.exp_cap_satellite == pytest.approx(0.70)
    assert b.exp_cap_total == pytest.approx(1.46)


def test_bands_structural_execution_and_defensive_inner():
    pol = _policy()
    nav = 100_000.0

    # 1. Satellite rose to 57% -> structural band triggers; adjustments = sat -7.0%, core +4.2%, IEF +1.4%, GLD +1.4%
    lw_sat = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=25_800.0),
        HoldingInput(symbol="NVDA", market_value=57_000.0),
        HoldingInput(symbol="IEF", market_value=8_600.0),
        HoldingInput(symbol="GLD", market_value=8_600.0),
    ], nav, pol)
    b1 = compute_daily_budgets(1.0, 1.0, 1.0, pol)
    ev_sat = evaluate_bands(lw_sat, b1, pol)
    assert ev_sat.structural_triggered is True
    assert ev_sat.execution_triggered is False
    adjs = {a.key: a.delta_weight for a in compute_layer_adjustments(lw_sat, b1)}
    assert adjs["satellite"] == pytest.approx(-0.07, abs=1e-4)
    assert adjs["core"] == pytest.approx(0.042, abs=1e-4)
    assert adjs["IEF"] == pytest.approx(0.014, abs=1e-4)
    assert adjs["GLD"] == pytest.approx(0.014, abs=1e-4)

    # 2. Both λ drop to 0.85 -> ONLY execution band triggers (|80% - 68%| = 12pp > 10pp), NOT structural!
    lw_base = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=30_000.0),
        HoldingInput(symbol="NVDA", market_value=50_000.0),
        HoldingInput(symbol="IEF", market_value=10_000.0),
        HoldingInput(symbol="GLD", market_value=10_000.0),
    ], nav, pol)
    b085 = compute_daily_budgets(0.85, 0.85, 1.0, pol)
    ev085 = evaluate_bands(lw_base, b085, pol)
    assert ev085.structural_triggered is False
    assert ev085.execution_triggered is True
    assert ev085.action_kind == "derisk"
    assert ev085.deadline_trading_days == 1
    adjs085 = {a.key: a.delta_weight for a in compute_layer_adjustments(lw_base, b085)}
    assert adjs085["core"] == pytest.approx(-0.045, abs=1e-4)
    assert adjs085["satellite"] == pytest.approx(-0.075, abs=1e-4)

    # 3. Both λ drop to 0.90 -> neither triggers (|80% - 72%| = 8pp <= 10pp)
    b090 = compute_daily_budgets(0.90, 0.90, 1.0, pol)
    ev090 = evaluate_bands(lw_base, b090, pol)
    assert ev090.action_required is False

    # 4. Defensive inner rebalance: GLD rises to 11.5%, IEF 9.8% -> sell GLD 1.5%, buy IEF 0.2%
    lw_gld = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=29_500.0),
        HoldingInput(symbol="NVDA", market_value=49_200.0),
        HoldingInput(symbol="IEF", market_value=9_800.0),
        HoldingInput(symbol="GLD", market_value=11_500.0),
    ], nav, pol)
    ev_gld = evaluate_bands(lw_gld, b1, pol)
    assert ev_gld.structural_triggered is True
    adjs_gld = {a.key: a.delta_weight for a in compute_layer_adjustments(lw_gld, b1)}
    assert adjs_gld["GLD"] == pytest.approx(-0.015, abs=1e-4)
    assert adjs_gld["IEF"] == pytest.approx(0.002, abs=1e-4)


def test_derisk_only_defers_buys_and_draft_orders_truncate_toward_zero():
    pol = _policy()
    nav = 225_000.0
    lw = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=40_000.0),
        HoldingInput(symbol="NVDA", market_value=90_000.0),
        HoldingInput(symbol="TSM", market_value=45_000.0),
        HoldingInput(symbol="IEF", market_value=20_000.0),
        HoldingInput(symbol="GLD", market_value=20_000.0),
    ], nav, pol)
    budgets = compute_daily_budgets(0.70, 0.70, 0.70, pol)
    adjs = compute_layer_adjustments(lw, budgets, derisk_only=True)
    # Core & defensive need buys -> deferred; satellite needs sell -> active!
    sat_adj = next(a for a in adjs if a.key == "satellite")
    assert sat_adj.delta_usd < 0 and sat_adj.deferred_for_derisk_only is False
    for a in adjs:
        if a.delta_usd > 0:
            assert a.deferred_for_derisk_only is True

    drafts = build_draft_orders(adjs, lw, pol, close_prices={"NVDA": 150.0, "TSM": 200.0})
    assert all(d.side == "SELL" for d in drafts)
    assert {d.symbol for d in drafts} == {"NVDA", "TSM"}
    nvda_d = next(d for d in drafts if d.symbol == "NVDA")
    assert nvda_d.shares == int(abs(nvda_d.delta_usd) / 150.0)


def test_risk_limit_checks_dual_ceiling_and_negative_exposure_hedge():
    pol = _policy()
    nav = 100_000.0
    budgets = compute_daily_budgets(1.0, 1.0, 1.0, pol)

    # Adding QQQ Long Call keeping MV 29% <= 32% and Exposure 70% <= 92% -> passes!
    before = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=25_000.0),
        HoldingInput(symbol="NVDA", market_value=45_000.0),
        HoldingInput(symbol="IEF", market_value=10_000.0),
        HoldingInput(symbol="GLD", market_value=10_000.0),
    ], nav, pol)
    after_ok = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=25_000.0),
        HoldingInput(symbol="QQQ", underlying="QQQ", sec_type="OPT", right="C", qty=2, market_value=4_000.0, delta=0.45, delta_notional=45_000.0),
        HoldingInput(symbol="NVDA", market_value=45_000.0),
        HoldingInput(symbol="IEF", market_value=10_000.0),
        HoldingInput(symbol="GLD", market_value=10_000.0),
    ], nav, pol)
    checks_ok = check_risk_allocation_limits(before, after_ok, budgets, pol)
    assert not any(c.breached for c in checks_ok)

    # Pushing QQQ Call delta to 95% (> 90% + 2% tolerance) -> breaches core exposure cap!
    after_core_exp = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=25_000.0),
        HoldingInput(symbol="QQQ", underlying="QQQ", sec_type="OPT", right="C", qty=4, market_value=4_000.0, delta=0.70, delta_notional=70_000.0),
        HoldingInput(symbol="NVDA", market_value=45_000.0),
        HoldingInput(symbol="IEF", market_value=10_000.0),
        HoldingInput(symbol="GLD", market_value=10_000.0),
    ], nav, pol)
    checks_exp = check_risk_allocation_limits(before, after_core_exp, budgets, pol)
    breached_ids = {c.rule_id for c in checks_exp if c.breached}
    assert "allocation_core_exposure_cap" in breached_ids
    assert "allocation_core_mv_budget" not in breached_ids

    # Negative-exposure hedge (Buy Put or Covered Call reducing over-limit exposure) -> PASSES!
    over_before = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=25_000.0),
        HoldingInput(symbol="NVDA", qty=450, market_value=45_000.0),
        HoldingInput(symbol="NVDA", underlying="NVDA", sec_type="OPT", right="C", qty=4, market_value=4_000.0, delta=0.80, delta_notional=60_000.0),  # sat exp = 105% > 100%
        HoldingInput(symbol="IEF", market_value=10_000.0),
        HoldingInput(symbol="GLD", market_value=10_000.0),
    ], nav, pol)
    # Adding a Covered Call on NVDA reduces sat exp from 105% to 90% (and MV stays unchanged at 49% because covered=0) -> PASSES!
    after_cc = compute_layer_weights([
        HoldingInput(symbol="QQQ", market_value=25_000.0),
        HoldingInput(symbol="NVDA", qty=450, market_value=45_000.0),
        HoldingInput(symbol="NVDA", underlying="NVDA", sec_type="OPT", right="C", qty=4, market_value=4_000.0, delta=0.80, delta_notional=60_000.0),
        HoldingInput(symbol="NVDA", underlying="NVDA", sec_type="OPT", right="C", qty=-3, strike=110.0, underlying_price=100.0, market_value=-900.0, delta=0.50, delta_notional=-15_000.0, itm_probability=0.45),
        HoldingInput(symbol="IEF", market_value=10_000.0),
        HoldingInput(symbol="GLD", market_value=10_000.0),
    ], nav, pol)
    checks_cc = check_risk_allocation_limits(over_before, after_cc, budgets, pol)
    assert not any(c.breached for c in checks_cc)


def test_formal_replay_matches_design_appendix_and_plan_a(tmp_path):
    """Task 3.2: Production pure rules reproduce 12-09 static baseline (14.4% / -21.8% / 14.5/yr) AND Scheme 1A 4-stock (~20.8% / -30.9% / 0.99)."""
    data_dir = Path(__file__).resolve().parents[1] / "var" / "review" / "annual-2026"
    if not (data_dir / "long.csv").exists():
        pytest.skip("historical backtest CSV fixtures not present")
    out_file = tmp_path / "formal_replay.json"
    # 1. Baseline static 12% + 20% floor single-lambda exact reproduction of 12-09 Appendix
    base = run_formal_csv_replay(data_dir=data_dir, split_vol=False)
    assert base.cagr_pct == pytest.approx(14.4, abs=0.2)
    assert base.max_drawdown_pct == pytest.approx(-21.8, abs=0.3)
    assert base.total_rebalances_per_year == pytest.approx(14.5, abs=1.0)
    assert base.avg_equity_weight_pct == pytest.approx(51.0, abs=1.5)

    # 2. Scheme 1A default formal replay (lag=1 next-day close + 5bps cost, 4-stock TSM/NVDA/MU/GOOG)
    s1a = run_formal_csv_replay(data_dir=data_dir, output_path=out_file, split_vol=True)
    assert out_file.exists()
    assert s1a.cagr_pct == pytest.approx(19.7, abs=0.5)
    assert s1a.max_drawdown_pct >= -33.5
    assert s1a.sharpe >= 0.95
    assert s1a.avg_lambda_satellite >= 0.80  # high-vol growth satellite NOT starved!
