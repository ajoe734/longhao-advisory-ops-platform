"""UX5-PRICING: an accepted fixed quote continues in the original UC-04 entry, through the composed API.

S13.1 to S13.3 step by step are in tests/modules/pricing. Here one deal goes on to the contract, the
entitlement, the payment and the receivable. Every price, policy, approval and receipt is synthetic.
"""
from calendar import isleap
from datetime import UTC, date, datetime
from decimal import Decimal
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests/modules/pricing"))

from longhao_platform import synthetic_seed  # noqa: E402
from longhao_platform.synthetic_seed import iso  # noqa: E402
from longhao_platform.types import utc_now  # noqa: E402
from modules.compliance.gate import CUSTOMER_DISPLAY, DEDICATED_MEMBER_PORTFOLIO, SERVICE_ACTIVATION  # noqa: E402
from modules.contracts_entitlements.domain import wire_time  # noqa: E402
from modules.finance_control.recognition import recognized_windows  # noqa: E402
from modules.pricing.plans import _months_after  # noqa: E402
from modules.subscriptions.service import Subscriptions, one_charge  # noqa: E402
from test_ux5_workspace_host import (  # noqa: E402
    CHECKER, DAY, OPS, SALES, Desk, ExistingApplication, refused,
)

APPLICATIONS = "/subscriptions/applications"
MEMBER = "member-a"
HOUR = DAY / 24
QUOTED = "66000.00"  # The public plan costs 72000.00. Only the accepted quote explains this amount.


class Linked(dict):
    """S13.3 asks UC-04 which application took a consent. Nothing is filled in by the test."""

    def __init__(self, world):
        self.world = world

    def get(self, key, default=None):
        return self.world.service("M02", "subscriptions").application_for(*key) or default


class DealDesk(Desk):
    def __init__(self, path, **plan):
        super().__init__(path)
        self.plan_terms = plan
        self.company.applications = Linked(self.world)
        self.subscriptions: Subscriptions = self.world.service("M02", "subscriptions")
        self.authority.approve(DEDICATED_MEMBER_PORTFOLIO, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
        s = self.seed
        document = s.asset("contract package DEDICATED 2026.11", content="synthetic dedicated contract terms 2026.11")
        package = s.call("contract-operator", "POST", "/contract-packages", {
            "package_code": "DEDICATED", "version_label": "2026.11", "service_codes": [DEDICATED_MEMBER_PORTFOLIO],
            "effective_from": iso(s.now - DAY), "acceptance_terms_version": "terms-2026.11",
            "documents": [{"asset_id": document.asset_id, "sha256": document.sha256, "media_type": "application/pdf",
                           "classification": "internal", "scan_status": "clean"}]})
        approved = s.call("compliance-reviewer", "POST", f"/contract-packages/{package.body['id']}/approval",
                          {"decision": "approve", "reason_code": "terms_reviewed"}, etag=package.etag).body
        self.dedicated = {"package_id": approved["id"], "package_sha256": self.agreements().packages[
            self.world.tenant_id, approved["id"]].package_sha256}

    def deal(self, name, *, accept=True, start=None, months=12, **terms):
        """A new service next to the current contract, approved by the company and answered by the customer."""
        case = self.case(name, service=DEDICATED_MEMBER_PORTFOLIO)
        if (self.world.tenant_id, case.plan) not in self.books.plans:
            self.approved_plan(case, relationship="parallel", package_version_id=self.dedicated["package_id"],
                               offer_version="offer-dedicated-1", tax_mapping_version=synthetic_seed.TAX_MAPPING_VERSION,
                               valid_until=self.company.now() + 300 * DAY, **self.plan_terms)
        start = start or self.seed.now.date()
        self.file_terms(case, **{"amount": QUOTED, "service_start": start, "service_end": _months_after(start, months), **terms})
        assert self.quote_step(case, SALES).status_code == 201
        self.sign_quote(case)
        assert self.quote_step(case, CHECKER).json()["status"] == "awaiting_customer"
        assert self.quote_step(case, OPS).json()["status"] == "delivery_requested"
        if accept:
            assert self.receipt(case, "accepted").json()["status"] == "accepted"
        return case

    def number(self, case):
        """The version printed on the document the customer received."""
        return self.provider.sent[self.stored(case).snapshot.digest][1]["version"]

    def apply(self, case, *, key=None, persona=MEMBER, plan="dedicated_member", version=None, **body):
        return self.client.post("/api/v1" + APPLICATIONS, json={
            "plan_id": plan, "preceding_contract_id": self.member["contract_id"],
            "accepted_quote": {"id": case.quote, "version": version or self.number(case)}, **body,
        }, headers={**self.headers(persona), "Idempotency-Key": key or str(uuid4())})

    def headers(self, persona):
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        return {"Authorization": PERSONAS_BY_KEY[persona].authorization}

    def applied(self, case):
        reply = self.apply(case)
        assert reply.status_code == 201, reply.text
        return reply.json()

    def finish(self, application, *, stop_after=None, decide=None):
        """The platform's own signature, KYC, AML, acceptance and payment on this application."""
        seed = Dedicated(self, application)
        seed.decide = decide
        return synthetic_seed.onboard_customer(seed, self.dedicated, MEMBER, "合成原契約會員", "+886900008620",
                                               annual_fee=QUOTED, stop_after=stop_after)

    def meet(self, case):
        """The salesperson of the case met this customer before anything was paid."""
        s = self.seed
        opportunity = s.call(case.owner, "GET", f"/crm/opportunities/{case.id}")
        evidence = [s.asset(f"{name} {case.id}", content=f"synthetic {name} {case.id}", customer_id=self.member["customer_id"]).asset_id
                    for name in ("meeting notes", "customer reply")]
        return s.call(case.owner, "POST", f"/crm/opportunities/{case.id}/activities", {
            "activity_type": "meeting", "occurred_at": iso(utc_now()), "activity_evidence_asset_id": evidence[0],
            "customer_response_evidence_id": evidence[1], "needs_summary": "客戶說明需要專屬組合", "next_action": "協助完成申辦",
            "next_action_due_at": iso(utc_now() + DAY), "outcome": "proposal_requested"}, etag=opportunity.etag).body["id"]

    def claim(self, case, activity, application, service, payment):
        opportunity = self.seed.call(case.owner, "GET", f"/crm/opportunities/{case.id}")
        return self.seed.call(case.owner, "POST", f"/crm/opportunities/{case.id}/conversion-claims", {
            "application_id": application, "contract_id": service, "finance_transaction_ref": payment,
            "sales_activity_ids": [activity], "conversion_type": "new_subscription",
            "claimed_salesperson_id": self.seed.actor(case.owner), "reason_code": "closed_new_subscription"},
            etag=opportunity.etag)

    def credit(self, case, activity, claim, expect=(200,)):
        """The supervisor decides who brought this deal about. The claim itself is not a result."""
        review = self.seed.asset(f"conversion review {claim.body['id']}", content=f"synthetic review {uuid4()}")
        return self.seed.call("sales-supervisor", "POST", f"/crm/conversions/{claim.body['id']}/decision", {
            "decision": "approve", "reason_code": "evidence_sufficient", "approved_salesperson_id": self.seed.actor(case.owner),
            "qualifying_activity_ids": [activity], "causality_evidence_asset_id": review.asset_id},
            etag=claim.etag, expect=expect).body

    def bill(self, application, contract_id):
        """Finance bills the contract's own service window and waits for the card provider."""
        s, [row] = self.seed, self.contract(contract_id)["services"]
        now = utc_now()
        untaxed = (Decimal(QUOTED) / Decimal("1.05")).quantize(Decimal("0.01"))
        invoice = s.call("finance-operator", "POST", "/finance/invoices", {
            "customer_id": self.member["customer_id"], "contract_id": contract_id, "invoice_date": now.date().isoformat(),
            "due_date": (now + 14 * DAY).date().isoformat(), "invoice_type": "service", "lines": [{
                "contract_service_id": row["contract_service_id"], "service_code": row["service_code"],
                "service_period_start": row["service_period_start"][:10], "service_period_end": row["service_period_end"][:10],
                "quantity": 1, "untaxed_service_amount": {"amount": str(untaxed), "currency": "TWD"},
                "tax_amount": {"amount": str(Decimal(QUOTED) - untaxed), "currency": "TWD"},
                "tax_code": synthetic_seed.TAX_CODE, "tax_mapping_version": synthetic_seed.TAX_MAPPING_VERSION}]}).body["id"]
        money = {"amount": QUOTED, "currency": "TWD"}
        intent = s.call("finance-operator", "POST", "/finance/payment-intents", {
            "application_id": application, "invoice_id": invoice, "amount": money, "method": "card",
            "return_route": "application_progress"}).body["id"]
        return SimpleNamespace(invoice=invoice, service=row["contract_service_id"], untaxed=untaxed, payment=intent)

    def receive(self, application, intent):
        s, money = self.seed, {"amount": QUOTED, "currency": "TWD"}
        receipt = s.asset(f"payment receipt {intent}", content=f"synthetic card payment receipt {intent}")
        s.call("payment-adapter", "POST", "/webhooks/payments", {
            "event_id": str(uuid4()), "provider_transaction_ref": f"ptx-{intent[:8]}", "payment_intent_id": intent, "status": "paid",
            "amount": money, "provider_occurred_at": iso(utc_now()), "evidence_asset_id": receipt.asset_id,
        }, headers=s.webhook_headers("payment-provider-01"))
        s.world.tick()
        confirmed = synthetic_seed.latest_event(s.world, "finance.payment_confirmed", application_id=application)
        assert confirmed["payload"]["payment_id"] == intent

    def progress(self, application, persona=OPS):
        reply = self.client.get(f"/api/v1{APPLICATIONS}/{application}", headers=self.headers(persona))
        assert reply.status_code == 200, reply.text
        return reply.json()

    def contract(self, contract_id):
        return self.seed.call("contract-operator", "GET", f"/contracts/{contract_id}").body

    def agreements(self):
        return self.world.modules["M02"].repository.snapshot()

    def money(self):
        """What finance and sales count. M14 also keeps contract notices, which are not money."""
        m14, m10 = (self.world.modules[name].repository.snapshot() for name in ("M14", "M10"))
        return (m14.invoices, m14.payments, m14.service_schedules, m14.revenue_recognitions, m10.conversions)

    def drop(self, application):
        """The customer ends an open application, so the next case can start."""
        state = self.progress(application, MEMBER)
        self.seed.call(MEMBER, "POST", f"/applications/{application}/withdrawal", {"reason_code": "changed_mind"},
                       etag=f'"{state["application_version"]}"')


class Dedicated(ExistingApplication):
    decide = None

    def call(self, persona, method, path, body=None, **options):
        if path.endswith("/suitability-assessments"):
            body = {**body, "service_codes": [synthetic_seed.SERVICE_CODE, DEDICATED_MEMBER_PORTFOLIO]}
            return synthetic_seed.Seeder.call(self, persona, method, path, body, **options)
        if path.endswith("/company-acceptance") and self.decide:
            return self.decide(lambda changed, expect: synthetic_seed.Seeder.call(
                self, persona, method, path, changed, **{**options, "expect": expect}), body)
        return super().call(persona, method, path, body, **options)


@pytest.fixture(scope="module")
def desk(tmp_path_factory):
    desk = DealDesk(tmp_path_factory.mktemp("deal") / "quotes.sqlite3")
    with desk.client:
        yield desk
    assert not desk.world.failures


def test_one_deal_forms_one_contract_right_payment_and_credit(tmp_path):
    desk = DealDesk(tmp_path / "quotes.sqlite3")
    with desk.client:
        check_one_deal(desk)


def check_one_deal(desk):
    case = desk.deal("whole")
    quote, before, money = desk.stored(case).snapshot, desk.business(), desk.money()
    opened = desk.applied(case)
    application = opened["application_id"]
    # The application carries the accepted conditions. Nothing is sold, owed or credited by opening it.
    assert opened["fixed_total"] == {"amount": QUOTED, "currency": "TWD"} and opened["relation"] == "parallel"
    assert opened["package_version_id"] == quote.terms.package_version_id
    assert opened["preceding_contract_id"] == desk.member["contract_id"]
    assert desk.business() == before
    view = desk.view(case, OPS)["quote"]
    assert view["application_id"] == application and view["contract_impact"] == "application_review"
    check = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=desk.stored(case).version).json()
    assert check["accepted"] is True and "contract" in check["application_conditions"]

    meeting = desk.meet(case)
    contract_id = desk.finish(application, stop_after="accepted")["contract_id"]
    # The contract is accepted and still unpaid, so there is no right, no revenue and no sales credit.
    progress = desk.progress(application)
    assert progress["company_acceptance"] == "accepted" and progress["payment"]["state"] == "pending"
    assert progress["entitlement"]["state"] != "active" and desk.money() == money
    conditions = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=desk.stored(case).version).json()
    assert {"payment", "contract"} == set(conditions["application_conditions"])

    paid = desk.bill(application, contract_id)
    claim = desk.claim(case, meeting, application, paid.service, paid.payment)
    assert desk.credit(case, meeting, claim, expect=(409,))["code"] == "conversion_not_effective"
    desk.receive(application, paid.payment)
    row = desk.contract(contract_id)
    [service] = row["services"]
    assert row["state"] == "effective" and service["service_code"] == quote.terms.service_code
    assert (service["service_period_start"][:10], service["service_period_end"][:10]) == (
        quote.terms.service_start.isoformat(), quote.terms.service_end.isoformat())
    progress = desk.progress(application)
    assert progress["payment"]["state"] == "confirmed" and progress["entitlement"]["state"] == "active"

    # Two contracts stand side by side. The earlier one kept its state, period and rights.
    after = desk.agreements()
    tenant, old = desk.world.tenant_id, desk.member["contract_id"]
    assert after.contracts[tenant, old] == before[0][tenant, old]
    assert all(after.entitlements[key] == value for key, value in before[2].items())
    assert len(after.contracts) == len(before[0]) + 1
    [service_row] = [s for s in after.contract_services.values() if s.contract_id == contract_id]
    assert service_row.untaxed_contract_amount == QUOTED

    # The money received is a receivable for this contract and window. None of it is revenue yet.
    finance = desk.world.modules["M14"].repository.snapshot()
    assert finance.invoices[tenant, paid.invoice].contract_id == contract_id
    [schedule] = [v for v in finance.service_schedules.values() if v.invoice_id == paid.invoice]
    assert (schedule.contract_service_id, schedule.untaxed_amount) == (paid.service, paid.untaxed)
    assert (schedule.period_start, schedule.period_end) == (quote.terms.service_start, quote.terms.service_end)
    assert schedule.id not in recognized_windows(finance, tenant)

    # The same claim counts now that the contract is effective and the money is confirmed.
    assert desk.credit(case, meeting, claim)["state"] == "approved"
    [conversion] = [c for c in desk.world.modules["M10"].repository.snapshot().conversions.values() if c.application_id == application]
    assert (conversion.opportunity_id, conversion.sales_actor_id) == (case.id, desk.seed.actor(case.owner))

    # S13.3 now points to the contract. Neither the quote nor a second request can make another one.
    view = desk.view(case, OPS)["quote"]
    assert view["contract_impact"] == "contract_review" and view["standing"]["blocked"] is None
    again = desk.apply(case)
    assert again.status_code == 201 and again.json()["application_id"] == application
    assert len(desk.agreements().contracts) == len(after.contracts)
    desk.sign_quote(case, "withdraw", "客戶要求取消")
    assert refused(desk.quote_step(case, CHECKER), 409, "QUOTE_CHANGE_BLOCKED")["detail"] == "contract_exists"


def test_a_consent_opens_one_application_however_often_it_is_sent(desk):
    case = desk.deal("once")
    key = str(uuid4())
    first = desk.apply(case, key=key)
    assert first.status_code == 201 and first.headers["Idempotency-Replayed"] == "false"
    application = first.json()["application_id"]
    for options in ({"key": key}, {}):
        reply = desk.apply(case, **options)
        assert reply.json()["application_id"] == application and reply.headers["Idempotency-Replayed"] == "true"
    assert refused(desk.apply(case, key=key, version=2), 409, "idempotency_conflict")
    assert refused(desk.apply(case, plan="standard_member"), 409, "accepted_quote_already_used")
    held = [row for row in desk.subscriptions.records.values() if row.quote and row.quote["id"] == case.quote]
    assert len(held) == 1 and held[0].quote["digest"] == desk.stored(case).snapshot.digest
    desk.drop(application)
    # A used consent is not used again after the customer ends the case. The company has to make a new offer.
    assert desk.apply(case).json()["state"] == "withdrawn"
    assert desk.view(case, OPS)["quote"]["contract_impact"] == "application_closed"


def test_only_a_current_consent_of_this_customer_opens_an_application(desk):
    case = desk.deal("refused", accept=False)
    before = len(desk.subscriptions.records)

    def stays_closed(reply, status=409, code="accepted_quote_not_open"):
        body = refused(reply, status, code)
        # The customer never learns a band, a capacity reading or an internal reason.
        assert not any(word in str(body) for word in ("synthetic-band", "contact_restricted", "capacity", "policy"))
        assert len(desk.subscriptions.records) == before

    stays_closed(desk.apply(case))  # Sent, not answered.
    desk.receipt(case, "read")
    stays_closed(desk.apply(case))  # Reading it is not consent.
    desk.receipt(case, "unknown")
    stays_closed(desk.apply(case))  # An unknown reply is looked up, not counted.
    assert desk.receipt(case, "accepted").json()["status"] == "accepted"
    stays_closed(desk.apply(case, version=2))  # Not the version that was accepted.
    stays_closed(desk.apply(SimpleNamespace(quote=str(uuid4())), version=1), 404, "accepted_quote_not_found")
    stays_closed(desk.apply(case, preceding_contract_id=None), code="accepted_quote_mismatch")
    stays_closed(desk.apply(case, plan="standard_member"), code="accepted_quote_mismatch")
    stays_closed(desk.apply(case, plan="model_signal"), code="quoted_plan_unsupported")
    stays_closed(desk.apply(case, persona=SALES), 403, "subscription_access_denied")  # Staff cannot answer for a customer.
    for forged in ({"quoted_price": "1"}, {"accepted_quote": {"id": case.quote, "version": 1, "amount": "1"}},
                   {"accepted_quote": {"id": case.quote, "version": True}}, {"accepted_quote": {"id": case.quote}}):
        assert desk.apply(case, **forged).status_code == 422
    desk.company.load[case.service] = {"committed": 10 ** 6}
    stays_closed(desk.apply(case))  # Accepted, but the company cannot take it now.
    desk.company.load.pop(case.service)
    desk.company.offset += 4 * DAY
    stays_closed(desk.apply(case))  # The offer has ended.
    desk.company.offset -= 4 * DAY
    # The same consent still works once what stopped it is gone.
    desk.drop(desk.applied(case)["application_id"])


def test_another_customer_cannot_take_the_quote(desk):
    case = desk.deal("foreign")
    other = synthetic_seed.onboard_customer(desk.seed, desk.config, "member-b", "合成其他會員", "+886900008621", stop_after="signed")
    assert other["customer_id"] != desk.member["customer_id"]
    refused(desk.apply(case, persona="member-b", preceding_contract_id=None), 404, "accepted_quote_not_found")
    desk.drop(desk.applied(case)["application_id"])


def test_an_unreadable_quote_source_is_not_an_answer(desk, monkeypatch):
    case = desk.deal("down")
    monkeypatch.setattr(desk.books, "down", True)
    assert refused(desk.apply(case), 503, "accepted_quote_unavailable")["retryable"] is True
    monkeypatch.undo()
    monkeypatch.setattr(desk.subscriptions, "quotes", None)
    refused(desk.apply(case), 503, "accepted_quote_unavailable")
    monkeypatch.undo()
    desk.drop(desk.applied(case)["application_id"])


def test_a_withdrawn_offer_stops_the_signature_and_keeps_the_application(desk):
    case = desk.deal("withdrawn")
    application = desk.applied(case)["application_id"]
    # Expiry does not end a case that was opened in time.
    desk.company.offset += 4 * DAY
    assert desk.subscriptions._quote_holds(desk.subscriptions.binding(desk.world.tenant_id, application))
    desk.company.offset -= 4 * DAY
    desk.sign_quote(case, "withdraw", "承接條件變更")
    assert desk.quote_step(case, CHECKER).json()["status"] == "withdrawn"
    with pytest.raises(synthetic_seed.SeedError, match="subscription_terms_unavailable"):
        desk.finish(application, stop_after="signed")
    assert desk.progress(application)["customer_signature"]["state"] == "pending"
    desk.drop(application)


def test_returned_terms_are_signed_again_as_accepted_or_not_at_all(desk):
    case = desk.deal("returned")
    application = desk.applied(case)["application_id"]
    signature = desk.finish(application, stop_after="signed")["signature_id"]
    current = desk.seed.call("cms-operator", "GET", f"/applications/{application}")
    desk.seed.call("company-acceptor", "POST", f"/applications/{application}/company-acceptance", {
        "decision": "request_changes", "package_version_id": desk.dedicated["package_id"], "customer_signature_id": signature,
        "reason_code": "terms_unclear", "correction_items": ["contract_terms"]}, etag=current.etag)
    desk.world.tick()

    def revise(**body):
        return desk.client.post(f"/api/v1{APPLICATIONS}/{application}/revision", json={"plan_id": "dedicated_member", **body}, headers={
            **desk.headers(MEMBER), "Idempotency-Key": str(uuid4()),
            "If-Match": f'"{desk.progress(application, MEMBER)["application_version"]}"'})

    # A public plan would change the price the customer agreed to.
    refused(revise(plan_id="standard_member"), 409, "quoted_terms_fixed")
    reply = revise()
    assert reply.status_code == 200, reply.text
    assert reply.json()["fixed_total"]["amount"] == QUOTED and reply.json()["customer_signature"]["state"] == "pending"
    assert desk.view(case, OPS)["quote"]["application_id"] == application
    assert desk.subscriptions.binding(desk.world.tenant_id, application).quote["digest"] == desk.stored(case).snapshot.digest
    desk.drop(application)


@pytest.mark.parametrize("moved", [False, True], ids=["agreed", "moved-with-consent"])
def test_the_contract_takes_the_agreed_start_and_length(tmp_path, moved):
    desk = DealDesk(tmp_path / "quotes.sqlite3")
    with desk.client:
        check_agreed_window(desk, moved)


def check_agreed_window(desk, moved):
    # A calendar year over 29 February is 366 days. A fixed 365-day period would take one away.
    year = next(y for y in range(desk.seed.now.year + 1, desk.seed.now.year + 9) if isleap(y))
    agreed = date(year - 1, 6, 1)
    if agreed <= desk.seed.now.date():
        agreed = date(year + 3, 6, 1)
    case = desk.deal("window", start=agreed)
    application, customer = desk.applied(case)["application_id"], desk.member["customer_id"]
    nine = datetime(agreed.year, agreed.month, agreed.day, 1, tzinfo=UTC)  # 9:00 in Taipei
    before = desk.business()
    refusals = []

    def decide(send, body):
        """The company tries other dates on the signed application before the agreed one."""
        for other in (desk.seed.now, nine - DAY, nine - 2 * HOUR, nine + DAY):
            refusals.append(send({**body, "intended_effective_at": iso(other)}, (409,)).body["code"])
        assert desk.business()[:3] == before[:3]  # No contract, service or right.
        if not moved:
            return send({**body, "intended_effective_at": iso(nine)}, (200,))
        later = iso(nine + 10 * DAY)
        document = {"application_id": application, "customer_signature_id": body["customer_signature_id"],
                    "package_version_id": body["package_version_id"], "intended_effective_at": wire_time(nine + 10 * DAY),
                    "payment_condition_version": body["payment_condition_version"], "purpose": "later_start", "granted": True}
        consent = desk.seed.asset("synthetic later start consent", customer_id=customer,
                                  content=json.dumps(document, sort_keys=True, separators=(",", ":")))
        return send({**body, "intended_effective_at": later, "service_capacity": "later_start",
                     "start_consent_evidence_id": consent.asset_id}, (200,))

    contract_id = desk.finish(application, stop_after="accepted", decide=decide)["contract_id"]
    assert refusals == ["agreed_start_mismatch"] * 4
    [service] = desk.contract(contract_id)["services"]
    begins, ends = (datetime.fromisoformat(service[name].replace("Z", "+00:00"))
                    for name in ("service_period_start", "service_period_end"))
    assert begins == nine + (10 * DAY if moved else 0 * DAY) and (ends - begins).days == 366
    assert desk.contract(desk.member["contract_id"])["state"] == "effective"


def test_a_window_that_is_not_one_charge_opens_nothing(tmp_path):
    desk = DealDesk(tmp_path / "quotes.sqlite3", billing_interval="month")
    with desk.client:
        case = desk.deal("monthly")  # Twelve months, charged monthly. One contract service would bill a single month.
        refused(desk.apply(case), 409, "quoted_period_unsupported")
        assert desk.view(case, OPS)["quote"]["contract_impact"] == "no_application" and not desk.subscriptions.records


@pytest.mark.parametrize("interval,start,end,same", [
    ("year", (2027, 6, 1), (2028, 6, 1), True), ("year", (2028, 2, 29), (2029, 2, 28), True),
    ("month", (2027, 1, 31), (2027, 2, 28), True), ("month", (2027, 1, 30), (2027, 2, 27), False),
    ("month", (2027, 1, 1), (2028, 1, 1), False), ("year", (2027, 1, 1), (2027, 7, 1), False),
    ("one_time", (2027, 1, 1), (2027, 7, 1), True),
])
def test_one_charge_covers_exactly_one_billing_period(interval, start, end, same):
    terms = SimpleNamespace(billing_interval=interval, service_start=date(*start), service_end=date(*end))
    assert one_charge(terms) is same


def test_the_link_survives_a_restart(desk, tmp_path):
    from modules.subscriptions.checkpoint import Checkpoint, _encode, _restore
    case = desk.deal("restart")
    application = desk.applied(case)["application_id"]
    snapshot = desk.stored(case).snapshot
    key = (snapshot.tenant_id, snapshot.customer_id, snapshot.opportunity_id, snapshot.quote_id, snapshot.digest)
    reader = Subscriptions(desk.world, desk.runtime, desk.subscriptions.legendflow)
    _restore(reader, _encode(desk.subscriptions), desk.world.tenant_id)
    assert reader.records == desk.subscriptions.records and reader.application_for(*key) == application
    for index, other in enumerate(key):
        assert reader.application_for(*(str(uuid4()) if i == index else value for i, value in enumerate(key))) is None
    assert Checkpoint(str(tmp_path / "subscriptions.sqlite3"), desk.world.tenant_id, reader).snapshot(reader).records == reader.records
    desk.drop(application)
