"""Unit tests for allocation policy loading, governance, and risk ruleset integration (tasks 2.1-2.3)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
import yaml

from ats.allocation.policy import (
    AllocationPolicy,
    PolicyValidationError,
    classify_change,
    get_active_policy,
    load_policy_file,
    policy_as_of,
    sync_policy,
)
from ats.memory import bound_store
from ats.memory.store import TradingMemory
from ats.risk import checks as risk_checks


def _store(tmp_path) -> TradingMemory:
    return TradingMemory(tmp_path / "policy.sqlite")


def _base_policy(**overrides) -> AllocationPolicy:
    base = load_policy_file()
    data = base.model_dump()
    for k, v in overrides.items():
        if isinstance(v, dict) and isinstance(data.get(k), dict):
            data[k] = {**data[k], **v}
        else:
            data[k] = v
    return AllocationPolicy.model_validate(data)


def test_repo_allocation_yaml_defaults():
    pol = load_policy_file()
    assert pol.mode == "shadow"
    assert pol.targets.core == pytest.approx(0.30)
    assert pol.targets.defensive == pytest.approx(0.20)
    assert pol.targets.satellite == pytest.approx(0.50)
    assert pol.defensive_weights == {"IEF": 0.50, "GLD": 0.50}
    assert pol.exposure_limits.max_leverage_defensive == pytest.approx(1.0)
    assert pol.exposure_limits.max_leverage_core == pytest.approx(3.0)
    assert pol.exposure_limits.max_leverage_satellite == pytest.approx(2.0)
    assert pol.exposure_limits.max_total_exposure == pytest.approx(2.0)
    assert pol.exposure_limits.allow_defensive_leverage is False
    assert pol.bands.structural_band_rel == pytest.approx(0.10)
    assert pol.bands.execution_band_pp == pytest.approx(0.10)
    assert pol.bands.risk_tolerance_pp == pytest.approx(0.02)
    assert pol.volatility.target_mode == "rolling_median_52w"
    assert pol.volatility.median_lookback_days == 252
    assert pol.volatility.target_annual == pytest.approx(0.12)
    assert pol.volatility.target_annual_core == pytest.approx(0.12)
    assert pol.volatility.target_annual_satellite == pytest.approx(0.12)
    assert pol.floor.ratio == pytest.approx(0.70)
    assert pol.floor.multiplier == pytest.approx(5.0)
    assert pol.floor.lookback_days == 364
    assert pol.floor.start_date == "2026-12-18"
    assert "BRK-B" not in pol.layers.cash_equivalents
    assert set(pol.layers.cash_equivalents) == {"SGOV", "SHV"}


def test_invalid_targets_sum_retains_previous_active_version(tmp_path):
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    r0 = sync_policy(store, candidate_policy=_base_policy(), now=t0, current_drawdown_frac=0.0)
    assert r0["status"] == "activated"
    v1_id = r0["active"]["version_id"]

    bad_file = tmp_path / "bad_allocation.yaml"
    bad_raw = _base_policy().model_dump()
    bad_raw["targets"] = {"core": 0.40, "defensive": 0.20, "satellite": 0.50}  # sum = 1.10
    bad_file.write_text(yaml.safe_dump(bad_raw, allow_unicode=True), encoding="utf-8")

    with pytest.raises(PolicyValidationError):
        load_policy_file(bad_file)

    r_bad = sync_policy(store, candidate_path=bad_file, now=t0 + timedelta(hours=1), current_drawdown_frac=0.0)
    assert r_bad["status"] == "invalid"
    assert r_bad["active"]["version_id"] == v1_id
    assert get_active_policy(store)["version_id"] == v1_id


def test_change_without_reason_cannot_activate(tmp_path):
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    sync_policy(store, candidate_policy=_base_policy(), now=t0, current_drawdown_frac=0.0)

    tighter_no_reason = _base_policy(
        targets={"core": 0.30, "defensive": 0.30, "satellite": 0.40},
        change_reason="   ",
    )
    res = sync_policy(store, candidate_policy=tighter_no_reason, now=t0 + timedelta(hours=1), current_drawdown_frac=0.0)
    assert res["status"] == "rejected_no_reason"
    assert get_active_policy(store)["policy"].targets.satellite == pytest.approx(0.50)


def test_governance_tighten_loosen_cooldown_drawdown_and_edge_cases(tmp_path):
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc)  # Monday
    v1 = sync_policy(store, candidate_policy=_base_policy(), now=t0, current_drawdown_frac=0.0)["active"]
    assert v1["version_no"] == 1

    # 1. Tighten takes effect immediately: lower satellite 50% -> 40%, raise defensive 20% -> 30%
    t1 = t0 + timedelta(hours=1)
    tighter = _base_policy(
        targets={"core": 0.30, "defensive": 0.30, "satellite": 0.40},
        change_reason="降低卫星仓位至 40%",
    )
    r_tight = sync_policy(store, candidate_policy=tighter, now=t1, current_drawdown_frac=0.12)
    assert r_tight["status"] == "activated"
    assert r_tight["direction"] == "tighten"
    assert r_tight["active"]["policy"].targets.satellite == pytest.approx(0.40)

    # Historical query retrieves v1 as of t0 and v2 as of t1.
    assert policy_as_of(store, t0)["version_id"] == v1["version_id"]
    assert policy_as_of(store, t1)["version_id"] == r_tight["active"]["version_id"]

    # 2. Loosen during 12% drawdown (> 10% threshold) is held pending even after 48h!
    t2 = t1 + timedelta(hours=1)
    looser = _base_policy(
        targets={"core": 0.30, "defensive": 0.10, "satellite": 0.60},
        change_reason="提高卫星目标至 60%",
    )
    r_pend = sync_policy(store, candidate_policy=looser, now=t2, current_drawdown_frac=0.12)
    assert r_pend["status"] == "pending"
    assert r_pend["direction"] == "loosen"
    assert get_active_policy(store)["policy"].targets.satellite == pytest.approx(0.40)

    # After 24h (still in cooldown) with 0% drawdown -> still pending.
    r_24h = sync_policy(store, candidate_policy=looser, now=t2 + timedelta(hours=24), current_drawdown_frac=0.0)
    assert r_24h["status"] == "pending"
    assert "冷静期未满" in r_24h["block_reason"]

    # After 48h with 12% drawdown -> still pending because drawdown > 10%.
    r_48h_dd = sync_policy(store, candidate_policy=looser, now=t2 + timedelta(hours=48), current_drawdown_frac=0.12)
    assert r_48h_dd["status"] == "pending"
    assert "放宽禁止阈值" in r_48h_dd["block_reason"]

    # After 49h with 5% drawdown (<= 10%) -> activates!
    r_49h_ok = sync_policy(store, candidate_policy=looser, now=t2 + timedelta(hours=49), current_drawdown_frac=0.05)
    assert r_49h_ok["status"] == "activated"
    assert r_49h_ok["direction"] == "loosen"
    assert r_49h_ok["active"]["policy"].targets.satellite == pytest.approx(0.60)


def test_governance_classification_mixed_lookback_mode_and_leverage():
    base = _base_policy()

    # One tighten + one loosen -> loosen (lower vol target + raise satellite target)
    mixed = _base_policy(
        volatility={"target_annual": 0.10},
        targets={"core": 0.25, "defensive": 0.20, "satellite": 0.55},
    )
    assert classify_change(base, mixed)[0] == "loosen"

    # Shortening lookback window -> loosen; lengthening -> tighten
    shorter = _base_policy(floor={"lookback_days": 180})
    longer = _base_policy(floor={"lookback_days": 728})
    assert classify_change(base, shorter)[0] == "loosen"
    assert classify_change(base, longer)[0] == "tighten"

    # Mode shadow -> enforce = tighten; enforce -> shadow = loosen
    enforced = _base_policy(mode="enforce")
    assert classify_change(base, enforced)[0] == "tighten"
    assert classify_change(enforced, base)[0] == "loosen"

    # Leverage / exposure cap: raising = loosen, lowering = tighten
    higher_lev = _base_policy(exposure_limits={"max_leverage_core": 4.0})
    lower_lev = _base_policy(exposure_limits={"max_leverage_satellite": 1.5})
    assert classify_change(base, higher_lev)[0] == "loosen"
    assert classify_change(base, lower_lev)[0] == "tighten"

    # Plan A per-sleeve vol targets: raising either = loosen, lowering either = tighten
    higher_sat_vol = _base_policy(volatility={"target_annual_satellite": 0.15})
    lower_core_vol = _base_policy(volatility={"target_annual_core": 0.10})
    assert classify_change(base, higher_sat_vol)[0] == "loosen"
    assert classify_change(base, lower_core_vol)[0] == "tighten"

    # Scheme 1A governance: target_mode change = loosen; advancing floor.start_date = loosen;
    # moving floor.start_date backward or clearing it = tighten!
    to_static = _base_policy(volatility={"target_mode": "static"})
    assert classify_change(base, to_static)[0] == "loosen"
    later_start = _base_policy(floor={"start_date": "2027-01-15"})
    earlier_start = _base_policy(floor={"start_date": "2026-06-01"})
    cleared_start = _base_policy(floor={"start_date": None})
    assert classify_change(base, later_start)[0] == "loosen"
    assert classify_change(base, earlier_start)[0] == "tighten"
    assert classify_change(base, cleared_start)[0] == "tighten"


def test_policy_change_updates_risk_ruleset_version(tmp_path):
    store = _store(tmp_path)
    t0 = datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc)
    sync_policy(store, candidate_policy=_base_policy(), now=t0, current_drawdown_frac=0.0)
    with bound_store(store):
        v_before = risk_checks.ruleset_version()
        # Tighten policy -> active policy changes -> ruleset_version MUST change so old review cannot be reused
        sync_policy(
            store,
            candidate_policy=_base_policy(mode="enforce", change_reason="切换到强制模式"),
            now=t0 + timedelta(minutes=5),
            current_drawdown_frac=0.0,
        )
        v_after = risk_checks.ruleset_version()
    assert v_after != v_before
