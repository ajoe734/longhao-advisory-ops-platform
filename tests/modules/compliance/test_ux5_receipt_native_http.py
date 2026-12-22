"""UC-18 command recovery through the normal M14 router and shared middleware."""
from dataclasses import replace
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.bus import CommandBus
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.compliance.http import _MATERIAL_NAMESPACE
from modules.compliance.service import CREATE, DECIDE, MATERIAL, POLICY, POLICY_DECIDE, PROPOSE, REVISE, SUBMIT, USE
from qa.test_ux_v4_compliance import AUDITOR, MARKETING, PREFIX, REVIEWER, SUPERVISOR, asset, draft, target, write
from tests.modules.compliance.test_ux5_command_receipts import _snapshot, committed_commands


LOOKUP = PREFIX + "/command-receipts:lookup"
UNKNOWN = {"kind": "unknown"}


@pytest.fixture
def platform():
    # Vary one verified issuer attribute at a time, keeping People resolution live.
    original = PERSONAS_BY_KEY[MARKETING].principal()

    class Issuer(SyntheticAuthenticator):
        _principals = {
            **SyntheticAuthenticator._principals,
            "Bearer synthetic-colleague": replace(original, actor_id=uuid4()),
            "Bearer synthetic-other-tenant": replace(original, tenant_id=uuid4()),
            "Bearer synthetic-disabled": replace(original, enabled=False),
            "Bearer synthetic-service": replace(original, actor_type="service"),
        }

    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=Issuer())
    with TestClient(create_app(runtime)) as client:
        yield client, runtime


def proof_for(record):
    _, operation, aggregate_id, version, key, payload, _ = record
    return dict(operation=operation, aggregate_id=str(aggregate_id), expected_version=version,
                idempotency_key=key, payload=payload)


@pytest.fixture
def created_proof(platform):
    client, _ = platform
    key = str(uuid4())
    payload = draft(client)
    response = write(client, "/materials", payload, key=key)
    assert response.status_code == 201
    return dict(operation=CREATE, aggregate_id=response.json()["id"], expected_version=0,
                idempotency_key=key, payload=payload)


def lookup(client, proof, marker=MARKETING, *, status=200):
    store = client.app.state.runtime.store
    before = _snapshot(store)
    headers = {"Authorization": f"Bearer synthetic-{marker}"} if marker else {}
    data = {"content": proof} if isinstance(proof, bytes) else {"json": proof}
    with patch.object(CommandBus, "execute", autospec=True, side_effect=CommandBus.execute) as execute:
        response = client.post(LOOKUP, headers=headers, **data)
        execute.assert_not_called()
    assert _snapshot(store) == before
    assert response.status_code == status, response.text
    assert response.headers["Cache-Control"] == "no-store"
    if status != 200:
        assert response.json()["correlation_id"] == response.headers["X-Correlation-Id"]
        assert {"command", "receipt", "result", "payload"}.isdisjoint(response.json())
    return response.json()


def test_lost_create_response_on_standard_app():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        actor = PERSONAS_BY_KEY[MARKETING].principal()
        key = str(uuid4())
        material_id = uuid5(_MATERIAL_NAMESPACE, f"{actor.tenant_id}:{actor.actor_id}:{key}")
        payload = {**draft(client), "title": "  合成活動  "}
        created = write(client, "/materials", payload, key=key)
        assert created.status_code == 201
        # No response fields are available to the caller recovering a lost POST.
        proof = dict(operation=CREATE, aggregate_id=str(material_id), expected_version=0,
                     idempotency_key=key, payload=payload)
        found = lookup(client, proof)
        assert found["kind"] == "accepted"
        assert found["result"] == {**created.json(), "allowed_actions": []}
        assert found["command"]["fingerprint_basis"] == "canonical_command_json"
        routes = [(r.path, r.methods) for router in runtime.routers for r in router.routes
                  if getattr(r, "operation_id", None) == "lookup_compliance_command_receipt"]
        assert routes == [("/compliance/command-receipts:lookup", {"POST"})]


def test_all_seven_commands_return_the_original_commits(platform, committed_commands):
    client, runtime = platform
    assert {r[1] for r in committed_commands} == {CREATE, REVISE, SUBMIT, DECIDE, USE, PROPOSE, POLICY_DECIDE}
    assert {r[5]["decision"] for r in committed_commands if r[1] == DECIDE} == {"return", "approve", "withdraw"}
    markers = {PERSONAS_BY_KEY[key].id: key for key in (MARKETING, REVIEWER, SUPERVISOR)}
    for record in committed_commands:
        actor, op, aggregate_id, version, key, payload, original = record
        saved = runtime.store._receipts[actor.tenant_id, actor.actor_id, f"m14.{op}", key]
        proof = proof_for(record)
        result = lookup(client, proof, markers[actor.actor_id])
        assert result["kind"] == "accepted"
        assert result["result"] == {**original, "allowed_actions": []}
        assert result["command"] == {
            "name": f"m14.{op}", "operation": op, "aggregate_id": str(aggregate_id),
            "aggregate_type": POLICY if op in (PROPOSE, POLICY_DECIDE) else MATERIAL,
            "tenant_id": str(actor.tenant_id), "actor_id": str(actor.actor_id),
            "idempotency_key": key, "expected_version": version,
            "fingerprint_basis": "canonical_command_json", "command_fingerprint": saved.fingerprint,
        }
        assert result["receipt"] == {
            "aggregate_id": str(aggregate_id), "aggregate_version": version + 1, "replayed": True,
            "event_ids": [str(event_id) for event_id in saved.result.event_ids],
        }
        reordered = dict(reversed(payload.items()))
        assert lookup(client, {**proof, "payload": reordered}, markers[actor.actor_id]) == result
        if op in (PROPOSE, POLICY_DECIDE):
            assert original["version"] == version + 2
            assert lookup(client, {**proof, "expected_version": version + 1}, markers[actor.actor_id]) == UNKNOWN
        if op == DECIDE and payload["decision"] == "withdraw":
            assert lookup(client, proof, REVIEWER, status=403)["code"] == "AUTHORIZATION_DENIED"


def test_wrong_or_incomplete_proof_is_indistinguishable_from_a_miss(platform, created_proof):
    client, _ = platform
    proof = created_proof
    payload = proof["payload"]
    accepted = lookup(client, proof)
    assert accepted["kind"] == "accepted"
    assert lookup(client, {**proof, "operation": f"m14.{CREATE}"}) == accepted
    assert lookup(client, {**proof, "payload": {**payload, "title": "  合成活動 "}}) == accepted
    for field in proof:
        assert lookup(client, {k: v for k, v in proof.items() if k != field}) == UNKNOWN
    for change in (
        {"idempotency_key": str(uuid4())}, {"idempotency_key": " " + proof["idempotency_key"]},
        {"aggregate_id": str(uuid4())}, {"aggregate_id": "invalid"},
        {"operation": REVISE}, {"operation": "unknown"}, {"operation": []},
        {"expected_version": 1}, {"expected_version": False}, {"expected_version": "0"},
        {"payload": None}, {"payload": []}, {"payload": {**payload, "title": "合成 活動"}},
        {"payload": {**payload, "title": " "}}, {"payload": {**payload, "actor_id": str(uuid4())}},
        # Trimming before schema validation would wrongly admit these.
        {"payload": {**payload, "channel": " event "}},
        {"payload": {**payload, "title": " " * 160 + payload["title"]}},
    ):
        assert lookup(client, {**proof, **change}) == UNKNOWN
    assert lookup(client, []) == UNKNOWN
    assert lookup(client, b"{", status=400)["code"] == "COMPLIANCE_INVALID_JSON"


def test_unsent_and_failed_submissions_never_dispatch_on_lookup(platform, created_proof):
    client, _ = platform
    created = lookup(client, created_proof)["result"]
    payload = target(created["versions"][0])
    proof = dict(operation=SUBMIT, aggregate_id=created["id"], expected_version=1,
                 idempotency_key=str(uuid4()), payload=payload)
    assert lookup(client, proof) == UNKNOWN
    path = f"/materials/{created['id']}/submissions"
    for version, body, status in ((2, payload, 412), (1, {**payload, "revision_sha256": "0" * 64}, 409)):
        key = str(uuid4())
        assert write(client, path, body, version=version, key=key).status_code == status
        assert lookup(client, {**proof, "expected_version": version, "idempotency_key": key,
                               "payload": body}) == UNKNOWN


def test_issuer_identity_and_roles_cannot_be_supplied_in_proof(platform, created_proof):
    client, _ = platform
    proof = created_proof
    original = lookup(client, proof)["command"]
    claims = {**proof, "actor_id": original["actor_id"], "tenant_id": original["tenant_id"], "roles": ["marketing"]}
    for marker in ("colleague", "other-tenant"):
        assert lookup(client, proof, marker) == UNKNOWN
        assert lookup(client, claims, marker) == UNKNOWN
    assert lookup(client, claims) == UNKNOWN
    for body in (proof, claims, b"{"):
        assert lookup(client, body, None, status=401)["code"] == "AUTHENTICATION_REQUIRED"
        for marker in ("disabled", "service", AUDITOR):
            lookup(client, body, marker, status=403)
    assert lookup(client, proof, REVIEWER, status=403)["code"] == "AUTHORIZATION_DENIED"


@pytest.mark.parametrize("kind,details", [("transfer", {"roles": ["sales"]}), ("departure", {})])
def test_live_people_change_blocks_same_identity(platform, created_proof, kind, details):
    client, _ = platform
    actor_id = lookup(client, created_proof)["command"]["actor_id"]
    path = f"/api/v1/people/staff/{actor_id}"
    operator = {"Authorization": PERSONAS_BY_KEY["hr-operator"].authorization}
    current = client.get(path, headers=operator)
    assert current.status_code == 200
    change = client.post(path + "/changes", headers={
        **operator, "If-Match": current.headers["ETag"], "Idempotency-Key": str(uuid4()),
    }, json={
        "kind": kind, "details": details, "effective_at": "2020-01-01T00:00:00Z", "reason": "合成職權異動",
        "evidence_id": asset(client, "合成人事證據", "hr-operator")["asset_id"],
    })
    assert change.status_code == 201, change.text
    approved = client.post(f"/api/v1/people/changes/{change.json()['id']}/decision", headers={
        "Authorization": PERSONAS_BY_KEY["hr-supervisor"].authorization,
        "If-Match": change.headers["ETag"], "Idempotency-Key": str(uuid4()),
    }, json={"decision": "approve", "reason": "核准合成異動"})
    assert approved.status_code == 200 and approved.json()["state"] == "approved"
    assert lookup(client, created_proof, status=403)["code"] == "AUTHORIZATION_DENIED"


def test_missing_receipt_or_revision_evidence_stays_unknown(platform, created_proof, monkeypatch):
    client, runtime = platform
    proof = created_proof
    accepted = lookup(client, proof)
    actor = PERSONAS_BY_KEY[MARKETING].principal()
    store = runtime.store
    key = (actor.tenant_id, actor.actor_id, f"m14.{CREATE}", proof["idempotency_key"])
    receipt = store._receipts[key]
    current = store._aggregates[actor.tenant_id, MATERIAL, UUID(proof["aggregate_id"])]
    for state in (current.state, receipt.result.response):
        with monkeypatch.context() as change:
            change.delitem(state["versions"][0], "revision_sha256")
            assert lookup(client, proof) == UNKNOWN
    with monkeypatch.context() as change:
        change.setattr(receipt, "result", replace(receipt.result, event_ids=()))
        assert lookup(client, proof) == UNKNOWN
    with monkeypatch.context() as change:
        change.delitem(store._receipts, key)
        assert lookup(client, proof) == UNKNOWN
    assert lookup(client, proof) == accepted
