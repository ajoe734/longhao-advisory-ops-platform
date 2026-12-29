"""Run the shared patch in a disposable copy. All HTTP uses the mounted ASGI app, no listeners."""
import json
import os
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
from uuid import UUID, uuid4

import pytest

from longhao_platform.contracts import ROOT
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from modules.audit.population import digest
from modules.audit.postgres_repository import PostgresRepository
from modules.audit.service_referral import M13ServiceCaseQueryAdapter, _normalize_source_event, referral_id_for
from modules.service_cases.service import ServiceCaseService
from qa.test_ux_v4_audit import PREFIX, auth, checked, get, platform, post, schemas  # noqa: F401
from tests.modules.audit import test_ux5_persistence_recovery as recovery
from tests.modules.audit.test_ux5_audit_migration import offline  # noqa: F401
from tests.modules.audit.test_ux5_finding_extension_http import case  # noqa: F401

PATCH = ROOT / "project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch"
PATCHED = hasattr(ServiceCaseService, "get_audit_referral_events")
REF = "/service-referrals"
SERVICE = "/api/v1/service-cases"
cluster = recovery.cluster


if not PATCHED:
    def test_isolated_host(tmp_path):
        from xml.etree import ElementTree
        assert not os.environ.get("REFERRAL_PATCH_APPLIED"), "missing M13 registration in patched host"
        # Copy tracked files only. Never modify another owner's checkout.
        checkout = tmp_path / "host"
        checkout.mkdir()
        subprocess.run(["git", "archive", "--format=tar", "-o", str(tmp_path / "host.tar"), "HEAD"],
                       check=True, cwd=ROOT)
        subprocess.run(["tar", "-xf", str(tmp_path / "host.tar"), "-C", checkout], check=True)
        subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=checkout, check=True)
        subprocess.run(["git", "apply", str(PATCH)], cwd=checkout, check=True)
        assert (checkout / "database/migrations/0011_audit_service_referral.sql").read_bytes() == (
            ROOT / "database/proposals/ux-v5/audit/service-referral-integration.sql").read_bytes()
        dependencies = ROOT / "apps/admin/node_modules"
        if dependencies.is_dir():
            (checkout / "apps/admin/node_modules").symlink_to(dependencies.resolve(), target_is_directory=True)
        env = dict(os.environ, REFERRAL_PATCH_APPLIED="1", PYTHONPATH=os.pathsep.join([str(checkout), str(checkout / "apps/api/src")]))
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "--tb=short", "--junitxml=referrals.xml",
                        "tests/modules/audit/test_ux5_service_referral.py",
                        "tests/modules/audit/test_ux5_service_referral_integration.py"],
                       env=env, cwd=checkout, check=True)
        cases = {row.attrib["name"]: row for row in ElementTree.parse(checkout / "referrals.xml").iter("testcase")}
        required = ["test_mounted_routes", "test_failures_and_recovery"]
        if os.environ.get("GITHUB_ACTIONS") == "true":
            required.append("test_postgres_restart")
        if dependencies.is_dir():
            required.append("test_mounted_dom")
        for name in required:
            assert cases[name].find("skipped") is None, name


def service_event(client, *, restricted=False, asset=None):
    service = client.app.state.runtime.service_case_service
    if asset is None:
        asset = service.object_assets.store(str(SYNTHETIC_TENANT_ID), "合成轉交佐證")
    else:
        service.object_assets.add(str(SYNTHETIC_TENANT_ID), asset)
    headers = {**auth("service-agent"), "Idempotency-Key": str(uuid4())}
    created = client.post(SERVICE, headers=headers, json={
        "intake_channel": "email", "category": "billing", "subject": "合成服務",
        "description": "合成服務測試", "priority": "urgent", "original_content_asset_id": asset,
    })
    assert created.status_code == 201, created.text
    cid = created.json()["id"]
    escalated = client.post(f"{SERVICE}/{cid}/escalations", headers={
        **headers, "Idempotency-Key": str(uuid4()), "If-Match": '"1"',
    }, json={"target_queue": "compliance" if restricted else "technical", "reason_code": "test_reason",
             "due_at": "2099-01-01T00:00:00Z", "minimum_necessary_context_asset_id": asset})
    assert escalated.status_code == 200, escalated.text
    detail = client.get(f"{SERVICE}/{cid}", headers=headers).json()
    event = next(row for row in detail["context"]["events"] if row["action"] == "escalated")
    assert event["case_version"] == 2 and event["evidence_asset_ids"] == []
    return {"case_id": cid, "source_event_id": event["id"]}, asset


def status_path(payload):
    return f"{SERVICE}/{payload['case_id']}/audit-referral-status"


def inspect_path(payload):
    return f"/service-cases/{payload['case_id']}/referrals"


def mounted_routes(case, schemas):
    client = case.client
    assert get(client, "/workspace").json()["service_referral_tenant_id"] == str(SYNTHETIC_TENANT_ID)
    assert "service_referral_tenant_id" not in get(client, "/workspace", "audit-service-owner").json()
    payload, asset = service_event(client)
    info = checked(get(client, inspect_path(payload)), 200, schemas, "AuditServiceCaseInspection")
    candidate, = info["candidates"]
    assert candidate["source_event_id"] == payload["source_event_id"] and candidate["evidence_asset_ids"] == [asset]
    assert client.get(PREFIX + REF).status_code == 401
    assert client.post(PREFIX + REF, headers=auth("internal-auditor"), json=payload).status_code == 428
    assert post(client, REF, {**payload, "reason_code": "forged"}).status_code == 422
    first = checked(post(client, REF, payload, key="receive-one"), 201, schemas, "AuditServiceReferral")
    path = REF + "/" + first["id"]
    assert first["state"] == "pending_triage" and get(client, path).headers["ETag"] == '"1"'
    assert get(client, REF, state="pending_triage", case_id=payload["case_id"]).json()["items"] == [first]
    command = {"plan_id": case.published["id"], "finding_id": case.finding, "materiality_rationale": "合成重大性判定"}
    assert post(client, path + "/accept", command).status_code == 428
    assert post(client, path + "/accept", command, version=2).status_code == 412
    assert post(client, path + "/accept", {**command, "plan_id": str(uuid4())}, version=1).status_code == 404
    accepted = checked(post(client, path + "/accept", command, version=1, key="accept-one"),
                       200, schemas, "AuditServiceReferral")
    assert accepted["finding_status"]["finding_state"] == "open"
    finding_path = f"{case.plan}/findings/{case.finding}/service-referrals"
    assert checked(get(client, finding_path), 200, schemas, "AuditFindingReferralList")["referrals"] == [accepted]
    for key in ("receive-one", "receive-two"):
        replay = post(client, REF, payload, key=key)
        assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == first and get(client, path).json() == accepted
    assert post(client, path + "/reject", {"rejection_reason": "晚到"}, version=2).status_code == 409
    neutral = checked(client.get(status_path(payload), headers=auth("service-agent")),
                      200, schemas, "ServiceAuditReferralStatus")
    assert neutral["items"][0]["state"] == "linked_finding"
    assert not any(value in str(neutral) for value in (*command.values(), asset, "test_reason"))
    assert client.get(status_path(payload), headers=auth("analyst")).status_code == 404
    assert client.get(status_path(payload), headers=auth("internal-auditor")).status_code == 403
    for url in (REF, path, inspect_path(payload), finding_path):
        for role in ("service-agent", "service-supervisor", "audit-service"):
            assert get(client, url, role).status_code == 403
    for url, body in ((REF, payload), (path + "/accept", command), (path + "/reject", {"rejection_reason": "測試"})):
        assert post(client, url, body, "service-agent", version=1).status_code == 403
    assert get(client, path, "outside-tenant").status_code == 404
    assert get(client, REF, "outside-tenant").json()["items"] == []
    assert get(client, inspect_path(payload), "outside-tenant").status_code == 404
    assert post(client, REF, payload, "outside-tenant").status_code == 404
    assert post(client, path + "/accept", command, "outside-tenant", version=1).status_code in (404, 412)


def failures_and_recovery(platform, monkeypatch):
    client, runtime = platform
    payload, asset = service_event(client, restricted=True)
    info = get(client, inspect_path(payload)).json()
    assert info["candidates"][0]["restricted"] and asset not in str(info) and "test_reason" not in str(info)
    row = recovery.success(post(client, REF, payload, key="restricted-key"))
    path = REF + "/" + row["id"]
    source = runtime.service_case_service
    previous = source.get_audit_referral_events

    def timeout(*args, **kwargs):
        raise TimeoutError()

    with monkeypatch.context() as m:
        m.setattr(source, "get_audit_referral_events", timeout)
        unknown = get(client, inspect_path(payload)).json()
        assert unknown["source_status"] == "pending_verification" and unknown["candidates"] is None
        assert unknown["referrals"] == [row] and unknown["no_finding_confirmed"] is False
        assert post(client, REF, payload, key="restricted-key").status_code == 504
    assert source.get_audit_referral_events == previous
    assert get(client, inspect_path(payload)).json()["source_status"] == "available"
    rejection = {"rejection_reason": "合成受限調查文字"}
    rejected = recovery.success(post(client, path + "/reject", rejection, version=1, key="reject-one"))
    assert rejected["state"] == "rejected" and len(rejected["history"]) == 2
    assert post(client, path + "/reject", rejection, version=1, key="reject-one").json() == rejected
    assert post(client, path + "/reject", {"rejection_reason": "異動"}, version=1, key="reject-one").status_code == 409
    status = client.get(status_path(payload), headers=auth("service-supervisor")).json()
    assert status["items"][0]["neutral_status"] == "restricted_rejected"
    events = [e for e in runtime.store.outbox() if e.event_type == "audit.service_referral_changed"]
    assert [e.payload["action"] for e in events] == ["receive", "reject"]
    for value in (asset, "合成受限調查文字", "test_reason"):
        assert value not in str([rejected, get(client, REF).json(), status, events])
    authenticate = runtime.authenticator.authenticate
    monkeypatch.setattr(runtime.authenticator, "authenticate", lambda req: replace(authenticate(req), enabled=False))
    assert get(client, path).status_code == 403
    assert post(client, REF, payload, key="restricted-key").status_code == 403
    assert client.get(status_path(payload), headers=auth("service-agent")).status_code == 403


if PATCHED:
    test_mounted_routes = mounted_routes
    test_failures_and_recovery = failures_and_recovery

    def test_notice_consumers():
        from modules.finance_control.domain import ValidationError as FinanceError
        from modules.service_cases.domain import ValidationError as ServiceError, canonical_hash
        from workers.tasks.finance_control.consumer import M14EventConsumer
        from workers.tasks.service_cases.consumer import M13EventConsumer

        for action in ("escalated", "reopened"):
            event = json.loads((ROOT / f"events/examples/support.case_{action}.v1.json").read_text())
            consumers = [(M14EventConsumer, FinanceError)]
            if action == "escalated":
                consumers.append((M13EventConsumer, ServiceError))
            for consumer, error in consumers:
                consumer._validate_envelope(event)
                incomplete = dict(event["payload"])
                del incomplete["restricted"]
                with pytest.raises(error):
                    consumer._validate_envelope(dict(event, payload=incomplete, payload_sha256=canonical_hash(incomplete)))
                if action == "escalated":
                    original = {key: incomplete[key] for key in ("case_id", "target_queue", "due_at")}
                    consumer._validate_envelope(dict(event, payload=original, payload_sha256=canonical_hash(original)))

    def test_referral_migration(offline):
        from tests.modules.audit.test_ux5_population_schema import ASSERTIONS, reject, verify

        checks = [ASSERTIONS, "SET ROLE longhao_m14;"]
        for name in ("service_referral", "service_referral_history", "service_referral_event_alias"):
            table = "internal_audit." + name
            checks += [
                f"SELECT * FROM {table};",
                verify(name, f"SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid='{table}'::regclass"),
                reject("delete " + name, f"DELETE FROM {table}", "42501"),
                reject("rewrite " + name, f"UPDATE {table} SET tenant_id=tenant_id", "42501"),
                reject("truncate " + name, f"TRUNCATE {table} CASCADE", "42501"),
            ]
        checks += [
            reject("runtime alias", "INSERT INTO internal_audit.service_referral_event_alias DEFAULT VALUES", "42501"),
            reject("rewrite original", "UPDATE internal_audit.service_referral SET initial_snapshot_json='{}'", "42501"),
            "RESET ROLE; SET ROLE longhao_m13;",
            "SELECT case_version FROM support.sla_event;",
            reject("service investigation", "SELECT decision_json FROM internal_audit.service_referral", "42501"),
        ]
        log = offline(*(path.read_text() for path in recovery.numbered_migrations()),
                      (ROOT / "database/proposals/ux-v5/service/persistence.sql").read_text(), *checks)
        assert log.count("rejected (42501)") == 12


def pg_host(root):
    from modules.service_cases.postgres_repository import PostgresRepository as M13Repository
    from tests.modules.audit.test_ux5_population_lock import Source

    from modules.service_cases.automation import LocalDraftingAssistant
    from modules.service_cases.ports import (
        FakeChannelBindings, FakeIntegrationKeys, FakeKnowledgeBase, FakeObjectAssetStore, FakeSuppressionRequests,
    )

    providers = recovery.AuditProviders(f"host={root} dbname=postgres user=audit_test", recovery.TestArchive(root),
                                         recovery.TestChain(), recovery.directory, Source(), recovery.POLICY)
    config = recovery.AuditConfig(environment="test", audit_providers=providers, service_case_adapters=dict(
        repository=M13Repository(f"host={root} dbname=postgres user=referral_m13"),
        object_assets=FakeObjectAssetStore(), knowledge_base=FakeKnowledgeBase(), channel_bindings=FakeChannelBindings(),
        suppression=FakeSuppressionRequests(), assistant=LocalDraftingAssistant(), integration_keys=FakeIntegrationKeys(),
    ))
    runtime = recovery.PlatformRuntime.bootstrap(config, authenticator=recovery.ExtendedSyntheticAuth())
    return recovery.TestClient(recovery.create_app(runtime))


def postgres_restart(cluster):
    root, admin = cluster
    admin.execute((ROOT / "database/proposals/ux-v5/service/persistence.sql").read_text())
    admin.execute("CREATE ROLE referral_m13 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m13")
    admin.execute("""INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                     VALUES (%s,%s,'service-agent','human','synthetic')""",
                  (SYNTHETIC_TENANT_ID, PERSONAS_BY_KEY["service-agent"].id))
    with pg_host(root) as client:
        payload, _ = service_event(client, asset=recovery.proof_asset(client))
        assert post(client, REF, payload, key="rollback-commit").status_code == 503
        assert get(client, REF).json()["items"] == []
        first, second = recovery.parallel(lambda key: post(client, REF, payload, key=key), ["pg-first", "pg-second"])
        assert sorted([first.status_code, second.status_code]) == [200, 201], (first.text, second.text)
        assert first.json() == second.json()
        path = REF + "/" + first.json()["id"]
        plan = recovery.write_plan(client)
        body = {"plan_id": plan["id"], "finding_id": plan["findings"][0]["id"], "materiality_rationale": "合成判定"}
        assert post(client, path + "/accept", body, key="rollback-commit", version=1).status_code == 503
        assert get(client, path).json() == first.json()
        decisions = recovery.parallel(lambda key: post(client, path + "/accept", body, key=key, version=1),
                                      ["pg-decide-a", "pg-decide-b"])
        assert sorted(r.status_code for r in decisions) == [200, 412]
        decision = next(r for r in decisions if r.status_code == 200)
        assert decision.json()["finding_status"]["finding_state"] == "open"
        assert admin.execute("""
            SELECT (SELECT count(*) FROM internal_audit.service_referral),
                   (SELECT count(*) FROM internal_audit.service_referral_history),
                   (SELECT count(*) FROM core.audit_event WHERE resource_type='audit_service_referral'),
                   (SELECT count(*) FROM core.outbox WHERE event_type='audit.service_referral_changed'),
                   (SELECT count(*) FROM core.idempotency_record WHERE operation LIKE 'm14.%audit_service_referral')
        """).fetchone() == (1, 2, 2, 2, 3)

    # Fresh process, two fresh repositories, same durable receipts and M13 event.
    subprocess.run([sys.executable, "-m", "tests.modules.audit.test_ux5_service_referral_integration", root],
                   input=json.dumps([payload, first.json(), decision.json(), body, decision.request.headers["Idempotency-Key"]]),
                   text=True, check=True, cwd=ROOT)
    with pg_host(root) as client:
        assert get(client, REF, "outside-tenant").json()["items"] == []
        other, _ = service_event(client, asset=recovery.proof_asset(client), restricted=True)
        assert post(client, REF, other, key="pg-second").status_code == 409
        check_cutover(client, admin, other)


def check_cutover(client, admin, payload):
    """Simulate an imported PR713 snapshot and a steward-provided exact crosswalk, never a date match."""
    runtime = client.app.state.runtime
    tenant = SYNTHETIC_TENANT_ID
    repo = PostgresRepository(runtime.catalog, runtime.config.audit_providers)
    actor = PERSONAS_BY_KEY["internal-auditor"].principal()
    cid, official = UUID(payload["case_id"]), UUID(payload["source_event_id"])
    port = M13ServiceCaseQueryAdapter(runtime.service_case_service)
    event, = port.list_case_events(actor, cid, correlation_id=uuid4())
    source, current = _normalize_source_event(event, expected_case_id=cid, expected_event_id=official)
    legacy = uuid4()
    rid = referral_id_for(tenant, legacy)
    old = {**source, "case_version": None, "source_event_id_origin": "derived_query_shim",
           "source_event_id": str(legacy), "evidence_asset_ids": []}
    old_hash = digest({k: v for k, v in old.items() if k != "observed_case_version"})
    instant = source["occurred_at"]
    initial = dict(id=str(rid), tenant_id=str(tenant), version=1, state="pending_triage",
                   source=old, source_fingerprint=old_hash, decision=None, linked_plan_id=None,
                   linked_finding_id=None, policy_status="TBD", created_at=instant, updated_at=instant,
                   created_by=str(actor.actor_id), history=[dict(event="received", at=instant,
                   actor_id=str(actor.actor_id), state="pending_triage", policy_status="TBD")])
    binding = dict(tenant_id=str(tenant), case_id=str(cid), referral_id=str(rid), legacy_id=str(legacy),
                   legacy_fingerprint=old_hash, alias_source_event_id=str(official), official_fingerprint=current)
    with repo.transaction(tenant, write=True) as tx:
        tx.save_referral(rid, dict(initial, initial_snapshot=initial))
        proof = tx.asset(binding)
    assert post(client, REF, payload).json()["code"] == "AUDIT_REFERRAL_CUTOVER_INCOMPLETE"
    assert get(client, inspect_path(payload)).json()["source_status"] == "pending_verification"
    admin.execute("""INSERT INTO internal_audit.service_referral_event_alias
                     (tenant_id,referral_id,legacy_id,legacy_fingerprint,alias_source_event_id,official_fingerprint,proof_asset_id)
                     VALUES (%s,%s,%s,%s,%s,%s,%s)""", (tenant, rid, legacy, old_hash, official, current, proof))
    assert get(client, inspect_path(payload)).json()["candidates"] == []
    for event_id in (legacy, official):
        result = post(client, REF, {**payload, "source_event_id": str(event_id)}, key="cross-cutover")
        assert result.status_code == 200 and result.headers["Idempotency-Replayed"] == "true"
        assert result.json()["id"] == str(rid) and result.json()["history"] == initial["history"]
        assert result.json()["source"]["case_version"] is None
    assert len(get(client, REF, case_id=str(cid)).json()["items"]) == 1


if PATCHED:
    test_postgres_restart = postgres_restart


if __name__ == "__main__":
    payload, first, accepted, body, key = json.load(sys.stdin)
    with pg_host(sys.argv[1]) as client:
        for retry in ("pg-first", "pg-second"):
            result = post(client, REF, payload, key=retry)
            assert result.status_code == 200 and result.json() == first
        path = REF + "/" + first["id"]
        assert get(client, path).json() == accepted
        result = post(client, path + "/accept", body, key=key, version=1)
        assert result.headers["Idempotency-Replayed"] == "true" and result.json() == accepted
        assert len(result.json()["history"]) == 2

def mounted_dom(case):
    """Pipe actual component fetches to this fixture's ASGI transport, without a browser server."""
    from unittest.mock import patch

    if not (ROOT / "apps/admin/node_modules/jsdom").is_dir():
        pytest.skip("admin dependencies absent")
    client = case.client
    normal, _ = service_event(client)
    restricted, _ = service_event(client, restricted=True)
    stale, _ = service_event(client)
    script = Path(__file__).with_name("ux5-service-referral-integration.test.mjs")
    with subprocess.Popen(["node", str(script), "--asgi"], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        print(json.dumps([normal, restricted, stale, case.published["id"], case.finding]), file=proc.stdin, flush=True)
        for line in proc.stdout:
            request = json.loads(line)
            headers = {**auth(request["actor"]), **request["headers"]}
            path = request["path"]
            assert path.startswith("/api/v1/")
            if request["fault"] == "race":
                # Another real, committed decision wins before the stale submit.
                assert post(client, path.removeprefix(PREFIX), {"rejection_reason": "另一筆判定"}, version=1).status_code == 200
            if request["fault"] == "timeout":
                with patch.object(case.runtime.service_case_service, "get_audit_referral_events", side_effect=TimeoutError):
                    response = client.get(path, headers=headers)
            else:
                response = client.request(request["method"], path, headers=headers, content=request.get("body"))
            print(json.dumps([response.status_code, dict(response.headers), response.json()]),
                  file=proc.stdin, flush=True)
        assert proc.wait(timeout=30) == 0


if PATCHED:
    test_mounted_dom = mounted_dom
