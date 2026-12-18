"""A group release check must not read as normal while one of its sources gives nothing.

2026-12-04: TickerTrends failed four weeks running inside `frontier_ai_labs_revenue` while Sacra succeeded.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from ats.data import persistent_queue, refresh
from ats.runtime.dashboard.queries import assess

NOW = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)        # Friday, after the 07:50 UTC window
JOB_ID = "frontier_ai_labs_revenue_p7d_refresh"


class _Queue:
    packet: dict = {}

    def __init__(self, *a, **k):
        pass

    def enqueue(self, **kwargs):
        return f"task-{kwargs['trigger_ref']}", True

    def run_one(self, **kwargs):
        return {"stdout": type(self).packet, "reported_status": type(self).packet["status"], "exit_code": 0,
                "result": {"stdout_sha256": "x"}}

    def record_lineage(self, *a, **k):
        pass


def _run(tmp_path, monkeypatch, sources, status="partial"):
    monkeypatch.setattr(persistent_queue, "PersistentIngestionQueue", _Queue)
    monkeypatch.setattr(refresh, "_references", lambda *a, **k: {
        "runs": [], "checks": ["check-1"], "raw": [], "admission": [], "published": []})
    monkeypatch.setattr(refresh, "_utc_now", lambda: NOW)
    plan = refresh.load_plan()
    plan = replace(plan, jobs=tuple(j for j in plan.jobs if j.id == JOB_ID),
                   ledger_path=tmp_path / "ledger.sqlite")
    assert plan.jobs, "the shipped schedule must still define the revenue group job"
    _Queue.packet = {"status": status, "sources": sources}
    return refresh.run_tick(plan, now=NOW, data_db=tmp_path / "missing.sqlite")[0]


def _source(source_id, status):
    return {"source_id": source_id, "status": status}


@pytest.mark.parametrize("failure", ["validation_failed", "unreachable", "methodology_drift"])
def test_a_dead_source_in_the_group_is_named_and_turns_the_job_yellow(tmp_path, monkeypatch, failure):
    result = _run(tmp_path, monkeypatch, [_source("sacra_public_company_profiles", "no_change"),
                                          _source("tickertrends_public_research", failure)])
    assert result["status"] in {"succeeded", "no_change"}
    assert result["reason"] == refresh.PARTIAL_ROUTE_REASON + "tickertrends_public_research"
    light, why = assess(True, 10, NOW, NOW, consecutive_partial=1,
                        failed_routes="tickertrends_public_research")
    assert light == "yellow" and "tickertrends_public_research" in why


def test_a_group_whose_sources_all_answer_stays_normal(tmp_path, monkeypatch):
    result = _run(tmp_path, monkeypatch, [_source("sacra_public_company_profiles", "no_change"),
                                          _source("tickertrends_public_research", "no_change")],
                  status="no_change")
    assert result["status"] == "no_change" and not result["reason"].startswith(refresh.PARTIAL_ROUTE_REASON)
