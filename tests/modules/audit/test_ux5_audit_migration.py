"""UC-20 migration safety. Runtime authorization needs the hosted cluster."""
import json
import os
import re
import shutil
import subprocess
import sys
from hashlib import sha256
from uuid import UUID

import psycopg
import pytest
from psycopg import sql

from database.tools.verify_database import AUDIT_SCHEMA_SQL, ROOT, numbered_migrations
from modules.audit.postgres_repository import PostgresRepository, snapshot_id
from modules.audit.repository import ObjectRef
from qa.test_ux_v4_audit import OWNER, REVIEWER, get, post
from tests.modules.audit import test_ux5_persistence_recovery as recovery
from tests.modules.audit.test_ux5_population_lock import ORIGINALS, TENANT
from tests.modules.audit.test_ux5_population_schema import ASSERTIONS, reject
from tests.modules.audit.verify_population_schema import binaries

BASELINE = [path for path in numbered_migrations() if path.name[:4] <= "0006"]
MIGRATION, = (path for path in numbered_migrations() if path.name.startswith("0007_"))
TABLES = ("plan", "scope", "sample", "record", "population", "selection", "sample_capture", "sample_lock")
cluster = recovery.cluster
# write_plan captures the denied write first, then the successful read.
CAPTURE_ORDER = (ORIGINALS[2], dict(ORIGINALS[0], action="m14.get_evidence_export"))


@pytest.fixture
def offline(tmp_path):
    pg = binaries()
    if not pg:
        pytest.skip("PostgreSQL 16+ required for offline migration checks")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    data = tmp_path / "data"
    try:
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

        yield execute
    finally:
        shutil.rmtree(data, ignore_errors=True)


def test_numbered_install_supports_repository(offline):
    # PostgresRepository.transaction resolves these relations before any handler runs.
    relations = ", ".join(f"'internal_audit.{name}'::regclass" for name in TABLES)
    offline(*(path.read_text() for path in numbered_migrations()),
            f"SET ROLE longhao_m14; SELECT {relations};", "RESET ROLE;", AUDIT_SCHEMA_SQL)


def test_numbered_grants_reject_unauthorized_statements(offline):
    # Check privileges before row triggers. No fixture grants, even on empty
    # tables. The hosted suite separately checks row visibility with a login.
    checks = [ASSERTIONS, "SET ROLE longhao_m14;"]
    for name in TABLES:
        table = "internal_audit." + name
        checks.append(reject(name + " delete", f"DELETE FROM {table}", "42501"))
        checks.append(reject(name + " truncate", f"TRUNCATE {table} CASCADE", "42501"))
        if name != "plan":
            checks.append(reject(name + " update", f"UPDATE {table} SET plan_id=plan_id", "42501"))
    for role in ("longhao_m10", "longhao_audit", "longhao_aml_audit"):
        checks.append(f"RESET ROLE; SET ROLE {role};")
        checks.append(reject(role + " read", "SELECT * FROM internal_audit.plan", "42501"))
        checks.append(reject(role + " insert", "INSERT INTO internal_audit.plan DEFAULT VALUES", "42501"))
    log = offline(*(path.read_text() for path in numbered_migrations()), *checks)
    assert log.count("rejected (42501)") == 29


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


@pytest.mark.parametrize("change", [
    "ALTER POLICY tenant_isolation ON internal_audit.sample USING (false)",
    "ALTER POLICY tenant_isolation ON internal_audit.sample WITH CHECK (false)",
    "ALTER POLICY tenant_isolation ON internal_audit.sample TO longhao_m10",
    "CREATE POLICY extra_filter ON internal_audit.sample AS RESTRICTIVE FOR SELECT USING (false)",
], ids=["read-filter", "write-filter", "wrong-role", "extra-policy"])
def test_verifier_detects_tenant_policy_drift(offline, change):
    # FORCE and non-null predicates alone don't ensure M14 can use the tenant's rows.
    offline(*(path.read_text() for path in numbered_migrations()))
    offline(change + ";", AUDIT_SCHEMA_SQL, refusal="missing UC-20 tenant isolation on internal_audit.sample")


@pytest.mark.parametrize("table, trigger", [
    ("population", "initial_selection"),
    ("record", "bound_seal"),
    ("sample_capture", "verified_capture"),
])
def test_verifier_detects_disabled_binding(offline, table, trigger):
    offline(*(path.read_text() for path in numbered_migrations()))
    offline(f"ALTER TABLE internal_audit.{table} DISABLE TRIGGER {trigger};",
            AUDIT_SCHEMA_SQL, refusal=f"missing UC-20 binding {trigger} on internal_audit.{table}")


def test_unbound_seal_rolls_back_at_commit(offline):
    # This is a malformed write to the real deferred constraint. The hosted
    # test below separately exercises commit failure through the HTTP handler.
    offline(*(path.read_text() for path in numbered_migrations()),
            (ROOT / "seeds/001_synthetic.sql").read_text(), """
        INSERT INTO internal_audit.plan
            (tenant_id,id,plan_kind,status,lead_id,reviewer_id,period_start,period_end,scope_sha256)
        SELECT a.tenant_id,gen_random_uuid(),'project','fieldwork',a.id,b.id,'2025-01-01','2025-02-01',repeat('a',64)
        FROM core.actor a JOIN core.actor b USING (tenant_id)
        WHERE a.subject_ref='synthetic:analyst' AND b.subject_ref='synthetic:compliance';
    """)
    log = offline("""
        BEGIN;
        SELECT set_config('app.tenant_id',(SELECT tenant_id::text FROM internal_audit.plan),true);
        SET LOCAL ROLE longhao_m14;
        UPDATE internal_audit.plan SET status='evidence_ready';
        INSERT INTO internal_audit.record
            (tenant_id,plan_id,id,kind,actor_id,document_asset_id,document_sha256)
        SELECT p.tenant_id,p.id,gen_random_uuid(),'seal',p.lead_id,a.id,a.sha256
        FROM internal_audit.plan p JOIN core.object_asset a USING (tenant_id)
        WHERE a.classification='internal' LIMIT 1;
        DO $$ BEGIN
            IF (SELECT version FROM internal_audit.plan) = 2 AND EXISTS (SELECT FROM internal_audit.record) THEN
                RAISE NOTICE 'pending seal and version';
            END IF;
        END $$;
    """, "COMMIT;", refusal="unbound seal")
    assert "pending seal and version" in log
    offline("""
        DO $$ BEGIN
            IF (SELECT version FROM internal_audit.plan WHERE status='fieldwork') IS DISTINCT FROM 1
               OR EXISTS (SELECT FROM internal_audit.record) THEN
                RAISE EXCEPTION 'partial commit';
            END IF;
        END $$;
    """)


def check_runtime_access(root, tables):
    # Use the same unprivileged login as the HTTP repository. Each write reuses
    # a valid committed row so that a duplicate-key error cannot pass for RLS.
    with psycopg.connect(host=root, user="audit_test", dbname="postgres") as app:
        app.execute("SET LOCAL ROLE longhao_m14")
        for table in tables:
            name = sql.Identifier("internal_audit", table)
            read = sql.SQL("SELECT to_jsonb(t) FROM {} t").format(name)
            app.execute("SELECT set_config('app.tenant_id',%s,true)", (TENANT,))
            row, = app.execute(read).fetchone()
            assert app.execute("SELECT row_security_active(%s::regclass)", ("internal_audit." + table,)).fetchone()[0]
            with pytest.raises(psycopg.errors.InsufficientPrivilege), app.transaction():
                app.execute(sql.SQL("DELETE FROM {}").format(name))
            if table != "plan":
                with pytest.raises(psycopg.errors.InsufficientPrivilege), app.transaction():
                    app.execute(sql.SQL("UPDATE {} SET plan_id=plan_id").format(name))
            app.execute("SELECT set_config('app.tenant_id',%s,true)", (str(UUID(int=93)),))
            assert not app.execute(read).fetchall()
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"), app.transaction():
                app.execute(sql.SQL("INSERT INTO {0} SELECT * FROM jsonb_populate_record(NULL::{0}, %s)")
                            .format(name), (json.dumps(row),))
            app.execute("SET LOCAL app.tenant_id = ''")
            assert not app.execute(read).fetchall()


def check_archived_originals(client, saved):
    # HTTP reads the snapshot embedded in the current plan. Also follow each
    # capture's own asset reference so a broken historical object cannot hide.
    runtime = client.app.state.runtime
    repository = PostgresRepository(runtime.catalog, runtime.config.audit_providers)
    tenant = UUID(TENANT)
    with repository.transaction(tenant) as tx:
        rows = tx.db.execute("""
            SELECT c.sample_id, c.capture_version, w.event_version,
                   a.sha256, a.byte_length, a.storage_key, a.object_version, a.key_ref, a.retention_policy_id
            FROM internal_audit.sample_capture c
            JOIN internal_audit.selection w USING (tenant_id, plan_id, selection_version, source_event_id)
            JOIN internal_audit.sample s ON (s.tenant_id, s.plan_id, s.id) = (c.tenant_id, c.plan_id, c.sample_id)
            JOIN core.object_asset a ON (a.tenant_id, a.id) = (s.tenant_id, s.snapshot_asset_id)
            WHERE c.tenant_id=%s AND c.plan_id=%s ORDER BY c.capture_position
        """, (tenant, UUID(saved["id"]))).fetchall()
    for version, (row, sample, original) in enumerate(
        zip(rows, saved["samples"], CAPTURE_ORDER, strict=True), start=3
    ):
        sample_id, captured, event_version, checksum, length, *asset = row
        assert (str(sample_id), captured, event_version) == (sample["id"], version, 1)
        ref = ObjectRef(*asset)
        assert ref.object_version == "1"
        content = repository.providers.archive.get(tenant, ref)
        assert len(content) == length and sha256(content).hexdigest() == checksum == sample["source_sha256"]
        assert json.loads(content) == original
        evidence = recovery.success(get(client, f"/plans/{saved['id']}/samples/{sample_id}/evidence", REVIEWER))
        assert evidence == {**original, "captured_at": sample["captured_at"], "source_sha256": checksum}


def test_reinstall_refused_with_committed_receipt_and_originals(cluster):
    root, db = cluster
    db.execute(AUDIT_SCHEMA_SQL)
    saved = json.loads(subprocess.check_output([
        sys.executable, "-m", recovery.__name__, root, "write",
    ], text=True))
    tables = [name for name, in db.execute("""
        SELECT relname FROM pg_class WHERE relnamespace='internal_audit'::regnamespace AND relkind='r'
    """)]
    assert len(tables) == 8
    check_runtime_access(root, tables)

    def history():
        relations = [("internal_audit", table) for table in tables]
        relations += [("core", table) for table in ("object_asset", "idempotency_record", "outbox", "audit_event")]
        return {key: db.execute(sql.SQL("SELECT to_jsonb(t) FROM {} t ORDER BY 1")
                                .format(sql.Identifier(*key))).fetchall() for key in relations}

    before = history()
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match="clean 0006"):
        db.execute(MIGRATION.read_text())
    db.execute("ROLLBACK")
    path = "/plans/" + saved["id"]
    key, receipt = db.execute("""
        SELECT idempotency_key,redacted_response FROM core.idempotency_record
        WHERE redacted_response->>'version'='5'
    """).fetchone()
    assert receipt["plan_id"] == saved["id"]
    assert db.execute("SELECT object_version FROM core.object_asset WHERE tenant_id=%s AND id=%s",
                      (TENANT, snapshot_id(UUID(saved["id"]), 5))).fetchone() == ("1",)
    source = recovery.restart_source()
    with recovery.platform(root, source) as restarted:
        assert recovery.success(get(restarted, path)) == saved
        replay = post(restarted, path + "/evidence-pack", {"note": "合成封包"}, version=4, key=key)
        assert recovery.success(replay)["version"] == 5 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json()["evidence_pack"] == saved["evidence_pack"]
        assert replay.json()["samples"] == saved["samples"]
        # A later provider revision must not replace either archived original.
        for row in source.rows:
            row["after_sha256"] = "b" * 64
        check_archived_originals(restarted, saved)
        assert history() == before

        # The isolated cluster injects a deferred receipt failure for this key.
        # Compare all rows, including object references and the previous seal.
        def remediate():
            return post(restarted, path + "/findings/" + saved["findings"][0]["id"] + "/remediation",
                        {"summary": "合成改善說明", "evidence_text": "已補上文件"},
                        OWNER, version=7, key="rollback-commit")

        assert remediate().status_code == 503
        assert history() == before
        db.execute("DROP TRIGGER synthetic_commit ON core.idempotency_record")
        retry = remediate()
        result = recovery.success(retry)
        assert retry.headers["Idempotency-Replayed"] == "false"
        assert recovery.success(get(restarted, path))["version"] == 8
        committed = history()
        replay = remediate()
        assert recovery.success(replay) == result and replay.headers["Idempotency-Replayed"] == "true"
        assert history() == committed



def test_restart_originals_after_provider_revision(monkeypatch):
    """Exercise the hosted writer and HTTP archive expectations without a PG server."""
    from functools import partial

    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.synthetic_world import existing_world
    from modules.audit import http
    from modules.audit.service import AuditService

    monkeypatch.setattr(http, "AuditService", partial(AuditService, sampling_policy=recovery.POLICY))
    runtime = recovery.PlatformRuntime.bootstrap(PlatformConfig(environment="test"),
                                                 authenticator=recovery.ExtendedSyntheticAuth())
    provider = recovery.restart_source()
    finance = existing_world(runtime).service("M14", "service")
    monkeypatch.setattr(finance, "list_audit_events", provider.list_audit_events)
    monkeypatch.setattr(finance, "audit_population_manifest", provider.audit_population_manifest, raising=False)
    with recovery.TestClient(recovery.create_app(runtime)) as client:
        saved = recovery.write_plan(client)
        for row in provider.rows:
            row["after_sha256"] = "b" * 64
        for sample, original in zip(saved["samples"], CAPTURE_ORDER, strict=True):
            path = f"/plans/{saved['id']}/samples/{sample['id']}/evidence"
            evidence = recovery.success(get(client, path, REVIEWER))
            assert evidence == {**original, "captured_at": sample["captured_at"], "source_sha256": sample["source_sha256"]}
