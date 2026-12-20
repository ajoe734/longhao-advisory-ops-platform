"""UX5-PROFILE W01. Normal router coexistence and isolated queue contract checks."""
from dataclasses import replace
from uuid import uuid4

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from conftest import NOW, PROOF_C, ROOT, TENANT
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


def test_normal_router_serves_registration_queue_and_detail(m01, operator):
    app = FastAPI()
    app.include_router(http.create_fastapi_router(m01["service"], lambda _: operator), prefix="/api/v1")
    with TestClient(app) as client:
        empty = client.get(URL)
        assert empty.status_code == 200
        assert empty.json() == {"items": [], "next_cursor": None, "as_of": wire_time(NOW)}

        received = receive(m01, FIRST)
        page = client.get(URL)
        assert page.status_code == 200
        [row] = page.json()["items"]
        assert row["id"] == FIRST
        detail = client.get(f"{URL}/{row['id']}")
        assert detail.status_code == 200
        assert detail.json()["event_id"] == row["event_id"] == received["event_id"]


@pytest.fixture(scope="module")
def response_schemas():
    # Validate real wire bodies against the proposal without generating or publishing routes.
    path = ROOT / "database/proposals/ux-v5/profile/registration-queue-http-contract.md"
    proposal = yaml.safe_load(path.read_text(encoding="utf-8").split("```yaml\n", 1)[1].split("```", 1)[0])
    success = proposal["paths"][PATH]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    shared = yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))
    return {
        "application/json": Draft202012Validator(
            {**success, "components": proposal["components"]}, format_checker=FormatChecker(),
        ),
        "application/problem+json": Draft202012Validator(
            {"$ref": "#/components/schemas/Problem", "components": shared["components"]}, format_checker=FormatChecker(),
        ),
    }


@pytest.fixture
def queue(m01, operator, monkeypatch, response_schemas):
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
        request_headers = {"X-Correlation-Id": correlation, **(headers or {})}
        if SESSION in sessions:
            request_headers["Authorization"] = SESSION
        before = repo.snapshot()
        response = client.get(URL, headers=request_headers, params=params)
        after = repo.snapshot()
        body = response.json()
        assert response.headers["x-correlation-id"] == correlation
        assert "etag" not in response.headers and "idempotency-replayed" not in response.headers
        response_schemas[response.headers["content-type"]].validate(body)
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


@pytest.mark.parametrize("field,invalid", [
    ("state", ["", "approved", "submitted", "Validated", " validated"]),
    ("customer_id", ["", "invalid", FIRST.replace("-", ""), "{" + FIRST + "}"]),
    ("has_open_correction", ["", "0", "1", "False", "TRUE", " false", "yes", "null"]),
    ("cursor", ["", "偽造", "x" * 1025]),
    ("limit", ["", "0", "01", "201", "-1", "+1", " 1", "1.0", "1_0", "１", "9" * 5000]),
])
def test_invalid_query_values_do_not_widen_results(m01, queue, field, invalid):
    read, _ = queue
    receive(m01, FIRST)
    for value in invalid:
        problem = read({field: value}, problem=(422, "validation_failed"))
        assert [e["field"] for e in problem["field_errors"]] == [field]


def test_unknown_or_repeated_parameters_are_not_discarded(m01, queue):
    read, _ = queue
    customer = receive(m01, FIRST)["customer_id"]
    receive(m01, SECOND)
    for field in ("as_of", "sort", "state_filter", "actor_id", "roles", "tenant_id", "expected_version"):
        problem = read({field: OTHER_TENANT}, problem=(422, "validation_failed"))
        assert OTHER_TENANT not in str(problem)
    cursor = read({"limit": "1"})["next_cursor"]
    for field, value in [
        ("state", "validated"), ("customer_id", customer), ("has_open_correction", "false"),
        ("cursor", cursor), ("limit", "1"),
    ]:
        problem = read([(field, "invalid"), (field, value)], problem=(422, "validation_failed"))
        assert problem["field_errors"][0]["field"] == field


def test_controller_rejects_non_wire_values_without_coercion(m01, operator):
    controller = M01Controller(m01["service"])
    before = m01["repository"].snapshot()
    for name, value in [
        ("limit", True), ("limit", 1.5), ("has_open_correction", 0), ("has_open_correction", False),
        ("state", None), ("customer_id", uuid4()), ("cursor", None),
    ]:
        result = controller.handle(OPERATION, operator, query={name: value})
        assert result.status == 422 and result.body["field_errors"][0]["field"] == name
    assert m01["repository"].snapshot() == before


def test_signed_pages_bind_filters_and_verified_identity(m01, operator, queue):
    read, sessions = queue
    customer = receive(m01, SECOND)["customer_id"]
    receive(m01, FIRST)
    receive(m01, THIRD, proof=PROOF_C)
    filters = {"customer_id": customer, "state": "validated", "has_open_correction": "false"}
    first = read({**filters, "limit": "1"})
    assert [row["id"] for row in first["items"]] == [FIRST]
    cursor = first["next_cursor"]
    tampered = cursor[:-1] + ("0" if cursor[-1] != "0" else "1")
    continuation = {**filters, "cursor": cursor}
    for change in (
        {"cursor": tampered}, {"state": "sync_failed"}, {"customer_id": str(uuid4())},
        {"has_open_correction": "true"},
    ):
        problem = read({**continuation, **change}, problem=(422, "validation_failed"))
        assert problem["field_errors"][0]["field"] == "cursor"
    for actor in (
        replace(operator, tenant_id=OTHER_TENANT), replace(operator, actor_id=str(uuid4())),
        replace(operator, purpose="another-purpose"),
    ):
        sessions[SESSION] = actor
        read(continuation, problem=(422, "validation_failed"))
    sessions[SESSION] = operator
    m01["clock"].advance(5)
    last = read({**continuation, "limit": "200"})
    assert [row["id"] for row in last["items"]] == [SECOND]
    assert last["as_of"] == first["as_of"] and last["next_cursor"] is None


@pytest.mark.parametrize("changed", [FIRST, SECOND])
def test_same_time_revision_requires_restart_without_new_work(m01, queue, changed):
    read, _ = queue
    receive(m01, FIRST)
    receive(m01, SECOND)
    first = read({"limit": "1"})
    updated = receive(m01, changed, 2)
    assert updated["created_at"] == first["as_of"]
    read({"cursor": first["next_cursor"]}, problem=(409, "registration_list_changed"))
    refreshed = read()
    assert [(r["id"], r["version"]) for r in refreshed["items"]] == [
        (rid, 2 if rid == changed else 1) for rid in (FIRST, SECOND)
    ]


def test_correction_change_invalidates_only_visible_snapshot(m01, operator, supervisor, queue):
    read, sessions = queue
    receive(m01, FIRST)
    receive(m01, SECOND)
    operator_cursor = read({"limit": "1"})["next_cursor"]
    sessions[SESSION] = supervisor
    supervisor_cursor = read({"limit": "1"})["next_cursor"]
    correct(m01["service"], operator, FIRST)
    [row] = read({"cursor": supervisor_cursor})["items"]
    assert row["id"] == SECOND and "has_open_correction" not in row
    sessions[SESSION] = operator
    read({"cursor": operator_cursor}, problem=(409, "registration_list_changed"))
    assert read()["items"][0]["has_open_correction"] is True


@pytest.mark.parametrize("corruption", ["dangling", "wrong_tenant"])
def test_broken_latest_index_never_falls_back_or_returns_empty(m01, operator, queue, corruption):
    read, _ = queue
    receive(m01, FIRST)
    receive(m01, FIRST, 2)
    foreign = receive(m01, FIRST, 2, tenant=OTHER_TENANT, state="sync_failed")
    repo = m01["repository"]
    store = repo.snapshot()
    if corruption == "dangling":
        del store.registrations[TENANT, FIRST, 2]
    else:
        store.registrations[TENANT, FIRST, 2] = store.registrations[OTHER_TENANT, FIRST, 2]
    repo.replace_for_test(store)
    for params in ({}, {"state": "unsubmitted"}):
        error = read(params, problem=(503, "dependency_unavailable"))
        assert foreign["event_id"] not in str(error) and foreign["customer_id"] not in str(error)
    controller = M01Controller(m01["service"])
    assert controller.handle(OPERATION, operator).status == 503
    assert controller.telemetry.snapshot().dependency_failures == {"registration_source": 1}
    assert repo.snapshot() == store
