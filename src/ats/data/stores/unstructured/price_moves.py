"""Deterministic exclusion of "the stock moved" sentences from claim evidence.

Article extraction sometimes files a pure market-move sentence ("Anthropic soared
nearly 16% Monday.") as an observation about the company. A share-price move is not an
operating, product, customer, supply or regulatory fact, so counting it as a claim
witness manufactures corroboration out of market noise (l1-model-layer-coverage D9).

The rule is applied in code at write time (new rows never land) and at read time (stored
rows stop counting) so nothing has to be re-extracted: changing the extraction skill
would change its prompt_version and re-queue every article.

A sentence is excluded only when it carries a price/market-value move AND no operating
fact keyword. Commodity and product prices (DRAM, GPU rental, crude) are operating facts
for this system and are kept.
"""
from __future__ import annotations

import re

RULE_VERSION = "price_move_only/v1"

_MOVE_VERB = (r"(?:rose|rise[sn]?|rising|fell|fall(?:s|en|ing)?|gain(?:ed|s|ing)?|jump(?:ed|s|ing)?|"
              r"soar(?:ed|s|ing)?|surg(?:ed|es|ing)|slid(?:es|ing)?|slump(?:ed|s|ing)?|"
              r"drop(?:ped|s|ping)?|declin(?:ed|es|ing)|climb(?:ed|s|ing)?|tumbl(?:ed|es|ing)|"
              r"plung(?:ed|es|ing)|rall(?:ied|ies|ying)|retreat(?:ed|s|ing)?|advanc(?:ed|es|ing)|"
              r"sank|sink(?:s|ing)?|edg(?:ed|es|ing)|skid(?:ded|s)?|spik(?:ed|es|ing)|"
              r"popp(?:ed|ing)|tank(?:ed|s|ing)?|rebound(?:ed|s|ing)?|"
              r"(?:was|were|is|are) (?:up|down)|(?:closed|ended|finished|traded|trading) (?:up|down|higher|lower|at))")

# A bare "X moved N%" reads as a market move only when the extractor itself filed the
# row as market/media commentary and mapped it to no claim dimension; inside a reported
# fact, or a row already filed under a dimension, the same shape is usually an
# operating number whose subject was trimmed ("has risen by 0.84% to US$46.357 this
# week" is a DRAM spot price).
_GENERIC_MOVES = [
    re.compile(_MOVE_VERB + r"\b[^.;]{0,40}?\d+(?:\.\d+)?\s?(?:%|percent|per cent)", re.I),
    re.compile(r"\d+(?:\.\d+)?\s?(?:%|percent)[^.;]{0,25}\b(?:higher|lower|gain|loss|rally|drop|decline)\b", re.I),
    re.compile(r"\b(?:up|down|shed|lost|added)\s+(?:more than |almost |nearly |about |some |roughly )?"
               r"\$?\d+(?:\.\d+)?\s?(?:%|percent)", re.I),
    re.compile(r"\bup \$\d+(?:\.\d+)? \(\d+(?:\.\d+)?%\)", re.I),
]
_GENERIC_TYPES = {"", "market", "media"}

# Explicit market-price vocabulary counts whatever the row type.
_PRICE_PATTERNS = [
    re.compile(r"\b(?:shares|stocks?|share price|stock price)\b[^.;]{0,60}\b" + _MOVE_VERB, re.I),
    re.compile(r"\b(?:shares|stocks?|depositary receipts)\b[^.;]{0,20}\b(?:up|down|rise|fall)\b", re.I),
    re.compile(r"\bmarket (?:cap|capitali[sz]ation|value)\b", re.I),
    re.compile(r"\b(?:record|all-time|52-week|year-to-date)\s+(?:high|low)s?\b", re.I),
    re.compile(r"\b(?:pre-?market|after-?hours|intraday|closing price|closed at)\b", re.I),
]

# Phrases whose "price" is the stock's, removed before looking for operating facts.
_MARKET_PRICE_PHRASES = re.compile(
    r"\b(?:stock|share|closing|target|offering|ipo|listing)\s+prices?\b|\bprice targets?\b|"
    r"\b(?:\d+-year|treasury|bond|bund|gilt|jgb)\b[^.;]{0,15}\byields?\b", re.I)

_OPERATING_FACT = re.compile(
    r"\b(?:revenue|revenues|sales|order|orders|bookings?|backlog|customer|customers|client|"
    r"clients|users?|subscribers?|launch(?:ed|es)?|releas(?:ed|es)|unveil(?:ed|s)?|introduc(?:ed|es)|"
    r"contract|contracts|deal|deals|agreement|partnership|acquisition|acquire[sd]?|merger|"
    r"regulat\w*|antitrust|lawsuit|ban|export control|tariff|license|approval|"
    r"capacity|production|shipments?|deliveries|supply|demand|inventory|utili[sz]ation|"
    r"guidance|forecast|outlook|margin|margins|earnings|profit|loss(?:es)?|ebitda|eps|"
    r"capex|capital expenditure|spending|investment|obligations?|rpo|arr|run-rate|"
    r"tokens?|price cuts?|pricing|prices?|wafers?|dram|nand|hbm|gpus?|chips?|"
    r"data cent(?:er|re)s?|gigawatts?|megawatts?|gw|mw|layoffs?|hiring|headcount|"
    r"expenses?|opex|cash flow|pipeline|exabytes?|bills?|market share|"
    r"year-over-year|yr/yr|y/y|yoy|sequential(?:ly)?|fiscal|quarter(?:ly)?|"
    r"share of|share count|shares outstanding|buybacks?|bought back|repurchas\w*|"
    r"premium|offer|bid|tender|agreed to|announc\w*|disclos\w*|said|reported|"
    r"lock-?up|chief executive|ceo|employees|subscriptions?|limits?|speeds?|yields?|rental|api)\b", re.I)


def is_price_move_only(span: str | None, observation_type: str | None = "",
                       concept: str | None = "") -> bool:
    """True when the evidence text only states a market price / market value move."""
    text = (span or "").strip()
    if not text:
        return False
    patterns = list(_PRICE_PATTERNS)
    if (observation_type or "").lower() in _GENERIC_TYPES and not (concept or "").strip():
        patterns += _GENERIC_MOVES
    if not any(p.search(text) for p in patterns):
        return False
    return not _OPERATING_FACT.search(_MARKET_PRICE_PHRASES.sub(" ", text))


def exclusion_reason(row) -> str:
    """The exclusion code for an observation row/object, or "" when it is kept."""
    get = row.get if isinstance(row, dict) else (lambda k: getattr(row, k, ""))
    return RULE_VERSION if is_price_move_only(get("evidence_span"), get("observation_type"),
                                            get("concept")) else ""
