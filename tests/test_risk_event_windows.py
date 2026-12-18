"""Lock-up windows and proxy beta / cluster in the risk gate (ant-decision-integration 4.1, 5.1)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from ats.risk import assess as risk_assess
from ats.risk import checks as risk_checks
from ats.schemas.decision import TradeDecision
from ats.schemas.portfolio import ExposureBreakdown, PortfolioSnapshot, Position

IN_WINDOW = datetime(2026, 12, 13, 15, tzinfo=timezone.utc)
OUTSIDE = datetime(2026, 12, 25, 15, tzinfo=timezone.utc)

SECTOR = """name: demo
layers:
  - key: LA
    label: A层
    tickers: [{symbol: ANT}, {symbol: NVDA}, {symbol: MU}]
"""

RISK = """limits:
  max_position_pct: 0.99
  max_single_order_usd: 100000000
  beta_cap: 9
  cluster_weight_cap: 0.99
sector_layer_caps:
  demo:
    LA: {{weight_cap: 0.99}}
event_windows:
  ANT:
    lockups:
      - {{date: 2026-12-16, days_before: 7, days_after: 7}}
      - {{date: 2027-01-20, days_before: 7, days_after: 7}}
instruments:
  ANTL: {{economic_entity: ANT, risk_symbol: ANT, exposure_multiplier: 2}}
{proxy}
"""
PROXY = """  ANT:
    proxy: {beta: 1.8, cluster_with: [NVDA], until_bars: 60}"""


def _closes(n: int, seed: float) -> list[float]:
    out, px = [], 100.0
    for i in range(n):
        px *= 1 + 0.01 * ((i * seed) % 7 - 3) / 3
        out.append(px)
    return out


@pytest.fixture
def demo(tmp_path, monkeypatch):
    from ats.config import reset_config_cache

    state = {"now": IN_WINDOW, "prices": {}, "betas": {}}

    def configure(*, proxy: str = PROXY):
        (tmp_path / "sectors").mkdir(exist_ok=True)
        (tmp_path / "settings.yaml").write_text("environment: paper\n", encoding="utf-8")
        (tmp_path / "risk.yaml").write_text(RISK.format(proxy=proxy), encoding="utf-8")
        (tmp_path / "sectors" / "demo.yaml").write_text(SECTOR, encoding="utf-8")
        monkeypatch.setenv("ATS_CONFIG_DIR", str(tmp_path))
        reset_config_cache()

    monkeypatch.setattr(risk_assess, "_now", lambda: state["now"])
    monkeypatch.setattr(risk_assess, "_prices",
                        lambda syms: {s: state["prices"][s] for s in syms if s in state["prices"]})
    configure()
    state["configure"] = configure
    yield state
    reset_config_cache()


def _pos(sym, weight, beta=None):
    mv = 1_000_000 * weight
    return Position(symbol=sym, sector="semis", sec_type="STK", qty=10, avg_cost=100.0, market_price=mv / 10,
                    market_value=mv, unrealized_pnl=0.0, weight=weight, beta=beta)


def _pf(positions):
    return PortfolioSnapshot(as_of=IN_WINDOW, net_liquidation=1_000_000,
                             cash=1_000_000 - sum(p.market_value for p in positions),
                             gross_exposure=sum(p.market_value for p in positions), daily_pnl=0.0,
                             positions=positions, exposure=ExposureBreakdown())


def _review(orders, positions):
    return risk_checks.review_revision(orders, _pf(positions), sector="demo")


BOOK = [_pos("ANT", 0.05, beta=1.5), _pos("NVDA", 0.10, beta=1.5), _pos("MU", 0.05, beta=1.5)]


# --- 4.1 lock-up window --------------------------------------------------------------------------------------
def test_a_buy_inside_the_window_is_rejected_with_its_bounds(demo):
    result = _review([TradeDecision(symbol="ANT", action="buy", notional_usd=10_000)], BOOK)

    assert result.verdict == "rejected"
    violation = next(v for v in result.violations if v.rule_id == "lockup_window")
    assert violation.entity == "ANT"
    assert "2026-12-09 至 2026-12-23" in violation.detail and "2026-12-16" in violation.detail


def test_a_sell_inside_the_window_is_not_touched(demo):
    result = _review([TradeDecision(symbol="ANT", action="trim", notional_usd=10_000)], BOOK)
    assert not [v for v in result.violations if v.rule_id == "lockup_window"]


def test_a_wrapper_mapped_to_the_name_is_rejected_too(demo):
    result = _review([TradeDecision(symbol="ANTL", action="buy", notional_usd=10_000)], BOOK)
    assert any(v.rule_id == "lockup_window" and v.entity == "ANT" for v in result.violations)


def test_other_names_and_days_outside_the_window_pass(demo):
    assert not [v for v in _review([TradeDecision(symbol="MU", action="buy", notional_usd=10_000)],
                                   BOOK).violations if v.rule_id == "lockup_window"]
    demo["now"] = OUTSIDE
    assert not [v for v in _review([TradeDecision(symbol="ANT", action="buy", notional_usd=10_000)],
                                   BOOK).violations if v.rule_id == "lockup_window"]


def test_the_review_lists_the_active_or_next_window(demo):
    review = risk_assess.assess(_pf(BOOK), sector="demo")
    assert [(w.date.isoformat(), w.active) for w in review.event_windows] == [("2026-12-16", True),
                                                                              ("2027-01-20", False)]
    assert "进行中" in review.event_windows[0].line() and "下一个" in review.event_windows[1].line()

    demo["now"] = OUTSIDE
    review = risk_assess.assess(_pf(BOOK), sector="demo")
    assert [(w.date.isoformat(), w.active) for w in review.event_windows] == [("2027-01-20", False)]


def test_windows_and_proxies_are_part_of_the_ruleset_version(demo):
    before = risk_checks.ruleset_version()
    demo["configure"](proxy="")
    assert risk_checks.ruleset_version() != before


# --- 5.1 proxy beta and cluster -----------------------------------------------------------------------------
def test_short_history_uses_the_proxy_beta_and_joins_the_proxy_cluster(demo):
    nvda, mu = _closes(250, 3), _closes(250, 5)
    demo["prices"] = {"ANT": _closes(13, 2), "NVDA": nvda, "MU": mu}
    review = risk_assess.assess(_pf([_pos("ANT", 0.05), _pos("NVDA", 0.10, 1.5), _pos("MU", 0.05, 1.5)]),
                                sector="demo")

    ant = next(e for e in review.economic_exposures if e.economic_entity == "ANT")
    assert ant.beta_contribution == pytest.approx(0.05 * 1.8)
    assert any("ANT" in c.members and "NVDA" in c.members for c in review.clusters)
    used = {(p.kind, p.applied) for p in review.proxies}
    assert used == {("beta", True), ("cluster", True)}
    assert "代理 beta 1.8" in next(p for p in review.proxies if p.kind == "beta").line()


def test_long_enough_history_switches_to_computed_values(demo):
    demo["prices"] = {"ANT": _closes(80, 2), "NVDA": _closes(250, 3), "MU": _closes(250, 5)}
    review = risk_assess.assess(_pf([_pos("ANT", 0.05), _pos("NVDA", 0.10, 1.5), _pos("MU", 0.05, 1.5)]),
                                sector="demo")

    ant = next(e for e in review.economic_exposures if e.economic_entity == "ANT")
    assert ant.beta_contribution == pytest.approx(0.05 * 1.0)      # no beta reading, no proxy: 1.0 as before
    assert {(p.kind, p.applied) for p in review.proxies} == {("beta", False), ("cluster", False)}
    assert "代理值停用" in next(p for p in review.proxies if p.kind == "beta").detail


def test_a_name_without_a_declared_proxy_keeps_the_existing_handling(demo):
    demo["configure"](proxy="")
    demo["prices"] = {"ANT": _closes(13, 2), "NVDA": _closes(250, 3), "MU": _closes(250, 5)}
    review = risk_assess.assess(_pf([_pos("ANT", 0.05), _pos("NVDA", 0.10, 1.5), _pos("MU", 0.05, 1.5)]),
                                sector="demo")

    assert review.proxies == []
    assert next(e for e in review.economic_exposures if e.economic_entity == "ANT").beta_contribution == \
        pytest.approx(0.05)
    assert not any("ANT" in c.members for c in review.clusters)
