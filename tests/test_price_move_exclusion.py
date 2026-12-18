"""Share-price-move sentences are not claim evidence (l1-model-layer-coverage 8.1, D9)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from ats.data.stores.unstructured.price_moves import is_price_move_only
from ats.memory import get_store
from ats.schemas.chain import Observation

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("span,kind", [
    ("Anthropic soared nearly 16% Monday.", "market"),
    ("ANT stock surged 10.8% to 91.76, up 3.2% for the week.", "market"),
    ("Nvidia's shares tumbled 8.1% in after-market trading.", "media"),
    ("The stock remains up more than 200% so far this year", "market"),
    ("Micron stock has lost more than 30% since its red-hot run to a record high of $1,255", "market"),
    ("Lumentum currently has a market capitalization of approximately US$83 billion", "reported_actual"),
])
def test_pure_price_sentences_are_excluded(span, kind):
    assert is_price_move_only(span, kind)


@pytest.mark.parametrize("span,kind,concept", [
    ("Anthropic shares rose after it disclosed $13.8 billion of remaining performance obligations",
     "market", ""),
    ("Shares fell after the company cut its revenue guidance for the quarter", "media", ""),
    ("GAAP and non-GAAP operating expenses were up 9% and 7% sequentially", "reported_actual", ""),
    ("Spot prices of 512Gb TLC wafers rose by 4.97% this week", "market", ""),
    ("NVIDIA's B300 rental rates has also climbed more than 60% since their introduction", "media", ""),
    # A row already filed under a claim dimension keeps its trimmed operating number.
    ("has risen by 0.84% to US$46.357 this week (October 20)", "market", "hbm_pricing"),
    # Generic "X rose N%" inside a reported fact is an operating number.
    ("Our negotiations pipeline was up 60% year to date", "reported_actual", ""),
    ("Token volume on the platform rose 33% in four weeks", "reported_actual", ""),
])
def test_sentences_with_operating_facts_are_kept(span, kind, concept):
    assert not is_price_move_only(span, kind, concept)


def _obs(span, *, metric="move", entity="ANTHROPIC", kind="market"):
    return Observation(document_id=f"DOWJONES:{metric}", entity=entity, source_entity="DOWJONES",
                       metric=metric, concept="", period="2026-12", observation_type=kind,
                       stance="regulator", direction="up", evidence_span=span, observed_at=NOW)


def test_write_side_refuses_and_records_the_exclusion():
    store = get_store()
    assert store.save_observation(_obs("Anthropic soared nearly 16% Monday.")) is False
    kept = _obs("Anthropic shares rose after it disclosed $13.8 billion of remaining "
                "performance obligations", metric="rpo")
    assert store.save_observation(kept) is True

    rows = store.observations(entity="ANTHROPIC", include_excluded=True)
    assert [r["metric"] for r in rows] == ["rpo"]
    data = store.data_store()
    logged = data.conn.execute(
        "SELECT entity, reason, evidence_span FROM data_evidence_exclusions").fetchall()
    assert [tuple(r) for r in logged] == [
        ("ANTHROPIC", "price_move_only/v1", "Anthropic soared nearly 16% Monday.")]


def test_read_side_hides_rows_stored_before_the_rule():
    store = get_store()
    store.save_observation(_obs("Anthropic disclosed $13.8 billion of remaining performance "
                                "obligations", metric="rpo"))
    data = store.data_store()
    # A legacy row written before the rule existed: same columns, bypassing the writer.
    data.conn.execute(
        "INSERT INTO data_evidence_observations (id,document_id,source_url,entity,source_entity,"
        "metric,concept,period,observation_type,stance,direction,value,unit,evidence_span,"
        "observed_at,discovery_evidence,extraction_confidence) VALUES "
        "('legacy','DOWJONES:x','','ANTHROPIC','DOWJONES','move','','2026-12','market',"
        "'regulator','up',NULL,'','Anthropic soared nearly 16% Monday.',?,0,1.0)",
        (NOW.isoformat(),))
    data.conn.commit()

    assert [r["id"] for r in store.observations(entity="ANTHROPIC")
            if r["id"] == "legacy"] == []
    assert "legacy" in {r["id"] for r in store.observations(entity="ANTHROPIC",
                                                            include_excluded=True)}
    assert "legacy" not in {r["id"] for r in store.unmapped_observations()}
