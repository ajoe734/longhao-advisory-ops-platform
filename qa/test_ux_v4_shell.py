"""UX4-SHELL through the composed ASGI app and the module-owned HTTP ACLs."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tomllib
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID
from longhao_platform.synthetic_seed import seed_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from longhao_platform.work_items import WorkItem, WorkItemSource
from modules.aml_cft.domain import AmlCaseFile
from modules.legendflow_delivery.ports import SendOutcome


ROOT = Path(__file__).resolve().parents[1]
WORKLIST = "/api/v1/work-items"
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
REQUIRED_FIELDS = {"source", "subject", "reason", "assignee", "due_at", "next_step", "open_path"}


def auth(persona: str) -> dict[str, str]:
    return {"Authorization": PERSONAS_BY_KEY[persona].authorization}


def read(client, persona, path=WORKLIST):
    response = client.get(path, headers=auth(persona))
    assert response.status_code == 200, response.text
    return response.json()


def seed_company_pool(runtime, tenant_id, customer_id):
    world = existing_world(runtime)
    service = world.service("M10", "service")
    world.modules["M10"].repository.atomic(lambda state: service.record_ownership_pool_entered(
        state, str(tenant_id), str(customer_id), "employee_departure", NOW,
    ))


def seed_aml(runtime, tenant_id):
    tenant = str(tenant_id)
    case_id, customer, application, screening, evidence = (str(uuid4()) for _ in range(5))
    case = AmlCaseFile(
        id=case_id, tenant_id=tenant, customer_id=customer, application_id=application,
        screening_ids=[screening], restricted_evidence_ids=[evidence], restricted_notes=["synthetic private note"],
        version=1, created_at=NOW, updated_at=NOW, opened_at=NOW, next_review_due_at=NOW + timedelta(days=1),
    )
    existing_world(runtime).modules["M04"].repository.atomic(lambda state: state.cases.__setitem__((tenant, case_id), case))
    return case


@pytest.fixture(scope="module")
def seeded_workbench():
    runtime = PlatformRuntime.bootstrap()
    app = create_app(runtime)
    # Exercise the existing onboarding/publish journey to create real module
    # records. Only the synthetic delivery provider returns an unknown result.
    channel = existing_world(runtime).service("M09", "channel_send")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(channel, "send", lambda *_: SendOutcome("timeout"))
        summary = seed_app(app, runtime)
    assert summary["failures"] == []
    return TestClient(app), summary


def test_normal_worklist_matches_crm_research_service_and_finance_sources(seeded_workbench):
    client, summary = seeded_workbench
    cases = [
        ("sales", "/api/v1/crm/worklists", "crm", "業務機會與績效"),
        ("analyst", "/api/v1/research-candidates", "research", "研究與決策"),
        ("service-agent", "/api/v1/service-cases", "support", "服務與客服"),
        ("finance-operator", "/api/v1/finance/reconciliation-items", "finance-reconciliation", "財會與獎金"),
    ]
    for actor, path, prefix, workspace in cases:
        source_rows = read(client, actor, path)["items"]
        worklist = read(client, actor)
        matches = [row for row in worklist["items"] if row["workspace"] == workspace]
        assert source_rows and matches
        assert {row["work_item_id"] for row in matches} <= {f"{prefix}:{row['id']}" for row in source_rows}
        assert all(REQUIRED_FIELDS <= row.keys() and "tenant_id" not in row and "allowed_roles" not in row for row in matches)

    candidates = read(client, "analyst")["items"]
    candidate_id = summary["research"][0]["candidate_id"]
    candidate = next(row for row in candidates if row["work_item_id"] == f"research:{candidate_id}")
    assert candidate["open_path"] == f"/research/candidates/{candidate_id}"
    assert read(client, "analyst", f"/api/v1/research-candidates/{candidate_id}")["id"] == candidate_id
    worklist = read(client, "sales-supervisor")
    assert worklist["team_summary"]["open_count"] == sum(row["status"] != "completed" for row in worklist["items"])
    assert worklist["team_summary"]["unknown_external_count"] == 0
    assert "team_summary" not in read(client, "sales")


def test_workbench_includes_every_authorized_crm_page_once():
    runtime = PlatformRuntime.bootstrap()
    for _ in range(51):
        seed_company_pool(runtime, SYNTHETIC_TENANT_ID, uuid4())
    seed_company_pool(runtime, uuid4(), uuid4())
    client = TestClient(create_app(runtime))
    path = "/api/v1/crm/worklists"
    first_page = read(client, "sales", path)
    assert len(first_page["items"]) == 50 and first_page["next_cursor"]
    second = client.get(path, headers=auth("sales"), params={
        "cursor": first_page["next_cursor"], "as_of": first_page["as_of"],
    })
    assert second.status_code == 200, second.text
    last_page = second.json()
    assert len(last_page["items"]) == 1 and last_page["next_cursor"] is None
    aggregate = read(client, "sales")
    actual = [item["work_item_id"] for item in aggregate["items"] if item["work_item_id"].startswith("crm:")]
    expected = {f"crm:{item['id']}" for item in first_page["items"] + last_page["items"]}
    assert len(actual) == len(set(actual)) == 51
    assert set(actual) == expected


def test_unknown_delivery_retains_original_id_and_role_specific_recovery(seeded_workbench):
    client, _summary = seeded_workbench
    delivery, = [row for row in read(client, "delivery-operator", "/api/v1/deliveries")["items"] if row["state"] == "unknown"]
    item, = read(client, "delivery-operator")["items"]
    target = urlsplit(item["open_path"])
    assert target.path == "/deliveries" and parse_qs(target.query) == {"delivery": [delivery["id"]]}
    assert item["work_item_id"] == f"delivery:{delivery['id']}"
    assert item["status"] == "unknown_external_result"
    assert item["safe_recovery"] == "查詢原交付"
    assert item["correlation_reference"] == (delivery["provider_message_ref"] or delivery["id"])
    assert client.get("/api/v1/deliveries", headers=auth("sales")).status_code == 403
    support_item = next(row for row in read(client, "service-agent")["items"] if row["work_item_id"] == item["work_item_id"])
    assert support_item["safe_recovery"] == "轉交有權限的交付人員查詢原筆"
    assert all(row["work_item_id"] != item["work_item_id"] for row in read(client, "sales")["items"])


def test_real_m04_acl_and_two_authenticated_tenants_are_respected():
    other = uuid4()
    alternate_sales = replace(PERSONAS_BY_KEY["sales"].principal(), tenant_id=other, actor_id=uuid4())
    alternate_aml = replace(PERSONAS_BY_KEY["aml-officer"].principal(), tenant_id=other, actor_id=uuid4())
    pure_admin = replace(PERSONAS_BY_KEY["platform-admin"].principal(), roles=frozenset({"platform_admin"}))
    disabled = replace(PERSONAS_BY_KEY["sales"].principal(), enabled=False)

    class TwoTenantAuthenticator(SyntheticAuthenticator):
        _principals = {**SyntheticAuthenticator._principals,
                       "Bearer synthetic-other-sales": alternate_sales, "Bearer synthetic-other-aml": alternate_aml,
                       "Bearer synthetic-pure-admin": pure_admin, "Bearer synthetic-disabled": disabled}

    runtime = PlatformRuntime.bootstrap(authenticator=TwoTenantAuthenticator())
    company_a, company_b = uuid4(), uuid4()
    seed_company_pool(runtime, SYNTHETIC_TENANT_ID, company_a)
    seed_company_pool(runtime, other, company_b)
    aml_a = seed_aml(runtime, SYNTHETIC_TENANT_ID)
    aml_b = seed_aml(runtime, other)
    client = TestClient(create_app(runtime))

    for headers, own, foreign in [
        (auth("sales"), company_a, company_b),
        ({"Authorization": "Bearer synthetic-other-sales"}, company_b, company_a),
    ]:
        origin = client.get("/api/v1/crm/worklists", headers=headers)
        shared = client.get(WORKLIST, headers=headers)
        assert origin.status_code == shared.status_code == 200
        item, = shared.json()["items"]
        module_row, = origin.json()["items"]
        assert module_row["customer_id"] == str(own)
        assert str(foreign) not in shared.text and item["subject"] == f"客戶：{own}"
        assert item["open_path"] == "/ownership/pool"

    for headers, own, foreign in [
        (auth("aml-officer"), aml_a, aml_b),
        ({"Authorization": "Bearer synthetic-other-aml"}, aml_b, aml_a),
    ]:
        source = client.get("/api/v1/aml/cases", headers=headers)
        shared = client.get(WORKLIST, headers=headers)
        assert source.status_code == shared.status_code == 200
        original, = source.json()["items"]
        item, = shared.json()["items"]
        assert original["id"] == own.id
        assert item["open_path"] == f"/aml/cases/{own.id}" and item["due_at"] == original["next_review_due_at"]
        assert own.restricted_evidence_ids[0] not in shared.text and own.customer_id not in shared.text
        assert foreign.id not in shared.text and "team_summary" not in shared.json()
        assert client.get(f"/api/v1/aml/cases/{foreign.id}", headers=headers).status_code == 404

    pure_headers = {"Authorization": "Bearer synthetic-pure-admin"}
    assert client.get("/api/v1/aml/cases", headers=pure_headers).status_code == 403
    assert client.get(WORKLIST, headers=pure_headers).json()["items"] == []
    # The built-in demo admin also holds internal_auditor; without a grant M04
    # returns no cases, and the aggregate must not turn that into blanket access.
    admin = read(client, "platform-admin")
    assert admin["items"] == [] and aml_a.id not in str(admin) and aml_b.id not in str(admin)
    assert client.get(WORKLIST, headers={**auth("sales"), "X-Tenant-Id": str(other)}).status_code == 400
    assert client.get(WORKLIST, headers={"Authorization": "Bearer synthetic-disabled"}).status_code == 403


def test_normal_empty_response_and_unauthorized_staff_boundary():
    runtime = PlatformRuntime.bootstrap()
    no_modules = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=False), discover_modules=False)
    for active in (runtime, no_modules):
        client = TestClient(create_app(active))
        assert read(client, "contract-operator") == {"items": []}
        assert client.get(WORKLIST).status_code == 401
        for persona in ("member-a", "worker"):
            denied = client.get(WORKLIST, headers=auth(persona))
            assert denied.status_code == 403
            assert denied.json()["code"] == "WORKSPACE_ACCESS_DENIED"
            assert "items" not in denied.json()
    assert no_modules.work_item_sources == []
    assert {source.name for source in runtime.work_item_sources} == {
        "aml", "research_candidates", "deliveries", "crm", "service_cases", "finance_reconciliation",
        "people-signing",
        "legendflow_registrations",
        "portfolio_matching",
    }


@pytest.mark.parametrize("first_result, expected_code", [
    ("error", "WORK_ITEM_SOURCE_UNAVAILABLE"),
    ("exception", "WORK_ITEM_SOURCE_UNAVAILABLE"),
    ("invalid", "WORK_ITEM_SOURCE_INVALID"),
])
def test_registered_http_source_failure_has_receipt_and_reloads_successfully(first_result, expected_code):
    runtime = PlatformRuntime.bootstrap(discover_modules=False)
    router = APIRouter()
    tenant = str(SYNTHETIC_TENANT_ID)
    row_id = str(uuid4())
    calls = []

    @router.get("/synthetic-work-source")
    def query(request: Request):
        principal = runtime.authenticator.authenticate(request)
        if principal.roles.isdisjoint({"sales", "sales_supervisor"}):
            raise PlatformError(403, "SOURCE_DENIED")
        calls.append((principal.actor_id, principal.tenant_id))
        if len(calls) == 1:
            if first_result == "exception":
                raise RuntimeError("synthetic provider diagnostics")
            if first_result == "error":
                return JSONResponse(status_code=503, content={"detail": "synthetic provider diagnostics"})
            return {"items": None}
        return {"items": [{"tenant_id": tenant}, {"tenant_id": str(uuid4())}]}

    def project(body):
        return [WorkItem(
            tenant_id=row["tenant_id"], work_item_id=row_id, workspace="業務機會與績效", work_type="合成轉派",
            title="合成待辦", source="合成模組", subject="合成案件", reason="已授權",
            assignee="合成業務", due_at=None, priority="normal", status="in_progress",
            next_step="開啟工作", open_path="/crm/worklists",
        ) for row in body["items"]]

    runtime.include_router(router)
    source = WorkItemSource("synthetic-work", "/api/v1/synthetic-work-source", project)
    runtime.register_work_item_source(source)
    with pytest.raises(ValueError, match="duplicate"):
        runtime.register_work_item_source(source)
    client = TestClient(create_app(runtime))
    failure = client.get(WORKLIST, headers=auth("sales"))
    assert failure.status_code == 503
    assert failure.headers["content-type"].startswith("application/problem+json")
    assert failure.json()["code"] == expected_code and failure.json()["retryable"]
    assert failure.headers["X-Correlation-Id"] == failure.json()["correlation_id"]
    assert "items" not in failure.json() and "synthetic provider diagnostics" not in failure.text

    success, = read(client, "sales")["items"]
    actor_id = PERSONAS_BY_KEY["sales"].id
    assert success["work_item_id"] == row_id
    assert calls == [(actor_id, SYNTHETIC_TENANT_ID)] * 2
    assert read(client, "analyst") == {"items": []}


def test_registered_missing_source_is_an_error_and_api_runtime_pins_transport():
    runtime = PlatformRuntime.bootstrap(discover_modules=False)
    runtime.register_work_item_source(WorkItemSource("missing", "/api/v1/not-registered", lambda _: ()))
    response = TestClient(create_app(runtime)).get(WORKLIST, headers=auth("sales"))
    assert response.status_code == 503 and response.json()["code"] == "WORK_ITEM_SOURCE_UNAVAILABLE"
    project = tomllib.loads((ROOT / "apps/api/pyproject.toml").read_text())
    assert "httpx==0.28.1" in project["project"]["dependencies"]
