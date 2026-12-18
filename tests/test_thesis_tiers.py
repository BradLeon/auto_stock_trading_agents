"""Position tiers in the thesis config, checked against the layer's static cap (ant-decision-integration 3.1)."""

from __future__ import annotations

import shutil

import pytest
import yaml

from ats.config import REPO_ROOT, load_thesis_config


@pytest.fixture
def config_dir(tmp_path, monkeypatch):
    root = tmp_path / "config"
    (root / "thesis").mkdir(parents=True)
    shutil.copy(REPO_ROOT / "config/risk.yaml", root / "risk.yaml")
    monkeypatch.setenv("ATS_CONFIG_DIR", str(root))

    def write(tiers):
        doc = yaml.safe_load((REPO_ROOT / "config/thesis/ANT.yaml").read_text())
        doc.pop("tiers", None)
        if tiers is not None:
            doc["tiers"] = tiers
        (root / "thesis/ANT.yaml").write_text(yaml.safe_dump(doc, allow_unicode=True))
    return write


def test_tiers_within_the_l1_cap_load(config_dir):
    config_dir({"observe": 0.03, "standard": 0.06, "target": 0.09})
    assert load_thesis_config("ANT").tiers.standard == 0.06


def test_a_tier_above_the_layer_cap_fails_and_names_it(config_dir):
    config_dir({"observe": 0.03, "standard": 0.06, "target": 0.16})
    with pytest.raises(ValueError, match=r"L1_app static cap 15%: target 16.0%"):
        load_thesis_config("ANT")


def test_tiers_must_ascend(config_dir):
    config_dir({"observe": 0.06, "standard": 0.06, "target": 0.09})
    with pytest.raises(ValueError, match="ascend"):
        load_thesis_config("ANT")


def test_ant_ships_with_the_user_tiers():
    tiers = load_thesis_config("ANT").tiers           # user 2026-12-10
    assert (tiers.observe, tiers.standard, tiers.target) == (0.03, 0.06, 0.09)


def test_no_tiers_keeps_the_digest_the_runs_recorded(config_dir):
    config_dir(None)
    assert load_thesis_config("ANT").tiers is None
    assert load_thesis_config("ANT").digest() == "cf68cd144b2f1c9e"     # 2026-12-09 production runs
