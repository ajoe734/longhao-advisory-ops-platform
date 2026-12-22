"""UC-03 storage on the numbered schema. Runtime isolation requires the hosted server."""
import psycopg
from psycopg import sql
import pytest

from database.tools.verify_database import ROOT, numbered_migrations
from longhao_platform.types import PlatformError
from modules.kyc_suitability.postgres_repository import PostgresRepository
from tests.modules.compliance.test_ux5_postgres_recovery import engine, offline_sql
from tests.modules.matching.test_ux5_postgres_recovery import (
    OTHER, TENANT, FixturePorts, _restart, _revisions, _snapshot, cluster, pg,
)


MIGRATION = ROOT / "migrations/0008_matching.sql"
BASELINE = [path for path in numbered_migrations() if path.name[:4] < "0008"]


# The same metadata check can be moved into verify_database by the data steward.
MATCHING_SCHEMA_SQL = """
DO $$
DECLARE ledger regclass := 'kyc.m03_state_revision'::regclass;
BEGIN
    IF NOT EXISTS (SELECT FROM pg_class WHERE oid=ledger AND relrowsecurity AND relforcerowsecurity)
       OR NOT EXISTS (SELECT FROM pg_policy WHERE polrelid=ledger AND polname='tenant_isolation'
                      AND polroles=ARRAY['longhao_m03'::regrole::oid]
                      AND polqual IS NOT NULL AND polwithcheck IS NOT NULL) THEN
        RAISE EXCEPTION 'missing M03 tenant isolation';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid=ledger AND contype='f'
                   AND confrelid='core.tenant'::regclass AND convalidated)
       OR NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid=ledger AND tgenabled='O'
                      AND tgfoid='core.reject_evidence_mutation()'::regprocedure) THEN
        RAISE EXCEPTION 'missing M03 evidence constraints';
    END IF;
    IF NOT has_schema_privilege('longhao_m03','kyc','USAGE')
       OR has_schema_privilege('longhao_m03','kyc','CREATE')
       OR NOT has_table_privilege('longhao_m03',ledger,'SELECT')
       OR NOT has_table_privilege('longhao_m03',ledger,'INSERT')
       OR has_table_privilege('longhao_m03',ledger,'UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR EXISTS (SELECT FROM pg_roles WHERE rolname ~ '^longhao_' AND rolname <> 'longhao_m03'
                  AND has_table_privilege(oid,ledger,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')) THEN
        RAISE EXCEPTION 'unexpected M03 grants';
    END IF;
    RAISE NOTICE 'M03 revision metadata verified';
END $$;
"""


def test_offline_numbered_migrations(engine):
    scripts = [migration.read_text() for migration in numbered_migrations()]
    notices = offline_sql(engine, [*scripts, MATCHING_SCHEMA_SQL])
    assert not any(word in notices for word in ("ERROR:", "FATAL:", "PANIC:")), notices
    assert "NOTICE:  M03 revision metadata verified" in notices


def test_offline_incomplete_baseline_refused(engine):
    scripts = [path.read_text() for path in BASELINE if path.name[:4] < "0006"]
    notices = offline_sql(engine, [*scripts, MIGRATION.read_text(), "ROLLBACK;", """
        DO $$ BEGIN
            IF to_regclass('kyc.m03_state_revision') IS NOT NULL THEN
                RAISE EXCEPTION 'partial M03 installation';
            END IF;
            RAISE NOTICE 'no M03 revisions installed';
        END $$;
    """])
    errors = [line for line in notices.splitlines() if any(w in line for w in ("ERROR:", "FATAL:", "PANIC:"))]
    assert len(errors) == 1 and "0008 requires the numbered baseline through 0006" in errors[0], notices
    assert "NOTICE:  no M03 revisions installed" in notices


def _baseline_rows(db):
    tables = ("kyc.submission", "kyc.submission_document", "kyc.suitability_assessment",
              "core.idempotency_record", "core.outbox")
    query = sql.SQL("SELECT xmin, * FROM {} ORDER BY tenant_id, id")
    return {name: db.execute(query.format(sql.Identifier(*name.split(".")))).fetchall() for name in tables}


@pytest.mark.parametrize("pg", ["template0"], indirect=True)
def test_seeded_numbered_upgrade_preserves_history_and_receipts(pg):
    db = pg.admin
    for path in BASELINE:
        db.execute(path.read_text())
    db.execute((ROOT / "seeds/001_synthetic.sql").read_text())
    # A second submission and a completed pre-upgrade receipt in the original
    # schema. Neither is authority for creating a matching workspace.
    db.execute("""
        INSERT INTO kyc.submission (tenant_id, application_id, customer_id, submission_version, answers_ciphertext, key_ref)
        SELECT tenant_id, application_id, customer_id, submission_version+1, 'synthetic', 'fixture'
        FROM kyc.submission
    """)
    db.execute("""
        INSERT INTO core.idempotency_record (tenant_id, actor_id, operation, idempotency_key, request_sha256,
                                             response_status, redacted_response, completed_at, expires_at)
        SELECT tenant_id, assessed_by, 'assess_suitability', 'prior-key', repeat('a', 64), 201,
               jsonb_build_object('id', id, 'version', version), assessed_at, valid_until
        FROM kyc.suitability_assessment
    """)
    db.execute("INSERT INTO core.tenant (id,code) VALUES (%s,'MATCH_FIXTURE')", (TENANT,))
    before = _baseline_rows(db)
    assert all(before.values()) and len(before["kyc.submission"]) == 2
    assert db.execute("SELECT to_regclass('kyc.m03_state_revision')").fetchone() == (None,)
    with pytest.raises(RuntimeError, match="schema unavailable"):
        _snapshot(pg.dsn)
    db.execute(MIGRATION.read_text())
    db.execute(MATCHING_SCHEMA_SQL)
    assert _baseline_rows(db) == before and _revisions(db) == []
    original = _restart(pg.dsn, False)
    rows = _revisions(db)
    assert rows and _restart(pg.dsn, True) == original
    assert _revisions(db) == rows and _baseline_rows(db) == before


@pytest.mark.parametrize("legacy", [True, False], ids=["dev12", "reinstall"])
def test_existing_store_refused_without_changing_originals(pg, legacy):
    db = pg.admin
    if legacy:
        # The only structural addition since DEV-12 is the immutability trigger.
        # Use the real migrated table in this disposable clone, never a second DDL source.
        db.execute("DROP TRIGGER guard_row ON kyc.m03_state_revision")
    original = _restart(pg.dsn, False)
    rows = _revisions(db)
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match="0008 refuses existing"):
        db.execute(MIGRATION.read_text())
    db.execute("ROLLBACK")
    assert db.execute("""
        SELECT count(*) FROM pg_trigger WHERE tgrelid='kyc.m03_state_revision'::regclass AND tgname='guard_row'
    """).fetchone() == (0 if legacy else 1,)
    assert rows and _revisions(db) == rows
    assert _restart(pg.dsn, True) == original
    assert _revisions(db) == rows


def test_forced_tenant_isolation_and_append_only_grants(pg):
    db = pg.admin
    db.execute(MATCHING_SCHEMA_SQL)
    _restart(pg.dsn, False)
    rows = _revisions(db)
    with psycopg.connect(pg.dsn, autocommit=True) as app:
        app.execute("SET ROLE longhao_m03")
        assert app.execute("SELECT row_security_active('kyc.m03_state_revision')").fetchone() == (True,)
        count = "SELECT count(*) FROM kyc.m03_state_revision"
        assert app.execute(count).fetchone() == (0,)
        app.execute("SELECT set_config('app.tenant_id',%s,false)", (OTHER,))
        assert app.execute(count).fetchone() == (0,)
        app.execute("SELECT set_config('app.tenant_id',%s,false)", (TENANT,))
        assert app.execute(count).fetchone() == (len(rows),)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
            app.execute("""
                INSERT INTO kyc.m03_state_revision
                    (tenant_id, collection, key_digest, revision, format_version, key_ref, ciphertext)
                SELECT %s, collection, key_digest, revision, format_version, key_ref, ciphertext
                FROM kyc.m03_state_revision LIMIT 1
            """, (OTHER,))
        for statement in ("UPDATE kyc.m03_state_revision SET revision=2", "DELETE FROM kyc.m03_state_revision",
                          "TRUNCATE kyc.m03_state_revision"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app.execute(statement)
    with psycopg.connect(pg.dsn, user="wrong_module", autocommit=True) as other:
        other.execute("SELECT set_config('app.tenant_id',%s,false)", (TENANT,))
        for statement in ("SELECT * FROM kyc.m03_state_revision", "INSERT INTO kyc.m03_state_revision DEFAULT VALUES"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                other.execute(statement)
    for statement in ("UPDATE kyc.m03_state_revision SET revision=2", "DELETE FROM kyc.m03_state_revision"):
        with pytest.raises(psycopg.errors.CheckViolation, match="append-only evidence"):
            db.execute(statement)
    store = PostgresRepository(pg.dsn, FixturePorts()).for_tenant(TENANT)
    db.execute("ALTER TABLE kyc.m03_state_revision NO FORCE ROW LEVEL SECURITY")
    with pytest.raises(RuntimeError, match="schema unavailable"):
        _snapshot(pg.dsn)
    with pytest.raises(PlatformError, match="M03_PERSISTENCE_INCONSISTENT"):
        store.read(lambda state: state)
    db.execute("ALTER TABLE kyc.m03_state_revision FORCE ROW LEVEL SECURITY")
    assert store.read(lambda state: state) == _snapshot(pg.dsn)
    assert _revisions(db) == rows
