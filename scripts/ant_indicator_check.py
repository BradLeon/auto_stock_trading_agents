"""Check every indicator of the ANT action guide against stored data, one row per indicator (task 13.1).

For each indicator: the reading, the trend recomputed with the guide's own wording, and one of four verdicts.
Read-only: no model request, no database write.  It is deliberately independent of the monitor engine built later
(`ant-thesis-monitor`), which has to reproduce the verdicts signed from this table.

A missing input is never read as "unchanged".  `未覆盖` means there is no usable data, `历史不足` means there is data
but too few comparable periods for the condition; neither may become `正常`.

    python scripts/ant_indicator_check.py --data-db var/data.sqlite --artifacts var/data_artifacts --question 1a
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from statistics import median
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

BAD, OK, SHORT, NONE, EVIDENCE = "恶化", "正常", "历史不足", "未覆盖", "只列证据"
SLOWING = "增长放缓"      # 3a 的命中叫法（用户 2026-12-02）：条件命中，但不称为恶化
BN = 1_000_000_000
GPU_JUDGED_MODEL = "nvidia-h100"       # 用户决定（2026-12-02）：1b.a 只用 H100 判定，其余型号作旁证
GPU_MINIMUM_MONTHLY_DROP = 0.01        # 月值较上月降 ≥1% 才计一次下跌，避免把噪声计成趋势
WEEKLY_SHARE_MINIMUM_DROP = 1.0        # 用户决定（2026-12-02）：周度份额均值下降超过 1 个百分点才有置信度意义
# 用户自己的跟踪表（算力承诺 vs 收入现金流 季度跟踪.xlsx，2026-12-02）里对"未来 4 季预计付款"的估算，十亿美元。
# 是估算，不是公司披露：只作对照线，不参与判定，也不写入披露序列。
ESTIMATED_NEXT_12M = {"2026-09-30": 69.6, "2026-12-31": 72.0, "2027-03-31": 83.0, "2027-06-30": 94.0}
ENTITY, LAB = "ANT", "ANTHROPIC"
# 用户决定（2026-12-02）：闭源只比 GPT（OpenAI）、Gemini（Google），开源只比 DeepSeek、Kimi（Moonshot）；其余实验室不算竞品。
COMPETITOR_LABS = frozenset({"OPENAI", "GOOGLE", "DEEPSEEK", "MOONSHOT"})
# The business agent benchmarks the guide names (2a.a), mapped to stored identifiers; "" = no accepted source.
AGENT_BENCHMARKS = (("SWE-bench Pro", ""), ("Terminal-Bench 4.1", "terminal_bench_4"),
                    ("OSWorld 2.0", ""), ("GDPval-AA", ""))
UNCOVERED_REASON = {
    "OSWorld 2.0": "榜单更新跟不上：最新旗舰（Fable 5.2、Opus 5.5、GPT-6.2、Gemini 4）都没有成绩，放弃采集（用户 2026-12-02 决定）",
    "SWE-bench Pro": "公开榜单停更（最新 2026-07-09），未接入",
    "GDPval-AA": "单项分数仅付费档，未订阅",
    "SemiAnalysis GDPx": "条款要求书面授权，未接入",
    "Harvey LAB-AA": "单项分数仅付费档，未订阅",
    "APEX-Agents-AA": "单项分数仅付费档，未订阅",
}


@dataclass
class Row:
    question: str
    indicator: str
    name: str
    criterion: str
    period: str = ""
    reading: str = ""
    trend: str = ""
    verdict: str = NONE
    basis: str = ""
    sources: list[str] = field(default_factory=list)
    open_points: list[str] = field(default_factory=list)       # choices the owner has to confirm


@dataclass
class Check:
    verdict: str
    basis: str
    used: list = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Trend shapes.  Each takes plain data, so synthetic tests cover every one.
# --------------------------------------------------------------------------- #
def quarter_before(period: str) -> str:
    day = date.fromisoformat(period)
    first = date(day.year, day.month - 2, 1)
    return (first - timedelta(days=1)).isoformat()


def month_before(period: str) -> str:
    return (date.fromisoformat(period[:7] + "-01") - timedelta(days=1)).isoformat()[:7]


def run_ending_latest(series: dict[str, float], step) -> list[tuple[str, float]]:
    """The unbroken run of consecutive periods that ends at the newest one; a gap ends the run."""
    if not series:
        return []
    keys = [max(series)]
    while (earlier := step(keys[0])) in series:
        keys.insert(0, earlier)
    return [(key, series[key]) for key in keys]


def consecutive_moves(series: dict[str, float], *, direction: int, periods: int, step=quarter_before,
                      unit: str = "季", minimum_move: float = 0.0) -> Check:
    """"连续 N 期上升/下降": N changes in a row ending at the newest period (direction +1 rise, -1 fall).

    `minimum_move` is a relative size (0.01 = 1%) each change must reach to count; 0 counts any change."""
    word = "上升" if direction > 0 else "下降"
    run = run_ending_latest(series, step)
    if len(run) < periods + 1:
        return Check(SHORT if series else NONE,
                     f"判定需要连续 {periods + 1} 期，现有连续 {len(run)} 期" if series else "没有任何已发布读数",
                     run)
    used = run[-(periods + 1):]
    floor = f"（每期幅度 ≥{minimum_move:.0%}）" if minimum_move else ""
    moves = [(later[1] - earlier[1]) * direction > abs(earlier[1]) * minimum_move
             for earlier, later in pairwise(used)]
    if all(moves):
        return Check(BAD, f"连续 {periods} {unit}{word}{floor}", used)
    return Check(OK, f"最近 {periods} {unit}没有连续{word}{floor}", used)


def latest_move(series: dict[str, float], *, direction: int, step=quarter_before) -> Check:
    """"环比上升/下降": the newest value against the period right before it (direction +1 rise, -1 fall)."""
    word = "上升" if direction > 0 else "下降"
    run = run_ending_latest(series, step)
    if len(run) < 2:
        return Check(SHORT if series else NONE,
                     f"需要相邻两期，现有连续 {len(run)} 期" if series else "没有任何已发布读数", run)
    earlier, latest = run[-2], run[-1]
    moved = (latest[1] - earlier[1]) * direction > 0
    return Check(BAD if moved else OK, f"{latest[0]} 比 {earlier[0]} " + (word if moved else f"没有{word}"), run[-2:])


def growth_slowing(series: dict[str, float], *, step=quarter_before, flat_counts: bool = False) -> Check:
    """"环比增速放缓": the newest period-on-period growth below the one before it.

    `flat_counts` reads the condition as "没有同步加快", where an unchanged growth rate also counts.
    """
    run = run_ending_latest(series, step)
    if len(run) < 3:
        return Check(SHORT if series else NONE,
                     f"比较两个环比增速需要连续 3 期，现有连续 {len(run)} 期" if series else "没有任何已发布读数", run)
    (_, a), (_, b), (_, c) = run[-3:]
    if a <= 0 or b <= 0:
        return Check(SHORT, "基数为零或负数，增速没有意义", run[-3:])
    before, now = b / a - 1, c / b - 1
    bad = now <= before if flat_counts else now < before
    return Check(BAD if bad else OK, f"环比增速 {before:+.1%} → {now:+.1%}", run[-3:])


def growth_by_span(series: dict[str, float], *, step=quarter_before,
                   spans=((1, "环比"), (2, "半年"), (4, "同比"))) -> Check:
    """"增速放缓" that does not need adjacent quarters: the newest growth rate against the one a quarter earlier.

    Growth is measured over the shortest span (quarter, half-year, year) for which both rates can be computed from
    published values, so a missing quarter only pushes the reading to a longer span.
    """
    if not series:
        return Check(NONE, "没有任何已发布读数")
    latest = max(series)

    def back(key: str, quarters: int) -> str:
        for _ in range(quarters):
            key = step(key)
        return key

    def rate(key: str, quarters: int) -> float | None:
        then, now = series.get(back(key, quarters)), series.get(key)
        return None if not then or not now or then <= 0 else now / then - 1

    lines, chosen = [], None
    for quarters, name in spans:
        before, now = rate(step(latest), quarters), rate(latest, quarters)
        if before is None or now is None:
            lines.append(f"{name}：缺少 {back(latest, quarters)} 或 {back(step(latest), quarters)} 的值，算不出")
            continue
        lines.append(f"{name}增速 {before:+.1%} → {now:+.1%}")
        chosen = chosen or (name, before, now)
    if chosen is None:
        return Check(SHORT, "；".join(lines))
    name, before, now = chosen
    return Check(BAD if now < before else OK, f"按{name}口径：{before:+.1%} → {now:+.1%}；各口径：" + "；".join(lines))


def drop_widening(series: dict[str, float], *, step=quarter_before) -> Check:
    """"单季降幅扩大": the newest change is a fall and a larger one than the change before it."""
    run = run_ending_latest(series, step)
    if len(run) < 3:
        return Check(SHORT if series else NONE,
                     f"比较两个单季变化需要连续 3 期，现有连续 {len(run)} 期" if series else "没有任何已发布读数", run)
    (_, a), (_, b), (_, c) = run[-3:]
    before, now = b - a, c - b
    return Check(BAD if now < 0 and now < before else OK, f"单季变化 {before:+g} → {now:+g}", run[-3:])


def above_history(series: dict[str, float], *, periods: int = 2, minimum_history: int = 1,
                  step=quarter_before) -> Check:
    """"持续高于历史水平": the newest `periods` all above the median of every earlier published value.

    A single earlier value is itself the baseline (user decision 2026-12-02); with none the check stays blank."""
    run = run_ending_latest(series, step)
    earlier = [value for key, value in sorted(series.items()) if len(run) >= periods and key < run[-periods][0]]
    if len(run) < periods or len(earlier) < minimum_history:
        return Check(SHORT if series else NONE,
                     f"需要最近连续 {periods} 期和此前至少 {minimum_history} 期，现有共 {len(series)} 期"
                     if series else "没有任何已发布读数", run)
    middle = median(earlier)
    above = all(value > middle for _, value in run[-periods:])
    return Check(BAD if above else OK,
                 f"此前各期中位数 {middle:.2f}，最近 {periods} 期" + ("都高于" if above else "没有都高于"), run[-periods:])


def either(*parts: tuple[str, Check]) -> Check:
    """"甲；或乙": one deteriorating part is enough; normal only when every part is known to be normal."""
    detail = "；".join(f"{name}：{check.verdict}（{check.basis}）" for name, check in parts)
    found = [check.verdict for _, check in parts]
    for verdict, holds in ((BAD, BAD in found), (OK, all(v == OK for v in found)), (SHORT, SHORT in found)):
        if holds:
            return Check(verdict, detail)
    return Check(NONE, detail)


def both(*parts: tuple[str, Check]) -> Check:
    """"甲同时乙": ruled out by any normal part; deteriorating only when every part is deteriorating."""
    detail = "；".join(f"{name}：{check.verdict}（{check.basis}）" for name, check in parts)
    found = [check.verdict for _, check in parts]
    for verdict, holds in ((OK, OK in found), (BAD, all(v == BAD for v in found)), (NONE, NONE in found)):
        if holds:
            return Check(verdict, detail)
    return Check(SHORT, detail)


def window_means(weekly: dict[str, float], *, weeks: int = 4, minimum_drop: float = 0.0) -> Check:
    """"最近 4 周均值对比前 4 周": the guide's reading of a falling weekly share.

    `minimum_drop` is the fall, in percentage points, the recent mean must exceed to count as a decline."""
    run = run_ending_latest(weekly, lambda key: (date.fromisoformat(key) - timedelta(days=7)).isoformat())
    if len(run) < 2 * weeks:
        return Check(SHORT if weekly else NONE,
                     f"需要连续 {2 * weeks} 个完整周，现有 {len(run)} 周" if weekly else "没有任何完整周读数", run)
    prior = sum(value for _, value in run[-2 * weeks:-weeks]) / weeks
    recent = sum(value for _, value in run[-weeks:]) / weeks
    verdict = BAD if prior - recent > minimum_drop else OK
    floor = f"，下降需超过 {minimum_drop:g} 个百分点" if minimum_drop else ""
    return Check(verdict, f"前 {weeks} 周均值 {prior:.2f} → 最近 {weeks} 周 {recent:.2f}（{recent - prior:+.2f}{floor}）",
                 run[-2 * weeks:])


def majority_lost(standing: dict[str, bool | None]) -> Check:
    """"在多数评测上失去第一" over the benchmarks that have a current reading (user decision 2026-12-02).

    Benchmarks without a timely reading are left out of the count rather than assumed held or lost; deteriorating
    needs more than half of the covered ones lost, and no covered benchmark at all stays uncovered.
    """
    covered = {name: first for name, first in standing.items() if first is not None}
    lost = [name for name, first in covered.items() if first is False]
    held = [name for name, first in covered.items() if first]
    detail = (f"{len(standing)} 项中 {len(covered)} 项有读数：保持第一 {len(held)}、失去第一 {len(lost)}；"
              f"无读数 {len(standing) - len(covered)} 项不计入分母")
    if not covered:
        return Check(NONE, detail)
    return Check(BAD if len(lost) * 2 > len(covered) else OK, detail, lost or held)


def fall_by_span(series: dict[str, float],
                 spans: tuple[tuple[int, str], ...] = ((1, "环比"), (2, "半年"), (4, "同比"))) -> Check:
    """"绝对额下降" on the finest span the latest quarter can be compared over (user decision 2026-12-03)."""
    if not series:
        return Check(NONE, "没有任何已发布读数")
    latest = max(series)
    for step, name in spans:
        earlier = latest
        for _ in range(step):
            earlier = quarter_before(earlier)
        if earlier in series:
            fell = series[latest] < series[earlier]
            return Check(BAD if fell else OK, f"按{name}口径：{latest} 比 {earlier} " + ("下降" if fell else "没有下降"),
                         [(earlier, series[earlier]), (latest, series[latest])])
    return Check(SHORT, "最新一期没有可比的环比、半年或同比读数")


def first_match(released: str, score: float, rivals: list[dict], *, cost: float | None = None) -> dict | None:
    """The first competitor entry at or above `score`; with costs on both sides it must also be no dearer.

    Days count from the Anthropic release to the day the rival entry was available (`on`), never below zero.
    """
    matches = [rival for rival in rivals
               if rival["score"] >= score and (cost is None or rival.get("cost") is None or rival["cost"] <= cost)]
    if not matches:
        return None
    best = min(matches, key=lambda rival: rival["on"])
    days = (date.fromisoformat(best["on"]) - date.fromisoformat(released)).days
    return {**best, "days": max(days, 0), "cost_adjusted": cost is not None and best.get("cost") is not None}


def window_comparison(latest: list[int], previous: list[int], *, latest_open: bool = False) -> Check:
    """"窗口比上一代缩短": median days across the benchmarks of each generation.

    A window nobody has closed yet counts as at least the days elapsed: if that already reaches the previous
    generation's window it is not shorter; if it is still below, the window may yet grow, so nothing can be said.
    """
    if not latest or not previous:
        missing = "最新一代" if not latest else "上一代"
        return Check(NONE, f"{missing}没有任何可算窗口的评测")
    now, before = median(latest), median(previous)
    if latest_open:
        if now >= before:
            return Check(OK, f"上一代 {before:g} 天；最新一代至今 {now:g} 天仍无竞品追平，已不短于上一代")
        return Check(SHORT, f"上一代 {before:g} 天；最新一代至今 {now:g} 天仍无竞品追平，窗口还可能拉长")
    return Check(BAD if now < before else OK, f"上一代 {before:g} 天 → 最新一代 {now:g} 天")


# --------------------------------------------------------------------------- #
# Reading stored data
# --------------------------------------------------------------------------- #
class Context:
    def __init__(self, data_db: Path, artifacts: Path, as_of: datetime | None = None):
        from ats.data.model_releases import load_model_releases
        from ats.data.products.base import DataProducts
        from ats.data.stores.structured.repository import SQLiteStructuredRepository
        from ats.data.stores.unstructured.platform import PlatformUnstructuredRepository

        class ReadOnlyProducts(DataProducts):
            def snapshot_manifest(self, **kwargs):          # reading must not record a consumption snapshot
                return None

        self.as_of = as_of
        self.today = (as_of or datetime.now(UTC)).date()
        self.repository = SQLiteStructuredRepository(data_db, artifact_root=artifacts, readonly=True)
        self.documents = PlatformUnstructuredRepository(data_db)
        self.products = ReadOnlyProducts(structured_repository=self.repository,
                                         unstructured_repository=self.documents)
        self.registry = load_model_releases()
        self._disclosures: list[dict] | None = None
        self._texts: dict[str, str] = {}

    def disclosures(self) -> list[dict]:
        from ats.data.products import company_disclosure_metrics

        if self._disclosures is None:
            self._disclosures = company_disclosure_metrics.series(self.repository, ENTITY, as_of=self.as_of)
        return self._disclosures

    def ratios(self) -> list[dict]:
        from ats.data.products import company_disclosure_ratios

        return company_disclosure_ratios.derived(self.repository, ENTITY, as_of=self.as_of)

    def filing_text(self, document_id: str) -> str:
        if document_id not in self._texts:
            version = self.documents.document_versions(document_id)[0]
            self._texts[document_id] = Path(version["local_path"]).read_text(encoding="utf-8", errors="ignore")
        return self._texts[document_id]


def values(context: Context, metric: str, basis: str = "instant") -> dict[str, float]:
    return {row["period"]: row["value"] for row in context.disclosures()
            if row["metric"] == metric and row["period_basis"] == basis and not row["bucket"]}


def quarterly(context: Context, metric: str) -> dict[str, float]:
    """Single quarters of a flow metric: stated directly, or a longer period minus the one before it."""
    stated = values(context, metric, "quarter")
    parts = {basis: values(context, metric, basis) for basis in ("ytd_6m", "ytd_9m", "annual")}
    out = dict(stated)
    for earlier, later in (("ytd_6m", "ytd_9m"), ("ytd_9m", "annual")):
        for period, total in parts[later].items():
            if period not in out and quarter_before(period) in parts[earlier]:
                out[period] = total - parts[earlier][quarter_before(period)]
    return out


def quoted(context: Context, metric: str, limit: int = 4) -> list[str]:
    """Point check against the filing: the stored quote must be found in the filing text itself."""
    rows = sorted((row for row in context.disclosures() if row["metric"] == metric),
                  key=lambda row: (row["period"], row["period_basis"], row["bucket"]), reverse=True)
    out, seen = [], set()
    for row in rows:
        if row["quote"] in seen or len(out) >= limit:
            continue
        seen.add(row["quote"])
        text = " ".join(context.filing_text(row["document_id"]).split())
        found = "原文可查到" if " ".join(row["quote"].split()) in text else "原文未查到"
        out.append(f"{row['form_type']} {row['period']}（{found}）：{row['quote'][:200]}")
    return out


def shown(series: dict[str, float], form: str, scale: float = 1.0, last: int = 8) -> str:
    return "；".join(f"{period} {form.format(value / scale)}" for period, value in sorted(series.items())[-last:])


def lab_of(context: Context, lab_id: str, names: tuple) -> Any:
    release = context.registry.resolve(lab_id, names, as_of=context.as_of)
    return release if release is not None and release.status == "confirmed" else None


# --------------------------------------------------------------------------- #
# Indicators, by question
# --------------------------------------------------------------------------- #
def question_1a(context: Context) -> list[Row]:
    revenue, compute = quarterly(context, "revenue.total"), quarterly(context, "compute.total_expense")
    cost = quarterly(context, "expense.cost_of_revenue")
    inference = quarterly(context, "compute.inference_expense")
    training = quarterly(context, "compute.training_expense")
    first = Row("1a", "1a.a", "推理/训练算力费用 ÷ 收入",
                "推理占比连续两季上升；或训练占比上升而收入增速没有同步加快")
    inference_share = {p: inference[p] / revenue[p] for p in inference if revenue.get(p)}
    training_share = {p: training[p] / revenue[p] for p in training if revenue.get(p)}
    result = either(
        ("推理占比连续两季上升", consecutive_moves(inference_share, direction=1, periods=2)),
        ("训练占比上升且收入增速未加快", both(
            ("训练占比环比上升", latest_move(training_share, direction=1)),
            ("收入增速未加快", growth_slowing(revenue if training_share else {}, flat_counts=True)))))
    first.verdict, first.basis = result.verdict, result.basis
    first.reading = "；".join(filter(None, (
        inference_share and "推理 " + shown(inference_share, "{:.1%}"),
        training_share and "训练 " + shown(training_share, "{:.1%}"))))
    total_share = {p: compute[p] / revenue[p] for p in compute if revenue.get(p)}
    cost_share = {p: cost[p] / revenue[p] for p in cost if revenue.get(p)}
    first.period = max(total_share, default="")
    other = {p: (compute[p] - cost[p]) / revenue[p] for p in compute if p in cost and revenue.get(p)}
    proxy = either(
        ("推理代理连续两季上升", consecutive_moves(cost_share, direction=1, periods=2)),
        ("训练代理上升且收入增速未加快", both(
            ("训练代理环比上升", latest_move(other, direction=1)),
            ("收入增速未加快", growth_slowing(revenue, flat_counts=True)))))
    half = [values(context, metric, "ytd_6m") for metric in
            ("expense.cost_of_revenue", "compute.total_expense", "revenue.total")]
    halves = [f"{p} 上半年：营业成本 {half[0][p] / half[2][p]:.1%}，其余算力 {(half[1][p] - half[0][p]) / half[2][p]:.1%}"
              for p in sorted(half[2]) if p in half[0] and p in half[1]]
    first.trend = "\n".join((
        "全部算力与基础设施 ÷ 收入（两项混在一起，不参与判定）：" + shown(total_share, "{:.1%}", last=7),
        "推理代理 = 营业成本 ÷ 收入（招股书：营业成本几乎全部是服务客户的算力费用）：" + shown(cost_share, "{:.1%}"),
        "训练代理 =（算力与基础设施 − 营业成本）÷ 收入（余项，含免费用户和内部使用的算力）：" + shown(other, "{:.1%}"),
        "半年累计（只作参考，不与单季相比）：" + "；".join(halves),
        f"代理判定：{proxy.verdict}（{proxy.basis}）"))
    if not inference and not training:
        first.verdict, first.basis = proxy.verdict, "【代理】招股书不按推理与训练拆分算力费用，用两个代理判定：" + proxy.basis
    first.sources = quoted(context, "compute.total_expense", 2) + quoted(context, "expense.cost_of_revenue", 3)
    first.open_points = ["代理已获批准（2026-12-02）：披露出推理/训练拆分后改用披露值，代理只作对照"]

    due = values(context, "commitments.next_12m")
    cover = {p: due[p] / (revenue[p] * 4) for p in due if revenue.get(p)}
    result = consecutive_moves(cover, direction=1, periods=2)
    second = Row("1a", "1a.b", "未来 4 季承诺付款 ÷（当季收入 × 4）", "连续两季上升", max(cover, default=""),
                 "；".join(f"{p} {v:.3f}（{due[p] / BN:.1f} ÷ {revenue[p] * 4 / BN:.1f}，十亿美元）"
                          for p, v in sorted(cover.items())), "", result.verdict, result.basis,
                 quoted(context, "commitments.next_12m", 1) + quoted(context, "revenue.total", 1))
    older = sorted({(item["form_type"], item["value"]) for row in context.disclosures()
                    if row["metric"] == "commitments.next_12m" for item in row["superseded"]})
    if older:
        second.trend = "同一时点早期版本：" + "、".join(f"{form} {value / BN:.1f}" for form, value in older)
    estimates = "；".join(
        f"{p} 估算 {v:.1f}" + (f"（披露 {due[p] / BN:.1f}，差 {v * BN / due[p] - 1:+.1%}）" if p in due else "")
        for p, v in sorted(ESTIMATED_NEXT_12M.items()))
    second.trend = "\n".join(filter(None, (
        second.trend, "你的跟踪表估算（未来 4 季预计付款，十亿美元，只作对照、不参与判定）：" + estimates)))
    second.open_points = ["分子取全口径 12 个月到期额（未来 4 季预计付款），不取到期表合计；估算只作对照，披露值出来后以披露为准"]

    rows = [r for r in context.ratios() if r["ratio"] == "commitments.marginal_intensity"]
    series = {r["period"]: r["value"] for r in rows if r["status"] == "ok"}
    result = above_history(series)
    if not series and rows:
        result = Check(SHORT, rows[-1]["reason"])
    third = Row("1a", "1a.c", "边际承诺强度（承诺增量 ÷ 年化收入增量）", "持续高于历史水平",
                max((r["period"] for r in rows), default=""), shown(series, "{:.2f}"), "",
                result.verdict, result.basis)
    third.sources = quoted(context, "commitments.all_in_total", 1)
    third.open_points = ["“历史水平”按你的决定：此前各期的中位数；只有一期时该期即基线；没有则空缺。判定要最近连续两期都高于它"]
    return [first, second, third]


def question_1b(context: Context) -> list[Row]:
    packet = context.products.gpu_rental_price(as_of=context.as_of)
    first = Row("1b", "1b.a", "GPU 租赁挂牌价（按需）", "连续 3 个月下跌")
    lines, verdicts = [], []
    for series in packet.get("series") or []:
        monthly = {m["month"]: m["value"] for m in series.get("monthly") or []}
        if not monthly:
            continue
        lines.append(f"{series['gpu_model']} " + "、".join(
            f"{month} {value:.2f}" for month, value in sorted(monthly.items())[-4:]))
        result = consecutive_moves(monthly, direction=-1, periods=3, step=month_before, unit="个月",
                                   minimum_move=GPU_MINIMUM_MONTHLY_DROP)
        verdicts.append((series["gpu_model"], result.verdict, result.basis))
    h100 = next((verdict for name, verdict, _ in verdicts if name == GPU_JUDGED_MODEL), None)
    h100_basis = next((basis for name, _, basis in verdicts if name == GPU_JUDGED_MODEL), "")
    first.period, first.reading = packet.get("latest_week", ""), "；".join(lines)
    if packet.get("status") != "covered":
        reason = str(packet.get("reason") or "")
        reason = {"no_observation_known": "生产库还没有任何读数", "latest_week_too_old": "最新一周的读数过旧"}.get(
            reason, reason)
        first.verdict = NONE
        first.basis = f"{packet.get('status_label') or packet.get('status')}：{reason}"
    elif h100 is None:
        first.verdict, first.basis = SHORT, "H100 没有足够的整月序列"
    else:
        first.verdict, first.basis = h100, f"以 H100 按需价月值判定：{h100_basis}"
        first.trend = "旁证（不参与判定）：" + "、".join(
            f"{name} {verdict}" for name, verdict, _ in verdicts if name != GPU_JUDGED_MODEL)
    first.sources = [f"{packet.get('attribution', '')}；采集到 {packet.get('collected_through') or '尚无'}"]
    first.open_points = ["已定（2026-12-02）：只用 H100 判定，月值较上月降 ≥1% 才计一次下跌；其余型号作旁证"]

    rows = [r for r in context.ratios() if r["ratio"] == "rpo.coverage"]
    series = {r["period"]: r["value"] for r in rows if r["status"] == "ok"}
    result = consecutive_moves(series, direction=-1, periods=2)
    missing = [f"{r['period']} {r['reason']}" for r in rows if r["status"] != "ok" and r["period"] >= "2026-06-30"]
    second = Row("1b", "1b.b", "RPO 覆盖率（12 个月内确认的 RPO ÷ 未来 12 个月承诺付款）", "连续两季下降",
                 max(series, default=""),
                 "；".join(f"{r['period']} {r['value']:.4f}（{r['detail']['rpo_next_12m'] / BN:.2f} ÷ "
                          f"{r['detail']['due_next_12m'] / BN:.1f}）" for r in rows if r["status"] == "ok"),
                 "；".join(missing), result.verdict, result.basis,
                 quoted(context, "rpo.total", 2) + quoted(context, "rpo.next_12m_share", 1))
    return [first, second]


def own_model(row: dict) -> bool:
    """False for another company's agent product built on a model, listed as "Product w/ Model"."""
    return " w/ " not in row["model_name"]


def current_version_only(scores: list[dict]) -> list[dict]:
    """Rows of the newest method version of each benchmark; an older version (Terminal-Bench 4.0) is not kept alongside."""
    newest: dict[str, str] = {}
    for row in scores:
        newest[row["benchmark_id"]] = max(newest.get(row["benchmark_id"], ""), str(row.get("method_version") or ""))
    return [row for row in scores if str(row.get("method_version") or "") == newest[row["benchmark_id"]]]


def lab_standing(scores: list[dict], counts) -> tuple[dict[str, bool | None], list[str]]:
    """Whether Anthropic holds first place on each declared benchmark, over the rows `counts` admits."""
    scores = current_version_only(scores)
    standing: dict[str, bool | None] = {}
    lines = []
    for label, benchmark in AGENT_BENCHMARKS:
        listed = [r for r in scores if benchmark and r["benchmark_id"] == benchmark and r["available"]]
        best: dict[str, dict] = {}
        in_scope = [r for r in listed if (r["lab_id"] == LAB or r["lab_id"] in COMPETITOR_LABS) and counts(r)]
        for row in sorted(in_scope, key=lambda r: r["known_at"]):
            current = best.get(row["lab_id"])
            if current is None or row["score"] >= current["score"]:
                best[row["lab_id"]] = row
        if LAB not in best or len(best) < 2:
            standing[label] = None
            lines.append(f"{label}：" + (UNCOVERED_REASON.get(label) or (
                "榜单上没有符合本口径的 Anthropic 成绩" if listed else "没有可比读数")))
            continue
        own = best.pop(LAB)
        rival = max(best.values(), key=lambda r: r["score"])
        standing[label] = own["score"] >= rival["score"]
        lines.append(f"{label}：Anthropic {own['model_name']} {own['score']:.2f}，最高竞品 {rival['lab']} "
                     f"{rival['model_name']} {rival['score']:.2f}，差 {own['score'] - rival['score']:+.2f}"
                     f"（采集至 {max(r['known_at'] for r in listed)[:10]}）")
    return standing, lines


def agent_benchmarks(context: Context) -> list[Row]:
    scores = context.products.frontier_ai_capability_scores(as_of=context.as_of)
    flagship = context.registry.flagship(LAB, as_of=context.as_of)
    scopes = (
        ("各实验室自家型号的最高分", own_model),
        ("含第三方用该模型做的智能体产品", lambda r: True),
        ("Anthropic 只看登记旗舰", lambda r: own_model(r) and (
            r["lab_id"] != LAB or bool(flagship and r["model_release_id"] == flagship.model_id))))
    results = []
    for name, counts in scopes:
        standing, lines = lab_standing(scores, counts)
        results.append((name, majority_lost(standing), lines))
    _, result, lines = results[0]
    others = []
    for name, check, detail in results[1:]:
        changed = [line for line in detail if line not in lines]
        others.append(f"改按“{name}”：{check.verdict}（{check.basis}）")
        others += [f"　{line}" for line in changed]
    cited = sorted({r["source_url"] for r in scores if r["benchmark_id"] in dict(AGENT_BENCHMARKS).values()
                    and r["lab_id"] == LAB})
    first = Row("2a", "2a.a", "toB 智能体评测的第一名与差距", "在多数评测上失去第一",
                max((r["known_at"][:10] for r in scores if r["benchmark_id"] in dict(AGENT_BENCHMARKS).values()),
                    default=""), "\n".join(lines), "\n".join(others), result.verdict, result.basis, cited,
                ["“第一”用哪种范围（三种结果见上）；建议各实验室自家型号的最高分，第三方智能体产品不算模型领先",
                 "“多数”的分母是文稿声明的 4 项，无读数的评测不能当作保持第一"])

    composites: dict[str, bool | None] = {}
    lines = []
    aa = context.products.artificial_analysis_model_indices(as_of=context.as_of)
    epoch = context.products.epoch_capability_index(as_of=context.as_of)
    for label, packet, key in (("AA 智能指数", aa, "intelligence_index"), ("Epoch 能力指数", epoch, "eci")):
        rows = [r for r in packet.get("rows") or [] if r.get(key) is not None]
        own = max((r for r in rows if r["lab_id"] == LAB), key=lambda r: r[key], default=None)
        rival = max((r for r in rows if r["lab_id"] in COMPETITOR_LABS), key=lambda r: r[key], default=None)
        if not own or not rival:
            composites[label] = None
            lines.append(f"{label}：没有读数")
            continue
        composites[label] = own[key] >= rival[key]
        interval = ""
        if key == "eci" and own.get("eci_ci_low") is not None:
            interval = (f"；可信区间 {own['eci_ci_low']}–{own['eci_ci_high']} 与 {rival['eci_ci_low']}–"
                        f"{rival['eci_ci_high']}" + ("，重叠" if own["eci_ci_low"] <= rival["eci_ci_high"] else ""))
        lines.append(f"{label}（{packet.get('snapshot_date')}）：Anthropic {own['model_name']} {own[key]}，最高竞品 "
                     f"{rival['model_name']} {rival[key]}{interval}")
    composites["SemiAnalysis GDPx"] = None
    lines.append(f"SemiAnalysis GDPx：{UNCOVERED_REASON['SemiAnalysis GDPx']}")
    covered = {name: first_ for name, first_ in composites.items() if first_ is not None}
    second = Row("2a", "2a.b", "第三方综合评测排名", "综合排名跌出第一", str(aa.get("snapshot_date") or ""),
                 "\n".join(lines), "", NONE, "两个综合指数都没有读数",
                 [str(aa.get("attribution") or ""), str(epoch.get("attribution") or "")],
                 ["任一有读数的综合指数不是第一就算恶化；可信区间重叠不改变名次",
                  "GDPx 无读数：按有读数的指数判（本表做法），还是整项记未覆盖"])
    if covered:
        lost = [name for name, held in covered.items() if not held]
        second.verdict = BAD if lost else OK
        second.basis = (f"{'、'.join(lost)} 不是第一" if lost else f"{'、'.join(covered)} 排第一") + (
            f"（{len(composites) - len(covered)} 项未覆盖）" if len(covered) < len(composites) else "")
    return [first, second]


def lead_window(context: Context) -> Row:
    """Days until a competitor flagship reaches Anthropic's score, counted from release dates (user decision)."""
    scores = current_version_only(context.products.frontier_ai_capability_scores(as_of=context.as_of))
    releases = sorted((r for r in context.registry.confirmed(lab_id=LAB, as_of=context.as_of)
                       if r.tier == "general_flagship"), key=lambda r: r.release_date)
    wanted = [benchmark for _, benchmark in AGENT_BENCHMARKS if benchmark]
    entries: list[dict] = []
    for row in scores:
        if row["benchmark_id"] not in wanted:
            continue
        release = lab_of(context, row["lab_id"], (row["model_release_id"], row["model_id"], row["model_name"]))
        if release is None or release.tier != "general_flagship":
            continue
        entries.append({"benchmark": row["benchmark_id"], "lab": row["lab_id"], "model": release.model_id,
                        "release_date": str(release.release_date), "score": row["score"],
                        "cost": row["cost_value"], "on": str(release.release_date)})
    closed: dict[str, list[int]] = {}
    still_open: dict[str, list[int]] = {}
    lines = []
    for release in releases[-3:]:
        released = str(release.release_date)
        for benchmark in wanted:
            own = [e for e in entries if e["benchmark"] == benchmark and e["lab"] == LAB
                   and e["model"] == release.model_id]
            if not own:
                lines.append(f"{release.display_name}（{released}）{benchmark}：Anthropic 该代无成绩")
                continue
            best = max(own, key=lambda e: e["score"])
            rivals = [e for e in entries if e["benchmark"] == benchmark and e["lab"] in COMPETITOR_LABS]
            match = first_match(released, best["score"], rivals, cost=best["cost"])
            if match is None:
                days = (context.today - date.fromisoformat(released)).days
                still_open.setdefault(release.model_id, []).append(days)
                top = max(rivals, key=lambda e: e["score"], default=None)
                lines.append(f"{release.display_name}（{released}）{benchmark} {best['score']:.2f}：至今 {days} 天无竞品追平"
                             + (f"（竞品最高 {top['model']} {top['score']:.2f}）" if top else ""))
                continue
            closed.setdefault(release.model_id, []).append(match["days"])
            note = "含成本校正" if match["cost_adjusted"] else "未做成本校正"
            lines.append(f"{release.display_name}（{released}）{benchmark} {best['score']:.2f}：竞品 {match['model']} "
                         f"{match['score']:.2f} 于 {match['on']} 追平，{match['days']} 天（{note}）")
    latest = releases[-1].model_id if releases else ""
    previous = releases[-2].model_id if len(releases) > 1 else ""
    now_days, is_open = closed.get(latest, []), False
    if not now_days and still_open.get(latest):
        now_days, is_open = still_open[latest], True
    verdict = window_comparison(now_days, closed.get(previous, []), latest_open=is_open)
    if len(releases) > 2 and not now_days:
        earlier = releases[-3].model_id
        check = window_comparison(closed.get(previous, []), closed.get(earlier, []))
        lines.append(f"参考（不参与判定）{releases[-3].display_name} → {releases[-2].display_name}："
                     f"{check.verdict}（{check.basis}）")
    return Row("2a", "2a.c", "旗舰模型领先窗口", "窗口比上一代缩短",
               str(releases[-1].release_date) if releases else "", "\n".join(lines), "", verdict.verdict,
               verdict.basis, ["发布登记 config/data/model_releases.yaml", "前沿评测成绩"],
               ["已定（2026-12-02）：按竞品发布日计算；竞品只算 GPT、Gemini、DeepSeek、Kimi",
                "最新一代没有成绩时判未覆盖，不退回比较前两代"])


def ramp_adoption(context: Context) -> tuple[dict[str, float], list[str]]:
    """Anthropic's monthly paid adoption on Ramp ({month: percent}) and the sources behind those months."""
    packet = context.products.ramp_paid_adoption_snapshot(scope="adoption_overall_models", as_of=context.as_of)
    mine = [r for r in packet.get("rows") or [] if str(r.get("entity_id", "")).endswith(LAB)]
    return ({r["period"][:7]: r["value"] for r in mine}, sorted({r["source_id"] for r in mine}))


def openrouter_tokens(context: Context, start: str) -> dict[str, float]:
    share = context.products.openrouter_author_share_series(start_date=start, as_of=context.as_of)
    return {r["period"]: r["share"] * 100 for r in share.get("rows") or [] if r["author"] == "anthropic"}


def revised_weeks(context: Context, periods: list[str]) -> list[str]:
    """Weeks of the Ramp token spend share that have been published with more than one value."""
    packet = context.products.ramp_token_spend_share_series(include_vintages=True, as_of=context.as_of)
    versions: dict[str, set[float]] = {}
    for item in packet.get("rows") or []:
        if item.get("maker") == "Anthropic" and not item.get("model") and item["period"] in periods:
            versions.setdefault(item["period"], set()).add(round(item["value"], 2))
    return [f"{period}（出现过 {'、'.join(f'{v:.2f}' for v in sorted(found))}）"
            for period, found in sorted(versions.items()) if len(found) > 1]


def customer_choice(context: Context) -> list[Row]:
    customers = values(context, "customers.over_100k")
    result = growth_by_span(customers)
    first = Row("2a", "2a.d(1)", "年收入贡献 10 万美元以上客户数", "增速放缓（环比、半年、同比任一口径可算即可）",
                max(customers, default=""), shown(customers, "{:,.0f} 家"),
                "原文是“more than / approximately”的取整数，增速差在取整误差内时只能算近似",
                result.verdict, result.basis, quoted(context, "customers.over_100k", 3),
                ["已定（2026-12-02）：算不了环比就用半年、同比，取能算出的最短口径"])
    monthly, sources = ramp_adoption(context)
    result = consecutive_moves(monthly, direction=-1, periods=3, step=month_before, unit="个月")
    second = Row("2a", "2a.d(2a)", "Ramp 企业付费采用率（FRED RAMPAIANTHROPIC）", "份额持续下降",
                 max(monthly, default=""), shown(monthly, "{:.2f}%", last=6), "", result.verdict, result.basis,
                 sources, ["“持续下降”取连续 3 个月（与 R4 一致）"])
    spend = context.products.ramp_token_spend_share_series(as_of=context.as_of)
    weekly: dict[str, tuple[str, float]] = {}
    for item in spend.get("rows") or []:
        if item.get("maker") == "Anthropic" and not item.get("model"):
            weekly[item["period"]] = (item.get("observation_id") or "", item["value"])
    shares = {period: value for period, (_, value) in weekly.items()}
    result = window_means(shares, minimum_drop=WEEKLY_SHARE_MINIMUM_DROP)
    revised = revised_weeks(context, sorted(shares)[-8:])
    third = Row("2a", "2a.d(2b)", "Ramp token 支出份额（周）", "份额持续下降（最近 4 周对比前 4 周）",
                max(shares, default=""), shown(shares, "{:.2f}%"),
                "同一周取最新一版；最近 8 周里有过不同版本的：" + ("；".join(revised) or "无"),
                result.verdict, result.basis,
                ["Ramp 网页；仅接入 Token Spend Management 的企业"],
                ["已定（2026-12-02）：均值下降超过 1 个百分点才算下降；本项是否参与判定还是只作旁证待定（周度序列会被追溯修订）"])
    tokens = openrouter_tokens(context, (context.today - timedelta(days=120)).isoformat())
    result = window_means(tokens, minimum_drop=WEEKLY_SHARE_MINIMUM_DROP)
    fourth = Row("2a", "2a.d(3a)", "OpenRouter token 份额（周）", "最近 4 周均值低于前 4 周",
                 max(tokens, default=""), shown(tokens, "{:.2f}%", last=9), "", result.verdict, result.basis,
                 ["openrouter_rankings 完整 UTC 周；偏开发者与编程工具"], ["已定（2026-12-02）：均值下降超过 1 个百分点才算下降"])
    estimate = context.products.openrouter_estimated_spend_share_series(author="anthropic", as_of=context.as_of)
    spent = {r["period"]: r["share"] * 100 for r in estimate.get("rows") or [] if r.get("author") == "anthropic"
             and r.get("share") is not None}
    result = window_means(spent, minimum_drop=WEEKLY_SHARE_MINIMUM_DROP)
    fifth = Row("2a", "2a.d(3b)", "OpenRouter 估算花费份额（周）", "最近 4 周均值低于前 4 周", max(spent, default=""),
                shown(spent, "{:.2f}%"), "", result.verdict,
                result.basis + f"；价格从 {estimate.get('price_history_start') or '尚未'} 开始采集",
                [str(estimate.get("label") or "估算花费份额")])
    return [first, second, third, fourth, fifth]


def question_2a(context: Context) -> list[Row]:
    return [*agent_benchmarks(context), lead_window(context), *customer_choice(context)]


def cost_premium(packet: dict, *, band: float = 3.0) -> dict | None:
    """Cost per task of Anthropic's top flagship entry over the cheapest rival within `band` index points of it."""
    rows = [r for r in packet.get("rows") or [] if r.get("intelligence_index") is not None
            and r.get("intelligence_index_cost_per_task")]
    own = max((r for r in rows if r["lab_id"] == LAB and r.get("flagship")),
              key=lambda r: r["intelligence_index"], default=None)
    if not own:
        return None
    peers = [r for r in rows if r["lab_id"] in COMPETITOR_LABS
             and r["intelligence_index"] >= own["intelligence_index"] - band]
    cheapest = min(peers, key=lambda r: r["intelligence_index_cost_per_task"], default=None)
    ratio = cheapest and own["intelligence_index_cost_per_task"] / cheapest["intelligence_index_cost_per_task"]
    like = []
    for mine in (r for r in rows if r["lab_id"] == LAB and r.get("flagship")):
        equal = [r for r in rows if r["lab_id"] in COMPETITOR_LABS
                 and r["intelligence_index"] >= mine["intelligence_index"]]
        like.append((mine, min(equal, key=lambda r: r["intelligence_index_cost_per_task"], default=None)))
    return {"own": own, "cheapest": cheapest, "ratio": ratio, "like_for_like": like}


def premium_by_month(context: Context, latest: dict) -> dict[str, float]:
    """The premium from the last snapshot known in each month since cost collection began."""
    start, month = str(latest.get("history_start") or "")[:7], str(latest.get("snapshot_date") or "")[:7]
    out: dict[str, float] = {}
    packet = latest
    while start and month >= start:
        found = cost_premium(packet)
        if found and found["ratio"]:
            out[str(packet.get("snapshot_date"))[:7]] = found["ratio"]
        end = datetime.fromisoformat(month + "-01").replace(tzinfo=UTC) - timedelta(seconds=1)
        month = end.date().isoformat()[:7]
        if month >= start:
            packet = context.products.artificial_analysis_model_indices(as_of=end)
    return out


def deflation_accelerating(index: dict[str, float]) -> Check:
    """"通缩加速": prices fell in the newest month and fell faster than in the month before."""
    run = run_ending_latest(index, month_before)
    if len(run) < 3:
        return Check(SHORT if index else NONE,
                     f"比较两个月度跌幅需要连续 3 个整月，现有 {len(run)} 个" if index else "没有任何整月读数", run)
    (_, a), (_, b), (_, c) = run[-3:]
    before, now = b / a - 1, c / b - 1
    return Check(BAD if now < 0 and now < before else OK, f"月环比 {before:+.1%} → {now:+.1%}", run[-3:])


# 固定篮子（用户 2026-12-02 决定）：闭源 Google、Anthropic、OpenAI；开源 DeepSeek、Kimi；Meta 经确认不纳入；不增补其他厂商
PRICE_LABS = ("ANTHROPIC", "OPENAI", "GOOGLE", "DEEPSEEK", "MOONSHOT")


def flagship_price(context: Context, rows: list[dict], lab: str, day: str) -> tuple[Any, list[dict]]:
    """The lab's general flagship released by `day` and its listed (non-variant) prices on that day."""
    released = [r for r in context.registry.confirmed(lab_id=lab, as_of=context.as_of)
                if r.tier == "general_flagship" and str(r.release_date) <= day]
    if not released:
        return None, []
    release = max(released, key=lambda r: str(r.release_date))
    return release, [r for r in rows if r["period"] == day and ":" not in r["model_id"]
                     and lab_of(context, lab, (r["model_id"].split("/")[-1],)) == release]


def flagship_price_index(context: Context, rows: list[dict], *, input_share: float = 0.99) -> dict[str, float]:
    """Median blended listed price of the flagships on the last collected day of each completed month."""
    last: dict[str, str] = {}
    for row in rows:
        month = row["period"][:7]
        if month < context.today.isoformat()[:7]:
            last[month] = max(last.get(month, ""), row["period"])
    listed = {month: {lab: matched[0] for lab in PRICE_LABS if (matched := flagship_price(context, rows, lab, day)[1])}
              for month, day in sorted(last.items())}
    basket = set.intersection(*(set(found) for found in listed.values())) if listed else set()
    return {month: median(input_share * found[lab]["input_price"] + (1 - input_share) * found[lab]["output_price"]
                          for lab in basket)
            for month, found in listed.items() if basket}


def question_2b(context: Context) -> list[Row]:
    aa = context.products.artificial_analysis_model_indices(as_of=context.as_of)
    found = cost_premium(aa)
    first = Row("2b", "2b.a", "同等能力下每任务成本溢价", "溢价下降，同时份额下降", str(aa.get("snapshot_date") or ""),
                open_points=["“同等能力”：本表取 Anthropic 旗舰最高档，对比指数不低于它减 3 分的竞品里成本最低者",
                             "份额用哪个序列（本表用 OpenRouter token 份额，最近 4 周对比前 4 周）"])
    if found:
        own, cheapest = found["own"], found["cheapest"]
        first.reading = (f"Anthropic {own['model_name']}：指数 {own['intelligence_index']}，每任务 "
                         f"{own['intelligence_index_cost_per_task']:.2f} 美元")
        if cheapest:
            first.reading += (f"；同等能力最低价 {cheapest['model_name']}：指数 {cheapest['intelligence_index']}，"
                              f"{cheapest['intelligence_index_cost_per_task']:.2f} 美元；溢价 {found['ratio']:.1f} 倍")
        other = ["换一种口径（逐档与分数不低于它的最便宜竞品比），结果差别很大："]
        for mine, rival in found["like_for_like"]:
            head = (f"　{mine['model_name']} {mine['intelligence_index']} / "
                    f"{mine['intelligence_index_cost_per_task']:.2f} 美元 → ")
            other.append(head + ("没有分数不低于它的竞品" if not rival else (
                f"{rival['model_name']} {rival['intelligence_index']} / "
                f"{rival['intelligence_index_cost_per_task']:.2f} 美元，溢价 "
                f"{mine['intelligence_index_cost_per_task'] / rival['intelligence_index_cost_per_task']:.1f} 倍")))
        first.trend = "\n".join(other)
    premium = premium_by_month(context, aa)
    tokens = openrouter_tokens(context, (context.today - timedelta(days=120)).isoformat())
    result = both(("溢价环比下降", latest_move(premium, direction=-1, step=month_before)),
                  ("份额下降", window_means(tokens, minimum_drop=WEEKLY_SHARE_MINIMUM_DROP)))
    first.verdict, first.basis = result.verdict, result.basis + (
        f"；成本快照从 {aa.get('history_start') or '尚未'} 开始，GDPx 未覆盖")
    first.sources = [str(aa.get("attribution") or "")]

    margin = values(context, "margin.inference_gross", "quarter")
    proxied = not margin
    if proxied:      # 已定（2026-12-02）：公司公开披露推理毛利率之前用代理 =（收入 − 营业成本）÷ 收入
        revenue, cost = quarterly(context, "revenue.total"), quarterly(context, "expense.cost_of_revenue")
        margin = {p: (1 - cost[p] / revenue[p]) * 100 for p in cost if revenue.get(p)}
    result = consecutive_moves(margin, direction=-1, periods=2)
    second = Row("2b", "2b.b", "推理毛利率" + ("（代理：1 − 营业成本 ÷ 收入）" if proxied else ""),
                 "降价后推理毛利连续两季下降", max(margin, default=""),
                 shown(margin, "{:.1f}%"), "", result.verdict,
                 ("【代理】招股书未披露推理毛利率；" if proxied else "") + result.basis + "；是否发生过降价要另行确认",
                 open_points=["已定（2026-12-02）：公司公开披露推理毛利率前用代理，披露后改用披露值",
                              "代理里的营业成本几乎全部是服务客户的算力费用（招股书），但不含训练算力；降价事实另行确认"])
    if result.verdict == BAD:                  # the fall counts only after a price cut, which this table cannot see yet
        second.verdict = SHORT

    prices = context.products.openrouter_model_price_series(as_of=context.as_of)
    latest_day = prices.get("latest_period", "")
    lines = []
    for lab in PRICE_LABS:
        release, listed = flagship_price(context, prices.get("rows") or [], lab, latest_day)
        if not release:
            lines.append(f"{lab}：发布登记里没有该厂商的旗舰，未覆盖（待用户确认旗舰模型与发布日后登记）")
            continue
        lines.append(f"{release.display_name}：" + (
            "；".join(f"{r['model_id']} 输入 {r['input_price']:g} / 输出 {r['output_price']:g}" for r in listed[:2])
            if listed else "价格清单里没有对上"))
    index = flagship_price_index(context, prices.get("rows") or [])
    result = deflation_accelerating(index)
    if not index and latest_day:
        result = Check(SHORT, "比较两个月度跌幅需要 3 个月末读数，现有 0 个")
    third = Row("2b", "2b.c", "旗舰模型 token 价格的月度变化", "通缩加速", latest_day,
                "最新标价（美元 / 百万 token）\n" + "\n".join(lines),
                shown(index, "{:.3f}"), result.verdict,
                result.basis + f"；价格从 {prices.get('price_history_start') or '尚未'} 开始采集",
                ["openrouter_pricing 每日标价快照"],
                ["价格指数怎么合成：建议各家当时旗舰混合价（输入 0.99、输出 0.01）的中位数，取每个已结束月份的最后一天",
                 "“加速”：最新月下跌且跌幅大于上月"])
    return [first, second, third]


def question_3(context: Context) -> list[Row]:
    revenue = quarterly(context, "revenue.total")
    annualized = {p: v * 4 for p, v in revenue.items()}
    added = {p: annualized[p] - annualized[quarter_before(p)] for p in annualized if quarter_before(p) in annualized}
    growth = {p: revenue[p] / revenue[quarter_before(p)] - 1 for p in added}
    run_rate = values(context, "revenue.run_rate")
    gaps = {r["period"]: abs(r["value"]) for r in context.ratios()
            if r["ratio"] == "revenue.run_rate_gap" and r["status"] == "ok"}
    gap = consecutive_moves(gaps, direction=1, periods=2)
    result = either(("新增年化收入环比下降", latest_move(added, direction=-1)), ("宣传与 GAAP 差距持续扩大", gap))
    # 已定（2026-12-02）：只因新增额下降而命中时叫"增长放缓"；差距持续扩大仍叫"恶化"
    if result.verdict == BAD and gap.verdict != BAD:
        result = Check(SLOWING, result.basis.replace(f"新增年化收入环比下降：{BAD}", f"新增年化收入环比下降：{SLOWING}"))
    records = context.products.frontier_labs_revenue_series(company=LAB, as_of=context.as_of).get("rows") or []
    third_party: dict[str, dict[str, float]] = {}
    for item in records:              # one line per publisher and basis: points of different sources are not joined
        if item["source_id"] == "company_disclosure_metrics" or item["metric_id"].endswith("projection"):
            continue
        label = f"{item['source_label']}｜{item['metric_label']}｜{item['period_basis']}"
        third_party.setdefault(label, {})[item["period"]] = item["value_usd_bn"]
    lines = ["GAAP 季度收入×4（十亿美元）：" + shown(annualized, "{:.2f}", BN, 7),
             "本季新增（同口径）：" + shown(added, "{:+.2f}", BN, 6),
             "公司自报运行率（十亿美元）：" + (shown(run_rate, "{:.0f}", BN) or "无")]
    lines += [f"第三方（辅，官方披露优先；十亿美元）{label}：" + shown(series, "{:.2f}", last=5)
              for label, series in sorted(third_party.items())]
    first = Row("3", "3a", "收入环比增速、本季新增年化收入、宣传与 GAAP 差距", "新增年化收入绝对值环比下降；或差距持续扩大",
                max(added, default=""), "\n".join(lines), "环比增速：" + shown(growth, "{:+.1%}", last=6),
                result.verdict, result.basis + "（新增年化收入按 GAAP 季度收入×4）",
                quoted(context, "revenue.total", 2) + quoted(context, "revenue.run_rate", 1),
                ["“年化收入”用 GAAP 季度收入×4（与 1a.c 一致），还是公司自报或第三方运行率（目前期数对不齐，无法按季比较）",
                 "“差距持续扩大”按差距绝对值连续两季上升"])

    product = values(context, "revenue.product", "annual") | values(context, "revenue.product", "ytd_9m")
    second = Row("3", "3b", "非编程产品的单独披露", "一直不单独披露，或披露后增速低于整体",
                 reading="没有单独披露的产品收入" if not product else shown(product, "{:.2f}", BN),
                 verdict=EVIDENCE, basis="由监测里的模型判读",
                 sources=mentions(context, ("Cowork", "Claude Research", "Claude Security", "Claude for Financial")),
                 open_points=["文稿把“一直不单独披露”本身算恶化；招股书至今没有单独披露。本项只列证据，不进任何 E/R/A 规则"])
    structure = []
    for basis, label in (("annual", "全年"), ("ytd_6m", "上半年"), ("ytd_9m", "前九个月")):
        use, sub = values(context, "revenue.consumption", basis), values(context, "revenue.subscription", basis)
        structure += [f"{p} {label}：按量 {use[p] / BN:.2f} / 订阅 {sub[p] / BN:.2f}（订阅占 {sub[p] / (use[p] + sub[p]):.0%}）"
                      for p in sorted(use) if p in sub]
    top5 = values(context, "concentration.top5_share", "ytd_9m")
    third = Row("3", "3c", "收入结构与行业案例", "行业案例增长停滞",
                reading="\n".join(structure + [f"前五大客户占比（前九个月）{v:.0f}%" for v in top5.values()]),
                verdict=EVIDENCE, basis="由监测里的模型判读",
                sources=quoted(context, "revenue.subscription", 1)
                + mentions(context, ("financial services", "life sciences", "cybersecurity")))

    aa = context.products.artificial_analysis_model_indices(as_of=context.as_of)
    unread = ("SemiAnalysis GDPx", "Harvey LAB-AA", "APEX-Agents-AA")
    standing: dict[str, bool | None] = dict.fromkeys(unread)
    readings = []
    for key, label in (("finance_and_accounting_index", "AA 金融与会计指数"), ("legal_index", "AA 法律指数")):
        rows = [r for r in aa.get("rows") or [] if r.get(key) is not None]
        own = max((r for r in rows if r["lab_id"] == LAB), key=lambda r: r[key], default=None)
        rival = max((r for r in rows if r["lab_id"] in COMPETITOR_LABS), key=lambda r: r[key], default=None)
        standing[label] = own[key] >= rival[key] if own and rival else None
        if own and rival:
            readings.append(f"{label}：Anthropic {own['model_name']} {own[key]}，最高竞品 {rival['model_name']} "
                            f"{rival[key]}，差 {own[key] - rival[key]:+.1f}")
    result = majority_lost(standing)
    fourth = Row("3", "3d", "非编程领域评测", "多数有读数的评测上落后", str(aa.get("snapshot_date") or ""),
                 "\n".join(readings + [f"{name}：{UNCOVERED_REASON[name]}" for name in unread]),
                 "", result.verdict, result.basis, [str(aa.get("attribution") or "")],
                 ["已定（2026-12-02）：AA 金融与会计指数、法律指数纳入 3d", "差距很小时要不要设门槛"])
    return [first, second, third, fourth]


def mentions(context: Context, words: tuple[str, ...], each: int = 2) -> list[str]:
    """Where the newest prospectus mentions each word: character offset and the surrounding text."""
    rows = [r for r in context.disclosures() if r["form_type"] == "424B4"]
    if not rows:
        return []
    text = context.filing_text(rows[0]["document_id"])
    lower, out = text.lower(), []
    for word in words:
        starts, at = [], lower.find(word.lower())
        while at >= 0:
            starts.append(at)
            at = lower.find(word.lower(), at + len(word))
        out.append(f"424B4 “{word}” 出现 {len(starts)} 处" + "".join(
            f"；@{s}：{' '.join(text[max(s - 60, 0):s + 100].split())}" for s in starts[:each]))
    return out


def channel_share_trend(channel: dict[str, dict[str, float]], half_revenue: dict[str, float],
                        year_revenue: dict[str, float], single: dict[str, float],
                        revenue: dict[str, float]) -> str:
    """Marketplace share by half year (the second half is the year less the first), then the newest quarter."""
    parts = []
    for year in sorted({p[:4] for p in channel["ytd_6m"]}):
        first, full = f"{year}-06-30", f"{year}-12-31"
        parts.append(f"{year} 上半年 {channel['ytd_6m'][first] / half_revenue[first]:.0%}")
        if full in channel["annual"]:
            second = channel["annual"][full] - channel["ytd_6m"][first]
            parts.append(f"{year} 下半年 {second / (year_revenue[full] - half_revenue[first]):.0%}")
    if single and max(single) in revenue:
        parts.append(f"{max(single)} 单季 {single[max(single)] / revenue[max(single)]:.0%}")
    return "，".join(parts)


def question_4(context: Context) -> list[Row]:
    # 4a（竞品发布后份额回撤）已放弃（2026-12-03 用户决定）：E1、A4 改用 2a.d 的份额行，R7 只看 NRR
    channel = {}
    for basis in ("annual", "ytd_6m", "ytd_9m"):
        pct, total = values(context, "revenue.csp_marketplace_share", basis), values(context, "revenue.total", basis)
        channel[basis] = {p: pct[p] / 100 * total[p] for p in pct if p in total}
    revenue = quarterly(context, "revenue.total")
    single: dict[str, float] = {}
    for earlier, later in (("ytd_6m", "ytd_9m"), ("ytd_9m", "annual")):
        for period, amount in channel[later].items():
            if quarter_before(period) in channel[earlier]:
                single[period] = amount - channel[earlier][quarter_before(period)]
    result = fall_by_span(single)
    shares = channel_share_trend(channel, values(context, "revenue.total", "ytd_6m"),
                                 values(context, "revenue.total", "annual"), single, revenue)
    stated = "；".join(f"{p} {label} {a / BN:.2f}" for basis, label in
                      (("annual", "全年"), ("ytd_6m", "上半年"), ("ytd_9m", "前九个月"))
                      for p, a in sorted(channel[basis].items()))
    second = Row("4", "4b", "云市场渠道收入占比与两部分绝对额", "云渠道收入绝对额下降", max(single, default=""),
                 "累计云渠道额（十亿美元，占比×收入）：" + stated + "\n单季（相减得出）：" + "；".join(
                     f"{p} 云 {a / BN:.2f} / 其他 {(revenue[p] - a) / BN:.2f}（云占 {a / revenue[p]:.0%}）"
                     for p, a in sorted(single.items()) if p in revenue),
                 "云渠道占比（依赖度）：" + shares + "\n占比披露值取整到 1 个百分点，相减得出的单季额误差约 ±0.25",
                 result.verdict, result.basis, quoted(context, "revenue.csp_marketplace_share", 3),
                 ["已定（2026-12-03）：缺相邻季度时用能算出的最短口径；绝对额上升而占比下降是依赖渠道减少"])
    third = Row("4", "4c", "生态：带状态的嵌入", "核心合作方改用竞品作为默认模型", verdict=EVIDENCE,
                basis="由监测里的模型判读",
                sources=mentions(context, ("Claude Marketplace", "CrowdStrike", "Agent SDK", "Model Context Protocol")))
    nrr = values(context, "retention.net_revenue")
    grr = values(context, "retention.gross_revenue")
    changes = {p: nrr[p] - nrr[quarter_before(p)] for p in nrr if quarter_before(p) in nrr}
    result = either(("NRR 单季降幅扩大", drop_widening(nrr)), ("GRR 下降", latest_move(grr, direction=-1)))
    fourth = Row("4", "4d", "净收入留存（NRR）与总收入留存（GRR）", "单季降幅扩大；或 GRR 下降", max(nrr, default=""),
                 "NRR " + shown(nrr, "{:.0f}%") + ("；GRR " + shown(grr, "{:.0f}%") if grr else "；GRR 未披露"),
                 shown(changes, "{:+.0f} 个百分点"), result.verdict, result.basis,
                 quoted(context, "retention.net_revenue", 1))
    return [second, third, fourth]


QUESTIONS = {"1a": question_1a, "1b": question_1b, "2a": question_2a, "2b": question_2b, "3": question_3,
             "4": question_4}


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def render(rows: list[Row], *, today: date) -> str:
    out = [f"# ANT 指标核对表（数据读至 {today.isoformat()}）", "",
           "| 指标 | 期间 | 判定 | 依据 | 签字 |", "| --- | --- | --- | --- | --- |"]
    out += [f"| {r.indicator} {_cell(r.name)} | {r.period} | **{r.verdict}** | {_cell(r.basis)} | |" for r in rows]
    for row in rows:
        out += ["", f"## {row.indicator} {row.name}", "", f"- 恶化条件：{row.criterion}",
                f"- 判定：**{row.verdict}**（{row.basis}）"]
        if row.reading:
            out += ["- 读数：", *[f"  - {line}" for line in row.reading.split("\n")]]
        if row.trend:
            out += ["- 趋势与旁证：", *[f"  - {line}" for line in row.trend.split("\n")]]
        if row.sources:
            out += ["- 来源与原文：", *[f"  - {line}" for line in row.sources if line]]
        if row.open_points:
            out += ["- 需要你定：", *[f"  - {line}" for line in row.open_points]]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data-db", type=Path, default=ROOT / "var" / "data.sqlite")
    parser.add_argument("--artifacts", type=Path, default=ROOT / "var" / "data_artifacts")
    parser.add_argument("--question", action="append", choices=sorted(QUESTIONS))
    parser.add_argument("--as-of", help="ISO date; read only what was known by the end of that day (UTC)")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    as_of = datetime.fromisoformat(args.as_of).replace(hour=23, minute=59, second=59, tzinfo=UTC) if args.as_of else None
    context = Context(args.data_db, args.artifacts, as_of)
    rows = [row for key in (args.question or sorted(QUESTIONS)) for row in QUESTIONS[key](context)]
    text = (json.dumps([asdict(row) for row in rows], ensure_ascii=False, indent=2) + "\n"
            if args.format == "json" else render(rows, today=context.today))
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
