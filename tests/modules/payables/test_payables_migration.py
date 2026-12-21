"""UX5-LEDGER-DEV-8. Clean 0007 upgrade, overlay refusal and the canonical 0009 grants."""
import os
import re
import shlex
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
from psycopg import errors
import pytest

from database.tools.verify_database import PAYABLES_SCHEMA_SQL, numbered_migrations
from test_commands import case
from test_postgres_proposal import OTHER, disposable, head, revisions, seed, session, stage
from tests.modules.audit.verify_population_schema import binaries

SCHEMA = numbered_migrations()
BASELINE = [path for path in SCHEMA if path.name[:4] <= "0007"]
MIGRATION, = (path for path in SCHEMA if path.name.startswith("0009_"))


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
                """)
            yield root
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], env=env, check=True)


def test_postgres_upgrade_preserves_evidence_rejects_reinstall_and_wrong_access(baseline_cluster, revisions):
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

    # Commit a real six-revision chain through the ordinary payable_user session, the
    # same role/connection shape the application repository runs under.
    stage(root, revisions)
    last = revisions[-1]
    uid = last["payable_id"]
    with session(root) as db:
        assert db.execute(
            "SELECT count(*) FROM finance.payable_history WHERE payable_id=%s", (uid,)
        ).fetchone() == (6,)

    # Re-applying 0009 after real evidence exists must still be refused, and the
    # evidence already committed must be untouched by the refused attempt.
    with psycopg.connect(host=root, user="postgres", port=5432, dbname="postgres", autocommit=True) as admin:
        with pytest.raises(errors.ObjectNotInPrerequisiteState, match="clean 0007"):
            admin.execute(MIGRATION.read_text())
        admin.execute("ROLLBACK")
        assert admin.execute(
            "SELECT count(*) FROM finance.payable_history WHERE payable_id=%s", (uid,)
        ).fetchone() == (6,)

    # A real, otherwise-valid row whose tenant_id doesn't match this session's
    # app.tenant_id must still fail WITH CHECK -- not merely filtered out of a read.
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
