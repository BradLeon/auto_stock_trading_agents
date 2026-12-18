"""Holding-thesis monitor as an optional Chief category (ant-decision-integration 1.1)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta

import yaml

from ats.agent.task_projection import ProjectionScope
from ats.agents.chief import assemble as asm
from ats.config import REPO_ROOT
from ats.decision.snapshot import ResearchSnapshot

NOW = datetime(2026, 12, 14, 13, 0, tzinfo=UTC)


def payload(*, review=True, exit_holds=False, conclusion=None):
    rules = [{"id": "E1", "kind": "exit", "label": "旗舰被追平", "outcome": "成立" if exit_holds else "不成立",
              "basis": "Terminal-Bench 4.1：竞品追平"},
             {"id": "R6", "kind": "reduce", "label": "收入增长", "outcome": "成立", "basis": "新增年化收入：273.0 亿 → 216.0 亿"},
             {"id": "A1", "kind": "add", "label": "份额", "outcome": "不满足", "basis": ""}]
    return {"entity": "ANT", "run_date": "2026-12-12", "config_digest": "d", "rules": rules,
            "conclusion": conclusion or ("退出信号（可行动）" if review and exit_holds else "维持" if review else "观察中"),
            "indicators": [{"key": "新增年化收入", "verdict": "恶化", "shown": "增长放缓", "basis": "环比 −20.9%"}],
            "exit_signal": exit_holds, "reduce_signal": "记录待复核", "reduce_questions": ["收入增长"],
            "add_signal": False, "priority_note": "锚点“收入增长”有减仓信号", "review_point": review,
            "review_reasons": ["Gemini 4 Argon 发布满 8 周"] if review else [], "no_add": True,
            "no_add_reasons": ["首份季报入库前"], "narration": {"status": "narrated", "summary": "新增年化收入环比下降"}}


def row(days_ago=2.0, **kw):
    as_of = NOW - timedelta(days=days_ago)
    return {"projection_id": "tm-1", "agent_role": "thesis_monitor", "scope_kind": "entity", "scope_id": "ANT",
            "as_of": as_of.isoformat(), "valid_until": None, "schema_name": "ThesisMonitor", "schema_version": "v1",
            "status": "published", "content_hash": "h-tm-1", "input_refs": [], "payload": payload(**kw)}


def patch(monkeypatch, found):
    monkeypatch.setattr(asm, "_latest_row", lambda store, role, scope, **k: found if scope.id == "ANT" else None)


def test_a_fresh_run_is_frozen_and_visible(monkeypatch):
    patch(monkeypatch, row(days_ago=3))
    included, excluded = asm.thesis_reviews(object(), at=NOW, symbols=["ANT", "NVDA"])
    assert [d["projection_id"] for d in included] == ["tm-1"] and excluded == []
    snap = ResearchSnapshot(scope=ProjectionScope(kind="portfolio"), built_at="x", optional_detail=included)
    text = asm.thesis_block(snap, at=NOW)
    assert "复核点：是（Gemini 4 Argon 发布满 8 周）" in text and "R6（收入增长）成立" in text
    assert "加仓禁止：是（首份季报入库前）" in text and "附注" in text and "必须表态" not in text


def test_an_expired_run_is_left_out_named_and_not_a_gap(monkeypatch):
    patch(monkeypatch, row(days_ago=8.5))
    included, excluded = asm.thesis_reviews(object(), at=NOW, symbols=["ANT"])
    assert included == [] and excluded[0]["reason"].startswith("过期") and excluded[0]["category"] == "thesis_monitor"
    snap = ResearchSnapshot(scope=ProjectionScope(kind="portfolio"), built_at="x", optional_excluded=excluded)
    assert snap.gaps() == [] and "未纳入 entity:ANT tm-1：过期" in asm.thesis_block(snap, at=NOW)
    assert asm.material_block(snap) == ""            # never listed as a missing material review


def test_a_run_after_the_cycle_cutoff_is_not_read(monkeypatch):
    patch(monkeypatch, row(days_ago=-0.5))
    included, excluded = asm.thesis_reviews(object(), at=NOW, symbols=["ANT"])
    assert included == [] and excluded[0]["reason"] == "晚于本轮截止时间"


def test_only_exits_at_a_review_point_must_be_answered(monkeypatch):
    patch(monkeypatch, row(exit_holds=True))
    included, _ = asm.thesis_reviews(object(), at=NOW, symbols=["ANT"])
    assert asm.actionable_exits(included) == {"ANT": ["E1"]}
    snap = ResearchSnapshot(scope=ProjectionScope(kind="portfolio"), built_at="x", optional_detail=included)
    assert "必须表态**：ANT 的 E1" in asm.thesis_block(snap, at=NOW)
    patch(monkeypatch, row(exit_holds=True, review=False))
    included, _ = asm.thesis_reviews(object(), at=NOW, symbols=["ANT"])
    assert asm.actionable_exits(included) == {}


def test_monitored_symbols_come_from_the_thesis_configs():
    assert asm.thesis_symbols() == ["ANT"]


def test_frozen_cycles_keep_their_plan_hash():
    from ats.workflow.planning import _hash

    path = "config/workflow/decision_profiles.yaml"
    old = yaml.safe_load(subprocess.run(["git", "show", f"HEAD:{path}"], cwd=REPO_ROOT, capture_output=True,
                                        text=True, check=True).stdout)
    new = yaml.safe_load((REPO_ROOT / path).read_text())
    assert _hash(old["profiles"]["ai_hardware"]) == _hash(new["profiles"]["ai_hardware"])
    assert new["optional_categories"]["ai_hardware"]["thesis_monitor"] == "thesis_monitor"
