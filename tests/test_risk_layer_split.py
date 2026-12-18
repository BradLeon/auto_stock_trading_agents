"""Proportional layer attribution: one instrument split across layers (l1-model-layer-coverage 3.1)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from ats.risk import assess as risk_assess
from ats.risk import checks as risk_checks
from ats.schemas.decision import TradeDecision
from ats.schemas.instruments import InstrumentRiskMeta
from ats.schemas.portfolio import ExposureBreakdown, PortfolioSnapshot, Position

NOW = datetime.now(timezone.utc)

SECTOR = """name: demo
layers:
  - key: LA
    label: A层
    tickers: [{symbol: MU}]
  - key: LB
    label: B层
    tickers: [{symbol: TSM}]
  - key: LC
    label: C层
    tickers: [{symbol: NV}]
"""

RISK = """limits:
  max_position_pct: {max_position}
  max_single_order_usd: 100000000
sector_layer_caps:
  demo:
    LA: {{weight_cap: 0.25}}
    LB: {{weight_cap: 0.20}}
    LC: {{weight_cap: 0.99}}
instruments:
  GG:
    layer_split: {split}
"""
SPLIT = "{LA: 0.3, LB: 0.5, LC: 0.2}"


@pytest.fixture
def demo(tmp_path, monkeypatch):
    from ats.config import reset_config_cache

    def configure(*, split: str = SPLIT, max_position: float = 0.99):
        (tmp_path / "sectors").mkdir(exist_ok=True)
        (tmp_path / "settings.yaml").write_text("environment: paper\n", encoding="utf-8")
        (tmp_path / "risk.yaml").write_text(RISK.format(split=split, max_position=max_position), encoding="utf-8")
        (tmp_path / "sectors" / "demo.yaml").write_text(SECTOR, encoding="utf-8")
        monkeypatch.setenv("ATS_CONFIG_DIR", str(tmp_path))
        reset_config_cache()

    monkeypatch.setattr(risk_assess, "_prices", lambda syms: {})
    configure()
    yield configure
    reset_config_cache()


def _pos(sym, weight):
    mv = 1_000_000 * weight
    return Position(symbol=sym, sector="semis", sec_type="STK", qty=10, avg_cost=100.0, market_price=mv / 10,
                    market_value=mv, unrealized_pnl=0.0, weight=weight, beta=1.0)


def _pf(positions):
    return PortfolioSnapshot(as_of=NOW, net_liquidation=1_000_000,
                             cash=1_000_000 - sum(p.market_value for p in positions),
                             gross_exposure=sum(p.market_value for p in positions), daily_pnl=0.0,
                             positions=positions, exposure=ExposureBreakdown())


def _layers(review):
    return {layer.key: layer.weight for layer in review.chain_layers}


def test_a_split_instrument_adds_its_fraction_to_each_layer(demo):
    review = risk_assess.assess(_pf([_pos("GG", 0.20), _pos("MU", 0.05)]), sector="demo")

    assert _layers(review) == pytest.approx({"LA": 0.06 + 0.05, "LB": 0.10, "LC": 0.04})
    row = next(sl for sl in review.symbol_layers if sl.symbol == "GG")
    assert row.weight == pytest.approx(0.20) and row.split == {"LA": 0.3, "LB": 0.5, "LC": 0.2}
    assert row.label == "A层 30% / B层 50% / C层 20%"
    assert next(e for e in review.economic_exposures if e.economic_entity == "GG").layer == "LA+LB+LC"


def test_single_name_cap_still_counts_the_whole_symbol(demo):
    demo(max_position=0.35)
    review = risk_assess.assess(_pf([_pos("GG", 0.40)]), sector="demo")

    assert any(b.layer == "L1-单票" and "GG" in b.actual for b in review.breaches)
    assert review.directive and "GG" in review.directive.blocked_entities
    assert not any(layer.breached for layer in review.chain_layers if layer.key == "LA")   # 12% < 25%


def test_a_buy_that_overfills_one_layer_is_rejected_with_a_split_aware_boundary(demo):
    # LB: TSM 12% + GG 10% × 0.5 = 17%; buying $100k GG adds 5% → 22% > 20%.
    pf = _pf([_pos("GG", 0.10), _pos("TSM", 0.12)])
    result = risk_checks.review_revision([TradeDecision(symbol="GG", action="buy", notional_usd=100_000)],
                                         pf, sector="demo")

    assert result.verdict == "rejected"
    verdict = result.order_verdicts[0]
    assert any("LB" in v.rule_id for v in result.violations)
    # room left in LB is 3%; GG fills it at half its notional → $60,000
    assert verdict.max_allowed_notional == pytest.approx(60_000)
    ok = risk_checks.review_revision([TradeDecision(symbol="GG", action="buy", notional_usd=50_000)],
                                     pf, sector="demo")
    assert ok.verdict == "approved"


@pytest.mark.parametrize("split, message", [
    ("{LA: 0.3, LB: 0.5}", "sum to 1"),
    ("{LA: 1.2, LB: -0.2}", "positive"),
])
def test_a_split_that_is_not_a_partition_fails_to_load(demo, split, message):
    from ats.config import load_instrument_risk_registry

    demo(split=split)
    with pytest.raises(ValueError, match=message):
        load_instrument_risk_registry()


def test_a_split_naming_an_unknown_layer_fails_to_load(demo):
    from ats.config import load_instrument_risk_registry

    demo(split="{LA: 0.5, LZ: 0.5}")
    with pytest.raises(ValueError, match="unknown layers.*LZ"):
        load_instrument_risk_registry()


def test_split_and_explicit_key_are_exclusive():
    with pytest.raises(ValueError, match="exclusive"):
        InstrumentRiskMeta(layer_key="LA", layer_split={"LA": 1.0})
