"""Research replay for the account allocation layer (task 3.2).

Calls the EXACT production pure functions in `ats.allocation.rules` (no duplicated math,
no parameter search, fixed pre-registered parameters from `config/allocation.yaml`):
- `scheme_1a_4stock` (default, 2026-12-19 variation): Scheme 1A dynamic 52-week vol median
  (`λ_v,k = min(1, σ_med,k / σ_k)`) + 30% drawdown floor (`ratio=0.70`) on QQQ + TSM/NVDA/MU/GOOG + IEF/GLD
  (~20.8% CAGR, -30.9% MaxDD, 0.99 Sharpe over 2004-11 -> 2026-12).
- `baseline_single_lambda`: 12-09 static 12% + 20% floor single-λ baseline (`var/review/annual-2026/formal_run.txt`:
  14.4% CAGR, -21.8% MaxDD, 14.5/yr on 5-stock universe).
- `unscaled_30_20_50_4stock`: pure 30/20/50 structural-band-only control (~21.4% CAGR, -56.8% MaxDD, 0.86 Sharpe).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Mapping, Sequence

from .policy import AllocationPolicy, load_policy_file
from .rules import (
    HoldingInput,
    compute_daily_budgets,
    compute_drawdown_floor,
    compute_layer_weights,
    estimate_equity_volatility,
    estimate_split_volatilities,
    evaluate_bands,
)

REPLAY_ONE_WAY_COST = 0.0005  # 5 bps one-way
REPLAY_SATELLITE_SYMBOLS_4 = ("TSM", "NVDA", "MU", "GOOG")
REPLAY_SATELLITE_SYMBOLS = ("GOOG", "TSM", "NVDA", "MU", "BUGX")
REPLAY_CORE_SYMBOL = "QQQ"
REPLAY_DEFENSIVE_SYMBOLS = ("IEF", "GLD")


@dataclass(frozen=True)
class ReplaySummary:
    mode: str                 # "plan_a_split_vol" | "baseline_single_lambda"
    start_date: str
    end_date: str
    trading_days: int
    cagr_pct: float
    max_drawdown_pct: float
    sharpe: float
    max_underwater_months: float
    avg_equity_weight_pct: float
    avg_lambda_core: float
    avg_lambda_satellite: float
    structural_triggers_per_year: float
    execution_triggers_per_year: float
    total_rebalances_per_year: float
    nav_series: list[tuple[str, float]]


def _stats_from_nav(dates: Sequence[date], navs: Sequence[float], rf_daily: Sequence[float]) -> tuple[float, float, float, float]:
    n = len(navs)
    if n < 2:
        return 0.0, 0.0, 0.0, 0.0
    years = (dates[-1] - dates[0]).days / 365.25
    cagr = (navs[-1] / navs[0]) ** (1.0 / years) - 1.0 if years > 0 else 0.0

    peak = navs[0]
    worst_dd = 0.0
    underwater_start = dates[0]
    max_uw_days = 0
    for d, v in zip(dates, navs):
        if v >= peak:
            peak = v
            underwater_start = d
        else:
            dd = v / peak - 1.0
            if dd < worst_dd:
                worst_dd = dd
            uw_days = (d - underwater_start).days
            if uw_days > max_uw_days:
                max_uw_days = uw_days

    rets = [navs[i] / navs[i - 1] - 1.0 for i in range(1, n)]
    ex = [rets[i] - rf_daily[i + 1] for i in range(len(rets))]
    mean_ex = sum(ex) / len(ex)
    var_ex = sum((x - mean_ex) ** 2 for x in ex) / (len(ex) - 1) if len(ex) > 1 else 0.0
    sd_ex = math.sqrt(var_ex)
    sh = (mean_ex / sd_ex) * math.sqrt(252.0) if sd_ex > 1e-12 else 0.0
    return round(cagr * 100.0, 1), round(worst_dd * 100.0, 1), round(sh, 2), round(max_uw_days / 30.4375, 0)


def run_allocation_replay(
    dates: Sequence[date],
    returns_by_symbol: Mapping[str, Sequence[float]],
    rf_daily: Sequence[float],
    *,
    policy: AllocationPolicy | None = None,
    satellite_symbols: Sequence[str] = REPLAY_SATELLITE_SYMBOLS,
    cost_one_way: float = REPLAY_ONE_WAY_COST,
    lag: int = 1,
    overlay: bool = True,
    split_vol: bool = True,
) -> ReplaySummary:
    """Replay the allocation rules over aligned daily return series using ONLY `ats.allocation.rules`."""
    pol = policy or load_policy_file()
    core_sym = pol.layers.core[0] if pol.layers.core else REPLAY_CORE_SYMBOL
    def_syms = list(pol.layers.defensive)
    sat_syms = list(satellite_symbols)
    eq_syms = [core_sym] + sat_syms
    all_syms = eq_syms + def_syms

    holdings_usd: dict[str, float] = {core_sym: pol.targets.core}
    for s in sat_syms:
        holdings_usd[s] = pol.targets.satellite / len(sat_syms)
    for d_sym, w_d in pol.defensive_asset_targets().items():
        holdings_usd[d_sym] = w_d
    cash_usd = 0.0

    navs: list[float] = []
    nav_by_date: list[tuple[date, float]] = []
    pending_targets: dict[str, float] | None = None
    cnt_struct = 0
    cnt_exec = 0
    lam_c_hist: list[float] = []
    lam_s_hist: list[float] = []
    eq_weights: list[float] = []
    n_vol = pol.volatility.window_days
    win_days = pol.floor.lookback_days

    def _execute(tw: dict[str, float]) -> None:
        nonlocal cash_usd
        nav_now = sum(holdings_usd.values()) + cash_usd
        sat_total = sum(holdings_usd[s] for s in sat_syms)
        new_h: dict[str, float] = {}
        new_h[core_sym] = tw["core"] * nav_now
        for s in sat_syms:
            share = (holdings_usd[s] / sat_total) if sat_total > 1e-9 else (1.0 / len(sat_syms))
            new_h[s] = share * tw["satellite"] * nav_now
        for d_sym, w_d in pol.defensive_asset_targets().items():
            new_h[d_sym] = w_d * nav_now
        turnover = sum(abs(new_h[s] - holdings_usd[s]) for s in all_syms)
        cash_usd = nav_now - sum(new_h.values()) - cost_one_way * turnover
        holdings_usd.update(new_h)

    for i, dt in enumerate(dates):
        for s in all_syms:
            holdings_usd[s] *= 1.0 + returns_by_symbol[s][i]
        cash_usd *= 1.0 + rf_daily[i]

        if pending_targets is not None:
            _execute(pending_targets)
            pending_targets = None

        nav_now = sum(holdings_usd.values()) + cash_usd
        navs.append(nav_now)
        nav_by_date.append((dt, nav_now))

        h_inputs = [HoldingInput(symbol=s, market_value=holdings_usd[s]) for s in all_syms]
        lw = compute_layer_weights(h_inputs, nav_now, pol)

        if overlay and i >= n_vol:
            hist_span = (n_vol + pol.volatility.median_lookback_days - 1) if pol.volatility.target_mode == "rolling_median_52w" else n_vol
            slice_start = max(0, i - hist_span + 1)
            slice_rets = {s: returns_by_symbol[s][slice_start : i + 1] for s in eq_syms}
            cutoff = dt - timedelta(days=win_days)
            peak_nlv = max(v for d_prev, v in nav_by_date if d_prev > cutoff)
            fl_est = compute_drawdown_floor(nav_now, peak_nlv, pol)
            if split_vol:
                vc, vs = estimate_split_volatilities(lw, slice_rets, pol)
                lvc = vc.lambda_vol if vc.valid and vc.lambda_vol is not None else 1.0
                lvs = vs.lambda_vol if vs.valid and vs.lambda_vol is not None else 1.0
                budgets = compute_daily_budgets(lvc, lvs, fl_est.lambda_floor, pol)
            else:
                ve = estimate_equity_volatility(lw.equity_exp_by_symbol, slice_rets, pol)
                lv = ve.lambda_vol if ve.valid and ve.lambda_vol is not None else 1.0
                budgets = compute_daily_budgets(lv, lv, fl_est.lambda_floor, pol)
        else:
            budgets = compute_daily_budgets(1.0, 1.0, 1.0, pol)

        ev = evaluate_bands(lw, budgets, pol)
        lam_c_hist.append(budgets.lam_core)
        lam_s_hist.append(budgets.lam_satellite)
        eq_weights.append(lw.w_equity)

        need_rebal = ev.action_required if overlay else ev.structural_triggered
        if need_rebal:
            if ev.structural_triggered:
                cnt_struct += 1
            else:
                cnt_exec += 1
            tw = {"core": budgets.tau_core, "satellite": budgets.tau_satellite}
            if lag == 0:
                _execute(tw)
            else:
                pending_targets = tw

    cagr, max_dd, sh, uw_mo = _stats_from_nav(dates, navs, rf_daily)
    yrs = len(dates) / 252.0 if dates else 1.0
    mode_tag = (
        "unscaled_30_20_50"
        if not overlay
        else (
            f"scheme_1a_{pol.volatility.target_mode}" if split_vol else "baseline_single_lambda"
        )
    )
    return ReplaySummary(
        mode=mode_tag,
        start_date=dates[0].isoformat() if dates else "",
        end_date=dates[-1].isoformat() if dates else "",
        trading_days=len(dates),
        cagr_pct=cagr,
        max_drawdown_pct=max_dd,
        sharpe=sh,
        max_underwater_months=uw_mo,
        avg_equity_weight_pct=round((sum(eq_weights) / len(eq_weights)) * 100.0, 1) if eq_weights else 0.0,
        avg_lambda_core=round(sum(lam_c_hist) / len(lam_c_hist), 3) if lam_c_hist else 1.0,
        avg_lambda_satellite=round(sum(lam_s_hist) / len(lam_s_hist), 3) if lam_s_hist else 1.0,
        structural_triggers_per_year=round(cnt_struct / yrs, 1),
        execution_triggers_per_year=round(cnt_exec / yrs, 1),
        total_rebalances_per_year=round((cnt_struct + cnt_exec) / yrs, 1),
        nav_series=[(d.isoformat(), round(v, 6)) for d, v in nav_by_date],
    )


def _summary_to_json_dict(s: ReplaySummary) -> dict:
    return {
        "mode": s.mode,
        "start_date": s.start_date,
        "end_date": s.end_date,
        "trading_days": s.trading_days,
        "cagr_pct": s.cagr_pct,
        "max_drawdown_pct": s.max_drawdown_pct,
        "sharpe": s.sharpe,
        "max_underwater_months": s.max_underwater_months,
        "avg_equity_weight_pct": s.avg_equity_weight_pct,
        "avg_lambda_core": s.avg_lambda_core,
        "avg_lambda_satellite": s.avg_lambda_satellite,
        "structural_triggers_per_year": s.structural_triggers_per_year,
        "execution_triggers_per_year": s.execution_triggers_per_year,
        "total_rebalances_per_year": s.total_rebalances_per_year,
    }


def run_formal_csv_replay(
    *,
    data_dir: Path | str | None = None,
    start: str = "2004-11-19",
    end: str = "2026-12-08",
    policy: AllocationPolicy | None = None,
    output_path: Path | str | None = None,
    split_vol: bool = True,
) -> ReplaySummary:
    """Load the archived 2004-2026 dataset from `var/review/annual-2026` and run the production replay."""
    import pandas as pd

    from ..config import REPO_ROOT

    base = Path(data_dir) if data_dir is not None else (REPO_ROOT / "var" / "review" / "annual-2026")
    long_df = pd.read_csv(base / "long.csv", index_col=0, parse_dates=True)
    stocks_df = pd.read_csv(base / "stocks.csv", index_col=0, parse_dates=True)
    extra_df = pd.read_csv(base / "extra.csv", index_col=0, parse_dates=True)
    def_df = pd.read_csv(base / "defensive.csv", index_col=0, parse_dates=True)

    r = pd.concat(
        [
            long_df[["QQQ", "IEF"]],
            stocks_df[["TSM", "NVDA", "MU"]],
            extra_df[["GOOG", "BUG", "HACK", "IGV"]],
            def_df[["GLD"]],
        ],
        axis=1,
    ).pct_change(fill_method=None)
    r["BUGX"] = (
        r["BUG"]
        .fillna(r["HACK"].where(r.index < "2019-11-01"))
        .fillna(r["IGV"].where(r.index < "2014-11-13"))
    )
    rf = (long_df["^IRX"].ffill() / 100.0 / 252.0).fillna(0.0)

    cols = [REPLAY_CORE_SYMBOL, *REPLAY_SATELLITE_SYMBOLS, *REPLAY_DEFENSIVE_SYMBOLS]
    sub = r.loc[start:end, cols].dropna()
    rf_aligned = rf.reindex(sub.index).ffill().fillna(0.0)

    dates = [ts.date() for ts in sub.index]
    returns_by_sym = {c: sub[c].tolist() for c in cols}
    rf_list = rf_aligned.tolist()

    pol_eff = policy or load_policy_file()
    if split_vol:
        # Primary replay: user's 4-stock growth satellite universe (TSM/NVDA/MU/GOOG) under active policy (Scheme 1A)
        summary = run_allocation_replay(
            dates, returns_by_sym, rf_list, policy=pol_eff,
            satellite_symbols=REPLAY_SATELLITE_SYMBOLS_4, split_vol=True,
        )
    else:
        # 12-09 static 12% + 20% floor single-lambda baseline reproduction (`formal_run.txt`)
        static_base_data = pol_eff.model_dump()
        static_base_data["volatility"]["target_mode"] = "static"
        static_base_data["volatility"]["target_annual_core"] = 0.12
        static_base_data["volatility"]["target_annual_satellite"] = 0.12
        static_base_data["floor"]["ratio"] = 0.80
        static_base_data["floor"]["start_date"] = None
        static_base_pol = AllocationPolicy.model_validate(static_base_data)
        summary = run_allocation_replay(
            dates, returns_by_sym, rf_list, policy=static_base_pol,
            satellite_symbols=REPLAY_SATELLITE_SYMBOLS, split_vol=False,
        )

    if output_path is not None:
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        payload: dict = _summary_to_json_dict(summary)
        if split_vol:
            static_base_data = pol_eff.model_dump()
            static_base_data["volatility"]["target_mode"] = "static"
            static_base_data["volatility"]["target_annual_core"] = 0.12
            static_base_data["volatility"]["target_annual_satellite"] = 0.12
            static_base_data["floor"]["ratio"] = 0.80
            static_base_data["floor"]["start_date"] = None
            static_base_pol = AllocationPolicy.model_validate(static_base_data)
            baseline_static_4 = run_allocation_replay(
                dates, returns_by_sym, rf_list, policy=static_base_pol,
                satellite_symbols=REPLAY_SATELLITE_SYMBOLS_4, split_vol=True,
            )
            baseline_formal = run_allocation_replay(
                dates, returns_by_sym, rf_list, policy=static_base_pol,
                satellite_symbols=REPLAY_SATELLITE_SYMBOLS, split_vol=False,
            )
            unscaled_4 = run_allocation_replay(
                dates, returns_by_sym, rf_list, policy=pol_eff,
                satellite_symbols=REPLAY_SATELLITE_SYMBOLS_4, overlay=False, split_vol=True,
            )
            payload = {
                "scheme_1a_4stock": _summary_to_json_dict(summary),
                "baseline_static_12_4stock": _summary_to_json_dict(baseline_static_4),
                "baseline_static_12_single_lambda_5stock": _summary_to_json_dict(baseline_formal),
                "unscaled_30_20_50_4stock": _summary_to_json_dict(unscaled_4),
            }
        out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary
