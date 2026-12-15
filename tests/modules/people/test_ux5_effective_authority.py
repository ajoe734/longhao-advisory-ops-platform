"""UC-19/21. Reuse the issued identity across the exact effective instant."""
from contextlib import contextmanager
from datetime import timedelta
import sqlite3
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import latest_event
from longhao_platform.types import Request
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


@pytest.mark.parametrize("limit", ["credential_until", "training_until", "review_until"])
def test_existing_identity_loses_only_the_affected_role_at_expiry(people, limit):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"], **{limit: end})
    token = identity_request(SIGNER)
    at(runtime, seed, end - TICK)
    assert runtime.authenticator.authenticate(token).roles == {"analyst", ROLE}
    assert work(seed, SIGNER, version)["allowed_actions"] == ["recuse"]
    assert seed.actor(SIGNER) in {p["staff_id"] for p in work(seed, SUPERVISOR, version)["eligible_assignees"]}

    at(runtime, seed, end)
    with no_business_change(runtime, seed, version):
        request_signature(seed, version, content, etag, expected=(403,))
        assert seed.call(SIGNER, "GET", "/people/work-items").body["items"] == []
        assert seed.actor(SIGNER) not in {p["staff_id"] for p in work(seed, SUPERVISOR, version)["eligible_assignees"]}
        resolved = runtime.authenticator.authenticate(token)
        assert resolved.enabled and resolved.roles == {"analyst"}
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
