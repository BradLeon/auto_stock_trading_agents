"""ANT in the tradable list, the L1 layer and the risk register (ant-data-onboarding 4.4, 4.5). Shipped config."""
import pytest

from ats.agents.sector import cross_section
from ats.config import (
    is_pead_target,
    load_instrument_risk_registry,
    load_pead_config,
    load_pead_global,
    load_risk_yaml_section,
    load_sector_config,
)

DIMS = {"arr_added": 0.25, "inference_margin": 0.20, "compute_cost_ratio": 0.15, "commitments": 0.15,
        "non_coding_revenue": 0.10, "nrr": 0.10, "large_customers": 0.05}


def layer(key):
    return load_sector_config("ai_hardware").layer_by_key(key)


def test_the_ant_scorecard_is_the_confirmed_one():
    config = load_pead_config("ANT")
    assert {dim.key: dim.weight for dim in config.scorecard_dims} == DIMS
    assert sum(dim.weight for dim in config.scorecard_dims) == pytest.approx(1.0)
    assert not config.fiscal_label                                  # derived from the calendar, never hand-kept
    assert [(link.symbol, link.role) for link in config.signal_chain] == [("GOOG", "peer")]


def test_ant_is_tradable_and_fits_one_calendar_run():
    assert is_pead_target("ANT")
    assert len(load_pead_global()["targets"]) <= 20                 # schedule_calendar.yaml symbols_per_run


def test_ant_is_an_l1_member_and_no_longer_a_private_name():
    app = layer("L1_app")
    assert [ticker.symbol for ticker in app.tickers] == ["GOOG", "ANT"]
    assert app.private == ["OpenAI"]
    assert "定价机制不同" in app.tickers[1].note
    # The ledger witness keeps the company name (identity split, design D1).
    witnesses = {w.entity for claim in app.claims for w in claim.witnesses}
    assert "ANTHROPIC" in witnesses and "ANT" not in witnesses


def test_the_l1_cap_applies_to_the_ant_position():
    registry = load_instrument_risk_registry()
    assert registry.resolve("ANT").layer_key == "L1_app"
    assert registry.resolve("GOOG").layer_key == "L2_cloud"
    assert load_risk_yaml_section("sector_layer_caps")["ai_hardware"]["L1_app"] == {"weight_cap": 0.10}


def test_before_its_first_report_ant_takes_no_share_of_the_layer_budget():
    rows = [cross_section.FactorRow(symbol="GOOG", market_cap=4e12, rev_growth=0.2, gross_margin=0.6),
            cross_section.FactorRow(symbol="ANT", market_cap=1e12)]          # no governed accounting yet
    cross_section.rank_cohort(rows, layer_cap=0.06)
    assert [(row.symbol, row.data_ok, round(row.weight, 4)) for row in rows] == [("GOOG", True, 0.06),
                                                                                ("ANT", False, 0.0)]
    assert not cross_section.cross_section_applies(rows)
