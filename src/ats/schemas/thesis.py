"""Holding-thesis monitor configuration (`config/thesis/<SYM>.yaml`, change `ant-thesis-monitor` D2).

The file mirrors the owner's written watch plan: questions, indicators, what counts as deteriorating, the
exit / reduce / add rules, signal priority and execution discipline.  The owner edits it; the model never does.

Deterioration conditions are a CLOSED set of numeric series shapes — the ones the owner signed off in the
ANT indicator check (`scripts/ant_indicator_check.py`, `ant-data-onboarding` 13.2–13.8).  They describe only the
shape of a number series, never what a passage of text means (that stays with the model, see `judged`).  An
unknown shape, an unknown series, or a rule that names a missing indicator is refused at load time.
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# --------------------------------------------------------------------------- #
# Series the engine knows how to read.  Closed: a new series needs code first.
# --------------------------------------------------------------------------- #
SERIES: dict[str, str] = {
    "revenue": "季度 GAAP 收入（公司披露 revenue.total）",
    "inference_compute_share": "推理算力费用 ÷ 收入（公司披露拆分）",
    "training_compute_share": "训练算力费用 ÷ 收入（公司披露拆分）",
    "inference_compute_share_proxy": "代理：营业成本 ÷ 收入",
    "training_compute_share_proxy": "代理：（算力与基础设施 − 营业成本）÷ 收入",
    "commitment_cover": "未来 4 季承诺付款 ÷（当季收入 × 4）",
    "marginal_commitment_intensity": "边际承诺强度（承诺增量 ÷ 年化收入增量）",
    "gpu_rental_h100_monthly": "H100 按需租赁挂牌价，月值",
    "rpo_coverage": "12 个月内确认的 RPO ÷ 未来 12 个月承诺付款",
    "customers_over_100k": "年收入贡献 10 万美元以上客户数",
    "ramp_adoption_monthly": "Ramp 企业付费采用率（FRED RAMPAIANTHROPIC），月",
    "openrouter_token_share_weekly": "OpenRouter token 份额，完整 UTC 周",
    "openrouter_spend_share_weekly": "OpenRouter 估算花费份额，完整 UTC 周",
    "cost_premium_monthly": "同等能力下每任务成本溢价（AA），月",
    "inference_gross_margin": "推理毛利率（公司披露）",
    "inference_gross_margin_proxy": "代理：1 − 营业成本 ÷ 收入",
    "flagship_token_price_index": "固定篮子旗舰 token 价格指数，月",
    "new_annualized_revenue": "本季新增年化收入",
    "runrate_gaap_gap": "公司自报年化运行率 − GAAP 季度收入 × 4",
    "cloud_channel_revenue": "云市场渠道收入绝对额",
    "net_revenue_retention": "净收入留存（NRR）",
    "gross_revenue_retention": "总收入留存（GRR）",
}

Step = Literal["quarter", "month", "week"]
Frequency = Literal["weekly", "monthly", "quarterly", "on_release", "as_available"]
INDICATOR_STATES = ("deteriorated", "normal")


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _SeriesShape(_Closed):
    series: str
    label: str = ""
    hit_label: str = Field(default="", description="只因这一部分命中时的叫法（例：新增年化收入下降叫“增长放缓”）")

    @model_validator(mode="after")
    def _known_series(self):
        if self.series not in SERIES:
            raise ValueError(f"未知序列 {self.series!r}；可用序列：{', '.join(sorted(SERIES))}")
        return self


class ConsecutiveMove(_SeriesShape):
    """连续 N 期上升 / 下降，结束于最新一期；`minimum_move` 为每期相对幅度门槛（0.01 = 1%）。"""
    kind: Literal["consecutive_rise", "consecutive_fall"]
    periods: int = Field(ge=1)
    step: Step = "quarter"
    minimum_move: float = Field(default=0.0, ge=0)


class LatestMove(_SeriesShape):
    """最新一期较相邻上一期上升 / 下降。"""
    kind: Literal["latest_rise", "latest_fall"]
    step: Step = "quarter"


class GrowthSlowing(_SeriesShape):
    """相邻三期的环比增速变慢；`flat_counts` 时持平也算（"没有同步加快"）。"""
    kind: Literal["growth_slowing"]
    step: Step = "quarter"
    flat_counts: bool = False


class GrowthSlowingBySpan(_SeriesShape):
    """增速放缓，取能算出的最短口径（环比 → 半年 → 同比）。"""
    kind: Literal["growth_slowing_by_span"]


class DropWidening(_SeriesShape):
    """最新一期变化为下降，且降幅大于上一期变化。"""
    kind: Literal["drop_widening"]
    step: Step = "quarter"


class AboveHistory(_SeriesShape):
    """最近连续 `periods` 期都高于此前各期中位数；此前只有一期时该期即基线。"""
    kind: Literal["above_history"]
    periods: int = Field(default=2, ge=1)
    minimum_history: int = Field(default=1, ge=1)


class WindowMeanDrop(_SeriesShape):
    """最近 `weeks` 周均值较前 `weeks` 周下降超过 `minimum_drop` 个百分点。"""
    kind: Literal["window_mean_drop"]
    weeks: int = Field(default=4, ge=1)
    minimum_drop: float = Field(default=0.0, ge=0)


class FallBySpan(_SeriesShape):
    """绝对额下降，取能比较的最短口径（环比 → 半年 → 同比）。"""
    kind: Literal["fall_by_span"]


class DeflationAccelerating(_SeriesShape):
    """最新月跌幅大于上月跌幅（且最新月为下跌）。"""
    kind: Literal["deflation_accelerating"]


class _BenchmarkShape(_Closed):
    benchmarks: list[str] = Field(min_length=1)
    label: str = ""


class MajorityLostFirst(_BenchmarkShape):
    """在多数有读数的评测上不是第一；无读数的评测不计入分母，全无读数为未覆盖。"""
    kind: Literal["majority_lost_first"]


class AnyLostFirst(_BenchmarkShape):
    """任一有读数的综合排名不是第一。"""
    kind: Literal["any_lost_first"]


class WindowShorterThanPrevious(_BenchmarkShape):
    """最新一代旗舰的领先窗口（各评测中位天数）短于上一代。"""
    kind: Literal["window_shorter_than_previous"]


class AnyOf(_Closed):
    """甲或乙：任一部分恶化即恶化；全部已知正常才正常。"""
    kind: Literal["any_of"]
    parts: list[Condition] = Field(min_length=2)
    label: str = ""


class AllOf(_Closed):
    """甲同时乙：任一部分正常即排除；全部恶化才恶化。"""
    kind: Literal["all_of"]
    parts: list[Condition] = Field(min_length=2)
    label: str = ""


Condition = Annotated[
    ConsecutiveMove | LatestMove | GrowthSlowing | GrowthSlowingBySpan | DropWidening | AboveHistory | WindowMeanDrop | FallBySpan | DeflationAccelerating | MajorityLostFirst | AnyLostFirst | WindowShorterThanPrevious | AnyOf | AllOf,
    Field(discriminator="kind"),
]
AnyOf.model_rebuild()
AllOf.model_rebuild()


def _series_in(condition: Any) -> set[str]:
    if isinstance(condition, (AnyOf, AllOf)):
        return set().union(*(_series_in(part) for part in condition.parts))
    return {condition.series} if isinstance(condition, _SeriesShape) else set()


class Indicator(_Closed):
    key: str = Field(description="通俗名字，配置与报告都用它")
    doc_ref: str = Field(description="对应文稿里的编号（如 1a.a），只作追溯")
    label: str
    criterion: str = Field(description="文稿“什么算恶化”原文或签字时的措辞")
    frequency: Frequency
    deteriorate: Condition | None = None
    fallback: Condition | None = Field(
        default=None,
        description="主条件为未覆盖或历史不足时改用的条件（例如公司未拆分披露前的代理口径、花费份额攒够周数前的 token 份额）")
    fallback_note: str = ""
    judged: bool = Field(default=False, description="没有数值形状，交给模型判读、只列证据")
    after_flagship_price_cut: bool = Field(
        default=False,
        description="只看最近一次旗舰降价之后的读数（2b.b“降价后”）：以降价前最后一个季末为基期；"
                    "采集期内没有降价时记正常，标价取不到时记未覆盖。降价由 OpenRouter 标价与发布登记判断")
    hit_label: str = Field(default="恶化", description="条件命中时的默认叫法；某一部分单独命中时可由该部分的 hit_label 覆盖")
    note: str = ""

    @model_validator(mode="after")
    def _one_way_to_judge(self):
        if self.judged == (self.deteriorate is not None):
            raise ValueError(f"指标 {self.key}：要么声明数值形状 deteriorate，要么 judged: true，二者只能取一")
        if self.fallback is not None and self.deteriorate is None:
            raise ValueError(f"指标 {self.key}：fallback 只能配合 deteriorate 使用")
        return self


class Question(_Closed):
    key: str = Field(description="通俗名字")
    doc_ref: str = Field(description="对应文稿里的问题编号（如 1a）")
    label: str
    indicators: list[Indicator] = Field(min_length=1)


# --------------------------------------------------------------------------- #
# Rules
# --------------------------------------------------------------------------- #
class IndicatorIs(_Closed):
    """指标处于某状态；"未覆盖/历史不足"既不是 deteriorated 也不是 normal。"""
    kind: Literal["indicator"] = "indicator"
    indicator: str
    state: Literal["deteriorated", "normal"]


class NewHigh(_Closed):
    """最新一期创历史新高（A2）。"""
    kind: Literal["new_high"]
    series: str

    @model_validator(mode="after")
    def _known_series(self):
        if self.series not in SERIES:
            raise ValueError(f"未知序列 {self.series!r}")
        return self


class RivalLeadOver(_Closed):
    """竞品在所列评测上按性价比领先 Anthropic 最新旗舰超过 `days` 天（E1）。"""
    kind: Literal["rival_lead_over_days"]
    days: int = Field(ge=1)
    benchmarks: list[str] = Field(min_length=1)


class SeriesHolds(_Closed):
    """规则里直接引用一个数值形状（不是某个指标的判定），例如 E2 的“新增年化收入连续两季下降”。"""
    kind: Literal["series_shape"]
    shape: Condition


class NoSignals(_Closed):
    """所列减仓规则本期都不成立（A5）。"""
    kind: Literal["no_signals"]
    rules: list[str] = Field(min_length=1)


class RuleAnyOf(_Closed):
    kind: Literal["any_of"]
    parts: list[RuleCondition] = Field(min_length=2)


class RuleAllOf(_Closed):
    kind: Literal["all_of"]
    parts: list[RuleCondition] = Field(min_length=2)


class FirstCovered(_Closed):
    """取第一个有读数的部分判定（A4：估算花费份额未覆盖时按 token 份额）。"""
    kind: Literal["first_covered"]
    parts: list[RuleCondition] = Field(min_length=2)


def _default_indicator_kind(value: Any) -> Any:
    if isinstance(value, dict) and "kind" not in value and "indicator" in value:
        return {**value, "kind": "indicator"}
    return value


RuleCondition = Annotated[
    IndicatorIs | NewHigh | RivalLeadOver | SeriesHolds | NoSignals | RuleAnyOf | RuleAllOf | FirstCovered,
    Field(discriminator="kind"),
]


class Rule(_Closed):
    id: str
    label: str
    when: RuleCondition
    question: str = Field(default="", description="减仓规则所属问题（用于“两个不同问题同时有信号”）")

    @model_validator(mode="before")
    @classmethod
    def _shorthand(cls, data: Any) -> Any:
        if isinstance(data, dict) and "when" in data:
            data = {**data, "when": _expand(data["when"])}
        return data


def _expand(value: Any) -> Any:
    value = _default_indicator_kind(value)
    if isinstance(value, dict) and isinstance(value.get("parts"), list):
        value = {**value, "parts": [_expand(part) for part in value["parts"]]}
    return value


RuleAnyOf.model_rebuild()
RuleAllOf.model_rebuild()
FirstCovered.model_rebuild()


class Rules(_Closed):
    exit: list[Rule] = Field(min_length=1)
    reduce: list[Rule] = Field(min_length=1)
    add: list[Rule] = Field(min_length=1)


class Priority(_Closed):
    anchor_question: str = Field(description="依赖链起点；它没有减仓信号时，gated_rules 只记录")
    gated_rules: list[str] = Field(default_factory=list)
    unconditional_questions: list[str] = Field(default_factory=list, description="生存约束，不受锚点影响")
    note: str = ""


class ReviewPoints(_Closed):
    after_earnings: bool = True
    weeks_after_release: int = Field(default=8, ge=1)


class Discipline(_Closed):
    no_add_before_first_earnings: bool = True
    lockup_source: Literal["risk_event_windows"] = Field(
        default="risk_event_windows",
        description="解禁日与窗口宽度直接读 config/risk.yaml event_windows.<SYM>.lockups，不在此另存（用户 2026-12-09）")
    review_points: ReviewPoints = ReviewPoints()
    one_notch_per_action: bool = True
    note: str = ""


class Tiers(_Closed):
    """Position tiers as target portfolio weights (ant-decision-integration D3). A signal moves one tier at a time.

    Checked against the layer's static cap when the config loads (`config.load_thesis_config`); Risk still reviews
    against the effective cap (static cap × layer stance), and the stricter of the two binds.
    """
    observe: float = Field(gt=0, le=1, description="观察仓")
    standard: float = Field(gt=0, le=1, description="标准仓")
    target: float = Field(gt=0, le=1, description="目标仓")

    @model_validator(mode="after")
    def _ascending(self):
        if not self.observe < self.standard < self.target:
            raise ValueError("tiers must ascend: observe < standard < target")
        return self

    def items(self) -> list[tuple[str, float]]:
        return [("observe", self.observe), ("standard", self.standard), ("target", self.target)]


class ThesisConfig(_Closed):
    version: int = Field(ge=1)
    symbol: str
    source_doc: str
    questions: list[Question] = Field(min_length=1)
    rules: Rules
    priority: Priority
    discipline: Discipline = Discipline()
    competitor_labs: list[str] = Field(min_length=1)
    tiers: Tiers | None = None

    def indicators(self) -> dict[str, Indicator]:
        return {i.key: i for q in self.questions for i in q.indicators}

    def rule_indicators(self) -> set[str]:
        """Indicators some exit / reduce / add rule reads."""
        rules = [*self.rules.exit, *self.rules.reduce, *self.rules.add]
        return {ref for rule in rules for ref in _indicator_refs(rule.when)}

    def background_indicators(self) -> list[str]:
        """Indicators no rule reads: recorded as background readings, never a signal by themselves."""
        used = self.rule_indicators()
        return [key for key in self.indicators() if key not in used]

    def question_of(self) -> dict[str, str]:
        return {i.key: q.key for q in self.questions for i in q.indicators}

    def digest(self) -> str:
        """Version hash recorded with every run (canonical JSON of the validated config)."""
        # tiers are decision sizing, not monitoring: a config without them keeps the digest it always had
        canonical = json.dumps(self.model_dump(mode="json", exclude={"tiers"} if self.tiers is None else None),
                               ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    @model_validator(mode="after")
    def _cross_references(self):
        errors: list[str] = []
        questions = [q.key for q in self.questions]
        errors += [f"问题 {k} 重复" for k in sorted({k for k in questions if questions.count(k) > 1})]
        keys = [i.key for q in self.questions for i in q.indicators]
        errors += [f"指标 {k} 重复" for k in sorted({k for k in keys if keys.count(k) > 1})]
        indicators = set(keys)

        sections = (("exit", "E", self.rules.exit), ("reduce", "R", self.rules.reduce), ("add", "A", self.rules.add))
        ids = [r.id for _, _, rules in sections for r in rules]
        errors += [f"规则 {k} 重复" for k in sorted({k for k in ids if ids.count(k) > 1})]
        reduce_ids = {r.id for r in self.rules.reduce}
        for name, prefix, rules in sections:
            for rule in rules:
                if not rule.id.startswith(prefix):
                    errors.append(f"{name} 段的规则 {rule.id} 应以 {prefix} 开头")
                if name == "reduce" and rule.question not in questions:
                    errors.append(f"减仓规则 {rule.id} 的所属问题 {rule.question!r} 不存在")
                for ref in _indicator_refs(rule.when):
                    if ref not in indicators:
                        errors.append(f"规则 {rule.id} 引用了不存在的指标 {ref}")
                for ref in _rule_refs(rule.when):
                    if ref not in reduce_ids:
                        errors.append(f"规则 {rule.id} 引用了不存在的减仓规则 {ref}")

        if self.priority.anchor_question not in questions:
            errors.append(f"信号优先级的锚点问题 {self.priority.anchor_question} 不存在")
        errors += [f"信号优先级引用了不存在的问题 {q}" for q in self.priority.unconditional_questions
                   if q not in questions]
        errors += [f"信号优先级引用了不存在的规则 {r}" for r in self.priority.gated_rules if r not in ids]
        if errors:
            raise ValueError("；".join(errors))
        return self


def _indicator_refs(condition: Any) -> list[str]:
    if isinstance(condition, IndicatorIs):
        return [condition.indicator]
    return [ref for part in getattr(condition, "parts", []) for ref in _indicator_refs(part)]


def _rule_refs(condition: Any) -> list[str]:
    if isinstance(condition, NoSignals):
        return list(condition.rules)
    return [ref for part in getattr(condition, "parts", []) for ref in _rule_refs(part)]


def series_used(config: ThesisConfig) -> set[str]:
    """Every series the indicators read, primary and fallback."""
    found: set[str] = set()
    for indicator in config.indicators().values():
        for condition in (indicator.deteriorate, indicator.fallback):
            if condition is not None:
                found |= _series_in(condition)
    return found
