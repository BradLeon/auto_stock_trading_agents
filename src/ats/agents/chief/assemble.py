"""Chief context assembly — read-only rendering of the research snapshot and ledger state.

Research is rendered from published projections (each line carries its projection id and
content hash); account, trade history and performance come from Internal State with their
completeness stated. No analysis table is read. Pure code, no LLM.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ...workflow.runtime_reads import scoped_read  # noqa: E402

log = logging.getLogger("ats.agents.chief.assemble")


@dataclass
class ChiefContext:
    as_of: datetime
    net_liquidation: float = 0.0
    blocks: dict[str, str] = field(default_factory=dict)   # ordered by insertion

    def as_context(self) -> str:
        parts = [f"Chief decision context @ {self.as_of:%Y-%m-%d %H:%M} UTC. "
                 f"Book size ${self.net_liquidation:,.0f}."]
        for name, text in self.blocks.items():
            if text:
                parts.append(f"## {name}\n{text}")
        return "\n\n".join(parts)

    def stats(self) -> dict:
        out = {name: len(text) for name, text in self.blocks.items()}
        out["total_chars"] = len(self.as_context())
        return out


@scoped_read("chief")
def build(*, projection_manifest=None, query_plan=None, account=None,
          fundamental_focus=None) -> ChiefContext:
    """The Chief's decision context, rendered only from governed inputs.

    Research comes from the published research snapshot (task projection envelopes);
    the account is the broker's live book (PORTFOLIO_DATA, read by the caller that also
    reviewed it for risk — pass it as `account`); trade history and performance come
    from the Internal State API (HISTORY_DATA). No analysis table is read here, and a
    missing or partial input is stated in the context, never filled in.
    """
    from ...data.consumer_api import read_input
    from ...memory import get_store
    from ...workflow.read_scope import ReadUnavailable
    from ...workflow.evaluation_clock import now as evaluation_now
    from ...workflow.runtime_reads import current_read_context

    ctx = ChiefContext(as_of=evaluation_now(timezone.utc))
    read = current_read_context()
    store = get_store()
    portfolio = account if account is not None else read_input(
        "chief", "PORTFOLIO_DATA", scope={"kind": "portfolio"})
    history = read_input("chief", "HISTORY_DATA", scope={"kind": "portfolio"}, store=store)
    ctx.net_liquidation = (portfolio.payload or {}).get("net_liquidation", 0)
    ctx.blocks["组合账本状态"] = _ledger_block(portfolio)
    ctx.blocks["风控状态"] = _risk_posture_block((history.payload or {}).get("risk_posture"), ctx.as_of)
    snapshot, detail = build_chief_snapshot(
        store, at=read.cutoff if read else ctx.as_of, projection_manifest=projection_manifest,
        query_plan=query_plan)
    if not snapshot.complete:
        raise ReadUnavailable("required Chief projections unavailable: " + gap_report(snapshot, detail))
    ctx.blocks["研究快照（六类投影）"] = projection_context_block(detail, focus=fundamental_focus,
                                                                 at=ctx.as_of)
    ctx.blocks["层级调仓提示（只提示）"] = rebalance_block(store, detail, ctx.as_of)
    if material := material_block(snapshot):
        ctx.blocks["重大事件评审（可选类别）"] = material
    if thesis := thesis_block(snapshot, at=ctx.as_of):
        ctx.blocks["持仓论点监测（可选类别）"] = thesis
    if alloc := allocation_block(snapshot, at=ctx.as_of):
        ctx.blocks["账户配置计划"] = alloc
    ctx.blocks["事件簇对齐"] = event_alignment_block(
        store, detail, [d for d in snapshot.optional_detail if d.get("role") == MATERIAL_ROLE])
    if calendar := calendar_notice_block(read.cutoff if read else ctx.as_of):
        ctx.blocks["日历事件（只显示）"] = calendar
    ctx.blocks["战绩反馈"] = _track_record_block(store, history)
    return ctx


def rebalance_block(store, detail: list[dict], now) -> str:
    """D7: the latest fresh sector allocation's layer ranks joined with this cycle's risk review (live book)."""
    from .rebalance import layer_hints

    fresh = [d for d in detail if d.get("role") == "sector_allocation" and d.get("status") == "fresh"]
    allocation = (max(fresh, key=lambda d: d["as_of"]).get("payload") or None) if fresh else None
    try:
        review = store.latest_risk_review()
    except Exception as exc:  # noqa: BLE001 - stated, never fatal to the cycle
        return f"（风控审查不可读：{str(exc)[:120]}；不给层级调仓提示）"
    return layer_hints(allocation, review, now=now)


def calendar_notice_block(as_of, product=None) -> str:
    """Index inclusions due within 14 days, from the published calendar (l1-model-layer-coverage 1.2).

    Shown so the Chief knows of passive-fund flows around a holding; no rule reads them. Empty when none.
    """
    from ...data.products.calendar import ScheduleCalendarProduct, index_inclusion_lines

    try:
        notices = (product or ScheduleCalendarProduct()).index_inclusion_notices(as_of=as_of)
    except Exception as exc:  # noqa: BLE001 - a calendar read failure is stated, never fatal to the cycle
        return f"(日历不可读，指数纳入等事件未列出：{str(exc)[:120]})"
    return "\n".join(f"- {line}" for line in index_inclusion_lines(notices))


def _canonical(value) -> str:
    """A structured value rendered independently of how it was read.

    The same payload comes back key-sorted from a replay tape and in insertion order
    from a live read; `str(dict)` would make the Chief's input — and so the replay
    key of its model request — depend on which (T0.6, 2026-10-29)."""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return str(value)


def _ledger_block(portfolio) -> str:
    """The live book: account values, then every position (options with their contract).

    Values are the broker's, in account base currency, stamped with its as-of. An
    unavailable read is stated as such — no earlier snapshot stands in for it."""
    book = portfolio.payload or {}
    if portfolio.status != "complete" or not book:
        return ("⛔ 账户实时状态不可用（" + ("；".join(portfolio.gaps) or portfolio.status)
                + "）——本轮不得基于持仓、现金或保证金做判断。")
    positions = book.get("positions") or []
    unrealized = sum(p.get("unrealized_pnl") or 0 for p in positions)
    lines = [f"来源：TWS 实时 · as_of={book.get('as_of')} · 基础货币 {book.get('base_currency', 'USD')}",
             f"净值 ${book.get('net_liquidation', 0):,.0f} · 现金 ${book.get('cash', 0):,.0f}"
             f" · 当日盈亏 ${book.get('daily_pnl', 0):,.0f} · 未实现 ${unrealized:,.0f}"
             f" · 当日已实现 ${book.get('realized_pnl', 0):,.0f}",
             f"总敞口 ${book.get('gross_exposure', 0):,.0f} · 净敞口 ${book.get('net_exposure', 0):,.0f}"
             f" · 杠杆 {book.get('leverage', 0):.2f}x"]
    if book.get("maint_margin") is not None:
        lines.append(f"保证金（{book.get('margin_source') or 'ibkr'}）：初始 ${book.get('init_margin') or 0:,.0f}"
                     f" · 维持 ${book['maint_margin']:,.0f} · 剩余流动性 ${book.get('excess_liquidity') or 0:,.0f}")
    order = lambda p: (-abs(p.get("market_value") or 0), p["symbol"],
                       str(p.get("expiry") or ""), p.get("strike") or 0)
    options = sorted((p for p in positions if p.get("sec_type") == "OPT"), key=order)
    others = sorted((p for p in positions if p.get("sec_type") != "OPT"), key=order)
    lines.append(f"持仓 {len(positions)} 项（权重 = 市值/净值）：")
    lines.append(f"正股及其他 {len(others)} 项（decisions 只能卖或减这里的正股）：")
    for p in others:
        name = p["symbol"] + (f" [{p['sec_type']}]" if p.get("sec_type") not in (None, "STK") else "")
        lines.append(_position_line(name, p, p.get("avg_cost") or 0))
    if options:
        lines.append(f"期权 {len(options)} 项（不是正股持仓；只能在 option_actions 里给人工执行的建议）：")
    for p in options:
        cost = (p.get("avg_cost") or 0) / (p.get("multiplier") or 100)   # IBKR: per contract
        side = "空头" if (p.get("qty") or 0) < 0 else "多头"
        name = (f"{p['symbol']} {p.get('expiry')} {p.get('strike'):g}{p.get('right')}"
                f" ×{p.get('multiplier') or 100:g} [{side}]")
        if p.get("delta") is not None:
            name += f" Δ={p['delta']:+.2f}"
        lines.append(_position_line(name, p, cost))
    return "\n".join(lines)


def _position_line(name: str, p: dict, cost: float) -> str:
    return (f"  {name}: {p.get('qty'):g} @ 成本 {cost:,.2f} · 现价 {p.get('market_price'):,.2f}"
            f" · 市值 ${p.get('market_value') or 0:,.0f} ({(p.get('weight') or 0):.1%})"
            f" · 未实现 ${p.get('unrealized_pnl') or 0:,.0f}"
            + (f" · {p['currency']}" if p.get("currency") not in (None, "USD") else ""))


def _risk_posture_block(posture, now) -> str:
    """The risk role's latest posture, with its age: a stale posture is shown as stale, not dropped."""
    if not posture:
        return "风控尚无评审记录；本轮订单将直接经风控闸门裁决。"
    try:
        age = (now - datetime.fromisoformat(posture["as_of"])).days
    except (KeyError, ValueError, TypeError):
        age = None
    stale = f"\n⚠ 该风控评审已 {age} 天前，姿态可能已变化，以风控闸门实时裁决为准。" if age and age >= 2 else ""
    return posture["block"] + stale


def _pct(value) -> str:
    return "无" if value is None else f"{value:+.2f}%"


def _performance_lines(perf: dict, history) -> list[str]:
    """Performance with the basis of every number beside it: which records, which window,
    and what the figure does not account for."""
    if not perf:
        return ["绩效：无记录"]
    lines = []
    first, last = perf.get("nav_first_as_of"), perf.get("nav_last_as_of")
    if perf.get("nav_points"):
        lines.append(f"账户净值：{perf['nav_points']} 个快照点 {str(first)[:10]} → {str(last)[:10]}"
                     f"（非逐日；首尾净值相除，未扣出入金）· 区间收益 {_pct(perf.get('total_return_pct'))}"
                     f" · 区间最大回撤 {_pct(perf.get('max_drawdown_pct'))}")
        try:
            age = (getattr(history, "queried_at", None) - datetime.fromisoformat(str(last))).days
        except (TypeError, ValueError):
            age = None
        if age is not None and age >= 2:
            lines.append(f"⚠ 净值快照止于 {str(last)[:10]}（{age} 天前），此后没有记录——以上收益与回撤不代表近况。")
    else:
        lines.append("账户净值：无快照记录")
    win = perf.get("win_rate")
    factor = perf.get("profit_factor")
    other = perf.get("realized_other_currencies") or {}
    lines.append(
        f"已平仓回合 {perf.get('closed_episodes', 0)}（盈 {perf.get('closed_wins', 0)} / 亏 "
        f"{perf.get('closed_losses', 0)} / 持平 {perf.get('closed_flat', 0)}）"
        f" · 胜率 {'无' if win is None else f'{win:.0%}'}（不计持平）"
        f" · 美元回合已实现合计 ${perf.get('realized_total') or 0:,.0f}"
        f" · 盈亏比 {'无' if factor is None else f'{factor:.2f}'}（仅美元回合）"
        + ("".join(f" · {ccy} 回合已实现 {total:+,.0f}（当地货币，未换算）"
                   for ccy, total in sorted(other.items())))
        + "（来源：成交台账按合约重建的回合；已实现盈亏取券商回报，缺失时按平均成本含手续费计算）")
    return lines


def _track_record_block(store, history) -> str:
    """Latest performance, recent decisions with what became of them, and recent fills.

    Trade history and performance arrive through HISTORY_DATA (Internal State). A decision
    is marked executed only when a trade row carries its cycle and symbol; otherwise it was
    proposed and never reached the broker, which is context, not a commitment.
    """
    payload = history.payload or {}
    lines = _performance_lines(payload.get("performance") or {}, history)
    lines.append(f"内部状态: {history.status} · {history.source_as_of}")
    if history.status != "complete":
        lines.append("⚠ 账本未完整对账，以下成交与绩效不得当作完整事实："
                     + ("；".join(sorted(history.gaps)) or "来源缺失或部分可用"))
    trades = payload.get("trades") or []
    sent = {(t.get("cycle_id") or "", t.get("symbol")) for t in trades}
    for d in store.recent_decisions(limit=8):
        outcome = "已下单" if (d.get("cycle_id") or "", d["symbol"]) in sent else "未下单"
        lines.append(f"  近期决策: {d['action']} {d['symbol']} "
                     f"${d.get('notional_usd') or 0:,.0f}（{outcome}）— {(d.get('rationale') or '')[:50]}")
    for held in payload.get("approved_not_executed") or []:
        lines.append(f"  已批准未执行（未下单，不计入成交与绩效）: {held['cycle_id']} — {held.get('final_outcome') or ''}")
    for f in payload.get("fills") or []:
        rp = f" realized ${f['realized_pnl']:,.0f}" if f.get("realized_pnl") is not None else ""
        lines.append(f"  近期成交: {f['side']} {f['symbol']} {f['shares']:.0f}@{f['price']:.2f}{rp}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Projection read path + research snapshot (Phase D Group 7, tasks 7.1/7.4-7.9)
# --------------------------------------------------------------------------- #

# The chief is the ONLY role allowed to aggregate every analyst's view; this
# module is where that aggregation lives. Each decision-required task maps to
# the projection scopes the chief must be able to read: multi-scope categories
# (one projection per layer / per target) are satisfied only when EVERY scope
# has a usable projection — a subset is a partial answer, not a complete one.
def projection_query_plan() -> dict[str, dict]:
    """task_id -> {role, scopes} the snapshot builder must cover."""

    from ...agent.task_projection import ProjectionScope
    from ...config import load_pead_global, load_sector_config

    g = load_pead_global()
    targets = [str(t).upper() for t in g.get("targets", [])]
    sectors = [str(s) for s in g.get("sector_review", {}).get("sectors", [])]
    layer_keys: list[str] = []
    for name in sectors:
        try:
            cfg = load_sector_config(name)
        except Exception:  # noqa: BLE001 - config problems surface in the gap report
            continue
        layer_keys += [layer.key for layer in cfg.layers]
    entity = [ProjectionScope(kind="entity", id=t) for t in targets]
    return {
        "layer_analysis": {
            "role": "layer_analysis",
            "scopes": [ProjectionScope(kind="layer", id=k) for k in layer_keys]},
        "information_brief": {"role": "information_brief", "scopes": entity},
        "sector_allocation": {
            "role": "sector_allocation",
            "scopes": [ProjectionScope(kind="sector", id=s) for s in sectors]},
        "fundamental_expectation_update": {
            "role": "fundamental_expectation_update", "scopes": entity},
        "fundamental_event_review": {
            "role": "fundamental_event_review", "scopes": entity},
        "macro_review": {"role": "macro_review",
                         "scopes": [ProjectionScope(kind="portfolio")]},
        "technical_review": {"role": "technical_review", "scopes": entity},
    }


def _envelope_from_row(row: dict, scope) -> Any:
    """Rebuild a TaskProjectionEnvelope from a decoded envelopes-table row."""
    from ...agent.task_projection import TaskProjectionEnvelope

    return TaskProjectionEnvelope(
        projection_id=row["projection_id"],
        workflow_run_id=row.get("workflow_run_id") or "",
        agent_run_id=row.get("agent_run_id") or "",
        agent_role=row["agent_role"], scope=scope, as_of=row["as_of"],
        valid_until=row.get("valid_until") or "",
        schema_name=row.get("schema_name") or "",
        schema_version=row.get("schema_version") or "v1",
        input_refs=row.get("input_refs") or [],
        data_vintage_refs=row.get("data_vintage_refs") or [],
        model_version=row.get("model_version") or "",
        prompt_version=row.get("prompt_version") or "",
        payload=row.get("payload") or {},
        content_hash=row.get("content_hash") or "",
        status=row.get("status") or "published",
        created_at=row.get("created_at") or "",
        supersedes_projection_id=row.get("supersedes_projection_id") or "")


def _latest_row(store, *, role: str, scope, projection_id: str = "",
                content_hash: str = "") -> dict | None:
    from ...workflow.read_scope import read_projection

    return read_projection(store, consumer="chief", role=role, scope=scope,
                           projection_id=projection_id, content_hash=content_hash,
                           require_usable=False)


def _latest_row_for_config(store, *, role: str, scope, required: set[str]) -> dict | None:
    """The newest published projection built from the configuration the plan freezes, else the newest one.

    "Newest" alone is not enough: on 11-25 a Layer review ran while `config/sectors/ai_hardware.yaml` carried an
    uncommitted edit, the 11-27 Sector review rejected it as `input_refs_changed` and reused the older one, and the
    Chief picked the newer by time and aborted at the lineage check (chief-daily 11-27). When nothing matches, the
    newest row is returned unchanged so `decision_requirements.validate` still refuses it.
    """
    latest = _latest_row(store, role=role, scope=scope)
    if not required or latest is None or required <= set(_envelope_from_row(latest, scope).input_refs):
        return latest
    for row in store.task_projection_envelopes(agent_role=role, scope_kind=scope.kind, scope_id=scope.id,
                                               status="published", limit=50):
        envelope = _envelope_from_row(row, scope)
        if required <= set(envelope.input_refs):
            log.warning("%s %s: newest projection %s was built from other config; reading %s (as of %s)",
                        role, scope.key, latest["projection_id"][:12], envelope.projection_id[:12], envelope.as_of)
            return _latest_row(store, role=role, scope=scope, projection_id=envelope.projection_id,
                               content_hash=envelope.content_hash)
    return latest


def scan_projection_scopes(store, *, at=None,
                           projection_manifest: list[dict] | None = None,
                           query_plan=None, config_refs: dict | None = None) -> list[dict]:
    """Per (task, scope) projection state — the fine-grained gap detail.

    `status` speaks the snapshot vocabulary: `fresh` (usable), `missing`,
    `expired`, `scope_mismatch`, `schema_mismatch`… the reason strings come
    straight from Phase A's `reuse_decision` so the report never forks terms.
    """
    from ...agent.task_projection import reuse_decision
    from ...workflow.decision_requirements import (is_coverage_gap, routine_producer_refs,
                                                   validate_routine_value_contract)
    from ...workflow.read_scope import ReadUnavailable

    manifest = None
    if projection_manifest is not None:
        manifest = {}
        for item in projection_manifest:
            manifest.setdefault((item["role"], item["scope_kind"], item["scope_id"]), []).append(item)
    detail: list[dict] = []
    for task_id, plan in (query_plan if query_plan is not None else projection_query_plan()).items():
        for scope in plan["scopes"]:
            references = (manifest.get((plan["role"], scope.kind, scope.id), [])
                          if manifest is not None else [None])
            required = (config_refs or {}).get((plan["role"], scope.kind, scope.id), set())
            if manifest is None and plan["role"] == "fundamental_expectation_update":
                latest = _latest_row_for_config(store, role=plan["role"], scope=scope, required=required)
                if latest and latest.get("agent_run_id"):
                    refs = routine_producer_refs(store, latest, scope)
                    valid = bool(refs)
                    if not valid:
                        detail.append({"task_id": task_id, "role": plan["role"],
                            "scope": scope.key, "status": "producer_unresolved",
                            "projection_id": latest["projection_id"], "content_hash": latest["content_hash"],
                            "as_of": latest["as_of"], "reason": "complete terminal Routine producer required"})
                        continue
                    references = [{"projection_id": ref, "producer_attempt": latest["agent_run_id"],
                                   "producer_run": latest["workflow_run_id"]} for ref in refs]
            first_of_scope = len(detail)
            for selected in references or [None]:
                projection_id = str(selected.get("projection_id", "")) if selected else ""
                if manifest is None and not projection_id:
                    row = _latest_row_for_config(store, role=plan["role"], scope=scope, required=required)
                else:
                    row = (_latest_row(store, role=plan["role"], scope=scope,
                                       projection_id=projection_id,
                                       content_hash=str(selected.get("content_hash", "")
                                                        if selected else ""))
                           if manifest is None or selected else None)
                if row is None:
                    detail.append({"task_id": task_id, "role": plan["role"],
                                   "scope": scope.key, "status": "missing",
                                   "projection_id": "", "content_hash": "",
                                   "as_of": "", "reason": "missing"})
                    continue
                envelope = _envelope_from_row(row, scope)
                if plan["role"] == "fundamental_expectation_update":
                    try:
                        validate_routine_value_contract(envelope.payload)
                    except ReadUnavailable as exc:
                        detail.append({"task_id":task_id, "role":plan["role"], "scope":scope.key,
                            "status":"value_unconfirmed", "projection_id":envelope.projection_id,
                            "content_hash":envelope.content_hash, "as_of":envelope.as_of,
                            "reason":str(exc)})
                        continue
                if (manifest is None and selected and selected.get("producer_attempt")
                        and (envelope.agent_run_id != selected["producer_attempt"]
                             or envelope.workflow_run_id != selected["producer_run"])):
                    detail.append({"task_id": task_id, "role": plan["role"], "scope": scope.key,
                        "status": "producer_mismatch", "projection_id": envelope.projection_id,
                        "content_hash": envelope.content_hash, "as_of": envelope.as_of,
                        "reason": "Routine member differs from complete terminal producer"})
                    continue
                reusable, reason = reuse_decision(envelope, scope=scope, at=at)
                if is_coverage_gap(envelope.payload):
                    reusable, reason = False, "uncovered"
                detail.append({"task_id": task_id, "role": plan["role"],
                               "scope": scope.key,
                               "status": "fresh" if reusable else reason,
                               "projection_id": envelope.projection_id,
                               "as_of": envelope.as_of, "reason": reason,
                               "content_hash": envelope.content_hash,
                               "payload": envelope.payload})
            # One run can publish a baseline and still state the company uncovered (a baseline built before its first
            # report): the stated gap governs every member of that scope.
            if any(row["status"] == "uncovered" for row in detail[first_of_scope:]):
                for row in detail[first_of_scope:]:
                    row.update(status="uncovered", reason="uncovered")
    return detail


def fundamental_parent_brief(store, row: dict, scope, *, at=None):
    """The information brief a Fundamental projection was built from, while still usable.

    Usable means published, reusable at `at`, and inside the brief's own freshness
    window. Returns `(envelope | None, named)`; `named` is False when the projection
    names no parent brief (nothing to align)."""
    from datetime import datetime

    from ...agent.task_projection import reuse_decision
    from ...workflow.planning import FRESHNESS_SECONDS

    own = _latest_row(store, role=row["role"], scope=scope,
                      projection_id=row["projection_id"], content_hash=row["content_hash"])
    parents = [ref.split(":")[1:3] for ref in (_envelope_from_row(own, scope).input_refs if own else [])
               if ref.startswith("projection:") and ref.count(":") == 2]
    for projection_id, content_hash in parents:
        brief = _latest_row(store, role="information_brief", scope=scope,
                            projection_id=projection_id, content_hash=content_hash)
        if brief is None:
            continue
        envelope = _envelope_from_row(brief, scope)
        reusable, _ = reuse_decision(envelope, scope=scope, at=at)
        stamp = at or datetime.now(datetime.fromisoformat(envelope.as_of).tzinfo)
        age = (stamp - datetime.fromisoformat(envelope.as_of)).total_seconds()
        if reusable and age <= FRESHNESS_SECONDS["information-brief"]:
            return envelope, True
    return None, bool(parents)


def _align_briefs_to_fundamental(store, detail: list[dict], *, at=None) -> list[dict]:
    """Select, per target, the information brief its Fundamental projection was built from.

    Briefs refresh more often than the Fundamental analysis that reads them, so the
    newest brief is often not the one a still-valid event review (or Routine update)
    consumed — and the frozen-lineage check then refuses the pair. The brief the
    Fundamental projection names is used instead (coverage only picks a Fundamental
    projection whose brief is still usable, see `fundamental_coverage`).
    """
    from ...agent.task_projection import ProjectionScope

    fundamental: dict[str, dict] = {}
    for d in detail:
        if d["role"] in ("fundamental_expectation_update", "fundamental_event_review") and d["status"] == "fresh":
            if d["scope"] not in fundamental or d["as_of"] > fundamental[d["scope"]]["as_of"]:
                fundamental[d["scope"]] = d
    aligned = []
    for d in detail:
        chosen = fundamental.get(d["scope"]) if d["role"] == "information_brief" else None
        if chosen is None:
            aligned.append(d)
            continue
        kind, _, ident = d["scope"].partition(":")
        envelope, named = fundamental_parent_brief(store, chosen, ProjectionScope(kind=kind, id=ident), at=at)
        if envelope is None or envelope.projection_id == d["projection_id"]:
            aligned.append(d)    # nothing named, or already the same brief; validation judges the rest
            continue
        aligned.append({**d, "status": "fresh", "reason": "reusable",
                        "projection_id": envelope.projection_id, "as_of": envelope.as_of,
                        "content_hash": envelope.content_hash, "payload": envelope.payload})
    return aligned


def build_chief_snapshot(store, *, at=None,
                         projection_manifest: list[dict] | None = None,
                         query_plan=None, config_refs: dict | None = None) -> tuple[Any, list[dict]]:
    """The chief's research snapshot (7.1) plus its per-scope detail.

    Multi-scope categories are satisfied only when every scope is fresh; the
    representative item records the freshest usable envelope of the category.
    The fundamental category's two modes compete per target: either mode's
    envelope may cover a target, and the winning task id is what the snapshot
    records (per the `decision/research-snapshot` contract).
    """
    from ...agent.task_projection import ProjectionScope
    from ...decision.snapshot import build_research_snapshot
    from ...workflow.run_contracts import default_registry

    def scope_from_key(key: str) -> ProjectionScope:
        kind, _, ident = key.partition(":")
        return ProjectionScope(kind=kind, id=ident)

    plan = query_plan if query_plan is not None else projection_query_plan()
    detail = scan_projection_scopes(store, at=at, projection_manifest=projection_manifest, query_plan=plan,
                                    config_refs=config_refs)
    if projection_manifest is None:
        detail = _align_briefs_to_fundamental(store, detail, at=at)
    envelopes: dict[str, Any] = {}
    required_scopes: dict[str, ProjectionScope] = {}

    def category_covered(task_id: str) -> tuple[dict | None, ProjectionScope | None]:
        """Representative fresh row when EVERY scope of the task is fresh."""
        rows = [d for d in detail if d["task_id"] == task_id]
        fresh = [d for d in rows if d["status"] == "fresh"]
        if not rows or len(fresh) != len(rows):
            return None, None
        best = max(fresh, key=lambda d: d["as_of"])
        scope = scope_from_key(best["scope"])
        row = _latest_row(store, role=plan[task_id]["role"], scope=scope,
                          projection_id=best["projection_id"],
                          content_hash=best["content_hash"])
        return (best, scope) if row is not None else (None, None)

    # Fundamental: per target, EITHER mode may cover the target; the category is
    # satisfied only when every planned target is covered by a fresh winner. A
    # per-target plan names each target under one mode only (D3-3).
    fund_scopes = {scope.key for task_id in ("fundamental_expectation_update", "fundamental_event_review")
                   for scope in plan.get(task_id, {"scopes": []})["scopes"]}
    fund_winners: dict[str, tuple[str, dict]] = {}
    for d in detail:
        if d["task_id"] not in ("fundamental_expectation_update",
                                "fundamental_event_review"):
            continue
        current = fund_winners.get(d["scope"])
        fresh, cur_fresh = d["status"] == "fresh", (current or (None, {"status": ""}))[1]["status"] == "fresh"
        if (current is None
                or (fresh and not cur_fresh)
                or (fresh and cur_fresh and d["as_of"] > current[1]["as_of"])):
            fund_winners[d["scope"]] = (d["task_id"], d)
    fund_complete = bool(fund_scopes) and all(
        scope_key in fund_winners and fund_winners[scope_key][1]["status"] == "fresh"
        for scope_key in fund_scopes)
    for task_id in ("fundamental_expectation_update", "fundamental_event_review"):
        winners = [(scope_key, entry) for scope_key, entry in fund_winners.items()
                   if entry[0] == task_id and entry[1]["status"] == "fresh"]
        if winners and fund_complete:
            best_key, best_entry = max(winners, key=lambda pair: pair[1][1]["as_of"])
            scope = scope_from_key(best_key)
            row = _latest_row(store, role=plan[task_id]["role"], scope=scope,
                              projection_id=best_entry[1]["projection_id"],
                              content_hash=best_entry[1]["content_hash"])
            if row is not None:
                envelopes[task_id] = _envelope_from_row(row, scope)
                required_scopes[task_id] = scope

    for task_id in ("layer_analysis", "information_brief", "sector_allocation",
                    "macro_review", "technical_review"):
        best, scope = category_covered(task_id)
        if best is not None and scope is not None:
            row = _latest_row(store, role=plan[task_id]["role"], scope=scope,
                              projection_id=best["projection_id"],
                              content_hash=best["content_hash"])
            envelopes[task_id] = _envelope_from_row(row, scope)
            required_scopes[task_id] = scope

    registry = default_registry()
    snapshot = build_research_snapshot(
        registry=registry, projections=envelopes,
        scope=ProjectionScope(kind="portfolio"),
        required_scopes=required_scopes or None, at=at)
    # Keep every required scope in the frozen basis, not only a category's
    # representative. Restart and mid-cycle checks must resolve all inputs.
    from ...decision.snapshot import SnapshotItem
    from ...workflow.run_contracts import ROLE_TO_CATEGORY

    items = []
    for d in detail:
        if ROLE_TO_CATEGORY.get(d["role"]) == "fundamental_analysis":
            winner = fund_winners.get(d["scope"])
            if not winner or winner[0] != d["task_id"]:
                continue
        kind, _, ident = d["scope"].partition(":")
        items.append(SnapshotItem(
            task_id=d["task_id"], agent_role=d["role"], category=ROLE_TO_CATEGORY[d["role"]],
            projection_id=d["projection_id"], content_hash=d["content_hash"], as_of=d["as_of"],
            reusable=d["status"] == "fresh", reason=d["reason"], scope_kind=kind, scope_id=ident))
    covered = {item.category for item in items}
    items.extend(item for item in snapshot.items if item.category not in covered)
    snapshot.items = items
    if "fundamental_material" in optional_categories():
        entities = sorted({sc.id for role in ("information_brief", "fundamental_expectation_update",
                                              "fundamental_event_review")
                           for sc in plan.get(role, {"scopes": []})["scopes"] if sc.kind == "entity"})
        included, excluded = material_reviews(store, at=at, entities=entities)
        snapshot.optional_items = [SnapshotItem(
            task_id=MATERIAL_ROLE, agent_role=MATERIAL_ROLE, category="fundamental_material",
            projection_id=d["projection_id"], content_hash=d["content_hash"], as_of=d["as_of"],
            reusable=True, reason="reusable", scope_kind="entity", scope_id=d["scope"].partition(":")[2])
            for d in included]
        snapshot.optional_excluded = excluded
        snapshot.optional_detail = included
    if "thesis_monitor" in optional_categories():
        included, excluded = thesis_reviews(store, at=at, symbols=thesis_symbols())
        snapshot.optional_items += [SnapshotItem(
            task_id=THESIS_ROLE, agent_role=THESIS_ROLE, category="thesis_monitor",
            projection_id=d["projection_id"], content_hash=d["content_hash"], as_of=d["as_of"],
            reusable=True, reason="reusable", scope_kind="entity", scope_id=d["scope"].partition(":")[2])
            for d in included]
        snapshot.optional_excluded += excluded
        snapshot.optional_detail += included
    if "allocation_plan" in optional_categories():
        _attach_allocation_plan(store, snapshot, at=at)
    return snapshot, detail


MATERIAL_ROLE = "fundamental_material_review"
THESIS_ROLE = "thesis_monitor"
ALLOCATION_ROLE = "allocation_plan"
# ant-decision-integration D6: a monitor run stays readable for 8 days — it covers the gap between two Saturday runs
THESIS_VALID_SECONDS = 8 * 86_400
# account-allocation-layer: covers weekends & 3-day US market holidays from the most recent closed trading day
ALLOCATION_VALID_SECONDS = 5 * 86_400


def _active_allocation_mode(store) -> str:
    from ...allocation.policy import active_allocation_policy_for_rules

    active = active_allocation_policy_for_rules(store=store)
    return active["policy"].mode if active is not None else "shadow"


def _attach_allocation_plan(store, snapshot, *, at=None) -> None:
    """Freeze the latest valid allocation plan into the research snapshot (spec decision/research-snapshot).

    - Shadow mode: optional category — missing/invalid plan is noted in `optional_excluded` and never blocks.
    - Enforce mode: required category — missing/invalid plan adds a non-reusable `SnapshotItem` to
      `snapshot.items`, marking the snapshot incomplete and blocking automatic trading.
    """
    from datetime import datetime, timezone

    from ...agent.task_projection import ProjectionScope, reuse_decision
    from ...decision.snapshot import SnapshotItem
    from ...workflow.read_scope import ReadUnavailable

    mode = _active_allocation_mode(store)
    stamp = at or datetime.now(timezone.utc)
    scope = ProjectionScope(kind="portfolio", id="PORTFOLIO")

    row = None
    unreadable_reason = ""
    try:
        row = _latest_row(store, role=ALLOCATION_ROLE, scope=scope)
    except (ReadUnavailable, PermissionError) as exc:
        unreadable_reason = f"unreadable: {exc}"

    if unreadable_reason or row is None:
        reason = unreadable_reason or "配置计划缺失"
        if mode == "enforce":
            snapshot.items.append(SnapshotItem(
                task_id=ALLOCATION_ROLE, agent_role=ALLOCATION_ROLE, category=ALLOCATION_ROLE,
                projection_id="", content_hash="", as_of="", reusable=False,
                reason=reason, scope_kind=scope.kind, scope_id=scope.id,
            ))
        else:
            snapshot.optional_excluded.append({
                "category": ALLOCATION_ROLE, "scope": scope.key, "projection_id": "", "reason": reason,
            })
        return

    envelope = _envelope_from_row(row, scope)
    ok, reason = reuse_decision(envelope, scope=scope, at=stamp)
    age = (stamp - datetime.fromisoformat(envelope.as_of)).total_seconds()
    payload = envelope.payload or {}
    plan_valid = bool(payload.get("valid"))

    if not ok or age < 0 or age > ALLOCATION_VALID_SECONDS or not plan_valid:
        if not plan_valid:
            miss = "、".join(payload.get("missing_inputs") or ["必需输入缺失"])
            fail_reason = f"配置计划无效（{miss}）"
        elif not ok:
            fail_reason = reason
        elif age > ALLOCATION_VALID_SECONDS:
            fail_reason = "配置计划过期（超过 5 天）"
        else:
            fail_reason = "配置计划晚于本轮截止时间"

        if mode == "enforce":
            snapshot.items.append(SnapshotItem(
                task_id=ALLOCATION_ROLE, agent_role=ALLOCATION_ROLE, category=ALLOCATION_ROLE,
                projection_id=envelope.projection_id, content_hash=envelope.content_hash,
                as_of=envelope.as_of, reusable=False, reason=fail_reason,
                scope_kind=scope.kind, scope_id=scope.id,
            ))
        else:
            snapshot.optional_excluded.append({
                "category": ALLOCATION_ROLE, "scope": scope.key,
                "projection_id": envelope.projection_id, "reason": fail_reason,
            })
        return

    item = SnapshotItem(
        task_id=ALLOCATION_ROLE, agent_role=ALLOCATION_ROLE, category=ALLOCATION_ROLE,
        projection_id=envelope.projection_id, content_hash=envelope.content_hash,
        as_of=envelope.as_of, reusable=True, reason="reusable",
        scope_kind=scope.kind, scope_id=scope.id,
    )
    if mode == "enforce":
        snapshot.items.append(item)
    else:
        snapshot.optional_items.append(item)
    snapshot.optional_detail.append({
        "task_id": ALLOCATION_ROLE, "role": ALLOCATION_ROLE, "scope": scope.key,
        "status": "fresh", "projection_id": envelope.projection_id,
        "content_hash": envelope.content_hash, "as_of": envelope.as_of,
        "payload": payload,
    })


def allocation_block(snapshot, *, at=None) -> str:
    """Render the frozen account allocation plan for Chief context (D2, D9)."""
    lines: list[str] = []
    for d in snapshot.optional_detail:
        if d.get("role") != ALLOCATION_ROLE:
            continue
        p = d.get("payload") or {}
        b = p.get("budgets") or {}
        w = p.get("weights") or {}
        mode_cn = "强制模式" if p.get("policy_mode") == "enforce" else "影子模式"
        lines.append(
            f"### 计划 {p.get('plan_id')} · {p.get('as_of_date')}（政策 {p.get('policy_version_id')}，{mode_cn}）"
            f"{_age(d.get('as_of'), at)}（{d['projection_id']}）"
        )
        lines.append(
            f"- 分仓缩放系数：核心 λ_C = {float(b.get('lam_core', 1.0)):.2f}"
            f"（波动 {float(b.get('lambda_vol_core', 1.0)):.2f} / 地板 {float(b.get('lambda_floor', 1.0)):.2f}）· "
            f"卫星 λ_S = {float(b.get('lam_satellite', 1.0)):.2f}"
            f"（波动 {float(b.get('lambda_vol_satellite', 1.0)):.2f} / 地板 {float(b.get('lambda_floor', 1.0)):.2f}）"
        )
        lines.append(
            f"- 市值预算（30/20/50 市值口径，不限制期权加杠杆）："
            f"核心 {float(w.get('w_core', 0)):.1%} / 目标 {float(b.get('tau_core', 0)):.1%} · "
            f"卫星 {float(w.get('w_satellite', 0)):.1%} / 目标 {float(b.get('tau_satellite', 0)):.1%} · "
            f"股票合计 {float(w.get('w_equity', 0)):.1%} / 上限 {float(b.get('equity_mv_cap', 0)):.1%} · "
            f"防御 {float(w.get('w_defensive', 0)):.1%} / 目标 {float(b.get('tau_defensive', 0)):.1%}"
        )
        lines.append(
            f"- 真实经济敞口上限（含期权 delta 与杠杆 ETF）："
            f"防御 {float(w.get('e_defensive', 0)):.1%} / 上限 {float(b.get('exp_cap_defensive', 0.2)):.1%}（禁杠杆）· "
            f"核心 {float(w.get('e_core', 0)):.1%} / 上限 {float(b.get('exp_cap_core', 0.9)):.1%} · "
            f"卫星 {float(w.get('e_satellite', 0)):.1%} / 上限 {float(b.get('exp_cap_satellite', 1.0)):.1%} · "
            f"总计 {float(w.get('e_total', 0)):.1%} / 上限 {float(b.get('exp_cap_total', 2.0)):.1%}"
        )
        sat_rem = float(b.get("tau_satellite", 0.0)) - float(w.get("w_satellite", 0.0))
        lines.append(f"- 卫星剩余市值额度：{sat_rem:+.1%}（超出部分须通过卖出其他卫星股票换仓腾出）")
        if p.get("action_required"):
            adjs = [a for a in (p.get("adjustments") or []) if not a.get("deferred_for_derisk_only")]
            adj_str = "；".join(
                f"{a['key']} {'+' if float(a['delta_weight']) > 0 else ''}{float(a['delta_weight']) * 100:.1f}% "
                f"(${float(a['delta_usd']):+,.0f})"
                for a in adjs
            ) or "见超限原因"
            lines.append(
                f"- **要求层间调整（{p.get('action_kind')}，截止 {p.get('deadline_trading_days')} 个交易日）**：{adj_str}"
            )
            lines.append(
                f"- **承接义务**：修订必须填写 `allocation_plan_id=\"{p.get('plan_id')}\"`，"
                "并在订单中承接上述调整方向（卫星层减/买哪几只由你决定），或在 `allocation_response` 中写明暂缓理由（≥15字）。"
                "账户总仓位以配置计划为准，技术面读数只用于卫星内部取舍，不得仅凭技术面下调核心层 QQQ 而不留暂缓理由。"
            )
        else:
            lines.append("- 本日状态：无需层间调整。")
    lines += [
        f"- 配置计划未纳入（{x['scope']}）：{x['reason']}"
        for x in snapshot.optional_excluded if x.get("category") == ALLOCATION_ROLE
    ]
    return "\n".join(lines)


def thesis_symbols() -> list[str]:
    """Symbols with a holding-thesis monitor config (config/thesis/<SYM>.yaml)."""
    from ...config import REPO_ROOT

    return sorted(p.stem.upper() for p in (REPO_ROOT / "config" / "thesis").glob("*.yaml"))


def thesis_reviews(store, *, at=None, symbols=()) -> tuple[list[dict], list[dict]]:
    """Valid holding-thesis monitor runs for the snapshot, and the ones left out with the reason.

    Valid = published, reusable at `at`, not newer than `at`, and at most 8 days old. An expired one is named in the
    detail and never blocks the cycle (spec decision/research-snapshot).
    """
    from datetime import datetime, timezone

    from ...agent.task_projection import ProjectionScope, reuse_decision
    from ...workflow.read_scope import ReadUnavailable

    stamp = at or datetime.now(timezone.utc)
    included, excluded = [], []
    for symbol in symbols:
        scope = ProjectionScope(kind="entity", id=symbol)
        try:
            row = _latest_row(store, role=THESIS_ROLE, scope=scope)
        except (ReadUnavailable, PermissionError) as exc:
            excluded.append({"category": "thesis_monitor", "scope": scope.key, "projection_id": "",
                             "reason": f"unreadable: {exc}"})
            continue
        if row is None:
            continue
        envelope = _envelope_from_row(row, scope)
        ok, reason = reuse_decision(envelope, scope=scope, at=stamp)
        age = (stamp - datetime.fromisoformat(envelope.as_of)).total_seconds()
        if not ok or age < 0 or age > THESIS_VALID_SECONDS:
            excluded.append({"category": "thesis_monitor", "scope": scope.key, "projection_id": envelope.projection_id,
                             "reason": reason if not ok else "过期（超过 8 天）" if age > 0 else "晚于本轮截止时间"})
            continue
        included.append({"task_id": THESIS_ROLE, "role": THESIS_ROLE, "scope": scope.key,
                         "status": "fresh", "projection_id": envelope.projection_id,
                         "content_hash": envelope.content_hash, "as_of": envelope.as_of,
                         "payload": envelope.payload})
    return included, excluded


def actionable_exits(optional_detail: list[dict]) -> dict[str, list[str]]:
    """symbol -> exit rule ids that hold at a review point (the only exit signals the Chief must answer)."""
    out: dict[str, list[str]] = {}
    for d in optional_detail:
        p = d.get("payload") or {}
        if d.get("role") != THESIS_ROLE or not (p.get("review_point") and p.get("exit_signal")):
            continue
        ids = [r["id"] for r in p.get("rules") or [] if r.get("kind") == "exit" and r.get("outcome") == "成立"]
        if ids:
            out[str(p.get("entity") or d["scope"].partition(":")[2]).upper()] = ids
    return out


def _tiers_line(symbol: str) -> str:
    """The symbol's position tiers (config/thesis/<SYM>.yaml `tiers`), or "" when none are declared."""
    from ...config import load_thesis_config

    try:
        tiers = load_thesis_config(symbol).tiers
    except Exception as exc:  # noqa: BLE001 - a broken config is stated, never fatal to the cycle
        return f"- 仓位档位：配置不可读（{str(exc)[:120]}）"
    if tiers is None:
        return ""
    return (f"- 仓位档位：观察仓 {tiers.observe:.1%} · 标准仓 {tiers.standard:.1%} · 目标仓 {tiers.target:.1%}"
            "（因监测信号增减时以档位为 target_weight，一次只跨一档）")


def thesis_block(snapshot, *, at=None) -> str:
    """D6: rule outcomes, review point, no-add window and a reading summary; the model's notes only as an aside."""
    lines: list[str] = []
    for d in snapshot.optional_detail:
        if d.get("role") != THESIS_ROLE:
            continue
        p = d.get("payload") or {}
        lines.append(f"### {p.get('entity')} · {p.get('run_date')} · 结论：{p.get('conclusion')}"
                     f"{_age(d.get('as_of'), at)}（{d['projection_id']}）")
        lines.append(f"- 复核点：{'是（' + '；'.join(p.get('review_reasons') or []) + '）' if p.get('review_point') else '否（信号只记录，不可行动）'}")
        lines.append(f"- 加仓禁止：{'是（' + '；'.join(p.get('no_add_reasons') or []) + '）' if p.get('no_add') else '否'}")
        lines.append(f"- 信号：退出 {'有' if p.get('exit_signal') else '无'} · 减仓 {p.get('reduce_signal')}"
                     f"{'（' + '、'.join(p.get('reduce_questions') or []) + '）' if p.get('reduce_questions') else ''}"
                     f" · 加仓条件 {'全部满足' if p.get('add_signal') else '未全部满足'}")
        if p.get("priority_note"):
            lines.append(f"- 信号优先级：{p['priority_note']}")
        lines.append("- 规则结果：" + "；".join(f"{r['id']}（{r.get('label') or r['kind']}）{r['outcome']}"
                                              for r in p.get("rules") or []))
        for r in p.get("rules") or []:
            if r.get("outcome") in ("成立", "满足") and r.get("basis"):
                lines.append(f"  - {r['id']} 依据：{str(r['basis'])[:400]}")
        bad = [i for i in p.get("indicators") or [] if i.get("verdict") == "恶化"]
        if bad:
            lines.append("- 恶化的指标：" + "；".join(f"{i['key']}：{str(i.get('basis') or '')[:200]}" for i in bad))
        if tiers := _tiers_line(str(p.get("entity") or "")):
            lines.append(tiers)
        narration = p.get("narration") or {}
        if narration.get("summary"):
            lines.append(f"- （附注，模型解释，不改变上面的判定）{narration['summary']}")
    exits = actionable_exits(snapshot.optional_detail)
    if exits:
        lines.append("")
        lines.append("**必须表态**：" + "；".join(f"{s} 的 {'、'.join(ids)}" for s, ids in exits.items())
                     + "。在 signal_responses 里逐条给出清仓提案（action=sell、target_weight=0，退出不受档位约束）"
                     "或不执行的理由，缺了修订会被退回。")
    lines += [f"- 未纳入 {x['scope']} {x.get('projection_id') or ''}：{x['reason']}"
              for x in snapshot.optional_excluded if x.get("category") == "thesis_monitor"]
    return "\n".join(lines)


def optional_categories(profile_id: str = "ai_hardware") -> dict[str, str]:
    """Optional decision categories declared in config/workflow/decision_profiles.yaml (category -> role)."""
    from ...config import REPO_ROOT
    from ...workflow.yaml_cache import load_yaml

    try:
        doc = load_yaml(REPO_ROOT / "config" / "workflow" / "decision_profiles.yaml") or {}
    except Exception:  # noqa: BLE001 - no profile, no optional category
        return {}
    # Top-level, not inside the profile: the plan hashes the profile dict (see the YAML comment).
    return dict((doc.get("optional_categories") or {}).get(profile_id) or {})


def _brief_components(store, brief_id: str) -> dict[str, dict] | None:
    """component_id -> component of one information brief, or None when the brief is not a published brief."""
    row = store.get_task_projection(brief_id)
    if row is None or row.get("status") != "published" or row.get("agent_role") != "information_brief":
        return None
    payload = row.get("payload") or {}
    if isinstance(payload, str):
        import json

        payload = json.loads(payload or "{}")
    return {str(c.get("component_id")): c for c in payload.get("event_components") or []}


def material_reviews(store, *, at=None, entities=()) -> tuple[list[dict], list[dict]]:
    """Valid material-event reviews for the snapshot, and the ones left out with the reason.

    Valid = published, reusable at `at`, inside the task's 14-day freshness, and every component it cites still
    readable in a published brief. A broken one is dropped and named; it never blocks the cycle.
    """
    from datetime import datetime, timezone

    from ...agent.task_projection import ProjectionScope, reuse_decision
    from ...workflow.planning import FRESHNESS_SECONDS
    from ...workflow.read_scope import ReadUnavailable

    included, excluded = [], []
    for entity in entities:
        scope = ProjectionScope(kind="entity", id=entity)
        try:
            row = _latest_row(store, role="fundamental_material_review", scope=scope)
        except (ReadUnavailable, PermissionError) as exc:
            excluded.append({"scope": scope.key, "projection_id": "", "reason": f"unreadable: {exc}"})
            continue
        if row is None:
            continue
        envelope = _envelope_from_row(row, scope)
        stamp = at or datetime.now(timezone.utc)
        ok, reason = reuse_decision(envelope, scope=scope, at=stamp)
        age = (stamp - datetime.fromisoformat(envelope.as_of)).total_seconds()
        if not ok or age > FRESHNESS_SECONDS["fundamental-material"]:
            excluded.append({"scope": scope.key, "projection_id": envelope.projection_id,
                             "reason": reason if not ok else "expired"})
            continue
        broken = []
        for ref in envelope.payload.get("component_refs") or []:
            brief_id, _, component_id = str(ref).partition("#")
            components = _brief_components(store, brief_id)
            if components is None or (component_id and component_id not in components):
                broken.append(str(ref))
        if broken:
            excluded.append({"scope": scope.key, "projection_id": envelope.projection_id,
                             "reason": "lineage: cited components unavailable " + ", ".join(broken)})
            continue
        included.append({"task_id": MATERIAL_ROLE, "role": MATERIAL_ROLE, "scope": scope.key,
                         "status": "fresh", "projection_id": envelope.projection_id,
                         "content_hash": envelope.content_hash, "as_of": envelope.as_of,
                         "payload": envelope.payload})
    return included, excluded


def event_alignment_block(store, detail: list[dict], material: list[dict]) -> str:
    """One heading per event cluster: the material reviews, layer risk claims / shocks / cross-scope claims, and
    the sector downgrade reasons that cite the same cluster's components (event-impact-routing D9).

    Grouped in code so the Chief does not have to — and cannot miss — that several assessments are parts of
    one event. Empty when nothing in the snapshot cites a component.
    """
    cache: dict[str, dict | None] = {}

    def component(ref: str) -> dict:
        brief_id, _, component_id = str(ref).partition("#")
        if brief_id not in cache:
            cache[brief_id] = _brief_components(store, brief_id)
        return (cache[brief_id] or {}).get(component_id) or {}

    clusters: dict[str, list[str]] = {}
    titles: dict[str, str] = {}
    layer_ids: dict[str, set[str]] = {}       # cluster -> risk claim / shock ids that cite it

    def add(ref: str, line: str, ids: tuple[str, ...] = ()) -> None:
        comp = component(ref)
        key = str(comp.get("cluster_key") or f"未解析:{ref}")
        titles.setdefault(key, str(comp.get("content") or ""))
        clusters.setdefault(key, [])
        if line not in clusters[key]:
            clusters[key].append(line)
        layer_ids.setdefault(key, set()).update(ids)

    for d in material:
        p = d.get("payload") or {}
        refs = list(p.get("component_refs") or [])
        for ref in refs:
            add(ref, f"- 基本面重大事件评审 {d['scope']}（成分 {', '.join(refs)}）：论点 {p.get('thesis_status')} · "
                     f"影响 {p.get('expectation_effect')} · 方向 {p.get('direction')} · {str(p.get('narrative') or '')[:160]}")
    for d in detail:
        if d.get("status") != "fresh":
            continue
        p = d.get("payload") or {}
        if d["role"] == "layer_analysis":
            layer = p.get("layer") or d["scope"]
            for r in p.get("risk_claims") or []:
                for ref in r.get("component_refs") or []:
                    add(ref, f"- {layer} 风险命题 {r.get('claim_id')}：{r.get('status')}（独立来源 "
                             f"{r.get('independent_sources')}，权威 {r.get('authoritative_sources')}；成分 "
                             f"{', '.join(r.get('component_refs') or [])}）", (str(r.get("claim_id")),))
            for sh in p.get("off_thesis_shocks") or []:
                for ref in sh.get("component_refs") or []:
                    add(ref, f"- {layer} 论点外冲击 {sh.get('shock_id')}：{sh.get('materiality')}/{sh.get('direction')}"
                             f" · {sh.get('summary')}（至 {str(sh.get('expires_at'))[:10]}；成分 "
                             f"{', '.join(sh.get('component_refs') or [])}）", (str(sh.get("shock_id")),))
            for c in p.get("cross_scope_claims") or []:
                add(c.get("component_ref"), f"- {layer} 补认领 {c.get('from_entity')} 的公司事件（成分 "
                                            f"{c.get('component_ref')}）：{c.get('transmission')}")
    for d in detail:
        if d.get("status") != "fresh" or d["role"] != "sector_allocation":
            continue
        for layer in (d.get("payload") or {}).get("layers") or []:
            for reason in layer.get("downgrade_reasons") or []:
                # Only the ids the downgrade RESTS ON ("依据 a、b）"), not ids its rationale merely mentions — the replay's
                # rationale named two shocks as "not a basis" and the line landed under their clusters too.
                cited = reason.split("依据 ", 1)[1].split("）", 1)[0] if "依据 " in reason else reason
                for key, ids in layer_ids.items():
                    if any(i and i in {x.strip() for x in cited.split("、")} for i in ids):
                        line = f"- 行业配置下调 {reason}"
                        if line not in clusters[key]:
                            clusters[key].append(line)
    if not clusters:
        return ""
    out = ["> 同一事件簇下的多份评估是**同一件事的不同部分**：基本面评估公司特有部分，层次分析评估整层共同部分，"
           "行业配置的下调是层次分析建议的执行结果。**不得重复计算**——不要把它们当作三条独立的利空或利多。"]
    for key in sorted(clusters):
        out.append(f"\n### 事件簇 {key}" + (f" — {titles[key][:80]}" if titles.get(key) else ""))
        out += clusters[key]
    return "\n".join(out)


def projection_context_block(detail: list[dict], focus: dict | None = None,
                             at: datetime | None = None) -> str:
    """The analysts' categories rendered FROM projections (7.4) — never from legacy tables.

    A category with no usable projection is listed as 缺失, never omitted and
    never substituted with an empty string (7.5). A fundamental projection's
    `direction` is presented as a research input; no code path maps it to a
    trading action (7.9).
    """
    by_task: dict[str, list[dict]] = {}
    for d in detail:
        by_task.setdefault(d["task_id"], []).append(d)

    def line(task_id: str, label: str) -> str:
        rows = by_task.get(task_id, [])
        if task_id == "fundamental_expectation_update":
            # 例行与事件是同一类别的两种模式：任一模式覆盖即呈现该模式。
            rows = rows + by_task.get("fundamental_event_review", [])
        fresh = [r for r in rows if r["status"] == "fresh"]
        if not fresh:
            reasons = sorted({r["status"] for r in rows}) or {"missing"}
            return f"- {label}: **缺失**（{', '.join(sorted(reasons))}；{len(rows)} 个作用域均不可用）"
        best = max(fresh, key=lambda r: r["as_of"])
        scopes, usable = {r["scope"] for r in rows}, {r["scope"] for r in fresh}
        # No id here: a truncated id was copied by the Chief and failed the reference audit
        # (2026-11-16). The full id appears once, on the projection's own line below.
        head = (f"- {label}: {len(usable)}/{len(scopes)} 个作用域可用 · 最新截至 "
                f"{best['as_of']}{_age(best['as_of'], at)}")
        payload = best.get("payload") or {}
        if task_id == "layer_analysis":
            head += f" · status={payload.get('status')} · {payload.get('summary', '')[:80]}"
            if payload.get("cross_section"):
                head += f" · 横截面 {len(payload['cross_section'])} 个标的（依据 {payload.get('cross_section_basis', '')}）"
        elif task_id == "sector_allocation":
            head += (f" · stance={payload.get('stance')} · "
                     f"target_weight={payload.get('target_weight')}")
            if payload.get("layers"):
                head += (f" · {len(payload['layers'])} 层 / {len(payload.get('names', []))} 个标的"
                         + ("" if payload.get("rotation_available") in (None, True) else " · 轮动合成不可用"))
            calls, no_call, by_evidence = [], [], []
            for n in payload.get("names") or []:
                if n.get("basis") == "证据读数":
                    by_evidence.append(f"{n['layer']} {n['symbol']} 第{n.get('rank')}/{n.get('ranked')}")
                if n.get("basis") == "非量化":
                    calls.append(f"{n['layer']} {n['symbol']} {n.get('view') or '—'}")
                elif n.get("basis") == "无判断":
                    no_call.append(f"{n['layer']} {n['symbol']}")
            if by_evidence:  # L1 (12-08): ranked by the cross-section claim readings, not financials
                head += f"\n    层内排名依据截面命题读数（非财务）：{'、'.join(by_evidence)}"
            if calls:        # unsized since 12-08: a call, not a weight
                head += f"\n    无截面成员（层分析师判断，不给权重）：{'、'.join(calls)}"
            if no_call:
                head += f"\n    无截面、无判断：{'、'.join(no_call)}"
            for d in payload.get("cross_section_divergence") or []:
                moat = f" moat={d['moat_pricing']:+.1f}" if d.get("moat_pricing") is not None else ""
                head += (f"\n    截面（{d['layer']}）{d['symbol']} 量化第{d['quant_rank']} → 复合第{d['rank']}{moat}"
                         + (f" 依据：{d['rationale']}" if d.get("rationale") else "")
                         + "（仅供参考，不是权重）")
        elif task_id in ("fundamental_expectation_update",
                         "fundamental_event_review"):
            if "direction" in payload:
                head += (f" · direction={int(payload['direction']):+d}"
                         "（研究输入：预期差方向，非交易指令）")
            if payload.get("new_value") is not None:
                head += f" · {payload.get('metric')}={payload.get('new_value')}"
            elif payload.get("metric") == "narrative":
                head += " · 定性叙事更新（无可量化 KPI 读数）"
            head += f" · {(payload.get('narrative') or payload.get('driver') or '')[:80]}"
            baseline = payload.get("baseline")
            if baseline:
                consensus = baseline.get("consensus") or {}
                head += (f" · 财报前基线：{len(baseline.get('expectation_table') or [])} 维预期表"
                         + (" · 含共识" if consensus.get("eps") or consensus.get("revenue") else " · 共识缺失")
                         + (" · 含期权隐含" if baseline.get("market_implied") else " · 期权隐含缺失"))
            if payload.get("change_class"):
                head += f" · 归类={payload['change_class']}"
            if payload.get("comparison_basis"):
                head += f" · 对照基础={payload['comparison_basis']}"
        elif task_id == "macro_review":
            head += f" · regime={payload.get('regime')} · {payload.get('summary', '')[:80]}"
            if payload.get("quadrant"):
                head += (f" · 象限={payload['quadrant']}({payload.get('quadrant_state', '')})"
                         f" · 叙事 regime={payload.get('narrative_regime', '')[:60]}")
        elif task_id == "technical_review":
            head += f" · signal={payload.get('signal')} · {payload.get('summary', '')[:80]}"
            if payload.get("suggested_exposure") is not None:
                head += f" · 建议敞口上限={payload['suggested_exposure']:.0%}（非交易指令）"
        return head

    lines = []
    focus = focus or {}
    if focus.get("event_entities"):
        lines.append("- 本轮事件标的（财报 / 公告后的事件评审）：" + "、".join(focus["event_entities"]))
    if focus.get("fundamental_uncovered"):
        lines.append("- 无新近基本面研究（例行与事件评审均已过期或本轮未产出；本轮不阻断，不得当作“没有意见”；这些标的只允许持有或减仓，买入/加仓会被风控驳回）："
                     + "、".join(focus["fundamental_uncovered"]))
    if focus.get("technical_uncovered"):
        lines.append("- 技术面缺失（本轮行情拉取失败或读数已过期；本轮不阻断，不得当作“没有意见”；这些标的本轮不出任何订单，买卖都会被风控驳回）："
                     + "、".join(focus["technical_uncovered"]))
    lines += [
        line("layer_analysis", "层级分析"),
        line("sector_allocation", "行业配置"),
        line("fundamental_expectation_update", "基本面（例行/事件）"),
        line("macro_review", "宏观评审"),
        line("technical_review", "技术面评审"),
    ]
    import json

    # Render every analyst opinion with a fully resolvable ID and hash. The
    # category summary alone loses scopes and the content that Chief must see.
    # The information brief is the analysts' source material, not an opinion:
    # it stays in the frozen snapshot (lineage, freshness) but is not shown.
    lines.extend(
        f"- {d['role']} [{d['scope']}] {d['status']} · as_of={d.get('as_of') or '—'}"
        f"{_age(d.get('as_of'), at)} · {d['projection_id']} "
        f"sha256={d['content_hash']} · " + json.dumps(
            {k: v for k, v in (d.get("payload") or {}).items() if k not in _BOOKKEEPING},
            ensure_ascii=False)
        for d in detail if d["task_id"] not in NOT_RENDERED)
    return "\n".join(lines)


def material_block(snapshot) -> str:
    """The optional material-event reviews in the snapshot, and the ones left out (never a gap)."""
    import json

    lines = [f"- {d['role']} [{d['scope']}] fresh · {d['projection_id']} sha256={d['content_hash']} · "
             + json.dumps({k: v for k, v in (d.get("payload") or {}).items() if k not in _BOOKKEEPING},
                          ensure_ascii=False)
             for d in snapshot.optional_detail if d.get("role") == MATERIAL_ROLE]
    lines += [f"- 未纳入 {x['scope']} {x.get('projection_id') or ''}：{x['reason']}" for x in snapshot.optional_excluded
              if x.get("category", "fundamental_material") == "fundamental_material"]
    return "\n".join(lines)


def _age(as_of, at: datetime | None) -> str:
    """`（距本轮 4.5 天）` — how old a projection is when the Chief reads it."""
    from ..provenance import age_text, parse_time

    stamp = parse_time(as_of)
    if at is None or stamp is None:
        return ""
    return f"（距本轮 {age_text(stamp, at).removesuffix('前')}）"


# Research the Chief does not read directly (see projection_context_block).
NOT_RENDERED = frozenset({"information_brief"})
# Payload fields that identify the schema or point at evidence rows: the projection
# id and hash already resolve them, and the Chief cannot follow a bare row id.
_BOOKKEEPING = frozenset({"schema_name", "schema_version", "evidence_refs", "fact_refs"})


TASK_TO_CATEGORY = {
    "layer_analysis": "layer_analysis",
    "information_brief": "information_brief",
    "sector_allocation": "sector_allocation",
    "fundamental_expectation_update": "fundamental_analysis",
    "fundamental_event_review": "fundamental_analysis",
    "macro_review": "macro_review",
    "technical_review": "technical_review",
}


CATEGORY_LABELS: dict[str, str] = {
    "layer_analysis": "层级分析",
    "information_brief": "信息简报",
    "sector_allocation": "行业配置",
    "fundamental_analysis": "基本面",
    "macro_review": "宏观评审",
    "technical_review": "技术面评审",
}


def gap_report(snapshot, detail: list[dict]) -> str:
    """The incomplete-run report (7.8): what is missing/expired/failed, and why.

    This report is NOT a decision input: the graph stores it on
    `state.gap_report` and blocks the cycle before any context is assembled.
    """
    gaps = snapshot.gaps()
    lines = [f"研究快照不完整（{len(gaps)}/{len(snapshot.items)} 类缺口），"
             "决策周期被阻断 — 以下类别不得当作「没有意见」继续决策："]
    gap_categories = {item.category for item in gaps}
    for category in sorted(gap_categories):
        label = CATEGORY_LABELS.get(category, category)
        task_rows = [d for d in detail if TASK_TO_CATEGORY.get(d["task_id"]) == category]
        bad = [d for d in task_rows if d["status"] != "fresh"]
        for d in sorted(bad, key=lambda x: x["scope"]):
            lines.append(f"- {label}（{category}）· {d['scope']}: {d['status']}"
                         + (f"（{d['reason']}）" if d["reason"] != d["status"] else ""))
    lines.append("影响范围：不进入主理人决策、审批与执行；缺口补齐后需以新快照重新发起决策周期。")
    return "\n".join(lines)
