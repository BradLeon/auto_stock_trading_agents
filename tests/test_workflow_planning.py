import pytest

from ats.agent.task_projection import ProjectionScope
from ats.config import load_pead_global
from ats.workflow.planning import (build_plan, task_config_hashes, task_registry,
                                   validate_task_registry)
from ats.workflow.run_contracts import (ContractError, TaskRegistry, TriggerContext,
                                        WorkflowTaskSpec)


def _scheduled():
    return TriggerContext(kind="schedule", schedule_id="weekly",
                          scheduled_for="2026-09-24T00:00:00+00:00")


def test_task_registry_has_only_the_two_declared_cross_analyst_edges():
    registry = task_registry()
    assert registry.dependencies_for("sector-review") == ("layer-review",)
    assert registry.dependencies_for("fundamental-routine") == ("information-brief",)
    assert registry.dependencies_for("fundamental-event") == ("information-brief",)

    mutated = [spec.model_copy(update={"depends_on": ("macro-review",)})
               if spec.task_id == "sector-review" else spec
               for spec in (registry.spec(task_id) for task_id in registry.task_ids())]
    with pytest.raises(ContractError, match="cross-analyst"):
        validate_task_registry(TaskRegistry(mutated))


def test_registry_rejects_duplicate_unknown_dependency_and_cycles():
    with pytest.raises(ContractError, match="duplicate"):
        TaskRegistry([WorkflowTaskSpec(task_id="x"), WorkflowTaskSpec(task_id="x")])
    with pytest.raises(Exception, match="unregistered"):
        TaskRegistry([WorkflowTaskSpec(task_id="x", depends_on=("missing",))]).validate()
    cyclic = TaskRegistry([
        WorkflowTaskSpec(task_id="a", depends_on=("b",)),
        WorkflowTaskSpec(task_id="b", depends_on=("a",)),
    ])
    with pytest.raises(ContractError, match="cycle"):
        cyclic.validate()


def test_ai_hardware_decision_plan_fans_out_and_pins_exact_dependency_instances():
    plan = build_plan(
        requested_tasks=("sector-review", "fundamental-routine", "macro-review",
                         "technical-review"),
        scope=ProjectionScope(kind="sector", id="ai_hardware"), trigger=_scheduled(),
        as_of="2026-09-24T00:00:00+00:00", run_id="r1",
        profile_id="ai_hardware", enter_decision_cycle=True)
    by_task = {}
    for task in plan.tasks:
        by_task.setdefault(task.task_id, []).append(task)
    assert len(by_task["layer-review"]) == 8
    # One instance per configured target, compared by name: the list is operational config and grows (11 -> 19).
    targets = load_pead_global()["targets"]
    for task_id in ("information-brief", "fundamental-routine"):
        assert sorted(item.scope.id for item in by_task[task_id]) == sorted(targets)
    assert len(by_task["sector-review"][0].dependencies) == 8
    info_keys = {item.instance_key for item in by_task["information-brief"]}
    for fundamental in by_task["fundamental-routine"]:
        assert fundamental.dependencies[0] in info_keys
        info = next(item for item in by_task["information-brief"]
                    if item.instance_key == fundamental.dependencies[0])
        assert info.scope.key == fundamental.scope.key
    assert plan.profile_version == "1"
    assert plan.source_config_hashes["config/sectors/ai_hardware.yaml"]


@pytest.mark.parametrize("task_inputs", [
    {"layer-review": {"sector": "ai_hardware"}},
    {"by_scope": {"layer:L1_app": {"layer-review": {"sector": "ai_hardware"}}}},
])
def test_a_single_layer_plan_records_the_same_config_lineage_as_the_sector_plan(task_inputs):
    common = {"trigger": _scheduled(), "as_of": "2026-09-24T00:00:00+00:00", "run_id": "r1"}
    layer = ProjectionScope(kind="layer", id="L1_app")
    sector = build_plan(requested_tasks=("sector-review",),
                        scope=ProjectionScope(kind="sector", id="ai_hardware"), **common)
    single = build_plan(requested_tasks=("layer-review",), scope=layer, task_inputs=task_inputs, **common)
    expected = task_config_hashes(sector, "layer-review", layer)
    assert "config/sectors/ai_hardware.yaml" in expected
    assert task_config_hashes(single, "layer-review", layer) == expected


def test_partial_analysis_cannot_enter_decision_cycle():
    with pytest.raises(ContractError, match="missing categories"):
        build_plan(requested_tasks=("macro-review",),
                   scope=ProjectionScope(kind="sector", id="ai_hardware"),
                   trigger=_scheduled(), as_of="2026-09-24T00:00:00+00:00",
                   run_id="r1", profile_id="ai_hardware", enter_decision_cycle=True)


def test_config_changes_do_not_mutate_an_already_built_plan(tmp_path):
    config = tmp_path / "config"
    (config / "workflow").mkdir(parents=True)
    (config / "sectors").mkdir()
    (config / "workflow" / "decision_profiles.yaml").write_text(
        "schema_version: 1\nprofiles: {}\n", encoding="utf-8")
    sector_path = config / "sectors" / "custom.yaml"
    sector_path.write_text("name: custom\nlayers:\n  - key: layer_a\n", encoding="utf-8")
    (config / "risk.yaml").write_text("sector_layer_caps: {}\n", encoding="utf-8")

    first = build_plan(requested_tasks=("sector-review",),
                       scope=ProjectionScope(kind="sector", id="custom"),
                       trigger=_scheduled(), as_of="2026-09-24T00:00:00+00:00",
                       run_id="r1", config_dir=config)
    sector_path.write_text("name: custom\nlayers:\n  - key: layer_a\n  - key: layer_b\n",
                           encoding="utf-8")
    second = build_plan(requested_tasks=("sector-review",),
                        scope=ProjectionScope(kind="sector", id="custom"),
                        trigger=_scheduled(), as_of="2026-09-24T00:00:00+00:00",
                        run_id="r1", config_dir=config)
    assert first.plan_hash != second.plan_hash
    assert len([t for t in first.tasks if t.task_id == "layer-review"]) == 1
    assert len([t for t in second.tasks if t.task_id == "layer-review"]) == 2


def test_the_pead_roster_is_not_part_of_the_config_lineage_hash(tmp_path):
    import yaml

    from ats.workflow.planning import _file_hash

    path = tmp_path / "pead.yaml"
    path.write_text(yaml.safe_dump({"targets": ["A"], "observe": ["B"], "monitor": {"enabled": True}}))
    before = _file_hash(path)
    path.write_text(yaml.safe_dump({"targets": ["A", "C"], "observe": [], "monitor": {"enabled": True}}))
    assert _file_hash(path) == before                                     # roster edits do not move it
    path.write_text(yaml.safe_dump({"targets": ["A"], "observe": ["B"], "monitor": {"enabled": False}}))
    assert _file_hash(path) != before                                     # any other setting does
    card = tmp_path / "pead" / "A.yaml"
    card.parent.mkdir()
    card.write_text("targets: [A]\n")
    assert _file_hash(card) != _file_hash(path) and len(_file_hash(card)) == 64   # a per-ticker card keeps the raw hash
    card.write_text("targets: [A, B]\n")
    assert _file_hash(card) == __import__("hashlib").sha256(card.read_bytes()).hexdigest()
