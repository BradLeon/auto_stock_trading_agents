"""Risk-register seeds fixed in config, and the hit-key check (l1-model-layer-coverage 2.1, 2.4)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from ats.agents.fundamental import material as mat
from ats.config import load_pead_config
from ats.schemas.pead import PeadConfig

from test_fundamental_material import Store

NOW = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
SEED = [{"key": "1a", "label": "算力开支可持续性", "falsifier": "推理算力费用占收入连续两季上升"},
        {"key": "4", "label": "从卖 token 到嵌入工作流", "falsifier": "云渠道收入绝对额下降"}]


@pytest.fixture
def no_baseline(monkeypatch):
    from ats.agents.fundamental import routine

    monkeypatch.setattr(routine, "load_baseline", lambda store, symbol: {"symbol": symbol, "narrative": "",
                                                                         "dim_keys": [], "baseline_refs": []})
    monkeypatch.setattr(mat, "_now", lambda: NOW)
    monkeypatch.setattr(mat, "register_seed", lambda symbol: [dict(item) for item in SEED])


def _reading(*items):
    return lambda ctx: mat.RiskRegisterView(items=[mat.RiskItemView(**item) for item in items])


def test_a_seed_initialises_the_register_without_a_baseline(no_baseline):
    store, seen = Store(), {}

    def rate(ctx):
        seen["ctx"] = ctx
        return _reading({"key": "1a", "label": "x", "falsifier": "y", "status": "not_touched",
                         "rationale": "424B4 只有一期"})(ctx)

    mat.build_register(store, "ANT", rate=rate)
    payload = mat.latest_register(store, "ANT")["payload"]

    assert payload["seeded"] is True
    assert [i["key"] for i in payload["items"]] == ["1a", "4"]
    assert "1a: 算力开支可持续性 — 证伪：推理算力费用占收入连续两季上升" in seen["ctx"]
    assert payload["items"][1]["status"] == "unknown" and payload["items"][1]["rationale"] == "模型未判读此项"


def test_the_model_cannot_rewrite_drop_or_add_seeded_items(no_baseline):
    store = Store()
    mat.build_register(store, "ANT", rate=_reading(
        {"key": "1a", "label": "改写的名称", "falsifier": "改写的证伪条件", "status": "touched", "rationale": "承诺增速快"},
        {"key": "model_lead", "label": "模型领先", "falsifier": "被追平"}))
    items = mat.latest_register(store, "ANT")["payload"]["items"]

    assert [(i["key"], i["label"], i["falsifier"]) for i in items] == [(s["key"], s["label"], s["falsifier"])
                                                                         for s in SEED]
    assert items[0]["status"] == "touched" and items[0]["rationale"] == "承诺增速快"


def test_a_target_without_a_seed_keeps_the_free_register(monkeypatch):
    monkeypatch.setattr(mat, "_now", lambda: NOW)
    from ats.agents.fundamental import routine

    monkeypatch.setattr(routine, "load_baseline", lambda store, symbol: {})
    store = Store()
    mat.build_register(store, "NVDA", rate=_reading({"key": "key_person", "label": "CEO", "falsifier": "离任"}))
    payload = mat.latest_register(store, "NVDA")["payload"]
    assert payload["seeded"] is False and payload["items"][0]["key"] == "key_person"


def test_seed_keys_must_be_unique():
    with pytest.raises(ValueError, match="unique"):
        PeadConfig.model_validate({"symbol": "ANT", "risk_register_seed": [SEED[0], SEED[0]]})


def test_ant_config_declares_the_six_questions():
    seed = load_pead_config("ANT").risk_register_seed
    assert [item.key for item in seed] == ["1a", "1b", "2a", "2b", "3", "4"]
    assert all(item.falsifier for item in seed)


def test_hits_accept_register_keys_dimensions_thesis_lines_and_off_register():
    register = {"payload": {"items": SEED}}
    accepted = ["1a", " 4 ", "gross_margin", "thesis: 收入增速维持", "falsifier：云渠道收入下降", "Thesis: x",
                "清单外：CFO 离任"]
    assert mat.unregistered_hits(accepted, register, dim_keys=["gross_margin"]) == []
    assert mat.unregistered_hits(["model_lead", "1a", "revenue"], register, dim_keys=["gross_margin"]) == \
        ["model_lead", "revenue"]
    # a bare sentence, an empty label and an off-register mark without an explanation are not accepted
    assert mat.unregistered_hits(["资产负债表转向重承诺", "thesis:", "清单外", "expectation: revenue"], register) == \
        ["资产负债表转向重承诺", "thesis:", "清单外", "expectation: revenue"]
    assert mat.unregistered_hits(["key_person"], None) == ["key_person"]


def test_a_review_with_an_unregistered_hit_is_rejected_and_not_published(no_baseline, monkeypatch):
    from ats.agents.fundamental.entry import material_request
    from ats.workflow import read_scope
    from test_fundamental_material import BRIEF, _review_view

    monkeypatch.setattr(read_scope, "read_projection", lambda store, **kw: BRIEF)
    store = Store()
    mat.build_register(store, "ANT", rate=_reading({"key": "1a", "label": "x", "falsifier": "y"}))
    request = material_request("ANT", component_refs=["brief-1#NVDA-1"])

    with pytest.raises(mat.HitItemsRejected, match=r"\['model_lead'\].*Register keys: \['1a', '4'\]"):
        mat.run_material_pass(request, store=store, rate=lambda ctx: _review_view(hit_items=["model_lead", "1a"]))
    assert not [e for e in store.saved if e.agent_role == "fundamental_material_review"]

    mat.run_material_pass(request, store=store,
                          rate=lambda ctx: _review_view(hit_items=["1a", "清单外：大客户转向竞品"]))
    published = [e for e in store.saved if e.agent_role == "fundamental_material_review"]
    assert published[0].payload["hit_items"] == ["1a", "清单外：大客户转向竞品"]
