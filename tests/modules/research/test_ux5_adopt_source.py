"""Synthetic UC06-A through the mounted FastAPI workbench and M07."""
import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from qa.test_ux_v4_research import (
    PERSONAS_BY_KEY, QualifiedCredential, Seeder, auth, decision_mock, iso, make_case, platform,
    provision_signer_eligibility, review, utc_now, workspace,
)


def adoption(snapshot):
    source = snapshot.json().get("adoption")
    return {
        "source_digest": source["digest"] if source else "0" * 64,
        "title": "合成研究", "instrument": {"market": "TWSE", "instrument_code": "2330", "instrument_type": "equity"},
        "signal_text": "維持配置", "risks": "價格波動", "audience": "合成研究訂戶",
        "source_confirmed": True, "recommendation_confirmed": True,
        "risks_confirmed": True, "audience_confirmed": True,
    }


def headers(snapshot):
    return {**auth("analyst"), "If-Match": snapshot.headers["etag"], "Idempotency-Key": "adopt-source-01"}


def test_adoption(platform):
    client, world = platform
    path, _, candidate_id, _ = make_case(client, world)
    before = workspace(client, path)
    assert before.json()["preview"] and before.json()["report"] is None
    url = path + "/research-versions/adopt-source"
    body, request = adoption(before), headers(before)
    result = client.post(url, headers=request, json=body)
    assert result.status_code == 201, result.text
    assert result.json()["preview"] == before.json()["preview"]
    version, = result.json()["versions"]
    assert version["state"] == "draft" and version["publication_scope_pending"]
    assert not version["reviews"] and not result.json()["allowed_publication_scope"]
    state = world.modules["M07"].repository.snapshot()
    stored = state.versions[world.tenant_id, version["id"]]
    assert stored.source_candidate_id == candidate_id
    assert stored.report_asset_id == before.json()["source_artifact"]["id"]
    assert stored.report_content_sha256 == before.json()["source_artifact"]["sha256"]
    projection = before.json()["adoption"]
    assert stored.source_artifact_ref == projection["artifact"]
    note = json.loads(world.assets[stored.evidence_snapshot_asset_ids[0]].content)
    for attachment in projection["attachments"]:
        assert attachment.pop("preview") == world.assets[attachment["id"]].content
    assert note["adoption"] == projection
    assert note["confirmation"]["audience"] == version["adoption"]["audience"] == body["audience"]
    assert note["confirmation"]["risks"] == version["adoption"]["risks"] == body["risks"]
    assert note["actor_id"] == stored.created_by and note["confirmed_at"]
    assert len(state.reports) == len(state.versions) == 1 and not state.outbox
    assert [(row.action, row.aggregate_id) for row in state.audit_events if row.result == "succeeded"] == [
        ("m07.create_report", stored.report_id), ("m07.create_report_version", stored.id),
    ]
    assets = set(world.assets)
    receipt = client.post(url, headers=request, json=body)
    assert receipt.headers["idempotency-replayed"] == "true" and receipt.json() == result.json()
    assert client.post(url, headers=request, json={**body, "audience": "其他受眾"}).status_code == 409
    assert client.post(url, headers={**headers(result), "Idempotency-Key": "adopt-again"}, json=body).status_code == 409
    assert set(world.assets) == assets and world.modules["M07"].repository.snapshot() == state
    returned = review(client, path, version, "request_evidence", ready=False)
    assert returned.json()["versions"][0]["state"] == "changes_requested"
    assert client.post(url, headers=request, json=body).json() == result.json()
    assert workspace(client, path).json()["versions"][0]["state"] == "changes_requested"
    assert not world.modules["M07"].repository.snapshot().signature_requests
    assert not world.modules["M08"].repository.snapshot().publications


def test_stale_or_missing_material_requires_fresh_confirmation(platform, monkeypatch):
    client, world = platform
    path, case_id, candidate_id, _ = make_case(client, world)
    before = workspace(client, path)
    body, request = adoption(before), headers(before)
    url = path + "/research-versions/adopt-source"
    repo = world.modules["M05"].repository
    initial = repo.snapshot()
    candidate = initial.candidates[world.tenant_id, candidate_id]
    for invalid in ({"content": "自行替換"}, {"risks": " "}, {"instrument": None}, {"source_confirmed": "true"},
                    *({key: False} for key in body if key.endswith("_confirmed"))):
        assert client.post(url, headers=request, json={**body, **invalid}).status_code == 422
    assert client.post(url, headers=auth("analyst"), json=body).status_code == 428
    assert client.post(url, headers={**request, "If-Match": '"1"'}, json=body).status_code == 412
    source = before.json()["source_artifact"]["id"]
    attachment = before.json()["adoption"]["attachments"][0]["id"]
    for key in (source, attachment, candidate.validated_snapshot_asset_id):
        with monkeypatch.context() as patch:
            patch.setitem(world.assets, key, replace(world.assets[key], content="竄改"))
            blocked = workspace(client, path).json()
            assert blocked["adoption_blocker"] and "adoption" not in blocked
            assert client.post(url, headers=request, json=body).status_code == 409
    for changes in ({"status": "superseded"}, {"external_version": 2},
                    {"source_available_at": candidate.source_occurred_at + timedelta(hours=1)}):
        repo.atomic(lambda s: s.candidates.update({(world.tenant_id, candidate_id): replace(candidate, **changes)}))
        assert client.post(url, headers=request, json=body).status_code == 409
    repo.atomic(lambda s: s.candidates.update({(world.tenant_id, candidate_id): replace(candidate, version=3)}))
    assert client.post(url, headers=request, json=body).status_code == 409
    assert not world.modules["M07"].repository.snapshot().reports
    fresh = workspace(client, path)
    assert fresh.headers["etag"] == before.headers["etag"]
    assert adoption(fresh)["source_digest"] != body["source_digest"]
    assert client.post(url, headers=headers(fresh), json=adoption(fresh)).status_code == 201


def test_receipt_reauthorizes_before_returning_text(platform, monkeypatch):
    client, world = platform
    path, case_id, candidate_id, _ = make_case(client, world)
    before = workspace(client, path)
    body, request = adoption(before), headers(before)
    url = path + "/research-versions/adopt-source"
    assert client.post(url, headers=request, json=body).status_code == 201
    state = world.modules["M07"].repository.snapshot()
    for role in ("analyst-2", "platform-admin", "analyst-reviewer"):
        denied = client.post(url, headers={**request, **auth(role)}, json=body)
        assert denied.status_code in (403, 404) and before.json()["preview"] not in denied.text
    attachment = before.json()["adoption"]["attachments"][0]["id"]
    with monkeypatch.context() as patch:
        patch.setitem(world.assets, attachment, replace(world.assets[attachment], classification="customer_confidential"))
        denied = client.post(url, headers=request, json=body)
        assert denied.status_code == 409 and before.json()["preview"] not in denied.text
    review_repo = world.modules["M06"].repository
    original = review_repo.snapshot()
    review_repo.atomic(lambda s: setattr(s.cases[world.tenant_id, case_id], "assignee_id", None))
    assert client.post(url, headers=request, json=body).status_code == 404
    review_repo.replace_for_test(original)
    repo = world.modules["M05"].repository
    repo.atomic(lambda s: setattr(s.candidates[world.tenant_id, candidate_id], "customer_distribution_allowed", False))
    for denied in (client.post(url, headers=request, json=body), workspace(client, path),
                   client.get(path + "/research-artifacts/" + before.json()["source_artifact"]["id"], headers=auth("analyst"))):
        assert denied.status_code == 404 and before.json()["preview"] not in denied.text
    assert world.modules["M07"].repository.snapshot() == state


def test_adopted_source_still_needs_exact_reviews_and_signing_authority(platform):
    client, world = platform
    path, case_id, candidate_id, _ = make_case(client, world)
    decision = decision_mock(world, case_id, candidate_id)
    initial = workspace(client, path)
    url = path + "/research-versions/adopt-source"
    body = adoption(initial)
    wrong = {**body, "instrument": {**body["instrument"], "instrument_code": "9999"}}
    assert client.post(url, headers=headers(initial), json=wrong).status_code == 422
    decision["conflict_pending"] = True
    assert client.post(url, headers=headers(initial), json=body).status_code == 409
    decision["conflict_pending"] = False
    created = client.post(url, headers=headers(initial), json=body)
    assert created.status_code == 201
    draft, = created.json()["versions"]

    def approve(version):
        pro = review(client, path, version, "approve")
        assert pro.status_code == 201
        return review(client, path, pro.json()["versions"][0], "approve", actor="compliance-reviewer", kind="compliance")

    def freeze(version):
        return client.post(f"/api/v1/report-versions/{version['id']}/freeze", headers={
            **auth("analyst"), "If-Match": f'"{version["version"]}"', "Idempotency-Key": f"freeze-{version['id']}",
        }, json={
            "report_content_sha256": version["report_content_sha256"],
            "bundle_manifest_sha256": version["bundle_manifest_sha256"], "canonicalization": "RFC8785",
            "required_review_ids": [row["id"] for row in version["reviews"]],
        })

    checked = approve(draft)
    blocked = freeze(checked.json()["versions"][0])
    assert blocked.status_code == 409 and blocked.json()["code"] == "research_publication_scope_pending"
    now = utc_now()
    scoped = client.post(path + f"/research-versions/{draft['id']}/publication-scope", headers={
        **headers(checked), "Idempotency-Key": "adopt-confirm-scope",
    }, json={
        "action": "entry", "rationale": "合成依據", "signal_text": body["signal_text"], "template_version": "syn-v1",
        "audience_policy": {"policy_id": str(uuid4()), "policy_version": "syn-v1",
                            "service_codes": ["SYNTHETIC_RESEARCH"], "restriction_policy_version": "syn-v1"},
        "valid_from": iso(now), "valid_until": iso(now + timedelta(days=1)),
    })
    assert scoped.status_code == 201, scoped.text
    formal, original = scoped.json()["versions"]
    assert formal["artifact"]["id"] == original["artifact"]["id"] == initial.json()["source_artifact"]["id"]
    assert not formal["reviews"] and formal["bundle_manifest_sha256"] != draft["bundle_manifest_sha256"]
    formal = approve(formal).json()["versions"][0]
    frozen = freeze(formal)
    assert frozen.status_code == 200, frozen.text
    credential = str(uuid4())

    def sign(confirmed, key):
        return client.post(f"/api/v1/report-versions/{formal['id']}/signature", headers={
            **auth("analyst-signer"), "If-Match": frozen.headers["etag"], "Idempotency-Key": key,
        }, json={
            "report_content_sha256": formal["report_content_sha256"],
            "bundle_manifest_sha256": formal["bundle_manifest_sha256"], "credential_id": credential,
            "required_review_ids": [row["id"] for row in formal["reviews"]], "signing_intent_confirmed": confirmed,
        })

    denied = sign(True, "missing-qualification")
    assert denied.status_code == 403 and denied.json()["code"] == "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"
    signer = str(PERSONAS_BY_KEY["analyst-signer"].id)
    world.service("M07", "qualifications").register(
        world.tenant_id, signer, credential,
        QualifiedCredential(credential, signer, "analyst_report", utc_now() + timedelta(days=30), f"subject:{signer}"),
    )
    provision_signer_eligibility(Seeder(client, world), credential)
    unconfirmed = sign(False, "missing-intent")
    assert unconfirmed.status_code == 422, unconfirmed.text
    assert not world.modules["M07"].repository.snapshot().signature_requests
    accepted = sign(True, "explicit-signing-intent")
    assert accepted.status_code == 202, accepted.text
    assert len(world.modules["M07"].repository.snapshot().signature_requests) == 1
    assert not world.modules["M08"].repository.snapshot().publications


if __name__ == "__main__":
    # JSON-lines transport for the jsdom test. No sockets or development server.
    import sys
    import pytest
    from contextlib import closing

    with pytest.MonkeyPatch.context() as patch, closing(platform.__wrapped__(patch)) as fixture:
        client, world = next(fixture)
        path, case_id, candidate_id, _ = make_case(client, world)
        print(json.dumps(case_id), flush=True)
        for line in sys.stdin:
            call = json.loads(line)
            if call.get("advance"):
                world.modules["M05"].repository.atomic(
                    lambda s: setattr(s.candidates[world.tenant_id, candidate_id], "version", 3)
                )
            with patch.context() as materials:
                if call.get("missing"):
                    candidate = world.modules["M05"].repository.snapshot().candidates[world.tenant_id, candidate_id]
                    materials.delitem(world.assets, candidate.validated_snapshot_asset_id)
                response = client.request(call["method"], call["url"], content=call.get("body"),
                                          headers={**auth("analyst"), **call.get("headers", {})})
            print(json.dumps({"status": response.status_code, "headers": dict(response.headers),
                              "body": response.text}), flush=True)
