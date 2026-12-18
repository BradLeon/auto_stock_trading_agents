"""Synthetic series for every trend shape of scripts/ant_indicator_check.py (ant-data-onboarding 13.1).

The point each case pins down: too few periods, a gap or a missing input never reads as "unchanged".
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ant_indicator_check.py"
spec = importlib.util.spec_from_file_location("ant_indicator_check", SCRIPT)
check = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = check
spec.loader.exec_module(check)

BAD, OK, SHORT, NONE = check.BAD, check.OK, check.SHORT, check.NONE
QUARTERS = ("2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")


def quarters(*values):
    return dict(zip(QUARTERS[-len(values):], values, strict=True))


def weeks(*values, last="2026-11-16"):
    end = check.date.fromisoformat(last)
    return {(end - check.timedelta(weeks=len(values) - 1 - n)).isoformat(): value for n, value in enumerate(values)}


def months(*values):
    keys = ["2026-10"]
    while len(keys) < len(values):
        keys.insert(0, check.month_before(keys[0]))
    return dict(zip(keys, values, strict=True))


def of(verdict):
    return check.Check(verdict, "x")


def test_period_steps_cross_year_ends():
    assert check.quarter_before("2026-03-31") == "2025-12-31"
    assert check.quarter_before("2026-09-30") == "2026-06-30"
    assert check.month_before("2026-01") == "2025-12"


@pytest.mark.parametrize(("series", "direction", "verdict"), [
    (quarters(1.0, 1.1, 1.2), 1, BAD),
    (quarters(1.0, 1.2, 1.1), 1, OK),
    (quarters(1.0, 1.1, 1.1), 1, OK),                    # unchanged is not a rise
    (quarters(0.3, 0.2, 0.1), -1, BAD),
    (quarters(0.3, 0.1, 0.2), -1, OK),
    (quarters(1.1, 1.2), 1, SHORT),                      # two periods are one change, two changes are needed
    ({"2026-09-30": 1.0}, 1, SHORT),
    ({}, 1, NONE),
])
def test_consecutive_quarterly_moves(series, direction, verdict):
    assert check.consecutive_moves(series, direction=direction, periods=2).verdict == verdict


def test_a_missing_quarter_breaks_the_run_instead_of_being_bridged():
    gapped = {"2025-09-30": 1.0, "2025-12-31": 1.1, "2026-06-30": 1.2, "2026-09-30": 1.3}
    result = check.consecutive_moves(gapped, direction=1, periods=2)
    assert result.verdict == SHORT
    assert [period for period, _ in result.used] == ["2026-06-30", "2026-09-30"]


def test_monthly_falls_need_three_changes_in_a_row():
    def falls(series):
        return check.consecutive_moves(series, direction=-1, periods=3, step=check.month_before, unit="个月").verdict

    assert falls(months(44, 43, 42, 41)) == BAD
    assert falls(months(44, 43, 42, 42.5)) == OK
    assert falls(months(43, 42, 41)) == SHORT


@pytest.mark.parametrize(("series", "direction", "verdict"), [
    (quarters(2.6, 27.3, 21.6), -1, BAD),
    (quarters(2.6, 10.8, 27.3), -1, OK),
    (quarters(1.0, 1.2), 1, BAD),
    ({"2026-09-30": 6.8}, -1, SHORT),
    ({"2025-12-31": 1.0, "2026-09-30": 0.5}, -1, SHORT),
    ({}, -1, NONE),
])
def test_latest_move_against_the_period_before(series, direction, verdict):
    assert check.latest_move(series, direction=direction).verdict == verdict


def test_growth_slowing_compares_two_growth_rates():
    assert check.growth_slowing(quarters(100, 200, 300)).verdict == BAD
    assert check.growth_slowing(quarters(100, 150, 300)).verdict == OK
    assert check.growth_slowing(quarters(100, 150, 225)).verdict == OK
    assert check.growth_slowing(quarters(100, 150, 225), flat_counts=True).verdict == BAD
    assert check.growth_slowing(quarters(100, 150)).verdict == SHORT
    assert check.growth_slowing(quarters(0, 150, 225)).verdict == SHORT
    assert check.growth_slowing({}).verdict == NONE


def test_drop_widening():
    assert check.drop_widening(quarters(900, 850, 750)).verdict == BAD
    assert check.drop_widening(quarters(900, 800, 750)).verdict == OK
    assert check.drop_widening(quarters(900, 800, 850)).verdict == OK
    assert check.drop_widening(quarters(900, 800)).verdict == SHORT
    assert check.drop_widening({}).verdict == NONE


def test_minimum_move_ignores_small_monthly_dips():
    months = {"2026-06": 100.0, "2026-07": 98.0, "2026-08": 96.0, "2026-09": 94.0}
    noisy = {"2026-06": 100.0, "2026-07": 99.5, "2026-08": 96.0, "2026-09": 94.0}
    kwargs = {"direction": -1, "periods": 3, "step": check.month_before, "unit": "个月"}
    assert check.consecutive_moves(months, minimum_move=0.01, **kwargs).verdict == BAD
    assert check.consecutive_moves(noisy, **kwargs).verdict == BAD
    assert check.consecutive_moves(noisy, minimum_move=0.01, **kwargs).verdict == OK


def test_above_history_uses_median_and_one_earlier_period_is_the_baseline():
    assert check.above_history(quarters(1.0, 2.0, 3.0, 4.0)).verdict == BAD
    assert check.above_history(quarters(1.0, 3.0, 4.0, 1.5)).verdict == OK
    assert check.above_history(quarters(1.0, 2.0, 3.0)).verdict == BAD
    assert check.above_history(quarters(2.0, 1.0, 3.0)).verdict == OK
    assert check.above_history(quarters(3.0, 4.0)).verdict == SHORT
    assert check.above_history({}).verdict == NONE


@pytest.mark.parametrize(("parts", "verdict"), [
    ((BAD, NONE), BAD),
    ((OK, OK), OK),
    ((OK, SHORT), SHORT),                                # a half that is unknown could still trigger
    ((OK, NONE), NONE),
    ((SHORT, NONE), SHORT),
    ((NONE, NONE), NONE),
])
def test_either_condition_is_normal_only_when_every_part_is_known_normal(parts, verdict):
    assert check.either(*[(str(n), of(v)) for n, v in enumerate(parts)]).verdict == verdict


@pytest.mark.parametrize(("parts", "verdict"), [
    ((BAD, BAD), BAD),
    ((OK, NONE), OK),                                    # one false half rules the combined condition out
    ((BAD, SHORT), SHORT),
    ((BAD, NONE), NONE),
    ((SHORT, NONE), NONE),
])
def test_both_condition(parts, verdict):
    assert check.both(*[(str(n), of(v)) for n, v in enumerate(parts)]).verdict == verdict


def test_four_week_means():
    assert check.window_means(weeks(6, 6, 6, 6, 5, 5, 5, 5)).verdict == BAD
    assert check.window_means(weeks(5, 5, 5, 5, 6, 6, 6, 6)).verdict == OK
    assert check.window_means(weeks(5, 5, 5, 5, 5, 5, 5, 5)).verdict == OK
    assert check.window_means(weeks(5, 5, 5, 5, 5, 5, 5)).verdict == SHORT
    assert check.window_means({}).verdict == NONE
    assert check.window_means(weeks(6, 6, 6, 6, 5.5, 5.5, 5.5, 5.5), minimum_drop=1.0).verdict == OK
    assert check.window_means(weeks(6, 6, 6, 6, 5, 5, 5, 5), minimum_drop=1.0).verdict == OK
    assert check.window_means(weeks(6, 6, 6, 6, 4.9, 4.9, 4.9, 4.9), minimum_drop=1.0).verdict == BAD
    holed = weeks(6, 6, 6, 6, 5, 5, 5, 5, 5)
    del holed["2026-10-26"]
    assert check.window_means(holed).verdict == SHORT


def test_majority_counts_only_benchmarks_with_a_current_reading():
    assert check.majority_lost({"a": False, "b": False, "c": False, "d": True}).verdict == BAD
    assert check.majority_lost({"a": True, "b": True, "c": None, "d": None}).verdict == OK
    assert check.majority_lost({"a": True, "b": None, "c": None, "d": None}).verdict == OK
    assert check.majority_lost({"a": False, "b": None, "c": None, "d": None}).verdict == BAD
    assert check.majority_lost({"a": True, "b": False, "c": None, "d": None}).verdict == OK     # half is not a majority
    assert check.majority_lost({"a": False, "b": False, "c": None, "d": None}).verdict == BAD
    assert check.majority_lost({"a": None, "b": None}).verdict == NONE


def test_growth_by_span_falls_back_to_year_on_year_when_a_quarter_is_missing():
    customers = {"2025-06-30": 600, "2025-09-30": 950, "2025-12-31": 1500, "2026-06-30": 6000, "2026-09-30": 11900}
    result = check.growth_by_span(customers)
    assert result.verdict == OK and "同比" in result.basis       # +900% → +1153%: not slowing
    slowing = dict(customers, **{"2026-09-30": 6600})
    assert check.growth_by_span(slowing).verdict == BAD           # +900% → +595%
    assert check.growth_by_span(quarters(100, 200, 300)).verdict == BAD          # the quarter-on-quarter span is used
    assert check.growth_by_span({"2026-09-30": 5, "2026-06-30": 4}).verdict == SHORT
    assert check.growth_by_span({}).verdict == NONE


def rival(on, score, cost=None):
    return {"on": on, "score": score, "cost": cost}


def test_first_match_takes_the_earliest_rival_at_or_above_the_score():
    rivals = [rival("2026-10-01", 70.0), rival("2026-09-11", 60.0), rival("2026-09-05", 59.9)]
    found = check.first_match("2026-09-01", 60.0, rivals)
    assert (found["days"], found["cost_adjusted"]) == (10, False)
    assert check.first_match("2026-09-01", 80.0, rivals) is None
    assert check.first_match("2026-09-01", 59.0, [rival("2026-08-01", 65.0)])["days"] == 0


def test_first_match_requires_no_dearer_cost_only_when_both_sides_have_one():
    rivals = [rival("2026-09-05", 65.0, cost=9.0), rival("2026-09-21", 65.0, cost=2.0)]
    adjusted = check.first_match("2026-09-01", 60.0, rivals, cost=3.0)
    assert (adjusted["days"], adjusted["cost_adjusted"]) == (20, True)
    assert check.first_match("2026-09-01", 60.0, rivals)["days"] == 4
    unpriced = check.first_match("2026-09-01", 60.0, [rival("2026-09-05", 65.0)], cost=3.0)
    assert (unpriced["days"], unpriced["cost_adjusted"]) == (4, False)


def test_window_comparison_uses_medians_and_never_compares_with_nothing():
    assert check.window_comparison([3, 5, 100], [10, 20]).verdict == BAD
    assert check.window_comparison([20], [10, 20]).verdict == OK
    assert check.window_comparison([], [87]).verdict == NONE
    assert check.window_comparison([3], []).verdict == NONE


def test_an_open_window_counts_as_at_least_the_days_so_far():
    assert check.window_comparison([23], [3], latest_open=True).verdict == OK      # already longer than last time
    assert check.window_comparison([2], [3], latest_open=True).verdict == SHORT    # may still grow: no verdict yet
    assert check.window_comparison([2], [3]).verdict == BAD                        # a closed window that was shorter


def test_deflation_accelerating():
    assert check.deflation_accelerating(months(10, 9, 7)).verdict == BAD
    assert check.deflation_accelerating(months(10, 8, 7.5)).verdict == OK
    assert check.deflation_accelerating(months(10, 11, 12)).verdict == OK
    assert check.deflation_accelerating(months(10, 9)).verdict == SHORT
    assert check.deflation_accelerating({}).verdict == NONE


def aa_row(lab, index, cost, *, flagship=False):
    return {"lab_id": lab, "model_name": f"{lab} {index}", "intelligence_index": index,
            "intelligence_index_cost_per_task": cost, "flagship": flagship}


def test_cost_premium_against_the_cheapest_rival_in_the_band():
    packet = {"rows": [aa_row("ANTHROPIC", 64.0, 20.0, flagship=True), aa_row("ANTHROPIC", 61.0, 8.0, flagship=True),
                       aa_row("OPENAI", 62.0, 4.0), aa_row("OPENAI", 61.0, 2.0), aa_row("GOOGLE", 50.0, 0.5)]}
    found = check.cost_premium(packet)
    assert (found["own"]["intelligence_index"], found["ratio"]) == (64.0, 10.0)
    like = {mine["intelligence_index"]: other and other["intelligence_index_cost_per_task"]
            for mine, other in found["like_for_like"]}
    assert like == {64.0: None, 61.0: 2.0}
    assert check.cost_premium({"rows": [aa_row("OPENAI", 62.0, 4.0)]}) is None


def test_third_party_agent_products_are_not_the_labs_own_model():
    def score(lab, model, value):
        return {"benchmark_id": "terminal_bench_4", "available": True, "lab_id": lab, "lab": lab,
                "model_name": model, "score": value, "known_at": "2026-11-20"}

    rows = [score("ANTHROPIC", "Agent w/ Claude", 80.0), score("ANTHROPIC", "Claude", 59.0),
            score("OPENAI", "GPT", 62.0)]
    assert check.lab_standing(rows, check.own_model)[0]["Terminal-Bench 4.1"] is False
    standing, _ = check.lab_standing(rows, lambda row: True)
    assert standing["Terminal-Bench 4.1"] is True
    assert standing["SWE-bench Pro"] is None                # no accepted source: never counted as held
    assert standing["OSWorld 2.0"] is None                  # dropped: its leaderboard lags the newest flagships
    assert check.lab_standing(rows[:1], lambda row: True)[0]["Terminal-Bench 4.1"] is None


def test_only_the_newest_method_version_of_a_benchmark_is_read():
    def score(lab, value, version):
        return {"benchmark_id": "terminal_bench_4", "available": True, "lab_id": lab, "lab": lab, "method_version": version,
                "model_name": lab, "score": value, "known_at": "2026-11-20"}

    rows = [score("ANTHROPIC", 64.85, "4.0"), score("OPENAI", 70.0, "4.0"),
            score("ANTHROPIC", 65.8, "4.1"), score("OPENAI", 62.1, "4.1")]
    assert [r["score"] for r in check.current_version_only(rows)] == [65.8, 62.1]
    assert check.lab_standing(rows, check.own_model)[0]["Terminal-Bench 4.1"] is True


def test_only_the_named_competitor_labs_count():
    def score(lab, model, value):
        return {"benchmark_id": "terminal_bench_4", "available": True, "lab_id": lab, "lab": lab,
                "model_name": model, "score": value, "known_at": "2026-11-20"}

    rows = [score("ANTHROPIC", "Claude", 65.0), score("GITHUB", "Copilot Fusion", 71.0), score("XAI", "Grok", 70.0),
            score("GOOGLE", "Gemini", 64.0)]
    standing, lines = check.lab_standing(rows, check.own_model)
    assert standing["Terminal-Bench 4.1"] is True
    assert all("Copilot" not in line and "Grok" not in line for line in lines)
    rows.append(score("MOONSHOT", "Kimi", 66.0))
    assert check.lab_standing(rows, check.own_model)[0]["Terminal-Bench 4.1"] is False


class StubRelease:
    def __init__(self, lab_id, model_id, name, released):
        self.lab_id, self.model_id, self.display_name = lab_id, model_id, name
        self.release_date, self.tier, self.status = check.date.fromisoformat(released), "general_flagship", "confirmed"


def lead_window_context(scores, releases, today):
    class Registry:
        def confirmed(self, lab_id=None, as_of=None):
            return [r for r in releases if lab_id in (None, r.lab_id)]

        def resolve(self, lab_id, names, as_of=None):
            return next((r for r in releases if r.lab_id == lab_id and r.model_id in names), None)

    class Products:
        def frontier_ai_capability_scores(self, as_of=None):
            return scores

    return type("Context", (), {"products": Products(), "registry": Registry(), "as_of": None,
                                "today": check.date.fromisoformat(today)})()


def test_lead_window_from_release_dates_with_an_open_latest_window():
    releases = [StubRelease("ANTHROPIC", "fable-5", "Fable 5", "2026-06-09"),
                StubRelease("ANTHROPIC", "fable-5.1", "Fable 5.1", "2026-09-01"),
                StubRelease("ANTHROPIC", "fable-5.2", "Fable 5.2", "2026-11-09"),
                StubRelease("OPENAI", "astra-6", "GPT-6 Astra", "2026-09-04"),
                StubRelease("OPENAI", "astra-6.2", "GPT-6.2 Astra", "2026-11-17"),
                StubRelease("GOOGLE", "carbon-4", "Gemini 4 Carbon", "2026-11-10"),
                StubRelease("GITHUB", "fusion", "Copilot Fusion", "2026-11-17")]

    def score(lab, model, value):
        return {"benchmark_id": "terminal_bench_4", "lab_id": lab, "model_release_id": model, "model_id": model,
                "model_name": model, "score": value, "cost_value": None, "available": True, "known_at": "2026-12-01"}

    scores = [score("ANTHROPIC", "fable-5", 44.0), score("ANTHROPIC", "fable-5.1", 57.6),
              score("ANTHROPIC", "fable-5.2", 65.8), score("OPENAI", "astra-6", 60.3),
              score("OPENAI", "astra-6.2", 62.1), score("GOOGLE", "carbon-4", 64.5),
              score("GITHUB", "fusion", 71.2)]                       # not a competitor: must not close the window
    row = check.lead_window(lead_window_context(scores, releases, "2026-12-02"))
    assert row.verdict == OK
    assert "至今 23 天" in row.basis and "上一代 3 天" in row.basis
    scores.append(score("GOOGLE", "carbon-4", 66.0))                  # a counted competitor reaches 65.8 a day later
    closed = check.lead_window(lead_window_context(scores, releases, "2026-12-02"))
    assert closed.verdict == BAD and "上一代 3 天 → 最新一代 1 天" in closed.basis


def disclosed(metric, period, value, basis="quarter"):
    return {"metric": metric, "period": period, "period_basis": basis, "bucket": "", "value": value}


class Disclosures:
    def __init__(self, rows):
        self.rows = rows

    def disclosures(self):
        return self.rows


def test_single_quarters_come_from_differences_of_year_to_date_figures():
    context = Disclosures([
        disclosed("revenue.total", "2025-06-30", 100, "ytd_6m"), disclosed("revenue.total", "2025-09-30", 180, "ytd_9m"),
        disclosed("revenue.total", "2025-12-31", 300, "annual"), disclosed("revenue.total", "2026-03-31", 150)])
    assert check.quarterly(context, "revenue.total") == {"2025-09-30": 80, "2025-12-31": 120, "2026-03-31": 150}


def test_a_stated_quarter_wins_over_a_difference():
    context = Disclosures([
        disclosed("m", "2025-09-30", 77), disclosed("m", "2025-06-30", 100, "ytd_6m"),
        disclosed("m", "2025-09-30", 180, "ytd_9m")])
    assert check.quarterly(context, "m") == {"2025-09-30": 77}


class QuestionThree:
    """Three quarters whose newly added revenue shrinks, and an AA snapshot where Anthropic trails on both indices."""

    as_of = None

    def __init__(self):
        self.rows = [disclosed("revenue.total", period, value) for period, value in
                     (("2026-03-31", 40), ("2026-06-30", 110), ("2026-09-30", 160))]
        self.products = self

    def disclosures(self):
        return self.rows

    def ratios(self):
        return []

    def frontier_labs_revenue_series(self, **_):
        return {}

    def artificial_analysis_model_indices(self, **_):
        own = {"lab_id": check.LAB, "model_name": "ours", "finance_and_accounting_index": 64.7, "legal_index": 63.3}
        rival = {"lab_id": "GOOGLE", "model_name": "theirs", "finance_and_accounting_index": 65.1, "legal_index": 63.8}
        return {"rows": [own, rival]}


def test_shrinking_additions_are_called_slowing_and_the_aa_indices_decide_the_non_coding_row(monkeypatch):
    monkeypatch.setattr(check, "quoted", lambda *_: [])
    monkeypatch.setattr(check, "mentions", lambda *_: [])
    rows = {row.indicator: row for row in check.question_3(QuestionThree())}
    assert rows["3a"].verdict == check.SLOWING == "增长放缓"
    assert f"新增年化收入环比下降：{check.SLOWING}" in rows["3a"].basis
    assert rows["3d"].verdict == check.BAD
    assert "5 项中 2 项有读数" in rows["3d"].basis


def test_a_fall_is_judged_year_on_year_when_the_adjacent_quarters_are_missing():
    series = {"2025-09-30": 0.71, "2025-12-31": 0.93, "2026-09-30": 6.81}
    result = check.fall_by_span(series)
    assert result.verdict == OK and "同比" in result.basis
    assert check.fall_by_span(series | {"2026-09-30": 0.5}).verdict == BAD
    assert check.fall_by_span(series | {"2026-06-30": 8.0}).verdict == BAD      # the adjacent quarter wins
    assert check.fall_by_span({"2026-09-30": 6.81}).verdict == SHORT
    assert check.fall_by_span({}).verdict == NONE


def test_marketplace_share_by_half_year_uses_the_year_less_the_first_half():
    channel = {"ytd_6m": {"2025-06-30": 44.0}, "annual": {"2025-12-31": 188.0}}
    text = check.channel_share_trend(channel, {"2025-06-30": 100.0}, {"2025-12-31": 400.0},
                                     {"2025-12-31": 40.0}, {"2025-12-31": 80.0})
    assert text == "2025 上半年 44%，2025 下半年 48%，2025-12-31 单季 50%"


class PriceContext:
    today = check.date(2026, 12, 2)


def test_price_basket_is_fixed_to_the_named_labs_and_never_gains_members_midway(monkeypatch):
    listed = {
        "2026-10-31": {"ANTHROPIC": 8.0, "OPENAI": 8.0, "GOOGLE": 2.0, "DEEPSEEK": 0.2},
        "2026-11-30": {"ANTHROPIC": 8.0, "OPENAI": 8.0, "GOOGLE": 2.0, "DEEPSEEK": 0.2, "ZAI": 1.0, "MOONSHOT": 1.0},
    }

    def fake(context, rows, lab, day):
        price = listed[day].get(lab)
        return None, ([{"input_price": price, "output_price": price}] if price is not None else [])

    monkeypatch.setattr(check, "flagship_price", fake)
    rows = [{"period": day} for day in listed]
    index = check.flagship_price_index(PriceContext(), rows, input_share=1.0)
    assert check.PRICE_LABS == ("ANTHROPIC", "OPENAI", "GOOGLE", "DEEPSEEK", "MOONSHOT")
    # ZAI is outside the basket; MOONSHOT only appears in the second month, so the compared basket excludes it
    assert index == {"2026-10": 5.0, "2026-11": 5.0}


def test_report_lists_every_row_with_an_empty_signature_cell():
    row = check.Row("1a", "1a.b", "name", "criterion", "2026-09-30", "a\nb", "", SHORT, "x | y")
    text = check.render([row], today=check.date(2026, 11, 29))
    assert "| 1a.b name | 2026-09-30 | **历史不足** | x \\| y | |" in text
    assert "  - b" in text
