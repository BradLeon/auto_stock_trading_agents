"""Holding-thesis monitor config schema and loader (change `ant-thesis-monitor` 1.1)."""

from __future__ import annotations

import copy

import pytest
import yaml
from pydantic import ValidationError

from ats.config import _config_dir, load_thesis_config, thesis_symbols
from ats.schemas.thesis import ThesisConfig, series_used


def _raw() -> dict:
    raw = yaml.safe_load((_config_dir() / "thesis" / "ANT.yaml").read_text(encoding="utf-8"))
    return {**raw, "symbol": "ANT"}


def _indicator(raw: dict, key: str) -> dict:
    return next(i for q in raw["questions"] for i in q["indicators"] if i["key"] == key)


def test_ant_config_loads_with_every_question_and_rule():
    config = load_thesis_config("ANT")
    assert "ANT" in thesis_symbols()
    assert [q.key for q in config.questions] == ["算力可持续", "算力合理性", "模型领先", "定价权", "收入增长", "客户黏性"]
    assert [q.doc_ref for q in config.questions] == ["1a", "1b", "2a", "2b", "3", "4"]
    assert [r.id for r in config.rules.exit] == ["E1", "E2", "E3"]
    assert [r.id for r in config.rules.reduce] == [f"R{n}" for n in range(1, 8)]
    assert [r.id for r in config.rules.add] == [f"A{n}" for n in range(1, 6)]
    refs = {i.doc_ref for i in config.indicators().values()}
    assert "4a" not in refs                               # abandoned 2026-12-03 (13.7)
    assert "2a.d(2b)" not in refs                         # Ramp weekly dropped 2026-12-09
    assert {i.doc_ref for i in config.indicators().values() if i.judged} == {"3b", "3c", "4c"}
    assert len(config.indicators()) == 21


def test_digest_is_stable_and_follows_a_threshold_change():
    raw = _raw()
    first, again = ThesisConfig.model_validate(raw), ThesisConfig.model_validate(copy.deepcopy(raw))
    assert first.digest() == again.digest()
    changed = copy.deepcopy(raw)
    changed["rules"]["exit"][0]["when"]["parts"][0]["days"] = 60
    assert ThesisConfig.model_validate(changed).digest() != first.digest()


def test_unknown_deterioration_shape_is_refused():
    raw = _raw()
    _indicator(raw, "承诺付款压力")["deteriorate"] = {"kind": "looks_bad", "series": "commitment_cover"}
    with pytest.raises(ValidationError, match="looks_bad|does not match any of the expected tags"):
        ThesisConfig.model_validate(raw)


def test_unknown_shape_nested_inside_a_combination_is_refused():
    raw = _raw()
    _indicator(raw, "客户留存")["deteriorate"]["parts"][1] = {"kind": "feels_worse", "series": "gross_revenue_retention"}
    with pytest.raises(ValidationError):
        ThesisConfig.model_validate(raw)


def test_unknown_series_is_refused():
    raw = _raw()
    _indicator(raw, "承诺付款压力")["deteriorate"]["series"] = "commitment_vibes"
    with pytest.raises(ValidationError, match="未知序列"):
        ThesisConfig.model_validate(raw)


def test_extra_parameter_on_a_shape_is_refused():
    raw = _raw()
    _indicator(raw, "承诺付款压力")["deteriorate"]["unless"] = "management explains it"
    with pytest.raises(ValidationError):
        ThesisConfig.model_validate(raw)


def test_rule_referencing_a_missing_indicator_is_refused():
    raw = _raw()
    raw["rules"]["reduce"][6]["when"] = {"indicator": "4a", "state": "deteriorated"}
    with pytest.raises(ValidationError, match="规则 R7 引用了不存在的指标 4a"):
        ThesisConfig.model_validate(raw)


def test_nested_rule_reference_to_a_missing_indicator_is_refused():
    raw = _raw()
    raw["rules"]["exit"][0]["when"]["parts"][1]["parts"][0]["indicator"] = "Ramp 周度份额"
    with pytest.raises(ValidationError, match="不存在的指标 Ramp 周度份额"):
        ThesisConfig.model_validate(raw)


def test_no_signals_must_name_existing_reduce_rules():
    raw = _raw()
    raw["rules"]["add"][4]["when"]["rules"].append("R8")
    with pytest.raises(ValidationError, match="不存在的减仓规则 R8"):
        ThesisConfig.model_validate(raw)


def test_reduce_rule_must_belong_to_an_existing_question():
    raw = _raw()
    raw["rules"]["reduce"][0]["question"] = "1a"
    with pytest.raises(ValidationError, match="所属问题 '1a' 不存在"):
        ThesisConfig.model_validate(raw)


def test_indicator_must_be_either_numeric_or_judged():
    raw = _raw()
    _indicator(raw, "非编程产品披露")["deteriorate"] = {"kind": "latest_fall", "series": "revenue"}
    with pytest.raises(ValidationError, match="二者只能取一"):
        ThesisConfig.model_validate(raw)
    raw = _raw()
    del _indicator(raw, "承诺付款压力")["deteriorate"]
    with pytest.raises(ValidationError, match="二者只能取一"):
        ThesisConfig.model_validate(raw)


def test_duplicate_indicator_and_misfiled_rule_are_refused():
    raw = _raw()
    raw["questions"][0]["indicators"].append(copy.deepcopy(_indicator(raw, "承诺付款压力")))
    with pytest.raises(ValidationError, match="指标 承诺付款压力 重复"):
        ThesisConfig.model_validate(raw)
    raw = _raw()
    raw["rules"]["exit"][0]["id"] = "R9"
    with pytest.raises(ValidationError, match="应以 E 开头"):
        ThesisConfig.model_validate(raw)


def test_lockups_are_not_stored_in_the_thesis_config():
    raw = _raw()
    raw["discipline"]["lockup_dates"] = ["2026-12-16"]
    with pytest.raises(ValidationError):
        ThesisConfig.model_validate(raw)


def test_proxy_series_are_only_fallbacks():
    config = load_thesis_config("ANT")
    used = series_used(config)
    assert {"inference_compute_share_proxy", "inference_gross_margin_proxy"} <= used
    assert config.indicators()["算力费用率"].fallback is not None
    assert config.indicators()["推理毛利"].fallback is not None


def test_openrouter_share_prefers_spend_and_falls_back_to_tokens():
    share = load_thesis_config("ANT").indicators()["OpenRouter 份额"]
    assert share.deteriorate.series == "openrouter_spend_share_weekly"
    assert share.fallback.series == "openrouter_token_share_weekly"


def test_indicators_no_rule_reads_are_background():
    config = load_thesis_config("ANT")
    assert set(config.background_indicators()) == {
        "综合评测排名", "行业 token 价格", "非编程产品披露", "收入结构与行业案例", "非编程评测", "云渠道收入", "生态嵌入"}
    assert len(config.rule_indicators()) == 14


def test_growth_slowing_name_applies_only_to_the_new_revenue_part():
    parts = load_thesis_config("ANT").indicators()["新增年化收入"].deteriorate.parts
    assert [p.hit_label for p in parts] == ["增长放缓", ""]
