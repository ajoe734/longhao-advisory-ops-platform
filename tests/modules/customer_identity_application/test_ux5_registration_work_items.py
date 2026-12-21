"""Exercise runtime discovery, normal shell reads and M01 with synthetic identities."""
from dataclasses import replace
import json
from uuid import uuid4

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_profile import (
    _asset, _create_linked_customer, _register_legendflow_proof, _registration, auth,
)

WORK = "/api/v1/work-items"
LIST = "/api/v1/legendflow/registrations"
OPERATOR = "cms-operator"
READERS = (OPERATOR, "cms-supervisor", "kyc-reviewer", "suitability-reviewer",
           "internal-auditor", "platform-admin")


def receive(client, proof, customer, rid, version=1, state="submitted"):
    answer = _asset(client, customer, "synthetic", f"synthetic answers {version}") if state == "submitted" else None
    body = _registration(rid, version, state, proof_ref=proof, customer_id=customer, answer=answer)
    for _ in range(2):
        response = client.post("/api/v1/webhooks/legendflow/registrations", json=body,
                               headers={**auth("legendflow-adapter"), "Idempotency-Key": str(uuid4())})
        assert response.status_code == 202, response.text
    return body


def setup_customer(runtime, client):
    proof = _register_legendflow_proof(runtime, subject="work", email="work@synthetic.invalid")
    return proof, _create_linked_customer(client, proof)


def transcript():
    runtime = PlatformRuntime.bootstrap()
    world = existing_world(runtime)
    repo = world.modules["M01"].repository
    with TestClient(create_app(runtime)) as client:
        proof, customer = setup_customer(runtime, client)
        rid = str(uuid4())
        event = receive(client, proof, customer, rid)
        before = repo.snapshot()
        records = {}
        for actor in READERS:
            def read(path, **headers):
                response = client.get(path, headers={**auth(actor), **headers})
                assert response.status_code == 200, response.text
                assert response.headers["cache-control"] == "no-store"
                return response.json()

            work = read(WORK)
            matches = [item for item in work["items"] if rid in item["open_path"]]
            assert len(matches) == 1, "the same registration should be reachable exactly once from My Work"
            item = matches[0]
            assert item["open_path"] == f"/customers/{customer}?registration={rid}&version=1"
            assert item["status"] != "completed" and item["due_at"] is None
            assert "assigned_to_other" not in item and "tenant_id" not in item
            assert event["answer_sha256"] not in str(item) and event["event_id"] not in str(item)
            context = read(f"/api/v1/customers/{customer}/360")
            page = read(f"{LIST}?customer_id={customer}")
            detail = read(f"{LIST}/{rid}", **{"X-Include-Open-Corrections": "true"})
            assert context["customer"]["id"] == detail["customer_id"] == customer
            assert detail["event_id"] == event["event_id"] and detail["version"] == 1
            assert ("has_open_correction" in page["items"][0]) == (actor == OPERATOR)
            assert ("open_corrections" in detail) == (actor == OPERATOR)
            assert ("request_legendflow_correction" in detail["allowed_actions"]) == (actor == OPERATOR)
            records[actor] = dict(work=work, context=context, page=page, detail=detail)
        after = repo.snapshot()
        reads = after.audit_events[len(before.audit_events):]
        assert sum(row.action == "m01.list_legendflow_registrations" for row in reads) == 2 * len(READERS)
        after.audit_events = before.audit_events
        assert after == before
        return records


def test_work_to_original_by_role_and_replay():
    transcript()


if __name__ == "__main__":
    print(json.dumps(transcript()))
