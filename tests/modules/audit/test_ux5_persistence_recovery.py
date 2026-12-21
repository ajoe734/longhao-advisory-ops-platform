"""UC-20 HTTP recovery, separate interpreters and a disposable hosted cluster."""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from modules.audit.evidence import directory
from modules.audit.repository import AuditConfig, AuditProviders, ObjectRef
from tests.modules.audit.verify_population_schema import SCHEMA, binaries
from qa.test_ux_v4_audit import ExtendedSyntheticAuth, OWNER, REVIEWER, get, identity, post
from tests.modules.audit.test_ux5_population_lock import ORIGINALS, PERIOD, POLICY, Source


def success(response):
    assert response.status_code in (200, 201), response.text
    return response.json()


def write_plan(client):
    draft = {**PERIOD, "title": "合成稽核", "kind": "project", "objective": "查核全部狀態",
             "reviewer_id": identity(client, REVIEWER)}
    plan = success(post(client, "/plans", draft))
    path = "/plans/" + plan["id"]
    success(post(client, path + "/approval", {"note": "合成核定"}, REVIEWER, version=1))
    for version, row in enumerate(reversed(ORIGINALS[::2]), 2):
        success(post(client, path + "/samples", {
            "source_event_id": row["id"], "selection_reason": "合成選樣", "collection_minutes": 10,
        }, version=version))
    packed = success(post(client, path + "/evidence-pack", {"note": "合成封包"}, version=4))
    paper = {"title": "合成底稿", "procedure": "核對控制紀錄", "conclusion": "發現待補佐證",
             "sample_ids": packed["evidence_pack"]["sample_ids"]}
    recorded = success(post(client, path + "/workpapers", paper, version=5))
    finding = {"title": "需補核決佐證", "description": "請提供合成改善紀錄", "severity": "high",
               "due_on": "2099-01-01", "workpaper_id": recorded["workpapers"][0]["id"],
               "responsible_unit": "finance", "owner_id": identity(client, OWNER)}
    return success(post(client, path + "/findings", finding, version=6))


class TestArchive:
    """Synthetic immutable object provider shared by the two interpreters."""
    __test__ = False

    def __init__(self, root):
        self.root = Path(root)

    def put(self, tenant, content):
        key = f"{tenant}-{uuid4()}"
        with (self.root / key).open("xb") as file:
            file.write(content)
        return ObjectRef(key, "1", "synthetic", UUID(int=804))

    def get(self, tenant, ref):
        assert ref.storage_key.startswith(f"{tenant}-")
        return (self.root / ref.storage_key).read_bytes()


class TestChain:
    @staticmethod
    def lock_prior_hash(db, tenant):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(tenant),))
        return db.execute("SELECT core.synthetic_prior()").fetchone()[0]


def platform(root, source):
    providers = AuditProviders(f"host={root} dbname=postgres user=audit_test", TestArchive(root),
                               TestChain(), directory, source, POLICY)
    config = AuditConfig(environment="test", audit_providers=providers)
    runtime = PlatformRuntime.bootstrap(config, authenticator=ExtendedSyntheticAuth())
    return TestClient(create_app(runtime))


def test_absent_database_is_not_a_memory_host(tmp_path):
    with platform(tmp_path, Source()) as client:
        assert get(client, "/workspace").status_code == 503
        assert post(client, "/plans", {**PERIOD, "title": "合成稽核", "kind": "project", "objective": "查核全部狀態",
                                       "reviewer_id": identity(client, REVIEWER)}).status_code == 503
        assert not client.app.state.runtime.store.outbox()


@pytest.fixture
def cluster():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("normal multi-session PostgreSQL requires the authorized hosted runner")
    pg = binaries()
    if pg is None:
        pytest.skip("PostgreSQL 16+ not installed")
    with TemporaryDirectory(prefix="audit15-") as root:
        data = Path(root) / "data"
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8", "--no-locale"],
                       env=env, check=True)
        ctl = [pg / "pg_ctl", "-D", data, "-w"]
        subprocess.run([*ctl, "start", "-l", Path(root) / "log", "-o", f"-h '' -k {root}"], env=env, check=True)
        try:
            with psycopg.connect(host=root, user="postgres", dbname="postgres", autocommit=True) as admin:
                for path in SCHEMA:
                    admin.execute(path.read_text())
                admin.execute("""
                    CREATE ROLE audit_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
                    GRANT USAGE ON SCHEMA internal_audit TO longhao_m14;
                    GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA internal_audit TO longhao_m14;
                    GRANT UPDATE ON internal_audit.plan TO longhao_m14;
                    CREATE FUNCTION core.synthetic_prior() RETURNS text LANGUAGE sql SECURITY DEFINER
                      SET search_path=pg_catalog AS $$
                        SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                        ORDER BY created_at DESC,id DESC LIMIT 1
                      $$;
                    CREATE FUNCTION core.synthetic_fail() RETURNS trigger LANGUAGE plpgsql AS $$
                      BEGIN RAISE EXCEPTION 'synthetic commit fault'; END $$;
                    CREATE CONSTRAINT TRIGGER synthetic_commit AFTER INSERT ON core.idempotency_record
                      DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.idempotency_key='rollback-commit')
                      EXECUTE FUNCTION core.synthetic_fail();
                """)
                tenant = SYNTHETIC_TENANT_ID
                admin.execute("INSERT INTO core.tenant(id,code) VALUES (%s,'audit'),(%s,'empty')", (tenant, UUID(int=93)))
                admin.execute("""INSERT INTO core.retention_policy(tenant_id,id,policy_code,policy_version,trigger_event)
                                 VALUES (%s,%s,'synthetic',1,'synthetic')""", (tenant, UUID(int=804)))
                for key in ("internal-auditor", REVIEWER, OWNER):
                    admin.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                                     VALUES (%s,%s,%s,'human','synthetic')""", (tenant, PERSONAS_BY_KEY[key].id, key))
                yield root, admin
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], env=env, check=True)


def parallel(send, keys):
    ready = Barrier(2)

    def call(key):
        ready.wait(timeout=10)
        return send(key)

    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(call, keys))


def test_postgres_restart_and_transactions(cluster):
    root, db = cluster

    def process(mode, *args):
        return json.loads(subprocess.check_output([sys.executable, "-m", "tests.modules.audit.test_ux5_persistence_recovery",
                                                   root, mode, *args], text=True))

    saved = process("write")
    assert saved["version"] == 7 and process("read", saved["id"]) == saved
    path = "/plans/" + saved["id"]
    lock = db.execute("SELECT lock_version,selection_version,pack_sha256 FROM internal_audit.sample_lock").fetchall()
    assert lock == [(5, 3, saved["evidence_pack"]["sha256"])]
    assert db.execute("SELECT count(*) FROM internal_audit.sample_capture").fetchone() == (2,)

    def effects():
        return db.execute("""
            SELECT version,(SELECT count(*) FROM core.idempotency_record),
                   (SELECT count(*) FROM core.audit_event WHERE outcome='success'),
                   (SELECT count(*) FROM core.outbox) FROM internal_audit.plan
        """).fetchall()

    assert effects() == [(7, 7, 7, 7)]
    source = Source()
    with platform(root, source) as client:
        assert get(client, path, "outside-tenant").status_code == 404
        assert success(get(client, "/workspace", "outside-tenant")) == {
            "plans": [], "assignments": [], "owners": [], "reviewers": [], "next_cursor": None,
        }
        assert get(client, path, OWNER).status_code == 403
        assert get(client, path, "dual-auditor").status_code == 404
        assert post(client, path + "/reports", {"note": "合成"}, "outside-tenant", version=7).status_code == 404
        evidence = path + "/samples/" + saved["samples"][0]["id"] + "/evidence"
        original = success(get(client, evidence, REVIEWER))
        source.rows = [row for row in source.rows if row["id"] != original["id"]]
        assert get(client, evidence, REVIEWER).status_code == 404
        assert success(get(client, path)) == saved
        finding = path + "/findings/" + saved["findings"][0]["id"]
        edit = {"summary": "合成改善說明", "evidence_text": "已補上文件"}

        def submit(key):
            return post(client, finding + "/remediation", edit, OWNER, version=7, key=key)

        assert submit("rollback-commit").status_code == 503
        assert effects() == [(7, 7, 7, 7)] and success(get(client, path)) == saved
        assert db.execute("SELECT count(*) FROM internal_audit.record WHERE kind='remediation'").fetchone() == (0,)
        first, second = parallel(submit, ["same-key", "same-key"])
        receipt = success(first)
        assert receipt == success(second)
        assert {r.headers["Idempotency-Replayed"] for r in (first, second)} == {"true", "false"}
        assert effects() == [(8, 8, 8, 8)]
        assert post(client, finding + "/remediation", {**edit, "summary": "改動"}, OWNER,
                    version=7, key="same-key").status_code == 409
        review = {"decision": "close", "submission_sha256": receipt["finding"]["submissions"][0]["sha256"],
                  "note": "異人複查"}

        def close(key, actor=REVIEWER):
            return post(client, finding + "/review", review, actor, version=8, key=key)

        assert close("owner-review", OWNER).status_code == 403
        assert close("lead-review", "internal-auditor").status_code == 403
        assert db.execute("SELECT count(*) FROM core.audit_event WHERE outcome='denied'").fetchone() == (1,)
        assert sorted(r.status_code for r in parallel(close, ["review-A", "review-B"])) == [200, 412]
        assert success(get(client, path))["findings"][0]["state"] == "closed"
        assert success(submit("same-key")) == receipt
        assert success(post(client, path + "/reports", {"note": "合成報告"}, version=9))["state"] == "reported"
        assert effects() == [(10, 10, 10, 10)]
        assert not client.app.state.runtime.store.outbox()


if __name__ == "__main__":
    with platform(sys.argv[1], Source()) as client:
        result = write_plan(client) if sys.argv[2] == "write" else success(get(client, "/plans/" + sys.argv[3]))
        print(json.dumps(result))
