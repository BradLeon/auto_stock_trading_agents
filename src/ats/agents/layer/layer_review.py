"""Layer analyst — one chain layer at a time: WHAT STATE it is in, and WHO within it.

The weekly review answered "is this layer hot" (`boom_score` + bullish/neutral/bearish),
which carries no position meaning. Phase D re-scoped this role: the layer analyst judges
the layer's STATE (`layer_status`) from common-claim evidence and ranks names WITHIN the
layer — it no longer produces an allocation call. 「这一层该给多少钱」 belongs to the
sector analyst, who consumes the LayerAnalysis projection this module publishes.

    common claims   -> 这一层处于什么状态   (the status verdict)
    relative claims -> 层内谁在被验证      (per-name rationale; the factor path is
                                             the structure analyst's, not ours)

Deliberately NOT in the context (see design D16): macro. The Chief already consumes the
macro review's sector tilts, so weighing rates here would count one judgement twice —
and when a layer verdict worsens, nobody could tell whether the industry or the macro
moved. Those two call for opposite actions (trim this layer vs trim total exposure).

A failed layer publishes NOTHING — no projection, no carried-forward old verdict dressed
up as this round's judgement. The sector analyst treats the missing projection as a gap
and degrades conservatively (Phase D: `agent/layer-analyst` 失败不降级).
"""

from __future__ import annotations

from ats.workflow.evaluation_clock import now as evaluation_now

import logging
from ...workflow.schedule_runtime import scheduled_cli
from datetime import datetime, timezone

from ...schemas.sector import (CandidateClaim, LAYER_STATUSES, LayerNameCall,
                               LayerVerdict, SectorConfig)
from ..base import run_structured
from ..sector.outputs import LayerVerdictView

log = logging.getLogger("ats.agents.layer.layer_review")

# Status when we have nothing to go on. Not a neutral read of the industry — a refusal
# to guess; `confidence` carries that, and the phrasing in the report must say which of
# the two "nothing to go on" cases it was (no claims vs. claims that said nothing).
BLIND_STATUS = "steady"
BLIND_CONFIDENCE_CAP = 0.3

# 中文标签仅用于报告渲染；枚举本身保持英文，与 LayerAnalysisPayload 一致。
STATUS_CN = {"expanding": "扩张", "steady": "平稳", "contracting": "收缩",
             "unclear": "不明"}


def _now() -> datetime:
    return evaluation_now(timezone.utc)


def build_context(cfg: SectorConfig, layer, *, basket=None, prior: LayerVerdict | None = None,
                  snapshot_block: str = "", assessments=None, event_block: str = "") -> str:
    """Assemble ONE layer's context. Never includes another layer's material, and never
    includes macro."""
    from ...data.products import sector_inputs as industry

    from ..sector import assemble

    parts = [
        f"# {layer.label}  [layer key = {layer.key}]",
        f"本层要回答的问题：{layer.question}" if layer.question else "",
        # event-impact-routing: right after the question, ahead of the long evidence blocks. Appended at the end,
        # the 2026-11-16 replay's L5 run read none of it (export bill: neither a risk-claim state nor a shock).
        event_block,
    ]

    common_block, relative_block = assemble.layer_evidence_blocks(
        cfg, layer, assessments)
    if not layer.claims:
        # A config gap, not an evidence gap. Saying "证据不足" here would file the
        # missing claims under "the industry was quiet this quarter" — and then nobody
        # ever goes looking for them.
        parts.append(
            "## ⚠️ 本层无命题\n"
            "本层的 claims 列表是空的——这是**配置缺口**，不是本季没人发声。\n"
            "结论只能来自快照与判据笔记，且必须在 rationale 里显式写明「本层无命题」，"
            "**不要写成「证据缺失」**。状态判断取 steady、confidence ≤0.3。")
    else:
        parts.append(common_block or (
            "## 共同需求议题（common）\n"
            "本层有命题，但本期**没有一条产出结论**——这是**证据缺口**（本季没人发声），"
            "与「本层无命题」不同。状态判断取 steady、confidence ≤0.3，并说明是证据缺失。"))
        if relative_block:
            parts.append(relative_block)
        if getattr(layer, "reading_ledger", ""):
            from ...data.products.l1_reading_ledger import ledger_block

            parts.append(ledger_block(layer.reading_ledger))

    notes = list(dict.fromkeys(layer.structure_notes.values()))
    if notes:
        kb = industry.fetch_named(notes)
        if kb:
            # Criteria BEFORE the readings, mirroring assemble/structure: the notes say
            # HOW to weigh a reading, the ledger says what this quarter's reading WAS,
            # and the later block is the one still in view as the model writes.
            parts.append("## 判据知识库（年度级——说的是**怎么判断**，不是**谁排第几**）\n"
                         + industry.as_context(kb))

    if snapshot_block:
        parts.append(snapshot_block)
    if basket is not None:
        parts.append(_basket_block(layer, basket))

    if prior is not None:
        trig = "\n".join(f"  - {t}" for t in prior.reversal_triggers) or "  （上次没写触发条件）"
        prior_status = prior.layer_status or "steady"
        parts.append(
            f"## 上一轮本层结论（{prior.as_of:%Y-%m-%d}）\n"
            f"状态：{STATUS_CN.get(prior_status, prior_status)}"
            f"（confidence {prior.confidence:.2f}）· "
            f"周期：{prior.cycle_position or '—'}\n"
            f"当时写下的反转触发条件——**本次必须逐条说明是否已被触发**：\n{trig}")

    return "\n\n".join(p for p in parts if p)


def _basket_block(layer, basket) -> str:
    if getattr(layer, "name_ranking", "financial") == "evidence_readings":
        # 12-08: this layer's members have no comparable financials; their relative strength is the cross-section
        # claim's per-name readings (in the claim evidence above), and the sector allocation ranks by those.
        return ("## 截面排名\n本层**不用财务截面排名**（成员缺可比财务：新上市未出财报、未上市、或财务混合多项业务）。"
                "层内相对强弱以截面命题的逐家读数为准（见命题证据）；给个股判断时引用那些读数，不要引用财务名次。")
    if not basket.rows or not basket.cross_section_applicable:
        names = "、".join(r.symbol for r in basket.rows)
        return ("## 截面排名\n"
                "⚠️ **本层截面不适用**：可比样本少于两个，z 分全为 0，名次只是配置顺序的"
                "副产品，不是发现。**只出层内相对排序，不要据名次做取舍。**"
                + (f"\n本层样本：{names}。" if names else ""))
    subgrouped = any(r.subgroup for r in basket.rows)
    head = ["## 截面排名（量化因子"
            + ("＋结构因子混合" if basket.structural else "，未跑结构层") + "）",
            "> z 分在**整层**计算。" + (
                "本层分了 subgroup —— 跨组的名次先后可能只是两组的因子分布不同"
                "（增速/毛利率量级本就不一样），不得仅凭名次断言跨组优劣。"
                if subgrouped else
                "本层未分 subgroup —— 若某票的 note 写明它定价机制不同，"
                "按那条 note 说明它的可比性限制。"),
            "",
            "| 代码 | 子层 | 排名 | 复合分 | 技术久期 | 护城河/定价权 | 结构分析师理由 |",
            "|---|---|---|---|---|---|---|"]
    for r in sorted(basket.rows, key=lambda x: x.rank):
        def n(v):
            return f"{v:+.1f}" if v is not None else "—"
        flag = "" if r.data_ok else " ⚠️数据缺失"
        head.append(f"| {r.symbol}{flag} | {r.subgroup or '—'} | {r.rank} | "
                    f"{r.composite:+.2f} | {n(r.tech_tenor)} | "
                    f"{n(r.moat_pricing)} | {(r.rationale or '—')[:80]} |")
    return "\n".join(head)


@scheduled_cli("layer-review", kind="layer", argument=lambda args: args["layer"].key,
               restore=lambda result: (LayerVerdict.model_validate(result[0]) if result[0] else None, result[1]))
def run(cfg: SectorConfig, layer, *, basket=None, prior: LayerVerdict | None = None,
        snapshot_block: str = "", use_llm: bool = True,
        assessments=None, store=None, workflow_run_id: str = "",
        input_refs=None, data_vintage_refs=None) -> tuple[LayerVerdict | None, bool]:
    """Assess ONE layer. Returns (verdict, ok).

    `ok=False` means the call failed: the verdict is `None`, NOTHING is persisted and
    NO projection is published — a failed layer is a registered gap, never last round's
    conclusion wearing this round's timestamp, and one bad layer must not stop the
    others.

    `assessments` lets the caller pass the claim verdicts it already computed, so the
    report and the prompt render the SAME engine output — running it twice would re-read
    the ledger and could disagree with itself. When `store` is given, a successful
    verdict is published as a `layer_analysis` projection (idempotent by content).
    """
    has_claims = bool(layer.claims)

    if not use_llm:
        log.info("layer %s: no-llm run — no status judgement produced", layer.key)
        return None, False

    if assessments is None and has_claims:
        # A caller that does not bring the claim verdicts (the single-layer CLI and the Dispatcher adapter)
        # must still get them judged against the SAME ones the prompt shows. Left as None, `_to_verdict`
        # read "no verdict at all" and forced every layer with evidence to steady / confidence 0.3 with an
        # "evidence missing" note (found 2026-10-17, first Layer production run). Computed once, here, so
        # the prompt and the guards share one engine output and no extra model call is made.
        from ..sector import assemble

        try:
            assessments = assemble.layer_assessments(cfg, layer, allow_llm=True)
        except Exception as exc:  # noqa: BLE001 - an unreadable ledger is an evidence gap, not a crash
            log.warning("layer %s: claim assessment failed (%s): treated as an evidence gap", layer.key, exc)
            assessments = []

    # event-impact-routing group 5: event components, risk claims and the down-only advice, behind the layer
    # switch. Off, the prompt and the output schema are exactly what they were.
    from . import event_inputs

    event_conf = event_inputs.settings()
    events_on = event_conf["enabled"] and store is not None
    components: list[dict] = []
    view_cls = LayerVerdictView
    event_block = ""
    if events_on:
        from ..sector.outputs import LayerVerdictEventView

        now = _now()
        components = event_inputs.read_components(store, layer, now=now, conf=event_conf)
        event_block = event_inputs.render_block(layer, assessments=assessments, components=components,
                                                prior=event_inputs.prior_shocks(store, layer), now=now)
        view_cls = LayerVerdictEventView
    ctx = build_context(cfg, layer, basket=basket, prior=prior, snapshot_block=snapshot_block,
                        assessments=assessments, event_block=event_block)
    try:
        view: LayerVerdictView = run_structured("layer_analyst", view_cls, ctx,
                                                skill_slug="layer-analyst")
    except Exception as exc:  # noqa: BLE001 - one layer must not stop the others
        log.warning("layer review failed for %s: registered as missing (%s)", layer.key, exc)
        return None, False

    verdict = _to_verdict(layer, view, has_claims,
                          bool(basket is not None and basket.rows
                               and basket.cross_section_applicable),
                          assessments=assessments)
    if events_on:
        fields, gaps = event_inputs.apply(layer, view, assessments=assessments, components=components,
                                          now=verdict.as_of, conf=event_conf)
        verdict.event_fields = {**fields, **({"gaps": gaps} if gaps else {})}
    if store is not None:
        _publish_projection(store, layer, verdict, workflow_run_id=workflow_run_id,
                            input_refs=input_refs, data_vintage_refs=data_vintage_refs,
                            assessments=assessments)
    return verdict, True


_STANDING_RANK = {"strong": 3, "neutral": 2, "weak": 1, "unknown": 0}
_BASIS_RANK = {"corroborated": 2, "self_reported": 1, "thin": 0}
_SUPPORTIVE = {"supportive", "resolved"}
_DIVERGENT = {"contradicted", "mixed"}


def projection_extras(layer, verdict: LayerVerdict, assessments=None) -> dict:
    """ARCHITECTURE §7.3 fields of a LayerAnalysis: entities, cross-section, common / divergent evidence.

    The ranking rests on the evidence readings the engine already produced (`EntityReading`: standing, basis,
    cluster count), NOT on financials — those cover few names — and says so in `cross_section_basis`.
    Lists are capped so the projection stays readable inside the Chief's prompt.
    """
    claims = {c.id: c for c in layer.claims}
    # Risk claims travel in `risk_claims` (event_inputs.apply), never as operating-claim evidence.
    assessments = [a for a in (assessments or []) if getattr(a, "layer", layer.key) in ("", layer.key)
                   and getattr(claims.get(a.claim_id), "kind", "") != "risk"]
    members = [t.symbol.upper() for t in layer.tickers]
    # 5.0 (12-08): evidence is keyed by the company (ANTHROPIC), the roster by the security (ANT). Without this map
    # a member whose ledger name differs never matched its own readings and always showed "no evidence".
    from ...config import ledger_entity

    member_of = {ledger_entity(m).upper(): m for m in members}
    witnesses = []
    for claim in layer.claims:
        for w in claim.witnesses:
            sym = member_of.get(w.entity.upper(), w.entity.upper())
            if sym not in members and sym not in witnesses:
                witnesses.append(sym)
    entities = ([{"symbol": m, "role": "member"} for m in members]
                + [{"symbol": w, "role": "witness"} for w in witnesses])[:24]

    readings: dict[str, dict] = {}
    for a in assessments:
        for r in getattr(a, "entity_readings", None) or []:
            sym = member_of.get(r.entity.upper(), r.entity.upper())
            row = readings.setdefault(sym, {"claims": [], "best": None})
            row["claims"].append(a.claim_id)
            key = (_STANDING_RANK.get(r.standing, 0), _BASIS_RANK.get(r.basis, 0), r.evidence_clusters)
            if row["best"] is None or key > row["best"][0]:
                row["best"] = (key, r)
    ranked = sorted(readings.items(), key=lambda kv: kv[1]["best"][0], reverse=True)
    cross = []
    for i, (sym, row) in enumerate(ranked[:12], start=1):
        r = row["best"][1]
        cross.append({"symbol": sym, "rank": i, "standing": r.standing, "basis": r.basis,
                      "evidence_clusters": r.evidence_clusters, "stance_classes": r.stance_classes,
                      "claims": sorted(set(row["claims"]))[:6], "reason": (r.reason or "")[:240]})
    unread = [m for m in members if m not in readings]
    for sym in unread[: max(0, 12 - len(cross))]:
        cross.append({"symbol": sym, "rank": None, "standing": "unknown", "basis": "thin",
                      "reason": "本层命题没有读到该标的的证据"})

    def statement(claim_id):
        c = claims.get(claim_id)
        return (c.statement if c else "")[:200]

    common, divergent = [], []
    for a in assessments:
        if getattr(a, "entity_readings", None):
            continue                                   # cross-section claims are in `cross_section`
        if a.verdict in _SUPPORTIVE:
            common.append({"claim_id": a.claim_id, "statement": statement(a.claim_id), "verdict": a.verdict,
                           "basis": a.basis, "coverage": a.coverage, "evidence_clusters": a.evidence_clusters,
                           "observation_ids": list(a.observation_ids)[:5], "note": (a.note or "")[:200]})
        elif a.verdict in _DIVERGENT or a.dissenters or a.unresolved_reason:
            divergent.append({"claim_id": a.claim_id, "verdict": a.verdict,
                              "unresolved_reason": a.unresolved_reason, "dissenters": list(a.dissenters)[:6],
                              "silent_witnesses": list(a.silent_witnesses)[:8], "note": (a.note or "")[:200]})
    gaps = []
    if not verdict.has_claims:
        gaps.append("本层没有声明命题（配置缺口）")
    evidence_ranked = getattr(layer, "name_ranking", "financial") == "evidence_readings"
    if not verdict.cross_section_applicable and not (evidence_ranked and readings):
        gaps.append("本层可比样本不足，没有层内排序")
    event_fields = dict(getattr(verdict, "event_fields", None) or {})
    gaps += list(event_fields.pop("gaps", []))
    extras = {"cycle_position": verdict.cycle_position, "has_claims": verdict.has_claims,
              "reversal_triggers": list(verdict.reversal_triggers)[:6], "entities": entities,
              "cross_section": cross, "common_evidence": common[:8], "divergent_evidence": divergent[:8],
              "gaps": gaps, **event_fields}
    calls = list(getattr(verdict, "name_calls", None) or [])
    if calls:
        # D5: the sector step sizes a member without a financial cross-section from this call.
        extras["name_calls"] = [{"symbol": c.symbol, "subgroup": c.subgroup, "stance": c.stance,
                                 "rationale": (c.rationale or "")[:300],
                                 "self_reported_only": bool(c.self_reported_only)} for c in calls]
    if readings:
        extras["cross_section_basis"] = "evidence_readings"
        # Members only: a cohort peer that is not on the roster (OpenAI) is read but is not a member.
        read = sum(1 for m in members if m in readings)
        extras["cross_section_coverage"] = f"{read}/{len(members)} members read" if members else ""
    return extras


def _publish_projection(store, layer, verdict: LayerVerdict, *, workflow_run_id: str = "",
                        input_refs=None, data_vintage_refs=None, assessments=None) -> str | None:
    """Publish the verdict as a `layer_analysis` projection (tasks 2.5/2.6).

    Idempotent by content: the envelope's projection id IS the content hash, and the
    store writes with INSERT OR REPLACE — republishing the same judgement twice lands
    on the same row instead of adding a twin. A publish failure must not un-produce
    the verdict the report path already holds; it leaves the layer without a fresh
    projection, which downstream reuse treats as a gap.
    """
    from ...agent.task_projection import ProjectionScope, build_envelope

    findings = list(verdict.claim_attributions) or [verdict.rationale or verdict.layer_status]
    summary = (verdict.rationale or verdict.layer_status).strip().splitlines()[0]
    try:
        envelope = build_envelope(
            role="layer_analysis",
            payload={"layer": layer.key, "status": verdict.layer_status,
                     "summary": summary, "findings": findings,
                     "confidence": verdict.confidence,
                     **projection_extras(layer, verdict, assessments)},
            scope=ProjectionScope(kind="layer", id=layer.key),
            as_of=verdict.as_of.isoformat(timespec="seconds"),
            input_refs=input_refs, data_vintage_refs=data_vintage_refs,
            workflow_run_id=workflow_run_id)
        return store.save_task_projection_envelope(envelope)
    except Exception as exc:  # noqa: BLE001 - a failed publish is a gap, not a crash
        log.warning("layer %s: projection publish failed (%s) — layer treated as "
                    "missing downstream", layer.key, exc)
        return None


def _to_verdict(layer, view: LayerVerdictView, has_claims: bool,
                cross_ok: bool, assessments=None) -> LayerVerdict:
    status = view.layer_status if view.layer_status in LAYER_STATUSES else BLIND_STATUS
    if view.layer_status not in LAYER_STATUSES:
        log.warning("layer %s: unknown layer_status %r -> %s",
                    layer.key, view.layer_status, BLIND_STATUS)
    conf = max(0.0, min(1.0, float(view.confidence or 0.0)))
    rationale = view.rationale or ""

    risk_ids = {c.id for c in layer.claims if c.kind == "risk"}
    # A risk claim never anchors the layer's operating status: "the export risk is live" is not
    # "demand is contracting". It reaches the sector step through risk_claims / utilization_advice.
    common = [a for a in (assessments or [])
              if getattr(a, "layer", layer.key) in ("", layer.key) and a.claim_id not in risk_ids]
    supportive = [a for a in common if a.verdict == "supportive"]
    contrary = [a for a in common if a.verdict in ("contradicted", "falsified")]
    any_conclusion = [a for a in common if a.verdict != "unknown"]

    # Blind rounds are capped in CODE, not by asking nicely in the prompt: a confident
    # status with no claims behind it is exactly the shape that would move a budget.
    if not has_claims:
        status = BLIND_STATUS
        conf = min(conf, BLIND_CONFIDENCE_CAP)
        marker = "本层无命题"
        if marker not in rationale:
            rationale = f"【{marker}——配置缺口，结论仅来自快照与判据笔记】{rationale}"
    elif not any_conclusion:
        # Claims exist but none produced a verdict this round: an EVIDENCE gap, distinct
        # from the config gap above — same blind status, different annotation.
        status = BLIND_STATUS
        conf = min(conf, BLIND_CONFIDENCE_CAP)
        marker = "证据缺失"
        if marker not in rationale:
            rationale = f"【{marker}——本季没有议题产出结论，非景气中性】{rationale}"
    else:
        # A directional status must be ANCHORED in at least one common-claim conclusion
        # pointing the same way; relative readings rank names, they never set the state.
        if status == "expanding" and not supportive:
            log.warning("layer %s: expanding without a supportive common claim -> unclear",
                        layer.key)
            status = "unclear"
        elif status == "contracting" and not contrary:
            log.warning("layer %s: contracting without a contrary common claim -> unclear",
                        layer.key)
            status = "unclear"
        if supportive and contrary:
            # Both sides of the ledger spoke; keep both (attributions already carry
            # them) and mark down the confidence instead of netting them out.
            conf = min(conf, 0.5)

    calls = [LayerNameCall(symbol=c.symbol.strip().upper(), subgroup=c.subgroup,
                           stance=c.stance if c.stance in ("增持", "持有", "减持") else "持有",
                           rationale=c.rationale,
                           self_reported_only=bool(c.self_reported_only))
             for c in view.name_calls]
    universe = {t.symbol.upper() for t in layer.tickers} | {s.upper() for s in layer.cohort_extra}
    kept = [c for c in calls if c.symbol in universe]
    for c in calls:
        if c.symbol not in universe:
            log.warning("layer %s: dropped non-universe name call %r", layer.key, c.symbol)
    # A candidate that cannot name a witness or a falsifier is not a proposition — it is
    # a mood, and letting it through would make this section exactly the kind of空话 the
    # claim discipline exists to prevent.
    candidates = []
    for c in getattr(view, "candidate_claims", []):
        cand = CandidateClaim(statement=c.statement.strip(),
                              witnesses=[w.strip().upper() for w in c.witnesses if w.strip()],
                              falsifier=c.falsifier.strip(), why_now=c.why_now)
        if cand.is_usable():
            candidates.append(cand)
        else:
            log.info("layer %s: dropped candidate claim without witness/falsifier: %r",
                     layer.key, cand.statement[:60])

    return LayerVerdict(
        layer_key=layer.key, as_of=_now(), layer_status=status, confidence=conf,
        candidate_claims=candidates,
        cycle_position=view.cycle_position,
        claim_attributions=list(view.claim_attributions),
        reversal_triggers=list(view.reversal_triggers),
        name_calls=kept, cross_section_applicable=cross_ok, has_claims=has_claims,
        rationale=rationale)
