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


def test_hits_must_be_register_keys_or_marked_off_register():
    register = {"payload": {"items": SEED}}
    assert mat.unregistered_hits(["1a", " 4 ", "清单外：CFO 离任"], register) == []
    assert mat.unregistered_hits(["model_lead", "1a"], register) == ["model_lead"]
    assert mat.unregistered_hits(["key_person"], None) == ["key_person"]
