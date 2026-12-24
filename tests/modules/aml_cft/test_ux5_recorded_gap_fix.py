"""UX5-AML-DEV-14: UC-17-A-E01 stale clear must never override a newer failed screening.

Synthetic identities, evidence and providers only. Runs against the real HTTP routes
and service entrypoints; repository snapshots are read-only assertions.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from longhao_platform.synthetic_seed import iso, onboard_customer
from modules.aml_cft.domain import ActorContext
from modules.aml_cft.ports import FakeApplicationAccess, FakeEvidenceStore, FakeScreeningProvider
from modules.aml_cft.repository import InMemoryRepository
from modules.aml_cft.service import AmlCftService
from qa.test_ux_v4_aml import auth, case_action, check_status, decision, scenario  # noqa: F401
from tests.modules.aml_cft.test_ux5_subflow_behavior import (
    cases_for,
    clearance_events,
    clearances,
    read_case,
    refer,
    report,
    restricted,
    screen,
    state_of,
)

NEUTRAL_BUSINESS_ROLES = (
    "sales",
    "service-agent",
    "finance-operator",
    "platform-admin",
    "compliance-supervisor",
)


def _screening_body(entry, *, policy, identity):
    return {
        "application_id": entry["application_id"],
        "customer_id": entry["customer_id"],
        "kyc_submission_id": entry["kyc_submission_id"],
        "screening_policy_version": policy,
        "scope": ["sanctions"],
        "restricted_identity_asset_id": identity,
        "reason_code": "periodic_review",
    }


def _callback_body(screening_id, result, *, list_version, asset, screened_at):
    return {
        "event_id": str(uuid4()),
        "screening_id": screening_id,
        "provider_ref": "synthetic-watchlist",
        "list_version": list_version,
        "screened_at": iso(screened_at),
        "result": result,
        "restricted_result_asset_id": asset.asset_id,
        "result_sha256": asset.sha256,
    }


@pytest.mark.parametrize("failure", ["error", "timeout"])
def test_stale_clear_never_overrides_newer_screening_error_and_retry_approves(scenario, failure):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成檢核甲", "+886900000101", stop_after="accepted")
    application = entry["application_id"]
    tenant = s.world.tenant_id
    assert check_status(s, "sales", application) == "approved"

    screening_a = screen(s, entry, policy="policy-v1")["id"]
    provider = s.service("M04", "screening")
    provider.failure_mode = "timeout" if failure == "timeout" else None
    screening_b = screen(s, entry, policy="policy-v2")["id"]
    if failure == "error":
        status_b, _asset_b = report(s, screening_b, "error", list_version="list-v18")
        assert status_b == "accepted"
    provider.failure_mode = None

    pending_before = s.call("company-acceptor", "GET", f"/applications/{application}/business-clearance").body
    assert pending_before["decision"] == "pending"
    assert check_status(s, "sales", application) == "pending"

    before = state_of(s)
    screening_a_before = before.screenings[(tenant, screening_a)]
    screening_b_before = before.screenings[(tenant, screening_b)]
    assert screening_b_before.state == "error" and screening_b_before.manual_required is True
    history_before = clearances(s, application)
    assert history_before[-1].safe_reason_code == "manual_required"
    events_before = clearance_events(s, application)
    audits_before = len(before.audit_events)

    # Older screening A reports clear after newer screening B failed.
    status_a, asset_a = report(s, screening_a, "clear", list_version="list-v17")
    assert status_a == "accepted"

    clearance = s.call("company-acceptor", "GET", f"/applications/{application}/business-clearance").body
    assert clearance["decision"] == "pending"
    assert (clearance["id"], clearance["version"]) == (pending_before["id"], pending_before["version"])
    assert check_status(s, "sales", application) == "pending"
    assert s.service("M02", "gates").clearance_port().current(tenant, application).decision == "pending"

    after_stale = state_of(s)
    stored_a = after_stale.screenings[(tenant, screening_a)]
    assert (stored_a.state, stored_a.version, stored_a.expires_at, stored_a.manual_required) == (
        "clear", screening_a_before.version + 1, None, False,
    )
    assert stored_a.result_asset_id == asset_a.asset_id
    assert after_stale.screenings[(tenant, screening_b)] == screening_b_before
    assert clearances(s, application) == history_before
    assert clearance_events(s, application) == events_before
    new_audits = after_stale.audit_events[audits_before:]
    assert [ev.action for ev in new_audits] == [
        "m04.receive_aml_screening",
        "m04.get_business_clearance",
        "m04.list_aml_check_statuses",
    ]
    receive_audit = new_audits[0]
    assert (receive_audit.aggregate_id, receive_audit.aggregate_version, receive_audit.result) == (
        screening_a, stored_a.version, "succeeded",
    )

    # Control: a fresh screening C issued after the failure clears normally.
    screening_c = screen(s, entry, policy="policy-v3")["id"]
    status_c, _asset_c = report(s, screening_c, "clear", list_version="list-v19")
    assert status_c == "accepted"

    approved = s.call("company-acceptor", "GET", f"/applications/{application}/business-clearance").body
    assert approved["decision"] == "approved"
    assert approved["version"] == pending_before["version"] + 1
    assert approved["policy_version"] == "policy-v3"
    assert check_status(s, "sales", application) == "approved"
    assert s.service("M02", "gates").clearance_port().current(tenant, application).decision == "approved"

    final = state_of(s)
    assert final.screenings[(tenant, screening_a)] == stored_a
    assert final.screenings[(tenant, screening_b)] == screening_b_before
    assert clearances(s, application)[:len(history_before)] == history_before
    final_events = clearance_events(s, application)
    assert len(final_events) == len(events_before) + 1
    assert final_events[-1]["payload"]["decision"] == "approved"
    assert not s.world.failures


def test_late_stale_clear_after_retry_recovery_preserves_newer_approval(scenario):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成檢核乙", "+886900000101", stop_after="accepted")
    application = entry["application_id"]
    tenant = s.world.tenant_id

    screening_a = screen(s, entry, policy="policy-v1")["id"]
    screening_b = screen(s, entry, policy="policy-v2")["id"]
    assert report(s, screening_b, "error", list_version="list-v18")[0] == "accepted"
    screening_c = screen(s, entry, policy="policy-v3")["id"]
    assert report(s, screening_c, "clear", list_version="list-v19")[0] == "accepted"

    approved_before = s.call("company-acceptor", "GET", f"/applications/{application}/business-clearance").body
    assert approved_before["decision"] == "approved"
    events_before = clearance_events(s, application)
    screening_b_before = state_of(s).screenings[(tenant, screening_b)]

    assert report(s, screening_a, "clear", list_version="list-v17")[0] == "accepted"

    approved_after = s.call("company-acceptor", "GET", f"/applications/{application}/business-clearance").body
    assert approved_after == approved_before
    assert clearance_events(s, application) == events_before
    after = state_of(s)
    assert after.screenings[(tenant, screening_a)].state == "clear"
    assert after.screenings[(tenant, screening_a)].expires_at is None
    assert after.screenings[(tenant, screening_b)] == screening_b_before
    assert not s.world.failures


def test_same_timestamp_fixed_clock_ordering_blocks_older_clear_and_allows_retry():
    tenant = "10000000-0000-0000-0000-000000000001"
    app_a = "30000000-0000-0000-0000-000000000001"
    app_b = "30000000-0000-0000-0000-000000000002"
    cust_a = "40000000-0000-0000-0000-000000000001"
    cust_b = "40000000-0000-0000-0000-000000000002"
    sub_a = "50000000-0000-0000-0000-000000000001"
    sub_b = "50000000-0000-0000-0000-000000000002"
    ev_1 = "60000000-0000-0000-0000-000000000001"
    ev_2 = "60000000-0000-0000-0000-000000000002"
    fixed_now = datetime(2026, 12, 24, 8, 0, 0, tzinfo=timezone.utc)

    repo = InMemoryRepository()
    evidence = FakeEvidenceStore()
    evidence.add(tenant, ev_1)
    evidence.add(tenant, ev_2)
    access = FakeApplicationAccess()
    access.register(tenant, app_a, cust_a)
    access.register(tenant, app_b, cust_b)
    service = AmlCftService(repo, FakeScreeningProvider(), evidence, access, clock=lambda: fixed_now)

    officer = ActorContext(tenant, "20000000-0000-0000-0000-000000000001", frozenset({"aml_officer"}), principal_type="staff")
    acceptor = ActorContext(tenant, "20000000-0000-0000-0000-000000000004", frozenset({"company_acceptor"}), principal_type="staff")
    adapter = ActorContext(tenant, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")

    def start(app_id, cust_id, sub_id, policy, key):
        return service.start_aml_screening(
            officer,
            {
                "application_id": app_id, "customer_id": cust_id, "kyc_submission_id": sub_id,
                "screening_policy_version": policy, "scope": ["sanctions"],
                "restricted_identity_asset_id": ev_1, "reason_code": "periodic_review",
            },
            idempotency_key=key,
        ).data["id"]

    def cb(screening_id, result, list_version, key):
        return service.receive_aml_screening(
            adapter,
            {
                "event_id": str(uuid4()), "screening_id": screening_id, "provider_ref": "synthetic-watchlist",
                "list_version": list_version, "screened_at": iso(fixed_now), "result": result,
                "restricted_result_asset_id": ev_2, "result_sha256": "a" * 64,
            },
            idempotency_key=key,
            webhook_timestamp=str(int(fixed_now.timestamp())),
            webhook_nonce=uuid4().hex,
            integration_key_id="synthetic-aml-adapter",
        )

    # All created at the exact same timestamp; insertion order breaks ties.
    a = start(app_a, cust_a, sub_a, "policy-v1", "fixed-start-a")
    b = start(app_a, cust_a, sub_a, "policy-v2", "fixed-start-b")
    cb(b, "error", "list-v18", "fixed-cb-b")
    cb(a, "clear", "list-v17", "fixed-cb-a")
    assert service.get_business_clearance(acceptor, app_a).data["decision"] == "pending"

    # A failure on another application does not block app_b's clear.
    other = start(app_b, cust_b, sub_b, "policy-v1", "fixed-start-other")
    cb(other, "clear", "list-v17", "fixed-cb-other")
    assert service.get_business_clearance(acceptor, app_b).data["decision"] == "approved"

    # A newer retry C on app_a clears cleanly while A and B history remain intact.
    c = start(app_a, cust_a, sub_a, "policy-v3", "fixed-start-c")
    cb(c, "clear", "list-v19", "fixed-cb-c")
    assert service.get_business_clearance(acceptor, app_a).data["decision"] == "approved"
    snap = repo.snapshot()
    assert snap.screenings[(tenant, a)].state == "clear"
    assert snap.screenings[(tenant, a)].expires_at is None
    assert snap.screenings[(tenant, b)].state == "error"
    assert snap.screenings[(tenant, b)].manual_required is True
    assert snap.screenings[(tenant, c)].state == "clear"
    assert snap.screenings[(tenant, c)].expires_at is not None


def test_latest_newer_failure_wins_over_earlier_failure_and_intermediate_approval():
    tenant = "10000000-0000-0000-0000-000000000001"
    app_id = "30000000-0000-0000-0000-000000000011"
    cust_id = "40000000-0000-0000-0000-000000000011"
    sub_id = "50000000-0000-0000-0000-000000000011"
    ev_1 = "60000000-0000-0000-0000-000000000011"
    ev_2 = "60000000-0000-0000-0000-000000000012"
    base = datetime(2026, 12, 24, 8, 0, 0, tzinfo=timezone.utc)
    current_time = [base]

    repo = InMemoryRepository()
    evidence = FakeEvidenceStore()
    evidence.add(tenant, ev_1)
    evidence.add(tenant, ev_2)
    access = FakeApplicationAccess()
    access.register(tenant, app_id, cust_id)
    service = AmlCftService(repo, FakeScreeningProvider(), evidence, access, clock=lambda: current_time[0])

    officer = ActorContext(tenant, "20000000-0000-0000-0000-000000000001", frozenset({"aml_officer"}), principal_type="staff")
    acceptor = ActorContext(tenant, "20000000-0000-0000-0000-000000000004", frozenset({"company_acceptor"}), principal_type="staff")
    adapter = ActorContext(tenant, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")

    def start(policy, key):
        return service.start_aml_screening(
            officer,
            {
                "application_id": app_id, "customer_id": cust_id, "kyc_submission_id": sub_id,
                "screening_policy_version": policy, "scope": ["sanctions"],
                "restricted_identity_asset_id": ev_1, "reason_code": "periodic_review",
            },
            idempotency_key=key,
        ).data["id"]

    def cb(screening_id, result, list_version, key):
        return service.receive_aml_screening(
            adapter,
            {
                "event_id": str(uuid4()), "screening_id": screening_id, "provider_ref": "synthetic-watchlist",
                "list_version": list_version, "screened_at": iso(current_time[0]), "result": result,
                "restricted_result_asset_id": ev_2, "result_sha256": "a" * 64,
            },
            idempotency_key=key,
            webhook_timestamp=str(int(current_time[0].timestamp())),
            webhook_nonce=uuid4().hex,
            integration_key_id="synthetic-aml-adapter",
        )

    # t0: start A; t1: B1 fails; t2: C clears; t3: B2 fails.
    a = start("policy-v1", "multi-start-a")
    current_time[0] = base + timedelta(minutes=1)
    b1 = start("policy-v2", "multi-start-b1")
    cb(b1, "error", "list-v18", "multi-cb-b1")
    current_time[0] = base + timedelta(minutes=2)
    c = start("policy-v3", "multi-start-c")
    cb(c, "clear", "list-v19", "multi-cb-c")
    current_time[0] = base + timedelta(minutes=3)
    b2 = start("policy-v4", "multi-start-b2")
    cb(b2, "error", "list-v20", "multi-cb-b2")

    pending_before = service.get_business_clearance(acceptor, app_id).data
    assert pending_before["decision"] == "pending"
    snap_before = repo.snapshot()
    events_before = [
        ev for ev in snap_before.outbox.values()
        if ev.event_type == "business_clearance.changed" and ev.payload["application_id"] == app_id
    ]
    assert service._newer_failed_screening_for(snap_before, snap_before.screenings[(tenant, a)]).id == b2

    # t4: late clear for A must not override B2 (or B1).
    current_time[0] = base + timedelta(minutes=4)
    cb(a, "clear", "list-v17", "multi-cb-a")
    after_stale = service.get_business_clearance(acceptor, app_id).data
    assert after_stale["decision"] == "pending"
    assert (after_stale["id"], after_stale["version"]) == (pending_before["id"], pending_before["version"])

    snap_after = repo.snapshot()
    events_after = [
        ev for ev in snap_after.outbox.values()
        if ev.event_type == "business_clearance.changed" and ev.payload["application_id"] == app_id
    ]
    assert len(events_after) == len(events_before)
    assert snap_after.screenings[(tenant, a)].state == "clear"
    assert snap_after.screenings[(tenant, a)].expires_at is None
    assert snap_after.screenings[(tenant, b1)].state == "error"
    assert snap_after.screenings[(tenant, b1)].manual_required is True
    assert snap_after.screenings[(tenant, b2)].state == "error"
    assert snap_after.screenings[(tenant, b2)].manual_required is True

    # t5: fresh retry D after B2 recovers cleanly.
    current_time[0] = base + timedelta(minutes=5)
    d = start("policy-v5", "multi-start-d")
    cb(d, "clear", "list-v21", "multi-cb-d")
    approved = service.get_business_clearance(acceptor, app_id).data
    assert approved["decision"] == "approved"
    assert approved["version"] == pending_before["version"] + 1
    assert approved["policy_version"] == "policy-v5"


def test_negative_paths_unauthorized_stale_version_and_idempotent_replay(scenario):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成負向甲", "+886900000101", stop_after="accepted")
    application = entry["application_id"]
    tenant = s.world.tenant_id

    # Idempotent replay and payload conflict on start_aml_screening.
    identity = restricted(s, "合成身分資料")
    start_body = _screening_body(entry, policy="policy-v1", identity=identity)
    start_key = f"dev14-start:{uuid4()}"
    r1 = s.client.post("/api/v1/aml/screenings", json=start_body, headers={**auth("aml-officer"), "Idempotency-Key": start_key})
    assert r1.status_code == 202 and r1.headers.get("Idempotency-Replayed") == "false"
    screening_a = r1.json()["id"]
    before_replay = state_of(s)
    r2 = s.client.post("/api/v1/aml/screenings", json=start_body, headers={**auth("aml-officer"), "Idempotency-Key": start_key})
    assert r2.status_code == 202 and r2.headers.get("Idempotency-Replayed") == "true"
    assert r2.json()["id"] == screening_a
    assert len(state_of(s).screenings) == len(before_replay.screenings)
    assert len(state_of(s).jobs) == len(before_replay.jobs)
    assert len(state_of(s).audit_events) == len(before_replay.audit_events)

    conflict = s.client.post(
        "/api/v1/aml/screenings",
        json={**start_body, "screening_policy_version": "policy-conflict"},
        headers={**auth("aml-officer"), "Idempotency-Key": start_key},
    )
    assert conflict.status_code == 409 and conflict.json()["code"] == "idempotency_conflict"

    # Unauthorized roles rejected (403) without mutating state.
    screening_b = screen(s, entry, policy="policy-v2")["id"]
    assert report(s, screening_b, "error", list_version="list-v18")[0] == "accepted"
    asset_a = s.asset(f"result-{uuid4()}", content="合成結果甲", classification="aml_restricted")
    cb_body = _callback_body(screening_a, "clear", list_version="list-v17", asset=asset_a, screened_at=s.now)
    before_unauth = state_of(s)
    for persona in ("sales", "service-agent", "aml-officer"):
        denied = s.call(
            persona, "POST", "/webhooks/aml-screenings", cb_body,
            headers=s.webhook_headers("synthetic-aml-adapter", epoch=True), expect=(403,),
        )
        assert denied.body["code"] == "forbidden"
    assert s.call("sales", "POST", "/aml/screenings", start_body, expect=(403,)).body["code"] == "forbidden"
    assert s.call("sales", "GET", f"/applications/{application}/business-clearance", expect=(403,)).body["code"] == "forbidden"
    after_unauth = state_of(s)
    assert after_unauth.screenings == before_unauth.screenings
    assert after_unauth.clearances == before_unauth.clearances
    assert len(after_unauth.audit_events) == len(before_unauth.audit_events) + 5
    assert all(ev.result == "rejected" for ev in after_unauth.audit_events[len(before_unauth.audit_events):])

    # Idempotent replay and duplicate callback for stale clear on screening A.
    cb_key = f"dev14-cb:{uuid4()}"
    cb1 = s.client.post(
        "/api/v1/webhooks/aml-screenings", json=cb_body,
        headers={**auth("aml-adapter"), "Idempotency-Key": cb_key, **s.webhook_headers("synthetic-aml-adapter", epoch=True)},
    )
    assert cb1.status_code == 202 and cb1.json()["status"] == "accepted"
    assert cb1.headers.get("Idempotency-Replayed") == "false"
    after_cb1 = state_of(s)
    cb2 = s.client.post(
        "/api/v1/webhooks/aml-screenings", json=cb_body,
        headers={**auth("aml-adapter"), "Idempotency-Key": cb_key, **s.webhook_headers("synthetic-aml-adapter", epoch=True)},
    )
    assert cb2.status_code == 202 and cb2.headers.get("Idempotency-Replayed") == "true"
    assert cb2.json() == cb1.json()
    assert len(state_of(s).clearances) == len(after_cb1.clearances)
    assert len(state_of(s).outbox) == len(after_cb1.outbox)
    assert len(state_of(s).audit_events) == len(after_cb1.audit_events)

    dup_status, _dup_asset = report(s, screening_a, "clear", list_version="list-v17")
    assert dup_status == "duplicate"
    assert state_of(s).screenings[(tenant, screening_a)].version == after_cb1.screenings[(tenant, screening_a)].version
    assert len(state_of(s).clearances) == len(after_cb1.clearances)
    assert len(state_of(s).outbox) == len(after_cb1.outbox)

    # Stale version (412) rejected on declaration update.
    decl = after_cb1.declarations[(tenant, after_cb1.declaration_by_application[(tenant, application)])]
    decl_body = {
        "form_version": decl.form_version,
        "declaration_consent_id": decl.declaration_consent_id,
        "restricted_answer_asset_id": decl.restricted_answer_asset_id,
        "restricted_document_ids": [restricted(s, "合成補件一")],
        "customer_signature_id": decl.customer_signature_id,
    }
    updated = s.call("member-a", "POST", f"/applications/{application}/aml-declarations", decl_body, etag='"1"')
    assert updated.etag == '"2"'
    stale = s.call("member-a", "POST", f"/applications/{application}/aml-declarations", decl_body, etag='"1"', expect=(412,))
    assert stale.body["code"] == "stale_version" and stale.body["current_version"] == 2

    # Stale clearance version (412) rejected on company acceptance after retry C approves.
    fresh_entry = onboard_customer(s, config, "member-b", "合成負向乙", "+886900000102", stop_after="screening")
    fresh_app = fresh_entry["application_id"]
    fresh_b = screen(s, fresh_entry, policy="policy-v2")["id"]
    assert report(s, fresh_b, "error", list_version="list-v18")[0] == "accepted"
    assert report(s, fresh_entry["screening_id"], "clear", list_version="list-v17")[0] == "accepted"
    pending_clearance = s.call("company-acceptor", "GET", f"/applications/{fresh_app}/business-clearance").body
    assert pending_clearance["decision"] == "pending"
    fresh_c = screen(s, fresh_entry, policy="policy-v3")["id"]
    assert report(s, fresh_c, "clear", list_version="list-v19")[0] == "accepted"
    contracts_before = len(s.world.modules["M02"].repository.snapshot().contract_by_application)
    app_state = s.call("cms-operator", "GET", f"/applications/{fresh_app}")
    stale_accept = s.call("company-acceptor", "POST", f"/applications/{fresh_app}/company-acceptance", {
        "decision": "accept",
        "package_version_id": config["package_id"],
        "customer_signature_id": fresh_entry["signature_id"],
        "reason_code": "all_gates_passed",
        "kyc_submission_id": fresh_entry["kyc_submission_id"],
        "suitability_assessment_id": fresh_entry["suitability_assessment_id"],
        "business_clearance_id": pending_clearance["id"],
        "intended_effective_at": iso(s.now),
        "payment_condition_version": "payment-terms-2026.11",
    }, etag=app_state.etag, expect=(412,))
    assert stale_accept.body["code"] == "stale_assessment"
    assert len(s.world.modules["M02"].repository.snapshot().contract_by_application) == contracts_before


def test_business_roles_receive_only_neutral_status_and_no_restricted_or_filing_leakage(scenario):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成保密甲", "+886900000101")
    application = entry["application_id"]

    # Create a restricted case with a filing draft containing synthetic secrets.
    case_secret_note = f"合成受限備註-{uuid4()}"
    filing_secret_text = f"合成申報機密-{uuid4()}"
    refer(s, entry["payment_id"])
    case_id = cases_for(s, entry["payment_id"])[0]["id"]
    proof = restricted(s, case_secret_note)
    noted = case_action(s, case_id, read_case(s, case_id).etag, "record_investigation", proof)
    draft = s.call("aml-officer", "POST", f"/aml/cases/{case_id}/filing", {
        "action": "draft",
        "content": filing_secret_text,
        "restricted_evidence_ids": [proof],
    }, etag=noted.etag)
    assert draft.body["state"] == "draft"
    decision(s, case_id, draft.etag, "deny", proof)

    # Second application exercises the stale clear after error path.
    other_entry = onboard_customer(s, config, "member-b", "合成保密乙", "+886900000102", stop_after="accepted")
    other_app = other_entry["application_id"]
    s_a = screen(s, other_entry, policy="policy-v1")["id"]
    s_b = screen(s, other_entry, policy="policy-v2")["id"]
    secret_result = f"合成命中明細-{uuid4()}"
    err_asset = s.asset(f"err-{uuid4()}", content=secret_result, classification="aml_restricted")
    s.call(
        "aml-adapter", "POST", "/webhooks/aml-screenings",
        _callback_body(s_b, "error", list_version="secret-list-v18", asset=err_asset, screened_at=s.now),
        headers=s.webhook_headers("synthetic-aml-adapter", epoch=True),
    )
    report(s, s_a, "clear", list_version="secret-list-v17")

    for persona in NEUTRAL_BUSINESS_ROLES:
        status_page = s.call(persona, "GET", f"/aml/check-statuses?application_id={other_app}").body
        assert status_page["items"] == [{"application_id": other_app, "status": "pending"}]
        for route, body in (
            (f"/aml/cases", None),
            (f"/aml/cases/{case_id}", None),
            (f"/aml/cases/{case_id}/filing", None),
            (f"/aml/cases/{case_id}/filing", {"action": "draft", "content": "合成越權", "restricted_evidence_ids": [proof]}),
        ):
            method = "POST" if body else "GET"
            denied = s.call(persona, method, route, body, etag=draft.etag if body else None, expect=(403,))
            assert denied.body["code"] == "forbidden"
            text = str(denied.body)
            for secret in (case_secret_note, filing_secret_text, secret_result, "secret-list-v18", proof, err_asset.asset_id):
                assert secret not in text

    clearance = s.call("company-acceptor", "GET", f"/applications/{other_app}/business-clearance").body
    assert set(clearance) == {
        "id", "tenant_id", "version", "created_at", "updated_at", "allowed_actions",
        "application_id", "customer_id", "decision", "decided_at", "expires_at", "policy_version",
    }
    assert clearance["decision"] == "pending"
    rendered = str(clearance)
    for forbidden_detail in (s_a, s_b, "manual_required", "error", "secret-list-v18", secret_result, err_asset.asset_id, filing_secret_text, case_secret_note):
        assert forbidden_detail not in rendered

    # Case app remains denied and filing content never leaks into check status.
    assert check_status(s, "sales", application) == "denied"
