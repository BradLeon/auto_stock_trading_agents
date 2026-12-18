"""One frozen, versioned requirement set for analysis and actual Chief entry."""
import logging
from datetime import UTC, datetime

from ..agent.task_projection import ProjectionScope, reuse_decision
from .read_scope import ReadUnavailable
from .planning import MAX_UNCOVERED_FUNDAMENTAL, TASK_ROLE, _hash, build_plan, task_config_hashes
from .run_contracts import TriggerContext

log = logging.getLogger(__name__)


def freeze(plan, *, outcomes=None, manifest=None, workflow_store_path=""):
    if not plan.enter_decision_cycle:
        raise ReadUnavailable("decision request was not declared")
    value = {"version": "decision-requirements-v1", "plan": plan.as_dict(),
            "plan_hash": plan.plan_hash, "outcomes": outcomes,
            "manifest": manifest, "workflow_store_path": str(workflow_store_path),
            "read_dependencies": freeze_read_dependencies(plan)}
    value["requirements_hash"] = _hash(value)
    return value


def dependency_identities(plan):
    from .runtime_reads import business_identity, configured_entities, task_identity
    identities = [task_identity(plan, task) for task in plan.tasks]
    identities.append(business_identity("chief", kind="portfolio", scope_id="portfolio",
        entities=configured_entities("portfolio", "portfolio", config_dir=plan.config_root),
        as_of=plan.as_of, explicit=(plan.task_inputs.get("read_scopes") or {}).get("chief:portfolio")))
    return {who.key: who for who in identities}


def freeze_read_dependencies(plan):
    """The business scopes this decision reads, frozen with the requirements (no route or qualification state)."""
    from .isolation import verified_isolation_root
    from .runtime_reads import gate_read

    rows = []
    isolated = verified_isolation_root() is not None
    for who in dependency_identities(plan).values():
        gate_read(who)
        rows.append({"identity": who.as_row(), "candidate_isolated": isolated})
    return rows


def validate_read_dependencies(plan, requirements):
    from .isolation import verified_isolation_root
    from .read_scope import ReadScope
    from .runtime_reads import gate_read

    expected = dependency_identities(plan)
    rows = requirements.get("read_dependencies") or []
    if len(rows) != len(expected) or {row.get("identity", {}).get("consumer_id") for row in rows} != {
            who.consumer_id for who in expected.values()}:
        raise ReadUnavailable("frozen read dependency closure missing")
    seen = set()
    for row in rows:
        who = ReadScope(**row["identity"])
        if who.key not in expected or who.key in seen:
            raise ReadUnavailable("frozen read dependency scope differs")
        seen.add(who.key)
        if row["candidate_isolated"] and verified_isolation_root() is None:
            raise ReadUnavailable("isolated research basis cannot authorize production")
        gate_read(who)
    if seen != set(expected):
        raise ReadUnavailable("required read dependency omitted")


def restore(requirements):
    if not requirements or requirements.get("version") != "decision-requirements-v1":
        raise ReadUnavailable("fixed decision requirements missing")
    if requirements.get("requirements_hash") != _hash({k: v for k, v in requirements.items()
                                                      if k != "requirements_hash"}):
        raise ReadUnavailable("fixed decision requirements integrity mismatch")
    raw = requirements.get("plan") or {}
    try:
        plan = build_plan(
            requested_tasks=raw["requested_tasks"], scope=ProjectionScope.model_validate(raw["request_scope"]),
            trigger=TriggerContext.model_validate(raw["trigger"]), as_of=raw["as_of"],
            run_id=raw["run_id"], profile_id=raw["profile_id"], enter_decision_cycle=True,
            task_inputs=raw["task_inputs"], config_dir=raw["config_root"])
    except Exception as exc:
        raise ReadUnavailable("fixed decision requirements cannot be reconstructed") from exc
    if plan.as_dict() != raw or plan.plan_hash != requirements.get("plan_hash"):
        raise ReadUnavailable("fixed decision requirement/configuration drift")
    return plan


class EventCycleWithoutEvents(ReadUnavailable):
    """An event cycle was requested but no target has a usable event review."""


def _built_under_current_config(brief, entity: str) -> bool:
    """True when the brief was planned from the configuration files as they are now."""
    from .planning import current_config_refs

    return current_config_refs("information-brief", entity) <= set(brief.input_refs)


def fundamental_coverage(store, *, targets, at, event_cycle, event_entities=()):
    """Per target, the Fundamental mode the cycle reads (D3-3).

    A usable event review (within its 4-day window, and while the brief it was built
    from is still inside its own window) takes precedence: the Routine
    update runs several times a day on whatever fact changes arrived, so "newer" would
    hide every post-earnings review behind the next minor note. Without one, the usable
    Routine update is read.

    Returns `(modes, uncovered, triggers)`. A routine cycle maps every target; up to
    `MAX_UNCOVERED_FUNDAMENTAL` targets with neither mode usable are stated uncovered (the risk
    review bars new exposure to them), and more than that are kept on Routine and block as missing. An event
    cycle is started by its trigger entities — named by the caller, else every target
    that has a usable event review — which always use their event review; any other
    target with nothing usable is left uncovered and stated, not blocking.
    """
    from ..agents.chief.assemble import fundamental_parent_brief, scan_projection_scopes
    from .planning import FRESHNESS_SECONDS, FUNDAMENTAL_TASKS

    scopes = [ProjectionScope(kind="entity", id=target) for target in targets]
    probe = {TASK_ROLE[task]: {"role": TASK_ROLE[task], "scopes": scopes} for task in FUNDAMENTAL_TASKS}
    task_of = {TASK_ROLE[task]: task for task in FUNDAMENTAL_TASKS}
    usable: dict[str, set[str]] = {}
    for row in scan_projection_scopes(store, at=at, query_plan=probe):
        task = task_of[row["role"]]
        if row["status"] != "fresh" or not row["as_of"]:
            continue
        if (at - datetime.fromisoformat(row["as_of"])).total_seconds() > FRESHNESS_SECONDS[task]:
            continue
        entity = row["scope"].partition(":")[2]
        brief, named = fundamental_parent_brief(store, row, ProjectionScope(kind="entity", id=entity), at=at)
        if named and brief is None:
            continue    # the brief it was built from has expired: the pair no longer validates
        if task == "fundamental-event" and brief is not None and not _built_under_current_config(brief, entity):
            # An event review outlives the daily runs, so a config edit can leave it standing on a brief built
            # under rules that have since changed. Reading it would abort the whole cycle at the lineage check;
            # the name is read through its Routine update instead, which is rebuilt every day.
            log.warning("event review for %s built under superseded config: read through Routine instead", entity)
            continue
        usable.setdefault(entity, set()).add(task)
    chosen = {entity: "fundamental-event" if "fundamental-event" in tasks else "fundamental-routine"
              for entity, tasks in usable.items()}
    triggers = sorted({str(e).upper() for e in event_entities}) if event_cycle else []
    if event_cycle and not triggers:
        triggers = sorted(e for e, task in chosen.items() if task == "fundamental-event")
    modes, uncovered = {}, []
    for target in targets:
        if target in triggers:
            modes[target] = "fundamental-event"
        elif target in chosen:
            modes[target] = chosen[target]
        elif event_cycle:
            uncovered.append(target)
        else:
            modes[target] = "fundamental-routine"
    if not event_cycle:
        # A few names without a usable Routine update (a failed or late run) are stated and barred from new exposure
        # (`risk.checks`), not a reason to refuse the whole book. Past the bound it is an outage and blocks as missing.
        missing = [t for t in targets if t not in chosen]
        if 0 < len(missing) <= MAX_UNCOVERED_FUNDAMENTAL and len(missing) < len(targets):
            for target in missing:
                modes.pop(target, None)
            uncovered = missing
    return modes, uncovered, triggers


def technical_coverage(store, *, entities, at) -> list[str]:
    """The entities with no fresh Technical reading (2026-11-19, user ruling B).

    A reading counts when its projection is `fresh` and its `as_of` is inside the Technical window. A few names
    missing (one symbol's price download failed) are returned and stated uncovered: the cycle runs and the risk
    review rejects every order on them. When every name is missing nothing is returned, so the cycle still blocks
    as missing: that is an outage, not a gap.
    """
    from ..agents.chief.assemble import scan_projection_scopes
    from .planning import FRESHNESS_SECONDS

    scopes = [ProjectionScope(kind="entity", id=entity) for entity in entities]
    role = TASK_ROLE["technical-review"]
    fresh: set[str] = set()
    for row in scan_projection_scopes(store, at=at, query_plan={role: {"role": role, "scopes": scopes}}):
        if row["status"] != "fresh" or not row.get("as_of"):
            continue
        source = datetime.fromisoformat(row["as_of"])
        if source.tzinfo is None or source > at:
            continue
        if (at - source).total_seconds() > FRESHNESS_SECONDS["technical-review"]:
            continue
        fresh.add(row["scope"].partition(":")[2].upper())
    missing = [entity for entity in entities if entity.upper() not in fresh]
    return missing if len(missing) < len(entities) else []


def uncovered_technical(requirements) -> frozenset[str]:
    """The targets a frozen cycle states as having no fresh Technical reading (no orders on them this cycle)."""
    inputs = ((requirements or {}).get("plan") or {}).get("task_inputs") or {}
    return frozenset(str(e).upper() for e in inputs.get("technical_uncovered") or [])


def uncovered_fundamental(requirements) -> frozenset[str]:
    """The targets a frozen cycle states as having no usable Fundamental research (no new exposure allowed)."""
    inputs = ((requirements or {}).get("plan") or {}).get("task_inputs") or {}
    return frozenset(str(e).upper() for e in inputs.get("fundamental_uncovered") or [])


def standalone(state, store=None):
    """The frozen decision requirements for one Chief cycle started outside the Dispatcher.

    With a store, Fundamental is chosen per target (D3-3); without one (fixture
    producers) the cycle's single mode covers every target, as before.
    """
    requested = ["sector-review", "macro-review", "technical-review"]
    task_inputs = None
    event_cycle = state.fundamental_mode == "event"
    if store is None:
        requested.insert(1, "fundamental-event" if event_cycle else "fundamental-routine")
    else:
        from .planning import FUNDAMENTAL_TASKS, _config_dir, _scopes, _targets

        modes, uncovered, triggers = fundamental_coverage(
            store, targets=_targets(_config_dir(None)), at=state.as_of, event_cycle=event_cycle,
            event_entities=getattr(state, "event_entities", ()) or ())
        if event_cycle and not triggers:
            raise EventCycleWithoutEvents("event cycle has no entity with a usable event review")
        requested[1:1] = [task for task in FUNDAMENTAL_TASKS if task in modes.values()]
        task_inputs = {"fundamental_modes": modes, "fundamental_uncovered": uncovered,
                       "event_entities": triggers}
        technical_missing = technical_coverage(
            store, entities=[item.id for item in _scopes("technical-review", ProjectionScope(
                kind="sector", id=state.decision_profile), _config_dir(None))], at=state.as_of)
        if technical_missing:
            log.warning("technical reading missing or stale for %s: stated uncovered, no orders on them",
                        ", ".join(technical_missing))
            task_inputs["technical_uncovered"] = technical_missing
    plan = build_plan(requested_tasks=tuple(requested),
        scope=ProjectionScope(kind="sector", id=state.decision_profile),
        trigger=TriggerContext(kind="manual", trigger_id=state.cycle_id),
        as_of=state.as_of.isoformat(), run_id=state.cycle_id,
        profile_id=state.decision_profile, enter_decision_cycle=True, task_inputs=task_inputs)
    return freeze(plan)


def config_refs_by_scope(plan) -> dict[tuple[str, str, str], set[str]]:
    """The `config:` lineage each plan task requires of the projection it reads, keyed (role, scope kind, scope id)."""
    return {(TASK_ROLE[task.task_id], task.scope.kind, task.scope.id):
            {f"config:{path}@{digest}" for path, digest in task_config_hashes(plan, task.task_id, task.scope).items()}
            for task in plan.tasks}


def query_plan(plan):
    result = {}
    for task in plan.tasks:
        role = TASK_ROLE[task.task_id]
        result.setdefault(role, {"role": role, "scopes": []})["scopes"].append(task.scope)
    return result


def attach(snapshot, requirements, detail):
    """Freeze actual, checked standalone reuse without claiming a Dispatcher run."""
    requirements = dict(requirements)
    plan = restore(requirements)
    if requirements.get("manifest") is None:
        requirements["manifest"] = [{"role": d["role"], "scope_kind": d["scope"].partition(":")[0],
            "scope_id": d["scope"].partition(":")[2], "projection_id": d["projection_id"],
            "content_hash": d["content_hash"]} for d in detail if d["projection_id"]]
    if requirements.get("outcomes") is None:
        requirements["outcomes"] = [{"instance_key": task.instance_key,
            "task_id": task.task_id, "scope": task.scope.model_dump(mode="json"),
            "status": "succeeded" if any(i.agent_role == TASK_ROLE[task.task_id] and
                i.scope_kind == task.scope.kind and i.scope_id == task.scope.id and i.reusable
                for i in snapshot.items) else "missing",
            "projection_refs": [i.projection_id for i in snapshot.items
                if i.agent_role == TASK_ROLE[task.task_id] and i.scope_kind == task.scope.kind and
                i.scope_id == task.scope.id and i.projection_id], "reused": True}
            for task in plan.tasks]
    requirements["requirements_hash"] = _hash({k: v for k, v in requirements.items()
                                               if k != "requirements_hash"})
    snapshot.requirements = requirements
    return requirements


def is_coverage_gap(payload) -> bool:
    """Whether a Routine projection states that the company is uncovered rather than reading it."""
    return ((payload or {}).get("coverage") or {}).get("status") == "uncovered"


def validate_routine_value_contract(payload):
    """A current qualitative update cannot pretend to contain measured KPI values."""
    if payload.get("metric") == "narrative":
        if payload.get("previous_value") is not None or payload.get("new_value") is not None:
            raise ReadUnavailable("qualitative Routine update has no measurable values")
    elif payload.get("new_value") is None:
        raise ReadUnavailable("numeric Routine update requires a measurable value")


def routine_producer_refs(store, row, scope):
    """Resolve the complete terminal Routine bundle through the workflow boundary."""
    import json
    import sqlite3

    try:
        producer = store.conn.execute(
            "SELECT status,run_id,task_id,scope_json,projection_refs_json "
            "FROM agent_runs WHERE agent_run_id=?", (row["agent_run_id"],)).fetchone()
        refs = json.loads(producer[4]) if producer else []
        valid = (producer is not None and producer[0] == "succeeded"
            and producer[1] == row.get("workflow_run_id")
            and producer[2] == "fundamental-routine"
            and json.loads(producer[3]) == scope.model_dump(mode="json")
            and isinstance(refs, list) and refs
            and all(isinstance(ref, str) and ref for ref in refs)
            and len(set(refs)) == len(refs) and row["projection_id"] in refs)
    except (sqlite3.Error, ValueError, TypeError):
        return []
    return refs if valid else []


def validate(store, snapshot_payload, *, at=None):
    """Re-resolve every fixed binding before a model, revision or cycle write."""
    from ..agents.chief.assemble import _envelope_from_row
    from .read_scope import read_projection

    requirements = snapshot_payload.get("requirements") or {}
    plan = restore(requirements)
    validate_read_dependencies(plan, requirements)
    items = snapshot_payload.get("items") or []
    outcome_rows = requirements.get("outcomes") or []
    outcomes = {row["instance_key"]: row for row in outcome_rows}
    if len(outcome_rows) != len(plan.tasks) or set(outcomes) != {task.instance_key for task in plan.tasks}:
        raise ReadUnavailable("selected task dependency closure incomplete")
    references = requirements.get("manifest") or []
    manifest = {}
    for reference in references:
        key = (reference["role"], reference["scope_kind"], reference["scope_id"])
        manifest.setdefault(key, []).append(reference)
    bindings = {(TASK_ROLE[t.task_id], t.scope.kind, t.scope.id) for t in plan.tasks}
    if set(manifest) != bindings:
        raise ReadUnavailable("fixed manifest dependency closure differs")
    ids = [m.get("projection_id") for m in references]
    item_ids = [item.get("projection_id") for item in items]
    if (not all(ids) or len(set(ids)) != len(ids) or len(set(item_ids)) != len(item_ids)
            or len(items) != len(references) or set(item_ids) != set(ids)):
        raise ReadUnavailable("fixed category/scope basis incomplete")
    stamp = at or datetime.now(UTC)
    from .runtime_reads import current_read_context
    context = current_read_context()
    read_cutoff = context.cutoff if context else stamp
    selected = {}
    layer_times: list[tuple[str, datetime]] = []
    for task in plan.tasks:
        outcome = outcomes[task.instance_key]
        if outcome.get("task_id") != task.task_id or outcome.get("scope") != task.scope.model_dump(mode="json"):
            raise ReadUnavailable("selected task outcome scope differs")
        role = TASK_ROLE[task.task_id]
        hits = [item for item in items if item.get("agent_role") == role and
                item.get("scope_kind") == task.scope.kind and item.get("scope_id") == task.scope.id]
        refs = manifest[(role, task.scope.kind, task.scope.id)]
        if (not hits or len(hits) != len(refs) or not all(i.get("reusable") for i in hits)
                or outcome.get("status") != "succeeded"
                or (task.task_id != "fundamental-routine" and len(hits) != 1)):
            raise ReadUnavailable("selected task missing/failed/stale: " + task.instance_key)
        expected_refs = outcome.get("projection_refs") or []
        if (len(set(expected_refs)) != len(expected_refs)
                or set(expected_refs) != {item["projection_id"] for item in hits}):
            raise ReadUnavailable("selected task projection differs from frozen run")
        envelopes = []
        by_id = {item["projection_id"]: item for item in hits}
        reference_by_id = {reference["projection_id"]: reference for reference in refs}
        for projection_id in expected_refs:
            item = by_id[projection_id]
            reference = reference_by_id.get(projection_id) or {}
            if any(reference.get(k) != item.get(k) for k in ("projection_id", "content_hash")):
                raise ReadUnavailable("snapshot differs from fixed manifest")
            row = read_projection(store, consumer="chief", role=role, scope=task.scope, at=read_cutoff,
                                  projection_id=projection_id, content_hash=item["content_hash"])
            if not row:
                raise ReadUnavailable("required decision projection unavailable: " + task.instance_key)
            envelope = _envelope_from_row(row, task.scope)
            if task.task_id == "fundamental-routine":
                validate_routine_value_contract(envelope.payload)
            ok, reason = reuse_decision(envelope, scope=task.scope, at=stamp,
                schema_name=task.output_schema, schema_version="v1")
            from .planning import FRESHNESS_SECONDS

            source_time = datetime.fromisoformat(envelope.as_of)
            if task.task_id == "layer-review":
                # The eight Layers are one review: a Layer whose evidence did not change is reused and keeps
                # its old `as_of`, so freshness is judged on the newest Layer of the set (checked after the loop).
                if source_time.tzinfo is None or source_time > min(stamp, read_cutoff):
                    ok, reason = False, "freshness_unconfirmed"
                else:
                    layer_times.append((task.instance_key, source_time))
            elif (source_time.tzinfo is None or source_time > min(stamp, read_cutoff) or
                    (stamp-source_time).total_seconds() > FRESHNESS_SECONDS[task.task_id]):
                ok, reason = False, "freshness_unconfirmed"
            if not ok:
                raise ReadUnavailable("required decision input invalid: " + task.instance_key + ":" + reason)
            envelopes.append(envelope)
        selected[task.instance_key] = envelopes
    if layer_times:
        from .planning import FRESHNESS_SECONDS

        newest_key, newest = max(layer_times, key=lambda item: item[1])
        if (stamp - newest).total_seconds() > FRESHNESS_SECONDS["layer-review"]:
            raise ReadUnavailable("required decision input invalid: " + newest_key + ":freshness_unconfirmed")
    for task in plan.tasks:
        from .dispatcher import Dispatcher

        parents = {parent: selected[parent] for parent in task.dependencies}
        if any(len(values) != 1 for values in parents.values()):
            raise ReadUnavailable("multi-output analysis dependency has no declared input contract")
        wanted_inputs, wanted_vintages, _ = Dispatcher._task_inputs(
            None, plan, task, {parent: values[0] for parent, values in parents.items()})
        for envelope in selected[task.instance_key]:
            if not set(wanted_inputs) <= set(envelope.input_refs) or not set(wanted_vintages) <= set(envelope.data_vintage_refs):
                raise ReadUnavailable("fixed input/vintage lineage differs: " + task.instance_key)
            for parent, values in parents.items():
                if values[0].projection_id not in envelope.input_refs and not any(
                        values[0].projection_id in ref and values[0].content_hash in ref
                        for ref in envelope.input_refs):
                    raise ReadUnavailable("selected task dependency lineage missing: " + task.instance_key)
    workflow_path = requirements.get("workflow_store_path")
    standalone_routine = any(task.task_id == "fundamental-routine" and
        any(envelope.agent_run_id for envelope in selected[task.instance_key]) for task in plan.tasks)
    if workflow_path or standalone_routine:
        # The overall run may still be awaiting Chief. Analysis attempts are
        # already terminal and independently checked against their durable rows.
        import json
        import sqlite3

        connection = sqlite3.connect("file:" + workflow_path + "?mode=ro", uri=True) if workflow_path else store.conn
        try:
            if workflow_path:
                saved = connection.execute("SELECT plan_hash,status FROM workflow_runs WHERE run_id=?",
                                           (plan.run_id,)).fetchone()
                if not saved or saved[0] != plan.plan_hash or saved[1] not in {"running", "complete"}:
                    raise ReadUnavailable("workflow run incomplete or mismatched")
            for task in plan.tasks:
                if not workflow_path and task.task_id != "fundamental-routine":
                    continue
                envelopes = selected[task.instance_key]
                expected_refs = [envelope.projection_id for envelope in envelopes]
                for envelope in envelopes:
                    attempt = connection.execute("SELECT status,run_id,task_id,task_instance_key,projection_refs_json FROM agent_runs WHERE agent_run_id=?",
                                                 (envelope.agent_run_id,)).fetchone()
                    # The key's last segment is the producing plan's config version; a single-workflow
                    # producer and this decision plan differ there by construction. Config lineage is
                    # already checked per task above, so compare namespace, task and scope only.
                    if (not attempt or tuple(attempt[:3]) != ("succeeded", envelope.workflow_run_id, task.task_id)
                            or attempt[3].rpartition(":")[0] != task.instance_key.rpartition(":")[0]
                            or json.loads(attempt[4]) != expected_refs):
                        raise ReadUnavailable("selected task attempt not terminal or mismatched")
                if workflow_path:
                    current = connection.execute(
                        "SELECT status,projection_refs_json FROM agent_runs WHERE run_id=? "
                        "AND task_instance_key=? ORDER BY attempt_no DESC LIMIT 1",
                        (plan.run_id, task.instance_key)).fetchone()
                    if not current or current[0] != "succeeded" or json.loads(current[1]) != expected_refs:
                        raise ReadUnavailable("current selected task attempt incomplete or mismatched")
        finally:
            if workflow_path:
                connection.close()
    return plan


def validate_chief(store, payload, *, at=None):
    from .runtime_reads import bind_read, business_identity, configured_entities

    plan = restore(payload.get("requirements") or {})
    identity = business_identity("chief", kind="portfolio", scope_id="portfolio",
        entities=configured_entities("portfolio", "portfolio", config_dir=plan.config_root), as_of=plan.as_of,
        explicit=(plan.task_inputs.get("read_scopes") or {}).get("chief:portfolio"))
    with bind_read(identity, as_of=plan.as_of):
        return validate(store, payload, at=at)
