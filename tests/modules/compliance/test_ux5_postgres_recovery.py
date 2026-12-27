"""UC-18 recovery via the registered module, using synthetic identities and assets only."""
import json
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

from database.tools.verify_database import COMPLIANCE_SCHEMA_SQL, numbered_migrations
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.store import command_fingerprint
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Command, PlatformError, Request
from modules.compliance.http import SyntheticEvidencePort, _MATERIAL_NAMESPACE
from modules.compliance.repository import ComplianceConfig, PostgresConfig
from modules.compliance.usage_review import DEVIATIONS, STATE_FIELDS, published_state
from modules.compliance.service import (
    CREATE, DECIDE, MATERIAL, POLICY, POLICY_DECIDE, PROPOSE, REVISE, SUBMIT, USE, ComplianceService,
)
from qa.test_ux_v4_compliance import (
    AUDITOR, MARKETING, PREFIX, REVIEWER, SUPERVISOR, TestAuthenticator as SyntheticIssuer,
    asset, decision, draft, policy_assessment, problem, read, target, use, write,
)
from tests.modules.compliance.material_fixtures import PERIOD
from tests.modules.audit.verify_population_schema import binaries
from tests.modules.compliance.test_ux5_policy_applicability import SCOPE, versions
from tests.modules.compliance.test_ux5_principal_projection import _revoke
from tests.modules.compliance.test_ux5_receipt_native_http import LOOKUP, UNKNOWN

SCHEMA = numbered_migrations()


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
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("PostgreSQL 16+ required for the hosted UC-18 suite")
        pytest.skip("PostgreSQL 16+ executables missing")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env["LC_ALL"] = "C"
    with TemporaryDirectory(prefix="uc18-") as root:
        data = Path(root) / "data"
        subprocess.run([pg / "initdb", "-D", data, "-A", "trust", "-U", "postgres", "-E", "UTF8",
                        "--no-locale"], env=env, capture_output=True, check=True)
        yield pg, env, root, data


def offline_sql(engine, scripts):
    pg, env, _, data = engine
    script = "\n\n".join("\n".join(line for line in part.splitlines() if line.strip()) for part in scripts)
    run = subprocess.run([pg / "postgres", "--single", "-j", "-D", data, "-c", "log_min_messages=notice",
                          "-c", "shared_memory_type=mmap", "-c", "dynamic_shared_memory_type=mmap", "postgres"],
                         env=env, input=script + "\n\n", text=True, capture_output=True, check=True)
    return run.stderr


def test_offline_migrations(engine):
    scripts = [path.read_text() for path in SCHEMA]
    notices = offline_sql(engine, [*scripts, COMPLIANCE_SCHEMA_SQL,
                                   "DO $$ BEGIN RAISE NOTICE 'UC-18 migration installed'; END $$;"])
    assert not any(word in notices for word in ("ERROR:", "FATAL:", "PANIC:")), notices
    assert "NOTICE:  UC-18 migration installed" in notices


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
def server(request, capsys):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("multi-connection PostgreSQL requires the authorized hosted workflow")
    pg, env, root, data = request.getfixturevalue("engine")
    ctl = [pg / "pg_ctl", "-D", data, "-w"]
    subprocess.run([*ctl, "start", "-l", Path(root) / "log", "-o", f"-h '' -k {root}"], env=env, check=True)
    try:
        with psycopg.connect(host=root, user="postgres", dbname="postgres", autocommit=True) as admin:
            with capsys.disabled():
                print(f"UC-18 {request.node.name} PG {admin.info.server_version} numbered migrations, {APP}/longhao_m14")
            yield root, admin
    finally:
        subprocess.run([*ctl, "-m", "fast", "stop"], env=env, check=True)


def install_identities_and_faults(admin):
    admin.execute("""
        CREATE ROLE uc18_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
        CREATE ROLE other_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10;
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


@pytest.fixture
def cluster(server):
    root, admin = server
    for path in SCHEMA:
        admin.execute(path.read_text())
    install_identities_and_faults(admin)
    return root, admin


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
        # Preserve the actual caller's proof, before the server trims strings.
        request = posted.request
        assert request.headers.get("If-Match") == (None if match is None else f'"{match}"')
        assert request.headers["Idempotency-Key"] == key
        proof = dict(operation=operation, aggregate_id=str(TENANT) if policy else original["id"],
                     expected_version=(match or 0) - int(policy), idempotency_key=key,
                     payload=json.loads(request.content))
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
        proposal = dict(**selector, **policy_assessment(), change_summary="合成條文更新", applicability="新訂閱", system_impact="追蹤舊約",
                        filing_note="合成申報", document_asset_id=asset(client, document, REVIEWER)["asset_id"],
                        training_asset_id=asset(client, "合成訓練", REVIEWER)["asset_id"],
                        transition=dict(existing_contracts="合成過渡：舊約沿用原版。", in_flight_cases="合成過渡：依送件時版本。"),
                        filing_receipt_asset_id=asset(client, f"合成送件回執 {document} {board['version']}", REVIEWER)["asset_id"])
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


def original_command(proof):
    kind = POLICY if proof["operation"] in (PROPOSE, POLICY_DECIDE) else MATERIAL
    payload = {k: v.strip() if isinstance(v, str) else v for k, v in proof["payload"].items()}
    return Command("m14." + proof["operation"], kind, UUID(proof["aggregate_id"]), proof["expected_version"],
                   proof["idempotency_key"], payload)


def _recover(client, attempts):
    path = "/materials/" + attempts[0][3]["aggregate_id"]
    current = read(client, path)
    assert current.headers["ETag"] == '"6"'
    assert current.headers["X-Actor-Id"] == str(MARKETER.actor_id)
    assert current.headers["X-Tenant-Id"] == str(TENANT)
    assert current.json()["versions"][-1]["state"] == "withdrawn"
    assert STATE_FIELDS.isdisjoint(current.json())
    [case] = read(client, path + "/usage-review").json()["deviations"]
    assert case["kind"] == "withdrawal" and case["state"] == "open"
    assert case["targets"][0]["use_ids"] == [current.json()["uses"][0]["id"]]
    assert case["takedown_summary"]["pending"] == [case["targets"][0]["id"]]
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
        recovered = lookup(client, proof, marker)
        assert recovered == found
        cmd = original_command(proof)
        assert recovered["command"] == dict(
            name=cmd.name, operation=proof["operation"], aggregate_type=cmd.aggregate_type,
            aggregate_id=proof["aggregate_id"], expected_version=cmd.expected_version,
            actor_id=str(PERSONAS_BY_KEY[marker].id), tenant_id=str(TENANT), idempotency_key=cmd.idempotency_key,
            fingerprint_basis="canonical_command_json", command_fingerprint=command_fingerprint(cmd),
        )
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
    # The writer has exited before a fresh process looks up each original request.
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as reader:
        second, _ = reader.submit(_process, root, attempts).result(timeout=120)
        assert first != second
    assert counts(db) == (len(attempts),) * 4
    assert db.execute("SELECT count(*) FROM core.audit_event").fetchone() == (len(attempts),)
    rows = db.execute("""
        SELECT v.aggregate_id,v.version,a.action,a.actor_id,o.event_id,o.event_type,o.sequence_no,o.correlation_id,
               r.idempotency_key,r.request_sha256,r.response_status,r.redacted_response,
               v.xmin=a.xmin AND a.xmin=o.xmin AND o.xmin=r.xmin,a.prior_hash,a.event_hash,
               v.state,v.projection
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
    for saved, (_, marker, _, proof, status, correlation, original, found) in zip(rows, attempts, strict=True):
        cmd = original_command(proof)
        event_type = "compliance.policy_changed" if cmd.aggregate_type == POLICY else "compliance.material_changed"
        version = cmd.expected_version + 1
        assert saved[:11] == (cmd.aggregate_id, version, cmd.name, PERSONAS_BY_KEY[marker].id,
                              UUID(found["receipt"]["event_ids"][0]), event_type, version, UUID(correlation),
                              cmd.idempotency_key, command_fingerprint(cmd), status)
        assert set(saved[11]) == {"aggregate_type", "aggregate_id", "version", "event_id", "snapshot_sha256"}
        assert saved[12] and saved[13] == previous
        state, projection = saved[15:]
        assert state.keys().isdisjoint(projection)
        assert STATE_FIELDS.isdisjoint(original) and STATE_FIELDS.isdisjoint(projection)
        assert published_state(state) | projection == original
        if proof["operation"] == DECIDE and proof["payload"]["decision"] == "withdraw":
            [case] = state[DEVIATIONS]
            assert case["withdrawal"] == original["versions"][-1]["decisions"][-1]
            assert case["targets"][0]["use_ids"] == [original["uses"][0]["id"]]
        previous = saved[14]


def test_postgres_current_authority_and_isolation(cluster):
    root, db = cluster
    with persistent(root) as client:
        body = draft(client)
        proof = create_proof(body)
        key = proof["idempotency_key"]
        created = write(client, "/materials", body, key=key)
        assert created.status_code == 201
        path = "/materials/" + proof["aggregate_id"]
        row = created.json()["versions"][0]
        assert lookup(client, proof)["kind"] == "accepted"
        for marker in ("colleague", "tenant-b"):
            assert lookup(client, proof, marker) == UNKNOWN
        assert read(client, path, AUDITOR).json()["allowed_actions"] == []
        assert lookup(client, proof, AUDITOR, 403)["code"] == "AUTHORIZATION_DENIED"
        assert read(client, "/materials", "tenant-b").json() == {"items": [], "next_cursor": None}
        assert read(client, path, "tenant-b").status_code == 404
        assert read(client, "/materials", "tenant-b", params={"cursor": proof["aggregate_id"]}).status_code == 422
        assert write(client, path + "/submissions", target(row), "tenant-b", version=1).status_code == 404
        problem(write(client, path + "/versions", body, "colleague", version=1),
                403, "COMPLIANCE_MATERIAL_OWNER_REQUIRED")
        # The same key from another authorized actor is a separate command.
        colleague = write(client, "/materials", body, "colleague", key=key)
        assert colleague.status_code == 201 and colleague.json()["id"] != proof["aggregate_id"]
        assert counts(db) == (2,) * 4

        dual = write(client, "/materials", body, "dual-role").json()
        dual_path = "/materials/" + dual["id"]
        revision = dual["versions"][0]
        assert write(client, dual_path + "/submissions", target(revision), "dual-role", version=1).status_code == 200
        problem(decision(client, dual_path + "/decisions", revision, 2, "approve", "dual-role"),
                403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED")
        assert decision(client, dual_path + "/decisions", revision, 2, "approve").status_code == 200
        problem(decision(client, dual_path + "/decisions", revision, 3, "withdraw", REVIEWER),
                403, "AUTHORIZATION_DENIED")
        assert db.execute("SELECT count(*) FROM core.audit_event WHERE outcome='denied'").fetchone() == (3,)
        assert counts(db) == (5,) * 4

        selector = {"service_scope": SCOPE, "document": "contract"}
        proposal = dict(**selector, **policy_assessment(), change_summary="合成條文", applicability="新訂閱", system_impact="保留舊約",
                        filing_note="合成送件", document_asset_id=asset(client, "文件")["asset_id"],
                        training_asset_id=asset(client, "訓練")["asset_id"],
                        filing_receipt_asset_id=asset(client, "合成送件回執")["asset_id"])
        board = write(client, "/policies/versions", proposal, "dual-role", version=1)
        assert board.status_code == 201
        proposed = versions(board.json())[-1]
        problem(decision(client, "/policies/decisions", proposed, 2, "approve", "dual-role", **selector),
                403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED")
        assert decision(client, "/policies/decisions", proposed, 2, "approve", SUPERVISOR, **selector).status_code == 200
        assert read(client, "/policies", "tenant-b").json()["version"] == 1
        assert counts(db) == (7,) * 4

        def denied():
            assert lookup(client, proof, status=403)["code"] == "AUTHORIZATION_DENIED"
            assert write(client, "/materials", body, key=key).status_code == 403
            for route in (path, "/materials", "/policies"):
                assert read(client, route).status_code == 403

        db.execute("UPDATE core.actor SET enabled=false WHERE tenant_id=%s AND id=%s", (TENANT, MARKETER.actor_id))
        denied()
        db.execute("UPDATE core.actor SET enabled=true WHERE tenant_id=%s AND id=%s", (TENANT, MARKETER.actor_id))
        assert lookup(client, proof)["kind"] == "accepted"
        _revoke(client, client.app.state.runtime)
        denied()
        assert counts(db) == (7,) * 4

    for tenant, expected in ((TENANT, 7), (OTHER, 0)):
        with psycopg.connect(config(root).compliance_storage.dsn) as reader:
            reader.execute("SET LOCAL ROLE longhao_m14")
            reader.execute("SELECT set_config('app.tenant_id',%s,true)", (str(tenant),))
            for table in ("compliance.command_revision", "core.idempotency_record", "core.outbox"):
                statement = sql.SQL("SELECT tenant_id FROM {}").format(sql.Identifier(*table.split(".")))
                assert reader.execute(statement).fetchall() == [(tenant,)] * expected
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                reader.execute("UPDATE compliance.command_revision SET version=2")
    for user in ("postgres", "other_test"):
        with persistent(root, user) as client:
            unavailable(read(client, path))
            unavailable(write(client, "/materials", body, key=key))
    db.execute("ALTER TABLE compliance.command_revision NO FORCE ROW LEVEL SECURITY")
    with persistent(root) as client:
        unavailable(read(client, path))
        unavailable(write(client, "/materials", body, key=key))
        assert lookup(client, proof, status=503)["code"] == "COMPLIANCE_PERSISTENCE_UNAVAILABLE"
    assert counts(db) == (7,) * 4


def test_postgres_expired_incomplete_and_missing_evidence(cluster):
    root, db = cluster
    with persistent(root) as client:
        body = draft(client)
        for mutation in ("completed_at=NULL", "expires_at=clock_timestamp()", "redacted_response=NULL", "history"):
            key = str(uuid4())
            proof = create_proof(body, key)
            created = write(client, "/materials", body, key=key)
            assert created.status_code == 201
            path = "/materials/" + proof["aggregate_id"]
            row = created.json()["versions"][0]
            assert write(client, path + "/submissions", target(row), version=1).status_code == 200
            assert lookup(client, proof)["kind"] == "accepted"
            if mutation == "history":
                # Simulate an incomplete restore in this disposable database only.
                with pytest.raises(psycopg.errors.CheckViolation, match="append-only evidence: command_revision"):
                    db.execute("DELETE FROM compliance.command_revision WHERE version=1")
                with db.transaction():
                    db.execute("ALTER TABLE compliance.command_revision DISABLE TRIGGER immutable_command_revision")
                    db.execute("DELETE FROM compliance.command_revision WHERE aggregate_id=%s AND version=1",
                               (proof["aggregate_id"],))
                    db.execute("ALTER TABLE compliance.command_revision ENABLE TRIGGER immutable_command_revision")
            else:
                db.execute(sql.SQL("UPDATE core.idempotency_record SET {} WHERE idempotency_key=%s").format(
                    sql.SQL(mutation)), (key,))
            before = counts(db)
            assert read(client, path).json()["version"] == 2
            assert lookup(client, proof) == UNKNOWN
            unavailable(write(client, "/materials", body, key=key))
            assert counts(db) == before
        assert counts(db) == (7, 8, 8, 8)


def test_postgres_competing_connections(cluster):
    root, db = cluster
    with persistent(root) as left, persistent(root) as right, ThreadPoolExecutor(2) as pool:
        # Both app instances have the same immutable synthetic input.
        for client in (left, right):
            evidence = existing_world(client.app.state.runtime).register_asset("合成場次", content="合成首稿")
        body = dict(**PERIOD, title="合成活動", content_asset_id=evidence.asset_id, purpose="event", audience="prospects",
                    channel="event", service_scope="existing_services", source_ref="campaign:synthetic-ux18")

        def race(path, payload, version, keys):
            start = Barrier(2, timeout=15)

            def post(client, key):
                start.wait()
                return write(client, path, payload, version=version, key=key)

            with psycopg.connect(host=root, dbname="postgres", user="postgres") as blocker:
                blocker.execute("LOCK TABLE compliance.command_revision IN ACCESS EXCLUSIVE MODE")
                futures = [pool.submit(post, client, key) for client, key in zip((left, right), keys, strict=True)]
                end = time.monotonic() + 8
                while db.execute("""SELECT count(DISTINCT pid) FROM pg_stat_activity
                                    WHERE usename=%s AND wait_event_type='Lock'""", (APP,)).fetchone()[0] < 2:
                    assert time.monotonic() < end, "did not observe two blocked PostgreSQL backends"
                    time.sleep(.02)
            return [f.result(timeout=20) for f in futures]

        same = race("/materials", body, None, ("same-key", "same-key"))
        assert [r.status_code for r in same] == [201, 201] and same[0].json() == same[1].json()
        assert {r.headers["Idempotency-Replayed"] for r in same} == {"true", "false"}
        assert counts(db) == (1,) * 4
        created = same[0].json()
        path = "/materials/" + created["id"] + "/submissions"
        payload = target(created["versions"][0])
        competing = race(path, payload, 1, ("writer-a", "writer-b"))
        assert sorted(r.status_code for r in competing) == [200, 412]
        for key, response in zip(("writer-a", "writer-b"), competing, strict=True):
            proof = dict(operation=SUBMIT, aggregate_id=created["id"], expected_version=1,
                         idempotency_key=key, payload=payload)
            assert lookup(left, proof)["kind"] == ("accepted" if response.status_code == 200 else "unknown")
        assert counts(db) == (2,) * 4
        assert db.execute("SELECT sequence_no FROM core.outbox ORDER BY sequence_no").fetchall() == [(1,), (2,)]


def test_postgres_rollback_at_every_write_and_commit(cluster):
    root, db = cluster
    with persistent(root) as client:
        proof = create_proof(draft(client))
        body, key = proof["payload"], proof["idempotency_key"]
        for table in ("core.audit_event", "core.outbox", "core.idempotency_record", "compliance.command_revision",
                      "commit"):
            if table == "commit":
                target_table = sql.Identifier("compliance", "command_revision")
                db.execute("""CREATE CONSTRAINT TRIGGER fault AFTER INSERT ON compliance.command_revision
                              DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()""")
            else:
                target_table = sql.Identifier(*table.split("."))
                db.execute(sql.SQL("CREATE TRIGGER fault BEFORE INSERT ON {} FOR EACH ROW "
                                   "EXECUTE FUNCTION core.synthetic_fault()").format(target_table))
            unavailable(write(client, "/materials", body, key=key))
            assert counts(db) == (0,) * 4
            assert lookup(client, proof) == UNKNOWN
            assert read(client, "/materials").json()["items"] == []
            db.execute(sql.SQL("DROP TRIGGER fault ON {}").format(target_table))
        original = write(client, "/materials", body, key=key)
        assert original.status_code == 201 and original.headers["Idempotency-Replayed"] == "false"
        assert lookup(client, proof)["result"] == {**original.json(), "allowed_actions": []}
        assert counts(db) == (1,) * 4
