"""UC-18 clean 0005 upgrade, refusal of overlays and application-role checks."""
import json

import psycopg
import pytest

from database.tools.verify_database import COMPLIANCE_SCHEMA_SQL, ROOT
from tests.modules.compliance.test_ux5_postgres_recovery import (
    OTHER, SCHEMA, TENANT, config, counts, create_proof, draft, engine, install_identities_and_faults,
    lookup, offline_sql, persistent, server, write,
)

BASELINE = [path for path in SCHEMA if path.name[:4] <= "0005"]
MIGRATION, = (path for path in SCHEMA if path.name.startswith("0006_"))


def test_offline_seeded_upgrade_and_catalog(engine):
    # Check the DB's own column types, nullability and identity against the checked-in catalog.
    snapshot = """
        DO $$ BEGIN
            RAISE NOTICE 'seed=%', (SELECT jsonb_agg(to_jsonb(o) ORDER BY id) FROM core.outbox o);
        END $$;
    """
    columns = """
        DO $$ BEGIN
            IF EXISTS (SELECT FROM compliance.command_revision) THEN
                RAISE EXCEPTION '0006 inferred compliance history from unrelated records';
            END IF;
            RAISE NOTICE 'columns=%', (
                SELECT jsonb_agg(jsonb_build_array(column_name,data_type,is_nullable='NO',identity_generation)
                                 ORDER BY ordinal_position)
                FROM information_schema.columns
                WHERE table_schema='compliance' AND table_name='command_revision'
            );
        END $$;
    """
    notices = offline_sql(engine, [
        *(path.read_text() for path in BASELINE), (ROOT / "seeds/001_synthetic.sql").read_text(), snapshot,
        MIGRATION.read_text(), COMPLIANCE_SCHEMA_SQL, snapshot, columns,
    ])
    assert not any(word in notices for word in ("ERROR:", "FATAL:", "PANIC:")), notices

    def values(label):
        prefix = f"NOTICE:  {label}="
        return [json.loads(line.split(prefix, 1)[1]) for line in notices.splitlines() if prefix in line]

    before, after = values("seed")
    assert before and before == after
    table, = (t for t in json.loads((ROOT / "catalog.json").read_text())["tables"]
              if t["name"] == "compliance.command_revision")
    actual, = values("columns")
    assert actual == [[c["name"], c["sql_type"], c["required"], "ALWAYS" if c["name"] == "ordinal" else None]
                      for c in table["columns"]]


def test_offline_existing_schema_refused(engine):
    # An empty namespace already fails closed. Do not reconstruct or load retired proposal tables.
    notices = offline_sql(engine, [
        *(path.read_text() for path in BASELINE),
        "CREATE SCHEMA compliance; COMMENT ON SCHEMA compliance IS 'synthetic overlay';",
        MIGRATION.read_text(), "ROLLBACK;",
        """
        DO $$ BEGIN
            IF obj_description('compliance'::regnamespace,'pg_namespace') IS DISTINCT FROM 'synthetic overlay'
               OR to_regclass('compliance.command_revision') IS NOT NULL THEN
                RAISE EXCEPTION 'overlay changed';
            END IF;
            RAISE NOTICE 'overlay preserved';
        END $$;
        """,
    ])
    errors = [line for line in notices.splitlines() if any(w in line for w in ("ERROR:", "FATAL:", "PANIC:"))]
    assert len(errors) == 1 and "0006 requires a clean 0005" in errors[0], notices
    assert "NOTICE:  overlay preserved" in notices


def test_postgres_upgrade_preserves_receipt_and_rejects_unauthorized_writes(server):
    root, db = server
    for path in BASELINE:
        db.execute(path.read_text())
    install_identities_and_faults(db)
    assert db.execute("SELECT to_regclass('compliance.command_revision')").fetchone() == (None,)
    actors = "SELECT tenant_id,id,version FROM core.actor ORDER BY tenant_id,id"
    before = db.execute(actors).fetchall()
    db.execute(MIGRATION.read_text())
    db.execute(COMPLIANCE_SCHEMA_SQL)
    assert before and db.execute(actors).fetchall() == before
    assert counts(db) == (0,) * 4

    with persistent(root) as client:
        proof = create_proof(draft(client))
        created = write(client, "/materials", proof["payload"], key=proof["idempotency_key"])
        assert created.status_code == 201
        original = lookup(client, proof)
        assert original["kind"] == "accepted"
    assert counts(db) == (1,) * 4

    # Exercise WITH CHECK on a real, otherwise valid revision under the other tenant.
    with psycopg.connect(config(root).compliance_storage.dsn) as app:
        app.execute("SET LOCAL ROLE longhao_m14")
        app.execute("SELECT set_config('app.tenant_id',%s,true)", (str(TENANT),))
        row = app.execute("SELECT to_jsonb(v) FROM compliance.command_revision v").fetchone()[0]
        app.execute("SELECT set_config('app.tenant_id',%s,true)", (str(OTHER),))
        assert not app.execute("SELECT FROM compliance.command_revision").fetchall()
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
            app.execute("""
                INSERT INTO compliance.command_revision OVERRIDING USER VALUE
                SELECT * FROM jsonb_populate_record(NULL::compliance.command_revision, %s)
            """, (json.dumps(row),))
    with psycopg.connect(config(root, "other_test").compliance_storage.dsn) as wrong:
        wrong.execute("SET LOCAL ROLE longhao_m10")
        wrong.execute("SELECT set_config('app.tenant_id',%s,true)", (str(TENANT),))
        for statement in ("SELECT * FROM compliance.command_revision",
                          "INSERT INTO compliance.command_revision DEFAULT VALUES"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), wrong.transaction():
                wrong.execute(statement)

    with pytest.raises(psycopg.errors.CheckViolation, match="append-only evidence: command_revision"):
        db.execute("UPDATE compliance.command_revision SET projection='{}'")
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match="clean 0005"):
        db.execute(MIGRATION.read_text())
    db.execute("ROLLBACK")
    with persistent(root) as restarted:
        assert lookup(restarted, proof) == original
        replay = write(restarted, "/materials", proof["payload"], key=proof["idempotency_key"])
        assert replay.status_code == 201 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == created.json()
    assert counts(db) == (1,) * 4
