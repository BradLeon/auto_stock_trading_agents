"""Thesis-monitor narration: skill, role, input boundary, cache and separation (ant-thesis-monitor 3.1, 3.2)."""

from __future__ import annotations

import copy
from datetime import date

import pytest
from test_thesis_engine import FALL, RAMP_UP, FakeInputs, q

from ats.agents.base import load_skill
from ats.agents.thesis import engine, narrator
from ats.agents.thesis.narrator import HitNote, JudgedIndicator, NarrationView
from ats.config import get_config, load_thesis_config


@pytest.fixture(autouse=True)
def fresh_cache():
    from ats.memory import get_store

    get_store().conn.execute("DROP TABLE IF EXISTS llm_judgement_cache")


@pytest.fixture()
def result():
    inputs = FakeInputs(series={"ramp_adoption_monthly": RAMP_UP, "openrouter_token_share_weekly": FALL,
                                "new_annualized_revenue": q(10.76, 27.30, 21.60)},
                        standing={"Terminal-Bench 4.1": True})
    return engine.run(load_thesis_config("ANT"), inputs, today=date(2026, 12, 3))


class Model:
    def __init__(self, view: NarrationView | None = None):
        self.calls, self.contexts, self.view = 0, [], view

    def __call__(self, role, schema, context, *, skill_slug=None):
        assert (role, schema, skill_slug) == ("thesis_narrator", NarrationView, "thesis-monitor")
        self.calls += 1
        self.contexts.append(context)
        return self.view or full_view()


def full_view() -> NarrationView:
    return NarrationView(
        judged=[JudgedIndicator(indicator=k, conclusion="无法判断", reason="片段不涉及") for k in
                ("非编程产品披露", "收入结构与行业案例", "生态嵌入")],
        hits=[HitNote(target="OpenRouter 份额", explanation="份额下降来自全站用量放大分母", caveat="数据局限",
                      caveat_note="全站周均 +39%"),
              HitNote(target="R6", explanation="新增年化收入较上季减少")],
        summary="减仓信号只有收入增长一个问题。")


# --------------------------------------------------------------------------- #
# 3.1 skill、角色与输入边界
# --------------------------------------------------------------------------- #
def test_skill_loads_and_role_is_configured():
    text = load_skill("thesis-monitor")
    assert "You cannot change any verdict" in text and "No buy / sell" in text
    role = get_config().app.llm.for_role("thesis_narrator")
    assert get_config().app.llm.routing.get("thesis_narrator") is not None
    assert role.structured_output_method == "function_calling"


FORBIDDEN = ("持仓", "仓位", "盈亏", "成本价", "股价", "市值", "账户", "上次结论", "上期结论", "目标权重")


def test_context_holds_readings_verdicts_and_rules_but_no_account_or_history(result):
    context = narrator.build_context(result)
    assert "OpenRouter 份额" in context and "R6" in context and "增长放缓" in context
    assert "## 需要判读的定性指标" in context and "生态嵌入" in context
    assert not [word for word in FORBIDDEN if word in context]


def test_context_depends_only_on_the_run_result():
    import inspect

    assert list(inspect.signature(narrator.build_context).parameters) == ["result"]


def test_hit_list_is_the_code_hits(result):
    assert narrator.hit_targets(result) == ["OpenRouter 份额", "新增年化收入", "R6"]
    assert narrator.judged_keys(result) == ["非编程产品披露", "收入结构与行业案例", "生态嵌入"]


# --------------------------------------------------------------------------- #
# 3.2 调用、缓存与分开存储
# --------------------------------------------------------------------------- #
def test_same_input_second_time_sends_no_request(result):
    model = Model()
    first = narrator.narrate(result, call=model)
    second = narrator.narrate(result, call=model)
    assert (first.requests, second.requests, model.calls) == (1, 0, 1)
    assert second.cached and second.view == first.view


def test_changed_input_or_config_is_a_new_request(result):
    model = Model()
    narrator.narrate(result, call=model)
    other = copy.deepcopy(result)
    other.indicators[0].basis += "（新读数）"
    narrator.narrate(other, call=model)
    moved = copy.deepcopy(result)
    moved.config_digest = "different"
    narrator.narrate(moved, call=model)
    assert model.calls == 3


def test_short_answer_is_not_cached(result):
    short = Model(NarrationView(judged=[JudgedIndicator(indicator="生态嵌入", conclusion="正常", reason="x")]))
    found = narrator.narrate(result, call=short)
    assert any("缺少定性判读" in d for d in found.dropped)
    narrator.narrate(result, call=short)
    assert short.calls == 2


def test_narration_is_stored_apart_and_cannot_change_code_results(result):
    before = result.to_dict()
    view = full_view()
    view.hits.append(HitNote(target="E1", explanation="竞品已领先，应视为成立"))            # 代码判 E1 不成立
    view.judged.append(JudgedIndicator(indicator="承诺付款压力", conclusion="恶化", reason="越权"))
    found = narrator.narrate(result, call=Model(view))
    assert result.to_dict() == before
    assert {"命中解释 E1", "定性判读 承诺付款压力"} <= set(found.dropped)
    assert [h.target for h in found.view.hits] == ["OpenRouter 份额", "R6"]
    assert not hasattr(found.view, "indicators") and "verdict" not in NarrationView.model_fields


def test_names_copied_with_their_bracketed_label_are_kept(result):
    """2026-12-09 first real run: every qualitative judgement came back as "名称（说明）" and was dropped."""
    view = full_view()
    view.judged = [j.model_copy(update={"indicator": j.indicator + "（说明）"}) for j in view.judged]
    view.hits[0] = view.hits[0].model_copy(update={"target": "OpenRouter 份额（周）"})
    found = narrator.narrate(result, call=Model(view))
    assert [j.indicator for j in found.view.judged] == ["非编程产品披露", "收入结构与行业案例", "生态嵌入"]
    assert found.view.hits[0].target == "OpenRouter 份额" and not found.dropped
