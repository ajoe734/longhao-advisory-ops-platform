"""UX5-LEDGER-DEV-4. Exercise the proposed DDL directly, never an application store."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from copy import deepcopy
from decimal import Decimal
import os
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import UUID, uuid4

import psycopg
from psycopg import errors, sql
from psycopg.types.json import Jsonb
import pytest

from modules.payables.domain import APPROVE, CREATE, SUBMIT, VERIFY, payable_id
from test_commands import CHECKER, MAKER, TENANT, case
from tests.modules.audit.verify_population_schema import binaries

DB = Path(__file__).resolve().parents[3] / "database"
SCHEMA = [*sorted((DB / "migrations").glob("*.sql")), DB / "proposals/ux-v5/ledger/payables.sql"]
OTHER, SECOND_CHECKER, OTHER_ONLY, DISABLED, SERVICE, WRONG_ROLE = (uuid4() for _ in range(6))


@pytest.fixture
def revisions(case):
    # Actual DEV-3 results are fixtures only. No SQL is executed by these commands.
    rows = [case.run(op).response for op in (CREATE, VERIFY, SUBMIT)]
    source = case.source
    source.voucher = source.voucher.model_copy(update={
        "version": 8, "supplier_version": 4, "cost_driver": "hours", "allocation_version": 2**32,
    })
    source.acceptance = source.acceptance.model_copy(update={"voucher_version": 8, "version": 3})
    source.policy = source.policy.model_copy(update={"approval_version": "trial-2", "tax_version": "tax-2"})
    proof = {**case.proof, "voucher_version": 8, "acceptance_version": 3}
    rows.append(case.run(VERIFY, version=3, key="correct-proof", body=proof).response)
    rows.append(case.run(SUBMIT, version=4, key="resubmit").response)
    rows.append(case.run(APPROVE, version=5).response)
    return rows


def seed():
    for tenant in (TENANT, OTHER):
        yield sql.SQL("INSERT INTO core.tenant (id,code) VALUES ({},{})").format(tenant, str(tenant))
        for actor in (MAKER.actor_id, CHECKER.actor_id, SECOND_CHECKER, OTHER_ONLY, DISABLED, SERVICE, WRONG_ROLE):
            if actor == OTHER_ONLY and tenant != OTHER:
                continue
            roles = ["finance_operator"] if actor == WRONG_ROLE else ["finance_checker"]
            if actor == MAKER.actor_id:
                roles.append("finance_operator")  # even a dual-role maker cannot approve
            yield sql.SQL("""
                INSERT INTO core.actor (tenant_id,id,subject_ref,actor_type,display_label,enabled,role_codes)
                VALUES ({},{},{},{},'synthetic',{},{})
            """).format(tenant, actor, str(actor), "service" if actor == SERVICE else "human",
                        actor != DISABLED, Jsonb(roles))


# Test statements for the two tables. Explicit expected version, no automatic retry.
def head(row):
    v = row["voucher"]
    return sql.SQL("""
        INSERT INTO finance.payable (tenant_id,id,voucher_id,supplier_id,created_by,purpose)
        VALUES ({},{},{},{},{},{})
    """).format(v["tenant_id"], row["payable_id"], v["voucher_id"], v["supplier_id"],
                row["created_by"], row["purpose"])


def cas(row):
    return sql.SQL("""
        UPDATE finance.payable SET updated_at=clock_timestamp()
        WHERE tenant_id={} AND id={} AND version={} RETURNING version
    """).format(row["voucher"]["tenant_id"], row["payable_id"], row["version"] - 1)


def revision(row):
    return sql.SQL("""
        INSERT INTO finance.payable_history
            (tenant_id,payable_id,version,status,voucher,acceptance,policy,submitted_by,approved_by)
        VALUES ({},{},{},{},{},{},{},{},{})
    """).format(row["voucher"]["tenant_id"], row["payable_id"], row["version"], row["status"],
                Jsonb(row["voucher"]), Jsonb(row["acceptance"]) if row["acceptance"] is not None else None,
                Jsonb(row["policy"]) if row["policy"] is not None else None, row["submitted_by"], row["approved_by"])


@contextmanager
def disposable():
    pg = binaries()
    if pg is None or os.geteuid() == 0:
        pytest.fail("NOT RUN: an unprivileged user and PostgreSQL 16+ (native or pgserver) are required")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="payables-") as root:
        data = Path(root) / "data"
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8",
                        "--no-locale"], check=True, env=env, capture_output=True)
        yield pg, data, env


def test_offline_migrations_and_six_revisions(revisions):
    """Single-user PostgreSQL can check DDL and the chain, never RLS or concurrent transactions."""
    steps = list(seed())
    for row in revisions:
        steps.extend([head(row) if row["version"] == 1 else cas(row), revision(row)])
    parts = [p.read_text() for p in SCHEMA] + [
        "BEGIN;\n" + ";\n".join(s.as_string() for s in steps) + ";\nCOMMIT;",
        """DO $$ BEGIN
            IF (SELECT count(*) FROM finance.payable_history) <> 6 OR NOT EXISTS (
                SELECT FROM finance.payable p JOIN finance.payable_history h
                  ON (p.tenant_id,p.id,p.version)=(h.tenant_id,h.payable_id,h.version)
                WHERE p.version=6 AND h.status='approved' AND h.voucher_version=8
            ) THEN RAISE EXCEPTION 'missing revisions'; END IF;
            RAISE NOTICE 'payable chain verified';
        END $$;""",
    ]
    script = "\n\n".join("\n".join(line for line in part.splitlines() if line.strip()) for part in parts)
    with disposable() as (pg, data, env):
        result = subprocess.run(
            [pg / "postgres", "--single", "-j", "-D", data, "-c", "log_min_messages=notice",
             "-c", "shared_memory_type=mmap", "-c", "dynamic_shared_memory_type=mmap", "postgres"],
            input=script + "\n\n", capture_output=True, text=True, env=env, check=True,
        )
        assert not re.search(r"\b(ERROR|FATAL|PANIC):", result.stderr), result.stderr
        assert "payable chain verified" in result.stderr


@pytest.fixture(scope="module")
def cluster():
    """Normal PG on an authorized runner. No external DSN, TCP listener or reused data directory."""
    with disposable() as (pg, data, env), pytest.MonkeyPatch.context() as settings:
        # libpq can otherwise inherit a service or host address even with an explicit socket path.
        for key in list(os.environ):
            if key.startswith("PG"):
                settings.delenv(key)
        root = str(data.parent)
        ctl = [pg / "pg_ctl", "-D", data, "-w"]
        subprocess.run([*ctl, "-l", data / "log", "-o", f"-h '' -k {shlex.quote(root)}", "start"],
                       check=True, env=env)
        try:
            with psycopg.connect(host=root, user="postgres", port=5432, dbname="postgres", autocommit=True) as admin:
                assert admin.info.server_version >= 160000
                for path in SCHEMA:
                    admin.execute(path.read_text())
                for statement in seed():
                    admin.execute(statement)
                admin.execute("""
                    CREATE ROLE payable_user LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
                    CREATE ROLE unrelated_user LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m12;
                """)
            yield root
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], check=True, env=env)


@contextmanager
def session(cluster, tenant=TENANT, user="payable_user"):
    with closing(psycopg.connect(host=cluster, user=user, port=5432, dbname="postgres")) as db, db.transaction():
        db.execute("SET LOCAL statement_timeout='10s'")
        if tenant is not None:
            db.execute("SELECT set_config('app.tenant_id',%s,true)", (str(tenant),))
        assert db.execute("""
            SELECT current_user=session_user AND NOT rolsuper AND NOT rolbypassrls,
                   core.current_tenant_id() FROM pg_roles WHERE rolname=current_user
        """).fetchone() == (True, tenant)
        if user == "payable_user":
            assert db.execute("""
                SELECT count(*),bool_and(relowner<>current_user::regrole AND relforcerowsecurity
                                         AND row_security_active(oid))
                FROM pg_class WHERE oid IN ('finance.payable'::regclass,'finance.payable_history'::regclass)
            """).fetchone() == (2, True)
        yield db


def stage(cluster, rows):
    for row in rows:
        with session(cluster, UUID(row["voucher"]["tenant_id"])) as db:
            if row["version"] == 1:
                db.execute(head(row))
            else:
                assert db.execute(cas(row)).fetchone() == (row["version"],)
            db.execute(revision(row))


def history(db, uid):
    return db.execute("""
        SELECT version,status,voucher,acceptance,policy,submitted_by::text,approved_by::text
        FROM finance.payable_history WHERE payable_id=%s ORDER BY version
    """, (uid,)).fetchall()


def expected(rows):
    return [tuple(r[key] for key in ("version", "status", "voucher", "acceptance", "policy",
                                     "submitted_by", "approved_by")) for r in rows]


def test_reconnect_original_correction_and_approval(cluster, revisions):
    stage(cluster, revisions)
    last = revisions[-1]
    uid = last["payable_id"]
    with session(cluster) as db:
        assert history(db, uid) == expected(revisions)
        assert db.execute("""
            SELECT p.id::text, p.version, p.created_by::text, p.purpose, p.simulation_only, p.payment_status,
                   h.gross_amount, h.untaxed_amount, h.tax_amount, h.currency
            FROM finance.payable p JOIN finance.payable_history h
              ON (p.tenant_id,p.id,p.version)=(h.tenant_id,h.payable_id,h.version)
            WHERE p.id=%s
        """, (uid,)).fetchone() == (uid, 6, last["created_by"], last["purpose"], True, "not_initiated",
                                    Decimal("1050"), Decimal("1000"), Decimal("50"), "TWD")
        # _transition only appends the predecessor of each verification to previous_reviews.
        assert db.execute("""
            SELECT jsonb_build_object('version',a.version,'status',a.status,'voucher',a.voucher,
                'acceptance',a.acceptance,'policy',a.policy,'submitted_by',a.submitted_by)
            FROM finance.payable_history a JOIN finance.payable_history b
              ON (a.tenant_id,a.payable_id,a.version+1)=(b.tenant_id,b.payable_id,b.version)
            WHERE a.payable_id=%s AND b.status='verified' ORDER BY a.version
        """, (uid,)).fetchall() == [(review,) for review in last["previous_reviews"]]
        assert db.execute(cas(last)).fetchone() is None  # stale expected version 5
    with pytest.raises(errors.CheckViolation, match="invalid payable predecessor"):
        stage(cluster, [{**revisions[3], "version": 7}])
    with session(cluster) as db:
        assert history(db, uid) == expected(revisions)


def test_same_original_per_tenant_and_denied_access(cluster, revisions):
    row = revisions[0]
    other = deepcopy(row)
    other["voucher"]["tenant_id"] = str(OTHER)
    other["payable_id"] = str(payable_id(OTHER, UUID(row["voucher"]["voucher_id"])))
    stage(cluster, [row, other])
    with pytest.raises(errors.UniqueViolation) as duplicate:
        with session(cluster) as db:
            db.execute(head({**row, "payable_id": str(uuid4())}))
    assert duplicate.value.diag.constraint_name == "payable_tenant_id_voucher_id_key"
    for tenant, visible, hidden in ((TENANT, row, other), (OTHER, other, row)):
        with session(cluster, tenant) as db:
            assert db.execute("SELECT id::text FROM finance.payable WHERE voucher_id=%s",
                              (visible["voucher"]["voucher_id"],)).fetchall() == [(visible["payable_id"],)]
            assert history(db, visible["payable_id"]) == expected([visible])
            assert history(db, hidden["payable_id"]) == []
            assert db.execute(cas({**hidden, "version": 2})).rowcount == 0
        for statement in (head(hidden), revision(hidden)):
            with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):
                with session(cluster, tenant) as db:
                    db.execute(statement)
    with session(cluster, None) as db:
        for table in ("finance.payable", "finance.payable_history"):
            assert db.execute(f"SELECT * FROM {table}").fetchall() == []
    with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):
        with session(cluster, None) as db:
            db.execute(head(row))
    for statement in ("SELECT * FROM finance.payable", "SELECT * FROM finance.payable_history",
                      head(row), revision(row)):
        with pytest.raises(errors.InsufficientPrivilege):
            with session(cluster, user="unrelated_user") as db:
                db.execute(statement)
    with pytest.raises(errors.ForeignKeyViolation):
        with session(cluster) as db:
            db.execute(head({**row, "payable_id": str(uuid4()), "created_by": str(OTHER_ONLY),
                             "voucher": {**row["voucher"], "voucher_id": str(uuid4())}}))


def test_m14_cannot_rewrite_identity_history_or_initiate_payment(cluster, revisions):
    stage(cluster, revisions[:1])
    for statement in (
        "UPDATE finance.payable SET purpose='replace'", "UPDATE finance.payable SET version=4",
        "UPDATE finance.payable SET simulation_only=false", "UPDATE finance.payable SET payment_status='paid'",
        "UPDATE finance.payable_history SET status='approved'", "DELETE FROM finance.payable_history",
        "DELETE FROM finance.payable",
    ):
        with pytest.raises(errors.InsufficientPrivilege):
            with session(cluster) as db:
                db.execute(statement)
    with session(cluster) as db:
        assert history(db, revisions[0]["payable_id"]) == expected(revisions[:1])


@pytest.mark.parametrize("field", ["supplier_id", "voucher_id"])
def test_correction_cannot_swap_the_original_even_with_matching_acceptance(cluster, revisions, field):
    stage(cluster, revisions[:3])
    correction = revisions[3]
    correction["voucher"][field] = correction["acceptance"][field] = str(uuid4())
    with pytest.raises(errors.CheckViolation, match="original or head mismatch"):
        stage(cluster, [correction])
    with session(cluster) as db:
        assert history(db, correction["payable_id"]) == expected(revisions[:3])


@pytest.mark.parametrize("actor", [MAKER.actor_id, SERVICE, DISABLED, WRONG_ROLE, OTHER_ONLY])
def test_checker_must_be_distinct_enabled_authorized_human(cluster, revisions, actor):
    stage(cluster, revisions[:5])
    violation = errors.ForeignKeyViolation if actor == OTHER_ONLY else errors.CheckViolation
    with pytest.raises(violation):
        stage(cluster, [{**revisions[5], "approved_by": str(actor)}])
    with session(cluster) as db:
        assert history(db, revisions[0]["payable_id"]) == expected(revisions[:5])
    stage(cluster, revisions[5:])


@pytest.mark.parametrize(("version", "path", "value"), [
    (1, "voucher.gross.amount", "1050.0000001"),   # would round to a valid total
    (1, "voucher.tax_amount", "49.99"),
    (1, "voucher.period_end", "2026-02-28"),
    (1, "voucher.budget_cleared", "true"),
    (1, "voucher.supplier_version", 0),
    (2, "voucher.supplier_version", 4),             # same voucher version, changed evidence
    (2, "acceptance.tenant_id", str(OTHER)),
    (2, "acceptance.supplier_id", str(uuid4())),
    (2, "acceptance.voucher_id", str(uuid4())),
    (2, "acceptance.voucher_version", 6),
    (2, "acceptance.accepted", False),
    (2, "acceptance", None),
    (3, "submitted_by", str(CHECKER.actor_id)),
    (3, "policy", None),
    (3, "policy.tenant_id", str(OTHER)),
    (3, "policy.tax_rate", "0.049999"),
    (3, "policy.tax_code", "OTHER"),
    (3, "policy.ceiling.currency", "USD"),
    (3, "policy.ceiling.amount", "1049.999999"),
    (4, "acceptance.version", 2),                  # changed voucher binding, old proof version
    (4, "acceptance.version", 1),
    (4, "submitted_by", str(MAKER.actor_id)),       # correction must invalidate submission
    (6, "policy.approval_version", "trial-3"),
    (6, "policy.tax_version", "tax-3"),
    (6, "policy.ceiling.amount", "1050.0"),        # equal number, different signed-off string
    (6, "acceptance.version", 4),
])
def test_reject_inconsistent_snapshot(cluster, revisions, version, path, value):
    stage(cluster, revisions[:version-1])
    invalid = deepcopy(revisions[version-1])
    target = invalid
    *parents, field = path.split(".")
    for parent in parents:
        target = target[parent]
    target[field] = value
    with pytest.raises(errors.CheckViolation):
        stage(cluster, [invalid])
    with session(cluster) as db:
        assert history(db, invalid["payable_id"]) == expected(revisions[:version-1])


@pytest.mark.parametrize("control", ["budget_cleared", "account_verified"])
def test_controls_block_submission_even_when_verified(cluster, revisions, control):
    for row in revisions[:3]:
        row["voucher"][control] = False
    stage(cluster, revisions[:2])
    with pytest.raises(errors.CheckViolation) as failure:
        stage(cluster, [revisions[2]])
    assert failure.value.diag.constraint_name == "payable_trial_policy"


def test_rollback_before_and_after_evidence_and_at_commit(cluster, revisions):
    draft, verified = revisions[:2]
    uid = draft["payable_id"]
    with pytest.raises(errors.DivisionByZero):
        with session(cluster) as db:
            db.execute(head(draft))
            db.execute("SELECT 1/0")
    with session(cluster) as db:
        assert db.execute("SELECT version FROM finance.payable WHERE id=%s", (uid,)).fetchall() == []
        assert history(db, uid) == []
    stage(cluster, [draft])
    with pytest.raises(errors.ForeignKeyViolation) as missing:
        with session(cluster) as db:
            assert db.execute(cas(verified)).fetchone() == (2,)
    assert missing.value.diag.constraint_name == "payable_current_revision"
    with pytest.raises(errors.DivisionByZero):
        with session(cluster) as db:
            assert db.execute(cas(verified)).fetchone() == (2,)
            db.execute(revision(verified))
            assert history(db, uid) == expected(revisions[:2])
            db.execute("SELECT 1/0")
    with session(cluster) as db:
        assert db.execute("SELECT version FROM finance.payable WHERE id=%s", (uid,)).fetchone() == (1,)
        assert history(db, uid) == expected([draft])
        with pytest.raises(errors.CheckViolation, match="head mismatch"), db.transaction():
            db.execute(revision(verified))
    stage(cluster, [verified])


def test_no_missing_revision_or_approval_shortcut(cluster, revisions):
    stage(cluster, revisions[:1])
    with pytest.raises(errors.CheckViolation, match="invalid payable predecessor"):
        with session(cluster) as db:
            for row in revisions[1:3]:
                assert db.execute(cas(row)).fetchone() == (row["version"],)
            db.execute(revision(revisions[2]))
    with pytest.raises(errors.CheckViolation, match="invalid payable predecessor"):
        stage(cluster, [{**revisions[5], "version": 2}])
    stage(cluster, revisions[1:3])
    with pytest.raises(errors.CheckViolation, match="invalid payable predecessor"):
        stage(cluster, [{**revisions[2], "version": 4}])


def test_two_creators_one_original(cluster, revisions):
    barrier = Barrier(2, timeout=10)
    draft = revisions[0]
    voucher_id = draft["voucher"]["voucher_id"]

    def create(row):
        try:
            with session(cluster) as db:
                pid = db.info.backend_pid
                assert db.execute("SELECT id FROM finance.payable WHERE voucher_id=%s",
                                  (voucher_id,)).fetchone() is None
                barrier.wait()
                db.execute(head(row))
                db.execute(revision(row))
            return pid, row["payable_id"]
        except errors.UniqueViolation as error:
            assert error.diag.constraint_name == "payable_tenant_id_voucher_id_key"
            return pid, None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, [draft, {**draft, "payable_id": str(uuid4())}]))
    assert len({pid for pid, _ in results}) == 2
    winner, = [uid for _, uid in results if uid is not None]
    with session(cluster) as db:
        assert db.execute("SELECT id::text FROM finance.payable WHERE voucher_id=%s",
                          (voucher_id,)).fetchall() == [(winner,)]
        assert history(db, winner) == expected([draft])


def test_two_checkers_one_expected_version(cluster, revisions):
    stage(cluster, revisions[:5])
    barrier = Barrier(2, timeout=10)
    approval = revisions[5]
    uid = approval["payable_id"]

    def compete(actor):
        with session(cluster) as db:
            assert db.execute("SELECT version FROM finance.payable WHERE id=%s", (uid,)).fetchone() == (5,)
            barrier.wait()
            updated = db.execute(cas(approval)).fetchall()
            if updated:
                assert updated == [(6,)]
                db.execute(revision({**approval, "approved_by": str(actor)}))
            return db.info.backend_pid, str(actor) if updated else None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compete, [CHECKER.actor_id, SECOND_CHECKER]))
    assert len({pid for pid, _ in results}) == 2
    winner, = [actor for _, actor in results if actor is not None]
    with session(cluster) as db:
        assert db.execute("SELECT version FROM finance.payable WHERE id=%s", (uid,)).fetchone() == (6,)
        assert history(db, uid) == expected([*revisions[:5], {**approval, "approved_by": winner}])
