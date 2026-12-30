"""UC-11-F-E04. An explicit decision to stop renewing never ends paid service."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from modules.crm.domain import ConflictError, new_id, wire_time
from modules.crm.synthetic_sources import SyntheticSourceInputs
from tests.modules.crm.test_ux5_opportunity_flows import (
    NOW, contracted, desk, follow_up,
)


def attempt(status, amount="12000.00"):
    return SimpleNamespace(id=new_id(), status=status, amount=Decimal(amount))


def periods(tenant, settings, *, payment=None, bills=(), receipt=None, at=NOW):
    """A read-only M02 adapter snapshot with one independent next term and a second tenant."""
    contract, customer, chain = new_id(), new_id(), new_id()
    end = NOW + timedelta(days=14)
    rows = SimpleNamespace(contracts={}, entitlements={}, contract_services={})
    ids, services = [], []
    for index, (instruction, automatic) in enumerate(settings):
        service, entitlement = new_id(), new_id()
        ids.append(entitlement)
        period = SimpleNamespace(
            id=service, contract_id=contract, service_chain_id=chain, service_code=f"code{index}",
            predecessor_service_id=None, starts_at=end - timedelta(days=30), ends_at=end,
            auto_renew=automatic, renewal_instruction=instruction)
        right = SimpleNamespace(contract_id=contract, customer_id=customer, contract_service_id=service,
                                feature_code=period.service_code, valid_from=period.starts_at, valid_until=end)
        services.append(period)
        rows.contract_services[tenant, service] = period
        rows.entitlements[tenant, entitlement] = right
        rows.contract_services[new_id(), service] = SimpleNamespace(**{**vars(period), "renewal_instruction": None})
    following = SimpleNamespace(**{**vars(period), "id": new_id(), "predecessor_service_id": service,
                                   "starts_at": end, "ends_at": end + timedelta(days=30),
                                   "auto_renew": False, "renewal_instruction": None})
    services.append(following)
    next_id = new_id()
    rows.contract_services[tenant, following.id] = following
    rows.entitlements[tenant, next_id] = SimpleNamespace(**{
        **vars(right), "contract_service_id": following.id, "status": "locked", "payment_condition_ref": None, "valid_from": end, "valid_until": following.ends_at})
    original = deepcopy(rows)
    module = SimpleNamespace(repository=SimpleNamespace(read=lambda read: read(rows)))
    payments = SimpleNamespace(period_ref=lambda owner, key: receipt if (owner, key) == (tenant, following.id) else None)
    world = SimpleNamespace(tenant_id=tenant, modules={"M02": module}, service=lambda *_: SimpleNamespace(payments=payments))
    if payment:
        bills = [(len(settings) - 1, [attempt(payment, "24000.00")])]
    if bills:
        finance = SimpleNamespace(invoices={}, payments={})
        # One invoice per group of attempts. The last service is the direct successor.
        for index, attempts in bills:
            billed = services[index]
            line = SimpleNamespace(service_code=billed.service_code, contract_service_id=billed.id,
                                   service_period_start=end.date())
            invoice_id = new_id()
            paid = sum((a.amount for a in attempts if a.status == "paid"), Decimal("0"))
            finance.invoices[tenant, invoice_id] = SimpleNamespace(
                contract_id=contract, customer_id=customer, lines=[line], paid_amount=paid, total_amount=Decimal("24000.00"))
            for a in attempts:
                created = NOW - timedelta(minutes=1) + timedelta(seconds=len(finance.payments))
                finance.payments[tenant, a.id] = SimpleNamespace(
                    **vars(a), created_at=created, invoice_id=invoice_id)
        world.modules["M14"] = SimpleNamespace(repository=SimpleNamespace(read=lambda read: read(finance)))
    inputs = SyntheticSourceInputs(world, NOW)
    result = [inputs.renewal(tenant, contract, key, at) for key in [None, *ids]]
    assert inputs.renewal(tenant, contract, next_id, end).offer_blocker(end) is None
    assert inputs.renewal(new_id(), contract, ids[0], NOW) is None
    assert rows == original
    return result


@pytest.mark.parametrize("settings, reason", [
    ([("declined", False)] * 2, "non_renewal_registered"),
    ([("authorized", True)] * 2, "automatic_renewal"),
    ([(None, False)] * 2, None),
    ([("declined", False), (None, False)], "source_condition_missing"),
    ([("authorized", True), ("declined", False)], "source_condition_missing"),
    ([("authorized", False)], "source_condition_missing"),
    ([("declined", True)], "source_condition_missing"),
])
def test_only_unanimous_current_period_instructions_are_usable(tenant_id, settings, reason):
    for facts in periods(tenant_id, settings):
        assert facts.offer_blocker(NOW) == reason
        assert set(facts.wire()) == {"ends_at", "mode", "payment", "payment_id", "successor_contract_id"}
        assert facts.termination_registered is False


def test_explicit_refusal_retires_reminder_and_rejects_the_next_generated_offer(desk):
    tenant = desk.actors.tenant_id
    signal = desk.signal("S05", service_ends_at=NOW + timedelta(days=14))
    contracted(desk, signal)
    assert desk.service.sweep_worklists(tenant).created == 1
    desk.feed.renewals[signal.current_contract_id] = periods(tenant, [("declined", False)])[0]
    assert desk.service.sweep_worklists(tenant).updated == 1
    assert desk.todos(signal.customer_id)[0]["state"] == "completed"
    result, = desk.generate("S05")
    assert (result["reason"], result["handler"]) == ("non_renewal_registered", "contract_operations")
    assert not desk.state.opportunities


def test_exact_refusal_closes_open_offer_once_with_audit_and_outbox(desk):
    tenant = desk.actors.tenant_id
    signal, opportunity = desk.opened("S05", service_ends_at=NOW + timedelta(days=14))
    _, untouched = desk.opened("S05", service_ends_at=signal.service_ends_at)
    contracted(desk, signal)
    desk.contact(opportunity)
    desk.act(opportunity, "recommend")
    follow_up(desk, opportunity, version=3)
    prior = desk.state
    desk.feed.renewals[signal.current_contract_id] = periods(tenant, [("declined", False)])[0]
    assert desk.case(opportunity)["outreach_exclusion"] == "non_renewal_registered"
    assert desk.service.sweep_worklists(new_id()).updated == 0
    assert desk.service.sweep_worklists(tenant).updated == 1
    after = desk.state
    row = after.opportunities[tenant, opportunity]
    assert (row.status, row.loss_reason_code) == ("lost", "declined")
    assert row.version == prior.opportunities[tenant, opportunity].version + 1
    assert after.opportunities[tenant, untouched] == prior.opportunities[tenant, untouched]
    assert after.contracts == prior.contracts and after.support_cases == prior.support_cases
    assert after.source_assignments[tenant, opportunity].contacts == prior.source_assignments[tenant, opportunity].contacts
    assert desk.todos(signal.customer_id)[0]["state"] == "completed"
    emitted, = [after.outbox[key] for key in after.outbox.keys() - prior.outbox.keys()]
    assert emitted.payload["state"] == "lost" and emitted.aggregate_id == opportunity
    assert after.audit_events[-1].correlation_id == emitted.correlation_id
    assert after.audit_events[-1].reason_code == "non_renewal_registered"
    assert desk.service.sweep_worklists(tenant).updated == 0
    assert desk.state.outbox == after.outbox


@pytest.mark.parametrize("hold, reason", [
    ("unknown", "payment_result_unknown"), ("failed", "payment_obstacle"),
    ("settled", "already_renewed"), ("complaint", "service_restricted"),
    ("mixed", "source_condition_missing"), ("later", "contract_dates_conflict"),
])
def test_unresolved_or_unrelated_facts_do_not_fabricate_a_loss(desk, hold, reason):
    tenant = desk.actors.tenant_id
    signal, opportunity = desk.opened("S05", service_ends_at=NOW + timedelta(days=14))
    settings = [("declined", False), (None, False)] if hold == "mixed" else [("declined", False)]
    facts = periods(tenant, settings)[0]
    if hold in {"unknown", "failed", "settled"}:
        facts = replace(facts, payment=hold, payment_id=new_id(),
                        successor_contract_id=signal.current_contract_id if hold == "settled" else None)
    elif hold == "complaint":
        desk.complaint(signal.customer_id)
    elif hold == "later":
        facts = replace(facts, ends_at=facts.ends_at + timedelta(days=30))
    desk.feed.renewals[signal.current_contract_id] = facts
    before = desk.facts()
    desk.service.sweep_worklists(tenant)
    assert desk.facts() == before
    assert desk.case(opportunity)["outreach_exclusion"] == reason


@pytest.mark.parametrize("status, reason", [("paid", "already_renewed"), ("unknown", "payment_result_unknown"),
                                            ("failed", "payment_obstacle")])
def test_another_service_in_the_same_period_has_a_financial_result(tenant_id, status, reason):
    for facts in periods(tenant_id, [("declined", False)] * 2, payment=status):
        assert facts.payment_id
        assert (facts.payment_blocker or facts.notice_blocker) == reason
        assert facts.offer_blocker(NOW) == ("paid_pending_activation" if status == "paid" else reason)


@pytest.mark.parametrize("attempts", [
    ("paid",), ("paid", "failed"), ("failed", "paid"), ("paid", "paid"), ("paid", "failed", "paid"),
])
def test_declined_term_tracks_one_invoice_balance_and_its_own_attempts(tenant_id, attempts):
    batch = [attempt(status) for status in attempts]
    for facts in periods(tenant_id, [("declined", False)] * 2, bills=[(0, batch)]):
        assert facts.renewal_instruction == "declined"
        if attempts.count("paid") == 2:
            assert (facts.payment, facts.payment_id) == ("settled", batch[-1].id)
            assert facts.offer_blocker(NOW) == "paid_pending_activation"
        else:
            reference = next((a for a in batch if a.status == "failed"), batch[0])
            assert (facts.payment, facts.payment_id) == ("failed", reference.id)
            assert facts.offer_blocker(NOW) == "payment_obstacle"


@pytest.mark.parametrize("setting", [("declined", False), ("authorized", True)])
def test_two_half_payments_on_separate_bills_do_not_settle_the_term(tenant_id, setting):
    first, second = attempt("paid"), attempt("paid")
    bills = [(0, [first]), (-1, [second])]
    for facts in periods(tenant_id, [setting] * 2, bills=bills):
        assert (facts.payment, facts.payment_id) == ("failed", second.id)
        assert facts.offer_blocker(NOW) == "payment_obstacle"


@pytest.mark.parametrize("service", [0, 1, -1], ids=["same-service", "sibling", "direct-successor"])
@pytest.mark.parametrize("partial_first", [True, False])
def test_fully_paid_invoice_cannot_cover_a_separate_instalment(tenant_id, service, partial_first):
    partial = attempt("paid")
    settled = [attempt("failed"), attempt("paid", "24000.00")]
    bills = [(0, [partial]), (service, settled)]
    if not partial_first:
        bills.reverse()
    for facts in periods(tenant_id, [("declined", False)] * 2, bills=bills):
        assert (facts.payment, facts.payment_id) == ("failed", partial.id)
        assert facts.offer_blocker(NOW) == "payment_obstacle"


def test_partial_invoice_keeps_its_failed_attempt_even_with_a_paid_sibling_receipt(tenant_id):
    unpaid = [attempt("failed"), attempt("paid")]
    settled = [attempt("failed"), attempt("paid", "24000.00")]
    receipt = settled[-1].id
    bills = [(0, unpaid), (-1, settled)]
    for facts in periods(tenant_id, [("declined", False)] * 2, bills=bills, receipt=receipt):
        assert (facts.payment, facts.payment_id) == ("failed", unpaid[0].id)
        assert facts.offer_blocker(NOW) == "payment_obstacle"
    # Once the outstanding invoice clears, M02 owns activation of the precise next period.
    unpaid.append(attempt("paid"))
    start = NOW + timedelta(days=14)
    for facts in periods(tenant_id, [("declined", False)] * 2, bills=bills, receipt=receipt, at=start):
        assert (facts.payment, facts.payment_id) == ("settled", receipt)
        assert facts.activation_missing and facts.offer_blocker(start) == "paid_pending_activation"


@pytest.mark.parametrize("status", ["pending", "authorized", "unknown"])
def test_unknown_original_precedes_partial_balance_and_another_period_receipt(tenant_id, status):
    pending, paid = attempt(status), attempt("paid", "24000.00")
    bills = [(1, [pending]), (0, [attempt("paid")]), (-1, [paid])]
    for facts in periods(tenant_id, [("declined", False)] * 2, bills=bills, receipt=paid.id):
        assert (facts.payment, facts.payment_id) == ("unknown", pending.id)
        assert facts.offer_blocker(NOW) == "payment_result_unknown"


def test_decline_does_not_close_a_paid_period_awaiting_activation(desk):
    signal, opportunity = desk.opened("S05", service_ends_at=NOW + timedelta(days=14))
    tenant, cid = desk.actors.tenant_id, signal.current_contract_id
    paid = periods(tenant, [("declined", False)] * 2, payment="paid")[0]
    desk.feed.renewals[cid] = paid
    desk.service.sweep_worklists(tenant)
    assert desk.state.opportunities[tenant, opportunity].status == "open"
    assert desk.case(opportunity)["outreach_exclusion"] == "paid_pending_activation"
    assert desk.case(opportunity)["renewal"]["payment_id"] == paid.payment_id
    desk.feed.renewals[cid] = replace(paid, successor_contract_id=cid)
    assert desk.case(opportunity)["outreach_exclusion"] == "already_renewed"


def test_existing_complaint_goes_to_service_and_does_not_reopen_the_proposal(desk):
    signal = desk.signal("S05", service_ends_at=NOW + timedelta(days=14))
    complaint = desk.complaint(signal.customer_id)
    desk.feed.renewals[signal.current_contract_id] = periods(desk.actors.tenant_id, [("declined", False)])[0]
    decision, = desk.generate("S05")
    assert (decision["reason"], decision["handler"]) == ("service_restricted", "service")
    assert desk.state.support_cases[desk.actors.tenant_id, complaint].open
    assert not desk.state.opportunities


def test_manual_offer_and_new_followups_recheck_declined_period(desk):
    tenant = desk.actors.tenant_id
    signal = desk.signal("S05", service_ends_at=NOW + timedelta(days=14))
    contracted(desk, signal)

    def offer(contract):
        return desk.service.create_opportunity(desk.actors.sales(), {
            "customer_id": signal.customer_id, "type": "renewal", "contract_id": contract,
            "service_code": "STANDARD_ADVISORY", "reason_code": "renewal_due", "owner_id": desk.actors.sales_id,
            "due_at": wire_time(NOW + timedelta(days=1))}, idempotency_key=f"manual-{new_id()}").data["id"]

    opened = offer(signal.current_contract_id)
    desk.feed.renewals[signal.current_contract_id] = periods(tenant, [("declined", False)])[0]
    for operation in (lambda: offer(signal.current_contract_id), lambda: offer(new_id()),
                      lambda: follow_up(desk, opened, action="renewal_offer")):
        with pytest.raises(ConflictError) as caught:
            operation()
        assert caught.value.code == "non_renewal_registered"
    other = desk.signal("S05", customer=signal.customer_id, service_ends_at=signal.service_ends_at)
    contracted(desk, other)
    untouched = offer(other.current_contract_id)
    desk.service.sweep_worklists(tenant)
    assert desk.state.opportunities[tenant, opened].status == "lost"
    assert desk.state.opportunities[tenant, untouched].status == "open"
