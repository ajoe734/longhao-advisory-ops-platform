"""UX5-PEOPLE / UC-21-A step 4 (DEV-12 gap G9). A lapsed periodic review stops every temporary permission."""
from datetime import timedelta
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.people.repository import SQLitePeopleRepository
from qa.test_ux_v4_people import (
    CHECKER, HR, SIGNER, approved, frozen_report, iso, people, propose, request_signature, signing_ready, staff,
)
from tests.modules.people.test_ux5_effective_authority import ROLE, TICK, at, no_business_change
from tests.modules.people.test_ux5_scoped_access import (
    DECISION, DELIVERY, MAKER, PROXY, SALES, SUBJECT, active, approve, command, path, scoped, snapshot, write,
)

SECOND_PROXY = "delivery-operator"


def permitted(service, rule=SALES, subject=SUBJECT):
    return service.has_scoped_grant(PERSONAS_BY_KEY[subject].principal(), role=rule.role, purpose=rule.purpose,
                                    classification=rule.classification, resource_id=rule.resource)


def review(seed, due):
    return {"kind": "review", "details": {"review_due_at": iso(due)}, "effective_at": iso(seed.now),
            "reason": "合成定期複核", "evidence_id": seed.asset(f"synthetic review {uuid4()}").asset_id}


@pytest.mark.parametrize("rule", [SALES, DELIVERY])
def test_lapsed_review_stops_a_live_grant_until_an_independent_renewal(scoped, rule):
    service, seed = scoped
    due, end = seed.now + timedelta(minutes=10), seed.now + timedelta(seconds=rule.max_seconds)
    proposal = write(seed, HR, path(seed), command(seed, rule)).json()
    decision, key = f"/changes/{proposal['id']}/decision", str(uuid4())
    grant = write(seed, CHECKER, decision, DECISION, key=key, status=200).json()
    assert active(seed) == [grant["id"]]  # No review deadline is on record yet, so none is invented.
    approved(seed, "review", {"review_due_at": iso(due)}, subject=SUBJECT)
    before, view = snapshot(service, seed), staff(seed, HR, SUBJECT).body

    service.clock = lambda: due - TICK
    assert active(seed) == [grant["id"]] and permitted(service, rule)
    service.clock = lambda: due
    assert active(seed) == [] and not permitted(service, rule)
    # Replaying the approval returns its receipt, not the permission.
    replay = write(seed, CHECKER, decision, DECISION, key=key, status=200)
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == grant
    assert active(seed) == [] and not permitted(service, rule)
    # The deadline itself writes nothing. The job, version, decisions and receipts all stay.
    assert snapshot(service, seed) == before
    assert staff(seed, HR, SUBJECT).body == {**view, "effective_access": []}

    renewal, renewal_key = review(seed, end + timedelta(hours=1)), str(uuid4())
    assert write(seed, SUBJECT, path(seed), renewal, revision=5, status=403).json()["code"] == "PEOPLE_CHANGE_DENIED"
    assert write(seed, MAKER, path(seed), renewal, revision=4, status=412).json()["code"] == "PEOPLE_VERSION_STALE"
    assert snapshot(service, seed) == before
    pending = write(seed, MAKER, path(seed), renewal, revision=5, key=renewal_key).json()
    assert write(seed, MAKER, path(seed), renewal, revision=5, key=renewal_key).json() == pending
    route = f"/changes/{pending['id']}/decision"
    for actor, revision, status, code in ((MAKER, 1, 403, "PEOPLE_MAKER_CHECKER"), (HR, 1, 403, "PEOPLE_DECISION_DENIED"),
                                          (CHECKER, 2, 412, "PEOPLE_VERSION_STALE")):
        assert write(seed, actor, route, DECISION, revision=revision, status=status).json()["code"] == code
    assert active(seed) == [] and not permitted(service, rule)  # A requested review restores nothing.

    renewed = write(seed, CHECKER, route, DECISION, key=renewal_key, status=200).json()
    assert write(seed, CHECKER, route, DECISION, key=renewal_key, status=200).json() == renewed
    service.repository = SQLitePeopleRepository(service.repository.path)  # Reopen the committed projection.
    assert active(seed) == [grant["id"]] and permitted(service, rule)
    assert snapshot(service, seed)[1] == [
        *before[1], ("people.change_requested", pending), ("people.change_approved", renewed)]
    current = staff(seed, HR, SUBJECT).body
    assert current["staff"]["revision"] == 7 and current["history"] == [*view["history"], renewed]
    service.clock = lambda: end  # A longer review never extends the grant.
    assert active(seed) == [] and not permitted(service, rule)


def test_grant_approved_after_the_lapse_waits_for_the_review(scoped):
    service, seed = scoped
    due = seed.now + timedelta(minutes=10)
    approved(seed, "review", {"review_due_at": iso(due)}, subject=SUBJECT)
    service.clock = lambda: due
    grant = approve(seed, command(seed), revision=3)
    assert grant["state"] == "approved" and active(seed) == [] and not permitted(service)
    approved(seed, "review", {"review_due_at": iso(due + timedelta(hours=1))}, subject=SUBJECT)
    assert active(seed) == [grant["id"]] and permitted(service)


def test_lapsed_delegator_review_stops_live_and_pending_delegations(scoped):
    service, seed = scoped
    due = seed.now + timedelta(minutes=10)
    source = approve(seed, command(seed))
    approved(seed, "review", {"review_due_at": iso(due)}, subject=SUBJECT)
    live = approve(seed, command(seed, delegator=SUBJECT), PROXY)
    pending = write(seed, HR, path(seed, SECOND_PROXY), command(seed, delegator=SUBJECT)).json()
    route = f"/changes/{pending['id']}/decision"

    service.clock = lambda: due - TICK
    assert active(seed, PROXY) == [live["id"]] and permitted(service, subject=PROXY)
    service.clock = lambda: due
    before = snapshot(service, seed)
    assert active(seed) == active(seed, PROXY) == [] and not permitted(service, subject=PROXY)
    denied = write(seed, CHECKER, route, DECISION, status=409).json()
    assert denied["code"] == "PEOPLE_DELEGATOR_UNAUTHORIZED" and "複核" in denied["detail"]
    assert snapshot(service, seed) == before

    approved(seed, "review", {"review_due_at": iso(due + timedelta(hours=1))}, subject=SUBJECT)
    accepted = write(seed, CHECKER, route, DECISION, status=200).json()
    assert (active(seed), active(seed, PROXY), active(seed, SECOND_PROXY)) == (
        [source["id"]], [live["id"]], [accepted["id"]])
    # The delegate's own review counts as well, without touching the delegator.
    approved(seed, "review", {"review_due_at": iso(due + timedelta(minutes=1))}, subject=PROXY)
    service.clock = lambda: due + timedelta(minutes=1)
    assert active(seed, PROXY) == [] and not permitted(service, subject=PROXY)
    assert active(seed) == [source["id"]] and active(seed, SECOND_PROXY) == [accepted["id"]]


@pytest.mark.parametrize("delegator", ["sales", SUBJECT])
def test_lapsed_review_stops_delegations_from_an_appointed_role(scoped, delegator):
    service, seed = scoped
    due = seed.now + timedelta(minutes=10)
    if delegator == SUBJECT:  # The role may come from an approved transfer instead of the staff directory.
        approved(seed, "transfer", {"roles": [SALES.role]}, subject=SUBJECT)
    live = approve(seed, command(seed, delegator=delegator), PROXY)
    assert active(seed, PROXY) == [live["id"]]  # No review deadline is on record yet, so none is invented.
    approved(seed, "review", {"review_due_at": iso(due)}, subject=delegator)
    pending = write(seed, HR, path(seed, SECOND_PROXY), command(seed, delegator=delegator)).json()
    route = f"/changes/{pending['id']}/decision"

    service.clock = lambda: due - TICK
    assert active(seed, PROXY) == [live["id"]] and permitted(service, subject=PROXY)
    service.clock = lambda: due
    before = snapshot(service, seed)
    assert active(seed, PROXY) == [] and not permitted(service, subject=PROXY)
    denied = write(seed, CHECKER, route, DECISION, status=409).json()
    assert denied["code"] == "PEOPLE_DELEGATOR_UNAUTHORIZED" and "複核" in denied["detail"]
    # Only what the role lent out stops. The appointment itself is not withdrawn.
    assert service.access_principal(PERSONAS_BY_KEY[delegator].principal()).roles == {SALES.role}
    assert snapshot(service, seed) == before

    revision = staff(seed, HR, delegator).body["staff"]["revision"]
    renewal = write(seed, MAKER, path(seed, delegator), review(seed, due + timedelta(hours=1)), revision=revision).json()
    renewal_route = f"/changes/{renewal['id']}/decision"
    assert write(seed, MAKER, renewal_route, DECISION, status=403).json()["code"] == "PEOPLE_MAKER_CHECKER"
    assert active(seed, PROXY) == [] and not permitted(service, subject=PROXY)
    write(seed, CHECKER, renewal_route, DECISION, status=200)
    assert active(seed, PROXY) == [live["id"]] and permitted(service, subject=PROXY)
    accepted = write(seed, CHECKER, route, DECISION, status=200).json()
    assert active(seed, SECOND_PROXY) == [accepted["id"]] and permitted(service, subject=SECOND_PROXY)


@pytest.mark.parametrize(("kind", "details"), [("revoke", {"role": SALES.role}), ("departure", {})])
def test_ended_authority_cannot_back_a_pending_delegation(scoped, kind, details):
    service, seed = scoped
    approve(seed, command(seed))
    pending = write(seed, HR, path(seed, PROXY), command(seed, delegator=SUBJECT)).json()
    approved(seed, kind, details, subject=SUBJECT)
    before = snapshot(service, seed)
    denied = write(seed, CHECKER, f"/changes/{pending['id']}/decision", DECISION, status=409).json()
    assert denied["code"] == "PEOPLE_DELEGATOR_UNAUTHORIZED" and denied["detail"]
    assert not permitted(service) and not permitted(service, subject=PROXY)
    assert snapshot(service, seed) == before


@pytest.mark.parametrize(("ended", "code"), [
    ("credential_until", "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"),
    ("review_until", "PEOPLE_ACCESS_REVIEW_EXPIRED"),
    ("revoke", "forbidden"),
    ("departure", "PRINCIPAL_NOT_ALLOWED"),
])
def test_signing_after_authority_ends_is_refused_with_a_reason(people, ended, code):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"], **({ended: end} if ended.endswith("_until") else {}))
    if not ended.endswith("_until"):
        approved(seed, ended, {"role": ROLE} if ended == "revoke" else {}, effective=end)
    at(runtime, seed, end)
    with no_business_change(runtime, seed, version):
        denied = request_signature(seed, version, content, etag, expected=(403,)).body
        assert denied["code"] == code and denied["detail"]
