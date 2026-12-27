"""UC-14 command headers through the in-process M13 HTTP adapter."""
from dataclasses import replace
import json
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from starlette.datastructures import Headers

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from modules.service_cases.domain import wire_time
from modules.service_cases.http import M13Controller, ROUTES, create_fastapi_router
from tests.modules.service_cases.conftest import (
    AGENT, CONTEXT_EVIDENCE, CUSTOMER_ID_TWO, INTERACTION_CONTENT_ASSET, NOW, OTHER_TENANT,
    RECEIPT_EVIDENCE, TENANT, WEBHOOK_PROVIDER, WEBHOOK_RECEIPT_PATH, WEBHOOK_SECRET,
    case_body, create_case, customer_context, draft_body, log_outbound_notice, webhook_signature,
)
from tests.modules.service_cases.test_ux5_closure_evidence import _resolve_body, _send_response, _worker_send
from tests.modules.service_cases.test_ux5_json_request_contract import assert_problem


CASES = "/api/v1/service-cases"
KEY = "header-key-A"
OTHER = "header-key-B"
DUPLICATE = [("Idempotency-Key", KEY), ("IDEMPOTENCY-KEY", OTHER)]


def client_for(m13, principal):
    app = FastAPI()
    app.include_router(create_fastapi_router(m13["service"], lambda request: principal), prefix="/api/v1")
    return TestClient(app, headers={"X-Correlation-Id": str(uuid4())})


def assert_bad_key(response):
    assert response.status_code == 422
    problem = assert_problem(response, 422, "validation_failed")
    assert [error["field"] for error in problem["field_errors"]] == ["Idempotency-Key"]
    assert KEY not in response.text and OTHER not in response.text


def assert_unchanged(m13, before):
    after = m13["repository"].snapshot()
    assert after.idempotency == before.idempotency
    assert after.response_receipts == before.response_receipts
    assert after.audit_events == before.audit_events
    assert after.outbox == before.outbox
    assert after == before


@pytest.mark.parametrize("keys", [
    (KEY, KEY), (KEY, OTHER), (OTHER, KEY), (KEY, ""), ("", KEY), (KEY, OTHER, KEY),
    (), ("",), ("x" * 7,), ("x" * 129,), ("bad key name",), (f"{KEY},{OTHER}",),
])
def test_create_requires_exactly_one_valid_key(m13, agent, keys):
    before = m13["repository"].snapshot()
    headers = [("Idempotency-Key", key) for key in keys]
    with client_for(m13, agent) as client:
        response = client.post(CASES, json=case_body(), headers=headers)
    assert response.request.headers.get_list("idempotency-key") == list(keys)
    assert_bad_key(response)
    assert_unchanged(m13, before)


@pytest.mark.parametrize("headers", [
    {"Idempotency-Key": KEY, "IDEMPOTENCY-KEY": OTHER},
    Headers(raw=[(b"idempotency-key", KEY.encode()), (b"Idempotency-Key", OTHER.encode())]),
])
def test_controller_counts_case_variants_before_normalizing(m13, agent, headers):
    before = m13["repository"].snapshot()
    result = M13Controller(m13["service"]).handle(
        "create_service_case", agent, body=case_body(), headers=headers,
    )
    assert result.status == 422 and result.body["code"] == "validation_failed"
    assert result.body["field_errors"][0]["field"] == "Idempotency-Key"
    assert_unchanged(m13, before)


@pytest.mark.parametrize("first,second", [(KEY, KEY), (KEY, OTHER), (OTHER, KEY)])
def test_duplicate_cannot_create_or_replay_an_existing_receipt(m13, agent, first, second):
    with client_for(m13, agent) as client:
        created = client.post(CASES, json=case_body(), headers={"Idempotency-Key": KEY})
        assert created.status_code == 201 and created.headers["Idempotency-Replayed"] == "false"
        before = m13["repository"].snapshot()
        assert len(before.cases) == len(before.idempotency) == len(before.audit_events) == len(before.outbox) == 1
        headers = [("idempotency-key", first), ("IdEmPoTeNcY-KeY", second)]
        for body in (case_body(), case_body(subject="changed")):
            assert_bad_key(client.post(CASES, json=body, headers=headers))
            assert_unchanged(m13, before)
        replay = client.post(CASES, json=case_body(), headers={"IDEMPOTENCY-KEY": KEY})
        assert replay.status_code == 201 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == created.json() and replay.headers["ETag"] == created.headers["ETag"] == '"1"'
        assert_unchanged(m13, before)


def test_platform_authentication_and_role_precede_key_error():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    repository = existing_world(runtime).modules["M13"].repository
    before = repository.snapshot()
    with TestClient(create_app(runtime)) as client:
        for persona, status, code in [
            (None, 401, "AUTHENTICATION_REQUIRED"),
            ("service-supervisor", 403, "forbidden"),
            ("service-agent", 422, "validation_failed"),
        ]:
            auth = [("Authorization", PERSONAS_BY_KEY[persona].authorization)] if persona else []
            response = client.post(CASES, json=case_body(), headers=auth + DUPLICATE)
            assert response.status_code == status and response.json()["code"] == code
            after = repository.snapshot()
            if status == 403:
                event = after.audit_events[-1]
                assert event.action == "m13.create_service_case"
                assert event.actor_id == str(PERSONAS_BY_KEY[persona].id)
                assert event.aggregate_type == "service_case" and event.aggregate_id is None
                assert event.result == "rejected" and event.reason_code == "forbidden"
                assert after == replace(before, audit_events=[*before.audit_events, event])
                before = after
            else:
                assert after == before


def test_platform_accepts_original_asgi_casing_without_losing_key_fields():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    app = create_app(runtime)
    repository = existing_world(runtime).modules["M13"].repository

    async def preserve_case(scope, receive, send):
        # TestClient lowercases ASGI names. Restore only the casing on the wire.
        if scope["type"] == "http":
            keys = iter((b"Idempotency-Key", b"iDeMpOtEnCy-KeY"))
            names = {b"authorization": b"Authorization", b"x-tenant-id": b"X-Tenant-Id"}
            scope = dict(scope, headers=[
                (next(keys) if name == b"idempotency-key" else names.get(name, name), value)
                for name, value in scope["headers"]
            ])
        await app(scope, receive, send)

    auth = [("Authorization", PERSONAS_BY_KEY["service-agent"].authorization)]
    single = [("Idempotency-Key", KEY)]
    before = repository.snapshot()
    with TestClient(preserve_case) as client:
        for headers, status, code in [
            (DUPLICATE, 401, "AUTHENTICATION_REQUIRED"),
            (auth + DUPLICATE + [("X-Tenant-Id", OTHER_TENANT)], 400, "UNTRUSTED_TENANT_HEADER"),
            (auth + DUPLICATE, 422, "validation_failed"),
        ]:
            response = client.post(CASES, json=case_body(), headers=headers)
            assert response.status_code == status and response.json()["code"] == code
            assert repository.snapshot() == before
        first = client.post(CASES, json=case_body(), headers=auth + single)
        assert first.status_code == 201 and first.headers["Idempotency-Replayed"] == "false"
        committed = repository.snapshot()
        duplicate = client.post(CASES, json=case_body(), headers=auth + single + single)
        assert duplicate.status_code == 422 and duplicate.json()["field_errors"][0]["field"] == "Idempotency-Key"
        assert repository.snapshot() == committed
    with TestClient(app) as client:
        replay = client.post(CASES, json=case_body(), headers=auth + single)
        assert replay.status_code == 201 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == first.json() and repository.snapshot() == committed


@pytest.mark.parametrize("key", ["Aa._:-09", "X" * 128])
def test_single_mixed_case_header_preserves_key_and_get_ignores_duplicates(m13, agent, key):
    with client_for(m13, agent) as client:
        created = client.post(CASES, json=case_body(), headers={"iDeMpOtEnCy-KeY": key})
        assert created.status_code == 201 and created.headers["Idempotency-Replayed"] == "false"
        before = m13["repository"].snapshot()
        assert list(before.idempotency) == [(TENANT, AGENT, "create_service_case", key)]
        read = client.get(f"{CASES}/{created.json()['id']}", headers=DUPLICATE)
        assert read.status_code == 200 and read.json()["id"] == created.json()["id"]
        assert "Idempotency-Replayed" not in read.headers
        assert read.headers["Cache-Control"] == "private, no-store"


def test_versioned_routes_reject_duplicates_before_transaction(m13, agent, agent_two, supervisor):
    case = create_case(m13["service"], agent, "header-versioned").data
    dispatch = _send_response(m13, agent, agent_two, case, "header-versioned")
    before = m13["repository"].snapshot()
    approval = before.response_approvals[TENANT, dispatch["approval_id"]]
    reviewed = {
        "draft_content_sha256": approval.draft_content_sha256, "approval_mode": approval.approval_mode,
        "template_version": approval.template_version, "publication_reference_ids": [],
        "valid_until": wire_time(approval.valid_until),
    }
    commands = {
        "record_service_fulfillment": (agent, {
            "occurred_at": wire_time(NOW), "minutes_spent": 10, "outcome": "request_addressed",
            "outcome_summary": "合成服務紀錄",
        }),
        "add_case_interaction": (agent, {
            "channel": "web", "direction": "inbound", "occurred_at": wire_time(NOW),
            "content_asset_id": INTERACTION_CONTENT_ASSET, "summary": "合成互動",
        }),
        "assign_service_case": (supervisor, {"assignee_id": AGENT, "reason_code": "assign"}),
        "escalate_service_case": (agent, {
            "target_queue": "service_supervisor", "reason_code": "follow_up", "due_at": wire_time(NOW),
            "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
        }),
        "draft_service_response": (agent, draft_body()),
        "approve_service_response_draft": (agent_two, {
            **reviewed, "decision": "approve", "policy_version": approval.policy_version, "reason_code": "ok",
        }),
        "send_service_response": (agent, {
            **reviewed, "draft_id": approval.draft_id, "approval_id": approval.id,
            "channel_binding_id": dispatch["channel_binding_id"], "channel": dispatch["channel"],
        }),
        "resolve_service_case": (agent, _resolve_body()),
        "reopen_service_case": (agent, {"reason_code": "same_problem_recurred"}),
        "update_annual_review": (agent, {"action": "scheduled", "appointment_at": wire_time(NOW)}),
        "save_case_progress": (agent, {"note": "合成事實", "next_step": "合成下一步"}),
        "return_service_case": (supervisor, {"reason_code": "missing_evidence", "note": "合成缺漏"}),
        "link_original_case": (agent, {"original_case_id": str(uuid4()), "reason_code": "same_problem"}),
        "request_case_research": (agent, {"question": "合成問題", "scope": "合成範圍"}),
        "correct_fulfillment_time": (agent, {"minutes_spent": 5, "reason": "合成理由"}),
        "create_service_activity": (agent, {
            "title": "合成活動", "scheduled_at": wire_time(NOW), "publication_id": str(uuid4()),
            "budget": {"amount": "1", "currency": "TWD"}, "participants": [{"customer_id": str(uuid4()), "contract_id": str(uuid4())}],
        }),
        "record_activity_attendance": (agent, {
            "customer_id": str(uuid4()), "attendance": "absent", "follow_up": "unknown", "evidence_asset_id": str(uuid4()), "reason": "x",
        }),
        "cancel_service_activity": (agent, {"reason": "x"}),
    }
    paths = {op: path for method, path, op in ROUTES if method == "POST"}
    assert paths.keys() == commands.keys() | {"create_service_case", "receive_service_response_receipt"}
    for operation, (actor, body) in commands.items():
        path = paths[operation].format(case_id=case["id"], draft_id=approval.draft_id, fulfillment_id=uuid4(), activity_id=uuid4())
        target = before.cases[TENANT, case["id"]]
        if "{draft_id}" in paths[operation]:
            target = before.response_drafts[TENANT, approval.draft_id]
        with client_for(m13, actor) as client:
            headers = [("If-Match", f'"{target.version}"'), *DUPLICATE]
            assert_bad_key(client.post("/api/v1" + path, json=body, headers=headers))
            assert_unchanged(m13, before)


def test_reopen_preconditions_and_object_access_survive_replay(m13, agent, supervisor):
    service = m13["service"]
    case = create_case(service, agent, "header-reopen-case").data
    version = log_outbound_notice(m13, agent, case["id"], case["version"], "header-reopen")
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(), expected_version=version, idempotency_key="header-resolve",
    )
    path = f"{CASES}/{case['id']}/reopen"
    body = {"reason_code": "same_problem_recurred"}
    tag = ("If-Match", resolved.etag)
    single = [("Idempotency-Key", KEY)]

    def audited_rejection(actor, headers, status, code, payload=body):
        before = m13["repository"].snapshot()
        with client_for(m13, actor) as client:
            response = client.post(path, json=payload, headers=headers)
        problem = assert_problem(response, status, code)
        after = m13["repository"].snapshot()
        event = after.audit_events[-1]
        assert event.result == "rejected" and event.reason_code == code
        assert after == replace(before, audit_events=[*before.audit_events, event])
        return problem

    stale = audited_rejection(agent, [*single, ("If-Match", '"1"')], 412, "stale_version")
    assert stale["current_version"] == resolved.data["version"]
    with client_for(m13, agent) as client:
        success = client.post(path, json=body, headers=[*single, tag])
        assert success.status_code == 200 and success.headers["Idempotency-Replayed"] == "false"
        before = m13["repository"].snapshot()
        assert (TENANT, AGENT, "reopen_service_case", KEY) in before.idempotency
        malformed = client.post(path, json=body, headers=[*DUPLICATE, ("If-Match", 'W/"1"')])
        assert assert_problem(malformed, 422, "validation_failed")["field_errors"][0]["field"] == "If-Match"
        assert_unchanged(m13, before)
        for headers in (DUPLICATE, [*DUPLICATE, tag]):
            assert_bad_key(client.post(path, json=body, headers=headers))
            assert_unchanged(m13, before)

    # A well-formed key still requires current access and a version before replay.
    audited_rejection(replace(agent, tenant_id=OTHER_TENANT), single, 404, "resource_not_found")
    audited_rejection(customer_context(CUSTOMER_ID_TWO, AGENT), single, 404, "resource_not_found")
    audited_rejection(replace(agent, roles=supervisor.roles), single, 403, "forbidden")
    audited_rejection(agent, single, 428, "precondition_required")
    audited_rejection(agent, [*single, tag], 409, "idempotency_conflict", {**body, "note": "changed"})
    before = m13["repository"].snapshot()
    with client_for(m13, agent) as client:
        replay = client.post(path, json=body, headers=[*single, tag])
        assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == success.json() and replay.headers["ETag"] == success.headers["ETag"]
        assert_unchanged(m13, before)


def test_webhook_rejects_duplicates_without_consuming_nonce_or_changing_raw_body(m13, agent, agent_two, messaging_adapter):
    case = create_case(m13["service"], agent, "header-hook-case").data
    dispatch = _send_response(m13, agent, agent_two, case, "header-hook")
    _, attempt = _worker_send(m13, dispatch["id"])
    raw = json.dumps({
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_status": "delivered",
        "provider_message_ref": attempt.provider_request_id, "provider_occurred_at": wire_time(NOW),
        "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, indent=2).encode() + b"\n"
    timestamp, nonce = str(int(NOW.timestamp())), uuid4().hex
    signed = [
        ("Content-Type", "application/json"), ("X-Integration-Key-Id", WEBHOOK_PROVIDER),
        ("X-Webhook-Timestamp", timestamp), ("X-Webhook-Nonce", nonce),
        ("X-Webhook-Signature", webhook_signature(WEBHOOK_SECRET, timestamp, nonce, raw)),
    ]
    valid = [*signed, ("Idempotency-Key", KEY)]
    path = "/api/v1" + WEBHOOK_RECEIPT_PATH
    before = m13["repository"].snapshot()
    with client_for(m13, messaging_adapter) as client:
        for headers in (signed, signed + DUPLICATE, valid + [("Idempotency-Key", KEY)]):
            assert_bad_key(client.post(path, content=raw, headers=headers))
            assert_unchanged(m13, before)
        assert_problem(client.post(path, content=raw.rstrip(), headers=valid), 403, "webhook_signature_invalid")
        assert_unchanged(m13, before)
        accepted = client.post(path, content=raw, headers=valid)
        assert accepted.status_code == 202 and accepted.json()["status"] == "accepted"
        after = m13["repository"].snapshot()
        assert len(after.response_receipts) == len(after.webhook_nonces) == 1
        assert after.response_dispatches[TENANT, dispatch["id"]].status == "delivered"
        assert after.idempotency == before.idempotency
        assert len(after.audit_events) == len(before.audit_events) + 1
        assert len(after.outbox) == len(before.outbox) + 1
        assert_bad_key(client.post(path, content=raw, headers=signed + DUPLICATE))
        assert_unchanged(m13, after)
        assert_problem(client.post(path, content=raw, headers=valid), 409, "webhook_nonce_replayed")
        assert_unchanged(m13, after)
