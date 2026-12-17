"""UC-06 through the normal FastAPI routers, with synthetic files and principals."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, iso, provision_signer_eligibility, publish_research
from longhao_platform.synthetic_world import existing_world, latest_event
from longhao_platform.types import utc_now
from modules.report_signature.ports import QualifiedCredential

API = "/api/v1"


def auth(persona: str) -> dict[str, str]:
    return {"Authorization": PERSONAS_BY_KEY[persona].authorization}


@pytest.fixture
def platform(monkeypatch):
    # The Decision Inbox adapter is durable outside tests; keeping its state in
    # memory makes this UC-06 handoff probe independent of previous runs.
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        assert runtime.readiness()[1]["broken_modules"] == []
        yield client, existing_world(runtime)


class CandidateReady(Exception):
    pass


class CandidateSeeder(Seeder):
    def call(self, persona, method, path, body=None, **kwargs):
        if path == "/reports" and method == "POST":
            raise CandidateReady()
        return super().call(persona, method, path, body, **kwargs)


def make_case(client, world, *, instrument="2330", signed=False):
    seed = Seeder(client, world) if signed else CandidateSeeder(client, world)
    if signed:
        published = publish_research(seed, instrument=instrument)
        case_id, candidate_id = published["review_case_id"], published["candidate_id"]
    else:
        with pytest.raises(CandidateReady):
            publish_research(seed, instrument=instrument)
        row = latest_event(world, "research.candidate_validated")["payload"]
        case_id, candidate_id = row["review_case_id"], row["candidate_id"]
        published = None
    normal = f"{API}/review-cases/{case_id}"
    case = client.get(normal, headers=auth("analyst"))
    assert case.status_code == 200
    assigned = client.post(normal + "/assignment", headers={
        **auth("research-supervisor"), "If-Match": case.headers["etag"], "Idempotency-Key": f"assign:{case_id}",
    }, json={"assignee_id": str(PERSONAS_BY_KEY["analyst"].id), "reason_code": "ux4_research_fixture"})
    assert assigned.status_code == 200
    return normal, case_id, candidate_id, published


def workspace(client, path, actor="analyst", **params):
    return client.get(path + "/research-workbench", params=params, headers=auth(actor))


def upload(client, path, snapshot, content, *, base=None, key=None, actor="analyst", filename="研究修訂.md", instrument="2330"):
    body = {
        "filename": filename, "content": content, "change_summary": "補入估值假設與風險來源",
        "signal_text": "合成草案：待覆核後再確認適用範圍",
    }
    if base:
        body["base_version_id"] = base
    if snapshot.json()["report"] is None:
        body.update(title="合成研究工作項目", instrument={"market": "TWSE", "instrument_code": instrument, "instrument_type": "equity"})
    return client.post(path + "/research-versions", json=body, headers={
        **auth(actor), "Idempotency-Key": key or f"upload:{uuid4()}", "If-Match": snapshot.headers["etag"],
    })


def review(client, path, version, disposition, *, actor="analyst-reviewer", kind="professional", ready=True, key=None, headers=None):
    return client.post(path + f"/research-versions/{version['id']}/review", json={
        "disposition": disposition, "review_type": kind, "note": "合成覆核：已逐項核對文件及研究依據",
        "checklist": {"source_confirmed": ready, "figures_confirmed": ready, "risks_confirmed": ready},
    }, headers={
        **(headers or auth(actor)), "Idempotency-Key": key or f"review:{uuid4()}", "If-Match": f'"{version["version"]}"',
    })


def decision_mock(world, case_id, candidate_id):
    now = utc_now()
    port_view = {
        "id": str(uuid4()), "tenant_id": world.tenant_id, "review_case_id": case_id, "candidate_id": candidate_id,
        "state": "handed_off", "conflict_pending": False, "linked_research": None,
        "event": {
            "event_id": str(uuid4()), "payload_sha256": sha256(b"synthetic-decision").hexdigest(),
            "portfolio": {"kind": "model", "portfolio_ref": "MODEL-SYN-01"},
            "instrument": {"market": "TWSE", "instrument_code": "2330"},
            "data_at": iso(now - timedelta(hours=2)), "decided_at": iso(now - timedelta(hours=1)),
        },
    }

    class DecisionCaseRead:
        def get_case_for_review(self, tenant_id, review_case_id):
            return port_view if (tenant_id, review_case_id) == (world.tenant_id, case_id) else None

    world.modules["M05"].services["decision_research_read"] = DecisionCaseRead()
    return port_view


def decision_handoff(client):
    cases = client.get(f"{API}/decision-cases", params={"portfolio_kind": "model"}, headers=auth("analyst"))
    assert cases.status_code == 200
    case_id = cases.json()["items"][0]["id"]
    record = client.get(f"{API}/decision-cases/{case_id}", headers=auth("analyst"))
    assert record.status_code == 200

    def act(current, action, actor, key, **fields):
        response = client.post(f"{API}/decision-cases/{case_id}/actions", headers={
            **auth(actor), "If-Match": current.headers["etag"], "Idempotency-Key": key,
        }, json={"action": action, "reason": "UC-06 Decision handoff", **fields})
        assert response.status_code == 200, response.json()
        return response

    taken = act(record, "take", "analyst", "research-workbench-take")
    handed = act(taken, "supplement", "analyst", "research-workbench-supplement")
    assigned = act(
        handed, "assign_research", "research-supervisor", "research-workbench-assign",
        analyst_id=str(PERSONAS_BY_KEY["analyst"].id),
    )
    return assigned.json()


def test_frame05_reads_the_actual_decision_handoff(platform):
    client, _world = platform
    decision = decision_handoff(client)
    response = workspace(client, f"{API}/review-cases/{decision['review_case_id']}")
    assert response.status_code == 200, response.json()
    assert response.json()["candidate_id"] == decision["candidate_id"]
    assert response.json()["decision"]["id"] == decision["id"]
    assert response.json()["decision"]["event_id"] == decision["event"]["event_id"]


def test_research_scope_rebuilds_a_formal_signed_and_auto_published_bundle(platform):
    """UC-06/07: Decision → reviewed draft → exact signing package → one publication."""
    client, world = platform
    publish_decision(client, world, decision_handoff(client), "SYNTHETIC_RESEARCH")


def publish_decision(client, world, decision, service_code):
    case_id = decision["review_case_id"]
    repo = world.modules["M08"].repository
    previous = set(repo.snapshot().publications)
    instrument = decision["event"]["instrument"]["instrument_code"]
    path = f"{API}/review-cases/{decision['review_case_id']}"
    initial = workspace(client, path)
    assert initial.status_code == 200, initial.text
    uploaded = upload(client, path, initial, "決策研究原稿：確認配置與風險。", key=f"decision-draft-{case_id}", instrument=instrument)
    assert uploaded.status_code == 201, uploaded.text
    draft = uploaded.json()["versions"][0]
    professional = review(client, path, draft, "approve", key=f"decision-draft-professional-{case_id}")
    compliance = review(
        client, path, professional.json()["versions"][0], "approve", actor="compliance-reviewer", kind="compliance",
        key=f"decision-draft-compliance-{case_id}",
    )
    reviewed = compliance.json()
    draft = reviewed["versions"][0]
    now = utc_now()
    scope_body = {
        "action": "entry", "rationale": "依已覆核研究與決策事件建立合成建議。",
        "signal_text": f"【{instrument}】此為已確認之對客訊號，請依適用受眾規則閱覽。",
        "template_version": "ux4-formal-signal-v1",
        "audience_policy": {
            "policy_id": str(uuid4()), "policy_version": "audience-ux4-v1",
            "service_codes": [service_code], "restriction_policy_version": "restriction-ux4-v1",
        },
        "valid_from": iso(now), "valid_until": iso(now + timedelta(days=30)),
    }
    scoped = client.post(path + f"/research-versions/{draft['id']}/publication-scope", json=scope_body, headers={
        **auth("analyst"), "If-Match": compliance.headers["etag"], "Idempotency-Key": f"decision-publication-scope-{case_id}",
    })
    assert scoped.status_code == 201, scoped.json()
    formal, intake = scoped.json()["versions"]
    assert not formal["publication_scope_pending"] and intake["publication_scope_pending"]
    assert formal["decision_scope"]["event_id"] == decision["event"]["event_id"]
    assert formal["decision_scope"]["portfolio_ref"] == decision["event"]["portfolio"]["portfolio_ref"]
    assert len(formal["recommendation_version_ids"]) == 1 and formal["reviews"] == []
    replayed = client.post(path + f"/research-versions/{draft['id']}/publication-scope", json=scope_body, headers={
        **auth("analyst"), "If-Match": compliance.headers["etag"], "Idempotency-Key": f"decision-publication-scope-{case_id}",
    })
    assert replayed.status_code == 201 and replayed.headers["idempotency-replayed"] == "true"
    assert replayed.json() == scoped.json()

    exact = client.get(f"{API}/report-versions/{formal['id']}", headers=auth("analyst"))
    assert exact.status_code == 200 and exact.json()["decision_scope"] == formal["decision_scope"]
    stored_formal = world.modules["M07"].repository.snapshot().versions[(world.tenant_id, formal["id"])]
    assert stored_formal.bundle_manifest["decision_scope"] == formal["decision_scope"]
    assert stored_formal.channel_texts[0]["body"] == scope_body["signal_text"]

    # Scope confirmation is material: old draft approvals cannot authorize the
    # new exact message/audience package.  It must receive fresh reviews.
    formal_professional = review(client, path, formal, "approve", key=f"formal-professional-{case_id}")
    formal_compliance = review(
        client, path, formal_professional.json()["versions"][0], "approve", actor="compliance-reviewer", kind="compliance",
        key=f"formal-compliance-{case_id}",
    )
    formal = formal_compliance.json()["versions"][0]
    frozen = client.post(f"{API}/report-versions/{formal['id']}/freeze", json={
        "report_content_sha256": formal["report_content_sha256"],
        "bundle_manifest_sha256": formal["bundle_manifest_sha256"],
        "required_review_ids": [row["id"] for row in formal["reviews"]], "canonicalization": "RFC8785",
    }, headers={**auth("analyst"), "If-Match": f'"{formal["version"]}"', "Idempotency-Key": f"formal-freeze-{case_id}"})
    assert frozen.status_code == 200, frozen.json()

    signer_id = str(PERSONAS_BY_KEY["analyst-signer"].id)
    credential_id = str(uuid4())
    world.service("M07", "qualifications").register(
        world.tenant_id, signer_id, credential_id,
        QualifiedCredential(credential_id, signer_id, "analyst_report", utc_now() + timedelta(days=365), f"subject:{signer_id}"),
    )
    approvals = provision_signer_eligibility(Seeder(client, world), credential_id)
    assert len(approvals) == 3
    signed_session = client.post(f"{API}/report-versions/{formal['id']}/signature", json={
        "report_content_sha256": formal["report_content_sha256"],
        "bundle_manifest_sha256": formal["bundle_manifest_sha256"], "credential_id": credential_id,
        "required_review_ids": [row["id"] for row in formal["reviews"]], "signing_intent_confirmed": True,
    }, headers={**auth("analyst-signer"), "If-Match": frozen.headers["etag"], "Idempotency-Key": f"formal-sign-{case_id}"})
    assert signed_session.status_code == 202, signed_session.json()
    signature = signed_session.json()
    portfolio = decision["event"]["portfolio"]
    owner = portfolio["owner_ref"] if portfolio["kind"] == "member" else None
    classification = "customer_confidential" if owner else "research_confidential"
    signed_asset = world.register_asset("formal signed report", classification=classification,
                                        customer_id=owner, asset_id=str(uuid4()))
    verification = world.register_asset("formal signature verification", classification=classification,
                                       customer_id=owner, asset_id=str(uuid4()))
    callback = client.post(f"{API}/webhooks/analyst-signatures", json={
        "event_id": str(uuid4()), "signature_request_id": signature["id"],
        "provider_session_ref": signature["provider_session_ref"], "report_version_id": formal["id"],
        "report_content_sha256": formal["report_content_sha256"], "bundle_manifest_sha256": formal["bundle_manifest_sha256"],
        "verification_result": "verified", "signed_asset_id": signed_asset.asset_id,
        "signed_file_sha256": signed_asset.sha256, "signer_subject_ref": f"subject:{signer_id}",
        "signed_at": iso(utc_now()), "verification_evidence_asset_id": verification.asset_id,
    }, headers={
        **auth("signature-adapter"), **Seeder(client, world).webhook_headers("m07-signature-provider", signature="valid"),
        "Idempotency-Key": f"formal-signature-verified-{case_id}",
    })
    assert callback.status_code == 202, callback.json()
    world.tick()
    publications = world.modules["M08"].repository.snapshot().publications
    added, = set(publications) - previous
    assert previous <= set(publications)
    assert [publications[added].recommendation_version_id] == formal["recommendation_version_ids"]
    world.tick()
    assert set(repo.snapshot().publications) == previous | {added}
    return formal


def test_frame05_download_edit_compare_and_independent_reviews(platform):
    client, world = platform
    path, case_id, candidate_id, _ = make_case(client, world)
    origin = decision_mock(world, case_id, candidate_id)
    initial = workspace(client, path)
    assert initial.status_code == 200, initial.json()
    assert initial.json()["decision"]["event_sha256"] == origin["event"]["payload_sha256"]
    assert initial.json()["versions"] == [] and initial.json()["allowed_upload"]
    source = initial.json()["source_artifact"]
    original = client.get(path + f"/research-artifacts/{source['id']}", headers=auth("analyst"))
    assert original.status_code == 200 and original.headers["content-disposition"].startswith("attachment;")
    assert sha256(original.content).hexdigest() == source["sha256"]
    assert upload(client, path, initial, "研究原稿", instrument="9999").status_code == 422

    text_v1 = "## 結論\n| 配置 | 5% |\n估值 120，風險中等。\r\n"
    created = upload(client, path, initial, text_v1, key="first-upload-stable")
    assert created.status_code == 201, created.json()
    v1 = created.json()["versions"][0]
    assert v1["version_number"] == 1 and v1["publication_scope_pending"]
    assert v1["artifact"]["sha256"] == sha256(text_v1.encode()).hexdigest()
    replayed = upload(client, path, initial, text_v1, key="first-upload-stable")
    assert replayed.headers["idempotency-replayed"] == "true" and replayed.json() == created.json()
    assert upload(client, path, initial, text_v1 + "其他內容", key="first-upload-stable").status_code == 409

    missing = review(client, path, v1, "approve", ready=False)
    assert missing.status_code == 422
    needs = review(client, path, v1, "request_evidence", ready=False)
    assert needs.status_code == 201, needs.json()
    assert needs.json()["versions"][0]["state"] == "changes_requested"
    v1 = needs.json()["versions"][0]
    returned = review(client, path, v1, "return", ready=False)
    assert returned.status_code == 201 and returned.json()["versions"][0]["reviews"][-1]["disposition"] == "return"
    v1 = returned.json()["versions"][0]
    rejected = review(client, path, v1, "reject", ready=False)
    assert rejected.status_code == 201 and rejected.json()["versions"][0]["reviews"][-1]["decision"] == "reject"

    ready = workspace(client, path)
    unchanged = upload(client, path, ready, text_v1, base=v1["id"], filename="重新選擇.md")
    assert unchanged.status_code == 409, unchanged.json()
    assert unchanged.json()["code"] == "RESEARCH_UNCHANGED"

    text_v2 = "## 結論\n| 配置 | 8% |\n估值 145，補入流動性風險與證據。"
    uploaded = upload(client, path, ready, text_v2, base=v1["id"])
    assert uploaded.status_code == 201, uploaded.json()
    v2, previous = uploaded.json()["versions"]
    assert v2["version_number"] == 2 and v2["reviews"] == []
    assert previous["id"] == v1["id"]
    prior_bytes = client.get(path + f"/research-artifacts/{previous['artifact']['id']}", headers=auth("analyst"))
    assert prior_bytes.content == text_v1.encode()
    assert client.get(path + f"/research-artifacts/{v2['artifact']['id']}", headers=auth("analyst")).content == text_v2.encode()
    diff = uploaded.json()["comparison"]
    assert diff["before_sha256"] == previous["artifact"]["sha256"]
    assert previous["artifact"]["sha256"] == v1["artifact"]["sha256"]
    assert diff["after_sha256"] == v2["artifact"]["sha256"] == sha256(text_v2.encode()).hexdigest()
    assert any(row["changed_numbers"] and row["classification"] == "table" for row in diff["lines"])
    assert upload(client, path, ready, "重送過時版本", base=v1["id"]).status_code == 412
    assert review(client, path, previous, "approve").status_code == 412
    assert workspace(client, path, version_id=v1["id"]).json()["allowed_reviews"] == []

    professional = review(client, path, v2, "approve", key="exact-professional-review")
    assert professional.status_code == 201, professional.json()
    dup = review(client, path, v2, "approve", key="exact-professional-review")
    assert dup.headers["idempotency-replayed"] == "true"
    compliance = review(client, path, professional.json()["versions"][0], "approve",
                        actor="compliance-reviewer", kind="compliance")
    assert compliance.status_code == 201
    final_version = compliance.json()["versions"][0]
    assert [row["review_type"] for row in final_version["reviews"]] == ["professional", "compliance"]
    assert len({row["reviewer_id"] for row in final_version["reviews"]}) == 2

    original_route = f"{API}/report-versions/{v2['id']}"
    formal = client.get(original_route, headers=auth("analyst"))
    assert formal.status_code == 200 and formal.json()["report_content_sha256"] == v2["artifact"]["sha256"]
    assert "freeze_report_version" not in formal.json()["allowed_actions"]
    blocked = client.post(original_route + "/freeze", headers={
        **auth("analyst"), "If-Match": formal.headers["etag"], "Idempotency-Key": "pending-audience-freeze",
    }, json={"report_content_sha256": formal.json()["report_content_sha256"],
             "bundle_manifest_sha256": formal.json()["bundle_manifest_sha256"],
             "required_review_ids": [row["id"] for row in final_version["reviews"]], "canonicalization": "RFC8785"})
    assert blocked.status_code == 409 and blocked.json()["code"] == "research_publication_scope_pending"
    assert world.modules["M07"].repository.snapshot().signature_requests == {}
    assert world.modules["M08"].repository.snapshot().publications == {}


def test_asset_and_review_abac_self_review_and_source_isolation(platform, monkeypatch):
    client, world = platform
    path, case_id, candidate_id, _ = make_case(client, world)
    origin = decision_mock(world, case_id, candidate_id)
    initial = workspace(client, path)
    assert workspace(client, path, "analyst-2").status_code == 404
    assert workspace(client, path, "platform-admin").status_code == 403
    assert upload(client, path, initial, "允許文字", filename="../../fake.txt").status_code == 422
    assert upload(client, path, initial, "允許文字", filename="undocumented.docx").status_code == 422
    v1 = upload(client, path, initial, "合成文件").json()["versions"][0]
    assert review(client, path, v1, "approve", actor="compliance-reviewer").status_code == 403

    author = PERSONAS_BY_KEY["analyst"].principal()
    cross_tenant = replace(author, tenant_id=uuid4())
    multi_role = replace(author, roles=author.roles | {"analyst_reviewer"})

    class SpecialAuthenticator(SyntheticAuthenticator):
        def authenticate(self, request):
            marker = request.headers.get("authorization")
            if marker == "qa-foreign-tenant":
                return cross_tenant
            if marker == "qa-author-with-review-role":
                return multi_role
            return super().authenticate(request)

    monkeypatch.setattr(client.app.state.runtime, "authenticator", SpecialAuthenticator())
    assert client.get(path + "/research-workbench", headers={"Authorization": "qa-foreign-tenant"}).status_code == 404
    assert review(client, path, v1, "approve", headers={"Authorization": "qa-author-with-review-role"}).status_code == 403
    unrelated = world.register_asset("other case research", classification="research_confidential")
    assert client.get(path + f"/research-artifacts/{unrelated.asset_id}", headers=auth("analyst")).status_code == 404
    origin["conflict_pending"] = True
    blocked = workspace(client, path)
    assert blocked.json()["source_needs_attention"] and not blocked.json()["allowed_upload"]
    assert review(client, path, v1, "approve").status_code == 409


def test_revising_existing_signed_version_keeps_original_signature_and_publication(platform):
    client, world = platform
    path, _, _, published = make_case(client, world, signed=True)
    original = workspace(client, path)
    v1 = original.json()["versions"][0]
    assert v1["id"] == published["report_version_id"] and v1["state"] == "signed"
    amended = upload(client, path, original, "另存新稿，原發布應保持可查。", base=v1["id"])
    assert amended.status_code == 201, amended.json()
    v2, intact = amended.json()["versions"]
    assert v2["publication_scope_pending"] and intact["state"] == "signed" and intact["id"] == v1["id"]
    receipt = client.get(f"{API}/publications/{published['publication_id']}", headers=auth("analyst"))
    assert receipt.status_code == 200 and receipt.json()["report_version_id"] == v1["id"]
