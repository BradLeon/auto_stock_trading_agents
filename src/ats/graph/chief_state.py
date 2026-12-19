"""LangGraph state for one chief decision run — the single trading funnel.

Every order path (chief daily收口, pead-chief, scheduled, manual/stored trader
commands) flows through this state so the 6-layer risk gate and the Boss-approval
interrupt are enforced uniformly. thread_id == cycle_id (`chief-*` / `trader-*`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..schemas.decision import BossApproval, TradeDecision
from ..schemas.memory import TradeLogEntry
from ..schemas.portfolio import PortfolioSnapshot
from ..schemas.risk import DecisionRiskReview


class ChiefDecisionState(BaseModel):
    cycle_id: str                       # == thread_id for checkpoint/resume
    as_of: datetime
    source: str = "chief"               # chief | scheduled | pead-chief | stored-decisions | manual

    # run flags
    dry_run: bool = True
    use_llm: bool = True
    use_broker: bool = True             # False (--offline): no IBKR reads, risk gate degrades
    auto_approve: bool = False          # --yes; must NEVER become a default upstream
    decide: bool = True                 # False: skip the Chief, take seed_decisions as-is
    execute: bool = True                # False (--no-execute): stop after persist_decision
    fundamental_mode: Literal["routine", "event"] = "routine"
    event_entities: list[str] = Field(default_factory=list)   # event cycle: the entities whose event started it
    decision_profile: str = "ai_hardware"
    decision_requirements: dict = Field(default_factory=dict)
    seed_decisions: list[TradeDecision] = Field(default_factory=list)

    # assemble_context
    context_text: str = ""              # exact context the Chief saw (audit report)
    context_stats: dict = Field(default_factory=dict)
    net_liquidation: float = 0.0
    event_data: dict[str, dict] = Field(default_factory=dict)   # symbol -> {expected_move_pct}
    actionable_scores: list = Field(default_factory=list)       # [[symbol, fiscal_label], …] fresh scores this cycle → marked consumed after run

    # chief_decide
    summary: str = ""
    decisions: list[TradeDecision] = Field(default_factory=list)
    # When each role finished this round: the proposal (chief_decide / chief_revise /
    # boss_revise) and the risk review. Audit rows carry these, not `as_of`, so a
    # cycle's rows show proposal -> review -> next proposal in the order they happened.
    chief_reasoning: dict = Field(default_factory=dict)     # full reasoning (ChiefReasoning); card shows summary
    option_actions: list[dict] = Field(default_factory=list)  # advice on held options, executed by hand
    # ant-decision-integration D1/D2: answers to actionable thesis exit signals, and the response gate's verdict
    signal_responses: list[dict] = Field(default_factory=list)
    signal_gate_missing: list[str] = Field(default_factory=list)   # non-empty = sent back to the Chief
    signal_rounds: int = 0                                          # gate send-backs; counted against max_risk_rounds
    signal_detail: dict = Field(default_factory=dict)               # exits and monitor refs the gate checked
    # account-allocation-layer task 6.2: frozen allocation plan id & Chief's acceptance/deferral response
    allocation_plan_id: str = ""
    allocation_response: dict = Field(default_factory=dict)
    allocation_detail: dict = Field(default_factory=dict)
    proposed_at: datetime | None = None
    reviewed_at: datetime | None = None

    # risk_gate
    portfolio: PortfolioSnapshot | None = None
    qty_by_symbol: dict[str, float] = Field(default_factory=dict)
    risk_notes: list[str] = Field(default_factory=list)
    approval_summary: str = ""          # banner + risk block + order lines (the card body)
    normalization_errors: list[str] = Field(default_factory=list)
    normalization_fixable: bool = False  # every refusal is the proposal's to fix -> back to the Chief
    # overnight-session-scheduling D2: an overnight-venue proposal must be approved before this instant
    # (the session's close minus the approval window); None on the regular venue.
    approval_deadline: datetime | None = None
    session_closes_at: datetime | None = None
    session_venue: str = ""             # the venue the deadline belongs to: "overnight" | "extended"
    execution_price_audit: list[dict] = Field(default_factory=list)

    # decision-audit loop (Phase B, ARCHITECTURE §5.2–5.3). `decisions` stays this round's FULL
    # proposal; `approved_decisions` is what the review let through and what the
    # approval card / trader see.
    research_snapshot: dict = Field(default_factory=dict)   # §10.1 frozen inputs
    gap_report: str = ""                                    # 7.8: incomplete-snapshot report (never a decision input)
    revision_no: int = 0                                    # current revision (per cycle)
    revision_hash: str = ""                                 # content hash of that revision
    parent_revision_no: int | None = None                   # revised from (chief_revise)
    risk_round: int = 0                                     # 1-based once risk_gate ran
    max_risk_rounds: int = 3                                # bounded auto-revision (ARCHITECTURE §5.2)
    boss_revisions: int = 0                                 # Boss "revise" verdicts used on this cycle
    max_boss_revisions: int = 2                             # after that the Boss can only approve or reject
    risk_review: DecisionRiskReview | None = None           # latest deterministic review
    approved_decisions: list[TradeDecision] = Field(default_factory=list)
    portfolio_snapshot_id: str = ""                         # review binding (§10.2)
    authorization: dict[str, Any] | None = None             # execution gate (Group 7)
    gate_outcome: str = ""                                  # placed | stale | refused | approved_not_executed
    execution_checks: dict[str, Any] = Field(default_factory=dict)   # pre-execution checks (live lock / dry run)
    gate_rejections: list[str] = Field(default_factory=list)
    cycle_status: str = ""                                  # mirrors decision_cycles.status

    # boss_review / trader / persist
    approval: BossApproval | None = None
    order_results: list[TradeLogEntry] = Field(default_factory=list)
    fills: list[dict] = Field(default_factory=list)
