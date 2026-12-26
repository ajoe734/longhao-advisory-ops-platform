"""UC-21-D/E/F across fresh interpreters, using DEV-20's proposal registry and issuer."""
import multiprocessing
import os
import re
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from database.tools.verify_database import numbered_migrations
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.types import Command, PlatformError
from modules.recovery.composition import configure_trusted_governance
from modules.recovery.postgres_repository import PostgresConfig
from modules.recovery.sources import CaseGrant
from test_ux5_governance_composition import (
    CHECKER, CONTRACT, OWNER, REVIEWER, auth, local_state, official_config, post,
    without_governance_events,
)
# scripts/recovery_governance_drill.py still builds its configuration from these names.
from test_ux5_privacy_requests import catalog as privacy_catalog
from test_ux5_security_incident import catalog as incident_catalog
from test_ux5_trusted_governance import NativeSources, bootstrap, mounted
from test_ux5_vendor_governance import catalog as vendor_catalog
from tests.modules.audit.verify_population_schema import binaries

SCHEMA = numbered_migrations()


@pytest.fixture
def proposal_config(tmp_path, incident_catalog, privacy_catalog, vendor_catalog):
    """The drill script's name for the official configuration, now that the events are registered."""
    return PlatformConfig(environment="test")

OTHER = UUID(int=202621)
APP = "recovery_test"


class Cases(NativeSources):
    """Only the source projections and the independent authority survive restart."""

    def __init__(self, originals=None, version=0):
        super().__init__()
        if originals:
            self.incident.facts, self.privacy.original, self.vendor.source, self.vendor.terms = originals
            facts, original, scope, _ = originals
            self.grants.clear()
            cases = []
            for (root, _, name, module, _), uid, body in zip(self.cases, (
                facts.incident_id, original.request_id, scope.engagement_id,
            ), (
                {"action": "assess", "digest": facts.digest},
                {"action": "receive"},
                {"action": "submit", "scope_digest": scope.digest},
            ), strict=True):
                cases.append((root, uid, name, module, body))
                self.grant(name, uid, "view", body["action"])
            self.cases = tuple(cases)
        self.versions = {uid: version for _, uid, *_ in self.cases}

    @property
    def originals(self):
        return self.incident.facts, self.privacy.original, self.vendor.source, self.vendor.terms

    def resolve(self, tenant_id, actor_id, aggregate, uid, action):
        for actor, case, permission in self.grants:
            if (actor.tenant_id, actor.actor_id, case, permission) == (tenant_id, actor_id, uid, action):
                return CaseGrant(actor, aggregate, uid, action, self.versions[uid])

    def check_effects(self):
        assert not self.incident.external_calls and not self.vendor.external_actions
        assert not self.privacy.calls and not self.incident.lookups and not self.vendor.lookups


def _memory(config, originals, version):
    cases = Cases(originals, version)
    runtime = bootstrap(config)
    configure_trusted_governance(runtime, cases.adapters())
    results = []
    with mounted(runtime) as client:
        for root, uid, name, module, body in cases.cases:
            response = post(client, f"{root}/{uid}", auth(name), body)
            actor = PERSONAS_BY_KEY[name].principal()
            cmd = Command(module.COMMAND, module.AGGREGATE, uid, 0, "original-key", body)
            row = runtime.store.aggregate(SYNTHETIC_TENANT_ID, module.AGGREGATE, uid)
            receipt = runtime.store.receipt(cmd, actor)
            results.append((response.status_code, response.headers.get("idempotency-replayed"),
                            row.version if row else None, receipt.version if receipt else None))
    cases.check_effects()
    return results


def process(operation, *args):
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as worker:
        return worker.submit(operation, *args).result(timeout=90)


def test_memory_restart_loses_state_and_receipts(official_config):
    originals = Cases().originals
    assert process(_memory, official_config, originals, 0) == [(200, "false", 1, 1)] * 3
    assert process(_memory, official_config, originals, 1) == [(403, None, None, None)] * 3


class SyntheticChain:
    """Only the synthetic chain port may resolve the previous audit hash."""

    @staticmethod
    def lock_prior_hash(db, tenant):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(tenant),))
        return db.execute("SELECT core.synthetic_prior()").fetchone()[0]


def storage(root, user=APP):
    return PostgresConfig(make_conninfo(host=str(root), dbname="postgres", user=user), SyntheticChain())


@contextmanager
def persistent(config, cases, root, user=APP, tenant=SYNTHETIC_TENANT_ID):
    runtime = bootstrap(config)
    if tenant != SYNTHETIC_TENANT_ID:
        issue = runtime.authenticator.authenticate
        runtime.authenticator.authenticate = lambda request: replace(issue(request), tenant_id=tenant)
        cases.grants = {(replace(actor, tenant_id=tenant), uid, action) for actor, uid, action in cases.grants}
        cases.privacy.original = replace(cases.privacy.original, tenant_id=tenant)
    configure_trusted_governance(runtime, cases.adapters(), persistence=storage(root, user))
    touches = []

    def forbidden(*args, **kwargs):
        touches.append(True)
        raise AssertionError("governance must never consult the runtime store")

    for method in ("aggregate", "receipt", "execute", "record_denial"):
        setattr(runtime.store, method, forbidden)
    with mounted(runtime) as client:
        yield client
    assert not touches and not runtime.store.outbox() and not runtime.store.audits()
    cases.check_effects()


def unavailable(response):
    assert response.status_code == 503
    assert response.json()["code"] == "GOVERNANCE_PERSISTENCE_UNAVAILABLE"
    assert "idempotency-replayed" not in response.headers
    assert APP not in response.text and "synthetic fault" not in response.text


def denied(response):
    assert response.status_code == 403 and "version" not in response.json()
    assert "idempotency-replayed" not in response.headers


def test_configured_store_unavailable_never_uses_memory(tmp_path, official_config):
    cases = Cases()
    with persistent(official_config, cases, tmp_path) as client:
        for root, uid, name, _, body in cases.cases:
            path = f"{root}/{uid}"
            assert post(client, path, {}, body).status_code == 401
            unavailable(client.get(path, headers=auth(name)))
            unavailable(post(client, path, auth(name), body))
        for index, suffix in [(0, "/investigation"), (0, f"/notices/{uuid4()}"), (1, "/case"),
                              (2, "/eligible?revision=1&digest=" + "a" * 64)]:
            root, uid, name, *_ = cases.cases[index]
            unavailable(client.get(f"{root}/{uid}{suffix}", headers=auth(name)))
    runtime = bootstrap(official_config)
    for invalid in (PostgresConfig("", SyntheticChain()), PostgresConfig(" ", None), False):
        with pytest.raises(PlatformError, match="GOVERNANCE_PERSISTENCE_INVALID"):
            configure_trusted_governance(runtime, cases.adapters(), persistence=invalid)


@pytest.fixture
def engine():
    pg = binaries()
    if not pg:
        pytest.skip("PostgreSQL 16+ executables missing")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="ops22-") as root:
        data = Path(root) / "data"
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8",
                        "--no-locale"], env=env, capture_output=True, check=True)
        yield pg, env, root, data


def offline_sql(engine, *scripts, errors=()):
    """Single-user catalog probes only. Keep a separate command boundary per file."""
    pg, env, _, data = engine
    script = "\n\n".join("\n".join(line for line in part.splitlines() if line.strip()) for part in scripts)
    run = subprocess.run([pg / "postgres", "--single", "-j", "-D", data, "-c", "log_min_messages=notice",
                          "-c", "shared_memory_type=mmap",
                          "-c", "dynamic_shared_memory_type=mmap", "postgres"], env=env, input=script + "\n\n",
                         text=True, capture_output=True, check=True)
    failures = re.findall(r"\b(?:ERROR|FATAL|PANIC):\s+(.+)", run.stderr)
    assert failures == list(errors), failures
    return run.stderr


def test_offline_numbered_install(engine):
    # Same relation and columns selected by the repository after SET LOCAL ROLE.
    offline_sql(engine, *(path.read_text() for path in SCHEMA), """
        SET ROLE longhao_m14;
        SELECT tenant_id,aggregate_type,aggregate_id,version,state,response,receipt_id,event_id
        FROM recovery.governance_revision;
    """)


@pytest.fixture
def cluster(request, capsys):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("multi-connection PostgreSQL requires the authorized hosted workflow")
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    assert os.environ.get("GITHUB_JOB") == "contracts-and-documentation"
    yield from hosted_recovery_cluster(request, capsys)


def hosted_recovery_cluster(request, capsys):
    """Shared disposable schema. Individual suites retain their own hosted job gates."""
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    assert os.environ.get("GITHUB_JOB") in ("contracts-and-documentation", "database-runtime-and-isolation")
    pg, env, root, data = request.getfixturevalue("engine")
    ctl = [pg / "pg_ctl", "-D", data, "-w"]
    subprocess.run([*ctl, "start", "-l", Path(root) / "log", "-o", f"-h '' -k {root}"], env=env, check=True)
    try:
        with psycopg.connect(host=root, user="postgres", dbname="postgres", autocommit=True) as admin:
            for path in SCHEMA:
                admin.execute(path.read_text())
            admin.execute("""
                CREATE ROLE recovery_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
                CREATE ROLE other_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10;
                CREATE FUNCTION core.synthetic_prior() RETURNS text LANGUAGE sql SECURITY DEFINER
                    SET search_path=pg_catalog AS $$
                        SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                        ORDER BY created_at DESC,id DESC LIMIT 1
                    $$;
                CREATE FUNCTION core.synthetic_fault() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'synthetic fault'; END $$;
            """)
            for tenant in (SYNTHETIC_TENANT_ID, OTHER):
                admin.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, str(tenant)))
                for name in (OWNER, CONTRACT, REVIEWER, CHECKER):
                    admin.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                                     VALUES (%s,%s,%s,'human','synthetic')""", (tenant, PERSONAS_BY_KEY[name].id, name))
            with capsys.disabled():
                print(f"OPS-22 {request.node.name} PG {admin.info.server_version} through {SCHEMA[-1].name}, "
                      "recovery_test / longhao_m14")
            yield root, admin
    finally:
        subprocess.run([*ctl, "-m", "fast", "stop"], env=env, check=True)


def counts(db):
    return db.execute("""
        SELECT (SELECT count(*) FROM recovery.governance_revision),
               (SELECT count(*) FROM core.idempotency_record),
               (SELECT count(*) FROM core.audit_event WHERE outcome='success'),
               (SELECT count(*) FROM core.outbox)
    """).fetchone()


def _postgres(config, originals, version, socket):
    cases = Cases(originals, version)
    saved = {}
    with persistent(config, cases, socket) as client:
        for root, uid, name, module, body in cases.cases:
            path = f"{root}/{uid}"
            response = post(client, path, auth(name), body)
            assert response.status_code == 200, response.text
            assert response.headers["idempotency-replayed"] == ("true" if version else "false")
            assert response.json()["version"] == 1
            cases.versions[uid] = 1
            view = client.get(path, headers=auth(name))
            assert view.status_code == 200 and view.json()["version"] == 1
            saved[uid] = response.json(), view.json(), UUID(response.headers["x-correlation-id"])
    return saved


def _historical_privacy(config, originals, socket):
    cases = Cases(originals)
    root, uid, name, _, body = cases.cases[1]
    cases.versions[uid] = 2
    path = f"{root}/{uid}"
    with persistent(config, cases, socket) as client:
        view = client.get(path, headers=auth(name))
        assert view.status_code == 200 and view.json()["version"] == 2
        original = post(client, path, auth(name), body)
        assert original.status_code == 200 and original.headers["idempotency-replayed"] == "true"
        assert client.get(path, headers=auth(name)).json() == view.json()
        return original.json()


def evidence(db):
    # Retain raw JSON text, including receipt expiry at infinity, and all audit outcomes.
    return {name: db.execute(sql.SQL("SELECT to_jsonb(t)::text FROM {} t ORDER BY 1").format(
                sql.Identifier(*name.split(".")))).fetchall()
            for name in ("recovery.governance_revision", "core.idempotency_record", "core.audit_event", "core.outbox")}


def test_postgres_restart_and_authority(cluster, official_config):
    socket, db = cluster
    cases = Cases()
    first = process(_postgres, official_config, cases.originals, 0, socket)
    assert counts(db) == (3,) * 4
    replay = process(_postgres, official_config, cases.originals, 1, socket)
    assert counts(db) == (3,) * 4
    for _, uid, name, module, body in cases.cases:
        assert replay[uid][:2] == first[uid][:2]
        assert db.execute("""
            SELECT g.version, a.action, a.actor_id, a.classification, o.event_type, o.sequence_no, o.correlation_id,
                   o.payload, r.idempotency_key, g.xmin=a.xmin AND a.xmin=o.xmin AND o.xmin=r.xmin
            FROM recovery.governance_revision g
            JOIN core.audit_event a ON (a.tenant_id,a.id)=(g.tenant_id,g.audit_id)
            JOIN core.outbox o ON (o.tenant_id,o.event_id)=(g.tenant_id,g.event_id)
            JOIN core.idempotency_record r ON (r.tenant_id,r.id)=(g.tenant_id,g.receipt_id)
            WHERE g.tenant_id=%s AND g.aggregate_type=%s AND g.aggregate_id=%s
              AND o.aggregate_id=a.resource_id AND a.resource_id=g.aggregate_id AND o.aggregate_version=g.version
              AND o.aggregate_type=g.aggregate_type AND a.correlation_id=o.correlation_id
              AND r.actor_id=a.actor_id AND r.operation=a.action AND o.payload=g.response
        """, (SYNTHETIC_TENANT_ID, module.AGGREGATE, uid)).fetchall() == [
            (1, module.COMMAND, PERSONAS_BY_KEY[name].id, "personal" if name == OWNER else "internal",
             module.EVENT, 1, first[uid][2], {k: v for k, v in first[uid][0].items() if k in ("action", "status")},
             "original-key", True)
        ]

    with persistent(official_config, cases, socket) as client:
        for root, uid, name, module, body in cases.cases:
            path = f"{root}/{uid}"

            denied(post(client, path, auth(name), body))  # The independent journal still claims v0.
            cases.versions[uid] = 1
            assert post(client, path, auth(name), body, version=1).status_code == 409
            assert post(client, path, auth(name), body, key="stale-key").status_code == 412
            denied(post(client, path, auth(CHECKER), body))
            cases.grants.remove((PERSONAS_BY_KEY[name].principal(), uid, body["action"]))
            denied(post(client, path, auth(name), body))
            cases.grant(name, uid, body["action"])
            db.execute("UPDATE core.actor SET enabled=false WHERE tenant_id=%s AND id=%s",
                       (SYNTHETIC_TENANT_ID, PERSONAS_BY_KEY[name].id))
            denied(post(client, path, auth(name), body))
            db.execute("UPDATE core.actor SET enabled=true WHERE tenant_id=%s AND id=%s",
                       (SYNTHETIC_TENANT_ID, PERSONAS_BY_KEY[name].id))
        assert counts(db) == (3,) * 4
        assert db.execute("SELECT count(*) FROM core.audit_event WHERE outcome='denied'").fetchone() == (12,)

        root, uid, name, _, body = cases.cases[1]
        path = f"{root}/{uid}"
        cases.grant(name, uid, "refresh")
        assert post(client, path, auth(name), {"action": "refresh"}).status_code == 409
        newer = post(client, path, auth(name), {"action": "refresh"}, version=1, key="refresh-key")
        assert newer.status_code == 200 and newer.json()["version"] == 2
        cases.versions[uid] = 2
        historical = post(client, path, auth(name), body)
        assert historical.headers["idempotency-replayed"] == "true" and historical.json() == first[uid][0]
        assert client.get(path, headers=auth(name)).json()["version"] == 2
        assert counts(db) == (4,) * 4
        original_read = cases.privacy.read

        def revoke_after_read(*args):
            original = original_read(*args)
            cases.grants.clear()
            return original

        cases.privacy.read = revoke_after_read
        denied(post(client, path, auth(name), body))
        assert counts(db) == (4,) * 4

    before = evidence(db)
    assert process(_historical_privacy, official_config, cases.originals, socket) == first[uid][0]
    assert evidence(db) == before


def test_tenant_isolation_and_database_role(cluster, official_config):
    socket, db = cluster
    cases = Cases()
    root, uid, name, _, body = cases.cases[1]
    path = f"{root}/{uid}"
    for tenant in (SYNTHETIC_TENANT_ID, OTHER):
        sources = Cases(cases.originals)
        with persistent(official_config, sources, socket, tenant=tenant) as client:
            assert client.get(path, headers=auth(name)).status_code == 404
            response = post(client, path, auth(name), body)
            assert response.status_code == 200 and response.headers["idempotency-replayed"] == "false"
            sources.versions[uid] = 1
            assert post(client, path, auth(name), body).headers["idempotency-replayed"] == "true"
        with psycopg.connect(storage(socket).dsn) as reader:
            reader.execute("SET LOCAL ROLE longhao_m14")
            reader.execute("SELECT set_config('app.tenant_id',%s,true)", (str(tenant),))
            assert reader.execute("""
                SELECT tenant_id, aggregate_id, state->'origin'->>'tenant_id' FROM recovery.governance_revision
            """).fetchall() == [(tenant, uid, str(tenant))]
            assert reader.execute("SELECT tenant_id,actor_id,idempotency_key FROM core.idempotency_record").fetchall() == [
                (tenant, PERSONAS_BY_KEY[name].id, "original-key")]
            assert reader.execute("SELECT tenant_id FROM core.outbox").fetchall() == [(tenant,)]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                reader.execute("UPDATE recovery.governance_revision SET version=2")
    assert counts(db) == (2,) * 4
    cases.versions[uid] = 1
    for role in ("postgres", "other_test"):
        with persistent(official_config, cases, socket, user=role) as client:
            unavailable(client.get(path, headers=auth(name)))
            unavailable(post(client, path, auth(name), body))
    db.execute("REVOKE SELECT (state) ON recovery.governance_revision FROM longhao_m14")
    with persistent(official_config, cases, socket) as client:
        unavailable(client.get(path, headers=auth(name)))
    assert counts(db) == (2,) * 4


@pytest.mark.parametrize("drift", [
    "ALTER TABLE recovery.governance_revision NO FORCE ROW LEVEL SECURITY",
    "ALTER POLICY tenant_isolation ON recovery.governance_revision TO PUBLIC",
    "ALTER POLICY tenant_isolation ON recovery.governance_revision TO longhao_m10",
    "ALTER POLICY tenant_isolation ON recovery.governance_revision WITH CHECK (true)",
])
def test_force_rls_and_tenant_policy_required(cluster, official_config, drift):
    socket, db = cluster
    cases = Cases()
    root, uid, name, _, body = cases.cases[1]
    with persistent(official_config, cases, socket) as client:
        path = f"{root}/{uid}"
        assert post(client, path, auth(name), body).status_code == 200
        cases.versions[uid] = 1
        before = evidence(db)
        db.execute(drift)
        unavailable(client.get(path, headers=auth(name)))
        unavailable(post(client, path, auth(name), body))
        assert evidence(db) == before


def test_competing_connections(cluster, official_config):
    socket, db = cluster
    cases = Cases()
    root, uid, name, module, body = cases.cases[1]
    path = f"{root}/{uid}"
    cases.grant(name, uid, "refresh")

    class Journal:
        def __getitem__(self, case):
            # A synthetic authority observing only committed success evidence.
            return db.execute("""
                SELECT count(*) FROM core.audit_event
                WHERE tenant_id=%s AND resource_id=%s AND action=%s AND outcome='success'
            """, (SYNTHETIC_TENANT_ID, case, module.COMMAND)).fetchone()[0]

    cases.versions = Journal()
    with persistent(official_config, cases, socket) as left, persistent(official_config, cases, socket) as right, \
            ThreadPoolExecutor(2) as pool:

        def compete(payload, version, keys):
            start = Barrier(2, timeout=10)

            def submit(client, key):
                start.wait()
                return post(client, path, auth(name), payload, key=key, version=version)

            # Keep both real backends in flight until their lock waits are observable.
            with psycopg.connect(host=socket, user="postgres", dbname="postgres") as blocker:
                blocker.execute("LOCK TABLE recovery.governance_revision IN ACCESS EXCLUSIVE MODE")
                writers = [pool.submit(submit, client, key) for client, key in zip((left, right), keys, strict=True)]
                end = time.monotonic() + 7
                while db.execute("""SELECT count(DISTINCT pid) FROM pg_stat_activity
                                    WHERE usename=%s AND wait_event_type='Lock'""", (APP,)).fetchone()[0] < 2:
                    assert time.monotonic() < end, "did not observe two concurrent writers"
                    time.sleep(.02)
            return [writer.result(timeout=20) for writer in writers]

        same = compete(body, 0, ("same-key", "same-key"))
        assert [r.status_code for r in same] == [200, 200] and same[0].json() == same[1].json()
        assert {r.headers["idempotency-replayed"] for r in same} == {"true", "false"}
        assert counts(db) == (1,) * 4
        different = compete({"action": "refresh"}, 1, ("writer-a", "writer-b"))
        assert sorted(r.status_code for r in different) == [200, 412]
        assert counts(db) == (2,) * 4
        assert db.execute("SELECT sequence_no FROM core.outbox ORDER BY sequence_no").fetchall() == [(1,), (2,)]


def test_one_open_vendor_case_per_service_across_connections(cluster, official_config):
    socket, db = cluster
    cases = Cases()
    root, first, name, _, _ = cases.cases[2]
    second, scope = uuid4(), cases.vendor.source
    scopes = {first: scope, second: replace(scope, engagement_id=second)}
    terms = {uid: replace(cases.vendor.terms, engagement_id=uid, scope_digest=row.digest, assessment_id=uuid4())
             for uid, row in scopes.items()}
    cases.vendor.scope = lambda tenant, uid: scopes[uid]
    cases.vendor.assessment = lambda tenant, uid, digest: terms[uid]
    cases.versions[second] = 0
    cases.grant(name, second, "view", "submit")

    def submit(client, uid):
        return post(client, f"{root}/{uid}", auth(name), {"action": "submit", "scope_digest": scopes[uid].digest},
                    key=f"submit:{uid}")

    with persistent(official_config, cases, socket) as left, persistent(official_config, cases, socket) as right, \
            ThreadPoolExecutor(2) as pool:
        # Hold both writers at their first insert or at the service lock before either can commit.
        with psycopg.connect(host=socket, user="postgres", dbname="postgres") as blocker:
            blocker.execute("LOCK TABLE core.audit_event IN ACCESS EXCLUSIVE MODE")
            writers = [pool.submit(submit, client, uid) for client, uid in ((left, first), (right, second))]
            end = time.monotonic() + 7
            while db.execute("""SELECT count(DISTINCT pid) FROM pg_stat_activity
                                WHERE usename=%s AND wait_event_type='Lock'""", (APP,)).fetchone()[0] < 2:
                assert time.monotonic() < end, "did not observe two concurrent writers"
                time.sleep(.02)
        seen = {uid: writer.result(timeout=20) for uid, writer in zip((first, second), writers, strict=True)}
        kept, refused = sorted(seen, key=lambda uid: seen[uid].status_code)
        assert seen[kept].status_code == 200, seen[kept].text
        assert (seen[refused].status_code, seen[refused].json()["code"]) == (409, "VENDOR_SERVICE_ALREADY_ENGAGED")
        assert counts(db) == (1,) * 4

        cases.versions[kept] = 1
        view = left.get(f"{root}/{refused}", headers=auth(name)).json()
        assert (view["status"], view["version"], view["allowed_actions"]) == ("new", 0, [])
        assert str(kept) in submit(left, refused).json()["detail"]
        assert submit(right, kept).headers["idempotency-replayed"] == "true"

        scopes[refused] = replace(scopes[refused], service_id=uuid4())
        terms[refused] = replace(terms[refused], scope_digest=scopes[refused].digest)
        assert submit(right, refused).status_code == 200
        assert counts(db) == (2,) * 4


def test_failure_at_each_write_and_commit(cluster, official_config):
    socket, db = cluster
    cases = Cases()
    with persistent(official_config, cases, socket) as client:
        for table in ("core.audit_event", "core.outbox", "core.idempotency_record",
                      "recovery.governance_revision", "commit"):
            if table == "commit":
                db.execute("""CREATE CONSTRAINT TRIGGER fault AFTER INSERT ON recovery.governance_revision
                              DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()""")
                target = sql.Identifier("recovery", "governance_revision")
            else:
                target = sql.Identifier(*table.split("."))
                db.execute(sql.SQL("""CREATE TRIGGER fault AFTER INSERT ON {}
                                      FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()""").format(target))
            try:
                for root, uid, name, _, body in cases.cases:
                    unavailable(post(client, f"{root}/{uid}", auth(name), body))
                    assert counts(db) == (0,) * 4
            finally:
                db.execute(sql.SQL("DROP TRIGGER fault ON {}").format(target))
        for root, uid, name, _, body in cases.cases:
            result = post(client, f"{root}/{uid}", auth(name), body)
            assert result.status_code == 200 and result.headers["idempotency-replayed"] == "false"
        assert counts(db) == (3,) * 4

        # A trigger can suppress an insert without raising an SQL error. A failed
        # update must leave the existing version and its original receipt intact.
        db.execute("""
            CREATE FUNCTION core.omit_event() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RETURN NULL; END $$;
            CREATE TRIGGER omit BEFORE INSERT ON core.outbox FOR EACH ROW EXECUTE FUNCTION core.omit_event();
        """)
        root, uid, name, _, body = cases.cases[1]
        path = f"{root}/{uid}"
        cases.versions[uid] = 1
        cases.grant(name, uid, "refresh")
        unavailable(post(client, path, auth(name), {"action": "refresh"}, version=1, key="refresh-key"))
        assert client.get(path, headers=auth(name)).json()["version"] == 1
        assert post(client, path, auth(name), body).headers["idempotency-replayed"] == "true"
        assert counts(db) == (3,) * 4


def test_unregistered_events_rollback(cluster, tmp_path):
    socket, db = cluster
    cases = Cases()
    with persistent(without_governance_events(tmp_path), cases, socket) as client:
        for root, uid, name, _, body in cases.cases:
            response = post(client, f"{root}/{uid}", auth(name), body)
            assert response.status_code == 500 and response.json()["code"] == "EVENT_CONTRACT_NOT_REGISTERED"
            assert counts(db) == (0,) * 4
