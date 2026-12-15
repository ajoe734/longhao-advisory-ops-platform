"""S01.2 recovery through the mounted API, M01 transactions and the real worker."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from conftest import NOW, PROOF_A, PROOF_C, TENANT
from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.customer_identity_application.domain import ActorContext, utc_now
from modules.customer_identity_application.http import M01Controller
from qa.test_ux_v4_profile import (
    _asset, _create_linked_customer, _register_legendflow_proof, _registration, auth,
)
from workers.tasks.customer_identity_application.tasks import (
    LegendFlowCorrectionWorker, LocalLegendFlowCorrectionAdapter, TaskRunner, UnknownExternalResult,
)


INCLUDE = {"X-Include-Open-Corrections": "true"}
BODY = {"requested_fields": ["answers_version"], "reason_code": "請回網站確認合成問卷日期"}
KEY = "synthetic-correction-001"


def test_new_session_reads_original_worker_receipt_on_the_mounted_route():
    runtime = PlatformRuntime.bootstrap()
    app = create_app(runtime)
    registration_id = str(uuid4())
    path = f"/api/v1/legendflow/registrations/{registration_id}"
    with TestClient(app) as client:
        proof = _register_legendflow_proof(runtime, subject="ux5-recovery", email="ux5@example.invalid")
        customer = _create_linked_customer(client, proof)
        asset = _asset(client, customer, "UX5", "synthetic answers")
        ingress = client.post(
            "/api/v1/webhooks/legendflow/registrations",
            headers={**auth("legendflow-adapter"), "Idempotency-Key": "ux5-ingress-001"},
            json=_registration(registration_id, 1, "submitted", proof_ref=proof, customer_id=customer, answer=asset),
        )
        assert ingress.status_code == 202
        first = client.get(path, headers=auth("cms-operator"))
        assert first.status_code == 200 and "open_corrections" not in first.json()
        posted = client.post(
            path + "/correction-requests", json=BODY,
            headers={**auth("cms-operator"), "If-Match": first.headers["ETag"], "Idempotency-Key": KEY},
        )
        assert posted.status_code == 202 and posted.json()["state"] == "queued"
    world = existing_world(runtime)
    request_id = posted.json()["id"]
    original = world.modules["M01"].repository.snapshot().correction_requests[world.tenant_id, request_id]
    assert original.status == "sent" and original.provider_reference
    with TestClient(app) as new_session:
        response = new_session.get(path, headers={**auth("cms-operator"), **INCLUDE})
        assert response.status_code == 200 and response.headers["etag"] == '"1"'
        assert "open_corrections" in response.json(), "fresh GET lost the confirmed notification"
        [item] = response.json()["open_corrections"]
        assert item["request"] == original.to_api()
        assert item["original_registration_version"] == 1
        assert item["job_id"] and not response.json()["allowed_actions"]
        for role in ("cms-supervisor", "kyc-reviewer", "internal-auditor"):
            limited = new_session.get(path, headers={**auth(role), **INCLUDE})
            assert limited.status_code == 200 and "open_corrections" not in limited.json()
            assert request_id not in limited.text and original.provider_reference not in limited.text
        assert new_session.get(path, headers={**auth("sales"), **INCLUDE}).status_code == 403
        assert new_session.get(path, headers=INCLUDE).status_code == 401
    assert list(world.service("M01", "correction_adapter").requests) == [request_id]


def register(controller, rid, version=1, proof=PROOF_A):
    adapter = ActorContext(TENANT, str(uuid4()), frozenset({"legendflow_adapter"}), principal_type="service")
    return controller.handle(
        "receive_legendflow_registration", adapter, headers={"Idempotency-Key": str(uuid4())},
        body={"event_id": str(uuid4()), "registration_id": rid, "event_version": version,
              "verified_identity_proof_ref": proof, "occurred_at": NOW.isoformat(), "submission_state": "submitted",
              "answers_version": f"Q-{version}", "answer_snapshot_asset_id": proof, "answer_sha256": "a" * 64},
    )


@pytest.fixture
def receipt(m01):
    controller = M01Controller(m01["service"])
    rid = str(uuid4())
    assert register(controller, rid).status == 202

    def read(actor, registration_id=rid):
        return controller.handle("get_legendflow_registration", actor, path={"registration_id": registration_id},
                                 headers=INCLUDE)

    def post(actor, key=KEY, body=BODY, version=1):
        return controller.handle("request_legendflow_correction", actor, path={"registration_id": rid},
                                 headers={"Idempotency-Key": key, "If-Match": f'"{version}"'}, body=body)
    return controller, rid, read, post


def test_another_operator_replays_only_the_read_and_new_version_does_not_close(m01, operator, receipt):
    controller, rid, read, post = receipt
    peer = replace(operator, actor_id=str(uuid4()))
    first = post(operator)
    assert first.status == 202
    repo = m01["repository"]
    [job] = repo.snapshot().jobs.values()
    assert read(peer).body["open_corrections"] == [
        {"request": first.body, "original_registration_version": 1, "job_id": job.id},
    ]
    assert "request_legendflow_correction" not in read(operator).body["allowed_actions"]
    assert post(peer).status == 409
    assert post(operator, key="another-valid-key").body["code"] == "correction_already_open"
    assert post(operator, body={**BODY, "reason_code": "其他內容"}).body["code"] == "idempotency_conflict"
    assert register(controller, rid, 2).status == 202
    assert post(operator, key="stale-key").status == 412
    assert post(peer, key="current-key", version=2).status == 409
    adapter = LocalLegendFlowCorrectionAdapter()
    worker = LegendFlowCorrectionWorker(repo, adapter)
    assert worker.run_once("first").processed == 1
    replay = post(operator)
    assert replay.body == first.body and replay.headers["Idempotency-Replayed"] == "true"
    current = read(peer).body
    assert current["answers_version"] == "Q-2" and current["allowed_actions"] == []
    [entry] = current["open_corrections"]
    assert entry["original_registration_version"] == 1 and entry["job_id"] == job.id
    result = entry["request"]
    assert result["id"] == first.body["id"] and result["original_answers_version"] == "Q-1"
    assert result["state"] == "sent" and result["provider_reference"] == f"synthetic-legendflow-correction:{result['id']}"
    assert worker.run_once("second").processed == 0
    state = repo.snapshot()
    assert len(state.correction_requests) == len(state.jobs) == len(adapter.requests) == 1
    assert len([e for e in state.audit_events if e.action == "m01.request_legendflow_correction"
                and e.result == "succeeded"]) == 1
    assert len([key for key in state.idempotency if key[2] == "request_legendflow_correction"]) == 1


def test_tenant_role_subject_and_replay_authorization(m01, operator, receipt):
    controller, rid, read, post = receipt
    sent = post(operator)
    assert sent.status == 202
    assert LegendFlowCorrectionWorker(m01["repository"], LocalLegendFlowCorrectionAdapter()).run_once("one").processed == 1
    for actor, status in [
        (replace(operator, tenant_id=str(uuid4())), 404),
        (replace(operator, roles=frozenset({"sales"})), 403),
        (replace(operator, principal_type="service"), 403),
        (replace(operator, principal_type="customer"), 403),
        (replace(operator, roles=frozenset({"cms_supervisor"})), 200),
    ]:
        view = read(actor)
        assert view.status == status
        assert "open_corrections" not in view.body and sent.body["id"] not in str(view.body)
        assert BODY["reason_code"] not in str(view.body)
        assert post(actor).status == (404 if status == 404 else 403)
    for proof in (PROOF_A, PROOF_C):
        other = str(uuid4())
        assert register(controller, other, proof=proof).status == 202
        assert read(operator, other).body["open_corrections"] == []
    assert register(controller, rid, 2, PROOF_C).status == 409
    assert read(operator).body["open_corrections"][0]["request"]["id"] == sent.body["id"]


def test_competing_commands_commit_one_job_or_roll_back_with_audit(m01, operator, receipt, monkeypatch):
    _, _, _, post = receipt
    repo = m01["repository"]
    before = repo.snapshot()

    def fail_audit(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(m01["service"], "_audit", fail_audit)
        with pytest.raises(RuntimeError, match="audit unavailable"):
            post(operator)
    assert repo.snapshot() == before
    peer = replace(operator, actor_id=str(uuid4()))
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(post, [operator, peer]))
    assert sorted(r.status for r in responses) == [202, 409]
    state = repo.snapshot()
    assert len(state.jobs) == len(state.correction_requests) == 1
    assert state.outbox == before.outbox


def test_general_runner_does_not_claim_correction_job(m01, operator, receipt):
    _, _, _, post = receipt
    assert post(operator).status == 202
    assert TaskRunner(m01["repository"]).lease("unrelated") == []


@pytest.mark.parametrize("failure", ["lost", "timeout", "blank", "expired_lease"])
def test_ambiguous_dispatch_only_looks_up_original_job(m01, operator, receipt, failure):
    _, _, read, post = receipt
    correction_id = post(operator).body["id"]
    repo = m01["repository"]
    calls = []
    lookups = []

    class Adapter:
        reference = None

        def request_correction(self, payload):
            calls.append(payload["correction_request_id"])
            if failure == "lost":
                raise UnknownExternalResult("unconfirmed-provider-id")
            if failure == "timeout":
                raise TimeoutError
            return "  "

        def lookup_correction(self, request_id):
            lookups.append(request_id)
            return self.reference

    adapter = Adapter()
    worker = LegendFlowCorrectionWorker(repo, adapter)
    if failure == "expired_lease":
        repo.atomic(lambda s: worker._lease(s, "crashed", 1))
        repo.atomic(lambda s: setattr(next(iter(s.jobs.values())), "lease_until", utc_now() - timedelta(seconds=1)))
    assert worker.run_once("dispatch").processed == 0
    [pending] = read(operator).body["open_corrections"]
    assert pending["request"]["state"] in {"retry", "manual_recovery"}
    assert pending["request"]["provider_reference"] is None
    assert post(operator, key="do-not-resend").status == 409
    assert read(operator).body["open_corrections"] == [pending]
    adapter.reference = "synthetic-confirmed-original"
    repo.atomic(lambda s: setattr(next(iter(s.jobs.values())), "next_attempt_at", None))
    assert worker.run_once("lookup").processed == 1
    assert worker.run_once("later").processed == 0
    [confirmed] = read(operator).body["open_corrections"]
    assert confirmed["request"]["id"] == correction_id
    assert confirmed["request"]["state"] == "sent"
    assert confirmed["request"]["provider_reference"] == adapter.reference
    assert confirmed["job_id"] == pending["job_id"]
    assert calls == ([] if failure == "expired_lease" else [correction_id])
    assert lookups and set(lookups) == {correction_id}


def test_unconfirmed_lookup_exhaustion_is_not_another_send(m01, operator, receipt):
    _, _, read, post = receipt
    request_id = post(operator).body["id"]
    adapter = LocalLegendFlowCorrectionAdapter()
    adapter.failure_mode = "timeout"
    repo = m01["repository"]
    worker = LegendFlowCorrectionWorker(repo, adapter)
    assert worker.run_once("first").retried == 1
    adapter.failure_mode = None
    [job] = repo.snapshot().jobs.values()
    for attempt in range(2, job.max_attempts + 1):
        repo.atomic(lambda s: setattr(s.jobs[TENANT, job.id], "next_attempt_at", None))
        result = worker.run_once("lookup")
        assert result.processed == 0
        assert result.dead_lettered == int(attempt == job.max_attempts)
    assert worker.run_once("after-limit").processed == 0
    [item] = read(operator).body["open_corrections"]
    assert item["job_id"] == job.id and item["request"]["id"] == request_id
    assert item["request"]["state"] == "manual_recovery" and item["request"]["provider_reference"] is None
    assert post(operator, key="new-key-after-limit").status == 409
    assert adapter.requests == {}


def test_preexisting_duplicate_requests_are_not_collapsed_or_assigned_to_latest_version(m01, operator, receipt):
    controller, rid, read, post = receipt
    first_id = post(operator).body["id"]
    repo = m01["repository"]
    assert LegendFlowCorrectionWorker(repo, LocalLegendFlowCorrectionAdapter()).run_once("first").processed == 1
    before = repo.snapshot()
    first = before.correction_requests[TENANT, first_id]
    # Historical records could predate the source-version field and uniqueness guard.
    old_id = str(uuid4())
    before.correction_requests[TENANT, old_id] = replace(
        first, id=old_id, created_at=first.created_at - timedelta(seconds=1),
        original_registration_version=None, provider_reference="synthetic-older-reference",
    )
    repo.replace_for_test(before)
    assert register(controller, rid, 2).status == 202
    older, newer = read(operator).body["open_corrections"]
    assert older["request"]["id"] == old_id and older["request"]["provider_reference"] == "synthetic-older-reference"
    assert older["job_id"] is None and older["original_registration_version"] is None
    assert newer["request"]["id"] == first_id and newer["request"]["provider_reference"] == first.provider_reference
    assert newer["original_registration_version"] == 1
    assert len(repo.snapshot().jobs) == 1
