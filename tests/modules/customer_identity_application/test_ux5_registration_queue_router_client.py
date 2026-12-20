"""M01 through platform discovery. Also emit an HTTP transcript for the Node client."""
from dataclasses import replace
import json
from uuid import uuid4

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_profile import _create_linked_customer, _register_legendflow_proof, _registration, auth

URL = "/api/v1/legendflow/registrations"
OPERATOR = "cms-operator"


def test_normal_queue():
    runtime = PlatformRuntime.bootstrap()
    with TestClient(create_app(runtime)) as client:
        response = client.get(URL, headers=auth(OPERATOR))
        assert response.status_code == 200
        assert response.json()["items"] == []
        assert client.get(URL).status_code == 401
        for actor in ("sales", "member-a", "legendflow-adapter"):
            assert client.get(URL, headers=auth(actor)).status_code == 403
        spoof = {**auth(OPERATOR), "X-Tenant-Id": str(uuid4())}
        assert client.get(URL, headers=spoof).status_code == 400
        for name, value in (("limit", "1"), ("state", "unsubmitted"), ("customer_id", str(uuid4())),
                            ("has_open_correction", "false")):
            response = client.get(URL, params=[(name, value)] * 2, headers=auth(OPERATOR))
            assert response.status_code == 422


def transcript():
    runtime = PlatformRuntime.bootstrap()
    with TestClient(create_app(runtime)) as client:
        return exercise(runtime, client)


def exercise(runtime, client):
    repo = existing_world(runtime).modules["M01"].repository
    issuer = runtime.base_authenticator
    # Instance-local synthetic issuer changes. Keep People and plugin auth active.
    issuer._principals = issuer._principals.copy()
    token = auth(OPERATOR)["Authorization"]
    principal = issuer._principals[token]
    proof = _register_legendflow_proof(runtime, subject="queue", email="queue@synthetic.invalid")
    customer = _create_linked_customer(client, proof)
    records = {}

    def receive(receipt, version):
        body = _registration(receipt, version, "unsubmitted", proof_ref=proof, customer_id=customer)
        result = client.post("/api/v1/webhooks/legendflow/registrations", json=body,
                             headers={**auth("legendflow-adapter"), "Idempotency-Key": str(uuid4())})
        assert result.status_code == 202, result.text

    def read(name, params, status=200, persona=OPERATOR):
        before = repo.snapshot()
        headers = {**auth(persona), "X-Correlation-Id": "untrusted"}
        response = client.get(URL, params=params, headers=headers)
        assert response.status_code == status, response.text
        assert response.headers["cache-control"] == "no-store"
        assert "etag" not in response.headers and "idempotency-replayed" not in response.headers
        correlation = response.headers["x-correlation-id"]
        assert correlation != "untrusted"
        after = repo.snapshot()
        body = response.json()
        if status == 200:
            audit = after.audit_events.pop()
            assert audit.action == "m01.list_legendflow_registrations"
            assert audit.correlation_id == correlation
            assert set(body) == {"items", "next_cursor", "as_of"}
        else:
            assert body["correlation_id"] == correlation
            assert "items" not in body and "next_cursor" not in body
        assert after == before
        records[name] = dict(params=dict(response.request.url.params), status=status,
                             headers=dict(response.headers), body=response.text)
        return body

    for _ in range(2):
        receive(str(uuid4()), 1)
    filters = dict(state="unsubmitted", customer_id=customer, has_open_correction="false", limit=1)
    first = read("first", filters)
    row = first["items"][0]
    assert row["has_open_correction"] is False
    detail = client.get(f"{URL}/{row['id']}", headers=auth(OPERATOR))
    assert detail.status_code == 200
    assert detail.headers["etag"] == f'"{row["version"]}"'
    receipt = detail.json()
    for key in ("id", "customer_id", "version", "event_id", "state"):
        assert receipt[key] == row[key]
    cursor = first["next_cursor"]
    assert cursor
    more = dict(filters, cursor=cursor, limit=2)
    second = read("second", more)
    assert second["as_of"] == first["as_of"] and second["next_cursor"] is None
    assert second["items"][0]["id"] != row["id"]
    read("duplicate", [("cursor", cursor)] * 2, 422)
    supervisor = read("supervisor", {}, persona="cms-supervisor")
    assert all("has_open_correction" not in item for item in supervisor["items"])
    read("restricted", filters, 403, "cms-supervisor")
    issuer._principals[token] = replace(principal, tenant_id=uuid4())
    assert read("foreign", filters)["items"] == []
    read("foreignCursor", more, 422)
    issuer._principals[token] = replace(principal, roles=frozenset())
    read("revoked", more, 403)
    read("revokedFirst", filters, 403)
    issuer._principals[token] = principal
    receive(row["id"], 2)
    assert read("changed", more, 409)["code"] == "registration_list_changed"
    latest = client.get(f"{URL}/{row['id']}", headers=auth(OPERATOR))
    assert latest.status_code == 200
    assert latest.headers["etag"] == '"2"'
    assert latest.json()["event_id"] != row["event_id"]
    fresh = read("fresh", filters)
    assert fresh["items"] != first["items"]
    store = repo.snapshot()
    del store.registrations[str(principal.tenant_id), row["id"], 2]
    repo.replace_for_test(store)
    assert read("unavailable", filters, 503)["retryable"] is True
    return records


def test_authorized_http_pages_and_failures():
    transcript()


if __name__ == "__main__":
    print(json.dumps(transcript()))
