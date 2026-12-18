"""Deterministic thesis-monitor engine (change `ant-thesis-monitor` group 2).

Reads only through a `ThesisInputs` object (governed data, release registry, calendar), evaluates every indicator
of a `ThesisConfig`, then the exit / reduce / add rules, review points and the no-add windows.  Same inputs and
config give the same result.  Nothing here calls a model.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any, Protocol

from ...schemas import thesis as cfg
from . import shapes
from .shapes import BAD, EVIDENCE, NONE, OK, SHORT, Check

HOLDS, FAILS, UNDECIDED = "成立", "不成立", "无法判定"
SATISFIED, UNSATISFIED = "满足", "不满足"
WATCHING = "观察中"


@dataclass
class SeriesReading:
    values: dict[str, float] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)   # 观测来源（文档、快照、序列名）与 vintage
    reason: str = ""                                   # 没有读数时的原因（例：GPU 价格最新一周过旧）
    short: bool = False                                # 有数据但不足以算出该序列（原因见 reason）：历史不足而非未覆盖


@dataclass
class Standing:
    first: dict[str, bool | None]                      # 评测名 -> Anthropic 是否第一；None = 无读数
    lines: list[str] = field(default_factory=list)


@dataclass
class Windows:
    latest: list[int]                                  # 最新一代各评测的窗口天数
    previous: list[int]
    latest_open: bool = False
    cost_note: str = ""
    lines: list[str] = field(default_factory=list)


@dataclass
class PriceCuts:
    cuts: list[dict] = field(default_factory=list)     # {"date", "model", "before", "after", "kind"}，按日期升序
    covered: bool = True
    reason: str = ""
    lines: list[str] = field(default_factory=list)


@dataclass
class Release:
    lab_id: str
    model_id: str
    name: str
    released: str


class ThesisInputs(Protocol):
    def series(self, name: str) -> SeriesReading: ...
    def standing(self, benchmarks: list[str]) -> Standing: ...
    def windows(self, benchmarks: list[str]) -> Windows: ...
    def rival_lead_days(self, benchmarks: list[str]) -> tuple[int | None, list[str]]: ...
    def evidence(self, indicator: str) -> list[str]: ...
    def flagship_releases(self) -> list[Release]: ...
    def flagship_price_cuts(self) -> PriceCuts: ...   # Anthropic 通用旗舰的降价（OpenRouter 标价 + 发布登记）
    def earnings_stored(self) -> list[str]: ...       # 已入库的季报 / 年报的入库日期（ISO 日期）
    def lockups(self) -> list[dict]: ...              # risk.yaml event_windows.<SYM>.lockups


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #
@dataclass
class IndicatorResult:
    key: str
    doc_ref: str
    question: str
    label: str
    criterion: str
    verdict: str
    shown: str                    # 报告里的叫法（恶化 / 增长放缓 / 正常 / 历史不足 / 未覆盖 / 只列证据）
    basis: str
    used: list = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    proxied: bool = False
    background: bool = False


@dataclass
class RuleResult:
    id: str
    label: str
    outcome: str                  # 成立 / 不成立 / 无法判定（加仓写 满足 / 不满足）
    basis: str
    question: str = ""


@dataclass
class MonitorResult:
    symbol: str
    as_of: str
    config_digest: str
    indicators: list[IndicatorResult]
    exits: list[RuleResult]
    reduces: list[RuleResult]
    adds: list[RuleResult]
    exit_signal: bool
    reduce_questions: list[str]
    reduce_signal: str            # 降档信号 / 记录待复核 / 无
    add_signal: bool
    review_point: bool
    review_reasons: list[str]
    no_add: bool
    no_add_reasons: list[str]
    conclusion: str
    priority_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --------------------------------------------------------------------------- #
# Indicators
# --------------------------------------------------------------------------- #
class _Reader:
    def __init__(self, inputs: ThesisInputs):
        self.inputs = inputs
        self._series: dict[str, SeriesReading] = {}
        self.sources: list[str] = []
        self.since = ""                                  # 只取该期及以后的读数（降价后基期）

    def series(self, name: str) -> SeriesReading:
        if name not in self._series:
            self._series[name] = self.inputs.series(name)
        reading = self._series[name]
        for source in reading.sources:
            if source not in self.sources:
                self.sources.append(source)
        if self.since:
            return SeriesReading({p: v for p, v in reading.values.items() if p >= self.since}, reading.sources,
                                 reading.reason, reading.short)
        return reading


def evaluate_condition(condition: Any, reader: _Reader) -> Check:
    kind = condition.kind
    if kind in ("any_of", "all_of"):
        parts = [(part.label or getattr(part, "series", "") or part.kind, evaluate_condition(part, reader))
                 for part in condition.parts]
        return shapes.either(parts) if kind == "any_of" else shapes.both(parts)
    if kind in ("majority_lost_first", "any_lost_first"):
        standing = reader.inputs.standing(list(condition.benchmarks))
        check = shapes.majority_lost(standing.first) if kind == "majority_lost_first" else shapes.any_lost(standing.first)
        check.basis = check.basis + ("\n" + "\n".join(standing.lines) if standing.lines else "")
        return check
    if kind == "window_shorter_than_previous":
        found = reader.inputs.windows(list(condition.benchmarks))
        check = shapes.window_comparison(found.latest, found.previous, latest_open=found.latest_open,
                                         cost_note=found.cost_note)
        check.basis = check.basis + ("\n" + "\n".join(found.lines) if found.lines else "")
        return check

    reading = reader.series(condition.series)
    if reading.reason and not reading.values:
        return Check(SHORT if reading.short else NONE, reading.reason)
    values = reading.values
    if kind in ("consecutive_rise", "consecutive_fall"):
        check = shapes.consecutive_moves(values, direction=1 if kind.endswith("rise") else -1,
                                         periods=condition.periods, step=condition.step,
                                         minimum_move=condition.minimum_move)
    elif kind in ("latest_rise", "latest_fall"):
        check = shapes.latest_move(values, direction=1 if kind.endswith("rise") else -1, step=condition.step)
    elif kind == "growth_slowing":
        check = shapes.growth_slowing(values, step=condition.step, flat_counts=condition.flat_counts)
    elif kind == "growth_slowing_by_span":
        check = shapes.growth_by_span(values)
    elif kind == "drop_widening":
        check = shapes.drop_widening(values, step=condition.step)
    elif kind == "above_history":
        check = shapes.above_history(values, periods=condition.periods, minimum_history=condition.minimum_history)
    elif kind == "window_mean_drop":
        check = shapes.window_mean_drop(values, weeks=condition.weeks, minimum_drop=condition.minimum_drop)
    elif kind == "fall_by_span":
        check = shapes.fall_by_span(values)
    elif kind == "deflation_accelerating":
        check = shapes.deflation_accelerating(values)
    else:                                                    # the schema's closed set makes this unreachable
        raise ValueError(f"未知形状 {kind}")
    if check.verdict == BAD and condition.hit_label:
        check.hit_label = condition.hit_label
    return check


def evaluate_indicator(indicator: cfg.Indicator, question: str, reader: _Reader,
                       background: bool) -> IndicatorResult:
    reader.sources = []
    if indicator.judged:
        evidence = reader.inputs.evidence(indicator.key)
        return IndicatorResult(indicator.key, indicator.doc_ref, question, indicator.label, indicator.criterion,
                               EVIDENCE, EVIDENCE, "由模型判读，代码只列证据", [], evidence, False, background)
    cut_note = ""
    if indicator.after_flagship_price_cut:
        found = reader.inputs.flagship_price_cuts()
        detail = "；".join(found.lines)
        if not found.covered:
            return _plain(indicator, question, background, NONE, f"旗舰标价取不到：{found.reason}", reader)
        if not found.cuts:
            return _plain(indicator, question, background, OK, "采集期内 Anthropic 旗舰没有降价，本条不适用"
                          + (f"（{detail}）" if detail else ""), reader)
        cut = found.cuts[-1]
        reader.since = quarter_end_before(cut["date"])
        cut_note = (f"降价：{cut['date']} {cut['model']} 标价 {cut['before']:g} → {cut['after']:g}"
                    f"（{cut['kind']}），以 {reader.since} 为基期；")
    try:
        check, proxied = evaluate_condition(indicator.deteriorate, reader), False
        if check.verdict in shapes.UNKNOWN and indicator.fallback is not None:
            primary, backup = check, evaluate_condition(indicator.fallback, reader)
            if not (backup.verdict == NONE and primary.verdict == SHORT):     # 代理也无读数时保留主口径
                check, proxied = backup, True
                check.basis = (f"【代理】主口径{primary.verdict}（{primary.basis}），改用"
                               f"{indicator.fallback_note or '备用口径'}：{check.basis}")
    finally:
        reader.since = ""
    check.basis = cut_note + check.basis
    shown = check.verdict
    if check.verdict == BAD:
        shown = check.hit_label or indicator.hit_label
    return IndicatorResult(indicator.key, indicator.doc_ref, question, indicator.label, indicator.criterion,
                           check.verdict, shown, check.basis, check.used, list(reader.sources), proxied, background)


def _plain(indicator: cfg.Indicator, question: str, background: bool, verdict: str, basis: str,
           reader: _Reader) -> IndicatorResult:
    return IndicatorResult(indicator.key, indicator.doc_ref, question, indicator.label, indicator.criterion,
                           verdict, verdict, basis, [], list(reader.sources), False, background)


def quarter_end_before(day: str) -> str:
    """The last quarter end strictly before `day` (the baseline quarter of a price cut)."""
    moment = date.fromisoformat(day)
    month = ((moment.month - 1) // 3) * 3
    if month == 0:
        return date(moment.year - 1, 12, 31).isoformat()
    return (date(moment.year, month + 1, 1) - timedelta(days=1)).isoformat()


# --------------------------------------------------------------------------- #
# Rules
# --------------------------------------------------------------------------- #
def _combine(outcomes: list[str], *, every: bool) -> str:
    if every:
        if FAILS in outcomes:
            return FAILS
        return HOLDS if all(o == HOLDS for o in outcomes) else UNDECIDED
    if HOLDS in outcomes:
        return HOLDS
    return FAILS if all(o == FAILS for o in outcomes) else UNDECIDED


def _from_check(check: Check) -> str:
    return HOLDS if check.verdict == BAD else FAILS if check.verdict == OK else UNDECIDED


def evaluate_rule_condition(condition: Any, indicators: dict[str, IndicatorResult], reader: _Reader,
                            reduces: dict[str, str]) -> tuple[str, str]:
    kind = condition.kind
    if kind == "indicator":
        found = indicators[condition.indicator]
        if found.verdict == BAD:
            outcome = HOLDS if condition.state == "deteriorated" else FAILS
        elif found.verdict == OK:
            outcome = HOLDS if condition.state == "normal" else FAILS
        else:
            outcome = UNDECIDED
        detail = " ".join(found.basis.split())
        return outcome, f"{found.key}：{found.shown}" + (f"（{detail}）" if detail else "")
    if kind in ("any_of", "all_of", "first_covered"):
        parts = [evaluate_rule_condition(part, indicators, reader, reduces) for part in condition.parts]
        if kind == "first_covered":
            chosen = next((p for p in parts if p[0] != UNDECIDED), parts[-1])
            return chosen[0], f"取第一个有读数的：{chosen[1]}"
        joiner = "，且 " if kind == "all_of" else "，或 "
        return _combine([o for o, _ in parts], every=kind == "all_of"), joiner.join(b for _, b in parts)
    if kind == "series_shape":
        check = evaluate_condition(condition.shape, reader)
        return _from_check(check), f"{cfg.SERIES[condition.shape.series]}：{check.verdict}（{check.basis}）"
    if kind == "new_high":
        check = shapes.new_high(reader.series(condition.series).values)
        label = cfg.SERIES[condition.series]
        return _from_check(check), f"{label}创新高：{'是' if check.verdict == BAD else check.verdict}（{check.basis}）"
    if kind == "rival_lead_over_days":
        days, lines = reader.inputs.rival_lead_days(list(condition.benchmarks))
        if days is None:
            return UNDECIDED, "竞品领先天数：无读数" + ("；" + "；".join(lines) if lines else "")
        outcome = HOLDS if days > condition.days else FAILS
        return outcome, f"竞品按性价比领先 {days} 天（门槛 {condition.days} 天）" + ("；" + "；".join(lines) if lines else "")
    if kind == "no_signals":
        found = [reduces[r] for r in condition.rules]
        if HOLDS in found:
            return FAILS, "有减仓信号：" + "、".join(r for r in condition.rules if reduces[r] == HOLDS)
        if all(o == FAILS for o in found):
            return HOLDS, "所列减仓规则都不成立"
        return UNDECIDED, "部分减仓规则无法判定：" + "、".join(r for r in condition.rules if reduces[r] == UNDECIDED)
    raise ValueError(f"未知规则条件 {kind}")


# --------------------------------------------------------------------------- #
# Review points and no-add windows (D7; task 2.6)
# --------------------------------------------------------------------------- #
def review_point(config: cfg.ThesisConfig, inputs: ThesisInputs, today: date,
                 previous_run: date | None) -> tuple[bool, list[str]]:
    """First run after an earnings report was stored, or after a flagship turned `weeks_after_release` weeks old."""
    since = previous_run or (today - timedelta(days=7))
    reasons = []
    if config.discipline.review_points.after_earnings:
        reasons += [f"季报 / 年报 {day} 入库后的首次运行" for day in inputs.earnings_stored()
                    if since < date.fromisoformat(day) <= today]
    weeks = config.discipline.review_points.weeks_after_release
    for release in inputs.flagship_releases():
        due = date.fromisoformat(release.released) + timedelta(weeks=weeks)
        if since < due <= today:
            reasons.append(f"{release.name}（{release.released} 发布）满 {weeks} 周后的首次运行")
    return bool(reasons), reasons


def no_add_window(config: cfg.ThesisConfig, inputs: ThesisInputs, today: date) -> tuple[bool, list[str]]:
    reasons = []
    if config.discipline.no_add_before_first_earnings and not inputs.earnings_stored():
        reasons.append("首份季报入库前")
    for lockup in inputs.lockups():
        day = date.fromisoformat(str(lockup["date"]))
        start = day - timedelta(days=int(lockup.get("days_before", 0)))
        end = day + timedelta(days=int(lockup.get("days_after", 0)))
        if start <= today <= end:
            reasons.append(f"解禁日 {day} 窗口（{start} 至 {end}）" + (f"：{lockup['note']}" if lockup.get("note") else ""))
    return bool(reasons), reasons


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #
def run(config: cfg.ThesisConfig, inputs: ThesisInputs, *, today: date,
        previous_run: date | None = None) -> MonitorResult:
    reader = _Reader(inputs)
    background = set(config.background_indicators())
    indicators: dict[str, IndicatorResult] = {}
    for question in config.questions:
        for indicator in question.indicators:
            indicators[indicator.key] = evaluate_indicator(indicator, question.key, reader,
                                                           indicator.key in background)

    def rules(items: list[cfg.Rule], reduces: dict[str, str], *, add: bool = False) -> list[RuleResult]:
        out = []
        for rule in items:
            outcome, basis = evaluate_rule_condition(rule.when, indicators, reader, reduces)
            if add:      # 加仓要全部满足：无法判定（含未覆盖）即不满足
                outcome = SATISFIED if outcome == HOLDS else UNSATISFIED
            out.append(RuleResult(rule.id, rule.label, outcome, basis, rule.question))
        return out

    exits = rules(config.rules.exit, {})
    reduces = rules(config.rules.reduce, {})
    reduce_outcomes = {r.id: r.outcome for r in reduces}
    adds = rules(config.rules.add, reduce_outcomes, add=True)

    question_of = {r.id: r.question for r in reduces}
    anchor_signal = any(r.outcome == HOLDS and r.question == config.priority.anchor_question for r in reduces)
    counted = [r for r in reduces if r.outcome == HOLDS
               and (r.id not in config.priority.gated_rules or anchor_signal)]
    questions = sorted({question_of[r.id] for r in counted})
    reduce_signal = "降档信号" if len(questions) >= 2 else "记录待复核" if questions else "无"
    held_back = [r.id for r in reduces if r.outcome == HOLDS and r not in counted]
    priority_note = (f"锚点“{config.priority.anchor_question}”"
                     + ("有减仓信号" if anchor_signal else "没有减仓信号")
                     + (f"；受锚点门控的规则：{'、'.join(config.priority.gated_rules)}" if config.priority.gated_rules
                        else "；没有受锚点门控的规则")
                     + (f"；成立但只记录：{'、'.join(held_back)}" if held_back else "")
                     + (f"；不受锚点影响：{'、'.join(config.priority.unconditional_questions)}"
                        if config.priority.unconditional_questions else ""))
    exit_signal = any(r.outcome == HOLDS for r in exits)
    add_signal = all(r.outcome == SATISFIED for r in adds)

    is_review, review_reasons = review_point(config, inputs, today, previous_run)
    no_add, no_add_reasons = no_add_window(config, inputs, today)
    if not is_review:
        conclusion = WATCHING
    elif exit_signal:
        conclusion = "退出信号（可行动）"
    elif reduce_signal == "降档信号":
        conclusion = "降档信号（可行动）"
    elif add_signal:
        conclusion = "升档信号（不可执行：" + "；".join(no_add_reasons) + "）" if no_add else "升档信号（可行动）"
    else:
        conclusion = "维持"
    return MonitorResult(config.symbol, today.isoformat(), config.digest(), list(indicators.values()),
                         exits, reduces, adds, exit_signal, questions, reduce_signal, add_signal,
                         is_review, review_reasons, no_add, no_add_reasons, conclusion, priority_note)
