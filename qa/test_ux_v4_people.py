"""UC-19 / UC-21 evidence through People, M07 and the actual signing callback."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, iso, publish_research
from longhao_platform.synthetic_world import existing_world, latest_event
from modules.report_signature.ports import QualifiedCredential


PEOPLE = "/people"
SIGNER = "analyst-signer"
HR = "hr-operator"
CHECKER = "hr-supervisor"


class OtherTenant(SyntheticAuthenticator):
    tenant = uuid4()
    _principals = dict(SyntheticAuthenticator._principals)
    for name in ("analyst-signer", "signature-adapter", "hr-supervisor", "research-supervisor"):
        _principals[f"Bearer synthetic-other-{name}"] = replace(
            PERSONAS_BY_KEY[name].principal(), tenant_id=tenant, actor_id=uuid4(),
        )


@pytest.fixture
def people():
    runtime = PlatformRuntime.bootstrap(authenticator=OtherTenant())
    client = TestClient(create_app(runtime))
    return runtime, Seeder(client, existing_world(runtime))


class FrozenReport(Exception):
    def __init__(self, path, body, etag):
        self.path, self.body, self.etag = path, body, etag


def frozen_report(s: Seeder, **kwargs):
    # Existing integration seed uses the real M05/M07/M08 HTTP commands and
    # registers the fake credential immediately before the signing command.
    original = s.call

    def stop_at_signature(persona, method, path, body=None, **headers):
        if method == "POST" and path.startswith("/report-versions/") and path.endswith("/signature"):
            raise FrozenReport(path, body, headers["etag"])
        return original(persona, method, path, body, **headers)

    s.call = stop_at_signature
    try:
        with pytest.raises(FrozenReport) as frozen:
            # This helper builds an intentionally unsigned report so each
            # eligibility prerequisite can be added and denied independently.
            kwargs.setdefault("seed_people", False)
            publish_research(s, **kwargs)
    finally:
        s.call = original
    result = frozen.value
    return result.path.split("/")[2], result.body, result.etag


def staff(s, viewer=HR, subject=SIGNER):
    return s.call(viewer, "GET", f"{PEOPLE}/staff/{s.actor(subject)}")


def propose(s, kind, details, *, subject=SIGNER, maker=HR, effective=None, expected=(201,)):
    current = staff(s, maker, subject)
    return s.call(maker, "POST", f"{PEOPLE}/staff/{s.actor(subject)}/changes", {
        "kind": kind, "details": details, "effective_at": iso(effective or (s.now - timedelta(minutes=1))),
        "reason": "合成人員制度驗收", "evidence_id": s.asset(f"people-{kind}-{uuid4()}").asset_id,
    }, etag=current.etag, expect=expected)


def decide(s, change, *, reviewer=CHECKER, outcome="approve", expect=(200,)):
    return s.call(reviewer, "POST", f"{PEOPLE}/changes/{change.body['id']}/decision",
                  {"decision": outcome, "reason": "核對合成證據及職責分離"}, etag=change.etag, expect=expect)


def approved(s, kind, details, *, subject=SIGNER, maker=HR, reviewer=CHECKER, effective=None):
    change = propose(s, kind, details, subject=subject, maker=maker, effective=effective)
    return decide(s, change, reviewer=reviewer)


def qualification(s, credential, valid_until, *, subject=SIGNER):
    approved(s, "qualification", {"credential_id": credential, "valid_until": iso(valid_until)}, subject=subject)
    approved(s, "training", {"course_code": "analyst_report", "valid_until": iso(s.now + timedelta(days=30))}, subject=subject)


def signing_ready(s, credential, *, credential_until=None, training_until=None, review_until=None, subject=SIGNER):
    default = s.now + timedelta(days=20)
    approved(s, "qualification", {"credential_id": credential, "valid_until": iso(credential_until or default)}, subject=subject)
    approved(s, "training", {"course_code": "analyst_report", "valid_until": iso(training_until or default)}, subject=subject)
    approved(s, "review", {"review_due_at": iso(review_until or default)}, subject=subject)


def report_version(s, identifier):
    return s.call("analyst", "GET", f"/report-versions/{identifier}")


def request_signature(s, identifier, body, etag, *, actor=SIGNER, expected=(202,)):
    return s.call(actor, "POST", f"/report-versions/{identifier}/signature", body, etag=etag, expect=expected)


def callback_body(s, actor, version, request, content):
    signed = s.asset(f"people signed report {version}", content=f"synthetic signed content {version}")
    return {
        "event_id": str(uuid4()), "signature_request_id": request.body["id"],
        "provider_session_ref": request.body["provider_session_ref"], "report_version_id": version,
        "report_content_sha256": content["report_content_sha256"], "bundle_manifest_sha256": content["bundle_manifest_sha256"],
        "verification_result": "verified", "signed_asset_id": signed.asset_id, "signed_file_sha256": signed.sha256,
        "signer_subject_ref": f"subject:{s.actor(actor)}", "signed_at": iso(s.service("M07", "service")._clock()),
        "verification_evidence_asset_id": s.asset("people synthetic verification evidence").asset_id,
    }


def work(s, viewer, version):
    return next(row for row in s.call(viewer, "GET", f"{PEOPLE}/work-items").body["items"]
                if row["report_version_id"] == version)


def change_work(s, viewer, identifier, version, action, assignee=None, expected=(200,)):
    request = {"action": action, "reason": "合成案件改派與迴避", "evidence_id": s.asset(f"work-{uuid4()}").asset_id}
    if assignee:
        request["assignee_id"] = s.actor(assignee)
    return s.call(viewer, "POST", f"{PEOPLE}/work-items/{identifier}/actions", request,
                  etag=f'"{version}"', expect=expected)


def test_staff_lifecycle_maker_checker_access_review_and_evidence_are_traceable(people):
    runtime, s = people
    assert s.call(HR, "GET", f"{PEOPLE}/staff").body["policy"]["status"] == "TBD"
    assert s.call("sales", "GET", f"{PEOPLE}/staff/{s.actor(SIGNER)}", expect=(404,)).body["code"] == "PEOPLE_STAFF_NOT_FOUND"
    assert s.client.get("/api/v1/people/staff", headers={"Authorization": "Bearer synthetic-other-hr-supervisor"}).json()["items"] == []
    denied = s.call("platform-admin", "POST", f"{PEOPLE}/staff/{s.actor(SIGNER)}/changes", {
        "kind": "departure", "details": {}, "effective_at": iso(s.now),
        "reason": "不得直接變更", "evidence_id": s.asset("unauthorized people entry").asset_id,
    }, etag='"1"', expect=(403,))
    assert denied.body["code"] == "PEOPLE_CHANGE_DENIED"

    proposal = propose(s, "transfer", {"roles": ["analyst"]}, maker="hr-maker-checker")
    assert decide(s, proposal, reviewer="hr-maker-checker", expect=(403,)).body["code"] == "PEOPLE_MAKER_CHECKER"
    assert s.client.post(f"/api/v1/people/changes/{proposal.body['id']}/decision", headers={
        "Authorization": "Bearer synthetic-other-hr-supervisor", "Idempotency-Key": "other-tenant-approval",
        "If-Match": proposal.etag,
    }, json={"decision": "approve", "reason": "異租戶"}).status_code == 404
    returned = decide(s, proposal, outcome="return")
    assert returned.body["state"] == "returned"
    assert "analyst_signer" in staff(s).body["staff"]["roles"]
    approved(s, "transfer", {"roles": ["analyst"]})
    assert staff(s).body["staff"]["roles"] == ["analyst"]
    approved(s, "review", {"review_due_at": iso(s.now + timedelta(days=10))})
    assert staff(s).body["staff"]["review_due_at"]
    approved(s, "departure", {})
    assert staff(s).body["staff"]["employment"] == "departed"
    s.call(SIGNER, "GET", f"{PEOPLE}/staff", expect=(403,))
    hire_date = s.now + timedelta(hours=2)
    approved(s, "hire", {"roles": ["analyst"]}, effective=hire_date)
    assert staff(s).body["staff"]["employment"] == "departed"
    runtime.people.clock = lambda: hire_date + timedelta(seconds=1)
    restored = staff(s).body
    assert restored["staff"]["employment"] == "active"
    assert restored["staff"]["roles"] == ["analyst"]
    assert all(row["evidence_id"] and row["decided_at"] and row["maker_id"] != row["checker_id"] for row in restored["history"])
    assert [row["kind"] for row in restored["history"]] == ["transfer", "transfer", "review", "departure", "hire"]


@pytest.mark.parametrize(("expiry", "code"), [
    ("credential_until", "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"),
    ("training_until", "PEOPLE_TRAINING_EXPIRED_OR_MISSING"),
    ("review_until", "PEOPLE_ACCESS_REVIEW_EXPIRED"),
])
def test_eligibility_expires_between_real_signature_request_and_callback(people, expiry, code):
    runtime, s = people
    version, content, etag = frozen_report(s)
    now = datetime.now(timezone.utc)
    valid_until = now + timedelta(minutes=3)
    signing_ready(s, content["credential_id"], **{expiry: valid_until})
    assert work(s, SIGNER, version)["signing_block"] is None
    request = request_signature(s, version, content, etag)
    body = callback_body(s, SIGNER, version, request, content)
    simulated_now = valid_until + timedelta(seconds=1)
    runtime.people.clock = lambda: simulated_now
    s.service("M07", "service")._clock = lambda: simulated_now

    callback = s.call("signature-adapter", "POST", "/webhooks/analyst-signatures", body,
                      headers=s.webhook_headers("m07-signature-provider", signature="valid"))
    assert callback.body["status"] == "quarantined"
    assert latest_event(s.world, "report.signature_verified", report_version_id=version) is None
    assert latest_event(s.world, "publication.created", report_version_id=version) is None
    current = report_version(s, version)
    assert current.body["state"] == "ready_to_sign"
    denied = request_signature(s, version, content, current.etag, expected=(403,))
    assert denied.body["code"] == code
    m07_state = s.world.modules["M07"].repository.snapshot()
    assert len(m07_state.signature_requests) == 1
    assert any(row.reason_code == code for row in m07_state.audit_events)


def test_trade_conflict_recusal_and_reassignment_change_actual_signer(people):
    _runtime, s = people
    version, content, etag = frozen_report(s)
    signing_ready(s, content["credential_id"])
    change_work(s, "research-supervisor", version, 1, "assign", SIGNER)
    trade = propose(s, "trade_declaration", {"period": "2026-12", "instruments": ["TWSE:2330"]}, maker=SIGNER)
    assert trade.body["state"] == "requested"
    assert work(s, SIGNER, version)["signing_block"] == "PEOPLE_INSTRUMENT_CONFLICT"
    decide(s, trade, reviewer="compliance-supervisor")
    blocked = request_signature(s, version, content, etag, expected=(403,))
    assert blocked.body["code"] == "PEOPLE_INSTRUMENT_CONFLICT"
    recused = change_work(s, SIGNER, version, 2, "recuse")
    assert recused.body["assignee_id"] is None

    replacement = "analyst-2"
    credential_id = str(uuid4())
    s.service("M07", "qualifications").register(s.world.tenant_id, s.actor(replacement), credential_id, QualifiedCredential(
        credential_id, s.actor(replacement), "analyst_report", s.now + timedelta(days=60), f"subject:{s.actor(replacement)}",
    ))
    grant_scope = {"role": "analyst_signer", "purpose": "analyst_report", "classification": "research_confidential",
                   "resource_id": version, "valid_until": iso(s.now + timedelta(days=20))}
    approved(s, "grant", grant_scope, subject=replacement)
    signing_ready(s, credential_id, subject=replacement)
    supervisor_view = work(s, "research-supervisor", version)
    assert {p["staff_id"] for p in supervisor_view["eligible_assignees"]} == {s.actor(replacement)}
    assigned = change_work(s, "research-supervisor", version, 3, "assign", replacement)
    assert [row["action"] for row in assigned.body["history"]] == ["assign", "recuse", "assign"]
    replacement_content = {**content, "credential_id": credential_id}
    request = request_signature(s, version, replacement_content, etag, actor=replacement)
    callback = s.call("signature-adapter", "POST", "/webhooks/analyst-signatures",
                      callback_body(s, replacement, version, request, replacement_content),
                      headers=s.webhook_headers("m07-signature-provider", signature="valid"))
    assert callback.body["status"] == "accepted"
    assert latest_event(s.world, "report.signature_verified", report_version_id=version) is not None
    assert latest_event(s.world, "publication.created", report_version_id=version) is not None
    history = work(s, "research-supervisor", version)
    assert history["state"] == "signed" and history["allowed_actions"] == []
    assert [event["action"] for event in history["history"]] == ["assign", "recuse", "assign"]


def test_scoped_delegation_cannot_outlive_grant_or_apply_to_other_reports(people):
    runtime, s = people
    version, content, _etag = frozen_report(s)
    other_version, other_content, other_etag = frozen_report(s, instrument="0050", title="合成第二標的研究")
    replacement = "analyst-2"
    credential_id = str(uuid4())
    s.service("M07", "qualifications").register(s.world.tenant_id, s.actor(replacement), credential_id, QualifiedCredential(
        credential_id, s.actor(replacement), "analyst_report", s.now + timedelta(days=60), f"subject:{s.actor(replacement)}",
    ))
    context = {"role": "analyst_signer", "purpose": "analyst_report", "classification": "research_confidential",
               "resource_id": version, "valid_until": iso(s.now + timedelta(days=10))}
    approved(s, "grant", context)
    signing_ready(s, content["credential_id"])
    delegation = {**context, "delegator_id": s.actor(SIGNER)}
    broad = propose(s, "delegate", {**delegation, "resource_id": None}, subject=replacement)
    assert decide(s, broad, expect=(409,)).body["code"] == "PEOPLE_DELEGATOR_UNAUTHORIZED"
    approved(s, "delegate", delegation, subject=replacement)
    signing_ready(s, credential_id, subject=replacement)
    assert work(s, replacement, version)["signing_block"] is None
    denied = request_signature(s, other_version, {**other_content, "credential_id": credential_id},
                               other_etag, actor=replacement, expected=(403,))
    assert denied.body["code"] == "PEOPLE_ROLE_OUT_OF_SCOPE"
    approved(s, "revoke", {"role": "analyst_signer"})
    assert runtime.people.signing_denial(s.world.tenant_id, s.actor(replacement), version, ("TWSE:2330",),
                                         credential_id, "analyst_report", "research_confidential",
                                         datetime.now(timezone.utc)) == "PEOPLE_ROLE_OUT_OF_SCOPE"



def test_foreign_tenant_cannot_start_signing_or_submit_verified_callback(people):
    _runtime, s = people
    version, content, etag = frozen_report(s)
    wrong_tenant = s.client.post(f"/api/v1/report-versions/{version}/signature", json=content, headers={
        "Authorization": "Bearer synthetic-other-analyst-signer", "If-Match": etag, "Idempotency-Key": "cross-tenant-sign",
    })
    assert wrong_tenant.status_code == 404
    signing_ready(s, content["credential_id"])
    request = request_signature(s, version, content, etag)
    body = callback_body(s, SIGNER, version, request, content)
    wrong_callback = s.client.post("/api/v1/webhooks/analyst-signatures", json=body, headers={
        **s.webhook_headers("m07-signature-provider", signature="valid"),
        "Authorization": "Bearer synthetic-other-signature-adapter", "Idempotency-Key": "cross-tenant-callback",
    })
    assert wrong_callback.status_code == 404
    assert report_version(s, version).body["state"] == "signature_pending"
    assert latest_event(s.world, "report.signature_verified", report_version_id=version) is None
    assert s.client.get("/api/v1/people/work-items", headers={"Authorization": "Bearer synthetic-other-research-supervisor"}).json()["items"] == []


def test_people_configuration_remains_closed_without_synthetic_adapters():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=False), discover_modules=False)
    client = TestClient(create_app(runtime))
    response = client.get("/api/v1/people/staff", headers={"Authorization": PERSONAS_BY_KEY[HR].authorization})
    assert response.status_code == 503
    assert response.json()["code"] == "PEOPLE_POLICY_NOT_CONFIGURED"


def test_periodic_review_expiry_cas_and_idempotent_replies(people):
    runtime, s = people
    version, content, etag = frozen_report(s)
    now = datetime.now(timezone.utc)
    due = now + timedelta(minutes=5)
    qualification(s, content["credential_id"], s.now + timedelta(days=20))
    path = f"{PEOPLE}/staff/{s.actor(SIGNER)}/changes"
    body = {
        "kind": "review", "details": {"review_due_at": iso(due)}, "effective_at": iso(now),
        "reason": "合成職權週期複核", "evidence_id": s.asset("periodic access review").asset_id,
    }
    key = {"Idempotency-Key": "ux4-periodic-review"}
    version_tag = staff(s).etag
    requested = s.call(HR, "POST", path, body, etag=version_tag, headers=key)
    replay = s.call(HR, "POST", path, body, etag=version_tag, headers=key)
    assert requested.body == replay.body and requested.etag == replay.etag
    assert s.call(HR, "POST", path, {**body, "reason": "異內容"}, etag=version_tag, headers=key,
                  expect=(409,)).body["code"] == "PEOPLE_IDEMPOTENCY_CONFLICT"
    assert s.call(HR, "POST", path, body, etag=version_tag, expect=(412,)).body["code"] == "PEOPLE_VERSION_STALE"
    decide(s, requested)
    assert work(s, SIGNER, version)["signing_block"] is None

    runtime.people.clock = lambda: due
    s.service("M07", "service")._clock = lambda: due
    refused = request_signature(s, version, content, etag, expected=(403,))
    assert refused.body["code"] == "PEOPLE_ACCESS_REVIEW_EXPIRED"
    assert s.call(SIGNER, "GET", f"{PEOPLE}/work-items").body["items"] == []


def test_m07_baseline_role_needs_all_three_approved_people_records(people):
    _runtime, s = people
    version, content, etag = frozen_report(s)
    valid = iso(s.now + timedelta(days=10))
    prerequisite = (
        ("PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING", "qualification",
         {"credential_id": content["credential_id"], "valid_until": valid}),
        ("PEOPLE_TRAINING_EXPIRED_OR_MISSING", "training", {"course_code": "analyst_report", "valid_until": valid}),
        ("PEOPLE_ACCESS_REVIEW_MISSING", "review", {"review_due_at": valid}),
    )
    for code, kind, details in prerequisite:
        assert request_signature(s, version, content, etag, expected=(403,)).body["code"] == code
        pending = propose(s, kind, details)
        assert request_signature(s, version, content, etag, expected=(403,)).body["code"] == code
        decide(s, pending)
    request = request_signature(s, version, content, etag)
    callback = s.call("signature-adapter", "POST", "/webhooks/analyst-signatures",
                      callback_body(s, SIGNER, version, request, content),
                      headers=s.webhook_headers("m07-signature-provider", signature="valid"))
    assert callback.body["status"] == "accepted"
    assert latest_event(s.world, "report.signature_verified", report_version_id=version) is not None


def test_people_full_runtime_restart_preserves_approval_work_and_immutable_receipts(tmp_path, monkeypatch):
    database = tmp_path / "people.sqlite3"
    monkeypatch.setenv("LONGHAO_SYNTHETIC_PEOPLE_DB", str(database))
    first = PlatformRuntime.bootstrap(authenticator=OtherTenant())
    s = Seeder(TestClient(create_app(first)), existing_world(first))
    version, content, _etag = frozen_report(s)
    signing_ready(s, content["credential_id"])
    change_work(s, "research-supervisor", version, 1, "assign", SIGNER)
    change_work(s, SIGNER, version, 2, "recuse")
    revoke = propose(s, "revoke", {"role": "analyst_signer"})
    decision_path = f"{PEOPLE}/changes/{revoke.body['id']}/decision"
    decision = {"decision": "approve", "reason": "保留重啟前的撤權及原始決定"}
    key = {"Idempotency-Key": "people-restart-revoke-v1"}
    approved_decision = s.call(CHECKER, "POST", decision_path, decision, etag=revoke.etag, headers=key)
    reference = staff(s).body
    with sqlite3.connect(database) as db:
        sequence = db.execute("SELECT event_type, body FROM people_command ORDER BY sequence").fetchall()
        assert len(sequence) == 10
        assert [event for event, _ in sequence][-4:] == [
            "people.work_assign", "people.work_recuse", "people.change_requested", "people.change_approved",
        ]
        assert json.loads(sequence[-1][1])["checker_id"] == s.actor(CHECKER)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE people_command SET event_type = 'changed'")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM people_command")

    second = PlatformRuntime.bootstrap(authenticator=OtherTenant())
    restarted = Seeder(TestClient(create_app(second)), existing_world(second))
    assert first.people is not second.people
    assert staff(restarted).body == reference
    assert "analyst_signer" not in reference["staff"]["roles"]
    replay = restarted.call(CHECKER, "POST", decision_path, decision, etag=revoke.etag, headers=key)
    assert replay.body == approved_decision.body and replay.etag == approved_decision.etag
    conflict = restarted.call(CHECKER, "POST", decision_path, {**decision, "reason": "覆寫"}, etag=revoke.etag,
                              headers=key, expect=(409,))
    assert conflict.body["code"] == "PEOPLE_IDEMPOTENCY_CONFLICT"
    projection = second.people.repository.read(s.world.tenant_id)
    assert projection.work[version].recusals == {s.actor(SIGNER)}
    assert [entry["action"] for entry in projection.work[version].history] == ["assign", "recuse"]
    assert second.people.repository.read(str(OtherTenant.tenant)).changes == {}
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT count(*) FROM people_command").fetchone() == (len(sequence),)


def test_demo_signing_provisions_eligibility_through_independent_commands(people):
    _runtime, s = people
    result = publish_research(s)
    assert result["stage"] == "published"
    history = staff(s).body["history"]
    assert [event["id"] for event in history] == result["people_approval_ids"]
    assert [event["kind"] for event in history] == ["qualification", "training", "review"]
    assert all(event["state"] == "approved" and event["maker_id"] == s.actor(HR)
               and event["checker_id"] == s.actor(CHECKER) and event["evidence_id"] for event in history)
