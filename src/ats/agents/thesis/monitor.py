"""Publish a thesis-monitor run as a `thesis_monitor` projection, and push Feishu only when its state changed.

ant-thesis-monitor group 4 (design D10).  The projection carries the code result and, in a separate field, the
model narration; it never carries an order, a quantity or a target weight.  Reading the previous run is reading
this task's own projection (architecture_guards.OWNED_PROJECTION_ROLES).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from ...agent.task_projection import ProjectionScope, build_envelope
from .engine import MonitorResult

log = logging.getLogger(__name__)
ROLE = "thesis_monitor"


# --------------------------------------------------------------------------- #
# Payload
# --------------------------------------------------------------------------- #
def narration_block(narration=None, *, skipped: str = "", failed: str = "") -> dict[str, Any] | None:
    """The projection's `narration` field from a narrator.Narration, or a skipped / failed note."""
    if narration is not None:
        view = narration.view
        return {"status": "cached" if narration.cached else "narrated",
                "judged": [j.model_dump(mode="json") for j in view.judged],
                "hits": [h.model_dump(mode="json") for h in view.hits],
                "summary": view.summary, "dropped": list(narration.dropped), "cache_key": narration.cache_key}
    if failed:
        return {"status": "failed", "note": failed}
    if skipped:
        return {"status": "skipped", "note": skipped}
    return None


def build_payload(result: MonitorResult, narration: dict[str, Any] | None = None, *,
                  previous_ref: str = "") -> dict[str, Any]:
    rules = [{"id": r.id, "kind": kind, "label": r.label, "question": r.question, "outcome": r.outcome,
              "basis": r.basis}
             for kind, items in (("exit", result.exits), ("reduce", result.reduces), ("add", result.adds))
             for r in items]
    indicators = [{"key": i.key, "doc_ref": i.doc_ref, "question": i.question, "label": i.label,
                   "criterion": i.criterion, "verdict": i.verdict, "shown": i.shown, "basis": i.basis,
                   "used": [list(u) if isinstance(u, tuple) else u for u in i.used], "sources": list(i.sources),
                   "proxied": i.proxied, "background": i.background} for i in result.indicators]
    return {"entity": result.symbol, "run_date": result.as_of, "config_digest": result.config_digest,
            "conclusion": result.conclusion, "indicators": indicators, "rules": rules,
            "exit_signal": result.exit_signal, "reduce_signal": result.reduce_signal,
            "reduce_questions": list(result.reduce_questions), "add_signal": result.add_signal,
            "priority_note": result.priority_note, "review_point": result.review_point,
            "review_reasons": list(result.review_reasons), "no_add": result.no_add,
            "no_add_reasons": list(result.no_add_reasons), "narration": narration, "previous_ref": previous_ref}


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #
def latest(store, symbol: str) -> dict | None:
    """The newest published monitor projection of `symbol`, or None."""
    rows = store.task_projection_envelopes(agent_role=ROLE, scope_kind="entity", scope_id=symbol.upper(),
                                           status="published", limit=5)
    # created_at has second precision: two runs in the same second are told apart by their run date
    return max(rows, key=lambda r: (r["created_at"], (r.get("payload") or {}).get("run_date", ""))) if rows else None


def publish(store, result: MonitorResult, narration: dict[str, Any] | None = None, *,
            previous: dict | None = None, input_refs: list[str] | None = None,
            versions: dict[str, str] | None = None) -> str:
    """Save the run as a projection; returns its id."""
    previous_ref = (previous or {}).get("projection_id", "")
    payload = build_payload(result, narration, previous_ref=previous_ref)
    envelope = build_envelope(
        role=ROLE, payload=payload, scope=ProjectionScope(kind="entity", id=result.symbol),
        as_of=datetime.now(UTC).isoformat(timespec="seconds"),
        input_refs=[*(input_refs or []), *([previous_ref] if previous_ref else [])],
        supersedes_projection_id=previous_ref, **(versions or {}))
    store.save_task_projection_envelope(envelope)
    return envelope.projection_id


# --------------------------------------------------------------------------- #
# Feishu: only when an indicator state, a rule outcome or the review-point flag changed
# --------------------------------------------------------------------------- #
def changes(previous: dict[str, Any] | None, current: dict[str, Any]) -> list[str]:
    """What moved since the previous run; the first run of a symbol counts as a change ("首期")."""
    if previous is None:
        return ["首期监测"]
    out = []
    before = {i["key"]: i.get("shown") or i["verdict"] for i in previous.get("indicators") or []}
    for item in current["indicators"]:
        now, was = item.get("shown") or item["verdict"], before.get(item["key"])
        if was is None:
            out.append(f"新指标 {item['key']}：{now}")
        elif was != now:
            out.append(f"{item['key']}：{was} → {now}")
    for key in sorted(set(before) - {i["key"] for i in current["indicators"]}):
        out.append(f"指标移除 {key}")
    ruled = {r["id"]: r["outcome"] for r in previous.get("rules") or []}
    for rule in current["rules"]:
        was = ruled.get(rule["id"])
        if was != rule["outcome"]:
            out.append(f"{rule['id']} {rule['label']}：{was or '（新规则）'} → {rule['outcome']}")
    if bool(previous.get("review_point")) != bool(current.get("review_point")):
        out.append("进入复核点" if current.get("review_point") else "离开复核点")
    return out


def message(current: dict[str, Any], moved: list[str]) -> tuple[str, str]:
    title = f"论点监测 {current['entity']} {current['run_date']}：{current['conclusion']}"
    lines = ["变化：", *[f"- {m}" for m in moved]]
    if current.get("review_point"):
        lines.append("复核点：" + "；".join(current.get("review_reasons") or []))
    if current.get("no_add"):
        lines.append("加仓禁止窗口：" + "；".join(current.get("no_add_reasons") or []))
    lines.append(f"退出信号：{'有' if current.get('exit_signal') else '无'}；减仓：{current.get('reduce_signal')}；"
                 f"升档：{'满足' if current.get('add_signal') else '不满足'}")
    return title, "\n".join(lines)


def _push(title: str, body: str) -> None:
    from ...channel import get_channel
    from ...schemas.channel import Notification

    get_channel().push(Notification(kind="info", title=title, body=body))


def notify_if_changed(previous: dict[str, Any] | None, current: dict[str, Any], *, send=None) -> dict[str, Any]:
    """Push one Feishu message when the state moved; never raises (a push must not change the run)."""
    moved = changes(previous, current)
    if not moved:
        return {"pushed": False, "changes": []}
    title, body = message(current, moved)
    try:
        (send or _push)(title, body)
        return {"pushed": True, "changes": moved}
    except Exception as exc:  # noqa: BLE001
        log.warning("thesis monitor push failed: %s", exc)
        return {"pushed": False, "changes": moved, "error": f"{type(exc).__name__}: {exc}"}
