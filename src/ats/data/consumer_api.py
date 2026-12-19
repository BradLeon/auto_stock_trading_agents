"""Target role input contracts. Reads only; no collection or Agent reasoning.

Research reads are point-in-time. Runtime and ledger reads explicitly remain
current-only, never pretending they can reconstruct a historical live quote.
"""

from __future__ import annotations

from ats.workflow.evaluation_clock import now as evaluation_now

from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from ..config import REPO_ROOT
from .contract_validation import EXPECTED_INPUT_MODES, EXPECTED_PRODUCTS

PRODUCT_MODES = EXPECTED_INPUT_MODES


class ConsumerInput(BaseModel):
    schema_version: Literal["target-consumer-input-v1"] = "target-consumer-input-v1"
    contract_version: str
    consumer: str
    product: str
    owner: str
    input_mode: Literal["persistent", "runtime", "internal", "configuration", "authorization"]
    scope: dict = Field(default_factory=dict)
    as_of: datetime
    queried_at: datetime
    source_as_of: list[str] = Field(default_factory=list)
    status: Literal["complete", "partial", "no_coverage", "unavailable", "rejected"]
    completeness: str
    input_refs: list[str] = Field(default_factory=list)
    fallback: str
    gaps: list[str] = Field(default_factory=list)
    payload: Any = None


def input_contract(consumer: str, product: str) -> dict:
    if product not in EXPECTED_PRODUCTS.get(consumer, set()):
        raise PermissionError(f"undeclared_data_input:{consumer}:{product}")
    manifest = yaml.safe_load((REPO_ROOT / "config/data/target_dataflow_coverage.yaml").read_text())
    role = next(row for row in manifest["consumers"] if row["id"] == consumer)
    edge = manifest["data_input_contracts"][product]
    if edge.get("input_mode") != PRODUCT_MODES[product] or edge.get("schema_version") != "target-consumer-input-v1":
        raise ValueError(f"invalid_data_edge_contract:{product}")
    if consumer not in edge["allowed_consumers"]:
        raise PermissionError(f"consumer_not_authorized:{consumer}:{product}")
    return {**edge, "consumer": consumer, "product": product,
            "contract_version": role["contract_version"],
            "fallback": role["fallback"], "legacy": role["legacy"],
            "as_of_semantics": role["vintage"], "completeness_semantics": role["completeness"]}


def _json(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if is_dataclass(value):
        return _json(asdict(value))
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(item) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def assert_research_payload(payload) -> None:
    """Refuse opinion/ledger/runtime envelopes in persistent research packets."""
    if isinstance(payload, dict):
        if payload.get("input_mode") in {"runtime", "internal", "authorization"} or any(
                key in payload for key in ("agent_role", "decision_hash", "approval_id", "cycle_id")):
            raise ValueError("non_research_input_in_persistent_packet")
        for value in payload.values():
            assert_research_payload(value)
    elif isinstance(payload, (list, tuple)):
        for value in payload:
            assert_research_payload(value)


def read_input(consumer: str, product: str, *, scope: dict, as_of: datetime | None = None,
               products=None, store=None, broker=None, audit=None, risk_config=None,
               business_scope=None) -> ConsumerInput:
    """Load one declared edge from its governed API, without hidden refresh.

    Execution dependencies must be supplied explicitly. No broker connection,
    order submission, decision revision, model call or scheduler action occurs.
    """
    contract = input_contract(consumer, product)
    if product == "MARKET_DATA" and (consumer == "trader" or scope.get("kind") == "execution_price"):
        from .execution_prices import assert_price_scope

        assert_price_scope(consumer, scope)  # Authority failures must not degrade into empty data.
    from ..workflow.runtime_reads import current_read_context, guard_input

    guard_input(consumer, scope, as_of=as_of, business_scope=business_scope)
    queried_at = evaluation_now(timezone.utc)
    point = as_of or queried_at
    context = current_read_context()
    if as_of is None and contract["input_mode"] == "persistent" and context is not None:
        point = context.cutoff
    if point.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    payload, refs, stamps, gaps = None, [], [], []
    status = "unavailable"
    mode = contract["input_mode"]
    if mode in {"runtime", "internal", "authorization", "configuration"} and as_of is not None:
        # Do not reinterpret a historical cutoff as today's broker/account state.
        raise ValueError("current_only_input_does_not_support_historical_as_of")
    try:
        if product in {"HIER_DATA", "COMPANY_DATA", "MACRO_DATA", "DOC_DATA"}:
            if products is None:
                from .products import get_platform_data_products
                products = get_platform_data_products(readonly=True)
                owned_products = True
            else:
                owned_products = False
            try:
                if product == "COMPANY_DATA" and scope.get("kind") == "financials":
                    payload = products.company_financial_snapshot(entity=scope["entity"], as_of=point)
                    rows = payload["rows"]
                    refs = [row["observation_id"] for row in rows]
                    stamps = [row["known_at"] for row in rows]
                    status = "complete" if rows else "no_coverage"
                elif product != "DOC_DATA" and scope.get("kind") == "evidence":
                    payload = products.neutral_evidence(entity=scope["entity"], as_of=point,
                                                        limit=scope.get("limit", 500))
                    rows = payload["rows"]
                    refs = [row["fact_id"] for row in rows]
                    stamps = [row["observed_at"] for row in rows]
                    status = "partial" if payload["rejected"] else "complete" if rows else "no_coverage"
                elif product == "DOC_DATA" or scope.get("kind") == "documents":
                    from .products.unstructured import admitted_documents
                    diagnostics = []
                    payload = _json(admitted_documents(
                        entities=scope.get("entities") or ([scope["entity"]] if scope.get("entity") else None),
                        document_types=scope.get("document_types"), as_of=point,
                        repository=products.unstructured, limit=scope.get("limit", 200), diagnostics=diagnostics))
                    refs = [f"{row['document_id']}@{row['version_id']}" for row in payload]
                    refs.extend(row["publication_id"] for row in payload if row.get("publication_id"))
                    stamps = [row["known_at"] or row["fetched_at"] for row in payload]
                    status = ("complete" if payload and all(row["completeness"] == "full" for row in payload)
                              else "partial" if payload else "no_coverage")
                    if diagnostics:
                        status = "partial" if payload else "unavailable"
                        gaps.extend(f"{item['reason']}:{item['document_id']}" for item in diagnostics)
                elif scope.get("kind") == "consensus":
                    payload = products.consensus_snapshot(entity=scope["entity"], as_of=point)
                    status = "complete" if payload["rows"] else "no_coverage"
                    refs = [row["observation_id"] for row in payload["rows"]]
                    stamps = [row["known_at"] for row in payload["rows"]]
                else:
                    payload = products.metric_series(entity=scope["entity"], metric=scope["metric"],
                                                      dataset=scope["dataset"], as_of=point,
                                                      max_age_hours=scope.get("max_age_hours"))
                    rows = payload.get("rows") or []
                    status = "complete" if rows and payload.get("status") == "ok" else "partial" if rows else "no_coverage"
                    refs = [row["observation_id"] for row in rows]
                    stamps = [row["known_at"] for row in rows]
                assert_research_payload(payload)
            finally:
                if owned_products:
                    products.structured.close()
                    products.unstructured.close()
        elif product == "PORTFOLIO_DATA":
            # Account state is the broker's, read at decision time: positions, cash, exposure
            # and margin. The ledger's last performance row is history, never today's book,
            # so there is no stale fallback — no broker, no account state.
            from ..execution.state_api import live_account_state
            if broker is None:
                raise ValueError("broker_required_for_account_state")
            packet = live_account_state(broker)
            payload, status = packet["payload"], packet["status"]
            stamps = [packet["source_as_of"]] if packet["source_as_of"] else []
            refs = [f"broker-portfolio:{packet['source_as_of']}"] if stamps else []
            if packet["reason"]:
                gaps.append(packet["reason"])
        elif product == "HISTORY_DATA" and scope.get("kind") == "daily_nlv":
            # Daily closing NLV series for the 52-week drawdown floor and L4 drawdown (account-allocation-layer D8).
            from ..execution import state_api
            if store is None:
                raise ValueError("internal_store_required")
            as_of_date = scope.get("as_of_date")
            window_days = int(scope.get("window_days", 364))
            account_id = str(scope.get("account_id") or "")
            current_nlv_override = scope.get("current_nlv_override")
            floor_start_date = scope.get("floor_start_date")
            summary = state_api.daily_nlv_summary(
                store, as_of_date=as_of_date, window_days=window_days,
                account_id=account_id, current_nlv_override=current_nlv_override,
                floor_start_date=floor_start_date,
            )
            series = state_api.daily_nlv_series(
                store, account_id=account_id,
                start_date=summary["window_start_date"], end_date=summary["as_of_date"],
                include_missing=False,
            )
            payload = {"summary": summary, "series": series}
            stamp = summary["as_of_date"]
            status = "complete" if summary["current_status"] == "ok" else "partial"
            stamps = [stamp] if stamp else []
            refs = [f"daily-nlv:{account_id or 'default'}:{stamp}"]
            if summary["current_status"] != "ok":
                gaps.append(f"daily_nlv_missing:{stamp}")
        elif product == "HISTORY_DATA" and scope.get("kind") == "performance_history":
            # The NAV series a drawdown is computed over (risk L4), with the ledger's completeness beside it:
            # a degraded ledger is said, never read as complete.
            from ..execution import state_api
            if store is None:
                raise ValueError("internal_store_required")
            comp = state_api.completeness(store)
            payload = {"completeness": comp.model_dump(mode="json"),
                       "records": [r.model_dump(mode="json") for r in
                                   state_api.performance_history(store, limit=int(scope.get("limit", 250)))]}
            stamp = comp.last_reconcile_at
            status = "complete" if comp.status == "complete" else "partial"
            stamps = [stamp] if stamp else []
            refs = [f"internal-history:{stamp}"] if stamp else []
            if comp.status != "complete":
                gaps.append("ledger_degraded:" + comp.model_dump_json())
        elif product == "HISTORY_DATA":
            from ..execution.state_api import get_internal_state
            if store is None:
                raise ValueError("internal_store_required")
            state = get_internal_state(store, symbol=scope.get("entity", ""))
            payload = {"trades": state.trades, "fills": state.fills,
                       "performance": state.performance, "attribution": state.attribution,
                       "approved_not_executed": state.approved_not_executed,
                       "risk_posture": state.risk_posture}
            stamp = state.completeness.last_reconcile_at
            status = "complete" if stamp and state.completeness.status == "complete" else "partial"
            stamps = [stamp] if stamp else []
            if state.completeness.status != "complete":
                status = "partial"
                gaps.append("ledger_degraded:" + state.completeness.model_dump_json())
            refs = [f"internal-snapshot:{product}:{stamp}"] if stamp else []
            if not stamp:
                gaps.append("source_timestamp_or_reconciliation_missing")
        elif product == "MARKET_DATA":
            if scope.get("kind") == "execution_price":
                from .execution_prices import fixed_quotes_active, quote_ref, runtime_quote, validate_quote

                overnight = bool(scope.get("overnight"))
                if overnight and scope["purpose"] != "preapproval_normalization":
                    raise ValueError("historical_close_for_execution_refused")
                # Only a risk review of orders that carry their stored quote may validate it as a reference; a
                # freshly read quote (normalization, execution check) is always validated in full.
                quote = validate_quote(runtime_quote(scope),
                    symbol=scope["entity"], currency=scope["currency"], overnight=overnight,
                    venue=scope.get("venue", "regular"),
                    as_reference=bool(scope.get("reference_quote")) and fixed_quotes_active())
                payload, status = quote, "complete"
                refs = [quote_ref(quote)]
                stamps = [quote.source_as_of.isoformat()]
            elif scope.get("kind") == "options":
                from .runtime.options import fetch_runtime
                result = fetch_runtime(scope["entity"], scope.get("earnings_date"))
                payload, status = result["payload"], result["status"]
                stamps = [result["source_as_of"]] if result["source_as_of"] else []
                if result["reason"]:
                    gaps.append(result["reason"])
            elif scope.get("kind") == "beta":
                # The risk review's beta: the provider's figure, reused for a day across processes. `fetched`
                # says whether this read went to the network, so the caller paces only real calls.
                from .fundamentals import cached_beta
                beta, fetched = cached_beta(scope["entity"])
                payload = {"beta": beta, "fetched": fetched}
                status = "complete" if beta is not None else "no_coverage"
                refs = [f"beta:{scope['entity']}:{beta}"] if beta is not None else []
            else:
                from .runtime.market_data import fetch_close_history_many
                payload = _json(fetch_close_history_many(scope.get("entities") or [scope["entity"]]))
                good = [row for row in payload.values() if row["status"] == "succeeded"
                        and row.get("bar_as_of") and row.get("closes")]
                stamps = [row["bar_as_of"] for row in good if row["bar_as_of"]]
                status = "complete" if good and len(good) == len(payload) else "partial" if good else "unavailable"
        elif product == "RISK_RULES":
            if risk_config is not None:
                payload = _json(risk_config)
            else:
                # The whole ruleset the review enforces: the limits, the survival/state policy, the
                # instrument -> economic-risk mapping, and the active account allocation policy.
                from ..allocation.policy import active_allocation_policy_for_rules
                from ..config import get_config, load_instrument_risk_registry, load_risk_policy
                payload = {"limits": _json(get_config().app.risk), "policy": _json(load_risk_policy()),
                           "instruments": _json(load_instrument_risk_registry())}
                alloc = active_allocation_policy_for_rules(store=store)
                if alloc is not None:
                    payload["allocation_policy"] = _json(alloc["policy"])
                    payload["allocation_policy_version"] = alloc["version_id"]
            refs = ["ruleset:" + sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()]
            status = "complete"
        elif product == "BROKER_STATE" and scope.get("step"):
            # Clerk reads the broker one step at a time, each step with its own timeout and failure
            # (B4): a step that fails is that step's failure, not a partial whole.
            from .runtime.broker import broker_step
            packet = broker_step(broker, scope["step"])
            payload, status = packet["payload"], packet["status"]
            stamps = [packet["source_as_of"]] if packet["source_as_of"] else []
            refs = packet["refs"]
        elif product == "BROKER_STATE":
            from .runtime.broker import broker_state
            payload = broker_state(broker)
            status = payload["status"]
            stamps = [payload["source_as_of"]] if payload["source_as_of"] else []
            refs = [f"broker-snapshot:{payload['source_as_of']}"] if stamps else []
            if payload["reason"]:
                gaps.append(payload["reason"])
        elif product == "DECISION_APPROVAL_CONTEXT":
            if audit is None:
                raise ValueError("decision_audit_required")
            payload = (audit.read_chain(scope["cycle_id"]) if audit.get_cycle(scope["cycle_id"])
                       else {"cycle": None})
            status = "complete" if payload["cycle"] else "no_coverage"
            refs = [scope["cycle_id"]] if payload["cycle"] else []
            stamps = [str(payload["cycle"]["updated_at"])] if payload["cycle"] else []
        elif product == "APPROVED_EXECUTION_AUTHORIZATION":
            from ..execution.authorization import (
                bind_to_active_route,
                build_authorization,
                validate_authorization,
            )
            if audit is None:
                raise ValueError("decision_audit_required")
            auth = bind_to_active_route(build_authorization(audit, scope["cycle_id"]))
            snapshot_as_of = scope.get("snapshot_as_of")
            if isinstance(snapshot_as_of, str):
                snapshot_as_of = datetime.fromisoformat(snapshot_as_of.replace("Z", "+00:00"))
            if snapshot_as_of is not None and snapshot_as_of.tzinfo is None:
                raise ValueError("snapshot_as_of must be timezone-aware")
            reasons = validate_authorization(audit, auth, snapshot_as_of=snapshot_as_of,
                                             now=queried_at)
            if reasons:
                gaps.extend(reasons)
                status = "rejected"
            else:
                payload, status = _json(auth), "complete"
                refs = [auth.decision_hash, auth.review_id, auth.approval_id]
                stamps = [auth.market_as_of, auth.approval_at]
    except Exception as exc:
        # Data read failures never leave a previously assembled payload approved.
        payload, refs, stamps, status = None, [], [], "unavailable"
        gaps.append(f"input_unavailable:{type(exc).__name__}:{exc}")
    if status not in {"complete"} and not gaps:
        gaps.append("missing_or_partial_input")
    from ..workflow.read_scope import record_read

    record_read(consumer, "ats.data.consumer_api.read_input", refs=refs, status=status,
                product=product, source_as_of=stamps, scope=_json(scope), queried_at=queried_at.isoformat(),
                payload_hash=sha256(json.dumps(_json(payload), sort_keys=True).encode()).hexdigest())
    return ConsumerInput(consumer=consumer, product=product, owner=contract["owner"],
                         contract_version=contract["contract_version"], input_mode=mode,
                         scope=_json(scope), as_of=point, queried_at=queried_at,
                         source_as_of=sorted(set(stamps)), status=status,
                         completeness=status, input_refs=refs, fallback=contract["fallback"],
                         gaps=gaps, payload=_json(payload))
