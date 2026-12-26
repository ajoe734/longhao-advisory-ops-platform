"""UC-20 runs through composed M14 and audit HTTP with synthetic identities."""
from __future__ import annotations

import json
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import ROOT, PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from longhao_platform.types import Principal, utc_now

PREFIX = "/api/v1/audit"
LEAD = "internal-auditor"
REVIEWER = "audit-reviewer"
OWNER = "audit-finance-owner"
OTHER_OWNER = "audit-service-owner"


class ExtendedSyntheticAuth(SyntheticAuthenticator):
    def authenticate(self, request):
        marker = request.headers.get("authorization", "")
        if marker == "Bearer synthetic-dual-auditor":
            return Principal(UUID(int=91), SYNTHETIC_TENANT_ID, "test-dual",
                             frozenset({"internal_auditor", "compliance_supervisor"}))
        if marker == "Bearer synthetic-outside-tenant":
            return Principal(UUID(int=92), UUID(int=93), "test-cross", frozenset({"internal_auditor", "control_remediation_owner"}))
        if marker == "Bearer synthetic-audit-service":
            return Principal(UUID(int=94), SYNTHETIC_TENANT_ID, "test-service", frozenset({"internal_auditor"}), actor_type="service")
        return super().authenticate(request)


@pytest.fixture(scope="module")
def schemas():
    return yaml.safe_load((ROOT / "api/openapi.yaml").read_text())["components"]


@pytest.fixture
def platform():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=ExtendedSyntheticAuth())
    with TestClient(create_app(runtime)) as client:
        yield client, runtime


def auth(actor):
    return {"Authorization": f"Bearer synthetic-{actor}"}


def get(client, path, actor=LEAD, **params):
    return client.get(PREFIX + path, headers=auth(actor), params=params)


def post(client, path, body, actor=LEAD, *, version=None, key=None):
    headers = {**auth(actor), "Idempotency-Key": key or str(uuid4())}
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    return client.post(PREFIX + path, headers=headers, json=body)


def checked(response, status, schemas, schema=None):
    assert response.status_code == status, response.text
    body = response.json()
    if schema:
        Draft202012Validator(
            {"$ref": f"#/components/schemas/{schema}", "components": schemas}, format_checker=FormatChecker(),
        ).validate(body)
    version = body.get("version", body.get("finding", {}).get("version"))
    if version is not None:
        assert response.headers["ETag"] == f'"{version}"'
    return body


def denied(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["code"] == code
    assert response.json()["correlation_id"] == response.headers["X-Correlation-Id"]


def identity(client, key):
    rows = client.get("/internal/platform/dev-identities").json()["items"]
    return next(persona["actor_id"] for persona in rows if persona["key"] == key)


def operating_proof():
    return {"root_cause": "缺少檢核", "corrective_actions": ["新增檢核"],
            "control_period_start": utc_now().date().isoformat(), "control_period_end": utc_now().date().isoformat()}


def fresh_event(client, path, **changes):
    """Seed the built-in test ledger without replacing its reader or scope validation."""
    from dataclasses import replace
    from modules.audit.service import APPROVE

    runtime = client.app.state.runtime
    assert runtime.config.environment == "test"
    audit = runtime.commands._handlers[f"m14.{APPROVE}"].handler.__self__
    ledger = audit.evidence.service.finance.repository
    subject = get(client, path).json()["scopes"][0]
    original = next(item for item in ledger.snapshot().audit_events if item.aggregate_id == subject["aggregate_id"])
    row = replace(original, **{"id": str(uuid4()), "occurred_at": utc_now(), "action": "m14.control_checked", **changes})
    ledger.atomic(lambda state: state.audit_events.append(row))
    return row.id


def internal_asset(client, actor=LEAD):
    return client.post("/internal/platform/world/assets", headers=auth(actor),
                       json={"label": "合成稽核證據", "classification": "internal"}).json()["asset_id"]


def source_event(client):
    exception = post(client, "/control-exceptions", {
        "control_code": "SYNTHETIC-AUDIT-CONTROL", "description": "上游原始稽核紀錄",
        "severity": "medium", "evidence_asset_ids": [internal_asset(client)],
        "remediation_owner_id": identity(client, OWNER), "due_at": (utc_now() + timedelta(days=4)).isoformat(),
    })
    assert exception.status_code == 201, exception.text
    aggregate = exception.json()
    rows = get(client, "/events", limit=200).json()["items"]
    source = next(row for row in rows if row["aggregate_id"] == aggregate["id"] and row["outcome"] == "success")
    return source


PLAN_DETAILS = {"legal_entity": "合成法人", "sampling_method": "依核定排序抽樣",
                "resources": "合成查核組", "schedule": "按計畫分期執行", "exclusion_reason": "無排除項目"}


def plan_body(client, source, *, kind="project", actor=REVIEWER):
    day = utc_now().date()
    return {
        "kind": kind, "title": "合成財務抽查", "objective": "抽查財務控制異常",
        "period_start": (day - timedelta(days=2)).isoformat(), "period_end": (day + timedelta(days=2)).isoformat(),
        "scopes": [{"aggregate_type": source["aggregate_type"], "aggregate_id": source["aggregate_id"]}],
        **PLAN_DETAILS, "reviewer_id": identity(client, actor),
    }


def approve_plan(client, scope, actor, schemas):
    plan = checked(post(client, "/plans", scope, actor), 201, schemas, "AuditPlanDetail")
    path = f"/plans/{plan['id']}"
    approved = checked(post(client, path + "/approval", {"note": "核定合成唯讀查核範圍"}, REVIEWER, version=plan["version"]),
                       200, schemas, "AuditPlanDetail")
    return path, approved


@pytest.mark.parametrize("outcome", ["success", "failed"])
def test_plan_sample_to_report_and_independent_recheck(platform, schemas, outcome):
    from tests.modules.audit.test_ux5_population_lock import synthetic_control_population

    client, runtime = platform
    source = source_event(client)
    draft = plan_body(client, source, kind="annual")
    assert not get(client, "/workspace").json()["plans"]
    key = str(uuid4())
    plan = checked(post(client, "/plans", draft, key=key), 201, schemas, "AuditPlanDetail")
    path = f"/plans/{plan['id']}"
    assert post(client, "/plans", draft, key=key).headers["Idempotency-Replayed"] == "true"
    assert plan["policy_status"] == "TBD" and plan["state"] == "draft"
    denied(get(client, path + "/source-events"), 409, "AUDIT_SCOPE_APPROVAL_REQUIRED")
    denied(post(client, path + "/approval", {"note": "自行核定"}, version=1), 403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED")
    with synthetic_control_population(client, draft, source, selected_outcome=outcome) as chosen:
        assert chosen["outcome"] == outcome
        approved = checked(post(client, path + "/approval", {"note": "核定財會主體及期間"}, REVIEWER, version=1),
                           200, schemas, "AuditPlanDetail")
        assert approved["approval"]["scope_sha256"] == plan["scope_sha256"]
        scoped = checked(get(client, path + "/source-events", limit=1), 200, schemas, "AuditScopedSourceList")
        assert [row["id"] for row in scoped["items"]] == [source["id"]]
        assert scoped["next_cursor"] == source["id"]
        population = checked(get(client, path + "/source-events"), 200, schemas, "AuditScopedSourceList")
        assert [row["outcome"] for row in population["items"]] == ["success", "failed"]
        assert population["next_cursor"] is None
        sample_request = {"source_event_id": chosen["id"], "selection_reason": "合成事件選樣", "collection_minutes": 32}
        denied(post(client, path + "/samples", sample_request), 428, "AUDIT_IF_MATCH_REQUIRED")
        stale = post(client, path + "/samples", sample_request, version=1)
        denied(stale, 412, "STALE_AGGREGATE_VERSION")
        sampled = checked(post(client, path + "/samples", sample_request, version=2), 201, schemas, "AuditPlanDetail")
        sample = sampled["samples"][0]
        snapshot = checked(get(client, path + f"/samples/{sample['id']}/evidence", REVIEWER), 200, schemas, "AuditSourceSnapshot")
        assert snapshot["source_sha256"] == sample["source_sha256"]
        for field in ("id", "outcome", "aggregate_id", "correlation_id", "evidence_asset_ids", "before_sha256", "after_sha256"):
            assert snapshot[field] == chosen[field]
        denied(post(client, path + "/samples", sample_request, version=3), 409, "AUDIT_SAMPLE_EXISTS")
        packed = checked(post(client, path + "/evidence-pack", {"note": "證據已可供核准內稽查閱"}, version=3),
                         200, schemas, "AuditPlanDetail")
    assert packed["evidence_pack"]["collection_minutes"] == 32 and packed["evidence_pack"]["elapsed_seconds"] >= 0
    denied(post(client, path + "/reports", {"note": "尚無底稿"}, version=4), 409, "AUDIT_REPORT_NOT_READY")
    denied(post(client, path + "/samples", sample_request, version=4), 409, "AUDIT_STATE_CONFLICT")
    paper = {"title": "合成底稿", "procedure": "核對控制紀錄", "conclusion": "發現待補佐證", "sample_ids": [sample["id"]]}
    documented = checked(post(client, path + "/workpapers", paper, version=4), 201, schemas, "AuditPlanDetail")
    workpaper = documented["workpapers"][0]
    finding = {
        "title": "需補核決佐證", "description": "請提供合成改善紀錄", "severity": "high",
        "due_on": (utc_now().date() + timedelta(days=10)).isoformat(), "workpaper_id": workpaper["id"],
        "responsible_unit": "finance", "owner_id": identity(client, OWNER),
    }
    denied(post(client, path + "/findings", {**finding, "responsible_unit": "customer_service"}, version=5),
           422, "AUDIT_REMEDIATION_ASSIGNMENT_INVALID")
    with_finding = checked(post(client, path + "/findings", finding, version=5), 201, schemas, "AuditPlanDetail")
    finding_id = with_finding["findings"][0]["id"]
    finding_path = f"{path}/findings/{finding_id}"
    assignment = checked(get(client, "/workspace", OWNER), 200, schemas, "AuditWorkspace")
    assert assignment["plans"] == [] and assignment["reviewers"] == [] and assignment["owners"] == []
    assert assignment["assignments"][0]["description"] == finding["description"]
    assert "workpaper_id" not in assignment["assignments"][0]
    assert source["id"] not in json.dumps(assignment)
    assert chosen["id"] not in json.dumps(assignment)
    assert get(client, "/workspace", OTHER_OWNER).json()["assignments"] == []
    denied(get(client, path, OWNER), 403, "AUTHORIZATION_DENIED")
    edit = {"summary": "合成改善說明", "evidence_text": "已補上文件"}
    denied(post(client, finding_path + "/remediation", edit, OTHER_OWNER, version=6), 404, "AUDIT_FINDING_NOT_FOUND")
    remediated = checked(post(client, finding_path + "/remediation", edit, OWNER, version=6), 200, schemas, "AuditFindingReceipt")
    submitted = remediated["finding"]["submissions"][0]
    review = {"decision": "return", "unmet_conditions": ["未提供核決證據"], "submission_sha256": submitted["sha256"], "note": "請補獨立核決證據"}
    denied(post(client, finding_path + "/review", review, OWNER, version=7), 403, "AUTHORIZATION_DENIED")
    denied(post(client, finding_path + "/review", review, LEAD, version=7), 403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED")
    returned = checked(post(client, finding_path + "/review", review, REVIEWER, version=7), 200, schemas, "AuditPlanDetail")
    assert returned["findings"][0]["state"] == "returned"
    key = str(uuid4())
    corrected_body = {**edit, **operating_proof(), "evidence_text": "補上異人核決", "evidence_asset_ids": [internal_asset(client, OWNER)]}
    corrected = checked(post(client, finding_path + "/remediation", corrected_body, OWNER, version=8, key=key),
                        200, schemas, "AuditFindingReceipt")
    assert post(client, finding_path + "/remediation", corrected_body, OWNER, version=8, key=key).headers["Idempotency-Replayed"] == "true"
    denied(post(client, finding_path + "/review", {**review, "decision": "close"}, REVIEWER, version=9),
           409, "AUDIT_REMEDIATION_HASH_MISMATCH")
    review.pop("unmet_conditions")
    review["recheck_sample_ids"] = [fresh_event(client, path)]
    review["submission_sha256"] = corrected["finding"]["submissions"][-1]["sha256"]
    closed = checked(post(client, finding_path + "/review", {**review, "decision": "close", "note": "已獨立查核"}, REVIEWER, version=9),
                     200, schemas, "AuditPlanDetail")
    assert len(closed["findings"][0]["reviews"]) == 2
    issued = checked(post(client, path + "/reports", {"note": "董事會合成查核結果"}, version=10),
                     201, schemas, "AuditPlanDetail")
    report = issued["report"]
    assert report["collection_minutes"] == 32 and report["scope_sha256"] == plan["scope_sha256"]
    assert report["sample_ids"] == [sample["id"]] and report["finding_ids"] == [finding_id]
    assert report["workpaper_ids"] == [workpaper["id"]]
    assert get(client, path, REVIEWER).json()["report"] == report
    with synthetic_control_population(client, draft, source, selected_outcome=outcome) as restored:
        assert restored == chosen
        reread = checked(get(client, path + f"/samples/{sample['id']}/evidence"), 200, schemas, "AuditSourceSnapshot")
        assert reread == snapshot
    denied(post(client, path + "/workpapers", paper, version=11), 409, "AUDIT_STATE_CONFLICT")
    events = [row for row in runtime.store.outbox() if row.aggregate_type == "audit_plan"]
    audits = [row for row in runtime.store.audits() if row.resource_type == "audit_plan" and row.outcome == "success"]
    assert len(events) == len(audits) == 11 and [ev.sequence_no for ev in events] == list(range(1, 12))
    assert "補上異人核決" not in str([row.payload for row in events])


def test_source_within_exact_scope_period_and_no_aml_bypass(platform, schemas):
    client, _ = platform
    source = source_event(client)
    outside = source_event(client)
    path, _ = approve_plan(client, plan_body(client, source), LEAD, schemas)
    assert [row["id"] for row in get(client, path + "/source-events", limit=1).json()["items"]] == [source["id"]]
    update = post(client, f"/control-exceptions/{source['aggregate_id']}/actions", {
        "action": "add_remediation_evidence", "reason_code": "new_synthetic_evidence",
        "evidence_asset_ids": [internal_asset(client, OWNER)],
    }, OWNER, version=1)
    assert update.status_code == 200, update.text
    after_approval = next(row for row in get(client, "/events", limit=200).json()["items"]
                          if row["aggregate_id"] == source["aggregate_id"] and row["action"] == "m14.act_on_control_exception")
    denied(post(client, path + "/samples", {
        "source_event_id": after_approval["id"], "selection_reason": "核定後才新增", "collection_minutes": 5,
    }, version=2), 404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE")
    assert [row["id"] for row in get(client, path + "/source-events").json()["items"]] == [source["id"]]
    denied(post(client, path + "/samples", {"source_event_id": outside["id"], "selection_reason": "越界", "collection_minutes": 5},
                version=2), 404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE")
    out_of_period = {**plan_body(client, source), "period_end": utc_now().date().isoformat()}
    past_path, _ = approve_plan(client, out_of_period, LEAD, schemas)
    assert get(client, past_path + "/source-events").json() == {"items": [], "next_cursor": None}
    actor = "dual-auditor"
    export = post(client, "/evidence-exports", {
        "scope": "customer", "subject_id": str(uuid4()), "purpose": "internal_audit",
        "include_restricted_aml": True, "approval_record_id": internal_asset(client, actor),
        "expires_at": (utc_now() + timedelta(days=1)).isoformat(),
    }, actor)
    assert export.status_code == 202, export.text
    export_id = export.json()["id"]
    assert get(client, f"/evidence-exports/{export_id}", actor).status_code == 200
    raw = get(client, "/events", actor, limit=200).json()["items"]
    internal = next(row for row in raw if row["aggregate_id"] == export_id and row["classification"] == "internal")
    restricted = next(row for row in raw if row["aggregate_id"] == export_id and row["classification"] == "aml_restricted")
    secured_path, _ = approve_plan(client, plan_body(client, internal), actor, schemas)
    results = checked(get(client, secured_path + "/source-events", actor, limit=1), 200, schemas, "AuditScopedSourceList")
    assert results["next_cursor"] is None
    assert restricted["id"] not in json.dumps(results)
    denied(post(client, secured_path + "/samples", {"source_event_id": restricted["id"], "selection_reason": "越過分級", "collection_minutes": 8},
                actor, version=2), 404, "AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE")


def test_audit_isolation_and_readiness(platform, schemas):
    client, _ = platform
    assert client.get("/health/ready").json()["loaded_modules"] == 14
    assert client.get(PREFIX + "/workspace").status_code == 401
    denied(get(client, "/workspace", "member-a"), 403, "AUTHORIZATION_DENIED")
    denied(get(client, "/workspace", "audit-service"), 403, "AUDIT_STAFF_REQUIRED")
    source = source_event(client)
    path, _ = approve_plan(client, plan_body(client, source), LEAD, schemas)
    denied(get(client, path, "outside-tenant"), 404, "AUDIT_PLAN_NOT_FOUND")
    denied(get(client, path + "/source-events", "platform-admin"), 404, "AUDIT_PLAN_NOT_FOUND")
    denied(get(client, path + "/source-events", "outside-tenant"), 404, "AUDIT_PLAN_NOT_FOUND")
    assert get(client, "/workspace", "outside-tenant").json()["plans"] == []
    assert get(client, "/workspace", "platform-admin").json()["plans"] == []
    denied(post(client, "/plans", plan_body(client, source, actor=LEAD)), 422, "AUDIT_REVIEWER_INVALID")
    denied(post(client, "/plans", {**plan_body(client, source), "tenant_id": str(uuid4())}), 422, "AUDIT_INVALID_REQUEST")


def test_audit_without_synthetic_provider_is_unavailable():
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test", synthetic_providers=False), authenticator=ExtendedSyntheticAuth(),
    )
    with TestClient(create_app(runtime)) as client:
        denied(get(client, "/workspace"), 503, "AUDIT_PROVIDER_UNAVAILABLE")


def test_audit_uat_mapping_and_admin_entry():
    screens = json.loads((ROOT / "apps/admin/src/registry.json").read_text())
    assert any(row["id"] == "UI-32" and row["path"] == "/audit/evidence" for row in screens)
    if (ROOT / "apps/admin/dist/index.html").exists():
        with TestClient(create_app()) as client:
            html = client.get("/admin/")
            assert html.status_code == 200
            script = html.text.split('src="', 1)[1].split('"', 1)[0]
            assert "年度／專案稽核" in client.get(script).text
    ops = json.loads((ROOT / "api/operation-catalog.json").read_text())
    expected = {row["operation_id"] for row in ops if row["path"] == "/audit/workspace" or row["path"].startswith("/audit/plans")}
    cases = json.loads((ROOT / "qa/test-catalog.json").read_text())["tests"]
    assert expected == {op for row in cases if row["id"].startswith("UAT-UX4-AUDIT-") for op in row["operation_ids"]}
