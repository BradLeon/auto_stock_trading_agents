"""Unit tests for allocation engine, daily report, overdue alerts, and monthly attribution (tasks 4.1-4.4, 8.2)."""

from __future__ import annotations

import ast
import math
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ats.allocation.attribution import DailyAttributionInput, compute_period_attribution
from ats.allocation.engine import (
    compute_allocation_plan,
    latest_allocation_plan,
    publish_allocation_plan,
    recent_allocation_plans,
    run_daily_plan,
)
from ats.allocation.policy import load_policy_file, sync_policy
from ats.allocation.report import (
    check_and_alert_overdue,
    maybe_push_daily_report,
    render_daily_report,
)
from ats.memory.store import TradingMemory
from ats.schemas.portfolio import PortfolioSnapshot, Position
from ats.trader import daily_nlv


def _store(tmp_path) -> TradingMemory:
    return TradingMemory(tmp_path / "engine.sqlite")


def _closes_with_vol(annual_vol: float, n_returns: int = 20, last_price: float = 100.0) -> list[float]:
    daily_sd = annual_vol / math.sqrt(252.0)
    a = daily_sd * math.sqrt((n_returns - 1) / n_returns)
    rets = [a if i % 2 == 0 else -a for i in range(n_returns)]
    prices = [1.0]
    for r in rets:
        prices.append(prices[-1] * (1.0 + r))
    scale = last_price / prices[-1]
    return [round(p * scale, 6) for p in prices]


def _sample_portfolio(nav: float = 225_000.0, *, qqq_mv: float = 54_000.0, nvda_mv: float = 95_850.0,
                      ief_mv: float = 22_725.0, gld_mv: float = 22_275.0) -> PortfolioSnapshot:
    return PortfolioSnapshot(
        as_of=datetime(2026, 12, 8, 21, 0, tzinfo=timezone.utc),
        account_id="U13198981",
        net_liquidation=nav,
        cash=nav - qqq_mv - nvda_mv - ief_mv - gld_mv,
        positions=[
            Position(symbol="QQQ", qty=100, avg_cost=500, market_price=qqq_mv / 100, market_value=qqq_mv),
            Position(symbol="NVDA", qty=600, avg_cost=140, market_price=nvda_mv / 600, market_value=nvda_mv),
            Position(symbol="IEF", qty=230, avg_cost=95, market_price=ief_mv / 230, market_value=ief_mv),
            Position(symbol="GLD", qty=90, avg_cost=240, market_price=gld_mv / 90, market_value=gld_mv),
        ],
    )


def test_same_input_produces_identical_plan_and_missing_nlv_invalid(tmp_path):
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 8, 22, 0, tzinfo=timezone.utc)
    # 25% drawdown (225k vs 300k peak) -> under 30% floor λ_f = 0.417 -> equity cap 33.3% -> triggers derisk!
    daily_nlv.record_close_nlv(store, trade_date="2026-06-02", nlv=300_000.0, account_id="U13198981")
    daily_nlv.record_close_nlv(store, trade_date="2026-12-08", nlv=225_000.0, account_id="U13198981")

    pf = _sample_portfolio(nav=225_000.0)
    closes = {
        "QQQ": _closes_with_vol(0.192, 20, 540.0),
        "NVDA": _closes_with_vol(0.192, 20, 159.75),
        "IEF": _closes_with_vol(0.06, 20, 98.8),
        "GLD": _closes_with_vol(0.10, 20, 247.5),
    }

    r1 = run_daily_plan(store, as_of_date="2026-12-08", portfolio=pf, closes_by_symbol=closes,
                        risk_state="NORMAL", publish=True, now=t0)
    r2 = run_daily_plan(store, as_of_date="2026-12-08", portfolio=pf, closes_by_symbol=closes,
                        risk_state="NORMAL", publish=False, now=t0)
    assert r1["plan"] == r2["plan"]
    assert r1["plan"]["valid"] is True
    assert r1["plan"]["action_required"] is True
    assert r1["plan"]["action_kind"] == "derisk"
    assert latest_allocation_plan(store)["payload"]["plan_id"] == r1["plan"]["plan_id"]

    # Missing closing NLV on 2026-12-09 -> MUST be invalid (never carry forward 12-08!)
    r_miss = run_daily_plan(store, as_of_date="2026-12-09", portfolio=pf, closes_by_symbol=closes,
                            risk_state="NORMAL", publish=True, now=t0)
    assert r_miss["plan"]["valid"] is False
    assert any("收盘 NLV 缺失" in m for m in r_miss["plan"]["missing_inputs"])

    # After-hours Short Put with missing IV/delta/spot but valid market_price & close_prices -> priced via BSM fallback!
    pf_after_hours = PortfolioSnapshot(
        as_of=pf.as_of,
        account_id=pf.account_id,
        net_liquidation=pf.net_liquidation,
        cash=pf.cash,
        positions=[
            *pf.positions,
            Position(
                symbol="TSM 20270115 180P", sec_type="OPT", underlying="TSM",
                right="P", strike=180.0, expiry="20270115", multiplier=100,
                qty=-1, avg_cost=3.0, market_price=3.0, market_value=-300.0,
                underlying_price=None, iv=None, delta=None,
            ),
        ],
    )
    closes_with_tsm = {**closes, "TSM": _closes_with_vol(0.25, 20, 200.0)}
    r_opt_bsm = run_daily_plan(store, as_of_date="2026-12-08", portfolio=pf_after_hours, closes_by_symbol=closes_with_tsm,
                               risk_state="NORMAL", publish=False, now=t0)
    assert r_opt_bsm["plan"]["valid"] is True

    # Short Put missing IV, delta, AND option market_price (unpriceable!) -> MUST fail closed (invalid)!
    pf_bad_opt = PortfolioSnapshot(
        as_of=pf.as_of,
        account_id=pf.account_id,
        net_liquidation=pf.net_liquidation,
        cash=pf.cash,
        positions=[
            *pf.positions,
            Position(
                symbol="TSM 20270115 180P", sec_type="OPT", underlying="TSM",
                right="P", strike=180.0, expiry="20270115", multiplier=100,
                qty=-1, avg_cost=3.0, market_price=0.0, market_value=0.0,
                underlying_price=200.0, iv=None, delta=None,
            ),
        ],
    )
    r_opt_miss = run_daily_plan(store, as_of_date="2026-12-08", portfolio=pf_bad_opt, closes_by_symbol=closes_with_tsm,
                                risk_state="NORMAL", publish=False, now=t0)
    assert r_opt_miss["plan"]["valid"] is False
    assert any("卖出期权缺 IV 与 delta" in m for m in r_opt_miss["plan"]["missing_inputs"])


def test_emergency_splits_sell_first_and_defers_buys(tmp_path):
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 8, 22, 0, tzinfo=timezone.utc)
    pol_v = sync_policy(store, candidate_policy=load_policy_file(), now=t0, current_drawdown_frac=0.0)["active"]
    pf = _sample_portfolio(nav=200_000.0, qqq_mv=30_000.0, nvda_mv=130_000.0, ief_mv=15_000.0, gld_mv=15_000.0)
    rets = {"QQQ": [0.005 if i % 2 == 0 else -0.005 for i in range(20)],
            "NVDA": [0.005 if i % 2 == 0 else -0.005 for i in range(20)]}
    nlv_summary = {"current_status": "ok", "current_nlv": 200_000.0, "peak_nlv": 225_000.0,
                   "peak_date": "2026-06-02", "drawdown_frac": 1.0 - 200_000.0 / 225_000.0,
                   "has_cash_flow": False, "cash_flow_usd": 0.0}
    plan = compute_allocation_plan(
        as_of_date="2026-12-08", portfolio=pf, nlv_summary=nlv_summary,
        returns_by_symbol=rets, close_prices={"QQQ": 500.0, "NVDA": 150.0, "IEF": 95.0, "GLD": 240.0},
        policy_version=pol_v, risk_state="EMERGENCY",
    )
    assert plan["valid"] is True
    assert plan["derisk_only"] is True
    assert plan["draft_orders"]
    # Only SELL orders appear in EMERGENCY; QQQ/IEF/GLD buys are deferred!
    assert all(d["side"] == "SELL" for d in plan["draft_orders"])
    assert any(a["deferred_for_derisk_only"] for a in plan["adjustments"])


def test_daily_report_no_action_does_not_push_and_overdue_day2_pushes(tmp_path):
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 8, 22, 0, tzinfo=timezone.utc)
    pol_v = sync_policy(store, candidate_policy=load_policy_file(), now=t0, current_drawdown_frac=0.0)["active"]
    rets = {"QQQ": [0.004 if i % 2 == 0 else -0.004 for i in range(20)],
            "NVDA": [0.004 if i % 2 == 0 else -0.004 for i in range(20)]}
    prices = {"QQQ": 500.0, "NVDA": 150.0, "IEF": 95.0, "GLD": 240.0}

    # 1. Balanced portfolio -> no action -> report says 无需行动 and does NOT push!
    pf_ok = _sample_portfolio(nav=100_000.0, qqq_mv=30_000.0, nvda_mv=50_000.0, ief_mv=10_000.0, gld_mv=10_000.0)
    plan_ok = compute_allocation_plan(
        as_of_date="2026-12-07", portfolio=pf_ok,
        nlv_summary={"current_status": "ok", "current_nlv": 100_000.0, "peak_nlv": 100_000.0,
                     "peak_date": "2026-12-07", "drawdown_frac": 0.0, "has_cash_flow": False, "cash_flow_usd": 0.0},
        returns_by_symbol=rets, close_prices=prices, policy_version=pol_v, risk_state="NORMAL",
    )
    md_ok = render_daily_report(plan_ok)
    assert "无需行动" in md_ok.splitlines()[2]
    pushed_log: list[tuple[str, str]] = []
    assert maybe_push_daily_report(store, plan_ok, md_ok, push_fn=lambda t, b: pushed_log.append((t, b))) is False
    assert pushed_log == []

    # 2. Chief stalled: derisk required on Day 1 (12-08) and still unexecuted on Day 2 (12-09) -> overdue alert pushes!
    pf_over = _sample_portfolio(nav=225_000.0, qqq_mv=54_000.0, nvda_mv=95_850.0, ief_mv=22_725.0, gld_mv=22_275.0)
    # 25% drawdown under 30% floor -> λ_f = 0.42 -> equity cap 33.3% (well below 66.6% actual!)
    nlv_dd = {"current_status": "ok", "current_nlv": 225_000.0, "peak_nlv": 300_000.0,
              "peak_date": "2026-06-02", "drawdown_frac": 0.25, "has_cash_flow": True, "cash_flow_usd": -5000.0}
    p_day1 = compute_allocation_plan(
        as_of_date="2026-12-08", portfolio=pf_over, nlv_summary=nlv_dd,
        returns_by_symbol=rets, close_prices=prices, policy_version=pol_v, risk_state="NORMAL",
    )
    p_day2 = compute_allocation_plan(
        as_of_date="2026-12-09", portfolio=pf_over, nlv_summary=nlv_dd,
        returns_by_symbol=rets, close_prices=prices, policy_version=pol_v, risk_state="NORMAL",
    )
    publish_allocation_plan(store, p_day1)
    publish_allocation_plan(store, p_day2)

    md_d1 = render_daily_report(p_day1)
    assert "当日 NLV 变化含出入金" in md_d1
    assert maybe_push_daily_report(store, p_day1, md_d1, push_fn=lambda t, b: pushed_log.append((t, b))) is True
    assert len(pushed_log) == 1

    # On Day 1: streak=1 <= deadline=1 -> NOT overdue yet
    ov1 = check_and_alert_overdue(store, as_of_date="2026-12-08",
                                  recent_plans=recent_allocation_plans(store),
                                  push_fn=lambda t, b: pushed_log.append((t, b)))
    assert ov1["overdue"] is False

    # On Day 2: streak=2 > deadline=1 -> OVERDUE! Pushes draft orders using existing `ats trader manual` CLI only!
    ov2 = check_and_alert_overdue(store, as_of_date="2026-12-09",
                                  recent_plans=recent_allocation_plans(store),
                                  push_fn=lambda t, b: pushed_log.append((t, b)))
    assert ov2["overdue"] is True
    assert ov2["pushed"] is True
    assert ov2["commands"]
    assert all(c.startswith("uv run ats trader ") for c in ov2["commands"])


def test_monthly_attribution_exact_additive_identity():
    pol = load_policy_file()
    days = [
        DailyAttributionInput(
            trade_date=f"2026-11-{i:02d}",
            w_core=0.22, w_satellite=0.36, w_defensive_by_asset={"IEF": 0.10, "GLD": 0.10}, w_cash=0.22,
            plan_core=0.21, plan_satellite=0.35, plan_defensive_by_asset={"IEF": 0.10, "GLD": 0.10}, plan_cash=0.24,
            r_qqq=0.005 if i % 2 == 0 else -0.002,
            r_satellite_actual=0.002 if i % 2 == 0 else -0.006,  # underperforms SMH
            r_defensive_by_asset={"IEF": 0.001, "GLD": 0.002},
            r_cash=0.00015,
            r_sector_benchmark=0.008 if i % 2 == 0 else -0.003,
        )
        for i in range(1, 21)
    ]
    res = compute_period_attribution(days, pol, period="2026-11")
    assert res.reconciliation_error_pct < 0.001  # << 0.1pp requirement
    assert res.selection_effect_pct < 0  # satellite underperformed SMH
    assert res.selection_vs_sector_pct < 0


def test_architecture_guard_allocation_module_has_no_order_submission_path():
    """Task 4.3 guard: src/ats/allocation/ never imports broker execution or submits orders."""
    alloc_dir = Path(__file__).resolve().parents[1] / "src" / "ats" / "allocation"
    forbidden_modules = {"ats.trader.execute", "ats.broker.ibkr", "ats.broker"}
    forbidden_calls = {"submit_order", "place_order", "execute_decision", "placeOrder"}
    for py_file in sorted(alloc_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                for bad in forbidden_modules:
                    assert bad not in node.module, f"{py_file.name} imports forbidden broker module {node.module}"
            elif isinstance(node, ast.Call):
                name = node.func.attr if isinstance(node.func, ast.Attribute) else (
                    node.func.id if isinstance(node.func, ast.Name) else ""
                )
                assert name not in forbidden_calls, f"{py_file.name} calls forbidden order method {name}"
