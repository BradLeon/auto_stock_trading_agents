"""Model narration of a thesis-monitor run (change `ant-thesis-monitor` group 3, design D8).

The narrator sees only this run's readings, the code's verdicts and rule outcomes, and document passages for the
qualitative indicators: never prices, positions, P&L or a previous conclusion.  Its answer is stored beside the code
result, never merged into it: it cannot change a verdict or a rule outcome.  The answer is cached under
(config digest, input hash, model and prompt versions), so the same input never sends a second request.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, Field

from .engine import HOLDS, MonitorResult
from .shapes import BAD, EVIDENCE

log = logging.getLogger(__name__)
ROLE, SKILL = "thesis_narrator", "thesis-monitor"
CACHE_KIND = "thesis_narration"


class JudgedIndicator(BaseModel):
    indicator: str
    conclusion: Literal["恶化", "正常", "无法判断"]
    reason: str
    citations: list[str] = Field(default_factory=list)


class HitNote(BaseModel):
    target: str = Field(description="代码命中的指标名或规则编号")
    explanation: str
    caveat: Literal["无", "口径变化", "一次性因素", "数据局限"] = "无"
    caveat_note: str = ""


class NarrationView(BaseModel):
    judged: list[JudgedIndicator] = Field(default_factory=list)
    hits: list[HitNote] = Field(default_factory=list)
    summary: str = ""


class Narration(BaseModel):
    """Stored separately from the code result; `requests` is 0 when the answer came from the cache."""
    view: NarrationView
    cache_key: str
    cached: bool
    requests: int
    dropped: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Input assembly
# --------------------------------------------------------------------------- #
def _points(used: list) -> str:
    shown = []
    for item in used[-6:]:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            period, value = item
            shown.append(f"{period} {value:.4g}" if isinstance(value, (int, float)) else f"{period} {value}")
        else:
            shown.append(str(item))
    return "；".join(shown)


def judged_keys(result: MonitorResult) -> list[str]:
    return [i.key for i in result.indicators if i.verdict == EVIDENCE]


def hit_targets(result: MonitorResult) -> list[str]:
    indicators = [i.key for i in result.indicators if i.verdict == BAD]
    rules = [r.id for r in (*result.exits, *result.reduces) if r.outcome == HOLDS]
    return indicators + rules


def build_context(result: MonitorResult) -> str:
    """The narrator's whole input: readings, verdicts, rule outcomes and qualitative evidence of this run only."""
    lines = [f"# {result.symbol} 论点监测 {result.as_of}", "", "## 指标（代码判定）"]
    for item in result.indicators:
        if item.verdict == EVIDENCE:
            continue
        lines.append(f"- {item.key}（{item.label}）｜恶化条件：{item.criterion}｜判定：{item.shown}"
                     + ("｜代理口径" if item.proxied else "") + ("｜背景读数" if item.background else ""))
        lines.append(f"  依据：{' '.join(item.basis.split())[:600]}")
        if item.used:
            lines.append(f"  读数：{_points(item.used)}")
    lines += ["", "## 规则（代码结果）"]
    for rule in (*result.exits, *result.reduces, *result.adds):
        lines.append(f"- {rule.id} {rule.label}：{rule.outcome}｜{' '.join(rule.basis.split())[:400]}")
    lines += ["", "## 代码命中"]
    targets = hit_targets(result)
    lines += [f"- {t}" for t in targets] or ["- （无）"]
    lines += ["", "## 需要判读的定性指标"]
    for item in result.indicators:
        if item.verdict != EVIDENCE:
            continue
        lines.append(f"- {item.key}（{item.label}）｜恶化条件：{item.criterion}")
        lines += [f"  片段：{passage[:700]}" for passage in item.sources] or ["  片段：（没有找到相关段落）"]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #
_CACHE_DDL = ("CREATE TABLE IF NOT EXISTS llm_judgement_cache ("
              "cache_key TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL)")


def cache_key(config_digest: str, context: str) -> str:
    from ..base import execution_versions

    versions = execution_versions(ROLE, SKILL, template_source=__file__)
    raw = "\x1f".join((CACHE_KIND, config_digest, hashlib.sha256(context.encode("utf-8")).hexdigest(),
                       versions["model_version"], versions["prompt_version"]))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _conn():
    from ...memory import get_store

    conn = get_store().conn
    conn.execute(_CACHE_DDL)
    return conn


def _cache_get(key: str) -> dict | None:
    try:
        row = _conn().execute("SELECT payload FROM llm_judgement_cache WHERE cache_key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None
    except Exception as exc:  # noqa: BLE001 - a cache failure changes the cost, never the answer
        log.warning("thesis narration cache read failed: %s", exc)
        return None


def _cache_put(key: str, payload: dict) -> None:
    from datetime import UTC, datetime

    try:
        conn = _conn()
        conn.execute("INSERT OR REPLACE INTO llm_judgement_cache VALUES (?,?,?,?)",
                     (key, CACHE_KIND, json.dumps(payload, ensure_ascii=False),
                      datetime.now(UTC).isoformat(timespec="seconds")))
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        log.warning("thesis narration cache write failed: %s", exc)


# --------------------------------------------------------------------------- #
# Narrate
# --------------------------------------------------------------------------- #
def _name(text: str) -> str:
    """The indicator or rule name as listed: the model often copies the label in brackets after it
    (2026-12-09 first run: "非编程产品披露（非编程产品的单独披露）"), which must not make the entry look foreign."""
    return text.split("（")[0].split("(")[0].strip()


def checked(view: NarrationView, result: MonitorResult) -> tuple[NarrationView, list[str], list[str]]:
    """Keep only entries about this run's qualitative indicators and code hits.

    Returns (kept view, dropped entries, missing qualitative indicators).  Nothing here can alter a verdict:
    the narration has no field that does, and entries about anything else are dropped and listed.
    """
    wanted, targets = set(judged_keys(result)), set(hit_targets(result))
    judged, dropped, seen = [], [], set()
    for item in view.judged:
        name = _name(item.indicator)
        if name in wanted and name not in seen:
            judged.append(item.model_copy(update={"indicator": name}))
            seen.add(name)
        else:
            dropped.append(f"定性判读 {item.indicator}")
    hits = []
    for note in view.hits:
        if _name(note.target) in targets:
            hits.append(note.model_copy(update={"target": _name(note.target)}))
        else:
            dropped.append(f"命中解释 {note.target}")
    missing = sorted(wanted - seen)
    return NarrationView(judged=judged, hits=hits, summary=view.summary), dropped, missing


def narrate(result: MonitorResult, *, call: Callable[..., NarrationView] | None = None) -> Narration:
    """One narration per distinct input; a cached answer costs no request.

    An answer that leaves a qualitative indicator out is not cached (an identical prompt can come back short).
    """
    from ..base import run_structured

    context = build_context(result)
    key = cache_key(result.config_digest, context)
    held = _cache_get(key)
    if held is not None:
        view, dropped, _ = checked(NarrationView.model_validate(held), result)
        return Narration(view=view, cache_key=key, cached=True, requests=0, dropped=dropped)
    invoke = call or run_structured
    raw = invoke(ROLE, NarrationView, context, skill_slug=SKILL)
    view, dropped, missing = checked(raw, result)
    if not missing:
        _cache_put(key, raw.model_dump(mode="json"))
    else:
        dropped.append("缺少定性判读：" + "、".join(missing))
    return Narration(view=view, cache_key=key, cached=False, requests=1, dropped=dropped)
