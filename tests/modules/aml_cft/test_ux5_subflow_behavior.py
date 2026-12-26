"""UC-17-A, B and D through the real HTTP routes: normal, returned and recovered.

Reuses the synthetic fourteen-module scenario from qa/test_ux_v4_aml.py. Repository
snapshots are only read, to count side effects and compare stored originals.
Product gaps found while writing these cases are not asserted as correct here; they
are listed with a runnable reproduction in ux5-subflow-behavior.md.
"""
from datetime import timedelta
from uuid import uuid4

import pytest

from longhao_platform.synthetic_seed import SERVICE_CODE, TAX_MAPPING_VERSION, iso, onboard_customer
from modules.aml_cft.domain import ActorContext
from qa.test_ux_v4_aml import auth, case_action, check_status, decision, scenario  # noqa: F401
from qa.test_ux_v4_finance import refund_body
from workers.tasks.aml_cft.tasks import RetentionSweeper

BUSINESS_ROLES = (
    "sales", "sales-supervisor", "service-agent", "service-supervisor", "finance-operator", "finance-checker",
    "cms-operator", "company-acceptor", "compliance-supervisor", "platform-admin",
)


def state_of(s):
    return s.world.modules["M04"].repository.snapshot()


def restricted(s, content):
    return s.asset(f"aml-{uuid4()}", content=content, classification="aml_restricted").asset_id


def screen(s, entry, *, policy, expect=(202,), identity=None):
    return s.call("aml-officer", "POST", "/aml/screenings", {
        "application_id": entry["application_id"], "customer_id": entry["customer_id"],
        "kyc_submission_id": entry["kyc_submission_id"], "screening_policy_version": policy, "scope": ["sanctions"],
        "restricted_identity_asset_id": identity or restricted(s, "合成身分資料"), "reason_code": "periodic_review",
    }, expect=expect).body


def report(s, screening_id, result, *, list_version, screened_at=None):
    """The provider's callback; returns the receipt status and the restricted result asset."""
    asset = s.asset(f"result-{uuid4()}", content=f"合成名單結果 {uuid4()}", classification="aml_restricted")
    receipt = s.call("aml-adapter", "POST", "/webhooks/aml-screenings", {
        "event_id": str(uuid4()), "screening_id": screening_id, "provider_ref": "synthetic-watchlist",
        "list_version": list_version, "screened_at": iso(screened_at or s.now), "result": result,
        "restricted_result_asset_id": asset.asset_id, "result_sha256": asset.sha256,
    }, headers=s.webhook_headers("synthetic-aml-adapter", epoch=True))
    return receipt.body["status"], asset


def cases_for(s, reference):
    return s.call("aml-officer", "GET", f"/aml/cases?reference={reference}").body["items"]


def recorded(case):
    """The case itself. neutral_status is a live view of the application, not part of its history."""
    return {name: value for name, value in case.body.items() if name != "neutral_status"}


def read_case(s, case_id):
    return s.call("aml-supervisor", "GET", f"/aml/cases/{case_id}")


def refer(s, payment_id, *, persona="finance-operator", key=None):
    response = s.client.post("/api/v1/aml/payment-referrals", json={"original_payment_id": payment_id},
                             headers={**auth(persona), "Idempotency-Key": key or f"refer:{uuid4()}"})
    assert response.status_code == 202 and response.json() == {"status": "received"}
    return response


def clearances(s, application_id):
    state = state_of(s)
    return [state.clearances[(s.world.tenant_id, ref)]
            for ref in state.clearance_by_application[(s.world.tenant_id, application_id)]]


def clearance_events(s, application_id):
    return [row for row in s.world.events
            if row["event_type"] == "business_clearance.changed" and row["payload"]["application_id"] == application_id]


def assert_business_roles_cannot_touch(s, case_id, etag, evidence_id, secrets):
    """Reading, investigating, deciding and filing are all refused, without leaking restricted content."""
    path = f"/aml/cases/{case_id}"
    action = {"action": "record_investigation", "reason_code": "customer_is_waiting", "restricted_note_asset_id": evidence_id}
    release = {"decision": "approve", "risk_level": "low", "reason_code": "renewal_value", "restricted_evidence_ids": [evidence_id]}
    filing = {"action": "draft", "content": "合成越權內容", "restricted_evidence_ids": [evidence_id]}
    for persona in BUSINESS_ROLES:
        for method, route, body in (
            ("GET", path, None), ("GET", f"/aml/cases?reference={case_id}", None), ("GET", f"{path}/filing", None),
            ("POST", f"{path}/actions", action), ("POST", f"{path}/decision", release), ("POST", f"{path}/filing", filing),
        ):
            denied = s.call(persona, method, route, body, etag=etag if body else None, expect=(403,))
            assert denied.body["code"] == "forbidden"
            assert not [secret for secret in secrets if secret in str(denied.body)]


def denied_payment_case(s, config):
    """An effective customer whose original payment was referred, investigated and denied."""
    entry = onboard_customer(s, config, "member-a", "合成限制甲", "+886900000101")
    refer(s, entry["payment_id"])
    case_id = cases_for(s, entry["payment_id"])[0]["id"]
    noted = case_action(s, case_id, read_case(s, case_id).etag, "record_investigation", restricted(s, "合成原限制理由"))
    decision(s, case_id, noted.etag, "deny", restricted(s, "合成原核決依據"))
    assert check_status(s, "sales", entry["application_id"]) == "denied"
    return entry, case_id


def review_case(s, entry, original_case_id, result, *, list_version):
    """New evidence on a decided restriction arrives as a new screening and a new restricted case."""
    status, asset = report(s, screen(s, entry, policy="policy-review")["id"], result, list_version=list_version)
    assert status == "accepted"
    opened = [row for row in cases_for(s, entry["application_id"]) if row["id"] != original_case_id]
    assert len(opened) == 1
    return opened[0]["id"], asset


# ---- UC-17-A ----------------------------------------------------------------


def test_a_n01_company_acceptance_waits_for_the_exact_neutral_decision(scenario):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成承接甲", "+886900000101", stop_after="screening")
    application = entry["application_id"]
    report(s, entry["screening_id"], "possible_match", list_version="list-v17")
    path = f"/applications/{application}/company-acceptance"

    def accept(clearance_id, expect):
        current = s.call("cms-operator", "GET", f"/applications/{application}")
        return s.call("company-acceptor", "POST", path, {
            "decision": "accept", "package_version_id": config["package_id"], "customer_signature_id": entry["signature_id"],
            "reason_code": "all_gates_passed", "kyc_submission_id": entry["kyc_submission_id"],
            "suitability_assessment_id": entry["suitability_assessment_id"], "business_clearance_id": clearance_id,
            "intended_effective_at": iso(s.now), "payment_condition_version": "payment-terms-2026.11",
        }, etag=current.etag, expect=expect)

    def neutral():
        return s.call("company-acceptor", "GET", f"/applications/{application}/business-clearance").body

    contracts = s.world.modules["M02"].repository
    waiting = neutral()
    assert waiting["decision"] == "pending"
    assert accept(waiting["id"], (422,)).body["code"] == "gate_not_satisfied"
    assert not contracts.snapshot().contract_by_application

    case_id = cases_for(s, application)[0]["id"]
    note = restricted(s, "合成同名差異比對")
    noted = case_action(s, case_id, read_case(s, case_id).etag, "record_investigation", note)
    decision(s, case_id, noted.etag, "approve", note)
    released = neutral()
    assert released["decision"] == "approved" and released["version"] == waiting["version"] + 1
    for secret in (case_id, note, "possible_match", "synthetic_approve", "list-v17"):
        assert secret not in str(released)

    # The superseded pending version cannot be used even though the relationship is now clear.
    assert accept(waiting["id"], (412,)).body["code"] == "stale_assessment"
    assert accept(released["id"], (200, 201)).body["contract_id"]
    assert len(contracts.snapshot().contract_by_application) == 1
    assert not s.world.failures


@pytest.mark.parametrize("failure", ["timeout", "error"])
def test_a_e01_failed_recheck_is_never_a_pass_and_survives_the_retry(scenario, failure):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成供應商甲", "+886900000101", stop_after="accepted")
    application = entry["application_id"]
    assert check_status(s, "sales", application) == "approved"

    provider = s.service("M04", "screening")
    provider.failure_mode = "timeout" if failure == "timeout" else None
    failed_id = screen(s, entry, policy="policy-v1")["id"]
    if failure == "error":
        assert report(s, failed_id, "error", list_version="list-v17")[0] == "accepted"
    key = (s.world.tenant_id, failed_id)
    failed = state_of(s).screenings[key]
    assert failed.state == "error" and failed.manual_required
    assert check_status(s, "sales", application) == "pending"

    # A late "clear" for the failed request is acknowledged but cannot turn it into a pass.
    assert report(s, failed_id, "clear", list_version="list-v17")[0] == "duplicate"
    assert state_of(s).screenings[key] == failed
    assert check_status(s, "sales", application) == "pending"

    provider.failure_mode = None
    retry_id = screen(s, entry, policy="policy-v2")["id"]
    assert check_status(s, "sales", application) == "pending"  # Requested again is still not a result.
    assert report(s, retry_id, "clear", list_version="list-v18")[0] == "accepted"
    assert check_status(s, "sales", application) == "approved"

    after = state_of(s)
    retried = after.screenings[(s.world.tenant_id, retry_id)]
    assert (retried.policy_version, retried.list_version) == ("policy-v2", "list-v18")
    assert after.screenings[key] == failed
    assert len(after.screenings) == 3 and not after.cases
    assert [row.decision for row in clearances(s, application)] == ["approved", "pending", "approved"]
    assert [row["payload"]["decision"] for row in clearance_events(s, application)] == ["approved", "pending", "approved"]
    failures = [row for row in after.audit_events if row.aggregate_id == failed_id and row.aggregate_version == failed.version]
    assert failures
    assert not s.world.failures


def test_a_e01_missing_data_or_no_reply_stays_unfinished_until_supplemented(scenario):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成補正甲", "+886900000101", stop_after="screening")
    application = entry["application_id"]
    before = state_of(s)
    assert before.screenings[(s.world.tenant_id, entry["screening_id"])].state == "pending"
    assert check_status(s, "sales", application) == "pending"
    refused = screen(s, entry, policy="policy-v1", identity=str(uuid4()), expect=(422,))
    assert refused["code"] == "evidence_not_found"
    assert len(state_of(s).screenings) == 1 and len(state_of(s).jobs) == len(before.jobs)

    declaration = before.declarations[(s.world.tenant_id, before.declaration_by_application[(s.world.tenant_id, application)])]
    path = f"/applications/{application}/aml-declarations"
    body = {
        "form_version": declaration.form_version, "declaration_consent_id": declaration.declaration_consent_id,
        "restricted_answer_asset_id": declaration.restricted_answer_asset_id, "restricted_document_ids": [],
        "customer_signature_id": declaration.customer_signature_id,
    }
    incomplete = s.call("member-a", "POST", path, body, etag='"1"')
    assert incomplete.body["state"] == "requires_information" and incomplete.etag == '"2"'
    supplement = restricted(s, "合成客戶補件")
    complete = {**body, "restricted_document_ids": [supplement]}
    s.call("member-a", "POST", path, complete, etag='"1"', expect=(412,))
    received = s.call("member-a", "POST", path, complete, etag=incomplete.etag)
    assert received.body["state"] == "received" and received.body["is_business_clearance"] is False
    assert check_status(s, "sales", application) == "pending"  # The customer's own statement is not a check.

    assert report(s, entry["screening_id"], "clear", list_version="list-v17")[0] == "accepted"
    assert check_status(s, "sales", application) == "approved"
    assert not s.world.failures


@pytest.mark.parametrize(("outcome", "status"), [("approve", "approved"), ("deny", "denied")])
def test_a_e02_periodic_risk_gets_its_own_decision_beside_the_original(scenario, outcome, status):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成週期甲", "+886900000101", stop_after="screening")
    application = entry["application_id"]
    report(s, entry["screening_id"], "possible_match", list_version="list-v17")
    first_id = cases_for(s, application)[0]["id"]
    note = restricted(s, "合成首次排除依據")
    decision(s, first_id, case_action(s, first_id, read_case(s, first_id).etag, "record_investigation", note).etag, "approve", note)
    original, history = recorded(read_case(s, first_id)), clearances(s, application)
    first_screening = state_of(s).screenings[(s.world.tenant_id, entry["screening_id"])]

    periodic_id = screen(s, entry, policy="policy-v2")["id"]
    report(s, periodic_id, "possible_match", list_version="list-v18")
    assert check_status(s, "sales", application) == "pending"
    side_by_side = {row["id"]: row for row in cases_for(s, application)}
    assert len(side_by_side) == 2 and side_by_side[first_id]["state"] == "cleared"
    review_id = next(ref for ref in side_by_side if ref != first_id)
    opened = read_case(s, review_id)
    assert [(row["list_version"], row["policy_version"]) for row in opened.body["screenings"]] == [("list-v18", "policy-v2")]
    assert [row["list_version"] for row in original["screenings"]] == ["list-v17"]

    new_note = restricted(s, "合成週期新證據")
    edd = case_action(s, review_id, opened.etag, "request_edd", new_note)
    decision(s, review_id, edd.etag, outcome, new_note, persona="aml-officer", expect=(403,))
    decision(s, review_id, opened.etag, outcome, new_note, expect=(412,))
    assert check_status(s, "sales", application) == "pending"
    decision(s, review_id, edd.etag, outcome, new_note)
    assert check_status(s, "sales", application) == status

    assert recorded(read_case(s, first_id)) == original
    assert state_of(s).screenings[(s.world.tenant_id, entry["screening_id"])] == first_screening
    assert clearances(s, application)[:len(history)] == history
    assert [row.decision for row in clearances(s, application)[len(history):]] == ["pending", "pending", status]
    assert not s.world.failures


# ---- UC-17-B ----------------------------------------------------------------


def test_b_n01_supplemented_edd_keeps_one_transaction_and_other_services(scenario):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成付款甲", "+886900000101")
    application, payment = entry["application_id"], entry["payment_id"]
    other = {**entry, "application_id": s.call("cms-operator", "POST", "/applications", {
        "customer_id": entry["customer_id"], "package_version_id": config["package_id"], "intent": "new",
        "service_selections": [{"service_code": SERVICE_CODE, "offer_version": "offer-2026.11", "quantity": 1,
                                "billing_interval": "year", "quoted_price": {"amount": "36000.00", "currency": "TWD"},
                                "tax_mapping_version": TAX_MAPPING_VERSION}],
    }).body["id"]}
    report(s, screen(s, other, policy="policy-v1")["id"], "clear", list_version="list-v17")
    unrelated = clearances(s, other["application_id"])
    payments = len(s.world.modules["M14"].repository.snapshot().payments)

    refer(s, payment)
    case_id = cases_for(s, payment)[0]["id"]
    opened = read_case(s, case_id)
    assert (opened.body["customer_id"], opened.body["application_id"]) == (entry["customer_id"], application)
    assert [row["original_payment_id"] for row in opened.body["third_party_payments"]] == [payment]

    due_at = iso(s.now + timedelta(days=3))
    question = restricted(s, "合成付款關係問題")
    edd = s.call("aml-officer", "POST", f"/aml/cases/{case_id}/actions", {
        "action": "request_edd", "reason_code": "payer_relationship", "restricted_note_asset_id": question, "due_at": due_at,
    }, etag=opened.etag)
    assert edd.body["state"] == "under_review" and edd.body["next_review_due_at"][:19] == due_at[:19]
    answer = restricted(s, "合成付款人關係證明")
    compared = s.call("aml-officer", "POST", f"/aml/cases/{case_id}/actions", {
        "action": "record_investigation", "reason_code": "relationship_compared",
        "restricted_note_asset_id": restricted(s, "合成新舊證據比對"), "restricted_evidence_ids": [answer],
    }, etag=edd.etag)
    assert check_status(s, "finance-operator", application) == "pending"  # A rule hit is not yet a conclusion.
    decision(s, case_id, compared.etag, "approve", answer)
    assert check_status(s, "finance-operator", application) == "approved"

    # Sending the decided transaction again, by either finance role, neither reopens nor duplicates it.
    before = state_of(s)
    refer(s, payment)
    refer(s, payment, persona="finance-checker")
    after = state_of(s)
    assert len(after.cases) == 1 and after.cases == before.cases and after.clearances == before.clearances
    assert len(after.outbox) == len(before.outbox)
    assert check_status(s, "finance-operator", application) == "approved"

    closed = read_case(s, case_id).body
    assert {question, answer} <= set(closed["restricted_evidence_ids"])
    assert [row["action"] for row in closed["actions"]] == ["request_edd", "record_investigation", "decision_approve"]
    assert [row.decision for row in clearances(s, application)] == ["approved", "pending", "pending", "approved"]
    assert clearances(s, other["application_id"]) == unrelated
    assert check_status(s, "finance-operator", other["application_id"]) == "approved"
    assert len(s.world.modules["M14"].repository.snapshot().payments) == payments
    for event in clearance_events(s, application):
        assert set(event["payload"]) == {"clearance_id", "application_id", "decision", "expires_at"}
    assert not s.world.failures


def test_b_e01_unanswered_or_contradictory_evidence_keeps_the_restriction(scenario, monkeypatch):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成未補甲", "+886900000101")
    application = entry["application_id"]
    refer(s, entry["payment_id"])
    case_id = cases_for(s, entry["payment_id"])[0]["id"]
    etag = read_case(s, case_id).etag
    gaps = ["payer_relationship", "source_of_funds"]
    for reason in gaps:
        etag = s.call("aml-officer", "POST", f"/aml/cases/{case_id}/actions", {
            "action": "request_edd", "reason_code": reason, "restricted_note_asset_id": restricted(s, f"合成缺口 {reason}"),
            "due_at": iso(s.now + timedelta(days=3)),
        }, etag=etag).etag

    # Well past the deadline and past the pending clearance's own validity.
    monkeypatch.setattr(s.service("M04", "service"), "_clock", lambda: s.now + timedelta(days=30))
    overdue = read_case(s, case_id)
    assert overdue.etag == etag and overdue.body["state"] == "under_review"
    assert overdue.body["next_review_due_at"] < iso(s.now + timedelta(days=30))
    assert [row["reason_code"] for row in overdue.body["actions"]] == gaps
    assert check_status(s, "finance-operator", application) == "pending"

    conflicting = restricted(s, "合成前後矛盾說明")
    returned = s.call("aml-supervisor", "POST", f"/aml/cases/{case_id}/decision", {
        "decision": "request_information", "risk_level": "high", "reason_code": "payer_statement_conflict",
        "restricted_evidence_ids": [conflicting],
    }, etag=etag)
    assert returned.body["decision"] == "pending"
    current = read_case(s, case_id)
    assert current.body["state"] == "under_review"
    before = state_of(s)
    assert_business_roles_cannot_touch(s, case_id, current.etag, conflicting, [conflicting, "合成前後矛盾說明", *gaps])
    for evidence in ([], [str(uuid4())]):
        s.call("aml-supervisor", "POST", f"/aml/cases/{case_id}/decision", {
            "decision": "approve", "risk_level": "low", "reason_code": "no_proof", "restricted_evidence_ids": evidence,
        }, etag=current.etag, expect=(422,))
    after = state_of(s)
    assert (after.cases, after.case_actions, after.clearances, after.filings) == (
        before.cases, before.case_actions, before.clearances, before.filings)
    assert check_status(s, "finance-operator", application) == "pending"

    proof = restricted(s, "合成可信付款證明")
    compared = case_action(s, case_id, current.etag, "record_investigation", proof)
    decision(s, case_id, compared.etag, "approve", proof)
    assert check_status(s, "finance-operator", application) == "approved"
    closed = read_case(s, case_id).body
    assert [row["reason_code"] for row in closed["actions"]][:3] == [*gaps, "payer_statement_conflict"]
    assert conflicting in closed["restricted_evidence_ids"] and proof in closed["restricted_evidence_ids"]
    assert not s.world.failures


def test_b_e02_refund_review_returns_to_the_same_refund(scenario):
    """Covers the original refund's identity. The payee lock itself does not exist yet: see gap G1."""
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成退款甲", "+886900000101")
    payment = entry["payment_id"]
    body = refund_body(s, entry, "36000.00", unearned="34285.71", tax="1714.29")
    preview = s.call("finance-operator", "POST", "/finance/refunds/preview", body).body
    body["preview_sha256"] = preview["preview_sha256"]
    key = {"Idempotency-Key": f"refund:{uuid4()}"}
    refund = s.call("finance-operator", "POST", "/finance/refunds", body, headers=key)
    path = f"/finance/refunds/{refund.body['id']}"
    # A client cannot name another recipient on the refund.
    s.call("finance-operator", "POST", "/finance/refunds", {**body, "payee_account": "synthetic-third-party"}, expect=(422,))

    first_key = f"refer:{uuid4()}"
    refer(s, payment, key=first_key)
    assert refer(s, payment, key=first_key).headers["Idempotency-Replayed"] == "true"
    refer(s, payment, persona="finance-checker")
    cases = cases_for(s, payment)
    assert len(cases) == 1 and len(state_of(s).cases) == 1
    assert len([row for row in s.world.events if row["event_type"] == "aml.case_changed"]) == 1

    # While AML reviews: the same command replays and a second refund of the same money is refused.
    replay = s.client.post("/api/v1/finance/refunds", json=body, headers={**auth("finance-operator"), **key})
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json()["id"] == refund.body["id"]
    assert s.call("finance-operator", "POST", "/finance/refunds", body, expect=(409,)).body["code"] == "refund_amount_exceeds_payment"

    case_id = cases[0]["id"]
    proof = restricted(s, "合成合法受款路徑")
    noted = case_action(s, case_id, read_case(s, case_id).etag, "request_edd", proof)
    decision(s, case_id, noted.etag, "approve", proof)
    waiting = s.call("finance-checker", "GET", path)
    assert waiting.body == {**refund.body, "allowed_actions": waiting.body["allowed_actions"]} and waiting.etag == refund.etag

    approved = s.call("finance-checker", "POST", f"{path}/approval", {
        "decision": "approve", "reason_code": "synthetic_checker_review",
        "evidence_asset_ids": [s.asset(f"refund review {uuid4()}").asset_id],
    }, etag=waiting.etag)
    provider, provider_key = s.service("M14", "refund_provider"), f"refund-{uuid4()}"
    provider.register(provider_key, "timeout")
    sent = s.call("refund-service", "POST", f"{path}/execution", {
        "approval_record_id": refund.body["id"], "original_payment_id": payment,
        "provider_idempotency_key": provider_key, "last_provider_status": "not_submitted",
    }, etag=approved.etag)
    assert sent.body["id"] == refund.body["id"] and sent.body["state"] == "reconciliation_required"
    assert provider.submit_calls == [provider_key]
    assert [row["id"] for row in s.call("finance-checker", "GET", "/finance/refunds").body["items"]] == [refund.body["id"]]
    assert not s.world.failures


# ---- UC-17-D ----------------------------------------------------------------


def test_d_n01_release_is_a_new_effective_event_and_keeps_the_original(scenario):
    """Release and history. Opening the review inside the original case is gap G2."""
    s, config = scenario
    entry, original_id = denied_payment_case(s, config)
    application = entry["application_id"]
    supervisor = ActorContext(s.world.tenant_id, s.actor("aml-supervisor"), frozenset({"aml_supervisor"}))
    s.service("M04", "service").apply_legal_hold(supervisor, original_id, reason_code="synthetic_preservation")
    original, history = read_case(s, original_id), clearances(s, application)
    events = len(clearance_events(s, application))

    review_id, asset = review_case(s, entry, original_id, "edd_required", list_version="list-v18")
    opened = read_case(s, review_id)
    assert opened.body["evidence_previews"] == [{"asset_id": asset.asset_id, "text": asset.content}]
    proof = restricted(s, "合成解除條件證明")
    noted = case_action(s, review_id, opened.etag, "record_investigation", proof)
    assert check_status(s, "sales", application) == "pending"
    released = decision(s, review_id, noted.etag, "approve", proof)
    assert released.body["decision"] == "approved" and check_status(s, "sales", application) == "approved"

    fresh = clearance_events(s, application)[events:]
    assert [row["payload"]["decision"] for row in fresh] == ["pending", "approved"]
    assert fresh[-1]["payload"]["clearance_id"] == released.body["id"]
    assert clearances(s, application)[:len(history)] == history
    after = read_case(s, original_id)
    assert recorded(after) == recorded(original) and after.etag == original.etag
    assert after.body["state"] == "rejected"

    # Releasing the relationship does not release preservation of the original case.
    repository = s.world.modules["M04"].repository
    swept = RetentionSweeper(repository).sweep(s.world.tenant_id)
    assert (swept.skipped_hold, swept.retained) == (1, 1)
    assert recorded(read_case(s, original_id)) == recorded(original)
    assert not s.world.failures


def test_d_e01_insufficient_evidence_never_releases_and_business_cannot_override(scenario):
    s, config = scenario
    entry, original_id = denied_payment_case(s, config)
    application = entry["application_id"]
    original = read_case(s, original_id)

    # Neither an outdated nor a current clean result approves the denied relationship. That it also
    # stays denied is covered by test_ux5_subflow_gap_fixes.py.
    for age in (200, 0):
        report(s, screen(s, entry, policy="policy-review")["id"], "clear", list_version="list-v18",
               screened_at=s.now - timedelta(days=age))
        assert check_status(s, "sales", application) != "approved"
    late = restricted(s, "合成客戶催促")
    refused = decision(s, original_id, original.etag, "approve", late, expect=(409,))
    assert refused.body["code"] == "case_already_decided"

    review_id, asset = review_case(s, entry, original_id, "identity_conflict", list_version="list-v19")
    draft = s.call("aml-officer", "POST", f"/aml/cases/{review_id}/filing", {
        "action": "draft", "content": "合成申報內容", "restricted_evidence_ids": [asset.asset_id],
    }, etag=read_case(s, review_id).etag)
    returned = decision(s, review_id, draft.etag, "request_information", late)
    assert returned.body["decision"] == "pending"
    current = read_case(s, review_id)
    assert current.body["state"] == "under_review" and current.body["next_review_due_at"]
    before = state_of(s)
    assert_business_roles_cannot_touch(s, review_id, current.etag, late, [asset.asset_id, asset.content, "合成申報內容", late])
    for persona in BUSINESS_ROLES:
        s.call(persona, "POST", "/aml/screenings", {}, expect=(403,))
    after = state_of(s)
    assert (after.cases, after.case_actions, after.clearances, after.filings, after.screenings) == (
        before.cases, before.case_actions, before.clearances, before.filings, before.screenings)
    assert check_status(s, "sales", application) == "pending"

    proof = restricted(s, "合成新到可信證據")
    noted = case_action(s, review_id, current.etag, "record_investigation", proof)
    decision(s, review_id, noted.etag, "approve", proof)
    assert check_status(s, "sales", application) == "approved"
    assert recorded(read_case(s, original_id)) == recorded(original)
    assert not s.world.failures


def test_d_e02_decision_stands_while_business_sync_is_down_then_same_event_applies(scenario, monkeypatch):
    s, config = scenario
    entry, original_id = denied_payment_case(s, config)
    application = entry["application_id"]
    review_id, _asset = review_case(s, entry, original_id, "edd_required", list_version="list-v18")
    proof = restricted(s, "合成解除證據")
    noted = case_action(s, review_id, read_case(s, review_id).etag, "record_investigation", proof)
    gate = s.service("M02", "gates").clearance_port()

    def effective():
        return gate.current(s.world.tenant_id, application)

    earlier = effective()
    assert earlier.decision == "pending"
    body = {"decision": "approve", "risk_level": "standard", "reason_code": "conditions_met", "restricted_evidence_ids": [proof]}
    headers = {**auth("aml-supervisor"), "If-Match": noted.etag, "Idempotency-Key": f"release:{uuid4()}"}
    path = f"/api/v1/aml/cases/{review_id}/decision"
    with monkeypatch.context() as outage:
        outage.setattr(s.world, "relay", lambda **_: 0)
        released = s.client.post(path, json=body, headers=headers)
        assert released.status_code == 200 and released.json()["decision"] == "approved"
        assert read_case(s, review_id).body["state"] == "cleared"
        assert effective() == earlier  # Decided by AML, not yet effective for the business.
        replay = s.client.post(path, json=body, headers=headers)
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == released.json()
    history = clearances(s, application)
    stored = [row for row in state_of(s).outbox.values() if row.payload.get("clearance_id") == released.json()["id"]]
    assert len(stored) == 1 and history[-1].id == released.json()["id"]

    s.world.relay()
    assert (effective().clearance_id, effective().decision, effective().version) == (
        released.json()["id"], "approved", released.json()["version"])
    delivered = [row for row in clearance_events(s, application) if row["payload"]["clearance_id"] == released.json()["id"]]
    assert [row["event_id"] for row in delivered] == [stored[0].event_id]

    # Replaying the original event is recognised downstream; nothing is decided twice.
    jobs = len(s.world.modules["M02"].repository.snapshot().jobs)
    assert s.world.modules["M02"].consumer.consume(delivered[0]).status == "duplicate"
    assert len(s.world.modules["M02"].repository.snapshot().jobs) == jobs
    assert clearances(s, application) == history
    assert read_case(s, original_id).body["state"] == "rejected"
    assert not s.world.failures
