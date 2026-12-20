"""UC-18 command recovery through the normal M14 router and shared middleware."""
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.bus import CommandBus
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from modules.compliance.service import CREATE
from qa.test_ux_v4_compliance import MARKETING, PREFIX, draft, write
from tests.modules.compliance.test_ux5_command_receipts import _snapshot


LOOKUP = PREFIX + "/command-receipts:lookup"


def lookup(client, proof, marker=MARKETING, *, status=200):
    store = client.app.state.runtime.store
    before = _snapshot(store)
    headers = {"Authorization": f"Bearer synthetic-{marker}"} if marker else {}
    with patch.object(CommandBus, "execute", autospec=True, side_effect=CommandBus.execute) as execute:
        response = client.post(LOOKUP, headers=headers, json=proof)
        execute.assert_not_called()
    assert _snapshot(store) == before
    assert response.status_code == status, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def test_lost_create_response_on_standard_app():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        key = str(uuid4())
        payload = {**draft(client), "title": "  合成活動  "}
        created = write(client, "/materials", payload, key=key)
        assert created.status_code == 201
        proof = dict(operation=CREATE, aggregate_id=created.json()["id"], expected_version=0,
                     idempotency_key=key, payload=payload)
        found = lookup(client, proof)
        assert found["kind"] == "accepted"
        assert found["result"] == {**created.json(), "allowed_actions": []}
        assert found["command"]["fingerprint_basis"] == "canonical_command_json"
