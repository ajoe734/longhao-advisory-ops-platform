"""UC-16 refund safeguards through the registered M14 and M04 HTTP routes."""
import pytest

from modules.aml_cft.domain import ActorContext as ReviewActor
from modules.finance_control.ports import RefundProviderResult
from tests.modules.refund.test_ux5_refund_subflow_behavior import CHECKER, MAKER, desk, harness  # noqa: F401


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


@pytest.mark.parametrize("stage", ["approval", "after_query", "before_submit"])
@pytest.mark.parametrize("change", ["pending", "denied", "expired", "outage", "missing", "disputed", "new_decision"])
def test_guards_at_each_payout_boundary(stage, change, monkeypatch):
    """Inject one transition at a time. Keep the HTTP controller, service and repository real."""
    from datetime import timedelta
    from uuid import uuid4

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from modules.finance_control.http import create_fastapi_router
    from modules.finance_control.ports import RefundEligibility
    from tests.diagnostics.test_ux5_finance_control_persistence import (
        ASSET, NOW, OPERATOR, PAYER, PSP, REVIEWER, TENANT, Scenario,
    )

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
        checks.append(context)
        assert original == payment["id"]
        if len(checks) == target:
            if change == "disputed":
                dispute()
            elif change == "outage":
                raise RuntimeError("synthetic restricted investigation")
            elif change in {"pending", "denied"}:
                return RefundEligibility(TENANT, original, False)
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
    assert response.status_code in {409, 503}, response.text
    assert len(checks) == target - (change == "missing")
    assert queries == ([(provider_key, 1)] if target > 1 else [])
    assert not s.provider.submit_calls and not s.state.journals
    if stage == "approval" or change == "new_decision":
        assert s.state.refunds[TENANT, refund["id"]].status == "approval_pending"
    if change == "disputed":
        assert s.state.payments[TENANT, payment["id"]].status == "disputed"
    visible = (response.text + repr(s.state.audit_events)).lower()
    assert not any(word in visible for word in ("synthetic restricted", "investigation", "clearance", "aml_"))
