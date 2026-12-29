"""In-process platform HTTP with synthetic facts, identities and optional target."""
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import http
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from modules.analytics.http import improvement_ports
from tests.modules.analytics.test_ux5_improvement_handoff import case  # noqa: F401

PREVIEW = "/api/v1/analytics/improvements/preview"
SUBMIT = "/api/v1/analytics/improvements/submit"
AUTH = {"Authorization": "synthetic-supervisor"}


@pytest.fixture
def boundary(case, monkeypatch):
    adapter, actor, payload, facts, target = case
    issuer = SyntheticAuthenticator()
    issuer._principals = {
        AUTH["Authorization"]: actor,
        "denied": replace(actor, roles=frozenset({"marketing"})),
        "other-tenant": replace(actor, tenant_id=uuid4()),
        "other-actor": replace(actor, actor_id=uuid4()),
    }
    runtime = PlatformRuntime.bootstrap(authenticator=issuer, discover_modules=False)
    monkeypatch.setattr(http, "AnalyticsService", lambda live, mock, **options: adapter.analytics)
    with TestClient(http.create_app(runtime)) as client:
        yield client, payload, facts, target


def test_preview_without_target(boundary):
    client, payload, facts, target = boundary
    response = client.post(PREVIEW, json=payload["selection"], headers=AUTH)
    assert response.status_code == 200, response.text
    snapshot = response.json()
    assert snapshot["selection"] == payload["selection"]
    assert snapshot["fingerprint"] == payload["fingerprint"]
    assert snapshot["source_version"] == facts.dataset.version
    assert snapshot["rule_versions"] == ["S03@2.1"]
    assert snapshot["evidence"] and all("link" not in ref for ref in snapshot["evidence"])


def test_submit_without_target(boundary):
    client, payload, _, _ = boundary
    client.app.dependency_overrides[improvement_ports] = lambda: {}
    response = client.post(SUBMIT, json=payload, headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.json() == {"state": "not_connected", "work_id": None}


@pytest.fixture
def connected(boundary):
    client, _, _, target = boundary
    client.app.dependency_overrides[improvement_ports] = lambda: {"M10": target, "M13": target}
    return boundary


def assert_problem(response, status, code):
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == code
    assert response.json()["correlation_id"] == response.headers["X-Correlation-Id"]


@pytest.mark.parametrize("path", [PREVIEW, SUBMIT])
@pytest.mark.parametrize("headers,status,code", [
    ({}, 401, "AUTHENTICATION_REQUIRED"),
    ({"Authorization": "denied"}, 403, "IMPROVEMENT_SOURCE_DENIED"),
    ({**AUTH, "X-Tenant-Id": "other"}, 400, "UNTRUSTED_TENANT_HEADER"),
])
def test_authentication_and_source_access(connected, path, headers, status, code):
    client, payload, _, target = connected
    body = payload if path == SUBMIT else payload["selection"]
    assert_problem(client.post(path, json=body, headers=headers), status, code)
    assert not target.calls


@pytest.mark.parametrize("identity", ["other-tenant", "other-actor"])
def test_identical_rows_do_not_transfer_authority(connected, identity):
    client, payload, facts, target = connected
    response = client.post(SUBMIT, json=payload, headers={"Authorization": identity})
    assert_problem(response, 409, "IMPROVEMENT_SOURCE_CHANGED")
    if identity == "other-tenant":
        assert facts.tenants and str(target.actor.tenant_id) not in facts.tenants
    assert not target.calls


def test_source_version_changed_after_preview(connected):
    client, payload, facts, target = connected
    preview = client.post(PREVIEW, json=payload["selection"], headers=AUTH)
    payload["fingerprint"] = preview.json()["fingerprint"]
    facts.dataset = replace(facts.dataset, version="generation-v2")
    assert_problem(client.post(SUBMIT, json=payload, headers=AUTH), 409, "IMPROVEMENT_SOURCE_CHANGED")
    assert not target.calls


@pytest.mark.parametrize("path", [PREVIEW, SUBMIT])
@pytest.mark.parametrize("field,value", [
    ("tenant_id", "other"), ("actor_id", "other"), ("roles", ["sales_supervisor"]), ("ports", {}),
])
def test_no_client_context(connected, path, field, value):
    client, payload, _, target = connected
    body = payload if path == SUBMIT else payload["selection"]
    assert_problem(client.post(path, json={**body, field: value}, headers=AUTH), 422, "IMPROVEMENT_INVALID")
    assert_problem(client.post(path, json=body, params={field: "other"}, headers=AUTH), 422, "IMPROVEMENT_INVALID")
    assert not target.calls


@pytest.mark.parametrize("change", [
    {"module": "M14"}, {"module": "M13"}, {"expected_version": True}, {"expected_version": None},
])
def test_invalid_command(connected, change):
    client, payload, _, target = connected
    response = client.post(SUBMIT, json={**payload, **change}, headers=AUTH)
    assert_problem(response, 422, "IMPROVEMENT_INVALID")
    assert not target.calls


def test_synthetic_version_conflict(connected):
    client, payload, _, target = connected
    response = client.post(SUBMIT, json={**payload, "expected_version": 7}, headers=AUTH)
    assert_problem(response, 409, "VERSION_CONFLICT")
    assert target.calls[-1][2].request.expected_version == 7
    assert not target.writes


def test_synthetic_lookup_timeout_never_executes(connected):
    client, payload, _, target = connected
    target.uncertain = True
    response = client.post(SUBMIT, json=payload, headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"state": "unknown", "work_id": None}
    assert [action for action, *_ in target.calls] == ["lookup"]


def test_synthetic_execute_timeout_recovers_original(connected):
    client, payload, _, target = connected
    target.timeout = True
    response = client.post(SUBMIT, json=payload, headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"state": "unknown", "work_id": None}
    recovered = client.post(SUBMIT, json=payload, headers={**AUTH, "Analytics-Lookup-Only": "true"})
    assert recovered.json() == {"state": "confirmed", "work_id": target.writes[payload["idempotency_key"]].work_id}
    assert [action for action, *_ in target.calls] == ["lookup", "execute", "lookup"]


def test_synthetic_same_key_replay_and_conflicting_reuse(connected):
    client, payload, _, target = connected
    payload["fingerprint"] = client.post(PREVIEW, json=payload["selection"], headers=AUTH).json()["fingerprint"]
    for _ in range(2):
        response = client.post(SUBMIT, json=payload, headers=AUTH)
        assert response.status_code == 200
        assert response.json() == {"state": "confirmed", "work_id": "work-1"}
    conflict = client.post(SUBMIT, json={**payload, "measure": "另一措施"}, headers=AUTH)
    assert_problem(conflict, 409, "KEY_REUSED")
    assert [action for action, *_ in target.calls] == ["lookup", "execute", "lookup", "lookup"]
    assert all(principal == target.actor for _, principal, _ in target.calls)


def test_submit_requires_explicit_version_and_strict_selection(connected):
    client, payload, _, target = connected
    missing_version = {key: value for key, value in payload.items() if key != "expected_version"}
    injected = {**payload, "selection": {**payload["selection"], "roles": ["sales_supervisor"]}}
    for body in (missing_version, injected):
        assert_problem(client.post(SUBMIT, json=body, headers=AUTH), 422, "IMPROVEMENT_INVALID")
    assert not target.calls


def test_synthetic_assignee_denied(connected):
    client, payload, _, target = connected
    response = client.post(SUBMIT, json={**payload, "owner_id": str(uuid4())}, headers=AUTH)
    assert_problem(response, 403, "TARGET_DENIED")
    assert [action for action, *_ in target.calls] == ["lookup"]


def test_lookup_only_never_creates_on_absence_or_replays_side_effects(connected):
    client, payload, facts, target = connected
    headers = {**AUTH, "Analytics-Lookup-Only": "true"}
    assert client.post(SUBMIT, json=payload, headers=headers).json()["state"] == "unknown"
    assert not target.writes
    assert client.post(SUBMIT, json=payload, headers={**AUTH, "Analytics-Lookup-Only": "false"}).status_code == 422
    target.timeout = True
    assert client.post(SUBMIT, json=payload, headers=AUTH).json()["state"] == "unknown"
    facts.dataset = replace(facts.dataset, version="changed")
    for _ in range(2):
        assert client.post(SUBMIT, json=payload, headers=headers).json() == {"state": "confirmed", "work_id": "work-1"}
    assert [action for action, *_ in target.calls] == ["lookup", "lookup", "execute", "lookup", "lookup"]
    assert len(target.writes) == 1
