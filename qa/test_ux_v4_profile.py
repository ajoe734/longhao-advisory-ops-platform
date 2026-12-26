"""Executable UX v4 acceptance probes for registration, Profile and Customer 360.

These cases exercise the composed FastAPI application and its synthetic
providers.  They do not claim a real LegendFlow connection; the scope is the
local adapter contract and authorization behaviour required before one exists.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import seed_app
from longhao_platform.synthetic_world import existing_world
from modules.customer_identity_application.ports import VerifiedIdentity


def auth(persona: str) -> dict[str, str]:
    return {"Authorization": PERSONAS_BY_KEY[persona].authorization}


@pytest.fixture(scope="module")
def seeded_profile_app():
    runtime = PlatformRuntime.bootstrap()
    app = create_app(runtime)
    return runtime, app, seed_app(app, runtime)


def test_customer_360_joins_all_required_safe_summary_sections_and_rejects_general_or_cross_customer_reads(seeded_profile_app):
    runtime, app, summary = seeded_profile_app
    client = TestClient(app)
    member_a, member_b = summary["customers"]

    response = client.get(f"/api/v1/customers/{member_a['customer_id']}/360", headers=auth("internal-auditor"))
    assert response.status_code == 200
    payload = response.json()
    assert payload["customer"]["id"] == member_a["customer_id"]
    sections = {row["source"]: row for row in payload["sources"]}
    assert set(sections) == {"contracts", "profile", "portfolios", "signals", "opportunities", "services", "finance"}
    assert all(row["source_status"] == "available" for row in sections.values())
    assert sections["contracts"]["items"] and sections["profile"]["items"] and sections["portfolios"]["items"]
    assert sections["signals"]["items"] and sections["opportunities"]["items"] and sections["services"]["items"]
    assert sections["finance"]["items"]
    assert all(row["portfolio_reference"] is None for row in sections["portfolios"]["items"])
    # Safe 360 summaries must not leak raw questionnaire/evidence values.
    assert "answers" not in str(sections["profile"])
    assert "answer_snapshot_asset_id" not in str(sections["profile"])

    assert client.get(f"/api/v1/customers/{member_a['customer_id']}/360", headers=auth("sales")).status_code == 403
    # The Customer 360 is staff-only; a second member cannot enumerate another member's profile.
    denied = client.get(f"/api/v1/customers/{member_a['customer_id']}/360", headers=auth("member-b"))
    assert denied.status_code == 403
    assert member_b["customer_id"] != member_a["customer_id"]
    assert "M01.legendflow_correction" in existing_world(runtime).status()["workers"]


@pytest.mark.parametrize(
    ("persona", "expected_sources"),
    [
        ("cms-supervisor", {"contracts", "profile", "portfolios", "signals", "opportunities", "services"}),
        ("kyc-reviewer", {"profile"}),
        ("suitability-reviewer", {"profile"}),
        ("contract-operator", {"contracts", "portfolios"}),
        ("contract-supervisor", {"contracts", "portfolios"}),
        ("company-acceptor", {"contracts", "portfolios"}),
        ("finance-operator", {"contracts", "finance"}),
        ("finance-checker", {"contracts", "finance"}),
        ("internal-auditor", {"contracts", "profile", "portfolios", "signals", "opportunities", "services", "finance"}),
        # The synthetic platform administrator also has internal_auditor for
        # fixture auditing.  A standalone platform_admin receives no sections.
        ("platform-admin", {"contracts", "profile", "portfolios", "signals", "opportunities", "services", "finance"}),
    ],
)
def test_customer_360_honors_each_published_purpose_bound_staff_reader(seeded_profile_app, persona, expected_sources):
    _, app, summary = seeded_profile_app
    customer_id = summary["customers"][0]["customer_id"]

    response = TestClient(app).get(f"/api/v1/customers/{customer_id}/360", headers=auth(persona))

    assert response.status_code == 200
    assert response.json()["customer"]["id"] == customer_id
    assert {row["source"] for row in response.json()["sources"]} == expected_sources


def _asset(client: TestClient, customer_id: str, label: str, content: str) -> dict[str, str]:
    response = client.post(
        "/internal/platform/world/assets",
        json={"label": label, "customer_id": customer_id, "content": content, "classification": "customer_confidential"},
        headers=auth("cms-operator"),
    )
    assert response.status_code == 201
    return response.json()


def _register_legendflow_proof(runtime: PlatformRuntime, *, subject: str, email: str) -> str:
    proof_ref = str(uuid4())
    provider = existing_world(runtime).service("M01", "identity_provider")
    provider.register(
        proof_ref,
        VerifiedIdentity(
            provider="legendflow",
            subject=subject,
            issuer="https://legendflow.example.invalid",
            audience="longhao-ops",
            verified_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            assurance_level="high",
            display_name="合成 LegendFlow 註冊者",
            email=email,
            phone="+886900000001",
        ),
    )
    return proof_ref


def _create_linked_customer(client: TestClient, proof_ref: str) -> str:
    response = client.post(
        "/api/v1/customers",
        json={"external_system": "legendflow", "verified_identity_proof_ref": proof_ref},
        headers={**auth("cms-operator"), "Idempotency-Key": f"ux4-create-{uuid4()}"},
    )
    assert response.status_code == 201
    return response.json()["id"]


def _registration(
    registration_id: str,
    version: int,
    state: str,
    *,
    proof_ref: str,
    customer_id: str | None = None,
    answer: dict[str, str] | None = None,
    attachment: dict[str, str] | None = None,
    readable: bool = True,
    bad_answer_hash: bool = False,
) -> dict[str, object]:
    body: dict[str, object] = {
        "event_id": str(uuid4()),
        "registration_id": registration_id,
        "verified_identity_proof_ref": proof_ref,
        "event_version": version,
        "submission_state": state,
        "occurred_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    if customer_id is not None:
        body["customer_id"] = customer_id
    if state == "sync_failed":
        body["reason_code"] = "legendflow_timeout"
    if state == "submitted":
        assert answer is not None
        body.update({
            "answers_version": f"questionnaire-v{version}",
            "answer_snapshot_asset_id": answer["asset_id"],
            "answer_sha256": "a" * 64 if bad_answer_hash else answer["sha256"],
            "attachments": [] if attachment is None else [{
                "asset_id": attachment["asset_id"], "attachment_version": version,
                "sha256": attachment["sha256"], "media_type": "application/pdf", "readable": readable,
            }],
            "consents": [],
        })
    return body


def test_legendflow_registration_replay_distinguishes_all_exception_states_and_returns_correction_without_overwriting_original_answers(seeded_profile_app):
    runtime, app, summary = seeded_profile_app
    client = TestClient(app)
    proof_ref = _register_legendflow_proof(runtime, subject="ux4-state-machine", email="ux4-state-machine@synthetic.invalid")
    customer_id = _create_linked_customer(client, proof_ref)
    answer = _asset(client, customer_id, "LegendFlow answer version", "synthetic original questionnaire answers")
    attachment = _asset(client, customer_id, "LegendFlow attachment version", "synthetic attachment")
    registration_id = str(uuid4())

    responses = []
    for version, state, kwargs in [
        (1, "unsubmitted", {}),
        (2, "sync_failed", {}),
        (3, "submitted", {"answer": answer, "attachment": attachment, "readable": False}),
        (4, "submitted", {"answer": answer, "attachment": attachment, "bad_answer_hash": True}),
    ]:
        request = _registration(registration_id, version, state, proof_ref=proof_ref, customer_id=customer_id, **kwargs)
        response = client.post(
            "/api/v1/webhooks/legendflow/registrations",
            json=request,
            headers={**auth("legendflow-adapter"), "Idempotency-Key": f"ux4-registration-{version}"},
        )
        assert response.status_code == 202
        responses.append(response.json()["state"])
    assert responses == ["unsubmitted", "sync_failed", "attachment_unreadable", "data_inconsistent"]

    latest = client.get(f"/api/v1/legendflow/registrations/{registration_id}", headers=auth("cms-operator"))
    assert latest.status_code == 200
    assert latest.headers["etag"] == '"4"'
    assert latest.json()["state"] == "data_inconsistent"
    assert latest.json()["answer_sha256"] == "a" * 64

    def request_correction(key: str, etag: str):
        return client.post(
            f"/api/v1/legendflow/registrations/{registration_id}/correction-requests",
            json={"requested_fields": ["risk_tolerance"], "reason_code": "answer_hash_mismatch"},
            headers={**auth("cms-operator"), "Idempotency-Key": key, "If-Match": etag},
        )

    # UC-01-B: a hash mismatch may be a sync fault, so the customer is not asked until the source is known to be damaged.
    world = existing_world(runtime)
    before = world.modules["M01"].repository.snapshot()
    notices = dict(world.service("M01", "correction_adapter").requests)
    refused = request_correction("ux4-correction-early", latest.headers["etag"])
    assert (refused.status_code, refused.json()["code"]) == (409, "source_check_required")
    after = world.modules["M01"].repository.snapshot()
    assert after.correction_requests == before.correction_requests
    assert not [row for row in after.correction_requests.values() if row.registration_id == registration_id]
    assert after.jobs == before.jobs
    assert world.service("M01", "correction_adapter").requests == notices

    investigation = client.post(
        f"/api/v1/legendflow/registrations/{registration_id}/sync-investigations",
        json={"reason_code": "answer_hash_mismatch"},
        headers={**auth("cms-operator"), "Idempotency-Key": "ux4-investigation-001", "If-Match": latest.headers["etag"]},
    )
    assert investigation.status_code == 201
    resolved = client.post(
        f"/api/v1/legendflow/sync-investigations/{investigation.json()['id']}/resolution",
        json={"outcome": "source_damaged", "reason_code": "source_confirmed_damaged"},
        headers={**auth("platform-admin"), "Idempotency-Key": "ux4-investigation-002", "If-Match": investigation.headers["etag"]},
    )
    assert resolved.status_code == 200

    current = client.get(f"/api/v1/legendflow/registrations/{registration_id}", headers=auth("cms-operator"))
    correction = request_correction("ux4-correction-001", current.headers["etag"])
    assert correction.status_code == 202
    correction_id = correction.json()["id"]

    state = world.modules["M01"].repository.snapshot()
    originals = state.registrations[(world.tenant_id, registration_id, 3)]
    assert originals.answer_sha256 == answer["sha256"]
    assert len([row for (tenant, rid, _), row in state.registrations.items() if tenant == world.tenant_id and rid == registration_id]) == 4
    assert state.correction_requests[(world.tenant_id, correction_id)].status == "sent"
    adapter = world.service("M01", "correction_adapter")
    assert correction_id in adapter.requests
    assert adapter.requests[correction_id]["original_answers_version"] == "questionnaire-v4"
    assert any(row.action == "m01.receive_legendflow_registration" and row.result == "succeeded" for row in state.audit_events)


def test_verified_legendflow_ingress_creates_one_customer_replays_safely_and_routes_contact_duplicates_to_human_review(seeded_profile_app):
    runtime, app, _ = seeded_profile_app
    client = TestClient(app)
    world = existing_world(runtime)
    before = world.modules["M01"].repository.snapshot()

    first_proof = _register_legendflow_proof(runtime, subject="ux4-new-subject-a", email="ux4-duplicate@synthetic.invalid")
    request = _registration(str(uuid4()), 1, "unsubmitted", proof_ref=first_proof)
    first = client.post(
        "/api/v1/webhooks/legendflow/registrations",
        json=request,
        headers={**auth("legendflow-adapter"), "Idempotency-Key": "ux4-new-registration-001"},
    )
    assert first.status_code == 202
    created_customer_id = first.json()["customer_id"]
    after_first = world.modules["M01"].repository.snapshot()
    assert len(after_first.customers) == len(before.customers) + 1

    replay = client.post(
        "/api/v1/webhooks/legendflow/registrations",
        json=request,
        headers={**auth("legendflow-adapter"), "Idempotency-Key": "ux4-new-registration-002"},
    )
    assert replay.status_code == 202
    assert replay.json()["customer_id"] == created_customer_id
    after_replay = world.modules["M01"].repository.snapshot()
    assert len(after_replay.customers) == len(after_first.customers)

    duplicate_proof = _register_legendflow_proof(runtime, subject="ux4-new-subject-b", email="ux4-duplicate@synthetic.invalid")
    duplicate = client.post(
        "/api/v1/webhooks/legendflow/registrations",
        json=_registration(str(uuid4()), 1, "unsubmitted", proof_ref=duplicate_proof),
        headers={**auth("legendflow-adapter"), "Idempotency-Key": "ux4-new-registration-003"},
    )
    assert duplicate.status_code == 202
    after_duplicate = world.modules["M01"].repository.snapshot()
    assert any(
        case.status == "proposed" and {case.source_customer_id, case.target_customer_id} == {created_customer_id, duplicate.json()["customer_id"]}
        for case in after_duplicate.merge_cases.values()
    )
    duplicate_receipt = client.get(f"/api/v1/legendflow/registrations/{duplicate.json()['id']}", headers=auth("cms-operator"))
    assert duplicate_receipt.status_code == 200
    assert duplicate_receipt.json()["duplicate_review_case_ids"]
    assert not after_duplicate.aliases

    unlinked_proof = _register_legendflow_proof(runtime, subject="ux4-unlinked-subject", email="ux4-unlinked@synthetic.invalid")
    rejected = client.post(
        "/api/v1/webhooks/legendflow/registrations",
        json=_registration(str(uuid4()), 1, "unsubmitted", proof_ref=unlinked_proof, customer_id=created_customer_id),
        headers={**auth("legendflow-adapter"), "Idempotency-Key": "ux4-new-registration-004"},
    )
    assert rejected.status_code == 409
    assert rejected.json()["code"] == "registration_identity_not_linked"
