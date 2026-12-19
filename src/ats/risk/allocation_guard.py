"""Independent account-layer budget & layered leverage/exposure recomputation for Risk (D7, task 5.2).

ISOLATION CONTRACT (`agent/risk-officer-inputs` & `risk/deterministic-review`):
- Risk NEVER reads allocation plan projections or imports `ats.allocation.engine`.
- Risk calls the EXACT same pure functions in `ats.allocation.rules` (Plan A split-vol + shared
  floor + 4-option signed exposure & probability-weighted short option MV) using ONLY its own
  governed inputs: `inputs.rules().allocation`, `inputs.latest_closed_daily_nlv(...)`,
  `inputs.close_history(...)`, and its own `PortfolioSnapshot`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from ..allocation import rules as alloc_rules
from ..allocation.policy import AllocationPolicy, _norm_sym
from ..schemas.portfolio import PortfolioSnapshot
from . import inputs, options_math

log = logging.getLogger("ats.risk.allocation_guard")


@dataclass(frozen=True)
class IndependentAllocationState:
    policy: AllocationPolicy
    policy_version: str
    computable: bool
    missing_inputs: tuple[str, ...] = ()
    budgets: alloc_rules.DailyBudgets | None = None
    weights: alloc_rules.LayerWeights | None = None
    nlv_as_of_date: str = ""
    peak_nlv: float | None = None
    peak_date: str | None = None
    sigma_core_annual: float | None = None
    sigma_satellite_annual: float | None = None

    def summary_dict(self) -> dict[str, Any]:
        return {
            "mode": self.policy.mode,
            "policy_version": self.policy_version,
            "computable": self.computable,
            "missing_inputs": list(self.missing_inputs),
            "nlv_as_of_date": self.nlv_as_of_date,
            "peak_nlv": self.peak_nlv,
            "peak_date": self.peak_date,
            "lam_core": round(self.budgets.lam_core, 4) if self.budgets else None,
            "lam_satellite": round(self.budgets.lam_satellite, 4) if self.budgets else None,
            "equity_mv": round(self.weights.w_equity, 4) if self.weights else None,
            "equity_mv_cap": round(self.budgets.equity_mv_cap, 4) if self.budgets else None,
            "core_mv": round(self.weights.w_core, 4) if self.weights else None,
            "core_mv_budget": round(self.budgets.tau_core, 4) if self.budgets else None,
            "satellite_mv": round(self.weights.w_satellite, 4) if self.weights else None,
            "satellite_mv_budget": round(self.budgets.tau_satellite, 4) if self.budgets else None,
            "total_exposure": round(self.weights.e_total, 4) if self.weights else None,
            "total_exposure_cap": round(self.budgets.exp_cap_total, 4) if self.budgets else None,
            "core_exposure": round(self.weights.e_core, 4) if self.weights else None,
            "core_exposure_cap": round(self.budgets.exp_cap_core, 4) if self.budgets else None,
            "satellite_exposure": round(self.weights.e_satellite, 4) if self.weights else None,
            "satellite_exposure_cap": round(self.budgets.exp_cap_satellite, 4) if self.budgets else None,
            "defensive_exposure": round(self.weights.e_defensive, 4) if self.weights else None,
            "defensive_exposure_cap": round(self.budgets.exp_cap_defensive, 4) if self.budgets else None,
        }


def holdings_from_portfolio(
    portfolio: PortfolioSnapshot,
    registry,
    *,
    risk_free_rate: float = 0.045,
    close_prices: dict[str, float] | None = None,
) -> list[alloc_rules.HoldingInput]:
    """Convert Risk's PortfolioSnapshot into pure `HoldingInput` records (with after-hours BSM fallback)."""
    out: list[alloc_rules.HoldingInput] = []
    as_of_day = portfolio.as_of.date() if portfolio.as_of else None
    spot_fallback: dict[str, float] = {
        _norm_sym(k): float(v) for k, v in (close_prices or {}).items() if v and float(v) > 0
    }
    for p in portfolio.positions:
        if (p.sec_type or "STK").upper() != "OPT" and p.market_price and float(p.market_price) > 0:
            spot_fallback.setdefault(_norm_sym(p.symbol), float(p.market_price))

    for p in portfolio.positions:
        sec_type = (p.sec_type or "STK").upper()
        under = (p.underlying or p.symbol) if sec_type == "OPT" else p.symbol
        meta = registry.resolve(under)
        right = (p.right or "").strip().upper()[:1]
        mult = float(p.multiplier or 100.0) if sec_type == "OPT" else 1.0
        fx = float(p.fx_rate_to_base or 1.0)
        spot = float(p.underlying_price) if (p.underlying_price and p.underlying_price > 0) else spot_fallback.get(_norm_sym(under))
        iv = float(p.iv) if (p.iv is not None and p.iv > 0) else None
        delta = float(p.delta) if p.delta is not None else None
        delta_notional: float | None = None
        p_itm: float | None = None

        if sec_type == "OPT":
            is_call = right == "C"
            T = options_math.years_to_expiry(p.expiry or "", today=as_of_day)
            K = float(p.strike) if p.strike else None
            if iv is None and spot and K and T > 0 and p.market_price and float(p.market_price) > 0:
                iv = options_math._implied_vol(float(p.market_price), spot, K, T, risk_free_rate, is_call)
            if delta is None and iv is not None and iv > 0 and spot and K and T > 0:
                delta = float(options_math.greeks(spot, K, T, risk_free_rate, iv, is_call)["delta"])
            if delta is not None and spot:
                d = abs(delta) if is_call else (-abs(delta) if right == "P" else delta)
                delta_notional = d * float(p.qty) * mult * spot * fx
            if spot and K and iv is not None and iv > 0:
                p_itm = options_math.itm_probability(spot, K, T, risk_free_rate, iv, is_call=is_call)

        out.append(alloc_rules.HoldingInput(
            symbol=p.symbol,
            underlying=under,
            sec_type=sec_type,
            right=right,
            qty=float(p.qty),
            multiplier=mult,
            strike=float(p.strike) if p.strike else None,
            expiry=str(p.expiry or ""),
            underlying_price=spot,
            fx_rate_to_base=fx,
            market_value=float(p.market_value),
            exposure_multiplier=float(meta.exposure_multiplier),
            delta=delta,
            delta_notional=delta_notional,
            itm_probability=p_itm,
            is_leveraged_product=(
                abs(float(meta.exposure_multiplier) - 1.0) > 1e-6
                or meta.product_type == "leveraged_etf"
            ),
        ))
    return out


def recompute_allocation_state(
    portfolio: PortfolioSnapshot,
    ruleset,
    *,
    as_of_date: str,
) -> IndependentAllocationState | None:
    """Independently recompute Plan A λ_C, λ_S, MV budgets, and layered exposure ceilings."""
    policy: AllocationPolicy | None = getattr(ruleset, "allocation", None)
    if policy is None:
        return None
    pver = str(getattr(ruleset, "allocation_version", "") or "")
    missing: list[str] = []

    if not (portfolio.net_liquidation and portfolio.net_liquidation > 0):
        return IndependentAllocationState(
            policy=policy, policy_version=pver, computable=False,
            missing_inputs=("组合净值无效",),
        )

    rfr = float(getattr(ruleset.limits, "option_risk_free_rate", 0.045) or 0.045)
    registry = ruleset.instruments
    proxy_sym = _norm_sym(policy.volatility.proxy_symbol)
    raw_syms = sorted({
        _norm_sym((p.underlying or p.symbol) if (p.sec_type or "STK").upper() == "OPT" else p.symbol)
        for p in portfolio.positions
    } | {proxy_sym})
    risk_sym_for = {s: registry.resolve(s).risk_symbol for s in raw_syms}
    fetch_risk_syms = sorted(set(risk_sym_for.values()))

    closes_raw: dict[str, list[float]] = {}
    try:
        with inputs._bound(fetch_risk_syms):
            closes_raw = inputs.close_history(fetch_risk_syms)
    except Exception as exc:  # noqa: BLE001
        log.warning("risk allocation close_history unavailable: %s", exc)
        closes_raw = {}

    close_prices_map: dict[str, float] = {}
    returns_by_sym: dict[str, list[float]] = {}
    for s in raw_syms:
        rs = risk_sym_for[s]
        series = closes_raw.get(rs) or closes_raw.get(s) or []
        if series:
            close_prices_map[s] = float(series[-1])
        if len(series) >= 2:
            try:
                returns_by_sym[s] = alloc_rules.simple_returns_from_closes(series)
            except ValueError:
                pass

    holdings = holdings_from_portfolio(
        portfolio, registry, risk_free_rate=rfr, close_prices=close_prices_map
    )
    live_weights = alloc_rules.compute_layer_weights(holdings, portfolio.net_liquidation, policy)
    if live_weights.unpriced_short_options:
        missing.append(f"卖出期权缺 IV 与 delta: {', '.join(live_weights.unpriced_short_options)}")

    # Allocation CPPI floor uses `policy.floor.start_date` (Scheme 1A variation to prevent CPPI
    # cash-lock on strategy launch); note that Risk's independent L4 15% drawdown limit in
    # `risk/assess.py` NEVER passes `floor_start_date` and stays on the full 52-week window.
    nlv_summary = inputs.latest_closed_daily_nlv(
        as_of_date=as_of_date,
        window_days=policy.floor.lookback_days,
        account_id=portfolio.account_id,
        floor_start_date=policy.floor.start_date,
    )
    close_nlv = nlv_summary.get("current_nlv") if nlv_summary.get("current_status") == "ok" else None
    peak_nlv = nlv_summary.get("peak_nlv")
    if not (close_nlv and float(close_nlv) > 0):
        missing.append(f"最近已收盘交易日 NLV 缺失（{nlv_summary.get('as_of_date', as_of_date)}）")
    if not (peak_nlv and float(peak_nlv) > 0):
        missing.append("过去 52 周最高收盘 NLV 缺失")

    proxy_betas: dict[str, float] = {}
    for sym, cfg in (registry.instruments or {}).items():
        if cfg.proxy is not None and cfg.proxy.beta is not None:
            proxy_betas[_norm_sym(sym)] = float(cfg.proxy.beta)

    vol_core, vol_sat = alloc_rules.estimate_split_volatilities(
        live_weights, returns_by_sym, policy, proxy_betas=proxy_betas,
    )
    if not vol_core.valid or vol_core.lambda_vol is None:
        missing.append(vol_core.note or "核心层 20 日价格历史缺失")
    if not vol_sat.valid or vol_sat.lambda_vol is None:
        missing.append(vol_sat.note or "卫星层 20 日价格历史缺失")

    if missing:
        return IndependentAllocationState(
            policy=policy,
            policy_version=pver,
            computable=False,
            missing_inputs=tuple(missing),
            weights=live_weights,
            nlv_as_of_date=str(nlv_summary.get("as_of_date") or as_of_date),
            peak_nlv=float(peak_nlv) if peak_nlv else None,
            peak_date=nlv_summary.get("peak_date"),
        )

    assert close_nlv is not None and peak_nlv is not None
    assert vol_core.lambda_vol is not None and vol_sat.lambda_vol is not None
    fl_est = alloc_rules.compute_drawdown_floor(float(close_nlv), float(peak_nlv), policy)
    budgets = alloc_rules.compute_daily_budgets(
        vol_core.lambda_vol, vol_sat.lambda_vol, fl_est.lambda_floor, policy
    )
    return IndependentAllocationState(
        policy=policy,
        policy_version=pver,
        computable=True,
        budgets=budgets,
        weights=live_weights,
        nlv_as_of_date=str(nlv_summary.get("as_of_date") or as_of_date),
        peak_nlv=fl_est.peak_nlv,
        peak_date=nlv_summary.get("peak_date"),
        sigma_core_annual=vol_core.sigma_annual,
        sigma_satellite_annual=vol_sat.sigma_annual,
    )


def evaluate_order_against_allocation(
    state: IndependentAllocationState,
    working_pf: PortfolioSnapshot,
    post_pf: PortfolioSnapshot,
    decision,
    registry,
    *,
    risk_free_rate: float = 0.045,
) -> dict[str, Any]:
    """Check one projected order against Plan A MV budgets and layered economic exposure ceilings."""
    policy = state.policy
    is_enforce = policy.mode == "enforce"
    before_lw = alloc_rules.compute_layer_weights(
        holdings_from_portfolio(working_pf, registry, risk_free_rate=risk_free_rate),
        working_pf.net_liquidation, policy,
    )
    after_lw = alloc_rules.compute_layer_weights(
        holdings_from_portfolio(post_pf, registry, risk_free_rate=risk_free_rate),
        post_pf.net_liquidation, policy,
    )

    added_def_lev: list[str] = []
    sym_norm = _norm_sym(decision.symbol)
    meta = registry.resolve(decision.symbol)
    layer, _ = alloc_rules.classify_symbol(sym_norm, policy)
    is_lev_or_opt = (
        abs(float(meta.exposure_multiplier) - 1.0) > 1e-6
        or meta.product_type == "leveraged_etf"
        or getattr(decision, "sec_type", "STK") == "OPT"
    )
    if layer == "defensive" and is_lev_or_opt and (
        abs(after_lw.e_defensive) > abs(before_lw.e_defensive) + 1e-9
        or sym_norm in after_lw.defensive_leveraged_symbols
    ):
        added_def_lev.append(sym_norm)

    hard_violations: list[dict[str, Any]] = []
    shadow_notes: list[str] = []

    if not state.computable or state.budgets is None or after_lw.unpriced_short_options:
        increases_risk = (
            after_lw.w_equity > before_lw.w_equity + 1e-9
            or abs(after_lw.e_core) > abs(before_lw.e_core) + 1e-9
            or abs(after_lw.e_satellite) > abs(before_lw.e_satellite) + 1e-9
            or after_lw.e_total > before_lw.e_total + 1e-9
            or bool(added_def_lev)
        )
        if increases_risk:
            miss_list = list(state.missing_inputs)
            if after_lw.unpriced_short_options:
                miss_list.append(f"卖出期权缺行权概率: {', '.join(after_lw.unpriced_short_options)}")
            miss_txt = "；".join(miss_list) or "账户配置上限无法计算"
            if is_enforce:
                hard_violations.append({
                    "rule_id": "allocation_undecidable",
                    "limit": None,
                    "actual": None,
                    "detail": f"账户层上限不可判定（{miss_txt}），强制模式下驳回增险订单",
                    "max_allowed_notional": 0.0,
                })
            else:
                shadow_notes.append(f"影子模式提示（强制模式下将因不可判定驳回）: {miss_txt}")
        return {"hard_violations": hard_violations, "shadow_notes": shadow_notes}

    checks = alloc_rules.check_risk_allocation_limits(
        before_lw, after_lw, state.budgets, policy, added_defensive_leveraged=added_def_lev
    )
    for chk in checks:
        if not chk.breached:
            continue
        if is_enforce:
            max_notional = (
                0.0
                if chk.kind == "defensive_leverage"
                else round(chk.allowed_max_increment * working_pf.net_liquidation, 2)
            )
            hard_violations.append({
                "rule_id": chk.rule_id,
                "limit": round(chk.budget + chk.tolerance, 6),
                "actual": round(chk.after, 6),
                "detail": chk.detail,
                "max_allowed_notional": max_notional,
            })
        else:
            shadow_notes.append(f"影子模式提示（强制模式下将驳回）: {chk.detail}")
    return {"hard_violations": hard_violations, "shadow_notes": shadow_notes}
