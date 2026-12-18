"""Index-inclusion notices: entered by hand, shown to the Chief and the risk report, never routed or ruled on
(l1-model-layer-coverage 1.1, 1.2)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from ats.data.products.calendar import ScheduleCalendarProduct
from ats.data.stores.schedule_calendar import ScheduleCalendarStore
from ats.workflow import ownership
from ats.workflow.routing import RouteError, resolve_event_route

URL = "https://www.nasdaq.com/articles/anthropic-set-join-nasdaq-100"
EVENT_ID = "index_inclusion:ANT:NDX"
DEC_7 = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
REGISTERED = datetime(2026, 12, 3, 20, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    return ScheduleCalendarStore(tmp_path / "calendar.sqlite")


def _register(store, **changes):
    given = {"index": "ndx", "announced_on": "2026-12-03", "rebalance_date": "2026-12-18",
             "effective_date": "2026-12-21", "source_url": URL, "actor": "operator",
             "reason": "Nasdaq fast entry announcement", "at": REGISTERED, **changes}
    return store.register_index_inclusion("ant", **given)


def test_registration_publishes_the_three_dates_with_source_and_audit(store):
    event = _register(store)

    assert event["event_id"] == EVENT_ID and event["event_type"] == "index_inclusion"
    assert event["status"] == "planned" and event["event_date"] == "2026-12-18"
    meta = event["payload"]["metadata"]
    assert (meta["announced_on"], meta["rebalance_date"], meta["effective_date"]) == \
        ("2026-12-03", "2026-12-18", "2026-12-21")
    assert meta["source_url"] == URL and meta["index"] == "NDX" and meta["entity"] == "ANT"
    override = event["overrides"][0]
    assert override["actor"] == "operator" and override["evidence"] == {"source_url": URL}
    with pytest.raises(ValueError, match="already exists"):
        _register(store)


@pytest.mark.parametrize("changes, message", [
    ({"source_url": ""}, "source URL"),
    ({"actor": " "}, "actor"),
    ({"effective_date": "2026-12-18"}, "announce <= rebalance < effective"),
    ({"rebalance_date": "12/18/2026"}, "YYYY-MM-DD"),
])
def test_registration_refuses_missing_audit_or_disordered_dates(store, changes, message):
    with pytest.raises(ValueError, match=message):
        _register(store, **changes)


def test_the_event_wakes_no_workflow(store):
    event = _register(store)

    for attempt in ({**event, "event_subtype": "plan"}, {**event, "event_subtype": "release", "status": "released"}):
        with pytest.raises(RouteError):
            resolve_event_route(attempt, materials=[])
    for day in (DEC_7, datetime(2026, 12, 18, 21, tzinfo=timezone.utc)):
        assert ownership.dispatch_planned_calendar_events(calendar_store=store, now=day) == []
        assert ownership.record_due_calendar_material_waits(calendar_store=store, now=day) == []
    assert ownership.reconcile_calendar_trigger_versions(calendar_store=store) == []


def test_notices_show_inside_14_days_and_stop_after_the_effective_date(store):
    _register(store)
    product = ScheduleCalendarProduct(store)

    def shown(day):
        return [n["event_id"] for n in product.index_inclusion_notices(as_of=day)]

    assert shown(datetime(2026, 12, 3, 21, tzinfo=timezone.utc)) == []            # rebalance 15 days out
    assert shown(datetime(2026, 12, 4, 15, tzinfo=timezone.utc)) == [EVENT_ID]    # 14 days out
    assert shown(DEC_7) == [EVENT_ID]
    assert shown(datetime(2026, 12, 20, 12, tzinfo=timezone.utc)) == [EVENT_ID]   # rebalance passed, effective ahead
    assert shown(datetime(2026, 12, 22, 12, tzinfo=timezone.utc)) == []


def test_withdrawn_registration_is_kept_but_no_longer_shown(store):
    _register(store)
    store.withdraw_override(EVENT_ID, actor="operator", reason="Nasdaq withdrew the inclusion",
                            evidence={"source_url": URL}, at=datetime(2026, 12, 5, tzinfo=timezone.utc))

    assert ScheduleCalendarProduct(store).index_inclusion_notices(as_of=DEC_7) == []
    history = store.latest_events(include_cancelled=True)
    withdrawn = next(e for e in history if e["event_id"] == EVENT_ID)
    assert withdrawn["status"] == "cancelled"
    assert [o["action"] for o in withdrawn["overrides"]] == ["withdraw"]
    _register(store, at=datetime(2026, 12, 6, tzinfo=timezone.utc))   # a cancelled one can be entered again
    assert ScheduleCalendarProduct(store).index_inclusion_notices(as_of=DEC_7)


def test_chief_context_and_risk_report_list_the_notice(store, monkeypatch):
    from ats.agents.chief import assemble
    from ats.agents.risk_officer import daily

    _register(store)
    product = ScheduleCalendarProduct(store)
    block = assemble.calendar_notice_block(DEC_7, product=product)
    assert block.startswith("- ANT 纳入 NDX") and "2026-12-18 收盘" in block and "2026-12-21 开盘前" in block
    assert "只显示，不设交易规则" in block
    assert assemble.calendar_notice_block(datetime(2026, 12, 23, tzinfo=timezone.utc), product=product) == ""

    monkeypatch.setattr("ats.data.products.calendar.ScheduleCalendarStore", lambda *a, **k: store)
    lines = daily.calendar_notices(DEC_7)
    assert len(lines) == 1 and "ANT 纳入 NDX" in lines[0]


def test_risk_rules_do_not_read_index_inclusions():
    """The order gate and the assessment take no calendar input: an inclusion can never reject an order."""
    import inspect

    from ats.risk import assess, checks

    for module in (assess, checks):
        source = inspect.getsource(module)
        assert "index_inclusion" not in source and "ScheduleCalendar" not in source


def test_events_cli_registers_an_index_inclusion(store, monkeypatch, capsys):
    from ats.runtime import cli

    monkeypatch.setattr("ats.data.stores.schedule_calendar.platform_data_db_path", lambda: store.path)
    assert cli.main(["events", "register-index", "--entity", "ANT", "--index", "NDX", "--announced", "2026-12-03",
                     "--rebalance", "2026-12-18", "--effective", "2026-12-21", "--source-url", URL,
                     "--actor", "operator", "--reason", "Nasdaq fast entry"]) == 0
    assert [e["event_id"] for e in store.latest_events()] == [EVENT_ID]
    with pytest.raises(SystemExit):
        cli.main(["events", "register-index", "--entity", "ANT", "--index", "NDX", "--announced", "2026-12-03",
                  "--rebalance", "2026-12-18", "--effective", "2026-12-21", "--actor", "operator",
                  "--reason", "no source"])
    capsys.readouterr()
