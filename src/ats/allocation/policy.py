"""Account allocation policy schema, versioning, and change governance (D10, D11).

Governance rules (`portfolio/allocation-policy-governance`):
- Every change is versioned with content hash, submitted_at, effective_at, direction, and reason.
- Changes without a non-empty `change_reason` cannot take effect.
- Tightening takes effect immediately on submission.
- Loosening (or ambiguous / mixed tighten+loosen changes) enters `allocation_policy_pending`
  and activates only after `loosen_cooldown_hours` (default 48h) AND when current drawdown
  is within `loosen_max_drawdown_pct` (default 10%).
- Switching mode `shadow -> enforce` is tightening; `enforce -> shadow` is loosening.
- Invalid policies (e.g. targets sum != 1) are rejected while keeping the last valid active version.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from ..config import REPO_ROOT

log = logging.getLogger("ats.allocation.policy")


class PolicyValidationError(ValueError):
    """Raised when `config/allocation.yaml` fails schema or structural invariants."""


def _norm_sym(s: str) -> str:
    return str(s or "").strip().upper().replace(" ", "-").replace(".", "-")


class LayerTargets(BaseModel):
    core: float = Field(..., ge=0.0, le=1.0)
    defensive: float = Field(..., ge=0.0, le=1.0)
    satellite: float = Field(..., ge=0.0, le=1.0)

    @property
    def equity(self) -> float:
        return self.core + self.satellite

    @model_validator(mode="after")
    def _must_sum_to_one(self) -> "LayerTargets":
        total = self.core + self.defensive + self.satellite
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"三层目标比例之和必须为 1.0，当前为 {total:.6f}")
        return self


class ExposureLimits(BaseModel):
    max_leverage_defensive: float = Field(1.0, ge=1.0, le=5.0)
    max_leverage_core: float = Field(3.0, ge=1.0, le=10.0)
    max_leverage_satellite: float = Field(2.0, ge=1.0, le=10.0)
    max_total_exposure: float = Field(2.0, gt=0.0, le=10.0)
    allow_defensive_leverage: bool = False


class BandsConfig(BaseModel):
    structural_band_rel: float = Field(0.10, gt=0.0, le=1.0)
    execution_band_pp: float = Field(0.10, ge=0.0, le=1.0)
    risk_tolerance_pp: float = Field(0.02, ge=0.0, le=0.5)


class VolatilityConfig(BaseModel):
    # Scheme 1A variation (2026-12-19): static 12% target (15% sleeve cutoff) chronically starves
    # high-vol AI/growth stocks (24.1% 22y median vol -> 49.9% avg fullness). `rolling_median_52w`
    # adapts each sleeve's full-weight threshold to its own trailing 52-week (252 trading day) median
    # of 20-day realized annualized volatility: λ_v,k = min(1, σ_med,k / σ_k). `static` is retained
    # strictly for reproducing the 12-09 14.4% / -21.8% baseline.
    target_mode: Literal["rolling_median_52w", "static"] = "rolling_median_52w"
    median_lookback_days: int = Field(252, ge=20, le=756)
    target_annual_core: float = Field(0.12, gt=0.0, le=2.0)
    target_annual_satellite: float = Field(0.12, gt=0.0, le=2.0)
    window_days: int = Field(20, ge=5, le=252)
    proxy_symbol: str = "QQQ"

    @model_validator(mode="before")
    @classmethod
    def _compat_single_target(cls, data: Any) -> Any:
        if isinstance(data, dict) and "target_annual" in data:
            out = dict(data)
            legacy = out.pop("target_annual")
            out.setdefault("target_annual_core", legacy)
            out.setdefault("target_annual_satellite", legacy)
            return out
        return data

    @property
    def target_annual(self) -> float:
        return min(self.target_annual_core, self.target_annual_satellite)


class FloorConfig(BaseModel):
    # Scheme 1A variation (2026-12-19):
    # - ratio=0.70 (30% drawdown floor, binds from 16.7% -> 30% dd) fits growth portfolios without
    #   cutting normal 5-15% pullbacks, halving 2008/2022 bear drawdowns while keeping ~20.8% CAGR.
    # - start_date anchors the CPPI peak to [start_date, today] during the first 52 weeks so adopting
    #   the strategy mid-drawdown does not immediately trigger CPPI cash-lock; once 52 weeks elapse
    #   it seamlessly transitions to rolling `lookback_days`. Risk's L4 limit NEVER uses start_date.
    ratio: float = Field(0.70, gt=0.0, lt=1.0)
    multiplier: float = Field(5.0, gt=0.0, le=20.0)
    lookback_days: int = Field(364, ge=30, le=3650)
    start_date: str | None = None

    @model_validator(mode="after")
    def _validate_start_date(self) -> "FloorConfig":
        if self.start_date is not None:
            cleaned = str(self.start_date).strip()
            if not cleaned:
                self.start_date = None
            else:
                date.fromisoformat(cleaned)  # strict YYYY-MM-DD validation
                self.start_date = cleaned
        return self


class GovernanceConfig(BaseModel):
    loosen_cooldown_hours: int = Field(48, ge=1, le=720)
    loosen_max_drawdown_pct: float = Field(0.10, ge=0.0, le=0.50)


class OverdueConfig(BaseModel):
    derisk_trading_days: int = Field(1, ge=1, le=20)
    rebalance_trading_days: int = Field(5, ge=1, le=60)


class LayersMapping(BaseModel):
    core: list[str] = Field(default_factory=lambda: ["QQQ"])
    defensive: list[str] = Field(default_factory=lambda: ["IEF", "GLD"])
    cash_equivalents: list[str] = Field(default_factory=lambda: ["SGOV", "SHV"])

    @model_validator(mode="after")
    def _normalize_and_check_disjoint(self) -> "LayersMapping":
        self.core = [_norm_sym(s) for s in self.core if str(s).strip()]
        self.defensive = [_norm_sym(s) for s in self.defensive if str(s).strip()]
        self.cash_equivalents = [_norm_sym(s) for s in self.cash_equivalents if str(s).strip()]
        c, d, k = set(self.core), set(self.defensive), set(self.cash_equivalents)
        overlap = (c & d) | (c & k) | (d & k)
        if overlap:
            raise ValueError(f"标的重复归层: {sorted(overlap)}")
        return self


class AttributionConfig(BaseModel):
    sector_benchmark: str = "SMH"
    market_benchmark: str = "QQQ"


class AllocationPolicy(BaseModel):
    schema_version: int = 1
    mode: Literal["shadow", "enforce"] = "shadow"
    change_reason: str = ""
    targets: LayerTargets
    defensive_weights: dict[str, float] = Field(default_factory=lambda: {"IEF": 0.50, "GLD": 0.50})
    exposure_limits: ExposureLimits = Field(default_factory=ExposureLimits)
    bands: BandsConfig = Field(default_factory=BandsConfig)
    volatility: VolatilityConfig = Field(default_factory=VolatilityConfig)
    floor: FloorConfig = Field(default_factory=FloorConfig)
    governance: GovernanceConfig = Field(default_factory=GovernanceConfig)
    overdue: OverdueConfig = Field(default_factory=OverdueConfig)
    layers: LayersMapping = Field(default_factory=LayersMapping)
    attribution: AttributionConfig = Field(default_factory=AttributionConfig)

    @model_validator(mode="after")
    def _validate_cross_fields(self) -> "AllocationPolicy":
        norm_dw = {_norm_sym(k): float(v) for k, v in self.defensive_weights.items()}
        self.defensive_weights = norm_dw
        if self.targets.defensive > 0:
            if not norm_dw:
                raise ValueError("防御层目标大于 0 时必须声明 defensive_weights")
            if any(v <= 0 for v in norm_dw.values()):
                raise ValueError("defensive_weights 中的比例必须大于 0")
            dw_sum = sum(norm_dw.values())
            if abs(dw_sum - 1.0) > 1e-6:
                raise ValueError(f"防御层内部比例之和必须为 1.0，当前为 {dw_sum:.6f}")
            if set(norm_dw.keys()) != set(self.layers.defensive):
                raise ValueError(
                    f"defensive_weights 标的 {sorted(norm_dw)} 必须与 layers.defensive {sorted(self.layers.defensive)} 一致"
                )
        min_total_exp = self.targets.defensive * self.exposure_limits.max_leverage_defensive
        if self.exposure_limits.max_total_exposure + 1e-9 < min_total_exp:
            raise ValueError(
                f"max_total_exposure ({self.exposure_limits.max_total_exposure}) 不得低于防御层敞口上限 ({min_total_exp})"
            )
        if not self.exposure_limits.allow_defensive_leverage and self.exposure_limits.max_leverage_defensive > 1.0 + 1e-9:
            raise ValueError("allow_defensive_leverage=false 时 max_leverage_defensive 必须为 1.0")
        return self

    def defensive_asset_targets(self) -> dict[str, float]:
        """Per-asset NAV target weights inside the defensive layer (e.g. IEF=0.10, GLD=0.10)."""
        return {sym: self.targets.defensive * w for sym, w in self.defensive_weights.items()}

    def semantic_dict(self) -> dict[str, Any]:
        """Policy semantics excluding the free-text `change_reason` (used for canonical hashing)."""
        d = self.model_dump(mode="json")
        d.pop("change_reason", None)
        return d

    def canonical_json(self) -> str:
        return json.dumps(self.semantic_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def policy_hash(policy: AllocationPolicy) -> str:
    return hashlib.sha256(policy.canonical_json().encode("utf-8")).hexdigest()


def default_policy_path() -> Path:
    config_dir = Path(os.environ.get("ATS_CONFIG_DIR", REPO_ROOT / "config"))
    return config_dir / "allocation.yaml"


def load_policy_file(path: Path | str | None = None) -> AllocationPolicy:
    p = Path(path) if path is not None else default_policy_path()
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise PolicyValidationError(f"{p} 内容必须是 YAML 映射")
        return AllocationPolicy.model_validate(raw)
    except PolicyValidationError:
        raise
    except Exception as exc:
        raise PolicyValidationError(f"配置政策无效 ({p}): {exc}") from exc


def classify_change(
    old: AllocationPolicy,
    new: AllocationPolicy,
) -> tuple[Literal["unchanged", "tighten", "loosen"], list[str]]:
    """Classify a policy edit as `unchanged`, `tighten`, or `loosen`.

    Strict rule (portfolio/allocation-policy-governance):
    - Tightening must NEVER increase allowed equity MV or economic exposure in any account state.
    - Any single loosening or ambiguous component makes the ENTIRE change `loosen`.
    """
    if policy_hash(old) == policy_hash(new):
        return "unchanged", []

    tighten_items: list[str] = []
    loosen_items: list[str] = []

    def _cmp_lower_is_tighter(name: str, a: float, b: float) -> None:
        if abs(a - b) <= 1e-12:
            return
        if b < a:
            tighten_items.append(f"{name}: {a:g}→{b:g} (收紧)")
        else:
            loosen_items.append(f"{name}: {a:g}→{b:g} (放宽)")

    def _cmp_higher_is_tighter(name: str, a: float, b: float) -> None:
        if abs(a - b) <= 1e-12:
            return
        if b > a:
            tighten_items.append(f"{name}: {a:g}→{b:g} (收紧)")
        else:
            loosen_items.append(f"{name}: {a:g}→{b:g} (放宽)")

    # 1. Layer MV targets: lowering core or satellite (without raising the other) is tightening.
    _cmp_lower_is_tighter("targets.core", old.targets.core, new.targets.core)
    _cmp_lower_is_tighter("targets.satellite", old.targets.satellite, new.targets.satellite)
    _cmp_higher_is_tighter("targets.defensive", old.targets.defensive, new.targets.defensive)

    # 2. Exposure / leverage ceilings: lowering any ceiling is tightening; raising is loosening.
    _cmp_lower_is_tighter("exposure_limits.max_leverage_defensive",
                          old.exposure_limits.max_leverage_defensive, new.exposure_limits.max_leverage_defensive)
    _cmp_lower_is_tighter("exposure_limits.max_leverage_core",
                          old.exposure_limits.max_leverage_core, new.exposure_limits.max_leverage_core)
    _cmp_lower_is_tighter("exposure_limits.max_leverage_satellite",
                          old.exposure_limits.max_leverage_satellite, new.exposure_limits.max_leverage_satellite)
    _cmp_lower_is_tighter("exposure_limits.max_total_exposure",
                          old.exposure_limits.max_total_exposure, new.exposure_limits.max_total_exposure)
    if old.exposure_limits.allow_defensive_leverage != new.exposure_limits.allow_defensive_leverage:
        if not new.exposure_limits.allow_defensive_leverage:
            tighten_items.append("exposure_limits.allow_defensive_leverage: true→false (收紧)")
        else:
            loosen_items.append("exposure_limits.allow_defensive_leverage: false→true (放宽)")

    # 3. Volatility targets (Scheme 1A dynamic median + static baseline):
    # Changing target_mode or median_lookback_days has regime-dependent direction -> treat as loosen.
    if old.volatility.target_mode != new.volatility.target_mode:
        loosen_items.append(
            f"volatility.target_mode: {old.volatility.target_mode}→{new.volatility.target_mode} (模式变更按放宽)"
        )
    if old.volatility.median_lookback_days != new.volatility.median_lookback_days:
        loosen_items.append(
            f"volatility.median_lookback_days: {old.volatility.median_lookback_days}→{new.volatility.median_lookback_days} (方向不明按放宽)"
        )
    _cmp_lower_is_tighter("volatility.target_annual_core",
                          old.volatility.target_annual_core, new.volatility.target_annual_core)
    _cmp_lower_is_tighter("volatility.target_annual_satellite",
                          old.volatility.target_annual_satellite, new.volatility.target_annual_satellite)
    if old.volatility.window_days != new.volatility.window_days:
        loosen_items.append(f"volatility.window_days: {old.volatility.window_days}→{new.volatility.window_days} (方向不明按放宽)")
    if _norm_sym(old.volatility.proxy_symbol) != _norm_sym(new.volatility.proxy_symbol):
        loosen_items.append(f"volatility.proxy_symbol: {old.volatility.proxy_symbol}→{new.volatility.proxy_symbol} (方向不明按放宽)")

    # 4. Drawdown floor: higher floor ratio, lower multiplier, LONGER lookback window = tighter.
    # For floor.start_date: advancing it forward (or setting one where none existed) can drop higher
    # historical peaks -> loosen; moving it backward or clearing it -> tighten.
    _cmp_higher_is_tighter("floor.ratio", old.floor.ratio, new.floor.ratio)
    _cmp_lower_is_tighter("floor.multiplier", old.floor.multiplier, new.floor.multiplier)
    _cmp_higher_is_tighter("floor.lookback_days", float(old.floor.lookback_days), float(new.floor.lookback_days))
    if old.floor.start_date != new.floor.start_date:
        if new.floor.start_date is None or (
            old.floor.start_date is not None and new.floor.start_date < old.floor.start_date
        ):
            tighten_items.append(f"floor.start_date: {old.floor.start_date}→{new.floor.start_date} (收紧)")
        else:
            loosen_items.append(f"floor.start_date: {old.floor.start_date}→{new.floor.start_date} (延后起算日按放宽)")

    # 5. Bands: narrower band = tighter; wider = looser.
    _cmp_lower_is_tighter("bands.execution_band_pp", old.bands.execution_band_pp, new.bands.execution_band_pp)
    _cmp_lower_is_tighter("bands.structural_band_rel", old.bands.structural_band_rel, new.bands.structural_band_rel)
    _cmp_lower_is_tighter("bands.risk_tolerance_pp", old.bands.risk_tolerance_pp, new.bands.risk_tolerance_pp)

    # 6. Mode: shadow -> enforce = tighten; enforce -> shadow = loosen.
    if old.mode != new.mode:
        if old.mode == "shadow" and new.mode == "enforce":
            tighten_items.append("mode: shadow→enforce (收紧)")
        else:
            loosen_items.append("mode: enforce→shadow (放宽)")

    # 7. Governance itself: longer cooldown / lower drawdown threshold = tighter.
    _cmp_higher_is_tighter("governance.loosen_cooldown_hours",
                           float(old.governance.loosen_cooldown_hours), float(new.governance.loosen_cooldown_hours))
    _cmp_lower_is_tighter("governance.loosen_max_drawdown_pct",
                          old.governance.loosen_max_drawdown_pct, new.governance.loosen_max_drawdown_pct)

    # 8. Overdue deadlines: shorter = tighter.
    _cmp_lower_is_tighter("overdue.derisk_trading_days",
                          float(old.overdue.derisk_trading_days), float(new.overdue.derisk_trading_days))
    _cmp_lower_is_tighter("overdue.rebalance_trading_days",
                          float(old.overdue.rebalance_trading_days), float(new.overdue.rebalance_trading_days))

    # 9. Layer membership / defensive inner weights / attribution: direction ambiguous -> loosen.
    if old.layers.model_dump() != new.layers.model_dump():
        loosen_items.append("layers 归层清单变更 (方向不明按放宽)")
    if old.defensive_weights != new.defensive_weights:
        loosen_items.append("defensive_weights 变更 (方向不明按放宽)")
    if old.attribution.model_dump() != new.attribution.model_dump():
        loosen_items.append("attribution 基准变更 (方向不明按放宽)")

    if loosen_items:
        return "loosen", loosen_items + tighten_items
    if tighten_items:
        return "tighten", tighten_items
    return "loosen", ["未知语义差异 (方向不明按放宽)"]


def _now_utc(now: datetime | None = None) -> datetime:
    dt = now or datetime.now(timezone.utc)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _row_to_version(row) -> dict[str, Any]:
    return {
        "version_id": row["version_id"],
        "version_no": int(row["version_no"]),
        "content_hash": row["content_hash"],
        "submitted_at": row["submitted_at"],
        "effective_at": row["effective_at"],
        "direction": row["direction"],
        "reason": row["reason"],
        "policy": AllocationPolicy.model_validate_json(row["payload_json"]),
    }


def get_active_policy(store) -> dict[str, Any] | None:
    """Return the latest active policy version stored in `allocation_policy_versions`."""
    row = store.conn.execute(
        "SELECT version_id, version_no, content_hash, submitted_at, effective_at, "
        "direction, reason, payload_json FROM allocation_policy_versions "
        "ORDER BY version_no DESC LIMIT 1"
    ).fetchone()
    return _row_to_version(row) if row is not None else None


def get_policy_version(store, version_id: str) -> dict[str, Any] | None:
    row = store.conn.execute(
        "SELECT version_id, version_no, content_hash, submitted_at, effective_at, "
        "direction, reason, payload_json FROM allocation_policy_versions WHERE version_id = ?",
        (version_id,),
    ).fetchone()
    return _row_to_version(row) if row is not None else None


def policy_as_of(store, as_of: str | datetime) -> dict[str, Any] | None:
    """Retrieve the policy version that was active at `as_of` (ISO timestamp or YYYY-MM-DD)."""
    if isinstance(as_of, datetime):
        cutoff = _now_utc(as_of).isoformat()
    else:
        s = str(as_of).strip()
        cutoff = f"{s}T23:59:59.999999+00:00" if len(s) == 10 else s
    row = store.conn.execute(
        "SELECT version_id, version_no, content_hash, submitted_at, effective_at, "
        "direction, reason, payload_json FROM allocation_policy_versions "
        "WHERE effective_at <= ? ORDER BY effective_at DESC, version_no DESC LIMIT 1",
        (cutoff,),
    ).fetchone()
    return _row_to_version(row) if row is not None else None


def list_pending_changes(store) -> list[dict[str, Any]]:
    rows = store.conn.execute(
        "SELECT pending_id, content_hash, submitted_at, earliest_effective_at, "
        "direction, reason, payload_json, status, resolved_at, block_reason "
        "FROM allocation_policy_pending WHERE status = 'pending' ORDER BY submitted_at ASC"
    ).fetchall()
    out = []
    for r in rows:
        out.append({
            "pending_id": r["pending_id"],
            "content_hash": r["content_hash"],
            "submitted_at": r["submitted_at"],
            "earliest_effective_at": r["earliest_effective_at"],
            "direction": r["direction"],
            "reason": r["reason"],
            "status": r["status"],
            "block_reason": r["block_reason"],
            "policy": AllocationPolicy.model_validate_json(r["payload_json"]),
        })
    return out


def _insert_version(
    store,
    *,
    policy: AllocationPolicy,
    submitted_at: str,
    effective_at: str,
    direction: str,
    reason: str,
) -> dict[str, Any]:
    last = store.conn.execute("SELECT MAX(version_no) n FROM allocation_policy_versions").fetchone()
    vno = int(last["n"] or 0) + 1
    chash = policy_hash(policy)
    vid = f"alloc-v{vno}-{chash[:8]}"
    payload_json = policy.model_dump_json()
    store.conn.execute(
        "INSERT INTO allocation_policy_versions "
        "(version_id, version_no, content_hash, submitted_at, effective_at, direction, reason, payload_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (vid, vno, chash, submitted_at, effective_at, direction, reason, payload_json),
    )
    store.conn.commit()
    return {
        "version_id": vid,
        "version_no": vno,
        "content_hash": chash,
        "submitted_at": submitted_at,
        "effective_at": effective_at,
        "direction": direction,
        "reason": reason,
        "policy": policy,
    }


def sync_policy(
    store,
    *,
    candidate_path: Path | str | None = None,
    candidate_policy: AllocationPolicy | None = None,
    now: datetime | None = None,
    current_drawdown_frac: float | None = None,
) -> dict[str, Any]:
    """Synchronize `config/allocation.yaml` (or `candidate_policy`) with the policy governance store.

    - Invalid candidate -> keeps previous active version, returns `status='invalid'` + `error`.
    - Empty `change_reason` -> keeps previous active version, returns `status='rejected_no_reason'`.
    - First valid policy -> activates immediately as v1 (`direction='initial'`).
    - Tightening -> activates immediately.
    - Loosening -> queued in `allocation_policy_pending`; activates automatically once BOTH:
      (1) `now >= earliest_effective_at` (cooldown elapsed) AND
      (2) `current_drawdown_frac is not None and current_drawdown_frac <= active.governance.loosen_max_drawdown_pct`.
    """
    ts = _now_utc(now)
    ts_iso = ts.isoformat()
    active = get_active_policy(store)

    if candidate_policy is None:
        try:
            candidate = load_policy_file(candidate_path)
        except PolicyValidationError as exc:
            log.warning("allocation policy invalid; retaining previous active version: %s", exc)
            return {
                "status": "invalid",
                "error": str(exc),
                "active": active,
                "pending": list_pending_changes(store),
                "details": [],
            }
    else:
        candidate = candidate_policy

    reason = (candidate.change_reason or "").strip()
    if not reason:
        return {
            "status": "rejected_no_reason",
            "error": "政策改动未填写 change_reason，不得生效",
            "active": active,
            "pending": list_pending_changes(store),
            "details": [],
        }

    cand_hash = policy_hash(candidate)

    # Initial bootstrap
    if active is None:
        created = _insert_version(
            store, policy=candidate, submitted_at=ts_iso, effective_at=ts_iso,
            direction="initial", reason=reason,
        )
        return {
            "status": "activated",
            "direction": "initial",
            "active": created,
            "pending": [],
            "details": ["初始政策版本生效"],
        }

    direction, details = classify_change(active["policy"], candidate)
    if direction == "unchanged":
        # User reverted any pending edit back to the active policy: cancel stale pending items.
        store.conn.execute(
            "UPDATE allocation_policy_pending SET status = 'cancelled', resolved_at = ?, "
            "block_reason = '已恢复为当前生效政策' WHERE status = 'pending'",
            (ts_iso,),
        )
        store.conn.commit()
        return {
            "status": "unchanged",
            "direction": "unchanged",
            "active": active,
            "pending": [],
            "details": [],
        }

    if direction == "tighten":
        # Tightening takes effect immediately and supersedes any prior pending loosenings.
        store.conn.execute(
            "UPDATE allocation_policy_pending SET status = 'superseded', resolved_at = ?, "
            "block_reason = '已被新的收紧版本替代' WHERE status = 'pending'",
            (ts_iso,),
        )
        created = _insert_version(
            store, policy=candidate, submitted_at=ts_iso, effective_at=ts_iso,
            direction="tighten", reason=reason,
        )
        return {
            "status": "activated",
            "direction": "tighten",
            "active": created,
            "pending": [],
            "details": details,
        }

    # direction == "loosen": check if an identical pending change already exists.
    existing_pending = store.conn.execute(
        "SELECT pending_id, content_hash, submitted_at, earliest_effective_at, reason, payload_json "
        "FROM allocation_policy_pending WHERE status = 'pending' AND content_hash = ? "
        "ORDER BY submitted_at ASC LIMIT 1",
        (cand_hash,),
    ).fetchone()

    # Supersede other pending hashes that the user replaced.
    store.conn.execute(
        "UPDATE allocation_policy_pending SET status = 'superseded', resolved_at = ?, "
        "block_reason = '已被更新的待生效政策覆盖' WHERE status = 'pending' AND content_hash != ?",
        (ts_iso, cand_hash),
    )

    if existing_pending is None:
        cooldown_h = active["policy"].governance.loosen_cooldown_hours
        earliest = (ts + timedelta(hours=cooldown_h)).isoformat()
        pid = f"pend-{cand_hash[:8]}-{int(ts.timestamp())}"
        block = f"放宽改动进入 {cooldown_h} 小时冷静期（最早生效 {earliest[:19]}Z）"
        store.conn.execute(
            "INSERT INTO allocation_policy_pending "
            "(pending_id, content_hash, submitted_at, earliest_effective_at, direction, "
            "reason, payload_json, status, block_reason) VALUES (?, ?, ?, ?, 'loosen', ?, ?, 'pending', ?)",
            (pid, cand_hash, ts_iso, earliest, reason, candidate.model_dump_json(), block),
        )
        store.conn.commit()
        return {
            "status": "pending",
            "direction": "loosen",
            "active": active,
            "pending": list_pending_changes(store),
            "details": details,
            "block_reason": block,
        }

    # Check if existing pending change is now eligible to activate.
    earliest_dt = datetime.fromisoformat(existing_pending["earliest_effective_at"])
    if earliest_dt.tzinfo is None:
        earliest_dt = earliest_dt.replace(tzinfo=timezone.utc)

    max_dd = active["policy"].governance.loosen_max_drawdown_pct
    blocks: list[str] = []
    if ts < earliest_dt:
        rem_h = (earliest_dt - ts).total_seconds() / 3600.0
        blocks.append(f"冷静期未满（剩余约 {rem_h:.1f} 小时，最早生效 {existing_pending['earliest_effective_at'][:19]}Z）")
    if current_drawdown_frac is None:
        blocks.append("当前回撤未知，放宽改动继续挂起")
    elif current_drawdown_frac > max_dd + 1e-9:
        blocks.append(f"当前回撤 {current_drawdown_frac:.1%} 超过放宽禁止阈值 {max_dd:.1%}")

    if blocks:
        block_msg = "；".join(blocks)
        store.conn.execute(
            "UPDATE allocation_policy_pending SET block_reason = ? WHERE pending_id = ?",
            (block_msg, existing_pending["pending_id"]),
        )
        store.conn.commit()
        return {
            "status": "pending",
            "direction": "loosen",
            "active": active,
            "pending": list_pending_changes(store),
            "details": details,
            "block_reason": block_msg,
        }

    # Eligible! Promote pending change to active version.
    store.conn.execute(
        "UPDATE allocation_policy_pending SET status = 'activated', resolved_at = ?, block_reason = '' "
        "WHERE pending_id = ?",
        (ts_iso, existing_pending["pending_id"]),
    )
    created = _insert_version(
        store, policy=candidate, submitted_at=existing_pending["submitted_at"],
        effective_at=ts_iso, direction="loosen", reason=reason,
    )
    return {
        "status": "activated",
        "direction": "loosen",
        "active": created,
        "pending": [],
        "details": details,
    }


def active_allocation_policy_for_rules(*, store=None, path: Path | str | None = None) -> dict[str, Any] | None:
    """Resolve the active allocation policy for `RISK_RULES`.

    - Checks `store` (or the bound/active store if available) for the governed active version in
      `allocation_policy_versions`, so pending loosenings never leak into Risk before cooldown expires.
    - Falls back to `config/allocation.yaml` when the version table has not yet been seeded.
    - Returns None when neither exists (keeps legacy isolated test fixtures unaffected).
    """
    p = Path(path) if path is not None else default_policy_path()
    resolved_store = store
    if resolved_store is None:
        from ..memory import _TASK_STORE, _db_path, get_store

        resolved_store = _TASK_STORE.get()
        if resolved_store is None and Path(_db_path()).exists():
            try:
                resolved_store = get_store()
            except Exception:  # noqa: BLE001
                resolved_store = None
    if resolved_store is not None:
        try:
            active = get_active_policy(resolved_store)
            if active is not None:
                return active
        except Exception:  # noqa: BLE001 - older test DB without table
            pass
    if not p.exists():
        return None
    try:
        pol = load_policy_file(p)
    except PolicyValidationError as exc:
        log.warning("allocation.yaml invalid when reading RISK_RULES: %s", exc)
        return None
    chash = policy_hash(pol)
    return {
        "version_id": f"alloc-file-{chash[:8]}",
        "version_no": 0,
        "content_hash": chash,
        "submitted_at": "",
        "effective_at": "",
        "direction": "file",
        "reason": pol.change_reason,
        "policy": pol,
    }
