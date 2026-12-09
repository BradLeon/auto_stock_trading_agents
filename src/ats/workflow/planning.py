"""Workflow planning: the task registry, expansion of a request into task instances, and the frozen plan.

`task_registry()` declares every workflow task (its analyst role, dependencies, freshness, retry policy);
`build_plan()` expands one request (tasks + scope + trigger) into stable task instances and freezes the config
and decision-profile hashes it was resolved from.  The Dispatcher executes a plan; this module never runs one.
(Formerly `phase_e.py`, named after the migration phase that introduced it.)
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable

import yaml

from ..agent.task_projection import (PAYLOAD_SCHEMA_BY_ROLE, AgentRole,
                                     ProjectionScope)
from ..config import REPO_ROOT
from .run_contracts import (DECISION_CATEGORY_ROLES, ContractError, RetryPolicy,
                            TaskRegistry, TriggerContext, WorkflowTaskSpec)

TASK_ROLE: dict[str, AgentRole] = {
    "layer-review": "layer_analysis",
    "information-brief": "information_brief",
    "sector-review": "sector_allocation",
    "fundamental-routine": "fundamental_expectation_update",
    "fundamental-event": "fundamental_event_review",
    # event-impact-routing (2026-11-13): a material, non-earnings event for one company. Read ALONGSIDE the
    # earnings-anchored Fundamental view, so it is deliberately not in FUNDAMENTAL_TASKS (the per-target choice).
    "fundamental-material": "fundamental_material_review",
    "macro-review": "macro_review",
    "technical-review": "technical_review",
    # ant-thesis-monitor (2026-12-09): pre-committed exit / reduce / add rules over one held name's thesis. Reads
    # data products only (no other analyst's projection), so it has no dependency and no cross-analyst edge.
    "thesis-monitor": "thesis_monitor",
}
ALLOWED_CROSS_ANALYST_EDGES = {
    ("layer_analysis", "sector_allocation"),
    ("information_brief", "fundamental_expectation_update"),
    ("information_brief", "fundamental_event_review"),
    ("information_brief", "fundamental_material_review"),
}
TASK_POLICIES: dict[str, dict[str, Any]] = {
    "layer-review": {"trigger_modes": ("manual", "schedule", "event"), "resource_group": "llm"},
    "information-brief": {"trigger_modes": ("manual", "schedule", "event"),
                           "resource_group": "information"},
    "sector-review": {"trigger_modes": ("manual", "schedule", "event"), "resource_group": "llm"},
    "fundamental-routine": {"trigger_modes": ("manual", "schedule", "event"),
                             "resource_group": "llm"},
    "fundamental-event": {"trigger_modes": ("manual", "event"), "resource_group": "pead"},
    "fundamental-material": {"trigger_modes": ("manual", "event"), "resource_group": "llm"},
    "macro-review": {"trigger_modes": ("manual", "schedule", "event"),
                      "resource_group": "llm"},
    "technical-review": {"trigger_modes": ("manual", "schedule", "event"),
                         "resource_group": "market-data"},
    "thesis-monitor": {"trigger_modes": ("manual", "schedule", "event"), "resource_group": "llm"},
}
TASK_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "layer-review": (), "information-brief": (),
    "sector-review": ("layer-review",),
    "fundamental-routine": ("information-brief",),
    "fundamental-event": ("information-brief",),
    "fundamental-material": ("information-brief",),
    "macro-review": (), "technical-review": (),
    "thesis-monitor": (),
}
FRESHNESS_SECONDS: dict[str, int] = {
    # Information and Routine reuse while their data vintage is unchanged (user ruling 2026-10-16,
    # ARCHITECTURE §8.2-5): an unchanged document set or financial snapshot is never re-analysed. Routine is
    # capped at 72 hours. Information at 120 hours (user ruling 2026-10-30): a brief must stay usable long
    # enough for the event review built on it to be read through its window (switch-trade D3-3).
    # Layer and Sector are weekly (Saturday) reviews: reuse needs an unchanged data vintage (Layer: the evidence
    # observation set and knowledge-note versions; Sector: cohort financials, consensus, FactSet, last NYSE
    # session and the eight Layer projection ids). 7 days (one weekly cycle) only caps reuse where the vintage
    # cannot see a change, such as the model or the prompt (10.5, 2026-10-17).
    "layer-review": 7 * 86_400, "information-brief": 120 * 3_600,
    "sector-review": 7 * 86_400, "fundamental-routine": 72 * 3_600,
    "fundamental-event": 4 * 86_400, "macro-review": 7 * 86_400,
    "fundamental-material": 14 * 86_400,   # a material review is valid 14 days; a new development re-publishes it
    "technical-review": 24 * 3_600,   # with its market-session vintage: reused within one session (2026-10-16)
    # A same-day rerun reuses the run; the Saturday run and an earnings run on another day always recompute.
    "thesis-monitor": 12 * 3_600,
}
# A model-service outage (connection reset, rate limit) rarely clears in one second. Information fans out one
# task per target, so its retry waits a couple of minutes (2026-11-02: 10-27 and 10-30 failed twice within 1 s).
RETRY_BACKOFF_SECONDS: dict[str, float] = {"information-brief": 120.0}
TIMEOUT_SECONDS: dict[str, int] = {
    # sector-review: the first real run took 21.4 minutes (12 structure-analyst calls alone 13 minutes on DeepSeek,
    # 52 adjudications, one rotation). At the old 1200 s the Dispatcher would cancel the attempt and retry the whole
    # review while the first worker kept calling the model, doubling the requests (10.5, 2026-10-17).
    "layer-review": 900, "information-brief": 900, "sector-review": 3_600,
    "fundamental-routine": 900, "fundamental-event": 1_200, "fundamental-material": 900,
    "macro-review": 900, "technical-review": 600,
    "thesis-monitor": 900,
}


@dataclass(frozen=True)
class TaskInstance:
    task_id: str
    instance_key: str
    scope: ProjectionScope
    dependencies: tuple[str, ...]
    required_for_decision: bool
    output_schema: str
    resource_group: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "instance_key": self.instance_key,
            "scope": self.scope.model_dump(mode="json"),
            "dependencies": list(self.dependencies),
            "required_for_decision": self.required_for_decision,
            "output_schema": self.output_schema,
            "resource_group": self.resource_group,
        }


@dataclass(frozen=True)
class WorkflowPlan:
    run_id: str
    plan_id: str
    registry_version: str
    profile_id: str
    profile_version: str
    profile_hash: str
    source_config_hashes: dict[str, str]
    requested_tasks: tuple[str, ...]
    request_scope: ProjectionScope
    trigger: dict[str, Any]
    task_inputs: dict[str, Any]
    tasks: tuple[TaskInstance, ...]
    edges: tuple[tuple[str, str], ...]
    as_of: str
    enter_decision_cycle: bool
    config_root: str = ""

    @property
    def plan_hash(self) -> str:
        return _hash(self.as_dict())

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "plan_id": self.plan_id,
            "registry_version": self.registry_version,
            "profile_id": self.profile_id,
            "profile_version": self.profile_version,
            "profile_hash": self.profile_hash,
            "source_config_hashes": self.source_config_hashes,
            "config_root": self.config_root,
            "requested_tasks": list(self.requested_tasks),
            "request_scope": self.request_scope.model_dump(mode="json"),
            "trigger": self.trigger,
            "task_inputs": self.task_inputs,
            "tasks": [task.as_dict() for task in self.tasks],
            "edges": [list(edge) for edge in self.edges],
            "as_of": self.as_of,
            "enter_decision_cycle": self.enter_decision_cycle,
        }


def _config_dir(config_dir: str | Path | None = None) -> Path:
    return Path(config_dir or os.environ.get("ATS_CONFIG_DIR", REPO_ROOT / "config"))


def _hash(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


# `pead.yaml` also lists which companies are covered. Adding or removing a name changes what is planned (which tasks
# exist), not how any existing company is analysed, so the roster is left out of the file's lineage hash: a roster edit
# must not make every research output look like it was built from different rules.
ROSTER_KEYS = ("targets", "observe")


# `risk.yaml` mixes two kinds of content. Layer and sector review read only the layer ceilings and the allocation ->
# utilization table; the account limits, instrument registry, option-survival and directive settings drive the risk
# gate, never a layer or sector analysis. Hashing the whole file made every limit edit look like new input to all eight
# layer reviews and the sector review, so the next Chief cycle refused until nine LLM runs were repeated
# (2026-11-06: raising the single-name limit did exactly that). The lineage hash covers just the sections they read.
RISK_LINEAGE_KEYS = ("sector_layer_caps", "layer_groups", "layer_utilization")

# Before this tiering the recorded lineage was the digest of the whole file. A section set that was verified identical
# to the one behind a recorded whole-file digest keeps answering with that digest, so projections built then stay valid
# without being rebuilt. Key = hash of the sections now; value = the whole-file digest recorded earlier. Verified
# 2026-11-06 against the committed file at a1c1d80 (sections byte-for-byte equal as data). Add nothing here without
# that check; it is a statement that the analysis inputs did not change, not a way to silence a mismatch.
RISK_LEGACY_DIGESTS = {
    "abf2fc6d67ba1c8c3c678cbb707132030fc002a7767edbc83478fe2a7ccecca8":
        "d44e615e3ef994a1ab7c0dbc38aea27579f479eb11d2c1a52f66208a00ecbb4d",
}


# Every other YAML config is hashed by its parsed content, not its bytes. A comment-only edit is not new input: on
# 2026-11-12 one comment line in sectors/ai_hardware.yaml (Ramp v2, c0c5ce1) made all eight Layer reviews and the
# sector review look built from different rules, and that evening's chief-daily refused to assemble its context.
# Exception: config/pead/<SYMBOL>.yaml keeps the byte hash — its comments are data (the curated signal-chain notes
# such as "HBM 主供" are read back off the raw file by the evidence observer).
#
# Same rule as RISK_LEGACY_DIGESTS: a content hash verified equal to the content behind a recorded byte digest answers
# with that digest, so projections already built stay valid. Key = content hash now; value = byte digest recorded.
# Verified 2026-11-13 (parsed YAML equal as data):
#   sectors/ai_hardware.yaml — current file vs c0c5ce1^ (438828…, the digest the 11-07/11-12 Layer reviews recorded);
#   technical.yaml, macro.yaml — current file vs itself (the digest the newest projections recorded).
# Add nothing here without that check; it states the analysis inputs did not change, it does not silence a mismatch.
CONFIG_LEGACY_DIGESTS = {
    "a79d51d94177a406c001d7653d33d37fb705291751b5ac7395e57e84c80b4b67":   # sectors/ai_hardware.yaml
        "438828883b7b708941f1596840032b848b7685738e05d2d60826edb5674e32c6",
    "e16c1689698e5a8638b56ec93bd511cb77ed9ad136e4c0edc8671498c09b5c51":   # technical.yaml
        "565e32e14d8a70b4815304eb8fd720e33d6bab14b554c1fff6e232e54248c5e8",
    "11110de3eb1c84466f1965554e8d7783ab19b51e68d7c888ccd98d5d618fc4a5":   # macro.yaml
        "360596556e12ea1c77c03e824be2ae8ae21f76594d4dd88d834c246f94803ab8",
}


def _effective_sector_doc(doc: dict) -> dict:
    """The sector config as `load_sector_config` will see it: `kind: risk` claims only while the layer switch is on.

    event-impact-routing adds risk claims to the sector YAML before they go live. Hashing the file as written would
    make every Layer review and the sector review look built from different rules the moment the claim is committed
    (the 2026-11-12 failure again), although nothing they read changed. Lineage follows what is loaded.
    """
    from ..config import risk_claims_enabled

    if risk_claims_enabled() or not isinstance(doc.get("layers"), list):
        return doc
    out = dict(doc)
    out["layers"] = [{**layer, "claims": [c for c in layer.get("claims") or [] if c.get("kind") != "risk"]}
                     if isinstance(layer, dict) and "claims" in layer else layer
                     for layer in doc.get("layers") or []]
    return out


def _file_hash(path: Path) -> str:
    if path.name == "risk.yaml":
        try:
            doc = _load_yaml(path)
        except Exception:  # noqa: BLE001 - an unreadable file is hashed as it is, and fails where it is read
            doc = None
        if isinstance(doc, dict):
            sections = _hash({k: doc[k] for k in RISK_LINEAGE_KEYS if k in doc})
            return RISK_LEGACY_DIGESTS.get(sections, sections)
    if path.name == "pead.yaml" and path.parent.name != "pead":
        try:
            doc = _load_yaml(path)
        except Exception:  # noqa: BLE001 - an unreadable file is hashed as it is, and fails where it is read
            doc = None
        if isinstance(doc, dict):
            return _hash({k: v for k, v in doc.items() if k not in ROSTER_KEYS})
    if path.suffix in {".yaml", ".yml"} and path.parent.name != "pead":
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - an unreadable file is hashed as it is, and fails where it is read
            doc = None
        if doc is not None:
            if path.parent.name == "sectors" and isinstance(doc, dict):
                doc = _effective_sector_doc(doc)
            content = _hash(doc)
            return CONFIG_LEGACY_DIGESTS.get(content, content)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def current_config_refs(task_id: str, entity: str, config_dir: str | Path | None = None) -> set[str]:
    """The `config:` lineage references a projection of `task_id` for one entity would record if it were built now."""
    root = _config_dir(config_dir)
    ordered = task_registry().resolve_order((task_id,))
    return {f"config:config/{path}@{_file_hash(root / path)}"
            for path in _config_paths(ordered, "", [entity]) if (root / path).exists()}


def task_registry() -> TaskRegistry:
    specs = []
    for task_id, role in TASK_ROLE.items():
        policy = TASK_POLICIES[task_id]
        schema = PAYLOAD_SCHEMA_BY_ROLE[role]
        specs.append(WorkflowTaskSpec(
            task_id=task_id, agent_role=role, depends_on=TASK_DEPENDENCIES[task_id],
            trigger_modes=policy["trigger_modes"], input_contract="frozen scope + admitted data",
            output_schema=schema.role_schema_name(),
            freshness_seconds=FRESHNESS_SECONDS[task_id],
            timeout_seconds=TIMEOUT_SECONDS[task_id], resource_group=policy["resource_group"],
            retry=RetryPolicy(max_attempts=2, backoff_seconds=RETRY_BACKOFF_SECONDS.get(task_id, 1.0),
                              retry_on=("timeout", "transient")),
            required_for_decision=True))
    registry = TaskRegistry(specs)
    validate_task_registry(registry)
    return registry


def validate_task_registry(registry: TaskRegistry) -> None:
    registry.validate()
    for task_id in registry.task_ids():
        spec = registry.spec(task_id)
        expected_role = TASK_ROLE.get(task_id)
        if expected_role is None or spec.agent_role != expected_role:
            raise ContractError(f"task {task_id!r} has an unexpected analyst role")
        if spec.output_schema != PAYLOAD_SCHEMA_BY_ROLE[expected_role].role_schema_name():
            raise ContractError(f"task {task_id!r} has an unresolved output schema")
        if not spec.trigger_modes or set(spec.trigger_modes) - {"manual", "schedule", "event"}:
            raise ContractError(f"task {task_id!r} has an invalid trigger policy")
        if spec.resource_group not in {"llm", "information", "pead", "market-data"}:
            raise ContractError(f"task {task_id!r} has an unknown resource group")
        for dependency in spec.depends_on:
            parent_role = registry.spec(dependency).agent_role
            edge = (parent_role, spec.agent_role)
            if parent_role != spec.agent_role and edge not in ALLOWED_CROSS_ANALYST_EDGES:
                raise ContractError(f"unauthorized cross-analyst dependency: {dependency} -> {task_id}")


def _load_yaml(path: Path) -> dict[str, Any]:
    value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(value, dict):
        raise ContractError(f"expected a YAML mapping in {path}")
    return value


def _targets(config_dir: Path) -> list[str]:
    pead = _load_yaml(config_dir / "pead.yaml")
    targets = [str(item).upper() for item in pead.get("targets", [])]
    if not targets:
        raise ContractError("config/pead.yaml has no PEAD targets for the frozen scope")
    return list(dict.fromkeys(targets))


def _chain_observe(config_dir: Path) -> list[str]:
    """Observe-list names that sit in a chain layer, for light briefs (event-impact-routing 2.4).

    Empty unless the event-component switch is on: a light brief exists only to carry rated event components, so
    with the switch off nothing changes. A name counts when it is a layer member or a declared witness of a layer
    claim (ORCL, INTC and NBIS speak to chain claims without being members).
    """
    try:
        switch = _load_yaml(config_dir / "workflow" / "event_impact.yaml")
    except Exception:  # noqa: BLE001 - no switch file = switched off
        return []
    if not bool((switch.get("components") or {}).get("enabled", False)):
        return []
    pead = _load_yaml(config_dir / "pead.yaml")
    observe = [str(item).upper() for item in pead.get("observe", [])]
    members: set[str] = set()
    for path in sorted((config_dir / "sectors").glob("*.yaml")):
        for layer in _load_yaml(path).get("layers", []):
            members |= {str(t.get("symbol", "")).upper() for t in layer.get("tickers", [])}
            for claim in layer.get("claims") or []:
                members |= {str(w.get("entity", "")).upper() for w in claim.get("witnesses") or []}
                for concept in claim.get("concepts") or []:
                    members |= {str(e).upper() for e in concept.get("expect_from") or []}
    targets = set(_targets(config_dir))
    return [symbol for symbol in dict.fromkeys(observe) if symbol in members and symbol not in targets]


FUNDAMENTAL_TASKS = ("fundamental-routine", "fundamental-event")

# A routine cycle may leave this many targets without a usable Fundamental (stated, and barred from new exposure by the
# risk review) rather than refuse to run. More than this is a research outage, not a gap, and still blocks the cycle.
MAX_UNCOVERED_FUNDAMENTAL = 4


def _technical_uncovered(task_inputs: dict[str, Any] | None) -> set[str]:
    """Entities a decision plan states as having no fresh Technical reading (2026-11-19, user ruling B).

    One symbol's price download failing must not stop the whole book: the name is left out of the plan's
    Technical tasks, stated in the snapshot, and the risk review rejects every order on it this cycle.
    """
    return {str(e).upper() for e in (task_inputs or {}).get("technical_uncovered") or []}


def _check_technical_coverage(uncovered: set[str], scopes: list[ProjectionScope]) -> None:
    entities = {item.id.upper() for item in scopes}
    if uncovered - entities:
        raise ContractError("technical_uncovered names entities outside the Technical scope: "
                            + ", ".join(sorted(uncovered - entities)))
    if entities and uncovered >= entities:
        raise ContractError("every Technical entity is uncovered: an outage blocks as missing, not a gap")


def _fundamental_modes(task_inputs: dict[str, Any] | None) -> dict[str, str] | None:
    """Per-entity Fundamental mode frozen into a decision plan, or None (one mode for all)."""
    raw = (task_inputs or {}).get("fundamental_modes")
    if raw is None:
        return None
    if not isinstance(raw, dict) or not raw or set(raw.values()) - set(FUNDAMENTAL_TASKS):
        raise ContractError("fundamental_modes must map entities to a Fundamental task")
    return {str(entity).upper(): task for entity, task in raw.items()}


def _check_fundamental_coverage(modes: dict[str, str], task_inputs: dict[str, Any],
                                targets: list[str]) -> None:
    """Every target is covered by exactly one mode, or stated uncovered (an event cycle; a routine cycle up to a bound)."""
    uncovered = {str(e).upper() for e in task_inputs.get("fundamental_uncovered") or []}
    events = {str(e).upper() for e in task_inputs.get("event_entities") or []}
    if set(modes) & uncovered or set(modes) | uncovered != set(targets):
        raise ContractError("every target needs exactly one Fundamental mode or an uncovered mark")
    if uncovered and not events and len(uncovered) > MAX_UNCOVERED_FUNDAMENTAL:
        raise ContractError(f"a routine cycle may leave at most {MAX_UNCOVERED_FUNDAMENTAL} targets' Fundamental "
                            "uncovered")
    if any(modes.get(entity) != "fundamental-event" for entity in events):
        raise ContractError("an event cycle's trigger entities must use their event review")


def _scopes(task_id: str, requested_scope: ProjectionScope, config_dir: Path) -> list[ProjectionScope]:
    if task_id == "layer-review":
        if requested_scope.kind == "layer":
            return [requested_scope]
        if requested_scope.kind != "sector":
            raise ContractError("layer-review requires a layer or sector scope")
        sector_cfg = _load_yaml(config_dir / "sectors" / f"{requested_scope.id}.yaml")
        layers = [str(layer["key"]) for layer in sector_cfg.get("layers", [])
                  if layer.get("key")]
        if not layers:
            raise ContractError(f"sector {requested_scope.id!r} has no configured layers")
        return [ProjectionScope(kind="layer", id=layer) for layer in layers]
    if task_id in {"information-brief", "fundamental-routine", "fundamental-event",
                   "fundamental-material", "technical-review"}:
        symbols = ([requested_scope.id.upper()] if requested_scope.kind == "entity"
                   else _targets(config_dir))
        if (task_id == "information-brief" and requested_scope.kind == "portfolio"
                and requested_scope.id == "pead-targets"):
            # The daily brief run also covers chain-layer observe names when event components are on (light briefs:
            # no Fundamental follows them, and decision plans resolve briefs from the sector scope, not from here).
            symbols = [*symbols, *_chain_observe(config_dir)]
        if not symbols:
            raise ContractError(f"{task_id} has an empty entity scope")
        return [ProjectionScope(kind="entity", id=symbol) for symbol in symbols]
    if task_id == "thesis-monitor":
        if requested_scope.kind == "entity":
            symbols = [requested_scope.id.upper()]
            if not (config_dir / "thesis" / f"{symbols[0]}.yaml").exists():
                raise ContractError(f"thesis-monitor has no config for {symbols[0]} (config/thesis/)")
        else:
            folder = config_dir / "thesis"
            symbols = sorted(p.stem.upper() for p in folder.glob("*.yaml")) if folder.is_dir() else []
        if not symbols:
            raise ContractError("thesis-monitor has an empty entity scope")
        return [ProjectionScope(kind="entity", id=symbol) for symbol in symbols]
    if task_id == "sector-review":
        if requested_scope.kind != "sector":
            raise ContractError("sector-review requires a sector scope")
        return [requested_scope]
    if task_id == "macro-review":
        return [ProjectionScope(kind="portfolio")]
    if task_id in {"clerk-daily", "chief-daily"}:
        return [requested_scope]            # trade-path workflows run once for the whole book
    raise ContractError(f"no scope resolver is registered for {task_id!r}")


def _config_scope_id(scope: ProjectionScope, task_inputs: dict[str, Any] | None) -> str:
    """The id that names a Layer / Sector task's config file: the sector, never a layer key.

    A layer-scoped request names its sector in `task_inputs` (as `_layer_adapter` reads it). Using the layer key
    made `sectors/<layer>.yaml` — a file that does not exist — so single-layer reviews recorded no sector config:
    the Sector review rejected them as `input_refs_changed` and recomputed the same Layers (11-27: seven of them),
    and the Chief cannot read them as built from the current config (chief-daily 11-28 fix).
    """
    if scope.kind != "layer":
        return scope.id
    inputs = task_inputs or {}
    by_scope = inputs.get("by_scope")
    scoped = by_scope.get(scope.key) if isinstance(by_scope, dict) else None
    if isinstance(scoped, dict):
        scoped = scoped.get("layer-review", scoped)
    for source in (scoped, inputs.get("layer-review")):      # the Dispatcher's precedence (`_task_inputs`)
        if isinstance(source, dict) and source.get("sector"):
            # Spelled as a sector scope spells it, so both plans record the same path.
            return ProjectionScope(kind="sector", id=source["sector"]).id
    return ""


def _config_paths(task_ids: Iterable[str], scope_id: str,
                  brief_entities: Iterable[str]) -> set[str]:
    """Config files (relative to config/) that these tasks read."""
    task_ids = set(task_ids)
    paths: set[str] = set()
    if task_ids & {"layer-review", "sector-review"}:
        paths |= {f"sectors/{scope_id}.yaml", "risk.yaml"}
    if task_ids & {"information-brief", "fundamental-routine", "fundamental-event",
                   "fundamental-material", "technical-review"}:
        paths.add("pead.yaml")
    if "technical-review" in task_ids:
        paths.add("technical.yaml")
    if "macro-review" in task_ids:
        paths.add("macro.yaml")
    if "thesis-monitor" in task_ids:          # its rules and the lockup windows it reads from risk.yaml
        import os

        root = Path(os.environ.get("ATS_CONFIG_DIR", REPO_ROOT / "config"))
        paths |= {"risk.yaml", *(f"thesis/{p.name}" for p in sorted((root / "thesis").glob("*.yaml")))}
    if "information-brief" in task_ids:
        paths |= {f"pead/{entity.upper()}.yaml" for entity in brief_entities}
    # event-impact-routing: the event config joins a task's lineage only once the switch that makes the task read
    # it is on. While every switch is off nothing reads it, and adding it would make every existing brief and Layer
    # review look built from different rules (the chief-daily failure of 2026-11-12).
    switches = _event_impact_switches()
    if switches.get("components") and "information-brief" in task_ids:
        paths.add("workflow/event_impact.yaml")
    if switches.get("layer") and task_ids & {"layer-review", "sector-review"}:
        paths.add("workflow/event_impact.yaml")
    return paths


def _event_impact_switches() -> dict[str, bool]:
    import os

    root = Path(os.environ.get("ATS_CONFIG_DIR", REPO_ROOT / "config"))
    try:
        doc = _load_yaml(root / "workflow" / "event_impact.yaml") or {}
    except Exception:  # noqa: BLE001 - an unreadable file switches nothing on
        return {}
    return {name: bool((doc.get(name) or {}).get("enabled", False)) for name in ("components", "layer", "routing")}


def task_config_hashes(plan: WorkflowPlan, task_id: str,
                       scope: ProjectionScope | None = None) -> dict[str, str]:
    """The plan's frozen config hashes that one task and its declared upstream read.

    A projection records the configs of the task that produced it, not of every task
    that happened to share its plan: a Technical result is not stale because macro.yaml
    changed. Lineage and reuse compare this per-task set, so a projection from a
    single-workflow run stays reusable inside a multi-workflow (decision) plan. An
    entity-scoped task reads only its own entity's config: a GOOG brief from a GOOG
    event run is the same input as a GOOG brief inside a whole-sector plan.
    """
    if not plan.source_config_hashes:
        return {}
    ordered = task_registry().resolve_order((task_id,))
    entities = ([scope.id] if scope is not None and scope.kind == "entity"
                else [t.scope.id for t in plan.tasks if t.task_id == "information-brief"])
    sector = _config_scope_id(plan.request_scope, plan.task_inputs)
    wanted = {f"config/{path}" for path in _config_paths(ordered, sector, entities)}
    return {path: digest for path, digest in plan.source_config_hashes.items() if path in wanted}


def build_plan(*, requested_tasks: Iterable[str], scope: ProjectionScope,
               trigger: TriggerContext, as_of: str, run_id: str,
               profile_id: str = "", enter_decision_cycle: bool = False,
               config_dir: str | Path | None = None,
               namespace: str = "dispatcher",
               task_inputs: dict[str, Any] | None = None) -> WorkflowPlan:
    """Expand a request to stable task instances and freeze all resolver inputs."""
    registry = task_registry()
    trigger.validate_for_use()
    requested = tuple(dict.fromkeys(requested_tasks))
    if not requested:
        raise ContractError("a workflow request must name at least one task")
    for task_id in requested:
        if not registry.has(task_id):
            raise ContractError(f"unregistered Phase E task: {task_id}")
        if not registry.allowed_for(task_id, trigger):
            raise ContractError(f"task {task_id!r} does not accept {trigger.kind!r} triggers")
    ordered_task_ids = registry.resolve_order(requested)
    for task_id in ordered_task_ids:
        if not registry.allowed_for(task_id, trigger):
            raise ContractError(f"dependency {task_id!r} does not accept {trigger.kind!r} triggers")

    root = _config_dir(config_dir)
    modes = _fundamental_modes(task_inputs)
    technical_uncovered = _technical_uncovered(task_inputs)
    if technical_uncovered and "technical-review" in ordered_task_ids:
        _check_technical_coverage(technical_uncovered, _scopes("technical-review", scope, _config_dir(config_dir)))
    if modes is not None:
        # A mode no target uses has no instance in this plan.
        ordered_task_ids = [task_id for task_id in ordered_task_ids
                            if task_id not in FUNDAMENTAL_TASKS or task_id in modes.values()]
    profile: dict[str, Any] = {}
    profile_version = ""
    profile_hash = ""
    source_hashes: dict[str, str] = {}
    if profile_id:
        profiles_doc = _load_yaml(root / "workflow" / "decision_profiles.yaml")
        profile = profiles_doc.get("profiles", {}).get(profile_id, {})
        if not profile:
            raise ContractError(f"unknown decision profile {profile_id!r}")
        profile_version = str(profile.get("version", ""))
        profile_hash = _hash(profile)
        for rel_path in profile.get("source_configs", {}).values():
            source_rel = Path(rel_path)
            if source_rel.parts and source_rel.parts[0] == "config":
                source_rel = Path(*source_rel.parts[1:])
            source = (root / source_rel).resolve()
            if not source.exists():
                raise ContractError(f"profile source config is missing: {rel_path}")
            source_hashes[rel_path] = _file_hash(source)
    elif enter_decision_cycle:
        raise ContractError("decision-cycle requests require a versioned decision profile")

    expected_scope = profile.get("scope", {}) if profile else {}
    if expected_scope and (expected_scope.get("kind") != scope.kind
                           or str(expected_scope.get("id", "")).casefold()
                           != scope.id.casefold()):
        raise ContractError(
            f"scope {scope.key!r} does not match profile {profile_id!r} scope")

    brief_entities = ([target.id for target in _scopes("information-brief", scope, root)]
                      if "information-brief" in ordered_task_ids else [])
    source_paths = _config_paths(ordered_task_ids, _config_scope_id(scope, task_inputs), brief_entities)
    for rel_path in sorted(source_paths):
        if rel_path in source_hashes:
            continue
        source = root / rel_path
        if source.exists():
            source_hashes[f"config/{rel_path}"] = _file_hash(source)

    instances_by_task: dict[str, list[TaskInstance]] = {}
    all_instances: list[TaskInstance] = []
    edges: list[tuple[str, str]] = []
    config_version_hash = _hash({"profile": profile_hash, "sources": source_hashes})
    for task_id in ordered_task_ids:
        spec = registry.spec(task_id)
        task_instances: list[TaskInstance] = []
        for item_scope in _scopes(task_id, scope, root):
            if modes is not None and task_id in FUNDAMENTAL_TASKS and modes.get(item_scope.id) != task_id:
                continue
            if task_id == "technical-review" and item_scope.id.upper() in technical_uncovered:
                continue
            key = f"{namespace}:{task_id}:{item_scope.key}:{config_version_hash[:12]}"
            dependencies: list[str] = []
            for parent in spec.depends_on:
                matching = [candidate for candidate in instances_by_task.get(parent, [])
                            if (task_id == "sector-review"
                                or candidate.scope.key == item_scope.key)]
                if not matching:
                    raise ContractError(
                        f"scope resolver created no {parent} dependency for "
                        f"{task_id}:{item_scope.key}")
                dependencies.extend(candidate.instance_key for candidate in matching)
            instance = TaskInstance(
                task_id=task_id, instance_key=key, scope=item_scope,
                dependencies=tuple(dependencies), required_for_decision=spec.required_for_decision,
                output_schema=spec.output_schema, resource_group=spec.resource_group)
            task_instances.append(instance)
            all_instances.append(instance)
            edges.extend((dependency, key) for dependency in dependencies)
        instances_by_task[task_id] = task_instances

    if enter_decision_cycle:
        required_categories = set(profile.get("required_categories", []))
        if required_categories != set(DECISION_CATEGORY_ROLES):
            raise ContractError(
                f"profile {profile_id!r} does not declare the full required decision category set")
        planned_roles = {registry.spec(task_id).agent_role for task_id in ordered_task_ids}
        missing_categories = [category for category, roles in DECISION_CATEGORY_ROLES.items()
                              if not (roles & planned_roles)]
        if missing_categories:
            raise ContractError(
                "decision-cycle request is incomplete; missing categories: "
                + ", ".join(missing_categories))
        if modes is None:
            fundamental_modes = planned_roles & {
                "fundamental_expectation_update", "fundamental_event_review"}
            if len(fundamental_modes) != 1:
                raise ContractError("a decision profile must select exactly one Fundamental mode")
        else:
            _check_fundamental_coverage(modes, task_inputs or {}, _targets(root))

    trigger_json = trigger.model_dump(mode="json")
    # Delivery time is audit metadata, not part of a stable schedule/event plan.
    # Persisting a fresh requested_at on replay would otherwise change plan_hash
    # for the same trigger key after a crash/restart.
    trigger_json.pop("requested_at", None)
    inputs_json = dict(task_inputs or {})
    content = {
        "run_id": run_id, "requested": requested, "profile": profile_hash,
        "source_hashes": source_hashes, "tasks": [item.as_dict() for item in all_instances],
        "edges": edges, "as_of": as_of, "trigger": trigger_json,
        "scope": scope.model_dump(mode="json"), "task_inputs": inputs_json,
    }
    return WorkflowPlan(
        run_id=run_id, plan_id=_hash(content)[:32], registry_version="phase-e-v1",
        profile_id=profile_id, profile_version=profile_version, profile_hash=profile_hash,
        source_config_hashes=source_hashes, requested_tasks=requested,
        request_scope=scope, trigger=trigger_json, task_inputs=inputs_json,
        tasks=tuple(all_instances), edges=tuple(edges), as_of=as_of,
        enter_decision_cycle=enter_decision_cycle, config_root=str(root.resolve()))


__all__ = ["ALLOWED_CROSS_ANALYST_EDGES", "FUNDAMENTAL_TASKS", "TASK_ROLE", "TaskInstance", "WorkflowPlan",
           "build_plan", "task_config_hashes", "current_config_refs", "task_registry", "validate_task_registry"]
