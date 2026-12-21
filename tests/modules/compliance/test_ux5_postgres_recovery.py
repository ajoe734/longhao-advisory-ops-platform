"""UC-18 recovery via the registered module, using synthetic identities and assets only."""
import multiprocessing
import os
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import UUID, uuid4, uuid5

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig, ROOT
from longhao_platform.http import create_app
from longhao_platform.store import command_fingerprint
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Command, PlatformError, Request
from modules.compliance.http import SyntheticEvidencePort, _MATERIAL_NAMESPACE
from modules.compliance.repository import ComplianceConfig, PostgresConfig
from modules.compliance.service import (
    CREATE, DECIDE, MATERIAL, POLICY, POLICY_DECIDE, PROPOSE, REVISE, SUBMIT, USE, ComplianceService,
)
from qa.test_ux_v4_compliance import (
    AUDITOR, MARKETING, PREFIX, REVIEWER, SUPERVISOR, TestAuthenticator as SyntheticIssuer,
    asset, decision, draft, problem, read, target, use, write,
)
from tests.modules.audit.verify_population_schema import binaries
from tests.modules.compliance.test_ux5_policy_applicability import SCOPE, versions
from tests.modules.compliance.test_ux5_principal_projection import _revoke
from tests.modules.compliance.test_ux5_receipt_native_http import LOOKUP, UNKNOWN

SCHEMA = [*sorted((ROOT / "database/migrations").glob("*.sql")),
          ROOT / "database/proposals/ux-v5/compliance/persistence.sql"]


def test_memory_restart_loses_aggregate_and_original_receipt():
    config = PlatformConfig(environment="test")
    runtime = PlatformRuntime.bootstrap(config)
    request = Request("POST", PREFIX + "/materials", {"authorization": PERSONAS_BY_KEY[MARKETING].authorization})
    actor = runtime.authenticator.authenticate(request)
    key = str(uuid4())
    uid = uuid5(_MATERIAL_NAMESPACE, f"{actor.tenant_id}:{actor.actor_id}:{key}")
    evidence = existing_world(runtime).register_asset("合成初稿", content="合成活動內容")
    payload = dict(title="合成活動", content_asset_id=evidence.asset_id, purpose="event", audience="prospects",
                   channel="event", service_scope="existing_services", source_ref="campaign:synthetic-ux18")
    proof = dict(operation=CREATE, aggregate_id=uid, expected_version=0, idempotency_key=key, payload=payload)
    result = runtime.commands.execute(Command("m14." + CREATE, MATERIAL, uid, 0, key, payload), actor)
    assert result.version == 1 and not result.replayed

    def lookup(instance):
        service = ComplianceService(instance, SyntheticEvidencePort(None), register_handlers=False)
        return service.lookup_command_receipt(instance.authenticator.authenticate(request), **proof)

    assert lookup(runtime)["kind"] == "accepted"
    restarted = PlatformRuntime.bootstrap(config)
    assert restarted.store.aggregate(actor.tenant_id, MATERIAL, uid) is None
    assert lookup(restarted) == {"kind": "unknown"}


@pytest.fixture
def engine():
    pg = binaries()
    if not pg:
        pytest.skip("PostgreSQL 16+ executables missing")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="uc18-") as root:
        data = Path(root) / "data"
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8",
                        "--no-locale"], env=env, capture_output=True, check=True)
        yield pg, env, root, data


def test_offline_proposal(engine):
    pg, env, _, data = engine
    checks = """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_class WHERE oid='compliance.command_revision'::regclass
                       AND relrowsecurity AND relforcerowsecurity) THEN
            RAISE EXCEPTION 'missing tenant isolation';
        END IF;
        IF (SELECT count(*) FROM pg_constraint WHERE conrelid='compliance.command_revision'::regclass
            AND contype='f') <> 4 THEN RAISE EXCEPTION 'missing evidence links'; END IF;
        RAISE NOTICE 'UC-18 proposal installed';
    END $$;
    """
    scripts = [path.read_text() for path in SCHEMA] + [checks]
    script = "\n\n".join("\n".join(line for line in part.splitlines() if line.strip()) for part in scripts)
    run = subprocess.run([pg / "postgres", "--single", "-j", "-D", data, "-c", "log_min_messages=notice",
                          "-c", "shared_memory_type=mmap", "-c", "dynamic_shared_memory_type=mmap", "postgres"],
                         env=env, input=script + "\n\n", text=True, capture_output=True, check=True)
    assert not any(word in run.stderr for word in ("ERROR:", "FATAL:", "PANIC:")), run.stderr
    assert "NOTICE:  UC-18 proposal installed" in run.stderr


APP = "uc18_test"
OTHER = UUID(int=1802)
MARKETER = PERSONAS_BY_KEY[MARKETING].principal()


class Issuer(SyntheticIssuer):
    _principals = {
        **SyntheticIssuer._principals,
        "Bearer synthetic-colleague": replace(MARKETER, actor_id=UUID(int=1801)),
        "Bearer synthetic-tenant-b": replace(MARKETER, tenant_id=OTHER),
    }


class SyntheticChain:
    @staticmethod
    def lock_prior_hash(db, tenant):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(tenant),))
        return db.execute("SELECT core.synthetic_prior()").fetchone()[0]


def config(root, user=APP):
    storage = PostgresConfig(make_conninfo(host=str(root), dbname="postgres", user=user), SyntheticChain())
    return ComplianceConfig(environment="test", synthetic_providers=True, compliance_storage=storage)


@contextmanager
def persistent(root, user=APP):
    runtime = PlatformRuntime.bootstrap(config(root, user), authenticator=Issuer())
    touches = []

    def forbidden(*args, **kwargs):
        touches.append(True)
        raise AssertionError("UC-18 must not use the runtime bus or store")

    runtime.commands.execute = forbidden
    for method in ("aggregate", "receipt", "execute", "record_denial", "audits"):
        setattr(runtime.store, method, forbidden)
    with TestClient(create_app(runtime)) as client:
        yield client
    assert not touches and not runtime.store.outbox()


def lookup(client, proof, marker=MARKETING, status=200):
    response = client.post(LOOKUP, json=proof, headers={"Authorization": f"Bearer synthetic-{marker}"})
    assert response.status_code == status, response.text
    assert response.headers["Cache-Control"] == "no-store"
    if status != 200:
        assert {"command", "receipt", "result", "payload"}.isdisjoint(response.json())
    return response.json()


def create_proof(body, key="synthetic-create"):
    uid = uuid5(_MATERIAL_NAMESPACE, f"{TENANT}:{MARKETER.actor_id}:{key}")
    return dict(operation=CREATE, aggregate_id=str(uid), expected_version=0, idempotency_key=key, payload=body)


def unavailable(response):
    problem(response, 503, "COMPLIANCE_PERSISTENCE_UNAVAILABLE")
    assert "idempotency-replayed" not in response.headers
    assert APP not in response.text and "synthetic fault" not in response.text


def test_configured_outage_and_gates(tmp_path):
    with persistent(tmp_path) as client:
        body = draft(client)
        proof = create_proof(body)
        assert client.post(LOOKUP, json=proof).status_code == 401
        assert client.post(PREFIX + "/materials", json=body).status_code == 401
        for path in ("/materials", "/policies", "/materials/" + proof["aggregate_id"]):
            unavailable(read(client, path))
        unavailable(write(client, "/materials", body, key=proof["idempotency_key"]))
        unavailable(write(client, "/materials/" + proof["aggregate_id"] + "/versions", body, version=1))
        assert lookup(client, proof, status=503)["code"] == "COMPLIANCE_PERSISTENCE_UNAVAILABLE"
    settings = config(tmp_path)
    assert str(tmp_path) not in repr(settings)
    for invalid in (None, PostgresConfig("", SyntheticChain()), PostgresConfig(" ", None)):
        with pytest.raises(PlatformError, match="COMPLIANCE_PERSISTENCE_INVALID"):
            PlatformRuntime.bootstrap(replace(settings, compliance_storage=invalid))
    with pytest.raises(PlatformError, match="SYNTHETIC_PROVIDER_FORBIDDEN"):
        replace(settings, environment="production", allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(replace(settings, synthetic_providers=False))
    with TestClient(create_app(runtime)) as client:
        problem(write(client, "/materials", body), 503, "COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE")
        gates = read(client, "/service-gates", "entitlement-service").json()
        assert all(not g["customer_display_allowed"] and not g["service_activation_allowed"] for g in gates["items"])


@pytest.fixture
def cluster(request, capsys):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("multi-connection PostgreSQL requires the authorized hosted workflow")
    pg, env, root, data = request.getfixturevalue("engine")
    ctl = [pg / "pg_ctl", "-D", data, "-w"]
    subprocess.run([*ctl, "start", "-l", Path(root) / "log", "-o", f"-h '' -k {root}"], env=env, check=True)
    try:
        with psycopg.connect(host=root, user="postgres", dbname="postgres", autocommit=True) as admin:
            for path in SCHEMA:
                admin.execute(path.read_text())
            admin.execute("""
                CREATE ROLE uc18_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
                CREATE ROLE other_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10;
                GRANT USAGE ON SCHEMA compliance TO longhao_m14;
                GRANT SELECT, INSERT ON compliance.command_revision TO longhao_m14;
                CREATE FUNCTION core.synthetic_prior() RETURNS text LANGUAGE sql SECURITY DEFINER
                    SET search_path=pg_catalog AS $$
                        SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                        ORDER BY created_at DESC,id DESC LIMIT 1
                    $$;
                CREATE FUNCTION core.synthetic_fault() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'synthetic fault'; END $$;
            """)
            for tenant in (TENANT, OTHER):
                admin.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, str(tenant)))
                for marker in (MARKETING, REVIEWER, SUPERVISOR, AUDITOR, "colleague", "dual-role"):
                    actor = Issuer().authenticate(Request("GET", PREFIX, {"authorization": f"Bearer synthetic-{marker}"}))
                    admin.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                                     VALUES (%s,%s,%s,'human','synthetic')""", (tenant, actor.actor_id, marker))
            with capsys.disabled():
                print(f"UC-18 {request.node.name} PG {admin.info.server_version} migrations + proposal, {APP}/longhao_m14")
            yield root, admin
    finally:
        subprocess.run([*ctl, "-m", "fast", "stop"], env=env, check=True)


def counts(db):
    return db.execute("""
        SELECT (SELECT count(*) FROM compliance.command_revision),
               (SELECT count(*) FROM core.idempotency_record),
               (SELECT count(*) FROM core.audit_event WHERE outcome='success'),
               (SELECT count(*) FROM core.outbox)
    """).fetchone()


def _issue(client):
    attempts = []

    def commit(path, operation, body, marker, match=None):
        key = str(uuid4())
        posted = write(client, path, body, marker, key=key, version=match)
        expected_status = 201 if operation in (CREATE, REVISE, USE, PROPOSE) else 200
        assert posted.status_code == expected_status, posted.text
        original = posted.json()
        assert posted.headers["ETag"] == f'"{original["version"]}"'
        assert posted.headers["Idempotency-Replayed"] == "false"
        policy = operation in (PROPOSE, POLICY_DECIDE)
        proof = dict(operation=operation, aggregate_id=str(TENANT) if policy else original["id"],
                     expected_version=(match or 0) - int(policy), idempotency_key=key, payload=body)
        found = lookup(client, proof, marker)
        assert found["kind"] == "accepted" and found["result"] == {**original, "allowed_actions": []}
        assert found["receipt"]["aggregate_version"] == proof["expected_version"] + 1
        assert original["version"] == found["receipt"]["aggregate_version"] + int(policy)
        attempts.append((path, marker, match, proof, posted.status_code, posted.headers["X-Correlation-Id"],
                         original, found))
        return original

    created = commit("/materials", CREATE, {**draft(client), "title": "  合成活動  "}, MARKETING)
    path = "/materials/" + created["id"]
    revised = commit(path + "/versions", REVISE, draft(client, "修訂合成內容", scope=SCOPE), MARKETING, 1)
    row = revised["versions"][-1]
    commit(path + "/submissions", SUBMIT, target(row), MARKETING, 2)
    approval = {**target(row), "decision": "approve", "reason": "合成確認",
                "evidence_asset_id": asset(client, "合成審查", REVIEWER)["asset_id"]}
    commit(path + "/decisions", DECIDE, approval, REVIEWER, 3)
    problem(write(client, path + "/uses", use(client, row), version=4), 409, "COMPLIANCE_POLICY_REVIEW_REQUIRED")

    board = read(client, "/policies", REVIEWER).json()
    assert board["version"] == 1
    for document in ("business_plan_v25", "internal_control", "contract", "disclosure", "contract"):
        selector = dict(service_scope=SCOPE, document=document)
        proposal = dict(**selector, change_summary="合成條文更新", applicability="新訂閱", system_impact="追蹤舊約",
                        filing_note="合成申報", document_asset_id=asset(client, document, REVIEWER)["asset_id"],
                        training_asset_id=asset(client, "合成訓練", REVIEWER)["asset_id"], filing_receipt_asset_id=None)
        board = commit("/policies/versions", PROPOSE, proposal, REVIEWER, board["version"])
        decision_body = {**selector, **target(versions(board, document)[-1]), "decision": "approve",
                         "reason": "核對合成版", "evidence_asset_id": asset(client, "合成決定", SUPERVISOR)["asset_id"]}
        board = commit("/policies/decisions", POLICY_DECIDE, decision_body, SUPERVISOR, board["version"])
        if document == "disclosure":
            assert USE in read(client, path).json()["allowed_actions"]
            used = commit(path + "/uses", USE, use(client, row), MARKETING, 4)
            assert [ref["revision"] for ref in used["uses"][0]["policy_versions"]] == [1] * 4

    withdraw = dict(approval, decision="withdraw", evidence_asset_id=asset(client, "合成撤回", SUPERVISOR)["asset_id"])
    commit(path + "/decisions", DECIDE, withdraw, SUPERVISOR, 5)
    commit("/materials", CREATE, draft(client, "第二筆"), MARKETING)
    assert {a[3]["operation"] for a in attempts} == {CREATE, REVISE, SUBMIT, DECIDE, USE, PROPOSE, POLICY_DECIDE}
    return attempts


def _recover(client, attempts):
    path = "/materials/" + attempts[0][3]["aggregate_id"]
    current = read(client, path)
    assert current.headers["ETag"] == '"6"'
    assert current.headers["X-Actor-Id"] == str(MARKETER.actor_id)
    assert current.headers["X-Tenant-Id"] == str(TENANT)
    assert current.json()["versions"][-1]["state"] == "withdrawn"
    assert [ref["revision"] for ref in current.json()["uses"][0]["policy_versions"]] == [1] * 4
    board = read(client, "/policies")
    assert board.headers["ETag"] == '"11"'
    assert [row["state"] for row in versions(board.json())] == ["superseded", "approved"]
    assert all(g["company_status"] == "TBD" for g in board.json()["service_gates"]["items"])
    page = read(client, "/materials", params={"limit": 1}).json()
    assert page["next_cursor"] == page["items"][0]["id"] == current.json()["id"]
    assert page["items"][0]["state"] == "withdrawn"
    last = read(client, "/materials", params={"cursor": page["next_cursor"]}).json()
    assert last["next_cursor"] is None and last["items"][0]["id"] == attempts[-1][3]["aggregate_id"]
    for route, marker, match, proof, status, _, original, found in attempts:
        assert lookup(client, proof, marker) == found
        replay = write(client, route, proof["payload"], marker, version=match, key=proof["idempotency_key"])
        assert replay.status_code == status and replay.json() == original
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert replay.headers["ETag"] == f'"{original["version"]}"'
    proof = attempts[0][3]
    altered = dict(proof["payload"], title="不同內容")
    problem(write(client, "/materials", altered, key=proof["idempotency_key"]), 409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert lookup(client, dict(proof, payload=altered)) == UNKNOWN


def test_seven_command_http_sequence_on_synthetic_fixture():
    # Check the exact hosted scenario locally, without claiming durable recovery.
    with TestClient(create_app(PlatformRuntime.bootstrap(PlatformConfig(environment="test")))) as client:
        _recover(client, _issue(client))


def _process(root, attempts):
    with persistent(root) as client:
        if attempts is None:
            return os.getpid(), _issue(client)
        world = existing_world(client.app.state.runtime)
        assert attempts[0][3]["payload"]["content_asset_id"] not in world.assets
        _recover(client, attempts)
        return os.getpid(), None


def test_postgres_cross_process_original_receipts(cluster):
    root, db = cluster
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as writer:
        first, attempts = writer.submit(_process, root, None).result(timeout=120)
        assert counts(db) == (len(attempts),) * 4
        with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as reader:
            second, _ = reader.submit(_process, root, attempts).result(timeout=120)
            assert first != second
    assert counts(db) == (len(attempts),) * 4
    rows = db.execute("""
        SELECT v.aggregate_id,v.version,a.action,a.actor_id,o.event_id,o.event_type,o.sequence_no,o.correlation_id,
               r.idempotency_key,r.request_sha256,r.response_status,r.redacted_response,
               v.xmin=a.xmin AND a.xmin=o.xmin AND o.xmin=r.xmin,a.prior_hash,a.event_hash
        FROM compliance.command_revision v
        JOIN core.audit_event a ON (a.tenant_id,a.id)=(v.tenant_id,v.audit_id)
        JOIN core.outbox o ON (o.tenant_id,o.event_id)=(v.tenant_id,v.event_id)
        JOIN core.idempotency_record r ON (r.tenant_id,r.id)=(v.tenant_id,v.receipt_id)
        WHERE v.tenant_id=%s AND o.aggregate_id=a.resource_id AND a.resource_id=v.aggregate_id
          AND o.aggregate_version=v.version AND o.aggregate_type=v.aggregate_type AND o.producer='M14'
          AND a.correlation_id=o.correlation_id AND r.actor_id=a.actor_id AND r.operation=a.action
          AND r.completed_at IS NOT NULL AND a.outcome='success' ORDER BY v.ordinal
    """, (TENANT,)).fetchall()
    previous = None
    for saved, (_, marker, _, proof, status, correlation, _, found) in zip(rows, attempts, strict=True):
        kind = POLICY if proof["operation"] in (PROPOSE, POLICY_DECIDE) else MATERIAL
        event_type = "compliance.policy_changed" if kind == POLICY else "compliance.material_changed"
        payload = {k: v.strip() if isinstance(v, str) else v for k, v in proof["payload"].items()}
        cmd = Command("m14." + proof["operation"], kind, UUID(proof["aggregate_id"]), proof["expected_version"],
                      proof["idempotency_key"], payload)
        version = cmd.expected_version + 1
        assert saved[:11] == (cmd.aggregate_id, version, cmd.name, PERSONAS_BY_KEY[marker].id,
                              UUID(found["receipt"]["event_ids"][0]), event_type, version, UUID(correlation),
                              cmd.idempotency_key, command_fingerprint(cmd), status)
        assert set(saved[11]) == {"aggregate_type", "aggregate_id", "version", "event_id", "snapshot_sha256"}
        assert saved[12] and saved[13] == previous
        previous = saved[14]
