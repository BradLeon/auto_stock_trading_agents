"""L1 reading ledger: every L1 reading the claims declare, observed or not, for the layer report and the layer analyst.

Moved here from `data/sources/l1_lab_readings.py` (2026-12-13): the analysts may read data products, never a source
adapter (openspec workflow/architecture-guards). The deterministic readers stay in that module, because they are the
chain evidence engine's adapter; this one only lists what they and the other products returned, and why a reading is
missing. Nothing here calls a model.
"""

from __future__ import annotations

from ...schemas.chain import SeriesPoint
from ..sources import l1_lab_readings as readings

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
    quarters, trend = _safe(lambda: readings._revenue_series(products), ([], {}))
    revenue = readings.disclosure_revenue_points(products) if quarters else []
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
    competition = _safe(lambda: readings.lab_competition_points(products), [])
    by_key = {(p.series, p.entity): p for p in competition}
    from .ramp_ai_index import ramp_paid_adoption_snapshot, ramp_token_spend_share_series
    from .openrouter_rankings import (openrouter_author_share_series,
                                      openrouter_estimated_spend_share_series)

    spend = _safe(lambda: ramp_token_spend_share_series(products), {})
    spend_makers = {str(r.get("maker") or "") for r in spend.get("rows") or []}
    adoption = _safe(lambda: ramp_paid_adoption_snapshot(products, scope="adoption_overall_models"), {})
    adoption_vendors = {str(r.get("entity_id") or "") for r in adoption.get("rows") or []}
    routing = _safe(lambda: openrouter_author_share_series(products), {})
    routing_weeks = len(readings.weekly_run(routing.get("complete_periods") or routing.get("periods") or []))
    for entity, names in readings.LABS.items():
        label = names["label"]
        point = by_key.get(("ramp_token_spend_share", entity))
        source = "Ramp 企业 token 花费份额（付费份额，不是用量）"
        if point:
            rows.append(_from_point(four, f"{label} 企业付费份额", source, point))
        else:
            covered = spend.get("status") == "ok" and names["ramp_maker"] in spend_makers
            rows.append(_entry(four, f"{label} 企业付费份额", source, THIN if covered else UNCOVERED,
                               f"不足 {2 * readings.SHARE_WINDOW_WEEKS} 个连续完整周（间隔 7 天）" if covered else "Ramp 没有该厂商的花费份额行",
                               entity))
        point = by_key.get(("ramp_vendor_adoption", entity))
        source = "Ramp 按厂商的企业付费采用率（不是市场份额）"
        if point:
            rows.append(_from_point(four, f"{label} 企业付费采用率", source, point))
        else:
            covered = adoption.get("status") == "ok" and names["ramp_vendor"] in adoption_vendors
            rows.append(_entry(four, f"{label} 企业付费采用率", source, THIN if covered else UNCOVERED,
                               f"不足 {readings.ADOPTION_LOOKBACK_MONTHS + 1} 个月" if covered else "Ramp 没有该厂商的采用率行",
                               entity))
        point = by_key.get(("openrouter_author_share", entity))
        source = "OpenRouter token 份额（开发者路由用量，不是收入）"
        rows.append(_from_point(four, f"{label} 路由份额", source, point) if point else _entry(
            four, f"{label} 路由份额", source, THIN if routing.get("status") == "ok" else UNCOVERED,
            f"只有 {routing_weeks} 个连续完整周，需 {2 * readings.SHARE_WINDOW_WEEKS} 个", entity))
        point = by_key.get(("benchmark_leads", entity))
        source = "前沿评测矩阵（只计第三方评测；能力代理）"
        rows.append(_from_point(four, f"{label} 评测领先", source, point) if point else _entry(
            four, f"{label} 评测领先", source, THIN,
            f"与 {readings.LEAD_LOOKBACK_DAYS} 天前同口径可比的评测不足 {readings.MIN_COMMON_BENCHMARKS} 项", entity))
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
    economics = {p.series: p for p in _safe(lambda: readings.unit_economics_points(products), [])}
    from .gpu_rental_price import rental_price

    rental = {str(item.get("gpu_model")): item for item in
              (_safe(lambda: rental_price(products), {}).get("series") or [])}
    for model in readings.GPU_MODELS:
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
    # TODO(ant-data-followups 4.1-4.4): the four rows below are shown, never observed, until their history is long
    # enough -- flagship price (~2027-01-26, 60 days of listed prices), estimated spend share (same date, above),
    # cost per capability (needs a compliant per-task cost source) and commitment coverage (3 comparable periods).
    # When a reader is added, emit its SeriesPoint from unit_economics_points / lab_competition_points and let the
    # ledger row pick it up like the observed rows above.
    from .openrouter_rankings import openrouter_model_price_series

    prices = _safe(lambda: openrouter_model_price_series(products, author="anthropic"), {})
    start = str(prices.get("price_history_start") or "")
    rows.append(_entry(five, "旗舰模型标价", "OpenRouter 挂牌价（标价，不是成交价）", THIN if start else UNCOVERED,
                       (f"标价自 {start} 起采集，需满 {PRICE_HISTORY_DAYS} 天才判方向" if start else "没有标价数据")))
    rows.append(_entry(five, "单位能力成本", "评测成本（每任务或整套）", UNCOVERED,
                       "Artificial Analysis 没有合规的每任务成本出口；非 AA 来源的成本随成绩保存，尚不足以成序列"))
    disclosed = readings._disclosure_rows(products)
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
            from . import get_data_products

            products = get_data_products()
        return render_reading_ledger(reading_ledger(products))
    except Exception:  # noqa: BLE001 -- the ledger is context; a failure must not stop the layer review
        import logging

        logging.getLogger(__name__).warning("reading ledger %s unavailable", name, exc_info=True)
        return ""
