"""Monthly portfolio return attribution (spec `月度收益归因区分配置、缩放与选股`, task 8.2).

Computed strictly from daily holdings & prices (NOT NLV changes) so deposits/withdrawals
never distort attribution:
- Policy (static 30/20/50) return vs QQQ -> Allocation effect (配置效应)
- Scaled (λ-scaled policy) return vs Policy return -> Scaling effect (缩放效应)
- Actual satellite return vs equal-dollar benchmark (sector ETF SMH & QQQ) -> Selection effect (选股效应)
- Deferral drift (实际仓位偏离计划造成的收益差) -> Deferral effect (暂缓偏离效应)
- Exact additive identity: actual_return = qqq_return + allocation_effect + scaling_effect + selection_effect + deferral_effect
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from .policy import AllocationPolicy


@dataclass(frozen=True)
class DailyAttributionInput:
    trade_date: str
    # Actual beginning-of-day weights (sum of risk layers + cash <= 1)
    w_core: float
    w_satellite: float
    w_defensive_by_asset: Mapping[str, float]
    w_cash: float
    # Plan target weights for this day (after λ scaling)
    plan_core: float
    plan_satellite: float
    plan_defensive_by_asset: Mapping[str, float]
    plan_cash: float
    # Realized simple daily returns for the day (price-based, unaffected by cash flows)
    r_qqq: float
    r_satellite_actual: float
    r_defensive_by_asset: Mapping[str, float]
    r_cash: float
    r_sector_benchmark: float  # e.g. SMH


@dataclass(frozen=True)
class MonthlyAttributionResult:
    period: str
    trading_days: int
    actual_return_pct: float
    qqq_return_pct: float
    policy_return_pct: float
    scaled_plan_return_pct: float
    allocation_effect_pct: float        # policy - QQQ
    scaling_effect_pct: float           # scaled_plan - policy
    selection_effect_pct: float         # actual satellite excess over benchmark (weighted by actual satellite)
    selection_vs_sector_pct: float      # satellite actual vs SMH (standalone satellite return diff)
    selection_vs_qqq_pct: float         # satellite actual vs QQQ (standalone satellite return diff)
    deferral_effect_pct: float          # residual weight drift vs plan
    reconciliation_error_pct: float     # |actual - (qqq + alloc + scale + select + deferral)|


def compute_period_attribution(
    days: Sequence[DailyAttributionInput],
    policy: AllocationPolicy,
    *,
    period: str,
) -> MonthlyAttributionResult:
    """Compute exact additive return attribution over a period (month or rolling 12 months)."""
    if not days:
        return MonthlyAttributionResult(
            period=period, trading_days=0, actual_return_pct=0.0, qqq_return_pct=0.0,
            policy_return_pct=0.0, scaled_plan_return_pct=0.0, allocation_effect_pct=0.0,
            scaling_effect_pct=0.0, selection_effect_pct=0.0, selection_vs_sector_pct=0.0,
            selection_vs_qqq_pct=0.0, deferral_effect_pct=0.0, reconciliation_error_pct=0.0,
        )

    def_targets = policy.defensive_asset_targets()
    cum_actual = 1.0
    cum_qqq = 1.0
    cum_policy = 1.0
    cum_scaled = 1.0
    cum_sat_actual = 1.0
    cum_sat_sector = 1.0

    # Daily Carino-like compounding weights or exact geometric decomposition via cumulative wealth progression:
    # We track cumulative wealth factors and compute exact additive period differences:
    #   R_actual - R_qqq = (R_policy - R_qqq) + (R_scaled - R_policy) + (R_plan_with_actual_sat - R_scaled)
    #                      + (R_actual - R_plan_with_actual_sat)
    cum_plan_actual_sat = 1.0

    for d in days:
        r_def_policy = sum(w * d.r_defensive_by_asset.get(sym, 0.0) for sym, w in def_targets.items())
        r_def_plan = sum(w * d.r_defensive_by_asset.get(sym, 0.0) for sym, w in d.plan_defensive_by_asset.items())
        r_def_actual = sum(w * d.r_defensive_by_asset.get(sym, 0.0) for sym, w in d.w_defensive_by_asset.items())

        # Static policy benchmark (core=QQQ, satellite=sector benchmark SMH, defensive=IEF/GLD)
        r_pol = policy.targets.core * d.r_qqq + policy.targets.satellite * d.r_sector_benchmark + r_def_policy
        # λ-scaled plan benchmark (using SMH for satellite before stock selection)
        r_scl = d.plan_core * d.r_qqq + d.plan_satellite * d.r_sector_benchmark + r_def_plan + d.plan_cash * d.r_cash
        # λ-scaled plan with actual satellite stock selection
        r_ps = d.plan_core * d.r_qqq + d.plan_satellite * d.r_satellite_actual + r_def_plan + d.plan_cash * d.r_cash
        # Actual portfolio (holdings × price returns)
        r_act = d.w_core * d.r_qqq + d.w_satellite * d.r_satellite_actual + r_def_actual + d.w_cash * d.r_cash

        cum_actual *= 1.0 + r_act
        cum_qqq *= 1.0 + d.r_qqq
        cum_policy *= 1.0 + r_pol
        cum_scaled *= 1.0 + r_scl
        cum_plan_actual_sat *= 1.0 + r_ps
        cum_sat_actual *= 1.0 + d.r_satellite_actual
        cum_sat_sector *= 1.0 + d.r_sector_benchmark

    r_act_tot = (cum_actual - 1.0) * 100.0
    r_qqq_tot = (cum_qqq - 1.0) * 100.0
    r_pol_tot = (cum_policy - 1.0) * 100.0
    r_scl_tot = (cum_scaled - 1.0) * 100.0
    r_ps_tot = (cum_plan_actual_sat - 1.0) * 100.0

    alloc_eff = r_pol_tot - r_qqq_tot
    scale_eff = r_scl_tot - r_pol_tot
    select_eff = r_ps_tot - r_scl_tot
    defer_eff = r_act_tot - r_ps_tot
    recon_err = abs(r_act_tot - (r_qqq_tot + alloc_eff + scale_eff + select_eff + defer_eff))

    sat_vs_sector = ((cum_sat_actual - 1.0) - (cum_sat_sector - 1.0)) * 100.0
    sat_vs_qqq = ((cum_sat_actual - 1.0) - (cum_qqq - 1.0)) * 100.0

    return MonthlyAttributionResult(
        period=period,
        trading_days=len(days),
        actual_return_pct=round(r_act_tot, 4),
        qqq_return_pct=round(r_qqq_tot, 4),
        policy_return_pct=round(r_pol_tot, 4),
        scaled_plan_return_pct=round(r_scl_tot, 4),
        allocation_effect_pct=round(alloc_eff, 4),
        scaling_effect_pct=round(scale_eff, 4),
        selection_effect_pct=round(select_eff, 4),
        selection_vs_sector_pct=round(sat_vs_sector, 4),
        selection_vs_qqq_pct=round(sat_vs_qqq, 4),
        deferral_effect_pct=round(defer_eff, 4),
        reconciliation_error_pct=round(recon_err, 6),
    )
