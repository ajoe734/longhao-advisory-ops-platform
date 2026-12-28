"""UC-18 via the real platform HTTP composition and synthetic evidence boundary."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import ROOT, PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Principal
from modules.compliance.gate import (
    CUSTOMER_DISPLAY, DEDICATED_MEMBER_PORTFOLIO, MODEL_SIGNAL_SUBSCRIPTION, SERVICE_ACTIVATION,
    ServiceCapabilityGate, VerifiedCompanyApproval,
)

PREFIX = "/api/v1/compliance"
MARKETING = "marketing"
REVIEWER = "compliance-reviewer"
SUPERVISOR = "compliance-supervisor"
AUDITOR = "internal-auditor"


class TestAuthenticator(SyntheticAuthenticator):
    def authenticate(self, request) -> Principal:
        marker = request.headers.get("authorization")
        if marker == "Bearer synthetic-dual-role":
            return Principal(UUID(int=50), SYNTHETIC_TENANT_ID, "dual", frozenset({"marketing", "compliance_reviewer", "compliance_supervisor"}))
        if marker == "Bearer synthetic-other-tenant":
            return Principal(UUID(int=51), UUID(int=52), "other", frozenset({"marketing", "compliance_supervisor"}))
        if marker == "Bearer synthetic-nonhuman-reviewer":
            return Principal(UUID(int=53), SYNTHETIC_TENANT_ID, "service", frozenset({"compliance_supervisor"}), actor_type="service")
        principal = super().authenticate(request)
        return replace(principal, enabled=False) if marker == "Bearer synthetic-sales-2" else principal


@pytest.fixture(scope="module")
def schemas():
    return yaml.safe_load((ROOT / "api/openapi.yaml").read_text())["components"]


@pytest.fixture
def platform():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=TestAuthenticator())
    with TestClient(create_app(runtime)) as client:
        yield client, runtime


def read(client, path, actor=MARKETING, **kwargs):
    return client.get(PREFIX + path, headers={"Authorization": f"Bearer synthetic-{actor}"}, **kwargs)


def write(client, path, body, actor=MARKETING, *, version=None, key=None):
    headers = {"Authorization": f"Bearer synthetic-{actor}", "Idempotency-Key": key or str(uuid4())}
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    return client.post(PREFIX + path, headers=headers, json=body)


def asset(client, text, actor=MARKETING, **kwargs):
    response = client.post(
        "/internal/platform/world/assets", headers={"Authorization": f"Bearer synthetic-{actor}"},
        json={"label": "合成證據", "content": text, **kwargs},
    )
    assert response.status_code == 201, response.text
    return response.json()


def draft(client, content="合成活動初稿", scope="existing_services", actor=MARKETING):
    return {
        "title": "合成活動", "content_asset_id": asset(client, content, actor)["asset_id"],
        "purpose": "event", "audience": "prospects", "channel": "event",
        "service_scope": scope, "source_ref": "campaign:synthetic-ux18",
        "valid_from": "2025-01-01T00:00:00Z", "valid_until": "2099-12-31T00:00:00Z",
    }


def policy_assessment():
    """A complete synthetic UC-18-C assessment for proposals that can be approved."""
    return {
        "change_source": {"type": "product_decision", "ref": "decision-synthetic"},
        "applies": True,
        "impacts": [
            {"area": area, "affected": area == "contract", "reference": f"UC-18/{area}/v1", "detail": "合成逐項判斷"}
            for area in ("policy", "contract", "disclosure", "permission", "rule", "training")
        ],
    }


def target(row):
    return {field: row[field] for field in ("revision", "revision_sha256")}


def use(client, row, **overrides):
    evidence = asset(client, f"合成場次回執 {uuid4()}")
    return {
        **target(row), "purpose": row["purpose"], "audience": row["audience"], "channel": row["channel"],
        "evidence_asset_id": evidence["asset_id"], "placement_ref": "synthetic-event-01",
        "cost_twd_cents": 2400, "opportunities": 8, "conversions": 2, **overrides,
    }


def decision(client, path, row, version, decision, actor=REVIEWER, **scope):
    return write(client, path, {
        **target(row), **scope, "decision": decision, "reason": "合成覆核決定",
        "evidence_asset_id": asset(client, f"合成覆核依據 {decision}", actor)["asset_id"],
    }, actor, version=version)


def checked(response, status, schemas, schema=None):
    assert response.status_code == status, response.text
    body = response.json()
    if schema:
        Draft202012Validator(
            {"$ref": f"#/components/schemas/{schema}", "components": schemas},
            format_checker=FormatChecker(),
        ).validate(body)
    if response.is_success and "version" in body:
        assert response.headers["ETag"] == f'"{body["version"]}"'
    return body


def problem(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["code"] == code
    assert response.headers["X-Correlation-Id"] == response.json()["correlation_id"]


def test_material_lifecycle_and_source_evidence(platform, schemas):
    client, runtime = platform
    assert checked(read(client, "/materials"), 200, schemas, "ComplianceMaterialQueue") == {"items": [], "next_cursor": None}
    create = draft(client)
    problem(write(client, "/materials", {**create, "company_approved": True}), 422, "COMPLIANCE_INVALID_REQUEST")
    key = str(uuid4())
    initial = checked(write(client, "/materials", create, key=key), 201, schemas, "ComplianceMaterial")
    path = f"/materials/{initial['id']}"
    row = initial["versions"][0]
    replay = write(client, "/materials", create, key=key)
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == initial
    problem(write(client, "/materials", {**create, "title": "衝突"}, key=key), 409, "IDEMPOTENCY_PAYLOAD_CONFLICT")

    observed = use(client, row)
    problem(write(client, path + "/uses", observed, version=1), 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    problem(write(client, path + "/submissions", target(row)), 428, "COMPLIANCE_IF_MATCH_REQUIRED")
    problem(write(client, path + "/submissions", {**target(row), "revision_sha256": "0" * 64}, version=1),
            409, "COMPLIANCE_REVISION_DIGEST_MISMATCH")
    pending = checked(write(client, path + "/submissions", target(row), version=1), 200, schemas, "ComplianceMaterial")
    assert pending["versions"][0]["state"] == "submitted"
    queue = checked(read(client, "/materials", REVIEWER), 200, schemas, "ComplianceMaterialQueue")
    assert queue["items"][0]["state"] == "submitted"
    assert "decide_compliance_material" in read(client, path, REVIEWER).json()["allowed_actions"]
    problem(write(client, path + "/versions", create, version=2), 409, "COMPLIANCE_REVIEW_IN_PROGRESS")
    returned = checked(decision(client, path + "/decisions", row, 2, "return"), 200, schemas, "ComplianceMaterial")
    assert returned["versions"][0]["decisions"][0]["reason"] == "合成覆核決定"
    problem(write(client, path + "/submissions", target(row), version=3), 409, "COMPLIANCE_DRAFT_REQUIRED")
    problem(write(client, path + "/uses", observed, version=3), 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")

    revised = checked(write(client, path + "/versions", {**draft(client, "合成補正稿"), "channel": "website"}, version=3),
                      201, schemas, "ComplianceMaterial")
    next_row = revised["versions"][1]
    assert next_row["revision"] == 2
    assert next_row["revision_sha256"] != row["revision_sha256"]
    assert revised["versions"][0] == returned["versions"][0]
    problem(write(client, path + "/submissions", target(next_row), version=3), 412, "STALE_AGGREGATE_VERSION")
    checked(write(client, path + "/submissions", target(next_row), version=4), 200, schemas, "ComplianceMaterial")
    approved = checked(decision(client, path + "/decisions", next_row, 5, "approve"), 200, schemas, "ComplianceMaterial")
    assert approved["effective_revision"] == 2
    assert approved["versions"][1]["effective_at"]
    problem(write(client, path + "/uses", observed, version=6), 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    for field, wrong in (("purpose", "advertisement"), ("audience", "members"), ("channel", "email")):
        problem(write(client, path + "/uses", use(client, next_row, **{field: wrong}), version=6),
                422, "COMPLIANCE_USE_OUTSIDE_APPROVED_SCOPE")
    problem(write(client, path + "/uses", use(client, next_row, conversions=9), version=6),
            422, "COMPLIANCE_CONVERSION_COUNT_INVALID")
    usage = use(client, next_row)
    key = str(uuid4())
    used = checked(write(client, path + "/uses", usage, version=6, key=key), 201, schemas, "ComplianceMaterial")
    replay = write(client, path + "/uses", usage, version=6, key=key)
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == used
    problem(write(client, path + "/uses", usage, version=7), 409, "COMPLIANCE_USE_EVIDENCE_REUSED")
    evidence = used["uses"][0]
    assert evidence["evidence"]["asset_id"] == usage["evidence_asset_id"]
    assert evidence["revision_sha256"] == next_row["revision_sha256"]
    assert evidence["approval_evidence"] == approved["versions"][1]["decisions"][0]["evidence"]
    assert evidence["used_at"] >= approved["versions"][1]["effective_at"]
    assert evidence["mode"] == "synthetic"
    summary = used["metrics_by_source"][0]
    assert (summary["source_ref"], summary["cost_twd_cents"], summary["opportunities"], summary["conversions"]) == (create["source_ref"], 2400, 8, 2)
    assert (summary["conversion_rate_bps"], summary["cost_per_conversion_twd_cents"]) == (2500, 1200)

    # New draft retains the prior active approval until an independent replacement.
    third = checked(write(client, path + "/versions", {**draft(client, "合成新版"), "source_ref": "campaign:synthetic-next"}, version=7),
                    201, schemas, "ComplianceMaterial")
    assert third["effective_revision"] == 2
    row3 = third["versions"][2]
    checked(write(client, path + "/submissions", target(row3), version=8), 200, schemas, "ComplianceMaterial")
    replaced = checked(decision(client, path + "/decisions", row3, 9, "approve"), 200, schemas, "ComplianceMaterial")
    assert replaced["versions"][1]["state"] == "superseded"
    problem(write(client, path + "/uses", use(client, next_row), version=10), 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    used3 = checked(write(client, path + "/uses", use(client, row3, opportunities=0, conversions=0), version=10), 201, schemas)
    assert [metrics["source_ref"] for metrics in used3["metrics_by_source"]] == [create["source_ref"], "campaign:synthetic-next"]
    assert used3["metrics_by_source"][1]["conversion_rate_bps"] is None
    withdraw = checked(decision(client, path + "/decisions", row3, 11, "withdraw", SUPERVISOR), 200, schemas, "ComplianceMaterial")
    assert withdraw["effective_revision"] is None and withdraw["uses"][0] == evidence
    problem(write(client, path + "/uses", use(client, row3), version=12), 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
    assert checked(read(client, path, AUDITOR), 200, schemas, "ComplianceMaterial")["allowed_actions"] == []
    events = [event for event in runtime.store.outbox() if event.producer == "M14"]
    audits = [item for item in runtime.store.audits() if item.resource_type == "compliance_material" and item.outcome == "success"]
    assert len(events) == len(audits) == 12
    assert [event.aggregate_version for event in events] == list(range(1, 13))
    assert [event.payload["use_id"] for event in events if event.payload["action"] == "use"] == [row["id"] for row in withdraw["uses"]]


def test_authorization_tenant_pagination_and_evidence_classification(platform, schemas):
    client, runtime = platform
    assert client.get("/health/ready").json()["loaded_modules"] == 14
    assert client.get(PREFIX + "/materials").status_code == 401
    for actor in ("sales", "sales-2", "member-a", "aml-officer", "worker", "nonhuman-reviewer"):
        assert read(client, "/materials", actor).status_code == 403
    bad = asset(client, "合成隔離資料", "aml-officer", classification="aml_restricted")
    problem(write(client, "/materials", {**draft(client), "content_asset_id": bad["asset_id"]}),
            422, "COMPLIANCE_EVIDENCE_UNAVAILABLE")
    maker = "dual-role"
    first = checked(write(client, "/materials", draft(client, actor=maker), maker), 201, schemas)
    second = checked(write(client, "/materials", draft(client, "第二筆")), 201, schemas)
    page = checked(read(client, "/materials", params={"limit": 1}), 200, schemas, "ComplianceMaterialQueue")
    assert [row["id"] for row in page["items"]] == [first["id"]]
    next_page = checked(read(client, "/materials", params={"limit": 1, "cursor": page["next_cursor"]}), 200, schemas)
    assert next_page["next_cursor"] is None and next_page["items"][0]["id"] == second["id"]
    other_page = checked(read(client, "/materials", "other-tenant"), 200, schemas)
    assert other_page["items"] == []
    problem(read(client, "/materials", "other-tenant", params={"cursor": page["next_cursor"]}),
            422, "COMPLIANCE_CURSOR_INVALID")
    path = f"/materials/{first['id']}"
    row = first["versions"][0]
    problem(read(client, path, "other-tenant"), 404, "COMPLIANCE_MATERIAL_NOT_FOUND")
    problem(write(client, path + "/submissions", target(row), "other-tenant", version=1),
            404, "COMPLIANCE_MATERIAL_NOT_FOUND")
    problem(write(client, path + "/versions", draft(client), version=1), 403, "COMPLIANCE_MATERIAL_OWNER_REQUIRED")
    checked(write(client, path + "/submissions", target(row), maker, version=1), 200, schemas)
    problem(decision(client, path + "/decisions", row, 2, "approve", maker),
            403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED")
    problem(decision(client, path + "/decisions", row, 2, "approve", AUDITOR), 403, "AUTHORIZATION_DENIED")
    checked(decision(client, path + "/decisions", row, 2, "approve"), 200, schemas)
    problem(decision(client, path + "/decisions", row, 3, "withdraw"), 403, "AUTHORIZATION_DENIED")
    assert len([event for event in runtime.store.outbox() if event.aggregate_id == UUID(first["id"])]) == 3


def test_policy_versions_and_fail_closed_service_gates(platform, schemas):
    client, runtime = platform
    scope = "model_signal_subscription"
    board = checked(read(client, "/policies", REVIEWER), 200, schemas, "CompliancePolicyBoard")
    assert len(board["lines"]) == 8
    assert all(line["baseline_source"] and line["gap"] and line["responsible_role"] for line in board["lines"])
    gates = checked(read(client, "/service-gates", "entitlement-service"), 200, schemas, "ComplianceServiceGates")
    assert all(item["company_status"] == "TBD" and not item["customer_display_allowed"] and not item["service_activation_allowed"]
               for item in gates["items"])
    problem(read(client, "/service-gates", "member-a"), 403, "AUTHORIZATION_DENIED")
    problem(read(client, "/policies", "member-a"), 403, "AUTHORIZATION_DENIED")

    material = checked(write(client, "/materials", draft(client, scope=scope)), 201, schemas)
    path = f"/materials/{material['id']}"
    row = material["versions"][0]
    checked(write(client, path + "/submissions", target(row), version=1), 200, schemas)
    checked(decision(client, path + "/decisions", row, 2, "approve"), 200, schemas)
    problem(write(client, path + "/uses", use(client, row), version=3), 409, "COMPLIANCE_POLICY_REVIEW_REQUIRED")

    documents = [line["document"] for line in board["lines"] if line["service_scope"] == scope]
    for index, document in enumerate(documents):
        selector = {"service_scope": scope, "document": document}
        proposal = {
            **selector, **policy_assessment(), "change_summary": "比較並修訂合成條文", "applicability": "適用合成受眾",
            "system_impact": "驗證流程與留存", "filing_note": "合成送件記錄",
            "document_asset_id": asset(client, f"{document} 合成版本", REVIEWER)["asset_id"],
            "training_asset_id": asset(client, f"{document} 合成訓練", REVIEWER)["asset_id"],
            "filing_receipt_asset_id": asset(client, f"{document} 合成送件回執", REVIEWER)["asset_id"],
        }
        def latest(result):
            return next(line["versions"][-1] for line in result["lines"]
                        if line["document"] == document and line["service_scope"] == scope)

        maker = "dual-role" if index == 0 else REVIEWER
        board = checked(write(client, "/policies/versions", proposal, maker, version=board["version"]),
                        201, schemas, "CompliancePolicyBoard")
        proposed = latest(board)
        assert proposed["training_evidence"] and proposed["filing_receipt"] and proposed["state"] == "submitted"
        if index == 0:
            problem(decision(client, "/policies/decisions", proposed, board["version"], "approve", maker, **selector),
                    403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED")
            old_version = board["version"]
            board = checked(decision(client, "/policies/decisions", proposed, board["version"], "return", SUPERVISOR, **selector),
                            200, schemas, "CompliancePolicyBoard")
            assert latest(board)["state"] == "returned"
            problem(write(client, "/policies/versions", proposal, maker, version=old_version), 412, "STALE_AGGREGATE_VERSION")
            board = checked(write(client, "/policies/versions", {**proposal, "change_summary": "補正合成控制"}, maker, version=board["version"]),
                            201, schemas, "CompliancePolicyBoard")
            proposed = latest(board)
            assert proposed["revision"] == 2
        board = checked(decision(client, "/policies/decisions", proposed, board["version"], "approve", SUPERVISOR, **selector),
                        200, schemas, "CompliancePolicyBoard")
        assert latest(board)["state"] == "approved" and latest(board)["decision"]["evidence"]
        assert board["service_gates"] == gates
    used = checked(write(client, path + "/uses", use(client, row), version=3), 201, schemas, "ComplianceMaterial")
    refs = used["uses"][0]["policy_versions"]
    assert [(ref["document"], ref["revision"]) for ref in refs] == [(document, 2 if i == 0 else 1) for i, document in enumerate(documents)]
    assert read(client, "/service-gates", "entitlement-service").json() == gates
    for item in gates["items"]:
        for permission in (CUSTOMER_DISPLAY, SERVICE_ACTIVATION):
            assert runtime.service_capabilities.decision(SYNTHETIC_TENANT_ID, item["service_scope"], permission) == (False, None)
    other_board = checked(read(client, "/policies", "other-tenant"), 200, schemas, "CompliancePolicyBoard")
    assert other_board["version"] == 1 and not any(line["versions"] for line in other_board["lines"])


def test_without_synthetic_providers_keeps_gate_locked(schemas):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=False), authenticator=TestAuthenticator())
    with TestClient(create_app(runtime)) as client:
        result = checked(read(client, "/service-gates", "entitlement-service"), 200, schemas, "ComplianceServiceGates")
        assert all(not item["customer_display_allowed"] and not item["service_activation_allowed"] for item in result["items"])
        problem(write(client, "/materials", {}), 503, "COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE")


def test_compliance_admin_entry_and_uat_catalog():
    screens = json.loads((ROOT / "apps/admin/src/registry.json").read_text())
    assert len([screen for screen in screens if screen["id"].startswith("UI-")]) == 34
    assert any(screen["id"] == "UI-21" and screen["path"] == "/crm/funnel" and screen["title"] == "漏斗分析"
               for screen in screens)
    assert any(screen["id"] == "UX4-17" and screen["path"] == "/compliance" for screen in screens)
    if (ROOT / "apps/admin/dist/index.html").exists():
        with TestClient(create_app()) as client:
            shell = client.get("/admin/")
            assert shell.status_code == 200 and 'id="root"' in shell.text
            script = shell.text.split('src="', 1)[1].split('"', 1)[0]
            assert "素材與使用證據" in client.get(script).text
    catalog = json.loads((ROOT / "api/operation-catalog.json").read_text())
    expected = {row["operation_id"] for row in catalog if row["path"].startswith("/compliance/")}
    cases = json.loads((ROOT / "qa/test-catalog.json").read_text())["tests"]
    assert expected <= {op for row in cases if row["id"].startswith("UAT-UX4-COMPLIANCE-") for op in row["operation_ids"]}


class CompanyAuthorityFixture:
    """Tests authorization policy with synthetic proof of a formal authority decision."""

    def __init__(self):
        self.rows = {}
        self.unavailable = False

    def current(self, tenant_id, capability):
        if self.unavailable:
            raise TimeoutError
        return self.rows.get(capability)

    def approve(self, capability, *permissions):
        now = datetime.now(timezone.utc)
        row = VerifiedCompanyApproval(
            uuid4(), SYNTHETIC_TENANT_ID, capability, 3, frozenset(permissions),
            "a" * 64, now - timedelta(hours=1), now + timedelta(hours=1),
        )
        self.rows[capability] = row
        return row


def test_company_authority_rejects_unverified_or_stale_receipts():
    capability = MODEL_SIGNAL_SUBSCRIPTION
    authority = CompanyAuthorityFixture()
    gate = ServiceCapabilityGate(authority)
    assert not ServiceCapabilityGate().permits(SYNTHETIC_TENANT_ID, capability, CUSTOMER_DISPLAY)
    assert not gate.permits(SYNTHETIC_TENANT_ID, capability, SERVICE_ACTIVATION)
    valid = authority.approve(capability, CUSTOMER_DISPLAY)
    assert gate.permits(SYNTHETIC_TENANT_ID, capability, CUSTOMER_DISPLAY)
    assert not gate.permits(SYNTHETIC_TENANT_ID, capability, SERVICE_ACTIVATION)
    assert not gate.permits(uuid4(), capability, CUSTOMER_DISPLAY)
    assert not gate.permits(SYNTHETIC_TENANT_ID, "unknown", CUSTOMER_DISPLAY)
    for bad in (
        replace(valid, capability=DEDICATED_MEMBER_PORTFOLIO),
        replace(valid, evidence_sha256="unverified"),
        replace(valid, valid_until=datetime.now(timezone.utc) - timedelta(seconds=1)),
        replace(valid, effective_from=datetime.now(timezone.utc) + timedelta(minutes=1)),
        replace(valid, permissions=frozenset({"unverified"})),
    ):
        authority.rows[capability] = bad
        assert not gate.permits(SYNTHETIC_TENANT_ID, capability, CUSTOMER_DISPLAY)
    authority.rows[capability] = valid
    authority.unavailable = True
    assert not gate.permits(SYNTHETIC_TENANT_ID, capability, CUSTOMER_DISPLAY)


@pytest.mark.parametrize("service_code", ["MODEL_SIGNAL_SUBSCRIPTION", "MEMBER_PORTFOLIO"])
def test_default_synthetic_runtime_denies_actual_new_service_display_and_signup(monkeypatch, service_code):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    monkeypatch.setattr(synthetic_seed, "SERVICE_CODE", service_code)
    with TestClient(create_app(runtime)) as client:
        demo = synthetic_seed.Seeder(client, existing_world(runtime))
        configuration = synthetic_seed.seed_configuration(demo)
        path = f"/contract-packages/{configuration['package_id']}"
        demo.call("member-a", "GET", path, expect=(404,))
        demo.call("contract-operator", "GET", path)
        with pytest.raises(synthetic_seed.SeedError, match=r"/customer-signature -> 404"):
            synthetic_seed.onboard_customer(demo, configuration, "member-a", "未核定合成會員", "+886900000118")


def test_subscription_entitlement_entry_requires_company_approval(monkeypatch, schemas):
    capability = MODEL_SIGNAL_SUBSCRIPTION
    authority = CompanyAuthorityFixture()
    authority.approve(capability, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), company_approvals=authority)
    monkeypatch.setattr(synthetic_seed, "SERVICE_CODE", "MODEL_SIGNAL_SUBSCRIPTION")
    with TestClient(create_app(runtime)) as client:
        demo = synthetic_seed.Seeder(client, existing_world(runtime))
        configuration = synthetic_seed.seed_configuration(demo)
        entry = synthetic_seed.onboard_customer(
            demo, configuration, "member-a", "合成模型訂閱會員", "+886900000108", stop_after="accepted",
        )
        contract = f"/contracts/{entry['contract_id']}"
        package = f"/contract-packages/{configuration['package_id']}"
        entitlements = f"/customers/{entry['customer_id']}/entitlements"
        demo.service("M02", "payments").set_condition(demo.world.tenant_id, entry["application_id"], "synthetic-paid-uc04")

        def evaluate():
            etag = demo.call("contract-operator", "GET", contract).etag
            return demo.call("entitlement-service", "POST", contract + "/entitlement-evaluations", {
                "cause_event_id": str(uuid4()), "policy_version": "synthetic-uc04",
            }, etag=etag).body

        authority.rows.clear()
        denied = evaluate()
        assert denied["decision"] == "deny"
        assert denied["condition_snapshots"][0]["company_capability"] == {
            "service_scope": capability, "allowed": False, "approval_id": None, "evidence_sha256": None,
        }
        assert demo.call("contract-operator", "GET", entitlements).body["items"][0]["state"] == "locked"
        assert demo.call("member-a", "GET", entitlements).body["items"] == []
        demo.call("member-a", "GET", package, expect=(404,))

        authority.approve(capability, CUSTOMER_DISPLAY)
        demo.call("member-a", "GET", package)
        assert demo.call("member-a", "GET", entitlements).body["items"][0]["state"] == "locked"
        assert evaluate()["decision"] == "deny"

        proof = authority.approve(capability, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
        accepted = checked(read(client, "/service-gates", "entitlement-service"), 200, schemas, "ComplianceServiceGates")
        assert accepted["items"][0] == {
            "service_scope": capability, "company_status": "approved",
            "customer_display_allowed": True, "service_activation_allowed": True,
        }
        granted = evaluate()
        assert granted["decision"] == "grant"
        Draft202012Validator(
            {"$ref": "#/components/schemas/EntitlementDecision", "components": schemas},
            format_checker=FormatChecker(),
        ).validate(granted)
        assert granted["condition_snapshots"][0]["company_capability"]["approval_id"] == str(proof.id)
        assert granted["condition_snapshots"][0]["company_capability"]["evidence_sha256"] == proof.evidence_sha256
        authority.approve(capability, CUSTOMER_DISPLAY)
        stale_active = demo.call("member-a", "GET", entitlements + "?state=active").body["items"]
        assert stale_active == [], "Read still exposes an active entitlement after company activation permission was removed."
        assert demo.call("member-a", "GET", entitlements).body["items"][0]["state"] == "locked"
        authority.approve(capability, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
        assert demo.call("member-a", "GET", entitlements).body["items"][0]["state"] == "active"
        demo.call("member-a", "GET", package)

        authority.unavailable = True
        assert evaluate()["decision"] == "deny"
        assert demo.call("member-a", "GET", entitlements).body["items"] == []


@pytest.mark.parametrize("with_authority", [False, True])
def test_shared_gate_at_candidate_catalog_public_entry(with_authority):
    probes = pytest.importorskip("test_ux_v4_catalog", reason="requires the independently owned Catalog #57 integration overlay")
    authority = CompanyAuthorityFixture()
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test"), company_approvals=authority if with_authority else None,
    )
    with TestClient(create_app(runtime)) as client:
        public_path = "/api/v1/member/catalog/portfolios"
        member_headers = {"Authorization": "Bearer synthetic-member-a"}
        problem(client.get(public_path, headers=member_headers), 403, "COMPANY_CAPABILITY_NOT_APPROVED")
        created = probes.ingest(client, probes.catalog_snapshot(str(uuid4()), source_version=1), "compliance-catalog-scope")
        assert created.status_code == 202, created.text
        record = created.json()["id"]
        for version, actor, action in ((1, "product-operator", "product_verified"),
                                        (2, "research-supervisor", "research_verified"),
                                        (3, "compliance-reviewer", "compliance_approved")):
            approved = probes.review(client, record, version, actor, action, f"compliance-catalog-{version}")
            assert approved.status_code == 200, approved.text
        problem(client.get(public_path, headers=member_headers), 403, "COMPANY_CAPABILITY_NOT_APPROVED")
        if with_authority:
            authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
            pending = client.get(public_path, headers=member_headers)
            assert pending.status_code == 200 and pending.json()["items"] == []

            probes.acknowledge(client, approved.json())
            result = client.get(public_path, headers=member_headers)
            assert result.status_code == 200
            assert [item["listing_version"] for item in result.json()["items"]] == [1]

            authority.approve(MODEL_SIGNAL_SUBSCRIPTION, SERVICE_ACTIVATION)
            problem(client.get(public_path, headers=member_headers), 403, "COMPANY_CAPABILITY_NOT_APPROVED")


def test_shared_gate_at_candidate_member_requires_explicit_authority():
    probes = pytest.importorskip("test_ux_v4_member_portfolio", reason="requires the independently owned Member #63 integration overlay")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        demo = synthetic_seed.Seeder(client, existing_world(runtime))
        denied = demo.call("member-a", "GET", probes.BASE, expect=(403,))
        assert denied.body["code"] == "COMPANY_CAPABILITY_NOT_APPROVED"
        denied = probes.consent(demo, f"{probes.BASE}/{uuid4()}", '"1"', expect=(403,))
        assert denied.body["code"] == "COMPANY_CAPABILITY_NOT_APPROVED"


def test_shared_gate_at_candidate_member_read_and_setup_entries(monkeypatch):
    probes = pytest.importorskip("test_ux_v4_member_portfolio", reason="requires the independently owned Member #63 integration overlay")
    capability = DEDICATED_MEMBER_PORTFOLIO
    authority = CompanyAuthorityFixture()
    authority.approve(capability, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), company_approvals=authority)
    monkeypatch.setattr(synthetic_seed, "SERVICE_CODE", "MEMBER_PORTFOLIO")
    with TestClient(create_app(runtime)) as client:
        demo = synthetic_seed.Seeder(client, existing_world(runtime))
        configuration = synthetic_seed.seed_configuration(demo)
        entry = synthetic_seed.onboard_customer(demo, configuration, "member-a", "合成親帶會員", "+886900000109")
        route = probes.workspace(entry)
        detail = demo.call("member-a", "GET", route)
        authorized = probes.consent(demo, route, detail.etag)
        source = probes.source_for(demo, entry)

        authority.rows.clear()
        for member_path in (probes.BASE, route):
            denied = demo.call("member-a", "GET", member_path, expect=(403,))
            assert denied.body["code"] == "COMPANY_CAPABILITY_NOT_APPROVED"
        denied = probes.bind(demo, route, authorized.etag, source, expect=(403,))
        assert denied.body["code"] == "COMPANY_CAPABILITY_NOT_APPROVED"
        denied = probes.consent(demo, route, authorized.etag, expect=(403,))
        assert denied.body["code"] == "COMPANY_CAPABILITY_NOT_APPROVED"
        assert probes.consent(demo, route, authorized.etag, scopes=()).status == 200
