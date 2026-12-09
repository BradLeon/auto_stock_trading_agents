"""One thesis-monitor run for one symbol: engine → (narration) → projection → Feishu on change (ant-thesis-monitor 5.1).

Called by the Dispatcher task `thesis-monitor` (weekly on Saturday after the sector review, and after an earnings
release of a monitored symbol) and by `ats workflow run --task thesis-monitor`.  Data is read read-only from the
platform data database; the only writes are the projection (and the narration cache when the model is used).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import engine, monitor, narrator

log = logging.getLogger(__name__)


def _inputs(symbol: str, config, as_of: datetime | None):
    from ...config import load_risk_yaml_section
    from ...data.runtime.repository import platform_artifact_root, platform_data_db_path
    from .inputs import ProductionInputs

    lockups = ((load_risk_yaml_section("event_windows") or {}).get(symbol) or {}).get("lockups") or []
    return ProductionInputs.open(data_db=Path(platform_data_db_path()), artifacts=Path(platform_artifact_root()),
                                 symbol=symbol, competitor_labs=list(config.competitor_labs), lockups=lockups,
                                 as_of=as_of)


def _previous_run(previous: dict | None) -> date | None:
    day = ((previous or {}).get("payload") or {}).get("run_date")
    try:
        return date.fromisoformat(day) if day else None
    except ValueError:
        return None


def run_monitor(symbol: str, *, store, today: date, use_llm: bool = True, as_of: datetime | None = None,
                inputs=None, run_once: Callable[[str, Callable[[], Any]], Any] | None = None,
                call=None, send=None) -> dict[str, Any]:
    """Run, publish and notify.  Returns a summary with the projection id."""
    from ...config import load_thesis_config
    from ..base import execution_versions

    symbol = symbol.upper()
    config = load_thesis_config(symbol)
    inputs = inputs or _inputs(symbol, config, as_of)
    previous = monitor.latest(store, symbol)
    result = engine.run(config, inputs, today=today, previous_run=_previous_run(previous))

    if not use_llm:
        block = monitor.narration_block(skipped="本次运行关闭了模型判读（use_llm=false）")
    else:
        try:
            action = lambda: narrator.narrate(result, call=call)
            told = (run_once or (lambda _key, fn: fn()))(f"thesis-narration:{symbol}:{today}", action)
            block = monitor.narration_block(told)
        except Exception as exc:  # noqa: BLE001 - the code result is published even when the model fails
            log.warning("thesis narration failed for %s: %s", symbol, exc)
            block = monitor.narration_block(failed=f"{type(exc).__name__}: {exc}"[:300])
    versions = (execution_versions(narrator.ROLE, narrator.SKILL, use_llm=use_llm, template_source=narrator.__file__)
                if use_llm else {"model_version": "deterministic-rules", "prompt_version": ""})
    pid = monitor.publish(store, result, block, previous=previous, versions=versions)
    current = (store.get_task_projection(pid) or {}).get("payload") or monitor.build_payload(result, block)
    pushed = monitor.notify_if_changed((previous or {}).get("payload"), current, send=send)
    requests = 1 if (block or {}).get("status") == "narrated" else 0
    return {"symbol": symbol, "projection_id": pid, "conclusion": result.conclusion, "requests": requests,
            "narration": (block or {}).get("status", ""), "pushed": pushed["pushed"], "changes": pushed["changes"],
            "summary": f"{symbol} {result.conclusion}; 模型请求 {requests} 次; "
                       + ("已推送" if pushed["pushed"] else "无状态变化，未推送")}
