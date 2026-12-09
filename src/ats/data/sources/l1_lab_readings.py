"""Deterministic L1 readings for the frontier-lab claims that no evidence observer covers.

Three readers, each turning admitted data products into interpreted `SeriesPoint`s (speaker, concept, direction,
re-checkable evidence line) for the governed-observer source adapter:

    disclosure_revenue_points   Anthropic's own quarterly revenue (424B4 / S-1), the company-disclosed series of
                                `ai_frontier_labs_commercialization` -- kept apart from Sacra / TickerTrends estimates
    lab_competition_points      the cross-section `ai_frontier_lab_relative_strength`: Anthropic / OpenAI / Google on
                                enterprise paid adoption (Ramp), developer routing (OpenRouter), capability leads
                                (frontier benchmark matrix) and revenue direction
    unit_economics_points       `ai_model_unit_economics`: GPU rental prices and Anthropic's disclosed cost ratios

Rules shared with the observers: no reading without enough comparable history (a gap is not "flat"); values and
periods come from the products, never invented or interpolated; a third-party estimate is never relabelled as a
company disclosure.  Nothing here calls a model.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ...schemas.chain import SeriesPoint

# cohort entity -> how each product names it
LABS = {
    "ANTHROPIC": {"ramp_maker": "Anthropic", "ramp_vendor": "RAMP_VENDOR:ANTHROPIC", "openrouter": "anthropic",
                  "lab_id": "ANTHROPIC", "label": "Anthropic"},
    "OPENAI": {"ramp_maker": "OpenAI", "ramp_vendor": "RAMP_VENDOR:OPENAI", "openrouter": "openai",
               "lab_id": "OPENAI", "label": "OpenAI"},
    "GOOG": {"ramp_maker": "Google", "ramp_vendor": "RAMP_VENDOR:GOOGLE", "openrouter": "google",
             "lab_id": "GOOGLE", "label": "Google"},
}
# Background labs: shown in evidence lines for context, never given a reading.
BACKGROUND_LABS = {"XAI": "xAI", "DEEPSEEK": "DeepSeek"}

SHARE_WINDOW_WEEKS = 4            # mean of the last 4 complete weeks against the 4 before
SHARE_CHANGE_THRESHOLD = 0.10     # relative change of the 4-week mean that counts as a move
ADOPTION_LOOKBACK_MONTHS = 3
ADOPTION_CHANGE_PP = 1.0          # vendor adoption share change (pp over 3 months) that counts as a move
LEAD_LOOKBACK_DAYS = 28
MIN_COMMON_BENCHMARKS = 3         # leads are only compared on benchmarks comparable at both dates
GPU_MODELS = ("nvidia-h100", "nvidia-h200", "nvidia-b200")
DISCLOSURE_ENTITY = "ANT"         # company_disclosure_metrics is keyed by the security code


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _manifest_id(result: dict[str, Any]) -> str:
    manifest = result.get("manifest") or {}
    return str(manifest.get("snapshot_id") or manifest.get("manifest_id") or "")


def _direction(rate: float | None, threshold: float) -> str:
    if rate is None:
        return ""
    return "up" if rate >= threshold else "down" if rate <= -threshold else "flat"


def _window_change(values: list[tuple[str, float]], weeks: int = SHARE_WINDOW_WEEKS
                   ) -> tuple[float, float, float | None] | None:
    """(previous mean, latest mean, relative change) over two adjacent windows; None without 2 full windows."""
    if len(values) < 2 * weeks:
        return None
    latest = [v for _, v in values[-weeks:]]
    previous = [v for _, v in values[-2 * weeks:-weeks]]
    now, before = sum(latest) / weeks, sum(previous) / weeks
    return before, now, ((now - before) / before) if before else None


def _quarter_label(day: str) -> str:
    year, month = day[:4], int(day[5:7])
    return f"{year}Q{(month - 1) // 3 + 1}"


def _quarterly(rows: list[dict], metric: str) -> list[dict]:
    """Quarterly values of one metric: stated quarters first, then quarters that follow by subtraction from stated
    year-to-date or annual totals of the same fiscal year (marked `derived`).  Nothing is interpolated."""
    picked = [r for r in rows if r.get("metric") == metric and not r.get("bucket")]
    by_basis = {(str(r["period"]), str(r["period_basis"])): float(r["value"]) for r in picked
                if r.get("value") is not None}
    out: dict[str, dict] = {}
    for (period, basis), value in by_basis.items():
        if basis == "quarter":
            out[period] = {"period": period, "value": value, "derived": ""}
    for (period, basis), value in by_basis.items():
        year = period[:4]
        earlier = {"ytd_9m": (f"{year}-06-30", "ytd_6m"), "annual": (f"{year}-09-30", "ytd_9m"),
                   "ytd_6m": (f"{year}-03-31", "quarter")}.get(basis)
        if earlier is None or period in out or earlier not in by_basis:
            continue
        out[period] = {"period": period, "value": value - by_basis[earlier],
                       "derived": f"{basis} − {earlier[1]}"}
    return [out[p] for p in sorted(out)]


def _trend(points: list[dict]) -> dict[str, Any]:
    """The frontier-revenue trend rule (frontier_labs_revenue_trend/v1) applied to dated values."""
    from ..products.frontier_ai_labs_revenue import revenue_trend

    records = [{"period_start": p["period"], "period_end": p["period"], "period": p["period"],
                "value_usd": p["value"]} for p in points]
    return revenue_trend(records, quality={})


_TREND_DIRECTION = {"expanding": "up", "contracting": "down", "stable": "flat", "mixed": "flat"}


def _disclosure_rows(products) -> list[dict]:
    from ..products import company_disclosure_metrics

    try:
        return company_disclosure_metrics.series(products.structured, DISCLOSURE_ENTITY)
    except Exception:  # noqa: BLE001 -- an undeclared issuer or empty ledger is a gap, not an error
        return []


# --------------------------------------------------------------------------- #
# ② company-disclosed revenue (task 5.1)
# --------------------------------------------------------------------------- #
def _revenue_series(products) -> tuple[list[dict], dict[str, Any]]:
    quarters = _quarterly(_disclosure_rows(products), "revenue.total")
    return quarters, (_trend(quarters) if quarters else {})


def disclosure_revenue_points(products, *, concept: str = "frontier_revenue_scale_trend",
                              series: str = "revenue_anthropic_disclosed") -> list[SeriesPoint]:
    quarters, trend = _revenue_series(products)
    direction = _TREND_DIRECTION.get(str(trend.get("status") or ""))
    if not quarters or direction is None:
        return []
    last = quarters[-1]
    growth = (last["value"] / quarters[-2]["value"] - 1) if len(quarters) > 1 and quarters[-2]["value"] else None
    path = " → ".join(f"{_quarter_label(q['period'])} {q['value'] / 1e9:.2f}" for q in quarters[-4:])
    span = (f"{_quarter_label(last['period'])} Anthropic 季度收入 {last['value'] / 1e9:.2f} USD bn"
            f"{f'，环比 {growth * 100:+.0f}%' if growth is not None else ''}；近四季 {path}（USD bn）；"
            f"口径：公司披露（424B4 / S-1，审计前季度数）；可比 {trend.get('comparable_point_count')} 个季度，"
            f"趋势 {trend.get('status')}；与第三方估算的年化运行率分开，不拼接")
    return [SeriesPoint(period=last["period"], series=series, value=round(last["value"] / 1e9, 3), unit="USD bn",
                        entity="ANTHROPIC", source_entity="ANTHROPIC", stance="incumbent",
                        observation_type="reported_actual", concept=concept, direction=direction,
                        evidence_span=span)]


# --------------------------------------------------------------------------- #
# ④ cross-section: Anthropic / OpenAI / Google
# --------------------------------------------------------------------------- #
def _ramp_spend_share(products) -> list[SeriesPoint]:
    from ..products.ramp_ai_index import ramp_token_spend_share_series

    result = ramp_token_spend_share_series(products)
    if result.get("status") != "ok":
        return []
    weeks = sorted(result.get("periods") or [])
    table: dict[str, dict[str, float]] = {}
    for row in result["rows"]:
        if row.get("value") is not None:
            table.setdefault(str(row.get("maker") or ""), {})[str(row["period"])] = float(row["value"])
    background = "、".join(f"{label} {table.get(label, {}).get(weeks[-1], 0):.1f}%"
                          for label in BACKGROUND_LABS.values() if weeks and weeks[-1] in table.get(label, {}))
    points = []
    for entity, names in LABS.items():
        series = [(week, table[names["ramp_maker"]][week]) for week in weeks
                  if week in table.get(names["ramp_maker"], {})]
        series = series[-2 * SHARE_WINDOW_WEEKS:]
        if len(series) < 2 * SHARE_WINDOW_WEEKS or series[-1][0] != weeks[-1]:
            continue
        window = _window_change(series)
        if window is None:
            continue
        before, now, rate = window
        direction = _direction(rate, SHARE_CHANGE_THRESHOLD)
        if not direction:
            continue
        span = (f"{weeks[-1]} 周 Ramp 企业 token 花费份额 {names['ramp_maker']} {series[-1][1]:.1f}%；"
                f"近 4 周均值 {now:.1f}% vs 前 4 周 {before:.1f}%（{(rate or 0) * 100:+.0f}%）；"
                f"同周背景：{background or '无'}；只覆盖接入 Ramp Token Spend 的企业，是付费份额不是用量")
        points.append(SeriesPoint(period=weeks[-1], series="ramp_token_spend_share", value=round(now, 3),
                                  unit="percent", entity=entity, source_entity="RAMP_AI_INDEX", stance="customer",
                                  observation_type="reported_actual", concept="enterprise_paid_adoption_share",
                                  direction=direction, evidence_span=span, snapshot_id=_manifest_id(result)))
    return points


def _ramp_vendor_adoption(products) -> list[SeriesPoint]:
    from ..products.ramp_ai_index import ramp_paid_adoption_snapshot

    result = ramp_paid_adoption_snapshot(products, scope="adoption_overall_models")
    if result.get("status") != "ok":
        return []
    points = []
    for entity, names in LABS.items():
        rows = sorted(((str(r["period"]), float(r["value"])) for r in result["rows"]
                       if r.get("entity_id") == names["ramp_vendor"] and r.get("value") is not None))
        if len(rows) <= ADOPTION_LOOKBACK_MONTHS:
            continue                                   # Google has no vendor row: no reading, not zero
        (then, before), (period, now) = rows[-1 - ADOPTION_LOOKBACK_MONTHS], rows[-1]
        change = now - before
        direction = "up" if change >= ADOPTION_CHANGE_PP else "down" if change <= -ADOPTION_CHANGE_PP else "flat"
        span = (f"{period[:7]} Ramp 按厂商的企业付费采用率 {names['ramp_maker']} {now:.1f}%（{then[:7]} 为 "
                f"{before:.1f}%，3 个月 {change:+.1f}pp）；分母是 Ramp 网络里的美国企业，多家可同时上升，"
                f"不是市场份额")
        points.append(SeriesPoint(period=period[:7], series="ramp_vendor_adoption", value=round(now, 3),
                                  unit="percent", entity=entity, source_entity="RAMP_AI_INDEX", stance="customer",
                                  observation_type="reported_actual", concept="enterprise_paid_adoption_share",
                                  direction=direction, evidence_span=span, snapshot_id=_manifest_id(result)))
    return points


def _openrouter_share(products) -> list[SeriesPoint]:
    from ..products.openrouter_rankings import openrouter_author_share_series

    result = openrouter_author_share_series(products)
    if result.get("status") != "ok":
        return []
    complete = set(result.get("complete_periods") or result.get("periods") or [])
    table: dict[str, dict[str, float]] = {}
    for row in result["rows"]:
        if str(row["period"]) in complete:
            table.setdefault(str(row["author"]), {})[str(row["period"])] = float(row["share"])
    weeks = sorted(complete)
    if not weeks:
        return []
    background = "、".join(f"{label} {table.get(label.lower(), {}).get(weeks[-1], 0) * 100:.1f}%"
                          for label in ("xAI", "DeepSeek") if weeks[-1] in table.get(label.lower(), {}))
    points = []
    for entity, names in LABS.items():
        series = [(week, table.get(names["openrouter"], {}).get(week, 0.0)) for week in weeks][-2 * SHARE_WINDOW_WEEKS:]
        window = _window_change(series)
        if window is None:
            continue
        before, now, rate = window
        direction = _direction(rate, SHARE_CHANGE_THRESHOLD)
        if not direction:
            continue
        span = (f"{weeks[-1]} 周 OpenRouter token 份额 {names['label']} {series[-1][1] * 100:.2f}%；"
                f"近 4 周均值 {now * 100:.2f}% vs 前 4 周 {before * 100:.2f}%（{(rate or 0) * 100:+.0f}%）；"
                f"同周背景：{background or '无'}；分母含大量低价模型的路由量，份额会被低价模型放大；"
                f"是开发者路由用量，不是收入")
        points.append(SeriesPoint(period=weeks[-1], series="openrouter_author_share", value=round(now * 100, 4),
                                  unit="percent", entity=entity, source_entity="OPENROUTER", stance="customer",
                                  observation_type="reported_actual", concept="developer_routing_share",
                                  direction=direction, evidence_span=span, snapshot_id=_manifest_id(result)))
    return points


def _leads(matrix: dict[str, Any]) -> dict[tuple[str, str], str]:
    """(benchmark, comparability group) -> leading lab, third-party scores only, at least two labs scored."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in matrix.get("matrix") or []:
        if row.get("score") is None or row.get("source_type") != "third_party_evaluation":
            continue                                   # self-reported results never count as a lead
        groups.setdefault((str(row["benchmark_id"]), str(row.get("comparability_group") or "")), []).append(row)
    out = {}
    for key, rows in groups.items():
        if len({r["lab_id"] for r in rows}) >= 2:
            out[key] = str(max(rows, key=lambda r: float(r["score"]))["lab_id"])
    return out


def _capability_leads(products) -> list[SeriesPoint]:
    from ..products.frontier_ai_capability import capability_matrix

    current = capability_matrix(products)
    if current.get("status") != "ok":
        return []
    # Dated by the newest third-party score, not by the run: the evidence line (and so the judgement cache) must
    # stay the same until a score actually changes.
    scored = [str(r.get("known_at") or "") for r in current.get("matrix") or []
              if r.get("score") is not None and r.get("source_type") == "third_party_evaluation"]
    if not max(scored, default=""):
        return []
    anchor = datetime.fromisoformat(max(scored).replace("Z", "+00:00"))
    previous = capability_matrix(products, as_of=anchor - timedelta(days=LEAD_LOOKBACK_DAYS))
    if previous.get("status") != "ok":
        return []
    leads_now, leads_then = _leads(current), _leads(previous)
    common = sorted(set(leads_now) & set(leads_then))
    if len(common) < MIN_COMMON_BENCHMARKS:
        return []                                      # coverage changed too much to compare like for like
    best_aa = _aa_best(products)
    period = anchor.date().isoformat()
    points = []
    for entity, names in LABS.items():
        lab = names["lab_id"]
        won = sorted(b for (b, _), leader in leads_now.items() if leader == lab)
        same_now = sum(1 for key in common if leads_now[key] == lab)
        same_then = sum(1 for key in common if leads_then[key] == lab)
        direction = "up" if same_now > same_then else "down" if same_now < same_then else "flat"
        aa = best_aa.get(lab)
        aa_text = f"；AA 智能指数最佳模型 {aa[0]} {aa[1]:g}（第 {aa[2]} 名）" if aa else ""
        span = (f"{period} 前沿评测矩阵（只计第三方评测，至少两家有分）：{names['label']} 在 {len(leads_now)} 个可比评测中领先 "
                f"{len(won)} 项（{'、'.join(won) or '无'}）；与 {LEAD_LOOKBACK_DAYS} 天前同口径的 {len(common)} 项比较："
                f"{same_then} → {same_now}{aa_text}；只在单一评测领先不算能力领先；评测是能力代理，不是综合排名")
        points.append(SeriesPoint(period=period, series="benchmark_leads", value=float(len(won)), unit="benchmarks",
                                  entity=entity, source_entity="FRONTIER_BENCHMARKS", stance="regulator",
                                  observation_type="research", concept="capability_leadership",
                                  direction=direction, evidence_span=span))
    return points


def _aa_best(products) -> dict[str, tuple[str, float, int]]:
    """lab -> (best model, intelligence index, rank among labs' best models); {} when AA has no data."""
    from ..products.artificial_analysis_indices import model_indices

    try:
        packet = model_indices(products)
    except Exception:  # noqa: BLE001 -- context only
        return {}
    best: dict[str, tuple[str, float]] = {}
    for row in packet.get("rows") or []:
        score = row.get("intelligence_index")
        if score is None:
            continue
        lab = str(row.get("lab_id") or "").upper()
        if lab and (lab not in best or float(score) > best[lab][1]):
            best[lab] = (str(row.get("model_name") or row.get("model_id")), float(score))
    ordered = sorted(best, key=lambda lab: -best[lab][1])
    return {lab: (best[lab][0], best[lab][1], ordered.index(lab) + 1) for lab in best}


def _revenue_direction(products) -> list[SeriesPoint]:
    points = disclosure_revenue_points(products, concept="revenue_growth_direction",
                                       series="revenue_direction_anthropic")
    # OpenAI has no company disclosure: its direction is the third-party revenue cell the commercialization
    # observer already judged, quoted with its source so it is never read as a company figure.
    from . import governed_observer

    packet = governed_observer._observe(governed_observer.COMMERCIALIZATION)
    if packet.get("status") == "ok":
        for point in governed_observer.commercialization_points(packet):
            if point.entity == "OPENAI" and point.concept == "frontier_revenue_scale_trend":
                points.append(point.model_copy(update={"concept": "revenue_growth_direction",
                                                       "series": "revenue_direction_openai"}))
    # GOOG: Gemini is not reported separately and the Google Cloud segment is not collected yet -- no reading.
    return points


def lab_competition_points(products) -> list[SeriesPoint]:
    return (_ramp_spend_share(products) + _ramp_vendor_adoption(products) + _openrouter_share(products)
            + _capability_leads(products) + _revenue_direction(products))


# --------------------------------------------------------------------------- #
# ⑤ unit economics
# --------------------------------------------------------------------------- #
def _gpu_rental(products) -> list[SeriesPoint]:
    from ..products.gpu_rental_price import rental_price

    packet = rental_price(products)
    points = []
    for item in packet.get("series") or []:
        if item.get("gpu_model") not in GPU_MODELS:
            continue
        trend = item.get("trend") or {}
        latest = item.get("latest") or {}
        if trend.get("status") != "ok" or trend.get("thin_sample") or latest.get("price") is None:
            continue
        direction = {"up": "up", "down": "down"}.get(str(trend.get("direction") or ""), "flat")
        changes = "、".join(f"{c * 100:+.1f}%" for c in trend.get("monthly_changes") or [])
        span = (f"{latest.get('week')} 周 {item['gpu_model']} 按需挂牌租价中位数 {latest['price']:.2f} USD/GPU·小时"
                f"（{latest.get('provider_count')} 家提供方）；{'、'.join(trend.get('months') or [])} 月度变化 "
                f"{changes}，方向 {trend.get('direction')}；挂牌价不是成交价，也不是长约价")
        points.append(SeriesPoint(period=str(latest.get("week") or ""), series=f"gpu_rent_{item['gpu_model']}",
                                  value=float(latest["price"]), unit="USD per GPU-hour", entity="GPU_RENTAL_INDEX",
                                  stance="supplier", observation_type="reported_actual",
                                  concept="compute_input_cost", direction=direction, evidence_span=span))
    return points


def _ratio_points(products) -> list[SeriesPoint]:
    rows = _disclosure_rows(products)
    revenue = {q["period"]: q["value"] for q in _quarterly(rows, "revenue.total")}
    points = []
    for metric, series, label, note, basis in (
            ("compute.total_expense", "compute_to_revenue", "算力费用率（算力费用 ÷ 收入）",
             "算力费用含训练与推理，不是营业成本", "由公司披露的算力费用与收入计算，不是毛利"),
            ("expense.cost_of_revenue", "gross_margin_proxy", "毛利代理（1 − 营业成本 ÷ 收入）",
             "营业成本按年初至今数相减得到的季度只在能相减时列出", "是代理，不是公司披露的毛利")):
        quarters = [q for q in _quarterly(rows, metric) if revenue.get(q["period"])]
        values = [{"period": q["period"], "derived": q["derived"],
                   "value": (q["value"] / revenue[q["period"]]) if series == "compute_to_revenue"
                   else 1 - q["value"] / revenue[q["period"]]} for q in quarters]
        trend = _trend(values) if values else {}
        direction = _TREND_DIRECTION.get(str(trend.get("status") or ""))
        if direction is None:
            continue
        missing = [_quarter_label(p) for p in sorted(revenue) if p not in {v["period"] for v in values}]
        path = " → ".join(f"{_quarter_label(v['period'])} {v['value'] * 100:.0f}%" for v in values[-5:])
        span = (f"{_quarter_label(values[-1]['period'])} Anthropic {label} {values[-1]['value'] * 100:.1f}%；"
                f"{path}；趋势 {trend.get('status')}；{note}"
                f"{f'；无单季数据：{chr(12289).join(missing)}' if missing else ''}；{basis}")
        points.append(SeriesPoint(period=values[-1]["period"], series=series,
                                  value=round(values[-1]["value"] * 100, 2), unit="percent", entity="ANTHROPIC",
                                  source_entity="ANTHROPIC", stance="incumbent", observation_type="reported_actual",
                                  concept="lab_margin_proxy", direction=direction, evidence_span=span))
    return points


def unit_economics_points(products) -> list[SeriesPoint]:
    return _gpu_rental(products) + _ratio_points(products)


# --------------------------------------------------------------------------- #
# reading ledger: every L1 reading, observed or not, for the report and the analyst (task 6.3)
# --------------------------------------------------------------------------- #
OBSERVED, THIN, UNCOVERED, NO_INPUT = "出观测", "历史不足", "未覆盖", "缺输入"
PRICE_HISTORY_DAYS = 60           # flagship price direction needs this much listed-price history


def _entry(claim: str, item: str, source: str, status: str, reading: str, entity: str = "") -> dict[str, str]:
    return {"claim": claim, "item": item, "entity": entity, "source": source, "status": status,
            "reading": reading}


def _from_point(claim: str, item: str, source: str, point: SeriesPoint) -> dict[str, str]:
    return _entry(claim, item, source, OBSERVED, f"{point.evidence_span}（方向 {point.direction}）", point.entity)


def _safe(call, default):
    try:
        return call()
    except Exception:  # noqa: BLE001 -- a product that cannot answer is a gap in the ledger, not a crash
        return default


def reading_ledger(products) -> list[dict[str, str]]:
    """One row per L1 reading the claims ②④⑤ declare, including the ones that produced no observation.

    A reading without an observation says WHY (history too short, source does not cover it, input missing), so the
    report and the analyst never read silence as "flat".  Proxies are named as proxies in `source`.
    """
    rows: list[dict[str, str]] = []
    two, four, five = "② 商业化兑现", "④ 三家相对强弱", "⑤ 单位经济"

    # ② company-disclosed revenue, kept apart from third-party estimates
    quarters, trend = _safe(lambda: _revenue_series(products), ([], {}))
    revenue = disclosure_revenue_points(products) if quarters else []
    source = "公司披露（424B4 / S-1）"
    if revenue:
        rows.append(_from_point(two, "Anthropic 季度收入", source, revenue[0]))
    elif not quarters:
        rows.append(_entry(two, "Anthropic 季度收入", source, NO_INPUT, "公司披露指标库没有可用的季度收入", "ANTHROPIC"))
    else:
        rows.append(_entry(two, "Anthropic 季度收入", source, THIN,
                           f"只有 {len(quarters)} 个可比季度（{trend.get('reason') or trend.get('status')}），"
                           f"不足以判趋势；不出观测", "ANTHROPIC"))

    # ④ cross-section
    competition = _safe(lambda: lab_competition_points(products), [])
    by_key = {(p.series, p.entity): p for p in competition}
    from ..products.ramp_ai_index import ramp_paid_adoption_snapshot, ramp_token_spend_share_series
    from ..products.openrouter_rankings import (openrouter_author_share_series,
                                                openrouter_estimated_spend_share_series)

    spend = _safe(lambda: ramp_token_spend_share_series(products), {})
    spend_makers = {str(r.get("maker") or "") for r in spend.get("rows") or []}
    adoption = _safe(lambda: ramp_paid_adoption_snapshot(products, scope="adoption_overall_models"), {})
    adoption_vendors = {str(r.get("entity_id") or "") for r in adoption.get("rows") or []}
    routing = _safe(lambda: openrouter_author_share_series(products), {})
    routing_weeks = len(routing.get("complete_periods") or routing.get("periods") or [])
    for entity, names in LABS.items():
        label = names["label"]
        point = by_key.get(("ramp_token_spend_share", entity))
        source = "Ramp 企业 token 花费份额（付费份额，不是用量）"
        if point:
            rows.append(_from_point(four, f"{label} 企业付费份额", source, point))
        else:
            covered = spend.get("status") == "ok" and names["ramp_maker"] in spend_makers
            rows.append(_entry(four, f"{label} 企业付费份额", source, THIN if covered else UNCOVERED,
                               f"不足 {2 * SHARE_WINDOW_WEEKS} 个完整周" if covered else "Ramp 没有该厂商的花费份额行",
                               entity))
        point = by_key.get(("ramp_vendor_adoption", entity))
        source = "Ramp 按厂商的企业付费采用率（不是市场份额）"
        if point:
            rows.append(_from_point(four, f"{label} 企业付费采用率", source, point))
        else:
            covered = adoption.get("status") == "ok" and names["ramp_vendor"] in adoption_vendors
            rows.append(_entry(four, f"{label} 企业付费采用率", source, THIN if covered else UNCOVERED,
                               f"不足 {ADOPTION_LOOKBACK_MONTHS + 1} 个月" if covered else "Ramp 没有该厂商的采用率行",
                               entity))
        point = by_key.get(("openrouter_author_share", entity))
        source = "OpenRouter token 份额（开发者路由用量，不是收入）"
        rows.append(_from_point(four, f"{label} 路由份额", source, point) if point else _entry(
            four, f"{label} 路由份额", source, THIN if routing.get("status") == "ok" else UNCOVERED,
            f"只有 {routing_weeks} 个完整周，需 {2 * SHARE_WINDOW_WEEKS} 个", entity))
        point = by_key.get(("benchmark_leads", entity))
        source = "前沿评测矩阵（只计第三方评测；能力代理）"
        rows.append(_from_point(four, f"{label} 评测领先", source, point) if point else _entry(
            four, f"{label} 评测领先", source, THIN,
            f"与 {LEAD_LOOKBACK_DAYS} 天前同口径可比的评测不足 {MIN_COMMON_BENCHMARKS} 项", entity))
        series = {"ANTHROPIC": "revenue_direction_anthropic", "OPENAI": "revenue_direction_openai"}.get(entity, "")
        point = by_key.get((series, entity)) if series else None
        source = {"ANTHROPIC": "公司披露（424B4 / S-1）", "OPENAI": "第三方估算（Sacra / TickerTrends）"}.get(
            entity, "—")
        if point:
            rows.append(_from_point(four, f"{label} 收入方向", source, point))
        elif entity == "GOOG":
            rows.append(_entry(four, f"{label} 收入方向", source, UNCOVERED,
                               "Gemini 收入不单独披露，Google Cloud 分部数据尚未采集", entity))
        else:
            rows.append(_entry(four, f"{label} 收入方向", source, THIN, "收入序列不足以判趋势", entity))
    estimate = _safe(lambda: openrouter_estimated_spend_share_series(products, author="anthropic"), {})
    weeks = [w for w in estimate.get("weeks") or [] if w.get("status") == "estimated"]
    rows.append(_entry(four, "OpenRouter 估算花费份额", "OpenRouter 用量 × 标价（估算，不是收入）", THIN,
                       (f"已有 {len(weeks)} 个估算周（最新 {weeks[-1]['period']}），只展示，不出方向观测"
                        if weeks else f"价格自 {estimate.get('price_history_start') or '—'} 起采集，尚无完整估算周")))

    # ⑤ unit economics
    economics = {p.series: p for p in _safe(lambda: unit_economics_points(products), [])}
    from ..products.gpu_rental_price import rental_price

    rental = {str(item.get("gpu_model")): item for item in
              (_safe(lambda: rental_price(products), {}).get("series") or [])}
    for model in GPU_MODELS:
        source = "GPU 按需挂牌租价中位数（挂牌价，不是成交价或长约价）"
        point = economics.get(f"gpu_rent_{model}")
        if point:
            rows.append(_from_point(five, f"{model} 租价", source, point))
            continue
        item = rental.get(model)
        trend = (item or {}).get("trend") or {}
        rows.append(_entry(five, f"{model} 租价", source, THIN if item else UNCOVERED,
                           (f"样本不足（{trend.get('status') or 'thin_sample'}）" if item else "租价数据没有该型号"),
                           "GPU_RENTAL_INDEX"))
    for series, item, source in (
            ("compute_to_revenue", "Anthropic 算力费用率", "由公司披露的算力费用与收入计算"),
            ("gross_margin_proxy", "Anthropic 毛利代理", "代理：1 − 营业成本 ÷ 收入（不是公司披露的毛利）")):
        point = economics.get(series)
        rows.append(_from_point(five, item, source, point) if point else _entry(
            five, item, source, THIN, "可比季度不足以判趋势；不出观测", "ANTHROPIC"))
    # TODO(l1-model-layer-coverage 6.2): the four rows below are shown, never observed, until their history is long
    # enough -- flagship price (~2027-01-26, 60 days of listed prices), estimated spend share (same date, above),
    # cost per capability (needs a compliant per-task cost source) and commitment coverage (3 comparable periods).
    # When a reader is added, emit its SeriesPoint from unit_economics_points / lab_competition_points and let the
    # ledger row pick it up like the observed rows above.
    from ..products.openrouter_rankings import openrouter_model_price_series

    prices = _safe(lambda: openrouter_model_price_series(products, author="anthropic"), {})
    start = str(prices.get("price_history_start") or "")
    rows.append(_entry(five, "旗舰模型标价", "OpenRouter 挂牌价（标价，不是成交价）", THIN if start else UNCOVERED,
                       (f"标价自 {start} 起采集，需满 {PRICE_HISTORY_DAYS} 天才判方向" if start else "没有标价数据")))
    rows.append(_entry(five, "单位能力成本", "评测成本（每任务或整套）", UNCOVERED,
                       "Artificial Analysis 没有合规的每任务成本出口；非 AA 来源的成本随成绩保存，尚不足以成序列"))
    disclosed = _disclosure_rows(products)
    rpo = sorted({str(r["period"]) for r in disclosed if r.get("metric") == "rpo.total"})
    commit = sorted({str(r["period"]) for r in disclosed if r.get("metric") == "commitments.total"})
    rows.append(_entry(five, "承诺覆盖（RPO ÷ 承诺付款）", "公司披露（424B4）", THIN if rpo and commit else NO_INPUT,
                       (f"RPO {len(rpo)} 期、承诺付款 {len(commit)} 期，同期可比 {len(set(rpo) & set(commit))} 期；"
                        f"需 3 期" if rpo or commit else "公司披露指标库没有 RPO 或承诺付款"), "ANTHROPIC"))
    return rows


def render_reading_ledger(rows: list[dict[str, str]]) -> str:
    """Markdown block: sources stay in separate rows, proxies are named, gaps say why."""
    if not rows:
        return ""
    observed = sum(1 for r in rows if r["status"] == OBSERVED)
    lines = ["## L1 读数台账（各来源分开列出，不跨来源合成）",
             f"共 {len(rows)} 项读数，{observed} 项出观测；其余写明原因——历史不足、未覆盖、缺输入都**不是持平**，"
             "不得当作持平或零解读。标"
             "「代理」的是推算值，不是公司披露值。", "",
             "| 命题 | 读数 | 来源与口径 | 状态 | 本期读数 |", "|---|---|---|---|---|"]
    for r in rows:
        reading = r["reading"].replace("|", "/").replace("\n", " ")
        lines.append(f"| {r['claim']} | {r['item']} | {r['source']} | {r['status']} | {reading} |")
    return "\n".join(lines)


def ledger_block(name: str, products=None) -> str:
    """The rendered ledger a layer declares (`SectorLayer.reading_ledger`), or "" when none or unreadable."""
    if name != "l1_lab_readings":
        return ""
    try:
        if products is None:
            from ..products import get_data_products

            products = get_data_products()
        return render_reading_ledger(reading_ledger(products))
    except Exception:  # noqa: BLE001 -- the ledger is context; a failure must not stop the layer review
        import logging

        logging.getLogger(__name__).warning("reading ledger %s unavailable", name, exc_info=True)
        return ""
