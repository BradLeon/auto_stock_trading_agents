"""Name weights for members without a cross-section and multi-layer names (l1-model-layer-coverage 4.2, 4.3)."""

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


def test_a_member_without_a_cross_section_takes_its_share_and_the_layer_is_scaled_into_budget():
    review = _review(("L1_app", [BasketRow(symbol="GOOG", rank=1, weight=0.15)],
                      [LayerNameCall(symbol="ANT", stance="持有", rationale="披露的 RPO 覆盖率仅 1 期")]))
    out = allocation_extras(review, {"L1_app": 0.15}, {}, members={"L1_app": ["ANT", "GOOG"]})
    names = _names(out, "L1_app")

    assert names["ANT"]["basis"] == "非量化" and names["ANT"]["view"] == "持有"
    assert names["GOOG"]["basis"] == "quant"
    # GOOG 1.0 and ANT 0.6 of the budget, scaled together into 15% (user 2026-12-08)
    assert names["GOOG"]["weight"] == pytest.approx(0.15 / 1.6)
    assert names["ANT"]["weight"] == pytest.approx(0.09 / 1.6)
    assert sum(n["weight"] for n in names.values()) == pytest.approx(0.15)
    tp.SectorAllocationPayload(sector="x", stance="overweight", target_weight=0.15, rationale="r", **out)


def test_weights_within_budget_are_not_scaled():
    review = _review(("L1_app", [BasketRow(symbol="GOOG", rank=1, weight=0.04)],
                      [LayerNameCall(symbol="ANT", stance="减持")]))
    names = _names(allocation_extras(review, {"L1_app": 0.15}, {}, members={"L1_app": ["ANT", "GOOG"]}), "L1_app")
    assert names["GOOG"]["weight"] == pytest.approx(0.04) and names["ANT"]["weight"] == pytest.approx(0.045)


def test_a_member_with_neither_appears_without_a_weight_and_with_a_gap():
    review = _review(("L1_app", [BasketRow(symbol="GOOG", rank=1, weight=0.15)], []))
    out = allocation_extras(review, {"L1_app": 0.15}, {}, members={"L1_app": ["ANT", "GOOG"]})

    ant = _names(out, "L1_app")["ANT"]
    assert ant["basis"] == "无判断" and ant["weight"] is None
    assert any("ANT" in g and "没有给出判断" in g for g in out["layers"][0]["gaps"])
    assert _names(out, "L1_app")["GOOG"]["weight"] == pytest.approx(0.15)       # nothing to scale


def test_a_multi_layer_name_appears_per_layer_with_its_fraction_and_a_holding_cap():
    split = {"GOOG": {"L1_app": 0.3, "L2_cloud": 0.5, "L5_chip_design": 0.2}}
    review = _review(("L1_app", [BasketRow(symbol="GOOG", rank=1, weight=0.045)], []),
                     ("L2_cloud", [BasketRow(symbol="GOOG", rank=1, weight=0.10)], []),
                     ("L5_chip_design", [BasketRow(symbol="GOOG", rank=1, weight=0.04)], []))
    out = allocation_extras(review, {"L1_app": 0.15, "L2_cloud": 0.25, "L5_chip_design": 0.12}, {}, splits=split)

    assert [(n["layer"], n["layer_fraction"]) for n in out["names"]] == \
        [("L1_app", 0.3), ("L2_cloud", 0.5), ("L5_chip_design", 0.2)]
    cap = out["position_caps"][0]
    assert cap["symbol"] == "GOOG" and cap["cap"] == pytest.approx(0.15) and cap["binding_layer"] == "L1_app"
    assert cap["by_layer"] == pytest.approx({"L1_app": 0.15, "L2_cloud": 0.20, "L5_chip_design": 0.20})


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
