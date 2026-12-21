"""BUS-20-03. Query the current signer's exact M07 version through the mounted API."""
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder
from modules.report_signature.domain import DependencyUnavailableError
from modules.report_signature.ports import QualifiedCredential
from qa.test_ux_v4_decision import action, platform, sample_case
from qa.test_ux_v4_people import (
    SIGNER, approved, change_work, decide, frozen_report, iso, people, propose, report_version,
    request_signature, signing_ready, staff, work,
)
from qa.test_ux_v4_research import publish_decision
from tests.modules.people.test_ux5_effective_authority import (
    PROXY, ROLE, TICK, at, no_business_change, qualified_proxy, scope,
)
from tests.modules.report_signature.conftest import incoming

WORK = "/api/v1/people/work-items"
SUPERVISOR = "research-supervisor"


def query(seed, version, actor=SIGNER, *, status=200):
    response = seed.client.get(WORK, params={"report_version_id": version},
                               headers={"Authorization": PERSONAS_BY_KEY[actor].authorization})
    assert response.status_code == status, response.text
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    if status != 200:
        assert "signing_qualification" not in body and "items" not in body
        return body["code"]
    assert set(body) == {"items", "policy", "signing_qualification"}
    assert body["items"] == []
    return body["signing_qualification"]


def test_only_own_verified_credential_for_the_requested_version(people):
    _, seed = people
    version, content, etag = frozen_report(seed)
    frozen_report(seed, instrument="0050", title="另一份合成報告")
    expiry = seed.now + timedelta(days=5)
    signing_ready(seed, content["credential_id"], credential_until=expiry)
    assigned = change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)
    assert assigned.body["expires_at"] != iso(expiry)
    assert "signing_qualification" not in assigned.body
    assert len(seed.call(SIGNER, "GET", "/people/work-items").body["items"]) == 2
    assert "signing_qualification" not in work(seed, SIGNER, version)
    assert query(seed, version) == {
        "tenant_id": seed.world.tenant_id, "actor_id": seed.actor(SIGNER),
        "report_version_id": version, "report_revision": int(etag.strip('"')),
        "qualified": True, "blocking_reason": None,
        "credential_id": content["credential_id"], "valid_until": iso(expiry),
        "service_scope": {"role": "analyst_signer", "purpose": "analyst_report",
                          "classification": "research_confidential", "resource_id": version},
    }


def test_no_client_claims_other_people_or_tenant_lookup(people):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    headers = {"Authorization": PERSONAS_BY_KEY[SIGNER].authorization}
    with no_business_change(runtime, seed, version):
        for actor in ("analyst", PROXY, SUPERVISOR, "hr-supervisor", "platform-admin", "member-a", "signature-adapter"):
            query(seed, version, actor, status=403)
        assert query(seed, str(uuid4()), status=404) == "PEOPLE_WORK_NOT_FOUND"
        url = f"{WORK}?report_version_id={version}"
        for claims, status in [
            ({}, 401), ({"Authorization": "Bearer synthetic-other-analyst-signer"}, 403),
            ({**headers, "X-Tenant-Id": seed.world.tenant_id}, 400),
        ]:
            denied = seed.client.get(url, headers=claims)
            assert denied.status_code == status
            assert version not in denied.text and content["credential_id"] not in denied.text
        for suffix in ("report_version_id=", "report_version_id=bad", "actor_id=" + seed.actor(SIGNER),
                       f"report_version_id={version}&report_version_id={version}",
                       f"report_version_id={version}&credential_id={content['credential_id']}",
                       f"report_version_id={version}&qualified=true",
                       f"report_version_id={version}&staff_id={seed.actor(PROXY)}"):
            response = seed.client.get(f"{WORK}?{suffix}", headers=headers)
            assert response.status_code == 422 and "items" not in response.json()
            assert content["credential_id"] not in response.text


def test_unverified_returned_and_expired_require_new_evidence(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(hours=1)
    details = {"credential_id": content["credential_id"], "valid_until": iso(end)}
    missing = "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"

    def rejected(reason):
        with no_business_change(runtime, seed, version):
            assert query(seed, version, status=403) == reason
            assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == reason

    pending = propose(seed, "qualification", details)
    rejected(missing)
    returned = decide(seed, pending, outcome="return")
    rejected(missing)
    approved(seed, "qualification", details)
    rejected("PEOPLE_TRAINING_EXPIRED_OR_MISSING")
    approved(seed, "training", {"course_code": "analyst_report", "valid_until": iso(end + timedelta(hours=1))})
    rejected("PEOPLE_ACCESS_REVIEW_MISSING")
    approved(seed, "review", {"review_due_at": iso(end + timedelta(hours=2))})
    at(runtime, seed, end - TICK)
    assert query(seed, version)["valid_until"] == iso(end)
    at(runtime, seed, end)
    rejected(missing)
    approved(seed, "qualification", {**details, "valid_until": iso(end + timedelta(days=1))})
    assert query(seed, version)["qualified"]
    assert staff(seed).body["history"][0] == returned.body
    at(runtime, seed, end + timedelta(hours=1))
    rejected("PEOPLE_TRAINING_EXPIRED_OR_MISSING")
    approved(seed, "training", {"course_code": "analyst_report", "valid_until": iso(end + timedelta(days=1))})
    assert query(seed, version)["qualified"]
    at(runtime, seed, end + timedelta(hours=2))
    rejected("PEOPLE_ACCESS_REVIEW_EXPIRED")


def test_registry_rejection_outage_and_recovery_do_not_create_a_session(people, monkeypatch):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    registry = seed.service("M07", "qualifications")
    tenant, actor = seed.world.tenant_id, seed.actor(SIGNER)
    first = "00000000-0000-4000-8000-000000000001"
    signing_ready(seed, first)
    unverified = {"qualified": False, "blocking_reason": "credential_unverified"}
    with no_business_change(runtime, seed, version):
        for owner, purpose, days in ((seed.actor(PROXY), "analyst_report", 1),
                                     (actor, "another_scope", 1), (actor, "analyst_report", -1)):
            registry.register(tenant, owner, first, QualifiedCredential(
                first, owner, purpose, seed.now + timedelta(days=days), "private-provider-reference",
            ))
            assert query(seed, version) == unverified
            refused = request_signature(seed, version, {**content, "credential_id": first}, etag, expected=(403,))
            assert refused.body["code"] == "qualification_invalid"

    second = content["credential_id"]
    approved(seed, "qualification", {"credential_id": second, "valid_until": iso(seed.now + timedelta(days=10))})
    expiry = seed.now + timedelta(hours=2)
    registry.register(tenant, actor, second, QualifiedCredential(second, actor, "analyst_report", expiry, "private"))
    with no_business_change(runtime, seed, version):
        ready = query(seed, version)
        assert ready["credential_id"] == second and ready["valid_until"] == iso(expiry)

        def unavailable(*_args):
            raise DependencyUnavailableError("private-provider-reference")

        with monkeypatch.context() as patch:
            patch.setattr(registry, "verify", unavailable)
            response = seed.call(SIGNER, "GET", f"/people/work-items?report_version_id={version}", expect=(503,))
            assert response.body["code"] == "PEOPLE_SIGNING_UNAVAILABLE" and response.body["retryable"]
            assert "private" not in str(response.body) and second not in str(response.body)
            request_signature(seed, version, content, etag, expected=(503,))
        with monkeypatch.context() as patch:
            patch.setattr(registry, "verify", lambda *_: None)
            assert query(seed, version, status=503) == "PEOPLE_SIGNING_UNAVAILABLE"
        for identifier, signer in ((second, seed.actor(PROXY)), (str(uuid4()), actor)):
            registry.register(tenant, actor, second, QualifiedCredential(
                identifier, signer, "analyst_report", expiry, "private",
            ))
            assert query(seed, version) == unverified
        registry.register(tenant, actor, second, QualifiedCredential(second, actor, "analyst_report", expiry, "private"))
        assert query(seed, version) == ready
        registry.register(tenant, actor, second, QualifiedCredential(
            second, actor, "analyst_report", seed.now - timedelta(days=1), "private",
        ))
        assert query(seed, version) == unverified
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == "qualification_invalid"


def test_conflict_recusal_and_reassignment_never_lend_a_signature(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)
    assert query(seed, version)["qualified"]
    disclosure = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
    restricted = {"qualified": False, "blocking_reason": "work_restricted"}
    with no_business_change(runtime, seed, version):
        assert query(seed, version) == restricted
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == "PEOPLE_INSTRUMENT_CONFLICT"
    decide(seed, disclosure, reviewer="compliance-supervisor")
    approved(seed, "clear_conflict", {"disclosure_id": disclosure.body["id"]},
             maker="compliance-reviewer", reviewer="compliance-supervisor")
    assert query(seed, version)["qualified"]
    change_work(seed, SIGNER, version, 2, "recuse")
    with no_business_change(runtime, seed, version):
        assert query(seed, version) == restricted
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == "PEOPLE_WORK_RECUSED"

    credential = qualified_proxy(seed)
    approved(seed, "grant", scope(version, seed.now + timedelta(days=1)), subject=PROXY)
    change_work(seed, SUPERVISOR, version, 3, "assign", PROXY)
    with no_business_change(runtime, seed, version):
        assert query(seed, version, status=404) == "PEOPLE_WORK_NOT_FOUND"
        current = query(seed, version, PROXY)
        assert current["credential_id"] == credential and current["actor_id"] == seed.actor(PROXY)
        request_signature(seed, version, content, etag, actor=PROXY, expected=(403,))
    receipt = request_signature(seed, version, {**content, "credential_id": credential}, etag, actor=PROXY)
    actual = seed.world.modules["M07"].repository.snapshot().signature_requests[seed.world.tenant_id, receipt.body["id"]]
    assert (actual.signer_id, actual.credential_id) == (seed.actor(PROXY), credential)
    assert [item["action"] for item in work(seed, SUPERVISOR, version)["history"]] == ["assign", "recuse", "assign"]


def test_other_report_revocation_departure_and_active_reassignment(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    other, other_body, other_etag = frozen_report(seed, instrument="0050", title="另一份合成報告")
    signing_ready(seed, content["credential_id"])
    credential = qualified_proxy(seed)
    end = seed.now + timedelta(hours=1)
    grant = scope(version, end)
    approved(seed, "delegate", {**grant, "delegator_id": seed.actor(SIGNER)}, subject=PROXY)
    assert query(seed, version, PROXY)["credential_id"] == credential
    with no_business_change(runtime, seed, version):
        assert query(seed, other, PROXY, status=403) == "PEOPLE_WORK_DENIED"
        request_signature(seed, other, {**other_body, "credential_id": credential}, other_etag,
                          actor=PROXY, expected=(403,))
    change_work(seed, SUPERVISOR, version, 1, "assign", PROXY)
    with no_business_change(runtime, seed, version):
        assert query(seed, version, status=404) == "PEOPLE_WORK_NOT_FOUND"
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == "PEOPLE_WORK_ASSIGNED_ELSEWHERE"
    approved(seed, "revoke", {"role": ROLE})
    with no_business_change(runtime, seed, version):
        for actor in (SIGNER, PROXY):
            query(seed, version, actor, status=403)
        request_signature(seed, version, {**content, "credential_id": credential}, etag, actor=PROXY, expected=(403,))
    approved(seed, "grant", grant, subject=PROXY)
    assert query(seed, version, PROXY)["qualified"]
    approved(seed, "departure", {}, subject=PROXY)
    with no_business_change(runtime, seed, version):
        query(seed, version, PROXY, status=403)
        request_signature(seed, version, {**content, "credential_id": credential}, etag, actor=PROXY, expected=(403,))
        assert work(seed, SUPERVISOR, version)["assignee_id"] == seed.actor(PROXY)


def test_pending_original_replays_once_and_stale_preview_cannot_start_another_session(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    with no_business_change(runtime, seed, version):
        first = query(seed, version)
        assert first == query(seed, version)
        assert first["credential_id"] == content["credential_id"]
        assert first["report_revision"] == int(etag.strip('"'))
        request_signature(seed, version, content, '"1"', expected=(412,))
        request_signature(seed, version, {**content, "bundle_manifest_sha256": "a" * 64}, etag, expected=(409,))
    url = f"/api/v1/report-versions/{version}/signature"
    headers = {"Authorization": PERSONAS_BY_KEY[SIGNER].authorization, "If-Match": etag,
               "Idempotency-Key": f"sign:{uuid4()}"}
    original = seed.client.post(url, headers=headers, json=content)
    assert original.status_code == 202 and original.headers["Idempotency-Replayed"] == "false"
    with no_business_change(runtime, seed, version):
        assert query(seed, version) == {"qualified": False, "blocking_reason": "version_unavailable"}
        replay = seed.client.post(url, headers=headers, json=content)
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == original.json()
        assert report_version(seed, version).body["state"] == "signature_pending"
        request_signature(seed, version, content, etag, expected=(412,))
    assert len(seed.service("M07", "signature_provider")._sessions) == 1
    assert len(seed.world.modules["M07"].repository.snapshot().signature_requests) == 1


def test_private_version_requires_the_live_m07_member_signing_grant(platform, monkeypatch):
    client, world = platform
    runtime = client.app.state.runtime
    seed = Seeder(client, world)
    received = action(client, action(client, sample_case(client, "member"), "take"), "supplement")
    assigned = action(client, received, "assign_research", actor=SUPERVISOR, analyst_id=seed.actor("analyst"))
    assert assigned.status_code == 200
    grants = runtime.decision_inbox.intake._member_research_grants
    pair = world.tenant_id, assigned.json()["event"]["portfolio"]["portfolio_ref"]
    signer = f"m07:{seed.actor(SIGNER)}"
    post = client.post

    class PreviewReached(Exception):
        pass

    def preview(url, **kwargs):
        if not url.endswith("/signature"):
            return post(url, **kwargs)
        version = url.split("/")[-2]
        with no_business_change(runtime, seed, version):
            ready = query(seed, version)
            assert ready["credential_id"] == kwargs["json"]["credential_id"]
            assert signer in grants[pair]
            with monkeypatch.context() as patch:
                patch.setitem(grants, pair, grants[pair] - {signer})
                assert query(seed, version, status=404) == "PEOPLE_WORK_NOT_FOUND"
                assert post(url, **kwargs).status_code == 404
            assert query(seed, version) == ready
        raise PreviewReached

    # Stop the existing full HTTP scenario at the signature boundary. Both
    # denial checks above use the mounted routes and the actual member policy.
    monkeypatch.setattr(client, "post", preview)
    with pytest.raises(PreviewReached):
        publish_decision(client, world, assigned.json(), "SYNTHETIC_RESEARCH")


def test_work_deadline_never_becomes_a_credential_expiry(people):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    expiry = seed.now + timedelta(days=60)
    signing_ready(seed, content["credential_id"], credential_until=expiry, training_until=expiry, review_until=expiry)
    assert query(seed, version)["valid_until"] == iso(expiry)
    at(runtime, seed, seed.now + timedelta(days=30))
    with no_business_change(runtime, seed, version):
        assert query(seed, version) == {"qualified": False, "blocking_reason": "version_unavailable"}


def test_superseded_candidate_invalidates_the_same_frozen_version(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    assert query(seed, version)["qualified"]
    candidate = report_version(seed, version).body["source_candidate_id"]
    event = incoming(
        "research.candidate_superseded", "M05", "research_candidate", candidate, 1,
        {"candidate_id": candidate, "replacement_candidate_id": str(uuid4()),
         "previous_artifact_sha256": "a" * 64, "replacement_artifact_sha256": "b" * 64},
        occurred_at=seed.now,
    )
    event["tenant_id"] = seed.world.tenant_id
    consumer = seed.world.modules["M07"].consumer
    assert consumer.consume(event).result_code == "candidate_marked_superseded"
    assert consumer.consume(event).status == "duplicate"
    with no_business_change(runtime, seed, version):
        assert query(seed, version) == {"qualified": False, "blocking_reason": "version_unavailable"}
        assert request_signature(seed, version, content, etag, expected=(409,)).body["code"] == (
            "source_candidate_superseded"
        )


def test_no_qualification_when_people_is_not_configured():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=False),
                                        discover_modules=False)
    client = TestClient(create_app(runtime))
    result = client.get(WORK, params={"report_version_id": str(uuid4())},
                        headers={"Authorization": PERSONAS_BY_KEY[SIGNER].authorization})
    assert result.status_code == 503 and result.json()["code"] == "PEOPLE_POLICY_NOT_CONFIGURED"


def test_expiry_during_registry_lookup_clears_the_preview(people, monkeypatch):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(hours=1)
    signing_ready(seed, content["credential_id"], training_until=end)
    at(runtime, seed, end - TICK)
    assert query(seed, version)["qualified"]
    registry = seed.service("M07", "qualifications")
    verify = registry.verify

    def cross_boundary(*args):
        credential = verify(*args)
        at(runtime, seed, end)
        return credential

    monkeypatch.setattr(registry, "verify", cross_boundary)
    with no_business_change(runtime, seed, version):
        assert query(seed, version, status=403) == "PEOPLE_TRAINING_EXPIRED_OR_MISSING"
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == (
            "PEOPLE_TRAINING_EXPIRED_OR_MISSING"
        )
