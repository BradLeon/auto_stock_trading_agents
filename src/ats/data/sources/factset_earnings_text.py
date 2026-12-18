"""Typed, deterministic text extraction for FactSet Earnings Insight reports."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from contextvars import ContextVar
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from .factset_earnings_insight import FactSetPDF, PDFPage


EXTRACTOR_VERSION = "factset-text-v1"
_SEMANTIC_SCAN: ContextVar[bool] = ContextVar('factset_semantic_scan', default=False)


def _scan_pages(document: FactSetPDF, legacy_limit: int):
    return document.pages if _SEMANTIC_SCAN.get() else document.pages[:legacy_limit]


class ReportPhase(StrEnum):
    PRE_REPORTING = "pre_reporting"
    IN_PROGRESS = "in_progress"
    SUBSTANTIALLY_COMPLETE = "substantially_complete"
    UNKNOWN_TEMPLATE = "unknown_template"


class EstimateState(StrEnum):
    ESTIMATED = "estimated"
    BLENDED = "blended"
    ACTUAL = "actual"
    NOT_APPLICABLE = "not_applicable"


class MetricGroup(StrEnum):
    COVERAGE = "coverage"
    SCORECARD = "scorecard"
    SURPRISE = "surprise"
    GROWTH = "growth"
    MARGIN = "margin"
    GUIDANCE = "guidance"
    BOTTOM_UP_EPS = "bottom_up_eps"
    VALUATION = "valuation"
    GEOGRAPHY = "geography"
    RATINGS = "ratings"
    TARGET = "target"
    REVISION_BREADTH = "revision_breadth"


class CandidateStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    QUARANTINED = "quarantined"
    CONFLICT = "conflict"
    MISSING = "missing"


class ReportPeriod(BaseModel):
    value: str
    basis: str

    @field_validator("basis")
    @classmethod
    def known_basis(cls, value: str) -> str:
        if value not in {"target_quarter", "target_year", "calendar_year",
                         "fiscal_year", "mixed_fiscal_years", "snapshot"}:
            raise ValueError("unsupported FactSet period basis")
        return value


class FactSetEvidenceAnchor(BaseModel):
    document_id: str
    version_id: str
    anchor_kind: str = "text_span"
    page_number: int = Field(ge=1)
    char_start: int = Field(default=0, ge=0)
    char_end: int = Field(default=0, ge=0)
    chart_id: str = ""
    region: tuple[float, float, float, float] | None = None
    extraction_method: str = EXTRACTOR_VERSION

    @model_validator(mode="after")
    def valid_anchor(self):
        if self.anchor_kind == "text_span" and self.char_end <= self.char_start:
            raise ValueError("text evidence requires a non-empty span")
        if self.anchor_kind == "image_region" and self.region is None:
            raise ValueError("image evidence requires a normalized region")
        return self


class FactSetCandidate(BaseModel):
    candidate_id: str = ""
    run_id: str
    entity_id: str
    provider_field: str
    metric_id: str
    metric_group: MetricGroup
    period: ReportPeriod
    estimate_state: EstimateState
    unit: str
    raw_token: str
    raw_value: str
    value: float | int | None
    source_id: str = "factset_earnings_insight_metrics"
    dataset_id: str = "sp500_earnings_insight"
    report_date: date
    known_at: datetime
    extractor_version: str = EXTRACTOR_VERSION
    evidence: list[FactSetEvidenceAnchor] = Field(default_factory=list)
    status: CandidateStatus = CandidateStatus.PENDING
    reason_codes: list[str] = Field(default_factory=list)
    dimensions: dict[str, Any] = Field(default_factory=dict)

    @field_validator("known_at")
    @classmethod
    def aware_known_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("FactSet known_at must be timezone-aware")
        return value

    @model_validator(mode="after")
    def assign_identity(self):
        if not self.candidate_id:
            if self.extractor_version.startswith("factset-text-semantic-"):
                # A repeat fetch of identical PDF bytes gets a new run time,
                # but must not mint a new candidate or observation vintage.
                source_version = self.evidence[0].version_id if self.evidence else ''
                parts = (
                    source_version, self.entity_id, self.metric_id,
                    self.period.value, self.period.basis, self.estimate_state.value,
                    self.unit, self.raw_value, self.extractor_version,
                )
            else:
                parts = (
                    self.run_id, self.entity_id, self.metric_id, self.period.value,
                    self.estimate_state.value, self.unit, self.raw_value,
                    self.extractor_version,
                )
            payload = "|".join(parts)
            self.candidate_id = hashlib.sha256(payload.encode()).hexdigest()[:24]
        if self.value is None and not self.reason_codes:
            raise ValueError("missing candidates require a reason code")
        return self


class FactSetExtractionRun(BaseModel):
    run_id: str
    document_id: str
    version_id: str
    report_date: date
    known_at: datetime
    extractor_version: str = EXTRACTOR_VERSION
    phase: ReportPhase
    template_status: str
    reporting_coverage: float | None = None
    candidates: list[FactSetCandidate] = Field(default_factory=list)
    reason_codes: list[str] = Field(default_factory=list)

    @field_validator("known_at")
    @classmethod
    def aware_run_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("FactSet extraction known_at must be timezone-aware")
        return value


_QUARTER = re.compile(r"Q\s*([1-4])\s*(20\s*\d{2})", re.I)
_COVERAGE = re.compile(
    r"(?:with|Overall,?)\s+(\d{1,3})\s*%\s+of\s+(?:the\s+)?(?:companies\s+in\s+the\s+)?"
    r"S&P\s*500\s+(?:companies\s+)?(?:reporting|have\s+reported)\s+actual\s+results",
    re.I,
)
_CONTENTS_ANCHORS = (
    "Table of Contents", "Earnings & Revenue Scorecard", "Earnings Growth",
    "Forward Estimates & Valuation",
)
_WORD_NUMBER = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11,
}
_NUMBER_TOKEN = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|\d{1,2})"


def normalize_quarter(token: str) -> str:
    match = _QUARTER.search(token)
    if not match:
        return ""
    year = "".join(match.group(2).split())
    return f"{year}Q{match.group(1)}"


def classify_document(document: FactSetPDF) -> tuple[ReportPhase, float | None, list[str]]:
    """Classify a known template and infer season phase from reporting coverage."""
    if _SEMANTIC_SCAN.get():
        titles = [page.text for page in document.pages
                  if 'EARNINGS INSIGHT' in page.text.upper()
                  and 'Key Metrics' in page.text and 'Earnings Scorecard:' in page.text]
        first = titles[0] if len(titles) == 1 else ''
        contents = ' '.join(page.text for page in document.pages
                            if 'Table of Contents' in page.text)
    else:
        first = document.pages[0].text if document.pages else ""
        contents = document.pages[1].text if len(document.pages) > 1 else ""
    reasons: list[str] = []
    if "EARNINGS INSIGHT" not in first.upper() or "FactSet" not in first:
        reasons.append("title_anchor_missing")
    missing_contents = [anchor for anchor in _CONTENTS_ANCHORS if anchor not in contents]
    if len(missing_contents) > 1:
        reasons.append("table_of_contents_unrecognized")
    if reasons:
        return ReportPhase.UNKNOWN_TEMPLATE, None, reasons
    flat = re.sub(r"\s+", " ", first)
    match = _COVERAGE.search(flat)
    coverage = float(match.group(1)) / 100 if match else None
    if coverage is None or coverage < 0.05:
        phase = ReportPhase.PRE_REPORTING
    elif coverage < 0.90:
        phase = ReportPhase.IN_PROGRESS
    else:
        phase = ReportPhase.SUBSTANTIALLY_COMPLETE
    return phase, coverage, []


def new_extraction_run(document: FactSetPDF, *, document_id: str,
                       version_id: str, known_at: datetime,
                       extractor_version: str = EXTRACTOR_VERSION) -> FactSetExtractionRun:
    phase, coverage, reasons = classify_document(document)
    identity = "|".join((version_id, extractor_version, known_at.isoformat()))
    return FactSetExtractionRun(
        run_id=hashlib.sha256(identity.encode()).hexdigest()[:24],
        document_id=document_id, version_id=version_id,
        report_date=document.report_date, known_at=known_at,
        extractor_version=extractor_version, phase=phase,
        template_status="quarantined" if reasons else "recognized",
        reporting_coverage=coverage, reason_codes=reasons)


def page_for_section(document: FactSetPDF, *anchors: str) -> PDFPage | None:
    for page in document.pages:
        text = re.sub(r"\s+", " ", page.text)
        if all(anchor.lower() in text.lower() for anchor in anchors):
            return page
    return None


class TextExtractorResult(BaseModel):
    name: str
    candidates: list[FactSetCandidate] = Field(default_factory=list)
    missing_metrics: dict[str, str] = Field(default_factory=dict)


class CandidateValidationReport(BaseModel):
    candidates: list[FactSetCandidate] = Field(default_factory=list)
    accepted: int = 0
    quarantined: int = 0
    missing: dict[str, dict[str, Any]] = Field(default_factory=dict)
    reason_counts: dict[str, int] = Field(default_factory=dict)


class CandidateConflictReport(BaseModel):
    candidates: list[FactSetCandidate] = Field(default_factory=list)
    merged_duplicates: int = 0
    conflict_identities: list[str] = Field(default_factory=list)


def _flat_page(page: PDFPage) -> tuple[str, list[int]]:
    """Collapse PDF whitespace while preserving a map to original character offsets."""
    output: list[str] = []
    offsets: list[int] = []
    pending_space = False
    for index, char in enumerate(page.text):
        if char.isspace():
            pending_space = bool(output)
            continue
        if pending_space:
            output.append(" ")
            offsets.append(index)
            pending_space = False
        output.append(char)
        offsets.append(index)
    return "".join(output), offsets


def _state(value: str, default: EstimateState) -> EstimateState:
    token = value.lower().strip()
    return EstimateState(token) if token in {item.value for item in EstimateState} else default


def _candidate(run: FactSetExtractionRun, page: PDFPage, flat: str,
               offsets: list[int], match: re.Match, *, provider_field: str,
               metric_id: str, group: MetricGroup, period: str, basis: str,
               state: EstimateState, unit: str, percent: bool = False,
               integer: bool = False, value_group: str = "value",
               dimensions: dict[str, Any] | None = None) -> FactSetCandidate:
    raw_value = re.sub(r"\s+", "", match.group(value_group))
    numeric = float(raw_value.replace(",", ""))
    value: float | int = int(numeric) if integer else numeric / (100 if percent else 1)
    start = page.char_start + offsets[match.start()]
    end_index = max(match.start(), match.end() - 1)
    end = page.char_start + offsets[end_index] + 1
    return FactSetCandidate(
        run_id=run.run_id, entity_id="SP500", provider_field=provider_field,
        metric_id=metric_id, metric_group=group,
        period=ReportPeriod(value=period, basis=basis), estimate_state=state,
        unit=unit, raw_token=match.group(0), raw_value=raw_value, value=value,
        report_date=run.report_date, known_at=run.known_at,
        extractor_version=run.extractor_version,
        evidence=[FactSetEvidenceAnchor(
            document_id=run.document_id, version_id=run.version_id,
            page_number=page.page_number, char_start=start, char_end=end,
            extraction_method=run.extractor_version)],
        dimensions=dimensions or {})


def _current_quarter(document: FactSetPDF, *, semantic: bool = False) -> str:
    if semantic or _SEMANTIC_SCAN.get():
        titles = [page.text for page in document.pages
                  if 'EARNINGS INSIGHT' in page.text.upper()
                  and 'Key Metrics' in page.text and 'Earnings Scorecard:' in page.text]
        first = titles[0] if len(titles) == 1 else ''
    else:
        first = document.pages[0].text if document.pages else ""
    match = re.search(r"Earnings Growth:\s*For\s*(Q\s*[1-4]\s*20\s*\d{2})", first, re.I)
    return normalize_quarter(match.group(1)) if match else ""


def _scorecard_quarter(document: FactSetPDF) -> str:
    """Quarter named by the title page's "Earnings Scorecard: For Qn YYYY" heading.

    Once a season is nearly over the report moves growth to the next quarter while the
    scorecard (and its "with 99% ... reporting actual results") still describes the
    finished one (2026-12-04: Scorecard Q3 2026, Growth Q4 2026). Falls back to the
    growth quarter when the heading is absent, as in reports where both agree.
    """
    titles = [page.text for page in document.pages
              if 'EARNINGS INSIGHT' in page.text.upper()
              and 'Key Metrics' in page.text and 'Earnings Scorecard:' in page.text]
    first = titles[0] if len(titles) == 1 else (document.pages[0].text if document.pages else "")
    match = re.search(r"Earnings Scorecard:\s*For\s*(Q\s*[1-4]\s*20\s*\d{2})", first, re.I)
    return normalize_quarter(match.group(1)) if match else _current_quarter(document)


def _number(token: str) -> int:
    normalized = token.strip().lower()
    return _WORD_NUMBER.get(normalized, int(normalized) if normalized.isdigit() else -1)


def _comparison_date(token: str, report_date: date) -> str:
    match = re.search(
        r"(January|February|March|April|May|June|July|August|September|October|"
        r"November|December)\s+(\d{1,2})(?:,\s*(20\d{2}))?", token, re.I)
    if not match:
        return ""
    month = datetime.strptime(match.group(1).title(), "%B").month
    year = int(match.group(3)) if match.group(3) else report_date.year
    candidate = date(year, month, int(match.group(2)))
    if not match.group(3) and candidate > report_date:
        candidate = date(year - 1, month, int(match.group(2)))
    return candidate.isoformat()


def _current_growth_state(document: FactSetPDF) -> EstimateState:
    for page in _scan_pages(document, 16):
        flat = re.sub(r"\s+", " ", page.text)
        match = re.search(
            r"(?P<state>estimated|blended|actual)\s*\(year\s*-?\s*over\s*-?\s*year\)\s*"
            r"earnings\s+growth\s+rate(?:\s+for\s+the\s+S&P\s*500)?\s+is", flat, re.I)
        if match:
            return _state(match.group("state"), EstimateState.BLENDED)
    return EstimateState.BLENDED


def extract_revision_breadth(document: FactSetPDF,
                             run: FactSetExtractionRun) -> TextExtractorResult:
    """Extract explicit sector-improvement counts without inferring absent totals."""
    result = TextExtractorResult(name="revision_breadth")
    pattern = re.compile(
        rf"(?P<count>{_NUMBER_TOKEN})\s+of\s+(?:the\s+)?(?P<total>{_NUMBER_TOKEN})\s+"
        r"sectors\s+(?P<body>.{0,420}?)(?P<direction>upward|downward)\s+revisions",
        re.I,
    )
    quarter = _current_quarter(document)
    state = _current_growth_state(document)
    for page in _scan_pages(document, 16):
        flat, offsets = _flat_page(page)
        for match in pattern.finditer(flat):
            body = match.group("body").lower()
            if "earnings" not in body or not any(
                    word in body for word in ("higher", "increase", "improve")):
                continue
            count = _number(match.group("count"))
            total = _number(match.group("total"))
            context = flat[max(0, match.start() - 260):match.end()]
            comparison = ""
            comparison_match = re.search(
                r"(?:compared\s+to|since)[^.;]{0,80}?"
                r"((?:January|February|March|April|May|June|July|August|September|"
                r"October|November|December)\s+\d{1,2}(?:,\s*20\d{2})?)",
                context, re.I)
            if comparison_match:
                comparison = _comparison_date(comparison_match.group(1), run.report_date)
            start = page.char_start + offsets[match.start()]
            end = page.char_start + offsets[match.end() - 1] + 1
            reasons = [] if comparison else ["comparison_date_unresolved"]
            result.candidates.append(FactSetCandidate(
                run_id=run.run_id, entity_id="SP500",
                provider_field="revision_improved_sector_count",
                metric_id="earnings.revision.improved_sector_count",
                metric_group=MetricGroup.REVISION_BREADTH,
                period=ReportPeriod(value=quarter, basis="target_quarter"),
                estimate_state=state, unit="count",
                raw_token=match.group(0), raw_value=match.group("count"), value=count,
                report_date=run.report_date, known_at=run.known_at,
                extractor_version=run.extractor_version,
                evidence=[FactSetEvidenceAnchor(
                    document_id=run.document_id, version_id=run.version_id,
                    page_number=page.page_number, char_start=start, char_end=end,
                    extraction_method=run.extractor_version)],
                reason_codes=reasons,
                dimensions={
                    "comparison_date": comparison,
                    "revision_direction": match.group("direction").lower(),
                    "sector_total": total,
                    "raw_sector_count_token": match.group("count"),
                    "raw_sector_total_token": match.group("total"),
                }))
    if not result.candidates:
        result.missing_metrics[
            "earnings.revision.improved_sector_count"] = "explicit_count_not_found"
    return result


def extract_scorecard(document: FactSetPDF, run: FactSetExtractionRun) -> TextExtractorResult:
    result = TextExtractorResult(name="scorecard")
    quarter = _scorecard_quarter(document)
    specs = (
        ("reporting_coverage", "earnings.reporting.coverage", MetricGroup.COVERAGE,
         r"(?P<value>\d{1,3})\s*%\s+of\s+(?:the\s+)?(?:companies\s+in\s+the\s+)?S&P\s*500\s+(?:companies\s+)?(?:reporting|have\s+reported)\s+actual\s+results"),
        ("eps_above_estimate_share", "earnings.eps.above_estimate_share", MetricGroup.SCORECARD,
         r"(?P<value>\d{1,3})\s*%\s+(?:of\s+the\s+companies\s+)?have\s+reported\s+actual\s+EPS\s+above"),
        ("eps_inline_estimate_share", "earnings.eps.inline_estimate_share", MetricGroup.SCORECARD,
         r"(?P<value>\d{1,3})\s*%\s+(?:of\s+the\s+companies\s+)?have\s+reported\s+actual\s+EPS\s+equal"),
        ("eps_below_estimate_share", "earnings.eps.below_estimate_share", MetricGroup.SCORECARD,
         r"(?P<value>\d{1,3})\s*%\s+(?:of\s+the\s+companies\s+)?have\s+reported\s+actual\s+EPS\s+below"),
        ("revenue_above_estimate_share", "earnings.revenue.above_estimate_share", MetricGroup.SCORECARD,
         r"(?P<value>\d{1,3})\s*%\s+of\s+the\s+companies\s+have\s+reported\s+actual\s+revenues\s+above"),
        ("revenue_inline_estimate_share", "earnings.revenue.inline_estimate_share", MetricGroup.SCORECARD,
         r"(?P<value>\d{1,3})\s*%\s+of\s+the\s+companies\s+have\s+reported\s+actual\s+revenues\s+equal"),
        ("revenue_below_estimate_share", "earnings.revenue.below_estimate_share", MetricGroup.SCORECARD,
         r"(?P<value>\d{1,3})\s*%\s+of\s+the\s+companies\s+have\s+reported\s+actual\s+revenues\s+below"),
    )
    for field, metric, group, pattern in specs:
        found = False
        for page in _scan_pages(document, 10):
            flat, offsets = _flat_page(page)
            match = re.search(pattern, flat, re.I)
            if match:
                result.candidates.append(_candidate(
                    run, page, flat, offsets, match, provider_field=field,
                    metric_id=metric, group=group, period=quarter,
                    basis="target_quarter", state=EstimateState.ACTUAL,
                    unit="ratio", percent=True))
                found = True
                break
        if not found:
            result.missing_metrics[metric] = "text_pattern_not_found"
    return result


def extract_growth_and_surprise(document: FactSetPDF,
                                run: FactSetExtractionRun) -> TextExtractorResult:
    result = TextExtractorResult(name="growth_and_surprise")
    quarter = _current_quarter(document)
    specs = (
        ("eps_yoy_growth", "earnings.eps.yoy_growth", MetricGroup.GROWTH,
         r"(?P<state>estimated|blended|actual)\s*\(year\s*-?\s*over\s*-?\s*year\)\s*earnings\s+growth\s+rate\s+(?:for\s+the\s+S&P\s*500\s+)?(?:for\s+Q\s*[1-4]\s*20\s*\d{2}\s+)?is\s+(?P<value>[+-]?\d+(?:\.\d+)?)\s*%"),
        ("revenue_yoy_growth", "earnings.revenue.yoy_growth", MetricGroup.GROWTH,
         r"(?P<state>estimated|blended|actual)\s*\(year\s*-?\s*over\s*-?\s*year\)\s*revenue\s+growth\s+rate\s+(?:for\s+the\s+S&P\s*500\s+)?(?:for\s+Q\s*[1-4]\s*20\s*\d{2}\s+)?is\s+(?P<value>[+-]?\d+(?:\.\d+)?)\s*%"),
        ("eps_surprise_pct", "earnings.eps.surprise_pct", MetricGroup.SURPRISE,
         r"companies\s+are\s+reporting\s+earnings\s+that\s+are\s+(?P<value>[+-]?\d+(?:\.\d+)?)\s*%\s+above\s+(?:expectations|estimates)"),
        ("revenue_surprise_pct", "earnings.revenue.surprise_pct", MetricGroup.SURPRISE,
         r"companies\s+are\s+reporting\s+revenues\s+that\s+are\s+(?P<value>[+-]?\d+(?:\.\d+)?)\s*%\s+above\s+(?:the\s+)?(?:expectations|estimates)"),
    )
    for field, metric, group, pattern in specs:
        found = False
        for page in _scan_pages(document, 16):
            flat, offsets = _flat_page(page)
            match = re.search(pattern, flat, re.I)
            if not match:
                continue
            default = EstimateState.BLENDED if group == MetricGroup.GROWTH else EstimateState.ACTUAL
            state = _state(match.groupdict().get("state", ""), default)
            result.candidates.append(_candidate(
                run, page, flat, offsets, match, provider_field=field,
                metric_id=metric, group=group, period=quarter,
                basis="target_quarter", state=state, unit="ratio", percent=True))
            found = True
            break
        if not found:
            result.missing_metrics[metric] = "text_pattern_not_found"
    return result


def extract_margin(document: FactSetPDF, run: FactSetExtractionRun) -> TextExtractorResult:
    result = TextExtractorResult(name="margin")
    quarter = _current_quarter(document)
    patterns = (
        ("net_profit_margin", "earnings.net_profit_margin",
         r"(?P<state>estimated|blended|actual)\s+net\s+profit\s+margin\s+for\s+the\s+S&P\s*500\s+for\s+Q\s*[1-4]\s*20\s*\d{2}\s+is\s+(?P<value>\d+(?:\.\d+)?)\s*%"),
    )
    for field, metric, pattern in patterns:
        for page in _scan_pages(document, 16):
            flat, offsets = _flat_page(page)
            match = re.search(pattern, flat, re.I)
            if match:
                result.candidates.append(_candidate(
                    run, page, flat, offsets, match, provider_field=field,
                    metric_id=metric, group=MetricGroup.MARGIN, period=quarter,
                    basis="target_quarter", state=_state(match.group("state"), EstimateState.BLENDED),
                    unit="ratio", percent=True))
                break
        else:
            result.missing_metrics[metric] = "text_pattern_not_found"
    return result


def extract_guidance(document: FactSetPDF, run: FactSetExtractionRun) -> TextExtractorResult:
    result = TextExtractorResult(name="guidance")
    joined = " ".join(re.sub(r"\s+", " ", page.text) for page in _scan_pages(document, 16))
    period_match = re.search(r"Earnings Guidance:\s*For\s*(Q\s*[1-4]\s*20\s*\d{2})", joined, re.I)
    period = normalize_quarter(period_match.group(1)) if period_match else ""
    specs = (
        ("guidance_negative_count", "earnings.guidance.negative_count", "negative"),
        ("guidance_positive_count", "earnings.guidance.positive_count", "positive"),
    )
    for field, metric, direction in specs:
        pattern = rf"(?P<value>\d+)\s+S&P\s*500\s+companies\s+have\s+issued\s+{direction}\s+EPS\s+guidance"
        for page in _scan_pages(document, 16):
            flat, offsets = _flat_page(page)
            match = re.search(pattern, flat, re.I)
            if match:
                result.candidates.append(_candidate(
                    run, page, flat, offsets, match, provider_field=field,
                    metric_id=metric, group=MetricGroup.GUIDANCE, period=period,
                    basis="target_quarter", state=EstimateState.NOT_APPLICABLE,
                    unit="count", integer=True))
                break
        else:
            result.missing_metrics[metric] = "text_pattern_not_found"
    return result


def extract_valuation(document: FactSetPDF, run: FactSetExtractionRun) -> TextExtractorResult:
    result = TextExtractorResult(name="valuation")
    snapshot = run.report_date.isoformat()
    specs = (
        ("forward_pe", "valuation.forward_pe", r"forward\s+12\s*-?\s*month\s+P/E\s+ratio\s+for\s+the\s+S&P\s*500\s+is\s+(?P<value>\d+(?:\.\d+)?)"),
        ("trailing_pe", "valuation.trailing_pe", r"trailing\s+12\s*-?\s*month\s+P/E\s+ratio\s+is\s+(?P<value>\d+(?:\.\d+)?)"),
    )
    for field, metric, pattern in specs:
        for page in _scan_pages(document, 16):
            flat, offsets = _flat_page(page)
            match = re.search(pattern, flat, re.I)
            if match:
                result.candidates.append(_candidate(
                    run, page, flat, offsets, match, provider_field=field,
                    metric_id=metric, group=MetricGroup.VALUATION, period=snapshot,
                    basis="snapshot", state=EstimateState.NOT_APPLICABLE,
                    unit="multiple"))
                break
        else:
            result.missing_metrics[metric] = "text_pattern_not_found"
    # Reference averages are accepted only from the corresponding valuation sentence.
    for horizon, prefix in (("forward", "forward"), ("trailing", "trailing")):
        for page in _scan_pages(document, 16):
            flat, offsets = _flat_page(page)
            block = re.search(
                rf"{horizon}\s+12\s*-?\s*month\s+P/E\s+ratio(?:\s+for\s+the\s+S&P\s*500)?\s+is\s+"
                r"\d+(?:\.\d+)?[.,]?\s+(?:(?:This\s+P/E\s+ratio|which)\s+)?is\s+"
                # 2026-12-04 report: "below the 5-year average of 24.4 but equal to the 10-year average of 23.7".
                r"(?:below|above|equal\s+to)\s+(?:the\s+)?5\s*-\s*year\s+average(?:\s+of)?\s*\(?(?P<five>\d+(?:\.\d+)?)\)?\s+"
                r"(?:but|and)\s+(?:above|below|equal\s+to)\s+(?:the\s+)?10\s*-\s*year\s+average(?:\s+of)?\s*"
                r"\(?(?P<ten>\d+(?:\.\d+)?)\)?",
                flat, re.I)
            if block:
                for field, metric, value_group in (
                    (f"{prefix}_pe_average_5y", f"valuation.{prefix}_pe.average_5y", "five"),
                    (f"{prefix}_pe_average_10y", f"valuation.{prefix}_pe.average_10y", "ten"),
                ):
                    result.candidates.append(_candidate(
                        run, page, flat, offsets, block, provider_field=field,
                        metric_id=metric, group=MetricGroup.VALUATION, period=snapshot,
                        basis="snapshot", state=EstimateState.NOT_APPLICABLE,
                        unit="multiple", value_group=value_group))
                break
    for metric in ("valuation.forward_pe.average_5y", "valuation.forward_pe.average_10y",
                   "valuation.trailing_pe.average_5y", "valuation.trailing_pe.average_10y"):
        if not any(item.metric_id == metric for item in result.candidates):
            result.missing_metrics[metric] = "text_pattern_not_found"
    return result


def extract_ratings_and_target(document: FactSetPDF,
                               run: FactSetExtractionRun) -> TextExtractorResult:
    result = TextExtractorResult(name="ratings_and_target")
    snapshot = run.report_date.isoformat()
    rating_pattern = re.compile(
        r"(?P<buy>\d+(?:\.\d+)?)\s*%\s+are\s+Buy\s+ratings,\s+"
        r"(?P<hold>\d+(?:\.\d+)?)\s*%\s+are\s+Hold\s+ratings,\s+and\s+"
        r"(?P<sell>\d+(?:\.\d+)?)\s*%\s+are\s+Sell\s+ratings", re.I)
    for page in _scan_pages(document, 16):
        flat, offsets = _flat_page(page)
        for match in rating_pattern.finditer(flat):
            # PDF text can split a leading digit ("5 9.9%" for "59.9%").
            # Do not repair the token: use only a complete, internally
            # consistent printed statement elsewhere in the same report.
            shares = [float(match[name]) for name in ('buy', 'hold', 'sell')]
            if not all(0 <= value <= 100 for value in shares):
                continue
            if abs(sum(shares) - 100) > 1.0 + 1e-9:
                continue
            for field, metric, value_group in (
                ("rating_buy_share", "consensus.rating.buy_share", "buy"),
                ("rating_hold_share", "consensus.rating.hold_share", "hold"),
                ("rating_sell_share", "consensus.rating.sell_share", "sell"),
            ):
                result.candidates.append(_candidate(
                    run, page, flat, offsets, match, provider_field=field,
                    metric_id=metric, group=MetricGroup.RATINGS, period=snapshot,
                    basis="snapshot", state=EstimateState.NOT_APPLICABLE,
                    unit="ratio", percent=True, value_group=value_group))
            break
        if result.candidates:
            break
    target_pattern = re.compile(
        r"bottom\s*-?\s*up\s+target\s+price\s+for\s+the\s+S&P\s*500\s+is\s+"
        r"[\d,.]+,\s+which\s+is\s+(?P<value>[+-]?\d+(?:\.\d+)?)\s*%\s+above", re.I)
    for page in _scan_pages(document, 16):
        flat, offsets = _flat_page(page)
        match = target_pattern.search(flat)
        if match:
            result.candidates.append(_candidate(
                run, page, flat, offsets, match, provider_field="target_upside",
                metric_id="consensus.target.upside", group=MetricGroup.TARGET,
                period=snapshot, basis="snapshot", state=EstimateState.NOT_APPLICABLE,
                unit="ratio", percent=True))
            break
    for metric in ("consensus.rating.buy_share", "consensus.rating.hold_share",
                   "consensus.rating.sell_share", "consensus.target.upside"):
        if not any(item.metric_id == metric for item in result.candidates):
            result.missing_metrics[metric] = "text_pattern_not_found"
    return result


def extract_chart_only_index_fields(document: FactSetPDF,
                                    run: FactSetExtractionRun) -> TextExtractorResult:
    """Declare V1 index fields whose authoritative value is normally raster-only."""
    metrics = {
        "earnings.bottom_up_eps": "chart_extractor_required",
        "revenue.geographic.us_share": "chart_extractor_required",
        "revenue.geographic.international_share": "chart_extractor_required",
        "earnings.margin.increase_share": "chart_or_composition_derivation_required",
        "earnings.margin.unchanged_share": "chart_or_composition_derivation_required",
        "earnings.margin.decrease_share": "chart_or_composition_derivation_required",
    }
    return TextExtractorResult(name="chart_only_index_fields", missing_metrics=metrics)


def bounded_narrative_evidence(document: FactSetPDF, *, max_per_theme: int = 3) -> list[dict]:
    """Retain explicit topic mentions with source spans, without deriving metrics.

    These are research leads, not a claim that all Information Technology is
    AI hardware or that Consumer Discretionary is consumer electronics.
    """
    themes = {
        'ai': re.compile(r'\bAI\b|artificial\s+intelligence', re.I),
        'semiconductors': re.compile(r'\bsemiconductors?\b', re.I),
        'consumer_electronics': re.compile(r'\bconsumer\s+electronics\b', re.I),
        'hardware': re.compile(r'\bhardware\b', re.I),
    }
    found = {theme: 0 for theme in themes}
    result = []
    for page in document.pages:
        for theme, pattern in themes.items():
            if found[theme] >= max_per_theme:
                continue
            for match in pattern.finditer(page.text):
                if found[theme] >= max_per_theme:
                    break
                start = max(page.text.rfind('.', 0, match.start()) + 1,
                            page.text.rfind('\n', 0, match.start()) + 1)
                end_candidates = [pos for pos in (
                    page.text.find('.', match.end()),
                    page.text.find('\n', match.end())) if pos >= 0]
                end = min(end_candidates) + 1 if end_candidates else len(page.text)
                if end - start > 500:
                    start = max(start, match.start() - 180)
                    end = min(end, match.end() + 180)
                snippet = ' '.join(page.text[start:end].split())
                if len(snippet) < 25:
                    continue
                if theme == 'ai' and not re.search(
                        r'S&P\s*500|earnings|conference\s+calls?', snippet, re.I):
                    continue
                result.append({
                    'theme': theme, 'page_number': page.page_number,
                    'char_start': page.char_start + start,
                    'char_end': page.char_start + end,
                    'text': snippet,
                    'status': 'source_mention_not_inference',
                })
                found[theme] += 1
    return result


def extract_index_text(document: FactSetPDF, *, document_id: str, version_id: str,
                       known_at: datetime,
                       extractor_version: str = EXTRACTOR_VERSION) -> FactSetExtractionRun:
    """Run isolated section extractors; an unrecognized template emits no candidates."""
    run = new_extraction_run(
        document, document_id=document_id, version_id=version_id,
        known_at=known_at, extractor_version=extractor_version)
    if run.phase == ReportPhase.UNKNOWN_TEMPLATE:
        return run
    results = (
        extract_scorecard(document, run),
        extract_growth_and_surprise(document, run),
        extract_revision_breadth(document, run),
        extract_margin(document, run),
        extract_guidance(document, run),
        extract_valuation(document, run),
        extract_ratings_and_target(document, run),
        extract_chart_only_index_fields(document, run),
    )
    run.candidates = [candidate for result in results for candidate in result.candidates]
    for result in results:
        run.reason_codes.extend(
            f"{result.name}:{metric}:{reason}"
            for metric, reason in result.missing_metrics.items())
    return run


def extract_index_text_semantic(document: FactSetPDF, *, document_id: str,
                                version_id: str, known_at: datetime,
                                policy: dict | None = None,
                                extractor_version: str = 'factset-text-semantic-v2') -> FactSetExtractionRun:
    """New two-state Index projection; old text-v1 records stay untouched.

    Existing deterministic text extractors remain the source of candidate
    values and spans. The new contract normalizes only estimate-state identity;
    it never upgrades a conditional statement or other-period prose to actual.
    """
    from .factset_report_layout import load_layout_policy, policy_hash

    policy = policy or load_layout_policy()
    if not extractor_version.startswith('factset-text-semantic-v2'):
        raise ValueError('semantic_index_extractor_version_required')
    token = _SEMANTIC_SCAN.set(True)
    try:
        run = extract_index_text(document, document_id=document_id, version_id=version_id,
                                 known_at=known_at, extractor_version=extractor_version)
    finally:
        _SEMANTIC_SCAN.reset(token)
    normalized = []
    for candidate in run.candidates:
        raw = re.sub(r'\s+', ' ', candidate.raw_token).strip()
        actual = bool(re.search(
            r'\b(?:reporting|reported|report) actual (?:results|EPS|revenues)\b|'
            r'^actual\s+(?:\(year.over.year\)\s+)?(?:earnings|revenue|net profit margin)',
            raw, re.I))
        state = EstimateState.ACTUAL if actual else EstimateState.ESTIMATED
        payload = candidate.model_dump(mode='python')
        payload['candidate_id'] = ''
        payload['estimate_state'] = state
        payload['extractor_version'] = run.extractor_version
        payload['dimensions'] = {
            **candidate.dimensions,
            'source_estimate_wording': candidate.estimate_state.value,
            'state_policy_version': policy['estimate_state_policy']['version'],
            'extraction_policy_hash': policy_hash(policy),
        }
        normalized.append(FactSetCandidate.model_validate(payload))
    run.candidates = normalized
    if not any(c.metric_id == 'earnings.revision.improved_sector_count'
               for c in run.candidates):
        revised = re.compile(
            rf'(?P<count>{_NUMBER_TOKEN})\s+sectors\s+are\s+(?:expected\s+to\s+report|reporting)\s+'
            r'higher\s+earnings\s+today\s*\(compared\s+to\s+'
            r'(?P<comparison>(?:January|February|March|April|May|June|July|August|'
            r'September|October|November|December)\s+\d{1,2})\)\s+due\s+to\s+'
            r'upward\s+revisions', re.I)
        for page in document.pages:
            flat, offsets = _flat_page(page)
            match = revised.search(flat)
            if not match:
                continue
            count = _number(match['count'])
            comparison = _comparison_date(match['comparison'], run.report_date)
            if count < 0 or not comparison:
                continue
            period = _current_quarter(document, semantic=True)
            if not period:
                continue
            start = page.char_start + offsets[match.start()]
            end = page.char_start + offsets[match.end() - 1] + 1
            run.candidates.append(FactSetCandidate(
                run_id=run.run_id, entity_id='SP500',
                provider_field='revision_improved_sector_count',
                metric_id='earnings.revision.improved_sector_count',
                metric_group=MetricGroup.REVISION_BREADTH,
                period=ReportPeriod(value=period, basis='target_quarter'),
                estimate_state=EstimateState.ESTIMATED, unit='count',
                raw_token=match.group(0), raw_value=match['count'], value=count,
                report_date=run.report_date, known_at=run.known_at,
                extractor_version=run.extractor_version,
                evidence=[FactSetEvidenceAnchor(
                    document_id=run.document_id, version_id=run.version_id,
                    page_number=page.page_number, char_start=start, char_end=end,
                    extraction_method=run.extractor_version)],
                dimensions={
                    'comparison_date': comparison, 'revision_direction': 'upward',
                    'sector_total': len(policy['sector_aliases']),
                    'sector_total_source': 'registered_gics_sector_count',
                    'source_estimate_wording': 'expected',
                    'state_policy_version': policy['estimate_state_policy']['version'],
                    'extraction_policy_hash': policy_hash(policy),
                },
            ))
            break
    # Current bottom-up EPS may be explicitly printed in narrative prose even
    # when a trend figure has no readable endpoint label. Do not estimate from
    # line geometry or transfer a value from another quarter.
    bottom_up = re.compile(
        r"the\s+(?P<quarter>Q\s*[1-4](?:\s*20\s*\d{2})?)\s+bottom\s*-?\s*up\s+EPS\s+"
        r"estimate\b.{0,480}?\b(?:to|at)\s*\$\s*(?P<value>\d+(?:\.\d+)?)",
        re.I,
    )
    for page in document.pages:
        flat, offsets = _flat_page(page)
        match = bottom_up.search(flat)
        if match and re.match(r"(?:[^.]|\.\d){0,60}?\bfrom\s+[A-Z][a-z]+\s+\d{1,2}\s+to\s+[A-Z][a-z]+\s+\d{1,2}\b",
                              flat[match.end():]):
            # A closed historical window is not the report's current estimate (2026-12-04, "Topic of the Week":
            # "increased by 1.6% (to $95.05 from $93.52) from September 30 to November 30", while the current
            # figure on the estimate page is "(to $94.94 from $93.52) since September 30"). Taking both made the
            # index core a conflict and nothing was published.
            match = None
        if match:
            period = normalize_quarter(match['quarter'])
            if not period:
                current = _current_quarter(document, semantic=True)
                short = re.search(r'Q\s*([1-4])', match['quarter'], re.I)
                if not short or not current.endswith('Q' + short[1]):
                    continue
                period = current
            run.candidates.append(_candidate(
                run, page, flat, offsets, match,
                provider_field='bottom_up_eps', metric_id='earnings.bottom_up_eps',
                group=MetricGroup.BOTTOM_UP_EPS, period=period,
                basis='target_quarter', state=EstimateState.ESTIMATED,
                unit='currency_per_share', dimensions={
                    'source_estimate_wording': 'estimate',
                    'state_policy_version': policy['estimate_state_policy']['version'],
                    'extraction_policy_hash': policy_hash(policy),
                },
            ))
            break
    return run


_BOUNDED_SHARES = {
    "earnings.reporting.coverage",
    "earnings.eps.above_estimate_share",
    "earnings.eps.inline_estimate_share",
    "earnings.eps.below_estimate_share",
    "earnings.revenue.above_estimate_share",
    "earnings.revenue.inline_estimate_share",
    "earnings.revenue.below_estimate_share",
    "earnings.margin.increase_share",
    "earnings.margin.unchanged_share",
    "earnings.margin.decrease_share",
    "earnings.guidance.positive_share",
    "earnings.guidance.negative_share",
    "revenue.geographic.us_share",
    "revenue.geographic.international_share",
    "consensus.rating.buy_share",
    "consensus.rating.hold_share",
    "consensus.rating.sell_share",
}
_RATIO_METRICS = _BOUNDED_SHARES | {
    "earnings.eps.surprise_pct", "earnings.revenue.surprise_pct",
    "earnings.eps.yoy_growth", "earnings.revenue.yoy_growth",
    "earnings.net_profit_margin", "consensus.target.upside",
}
_COUNT_METRICS = {
    "earnings.guidance.positive_count", "earnings.guidance.negative_count",
    "earnings.revision.improved_sector_count",
}
_MULTIPLE_METRICS = {
    "valuation.forward_pe", "valuation.trailing_pe",
    "valuation.forward_pe.average_5y", "valuation.forward_pe.average_10y",
    "valuation.trailing_pe.average_5y", "valuation.trailing_pe.average_10y",
}
_COMPOSITIONS = {
    "eps_scorecard": {
        "earnings.eps.above_estimate_share", "earnings.eps.inline_estimate_share",
        "earnings.eps.below_estimate_share",
    },
    "revenue_scorecard": {
        "earnings.revenue.above_estimate_share",
        "earnings.revenue.inline_estimate_share",
        "earnings.revenue.below_estimate_share",
    },
    "margin_breadth": {
        "earnings.margin.increase_share", "earnings.margin.unchanged_share",
        "earnings.margin.decrease_share",
    },
    "geography": {"revenue.geographic.us_share", "revenue.geographic.international_share"},
    "guidance_share": {"earnings.guidance.positive_share", "earnings.guidance.negative_share"},
    "ratings": {
        "consensus.rating.buy_share", "consensus.rating.hold_share",
        "consensus.rating.sell_share",
    },
}


def _add_reason(candidate: FactSetCandidate, reason: str) -> None:
    if reason not in candidate.reason_codes:
        candidate.reason_codes.append(reason)
    candidate.status = CandidateStatus.QUARANTINED


def validate_index_candidates(run: FactSetExtractionRun, *,
                              composition_tolerance: float = 0.01) -> CandidateValidationReport:
    """Apply deterministic candidate and composition validation without imputation."""
    candidates = [candidate.model_copy(deep=True) for candidate in run.candidates]
    missing: dict[str, dict[str, Any]] = {}
    for reason in run.reason_codes:
        parts = reason.split(":", 2)
        if len(parts) == 3:
            missing[parts[1]] = {"value": None, "reason": parts[2]}
    for candidate in candidates:
        if candidate.value is None:
            _add_reason(candidate, "value_missing")
            continue
        if not candidate.period.value:
            _add_reason(candidate, "period_unresolved")
        if candidate.entity_id != "SP500":
            _add_reason(candidate, "entity_unresolved")
        value = float(candidate.value)
        if not math.isfinite(value):
            _add_reason(candidate, "value_not_finite")
        if candidate.metric_id in _RATIO_METRICS and candidate.unit != "ratio":
            _add_reason(candidate, "unit_mismatch")
        if candidate.metric_id in _COUNT_METRICS:
            if candidate.unit != "count":
                _add_reason(candidate, "unit_mismatch")
            if not value.is_integer() or value < 0:
                _add_reason(candidate, "count_out_of_range")
        if candidate.metric_id in _MULTIPLE_METRICS:
            if candidate.unit != "multiple":
                _add_reason(candidate, "unit_mismatch")
            if not 0 <= value <= 200:
                _add_reason(candidate, "multiple_out_of_range")
        if candidate.metric_id in _BOUNDED_SHARES and not 0 <= value <= 1:
            _add_reason(candidate, "ratio_out_of_range")
        if candidate.metric_id in _RATIO_METRICS - _BOUNDED_SHARES and not -5 <= value <= 5:
            _add_reason(candidate, "ratio_out_of_range")
        if candidate.metric_id == "earnings.revision.improved_sector_count":
            required = ("comparison_date", "revision_direction", "sector_total")
            if any(candidate.dimensions.get(key) in {None, ""} for key in required):
                _add_reason(candidate, "required_dimension_missing")
            total = candidate.dimensions.get("sector_total")
            if not isinstance(total, int) or total <= 0 or value > total:
                _add_reason(candidate, "revision_breadth_out_of_range")
        if not candidate.evidence:
            _add_reason(candidate, "evidence_missing")

    by_period: dict[tuple[str, str], dict[str, FactSetCandidate]] = {}
    for candidate in candidates:
        by_period.setdefault((candidate.period.value, candidate.period.basis), {})[
            candidate.metric_id] = candidate
    for period_metrics in by_period.values():
        for group, expected in _COMPOSITIONS.items():
            present = expected & set(period_metrics)
            if not present:
                continue
            if present != expected:
                for metric in present:
                    _add_reason(period_metrics[metric], f"{group}_composition_incomplete")
                continue
            total = sum(float(period_metrics[metric].value) for metric in expected)
            if not math.isclose(total, 1.0, rel_tol=0,
                                abs_tol=composition_tolerance + 1e-12):
                for metric in expected:
                    _add_reason(period_metrics[metric], f"{group}_composition_total_mismatch")

    for candidate in candidates:
        if candidate.status == CandidateStatus.PENDING:
            candidate.status = CandidateStatus.ACCEPTED
    counts = Counter(
        reason for candidate in candidates for reason in candidate.reason_codes)
    return CandidateValidationReport(
        candidates=candidates,
        accepted=sum(c.status == CandidateStatus.ACCEPTED for c in candidates),
        quarantined=sum(c.status == CandidateStatus.QUARANTINED for c in candidates),
        missing=missing, reason_counts=dict(counts))


def series_dimensions(candidate: FactSetCandidate) -> dict[str, Any]:
    if candidate.extractor_version.startswith('factset-text-semantic-'):
        # Extraction wording, image hash and policy provenance belong to the
        # candidate/review, not to the economic series identity. This lets a
        # chart and paragraph corroborate (or conflict on) one observation.
        return {key: candidate.dimensions[key] for key in (
            'comparison_date', 'revision_direction', 'sector_total'
        ) if key in candidate.dimensions}
    return {
        key: value for key, value in candidate.dimensions.items()
        if not key.startswith("raw_") and key != "supporting_raw_tokens"
    }


def observation_identity(candidate: FactSetCandidate) -> str:
    semantic_dimensions = series_dimensions(candidate)
    payload = {
        "entity_id": candidate.entity_id,
        "metric_id": candidate.metric_id,
        "period": candidate.period.model_dump(mode="json"),
        "estimate_state": candidate.estimate_state.value,
        "unit": candidate.unit,
        "source_id": candidate.source_id,
        "dimensions": semantic_dimensions,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:24]


def merge_candidate_evidence(
        candidates: list[FactSetCandidate]) -> CandidateConflictReport:
    """Merge identical values and quarantine every side of source-internal conflicts."""
    grouped: dict[str, list[FactSetCandidate]] = {}
    for candidate in candidates:
        grouped.setdefault(observation_identity(candidate), []).append(
            candidate.model_copy(deep=True))
    output: list[FactSetCandidate] = []
    merged = 0
    conflicts: list[str] = []
    for identity, rows in grouped.items():
        values = {
            json.dumps(row.value, sort_keys=True, separators=(",", ":"))
            for row in rows
        }
        if len(values) > 1:
            conflicts.append(identity)
            for row in rows:
                if "source_internal_conflict" not in row.reason_codes:
                    row.reason_codes.append("source_internal_conflict")
                row.status = CandidateStatus.CONFLICT
                output.append(row)
            continue
        base = rows[0]
        evidence_seen: set[str] = set()
        evidence: list[FactSetEvidenceAnchor] = []
        for row in rows:
            for anchor in row.evidence:
                key = json.dumps(anchor.model_dump(mode="json"), sort_keys=True)
                if key not in evidence_seen:
                    evidence_seen.add(key)
                    evidence.append(anchor)
            for reason in row.reason_codes:
                if reason not in base.reason_codes:
                    base.reason_codes.append(reason)
            if row.status == CandidateStatus.QUARANTINED:
                base.status = CandidateStatus.QUARANTINED
        raw_tokens = list(dict.fromkeys(row.raw_token for row in rows))
        if len(raw_tokens) > 1:
            base.dimensions["supporting_raw_tokens"] = raw_tokens
        base.evidence = evidence
        output.append(base)
        merged += len(rows) - 1
    return CandidateConflictReport(
        candidates=output, merged_duplicates=merged,
        conflict_identities=conflicts)


__all__ = [
    "CandidateConflictReport", "CandidateStatus", "CandidateValidationReport",
    "EstimateState",
    "EXTRACTOR_VERSION", "FactSetCandidate",
    "FactSetEvidenceAnchor", "FactSetExtractionRun", "MetricGroup", "ReportPeriod",
    "ReportPhase", "TextExtractorResult", "classify_document", "extract_guidance",
    "extract_growth_and_surprise", "extract_index_text", "extract_margin",
    "extract_ratings_and_target", "extract_scorecard", "extract_valuation",
    "extract_revision_breadth",
    "merge_candidate_evidence", "new_extraction_run", "normalize_quarter",
    "observation_identity", "page_for_section",
    "validate_index_candidates",
]
