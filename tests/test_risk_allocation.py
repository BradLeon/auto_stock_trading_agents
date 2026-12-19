"""Unit tests for Risk account-layer rules, L4 current drawdown fix, and risk daily report (tasks 5.1-5.4)."""

from __future__ import annotations

import ast
import math
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ats.agents.risk_officer import daily as risk_daily
from ats.allocation.policy import load_policy_file, sync_policy
from ats.memory import bound_store
from ats.memory.store import TradingMemory
from ats.risk import assess as risk_assess
from ats.risk import checks as risk_checks
from ats.risk import inputs as risk_inputs
from ats.risk import report as risk_report
from ats.schemas.decision import TradeDecision
from ats.schemas.portfolio import PortfolioSnapshot, Position
from ats.trader import daily_nlv


def _store(tmp_path) -> TradingMemory:
    return TradingMemory(tmp_path / "risk_alloc.sqlite")


def _closes(annual_vol: float, n: int = 30, last: float = 100.0) -> list[float]:
    daily_sd = annual_vol / math.sqrt(252.0)
    a = daily_sd * math.sqrt(19 / 20)
    rets = [a if i % 2 == 0 else -a for i in range(n)]
    px = [1.0]
    for r in rets:
        px.append(px[-1] * (1.0 + r))
    s = last / px[-1]
    return [round(p * s, 4) for p in px]


def _pf(positions: list[Position], *, nav: float = 100_000.0, account_id: str = "U1",
        as_of: datetime | None = None) -> PortfolioSnapshot:
    mv_sum = sum(p.market_value for p in positions)
    return PortfolioSnapshot(
        as_of=as_of or datetime(2026, 12, 8, 16, 0, tzinfo=timezone.utc),
        account_id=account_id,
        net_liquidation=nav,
        cash=nav - mv_sum,
        positions=positions,
    )


def _pos(sym: str, mv: float, *, price: float = 100.0, beta: float = 1.0,
         sec_type: str = "STK", qty: float | None = None, **extra) -> Position:
    q = qty if qty is not None else (mv / price if price else 0.0)
    return Position(
        symbol=sym, sec_type=sec_type, qty=q, avg_cost=price, market_price=price,
        market_value=mv, weight=mv / 100_000.0, beta=beta, **extra,
    )


def _patch_market(monkeypatch, closes_map: dict[str, list[float]], *, review_day_iso: str = "2026-12-08"):
    from datetime import date

    monkeypatch.setattr(risk_inputs, "close_history", lambda syms: {s: closes_map[s] for s in syms if s in closes_map})
    monkeypatch.setattr(risk_inputs, "beta", lambda sym: (1.0, False))
    monkeypatch.setattr(risk_assess, "review_day", lambda: date.fromisoformat(review_day_iso))


def test_l4_drawdown_uses_current_vs_52w_peak_not_deepest_historical(tmp_path, monkeypatch):
    """Task 5.1: recovered -20% drawdown (now -8%) does NOT breach; current -16% breaches with peak date."""
    store = _store(tmp_path)
    _patch_market(monkeypatch, {"QQQ": _closes(0.12), "NVDA": _closes(0.12)})

    # Peak 250k on 06-02; plunged to 200k (-20%) on 08-15; recovered to 230k (-8%) on 12-08!
    daily_nlv.record_close_nlv(store, trade_date="2026-06-02", nlv=250_000.0, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2026-08-15", nlv=200_000.0, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2026-12-08", nlv=230_000.0, account_id="U1")

    with bound_store(store):
        r_rec = risk_assess.assess(_pf([_pos("QQQ", 69_000.0)], nav=230_000.0), sector="ai_hardware")
        assert r_rec.drawdown_pct == pytest.approx(-8.0, abs=0.05)
        assert r_rec.drawdown_peak_nlv == pytest.approx(250_000.0)
        assert r_rec.drawdown_peak_date == "2026-06-02"
        assert not any(b.layer == "L4-回撤" for b in r_rec.breaches)

        # Now drop to 210k (-16% below 250k peak) -> MUST breach L4 and cite peak & date!
        r_deep = risk_assess.assess(_pf([_pos("QQQ", 63_000.0)], nav=210_000.0), sector="ai_hardware")
        assert r_deep.drawdown_pct == pytest.approx(-16.0, abs=0.05)
        l4 = [b for b in r_deep.breaches if b.layer == "L4-回撤"]
        assert len(l4) == 1
        assert "2026-06-02" in l4[0].actual
        assert "250,000" in l4[0].actual


def test_risk_account_layer_enforce_shadow_tolerance_derisk_and_undecidable(tmp_path, monkeypatch):
    """Task 5.2: enforce breaches, tolerance pass, derisk pass, shadow advisory, and undecidable."""
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    # 21.1% drawdown (225k vs 285k peak) under 30% floor -> c = 11.33%, E_max = 56.67%, λ_f = 0.7083,
    # equity cap U = 56.67%, core τ_C = 21.25%, sat τ_S = 35.42% (within 2pp tol = 37.42%!)
    daily_nlv.record_close_nlv(store, trade_date="2026-06-02", nlv=285_000.0, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2026-12-08", nlv=225_000.0, account_id="U1")
    # Low vol so λ_v = 1.0 and λ = λ_f ≈ 0.6944
    _patch_market(monkeypatch, {
        "QQQ": _closes(0.10, 30, 500.0),
        "GOOG": _closes(0.10, 30, 180.0),
        "TSM": _closes(0.10, 30, 200.0),
        "IEF": _closes(0.05, 30, 95.0),
        "GLD": _closes(0.08, 30, 240.0),
    })

    # Seed enforce policy
    enforced = load_policy_file().model_copy(update={"mode": "enforce", "change_reason": "测试强制模式"})
    sync_policy(store, candidate_policy=enforced, now=t0, current_drawdown_frac=0.0)

    with bound_store(store):
        # Scenario 1: Satellite currently 36% (budget ~34.72% + 2% tol = 36.72%); buying 2% -> 38% > 36.72% -> REJECT!
        pf_sat = _pf([
            _pos("QQQ", 40_000.0, price=500.0),       # 17.8%
            _pos("GOOG", 40_500.0, price=180.0),      # 18.0%
            _pos("TSM", 40_500.0, price=200.0),       # 18.0% -> sat = 36.0%
            _pos("IEF", 22_500.0, price=95.0),        # 10.0%
            _pos("GLD", 22_500.0, price=240.0),       # 10.0%
        ], nav=225_000.0)
        res_rej = risk_checks.review_revision(
            [TradeDecision(symbol="GOOG", action="buy", notional_usd=4_500.0)], pf_sat, sector="ai_hardware"
        )
        assert res_rej.verdict == "rejected"
        sat_viols = [v for v in res_rej.violations if v.rule_id == "allocation_satellite_mv_budget"]
        assert len(sat_viols) == 1
        assert "允许最大增量" in sat_viols[0].detail

        # Scenario 2: Within 2pp tolerance (equity 56.5% -> 57.4% <= 55.56% + 2% = 57.56%) -> APPROVED!
        pf_tol = _pf([
            _pos("QQQ", 47_250.0, price=500.0),       # 21.0%
            _pos("GOOG", 40_000.0, price=180.0),      # 17.78%
            _pos("TSM", 39_875.0, price=200.0),       # 17.72% -> sat = 35.5%, eq = 56.5%
            _pos("IEF", 22_500.0, price=95.0),
            _pos("GLD", 22_500.0, price=240.0),
        ], nav=225_000.0)
        res_tol = risk_checks.review_revision(
            [TradeDecision(symbol="GOOG", action="buy", notional_usd=2_025.0)], pf_tol, sector="ai_hardware"
        )
        assert not [v for v in res_tol.violations if v.rule_id.startswith("allocation_")]

        # Scenario 3: De-risking (selling satellite when over cap) -> APPROVED!
        res_sell = risk_checks.review_revision(
            [TradeDecision(symbol="GOOG", action="sell", notional_usd=10_000.0)], pf_sat, sector="ai_hardware"
        )
        assert not [v for v in res_sell.violations if v.rule_id.startswith("allocation_")]

        # Scenario 4: Undecidable when price history missing in enforce mode -> REJECT with allocation_undecidable!
        monkeypatch.setattr(risk_inputs, "close_history", lambda syms: {})
        res_undec = risk_checks.review_revision(
            [TradeDecision(symbol="GOOG", action="buy", notional_usd=2_000.0)], pf_tol, sector="ai_hardware"
        )
        assert res_undec.verdict == "rejected"
        assert any(v.rule_id == "allocation_undecidable" for v in res_undec.violations)

    # Scenario 5: Shadow mode -> over-budget buy is NOT rejected, records hypothetical advisory in notes!
    store2 = _store(tmp_path / "shadow_sub")
    Path(tmp_path / "shadow_sub").mkdir(parents=True, exist_ok=True)
    daily_nlv.record_close_nlv(store2, trade_date="2026-06-02", nlv=285_000.0, account_id="U1")
    daily_nlv.record_close_nlv(store2, trade_date="2026-12-08", nlv=225_000.0, account_id="U1")
    _patch_market(monkeypatch, {
        "QQQ": _closes(0.10, 30, 500.0), "GOOG": _closes(0.10, 30, 180.0),
        "TSM": _closes(0.10, 30, 200.0), "IEF": _closes(0.05, 30, 95.0), "GLD": _closes(0.08, 30, 240.0),
    })
    sync_policy(store2, candidate_policy=load_policy_file(), now=t0, current_drawdown_frac=0.0)
    with bound_store(store2):
        res_shadow = risk_checks.review_revision(
            [TradeDecision(symbol="GOOG", action="buy", notional_usd=4_500.0)], pf_sat, sector="ai_hardware"
        )
        assert not [v for v in res_shadow.violations if v.rule_id.startswith("allocation_")]
        assert any("强制模式下将驳回" in n for n in res_shadow.notes)


def test_risk_daily_report_includes_account_allocation_line(tmp_path, monkeypatch):
    """Task 5.4: Risk daily report shows account cap, current MV/exposure, and policy mode."""
    store = _store(tmp_path)
    daily_nlv.record_close_nlv(store, trade_date="2026-06-02", nlv=250_000.0, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2026-12-08", nlv=225_000.0, account_id="U1")
    _patch_market(monkeypatch, {"QQQ": _closes(0.12, 30, 500.0), "GOOG": _closes(0.12, 30, 180.0)})
    with bound_store(store):
        pf = _pf([_pos("QQQ", 50_000.0, price=500.0), _pos("GOOG", 70_000.0, price=180.0)], nav=225_000.0)
        review = risk_assess.assess(pf, sector="ai_hardware")
        rows = risk_daily.limit_rows(review, risk_inputs.rules().limits)
        alloc_rows = [row for row in rows if "账户层配置" in row["name"]]
        assert len(alloc_rows) == 1
        assert "影子模式" in alloc_rows[0]["name"]
        assert "市值" in alloc_rows[0]["actual"] and "真实敞口" in alloc_rows[0]["actual"]

        md = risk_report.render(review)
        assert "账户层配置（影子模式）" in md
        assert "52周高点" in md


def test_three_layer_rebalance_replay_across_normal_repair_emergency(tmp_path, monkeypatch):
    """Task 5.3: Replay satellite sell, QQQ buy, IEF buy, GLD buy across NORMAL / REPAIR_ONLY / EMERGENCY."""
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    daily_nlv.record_close_nlv(store, trade_date="2026-06-02", nlv=250_000.0, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2026-12-08", nlv=245_000.0, account_id="U1")
    sync_policy(store, candidate_policy=load_policy_file(), now=t0, current_drawdown_frac=0.02)
    _patch_market(monkeypatch, {
        "QQQ": _closes(0.12, 30, 500.0), "GOOG": _closes(0.15, 30, 180.0),
        "IEF": _closes(0.05, 30, 95.0), "GLD": _closes(0.08, 30, 240.0),
    })
    nav = 245_000.0
    pf = _pf([
        _pos("QQQ", 50_000.0, price=500.0, beta=1.0),
        _pos("GOOG", 135_000.0, price=180.0, beta=1.1),
        _pos("IEF", 19_950.0, price=95.0, beta=0.0),
        _pos("GLD", 19_920.0, price=240.0, beta=0.1),
    ], nav=nav)
    legs = [
        ("sat_sell", TradeDecision(symbol="GOOG", action="sell", notional_usd=15_000.0)),
        ("core_buy", TradeDecision(symbol="QQQ", action="buy", notional_usd=10_000.0)),
        ("ief_buy", TradeDecision(symbol="IEF", action="buy", notional_usd=4_000.0)),
        ("gld_buy", TradeDecision(symbol="GLD", action="buy", notional_usd=4_000.0)),
    ]
    matrix: dict[tuple[str, str], str] = {}
    with bound_store(store):
        base = risk_assess.assess(pf, sector="ai_hardware")
        for state in ("NORMAL", "REPAIR_ONLY", "EMERGENCY"):
            override = base.model_copy(update={
                "directive": base.directive.model_copy(
                    update={"state": state, "can_increase_risk": state == "NORMAL"}
                )
            })
            for name, dec in legs:
                res = risk_checks.review_revision([dec], pf, sector="ai_hardware", review=override)
                matrix[(state, name)] = f"{res.verdict}({','.join(v.rule_id for v in res.violations) or 'ok'})"
                print(f"5.3 {state:11s} {name:10s} -> {matrix[(state, name)]}")

    # Satellite sell MUST pass in all three states (confirming sell-first splitting is always executable)
    assert matrix[("NORMAL", "sat_sell")].startswith("approved")
    assert matrix[("REPAIR_ONLY", "sat_sell")].startswith("approved")
    assert matrix[("EMERGENCY", "sat_sell")].startswith("approved")
    # In REPAIR_ONLY / EMERGENCY, buy legs that worsen metrics are rejected -> confirms sell-first splitting is required!
    assert matrix[("EMERGENCY", "core_buy")].startswith("rejected")
    assert matrix[("EMERGENCY", "ief_buy")].startswith("rejected")
    assert matrix[("EMERGENCY", "gld_buy")].startswith("rejected")


def test_risk_layered_exposure_caps_and_sell_put_prob_mv(tmp_path, monkeypatch):
    """Verify Risk enforces 2.0x total leverage, layered core 3x / sat 2x caps, and probability-weighted Sell Put MV."""
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    daily_nlv.record_close_nlv(store, trade_date="2026-06-02", nlv=100_000.0, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2026-12-08", nlv=100_000.0, account_id="U1")
    _patch_market(monkeypatch, {
        "QQQ": _closes(0.10, 30, 500.0),
        "GOOG": _closes(0.10, 30, 180.0),
        "IEF": _closes(0.05, 30, 95.0),
        "GLD": _closes(0.08, 30, 240.0),
    })
    enforced = load_policy_file().model_copy(update={"mode": "enforce", "change_reason": "测试分层杠杆风控"})
    sync_policy(store, candidate_policy=enforced, now=t0, current_drawdown_frac=0.0)

    with bound_store(store):
        # Verify config/risk.yaml synced max_gross_leverage = 2.0 and cash_floor_pct = -0.50
        rc = risk_inputs.rules().limits
        assert rc.max_gross_leverage == pytest.approx(2.0)
        assert rc.cash_floor_pct == pytest.approx(-0.50)

        # Portfolio holds QQQ shares ($20k, 20% MV, 20% exp) + deep ITM QQQ Long Call ($5k MV, +70% exp -> Core Exp = 90%)
        # Core MV is 25% (<= 30% + 2%), Core Exp is 90% (cap 90% + 2% = 92%).
        # Buying $5k more QQQ shares keeps Core MV at 30% (<= 32%) but pushes Core Exp to 95% (> 92%) -> REJECTED!
        pf_core_lev = _pf([
            _pos("QQQ", 20_000.0, price=500.0),
            Position(
                symbol="QQQ 20270115 450C", sec_type="OPT", underlying="QQQ",
                right="C", strike=450.0, expiry="20270115", multiplier=100,
                qty=2, avg_cost=25.0, market_price=25.0, market_value=5_000.0,
                underlying_price=500.0, delta=0.70, iv=0.20,
            ),
            _pos("IEF", 10_000.0, price=95.0),
            _pos("GLD", 10_000.0, price=240.0),
        ], nav=100_000.0)
        res_core_exp = risk_checks.review_revision(
            [TradeDecision(symbol="QQQ", action="buy", notional_usd=5_000.0)],
            pf_core_lev, sector="ai_hardware",
        )
        assert res_core_exp.verdict == "rejected"
        assert any(v.rule_id == "allocation_core_exposure_cap" for v in res_core_exp.violations)

        # Selling $5k QQQ shares reduces Core Exp from 90% to 85% -> ALLOWED by allocation layer!
        res_core_sell = risk_checks.review_revision(
            [TradeDecision(symbol="QQQ", action="sell", notional_usd=5_000.0)],
            pf_core_lev, sector="ai_hardware",
        )
        assert not [v for v in res_core_sell.violations if v.rule_id.startswith("allocation_")]

        # Sell Put on GOOG (strike=180, qty=-2, S=180, iv=0.30, expiry 20270618 -> P(ITM) ~ 0.50 -> MV ~ $18k)
        # Verify Risk summary computes positive MV & positive economic exposure for Sell Put
        pf_sp = _pf([
            _pos("QQQ", 25_000.0, price=500.0),
            Position(
                symbol="GOOG 20270618 180P", sec_type="OPT", underlying="GOOG",
                right="P", strike=180.0, expiry="20270618", multiplier=100,
                qty=-2, avg_cost=12.0, market_price=12.0, market_value=-2_400.0,
                underlying_price=180.0, delta=-0.45, iv=0.30,
            ),
            _pos("IEF", 10_000.0, price=95.0),
            _pos("GLD", 10_000.0, price=240.0),
        ], nav=100_000.0)
        rev_sp = risk_assess.assess(pf_sp, sector="ai_hardware")
        assert rev_sp.allocation_summary is not None
        assert rev_sp.allocation_summary["satellite_mv"] > 0.10  # prob-weighted occupancy (> 0!)
        assert rev_sp.allocation_summary["satellite_exposure"] == pytest.approx(0.162, abs=0.005)


def test_l4_ignores_floor_start_date_while_allocation_guard_honors_it(tmp_path, monkeypatch):
    """Scheme 1A guardrail boundary: Risk L4 stays on full 52w peak even when floor.start_date=2026-12-18."""
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
    daily_nlv.record_close_nlv(store, trade_date="2026-10-06", nlv=269_440.36, account_id="U1")
    daily_nlv.record_close_nlv(store, trade_date="2026-12-18", nlv=218_970.93, account_id="U1")
    _patch_market(monkeypatch, {
        "QQQ": _closes(0.18, 30, 678.0),
        "GOOG": _closes(0.25, 30, 278.0),
    }, review_day_iso="2026-12-18")
    sync_policy(store, candidate_policy=load_policy_file(), now=t0, current_drawdown_frac=0.0)

    with bound_store(store):
        pf = _pf([_pos("QQQ", 50_000.0, price=678.0), _pos("GOOG", 70_000.0, price=278.0)], nav=218_970.93)
        rev = risk_assess.assess(pf, sector="ai_hardware")
        # Risk L4 MUST still see full 52w peak $269,440.36 (-18.73%) and breach L4 (> 15%)!
        assert rev.drawdown_peak_nlv == pytest.approx(269_440.36)
        assert rev.drawdown_peak_date == "2026-10-06"
        assert any(b.layer == "L4-回撤" for b in rev.breaches)
        # Allocation guard CPPI floor MUST honor floor.start_date=2026-12-18 -> peak $218,970.93, λ_f = 1.0!
        assert rev.allocation_summary is not None
        assert rev.allocation_summary["peak_date"] == "2026-12-18"
        assert rev.allocation_summary["lam_core"] == pytest.approx(1.0)


def test_architecture_guard_risk_never_reads_allocation_plan():
    """Task 5.2 guard: src/ats/risk/ never imports allocation.engine or reads allocation_plan projections."""
    risk_dir = Path(__file__).resolve().parents[1] / "src" / "ats" / "risk"
    for py_file in sorted(risk_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        # Strip module/class/function docstrings so prose comments about the invariant don't false-positive.
        doc_nodes = set()
        for parent in ast.walk(tree):
            if isinstance(parent, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and parent.body:
                first = parent.body[0]
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                    doc_nodes.add(id(first.value))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert "allocation.engine" not in node.module, f"{py_file.name} imports allocation.engine!"
                assert "allocation.report" not in node.module, f"{py_file.name} imports allocation.report!"
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in doc_nodes:
                assert node.value != "allocation_plan", f"{py_file.name} references allocation_plan projection!"
