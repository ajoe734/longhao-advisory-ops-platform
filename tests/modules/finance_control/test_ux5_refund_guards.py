"""UC-16 refund safeguards through the registered M14 and M04 HTTP routes."""
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from modules.aml_cft.domain import ActorContext as ReviewActor
from modules.finance_control.domain import ConflictError, money_to_api, wire_time
from modules.finance_control.http import create_fastapi_router
from modules.finance_control.ports import RefundEligibility, RefundProviderResult
from tests.diagnostics.test_ux5_finance_control_persistence import (
    ASSET, NOW, OPERATOR, PAYER, PSP, REVIEWER, TENANT, Scenario,
)
from tests.diagnostics.test_ux5_opportunity_subflow_exceptions import historical_checkout
from tests.modules.refund.test_ux5_refund_subflow_behavior import CHECKER, MAKER, desk, give_back, harness  # noqa: F401


def refer(desk, decision=None):
    desk.call(MAKER, "POST", "/aml/payment-referrals", {"original_payment_id": desk.deal["payment_id"]})
    if decision:
        desk.harness.resolve_aml_case(desk.deal["application_id"], decision)


@pytest.mark.parametrize("decision,expected", [(None, "pending"), ("deny", "denied")])
def test_original_payment_must_clear_review_before_approval(desk, decision, expected):
    refund = desk.request(desk.deal, 1000)
    refer(desk, decision)
    review = desk.harness.service("M04", "service").refund_payment_eligibility(
        ReviewActor(desk.world.tenant_id, desk.harness.actor_id(CHECKER), frozenset({"finance_checker"})),
        desk.deal["payment_id"],
    )
    assert review.status == expected and not review.eligible
    response = desk.decide(refund)
    if response.status == 200:
        response = desk.pay_out(response, outcome=RefundProviderResult("confirmed", "synthetic-refund", desk.now))
    assert (review.status, response.status, desk.read(refund).body["state"], len(desk.provider.submit_calls)) == (
        expected, 409, "approval_pending", 0,
    )


def test_new_clearance_requires_a_new_approval_on_the_same_refund(desk):
    original = desk.request(desk.deal, 1000)
    approved = desk.decide(original)
    assert approved.body["state"] == "approved"
    refer(desk, "approve")
    blocked = desk.pay_out(approved, outcome=RefundProviderResult("confirmed", "synthetic-paid", desk.now))
    assert blocked.status == 409 and not desk.provider.submit_calls
    pending = desk.read(original, CHECKER)
    assert pending.body["state"] == "approval_pending" and pending.body["approved_by"] is None
    assert pending.body["approved_amount"] is None and pending.body["allowed_actions"] == ["approve_refund"]
    assert desk.decide(original).status == 412
    reviewed = desk.decide(pending)
    paid = desk.pay_out(reviewed)
    assert paid.body["id"] == original.body["id"] and paid.body["state"] == "accounting_adjusted"
    assert desk.pay_out(reviewed).status == 412
    assert len(desk.provider.submit_calls) == len(desk.journals(paid)) == len(desk.confirmations(paid)) == 1


@pytest.mark.parametrize("renewed_proof", [False, True])
def test_reapproved_attempt_still_needs_provider_proof(desk, monkeypatch, renewed_proof):
    approved = desk.decide(desk.request(desk.deal, 1000))
    key = "synthetic-reapproval-check"

    def disconnected(*args):
        raise ConnectionError()

    with monkeypatch.context() as line:
        line.setattr(desk.provider, "submit", disconnected)
        desk.refused(desk.pay_out(approved, key=key), 503, "refund_provider_unavailable")
    submitted = desk.read(approved)
    assert submitted.body["state"] == "submitted" and not desk.provider.submit_calls

    refer(desk, "approve")
    queries = []
    lookup = desk.provider.query

    def query(provider_key):
        queries.append(provider_key)
        if len(queries) == 1:
            return RefundProviderResult("not_submitted", None, None)
        return lookup(provider_key)

    monkeypatch.setattr(desk.provider, "query", query)
    desk.refused(desk.pay_out(submitted, key=key), 409, "refund_reapproval_required")
    pending = desk.read(approved, CHECKER)
    assert pending.body["state"] == "approval_pending" and not desk.provider.submit_calls
    reviewed = desk.decide(pending)
    assert reviewed.body["state"] == "approved"
    desk.refused(desk.pay_out(reviewed, key="synthetic-other-key"), 409, "provider_idempotency_key_mismatch")
    if renewed_proof:
        desk.provider.confirm_not_submitted(key)
    result = desk.pay_out(reviewed, key=key, status="confirmed_absent",
                          outcome=RefundProviderResult("confirmed", "synthetic-refund", desk.now))
    assert queries == [key, key]
    assert result.status == 202
    assert result.body["state"] == ("accounting_adjusted" if renewed_proof else "reconciliation_required")
    assert desk.provider.submit_calls == ([key] if renewed_proof else [])
    assert len(desk.journals(result)) == len(desk.confirmations(result)) == int(renewed_proof)


def test_missing_submission_proof_cannot_be_supplied_by_the_caller(desk, monkeypatch):
    approved = desk.decide(desk.request(desk.deal, 1000))
    key = "synthetic-no-proof"
    # The provider accepted the key but the transport failed before returning a result.
    assert desk.pay_out(approved, key=key).status == 503
    submitted = desk.read(approved)
    assert submitted.body["state"] == "submitted"
    assert desk.preview(desk.draft(desk.deal, 1000)).status == 409
    queries = []
    monkeypatch.setattr(desk.provider, "query", queries.append)
    for status in ("confirmed_absent", "not_submitted"):
        desk.pay_out(submitted, key=key, status=status)
        submitted = desk.read(submitted)
        assert submitted.body["state"] in {"submitted", "reconciliation_required"}
    assert queries == [key, key] and desk.provider.submit_calls == [key]
    assert not desk.journals(approved)


@pytest.mark.parametrize("change", ["missing", "pending", "new_decision", "disputed"])
def test_recovered_attempt_keeps_its_key_when_release_is_blocked(desk, monkeypatch, change):
    approved = desk.decide(desk.request(desk.deal, 1000))
    snapshot = desk.harness.m14_state()
    key = "synthetic-recovered"
    sent = desk.pay_out(approved, key=key, outcome="timeout")
    assert sent.body["state"] == "reconciliation_required"
    # Restore only finance. The provider still knows the original transfer.
    desk.world.modules["M14"].repository.replace_for_test(snapshot)
    assert desk.provider.query(key).status == "unknown"
    with monkeypatch.context() as gate:
        if change == "missing":
            gate.setattr(desk.harness.service("M14", "service"), "refund_eligibility", None)
        elif change == "disputed":
            query = desk.provider.query
            payment = snapshot.payments[desk.world.tenant_id, desk.deal["payment_id"]]
            adapter = replace(PSP, tenant_id=desk.world.tenant_id, actor_id=desk.harness.actor_id("payment-adapter"))
            evidence = desk.evidence("dispute")

            def dispute_during_lookup(original):
                receipt = desk.harness.service("M14", "service").receive_payment_webhook(adapter, {
                    "event_id": str(uuid4()), "payment_intent_id": payment.id, "status": "disputed",
                    "provider_transaction_ref": payment.provider_transaction_id,
                    "amount": money_to_api(payment.amount, payment.currency),
                    "provider_occurred_at": wire_time(desk.now), "evidence_asset_id": evidence,
                }, idempotency_key="synthetic-dispute")
                assert receipt.data["status"] == "accepted"
                return query(original)

            gate.setattr(desk.provider, "query", dispute_during_lookup)
        else:
            refer(desk, "approve" if change == "new_decision" else None)
        blocked = desk.pay_out(approved, key=key)
        assert blocked.status == (503 if change == "missing" else 409)
    held = desk.read(approved)
    assert held.body["state"] == "reconciliation_required" and not desk.journals(held)
    assert desk.preview(desk.draft(desk.deal, 1000)).status == 409
    desk.refused(desk.pay_out(held, key="synthetic-replacement"), 409, "provider_idempotency_key_mismatch")
    with monkeypatch.context() as line:
        line.setattr(desk.provider, "query", lambda original: None)
        held = desk.pay_out(held, key=key)
        assert held.body["state"] == "reconciliation_required"
    settled = desk.pay_out(held, key=key, outcome=RefundProviderResult("confirmed", "synthetic-late", desk.now))
    assert settled.body["state"] == "accounting_adjusted"
    assert desk.provider.submit_calls == [key]
    assert len(desk.journals(settled)) == len(desk.confirmations(settled)) == 1
    if change == "disputed":
        assert desk.trace(desk.deal["payment_id"])["payment_state"] == "disputed"


@pytest.mark.parametrize("stage", ["approval", "after_query", "before_submit"])
@pytest.mark.parametrize("change", [
    "pending", "denied", "expired", "outage", "missing", "disputed", "new_decision", "wrong_tenant", "wrong_payment",
])
@pytest.mark.parametrize("lookup_status", [None, "not_submitted"])
def test_guards_at_each_payout_boundary(stage, change, lookup_status, monkeypatch):
    """Inject one transition at a time. Keep the HTTP controller, service and repository real."""
    s = Scenario()
    invoice, payment = s.paid([(1, "100", "5")], "TWD", "synthetic-capture")
    refund = s.call("request_refund", OPERATOR, s.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    checks = []
    provider_key = "synthetic-original"
    target = ("approval", "after_query", "before_submit").index(stage) + 1

    def dispute():
        s.call("receive_payment_webhook", PSP, {
            "event_id": str(uuid4()), "payment_intent_id": payment["id"], "status": "disputed",
            "provider_transaction_ref": "synthetic-capture", "amount": invoice["total_amount"],
            "provider_occurred_at": "2026-03-01T00:00:00Z", "evidence_asset_id": ASSET,
        })

    def check(context, original):
        assert not s.repository._lock._is_owned()
        checks.append((context, original))
        if len(checks) == target:
            if change == "disputed":
                dispute()
            elif change == "outage":
                raise RuntimeError("synthetic restricted investigation")
            elif change in {"pending", "denied"}:
                return RefundEligibility(TENANT, original, False)
            elif change == "wrong_tenant":
                return RefundEligibility(str(uuid4()), original, True)
            elif change == "wrong_payment":
                return RefundEligibility(TENANT, str(uuid4()), True)
            elif change == "expired":
                return RefundEligibility(TENANT, original, True, NOW - timedelta(days=1), NOW)
            elif change == "new_decision":
                return RefundEligibility(TENANT, original, True, NOW + timedelta(seconds=1), NOW + timedelta(days=1))
        if len(checks) == target - 1 and change == "missing":
            s.service.refund_eligibility = None
        return RefundEligibility(TENANT, original, True)

    if change == "missing" and target == 1:
        s.service.refund_eligibility = None
    else:
        monkeypatch.setattr(s.service.refund_eligibility, "refund_payment_eligibility", check)
    actors = {"checker": REVIEWER, "payer": PAYER}
    app = FastAPI()
    app.include_router(create_fastapi_router(s.service, lambda request: actors[request.headers["authorization"]]))
    path = f"/finance/refunds/{refund['id']}"
    s.provider.register(provider_key, RefundProviderResult("confirmed", "synthetic-ref", NOW))
    if lookup_status:
        s.provider.confirm_not_submitted(provider_key)
    query = s.provider.query
    queries = []

    def lookup(key):
        queries.append((key, len(checks)))
        return query(key)

    monkeypatch.setattr(s.provider, "query", lookup)
    with TestClient(app) as client:
        response = client.post(path + "/approval", headers={
            "Authorization": "checker", "If-Match": '"1"', "Idempotency-Key": "approve-first",
        }, json={"decision": "approve", "reason_code": "ok"})
        if target > 1:
            assert response.status_code == 200, response.text
            response = client.post(path + "/execution", headers={
                "Authorization": "payer", "If-Match": response.headers["etag"], "Idempotency-Key": "execute-first",
            }, json={"approval_record_id": refund["id"], "original_payment_id": payment["id"],
                     "provider_idempotency_key": provider_key, "last_provider_status": "confirmed_absent"})
    unavailable = change in {"outage", "missing", "wrong_tenant", "wrong_payment"}
    assert response.status_code == (503 if unavailable else 409), response.text
    assert checks == [(actor, payment["id"]) for actor in (REVIEWER, PAYER, PAYER)[:target - (change == "missing")]]
    assert queries == ([(provider_key, 1)] if target > 1 else [])
    assert not s.provider.submit_calls and not s.state.journals
    if stage == "approval" or change == "new_decision":
        assert s.state.refunds[TENANT, refund["id"]].status == "approval_pending"
    if change == "disputed":
        assert s.state.payments[TENANT, payment["id"]].status == "disputed"
    visible = (response.text + repr(s.state.audit_events)).lower()
    assert not any(word in visible for word in ("synthetic restricted", "investigation", "clearance", "aml_"))


@pytest.mark.parametrize("decision", [None, "deny", "approve"])
def test_referral_after_approval_blocks_pending_denied_and_expired(desk, decision, monkeypatch):
    approved = desk.decide(desk.request(desk.deal, 1000))
    refer(desk, decision)
    source = desk.harness.service("M04", "service")
    if decision == "approve":
        monkeypatch.setattr(source, "_clock", lambda: desk.now + timedelta(days=3650))
    check = source.refund_payment_eligibility(
        ReviewActor(desk.world.tenant_id, desk.harness.actor_id(CHECKER), frozenset({"finance_checker"})),
        desk.deal["payment_id"])
    assert check.status == {None: "pending", "deny": "denied", "approve": "expired"}[decision]
    blocked = desk.pay_out(approved, outcome=RefundProviderResult("confirmed", "synthetic", desk.now))
    assert blocked.status == 409 and not desk.provider.submit_calls
    visible = (str(blocked.body) + repr(desk.harness.m14_state().audit_events)).lower()
    for restricted in ("synthetic investigation", "synthetic_deny", "aml_", "clearance", "restriction"):
        assert restricted not in visible
    if check.clearance_id:
        assert check.clearance_id not in visible


@pytest.mark.parametrize("change", [
    "invoice_id", "application_id", "customer_id", "currency", "amount", "provider_transaction_id",
    "disputed", "not_captured", "reserved", "wrong_split", "partial",
])
def test_duplicate_requires_an_unencumbered_matching_full_capture(change):
    s = Scenario()
    invoice, original = s.paid([(1, "100", "5")], "TWD", "synthetic-first")
    other = historical_checkout(s.repository, TENANT, original["id"])
    s.call("receive_payment_webhook", PSP, {
        "event_id": str(uuid4()), "provider_transaction_ref": "synthetic-second", "payment_intent_id": other["id"],
        "status": "paid", "amount": invoice["total_amount"], "provider_occurred_at": wire_time(NOW), "evidence_asset_id": ASSET})
    draft = s.draft(invoice, original, [(0, None, "100", "0", "5")])
    if change == "reserved":
        s.call("request_refund", OPERATOR, s.draft(invoice, other, [(0, None, "1", "0", "0")]))
    elif change in {"wrong_split", "partial"}:
        draft = s.draft(invoice, original, [(0, None, "101" if change == "wrong_split" else "90", "0", "4")])
    else:
        field, value = {
            "disputed": ("status", "disputed"), "not_captured": ("paid_at", None),
            "currency": ("currency", "USD"), "amount": ("amount", 104),
            "provider_transaction_id": ("provider_transaction_id", "synthetic-first"),
        }.get(change, (change, str(uuid4())))
        s.repository.atomic(lambda state: setattr(state.payments[TENANT, other["id"]], field, value))
    with pytest.raises(ConflictError) as denied:
        s.call("request_refund", OPERATOR, draft | {"reason_code": "duplicate_charge"})
    assert denied.value.code == "duplicate_payment_unverified" and not s.provider.submit_calls


def test_a_dispute_on_the_retained_payment_does_not_charge_the_settled_duplicate_to_the_service(desk):
    deal = desk.second(charges=2)
    returned, retained = deal["payments"]
    give_back(desk, deal, returned)
    before, left = desk.revenue().body, desk.trace(retained)["prepayment_remaining"]
    desk.notify(retained, "disputed")
    after, trace = desk.revenue().body, desk.trace(retained)
    assert (trace["payment_state"], trace["prepayment_remaining"]) == ("disputed", left)
    assert (before["entry_count"], before["exception_count"]) == (after["entry_count"], after["exception_count"]) == (2, 0)
    assert after["recognized_untaxed_total"] == before["recognized_untaxed_total"]


def test_approved_rollback_with_intact_journal_rejects_changed_key_over_http(desk):
    approved = desk.decide(desk.request(desk.deal, 1000))
    snapshot = desk.harness.m14_state()
    orig_key, changed_key = "synthetic-http-orig", "synthetic-http-changed"
    sent = desk.pay_out(approved, key=orig_key, outcome="timeout")
    assert sent.body["state"] == "reconciliation_required"
    desk.world.modules["M14"].repository.replace_for_test(snapshot)

    denied = desk.pay_out(approved, key=changed_key,
                          outcome=RefundProviderResult("confirmed", "synthetic-dup", desk.now))
    desk.refused(denied, 409, "provider_idempotency_key_mismatch")
    assert desk.provider.submit_calls == [orig_key]
    assert changed_key not in desk.provider.query_calls
    assert not desk.journals(approved)

    settled = desk.pay_out(approved, key=orig_key,
                           outcome=RefundProviderResult("confirmed", "synthetic-orig", desk.now))
    assert settled.status == 202 and settled.body["state"] == "accounting_adjusted"
    assert desk.provider.submit_calls == [orig_key]
    assert len(desk.journals(approved)) == 1


@pytest.mark.parametrize("reply_absent", [False, True])
def test_approved_rollback_with_lost_journal_blocks_changed_key_and_recovers_original(desk, monkeypatch, reply_absent):
    from modules.finance_control.ports import RefundDispatchJournal

    approved = desk.decide(desk.request(desk.deal, 1000))
    snapshot = desk.harness.m14_state()
    orig_key, changed_key = "synthetic-lost-orig", "synthetic-lost-changed"
    sent = desk.pay_out(approved, key=orig_key, outcome="timeout")
    assert sent.body["state"] == "reconciliation_required"
    desk.world.modules["M14"].repository.replace_for_test(snapshot)
    fresh_journal = RefundDispatchJournal(synthetic=True)
    monkeypatch.setattr(desk.harness.service("M14", "service"), "refund_journal", fresh_journal)
    monkeypatch.setenv("LONGHAO_REFUND_LOOKUP_ONLY", "1")
    if reply_absent:
        desk.provider.confirm_not_submitted(changed_key)

    blocked = desk.pay_out(approved, key=changed_key, status="confirmed_absent",
                           outcome=RefundProviderResult("confirmed", "synthetic-dup", desk.now))
    desk.refused(blocked, 409, "refund_reconciliation_required")
    assert desk.provider.submit_calls == [orig_key] and not desk.journals(approved)

    monkeypatch.delenv("LONGHAO_REFUND_LOOKUP_ONLY", raising=False)
    still_blocked = desk.pay_out(approved, key=changed_key, status="confirmed_absent",
                                 outcome=RefundProviderResult("confirmed", "synthetic-dup", desk.now))
    desk.refused(still_blocked, 409, "refund_reconciliation_required")
    assert desk.provider.submit_calls == [orig_key]

    recovered = desk.pay_out(approved, key=orig_key,
                             outcome=RefundProviderResult("confirmed", "synthetic-orig", desk.now))
    assert recovered.status == 202 and recovered.body["state"] == "accounting_adjusted"
    assert desk.provider.submit_calls == [orig_key] and len(desk.journals(approved)) == 1
