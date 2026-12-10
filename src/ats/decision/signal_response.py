"""Exit-signal response gate between the Chief and Risk (ant-decision-integration D1, spec decision/thesis-signal-response).

Deterministic: reads the thesis-monitor runs frozen in the research snapshot, lists the exit rules that hold at a
review point, and checks that the revision answers each one — clearing the position (an exit is a full sell, user 2026-12-10), or a written reason
not to act. It never rewrites the proposal and never asks a model; a miss sends the revision back to the Chief.
It is NOT a Risk rule: Risk reads no research projection (spec agent/risk-officer-inputs).
"""

from __future__ import annotations

import re
from typing import Any

MIN_REASON_CHARS = 15            # a decline must say which evidence outweighs the signal, not just "不执行"
_RULE_ID = re.compile(r"\bE\d+\b")


def gate_enabled() -> bool:
    """config/workflow/decision_profiles.yaml `thesis_signal_gate.enabled` (default off: record only)."""
    from ..config import REPO_ROOT
    from ..workflow.yaml_cache import load_yaml

    try:
        doc = load_yaml(REPO_ROOT / "config" / "workflow" / "decision_profiles.yaml") or {}
    except Exception:  # noqa: BLE001 - unreadable config keeps the gate off
        return False
    return bool((doc.get("thesis_signal_gate") or {}).get("enabled", False))


def frozen_monitor_runs(store, snapshot: dict) -> list[dict]:
    """The thesis-monitor payloads frozen in this cycle's snapshot (by projection id and content hash)."""
    from ..agent.task_projection import ProjectionScope
    from ..agents.chief.assemble import THESIS_ROLE, _latest_row

    runs = []
    for item in (snapshot or {}).get("optional_items") or []:
        if item.get("category") != "thesis_monitor":
            continue
        row = _latest_row(store, role=THESIS_ROLE, scope=ProjectionScope(kind="entity", id=item["scope_id"]),
                          projection_id=item["projection_id"], content_hash=item["content_hash"])
        if row is not None:
            runs.append({"role": THESIS_ROLE, "scope": f"entity:{item['scope_id']}",
                         "projection_id": item["projection_id"], "payload": row.get("payload") or {}})
    return runs


def check(exits: dict[str, list[str]], responses: list[dict], decisions: list, *,
          monitored: set[str] = frozenset()) -> list[str]:
    """What the revision fails to answer, as "ANT：E1 缺表态" lines; empty when every signal is answered.

    `exits`: symbol -> exit rule ids that hold at a review point. `monitored`: symbols whose orders must cite an
    exit rule id in `invalidation` (D2/D7).
    """
    missing: list[str] = []
    by_key = {(str(r.get("symbol", "")).upper(), str(r.get("rule_id", "")).upper()): r for r in responses or []}
    for symbol, rule_ids in sorted(exits.items()):
        # an exit is carried out by clearing the position (user 2026-12-10), not by stepping down a tier
        clearing = [d for d in decisions if d.symbol == symbol and d.action == "sell" and d.target_weight == 0]
        for rule_id in rule_ids:
            answer = by_key.get((symbol, rule_id.upper()))
            if answer is None:
                missing.append(f"{symbol}：{rule_id} 缺表态")
            elif answer.get("response") == "propose" and not clearing:
                missing.append(f"{symbol}：{rule_id} 表态为提案，但本轮没有清仓 {symbol}"
                               "（退出信号须清仓：action=sell、target_weight=0）")
            elif answer.get("response") == "decline" and len(str(answer.get("reason") or "").strip()) < MIN_REASON_CHARS:
                missing.append(f"{symbol}：{rule_id} 不执行但没有写明依据（理由至少 {MIN_REASON_CHARS} 字）")
    for d in decisions:
        if d.symbol in monitored and d.action != "hold" and not _RULE_ID.search(d.invalidation or ""):
            missing.append(f"{d.symbol}：订单的 invalidation 没有引用退出规则编号（如 E1）")
    return missing


def gate(store, snapshot: dict, responses: list[dict], decisions: list) -> tuple[list[str], dict[str, Any]]:
    """(missing lines, detail) for one revision against the cycle's frozen monitor runs."""
    from ..agents.chief.assemble import actionable_exits

    runs = frozen_monitor_runs(store, snapshot)
    exits = actionable_exits(runs)
    monitored = {str((r["payload"] or {}).get("entity") or r["scope"].partition(":")[2]).upper() for r in runs}
    missing = check(exits, responses, decisions, monitored=monitored)
    return missing, {"exits": exits, "monitor_refs": [r["projection_id"] for r in runs]}
