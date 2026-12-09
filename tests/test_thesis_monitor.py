"""Thesis-monitor projection, report, dashboard page and Feishu push (ant-thesis-monitor 4.1–4.4)."""

from __future__ import annotations

import copy
from datetime import date
from html import escape

import pytest
from test_thesis_engine import FALL, RAMP_UP, FakeInputs, q

from ats.agent.task_projection import (
    EnvelopeValidationError,
    ProjectionScope,
    build_envelope,
    validate_payload,
)
from ats.agents.thesis import engine, monitor, report
from ats.agents.thesis.narrator import HitNote, JudgedIndicator, Narration, NarrationView
from ats.config import load_thesis_config


@pytest.fixture()
def result():
    inputs = FakeInputs(series={"ramp_adoption_monthly": RAMP_UP, "openrouter_token_share_weekly": FALL,
                                "new_annualized_revenue": q(10.76, 27.30, 21.60)},
                        standing={"Terminal-Bench 4.1": True})
    return engine.run(load_thesis_config("ANT"), inputs, today=date(2026, 12, 12))


def narration():
    view = NarrationView(
        judged=[JudgedIndicator(indicator="生态嵌入", conclusion="正常", reason="未见改用竞品", citations=["@1：MCP"])],
        hits=[HitNote(target="OpenRouter 份额", explanation="分母放大", caveat="口径变化", caveat_note="@2：全站 +39%")],
        summary="只有收入增长一个问题。")
    return Narration(view=view, cache_key="k", cached=False, requests=1, dropped=["命中解释 E1"])


@pytest.fixture()
def payload(result):
    return monitor.build_payload(result, monitor.narration_block(narration()))


# --------------------------------------------------------------------------- #
# 4.1 投影
# --------------------------------------------------------------------------- #
def test_payload_validates_against_the_registered_role(payload):
    validated = validate_payload("thesis_monitor", payload)
    assert validated.schema_name == "ThesisMonitor"


@pytest.mark.parametrize("field", ["target_weight", "qty", "notional"])
def test_draft_with_sizing_fields_is_rejected(payload, field):
    with pytest.raises(EnvelopeValidationError):
        build_envelope(role="thesis_monitor", payload={**payload, field: 0.06},
                       scope=ProjectionScope(kind="entity", id="ANT"), as_of="2026-12-12T00:00:00+00:00")


def test_sizing_field_inside_a_rule_is_rejected(payload):
    bad = copy.deepcopy(payload)
    bad["rules"][0]["quantity"] = 100
    with pytest.raises(EnvelopeValidationError):
        validate_payload("thesis_monitor", bad)


def test_rule_holding_is_recorded_as_a_rule_not_an_order(result):
    held = copy.deepcopy(result)
    held.exits[0].outcome = engine.HOLDS
    held.exit_signal = True
    p = monitor.build_payload(held)
    rule = next(r for r in p["rules"] if r["id"] == "E1")
    assert rule["outcome"] == "成立" and rule["basis"]
    assert set(rule) == {"id", "kind", "label", "question", "outcome", "basis"}
    validate_payload("thesis_monitor", p)


def test_publish_and_read_back_latest(result):
    from ats.memory import get_store

    store = get_store()
    first = monitor.publish(store, result, monitor.narration_block(skipped="测试"))
    row = monitor.latest(store, "ANT")
    assert row["projection_id"] == first and row["payload"]["narration"]["status"] == "skipped"
    later = copy.deepcopy(result)
    later.as_of = "2026-12-19"
    second = monitor.publish(store, later, previous=row)
    newest = monitor.latest(store, "ANT")
    assert newest["projection_id"] == second and newest["payload"]["previous_ref"] == first


def test_priority_note_is_recorded(result):
    assert "锚点“模型领先”" in result.priority_note


# --------------------------------------------------------------------------- #
# 4.2 报告
# --------------------------------------------------------------------------- #
def test_report_opens_with_coverage_and_separates_code_from_model(payload):
    text = report.render_markdown(payload)
    heads = [line for line in text.splitlines() if line.startswith("## ")]
    assert heads[0] == "## 数据覆盖" and heads[1].startswith("## 一、结论（代码算出）")
    assert heads.index("## 四、模型解释（只作说明，不改变上面任何判定）") > heads.index("## 三、指标（代码算出）")
    code_part, model_part = text.split("## 四、模型解释")
    assert "分母放大" not in code_part and "分母放大" in model_part
    assert "| OpenRouter 份额 | 恶化（代理） | 分母放大 | 口径变化 | @2：全站 +39% |" in model_part
    assert "命中解释 E1" in model_part


def test_report_file_never_replaces_an_existing_one(payload, tmp_path, result):
    from ats.memory import get_store

    store = get_store()
    pid = monitor.publish(store, result, monitor.narration_block(narration()))
    first = report.write(store, [pid], output_dir=tmp_path)
    second = report.write(store, [pid], output_dir=tmp_path)
    assert first[0].endswith("持仓论点监测-ANT-2026-12-12.md") and second[0].endswith("持仓论点监测-ANT-2026-12-12-v2.md")


def test_publisher_skips_without_new_projection():
    from ats.workflow import report_publishers

    out = report_publishers.thesis_monitor_report([], store_path=None)
    assert out["status"] == "skipped"
    assert report_publishers.PUBLISHERS["thesis-monitor"] == (report_publishers.thesis_monitor_report,)


def test_skipped_narration_is_said_in_the_report(result):
    text = report.render_markdown(monitor.build_payload(result, monitor.narration_block(skipped="费用待批")))
    assert "本期跳过模型解释：费用待批" in text


# --------------------------------------------------------------------------- #
# 4.3 看板
# --------------------------------------------------------------------------- #
def test_dashboard_page_shows_the_latest_run_like_the_report(result, tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from ats.memory import get_store
    from ats.runtime.dashboard import routes

    store = get_store()
    monitor.publish(store, result, monitor.narration_block(skipped="旧"))
    later = copy.deepcopy(result)
    later.as_of = "2026-12-19"
    monitor.publish(store, later, monitor.narration_block(narration()), previous=monitor.latest(store, "ANT"))
    store.conn.commit()
    var = tmp_path / "var"
    var.mkdir()
    import sqlite3

    target = sqlite3.connect(var / "ats.sqlite")          # backup, not a file copy: the store runs in WAL mode
    store.conn.backup(target)
    target.close()
    monkeypatch.setenv("ATS_DASHBOARD_VAR", str(var))
    app = FastAPI()
    routes.mount(app)
    page = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)).get("/dashboard/thesis/ANT").text
    assert "论点监测 · ANT · 2026-12-19" in page and "持仓论点监测-ANT-2026-12-19.md" in page
    latest = monitor.latest(store, "ANT")["payload"]
    for section in report.sections(latest):
        assert section.title in page
        for table in section.tables:
            for row in table.rows:
                assert all(escape(cell) in page for cell in row if cell)


def test_dashboard_page_without_runs(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from ats.runtime.dashboard import pages

    assert "还没有已发布的监测结果" in pages.thesis_page([], datetime.now(UTC))


# --------------------------------------------------------------------------- #
# 4.4 推送
# --------------------------------------------------------------------------- #
class Sent:
    def __init__(self):
        self.messages = []

    def __call__(self, title, body):
        self.messages.append((title, body))


def test_no_change_no_push(payload):
    sent = Sent()
    out = monitor.notify_if_changed(copy.deepcopy(payload), payload, send=sent)
    assert out == {"pushed": False, "changes": []} and not sent.messages


def test_narration_change_alone_is_not_a_state_change(payload):
    other = copy.deepcopy(payload)
    other["narration"]["summary"] = "换了说法"
    assert monitor.changes(payload, other) == []


def test_indicator_rule_or_review_change_pushes(payload):
    for mutate, expect in (
            (lambda p: p["indicators"][0].update(verdict="恶化", shown="恶化"), "算力费用率"),
            (lambda p: p["rules"][0].update(outcome="成立"), "E1"),
            (lambda p: p.update(review_point=True, review_reasons=["Q3 财报入库"]), "进入复核点")):
        current = copy.deepcopy(payload)
        mutate(current)
        sent = Sent()
        out = monitor.notify_if_changed(payload, current, send=sent)
        assert out["pushed"] and len(sent.messages) == 1 and expect in sent.messages[0][1]


def test_first_run_pushes(payload):
    sent = Sent()
    assert monitor.notify_if_changed(None, payload, send=sent)["changes"] == ["首期监测"]


def test_push_failure_does_not_raise(payload):
    def broken(title, body):
        raise RuntimeError("feishu down")

    current = copy.deepcopy(payload)
    current["rules"][0]["outcome"] = "成立"
    out = monitor.notify_if_changed(payload, current, send=broken)
    assert not out["pushed"] and "feishu down" in out["error"]
