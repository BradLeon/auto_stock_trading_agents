"""Frontier AI Labs revenue observation adapters.

Two governed public sources feed one dataset:

* ``sacra_public_company_profiles`` — periodic discovery of the two registered
  Sacra public company pages.  One probe touches each page exactly once and the
  raw HTML is persisted as a constrained snapshot artifact; parsing, ingestion
  and reporting then reuse that artifact offline.
* ``tickertrends_public_research`` — the same research object seen from a second
  angle: one public Substack research essay, re-checked on the same 7-day beat
  as the Sacra profiles.  The probe fingerprints the numeric claims it admits,
  not the page bytes, because Substack re-serialises ``body_html`` between
  fetches; the steady state is therefore ``no_change`` and markup churn can
  never re-baseline the main sequence.  The versioned JSON seed stays as the
  offline route used by tests and by governed replay.

Neither source contacts a paid API, an MCP connector or any authenticated
export.  Paywalled cells are server-side redacted upstream (``—``), so their
absence is recorded as a coverage gap, never as a zero revenue observation.

Every candidate keeps its own measurement identity.  Nothing here converts an
annualized run rate into reported ARR, and nothing turns a projection into a
historical actual.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
import hashlib
import html
import json
import re
import time
from pathlib import Path
from urllib.parse import quote as url_quote
from typing import Any, Callable, Iterable, Sequence

from ..core.structured_models import (
    AdapterArtifact,
    AdapterBatch,
    AdapterFailure,
    DiscoveryResult,
    DiscoveryStatus,
    FetchRequest,
    IngestionStatus,
    NativeRecord,
    ReleaseCandidate,
)

DATASET_ID = "frontier_ai_labs_revenue"

SACRA_SOURCE_ID = "sacra_public_company_profiles"
TICKERTRENDS_SOURCE_ID = "tickertrends_public_research"

SACRA_PARSER_VERSION = "sacra_public_company_profiles/v1"
TICKERTRENDS_PARSER_VERSION = "tickertrends_public_research/v1"

# One measurement regime per (metric family, observation identity) combination.
# Both sources publish third-party annualized run-rate estimates, so they share
# a regime and may therefore be compared; a change in either estimator's own
# method bumps the regime and starts a new trend cell instead of silently
# extending the old one.
METHODOLOGY_REGIME_THIRD_PARTY_ESTIMATE = "third_party_annualized_run_rate/v1"
METHODOLOGY_REGIME_COMPANY_REPORTED = "company_reported_run_rate/v1"
METHODOLOGY_REGIME_PROJECTION = "forward_revenue_projection/v1"
METHODOLOGY_REGIME_TRAILING = "third_party_trailing_revenue/v1"

OBSERVATION_IDENTITY_COMPANY = "company_reported"
OBSERVATION_IDENTITY_MEDIA = "media_reported"
OBSERVATION_IDENTITY_ESTIMATE = "third_party_estimate"
OBSERVATION_IDENTITY_PROJECTION = "projection"
OBSERVATION_IDENTITIES = (
    OBSERVATION_IDENTITY_COMPANY,
    OBSERVATION_IDENTITY_MEDIA,
    OBSERVATION_IDENTITY_ESTIMATE,
    OBSERVATION_IDENTITY_PROJECTION,
)

METRIC_REPORTED_ARR = "ai.frontier_lab.reported_arr"
METRIC_ANNUALIZED_RUN_RATE = "ai.frontier_lab.annualized_revenue_run_rate"
METRIC_TRAILING_REVENUE = "ai.frontier_lab.trailing_revenue"
METRIC_FORWARD_PROJECTION = "ai.frontier_lab.forward_revenue_projection"

TICKERTRENDS_ACCEPTED_WINDOW = ("2026-01-01", "2026-06-30")
TICKERTRENDS_ARTICLE_SLUG = "anthropic-vs-openai-arr-tracking"
# The essay is hosted on Substack, whose public post API returns the same
# ``body_html`` the rendered page embeds.  It is unauthenticated, costs nothing
# and is the only route this source is allowed to use.
TICKERTRENDS_POST_API_TEMPLATE = "https://blog.tickertrends.io/api/v1/posts/{slug}"
TICKERTRENDS_POST_API_URL = TICKERTRENDS_POST_API_TEMPLATE.format(
    slug=TICKERTRENDS_ARTICLE_SLUG)
# Provenance label for where a probe's bytes came from.  It is recorded next to
# the parsed report so a live probe and an offline replay are distinguishable.
TICKERTRENDS_ORIGIN_LIVE = "live_post_api"
TICKERTRENDS_ORIGIN_SEED = "frozen_seed"
# Sacra writes its own estimate in prose; the citation chain still has to name it
# rather than leaving the paragraph unattributed.
SACRA_PUBLISHER = "Sacra"
TICKERTRENDS_DEFAULT_SEED_FILENAME = (
    "tickertrends_anthropic_vs_openai_arr_tracking.json")
# Beyond the single essay, TickerTrends keeps publishing short research notes that restate its tracked ARR
# and quote other outlets' figures.  They are read from the same public Substack API (archive listing, then
# one post each); nothing behind a login or paywall is touched.
TICKERTRENDS_NOTES_PARSER_VERSION = "tickertrends_notes/v1"
TICKERTRENDS_NOTES_START = "2026-07-01"
# 2026-12-04: the archive API dropped `offset` (400 "Invalid value") and answers {"posts": [...], "nextCursor": ...};
# the next page is asked for with that cursor.
TICKERTRENDS_ARCHIVE_TEMPLATE = "https://blog.tickertrends.io/api/v1/archive?sort=new&limit={limit}"
TICKERTRENDS_ARCHIVE_PAGE_SIZE = 20
TICKERTRENDS_ARCHIVE_MAX_PAGES = 6
TICKERTRENDS_FETCH_ATTEMPTS = 3

SACRA_PAGES: tuple[dict[str, str], ...] = (
    {"slug": "openai", "entity_id": "OPENAI", "company": "OpenAI",
     "url": "https://sacra.com/c/openai/"},
    {"slug": "anthropic", "entity_id": "ANTHROPIC", "company": "Anthropic",
     "url": "https://sacra.com/c/anthropic/"},
)

_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

COMPANY_ALIASES: dict[str, tuple[str, ...]] = {
    "OPENAI": ("OpenAI", "ChatGPT"),
    "ANTHROPIC": ("Anthropic", "Claude"),
}

# Sentences whose local context names a cost, financing, ratio or market
# structure item rather than a company revenue level are diagnosed, never
# published as observations.
_NON_REVENUE_CONTEXT = (
    "inference cost", "compute cost", "training cost", "capex", "capital expenditure",
    "cash burn", "cash flow", "burn", "gross margin", "operating margin", "margin",
    "net loss", "loss", "expense", "expenses", "valuation", "funding round",
    "secondary sale", "stake", "credit facility", "debt", "spend", "spending",
    "gap of", "times OpenAI", "multiple", "per month", "monthly", "weekly active",
)
_REVENUE_LABEL = ("revenue", "ARR", "run rate", "run-rate", "top-line", "top line", "sales")
# A run-rate estimate written as "ARR" is still a run rate, never contract ARR.
_RUN_RATE_CUES = ("annualized revenue", "run rate", "run-rate", "tracked ARR",
                  "tracking", "tracked", "private-market tracking", "tracks")
_PROJECTION_TOKENS = (
    "expects", "expected", "expect", "projects", "projected", "projection",
    "targets", "target", "targeting", "on pace", "forecast", "forecasts",
    "anticipates", "anticipated", "guidance", "aims", "would reach", "could reach",
)
_COMPANY_REPORTED_TOKENS = (
    "announced", "disclosed", "revealed", "stated", "told employees", "confirmed",
    "reported by the company", "according to the company", "chief financial officer",
    "CFO Sarah", "CFO ", "company said", "said it", "says it",
)
_MEDIA_TOKENS = (
    "according to The Information", "The Information", "Reuters", "Bloomberg",
    "TechCrunch", "Fortune", "Financial Times", "Wall Street Journal", "WSJ",
    "Axios", "CNBC", "Business Insider", "Forbes",
)
# Product-line revenue is real evidence but belongs to a different series
# identity.  It is recorded as a diagnostic and never summed into the
# company-level sequence.
_PRODUCT_SCOPE_TOKENS = (
    "Claude Code", "Codex", "ChatGPT", "ads business", "advertising business",
    "API business", "enterprise business", "Claude mobile app", "mobile app",
)
_MONTH_NAMES = {name: index for index, name in enumerate(calendar.month_name) if name}
_MONTH_ALT = {"Sept": 9}
_MONTH_PATTERN = "|".join(sorted(_MONTH_NAMES, key=len, reverse=True) + sorted(_MONTH_ALT))

_MULTIPLIERS = {
    "": 1.0, "thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "mm": 1e6,
    "billion": 1e9, "b": 1e9, "bn": 1e9, "trillion": 1e12, "t": 1e12,
}

_MONEY_RE = re.compile(
    r"\$\s?([0-9][0-9,]*(?:\.[0-9]+)?)\s?"
    r"(trillion|billion|million|thousand|bn|[TBMK]\b)?")
_MONTH_YEAR_RE = re.compile(rf"\b({_MONTH_PATTERN})\.?(?:\s+(20\d\d))?\b")
_QUARTER_RE = re.compile(r"\bQ([1-4])\s+(20\d\d)\b")
_QUARTER_WORD_RE = re.compile(r"\b(First|Second|Third|Fourth)\s+quarter\s+(20\d\d)\b")
_END_OF_YEAR_RE = re.compile(r"\bend of\s+(20\d\d)\b")
_BARE_YEAR_RE = re.compile(r"\b(20\d\d)\b")

# A company revenue level this small could only be a per-customer, per-seat or
# per-month figure; treating it as a company total would be a unit error.
MINIMUM_COMPANY_REVENUE_USD = 100_000_000.0

CHART_READING_PROHIBITED = (
    "chart-derived values are prohibited; only amounts explicitly written in "
    "the body text are admitted")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sha256(payload: str | bytes) -> str:
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


# --------------------------------------------------------------------------- #
# Candidate model
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class RevenueCandidate:
    """One explicitly written revenue figure plus the reasons it may be refused."""

    entity_id: str
    provider_field: str
    metric_id: str
    observation_identity: str
    methodology_regime: str
    raw_metric_label: str
    period: str
    period_start: str
    period_end: str
    period_basis: str
    value: float
    currency: str = "USD"
    raw_quote: str = ""
    publisher_url: str = ""
    origin_citation: dict[str, Any] = field(default_factory=dict)
    extraction_method: str = ""
    slice_key: str = ""
    product_scope: str = ""
    published_at: datetime | None = None
    diagnostics: tuple[str, ...] = ()
    period_year_source: str = ""
    value_qualifier: str = ""

    @property
    def accepted(self) -> bool:
        return not self.diagnostics

    def as_native_record(self) -> NativeRecord:
        # product_scope / value_qualifier are written only when present, so rows that never
        # had them keep byte-identical dimensions and raw payloads (no spurious new vintages).
        extra_dimensions = {"product_scope": self.product_scope} if self.product_scope else {}
        extra_raw: dict[str, Any] = {}
        if self.product_scope:
            extra_raw["product_scope"] = self.product_scope
        if self.value_qualifier:
            extra_raw["value_qualifier"] = self.value_qualifier
        return NativeRecord(
            entity_id=self.entity_id,
            provider_field=self.provider_field,
            period=self.period,
            period_start=self.period_start,
            period_end=self.period_end,
            period_basis=self.period_basis,
            value=self.value,
            unit="USD",
            currency=self.currency,
            adjustment="",
            published_at=self.published_at,
            dimensions={
                "observation_identity": self.observation_identity,
                "raw_metric_label": self.raw_metric_label,
                "methodology_regime": self.methodology_regime,
                **extra_dimensions,
            },
            raw={
                **extra_raw,
                "raw_metric_label": self.raw_metric_label,
                "raw_quote": self.raw_quote,
                "publisher_url": self.publisher_url,
                "origin_citation": self.origin_citation,
                "extraction_method": self.extraction_method,
                "observation_identity": self.observation_identity,
                "methodology_regime": self.methodology_regime,
                "period_year_source": self.period_year_source,
                "reference_period": {
                    "period": self.period,
                    "period_start": self.period_start,
                    "period_end": self.period_end,
                    "period_basis": self.period_basis,
                },
            },
            slice_key=self.slice_key,
        )


# --------------------------------------------------------------------------- #
# HTML helpers
# --------------------------------------------------------------------------- #

_SCRIPT_RE = re.compile(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.S | re.I)
_FIGURE_RE = re.compile(r"<(figure|img|picture|canvas)[^>]*>.*?</\1>", re.S | re.I)
_INLINE_BREAK_RE = re.compile(r"<br\s*/?>", re.I)
_BLOCK_CLOSE_RE = re.compile(r"</(p|div|li|tr|td|h1|h2|h3|h4|h5|figcaption|blockquote)>", re.I)
_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(fragment: str, *, drop_figures: bool = True) -> str:
    """Flatten one HTML fragment to its written text, dropping tags and script."""
    body = _SCRIPT_RE.sub(" ", fragment)
    if drop_figures:
        # Charts and images are never read numerically; removing them here is
        # what makes "no visually estimated chart value" structurally true.
        body = _FIGURE_RE.sub(" ", body)
    body = _INLINE_BREAK_RE.sub(" ", body)
    body = _BLOCK_CLOSE_RE.sub("\n", body)
    text = html.unescape(_TAG_RE.sub(" ", body))
    text = text.replace("\xa0", " ").replace("\u2019", "'")
    return re.sub(r"\s+", " ", text).strip()


def extract_revenue_prose(page_html: str) -> str:
    """Return the written Revenue section text of one Sacra company page."""
    match = re.search(r'<h2[^>]*id="revenue"[^>]*>\s*Revenue\s*</h2>', page_html, re.I)
    if match is not None:
        tail = page_html[match.end():]
    else:
        fallback = re.search(r">\s*Revenue\s*</h2>", page_html, re.I)
        if fallback is None:
            return ""
        tail = page_html[fallback.end():]
    boundary = re.search(r"<h2\b", tail, re.I)
    section = tail[: boundary.start()] if boundary else tail
    paragraphs = re.findall(r"<p\b[^>]*>(.*?)</p>", section, re.S | re.I)
    return "\n".join(strip_html(item) for item in paragraphs).strip()


@dataclass(frozen=True)
class MetricRow:
    """One row of the Sacra "Revenue Metrics" signals table."""

    time_label: str
    metric_label: str
    measurement: str
    row_type: str
    redacted: bool
    citations: tuple[dict[str, str], ...]


def _collapse(cell: str) -> str:
    return re.sub(r"\s+", " ", cell).strip()


def _nested_block(fragment: str, tag: str, attribute_marker: str) -> str:
    """Return the inner HTML of one element, honoring nested tags of the same type."""
    start_match = None
    for candidate in re.finditer(rf"<{tag}\b[^>]*>", fragment, re.I):
        if attribute_marker in candidate.group(0):
            start_match = candidate
            break
    if start_match is None:
        return ""
    depth = 1
    offset = start_match.end()
    for found in re.finditer(rf"</?{tag}\b[^>]*>", fragment[offset:], re.I):
        depth += -1 if found.group(0).startswith(f"</{tag}") else 1
        if depth == 0:
            return fragment[offset: offset + found.start()]
    return fragment[offset:]


def _citation(item_html: str) -> dict[str, str]:
    """Read one publisher/title/quote/URL citation out of a popover list item."""
    link = re.search(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', item_html, re.S | re.I)
    title_attr = re.search(r'<a\b[^>]*\stitle="([^"]*)"', item_html, re.I)
    title = _collapse(strip_html(link.group(2))) if link else ""
    if not title and title_attr:
        title = _collapse(html.unescape(title_attr.group(1)))
    publisher = ""
    quote = ""
    for classes, body in re.findall(r'<div class="([^"]*)"[^>]*>(.*?)</div>',
                                    item_html, re.S | re.I):
        text = _collapse(strip_html(body))
        if not text:
            continue
        if "italic" in classes.split():
            quote = quote or text
        elif "text-gray-600" in classes.split() and not publisher:
            publisher = text
    if not publisher and not quote and link is None:
        # Fallback for quote-only footnote rows: keep the whole text visible
        # rather than dropping the existence of a secondary source.
        quote = _collapse(strip_html(item_html))[:400]
    return {"title": title, "publisher": publisher, "quote": quote,
            "url": link.group(1) if link else ""}


def extract_metric_rows(page_html: str) -> list[MetricRow]:
    """Parse the signals-backed revenue table, keeping paywall rows as redacted."""
    anchor = page_html.find("Revenue Metrics")
    if anchor < 0:
        return []
    # The signals table sits immediately after its own heading; fall back to the
    # preceding table only if a layout change moves it above the heading.
    start = page_html.find("<table", anchor)
    if start < 0:
        start = page_html.rfind("<table", 0, anchor)
    end = page_html.find("</table>", start if start >= 0 else anchor)
    if start < 0 or end < 0 or end <= start:
        return []
    table = page_html[start:end]
    rows: list[MetricRow] = []
    for raw_row in re.findall(r"<tr\b(.*?)</tr>", table, re.S | re.I):
        header = raw_row.split(">", 1)[0]
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", raw_row, re.S | re.I)
        if len(cells) < 4:
            continue
        values = [_collapse(strip_html(cell)) for cell in cells[:4]]
        popover = _nested_block(cells[2], "ul", 'class="divide-y divide-gray-200"')
        citations: list[dict[str, str]] = []
        if popover:
            for item in re.findall(r"<li\b[^>]*>(.*?)</li>", popover, re.S | re.I):
                citation = _citation(item)
                if any(citation.values()):
                    citations.append(citation)
        measurement = values[2].split("Sources")[0].strip()
        rows.append(MetricRow(
            time_label=values[0], metric_label=values[1], measurement=measurement,
            row_type=values[3].lower(),
            redacted=('aria-hidden="true"' in header or "blur(" in header
                      or not re.search(r"\$", measurement)),
            citations=tuple(citations)))
    return rows


def semantic_fingerprint(page_html: str) -> str:
    """Hash the structural anchors the parser relies on.

    A DOM or wording change that keeps the same numbers is still observable: the
    probe then reports methodology drift instead of silently re-parsing a new
    layout through an old rule set.
    """
    anchors = {
        "revenue_heading": bool(re.search(r'id="revenue"', page_html, re.I)),
        "revenue_metrics_table": "Revenue Metrics" in page_html,
        "table_columns": re.findall(r"<th[^>]*>\s*([A-Za-z]+)\s*</th>", page_html, re.I)[:4],
        "citation_toggle": "citation-toggle" in page_html,
        "paywall_markers": 'aria-hidden="true"' in page_html,    # presence only: the count moves with the content
    }
    return _sha256(_stable_json(anchors))


# --------------------------------------------------------------------------- #
# Amount / period / classification
# --------------------------------------------------------------------------- #

def parse_amount(literal: str) -> float | None:
    """Absolute USD value of one ``$40B`` style token."""
    match = _MONEY_RE.search(literal)
    if match is None:
        return None
    number = float(match.group(1).replace(",", ""))
    suffix = (match.group(2) or "").strip().lower()
    return number * _MULTIPLIERS.get(suffix, 1.0)


def _month_bounds(year: int, month: int) -> tuple[str, str, str]:
    last = calendar.monthrange(year, month)[1]
    return (f"{year:04d}-{month:02d}", f"{year:04d}-{month:02d}-01",
            f"{year:04d}-{month:02d}-{last:02d}")


_QUARTER_BOUNDS = {1: (1, 3), 2: (4, 6), 3: (7, 9), 4: (10, 12)}


def _quarter_bounds(year: int, quarter: int) -> tuple[str, str, str]:
    first, last_month = _QUARTER_BOUNDS[quarter]
    return (f"{year:04d}-Q{quarter}", f"{year:04d}-{first:02d}-01",
            _month_bounds(year, last_month)[2])


def _year_bounds(year: int) -> tuple[str, str, str]:
    return (f"{year:04d}", f"{year:04d}-01-01", f"{year:04d}-12-31")


def _period_in_text(text: str, *, default_year: int | None) -> tuple[tuple[str, str, str, str], str] | None:
    """First period named in one text fragment. Returns (bounds, basis, year_src)."""
    quarter = _QUARTER_RE.search(text)
    if quarter:
        period, start, end = _quarter_bounds(int(quarter.group(2)), int(quarter.group(1)))
        return (period, start, end, "quarter"), "explicit"
    word = _QUARTER_WORD_RE.search(text)
    if word:
        index = {"First": 1, "Second": 2, "Third": 3, "Fourth": 4}[word.group(1)]
        period, start, end = _quarter_bounds(int(word.group(2)), index)
        return (period, start, end, "quarter"), "explicit"
    month = _MONTH_YEAR_RE.search(text)
    if month:
        name = month.group(1)
        index = _MONTH_NAMES.get(name) or _MONTH_ALT.get(name, 0)
        year_text = month.group(2)
        if year_text:
            year, source = int(year_text), "explicit"
        elif default_year is not None:
            year, source = default_year, "publication_year"
        else:
            year, source = 0, ""
        if year:
            period, start, end = _month_bounds(year, index)
            return (period, start, end, "calendar_month"), source
    end_of_year = _END_OF_YEAR_RE.search(text)
    if end_of_year:
        period, start, end = _month_bounds(int(end_of_year.group(1)), 12)
        return (period, start, end, "calendar_month"), "explicit"
    bare = _BARE_YEAR_RE.search(text)
    if bare:
        period, start, end = _year_bounds(int(bare.group(1)))
        return (period, start, end, "annual"), "explicit"
    return None


def resolve_reference_period(texts: Sequence[str], *, default_year: int | None = None
                             ) -> tuple[tuple[str, str, str, str], str] | None:
    """Resolve (period, start, end, basis) preferring text nearest the amount.

    ``texts`` is ordered closest-first (the words directly after the figure,
    then the words before it).  A bare year is only used when no month or
    quarter is named anywhere in the figure's own clause.
    """
    for index, text in enumerate(texts):
        found = _period_in_text(text, default_year=default_year if index == 0 else None)
        if found is not None:
            return found
    if default_year is not None:
        for text in texts:
            found = _period_in_text(text, default_year=default_year)
            if found is not None:
                return found
    return None


def classify_metric(window: str, *, period_basis: str, row_type: str = "",
                    cue_window: str = "") -> str:
    """Pick the governing measurement identity for one quoted window.

    ``cue_window`` widens the annualization search over the surrounding clause:
    a series introduced as "tracked ARR rose from $X to $Y" is a run-rate
    series for every figure in that clause, even though each individual amount
    may only be written as "$Y in June".
    """
    if row_type == "projection":
        return METRIC_FORWARD_PROJECTION
    lowered = window.lower()
    cue = f"{cue_window} {window}".lower()
    annualizing = any(token.lower() in cue for token in _RUN_RATE_CUES)
    projecting = any(token.lower() in lowered for token in _PROJECTION_TOKENS)
    # A closed calendar quarter states revenue actually recorded in that period;
    # it is not an annualization even when the sentence also mentions one.
    if period_basis == "quarter" and "annualized" not in lowered:
        return METRIC_TRAILING_REVENUE
    if projecting and period_basis == "annual":
        return METRIC_FORWARD_PROJECTION
    if annualizing:
        return METRIC_FORWARD_PROJECTION if period_basis == "annual" \
            else METRIC_ANNUALIZED_RUN_RATE
    if projecting:
        return METRIC_FORWARD_PROJECTION
    if re.search(r"\bARR\b", window):
        return METRIC_REPORTED_ARR
    return METRIC_TRAILING_REVENUE


def classify_identity(window: str, *, row_type: str = "") -> str:
    """Decide how strongly the published figure is attributed."""
    if row_type == "projection":
        return OBSERVATION_IDENTITY_PROJECTION
    if any(token in window for token in _PROJECTION_TOKENS):
        return OBSERVATION_IDENTITY_PROJECTION
    if any(token in window for token in _COMPANY_REPORTED_TOKENS):
        return OBSERVATION_IDENTITY_COMPANY
    if any(token in window for token in _MEDIA_TOKENS):
        return OBSERVATION_IDENTITY_MEDIA
    return OBSERVATION_IDENTITY_ESTIMATE


def raw_metric_label(window: str) -> str:
    if re.search(r"\bARR\b", window):
        return "ARR"
    lowered = window.lower()
    if "run rate" in lowered or "run-rate" in lowered:
        return "run rate"
    if "annualized revenue" in lowered:
        return "annualized revenue"
    return "revenue"


def methodology_regime_for(metric_id: str, identity: str) -> str:
    if metric_id == METRIC_FORWARD_PROJECTION or identity == OBSERVATION_IDENTITY_PROJECTION:
        return METHODOLOGY_REGIME_PROJECTION
    if identity == OBSERVATION_IDENTITY_COMPANY:
        return METHODOLOGY_REGIME_COMPANY_REPORTED
    if metric_id == METRIC_TRAILING_REVENUE:
        return METHODOLOGY_REGIME_TRAILING
    return METHODOLOGY_REGIME_THIRD_PARTY_ESTIMATE


def provider_field_for(metric_id: str) -> str:
    return {
        METRIC_REPORTED_ARR: "reported_arr",
        METRIC_ANNUALIZED_RUN_RATE: "annualized_revenue_run_rate",
        METRIC_TRAILING_REVENUE: "trailing_revenue",
        METRIC_FORWARD_PROJECTION: "forward_revenue_projection",
    }[metric_id]


def nearest_subject(sentence: str, amount_index: int) -> tuple[str, str]:
    """Return ('product'|'company', name) for the noun governing the amount."""
    best: tuple[int, int, str, str] | None = None
    for kind, names in (("product", _PRODUCT_SCOPE_TOKENS),
                        ("company", [alias for aliases in COMPANY_ALIASES.values()
                                     for alias in aliases])):
        for name in names:
            for found in re.finditer(re.escape(name), sentence):
                if found.start() >= amount_index:
                    continue
                candidate = (found.start(), len(name), kind, name)
                if best is None or (candidate[0], candidate[1]) > (best[0], best[1]):
                    best = candidate
    return (best[2], best[3]) if best else ("", "")


def entity_for_alias(name: str) -> str | None:
    for entity, aliases in COMPANY_ALIASES.items():
        if name in aliases:
            return entity
    return None


# --------------------------------------------------------------------------- #
# Sacra prose / table parsing
# --------------------------------------------------------------------------- #

def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[\"A-Z0-9$])", text.replace("\n", " "))
    return [re.sub(r"\s+", " ", item).strip() for item in parts if item.strip()]


def build_candidate(*, match_literal: str, match_start: int, before: str, after: str,
                    sentence: str, quote: str, page_company_entity: str, url: str,
                    slice_key: str, extraction_method: str, origin: dict[str, Any] | None,
                    row_type: str = "", forced_period_label: str = "",
                    default_year: int | None = None,
                    accepted_window: Sequence[str] | None = None,
                    company_override: str = "") -> RevenueCandidate:
    """Turn one quoted figure into a candidate with explicit accept/reject reasons."""
    window = f"{before} {match_literal} {after}"
    reasons: list[str] = []
    value = parse_amount(match_literal)
    if value is None:
        reasons.append("amount_unresolved")
        value = 0.0

    lowered = window.lower()
    if any(token.lower() in lowered for token in _NON_REVENUE_CONTEXT):
        reasons.append("not_company_revenue_context")
    if not any(token.lower() in lowered for token in
               [label.lower() for label in _REVENUE_LABEL]):
        reasons.append("revenue_label_missing")

    subject_kind, subject_name = nearest_subject(sentence, match_start)
    product_scope = subject_name if subject_kind == "product" else ""
    if product_scope:
        reasons.append("product_scope_excluded")
    entity_id = company_override or page_company_entity
    trailing_owner = re.search(r"\bfor\s+(OpenAI|Anthropic)\b", after[:40])
    if trailing_owner:
        resolved_trailing = entity_for_alias(trailing_owner.group(1))
        if resolved_trailing:
            entity_id = resolved_trailing
    elif subject_kind == "company" and not company_override:
        resolved = entity_for_alias(subject_name)
        if resolved:
            entity_id = resolved
    if subject_kind == "" and not trailing_owner and not page_company_entity:
        reasons.append("company_unresolved")

    if forced_period_label and re.fullmatch(r"20\d\d", forced_period_label.strip()):
        period, period_start, period_end = _year_bounds(int(forced_period_label.strip()))
        period_basis, year_source = "annual", "explicit"
    else:
        resolved = resolve_reference_period(
            [after, before] if not forced_period_label else [forced_period_label, after],
            default_year=default_year)
        if resolved is None:
            reasons.append("reference_period_unresolved")
            period = period_start = period_end = ""
            period_basis = ""
            year_source = ""
        else:
            period, period_start, period_end, period_basis = resolved[0]
            year_source = resolved[1]

    if period_basis == "annual" and re.search(r"\bQ[1-4]\b", after[:32]):
        # "from $5.7B in Q1 to $6.7B in Q2" are quarterly figures. Read as the year they collide in one annual cell
        # (the quality gate quarantined the second one every run) and, worse, a quarter would be stored as a year.
        reasons.append("quarterly_figure_not_annual")
    if period_basis == "annual" and re.search(r"\b(?:first|second)[- ]half\b|\bH[12]\b|\b[12]H\b", after[:64], re.I):
        # "$16.3B in recognized revenue in the first half of 2026" is six months, not the year 2026.
        reasons.append("half_year_figure_not_annual")
    identity = classify_identity(window, row_type=row_type)
    metric_id = classify_metric(
        window, period_basis=period_basis, row_type=row_type,
        cue_window=sentence[max(0, match_start - 160): match_start + len(match_literal)])
    if period_basis == "annual" and metric_id != METRIC_FORWARD_PROJECTION:
        # A whole calendar year without annualization language is not a
        # monthly run-rate point; keep the identity honest instead of guessing.
        metric_id = METRIC_TRAILING_REVENUE
    if value and not reasons and value < MINIMUM_COMPANY_REVENUE_USD:
        reasons.append("below_company_revenue_scale")
    if accepted_window and period_start and period_end:
        start, end = accepted_window
        if period_end > end or period_start < start:
            reasons.append("outside_accepted_reference_window")

    citation = dict(origin or {})
    citation.setdefault("origin_publisher", "")
    citation.setdefault("origin_title", "")
    citation.setdefault("origin_url", "")
    citation.setdefault("origin_quote", "")
    citation.setdefault("additional_citations", [])
    return RevenueCandidate(
        entity_id=entity_id,
        provider_field=provider_field_for(metric_id),
        metric_id=metric_id,
        observation_identity=identity,
        methodology_regime=methodology_regime_for(metric_id, identity),
        raw_metric_label=raw_metric_label(window),
        period=period, period_start=period_start, period_end=period_end,
        period_basis=period_basis, value=value, currency="USD",
        raw_quote=_collapse(quote)[:600],
        publisher_url=url, origin_citation=citation,
        extraction_method=extraction_method, slice_key=slice_key,
        product_scope=product_scope, diagnostics=tuple(reasons),
        period_year_source=year_source)


def parse_sacra_page(page_html: str, *, page: dict[str, str],
                     parser_version: str = SACRA_PARSER_VERSION
                     ) -> tuple[list[RevenueCandidate], dict[str, Any]]:
    """Extract company-level revenue observations from one Sacra profile page."""
    candidates: list[RevenueCandidate] = []
    diagnostics: list[dict[str, Any]] = []
    url = page["url"]
    slice_key = f"sacra:{page['slug']}"

    prose = extract_revenue_prose(page_html)
    if prose:
        for sentence in _sentences(prose):
            for match in _MONEY_RE.finditer(sentence):
                candidates.append(build_candidate(
                    match_literal=match.group(0), match_start=match.start(),
                    before=sentence[max(0, match.start() - 70): match.start()],
                    after=sentence[match.end(): match.end() + 50],
                    sentence=sentence, quote=sentence,
                    page_company_entity=page["entity_id"], url=url,
                    slice_key=slice_key,
                    extraction_method="sacra_revenue_prose",
                    origin={"origin_publisher": SACRA_PUBLISHER,
                            "origin_title": f"Sacra public profile: {page['company']}",
                            "origin_url": url,
                            "origin_quote": _collapse(sentence)[:600]}))
    else:
        diagnostics.append({"slice_key": slice_key, "code": "revenue_section_missing",
                            "detail": url})

    table_rows = extract_metric_rows(page_html)
    redacted_rows = 0
    for row in table_rows:
        if row.redacted:
            redacted_rows += 1
            diagnostics.append({
                "slice_key": slice_key, "code": "paywalled_measurement_redacted",
                "period_label": row.time_label, "metric_label": row.metric_label,
                "detail": "upstream redaction is a coverage gap, not a zero revenue value"})
            continue
        first = row.citations[0] if row.citations else {}
        candidates.append(build_candidate(
            match_literal=row.measurement, match_start=len(row.metric_label) + 1,
            before=f"{row.metric_label} ", after=row.row_type,
            sentence=row.metric_label,
            quote=first.get("quote") or row.measurement,
            page_company_entity=page["entity_id"], url=url, slice_key=slice_key,
            extraction_method="sacra_revenue_metrics_table",
            origin={"origin_publisher": first.get("publisher", ""),
                    "origin_title": first.get("title", ""),
                    "origin_url": first.get("url", ""),
                    "origin_quote": first.get("quote", ""),
                    "additional_citations": [dict(item) for item in row.citations[1:]]},
            row_type=row.row_type, forced_period_label=row.time_label))

    summary = {
        "slice_key": slice_key, "url": url, "entity_id": page["entity_id"],
        "content_sha256": _sha256(page_html),
        "semantic_fingerprint": semantic_fingerprint(page_html),
        "prose_characters": len(prose),
        "candidate_count": len(candidates),
        "accepted_count": sum(1 for item in candidates if item.accepted),
        "metric_row_count": len(table_rows),
        "paywalled_row_count": redacted_rows,
        "parser_version": parser_version,
        "chart_reading_note": CHART_READING_PROHIBITED,
    }
    return candidates, {"per_page": [summary], "diagnostics": diagnostics}


# --------------------------------------------------------------------------- #
# TickerTrends frozen seed parsing
# --------------------------------------------------------------------------- #

def parse_tickertrends_article(*, body_html: str, url: str, published_at: datetime,
                               parser_version: str = TICKERTRENDS_PARSER_VERSION,
                               accepted_window: Sequence[str] = TICKERTRENDS_ACCEPTED_WINDOW,
                               ) -> tuple[list[RevenueCandidate], dict[str, Any]]:
    """Extract explicitly stated monthly ARR points from the frozen 2026H1 essay."""
    text = strip_html(body_html, drop_figures=True)
    candidates: list[RevenueCandidate] = []
    slice_key = f"tickertrends:{TICKERTRENDS_ARTICLE_SLUG}"

    for sentence in _sentences(text):
        for match in _MONEY_RE.finditer(sentence):
            candidates.append(build_candidate(
                match_literal=match.group(0), match_start=match.start(),
                before=sentence[max(0, match.start() - 70): match.start()],
                after=sentence[match.end(): match.end() + 60],
                sentence=sentence, quote=sentence,
                page_company_entity="", url=url, slice_key=slice_key,
                extraction_method="tickertrends_frozen_article_body",
                origin={"origin_publisher": "TickerTrends",
                        "origin_title": TICKERTRENDS_ARTICLE_SLUG,
                        "origin_quote": _collapse(sentence)[:600]},
                default_year=published_at.year,
                accepted_window=accepted_window, row_type=""))

    summary = {
        "slice_key": slice_key, "url": url,
        "content_sha256": _sha256(body_html),
        "semantic_fingerprint": tickertrends_semantic_fingerprint(candidates),
        "accepted_window": list(accepted_window),
        "candidate_count": len(candidates),
        "accepted_count": sum(1 for item in candidates if item.accepted),
        "parser_version": parser_version,
        "chart_reading_note": CHART_READING_PROHIBITED,
    }
    return candidates, {"per_page": [summary], "diagnostics": []}


def tickertrends_semantic_fingerprint(candidates: Iterable[RevenueCandidate]) -> str:
    """Fingerprint the admitted numeric claims, never the surrounding markup.

    Substack re-serialises ``body_html`` between fetches — whitespace, image
    proxy hosts and embed wrappers all drift while the numbers stay identical.
    Hashing raw bytes would therefore report a new release on every probe and
    re-baseline the main sequence for no reason.  This covers exactly what the
    parser admits: entity, reference period, value, observation identity, metric
    family and the raw label the author used.
    """
    admitted = [
        {
            "entity_id": item.entity_id,
            "period": item.period,
            "value": repr(item.value),
            "observation_identity": item.observation_identity,
            "metric_id": item.metric_id,
            "raw_metric_label": item.raw_metric_label,
            **({"product_scope": item.product_scope} if item.product_scope else {}),
        }
        for item in candidates
        if item.accepted
    ]
    admitted.sort(key=lambda row: (row["entity_id"], row["period"],
                                   row["metric_id"], row["value"],
                                   row.get("product_scope", "")))
    return _sha256(_stable_json(admitted))


def load_frozen_article(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _parse_iso(value: str) -> datetime:
    text = str(value).strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def methodology_fingerprint(semantic: str, latest_period: str, parser_version: str) -> str:
    """Bind the semantic layout and parser version together.

    `latest_period` is accepted for the call sites but is NOT part of the hash: the newest period on the page is
    data, not methodology. It used to be hashed, so every new data point (OpenAI 2025-12 -> 2026-09, Anthropic
    2026-05 -> 2026-07) changed the fingerprint, the discovery step called it `methodology_drift` and stopped, and the
    source could never ingest a newer period again (G0 S25, 2026-10-22).
    """
    return _sha256(_stable_json({
        "semantic_fingerprint": semantic,
        "parser_version": parser_version,
        "methodology_regime": METHODOLOGY_REGIME_THIRD_PARTY_ESTIMATE,
    }))


# --------------------------------------------------------------------------- #
# TickerTrends research notes
# --------------------------------------------------------------------------- #
#
# The notes restate TickerTrends' own tracked ARR, quote other outlets (Bloomberg, FT, Axios ...), give
# product-line ARR (Claude Code, Codex, ChatGPT Ads) and closed-quarter revenue.  None of that is authoritative
# on its own, and none of it is thrown away: every figure keeps the identity of whoever stated it, the product
# it describes and the period basis it was stated on, so the consumer can compare like with like.  What a note
# cannot support is refused with a reason code and kept in the artifact's diagnostics:
# no resolvable date, no resolvable subject, increments instead of levels, cost/financing items.

_NOTE_PRODUCTS: tuple[tuple[str, str, str], ...] = (
    # (phrase as written, canonical product, owning entity); phrases that contain another name come first.
    ("OpenAI Codex", "Codex", "OPENAI"),
    ("Claude mobile app", "Claude mobile app", "ANTHROPIC"),
    ("ChatGPT Ads", "ChatGPT Ads", "OPENAI"),
    ("Claude Code", "Claude Code", "ANTHROPIC"),
    ("Codex", "Codex", "OPENAI"),
    ("ChatGPT", "ChatGPT", "OPENAI"),
)
_NOTE_COMPANIES: tuple[tuple[str, str], ...] = (
    ("OpenAI", "OPENAI"), ("Anthropic", "ANTHROPIC"), ("Claude", "ANTHROPIC"))
_NOTE_MEDIA = (
    "The Information", "Reuters", "Bloomberg", "TechCrunch", "Fortune", "Financial Times", "FT",
    "Wall Street Journal", "WSJ", "Axios", "CNBC", "Business Insider", "Forbes", "Semafor",
    "The Verge", "New York Times", "NYT")
_NOTE_MEDIA_RE = re.compile(r"\b(" + "|".join(re.escape(item) for item in _NOTE_MEDIA) + r")\b")
_NOTE_MEDIA_CANONICAL = {"FT": "Financial Times", "WSJ": "Wall Street Journal",
                         "NYT": "New York Times"}
_NOTE_COMPANY_SAID_RE = re.compile(
    r"\b(?:OpenAI|Anthropic)(?:['’]s)?\s+(?:reported|said|says|disclosed|announced|confirmed|revealed)\b"
    r"|\bthe company (?:said|says|reported|disclosed|announced)\b", re.I)
_NOTE_GENERIC_REPORT_RE = re.compile(
    r"\b(?:reported|reports|reportedly|headlines?|according to)\b", re.I)
_NOTE_TRACKING_RE = re.compile(r"\b(?:tracked|tracking|tracker|TickerTrends|our)\b", re.I)
_NOTE_PROJECTION_RE = re.compile(
    r"\b(?:expects?|expected|projects?|projected|projection|targets?|targeting|forecasts?|"
    r"anticipates?|anticipated|guidance|aims?|on pace)\b", re.I)
_NOTE_CLAUSE_BREAK_RE = re.compile(
    r";|:|\bwhile\b|\bversus\b|\bvs\b\.?|\bwhereas\b|\bcompared (?:with|to)\b|\bbut\b", re.I)
_NOTE_DELTA_BEFORE_RE = re.compile(
    r"(?:increase[ds]?|rose|grew|adding|added|adds?|gain(?:ed)?|jump(?:ed)?)"
    r"(?:\s+(?:by|of))?\s+(?:approximately\s+|about\s+|roughly\s+|around\s+)?$", re.I)
_NOTE_DELTA_AFTER_RE = re.compile(
    r"^\s*(?:billion|bn|[BMT])?\s*(?:increase|gain|rise|jump|growth|decline|decrease|difference)\b", re.I)
_NOTE_DELTA_SENTENCE_RE = re.compile(r"\b(?:difference|gap)\b", re.I)
_NOTE_LATEST_RE = re.compile(r"\b(?:latest|current(?:ly)?|today|now)\b", re.I)
_NOTE_BOUND_RE = (
    ("lower_bound", re.compile(
        r"(?:more than|over|at least|surpass(?:ed|ing)?|exceed(?:ed|ing)?|above)\s+(?:an?\s+)?$", re.I)),
    ("upper_bound", re.compile(r"(?:less than|under|below|up to)\s+(?:an?\s+)?$", re.I)),
    ("approximate", re.compile(
        r"(?:approximately|about|roughly|around|nearly|almost|approaching|close to|~)\s*$", re.I)),
)
_MONTH_ABBREVIATIONS = {
    "Jan": "January", "Feb": "February", "Mar": "March", "Apr": "April", "Jun": "June",
    "Jul": "July", "Aug": "August", "Sept": "September", "Sep": "September", "Oct": "October",
    "Nov": "November", "Dec": "December"}
_MONTH_ABBREVIATION_RE = re.compile(
    r"\b(" + "|".join(sorted(_MONTH_ABBREVIATIONS, key=len, reverse=True)) + r")\b(?:\.(?=\s*\d))?")
_NOTE_MONTH = "|".join(sorted(_MONTH_NAMES, key=len, reverse=True))
_NOTE_DATE_RE = re.compile(
    rf"(?P<day>\b(?P<dm>{_NOTE_MONTH})\s+(?P<dd>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s*(?P<dy>20\d\d))?\b)"
    rf"|(?P<quarter>\bQ(?P<qn>[1-4])(?:\s+(?P<qy>20\d\d))?\b)"
    rf"|(?P<month>\b(?P<mm>{_NOTE_MONTH})(?:,?\s+(?P<my>20\d\d))?\b)")
_NOTE_RELEVANCE_RE = re.compile(r"\b(?:ARR|revenue|run[- ]?rate)\b", re.I)
_NOTE_MAX_ATTRIBUTION_GAP = 40


def note_is_relevant(entry: dict[str, Any]) -> bool:
    """Archive listing filter: public, inside the notes window, and about revenue/ARR."""
    if str(entry.get("post_date") or "")[:10] < TICKERTRENDS_NOTES_START:
        return False
    if str(entry.get("slug") or "") in {"", TICKERTRENDS_ARTICLE_SLUG}:
        return False
    if str(entry.get("audience") or "everyone") != "everyone":
        return False
    text = " ".join(str(entry.get(key) or "") for key in
                    ("title", "subtitle", "description", "search_engine_title", "slug"))
    return bool(_NOTE_RELEVANCE_RE.search(text.replace("-", " ")))


def expand_month_abbreviations(text: str) -> str:
    """``Aug. 12`` -> ``August 12`` so dates survive sentence splitting and period resolution."""
    return _MONTH_ABBREVIATION_RE.sub(lambda m: _MONTH_ABBREVIATIONS[m.group(1)], text)


def _note_mentions(sentence: str) -> list[tuple[int, int, str, str]]:
    """Company and product names in order: (start, end, owning entity, product or '')."""
    found: list[tuple[int, int, str, str]] = []
    for phrase, product, owner in _NOTE_PRODUCTS:
        for match in re.finditer(rf"\b{re.escape(phrase)}\b", sentence, re.I):
            found.append((match.start(), match.end(), owner, product))
    for phrase, owner in _NOTE_COMPANIES:
        for match in re.finditer(rf"\b{re.escape(phrase)}\b", sentence):
            found.append((match.start(), match.end(), owner, ""))
    kept: list[tuple[int, int, str, str]] = []
    for item in sorted(found, key=lambda row: (row[0], -(row[1] - row[0]))):
        if any(other[0] <= item[0] and item[1] <= other[1] and other != item for other in kept):
            continue
        kept.append(item)
    return kept


def _note_subject(sentence: str, mentions: Sequence[tuple[int, int, str, str]],
                  amount_start: int, amount_end: int) -> tuple[int, int, str, str] | None:
    """The name an amount belongs to: ``... for OpenAI Codex`` after it, else the nearest name before."""
    for mention in mentions:
        if mention[3] and 0 <= mention[0] - amount_end <= 2:
            return mention  # "$2.5 billion Claude Code run rate": the product named right after the figure
    trailing = re.match(r"[^.;:]{0,30}?\bfor\s+(?:the\s+)?", sentence[amount_end: amount_end + 60])
    if trailing:
        position = amount_end + trailing.end()
        for mention in mentions:
            if mention[0] == position:
                return mention
    before = [mention for mention in mentions if mention[1] <= amount_start]
    return max(before, key=lambda mention: mention[1]) if before else None


def _note_year(month: int, published: date, explicit: str, *, allow_future: bool) -> tuple[int, str]:
    if explicit:
        return int(explicit), "explicit"
    year = published.year
    if not allow_future and month > published.month + 1:
        year -= 1  # a month still to come cannot be a reading already published
    return year, "publication_year"


def _note_period_mentions(sentence: str, published: date, *, allow_future: bool) -> list[dict[str, Any]]:
    mentions: list[dict[str, Any]] = []
    for match in _NOTE_DATE_RE.finditer(sentence):
        if match.group("day"):
            month, day = _MONTH_NAMES[match.group("dm")], int(match.group("dd"))
            year, source = _note_year(month, published, match.group("dy") or "", allow_future=allow_future)
            try:
                iso = date(year, month, day).isoformat()
            except ValueError:
                continue
            period = (iso, iso, iso, "instant")
        elif match.group("quarter"):
            quarter = int(match.group("qn"))
            first_month = _QUARTER_BOUNDS[quarter][0]
            year, source = _note_year(first_month, published, match.group("qy") or "",
                                      allow_future=allow_future)
            period = (*_quarter_bounds(year, quarter), "quarter")
        else:
            month = _MONTH_NAMES[match.group("mm")]
            year, source = _note_year(month, published, match.group("my") or "", allow_future=allow_future)
            period = (*_month_bounds(year, month), "calendar_month")
        mentions.append({"start": match.start(), "end": match.end(), "period": period,
                         "year_source": source})
    return mentions


def _span_gap(first: tuple[int, int], second: tuple[int, int]) -> int:
    if first[1] <= second[0]:
        return second[0] - first[1]
    if second[1] <= first[0]:
        return first[0] - second[1]
    return 0


def _assign_periods(amounts: Sequence[tuple[int, int]], mentions: Sequence[dict[str, Any]]
                    ) -> list[dict[str, Any] | None]:
    """Pair each amount with the date the author wrote for it.

    One date per amount in the same order is the usual shape (``$X on July 6, $Y on July 13``); a single
    date governs a whole comparison (``As of August 10, A was $X versus B at $Y``); anything else falls back
    to the nearest date within a short distance.  Amounts left without a date are the caller's to refuse.
    """
    if amounts and len(mentions) == len(amounts):
        return list(mentions)
    if amounts and len(mentions) == 1:
        return [mentions[0]] * len(amounts)
    assigned: list[dict[str, Any] | None] = [None] * len(amounts)
    pairs = sorted((_span_gap(amount, (mention["start"], mention["end"])), index, position)
                   for index, amount in enumerate(amounts)
                   for position, mention in enumerate(mentions))
    used_amounts: set[int] = set()
    used_mentions: set[int] = set()
    for gap, index, position in pairs:
        if gap > _NOTE_MAX_ATTRIBUTION_GAP:
            break
        if index in used_amounts or position in used_mentions:
            continue
        assigned[index] = mentions[position]
        used_amounts.add(index)
        used_mentions.add(position)
    for index, amount in enumerate(amounts):
        if assigned[index] is not None:
            continue
        near = [(gap, position) for gap, idx, position in pairs
                if idx == index and gap <= _NOTE_MAX_ATTRIBUTION_GAP]
        if near:
            assigned[index] = mentions[min(near)[1]]
    return assigned


def _note_clause(sentence: str, start: int, end: int) -> tuple[str, int, int]:
    """The part of the sentence an amount is attributed within (cut at ';', ':', 'while', 'versus' ...)."""
    left = 0
    right = len(sentence)
    for match in _NOTE_CLAUSE_BREAK_RE.finditer(sentence):
        if match.end() <= start:
            left = match.end()
        elif match.start() >= end:
            right = match.start()
            break
    return sentence[left:right], left, right


def _note_identity(clause: str) -> tuple[str, str, str]:
    """(observation identity, origin publisher, attributed-to) from the words around one amount."""
    media = _NOTE_MEDIA_RE.search(clause)
    outlet = _NOTE_MEDIA_CANONICAL.get(media.group(1), media.group(1)) if media else ""
    if _NOTE_PROJECTION_RE.search(clause):
        return OBSERVATION_IDENTITY_PROJECTION, outlet or "TickerTrends", outlet
    if media:
        return OBSERVATION_IDENTITY_MEDIA, outlet, outlet
    if _NOTE_COMPANY_SAID_RE.search(clause):
        return OBSERVATION_IDENTITY_COMPANY, "company statement via TickerTrends", "company"
    if _NOTE_TRACKING_RE.search(clause):
        return OBSERVATION_IDENTITY_ESTIMATE, "TickerTrends", "TickerTrends"
    if _NOTE_GENERIC_REPORT_RE.search(clause):
        return OBSERVATION_IDENTITY_MEDIA, "unnamed media reports via TickerTrends", "unnamed media"
    return OBSERVATION_IDENTITY_ESTIMATE, "TickerTrends", "TickerTrends"


def _note_qualifier(before: str) -> str:
    for name, pattern in _NOTE_BOUND_RE:
        if pattern.search(before):
            return name
    return ""


def parse_tickertrends_note(article: dict[str, Any], *,
                            parser_version: str = TICKERTRENDS_NOTES_PARSER_VERSION
                            ) -> tuple[list[RevenueCandidate], dict[str, Any]]:
    """Every explicit dollar amount of one note, with its identity, scope, basis and refusal reasons."""
    slug = str(article.get("slug") or "")
    title = str(article.get("title") or "")
    url = str(article.get("canonical_url") or f"https://blog.tickertrends.io/p/{slug}")
    published_at = _parse_iso(article.get("post_date", ""))
    published_day = published_at.date()
    body_html = str(article.get("body_html") or "")
    text = expand_month_abbreviations(strip_html(body_html, drop_figures=True))
    slice_key = f"tickertrends:{slug}"

    title_mentions = _note_mentions(expand_month_abbreviations(title))
    title_subjects = {(item[2], item[3]) for item in title_mentions}
    carried: tuple[str, str] | None = next(iter(title_subjects)) if len(title_subjects) == 1 else None
    candidates: list[RevenueCandidate] = []
    previous = title
    for sentence in _sentences(text):
        mentions = _note_mentions(sentence)
        amounts = list(_MONEY_RE.finditer(sentence))
        if amounts:
            projecting = bool(_NOTE_PROJECTION_RE.search(sentence))
            periods = _assign_periods([(item.start(), item.end()) for item in amounts],
                                      _note_period_mentions(sentence, published_day,
                                                            allow_future=projecting))
            sentence_is_delta = bool(_NOTE_DELTA_SENTENCE_RE.search(sentence))
            context = f"{title} {previous} {sentence}"
            for match, resolved in zip(amounts, periods):
                reasons: list[str] = []
                before = sentence[:match.start()]
                after = sentence[match.end():]
                value = parse_amount(match.group(0))
                if value is None:
                    reasons.append("amount_unresolved")
                    value = 0.0
                if sentence_is_delta or _NOTE_DELTA_BEFORE_RE.search(before[-40:]) \
                        or _NOTE_DELTA_AFTER_RE.match(after):
                    reasons.append("delta_not_level")
                clause, left, right = _note_clause(sentence, match.start(), match.end())
                local = sentence[max(left, match.start() - 80): min(right, match.end() + 60)].lower()
                if any(token.lower() in local for token in _NON_REVENUE_CONTEXT):
                    reasons.append("not_company_revenue_context")
                if not any(label.lower() in context.lower() for label in _REVENUE_LABEL):
                    reasons.append("revenue_label_missing")

                subject = _note_subject(sentence, mentions, match.start(), match.end())
                inherited = False
                if subject is not None:
                    entity_id, product_scope = subject[2], subject[3]
                elif carried is not None:
                    (entity_id, product_scope), inherited = carried, True
                else:
                    entity_id, product_scope = "", ""
                    reasons.append("company_unresolved")

                period = period_start = period_end = period_basis = year_source = ""
                if resolved is not None:
                    period, period_start, period_end, period_basis = resolved["period"]
                    year_source = resolved["year_source"]
                elif _NOTE_LATEST_RE.search(sentence):
                    period = period_start = period_end = published_day.isoformat()
                    period_basis, year_source = "instant", "publication_date"
                else:
                    reasons.append("reference_period_unresolved")

                identity, origin_publisher, attributed_to = _note_identity(clause)
                row_type = "projection" if identity == OBSERVATION_IDENTITY_PROJECTION else ""
                metric_id = classify_metric(
                    clause, period_basis=period_basis, row_type=row_type,
                    cue_window=f"{previous[-160:]} {sentence[max(0, match.start() - 160): match.end()]}")
                if metric_id == METRIC_REPORTED_ARR and identity != OBSERVATION_IDENTITY_COMPANY:
                    # Someone else's "ARR" is their run-rate estimate, never a contract ARR.
                    metric_id = METRIC_ANNUALIZED_RUN_RATE
                if metric_id == METRIC_TRAILING_REVENUE and period_basis == "instant":
                    metric_id = METRIC_ANNUALIZED_RUN_RATE  # a level "as of a day" is a run rate
                if period_start and period_start > published_day.isoformat() \
                        and identity != OBSERVATION_IDENTITY_PROJECTION:
                    reasons.append("period_after_publication")
                if value and not reasons and value < MINIMUM_COMPANY_REVENUE_USD:
                    reasons.append("below_company_revenue_scale")

                citation = {
                    "origin_publisher": origin_publisher, "origin_title": title, "origin_url": url,
                    "origin_quote": _collapse(sentence)[:600], "additional_citations": [],
                    "note_slug": slug, "attributed_to": attributed_to,
                    "subject_inherited": inherited}
                candidates.append(RevenueCandidate(
                    entity_id=entity_id, provider_field=provider_field_for(metric_id),
                    metric_id=metric_id, observation_identity=identity,
                    methodology_regime=methodology_regime_for(metric_id, identity),
                    raw_metric_label=raw_metric_label(f"{clause} {context}"),
                    period=period, period_start=period_start, period_end=period_end,
                    period_basis=period_basis, value=value, currency="USD",
                    raw_quote=_collapse(sentence)[:600], publisher_url=url,
                    origin_citation=citation, extraction_method="tickertrends_note_body",
                    slice_key=slice_key, product_scope=product_scope, published_at=published_at,
                    diagnostics=tuple(reasons), period_year_source=year_source,
                    value_qualifier=_note_qualifier(before[-30:])))
        if mentions:
            last = mentions[-1]
            carried = (last[2], last[3])
        previous = sentence

    summary = {
        "slice_key": slice_key, "slug": slug, "url": url, "title": title,
        "published_at": published_at.isoformat(),
        "content_sha256": _sha256(body_html),
        "semantic_fingerprint": tickertrends_semantic_fingerprint(candidates),
        "candidate_count": len(candidates),
        "accepted_count": sum(1 for item in candidates if item.accepted),
        "parser_version": parser_version,
        "chart_reading_note": CHART_READING_PROHIBITED,
    }
    return candidates, {"per_page": [summary], "diagnostics": []}


def merge_duplicate_candidates(candidates: Sequence[RevenueCandidate]
                               ) -> tuple[list[RevenueCandidate], list[dict[str, Any]]]:
    """One observation per cell: the same figure restated is merged, a changed figure is superseded.

    A cell is entity x metric x period x identity x product.  When several notes state it, the newest note
    stands; older notes with the same value are kept as additional citations, older notes with a different
    value are reported as superseded instead of silently overwritten.
    """
    groups: dict[tuple[str, ...], list[RevenueCandidate]] = {}
    for item in candidates:
        if not item.accepted:
            continue
        key = (item.entity_id, item.provider_field, item.period, item.observation_identity,
               item.product_scope)
        groups.setdefault(key, []).append(item)
    kept: list[RevenueCandidate] = []
    superseded: list[dict[str, Any]] = []
    for members in groups.values():
        order = sorted(range(len(members)), key=lambda index: (
            members[index].published_at or datetime.min.replace(tzinfo=timezone.utc), -index))
        winner = members[order[-1]]
        extra: list[dict[str, Any]] = []
        for index in order[:-1]:
            other = members[index]
            larger = max(abs(winner.value), abs(other.value)) or 1.0
            if abs(winner.value - other.value) / larger <= 0.005:
                extra.append({"note_slug": other.origin_citation.get("note_slug", ""),
                              "origin_quote": other.raw_quote[:300]})
            else:
                superseded.append({
                    "entity_id": other.entity_id, "period": other.period, "value": other.value,
                    "slice_key": other.slice_key, "reason_codes": ["superseded_by_newer_note"],
                    "raw_quote": other.raw_quote[:200]})
        if extra:
            citation = dict(winner.origin_citation)
            citation["additional_citations"] = [*citation.get("additional_citations", []), *extra]
            winner = replace(winner, origin_citation=citation)
        kept.append(winner)
    return kept, superseded


# --------------------------------------------------------------------------- #
# Adapters
# --------------------------------------------------------------------------- #

def latest_observed_period(candidates: Iterable[RevenueCandidate], today: str) -> str:
    """The newest period the pages report something about, for the dashboard's "data period".

    A forward projection (Sacra writes one for 2030) and a part year labelled as a realized year are not data of
    that period, so neither counts; periods are ordered by the day they end, because their labels do not sort
    (day, month, quarter, year).
    """
    seen = [(item.period_end, item.period) for item in candidates
            if item.accepted and item.period and item.period_start and item.period_start <= today
            and item.metric_id != METRIC_FORWARD_PROJECTION
            and not (item.period_basis == "annual" and item.metric_id == METRIC_TRAILING_REVENUE
                     and item.period_end > today)]
    return max(seen)[1] if seen else ""


class SacraPublicCompanyProfilesAdapter:
    """Read-only periodic discovery over the two registered Sacra public pages."""

    source_id = SACRA_SOURCE_ID
    dataset_id = DATASET_ID
    parser_version = SACRA_PARSER_VERSION

    def __init__(self, *, client: Any | None = None, browser: Any | None = None,
                 fixture_dir: str | Path | None = None,
                 pages: Iterable[dict[str, str]] | None = None,
                 clock: Callable[[], datetime] | None = None,
                 request_timeout: float = 45.0):
        self.client = client
        self.browser = browser
        self.fixture_dir = Path(fixture_dir) if fixture_dir else None
        self.pages = tuple(pages or SACRA_PAGES)
        self.clock = clock or _now
        self.request_timeout = request_timeout
        # One probe touches each page exactly once.  Payloads stay in memory
        # only for the discovery -> ingest handoff; raw bytes are persisted by
        # the artifact store inside fetch(), never cached here.
        self.discovered_payloads: dict[str, str] = {}
        self.browser_snapshots_used = 0

    # -- transport ---------------------------------------------------------- #

    def _fixture_path(self, page: dict[str, str]) -> Path | None:
        if self.fixture_dir is None:
            return None
        candidate = self.fixture_dir / f"sacra_{page['slug']}_public_profile.html"
        return candidate if candidate.exists() else None

    def _static_get(self, url: str) -> str:
        if self.client is not None:
            response = self.client.get(url, timeout=self.request_timeout,
                                       follow_redirects=True)
            if hasattr(response, "raise_for_status"):
                response.raise_for_status()
            return response.text
        import httpx  # imported lazily: no network dependency at import time

        response = httpx.get(url, headers={"User-Agent": _UA},
                             timeout=self.request_timeout, follow_redirects=True)
        response.raise_for_status()
        return response.text

    def _payloads(self, request: FetchRequest) -> dict[str, str]:
        supplied = (request.query_scope or {}).get("payloads") or {}
        output: dict[str, str] = {}
        for page in self.pages:
            slug = page["slug"]
            if isinstance(supplied, dict) and supplied.get(slug):
                output[slug] = str(supplied[slug])
                continue
            if slug in self.discovered_payloads:
                output[slug] = self.discovered_payloads[slug]
                continue
            fixture = self._fixture_path(page)
            if fixture is not None:
                output[slug] = fixture.read_text(encoding="utf-8")
                self.discovered_payloads[slug] = output[slug]
                continue
            try:
                payload = self._static_get(page["url"])
            except (ConnectionError, TimeoutError):
                raise
            except Exception:
                raise ConnectionError(f"sacra_page_unavailable:{page['url']}") from None
            # Single controlled browser fallback: only when the static response
            # genuinely lacks the governed revenue section, and at most once per
            # page per run.  Nothing downstream ever opens the page again.
            if not extract_revenue_prose(payload) and self.browser is not None \
                    and self.browser_snapshots_used < len(self.pages):
                self.browser_snapshots_used += 1
                rendered = str(self.browser.snapshot(page["url"]))
                if extract_revenue_prose(rendered):
                    payload = rendered
            output[slug] = payload
            self.discovered_payloads[slug] = payload
        return output

    # -- discovery / fetch -------------------------------------------------- #

    def discover(self, request: FetchRequest) -> DiscoveryResult:
        checked_at = self.clock()
        payloads = self._payloads(request)
        candidates: list[ReleaseCandidate] = []
        failures: list[AdapterFailure] = []
        diagnostics: list[dict[str, Any]] = []
        observed: list[RevenueCandidate] = []
        identity_parts: list[str] = []
        for page in self.pages:
            slug = page["slug"]
            payload = payloads.get(slug, "")
            if not payload:
                failures.append(AdapterFailure(status=IngestionStatus.UNREACHABLE,
                                               message=f"sacra_page_empty:{page['url']}",
                                               slice_key=f"sacra:{slug}"))
                continue
            page_candidates, report = parse_sacra_page(payload, page=page)
            per_page = next(iter(report.get("per_page") or []), {})
            periods = [item.period for item in page_candidates if item.period]
            page_period = max(periods, default="") if periods else ""
            observed.extend(page_candidates)
            digest = per_page.get("content_sha256", "")
            identity = f"sacra:{slug}:{page_period}:{digest}"
            identity_parts.append(identity)
            if not page_period:
                failures.append(AdapterFailure(status=IngestionStatus.PARSE_FAILED,
                                               message=f"revenue_observations_missing:{slug}",
                                               slice_key=f"sacra:{slug}"))
            candidates.append(ReleaseCandidate(
                identity=identity, period=page_period, urls=[page["url"]],
                methodology_fingerprint=methodology_fingerprint(
                    per_page.get("semantic_fingerprint", ""), page_period,
                    self.parser_version),
                metadata={"scope": slug, "entity_id": page["entity_id"],
                          "payload_sha256": digest,
                          "semantic_fingerprint": per_page.get("semantic_fingerprint", ""),
                          "latest_period": page_period,
                          "candidate_count": per_page.get("candidate_count", 0),
                          "accepted_count": per_page.get("accepted_count", 0),
                          "paywalled_row_count": per_page.get("paywalled_row_count", 0),
                          "parser_version": self.parser_version,
                          "methodology_regime": METHODOLOGY_REGIME_THIRD_PARTY_ESTIMATE}))
            diagnostics.extend(report.get("diagnostics") or [])
        status = DiscoveryStatus.PARTIAL if failures else DiscoveryStatus.NEW_RELEASE
        if not candidates:
            status = DiscoveryStatus.VALIDATION_FAILED
        return DiscoveryResult(
            source_id=request.source_id, dataset_id=request.dataset_id,
            checked_at=checked_at, status=status,
            latest_upstream_identity="SACRA:" + _sha256("|".join(sorted(identity_parts)))[:24],
            latest_available_period=latest_observed_period(observed, checked_at.date().isoformat()),
            candidates=candidates,
            diagnostics={"pages": diagnostics,
                         "browser_snapshots_used": self.browser_snapshots_used,
                         "chart_reading_note": CHART_READING_PROHIBITED})

    def fetch(self, request: FetchRequest) -> AdapterBatch:
        fetched_at = self.clock()
        payloads = (request.query_scope or {}).get("payloads") or {}
        if not isinstance(payloads, dict) or not payloads:
            payloads = self._payloads(request)
        records: list[NativeRecord] = []
        artifacts: list[AdapterArtifact] = []
        failures: list[AdapterFailure] = []
        diagnostics: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        for page in self.pages:
            slug = page["slug"]
            payload = payloads.get(slug, "")
            if not payload:
                failures.append(AdapterFailure(status=IngestionStatus.UNREACHABLE,
                                               message=f"sacra_page_empty:{page['url']}",
                                               slice_key=f"sacra:{slug}"))
                continue
            page_candidates, report = parse_sacra_page(payload, page=page)
            per_page = next(iter(report.get("per_page") or []), {})
            diagnostics.extend(report.get("diagnostics") or [])
            for candidate in page_candidates:
                # Realized revenue of a year that has not ended cannot exist: it is a part year read as the year.
                unfinished = (candidate.period_basis == "annual" and candidate.metric_id == METRIC_TRAILING_REVENUE
                              and candidate.period_end > fetched_at.date().isoformat())
                if candidate.accepted and not unfinished:
                    records.append(candidate.as_native_record())
                else:
                    rejected.append({
                        "entity_id": candidate.entity_id, "period": candidate.period,
                        "value": candidate.value, "slice_key": candidate.slice_key,
                        "reason_codes": [*candidate.diagnostics, *(["realized_year_not_finished"] if unfinished else [])],
                        "raw_quote": candidate.raw_quote[:200]})
            admitted, quarantined = partition_admissible_records(records)
            if quarantined:
                rejected.extend(quarantined)
                failures.append(AdapterFailure(
                    status=IngestionStatus.VALIDATION_FAILED,
                    message=f"quality_gate_quarantined:{slug}:"
                            f"{len(quarantined)}/{len(records)}",
                    slice_key=f"sacra:{slug}"))
            records = admitted
            if not records:
                failures.append(AdapterFailure(status=IngestionStatus.PARSE_FAILED,
                                               message=f"no_admissible_revenue:{slug}",
                                               slice_key=f"sacra:{slug}"))
            artifacts.append(AdapterArtifact(
                artifact_key=f"sacra:{slug}", payload=payload,
                query_scope={"slug": slug, "entity_id": page["entity_id"]},
                source_url=page["url"],
                source_version=per_page.get("content_sha256", "")[:16],
                media_type="text/html", retention="constrained_snapshot",
                metadata={**per_page, "excluded_candidates": [
                    {k: v for k, v in item.items() if k != "raw_quote"}
                    for item in rejected if item["slice_key"] == f"sacra:{slug}"]}))
        status = IngestionStatus.PARTIAL if failures else (
            IngestionStatus.SUCCEEDED if records else IngestionStatus.ZERO_MATCH)
        return AdapterBatch(
            source_id=request.source_id, dataset_id=request.dataset_id, status=status,
            fetched_at=fetched_at, records=records, artifacts=artifacts, failures=failures,
            provider_metadata={"parser_version": self.parser_version,
                               "pages": diagnostics,
                               "rejected_candidates": rejected,
                               "chart_reading_note": CHART_READING_PROHIBITED,
                               "browser_snapshots_used": self.browser_snapshots_used})


class TickerTrendsPublicResearchAdapter:
    """7-day re-check of one public Substack research essay.

    Two routes feed the same governed dataset:

    * the live public post API (production) — fetched once per probe, held in
      memory for the discovery -> ingest handoff, and fingerprinted semantically
      so an unchanged essay reports ``no_change``;
    * the versioned JSON seed — an explicitly pinned ``seed_path`` used by tests
      and by governed offline replay.

    The probe never guesses.  A paywalled or non-public article, a missing
    explicit seed and an unreachable host are all reported as explicit failures
    and the last accepted vintage is preserved untouched.
    """

    source_id = TICKERTRENDS_SOURCE_ID
    dataset_id = DATASET_ID
    parser_version = TICKERTRENDS_PARSER_VERSION

    def __init__(self, *, seed_path: str | Path | None = None,
                 client: Any | None = None,
                 clock: Callable[[], datetime] | None = None,
                 request_timeout: float = 45.0,
                 include_notes: bool = False,
                 note_articles: Sequence[dict[str, Any]] | None = None,
                 sleep: Callable[[float], None] | None = None):
        # An explicit seed_path pins the offline route; leaving it unset means
        # the adapter probes the live public post API.
        self.seed_path = Path(seed_path) if seed_path else None
        self.client = client
        self.clock = clock or _now
        self.request_timeout = request_timeout
        # include_notes adds the notes series (archive listing + one post each) to the essay.  Explicit
        # note_articles pin that series offline; a seed-pinned replay carries no notes unless given some.
        self.include_notes = include_notes
        self.note_articles = list(note_articles) if note_articles is not None else None
        self.sleep = sleep or time.sleep
        self.note_failures: list[str] = []
        self._notes_cache: list[dict[str, Any]] | None = None
        self.article_url = TICKERTRENDS_POST_API_URL
        # Raw JSON text stays in memory only for the discovery -> ingest handoff;
        # the artifact store persists the constrained snapshot inside fetch().
        self.discovered_payloads: dict[str, str] = {}
        self.payload_origin = ""

    # -- transport ---------------------------------------------------------- #

    def _static_get(self, url: str) -> str:
        if self.client is not None:
            response = self.client.get(url, timeout=self.request_timeout,
                                       follow_redirects=True)
            if hasattr(response, "raise_for_status"):
                response.raise_for_status()
            return response.text
        import httpx  # imported lazily: no network dependency at import time

        response = httpx.get(url, headers={"User-Agent": _UA},
                             timeout=self.request_timeout, follow_redirects=True)
        response.raise_for_status()
        return response.text

    def _seed_article(self) -> dict[str, Any]:
        """The pinned offline artifact.  An explicit but missing path is fatal."""
        if self.seed_path is None:
            return {}
        if not Path(self.seed_path).exists():
            raise FileNotFoundError(
                f"tickertrends_seed_missing:{self.seed_path}; the history seed is a "
                "version-controlled frozen artifact, not a live fetch. Drop the "
                "explicit seed_path to use the live public post API, or point it at "
                f"default_seed_path() = {default_seed_path()}")
        return load_frozen_article(self.seed_path)

    def _live_article(self) -> dict[str, Any]:
        body = self._static_get(self.article_url)
        try:
            article = json.loads(body)
        except ValueError as exc:
            raise ConnectionError(
                f"tickertrends_post_api_not_json:{self.article_url}") from exc
        if not isinstance(article, dict):
            raise ConnectionError(
                f"tickertrends_post_api_unexpected:{self.article_url}")
        # Fail closed if the essay ever stops being publicly readable: a genuine
        # paywall must surface as unreachable, never as a plausible number set.
        if bool(article.get("free_unlock_required")):
            raise ConnectionError(
                f"tickertrends_article_paywalled:{self.article_url}")
        audience = str(article.get("audience") or "")
        if audience and audience != "everyone":
            raise ConnectionError(
                f"tickertrends_article_not_public:{audience}")
        self.payload_origin = TICKERTRENDS_ORIGIN_LIVE
        self.discovered_payloads[TICKERTRENDS_ARTICLE_SLUG] = body
        return article

    def _article(self, request: FetchRequest | None = None) -> dict[str, Any]:
        supplied = ((request.query_scope or {}).get("payloads") or {}) if request else {}
        if isinstance(supplied, dict) and supplied.get(TICKERTRENDS_ARTICLE_SLUG):
            self.payload_origin = self.payload_origin or TICKERTRENDS_ORIGIN_LIVE
            return json.loads(str(supplied[TICKERTRENDS_ARTICLE_SLUG]))
        if TICKERTRENDS_ARTICLE_SLUG in self.discovered_payloads:
            return json.loads(self.discovered_payloads[TICKERTRENDS_ARTICLE_SLUG])
        article = self._seed_article()
        if article:
            self.payload_origin = TICKERTRENDS_ORIGIN_SEED
            return article
        return self._live_article()

    # -- notes series ------------------------------------------------------- #

    def _get_text_with_retry(self, url: str, *, check: Callable[[str], None] | None = None) -> str:
        """A few attempts per request: the proxy path here resets TLS handshakes now and then."""
        failure: Exception | None = None
        for attempt in range(TICKERTRENDS_FETCH_ATTEMPTS):
            try:
                body = self._static_get(url)
                if check is not None:
                    check(body)
                return body
            except Exception as exc:  # noqa: BLE001 - classified by the caller
                failure = exc
                if attempt + 1 < TICKERTRENDS_FETCH_ATTEMPTS:
                    self.sleep(1.5 * (attempt + 1))
        assert failure is not None
        raise failure

    @staticmethod
    def _json_check(url: str) -> Callable[[str], None]:
        def check(body: str) -> None:
            try:
                json.loads(body)
            except ValueError as exc:
                raise ConnectionError(f"tickertrends_api_not_json:{url}") from exc
        return check

    @staticmethod
    def _note_payload(article: dict[str, Any]) -> dict[str, Any]:
        keep = ("id", "slug", "title", "subtitle", "post_date", "canonical_url", "audience",
                "type", "body_html")
        return {key: article.get(key) for key in keep if key in article}

    def _live_notes(self) -> list[dict[str, Any]]:
        entries: dict[str, dict[str, Any]] = {}
        cursor = ""
        for _page in range(TICKERTRENDS_ARCHIVE_MAX_PAGES):
            url = TICKERTRENDS_ARCHIVE_TEMPLATE.format(limit=TICKERTRENDS_ARCHIVE_PAGE_SIZE)
            if cursor:
                url += "&cursor=" + url_quote(cursor, safe="")
            page = json.loads(self._get_text_with_retry(url, check=self._json_check(url)))
            listing = page.get("posts") if isinstance(page, dict) else None
            if not isinstance(listing, list):
                raise ConnectionError(f"tickertrends_archive_unexpected:{url}")
            for entry in listing:
                if isinstance(entry, dict) and entry.get("slug"):
                    entries.setdefault(str(entry["slug"]), entry)
            oldest = str(listing[-1].get("post_date") or "")[:10] if listing else ""
            cursor = str(page.get("nextCursor") or "")
            if not cursor or not listing or oldest < TICKERTRENDS_NOTES_START:
                break
        articles: list[dict[str, Any]] = []
        for slug, entry in entries.items():
            if not note_is_relevant(entry):
                continue
            url = TICKERTRENDS_POST_API_TEMPLATE.format(slug=slug)
            try:
                body = self._get_text_with_retry(url, check=self._json_check(url))
            except Exception as exc:  # noqa: BLE001 - one note must not take the others down
                self.note_failures.append(f"tickertrends_note_unreachable:{slug}:{type(exc).__name__}")
                continue
            article = json.loads(body)
            if not isinstance(article, dict) or article.get("free_unlock_required") \
                    or str(article.get("audience") or "everyone") != "everyone":
                self.note_failures.append(f"tickertrends_note_not_public:{slug}")
                continue
            self.discovered_payloads[slug] = body
            articles.append(article)
        return articles

    def _notes(self, request: FetchRequest | None = None) -> list[dict[str, Any]]:
        if not self.include_notes and self.note_articles is None:
            return []
        supplied = ((request.query_scope or {}).get("payloads") or {}) if request else {}
        from_probe = [json.loads(str(text)) for slug, text in supplied.items()
                      if slug != TICKERTRENDS_ARTICLE_SLUG and text] if isinstance(supplied, dict) else []
        if from_probe:
            return from_probe
        if self.note_articles is not None:
            return list(self.note_articles)
        if self._notes_cache is not None:
            return list(self._notes_cache)
        if self.seed_path is not None:
            return []
        self._notes_cache = self._live_notes()
        return list(self._notes_cache)

    def _parsed_notes(self, request: FetchRequest | None = None
                      ) -> list[tuple[dict[str, Any], list[RevenueCandidate], dict[str, Any]]]:
        parsed = []
        for article in self._notes(request):
            candidates, report = parse_tickertrends_note(article)
            parsed.append((article, candidates, next(iter(report.get("per_page") or []), {})))
        return parsed

    # -- discovery ---------------------------------------------------------- #

    def discover(self, request: FetchRequest) -> DiscoveryResult:
        """One probe, fingerprinted by admitted claims so churn is not a release."""
        checked_at = self.clock()
        article = self._article(request)
        published_at = _parse_iso(article.get("post_date", ""))
        url = str(article.get("canonical_url") or self.article_url)
        candidates, report = parse_tickertrends_article(
            body_html=str(article.get("body_html") or ""), url=url,
            published_at=published_at)
        summary = next(iter(report.get("per_page") or []), {})
        periods = [item.period for item in candidates if item.accepted and item.period]
        latest_period = max(periods, default="")
        fingerprint = str(summary.get("semantic_fingerprint", ""))
        identity = (f"tickertrends:{TICKERTRENDS_ARTICLE_SLUG}:"
                    f"{latest_period}:{fingerprint}")
        failures: list[AdapterFailure] = []
        if not candidates:
            failures.append(AdapterFailure(
                status=IngestionStatus.PARSE_FAILED,
                message="revenue_observations_missing:tickertrends",
                slice_key=f"tickertrends:{TICKERTRENDS_ARTICLE_SLUG}"))
        release_candidates = [ReleaseCandidate(
            identity=identity, period=latest_period, urls=[url],
            methodology_fingerprint=methodology_fingerprint(
                fingerprint, latest_period, self.parser_version),
            metadata={"scope": TICKERTRENDS_ARTICLE_SLUG,
                      "payload_sha256": summary.get("content_sha256", ""),
                      "semantic_fingerprint": fingerprint,
                      "latest_period": latest_period,
                      "candidate_count": summary.get("candidate_count", 0),
                      "accepted_count": summary.get("accepted_count", 0),
                      "payload_origin": self.payload_origin,
                      "parser_version": self.parser_version,
                      "methodology_regime": METHODOLOGY_REGIME_THIRD_PARTY_ESTIMATE})]
        observed = list(candidates)
        summaries = [summary]
        identities = [identity]
        for note, note_candidates, note_summary in self._parsed_notes(request):
            summaries.append(note_summary)
            observed.extend(note_candidates)
            accepted = [item for item in note_candidates if item.accepted]
            if not accepted:
                continue  # a note without a usable figure is diagnosed, not announced as a release
            newest = max(accepted, key=lambda item: (item.period_end, item.period))
            note_period = newest.period
            note_identity = (f"tickertrends:{note_summary['slug']}:{note_period}:"
                             f"{note_summary['semantic_fingerprint']}")
            identities.append(note_identity)
            release_candidates.append(ReleaseCandidate(
                identity=note_identity, period=note_period,
                urls=[str(note_summary["url"])],
                # The claims are data; only the parser version is methodology.  Hashing the claims here would
                # report methodology drift every time a note is revised.
                methodology_fingerprint=methodology_fingerprint(
                    "", note_period, TICKERTRENDS_NOTES_PARSER_VERSION),
                metadata={"scope": str(note_summary["slug"]),
                          "payload_sha256": note_summary.get("content_sha256", ""),
                          "semantic_fingerprint": note_summary["semantic_fingerprint"],
                          "latest_period": note_period,
                          "candidate_count": note_summary.get("candidate_count", 0),
                          "accepted_count": note_summary.get("accepted_count", 0),
                          "published_at": note_summary.get("published_at", ""),
                          "payload_origin": self.payload_origin or TICKERTRENDS_ORIGIN_LIVE,
                          "parser_version": TICKERTRENDS_NOTES_PARSER_VERSION,
                          "methodology_regime": METHODOLOGY_REGIME_THIRD_PARTY_ESTIMATE}))
        for message in self.note_failures:
            failures.append(AdapterFailure(
                status=IngestionStatus.UNREACHABLE, message=message,
                slice_key=f"tickertrends:{message.split(':')[1] if ':' in message else ''}"))
        upstream_identity = (f"TICKERTRENDS:{_sha256(identity)[:24]}" if len(identities) == 1
                             else f"TICKERTRENDS:{_sha256('|'.join(sorted(identities)))[:24]}")
        return DiscoveryResult(
            source_id=request.source_id, dataset_id=request.dataset_id,
            checked_at=checked_at,
            status=(DiscoveryStatus.PARTIAL if failures
                    else DiscoveryStatus.NEW_RELEASE),
            latest_upstream_identity=upstream_identity,
            latest_available_period=latest_observed_period(observed, checked_at.date().isoformat()),
            candidates=release_candidates,
            diagnostics={"per_page": summaries,
                         "payload_origin": self.payload_origin,
                         "scheduled_discovery": True,
                         "note_failures": list(self.note_failures),
                         "chart_reading_note": CHART_READING_PROHIBITED})

    def fetch(self, request: FetchRequest) -> AdapterBatch:
        fetched_at = self.clock()
        article = self._article(request)
        published_at = _parse_iso(article.get("post_date", ""))
        body_html = str(article.get("body_html") or "")
        url = str(article.get("canonical_url") or self.article_url)
        candidates, report = parse_tickertrends_article(
            body_html=body_html, url=url, published_at=published_at)
        summary = next(iter(report.get("per_page") or []), {})
        rejected: list[dict[str, Any]] = []
        accepted_candidates: list[RevenueCandidate] = []
        for candidate in candidates:
            record_candidate = RevenueCandidate(
                **{**candidate.__dict__, "published_at": published_at})
            if candidate.accepted:
                accepted_candidates.append(record_candidate)
            else:
                rejected.append({"entity_id": candidate.entity_id,
                                 "period": candidate.period, "value": candidate.value,
                                 "slice_key": candidate.slice_key,
                                 "reason_codes": list(candidate.diagnostics),
                                 "raw_quote": candidate.raw_quote[:200]})
        artifacts: list[AdapterArtifact] = []

        parsed_notes = self._parsed_notes(request)
        note_accepted: list[RevenueCandidate] = []
        for note, note_candidates, note_summary in parsed_notes:
            note_rejected = [
                {"entity_id": item.entity_id, "period": item.period, "value": item.value,
                 "slice_key": item.slice_key, "reason_codes": list(item.diagnostics),
                 "raw_quote": item.raw_quote[:200]}
                for item in note_candidates if not item.accepted]
            rejected.extend(note_rejected)
            note_accepted.extend(item for item in note_candidates if item.accepted)
            artifacts.append(AdapterArtifact(
                artifact_key=f"tickertrends:{note_summary['slug']}",
                payload=self._note_payload(note),
                query_scope={"slug": note_summary["slug"],
                             "parser_version": TICKERTRENDS_NOTES_PARSER_VERSION},
                source_url=str(note_summary["url"]),
                source_version=str(note_summary.get("content_sha256", ""))[:16],
                media_type="application/json", retention="constrained_snapshot",
                metadata={**note_summary, "payload_origin": self.payload_origin or TICKERTRENDS_ORIGIN_LIVE,
                          "excluded_candidates": note_rejected}))
        if parsed_notes:
            # Several notes restate the same reading: merge restatements, supersede changed figures.
            merged, superseded = merge_duplicate_candidates([*accepted_candidates, *note_accepted])
            rejected.extend(superseded)
        else:
            merged = accepted_candidates
        records: list[NativeRecord] = [item.as_native_record() for item in merged]
        admitted, quarantined = partition_admissible_records(records)
        failures: list[AdapterFailure] = []
        total = len(records)
        records = admitted
        if quarantined:
            rejected.extend(quarantined)
            failures.append(AdapterFailure(
                status=IngestionStatus.VALIDATION_FAILED,
                message=f"quality_gate_quarantined:{len(quarantined)}/{total}",
                slice_key=f"tickertrends:{TICKERTRENDS_ARTICLE_SLUG}"))
        for message in self.note_failures:
            failures.append(AdapterFailure(
                status=IngestionStatus.UNREACHABLE, message=message,
                slice_key=f"tickertrends:{message.split(':')[1] if ':' in message else ''}"))
        status = IngestionStatus.PARTIAL if failures and records else (
            IngestionStatus.SUCCEEDED if records else IngestionStatus.ZERO_MATCH)
        essay_slice = f"tickertrends:{TICKERTRENDS_ARTICLE_SLUG}"
        artifacts.insert(0, AdapterArtifact(
            artifact_key=essay_slice, payload=article,
            query_scope={"slug": TICKERTRENDS_ARTICLE_SLUG,
                         "accepted_reference_period": list(TICKERTRENDS_ACCEPTED_WINDOW)},
            source_url=url, source_version=str(summary.get("content_sha256", ""))[:16],
            media_type="application/json", retention="constrained_snapshot",
            metadata={**summary, "published_at": published_at.isoformat(),
                      "payload_origin": self.payload_origin,
                      "excluded_candidates": [item for item in rejected
                                              if item.get("slice_key") == essay_slice]}))
        return AdapterBatch(
            source_id=request.source_id, dataset_id=request.dataset_id, status=status,
            fetched_at=fetched_at, records=records, failures=failures,
            artifacts=artifacts,
            provider_metadata={
                "parser_version": self.parser_version,
                "notes_parser_version": TICKERTRENDS_NOTES_PARSER_VERSION if parsed_notes else "",
                "notes_ingested": [item[2]["slug"] for item in parsed_notes],
                "published_at": published_at.isoformat(),
                "accepted_reference_period": list(TICKERTRENDS_ACCEPTED_WINDOW),
                "rejected_candidates": rejected,
                "chart_reading_note": CHART_READING_PROHIBITED,
                "payload_origin": self.payload_origin,
                "scheduled_discovery": True})


def default_seed_path() -> Path:
    """Location of the version-controlled TickerTrends offline artifact.

    The live route is the production path; this seed exists so tests and
    governed offline replays can pin the 2026H1 history without a network read.
    """
    from ...config import REPO_ROOT

    return (REPO_ROOT / "tests" / "fixtures" / "frontier_ai_labs_revenue"
            / TICKERTRENDS_DEFAULT_SEED_FILENAME)


def revenue_record_issues(record: NativeRecord, *, seen: set[tuple[str, ...]] | None = None
                          ) -> list[str]:
    """One record's quality-gate failures; an empty list means admissible."""
    issues: list[str] = []
    key = (record.entity_id, record.provider_field, record.period,
           str(record.dimensions.get("observation_identity", "")))
    if record.dimensions.get("product_scope"):
        # A product line and its parent company legitimately share entity/metric/period/identity.
        key = key + (str(record.dimensions["product_scope"]),)
    if seen is not None:
        if key in seen:
            issues.append(f"duplicate_cell:{key}")
        seen.add(key)
    try:
        numeric = float(record.value)
    except (TypeError, ValueError):
        return issues + ["value_not_numeric"]
    if not numeric > 0:
        issues.append(f"non_positive_revenue:{key}")
    if numeric < MINIMUM_COMPANY_REVENUE_USD:
        issues.append(f"below_company_revenue_scale:{key}")
    if record.currency != "USD":
        issues.append(f"currency_unsupported:{record.currency}")
    if not record.period or not record.period_start or not record.period_end:
        issues.append(f"reference_period_incomplete:{key}")
    for dimension in ("observation_identity", "methodology_regime", "raw_metric_label"):
        if not record.dimensions.get(dimension):
            issues.append(f"{dimension}_missing:{key}")
    citation = record.raw.get("origin_citation") or {}
    if not record.raw.get("raw_quote"):
        issues.append(f"raw_quote_missing:{key}")
    if not record.raw.get("publisher_url"):
        issues.append(f"publisher_url_missing:{key}")
    if not citation.get("origin_publisher") and not citation.get("origin_title"):
        issues.append(f"citation_chain_incomplete:{key}")
    return issues


def validate_frontier_labs_revenue_records(records: Sequence[NativeRecord]) -> list[str]:
    """Deterministic quality-gate diagnostics; rows are never silently dropped."""
    issues: list[str] = []
    seen: set[tuple[str, ...]] = set()
    for record in records:
        issues.extend(revenue_record_issues(record, seen=seen))
    return sorted(set(issues))


def partition_admissible_records(records: Sequence[NativeRecord]
                                 ) -> tuple[list[NativeRecord], list[dict[str, Any]]]:
    """Split records into platform observations and quarantined diagnostics.

    A record failing the gate keeps its artifact and its reason codes but never
    becomes a platform observation, so a bad parse cannot overwrite the last
    known-good value.
    """
    admitted: list[NativeRecord] = []
    quarantined: list[dict[str, Any]] = []
    seen: set[tuple[str, ...]] = set()
    for record in records:
        issues = revenue_record_issues(record, seen=seen)
        if issues:
            quarantined.append({
                "entity_id": record.entity_id, "period": record.period,
                "value": record.value, "slice_key": record.slice_key,
                "reason_codes": issues,
                "raw_quote": str(record.raw.get("raw_quote") or "")[:200]})
        else:
            admitted.append(record)
    return admitted, quarantined
