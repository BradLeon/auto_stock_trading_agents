"""Registry-driven, source-native release discovery for structured sources."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import uuid
from typing import Protocol

from ...adapters.structured.registry import build_ingestion, ingest_source, runtime_spec
from ...catalog.structured import StructuredCatalog
from ...core.structured_models import DiscoveryResult, DiscoveryStatus, FetchRequest


class DiscoveringAdapter(Protocol):
    def discover(self, request: FetchRequest) -> DiscoveryResult: ...


def _failure_result(*, source_id: str, dataset_id: str, exc: Exception) -> DiscoveryResult:
    """Keep transport failure distinct from schema/methodology failure."""
    name = type(exc).__name__.casefold()
    status = (DiscoveryStatus.UNREACHABLE if any(token in name for token in
              ("connect", "timeout", "network", "transport", "ssl"))
              else DiscoveryStatus.VALIDATION_FAILED)
    return DiscoveryResult(source_id=source_id, dataset_id=dataset_id, checked_at=_now(),
                           status=status, diagnostics={"error": f"{type(exc).__name__}:{exc}"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _candidate_methodology_by_scope(row: dict) -> dict[str, str]:
    """Read the prior immutable candidate metadata without trusting its status."""
    try:
        candidates = json.loads(row.get("candidate_identities_json") or "[]")
    except (TypeError, ValueError):
        return {}
    return {
        str(item.get("metadata", {}).get("scope")): str(item.get("methodology_fingerprint") or "")
        for item in candidates
        if isinstance(item, dict) and item.get("metadata", {}).get("scope")
        and item.get("methodology_fingerprint")
    }


def _candidate_regime_by_scope(row: dict) -> dict[str, str]:
    try:
        candidates = json.loads(row.get("candidate_identities_json") or "[]")
    except (TypeError, ValueError):
        return {}
    return {
        str(item.get("metadata", {}).get("scope")): str(item.get("metadata", {}).get("methodology_regime") or "")
        for item in candidates
        if isinstance(item, dict) and item.get("metadata", {}).get("scope")
    }


def _approved_regimes(catalog: StructuredCatalog, source_id: str) -> set[str]:
    row = (catalog.raw.get("sources") or {}).get(source_id) or {}
    return {str(item) for item in (row.get("approved_methodology_regimes") or [])}


def _is_due(repository, source_id: str, dataset_id: str, *, force: bool) -> bool:
    if force:
        return True
    # The scheduler calls weekly.  A source checked in the preceding six days is
    # therefore not due unless the operator requests a forced check.
    checks = repository.source_checks(source_id=source_id, dataset_id=dataset_id, limit=1)
    if not checks:
        return True
    last = datetime.fromisoformat(checks[0]["checked_at"])
    return (_now() - last).total_seconds() >= 6 * 24 * 3600


def discover_source(repository, source_id: str, *, catalog: StructuredCatalog | None = None,
                    force: bool = False, dataset_id: str = "") -> dict:
    """Check one governed source and persist the outcome even when nothing is new."""
    catalog = catalog or StructuredCatalog.load()
    adapter, request = build_ingestion(
        source_id, catalog=catalog,
        query_scope={"dataset_id": dataset_id} if dataset_id else None)
    if not _is_due(repository, source_id, request.dataset_id, force=force):
        return {"source_id": source_id, "dataset_id": request.dataset_id, "status": "not_due"}
    if not hasattr(adapter, "discover"):
        result = DiscoveryResult(source_id=source_id, dataset_id=request.dataset_id,
                                 checked_at=_now(), status=DiscoveryStatus.NEW_RELEASE,
                                 diagnostics={"legacy_fetch_only": True})
    else:
        try:
            result = adapter.discover(request)
        except (ConnectionError, TimeoutError) as exc:
            result = _failure_result(source_id=source_id, dataset_id=request.dataset_id, exc=exc)
        except Exception as exc:  # discovery schema errors must be explicit and isolated
            result = _failure_result(source_id=source_id, dataset_id=request.dataset_id, exc=exc)
    previous = repository.source_checks(source_id=source_id, dataset_id=request.dataset_id, limit=1)
    if result.candidates and previous:
        previous_methodology = _candidate_methodology_by_scope(previous[0])
        current_methodology = {
            str(item.metadata.get("scope")): item.methodology_fingerprint
            for item in result.candidates
            if item.metadata.get("scope") and item.methodology_fingerprint
        }
        drift = {
            scope: {"previous": previous_methodology[scope], "current": fingerprint}
            for scope, fingerprint in current_methodology.items()
            if scope in previous_methodology and previous_methodology[scope] != fingerprint
        }
        # A change of methodology regime that the catalog explicitly approves (e.g. Ramp v1 -> v2) is a new
        # measurement, not drift. A fingerprint change inside one regime still blocks.
        previous_regime = _candidate_regime_by_scope(previous[0])
        current_regime = {str(item.metadata.get("scope")): str(item.metadata.get("methodology_regime") or "")
                          for item in result.candidates if item.metadata.get("scope")}
        approved = _approved_regimes(catalog, source_id)
        transitions = {
            scope: {"previous_regime": previous_regime.get(scope, ""), "regime": current_regime.get(scope, "")}
            for scope in drift
            if current_regime.get(scope) in approved
            and current_regime.get(scope) != previous_regime.get(scope, "")
        }
        drift = {scope: value for scope, value in drift.items() if scope not in transitions}
        if transitions:
            result = result.model_copy(update={
                "diagnostics": {**result.diagnostics, "approved_regime_transition": transitions},
            })
        if drift:
            result = result.model_copy(update={
                "status": DiscoveryStatus.METHODOLOGY_DRIFT,
                "diagnostics": {**result.diagnostics, "methodology_drift": drift},
            })
    # A release which was merely discovered is not necessarily ingested. Only
    # suppress it when that immutable identity has completed ingestion.
    if (result.status == DiscoveryStatus.NEW_RELEASE and previous
            and result.latest_upstream_identity
            and result.latest_upstream_identity == previous[0]["latest_ingested_identity"]):
        # Retain the latest candidate metadata even when content is unchanged.
        # It is needed on the next probe to detect a schema/methodology drift;
        # dropping it would make a no_change check blind to a later revision.
        result = result.model_copy(update={"status": DiscoveryStatus.NO_CHANGE})
    repository.save_source_check(
        source_id=source_id, dataset_id=request.dataset_id, status=result.status.value,
        latest_upstream_identity=result.latest_upstream_identity,
        latest_ingested_identity=(previous[0]["latest_ingested_identity"] if previous else ""),
        latest_available_period=result.latest_available_period,
        candidates=[item.model_dump(mode="json") for item in result.candidates],
        request_identity={"adapter": type(adapter).__name__}, diagnostics=result.diagnostics,
        at=result.checked_at)
    transient_payloads = getattr(adapter, "discovered_payloads", {}) or {}
    return {"source_id": source_id, "dataset_id": request.dataset_id,
            "status": result.status.value, "candidates": [item.model_dump(mode="json") for item in result.candidates],
            "latest_upstream_identity": result.latest_upstream_identity,
            "latest_available_period": result.latest_available_period,
            "diagnostics": result.diagnostics,
            # Runtime-only handoff from the probe to ingest_new.  This is not
            # persisted in source_checks or returned in the final CLI packet;
            # the corresponding raw export is retained by the artifact store.
            "_runtime_payloads": transient_payloads}


# Discovery outcomes that mean a source gave nothing usable this time.
FAILED_DISCOVERY_STATUSES = frozenset({
    "unreachable", "validation_failed", "methodology_break", "methodology_drift",
    "export_unreadable", "access_required", "source_conflict"})


def release_check(repository, *, group: str = "", source_ids: list[str] | None = None,
                  ingest_new: bool = False, force: bool = False,
                  dataset_id: str = "", catalog: StructuredCatalog | None = None) -> dict:
    """Run due checks independently; a source failure never blocks another source."""
    catalog = catalog or StructuredCatalog.load()
    rows = catalog.raw.get("sources", {}) or {}
    selected = source_ids or [source_id for source_id, row in rows.items()
                              if (not group or row.get("discovery_group") == group)
                              and (not dataset_id or dataset_id in (row.get("datasets") or []))]
    outcomes: list[dict] = []
    for source_id in selected:
        source_row = rows.get(source_id) or {}
        dataset_jobs = [dataset_id] if dataset_id else list(source_row.get("datasets") or [""])
        for selected_dataset in dataset_jobs:
          try:
            outcome = discover_source(repository, source_id, catalog=catalog, force=force,
                                      dataset_id=selected_dataset)
            runtime_payloads = outcome.pop("_runtime_payloads", {})
            # A partial discovery still has valid candidates for the scopes
            # that parsed successfully.  Ingest those scopes independently;
            # the failed scope remains diagnosed and does not erase its last
            # accepted vintage.
            ingestible = outcome["status"] in {
                DiscoveryStatus.NEW_RELEASE.value, DiscoveryStatus.PARTIAL.value,
            } and bool(outcome.get("candidates"))
            if ingest_new and ingestible:
                identity = outcome.get("latest_upstream_identity", "")
                owner = str(uuid.uuid4())
                if identity and not repository.claim_discovery_candidate(
                        source_id=source_id, candidate_identity=identity, owner_id=owner):
                    outcome.update({"status": "no_change", "diagnostics": {
                        **outcome.get("diagnostics", {}), "candidate_already_claimed": identity}})
                    outcomes.append(outcome)
                    continue
                ingested = ingest_source(repository, source_id, catalog=catalog, force=True,
                                         query_scope={"dataset_id": outcome["dataset_id"],
                                                      "discovery_candidates": outcome["candidates"],
                                                      "payloads": runtime_payloads})
                outcome["ingestion"] = ingested
                if ingested.get("status") in {"succeeded", "no_change", "partial"}:
                    persisted_status = (
                        DiscoveryStatus.PARTIAL.value
                        if outcome["status"] == DiscoveryStatus.PARTIAL.value
                        else ("succeeded" if ingested.get("status") == "succeeded"
                              else ingested["status"])
                    )
                    repository.save_source_check(
                        source_id=source_id, dataset_id=outcome["dataset_id"],
                        status=persisted_status,
                        latest_upstream_identity=outcome.get("latest_upstream_identity", ""),
                        latest_ingested_identity=outcome.get("latest_upstream_identity", ""),
                        latest_available_period=outcome.get("latest_available_period", ""),
                        candidates=outcome.get("candidates", []),
                        request_identity={"adapter": "release_check", "ingest_new": True},
                        diagnostics={"ingestion_run_id": ingested.get("run_id", ""),
                                     "ingestion_status": ingested.get("status", "")},
                    )
            outcomes.append(outcome)
          except Exception as exc:  # registration errors are source-local too
            outcomes.append({"source_id": source_id, "dataset_id": selected_dataset,
                             "status": "validation_failed",
                             "diagnostics": {"error": f"{type(exc).__name__}:{exc}"}})
    failed = [item for item in outcomes if item["status"] in FAILED_DISCOVERY_STATUSES]
    partial = [item for item in outcomes if item["status"] == DiscoveryStatus.PARTIAL.value
               or (item.get("ingestion") or {}).get("status") == "partial"]
    updated = [item for item in outcomes if item["status"] == "new_release"]
    return {"status": "partial" if partial or (failed and len(failed) != len(outcomes))
            else ("validation_failed" if failed else ("succeeded" if updated else "no_change")),
            "sources": outcomes}
