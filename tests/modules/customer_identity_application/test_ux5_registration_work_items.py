"""Exercise runtime discovery, normal shell reads and M01 with synthetic identities."""
from dataclasses import replace
import json
from uuid import uuid4

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.customer_identity_application.domain import ActorContext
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
        detail_path = f"{LIST}/{rid}"
        body = {"requested_fields": ["answers_version"], "reason_code": "請回網站核對問卷日期"}
        posted = client.post(detail_path + "/correction-requests", json=body, headers={
            **auth(OPERATOR), "If-Match": '"1"', "Idempotency-Key": str(uuid4()),
        })
        assert posted.status_code == 202
        correction = posted.json()
        assert correction["state"] == "queued"
        recovered = client.get(detail_path, headers={**auth(OPERATOR), "X-Include-Open-Corrections": "true"}).json()
        original, = recovered["open_corrections"]
        assert original["request"]["id"] == correction["id"] and original["request"]["provider_reference"]
        assert original["original_registration_version"] == 1 and not recovered["allowed_actions"]
        for actor in READERS:
            reopened = client.get(WORK, headers=auth(actor)).json()
            item, = [item for item in reopened["items"] if rid in item["open_path"]]
            assert ("未結更正" in item["reason"]) == (actor == OPERATOR)
            assert correction["id"] not in str(reopened) and body["reason_code"] not in str(reopened)
            if actor == OPERATOR:
                records[actor].update(body=body, correction=correction, recovered=recovered, reopened=reopened)
        state = repo.snapshot()
        assert len(state.correction_requests) == len(state.jobs) == 1
        assert list(world.service("M01", "correction_adapter").requests) == [correction["id"]]
        # This role can keep the customer summary open but cannot read the
        # registration, its queue or the operator's existing correction.
        finance = "finance-operator"
        summary = client.get(f"/api/v1/customers/{customer}/360", headers=auth(finance))
        assert summary.status_code == 200 and summary.json()["customer"]["id"] == customer
        records[finance] = dict(context=summary.json())
        for path in (f"{LIST}?customer_id={customer}", detail_path):
            denied = client.get(path, headers={**auth(finance), "X-Include-Open-Corrections": "true"})
            assert denied.status_code == 403 and correction["id"] not in denied.text
        return records


def test_work_to_original_by_role_and_replay():
    transcript()


def test_work_snapshot_restarts_on_change_and_discards_rows_on_revocation(monkeypatch):
    runtime = PlatformRuntime.bootstrap()
    world = existing_world(runtime)
    service = world.service("M01", "service")
    issuer = runtime.base_authenticator
    issuer._principals = issuer._principals.copy()
    token = auth(OPERATOR)["Authorization"]
    principal = issuer._principals[token]
    app = create_app(runtime)
    with TestClient(app) as client:
        proof, customer = setup_customer(runtime, client)
        first, second = str(uuid4()), str(uuid4())
        receive(client, proof, customer, first)
        receive(client, proof, customer, second, state="sync_failed")
        # Shorten the real page, then change the source between authorized
        # reads. The service still signs, validates and compares every cursor.
        original = service.list_legendflow_registrations
        cursors = []

        def paged(context, **kwargs):
            cursors.append(kwargs.get("cursor"))
            kwargs["limit"] = 1
            result = original(context, **kwargs)
            if len(cursors) == 1:
                service.receive_legendflow_registration(
                    adapter, _registration(first, 2, "unsubmitted", proof_ref=proof, customer_id=customer),
                    idempotency_key=str(uuid4()),
                )
            elif len(cursors) == 5:
                issuer._principals[token] = replace(principal, roles=frozenset({"sales"}))
            return result

        adapter = ActorContext(world.tenant_id, str(uuid4()), frozenset({"legendflow_adapter"}), principal_type="service")
        monkeypatch.setattr(service, "list_legendflow_registrations", paged)
        response = client.get(WORK, headers=auth(OPERATOR))
        assert response.status_code == 200, response.text
        assert [bool(c) for c in cursors] == [False, True, False, True]
        work = {row["work_item_id"]: row for row in response.json()["items"]}
        assert work[f"registration:{first}"]["open_path"].endswith("&version=2")
        assert work[f"registration:{second}"]["status"] == "blocked"
        for actor in (OPERATOR, "sales"):
            denied = client.get(WORK, headers=auth(actor))
            assert denied.status_code == 200 and first not in denied.text and second not in denied.text
        issuer._principals[token] = replace(principal, tenant_id=uuid4())
        foreign = client.get(WORK, headers=auth(OPERATOR))
        assert foreign.status_code == 200 and customer not in foreign.text
        issuer._principals[token] = principal
        repo = world.modules["M01"].repository
        saved = repo.snapshot()
        damaged = repo.snapshot()
        del damaged.registrations[world.tenant_id, first, 2]
        repo.replace_for_test(damaged)
        failed = client.get(WORK, headers=auth(OPERATOR))
        assert failed.status_code == 503 and "items" not in failed.json() and failed.json()["retryable"]
        repo.replace_for_test(saved)
        assert first in client.get(WORK, headers=auth(OPERATOR)).text


def test_linked_receipt_missing_latest_returns_retryable_problem():
    runtime = PlatformRuntime.bootstrap()
    world = existing_world(runtime)
    repo = world.modules["M01"].repository
    with TestClient(create_app(runtime), raise_server_exceptions=False) as client:
        proof, customer = setup_customer(runtime, client)
        rid = str(uuid4())
        receive(client, proof, customer, rid)
        saved = repo.snapshot()
        damaged = repo.snapshot()
        del damaged.registrations[world.tenant_id, rid, 1]
        repo.replace_for_test(damaged)
        supplied = str(uuid4())
        headers = {**auth(OPERATOR), "X-Correlation-Id": supplied}
        missing = client.get(f"{LIST}/{rid}", headers=headers)
        assert missing.status_code == 503
        assert missing.json()["retryable"] and "items" not in missing.json()
        reference = missing.headers["X-Correlation-Id"]
        assert missing.json()["correlation_id"] == reference != supplied
        assert missing.json()["instance"] == f"urn:longhao:correlation:{reference}"
        assert repo.snapshot() == damaged
        repo.replace_for_test(saved)
        recovered = client.get(f"{LIST}/{rid}", headers=headers)
        assert recovered.status_code == 200 and recovered.json()["id"] == rid
        audit, = repo.snapshot().audit_events[len(saved.audit_events):]
        assert (audit.action, audit.aggregate_id) == ("m01.get_legendflow_registration", rid)
        assert len({supplied, reference, recovered.headers["X-Correlation-Id"], audit.correlation_id}) == 4


if __name__ == "__main__":
    print(json.dumps(transcript()))
