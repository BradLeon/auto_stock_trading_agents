"""Per-workflow legacy/shadow/dispatcher ownership and safe invocation helpers."""

from __future__ import annotations

from datetime import date, datetime, timezone
import logging
import os
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo

import yaml

from ..agent.task_projection import ProjectionScope
from ..config import REPO_ROOT
from .dispatcher import Dispatcher, default_data_vintage
from .planning import TASK_ROLE, build_plan
from .run_contracts import TriggerContext
from .store import IdentityConflict, WorkflowStore
from .triggers import TriggerService, load_trigger_policies, trigger_key

log = logging.getLogger("ats.workflow.ownership")


class OwnershipError(ValueError):
    pass


def load_workflow_owners(config_dir: str | Path | None = None) -> dict[str, Any]:
    root = Path(config_dir or os.environ.get("ATS_CONFIG_DIR", REPO_ROOT / "config"))
    path = root / "workflow" / "workflow_owners.yaml"
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    workflows = payload.get("workflows", {}) or {}
    for workflow_id, value in workflows.items():
        mode = value.get("mode", "legacy")
        if mode not in {"legacy", "shadow", "dispatcher"}:
            raise OwnershipError(f"workflow {workflow_id!r} has invalid owner mode {mode!r}")
        task_ids = tuple(value.get("task_ids", ()))
        if not task_ids or set(task_ids) - set(TASK_ROLE):
            raise OwnershipError(f"workflow {workflow_id!r} has invalid Phase E task IDs")
    return payload


def owner_mode(workflow_id: str, *, config_dir: str | Path | None = None,
               scope: ProjectionScope | None = None) -> str:
    config = load_workflow_owners(config_dir)
    entry = (config.get("workflows", {}) or {}).get(workflow_id)
    if entry is None:
        raise OwnershipError(f"workflow {workflow_id!r} has no declared owner")
    from .schedule_runtime import current_owner
    from .planning import _scopes

    if scope is None:
        return current_owner(workflow_id, {"kind": "portfolio", "id": ""}, candidate=str(entry.get("mode", "legacy")))
    root = Path(config_dir or os.environ.get("ATS_CONFIG_DIR", REPO_ROOT / "config"))
    scopes = _scopes(tuple(entry["task_ids"])[0], scope, root)
    modes = {current_owner(workflow_id, item.model_dump(mode="json"), candidate=str(entry.get("mode", "legacy"))) for item in scopes}
    if len(modes) != 1:
        raise OwnershipError("mixed SQL owners require exact-scope calls")
    return modes.pop()


def _calendar_scope(event):
    entity = str((event.get("payload", {}) or {}).get("entity") or event.get("entity") or "")
    if not entity and str(event.get("event_id", "")).startswith("earnings:"):
        entity = str(event["event_id"]).split(":")[1]
    return ProjectionScope(kind="entity", id=entity.upper()) if entity else ProjectionScope(kind="portfolio")


def _database_path(mode: str, *, config_dir: str | Path | None = None) -> str | None:
    if mode != "shadow":
        return None
    configured = os.environ.get("ATS_SHADOW_DB_PATH", "")
    if configured:
        path = Path(configured).expanduser()
    else:
        config = load_workflow_owners(config_dir)
        path = Path(str(config.get("shadow_database", "var/shadow/phase-e.sqlite")))
        if not path.is_absolute():
            path = REPO_ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


def _request_body(entry: Mapping[str, Any], scope: ProjectionScope,
                  request: Mapping[str, Any] | None) -> dict[str, Any]:
    frozen_request = dict(request or {})
    task_ids = tuple(entry.get("task_ids", ()))
    requested = tuple(frozen_request.get("requested_tasks", task_ids))
    return {
        **frozen_request,
        "requested_tasks": list(requested),
        "scope": scope.model_dump(mode="json"),
        "task_inputs": frozen_request.get("task_inputs", {}),
        "profile_id": frozen_request.get("profile_id", ""),
        "enter_decision_cycle": bool(frozen_request.get("enter_decision_cycle", False)),
    }


def workflow_store_for_owner(workflow_id: str, *, config_dir: str | Path | None = None,
                              scope: ProjectionScope | None = None
                              ) -> WorkflowStore:
    owners = load_workflow_owners(config_dir)
    entry = (owners.get("workflows", {}) or {}).get(workflow_id)
    if entry is None:
        raise OwnershipError(f"workflow {workflow_id!r} has no declared owner")
    return WorkflowStore(_database_path(owner_mode(workflow_id, config_dir=config_dir, scope=scope), config_dir=config_dir))


# Pre-run data-product check for owned workflow runs (`consumer_health.gate`). Installed by the production
# entry points that run workflows for real -- the dispatcher daemon and `ats workflow run` -- so library
# callers and tests keep running without it unless they opt in.
PRODUCT_HEALTH_GATE = None


def install_product_health_gate() -> None:
    global PRODUCT_HEALTH_GATE
    from .consumer_health import gate

    PRODUCT_HEALTH_GATE = gate


def _product_health_gate():
    from .isolation import verified_isolation_root

    return None if verified_isolation_root() is not None else PRODUCT_HEALTH_GATE


def _record_skipped_not_owned(workflow_id: str, trigger: TriggerContext, *, scope: Mapping[str, Any] | None = None) -> None:
    """Leave a record that a trigger was dropped because the Dispatcher does not own the workflow (once per trigger)."""
    from .schedule_runtime import observe_skipped_not_owned

    try:
        key = trigger_key(trigger)
    except Exception:  # noqa: BLE001 - a trigger shape trigger_key rejects still deserves a record
        key = f"{workflow_id}:{trigger.kind}"
    observe_skipped_not_owned(key, {
        "workflow": workflow_id, "owner": "legacy", "kind": trigger.kind, "scope": scope,
        "trigger": trigger.model_dump(mode="json"),
        "reason": "the workflow is not owned by the Dispatcher (paused); the trigger was not run"})


def run_owned_workflow(workflow_id: str, *, scope: ProjectionScope,
                       trigger: TriggerContext, request: Mapping[str, Any] | None = None,
                       now: datetime | None = None,
                       config_dir: str | Path | None = None) -> dict[str, Any]:
    """Run only a declared non-legacy owner; shadow uses a separate entire SQLite DB."""
    owners = load_workflow_owners(config_dir)
    entry = (owners.get("workflows", {}) or {}).get(workflow_id)
    if entry is None:
        raise OwnershipError(f"workflow {workflow_id!r} has no declared owner")
    mode = entry.get("mode", "legacy")
    from .schedule_runtime import current_owner, startup as schedule_startup
    from .planning import _scopes

    schedule_startup(config_dir=config_dir)
    resolved = _scopes(tuple(entry["task_ids"])[0], scope,
                       Path(config_dir or os.environ.get("ATS_CONFIG_DIR", REPO_ROOT / "config")))
    modes = {current_owner(tuple(entry["task_ids"])[0], target.model_dump(mode="json"), candidate=mode)
             for target in resolved}
    if len(modes) != 1:
        raise OwnershipError("mixed SQL owners: dispatch exact scopes independently")
    mode = modes.pop()
    if mode == "legacy":
        _record_skipped_not_owned(workflow_id, trigger, scope=scope.model_dump(mode="json"))
        return {"workflow_id": workflow_id, "owner": mode, "status": "legacy"}
    from ..execution.broker_write_guard import startup

    startup(caller="run_owned_workflow", mode=mode)
    task_ids = tuple(entry.get("task_ids", ()))
    request_body = _request_body(entry, scope, request)
    requested = tuple(request_body["requested_tasks"])
    if set(requested) - set(task_ids):
        raise OwnershipError(
            f"request contains tasks not owned by {workflow_id!r}: {set(requested) - set(task_ids)}")
    ctx = trigger.model_copy(deep=True)
    ctx.workflow_id = workflow_id
    ctx.validate_for_use()
    path = _database_path(mode, config_dir=config_dir)
    store = WorkflowStore(path)
    policies = load_trigger_policies(config_dir)
    policy = policies.get(workflow_id, policies["default"])
    def plan_factory(context, body, run_id):
        plan = build_plan(
            requested_tasks=body["requested_tasks"], scope=scope,
            trigger=context, as_of=body.get("as_of", context.requested_at),
            run_id=run_id, profile_id=body.get("profile_id", ""),
            enter_decision_cycle=body["enter_decision_cycle"],
            config_dir=config_dir, namespace=mode,
            task_inputs=body.get("task_inputs", {}))
        return plan


    from .runtime_reads import check_plan_reads

    check_plan_reads(plan_factory(ctx, request_body, "read-preflight"))
    result = TriggerService(store, policy=policy).dispatch(
        ctx, request=request_body, plan_factory=plan_factory,
        dispatcher=Dispatcher(workflow_store=store, vintage_resolver=default_data_vintage,
                              product_health=_product_health_gate()), now=now)
    from .report_publishers import publish

    reports = publish(workflow_id, result, store_path=store.path)
    return {"workflow_id": workflow_id, "owner": mode, **result, **({"reports": reports} if reports else {})}


def research_schedule_entries(*, config_dir: str | Path | None = None) -> dict[str, dict[str, Any]]:
    root = Path(config_dir or os.environ.get("ATS_CONFIG_DIR", REPO_ROOT / "config"))
    payload = yaml.safe_load((root / "workflow" / "research_schedules.yaml").read_text(
        encoding="utf-8")) or {}
    owners = load_workflow_owners(config_dir).get("workflows", {})
    entries = {}
    for workflow_id, value in (payload.get("workflows", {}) or {}).items():
        owner = owners.get(workflow_id)
        if owner is None:
            raise OwnershipError(f"scheduled workflow {workflow_id!r} has no owner entry")
        from .schedule_runtime import current_owner
        from .planning import _scopes

        resolved = _scopes(tuple(value.get("task_ids", ()))[0], ProjectionScope.model_validate(value["scope"]), root)
        modes = {current_owner(workflow_id, item.model_dump(mode="json"), candidate=owner.get("mode")) for item in resolved}
        if not modes.intersection({"shadow", "dispatcher"}) or not value.get("enabled", False):
            continue
        task_ids = tuple(value.get("task_ids", ()))
        if set(task_ids) - set(owner.get("task_ids", ())):
            raise OwnershipError(f"schedule {workflow_id!r} contains tasks outside its owner")
        cron = value.get("cron", {})
        if not all(key in cron for key in ("hour", "minute", "timezone")):
            raise OwnershipError(f"schedule {workflow_id!r} has incomplete cron settings")
        entries[workflow_id] = {**value, "task_ids": task_ids,
                                "scope": ProjectionScope.model_validate(value["scope"])}
    return entries


_MACRO_SECTOR_WORKFLOWS = frozenset({"macro-review", "sector-review", "layer-review"})
_PEAD_WORKFLOWS = frozenset({"information-brief", "fundamental-routine", "fundamental-event"})


def event_trigger_switches(*, config_dir: str | Path | None = None) -> dict[str, bool]:
    """Operator switches for calendar-event waking (`event_triggers` in the research schedule config).

    `earnings` wakes Information + Fundamental on earnings events; `macro_sector` wakes Macro (and the
    Layer/Sector family) on FOMC/CPI/PCE/NFP/GDP releases. A missing key keeps the production default.
    """
    root = Path(config_dir or os.environ.get("ATS_CONFIG_DIR", REPO_ROOT / "config"))
    payload = yaml.safe_load((root / "workflow" / "research_schedules.yaml").read_text(
        encoding="utf-8")) or {}
    switches = payload.get("event_triggers", {}) or {}
    return {"earnings": bool(switches.get("earnings", True)),
            "macro_sector": bool(switches.get("macro_sector", False))}


def event_trigger_enabled(workflow_id: str) -> bool:
    """Is event-driven waking of this workflow allowed by the operator's `event_triggers` switches?"""
    switches = event_trigger_switches()
    if workflow_id in _MACRO_SECTOR_WORKFLOWS:
        return switches["macro_sector"]
    if workflow_id in _PEAD_WORKFLOWS:
        return switches["earnings"]
    return True


def dispatch_calendar_event(event: Mapping[str, Any], *,
                            admitted_materials: list[Mapping[str, Any]],
                            now: datetime | None = None,
                            config_dir: str | Path | None = None,
                            calendar_store=None) -> list[dict[str, Any]]:
    """Route a versioned released event only with caller-verified admitted materials."""
    from .routing import resolve_event_route, route_applies
    from ..data.stores.schedule_calendar import ScheduleCalendarStore

    route = resolve_event_route(event, materials=admitted_materials, config_dir=config_dir)
    calendar_store = calendar_store or ScheduleCalendarStore()
    current = next((item for item in calendar_store.latest_events(limit=10_000)
                    if item["event_id"] == route.event_id), None)
    if (current is None or str(current["event_version"]) != route.event_version):
        raise OwnershipError("calendar event version is no longer current; refresh before routing")
    if current.get("quality_status") != "ok":
        raise OwnershipError("calendar event has unresolved source conflicts; routing is blocked")
    payload = event.get("payload", {}) or {}
    if route.scope_resolver == "event_entity":
        entity = str(payload.get("entity") or event.get("entity") or "").upper()
        if not entity:
            identity = str(event.get("event_id", "")).split(":")
            entity = identity[1].upper() if len(identity) > 2 and identity[0] == "earnings" else ""
        if not entity:
            raise OwnershipError("event_entity route requires a canonical entity")
        scope = ProjectionScope(kind="entity", id=entity)
    else:
        scope = ProjectionScope(kind="portfolio", id="portfolio")
    references = [str(item.get("ref") or item.get("reference") or item.get("document_id") or "")
                  for item in admitted_materials if item.get("status") == "admitted"]
    references = [item for item in references if item]
    fiscal_label = str(payload.get("fiscal_label") or payload.get("reference_period") or "")
    outcomes = []
    for workflow_id in route.workflow_ids:
        if not route_applies(workflow_id, scope, config_dir=config_dir):
            outcomes.append({"workflow_id": workflow_id, "status": "not_applicable"})
            continue
        mode = owner_mode(workflow_id, config_dir=config_dir, scope=scope)
        if mode == "legacy":
            _record_skipped_not_owned(workflow_id, TriggerContext(
                kind="event", workflow_id=workflow_id, event_id=route.event_id, event_version=route.event_version))
            outcomes.append({"workflow_id": workflow_id, "owner": mode, "status": mode})
            continue
        if not event_trigger_enabled(workflow_id):
            # The operator paused this family of event triggers (`event_triggers` in the research schedule config). The legacy
            # scheduler honoured that; the Dispatcher's calendar path did not read it at all, so handing a
            # workflow to the Dispatcher would have silently turned the triggers back on (found 2026-10-17).
            outcomes.append({"workflow_id": workflow_id, "owner": mode, "status": "event_trigger_paused"})
            continue
        workflow_store_for_owner(workflow_id, config_dir=config_dir, scope=scope).supersede_event(
            event_id=route.event_id, current_version=route.event_version, at=now)
        task_inputs = {
            "event_id": route.event_id,
            "event_version": route.event_version,
            "event_type": route.route_kind,
            "event_state": route.event_state,
            "material_state": "admitted" if references else "missing",
            "admitted_material_refs": references,
            "fiscal_label": fiscal_label,
            "trigger": ("earnings_release" if route.route_kind == "earnings:release" else
                        "information_brief_update" if route.route_kind == "earnings:plan" else
                        "company_event"),
            "fundamental_trigger": (
                "earnings_release" if route.route_kind == "earnings:release" else
                "information_brief_update" if route.route_kind == "earnings:plan" else
                "company_event"),
        }
        context = TriggerContext(kind="event", workflow_id=workflow_id,
                                 event_id=route.event_id,
                                 event_version=route.event_version)
        result = run_owned_workflow(
            workflow_id, scope=scope, trigger=context,
            request={"requested_tasks": [workflow_id], "task_inputs": task_inputs,
                     "as_of": str(event.get("valid_from")
                                  if route.route_kind.endswith(":release") else
                                  (now or datetime.now(timezone.utc)).isoformat())},
            now=now, config_dir=config_dir)
        outcomes.append(result)
    return outcomes


def dispatch_planned_calendar_events(*, calendar_store=None, now: datetime | None = None,
                                     config_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Run allow-listed preparation workflows once inside configured lead windows."""
    from ..data.stores.schedule_calendar import ScheduleCalendarStore
    from .routing import resolve_event_route, route_applies

    repository = calendar_store or ScheduleCalendarStore()
    instant = now or datetime.now(timezone.utc)
    outcomes = []
    for event in repository.latest_events(limit=10_000):
        if event["status"] != "planned":
            continue
        planned = {**event, "event_subtype": "plan"}
        try:
            route = resolve_event_route(planned, materials=[], config_dir=config_dir)
        except Exception:
            continue  # not a planned event type with an explicit route
        if route.lead_days_before <= 0 or not event.get("event_date"):
            continue
        today = instant.astimezone(ZoneInfo(route.window_timezone)).date()
        event_date = date.fromisoformat(str(event["event_date"]))
        days_until = (event_date - today).days
        if not 0 <= days_until <= route.lead_days_before:
            continue
        try:
            results = dispatch_calendar_event(
                planned, admitted_materials=[], now=instant, config_dir=config_dir,
                calendar_store=repository)
            outcomes.append({"event_id": event["event_id"],
                             "event_version": event["event_version"],
                             "days_until": days_until, "workflows": results})
        except Exception as exc:
            outcomes.append({"event_id": event["event_id"],
                             "event_version": event["event_version"],
                             "status": "blocked", "reason": str(exc)[:300]})
    return outcomes


def dispatch_released_calendar_events(*, calendar_store=None, now: datetime | None = None,
                                      config_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Wake allow-listed analysis workflows for currently released, admitted events."""
    from ..data.stores.schedule_calendar import ScheduleCalendarStore

    repository = calendar_store or ScheduleCalendarStore()
    outcomes = []
    for event in repository.latest_events(limit=10_000):
        if event["status"] != "released":
            continue
        materials = []
        for confirmation in event.get("release_confirmations", []):
            materials.extend({**item, "status": "admitted"}
                             for item in confirmation.get("materials", []))
        if not materials:
            continue
        try:
            results = dispatch_calendar_event(event, admitted_materials=materials, now=now,
                                              config_dir=config_dir, calendar_store=repository)
            outcomes.append({"event_id": event["event_id"],
                             "event_version": event["event_version"],
                             "workflows": results})
        except Exception as exc:
            outcomes.append({"event_id": event["event_id"],
                             "event_version": event["event_version"],
                             "status": "blocked", "reason": str(exc)[:300]})
    return outcomes


def record_due_calendar_material_waits(*, calendar_store=None, now: datetime | None = None,
                                       config_dir: str | Path | None = None
                                       ) -> list[dict[str, Any]]:
    """Record due planned releases that still lack admitted materials.

    Date-only calendar entries become due on the event date in the route's local
    timezone; this records a retryable state without inventing a release time or
    invoking an analysis task.
    """
    from ..data.stores.schedule_calendar import ScheduleCalendarStore
    from .routing import resolve_event_route, route_applies

    repository = calendar_store or ScheduleCalendarStore()
    instant = now or datetime.now(timezone.utc)
    outcomes = []
    for event in repository.latest_events(limit=10_000):
        if event["status"] != "planned" or not event.get("event_date"):
            continue
        released = {**event, "event_subtype": "release", "status": "released"}
        try:
            route = resolve_event_route(released, materials=[], config_dir=config_dir,
                                        validate_materials=False)
        except Exception:
            continue  # no explicit release route for this planned event

        if event.get("time_precision") == "minute" and event.get("utc_at"):
            try:
                release_at = datetime.fromisoformat(
                    str(event["utc_at"]).replace("Z", "+00:00"))
                if release_at.tzinfo is None or instant.astimezone(timezone.utc) < \
                        release_at.astimezone(timezone.utc):
                    continue
            except ValueError:
                continue
        else:
            route_day = instant.astimezone(ZoneInfo(route.window_timezone)).date()
            if date.fromisoformat(str(event["event_date"])) > route_day:
                continue

        waiting = []
        for workflow_id in route.workflow_ids:
            scope = _calendar_scope(event)
            if not route_applies(workflow_id, scope, config_dir=config_dir):
                continue
            mode = owner_mode(workflow_id, config_dir=config_dir, scope=scope)
            if mode == "legacy":
                _record_skipped_not_owned(workflow_id, TriggerContext(
                    kind="event", workflow_id=workflow_id, event_id=route.event_id, event_version=route.event_version))
                continue
            store = workflow_store_for_owner(workflow_id, config_dir=config_dir, scope=scope)
            store.supersede_event(event_id=route.event_id,
                                  current_version=route.event_version, at=instant)
            context = TriggerContext(kind="event", workflow_id=workflow_id,
                                     event_id=route.event_id,
                                     event_version=route.event_version)
            context.validate_for_use()
            key = trigger_key(context)
            request = {"calendar_event_id": route.event_id,
                       "event_version": route.event_version,
                       "workflow_id": workflow_id,
                       "reason_code": "release_material_not_admitted"}
            try:
                row = store.record_trigger(
                    trigger_key=key, kind="event", workflow_id=workflow_id,
                    request=request, event_id=route.event_id,
                    event_version=route.event_version, at=instant)
            except IdentityConflict:
                # The earnings plan wake-up and this waiting record share one key (workflow, event id, event
                # version). The plan record, written earlier for the same version, stays as it is: it already
                # ran, and the release wake-up gets a new version (hence a new key) once materials are admitted.
                # One such event must not stop the waiting records of the events after it (LRCX, 2026-10-22).
                log.info("calendar wait for %s (%s): a wake-up already holds this key; left as is",
                         route.event_id, workflow_id)
                continue
            if row["status"] in {"planned", "pending"}:
                store.resolve_planned_trigger(
                    key, status="waiting_material",
                    reason_code="release_material_not_admitted", at=instant)
                row = store.get_trigger(key) or row
            waiting.append({"workflow_id": workflow_id, "trigger_key": key,
                            "status": row["status"],
                            "reason": row.get("reason_code", "")})
        if waiting:
            outcomes.append({"event_id": route.event_id,
                             "event_version": route.event_version,
                             "status": "waiting_material", "workflows": waiting})
    return outcomes


def reconcile_calendar_trigger_versions(*, calendar_store=None, now: datetime | None = None,
                                         config_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Supersede old event triggers, including cancellations and in-flight work."""
    from ..data.stores.schedule_calendar import ScheduleCalendarStore
    from .routing import _routes, route_applies

    repository = calendar_store or ScheduleCalendarStore()
    rules = _routes(config_dir)
    outcomes = []
    for event in repository.latest_events(limit=10_000, include_cancelled=True):
        scope = _calendar_scope(event)
        workflow_ids = sorted({str(workflow_id) for rule in rules
            if event["event_type"] in (rule["event_type"] if isinstance(rule["event_type"], list) else [rule["event_type"]])
            for workflow_id in rule.get("workflow_ids", ())})
        for workflow_id in workflow_ids:
            if not route_applies(workflow_id, scope, config_dir=config_dir):
                continue
            if owner_mode(workflow_id, config_dir=config_dir, scope=scope) == "legacy":
                continue
            changed = workflow_store_for_owner(workflow_id, config_dir=config_dir, scope=scope).supersede_event(
                event_id=event["event_id"], current_version=str(event["event_version"]), at=now)
            if changed:
                outcomes.append({"event_id": event["event_id"],
                                 "event_version": event["event_version"],
                                 "workflow_id": workflow_id, "superseded": changed})
    return outcomes


__all__ = ["OwnershipError", "load_workflow_owners", "owner_mode",
           "dispatch_calendar_event", "dispatch_released_calendar_events",
           "record_due_calendar_material_waits",
           "dispatch_planned_calendar_events", "research_schedule_entries",
           "reconcile_calendar_trigger_versions", "run_owned_workflow",
           "workflow_store_for_owner"]
