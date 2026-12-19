"""Unit tests for research snapshot registration and Chief allocation acceptance gate (tasks 6.1-6.3)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from ats.agent.task_projection import ProjectionScope
from ats.agents.chief import assemble
from ats.allocation.engine import compute_allocation_plan, publish_allocation_plan
from ats.allocation.policy import load_policy_file, sync_policy
from ats.decision import allocation_response
from ats.decision.snapshot import ResearchSnapshot, SnapshotItem
from ats.graph import chief as chief_graph
from ats.graph.chief_state import ChiefDecisionState
from ats.memory import bound_store
from ats.memory.store import TradingMemory
from ats.schemas.decision import TradeDecision
from ats.schemas.portfolio import PortfolioSnapshot, Position


def _store(tmp_path) -> TradingMemory:
    return TradingMemory(tmp_path / "gate.sqlite")


def _sample_snapshot_with_base_item() -> ResearchSnapshot:
    return ResearchSnapshot(
        scope=ProjectionScope(kind="sector", id="ai_hardware"),
        built_at=datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc).isoformat(),
        items=[
            SnapshotItem(
                task_id="macro-review", agent_role="macro_review", category="macro_review",
                projection_id="p-macro-1", content_hash="h1",
                as_of="2026-12-09T12:00:00+00:00", reusable=True, reason="reusable",
                scope_kind="portfolio", scope_id="PORTFOLIO",
            ),
        ],
    )


def _make_action_plan(pol_v: dict, *, nav: float = 225_000.0, qqq_mv: float = 54_000.0,
                      nvda_mv: float = 95_850.0, ief_mv: float = 22_725.0, gld_mv: float = 22_275.0,
                      peak: float = 300_000.0, valid: bool = True) -> dict:
    pf = PortfolioSnapshot(
        as_of=datetime(2026, 12, 8, 21, 0, tzinfo=timezone.utc),
        account_id="U1",
        net_liquidation=nav,
        cash=nav - qqq_mv - nvda_mv - ief_mv - gld_mv,
        positions=[
            Position(symbol="QQQ", qty=100, avg_cost=500, market_price=qqq_mv / 100, market_value=qqq_mv),
            Position(symbol="NVDA", qty=600, avg_cost=140, market_price=nvda_mv / 600, market_value=nvda_mv),
            Position(symbol="IEF", qty=230, avg_cost=95, market_price=ief_mv / 230, market_value=ief_mv),
            Position(symbol="GLD", qty=90, avg_cost=240, market_price=gld_mv / 90, market_value=gld_mv),
        ],
    )
    nlv = (
        {"current_status": "ok", "current_nlv": nav, "peak_nlv": peak, "peak_date": "2026-06-02",
         "drawdown_frac": max(0.0, 1.0 - nav / peak), "has_cash_flow": False, "cash_flow_usd": 0.0}
        if valid
        else {"current_status": "missing", "current_nlv": None, "peak_nlv": peak, "peak_date": "2026-06-02"}
    )
    rets = {"QQQ": [0.004 if i % 2 == 0 else -0.004 for i in range(20)],
            "NVDA": [0.004 if i % 2 == 0 else -0.004 for i in range(20)]}
    return compute_allocation_plan(
        as_of_date="2026-12-08", portfolio=pf, nlv_summary=nlv,
        returns_by_symbol=rets, close_prices={"QQQ": 540.0, "NVDA": 160.0, "IEF": 98.8, "GLD": 247.5},
        policy_version=pol_v, risk_state="NORMAL",
    )


def test_snapshot_shadow_missing_not_blocked_vs_enforce_invalid_blocks(tmp_path):
    """Task 6.1: shadow mode missing plan does not block; enforce mode invalid plan marks snapshot incomplete."""
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 8, 22, 0, tzinfo=timezone.utc)
    at = datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc)

    # 1. Shadow mode + no plan published -> NOT blocked, noted in optional_excluded!
    sync_policy(store, candidate_policy=load_policy_file(), now=t0, current_drawdown_frac=0.0)
    snap_shadow = _sample_snapshot_with_base_item()
    assemble._attach_allocation_plan(store, snap_shadow, at=at)
    assert snap_shadow.complete is True
    assert any(x["category"] == "allocation_plan" and "缺失" in x["reason"] for x in snap_shadow.optional_excluded)

    # 2. Enforce mode + invalid plan (missing closing NLV) -> snapshot becomes INCOMPLETE (blocks auto trading)!
    enforced_v = sync_policy(
        store,
        candidate_policy=load_policy_file().model_copy(update={"mode": "enforce", "change_reason": "启用强制模式"}),
        now=t0,
        current_drawdown_frac=0.0,
    )["active"]
    inv_plan = _make_action_plan(enforced_v, valid=False)
    assert inv_plan["valid"] is False
    publish_allocation_plan(store, inv_plan, as_of_ts=t0)

    snap_enf_bad = _sample_snapshot_with_base_item()
    assemble._attach_allocation_plan(store, snap_enf_bad, at=at)
    assert snap_enf_bad.complete is False
    gaps = [g for g in snap_enf_bad.gaps() if g.category == "allocation_plan"]
    assert len(gaps) == 1
    assert "收盘 NLV 缺失" in gaps[0].reason

    # 3. Enforce mode + valid plan -> frozen into snapshot.items and snapshot stays complete!
    ok_plan = _make_action_plan(enforced_v, valid=True)
    publish_allocation_plan(store, ok_plan, as_of_ts=t0)
    snap_enf_ok = _sample_snapshot_with_base_item()
    assemble._attach_allocation_plan(store, snap_enf_ok, at=at)
    assert snap_enf_ok.complete is True
    assert any(i.category == "allocation_plan" and i.reusable for i in snap_enf_ok.items)
    block = assemble.allocation_block(snap_enf_ok, at=at)
    assert ok_plan["plan_id"] in block
    assert "真实经济敞口上限" in block


def test_acceptance_gate_scenarios_and_revision_round_budget(tmp_path):
    """Task 6.2: missing acceptance sent back, Chief picks satellite stock, add-risk requires order or reason, counts toward rounds."""
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 8, 22, 0, tzinfo=timezone.utc)
    at = datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc)
    enforced_v = sync_policy(
        store,
        candidate_policy=load_policy_file().model_copy(update={"mode": "enforce", "change_reason": "测试强制模式"}),
        now=t0,
        current_drawdown_frac=0.0,
    )["active"]

    # Plan requires de-risking satellite AND core (drawdown 10%, equity MV 66.6% vs cap 55.6%)
    plan = _make_action_plan(enforced_v, valid=True)
    assert plan["action_required"] is True
    publish_allocation_plan(store, plan, as_of_ts=t0)
    snap = _sample_snapshot_with_base_item()
    assemble._attach_allocation_plan(store, snap, at=at)
    snap_payload = snap.to_payload()

    with bound_store(store):
        # 1. Unanswered revision -> rejected by pre-risk gate and increments signal_rounds!
        st1 = ChiefDecisionState(
            cycle_id="chief-test-1", as_of=at, research_snapshot=snap_payload,
            decisions=[TradeDecision(symbol="AVGO", action="buy", notional_usd=5_000.0)],
            allocation_plan_id="", allocation_response={},
            max_risk_rounds=3, signal_rounds=0,
        )
        out1 = chief_graph.signal_gate(st1)
        assert out1["signal_gate_missing"]
        assert out1["signal_rounds"] == 1
        assert chief_graph.route_after_signal_gate(st1.model_copy(update=out1)) == "revise"

        # 2. Exhausted revision rounds -> routes to manual_review!
        st_last = st1.model_copy(update={"signal_rounds": 2, "risk_round": 0})
        out_last = chief_graph.signal_gate(st_last)
        assert out_last["signal_rounds"] == 3
        assert chief_graph.route_after_signal_gate(st_last.model_copy(update=out_last)) == "manual_review"

        # 3. Chief chooses TSM (any satellite stock) + QQQ sell + cites plan_id -> PASSES gate!
        st_ok = st1.model_copy(update={
            "allocation_plan_id": plan["plan_id"],
            "allocation_response": {"plan_id": plan["plan_id"], "response": "accept", "reason": ""},
            "decisions": [
                TradeDecision(symbol="TSM", action="sell", notional_usd=17_000.0),
                TradeDecision(symbol="QQQ", action="sell", notional_usd=7_000.0),
            ],
        })
        out_ok = chief_graph.signal_gate(st_ok)
        assert out_ok["signal_gate_missing"] == []
        assert chief_graph.route_after_signal_gate(st_ok.model_copy(update=out_ok)) == "risk"

        # 4. Under-exposed plan (add_risk): Chief can defer with substantive reason (>=15 chars) -> PASSES!
        plan_add = _make_action_plan(enforced_v, nav=250_000.0, peak=250_000.0,
                                     qqq_mv=30_000.0, nvda_mv=50_000.0, ief_mv=25_000.0, gld_mv=25_000.0)
        assert plan_add["action_required"] is True and plan_add["action_kind"] == "add_risk"
        # Short deferral reason rejected
        miss_short = allocation_response.check(
            plan_add, allocation_plan_id=plan_add["plan_id"],
            allocation_response={"plan_id": plan_add["plan_id"], "response": "defer", "reason": "再等等"},
            decisions=[],
        )
        assert miss_short
        # Substantive deferral reason passes
        miss_ok = allocation_response.check(
            plan_add, allocation_plan_id=plan_add["plan_id"],
            allocation_response={
                "plan_id": plan_add["plan_id"],
                "response": "defer",
                "reason": "明日重大财报与 FOMC 决议集中落地，暂缓回补股票仓位一个交易日再行加仓",
            },
            decisions=[],
        )
        assert miss_ok == []
