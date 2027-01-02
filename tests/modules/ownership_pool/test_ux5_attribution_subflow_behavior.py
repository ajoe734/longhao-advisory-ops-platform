"""UC-12-A to F through the mounted HTTP routes: normal, refused and recovered.

Every case runs on the composed application with synthetic providers. M02 contract events go
through the M11 consumer. Clocks, offers, assignees and the restriction flag are the module
ports; nothing writes a module store directly, and stores are only read.

Pool days, commission rates and maturity days are the existing synthetic values, not approved
policy. Cases already covered elsewhere and product gaps are listed, with a runnable
reproduction of every gap, in ux5-attribution-subflow-behavior.md.
"""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, iso, onboard_customer, seed_business_configuration, seed_configuration
from longhao_platform.synthetic_world import existing_world
from modules.crm.synthetic_sources import OFFERS, WINDOWS, synthetic_id
from modules.customer_identity_application.ports import VerifiedIdentity
from qa.test_ux_v4_finance import approve_and_send, confirmed_callback, earned_refund_window, refund_body, send_callback
from tests.modules.crm.termination import termination_request
from tests.modules.ownership_pool.conftest import contract_effective_envelope

SALES = ("sales", "sales-2")
SUPERVISOR, CHECKER = "sales-supervisor", "sales-supervisor-2"
S01 = "/crm/sources/S01"
POLICIES = "/ownership/company-pool-policies"
POOL = "/ownership/company-pool"
CHANGED, DECIDED = "crm.opportunity_changed", "crm.conversion_decided"
ASSIGNED, ENTERED = "ownership.assignment_changed", "ownership.pool_entered"


class PaymentHeld(Exception):
    """The provider has not reported the payment yet."""


class Desk(Seeder):
    """The existing HTTP seeder, plus checks of what one command wrote."""

    @property
    def m10(self):
        return self.service("M10", "service")

    @property
    def m11(self):
        return self.service("M11", "service")

    def state(self, module):
        return self.world.modules[module].repository.snapshot()

    def books(self):
        """Everything M10, M11 and M12 keep, except the audit of the attempt itself."""
        kept = {}
        for module in ("M10", "M11", "M12"):
            state = dict(vars(self.state(module)))
            del state["audit_events"]
            # A receipt of a refused decision holds an exception, which only equals itself.
            state["idempotency"] = {key: (row.request_sha256, row.response_status, row.response_value)
                                    for key, row in state["idempotency"].items()}
            kept[module] = state
        return kept

    def read(self, actor, path):
        return self.call(actor, "GET", path).body

    def send(self, actor, path, body, etag=None, key=None):
        headers = {"Authorization": PERSONAS_BY_KEY[actor].authorization, "Idempotency-Key": key or str(uuid4())}
        return self.client.post(f"/api/v1{path}", json=body, headers={**headers, **({"If-Match": etag} if etag else {})})

    def done(self, module, actor, path, body, etag=None, *, events=()):
        """One command keeps one receipt and exactly these events. Its original key only replays."""
        before = self.state(module)
        key = str(uuid4())
        first = self.send(actor, path, body, etag, key)
        assert first.status_code in (200, 201, 202), first.text
        assert first.headers["Idempotency-Replayed"] == "false"
        after = self.state(module)
        assert after.idempotency.keys() - before.idempotency.keys() == {
            row for row in after.idempotency if row[-1] == key}
        assert len(after.idempotency) == len(before.idempotency) + 1
        added = [after.outbox[row].event_type for row in after.outbox.keys() - before.outbox.keys()]
        assert Counter(added) == Counter(events)
        kept = self.books()
        again = self.send(actor, path, body, etag, key)
        assert (again.status_code, again.json()) == (first.status_code, first.json())
        assert again.headers["Idempotency-Replayed"] == "true"
        assert self.books() == kept
        return synthetic_seed.Result(first.status_code, first.json(), first.headers.get("ETag", ""))

    def refused(self, actor, path, body, etag, status, code):
        """A refusal leaves no business record, receipt or event behind."""
        kept = self.books()
        response = self.send(actor, path, body, etag)
        problem = response.json()
        assert (response.status_code, problem.get("code")) == (status, code), response.text
        assert self.books() == kept
        return problem

    # ------------------------------------------------------------ people and policy
    def customer(self, member="member-a", name="合成客戶甲"):
        proof = self.asset(f"{member} legendflow identity proof")
        self.service("M01", "identity_provider").register(proof.asset_id, VerifiedIdentity(
            "legendflow", f"synthetic:{member}", "https://legendflow.example.invalid", "longhao-ops",
            self.now, self.now + timedelta(days=30), "aal2", name, f"{member}@example.invalid", None))
        customer = self.call("cms-operator", "POST", "/customers", {
            "external_system": "legendflow", "verified_identity_proof_ref": proof.asset_id, "display_name": name}).body["id"]
        self.world.link_customer(self.actor(member), customer)
        return customer

    def policy(self, *, approved=True):
        draft = self.call(SUPERVISOR, "POST", POLICIES, {"lapse_days": 7, "departure_immediate": True})
        if approved:
            self.call(CHECKER, "POST", f"{POLICIES}/{draft.body['id']}/approval", {"decision": "approve"}, etag=draft.etag)
        return draft

    # ------------------------------------------------------------ source cases (M10)
    def lead(self, customer):
        """Point the first synthetic lead at a real M01 customer."""
        records = self.m10.source_inputs.signal_records
        signal = next(iter(records.values()))
        records[signal.id] = replace(signal, customer_id=customer)

    def leads(self, count, at, **fields):
        records = self.m10.source_inputs.signal_records
        base = next(iter(records.values()))
        for _ in range(count):
            identifier = synthetic_id(f"uc12/{uuid4()}")
            records[identifier] = replace(base, id=identifier, occurred_at=at,
                                          customer_id=synthetic_id(f"uc12/customer/{identifier}"), **fields)

    def generate(self):
        page = self.read(SUPERVISOR, S01)
        rule = next(row for row in page["rules"] if row["number"] == page["active_rule"])
        return self.call(SUPERVISOR, "POST", S01 + "/generations", {"number": rule["number"]},
                         etag=f'"{rule["revision"]}"').body["decisions"]

    def seller(self, row):
        return next(name for name in SALES if self.actor(name) == row["owner_id"])

    def cohorts(self, actor=SUPERVISOR):
        return self.read(actor, S01 + "/cohorts")["cohorts"]

    def activity(self, actor, opportunity, etag, *, outcome="proposal_requested", reply=True, kind="meeting", at=None):
        reference = uuid4()
        body = {"activity_type": kind, "occurred_at": iso(at or datetime.now(timezone.utc)), "needs_summary": "合成需求",
                "activity_evidence_asset_id": self.asset(f"notes {reference}").asset_id, "next_action": "追蹤申辦",
                "next_action_due_at": iso(self.now + timedelta(days=1)), "outcome": outcome}
        if reply:
            body["customer_response_evidence_id"] = self.asset(f"reply {reference}").asset_id
        return self.done("M10", actor, f"{opportunity}/activities", body, etag)

    def claim_body(self, actor, deal, activity, kind="new_subscription"):
        return {"application_id": deal["application_id"], "contract_id": deal["contract_service_id"],
                "finance_transaction_ref": deal["payment_id"], "sales_activity_ids": [activity], "conversion_type": kind,
                "claimed_salesperson_id": self.actor(actor), "reason_code": "synthetic_claim"}

    def ruling(self, decision, person=None):
        body = {"decision": decision, "reason_code": "synthetic_review",
                "causality_evidence_asset_id": self.asset("合成裁定證據").asset_id}
        return {**body, "approved_salesperson_id": self.actor(person)} if person else body

    # ------------------------------------------------------------ ownership (M11)
    def assign(self, customer, person, etag='"1"', **fields):
        return self.done("M11", SUPERVISOR, f"/customers/{customer}/maintenance-assignments", {
            "salesperson_id": self.actor(person), "effective_from": iso(self.m11._clock()), "reason_code": "synthetic_assignment",
            **fields}, etag, events=[ASSIGNED] * (2 if fields.get("previous_assignment_id") or self.entries(customer) else 1))

    def entries(self, customer, actor="sales"):
        return [row for row in self.read(actor, POOL)["items"] if row["customer_id"] == customer]

    def available(self, customer):
        entry, = [row for row in self.entries(customer) if row["state"] == "available"]
        return entry, f"/ownership/pool-entries/{entry['id']}/claim", f'"{entry["version"]}"'

    def pool_claim(self, actor):
        return {"salesperson_id": self.actor(actor), "first_contact_due_at": iso(self.now + timedelta(days=30)),
                "reason_code": "pool_redevelopment"}

    def history(self, customer):
        rows = self.read(SUPERVISOR, f"/customers/{customer}/ownership-history")["items"]
        return sorted(rows, key=lambda row: (row["created_at"], row["valid_from"]))

    def contract_event(self, customer, starts_at, ends_at):
        envelope = contract_effective_envelope(customer, str(uuid4()), starts_at=starts_at, ends_at=ends_at)
        envelope["tenant_id"] = self.world.tenant_id
        assert self.world.modules["M11"].consumer.consume(envelope).status == "applied"
        self.world.relay()

    def evaluation(self, customer, at, *, dry_run, version="company_pool_lapse:1"):
        return {"as_of": iso(at), "policy_version": version, "dry_run": dry_run, "customer_ids": [customer]}

    def verdict(self, evaluation):
        """The stored reason. The HTTP response only carries the counts."""
        return self.state("M11").evaluations[self.world.tenant_id, evaluation.body["evaluation_id"]].evaluated[0]

    # ------------------------------------------------------------ finance (M12, M14)
    def terminate(self, deal):
        path = f"/contracts/{deal['contract_id']}"
        contract = self.call("contract-operator", "GET", path)
        notice = termination_request(
            self, contract.body["customer_id"], deal["contract_id"], requested_at=iso(self.now),
            effective_at=iso(datetime.now(timezone.utc)), reason_code="customer_withdrawal",
            refund_evaluation_required=True,
        )
        self.call("contract-operator", "POST", path + "/termination", notice, etag=contract.etag)

    def month_close(self, business):
        closed = synthetic_seed.close_month(self, business)
        entries = [row for row in self.read("commission-operator", "/commissions/entries")["items"]
                   if row["run_id"] == closed["commission_run_id"]]
        return closed, entries


@pytest.fixture
def desk():
    runtime = PlatformRuntime.bootstrap()
    with TestClient(create_app(runtime)) as client:
        value = Desk(client, existing_world(runtime))
        yield value
        assert not value.world.failures


@pytest.fixture
def clock(desk):
    """The M10 clock, starting on a fixed day so a batch cannot straddle two months."""
    class Clock:
        now = datetime(2030, 1, 10, tzinfo=timezone.utc)

        def advance(self, **by):
            self.now += timedelta(**by)

    value = Clock()
    desk.m10._clock = lambda: value.now
    return value


def confirmed(desk, seller, path, case):
    """A lead carries no stated need, so nothing is offered until sales records what the customer said."""
    desk.refused(seller, path, {"action": "recommend"}, case.etag, 409, "need_confirmation_required")
    return desk.done("M10", seller, path, {
        "action": "record_outcome", "outcome": "interested", "need_summary": "合成客戶希望訂閱研究", "next_step": "提出固定報價",
        "contacted_at": iso(datetime.now(timezone.utc)), "channel": "phone"}, case.etag, events=[CHANGED])


def source_deal(desk, *, hold_payment=False):
    """A recommended S01 case with two-way evidence, then the customer's own application."""
    configuration, business = seed_configuration(desk), seed_business_configuration(desk)
    customer = desk.customer()
    desk.lead(customer)
    row = next(row for row in desk.generate() if row["customer_id"] == customer)
    seller = desk.seller(row)
    opportunity = f"/crm/opportunities/{row['opportunity_id']}"
    case = confirmed(desk, seller, opportunity + "/source-case", desk.call(seller, "GET", opportunity + "/source-case"))
    case = desk.done("M10", seller, opportunity + "/source-case", {"action": "recommend"}, case.etag, events=[CHANGED])
    activity = desk.activity(seller, opportunity, case.etag)
    desk.now = datetime.now(timezone.utc)
    held = {}

    def call(persona, method, path, body=None, **options):
        if path == "/webhooks/payments":
            held["callback"] = body
            raise PaymentHeld
        result = Seeder.call(desk, persona, method, path, body, **options)
        if path == "/finance/payment-intents":
            held.update(payment_id=result.body["id"], application_id=body["application_id"])
        if path.endswith("/company-acceptance"):
            held["contract_id"] = result.body["contract_id"]
        return result

    fields = (configuration, "member-a", "合成客戶甲", "+886900000101")
    if hold_payment:
        desk.call = call
        with pytest.raises(PaymentHeld):
            onboard_customer(desk, *fields, annual_fee=OFFERS["online"].amount)
        del desk.call
        service, = desk.read("contract-operator", f"/contracts/{held['contract_id']}")["services"]
        deal = {**held, "contract_service_id": service["contract_service_id"]}
    else:
        deal = onboard_customer(desk, *fields, annual_fee=OFFERS["online"].amount)
    return {**deal, "customer_id": customer, "seller": seller, "other": SALES[1 - SALES.index(seller)],
            "opportunity": opportunity, "activity": activity, "business": business}


def claimed(desk, deal):
    body = desk.claim_body(deal["seller"], deal, deal["activity"].body["id"])
    claim = desk.done("M10", deal["seller"], deal["opportunity"] + "/conversion-claims", body, deal["activity"].etag)
    return claim, f"/crm/conversions/{claim.body['id']}/decision"


# ---------------------------------------------------------------------------- UC-12-A
def test_a_n01_one_batch_is_frozen_and_handover_changes_only_the_maintenance_owner(desk, clock):
    desk.policy()
    customer = desk.customer()
    desk.lead(customer)
    page = desk.read(SUPERVISOR, S01)
    assert len(page["preview"]) == 6 and page["decisions"] == []
    generation = (S01 + "/generations", {"number": 1})
    desk.refused("sales", *generation, '"1"', 403, "forbidden")
    run = desk.done("M10", SUPERVISOR, *generation, '"1"', events=[CHANGED] * 6 + ["crm.source_generation_recorded"])
    rows = run.body["decisions"]
    assert Counter(desk.seller(row) for row in rows) == {"sales": 3, "sales-2": 3}
    assert {(row["rule_number"], row["assigned_at"]) for row in rows} == {(1, "2030-01-10T00:00:00.000000Z")}
    batch, = desk.cohorts()
    assert (batch["assigned"], batch["denominator"], batch["successes"]) == (6, 0, 0)

    row = next(row for row in rows if row["customer_id"] == customer)
    seller = desk.seller(row)
    other = SALES[1 - SALES.index(seller)]
    path = f"/crm/opportunities/{row['opportunity_id']}/source-case"
    original = desk.call(seller, "GET", path)
    desk.refused(other, path, {"action": "recommend"}, original.etag, 403, "opportunity_not_owned")

    first = desk.assign(customer, seller)
    body = {"salesperson_id": desk.actor(other), "effective_from": iso(datetime.now(timezone.utc)), "reason_code": "handover"}
    assignments = f"/customers/{customer}/maintenance-assignments"
    desk.refused(seller, assignments, body, first.etag, 403, "forbidden")
    second = desk.assign(customer, other, first.etag, previous_assignment_id=first.body["id"],
                         handoff_evidence_asset_id=desk.asset("合成交接").asset_id)
    released, active = desk.history(customer)
    assert (released["id"], released["salesperson_id"], released["state"], released["valid_until"]) == (
        first.body["id"], desk.actor(seller), "superseded", second.body["valid_from"])
    assert (active["id"], active["state"], active["salesperson_id"]) == (second.body["id"], "active", desk.actor(other))

    case = desk.read(seller, path)
    assert case["opportunity"]["owner_id"] == row["owner_id"] and case["assigned_at"] == row["assigned_at"]
    assert case["maintenance_owner_id"] is None  # Fixed when the batch was dispatched.
    assert desk.cohorts() == [batch]
    assert not desk.state("M10").conversions and not desk.state("M12").entries


def test_a_e01_a_departed_owner_is_replaced_by_a_proxy_and_history_stays(desk, clock):
    desk.policy()
    customer = desk.customer()
    desk.lead(customer)
    row = next(row for row in desk.generate() if row["customer_id"] == customer)
    leaver, batch = desk.seller(row), desk.cohorts()
    proxy = SALES[1 - SALES.index(leaver)]
    first = desk.assign(customer, leaver)
    departure = {"employee_id": desk.actor(leaver), "effective_at": iso(datetime.now(timezone.utc)),
                 "hr_evidence_asset_id": desk.asset("合成離職證明").asset_id, "reason_code": "resignation"}
    desk.refused(SUPERVISOR, "/ownership/departures", departure, None, 403, "forbidden")
    receipt = desk.done("M11", "hr-operator", "/ownership/departures", departure,
                        events=[ASSIGNED, ASSIGNED, ENTERED, "ownership.employee_departed"])
    assert (receipt.body["assignments_closed"], receipt.body["pool_entries_created"]) == (1, 1)

    entry, path, etag = desk.available(customer)
    assert entry["entry_reason"] == "employee_departure"
    desk.refused(leaver, path, desk.pool_claim(leaver), etag, 403, "actor_departed")
    desk.refused(SUPERVISOR, f"/customers/{customer}/maintenance-assignments", {
        "salesperson_id": desk.actor(leaver), "effective_from": iso(datetime.now(timezone.utc)), "reason_code": "return",
    }, etag, 422, "salesperson_departed")
    taken = desk.done("M11", proxy, path, desk.pool_claim(proxy), etag, events=[ASSIGNED])
    assert taken.body["commission_entitlement_granted"] is False

    before, now = desk.history(customer)
    assert (before["id"], before["state"], before["salesperson_id"], before["valid_until"]) == (
        first.body["id"], "departure", desk.actor(leaver), departure["effective_at"])
    assert (now["state"], now["salesperson_id"]) == ("active", desk.actor(proxy))
    case = desk.read(SUPERVISOR, f"/crm/opportunities/{row['opportunity_id']}/source-case")
    assert (case["opportunity"]["owner_id"], case["assigned_at"]) == (row["owner_id"], row["assigned_at"])
    assert desk.cohorts() == batch


def test_a_e02_an_unassigned_batch_waits_and_is_assigned_once_later(desk, clock, monkeypatch):
    generation = (S01 + "/generations", {"number": 1}, '"1"')
    waiting = [row["signal_id"] for row in desk.read(SUPERVISOR, S01)["preview"]]
    with monkeypatch.context() as patch:
        patch.setattr(desk.m10.source_inputs, "assignees", lambda tenant, at: ())
        desk.refused(SUPERVISOR, *generation, 409, "no_assignee")
        page = desk.read(SUPERVISOR, S01)
        assert [row["signal_id"] for row in page["preview"]] == waiting and page["decisions"] == []
        assert desk.cohorts() == []
    clock.advance(hours=3)
    run = desk.done("M10", SUPERVISOR, *generation, events=[CHANGED] * 6 + ["crm.source_generation_recorded"])
    assert [row["signal_id"] for row in run.body["decisions"]] == waiting
    assert {row["reason"] for row in run.body["decisions"]} == {"assigned"}
    assert desk.generate() == [] and len(desk.state("M10").opportunities) == 6


# ---------------------------------------------------------------------------- UC-12-B
def test_b_n01_every_contact_result_stays_in_the_original_batch(desk, clock):
    rows = desk.generate()
    seller = "sales"
    mine = [row for row in rows if desk.seller(row) == seller]
    paths = [f"/crm/opportunities/{row['opportunity_id']}" for row in mine]
    cases = [desk.call(seller, "GET", path + "/source-case") for path in paths]
    result = {"action": "record_outcome", "outcome": "interested", "next_step": "確認服務差距"}
    desk.refused("sales-2", paths[0] + "/source-case", result, cases[0].etag, 403, "opportunity_not_owned")
    desk.refused(SUPERVISOR, paths[0] + "/source-case", result, cases[0].etag, 403, "forbidden")

    reached = desk.activity(seller, paths[0], cases[0].etag, outcome="needs_identified", at=clock.now)
    assert reached.body["qualifies_for_attribution"] is True
    desk.refused(seller, paths[0] + "/source-case", result, cases[0].etag, 412, "stale_version")
    wanted = desk.done("M10", seller, paths[0] + "/source-case", {"action": "recommend"}, reached.etag, events=[CHANGED])
    assert wanted.body["opportunity"]["state"] == "proposal"
    later = {"action": "record_outcome", "outcome": "deferred", "next_step": "客戶約定年後再談"}
    desk.refused(seller, paths[1] + "/source-case", later, cases[1].etag, 422, "validation_failed")  # No agreed date.
    agreed = iso(clock.now + timedelta(days=30))
    deferred = desk.done("M10", seller, paths[1] + "/source-case", {**later, "next_step_due_at": agreed}, cases[1].etag,
                         events=[CHANGED])
    assert (deferred.body["outcome"], deferred.body["opportunity"]["state"]) == ("deferred", "open")
    declined = desk.done("M10", seller, paths[2] + "/source-case", {
        "action": "close_failed", "outcome": "declined"}, cases[2].etag, events=[CHANGED])
    assert (declined.body["opportunity"]["state"], declined.body["allowed_actions"]) == ("lost", [])
    desk.refused(seller, paths[2] + "/source-case", result, declined.etag, 409, "opportunity_terminal")

    # Only the recorded follow-up and the agreed date are work. Nobody gets a reminder for the untouched cases.
    work = {row["opportunity_id"]: row for row in desk.read(SUPERVISOR, "/crm/worklists")["items"]}
    assert {key: row["action_type"] for key, row in work.items()} == {
        mine[0]["opportunity_id"]: "追蹤申辦", mine[1]["opportunity_id"]: "客戶約定年後再談"}
    due = datetime.fromisoformat(work[mine[1]["opportunity_id"]]["due_at"])
    assert due == datetime.fromisoformat(agreed) and work[mine[1]["opportunity_id"]]["owner_id"] == desk.actor(seller)
    clock.advance(days=8)
    batch, = desk.cohorts()
    assert (batch["assigned"], batch["denominator"], batch["valid_demand"], batch["successes"]) == (6, 6, 1, 0)
    outcomes = Counter(row["outcome"] for row in desk.read(SUPERVISOR, S01)["decisions"])
    assert outcomes == {"assigned": 4, "deferred": 1, "declined": 1}


def test_b_e01_a_customer_stop_is_lifted_only_by_the_customers_own_consent(desk):
    customer = desk.customer()
    desk.lead(customer)
    row = next(row for row in desk.generate() if row["customer_id"] == customer)
    seller, path = desk.seller(row), f"/crm/opportunities/{row['opportunity_id']}"
    proof = desk.asset("合成聯絡意願", customer_id=customer)

    def consent(actor, granted, expect=(200, 201)):
        current = desk.call("cms-operator", "GET", f"/customers/{customer}")
        return desk.call(actor, "POST", f"/customers/{customer}/consents", {
            "purpose": "marketing", "document_version": f"synthetic-{granted}", "document_sha256": proof.sha256,
            "evidence_asset_id": proof.asset_id, "granted": granted}, etag=current.etag, expect=expect)

    consent("member-a", False)
    stopped = desk.call(seller, "GET", path + "/source-case")
    assert (stopped.body["outreach_exclusion"], stopped.body["allowed_actions"]) == ("outreach_suppressed", ["close_failed", "request_correction"])
    call = {"owner_id": desk.actor(seller), "action_type": "call", "due_at": iso(desk.now), "reason_code": "promotion"}
    desk.refused(seller, path + "/source-case", {"action": "recommend"}, stopped.etag, 409, "outreach_suppressed")
    desk.refused(seller, path + "/next-actions", call, stopped.etag, 409, "outreach_suppressed")
    service = desk.done("M10", seller, path + "/next-actions", {
        **call, "action_type": "resolve_issue", "reason_code": "fulfilment_notice"}, stopped.etag)
    assert service.body["action_type"] == "resolve_issue"

    original, = desk.state("M10").suppressions.values()
    consent("member-a", True)
    lifted, = desk.state("M10").suppressions.values()
    assert (lifted.id, lifted.reason_ref, lifted.valid_from) == (original.id, original.reason_ref, original.valid_from)
    assert original.valid_until is None and lifted.valid_until is not None
    resumed = desk.call(seller, "GET", path + "/source-case")
    assert resumed.body["outreach_exclusion"] is None and resumed.body["assigned_at"] == row["assigned_at"]
    resumed = confirmed(desk, seller, path + "/source-case", resumed)
    desk.done("M10", seller, path + "/source-case", {"action": "recommend"}, resumed.etag, events=[CHANGED])


def test_b_e02_only_the_approved_offer_can_be_recommended(desk, clock, monkeypatch):
    row = desk.generate()[0]
    seller, path = desk.seller(row), f"/crm/opportunities/{row['opportunity_id']}/source-case"
    case = confirmed(desk, seller, path, desk.call(seller, "GET", path))
    desk.refused(seller, path, {"action": "recommend", "terms": "加送專屬投組"}, case.etag, 422, "validation_failed")
    with monkeypatch.context() as patch:
        patch.setitem(OFFERS, "online", replace(OFFERS["online"], version="offer-unapproved", terms="加送專屬投組"))
        desk.refused(seller, path, {"action": "recommend"}, case.etag, 409, "offer_unavailable")
        assert "recommend" not in desk.read(seller, path)["allowed_actions"]
    accepted = desk.done("M10", seller, path, {"action": "recommend"}, case.etag, events=[CHANGED])
    assert accepted.body["offer"] == OFFERS["online"].wire() == row["offer"]


def test_b_e03_repeated_missed_calls_never_reset_the_batch_or_count_as_contact(desk, clock):
    row = desk.generate()[0]
    seller, path = desk.seller(row), f"/crm/opportunities/{row['opportunity_id']}"
    case = desk.call(seller, "GET", path + "/source-case")
    for attempt in range(3):
        clock.advance(days=1)
        case = desk.done("M10", seller, path + "/source-case", {
            "action": "record_outcome", "outcome": "unreachable", "next_step": f"第 {attempt + 1} 次未接"}, case.etag, events=[CHANGED])
        assert (case.body["assigned_at"], case.body["mature_at"]) == (row["assigned_at"], row["mature_at"])
    missed = desk.activity(seller, path, case.etag, outcome="follow_up", reply=False, kind="completed_call", at=clock.now)
    assert missed.body["qualifies_for_attribution"] is False
    clock.advance(days=5)
    batch, = desk.cohorts()
    assert (batch["assigned"], batch["denominator"], batch["valid_demand"], batch["successes"]) == (6, 6, 0, 0)
    assert desk.read(seller, path)["state"] == "open"


# ---------------------------------------------------------------------------- UC-12-C
def test_c_n01_a_confirmed_deal_keeps_facilitator_owner_and_payee_apart(desk):
    deal = source_deal(desk)
    claim, path = claimed(desk, deal)
    approve = desk.ruling("approve", deal["seller"])
    desk.refused(deal["seller"], path, approve, claim.etag, 403, "forbidden")
    desk.refused(SUPERVISOR, path, approve, None, 428, "precondition_required")
    decided = desk.done("M10", SUPERVISOR, path, approve, claim.etag, events=[CHANGED, DECIDED])
    assert (decided.body["state"], decided.body["version"]) == ("approved", 2)
    assert decided.body["evidence_activity_ids"] == [deal["activity"].body["id"]]
    desk.refused(SUPERVISOR, path, approve, claim.etag, 412, "stale_version")

    desk.assign(deal["customer_id"], deal["other"])
    case = desk.read(SUPERVISOR, deal["opportunity"] + "/source-case")
    assert case["conversion_progress"] == {"accepted": True, "paid": True, "active": True}
    owner, = desk.history(deal["customer_id"])
    assert (case["facilitator_id"], owner["salesperson_id"], case["commission_recipient_id"]) == (
        desk.actor(deal["seller"]), desk.actor(deal["other"]), None)

    closed, entries = desk.month_close(deal["business"])
    split = entries[0]["calculation"]
    assert (split["conversion_id"], split["salesperson_id"]) == (claim.body["id"], desk.actor(deal["seller"]))
    shares = [Decimal(split[name]["amount"]) for name in ("marketing_award", "sales_award", "company_retained")]
    assert shares[1] > 0 and sum(shares) == Decimal(split["base_pool"]["amount"])
    # Calculated, approved and paid are three separate steps. Nothing has been paid here.
    assert {row["state"] for row in entries} == {"approved"}
    batch = desk.read("commission-approver", f"/commissions/payout-batches/{closed['payout_batch_id']}")
    assert batch["state"] != "paid"
    assert desk.read(SUPERVISOR, deal["opportunity"] + "/source-case")["commission_recipient_id"] == desk.actor(deal["seller"])


def test_c_e01_two_claims_are_ruled_once_and_both_stay_on_record(desk, monkeypatch):
    configuration, business = seed_configuration(desk), seed_business_configuration(desk)
    monkeypatch.setattr(synthetic_seed, "_claim_conversion", lambda *args: {})
    deal = onboard_customer(desk, configuration, "member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    opportunity = f"/crm/opportunities/{deal['opportunity_id']}"
    first = desk.done("M10", "sales", opportunity + "/conversion-claims",
                      desk.claim_body("sales", deal, deal["sales_activity_id"]), desk.call("sales", "GET", opportunity).etag)
    second = desk.done("M10", "sales-2", opportunity + "/conversion-claims",
                       desk.claim_body("sales-2", deal, deal["sales_activity_id"]), desk.call("sales", "GET", opportunity).etag)
    assert (second.body["id"], second.body["state"]) == (first.body["id"], "under_review")
    path = f"/crm/conversions/{first.body['id']}/decision"
    desk.refused(SUPERVISOR, path, desk.ruling("dispute"), first.etag, 412, "stale_version")
    disputed = desk.done("M10", SUPERVISOR, path, desk.ruling("dispute"), second.etag, events=[DECIDED])
    assert (disputed.body["state"], disputed.body["approved_salesperson_id"]) == ("disputed", None)
    assert disputed.body["allowed_actions"] == ["decide_conversion"]
    desk.refused("sales-2", path, desk.ruling("approve", "sales-2"), disputed.etag, 403, "forbidden")

    ruled = desk.done("M10", CHECKER, path, desk.ruling("approve", "sales"), disputed.etag, events=[CHANGED, DECIDED])
    assert (ruled.body["state"], ruled.body["approved_salesperson_id"]) == ("approved", desk.actor("sales"))
    desk.refused(SUPERVISOR, path, desk.ruling("approve", "sales-2"), ruled.etag, 409, "conversion_already_decided")
    conversion, = desk.state("M10").conversions.values()
    assert [claim.salesperson_id for claim in conversion.claim_history] == [desk.actor(name) for name in SALES]
    _closed, entries = desk.month_close(business)
    assert {row["calculation"]["salesperson_id"] for row in entries} == {desk.actor("sales")}


def test_c_e02_an_unknown_payment_waits_and_the_same_claim_continues(desk):
    deal = source_deal(desk, hold_payment=True)
    claim, path = claimed(desk, deal)
    approve = desk.ruling("approve", deal["seller"])
    contract = desk.read("contract-operator", f"/contracts/{deal['contract_id']}")
    case = deal["opportunity"] + "/source-case"
    assert contract["state"] == "accepted"
    assert desk.read(deal["seller"], case)["conversion_progress"] == {"accepted": True, "paid": False, "active": False}
    desk.refused(SUPERVISOR, path, approve, claim.etag, 409, "source_conversion_not_effective")
    waiting = desk.read(deal["seller"], case)["conversion"]
    assert (waiting["state"], waiting["version"]) == ("claimed", 1)

    desk.call("payment-adapter", "POST", "/webhooks/payments", deal["callback"],
              headers=desk.webhook_headers("payment-provider-01"))
    assert desk.read(deal["seller"], case)["conversion_progress"] == {"accepted": True, "paid": True, "active": True}
    decided = desk.done("M10", SUPERVISOR, path, approve, claim.etag, events=[CHANGED, DECIDED])
    assert (decided.body["id"], decided.body["finance_transaction_ref"]) == (claim.body["id"], deal["payment_id"])
    assert len(desk.state("M10").conversions) == len(desk.state("M14").payments) == len(desk.state("M02").contracts) == 1
    assert desk.read("contract-operator", f"/contracts/{deal['contract_id']}")["company_accepted_at"] == contract["company_accepted_at"]


def test_c_e03_refund_and_termination_only_add_an_adjustment(desk):
    deal = source_deal(desk)
    claim, path = claimed(desk, deal)
    decided = desk.done("M10", SUPERVISOR, path, desk.ruling("approve", deal["seller"]), claim.etag, events=[CHANGED, DECIDED])
    desk.assign(deal["customer_id"], deal["seller"])
    with earned_refund_window():
        closed, entries = desk.month_close(deal["business"])
    run = f"/commissions/runs/{closed['commission_run_id']}"
    totals, history = desk.read("commission-operator", run), desk.history(deal["customer_id"])
    later = datetime.now(timezone.utc) + timedelta(days=8)
    desk.m10._clock = lambda: later
    batch = desk.cohorts()
    assert (batch[0]["denominator"], batch[0]["successes"]) == (6, 1)

    recognition = entries[0]["calculation"]["recognition_id"]
    request = refund_body(desk, deal, 500, recognition=recognition, earned=500)
    _path, refund, _key = approve_and_send(desk, request)
    trace = f"/commissions/refunds/{refund}/trace"
    desk.call("commission-operator", "GET", trace, expect=(404,))  # Not confirmed by the provider yet.
    callback, receipt = confirmed_callback(desk, refund, 500)
    assert send_callback(desk, callback)["status"] == "accepted"
    desk.terminate(deal)

    item = next(row for row in desk.read("commission-operator", trace)["items"]
                if row["original_recipient_id"] == desk.actor(deal["seller"]))
    adjustment = {"original_entry_id": item["original_entry_id"], "refund_id": refund, "attributable_recognition_id": recognition,
                  "adjustment_amount": item["proposed_adjustment"], "reason_code": "confirmed_refund", "evidence_asset_id": receipt}
    desk.refused("sales", "/commissions/adjustments", adjustment, None, 403, "forbidden")
    wrong = {**adjustment, "adjustment_amount": {"amount": "-1", "currency": "TWD"}}
    desk.refused("commission-operator", "/commissions/adjustments", wrong, None, 422, "refund_commission_amount_mismatch")
    recorded = desk.done("M12", "commission-operator", "/commissions/adjustments", adjustment,
                         events=["commission.adjustment_recorded"])
    assert Decimal(recorded.body["amount"]["amount"]) < 0
    assert (recorded.body["original_entry_id"], recorded.body["original_recipient_id"]) == (
        item["original_entry_id"], desk.actor(deal["seller"]))

    # The original entry, run, attribution, ownership and denominator can all still be read.
    now = {row["id"]: row for row in desk.read("commission-operator", "/commissions/entries")["items"]}
    assert {row["id"]: row["calculation"] for row in entries} == {key: now[key]["calculation"] for key in now}
    assert now[item["original_entry_id"]]["state"] == "adjusted"
    assert desk.read("commission-operator", run) == totals
    case = desk.read(SUPERVISOR, deal["opportunity"] + "/source-case")
    assert (case["conversion"], case["facilitator_id"]) == ({**decided.body, "allowed_actions": []}, desk.actor(deal["seller"]))
    # Only the cash of the batch moves. Its members, denominator and results stay as they were.
    after = desk.cohorts()
    assert (Decimal(batch[0].pop("realized")["refunded"]), Decimal(after[0].pop("realized")["refunded"])) == (0, 500)
    assert desk.history(deal["customer_id"]) == history and after == batch


# ---------------------------------------------------------------------------- UC-12-D
def test_d_n01_a_mature_batch_reports_everyone_and_not_only_the_wins(desk, clock):
    rows = desk.generate()
    lost = rows[0]
    seller, path = desk.seller(lost), f"/crm/opportunities/{lost['opportunity_id']}/source-case"
    desk.done("M10", seller, path, {"action": "close_failed", "outcome": "declined"}, desk.call(seller, "GET", path).etag, events=[CHANGED])
    early, = desk.cohorts()
    assert (early["denominator"], early["immature"], early["success_rate"]) == (0, 6, None)
    clock.advance(days=8)
    batch, = desk.cohorts()
    assert (batch["assigned"], batch["denominator"], batch["successes"], batch["success_rate"]) == (6, 6, 0, 0)
    assert sum(row["denominator"] for row in batch["salespeople"]) == 6
    assert set(batch["opportunity_ids"]) == {row["opportunity_id"] for row in rows}
    shared, = desk.cohorts("marketing")
    assert shared["denominator"] == 6 and shared["salespeople"] == shared["opportunity_ids"] == []
    for actor in ("sales", "service-agent", "member-a"):
        desk.call(actor, "GET", S01 + "/cohorts", expect=(403,))


def test_d_e03_a_small_or_different_group_is_not_ranked_until_it_has_enough(desk, clock):
    desk.leads(2, clock.now, segment="既有客戶")
    desk.generate()
    clock.advance(days=8)
    by_segment = {row["segment"]: row for row in desk.cohorts()}
    small, usual = by_segment["既有客戶"], by_segment["初次接觸"]
    assert (small["denominator"], small["success_rate"], small["data_completeness"]) == (2, None, "insufficient_sample")
    assert (usual["denominator"], usual["success_rate"], usual["data_completeness"]) == (6, 0, "sufficient")
    assert all(row["success_rate"] is None for row in small["salespeople"])
    desk.leads(4, clock.now, segment="既有客戶")
    added = desk.generate()  # The group keeps being served and observed.
    assert [row["reason"] for row in added] == ["assigned"] * 4
    clock.advance(days=8)
    grown = next(row for row in desk.cohorts() if row["segment"] == "既有客戶")
    assert (grown["denominator"], grown["success_rate"], grown["data_completeness"]) == (6, 0, "sufficient")
    assert all(row["success_rate"] == 0 for row in grown["salespeople"])


# ---------------------------------------------------------------------------- UC-12-E
def rule(desk, clock, number, etag, *, signals=1, after=timedelta(hours=1)):
    return desk.done("M10", SUPERVISOR, S01 + "/rules", {
        "action": "draft", "number": number, "effective_from": iso(clock.now + after),
        "settings": {"maturity_days": 7, "minimum_sample": 3, "minimum_signals": signals, **WINDOWS},
    }, etag, events=["crm.source_rule_changed"])


def rule_step(desk, actor, action, number, etag, **fields):
    return desk.done("M10", actor, S01 + "/rules", {"action": action, "number": number, **fields}, etag,
                     events=["crm.source_rule_changed"])


def submit(desk, simulated):
    """The maker checks every candidate of the trial by hand, then sends the version to review."""
    sample = [{"signal_id": row["signal_id"], "finding": "valid"} for row in simulated.body["simulation"]["candidates"]]
    number = simulated.body["number"]
    desk.refused(CHECKER, S01 + "/rules", {"action": "approve", "number": number}, simulated.etag, 409, "sample_review_required")
    return rule_step(desk, SUPERVISOR, "submit", number, simulated.etag, note="合成逐筆人工核對", sample=sample)


def enact(desk, clock, number, etag, **fields):
    desk.leads(1, clock.now)  # A simulation needs candidate evidence.
    draft = rule(desk, clock, number, etag, **fields)
    simulated = rule_step(desk, SUPERVISOR, "simulate", number, draft.etag)
    submitted = submit(desk, simulated)
    desk.refused(SUPERVISOR, S01 + "/rules", {"action": "approve", "number": number}, submitted.etag, 403, "maker_checker_violation")
    approved = rule_step(desk, CHECKER, "approve", number, submitted.etag)
    clock.advance(hours=2)
    return approved


def test_e_e01_versions_are_compared_only_when_nothing_else_changed(desk, clock, monkeypatch):
    desk.generate()
    approved = enact(desk, clock, 2, '"1"')
    desk.generate()  # The simulated lead still belongs to version 1.
    with monkeypatch.context() as patch:
        patch.setitem(OFFERS, "online", replace(OFFERS["online"], version="offer-next", amount="9000.00"))
        desk.leads(6, clock.now, campaign="新活動")
        desk.generate()
    clock.advance(days=8)
    report = desk.read(SUPERVISOR, S01 + "/cohorts")
    mixed, = [row for row in report["cohorts"] if row["campaign"] == "新活動"]
    assert (mixed["rule_number"], mixed["offer"], mixed["denominator"]) == (2, "online@offer-next", 6)
    assert report["comparisons"] == []

    desk.leads(6, clock.now)  # Same offer, campaign and segment, in the same month.
    desk.generate()
    clock.advance(days=8)
    comparison, = desk.read(SUPERVISOR, S01 + "/cohorts")["comparisons"]
    assert (comparison["baseline_number"], comparison["current_number"]) == (1, 2)
    assert (comparison["campaign"], comparison["review_required"]) == ("合成來源批次", False)
    assert desk.read("marketing", S01 + "/cohorts")["comparisons"] == []
    assert approved.body["checker_id"] != approved.body["maker_id"]


def test_e_e02_a_returned_draft_never_replaces_the_rule_in_force(desk, clock):
    in_force = desk.read(SUPERVISOR, S01)["rules"][0]
    desk.refused("sales", S01 + "/rules", {"action": "simulate", "number": 2}, '"1"', 403, "forbidden")
    draft = rule(desk, clock, 2, '"1"', signals=2)
    simulated = rule_step(desk, SUPERVISOR, "simulate", 2, draft.etag)
    assert simulated.body["simulation"]["baseline"] == [{"reason": "eligible", "count": 6}]
    assert simulated.body["simulation"]["draft"] == [{"reason": "threshold_not_met", "count": 6}]
    submitted = submit(desk, simulated)
    turned_down = {"action": "return", "number": 2, "reason": "合成退回：門檻過高"}
    desk.refused(SUPERVISOR, S01 + "/rules", turned_down, submitted.etag, 403, "maker_checker_violation")
    returned = rule_step(desk, CHECKER, "return", 2, submitted.etag, reason=turned_down["reason"])
    assert returned.body["return_reason"] == turned_down["reason"]
    desk.refused(CHECKER, S01 + "/rules", {"action": "approve", "number": 2}, returned.etag, 409, "rule_frozen")

    corrected = rule(desk, clock, 3, returned.etag, after=timedelta(hours=2))
    again = rule_step(desk, SUPERVISOR, "simulate", 3, corrected.etag)
    assert again.body["simulation"]["draft"] == [{"reason": "eligible", "count": 6}]
    page = desk.read(SUPERVISOR, S01)
    assert page["active_rule"] == 1 and page["rules"][0] == in_force
    # The page also names each version's first batch. A returned version never has one.
    assert page["rules"][1] == {**returned.body, "first_batch_at": None}
    assert returned.body["simulation"] == simulated.body["simulation"]
    assert {row["rule_number"] for row in desk.generate()} == {1}


def test_e_e03_a_rollback_is_a_new_version_and_dispatched_cases_stay(desk, clock):
    desk.generate()
    wrong = enact(desk, clock, 2, '"1"', signals=0)
    desk.leads(3, clock.now, signals=0)  # Version 1 would have excluded these.
    misrouted = [row for row in desk.generate() if row["rule_number"] == 2]
    assert [row["reason"] for row in misrouted] == ["assigned"] * 3
    dispatched = desk.read(SUPERVISOR, S01)["decisions"]

    restored = enact(desk, clock, 3, wrong.etag, signals=1)
    desk.refused(SUPERVISOR, S01 + "/generations", {"number": 2}, wrong.etag, 409, "active_rule_changed")
    desk.leads(3, clock.now, signals=0)
    later = [row for row in desk.generate() if row["rule_number"] == 3]
    assert [row["reason"] for row in later] == ["threshold_not_met"] * 3
    assert restored.body["settings"] == desk.read(SUPERVISOR, S01)["rules"][0]["settings"]

    kept = {row["signal_id"]: row for row in desk.read(SUPERVISOR, S01)["decisions"]}
    assert all(kept[row["signal_id"]] == row for row in dispatched)
    one = misrouted[0]
    seller, path = desk.seller(one), f"/crm/opportunities/{one['opportunity_id']}/source-case"
    handled = desk.done("M10", seller, path, {"action": "close_failed", "outcome": "unsuitable"},
                        desk.call(seller, "GET", path).etag, events=[CHANGED])
    assert (handled.body["rule_number"], handled.body["assigned_at"]) == (2, one["assigned_at"])
    clock.advance(days=8)
    assert next(row for row in desk.cohorts() if row["rule_number"] == 2)["denominator"] == 4


# ---------------------------------------------------------------------------- UC-12-F
def test_f_n01_a_returned_customer_is_redeveloped_and_only_the_new_deal_is_credited(desk):
    configuration, business = seed_configuration(desk), seed_business_configuration(desk)
    first = onboard_customer(desk, configuration, "member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    customer = first["customer_id"]
    # A self-service customer belongs to the company from the first effective contract.
    baseline, = desk.entries(customer)
    assert (baseline["entry_reason"], baseline["state"]) == ("unassigned_web", "available")
    desk.assign(customer, "sales")
    desk.done("M11", "hr-operator", "/ownership/departures", {
        "employee_id": desk.actor("sales"), "effective_at": iso(datetime.now(timezone.utc)), "reason_code": "resignation",
        "hr_evidence_asset_id": desk.asset("合成離職證明").asset_id,
    }, events=[ASSIGNED, ASSIGNED, ENTERED, "ownership.employee_departed"])
    entry, path, etag = desk.available(customer)
    desk.refused("marketing", path, desk.pool_claim("marketing"), etag, 403, "forbidden")
    taken = desk.done("M11", "sales-2", path, desk.pool_claim("sales-2"), etag, events=[ASSIGNED])
    assert (taken.body["source_pool_entry_id"], taken.body["commission_entitlement_granted"]) == (entry["id"], False)

    opened = desk.done("M10", "sales-2", "/crm/opportunities", {
        "customer_id": customer, "type": "reactivation", "service_code": synthetic_seed.SERVICE_CODE, "reason_code": "pool_redevelopment",
        "owner_id": desk.actor("sales-2"), "due_at": iso(desk.now + timedelta(days=5))}, events=[CHANGED])
    opportunity = f"/crm/opportunities/{opened.body['id']}"
    met = desk.activity("sales-2", opportunity, opened.etag)
    assert met.body["qualifies_for_attribution"] is True
    desk.now = datetime.now(timezone.utc)
    second = onboard_customer(desk, configuration, "member-a", "合成客戶甲", "+886900000101")
    assert second["customer_id"] == customer and second["contract_id"] != first["contract_id"]
    claim = desk.done("M10", "sales-2", opportunity + "/conversion-claims",
                      desk.claim_body("sales-2", second, met.body["id"], "reactivation"), met.etag)
    desk.done("M10", SUPERVISOR, f"/crm/conversions/{claim.body['id']}/decision",
              desk.ruling("approve", "sales-2"), claim.etag, events=[CHANGED, DECIDED])

    _closed, entries = desk.month_close(business)
    payees = {(row["calculation"]["contract_id"], row["calculation"]["salesperson_id"]) for row in entries}
    assert payees == {(first["contract_id"], desk.actor("sales")), (second["contract_id"], desk.actor("sales-2"))}
    assert [(row["state"], row["salesperson_id"]) for row in desk.history(customer)] == [
        ("departure", desk.actor("sales")), ("active", desk.actor("sales-2"))]


def test_f_e01_an_active_annual_contract_blocks_reclaim_until_every_service_ended(desk):
    configuration = seed_configuration(desk)
    desk.policy()
    annual = onboard_customer(desk, configuration, "member-a", "合成客戶甲", "+886900000101")
    customer, now = annual["customer_id"], datetime.now(timezone.utc)
    monthly = now - timedelta(days=40), now - timedelta(days=10)
    desk.contract_event(customer, *monthly)
    desk.assign(customer, "sales")
    owner, entries = desk.history(customer), desk.entries(customer)
    evaluations = "/ownership/pool-evaluations"
    at = datetime.now(timezone.utc)
    desk.refused("sales", evaluations, desk.evaluation(customer, at, dry_run=True), None, 403, "forbidden")
    for dry_run in (True, False):
        result = desk.done("M11", "ownership-service", evaluations, desk.evaluation(customer, at, dry_run=dry_run))
        assert (result.body["evaluated_count"], result.body["eligible_count"]) == (1, 0)
        assert desk.verdict(result) == {"customer_id": customer, "outcome": "ineligible", "all_paid_services_lapsed": False,
                                        "reason": "active_paid_service_present"}
    assert desk.history(customer) == owner and desk.entries(customer) == entries

    desk.terminate(annual)
    later = datetime.now(timezone.utc) + timedelta(days=8)
    desk.m11._clock = lambda: later
    result = desk.done("M11", "ownership-service", evaluations, desk.evaluation(customer, later, dry_run=False),
                       events=[ASSIGNED, ASSIGNED, ENTERED])
    assert result.body["eligible_count"] == 1
    entry, _path, _etag = desk.available(customer)
    windows = {window.contract_id: window for window in desk.state("M11").contracts.values()}
    ended = windows.pop(annual["contract_id"])
    kept, = windows.values()
    assert (kept.service_starts_at, kept.service_ends_at) == monthly and ended.service_ends_at > later
    assert entry["entry_reason"] == "paid_service_lapse"
    assert datetime.fromisoformat(entry["paid_service_lapse_started_at"]) == ended.terminated_at
    released, = desk.history(customer)
    assert (released["id"], released["salesperson_id"], released["state"]) == (owner[0]["id"], desk.actor("sales"), "released")


def test_f_e02_an_unapproved_policy_only_simulates(desk):
    draft = desk.policy(approved=False)
    customer, now = desk.customer(), datetime.now(timezone.utc)
    desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
    desk.assign(customer, "sales")
    owner, entries, at = desk.history(customer), desk.entries(customer), datetime.now(timezone.utc)
    evaluations = "/ownership/pool-evaluations"
    simulated = desk.done("M11", "ownership-service", evaluations, desk.evaluation(customer, at, dry_run=True))
    assert (simulated.body["rule_status"], simulated.body["eligible_count"]) == ("proposed", 1)
    assert desk.verdict(simulated)["outcome"] == "eligible"
    live = desk.evaluation(customer, at, dry_run=False)
    desk.refused("ownership-service", evaluations, live, None, 422, "policy_not_approved")
    assert desk.history(customer) == owner and desk.entries(customer) == entries

    approval = f"{POLICIES}/{draft.body['id']}/approval", {"decision": "approve"}, draft.etag
    desk.refused("sales", *approval, 403, "forbidden")
    desk.refused(SUPERVISOR, *approval, 403, "approval_requires_separate_actor")
    approved = desk.done("M11", CHECKER, *approval)
    # Approval cannot authorize a sweep at the earlier preview time.
    desk.refused("ownership-service", evaluations, live, None, 422, "policy_not_approved")
    assert desk.history(customer) == owner and desk.entries(customer) == entries
    current = {**live, "as_of": approved.body["approved_at"]}
    done = desk.done("M11", "ownership-service", evaluations, current, events=[ASSIGNED, ASSIGNED, ENTERED])
    assert (done.body["rule_status"], done.body["eligible_count"]) == ("approved", 1)
    assert desk.available(customer)[0]["entry_reason"] == "paid_service_lapse"


def test_f_e03_a_restricted_customer_is_neutral_and_never_reopened_by_itself(desk):
    desk.policy()
    customer, now = desk.customer(), datetime.now(timezone.utc)
    desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
    _entry, path, etag = desk.available(customer)
    restriction, tenant = desk.service("M11", "restriction"), desk.world.tenant_id
    restriction.restrict(tenant, customer)
    shown, = desk.entries(customer)
    assert (shown["state"], shown["allowed_actions"]) == ("suppressed", [])
    problem = desk.refused("sales", path, desk.pool_claim("sales"), etag, 409, "pool_entry_not_available")
    assert not any(word in str((shown, problem)).lower() for word in ("aml", "complaint", "refund"))
    checked = desk.done("M11", "ownership-service", "/ownership/pool-evaluations",
                        desk.evaluation(customer, datetime.now(timezone.utc), dry_run=False))
    assert (checked.body["eligible_count"], checked.body["blocked_count"]) == (0, 1)

    restriction.clear(tenant, customer)
    entry, path, etag = desk.available(customer)
    assert entry["allowed_actions"] == ["claim_pool_customer"] and desk.history(customer) == []
    assert not desk.state("M10").opportunities
    desk.done("M11", "sales", path, desk.pool_claim("sales"), etag, events=[ASSIGNED])


def test_f_e04_one_claim_wins_and_an_outdated_correction_is_refused(desk):
    desk.policy()
    customer, now = desk.customer(), datetime.now(timezone.utc)
    desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
    _entry, path, etag = desk.available(customer)
    barrier = Barrier(2)

    def attempt(actor):
        barrier.wait()
        return desk.send(actor, path, desk.pool_claim(actor), etag)

    with ThreadPoolExecutor(2) as pool:
        results = dict(zip(SALES, pool.map(attempt, SALES)))
    assert sorted(row.status_code for row in results.values()) == [201, 412]
    winner, loser = sorted(SALES, key=lambda actor: results[actor].status_code)
    desk.refused(loser, path, desk.pool_claim(loser), '"2"', 409, "pool_entry_not_available")
    claimed_row, = desk.history(customer)
    assert (claimed_row["salesperson_id"], claimed_row["state"]) == (desk.actor(winner), "active")

    desk.contract_event(customer, now, now + timedelta(days=365))  # A new service turns up after the claim.
    assert desk.history(customer) == [claimed_row]
    corrected = desk.assign(customer, loser, results[winner].headers["ETag"], reason_code="owner_correction",
                            previous_assignment_id=claimed_row["id"])
    stale = {"salesperson_id": desk.actor(winner), "effective_from": iso(datetime.now(timezone.utc)), "reason_code": "late",
             "previous_assignment_id": claimed_row["id"]}
    desk.refused(SUPERVISOR, f"/customers/{customer}/maintenance-assignments", stale, corrected.etag, 422, "validation_failed")
    desk.refused(SUPERVISOR, f"/ownership/assignments/{claimed_row['id']}/release", {"reason_code": "late"},
                 results[winner].headers["ETag"], 412, "stale_version")
    before, current = desk.history(customer)
    assert (before["id"], before["state"]) == (claimed_row["id"], "superseded")
    assert (current["salesperson_id"], current["reason_code"], current["state"]) == (desk.actor(loser), "owner_correction", "active")


def test_f_e05_a_claim_without_prior_influence_earns_nothing(desk):
    configuration, business = seed_configuration(desk), seed_business_configuration(desk)
    first = onboard_customer(desk, configuration, "member-a", "合成客戶甲", "+886900000101")
    customer = first["customer_id"]
    _entry, path, etag = desk.available(customer)
    desk.done("M11", "sales", path, desk.pool_claim("sales"), etag, events=[ASSIGNED])
    opened = desk.done("M10", "sales", "/crm/opportunities", {
        "customer_id": customer, "type": "renewal", "service_code": synthetic_seed.SERVICE_CODE, "reason_code": "pool_redevelopment",
        "owner_id": desk.actor("sales"), "due_at": iso(desk.now + timedelta(days=5))}, events=[CHANGED])
    opportunity = f"/crm/opportunities/{opened.body['id']}"
    missed = desk.activity("sales", opportunity, opened.etag, outcome="follow_up", reply=False, kind="completed_call")
    desk.now = datetime.now(timezone.utc)
    renewed = onboard_customer(desk, configuration, "member-a", "合成客戶甲", "+886900000101")  # The customer renews alone.
    late = desk.activity("sales", opportunity, missed.etag, at=datetime.now(timezone.utc) - timedelta(days=1))
    assert [row.body["qualifies_for_attribution"] for row in (missed, late)] == [False, False]

    body = desk.claim_body("sales", renewed, missed.body["id"], "renewal")
    body["sales_activity_ids"].append(late.body["id"])
    claim = desk.done("M10", "sales", opportunity + "/conversion-claims", body, late.etag)
    decision = f"/crm/conversions/{claim.body['id']}/decision"
    unsupported = desk.send(SUPERVISOR, decision, desk.ruling("approve", "sales"), claim.etag)
    assert (unsupported.status_code, unsupported.json()["code"]) == (422, "evidence_insufficient")
    rejected = desk.done("M10", SUPERVISOR, decision, desk.ruling("reject"), claim.etag, events=[DECIDED])
    assert (rejected.body["state"], rejected.body["approved_salesperson_id"]) == ("rejected", None)

    _closed, entries = desk.month_close(business)
    assert {row["calculation"]["contract_id"] for row in entries} == {first["contract_id"], renewed["contract_id"]}
    assert {(row["calculation"]["salesperson_id"], Decimal(row["calculation"]["sales_award"]["amount"])) for row in entries} == {(None, 0)}
    owner, = desk.history(customer)
    assert (owner["state"], owner["commission_entitlement_granted"]) == ("active", False)
