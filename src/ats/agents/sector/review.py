"""Sector review orchestration: assemble context -> one Opus synthesis -> persist.

LLM failure never overwrites the stored latest review — it returns the prior one
(or a stub) and saves nothing.
"""

from __future__ import annotations

from ats.workflow.evaluation_clock import now as evaluation_now

import logging
from datetime import datetime, timezone
from typing import Mapping

from ...schemas.sector import (
    STANCES,
    CompanyCall,
    LayerAssessment,
    LayerNameCall,
    LayerVerdict,
    SectorConfig,
    SectorReview,
    TopDownComparison,
    allocation_for_status,
)
from ..base import run_structured
from . import assemble
from .outputs import SectorReviewLLMView

log = logging.getLogger("ats.agents.sector.review")


def _now() -> datetime:
    return evaluation_now(timezone.utc)


def run(name: str = "ai_hardware", *, use_llm: bool = True, live_data: bool = True,
        layers: bool = True, write_reports: bool = True,
        upstream_layer_projections: Mapping[str, object] | None = None,
        trigger_source: str = "scheduled") -> SectorReview:
    """Weekly review. `layers=False` falls back to the pre-2026-08-20 single synthesis.

    New order (design D8), per layer: quant cross-section -> structure analyst ->
    LAYER analyst; then one cross-layer rotation pass over the eight verdicts. The
    rotation is last because it is the only judgement that needs every layer at once;
    everything before it is layer-local and therefore independent.
    """
    from ...config import load_sector_config
    from ...memory import get_store
    from .read_model import governed, layer_inputs

    cfg = load_sector_config(name)
    if governed():
        upstream_layer_projections = layer_inputs(get_store(), cfg, upstream_layer_projections)
    store = get_store()

    if upstream_layer_projections is not None:
        expected = {layer.key for layer in cfg.layers}
        actual = set(upstream_layer_projections)
        if actual != expected:
            raise ValueError(
                "Dispatcher sector review requires the exact configured LayerAnalysis set; "
                f"missing={sorted(expected - actual)}, extra={sorted(actual - expected)}")
        for key, envelope in upstream_layer_projections.items():
            if (getattr(envelope, "agent_role", None) != "layer_analysis"
                    or getattr(envelope, "schema_name", None) != "LayerAnalysis"
                    or getattr(envelope, "schema_version", None) != "v1"
                    or getattr(getattr(envelope, "scope", None), "key", None)
                    != f"layer:{key}"):
                raise ValueError(f"invalid or incompatible LayerAnalysis projection for {key}")
            from ...agent.task_projection import ProjectionScope, reuse_decision

            reusable, reason = reuse_decision(
                envelope, scope=ProjectionScope(kind="layer", id=key),
                schema_name="LayerAnalysis", schema_version="v1")
            if not reusable:
                raise ValueError(f"LayerAnalysis projection for {key} is unusable: {reason}")

    if layers:
        return _run_layered(name, cfg, store, use_llm=use_llm, live_data=live_data,
                            write_reports=write_reports,
                            upstream_layer_projections=upstream_layer_projections,
                            ad_hoc=trigger_source == "material_development")

    sc = assemble.build(cfg, live_data=live_data, allow_llm_evidence=use_llm)
    log.info("sector %s: context %s", name, sc.stats())

    if not use_llm:
        review = SectorReview(sector=name, as_of=_now(), regime="(no-llm)",
                              summary=f"context stats: {sc.stats()}")
        store.save_sector_review(review)
        return review

    try:
        view: SectorReviewLLMView = run_structured("sector_analyst", SectorReviewLLMView,
                                                   sc.as_context(), skill_slug="sector-analyst")
    except Exception as exc:  # noqa: BLE001
        log.warning("sector review LLM failed for %s: %s", name, exc)
        prior = store.latest_sector_review(name)
        return prior or SectorReview(sector=name, as_of=_now(), regime="(LLM unavailable)")

    review = _to_review(name, cfg, view)
    store.save_sector_review(review)
    return review


def _run_layered(name: str, cfg, store, *, use_llm: bool, live_data: bool,
                 write_reports: bool = True,
                 upstream_layer_projections: Mapping[str, object] | None = None,
                 ad_hoc: bool = False) -> SectorReview:
    from ..layer import layer_review
    from . import assemble as sector_assemble
    from . import cross_section, rotation

    prior = store.latest_sector_review(name)
    bind = _bind_layer_budget()
    verdicts, raw_baskets, failed = [], [], []
    pending_reports: list = []
    # Every layer's assessments, keyed by layer — the viz bundle's live-path input
    # (mirrors what the offline CLI reconstructs via store.claim_assessments_on()).
    assessments_by_layer: dict[str, list] = {}
    # Captured once so every layer's ClaimAssessment snapshots to the SAME moment,
    # not eight microseconds apart — mirrors chain/report.py's `render`.
    run_at = _now()

    for layer in cfg.layers:
        prior_v = _prior_verdict(cfg, prior, layer)
        basket, rows = None, None
        try:
            # Budget first at FULL cap: the ranking and the relative split are
            # independent of the verdict, and the verdict needs the ranking to answer
            # "who". The total is re-scaled below once the verdict exists.
            if live_data:
                # run_layer returns (rows, basket) — the rows are the working set (the
                # report's factor table renders from them), the basket is the persisted
                # shape that carries onward.
                rows, basket = cross_section.run_layer(name, layer.key, persist=False,
                                                       structure=use_llm)
        except Exception as exc:  # noqa: BLE001 - a layer without prices still gets a verdict
            log.warning("cross-section failed for %s: %s", layer.key, exc)

        # Computed ONCE and handed to both the prompt and the report: running the
        # engine twice would re-read the ledger and could disagree with itself.
        try:
            assessments = sector_assemble.layer_assessments(
                cfg, layer, as_of=run_at, allow_llm=use_llm)
        except Exception as exc:  # noqa: BLE001 - a layer without evidence still gets a verdict
            log.warning("claim assessment failed for %s: %s", layer.key, exc)
            assessments = []
        assessments_by_layer[layer.key] = assessments

        # Snapshot the verdicts so the viz bundle and `claim_assessment_history` can see
        # this run without re-invoking the judge — `_run_layered` used to compute these
        # and then drop them; `save_claim_assessment` was only ever called from
        # `ats evidence report`, so the stored snapshot was stuck on whatever layer keys
        # that command last ran under. Best-effort: one bad row must not cost the layer
        # its verdict.
        for a in assessments:
            try:
                store.save_claim_assessment(a)
            except Exception as exc:  # noqa: BLE001
                log.warning("claim assessment persist skipped for %s: %s", a.claim_id, exc)

        if upstream_layer_projections is not None:
            envelope = upstream_layer_projections[layer.key]
            payload = envelope.payload
            verdict = LayerVerdict(
                layer_key=layer.key,
                as_of=datetime.fromisoformat(envelope.as_of.replace("Z", "+00:00")),
                layer_status=payload["status"], confidence=payload["confidence"],
                claim_attributions=list(payload["findings"]),
                cycle_position=payload.get("cycle_position", ""),
                reversal_triggers=list(payload.get("reversal_triggers", [])),
                rationale=payload["summary"], has_claims=bool(layer.claims),
                name_calls=[LayerNameCall(**c) for c in payload.get("name_calls") or []],
                evidence_ranking=list(payload.get("cross_section") or []),
                cross_section_applicable=bool(basket is not None
                                               and basket.cross_section_applicable))
            ok = True
        else:
            verdict, ok = layer_review.run(cfg, layer, basket=basket, prior=prior_v,
                                           use_llm=use_llm, assessments=assessments,
                                           store=store)
            if verdict is not None and layer.name_ranking == "evidence_readings":
                try:
                    verdict.evidence_ranking = list(
                        layer_review.projection_extras(layer, verdict, assessments).get("cross_section") or [])
                except Exception as exc:  # noqa: BLE001 - names fall back to the analyst's calls
                    log.warning("evidence ranking unavailable for %s: %s", layer.key, exc)
        if not ok:
            failed.append(layer.key)
        else:
            verdicts.append(verdict)
            pending_reports.append((layer, verdict, assessments, rows))

        if basket is not None:
            raw_baskets.append((layer, basket))

    # Phase D（agent/sector-allocation）：三级配置的唯一依据是 LayerAnalysis 投影。
    # 行业评审经 task_projection_envelopes 读取各层最新可用投影（这是守卫显式允许的
    # 唯一跨角色读取）；缺投影 / 过期 / schema 不兼容的层按缺失保守处理并显式留痕。
    downgrades: dict[str, list[str]] = {}
    allocations, projection_refs, projection_missing = (
        _sector_allocations_from_projections(
            store, cfg, bind, projection_overrides=upstream_layer_projections,
            ad_hoc=ad_hoc, downgrades=downgrades))

    # Group ceilings can only be applied once EVERY member's ask is known — two 超配
    # halves of a split layer add up past the pre-split envelope, and neither half can
    # see the other. Ranks and the within-layer split are untouched; only totals move,
    # and only downward.
    budgets = cross_section.budgets_for(cfg, allocations)
    baskets = [_rescaled(b, budgets.get(ly.key, b.layer_cap)) for ly, b in raw_baskets]

    # Only now—after all layer verdicts and budgets are fixed—may top-down
    # context enter. It is loaded once and supplied only to the final comparison.
    top_down = _load_top_down_context(store)
    verdict_fingerprint = [item.model_dump_json() for item in verdicts]
    view = (rotation.run(
        cfg, verdicts, use_llm=use_llm,
        macro_context=top_down["macro_text"],
        factset_material=top_down["factset"])
        if verdicts else None)
    if verdict_fingerprint != [item.model_dump_json() for item in verdicts]:
        raise RuntimeError("final top-down synthesis mutated a layer verdict")
    review = _assemble_review(
        name, cfg, verdicts, baskets, view, failed, top_down=top_down,
        missing_projections=projection_missing)

    # 3.9：证据冲突必须分列保留——层级状态与标的观点相反时逐条标注待人工裁决，
    # 不通过加权或总分消解。
    conflicts = _evidence_conflicts(cfg, verdicts)
    # 3.6：轮动发现的相邻层矛盾原样带入评审输出，统一加「待人工裁决」标记；
    # 层级判断本身不被轮动改写（上方指纹校验保证）。
    for c in (view.conflicts if view else []):
        text = c.strip()
        conflicts.append(text if "待人工裁决" in text else f"[待人工裁决] {text}")
    if conflicts:
        review.summary = f"{review.summary}\n" + "\n".join(conflicts) if review.summary \
            else "\n".join(conflicts)

    # 一层一份报告，且只在这里写 —— `sector crosssection` 不再写文件，否则同一层会出现
    # 两份互相不同步的文档（其中一份的 layer_cap 还是没经过配置结论的半成品）。
    if write_reports and verdicts:
        from . import report as report_mod

        by_key = {b.layer_key: b for b in baskets}
        stamps = _report_source_stamps(pending_reports)
        for layer, verdict, assessments, rows in pending_reports:
            try:
                path = report_mod.write_layer(verdict, layer, cfg,
                                              basket=by_key.get(layer.key),
                                              assessments=assessments, rows=rows,
                                              source_stamps=stamps)
                if path:
                    log.info("layer report: %s", path)
            except Exception as exc:  # noqa: BLE001 - a report must not fail the run
                log.warning("layer report failed for %s: %s", layer.key, exc)
    if not verdicts:
        # Nothing was actually assessed. Persisting would put an empty review in front
        # of every downstream reader as `latest` — the exact failure the single-synthesis
        # path was careful to avoid ("LLM 失败不落库，绝不用 stub 覆盖 latest").
        log.warning("sector %s: no layer produced a verdict — not persisting", name)
        return prior or review
    store.save_sector_review(review)

    # 3.7：配置结论以 SectorAllocation 投影发布，input_refs 记录本轮消费的全部
    # 层级投影标识，使配置可追溯到具体的层级判断。
    _publish_allocation_projection(store, name, review, budgets, projection_refs,
                                   missing_layers=[k for k, _reason in projection_missing],
                                   rotation_available=view is not None,
                                   allocations=allocations, downgrades=downgrades, cfg=cfg)

    if write_reports:
        # The sector report itself (行业分析-<行业>-<日期>.md). The Dispatcher path used to write only the layer reports
        # and the html page, so 10-24 and 10-25 produced no sector report at all (found in G0 L01, 2026-10-26).
        try:
            from . import report as report_mod

            sector_path = report_mod.write(review, cfg)
            if sector_path:
                log.info("sector report: %s", sector_path)
        except Exception as exc:  # noqa: BLE001 - a report must not fail the run
            log.warning("sector report failed for %s: %s", name, exc)
        try:
            from . import viz

            bundle = viz.build_bundle(cfg, review, assessments_by_layer=assessments_by_layer)
            html_path = viz.write_html(bundle, cfg.output_dir)
            if html_path:
                log.info("sector viz html: %s", html_path)
        except Exception as exc:  # noqa: BLE001 - the html dashboard must not fail the run
            log.warning("sector viz html failed for %s: %s", name, exc)
    return review


def _bind_layer_budget() -> bool:
    from ...config import load_pead_global

    try:
        return bool(load_pead_global()["sector_review"].get("bind_layer_budget", True))
    except Exception:  # noqa: BLE001 - a missing switch must not stop the run
        return True


# 配置档位从高到低。风险与冲击只能沿这条梯子往下走（event-impact-routing D7）。
ALLOCATION_LADDER = ("超配", "标配", "低配", "清仓")


def _ad_hoc_max_notches() -> int:
    import yaml

    from ...config import _config_dir

    try:
        doc = yaml.safe_load((_config_dir() / "workflow" / "event_impact.yaml").read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        doc = {}
    return max(0, int((doc.get("routing") or {}).get("ad_hoc_max_notches", 1)))


def apply_downgrade(layer_key: str, allocation: str | None, advice: dict | None, *,
                    ad_hoc: bool, max_notches: int = 1) -> tuple[str | None, list[str]]:
    """Lower a layer's allocation by the layer analyst's down-only advice. Returns (allocation, reasons).

    Code owns the direction and the size: only `direction: down` with cited reasons moves anything, it never
    raises a tier (a risk claim turning "resolved" restores nothing — the routine review re-reads the operating
    claims), and an event-triggered review (`ad_hoc`) moves at most `max_notches`. `weight_cap` and the risk
    caps are not touched; only the tier, and through it the utilisation, moves. A clamp is recorded.
    """
    advice = advice or {}
    asked = int(advice.get("notches") or 0)
    cited = [str(r) for r in advice.get("reasons") or [] if str(r).strip()]
    if advice.get("direction") != "down" or asked <= 0 or not cited:
        return allocation, []
    if allocation is None:
        return None, [f"{layer_key}: 层次分析建议下调 {asked} 档（依据 {'、'.join(cited)}），"
                      f"预算绑定关闭，未执行"]
    if allocation not in ALLOCATION_LADDER:
        return allocation, [f"{layer_key}: 配置结论 {allocation!r} 不在档位梯子上，下调建议未执行"]
    applied = min(asked, max_notches) if ad_hoc else asked
    start = ALLOCATION_LADDER.index(allocation)
    end = min(len(ALLOCATION_LADDER) - 1, start + applied)
    lowered = ALLOCATION_LADDER[end]
    reason = (f"{layer_key}: {allocation}→{lowered}（下调 {end - start} 档，依据 {'、'.join(cited)}）"
              + (f"；{advice.get('rationale')}" if advice.get("rationale") else ""))
    out = [reason]
    if applied < asked:
        out.append(f"{layer_key}: 层次分析建议下调 {asked} 档，临时复审单次最多 {max_notches} 档，"
                   f"其余 {asked - applied} 档留待周六例行复审")
    return lowered, out


def _sector_allocations_from_projections(store, cfg, bind: bool, *,
                                         projection_overrides: Mapping[str, object] | None = None,
                                         ad_hoc: bool = False,
                                         downgrades: dict[str, list[str]] | None = None):
    """行业评审的三级配置依据：各层最新可用的 LayerAnalysis 投影（3.2/3.5/3.10）。

    Returns `(allocations, projection_refs, missing)`：

    * `allocations` — {layer key: 配置结论 | None}。None 只在预算绑定关闭时出现
      （语义是「不缩预算」，不是「标配」）。
    * `projection_refs` — {layer key: projection_id}，本轮真实消费的层级投影。
    * `missing` — [(layer key, reason)]。评审失败、投影缺失、过期与 schema 不兼容
      一律按缺失处理：退回「标配」的保守使用率并显式留痕，SHALL NOT 标注为景气中性，
      也 SHALL NOT 字段兜底或猜测映射。
    """
    from ...agent.task_projection import ProjectionScope
    from ...schemas.sector import LAYER_STATUSES

    allocations: dict[str, str | None] = {}
    refs: dict[str, str] = {}
    missing: list[tuple[str, str]] = []
    read = getattr(store, "reusable_task_projection", None)
    for layer in cfg.layers:
        env = None
        if projection_overrides is not None:
            env = projection_overrides.get(layer.key)
        elif read is not None:
            try:
                # 不带 schema_version 过滤地取最新可用投影：版本不匹配的投影要
                # 显式判为 schema_incompatible（3.10），而不是被读取端静默筛掉、
                # 与「投影缺失」混为一谈。
                env = read(agent_role="layer_analysis",
                           scope=ProjectionScope(kind="layer", id=layer.key),
                           schema_name="LayerAnalysis")
            except Exception as exc:  # noqa: BLE001 - 读投影失败按缺失处理
                log.warning("layer projection read failed for %s: %s", layer.key, exc)
        if env is None:
            allocations[layer.key] = "标配" if bind else None
            missing.append((layer.key, "missing_or_unusable"))
            continue
        if env.schema_version != "v1":
            # schema/payload 不兼容：与缺失同等保守处理，但原因分列留痕，禁止兜底解析
            allocations[layer.key] = "标配" if bind else None
            missing.append((layer.key, "schema_incompatible"))
            continue
        status = (env.payload or {}).get("status")
        if status not in LAYER_STATUSES:
            # schema/payload 不兼容：与缺失同等处理，禁止兜底解析（3.10）
            allocations[layer.key] = "标配" if bind else None
            missing.append((layer.key, "schema_incompatible"))
            continue
        allocations[layer.key] = allocation_for_status(status)
        refs[layer.key] = env.projection_id
        advice = (env.payload or {}).get("utilization_advice")
        if advice:
            lowered, reasons = apply_downgrade(layer.key, allocations[layer.key], advice, ad_hoc=ad_hoc,
                                               max_notches=_ad_hoc_max_notches() if ad_hoc else 0)
            allocations[layer.key] = lowered
            if reasons and downgrades is not None:
                downgrades[layer.key] = reasons
    return allocations, refs, missing


def _evidence_conflicts(cfg, verdicts) -> list[str]:
    """层级状态与标的层面证据相反的冲突清单（3.9）。两侧依据分列，不合并为单一分数。"""
    out: list[str] = []
    labels = {ly.key: ly.label for ly in cfg.layers}
    for v in verdicts:
        if v.layer_status == "contracting":
            for c in v.name_calls:
                if c.stance == "增持":
                    out.append(f"⚠️ [待人工裁决] {labels.get(v.layer_key, v.layer_key)}："
                               f"层级状态=收缩，但标的 {c.symbol} 观点=增持"
                               f"（两侧依据分列保留，未合并）")
        elif v.layer_status == "expanding":
            for c in v.name_calls:
                if c.stance == "减持":
                    out.append(f"⚠️ [待人工裁决] {labels.get(v.layer_key, v.layer_key)}："
                               f"层级状态=扩张，但标的 {c.symbol} 观点=减持"
                               f"（两侧依据分列保留，未合并）")
    return out


def _cross_section_divergence(review) -> list[dict]:
    """Names the structure overlay moved against the pure-quant ranking (5 per layer, structural baskets only).

    Context for the Chief, never a weight: gated by `sector_review.feed_chief_basket`.
    """
    from ...config import load_pead_global

    if not load_pead_global()["sector_review"].get("feed_chief_basket", True):
        return []
    out: list[dict] = []
    for b in getattr(review, "baskets", None) or []:
        if not b.structural:
            continue
        moved = [r for r in b.rows if r.quant_rank and r.rank and r.rank != r.quant_rank]
        for r in sorted(moved, key=lambda x: x.rank)[:5]:
            out.append({"layer": b.layer_key, "symbol": r.symbol, "quant_rank": r.quant_rank,
                        "rank": r.rank, "moat_pricing": r.moat_pricing,
                        "rationale": " ".join((r.rationale or "").split())[:110]})
    return out


# D5 (l1-model-layer-coverage): a member without a financial cross-section shows the layer analyst's call but is
# NOT sized. Sizing it from `stance × layer budget` (12-08 morning) squeezed the ranked names in layers with several
# such members (L2 MSFT 15.7% -> 7.2%); the user withdrew it the same day: a cross-section ranks relative strength,
# it does not size every member. Names now rank only; the Chief context turns ranks + the live book into
# rebalancing hints (D7, `agents/chief/rebalance.py`).
NON_QUANT = "非量化"
NO_CALL = "无判断"
EVIDENCE = "证据读数"
_STANDING_ORDER = {"strong": 3, "neutral": 2, "weak": 1}
_STANDING_CN = {"strong": "强", "neutral": "中性", "weak": "弱"}


def _evidence_ranked(v, members: list[str]) -> tuple[list[dict], list[str]]:
    """Members ranked by the layer's cross-section claim readings (strong > neutral > weak; equal standing shares a
    rank).  Only roster members are ranked -- they are the names a position can be taken in; a cohort peer that
    cannot be held (OpenAI) is quoted beside each name as the comparison, not given a rank."""
    rows = [r for r in v.evidence_ranking if r.get("standing") in _STANDING_ORDER]
    peers = [r for r in rows if str(r.get("symbol") or "").upper() not in members]
    mine = sorted((r for r in rows if str(r.get("symbol") or "").upper() in members),
                  key=lambda r: -_STANDING_ORDER[r["standing"]])
    context = "；".join(f"对照 {r['symbol']} {_STANDING_CN[r['standing']]}（{r.get('basis') or '—'}）"
                       for r in peers)
    out = []
    for r in mine:
        rank = 1 + sum(1 for other in mine if _STANDING_ORDER[other["standing"]] > _STANDING_ORDER[r["standing"]])
        # The comparison goes first: the name entry keeps 200 characters, and a long reading reason cut it off.
        reason = f"截面读数 {_STANDING_CN[r['standing']]}（{r.get('basis') or '—'}）：{r.get('reason') or ''}"
        out.append({"symbol": str(r["symbol"]).upper(), "rank": rank, "ranked": len(mine),
                    "rationale": (f"{context}。" if context else "") + reason})
    return out, [str(r["symbol"]).upper() for r in mine]


def _layer_names(v, rows: dict, budget: float | None, members: list[str], ranking: str = "financial"
                 ) -> tuple[list[dict], list[str]]:
    """Names of one layer, ranked by relative strength and NOT sized (D5 revised 12-08).

    Cross-section names (data_ok rows) are ranked 1..n by the basket's composite rank, with their quant rank; a
    member without a row appears as 非量化 with the analyst's call, or as 无判断 with a gap line. No name carries a
    weight: how much to hold is the Chief's call inside the layer cap and the risk rules. `budget` is unused and
    kept for the call signature.
    """
    calls = {c.symbol: c for c in v.name_calls}
    picked, gaps = [], []

    def entry(sym, *, view="", rationale="", subgroup="", self_reported_only=None, basis="", rank=None,
              ranked=None, quant_rank=None):
        return {"symbol": sym, "layer": v.layer_key, "subgroup": subgroup, "view": view, "weight": None,
                "rationale": rationale[:200], "self_reported_only": self_reported_only, "basis": basis,
                "rank": rank, "ranked": ranked, "quant_rank": quant_rank}

    if ranking == "evidence_readings":
        # L1 (12-08): members are ranked by the cross-section claim readings, not by financials.
        ranked, _ = _evidence_ranked(v, members)
        for item in ranked:
            c = calls.get(item["symbol"])
            picked.append(entry(item["symbol"], view=c.stance if c else "", rationale=item["rationale"],
                                subgroup=c.subgroup if c else "", basis=EVIDENCE,
                                self_reported_only=c.self_reported_only if c else None,
                                rank=item["rank"], ranked=item["ranked"]))
        for sym in members:
            if not any(n["symbol"] == sym for n in picked):
                gaps.append(f"{sym} 本期在层截面命题上没有可用读数，层内无排名")
        rows = {}
    quant = sorted((r for r in rows.values() if r.data_ok), key=lambda r: (r.rank or 10**6, r.symbol))
    for i, row in enumerate(quant, start=1):
        c = calls.get(row.symbol)
        picked.append(entry(row.symbol, view=c.stance if c else "", rationale=(c.rationale if c else row.rationale) or "",
                            subgroup=(c.subgroup if c and c.subgroup else row.subgroup),
                            self_reported_only=c.self_reported_only if c else None, basis="quant",
                            rank=i, ranked=len(quant), quant_rank=row.quant_rank or None))
    for sym in [*members, *[c for c in calls if c not in members]]:
        if any(n["symbol"] == sym for n in picked):
            continue
        c = calls.get(sym)
        if c is not None:
            # A member without a row shows the analyst's call; a call on a name outside the roster (a cohort peer
            # ranked in its own layer) is shown without a basis.
            picked.append(entry(sym, view=c.stance, rationale=c.rationale or "", subgroup=c.subgroup,
                                self_reported_only=c.self_reported_only, basis=NON_QUANT if sym in members else ""))
        else:
            picked.append(entry(sym, basis=NO_CALL))
            if ranking != "evidence_readings":
                gaps.append(f"{sym} 没有财务截面，层分析师也没有给出判断，层内无排名")
    # Every ranked name and roster member shows (the hints need the full ranking); calls on names outside the
    # roster are context only and capped at five per layer for prompt readability.
    outside = [n for n in picked if n["basis"] == ""]
    return [n for n in picked if n["basis"] != ""] + outside[:5], gaps


def allocation_extras(review, budgets, projection_refs, *, missing_layers=(), rotation_available=None,
                      allocations=None, downgrades=None, members=None, splits=None, rankings=None) -> dict:
    """ARCHITECTURE §7.3: the three-level allocation (sector -> layer -> name) with its fact references.

    Everything here already exists in the review (layer verdicts, per-layer budgets, baskets, name calls);
    until 2026-10-17 only the sector-level stance reached the projection, so the Chief could not see layers or
    names. `members` {layer: [symbol]} lets a member with no cross-section row still appear (D5); `splits`
    {symbol: {layer: fraction}} marks multi-layer names with their layer fraction (D4; no holding cap since 12-08).
    """
    from ...schemas.sector import allocation_for_status

    baskets = {b.layer_key: b for b in review.baskets}
    splits = splits or {}
    layers, names = [], []
    for v in review.layer_verdicts:
        gaps = []
        if not v.has_claims:
            gaps.append("本层无命题")
        if v.layer_key in missing_layers:
            gaps.append("层级投影缺失或不兼容，按标配保守处理")
        reasons = list((downgrades or {}).get(v.layer_key) or [])
        allocation = allocation_for_status(v.layer_status)
        if reasons and (allocations or {}).get(v.layer_key):
            allocation = allocations[v.layer_key]          # lowered by the layer's down-only advice
        budget = (None if budgets.get(v.layer_key) is None
                  else max(0.0, min(1.0, float(budgets[v.layer_key]))))
        rows = {r.symbol: r for r in (baskets[v.layer_key].rows if v.layer_key in baskets else [])}
        picked, name_gaps = _layer_names(v, rows, budget, list((members or {}).get(v.layer_key) or []),
                                         (rankings or {}).get(v.layer_key, "financial"))
        for n in picked:
            fraction = splits.get(n["symbol"], {}).get(v.layer_key)
            if fraction is not None:
                n["layer_fraction"] = fraction
        names.extend(picked)
        layers.append({"layer": v.layer_key, "status": v.layer_status,
                       "allocation": allocation, "downgrade_reasons": reasons, "budget": budget,
                       "confidence": v.confidence, "cycle_position": v.cycle_position,
                       "projection_ref": projection_refs.get(v.layer_key, ""), "gaps": gaps + name_gaps})
    out = {"layers": layers, "names": names, "fact_refs": sorted(projection_refs.values())[:20],
           "cross_section_divergence": _cross_section_divergence(review),
           "rotation_advice": (review.rotation_advice or "").strip()[:400],
           "missing_layers": sorted(missing_layers)}
    if rotation_available is not None:
        out["rotation_available"] = bool(rotation_available)
    return out


def _layer_members_and_splits(cfg) -> tuple[dict, dict]:
    """{layer: roster symbols} and {symbol: {layer: fraction}} for the layers this sector reviews (D4/D5)."""
    from ...config import load_instrument_risk_registry

    members = {ly.key: [t.symbol.upper() for t in ly.tickers] for ly in cfg.layers}
    keys = set(members)
    registry = load_instrument_risk_registry()
    splits = {sym.upper(): dict(meta.layer_split) for sym, meta in registry.instruments.items()
              if meta.layer_split and set(meta.layer_split) <= keys}
    return members, splits


def _publish_allocation_projection(store, name, review, budgets, projection_refs, *,
                                   missing_layers=(), rotation_available=None,
                                   allocations=None, downgrades=None, cfg=None) -> str | None:
    """把本轮配置结论发布为 `sector_allocation` 投影（3.7）。Best-effort。"""
    from ...agent.task_projection import ProjectionScope, build_envelope

    members, splits, rankings = {}, {}, {}
    if cfg is not None:
        rankings = {ly.key: ly.name_ranking for ly in cfg.layers}
        try:
            members, splits = _layer_members_and_splits(cfg)
        except Exception as exc:  # noqa: BLE001 - names without D4/D5 extras beat no allocation at all
            log.warning("sector %s: layer members / splits unavailable: %s", name, exc)

    save = getattr(store, "save_task_projection_envelope", None)
    if save is None:
        return None
    drivers = [f"{v.layer_key}: {v.layer_status}" for v in review.layer_verdicts]
    overweight = sum(1 for v in review.layer_verdicts if v.layer_status == "expanding")
    underweight = sum(1 for v in review.layer_verdicts if v.layer_status == "contracting")
    stance = ("overweight" if overweight > underweight
              else "underweight" if underweight > overweight else "neutral")
    target_weight = max(0.0, min(1.0, sum(budgets.values())))
    rationale = (review.summary or review.regime or "").strip().splitlines()[0][:300] \
        if (review.summary or review.regime) else "sector allocation from layer projections"
    try:
        envelope = build_envelope(
            role="sector_allocation",
            payload={"sector": name, "stance": stance, "target_weight": target_weight,
                     "rationale": rationale, "drivers": drivers,
                     **allocation_extras(review, budgets, projection_refs, missing_layers=missing_layers,
                                         rotation_available=rotation_available,
                                         allocations=allocations, downgrades=downgrades,
                                         members=members, splits=splits, rankings=rankings)},
            scope=ProjectionScope(kind="sector", id=name),
            as_of=review.as_of.isoformat(timespec="seconds"),
            input_refs=sorted(projection_refs.values()))
        return save(envelope)
    except Exception as exc:  # noqa: BLE001 - 发布失败留痕，不影响评审落库
        log.warning("sector %s: allocation projection publish failed: %s", name, exc)
        return None


def _prior_verdict(cfg, prior, layer):
    """This layer's previous verdict, resolving keys that predate a split/rename."""
    if prior is None:
        return None
    for key in [layer.key, *layer.legacy_keys]:
        v = prior.verdict_for(key)
        if v is not None:
            return v
    return None


def _rescaled(basket, target: float):
    """Scale a basket's weights to `target` in total. Ranks and ratios are untouched."""
    if sum(r.weight for r in basket.rows) <= 0 or not basket.layer_cap:
        return basket.model_copy(update={"layer_cap": target})
    factor = target / basket.layer_cap
    rows = [r.model_copy(update={"weight": r.weight * factor}) for r in basket.rows]
    return basket.model_copy(update={"layer_cap": target, "rows": rows})


def _load_top_down_context(store) -> dict:
    """Final-comparison material for the cross-layer pass.

    Phase D（agent/sector-allocation）：行业分析师不再读取宏观评审——轮动上下文
    与配置结论都不得含宏观 regime；宏观视角只能经主理人的汇总进入提案。本函数
    现在只装载 FactSet 行业数据（共享数据产品），并显式记录宏观不可用。
    """
    from ...data.products import sector_inputs

    # Not "unavailable": a macro review exists, the sector analyst is simply not allowed to read it (ARCHITECTURE §7.2).
    # Saying "no macro report" made the report claim a data gap that is a design rule.
    macro_note = "行业分析不读取宏观评审（设计如此：宏观视角只由主理人汇总），所以本报告没有宏观对照。"
    try:
        factset_material = sector_inputs.factset_sector_material()
    except Exception as exc:  # noqa: BLE001 - final comparison must degrade explicitly
        factset_material = {
            "text": "", "state": "unavailable", "mode": "unknown",
            "reason": f"读取 FactSet 十一行业背景失败：{exc}",
            "report_date": "", "version_id": "", "freshness": "unavailable"}
    return {
        "macro_text": "", "macro_date": "", "macro_note": macro_note,
        "factset": factset_material,
    }


def _assemble_review(name, cfg, verdicts, baskets, view, failed, *,
                     top_down=None, missing_projections=None) -> SectorReview:
    labels = {ly.key: ly.label for ly in cfg.layers}
    calls = [CompanyCall(symbol=c.symbol, layer=v.layer_key, stance=c.stance,
                         conviction=v.confidence, rationale=c.rationale)
             for v in verdicts for c in v.name_calls]
    regime = view.regime if view else "(轮动合成不可用)"
    summary = view.summary if view else ""
    if failed:
        note = "本轮未产出结论的层：" + "、".join(labels.get(k, k) for k in failed)
        summary = f"{summary}\n⚠️ {note}".strip()
    for key, reason in (missing_projections or []):
        if key in failed and reason == "missing_or_unusable":
            continue  # 失败层已列过，避免同一层两条重复标注
        why = ("层级投影缺失或不可用" if reason == "missing_or_unusable"
               else "层级投影 schema 不兼容（禁止字段兜底）")
        summary = (f"{summary}\n⚠️ {labels.get(key, key)}：{why}，"
                   "配置按标配保守处理（这是缺口留痕，不是景气中性）").strip()
    top_down = top_down or {"macro_text": "", "macro_date": "", "macro_note": "",
                            "factset": {}}
    factset = top_down.get("factset") or {}
    availability_notes = [
        note for note in (top_down.get("macro_note", ""), factset.get("reason", ""))
        if note]
    comparison = TopDownComparison(
        macro_background=(view.macro_background if view and top_down.get("macro_text")
                          else top_down.get("macro_note", "")),
        factset_background=(view.factset_background if view and factset.get("text")
                            else factset.get("reason", "")),
        agreements=list(view.agreements) if view else [],
        divergences=list(view.divergences) if view else [],
        recommendation_impact=(view.recommendation_impact if view else ""),
        availability_notes=availability_notes,
        macro_review_date=top_down.get("macro_date", ""),
        factset_report_date=str(factset.get("report_date") or ""),
        factset_version_id=str(factset.get("version_id") or ""),
    )
    return SectorReview(
        sector=name, as_of=_now(), regime=regime, summary=summary,
        layers=[], company_calls=calls, baskets=baskets, layer_verdicts=verdicts,
        rotation_advice=(view.rotation_advice if view else ""),
        top_risks=(list(view.top_risks) if view else []),
        top_down_comparison=comparison)


def _to_review(name: str, cfg: SectorConfig, view: SectorReviewLLMView) -> SectorReview:
    valid_keys = {layer.key: layer.label for layer in cfg.layers}
    layers = []
    for lv in view.layers:
        if lv.key not in valid_keys:
            log.warning("sector %s: dropped unknown layer key %r", name, lv.key)
            continue
        layers.append(LayerAssessment(
            key=lv.key, label=valid_keys[lv.key],
            boom_score=max(0.0, min(100.0, float(lv.boom_score))),
            supply_demand=lv.supply_demand, pricing_power=lv.pricing_power,
            capital_flow=lv.capital_flow, cycle_position=lv.cycle_position,
            signal=lv.signal if lv.signal in ("bullish", "neutral", "bearish") else "neutral",
            note=lv.note))

    missing = set(valid_keys) - {a.key for a in layers}
    if missing:
        log.warning("sector %s: LLM omitted layer assessments for %s", name, sorted(missing))

    universe = set(cfg.all_symbols())
    calls = []
    for cv in view.company_calls:
        sym = cv.symbol.strip().upper()
        if sym not in universe:
            # allow lower/mixed-case echoes of KRX/TSE style symbols
            match = next((u for u in universe if u.upper() == sym), None)
            if match is None:
                log.warning("sector %s: dropped non-universe call %r", name, cv.symbol)
                continue
            sym = match
        calls.append(CompanyCall(
            symbol=sym, layer=cv.layer if cv.layer in valid_keys else (cfg.layer_of(sym) or ""),
            stance=cv.stance if cv.stance in STANCES else "持有",
            conviction=max(0.0, min(1.0, float(cv.conviction))),
            rationale=cv.rationale))

    # Carry forward baskets computed for the SAME day. A review always creates a new
    # row, so re-running it after the cross-section stranded that day's baskets on the
    # older row — `latest_sector_review` then returned a basket-less review and the
    # Chief saw no cross-section at all. Older days are not carried: a basket describes
    # one run's prices and factor values, and re-attaching last week's would be a lie
    # about when it was computed.
    now = _now()
    baskets = []
    try:
        from ...memory import get_store

        prior = get_store().latest_sector_review(name)
        if prior is not None and prior.as_of.date() == now.date():
            baskets = prior.baskets
    except Exception as exc:  # noqa: BLE001 - carry-forward is best-effort
        log.info("basket carry-forward skipped for %s: %s", name, exc)
    return SectorReview(sector=name, as_of=now, regime=view.regime, summary=view.summary,
                        layers=layers, company_calls=calls, baskets=baskets,
                        rotation_advice=view.rotation_advice, top_risks=view.top_risks)


def _report_source_stamps(pending_reports) -> dict | None:
    """Source document and information time of every observation the layer reports cite.

    One batch for all layers, as the HTML dashboard does. A failed lookup returns None:
    the reports still render, with the source column showing "—" (report-source-timestamps).
    """
    ids: set[str] = set()
    for _layer, _verdict, assessments, _rows in pending_reports:
        for a in assessments or []:
            for j in a.judgements:
                ids.update(j.observation_ids)
            for r in a.entity_readings:
                ids.update(r.key_observation_ids or r.observation_ids)
    try:
        from ...data.products import get_unstructured_read_router
        from ..provenance import observation_sources

        reader = get_unstructured_read_router(consumer="sector_agent")
        try:
            return observation_sources(ids, reader)
        finally:
            reader.close()
    except Exception as exc:  # noqa: BLE001 - a report must not fail the run
        log.warning("layer report: source lookup failed: %s", exc)
        return None
