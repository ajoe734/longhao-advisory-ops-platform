"""UX5-LEDGER-DEV-8. Clean 0007 upgrade, overlay refusal and the canonical 0009 grants."""
import os
import re
import shlex
import subprocess
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import errors
from psycopg.conninfo import make_conninfo
import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from database.tools.verify_database import PAYABLES_SCHEMA_SQL, numbered_migrations
from modules.payables.composition import compose_payables
from modules.payables.domain import payable_id
from modules.payables.postgres_repository import PostgresConfig
from test_commands import CHECKER, MAKER, TENANT, Source
from test_http import write
from test_postgres_proposal import OTHER, disposable, head, seed, session
from tests.modules.audit.verify_population_schema import binaries

SCHEMA = numbered_migrations()
BASELINE = [path for path in SCHEMA if path.name[:4] <= "0007"]
MIGRATION, = (path for path in SCHEMA if path.name.startswith("0009_"))


class SyntheticChain:
    """Resolve the previous audit hash through the SECURITY DEFINER function
    baseline_cluster installs -- longhao_m14 itself only has INSERT on
    core.audit_event, never SELECT."""

    @staticmethod
    def lock_prior_hash(db, tenant):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(tenant),))
        return db.execute("SELECT core.payables_migration_synthetic_prior()").fetchone()[0]


def offline_sql(scripts):
    """Single-user engine: structural and guard checks only, never RLS or concurrency."""
    with disposable() as (pg, data, env):
        script = "\n\n".join("\n".join(line for line in part.splitlines() if line.strip()) for part in scripts)
        result = subprocess.run(
            [pg / "postgres", "--single", "-j", "-D", data, "-c", "log_min_messages=notice",
             "-c", "shared_memory_type=mmap", "-c", "dynamic_shared_memory_type=mmap", "postgres"],
            input=script + "\n\n", capture_output=True, text=True, env=env, check=True,
        )
        return result.stderr


def test_offline_clean_upgrade_preserves_unrelated_evidence_and_leaves_payables_empty():
    snapshot = "DO $$ BEGIN RAISE NOTICE 'actors=%', (SELECT count(*) FROM core.actor); END $$;"
    empty_check = """
        DO $$ BEGIN
            IF EXISTS (SELECT FROM finance.payable) OR EXISTS (SELECT FROM finance.payable_history) THEN
                RAISE EXCEPTION '0009 inferred payables from unrelated records';
            END IF;
            RAISE NOTICE 'payables empty after upgrade';
        END $$;
    """
    notices = offline_sql([
        *(path.read_text() for path in BASELINE), ";\n".join(s.as_string() for s in seed()) + ";",
        snapshot, MIGRATION.read_text(), PAYABLES_SCHEMA_SQL, snapshot, empty_check,
    ])
    assert not re.search(r"\b(ERROR|FATAL|PANIC):", notices), notices
    counts = re.findall(r"NOTICE:  actors=(\d+)", notices)
    assert len(counts) == 2 and counts[0] == counts[1] and int(counts[0]) > 0
    assert "NOTICE:  payables empty after upgrade" in notices


def test_offline_missing_baseline_or_existing_overlay_refused():
    missing_baseline = offline_sql([
        "CREATE SCHEMA core; CREATE SCHEMA finance;", MIGRATION.read_text(), "ROLLBACK;",
        "DO $$ BEGIN RAISE NOTICE 'checked'; END $$;",
    ])
    errors_found = [line for line in missing_baseline.splitlines() if re.search(r"\b(ERROR|FATAL|PANIC):", line)]
    assert len(errors_found) == 1 and "0009 requires a clean 0007" in errors_found[0], missing_baseline

    # An overlay already named finance.payable must be refused even if it is empty and
    # does not resemble the real shape -- never inferred as "this must already be ours".
    overlay = """
        CREATE TABLE finance.payable (marker text);
        COMMENT ON TABLE finance.payable IS 'synthetic overlay';
    """
    guard = """
        DO $$ BEGIN
            IF obj_description('finance.payable'::regclass,'pg_class') IS DISTINCT FROM 'synthetic overlay'
               OR to_regclass('finance.payable_history') IS NOT NULL THEN
                RAISE EXCEPTION 'overlay changed';
            END IF;
            RAISE NOTICE 'overlay preserved';
        END $$;
    """
    notices = offline_sql([*(path.read_text() for path in BASELINE), overlay, MIGRATION.read_text(),
                           "ROLLBACK;", guard])
    errors_found = [line for line in notices.splitlines() if re.search(r"\b(ERROR|FATAL|PANIC):", line)]
    assert len(errors_found) == 1 and "0009 requires a clean 0007" in errors_found[0], notices
    assert "NOTICE:  overlay preserved" in notices


def test_schema_metadata_detects_revoked_insert_column_and_tampered_policy():
    """PAYABLES_SCHEMA_SQL must flag column-level grant drift and policy-role or
    -expression drift -- not merely "polwithcheck IS NOT NULL" (true even for WITH
    CHECK (false)), has_any_column_privilege "at least one column" (true even
    after a single INSERT column is revoked while the rest of the grant
    survives), or has_table_privilege alone, which a column-only grant never
    sets: GRANT SELECT (purpose) ... TO <other module> and GRANT UPDATE (status)
    ... TO longhao_m14 on the append-only history both leave has_table_privilege
    false while has_column_privilege is true for the drifted column."""
    probes = offline_sql([
        *(path.read_text() for path in BASELINE), MIGRATION.read_text(),
        # Clean positive: the fixed PAYABLES_SCHEMA_SQL must still pass when
        # nothing has drifted, before probing each negative case below.
        "BEGIN;", PAYABLES_SCHEMA_SQL, "ROLLBACK;",
        "BEGIN;", "REVOKE INSERT (purpose) ON finance.payable FROM longhao_m14;",
        PAYABLES_SCHEMA_SQL, "ROLLBACK;",
        "BEGIN;", "ALTER POLICY tenant_isolation ON finance.payable_history WITH CHECK (false);",
        PAYABLES_SCHEMA_SQL, "ROLLBACK;",
        # Policy re-scoped to the wrong role must be caught on each table
        # independently -- polroles drifting to {longhao_m12} still leaves
        # polqual/polwithcheck untouched, so only a role check catches it.
        "BEGIN;", "ALTER POLICY tenant_isolation ON finance.payable TO longhao_m12;",
        PAYABLES_SCHEMA_SQL, "ROLLBACK;",
        "BEGIN;", "ALTER POLICY tenant_isolation ON finance.payable_history TO longhao_m12;",
        PAYABLES_SCHEMA_SQL, "ROLLBACK;",
        # Column-only grants: has_table_privilege stays false for both, so only
        # has_any_column_privilege(...) catches the drift.
        "BEGIN;", "GRANT SELECT (purpose) ON finance.payable TO longhao_m12;",
        PAYABLES_SCHEMA_SQL, "ROLLBACK;",
        "BEGIN;", "GRANT UPDATE (status) ON finance.payable_history TO longhao_m14;",
        PAYABLES_SCHEMA_SQL, "ROLLBACK;",
    ])
    errors_found = [line for line in probes.splitlines() if re.search(r"\b(ERROR|FATAL|PANIC):", line)]
    assert len(errors_found) == 6, probes
    assert "unexpected payable module grants" in errors_found[0], probes
    assert "missing payable tenant isolation" in errors_found[1], probes
    assert "missing payable tenant isolation" in errors_found[2], probes
    assert "missing payable tenant isolation" in errors_found[3], probes
    assert "unexpected payable module grants" in errors_found[4], probes
    assert "unexpected payable module grants" in errors_found[5], probes


@pytest.fixture
def baseline_cluster():
    """Normal PG at the clean 0007 baseline only -- 0009 has not run yet."""
    pg = binaries()
    if pg is None or os.geteuid() == 0:
        pytest.fail("NOT RUN: an unprivileged user and PostgreSQL 16+ (native or pgserver) are required")
    env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="payables-migration-") as root, pytest.MonkeyPatch.context() as settings:
        for key in list(os.environ):
            if key.startswith("PG"):
                settings.delenv(key)
        data = Path(root) / "data"
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8",
                        "--no-locale"], env=env, capture_output=True, check=True)
        ctl = [pg / "pg_ctl", "-D", data, "-w"]
        subprocess.run([*ctl, "-l", data / "log", "-o", f"-h '' -k {shlex.quote(root)}", "start"], env=env, check=True)
        try:
            with psycopg.connect(host=root, user="postgres", port=5432, dbname="postgres", autocommit=True) as admin:
                assert admin.info.server_version >= 160000
                for path in BASELINE:
                    admin.execute(path.read_text())
                for statement in seed():
                    admin.execute(statement)
                admin.execute("""
                    CREATE ROLE payable_user LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
                    CREATE ROLE unrelated_user LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m12;
                    CREATE FUNCTION core.payables_migration_synthetic_prior() RETURNS text
                        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
                            SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                            ORDER BY created_at DESC, id DESC LIMIT 1
                        $$;
                """)
            yield root
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], env=env, check=True)


def test_postgres_upgrade_preserves_evidence_rejects_reinstall_and_wrong_access(tmp_path, baseline_cluster):
    root = baseline_cluster
    with psycopg.connect(host=root, user="postgres", port=5432, dbname="postgres", autocommit=True) as admin:
        assert admin.execute("SELECT to_regclass('finance.payable')").fetchone() == (None,)
        actors_before = admin.execute("SELECT tenant_id,id,version FROM core.actor ORDER BY tenant_id,id").fetchall()
        admin.execute(MIGRATION.read_text())
        admin.execute(PAYABLES_SCHEMA_SQL)
        assert admin.execute(
            "SELECT tenant_id,id,version FROM core.actor ORDER BY tenant_id,id"
        ).fetchall() == actors_before
        assert admin.execute("SELECT count(*) FROM finance.payable").fetchone() == (0,)

    # Commit a real six-revision chain through compose_payables and the production
    # PostgresRepository -- the same payable_user/longhao_m14 connection shape the
    # application runs under -- not hand-written INSERT/CAS statements.
    config = PlatformConfig(environment="test")
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    source = Source()
    persistence = PostgresConfig(
        make_conninfo(host=str(root), dbname="postgres", user="payable_user"), SyntheticChain())
    compose_payables(runtime, source=source, persistence=persistence)
    uid = payable_id(TENANT, source.voucher.voucher_id)
    claim = {"voucher_id": str(source.voucher.voucher_id), "voucher_version": 7, "purpose": "合成資料授權"}
    proof = {"voucher_version": 7, "acceptance_id": str(source.acceptance.acceptance_id), "acceptance_version": 2}
    case = SimpleNamespace(uid=uid, claim=claim, proof=proof)
    voucher_1 = source.voucher.model_dump(mode="json")
    acceptance_1 = source.acceptance.model_dump(mode="json")
    policy_1 = source.policy.model_dump(mode="json")

    with TestClient(create_app(runtime)) as client:
        draft = write(client, case, 0)
        assert draft.status_code == 201
        assert write(client, case, 1).status_code == 200
        assert write(client, case, 2).status_code == 200

        # A correction (resubmitted, then approved) so the chain exercises both an
        # initial review and a later one, exactly like test_postgres_proposal.py's
        # own `revisions` fixture.
        source.voucher = source.voucher.model_copy(update={
            "version": 8, "supplier_version": 4, "cost_driver": "hours", "allocation_version": 2**32,
        })
        source.acceptance = source.acceptance.model_copy(update={"voucher_version": 8, "version": 3})
        source.policy = source.policy.model_copy(update={"approval_version": "trial-2", "tax_version": "tax-2"})
        voucher_2 = source.voucher.model_dump(mode="json")
        acceptance_2 = source.acceptance.model_dump(mode="json")
        policy_2 = source.policy.model_dump(mode="json")
        corrected_proof = {**proof, "voucher_version": 8, "acceptance_version": 3}

        assert write(client, case, 1, version=3, body=corrected_proof, key="correct-proof").status_code == 200
        assert write(client, case, 2, version=4, key="resubmit").status_code == 200
        assert write(client, case, 3, version=5, key="approve-migration").status_code == 200

        # Every revision keeps its own voucher/acceptance/policy snapshot verbatim,
        # and the original decimal strings read back as matching numeric(20,6)
        # projections with the original currency -- not merely a six-row count.
        with psycopg.connect(host=root, user="postgres", port=5432, dbname="postgres", autocommit=True) as admin:
            rows = admin.execute("""
                SELECT version, status, voucher, acceptance, policy, submitted_by, approved_by,
                       gross_amount, untaxed_amount, tax_amount, currency
                FROM finance.payable_history WHERE payable_id=%s ORDER BY version
            """, (uid,)).fetchall()
        assert [row[0] for row in rows] == [1, 2, 3, 4, 5, 6]
        assert [row[1] for row in rows] == ["draft", "verified", "submitted", "verified", "submitted", "approved"]
        assert [row[2] for row in rows] == [voucher_1, voucher_1, voucher_1, voucher_2, voucher_2, voucher_2]
        assert [row[3] for row in rows] == [None, acceptance_1, acceptance_1, acceptance_2, acceptance_2, acceptance_2]
        assert [row[4] for row in rows] == [None, None, policy_1, None, policy_2, policy_2]
        assert [row[5] for row in rows] == [None, None, MAKER.actor_id, None, MAKER.actor_id, MAKER.actor_id]
        assert [row[6] for row in rows] == [None, None, None, None, None, CHECKER.actor_id]
        for row in rows:
            assert (row[7], row[8], row[9], row[10]) == (Decimal("1050"), Decimal("1000"), Decimal("50"), "TWD")

        # Re-applying 0009 after real evidence exists must still be refused, and the
        # evidence already committed must be byte-for-byte untouched by the refused
        # attempt -- not merely the same row count.
        with psycopg.connect(host=root, user="postgres", port=5432, dbname="postgres", autocommit=True) as admin:
            with pytest.raises(errors.ObjectNotInPrerequisiteState, match="clean 0007"):
                admin.execute(MIGRATION.read_text())
            admin.execute("ROLLBACK")
            after = admin.execute("""
                SELECT version, status, voucher, acceptance, policy, submitted_by, approved_by,
                       gross_amount, untaxed_amount, tax_amount, currency
                FROM finance.payable_history WHERE payable_id=%s ORDER BY version
            """, (uid,)).fetchall()
        assert after == rows

        # The original create receipt must still replay identically after the
        # refused reinstall, and must not need the source a second time.
        source.offline = True
        replay = write(client, case, 0)
        assert replay.json() == draft.json() and replay.headers["idempotency-replayed"] == "true"

    # A real, otherwise-valid row whose tenant_id doesn't match this session's
    # app.tenant_id must still fail WITH CHECK -- not merely filtered out of a read.
    last = {"voucher": voucher_2, "payable_id": str(uid), "created_by": str(MAKER.actor_id), "purpose": claim["purpose"]}
    with session(root, OTHER) as db:
        assert db.execute("SELECT * FROM finance.payable").fetchall() == []
        with pytest.raises(errors.InsufficientPrivilege, match="row-level security"):
            db.execute(head({**last, "payable_id": str(uuid4())}))

    # A role outside longhao_m14 gets no access at all, superuser or not.
    with psycopg.connect(host=root, user="unrelated_user", port=5432, dbname="postgres") as reader:
        with pytest.raises(errors.InsufficientPrivilege):
            reader.execute("SELECT * FROM finance.payable")
    with psycopg.connect(host=root, user="postgres", port=5432, dbname="postgres") as superuser:
        # The migration/admin principal can read everything (RLS does not apply to
        # superuser), but the append-only history trigger still rejects a rewrite.
        with pytest.raises(errors.CheckViolation, match="append-only evidence: payable_history"):
            superuser.execute("UPDATE finance.payable_history SET status='approved'")
        superuser.execute("ROLLBACK")
        assert superuser.execute(
            "SELECT count(*) FROM finance.payable_history WHERE payable_id=%s", (uid,)
        ).fetchone() == (6,)
