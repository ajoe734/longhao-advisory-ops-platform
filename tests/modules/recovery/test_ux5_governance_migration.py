"""UC-21 migration checks. Single-user metadata and real hosted application sessions."""
import json
import re

from database.tools.verify_database import GOVERNANCE_SCHEMA_SQL, ROOT, numbered_migrations
from test_ux5_governance_persistence import engine, offline_sql

BASE = [path for path in numbered_migrations() if path.name[:4] < "0010"]
MIGRATION, = (path for path in numbered_migrations() if path.name.startswith("0010_"))
REFUSAL = "0010 requires a clean 0009 baseline without a recovery schema"
LEDGER = "recovery.governance_revision"

# Include existing audit and idempotency records, which the shared seed leaves empty.
EVIDENCE = """
INSERT INTO core.audit_event (tenant_id,actor_id,action,resource_type,resource_id,correlation_id,
                              outcome,classification,occurred_at,event_hash)
SELECT tenant_id,id,'synthetic.prior','synthetic',gen_random_uuid(),gen_random_uuid(),
       'success','internal',clock_timestamp(),repeat('a',64) FROM core.actor;
INSERT INTO core.idempotency_record (tenant_id,actor_id,operation,idempotency_key,request_sha256,
                                     response_status,redacted_response,completed_at,expires_at)
SELECT tenant_id,id,'synthetic.prior','prior-key',repeat('b',64),200,jsonb_build_object('actor',id),
       clock_timestamp(),'infinity' FROM core.actor;
"""

# Identify every existing row by its real PK, including composite keys. Keep
# timestamps (including infinity), JSONB, bytea and numerics in PostgreSQL.
SNAPSHOT = """
SET TIME ZONE 'UTC';
DO $$
DECLARE
    rel regclass;
    keys text;
    rows_by_key jsonb;
BEGIN
    FOR rel IN SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE c.relkind='r' AND n.nspname !~ '^pg_'
                 AND n.nspname NOT IN ('information_schema','recovery') LOOP
        SELECT string_agg(format('t.%I',a.attname),',' ORDER BY k.position) INTO keys
        FROM pg_constraint p, unnest(p.conkey) WITH ORDINALITY k(num,position), pg_attribute a
        WHERE p.conrelid=rel AND p.contype='p' AND a.attrelid=rel AND a.attnum=k.num;
        IF keys IS NULL THEN RAISE EXCEPTION 'unkeyed table %', rel; END IF;
        EXECUTE format('SELECT jsonb_object_agg(jsonb_build_array(%s)::text,to_jsonb(t)) FROM %s t',
                       keys,rel) INTO rows_by_key;
        RAISE NOTICE 'snapshot=%', jsonb_build_array(rel::text,rows_by_key);
    END LOOP;
END $$;
"""

COLUMNS = """
DO $$
DECLARE ledger regclass := 'recovery.governance_revision'::regclass;
BEGIN
    IF EXISTS (SELECT FROM recovery.governance_revision) THEN RAISE EXCEPTION 'invented history'; END IF;
    RAISE NOTICE 'columns=%', (
        SELECT jsonb_agg(jsonb_build_array(a.attname,format_type(a.atttypid,a.atttypmod),
                                           a.attnotnull,pg_get_expr(d.adbin,d.adrelid)) ORDER BY a.attnum)
        FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE a.attrelid=ledger AND a.attnum>0 AND NOT a.attisdropped
    );
END $$;
"""


def check_columns(log):
    table, = [t for t in json.loads((ROOT / "catalog.json").read_text())["tables"] if t["name"] == LEDGER]
    assert table["immutable"] and table["module"] == "M14"
    aliases = {"timestamptz": "timestamp with time zone"}
    expected = [[c["name"], aliases.get(c["sql_type"], c["sql_type"]), c["required"], c["default"]]
                for c in table["columns"]]
    columns, = re.findall(r"NOTICE:\s+columns=(.+)", log)
    assert len(expected) == 10 and json.loads(columns) == expected


def test_clean_install(engine, capsys):
    log = offline_sql(engine, *(p.read_text() for p in numbered_migrations()), GOVERNANCE_SCHEMA_SQL, COLUMNS)
    check_columns(log)
    with capsys.disabled():
        print("OPS-24 clean numbered install, metadata and empty ledger verified")


def test_upgrade_preserves_every_key_and_column(engine, capsys):
    def snapshot(log):
        # Compare the actual canonical row text, without parsing decimals as floats.
        return {json.loads(line)[0]: line for line in re.findall(r"NOTICE:\s+snapshot=(.+)", log)}

    before = snapshot(offline_sql(engine, *(p.read_text() for p in BASE),
                                  (ROOT / "seeds/001_synthetic.sql").read_text(), EVIDENCE, SNAPSHOT))
    for table in ("tenant", "actor", "outbox", "audit_event", "idempotency_record", "object_asset"):
        assert json.loads(before["core." + table])[1]
    after = offline_sql(engine, MIGRATION.read_text(), GOVERNANCE_SCHEMA_SQL, COLUMNS, SNAPSHOT)
    check_columns(after)
    assert snapshot(after) == before
    with capsys.disabled():
        rows = sum(len(json.loads(line)[1] or {}) for line in before.values())
        print(f"OPS-24 upgrade preserved {len(before)} prior tables, {rows} rows by PK and every column")


def test_refuses_missing_baseline_and_occupied_namespace(engine):
    def refuse(*setup):
        offline_sql(engine, *setup, MIGRATION.read_text(), "ROLLBACK;", errors=[REFUSAL])

    refuse(*(p.read_text() for p in BASE[:-1]))
    refuse(BASE[-1].read_text(), "CREATE SCHEMA recovery;")
    refuse("CREATE VIEW recovery.prior AS SELECT 'synthetic original'::text AS marker;")
    offline_sql(engine, """
        DO $$ BEGIN
            IF (SELECT marker FROM recovery.prior) IS DISTINCT FROM 'synthetic original'
               OR to_regclass('recovery.governance_revision') IS NOT NULL
               OR has_schema_privilege('longhao_m14','recovery','USAGE') THEN
                RAISE EXCEPTION 'changed existing namespace';
            END IF;
        END $$;
    """)


def test_verifier_rejects_policy_trigger_and_acl_drift(engine, capsys):
    # These transactions introduce faults only. All roll back before the next check.
    policy = f"ALTER POLICY tenant_isolation ON {LEDGER}"
    isolation = [
        f"ALTER TABLE {LEDGER} NO FORCE ROW LEVEL SECURITY",
        f"{policy} TO longhao_m12", f"{policy} TO PUBLIC",
        f"{policy} USING (true)", f"{policy} WITH CHECK (false)",
        f"CREATE POLICY extra ON {LEDGER} USING (true)",
    ]
    guards = [f"ALTER TABLE {LEDGER} DISABLE TRIGGER {name}" for name in ("guard_revision", "no_truncate")]
    grants = [
        "REVOKE USAGE ON SCHEMA recovery FROM longhao_m14",
        "GRANT CREATE ON SCHEMA recovery TO longhao_m14",
        f"REVOKE SELECT (state) ON {LEDGER} FROM longhao_m14",
        f"REVOKE INSERT (audit_id) ON {LEDGER} FROM longhao_m14",
        f"GRANT SELECT ON {LEDGER} TO longhao_m14",
        f"GRANT INSERT (created_at) ON {LEDGER} TO longhao_m14",
        f"GRANT UPDATE (state) ON {LEDGER} TO longhao_m14",
        f"GRANT DELETE ON {LEDGER} TO longhao_m10",
        f"GRANT SELECT (response) ON {LEDGER} TO longhao_audit",
        f"GRANT INSERT (receipt_id) ON {LEDGER} TO PUBLIC",
        "GRANT SELECT (event_hash) ON core.audit_event TO longhao_m14",
    ]
    scripts, errors = [], []
    for changes, error in ((isolation, "invalid UC-21 tenant isolation"),
                           (guards, "invalid UC-21 evidence constraints"), (grants, "unexpected UC-21 grants")):
        for command in changes:
            scripts.extend([f"BEGIN; {command};", GOVERNANCE_SCHEMA_SQL, "ROLLBACK;"])
            errors.append(error)
    offline_sql(engine, *(p.read_text() for p in numbered_migrations()), GOVERNANCE_SCHEMA_SQL,
                *scripts, GOVERNANCE_SCHEMA_SQL, errors=errors)
    with capsys.disabled():
        print(f"OPS-24 refused {len(errors)} metadata faults between two clean checks")
