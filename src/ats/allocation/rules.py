"""Pure deterministic calculation rules for the account allocation layer (D3-D7, design.md §1-§7).

STRICT PURITY CONTRACT:
- Pure functions only: no I/O, no database access, no clock/time calls, no network calls.
- Shared identically by:
  1. Allocation Engine (`ats.allocation.engine`)
  2. Deterministic Risk Review (`ats.risk.allocation_guard` / `ats.risk.checks`)
  3. Research Replay (`ats.allocation.replay`)

Dual-ceiling & Plan A口径 (user confirmed 2026-12-18):
- 30/20/50 policy ratios are Market Value (capital occupancy) targets/caps and do NOT restrict
  using options or leveraged products:
  * Stocks / ETFs / leveraged ETFs: broker market_value
  * Long options (Buy Call / Buy Put): premium market_value (> 0)
  * Sell Put: strike * |qty| * multiplier * fx * P(ITM), where P(ITM)=N(-d2) from BSM (or |delta| fallback)
  * Covered Call (short call covered by held shares of underlying): 0
  * Naked Call: max(strike, underlying_price) * |qty| * multiplier * fx * P(ITM) (N(d2), or |delta| fallback)
- Signed Economic Exposure (matches Risk):
  * Buy Call (+delta, +qty) -> POSITIVE (+)
  * Sell Put (-delta, -qty) -> POSITIVE (+)
  * Sell Call (+delta, -qty) -> NEGATIVE (-)
  * Buy Put (-delta, +qty) -> NEGATIVE (-)
  * Same-layer directional exposure nets signed positions (`e_C`, `e_S`, `e_D`);
    account total economic exposure `e_total = |e_C| + |e_S| + |e_D|`.
- Scheme 1A scaling (2026-12-19 variation, replacing static 12% / 20% floor):
  * Rationale: static 12% target (15% sleeve cutoff) starved high-vol AI/growth stocks (24.1% 22y median vol -> 49.9% fullness, 13.7% CAGR).
    Switching to per-sleeve trailing 52-week (252 trading day) median of 20-day realized annualized vol (`λ_v,k = min(1, σ_med,k / σ_k)`)
    gives full allocation in normal regimes and smooth de-risking on volatility spikes (20.8% CAGR, -30.9% MaxDD, 0.99 Sharpe over 22y).
  * Separate 20-day volatility scaling for Core (`λ_v,C`) and Satellite (`λ_v,S`);
  * Shared account 30% closing NLV drawdown floor (`floor.ratio = 0.70`, `λ_f`) with optional `start_date` anchor to prevent CPPI cash-lock;
  * Retains `target_mode = "static"` strictly for reproducing the 12-09 static 12% baseline;
  * `λ_C = min(λ_v,C, λ_f)`, `λ_S = min(λ_v,S, λ_f)`;
  * Exposure ceilings: Defensive 20% (1x, no leverage/options), Core 90% * λ_C (3x),
    Satellite 100% * λ_S (2x), Total `min(200%, 20% + U_C_exp + U_S_exp, 20% + 180% * λ_f)`.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Mapping, Sequence

from .policy import AllocationPolicy, _norm_sym

TRADING_DAYS_PER_YEAR = 252
EQUITY_WEIGHT_FLOOR = 0.01  # below 1% sleeve exposure, fall back to proxy_symbol (QQQ)


@dataclass(frozen=True)
class HoldingInput:
    """Normalized holding record for pure allocation calculations."""

    symbol: str
    underlying: str = ""
    sec_type: str = "STK"                      # "STK" | "OPT"
    right: str = ""                            # "C" | "P" (for OPT)
    qty: float = 0.0                           # signed: >0 long, <0 short
    multiplier: float = 100.0                  # contract multiplier (for OPT)
    strike: float | None = None                # option strike price
    expiry: str = ""                           # option expiry YYYYMMDD / YYYY-MM-DD (for spread coverage)
    underlying_price: float | None = None      # underlying spot price
    fx_rate_to_base: float = 1.0               # FX to base currency (USD)
    market_value: float = 0.0                  # broker MTM value in USD (negative for short options)
    exposure_multiplier: float = 1.0           # instrument leverage factor (e.g. 2.0 for 2x ETF)
    delta: float | None = None                 # per-share signed delta: Call > 0, Put < 0
    delta_notional: float | None = None        # signed delta * qty * mult * spot * fx
    itm_probability: float | None = None       # BSM N(-d2) for Put / N(d2) for Call
    is_covered_call: bool | None = None        # optional explicit flag; derived from held shares if None
    is_leveraged_product: bool = False


@dataclass(frozen=True)
class LayerWeights:
    """Account weights in BOTH Market Value (`w_*`) and Signed Economic Exposure (`e_*`) terms."""

    nav: float
    # Market Value (capital occupancy) weights (MV / NAV)
    w_core: float
    w_satellite: float
    w_equity: float
    w_defensive: float
    w_defensive_by_asset: dict[str, float]
    w_cash_equivalents: float
    w_residual_cash: float
    # Signed Economic Exposure weights (X / NAV)
    e_core: float
    e_satellite: float
    e_equity: float
    e_defensive: float
    e_defensive_by_asset: dict[str, float]
    e_total: float                             # |e_core| + |e_satellite| + |e_defensive|
    # Per-symbol maps for volatility estimation & draft order allocation
    core_exp_by_symbol: dict[str, float]
    satellite_exp_by_symbol: dict[str, float]
    equity_mv_by_symbol: dict[str, float]
    equity_exp_by_symbol: dict[str, float]
    satellite_mv_by_symbol: dict[str, float]
    # Audit / error lists
    unregistered_symbols: tuple[str, ...] = ()
    defensive_leveraged_symbols: tuple[str, ...] = ()
    unpriced_short_options: tuple[str, ...] = ()
    held_stock_shares_by_symbol: dict[str, float] = field(default_factory=dict)
    has_share_quantities: bool = False


@dataclass(frozen=True)
class VolEstimate:
    """20-day annualized volatility & volatility scaling factor for one sleeve (or combined equity)."""

    sleeve: str                                # "core" | "satellite" | "equity"
    valid: bool
    sigma_annual: float | None
    lambda_vol: float | None
    weights_used: dict[str, float]
    proxy_used_for: tuple[str, ...] = ()
    missing_symbols: tuple[str, ...] = ()
    note: str = ""
    sigma_median_annual: float | None = None   # trailing 52w median of 20d ann vol (Scheme 1A)
    target_mode: str = "rolling_median_52w"    # "rolling_median_52w" | "static"


@dataclass(frozen=True)
class FloorEstimate:
    """52-week rolling closing NLV drawdown floor & shared account floor scaling factor λ_f (§3)."""

    nav: float
    peak_nlv: float
    drawdown_frac: float                       # >= 0 (e.g. 0.10 for -10% drawdown)
    floor_nlv: float                           # F_t = f * H_t
    cushion_frac: float                        # c_t = (NAV - F_t) / NAV
    allowed_equity_exp: float                  # E_max = m * c_t
    lambda_floor: float                        # min(1, max(0, E_max / pi_E))


@dataclass(frozen=True)
class DailyBudgets:
    """Daily target MV weights and layered economic exposure ceilings (Plan A, §4)."""

    lam_core: float                            # min(lambda_vol_core, lambda_floor)
    lam_satellite: float                       # min(lambda_vol_satellite, lambda_floor)
    lambda_vol_core: float
    lambda_vol_satellite: float
    lambda_floor: float
    binding_core: str                          # "vol" | "floor" | "none"
    binding_satellite: str                     # "vol" | "floor" | "none"
    # Market Value budgets (30/20/50 scaled independently on core & satellite)
    tau_core: float                            # pi_C * lam_core
    tau_satellite: float                       # pi_S * lam_satellite
    equity_mv_cap: float                       # U = tau_core + tau_satellite
    tau_defensive: float                       # pi_D (fixed 20%)
    tau_defensive_by_asset: dict[str, float]   # IEF 10%, GLD 10%
    tau_cash_eq: float                         # 1 - U - pi_D
    # Economic Exposure ceilings (defensive 1x / core 3x / satellite 2x / account total <= 200%)
    exp_cap_defensive: float                   # 20%
    exp_cap_defensive_by_asset: dict[str, float]
    exp_cap_core: float                        # 90% * lam_core
    exp_cap_satellite: float                   # 100% * lam_satellite
    exp_cap_total: float                       # min(200%, 20% + exp_cap_core + exp_cap_satellite, 20% + 180%*lam_floor)


@dataclass(frozen=True)
class BandEvaluation:
    """Structural band + execution band + exposure ceiling evaluation (§5 ① & ②)."""

    structural_triggered: bool
    execution_triggered: bool
    exposure_cap_triggered: bool
    defensive_leverage_triggered: bool
    action_required: bool
    action_kind: str                           # "none" | "derisk" | "add_risk" | "rebalance"
    deadline_trading_days: int
    core_share_of_equity: float | None
    target_core_share_of_equity: float | None
    satellite_share_of_equity: float | None
    target_satellite_share_of_equity: float | None
    mv_equity_diff: float                      # w_E - U
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class LayerAdjustment:
    """Required dollar and weight delta for one layer or defensive asset (§6)."""

    key: str                                   # "core" | "satellite" | "IEF" | "GLD"
    layer: str                                 # "core" | "satellite" | "defensive"
    current_weight: float
    target_weight: float
    delta_weight: float
    delta_usd: float
    deferred_for_derisk_only: bool = False


@dataclass(frozen=True)
class DraftOrder:
    """Pro-rata draft order for overdue manual submission (§6)."""

    symbol: str
    layer: str
    side: str                                  # "BUY" | "SELL"
    delta_usd: float
    close_price: float | None
    shares: int                                # truncated toward zero (abs >= 0)


@dataclass(frozen=True)
class AllocationLimitCheck:
    """One account-layer limit check result for deterministic risk review (§5 ③)."""

    rule_id: str
    metric: str
    kind: str                                  # "mv" | "exposure" | "defensive_leverage"
    budget: float
    tolerance: float                           # b_r
    before: float
    after: float
    allowed_max_increment: float               # max(0, budget + b_r - before)
    breached: bool
    detail: str


def classify_symbol(symbol: str, policy: AllocationPolicy) -> tuple[str, bool]:
    """Map a normalized symbol to `(layer, unregistered)`."""
    sym = _norm_sym(symbol)
    if sym in policy.layers.core:
        return "core", False
    if sym in policy.layers.defensive:
        return "defensive", False
    if sym in policy.layers.cash_equivalents:
        return "cash_equivalent", False
    return "satellite", True


def _option_signed_exposure(holding: HoldingInput) -> float | None:
    """Signed economic exposure for an option position:
    Buy Call (+delta, +qty) => +; Sell Put (-delta, -qty) => +;
    Sell Call (+delta, -qty) => -; Buy Put (-delta, +qty) => -.
    """
    if holding.delta_notional is not None:
        return float(holding.delta_notional)
    if holding.delta is not None and holding.underlying_price is not None:
        right = (holding.right or "").strip().upper()[:1]
        d = float(holding.delta)
        # Ensure Call delta >= 0 and Put delta <= 0 if caller passed unsigned magnitude by mistake
        if right == "C":
            d = abs(d)
        elif right == "P":
            d = -abs(d)
        mult = float(holding.multiplier or 100.0)
        fx = float(holding.fx_rate_to_base or 1.0)
        return d * float(holding.qty) * mult * float(holding.underlying_price) * fx
    return None


def holding_mv_and_exposure(
    holding: HoldingInput,
    policy: AllocationPolicy,
    *,
    held_underlying_shares: float = 0.0,
) -> dict:
    """Compute a single holding's Market Value (capital occupancy) and Signed Economic Exposure."""
    sec_type = (holding.sec_type or "STK").upper()
    layer_symbol = _norm_sym(holding.underlying or holding.symbol) if sec_type == "OPT" else _norm_sym(holding.symbol)
    layer, unregistered = classify_symbol(layer_symbol, policy)

    if layer == "cash_equivalent":
        return {
            "symbol": _norm_sym(holding.symbol),
            "layer_symbol": layer_symbol,
            "layer": layer,
            "unregistered": False,
            "mv_usd": 0.0,
            "exposure_usd": 0.0,
            "cash_eq_usd": max(0.0, float(holding.market_value)),
            "defensive_leveraged": False,
            "unpriced_short_option": False,
        }

    is_opt = sec_type == "OPT"
    mult = float(holding.exposure_multiplier or 1.0)
    unpriced_short = False
    covered_shares = 0.0

    if is_opt:
        right = (holding.right or "").strip().upper()[:1]
        opt_mult = float(holding.multiplier or 100.0)
        fx = float(holding.fx_rate_to_base or 1.0)
        is_short = holding.qty < 0 or (holding.qty == 0 and holding.market_value < 0)

        signed_exp = _option_signed_exposure(holding)
        exposure_usd = signed_exp if signed_exp is not None else float(holding.market_value)

        if not is_short:
            # Buy Call / Buy Put: capital occupancy is the positive premium market value.
            mv_usd = max(0.0, float(holding.market_value))
        else:
            contracts = abs(float(holding.qty))
            p_itm = (
                float(holding.itm_probability)
                if holding.itm_probability is not None
                else (abs(float(holding.delta)) if holding.delta is not None else None)
            )
            if right == "C":
                total_opt_shares = contracts * opt_mult
                if holding.is_covered_call is True:
                    covered_shares = total_opt_shares
                elif holding.is_covered_call is False:
                    covered_shares = 0.0
                else:
                    covered_shares = min(max(0.0, float(held_underlying_shares)), total_opt_shares)
                naked_shares = max(0.0, total_opt_shares - covered_shares)
                if naked_shares <= 1e-9:
                    mv_usd = 0.0
                else:
                    ref_px = max(float(holding.strike or 0.0), float(holding.underlying_price or 0.0))
                    if ref_px > 0 and p_itm is not None:
                        mv_usd = ref_px * naked_shares * fx * max(0.0, min(1.0, p_itm))
                    else:
                        mv_usd = 0.0
                        unpriced_short = True
            else:
                covered_shares = 0.0
                # Sell Put: assignment capital * P(ITM)
                strike = float(holding.strike or 0.0)
                if strike > 0 and p_itm is not None:
                    mv_usd = strike * contracts * opt_mult * fx * max(0.0, min(1.0, p_itm))
                else:
                    mv_usd = 0.0
                    unpriced_short = True
    else:
        mv_usd = float(holding.market_value)
        exposure_usd = float(holding.market_value) * mult

    defensive_leveraged = (
        layer == "defensive"
        and (is_opt or abs(mult - 1.0) > 1e-6 or bool(holding.is_leveraged_product))
        and (abs(mv_usd) > 1e-6 or abs(exposure_usd) > 1e-6 or abs(holding.qty) > 1e-9)
    )

    return {
        "symbol": _norm_sym(holding.symbol),
        "layer_symbol": layer_symbol,
        "layer": layer,
        "unregistered": unregistered,
        "mv_usd": mv_usd,
        "exposure_usd": exposure_usd,
        "cash_eq_usd": 0.0,
        "defensive_leveraged": defensive_leveraged,
        "unpriced_short_option": unpriced_short,
        "covered_shares_used": covered_shares,
    }


def compute_layer_weights(
    holdings: Sequence[HoldingInput],
    nav: float,
    policy: AllocationPolicy,
) -> LayerWeights:
    """Compute layer Market Value weights and Signed Economic Exposure weights (§1)."""
    if nav <= 0:
        raise ValueError(f"NAV must be positive, got {nav}")

    # Pre-aggregate long equity shares AND long call spreads per underlying to classify
    # Covered Call (backed by shares or a lower-strike/longer-or-equal-expiry Long Call) vs Naked Call.
    shares_by_under: dict[str, float] = {}
    long_calls_by_under: dict[str, list[dict]] = {}
    for h in holdings:
        sec_t = (h.sec_type or "STK").upper()
        if sec_t != "OPT" and h.qty > 0:
            sym = _norm_sym(h.symbol)
            shares_by_under[sym] = shares_by_under.get(sym, 0.0) + float(h.qty)
        elif sec_t == "OPT" and (h.right or "").strip().upper()[:1] == "C" and h.qty > 0:
            sym = _norm_sym(h.underlying or h.symbol)
            long_calls_by_under.setdefault(sym, []).append({
                "strike": float(h.strike) if h.strike is not None else float("inf"),
                "expiry": (h.expiry or "").replace("-", ""),
                "avail_shares": float(h.qty) * float(h.multiplier or 100.0),
            })
    for lst in long_calls_by_under.values():
        lst.sort(key=lambda x: (x["strike"], x["expiry"]))
    held_stock_snapshot = dict(shares_by_under)
    has_share_quantities = any(abs(h.qty) > 1e-9 for h in holdings)

    mv_core = 0.0
    mv_sat = 0.0
    mv_def = {sym: 0.0 for sym in policy.layers.defensive}
    cash_eq = 0.0

    exp_core = 0.0
    exp_sat = 0.0
    exp_def = {sym: 0.0 for sym in policy.layers.defensive}

    core_exp_by_sym: dict[str, float] = {}
    sat_exp_by_sym: dict[str, float] = {}
    eq_mv_by_sym: dict[str, float] = {}
    eq_exp_by_sym: dict[str, float] = {}
    sat_mv_by_sym: dict[str, float] = {}
    unregistered: list[str] = []
    def_leveraged: list[str] = []
    unpriced_shorts: list[str] = []

    for h in holdings:
        under_key = _norm_sym(h.underlying or h.symbol)
        avail_cov = shares_by_under.get(under_key, 0.0)
        is_short_call = (
            (h.sec_type or "STK").upper() == "OPT"
            and (h.right or "").strip().upper()[:1] == "C"
            and h.qty < 0
            and h.is_covered_call is None
        )
        spread_cov_used: list[tuple[dict, float]] = []
        if is_short_call:
            need = abs(float(h.qty)) * float(h.multiplier or 100.0)
            rem = max(0.0, need - avail_cov)
            short_k = float(h.strike) if h.strike is not None else 0.0
            short_exp = (h.expiry or "").replace("-", "")
            if rem > 1e-9 and short_k > 0:
                for lc in long_calls_by_under.get(under_key, []):
                    if rem <= 1e-9:
                        break
                    if lc["avail_shares"] <= 1e-9:
                        continue
                    exp_ok = (not lc["expiry"]) or (not short_exp) or (lc["expiry"] >= short_exp)
                    if lc["strike"] <= short_k + 1e-9 and exp_ok:
                        take = min(rem, lc["avail_shares"])
                        avail_cov += take
                        rem -= take
                        spread_cov_used.append((lc, take))

        item = holding_mv_and_exposure(
            h, policy, held_underlying_shares=avail_cov
        )
        if item.get("covered_shares_used", 0.0) > 0:
            used_total = float(item["covered_shares_used"])
            used_from_spread = 0.0
            for lc, take in spread_cov_used:
                lc["avail_shares"] = max(0.0, lc["avail_shares"] - take)
                used_from_spread += take
            used_from_shares = max(0.0, used_total - used_from_spread)
            if used_from_shares > 0:
                shares_by_under[under_key] = max(
                    0.0, shares_by_under.get(under_key, 0.0) - used_from_shares
                )
        layer = item["layer"]
        sym = item["layer_symbol"]
        if item["unregistered"] and sym not in unregistered:
            unregistered.append(sym)
        if item["defensive_leveraged"] and item["symbol"] not in def_leveraged:
            def_leveraged.append(item["symbol"])
        if item["unpriced_short_option"]:
            label = f"{sym} {h.strike or '?'}{(h.right or '').upper()}"
            if label not in unpriced_shorts:
                unpriced_shorts.append(label)

        if layer == "cash_equivalent":
            cash_eq += item["cash_eq_usd"]
        elif layer == "core":
            mv_core += item["mv_usd"]
            exp_core += item["exposure_usd"]
            core_exp_by_sym[sym] = core_exp_by_sym.get(sym, 0.0) + item["exposure_usd"] / nav
            eq_mv_by_sym[sym] = eq_mv_by_sym.get(sym, 0.0) + item["mv_usd"] / nav
            eq_exp_by_sym[sym] = eq_exp_by_sym.get(sym, 0.0) + item["exposure_usd"] / nav
        elif layer == "defensive":
            mv_def[sym] = mv_def.get(sym, 0.0) + item["mv_usd"]
            exp_def[sym] = exp_def.get(sym, 0.0) + item["exposure_usd"]
        else:
            mv_sat += item["mv_usd"]
            exp_sat += item["exposure_usd"]
            sat_exp_by_sym[sym] = sat_exp_by_sym.get(sym, 0.0) + item["exposure_usd"] / nav
            eq_mv_by_sym[sym] = eq_mv_by_sym.get(sym, 0.0) + item["mv_usd"] / nav
            eq_exp_by_sym[sym] = eq_exp_by_sym.get(sym, 0.0) + item["exposure_usd"] / nav
            sat_mv_by_sym[sym] = sat_mv_by_sym.get(sym, 0.0) + item["mv_usd"] / nav

    w_core = mv_core / nav
    w_sat = mv_sat / nav
    w_eq = w_core + w_sat
    w_def_by_asset = {k: v / nav for k, v in mv_def.items()}
    w_def = sum(w_def_by_asset.values())
    w_cash_eq = cash_eq / nav
    w_residual = 1.0 - w_eq - w_def - w_cash_eq

    e_core = exp_core / nav
    e_sat = exp_sat / nav
    e_eq = e_core + e_sat
    e_def_by_asset = {k: v / nav for k, v in exp_def.items()}
    e_def = sum(e_def_by_asset.values())
    e_total = abs(e_core) + abs(e_sat) + abs(e_def)

    return LayerWeights(
        nav=nav,
        w_core=w_core,
        w_satellite=w_sat,
        w_equity=w_eq,
        w_defensive=w_def,
        w_defensive_by_asset=w_def_by_asset,
        w_cash_equivalents=w_cash_eq,
        w_residual_cash=w_residual,
        e_core=e_core,
        e_satellite=e_sat,
        e_equity=e_eq,
        e_defensive=e_def,
        e_defensive_by_asset=e_def_by_asset,
        e_total=e_total,
        core_exp_by_symbol=core_exp_by_sym,
        satellite_exp_by_symbol=sat_exp_by_sym,
        equity_mv_by_symbol=eq_mv_by_sym,
        equity_exp_by_symbol=eq_exp_by_sym,
        satellite_mv_by_symbol=sat_mv_by_sym,
        unregistered_symbols=tuple(sorted(unregistered)),
        defensive_leveraged_symbols=tuple(sorted(def_leveraged)),
        unpriced_short_options=tuple(sorted(unpriced_shorts)),
        held_stock_shares_by_symbol=held_stock_snapshot,
        has_share_quantities=has_share_quantities,
    )


def simple_returns_from_closes(closes: Sequence[float]) -> list[float]:
    """Compute simple daily returns `c[i] / c[i-1] - 1` from an ordered close series."""
    out: list[float] = []
    for i in range(1, len(closes)):
        prev = float(closes[i - 1])
        cur = float(closes[i])
        if prev <= 0:
            raise ValueError(f"non-positive close price at index {i - 1}: {prev}")
        out.append(cur / prev - 1.0)
    return out


def _rolling_annualized_vols(series: Sequence[float], window: int) -> list[float]:
    """O(L) rolling `window`-day sample annualized volatility series for Scheme 1A 52w median."""
    n = len(series)
    if n < window or window < 2:
        return []
    scale = math.sqrt(TRADING_DAYS_PER_YEAR)
    s1 = sum(series[:window])
    s2 = sum(x * x for x in series[:window])
    out: list[float] = []
    var = max(0.0, (s2 - (s1 * s1) / window) / (window - 1))
    out.append(math.sqrt(var) * scale)
    for i in range(window, n):
        old = series[i - window]
        new = series[i]
        s1 += new - old
        s2 += new * new - old * old
        var = max(0.0, (s2 - (s1 * s1) / window) / (window - 1))
        out.append(math.sqrt(var) * scale)
    return out


def estimate_sleeve_volatility(
    sleeve: str,
    sleeve_weights: Mapping[str, float],
    returns_by_symbol: Mapping[str, Sequence[float]],
    policy: AllocationPolicy,
    *,
    target_annual: float | None = None,
    proxy_betas: Mapping[str, float] | None = None,
    proxy_returns: Sequence[float] | None = None,
) -> VolEstimate:
    """Estimate 20-day annualized volatility & λ_v,k for ONE sleeve (`core` or `satellite`; design.md §2).

    Strategy variation rationale (Scheme 1A, 2026-12-19):
    - `target_mode == "rolling_median_52w"` (default): computes the sleeve's own trailing 52-week
      (`median_lookback_days`, default 252 trading days) median of 20-day realized annualized vol
      `σ_med,k`, and scales by direct ratio `λ_v,k = min(1, σ_med,k / σ_k)`. This avoids the low-vol
      bias of a static 12% target (which starved 24%-median AI/growth stocks to 49.9% fullness) while
      preserving de-risking invariance (depends only on internal sleeve weights `u`, never total `w_k`).
    - `target_mode == "static"` (baseline compatibility): `λ_v,k = min(1, σ*_k / (π_E × σ_k))` with
      fixed policy `π_E = 80%`.
    - When sleeve net exposure magnitude `< 1%`, falls back to `proxy_symbol` (QQQ) at weight 1.
    - Symbols with `< N` returns are padded with `beta_i * r_proxy,tau` if proxy beta declared,
      otherwise marked invalid (NEVER zero volatility).
    """
    n = policy.volatility.window_days
    t_mode = policy.volatility.target_mode
    med_win = policy.volatility.median_lookback_days
    proxy_sym = _norm_sym(policy.volatility.proxy_symbol)
    if target_annual is None:
        if sleeve == "core":
            tgt = policy.volatility.target_annual_core
        elif sleeve == "satellite":
            tgt = policy.volatility.target_annual_satellite
        else:
            tgt = policy.volatility.target_annual
    else:
        tgt = float(target_annual)

    proxy_betas_norm = {_norm_sym(k): float(v) for k, v in (proxy_betas or {}).items()}
    ret_map = {_norm_sym(k): [float(x) for x in v] for k, v in returns_by_symbol.items()}
    p_rets = list(proxy_returns) if proxy_returns is not None else ret_map.get(proxy_sym, [])

    norm_w: dict[str, float] = {}
    for sym, w in sleeve_weights.items():
        if abs(w) > 1e-12:
            k = _norm_sym(sym)
            norm_w[k] = norm_w.get(k, 0.0) + float(w)
    net_total = sum(norm_w.values())

    if abs(net_total) < EQUITY_WEIGHT_FLOOR:
        u = {proxy_sym: 1.0}
        note = f"{sleeve} 净敞口低于 1%（{net_total:.2%}），以 {proxy_sym} 代表估波动"
    else:
        u = {sym: w / net_total for sym, w in norm_w.items()}
        note = ""

    aligned: dict[str, list[float]] = {}
    proxy_used: list[str] = []
    missing: list[str] = []

    for sym in sorted(u):
        series = ret_map.get(sym, [])
        if len(series) >= n:
            aligned[sym] = series[-n:]
            continue
        beta = proxy_betas_norm.get(sym)
        if beta is not None and len(p_rets) >= n:
            need = n - len(series)
            p_tail = p_rets[-n:]
            padded = [beta * r for r in p_tail[:need]] + list(series)
            aligned[sym] = padded[-n:]
            proxy_used.append(sym)
        else:
            missing.append(sym)

    if missing:
        return VolEstimate(
            sleeve=sleeve,
            valid=False,
            sigma_annual=None,
            lambda_vol=None,
            weights_used=u,
            proxy_used_for=tuple(proxy_used),
            missing_symbols=tuple(missing),
            note=f"{sleeve} 价格历史不足 {n} 个交易日且无代理 beta: {', '.join(missing)}",
            sigma_median_annual=None,
            target_mode=t_mode,
        )

    portfolio_rets = [sum(u[sym] * aligned[sym][idx] for sym in u) for idx in range(n)]
    if len(portfolio_rets) < 2:
        return VolEstimate(
            sleeve=sleeve, valid=False, sigma_annual=None, lambda_vol=None,
            weights_used=u, missing_symbols=tuple(sorted(u)), note="样本点不足",
            sigma_median_annual=None, target_mode=t_mode,
        )

    sd = statistics.stdev(portfolio_rets)
    sigma_k = sd * math.sqrt(TRADING_DAYS_PER_YEAR)

    if t_mode == "rolling_median_52w":
        # Build trailing sleeve return history up to `med_win + n - 1` days so we obtain up to
        # `med_win` (252) rolling 20-day vol observations. Days older than a recently-listed stock's
        # history renormalize across remaining sleeve holdings to prevent truncating the 52w median.
        need_hist = med_win + n - 1
        max_avail = max((len(ret_map.get(sym, [])) for sym in u), default=n)
        hist_len = min(need_hist, max(n, max_avail))
        older_count = hist_len - n
        older_rets: list[float] = []
        if older_count > 0:
            for back in range(hist_len, n, -1):
                num = 0.0
                den = 0.0
                for sym, wt in u.items():
                    ser = ret_map.get(sym, [])
                    if len(ser) >= back:
                        num += wt * ser[len(ser) - back]
                        den += wt
                if abs(den) > 1e-12:
                    older_rets.append(num / den)
        full_sleeve_rets = older_rets + portfolio_rets
        rolling_vols = _rolling_annualized_vols(full_sleeve_rets, n)
        if rolling_vols:
            rolling_vols[-1] = sigma_k  # exact stdev on final window
            sigma_med = float(statistics.median(rolling_vols[-med_win:]))
        else:
            sigma_med = sigma_k
        lam_v = 1.0 if sigma_k <= 1e-12 else min(1.0, sigma_med / sigma_k)
        return VolEstimate(
            sleeve=sleeve,
            valid=True,
            sigma_annual=sigma_k,
            lambda_vol=lam_v,
            weights_used=u,
            proxy_used_for=tuple(proxy_used),
            missing_symbols=(),
            note=note,
            sigma_median_annual=sigma_med,
            target_mode=t_mode,
        )

    lam_v = 1.0 if sigma_k <= 1e-12 else min(1.0, tgt / (policy.targets.equity * sigma_k))
    return VolEstimate(
        sleeve=sleeve,
        valid=True,
        sigma_annual=sigma_k,
        lambda_vol=lam_v,
        weights_used=u,
        proxy_used_for=tuple(proxy_used),
        missing_symbols=(),
        note=note,
        sigma_median_annual=None,
        target_mode=t_mode,
    )


def estimate_split_volatilities(
    weights: LayerWeights,
    returns_by_symbol: Mapping[str, Sequence[float]],
    policy: AllocationPolicy,
    *,
    proxy_betas: Mapping[str, float] | None = None,
    proxy_returns: Sequence[float] | None = None,
) -> tuple[VolEstimate, VolEstimate]:
    """Plan A: independently estimate `(core_vol, satellite_vol)`."""
    vol_core = estimate_sleeve_volatility(
        "core", weights.core_exp_by_symbol, returns_by_symbol, policy,
        target_annual=policy.volatility.target_annual_core,
        proxy_betas=proxy_betas, proxy_returns=proxy_returns,
    )
    vol_sat = estimate_sleeve_volatility(
        "satellite", weights.satellite_exp_by_symbol, returns_by_symbol, policy,
        target_annual=policy.volatility.target_annual_satellite,
        proxy_betas=proxy_betas, proxy_returns=proxy_returns,
    )
    return vol_core, vol_sat


def estimate_equity_volatility(
    equity_weights: Mapping[str, float],
    returns_by_symbol: Mapping[str, Sequence[float]],
    policy: AllocationPolicy,
    *,
    proxy_betas: Mapping[str, float] | None = None,
    proxy_returns: Sequence[float] | None = None,
) -> VolEstimate:
    """Combined equity sleeve volatility (kept for single-λ baseline replay comparison in task 3.2)."""
    return estimate_sleeve_volatility(
        "equity", equity_weights, returns_by_symbol, policy,
        target_annual=policy.volatility.target_annual,
        proxy_betas=proxy_betas, proxy_returns=proxy_returns,
    )


def compute_drawdown_floor(
    nav: float,
    peak_nlv: float,
    policy: AllocationPolicy,
) -> FloorEstimate:
    """Compute 52-week closing NLV floor, cushion, allowed equity exposure, and shared λ_f (§3)."""
    if nav <= 0:
        raise ValueError(f"NAV must be positive, got {nav}")
    if peak_nlv <= 0:
        raise ValueError(f"peak_nlv must be positive, got {peak_nlv}")

    high = max(float(peak_nlv), float(nav))
    dd = max(0.0, 1.0 - float(nav) / high)
    floor_nlv = policy.floor.ratio * high
    cushion = (float(nav) - floor_nlv) / float(nav)
    e_max = policy.floor.multiplier * cushion
    lam_f = min(1.0, max(0.0, e_max / policy.targets.equity))

    return FloorEstimate(
        nav=float(nav),
        peak_nlv=high,
        drawdown_frac=dd,
        floor_nlv=floor_nlv,
        cushion_frac=cushion,
        allowed_equity_exp=max(0.0, e_max),
        lambda_floor=lam_f,
    )


def compute_daily_budgets(
    lambda_vol_core: float,
    lambda_vol_satellite: float,
    lambda_floor: float,
    policy: AllocationPolicy,
) -> DailyBudgets:
    """Compute Plan A daily MV budgets and layered economic exposure ceilings (§4)."""
    lv_c = max(0.0, min(1.0, float(lambda_vol_core)))
    lv_s = max(0.0, min(1.0, float(lambda_vol_satellite)))
    lf = max(0.0, min(1.0, float(lambda_floor)))

    lam_c = min(lv_c, lf)
    lam_s = min(lv_s, lf)

    def _bind(lv: float, lam: float) -> str:
        if lam >= 1.0 - 1e-12:
            return "none"
        return "floor" if lf <= lv else "vol"

    tau_c = policy.targets.core * lam_c
    tau_s = policy.targets.satellite * lam_s
    u_mv = tau_c + tau_s
    tau_d = policy.targets.defensive
    tau_d_assets = policy.defensive_asset_targets()
    tau_k = max(0.0, 1.0 - u_mv - tau_d)

    exp_d = tau_d * policy.exposure_limits.max_leverage_defensive
    exp_d_assets = {k: v * policy.exposure_limits.max_leverage_defensive for k, v in tau_d_assets.items()}
    exp_c = tau_c * policy.exposure_limits.max_leverage_core
    exp_s = tau_s * policy.exposure_limits.max_leverage_satellite
    exp_total_floor_scaled = exp_d + (policy.exposure_limits.max_total_exposure - exp_d) * lf
    exp_total = min(policy.exposure_limits.max_total_exposure, exp_d + exp_c + exp_s, exp_total_floor_scaled)

    return DailyBudgets(
        lam_core=lam_c,
        lam_satellite=lam_s,
        lambda_vol_core=lv_c,
        lambda_vol_satellite=lv_s,
        lambda_floor=lf,
        binding_core=_bind(lv_c, lam_c),
        binding_satellite=_bind(lv_s, lam_s),
        tau_core=tau_c,
        tau_satellite=tau_s,
        equity_mv_cap=u_mv,
        tau_defensive=tau_d,
        tau_defensive_by_asset=tau_d_assets,
        tau_cash_eq=tau_k,
        exp_cap_defensive=exp_d,
        exp_cap_defensive_by_asset=exp_d_assets,
        exp_cap_core=exp_c,
        exp_cap_satellite=exp_s,
        exp_cap_total=exp_total,
    )


def evaluate_bands(
    weights: LayerWeights,
    budgets: DailyBudgets,
    policy: AllocationPolicy,
) -> BandEvaluation:
    """Evaluate structural band (relative MV share vs daily τ_C/U, τ_S/U) & execution/exposure bands (§5 ① & ②)."""
    b_s = policy.bands.structural_band_rel
    b_e = policy.bands.execution_band_pp
    eps = 1e-9

    structural_reasons: list[str] = []
    exec_reasons: list[str] = []
    exp_reasons: list[str] = []
    def_lev_reasons: list[str] = []

    core_share: float | None = None
    sat_share: float | None = None
    tgt_core_share: float | None = None
    tgt_sat_share: float | None = None
    if weights.w_equity >= EQUITY_WEIGHT_FLOOR and budgets.equity_mv_cap >= EQUITY_WEIGHT_FLOOR:
        core_share = weights.w_core / weights.w_equity
        sat_share = weights.w_satellite / weights.w_equity
        tgt_core_share = budgets.tau_core / budgets.equity_mv_cap
        tgt_sat_share = budgets.tau_satellite / budgets.equity_mv_cap
        if tgt_core_share > eps and abs(core_share / tgt_core_share - 1.0) > b_s + eps:
            structural_reasons.append(
                f"核心占股票市值 {core_share:.1%} 偏离当日目标比 {tgt_core_share:.1%} 超过 {b_s:.0%}"
            )
        if tgt_sat_share > eps and abs(sat_share / tgt_sat_share - 1.0) > b_s + eps:
            structural_reasons.append(
                f"卫星占股票市值 {sat_share:.1%} 偏离当日目标比 {tgt_sat_share:.1%} 超过 {b_s:.0%}"
            )

    for sym, pi_k in policy.defensive_asset_targets().items():
        w_k = weights.w_defensive_by_asset.get(sym, 0.0)
        if pi_k > 0 and abs(w_k / pi_k - 1.0) > b_s + eps:
            structural_reasons.append(
                f"防御标的 {sym} 市值 {w_k:.1%} 偏离目标 {pi_k:.1%} 超过 {b_s:.0%}"
            )

    mv_diff = weights.w_equity - budgets.equity_mv_cap
    core_mv_diff = weights.w_core - budgets.tau_core
    sat_mv_diff = weights.w_satellite - budgets.tau_satellite
    mv_over = False
    mv_under = False

    if abs(mv_diff) > b_e + eps:
        direction = "高于" if mv_diff > 0 else "低于"
        exec_reasons.append(
            f"股票市值合计 {weights.w_equity:.1%} {direction}上限 {budgets.equity_mv_cap:.1%} "
            f"{abs(mv_diff) * 100:.1f} 个百分点（执行带 {b_e * 100:.0f}）"
        )
        if mv_diff > 0:
            mv_over = True
        else:
            mv_under = True
    if abs(core_mv_diff) > b_e + eps:
        direction = "高于" if core_mv_diff > 0 else "低于"
        exec_reasons.append(
            f"核心层市值 {weights.w_core:.1%} {direction}目标 {budgets.tau_core:.1%} {abs(core_mv_diff) * 100:.1f} 个百分点"
        )
        if core_mv_diff > 0:
            mv_over = True
        else:
            mv_under = True
    if abs(sat_mv_diff) > b_e + eps:
        direction = "高于" if sat_mv_diff > 0 else "低于"
        exec_reasons.append(
            f"卫星层市值 {weights.w_satellite:.1%} {direction}目标 {budgets.tau_satellite:.1%} {abs(sat_mv_diff) * 100:.1f} 个百分点"
        )
        if sat_mv_diff > 0:
            mv_over = True
        else:
            mv_under = True

    # Layered and account-total real economic exposure ceilings (uses |e_layer| so negative hedges don't false-trigger)
    exp_checks = [
        ("核心层真实敞口", abs(weights.e_core), budgets.exp_cap_core),
        ("卫星层真实敞口", abs(weights.e_satellite), budgets.exp_cap_satellite),
        ("防御层真实敞口", abs(weights.e_defensive), budgets.exp_cap_defensive),
        ("账户总真实敞口", weights.e_total, budgets.exp_cap_total),
    ]
    for label, actual, cap in exp_checks:
        if actual > cap + b_e + eps:
            exp_reasons.append(
                f"{label} {actual:.1%} 超出当日上限 {cap:.1%} {(actual - cap) * 100:.1f} 个百分点"
            )

    if not policy.exposure_limits.allow_defensive_leverage and weights.defensive_leveraged_symbols:
        def_lev_reasons.append(
            f"防御层禁止加杠杆，检测到杠杆/期权持仓: {', '.join(weights.defensive_leveraged_symbols)}"
        )

    structural_triggered = bool(structural_reasons)
    execution_triggered = bool(exec_reasons)
    exposure_cap_triggered = bool(exp_reasons)
    defensive_leverage_triggered = bool(def_lev_reasons)

    is_derisk = mv_over or exposure_cap_triggered or defensive_leverage_triggered
    is_add_risk = (not is_derisk) and mv_under

    if is_derisk:
        action_kind = "derisk"
        deadline = policy.overdue.derisk_trading_days
    elif is_add_risk:
        action_kind = "add_risk"
        deadline = policy.overdue.rebalance_trading_days
    elif structural_triggered:
        action_kind = "rebalance"
        deadline = policy.overdue.rebalance_trading_days
    else:
        action_kind = "none"
        deadline = 0

    return BandEvaluation(
        structural_triggered=structural_triggered,
        execution_triggered=execution_triggered,
        exposure_cap_triggered=exposure_cap_triggered,
        defensive_leverage_triggered=defensive_leverage_triggered,
        action_required=(action_kind != "none"),
        action_kind=action_kind,
        deadline_trading_days=deadline,
        core_share_of_equity=core_share,
        target_core_share_of_equity=tgt_core_share,
        satellite_share_of_equity=sat_share,
        target_satellite_share_of_equity=tgt_sat_share,
        mv_equity_diff=mv_diff,
        reasons=tuple(def_lev_reasons + exp_reasons + exec_reasons + structural_reasons),
    )


def compute_layer_adjustments(
    weights: LayerWeights,
    budgets: DailyBudgets,
    *,
    derisk_only: bool = False,
) -> list[LayerAdjustment]:
    """Compute required MV rebalance amounts Δ_k = (τ_k − w_k) × NAV (§6)."""
    nav = weights.nav
    raw = [
        ("core", "core", weights.w_core, budgets.tau_core),
        ("satellite", "satellite", weights.w_satellite, budgets.tau_satellite),
    ]
    for sym, tau_d in sorted(budgets.tau_defensive_by_asset.items()):
        raw.append((sym, "defensive", weights.w_defensive_by_asset.get(sym, 0.0), tau_d))

    out: list[LayerAdjustment] = []
    for key, layer, cur_w, tgt_w in raw:
        dw = tgt_w - cur_w
        d_usd = dw * nav
        if abs(d_usd) < 1.0:
            continue
        deferred = bool(derisk_only and d_usd > 0)
        out.append(LayerAdjustment(
            key=key, layer=layer, current_weight=cur_w, target_weight=tgt_w,
            delta_weight=dw, delta_usd=round(d_usd, 2), deferred_for_derisk_only=deferred,
        ))
    return out


def build_draft_orders(
    adjustments: Sequence[LayerAdjustment],
    weights: LayerWeights,
    policy: AllocationPolicy,
    close_prices: Mapping[str, float] | None = None,
) -> list[DraftOrder]:
    """Build pro-rata draft orders (for overdue manual submission only; §6)."""
    prices = {_norm_sym(k): float(v) for k, v in (close_prices or {}).items() if v and v > 0}
    orders: list[DraftOrder] = []

    def _shares(usd: float, px: float | None) -> int:
        if px is None or px <= 0:
            return 0
        return int(abs(usd) / px)

    def _cap_sell_shares(sym: str, raw_sh: int) -> int:
        if not weights.has_share_quantities:
            return raw_sh
        held = int(max(0.0, weights.held_stock_shares_by_symbol.get(sym, 0.0)))
        return min(raw_sh, held)

    for adj in adjustments:
        if adj.deferred_for_derisk_only or abs(adj.delta_usd) < 1.0:
            continue
        side = "BUY" if adj.delta_usd > 0 else "SELL"
        if adj.layer == "core":
            sym = policy.layers.core[0] if policy.layers.core else "QQQ"
            px = prices.get(sym)
            sh = _shares(adj.delta_usd, px)
            if side == "SELL":
                sh = _cap_sell_shares(sym, sh)
            if (px is not None or side == "SELL") and sh == 0:
                continue
            eff_usd = -round(sh * px, 2) if (side == "SELL" and px and weights.has_share_quantities) else round(adj.delta_usd, 2)
            orders.append(DraftOrder(
                symbol=sym, layer="core", side=side,
                delta_usd=eff_usd, close_price=px, shares=sh,
            ))
        elif adj.layer == "defensive":
            sym = _norm_sym(adj.key)
            px = prices.get(sym)
            sh = _shares(adj.delta_usd, px)
            if side == "SELL":
                sh = _cap_sell_shares(sym, sh)
            if (px is not None or side == "SELL") and sh == 0:
                continue
            eff_usd = -round(sh * px, 2) if (side == "SELL" and px and weights.has_share_quantities) else round(adj.delta_usd, 2)
            orders.append(DraftOrder(
                symbol=sym, layer="defensive", side=side,
                delta_usd=eff_usd, close_price=px, shares=sh,
            ))
        elif adj.layer == "satellite":
            basis = {k: v for k, v in weights.satellite_mv_by_symbol.items() if v > 1e-9}
            if not basis:
                basis = {k: abs(v) for k, v in weights.satellite_exp_by_symbol.items() if abs(v) > 1e-9}
            total = sum(basis.values())
            if total <= 1e-9:
                continue
            for sym, w_i in sorted(basis.items(), key=lambda kv: -kv[1]):
                leg_usd = round(adj.delta_usd * (w_i / total), 2)
                if abs(leg_usd) < 1.0:
                    continue
                px = prices.get(sym)
                sh = _shares(leg_usd, px)
                if side == "SELL":
                    sh = _cap_sell_shares(sym, sh)
                if (px is not None or side == "SELL") and sh == 0:
                    continue
                eff_usd = -round(sh * px, 2) if (side == "SELL" and px and weights.has_share_quantities) else leg_usd
                orders.append(DraftOrder(
                    symbol=sym, layer="satellite", side=side,
                    delta_usd=eff_usd, close_price=px, shares=sh,
                ))
    return orders


def check_risk_allocation_limits(
    before: LayerWeights,
    after: LayerWeights,
    budgets: DailyBudgets,
    policy: AllocationPolicy,
    *,
    added_defensive_leveraged: Sequence[str] = (),
) -> list[AllocationLimitCheck]:
    """Deterministic risk check of post-trade MV budgets AND layered real economic exposure ceilings (§5 ③).

    - Only flags items that INCREASE (`after > before`) AND exceed `budget + b_r`.
    - Pure de-risking orders and negative-exposure option hedges (Buy Put / Covered Call reducing net exposure)
      leave `after <= before` and NEVER trigger an exposure breach.
    """
    b_r = policy.bands.risk_tolerance_pp
    eps = 1e-9
    checks: list[AllocationLimitCheck] = []

    specs = [
        ("allocation_equity_mv_cap", "股票市值上限", "mv", budgets.equity_mv_cap, before.w_equity, after.w_equity),
        ("allocation_core_mv_budget", "核心层市值预算", "mv", budgets.tau_core, before.w_core, after.w_core),
        ("allocation_satellite_mv_budget", "卫星层市值预算", "mv", budgets.tau_satellite, before.w_satellite, after.w_satellite),
        ("allocation_defensive_exposure_cap", "防御层真实敞口上限(1x)", "exposure", budgets.exp_cap_defensive, abs(before.e_defensive), abs(after.e_defensive)),
        ("allocation_core_exposure_cap", "核心层真实敞口上限(3x)", "exposure", budgets.exp_cap_core, abs(before.e_core), abs(after.e_core)),
        ("allocation_satellite_exposure_cap", "卫星层真实敞口上限(2x)", "exposure", budgets.exp_cap_satellite, abs(before.e_satellite), abs(after.e_satellite)),
        ("allocation_total_exposure_cap", "账户总真实敞口上限(200%)", "exposure", budgets.exp_cap_total, before.e_total, after.e_total),
    ]

    for rule_id, label, kind, budget, bef, aft in specs:
        increased = aft > bef + eps
        over = aft > budget + b_r + eps
        breached = bool(increased and over)
        headroom = max(0.0, budget + b_r - bef)
        detail = (
            f"{label} {budget:.1%}（含容差 {budget + b_r:.1%}），执行后 {aft:.1%}，"
            f"允许最大增量 {headroom * 100:.1f} 个百分点"
        )
        checks.append(AllocationLimitCheck(
            rule_id=rule_id, metric=label, kind=kind,
            budget=budget, tolerance=b_r, before=bef, after=aft,
            allowed_max_increment=headroom, breached=breached, detail=detail,
        ))

    if not policy.exposure_limits.allow_defensive_leverage and added_defensive_leveraged:
        syms = ", ".join(sorted({_norm_sym(s) for s in added_defensive_leveraged}))
        checks.append(AllocationLimitCheck(
            rule_id="allocation_defensive_no_leverage",
            metric="防御层禁止加杠杆",
            kind="defensive_leverage",
            budget=1.0, tolerance=0.0,
            before=abs(before.e_defensive), after=abs(after.e_defensive),
            allowed_max_increment=0.0, breached=True,
            detail=f"防御层不允许使用杠杆产品或期权（涉及标的: {syms}）",
        ))

    return checks
