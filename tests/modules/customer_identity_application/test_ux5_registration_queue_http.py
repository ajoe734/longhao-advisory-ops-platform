"""UX5-PROFILE W01. The proposed GET is mounted only in isolated tests."""
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from conftest import NOW, PROOF_C, TENANT
from test_ux5_registration_queue import FIRST, SECOND, THIRD, OTHER_TENANT, correct, receive
from modules.customer_identity_application import http
from modules.customer_identity_application.domain import wire_time
from modules.customer_identity_application.http import M01Controller


OPERATION = "list_legendflow_registrations"
PATH = "/legendflow/registrations"
URL = "/api/v1" + PATH
SESSION = "Bearer synthetic-queue-reader"
SUMMARY = {
    "id", "customer_id", "version", "event_id", "event_version", "answers_version",
    "submission_state", "state", "occurred_at", "created_at",
}


def test_controller_exposes_existing_queue_without_command_headers(m01, operator):
    service = m01["service"]
    receive(m01, FIRST, state="unsubmitted")
    latest = receive(m01, FIRST, 2)
    expected = service.list_legendflow_registrations(operator).data
    [row] = expected["items"]
    assert (row["id"], row["event_id"], row["version"]) == (FIRST, latest["event_id"], 2)

    result = M01Controller(service).handle(OPERATION, operator)
    assert result.status == 200, result.body
    assert result.body == expected
    assert result.body["as_of"] == wire_time(NOW)
    assert set(result.headers) == {"X-Correlation-Id"}


def test_normal_router_does_not_mount_proposed_get(m01, operator):
    app = FastAPI()
    app.include_router(http.create_fastapi_router(m01["service"], lambda _: operator), prefix="/api/v1")
    with TestClient(app) as client:
        assert client.get(URL).status_code == 404
        receive(m01, FIRST)
        assert client.get(f"{URL}/{FIRST}").status_code == 200


@pytest.fixture
def queue(m01, operator, monkeypatch):
    # Test-only mount. Simulate the verified session result, never roles or
    # tenant claims from the wire. Restore the route table before any request.
    sessions = {SESSION: operator}

    def resolve(request):
        return sessions.get(request.headers.get("authorization"))

    with monkeypatch.context() as patch:
        patch.setattr(http, "ROUTES", (("GET", PATH, OPERATION),))
        router = http.create_fastapi_router(m01["service"], resolve)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    repo = m01["repository"]

    def read(params=None, *, headers=None, problem=None):
        correlation = str(uuid4())
        request_headers = {"Authorization": SESSION, "X-Correlation-Id": correlation, **(headers or {})}
        before = repo.snapshot()
        response = client.get(URL, headers=request_headers, params=params)
        after = repo.snapshot()
        body = response.json()
        assert response.headers["x-correlation-id"] == correlation
        assert "etag" not in response.headers and "idempotency-replayed" not in response.headers
        if problem:
            assert (response.status_code, body["code"]) == problem
            assert response.headers["content-type"] == "application/problem+json"
            assert set(body) == {
                "type", "title", "status", "detail", "instance", "code", "correlation_id",
                "retryable", "field_errors", "current_version",
            }
            assert body["status"] == response.status_code and body["correlation_id"] == correlation
            assert body["current_version"] is None
            assert body["retryable"] is (response.status_code == 503)
            assert FIRST not in response.text and SECOND not in response.text
        else:
            assert response.status_code == 200, body
            assert set(body) == {"items", "as_of", "next_cursor"}
            actor = sessions[SESSION]
            fields = SUMMARY | {"has_open_correction"} if "cms_operator" in actor.roles else SUMMARY
            assert all(set(row) == fields for row in body["items"])
            audit = after.audit_events.pop()
            assert (audit.action, audit.result, audit.aggregate_type) == (
                "m01.list_legendflow_registrations", "succeeded", "legendflow_registration",
            )
            assert (audit.actor_id, audit.tenant_id, audit.purpose, audit.correlation_id) == (
                actor.actor_id, actor.tenant_id, actor.purpose, correlation,
            )
            assert audit.aggregate_id is audit.aggregate_version is None
        # Includes existing corrections, jobs, outbox, idempotency and all other business state.
        assert after == before
        return body

    with TestClient(app) as client:
        yield read, sessions


def test_empty_and_filtered_pages_use_only_verified_tenant(m01, operator, queue):
    read, sessions = queue
    empty = {"as_of": wire_time(NOW), "items": [], "next_cursor": None}
    assert read() == empty
    first = receive(m01, FIRST)
    receive(m01, SECOND, proof=PROOF_C)
    receive(m01, THIRD, state="sync_failed")
    foreign = receive(m01, FIRST, tenant=OTHER_TENANT, state="unsubmitted")
    correct(m01["service"], operator, FIRST)

    filters = {"state": "validated", "customer_id": first["customer_id"], "has_open_correction": "true"}
    [item] = read(filters)["items"]
    assert item == {**{key: first[key] for key in SUMMARY}, "has_open_correction": True}
    assert read({**filters, "has_open_correction": "false"}) == empty
    assert read({**filters, "state": "sync_failed"}) == empty
    assert read({**filters, "customer_id": foreign["customer_id"]}) == empty
    rows = read({"has_open_correction": "false"})["items"]
    assert [(r["id"], r["has_open_correction"]) for r in rows] == [(SECOND, False), (THIRD, False)]
    assert read({"customer_id": foreign["customer_id"]}) == empty
    sessions[SESSION] = replace(operator, tenant_id=OTHER_TENANT)
    [other] = read(headers={"X-Tenant-Id": TENANT, "X-Actor-Id": str(uuid4())})["items"]
    assert other["event_id"] == foreign["event_id"] and other["answers_version"] is None
    assert read({"customer_id": first["customer_id"]}) == empty


def test_missing_identity_denied_and_revoked_reader_leak_no_rows(m01, operator, queue):
    read, sessions = queue
    receive(m01, FIRST)
    receive(m01, SECOND)
    cursor = read({"limit": "1"})["next_cursor"]
    spoof = {"X-Roles": "cms_operator", "X-Actor-Id": operator.actor_id, "X-Tenant-Id": TENANT}
    del sessions[SESSION]
    read({"cursor": cursor}, headers=spoof, problem=(401, "authentication_required"))
    read({"limit": "invalid"}, headers=spoof, problem=(401, "authentication_required"))
    for denied in (
        replace(operator, roles=frozenset()),
        replace(operator, roles=frozenset({"sales"})),
        replace(operator, principal_type="customer"),
        replace(operator, principal_type="service"),
    ):
        sessions[SESSION] = denied
        for params in ({}, {"cursor": cursor}, {"cursor": "invalid", "state": "unknown"}):
            read(params, headers=spoof, problem=(403, "forbidden"))


@pytest.mark.parametrize("role", [
    "cms_supervisor", "kyc_reviewer", "suitability_reviewer", "internal_auditor", "platform_admin",
])
def test_only_operator_can_see_or_filter_corrections(m01, operator, queue, role):
    read, sessions = queue
    receive(m01, FIRST)
    receive(m01, SECOND)
    correct(m01["service"], operator, FIRST)
    cursor = read({"limit": "1"})["next_cursor"]
    sessions[SESSION] = replace(operator, roles=frozenset({role}))
    rows = read(headers={"X-Include-Open-Corrections": "true", "X-Roles": "cms_operator"})["items"]
    assert [r["id"] for r in rows] == [FIRST, SECOND]
    assert all("has_open_correction" not in row for row in rows)
    for flag in ("true", "false"):
        read({"has_open_correction": flag}, problem=(403, "forbidden"))
    read({"cursor": cursor}, problem=(422, "validation_failed"))
