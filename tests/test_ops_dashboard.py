"""ops-observability-dashboard: queries over throwaway stores, pages, local-only routes, catalog coverage."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ats.config import REPO_ROOT
from ats.runtime.dashboard import pages, queries

NOW = datetime(2026, 11, 19, 3, 0, tzinfo=timezone.utc)          # Wed 11-18 22:00 New York


def _db(path: Path, ddl: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(ddl)
    return conn


@pytest.fixture
def var(tmp_path, monkeypatch) -> Path:
    v = tmp_path / "var"
    v.mkdir()
    monkeypatch.setenv("ATS_DASHBOARD_VAR", str(v))
    return v


def _paths(var: Path, workflow_config: Path | None = None) -> queries.DashboardPaths:
    p = queries.DashboardPaths.from_env()
    if workflow_config is not None:
        p = queries.DashboardPaths(p.ats, p.data, p.refresh, p.dispatch, p.schedules, workflow_config)
    return p


# --------------------------------------------------------------------------- #
# lights
# --------------------------------------------------------------------------- #
def test_light_thresholds_follow_slo():
    assert queries.light_for(True, 4, NOW - timedelta(days=1), NOW) == "green"
    assert queries.light_for(True, 4, NOW - timedelta(days=3), NOW) == "yellow"
    assert queries.light_for(True, 4, NOW - timedelta(days=5), NOW) == "red"
    assert queries.light_for(True, 4, None, NOW) == "red"
    assert queries.light_for(False, 4, None, NOW) == "grey"
    # 2026-11-21: a failure is never shown as normal, however fresh the last healthy run is
    assert queries.assess(True, 5, NOW - timedelta(days=2.4), NOW, consecutive_failures=1) == (
        "yellow", "最近一次运行失败")
    assert queries.assess(True, 5, NOW - timedelta(days=2.4), NOW, consecutive_failures=2) == (
        "red", "连续失败 2 次")
    assert queries.assess(True, 4, NOW - timedelta(days=5), NOW)[1].startswith("已超 SLO")
    # a weekly job on day 6.4 of a 10-day SLO is on schedule; on day 8.5 it missed a run
    assert queries.assess(True, 10, NOW - timedelta(days=6.4), NOW, interval_days=7)[0] == "green"
    assert queries.assess(True, 10, NOW - timedelta(days=8.5), NOW, interval_days=7)[0] == "yellow"
    assert queries.worst(["green", "yellow", "grey"]) == "yellow"


# --------------------------------------------------------------------------- #
# data sources
# --------------------------------------------------------------------------- #
def test_source_rows_three_clocks_and_no_change_counts_as_healthy(var):
    ref = _db(var / "data_refresh.sqlite", """
        CREATE TABLE refresh_runs (trigger_key TEXT, job_id TEXT, window_date TEXT, status TEXT, reason_code TEXT,
          claimed_at TEXT, started_at TEXT, completed_at TEXT, attempts INTEGER, exit_code INTEGER);
        CREATE TABLE refresh_attempts (trigger_key TEXT, attempt_no INTEGER, started_at TEXT, completed_at TEXT,
          status TEXT, exit_code INTEGER, stdout_sha256 TEXT, reason_code TEXT);""")
    rows = [
        # SEC daily: last new data 40 days ago, checked every day since -> green ("between prints is normal")
        ("company_financials_sec_daily.NVDA", "2026-10-10", "succeeded", "", "2026-10-10T08:00:00+00:00"),
        ("company_financials_sec_daily.NVDA", "2026-11-18", "no_change", "", "2026-11-18T08:00:00+00:00"),
        # IBKR news: healthy 11-16, then two failures -> 2.2 days on a 3-day SLO = yellow, 2 consecutive failures
        ("ibkr_news_daily", "2026-11-16", "succeeded", "partial_budget_deferred", "2026-11-16T22:25:00+00:00"),
        ("ibkr_news_daily", "2026-11-17", "failed", "article_source_partial", "2026-11-17T23:46:00+00:00"),
        ("ibkr_news_daily", "2026-11-18", "failed", "article_source_partial", "2026-11-18T23:12:00+00:00"),
    ]
    ref.executemany("INSERT INTO refresh_runs (trigger_key, job_id, window_date, status, reason_code, completed_at) "
                    "VALUES (?,?,?,?,?,?)", [(f"k{i}", *r) for i, r in enumerate(rows)])
    ref.commit()
    data = _db(var / "data.sqlite", """
        CREATE TABLE data_documents (document_id TEXT, source TEXT, published_at TEXT, fetched_at TEXT);
        CREATE TABLE structured_ingestion_runs (source_id TEXT, dataset_id TEXT, completed_at TEXT, accepted INTEGER);""")
    data.executemany("INSERT INTO data_documents VALUES (?,?,?,?)", [
        ("a", "ibkr_news", "2026-11-16", "2026-11-16T22:24:57+00:00"),
        ("b", "ibkr_news", "", "2026-11-17T07:00:00+08:00"),          # +08:00 == 11-16 23:00 UTC, still older
    ])
    data.execute("INSERT INTO structured_ingestion_runs VALUES ('sec_companyfacts','company_financials',"
                 "'2026-11-16T09:21:18+00:00', 3)")
    data.commit()
    by_id = {r.job_id: r for r in queries.source_rows(_paths(var), NOW)}
    sec = by_id["company_financials_sec_daily.NVDA"]
    assert sec.light == "green" and sec.last_status == "no_change"
    assert sec.last_new_at.date().isoformat() == "2026-10-10"
    assert (sec.data_time.kind, sec.data_time.at.date().isoformat()) == ("入库", "2026-11-16")
    news = by_id["ibkr_news_daily"]
    assert news.light == "red" and news.consecutive_failures == 2 and news.last_reason == "article_source_partial"
    assert news.light_reason == "连续失败 2 次"
    assert (news.data_time.kind, news.data_time.at.astimezone(timezone.utc).date().isoformat()) == ("采集", "2026-11-16")
    assert news.history[-1] == ("2026-11-18", "failed")


def test_per_entity_structured_job_reads_its_own_entity_data_time(var):
    """2026-12-08 (ANT 14.5): every SEC ticker showed the same source-level 入库 time, ANT included though it has
    no SEC data. A per-entity row reads its own entity; none is 未登记, never a neighbour's time."""
    data = _db(var / "data.sqlite", """
        CREATE TABLE structured_ingestion_runs (source_id TEXT, dataset_id TEXT, completed_at TEXT, accepted INTEGER);
        CREATE TABLE structured_series (series_id TEXT, source_id TEXT, dataset_id TEXT, entity_id TEXT);
        CREATE TABLE structured_observations (observation_id TEXT, series_id TEXT, period_end TEXT, fetched_at TEXT);""")
    data.execute("INSERT INTO structured_ingestion_runs VALUES ('sec_companyfacts','company_financials',"
                 "'2026-11-16T09:21:18+00:00', 3)")
    data.executemany("INSERT INTO structured_series VALUES (?,?,?,?)", [
        ("s_nvda", "sec_companyfacts", "company_financials", "NVDA"),
        ("s_goog", "sec_companyfacts", "company_financials", "GOOG"),
        ("c_goog", "yfinance_consensus", "market_consensus", "GOOG"),
    ])
    data.executemany("INSERT INTO structured_observations VALUES (?,?,?,?)", [
        ("o1", "s_nvda", "2026-07-31", "2026-08-28T03:00:00+00:00"),
        ("o2", "s_nvda", "2026-10-31", "2026-11-16T09:21:00+00:00"),
        ("o3", "s_goog", "2026-09-30", "2026-10-30T07:12:58+00:00"),
        ("o4", "s_goog", "2027-12-31", "2026-10-30T07:12:58+00:00"),    # a period not yet ended is not 数据期
        ("o5", "c_goog", "2026-09-30", "2026-11-18T07:00:00+00:00"),
    ])
    data.commit()
    by_id = {r.job_id: r for r in queries.source_rows(_paths(var), NOW)}
    nvda = by_id["company_financials_sec_daily.NVDA"].data_time
    assert (nvda.kind, nvda.at.date().isoformat(), nvda.period) == ("入库", "2026-11-16", "2026-10-31")
    goog = by_id["company_financials_sec_daily.GOOG"].data_time
    assert (goog.kind, goog.at.date().isoformat(), goog.period) == ("入库", "2026-10-30", "2026-09-30")
    ant = by_id["company_financials_sec_daily.ANT"].data_time
    assert ant.at is None and not ant.period
    assert "未登记" in pages._data_time(ant, NOW)
    consensus = by_id["consensus_daily.GOOG"].data_time          # estimates point at future periods: no 数据期
    assert (consensus.at.date().isoformat(), consensus.period) == ("2026-11-18", "")
    assert by_id["consensus_daily.NVDA"].data_time.at is None
    # a structured source this store keeps no series for keeps the source-level time
    assert by_id["company_financials_weekly.NVDA"].data_time.at is None
    # a job with no runs in the window and no healthy run at all is red, never silently green
    assert by_id["tw_ic_exports_monthly"].light == "red"
    groups = {g.group: g for g in queries.source_groups(list(by_id.values()))}
    assert groups["company_financials_sec_daily"].expanded


# --------------------------------------------------------------------------- #
# workflows
# --------------------------------------------------------------------------- #
def _workflow_config(tmp_path: Path) -> Path:
    cfg = tmp_path / "wf"
    cfg.mkdir()
    (cfg / "research_schedules.yaml").write_text(
        "version: '1'\nworkflows:\n  technical-review:\n    enabled: true\n"
        "    cron: {day_of_week: mon-fri, hour: 8, minute: 30, timezone: America/New_York}\n", encoding="utf-8")
    (cfg / "trade_schedules.yaml").write_text("version: '1'\nworkflows: {}\n", encoding="utf-8")
    return cfg


def test_grid_marks_missed_paused_and_holiday(var, tmp_path):
    ats = _db(var / "ats.sqlite", """
        CREATE TABLE workflow_runs (run_id TEXT, request_json TEXT, status TEXT, started_at TEXT, created_at TEXT,
          ended_at TEXT, result_json TEXT);
        CREATE TABLE decision_cycles (cycle_id TEXT, status TEXT, created_at TEXT, research_snapshot TEXT);""")
    req = json.dumps({"requested_tasks": ["technical-review"]})
    ats.executemany("INSERT INTO workflow_runs (run_id, request_json, status, started_at) VALUES (?,?,?,?)", [
        ("r1", req, "incomplete", "2026-11-18T13:30:00+00:00"),
        ("r2", req, "complete", "2026-11-18T13:45:00+00:00"),
        ("r3", req, "complete", "2026-11-12T13:30:00+00:00"),
    ])
    ats.commit()
    disp = _db(var / "phase_f_dispatch.sqlite", """
        CREATE TABLE schedule_runtime_claims (workflow TEXT, status TEXT, identity TEXT, updated_at TEXT);
        CREATE TABLE schedule_owner_log (seq INTEGER, workflow TEXT, action TEXT, at TEXT);""")
    disp.executemany("INSERT INTO schedule_owner_log VALUES (?,?,?,?)", [
        (1, "technical-review", "rollback", "2026-11-16T00:00:00+00:00"),
        (2, "technical-review", "switch", "2026-11-17T00:00:00+00:00")])
    disp.commit()
    paths = _paths(var, _workflow_config(tmp_path))
    days, rows = queries.workflow_grid(paths, NOW, days=14)
    cells = {c.day.isoformat(): c for c in rows[0].cells}
    assert days[-1].isoformat() == "2026-11-18"
    assert (cells["2026-11-18"].state, cells["2026-11-18"].count) == ("incomplete", 2)   # the worse state wins
    assert cells["2026-11-12"].state == "complete"
    assert cells["2026-11-17"].state == "missed"       # scheduled weekday, trading day, no run
    assert cells["2026-11-16"].state == "paused"       # inside a pause window
    assert cells["2026-11-15"].state == "none"         # Sunday: not scheduled
    assert cells["2026-11-11"].state == "missed"       # Veterans Day: NYSE is open
    html = pages.workflows_page(days, rows, {"workflows": {}}, [], NOW)
    assert "缺" in html and "/dashboard/workflows/run/r3" in html            # one run: straight to it
    assert "/dashboard/workflows/technical-review/2026-11-18" in html          # two runs: the day's list
    runs = queries.runs_on_day(paths, "technical-review",
                               datetime(2026, 11, 18).date(), NOW)
    assert [r["run_id"] for r in runs] == ["r1", "r2"]


def test_grid_a_workflow_before_its_first_switch_is_paused_not_missed(var, tmp_path):
    """ant-thesis-monitor 5.2: a weekly workflow waiting for its approved resume is not "应跑未跑"; once handed to
    the Dispatcher, a skipped Saturday is."""
    _db(var / "ats.sqlite", """
        CREATE TABLE workflow_runs (run_id TEXT, request_json TEXT, status TEXT, started_at TEXT, created_at TEXT,
          ended_at TEXT, result_json TEXT);
        CREATE TABLE decision_cycles (cycle_id TEXT, status TEXT, created_at TEXT, research_snapshot TEXT);""").commit()
    disp = _db(var / "phase_f_dispatch.sqlite", """
        CREATE TABLE schedule_runtime_claims (workflow TEXT, status TEXT, identity TEXT, updated_at TEXT);
        CREATE TABLE schedule_owner_log (seq INTEGER, workflow TEXT, action TEXT, at TEXT);""")
    disp.execute("INSERT INTO schedule_owner_log VALUES (1, 'technical-review', 'switch', '2026-11-12T00:00:00+00:00')")
    disp.commit()
    cfg = tmp_path / "wf"
    cfg.mkdir()
    (cfg / "research_schedules.yaml").write_text(
        "version: '1'\nworkflows:\n  thesis-monitor:\n    enabled: true\n"
        "    cron: {day_of_week: sat, hour: 11, minute: 0, timezone: Asia/Taipei}\n"
        "  technical-review:\n    enabled: true\n"
        "    cron: {day_of_week: sat, hour: 11, minute: 0, timezone: Asia/Taipei}\n", encoding="utf-8")
    (cfg / "trade_schedules.yaml").write_text("version: '1'\nworkflows: {}\n", encoding="utf-8")
    _days, rows = queries.workflow_grid(_paths(var, cfg), NOW, days=14)
    by = {r.workflow_id: {c.day.isoformat(): c.state for c in r.cells} for r in rows}
    assert by["thesis-monitor"]["2026-11-14"] == "paused"          # never handed to the Dispatcher
    assert by["technical-review"]["2026-11-07"] == "paused"        # before its first switch (11-12)
    assert by["technical-review"]["2026-11-14"] == "missed"        # owned since 11-12, Saturday skipped


# --------------------------------------------------------------------------- #
# lineage agrees with the Chief report
# --------------------------------------------------------------------------- #
def test_lineage_uses_the_chief_report_resolver(var):
    from ats.agents.provenance import cite_projection

    pid, fake = "a" * 32, "f" * 32
    item = {"projection_id": pid, "agent_role": "technical_review", "scope_id": "LITE",
            "as_of": "2026-11-18T13:30:00+00:00", "task_id": "technical_review"}
    ats = _db(var / "ats.sqlite", """
        CREATE TABLE decision_cycles (cycle_id TEXT, status TEXT, created_at TEXT, research_snapshot TEXT);
        CREATE TABLE decision_revisions (cycle_id TEXT, revision_no INTEGER, orders_json TEXT, rationale TEXT,
          created_at TEXT);
        CREATE TABLE task_projection_envelopes (projection_id TEXT, agent_role TEXT, scope_id TEXT, as_of TEXT,
          input_refs TEXT, data_vintage_refs TEXT);""")
    ats.execute("INSERT INTO decision_cycles VALUES (?,?,?,?)", ("chief-x", "manual_review", "2026-11-18T14:45:00+00:00",
                json.dumps({"built_at": "2026-11-18T14:45:00+00:00", "items": [item]})))
    ats.execute("INSERT INTO decision_revisions VALUES (?,?,?,?,?)", (
        "chief-x", 1, json.dumps([{"action": "sell", "symbol": "LITE", "qty": 10, "references": [pid, fake]}]),
        json.dumps({"summary": "s", "reference_audit": {"unknown": [fake]}}), "2026-11-18T14:49:00+00:00"))
    ats.execute("INSERT INTO task_projection_envelopes VALUES (?,?,?,?,?,?)", (
        pid, "technical_review", "LITE", item["as_of"], "[]", json.dumps(["market-session:LITE:2026-11-18:before-close"])))
    ats.commit()
    d = queries.lineage(_paths(var), "chief-x")
    order = d["decisions"][0]
    assert order.label == "sell LITE 10 股"
    assert order.children[0].label == cite_projection(item, datetime(2026, 11, 18, 14, 45, tzinfo=timezone.utc))
    assert order.children[0].children[0].label == "行情 LITE · 2026-11-18 收盘前"
    assert order.children[1].unknown
    html = pages.lineage_page(d, NOW)
    assert "1 个引用不在本轮快照中" in html


# --------------------------------------------------------------------------- #
# routes: every page renders on empty stores; tunnelled requests are refused
# --------------------------------------------------------------------------- #
def _client():
    from fastapi.testclient import TestClient

    from ats.runtime.server import build_app

    return TestClient(build_app(), base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))


@pytest.mark.parametrize("path", ["/dashboard", "/dashboard/sources", "/dashboard/sources?only=issues",
                                  "/dashboard/sources/macro_series_daily", "/dashboard/workflows",
                                  "/dashboard/lineage"])
def test_pages_render_on_empty_stores(var, path):
    r = _client().get(path)
    assert r.status_code == 200, r.text[:500]
    assert "运维看板" in r.text and 'http-equiv="refresh" content="60"' in r.text


def test_unknown_ids_are_404(var):
    c = _client()
    assert c.get("/dashboard/workflows/technical-review/2026-11-18").status_code == 200
    assert c.get("/dashboard/workflows/run/nope").status_code == 404
    assert c.get("/dashboard/lineage/nope").status_code == 404


def test_dashboard_refuses_tunnelled_and_remote_requests(var):
    c = _client()
    assert c.get("/dashboard", headers={"cf-ray": "abc"}).status_code == 403
    assert c.get("/dashboard", headers={"x-forwarded-for": "1.2.3.4"}).status_code == 403
    assert c.get("/dashboard", headers={"host": "abc.trycloudflare.com"}).status_code == 403
    from fastapi.testclient import TestClient

    from ats.runtime.server import build_app

    remote = TestClient(build_app(), base_url="http://127.0.0.1:8000", client=("10.0.0.5", 50000))
    assert remote.get("/dashboard").status_code == 403
    # the approval webhook is untouched by the guard
    assert c.get("/health", headers={"cf-ray": "abc"}).status_code == 200


# --------------------------------------------------------------------------- #
# Chinese notes
# --------------------------------------------------------------------------- #
def test_every_enabled_job_and_workflow_has_a_note():
    import yaml

    from ats.data.refresh import load_plan
    from ats.workflow.planning import TASK_ROLE

    catalog = queries.load_catalog()
    groups = {j.id[: -len(j.entity) - 1] if j.entity else j.id for j in load_plan().jobs if j.enabled}
    missing = sorted(g for g in groups if g not in catalog["jobs"] or catalog["jobs"][g].missing)
    assert not missing, f"config/ops/catalog_zh.yaml lacks notes for jobs: {missing}"
    workflows = set(TASK_ROLE)
    for name in ("research_schedules.yaml", "trade_schedules.yaml"):
        raw = yaml.safe_load((REPO_ROOT / "config" / "workflow" / name).read_text(encoding="utf-8"))
        workflows |= {w for w, b in (raw.get("workflows") or {}).items() if b.get("enabled")}
    missing = sorted(w for w in workflows if w not in catalog["workflows"] or catalog["workflows"][w].missing)
    assert not missing, f"config/ops/catalog_zh.yaml lacks notes for workflows: {missing}"


def test_note_renders_as_click_to_open_and_missing_is_flagged():
    n = queries.Note(label="台湾集成电路出口", what="HS8542", source="台湾财政部", used_by="层分析", if_broken="缺证人")
    html = pages.note(n)
    assert "<details" in html and "<b>是什么：</b>HS8542" in html and "<b>坏了影响：</b>缺证人" in html
    assert "缺说明" in pages.note(None) and "缺说明" in pages.note(queries.Note())


# --------------------------------------------------------------------------- #
# task outputs on the run page
# --------------------------------------------------------------------------- #
def test_run_page_shows_what_each_task_produced(var):
    ats = _db(var / "ats.sqlite", """
        CREATE TABLE workflow_runs (run_id TEXT, request_json TEXT, status TEXT, started_at TEXT, created_at TEXT,
          ended_at TEXT, result_json TEXT);
        CREATE TABLE agent_runs (run_id TEXT, task_instance_key TEXT, task_id TEXT, scope_json TEXT, attempt_no INTEGER,
          status TEXT, error_code TEXT, error_detail TEXT, started_at TEXT, ended_at TEXT, projection_refs_json TEXT);
        CREATE TABLE workflow_run_status_history (run_id TEXT);
        CREATE TABLE task_projection_envelopes (projection_id TEXT, agent_role TEXT, scope_id TEXT, as_of TEXT,
          created_at TEXT, status TEXT, payload TEXT, data_vintage_refs TEXT);""")
    ats.execute("INSERT INTO workflow_runs VALUES ('run-1', ?, 'complete', '2026-11-19T13:30:00+00:00', '', "
                "'2026-11-19T13:36:43+00:00', '{}')", (json.dumps({"requested_tasks": ["fundamental-routine"]}),))
    tasks = [
        ("k:fundamental-routine:GOOG", "fundamental-routine", "succeeded", ["u1", "u2"]),
        ("k:information-brief:GOOG", "information-brief", "succeeded", ["b1"]),
        ("k:technical-review:AAPL", "technical-review", "succeeded", ["t1"]),
        ("k:technical-review:MSFT", "technical-review", "blocked", []),
    ]
    for key, task_id, status, refs in tasks:
        ats.execute("INSERT INTO agent_runs VALUES ('run-1',?,?,'{}',1,?,?,?,'2026-11-19T13:30:10+00:00',"
                    "'2026-11-19T13:30:20+00:00',?)",
                    (key, task_id, status, "data_product_unhealthy" if status == "blocked" else None,
                     "no recent price bar" if status == "blocked" else None, json.dumps(refs)))
    envelopes = [
        ("u1", "fundamental_expectation_update", "GOOG", "2026-11-19T13:30:15+00:00",
         {"change_class": "确认", "explanation": "TPU出货翻倍预期", "driver": "[确认] Ming-Chi Kuo：TPU 出货翻倍",
          "period": "Q3 FY2026", "metric": "narrative"}, ["consensus:GOOG@2026-11-19T07:00:00+00:00"]),
        ("u2", "fundamental_expectation_update", "GOOG", "2026-11-19T13:30:15+00:00",
         {"change_class": "新增", "explanation": "HBM定价细节", "driver": "[新增] SemiAnalysis", "period": "Q3 FY2026",
          "metric": "narrative"}, []),
        # created before the task started: carried over, not produced by this run
        ("b1", "information_brief", "GOOG", "2026-11-19T13:00:05+00:00",
         {"headline": "GOOG 信息材料更新", "relevance": "high", "source_count": 3, "sources": ["semianalysis"],
          "fact_changes": ["SK 海力士寻求切入 Google 下一代 TPU"], "event_time": "2026-11-16T00:00:00+00:00"}, []),
        ("t1", "technical_review", "AAPL", "2026-11-19T13:30:18+00:00",
         {"signal": "bullish", "score": 7, "suggested_exposure": 1.0, "previous_exposure": 1.0,
          "levels": {"close": 352.45, "sma200": 302.08}, "vix": 22.35, "vix3m": 24.29,
          "invalidation": ["收盘价跌破 200 日线 302.08"]}, ["market-session:AAPL:2026-11-18:before-close"]),
    ]
    for pid, role, scope, at, payload, vintages in envelopes:
        ats.execute("INSERT INTO task_projection_envelopes VALUES (?,?,?,?,?, 'published', ?, ?)",
                    (pid, role, scope, at, at, json.dumps(payload, ensure_ascii=False), json.dumps(vintages)))
    ats.commit()
    detail = queries.run_detail(_paths(var), "run-1")
    by_key = {t["task_instance_key"]: t for t in detail["tasks"]}
    assert [o["projection_id"] for o in by_key["k:fundamental-routine:GOOG"]["outputs"]] == ["u1", "u2"]
    assert by_key["k:information-brief:GOOG"]["outputs"][0]["reused"] is True
    assert by_key["k:technical-review:AAPL"]["outputs"][0]["reused"] is False

    html = pages.run_page(detail, {"workflows": {}}, NOW)
    assert "2 条预期更新 · 新增 1 / 确认 1" in html and "TPU出货翻倍预期" in html
    assert "一致预期 GOOG · 采集 11-19 07:00" in html                       # vintages, as in the Chief report
    assert "沿用 11-19 13:00 UTC 生成的产出" in html and "GOOG 信息材料更新" in html
    assert "看多 · 评分 7/7 · 建议敞口上限 100%" in html and "收盘价跌破 200 日线 302.08" in html
    assert "查看完整内容（原始字段）" in html
    assert "data_product_unhealthy" in html and "no recent price bar" in html
    assert 'http-equiv="refresh"' not in html                                 # a finished run does not reload


def test_unknown_role_falls_back_to_a_field_list():
    from ats.runtime.dashboard.outputs import task_outputs

    html = task_outputs({"outputs": [{"projection_id": "x", "role": "new_role", "scope_id": "", "as_of": None,
                                      "created_at": None, "payload": {"summary": "新角色的结论", "items": [1, 2]},
                                      "vintages": [], "reused": False}]})
    assert "新角色的结论" in html and "2 项" in html
    assert "已不在库中" in task_outputs({"outputs": [{"projection_id": "gone", "missing": True}]})



def test_sources_page_puts_problems_first_and_folds_the_full_list(var):
    from types import SimpleNamespace

    def row(job_id, light, failures=0, reason=""):
        return SimpleNamespace(
            job_id=job_id, group=job_id.split(".")[0], entity="", domain="derived", schedule="daily", slo_days=5,
            enabled=True, sources=(), last_status="failed" if failures else "succeeded", last_reason="",
            last_window="", last_at=None, last_healthy_at=NOW - timedelta(days=2), last_new_at=None,
            consecutive_failures=failures, data_time=queries.DataTime(), light=light, light_reason=reason,
            history=[])

    rows = [row("calendar_bea_daily", "red", 2, "连续失败 2 次"), row("macro_series_daily", "green"),
            row("calendar_fomc_daily", "yellow", 1, "最近一次运行失败")]
    groups = [queries.SourceGroup(r.group, r.domain, [r]) for r in rows]
    html = pages.sources_page(groups, {"jobs": {}}, NOW)
    top, rest = html.split("全部 3 个采集点", 1)
    assert "需要处理 2 项" in top and "calendar_bea_daily" in top and "calendar_fomc_daily" in top
    assert top.index("calendar_bea_daily") < top.index("calendar_fomc_daily")      # 异常 before 注意
    assert "macro_series_daily" not in top and "macro_series_daily" in rest           # healthy rows folded
    assert "连续失败 2 次" in top and "异常" in top
    only = pages.sources_page(groups, {"jobs": {}}, NOW, only="issues")
    assert "macro_series_daily" not in only
