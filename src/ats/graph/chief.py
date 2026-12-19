"""Chief decision graph (LangGraph) — the ONE funnel every order flows through.

    START → assemble_context → chief_decide → risk_gate → persist_decision
    persist_decision → (route) → boss_review | END      # no decisions / --no-execute
    boss_review(interrupt) → trader → persist → END

All trading workflows converge here: chief 每日收口 (source=scheduled), PEAD
event trades (pead-chief), manual chief runs (chief), and the trader CLI
(stored-decisions / manual, decide=False with seed_decisions). The risk gate
runs BEFORE the approval interrupt so the Boss reviews post-risk decisions;
the decision is persisted BEFORE the interrupt so the audit trail exists even
if the Boss never answers the card. Async channels (Feishu) resume via
checkpoint + thread_id (`ats serve`).
"""

from __future__ import annotations

from ats.workflow.evaluation_clock import now as evaluation_now

import logging
from datetime import datetime, timezone

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from ..schemas.channel import ApprovalRequest
from ..schemas.decision import BossApproval, TradeDecision
from .chief_state import ChiefDecisionState

log = logging.getLogger("ats.graph.chief")

# Sources whose decisions are the Chief's own -> persisted to the decisions table.
# trader CLI sources (manual / stored-decisions) skip it: manual orders are not
# chief decisions, and stored-decisions would duplicate rows already there.
CHIEF_SOURCES = ("chief", "scheduled", "pead-chief")


def _now() -> datetime:
    return evaluation_now(timezone.utc)


from ..workflow.runtime_reads import decision_read, scoped_read  # noqa: E402


@scoped_read("chief")
def assemble_context(state: ChiefDecisionState) -> dict:
    from ..data.products import workflow_data_boundary
    from ..trader import execute as texec

    out: dict = {}
    boundary = workflow_data_boundary("chief_graph")
    log.info("chief input boundary: consumer=%s", boundary.consumer)
    if not state.event_data:
        out["event_data"] = texec.pead_event_data()
    if not state.decide:
        return out
    from ..agents.chief import assemble
    from ..memory import get_store

    store = get_store()
    from ..workflow import decision_requirements as dr

    try:
        requirements = (state.decision_requirements or state.research_snapshot.get("requirements")
                        or dr.standalone(state, store))
    except dr.EventCycleWithoutEvents as exc:
        report = f"事件周期没有可用的事件评审，决策周期被阻断（不创建周期、不产出决策）：{exc}"
        print(f"🚧 {report}")
        out.update(gap_report=report, context_text="", context_stats={},
                   net_liquidation=0, actionable_scores=[])
        return out
    plan = dr.restore(requirements)
    selected_plan = dr.query_plan(plan)
    # Phase D 7.1: fix the research snapshot BEFORE any decision context is
    # used — per-category projection ids, content hashes, as-of and freshness.
    from ..workflow.runtime_reads import current_read_context
    read = current_read_context()
    snapshot, detail = assemble.build_chief_snapshot(
        store, at=read.cutoff if read else state.as_of, query_plan=selected_plan,
        projection_manifest=requirements.get("manifest"), config_refs=dr.config_refs_by_scope(plan))
    dr.attach(snapshot, requirements, detail)
    out["research_snapshot"] = snapshot.to_payload()
    if not snapshot.complete:
        # 7.2/7.5/7.8: an incomplete snapshot blocks the cycle BEFORE any write
        # and before any context is assembled. The gap report is stored on the
        # state only — it is never a decision input.
        report = assemble.gap_report(snapshot, detail)
        print(f"🚧 研究快照不完整 — 决策周期阻断（不创建周期、不产出决策）\n{report}")
        out.update(gap_report=report, context_text="", context_stats={},
                   net_liquidation=0, actionable_scores=[])
        return out
    dr.validate(store, snapshot.to_payload(), at=state.as_of)
    account = None
    if state.use_broker:
        # The book the Chief sees and the posture it proposes inside are taken from
        # one live read; without it there is no account to decide on.
        from ..data.consumer_api import read_input
        from ..broker.account import account_broker

        account = read_input("chief", "PORTFOLIO_DATA", scope={"kind": "portfolio"},
                             broker=account_broker())
        if account.status != "complete" or not account.payload:
            report = ("账户实时状态不可用，决策周期被阻断（不创建周期、不产出决策）："
                      + ("；".join(account.gaps) or account.status))
            print(f"🚧 {report}")
            out.update(gap_report=report, context_text="", context_stats={},
                       net_liquidation=0, actionable_scores=[])
            return out
        from ..agents.risk_officer.review import record_posture
        from ..schemas.portfolio import PortfolioSnapshot

        record_posture(PortfolioSnapshot.model_validate(account.payload))
    ctx = assemble.build(query_plan=selected_plan,
                         projection_manifest=snapshot.requirements["manifest"], account=account,
                         fundamental_focus={key: plan.task_inputs.get(key) or []
                                            for key in ("event_entities", "fundamental_uncovered",
                                                        "technical_uncovered")})
    if state.use_broker:
        # 2026-11-26: name the collection points that are not current, first in the context (the model discounts
        # them), at the top of the report, and — for a live cycle — in one Feishu message. Offline/test runs skip
        # it: it reads the production collection ledger.
        from ..runtime import input_freshness

        stale = input_freshness.stale_sources(now=state.as_of)
        if stale:
            ctx.blocks = {input_freshness.BLOCK_TITLE: input_freshness.block(stale, now=state.as_of), **ctx.blocks}
            if state.execute and not state.dry_run:
                input_freshness.notify(state.cycle_id, stale, now=state.as_of)
    log.info("chief context: %s", ctx.stats())
    out.update(context_text=ctx.as_context(), context_stats=ctx.stats(),
               net_liquidation=ctx.net_liquidation, actionable_scores=[])
    return out


def route_after_assemble(state: ChiefDecisionState) -> str:
    """7.2: an incomplete snapshot never reaches chief_decide — the refusal
    happens before the decision cycle is written, so no empty cycle exists."""
    if state.gap_report:
        return "end"
    return "decide"


def chief_decide(state: ChiefDecisionState) -> dict:
    if not state.decide:
        return {"decisions": list(state.seed_decisions), "proposed_at": _now()}
    from ..agents.chief import decide
    from ..memory import get_store
    from ..workflow.decision_requirements import validate_chief

    validate_chief(get_store(), state.research_snapshot, at=_now())

    result = decide.from_context(state.context_text, cycle_id=state.cycle_id,
                                 as_of=state.as_of, use_llm=state.use_llm)
    print(f"👔 chief {state.cycle_id}\n{result.summary}")
    for d in result.decisions:
        size = f"${d.notional_usd:,.0f}" if d.notional_usd else (
            f"w={d.target_weight:.0%}" if d.target_weight is not None else "?")
        print(f"   {d.action.upper()} {d.symbol} {size} conv={d.conviction:.2f} — {d.rationale[:70]}")
    if not result.decisions:
        print("   (无行动 — 零决策)")
    return {"summary": result.summary, "decisions": result.decisions, "proposed_at": _now(),
            "chief_reasoning": result.reasoning, "option_actions": result.option_actions,
            "signal_responses": result.signal_responses,
            "allocation_plan_id": result.allocation_plan_id,
            "allocation_response": result.allocation_response}


@decision_read("risk")
def risk_gate(state: ChiefDecisionState) -> dict:
    """Hold-filter -> live portfolio -> whole-revision review -> size -> card body.

    Phase B: the review is read-only (`review_revision`) — the proposal is
    never rewritten; whatever passes lands in `approved_decisions` for the
    approval card and the trader, while `decisions` keeps the full proposal
    for the revision loop.
    """
    from ..trader import execute as texec

    decisions = [d for d in state.decisions if d.action != "hold"]
    if not decisions:
        print("(no actionable decisions)")
        return {"decisions": [], "approved_decisions": [],
                "risk_round": state.risk_round + 1, "reviewed_at": _now()}

    if state.decide and not state.revision_no:
        from ..workflow.decision_requirements import validate_chief

        validate_chief(_decision_repo().store, state.research_snapshot, at=_now())

    from ..risk import checks as risk_checks
    from ..risk import inputs as risk_inputs

    # The book this revision is reviewed against, read by the risk role itself (task 6.4).
    pf = risk_inputs.account() if state.use_broker else None
    from ..data.execution_prices import PriceUnavailable, normalize_orders, session_context
    from ..data.runtime.execution_prices import overnight_session_candidate
    from ..workflow.read_scope import ReadUnavailable

    normalization_notes, normalization_errors = [], []
    deadline: dict = {}                     # an overnight-venue proposal's approval deadline (D2)
    try:
        if pf is None:
            raise PriceUnavailable("portfolio_snapshot_unavailable")
        # Operational normalization precedes review: its result is the actual
        # revision, card and order, rather than an unbound qty_by_symbol cache.
        from ..config import load_pead_global
        # The event-trade chief (`pead-chief`) and the scheduled daily chief (`scheduled`, chief-daily) are the system's own
        # runs; a manual run (`chief`) keeps the regular-session rule.
        off_session = state.source in ("pead-chief", "scheduled", "rehearsal") and not session_context(_now())[0]
        # Outside the regular session a candidate overnight session is traded on IBKR's overnight venue from a live quote;
        # a closed market (premarket, weekend, Friday night) is, for an event trade, still priced from the previous close
        # and deferred, and, for the daily chief, refused (blockers B9).
        venue = "overnight" if off_session and overnight_session_candidate(_now()) else "regular"
        if venue == "regular" and off_session and state.source in ("scheduled", "rehearsal"):
            # D6: the daily Chief in the pre-market sends SMART limits allowed outside regular hours. (An event trade
            # keeps its deferred previous-close pricing.)
            from ..workflow.overnight_session import premarket_window

            venue = "extended" if premarket_window(_now()) else venue
        if venue != "regular":
            deadline = _offhours_deadline(venue)
        overnight = off_session and state.source == "pead-chief" and venue == "regular"
        slip = load_pead_global().get("schedule", {}).get("overnight_limit_slippage_pct", .5)
        decisions, normalization_notes = normalize_orders(
            decisions, cycle_id=state.cycle_id, currency=pf.base_currency if pf else "USD",
            overnight=overnight, slippage_pct=slip, venue=venue,
            net_liquidation=pf.net_liquidation if pf else 0, skip_unquotable=venue != "regular",
            positions={p.symbol: p.qty for p in pf.positions if p.sec_type == "STK"})
    except (PriceUnavailable, ReadUnavailable, PermissionError) as exc:
        from ..data.execution_prices import proposal_error, proposal_hint

        fixable = isinstance(exc, PriceUnavailable) and proposal_error(str(exc))
        normalization_errors = [f"订单规范化拒绝（{'提案需修改' if fixable else '执行环境不可用'}）："
                                f"{proposal_hint(str(exc)) if fixable else exc}"]
    if normalization_errors:
        from ..schemas.risk import DecisionRiskReview, OrderRiskVerdict, RiskViolation

        review = DecisionRiskReview(
            verdict="rejected", notes=normalization_errors,
            order_verdicts=[OrderRiskVerdict(symbol=d.symbol, action=d.action,
                                           verdict="rejected", reasons=normalization_errors)
                            for d in decisions],
            violations=[RiskViolation(rule_id="execution_price_normalization",
                                      detail=normalization_errors[0], severity="hard")])
        return {"decisions": decisions, "approved_decisions": [], "portfolio": pf,
                "risk_review": review, "risk_notes": normalization_errors,
                "normalization_errors": normalization_errors, "normalization_fixable": fixable,
                "qty_by_symbol": {},
                "risk_round": state.risk_round + 1, "reviewed_at": _now(),
                "portfolio_snapshot_id": f"pf:{pf.as_of.isoformat()}" if pf else "",
                "approval_summary": "\n".join(normalization_errors)}
    # Allocate the immutable revision before Risk consumes it. persist_decision
    # later records the review against this same content hash, idempotently.
    repo = _decision_repo()
    if state.decide:
        from ..decision.snapshot import frozen_snapshot_complete, frozen_snapshot_stale_reasons
        from ..workflow.decision_requirements import validate_chief

        if not frozen_snapshot_complete(state.research_snapshot):
            raise ValueError("decision normalization requires complete research snapshot")
        validate_chief(repo.store, state.research_snapshot, at=_now())
        if state.revision_no and frozen_snapshot_stale_reasons(
                repo.store, state.research_snapshot, at=state.as_of):
            # Existing persistence path records supersession before any new revision.
            return {"decisions": decisions, "approved_decisions": [],
                    "risk_round": state.risk_round + 1}
    repo.create_cycle(cycle_id=state.cycle_id, trigger_source=state.source,
                      research_snapshot=state.research_snapshot or None,
                      created_at=state.as_of.isoformat())
    revision = repo.append_revision(
        cycle_id=state.cycle_id, orders=_orders_payload(decisions),
        rationale=_revision_rationale(state), parent_revision_no=state.parent_revision_no,
        revision_source="chief", created_at=_proposed_at(state), **_revision_versions(state))
    from ..workflow.decision_requirements import uncovered_fundamental, uncovered_technical

    frozen = (state.research_snapshot or {}).get("requirements")
    review = risk_checks.review_revision(decisions, pf,
                                         event_data=state.event_data or None,
                                         cycle_id=state.cycle_id,
                                         uncovered_fundamental=uncovered_fundamental(frozen),
                                         uncovered_technical=uncovered_technical(frozen))
    risk_notes = list(review.notes)
    approved = [d for d, ov in zip(decisions, review.order_verdicts)
                if ov.verdict == "approved"]
    for n in risk_notes:
        print(f"   [risk] {n}")
    out: dict = {"decisions": decisions, "approved_decisions": approved,
                 # set every round: a revision priced on the regular venue carries no overnight deadline
                 "approval_deadline": deadline.get("approval_deadline"),
                 "session_closes_at": deadline.get("session_closes_at"),
                 "session_venue": deadline.get("session_venue", ""),
                 "revision_no": revision["revision_no"],
                 "revision_hash": revision["decision_hash"], "normalization_errors": [],
                 "normalization_fixable": False,
                 "portfolio": pf, "risk_notes": risk_notes, "risk_review": review,
                 "risk_round": state.risk_round + 1, "reviewed_at": _now(),
                 "portfolio_snapshot_id": f"pf:{pf.as_of.isoformat()}" if pf else ""}
    if not approved:
        print("(所有决策被风控硬约束拦下 — 无单可下，等待修订或人工复核)")
        return out
    # Normalization is already bound to the immutable revision reviewed above.
    risk_notes = list(risk_notes) + normalization_notes
    sized = texec.size_decisions(approved)
    summary = texec.build_approval_summary(sized, risk_notes, state.source)
    if deadline.get("approval_deadline"):
        from ..workflow.overnight_session import deadline_line

        summary = deadline_line(deadline["approval_deadline"], deadline["session_closes_at"],
                                deadline["session_venue"]) + "\n" + summary
    if state.option_actions:
        import json

        from ..decision.repository import option_advice_lines

        summary += "\n".join(option_advice_lines(json.dumps({"option_actions": state.option_actions})))
    out.update(risk_notes=risk_notes,
               qty_by_symbol={d.symbol: q for d, q in sized},
               approval_summary=summary)
    return out


def _offhours_deadline(venue: str) -> dict:
    """The approval deadline of an off-hours proposal: the venue's close minus the approval window (D2, D6).

    Overnight: the OVERNIGHT contract's own close (IBKR), else the exchange calendar's. Extended: that day's regular
    close. A session neither source sees open leaves no deadline here; the quote read refuses such a session anyway."""
    from ..workflow.overnight_session import confirmed_overnight_window, premarket_window

    window = (confirmed_overnight_window if venue == "overnight" else premarket_window)(_now())
    if window is None:
        return {}
    return {"approval_deadline": window.approval_deadline, "session_closes_at": window.closes_at,
            "session_venue": venue}


def _decision_repo():
    from ..decision.repository import DecisionAuditRepository
    from ..memory import get_store

    return DecisionAuditRepository(get_store())


def _transition_error():
    from ..decision.repository import DecisionAuditError

    return DecisionAuditError


def _orders_payload(decisions) -> list[dict]:
    # Type, TIF, quantity, limit and quote constraints all participate in the hash.
    return [d.model_dump(mode="json") for d in decisions]


def _proposed_at(state: ChiefDecisionState) -> str:
    return (state.proposed_at or _now()).isoformat()


def _revision_rationale(state: ChiefDecisionState):
    """The revision's rationale: the card summary, plus — when a Chief reasoned — the full
    reasoning, option advice and an audit of the references against this round's snapshot.
    References are recorded, never enforced: a gap is noted for review, not a refusal."""
    if not (state.chief_reasoning or state.option_actions or state.signal_responses
            or state.allocation_plan_id or state.allocation_response):
        return state.summary or ""
    known = {item.get("projection_id") for item in (state.research_snapshot.get("items") or [])
             + (state.research_snapshot.get("optional_items") or [])}
    cited: list[str] = []
    for part in ([d.references for d in state.decisions]
                 + [h.get("references") or [] for h in state.chief_reasoning.get("holdings_review") or []]
                 + [e.get("references") or [] for e in state.chief_reasoning.get("evidence_weighing") or []]
                 + [a.get("references") or [] for a in state.option_actions]):
        cited.extend(part)
    return {"summary": state.summary or "", "reasoning": state.chief_reasoning,
            "option_actions": state.option_actions,
            **({"signal_responses": state.signal_responses,
                "signal_monitor_refs": state.signal_detail.get("monitor_refs", [])} if state.signal_responses else {}),
            **({"signal_gate_would_send_back": state.signal_detail["would_send_back"]}
               if state.signal_detail.get("would_send_back") else {}),
            **({"allocation_plan_id": state.allocation_plan_id} if state.allocation_plan_id else {}),
            **({"allocation_response": state.allocation_response} if state.allocation_response else {}),
            **({"allocation_gate_would_send_back": state.allocation_detail["would_send_back"]}
               if state.allocation_detail.get("would_send_back") else {}),
            "reference_audit": {
                "unknown": sorted({r for r in cited if r not in known}),
                "orders_without_references": [d.symbol for d in state.decisions
                                              if d.action != "hold" and not d.references]}}


def _revision_versions(state: ChiefDecisionState) -> dict[str, str]:
    """The model and prompt that produced this revision; seeded or stub runs are deterministic."""
    from ..agents.base import execution_versions
    from ..agents.chief import decide

    return execution_versions("chief", "chief", use_llm=state.decide and state.use_llm,
                              template_source=decide.__file__)


def _ruleset_version() -> str:
    # Phase D 6.4: one shared computation — a review's basis and the audit row
    # recorded against it must never name different rulesets.
    from ..risk import checks as risk_checks

    return risk_checks.ruleset_version()


def _consume_scores(state: ChiefDecisionState) -> None:
    """Terminal side effect (D12): a PEAD score is a one-time event signal."""
    from ..memory import get_store

    store = get_store()
    for pair in state.actionable_scores:
        try:
            store.mark_score_consumed(pair[0], pair[1], state.cycle_id)
        except Exception as exc:  # noqa: BLE001 - consumption must not break persist
            log.warning("score consume failed for %s: %s", pair, exc)


def _citation_index(state: ChiefDecisionState) -> dict[str, dict]:
    """Every projection in this round's snapshot, with the data vintages it was built on.

    Only the projections the Chief actually cited get their envelope read; a failed read
    leaves that entry without vintages — the report still shows role, scope and as_of.
    """
    from ..agents.provenance import describe_vintage_ref

    index = {item["projection_id"]: {k: item.get(k, "") for k in ("agent_role", "scope_id", "as_of", "task_id")}
             for item in (state.research_snapshot or {}).get("items") or [] if item.get("projection_id")}
    cited = set()
    for part in ([d.references for d in state.decisions]
                 + [h.get("references") or [] for h in (state.chief_reasoning or {}).get("holdings_review") or []]
                 + [e.get("references") or [] for e in (state.chief_reasoning or {}).get("evidence_weighing") or []]
                 + [a.get("references") or [] for a in state.option_actions]):
        cited.update(part)
    try:
        from ..memory import get_store

        store = get_store()
        for pid in sorted(cited & index.keys()):
            row = store.get_task_projection(pid) or {}
            refs = row.get("data_vintage_refs") or []
            index[pid]["vintages"] = [t for t in (describe_vintage_ref(r) for r in refs) if t]
    except Exception as exc:  # noqa: BLE001 - the audit report must not fail on a lookup
        log.warning("chief report: vintage lookup failed: %s", exc)
    return index


def _write_chief_report(state: ChiefDecisionState, outcome_note: str = "") -> None:
    if not (state.use_llm and state.decide):   # audit report; skip for stubs
        return
    from ..agents.chief import report as chief_report
    from ..agents.chief.decide import ChiefResult
    from ..config import load_macro_config

    try:
        out_dir = load_macro_config().output_dir
    except Exception:  # noqa: BLE001
        out_dir = ""
    path = chief_report.write(ChiefResult(cycle_id=state.cycle_id, as_of=state.as_of,
                                          summary=state.summary, decisions=state.decisions,
                                          reasoning=state.chief_reasoning,
                                          option_actions=state.option_actions,
                                          citations=_citation_index(state),
                                          context_text=state.context_text, outcome_note=outcome_note,
                                          skipped_note="；".join(
                                              n.removeprefix("未下单：") for n in (state.risk_notes or [])
                                              if str(n).startswith("未下单："))), out_dir)
    if path:
        print(f"📝 {path}")


def persist_decision(state: ChiefDecisionState) -> dict:
    """Per-round audit persistence (design D2, task 5.2) — BEFORE the interrupt.

    Appends ONE immutable revision for this round's proposal and persists the
    round's risk review, both idempotently: a crash between risk_gate and the
    approval interrupt replays to the same revision/rows (repository-level
    content-hash and deterministic ids). Terminal side effects are NOT here —
    they run only when the cycle enters a terminal state (D12).
    """
    repo = _decision_repo()
    # 7.7: mid-cycle invalidation — on every round after the first, re-verify
    # the frozen snapshot against the store. A withdrawn/replaced projection,
    # or a vintage change, supersedes the cycle instead of letting the loop
    # continue on swapped inputs; new inputs can only open a NEW cycle.
    if state.research_snapshot and (state.revision_no or state.risk_round > 1):
        from ..decision.snapshot import frozen_snapshot_stale_reasons, supersede_cycle

        stale = frozen_snapshot_stale_reasons(repo.store, state.research_snapshot,
                                              at=state.as_of)
        if stale:
            reason = "; ".join(stale)
            print(f"⏸️  研究快照已失效 — 周期转 superseded：{reason}")
            supersede_cycle(repo, state.cycle_id, reason=reason, actor="chief",
                            created_at=_now().isoformat())
            return {"cycle_status": "superseded", "decisions": [],
                    "approved_decisions": []}
    # 7.2 (belt and braces): a decide-path cycle is never written from an
    # incomplete frozen snapshot — the refusal happens BEFORE create_cycle.
    if state.decide:
        from ..decision.snapshot import frozen_snapshot_complete
        from ..workflow.decision_requirements import validate_chief

        if not frozen_snapshot_complete(state.research_snapshot):
            raise ValueError(
                "decide-path persist without a complete research snapshot; "
                "decision cycle blocked before any write")
        validate_chief(repo.store, state.research_snapshot, at=_now())
    repo.create_cycle(cycle_id=state.cycle_id, trigger_source=state.source,
                      research_snapshot=state.research_snapshot or None,
                      created_at=state.as_of.isoformat())
    decisions = [d for d in state.decisions if d.action != "hold"]
    if not decisions:
        if _chief_failed(state) or state.parent_revision_no is not None or state.risk_round > 1:
            # 修订被驳空（chief_revise 无合规方案可形成）：这不是主理人主动
            # 决定不交易，而是交易意图被风控整体否决 — 静默记为 No Action 会
            # 吞掉原交易意图，必须转人工复核（spec：无法形成合规方案 → 人工
            # 复核终态）。终态转换交给 manual_review 节点。
            return {}
        # No Action is a formal terminal outcome WITH a reason (§5.1/3.4):
        # risk review, approval and execution are never invoked.
        from ..decision.snapshot import record_no_action
        from ..decision.state import CycleStatus

        reason = state.summary or "无行动决策"
        if state.signal_responses:
            reason += "\n退出信号表态：" + "；".join(
                f"{r.get('symbol')} {r.get('rule_id')} {r.get('response')}：{r.get('reason')}" for r in state.signal_responses)
        changed = record_no_action(
            repo, state.cycle_id, reason=reason,
            actor="chief", created_at=_proposed_at(state))
        if changed:
            _consume_scores(state)
            _write_chief_report(state)
        return {"cycle_status": CycleStatus.NO_ACTION.value}

    rev = repo.append_revision(
        cycle_id=state.cycle_id, orders=_orders_payload(decisions),
        rationale=_revision_rationale(state), parent_revision_no=state.parent_revision_no,
        revision_source="chief", created_at=_proposed_at(state), **_revision_versions(state))
    if state.risk_review is not None and not state.normalization_errors:
        # Review ids are round-scoped: a stale-snapshot re-review (task 7.5)
        # re-examines the SAME revision under a NEW snapshot and must land as a
        # new review row, not be swallowed by idempotent re-insert.
        repo.record_review(
            review_id=f"{state.cycle_id}:r{rev['revision_no']}:review:r{state.risk_round}",
            cycle_id=state.cycle_id, revision_no=rev["revision_no"],
            decision_hash=rev["decision_hash"], ruleset_version=_ruleset_version(),
            portfolio_snapshot_id=state.portfolio_snapshot_id or "unset",
            market_as_of=(state.risk_review.basis.market_as_of
                          if state.risk_review.basis else ""),
            verdict=state.risk_review.verdict,
            violations=[v.model_dump() for v in state.risk_review.violations],
            allowed_boundary=state.risk_review.allowed_boundary.model_dump(),
            before_metrics=state.risk_review.before_metrics,
            after_metrics=state.risk_review.after_metrics,
            notes="\n".join(state.risk_review.notes),
            created_at=(state.reviewed_at or _now()).isoformat())
    from ..decision.state import CycleStatus

    to_status = (CycleStatus.PENDING_APPROVAL
                 if state.risk_review is None      # degraded: routed to approval
                 or state.risk_review.verdict == "approved"
                 else CycleStatus.RISK_REJECTED)
    repo.transition(state.cycle_id, to_status=to_status, actor="risk_gate",
                    revision_no=rev["revision_no"],
                    payload={"normalization_errors": state.normalization_errors},
                    idempotency_key=_transition_key(
                        state.cycle_id, to_status.value, rev["revision_no"],
                        state.risk_round),
                    created_at=_now().isoformat())
    # Pre-register the plan BEFORE the approval interrupt. A plan written after the
    # outcome is known can no longer be wrong, so it proves nothing.
    try:
        from ..journal import entries as journal_entries

        journal_entries.record_intents(state, store=repo.store)
    except Exception as exc:  # noqa: BLE001 - the journal observes, it must not block
        log.warning("journal pre-registration failed: %s", exc)
    return {"revision_no": rev["revision_no"], "revision_hash": rev["decision_hash"],
            "cycle_status": to_status.value}


def _transition_key(cycle_id: str, to_status: str, revision_no: int, round_no: int) -> str:
    import hashlib

    body = f"cycle|{cycle_id}|risk_gate|{to_status}|{revision_no}|round{round_no}"
    return hashlib.sha1(body.encode()).hexdigest()[:32]


def route_after_persist(state: ChiefDecisionState) -> str:
    """Conditional edge after per-round persistence (task 5.3)."""
    if state.cycle_status == "superseded":
        return "end"                        # 7.7: inputs invalidated mid-cycle
    if not state.decisions:
        if _chief_failed(state) or state.parent_revision_no is not None or state.risk_round > 1:
            return "manual_review"          # model failed, or revision emptied after a rejection
        return "end"                        # No Action terminal already recorded
    if not state.execute:
        return "end"
    review = state.risk_review
    if state.normalization_errors and not state.normalization_fixable:
        return "manual_review"          # prices/session/route: a new proposal cannot help
    if review is None:
        # Degraded no-portfolio mode: legacy pass-through to approval (the
        # execution gate remains the real-order backstop).
        return "review"
    if review.verdict == "approved":
        return "review"
    if state.risk_round + state.signal_rounds >= state.max_risk_rounds:
        return "manual_review"
    return "revise"


def chief_revise(state: ChiefDecisionState) -> dict:
    """Risk rejected the revision: the Chief drafts the next one (5.5).

    With a Chief in the run, the model re-decides with the review's violations and
    boundary in front of it (2026-10-30 ruling). Seeded and stub runs have no Chief,
    so the boundary is adopted mechanically. Either way risk never rewrote anything:
    the result is a new revision citing its parent.
    """
    from ..schemas.decision import is_increasing_action

    if state.signal_gate_missing:
        return _revise_after_signal_gate(state)
    review = state.risk_review
    if state.decide and state.use_llm and review is not None:
        from ..agents.chief import decide

        result = decide.revise_after_risk(
            state.context_text, prior_summary=state.summary,
            prior_decisions=list(state.decisions), review=review, round_no=state.risk_round,
            cycle_id=state.cycle_id, as_of=state.as_of, use_llm=state.use_llm)
        print(f"👔 chief {state.cycle_id} 按第 {state.risk_round} 轮风控驳回修订\n{result.summary}")
        return {"summary": result.summary, "decisions": result.decisions,
                "approved_decisions": [], "parent_revision_no": state.revision_no or None,
                "proposed_at": _now(), "chief_reasoning": result.reasoning,
                "option_actions": result.option_actions, "signal_responses": result.signal_responses,
                "allocation_plan_id": result.allocation_plan_id,
                "allocation_response": result.allocation_response,
                "risk_notes": list(state.risk_notes)
                + [f"chief_revise: 主理人按第 {state.risk_round} 轮风控驳回重新决策"]}
    revised: list[TradeDecision] = []
    notes = list(state.risk_notes)
    notes.append(f"chief_revise: 采纳第 {state.risk_round} 轮风控边界，生成修订")
    if review is not None:
        for d, ov in zip(state.decisions, review.order_verdicts):
            if ov.verdict == "approved":
                revised.append(d)
            elif (ov.max_allowed_notional and d.notional_usd
                  and is_increasing_action(d.action)):
                # accept the boundary explicitly, citing the violation
                reason = ov.reasons[0] if ov.reasons else "risk boundary"
                revised.append(d.model_copy(update={
                    "notional_usd": ov.max_allowed_notional,
                    "qty": None, "execution_basis": {},
                    "rationale": f"[revise@r{state.risk_round}] 采纳边界 "
                                 f"${ov.max_allowed_notional:,.0f}: {reason}"}))
            else:
                notes.append(f"chief_revise: 放弃 {d.action} {d.symbol}（{', '.join(ov.reasons) or '不可修订'}）")
    return {"decisions": revised, "approved_decisions": [],
            "parent_revision_no": state.revision_no or None,
            "proposed_at": _now(), "risk_notes": notes}


def _revise_after_signal_gate(state: ChiefDecisionState) -> dict:
    """The response gate sent the revision back (D1). Without a model nothing can write an answer: the
    proposal is kept and the gate stops the loop at the round limit."""
    notes = list(state.risk_notes) + [f"signal_gate: 第 {state.signal_rounds} 次退回，" + "；".join(state.signal_gate_missing)]
    if not (state.decide and state.use_llm):
        return {"risk_notes": notes, "proposed_at": _now()}
    from ..agents.chief import decide

    result = decide.revise_after_signal_gate(
        state.context_text, prior_summary=state.summary, prior_decisions=list(state.decisions),
        missing=list(state.signal_gate_missing), cycle_id=state.cycle_id, as_of=state.as_of, use_llm=state.use_llm)
    print(f"👔 chief {state.cycle_id} 按表态关口退回修订\n{result.summary}")
    return {"summary": result.summary, "decisions": result.decisions, "approved_decisions": [],
            "proposed_at": _now(), "chief_reasoning": result.reasoning, "option_actions": result.option_actions,
            "signal_responses": result.signal_responses,
            "allocation_plan_id": result.allocation_plan_id,
            "allocation_response": result.allocation_response,
            "risk_notes": notes}


def signal_gate(state: ChiefDecisionState) -> dict:
    """Pre-risk deterministic response & acceptance gate between Chief and Risk.

    Checks two contracts:
    1. Thesis exit-signal response (ant-decision-integration D1)
    2. Account allocation plan acceptance/deferral (account-allocation-layer task 6.2;
       enforced ONLY when allocation policy is in `enforce` mode and plan requires action;
       in `shadow` mode records "would send back" without blocking).

    Never rewrites the proposal and reads no model. Seeded runs (no Chief) pass through.
    """
    if not state.decide:
        return {"signal_gate_missing": []}
    from ..decision import allocation_response, signal_response

    store = _decision_repo().store
    active_orders = [d for d in state.decisions if d.action != "hold"]
    notes = list(state.risk_notes)
    blocking_missing: list[str] = []

    sig_missing, sig_detail = signal_response.gate(
        store, state.research_snapshot, state.signal_responses, active_orders
    )
    if sig_missing:
        if signal_response.gate_enabled():
            blocking_missing.extend(sig_missing)
        else:
            log.warning("signal gate (record only) would send back %s: %s", state.cycle_id, "；".join(sig_missing))
            sig_detail = {**sig_detail, "would_send_back": sig_missing}
            notes.append("signal_gate（只记录）：本会退回——" + "；".join(sig_missing))

    alloc_missing, alloc_detail = allocation_response.gate(
        store,
        state.research_snapshot,
        allocation_plan_id=state.allocation_plan_id,
        allocation_response=state.allocation_response,
        decisions=active_orders,
    )
    if alloc_missing:
        if alloc_detail.get("policy_mode") == "enforce":
            blocking_missing.extend(alloc_missing)
        else:
            log.warning("allocation gate (shadow mode) would send back %s: %s",
                        state.cycle_id, "；".join(alloc_missing))
            alloc_detail = {**alloc_detail, "would_send_back": alloc_missing}
            notes.append("allocation_gate（影子模式只记录）：本会退回——" + "；".join(alloc_missing))

    if not blocking_missing:
        return {
            "signal_gate_missing": [],
            "signal_detail": sig_detail,
            "allocation_detail": alloc_detail,
            "risk_notes": notes,
        }

    print("⛔ 表态/承接关口退回：" + "；".join(blocking_missing))
    out = {
        "signal_gate_missing": blocking_missing,
        "signal_detail": sig_detail,
        "allocation_detail": alloc_detail,
        "signal_rounds": state.signal_rounds + 1,
        "risk_notes": notes,
    }
    if state.risk_round + state.signal_rounds + 1 >= state.max_risk_rounds:
        _decision_repo().create_cycle(cycle_id=state.cycle_id, trigger_source=state.source,
                                      research_snapshot=state.research_snapshot or None,
                                      created_at=state.as_of.isoformat())
    return out


def route_after_signal_gate(state: ChiefDecisionState) -> str:
    if not state.signal_gate_missing:
        return "risk"
    if state.risk_round + state.signal_rounds >= state.max_risk_rounds:
        return "manual_review"
    return "revise"


def _chief_failed(state: ChiefDecisionState) -> bool:
    """The model produced nothing (decide.from_context's fallback): not a decision to stand still."""
    return state.decide and state.summary.startswith("[fallback]")


def _manual_review_reason(state: ChiefDecisionState) -> str:
    """Why the loop stopped, as it actually happened."""
    if _chief_failed(state):
        return f"主理人模型调用失败：{state.summary}"
    if state.signal_gate_missing:
        return f"表态关口退回 {state.signal_rounds} 次后仍缺表态：" + "；".join(state.signal_gate_missing)
    if state.normalization_errors and not state.normalization_fixable:
        return "执行环境不可用，订单无法规范化：" + "；".join(state.normalization_errors)
    if not state.decisions:
        return f"第 {state.risk_round} 轮驳回后，修订没有形成可下的单"
    last = ("；".join(state.normalization_errors) if state.normalization_errors
            else "；".join(v.detail for v in state.risk_review.violations) if state.risk_review else "")
    return f"{state.risk_round} 轮后仍被驳回" + (f"：{last}" if last else "")


def manual_review(state: ChiefDecisionState) -> dict:
    """Bounded loop exhausted (ARCHITECTURE §5.2): leave the cycle for a human."""
    from ..decision.state import CycleStatus

    repo = _decision_repo()
    event, changed = repo.transition(
        state.cycle_id, to_status=CycleStatus.MANUAL_REVIEW, actor="risk_gate",
        payload={"reason": _manual_review_reason(state)},
        created_at=_now().isoformat())
    if changed:
        repo.conn.execute(
            "UPDATE decision_cycles SET final_outcome = ?, updated_at = ? "
            "WHERE cycle_id = ?",
            ("manual_review", event["created_at"], state.cycle_id))
        repo.conn.commit()
        _consume_scores(state)
        _write_chief_report(state, outcome_note=_manual_review_reason(state))
    return {"cycle_status": CycleStatus.MANUAL_REVIEW.value}


def narrow_approval(approval: BossApproval) -> BossApproval:
    """Approval input narrowing (task 6.1, §10.3): the verdict is approve or
    reject of the EXACT revision shown on the card. Any modification attempt —
    edited quantities, symbol filters, direct instructions, `modified` status —
    is recorded as a rejection whose comment carries the modification note; the
    executor never receives instructions derived from it."""
    if approval.status == "revise":
        if not approval.comment.strip():
            return approval.model_copy(update={
                "status": "rejected", "comment": "驳回修改缺少修改意见，按拒绝记录"})
        return approval.model_copy(update={
            "overrides": [], "direct_instructions": [], "approved_symbols": [], "rejected_symbols": []})
    has_modifications = bool(approval.overrides or approval.direct_instructions
                             or approval.approved_symbols
                             or approval.rejected_symbols)
    if approval.status == "approved" and not has_modifications:
        return approval
    if approval.status == "rejected":
        return approval
    notes = [approval.comment] if approval.comment else []
    if approval.overrides or approval.direct_instructions:
        notes.append("提交了修改/指令（审批只能批准或拒绝该版修订）")
    if approval.approved_symbols or approval.rejected_symbols:
        notes.append("提交了按标的筛选（不支持部分批准，请拒绝后由主理人修订）")
    return approval.model_copy(update={
        "status": "rejected", "comment": "；".join(n for n in notes if n)})


def _record_approval(state: ChiefDecisionState, approval: BossApproval) -> None:
    """Persist the verdict (tasks 6.5/7.6) BEFORE the trader runs, so the
    execution gate can derive its authorization. Round-scoped: a fresh approval
    after a stale-snapshot re-review is a new fact, never swallowed by the
    round-1 row. Legacy `cycles.approval_status` + journal keep their writes."""
    if not (state.revision_no and state.revision_hash):
        return
    try:
        from ..decision.repository import approval_idempotency_key

        repo = _decision_repo()
        round_no = state.risk_round
        repo.record_approval(
            approval_id=f"{state.cycle_id}:r{state.revision_no}:approval:r{round_no}",
            cycle_id=state.cycle_id, revision_no=state.revision_no,
            decision_hash=state.revision_hash,
            decision=("approved" if approval.status == "approved"
                      else "revise" if approval.status == "revise"
                      else "rejected"),
            reviewer=approval.reviewer, comment=approval.comment,
            channel=approval.channel,
            idempotency_key=approval_idempotency_key(
                state.cycle_id, state.revision_no, state.revision_hash,
                approval.channel, round_no),
            created_at=approval.reviewed_at.isoformat()
            if approval.reviewed_at else None)
    except Exception as exc:  # noqa: BLE001 - preserve ordinary audit error handling
        from ..workflow.isolation import IsolatedWriteRefused

        if isinstance(exc, IsolatedWriteRefused):
            raise
        log.warning("boss_approvals write failed for %s: %s", state.cycle_id, exc)


def boss_review(state: ChiefDecisionState) -> dict:
    # The card shows EXACTLY the revision the review approved (§10.3): the
    # boss binds to this revision via its hash, never to a free-form edit.
    if state.auto_approve:
        approval = BossApproval(status="approved", reviewer="auto",
                                reviewed_at=_now(), channel="auto")
    else:
        request = ApprovalRequest(cycle_id=state.cycle_id, as_of=state.as_of,
                                  decisions=state.approved_decisions,
                                  context_summary=state.approval_summary,
                                  revision_no=state.revision_no,
                                  decision_hash=state.revision_hash,
                                  boss_revisions=state.boss_revisions,
                                  max_boss_revisions=state.max_boss_revisions,
                                  approval_deadline=state.approval_deadline)
        verdict = interrupt(request.model_dump(mode="json"))
        approval = BossApproval.model_validate(verdict)
        if approval.reviewed_at is None:
            approval.reviewed_at = _now()
    approval = narrow_approval(approval)
    if approval.status == "revise" and not (state.decide and state.boss_revisions < state.max_boss_revisions):
        # Nothing to send it back to (no Chief in this run) or the change requests are used up:
        # the only remaining answers are approve and reject, so the request is recorded as a rejection.
        why = ("本次运行没有主理人可修订" if not state.decide
               else f"已用完 {state.max_boss_revisions} 次驳回修改")
        approval = approval.model_copy(update={
            "status": "rejected", "comment": f"{approval.comment}（{why}，按拒绝记录）"})
    _record_approval(state, approval)
    return {"approval": approval}


def route_after_review(state: ChiefDecisionState) -> str:
    """A change request goes back to the Chief; every other verdict goes on to the trader."""
    if state.approval is not None and state.approval.status == "revise":
        return "revise"
    return "trader"


def boss_revise(state: ChiefDecisionState) -> dict:
    """The Boss rejected this revision with a change request: the Chief revises once, with it (D6).

    The new revision goes through risk again and comes back for approval. The change request is
    counted so it cannot loop: after `max_boss_revisions` the Boss can only approve or reject.
    """
    from ..agents.chief import decide

    note = state.approval.comment if state.approval else ""
    result = decide.revise_with_note(
        state.context_text, prior_summary=state.summary, prior_decisions=list(state.decisions),
        note=note, cycle_id=state.cycle_id, as_of=state.as_of, use_llm=state.use_llm)
    print(f"👔 chief {state.cycle_id} 按 Boss 意见修订（第 {state.boss_revisions + 1} 次）\n{result.summary}")
    notes = list(state.risk_notes) + [f"boss_revise: Boss 意见「{note}」，主理人重新修订"]
    return {"summary": result.summary or state.summary, "decisions": result.decisions,
            "chief_reasoning": result.reasoning, "option_actions": result.option_actions,
            "signal_responses": result.signal_responses,
            "allocation_plan_id": result.allocation_plan_id,
            "allocation_response": result.allocation_response,
            "approved_decisions": [], "approval": None,
            "parent_revision_no": state.revision_no or None,
            "boss_revisions": state.boss_revisions + 1, "proposed_at": _now(),
            # a fresh allowance of automatic risk rounds for the revised proposal
            "max_risk_rounds": state.risk_round + 3,
            "risk_notes": notes}


@decision_read("trader")
def trader(state: ChiefDecisionState) -> dict:
    from ..trader import execute as texec

    approval = state.approval
    # Execution receives ONLY what the risk review approved (task 6.1): the
    # Boss's verdict is approve/reject of the bound revision — modifications
    # were already narrowed to rejections in boss_review.
    approved = list(state.approved_decisions) if (
        approval is not None and approval.status == "approved") else []
    sized_all = [(d, d.qty or 0.0)
                 for d in state.approved_decisions]

    from ..workflow.overnight_session import deadline_rejection

    late = deadline_rejection(state.approval_deadline, approval.reviewed_at or _now()) if approved else None
    if late:
        # overnight-session-scheduling D2: an approval after the deadline leaves too little of the session for the
        # orders to work. Refused, never sent; the next Chief cycle re-decides (a fresh approval is a new cycle).
        from ..schemas.memory import TradeLogEntry

        print(f"🚫 {late}")
        entries = [TradeLogEntry(order_id="", cycle_id=state.cycle_id, symbol=d.symbol, action=d.action,
                                 qty=d.qty or 0.0, status="rejected", revision_no=state.revision_no or 0,
                                 decision_hash=state.revision_hash or "", submitted_at=_now(),
                                 rationale=d.rationale, error=late)
                   for d in approved]
        return {"order_results": entries, "gate_outcome": "refused", "gate_rejections": [late],
                "authorization": None}

    if state.dry_run or not approved:
        print(f"→ {approval.status}: no orders placed (dry_run={state.dry_run})")
        # An approval that stands but may not send anything (a rehearsal) is its own outcome, not
        # "cancelled" and not "executed".
        held_back = bool(approved)
        return {"order_results": texec.cancelled_entries(sized_all, state.cycle_id,
                                                         approval.status),
                "gate_outcome": "approved_not_executed" if held_back else "cancelled",
                "execution_checks": {"reason": "dry_run", "checks": []} if held_back else {},
                "gate_rejections": [], "authorization": None}

    # Only symbols the risk gate sized may execute — no approval-time additions.
    to_place = []
    for d in approved:
        q = d.qty or 0.0
        if q > 0:
            to_place.append((d, q))

    # --- execution authorization gate (tasks 7.2/7.3/7.5) --------------------- #
    from ..config import get_config
    from ..decision.state import CycleStatus as _CS
    from ..execution.authorization import (
        RECOVERABLE,
        ROUTE_REASONS,
        AuthorizationError,
        active_route_state,
        bind_to_active_route,
        build_authorization,
        validate_authorization,
    )

    repo = _decision_repo()
    now = _now()
    pf = state.portfolio
    max_age = get_config().app.risk.max_snapshot_age_seconds
    rejections: list[str] = []
    auth = None
    try:
        auth = build_authorization(repo, state.cycle_id)
        # Phase F 2.5: bind the authorization to the route that is actually
        # active, then verify that binding at submission time. Binding here (where
        # the order is about to be placed) rather than inside build_authorization
        # keeps the registry out of the audit-derivation path, so a missing
        # registry degrades to "cannot authorize" instead of a construction error.
        auth = bind_to_active_route(auth)
        rejections = validate_authorization(
            repo, auth, snapshot_as_of=pf.as_of if pf else None,
            max_snapshot_age_seconds=max_age, now=now,
            route_state=active_route_state())
    except AuthorizationError as exc:
        rejections = [str(exc)]

    # While the live lock is on there is no trade route to bind: that finding is recorded by the
    # pre-execution checks below instead of ending the run before they happen. Every other
    # rejection still refuses.
    locked = texec.execution_locked()
    if locked:
        rejections = [r for r in rejections if r.split(":")[0] not in ROUTE_REASONS]

    recoverable = bool(auth) and rejections and all(
        r.split(":")[0] in RECOVERABLE for r in rejections)
    if recoverable and state.risk_round < state.max_risk_rounds:
        # 7.5/7.6: the snapshot the review projected on went stale. The approval
        # is void — go back to the risk gate for a fresh review + fresh approval.
        # The human re-approval is what bounds this loop.
        print(f"⏫ 授权失效（{'; '.join(rejections)}）— 回到风险审查重新评估")
        repo.transition(state.cycle_id, to_status=_CS.PENDING_RISK, actor="execution_gate",
                        payload={"rejections": rejections},
                        idempotency_key=_transition_key(
                            state.cycle_id, "pending_risk", auth.revision_no,
                            state.risk_round),
                        created_at=now.isoformat())
        return {"gate_outcome": "stale", "gate_rejections": rejections,
                "authorization": None}
    if rejections:
        # Hard refusal: never partial-execute, never degrade to simulation.
        from ..schemas.memory import TradeLogEntry

        print(f"🚫 执行授权被拒绝：{'; '.join(rejections)}")
        entries = [TradeLogEntry(order_id="", cycle_id=state.cycle_id, symbol=d.symbol,
                                 action=d.action, qty=q, status="rejected",
                                 revision_no=state.revision_no or 0,
                                 decision_hash=state.revision_hash or "",
                                 submitted_at=now, rationale=d.rationale,
                                 error=f"authorization rejected: {'; '.join(rejections)}")
                   for d, q in to_place]
        return {"order_results": entries, "gate_outcome": "refused",
                "gate_rejections": rejections, "authorization": None}

    pre = None
    if locked:
        pre = texec.preflight_checks(to_place, state.cycle_id, revision_no=auth.revision_no,
                                     authorization=auth.model_dump())
    if pre is not None and not pre["ok"]:
        entries, fills = pre["entries"], []
    else:
        entries, fills = texec.place_orders(to_place, state.cycle_id,
                                            revision_no=auth.revision_no,
                                            authorization=auth.model_dump())
    if entries and all(e.status == "rejected" and e.error.startswith("price conditions rejected")
                       for e in entries):
        from ..memory import get_store

        reasons = [e.error for e in entries]
        for entry in entries:
            import json

            get_store().save_trades([entry], cycle_id=state.cycle_id, source=state.source,
                                   context=json.dumps({"execution_price_audit": entry.execution_price_audit}))
        repo.transition(state.cycle_id, to_status=_CS.PENDING_RISK, actor="execution_gate",
                        revision_no=state.revision_no, payload={"rejections": reasons},
                        idempotency_key=_transition_key(
                            state.cycle_id, "price_rejected", state.revision_no, state.risk_round))
        return {"order_results": entries, "fills": [], "authorization": None,
                "decisions": [TradeDecision.model_validate(d.execution_basis["requested_order"])
                              for d in state.decisions],
                "gate_outcome": "stale" if state.risk_round < state.max_risk_rounds else "manual_review",
                "gate_rejections": reasons}
    for e in entries:
        print(f"   {e.action} {e.symbol} x{e.qty:.0f} [{e.status}]"
              + (f" @ {e.avg_fill_price}" if e.avg_fill_price else ""))
    outcome = "placed"  # the "shadow_refused" outcome went with the shadow transport (r5 8.4)
    execution_checks = {}
    if pre is not None and pre["ok"] and entries and all(
            e.status == "rejected" and e.error.startswith("auto execution disabled") for e in entries):
        # Every check passed and the broker handover was refused by the lock: the approval stands,
        # nothing was sent. The cycle ends approved-not-executed with the checks on record.
        outcome = "approved_not_executed"
        execution_checks = {"reason": "live_lock", "checks": pre["checks"]}
        for entry in entries:
            entry.execution_price_audit = pre["execution_price_audit"]
    return {"order_results": entries, "fills": fills, "gate_outcome": outcome,
            "execution_checks": execution_checks, "authorization": auth.model_dump()}


def route_after_trader(state: ChiefDecisionState) -> str:
    """Conditional edge after the trader node (task 7.5): a stale snapshot sends
    the cycle back to the risk gate for a fresh review + fresh approval."""
    if state.gate_outcome == "stale":
        return "risk_gate"
    if state.gate_outcome == "manual_review":
        return "manual_review"
    return "persist"


def persist(state: ChiefDecisionState) -> dict:
    from ..decision.state import CycleStatus
    from ..memory import get_store
    from ..trader import execute as texec

    store = get_store()
    # The approval record is written in boss_review, before the execution gate derives its
    # authorization; the legacy `cycles.approval_status` column is no longer written (switch-trade r5 7.1).

    by_symbol = {d.symbol: d for d in state.approved_decisions or state.decisions}
    for entry in state.order_results:
        context = texec.trade_context_json(
            state.source, state.approval, state.approved_decisions or state.decisions,
            decision=by_symbol.get(entry.symbol), risk_notes=state.risk_notes)
        if entry.execution_price_audit:
            import json

            context = json.dumps({**json.loads(context),
                                  "execution_price_audit": entry.execution_price_audit}, ensure_ascii=False)
        store.save_trades([entry], cycle_id=state.cycle_id,
                          source=state.source, context=context)
    if state.fills:
        store.upsert_fills(state.fills)
    try:
        from ..journal import entries as journal_entries

        journal_entries.record_outcome(state, store=store)
    except Exception as exc:  # noqa: BLE001
        log.warning("journal outcome write failed: %s", exc)
    # Terminal transition (D12): side effects fire exactly once, on first entry.
    repo = _decision_repo()
    executed = any(e.status == "filled" for e in state.order_results)
    submitted = any(e.status in {"submitted", "partial", "pending", "filled"} for e in state.order_results)
    incomplete = any(e.status in {"rejected", "error"} for e in state.order_results)
    held_back = state.gate_outcome == "approved_not_executed"
    status = (CycleStatus.MANUAL_REVIEW if submitted and incomplete else
              CycleStatus.EXECUTED if submitted else
              CycleStatus.APPROVED_NOT_EXECUTED if held_back else
              CycleStatus.MANUAL_REVIEW if state.approval and state.approval.status == "approved" else
              CycleStatus.APPROVAL_REJECTED)
    held_reason = (state.execution_checks or {}).get("reason", "")
    outcome = ("partial_execution_requires_reconciliation" if submitted and incomplete else
               f"approved_not_executed:{held_reason}" if held_back else
               "dry_run" if state.dry_run else
               "executed" if executed else str(state.approval.status if state.approval else "unknown"))
    try:
        event, changed = repo.transition(
            state.cycle_id, to_status=status, actor="trader",
            payload={"outcome": outcome, **({"execution_checks": state.execution_checks}
                                            if held_back else {})},
            idempotency_key=_transition_key(state.cycle_id, status.value,
                                            state.revision_no, 0),
            created_at=_now().isoformat())
    except _transition_error() as exc:
        # No audit row (unit-driven states, legacy paths): nothing to finalize.
        log.warning("terminal transition skipped for %s: %s", state.cycle_id, exc)
        return {}
    if changed:
        repo.conn.execute(
            "UPDATE decision_cycles SET final_outcome = ?, updated_at = ? "
            "WHERE cycle_id = ?", (outcome, _now().isoformat(), state.cycle_id))
        repo.conn.commit()
        _consume_scores(state)
        _write_chief_report(state)
    return {"cycle_status": status.value}


def build_chief_graph(checkpointer=None):
    g = StateGraph(ChiefDecisionState)
    for name, fn in [
        ("assemble_context", assemble_context), ("chief_decide", chief_decide),
        ("risk_gate", risk_gate), ("persist_decision", persist_decision),
        ("chief_revise", chief_revise), ("manual_review", manual_review), ("signal_gate", signal_gate),
        ("boss_review", boss_review), ("boss_revise", boss_revise), ("trader", trader), ("persist", persist),
    ]:
        g.add_node(name, fn)

    g.add_edge(START, "assemble_context")
    g.add_conditional_edges("assemble_context", route_after_assemble,
                            {"decide": "chief_decide", "end": END})
    g.add_edge("chief_decide", "signal_gate")
    g.add_conditional_edges("signal_gate", route_after_signal_gate,
                            {"risk": "risk_gate", "revise": "chief_revise", "manual_review": "manual_review"})
    g.add_edge("risk_gate", "persist_decision")
    g.add_conditional_edges("persist_decision", route_after_persist,
                            {"review": "boss_review", "revise": "chief_revise",
                             "manual_review": "manual_review", "end": END})
    g.add_edge("chief_revise", "signal_gate")   # bounded by max_risk_rounds (gate send-backs count too)
    g.add_edge("manual_review", END)
    g.add_conditional_edges("boss_review", route_after_review,
                            {"revise": "boss_revise", "trader": "trader"})
    g.add_edge("boss_revise", "signal_gate")    # bounded by max_boss_revisions
    g.add_conditional_edges("trader", route_after_trader,
                            {"risk_gate": "risk_gate", "persist": "persist", "manual_review": "manual_review"})
    g.add_edge("persist", END)

    return g.compile(checkpointer=checkpointer)
