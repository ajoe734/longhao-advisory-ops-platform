"""UC-21-C/D/E/F through the normal platform bootstrap and HTTP middleware."""
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world


OPS = "/api/v1/operations"
INCIDENT = OPS + "/security-incidents"
PRIVACY = OPS + "/privacy-requests"
VENDOR = OPS + "/vendor-engagements"


@pytest.fixture(autouse=True)
def local_state(monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)


def auth(name):
    return {"Authorization": PERSONAS_BY_KEY[name].authorization}


def post(client, path, headers, body, *, version=0, key="original-key"):
    return client.post(path + "/actions", json=body, headers={
        **headers, "If-Match": f'"{version}"', "Idempotency-Key": key,
    })


def test_default_composition_authenticates_all_routes_and_denies_unconfigured_operations():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    assert runtime.readiness()[1]["broken_modules"] == []
    ticks = []
    existing_world(runtime).add_worker("governance-probe", lambda: ticks.append(True))
    uid = str(uuid4())
    with TestClient(create_app(runtime)) as client:
        for root, actor, body, denial, extra in (
            (INCIDENT, "compliance-reviewer", {"action": "assess", "digest": "a" * 64},
             "INCIDENT_ACCESS_DENIED", ["/investigation", f"/notices/{uuid4()}"]),
            (PRIVACY, "cms-operator", {"action": "receive"}, "PRIVACY_ACCESS_DENIED", ["/case"]),
            (VENDOR, "contract-operator", {"action": "submit", "scope_digest": "a" * 64},
             "VENDOR_ACCESS_DENIED", ["/eligible?revision=1&digest=" + "a" * 64]),
        ):
            path = f"{root}/{uid}"
            for suffix in ["", *extra]:
                assert client.get(path + suffix).status_code == 401
                response = client.get(path + suffix, headers=auth(actor))
                assert response.status_code == 403 and response.json()["code"] == denial
            assert post(client, path, {}, body).status_code == 401
            response = post(client, path, auth(actor), body)
            assert response.status_code == 403 and response.json()["code"] == denial
            assert response.headers["cache-control"] == "no-store"
            assert response.json()["correlation_id"] == response.headers["x-correlation-id"]
            assert "idempotency-replayed" not in response.headers

        assert not ticks
        assert [a.outcome for a in runtime.store.audits()] == ["denied"] * 3
        assert not runtime.store.outbox() and not runtime.store._receipts
        # A non-recovery POST still drives the real development middleware.
        assert client.post("/internal/platform/world/assets", json={}).status_code == 401
        assert ticks
