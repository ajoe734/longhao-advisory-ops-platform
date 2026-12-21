"""UC-20 numbered migrations only. Offline checks never claim runtime RLS."""
import json
import os
import re
import subprocess

import pytest

from database.tools.verify_database import AUDIT_SCHEMA_SQL, ROOT, numbered_migrations
from tests.modules.audit.verify_population_schema import binaries

BASELINE = [path for path in numbered_migrations() if path.name[:4] <= "0006"]
MIGRATION, = (path for path in numbered_migrations() if path.name.startswith("0007_"))


@pytest.fixture
def offline(tmp_path):
    pg = binaries()
    if not pg:
        pytest.skip("PostgreSQL 16+ required for offline migration checks")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    data = tmp_path / "data"
    subprocess.run([pg / "initdb", "-D", data, "-U", "postgres", "-A", "trust",
                    "--no-locale", "-E", "UTF8"], check=True, env=env, capture_output=True)

    def execute(*parts, refusal=None):
        # Separate complete files by blank lines, retaining transaction boundaries.
        script = "\n\n".join("\n".join(line for line in part.splitlines() if line.strip())
                              for part in parts) + "\n\n"
        result = subprocess.run(
            [pg / "postgres", "--single", "-j", "-D", data, "-c", "log_min_messages=notice",
             "-c", "shared_memory_type=mmap", "-c", "dynamic_shared_memory_type=mmap", "postgres"],
            input=script, text=True, check=True, capture_output=True, env=env,
        )
        errors = [line for line in result.stderr.splitlines() if re.search(r"\b(ERROR|FATAL|PANIC):", line)]
        if refusal:
            assert len(errors) == 1 and refusal in errors[0], errors
        else:
            assert not errors, errors
        return result.stderr

    return execute


def test_numbered_install_supports_repository(offline):
    # PostgresRepository.transaction resolves these relations before any handler runs.
    offline(*(path.read_text() for path in numbered_migrations()), """
        SET ROLE longhao_m14;
        SELECT 'internal_audit.plan'::regclass, 'internal_audit.scope'::regclass,
               'internal_audit.sample'::regclass, 'internal_audit.record'::regclass,
               'internal_audit.population'::regclass, 'internal_audit.selection'::regclass,
               'internal_audit.sample_capture'::regclass, 'internal_audit.sample_lock'::regclass;
    """, "RESET ROLE;", AUDIT_SCHEMA_SQL)


def test_seeded_upgrade_and_catalog(offline):
    # Compare the persisted object references and event, including every column.
    snapshot = """
        SET TIME ZONE 'UTC';
        DO $$ BEGIN
            RAISE NOTICE 'history=%', jsonb_build_array(
                (SELECT jsonb_agg(to_jsonb(a) ORDER BY tenant_id,id) FROM core.object_asset a),
                (SELECT jsonb_agg(to_jsonb(o) ORDER BY tenant_id,id) FROM core.outbox o)
            );
        END $$;
    """
    before = offline(*(path.read_text() for path in BASELINE),
                     (ROOT / "seeds/001_synthetic.sql").read_text(), snapshot)
    after = offline(MIGRATION.read_text(), AUDIT_SCHEMA_SQL, snapshot, """
        DO $$
        DECLARE rel regclass; populated boolean;
        BEGIN
            FOR rel IN SELECT oid FROM pg_class
                       WHERE relnamespace='internal_audit'::regnamespace AND relkind='r' LOOP
                EXECUTE format('SELECT EXISTS (SELECT FROM %s)', rel) INTO populated;
                IF populated THEN RAISE EXCEPTION 'invented history in %', rel; END IF;
                RAISE NOTICE 'columns=%', jsonb_build_array(rel::text, (
                    SELECT jsonb_agg(jsonb_build_array(attname, format_type(atttypid,atttypmod), attnotnull)
                                     ORDER BY attnum)
                    FROM pg_attribute WHERE attrelid=rel AND attnum>0 AND NOT attisdropped
                ));
            END LOOP;
        END $$;
    """)

    def notices(log, name):
        return [json.loads(value) for value in re.findall(rf"NOTICE:\s+{name}=(.+)", log)]

    history, = notices(before, "history")
    assert all(history) and notices(after, "history") == [history]
    aliases = {"char(64)": "character(64)", "timestamptz": "timestamp with time zone"}
    expected = {
        table["name"]: [[col["name"], aliases.get(col["sql_type"], col["sql_type"]), col["required"]]
                        for col in table["columns"]]
        for table in json.loads((ROOT / "catalog.json").read_text())["tables"]
        if table["name"].startswith("internal_audit.")
    }
    assert len(expected) == 8 and dict(notices(after, "columns")) == expected


@pytest.mark.parametrize("overlay", [False, True], ids=["missing-0006", "existing-namespace"])
def test_unsafe_baseline_is_preserved(offline, overlay):
    paths = BASELINE if overlay else [path for path in BASELINE if path.name[:4] < "0006"]
    offline(*(path.read_text() for path in paths))
    if overlay:
        offline("CREATE SCHEMA internal_audit; COMMENT ON SCHEMA internal_audit IS 'synthetic overlay';")
    offline(MIGRATION.read_text(), "ROLLBACK;", refusal="0007 requires a clean 0006")
    result = offline("""
        DO $$ BEGIN
            IF to_regclass('internal_audit.plan') IS NOT NULL THEN
                RAISE EXCEPTION 'partial 0007';
            END IF;
            RAISE NOTICE 'existing=%', obj_description(to_regnamespace('internal_audit'), 'pg_namespace');
        END $$;
    """)
    assert ("existing=synthetic overlay" if overlay else "existing=<NULL>") in result


def test_verifier_detects_missing_runtime_privilege(offline):
    offline(*(path.read_text() for path in numbered_migrations()))
    offline("REVOKE INSERT ON internal_audit.sample_lock FROM longhao_m14;",
            AUDIT_SCHEMA_SQL, refusal="unexpected UC-20 grants on internal_audit.sample_lock")
