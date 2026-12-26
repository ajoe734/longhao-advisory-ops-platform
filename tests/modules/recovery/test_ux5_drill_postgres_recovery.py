"""UC-21-G cross-process PostgreSQL 16 recovery, tx faults, concurrency, actor checks, and G17."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import json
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
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_seed import run as seed_world
from longhao_platform.synthetic_world import SyntheticWorld, existing_world, world_for
from longhao_platform.types import Command, PlatformError
from modules.recovery import drill, synthetic_drill
from modules.recovery.composition import GovernancePorts, compose_recovery, configure_governance, configure_isolated_drills
from modules.recovery.drill_ports import Targets
from modules.recovery.drill_postgres_repository import (
    DrillPersistenceConfig,
    PostgresDrillRepository,
)
from modules.recovery.postgres_repository import PostgresConfig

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
def pg(cluster, capsys, tmp_path):
    uri, template = cluster
    name = "drill_pg_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as root:
        root.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    admin_dsn = make_conninfo(uri, dbname=name)
    app_dsn = make_conninfo(uri, user=APP, dbname=name)
    wrong_dsn = make_conninfo(uri, user="drill_other_test", dbname=name)
    batch_dir = tmp_path / "batches"
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        assert admin.info.server_version // 10000 == 16
        with capsys.disabled():
            print(f"UX5-OPS-DEV-28 drill_pg PG {admin.info.server_version}")
        yield admin_dsn, app_dsn, wrong_dsn, admin, batch_dir


@contextmanager
def _mounted(dsn, batch_dir, *, seed=False, tenant=TENANT):
    """Mount the normal recovery router with explicitly isolated drill persistence."""
    os.environ["LONGHAO_DECISION_SQLITE_PATH"] = ":memory:"
    os.environ.pop("LONGHAO_SYNTHETIC_PEOPLE_DB", None)
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    if tenant != TENANT:
        orig_auth = runtime.authenticator.authenticate
        runtime.authenticator.authenticate = lambda req: replace(orig_auth(req), tenant_id=tenant)
    world = existing_world(runtime)
    config = DrillPersistenceConfig(PostgresConfig(dsn, _SyntheticChain()), Path(batch_dir))
    configure_isolated_drills(runtime, config)
    touches = []

    def forbidden(*_args, **_kwargs):
        touches.append(True)
        raise AssertionError("persistent drills must never consult runtime.store")

    for method in ("aggregate", "receipt", "execute", "record_denial"):
        setattr(runtime.store, method, forbidden)

    app = create_app(runtime)
    services = compose_recovery(runtime, world)
    source, repo = services.drills.source, services.drills.bus.store
    assert isinstance(repo, PostgresDrillRepository)
    assert source._attempt_store is services.drills.access.authority.repository is repo
    assert services.incidents.bus is services.privacy.bus is services.vendors.bus is runtime.commands

    with TestClient(app) as client:
        if seed:
            seed_world(client, world)
        yield client, source, repo
    assert not touches


class _NoIssuer:
    def authenticate(self, request):
        raise AssertionError("composition must not issue credentials")


def _offline_config(tmp_path):
    dsn = make_conninfo(host=str(tmp_path / "absent"), dbname="unused")
    return DrillPersistenceConfig(PostgresConfig(dsn, _SyntheticChain()), tmp_path / "batches")


@pytest.mark.parametrize("environment, synthetic", [("production", False), ("test", False), ("development", True)])
def test_isolated_drills_reject_non_test_or_non_synthetic_runtime(tmp_path, environment, synthetic):
    config = PlatformConfig(environment=environment, synthetic_providers=synthetic, allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(config, authenticator=None if synthetic else _NoIssuer(), discover_modules=False)
    world_for(runtime)
    persistence = _offline_config(tmp_path)
    with pytest.raises(PlatformError, match="GOVERNANCE_RUNTIME_INVALID"):
        configure_isolated_drills(runtime, persistence)
    assert not persistence.batch_dir.exists()


def test_isolated_drills_require_synthetic_issuer_and_one_explicit_binding(tmp_path, monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    config = PlatformConfig(environment="test")
    persistence = _offline_config(tmp_path)
    other = PlatformRuntime.bootstrap(config, authenticator=_NoIssuer(), discover_modules=False)
    world_for(other)
    with pytest.raises(PlatformError, match="GOVERNANCE_RUNTIME_INVALID"):
        configure_isolated_drills(other, persistence)
    runtime = PlatformRuntime.bootstrap(config)
    with pytest.raises(PlatformError, match="GOVERNANCE_PERSISTENCE_INVALID"):
        configure_isolated_drills(runtime, None)
    configure_isolated_drills(runtime, persistence)
    with pytest.raises(PlatformError, match="GOVERNANCE_RUNTIME_INVALID"):
        compose_recovery(runtime, SyntheticWorld(OTHER_TENANT))
    with pytest.raises(PlatformError, match="GOVERNANCE_ALREADY_CONFIGURED"):
        configure_governance(runtime, GovernancePorts())
    services = compose_recovery(runtime, existing_world(runtime))
    assert services.drills.source.targets(TENANT) is None
    assert services.drills.bus.store is services.drills.source._attempt_store
    assert isinstance(services.drills.bus.store, PostgresDrillRepository)
    with pytest.raises(PlatformError, match="GOVERNANCE_ALREADY_CONFIGURED"):
        configure_isolated_drills(runtime, persistence)
    assert compose_recovery(runtime, existing_world(runtime)) is services


def test_isolated_drills_missing_store_never_falls_back_to_memory(tmp_path):
    config = _offline_config(tmp_path)
    with _mounted(config.postgres.dsn, config.batch_dir) as (client, _, _):
        uid = uuid4()
        for response in (
            client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)),
            _send(client, uid, HANDLER, "request", version=0, key="offline-request", point_id=str(uuid4())),
        ):
            assert (response.status_code, response.json()["code"]) == (503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE")


def _counts(admin):
    return admin.execute("""
        SELECT (SELECT count(*) FROM recovery.governance_revision WHERE aggregate_type='recovery_drill'),
               (SELECT count(*) FROM recovery.drill_batch),
               (SELECT count(*) FROM recovery.drill_attempt),
               (SELECT count(*) FROM recovery.drill_report),
               (SELECT count(*) FROM core.idempotency_record WHERE operation='m14.recovery_drill'),
               (SELECT count(*) FROM core.audit_event WHERE resource_type='recovery_drill' AND outcome='success'),
               (SELECT count(*) FROM core.outbox WHERE aggregate_type='recovery_drill')
    """).fetchone()


def _proc_interrupt_and_prepare(dsn, batch_dir):
    with _mounted(dsn, batch_dir, seed=True) as (client, source, _repo):
        point = source.points(TENANT)[1]
        before_snap = source.side_effect_snapshot()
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
        assert source.side_effect_snapshot() == before_snap
        # Return only pid and drill uid — NO batch passed across processes!
        return os.getpid(), uid


def _proc_retry_interrupted(dsn, batch_dir, uid):
    with _mounted(dsn, batch_dir) as (client, source, repo):
        before_snap = source.side_effect_snapshot()
        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(snapshot):
            nonlocal calls
            calls += 1
            return orig_totals(snapshot)

        with patch.object(synthetic_drill, "_totals", side_effect=count_totals):
            same = _send(client, uid, HANDLER, "run", version=2, key="p1-run-0001")
            new = _send(client, uid, HANDLER, "run", version=2, key="p2-run-0002")
        view = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()
        attempt = repo.get_attempt(TENANT, uid, 1)
        assert source.side_effect_snapshot() == before_snap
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


def _proc_complete_drill(dsn, batch_dir):
    with _mounted(dsn, batch_dir, seed=True) as (client, source, _repo):
        point = source.points(TENANT)[1]
        before_axes = source.side_effect_counts()
        before_snap = source.side_effect_snapshot()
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
        assert source.side_effect_snapshot() == before_snap
        after_axes = source.side_effect_counts()
        view = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()
        return os.getpid(), uid, before_axes, after_axes, r3.json(), view


def _proc_replay_and_read(dsn, batch_dir, uid):
    with _mounted(dsn, batch_dir) as (client, source, _repo):
        before_snap = source.side_effect_snapshot()
        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(snapshot):
            nonlocal calls
            calls += 1
            return orig_totals(snapshot)

        with patch.object(synthetic_drill, "_totals", side_effect=count_totals):
            view = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER))
            replay = _send(client, uid, HANDLER, "run", version=2, key="g17-run-0001")
            stale = _send(client, uid, VERIFIER, "verify", version=2, key="p2-stale-0001", accepted=True)
            unavail = _send(client, uid, HANDLER, "run", version=4, key="p2-unavail-0001")
        after_snap = source.side_effect_snapshot()
        assert after_snap == before_snap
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


def _proc_finish_after_fault(dsn, batch_dir, uid):
    with _mounted(dsn, batch_dir) as (client, source, _repo):
        before_snap = source.side_effect_snapshot()
        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(snapshot):
            nonlocal calls
            calls += 1
            return orig_totals(snapshot)

        with patch.object(synthetic_drill, "_totals", side_effect=count_totals):
            res = _send(client, uid, HANDLER, "run", version=2, key="fault-run-0001")
        assert source.side_effect_snapshot() == before_snap
        return os.getpid(), res.status_code, res.json(), calls


def _proc_run_damaged_cross_process(dsn, batch_dir, uid):
    with _mounted(dsn, batch_dir) as (client, source, _repo):
        before_snap = source.side_effect_snapshot()
        res = _send(client, uid, HANDLER, "run", version=2, key="dmg-run-0001")
        view = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()
        assert source.side_effect_snapshot() == before_snap
        return os.getpid(), res.status_code, res.json(), view


def _spawn(fn, *args):
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        return pool.submit(fn, *args).result(timeout=120)


def test_cross_process_interruption_blocks_same_and_new_key_retries(pg):
    _, app_dsn, _, admin, batch_dir = pg
    pid1, uid = _spawn(_proc_interrupt_and_prepare, app_dsn, str(batch_dir))
    assert _counts(admin) == (2, 2, 1, 0, 2, 2, 2)

    pid2, same, new, calls, status, version, unknown, no_report = _spawn(
        _proc_retry_interrupted, app_dsn, str(batch_dir), uid
    )
    assert pid1 != pid2
    assert same == (409, "DRILL_REPORT_MISSING")
    assert new == (409, "DRILL_REPORT_MISSING")
    assert calls == 0
    assert (status, version) == ("approved", 2)
    assert unknown is True and no_report is True
    assert _counts(admin) == (2, 2, 1, 0, 2, 2, 2)


def test_cross_process_restart_replay_and_g17_side_effect_conservation(pg):
    _, app_dsn, _, admin, batch_dir = pg
    pid1, uid, before_axes, after_axes, run_body, view1 = _spawn(_proc_complete_drill, app_dsn, str(batch_dir))
    assert before_axes == after_axes
    assert view1["attempts"][-1]["target_result"] == "target_not_approved"
    assert view1["attempts"][-1]["report"]["external_effects"] == 0
    assert _counts(admin) == (4, 2, 1, 1, 4, 4, 4)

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
        _proc_replay_and_read, app_dsn, str(batch_dir), uid
    )
    assert pid1 != pid2
    assert (v_code, r_code, replayed) == (200, 200, "true")
    assert view2 == view1 and r_body == run_body
    assert (stale_code, unavail_code, calls) == (412, 409, 0)
    assert _counts(admin) == (4, 2, 1, 1, 4, 4, 4)


def test_cross_process_damaged_batch_fails_integrity_and_tampered_file_refuses_claim(pg):
    _, app_dsn, _, admin, batch_dir = pg
    with _mounted(app_dsn, batch_dir, seed=True) as (client, source, repo):
        damaged, sound = source.points(TENANT)
        uid = uuid4()
        assert _send(client, uid, HANDLER, "request", version=0, key="dmg-req-0001", point_id=str(damaged.point_id)).status_code == 200
        digest = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid, SUPERVISOR, "approve", version=1, key="dmg-app-0001", attempt=1, digest=digest).status_code == 200

        uid_tamper = uuid4()
        assert _send(client, uid_tamper, HANDLER, "request", version=0, key="tmp-req-0001", point_id=str(sound.point_id)).status_code == 200
        digest_t = client.get(f"{BASE}/{uid_tamper}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid_tamper, SUPERVISOR, "approve", version=1, key="tmp-app-0001", attempt=1, digest=digest_t).status_code == 200

    # Damaged batch runs in fresh process without passing batch bytes and records batch_integrity failure.
    _, code, body, view = _spawn(_proc_run_damaged_cross_process, app_dsn, str(batch_dir), uid)
    assert code == 200 and body["status"] == "failed"
    rep = view["attempts"][-1]["report"]
    assert rep["passed"] is False
    assert [c["code"] for c in rep["checks"] if not c["passed"]] == ["batch_integrity"]

    # Tampering the stored batch file in batch_dir fails with 412 BEFORE claiming recovery.drill_attempt.
    sound_file = batch_dir / f"{TENANT}_{sound.point_id}.json"
    tampered = json.loads(sound_file.read_text(encoding="utf-8"))
    tampered["expected"] = {}
    sound_file.write_text(json.dumps(tampered), encoding="utf-8")
    with _mounted(app_dsn, batch_dir) as (client2, _source2, repo2):
        res = _send(client2, uid_tamper, HANDLER, "run", version=2, key="tmp-run-0001")
        assert (res.status_code, res.json()["code"]) == (412, "DRILL_PLAN_CHANGED")
        assert repo2.get_attempt(TENANT, uid_tamper, 1) is None


def test_tx_failure_at_each_write_and_commit_recovers_original_report_without_rerun(pg):
    _, app_dsn, _, admin, batch_dir = pg
    with _mounted(app_dsn, batch_dir, seed=True) as (client, source, repo):
        point = source.points(TENANT)[1]
        uid = uuid4()
        assert _send(client, uid, HANDLER, "request", version=0, key="fault-req-0001", point_id=str(point.point_id)).status_code == 200
        digest = client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid, SUPERVISOR, "approve", version=1, key="fault-app-0001", attempt=1, digest=digest).status_code == 200

        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(snapshot):
            nonlocal calls
            calls += 1
            return orig_totals(snapshot)

        faults = (
            ("core.audit_event", False),
            ("core.outbox", False),
            ("core.idempotency_record", False),
            ("recovery.governance_revision", False),
            ("recovery.governance_revision", True),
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
                    assert calls == 1
                    assert _counts(admin) == (2, 2, 1, 1, 2, 2, 2)
                    assert repo.get_report(TENANT, uid, 1) is not None
                finally:
                    admin.execute(sql.SQL("DROP TRIGGER fault ON {}").format(target))

    _, code, body, p2_calls = _spawn(_proc_finish_after_fault, app_dsn, str(batch_dir), uid)
    assert (code, body["status"], body["version"], p2_calls) == (200, "verifying", 3, 0)
    assert _counts(admin) == (3, 2, 1, 1, 3, 3, 3)


def test_authoritative_actor_disabled_and_departed_rejected_before_read_replay_and_claim(pg):
    _, app_dsn, _, admin, batch_dir = pg
    handler_id = PERSONAS_BY_KEY[HANDLER].id
    with _mounted(app_dsn, batch_dir, seed=True) as (client, source, repo):
        point = source.points(TENANT)[1]
        # Drill 1: completed for replay checks.
        uid_done = uuid4()
        assert _send(client, uid_done, HANDLER, "request", version=0, key="act-req-done", point_id=str(point.point_id)).status_code == 200
        d1 = client.get(f"{BASE}/{uid_done}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid_done, SUPERVISOR, "approve", version=1, key="act-app-done", attempt=1, digest=d1).status_code == 200
        assert _send(client, uid_done, HANDLER, "run", version=2, key="act-run-done").status_code == 200

        # Drill 2: approved, not yet run (must NOT be claimed when actor is disabled/departed).
        uid_pend = uuid4()
        assert _send(client, uid_pend, HANDLER, "request", version=0, key="act-req-pend", point_id=str(point.point_id)).status_code == 200
        d2 = client.get(f"{BASE}/{uid_pend}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid_pend, SUPERVISOR, "approve", version=1, key="act-app-pend", attempt=1, digest=d2).status_code == 200

        for label, sql_update in (
            ("disabled", "UPDATE core.actor SET enabled=false WHERE tenant_id=%s AND id=%s"),
            ("departed", "UPDATE core.actor SET enabled=true, departed_at=now() WHERE tenant_id=%s AND id=%s"),
        ):
            admin.execute(sql_update, (TENANT, handler_id))
            r_list = client.get(BASE, headers=_auth(HANDLER))
            assert (r_list.status_code, r_list.json()["code"]) == (403, "DRILL_ACCESS_DENIED"), label
            r_view = client.get(f"{BASE}/{uid_done}", headers=_auth(HANDLER))
            assert (r_view.status_code, r_view.json()["code"]) == (403, "DRILL_ACCESS_DENIED"), label
            r_replay = _send(client, uid_done, HANDLER, "run", version=2, key="act-run-done")
            assert (r_replay.status_code, r_replay.json()["code"]) == (403, "DRILL_ACCESS_DENIED"), label
            assert "idempotency-replayed" not in r_replay.headers
            r_run = _send(client, uid_pend, HANDLER, "run", version=2, key="act-run-pend")
            assert (r_run.status_code, r_run.json()["code"]) == (403, "DRILL_ACCESS_DENIED"), label
            assert repo.get_attempt(TENANT, uid_pend, 1) is None, label

            # Repository execute() itself must also refuse replay when core.actor is inactive.
            principal = PERSONAS_BY_KEY[HANDLER].principal()
            cmd = Command(drill.COMMAND, drill.AGGREGATE, uid_done, 2, "act-run-done", {"action": "run"})
            with repo.scope(principal, cmd):
                with pytest.raises(PlatformError, match="DRILL_ACCESS_DENIED"):
                    repo.execute(cmd, principal, producer="M14", handler=lambda *_a: None)

        # Restore active actor -> read, replay, and claim/run all work normally.
        admin.execute("UPDATE core.actor SET enabled=true, departed_at=NULL WHERE tenant_id=%s AND id=%s", (TENANT, handler_id))
        assert client.get(f"{BASE}/{uid_done}", headers=_auth(HANDLER)).status_code == 200
        ok_replay = _send(client, uid_done, HANDLER, "run", version=2, key="act-run-done")
        assert ok_replay.status_code == 200 and ok_replay.headers["idempotency-replayed"] == "true"
        ok_run = _send(client, uid_pend, HANDLER, "run", version=2, key="act-run-pend")
        assert ok_run.status_code == 200 and ok_run.json()["status"] == "verifying"
        assert repo.get_attempt(TENANT, uid_pend, 1) is not None


def test_security_boundaries_plan_changes_and_fail_closed(pg):
    _, app_dsn, wrong_dsn, admin, batch_dir = pg
    with _mounted(app_dsn, batch_dir, seed=True) as (client, source, repo):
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
    with _mounted(app_dsn, batch_dir, tenant=OTHER_TENANT) as (other_client, _, _):
        assert other_client.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).status_code == 403

    # Wrong role, privileged superuser role, and unreachable DSN all fail closed with 503.
    for bad_dsn in (wrong_dsn, admin.info.dsn, "postgresql://nobody@127.0.0.1:1/does-not-exist"):
        with _mounted(bad_dsn, batch_dir) as (bad_client, _, _):
            res = bad_client.get(f"{BASE}/{uid}", headers=_auth(HANDLER))
            assert (res.status_code, res.json()["code"]) == (503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE")

    # RLS drift on drill_batch or drill_attempt fails closed with 503.
    for drifted_table in ("recovery.drill_batch", "recovery.drill_attempt"):
        admin.execute(f"ALTER TABLE {drifted_table} NO FORCE ROW LEVEL SECURITY")
        try:
            with _mounted(app_dsn, batch_dir) as (drifted_client, _, _):
                res = drifted_client.get(f"{BASE}/{uid}", headers=_auth(HANDLER))
                assert (res.status_code, res.json()["code"]) == (503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE")
        finally:
            admin.execute(f"ALTER TABLE {drifted_table} FORCE ROW LEVEL SECURITY")


def test_concurrent_competing_run_commands(pg):
    _, app_dsn, _, admin, batch_dir = pg
    with _mounted(app_dsn, batch_dir, seed=True) as (left, source, _repo):
        point = source.points(TENANT)[1]
        uid = uuid4()
        assert _send(left, uid, HANDLER, "request", version=0, key="race-req-0001", point_id=str(point.point_id)).status_code == 200
        digest = left.get(f"{BASE}/{uid}", headers=_auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(left, uid, SUPERVISOR, "approve", version=1, key="race-app-0001", attempt=1, digest=digest).status_code == 200

        with _mounted(app_dsn, batch_dir) as (right, _, _):
            barrier = Barrier(2, timeout=10)

            def submit(client, key):
                barrier.wait()
                return _send(client, uid, HANDLER, "run", version=2, key=key)

            with ThreadPoolExecutor(2) as pool:
                same = list(pool.map(lambda pair: submit(*pair), ((left, "race-same-01"), (right, "race-same-01"))))
            assert [r.status_code for r in same] == [200, 200]
            assert {r.headers["idempotency-replayed"] for r in same} == {"false", "true"}
            assert same[0].json() == same[1].json()
            assert _counts(admin) == (3, 2, 1, 1, 3, 3, 3)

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
            assert _counts(admin) == (6, 2, 2, 2, 6, 6, 6)
