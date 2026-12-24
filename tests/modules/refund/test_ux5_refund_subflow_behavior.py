"""UC-16-A to C through the assembled application: termination, refund outcome and dispute.

Business state only changes through HTTP requests, signed callbacks and the background worker. The
store is read, never written. Identities, customers, money and the refund provider are synthetic.
Cases already proven elsewhere are cited in ux5-refund-subflow-behavior.md, not repeated.

A ``product_gap`` test states what the design requires and fails today. Only ``SpecGap`` counts as that
gap, so a broken setup or an unexpected pass fails the suite.
"""
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
import sys
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "apps/api/src"), str(ROOT)]

from modules.finance_control.ports import RefundProviderResult
from tests.modules.ux5_subscription.test_ux5_subflow_behavior import _iso as iso, harness  # noqa: F401

MAKER, CHECKER, PAYER, PSP = "finance-operator", "finance-checker", "refund-service", "payment-adapter"
REFUNDS, RECOVERY = "/finance/refunds", "/operations/recovery"
ANY = tuple(range(200, 600))


def money(amount):
    return {"amount": str(amount), "currency": "TWD"}


def amount(value):
    return Decimal(value["amount"])


class Desk:
    """The finance desk around one member whose research contract is paid and active."""

    def __init__(self, harness):
        self.world, self.call, self.now = harness.world, harness.call, harness.now
        self.harness = harness
        self.provider = harness.service("M14", "refund_provider")
        assert self.provider.is_fake
        self.deal = harness.onboard_active_standard("member-a", "合成退款會員", "+886900000516")
        self.customer = self.deal["customer_id"]

    def evidence(self, label):
        return self.harness.asset(f"synthetic {label} {uuid4()}").asset_id

    @property
    def books(self):
        """Everything a refused or repeated command must leave alone."""
        state = self.harness.m14_state()
        return state.refunds, state.payments, state.invoices, state.journals, state.outbox, list(self.provider.submit_calls)

    @contextmanager
    def nothing_changes(self):
        before = self.books
        yield
        assert self.books == before

    def refused(self, response, status, code):
        assert (response.status, response.body["code"]) == (status, code), response.body

    # ---- refund ---------------------------------------------------------------
    def draft(self, deal, total, *, tax=0, **changes):
        return {"customer_id": deal["customer_id"], "contract_id": deal["contract_id"],
                "original_payment_id": deal["payment_id"], "reason_code": "synthetic_refund",
                "requested_amount": money(total), "calculation_policy_version": "synthetic-tbd",
                "customer_request_evidence_id": self.evidence("customer request"),
                "allocations": [{"invoice_line_ref": deal["invoice_line_id"], "recognition_id": None,
                                 "unearned_amount": money(Decimal(total) - Decimal(tax)),
                                 "earned_reversal_amount": money(0), "tax_adjustment_amount": money(tax)}], **changes}

    def preview(self, draft, actor=MAKER):
        return self.call(actor, "POST", REFUNDS + "/preview", draft, expect=ANY)

    def submit(self, draft, preview, actor=MAKER):
        return self.call(actor, "POST", REFUNDS, {**draft, "preview_sha256": preview.body["preview_sha256"]}, expect=ANY)

    def request(self, deal, total, **changes):
        draft = self.draft(deal, total, **changes)
        refund = self.submit(draft, self.preview(draft))
        assert refund.status == 201 and refund.body["state"] == "approval_pending", refund.body
        return refund

    def decide(self, refund, decision="approve", actor=CHECKER, **changes):
        body = {"decision": decision, "reason_code": "synthetic_review",
                "evidence_asset_ids": [self.evidence("review")], **changes}
        return self.call(actor, "POST", f"{REFUNDS}/{refund.body['id']}/approval", body, etag=refund.etag, expect=ANY)

    def pay_out(self, refund, *, outcome=None, key=None, actor=PAYER, status="not_submitted"):
        """The refund service sends the approved refund, or asks about the one it already sent."""
        key = key or f"synthetic-{refund.body['id']}"
        if outcome:
            self.provider.register(key, outcome)
        return self.call(actor, "POST", f"{REFUNDS}/{refund.body['id']}/execution", {
            "approval_record_id": refund.body["id"], "original_payment_id": refund.body["original_payment_id"],
            "provider_idempotency_key": key, "last_provider_status": status}, etag=refund.etag, expect=ANY)

    def unknown(self, deal, total, **changes):
        """An approved refund that was sent once and has no definite answer."""
        sent = self.pay_out(self.decide(self.request(deal, total, **changes)), outcome="timeout")
        assert sent.status == 202 and sent.body["state"] == "reconciliation_required", sent.body
        return sent

    def answer(self, refund, status="confirmed", actor=PSP, body=None, **changes):
        """The provider's own statement about the original refund."""
        body = body or {"event_id": str(uuid4()), "refund_id": refund.body["id"], "status": status,
                        "provider_refund_ref": f"psp-{refund.body['id']}", "amount": refund.body["requested_amount"],
                        "provider_occurred_at": iso(self.now), "evidence_asset_id": self.evidence("provider receipt"),
                        **changes}
        response = self.call(actor, "POST", "/webhooks/refunds", body, expect=ANY)
        self.world.tick()
        return body, response

    def read(self, refund, actor=MAKER):
        return self.call(actor, "GET", f"{REFUNDS}/{refund.body['id']}")

    def trace(self, payment):
        return self.call(MAKER, "GET", f"/finance/payments/{payment}/trace").body

    def journals(self, refund):
        return [row for row in self.harness.m14_state().journals.values() if row.source_id == refund.body["id"]]

    def confirmations(self, refund):
        return [row for row in self.world.events if row["event_type"] == "finance.refund_confirmed"
                and row["payload"]["refund_id"] == refund.body["id"]]

    # ---- recovery -------------------------------------------------------------
    def case(self, refund, actor=MAKER):
        return self.call(actor, "GET", f"{RECOVERY}/{refund.body['id']}?kind=refund")

    def investigate(self, refund, action="query_original", actor=MAKER, reason=None):
        body = {"action": action} | ({"reason": reason} if reason else {})
        return self.call(actor, "POST", f"{RECOVERY}/{refund.body['id']}/actions?kind=refund", body,
                         etag=self.case(refund).etag, expect=ANY)

    # ---- contract and service -------------------------------------------------
    def contract(self, deal):
        return self.call("contract-operator", "GET", f"/contracts/{deal['contract_id']}")

    def services(self):
        rows = self.call("contract-operator", "GET", f"/customers/{self.customer}/entitlements").body["items"]
        return {row["contract_id"]: row["state"] for row in rows}


@pytest.fixture
def desk(harness):  # noqa: F811
    return Desk(harness)


# ---- UC-16-C: unknown outcome, definite failure and dispute ----------------------------------------

def test_c_n01_an_unknown_refund_keeps_its_hold_until_the_provider_answers(desk):
    sent = desk.unknown(desk.deal, 20000)
    key = desk.provider.submit_calls[0]
    contract, services = desk.contract(desk.deal).body, desk.services()

    # The hold leaves 16000, so the same amount cannot be previewed or requested again.
    with desk.nothing_changes():
        again = desk.draft(desk.deal, 20000)
        desk.refused(desk.preview(again), 409, "refund_amount_exceeds_payment")
        desk.refused(desk.call(MAKER, "POST", REFUNDS, again, expect=ANY), 409, "refund_amount_exceeds_payment")
        # Neither a person nor another provider key can send the money a second time.
        desk.refused(desk.pay_out(sent, actor=MAKER), 403, "service_identity_required")
        desk.refused(desk.pay_out(sent, key="synthetic-another-key"), 409, "provider_idempotency_key_mismatch")
        # Only the payment adapter can report the result.
        assert desk.answer(sent, actor=MAKER)[1].status == 403
    asked = desk.pay_out(sent)
    assert asked.body["state"] == "reconciliation_required" and desk.provider.submit_calls == [key]

    # Finance looks up the original. Seeing a result is not yet the receipt that ends the hold.
    assert desk.investigate(asked, actor=PAYER).status == 403
    assert desk.investigate(asked).body["last_lookup"]["state"] == "unknown"
    desk.provider.register(key, RefundProviderResult("confirmed", f"psp-{sent.body['id']}", desk.now))
    seen = desk.investigate(asked).body
    assert (seen["state"], seen["last_lookup"]["state"]) == ("unknown", "succeeded")
    with desk.nothing_changes():
        desk.refused(desk.preview(again), 409, "refund_amount_exceeds_payment")
    assert not desk.journals(sent) and amount(desk.trace(desk.deal["payment_id"])["refunded"]) == 0

    receipt, accepted = desk.answer(sent)
    assert accepted.body["status"] == "accepted"
    with desk.nothing_changes():
        assert desk.answer(sent, body=receipt)[1].body["status"] == "duplicate"
        assert desk.answer(sent)[1].body["status"] == "quarantined"
    done = desk.read(sent).body
    assert done["state"] == "accounting_adjusted" and done["provider_refund_ref"] == receipt["provider_refund_ref"]
    assert desk.case(sent).body["state"] == "succeeded"
    trace = desk.trace(desk.deal["payment_id"])
    assert (trace["payment_state"], amount(trace["refunded"])) == ("paid", 20000)
    [journal] = desk.journals(sent)
    assert {row.account_code: row.debit - row.credit for row in journal.lines} == {
        "unearned_prepayment_liability": 20000, "cash_refunded": -20000}
    assert len(desk.confirmations(sent)) == 1 and desk.provider.submit_calls == [key]

    # The hold is now a settled refund, and exactly the rest can still be asked for.
    desk.refused(desk.preview(desk.draft(desk.deal, 16001)), 409, "refund_amount_exceeds_payment")
    assert amount(desk.preview(desk.draft(desk.deal, 1000)).body["available_payment_amount"]) == 16000
    # The refund neither ended nor restored the service.
    assert (desk.contract(desk.deal).body, desk.services()) == (contract, services)
    assert set(services.values()) == {"active"}
