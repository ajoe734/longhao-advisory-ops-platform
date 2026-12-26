"""UC-21-G unnumbered migration proposal verification on isolated PostgreSQL 16."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import uuid4

from pglast import ast, parse_plpgsql, parse_sql
from pglast.stream import RawStream
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
import pytest

from database.tools.verify_database import GOVERNANCE_SCHEMA_SQL, ROOT, numbered_migrations
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from modules.recovery.postgres_repository import PostgresConfig
from test_ux5_governance_persistence import (
    APP,
    CHECKER,
    CONTRACT,
    OTHER,
    OWNER,
    REVIEWER,
    Cases,
    SyntheticChain,
    auth,
    evidence,
    official_config,  # noqa: F401
    persistent,
    post,
)

PROPOSAL = ROOT / "proposals/ux-v5/ops"
UP = (PROPOSAL / "drill-persistence.up.sql").read_text(encoding="utf-8")
DOWN = (PROPOSAL / "drill-persistence.down.sql").read_text(encoding="utf-8")
LEDGER = "recovery.governance_revision"
KINDS = "governance_revision_aggregate_type_check"
SCHEMA = numbered_migrations()


@contextmanager
def _pg16_cluster():
    with TemporaryDirectory(prefix="drill-mig-") as root:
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
            db.execute("""
                CREATE ROLE recovery_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
                CREATE ROLE other_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10;
                CREATE FUNCTION core.synthetic_prior() RETURNS text LANGUAGE sql SECURITY DEFINER
                    SET search_path=pg_catalog AS $$
                        SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                        ORDER BY created_at DESC,id DESC LIMIT 1
                    $$;
            """)
            for tenant in (TENANT, OTHER):
                db.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, str(tenant)))
                for name in (OWNER, CONTRACT, REVIEWER, CHECKER):
                    db.execute(
                        """INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                           VALUES (%s,%s,%s,'human','synthetic')""",
                        (tenant, PERSONAS_BY_KEY[name].id, name),
                    )
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def database(cluster, capsys):
    uri, template = cluster
    name = "drill_mig_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin_root:
        admin_root.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    db_uri = make_conninfo(uri, dbname=name)
    app_dsn = make_conninfo(uri, user=APP, dbname=name)
    with psycopg.connect(db_uri, autocommit=True) as admin:
        assert admin.info.server_version // 10000 == 16
        with capsys.disabled():
            print(f"UX5-OPS-DEV-28 PG {admin.info.server_version} template={SCHEMA[-1].name}")
        yield db_uri, app_dsn, admin


def _refuse(admin, script, message):
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match=message):
        admin.execute(script)
    admin.execute("ROLLBACK")


@contextmanager
def _writer(app_dsn, tenant):
    with psycopg.connect(app_dsn) as session:
        session.execute("SET LOCAL ROLE longhao_m14")
        session.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
        yield session


def _insert_revision(db, tenant, uid, version, *, attempts=(1,), action="run", links_tenant=None):
    receipt, audit, event = uuid4(), uuid4(), uuid4()
    linked = links_tenant or tenant
    state = {"attempts": [{"attempt": n} for n in attempts]}
    response = {} if action is None else {"action": action}
    with db.transaction():
        db.execute("""
            INSERT INTO core.idempotency_record
              (tenant_id,id,actor_id,operation,idempotency_key,request_sha256,expires_at)
            VALUES (%s,%s,%s,'m14.recovery_drill',%s,repeat('a',64),'infinity')
        """, (linked, receipt, PERSONAS_BY_KEY[OWNER].id, str(receipt)))
        db.execute("""
            INSERT INTO core.audit_event
              (tenant_id,id,action,resource_type,resource_id,correlation_id,outcome,classification,occurred_at,event_hash)
            VALUES (%s,%s,'m14.recovery_drill','recovery_drill',%s,%s,'success','internal',now(),repeat('a',64))
        """, (linked, audit, uid, receipt))
        db.execute("""
            INSERT INTO core.outbox
              (tenant_id,event_id,event_type,producer,aggregate_type,aggregate_id,aggregate_version,sequence_no,
               idempotency_key,classification,payload_sha256,payload,correlation_id,occurred_at,emitted_at)
            VALUES (%s,%s,'operations.recovery_drill_changed','M14','recovery_drill',%s,%s,%s,
                    %s,'internal',repeat('a',64),%s,%s,now(),now())
        """, (linked, event, uid, version, version, str(receipt), Jsonb(response), receipt))
        db.execute("""
            INSERT INTO recovery.governance_revision
              (tenant_id,aggregate_type,aggregate_id,version,state,response,receipt_id,audit_id,event_id)
            VALUES (%s,'recovery_drill',%s,%s,%s,%s,%s,%s,%s)
        """, (tenant, uid, version, Jsonb(state), Jsonb(response), receipt, audit, event))


VALID_EXPECTED_CHECKS = {
    "record_counts": "10",
    "research_versions": "a" * 64,
    "signature_evidence": "b" * 64,
    "entitlements": "{'active': 1}",
    "deliveries": "{'sent': 1}",
    "payments_paid": "100.00",
    "refunds": "{}",
    "journal_balance": "0",
}


def _insert_batch(db, tenant, *, point_id=None, batch_sha=None, stored_sha=None,
                  expected_checks=None, synthetic=True):
    pid = point_id or uuid4()
    b_sha = batch_sha or ("a" * 64)
    s_sha = stored_sha or b_sha
    checks = VALID_EXPECTED_CHECKS if expected_checks is None else expected_checks
    db.execute("""
        INSERT INTO recovery.drill_batch
          (tenant_id,point_id,label,datasets,batch_sha256,stored_sha256,expected_checks,taken_at,synthetic)
        VALUES (%s,%s,'synthetic-batch',ARRAY['M02','M07'],%s,%s,%s,now(),%s)
    """, (tenant, pid, b_sha, s_sha, Jsonb(checks), synthetic))
    return pid, b_sha


def _insert_attempt(db, tenant, uid, attempt, *, point_id=None, batch_sha=None, synthetic=True):
    pid = point_id or uuid4()
    sha = batch_sha or ("a" * 64)
    db.execute("""
        INSERT INTO recovery.drill_attempt
          (tenant_id,drill_id,attempt,point_id,batch_sha256,synthetic,started_at)
        VALUES (%s,%s,%s,%s,%s,%s,now())
    """, (tenant, uid, attempt, pid, sha, synthetic))
    return pid, sha


def test_sql_and_plpgsql_round_trip_the_0010_constraint():
    """Offline AST comparison against the official 0010 CHECK, independent of whitespace."""
    original = parse_sql((ROOT / "migrations/0010_recovery_governance.sql").read_text(encoding="utf-8"))
    column, = [col for item in original if isinstance(item.stmt, ast.CreateStmt)
               for col in item.stmt.tableElts if getattr(col, "colname", None) == "aggregate_type"]
    baseline, = [RawStream()(c.raw_expr) for c in column.constraints if c.raw_expr]

    def checks(script):
        assert parse_plpgsql(script)
        return {cmd.def_.conname: RawStream()(cmd.def_.raw_expr)
                for item in parse_sql(script) if isinstance(item.stmt, ast.AlterTableStmt)
                for cmd in item.stmt.cmds if isinstance(cmd.def_, ast.Constraint)}

    up, down = checks(UP), checks(DOWN)
    assert up["expected_0010_kinds"] == baseline == down[KINDS]
    assert up[KINDS] == down["expected_drill_kinds"] != baseline


def test_prior_cases_and_receipts_survive_both_directions(database, official_config, monkeypatch):  # noqa: F811
    _, app_dsn, admin = database
    # Point test_ux5_governance_persistence.storage() to this test database's DSN.
    import test_ux5_governance_persistence as gov_mod
    monkeypatch.setattr(gov_mod, "storage", lambda _root, _user=APP: PostgresConfig(app_dsn, SyntheticChain()))

    cases = Cases()
    with persistent(official_config, cases, Path("/unused")) as client:
        for root, uid, name, _, body in cases.cases:
            response = post(client, f"{root}/{uid}", auth(name), body)
            assert response.status_code == 200 and response.headers["idempotency-replayed"] == "false"
            cases.versions[uid] = 1
        before = evidence(admin)
        assert all(len(rows) == 3 for rows in before.values())

        admin.execute(UP)
        admin.execute(GOVERNANCE_SCHEMA_SQL)
        for tbl in ("recovery.drill_batch", "recovery.drill_attempt", "recovery.drill_report"):
            assert admin.execute("SELECT to_regclass(%s)", (tbl,)).fetchone()[0] is not None
        for root, uid, name, _, body in cases.cases:
            replay = post(client, f"{root}/{uid}", auth(name), body)
            assert replay.status_code == 200 and replay.headers["idempotency-replayed"] == "true"
        assert evidence(admin) == before

        admin.execute(DOWN)
        admin.execute(GOVERNANCE_SCHEMA_SQL)
        for root, uid, name, _, body in cases.cases:
            replay = post(client, f"{root}/{uid}", auth(name), body)
            assert replay.status_code == 200 and replay.headers["idempotency-replayed"] == "true"
        assert evidence(admin) == before

        for obj in ("recovery.recovery_drill_run_once", "recovery.drill_batch",
                    "recovery.drill_attempt", "recovery.drill_report"):
            assert admin.execute("SELECT to_regclass(%s)", (obj,)).fetchone() == (None,)
        with pytest.raises(psycopg.errors.CheckViolation) as error:
            _insert_revision(admin, TENANT, uuid4(), 1)
        assert error.value.diag.constraint_name == KINDS
        assert evidence(admin) == before


def test_refuse_baseline_drift_and_reinstallation(database):
    _, _, admin = database
    for change, message in (
        (f"DROP CONSTRAINT {KINDS}, ADD CONSTRAINT {KINDS} CHECK (true)", "aggregate types"),
        ("NO FORCE ROW LEVEL SECURITY", "tenant isolation"),
        ("DISABLE TRIGGER guard_revision", "linked evidence"),
        ("DISABLE TRIGGER no_truncate", "linked evidence"),
        *[(f"DROP CONSTRAINT governance_revision_tenant_id_{column}_fkey", "linked evidence")
          for column in ("receipt_id", "audit_id", "event_id")],
    ):
        _refuse(admin, UP.replace("BEGIN;", f"BEGIN; ALTER TABLE {LEDGER} {change};", 1), message)
        admin.execute(GOVERNANCE_SCHEMA_SQL)
    admin.execute(UP)
    _refuse(admin, UP, "aggregate types")
    admin.execute(DOWN)


def test_once_per_attempt_with_competing_sessions_and_downgrade_refusal(database):
    _, app_dsn, admin = database
    admin.execute(UP)
    uid = uuid4()
    barrier = Barrier(2)

    def compete(version):
        try:
            with _writer(app_dsn, TENANT) as session:
                barrier.wait(timeout=15)
                _insert_revision(session, TENANT, uid, version)
            return "stored"
        except psycopg.errors.UniqueViolation as exc:
            return exc.diag.constraint_name

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(compete, (1, 2))) == ["recovery_drill_run_once", "stored"]
    assert all(len(rows) == 1 for rows in evidence(admin).values())
    with _writer(app_dsn, TENANT) as session:
        _insert_revision(session, TENANT, uid, 3, action="verify")
        _insert_revision(session, TENANT, uid, 4, attempts=(1, 2))
    with _writer(app_dsn, OTHER) as session:
        assert session.execute(f"SELECT tenant_id FROM {LEDGER}").fetchall() == []
        _insert_revision(session, OTHER, uid, 1)
        assert session.execute(f"SELECT tenant_id FROM {LEDGER}").fetchall() == [(OTHER,)]
    before = evidence(admin)
    for invalid in ({"attempts": ()}, {"attempts": (2,)}, {"action": None}):
        with pytest.raises(psycopg.errors.CheckViolation) as error:
            _insert_revision(admin, TENANT, uuid4(), 1, **invalid)
        assert error.value.diag.constraint_name == "recovery_drill_attempt_check"
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        _insert_revision(admin, TENANT, uuid4(), 1, links_tenant=OTHER)
    _refuse(admin, DOWN, "preserve existing drill evidence")
    admin.execute(GOVERNANCE_SCHEMA_SQL)
    with pytest.raises(psycopg.errors.UniqueViolation) as error:
        _insert_revision(admin, TENANT, uid, 5)
    assert error.value.diag.constraint_name == "recovery_drill_run_once"
    assert evidence(admin) == before


def test_drill_attempt_and_report_rls_immutability_and_downgrade_protection(database):
    _, app_dsn, admin = database
    admin.execute(UP)
    uid = uuid4()

    # expected_checks CHECK rejects empty, missing key, extra key, non-string value, and synthetic=false.
    with _writer(app_dsn, TENANT) as session:
        for bad_checks in (
            {},
            {k: v for k, v in VALID_EXPECTED_CHECKS.items() if k != "journal_balance"},
            {**VALID_EXPECTED_CHECKS, "extra_key": "1"},
            {**VALID_EXPECTED_CHECKS, "record_counts": 10},
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                with session.transaction():
                    _insert_batch(session, TENANT, expected_checks=bad_checks)
        with pytest.raises(psycopg.errors.CheckViolation):
            with session.transaction():
                _insert_batch(session, TENANT, synthetic=False)

    # Inserting a batch metadata row alone blocks DOWN.
    with _writer(app_dsn, TENANT) as session:
        point_id, batch_sha = _insert_batch(session, TENANT)
    _refuse(admin, DOWN, "preserve existing drill evidence")

    # Cross-tenant isolation on drill_batch.
    with _writer(app_dsn, OTHER) as session:
        assert session.execute("SELECT point_id FROM recovery.drill_batch").fetchall() == []

    # FK refuses drill_attempt without a matching drill_batch.
    with _writer(app_dsn, TENANT) as session:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _insert_attempt(session, TENANT, uid, 1, point_id=uuid4(), batch_sha=batch_sha)
    with _writer(app_dsn, TENANT) as session:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _insert_attempt(session, TENANT, uid, 1, point_id=point_id, batch_sha="b" * 64)

    # Claiming an interrupted attempt (no report, no governance_revision) blocks DOWN.
    with _writer(app_dsn, TENANT) as session:
        _insert_attempt(session, TENANT, uid, 1, point_id=point_id, batch_sha=batch_sha)

    _refuse(admin, DOWN, "preserve existing drill evidence")

    # Cross-tenant isolation on drill_attempt & non-synthetic rejection.
    with _writer(app_dsn, OTHER) as session:
        assert session.execute("SELECT drill_id FROM recovery.drill_attempt").fetchall() == []
        with pytest.raises(psycopg.errors.CheckViolation):
            _insert_attempt(session, OTHER, uid, 1, point_id=point_id, batch_sha=batch_sha, synthetic=False)

    # Composite FK binds drill_report to the exact claimed (tenant, drill, attempt, point, sha).
    with _writer(app_dsn, TENANT) as session:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            session.execute("""
                INSERT INTO recovery.drill_report
                  (tenant_id,drill_id,attempt,point_id,batch_sha256,synthetic,report)
                VALUES (%s,%s,1,%s,%s,true,%s)
            """, (TENANT, uid, point_id, "b" * 64, Jsonb({"ok": True})))

    with _writer(app_dsn, TENANT) as session:
        with pytest.raises(psycopg.errors.CheckViolation):
            session.execute("""
                INSERT INTO recovery.drill_report
                  (tenant_id,drill_id,attempt,point_id,batch_sha256,synthetic,report)
                VALUES (%s,%s,1,%s,%s,false,%s)
            """, (TENANT, uid, point_id, batch_sha, Jsonb({"ok": True})))

    with _writer(app_dsn, TENANT) as session:
        session.execute("""
            INSERT INTO recovery.drill_report
              (tenant_id,drill_id,attempt,point_id,batch_sha256,synthetic,report)
            VALUES (%s,%s,1,%s,%s,true,%s)
        """, (TENANT, uid, point_id, batch_sha, Jsonb({"ok": True})))

    # Append-only privileges: longhao_m14 cannot UPDATE or DELETE batches, attempts, or reports.
    for table in ("recovery.drill_batch", "recovery.drill_attempt", "recovery.drill_report"):
        with _writer(app_dsn, TENANT) as session:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                session.execute(f"UPDATE {table} SET batch_sha256 = repeat('c', 64)")
        with _writer(app_dsn, TENANT) as session:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                session.execute(f"DELETE FROM {table}")

    # Cross-tenant reader sees zero reports.
    with _writer(app_dsn, OTHER) as session:
        assert session.execute("SELECT drill_id FROM recovery.drill_report").fetchall() == []

    # Superuser UPDATE/DELETE also blocked by evidence mutation triggers.
    for table in ("recovery.drill_report", "recovery.drill_attempt", "recovery.drill_batch"):
        with pytest.raises(psycopg.errors.CheckViolation, match="append-only evidence"):
            admin.execute(f"DELETE FROM {table}")
    _refuse(admin, DOWN, "preserve existing drill evidence")
