"""L1 claims ②④⑤ readers and the evidence-reading name ranking (l1-model-layer-coverage, 12-08 claims)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import ats.data.sources.governed_observer as g
from ats.agents.sector.review import allocation_extras
from ats.data.products import l1_reading_ledger as ledger_product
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


def _weeks(end, count):
    return [(date.fromisoformat(end) - timedelta(days=7 * i)).isoformat() for i in reversed(range(count))]


def _ramp(monkeypatch, shares):
    import ats.data.products.ramp_ai_index as ramp

    rows = [{"maker": maker, "period": week, "value": value} for maker, s in shares.items() for week, value in s.items()]
    monkeypatch.setattr(ramp, "ramp_token_spend_share_series", lambda products: {
        "status": "ok", "rows": rows, "periods": sorted({r["period"] for r in rows})})
    return {p.entity: p for p in L._ramp_spend_share("P")}


def test_weeks_labelled_by_two_weekdays_are_not_mixed(monkeypatch):
    # 2026-12-04 in production: Sunday labels sat between the Friday ones, so "the last 8 points" spanned 5 weeks
    # and Google's flat share (1.66 -> 1.71) was recorded as rising (1.39 -> 1.71).
    friday = dict(zip(_weeks("2026-12-04", 8), [1.87, 1.97, 1.41, 1.38, 1.38, 1.48, 1.68, 2.31]))
    sunday = dict(zip(_weeks("2026-11-15", 3), [1.39, 1.41, 1.36]))
    point = _ramp(monkeypatch, {"Google": friday | sunday})["GOOG"]

    assert (point.direction, point.period) == ("flat", "2026-12-04") and abs(point.value - 1.7125) < 1e-3
    assert "近 4 周均值 1.7% vs 前 4 周 1.7%" in point.evidence_span


def test_a_missing_week_produces_no_share_observation(monkeypatch):
    weeks = dict.fromkeys(_weeks("2026-12-04", 12), 50.0)
    assert "ANTHROPIC" in _ramp(monkeypatch, {"Anthropic": weeks})
    weeks.pop("2026-11-06")
    assert _ramp(monkeypatch, {"Anthropic": weeks}) == {}

    import ats.data.products.openrouter_rankings as orr
    monkeypatch.setattr(orr, "openrouter_author_share_series", lambda products: {
        "status": "ok", "complete_periods": sorted(weeks),
        "rows": [{"author": "anthropic", "period": w, "share": 0.05} for w in weeks]})
    assert L._openrouter_share("P") == []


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
    monkeypatch.setattr(g, "_observe", lambda observer, products: (_ for _ in ()).throw(AssertionError("no packet")))
    assert g.fetch(observer=g.LAB_COMPETITION) == ["x"]


def test_company_disclosed_revenue_joins_commercialization_even_when_the_packet_is_unreadable(monkeypatch):
    rows = [_row("revenue.total", f"{y}-{md}", "quarter", v) for (y, md, v) in (
        ("2025", "12-31", 2040e6), ("2026", "03-31", 4731e6), ("2026", "06-30", 11555e6),
        ("2026", "09-30", 16956e6))]
    monkeypatch.setattr(L, "_disclosure_rows", lambda products: rows)
    monkeypatch.setattr("ats.data.products.base.get_data_products", lambda: "P")
    monkeypatch.setattr(g, "_observe", lambda observer, products: {"status": "unavailable"})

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


# --- reading ledger (6.3) ---------------------------------------------------- #
def _ledger(monkeypatch, *, quarters=2, competition=(), economics=()):
    import ats.data.products.gpu_rental_price as gpu
    import ats.data.products.openrouter_rankings as orr
    import ats.data.products.ramp_ai_index as ramp

    rows = [{"period": f"2026-0{3 * i + 3}-30", "value": 1e9 * (i + 1), "derived": ""} for i in range(quarters)]
    monkeypatch.setattr(L, "_revenue_series", lambda products: (rows, {"status": "insufficient_history",
                                                                       "reason": "comparable_point_count=2 < 3"}))
    monkeypatch.setattr(L, "lab_competition_points", lambda products: list(competition))
    monkeypatch.setattr(L, "unit_economics_points", lambda products: list(economics))
    monkeypatch.setattr(L, "_disclosure_rows", lambda products: [
        {"metric": "rpo.total", "period": "2026-09-30"}, {"metric": "commitments.total", "period": "2026-09-30"}])
    monkeypatch.setattr(ramp, "ramp_token_spend_share_series", lambda products: {
        "status": "ok", "rows": [{"maker": "Anthropic"}, {"maker": "OpenAI"}, {"maker": "Google"}]})
    monkeypatch.setattr(ramp, "ramp_paid_adoption_snapshot", lambda products, scope: {
        "status": "ok", "rows": [{"entity_id": "RAMP_VENDOR:ANTHROPIC"}, {"entity_id": "RAMP_VENDOR:OPENAI"}]})
    monkeypatch.setattr(orr, "openrouter_author_share_series", lambda products: {"status": "ok",
                                                                                 "complete_periods": _weeks("2026-12-07", 5)})
    monkeypatch.setattr(orr, "openrouter_estimated_spend_share_series", lambda products, author: {
        "weeks": [], "price_history_start": "2026-11-27"})
    monkeypatch.setattr(orr, "openrouter_model_price_series", lambda products, author: {
        "price_history_start": "2026-11-27"})
    monkeypatch.setattr(gpu, "rental_price", lambda products: {"series": [
        {"gpu_model": "nvidia-h100", "trend": {"status": "thin_sample"}}]})
    return {(r["item"]): r for r in ledger_product.reading_ledger("P")}


def test_ledger_says_why_a_reading_produced_no_observation(monkeypatch):
    ledger = _ledger(monkeypatch)

    revenue = ledger["Anthropic 季度收入"]
    assert revenue["status"] == ledger_product.THIN and "2 个可比季度" in revenue["reading"]      # 5.1: points too few, said so
    assert ledger["Google 企业付费采用率"]["status"] == ledger_product.UNCOVERED                  # no vendor row: not zero
    assert ledger["Anthropic 企业付费采用率"]["status"] == ledger_product.THIN
    assert ledger["Google 收入方向"]["status"] == ledger_product.UNCOVERED
    assert ledger["nvidia-h100 租价"]["status"] == ledger_product.THIN
    assert ledger["nvidia-b200 租价"]["status"] == ledger_product.UNCOVERED
    assert "需满 60 天" in ledger["旗舰模型标价"]["reading"]
    assert ledger["承诺覆盖（RPO ÷ 承诺付款）"]["status"] == ledger_product.THIN
    assert ledger["单位能力成本"]["status"] == ledger_product.UNCOVERED
    assert not any(r["status"] == ledger_product.OBSERVED for r in ledger.values())


def test_ledger_keeps_sources_apart_and_names_proxies(monkeypatch):
    from ats.schemas.chain import SeriesPoint

    margin = SeriesPoint(period="2026-09-30", series="gross_margin_proxy", value=85.7, unit="percent",
                         entity="ANTHROPIC", source_entity="ANTHROPIC", stance="incumbent",
                         observation_type="reported_actual", concept="lab_margin_proxy", direction="up",
                         evidence_span="毛利代理 85.7%")
    openai = SeriesPoint(period="2026-09", series="revenue_direction_openai", value=50, unit="USD bn",
                         entity="OPENAI", source_entity="SACRA", stance="regulator", observation_type="media",
                         concept="revenue_growth_direction", direction="up", evidence_span="OpenAI 50")
    ledger = _ledger(monkeypatch, competition=[openai], economics=[margin])

    assert ledger["Anthropic 毛利代理"]["status"] == ledger_product.OBSERVED
    assert ledger["Anthropic 毛利代理"]["source"].startswith("代理")
    assert ledger["OpenAI 收入方向"]["source"].startswith("第三方估算")
    assert ledger["Anthropic 收入方向"]["source"].startswith("公司披露")

    block = ledger_product.render_reading_ledger(list(ledger.values()))
    assert "不是持平" in block and block.count("\n| ") == len(ledger) + 1


def test_the_l1_analyst_context_carries_the_ledger(monkeypatch):
    from ats.agents.layer import layer_review
    from ats.agents.sector import assemble
    from ats.config import load_sector_config as load_sector

    layer = next(l for l in load_sector("ai_hardware").layers if l.key == "L1_app")
    assert layer.reading_ledger == "l1_lab_readings"
    monkeypatch.setattr(ledger_product, "ledger_block", lambda name, products=None: "## L1 读数台账 stub")
    monkeypatch.setattr(assemble, "layer_evidence_blocks", lambda cfg, layer, assessments: ("", ""))
    monkeypatch.setattr("ats.data.products.sector_inputs.fetch_named", lambda notes: {})
    context = layer_review.build_context(load_sector("ai_hardware"), layer)
    assert "## L1 读数台账 stub" in context
