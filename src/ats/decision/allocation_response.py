"""Account allocation plan acceptance gate between Chief and Risk (task 6.2).

Mirrors `decision/signal_response.py` (ant-decision-integration D1):
- Deterministic: reads the `allocation_plan` frozen in the research snapshot, checks whether the
  plan requires action, and verifies that the Chief's revision either:
  (a) contains orders moving the account in the plan's required direction (for satellite layer,
      the Chief chooses WHICH satellite stocks to trade), OR
  (b) states a substantive deferral reason (`response='defer'`, >= 15 chars).
- Also verifies the revision records `allocation_plan_id` matching the frozen plan.
- Active ONLY in `enforce` mode when the plan requires action; in `shadow` mode records
  "would send back" without blocking.
- Never rewrites proposals and never calls an LLM; send-backs count toward `max_risk_rounds`.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..allocation.policy import AllocationPolicy, _norm_sym, active_allocation_policy_for_rules
from ..allocation.rules import classify_symbol
from ..schemas.decision import is_increasing_action

MIN_DEFERRAL_REASON_CHARS = 15
MIN_MATERIAL_ADJUSTMENT_WEIGHT = 0.005  # ignore sub-0.5% NAV dust legs (e.g. IEF 10.1% vs 10.0%) in acceptance gate
ALLOCATION_ROLE = "allocation_plan"


def frozen_allocation_plan(store, snapshot: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return the frozen `allocation_plan` projection envelope dict cited by `snapshot`, if any."""
    from ..agent.task_projection import ProjectionScope
    from ..agents.chief.assemble import _latest_row

    snap = snapshot or {}
    candidates = list(snap.get("items") or []) + list(snap.get("optional_items") or [])
    for item in candidates:
        if item.get("category") != ALLOCATION_ROLE and item.get("agent_role") != ALLOCATION_ROLE:
            continue
        if not item.get("projection_id"):
            continue
        scope = ProjectionScope(
            kind=item.get("scope_kind") or "portfolio",
            id=item.get("scope_id") or "PORTFOLIO",
        )
        row = _latest_row(
            store,
            role=ALLOCATION_ROLE,
            scope=scope,
            projection_id=item["projection_id"],
            content_hash=item.get("content_hash"),
        )
        if row is not None:
            return {
                "projection_id": item["projection_id"],
                "content_hash": item.get("content_hash", ""),
                "as_of": item.get("as_of", ""),
                "payload": row.get("payload") or {},
            }
    return None


def _order_direction(decision) -> int:
    """+1 for buy/add (risk increasing), -1 for sell/trim (risk reducing), 0 for hold."""
    action = str(getattr(decision, "action", "") or "").lower()
    if action == "hold":
        return 0
    return 1 if is_increasing_action(action, where="allocation_response") else -1


def check(
    plan: Mapping[str, Any] | None,
    *,
    allocation_plan_id: str = "",
    allocation_response: Mapping[str, Any] | None = None,
    decisions: Sequence[Any] = (),
    policy: AllocationPolicy | None = None,
) -> list[str]:
    """Return missing acceptance items; empty list means the revision properly answers the plan."""
    if not plan or not plan.get("valid") or not plan.get("action_required"):
        return []

    pol = policy
    if pol is None:
        active = active_allocation_policy_for_rules()
        pol = active["policy"] if active else None

    expected_plan_id = str(plan.get("plan_id") or "")
    resp = dict(allocation_response or {})
    cited_id = str(allocation_plan_id or resp.get("plan_id") or "").strip()
    missing: list[str] = []

    if expected_plan_id and cited_id != expected_plan_id:
        missing.append(
            f"配置计划编号未登记或不匹配（当前应依据 {expected_plan_id}，实际填写 {cited_id or '空'}）"
        )

    # Deferral path: Chief explicitly declines to act this round and writes a substantive reason.
    if resp.get("response") == "defer":
        reason = str(resp.get("reason") or "").strip()
        if len(reason) < MIN_DEFERRAL_REASON_CHARS:
            missing.append(
                f"配置计划暂缓执行但理由不充分（至少 {MIN_DEFERRAL_REASON_CHARS} 字，当前 {len(reason)} 字）"
            )
        return missing

    # Acceptance path: verify revision includes orders moving in each material active adjustment's direction.
    active_adjs = [
        a for a in (plan.get("adjustments") or [])
        if not a.get("deferred_for_derisk_only")
        and abs(float(a.get("delta_weight") or 0.0)) >= MIN_MATERIAL_ADJUSTMENT_WEIGHT
    ]
    non_hold = [d for d in decisions if _order_direction(d) != 0]

    def _matches_adj(decision, adj: Mapping[str, Any]) -> bool:
        want_dir = 1 if float(adj.get("delta_usd") or 0.0) > 0 else -1
        if _order_direction(decision) != want_dir:
            return False
        sym = _norm_sym(getattr(decision, "symbol", ""))
        layer = str(adj.get("layer") or "")
        key = str(adj.get("key") or "")
        if layer == "defensive":
            return sym == _norm_sym(key)
        if pol is not None:
            sym_layer, _ = classify_symbol(sym, pol)
            return sym_layer == layer
        if layer == "core":
            return sym == "QQQ"
        if layer == "satellite":
            return sym not in {"QQQ", "IEF", "GLD", "SGOV", "SHV"}
        return False

    for adj in active_adjs:
        if not any(_matches_adj(d, adj) for d in non_hold):
            key = adj.get("key")
            dw = float(adj.get("delta_weight") or 0.0)
            verb = "增加" if dw > 0 else "减少"
            layer_hint = "（卫星层内部可自选具体个股）" if adj.get("layer") == "satellite" else ""
            missing.append(
                f"配置计划要求 {key} {verb}约 {abs(dw) * 100:.1f}% 净值{layer_hint}，"
                f"本轮修订既无对应方向订单也未在 allocation_response 中写明暂缓理由"
            )

    # Edge case: exposure cap or defensive leverage triggered with no MV adjustment leg
    if not active_adjs and plan.get("action_kind") == "derisk":
        if not any(_order_direction(d) < 0 for d in non_hold):
            missing.append(
                "配置计划要求降风险（真实敞口超限或防御层含杠杆），本轮修订既无减仓订单也未写明暂缓理由"
            )

    return missing


def gate(
    store,
    snapshot: Mapping[str, Any] | None,
    *,
    allocation_plan_id: str = "",
    allocation_response: Mapping[str, Any] | None = None,
    decisions: Sequence[Any] = (),
) -> tuple[list[str], dict[str, Any]]:
    """Run the pre-risk allocation acceptance check against the frozen allocation plan."""
    frozen = frozen_allocation_plan(store, snapshot)
    if frozen is None:
        return [], {"plan_id": "", "policy_mode": "shadow", "action_required": False}

    plan = frozen["payload"]
    active = active_allocation_policy_for_rules(store=store)
    pol = active["policy"] if active else None
    policy_mode = pol.mode if pol is not None else str(plan.get("policy_mode") or "shadow")

    missing = check(
        plan,
        allocation_plan_id=allocation_plan_id,
        allocation_response=allocation_response,
        decisions=decisions,
        policy=pol,
    )
    detail = {
        "projection_id": frozen["projection_id"],
        "plan_id": str(plan.get("plan_id") or ""),
        "policy_mode": policy_mode,
        "action_required": bool(plan.get("action_required")),
        "action_kind": str(plan.get("action_kind") or "none"),
    }
    return missing, detail
