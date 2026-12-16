"""UX5-PROFILE W01 checks through M01's registration ingress and read service."""
from dataclasses import replace
from uuid import UUID, uuid4

from conftest import NOW, PROOF_A, PROOF_C, TENANT
from modules.customer_identity_application.domain import ActorContext


OTHER_TENANT = str(UUID(int=100))
FIRST, SECOND, THIRD = (str(UUID(int=n)) for n in (1, 2, 3))


def receive(m01, registration_id, version=1, *, tenant=TENANT, proof=PROOF_A, state="submitted", **fields):
    adapter = ActorContext(tenant, str(uuid4()), frozenset({"legendflow_adapter"}), principal_type="service")
    body = {
        "event_id": str(uuid4()), "registration_id": registration_id, "event_version": version,
        "verified_identity_proof_ref": proof, "submission_state": state, "occurred_at": NOW.isoformat(),
    }
    if state == "submitted":
        body.update(answers_version="Q-1", answer_snapshot_asset_id=proof, answer_sha256="a" * 64)
    response = m01["service"].receive_legendflow_registration(
        adapter, {**body, **fields}, idempotency_key=str(uuid4()),
    )
    assert response.status == 202
    return response.data


def test_list_discovers_latest_receipts_without_knowing_an_id(m01, operator):
    service = m01["service"]
    second = receive(m01, SECOND, proof=PROOF_C)
    receive(m01, FIRST, state="unsubmitted")
    latest = receive(m01, FIRST, 2)
    foreign = receive(m01, FIRST, tenant=OTHER_TENANT, state="sync_failed")
    receive(m01, THIRD, tenant=OTHER_TENANT, state="unsubmitted")

    detail = service.get_legendflow_registration(operator, FIRST)
    assert detail.data["event_id"] == latest["event_id"] and detail.etag == '"2"'
    assert "items" not in detail.data
    page = service.list_legendflow_registrations(operator).data
    assert [(row["id"], row["version"], row["event_id"]) for row in page["items"]] == [
        (FIRST, 2, latest["event_id"]), (SECOND, 1, second["event_id"]),
    ]
    assert page["next_cursor"] is None
    other = service.list_legendflow_registrations(replace(operator, tenant_id=OTHER_TENANT)).data
    assert [row["id"] for row in other["items"]] == [FIRST, THIRD]
    assert other["items"][0]["event_id"] == foreign["event_id"]
