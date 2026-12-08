"""Layer names rank relative strength without weights; multi-layer names; the 5.0 entity map (l1-model-layer-coverage)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import ats.agent.task_projection as tp
from ats.agents.sector.review import allocation_extras
from ats.schemas.sector import BasketRow, LayerBasket, LayerNameCall, LayerVerdict

NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)


def _review(*layers):
    """layers: (key, [BasketRow...], [LayerNameCall...])"""
    verdicts = [LayerVerdict(layer_key=k, as_of=NOW, layer_status="expanding", name_calls=calls)
                for k, _rows, calls in layers]
    baskets = [LayerBasket(layer_key=k, as_of=NOW, layer_cap=0.15, rows=rows) for k, rows, _calls in layers if rows]
    return SimpleNamespace(layer_verdicts=verdicts, baskets=baskets, rotation_advice="")


def _names(out, layer):
    return {n["symbol"]: n for n in out["names"] if n["layer"] == layer}


def test_names_rank_relative_strength_and_carry_no_weight():
    review = _review(("L2_cloud", [BasketRow(symbol="AMZN", rank=2, quant_rank=3, weight=0.04),
                                   BasketRow(symbol="MSFT", rank=1, quant_rank=1, weight=0.16)],
                      [LayerNameCall(symbol="META", stance="减持", rationale="capex 回报存疑")]))
    out = allocation_extras(review, {"L2_cloud": 0.25}, {}, members={"L2_cloud": ["MSFT", "AMZN", "META"]})
    names = _names(out, "L2_cloud")

    assert (names["MSFT"]["rank"], names["MSFT"]["ranked"], names["MSFT"]["quant_rank"]) == (1, 2, 1)
    assert (names["AMZN"]["rank"], names["AMZN"]["quant_rank"]) == (2, 3)
    assert names["META"]["basis"] == "非量化" and names["META"]["view"] == "减持" and names["META"]["rank"] is None
    assert all(n["weight"] is None for n in out["names"])
    assert "position_caps" not in out
    tp.SectorAllocationPayload(sector="x", stance="overweight", target_weight=0.25, rationale="r", **out)


def test_a_member_with_neither_appears_without_a_weight_and_with_a_gap():
    review = _review(("L1_app", [BasketRow(symbol="GOOG", rank=1, weight=0.15)], []))
    out = allocation_extras(review, {"L1_app": 0.15}, {}, members={"L1_app": ["ANT", "GOOG"]})

    ant = _names(out, "L1_app")["ANT"]
    assert ant["basis"] == "无判断" and ant["weight"] is None
    assert any("ANT" in g and "没有给出判断" in g and "无排名" in g for g in out["layers"][0]["gaps"])
    assert _names(out, "L1_app")["GOOG"]["rank"] == 1


def test_a_multi_layer_name_appears_per_layer_with_its_fraction_and_no_holding_cap():
    split = {"GOOG": {"L1_app": 0.3, "L2_cloud": 0.5, "L5_chip_design": 0.2}}
    review = _review(("L1_app", [BasketRow(symbol="GOOG", rank=1, weight=0.045)], []),
                     ("L2_cloud", [BasketRow(symbol="GOOG", rank=1, weight=0.10)], []),
                     ("L5_chip_design", [BasketRow(symbol="GOOG", rank=1, weight=0.04)], []))
    out = allocation_extras(review, {"L1_app": 0.15, "L2_cloud": 0.25, "L5_chip_design": 0.12}, {}, splits=split)

    assert [(n["layer"], n["layer_fraction"]) for n in out["names"]] == \
        [("L1_app", 0.3), ("L2_cloud", 0.5), ("L5_chip_design", 0.2)]
    assert "position_caps" not in out


def test_the_layer_projection_carries_the_analyst_calls_and_old_payloads_keep_their_hash():
    from ats.agents.layer.layer_review import projection_extras

    layer = SimpleNamespace(key="L1_app", tickers=[SimpleNamespace(symbol="ANT")], claims=[])
    verdict = LayerVerdict(layer_key="L1_app", as_of=NOW, layer_status="expanding",
                           name_calls=[LayerNameCall(symbol="ANT", stance="增持", rationale="r")])
    extras = projection_extras(layer, verdict, [])
    assert extras["name_calls"] == [{"symbol": "ANT", "subgroup": "", "stance": "增持", "rationale": "r",
                                     "self_reported_only": False}]
    base = {"layer": "L1_app", "status": "expanding", "summary": "s", "findings": ["f"], "confidence": 0.5}
    assert "name_calls" not in json.loads(tp.LayerAnalysisPayload(**base).payload_json())
    assert tp.LayerAnalysisPayload(**base, name_calls=extras["name_calls"]).name_calls[0].stance == "增持"


def test_allocation_names_without_the_new_fields_dump_as_before():
    body = json.loads(tp.SectorAllocationPayload(
        sector="x", stance="neutral", target_weight=0.1, rationale="r",
        names=[{"symbol": "TSM", "layer": "L7", "weight": 0.1}]).payload_json())
    assert "basis" not in body["names"][0] and "layer_fraction" not in body["names"][0]
    assert "position_caps" not in body


def test_a_reading_on_the_evidence_entity_lands_on_the_member_security():
    """5.0: the ledger keys Anthropic as ANTHROPIC, the roster as ANT; the cross-section row must still find it."""
    from ats.agents.layer.layer_review import projection_extras
    from ats.schemas.chain import EntityReading

    claim = SimpleNamespace(id="c1", kind="cross_section", statement="s",
                            witnesses=[SimpleNamespace(entity="ANTHROPIC")])
    layer = SimpleNamespace(key="L1_app", tickers=[SimpleNamespace(symbol="ANT"), SimpleNamespace(symbol="GOOG")],
                            claims=[claim])
    assessment = SimpleNamespace(claim_id="c1", layer="L1_app", verdict="supportive",
                                 entity_readings=[EntityReading(entity="ANTHROPIC", standing="strong",
                                                                basis="corroborated", evidence_clusters=3)])
    verdict = LayerVerdict(layer_key="L1_app", as_of=NOW, layer_status="expanding")
    extras = projection_extras(layer, verdict, [assessment])

    ant = next(r for r in extras["cross_section"] if r["symbol"] == "ANT")
    assert ant["standing"] == "strong" and ant["rank"] == 1
    assert not any(e["symbol"] == "ANTHROPIC" for e in extras["entities"])     # not listed again as a witness
