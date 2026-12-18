"""Scheduling of the thesis monitor: task registry, Saturday schedule, earnings route, run entry (ant-thesis-monitor 5.1)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml
from test_thesis_engine import FALL, RAMP_UP, FakeInputs, q

from ats.agent.task_projection import ProjectionScope
from ats.agents.thesis import entry, monitor
from ats.config import REPO_ROOT
from ats.workflow import planning
from ats.workflow.dispatcher import default_adapters
from ats.workflow.routing import _routes, route_applies

CONFIG = REPO_ROOT / "config"


def test_task_is_registered_with_its_projection_role():
    registry = planning.task_registry()
    spec = registry.spec("thesis-monitor")
    assert spec.agent_role == "thesis_monitor" and spec.depends_on == ()
    assert "thesis-monitor" in default_adapters()


def test_scope_is_every_symbol_with_a_thesis_config():
    scopes = planning._scopes("thesis-monitor", ProjectionScope(kind="portfolio", id="thesis-targets"), CONFIG)
    assert [s.id for s in scopes] == ["ANT"]
    assert planning._scopes("thesis-monitor", ProjectionScope(kind="entity", id="ant"), CONFIG)[0].id == "ANT"


def test_its_plan_records_the_thesis_config_and_risk_windows():
    paths = planning._config_paths(["thesis-monitor"], "", [])
    assert {"thesis/ANT.yaml", "risk.yaml"} <= paths


def test_saturday_after_the_sector_review():
    schedules = yaml.safe_load((CONFIG / "workflow/research_schedules.yaml").read_text())["workflows"]
    thesis, sector = schedules["thesis-monitor"]["cron"], schedules["sector-review"]["cron"]
    assert thesis["day_of_week"] == sector["day_of_week"] == "sat"
    assert (thesis["hour"], thesis["minute"]) > (sector["hour"], sector["minute"])
    assert thesis["timezone"] == sector["timezone"]


def test_earnings_release_routes_it_only_for_monitored_symbols():
    release = next(r for r in _routes() if r["event_type"] == "earnings" and r["event_subtype"] == "release")
    assert "thesis-monitor" in release["workflow_ids"]
    assert route_applies("thesis-monitor", ProjectionScope(kind="entity", id="ANT"))
    assert not route_applies("thesis-monitor", ProjectionScope(kind="entity", id="NVDA"))
    assert route_applies("fundamental-event", ProjectionScope(kind="entity", id="NVDA"))


def test_a_workflow_without_an_owner_row_is_paused(monkeypatch):
    from ats.workflow import schedule_runtime as rt

    rt.initialize()
    with rt.closing(rt._connect(write=True)) as conn:
        conn.execute("DELETE FROM schedule_scope_owners WHERE workflow='thesis-monitor'")
        conn.commit()
    assert rt.current_owner("thesis-monitor", {"kind": "entity", "id": "ANT"}) == "legacy"


def _fake():
    return FakeInputs(series={"ramp_adoption_monthly": RAMP_UP, "openrouter_token_share_weekly": FALL,
                              "new_annualized_revenue": q(10.76, 27.30, 21.60)}, standing={"Terminal-Bench 4.1": True})


class Sent:
    def __init__(self):
        self.messages = []

    def __call__(self, title, body):
        self.messages.append(title)


def test_run_entry_publishes_and_pushes_only_on_change():
    from ats.memory import get_store

    store, sent = get_store(), Sent()
    first = entry.run_monitor("ANT", store=store, today=date(2026, 12, 12), use_llm=False, inputs=_fake(), send=sent)
    assert first["requests"] == 0 and first["narration"] == "skipped" and first["pushed"]
    second = entry.run_monitor("ANT", store=store, today=date(2026, 12, 19), use_llm=False, inputs=_fake(), send=sent)
    assert not second["pushed"] and len(sent.messages) == 1
    latest = monitor.latest(store, "ANT")
    assert latest["projection_id"] == second["projection_id"]
    assert latest["payload"]["previous_ref"] == first["projection_id"]


def test_model_failure_still_publishes_the_code_result():
    from ats.memory import get_store

    def broken(*_a, **_k):
        raise RuntimeError("provider down")

    out = entry.run_monitor("ANT", store=get_store(), today=date(2026, 12, 12), inputs=_fake(), call=broken,
                            send=Sent())
    payload = monitor.latest(get_store(), "ANT")["payload"]
    assert out["narration"] == "failed" and "provider down" in payload["narration"]["note"]
    assert payload["rules"]


def test_docs_name_the_manual_command():
    ops = Path(REPO_ROOT / "docs/OPERATIONS.md").read_text(encoding="utf-8")
    assert "ats workflow run --task thesis-monitor --scope-kind entity --scope-id ANT" in ops
    arch = Path(REPO_ROOT / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "thesis-monitor" in arch
