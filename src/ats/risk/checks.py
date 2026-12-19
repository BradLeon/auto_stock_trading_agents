"""Pre-trade risk gate.

Phase B (design D6/D7/D15): risk reviews a WHOLE revision and returns a
structured verdict — it never rewrites a proposal. Any cap the proposal
exceeds becomes a violation plus an `allowed_boundary` the Chief can use to
draft the next revision. The old clipping-shaped adapter `pre_trade()` is retired
(switch-trade r5 task 7.5); `review_revision()` is the only entry.

The evaluation unit is the entire revision: orders are projected sequentially
onto a working copy, so cross-order rules (industry-layer totals, correlation
clusters, portfolio state) judge the MERGED consequence — two orders that are
each individually inside a layer cap cannot sneak past in combination.
"""

from __future__ import annotations

from ..schemas.decision import (
    TradeDecision,
    UnknownActionError,
    is_increasing_action,
    normalize_action,
)
from ..schemas.instruments import normalize_symbol
from ..schemas.portfolio import PortfolioSnapshot
from ..schemas.risk import (DecisionRiskReview, OrderRiskVerdict,
                            AllowedBoundary, ReviewBasis, RiskDirective,
                            RiskReview, RiskViolation)
from . import assess as risk_assess
from . import marginal


# --------------------------------------------------------------------------- #
# Input binding (Phase D tasks 6.2/6.4)
# --------------------------------------------------------------------------- #
# The deterministic review consumes EXACTLY four kinds of input: the proposals,
# the portfolio snapshot, the market snapshot (event data), and the ruleset
# package. Macro opinions are not among them — a review citing macro views is
# not this function's output.
REVIEW_INPUT_KINDS: tuple[str, ...] = (
    "orders", "portfolio_snapshot", "market_snapshot", "ruleset")


def ruleset_version() -> str:
    """Content hash of the ruleset the review enforces (risk config + policy).

    Shared by the risk review and the chief's audit rows so a review's basis
    and the row recorded against it can never name different rulesets.
    """
    import hashlib

    from . import inputs

    ruleset = inputs.rules()
    body = ruleset.limits.model_dump_json() + "\n" + ruleset.policy.model_dump_json()
    # The instrument registry is part of what a verdict depends on (layer attribution, proxy beta and
    # cluster: ant-decision-integration D5), so a change to it is a new ruleset. Hashed only when it
    # declares something: an empty registry keeps the digest every earlier review recorded.
    if ruleset.instruments.instruments:
        body += "\n" + ruleset.instruments.model_dump_json()
    if ruleset.allocation is not None:
        body += "\n" + ruleset.allocation_version + "\n" + ruleset.allocation.canonical_json()
    return "risk-" + hashlib.sha1(body.encode()).hexdigest()[:12]


def portfolio_snapshot_id(portfolio: PortfolioSnapshot) -> str:
    """The snapshot identifier a review binds to (same spelling as the chief's)."""
    return f"pf:{portfolio.as_of.isoformat()}"


def usable_for_release(review: DecisionRiskReview) -> tuple[bool, str]:
    """Is this review usable to release an order? (6.4)

    All three bindings — portfolio snapshot id, market as-of, ruleset version —
    must be present, and the verdict must be approved. Any missing binding
    means the review cannot be traced to the world it judged: refuse, never
    fill gaps in.
    """
    if review.verdict != "approved":
        return False, "verdict_not_approved"
    basis = review.basis
    if basis is None:
        return False, "no_basis_recorded"
    missing = basis.missing_bindings()
    if missing:
        return False, "basis_incomplete: " + ", ".join(missing)
    return True, "ok"


# --------------------------------------------------------------------------- #
# Baseline (pre-revision) state
# --------------------------------------------------------------------------- #
def _baseline(portfolio: PortfolioSnapshot, *, sector: str,
              event_data: dict[str, dict] | None,
              review: RiskReview | None) -> tuple[PortfolioSnapshot, RiskReview, str]:
    """The pre-revision portfolio/review/state, computed without mutating inputs."""
    current_pf = portfolio.model_copy(deep=True)
    supplied_state = _supplied_state(review)
    if review is None or not review.economic_exposures:
        risk_assess.enrich_beta(current_pf)
        risk_assess.enrich_options(current_pf)
        current_review = risk_assess.assess(
            current_pf, sector=sector, event_data=event_data)
        if supplied_state in ("REPAIR_ONLY", "DATA_INVALID", "EMERGENCY"):
            current_review = current_review.model_copy(
                update={"directive": _override_directive(current_review,
                                                         supplied_state)})
    else:
        current_review = review
    return current_pf, current_review, _supplied_state(current_review)


# --------------------------------------------------------------------------- #
# Boundaries (reverse suggestions — the order is never rewritten)
# --------------------------------------------------------------------------- #
def _order_cap_boundary(rc, decision: TradeDecision) -> float | None:
    """Max notional the single-order cap accepts, or None when not binding."""
    return rc.max_single_order_usd


#: D4/D6 (overnight-session-scheduling): an overnight or extended-hours order may not exceed this many times the top-of-book amount on
#: the side it takes (the ask for a buy, the bid for a sale).
OVERNIGHT_BOOK_MULTIPLE = 5


def _overnight_book_boundary(decision: TradeDecision) -> float | None:
    """Max notional the overnight book supports, from the quote the order was normalized on; None off that venue.

    Returns 0.0 when the quote carries no book size: the depth cannot be judged, so nothing may pass it."""
    from ..schemas.decision import action_direction

    basis = decision.execution_basis or {}
    if basis.get("venue") not in ("overnight", "extended"):
        return None
    quote = basis.get("quote") or {}
    side = ("ask_size", "ask") if action_direction(decision.action) > 0 else ("bid_size", "bid")
    size, price = quote.get(side[0]), quote.get(side[1])
    if not size or not price or size <= 0 or price <= 0:
        return 0.0
    return float(size) * float(price) * OVERNIGHT_BOOK_MULTIPLE


def _event_notional_boundary(decision: TradeDecision, portfolio: PortfolioSnapshot,
                             rc, event_data: dict[str, dict]) -> float | None:
    """Max notional the event-loss budget accepts for an increasing order."""
    if decision.notional_usd is None:
        return None
    from . import inputs

    meta = inputs.rules().instruments.resolve(decision.symbol)
    em = (event_data.get(decision.symbol, {}).get("expected_move_pct")
          or event_data.get(meta.risk_symbol, {}).get("expected_move_pct"))
    # An action outside the vocabulary must fail the check, not fall through as
    # "nothing to clip" — that is how an unknown action would reach the broker.
    if not em or not is_increasing_action(decision.action,
                                          where="risk._event_notional_boundary") \
            or not portfolio.net_liquidation:
        return None
    return (rc.max_event_loss_pct * 100.0 / (em * meta.exposure_multiplier)
            * portfolio.net_liquidation)


# --------------------------------------------------------------------------- #
# Event windows (ant-decision-integration D4)
# --------------------------------------------------------------------------- #
def active_lockups(policy, registry, day) -> dict[str, list]:
    """{economic entity: [lock-up windows covering `day`]} from the ruleset."""
    out: dict[str, list] = {}
    for symbol, windows in (policy.event_windows or {}).items():
        hits = [w for w in windows.lockups if w.covers(day)]
        if hits:
            out.setdefault(registry.resolve(symbol).economic_entity, []).extend(hits)
    return out


def _entity_weight(review: RiskReview, entity: str) -> float:
    return next((e.net_delta_weight for e in review.economic_exposures if e.economic_entity == entity), 0.0)


# --------------------------------------------------------------------------- #
# The read-only revision review (§5.2/§5.3, design D6/D7/D15)
# --------------------------------------------------------------------------- #
def review_revision(
    orders: list[TradeDecision], portfolio: PortfolioSnapshot | None, *,
    sector: str = "ai_hardware", event_data: dict[str, dict] | None = None,
    review: RiskReview | None = None, apply_caps: bool = True,
    llm_comment: str | None = None,
    cycle_id: str = "",
    uncovered_fundamental: frozenset[str] | set[str] = frozenset(),
    uncovered_technical: frozenset[str] | set[str] = frozenset(),
) -> DecisionRiskReview:
    """Review one revision without modifying it. Deterministic fields decide.

    Returns per-order verdicts, structured violations (each with the boundary
    a revised proposal may use), the allowed boundary, and risk metrics
    before/after the merged consequence. Narrative text (`llm_comment`) is
    recorded verbatim and can never flip the verdict (§5.2 第 4 条).
    """
    from . import inputs

    notes: list[str] = []
    violations: list[RiskViolation] = []
    order_verdicts: list[OrderRiskVerdict] = []
    per_symbol_max: dict[str, float] = {}

    def _reject(symbol: str, action: str, reasons: list[str],
                max_allowed: float | None = None) -> None:
        order_verdicts.append(OrderRiskVerdict(
            symbol=symbol, action=action, verdict="rejected", reasons=reasons,
            max_allowed_notional=max_allowed))
        for reason in reasons:
            notes.append(f"BLOCK {symbol}: {reason}")

    if portfolio is None:
        # Fail closed: without a portfolio the post-trade state cannot be
        # derived, and "cannot judge" must reject, not skip (§5.3 不可判定).
        for d in orders:
            _reject(d.symbol, str(d.action), ["无组合快照，无法判定交易后风险"])
        violations.append(RiskViolation(
            rule_id="no_portfolio", severity="hard",
            detail="无组合快照 — 无法推导交易后仓位，整条修订驳回"))
        notes.append("STATE FAIL-CLOSED: 无组合快照，修订整体驳回")
        return DecisionRiskReview(
            verdict="rejected", order_verdicts=order_verdicts,
            violations=violations,
            allowed_boundary=AllowedBoundary(), notes=notes,
            basis=ReviewBasis(portfolio_snapshot_id="", market_as_of="",
                              ruleset_version=ruleset_version()))

    ruleset = inputs.rules()
    rc, policy = ruleset.limits, ruleset.policy
    event_data = event_data or {}
    working_pf, working_review, effective_state = _baseline(
        portfolio, sector=sector, event_data=event_data, review=review)
    if effective_state in ("REPAIR_ONLY", "DATA_INVALID", "EMERGENCY"):
        notes.append(
            f"STATE {effective_state}: de-risk/repair-only，"
            "订单必须净改善且不得恶化其他风险指标")

    def _metrics(r: RiskReview) -> dict[str, float]:
        return {k: round(v, 9) for k, v in
                marginal.risk_utilizations(r, rc, policy).items()}

    before_metrics = _metrics(working_review)
    quote_stamps = []
    lockups = active_lockups(policy, ruleset.instruments, risk_assess.review_day())
    alloc_state = None
    if getattr(ruleset, "allocation", None) is not None and working_pf.net_liquidation > 0:
        from . import allocation_guard

        alloc_state = allocation_guard.recompute_allocation_state(
            working_pf, ruleset, as_of_date=risk_assess.review_day().isoformat()
        )

    for decision in orders:
        sym = decision.symbol
        action = str(decision.action)
        if decision.execution_basis:
            from ..data.execution_prices import price_request, read_price, quote_ref

            try:
                with price_request("risk", orders, cycle_id=cycle_id or portfolio_snapshot_id(portfolio),
                                   purpose="preapproval_normalization", currency=portfolio.base_currency):
                    # The quote stored on the revision, reviewed again (e.g. at approval): its binding is checked
                    # (hash below), not how long ago it was taken; the execution check reads a fresh one.
                    q = read_price("risk", decision, as_reference=True, overnight=bool(
                        decision.execution_basis.get("defer_to_regular_session")),
                        venue=decision.execution_basis.get("venue", "regular"))
                if quote_ref(q) != decision.execution_basis.get("quote_ref"):
                    raise ValueError("review_quote_hash_mismatch")
                quote_stamps.append(q.source_as_of)
            except (ValueError, PermissionError, RuntimeError) as exc:
                violations.append(RiskViolation(rule_id="execution_price_invalid", entity=sym,
                                                detail=str(exc), severity="hard"))
                _reject(sym, action, [f"governed_reference_price_unavailable:{exc}"])
                continue
        # An action outside the vocabulary must be blocked, never read as "no
        # risk to check" — that reading is how an unknown action reaches the broker.
        try:
            normalize_action(decision.action, where="risk.review_revision")
        except UnknownActionError as exc:
            violations.append(RiskViolation(
                rule_id="action_vocabulary", entity=sym, actual=str(decision.action),
                detail=str(exc)))
            _reject(sym, action, [str(exc)])
            continue

        # A name the cycle states as having no fresh Technical reading gets no order at all this cycle, in either
        # direction (2026-11-19, user ruling B): the cycle ran without it rather than stopping the whole book.
        if sym.upper() in uncovered_technical:
            violations.append(RiskViolation(
                rule_id="technical_uncovered", entity=sym, severity="hard",
                detail="本轮该标的技术面读数缺失或过期，本轮不对它出任何订单"))
            _reject(sym, action, ["technical_uncovered: 技术面缺失，本轮该标的不出单"])
            continue

        # A name the cycle states as having no current Fundamental research may be held or reduced, never opened or
        # added to: the research that would justify new exposure is not there (it is not read as "no opinion").
        if sym.upper() in uncovered_fundamental and is_increasing_action(decision.action):
            violations.append(RiskViolation(
                rule_id="fundamental_uncovered", entity=sym, severity="hard",
                detail="本轮该标的没有新近基本面研究，只允许持有或减仓，不得新开或加仓"))
            _reject(sym, action, ["fundamental_uncovered: 无新近基本面研究，只允许持有或减仓"])
            continue

        # A buy of the locked name itself is refused here, before any cap: a cap boundary would only invite a
        # smaller buy the window refuses anyway. Indirect additions (options, wrappers) are caught on the
        # merged consequence below.
        direct = lockups.get(ruleset.instruments.resolve(sym).economic_entity)
        if direct and is_increasing_action(decision.action):
            entity = ruleset.instruments.resolve(sym).economic_entity
            for w in direct:
                violations.append(RiskViolation(
                    rule_id="lockup_window", entity=entity, severity="hard",
                    detail=f"{entity} 解禁窗口 {w.start} 至 {w.end}（解禁日 {w.date}）：窗口内不得增加该标的敞口"))
            _reject(sym, action, [f"lockup_window: {entity} 解禁窗口 {w.start} 至 {w.end}，不得增加敞口"
                                  for w in direct])
            continue

        # Cap boundaries: report, never rewrite. The binding rule is whichever
        # boundary is tighter.
        if decision.notional_usd is None and decision.qty:
            # qty-only orders (manual entries): price them off the limit or the
            # market so the whole-revision review can project the post-trade
            # position instead of blocking them as underivable.
            px = decision.limit_price
            if not px:
                from ..data.execution_prices import price_request, read_price, directional_price

                try:
                    with price_request("risk", orders, cycle_id=portfolio_snapshot_id(portfolio),
                                       purpose="preapproval_normalization",
                                       currency=portfolio.base_currency):
                        px = directional_price(read_price("risk", decision), decision.action)
                except (ValueError, PermissionError, RuntimeError) as exc:
                    violations.append(RiskViolation(rule_id="execution_price_invalid", entity=sym,
                                                    detail=str(exc), severity="hard"))
                    _reject(sym, action, [f"governed_reference_price_unavailable:{exc}"])
                    continue
            if px:
                decision = decision.model_copy(
                    update={"notional_usd": abs(decision.qty) * float(px)})
        cap = _order_cap_boundary(rc, decision) if apply_caps else None
        event_cap = _event_notional_boundary(decision, working_pf, rc, event_data)
        # D4: on the overnight venue the single-order cap is also bounded by the book; same boundary path.
        book_cap = _overnight_book_boundary(decision) if apply_caps else None
        binding = [c for c in (cap, event_cap, book_cap) if c is not None]
        max_allowed = min(binding) if binding else None
        if (max_allowed is not None and decision.notional_usd is not None
                and decision.notional_usd > max_allowed):
            inf = float("inf")
            if event_cap is not None and event_cap <= min(cap if cap is not None else inf,
                                                          book_cap if book_cap is not None else inf):
                rule_id, limit = "max_event_loss_pct", event_cap
            elif book_cap is not None and book_cap < (cap if cap is not None else inf):
                rule_id, limit = "overnight_book_depth", book_cap
            else:
                rule_id, limit = "max_single_order_usd", cap
            violations.append(RiskViolation(
                rule_id=rule_id, entity=sym, limit=round(limit, 2),
                actual=decision.notional_usd, severity="hard",
                detail=f"提案 ${decision.notional_usd:,.0f} 超出可接受上限 ${limit:,.0f}（反向建议，未裁剪）"))
            if max_allowed not in per_symbol_max or max_allowed < per_symbol_max[sym]:
                per_symbol_max[sym] = max_allowed
            _reject(sym, action,
                    [f"{rule_id}: ${decision.notional_usd:,.0f} → 可接受上限 ${max_allowed:,.0f}"],
                    max_allowed=max_allowed)
            continue

        post_pf = marginal.project_trade(working_pf, decision)
        if post_pf.model_dump() == working_pf.model_dump():
            violations.append(RiskViolation(
                rule_id="underivable_post_trade", entity=sym, severity="hard",
                detail="无法从订单字段推导交易后仓位"))
            _reject(sym, action, ["无法从订单字段推导交易后仓位"])
            continue
        risk_assess.enrich_beta(post_pf)
        risk_assess.enrich_options(post_pf)
        post_review = risk_assess.assess(
            post_pf, sector=sector, event_data=event_data)
        # A lock-up window refuses any order that leaves the entity's NET economic exposure higher than
        # before: shares, calls, sold puts and leveraged wrappers mapped to it alike. Reducing is untouched.
        locked = [(entity, w) for entity, windows in lockups.items() for w in windows
                  if _entity_weight(post_review, entity) > _entity_weight(working_review, entity) + 1e-9]
        if locked:
            for entity, w in locked:
                violations.append(RiskViolation(
                    rule_id="lockup_window", entity=entity, severity="hard",
                    actual=f"{_entity_weight(working_review, entity):.2%}→{_entity_weight(post_review, entity):.2%}",
                    detail=f"{entity} 解禁窗口 {w.start} 至 {w.end}（解禁日 {w.date}）：窗口内不得增加该标的敞口"))
            _reject(sym, action, [f"lockup_window: {e} 解禁窗口 {w.start} 至 {w.end}，不得增加敞口"
                                  for e, w in locked])
            continue
        # Account allocation layer hard rule (enforce mode) / hypothetical advisory (shadow mode).
        # Independently computed from Risk's own snapshot & ruleset; never reads allocation plan projection.
        if alloc_state is not None:
            from . import allocation_guard

            alloc_res = allocation_guard.evaluate_order_against_allocation(
                alloc_state,
                working_pf,
                post_pf,
                decision,
                ruleset.instruments,
                risk_free_rate=float(getattr(rc, "option_risk_free_rate", 0.045) or 0.045),
            )
            for s_note in alloc_res["shadow_notes"]:
                notes.append(f"SHADOW {sym}: {s_note}")
            if alloc_res["hard_violations"]:
                reasons = []
                min_allowed: float | None = None
                for hv in alloc_res["hard_violations"]:
                    violations.append(RiskViolation(
                        rule_id=hv["rule_id"], entity=sym,
                        limit=hv["limit"], actual=hv["actual"],
                        severity="hard", detail=hv["detail"],
                    ))
                    reasons.append(f"{hv['rule_id']}: {hv['detail']}")
                    ma = hv.get("max_allowed_notional")
                    if ma is not None:
                        min_allowed = ma if min_allowed is None else min(min_allowed, ma)
                if min_allowed is not None:
                    per_symbol_max[sym] = (
                        min(per_symbol_max[sym], min_allowed) if sym in per_symbol_max else min_allowed
                    )
                _reject(sym, action, reasons, max_allowed=min_allowed)
                continue
        verdict = marginal.compare(sym, working_review, post_review, rc, policy)
        if not verdict.allowed:
            violation_count_before = len(violations)
            for delta in verdict.deltas:
                if delta.new_breach:
                    violations.append(RiskViolation(
                        rule_id=f"new_breach:{delta.metric}", entity=sym,
                        limit=1.0, actual=round(delta.after_utilization, 6),
                        severity="hard",
                        detail=f"合并后果产生新破限: {delta.metric} "
                               f"{delta.before_utilization:.2f}→{delta.after_utilization:.2f}"))
                    if delta.metric.startswith("layer:"):
                        bound = _layer_increment_boundary(
                            delta.metric.removeprefix("layer:"), post_review,
                            decision)
                        if bound is not None:
                            per_symbol_max[sym] = (
                                min(per_symbol_max.get(sym, bound), bound))
                elif effective_state in ("REPAIR_ONLY", "DATA_INVALID", "EMERGENCY") \
                        and delta.worsened:
                    violations.append(RiskViolation(
                        rule_id="state_blocks_increase", entity=sym,
                        limit=delta.before_utilization,
                        actual=round(delta.after_utilization, 6), severity="hard",
                        detail=f"修复态不得恶化: {delta.metric}"))
            # String-form breaches that the utilization diff cannot see
            # (correlation clusters, group caps): any layer newly breached by
            # the merged consequence is a structured violation.
            pre_layers = {b.layer for b in working_review.breaches}
            for b in post_review.breaches:
                if b.layer in pre_layers:
                    continue
                violations.append(RiskViolation(
                    rule_id=f"breach:{b.layer}", entity=sym,
                    limit=b.limit, actual=b.actual, severity="hard",
                    detail=f"合并后果触发 {b.layer}: {b.actual} vs {b.limit} → {b.action}"))
                if b.layer.startswith("L3-相关簇") and post_review.clusters:
                    bound = _cluster_increment_boundary(
                        post_review, decision, rc)
                    if bound is not None:
                        per_symbol_max[sym] = (
                            min(per_symbol_max.get(sym, bound), bound))
            if len(violations) == violation_count_before:
                # Rejected by the marginal policy without a metric delta (e.g.
                # "repair mode must improve a breached metric") — still a hard
                # violation: a rejection with no record would look like a pass.
                violations.append(RiskViolation(
                    rule_id="marginal_policy", entity=sym, severity="hard",
                    detail="; ".join(verdict.reasons)))
            _reject(sym, action, list(verdict.reasons),
                    max_allowed=per_symbol_max.get(sym))
            continue
        notes.append(f"ALLOW {sym}: marginal={verdict.classification}")
        order_verdicts.append(OrderRiskVerdict(
            symbol=sym, action=action, verdict="approved"))
        # Only approved orders advance the working state: the merged
        # consequence is what would actually execute.
        working_pf = post_pf
        working_review = post_review

    if llm_comment:
        # Recorded as an observable exception; it never changes the verdict.
        notes.append(f"LLM_COMMENT (记录，不改变判定): {llm_comment}")

    blocked = sorted({ov.action for ov in order_verdicts
                      if ov.verdict == "rejected"})
    max_additional = min(per_symbol_max.values()) if per_symbol_max else None
    after_metrics = (_metrics(working_review) if order_verdicts
                     else dict(before_metrics))
    return DecisionRiskReview(
        verdict="rejected" if violations else "approved",
        order_verdicts=order_verdicts, violations=violations,
        allowed_boundary=AllowedBoundary(
            max_additional_notional=round(max_additional, 2)
            if max_additional is not None else None,
            blocked_actions=blocked,
            per_symbol_max_notional={k: round(v, 2)
                                     for k, v in per_symbol_max.items()}),
        before_metrics=before_metrics, after_metrics=after_metrics,
        pre_state=effective_state,
        post_state=_supplied_state(working_review) if order_verdicts else effective_state,
        notes=notes, llm_comment=llm_comment or "",
        basis=ReviewBasis(
            portfolio_snapshot_id=portfolio_snapshot_id(portfolio),
            market_as_of=(min(quote_stamps).isoformat() if quote_stamps else
                          working_review.as_of.isoformat()),
            ruleset_version=ruleset_version()))


def _supplied_state(review: RiskReview | None) -> str:
    if review is None:
        return "NORMAL"
    if review.directive:
        return review.directive.state
    return "EMERGENCY" if review.risk_state == "derisk" else "NORMAL"


def _override_directive(review: RiskReview, state: str) -> RiskDirective:
    base = review.directive or RiskDirective()
    return base.model_copy(update={
        "state": state,
        "can_increase_risk": False,
        "allowed_actions": ["reduce", "hedge_if_verified_improving"],
    })


def _layer_increment_boundary(layer_key: str, post_review: RiskReview,
                              decision: TradeDecision) -> float | None:
    """Max notional this order could have while keeping the layer under its cap.

    An instrument split across layers (risk.yaml `layer_split`) adds only its fraction to this layer, so the
    notional that fills the remaining room is that room divided by the fraction."""
    layer = next((l for l in post_review.chain_layers if l.key == layer_key), None)
    if layer is None or layer.cap is None or not post_review.net_liquidation \
            or not layer.cap:
        return None
    row = next((sl for sl in post_review.symbol_layers
                if sl.symbol == decision.symbol and sl.sec_type != "OPT"), None)
    fraction = (row.split.get(layer_key, 0.0) if row and row.split else 1.0) or 1.0
    order_weight = (decision.notional_usd or 0.0) / post_review.net_liquidation * fraction
    pre_weight = layer.weight - order_weight
    return max((layer.cap - pre_weight) / fraction * post_review.net_liquidation, 0.0)


def _cluster_increment_boundary(post_review: RiskReview, decision: TradeDecision,
                                rc) -> float | None:
    """Max notional this order could have while keeping the top cluster under cap."""
    if not post_review.clusters or not post_review.net_liquidation:
        return None
    top = post_review.clusters[0]
    order_weight = (decision.notional_usd or 0.0) / post_review.net_liquidation
    pre_weight = top.weight - order_weight
    return max((rc.cluster_weight_cap - pre_weight) * post_review.net_liquidation, 0.0)
