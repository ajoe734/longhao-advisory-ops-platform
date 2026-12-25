"""UC-21-C steps 3 and 4 from the HTTP routes: plan, independent approval and verified closure.

Synthetic data and providers only. A plan records a decision. The original transaction still
changes only in its own module, so every case also counts provider submissions and results.
"""
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_seed import Seeder, iso
from longhao_platform.types import utc_now
from modules.finance_control.ports import RefundProviderResult
from modules.recovery.service import RECOVERY_AGGREGATE
from qa.test_ux_v4_recovery import QUEUE, auth
from test_ux5_remaining_gap_fix import (
    Case, HANDOFF, OUTSIDER, SUPERSEDED, delivery, platform, refund, signature,
)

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
