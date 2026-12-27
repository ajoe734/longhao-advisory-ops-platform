"""UC-20 HTTP recovery, separate interpreters and a disposable hosted cluster."""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import UUID, uuid4

import psycopg
import pytest

from qa.test_ux_v4_audit import PLAN_DETAILS
from fastapi.testclient import TestClient

from database.tools.verify_database import numbered_migrations
from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from modules.audit.evidence import audit_schema, directory, wire_time
from modules.audit.repository import AuditConfig, AuditProviders, ObjectRef
from tests.modules.audit.verify_population_schema import binaries
from qa.test_ux_v4_audit import operating_proof
from qa.test_ux_v4_audit import PREFIX, auth, ExtendedSyntheticAuth, OTHER_OWNER, OWNER, REVIEWER, denied, get, identity, post
from tests.modules.audit.test_ux5_population_lock import MANIFEST, ORIGINALS, PERIOD, POLICY, Source
from tests.modules.audit.test_ux5_workpaper_response import EXPLANATION, RESPOND, responses_of


def success(response):
    assert response.status_code in (200, 201), response.text
    return response.json()


def write_plan(client):
    draft = {**PERIOD, "title": "合成稽核", "kind": "project", "objective": "查核全部狀態",
             **PLAN_DETAILS, "reviewer_id": identity(client, REVIEWER)}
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


def proof_asset(client, tenant=SYNTHETIC_TENANT_ID):
    from modules.audit.postgres_repository import PostgresRepository
    runtime = client.app.state.runtime
    repo = PostgresRepository(runtime.catalog, runtime.config.audit_providers)
    with repo.transaction(tenant, write=True) as tx:
        return str(tx.asset({"synthetic": "control evidence"}))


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
                                       **PLAN_DETAILS, "reviewer_id": identity(client, REVIEWER)}).status_code == 503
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
                for path in numbered_migrations():
                    admin.execute(path.read_text(encoding="utf-8"))
                admin.execute("""
                    CREATE ROLE audit_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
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
                admin.execute("""INSERT INTO core.retention_policy(tenant_id,id,policy_code,policy_version,trigger_event)
                                 VALUES (%s,%s,'foreign',1,'synthetic')""", (UUID(int=93), UUID(int=804)))
                for key in ("internal-auditor", REVIEWER, OWNER, "compliance-supervisor"):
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


def restart_source():
    """Seal one read and one write in the hosted restart scenario."""
    from modules.audit.population import digest, select

    source = Source()
    source.rows[0]["action"] = "m14.get_evidence_export"
    manifest = [dict(MANIFEST[0], source_sha256=digest(source.rows[0])), *MANIFEST[1:]]
    source.proof["manifest_sha256"] = digest(manifest)
    assert set(select(dict(source.proof, manifest=manifest), POLICY)) == {row["id"] for row in ORIGINALS[::2]}
    return source


def test_postgres_restart_and_transactions(cluster, monkeypatch):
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
    source = restart_source()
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
        edit = {"summary": "合成改善說明", "evidence_text": "已補上文件", **operating_proof(), "evidence_asset_ids": [proof_asset(client)]}

        base = datetime.fromisoformat(saved["findings"][0]["created_at"]).replace(hour=0, minute=0)
        monkeypatch.setattr("modules.audit.evidence.utc_now", lambda: base + timedelta(days=9))
        edit.update(control_period_start=(base + timedelta(days=2)).date().isoformat(),
                    control_period_end=(base + timedelta(days=8)).date().isoformat())
        for changes in ({"control_period_end": (base + timedelta(days=10)).date().isoformat()},
                        {"control_period_start": (base - timedelta(days=1)).date().isoformat()}):
            denied(post(client, finding + "/remediation", {**edit, **changes}, OWNER, version=7),
                   422, "AUDIT_INVALID_REQUEST")
            assert effects() == [(7, 7, 7, 7)] and success(get(client, path)) == saved

        foreign = {**edit, "evidence_asset_ids": [proof_asset(client, UUID(int=93))]}
        denied(post(client, finding + "/remediation", foreign, OWNER, version=7), 422, "AUDIT_INVALID_REQUEST")
        assert effects() == [(7, 7, 7, 7)] and success(get(client, path)) == saved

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
        monkeypatch.setattr("modules.audit.evidence.utc_now", lambda: base + timedelta(days=10))
        new_subject = str(uuid4())
        fresh_id = source.fresh_event()
        source.rows[-1].update(aggregate_id=new_subject, occurred_at=wire_time(base + timedelta(days=9, hours=12)))
        fresh_read = source.fresh_event()
        source.rows[-1].update(action="m14.get_evidence_export", aggregate_id=new_subject,
                               occurred_at=wire_time(base + timedelta(days=10)))
        review = {"decision": "close", "recheck_sample_ids": [fresh_id, fresh_read], "submission_sha256": receipt["finding"]["submissions"][0]["sha256"],
                  "note": "異人複查"}

        def close(key, actor=REVIEWER):
            return post(client, finding + "/review", review, actor, version=8, key=key)

        before_review = success(get(client, path))
        early = source.fresh_event()
        source.rows[-1].update(action="m14.get_evidence_export", occurred_at=wire_time(base + timedelta(days=5)))
        own = source.fresh_event()
        source.rows[-1].update(action="m14.get_evidence_export", actor_id=identity(client, REVIEWER),
                               occurred_at=wire_time(base + timedelta(days=10)))
        read = source.fresh_event()
        source.rows[-1].update(action="m14.get_revenue_run", occurred_at=wire_time(base + timedelta(days=10)))
        for invalid in (saved["samples"][0]["id"], early, read, own):
            denied(post(client, finding + "/review", {**review, "recheck_sample_ids": [invalid]}, REVIEWER,
                        version=8), 422, "AUDIT_INVALID_REQUEST")
            assert effects() == [(8, 8, 8, 8)] and success(get(client, path)) == before_review

        assert close("owner-review", OWNER).status_code == 403
        assert close("lead-review", "internal-auditor").status_code == 403
        assert db.execute("SELECT count(*) FROM core.audit_event WHERE outcome='denied'").fetchone() == (1,)
        assert sorted(r.status_code for r in parallel(close, ["review-A", "review-B"])) == [200, 412]
        closed = process("read", saved["id"])
        assert closed["findings"][0]["state"] == "closed"
        assert closed["findings"][0]["reviews"][0]["recheck_sample_ids"] == review["recheck_sample_ids"]
        assert closed["evidence_pack"] == saved["evidence_pack"]
        from modules.audit.postgres_repository import PostgresRepository
        runtime = client.app.state.runtime
        repo = PostgresRepository(runtime.catalog, runtime.config.audit_providers)
        restored = repo.load(SYNTHETIC_TENANT_ID, UUID(saved["id"]))
        captured, observed = restored["findings"][0]["reviews"][0]["recheck_originals"]
        assert observed["snapshot"]["id"] == fresh_read
        assert observed["snapshot"]["action"] == "m14.get_evidence_export"
        assert observed["snapshot"]["actor_id"] != identity(client, REVIEWER)
        assert captured["snapshot"]["aggregate_id"] == new_subject
        assert captured["snapshot"]["id"] == review["recheck_sample_ids"][0]
        assert db.execute("SELECT count(*) FROM internal_audit.sample_capture").fetchone() == (2,)
        assert success(submit("same-key")) == receipt
        assert success(post(client, path + "/reports", {"note": "合成報告"}, version=9))["state"] == "reported"
        assert effects() == [(10, 10, 10, 10)]
        assert not client.app.state.runtime.store.outbox()


        recurrence = success(post(client, finding + "/recurrence", {
            "title": "查核再發", "description": "再次失效", "severity": "high", "due_on": "2099-02-01",
            "workpaper_id": saved["workpapers"][0]["id"], "owner_id": identity(client, OWNER),
            "responsible_unit": "finance",
        }, version=10))
        assert recurrence["report_history"][0]["finding_ids"] == [saved["findings"][0]["id"]]
        assert recurrence["findings"][-1]["related_finding_id"] == saved["findings"][0]["id"]
        assert effects() == [(11, 11, 11, 11)]


def test_postgres_return_revise_scope_gap_access_and_amendment(cluster):
    root, db = cluster
    source = Source()
    with platform(root, source) as client:
        removed = {"aggregate_type": "invoice", "aggregate_id": str(uuid4())}
        draft = {**PERIOD, "title": "新範圍", "kind": "annual", "objective": "範圍投影",
                 **PLAN_DETAILS, "reviewer_id": identity(client, REVIEWER)}
        plan = success(post(client, "/plans", {**draft, "scopes": [removed]}))
        path = "/plans/" + plan["id"]
        success(post(client, path + "/approval", {"decision": "return", "note": "修正範圍"}, REVIEWER, version=1))
        revised = success(client.patch(PREFIX + path, json=draft, headers={
            **auth("internal-auditor"), "If-Match": '"2"', "Idempotency-Key": str(uuid4()),
        }))
        assert revised["version"] == 3 and revised["approval_returns"][0]["note"] == "修正範圍"
        success(post(client, path + "/approval", {"note": "核准"}, REVIEWER, version=3))
        rows = db.execute("SELECT source_type,subject_id FROM internal_audit.scope WHERE plan_id=%s",
                          (plan["id"],)).fetchall()
        assert set(rows) == {(item["aggregate_type"], UUID(item["aggregate_id"])) for item in PERIOD["scopes"]}
        source.proof["complete"] = False
        gap = success(post(client, path + "/population-gaps", {"note": "待補足"}, version=4))
        assert gap["population_gaps"][0]["code"] == "AUDIT_POPULATION_UNVERIFIED"
        key = str(uuid4())
        patch = {"resource_impact": "新增查核工時"}
        amendment = success(post(client, path + "/amendments", patch, version=5, key=key))
        requested = success(post(client, path + "/access-requests", {
            "purpose": "internal_audit", "scope": "restricted_aml", "reason": "底稿調閱",
        }, version=5))
        route = path + "/access-requests/" + requested["access_requests"][0]["id"] + "/decision"
        success(post(client, route, {"decision": "approve", "note": "核對用途"}, "compliance-supervisor", version=6))
        replay = post(client, path + "/amendments", patch, version=5, key=key)
        assert replay.headers["Idempotency-Replayed"] == "true" and success(replay) == amendment
    with platform(root, source) as client:
        plan = success(get(client, path))
        assert plan["version"] == 7 and plan["access_requests"][0]["state"] == "approve"
        assert plan["population_gaps"] == gap["population_gaps"]
        assert db.execute("SELECT count(*) FROM core.outbox").fetchone() == (8,)


def test_postgres_http_workpaper_response(cluster, capsys):
    root, db = cluster
    with platform(root, Source()) as client:
        saved = write_plan(client)
        paper = saved["workpapers"][0]
        finding = saved["findings"][0]
        path = f"/plans/{saved['id']}/workpapers/{paper['id']}/responses"
        body = {"explanation": EXPLANATION, "evidence_status": "original_not_found"}

        def rows():
            return [db.execute(f"SELECT to_jsonb(t) FROM {table} t ORDER BY to_jsonb(t)::text").fetchall() for table in (
                "internal_audit.plan", "internal_audit.record", "core.object_asset", "core.idempotency_record",
                "core.outbox",
            )]

        def denials():
            return db.execute("""SELECT action,redacted_changes FROM core.audit_event
                                 WHERE outcome='denied' ORDER BY created_at""").fetchall()

        def unauthorized(target, value, actor, version, status, code):
            before, logged = rows(), denials()
            denied(post(client, target, value, actor, version=version), status, code)
            assert rows() == before and denials() == [*logged, (RESPOND, {code: "changed"})]

        # Unregistered denied actors fail closed without leaving writes.
        before = rows(), denials()
        for actor in (OTHER_OWNER, "outside-tenant"):
            denied(post(client, path, body, actor, version=7), 503, "AUDIT_PERSISTENCE_UNAVAILABLE")
        assert (rows(), denials()) == before

        for tenant, actor in ((SYNTHETIC_TENANT_ID, PERSONAS_BY_KEY[OTHER_OWNER].id), (UUID(int=93), UUID(int=92))):
            db.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                          VALUES (%s,%s,'synthetic-refused','human','synthetic')""", (tenant, actor))

        unauthorized(path, body, OTHER_OWNER, 7, 404, "AUDIT_WORKPAPER_NOT_FOUND")
        unauthorized(path, body, "outside-tenant", 7, 404, "AUDIT_PLAN_NOT_FOUND")
        unauthorized(path, body, REVIEWER, 7, 403, "AUTHORIZATION_DENIED")

        before = rows()
        denied(post(client, path, body, OWNER, version=7, key="rollback-commit"), 503, "AUDIT_PERSISTENCE_UNAVAILABLE")
        denied(post(client, path, body, OWNER, version=6), 412, "STALE_AGGREGATE_VERSION")
        assert rows() == before

        created = responses_of(post(client, path, body, OWNER, version=7, key="explain-once"), 201, 8, replayed=False)
        committed = rows()
        replay = post(client, path, body, OWNER, version=7, key="explain-once")
        assert responses_of(replay, 201, 8, replayed=True) == created and rows() == committed

    with platform(root, Source()) as client:
        assert success(get(client, path, OWNER)) == created
        assert success(get(client, path, REVIEWER)) == created
        published = success(get(client, f"/plans/{saved['id']}"))
        assert audit_schema("AuditPlanDetail").is_valid(published)
        assert published["workpapers"] == [paper] and published["findings"] == [finding]
    with capsys.disabled():
        print("\nAUDIT_WORKPAPER_RESPONSE_PG completed")


if __name__ == "__main__":
    with platform(sys.argv[1], restart_source()) as client:
        result = write_plan(client) if sys.argv[2] == "write" else success(get(client, "/plans/" + sys.argv[3]))
        print(json.dumps(result))
