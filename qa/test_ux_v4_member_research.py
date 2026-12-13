"""UC-10 through the actual decision, assignment and research routers."""
from dataclasses import replace
from uuid import uuid4

import pytest

from longhao_platform.app import SyntheticAuthenticator
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.decision.synthetic import SyntheticMemberPortfolioLookup
from qa.test_ux_v4_decision import action, platform, sample_case
from qa.test_ux_v4_research import API, auth, review, upload, workspace


@pytest.fixture
def member_case(platform):
    client, world = platform
    opened = action(client, sample_case(client, "member"), "take")
    received = action(client, opened, "supplement")
    path = f"{API}/review-cases/{received.json()['review_case_id']}"
    for role in ("analyst", "analyst-reviewer", "compliance-reviewer"):
        assert workspace(client, path, role).status_code == 404
    assigned = action(client, received, "assign_research", actor="research-supervisor",
                      analyst_id=str(PERSONAS_BY_KEY["analyst"].id))
    assert assigned.status_code == 200
    initial = workspace(client, path)
    assert initial.status_code == 200, initial.text
    instrument = assigned.json()["event"]["instrument"]["instrument_code"]

    def submit():
        return upload(client, path, initial, "會員合成研究", instrument=instrument, key="member-draft")

    created = submit()
    assert created.status_code == 201, created.text
    assert submit().headers["idempotency-replayed"] == "true"
    draft = created.json()["versions"][0]
    return client, world, path, assigned.json(), created, draft, submit


def test_assigned_member_revision_and_tenant(member_case, monkeypatch):
    client, world, path, case, first, draft, submit = member_case
    url = path + "/research-artifacts/" + draft["artifact"]["id"]
    assert client.get(url, headers=auth("analyst")).text == "會員合成研究"
    assert client.get(url, headers=auth("analyst-2")).status_code == 404
    assert workspace(client, path, "analyst-2").status_code == 404
    assert not world.service("M07", "review_cases").exists(world.tenant_id, case["review_case_id"])
    assert not world.service("M07", "candidates").exists(world.tenant_id, case["candidate_id"])
    assert upload(client, path, first, "錯版", base=str(uuid4())).status_code == 409
    revised = upload(client, path, first, "修正版", base=draft["id"])
    assert revised.status_code == 201 and len(revised.json()["versions"]) == 2
    assert review(client, path, draft, "approve").status_code == 412
    assert upload(client, path, first, "舊版", base=draft["id"]).status_code == 412

    class ForeignTenant(SyntheticAuthenticator):
        def authenticate(self, request):
            return replace(super().authenticate(request), tenant_id=uuid4())

    monkeypatch.setattr(client.app.state.runtime, "authenticator", ForeignTenant())
    assert workspace(client, path).status_code == 404
    assert client.get(url, headers=auth("analyst")).status_code == 404
    assert submit().status_code == 404


def test_member_rechecks_authority_and_evidence_before_replay(member_case, monkeypatch):
    client, world, path, case, first, draft, submit = member_case
    inbox = client.app.state.runtime.decision_inbox
    intake = inbox.intake
    portfolio = case["event"]["portfolio"]["portfolio_ref"]
    pair = world.tenant_id, portfolio
    binding = intake._member_lookup.lookup(*pair)
    url = path + "/research-artifacts/" + draft["artifact"]["id"]

    def approve():
        return review(client, path, draft, "approve", key="member-review")

    assert approve().status_code == 201
    assert approve().headers["idempotency-replayed"] == "true"

    def denied():
        assert workspace(client, path).status_code == 404
        assert client.get(url, headers=auth("analyst")).status_code == 404
        assert submit().status_code == 404
        assert approve().status_code == 404
        assert upload(client, path, first, "禁止修訂", base=draft["id"]).status_code == 404

    for records in ((), (replace(binding, customer_id=str(uuid4())),),
                    (replace(binding, authorization_active=False),),
                    (replace(binding, entitlement_active=False),),
                    (replace(binding, profile_version=binding.profile_version + 1),)):
        with monkeypatch.context() as patch:
            patch.setattr(intake, "_member_lookup", SyntheticMemberPortfolioLookup(records))
            denied()
    with monkeypatch.context() as patch:
        reviewer = str(PERSONAS_BY_KEY["analyst-reviewer"].id)
        patch.setitem(intake._member_research_grants, pair, intake._member_research_grants[pair] - {reviewer})
        assert approve().status_code == 404
        assert workspace(client, path, "analyst-reviewer").status_code == 404
        assert workspace(client, path).status_code == 200

    state = world.modules["M07"].repository.snapshot()
    version = state.versions[world.tenant_id, draft["id"]]
    for asset_id in (first.json()["source_artifact"]["id"], case["event"]["evidence"][0]["asset_id"],
                     version.report_asset_id, version.bundle_manifest_asset_id, *version.evidence_snapshot_asset_ids,
                     *(r.checklist_result_asset_id for r in state.reviews.values())):
        original = world.assets[asset_id]
        assert original.customer_id == binding.customer_id
        assert original.classification == "customer_confidential"
        for changed in (replace(original, customer_id=str(uuid4())), replace(original, content="替換內容")):
            with monkeypatch.context() as patch:
                patch.setitem(world.assets, asset_id, changed)
                denied()
    assert workspace(client, path).status_code == 200


def test_direct_m07_reads_require_member_assignment_and_current_binding(member_case, monkeypatch):
    """The formal report router must enforce the same policy as the workbench."""
    client, world, path, case, first, draft, submit = member_case
    report = f"{API}/reports/{first.json()['report']['id']}"
    endpoints = [report, report + "/versions", f"{API}/report-versions/{draft['id']}"]

    def statuses(actor):
        return [client.get(url, headers=auth(actor)).status_code for url in endpoints]

    assert statuses("analyst") == [200, 200, 200]
    unassigned = statuses("analyst-2")
    intake = client.app.state.runtime.decision_inbox.intake
    monkeypatch.setattr(intake, "_member_lookup", SyntheticMemberPortfolioLookup(()))
    assert workspace(client, path).status_code == 404
    revoked = statuses("analyst")
    assert all(code in (403, 404) for code in unassigned + revoked), (unassigned, revoked)


def test_direct_commands_and_owned_history(member_case, monkeypatch):
    client, world, path, case, first, draft, submit = member_case
    repo = world.modules["M07"].repository
    tenant = world.tenant_id
    url = f"{API}/report-versions/{draft['id']}"
    assert review(client, path, draft, "approve").status_code == 201
    before = repo.snapshot()
    version = before.versions[tenant, draft["id"]]
    checklist, = before.reviews.values()
    data = version.to_api([])
    create = {key: data[key] for key in (
        "source_candidate_id", "source_artifact_ref", "report_asset_id", "report_content_sha256",
        "recommendation_version_ids", "channel_texts", "audience_policy", "valid_from", "valid_until",
    )}
    create["evidence_snapshot_asset_ids"] = version.evidence_snapshot_asset_ids
    approve = {key: getattr(checklist, key) for key in (
        "review_type", "decision", "reason_code", "report_content_sha256", "bundle_manifest_sha256",
        "checklist_result_asset_id",
    )}
    approve["review_policy_version"] = version.review_policy_version
    commands = [(f"{API}/reports/{version.report_id}/versions", create, "analyst-2", "create_report_version"),
                (url + "/reviews", approve, "analyst-reviewer", "record_report_review")]

    def denied():
        for target, body, actor, operation in commands:
            original, = [key for _, _, op, key in before.idempotency if op == operation]
            for key in (original, str(uuid4())):
                response = client.post(target, json=body, headers={
                    **auth(actor), "If-Match": '"2"', "Idempotency-Key": key,
                })
                assert response.status_code == 404, response.text
        assert client.get(url, headers=auth("analyst")).status_code == 404

    class ForeignTenant(SyntheticAuthenticator):
        def authenticate(self, request):
            return replace(super().authenticate(request), tenant_id=uuid4())

    with monkeypatch.context() as patch:
        patch.setattr(client.app.state.runtime, "authenticator", ForeignTenant())
        denied()
    with monkeypatch.context() as patch:
        patch.delitem(world.modules["M05"].services, "decision_research_read")
        denied()
    for key in (version.report_asset_id, checklist.checklist_result_asset_id, version.bundle_manifest_asset_id):
        with monkeypatch.context() as patch:
            patch.setitem(world.assets, key, replace(world.assets[key], customer_id=str(uuid4())))
            denied()
    after = repo.snapshot()
    assert (after.versions, after.reviews, after.outbox, after.idempotency) == (
        before.versions, before.reviews, before.outbox, before.idempotency,
    )


def test_member_signing_rechecks_before_provider_and_receipt(platform, monkeypatch):
    from qa.test_ux_v4_research import publish_decision

    client, world = platform
    opened = action(client, sample_case(client, "member"), "take")
    received = action(client, opened, "supplement")
    assigned = action(client, received, "assign_research", actor="research-supervisor",
                      analyst_id=str(PERSONAS_BY_KEY["analyst"].id)).json()
    intake = client.app.state.runtime.decision_inbox.intake
    pair = world.tenant_id, assigned["event"]["portfolio"]["portfolio_ref"]
    grants = intake._member_research_grants
    signer = f"m07:{PERSONAS_BY_KEY['analyst-signer'].id}"
    provider = world.service("M07", "signature_provider")
    repo = world.modules["M07"].repository
    post = client.post
    checked = []

    def effects():
        state = repo.snapshot()
        return (dict(provider._sessions), state.versions, state.signatures, state.signature_requests,
                state.idempotency, state.outbox, world.modules["M08"].repository.snapshot().publications)

    def probe(url, **kwargs):
        step = url.split("/")[-1]
        if step not in {"freeze", "signature", "analyst-signatures"}:
            return post(url, **kwargs)
        checked.append(step)

        def revoked():
            before = effects()
            with monkeypatch.context() as patch:
                patch.setattr(intake, "_member_lookup", SyntheticMemberPortfolioLookup(()))
                assert post(url, **kwargs).status_code == 404
            if step != "freeze":
                with monkeypatch.context() as patch:
                    assert signer in grants[pair]
                    patch.setitem(grants, pair, grants[pair] - {signer})
                    assert post(url, **kwargs).status_code == 404
            if step == "analyst-signatures":
                with monkeypatch.context() as patch:
                    key = kwargs["json"]["signed_asset_id"]
                    patch.setitem(world.assets, key, replace(world.assets[key], customer_id=str(uuid4())))
                    assert post(url, **kwargs).status_code == 404
            assert effects() == before

        revoked()
        result = post(url, **kwargs)
        assert result.status_code in (200, 202), result.text
        revoked()
        before = effects()
        replay = post(url, **kwargs)
        assert replay.headers["idempotency-replayed"] == "true" and replay.json() == result.json()
        assert effects() == before
        return result

    monkeypatch.setattr(client, "post", probe)
    publish_decision(client, world, assigned, "SYNTHETIC_RESEARCH")
    assert checked == ["freeze", "signature", "analyst-signatures"]
    assert len(provider._sessions) == 1
