"""Deterministic account allocation plan engine (tasks 4.1 & 4.3, Plan A).

- Zero LLM calls. Depends ONLY on portfolio snapshot, daily closing NLV series, price history,
  current risk state, and the governed active allocation policy — NEVER on analyst opinions.
- Same inputs produce an identical plan (including deterministic `plan_id` and all intermediate values).
- Plan A: estimates core (QQQ) and satellite volatilities independently (`λ_v,C`, `λ_v,S`) and pairs
  both with the shared 52-week closing NLV drawdown floor (`λ_f`).
- Short options use BSM `itm_probability` (from TWS `iv` via `risk/options_math.py`, fallback `|delta|`)
  for probability-weighted capital occupancy; missing both marks the plan invalid (`unpriced_short_options`).
- Under `EMERGENCY` or `REPAIR_ONLY` risk state, splits rebalances into sell-first legs; buy legs
  are marked `deferred_for_derisk_only=True` and deferred to the next plan after sells fill.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from ..agent.task_projection import ProjectionScope, build_envelope
from ..risk import options_math
from ..schemas.instruments import InstrumentRiskRegistry
from ..schemas.portfolio import PortfolioSnapshot
from .policy import AllocationPolicy, _norm_sym, get_active_policy, sync_policy
from .rules import (
    HoldingInput,
    build_draft_orders,
    compute_daily_budgets,
    compute_drawdown_floor,
    compute_layer_adjustments,
    compute_layer_weights,
    estimate_split_volatilities,
    evaluate_bands,
    simple_returns_from_closes,
)

log = logging.getLogger("ats.allocation.engine")
ALLOCATION_ROLE = "allocation_plan"
ALLOCATION_SCOPE = ProjectionScope(kind="portfolio", id="PORTFOLIO")


def build_holdings_from_portfolio(
    portfolio: PortfolioSnapshot,
    registry: InstrumentRiskRegistry | None = None,
    *,
    risk_free_rate: float = 0.045,
    close_prices: Mapping[str, float] | None = None,
) -> list[HoldingInput]:
    """Convert a PortfolioSnapshot into pure `HoldingInput` records for `ats.allocation.rules`.

    When TWS omits live greeks/IV/spot (e.g. after US market close or on weekends), mirrors
    `risk/assess.py::_enrich_options` by backfilling underlying spot from `close_prices` or held
    equity prices and inverting BSM IV/delta/ITM probability via `risk/options_math.py`.
    """
    reg = registry or InstrumentRiskRegistry()
    out: list[HoldingInput] = []
    as_of_day = portfolio.as_of.date() if portfolio.as_of else None
    spot_fallback: dict[str, float] = {
        _norm_sym(k): float(v) for k, v in (close_prices or {}).items() if v and float(v) > 0
    }
    for p in portfolio.positions:
        if (p.sec_type or "STK").upper() != "OPT" and p.market_price and float(p.market_price) > 0:
            spot_fallback.setdefault(_norm_sym(p.symbol), float(p.market_price))

    for p in portfolio.positions:
        sec_type = (p.sec_type or "STK").upper()
        under = p.underlying or p.symbol if sec_type == "OPT" else p.symbol
        meta = reg.resolve(under)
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
            # After-hours / weekend BSM fallback matching risk/assess.py::_enrich_options
            if iv is None and spot and K and T > 0 and p.market_price and float(p.market_price) > 0:
                iv = options_math._implied_vol(float(p.market_price), spot, K, T, risk_free_rate, is_call)
            if delta is None and iv is not None and iv > 0 and spot and K and T > 0:
                delta = float(options_math.greeks(spot, K, T, risk_free_rate, iv, is_call)["delta"])
            if delta is not None and spot:
                d = abs(delta) if is_call else (-abs(delta) if right == "P" else delta)
                delta_notional = d * float(p.qty) * mult * spot * fx
            if spot and K and iv is not None and iv > 0:
                p_itm = options_math.itm_probability(spot, K, T, risk_free_rate, iv, is_call=is_call)

        out.append(HoldingInput(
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
            is_leveraged_product=(abs(float(meta.exposure_multiplier) - 1.0) > 1e-6 or meta.product_type == "leveraged_etf"),
        ))
    return out


def _deterministic_plan_id(as_of_date: str, body: dict[str, Any]) -> str:
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:10]
    return f"alloc-plan-{as_of_date}-{digest}"


def compute_allocation_plan(
    *,
    as_of_date: str,
    portfolio: PortfolioSnapshot | None,
    nlv_summary: Mapping[str, Any] | None,
    returns_by_symbol: Mapping[str, Sequence[float]],
    close_prices: Mapping[str, float] | None,
    policy_version: Mapping[str, Any],
    risk_state: str = "NORMAL",
    registry: InstrumentRiskRegistry | None = None,
    proxy_betas: Mapping[str, float] | None = None,
    proxy_returns: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Deterministic computation of a single trading day's allocation plan (Plan A)."""
    policy: AllocationPolicy = policy_version["policy"]
    policy_version_id = str(policy_version.get("version_id") or "")
    derisk_only = str(risk_state or "NORMAL").upper() in ("EMERGENCY", "REPAIR_ONLY", "DERISK")
    missing_inputs: list[str] = []

    if portfolio is None or not (portfolio.net_liquidation and portfolio.net_liquidation > 0):
        missing_inputs.append("组合快照缺失")

    nlv_data = dict(nlv_summary or {})
    if nlv_data.get("current_status") != "ok" or not (nlv_data.get("current_nlv") and float(nlv_data["current_nlv"]) > 0):
        missing_inputs.append("收盘 NLV 缺失")
    if not (nlv_data.get("peak_nlv") and float(nlv_data["peak_nlv"]) > 0):
        missing_inputs.append("过去 52 周最高收盘 NLV 缺失")

    if missing_inputs:
        base = {
            "as_of_date": as_of_date,
            "valid": False,
            "missing_inputs": missing_inputs,
            "policy_version_id": policy_version_id,
            "policy_mode": policy.mode,
            "risk_state": str(risk_state or "NORMAL").upper(),
            "derisk_only": derisk_only,
            "nav": float(nlv_data["current_nlv"]) if nlv_data.get("current_nlv") else None,
            "peak_nlv": float(nlv_data["peak_nlv"]) if nlv_data.get("peak_nlv") else None,
            "peak_date": nlv_data.get("peak_date"),
            "drawdown_frac": nlv_data.get("drawdown_frac"),
            "has_cash_flow": bool(nlv_data.get("has_cash_flow", False)),
            "cash_flow_usd": float(nlv_data.get("cash_flow_usd") or 0.0),
            "weights": {},
            "vol_estimate": {},
            "floor_estimate": {},
            "budgets": {},
            "bands": {},
            "action_required": False,
            "action_kind": "none",
            "deadline_trading_days": 0,
            "adjustments": [],
            "draft_orders": [],
            "unregistered_symbols": [],
            "defensive_leveraged_symbols": [],
        }
        return {"plan_id": _deterministic_plan_id(as_of_date, base), **base}

    assert portfolio is not None
    nav = float(nlv_data["current_nlv"])
    peak_nlv = float(nlv_data["peak_nlv"])
    holdings = build_holdings_from_portfolio(portfolio, registry=registry, close_prices=close_prices)
    lw = compute_layer_weights(holdings, nav, policy)

    if lw.unpriced_short_options:
        missing_inputs.append(f"卖出期权缺 IV 与 delta 无法估算行权概率: {', '.join(lw.unpriced_short_options)}")

    merged_proxies: dict[str, float] = {}
    if registry is not None:
        for sym, cfg in (registry.instruments or {}).items():
            if cfg.proxy is not None and cfg.proxy.beta is not None:
                merged_proxies[_norm_sym(sym)] = float(cfg.proxy.beta)
    for k, v in (proxy_betas or {}).items():
        merged_proxies[_norm_sym(k)] = float(v)

    vol_core, vol_sat = estimate_split_volatilities(
        lw, returns_by_symbol, policy, proxy_betas=merged_proxies, proxy_returns=proxy_returns,
    )
    if not vol_core.valid or vol_core.lambda_vol is None:
        missing_inputs.append(vol_core.note or "核心层 20 日价格历史缺失")
    if not vol_sat.valid or vol_sat.lambda_vol is None:
        missing_inputs.append(vol_sat.note or "卫星层 20 日价格历史缺失")

    vol_dict = {"core": asdict(vol_core), "satellite": asdict(vol_sat)}

    if missing_inputs:
        base = {
            "as_of_date": as_of_date,
            "valid": False,
            "missing_inputs": missing_inputs,
            "policy_version_id": policy_version_id,
            "policy_mode": policy.mode,
            "risk_state": str(risk_state or "NORMAL").upper(),
            "derisk_only": derisk_only,
            "nav": nav,
            "peak_nlv": peak_nlv,
            "peak_date": nlv_data.get("peak_date"),
            "drawdown_frac": nlv_data.get("drawdown_frac"),
            "has_cash_flow": bool(nlv_data.get("has_cash_flow", False)),
            "cash_flow_usd": float(nlv_data.get("cash_flow_usd") or 0.0),
            "weights": asdict(lw),
            "vol_estimate": vol_dict,
            "floor_estimate": {},
            "budgets": {},
            "bands": {},
            "action_required": False,
            "action_kind": "none",
            "deadline_trading_days": 0,
            "adjustments": [],
            "draft_orders": [],
            "unregistered_symbols": list(lw.unregistered_symbols),
            "defensive_leveraged_symbols": list(lw.defensive_leveraged_symbols),
        }
        return {"plan_id": _deterministic_plan_id(as_of_date, base), **base}

    assert vol_core.lambda_vol is not None and vol_sat.lambda_vol is not None
    fl_est = compute_drawdown_floor(nav, peak_nlv, policy)
    budgets = compute_daily_budgets(vol_core.lambda_vol, vol_sat.lambda_vol, fl_est.lambda_floor, policy)
    bands = evaluate_bands(lw, budgets, policy)
    adjs = compute_layer_adjustments(lw, budgets, derisk_only=derisk_only) if bands.action_required else []
    drafts = build_draft_orders(adjs, lw, policy, close_prices=close_prices) if adjs else []

    body = {
        "as_of_date": as_of_date,
        "valid": True,
        "missing_inputs": [],
        "policy_version_id": policy_version_id,
        "policy_mode": policy.mode,
        "risk_state": str(risk_state or "NORMAL").upper(),
        "derisk_only": derisk_only,
        "nav": round(nav, 2),
        "peak_nlv": round(fl_est.peak_nlv, 2),
        "peak_date": nlv_data.get("peak_date"),
        "floor_start_date": policy.floor.start_date,
        "floor_start_anchor_active": bool(nlv_data.get("floor_start_anchor_active", False)),
        "drawdown_frac": round(fl_est.drawdown_frac, 6),
        "has_cash_flow": bool(nlv_data.get("has_cash_flow", False)),
        "cash_flow_usd": round(float(nlv_data.get("cash_flow_usd") or 0.0), 2),
        "weights": asdict(lw),
        "vol_estimate": vol_dict,
        "floor_estimate": asdict(fl_est),
        "budgets": asdict(budgets),
        "bands": asdict(bands),
        "action_required": bands.action_required,
        "action_kind": bands.action_kind,
        "deadline_trading_days": bands.deadline_trading_days,
        "adjustments": [asdict(a) for a in adjs],
        "draft_orders": [asdict(d) for d in drafts],
        "unregistered_symbols": list(lw.unregistered_symbols),
        "defensive_leveraged_symbols": list(lw.defensive_leveraged_symbols),
    }
    return {"plan_id": _deterministic_plan_id(as_of_date, body), **body}


def publish_allocation_plan(
    store,
    plan: dict[str, Any],
    *,
    as_of_ts: datetime | None = None,
    input_refs: Sequence[str] = (),
    data_vintage_refs: Sequence[str] = (),
) -> str:
    """Persist an allocation plan as a `TaskProjectionEnvelope` and return its `projection_id`."""
    prev = latest_allocation_plan(store)
    prev_id = prev["projection_id"] if prev else ""
    ts = (as_of_ts or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    envelope = build_envelope(
        role=ALLOCATION_ROLE,
        payload=plan,
        scope=ALLOCATION_SCOPE,
        as_of=ts,
        input_refs=[*input_refs, f"policy:{plan.get('policy_version_id', '')}"],
        data_vintage_refs=list(data_vintage_refs),
        supersedes_projection_id=prev_id,
    )
    store.save_task_projection_envelope(envelope)
    return envelope.projection_id


def latest_allocation_plan(store, *, require_valid: bool = False) -> dict[str, Any] | None:
    """Load the latest published `allocation_plan` projection envelope."""
    rows = store.task_projection_envelopes(
        agent_role=ALLOCATION_ROLE, scope_kind=ALLOCATION_SCOPE.kind, scope_id=ALLOCATION_SCOPE.id, limit=10
    )
    for r in rows:
        payload = r.get("payload") or {}
        if require_valid and not payload.get("valid"):
            continue
        return r
    return None


def recent_allocation_plans(store, *, limit: int = 15) -> list[dict[str, Any]]:
    """Return recent published `allocation_plan` envelopes ordered newest-first."""
    return list(store.task_projection_envelopes(
        agent_role=ALLOCATION_ROLE, scope_kind=ALLOCATION_SCOPE.kind, scope_id=ALLOCATION_SCOPE.id, limit=limit
    ))


def run_daily_plan(
    store,
    *,
    as_of_date: str | None = None,
    portfolio: PortfolioSnapshot | None = None,
    closes_by_symbol: Mapping[str, Sequence[float]] | None = None,
    risk_state: str | None = None,
    policy_path=None,
    publish: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """End-to-end daily allocation plan run (policy sync -> NLV summary -> pure rules -> publish)."""
    from ..config import load_instrument_risk_registry
    from ..execution import state_api
    from ..trader import daily_nlv

    td = as_of_date or daily_nlv.latest_trading_date_et(now)
    active_before = get_active_policy(store)
    window_days = active_before["policy"].floor.lookback_days if active_before else 364
    acct_id = portfolio.account_id if portfolio is not None else ""
    # Governance drawdown check ALWAYS uses the full 52-week closing NLV window (never truncated by floor.start_date)
    gov_nlv = state_api.daily_nlv_summary(store, as_of_date=td, window_days=window_days, account_id=acct_id)

    sync_res = sync_policy(
        store,
        candidate_path=policy_path,
        now=now,
        current_drawdown_frac=gov_nlv.get("drawdown_frac"),
    )
    active = sync_res.get("active")
    if active is None:
        raise RuntimeError(f"无法加载有效配置政策: {sync_res.get('error')}")

    # Allocation CPPI floor uses active policy's `lookback_days` AND optional `floor.start_date` anchor
    # (Scheme 1A variation: avoids immediate cash-lock during first 52 weeks of adopting the strategy).
    nlv_summary = state_api.daily_nlv_summary(
        store,
        as_of_date=td,
        window_days=active["policy"].floor.lookback_days,
        account_id=acct_id,
        floor_start_date=active["policy"].floor.start_date,
    )

    resolved_risk_state = risk_state
    if resolved_risk_state is None:
        posture = state_api._risk_posture(store)
        resolved_risk_state = (posture.get("directive_state") or posture.get("risk_state") or "NORMAL") if posture else "NORMAL"

    returns_map: dict[str, list[float]] = {}
    close_prices: dict[str, float] = {}
    for sym, series in (closes_by_symbol or {}).items():
        if series:
            close_prices[_norm_sym(sym)] = float(series[-1])
        if len(series) >= 2:
            returns_map[_norm_sym(sym)] = simple_returns_from_closes(series)

    registry = load_instrument_risk_registry()
    plan = compute_allocation_plan(
        as_of_date=td,
        portfolio=portfolio,
        nlv_summary=nlv_summary,
        returns_by_symbol=returns_map,
        close_prices=close_prices,
        policy_version=active,
        risk_state=resolved_risk_state,
        registry=registry,
    )

    projection_id = ""
    if publish:
        projection_id = publish_allocation_plan(
            store,
            plan,
            as_of_ts=now,
            input_refs=[f"daily-nlv:{acct_id or 'default'}:{td}"],
        )
    return {
        "plan": plan,
        "projection_id": projection_id,
        "policy_sync": sync_res,
    }
