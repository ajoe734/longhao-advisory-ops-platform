"""Competing writers, privileged logins and shared core tables of the M05 candidate store.

Restart, resend, rollback and outage of the single store stay with test_ux5_postgres_recovery.py.
LONGHAO_TEST_DATABASE_URL names a disposable server. Databases and logins created here are
dropped; the shared longhao_* group roles created by the migrations stay. Without it a private
cluster is started. A missing PostgreSQL is a failure, never a skip. All identities and content
are synthetic.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import json
import os
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from .conftest import ADAPTER_ACTOR, ANALYST, REVIEWER, SERVICE_ACTOR, ingest
from .test_ux5_postgres_recovery import (
    ADAPTER, ASSETS, CONSUMER_ACTOR, DB, PROPOSAL, SUPERVISOR, TENANT, VALIDATION, VERIFIER, _comparable, _counts,
    _repository, _service, _spawn,
)

from modules.pantheon_intake.domain import ConflictError, StaleVersionError, ValidationError
from modules.pantheon_intake.postgres_repository import PantheonPersistenceUnavailable
from workers.tasks.pantheon_intake.consumer import PantheonIntakeEventConsumer
from workers.tasks.pantheon_intake.tasks import LocalEventBus, OutboxPublisher

# The Decision suite is on sys.path once the recovery module above is imported.
from test_ux5_postgres_recovery import ADAPTER_ACTOR as DECISION_ACTOR, _cluster, _event, _inbox, _model_source

SCHEMA = [
    *sorted((DB / "migrations").glob("*.sql")), DB / "proposals/ux-v5/decision/persistence.sql",
    DB / "proposals/M05/001_pantheon_intake.sql", PROPOSAL,
]
SHARED = ("core.outbox", "core.idempotency_record", "core.audit_event")


# ---- disposable database ---------------------------------------------------


@pytest.fixture(scope="module")
def cluster(request):
    used = []
    shared = os.environ.get("LONGHAO_TEST_DATABASE_URL")
    try:
        if shared:
            with _prepared(shared, used) as server:
                yield server
        else:
            with _cluster() as uri, _prepared(uri, used) as server:
                yield server
    except pytest.skip.Exception:
        pytest.fail("candidate persistence requires PostgreSQL 16+")
    # `pytest -q` hides which cases ran, so state it for the hosted log.
    with request.config.pluginmanager.getplugin("capturemanager").global_and_fixture_disabled():
        print(f"\nUX5-DECISION-DEV-9: {len(used)} cases executed on PostgreSQL {server.version}")


@contextmanager
def _prepared(uri, used):
    name = "m05r_" + uuid4().hex
    with psycopg.connect(uri, autocommit=True) as admin:
        assert admin.info.server_version >= 160000
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        try:
            with psycopg.connect(uri, dbname=name, autocommit=True) as db:
                for path in SCHEMA:
                    db.execute(path.read_text(encoding="utf-8"))
                _seed(db)
            yield SimpleNamespace(uri=uri, template=name, used=used, version=admin.info.server_version)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def _seed(db):
    db.execute("INSERT INTO core.tenant(id, code) VALUES (%s, 'synthetic')", (TENANT,))
    for actor in (ADAPTER_ACTOR, ANALYST, REVIEWER, SERVICE_ACTOR, CONSUMER_ACTOR, DECISION_ACTOR):
        db.execute(
            "INSERT INTO core.actor(tenant_id, id, subject_ref, actor_type, display_label) "
            "VALUES (%s, %s, %s, %s, 'synthetic')",
            (TENANT, actor, actor, "human" if actor in (ANALYST, REVIEWER) else "service"))
    policy, = db.execute(
        "INSERT INTO core.retention_policy(tenant_id, policy_code, policy_version, trigger_event) "
        "VALUES (%s, 'synthetic', 1, 'synthetic') RETURNING id", (TENANT,)).fetchone()
    for asset in ASSETS:
        db.execute(
            "INSERT INTO core.object_asset(tenant_id, id, storage_key, object_version, sha256, byte_length, "
            "media_type, classification, key_ref, retention_policy_id) "
            "VALUES (%s, %s, %s, '1', %s, 1, 'application/json', 'internal', 'synthetic', %s)",
            (TENANT, asset, asset, "a" * 64, policy))


@pytest.fixture
def pg(cluster, request):
    """A database and a login of its own, so that a case may damage either one."""
    name, password = "m05r_" + uuid4().hex, uuid4().hex
    identifier = sql.Identifier(name)
    with psycopg.connect(cluster.uri, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(identifier, sql.Identifier(cluster.template)))
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {} IN ROLE longhao_m05").format(
            identifier, sql.Literal(password)))
        cluster.used.append(request.node.name)
        try:
            with psycopg.connect(cluster.uri, dbname=name, autocommit=True) as db:
                yield SimpleNamespace(
                    db=db, login=name, dsn=make_conninfo(cluster.uri, user=name, password=password, dbname=name))
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(identifier))
            admin.execute(sql.SQL("DROP ROLE {}").format(identifier))


def _rows(pg, table, where="true"):
    """Full rows, read by the server owner past RLS."""
    return {json.dumps(row, sort_keys=True) for row, in pg.db.execute(f"SELECT to_jsonb(t) FROM {table} t WHERE {where}")}


# ---- competing writers -----------------------------------------------------


def _wait_for(probe, message):
    deadline = monotonic() + 8  # below the store's own 10 s lock timeout
    while monotonic() < deadline:
        if row := probe():
            return row
        sleep(0.02)
    pytest.fail(message)


@contextmanager
def _paused_before_commit(repository, monkeypatch):
    """Hold this repository's first transaction open after all its rows are written.

    Later transactions, such as the audit of a failed command, are not held.
    """
    write, written, release = repository._write, Event(), Event()

    def pause(db, baseline, state):
        write(db, baseline, state)
        if not written.is_set():
            pause.pid = db.info.backend_pid
            written.set()
            assert release.wait(30)

    with monkeypatch.context() as patch:
        patch.setattr(repository, "_write", pause)
        try:
            yield SimpleNamespace(written=written, release=release, pid=lambda: pause.pid)
        finally:
            release.set()


def _outcome(command):
    try:
        return command()
    except (ConflictError, StaleVersionError, PantheonPersistenceUnavailable) as error:
        return error


def _race(pg, monkeypatch, first, second, *, cut=False):
    """Run two commands on two connections. The second starts while the first is
    written but uncommitted, and PostgreSQL confirms that it waits."""
    (one, held), (two, _) = _service(pg.dsn), _service(pg.dsn)
    with ThreadPoolExecutor(2) as pool, _paused_before_commit(held, monkeypatch) as pause:
        leading = pool.submit(_outcome, lambda: first(one))
        assert pause.written.wait(10), "the first command never wrote its rows"
        trailing = pool.submit(_outcome, lambda: second(two))
        _wait_for(lambda: pg.db.execute(
            "SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
            "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())").fetchone(),
            "the second command never waited for the first")
        if cut:
            assert pg.db.execute("SELECT pg_terminate_backend(%s)", (pause.pid(),)).fetchone() == (True,)
        pause.release.set()
        return leading.result(30), trailing.result(30)


def _submit(name, version, content):
    event_id = str(uuid4())
    return lambda service: ingest(
        service, ADAPTER, f"ingest:{name}", external_event_id=event_id, version=str(version), content_sha256=content * 64)


def _lineage(state):
    """(external version, content, status) oldest first, and the current head's ID."""
    candidates = sorted(state.candidates.values(), key=lambda row: row.external_version)
    head, = [row for row in candidates if row.status != "superseded"]
    assert state.candidate_lineage_head == {(TENANT, "pantheon", "artifact-1"): head.id}
    for old, new in zip(candidates, candidates[1:]):
        assert (old.superseded_by_candidate_id, new.supersedes_candidate_id) == (new.id, old.id)
    return [(row.external_version, row.content_sha256[0], row.status) for row in candidates], head


def _read_in_new_process(dsn):
    return os.getpid(), _comparable(_repository(dsn).snapshot())


def _assert_restart_reads_the_same(pg):
    pid, state = _spawn(_read_in_new_process, pg.dsn)
    assert pid != os.getpid() and state == _comparable(_repository(pg.dsn).snapshot())


BASELINE = {"candidate": 1, "evidence": 1, "event": 1, "receipt": 1, "response": 1, "audit": 1, "outbox": 1}


def test_same_new_version_from_two_connections_keeps_one_and_records_the_other(pg, monkeypatch):
    _submit("base", 1, "a")(_service(pg.dsn)[0])
    assert _counts(pg) == BASELINE
    first, second = _submit("first", 2, "c"), _submit("second", 2, "d")
    accepted, refused = _race(pg, monkeypatch, first, second)
    assert isinstance(refused, ConflictError) and refused.code == "artifact_hash_conflict"
    lineage, head = _lineage(_repository(pg.dsn).snapshot())
    # The refused content is kept as a receipt. It does not replace the accepted original.
    assert lineage == [(1, "a", "superseded"), (2, "c", "quarantined")] and head.id == accepted.data["id"]
    assert [row["artifact_content_sha256"] for row in head.conflicting_receipts] == ["d" * 64]
    counts = _counts(pg)
    # The loser adds its receipt and denied audit row, but no candidate, event or outbox row.
    assert counts == {
        "candidate": 2, "evidence": 2, "event": 2, "receipt": 3, "response": 3, "audit": 3, "outbox": 3}
    _assert_restart_reads_the_same(pg)
    service, _ = _service(pg.dsn)
    replayed = first(service)
    assert replayed.idempotency_replayed and replayed.data == accepted.data
    with pytest.raises(ConflictError) as caught:
        second(service)
    assert (caught.value.code, caught.value.current_version) == (refused.code, refused.current_version)
    assert _counts(pg) == counts


@pytest.mark.parametrize("order", [(2, 3), (3, 2)], ids=["older-first", "newer-first"])
def test_two_new_versions_from_two_connections_leave_the_newest_as_head(pg, monkeypatch, order):
    _submit("base", 1, "a")(_service(pg.dsn)[0])
    accepted, trailing = _race(pg, monkeypatch, *(_submit(f"v{n}", n, "c" if n == 2 else "d") for n in order))
    lineage, head = _lineage(_repository(pg.dsn).snapshot())
    counts = _counts(pg)
    if order == (2, 3):
        assert lineage == [(1, "a", "superseded"), (2, "c", "superseded"), (3, "d", "received")]
        assert head.id == trailing.data["id"] != accepted.data["id"]
        assert (counts["candidate"], counts["outbox"], counts["receipt"], counts["audit"]) == (3, 5, 3, 3)
    else:
        assert isinstance(trailing, ConflictError) and trailing.code == "stale_external_version"
        assert lineage == [(1, "a", "superseded"), (3, "d", "received")] and head.id == accepted.data["id"]
        assert (counts["candidate"], counts["outbox"], counts["receipt"], counts["audit"]) == (2, 3, 3, 3)
    _assert_restart_reads_the_same(pg)


def test_new_version_whose_connection_is_cut_leaves_nothing_for_the_waiting_one(pg, monkeypatch):
    _submit("base", 1, "a")(_service(pg.dsn)[0])
    first, second = _submit("first", 2, "c"), _submit("second", 2, "d")
    lost, accepted = _race(pg, monkeypatch, first, second, cut=True)
    assert isinstance(lost, PantheonPersistenceUnavailable) and lost.status == 503
    lineage, head = _lineage(_repository(pg.dsn).snapshot())
    # Had any row of the cut transaction survived, the second would have conflicted.
    assert lineage == [(1, "a", "superseded"), (2, "d", "received")] and head.id == accepted.data["id"]
    assert not head.conflicting_receipts
    assert _counts(pg) == {
        "candidate": 2, "evidence": 2, "event": 2, "receipt": 2, "response": 2, "audit": 3, "outbox": 3}
    assert pg.db.execute("SELECT outcome, count(*) FROM core.audit_event GROUP BY 1 ORDER BY 1").fetchall() == [
        ("error", 1), ("success", 2)]  # the service audits the failed command separately
    keys = pg.db.execute("SELECT idempotency_key FROM core.outbox UNION ALL "
                         "SELECT idempotency_key FROM core.idempotency_record").fetchall()
    assert not [key for key, in keys if key.startswith("ingest:first")]
    # The first command was never recorded, so its key now runs against the new head.
    with pytest.raises(ConflictError) as caught:
        first(_service(pg.dsn)[0])
    assert caught.value.code == "artifact_hash_conflict"


@pytest.mark.parametrize("winner", ["validate", "reject"])
def test_two_connections_on_the_same_row_version_apply_one_command(pg, monkeypatch, winner):
    candidate_id = _submit("base", 1, "a")(_service(pg.dsn)[0]).data["id"]
    commands = {
        "validate": lambda service: service.validate_research_candidate(
            VERIFIER, candidate_id, VALIDATION, expected_version=1, idempotency_key="command:validate"),
        "reject": lambda service: service.reject_research_candidate(
            SUPERVISOR, candidate_id, {"reason_code": "license"}, expected_version=1, idempotency_key="command:reject"),
    }
    loser, = commands.keys() - {winner}
    applied, refused = _race(pg, monkeypatch, commands[winner], commands[loser])
    assert applied.etag == '"2"'
    assert isinstance(refused, StaleVersionError) and refused.current_version == 2
    stored = _repository(pg.dsn).snapshot().candidates[(TENANT, candidate_id)]
    assert (stored.version, stored.status) == (2, {"validate": "ready", "reject": "rejected"}[winner])
    assert _counts(pg) == {**BASELINE, "receipt": 2, "response": 2, "audit": 3, "outbox": 2}


def test_writer_that_ignores_the_lock_still_loses_on_the_row_version(pg, monkeypatch):
    service, repository = _service(pg.dsn)
    candidate_id = _submit("base", 1, "a")(service).data["id"]
    load = repository._load

    def outpaced(db):
        state = load(db)
        # Another session, without the store's lock, commits after this one has read.
        pg.db.execute("UPDATE research.candidate SET customer_distribution_allowed = true WHERE id = %s", (candidate_id,))
        return state

    def reject(version):
        return service.reject_research_candidate(
            SUPERVISOR, candidate_id, {"reason_code": "license"}, expected_version=version, idempotency_key="reject:cas")

    with monkeypatch.context() as patch:
        patch.setattr(repository, "_load", outpaced)
        with pytest.raises(PantheonPersistenceUnavailable):
            reject(1)
    counts = _counts(pg)
    assert {**counts, "audit": 1} == BASELINE  # only the separately audited failure is new
    stored = repository.snapshot().candidates[(TENANT, candidate_id)]
    assert stored.status == "received" and stored.customer_distribution_allowed
    assert reject(stored.version).data["state"] == "rejected"


# ---- privileged logins -----------------------------------------------------


@pytest.mark.parametrize("privilege", [
    "ALTER ROLE {login} SUPERUSER", "ALTER ROLE {login} BYPASSRLS", "ALTER ROLE {login} CREATEROLE",
    "ALTER ROLE {login} CREATEDB", "ALTER DATABASE {login} OWNER TO {login}",
    "ALTER TABLE research.candidate OWNER TO {login}", "ALTER TABLE core.outbox OWNER TO {login}",
])
def test_privileged_login_is_refused_at_start_and_while_running(pg, privilege):
    service, repository = _service(pg.dsn)
    try:
        pg.db.execute(sql.SQL(privilege).format(login=sql.Identifier(pg.login)))
        with pytest.raises(RuntimeError):
            _repository(pg.dsn)
        with pytest.raises(PantheonPersistenceUnavailable) as caught:
            _submit("privileged", 1, "a")(service)
        assert caught.value.status == 503 and pg.login not in caught.value.detail
        with pytest.raises(PantheonPersistenceUnavailable):
            repository.snapshot()
        assert set(_counts(pg).values()) == {0}
    finally:
        pg.db.execute(sql.SQL("REASSIGN OWNED BY {} TO CURRENT_USER").format(sql.Identifier(pg.login)))


# ---- shared core tables ----------------------------------------------------


def test_candidate_and_decision_stores_keep_to_their_own_shared_rows(pg, monkeypatch):
    key, integration = "shared:same-key", replace(ADAPTER, actor_id=DECISION_ACTOR)
    service, repository = _service(pg.dsn)
    inbox, decisions = _inbox(pg.dsn, TENANT)
    event = _event(TENANT, _model_source(TENANT))
    event_id = str(uuid4())

    def receive_candidate():
        return ingest(service, integration, key, external_event_id=event_id)

    # The same actor and key on both. Neither store waits for the other's transaction.
    with ThreadPoolExecutor(1) as pool, _paused_before_commit(repository, monkeypatch) as pause:
        pending = pool.submit(receive_candidate)
        assert pause.written.wait(10)
        case, duplicate = inbox.ingest(TENANT, DECISION_ACTOR, event, key, str(uuid4()))
        assert not duplicate and not _repository(pg.dsn).snapshot().candidates
        pause.release.set()
        candidate = pending.result(30)
    case_id = case["decision_case_id"]

    owners = {"core.outbox": "aggregate_id", "core.audit_event": "resource_id"}
    for table, column in owners.items():
        assert {str(row) for row, in pg.db.execute(f"SELECT {column} FROM {table}")} == {case_id, candidate.data["id"]}
    assert set(pg.db.execute("SELECT actor_id::text, operation, idempotency_key FROM core.idempotency_record")) == {
        (DECISION_ACTOR, "ingest_decision_event", key), (DECISION_ACTOR, "ingest_research_candidate", key)}
    # Each store loads its own event and receipt only.
    state, store = repository.snapshot(), decisions.snapshot()
    assert [row.aggregate_id for row in state.outbox.values()] == [candidate.data["id"]]
    assert list(state.idempotency) == [(TENANT, DECISION_ACTOR, "ingest_research_candidate", key)]
    assert [row["aggregate_id"] for row in store.outbox.values()] == [case_id]
    assert list(store.ingest_keys) == [(TENANT, DECISION_ACTOR, key)] and not store.receipts

    # Resending either one replays it without touching a shared row.
    stored = {table: _rows(pg, table) for table in SHARED}
    assert receive_candidate().idempotency_replayed
    assert inbox.ingest(TENANT, DECISION_ACTOR, event, key, str(uuid4())) == ({**case, "status": "duplicate"}, True)
    assert {table: _rows(pg, table) for table in SHARED} == stored

    # The candidate publisher and consumer leave the decision event alone.
    foreign = "aggregate_type = 'decision_case'"
    decision_event, bus = _rows(pg, "core.outbox", foreign), LocalEventBus()
    assert OutboxPublisher(repository, bus).run_once("worker-one").processed == 1
    assert [row["aggregate_id"] for row in bus.envelopes.values()] == [candidate.data["id"]]
    with pytest.raises(ValidationError):
        PantheonIntakeEventConsumer(repository).consume(next(iter(store.outbox.values())))
    assert _rows(pg, "core.outbox", foreign) == decision_event and len(decision_event) == 1
    assert _rows(pg, "core.inbox") == set() and decisions.snapshot().outbox == store.outbox
