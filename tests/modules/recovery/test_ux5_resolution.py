"""UC-21-C steps 3 and 4 from the HTTP routes: plan, independent approval and verified closure.

Synthetic data and providers only. A plan records a decision. The original transaction still
changes only in its own module, so every case also counts provider submissions and results.
"""
import hmac
import json
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from secrets import token_bytes
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_seed import TAX_CODE, TAX_MAPPING_VERSION, Seeder, iso
from longhao_platform.types import utc_now
from modules.finance_control.ports import RefundProviderResult
from modules.legendflow_delivery.ports import IntegrationKey, SendOutcome
from modules.recovery.service import RECOVERY_AGGREGATE
from qa.test_ux_v4_recovery import QUEUE, auth
from test_ux5_remaining_gap_fix import (
    Case, HANDOFF, OUTSIDER, SUPERSEDED, delivery, platform, refund, signature,
)
from ux5_refund_case import Refund

UNAVAILABLE, NO_PLAN = "RECOVERY_ACTION_UNAVAILABLE", "RECOVERY_PLAN_UNAVAILABLE"
ATTACH = {"action": "propose_plan", "plan": "attach_receipt"}
MANUAL = {"action": "propose_plan", "plan": "manual_resolution"}
APPROVE = {"action": "approve_plan"}
CLOSE = {"action": "close", "root_cause": "callback_lost", "follow_up": "provider_improvement"}
CHECKER = "finance-checker"


@pytest.fixture
def case(platform, monkeypatch):
    client, world = platform
    return refund(client, world, monkeypatch)


def resolution(response):
    return response.json()["resolution"]


def provider_says(case, status):
    provider = case.world.service("M14", "refund_provider")
    provider._outcomes[f"synthetic-refund:{case.uid}"] = RefundProviderResult(status, "synthetic-original", utc_now())


def test_nothing_can_be_planned_while_the_result_is_unknown(case):
    first = case.read()
    assert "resolution" not in first.json()  # Not investigated yet.
    case.refuse(first, 409, UNAVAILABLE, **ATTACH)
    seen = case.act(first)
    assert (seen.json()["state"], resolution(seen)["plans"], resolution(seen)["allowed_actions"]) == ("unknown", [], [])
    for plan in ("attach_receipt", "replay_event", "repair_data", "manual_resolution"):
        case.refuse(seen, 409, UNAVAILABLE, action="propose_plan", plan=plan)

    # A handoff permits only manual handling. A provider result is still required to repeat anything.
    handed = case.act(seen, **HANDOFF)
    assert resolution(handed)["plans"] == ["manual_resolution"]
    case.refuse(handed, 409, NO_PLAN, action="propose_plan", plan="replay_event")
    case.refuse(handed, 409, UNAVAILABLE, who=CHECKER, **CLOSE)


@pytest.mark.parametrize("status,plans", [
    ("confirmed", ["attach_receipt", "repair_data"]),
    ("failed", ["attach_receipt", "repair_data", "replay_event"]),
])
def test_only_a_confirmed_absence_permits_a_replay(case, status, plans):
    provider_says(case, status)
    assert resolution(case.act(case.read()))["plans"] == plans


def test_plan_approval_callback_and_closure_need_two_people_and_one_effect(case):
    provider_says(case, "confirmed")
    seen = case.act(case.read())
    assert seen.json()["state"] == "unknown"  # The observation never replaces the verified callback.
    case.refuse(seen, 403, "RECOVERY_ACCESS_DENIED", who=OUTSIDER, **ATTACH)

    planned = case.act(seen, **ATTACH)
    plan = resolution(planned)["plan"]
    assert (plan["plan"], plan["approval"], plan["current"]) == ("attach_receipt", None, True)
    assert plan["evidence"] == seen.json()["last_lookup"]
    case.refuse(planned, 409, UNAVAILABLE, **APPROVE)  # The proposer.

    approved = case.act(case.read(CHECKER), CHECKER, **APPROVE)
    assert resolution(approved)["plan"]["approval"]["actor_role"] == "finance_checker"
    case.refuse(approved, 409, UNAVAILABLE, who=CHECKER, **CLOSE)  # The business result is still unknown.

    case.confirm()
    done = case.read(CHECKER)
    assert done.json()["state"] == "succeeded" and resolution(done)["allowed_actions"] == ["close"]
    case.submitted = case.effects()
    assert case.submitted[1] == 1
    case.refuse(case.read(), 409, UNAVAILABLE, **CLOSE)  # The person who looked it up and proposed the plan.
    closed = case.act(done, CHECKER, **CLOSE)
    closure = resolution(closed)["closure"]
    assert (closure["root_cause"], closure["follow_up"], closure["effects"], closure["domain_state"]) == (
        "callback_lost", "provider_improvement", 1, "accounting_adjusted")
    assert closed.json()["timeline"][-1]["follow_up"] == "provider_improvement"
    assert resolution(closed)["allowed_actions"] == []
    assert [row["action"] for row in closed.json()["timeline"]] == [
        "query_original", "propose_plan", "approve_plan", "close"]
    case.refuse(closed, 409, UNAVAILABLE, who=CHECKER, **CLOSE)


def test_a_duplicate_business_result_blocks_closure(case, monkeypatch):
    case.act(case.read())
    case.confirm()
    case.submitted = case.effects()
    sources = case.client.app.state.runtime._recovery_workbench.sources
    counted = sources.effects
    with monkeypatch.context() as patch:
        # The real modules refuse a second result, so only the count can be changed here.
        patch.setattr(sources, "effects", lambda *args: counted(*args) + 1)
        case.refuse(case.read(CHECKER), 409, "RECOVERY_DUPLICATE_EFFECT", who=CHECKER, **CLOSE)
    assert resolution(case.act(case.read(CHECKER), CHECKER, **CLOSE))["closure"]["effects"] == 1


def test_a_new_result_of_the_original_withdraws_the_plan(case):
    provider_says(case, "failed")
    planned = case.act(case.act(case.read()), action="propose_plan", plan="replay_event")
    case.fail()
    case.refuse(planned, 409, UNAVAILABLE, who=CHECKER, **APPROVE)
    reread = case.read(CHECKER)
    assert resolution(reread)["plan"]["current"] is False
    assert resolution(reread)["plans"] == [] and "approve_plan" not in resolution(reread)["allowed_actions"]
    # A fresh look is required before a plan can be proposed on the new result.
    again = case.act(reread, CHECKER)
    replanned = case.act(again, CHECKER, action="propose_plan", plan="repair_data")
    assert resolution(replanned)["plan"]["current"] is True
    assert replanned.json()["timeline"][1]["plan"] == "replay_event"


def test_a_plan_replays_its_receipt_and_loses_a_race(case):
    provider_says(case, "confirmed")
    seen, key = case.act(case.read()), "plan-key-0001"
    planned = case.act(seen, key=key, **ATTACH)
    before = case.written()
    replay = case.send(seen, key=key, **ATTACH)
    assert replay.headers["idempotency-replayed"] == "true" and replay.json() == planned.json()
    assert case.written() == before
    case.refuse(seen, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT", key=key, action="propose_plan", plan="repair_data")
    approved = case.act(case.read(CHECKER), CHECKER, **APPROVE)
    assert case.send(planned, **HANDOFF).status_code == 412
    assert case.send(planned, **HANDOFF).json()["code"] == SUPERSEDED
    assert case.read().json()["version"] == approved.json()["version"]


@pytest.mark.parametrize("extra", [
    {"action": "propose_plan"}, {"action": "propose_plan", "plan": "retry"}, {"action": "approve_plan", "plan": "repair_data"},
    {"action": "close"}, {**CLOSE, "root_cause": "unknown"},
    {"action": "close", "root_cause": "callback_lost"}, {**CLOSE, "follow_up": "later"},
    {**CLOSE, "root_cause": "undetermined", "follow_up": "none"}, {**APPROVE, "follow_up": "none"}, {"action": "query_original", "plan": "repair_data"},
    {"action": "handoff", "reason": "domain_follow_up", "root_cause": "callback_lost"},
])
def test_an_incomplete_or_mixed_step_is_rejected_before_any_write(case, extra):
    seen, before = case.read(), case.written()
    assert case.send(seen, **extra).status_code == 422
    assert case.written() == before


def test_signature_and_delivery_also_need_a_second_role(platform, monkeypatch):
    client, world = platform
    for build, first, second in ((signature, "compliance-reviewer", "analyst-signer"),
                                 (delivery, "delivery-operator", "delivery-supervisor")):
        case = build(client, world, monkeypatch)
        planned = case.act(case.act(case.act(case.read()), **HANDOFF), **MANUAL)
        assert resolution(planned)["allowed_actions"] == []
        held = case.read(second)
        assert resolution(held)["allowed_actions"] == ["approve_plan"]
        approved = case.act(held, second, **APPROVE)
        assert resolution(approved)["plan"]["proposed_by"] != resolution(approved)["plan"]["approval"]["actor_id"]
        case.refuse(approved, 409, UNAVAILABLE, who=second, **CLOSE)
        case.fail()
        # A confirmed failure needs its own decision. The plan made for the unknown result no longer counts.
        assert "close" not in resolution(case.read(second))["allowed_actions"]
        case.submitted = case.effects()
        case.act(case.read(), **MANUAL)
        assert resolution(case.act(case.read(second), second, **APPROVE))["allowed_actions"] == ["close"]
        closure = resolution(case.act(case.read(second), second, action="close", root_cause="provider_timeout",
                                      follow_up="none"))["closure"]
        assert (closure["domain_state"], closure["effects"]) == ("failed", 0)
        row = case.store.aggregate(TENANT, RECOVERY_AGGREGATE, UUID(case.uid))
        assert row.state["closure"]["actor_id"] != row.state["plan"]["proposed_by"]
    # The supervisor reviews. Only the operator may look the delivery up.
    assert case.send(case.read(second), second).status_code == 403


@pytest.fixture
def payment(platform):
    client, world = platform
    seed = Seeder(client, world)
    intent = seed.call("finance-operator", "POST", "/finance/payment-intents", {
        "application_id": str(uuid4()), "amount": {"amount": "1200.00", "currency": "TWD"}, "method": "card",
        "return_route": "application_progress",
    }, expect=(201,)).body
    lookups = []

    def callback(status, amount="1200.00"):
        seed.call("payment-adapter", "POST", "/webhooks/payments", {
            "event_id": str(uuid4()), "provider_transaction_ref": str(uuid4()), "payment_intent_id": intent["id"],
            "status": status, "amount": {"amount": amount, "currency": "TWD"}, "provider_occurred_at": iso(utc_now()),
            "evidence_asset_id": seed.asset("synthetic payment callback").asset_id,
        }, headers=seed.webhook_headers("payment-provider-01"), expect=(202,))

    def paid():
        return sum(row.id == intent["id"] and row.status == "paid"
                   for row in world.modules["M14"].repository.snapshot().payments.values())

    case = Case("payment", client, world, intent["id"], "finance-operator", lookups, paid, lambda: callback("failed"))
    case.confirm = lambda: callback("paid")
    case.dispute = lambda: callback("disputed")
    return case


def test_an_expired_checkout_is_unknown_and_an_unavailable_provider_is_not_a_failure(payment, monkeypatch):
    workbench = payment.client.app.state.runtime._recovery_workbench
    queue = {"params": {"kind": "payment"}, "headers": auth("finance-operator")}
    # An open checkout is not an exception yet.
    assert payment.client.get(QUEUE, **queue).json()["items"] == []
    monkeypatch.setattr(workbench, "_clock", lambda: utc_now() + timedelta(minutes=31))
    row, = payment.client.get(QUEUE, **queue).json()["items"]
    assert (row["id"], row["state"], row["domain_state"]) == (payment.uid, "unknown", "pending")

    response = payment.send(payment.read())
    assert response.status_code == 200 and response.json()["last_lookup"]["unavailable"] is True
    assert (response.json()["state"], resolution(response)["plans"]) == ("unknown", [])
    payment.refuse(payment.read(), 409, UNAVAILABLE, action="propose_plan", plan="replay_event")
    handed = payment.act(payment.read(), **HANDOFF)
    assert handed.json()["responsible_role"] == "finance_checker"
    payment.act(payment.read(), **MANUAL)
    payment.act(payment.read(CHECKER), CHECKER, **APPROVE)

    payment.confirm()  # The verified callback decides, once.
    payment.submitted = payment.effects()
    closed = payment.act(payment.read(CHECKER), CHECKER, **CLOSE)
    assert (closed.json()["state"], resolution(closed)["closure"]["effects"]) == ("succeeded", 1)
    payment.refuse(payment.read(), 403, "RECOVERY_ACCESS_DENIED", who="delivery-operator")


# ---- A known result is never listed as unknown -----------------------------


def payments(client):
    page = client.get(QUEUE, params={"kind": "payment"}, headers=auth("finance-operator")).json()
    return [(row["id"], row["state"], row["domain_state"]) for row in page["items"]], page["counts"]["unknown"]


class Bill:
    """A second invoice for the seeded customer, with payments and refunds through the finance routes."""

    def __init__(self, client, world):
        self.refund = Refund(client, world)
        self.refund.confirm()
        self.client, self.world, self.seed = client, world, self.refund.seed
        self.customer = self.refund.summary["customers"][0]
        service, = self.seed.call("contract-operator", "GET", f"/contracts/{self.customer['contract_id']}").body["services"]
        self.invoice = self.seed.call("finance-operator", "POST", "/finance/invoices", {
            "customer_id": self.customer["customer_id"], "contract_id": self.customer["contract_id"],
            "invoice_date": utc_now().date().isoformat(), "due_date": (utc_now() + timedelta(days=14)).date().isoformat(),
            "invoice_type": "service", "lines": [{
                "contract_service_id": service["contract_service_id"], "service_code": service["service_code"],
                "service_period_start": service["service_period_start"][:10],
                "service_period_end": service["service_period_end"][:10], "quantity": 1,
                "untaxed_service_amount": {"amount": "1000.00", "currency": "TWD"},
                "tax_amount": {"amount": "50.00", "currency": "TWD"}, "tax_code": TAX_CODE,
                "tax_mapping_version": TAX_MAPPING_VERSION}],
        }).body

    def intent(self):
        return self.seed.call("finance-operator", "POST", "/finance/payment-intents", {
            "application_id": self.customer["application_id"], "invoice_id": self.invoice["id"],
            "amount": self.invoice["total_amount"], "method": "card", "return_route": "application_progress",
        }, expect=(201,)).body["id"]

    def callback(self, uid, status):
        self.seed.call("payment-adapter", "POST", "/webhooks/payments", {
            "event_id": str(uuid4()), "provider_transaction_ref": f"synthetic-{uid}", "payment_intent_id": uid,
            "status": status, "amount": self.invoice["total_amount"], "provider_occurred_at": iso(utc_now()),
            "evidence_asset_id": self.seed.asset("synthetic payment callback").asset_id,
        }, headers=self.seed.webhook_headers("payment-provider-01"), expect=(202,))

    def refund_in_full(self, uid, line, amount):
        """Request, approve, execute and confirm a refund of everything still held on the payment."""
        refund = self.refund
        refund.payment, refund.summary["customers"][0]["invoice_line_id"] = uid, line
        created = refund.request_again(amount)
        assert created.status_code == 201, created.text
        refund.uid = created.json()["id"]
        refund.path, refund.key = f"/finance/refunds/{refund.uid}", f"synthetic-refund:{refund.uid}"
        refund.provider.register(refund.key, "timeout")
        refund.amount = self.seed.call(CHECKER, "POST", refund.path + "/approval", {
            "decision": "approve", "reason_code": "synthetic_approval",
        }, etag=self.seed.call("finance-operator", "GET", refund.path).etag).body["approved_amount"]
        refund.execute("not_submitted")
        refund.confirm()
        assert self.status(uid) == "refunded"

    def status(self, uid):
        return self.world.modules["M14"].repository.snapshot().payments[str(TENANT), uid].status

    def case(self, uid):
        """The checkout was looked up while its result was still unknown."""
        case = Case("payment", self.client, self.world, uid, "finance-operator", [], lambda: self.status(uid),
                    lambda: self.callback(uid, "failed"))
        # The payment port has no provider lookup to count, so send this first command directly.
        assert case.send(case.read()).json()["last_lookup"]["unavailable"] is True
        return case


@pytest.fixture
def bill(platform):
    return Bill(*platform)


def close(case, who, **command):
    """Close the case and check that nothing in the original changed."""
    case.submitted = case.effects()
    return resolution(case.act(case.read(who), who, **{**CLOSE, **command}))["closure"]


def test_a_payment_refunded_in_full_is_a_known_result(bill):
    uid = bill.refund.payment  # Partly refunded so far.
    assert bill.status(uid) == "paid" and payments(bill.client) == ([], 0)
    left = bill.world.modules["M14"].repository.snapshot().payments[str(TENANT), uid].amount - Decimal(bill.refund.amount["amount"])
    bill.refund_in_full(uid, bill.customer["invoice_line_id"], f"{left:.2f}")
    assert payments(bill.client) == ([], 0)
    shown = bill.client.get(f"{QUEUE}/{uid}", params={"kind": "payment"}, headers=auth("finance-operator")).json()
    assert (shown["state"], shown["domain_state"], shown["allowed_actions"]) == ("succeeded", "refunded", [])


def test_a_disputed_payment_is_a_known_result(payment):
    payment.confirm()
    payment.dispute()
    assert payments(payment.client) == ([], 0)
    payment.refuse(payment.read(), 409, UNAVAILABLE)  # There is no unknown result left to look up.


def test_a_payment_disputed_during_its_investigation_closes_with_one_effect(payment):
    assert payment.send(payment.read()).status_code == 200
    payment.confirm()
    payment.dispute()
    row, = payments(payment.client)[0]
    assert row == (payment.uid, "succeeded", "disputed")
    closure = close(payment, CHECKER)
    assert (closure["effects"], closure["domain_state"], closure["current"]) == (1, "disputed", True)


def test_a_closed_payment_keeps_its_closure_when_it_is_refunded(bill):
    uid = bill.intent()
    case = bill.case(uid)
    bill.callback(uid, "paid")
    closure = close(case, CHECKER)
    assert (closure["effects"], closure["domain_state"]) == (1, "paid")
    bill.refund_in_full(uid, bill.invoice["lines"][0]["invoice_line_id"], bill.invoice["total_amount"]["amount"])
    after = case.read(CHECKER)
    assert (after.json()["state"], after.json()["domain_state"]) == ("succeeded", "refunded")
    assert resolution(after)["closure"] == closure and resolution(after)["allowed_actions"] == []
    assert closure["current"] is True


def test_two_collections_on_one_invoice_block_closure_until_one_is_refunded(bill):
    first, second = bill.intent(), str(uuid4())

    def historical_intent(state):
        # A second checkout already existed when duplicate collection was blocked.
        original = state.payments[str(TENANT), first]
        ref = str(uuid4())
        state.payments[original.tenant_id, second] = replace(
            original, id=second, provider_transaction_id=ref, checkout_url=f"https://payments.example.invalid/checkout/{ref}")
        state.payment_provider_index[original.tenant_id, original.provider, ref] = second

    bill.world.modules["M14"].repository.atomic(historical_intent)
    case = bill.case(first)
    for uid in (first, second):
        bill.callback(uid, "paid")
    case.refuse(case.read(CHECKER), 409, "RECOVERY_DUPLICATE_EFFECT", who=CHECKER, **CLOSE)
    bill.refund_in_full(second, bill.invoice["lines"][0]["invoice_line_id"], bill.invoice["total_amount"]["amount"])
    assert close(case, CHECKER)["effects"] == 1


# ---- A delivery confirmed by its callback ----------------------------------


def receipts(case):
    """Send the provider's signed delivery callbacks for this message."""
    path = "/api/v1/webhooks/message-receipts"
    key = IntegrationKey(f"receipt-{uuid4()}", case.world.tenant_id, token_bytes(32), "legendflow")
    case.world.service("M09", "integration_keys").register(key)

    def receive(status):
        body = json.dumps({
            "event_id": str(uuid4()), "delivery_id": case.uid, "provider_status": status,
            "provider_message_ref": "synthetic-original-message", "provider_occurred_at": iso(utc_now()),
            "provider_receipt_asset_id": str(uuid4()),
        }).encode()
        sent, nonce = str(int(utc_now().timestamp())), uuid4().hex
        signed = f"{sent}\n{nonce}\nPOST\n{path}\n{sha256(body).hexdigest()}".encode()
        response = case.client.post(path, content=body, headers={
            "X-Integration-Key-Id": key.key_id, "X-Webhook-Timestamp": sent, "X-Webhook-Nonce": nonce,
            "X-Webhook-Signature": hmac.new(key.secret, signed, sha256).hexdigest(),
            "Idempotency-Key": f"receipt:{uuid4()}", "Content-Type": "application/json"})
        assert response.status_code == 202, response.text

    return receive


@pytest.fixture
def message(platform, monkeypatch):
    case = delivery(*platform, monkeypatch)
    case.act(case.read())  # The provider still has no result.
    case.receive = receipts(case)
    return case


SUPERVISOR = "delivery-supervisor"


def test_a_delivery_confirmed_only_by_its_callback_took_effect_once(message, monkeypatch):
    message.receive("accepted")
    assert message.read(SUPERVISOR).json()["state"] == "succeeded"
    sources = message.client.app.state.runtime._recovery_workbench.sources
    with monkeypatch.context() as patch:
        patch.setattr(sources, "effects", lambda *args: 0)  # No record that it took effect.
        message.refuse(message.read(SUPERVISOR), 409, "RECOVERY_EFFECT_UNCONFIRMED", who=SUPERVISOR, **CLOSE)
    closure = close(message, SUPERVISOR)
    assert (closure["effects"], closure["domain_state"]) == (1, "accepted")


def test_looking_up_an_accepted_delivery_again_is_not_another_delivery(message, monkeypatch):
    adapter, seed = message.world.service("M09", "channel_send"), Seeder(message.client, message.world)
    with monkeypatch.context() as patch:
        patch.setattr(adapter, "lookup", lambda *args: SendOutcome("accepted", "synthetic-original-message"))
        for _ in range(2):
            row = message.world.modules["M09"].repository.snapshot().deliveries[str(TENANT), message.uid]
            seed.call("delivery-operator", "POST", f"/deliveries/{message.uid}/reconciliation",
                      {"reason_code": "provider_confirmation"}, etag=f'"{row.version}"')
    attempts = message.world.modules["M09"].repository.snapshot().attempts.values()
    assert sum(row.outcome == "accepted" for row in attempts) == 2
    assert close(message, SUPERVISOR)["effects"] == 1


def test_progress_keeps_a_closure_and_never_reopens_the_case(message):
    message.receive("accepted")
    closure = close(message, SUPERVISOR)
    for status, domain_state in (("sent", "sent"), ("delivered", "delivered"), ("read", "delivered")):
        held = message.read(SUPERVISOR)
        message.receive(status)
        now = message.read(SUPERVISOR)
        assert (now.json()["state"], now.json()["domain_state"]) == ("succeeded", domain_state)
        assert now.json()["version"] > held.json()["version"]
        assert resolution(now)["closure"] == closure and closure["current"] is True
        assert resolution(now)["allowed_actions"] == []
        message.refuse(now, 409, UNAVAILABLE, who=SUPERVISOR, **CLOSE)


def test_another_result_reopens_the_case_and_still_shows_who_closed_it(message):
    message.receive("accepted")
    closure = close(message, SUPERVISOR)
    message.receive("failed")
    reopened = message.read(SUPERVISOR)
    assert reopened.json()["state"] == "failed"
    assert resolution(reopened)["closure"] == {**closure, "current": False}
    # The failure needs its own approved decision before the case can be closed again.
    message.refuse(reopened, 409, UNAVAILABLE, who=SUPERVISOR, **CLOSE)
    message.act(message.act(message.act(message.read()), **HANDOFF), **MANUAL)
    message.act(message.read(SUPERVISOR), SUPERVISOR, **APPROVE)

    # A return to the earlier result is another change. It never revives the earlier closure.
    message.receive("delivered")
    back = message.read(SUPERVISOR)
    assert back.json()["state"] == "succeeded" and resolution(back)["plan"]["current"] is False
    assert resolution(back)["closure"]["current"] is False and resolution(back)["allowed_actions"] == ["close"]
    again = close(message, SUPERVISOR, root_cause="provider_timeout")
    assert (again["root_cause"], again["current"], again["effects"]) == ("provider_timeout", True, 1)
    assert [row["root_cause"] for row in message.read().json()["timeline"] if row["action"] == "close"] == [
        "callback_lost", "provider_timeout"]
