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
