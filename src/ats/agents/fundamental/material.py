"""Company risk register and material-event review (event-impact-routing group 4, 2026-11-15).

Two Fundamental outputs that sit beside the earnings-anchored view:

* `fundamental_risk_register` — company-specific risks (key person, governance, customer concentration, a regulatory
  case ...) with falsifiers, kept all year. A thesis baseline exists only around earnings, so the register is its
  own projection: initialised once per target, refreshed whenever a new baseline is built.
* `fundamental_material_review` — what a material, non-earnings event means for ONE company: which thesis line,
  risk item or falsifier it touches, the thesis status, whether quarterly numbers or only the risk premium move.
  It is read by the Chief ALONGSIDE the Routine update / earnings review, never instead of it, and judges only the
  company-specific part: the layer-wide part belongs to the Layer analyst. Valid 14 days.

Neither output carries an action, a size or a risk verdict (the payload schemas refuse them).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field

from ...agent.task_projection import ProjectionScope, build_envelope

log = __import__("logging").getLogger("ats.agents.fundamental.material")

REVIEW_ROLE, REVIEW_SKILL = "fundamental_material", "fundamental-material-review"
REGISTER_ROLE, REGISTER_SKILL = "fundamental_risk_register", "fundamental-risk-register"
VALIDITY = timedelta(days=14)
NO_BASELINE_CONFIDENCE_CAP = 0.3


def _now() -> datetime:
    from ...workflow.evaluation_clock import now as evaluation_now

    return evaluation_now(timezone.utc)


# --------------------------------------------------------------------------- risk register


class RiskItemView(BaseModel):
    key: str = Field(min_length=1, description="snake_case key, e.g. key_person, customer_concentration")
    label: str = Field(min_length=1, description="Chinese short label")
    kind: str = Field(default="", description="key_person / governance / customer_concentration / regulatory_case / supply_dependency / other")
    falsifier: str = Field(min_length=1, description="Chinese: the observable development that would show the risk has materialised")
    rationale: str = Field(default="", description="Chinese: why this is a company-specific risk")
    status: Literal["touched", "not_touched", "unknown"] = Field(
        default="unknown", description="Seeded items only: whether the given material touches the falsifier now")


class RiskRegisterView(BaseModel):
    items: list[RiskItemView] = Field(min_length=1, max_length=8)


def register_seed(symbol: str) -> list[dict]:
    """The owner's fixed risk items for `symbol` from `config/pead/<SYM>.yaml` (empty when none)."""
    from ...config import load_pead_config

    try:
        return [item.model_dump() for item in load_pead_config(symbol).risk_register_seed]
    except FileNotFoundError:
        return []


def apply_seed(view: RiskRegisterView, seed: list[dict]) -> list[dict]:
    """Seeded registers keep the seed's keys, labels and falsifiers verbatim; the model adds only its reading
    (status and rationale) per key. Items the model invents outside the seed are dropped (scope is the seed)."""
    if not seed:
        return [item.model_dump() for item in view.items]
    reading = {item.key: item for item in view.items}
    out = []
    for item in seed:
        judged = reading.get(item["key"])
        out.append({**item, "kind": "seed", "status": judged.status if judged else "unknown",
                    "rationale": judged.rationale if judged else "模型未判读此项"})
    return out


def latest_register(store, symbol: str) -> dict | None:
    rows = store.task_projection_envelopes(agent_role="fundamental_risk_register", scope_kind="entity",
                                           scope_id=symbol.upper(), limit=1)
    return rows[0] if rows else None


RECENT_FACT_DAYS = 14
RECENT_FACT_LIMIT = 40


def recent_facts(store, symbol: str, *, now: datetime | None = None) -> tuple[list[str], list[str]]:
    """Facts from this company's information briefs of the last 14 days (newest first, de-duplicated, at most 40),
    and the brief ids they came from. The register is built from the baseline alone otherwise, so a risk that arose
    after the last earnings (the NVDA CEO probe, 2026-11) would never enter it."""
    now = now or _now()
    cutoff = now - timedelta(days=RECENT_FACT_DAYS)
    facts, refs, seen = [], [], set()
    for row in store.task_projection_envelopes(agent_role="information_brief", scope_kind="entity",
                                               scope_id=symbol.upper(), limit=30):
        try:
            as_of = datetime.fromisoformat(str(row.get("as_of")))
        except ValueError:
            continue
        if as_of.tzinfo is None or not cutoff <= as_of <= now:
            continue
        used = False
        for fact in (row.get("payload") or {}).get("fact_changes") or []:
            if fact not in seen and len(facts) < RECENT_FACT_LIMIT:
                seen.add(fact)
                facts.append(fact)
                used = True
        if used:
            refs.append(row["projection_id"])
    return facts, refs


def register_context(symbol: str, baseline: dict, previous: dict | None, facts: list[str] | None = None,
                     seed: list[dict] | None = None) -> str:
    if seed:
        fixed = "\n".join(f"- {i['key']}: {i['label']} — 证伪：{i['falsifier']}" for i in seed)
        recent = "\n".join(f"- {fact}" for fact in facts or []) or "(none)"
        return (f"Company: {symbol}\n\nThe owner fixed this company's risk register (keys, labels and falsifiers "
                f"are not yours to change, add to or drop):\n{fixed}\n\n"
                f"Current thesis narrative (may be empty):\n{baseline.get('narrative') or '(none)'}\n\n"
                f"Facts from recent information briefs (last {RECENT_FACT_DAYS} days):\n{recent}\n\n"
                "Return exactly these items with the same keys. For each, set `status` (touched / not_touched / "
                "unknown) by whether the given material shows its falsifier developing, and give the reason in "
                "`rationale`; unknown when the material says nothing about it.")
    prior = "\n".join(f"- {i.get('key')}: {i.get('label')} — 证伪：{i.get('falsifier')}"
                      for i in ((previous or {}).get("payload") or {}).get("items") or []) or "(none)"
    recent = "\n".join(f"- {fact}" for fact in facts or []) or "(none)"
    return (f"Company: {symbol}\n\nCurrent thesis narrative (may be empty):\n{baseline.get('narrative') or '(none)'}\n\n"
            f"Tracked expectation dimensions: {', '.join(baseline.get('dim_keys') or []) or '(none)'}\n\n"
            f"Previous risk register:\n{prior}\n\n"
            f"Facts from recent information briefs (last {RECENT_FACT_DAYS} days):\n{recent}\n\n"
            "List the company-specific risks an analyst should watch, each with an observable falsifier. "
            "Include a risk that only appears in the recent facts (e.g. a key person under investigation).")


def build_register(store, symbol: str, *, rate=None, refreshed_with: str = "") -> str:
    """Publish a new risk register for `symbol`. Returns the projection id."""
    from ..base import execution_versions, run_structured
    from .routine import load_baseline

    symbol = symbol.upper()
    baseline = load_baseline(store, symbol)
    previous = latest_register(store, symbol)
    facts, brief_refs = recent_facts(store, symbol)
    seed = register_seed(symbol)
    context = register_context(symbol, baseline, previous, facts, seed=seed)
    rate = rate or (lambda ctx: run_structured(REGISTER_ROLE, RiskRegisterView, ctx, skill_slug=REGISTER_SKILL))
    view = rate(context)
    payload = {"entity": symbol, "items": apply_seed(view, seed), "seeded": bool(seed),
               "refreshed_with": refreshed_with or ",".join(baseline.get("baseline_refs") or []),
               "previous_ref": (previous or {}).get("projection_id", "")}
    envelope = build_envelope(
        role="fundamental_risk_register", payload=payload, scope=ProjectionScope(kind="entity", id=symbol),
        as_of=_now().isoformat(), input_refs=[*(baseline.get("baseline_refs") or []), *brief_refs,
                                              *([previous["projection_id"]] if previous else [])],
        supersedes_projection_id=(previous or {}).get("projection_id", ""),
        **execution_versions(REGISTER_ROLE, REGISTER_SKILL, template_source=__file__))
    store.save_task_projection_envelope(envelope)
    return envelope.projection_id


OFF_REGISTER = "清单外"
LINE_PREFIXES = ("thesis", "falsifier")


class HitItemsRejected(ValueError):
    """A material review named hit items outside the allowed vocabulary; the review is not published."""


def _label_and_text(hit: str) -> tuple[str, str]:
    head, sep, text = hit.replace("：", ":").partition(":")
    return (head.strip().lower(), text.strip()) if sep else ("", "")


def unregistered_hits(hit_items: list[str], register: dict | None, dim_keys=()) -> list[str]:
    """Hit items outside the four accepted forms (l1-model-layer-coverage 2.5, decided 2026-12-07):

    * a key of the company's current risk register;
    * a tracked expectation dimension of its thesis baseline (the earnings scorecard keys);
    * a thesis or falsifier line, written `thesis: …` / `falsifier: …`;
    * an off-register risk, written `清单外：…` with an explanation.
    """
    keys = {str(item.get("key", "")).strip() for item in ((register or {}).get("payload") or {}).get("items") or []}
    keys |= {str(key).strip() for key in dim_keys or ()}
    out = []
    for hit in hit_items:
        text = str(hit).strip()
        label, rest = _label_and_text(text)
        if text in keys or (rest and (label in LINE_PREFIXES or label == OFF_REGISTER)):
            continue
        out.append(hit)
    return out


def check_hit_items(symbol: str, hit_items: list[str], register: dict | None, dim_keys=()) -> None:
    """Reject the review when any hit item is outside the accepted forms, naming the keys that would be accepted."""
    bad = unregistered_hits(hit_items, register, dim_keys)
    if not bad:
        return
    keys = [str(item.get("key", "")) for item in ((register or {}).get("payload") or {}).get("items") or []]
    raise HitItemsRejected(
        f"{symbol} material review rejected: hit items {bad} are not register keys, expectation dimensions, "
        f"'thesis: …' / 'falsifier: …' lines or '{OFF_REGISTER}：…'. Register keys: {keys or '(none)'}; "
        f"dimensions: {list(dim_keys or []) or '(none)'}")


# --------------------------------------------------------------------------- material review


class MaterialReviewView(BaseModel):
    thesis_status: Literal["stable", "pressured", "falsified"]
    hit_items: list[str] = Field(default_factory=list, description=(
        "Each item exactly one of: a risk-register key; a tracked expectation dimension; 'thesis: <line>'; "
        "'falsifier: <line>'; '清单外：<what and why>'. Anything else rejects the review"))
    expectation_effect: Literal["quarterly_numbers", "risk_premium", "none"]
    direction: Literal[-1, 0, 1]
    magnitude: float = Field(ge=0.0, le=3.0, description="0 none … 3 thesis-changing")
    confidence: float = Field(ge=0.0, le=1.0)
    narrative: str = Field(default="", description="Chinese: the company-specific reading; no actions or sizes")
    unverified: list[str] = Field(default_factory=list)
    materiality_review: str = Field(default="", description="Start with agree / higher / lower, then the reason")


def components_for(brief_payload: dict, component_ids: list[str]) -> list[dict]:
    wanted = set(component_ids)
    return [c for c in brief_payload.get("event_components") or [] if c.get("component_id") in wanted]


def review_context(symbol: str, components: list[dict], facts: list[str], baseline: dict,
                   register: dict | None) -> str:
    comp_lines = "\n".join(
        f"- [{c.get('component_id')}] {c.get('content')}（重要性 {c.get('materiality')}，方向 {c.get('direction')}，"
        f"影响面 {c.get('scope')}；{c.get('rationale', '')}）" for c in components)
    cited = sorted({i for c in components for i in c.get("fact_indices") or [] if 0 <= i < len(facts)})
    fact_lines = "\n".join(f"[{i}] {facts[i]}" for i in cited) or "(no indexed facts)"
    items = "\n".join(f"- {i.get('key')}: {i.get('label')} — 证伪：{i.get('falsifier')}"
                      for i in ((register or {}).get("payload") or {}).get("items") or []) or "(no risk register)"
    return (f"Company: {symbol}\n\nMaterial event components to review:\n{comp_lines}\n\n"
            f"Facts they cite:\n{fact_lines}\n\n"
            f"Thesis narrative ({baseline.get('fiscal_label') or 'no baseline'}):\n{baseline.get('narrative') or '(none)'}\n"
            f"Tracked expectation dimensions: {', '.join(baseline.get('dim_keys') or []) or '(none)'}\n\n"
            f"Company risk register:\n{items}\n\n"
            "Judge only the company-specific part; the layer-wide part is the Layer analyst's.")


def run_material_pass(request, *, store=None, rate=None) -> dict:
    """One material review for `request.symbol` from the components named in `request.extra['component_refs']`."""
    from ...memory import get_store
    from ...workflow.read_scope import read_projection
    from ..base import execution_versions, run_structured
    from .routine import load_baseline

    store = store or get_store()
    symbol = request.symbol
    refs = [str(r) for r in request.extra.get("component_refs") or []]
    if not refs:
        raise ValueError("material review requires component_refs")
    # Each cited brief is read BY ID and must still be a published, usable brief of this company. Until the
    # 2026-11-16 replay the review demanded that the cited brief be the company's newest one, so a brief published
    # between the trigger and the run made the review fail outright.
    brief_ids = list(dict.fromkeys(r.split("#", 1)[0] for r in refs))
    facts: list[str] = []
    components: list[dict] = []
    for brief_id in brief_ids:
        brief = read_projection(store, consumer="fundamental", role="information_brief",
                                scope=ProjectionScope(kind="entity", id=symbol), projection_id=brief_id)
        if not brief:
            raise ValueError(f"cited brief {brief_id} is not a usable brief of {symbol}")
        payload = brief.get("payload") or {}
        offset = len(facts)
        facts += list(payload.get("fact_changes") or [])
        wanted = [r.split("#", 1)[1] for r in refs if r.startswith(brief_id + "#")]
        components += [{**c, "fact_indices": [i + offset for i in c.get("fact_indices") or []]}
                       for c in components_for(payload, wanted)]
    if not components:
        raise ValueError("none of the referenced components is in the cited briefs")
    baseline = load_baseline(store, symbol)
    register = latest_register(store, symbol)
    no_baseline = not (baseline.get("narrative") or baseline.get("dim_keys"))
    context = review_context(symbol, components, facts, baseline, register)
    rate = rate or (lambda ctx: run_structured(REVIEW_ROLE, MaterialReviewView, ctx, skill_slug=REVIEW_SKILL))
    view = rate(context)
    check_hit_items(symbol, view.hit_items, register, baseline.get("dim_keys") or [])
    now = _now()
    confidence = min(view.confidence, NO_BASELINE_CONFIDENCE_CAP) if no_baseline else view.confidence
    review = {"entity": symbol, "event": components[0].get("cluster_key", ""), "component_refs": refs,
              "thesis_status": view.thesis_status, "hit_items": view.hit_items,
              "expectation_effect": view.expectation_effect, "direction": view.direction,
              "magnitude": view.magnitude, "confidence": confidence, "narrative": view.narrative,
              "unverified": [*view.unverified, *(["无论点基线：信心上限 0.3"] if no_baseline else [])],
              "valid_until": (now + VALIDITY).isoformat(), "materiality_review": view.materiality_review,
              "no_baseline": no_baseline}
    from ..information.briefs import assert_no_advice

    assert_no_advice([view.narrative])
    envelope = build_envelope(
        role="fundamental_material_review", payload=review, scope=ProjectionScope(kind="entity", id=symbol),
        as_of=now.isoformat(), valid_until=review["valid_until"],
        input_refs=[*request.extra.get("input_refs", []), *brief_ids,
                    *(baseline.get("baseline_refs") or []), *([register["projection_id"]] if register else [])],
        **execution_versions(REVIEW_ROLE, REVIEW_SKILL, template_source=__file__))
    store.save_task_projection_envelope(envelope)
    return {"mode": "material", "symbol": symbol, "projection_id": envelope.projection_id,
            "summary": f"material review {view.thesis_status}, direction {view.direction}"}


def init_registers(store, symbols: list[str], *, apply: bool = False, rebuild: bool = False) -> dict:
    """One-time initialisation (tasks 4.1): a register for every target that has none (or every target with
    `rebuild`, which keeps the previous version as `previous_ref`). Dry-run by default."""
    missing = [s.upper() for s in symbols if rebuild or latest_register(store, s) is None]
    out = {"targets": len(symbols), "missing": missing, "requests": len(missing), "built": {}, "failed": {}}
    if not apply:
        return out
    for symbol in missing:
        try:
            out["built"][symbol] = build_register(store, symbol)
        except Exception as exc:  # noqa: BLE001 - one company failing does not stop the others
            out["failed"][symbol] = f"{type(exc).__name__}: {exc}"[:200]
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    from ...config import load_pead_global
    from ...memory import get_store

    parser = argparse.ArgumentParser(prog="python -m ats.agents.fundamental.material",
                                     description="初始化公司风险项（event-impact-routing 4.1）；默认只列出要建的标的与请求数")
    parser.add_argument("--init", action="store_true", help="为没有风险项的 PEAD target 建立风险项")
    parser.add_argument("--apply", action="store_true", help="真正调用模型并发布；不加只做 dry-run")
    parser.add_argument("--rebuild", action="store_true", help="已有风险项的也重建一版（保留上一版引用）")
    args = parser.parse_args(argv)
    if not args.init:
        parser.print_help()
        return 2
    targets = [str(s) for s in load_pead_global().get("targets", [])]
    print(json.dumps(init_registers(get_store(), targets, apply=args.apply, rebuild=args.rebuild),
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
