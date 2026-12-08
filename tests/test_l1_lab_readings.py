"""L1 claims ②④⑤ readers and the evidence-reading name ranking (l1-model-layer-coverage, 12-08 claims)."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import ats.data.sources.governed_observer as g
from ats.agents.sector.review import allocation_extras
from ats.data.sources import l1_lab_readings as L
from ats.schemas.sector import BasketRow, LayerBasket, LayerNameCall, LayerVerdict

NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)


def _row(metric, period, basis, value):
    return {"metric": metric, "period": period, "period_basis": basis, "value": value, "bucket": ""}


def test_quarters_follow_from_year_to_date_totals_only_where_they_can_be_subtracted():
    rows = [_row("expense.cost_of_revenue", "2025-06-30", "ytd_6m", 1019.0),
            _row("expense.cost_of_revenue", "2025-09-30", "ytd_9m", 1796.0),
            _row("expense.cost_of_revenue", "2025-12-31", "annual", 2773.0),
            _row("expense.cost_of_revenue", "2026-06-30", "ytd_6m", 2380.0),
            _row("revenue.total", "2026-03-31", "quarter", 4731.0)]
    quarters = {q["period"]: q for q in L._quarterly(rows, "expense.cost_of_revenue")}

    assert quarters["2025-09-30"]["value"] == 777.0 and quarters["2025-09-30"]["derived"]
    assert quarters["2025-12-31"]["value"] == 977.0
    assert "2026-06-30" not in quarters and "2026-03-31" not in quarters   # H1 alone is not a quarter


def test_share_direction_needs_two_full_windows():
    assert L._window_change([("w", 1.0)] * 7) is None
    before, now, rate = L._window_change([("w", 10.0)] * 4 + [("w", 12.0)] * 4)
    assert (before, now) == (10.0, 12.0) and abs(rate - 0.2) < 1e-9
    assert L._direction(rate, L.SHARE_CHANGE_THRESHOLD) == "up"
    assert L._direction(0.05, L.SHARE_CHANGE_THRESHOLD) == "flat"


def test_a_self_reported_or_single_lab_score_is_never_a_lead():
    matrix = {"matrix": [
        {"benchmark_id": "a", "comparability_group": "a/v1", "lab_id": "ANTHROPIC", "score": 80,
         "source_type": "third_party_evaluation"},
        {"benchmark_id": "a", "comparability_group": "a/v1", "lab_id": "OPENAI", "score": 90,
         "source_type": "self_reported"},
        {"benchmark_id": "a", "comparability_group": "a/v1", "lab_id": "GOOGLE", "score": 70,
         "source_type": "third_party_evaluation"},
        {"benchmark_id": "b", "comparability_group": "b/v1", "lab_id": "OPENAI", "score": 50,
         "source_type": "third_party_evaluation"}]}
    assert L._leads(matrix) == {("a", "a/v1"): "ANTHROPIC"}


def test_direct_observers_read_products_without_a_packet(monkeypatch):
    seen = {}
    monkeypatch.setattr(L, "lab_competition_points", lambda products: seen.setdefault("lab", ["x"]))
    monkeypatch.setattr("ats.data.products.base.get_data_products", lambda: "P")
    monkeypatch.setattr(g, "_observe", lambda observer: (_ for _ in ()).throw(AssertionError("no packet")))
    assert g.fetch(observer=g.LAB_COMPETITION) == ["x"]


def test_company_disclosed_revenue_joins_commercialization_even_when_the_packet_is_unreadable(monkeypatch):
    rows = [_row("revenue.total", f"{y}-{md}", "quarter", v) for (y, md, v) in (
        ("2025", "12-31", 2040e6), ("2026", "03-31", 4731e6), ("2026", "06-30", 11555e6),
        ("2026", "09-30", 16956e6))]
    monkeypatch.setattr(L, "_disclosure_rows", lambda products: rows)
    monkeypatch.setattr("ats.data.products.base.get_data_products", lambda: "P")
    monkeypatch.setattr(g, "_observe", lambda observer: {"status": "unavailable"})

    [point] = g.fetch(observer=g.COMMERCIALIZATION)
    assert (point.entity, point.source_entity, point.stance, point.observation_type) == (
        "ANTHROPIC", "ANTHROPIC", "incumbent", "reported_actual")
    assert point.direction == "up" and point.concept == "frontier_revenue_scale_trend"
    assert "公司披露" in point.evidence_span and "不拼接" in point.evidence_span


def _review(readings, calls=()):
    verdict = LayerVerdict(layer_key="L1_app", as_of=NOW, layer_status="expanding", name_calls=list(calls),
                           evidence_ranking=readings)
    basket = LayerBasket(layer_key="L1_app", as_of=NOW, layer_cap=0.15,
                         rows=[BasketRow(symbol="GOOG", rank=1, weight=0.1)])
    return SimpleNamespace(layer_verdicts=[verdict], baskets=[basket], rotation_advice="")


def _names(out):
    return {n["symbol"]: n for n in out["names"]}


def test_evidence_ranking_ranks_members_only_and_quotes_the_unlisted_peer():
    review = _review([{"symbol": "OPENAI", "standing": "strong", "basis": "self_reported"},
                      {"symbol": "ANT", "standing": "strong", "basis": "corroborated", "reason": "企业付费领先"},
                      {"symbol": "GOOG", "standing": "weak", "basis": "thin"}])
    out = allocation_extras(review, {"L1_app": 0.15}, {}, members={"L1_app": ["GOOG", "ANT"]},
                            rankings={"L1_app": "evidence_readings"})
    names = _names(out)

    assert "OPENAI" not in names                                   # cannot be held: context, not a rank
    assert (names["ANT"]["rank"], names["ANT"]["ranked"], names["ANT"]["basis"]) == (1, 2, "证据读数")
    assert names["GOOG"]["rank"] == 2 and names["GOOG"]["quant_rank"] is None   # financial row ignored
    assert "对照 OPENAI 强" in names["ANT"]["rationale"]


def test_equal_standing_shares_a_rank_and_an_unread_member_has_no_rank():
    review = _review([{"symbol": "ANT", "standing": "neutral"}, {"symbol": "GOOG", "standing": "unknown"}],
                     calls=[LayerNameCall(symbol="GOOG", stance="持有", rationale="r")])
    out = allocation_extras(review, {"L1_app": 0.15}, {}, members={"L1_app": ["GOOG", "ANT"]},
                            rankings={"L1_app": "evidence_readings"})
    names = _names(out)
    assert (names["ANT"]["rank"], names["ANT"]["ranked"]) == (1, 1)
    assert names["GOOG"]["rank"] is None and names["GOOG"]["basis"] == "非量化"
    assert any("GOOG" in gap and "没有可用读数" in gap for gap in out["layers"][0]["gaps"])

    tied = _review([{"symbol": "ANT", "standing": "neutral"}, {"symbol": "GOOG", "standing": "neutral"}])
    out = allocation_extras(tied, {"L1_app": 0.15}, {}, members={"L1_app": ["GOOG", "ANT"]},
                            rankings={"L1_app": "evidence_readings"})
    assert {n["rank"] for n in out["names"]} == {1}


def test_l1_declares_the_three_questions_and_ranks_by_evidence():
    from ats.config import load_sector_config

    layer = next(item for item in load_sector_config("ai_hardware").layers if item.key == "L1_app")
    claims = {c.id: c for c in layer.claims}
    assert layer.name_ranking == "evidence_readings"
    relative = claims["ai_frontier_lab_relative_strength"]
    assert relative.kind == "relative" and relative.entities == ["ANTHROPIC", "OPENAI", "GOOG"]
    assert all(c.direct for c in relative.concepts)
    assert claims["ai_model_unit_economics"].kind == "common"
    assert "可持续" in claims["ai_frontier_labs_commercialization"].statement


def test_a_reading_names_the_security_it_stands_for_and_flags_the_unlisted_peer():
    from ats.agents.sector.assemble import _cohort_label
    from ats.config import load_sector_config

    layer = next(item for item in load_sector_config("ai_hardware").layers if item.key == "L1_app")
    assert _cohort_label(layer, "ANTHROPIC") == "ANTHROPIC（即本层成员 ANT，已上市可交易）"
    assert _cohort_label(layer, "GOOG") == "GOOG"
    assert _cohort_label(layer, "OPENAI") == "OPENAI（未上市，只作比较）"


def test_the_peer_comparison_survives_the_rationale_cap():
    long_reason = "很长的判读理由" * 60
    review = _review([{"symbol": "OPENAI", "standing": "neutral", "basis": "self_reported"},
                      {"symbol": "ANT", "standing": "strong", "basis": "corroborated", "reason": long_reason}])
    out = allocation_extras(review, {"L1_app": 0.15}, {}, members={"L1_app": ["GOOG", "ANT"]},
                            rankings={"L1_app": "evidence_readings"})
    assert _names(out)["ANT"]["rationale"].startswith("对照 OPENAI 中性")
