"""UC-16-A to C through the assembled application: termination, refund outcome and dispute.

Desk.second creates one checkout over HTTP. Its only direct store write seeds each additional
historical pending checkout and its provider index entry. All captures go through the payment
adapter's HTTP callback. Other actions use HTTP or the background worker.
Identities, customers, money and the refund provider are synthetic.
Cases already proven elsewhere are cited in ux5-refund-subflow-behavior.md, not repeated.

A ``product_gap`` test states what the design requires and fails today. Only ``SpecGap`` counts as that
gap, so a broken setup or an unexpected pass fails the suite.
"""
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import sys
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "apps/api/src"), str(ROOT)]

from tests.modules.contracts_entitlements.termination import termination_request
from modules.finance_control.domain import DependencyUnavailableError
from modules.finance_control.ports import RefundProviderResult, SettlementLine
from tests.modules.ux5_subscription.test_ux5_subflow_behavior import (  # noqa: F401
    MODEL_SERVICE_CODE, RECOGNITION_POLICY_VERSION, TAX_CODE, TAX_MAPPING_VERSION, _advance_clock as advance_clock, _iso as iso,
    _tax_split as tax_split, harness,
)

MAKER, CHECKER, PAYER, PSP = "finance-operator", "finance-checker", "refund-service", "payment-adapter"
REFUNDS, RECOVERY, ITEMS = "/finance/refunds", "/operations/recovery", "/finance/reconciliation-items"
ANY = tuple(range(200, 600))


class SpecGap(AssertionError):
    """The product does not yet do what the design requires."""


def product_gap(number, reason):
    return pytest.mark.xfail(strict=True, raises=SpecGap, reason=f"{number} {reason}")


def required(met, actual):
    if not met:
        raise SpecGap(actual)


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
        self.cutoffs = 0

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

    # ---- second contract, receivable and payment --------------------------------
    def second(self, *, charges=1):
        """The same member's separate monthly contract. Extra charges come from pre-existing pending checkouts."""
        h, member, codes = self.harness, "member-a", [MODEL_SERVICE_CODE]
        application = h.start_model_subscription(member, self.deal)[0]["application_id"]
        package = h.model_package_id, h.model_package_sha256
        signature = h.sign_application(member, self.customer, application, *package)
        gates = h.complete_reviews(member, self.customer, application, signature, service_codes=codes)
        contract = h.accept_app(application, package[0], signature, gates).body["contract_id"]
        deal = {"customer_id": self.customer, "application_id": application, "contract_id": contract}
        bill = self.bill(deal)
        assert bill.status == 201, bill.body
        deal |= {"invoice_id": bill.body["id"], "invoice_line_id": bill.body["lines"][0]["invoice_line_id"]}
        first = self.call(MAKER, "POST", "/finance/payment-intents", {
            "application_id": application, "invoice_id": deal["invoice_id"], "amount": money(1200),
            "method": "card", "return_route": "application_progress"}).body["id"]

        def historical_checkout(state):
            """Seed a pending checkout from before the one-open-checkout rule."""
            row = state.payments[self.world.tenant_id, first]
            uid, ref = str(uuid4()), str(uuid4())
            state.payments[row.tenant_id, uid] = replace(
                row, id=uid, provider_transaction_id=ref, checkout_url=f"https://payments.example.invalid/checkout/{ref}")
            state.payment_provider_index[row.tenant_id, row.provider, ref] = uid
            return uid

        store = self.world.modules["M14"].repository
        deal["payments"] = [first] + [store.atomic(historical_checkout) for _ in range(charges - 1)]
        for payment in deal["payments"]:
            assert self.notify(payment, "paid")[1].body["status"] == "accepted"
        assert self.services() == {self.deal["contract_id"]: "active", contract: "active"}
        return deal | {"payment_id": deal["payments"][0]}

    def bill(self, deal):
        service = self.contract(deal).body["services"][0]
        untaxed, tax = tax_split("1200.00")
        return self.call(MAKER, "POST", "/finance/invoices", {
            "customer_id": self.customer, "contract_id": deal["contract_id"], "invoice_type": "service",
            "invoice_date": self.now.date().isoformat(), "due_date": (self.now + timedelta(days=14)).date().isoformat(),
            "lines": [{"contract_service_id": service["contract_service_id"], "service_code": service["service_code"],
                       "service_period_start": service["service_period_start"][:10],
                       "service_period_end": service["service_period_end"][:10], "quantity": 1,
                       "untaxed_service_amount": money(untaxed), "tax_amount": money(tax),
                       "tax_code": TAX_CODE, "tax_mapping_version": TAX_MAPPING_VERSION}]}, expect=ANY)

    def notify(self, payment, status, *, actor=PSP, body=None, **changes):
        """A payment provider's callback: a capture, or a notice that the payer disputes it."""
        paid = self.harness.m14_state().payments[self.world.tenant_id, payment]
        body = body or {"event_id": str(uuid4()), "provider_transaction_ref": f"ptx-{payment}", "payment_intent_id": payment,
                        "status": status, "amount": money(paid.amount), "provider_occurred_at": iso(self.now),
                        "evidence_asset_id": self.evidence("payment notice"), **changes}
        response = self.call(actor, "POST", "/webhooks/payments", body, expect=ANY)
        self.world.tick()
        return body, response

    def revenue(self, *, dry_run=True):
        """Every period that starts in the next month. A new cutoff makes it a new calculation."""
        self.cutoffs += 1
        return self.call(MAKER, "POST", "/finance/revenue-runs", {
            "period_start": self.now.date().isoformat(), "period_end": (self.now + timedelta(days=40)).date().isoformat(),
            "cutoff_at": iso(self.now + timedelta(days=40, seconds=self.cutoffs)), "dry_run": dry_run,
            "recognition_policy_version": RECOGNITION_POLICY_VERSION})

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

    def end(self, deal, *, days=0, actor="contract-operator", etag=None):
        body = termination_request(self.harness, self.customer, deal["contract_id"],
                                   requested_at=iso(self.now - timedelta(days=3)), effective_at=iso(self.now + timedelta(days=days)),
                                   reason_code="customer_request", refund_evaluation_required=True)
        response = self.call(actor, "POST", f"/contracts/{deal['contract_id']}/termination", body,
                             etag=etag or self.contract(deal).etag, expect=ANY)
        self.world.tick()
        return response

    def ending(self, deal):
        """What ending this contract left behind: its events, refund reviews and accepted commands."""
        state, contract = self.harness.m02_state(), deal["contract_id"]
        events = sorted(row.event_type for row in state.outbox.values() if row.payload.get("contract_id") == contract and (
            row.event_type in ("contract.terminated", "contract.service_ended") or row.payload.get("state") == "revoked"))
        reviews = [row for row in state.jobs.values() if row.kind == "refund_review" and row.payload["contract_id"] == contract]
        audits = [(row.action, row.aggregate_version, row.result) for row in state.audit_events
                  if row.aggregate_id == contract and "terminat" in row.action]
        return events, len(reviews), audits

    def ended(self, **kwargs):
        """A second contract that the customer has ended, next to the one that goes on."""
        deal = self.second(**kwargs)
        response = self.end(deal)
        assert response.status == 200 and response.body["state"] == "terminated", response.body
        return deal


@pytest.fixture
def desk(harness):  # noqa: F811
    return Desk(harness)


# ---- UC-16-A: termination, refund approval and payment run on separate tracks -----------------------

def test_a_n01_the_contract_ends_first_and_the_refund_is_settled_on_its_own(desk):
    deal, kept = desk.second(), desk.contract(desk.deal).body
    before = desk.contract(deal)
    for actor in ("sales", MAKER, CHECKER):
        assert desk.end(deal, actor=actor).status == 403
    desk.refused(desk.end(deal, etag='"1"'), 412, "stale_version")
    assert desk.contract(deal).body == before.body and set(desk.services().values()) == {"active"}

    ended = desk.end(deal)
    assert (ended.body["state"], ended.body["terminated_at"]) == ("terminated", iso(desk.now))
    services = {desk.deal["contract_id"]: "active", deal["contract_id"]: "revoked"}
    assert desk.services() == services and not desk.harness.m14_state().refunds
    contract = desk.contract(deal).body

    # Trial, request and independent approval. None of them moves money.
    draft = desk.draft(deal, 1200, tax=tax_split("1200.00")[1])
    with desk.nothing_changes():
        trial = desk.preview(draft)
        assert trial.body["policy_status"] == "TBD" and amount(trial.body["available_payment_amount"]) == 1200
    refund = desk.submit(draft, trial)
    with desk.nothing_changes():
        assert desk.decide(refund, actor=MAKER).status == 403
        desk.refused(desk.pay_out(refund), 409, "refund_not_executable")
    approved = desk.decide(refund)
    assert approved.body["state"] == "approved" and approved.body["approved_by"] != approved.body["prepared_by"]
    assert not desk.provider.submit_calls and not desk.journals(refund)

    paid = desk.pay_out(approved, outcome=RefundProviderResult("confirmed", "psp-a-n01", desk.now))
    desk.world.tick()
    assert paid.body["state"] == "accounting_adjusted" and len(desk.provider.submit_calls) == 1
    [journal] = desk.journals(refund)
    assert {row.account_code: row.debit - row.credit for row in journal.lines} == {
        "unearned_prepayment_liability": Decimal("1142.86"), "tax_payable": Decimal("57.14"), "cash_refunded": -1200}
    trace = desk.trace(deal["payment_id"])
    assert (trace["payment_state"], amount(trace["refunded"])) == ("refunded", 1200)
    assert desk.contract(deal).body == contract and desk.services() == services
    assert desk.contract(desk.deal).body == kept and amount(desk.trace(desk.deal["payment_id"])["refunded"]) == 0


@pytest.mark.parametrize("outcome", ["unknown", "failed"])
def test_a_e01_an_unfinished_refund_never_brings_the_contract_back(desk, outcome):
    deal = desk.ended()
    contract, services = desk.contract(deal), desk.services()
    approved = desk.decide(desk.request(deal, 1000))
    sent = desk.pay_out(approved, outcome="timeout" if outcome == "unknown" else RefundProviderResult("failed", None, None))
    waiting = {"unknown": "reconciliation_required", "failed": "failed"}[outcome]
    assert sent.body["state"] == waiting

    # Everything that normally opens a service is tried while the money is still outstanding.
    desk.call("entitlement-service", "POST", f"/contracts/{deal['contract_id']}/entitlement-evaluations",
              {"cause_event_id": str(uuid4()), "policy_version": "synthetic-recheck"}, etag=contract.etag)
    assert desk.notify(deal["payment_id"], "paid")[1].body["status"] == "duplicate"
    assert desk.call("contract-operator", "POST", f"/contracts/{deal['contract_id']}/amendments", {
        "amendment_type": "renewal", "new_package_version_id": desk.harness.model_package_id,
        "effective_at": iso(desk.now), "service_selections": contract.body["service_selections"],
    }, etag=contract.etag, expect=(409,)).body["code"] == "contract_not_amendable"
    assert desk.contract(deal).body == contract.body and desk.services() == services
    assert services == {desk.deal["contract_id"]: "active", deal["contract_id"]: "revoked"}
    assert desk.read(sent).body["state"] == waiting and not desk.journals(sent)

    if outcome == "unknown":
        assert desk.answer(sent)[1].body["status"] == "accepted"
        assert desk.read(sent).body["state"] == "accounting_adjusted" and len(desk.journals(sent)) == 1
        assert desk.contract(deal).body == contract.body and desk.services() == services
    assert len(desk.provider.submit_calls) == 1


def test_a_e02_a_returned_trial_is_kept_and_only_the_new_version_is_paid(desk):
    deal = desk.ended()
    contract, services = desk.contract(deal).body, desk.services()
    first = desk.request(deal, 600, reason_code="first_trial")
    returned = desk.decide(first, "request_changes")
    assert (returned.body["state"], returned.body["version"]) == ("rejected", 2)
    with desk.nothing_changes():
        desk.refused(desk.decide(returned), 409, "refund_not_pending")
        desk.refused(desk.pay_out(returned), 409, "refund_not_executable")
    history = desk.read(first).body

    # The return frees the amount, so the corrected calculation is judged against the whole payment.
    draft = desk.draft(deal, 900, reason_code="corrected_trial")
    trial = desk.preview(draft)
    assert amount(trial.body["available_payment_amount"]) == 1200
    second = desk.submit(draft, trial)
    paid = desk.pay_out(desk.decide(second), outcome=RefundProviderResult("confirmed", "psp-a-e02", desk.now))
    desk.world.tick()
    assert paid.body["state"] == "accounting_adjusted" and amount(paid.body["approved_amount"]) == 900
    assert desk.read(first).body == history and second.body["id"] != first.body["id"]
    assert history["created_at"] == first.body["created_at"] < second.body["created_at"]
    assert not desk.journals(first) and len(desk.provider.submit_calls) == 1
    assert amount(desk.trace(deal["payment_id"])["refunded"]) == 900
    assert desk.contract(deal).body == contract and desk.services() == services


def test_a_e03_a_disputed_amount_delays_neither_the_end_nor_the_revenue_cutoff(desk):
    deal = desk.second()
    open_books = desk.revenue().body
    assert (open_books["entry_count"], open_books["exception_count"]) == (2, 0)
    ended = desk.end(deal).body
    disputed = desk.decide(desk.request(deal, 1000), "request_changes")
    assert disputed.body["state"] == "rejected" and not desk.provider.submit_calls

    def cutoff():
        run = desk.revenue().body
        assert (run["entry_count"], run["exception_count"]) == (1, 1)
        # The books cover the first 40 service days, booked in whole dollars.
        start, end = (date.fromisoformat(desk.deal[f"service_period_{side}"][:10]) for side in ("start", "end"))
        assert amount(run["recognized_untaxed_total"]) == Decimal(desk.deal["untaxed"]) * 40 // (end - start).days
        bill = desk.bill(deal)
        assert (bill.status, bill.body["code"]) == (409, "contract_terminated")
        assert desk.contract(deal).body["terminated_at"] == ended["terminated_at"]
        assert desk.services() == {desk.deal["contract_id"]: "active", deal["contract_id"]: "revoked"}

    cutoff()  # The amount is still in dispute.
    waiting = desk.request(deal, 700)
    cutoff()  # A new trial waits for its review.
    paid = desk.pay_out(desk.decide(waiting), outcome=RefundProviderResult("confirmed", "psp-a-e03", desk.now))
    desk.world.tick()
    assert paid.body["state"] == "accounting_adjusted" and len(desk.provider.submit_calls) == 1
    cutoff()  # Settling the money changes neither.


def test_a_n01_a_future_end_date_keeps_the_service_until_then(desk, monkeypatch):
    """Was gap G1. The end is registered now and takes effect once, on the agreed date."""
    deal, kept = desk.second(), desk.contract(desk.deal).body
    ends_at, before = desk.now + timedelta(days=10), desk.contract(deal).body
    ended = desk.end(deal, days=10)
    assert ended.status == 200 and ended.body["termination_effective_at"] == iso(ends_at)
    assert (ended.body["state"], ended.body["terminated_at"], ended.body["version"]) == ("effective", None, before["version"] + 1)
    record = desk.contract(deal).body
    assert record == ended.body | {"services": record["services"]}
    registered = [("m02.terminate_contract", ended.body["version"], "succeeded")]

    def still_served():
        assert desk.services() == {desk.deal["contract_id"]: "active", deal["contract_id"]: "active"}
        assert desk.contract(deal).body == record
        assert desk.ending(deal) == ([], 0, registered)

    still_served()
    with desk.nothing_changes():
        desk.refused(desk.end(deal), 409, "termination_already_registered")
    advance_clock(monkeypatch, desk.harness, ends_at - timedelta(seconds=1))
    desk.world.tick()
    still_served()

    advance_clock(monkeypatch, desk.harness, ends_at)
    for _ in range(2):  # The second run finds nothing left to end.
        desk.world.tick()
        contract = desk.contract(deal).body
        assert (contract["state"], contract["terminated_at"], contract["version"]) == ("terminated", iso(ends_at), before["version"] + 2)
        assert desk.services() == {desk.deal["contract_id"]: "active", deal["contract_id"]: "revoked"}
        assert desk.ending(deal) == (["contract.service_ended", "contract.terminated", "entitlement.changed"], 1,
                                     registered + [("m02.complete_due_termination", contract["version"], "succeeded")])
    assert desk.contract(desk.deal).body == kept
    assert not desk.harness.m14_state().refunds and not desk.provider.submit_calls


@product_gap("G2", "finance has no open item after a termination that needs a refund review")
def test_gap_a_n01_a_termination_leaves_finance_an_open_refund(desk):
    deal = desk.ended()
    [job] = [row for row in desk.harness.m02_state().jobs.values() if row.kind == "refund_review"]
    lists = {path: desk.call(MAKER, "GET", path).body["items"] for path in (REFUNDS, ITEMS, "/finance/period-closes")}
    required(deal["contract_id"] in str(lists), (job.status, {path: len(rows) for path, rows in lists.items()}))


@product_gap("G3", "a refund under an unapproved formula can be approved")
def test_gap_a_n01_an_unapproved_formula_cannot_become_an_approved_amount(desk):
    draft = desk.draft(desk.ended(), 500, calculation_policy_version="nobody-approved-this")
    trial = desk.preview(draft)
    decided = desk.decide(desk.submit(draft, trial))
    required(decided.status == 409, (decided.status, decided.body.get("state"), trial.body["policy_status"]))


@product_gap("G4", "the trial does not show how the amount was worked out")
def test_gap_a_n01_the_trial_shows_the_served_and_unserved_period(desk):
    trial = desk.preview(desk.draft(desk.ended(), 500))
    assert trial.status == 200
    required([name for name in trial.body if "period" in name or "days" in name or "formula" in name], sorted(trial.body))


@product_gap("G5", "a refund is approved without evidence or a verified way to pay the customer")
@pytest.mark.parametrize("missing", ["evidence", "payment route"])
def test_gap_a_n01_approval_needs_evidence_and_a_payment_route(desk, missing):
    refund = desk.request(desk.deal, 500)
    decided = desk.decide(refund, evidence_asset_ids=[]) if missing == "evidence" else desk.decide(refund)
    shown = [name for name in refund.body if "method" in name or "payee" in name or "route" in name]
    required(decided.status in (409, 422) or missing == "payment route" and shown,
             (decided.status, decided.body.get("state"), shown))


def test_a_e02_the_original_request_time_is_kept(desk):
    """Was gap G6. The request time is separate from the end date and outlives a returned trial."""
    deal, asked = desk.second(), desk.now - timedelta(days=3)
    before = desk.contract(deal).body
    assert before["termination_requested_at"] is None
    ended = desk.end(deal).body
    assert (ended["termination_requested_at"], ended["terminated_at"]) == (iso(asked), iso(desk.now))
    assert (ended["state"], ended["version"]) == ("terminated", before["version"] + 1)
    record, (events, reviews, audits) = desk.contract(deal).body, desk.ending(deal)
    assert record == ended | {"services": record["services"]}
    assert (events, reviews) == (["contract.service_ended", "contract.terminated", "entitlement.changed"], 1)
    assert audits == [("m02.terminate_contract", ended["version"], "succeeded")]

    assert desk.decide(desk.request(deal, 600), "request_changes").body["state"] == "rejected"
    assert desk.request(deal, 500).body["state"] == "approval_pending"
    # Ending it again answers with the original record. Only the repeated command is audited.
    again = desk.end(deal)
    assert (again.status, again.body) == (200, ended)
    assert desk.contract(deal).body == record and desk.ending(deal) == (events, reviews, audits * 2)
    assert desk.harness.m02_state().contracts[desk.world.tenant_id, deal["contract_id"]].termination_requested_at == asked


@product_gap("G7", "the reason for a returned trial is not shown to its preparer")
def test_gap_a_e02_the_preparer_sees_why_the_trial_was_returned(desk):
    refund = desk.request(desk.deal, 500)
    assert desk.decide(refund, "request_changes", reason_code="service_days_differ", note="synthetic note").status == 200
    seen = desk.read(refund).body, desk.call(MAKER, "GET", f"{REFUNDS}/{refund.body['id']}/impact").body
    required("service_days_differ" in str(seen), (seen[0]["state"], sorted(seen[1])))


@product_gap("G8", "a returned trial cannot be revised, so its correction is an unrelated case")
def test_gap_a_e02_a_corrected_trial_belongs_to_the_returned_one(desk):
    first = desk.request(desk.deal, 500)
    desk.decide(first, "request_changes")
    actions, second = desk.read(first).body["allowed_actions"], desk.request(desk.deal, 400)
    required(actions or first.body["id"] in str(second.body), (actions, first.body["id"] in str(second.body)))


# ---- UC-16-B: a duplicate charge goes back and the service stays --------------------------------------

def test_b_n01_one_of_two_charges_goes_back_and_the_service_stays(desk):
    """The earlier charge is returned. G9 shows what happens when it is the later one."""
    deal = desk.second(charges=2)
    returned, retained = deal["payments"]
    contract, services = desk.contract(deal).body, desk.services()
    traces = [desk.trace(payment) for payment in deal["payments"]]
    # Both receipts paid the same receivable of the same contract, from two provider transactions.
    assert {row["invoice"]["id"] for row in traces} == {deal["invoice_id"]}
    assert {row["invoice"]["contract_id"] for row in traces} == {deal["contract_id"]}
    assert len({row["provider_transaction_ref"] for row in traces}) == 2
    assert [amount(row["original_payment"]) for row in traces] == [amount(traces[0]["invoice"]["total_amount"])] * 2

    draft = desk.draft(deal, 1200, tax=tax_split("1200.00")[1], reason_code="duplicate_charge")
    with desk.nothing_changes():
        assert desk.preview(draft, actor="sales").status == 403
        desk.refused(desk.preview(desk.draft(deal, 1201)), 409, "refund_amount_exceeds_payment")
    refund = desk.submit(draft, desk.preview(draft))
    assert desk.decide(refund, actor=MAKER).status == 403
    sent = desk.pay_out(desk.decide(refund), outcome="timeout")
    receipt, accepted = desk.answer(sent)
    assert accepted.body["status"] == "accepted"

    assert (desk.trace(returned)["payment_state"], amount(desk.trace(returned)["refunded"])) == ("refunded", 1200)
    after = desk.trace(retained)
    assert (after["payment_state"], amount(after["refunded"]), after["invoice"]["state"]) == ("paid", 0, "paid")
    assert after["payment_evidence_asset_id"] == traces[1]["payment_evidence_asset_id"]
    impact = desk.call(CHECKER, "GET", f"{REFUNDS}/{refund.body['id']}/impact").body
    assert impact["provider_receipt_asset_id"] == receipt["evidence_asset_id"] and len(desk.journals(refund)) == 1
    assert desk.call("commission-operator", "GET", f"/commissions/refunds/{refund.body['id']}/trace").body["items"] == []
    assert desk.contract(deal).body == contract and contract["state"] == "effective"
    assert desk.services() == services and set(services.values()) == {"active"}
    assert len(desk.provider.submit_calls) == 1


def test_b_e01_the_payment_of_another_contract_is_matched_there_and_not_refunded_here(desk):
    deal = desk.second()
    mine, other = desk.deal, deal
    with desk.nothing_changes():
        desk.refused(desk.preview(desk.draft(other, 500, contract_id=mine["contract_id"])), 422, "refund_contract_mismatch")
        borrowed = desk.draft(other, 500, contract_id=mine["contract_id"], original_payment_id=mine["payment_id"])
        desk.refused(desk.preview(borrowed), 422, "invoice_line_not_on_original_payment")

    # Reconciliation is where the receipt is given back to the contract it paid for.
    sheet = desk.harness.asset(f"synthetic statement {uuid4()}")
    desk.harness.service("M14", "statements").register(desk.world.tenant_id, sheet.asset_id, sheet.sha256, [
        SettlementLine("ptx-unreadable", Decimal(1200), Decimal(0), Decimal(1200), "TWD", "bank-1")])
    desk.call(MAKER, "POST", "/finance/settlement-imports", {
        "provider": "synthetic_payment_provider", "batch_ref": "synthetic-b-e01", "settlement_date": desk.now.date().isoformat(),
        "statement_asset_id": sheet.asset_id, "statement_sha256": sheet.sha256, "declared_gross": money(1200),
        "declared_fee": money(0), "declared_net": money(1200), "declared_count": 1, "format_version": "settlement-csv-v1"})
    [item] = desk.call(MAKER, "GET", ITEMS).body["items"]

    def match(payment, actor=CHECKER):
        return desk.call(actor, "POST", f"{ITEMS}/{item['id']}/resolution", {
            "decision": "match", "payment_id": payment, "reason_code": "synthetic_match",
            "evidence_asset_id": desk.evidence("match")}, etag=f'"{item["version"]}"', expect=ANY)

    assert match(other["payment_id"], actor=MAKER).status == 403
    desk.refused(match(mine["payment_id"]), 409, "reconciliation_payment_mismatch")
    assert match(other["payment_id"]).body["state"] == "resolved"
    trace = desk.trace(other["payment_id"])
    assert trace["invoice"]["contract_id"] == other["contract_id"]
    assert [row["bank_line_ref"] for row in trace["settlements"]] == ["bank-1"]
    assert desk.trace(mine["payment_id"])["settlements"] == []
    assert not desk.harness.m14_state().refunds and set(desk.services().values()) == {"active"}


def test_b_e02_an_open_refund_of_the_same_charge_comes_first(desk):
    deal = desk.second(charges=2)
    first = desk.request(deal, 1200, tax=tax_split("1200.00")[1])

    def blocked():
        with desk.nothing_changes():
            desk.refused(desk.preview(desk.draft(deal, 1200)), 409, "refund_amount_exceeds_payment")
        [row] = desk.call(MAKER, "GET", REFUNDS).body["items"]
        assert (row["id"], row["original_payment_id"]) == (first.body["id"], deal["payment_id"])
        return row["state"]

    assert blocked() == "approval_pending"
    sent = desk.pay_out(desk.decide(first), outcome="timeout")
    assert blocked() == "reconciliation_required"
    assert desk.answer(sent)[1].body["status"] == "accepted"
    # The original has its result: nothing is left on this charge, and the retained one was never touched.
    desk.refused(desk.preview(desk.draft(deal, 1)), 409, "payment_not_refundable")
    assert amount(desk.trace(deal["payments"][1])["refunded"]) == 0
    assert len(desk.provider.submit_calls) == 1 and set(desk.services().values()) == {"active"}


def give_back(desk, deal, payment):
    draft = desk.draft(deal | {"payment_id": payment}, 1200, tax=tax_split("1200.00")[1], reason_code="duplicate_charge")
    sent = desk.pay_out(desk.decide(desk.submit(draft, desk.preview(draft))), outcome="timeout")
    assert desk.answer(sent)[1].body["status"] == "accepted"
    assert desk.trace(payment)["payment_state"] == "refunded"


@product_gap("G9", "returning the later of two charges takes the paid service away")
def test_gap_b_n01_returning_the_later_charge_keeps_the_service(desk):
    deal = desk.second(charges=2)
    give_back(desk, deal, deal["payments"][1])
    retained = desk.trace(deal["payments"][0])
    assert (retained["payment_state"], amount(retained["refunded"])) == ("paid", 0)
    state = desk.services()[deal["contract_id"]]
    required(state == "active", (state, desk.contract(deal).body["state"], retained["payment_state"]))


@product_gap("G10", "returning a duplicate charge removes the revenue of the retained one")
def test_gap_b_n01_the_retained_charge_still_earns_its_revenue(desk):
    deal = desk.second(charges=2)
    before = desk.revenue().body
    assert (before["entry_count"], before["exception_count"]) == (2, 0)
    give_back(desk, deal, deal["payments"][0])
    after = desk.revenue().body
    left = desk.trace(deal["payments"][1])["prepayment_remaining"]
    required(after["recognized_untaxed_total"] == before["recognized_untaxed_total"],
             (after["entry_count"], after["exception_count"], left["amount"]))


@product_gap("G11", "a duplicate charge cannot go back once the revenue is posted")
def test_gap_b_n01_a_duplicate_can_go_back_after_the_revenue_is_posted(desk):
    deal = desk.second(charges=2)
    run = desk.revenue(dry_run=False)
    posted = desk.call(CHECKER, "POST", f"/finance/revenue-runs/{run.body['id']}/approval", {
        "decision": "approve", "calculation_manifest_sha256": run.body["calculation_manifest_sha256"],
        "reason_code": "synthetic_review", "review_evidence_id": desk.evidence("revenue review")}, etag=run.etag)
    assert posted.body["state"] == "posted"
    trial = desk.preview(desk.draft(deal, 1200, tax=tax_split("1200.00")[1], reason_code="duplicate_charge"))
    required(trial.status == 200, (trial.status, trial.body.get("code")))


@product_gap("G12", "a second charge on a settled invoice is not reported")
def test_gap_b_n01_a_second_charge_on_a_settled_invoice_is_flagged(desk):
    deal = desk.second(charges=2)
    items, trace = desk.call(MAKER, "GET", ITEMS).body["items"], desk.trace(deal["payments"][1])
    required([row for row in items if row["difference_type"] == "duplicate"], (items, trace["invoice"]["state"]))


@product_gap("G13", "the only payment of a valid contract is accepted as a duplicate")
def test_gap_b_e01_the_only_payment_of_a_contract_is_not_a_duplicate(desk):
    draft = desk.draft(desk.second(), 1200, tax=tax_split("1200.00")[1], reason_code="duplicate_charge")
    refund = desk.submit(draft, desk.preview(draft))
    required(refund.status in (409, 422), (refund.status, refund.body.get("state")))


@product_gap("G14", "the refusal does not name the refund that is already open")
def test_gap_b_e02_the_refusal_names_the_open_refund(desk):
    first = desk.request(desk.deal, 20000)
    refusal = desk.preview(desk.draft(desk.deal, 20000))
    desk.refused(refusal, 409, "refund_amount_exceeds_payment")
    required(first.body["id"] in str(refusal.body), refusal.body["detail"])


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


def test_c_n01_a_refund_that_never_left_is_sent_again_under_its_original_key(desk, monkeypatch):
    approved = desk.decide(desk.request(desk.deal, 20000))
    with monkeypatch.context() as line:
        def down(*_):
            raise DependencyUnavailableError("synthetic connection refused", code="refund_provider_timeout")
        line.setattr(desk.provider, "submit", down)
        desk.refused(desk.pay_out(approved, key="synthetic-c-n01-key"), 503, "refund_provider_timeout")
    stuck = desk.read(approved)
    assert stuck.body["state"] == "submitted" and not desk.provider.submit_calls
    with desk.nothing_changes():
        desk.refused(desk.preview(desk.draft(desk.deal, 20000)), 409, "refund_amount_exceeds_payment")
        desk.refused(desk.pay_out(stuck, key="synthetic-another-key"), 409, "provider_idempotency_key_mismatch")

    # The provider has no record of the key, which is how its port reports "not submitted".
    assert desk.provider.query("synthetic-c-n01-key") is None
    paid = desk.pay_out(stuck, key="synthetic-c-n01-key", status="confirmed_absent",
                        outcome=RefundProviderResult("confirmed", "psp-c-n01", desk.now))
    assert paid.body["state"] == "accounting_adjusted" and paid.body["id"] == approved.body["id"]
    assert desk.provider.submit_calls == ["synthetic-c-n01-key"] and len(desk.journals(paid)) == 1


def test_c_n01_a_dispute_stops_new_refunds_and_does_not_decide_the_service(desk):
    payment = desk.deal["payment_id"]
    before, contract, services = desk.trace(payment), desk.contract(desk.deal).body, desk.services()
    with desk.nothing_changes():
        assert desk.notify(payment, "disputed", actor=MAKER)[1].status == 403
    notice, accepted = desk.notify(payment, "disputed")
    assert accepted.body["status"] == "accepted"
    with desk.nothing_changes():
        assert desk.notify(payment, "disputed", body=notice)[1].body["status"] == "duplicate"
        for total in (1, 36000):
            desk.refused(desk.preview(desk.draft(desk.deal, total)), 409, "payment_not_refundable")
        desk.refused(desk.call(MAKER, "POST", REFUNDS, desk.draft(desk.deal, 1000), expect=ANY), 409, "payment_not_refundable")
    # A dispute is not a refund, and it changes neither the original receipt nor the contract.
    assert desk.trace(payment) == before | {"payment_state": "disputed"} and amount(before["refunded"]) == 0
    assert (desk.contract(desk.deal).body, desk.services()) == (contract, services)
    assert not desk.provider.submit_calls and not desk.harness.m14_state().journals


def test_c_n01_a_dispute_after_a_full_refund_moves_no_more_money(desk):
    sent = desk.unknown(desk.deal, 36000, tax=desk.deal["tax"])
    assert desk.answer(sent)[1].body["status"] == "accepted"
    trace = desk.trace(desk.deal["payment_id"])
    assert (trace["payment_state"], amount(trace["refunded"])) == ("refunded", 36000)
    with desk.nothing_changes():
        assert desk.answer(sent)[1].body["status"] == "quarantined"
    assert desk.notify(desk.deal["payment_id"], "disputed")[1].body["status"] == "quarantined"
    assert desk.trace(desk.deal["payment_id"]) == trace
    desk.refused(desk.preview(desk.draft(desk.deal, 1)), 409, "payment_not_refundable")
    assert len(desk.provider.submit_calls) == len(desk.journals(sent)) == len(desk.confirmations(sent)) == 1


def test_c_e01_a_refund_nobody_can_find_is_handed_over_and_stays_on_hold(desk, monkeypatch):
    sent = desk.unknown(desk.deal, 20000)
    monkeypatch.setattr(desk.provider, "query", lambda key: None)
    seen = desk.investigate(sent).body
    assert (seen["state"], seen["last_lookup"]["state"]) == ("unknown", "unknown")
    handed = desk.investigate(sent, "handoff", reason="provider_confirmation_required").body
    assert (handed["responsible_role"], len(handed["timeline"])) == ("finance_checker", 2)

    def held():
        assert desk.read(sent).body["state"] == "reconciliation_required" and not desk.journals(sent)
        desk.refused(desk.preview(desk.draft(desk.deal, 20000)), 409, "refund_amount_exceeds_payment")

    held()
    # Neither an interim notice nor a receipt for another amount settles the original.
    assert desk.answer(sent, "pending")[1].body["status"] == "accepted"
    held()
    assert desk.answer(sent, amount=money(19999))[1].body["status"] == "quarantined"
    held()
    assert desk.answer(sent)[1].body["status"] == "accepted"
    assert desk.read(sent).body["state"] == "accounting_adjusted" and desk.case(sent).body["state"] == "succeeded"
    assert amount(desk.trace(desk.deal["payment_id"])["refunded"]) == 20000
    assert len(desk.provider.submit_calls) == len(desk.journals(sent)) == 1


@product_gap("G15", "the same amount can be requested again while a partial refund is unknown")
def test_gap_c_n01_the_same_amount_waits_for_an_unknown_partial_refund(desk):
    desk.unknown(desk.deal, 1000)
    draft = desk.draft(desk.deal, 1000)
    trial = desk.preview(draft)
    again = desk.submit(draft, trial) if trial.status == 200 else trial
    required(again.status == 409, (again.status, again.body.get("state")))


@product_gap("G16", "a definitely failed refund can be neither corrected nor replaced")
def test_gap_c_n01_a_failed_refund_has_a_way_forward(desk):
    sent = desk.unknown(desk.deal, 20000)
    assert desk.answer(sent, "failed")[1].body["status"] == "accepted"
    assert desk.read(sent).body["state"] == "failed"
    actions = {actor: desk.read(sent, actor).body["allowed_actions"] for actor in (MAKER, CHECKER, PAYER)}
    again = desk.preview(desk.draft(desk.deal, 20000))
    required(any(actions.values()) or again.status == 200, (actions, again.status, again.body.get("code")))


@product_gap("G17", "an approved refund is still paid out after the payment is disputed")
def test_gap_c_n01_an_approved_refund_stops_when_the_payment_is_disputed(desk):
    approved = desk.decide(desk.request(desk.deal, 20000))
    assert desk.notify(desk.deal["payment_id"], "disputed")[1].body["status"] == "accepted"
    sent = desk.pay_out(approved, outcome=RefundProviderResult("confirmed", "psp-g17", desk.now))
    required(not desk.provider.submit_calls, (sent.status, sent.body.get("state"), len(desk.provider.submit_calls)))


@product_gap("G18", "a confirmed refund erases the open dispute of the same payment")
def test_gap_c_n01_a_confirmed_refund_keeps_the_dispute_open(desk):
    sent, payment = desk.unknown(desk.deal, 20000), desk.deal["payment_id"]
    assert desk.notify(payment, "disputed")[1].body["status"] == "accepted"
    assert desk.trace(payment)["payment_state"] == "disputed"
    assert desk.answer(sent)[1].body["status"] == "accepted"
    more = desk.preview(desk.draft(desk.deal, 1000))
    state = desk.trace(payment)["payment_state"]
    required(state == "disputed" and more.status == 409, (state, more.status))


@product_gap("G19", "the result of a dispute cannot be recorded")
def test_gap_c_n01_a_dispute_can_be_closed_by_its_result(desk):
    payment = desk.deal["payment_id"]
    assert desk.notify(payment, "disputed")[1].body["status"] == "accepted"
    replies = [desk.notify(payment, status)[1].body["status"] for status in ("paid", "failed")]
    state = desk.trace(payment)["payment_state"]
    required(state != "disputed", (replies, state, len(desk.harness.m14_state().journals)))


@product_gap("G20", "a refund without an answer is submitted a second time")
def test_gap_c_e01_a_missing_record_is_no_proof_that_nothing_was_sent(desk, monkeypatch):
    sent = desk.unknown(desk.deal, 20000)
    monkeypatch.setattr(desk.provider, "query", lambda key: None)
    again = desk.pay_out(sent)
    required(len(desk.provider.submit_calls) == 1, (again.status, again.body.get("code"), len(desk.provider.submit_calls)))


@product_gap("G21", "a dispute notice cannot carry its reply deadline")
def test_gap_c_e02_the_notice_keeps_its_reply_deadline(desk):
    reply = desk.notify(desk.deal["payment_id"], "disputed", reply_due_at=iso(desk.now + timedelta(days=5)))[1]
    required(reply.status == 202, (reply.status, reply.body["detail"]))


@product_gap("G22", "there is no work item, evidence list or reply for a dispute")
def test_gap_c_e02_a_dispute_can_be_worked_and_answered(desk):
    assert desk.notify(desk.deal["payment_id"], "disputed")[1].body["status"] == "accepted"
    paths = desk.harness.client.app.openapi()["paths"]
    assert "/api/v1" + REFUNDS in paths
    routes = [path for path in paths if "dispute" in path or "chargeback" in path]
    work = {path: len(desk.call(CHECKER, "GET", path).body["items"]) for path in (ITEMS, REFUNDS, f"{RECOVERY}?kind=refund")}
    required(routes or any(work.values()), (routes, work))
