"""Layer/sector review lineage follows only the risk.yaml sections they read."""

from __future__ import annotations

from pathlib import Path

import yaml

from ats.workflow import planning

BASE = {"limits": {"max_position_pct": 0.25}, "instruments": {"X": {"layer_key": "L1"}},
        "sector_layer_caps": {"s": {"L1": {"weight_cap": 0.1}}}, "layer_utilization": {"超配": 1.0}}


def _hash(tmp_path: Path, doc: dict) -> str:
    path = tmp_path / "risk.yaml"
    path.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    return planning._file_hash(path)


def test_editing_limits_or_instruments_does_not_change_the_lineage_hash(tmp_path):
    before = _hash(tmp_path, BASE)
    assert _hash(tmp_path, {**BASE, "limits": {"max_position_pct": 0.35}}) == before
    assert _hash(tmp_path, {**BASE, "instruments": {"Y": {"layer_key": "L2"}}}) == before


def test_editing_a_layer_ceiling_or_the_utilization_table_does_change_it(tmp_path):
    before = _hash(tmp_path, BASE)
    assert _hash(tmp_path, {**BASE, "sector_layer_caps": {"s": {"L1": {"weight_cap": 0.2}}}}) != before
    assert _hash(tmp_path, {**BASE, "layer_utilization": {"超配": 0.9}}) != before


def test_the_current_repo_file_hashes_its_lineage_sections():
    """Until 2026-12-07 the file kept the digest recorded before tiering. Raising the L1 ceiling to 15%
    (l1-model-layer-coverage 3.2) is a real change to what layer and sector reviews read, so the legacy alias
    no longer applies and the lineage is the hash of the sections themselves."""
    path = planning.REPO_ROOT / "config" / "risk.yaml"
    doc = planning._load_yaml(path)
    sections = planning._hash({k: doc[k] for k in planning.RISK_LINEAGE_KEYS if k in doc})
    assert planning._file_hash(path) == sections
    assert sections not in planning.RISK_LEGACY_DIGESTS
