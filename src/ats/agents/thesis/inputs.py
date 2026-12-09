"""Production inputs of the thesis monitor: governed data products, the release registry and the risk calendar.

Only governed data is read (spec `agent/thesis-monitor`): no analyst projection, no account data.  The readings
follow the owner-signed ANT indicator check (`scripts/ant_indicator_check.py`, `ant-data-onboarding` 13.2–13.8);
that script stays independent so the two can be compared.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

from .engine import PriceCuts, Release, SeriesReading, Standing, Windows
from .shapes import first_match, quarter_before

LAB = "ANTHROPIC"
GPU_JUDGED_MODEL = "nvidia-h100"
# 固定篮子（用户 2026-12-02）：闭源 Google、Anthropic、OpenAI；开源 DeepSeek、Kimi
PRICE_LABS = ("ANTHROPIC", "OPENAI", "GOOGLE", "DEEPSEEK", "MOONSHOT")
# 评测名 -> 读取方式；"" = 没有接入的来源
AGENT_BENCHMARKS = {"SWE-bench Pro": "", "Terminal-Bench 4.1": "terminal_bench_4", "OSWorld 2.0": "", "GDPval-AA": ""}
INDEX_BENCHMARKS = {
    "Artificial Analysis Intelligence Index": ("aa", "intelligence_index"),
    "Epoch Capabilities Index": ("epoch", "eci"),
    "AA 金融与会计指数": ("aa", "finance_and_accounting_index"),
    "AA 法律指数": ("aa", "legal_index"),
}
UNCOVERED_REASON = {
    "OSWorld 2.0": "榜单更新跟不上最新旗舰，放弃采集（用户 2026-12-02）",
    "SWE-bench Pro": "公开榜单停更（最新 2026-07-09），未接入",
    "GDPval-AA": "单项分数仅付费档，未订阅",
    "SemiAnalysis GDPx": "条款要求书面授权，未接入",
    "SemiAnalysis GDPx 金融与法律": "条款要求书面授权，未接入",
    "Harvey LAB-AA": "单项分数仅付费档，未订阅",
    "APEX-Agents-AA": "单项分数仅付费档，未订阅",
}
EVIDENCE_WORDS = {
    "非编程产品披露": ("Cowork", "Claude Research", "Claude Security", "Claude for Financial"),
    "收入结构与行业案例": ("financial services", "life sciences", "cybersecurity"),
    "生态嵌入": ("Claude Marketplace", "CrowdStrike", "Agent SDK", "Model Context Protocol"),
}
PERIODIC_FORMS = ("10-Q", "10-K")


class ProductionInputs:
    def __init__(self, *, products, repository, documents, registry, symbol: str, competitor_labs: list[str],
                 lockups: list[dict], as_of: datetime | None = None):
        self.products, self.repository, self.documents, self.registry = products, repository, documents, registry
        self.symbol, self.competitors = symbol, frozenset(competitor_labs)
        self._lockups = lockups
        self.as_of = as_of
        self.today = (as_of or datetime.now(UTC)).date()
        self._disclosures: list[dict] | None = None
        self._ratios: list[dict] | None = None
        self._texts: dict[str, str] = {}
        self._packets: dict[str, Any] = {}

    @classmethod
    def open(cls, *, data_db: Path, artifacts: Path, symbol: str, competitor_labs: list[str], lockups: list[dict],
             as_of: datetime | None = None) -> ProductionInputs:
        """Read-only inputs over a data database (replays and checks: no consumption snapshot is recorded)."""
        from ...data.model_releases import load_model_releases
        from ...data.products.base import DataProducts
        from ...data.stores.structured.repository import SQLiteStructuredRepository
        from ...data.stores.unstructured.platform import PlatformUnstructuredRepository

        class ReadOnlyProducts(DataProducts):
            def snapshot_manifest(self, **kwargs):
                return None

        repository = SQLiteStructuredRepository(data_db, artifact_root=artifacts, readonly=True)
        documents = PlatformUnstructuredRepository(data_db)
        products = ReadOnlyProducts(structured_repository=repository, unstructured_repository=documents)
        return cls(products=products, repository=repository, documents=documents, registry=load_model_releases(),
                   symbol=symbol, competitor_labs=competitor_labs, lockups=lockups, as_of=as_of)

    # ------------------------------------------------------------------ #
    # Company disclosures
    # ------------------------------------------------------------------ #
    def disclosures(self) -> list[dict]:
        from ...data.products import company_disclosure_metrics

        if self._disclosures is None:
            self._disclosures = company_disclosure_metrics.series(self.repository, self.symbol, as_of=self.as_of)
        return self._disclosures

    def ratios(self) -> list[dict]:
        from ...data.products import company_disclosure_ratios

        if self._ratios is None:
            self._ratios = company_disclosure_ratios.derived(self.repository, self.symbol, as_of=self.as_of)
        return self._ratios

    def values(self, metric: str, basis: str = "instant") -> dict[str, float]:
        return {row["period"]: row["value"] for row in self.disclosures()
                if row["metric"] == metric and row["period_basis"] == basis and not row["bucket"]}

    def quarterly(self, metric: str) -> dict[str, float]:
        """Single quarters of a flow metric: stated directly, or a longer period minus the one before it."""
        out = dict(self.values(metric, "quarter"))
        parts = {basis: self.values(metric, basis) for basis in ("ytd_6m", "ytd_9m", "annual")}
        for earlier, later in (("ytd_6m", "ytd_9m"), ("ytd_9m", "annual")):
            for period, total in parts[later].items():
                if period not in out and quarter_before(period) in parts[earlier]:
                    out[period] = total - parts[earlier][quarter_before(period)]
        return out

    def _cited(self, *metrics: str) -> list[str]:
        rows = [r for r in self.disclosures() if r["metric"] in metrics]
        return sorted({f"{r['form_type']} {r['filing_date']}（{r['metric']} {r['period']}，观测 {r['observation_id']}）"
                       for r in rows})

    def _ratio(self, name: str) -> SeriesReading:
        rows = [r for r in self.ratios() if r["ratio"] == name]
        values = {r["period"]: r["value"] for r in rows if r["status"] == "ok"}
        ids = sorted({i for r in rows if r["status"] == "ok" for i in r.get("input_observation_ids") or []})
        sources = [f"派生指标 {name}（{rows[0]['rule_version']}），输入观测 {'、'.join(ids)}"] if values else []
        if not values and rows:
            return SeriesReading({}, sources, rows[-1]["reason"], short=True)
        return SeriesReading(values, sources)

    def _share_of_revenue(self, numerator: dict[str, float], *metrics: str) -> SeriesReading:
        revenue = self.quarterly("revenue.total")
        values = {p: numerator[p] / revenue[p] for p in numerator if revenue.get(p)}
        return SeriesReading(values, self._cited(*metrics, "revenue.total") if values else [])

    # ------------------------------------------------------------------ #
    # Series
    # ------------------------------------------------------------------ #
    def series(self, name: str) -> SeriesReading:
        return getattr(self, f"_series_{name}")()

    def _series_revenue(self) -> SeriesReading:
        values = self.quarterly("revenue.total")
        return SeriesReading(values, self._cited("revenue.total") if values else [])

    def _series_inference_compute_share(self) -> SeriesReading:
        return self._share_of_revenue(self.quarterly("compute.inference_expense"), "compute.inference_expense")

    def _series_training_compute_share(self) -> SeriesReading:
        return self._share_of_revenue(self.quarterly("compute.training_expense"), "compute.training_expense")

    def _series_inference_compute_share_proxy(self) -> SeriesReading:
        return self._share_of_revenue(self.quarterly("expense.cost_of_revenue"), "expense.cost_of_revenue")

    def _series_training_compute_share_proxy(self) -> SeriesReading:
        compute, cost = self.quarterly("compute.total_expense"), self.quarterly("expense.cost_of_revenue")
        other = {p: compute[p] - cost[p] for p in compute if p in cost}
        return self._share_of_revenue(other, "compute.total_expense", "expense.cost_of_revenue")

    def _series_commitment_cover(self) -> SeriesReading:
        due, revenue = self.values("commitments.next_12m"), self.quarterly("revenue.total")
        values = {p: due[p] / (revenue[p] * 4) for p in due if revenue.get(p)}
        return SeriesReading(values, self._cited("commitments.next_12m", "revenue.total") if values else [])

    def _series_marginal_commitment_intensity(self) -> SeriesReading:
        return self._ratio("commitments.marginal_intensity")

    def _series_rpo_coverage(self) -> SeriesReading:
        return self._ratio("rpo.coverage")

    def _series_gpu_rental_h100_monthly(self) -> SeriesReading:
        packet = self.products.gpu_rental_price(as_of=self.as_of)
        source = [f"{packet.get('attribution', '')}；采集到 {packet.get('collected_through') or '尚无'}"]
        if packet.get("status") != "covered":
            reason = {"no_observation_known": "生产库还没有任何读数", "latest_week_too_old": "最新一周的读数过旧"}.get(
                str(packet.get("reason") or ""), str(packet.get("reason") or ""))
            return SeriesReading({}, source, f"{packet.get('status_label') or packet.get('status')}：{reason}")
        for series in packet.get("series") or []:
            if series.get("gpu_model") == GPU_JUDGED_MODEL:
                values = {m["month"]: m["value"] for m in series.get("monthly") or []}
                return SeriesReading(values, source, "" if values else "H100 没有整月序列", short=not values)
        return SeriesReading({}, source, "H100 没有整月序列", short=True)

    def _series_customers_over_100k(self) -> SeriesReading:
        values = self.values("customers.over_100k")
        return SeriesReading(values, self._cited("customers.over_100k") if values else [])

    def _series_ramp_adoption_monthly(self) -> SeriesReading:
        packet = self.products.ramp_paid_adoption_snapshot(scope="adoption_overall_models", as_of=self.as_of)
        mine = [r for r in packet.get("rows") or [] if str(r.get("entity_id", "")).endswith(LAB)]
        return SeriesReading({r["period"][:7]: r["value"] for r in mine},
                             [f"Ramp 付费采用率（{s}）" for s in sorted({r["source_id"] for r in mine})])

    def _series_openrouter_token_share_weekly(self) -> SeriesReading:
        start = (self.today - timedelta(days=120)).isoformat()
        packet = self.products.openrouter_author_share_series(start_date=start, as_of=self.as_of)
        values = {r["period"]: r["share"] * 100 for r in packet.get("rows") or [] if r["author"] == "anthropic"}
        return SeriesReading(values, ["openrouter_rankings 完整 UTC 周 token 份额"] if values else [])

    def _series_openrouter_spend_share_weekly(self) -> SeriesReading:
        packet = self.products.openrouter_estimated_spend_share_series(author="anthropic", as_of=self.as_of)
        values = {r["period"]: r["share"] * 100 for r in packet.get("rows") or []
                  if r.get("author") == "anthropic" and r.get("share") is not None}
        label = f"{packet.get('label') or '估算花费份额'}；价格自 {packet.get('price_history_start') or '尚未'} 采集"
        return SeriesReading(values, [label], "" if values else "估算花费份额还没有完整周")

    def _series_cost_premium_monthly(self) -> SeriesReading:
        latest = self._aa()
        start, month = str(latest.get("history_start") or "")[:7], str(latest.get("snapshot_date") or "")[:7]
        out: dict[str, float] = {}
        packet = latest
        while start and month >= start:
            found = self._cost_premium(packet)
            if found is not None:
                out[str(packet.get("snapshot_date"))[:7]] = found
            end = datetime.fromisoformat(month + "-01").replace(tzinfo=UTC) - timedelta(seconds=1)
            month = end.date().isoformat()[:7]
            if month >= start:
                packet = self.products.artificial_analysis_model_indices(as_of=end)
        return SeriesReading(out, [str(latest.get("attribution") or "Artificial Analysis")])

    def _cost_premium(self, packet: dict, band: float = 3.0) -> float | None:
        """Anthropic top flagship's cost per task over the cheapest rival within `band` index points."""
        rows = [r for r in packet.get("rows") or [] if r.get("intelligence_index") is not None
                and r.get("intelligence_index_cost_per_task")]
        own = max((r for r in rows if r["lab_id"] == LAB and r.get("flagship")),
                  key=lambda r: r["intelligence_index"], default=None)
        if not own:
            return None
        peers = [r for r in rows if r["lab_id"] in self.competitors
                 and r["intelligence_index"] >= own["intelligence_index"] - band]
        cheapest = min(peers, key=lambda r: r["intelligence_index_cost_per_task"], default=None)
        return cheapest and own["intelligence_index_cost_per_task"] / cheapest["intelligence_index_cost_per_task"]

    def _series_inference_gross_margin(self) -> SeriesReading:
        values = self.values("margin.inference_gross", "quarter")
        return SeriesReading(values, self._cited("margin.inference_gross") if values else [])

    def _series_inference_gross_margin_proxy(self) -> SeriesReading:
        revenue, cost = self.quarterly("revenue.total"), self.quarterly("expense.cost_of_revenue")
        values = {p: (1 - cost[p] / revenue[p]) * 100 for p in cost if revenue.get(p)}
        return SeriesReading(values, self._cited("expense.cost_of_revenue", "revenue.total") if values else [])

    def _series_flagship_token_price_index(self, input_share: float = 0.99) -> SeriesReading:
        prices = self.products.openrouter_model_price_series(as_of=self.as_of)
        rows = prices.get("rows") or []
        last: dict[str, str] = {}
        for row in rows:
            month = row["period"][:7]
            if month < self.today.isoformat()[:7]:
                last[month] = max(last.get(month, ""), row["period"])
        listed = {month: {lab: found[0] for lab in PRICE_LABS if (found := self._flagship_price(rows, lab, day))}
                  for month, day in sorted(last.items())}
        basket = set.intersection(*(set(found) for found in listed.values())) if listed else set()
        values = {month: median(input_share * found[lab]["input_price"] + (1 - input_share) * found[lab]["output_price"]
                                for lab in basket)
                  for month, found in listed.items() if basket}
        source = [f"openrouter_pricing 每日标价；价格自 {prices.get('price_history_start') or '尚未'} 采集"]
        if not values and prices.get("latest_period"):
            return SeriesReading({}, source, "比较两个月度跌幅需要 3 个月末读数，现有 0 个", short=True)
        return SeriesReading(values, source)

    def _flagship_price(self, rows: list[dict], lab: str, day: str) -> list[dict]:
        released = [r for r in self.registry.confirmed(lab_id=lab, as_of=self.as_of)
                    if r.tier == "general_flagship" and str(r.release_date) <= day]
        if not released:
            return []
        release = max(released, key=lambda r: str(r.release_date))
        return [r for r in rows if r["period"] == day and ":" not in r["model_id"]
                and self._release_of(lab, (r["model_id"].split("/")[-1],)) == release]

    def _series_new_annualized_revenue(self) -> SeriesReading:
        revenue = self.quarterly("revenue.total")
        values = {p: (v - revenue[quarter_before(p)]) * 4 for p, v in revenue.items() if quarter_before(p) in revenue}
        return SeriesReading(values, self._cited("revenue.total") if values else [])

    def _series_runrate_gaap_gap(self) -> SeriesReading:
        reading = self._ratio("revenue.run_rate_gap")
        reading.values = {p: abs(v) for p, v in reading.values.items()}
        return reading

    def _series_cloud_channel_revenue(self) -> SeriesReading:
        channel = {}
        for basis in ("annual", "ytd_6m", "ytd_9m"):
            pct, total = self.values("revenue.csp_marketplace_share", basis), self.values("revenue.total", basis)
            channel[basis] = {p: pct[p] / 100 * total[p] for p in pct if p in total}
        single: dict[str, float] = {}
        for earlier, later in (("ytd_6m", "ytd_9m"), ("ytd_9m", "annual")):
            for period, amount in channel[later].items():
                if quarter_before(period) in channel[earlier]:
                    single[period] = amount - channel[earlier][quarter_before(period)]
        return SeriesReading(single, self._cited("revenue.csp_marketplace_share", "revenue.total") if single else [])

    def _series_net_revenue_retention(self) -> SeriesReading:
        values = self.values("retention.net_revenue")
        return SeriesReading(values, self._cited("retention.net_revenue") if values else [])

    def _series_gross_revenue_retention(self) -> SeriesReading:
        values = self.values("retention.gross_revenue")
        return SeriesReading(values, [], "" if values else "GRR 未披露")

    # ------------------------------------------------------------------ #
    # Benchmarks and lead windows
    # ------------------------------------------------------------------ #
    def _aa(self, as_of=None) -> dict:
        if "aa" not in self._packets:
            self._packets["aa"] = self.products.artificial_analysis_model_indices(as_of=self.as_of)
        return self._packets["aa"]

    def _epoch(self) -> dict:
        if "epoch" not in self._packets:
            self._packets["epoch"] = self.products.epoch_capability_index(as_of=self.as_of)
        return self._packets["epoch"]

    def _scores(self) -> list[dict]:
        if "scores" not in self._packets:
            scores = self.products.frontier_ai_capability_scores(as_of=self.as_of)
            newest: dict[str, str] = {}
            for row in scores:
                newest[row["benchmark_id"]] = max(newest.get(row["benchmark_id"], ""), str(row.get("method_version") or ""))
            self._packets["scores"] = [r for r in scores
                                       if str(r.get("method_version") or "") == newest[r["benchmark_id"]]]
        return self._packets["scores"]

    def standing(self, benchmarks: list[str]) -> Standing:
        first: dict[str, bool | None] = {}
        lines: list[str] = []
        for label in benchmarks:
            if AGENT_BENCHMARKS.get(label):
                held, line = self._agent_standing(label, AGENT_BENCHMARKS[label])
            elif label in INDEX_BENCHMARKS:
                held, line = self._index_standing(label, *INDEX_BENCHMARKS[label])
            else:
                held, line = None, f"{label}：{UNCOVERED_REASON.get(label, '没有接入的来源')}"
            first[label] = held
            lines.append(line)
        return Standing(first, lines)

    def _agent_standing(self, label: str, benchmark: str) -> tuple[bool | None, str]:
        listed = [r for r in self._scores() if r["benchmark_id"] == benchmark and r["available"]]
        best: dict[str, dict] = {}
        for row in sorted((r for r in listed if (r["lab_id"] == LAB or r["lab_id"] in self.competitors)
                           and " w/ " not in r["model_name"]), key=lambda r: r["known_at"]):
            current = best.get(row["lab_id"])
            if current is None or row["score"] >= current["score"]:
                best[row["lab_id"]] = row
        if LAB not in best or len(best) < 2:
            return None, f"{label}：没有可比读数"
        own = best.pop(LAB)
        rival = max(best.values(), key=lambda r: r["score"])
        return own["score"] >= rival["score"], (
            f"{label}：Anthropic {own['model_name']} {own['score']:.2f}，最高竞品 {rival['lab']} {rival['model_name']} "
            f"{rival['score']:.2f}，差 {own['score'] - rival['score']:+.2f}（采集至 {max(r['known_at'] for r in listed)[:10]}）")

    def _index_standing(self, label: str, packet_name: str, key: str) -> tuple[bool | None, str]:
        packet = self._aa() if packet_name == "aa" else self._epoch()
        rows = [r for r in packet.get("rows") or [] if r.get(key) is not None]
        own = max((r for r in rows if r["lab_id"] == LAB), key=lambda r: r[key], default=None)
        rival = max((r for r in rows if r["lab_id"] in self.competitors), key=lambda r: r[key], default=None)
        if not own or not rival:
            return None, f"{label}：没有读数"
        return own[key] >= rival[key], (f"{label}（{packet.get('snapshot_date')}）：Anthropic {own['model_name']} "
                                        f"{own[key]}，最高竞品 {rival['model_name']} {rival[key]}")

    def _release_of(self, lab_id: str, names: tuple) -> Any:
        release = self.registry.resolve(lab_id, names, as_of=self.as_of)
        return release if release is not None and release.status == "confirmed" else None

    def _flagship_entries(self, benchmarks: list[str]) -> list[dict]:
        wanted = {AGENT_BENCHMARKS.get(label) for label in benchmarks} - {"", None}
        entries = []
        for row in self._scores():
            if row["benchmark_id"] not in wanted:
                continue
            release = self._release_of(row["lab_id"], (row["model_release_id"], row["model_id"], row["model_name"]))
            if release is None or release.tier != "general_flagship":
                continue
            entries.append({"benchmark": row["benchmark_id"], "lab": row["lab_id"], "model": release.model_id,
                            "score": row["score"], "cost": row["cost_value"], "on": str(release.release_date)})
        return entries

    def _own_releases(self) -> list:
        return sorted((r for r in self.registry.confirmed(lab_id=LAB, as_of=self.as_of)
                       if r.tier == "general_flagship"), key=lambda r: str(r.release_date))

    def windows(self, benchmarks: list[str]) -> Windows:
        """Days until a competitor flagship reaches Anthropic's score, counted from release dates (design D5)."""
        entries = self._flagship_entries(benchmarks)
        releases = self._own_releases()
        wanted = sorted({e["benchmark"] for e in entries})
        closed: dict[str, list[int]] = {}
        still_open: dict[str, list[int]] = {}
        uncorrected, lines = False, []
        for release in releases[-3:]:
            released = str(release.release_date)
            for benchmark in wanted:
                own = [e for e in entries if e["benchmark"] == benchmark and e["lab"] == LAB
                       and e["model"] == release.model_id]
                if not own:
                    lines.append(f"{release.display_name}（{released}）{benchmark}：Anthropic 该代无成绩")
                    continue
                best = max(own, key=lambda e: e["score"])
                rivals = [e for e in entries if e["benchmark"] == benchmark and e["lab"] in self.competitors]
                match = first_match(released, best["score"], rivals, cost=best["cost"])
                if match is None:
                    days = (self.today - date.fromisoformat(released)).days
                    still_open.setdefault(release.model_id, []).append(days)
                    lines.append(f"{release.display_name}（{released}）{benchmark} {best['score']:.2f}：至今 {days} 天无竞品追平")
                    continue
                closed.setdefault(release.model_id, []).append(match["days"])
                uncorrected = uncorrected or not match["cost_adjusted"]
                lines.append(f"{release.display_name}（{released}）{benchmark} {best['score']:.2f}：竞品 {match['model']} "
                             f"{match['score']:.2f} 于 {match['on']} 追平，{match['days']} 天"
                             f"（{'含成本校正' if match['cost_adjusted'] else '未做成本校正'}）")
        latest = releases[-1].model_id if releases else ""
        previous = releases[-2].model_id if len(releases) > 1 else ""
        now_days, is_open = closed.get(latest, []), False
        if not now_days and still_open.get(latest):
            now_days, is_open = still_open[latest], True
        lines.append("竞品日期按竞品发布日计（用户 2026-12-02）；成绩首次采集精度约一周")
        return Windows(now_days, closed.get(previous, []), is_open,
                       "部分评测缺成本，未做成本校正" if uncorrected else "", lines)

    def rival_lead_days(self, benchmarks: list[str]) -> tuple[int | None, list[str]]:
        """Days a competitor flagship has stayed ahead of Anthropic's latest flagship, on price-performance.

        Per covered benchmark: rival flagship entries scoring above the latest Anthropic flagship and no dearer
        (when both costs are known); the lead starts at the earliest such rival release.  Median over benchmarks;
        a benchmark where nobody is ahead counts 0.  No covered benchmark gives None.
        """
        entries = self._flagship_entries(benchmarks)
        releases = self._own_releases()
        if not releases:
            return None, ["发布登记里没有 Anthropic 通用旗舰"]
        latest = releases[-1]
        days, lines = [], []
        for benchmark in sorted({e["benchmark"] for e in entries}):
            own = [e for e in entries if e["benchmark"] == benchmark and e["lab"] == LAB
                   and e["model"] == latest.model_id]
            if not own:
                continue
            best = max(own, key=lambda e: e["score"])
            ahead = [e for e in entries if e["benchmark"] == benchmark and e["lab"] in self.competitors
                     and e["score"] > best["score"] and (best["cost"] is None or e["cost"] is None
                                                         or e["cost"] <= best["cost"])]
            if not ahead:
                days.append(0)
                lines.append(f"{benchmark}：没有竞品旗舰按性价比领先 {latest.display_name}")
                continue
            start = min(e["on"] for e in ahead)
            days.append(max((self.today - date.fromisoformat(start)).days, 0))
            lines.append(f"{benchmark}：竞品自 {start} 起领先")
        return (int(median(days)) if days else None), lines

    # ------------------------------------------------------------------ #
    # Evidence, releases, calendar
    # ------------------------------------------------------------------ #
    def evidence(self, indicator: str) -> list[str]:
        words = EVIDENCE_WORDS.get(indicator, ())
        rows = [r for r in self.disclosures() if r["form_type"] in ("424B4", *PERIODIC_FORMS)]
        if not words or not rows:
            return []
        newest = max(rows, key=lambda r: r["filing_date"])
        if newest["document_id"] not in self._texts:
            version = self.documents.document_versions(newest["document_id"])[0]
            self._texts[newest["document_id"]] = Path(version["local_path"]).read_text(encoding="utf-8", errors="ignore")
        text = self._texts[newest["document_id"]]
        lower, out = text.lower(), []
        for word in words:
            starts, at = [], lower.find(word.lower())
            while at >= 0:
                starts.append(at)
                at = lower.find(word.lower(), at + len(word))
            out.append(f"{newest['form_type']} {newest['filing_date']} “{word}” 出现 {len(starts)} 处" + "".join(
                f"；@{s}：{' '.join(text[max(s - 60, 0):s + 100].split())}" for s in starts[:2]))
        return out

    def flagship_releases(self) -> list[Release]:
        labs = {LAB, *self.competitors}
        return [Release(r.lab_id, r.model_id, r.display_name, str(r.release_date))
                for r in self.registry.confirmed(as_of=self.as_of)
                if r.tier == "general_flagship" and r.lab_id in labs]

    def flagship_price_cuts(self, input_share: float = 0.99) -> PriceCuts:
        """Anthropic general-flagship price cuts from OpenRouter list prices and the release registry.

        A cut is (a) a new flagship listed below its predecessor, dated at the new release; or (b) the same flagship's
        list price lowered during collection and still lower at the latest collection (a promotion that ended does
        not count), dated at the first day of the lower price.  Prices are blended like the flagship price index
        (input 0.99, output 0.01), standard listing only (no `:batch` or other variants).  An old model's price is
        its price today: this assumes Anthropic did not reprice a model after launch.
        """
        packet = self.products.openrouter_model_price_series(author="anthropic", as_of=self.as_of)
        rows = [r for r in packet.get("rows") or [] if ":" not in r["model_id"]]
        if not rows:
            return PriceCuts([], False, "OpenRouter 标价还没有任何读数")
        releases = self._own_releases()
        daily: dict[str, dict[str, float]] = {}
        for release in releases:
            for row in rows:
                if self._release_of(LAB, (row["model_id"].split("/")[-1],)) == release:
                    price = input_share * row["input_price"] + (1 - input_share) * row["output_price"]
                    daily.setdefault(release.model_id, {})[row["period"]] = price
        cuts, lines = [], []
        previous = None
        for release in releases:
            prices = daily.get(release.model_id)
            if not prices:
                lines.append(f"{release.display_name}：OpenRouter 标价里没有对上")
                continue
            days = sorted(prices)
            launch, latest = prices[days[0]], prices[days[-1]]
            lines.append(f"{release.display_name}（{release.release_date}）{latest:g}")
            if previous is not None and launch < previous[1]:
                cuts.append({"date": str(release.release_date), "model": release.display_name, "before": previous[1],
                             "after": launch, "kind": f"新一代标价低于 {previous[0]}"})
            if latest < launch:
                first_low = next(d for d in days if all(prices[x] <= latest for x in days if x >= d))
                cuts.append({"date": first_low, "model": release.display_name, "before": launch, "after": latest,
                             "kind": "同一旗舰标价下调"})
            previous = (release.display_name, latest)
        cuts.sort(key=lambda c: c["date"])
        lines.append(f"标价自 {packet.get('price_history_start') or '尚未'} 采集；老型号用今天的标价，假设上市后未改价")
        return PriceCuts(cuts, True, "", lines)

    def earnings_stored(self) -> list[str]:
        """Days the company's periodic reports (10-Q / 10-K) were stored, from their disclosure observations."""
        return sorted({r["known_at"][:10] for r in self.disclosures() if r["form_type"] in PERIODIC_FORMS})

    def lockups(self) -> list[dict]:
        return list(self._lockups)
