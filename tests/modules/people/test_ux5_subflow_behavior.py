"""UC-19-A/B/C and UC-21-A/B steps not asserted elsewhere. Synthetic data through the mounted HTTP routes."""
from datetime import timedelta
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import latest_event
from modules.report_signature.ports import QualifiedCredential
from qa.test_ux_v4_people import (
    CHECKER, HR, SIGNER, approved, callback_body, change_work, decide, frozen_report, iso, people, propose,
    report_version, request_signature, signing_ready, staff, work,
)
from tests.modules.people.test_ux5_effective_authority import (
    PROXY, ROLE, SUPERVISOR, TICK, at, no_business_change, qualified_proxy, scope,
)
from tests.modules.people.test_ux5_scoped_access import (
    DECISION, SALES, SUBJECT, active, command, path, scoped, snapshot, write,
)

COMPLIANCE = "compliance-supervisor"
REVIEWER = "compliance-reviewer"
SUBSTITUTE = "analyst"
MISSING_CREDENTIAL = "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"
MISSING_TRAINING = "PEOPLE_TRAINING_EXPIRED_OR_MISSING"
MISSING_REVIEW = "PEOPLE_ACCESS_REVIEW_MISSING"
CONFLICT = "PEOPLE_INSTRUMENT_CONFLICT"


def receipts(runtime, seed, change_id):
    return [row for row in snapshot(runtime.people, seed)[1] if row[1].get("id") == change_id]


def m07(seed):
    return seed.world.modules["M07"].repository.snapshot()


def refused(runtime, seed, version, content, etag, code, *, actor=SIGNER):
    with no_business_change(runtime, seed, version):
        denied = request_signature(seed, version, content, etag, actor=actor, expected=(403,))
        assert denied.body["code"] == code


def callback(seed, actor, version, request, content):
    return seed.call("signature-adapter", "POST", "/webhooks/analyst-signatures",
                     callback_body(seed, actor, version, request, content),
                     headers=seed.webhook_headers("m07-signature-provider", signature="valid")).body["status"]


def signed_by(seed, version):
    row, = [item for item in m07(seed).signatures.values() if item.report_version_id == version]
    return row


def registered(seed, actor):
    credential, identifier = str(uuid4()), seed.actor(actor)
    seed.service("M07", "qualifications").register(seed.world.tenant_id, identifier, credential, QualifiedCredential(
        credential, identifier, "analyst_report", seed.now + timedelta(days=30), f"subject:{identifier}",
    ))
    return credential


@pytest.mark.parametrize("remaining", [MISSING_CREDENTIAL, MISSING_REVIEW, CONFLICT])
def test_resubmitted_training_closes_only_the_training_gap(people, remaining):
    """UC-19-B step 3 and 4, E01."""
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    valid = iso(seed.now + timedelta(days=5))
    credential = ("qualification", {"credential_id": content["credential_id"], "valid_until": valid})
    review = ("review", {"review_due_at": valid})
    if remaining != MISSING_CREDENTIAL:
        approved(seed, *credential)
    if remaining != MISSING_REVIEW:
        approved(seed, *review)
    if remaining == CONFLICT:
        disclosure = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
        decide(seed, disclosure, reviewer=COMPLIANCE)
    training = {"course_code": "analyst_report", "valid_until": valid}
    # The credential is judged first, so it hides the training gap while both are open.
    gap = MISSING_CREDENTIAL if remaining == MISSING_CREDENTIAL else MISSING_TRAINING

    original = propose(seed, "training", training)
    returned = decide(seed, original, outcome="return").body
    assert returned["state"] == "returned" and returned["decision_reason"]
    assert {**returned, **{key: original.body[key] for key in (
        "state", "revision", "checker_id", "decided_at", "decision_reason")}} == original.body
    refused(runtime, seed, version, content, etag, gap)
    # A returned proof is closed. It takes a new submission, not a second decision.
    late = seed.call(CHECKER, "POST", f"/people/changes/{returned['id']}/decision",
                     {"decision": "approve", "reason": "不得改判原件"}, etag='"2"', expect=(409,))
    assert late.body["code"] == "PEOPLE_CHANGE_DECIDED"

    resubmitted = propose(seed, "training", training)
    assert resubmitted.body["id"] != returned["id"] and resubmitted.body["evidence_id"] != returned["evidence_id"]
    refused(runtime, seed, version, content, etag, gap)
    decide(seed, resubmitted)
    refused(runtime, seed, version, content, etag, remaining)
    assert next(row for row in staff(seed).body["history"] if row["id"] == returned["id"]) == returned
    assert receipts(runtime, seed, returned["id"]) == [
        ("people.change_requested", original.body), ("people.change_returned", returned)]

    # Closing the other restriction is enough, so the resubmitted training did count.
    if remaining == CONFLICT:
        approved(seed, "clear_conflict", {"disclosure_id": disclosure.body["id"]}, maker=REVIEWER, reviewer=COMPLIANCE)
    else:
        approved(seed, *(credential if remaining == MISSING_CREDENTIAL else review))
    request_signature(seed, version, content, etag)


@pytest.mark.parametrize(("kind", "first", "corrected"), [
    ("trade_declaration", {"period": "2026-11", "instruments": ["TWSE:2330"]}, {"period": "2026-11", "instruments": []}),
    ("conflict_disclosure", {"instruments": ["TWSE:2330"]}, {"instruments": ["TWSE:2317"]}),
])
def test_corrected_declaration_keeps_the_returned_original_and_its_restriction(people, kind, first, corrected):
    """UC-19-C step 1 to 3, E01."""
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    original = propose(seed, kind, first, maker=SIGNER)
    returned = decide(seed, original, reviewer=COMPLIANCE, outcome="return").body
    assert returned["state"] == "returned" and returned["proposed_at"] == original.body["proposed_at"]
    refused(runtime, seed, version, content, etag, CONFLICT)

    at(runtime, seed, seed.now + timedelta(hours=1))
    correction = propose(seed, kind, corrected, maker=SIGNER)
    assert correction.body["proposed_at"] > returned["decided_at"]
    decide(seed, correction, reviewer=COMPLIANCE)
    # Dropping the instrument from a later version does not lift the first restriction.
    refused(runtime, seed, version, content, etag, CONFLICT)
    clearance = {"disclosure_id": returned["id"]}
    assert propose(seed, "clear_conflict", clearance, maker=SIGNER,
                   expected=(403,)).body["code"] == "PEOPLE_CHANGE_DENIED"
    release = propose(seed, "clear_conflict", clearance, maker=REVIEWER)
    for actor in (SIGNER, REVIEWER, CHECKER):
        assert decide(seed, release, reviewer=actor, expect=(403,)).body["code"] == "PEOPLE_DECISION_DENIED"
    refused(runtime, seed, version, content, etag, CONFLICT)
    decide(seed, release, reviewer=COMPLIANCE)
    request_signature(seed, version, content, etag)

    assert [row for row in staff(seed, COMPLIANCE).body["history"] if row["kind"] == kind][0] == returned
    assert [row for row in staff(seed, SIGNER).body["history"] if row["kind"] == kind][0] == returned
    hr_view = staff(seed, HR).body
    assert [row for row in hr_view["history"] if row["kind"] in {"trade_declaration", "conflict_disclosure", "clear_conflict"}] == []
    assert hr_view["disclosures_redacted"] is True
    assert hr_view["active_conflict_count"] == (0 if kind == "trade_declaration" else 1)
    assert receipts(runtime, seed, returned["id"]) == [
        ("people.change_requested", original.body), ("people.change_returned", returned)]


def test_conflicted_compliance_supervisor_cannot_release_their_own_restriction(people):
    """UC-19-C step 3. The conflicted person also holds the deciding duty."""
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    credential = registered(seed, COMPLIANCE)
    approved(seed, "grant", scope(version, seed.now + timedelta(days=5)), subject=COMPLIANCE)
    signing_ready(seed, credential, subject=COMPLIANCE)
    own = {**content, "credential_id": credential}
    disclosure = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, subject=COMPLIANCE, maker=COMPLIANCE)
    clearance = {"disclosure_id": disclosure.body["id"]}
    by_reviewer = propose(seed, "clear_conflict", clearance, subject=COMPLIANCE, maker=REVIEWER)
    by_self = propose(seed, "clear_conflict", clearance, subject=COMPLIANCE, maker=COMPLIANCE)
    before = snapshot(runtime.people, seed)
    for change in (disclosure, by_reviewer, by_self):
        for outcome in ("approve", "return"):
            denied = decide(seed, change, reviewer=COMPLIANCE, outcome=outcome, expect=(403,))
            assert denied.body["code"] == "PEOPLE_MAKER_CHECKER"
        # HR may check other changes, never a declaration or its release.
        assert decide(seed, change, reviewer=CHECKER, expect=(403,)).body["code"] == "PEOPLE_DECISION_DENIED"
    assert snapshot(runtime.people, seed) == before
    refused(runtime, seed, version, own, etag, CONFLICT, actor=COMPLIANCE)


def test_approved_credential_counts_only_from_its_effective_time(people):
    """UC-19-A step 2, E01."""
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    start = seed.now + timedelta(minutes=5)
    valid = iso(start + timedelta(days=5))
    approved(seed, "training", {"course_code": "analyst_report", "valid_until": valid})
    approved(seed, "review", {"review_due_at": valid})
    verified = approved(seed, "qualification", {"credential_id": content["credential_id"], "valid_until": valid},
                        effective=start).body
    assert verified["state"] == "approved" and verified["decided_at"] < verified["effective_at"]
    at(runtime, seed, start - TICK)
    refused(runtime, seed, version, content, etag, MISSING_CREDENTIAL)
    at(runtime, seed, start)
    request_signature(seed, version, content, etag)
    assert staff(seed).body["history"][-1] == verified


@pytest.mark.parametrize("defect", [MISSING_TRAINING, CONFLICT])
def test_expired_assignee_is_replaced_only_by_a_qualified_unconflicted_person(people, defect):
    """UC-19-A step 3 and 4, E02. UC-19-C step 4, E02."""
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"], credential_until=end)
    first = change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER).body["history"]
    grant = scope(version, end + timedelta(hours=1))
    approved(seed, "grant", grant, subject=PROXY)
    qualified_proxy(seed, **({"training_until": end} if defect == MISSING_TRAINING else {}))
    if defect == CONFLICT:
        propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, subject=PROXY, maker=PROXY)

    at(runtime, seed, end)
    refused(runtime, seed, version, content, etag, MISSING_CREDENTIAL)
    with no_business_change(runtime, seed, version):
        # Nobody qualifies. The work stays open and visible to the supervisor.
        waiting = work(seed, SUPERVISOR, version)
        assert waiting["state"] == "ready_to_sign" and waiting["eligible_assignees"] == []
        assert waiting["allowed_actions"] == ["assign"] and waiting["history"] == first
        assert change_work(seed, SUPERVISOR, version, 2, "assign", PROXY, expected=(409,)).body["code"] == defect

    credential = registered(seed, SUBSTITUTE)
    approved(seed, "grant", grant, subject=SUBSTITUTE)
    signing_ready(seed, credential, subject=SUBSTITUTE)
    assert [row["staff_id"] for row in work(seed, SUPERVISOR, version)["eligible_assignees"]] == [seed.actor(SUBSTITUTE)]
    replaced = change_work(seed, SUPERVISOR, version, 2, "assign", SUBSTITUTE).body["history"]
    assert replaced[:1] == first and len(replaced) == 2
    assert (replaced[1]["previous_assignee_id"], replaced[1]["assignee_id"]) == (seed.actor(SIGNER), seed.actor(SUBSTITUTE))
    own = {**content, "credential_id": credential}
    request = request_signature(seed, version, own, etag, actor=SUBSTITUTE)
    assert callback(seed, SUBSTITUTE, version, request, own) == "accepted"
    assert signed_by(seed, version).signer_id == seed.actor(SUBSTITUTE)
    assert latest_event(seed.world, "publication.created", report_version_id=version) is not None
    done = work(seed, SUPERVISOR, version)
    assert done["state"] == "signed" and done["history"] == replaced


def test_requested_approved_effective_and_expired_access_are_distinct(scoped):
    """UC-21-A step 3. Approval ahead of the start time grants nothing yet."""
    service, seed = scoped
    start, end = seed.now + timedelta(minutes=10), seed.now + timedelta(minutes=40)
    body = command(seed)
    body["effective_at"], body["details"]["valid_until"] = iso(start), iso(end)
    principal = PERSONAS_BY_KEY[SUBJECT].principal()
    wanted = {"role": SALES.role, "purpose": SALES.purpose, "classification": SALES.classification,
              "resource_id": SALES.resource}

    def effective(instant):
        service.clock = lambda: instant
        listed, live = active(seed), service.has_scoped_grant(principal, **wanted)
        assert bool(listed) == live
        return listed

    requested = write(seed, HR, path(seed), body).json()
    assert requested["state"] == "requested" and requested["decided_at"] is None
    assert effective(start) == []  # Reaching the start time does not stand in for approval.
    service.clock = lambda: seed.now
    decision = write(seed, CHECKER, f"/changes/{requested['id']}/decision", DECISION, status=200).json()
    assert decision["state"] == "approved" and decision["decided_at"] < decision["effective_at"]
    assert effective(seed.now) == effective(start - TICK) == []
    assert effective(start) == effective(end - TICK) == [requested["id"]]
    assert effective(end) == []
    # Expiry ends the permission without rewriting what was requested and approved.
    assert staff(seed, HR, SUBJECT).body["history"] == [decision]
    assert snapshot(service, seed)[1] == [("people.change_requested", requested), ("people.change_approved", decision)]


def test_returned_periodic_review_expires_until_access_is_narrowed(people):
    """UC-21-A step 4, E01."""
    runtime, seed = people
    version, _, _ = frozen_report(seed)
    other, other_content, other_etag = frozen_report(seed, instrument="0050", title="合成待縮減的研究")
    end = seed.now + timedelta(minutes=5)
    later = end + timedelta(hours=1)
    for resource in (version, other):
        approved(seed, "grant", scope(resource, later), subject=PROXY)
    credential = qualified_proxy(seed, review_until=end)
    wide = staff(seed, HR, PROXY).body["effective_access"]
    assert len(wide) == 2
    renewal = propose(seed, "review", {"review_due_at": iso(later)}, subject=PROXY)
    returned = decide(seed, renewal, outcome="return").body

    at(runtime, seed, end - TICK)
    assert staff(seed, HR, PROXY).body["effective_access"] == wide
    at(runtime, seed, end)
    assert staff(seed, HR, PROXY).body["effective_access"] == []
    own = {**other_content, "credential_id": credential}
    refused(runtime, seed, other, own, other_etag, "PEOPLE_ACCESS_REVIEW_EXPIRED", actor=PROXY)

    approved(seed, "revoke", {"role": ROLE}, subject=PROXY)
    kept = approved(seed, "grant", scope(version, later), subject=PROXY).body
    assert staff(seed, HR, PROXY).body["effective_access"] == []  # Narrowing alone is not a completed review.
    approved(seed, "review", {"review_due_at": iso(later)}, subject=PROXY)
    view = staff(seed, HR, PROXY).body
    assert view["effective_access"] == [kept["id"]]
    assert returned in view["history"] and {*wide} < {row["id"] for row in view["history"]}
    assert work(seed, PROXY, version)["signing_block"] is None
    refused(runtime, seed, other, own, other_etag, "PEOPLE_ROLE_OUT_OF_SCOPE", actor=PROXY)


def test_departure_during_signing_hands_over_open_work_and_keeps_signed_history(people):
    """UC-21-B step 2 and 3."""
    runtime, seed = people
    finished, finished_content, finished_etag = frozen_report(seed)
    version, content, etag = frozen_report(seed, instrument="0050", title="合成離職未完研究")
    signing_ready(seed, content["credential_id"])
    approved(seed, "qualification", {"credential_id": finished_content["credential_id"],
                                     "valid_until": iso(seed.now + timedelta(days=5))})
    change_work(seed, SUPERVISOR, finished, 1, "assign", SIGNER)
    prior = change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER).body["history"]
    request = request_signature(seed, finished, finished_content, finished_etag)
    assert callback(seed, SIGNER, finished, request, finished_content) == "accepted"
    signature = signed_by(seed, finished)
    published = report_version(seed, finished).body
    completed = work(seed, SUPERVISOR, finished)
    abandoned = request_signature(seed, version, content, etag)

    departure = approved(seed, "departure", {}).body
    assert staff(seed).body["staff"]["employment"] == "departed"
    with no_business_change(runtime, seed, version):
        for route in ("/people/staff", "/people/work-items", f"/report-versions/{finished}", f"/report-versions/{version}"):
            seed.call(SIGNER, "GET", route, expect=(401, 403))
        change_work(seed, SIGNER, version, 2, "recuse", expected=(403,))
        request_signature(seed, version, content, etag, expected=(403,))
    # A signature that comes back after the departure is not accepted for the leaver.
    assert callback(seed, SIGNER, version, abandoned, content) == "quarantined"
    assert any(row.reason_code == "PEOPLE_EMPLOYMENT_INACTIVE" for row in m07(seed).audit_events)
    current = report_version(seed, version)
    assert current.body["state"] == "ready_to_sign"

    credential = qualified_proxy(seed)
    approved(seed, "grant", scope(version, seed.now + timedelta(days=5)), subject=PROXY)
    foreign = seed.client.post(f"/api/v1/people/work-items/{version}/actions", headers={
        "Authorization": "Bearer synthetic-other-research-supervisor", "If-Match": '"2"', "Idempotency-Key": str(uuid4()),
    }, json={"action": "assign", "assignee_id": seed.actor(PROXY), "reason": "異租戶",
             "evidence_id": seed.asset("synthetic foreign handover").asset_id})
    assert foreign.status_code == 404
    handover = change_work(seed, SUPERVISOR, version, 2, "assign", PROXY).body["history"]
    assert handover[:1] == prior and handover[1]["previous_assignee_id"] == seed.actor(SIGNER)
    own = {**content, "credential_id": credential}
    accepted = request_signature(seed, version, own, current.etag, actor=PROXY)
    assert callback(seed, PROXY, version, accepted, own) == "accepted"
    assert signed_by(seed, version).signer_id == seed.actor(PROXY)

    left = m07(seed).signature_requests[seed.world.tenant_id, abandoned.body["id"]]
    assert (left.signer_id, left.status) == (seed.actor(SIGNER), "failed")
    assert signed_by(seed, finished) == signature and signature.signer_id == seed.actor(SIGNER)
    assert report_version(seed, finished).body == published
    assert work(seed, SUPERVISOR, finished) == completed
    assert staff(seed).body["history"][-1] == departure
