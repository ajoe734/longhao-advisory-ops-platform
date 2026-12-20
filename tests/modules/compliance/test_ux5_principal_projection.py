"""UC-18 staff reads and the TestClient transport for the real ComplianceApi."""
import json
import sys
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.bus import CommandBus
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_compliance import AUDITOR, MARKETING, PREFIX, REVIEWER, SUPERVISOR, draft, read, write
from qa.test_ux_v4_people import approved
from tests.modules.compliance.test_ux5_command_receipts import _snapshot, committed_commands
from tests.modules.compliance.test_ux5_receipt_native_http import LOOKUP, created_proof, platform, proof_for


def _reads(proof):
    return "/materials", "/materials/" + proof["aggregate_id"], "/policies"


def _assert_reader(response, actor):
    assert response.status_code == 200
    assert response.headers.get_list("X-Actor-Id") == [str(actor.actor_id)]
    assert response.headers.get_list("X-Tenant-Id") == [str(actor.tenant_id)]
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Correlation-Id"]
    body = response.json()
    assert response.headers.get("ETag") == (f'"{body["version"]}"' if "version" in body else None)


def _unprojected(response, status=None):
    if status is not None:
        assert response.status_code == status
    assert "X-Actor-Id" not in response.headers
    assert "X-Tenant-Id" not in response.headers
    assert response.headers["Cache-Control"] == "no-store"


def test_reads_project_only_the_authenticated_reader(platform, created_proof):
    client, runtime = platform
    before = _snapshot(runtime.store)
    for marker in (MARKETING, REVIEWER, SUPERVISOR, AUDITOR):
        actor = PERSONAS_BY_KEY[marker].principal()
        for path in _reads(created_proof):
            response = client.get(PREFIX + path, headers={
                "Authorization": PERSONAS_BY_KEY[marker].authorization, "X-Actor-Id": str(uuid4()),
            })
            _assert_reader(response, actor)
            assert response.json() == read(client, path, marker).json()
            if marker == AUDITOR:
                assert not response.json().get("allowed_actions")
    assert _snapshot(runtime.store) == before


def test_denials_never_echo_identity_or_grant_access(platform, created_proof):
    client, runtime = platform
    reader = PERSONAS_BY_KEY[MARKETING]
    before = _snapshot(runtime.store)
    for path in _reads(created_proof):
        claimed = {"X-Actor-Id": str(reader.id)}
        _unprojected(client.get(PREFIX + path, headers=claimed), 401)
        for marker in ("sales", "disabled", "service", "member-a"):
            _unprojected(client.get(PREFIX + path, headers={
                **claimed, "Authorization": f"Bearer synthetic-{marker}",
            }), 403)
        forged = client.get(PREFIX + path, headers={
            **claimed, "Authorization": reader.authorization, "X-Tenant-Id": str(uuid4()),
        })
        _unprojected(forged, 400)
        assert forged.json()["code"] == "UNTRUSTED_TENANT_HEADER"
    _unprojected(read(client, "/materials/" + str(uuid4())), 404)
    _unprojected(read(client, "/materials", params={"limit": 0}), 422)
    assert _snapshot(runtime.store) == before


def test_same_actor_in_another_tenant_only_sees_own_scope(platform, committed_commands):
    client, runtime = platform
    proof = proof_for(committed_commands[0])
    other = runtime.base_authenticator._principals["Bearer synthetic-other-tenant"]
    assert other.actor_id == PERSONAS_BY_KEY[MARKETING].id
    assert other.tenant_id != PERSONAS_BY_KEY[MARKETING].principal().tenant_id
    before = _snapshot(runtime.store)
    queue = read(client, "/materials", "other-tenant")
    _assert_reader(queue, other)
    assert queue.json()["items"] == []
    board = read(client, "/policies", "other-tenant")
    _assert_reader(board, other)
    assert all(not line["versions"] for line in board.json()["lines"])
    _unprojected(read(client, "/materials/" + proof["aggregate_id"], "other-tenant"), 404)
    _unprojected(read(client, "/materials", "other-tenant", params={"cursor": proof["aggregate_id"]}), 422)
    response = client.post(LOOKUP, json=proof, headers={"Authorization": "Bearer synthetic-other-tenant"})
    _unprojected(response, 200)
    assert response.json() == {"kind": "unknown"}
    assert _snapshot(runtime.store) == before


def test_service_gate_writes_and_lookup_do_not_project_a_reader(platform, created_proof):
    client, runtime = platform
    _unprojected(read(client, "/service-gates", "entitlement-service"), 200)
    _unprojected(write(client, "/materials", draft(client)), 201)
    before = _snapshot(runtime.store)
    for marker, status in ((MARKETING, 200), (AUDITOR, 403)):
        headers = {"Authorization": PERSONAS_BY_KEY[marker].authorization}
        response = client.post(LOOKUP, json=created_proof, headers=headers)
        _unprojected(response, status)
    assert _snapshot(runtime.store) == before


def _revoke(client, runtime):
    change = approved(Seeder(client, existing_world(runtime)), "transfer", {"roles": ["sales"]}, subject=MARKETING)
    assert change.body["state"] == "approved"


def test_people_revocation_removes_projection_on_all_three_reads(platform, created_proof):
    client, runtime = platform
    for path in _reads(created_proof):
        _assert_reader(read(client, path), PERSONAS_BY_KEY[MARKETING].principal())
    _revoke(client, runtime)
    before = _snapshot(runtime.store)
    for path in _reads(created_proof):
        _unprojected(read(client, path), 403)
    assert _snapshot(runtime.store) == before


def _transport():
    # One synthetic runtime, no listening socket. Forward the consumer's requests
    # verbatim except for session authorization, normally added by the shell.
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        records = committed_commands.__wrapped__((client, runtime))
        markers = {PERSONAS_BY_KEY[key].id: key for key in (MARKETING, REVIEWER, SUPERVISOR)}
        print(json.dumps([{
            "marker": markers[row[0].actor_id], "actor": str(row[0].actor_id), "tenant": str(row[0].tenant_id),
            "proof": proof_for(row), "saved": {**row[-1], "allowed_actions": []},
        } for row in records]))
        for line in sys.stdin:
            request = json.loads(line)
            if request == {"fixture": "revoke"}:
                _revoke(client, runtime)
                print(json.dumps({"revoked": True}))
                continue
            method, url = request["method"], request["url"]
            assert (method == "GET" and url.startswith(PREFIX + "/")) or (method, url) == ("POST", LOOKUP)
            headers = request["headers"]
            if request["marker"] is not None:
                headers["Authorization"] = PERSONAS_BY_KEY[request["marker"]].authorization
            before = _snapshot(runtime.store)
            with patch.object(CommandBus, "execute", autospec=True, side_effect=CommandBus.execute) as execute:
                response = client.request(method, url, headers=headers, content=request.get("body"))
                execute.assert_not_called()
            assert _snapshot(runtime.store) == before
            if method == "POST" or not response.is_success:
                _unprojected(response)
            else:
                assert response.headers["Cache-Control"] == "no-store"
            print(json.dumps({"status": response.status_code, "headers": dict(response.headers), "body": response.text}))


if __name__ == "__main__":
    _transport()
