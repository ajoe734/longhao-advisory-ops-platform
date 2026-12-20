"""In-process platform HTTP with synthetic facts, identities and optional target."""
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import http
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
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
    monkeypatch.setattr(http, "AnalyticsService", lambda live, mock: adapter.analytics)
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
    response = client.post(SUBMIT, json=payload, headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.json() == {"state": "not_connected", "work_id": None}
