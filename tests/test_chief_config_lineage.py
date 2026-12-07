"""chief-daily 11-27: a newer projection built from other configuration must not abort the whole cycle.

On 11-25 a Layer review ran while the sector config carried an uncommitted edit. After the edit was removed the
Sector review rejected that projection and reused the older one, but the Chief read the newest by time and stopped
at `fixed input/vintage lineage differs`. The Chief now reads the newest projection built from the configuration
its plan freezes; the lineage check itself is unchanged.
"""

from __future__ import annotations

import pytest

from ats.agent.task_projection import ProjectionScope, build_envelope
from ats.agents.chief.assemble import _envelope_from_row
from ats.graph.chief import assemble_context
from ats.workflow.read_scope import ReadUnavailable
from test_fundamental_per_target import NOW, TARGETS, _publish, _routine, _state, universe  # noqa: F401

pytestmark = pytest.mark.usefixtures("open_decision_read_gate")


def _layer(store, key="L1_app"):
    row = store.task_projection_envelopes(agent_role="layer_analysis", scope_kind="layer", scope_id=key, limit=1)[0]
    return _envelope_from_row(row, ProjectionScope(kind="layer", id=key))


def _publish_from_other_config(store, current):
    """A newer Layer projection whose sector config digest is not the current one."""
    refs = [ref.split("@")[0] + "@edited-and-reverted" if ref.startswith("config:config/sectors/") else ref
            for ref in current.input_refs]
    assert refs != current.input_refs, "the harness records no sector config lineage"
    other = build_envelope(role=current.agent_role, payload=current.payload, scope=current.scope,
                           as_of=NOW.isoformat(timespec="seconds"), valid_until=current.valid_until,
                           input_refs=refs, data_vintage_refs=current.data_vintage_refs)
    store.save_task_projection_envelope(other)
    assert _layer(store).projection_id == other.projection_id        # it is the newest by time
    return other


def test_a_newer_projection_from_other_config_is_passed_over(universe):
    tmp_path, store = universe
    _publish(tmp_path, store, [_routine(sym) for sym in TARGETS], _state())
    current = _layer(store)
    other = _publish_from_other_config(store, current)

    out = assemble_context(_state())

    assert not out.get("gap_report"), out.get("gap_report")
    selected = {item["projection_id"] for item in out["research_snapshot"]["items"]}
    manifest = {ref["projection_id"] for ref in out["research_snapshot"]["requirements"]["manifest"]}
    assert current.projection_id in manifest and other.projection_id not in manifest | selected


def test_without_any_projection_from_the_current_config_the_lineage_check_still_refuses(universe):
    tmp_path, store = universe
    _publish(tmp_path, store, [_routine(sym) for sym in TARGETS], _state())
    current = _layer(store)
    _publish_from_other_config(store, current)
    store.conn.execute("UPDATE task_projection_envelopes SET status='superseded' WHERE projection_id=?",
                       (current.projection_id,))
    store.conn.commit()

    with pytest.raises(ReadUnavailable, match="fixed input/vintage lineage differs: .*layer-review.*L1_app"):
        assemble_context(_state())
