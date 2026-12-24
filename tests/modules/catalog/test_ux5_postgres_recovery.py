"""UC-02 through M05's registered routes on real migrations + proposals. No environment DSNs."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from hashlib import sha256
import hmac
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
from time import monotonic, time
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.types import Principal
from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.catalog.domain import CatalogAuditEvent, canonical_hash, new_id, utc_now
from modules.catalog.postgres_repository import PostgresCatalogRepository
from modules.catalog.repository import CatalogStore
from modules.decision.composition import DecisionHost
from modules.decision.intake import DecisionIntake
from modules.decision.postgres_repository import PostgresDecisionRepository
from modules.pantheon_intake import plugin
from modules.pantheon_intake.domain import ActorContext, DomainError
from modules.pantheon_intake.ports import FakeWebhookSignatureVerifier
from modules.pantheon_intake.postgres_repository import PostgresPantheonRepository
from qa.test_ux_v4_catalog import catalog_snapshot

DB = Path(__file__).resolve().parents[3] / "database"
PROPOSALS = [
    DB / "proposals/M05/002_portfolio_catalog.sql",
    DB / "proposals/ux-v5/catalog/catalog-persistence.sql",
    # The other two M05 stores, so the unmodified plugin registers in production mode.
    DB / "proposals/M05/001_pantheon_intake.sql",
    DB / "proposals/ux-v5/decision/pantheon-intake-persistence.sql",
    DB / "proposals/ux-v5/decision/persistence.sql",
]
TENANT, OTHER = (str(UUID(int=0x900 + i)) for i in (1, 2))
PRODUCT, RESEARCH, COMPLIANCE, MEMBER = (str(UUID(int=0x910 + i)) for i in range(4))
# The identity resolve_pantheon_adapter_context mints for this integration key.
ADAPTER = str(uuid5(NAMESPACE_URL, f"longhao:pantheon-adapter:{plugin.SYNTHETIC_PANTHEON_KEY_ID}"))
RETENTION = timedelta(days=7)
TAIPEI_TIME = "2026-12-11T17:00:00+08:00"  # the same instant as catalog_snapshot()'s 09:00Z
STEPS = [
    (PRODUCT, "product_operator", "product_verified", "pending_research"),
    (RESEARCH, "research_supervisor", "research_verified", "pending_compliance"),
    (COMPLIANCE, "compliance_reviewer", "compliance_approved", "approved"),
    (COMPLIANCE, "compliance_supervisor", "pause", "paused"),
]
WRONG_ROLE = (PRODUCT, "product_operator", "compliance_approved", None)
FORBIDDEN = ("ForbiddenError", 403, "forbidden", None)
UNAVAILABLE = ("DependencyUnavailableError", 503, "catalog_persistence_unavailable", None)


# ---- disposable cluster ----------------------------------------------------


@contextmanager
def _cluster():
    # Same isolated fixture mode as tests/modules/decision/test_ux5_postgres_recovery.py.
    with TemporaryDirectory(prefix="uc02-") as root:
        try:
            import pgserver
        except ImportError:
            bins = [p.parent for p in Path("/usr/lib/postgresql").glob("*/bin/initdb")
                    if int(p.parents[1].name) >= 16]
            if not bins or os.geteuid() == 0:
                # A skip in the hosted job would look like a pass.
                assert os.environ.get("GITHUB_ACTIONS") != "true", "hosted verification requires PostgreSQL 16+"
                pytest.skip("requires a disposable PostgreSQL 16+ binary or the pgserver package")
            pg_bin = sorted(bins)[-1]
            data = Path(root) / "data"
            subprocess.run([pg_bin / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8"], check=True)
            ctl = [pg_bin / "pg_ctl", "-D", data, "-w"]
            subprocess.run([*ctl, "-o", f"-h '' -k {root}", "-l", str(data / "log"), "start"], check=True)
            try:
                yield make_conninfo(host=root, user="postgres", dbname="postgres")
            finally:
                subprocess.run([*ctl, "-m", "fast", "stop"], check=True)
        else:
            with pgserver.get_server(str(Path(root) / "data"), cleanup_mode="delete") as server:
                yield server.get_uri()


def _register(db, tenant, actor, kind):
    db.execute(
        "INSERT INTO core.actor(tenant_id, id, subject_ref, actor_type, display_label) "
        "VALUES (%s, %s, %s, %s, 'synthetic')", (tenant, actor, actor, kind),
    )


@pytest.fixture(scope="module")
def cluster(request):
    used = []
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            version = db.info.server_version
            assert version >= 160000
            for path in [*sorted((DB / "migrations").glob("*.sql")), *PROPOSALS]:
                db.execute(path.read_text())
            db.execute("CREATE ROLE fixture_m05 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m05")
            db.execute("CREATE ROLE wrong_module LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10")
            for tenant in (TENANT, OTHER):
                db.execute("INSERT INTO core.tenant(id, code) VALUES (%s, %s)", (tenant, tenant))
                for actor in (PRODUCT, RESEARCH, COMPLIANCE):
                    _register(db, tenant, actor, "human")
                _register(db, tenant, ADAPTER, "service")
            template = db.info.dbname
        yield SimpleNamespace(uri=uri, template=template, used=used)
    # `pytest -q` hides which cases ran, so state it for the hosted log.
    with request.config.pluginmanager.getplugin("capturemanager").global_and_fixture_disabled():
        print(f"\nUX5-CATALOG-DEV-9: {len(used)} cases executed on PostgreSQL {version}")


@pytest.fixture
def pg(cluster, request):
    name = "uc02_" + uuid4().hex
    with psycopg.connect(cluster.uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
            sql.Identifier(name), sql.Identifier(cluster.template)))
    cluster.used.append(request.node.name)
    with psycopg.connect(cluster.uri, dbname=name, autocommit=True) as db:
        yield SimpleNamespace(db=db, dsn=make_conninfo(cluster.uri, user="fixture_m05", dbname=name))


# ---- commands --------------------------------------------------------------


def _repository(dsn, tenant=TENANT):
    return PostgresCatalogRepository(dsn, tenant, receipt_retention=RETENTION)


def _service(pg, tenant=TENANT):
    """A new repository each time: nothing survives except what was committed."""
    return PortfolioCatalogService(_repository(pg.dsn, tenant), environment="production")


def _adapter(tenant=TENANT, actor=ADAPTER):
    return ActorContext(tenant, actor, frozenset({"pantheon_adapter"}), principal_type="integration")


def _staff(actor, *roles, tenant=TENANT):
    return ActorContext(tenant, actor, frozenset(roles))


def with_evidence(snapshot):
    """Production approves only with display rights and performance evidence on record."""
    ref = {"system": "pantheon", "external_id": "pantheon-display-rights-001", "kind": "display_rights"}
    return {
        **snapshot, "display_rights": {"evidence_ref": "synthetic://display-rights/001", "source_ref": ref},
        "performance_snapshot": {
            **snapshot["performance_snapshot"], "fee_basis": "synthetic net of fees",
            "trade_evidence_ref": "synthetic://trades/001",
        },
    }


def _source(version=1, *, event=None, at=TAIPEI_TIME, **changes):
    snapshot = catalog_snapshot(event or str(uuid4()), source_version=version, **changes)
    return {**with_evidence(snapshot), "source_occurred_at": at}


def _ingest(service, body, key="ingest-0001", *, context=None, correlation_id=None):
    return service.ingest_snapshot(context or _adapter(), body, idempotency_key=key, correlation_id=correlation_id)


def _review(service, record_id, version, step, key=None, *, note=None, tenant=TENANT):
    actor, role, action, _ = step
    body = {"action": action, "reason_code": "checked", "evidence_ref": "synthetic://evidence"}
    return service.review(
        _staff(actor, role, tenant=tenant), record_id, body if note is None else {**body, "note": note},
        expected_version=version, idempotency_key=key or f"review-{action}",
    )


def _code(call, *args, **kwargs):
    """The outcome a client sees, or the refusal's identity."""
    try:
        response = call(*args, **kwargs)
    except DomainError as exc:
        return type(exc).__name__, exc.status, exc.code, exc.current_version
    return response.status, response.etag, response.data["listing_state"], response.idempotency_replayed


def _rows(pg):
    """records, reviews, receipts, responses, audit, outbox. M05 itself cannot read audit."""
    return pg.db.execute("""
        SELECT (SELECT count(*) FROM catalog.portfolio_snapshot),
               (SELECT count(*) FROM catalog.portfolio_listing_review),
               (SELECT count(*) FROM core.idempotency_record),
               (SELECT count(*) FROM catalog.command_response),
               (SELECT count(*) FROM core.audit_event),
               (SELECT count(*) FROM core.outbox)
    """).fetchone()


def _denials(pg):
    return pg.db.execute(
        "SELECT action, actor_id::text, redacted_changes FROM core.audit_event WHERE outcome='denied' ORDER BY created_at"
    ).fetchall()


# ---- registration and restart ----------------------------------------------


class _Ports:
    """Trust declarations for this test only. No provider is connected."""

    is_fake = False
    principal = None

    def authenticate(self, request):
        return self.principal

    def condition(self, key):
        return None

    def lookup(self, *args):
        return None

    def refuse(self, *args):
        raise AssertionError("the decision inbox is not exercised here")


class _Verifier(FakeWebhookSignatureVerifier):
    is_fake = False


def _mount(dsn):
    ports = _Ports()
    config = PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(config, authenticator=ports, discover_modules=False)
    runtime.decision_host = DecisionHost(
        repository=PostgresDecisionRepository(dsn, TENANT, receipt_retention=RETENTION),
        intake=DecisionIntake([], ports.refuse, ports, str(UUID(int=0xdead)), {}, source_authority=ports),
        find_research=ports.refuse, handoff=ports.refuse, eligible_analysts=ports.refuse, assign=ports.refuse,
        verifier=_Verifier({plugin.SYNTHETIC_PANTHEON_KEY_ID: plugin.SYNTHETIC_PANTHEON_SECRET}), tenant_id=TENANT,
    )
    runtime.pantheon_repository = PostgresPantheonRepository(dsn, TENANT, receipt_retention=RETENTION)
    runtime.catalog_repository = _repository(dsn)
    plugin.register(runtime)
    return runtime, ports


def _signed_intake(client, body, key):
    raw, path = json.dumps(body, ensure_ascii=False).encode(), "/api/v1/catalog/intake"
    timestamp, nonce = str(int(time())), uuid4().hex
    material = f"{timestamp}\n{nonce}\nPOST\n{path}\n{sha256(raw).hexdigest()}".encode()
    return client.post(path, content=raw, headers={
        "Content-Type": "application/json", "Idempotency-Key": key,
        "X-Integration-Key-Id": plugin.SYNTHETIC_PANTHEON_KEY_ID, "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Nonce": nonce,
        "X-Webhook-Signature": hmac.new(plugin.SYNTHETIC_PANTHEON_SECRET, material, sha256).hexdigest(),
    })


def _http_lifecycle(dsn, body):
    """Send every command of one listing. A later process sends exactly the same ones."""
    runtime, ports = _mount(dsn)
    with TestClient(create_app(runtime)) as client:
        responses = [_signed_intake(client, body, "http-ingest-1")]
        path = f"/api/v1/catalog/portfolios/{responses[0].json()['id']}"
        for version, (actor, role, action, _) in enumerate(STEPS, 1):
            ports.principal = Principal(UUID(actor), UUID(TENANT), "staff", frozenset({role}))
            responses.append(client.post(
                path + "/reviews",
                json={"action": action, "reason_code": "checked", "evidence_ref": "synthetic://evidence", "note": action},
                headers={"Idempotency-Key": f"http-{action}", "If-Match": f'"{version}"'},
            ))
        current = client.get(path)
    replayed = {response.headers["Idempotency-Replayed"] for response in responses}
    # Raw bytes: a replay must not even reorder the original body.
    receipts = [(response.status_code, response.headers["ETag"], response.content) for response in responses]
    return os.getpid(), replayed, receipts, (current.headers["ETag"], current.json()), _repository(dsn).snapshot()


def test_registered_routes_recover_the_same_listing_and_receipts_in_a_new_process(pg):
    body = _source()
    body["portfolio"]["source_ref"]["weight"] = 1.50  # extra source detail the service keeps verbatim
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        first, sent, receipts, current, stored = pool.submit(_http_lifecycle, pg.dsn, body).result(timeout=120)
        committed = _rows(pg)
        second, again, replays, reread, restored = pool.submit(_http_lifecycle, pg.dsn, body).result(timeout=120)
    assert len({first, second, os.getpid()}) == 3
    assert sent == {"false"} and again == {"true"}
    assert [(status, etag) for status, etag, _ in receipts] == [
        (202, '"1"'), (200, '"2"'), (200, '"3"'), (200, '"4"'), (200, '"5"')]
    assert replays == receipts and reread == current and restored == stored
    assert committed == _rows(pg) == (1, 4, 5, 5, 5, 5)
    etag, listing = current
    assert etag == '"5"' and listing["listing_state"] == "paused" and listing["version"] == 5
    assert [(row["actor_id"], row["role"], row["action"], row["note"]) for row in listing["reviews"]] == [
        (actor, role, action, action) for actor, role, action, _ in STEPS]
    record, = stored.records.values()
    assert record.snapshot["portfolio"] == body["portfolio"]
    assert [event.sequence_no for event in stored.outbox.values()] == [1, 2, 3, 4, 5]


def test_repository_is_real_and_refuses_unsafe_construction(pg):
    assert PostgresCatalogRepository.is_fake is False
    repository = _repository(pg.dsn)
    assert repository.snapshot() == CatalogStore()
    for dsn, tenant, retention in [
        (make_conninfo(pg.dsn, user="wrong_module"), TENANT, RETENTION),
        (make_conninfo(pg.dsn, user="postgres"), TENANT, RETENTION),
        ("postgresql://nobody@127.0.0.1:1/absent", TENANT, RETENTION),
        ("", TENANT, RETENTION), (pg.dsn, "not-a-uuid", RETENTION), (pg.dsn, str(uuid4()), RETENTION),
        (pg.dsn, TENANT, timedelta()), (pg.dsn, TENANT, None),
    ]:
        with pytest.raises(RuntimeError):
            PostgresCatalogRepository(dsn, tenant, receipt_retention=retention)
    pg.db.execute("ALTER TABLE catalog.command_response NO FORCE ROW LEVEL SECURITY")
    with pytest.raises(RuntimeError):
        _repository(pg.dsn)
    service = PortfolioCatalogService(repository, environment="production")
    assert _code(service.list_staff, _staff(PRODUCT, "product_operator")) == UNAVAILABLE


# ---- source digest ---------------------------------------------------------


def test_source_offset_digest_is_stored_not_recomputed(pg):
    body = _source()
    first = _ingest(_service(pg), body)
    utc = {**body, "source_occurred_at": "2026-12-11T09:00:00Z"}
    record, = _repository(pg.dsn).snapshot().records.values()
    assert record.source_occurred_at.utcoffset() == timedelta(hours=8)
    assert canonical_hash(record.snapshot) == record.source_snapshot_sha256 == first.data["source_snapshot_sha256"]
    assert pg.db.execute(
        "SELECT source_occurred_at = '2026-12-11T09:00:00Z' FROM catalog.portfolio_snapshot").fetchone() == (True,)
    before = _rows(pg)
    # After a restart the original bytes are a duplicate, and the same instant
    # spelled in UTC is still different content, as with the local repository.
    assert _code(_ingest, _service(pg), body) == (202, '"1"', "pending_product", True)
    assert _code(_ingest, _service(pg), utc) == ("ConflictError", 409, "idempotency_payload_mismatch", None)
    assert _code(_ingest, _service(pg), utc, "ingest-0002") == (
        "ConflictError", 409, "catalog_event_payload_mismatch", None)
    assert _rows(pg) == before
    # A known event under a new key only adds that key's receipt.
    assert _code(_ingest, _service(pg), body, "ingest-0003") == (202, '"1"', "pending_product", False)
    assert _rows(pg) == (1, 0, 2, 2, 1, 1)
    # The database refuses a digest that does not belong to the stored text.
    columns = ("external_event_id, external_portfolio_id, snapshot_version, source_occurred_at, received_at, "
               "legal_entity_snapshot, pool_snapshot, agent_snapshot, portfolio_snapshot, risk_snapshot, "
               "performance_snapshot, client_description, source_snapshot_text, listing_state")
    with pytest.raises(psycopg.errors.CheckViolation, match="portfolio_snapshot_source_hash"):
        pg.db.execute(
            f"INSERT INTO catalog.portfolio_snapshot (id, tenant_id, source_snapshot_sha256, {columns}) "
            f"SELECT gen_random_uuid(), %s, repeat('a', 64), {columns} FROM catalog.portfolio_snapshot", (OTHER,))


# ---- same refusals as the local repository ---------------------------------


def _refusals(fresh):
    """One command history. `fresh` returns the service to use for the next call."""
    outcomes = [_code(_ingest, fresh(), _source(1, event=str(UUID(int=1))))]
    listing = next(iter(fresh().repository.snapshot().records.values())).id
    outcomes += [
        _code(_ingest, fresh(), _source(1, event=str(UUID(int=2))), "other-event"),
        _code(_ingest, fresh(), _source(2, event=str(UUID(int=1))), "same-event"),
        _code(_ingest, fresh(), _source(2, event=str(UUID(int=3)), verified=False), "unverified"),
        _code(_review, fresh(), listing, 1, STEPS[1]),
        _code(_review, fresh(), listing, 1, WRONG_ROLE),
        _code(_review, fresh(), listing, 1, STEPS[0]),
        _code(_review, fresh(), listing, 1, STEPS[0]),
        _code(_review, fresh(), listing, 1, STEPS[0], note="changed"),
        _code(_review, fresh(), listing, 1, STEPS[0], "late-review"),
        _code(_review, fresh(), listing, 2, STEPS[1]),
        _code(_review, fresh(), listing, 3, STEPS[2]),
        _code(_ingest, fresh(), _source(4, event=str(UUID(int=4))), "version-4"),
        _code(_ingest, fresh(), _source(3, event=str(UUID(int=5))), "version-3"),
        _code(_review, fresh(), listing, 4, STEPS[3]),
        _code(_review, fresh(), listing, 5, STEPS[3], "pause-again"),
        _code(_review, fresh(), str(UUID(int=9)), 1, STEPS[0]),
    ]
    quarantined = next(row.id for row in fresh().repository.snapshot().records.values() if row.state == "quarantined")
    outcomes.append(_code(_review, fresh(), quarantined, 1, STEPS[0]))
    history = fresh().history(_staff(PRODUCT, "product_operator"), listing).data["items"]
    member = ActorContext(TENANT, MEMBER, frozenset({"member"}), principal_type="customer")
    return outcomes, [(row["snapshot_version"], row["listing_state"], row["integrity_codes"]) for row in history], (
        fresh().list_public(member).data["items"])


def test_every_refusal_keeps_the_code_of_the_local_repository(pg):
    local = PortfolioCatalogService(CatalogRepository())
    expected = _refusals(lambda: local)
    assert _refusals(lambda: _service(pg)) == expected
    outcomes = expected[0]
    assert {row[2] for row in outcomes if isinstance(row[0], str)} == {
        "catalog_source_version_replayed", "catalog_event_payload_mismatch", "catalog_review_out_of_order", "forbidden",
        "idempotency_payload_mismatch", "stale_version", "catalog_state_transition_invalid", "resource_not_found",
        "catalog_snapshot_quarantined",
    }
    assert ("StaleVersionError", 412, "stale_version", 2) in outcomes
    # Same audit trail too, including the refusal raised inside a command.
    audited = pg.db.execute(
        "SELECT action, redacted_changes->>'result', redacted_changes->>'reason_code' "
        "FROM core.audit_event ORDER BY created_at").fetchall()
    assert audited == [(row.action, row.result, row.reason_code) for row in local.repository.snapshot().audit_events]


def test_one_client_key_may_serve_several_actors_and_listings(pg):
    # core.outbox allows a key once per producer; the API scopes it per actor and operation.
    second = _source(1)
    second["portfolio"]["external_id"] = "pantheon-model-portfolio-002"
    ids = [_ingest(_service(pg), body, key).data["id"]
           for body, key in ((_source(1), "shared-key"), (second, "ingest-b"))]
    for listing in ids:
        for version, step in enumerate(STEPS[:3], 1):
            assert _review(_service(pg), listing, version, step, "shared-key").data["listing_state"] == step[3]
    keys = [event.idempotency_key for event in _repository(pg.dsn).snapshot().outbox.values()]
    assert sorted(keys) == ["ingest-b"] + ["shared-key"] * 7
    # A 128-character client key plus the 29-character scope still fits the event limit of 160.
    assert pg.db.execute("SELECT count(DISTINCT idempotency_key), max(length(idempotency_key)) FROM core.outbox"
                         ).fetchone() == (8, 29 + len("shared-key"))


# ---- concurrency -----------------------------------------------------------


def _race(*calls):
    barrier = Barrier(len(calls))

    def run(call):
        barrier.wait(timeout=10)
        return _code(call)

    with ThreadPoolExecutor(len(calls)) as pool:
        return sorted(pool.map(run, calls), key=str)


@pytest.mark.parametrize("case", ["same_key", "same_event", "same_version"])
def test_concurrent_first_intake_creates_one_listing(pg, case):
    body = _source()
    bodies = [body, _source() if case == "same_version" else body]
    keys = ["race-0001", "race-0001" if case == "same_key" else "race-0002"]
    services = [_service(pg), _service(pg)]
    results = _race(*(lambda s=s, b=b, k=k: _ingest(s, b, k) for s, b, k in zip(services, bodies, keys)))
    created = (202, '"1"', "pending_product", False)
    other = {
        "same_key": (202, '"1"', "pending_product", True), "same_event": created,
        "same_version": ("ConflictError", 409, "catalog_source_version_replayed", None),
    }[case]
    assert results == sorted([created, other], key=str)
    receipts = 2 if case == "same_event" else 1
    assert _rows(pg) == (1, 0, receipts, receipts, 1, 1)


@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_review_of_one_version_decides_once(pg, same_key):
    listing = _ingest(_service(pg), _source()).data["id"]
    keys = ("review-a", "review-a" if same_key else "review-b")
    results = _race(*(lambda s=_service(pg), k=k: _review(s, listing, 1, STEPS[0], k) for k in keys))
    other = (200, '"2"', "pending_research", True) if same_key else ("StaleVersionError", 412, "stale_version", 2)
    assert results == sorted([(200, '"2"', "pending_research", False), other], key=str)
    assert _rows(pg) == (1, 1, 2, 2, 2, 2)


def test_reader_never_mixes_two_commits(pg, monkeypatch):
    listing = _ingest(_service(pg), _source()).data["id"]
    repository, writer = _repository(pg.dsn), _service(pg)
    execute, committed = psycopg.Connection.execute, []

    def interleave(connection, query, *args, **kwargs):
        cursor = execute(connection, query, *args, **kwargs)
        if "FROM catalog.portfolio_snapshot WHERE" in str(query) and not committed:
            committed.append(True)
            _review(writer, listing, 1, STEPS[0])
        return cursor

    monkeypatch.setattr(psycopg.Connection, "execute", interleave)
    for version, reviews, events in ((1, 0, 1), (2, 1, 2)):
        store = repository.snapshot()
        record = store.records[TENANT, listing]
        assert (record.version, len(record.reviews), len(store.outbox)) == (version, reviews, events)


# ---- rollback and denial ---------------------------------------------------


def _break(pg, table, timing="immediate"):
    pg.db.execute("""
        CREATE OR REPLACE FUNCTION core.synthetic_fault() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN PERFORM nextval('core.fault_reached'); RAISE EXCEPTION 'synthetic failure'; END $$;
        CREATE SEQUENCE IF NOT EXISTS core.fault_reached;
        GRANT USAGE ON SEQUENCE core.fault_reached TO longhao_m05;
    """)
    pg.db.execute(sql.SQL("CREATE CONSTRAINT TRIGGER fault AFTER INSERT ON {} DEFERRABLE INITIALLY {} "
                          "FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()").format(
        sql.Identifier(*table.split(".")), sql.SQL("DEFERRED" if timing == "commit" else "IMMEDIATE")))


def _repair(pg, table):
    pg.db.execute(sql.SQL("DROP TRIGGER fault ON {}").format(sql.Identifier(*table.split("."))))


def _faults(pg):
    # Sequence advances survive the rollback and prove the row had been written.
    return pg.db.execute("SELECT last_value FROM core.fault_reached WHERE is_called").fetchone()


@pytest.mark.parametrize("table,timing", [
    ("core.audit_event", "immediate"), ("core.outbox", "immediate"), ("core.outbox", "commit"),
    ("catalog.command_response", "immediate"),
])
def test_failed_write_rolls_back_the_whole_command(pg, table, timing):
    body = _source()
    _break(pg, table, timing)
    assert _code(_ingest, _service(pg), body) == UNAVAILABLE
    assert _faults(pg) == (1,) and _rows(pg) == (0, 0, 0, 0, 0, 0)
    _repair(pg, table)
    created = _ingest(_service(pg), body)
    assert not created.idempotency_replayed
    listing, before, rows = created.data["id"], _repository(pg.dsn).snapshot(), _rows(pg)
    _break(pg, table, timing)
    assert _code(_review, _service(pg), listing, 1, STEPS[0]) == UNAVAILABLE
    assert _faults(pg) == (2,) and _rows(pg) == rows and _repository(pg.dsn).snapshot() == before
    _repair(pg, table)
    assert _code(_review, _service(pg), listing, 1, STEPS[0]) == (200, '"2"', "pending_research", False)
    assert _rows(pg) == (1, 1, 2, 2, 2, 2)


def test_denial_inside_a_command_is_kept_while_the_command_rolls_back(pg):
    listing = _ingest(_service(pg), _source()).data["id"]
    before, rows = _repository(pg.dsn).snapshot(), _rows(pg)
    started = monotonic()
    # _transition() refuses while review() still holds the tenant lock.
    assert _code(_review, _service(pg), listing, 1, WRONG_ROLE) == FORBIDDEN
    assert monotonic() - started < 5  # not the 10 s lock timeout of waiting for itself
    assert _repository(pg.dsn).snapshot() == before and _rows(pg) == (*rows[:4], rows[4] + 1, rows[5])
    # Refused before any command is opened.
    assert _code(_ingest, _service(pg), _source(2), context=_staff(PRODUCT, "product_operator")) == FORBIDDEN
    detail = {"aggregate_id": None, "result": "denied", "reason_code": "forbidden", "correlation_recorded": False}
    assert _denials(pg) == [
        ("catalog.compliance_approved", PRODUCT, detail),
        ("catalog.ingest_portfolio_catalog_snapshot", PRODUCT, detail),
    ]
    # The lock is free again and the denied command left no receipt behind.
    assert _code(_review, _service(pg), listing, 1, STEPS[0]) == (200, '"2"', "pending_research", False)
    # When its audit row cannot be written, a denial is still not an approval.
    _break(pg, "core.audit_event")
    assert _code(_review, _service(pg), listing, 2, WRONG_ROLE) == UNAVAILABLE
    assert _repository(pg.dsn).snapshot().records[TENANT, listing].version == 2


def test_only_a_denial_audit_may_commit_inside_a_command(pg):
    listing = _ingest(_service(pg), _source()).data["id"]
    repository, rows = _repository(pg.dsn), _rows(pg)

    def nested(store):
        store.records[TENANT, listing].state = "approved"

    with pytest.raises(RuntimeError, match="denial audit"):
        repository.atomic(lambda store: repository.atomic(nested))
    assert _rows(pg) == rows and repository.snapshot().records[TENANT, listing].state == "pending_product"


def test_unregistered_identities_are_never_invented(pg):
    unknown, body = str(uuid4()), _source()
    adapter = _adapter(actor=unknown)
    assert _code(_ingest, _service(pg), body, context=adapter) == (
        "DependencyUnavailableError", 503, "catalog_actor_unregistered", None)
    assert _rows(pg) == (0, 0, 0, 0, 0, 0)
    # A refused member has no core.actor row; the refusal is kept without borrowing one.
    member = ActorContext(TENANT, MEMBER, frozenset({"member"}), principal_type="customer")
    assert _code(_service(pg).list_staff, member) == FORBIDDEN
    (action, actor, detail), = _denials(pg)
    assert action == "catalog.list_portfolio_catalog" and actor is None and detail["unregistered_actor_id"] == MEMBER
    assert pg.db.execute("SELECT count(*) FROM core.actor WHERE id = ANY(%s::uuid[])", ([unknown, MEMBER],)
                         ).fetchone() == (0,)
    _register(pg.db, TENANT, unknown, "service")
    assert _code(_ingest, _service(pg), body, context=adapter) == (202, '"1"', "pending_product", False)


def test_audit_and_event_share_the_request_correlation(pg):
    correlation = str(uuid4())
    # Upper case is a valid spelling of the header that the uuid column does not keep.
    listing = _ingest(_service(pg), _source(), correlation_id=correlation.upper()).data["id"]
    assert pg.db.execute(
        "SELECT correlation_id::text, resource_id::text, outcome, actor_id::text FROM core.audit_event"
    ).fetchall() == [(correlation, listing, "success", ADAPTER)]
    event, = _repository(pg.dsn).snapshot().outbox.values()
    assert event.correlation_id == correlation


# ---- isolation and immutability --------------------------------------------


def test_tenants_are_isolated_by_binding_and_by_rls(pg):
    body = _source()
    mine = _ingest(_service(pg), body).data["id"]
    _review(_service(pg), mine, 1, STEPS[0])
    # The same event, actor and key in another tenant is another listing.
    theirs = _ingest(_service(pg, OTHER), body, context=_adapter(OTHER)).data["id"]
    assert theirs != mine
    before = _repository(pg.dsn).snapshot()
    assert list(_repository(pg.dsn, OTHER).snapshot().records) == [(OTHER, theirs)]
    # A foreign context on this tenant's repository, and a foreign listing ID.
    foreign = _staff(PRODUCT, "product_operator", tenant=OTHER)
    assert _service(pg).list_staff(foreign).data["items"] == []
    assert _code(_service(pg).get_staff, foreign, mine)[1:3] == (404, "resource_not_found")
    assert _code(_review, _service(pg, OTHER), mine, 2, STEPS[1], tenant=OTHER)[1:3] == (404, "resource_not_found")
    assert _code(_ingest, _service(pg), _source(2), context=_adapter(OTHER))[1:3] == (403, "tenant_mismatch")
    assert _repository(pg.dsn).snapshot() == before

    # No WHERE tenant_id here. Exercise the policies independently of Python filters.
    tables = ("portfolio_snapshot", "portfolio_listing_review", "command_response")
    insert = """
        INSERT INTO catalog.portfolio_listing_review
          (id, tenant_id, portfolio_snapshot_id, review_no, actor_id, role_code, action, reason_code, evidence_ref, decided_at)
        VALUES (gen_random_uuid(), %s, %s, 9, %s, 'product_operator', 'pause', 'x', 'x', now())"""
    with psycopg.connect(pg.dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m05")
        for tenant, counts in ((None, [0, 0, 0]), (TENANT, [1, 1, 2]), (OTHER, [1, 0, 1])):
            if tenant:
                db.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
            assert [db.execute(f"SELECT count(*) FROM catalog.{name}").fetchone()[0] for name in tables] == counts
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"), db.transaction():
            db.execute(insert, (TENANT, mine, PRODUCT))
        # Foreign keys bypass RLS, so the key itself has to carry the tenant.
        with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
            db.execute(insert, (OTHER, mine, PRODUCT))
        assert db.execute("UPDATE catalog.portfolio_snapshot SET version=9 WHERE id=%s", (mine,)).rowcount == 0


def test_source_rows_are_immutable_and_reviews_append_only(pg):
    listing = _ingest(_service(pg), _source()).data["id"]
    _review(_service(pg), listing, 1, STEPS[0])
    before = _repository(pg.dsn).snapshot()
    types = dict(pg.db.execute(
        "SELECT column_name, udt_name FROM information_schema.columns "
        "WHERE table_schema='catalog' AND table_name='portfolio_snapshot' AND is_identity='NO'").fetchall())
    fixed = sorted(types.keys() - {"listing_state", "version", "updated_at"})
    assert len(fixed) == 20 and {"source_snapshot_text", "display_rights", "description_revision"} <= set(fixed)
    values = {"uuid": "gen_random_uuid()", "text": "'x'", "bpchar": "repeat('b', 64)", "int4": "7", "jsonb": "'[7]'",
              "timestamptz": "now()"}
    statements = [f"UPDATE catalog.portfolio_snapshot SET {name}={values[types[name]]}" for name in fixed]
    statements += [f"DELETE FROM catalog.{table}"
                   for table in ("portfolio_snapshot", "portfolio_listing_review", "command_response")]
    statements += ["UPDATE catalog.portfolio_listing_review SET note='x'", "UPDATE catalog.command_response SET etag='x'"]
    with psycopg.connect(pg.dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m05")
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT,))
        for statement in statements:
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(statement)
            # The triggers hold for a privileged session as well.
            with pytest.raises(psycopg.errors.CheckViolation, match="immutable|append-only"):
                pg.db.execute(statement)
    assert _repository(pg.dsn).snapshot() == before


def _edit_source(record):
    record.snapshot["portfolio"]["display_name"] = "改寫"


def _edit_review(record):
    record.reviews[0].note = "改寫"


@pytest.mark.parametrize("edit", [
    _edit_source, _edit_review, lambda record: record.reviews.clear(),
    lambda record: setattr(record, "source_snapshot_sha256", "a" * 64),
    lambda record: setattr(record, "updated_at", datetime(2026, 12, 1)),
], ids=["source", "review", "dropped_review", "digest", "naive_time"])
def test_callback_cannot_silently_change_what_the_schema_keeps_fixed(pg, edit):
    listing = _ingest(_service(pg), _source()).data["id"]
    _review(_service(pg), listing, 1, STEPS[0])
    repository = _repository(pg.dsn)
    before, rows = repository.snapshot(), _rows(pg)

    def command(store):
        record = store.records[TENANT, listing]
        record.version += 1
        edit(record)
        store.audit_events.append(
            CatalogAuditEvent(new_id(), TENANT, PRODUCT, "catalog.x", listing, "accepted", None, utc_now()))

    assert _code(repository.atomic, command) == ("ConflictError", 409, "catalog_state_not_storable", None)
    assert repository.snapshot() == before and _rows(pg) == rows


def test_content_postgresql_cannot_hold_is_refused_without_diagnostics(pg):
    listing = _ingest(_service(pg), _source()).data["id"]
    rows, source = _rows(pg), _source(2)
    source["portfolio"]["display_name"] = "secret\x00name"
    for call in (lambda: _ingest(_service(pg), source, "nul-source"),
                 lambda: _review(_service(pg), listing, 1, STEPS[0], "nul-review", note="secret\x00note")):
        with pytest.raises(DomainError) as caught:
            call()
        assert (caught.value.status, caught.value.code) == (409, "catalog_persistence_rejected")
        assert not caught.value.retryable and "secret" not in caught.value.detail and caught.value.__cause__ is None
    assert _rows(pg) == rows
