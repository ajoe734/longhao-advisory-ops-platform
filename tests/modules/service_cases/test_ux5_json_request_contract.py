"""UC-14 request boundary through the M13 router, entirely in process."""
import json
from unittest.mock import Mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from modules.service_cases.http import M13Controller, create_fastapi_router
from modules.service_cases.service import ServiceCaseService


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
