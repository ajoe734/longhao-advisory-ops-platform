"""Run the shared patch in a disposable copy. All HTTP uses the mounted ASGI app, no listeners."""
import json
import os
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
from types import SimpleNamespace

import pytest

from longhao_platform.contracts import ROOT
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from modules.service_cases.service import ServiceCaseService
from qa.test_ux_v4_audit import (
    LEAD, OWNER, PREFIX, approve_plan, auth, checked, get, identity, plan_body, platform, post, schemas, source_event,
)
from tests.modules.audit.test_ux5_population_lock import synthetic_control_population

PATCH = ROOT / "project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch"
PATCHED = hasattr(ServiceCaseService, "get_audit_referral_events")
REF = "/service-referrals"
SERVICE = "/api/v1/service-cases"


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
                        "tests/modules/audit/test_ux5_service_referral_integration.py",
                        "tests/modules/audit/test_ux5_service_referral_postgres.py",
                        "tests/e2e/ux5_uat/test_ci_integration.py::"
                        "test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests"],
                       env=env, cwd=checkout, check=True)
        cases = {row.attrib["name"]: row for row in ElementTree.parse(checkout / "referrals.xml").iter("testcase")}
        required = ["test_mounted_routes", "test_failures_and_recovery", "test_notice_consumers",
                    "test_referral_reads_preserve_service_metrics[escalated]",
                    "test_referral_reads_preserve_service_metrics[reopened]",
                    "test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests"]
        if os.environ.get("GITHUB_ACTIONS") == "true":
            required.extend(["test_referral_migration", "test_postgres_restart"])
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


@pytest.fixture
def case(platform, schemas):  # noqa: F811
    """Create an eligible finding entirely through the existing UC-20 endpoints."""

    client, runtime = platform
    source = source_event(client)
    draft = plan_body(client, source)
    with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
        path, _ = approve_plan(client, draft, LEAD, schemas)
        plan = checked(post(client, path + "/samples", {
            "source_event_id": chosen["id"], "selection_reason": "合成選樣", "collection_minutes": 5,
        }, version=2), 201, schemas, "AuditPlanDetail")
    plan = checked(post(client, path + "/workpapers", {
        "title": "合成底稿", "procedure": "核對控制紀錄", "conclusion": "待補佐證",
        "sample_ids": [plan["samples"][0]["id"]],
    }, version=3), 201, schemas, "AuditPlanDetail")
    plan = checked(post(client, path + "/findings", {
        "title": "需補核決佐證", "description": "請提供合成改善紀錄", "severity": "high", "due_on": "2099-01-01",
        "workpaper_id": plan["workpapers"][0]["id"], "responsible_unit": "finance",
        "owner_id": identity(client, OWNER),
    }, version=4), 201, schemas, "AuditPlanDetail")
    return SimpleNamespace(client=client, runtime=runtime, plan=path, finding=plan["findings"][0]["id"], published=plan)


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
    for target, actor in ((path, "outside-tenant"), (f"{REF}/{uuid4()}", LEAD)):
        for action, body in (("accept", command), ("reject", {"rejection_reason": "測試"})):
            missing = post(client, f"{target}/{action}", body, actor, version=1)
            assert missing.status_code == 404, missing.text
            assert missing.json()["code"] == "AUDIT_SERVICE_REFERRAL_NOT_FOUND"


def failures_and_recovery(platform, monkeypatch):
    client, runtime = platform
    payload, asset = service_event(client, restricted=True)
    info = get(client, inspect_path(payload)).json()
    assert info["candidates"][0]["restricted"] and asset not in str(info) and "test_reason" not in str(info)
    row = checked(post(client, REF, payload, key="restricted-key"), 201, None)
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
    rejected = checked(post(client, path + "/reject", rejection, version=1, key="reject-one"), 200, None)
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
