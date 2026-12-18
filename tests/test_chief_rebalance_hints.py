"""Layer rebalancing hints in the Chief context (l1-model-layer-coverage D7, 4.4)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from ats.agents.chief.rebalance import bands, layer_hints
from ats.schemas.risk import LayerExposure, SymbolLayer

NOW = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)


def _review(chain, held, *, age=timedelta(hours=1)):
    return SimpleNamespace(as_of=NOW - age, chain_layers=chain, symbol_layers=held)


def _q(sym, layer, rank, ranked, view=""):
    return {"symbol": sym, "layer": layer, "basis": "quant", "rank": rank, "ranked": ranked, "view": view}


ALLOC = {
    "layers": [{"layer": "L1_app", "allocation": "超配"}, {"layer": "L2_cloud", "allocation": "超配"},
               {"layer": "L5_chip_design", "allocation": "超配"}],
    "names": [_q("GOOG", "L1_app", 1, 1, "持有"),
              {"symbol": "ANT", "layer": "L1_app", "basis": "无判断"},
              _q("MSFT", "L2_cloud", 1, 3, "增持"), _q("AMZN", "L2_cloud", 2, 3, "增持"),
              _q("GOOG", "L2_cloud", 3, 3, "持有"),
              {"symbol": "META", "layer": "L2_cloud", "basis": "非量化", "view": "减持"},
              _q("AVGO", "L5_chip_design", 1, 4, "增持"), _q("AMD", "L5_chip_design", 2, 4, "增持"),
              _q("GOOG", "L5_chip_design", 3, 4), _q("MRVL", "L5_chip_design", 4, 4, "持有"),
              {"symbol": "NVDA", "layer": "L5_chip_design", "basis": "非量化", "view": "持有"}],
}
SPLIT = {"L1_app": 0.3, "L2_cloud": 0.5, "L5_chip_design": 0.2}


def _book():
    chain = [LayerExposure(key="L1_app", weight=0.115, cap=0.15, allocation="超配"),
             LayerExposure(key="L2_cloud", weight=0.134, cap=0.25, allocation="超配"),
             LayerExposure(key="L5_chip_design", weight=0.259, cap=0.20, allocation="超配")]
    held = [SymbolLayer(symbol="GOOG", layer="L1_app+L2_cloud+L5_chip_design", weight=0.185, split=SPLIT),
            SymbolLayer(symbol="ANT", layer="L1_app", weight=0.06),
            SymbolLayer(symbol="MSFT", layer="L2_cloud", weight=0.041),
            SymbolLayer(symbol="NVDX", layer="L5_chip_design", weight=0.12),     # 2x NVDA, ranked as NVDA
            SymbolLayer(symbol="MRVL", layer="L5_chip_design", weight=0.10)]
    return _review(chain, held)


def _resolve(sym):
    return {"NVDX": "NVDA"}.get(sym, sym)


def _text(alloc=ALLOC, review=None):
    return layer_hints(alloc, review or _book(), now=NOW, resolve=_resolve)


def test_bands_leave_a_buffer_between_entering_and_leaving():
    assert bands(1) == (1, 0) and bands(3) == (1, 1) and bands(4) == (2, 1) and bands(7) == (3, 2)


def test_an_over_cap_layer_lists_the_weakest_holdings_first():
    text = _text()
    l5 = text[text.index("L5_chip_design"):]
    assert "**超限 5.9%**" in l5
    trim = l5[l5.index("超限先减"):].splitlines()[0]
    assert trim.index("NVDA") < trim.index("MRVL") < trim.index("GOOG")     # unranked, then rank 4, then rank 3
    assert "可加优先：" not in l5.split("\n多层")[0]


def test_a_layer_with_room_lists_the_entering_band_and_marks_what_is_held():
    text = _text()
    l2 = text[text.index("L2_cloud"):text.index("L5_chip_design")]
    assert "余量 11.6%" in l2
    assert "可加优先：MSFT（第1/3，判增持，已持 4.1%）" in l2
    assert "AMZN" not in l2.split("可加优先")[1].splitlines()[0]             # rank 2 of 3 is the middle, not entering
    assert "换出候选：GOOG（第3/3，判持有）" in l2


def test_a_held_member_without_a_rank_is_never_an_add():
    l1 = _text()[: _text().index("L2_cloud")]
    assert "ANT 6.0%（层内无排名（无截面、无判断））" in l1
    assert "ANT：层内无排名，不列为可加优先" in l1
    assert "可加优先：GOOG" in l1


def test_a_split_name_with_different_hints_per_layer_is_shown_side_by_side():
    text = _text()
    assert "GOOG：L1_app 进入带、L2_cloud 退出带、L5_chip_design 中段" in text
    assert "GOOG 9.2%" in text and "GOOG 5.5%" in text                      # 18.5% × 0.5 and × 0.3


def test_a_reduce_call_alone_makes_a_rotate_out_candidate():
    review = _review([LayerExposure(key="L2_cloud", weight=0.05, cap=0.25, allocation="超配")],
                     [SymbolLayer(symbol="META", layer="L2_cloud", weight=0.05)])
    assert "换出候选：META（层内无排名（无截面，判减持））" in _text(review=review)


def test_no_hint_without_a_current_review_or_an_allocation():
    assert "没有风控审查" in layer_hints(ALLOC, None, now=NOW)
    assert "已超过 1 天" in layer_hints(ALLOC, _review([], [], age=timedelta(days=2)), now=NOW)
    assert "行业配置不可用" in layer_hints(None, _book(), now=NOW)


def test_an_allocation_published_before_ranking_gives_no_hint():
    old = {"layers": ALLOC["layers"], "names": [{"symbol": "GOOG", "layer": "L1_app", "basis": "quant", "weight": 0.15}]}
    assert "没有层内排名" in layer_hints(old, _book(), now=NOW)
