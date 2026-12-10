"""Exit-signal response gate between the Chief and Risk (ant-decision-integration 2.1–2.2)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ats.agents.chief import decide
from ats.agents.chief.outputs import ChiefOutput
from ats.decision import signal_response as sr
from ats.graph import chief as graph
from ats.graph.chief_state import ChiefDecisionState
from ats.schemas.decision import SignalResponse, TradeDecision

NOW = datetime(2026, 12, 14, 13, 0, tzinfo=UTC)
EXITS = {"ANT": ["E1"]}


def sell(**kw):
    return TradeDecision(symbol="ANT", action="sell", target_weight=0.0, invalidation="E1 成立：竞品追平旗舰", **kw)


# ---- 2.1 schema ----------------------------------------------------------------
def test_the_field_is_optional_and_old_outputs_still_validate():
    old = {"summary": "无行动", "reasoning": {"portfolio_stance": "持有", "risks_and_invalidation": "—"}}
    assert ChiefOutput.model_validate(old).signal_responses == []
    new = ChiefOutput.model_validate({**old, "signal_responses": [
        {"symbol": "ant", "rule_id": "E1", "response": "decline", "reason": "竞品追平只在单一评测，且份额未降"}]})
    assert new.signal_responses[0].symbol == "ANT"
    with pytest.raises(ValueError):
        SignalResponse(symbol="ANT", rule_id="E1", response="ignore")


# ---- 2.2 the check -------------------------------------------------------------
def test_a_missing_answer_is_named():
    assert sr.check(EXITS, [], []) == ["ANT：E1 缺表态"]


def test_a_written_reason_passes_and_a_bare_one_does_not():
    ok = [{"symbol": "ANT", "rule_id": "E1", "response": "decline", "reason": "追平只出现在一个评测，其他三项仍领先"}]
    assert sr.check(EXITS, ok, []) == []
    bare = [{"symbol": "ANT", "rule_id": "E1", "response": "decline", "reason": "不执行"}]
    assert "没有写明依据" in sr.check(EXITS, bare, [])[0]


def test_a_proposal_must_clear_the_position():
    """User 2026-12-10: an exit signal means clearing the holding; stepping down a tier is not carrying it out."""
    said = [{"symbol": "ANT", "rule_id": "E1", "response": "propose", "reason": "清仓"}]
    assert "没有清仓 ANT" in sr.check(EXITS, said, [])[0]
    to_observe = TradeDecision(symbol="ANT", action="sell", target_weight=0.03, invalidation="E1")
    assert "没有清仓 ANT" in sr.check(EXITS, said, [to_observe])[0]
    buy = TradeDecision(symbol="ANT", action="buy", notional_usd=1000, invalidation="E1")
    assert sr.check(EXITS, said, [buy])
    assert sr.check(EXITS, said, [sell()], monitored={"ANT"}) == []


def test_an_order_on_a_monitored_symbol_must_cite_an_exit_rule():
    plain = TradeDecision(symbol="ANT", action="sell", target_weight=0.03, invalidation="跌破 200")
    assert sr.check({}, [], [plain], monitored={"ANT"}) == ["ANT：订单的 invalidation 没有引用退出规则编号（如 E1）"]
    assert sr.check({}, [], [TradeDecision(symbol="NVDA", action="sell", qty=1)], monitored={"ANT"}) == []


# ---- 2.2 the node and its routes ---------------------------------------------------
def state(**kw):
    base = {"cycle_id": "gate-test", "as_of": NOW, "source": "chief", "decide": True, "use_llm": True,
                "research_snapshot": {"optional_items": []}}
    base.update(kw)
    return ChiefDecisionState(**base)


class Repo:
    def __init__(self):
        self.store, self.cycles = object(), []

    def create_cycle(self, **kw):
        self.cycles.append(kw["cycle_id"])


@pytest.fixture
def gated(monkeypatch):
    repo = Repo()
    monkeypatch.setattr(graph, "_decision_repo", lambda: repo)
    monkeypatch.setattr(sr, "gate_enabled", lambda: True)
    monkeypatch.setattr(sr, "gate", lambda store, snap, responses, decisions: (
        sr.check(EXITS, responses, decisions, monitored={"ANT"}), {"exits": EXITS, "monitor_refs": ["tm-1"]}))
    return repo


def test_a_missing_answer_goes_back_to_the_chief_not_to_risk(gated):
    s = state()
    out = graph.signal_gate(s)
    assert out["signal_gate_missing"] == ["ANT：E1 缺表态"] and out["signal_rounds"] == 1
    assert graph.route_after_signal_gate(s.model_copy(update=out)) == "revise"


def test_a_reason_passes_on_to_risk(gated):
    said = [{"symbol": "ANT", "rule_id": "E1", "response": "decline", "reason": "追平只出现在一个评测，其他三项仍领先"}]
    out = graph.signal_gate(state(signal_responses=said))
    assert out["signal_gate_missing"] == []
    assert graph.route_after_signal_gate(state(**out)) == "risk"


def test_send_backs_count_against_the_revision_limit(gated):
    s = state(risk_round=1, signal_rounds=1, max_risk_rounds=3)
    out = graph.signal_gate(s)
    assert graph.route_after_signal_gate(s.model_copy(update=out)) == "manual_review"
    assert gated.cycles == ["gate-test"]            # manual review needs the cycle even if Risk never ran
    reason = graph._manual_review_reason(s.model_copy(update=out))
    assert "表态关口退回 2 次后仍缺表态：ANT：E1 缺表态" in reason
    # and a Risk rejection after a send-back is out of rounds sooner
    assert graph.route_after_persist(state(risk_round=2, signal_rounds=1, max_risk_rounds=3, decisions=[sell()],
                                           risk_review=_rejected())) == "manual_review"


def test_a_seeded_run_has_no_chief_to_answer_and_passes(gated):
    assert graph.signal_gate(state(decide=False)) == {"signal_gate_missing": []}


def test_the_revision_asks_for_the_missing_answer(gated, monkeypatch):
    seen = {}

    def fake(context_text, **kw):
        seen["context"] = context_text
        return decide.ChiefResult(cycle_id="c", as_of=NOW, summary="清仓 ANT", decisions=[sell()],
                                  signal_responses=[{"symbol": "ANT", "rule_id": "E1", "response": "propose",
                                                     "reason": "清仓"}])

    monkeypatch.setattr(decide, "from_context", fake)
    out = graph.chief_revise(state(signal_gate_missing=["ANT：E1 缺表态"], signal_rounds=1, context_text="CTX"))
    assert "缺少的表态：\n- ANT：E1 缺表态" in seen["context"] and "signal_responses" in seen["context"]
    assert out["signal_responses"][0]["response"] == "propose"
    assert graph.signal_gate(state(**{k: out[k] for k in ("decisions", "signal_responses")}))["signal_gate_missing"] == []


def test_the_answers_are_recorded_with_the_revision():
    said = [{"symbol": "ANT", "rule_id": "E1", "response": "decline", "reason": "追平只出现在一个评测，其他三项仍领先"}]
    rationale = graph._revision_rationale(state(signal_responses=said, signal_detail={"monitor_refs": ["tm-1"]},
                                                summary="无行动"))
    assert rationale["signal_responses"] == said and rationale["signal_monitor_refs"] == ["tm-1"]


def _rejected():
    from ats.schemas.risk import DecisionRiskReview

    return DecisionRiskReview(verdict="rejected")


def test_the_gate_reads_only_the_runs_frozen_in_the_snapshot(monkeypatch):
    from test_chief_thesis_monitor import payload

    from ats.agents.chief import assemble as asm

    seen = []

    def latest(store, role, scope, projection_id="", content_hash=""):
        seen.append((scope.id, projection_id, content_hash))
        return {"payload": payload(exit_holds=True)}

    monkeypatch.setattr(asm, "_latest_row", latest)
    snap = {"optional_items": [{"category": "thesis_monitor", "scope_id": "ANT", "projection_id": "tm-1",
                                "content_hash": "h-tm-1"},
                               {"category": "fundamental_material", "scope_id": "NVDA", "projection_id": "m-1",
                                "content_hash": "h-m-1"}]}
    missing, detail = sr.gate(object(), snap, [], [])
    assert seen == [("ANT", "tm-1", "h-tm-1")]
    assert missing == ["ANT：E1 缺表态"] and detail == {"exits": {"ANT": ["E1"]}, "monitor_refs": ["tm-1"]}
    assert sr.gate(object(), {"optional_items": []}, [], [])[0] == []


def test_while_the_switch_is_off_a_miss_is_recorded_and_the_revision_goes_on(gated, monkeypatch):
    monkeypatch.setattr(sr, "gate_enabled", lambda: False)
    s = state()
    out = graph.signal_gate(s)
    assert out["signal_gate_missing"] == [] and out["signal_detail"]["would_send_back"] == ["ANT：E1 缺表态"]
    assert graph.route_after_signal_gate(s.model_copy(update=out)) == "risk"
    assert "signal_gate（只记录）" in out["risk_notes"][-1]


def test_the_switch_is_on():
    """User 2026-12-10, after the synthetic replay (2.3) and the regression gate (7.1)."""
    assert sr.gate_enabled() is True
