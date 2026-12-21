"""UC-03 storage on the numbered schema. Runtime isolation requires the hosted server."""
from database.tools.verify_database import numbered_migrations
from tests.modules.compliance.test_ux5_postgres_recovery import engine, offline_sql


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
