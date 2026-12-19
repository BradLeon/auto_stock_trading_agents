"""Daily allocation report renderer and overdue alert engine (tasks 4.2 & 4.3).

Rules:
- First line of the daily report gives a single-sentence conclusion (MV, Exposure, action required or 无需行动).
- Pushes Feishu notification ONLY when action is required (or plan is invalid / NLV missing).
- Overdue alert fires when:
  * De-risking adjustment remains unexecuted for > 1 trading day (i.e. trading day 2+);
  * Other rebalance remains unexecuted for > 5 trading days (i.e. trading day 6+).
- Draft orders in overdue reminders reference ONLY the existing manual CLI entry
  (`uv run ats trader manual <buy|sell> <SYMBOL> <QTY>`), which still goes through Risk + Boss approval.
  ZERO new order submission paths are created.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from .policy import list_pending_changes

log = logging.getLogger("ats.allocation.report")

_ACTION_LABELS = {
    "derisk": "需要降风险",
    "add_risk": "需要加仓回补",
    "rebalance": "需要层间再平衡",
    "none": "无需行动",
}


def manual_cli_command(order: Mapping[str, Any]) -> str:
    """Format a draft order using ONLY the existing manual submission CLI (no new entry path)."""
    side = "buy" if str(order.get("side", "")).upper() == "BUY" else "sell"
    sym = str(order.get("symbol", "")).upper()
    shares = int(order.get("shares") or 0)
    if shares > 0:
        return f"uv run ats trader {side} {sym} {shares}"
    usd = abs(float(order.get("delta_usd") or 0.0))
    return f"# {side.upper()} {sym} 约 ${usd:,.0f}（缺收盘价，请确认股数后执行 uv run ats trader {side} {sym} <QTY>）"


def render_daily_report(
    plan: Mapping[str, Any],
    *,
    pending_changes: Sequence[Mapping[str, Any]] = (),
    deferrals_20d: Sequence[Mapping[str, Any]] = (),
    shadow_hypotheticals: Sequence[Mapping[str, Any]] = (),
) -> str:
    """Render the daily allocation Markdown report matching `design.md` sample layout."""
    as_of = str(plan.get("as_of_date") or "?")
    pver = str(plan.get("policy_version_id") or "?")
    mode_label = "强制模式" if plan.get("policy_mode") == "enforce" else "影子模式"
    lines: list[str] = [f"# 配置日报 {as_of}（政策 {pver}，{mode_label}）", ""]

    if not plan.get("valid"):
        miss = "、".join(plan.get("missing_inputs") or ["必需输入缺失"])
        lines.append(f"**计划无效（{miss}）→ 无法判定是否需要行动，请检查数据后重算**")
        lines.append("")
        _append_footer(lines, pending_changes=pending_changes, deferrals_20d=deferrals_20d,
                       shadow_hypotheticals=shadow_hypotheticals)
        return "\n".join(lines)

    w = plan["weights"]
    b = plan["budgets"]
    bd = plan["bands"]
    ve = plan["vol_estimate"]
    fe = plan["floor_estimate"]

    w_e = float(w["w_equity"])
    u_mv = float(b["equity_mv_cap"])
    e_tot = float(w["e_total"])
    u_tot = float(b["exp_cap_total"])
    diff_pp = (w_e - u_mv) * 100.0

    # Line 1: one-sentence conclusion
    if not plan.get("action_required"):
        lines.append(
            f"**股票市值 {w_e:.1%}（上限 {u_mv:.1%}），账户总真实敞口 {e_tot:.1%}（上限 {u_tot:.1%}）→ 无需行动**"
        )
    else:
        act_label = _ACTION_LABELS.get(str(plan.get("action_kind")), "需要调整")
        adj_parts = []
        for a in plan.get("adjustments") or []:
            if a.get("deferred_for_derisk_only"):
                continue
            sign = "增" if float(a["delta_weight"]) > 0 else "减"
            adj_parts.append(f"{a['key']} {sign}约 {abs(float(a['delta_weight'])) * 100:.1f}% 净值")
        adj_txt = "、".join(adj_parts) or "见下方原因"
        dl = int(plan.get("deadline_trading_days") or 0)
        lines.append(
            f"**股票市值 {w_e:.1%}，市值上限 {u_mv:.1%}（偏离 {diff_pp:+.1f} 个百分点），"
            f"账户总真实敞口 {e_tot:.1%}（上限 {u_tot:.1%}）→ {act_label}：{adj_txt}（截止 {dl} 个交易日内）**"
        )
    lines.append("")

    if plan.get("has_cash_flow"):
        cf = float(plan.get("cash_flow_usd") or 0.0)
        lines.append(f"> 注：当日 NLV 变化含出入金（${cf:+,.2f}），回撤按 NLV 直接计算不剔除出入金。")
        lines.append("")

    # Scaling derivation (Plan A: per-sleeve vol + shared account floor)
    lam_c = float(b["lam_core"])
    lam_s = float(b["lam_satellite"])
    lv_c = float(b["lambda_vol_core"])
    lv_s = float(b["lambda_vol_satellite"])
    lf = float(b["lambda_floor"])
    lines.append(
        f"分仓缩放系数：核心 λ_C = min(波动 {lv_c:.2f}, 地板 {lf:.2f}) = {lam_c:.2f}；"
        f"卫星 λ_S = min(波动 {lv_s:.2f}, 地板 {lf:.2f}) = {lam_s:.2f}"
    )
    ve_c = (ve.get("core") or {}) if isinstance(ve, dict) else {}
    ve_s = (ve.get("satellite") or {}) if isinstance(ve, dict) else {}
    sig_c = ve_c.get("sigma_annual")
    sig_s = ve_s.get("sigma_annual")
    med_c = ve_c.get("sigma_median_annual")
    med_s = ve_s.get("sigma_median_annual")
    if med_c is not None:
        lines.append(
            f"- 核心波动：20 日年化 {f'{float(sig_c):.1%}' if sig_c is not None else '—'}"
            f" vs 过去 52 周中位数 {float(med_c):.1%} → λ_v,C = {lv_c:.2f}"
        )
    else:
        lines.append(f"- 核心波动：20 日年化 {f'{float(sig_c):.1%}' if sig_c is not None else '—'} → λ_v,C = {lv_c:.2f}")
    if med_s is not None:
        lines.append(
            f"- 卫星波动：20 日年化 {f'{float(sig_s):.1%}' if sig_s is not None else '—'}"
            f" vs 过去 52 周中位数 {float(med_s):.1%} → λ_v,S = {lv_s:.2f}"
        )
    else:
        lines.append(f"- 卫星波动：20 日年化 {f'{float(sig_s):.1%}' if sig_s is not None else '—'} → λ_v,S = {lv_s:.2f}")
    nav_val = float(plan.get("nav") or 0.0)
    peak_val = float(plan.get("peak_nlv") or 0.0)
    peak_dt = str(plan.get("peak_date") or "?")
    anchor_txt = (
        f"（起始锚定 {plan.get('floor_start_date')} 起）"
        if plan.get("floor_start_anchor_active") and plan.get("floor_start_date")
        else ""
    )
    lines.append(
        f"- 账户地板{anchor_txt}：NLV ${nav_val:,.0f}；窗口最高 ${peak_val:,.0f}（{peak_dt}）；"
        f"回撤 {float(fe['drawdown_frac']):.1%}；地板 ${float(fe['floor_nlv']):,.0f}；"
        f"缓冲 {float(fe['cushion_frac']):.1%} → 允许股票 {float(fe['allowed_equity_exp']):.1%} → λ_f = {lf:.2f}"
    )
    lines.append("")

    # Dual-ceiling three-layer table (Market Value + Signed Economic Exposure)
    lines.append("| 层 | 当前市值 | 当日市值目标 | 当前真实敞口 | 当日真实敞口上限 |")
    lines.append("|---|---|---|---|---|")
    lines.append(
        f"| 核心 QQQ | {float(w['w_core']):.1%} | {float(b['tau_core']):.1%} | "
        f"{float(w['e_core']):+.1%} | {float(b['exp_cap_core']):.1%} |"
    )
    lines.append(
        f"| 卫星 | {float(w['w_satellite']):.1%} | {float(b['tau_satellite']):.1%} | "
        f"{float(w['e_satellite']):+.1%} | {float(b['exp_cap_satellite']):.1%} |"
    )
    lines.append(
        f"| **股票合计** | **{w_e:.1%}** | **上限 {u_mv:.1%}** | "
        f"**{float(w['e_equity']):+.1%}** | **—** |"
    )
    for sym, tgt_d in sorted((b.get("tau_defensive_by_asset") or {}).items()):
        cur_d_mv = float((w.get("w_defensive_by_asset") or {}).get(sym, 0.0))
        cur_d_exp = float((w.get("e_defensive_by_asset") or {}).get(sym, 0.0))
        cap_d_exp = float((b.get("exp_cap_defensive_by_asset") or {}).get(sym, tgt_d))
        lines.append(f"| 防御 {sym} | {cur_d_mv:.1%} | {float(tgt_d):.1%} | {cur_d_exp:+.1%} | {cap_d_exp:.1%} |")
    lines.append(
        f"| 现金等价物/现金 | {float(w['w_cash_equivalents']) + float(w['w_residual_cash']):.1%} | "
        f"{float(b['tau_cash_eq']):.1%} | — | — |"
    )
    lines.append(
        f"| **账户总计** | **—** | **100.0%** | **{e_tot:.1%}** | **上限 {u_tot:.1%}** |"
    )
    lines.append("")

    # Band checks
    lines.append("检查结果")
    cs = bd.get("core_share_of_equity")
    cs_txt = f"{float(cs):.1%}" if cs is not None else "—"
    s_mark = "✗ 触发" if bd.get("structural_triggered") else "✓"
    e_mark = "✗ 触发" if (bd.get("execution_triggered") or bd.get("exposure_cap_triggered") or bd.get("defensive_leverage_triggered")) else "✓"
    lines.append(f"- ① 结构带（市值比例）：核心占股票 {cs_txt} {s_mark}")
    lines.append(f"- ② 执行带与真实敞口上限：股票市值偏离 {diff_pp:+.1f} 个百分点 {e_mark}")
    for reason in bd.get("reasons") or []:
        lines.append(f"  - {reason}")
    if plan.get("unregistered_symbols"):
        lines.append(f"- 未登记归层标的（计入卫星层）：{', '.join(plan['unregistered_symbols'])}")
    if plan.get("derisk_only") and any(a.get("deferred_for_derisk_only") for a in plan.get("adjustments") or []):
        lines.append(f"- 风控状态为 {plan.get('risk_state')}（只允许降风险）：已拆分先卖后买，买入腿延至卖出成交后下一份计划。")
    lines.append("")

    # Draft orders + explicit note when part/all of a layer's reduction comes from option holdings
    drafts = plan.get("draft_orders") or []
    option_notes: list[str] = []
    for a in plan.get("adjustments") or []:
        if a.get("deferred_for_derisk_only") or float(a.get("delta_usd") or 0.0) >= -1.0:
            continue
        layer_req = abs(float(a["delta_usd"]))
        layer_covered = sum(abs(float(d["delta_usd"])) for d in drafts if d.get("layer") == a.get("layer") and d.get("side") == "SELL")
        rem = layer_req - layer_covered
        if rem >= 500.0:
            layer_cn = {"core": "核心层", "satellite": "卫星层", "defensive": "防御层"}.get(str(a.get("layer")), str(a.get("key")))
            option_notes.append(f"- （期权人工处理）{layer_cn}尚余约 ${rem:,.0f} 减仓额来自期权持仓（正股股数已封顶），请人工平仓/减仓对应期权")

    if drafts or option_notes:
        lines.append("草拟订单（仅逾期时推送；经现有人工入口提交，仍走风控与人工审批）：")
        for d in drafts:
            side_cn = "买" if d["side"] == "BUY" else "卖"
            lines.append(f"- {side_cn} {d['symbol']} ${abs(float(d['delta_usd'])):,.0f}（{d['shares']} 股）→ `{manual_cli_command(d)}`")
        lines.extend(option_notes)
        lines.append("")

    _append_footer(lines, pending_changes=pending_changes, deferrals_20d=deferrals_20d,
                   shadow_hypotheticals=shadow_hypotheticals)
    return "\n".join(lines)


def _append_footer(
    lines: list[str],
    *,
    pending_changes: Sequence[Mapping[str, Any]],
    deferrals_20d: Sequence[Mapping[str, Any]],
    shadow_hypotheticals: Sequence[Mapping[str, Any]],
) -> None:
    if shadow_hypotheticals:
        lines.append(f"影子期假想驳回/退回记录（{len(shadow_hypotheticals)} 条）：")
        for item in shadow_hypotheticals[:5]:
            lines.append(f"- {item.get('as_of', '')} {item.get('detail', '')}")
    if pending_changes:
        lines.append("挂起的政策改动：")
        for p in pending_changes:
            lines.append(
                f"- {p.get('pending_id')}（提交 {str(p.get('submitted_at', ''))[:10]}，理由：{p.get('reason', '')}）"
                f"：{p.get('block_reason', '待满足放宽条件')}"
            )
    else:
        lines.append("挂起的政策改动：无")

    if deferrals_20d:
        summary = "；".join(
            f"{str(d.get('as_of', ''))[:10]} 主理人：\"{d.get('reason', '')}\""
            for d in deferrals_20d[:5]
        )
        lines.append(f"近 20 日暂缓：{len(deferrals_20d)} 次（{summary}）")
    else:
        lines.append("近 20 日暂缓：0 次")


def _default_push(title: str, body: str) -> None:
    from ..runtime.alerts import _push

    _push(title, body)


def maybe_push_daily_report(
    store,
    plan: Mapping[str, Any],
    report_md: str,
    *,
    push_fn: Callable[[str, str], None] | None = None,
) -> bool:
    """Push daily allocation report ONLY when action is required or plan is invalid (missing NLV)."""
    needs_push = bool(plan.get("action_required")) or (not bool(plan.get("valid")))
    if not needs_push:
        return False

    plan_id = str(plan.get("plan_id") or "")
    as_of = str(plan.get("as_of_date") or "")
    kind = "missing_nlv" if not plan.get("valid") else "daily_action"
    alert_key = f"{kind}:{plan_id}"
    exists = store.conn.execute(
        "SELECT 1 FROM allocation_alerts WHERE alert_key = ?", (alert_key,)
    ).fetchone()
    if exists is not None:
        return False

    title = (
        f"⚠️ 配置计划无效（{as_of}）"
        if not plan.get("valid")
        else f"📊 账户配置需要行动（{as_of}，{_ACTION_LABELS.get(str(plan.get('action_kind')), '调整')}）"
    )
    (push_fn or _default_push)(title, report_md)
    store.conn.execute(
        "INSERT OR IGNORE INTO allocation_alerts (alert_key, plan_id, as_of, kind, sent_at, detail_json) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (alert_key, plan_id, as_of, kind, datetime.now(timezone.utc).isoformat(),
         json.dumps({"title": title}, ensure_ascii=False)),
    )
    store.conn.commit()
    return True


def check_and_alert_overdue(
    store,
    *,
    as_of_date: str,
    recent_plans: Sequence[Mapping[str, Any]],
    push_fn: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    """Check whether an unexecuted allocation adjustment is overdue and push manual draft orders.

    `recent_plans`: ordered newest-first (or any order — deduplicated and sorted by `as_of_date` descending).
    Consecutive trading-day plans requiring action count the unexecuted streak:
    - If today's plan requires `"derisk"` and streak > `deadline_trading_days` (default 1 -> triggers on day 2),
      push overdue alert with pro-rata draft orders via existing `ats trader manual` commands.
    - Same for `"rebalance"` / `"add_risk"` when streak > `deadline_trading_days` (default 5 -> day 6).
    """
    # Deduplicate by as_of_date keeping the latest plan per trading date.
    by_day: dict[str, Mapping[str, Any]] = {}
    for item in recent_plans:
        p = item.get("payload", item) if isinstance(item, Mapping) else {}
        td = str(p.get("as_of_date") or "")
        if not td or td > as_of_date:
            continue
        if td not in by_day:
            by_day[td] = p

    ordered_days = sorted(by_day.keys(), reverse=True)
    if not ordered_days:
        return {"overdue": False, "streak_days": 0, "pushed": False}

    latest = by_day[ordered_days[0]]
    if not latest.get("valid") or not latest.get("action_required"):
        return {"overdue": False, "streak_days": 0, "pushed": False}

    action_kind = str(latest.get("action_kind") or "rebalance")
    deadline = int(latest.get("deadline_trading_days") or (1 if action_kind == "derisk" else 5))

    streak = 0
    for td in ordered_days:
        p = by_day[td]
        if not p.get("valid") or not p.get("action_required"):
            break
        # De-risking streak counts consecutive days requiring derisk; other streak counts consecutive action days.
        if action_kind == "derisk" and str(p.get("action_kind")) != "derisk":
            break
        streak += 1

    if streak <= deadline:
        return {"overdue": False, "streak_days": streak, "deadline": deadline, "pushed": False}

    plan_id = str(latest.get("plan_id") or "")
    alert_key = f"overdue:{as_of_date}:{plan_id}"
    already = store.conn.execute(
        "SELECT 1 FROM allocation_alerts WHERE alert_key = ?", (alert_key,)
    ).fetchone()
    drafts = list(latest.get("draft_orders") or [])
    commands = [manual_cli_command(d) for d in drafts]
    title = f"🚨 账户配置调整逾期未执行（{as_of_date}，连续第 {streak} 个交易日）"
    body_lines = [
        f"计划 {plan_id} 要求【{_ACTION_LABELS.get(action_kind, action_kind)}】，"
        f"已连续 {streak} 个交易日未执行（阈值 {deadline} 个交易日）。",
        "以下为按当前持仓比例分摊的草拟订单，请确认后通过现有人工入口提交（仍须经风控与人工审批）：",
        "",
    ]
    for d, cmd in zip(drafts, commands):
        side_cn = "买" if d["side"] == "BUY" else "卖"
        body_lines.append(f"- {side_cn} {d['symbol']} ${abs(float(d['delta_usd'])):,.0f}（{d['shares']} 股）")
        body_lines.append(f"  `{cmd}`")
    body = "\n".join(body_lines)

    pushed = False
    if already is None:
        (push_fn or _default_push)(title, body)
        store.conn.execute(
            "INSERT OR IGNORE INTO allocation_alerts (alert_key, plan_id, as_of, kind, sent_at, detail_json) "
            "VALUES (?, ?, ?, 'overdue', ?, ?)",
            (alert_key, plan_id, as_of_date, datetime.now(timezone.utc).isoformat(),
             json.dumps({"streak": streak, "deadline": deadline, "commands": commands}, ensure_ascii=False)),
        )
        store.conn.commit()
        pushed = True

    return {
        "overdue": True,
        "streak_days": streak,
        "deadline": deadline,
        "pushed": pushed,
        "title": title,
        "body": body,
        "commands": commands,
    }


def recent_deferrals_20d(store, *, limit: int = 20) -> list[dict[str, Any]]:
    """Count Chief allocation deferrals recorded in `decision_revisions` over the last 20 cycles."""
    rows = store.conn.execute(
        "SELECT cycle_id, created_at, payload_json FROM decision_revisions "
        "ORDER BY rowid DESC LIMIT ?",
        (max(limit * 2, 40),),
    ).fetchall()
    out: list[dict[str, Any]] = []
    seen_cycles: set[str] = set()
    for r in rows:
        cid = r["cycle_id"]
        if cid in seen_cycles:
            continue
        seen_cycles.add(cid)
        try:
            payload = json.loads(r["payload_json"] or "{}")
        except json.JSONDecodeError:
            continue
        resp = payload.get("allocation_response") or {}
        if isinstance(resp, dict) and resp.get("response") == "defer" and resp.get("reason"):
            out.append({
                "cycle_id": cid,
                "as_of": str(r["created_at"] or "")[:10],
                "reason": str(resp["reason"]),
            })
        if len(seen_cycles) >= limit:
            break
    return out
