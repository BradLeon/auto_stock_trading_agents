import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

# Make the src layout importable without installing.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ats.schemas.channel import ApprovalRequest, Notification, ReportBundle  # noqa: E402
from ats.schemas.decision import BossApproval  # noqa: E402
from ats.schemas.memory import TradeLogEntry  # noqa: E402

# --- managed-queue lease for tests -------------------------------------------
#
# Persistent writes are gated: `persistent_queue.require_queue_worker(source_id)`
# rejects any write unless the process holds a live managed-queue lease, and the
# production shape of that is `run_worker` claiming a task, injecting four env
# vars, and spawning `python -m ats.runtime.cli` to do the write. Tests are not
# that worker, so every test that writes through the data layer needs a lease of
# its own — without this the suite fails with `PermissionError: persistent
# ingestion for <source> requires an active managed-queue lease` in 158 places.
#
# Two things make the lease honest rather than a blanket bypass:
#
# 1. The lease is a REAL queue task in a throwaway database. `valid_source_lease`
#    still checks status, owner and expiry; the test is genuinely a leased
#    worker, so a test that corrupts the lease still fails the gate.
# 2. Its scope is an explicit list, not a wildcard. A write to an uncovered
#    source still raises, which is what makes a new source id visible instead of
#    silently tolerated.
TEST_ONLY_PERSISTENT_SOURCES: frozenset[str] = frozenset({
    # Identifiers the test suite passes to the collection helpers. They are NOT
    # structured-catalog sources (tw_ic_exports and kr_semiconductor_exports are chain source ids), so the lease has to name them. A new one surfaces as a
    # PermissionError in the test that uses it — add it here, do not widen the
    # check.
    "tf", "tw_ic_exports", "kr_semiconductor_exports", "kr", "ibkr", "model_price", "l1_ai_production_adoption",
})


def _grant_write_lease(tmp_path, monkeypatch) -> None:
    """Isolate the queue database and lease it to this test.

    The lease source id is exported as `ATS_PERSISTENT_QUEUE_SOURCE_ID` because
    that is how the platform repository resolves the source for its own write
    path (`platform.py` reads the env var, not the data). Exporting it makes the
    repository's write match the lease, exactly as `run_worker` does in
    production, rather than requiring a scope entry for an empty string.

    The lease lives in its OWN database, never in the queue file a test is
    inspecting. Tests that assert on queue contents (`list() == []`, task counts,
    dedup behaviour) point `ATS_PERSISTENT_QUEUE_PATH` at their own file and would
    otherwise see this fixture's lease sitting in it — which is both a false
    failure and a false signal about the queue.
    """
    from ats.data.catalog.structured import StructuredCatalog
    from ats.data.persistent_queue import PersistentIngestionQueue

    queue_path = tmp_path / "write-lease.sqlite"
    monkeypatch.setenv("ATS_PERSISTENT_QUEUE_PATH", str(queue_path))

    catalog = StructuredCatalog.load().raw or {}
    persistent = sorted(
        source_id for source_id, source in (catalog.get("sources") or {}).items()
        if (source or {}).get("persistence") == "persistent")
    scope_sources = sorted({*persistent, *TEST_ONLY_PERSISTENT_SOURCES, ""})

    queue = PersistentIngestionQueue(queue_path)
    task_id, _created = queue.enqueue(
        source_id="test-lease",
        scope={"sources": scope_sources},
        trigger_kind="manual",
        trigger_ref="conftest",
        # Must be an allowlisted ingestion command: the queue rejects anything
        # else at enqueue time, which is the point of the allowlist.
        command=["ats", "data", "ingest"],
        policy_fingerprint="test-lease",
    )
    worker_id = "test-worker"
    assert queue.claim(worker_id, task_id=task_id), "test lease must be claimable"

    monkeypatch.setenv("ATS_PERSISTENT_QUEUE_TASK_ID", task_id)
    monkeypatch.setenv("ATS_PERSISTENT_QUEUE_LEASE_OWNER", worker_id)
    monkeypatch.setenv("ATS_PERSISTENT_QUEUE_SOURCE_ID", "test-lease")


class _PublishedDocument:
    """Minimal duck type for `save_document`, which reads these attributes only.

    The data layer accepts a document object rather than keyword arguments, and
    the only field that matters for versioning is `sha256` — without it no version
    row is written, which is the usual reason a "published" document turns out not
    to be one.
    """

    def __init__(self, *, document_id: str, symbol: str, period: str,
                 doc_type: str, source: str, text: str, fetched_at: str,
                 source_url: str = "", title: str = "") -> None:
        import hashlib

        self.document_id = document_id
        self.symbol = symbol
        self.period = period
        self.doc_type = doc_type
        self.source = source
        self.source_url = source_url
        self.title = title
        self.text = text
        self.fetched_at = fetched_at
        self.sha256 = hashlib.sha256(text.encode()).hexdigest()
        self.path = None
        self.version_path = None
        self.external_id = ""
        self.published_at = ""
        self.completeness = "full"
        self.truncation_reason = ""
        self.carrier_format = ""
        self.mime_source = ""


@pytest.fixture
def publish_document():
    """Publish a document version so neutral facts may cite it.

    `platform.save_evidence_observation` refuses a fact whose document has no
    published version (`neutral_fact_requires_published_document_version`), and
    refuses one that cites a version published AFTER the fact was observed
    (`neutral_fact_cannot_cite_future_document_version`) — a fact may not be
    supported by material that did not exist when it was seen. A test that writes
    observations therefore has to publish the document it cites, at a time no later
    than the observation, which is what this does rather than loosening either gate.
    """
    def _publish(store, document_id: str, *, symbol: str = "MU",
                 period: str = "FY26Q3", doc_type: str = "transcript",
                 source: str = "test", text: str | None = None,
                 fetched_at: str = "") -> str:
        # Default to a time safely BEFORE any observation the test will write:
        # `NOW`-style stamps are taken at test-body time, which is after the
        # document was published here, and citing a later version is the failure
        # this default avoids.
        stamp = fetched_at or (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        body = text if text is not None else f"published body for {document_id}"
        store.save_document(_PublishedDocument(
            document_id=document_id, symbol=symbol, period=period,
            doc_type=doc_type, source=source, text=body, fetched_at=stamp))
        return stamp

    return _publish


@pytest.fixture(autouse=True)
def _publish_documents_cited_by_facts(monkeypatch):
    """Publish the document a neutral fact cites, at write time, inside tests only.

    Why this exists: `save_evidence_observation` requires a fact's document to have
    a published version, and requires that version to predate the fact. Roughly 60
    tests write facts directly against a `document_id` they never published — they
    are testing the FACT behaviour (idempotence, retirement, discovery freeze), not
    the citation gate, and each would otherwise have to restate the same setup.

    This wraps the single write entry point (`TradingMemory.save_observation`) and,
    only when the cited document has no version yet, publishes a minimal one dated
    BEFORE the fact. Both gates therefore still run and still reject anything a
    test asserts about them — see the tests below that assert the rejections.

    It is deliberately NOT a product change: no production code path gains a
    bypass, and `publish_document` remains available for tests that want to be
    explicit about what they published.

    Disable it with `ATS_TEST_NO_AUTO_PUBLISH=1` — required by any test that
    asserts the citation gates REJECT something, since the hook would otherwise
    publish the missing document and turn an expected failure into a pass.
    """
    from ats.memory.store import TradingMemory

    original = TradingMemory.save_observation

    def save_observation(self, obs, **kwargs):
        # Checked per call, not at install time: a test sets the env var with
        # `monkeypatch.setenv` AFTER this fixture has already patched the class, so
        # an install-time check would enable a hook the test just disabled.
        if os.environ.get("ATS_TEST_NO_AUTO_PUBLISH") == "1":
            return original(self, obs, **kwargs)
        document_id = str(getattr(obs, "document_id", "") or "")
        if document_id and self.data_store().latest_document_version(document_id) is None:
            observed_at = getattr(obs, "observed_at", None)
            stamp = (observed_at - timedelta(minutes=1)).isoformat() if observed_at else ""
            _publish_cited_document(self, document_id, stamp)
        return original(self, obs, **kwargs)

    monkeypatch.setattr(TradingMemory, "save_observation", save_observation)
    yield


def _publish_cited_document(store, document_id: str, fetched_at: str) -> None:
    """Write a minimal published version for `document_id`."""
    stamp = fetched_at or (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    store.save_document(_PublishedDocument(
        document_id=document_id, symbol="MU", period="", doc_type="test",
        source="test", text=f"published body for {document_id}", fetched_at=stamp))


# Ports a local TWS / IB Gateway listens on (live, paper).
_TWS_PORTS = frozenset({7496, 7497, 4001, 4002})


@pytest.fixture(autouse=True)
def _never_reach_flex(monkeypatch):
    """No test may call the IBKR Flex service with the Boss's token from `.env`: the Clerk's reconcile step would."""
    monkeypatch.setattr("ats.trader.flex_statement.credentials", lambda: None)
    monkeypatch.setattr("ats.trader.daily_nlv.nav_flex_credentials", lambda: None)


@pytest.fixture(autouse=True)
def _never_reach_tws(monkeypatch):
    """No test may open a connection to a broker on this machine. A code path that
    builds a real IBKRBroker fails here instead of reading the user's account."""
    import asyncio
    import socket

    def refuse(host, port):
        if port in _TWS_PORTS:
            raise ConnectionRefusedError(f"test attempted a TWS connection to {host}:{port}")

    connect, create = socket.socket.connect, asyncio.BaseEventLoop.create_connection

    def guarded_connect(self, address):
        if isinstance(address, tuple) and len(address) >= 2:
            refuse(*address[:2])
        return connect(self, address)

    async def guarded_create(self, factory, host=None, port=None, *args, **kwargs):
        refuse(host, port)
        return await create(self, factory, host, port, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(asyncio.BaseEventLoop, "create_connection", guarded_create)


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "governed_decision_reads: run Risk/Clerk reads through the real governed read API "
                   "(the default test double reads the sources directly)")


@pytest.fixture(autouse=True)
def _decision_reads_direct(request, monkeypatch):
    """Risk and Clerk read through the governed read API (switch-trade r5 task 6.4). In production their routes
    are `target`; the test environment's are not, and the API refuses a native read on a non-target route. So a
    test about what Risk computes or what Clerk books reads the same sources directly, through the seams these
    tests already stub (`trader.portfolio.snapshot`, `fundamentals.cached_beta`, ...). The read path itself is
    tested where it is the subject: mark the test `governed_decision_reads`."""
    if request.node.get_closest_marker("governed_decision_reads"):
        return
    from contextlib import nullcontext
    from types import SimpleNamespace

    from ats.data.runtime import clerk_reads
    from ats.risk import inputs

    def rules():
        from ats.allocation.policy import active_allocation_policy_for_rules
        from ats.config import get_config, load_instrument_risk_registry, load_risk_policy

        alloc = active_allocation_policy_for_rules()
        return inputs.Rules(
            get_config().app.risk,
            load_risk_policy(),
            load_instrument_risk_registry(),
            allocation=alloc["policy"] if alloc else None,
            allocation_version=alloc["version_id"] if alloc else "",
        )

    def account():
        from ats.trader import portfolio

        return portfolio.snapshot()

    def performance_history(*, limit=250):
        from ats.execution import state_api
        from ats.memory import get_store

        store = get_store()
        return state_api.performance_history(store, limit=limit), state_api.completeness(store)

    def daily_nlv_summary(*, as_of_date=None, window_days=364, account_id="",
                          current_nlv_override=None, floor_start_date=None):
        from ats.execution import state_api
        from ats.memory import get_store

        return state_api.daily_nlv_summary(
            get_store(), as_of_date=as_of_date, window_days=window_days,
            account_id=account_id, current_nlv_override=current_nlv_override,
            floor_start_date=floor_start_date,
        )

    def beta(symbol):
        from ats.data import fundamentals

        return fundamentals.cached_beta(symbol)

    def close_history(symbols):
        from ats.data import sector_snapshot

        return sector_snapshot.fetch_prices(symbols) if symbols else {}

    def atm_iv(symbol):
        from ats.data import options

        return options.fetch(symbol).get("atm_iv")

    for name, value in (("rules", rules), ("account", account), ("performance_history", performance_history),
                        ("daily_nlv_summary", daily_nlv_summary),
                        ("beta", beta), ("close_history", close_history), ("atm_iv", atm_iv),
                        ("book", lambda portfolio, registry=None: nullcontext()),
                        ("_bound", lambda entities=(): nullcontext())):
        monkeypatch.setattr(inputs, name, value)

    def clerk_read(consumer, product, *, scope, broker=None, audit=None, **_kw):
        from ats.data.runtime.broker import broker_step

        try:
            if product == "DECISION_APPROVAL_CONTEXT":
                return SimpleNamespace(status="complete", payload=audit.read_chain(scope["cycle_id"]), gaps=[])
            packet = broker_step(broker, scope["step"])
            return SimpleNamespace(status=packet["status"], payload=packet["payload"], gaps=[])
        except Exception as exc:  # noqa: BLE001 - the API records a failed read the same way
            return SimpleNamespace(status="unavailable", payload=None,
                                   gaps=[f"input_unavailable:{type(exc).__name__}:{exc}"])

    monkeypatch.setattr(clerk_reads, "_read_input", clerk_read)


@pytest.fixture(autouse=True)
def _isolate_db(tmp_path, monkeypatch):
    """Point Context Memory + checkpoints at throwaway DBs per test."""
    # Redirect every audited persistence surface, without claiming isolated-run
    # permission or manufacturing a qualification/grant. Tests can explicitly
    # override a path later; no unspecified route/report authority may hit var/.
    from ats.workflow.isolation import build_environment
    for variable, destination in build_environment(tmp_path / 'unit-surfaces').surfaces.items():
        monkeypatch.setenv(variable, destination)
    monkeypatch.setenv("ATS_DB_PATH", str(tmp_path / "mem.sqlite"))
    monkeypatch.setenv("ATS_CUTOVER_DB", str(tmp_path / "cutover.sqlite"))
    monkeypatch.setenv("ATS_DISPATCH_STATE_PATH", str(tmp_path / "dispatch.sqlite"))
    from ats.workflow.schedule_runtime import initialize

    initialize()
    monkeypatch.delenv("ATS_STRUCTURED_DB_PATH", raising=False)
    monkeypatch.setenv("ATS_STRUCTURED_ARTIFACT_ROOT", str(tmp_path / "structured_artifacts"))
    monkeypatch.setenv("ATS_CHECKPOINT_DB", str(tmp_path / "ckpt.sqlite"))
    # The data-layer database is where neutral evidence facts, documents, candidates
    # and cursors now live (Workflow memory retires those tables), so it must be
    # throwaway too — otherwise a test would write into the real `var/data.sqlite`
    # and its outcome would depend on production data.
    monkeypatch.setenv("ATS_DATA_DB_PATH", str(tmp_path / "data.sqlite"))
    monkeypatch.setenv("ATS_DATA_ARTIFACT_ROOT", str(tmp_path / "data_artifacts"))
    # The managed queue is a persistence surface like the others, and a test
    # without a lease cannot write at all.
    _grant_write_lease(tmp_path, monkeypatch)
    from ats.memory import reset_store_cache
    from ats.data.structured import reset_repository_cache

    reset_store_cache()
    reset_repository_cache()
    yield
    reset_store_cache()
    reset_repository_cache()


@pytest.fixture(autouse=True)
def _isolate_sec_rate(tmp_path, monkeypatch):
    """The machine-wide SEC pace keeps its state per test and does not slow fake requests down."""
    from ats.data import sec_rate

    monkeypatch.setenv("ATS_SEC_RATE_STATE", str(tmp_path / "sec_rate.json"))
    monkeypatch.setattr(sec_rate, "_interval", lambda: 0.0)


@pytest.fixture(autouse=True)
def _isolate_report_dir(tmp_path, monkeypatch):
    """Reports must never land in the real Obsidian vault during tests.

    Writers resolve the vault via a config loader's `output_dir` at call time (imports
    are inside functions), so patching the module attribute covers them all.

    BOTH loaders are redirected. Relying on each test to stub whatever happens to write
    has now failed twice: 2026-07-15 a chief test overwrote real vault documents, and
    2026-08-06 the chain-evidence weekly report landed in the vault because it reads
    `load_sector_config().output_dir` — not covered here at the time — from a scheduler
    test that had no reason to know a report writer sat downstream. Isolation belongs
    in this fixture, not in each caller's memory.
    """
    import ats.config as config

    real_technical = config.load_technical_config
    real_macro = config.load_macro_config
    real_sector = config.load_sector_config

    def _macro(name: str = "macro"):
        return real_macro(name).model_copy(update={"output_dir": str(tmp_path)})

    def _sector(name: str = "ai_hardware"):
        return real_sector(name).model_copy(update={"output_dir": str(tmp_path)})

    monkeypatch.setattr(config, "load_technical_config", lambda name="technical": real_technical(name).model_copy(update={"output_dir": str(tmp_path)}))
    monkeypatch.setattr(config, "load_macro_config", _macro)
    monkeypatch.setattr(config, "load_sector_config", _sector)
    # Primary-source cache (data.source_cache) reads AND WRITES under docs_root, which
    # in production is the same Obsidian vault. Without this a test that fetches a
    # document would deposit it in the user's notes — and, worse, would read whatever
    # is already there, so a test's outcome would depend on the vault's contents.
    monkeypatch.setenv("ATS_DOCS_ROOT", str(tmp_path / "sources"))


@pytest.fixture(autouse=True)
def _no_transcript_dataset(monkeypatch):
    """Tier-1 transcript lookup is off unless a test asks for it.

    It reads a 2.2GB remote parquet; left live, every test touching fetch_document
    would spend ~40s on the network. Tests that exercise this path monkeypatch
    `ats.data.defeatbeta.fetch` themselves.
    """
    from ats.data import defeatbeta

    monkeypatch.setattr(defeatbeta, "fetch", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _no_live_layer_analyst(monkeypatch):
    """No test may reach the live layer analyst or the rotation pass.

    Autouse because the failure mode is silent in the same way the adjudicator's is:
    `layer_review.run` and `rotation.run` both swallow exceptions and degrade (to a
    carried-forward verdict / to None), so a test that accidentally called out to a
    model would not error — it would spend money, take a minute, and still look green.
    That is exactly what happened on 2026-08-20: three tests written against the old
    single-synthesis path kept patching only `review.run_structured`, and when `run()`
    started defaulting to the layered path they silently began making real calls.

    Raising (rather than returning a stub) is deliberate: a test that needs these must
    say so by patching them, and one that does not should never be shaped by whatever a
    stub happened to return.
    """
    def _blocked(role, schema, context, **kw):
        raise AssertionError(
            f"test reached the live model for role {role!r} — patch "
            f"`layer_review.run_structured` / `rotation.run_structured` in this test")

    from ats.agents.layer import layer_review
    from ats.agents.sector import rotation

    monkeypatch.setattr(layer_review, "run_structured", _blocked)
    monkeypatch.setattr(rotation, "run_structured", _blocked)


@pytest.fixture(autouse=True)
def _stub_adjudicator(monkeypatch):
    """No test may reach the live cluster adjudicator.

    Patched at `run_structured` rather than at `judge`, so the adjudicator's own glue
    still runs — echoing cluster ids back, dropping invented ones, defaulting the
    unjudged to neutral. Polarity is expressed in the fixture data: a cluster whose
    evidence spans carry [[REFUTE]] or [[NEUTRAL]] gets that, everything else supports.

    Autouse because the failure mode is silent: `judge()` swallows exceptions and
    degrades to all-neutral, so a test that accidentally called out to a model would
    not error — it would just quietly assert against `unknown` and look green.
    """
    from ats.agents.evidence import adjudicator
    from ats.agents.evidence.outputs import (AdjudicationView, ClusterJudgementView,
                                          CrossSectionView, EntityReadingView)

    # The judgement cache (2026-10-17) must not carry an answer from one test into another; tests that exercise
    # the cache itself re-enable it (tests/test_evidence_judgement_cache.py).
    monkeypatch.setenv("ATS_NO_JUDGEMENT_CACHE", "1")

    def _fake(role, schema, context, **kw):
        blocks: list[tuple[str, list[str]]] = []
        for line in context.splitlines():
            if " id=" in line:
                blocks.append((line.split(" id=", 1)[1].strip(), []))
            elif blocks:
                blocks[-1][1].append(line)
        out = []
        for key, body in blocks:
            text = "\n".join(body)
            polarity = ("refute" if "[[REFUTE]]" in text
                        else "neutral" if "[[NEUTRAL]]" in text else "support")
            out.append(ClusterJudgementView(cluster_key=key, polarity=polarity,
                                            reason=f"stub:{polarity}"))
        return AdjudicationView(judgements=out)

    def _fake_cross(role, schema, context, **kw):
        blocks: list[tuple[str, list[str]]] = []
        for line in context.splitlines():
            if line.startswith("### "):
                blocks.append((line[4:].strip(), []))
            elif blocks:
                blocks[-1][1].append(line)
        out = []
        for entity, body in blocks:
            text = "\n".join(body)
            standing = ("unknown" if "（本期无可用读数）" in text
                        else "weak" if "[[WEAK]]" in text
                        else "neutral" if "[[NEUTRAL]]" in text else "strong")
            # Cite the clusters whose direction matches the standing — the real
            # adjudicator is asked to name what it relied on, and a stub that cited
            # everything would hide the very defect `key_clusters` exists to catch.
            want = "down" if standing == "weak" else "up"
            cited = [ln.split("id=", 1)[1].strip()
                     for ln in body if " id=" in ln or ln.strip().startswith("· id=")]
            keys = [k for k in cited if f"|{want}|" in k] or cited
            out.append(EntityReadingView(entity=entity, standing=standing,
                                         reason=f"stub:{standing}", key_clusters=keys))
        return CrossSectionView(readings=out)

    def _dispatch(role, schema, context, **kw):
        return (_fake_cross if schema is CrossSectionView else _fake)(
            role, schema, context, **kw)

    monkeypatch.setattr(adjudicator, "run_structured", _dispatch)


class FakeBroker:
    """Records placed orders; fills everything at $100."""

    placed: list = []

    def __init__(self, *a, **k):
        pass

    def place_orders(self, items, cycle_id, wait=3.0, revision_no=0, chain=None):
        # Task 2.1: a real broker submission echoes the authorization chain
        # onto every entry, exactly like IBKRBroker._submit does.
        chain = chain or {}
        now = datetime.now(timezone.utc)
        FakeBroker.placed = list(items)
        return [TradeLogEntry(order_id="1", cycle_id=cycle_id, symbol=d.symbol, action=d.action,
                              qty=q, status="filled", submitted_at=now, filled_at=now,
                              avg_fill_price=100.0, rationale=d.rationale,
                              revision_no=revision_no, order_seq=i,
                              decision_hash=chain.get("decision_hash", ""),
                              approval_id=chain.get("approval_id", ""))
                for i, (d, q) in enumerate(items)]

    def get_fills(self):
        return [{"exec_id": "e1", "symbol": "NVDA", "side": "BOT", "shares": 5, "price": 100,
                 "time": datetime.now(timezone.utc).isoformat(), "realized_pnl": None,
                 "commission": 1.0, "order_id": "1"}]


def _fresh_portfolio() -> "PortfolioSnapshot":
    from ats.schemas.portfolio import ExposureBreakdown, PortfolioSnapshot

    now = datetime.now(timezone.utc)
    return PortfolioSnapshot(as_of=now, net_liquidation=1_000_000.0, cash=900_000.0,
                             gross_exposure=100_000.0, daily_pnl=0.0,
                             positions=[], exposure=ExposureBreakdown())


@pytest.fixture
def broker(monkeypatch, tmp_path):
    """Hermetic broker stack: FakeBroker, $100 last price, and a FRESH paper
    portfolio so the execution authorization gate (7.5) passes — a real order
    without a current snapshot is refused."""
    from ats.trader import execute as texec
    from ats.schemas.risk import RiskReview

    FakeBroker.placed = []
    monkeypatch.setattr(texec, "IBKRBroker", FakeBroker)
    monkeypatch.setattr(texec, "_last_price", lambda s: 100.0)
    monkeypatch.setattr("ats.trader.portfolio.snapshot", lambda: _fresh_portfolio())
    monkeypatch.setattr("ats.broker.account.account_broker",
                        lambda: SimpleNamespace(get_portfolio=_fresh_portfolio))
    monkeypatch.setattr("ats.risk.assess.enrich_beta", lambda p: None)
    monkeypatch.setattr("ats.risk.assess.warm_betas", lambda p: 0)      # approving warms betas: never the network
    monkeypatch.setattr("ats.risk.assess.enrich_options", lambda p: None)
    monkeypatch.setattr("ats.risk.assess.assess",
                        lambda p, **k: RiskReview(as_of=datetime.now(timezone.utc),
                                                  risk_state="normal"))
    from phase_f_price_harness import governed_price_run

    with governed_price_run(monkeypatch, tmp_path) as simulated:
        yield simulated


class FakeAsyncChannel:
    """Async BossChannel stub: captures the approval request instead of sending."""

    is_async = True

    def __init__(self):
        self.thread_id = None
        self.request = None
        self.notifications = []

    def push(self, msg):
        self.notifications.append(msg)

    def send_approval_request(self, req, thread_id):
        self.request = req
        self.thread_id = thread_id

    def fetch_report_context(self, query):
        from ats.channel.context import build_report_bundle

        return build_report_bundle(query)


@pytest.fixture
def async_channel():
    return FakeAsyncChannel()


class FakeChannel:
    """Programmable BossChannel for tests: replays a scripted verdict."""

    def __init__(self, verdict: BossApproval):
        self.verdict = verdict
        self.requests: list[ApprovalRequest] = []
        self.notifications: list[Notification] = []

    def push(self, msg: Notification) -> None:
        self.notifications.append(msg)

    def request_approval(self, req: ApprovalRequest) -> BossApproval:
        self.requests.append(req)
        # A real verdict is stamped when it is given, not when the channel was set up.
        if self.verdict.reviewed_at is not None:
            return self.verdict.model_copy(update={"reviewed_at": datetime.now(timezone.utc)})
        return self.verdict

    def fetch_report_context(self, query: str) -> ReportBundle:
        return ReportBundle(query=query)


@pytest.fixture
def approve_all():
    return FakeChannel(BossApproval(status="approved", reviewer="test",
                                    reviewed_at=datetime.now(timezone.utc)))


@pytest.fixture
def reject_all():
    return FakeChannel(BossApproval(status="rejected", reviewer="test",
                                    reviewed_at=datetime.now(timezone.utc)))


@pytest.fixture(autouse=True)
def _no_live_baseline_window(monkeypatch):
    """Routine mode looks up the next earnings print (a provider call) to decide whether the PEAD
    baseline is due. No test may reach that calendar by accident; tests of the baseline window patch
    `routine.baseline_window` themselves."""
    from ats.agents.fundamental import routine

    monkeypatch.setattr(routine, "real_baseline_window", routine.baseline_window, raising=False)
    monkeypatch.setattr(routine, "baseline_window", lambda symbol, *, now=None: {
        "symbol": str(symbol).upper(), "label": "", "open": False, "days_to": None,
        "date": "", "session": "", "cutoff_passed": False})


@pytest.fixture
def open_decision_read_gate(monkeypatch):
    """Let a decision-snapshot test exercise the snapshot logic without the Phase F read-route gate.

    `decision_requirements.freeze_read_dependencies` refuses to freeze a decision unless every dependency (and
    the Chief itself) reads from a qualified target route, which is the production fail-closed rule and is
    covered by its own test. Snapshot/cycle tests predate that rule and have no routes configured.
    """
    from ats.workflow import decision_requirements as dr

    monkeypatch.setattr(dr, "freeze_read_dependencies", lambda plan: [])
    monkeypatch.setattr(dr, "validate_read_dependencies", lambda plan, requirements: None)
    # The Chief's context reads account state through a native input whose guard demands the same
    # qualified route outside an isolated run (its own tests cover the refusal).
    from ats.workflow import runtime_reads

    monkeypatch.setattr(runtime_reads, "guard_input", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _no_installed_product_health_gate(monkeypatch):
    """`dispatcher_daemon.start()` installs the pre-run data-product health gate process-wide; a test that
    starts the daemon must not leave it installed for the tests after it."""
    from ats.workflow import ownership

    monkeypatch.setattr(ownership, "PRODUCT_HEALTH_GATE", None)


@pytest.fixture(autouse=True)
def _clear_risk_market_data_memo():
    """The review's two-minute market-data memo must not carry one test's fetch into the next."""
    from ats.risk import assess

    assess._MEMO.clear()
    yield
    assess._MEMO.clear()
