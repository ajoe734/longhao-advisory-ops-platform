"""UC-19/21. Reuse the issued identity across the exact effective instant."""
from contextlib import contextmanager
from datetime import timedelta
import sqlite3
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import latest_event
from longhao_platform.types import PlatformError, Request
from modules.report_signature.ports import QualifiedCredential
from qa.test_ux_v4_people import (
    SIGNER, approved, change_work, decide, frozen_report, iso, people, propose,
    request_signature, signing_ready, staff, work,
)

SUPERVISOR = "research-supervisor"
PROXY = "analyst-2"
ROLE = "analyst_signer"
TICK = timedelta(microseconds=1)


def identity_request(persona):
    return Request("GET", "/api/v1/people/work-items", {
        "authorization": PERSONAS_BY_KEY[persona].authorization,
    })


def at(runtime, seed, instant):
    runtime.people.clock = lambda: instant
    seed.service("M07", "service")._clock = runtime.people.clock


def scope(version, end):
    return {"role": ROLE, "purpose": "analyst_report", "classification": "research_confidential",
            "resource_id": version, "valid_until": iso(end)}


def qualified_proxy(seed, **limits):
    credential = str(uuid4())
    actor = seed.actor(PROXY)
    seed.service("M07", "qualifications").register(seed.world.tenant_id, actor, credential, QualifiedCredential(
        credential, actor, "analyst_report", seed.now + timedelta(days=30), f"subject:{actor}",
    ))
    signing_ready(seed, credential, subject=PROXY, **limits)
    return credential


@contextmanager
def no_business_change(runtime, seed, version):
    def snapshot():
        with sqlite3.connect(runtime.people.repository.path) as db:
            receipts = db.execute("SELECT count(*) FROM people_command").fetchone()
        m07 = seed.world.modules["M07"].repository.snapshot()
        # A rejected request may append an audit event. It must not create a
        # session, receipt, signature, outbox event or advance either projection.
        return (runtime.people.repository.read(seed.world.tenant_id), receipts,
                m07.versions, m07.signature_requests, m07.signatures, m07.idempotency, m07.outbox,
                dict(seed.service("M07", "signature_provider")._sessions))

    before = snapshot()
    yield
    assert snapshot() == before
    for event in ("report.signature_verified", "publication.created"):
        assert latest_event(seed.world, event, report_version_id=version) is None


@pytest.mark.parametrize(("limit", "code"), [
    ("credential_until", "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"),
    ("training_until", "PEOPLE_TRAINING_EXPIRED_OR_MISSING"),
    ("review_until", "PEOPLE_ACCESS_REVIEW_EXPIRED"),
])
def test_existing_identity_loses_only_the_affected_role_at_expiry(people, limit, code):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"], **{limit: end})
    token = identity_request(SIGNER)
    issued = runtime.base_authenticator.authenticate(token)
    at(runtime, seed, end - TICK)
    assert runtime.authenticator.authenticate(token).roles == {"analyst", ROLE}
    assert ROLE in runtime.people.access_principal(issued, signing_resource=version).roles
    assert work(seed, SIGNER, version)["allowed_actions"] == ["recuse"]
    assert seed.actor(SIGNER) in {p["staff_id"] for p in work(seed, SUPERVISOR, version)["eligible_assignees"]}

    at(runtime, seed, end)
    with no_business_change(runtime, seed, version):
        request_signature(seed, version, content, etag, expected=(403,))
        assert seed.call(SIGNER, "GET", "/people/work-items").body["items"] == []
        assert seed.actor(SIGNER) not in {p["staff_id"] for p in work(seed, SUPERVISOR, version)["eligible_assignees"]}
        resolved = runtime.authenticator.authenticate(token)
        assert resolved.enabled and resolved.roles == {"analyst"}
        with pytest.raises(PlatformError) as rejected:
            runtime.people.access_principal(issued, signing_resource=version)
        assert (rejected.value.status, rejected.value.code) == (403, code)
        assert staff(seed).body["staff"]["roles"] == ["analyst"]
        change_work(seed, SIGNER, version, 1, "recuse", expected=(403,))
        change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER, expected=(409,))

    # Renew just the missing prerequisite. No role edits or new login.
    renewed = iso(end + timedelta(days=1))
    kind, details = {
        "credential_until": ("qualification", {"credential_id": content["credential_id"], "valid_until": renewed}),
        "training_until": ("training", {"course_code": "analyst_report", "valid_until": renewed}),
        "review_until": ("review", {"review_due_at": renewed}),
    }[limit]
    approved(seed, kind, details)
    assert ROLE in runtime.authenticator.authenticate(token).roles
    assert work(seed, SIGNER, version)["signing_block"] is None


def test_delegation_cannot_authorize_a_different_report_or_longer_period(people):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    other, other_content, etag = frozen_report(seed, instrument="0050", title="合成另一份報告")
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"])
    approved(seed, "grant", scope(version, end))
    credential = qualified_proxy(seed)
    delegation = {**scope(version, end), "delegator_id": seed.actor(SIGNER)}
    for override in ({"resource_id": other}, {"resource_id": None}, {"valid_until": iso(end + TICK)}):
        proposal = propose(seed, "delegate", {**delegation, **override}, subject=PROXY)
        with no_business_change(runtime, seed, other):
            assert decide(seed, proposal, expect=(409,)).body["code"] == "PEOPLE_DELEGATOR_UNAUTHORIZED"

    approved(seed, "delegate", delegation, subject=PROXY)
    at(runtime, seed, end - TICK)
    assert work(seed, PROXY, version)["signing_block"] is None
    assert [row["report_version_id"] for row in seed.call(PROXY, "GET", "/people/work-items").body["items"]] == [version]
    with no_business_change(runtime, seed, other):
        denied = request_signature(seed, other, {**other_content, "credential_id": credential}, etag,
                                   actor=PROXY, expected=(403,))
        assert denied.body["code"] == "PEOPLE_ROLE_OUT_OF_SCOPE"
        change_work(seed, SUPERVISOR, other, 1, "assign", PROXY, expected=(409,))
        change_work(seed, PROXY, other, 1, "recuse", expected=(403,))
    change_work(seed, PROXY, version, 1, "recuse")


@pytest.mark.parametrize("cause", [
    "grant", "delegate", "departure", "revoke", "origin_training", "proxy_qualification",
])
def test_existing_assignment_does_not_extend_authority(people, cause):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    later = end + timedelta(hours=1)
    signing_ready(seed, content["credential_id"], training_until=end if cause == "origin_training" else later)
    grant = scope(version, end if cause == "grant" else later)
    approved(seed, "grant", grant)
    credential = qualified_proxy(seed, credential_until=end if cause == "proxy_qualification" else later)
    approved(seed, "delegate", {**grant, "delegator_id": seed.actor(SIGNER),
                               "valid_until": iso(end if cause in {"grant", "delegate"} else later)}, subject=PROXY)
    if cause in {"departure", "revoke"}:
        approved(seed, cause, {} if cause == "departure" else {"role": ROLE}, effective=end)

    token = identity_request(PROXY)
    origin = identity_request(SIGNER)
    at(runtime, seed, end - TICK)
    assert ROLE in runtime.authenticator.authenticate(token).roles
    assert ROLE in runtime.authenticator.authenticate(origin).roles
    change_work(seed, SUPERVISOR, version, 1, "assign", PROXY)
    assert work(seed, PROXY, version)["allowed_actions"] == ["recuse"]

    at(runtime, seed, end)
    with no_business_change(runtime, seed, version):
        assert runtime.authenticator.authenticate(token).roles == {"analyst"}
        assert (ROLE in runtime.authenticator.authenticate(origin).roles) == (cause in {"delegate", "proxy_qualification"})
        assert seed.call(PROXY, "GET", "/people/work-items").body["items"] == []
        change_work(seed, PROXY, version, 2, "recuse", expected=(403,))
        request_signature(seed, version, {**content, "credential_id": credential}, etag, actor=PROXY, expected=(403,))
        assert work(seed, SUPERVISOR, version)["assignee_id"] == seed.actor(PROXY)


def test_regrant_does_not_revive_an_old_delegation(people):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    grant = scope(version, end + timedelta(hours=1))
    signing_ready(seed, content["credential_id"])
    approved(seed, "grant", grant)
    qualified_proxy(seed)
    delegation = {**grant, "delegator_id": seed.actor(SIGNER)}
    approved(seed, "delegate", delegation, subject=PROXY)
    approved(seed, "revoke", {"role": ROLE}, effective=end)
    token = identity_request(PROXY)
    at(runtime, seed, end - TICK)
    assert ROLE in runtime.authenticator.authenticate(token).roles
    at(runtime, seed, end)
    assert ROLE not in runtime.authenticator.authenticate(token).roles
    at(runtime, seed, end + TICK)
    approved(seed, "grant", grant)
    assert ROLE in runtime.authenticator.authenticate(identity_request(SIGNER)).roles
    assert ROLE not in runtime.authenticator.authenticate(token).roles
    at(runtime, seed, end + 2 * TICK)
    approved(seed, "delegate", delegation, subject=PROXY)
    assert work(seed, PROXY, version)["signing_block"] is None


def test_one_clock_tick_preserves_decision_order_not_proposal_order(people):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    grant = scope(version, seed.now + timedelta(hours=1))
    signing_ready(seed, content["credential_id"])
    approved(seed, "grant", grant)
    qualified_proxy(seed)
    delegation = {**grant, "delegator_id": seed.actor(SIGNER)}
    token = identity_request(PROXY)
    # A request can precede the revocation even when its approval follows it.
    pending = propose(seed, "grant", grant)
    at(runtime, seed, seed.now + timedelta(minutes=1))
    approved(seed, "delegate", delegation, subject=PROXY)
    assert ROLE in runtime.authenticator.authenticate(token).roles
    approved(seed, "revoke", {"role": ROLE})
    assert ROLE not in runtime.authenticator.authenticate(token).roles
    decide(seed, pending)
    assert ROLE in runtime.authenticator.authenticate(identity_request(SIGNER)).roles
    assert ROLE not in runtime.authenticator.authenticate(token).roles
    with no_business_change(runtime, seed, version):
        change_work(seed, PROXY, version, 1, "recuse", expected=(403,))
    approved(seed, "delegate", delegation, subject=PROXY)
    assert work(seed, PROXY, version)["signing_block"] is None


def test_departing_supervisor_cannot_keep_using_a_resolved_principal(people):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    end = seed.now + timedelta(minutes=5)
    approved(seed, "departure", {}, subject=SUPERVISOR, effective=end)
    token = identity_request(SUPERVISOR)
    at(runtime, seed, end - TICK)
    supervisor = runtime.authenticator.authenticate(token)
    assert runtime.people.list_work(supervisor).body["items"][0]["allowed_actions"] == ["assign"]
    body = {"action": "assign", "assignee_id": seed.actor(SIGNER), "reason": "合成改派",
            "evidence_id": seed.asset("synthetic assignment").asset_id}
    key = f"assignment:{uuid4()}"
    receipt = runtime.people.change_work(supervisor, version, body, 1, key)
    assert receipt.revision == 2

    at(runtime, seed, end)
    with no_business_change(runtime, seed, version):
        assert not runtime.authenticator.authenticate(token).enabled
        seed.call(SUPERVISOR, "GET", "/people/work-items", expect=(403,))
        with pytest.raises(PlatformError) as rejected:
            runtime.people.change_work(supervisor, version, body, 1, key)
        assert rejected.value.status == 403
        with pytest.raises(PlatformError) as rejected:
            runtime.people.list_work(supervisor)
        assert rejected.value.status == 403
        assert work(seed, SIGNER, version)["assignee_id"] == seed.actor(SIGNER)


def test_departure_during_research_read_prevents_assignment(people, monkeypatch):
    runtime, seed = people
    version, content, _ = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    end = seed.now + timedelta(minutes=5)
    approved(seed, "departure", {}, subject=SUPERVISOR, effective=end)
    at(runtime, seed, end - TICK)
    read = runtime.people.research.list_for_tenant

    def cross_boundary(tenant):
        rows = read(tenant)
        at(runtime, seed, end)
        return rows

    monkeypatch.setattr(runtime.people.research, "list_for_tenant", cross_boundary)
    with no_business_change(runtime, seed, version):
        change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER, expected=(403,))
        assert runtime.people.clock() == end


def test_departure_precedes_handover_and_successor_uses_own_credential(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"])
    credential = qualified_proxy(seed)
    approved(seed, "grant", scope(version, end + timedelta(hours=1)), subject=PROXY, effective=end)
    approved(seed, "departure", {}, effective=end)
    token = identity_request(SIGNER)
    successor = identity_request(PROXY)

    at(runtime, seed, end - TICK)
    assert ROLE in runtime.authenticator.authenticate(token).roles
    assert ROLE not in runtime.authenticator.authenticate(successor).roles
    prior = change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)
    assert work(seed, SIGNER, version)["signing_block"] is None

    at(runtime, seed, end)
    with no_business_change(runtime, seed, version):
        departed = runtime.authenticator.authenticate(token)
        assert not departed.enabled and not departed.roles
        for path in ("/people/staff", "/people/work-items"):
            seed.call(SIGNER, "GET", path, expect=(403,))
        change_work(seed, SIGNER, version, 2, "recuse", expected=(403,))
        request_signature(seed, version, content, etag, expected=(403,))
        assert work(seed, SUPERVISOR, version)["history"] == prior.body["history"]

    assert ROLE in runtime.authenticator.authenticate(successor).roles
    handover = change_work(seed, SUPERVISOR, version, 2, "assign", PROXY)
    first, second = handover.body["history"]
    assert [first] == prior.body["history"]
    assert second["previous_assignee_id"] == seed.actor(SIGNER)
    assert second["assignee_id"] == seed.actor(PROXY)
    with no_business_change(runtime, seed, version):
        request_signature(seed, version, content, etag, actor=PROXY, expected=(403,))
        request_signature(seed, version, content, etag, expected=(403,))
    result = request_signature(seed, version, {**content, "credential_id": credential}, etag, actor=PROXY)
    pending = seed.world.modules["M07"].repository.snapshot().signature_requests[seed.world.tenant_id, result.body["id"]]
    assert pending.signer_id == seed.actor(PROXY) and pending.credential_id == credential
    assert pending.status == "pending"
    assert latest_event(seed.world, "publication.created", report_version_id=version) is None


def test_unrelated_live_grant_does_not_keep_expired_receipt_visible(people):
    runtime, seed = people
    version, _, _ = frozen_report(seed)
    other, _, _ = frozen_report(seed, instrument="0050", title="合成仍有效報告")
    end = seed.now + timedelta(minutes=5)
    qualified_proxy(seed)
    approved(seed, "grant", scope(version, end), subject=PROXY)
    approved(seed, "grant", scope(other, end + timedelta(hours=1)), subject=PROXY)
    at(runtime, seed, end - TICK)
    path = f"/people/work-items/{version}/actions"
    body = {"action": "recuse", "reason": "合成迴避", "evidence_id": seed.asset("synthetic recusal").asset_id}
    key = {"Idempotency-Key": f"recusal:{uuid4()}"}
    receipt = seed.call(PROXY, "POST", path, body, etag='"1"', headers=key)
    assert receipt.body["revision"] == 2
    assert seed.call(PROXY, "POST", path, body, etag='"1"', headers=key).body == receipt.body

    at(runtime, seed, end)
    assert ROLE in runtime.authenticator.authenticate(identity_request(PROXY)).roles
    with no_business_change(runtime, seed, version):
        issued = runtime.base_authenticator.authenticate(identity_request(PROXY))
        assert ROLE in runtime.people.access_principal(issued, signing_resource=other).roles
        with pytest.raises(PlatformError) as rejected:
            runtime.people.access_principal(issued, signing_resource=version)
        assert (rejected.value.status, rejected.value.code) == (403, "PEOPLE_ROLE_OUT_OF_SCOPE")
        seed.call(PROXY, "POST", path, body, etag='"1"', headers=key, expect=(403,))
        assert [row["report_version_id"] for row in seed.call(PROXY, "GET", "/people/work-items").body["items"]] == [other]
    change_work(seed, PROXY, other, 1, "recuse")


def test_unrelated_live_grant_does_not_keep_signature_receipt_visible(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    other, _, _ = frozen_report(seed, instrument="0050", title="合成另案授權")
    end = seed.now + timedelta(minutes=5)
    credential = qualified_proxy(seed)
    approved(seed, "grant", scope(version, end), subject=PROXY)
    approved(seed, "grant", scope(other, end + timedelta(hours=1)), subject=PROXY)
    path = f"/report-versions/{version}/signature"
    body = {**content, "credential_id": credential}
    key = {"Idempotency-Key": f"signature:{uuid4()}"}
    at(runtime, seed, end - TICK)
    pending = seed.call(PROXY, "POST", path, body, etag=etag, headers=key, expect=(202,))
    with no_business_change(runtime, seed, version):
        assert seed.call(PROXY, "POST", path, body, etag=etag, headers=key, expect=(202,)).body == pending.body
        at(runtime, seed, end)
        assert work(seed, PROXY, other)["signing_block"] is None
        denied = seed.call(PROXY, "POST", path, body, etag=etag, headers=key, expect=(403,))
        assert denied.body["code"] == "PEOPLE_ROLE_OUT_OF_SCOPE"
