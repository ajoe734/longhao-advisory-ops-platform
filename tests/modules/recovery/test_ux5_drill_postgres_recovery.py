"""UC-21-G cross-process PostgreSQL 16 recovery, tx faults, concurrency, and G17 verification."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import multiprocessing
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest
from fastapi.testclient import TestClient

from database.tools.verify_database import ROOT, numbered_migrations
from longhao_platform.app import PlatformRuntime
from longhao_platform.bus import CommandBus
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_seed import run as seed_world
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.recovery import synthetic_drill
from modules.recovery.drill import RecoveryDrills
from modules.recovery.drill_ports import Targets
from modules.recovery.drill_postgres_repository import PostgresDrillRepository
from modules.recovery.postgres_repository import PostgresConfig
from modules.recovery.synthetic import DRILL_DUTIES, Duties
from modules.recovery.synthetic_drill import SyntheticDrills

PROPOSAL_UP = (ROOT / "proposals/ux-v5/ops/drill-persistence.up.sql").read_text(encoding="utf-8")
SCHEMA = numbered_migrations()
APP = "drill_app_test"
HANDLER, SUPERVISOR, VERIFIER, OUTSIDER = "platform-admin", "compliance-supervisor", "finance-checker", "sales"
OTHER_TENANT = UUID(int=202628)
BASE = "/api/v1/operations/recovery-drills"


class _SyntheticChain:
    @staticmethod
    def lock_prior_hash(db, tenant):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(tenant),))
        return db.execute("SELECT core.synthetic_prior()").fetchone()[0]


def _auth(who):
    return {"Authorization": PERSONAS_BY_KEY[who].authorization}


def _send(client, uid, who, action, *, version, key, **fields):
    return client.post(
        f"{BASE}/{uid}/actions",
        json={"action": action, **fields},
        headers={**_auth(who), "If-Match": f'"{version}"', "Idempotency-Key": key},
    )


@contextmanager
def _pg16_cluster():
    with TemporaryDirectory(prefix="drill-pg16-") as root:
        try:
            import pgserver
        except ImportError:
            bins = [p.parent for p in Path("/usr/lib/postgresql").glob("*/bin/initdb")
                    if int(p.parents[1].name) == 16]
            if not bins or os.geteuid() == 0:
                pytest.fail("NOT RUN: requires a disposable PostgreSQL 16 binary or pgserver")
            pg_bin = sorted(bins)[-1]
            data = Path(root) / "data"
            env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
            env["LC_ALL"] = "C"
            subprocess.run(
                [pg_bin / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-locale"],
                env=env, capture_output=True, check=True,
            )
            ctl = [pg_bin / "pg_ctl", "-D", data, "-w"]
            subprocess.run([*ctl, "-o", f"-h '' -k {root}", "-l", str(Path(root) / "log"), "start"],
                           env=env, check=True)
            try:
                yield make_conninfo(host=root, user="postgres", dbname="postgres")
            finally:
                subprocess.run([*ctl, "-m", "fast", "stop"], env=env, check=True)
        else:
            with pgserver.get_server(str(Path(root) / "data"), cleanup_mode="delete") as server:
                yield server.get_uri()


@pytest.fixture(scope="module")
def cluster():
    with _pg16_cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version // 10000 == 16, f"expected PG 16, got {db.info.server_version}"
            for path in SCHEMA:
                db.execute(path.read_text(encoding="utf-8"))
            db.execute(PROPOSAL_UP)
            db.execute("""
                CREATE ROLE drill_app_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
                CREATE ROLE drill_other_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10;
                CREATE FUNCTION core.synthetic_prior() RETURNS text LANGUAGE sql SECURITY DEFINER
                    SET search_path=pg_catalog AS $$
                        SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                        ORDER BY created_at DESC,id DESC LIMIT 1
                    $$;
                CREATE FUNCTION core.synthetic_fault() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'synthetic fault'; END $$;
            """)
            for tenant in (TENANT, OTHER_TENANT):
                db.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, str(tenant)))
                for name in (HANDLER, SUPERVISOR, VERIFIER, OUTSIDER):
                    db.execute(
                        """INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                           VALUES (%s,%s,%s,'human','synthetic')""",
                        (tenant, PERSONAS_BY_KEY[name].id, name),
                    )
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster, capsys):
    uri, template = cluster
    name = "drill_pg_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as root:
        root.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    admin_dsn = make_conninfo(uri, dbname=name)
    app_dsn = make_conninfo(uri, user=APP, dbname=name)
    wrong_dsn = make_conninfo(uri, user="drill_other_test", dbname=name)
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        assert admin.info.server_version // 10000 == 16
        with capsys.disabled():
            print(f"UX5-OPS-DEV-28 drill_pg PG {admin.info.server_version}")
        yield admin_dsn, app_dsn, wrong_dsn, admin


@contextmanager
def _mounted(dsn, *, batch=None, targets=None, seed=False, tenant=TENANT):
    os.environ["LONGHAO_DECISION_SQLITE_PATH"] = ":memory:"
    os.environ.pop("LONGHAO_SYNTHETIC_PEOPLE_DB", None)
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    if tenant != TENANT:
        orig_auth = runtime.authenticator.authenticate
        runtime.authenticator.authenticate = lambda req: replace(orig_auth(req), tenant_id=tenant)
    world = existing_world(runtime)
    repo = PostgresDrillRepository(runtime.catalog, PostgresConfig(dsn, _SyntheticChain()))
    source = SyntheticDrills(world, targets=targets, attempt_store=repo)
    if batch is not None:
        source.load_batch(*batch)
    drills = RecoveryDrills(CommandBus(repo), source, Duties(DRILL_DUTIES, lambda _uid: True))
    touches = []

    def forbidden(*_args, **_kwargs):
        touches.append(True)
        raise AssertionError("persistent drills must never consult runtime.store")

    for method in ("aggregate", "receipt", "execute", "record_denial"):
        setattr(runtime.store, method, forbidden)

    from modules.recovery.composition import compose_recovery
    existing = compose_recovery(runtime, world)
    runtime._recovery_services = replace(existing, drills=drills)

    app = create_app(runtime)

    with TestClient(app) as client:
        if seed:
            seed_world(client, world)
        yield client, source, repo
    assert not touches


def _counts(admin):
    return admin.execute("""
        SELECT (SELECT count(*) FROM recovery.governance_revision WHERE aggregate_type='recovery_drill'),
               (SELECT count(*) FROM recovery.drill_attempt),
               (SELECT count(*) FROM recovery.drill_report),
               (SELECT count(*) FROM core.idempotency_record WHERE operation='m14.recovery_drill'),
               (SELECT count(*) FROM core.audit_event WHERE resource_type='recovery_drill' AND outcome='success'),
               (SELECT count(*) FROM core.outbox WHERE aggregate_type='recovery_drill')
    """).fetchone()


def _proc_interrupt_and_prepare(dsn):
    with _mounted(dsn, seed=True) as (client, source, _repo):
        point = source.points(TENANT)[1]
        batch = source.export_batch(point.point_id)
        before_axes = source.side_effect_counts()
        uid = uuid4()
        r1 = _send(client, uid, HANDLER, "request", version=0, key="p1-req-0001", point_id=str(point.point_id))
        assert r1.status_code == 200, r1.text
        digest = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
        r2 = _send(client, uid, SUPERVISOR, "approve", version=1, key="p1-app-0001", attempt=1, digest=digest)
        assert r2.status_code == 200, r2.text
        calls = 0

        def fail_totals(_states):
            nonlocal calls
            calls += 1
            raise PlatformError(409, "DRILL_REPORT_MISSING")

        with patch.object(synthetic_drill, "_totals", side_effect=fail_totals):
            r3 = _send(client, uid, HANDLER, "run", version=2, key="p1-run-0001")
        assert (r3.status_code, r3.json()["code"]) == (409, "DRILL_REPORT_MISSING")
        assert calls == 1
        assert source.side_effect_counts() == before_axes
        return os.getpid(), uid, batch, before_axes


def _proc_retry_interrupted(dsn, uid, batch):
    with _mounted(dsn, batch=batch) as (client, source, repo):
        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(states):
            nonlocal calls
            calls += 1
            return orig_totals(states)

        with patch.object(synthetic_drill, "_totals", side_effect=count_totals):
            same = _send(client, uid, HANDLER, "run", version=2, key="p1-run-0001")
            new = _send(client, uid, HANDLER, "run", version=2, key="p2-run-0002")
        view = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()
        attempt = repo.get_attempt(TENANT, uid, 1)
        return (
            os.getpid(),
            (same.status_code, same.json()["code"]),
            (new.status_code, new.json()["code"]),
            calls,
            view["status"],
            view["version"],
            attempt is not None and not attempt.outcome_known,
            repo.get_report(TENANT, uid, 1) is None,
        )


def _proc_complete_drill(dsn):
    with _mounted(dsn, seed=True) as (client, source, _repo):
        point = source.points(TENANT)[1]
        batch = source.export_batch(point.point_id)
        before_axes = source.side_effect_counts()
        assert all(v > 0 for v in before_axes.values()), before_axes
        uid = uuid4()
        r1 = _send(client, uid, HANDLER, "request", version=0, key="g17-req-0001", point_id=str(point.point_id))
        assert r1.status_code == 200, r1.text
        digest = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
        r2 = _send(client, uid, SUPERVISOR, "approve", version=1, key="g17-app-0001", attempt=1, digest=digest)
        assert r2.status_code == 200, r2.text
        r3 = _send(client, uid, HANDLER, "run", version=2, key="g17-run-0001")
        assert r3.status_code == 200 and r3.json()["status"] == "verifying", r3.text
        r4 = _send(client, uid, VERIFIER, "verify", version=3, key="g17-ver-0001", accepted=True)
        assert r4.status_code == 200 and r4.json()["status"] == "verified", r4.text
        after_axes = source.side_effect_counts()
        view = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()
        return os.getpid(), uid, batch, before_axes, after_axes, r3.json(), view


def _proc_replay_and_read(dsn, uid, batch):
    with _mounted(dsn, batch=batch) as (client, _source, _repo):
        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(states):
            nonlocal calls
            calls += 1
            return orig_totals(states)

        with patch.object(synthetic_drill, "_totals", side_effect=count_totals):
            view = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER))
            replay = _send(client, uid, HANDLER, "run", version=2, key="g17-run-0001")
            stale = _send(client, uid, VERIFIER, "verify", version=2, key="p2-stale-0001", accepted=True)
            unavail = _send(client, uid, HANDLER, "run", version=4, key="p2-unavail-0001")
        return (
            os.getpid(),
            view.status_code,
            view.json(),
            replay.status_code,
            replay.headers.get("idempotency-replayed"),
            replay.json(),
            stale.status_code,
            unavail.status_code,
            calls,
        )


def _proc_finish_after_fault(dsn, uid, batch):
    with _mounted(dsn, batch=batch) as (client, _source, _repo):
        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(states):
            nonlocal calls
            calls += 1
            return orig_totals(states)

        with patch.object(synthetic_drill, "_totals", side_effect=count_totals):
            res = _send(client, uid, HANDLER, "run", version=2, key="fault-run-0001")
        return os.getpid(), res.status_code, res.json(), calls


def _spawn(fn, *args):
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        return pool.submit(fn, *args).result(timeout=120)


def test_cross_process_interruption_blocks_same_and_new_key_retries(pg):
    _, app_dsn, _, admin = pg
    pid1, uid, batch, _before_axes = _spawn(_proc_interrupt_and_prepare, app_dsn)
    assert _counts(admin) == (2, 1, 0, 2, 2, 2)

    pid2, same, new, calls, status, version, unknown, no_report = _spawn(_proc_retry_interrupted, app_dsn, uid, batch)
    assert pid1 != pid2
    assert same == (409, "DRILL_REPORT_MISSING")
    assert new == (409, "DRILL_REPORT_MISSING")
    assert calls == 0
    assert (status, version) == ("approved", 2)
    assert unknown is True and no_report is True
    assert _counts(admin) == (2, 1, 0, 2, 2, 2)


def test_cross_process_restart_replay_and_g17_side_effect_conservation(pg):
    _, app_dsn, _, admin = pg
    pid1, uid, batch, before_axes, after_axes, run_body, view1 = _spawn(_proc_complete_drill, app_dsn)
    assert before_axes == after_axes
    assert view1["attempts"][-1]["target_result"] == "target_not_approved"
    assert view1["attempts"][-1]["report"]["external_effects"] == 0
    assert _counts(admin) == (4, 1, 1, 4, 4, 4)

    # Verify single-transaction atomicity (same xmin) across all 4 tables for the run revision.
    xmin_rows = admin.execute("""
        SELECT g.xmin = a.xmin AND a.xmin = o.xmin AND o.xmin = r.xmin
        FROM recovery.governance_revision g
        JOIN core.audit_event a ON (a.tenant_id,a.id)=(g.tenant_id,g.audit_id)
        JOIN core.outbox o ON (o.tenant_id,o.event_id)=(g.tenant_id,g.event_id)
        JOIN core.idempotency_record r ON (r.tenant_id,r.id)=(g.tenant_id,g.receipt_id)
        WHERE g.tenant_id=%s AND g.aggregate_type='recovery_drill' AND g.aggregate_id=%s
    """, (TENANT, uid)).fetchall()
    assert xmin_rows == [(True,)] * 4

    pid2, v_code, view2, r_code, replayed, r_body, stale_code, unavail_code, calls = _spawn(
        _proc_replay_and_read, app_dsn, uid, batch
    )
    assert pid1 != pid2
    assert (v_code, r_code, replayed) == (200, 200, "true")
    assert view2 == view1 and r_body == run_body
    assert (stale_code, unavail_code, calls) == (412, 409, 0)
    assert _counts(admin) == (4, 1, 1, 4, 4, 4)


def test_tx_failure_at_each_write_and_commit_recovers_original_report_without_rerun(pg):
    _, app_dsn, _, admin = pg
    with _mounted(app_dsn, seed=True) as (client, source, repo):
        point = source.points(TENANT)[1]
        batch = source.export_batch(point.point_id)
        uid = uuid4()
        assert _send(client, uid, HANDLER, "request", version=0, key="fault-req-0001", point_id=str(point.point_id)).status_code == 200
        digest = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid, SUPERVISOR, "approve", version=1, key="fault-app-0001", attempt=1, digest=digest).status_code == 200

        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(states):
            nonlocal calls
            calls += 1
            return orig_totals(states)

        faults = (
            ("core.audit_event", False),
            ("core.outbox", False),
            ("core.idempotency_record", False),
            ("recovery.governance_revision", False),
            ("recovery.governance_revision", True),  # deferred COMMIT trigger
        )
        with patch.object(synthetic_drill, "_totals", side_effect=count_totals):
            for table, deferred in faults:
                target = sql.Identifier(*table.split("."))
                if deferred:
                    admin.execute(sql.SQL(
                        "CREATE CONSTRAINT TRIGGER fault AFTER INSERT ON {} "
                        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()"
                    ).format(target))
                else:
                    admin.execute(sql.SQL(
                        "CREATE TRIGGER fault AFTER INSERT ON {} "
                        "FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()"
                    ).format(target))
                try:
                    res = _send(client, uid, HANDLER, "run", version=2, key="fault-run-0001")
                    assert (res.status_code, res.json()["code"]) == (503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE"), res.text
                    # The restore ran once and its original report is durably preserved; revision rolled back.
                    assert calls == 1
                    assert _counts(admin) == (2, 1, 1, 2, 2, 2)
                    assert repo.get_report(TENANT, uid, 1) is not None
                finally:
                    admin.execute(sql.SQL("DROP TRIGGER fault ON {}").format(target))

    # Fresh process commits v3 using the persisted original report without re-running restore.
    _, code, body, p2_calls = _spawn(_proc_finish_after_fault, app_dsn, uid, batch)
    assert (code, body["status"], body["version"], p2_calls) == (200, "verifying", 3, 0)
    assert _counts(admin) == (3, 1, 1, 3, 3, 3)


def test_security_boundaries_plan_changes_and_fail_closed(pg):
    _, app_dsn, wrong_dsn, admin = pg
    with _mounted(app_dsn, seed=True) as (client, source, repo):
        point = source.points(TENANT)[1]
        uid = uuid4()
        assert _send(client, uid, HANDLER, "request", version=0, key="sec-req-0001", point_id=str(point.point_id)).status_code == 200
        digest = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid, SUPERVISOR, "approve", version=1, key="sec-app-0001", attempt=1, digest=digest).status_code == 200

        # Reused idempotency key with different payload must not claim the attempt.
        conflict = _send(client, uid, HANDLER, "run", version=2, key="sec-req-0001")
        assert conflict.status_code == 409
        assert repo.get_attempt(TENANT, uid, 1) is None

        # Plan change (targets) after approval returns 412 without claiming the attempt.
        source._approved_targets = Targets("TEST-ONLY", 60, 60)
        changed = _send(client, uid, HANDLER, "run", version=2, key="sec-run-0001")
        assert (changed.status_code, changed.json()["code"]) == (412, "DRILL_PLAN_CHANGED")
        assert repo.get_attempt(TENANT, uid, 1) is None
        source._approved_targets = None

        # Non-synthetic & wrong-tenant direct attempts are refused before touching PG.
        for bad in (replace(point, synthetic=False), replace(point, tenant_id=OTHER_TENANT)):
            with pytest.raises(PlatformError, match="DRILL_PLAN_CHANGED"):
                source.run(TENANT, uid, 1, bad)
            assert repo.get_attempt(TENANT, uid, 1) is None

    # Cross-tenant actor cannot see TENANT's drill.
    with _mounted(app_dsn, tenant=OTHER_TENANT) as (other_client, _, _):
        assert other_client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).status_code == 403

    # Wrong role, privileged superuser role, and unreachable DSN all fail closed with 503.
    for bad_dsn in (wrong_dsn, admin.info.dsn, "postgresql://nobody@127.0.0.1:1/does-not-exist"):
        with _mounted(bad_dsn) as (bad_client, _, _):
            res = bad_client.get(f"{BASE}/{uid}", headers=_auth(HANDLER))
            assert (res.status_code, res.json()["code"]) == (503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE")

    # RLS drift on drill_attempt fails closed with 503.
    admin.execute("ALTER TABLE recovery.drill_attempt NO FORCE ROW LEVEL SECURITY")
    try:
        with _mounted(app_dsn) as (drifted_client, _, _):
            res = drifted_client.get(f"{BASE}/{uid}", headers=_auth(HANDLER))
            assert (res.status_code, res.json()["code"]) == (503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE")
    finally:
        admin.execute("ALTER TABLE recovery.drill_attempt FORCE ROW LEVEL SECURITY")


def test_concurrent_competing_run_commands(pg):
    _, app_dsn, _, admin = pg
    with _mounted(app_dsn, seed=True) as (left, source, _repo):
        point = source.points(TENANT)[1]
        batch = source.export_batch(point.point_id)
        uid = uuid4()
        assert _send(left, uid, HANDLER, "request", version=0, key="race-req-0001", point_id=str(point.point_id)).status_code == 200
        digest = left.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(left, uid, SUPERVISOR, "approve", version=1, key="race-app-0001", attempt=1, digest=digest).status_code == 200

        with _mounted(app_dsn, batch=batch) as (right, _, _):
            # Same-key race -> exactly one false, one true.
            barrier = Barrier(2, timeout=10)

            def submit(client, key):
                barrier.wait()
                return _send(client, uid, HANDLER, "run", version=2, key=key)

            with ThreadPoolExecutor(2) as pool:
                same = list(pool.map(lambda pair: submit(*pair), ((left, "race-same-01"), (right, "race-same-01"))))
            assert [r.status_code for r in same] == [200, 200]
            assert {r.headers["idempotency-replayed"] for r in same} == {"false", "true"}
            assert same[0].json() == same[1].json()
            assert _counts(admin) == (3, 1, 1, 3, 3, 3)

            # Different-key race on a second approved drill -> one 200, one 412.
            uid2 = uuid4()
            assert _send(left, uid2, HANDLER, "request", version=0, key="race2-req-01", point_id=str(point.point_id)).status_code == 200
            digest2 = left.get(f"{BASE}/{uid2}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
            assert _send(left, uid2, SUPERVISOR, "approve", version=1, key="race2-app-01", attempt=1, digest=digest2).status_code == 200

            barrier2 = Barrier(2, timeout=10)

            def submit2(client, key):
                barrier2.wait()
                return _send(client, uid2, HANDLER, "run", version=2, key=key)

            with ThreadPoolExecutor(2) as pool:
                diff = list(pool.map(lambda pair: submit2(*pair), ((left, "race2-key-a1"), (right, "race2-key-b1"))))
            assert sorted(r.status_code for r in diff) == [200, 412]
            assert _counts(admin) == (6, 2, 2, 6, 6, 6)
