"""Thesis-monitor deterministic engine on synthetic inputs (change `ant-thesis-monitor` 2.1–2.6)."""

from __future__ import annotations

from datetime import date

import pytest

from ats.agents.thesis import engine, shapes
from ats.agents.thesis.engine import PriceCuts, Release, SeriesReading, Standing, Windows
from ats.agents.thesis.shapes import BAD, NONE, OK, SHORT
from ats.config import load_thesis_config

Q = ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
WEEKS = ["2026-10-05", "2026-10-12", "2026-10-19", "2026-10-26", "2026-11-02", "2026-11-09", "2026-11-16",
         "2026-11-23"]


def q(*values: float) -> dict[str, float]:
    return dict(zip(Q[-len(values):], values, strict=True))


class FakeInputs:
    def __init__(self, series=None, standing=None, windows=None, lead=None, releases=None, earnings=None,
                 lockups=None, cuts=None):
        self._series = series or {}
        self._standing = standing or {}
        self._windows = windows
        self._lead = lead
        self._releases = releases or []
        self._earnings = earnings or []
        self._lockups = lockups or []
        self._cuts = PriceCuts([]) if cuts is None else cuts
        self.asked: list[str] = []

    def series(self, name):
        self.asked.append(name)
        found = self._series.get(name, {})
        return found if isinstance(found, SeriesReading) else SeriesReading(found, [f"src:{name}"] if found else [])

    def standing(self, benchmarks):
        return Standing({b: self._standing.get(b) for b in benchmarks})

    def windows(self, benchmarks):
        return self._windows or Windows([], [])

    def rival_lead_days(self, benchmarks):
        return self._lead, []

    def evidence(self, indicator):
        return [f"证据：{indicator}"]

    def flagship_releases(self):
        return self._releases

    def earnings_stored(self):
        return self._earnings

    def flagship_price_cuts(self):
        return self._cuts

    def lockups(self):
        return self._lockups


@pytest.fixture(scope="module")
def config():
    return load_thesis_config("ANT")


def result_of(config, inputs, today=date(2026, 12, 3), previous_run=None):
    return engine.run(config, inputs, today=today, previous_run=previous_run)


def indicator(result, key):
    return next(i for i in result.indicators if i.key == key)


def rule(result, rule_id):
    return next(r for r in [*result.exits, *result.reduces, *result.adds] if r.id == rule_id)


# --------------------------------------------------------------------------- #
# 2.1 每种形状命中与不命中
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("check, expected", [
    (shapes.consecutive_moves(q(1, 2, 3), direction=1, periods=2), BAD),
    (shapes.consecutive_moves(q(1, 3, 2), direction=1, periods=2), OK),
    (shapes.consecutive_moves({"2026-07": 10, "2026-08": 9.8, "2026-09": 9.6, "2026-10": 9.55}, direction=-1,
                              periods=3, step="month", minimum_move=0.01), OK),       # 最后一月只降 0.5%
    (shapes.consecutive_moves({"2026-07": 10, "2026-08": 9.8, "2026-09": 9.6, "2026-10": 9.4}, direction=-1,
                              periods=3, step="month", minimum_move=0.01), BAD),
    (shapes.latest_move(q(5, 4), direction=-1), BAD),
    (shapes.latest_move(q(4, 5), direction=-1), OK),
    (shapes.growth_slowing(q(100, 130, 160), flat_counts=True), BAD),     # 30% → 23%
    (shapes.growth_slowing(q(100, 110, 130)), OK),
    (shapes.growth_by_span({"2025-06-30": 600, "2025-09-30": 950, "2026-06-30": 6000, "2026-09-30": 11900}), OK),
    (shapes.growth_by_span({"2025-06-30": 600, "2025-09-30": 950, "2026-06-30": 6000, "2026-09-30": 7000}), BAD),
    (shapes.drop_widening(q(900, 880, 840)), BAD),
    (shapes.drop_widening(q(900, 860, 840)), OK),
    (shapes.above_history(q(1, 3, 4)), BAD),
    (shapes.above_history(q(5, 3, 6)), OK),
    (shapes.window_mean_drop(dict(zip(WEEKS, [7, 7, 7, 7, 5, 5, 5, 5])), weeks=4, minimum_drop=1.0), BAD),
    (shapes.window_mean_drop(dict(zip(WEEKS, [7, 7, 7, 7, 6.5, 6.5, 6.5, 6.5])), weeks=4, minimum_drop=1.0), OK),
    (shapes.fall_by_span({"2025-09-30": 0.71, "2026-09-30": 6.81}), OK),
    (shapes.fall_by_span({"2026-06-30": 7.0, "2026-09-30": 6.81}), BAD),
    (shapes.deflation_accelerating({"2026-10": 10, "2026-11": 9.5, "2026-12": 8.5}), BAD),
    (shapes.deflation_accelerating({"2026-10": 10, "2026-11": 9, "2026-12": 8.5}), OK),
    (shapes.majority_lost({"a": False, "b": False, "c": True, "d": None}), BAD),
    (shapes.majority_lost({"a": True, "b": None}), OK),
    (shapes.any_lost({"AA": True, "Epoch": False, "GDPx": None}), BAD),
    (shapes.any_lost({"AA": True, "Epoch": True, "GDPx": None}), OK),
    (shapes.window_comparison([20, 30], [40]), BAD),
    (shapes.window_comparison([50], [40]), OK),
])
def test_every_shape_hits_and_misses(check, expected):
    assert check.verdict == expected


# --------------------------------------------------------------------------- #
# 2.2 未覆盖与历史不足
# --------------------------------------------------------------------------- #
def test_uncovered_is_not_normal_and_short_history_is_its_own_state():
    assert shapes.consecutive_moves({}, direction=1, periods=2).verdict == NONE
    assert shapes.consecutive_moves(q(1, 2), direction=1, periods=2).verdict == SHORT
    assert shapes.majority_lost({"a": None, "b": None}).verdict == NONE


def test_gap_in_quarters_breaks_the_run():
    broken = {"2025-09-30": 43.8, "2025-12-31": 52.1, "2026-09-30": 85.7}
    assert shapes.consecutive_moves(broken, direction=-1, periods=2).verdict == SHORT


def test_source_uncovered_reason_is_kept(config):
    inputs = FakeInputs(series={"gpu_rental_h100_monthly": SeriesReading({}, [], "最新一周的读数过旧")})
    found = indicator(result_of(config, inputs), "GPU 租价")
    assert found.verdict == NONE and "过旧" in found.basis


def test_uncovered_gpu_does_not_make_r2_hold(config):
    inputs = FakeInputs(series={"rpo_coverage": q(0.20, 0.18, 0.15)})
    assert rule(result_of(config, inputs), "R2").outcome == engine.HOLDS
    inputs = FakeInputs(series={"rpo_coverage": q(0.15)})
    assert rule(result_of(config, inputs), "R2").outcome == engine.UNDECIDED


def test_add_rule_with_an_uncovered_part_is_not_satisfied(config):
    inputs = FakeInputs(standing={"Terminal-Bench 4.1": True})          # 智能体评测第一，但领先窗口无读数
    found = rule(result_of(config, inputs), "A1")
    assert found.outcome == engine.UNSATISFIED


def test_fallback_is_used_while_the_primary_is_uncovered_or_short(config):
    proxy = q(0.10, 0.12, 0.15)
    inputs = FakeInputs(series={"inference_compute_share_proxy": proxy})
    found = indicator(result_of(config, inputs), "算力费用率")
    assert found.proxied and found.verdict == BAD and found.basis.startswith("【代理】")
    inputs = FakeInputs(series={"inference_compute_share": q(0.3, 0.2, 0.1), "training_compute_share": q(0.3, 0.2),
                                "revenue": q(10, 15, 25), "inference_compute_share_proxy": proxy})
    found = indicator(result_of(config, inputs), "算力费用率")
    assert not found.proxied and found.verdict != BAD


CUT = PriceCuts([{"date": "2026-11-09", "model": "Fable 5.2", "before": 10.4, "after": 8.32,
                  "kind": "新一代标价低于 Fable 5.1"}])
MARGIN = {"2026-06-30": 90, "2026-09-30": 85, "2026-12-31": 80, "2027-03-31": 75}


def test_margin_falls_counted_only_after_the_price_cut(config):
    found = indicator(result_of(config, FakeInputs(series={"inference_gross_margin": MARGIN}, cuts=CUT)), "推理毛利")
    assert found.verdict == BAD and "以 2026-09-30 为基期" in found.basis
    assert [p for p, _ in found.used] == ["2026-09-30", "2026-12-31", "2027-03-31"]
    early = {k: v for k, v in MARGIN.items() if k <= "2026-12-31"}        # 降价前的下降不算
    found = indicator(result_of(config, FakeInputs(series={"inference_gross_margin": early}, cuts=CUT)), "推理毛利")
    assert found.verdict == SHORT


def test_no_price_cut_means_the_margin_rule_does_not_apply(config):
    found = indicator(result_of(config, FakeInputs(series={"inference_gross_margin": MARGIN})), "推理毛利")
    assert found.verdict == OK and "没有降价" in found.basis


def test_missing_list_prices_leave_the_margin_uncovered(config):
    inputs = FakeInputs(series={"inference_gross_margin": MARGIN}, cuts=PriceCuts([], False, "没有读数"))
    assert indicator(result_of(config, inputs), "推理毛利").verdict == NONE


def test_quarter_end_before_a_cut():
    assert engine.quarter_end_before("2026-11-09") == "2026-09-30"
    assert engine.quarter_end_before("2026-09-30") == "2026-06-30"
    assert engine.quarter_end_before("2027-02-01") == "2026-12-31"


def test_judged_indicators_only_list_evidence(config):
    found = indicator(result_of(config, FakeInputs()), "生态嵌入")
    assert found.verdict == shapes.EVIDENCE and found.sources == ["证据：生态嵌入"]


def test_growth_slowing_name_only_for_the_new_revenue_part(config):
    inputs = FakeInputs(series={"new_annualized_revenue": q(10.76, 27.30, 21.60)})
    found = indicator(result_of(config, inputs), "新增年化收入")
    assert found.verdict == BAD and found.shown == "增长放缓"
    inputs = FakeInputs(series={"new_annualized_revenue": q(10, 20, 30), "runrate_gaap_gap": q(1, 2, 3)})
    assert indicator(result_of(config, inputs), "新增年化收入").shown == "恶化"


def test_readings_carry_periods_and_sources(config):
    inputs = FakeInputs(series={"commitment_cover": q(0.9, 0.95, 1.0)})
    found = indicator(result_of(config, inputs), "承诺付款压力")
    assert [p for p, _ in found.used] == Q[-3:]
    assert found.sources == ["src:commitment_cover"]


# --------------------------------------------------------------------------- #
# 2.3 领先窗口
# --------------------------------------------------------------------------- #
def test_window_matched_on_price_performance():
    rivals = [{"score": 66, "cost": 2.0, "on": "2026-11-20"}, {"score": 67, "cost": 0.5, "on": "2026-12-01"}]
    match = shapes.first_match("2026-11-09", 65.8, rivals, cost=1.0)
    assert match["days"] == 22 and match["cost_adjusted"]


def test_window_without_cost_is_marked():
    rivals = [{"score": 66, "cost": None, "on": "2026-11-20"}]
    match = shapes.first_match("2026-11-09", 65.8, rivals, cost=1.0)
    assert match["days"] == 11 and not match["cost_adjusted"]


def test_window_uncovered_without_benchmarks(config):
    found = indicator(result_of(config, FakeInputs()), "领先窗口")
    assert found.verdict == NONE


def test_open_window_already_as_long_as_the_previous_is_normal(config):
    inputs = FakeInputs(windows=Windows([24], [3], latest_open=True, cost_note="未做成本校正"))
    found = indicator(result_of(config, inputs), "领先窗口")
    assert found.verdict == OK and "未做成本校正" in found.basis


# --------------------------------------------------------------------------- #
# 2.4 份额
# --------------------------------------------------------------------------- #
FALL = dict(zip(WEEKS, [7, 7, 7, 7, 5, 5, 5, 5]))
FLAT = dict(zip(WEEKS, [6, 6, 6, 6, 6, 6, 6, 6]))
RAMP_UP = {"2026-07": 43.1, "2026-08": 43.4, "2026-09": 43.7, "2026-10": 44.8}


def test_any_share_falling_makes_the_share_part_of_e1_e3_hold(config):
    inputs = FakeInputs(series={"ramp_adoption_monthly": RAMP_UP, "openrouter_token_share_weekly": FALL}, lead=120)
    result = result_of(config, inputs)
    assert indicator(result, "OpenRouter 份额").verdict == BAD
    assert rule(result, "E1").outcome == engine.HOLDS
    assert rule(result, "A4").outcome == engine.UNSATISFIED


def test_no_share_falling_satisfies_a4(config):
    inputs = FakeInputs(series={"ramp_adoption_monthly": RAMP_UP, "openrouter_token_share_weekly": FLAT})
    assert rule(result_of(config, inputs), "A4").outcome == engine.SATISFIED


def test_spend_share_used_once_it_has_eight_weeks(config):
    inputs = FakeInputs(series={"ramp_adoption_monthly": RAMP_UP, "openrouter_token_share_weekly": FALL,
                                "openrouter_spend_share_weekly": FLAT})
    found = indicator(result_of(config, inputs), "OpenRouter 份额")
    assert found.verdict == OK and not found.proxied


def test_token_share_used_while_spend_share_is_uncovered(config):
    inputs = FakeInputs(series={"openrouter_token_share_weekly": FALL,
                                "openrouter_spend_share_weekly": dict(list(FLAT.items())[-3:])})
    found = indicator(result_of(config, inputs), "OpenRouter 份额")
    assert found.proxied and found.verdict == BAD


# --------------------------------------------------------------------------- #
# 2.5 E / R / A
# --------------------------------------------------------------------------- #
def _base(**extra):
    series = {"ramp_adoption_monthly": RAMP_UP, "openrouter_token_share_weekly": FLAT}
    series.update(extra)
    return series


@pytest.mark.parametrize("rule_id, hit, miss", [
    ("E1", {"series": _base(openrouter_token_share_weekly=FALL), "lead": 120},
     {"series": _base(openrouter_token_share_weekly=FALL), "lead": 10}),
    ("E2", {"series": _base(marginal_commitment_intensity=q(1, 3, 4), new_annualized_revenue=q(30, 20, 10))},
     {"series": _base(marginal_commitment_intensity=q(1, 3, 4), new_annualized_revenue=q(10, 20, 30))}),
    ("R1", {"series": _base(commitment_cover=q(0.9, 1.0, 1.1))},
     {"series": _base(commitment_cover=q(1.1, 1.0, 0.9), inference_compute_share=q(0.3, 0.2, 0.1),
                       training_compute_share=q(0.3, 0.2), revenue=q(10, 15, 25))}),
    ("R2", {"series": _base(rpo_coverage=q(0.2, 0.18, 0.15))},
     {"series": _base(rpo_coverage=q(0.15, 0.18, 0.2),
                       gpu_rental_h100_monthly={"2026-07": 2, "2026-08": 2.1, "2026-09": 2.2, "2026-10": 2.3})}),
    ("R3", {"standing": {"Terminal-Bench 4.1": False}}, {"standing": {"Terminal-Bench 4.1": True},
                                                              "windows": Windows([30], [3])}),
    ("R4", {"series": _base(customers_over_100k={"2025-06-30": 600, "2025-09-30": 950, "2026-06-30": 6000,
                                                  "2026-09-30": 7000},
                             ramp_adoption_monthly={"2026-07": 45, "2026-08": 44, "2026-09": 43, "2026-10": 42})},
     {"series": _base(customers_over_100k={"2025-06-30": 600, "2025-09-30": 950, "2026-06-30": 6000,
                                            "2026-09-30": 11900})}),
    ("R5", {"series": _base(cost_premium_monthly={"2026-11": 3.0, "2026-12": 2.0}, openrouter_token_share_weekly=FALL)},
     {"series": _base(cost_premium_monthly={"2026-11": 3.0, "2026-12": 4.0}, openrouter_token_share_weekly=FALL)}),
    ("R6", {"series": _base(new_annualized_revenue=q(10.76, 27.30, 21.60))},
     {"series": _base(new_annualized_revenue=q(10, 20, 30), runrate_gaap_gap=q(3, 2, 1))}),
    ("R7", {"series": _base(net_revenue_retention=q(900, 880, 840))},
     {"series": _base(net_revenue_retention=q(900, 860, 840), gross_revenue_retention=q(95, 96))}),
])
def test_exit_and_reduce_rules_hit_and_miss(config, rule_id, hit, miss):
    assert rule(result_of(config, FakeInputs(**hit)), rule_id).outcome == engine.HOLDS
    assert rule(result_of(config, FakeInputs(**miss)), rule_id).outcome == engine.FAILS


def test_e3_hits_after_a_price_cut_and_misses_without_a_fall(config):
    falling = _base(inference_gross_margin=MARGIN, openrouter_token_share_weekly=FALL)
    assert rule(result_of(config, FakeInputs(series=falling, cuts=CUT)), "E3").outcome == engine.HOLDS
    rising = _base(inference_gross_margin={"2026-09-30": 80, "2026-12-31": 82, "2027-03-31": 85},
                   openrouter_token_share_weekly=FALL)
    assert rule(result_of(config, FakeInputs(series=rising, cuts=CUT)), "E3").outcome == engine.FAILS


def test_add_rules_hit_and_miss(config):
    good = FakeInputs(series=_base(new_annualized_revenue=q(10, 20, 30), runrate_gaap_gap=q(3, 2, 1),
                                   marginal_commitment_intensity=q(4, 3, 2)),
                      standing={"Terminal-Bench 4.1": True}, windows=Windows([30], [3]))
    result = result_of(config, good)
    assert [rule(result, f"A{n}").outcome for n in range(1, 5)] == [engine.SATISFIED] * 4
    bad = FakeInputs(series=_base(new_annualized_revenue=q(10, 30, 20), marginal_commitment_intensity=q(1, 3, 4),
                                  openrouter_token_share_weekly=FALL),
                     standing={"Terminal-Bench 4.1": False}, windows=Windows([1], [3]))
    result = result_of(config, bad)
    assert [rule(result, f"A{n}").outcome for n in range(1, 6)] == [engine.UNSATISFIED] * 5


def test_a5_needs_every_reduce_rule_known_to_fail(config):
    result = result_of(config, FakeInputs(series=_base()))
    assert rule(result, "A5").outcome == engine.UNSATISFIED            # 多条减仓规则无法判定


def test_single_question_signal_is_only_recorded(config):
    result = result_of(config, FakeInputs(standing={"Terminal-Bench 4.1": False}))      # 只有 R3（模型领先）
    assert result.reduce_signal == "记录待复核" and result.reduce_questions == ["模型领先"]


def test_two_questions_make_a_notch_down_signal(config):
    inputs = FakeInputs(series=_base(new_annualized_revenue=q(10.76, 27.30, 21.60)),
                        standing={"Terminal-Bench 4.1": False})
    result = result_of(config, inputs)
    assert result.reduce_signal == "降档信号" and result.reduce_questions == ["收入增长", "模型领先"]


# --------------------------------------------------------------------------- #
# 2.6 复核点与加仓禁止窗口
# --------------------------------------------------------------------------- #
LOCKUP = [{"date": "2026-12-15", "days_before": 3, "days_after": 2}]


def test_no_add_before_first_quarterly_report(config):
    found = result_of(config, FakeInputs(earnings=[]), today=date(2026, 12, 3))
    assert found.no_add and found.no_add_reasons == ["首份季报入库前"]


def test_no_add_inside_the_lockup_window(config):
    inputs = FakeInputs(earnings=["2027-02-20"], lockups=LOCKUP)
    assert result_of(config, inputs, today=date(2026, 12, 12)).no_add
    assert result_of(config, inputs, today=date(2026, 12, 17)).no_add
    assert not result_of(config, inputs, today=date(2026, 12, 18)).no_add
    assert not result_of(config, inputs, today=date(2026, 12, 11)).no_add


def test_eight_weeks_after_a_release_is_a_review_point(config):
    inputs = FakeInputs(releases=[Release("GOOGLE", "gemini-4-argon", "Gemini 4 Argon", "2026-10-13")])
    found = result_of(config, inputs, today=date(2026, 12, 12), previous_run=date(2026, 12, 5))
    assert found.review_point and "Gemini 4 Argon" in found.review_reasons[0]


def test_earnings_stored_since_last_run_is_a_review_point(config):
    inputs = FakeInputs(earnings=["2027-02-20"])
    assert result_of(config, inputs, today=date(2027, 2, 20), previous_run=date(2027, 2, 13)).review_point
    assert not result_of(config, inputs, today=date(2027, 2, 27), previous_run=date(2027, 2, 20)).review_point


def test_outside_a_review_point_the_conclusion_is_watching(config):
    inputs = FakeInputs(series=_base(openrouter_token_share_weekly=FALL), lead=200)    # E1 成立
    found = result_of(config, inputs, today=date(2026, 12, 3), previous_run=date(2026, 11, 28))
    assert found.exit_signal and not found.review_point and found.conclusion == engine.WATCHING


def test_add_signal_in_a_window_is_not_executable(config):
    inputs = FakeInputs(series=_base(new_annualized_revenue=q(10, 20, 30), runrate_gaap_gap=q(3, 2, 1),
                                     marginal_commitment_intensity=q(4, 3, 2),
                                     commitment_cover=q(1.0, 0.9, 0.8), rpo_coverage=q(0.1, 0.2, 0.3),
                                     gpu_rental_h100_monthly={"2026-07": 2, "2026-08": 2.1, "2026-09": 2.2,
                                                              "2026-10": 2.3},
                                     inference_compute_share=q(0.3, 0.2, 0.1), training_compute_share=q(0.3, 0.2),
                                     revenue=q(10, 15, 25), customers_over_100k=q(100, 200, 400, 800),
                                     cost_premium_monthly={"2026-11": 3.0, "2026-12": 4.0},
                                     net_revenue_retention=q(900, 860, 840), gross_revenue_retention=q(95, 96)),
                        standing={"Terminal-Bench 4.1": True}, windows=Windows([30], [3]),
                        releases=[Release("GOOGLE", "g", "G", "2026-10-13")], lockups=LOCKUP,
                        earnings=["2026-11-19"])
    found = result_of(config, inputs, today=date(2026, 12, 12), previous_run=date(2026, 12, 5))
    assert found.add_signal, [(r.id, r.outcome, r.basis) for r in found.reduces + found.adds]
    assert found.conclusion.startswith("升档信号（不可执行")


def test_same_inputs_give_the_same_result(config):
    inputs = FakeInputs(series=_base(new_annualized_revenue=q(10.76, 27.30, 21.60)))
    assert result_of(config, inputs).to_dict() == result_of(config, inputs).to_dict()


def test_production_inputs_read_every_declared_series():
    from ats.agents.thesis.inputs import ProductionInputs
    from ats.schemas.thesis import SERIES

    assert {name for name in SERIES if not hasattr(ProductionInputs, f"_series_{name}")} == set()


def test_the_thesis_role_opens_no_repository_itself():
    """Checked on its own: the whole-tree guard test was already red and hid two imports here (2026-12-13)."""
    from ats.workflow.architecture_guards import scan_agents

    assert [v for v in scan_agents() if "/agents/thesis/" in v.module] == []


def test_readonly_products_record_no_snapshot_and_cannot_write(tmp_path):
    import sqlite3

    from ats.data.products.readonly import open_readonly_products
    from ats.data.stores.structured.repository import SQLiteStructuredRepository

    SQLiteStructuredRepository(tmp_path / "data.sqlite", artifact_root=tmp_path / "artifacts").close()
    products = open_readonly_products(data_db=tmp_path / "data.sqlite", artifacts=tmp_path / "artifacts")
    assert products.snapshot_manifest(consumer="x", purpose="y", as_of=None, rows=[]) is None
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        products.structured.conn.execute("CREATE TABLE t (a)")
