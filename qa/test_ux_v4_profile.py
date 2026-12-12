"""Executable UX v4 acceptance probes for registration, Profile and Customer 360.

These cases exercise the composed FastAPI application and its synthetic
providers.  They do not claim a real LegendFlow connection; the scope is the
local adapter contract and authorization behaviour required before one exists.
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import seed_app
from longhao_platform.synthetic_world import existing_world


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

    response = client.get(f"/api/v1/customers/{member_a['customer_id']}/360", headers=auth("cms-operator"))
    assert response.status_code == 200
    payload = response.json()
    assert payload["customer"]["id"] == member_a["customer_id"]
    sections = {row["source"]: row for row in payload["sources"]}
    assert set(sections) == {"contracts", "profile", "portfolios", "signals", "opportunities", "services", "finance"}
    assert all(row["source_status"] == "available" for row in sections.values())
    assert sections["contracts"]["items"] and sections["profile"]["items"] and sections["portfolios"]["items"]
    assert sections["signals"]["items"] and sections["opportunities"]["items"] and sections["services"]["items"]
    assert sections["finance"]["items"]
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
    "persona",
    [
        "cms-supervisor",
        "kyc-reviewer",
        "suitability-reviewer",
        "contract-operator",
        "contract-supervisor",
        "company-acceptor",
        "finance-operator",
        "finance-checker",
        "internal-auditor",
        "platform-admin",
    ],
)
def test_customer_360_honors_each_published_purpose_bound_staff_reader(seeded_profile_app, persona):
    _, app, summary = seeded_profile_app
    customer_id = summary["customers"][0]["customer_id"]

    response = TestClient(app).get(f"/api/v1/customers/{customer_id}/360", headers=auth(persona))

    assert response.status_code == 200
    assert response.json()["customer"]["id"] == customer_id


def _asset(client: TestClient, customer_id: str, label: str, content: str) -> dict[str, str]:
    response = client.post(
        "/internal/platform/world/assets",
        json={"label": label, "customer_id": customer_id, "content": content, "classification": "customer_confidential"},
        headers=auth("cms-operator"),
    )
    assert response.status_code == 201
    return response.json()


def _registration(
    customer_id: str,
    registration_id: str,
    version: int,
    state: str,
    *,
    answer: dict[str, str] | None = None,
    attachment: dict[str, str] | None = None,
    readable: bool = True,
    bad_answer_hash: bool = False,
) -> dict[str, object]:
    body: dict[str, object] = {
        "event_id": str(uuid4()),
        "registration_id": registration_id,
        "customer_id": customer_id,
        "event_version": version,
        "submission_state": state,
        "occurred_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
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
    customer_id = summary["customers"][0]["customer_id"]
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
        request = _registration(customer_id, registration_id, version, state, **kwargs)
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

    correction = client.post(
        f"/api/v1/legendflow/registrations/{registration_id}/correction-requests",
        json={"requested_fields": ["risk_tolerance"], "reason_code": "answer_hash_mismatch"},
        headers={**auth("cms-operator"), "Idempotency-Key": "ux4-correction-001", "If-Match": '"4"'},
    )
    assert correction.status_code == 202
    correction_id = correction.json()["id"]

    world = existing_world(runtime)
    state = world.modules["M01"].repository.snapshot()
    originals = state.registrations[(world.tenant_id, registration_id, 3)]
    assert originals.answer_sha256 == answer["sha256"]
    assert len([row for (tenant, rid, _), row in state.registrations.items() if tenant == world.tenant_id and rid == registration_id]) == 4
    assert state.correction_requests[(world.tenant_id, correction_id)].status == "sent"
    adapter = world.service("M01", "correction_adapter")
    assert correction_id in adapter.requests
    assert adapter.requests[correction_id]["original_answers_version"] == "questionnaire-v4"
    assert any(row.action == "m01.receive_legendflow_registration" and row.result == "succeeded" for row in state.audit_events)
