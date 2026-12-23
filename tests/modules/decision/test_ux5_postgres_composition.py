"""The three M05 PostgreSQL stores in one host and one database. No environment DSNs.

The single-store cases stay with test_ux5_host_registration.py, tests/modules/pantheon_intake
and tests/modules/catalog. These cases only cover what the stores do together.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
import json
import multiprocessing
import os
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from test_ux5_host_registration import _SIGNING_KEY, _post_signed
from test_ux5_persistent_composition import (
    CASES, EVENTS, PANTHEON_ACTOR, _TrustedVerifier, _event_body, _host, _runtime as _platform,
)
from test_ux5_postgres_recovery import ANALYST as STAFF, DB, OTHER, TENANT, _cluster

from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Principal
from modules.catalog import CatalogRepository
from modules.catalog.postgres_repository import PostgresCatalogRepository
from modules.decision.postgres_repository import PostgresDecisionRepository
from modules.decision.repository import InMemoryDecisionRepository
from modules.pantheon_intake import plugin
from modules.pantheon_intake.postgres_repository import PostgresPantheonRepository
from modules.pantheon_intake.repository import InMemoryRepository
from qa.test_ux_v4_catalog import catalog_snapshot
from tests.modules.pantheon_intake.conftest import candidate_body

PROPOSALS = [DB / "proposals" / name for name in (
    "ux-v5/decision/persistence.sql",
    "M05/001_pantheon_intake.sql", "ux-v5/decision/pantheon-intake-persistence.sql",
    "M05/002_portfolio_catalog.sql", "ux-v5/catalog/catalog-persistence.sql",
)]
CANDIDATES = "/api/v1/research-candidates"
INTAKE = "/api/v1/catalog/intake"
LISTINGS = "/api/v1/catalog/portfolios"
SNAPSHOT_ASSET = candidate_body(external_event_id="")["provenance_snapshot_asset_id"]
SHARED = {"core.audit_event", "core.idempotency_record", "core.outbox"}
# One login per store, so that a single store can lose its database.
LOGINS = {"decision": "m05_decision", "candidate": "m05_candidate", "catalog": "m05_catalog"}
CLASSES = {
    "decision": PostgresDecisionRepository, "candidate": PostgresPantheonRepository,
    "catalog": PostgresCatalogRepository,
}
# Only for the cases that must refuse them.
MEMORY = {"decision": InMemoryDecisionRepository, "candidate": InMemoryRepository, "catalog": CatalogRepository}
UNAVAILABLE = {
    "decision": "DECISION_PERSISTENCE_UNAVAILABLE", "candidate": "persistence_unavailable",
    "catalog": "catalog_persistence_unavailable",
}
# Every table one intake writes, besides the three shared ones.
RECEIVED = {
    "decision": {"research.decision_case"},
    "candidate": {"research.candidate", "research.candidate_evidence", "research.candidate_source_event",
                  "research.candidate_command_response"},
    "catalog": {"catalog.portfolio_snapshot", "catalog.command_response"},
}


# ---- one database ----------------------------------------------------------


@pytest.fixture(scope="module")
def cluster(request):
    used = []
    try:
        with _cluster() as uri:
            with psycopg.connect(uri, autocommit=True) as db:
                version = db.info.server_version
                assert version >= 160000
                _prepare(db)
                template = db.info.dbname
            yield SimpleNamespace(uri=uri, template=template, used=used)
    except pytest.skip.Exception:
        # A skip in the hosted job would look like a pass.
        assert os.environ.get("GITHUB_ACTIONS") != "true", "hosted verification requires PostgreSQL 16+"
        raise
    # `pytest -q` hides which cases ran, so state it for the hosted log.
    with request.config.pluginmanager.getplugin("capturemanager").global_and_fixture_disabled():
        print(f"\nUX5-DECISION-DEV-8: {len(used)} cases executed on PostgreSQL {version}")


def _prepare(db):
    for path in [*sorted((DB / "migrations").glob("*.sql")), *PROPOSALS]:
        db.execute(path.read_text())
    for login in LOGINS.values():
        db.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m05").format(
            sql.Identifier(login)))
    for tenant in (TENANT, OTHER):
        db.execute("INSERT INTO core.tenant(id, code) VALUES (%s, %s)", (tenant, tenant))
        for actor, kind in ((STAFF, "human"), (PANTHEON_ACTOR, "service")):
            db.execute(
                "INSERT INTO core.actor(tenant_id, id, subject_ref, actor_type, display_label) "
                "VALUES (%s, %s, %s, %s, 'synthetic')", (tenant, actor, actor, kind))
        policy, = db.execute(
            "INSERT INTO core.retention_policy(tenant_id, policy_code, policy_version, trigger_event) "
            "VALUES (%s, 'synthetic', 1, 'synthetic') RETURNING id", (tenant,)).fetchone()
        db.execute(
            "INSERT INTO core.object_asset(tenant_id, id, storage_key, object_version, sha256, byte_length, "
            "media_type, classification, key_ref, retention_policy_id) "
            "VALUES (%s, %s, 'synthetic', '1', %s, 1, 'application/json', 'internal', 'synthetic', %s)",
            (tenant, SNAPSHOT_ASSET, "a" * 64, policy))


@pytest.fixture
def pg(cluster, request):
    name = "m05x_" + uuid4().hex
    with psycopg.connect(cluster.uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
            sql.Identifier(name), sql.Identifier(cluster.template)))
        admin.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))
        admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(name), sql.SQL(", ").join(map(sql.Identifier, LOGINS.values()))))
    cluster.used.append(request.node.name)
    with psycopg.connect(cluster.uri, dbname=name, autocommit=True) as db:
        tables = [row for row, in db.execute(
            "SELECT format('%I.%I', schemaname, tablename) FROM pg_tables "
            "WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1")]
        yield SimpleNamespace(db=db, name=name, tables=tables, dsn=make_conninfo(cluster.uri, dbname=name))


def _state(pg):
    """Every row of every table in the database, read by the cluster owner past RLS."""
    return {(table, row) for table, row in pg.db.execute(" UNION ALL ".join(
        f"SELECT '{table}', to_jsonb(t)::text FROM {table} t" for table in pg.tables))}


def _count(rows):
    counts = {}
    for table, _ in rows:
        counts[table] = counts.get(table, 0) + 1
    return counts


# ---- one host --------------------------------------------------------------


class _Identity:
    """Test double: the bearer value names the role of one fixed staff member."""

    is_fake = False

    def authenticate(self, request):
        role, _, tenant = request.headers.get("authorization", "").removeprefix("Bearer ").partition("@")
        if not role:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        return Principal(UUID(STAFF), UUID(tenant or TENANT), "synthetic", frozenset({role}))


def _store(name, dsn, tenant=TENANT, cls=None):
    return (cls or CLASSES[name])(make_conninfo(dsn, user=LOGINS[name]), tenant, receipt_retention=timedelta(days=7))


def _host_runtime(dsn, tenant=TENANT):
    """Production mode. Shares nothing with an earlier runtime except the database."""
    runtime = _platform(_Identity())
    runtime.decision_host = _host(
        SimpleNamespace(dsn=dsn, tenant=tenant), repository=_store("decision", dsn, tenant),
        verifier=_TrustedVerifier({plugin.SYNTHETIC_PANTHEON_KEY_ID: _SIGNING_KEY}))
    runtime.pantheon_repository = _store("candidate", dsn, tenant)
    runtime.catalog_repository = _store("catalog", dsn, tenant)
    return runtime


def _client(dsn, tenant=TENANT):
    runtime = _host_runtime(dsn, tenant)
    plugin.register(runtime)
    return TestClient(create_app(runtime))


# ---- requests --------------------------------------------------------------


def _bodies():
    return {
        "decision": _event_body(), "candidate": candidate_body(external_event_id=str(uuid4())),
        "catalog": catalog_snapshot(str(uuid4()), source_version=1),
    }


ROUTES = {"decision": EVENTS, "candidate": CANDIDATES, "catalog": INTAKE}
READS = {"decision": (CASES, "analyst"), "candidate": (CANDIDATES, "analyst"), "catalog": (LISTINGS, "product_operator")}
COMMANDS = {
    "decision": ("actions", "analyst", {"action": "take", "reason": "接手合成研究案"}),
    "candidate": ("rejection", "analyst_reviewer", {"reason_code": "license", "note": "合成退回"}),
    "catalog": ("reviews", "product_operator", {
        "action": "product_verified", "reason_code": "checked", "evidence_ref": "synthetic://evidence"}),
}


def _receive(client, name, body, key="compose-intake"):
    return _post_signed(client, ROUTES[name], body, key=key)


def _command(client, name, record, key="compose-command", *, role=None):
    suffix, allowed, body = COMMANDS[name]
    return client.post(f"{READS[name][0]}/{record}/{suffix}", json=body, headers={
        "Authorization": f"Bearer {role or allowed}", "Idempotency-Key": key, "If-Match": '"1"'})


def _read(client, name, record=None, *, role=None):
    path, allowed = READS[name]
    return client.get(path if record is None else f"{path}/{record}",
                      headers={"Authorization": f"Bearer {role or allowed}"})


def _record_id(response):
    assert response.status_code == 202, response.text
    body = response.json()
    return body.get("decision_case_id") or body["id"]


def _refusal(response):
    return response.status_code, response.json()["code"]


# ---- restart ---------------------------------------------------------------


def _send(client, bodies):
    """One intake and one staff command per store. The same actor uses the same
    keys everywhere, so a key that leaked between stores would collide."""
    received = {name: _receive(client, name, body) for name, body in bodies.items()}
    records = {name: _record_id(response) for name, response in received.items()}
    commanded = {name: _command(client, name, record) for name, record in records.items()}
    return records, {
        (step, name): (row.status_code, row.headers.get("ETag"), row.headers["Idempotency-Replayed"], row.json())
        for step, responses in (("intake", received), ("command", commanded)) for name, row in responses.items()}


def _views(client, records):
    views = {}
    for name, record in records.items():
        for target in (None, record):
            response = _read(client, name, target)
            body = response.json()
            body.pop("as_of", None)  # the time of the read itself
            views[name, target is None] = response.status_code, response.headers.get("ETag"), body
    return views


def _write_then_read(dsn, bodies):
    with _client(dsn) as client:
        records, receipts = _send(client, bodies)
        return os.getpid(), records, receipts, _views(client, records)


def _only_read(dsn, records):
    with _client(dsn) as client:
        return os.getpid(), _views(client, records)


def _send_again(dsn, bodies):
    with _client(dsn) as client:
        return os.getpid(), *_send(client, bodies)


def _in_new_process(call, *args):
    """The runtime, its connections and all process memory are gone when this returns."""
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        return pool.submit(call, *args).result(timeout=180)


def test_rebuilt_host_reads_and_replays_all_three_stores(pg):
    bodies, seeded = _bodies(), _state(pg)
    writer, records, receipts, before = _in_new_process(_write_then_read, pg.dsn, bodies)
    assert {key: row[:3] for key, row in receipts.items()} == {
        ("intake", "decision"): (202, None, "false"), ("intake", "candidate"): (202, '"1"', "false"),
        ("intake", "catalog"): (202, '"1"', "false"),
        **{("command", name): (200, '"2"', "false") for name in LOGINS}}
    stored = _state(pg)
    assert seeded < stored
    counts = _count(stored - seeded)
    # Reading candidates is audited too: one list and one detail.
    assert counts.pop("core.audit_event") == 6 + 2
    assert counts == {
        **{table: 1 for tables in RECEIVED.values() for table in tables},
        "research.decision_action_response": 1, "catalog.portfolio_listing_review": 1,
        "research.candidate_command_response": 2, "catalog.command_response": 2,
        "core.idempotency_record": 6, "core.outbox": 6,
    }

    reader, after = _in_new_process(_only_read, pg.dsn, records)
    assert after == before
    for name in LOGINS:
        status, etag, detail = after[name, False]
        assert (status, etag, detail["id"], detail["version"]) == (200, '"2"', records[name], 2)
        assert [row["id"] for row in after[name, True][2]["items"]] == [records[name]]
    assert after["decision", False][2]["event"] == bodies["decision"]
    assert after["decision", False][2]["state"] == "opened"
    assert after["candidate", False][2]["state"] == "rejected"
    assert after["catalog", False][2]["listing_state"] == "pending_research"
    reread = _state(pg)
    assert stored < reread and _count(reread - stored) == {"core.audit_event": 2}

    sender, same_records, again = _in_new_process(_send_again, pg.dsn, bodies)
    assert len({writer, reader, sender, os.getpid()}) == 4 and same_records == records
    expected = {key: (status, etag, "true", body) for key, (status, etag, _, body) in receipts.items()}
    # The decision contract names the resend in the body as well.
    status, etag, replayed, body = expected["intake", "decision"]
    expected["intake", "decision"] = status, etag, replayed, {**body, "status": "duplicate"}
    assert again == expected
    # Not only equal counts: every row of every table is unchanged.
    assert _state(pg) == reread


# ---- one store loses its database ------------------------------------------


@contextmanager
def _outbox_held(pg):
    """Stop a command at its outbox row, after its business rows are written."""
    with psycopg.connect(pg.db.info.dsn) as blocker:
        blocker.execute("LOCK TABLE core.outbox IN SHARE MODE")
        yield


def _waiting_backend(pg, name):
    deadline = monotonic() + 8  # below the stores' own 10 s lock timeout
    while monotonic() < deadline:
        pids = pg.db.execute(
            "SELECT a.pid FROM pg_locks l JOIN pg_stat_activity a USING (pid) WHERE a.datname = current_database() "
            "AND a.usename = %s AND l.relation = 'core.outbox'::regclass AND NOT l.granted", (LOGINS[name],)).fetchall()
        if pids:
            (pid,), = pids
            return pid
        sleep(0.02)
    pytest.fail(f"the {name} command never reached core.outbox")


def _assert_unavailable(pg, name, response):
    assert _refusal(response) == (503, UNAVAILABLE[name]) and response.json()["retryable"] is True
    for detail in (pg.name, LOGINS[name], "longhao_m05", "psycopg", "terminating"):
        assert detail not in response.text


@pytest.mark.parametrize("lost", LOGINS)
def test_connection_cut_after_the_business_rows_leaves_no_partial_write(pg, lost):
    bodies = _bodies()
    with _client(pg.dsn) as client, ThreadPoolExecutor(1) as pool:
        for name in LOGINS.keys() - {lost}:
            _record_id(_receive(client, name, bodies[name]))
        stored = _state(pg)
        with _outbox_held(pg):
            sent = pool.submit(_receive, client, lost, bodies[lost])
            pid = _waiting_backend(pg, lost)
            written = {table for table, in pg.db.execute(
                "SELECT format('%%I.%%I', n.nspname, c.relname) FROM pg_locks l JOIN pg_class c ON c.oid = l.relation "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE l.pid = %s AND l.granted AND l.mode = 'RowExclusiveLock' AND c.relkind = 'r'", (pid,))}
            assert written & RECEIVED[lost], "the cut must come after a business row"
            assert pg.db.execute("SELECT pg_terminate_backend(%s)", (pid,)).fetchone() == (True,)
            _assert_unavailable(pg, lost, sent.result(timeout=30))
        left = _state(pg)
        assert stored <= left
        audit = [(table, json.loads(row)["outcome"]) for table, row in left - stored]
        # Only the candidate service records its failed command, in a second transaction.
        assert audit == ([("core.audit_event", "error")] if lost == "candidate" else [])
        # The same key is still a first attempt.
        retried = _receive(client, lost, bodies[lost])
        _record_id(retried)
        assert retried.headers["Idempotency-Replayed"] == "false"
    assert _count(_state(pg) - left) == {table: 1 for table in RECEIVED[lost] | SHARED}


@contextmanager
def _login_refused(pg, cluster, name):
    """PostgreSQL itself refuses this store's login. The other two are unaffected."""
    database, login = sql.Identifier(pg.name), sql.Identifier(LOGINS[name])
    with psycopg.connect(cluster.uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM {}").format(database, login))
        try:
            yield
        finally:
            admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, login))


@pytest.mark.parametrize("lost", LOGINS)
def test_unreachable_store_fails_alone_and_recovers_with_the_same_keys(pg, cluster, lost):
    bodies, others = _bodies(), [name for name in LOGINS if name != lost]
    with _client(pg.dsn) as client:
        records = {name: _record_id(_receive(client, name, body)) for name, body in bodies.items()}
        stored, fresh = _state(pg), _bodies()
        with _login_refused(pg, cluster, lost):
            for response in (
                _read(client, lost), _read(client, lost, records[lost]), _command(client, lost, records[lost]),
                _receive(client, lost, bodies[lost]), _receive(client, lost, fresh[lost], "compose-second"),
            ):
                _assert_unavailable(pg, lost, response)
            assert _state(pg) == stored
            # The remaining stores go on, and nothing of theirs waits for the lost one.
            for name in others:
                response = _command(client, name, records[name])
                assert (response.status_code, response.headers["ETag"]) == (200, '"2"')
            meanwhile = _state(pg)
            tables = {table for table, _ in meanwhile ^ stored}
            assert not tables & RECEIVED[lost] and _count(meanwhile - stored)["core.outbox"] == 2
        replayed = _receive(client, lost, bodies[lost])
        assert replayed.headers["Idempotency-Replayed"] == "true" and _record_id(replayed) == records[lost]
        assert _state(pg) == meanwhile
        response = _command(client, lost, records[lost])
        assert (response.status_code, response.headers["ETag"], response.headers["Idempotency-Replayed"]) == (
            200, '"2"', "false")


# ---- registration ----------------------------------------------------------


def _install(runtime, name, store):
    if name == "decision":
        # The decision store reaches M05 inside its host.
        runtime.decision_host = replace(runtime.decision_host, repository=store)
    else:
        setattr(runtime, {"candidate": "pantheon_repository", "catalog": "catalog_repository"}[name], store)


def _without_declaration(name, dsn):
    """The real store on the real database, minus its trust declaration."""
    return _store(name, dsn, cls=type("Undeclared", (CLASSES[name],), {"is_fake": None}))


@pytest.mark.parametrize("fault", ["missing", "memory", "undeclared"])
@pytest.mark.parametrize("name", LOGINS)
def test_one_missing_or_untrusted_store_mounts_nothing(pg, name, fault, tmp_path, monkeypatch):
    sqlite = tmp_path / "forbidden.sqlite"
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", str(sqlite))
    seeded, runtime = _state(pg), _host_runtime(pg.dsn)
    _install(runtime, name, {
        "missing": lambda: None, "memory": MEMORY[name], "undeclared": lambda: _without_declaration(name, pg.dsn),
    }[fault]())
    with pytest.raises(RuntimeError, match="PostgreSQL repository" if name == "decision" else "trusted"):
        plugin.register(runtime)
    assert not runtime.routers and existing_world(runtime) is None and not sqlite.exists()
    with TestClient(create_app(runtime)) as client:
        for store, body in _bodies().items():
            assert _receive(client, store, body).status_code == 404
            assert _read(client, store).status_code == 404
    assert _state(pg) == seeded
    # The refusal was about that one store: the same runtime registers once it is back.
    _install(runtime, name, _store(name, pg.dsn))
    plugin.register(runtime)
    assert len(runtime.routers) == 3 and existing_world(runtime) is None


@pytest.mark.parametrize("name", ["candidate", "catalog"])
def test_store_bound_to_another_tenant_serves_and_writes_nothing(pg, name):
    """Registration compares only the decision store's tenant. These two refuse per request."""
    seeded, runtime = _state(pg), _host_runtime(pg.dsn)
    _install(runtime, name, _store(name, pg.dsn, OTHER))
    plugin.register(runtime)
    with TestClient(create_app(runtime)) as client:
        assert _refusal(_receive(client, name, _bodies()[name])) == (403, "tenant_mismatch")
    assert _state(pg) == seeded


# ---- refused callers -------------------------------------------------------


def test_refused_callers_change_no_record_in_any_store(pg):
    bodies = _bodies()
    with _client(pg.dsn) as client:
        records = {name: _record_id(_receive(client, name, body)) for name, body in bodies.items()}
        stored, fresh = _state(pg), _bodies()
        for name in LOGINS:
            # Signed with the development secret: neither a new event nor a resend gets in.
            for body, key in ((fresh[name], "compose-forged"), (bodies[name], "compose-intake")):
                forged = _post_signed(client, ROUTES[name], body, key=key, secret=plugin.SYNTHETIC_PANTHEON_SECRET)
                assert _refusal(forged) == (401, "INTEGRATION_SIGNATURE_INVALID")
            # A staff login is not a signature.
            assert client.post(ROUTES[name], json=fresh[name], headers={
                "Authorization": "Bearer analyst", "Idempotency-Key": "compose-forged"}).status_code == 401
            # The right role, but in another tenant.
            role = f"{READS[name][1]}@{OTHER}"
            crossed = [_read(client, name, role=role), _read(client, name, records[name], role=role),
                       _command(client, name, records[name], role=f"{COMMANDS[name][1]}@{OTHER}")]
            if name == "decision":  # an empty inbox instead of a refusal, as before
                assert crossed[0].status_code == 200 and crossed.pop(0).json()["items"] == []
                assert [_refusal(row) for row in crossed] == [(404, "DECISION_CASE_NOT_FOUND")] * 2
            else:
                assert [_refusal(row) for row in crossed] == [(403, "PRINCIPAL_NOT_ALLOWED")] * 3
        assert _state(pg) == stored
        # The right tenant, but a role without this permission.
        for name in LOGINS:
            refused = [_read(client, name, role="finance"), _read(client, name, records[name], role="finance"),
                       _command(client, name, records[name], role="finance")]
            assert [row.status_code for row in refused] == [403] * 3
        after = _state(pg)
        assert stored <= after
        added = [(table, json.loads(row)["outcome"]) for table, row in after - stored]
        # Candidates and the catalogue record each refusal. Nothing else moved.
        assert added == [("core.audit_event", "denied")] * 6
        # The records are still at version 1 and accept the permitted command.
        for name, record in records.items():
            assert _command(client, name, record).headers["ETag"] == '"2"'


def test_other_tenants_host_on_the_same_database_sees_none_of_the_records(pg):
    bodies = _bodies()
    with _client(pg.dsn) as client:
        records = {name: _record_id(_receive(client, name, body)) for name, body in bodies.items()}
    stored = _state(pg)
    with _client(pg.dsn, OTHER) as client:
        for name, record in records.items():
            listing = _read(client, name, role=f"{READS[name][1]}@{OTHER}")
            assert listing.status_code == 200 and listing.json()["items"] == []
            assert _read(client, name, record, role=f"{READS[name][1]}@{OTHER}").status_code == 404
            assert _command(client, name, record, role=f"{COMMANDS[name][1]}@{OTHER}").status_code == 404
        # The same events and keys are that tenant's own records.
        theirs = {name: _receive(client, name, body) for name, body in bodies.items()}
        for name, response in theirs.items():
            assert _record_id(response) != records[name] and response.headers["Idempotency-Replayed"] == "false"
    after = _state(pg)
    assert stored < after and {json.loads(row)["tenant_id"] for _, row in after - stored} == {OTHER}
