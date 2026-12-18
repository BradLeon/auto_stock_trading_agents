"""Numeric deterioration shapes of the thesis monitor (design D2; task 2.1).

Each shape takes plain series ({period: value}) and returns a `Check`: a verdict, the wording of why, and the
(period, value) points it used.  The semantics are those the owner signed in the ANT indicator check
(`scripts/ant_indicator_check.py`, `ant-data-onboarding` 13.2–13.8); the script is kept separate on purpose so the
two can be compared.  A missing input is never read as "unchanged": no data is 未覆盖, too few comparable periods is
历史不足, and neither may become 正常 (task 2.2).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import pairwise
from statistics import median

BAD, OK, SHORT, NONE, EVIDENCE = "恶化", "正常", "历史不足", "未覆盖", "只列证据"
UNKNOWN = (SHORT, NONE)


@dataclass
class Check:
    verdict: str
    basis: str
    used: list = field(default_factory=list)
    hit_label: str = ""          # 只因某一部分命中时的叫法（例：增长放缓）

    @property
    def hit(self) -> bool:
        return self.verdict == BAD


# --------------------------------------------------------------------------- #
# Period steps
# --------------------------------------------------------------------------- #
def quarter_before(period: str) -> str:
    day = date.fromisoformat(period)
    first = date(day.year, day.month - 2, 1) if day.month > 2 else date(day.year - 1, day.month + 10, 1)
    return (first - timedelta(days=1)).isoformat()


def month_before(period: str) -> str:
    return (date.fromisoformat(period[:7] + "-01") - timedelta(days=1)).isoformat()[:7]


def week_before(period: str) -> str:
    return (date.fromisoformat(period) - timedelta(days=7)).isoformat()


STEPS = {"quarter": quarter_before, "month": month_before, "week": week_before}
UNITS = {"quarter": "季", "month": "个月", "week": "周"}


def run_ending_latest(series: dict[str, float], step) -> list[tuple[str, float]]:
    """The unbroken run of consecutive periods that ends at the newest one; a gap ends the run."""
    if not series:
        return []
    keys = [max(series)]
    while (earlier := step(keys[0])) in series:
        keys.insert(0, earlier)
    return [(key, series[key]) for key in keys]


def num(value: float) -> str:
    """A reading as a person reads it: 亿 for large amounts, thousands separated, else four significant digits."""
    if abs(value) >= 1e8:
        return f"{value / 1e8:,.1f} 亿"
    if abs(value) >= 1e4:
        return f"{value:,.0f}"
    return f"{value:.4g}"


def trail(points) -> str:
    """'2026-06-30 273.0 亿 → 2026-09-30 216.0 亿'."""
    return " → ".join(f"{period} {num(value)}" for period, value in points)


def delta(earlier: float, later: float) -> str:
    """'−57.0 亿（−20.9%）'; the percentage is left out when the base is zero."""
    diff = later - earlier
    sign = "+" if diff >= 0 else "−"
    pct = f"（{sign}{abs(diff / earlier):.1%}）" if earlier else ""
    return f"{sign}{num(abs(diff))}{pct}"


def _have(run) -> str:
    return f"（现有：{trail(run)}）" if run else ""


def _empty(series: dict) -> Check:
    return Check(NONE, "没有任何已发布读数")


# --------------------------------------------------------------------------- #
# Shapes
# --------------------------------------------------------------------------- #
def consecutive_moves(series: dict[str, float], *, direction: int, periods: int, step: str = "quarter",
                      minimum_move: float = 0.0) -> Check:
    """"连续 N 期上升/下降": N changes in a row ending at the newest period; `minimum_move` is relative (0.01 = 1%)."""
    if not series:
        return _empty(series)
    word, unit = ("上升" if direction > 0 else "下降"), UNITS[step]
    run = run_ending_latest(series, STEPS[step])
    if len(run) < periods + 1:
        return Check(SHORT, f"判定需要连续 {periods + 1} 期，现有连续 {len(run)} 期{_have(run)}", run)
    used = run[-(periods + 1):]
    floor = f"（每期幅度 ≥{minimum_move:.0%}）" if minimum_move else ""
    moved = all((later[1] - earlier[1]) * direction > abs(earlier[1]) * minimum_move
                for earlier, later in pairwise(used))
    if moved:
        return Check(BAD, f"连续 {periods} {unit}{word}{floor}：{trail(used)}", used)
    return Check(OK, f"最近 {periods} {unit}没有连续{word}{floor}：{trail(used)}", used)


def latest_move(series: dict[str, float], *, direction: int, step: str = "quarter") -> Check:
    """"环比上升/下降": the newest value against the period right before it."""
    if not series:
        return _empty(series)
    word = "上升" if direction > 0 else "下降"
    run = run_ending_latest(series, STEPS[step])
    if len(run) < 2:
        return Check(SHORT, f"需要相邻两期，现有连续 {len(run)} 期{_have(run)}", run)
    earlier, latest = run[-2], run[-1]
    moved = (latest[1] - earlier[1]) * direction > 0
    return Check(BAD if moved else OK, f"{latest[0]} 比 {earlier[0]} " + (word if moved else f"没有{word}")
                 + f"：{trail(run[-2:])}，变化 {delta(earlier[1], latest[1])}", run[-2:])


def growth_slowing(series: dict[str, float], *, step: str = "quarter", flat_counts: bool = False) -> Check:
    """"环比增速放缓"; `flat_counts` reads "没有同步加快", where an unchanged growth rate also counts."""
    if not series:
        return _empty(series)
    run = run_ending_latest(series, STEPS[step])
    if len(run) < 3:
        return Check(SHORT, f"比较两个环比增速需要连续 3 期，现有连续 {len(run)} 期{_have(run)}", run)
    (_, a), (_, b), (_, c) = run[-3:]
    if a <= 0 or b <= 0:
        return Check(SHORT, "基数为零或负数，增速没有意义", run[-3:])
    before, now = b / a - 1, c / b - 1
    bad = now <= before if flat_counts else now < before
    return Check(BAD if bad else OK, f"环比增速 {before:+.1%} → {now:+.1%}（{trail(run[-3:])}）", run[-3:])


def growth_by_span(series: dict[str, float], *, spans=((1, "环比"), (2, "半年"), (4, "同比"))) -> Check:
    """"增速放缓" on the shortest span (quarter, half-year, year) both growth rates can be computed for."""
    if not series:
        return _empty(series)
    latest = max(series)

    def back(key: str, quarters: int) -> str:
        for _ in range(quarters):
            key = quarter_before(key)
        return key

    def rate(key: str, quarters: int) -> float | None:
        then, now = series.get(back(key, quarters)), series.get(key)
        return None if not then or not now or then <= 0 else now / then - 1

    lines, chosen = [], None
    for quarters, name in spans:
        before, now = rate(quarter_before(latest), quarters), rate(latest, quarters)
        if before is None or now is None:
            lines.append(f"{name}：缺少 {back(latest, quarters)} 或 {back(quarter_before(latest), quarters)} 的值，算不出")
            continue
        lines.append(f"{name}增速 {before:+.1%} → {now:+.1%}")
        chosen = chosen or (name, before, now)
    if chosen is None:
        return Check(SHORT, "；".join(lines))
    name, before, now = chosen
    used = [(k, series[k]) for k in sorted(series)]
    return Check(BAD if now < before else OK, f"按{name}口径：{before:+.1%} → {now:+.1%}；各口径：" + "；".join(lines),
                 used)


def drop_widening(series: dict[str, float], *, step: str = "quarter") -> Check:
    """"单季降幅扩大": the newest change is a fall and a larger one than the change before it."""
    if not series:
        return _empty(series)
    run = run_ending_latest(series, STEPS[step])
    if len(run) < 3:
        return Check(SHORT, f"比较两个单季变化需要连续 3 期，现有连续 {len(run)} 期{_have(run)}", run)
    (_, a), (_, b), (_, c) = run[-3:]
    before, now = b - a, c - b
    return Check(BAD if now < 0 and now < before else OK,
                 f"单季变化 {delta(a, b)} → {delta(b, c)}（{trail(run[-3:])}）", run[-3:])


def above_history(series: dict[str, float], *, periods: int = 2, minimum_history: int = 1,
                  step: str = "quarter") -> Check:
    """"持续高于历史水平": the newest `periods` all above the median of every earlier published value."""
    if not series:
        return _empty(series)
    run = run_ending_latest(series, STEPS[step])
    earlier = [value for key, value in sorted(series.items()) if len(run) >= periods and key < run[-periods][0]]
    if len(run) < periods or len(earlier) < minimum_history:
        return Check(SHORT, f"需要最近连续 {periods} 期和此前至少 {minimum_history} 期，现有共 {len(series)} 期"
                            f"{_have(sorted(series.items()))}", run)
    middle = median(earlier)
    above = all(value > middle for _, value in run[-periods:])
    return Check(BAD if above else OK,
                 f"此前各期中位数 {num(middle)}，最近 {periods} 期" + ("都高于" if above else "没有都高于")
                 + f"：{trail(run[-periods:])}", run[-periods:])


def window_mean_drop(weekly: dict[str, float], *, weeks: int = 4, minimum_drop: float = 0.0) -> Check:
    """"最近 4 周均值对比前 4 周": a fall of more than `minimum_drop` percentage points counts."""
    if not weekly:
        return Check(NONE, "没有任何完整周读数")
    run = run_ending_latest(weekly, week_before)
    if len(run) < 2 * weeks:
        return Check(SHORT, f"需要连续 {2 * weeks} 个完整周，现有 {len(run)} 周", run)
    prior = sum(value for _, value in run[-2 * weeks:-weeks]) / weeks
    recent = sum(value for _, value in run[-weeks:]) / weeks
    floor = f"，下降需超过 {minimum_drop:g} 个百分点" if minimum_drop else ""
    return Check(BAD if prior - recent > minimum_drop else OK,
                 f"前 {weeks} 周均值 {prior:.2f} → 最近 {weeks} 周 {recent:.2f}（{recent - prior:+.2f}{floor}）",
                 run[-2 * weeks:])


def fall_by_span(series: dict[str, float],
                 spans: tuple[tuple[int, str], ...] = ((1, "环比"), (2, "半年"), (4, "同比"))) -> Check:
    """"绝对额下降" on the finest span the latest quarter can be compared over."""
    if not series:
        return _empty(series)
    latest = max(series)
    for quarters, name in spans:
        earlier = latest
        for _ in range(quarters):
            earlier = quarter_before(earlier)
        if earlier in series:
            fell = series[latest] < series[earlier]
            return Check(BAD if fell else OK, f"按{name}口径：{latest} 比 {earlier} " + ("下降" if fell else "没有下降")
                         + f"：{trail([(earlier, series[earlier]), (latest, series[latest])])}，"
                           f"变化 {delta(series[earlier], series[latest])}",
                         [(earlier, series[earlier]), (latest, series[latest])])
    return Check(SHORT, "最新一期没有可比的环比、半年或同比读数", [(latest, series[latest])])


def deflation_accelerating(index: dict[str, float]) -> Check:
    """"通缩加速": prices fell in the newest month and fell faster than in the month before."""
    if not index:
        return Check(NONE, "没有任何整月读数")
    run = run_ending_latest(index, month_before)
    if len(run) < 3:
        return Check(SHORT, f"比较两个月度跌幅需要连续 3 个整月，现有 {len(run)} 个", run)
    (_, a), (_, b), (_, c) = run[-3:]
    before, now = b / a - 1, c / b - 1
    return Check(BAD if now < 0 and now < before else OK, f"月环比 {before:+.1%} → {now:+.1%}（{trail(run[-3:])}）",
                 run[-3:])


def new_high(series: dict[str, float]) -> Check:
    """"创新高": the newest value above every earlier one (A2).  BAD here means the condition holds."""
    if not series:
        return _empty(series)
    if len(series) < 2:
        return Check(SHORT, "只有一期，无从比较", sorted(series.items()))
    latest = max(series)
    best_before = max(v for k, v in series.items() if k != latest)
    holds = series[latest] > best_before
    best_at = max((k for k in series if k != latest), key=lambda k: series[k])
    return Check(BAD if holds else OK, f"{latest} {num(series[latest])}，此前最高 {best_at} {num(best_before)}",
                 sorted(series.items()))


def majority_lost(standing: dict[str, bool | None]) -> Check:
    """"在多数评测上失去第一" over the benchmarks that have a current reading; the rest are left out of the count."""
    covered = {name: first for name, first in standing.items() if first is not None}
    lost = [name for name, first in covered.items() if first is False]
    held = [name for name, first in covered.items() if first]
    detail = (f"{len(standing)} 项中 {len(covered)} 项有读数：保持第一 {len(held)}、失去第一 {len(lost)}；"
              f"无读数 {len(standing) - len(covered)} 项不计入分母")
    if not covered:
        return Check(NONE, detail)
    return Check(BAD if len(lost) * 2 > len(covered) else OK, detail, lost or held)


def any_lost(standing: dict[str, bool | None]) -> Check:
    """"跌出第一": any covered ranking not first."""
    covered = {name: first for name, first in standing.items() if first is not None}
    if not covered:
        return Check(NONE, "所列排名都没有读数")
    lost = [name for name, held in covered.items() if not held]
    missing = len(standing) - len(covered)
    return Check(BAD if lost else OK, (f"{'、'.join(lost)} 不是第一" if lost else f"{'、'.join(covered)} 排第一")
                 + (f"（{missing} 项未覆盖）" if missing else ""), lost or list(covered))


def window_comparison(latest: list[int], previous: list[int], *, latest_open: bool = False,
                      cost_note: str = "") -> Check:
    """"窗口比上一代缩短": median days across the benchmarks of each generation (design D5).

    A window nobody has closed yet counts as at least the days elapsed: already reaching the previous generation's
    window is not shorter; still below it, the window may grow, so nothing can be said yet.
    """
    if not latest or not previous:
        return Check(NONE, f"{'最新一代' if not latest else '上一代'}没有任何可算窗口的评测")
    now, before = median(latest), median(previous)
    tail = f"；{cost_note}" if cost_note else ""
    if latest_open:
        if now >= before:
            return Check(OK, f"上一代 {before:g} 天；最新一代至今 {now:g} 天仍无竞品追平，已不短于上一代{tail}")
        return Check(SHORT, f"上一代 {before:g} 天；最新一代至今 {now:g} 天仍无竞品追平，窗口还可能拉长{tail}")
    return Check(BAD if now < before else OK, f"上一代 {before:g} 天 → 最新一代 {now:g} 天{tail}")


def first_match(released: str, score: float, rivals: list[dict], *, cost: float | None = None) -> dict | None:
    """The first competitor entry at or above `score`; with costs on both sides it must also be no dearer."""
    matches = [rival for rival in rivals
               if rival["score"] >= score and (cost is None or rival.get("cost") is None or rival["cost"] <= cost)]
    if not matches:
        return None
    best = min(matches, key=lambda rival: rival["on"])
    days = (date.fromisoformat(best["on"]) - date.fromisoformat(released)).days
    return {**best, "days": max(days, 0), "cost_adjusted": cost is not None and best.get("cost") is not None}


def either(parts: list[tuple[str, Check]]) -> Check:
    """"甲；或乙": one deteriorating part is enough; normal only when every part is known to be normal."""
    detail = "；".join(f"{name}：{check.verdict}（{check.basis}）" for name, check in parts)
    found = [check.verdict for _, check in parts]
    used = [point for _, check in parts for point in check.used]
    if BAD in found:
        hitting = [check for _, check in parts if check.verdict == BAD]
        label = hitting[0].hit_label if len(hitting) == 1 else ""
        return Check(BAD, detail, used, label)
    if all(v == OK for v in found):
        return Check(OK, detail, used)
    return Check(SHORT if SHORT in found else NONE, detail, used)


def both(parts: list[tuple[str, Check]]) -> Check:
    """"甲同时乙": ruled out by any normal part; deteriorating only when every part is deteriorating."""
    detail = "；".join(f"{name}：{check.verdict}（{check.basis}）" for name, check in parts)
    found = [check.verdict for _, check in parts]
    used = [point for _, check in parts for point in check.used]
    if OK in found:
        return Check(OK, detail, used)
    if all(v == BAD for v in found):
        return Check(BAD, detail, used)
    return Check(NONE if NONE in found else SHORT, detail, used)
