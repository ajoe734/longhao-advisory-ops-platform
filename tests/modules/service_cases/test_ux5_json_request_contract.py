"""UC-14 request boundary through the M13 router, entirely in process."""
from dataclasses import replace
import json
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
import pytest
import yaml

from modules.service_cases.domain import wire_time
from modules.service_cases.http import M13Controller, ROUTES, create_fastapi_router
from modules.service_cases.service import ServiceCaseService
from tests.modules.service_cases.conftest import (
    AGENT, NOW, RECEIPT_EVIDENCE, ROOT, TENANT, WEBHOOK_PROVIDER, WEBHOOK_RECEIPT_PATH,
    WEBHOOK_SECRET, case_body, create_case, webhook_signature,
)
from tests.modules.service_cases.test_ux5_closure_evidence import _send_response, _worker_send


def client_for(service, resolve):
    app = FastAPI()
    app.include_router(create_fastapi_router(service, resolve), prefix="/api/v1")
    return TestClient(app, headers={
        "Content-Type": "application/json",
        "X-Correlation-Id": str(uuid4()),
        "Idempotency-Key": "json-request-001",
    })


def assert_problem(response, status, code):
    problem = response.json()
    assert response.status_code == problem["status"] == status
    assert response.headers["Content-Type"] == "application/problem+json"
    correlation = response.request.headers["X-Correlation-Id"]
    assert response.headers["X-Correlation-Id"] == problem["correlation_id"] == correlation
    assert problem["instance"] == f"urn:longhao:correlation:{correlation}"
    assert problem["type"] == f"https://problems.example.invalid/m13/{code}"
    assert problem["code"] == code and problem["retryable"] is False
    assert "Idempotency-Replayed" not in response.headers and "ETag" not in response.headers
    return problem


@pytest.mark.parametrize("raw", [
    b"", b" \n", b'{"subject":"private-marker"', b'{"subject":"\xff"}', b'{"priority":NaN}',
])
def test_invalid_json_stops_before_command(m13, agent, raw):
    service = Mock(spec=ServiceCaseService, wraps=m13["service"])
    before = m13["repository"].snapshot()
    with client_for(service, lambda request: agent) as client:
        response = client.post("/api/v1/service-cases", content=raw)
    problem = assert_problem(response, 400, "invalid_json")
    assert "private-marker" not in response.text
    assert problem["field_errors"] == [] and problem["current_version"] is None
    assert service.method_calls == []
    assert m13["repository"].snapshot() == before


@pytest.mark.parametrize("value", [None, False, True, 0, 1.5, "", "private-marker", [], ["x"]])
def test_non_object_stops_before_command(m13, agent, value):
    service = Mock(spec=ServiceCaseService, wraps=m13["service"])
    before = m13["repository"].snapshot()
    with client_for(service, lambda request: agent) as client:
        response = client.post("/api/v1/service-cases", content=json.dumps(value))
    problem = assert_problem(response, 422, "validation_failed")
    assert "private-marker" not in response.text
    assert problem["detail"] == "request body must be an object"
    assert service.method_calls == []
    assert m13["repository"].snapshot() == before


@pytest.mark.parametrize("value", [None, False, 0, "", [], ["x"], "{}", b"{}"])
def test_controller_rejects_non_object_without_coercion(m13, agent, value):
    service = Mock(spec=ServiceCaseService, wraps=m13["service"])
    result = M13Controller(service).handle("create_service_case", agent, body=value)
    assert result.status == 422 and result.body["code"] == "validation_failed"
    assert result.body["detail"] == "request body must be an object"
    assert service.method_calls == []


def test_empty_object_still_reaches_field_validation(m13, agent):
    service = Mock(spec=ServiceCaseService, wraps=m13["service"])
    before = m13["repository"].snapshot()
    with client_for(service, lambda request: agent) as client:
        response = client.post("/api/v1/service-cases", json={})
    problem = assert_problem(response, 422, "validation_failed")
    assert problem["field_errors"][0]["field"] == "category"
    service.create_service_case.assert_called_once()
    assert service.create_service_case.call_args.args == (agent, {})
    assert m13["repository"].snapshot() == before


def test_all_object_commands_return_contract_problems_without_writes(m13, agent):
    spec = yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))
    schema = {"$ref": "#/components/schemas/Problem", "components": spec["components"]}
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    case = create_case(m13["service"], agent, "json-seed-case-001").data
    before = m13["repository"].snapshot()
    service = Mock(spec=ServiceCaseService, wraps=m13["service"])
    with client_for(service, lambda request: agent) as client:
        for method, path, operation_id in ROUTES:
            if method != "POST":
                continue
            operation = spec["paths"][path]["post"]
            assert operation["operationId"] == operation_id
            request = operation["requestBody"]
            ref = request["content"]["application/json"]["schema"]["$ref"]
            assert request["required"] and spec["components"]["schemas"][ref.split("/")[-1]]["type"] == "object"
            url = "/api/v1" + path.format(case_id=case["id"], draft_id=uuid4(), fulfillment_id=uuid4(), activity_id=uuid4())
            for raw, status, code in [(b"{", 400, "invalid_json"), (b"null", 422, "validation_failed")]:
                assert str(status) in operation["responses"]
                response = client.post(url, content=raw, headers={"If-Match": '"1"'})
                validator.validate(assert_problem(response, status, code))
                assert service.method_calls == [], operation_id
                assert m13["repository"].snapshot() == before


def test_authentication_precedes_read_and_validation():
    service = Mock(spec=ServiceCaseService)
    resolve = AsyncMock(return_value=None)
    with client_for(service, resolve) as client, patch.object(Request, "body") as read:
        response = client.post("/api/v1/service-cases", content=b"{")
        assert_problem(response, 401, "authentication_required")
        resolve.assert_awaited_once()
        read.assert_not_called()
    assert M13Controller(service).handle("create_service_case", None, body=[]).status == 401
    assert service.method_calls == []


def test_stream_failure_is_not_a_json_error_or_empty_object(agent):
    service = Mock(spec=ServiceCaseService)
    with client_for(service, lambda request: agent) as client:
        with patch.object(Request, "body", side_effect=RuntimeError("stream unavailable")):
            with pytest.raises(RuntimeError, match="stream unavailable"):
                client.post("/api/v1/service-cases", json={})
    assert service.method_calls == []


def test_create_replay_read_and_stale_assignment(m13, agent, supervisor):
    service = m13["service"]
    with client_for(service, lambda request: agent) as client:
        first = client.post("/api/v1/service-cases", json=case_body())
        assert first.status_code == 201 and first.headers["Idempotency-Replayed"] == "false"
        assert first.headers["ETag"] == '"1"'
        created = m13["repository"].snapshot()
        assert len(created.cases) == len(created.idempotency) == len(created.outbox) == 1
        replay = client.post("/api/v1/service-cases", json=case_body())
        assert replay.status_code == 201 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == first.json() and replay.headers["ETag"] == '"1"'
        assert m13["repository"].snapshot() == created
        path = "/api/v1/service-cases/" + first.json()["id"]
        read = client.request("GET", path, content=b"{")
        assert read.status_code == 200 and read.json()["id"] == first.json()["id"]
        assert read.headers["Cache-Control"] == "private, no-store"

    before = m13["repository"].snapshot()
    with client_for(service, lambda request: supervisor) as client:
        stale = client.post(
            path + "/assignment", json={"assignee_id": AGENT, "reason_code": "assign"},
            headers={"If-Match": '"9"', "Idempotency-Key": "json-assign-001"},
        )
    assert assert_problem(stale, 412, "stale_version")["current_version"] == 1
    after = m13["repository"].snapshot()
    assert after == replace(before, audit_events=after.audit_events)
    assert len(after.audit_events) == len(before.audit_events) + 1
    assert after.audit_events[-1].reason_code == "stale_version"


def test_webhook_verifies_exact_bytes_before_receipt(m13, agent, agent_two, messaging_adapter):
    case = create_case(m13["service"], agent, "json-hook-create-001").data
    dispatch = _send_response(m13, agent, agent_two, case, "json-hook")
    _, attempt = _worker_send(m13, dispatch["id"])
    payload = {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_status": "delivered",
        "provider_message_ref": attempt.provider_request_id, "provider_occurred_at": wire_time(NOW),
        "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }
    raw = json.dumps(payload, indent=2).encode() + b"\n"
    timestamp, nonce = str(int(NOW.timestamp())), uuid4().hex
    headers = {
        "X-Integration-Key-Id": WEBHOOK_PROVIDER, "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Nonce": nonce, "X-Webhook-Signature": webhook_signature(WEBHOOK_SECRET, timestamp, nonce, raw),
    }
    path = "/api/v1" + WEBHOOK_RECEIPT_PATH
    before = m13["repository"].snapshot()
    with client_for(m13["service"], lambda request: messaging_adapter) as client:
        altered = client.post(path, content=raw.rstrip(), headers=headers)
        assert_problem(altered, 403, "webhook_signature_invalid")
        assert m13["repository"].snapshot() == before
        accepted = client.post(path, content=raw, headers=headers)
        assert accepted.status_code == 202 and accepted.json()["status"] == "accepted"
        after = m13["repository"].snapshot()
        assert len(after.response_receipts) == len(after.webhook_nonces) == 1
        assert after.response_dispatches[(TENANT, dispatch["id"])].status == "delivered"
        assert len(after.outbox) == len(before.outbox) + 1
        assert_problem(client.post(path, content=raw, headers=headers), 409, "webhook_nonce_replayed")
        assert m13["repository"].snapshot() == after
