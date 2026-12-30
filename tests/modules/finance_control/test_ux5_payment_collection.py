"""UC-11-F / UC-15-A / UC-16-B. Real HTTP commands, synthetic identities and PSP notices."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import EventCatalog, PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Result, SeedError
from longhao_platform.synthetic_world import existing_world
from modules.finance_control import plugin
from tests.diagnostics import test_ux5_opportunity_subflow_exceptions as crm_setup
from tests.diagnostics.test_ux5_opportunity_subflow_exceptions import (
    enrol, historical_checkout, originals, payment_intent, payment_result, renewal_invoice, s,  # noqa: F401 (fixture)
)
from tests.modules.finance_control.test_ux5_postgres_persistence import (
    API, APPLICATION, ASSET, CONTRACT_ID, CUSTOMER, MAKER, OTHER, SERVICE, TENANT,
    HostAuthenticator, cluster, desk, headers, history, host, insert, money, pg,  # noqa: F401 (PostgreSQL fixtures)
)

INTENTS = f"{API}/finance/payment-intents"
ITEMS = f"{API}/finance/reconciliation-items"


class Collections:
    def __init__(self, durable):
        self.durable = durable
        self.connect()
        response = self.client.post(f"{API}/finance/invoices", headers=headers("operator", str(uuid4())), json={
            "customer_id": CUSTOMER, "contract_id": CONTRACT_ID, "invoice_type": "service",
            "invoice_date": "2026-01-01", "due_date": "2026-01-15", "lines": [{
                "contract_service_id": SERVICE, "service_code": "advisory_basic", "quantity": 1,
                "service_period_start": "2026-01-01", "service_period_end": "2026-02-01",
                "tax_code": "TW_VAT_5", "tax_mapping_version": "tax-v1",
                "untaxed_service_amount": money("22857.14"), "tax_amount": money("1142.86")}]})
        assert response.status_code == 201, response.text
        self.invoice = response.json()["id"]

    def connect(self):
        config = PlatformConfig(environment="test", synthetic_providers=self.durable is None)
        runtime = PlatformRuntime.bootstrap(config, discover_modules=False, authenticator=HostAuthenticator())
        if self.durable:
            runtime.m14_host = host(self.durable)
        plugin.register(runtime)
        if self.durable:
            service = runtime.m14_finance_control
        else:
            service = existing_world(runtime).service("M14", "service")
            service.evidence.add(TENANT, ASSET)
            service.tax_mappings.approve(TENANT, "TW_VAT_5", "tax-v1")
        self.service = service
        self.store = service.repository.for_tenant(TENANT)
        self.client = TestClient(create_app(runtime))

    def restart(self):
        if self.durable:
            self.client.close()
            self.durable.restart(crash=True)
            self.connect()

    @property
    def state(self):
        return self.store.read(lambda state: state)

    def intent(self, amount="24000", *, key=None, who="operator", client=None, **changes):
        return (client or self.client).post(INTENTS, headers=headers(who, key or str(uuid4())), json={
            "application_id": APPLICATION, "invoice_id": self.invoice, "amount": money(amount),
            "method": "card", "return_route": "application_progress", **changes})

    def open(self, amount="24000"):
        response = self.intent(amount)
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def notify(self, uid, status="paid", *, event=None, **changes):
        payment = self.state.payments[TENANT, uid]
        response = self.client.post(f"{API}/webhooks/payments", headers=headers("psp", str(uuid4())), json={
            "event_id": event or str(uuid4()), "payment_intent_id": uid, "status": status,
            "provider_transaction_ref": f"capture-{uid}", "amount": money(str(payment.amount)),
            "provider_occurred_at": "2026-01-02T03:04:05Z", "evidence_asset_id": ASSET, **changes})
        assert response.status_code == 202, response.text
        return response.json()["status"]


@pytest.fixture(params=["memory", "postgres"])
def billing(request, monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    account = Collections(request.getfixturevalue("desk") if request.param == "postgres" else None)
    try:
        yield account
    finally:
        account.client.close()


def test_unanswered_checkout_then_authorization_blocks_another_intent(billing):
    uid = billing.open()
    for expected in ("pending", "authorized"):
        response = billing.intent(method="bank_transfer")
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "invoice_payment_unresolved"
        assert uid in response.json()["detail"]
        [payment] = billing.state.payments.values()
        assert (payment.id, payment.status) == (uid, expected)
        if expected == "pending":
            assert billing.notify(uid, "authorized") == "accepted"


def test_partial_capture_leaves_only_the_unpaid_amount_collectible(billing):
    assert billing.notify(billing.open("12000")) == "accepted"
    billing.restart()
    assert billing.state.invoices[TENANT, billing.invoice].state == "partially_paid"
    for amount in ("24000", "12000.000001"):
        refused = billing.intent(amount)
        assert refused.status_code == 409, refused.text
        assert refused.json()["code"] == "payment_exceeds_invoice_balance"
    assert len(billing.state.payments) == 1
    assert billing.notify(billing.open("12000")) == "accepted"
    state = billing.state
    invoice = state.invoices[TENANT, billing.invoice]
    assert (invoice.state, invoice.paid_amount) == ("paid", 24000)
    assert len(state.payments) == 2 and not state.reconciliation_items
    assert billing.intent().json()["code"] == "invoice_not_payable"


def test_failure_does_not_authorize_retry_but_allows_a_new_command(billing):
    uid = billing.open()
    assert billing.notify(uid, "failed") == "accepted"
    assert billing.notify(uid, "failed") == "duplicate"
    [failure] = billing.state.outbox.values()
    assert (failure.event_type, failure.aggregate_id) == ("finance.payment_failed", uid)
    assert failure.payload["retry_allowed"] is False
    EventCatalog.load(PlatformConfig().event_registry_path).validate(failure.envelope())
    replacement = billing.open()
    assert replacement != uid and billing.notify(replacement) == "accepted"
    assert billing.state.invoices[TENANT, billing.invoice].paid_amount == 24000


def test_expired_checkout_is_still_pending_and_only_visible_to_its_tenant(billing):
    if billing.durable:
        # The central seed has the other tenant but no actor for its denial audit.
        db = billing.durable.pg
        with db.cluster.connect(db.name) as conn:
            insert(conn, "core.actor", tenant_id=OTHER, id=MAKER, subject_ref="synthetic:other",
                   actor_type="human", display_label="Other operator", role_codes=["finance_operator"])
    assert billing.intent("24000.01").status_code == 409
    uid = billing.open()

    def expire_checkout(state):
        row = state.payments[TENANT, uid]
        row.expires_at = row.created_at - timedelta(minutes=1)
        row.version += 1

    billing.store.atomic(expire_checkout)
    assert billing.state.payments[TENANT, uid].intent_state == "expired"
    for who, expected in (("other", 404), ("sales", 403)):
        denied = billing.intent(who=who)
        assert denied.status_code == expected and uid not in denied.text, denied.text
    refused = billing.intent()
    assert refused.status_code == 409 and uid in refused.json()["detail"]
    assert len(billing.state.payments) == 1


@pytest.mark.parametrize("same_key", [False, True])
def test_simultaneous_checkouts_and_replay(billing, same_key):
    barrier = Barrier(2)
    key = str(uuid4())
    keys = [key, key if same_key else str(uuid4())]

    def submit(token):
        # Separate clients give the synchronous command handlers independent event loops.
        with TestClient(billing.client.app) as client:
            barrier.wait(timeout=20)
            return billing.intent(key=token, client=client)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(submit, keys))
    assert sorted(r.status_code for r in responses) == [201, 201 if same_key else 409]
    [original] = [r for r in responses if r.headers.get("Idempotency-Replayed") == "false"]
    uid = original.json()["id"]
    if same_key:
        assert responses[0].json() == responses[1].json()
        assert {r.headers["Idempotency-Replayed"] for r in responses} == {"true", "false"}
    else:
        [conflict] = [r for r in responses if r.status_code == 409]
        assert uid in conflict.json()["detail"]
    winning_key = keys[responses.index(original)]
    billing.restart()
    replay = billing.intent(key=winning_key)
    assert replay.status_code == 201 and replay.json() == original.json()
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert billing.intent("1", key=winning_key).json()["code"] == "idempotency_conflict"
    assert list(billing.state.payments) == [(TENANT, uid)]


@pytest.mark.parametrize("first_amount,kind", [("24000", "duplicate"), ("12000", "amount_mismatch")])
def test_late_capture_keeps_the_cash_and_one_owned_difference(billing, first_amount, kind):
    first = billing.open(first_amount)
    late = historical_checkout(billing.store, TENANT, first, "24000")["id"]
    assert billing.notify(first) == "accepted"
    blocked = billing.intent()
    assert blocked.status_code == 409 and late in blocked.json()["detail"]
    event = str(uuid4())
    assert billing.notify(late, event=event) == "accepted"
    billing.restart()
    assert billing.notify(late, event=event) == "duplicate"
    assert billing.notify(late) == "duplicate"
    state = billing.state
    assert state.invoices[TENANT, billing.invoice].paid_amount == 24000 + Decimal(first_amount)
    assert sorted(e.aggregate_id for e in state.outbox.values() if e.event_type == "finance.payment_confirmed") == sorted([first, late])
    assert not state.refunds and not state.revenue_recognitions
    [item] = billing.client.get(ITEMS, headers=headers("operator")).json()["items"]
    assert (item["payment_id"], item["difference_type"], item["state"]) == (late, kind, "open")
    assert (item["owner_role"], item["owner_id"], item["business_date"]) == ("finance_operator", MAKER, "2026-01-02")
    assert item["expected_amount"] == money(str(24000 - int(first_amount)))
    assert item["actual_amount"] == money("24000") and item["difference_amount"] == money(first_amount)
    trace = billing.client.get(f"{ITEMS}/{item['id']}/source", headers=headers("checker")).json()["original_payment"]
    assert (trace["payment_id"], trace["payment_state"], trace["invoice"]["id"]) == (late, "paid", billing.invoice)
    assert trace["provider_transaction_ref"] == f"capture-{late}" and trace["payment_evidence_asset_id"] == ASSET


@pytest.mark.parametrize("amount,kind", [("24000", "duplicate"), ("18000", "amount_mismatch")])
def test_late_capture_cannot_be_matched_to_an_equal_earlier_payment(billing, amount, kind):
    first = billing.open(amount)
    late = historical_checkout(billing.store, TENANT, first, amount)["id"]
    assert billing.notify(first) == "accepted"
    assert billing.notify(late) == "accepted"
    [item] = billing.client.get(ITEMS, headers=headers("checker")).json()["items"]
    assert (item["difference_type"], item["payment_id"]) == (kind, late)
    path = f"{ITEMS}/{item['id']}"

    def match(payment):
        return billing.client.post(f"{path}/resolution", headers={
            **headers("checker", str(uuid4())), "If-Match": f'"{item["version"]}"'}, json={
            "decision": "match", "payment_id": payment, "reason_code": "verified", "evidence_asset_id": ASSET})

    denied = match(first)
    assert denied.status_code == 409, denied.text
    assert denied.json()["code"] == "reconciliation_payment_mismatch"
    unchanged = billing.client.get(f"{path}/source", headers=headers("checker")).json()
    assert unchanged["item"] == item and unchanged["resolution_evidence_asset_id"] is None
    assert unchanged["original_payment"]["payment_id"] == late

    accepted = match(late)
    assert accepted.status_code == 200, accepted.text
    billing.restart()
    source = billing.client.get(f"{path}/source", headers=headers("checker")).json()
    assert source["item"]["state"] == "resolved" and source["item"]["payment_id"] == late
    assert source["original_payment"]["provider_transaction_ref"] == f"capture-{late}"
    assert source["resolution_evidence_asset_id"] == ASSET
    assert billing.state.invoices[TENANT, billing.invoice].paid_amount == 2 * Decimal(amount)


def test_held_third_party_receipt_blocks_checkout_and_uses_the_same_capture_guard(billing):
    first = billing.open("12000")
    held = historical_checkout(billing.store, TENANT, first, "24000")["id"]
    assert billing.notify(held, payer_ref="synthetic-other") == "quarantined"
    assert billing.notify(first) == "accepted"
    billing.restart()
    [item] = billing.state.reconciliation_items.values()
    assert (item.difference_type, item.payment_id, item.status) == ("third_party_payer", held, "open")
    state = billing.state
    assert state.payments[TENANT, held].status == "pending"
    assert state.invoices[TENANT, billing.invoice].paid_amount == 12000
    blocked = billing.intent("12000")
    assert blocked.status_code == 409 and held in blocked.json()["detail"]
    assert len(billing.state.payments) == 2

    # Only the restricted payer check is external. The checker still uses the real resolution command.
    billing.service.payer_checks = SimpleNamespace(cleared=lambda tenant, uid: (tenant, uid) == (TENANT, held))
    result = billing.client.post(f"{ITEMS}/{item.id}/resolution", headers={
        **headers("checker", str(uuid4())), "If-Match": '"1"'}, json={
        "payment_id": held, "decision": "match", "reason_code": "verified", "evidence_asset_id": ASSET})
    assert result.status_code == 200, result.text
    state = billing.state
    assert state.invoices[TENANT, billing.invoice].paid_amount == 36000
    assert {(r.difference_type, r.status) for r in state.reconciliation_items.values()} == {
        ("third_party_payer", "resolved"), ("amount_mismatch", "open")}


def test_failure_leaves_existing_contract_and_entitlements_unchanged(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    before = originals(s, member)
    intent = payment_intent(s, member, renewal_invoice(s, member, before[0]))
    assert payment_result(s, intent, "failed")["status"] == "accepted"
    s.world.tick()
    assert originals(s, member) == before
    [event] = [row for row in s.world.events if row["event_type"] == "finance.payment_failed"]
    assert event["payload"]["payment_id"] == intent["id"] and event["payload"]["retry_allowed"] is False


@pytest.fixture
def renewal(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    return member, renewal_invoice(s, member, originals(s, member)[0])


def stored_payments(s):
    return s.world.modules["M14"].repository.snapshot().payments


# payment_intent seeds old data for the CRM cases. These keep it from hiding a product answer.


@pytest.mark.parametrize("status", ["pending", "authorized"])
def test_setup_adds_an_old_checkout_only_beside_the_unresolved_one(s, renewal, status):
    first = payment_intent(s, *renewal, "12000.00")
    if status == "authorized":
        assert payment_result(s, first, status, "12000.00")["status"] == "accepted"
    before = stored_payments(s)
    second = payment_intent(s, *renewal, "12000.00")
    after = stored_payments(s)
    old, new = (after[s.world.tenant_id, row["id"]] for row in (first, second))
    assert len(after) == len(before) + 1 and before.items() <= after.items()
    assert (old.status, new.status, new.invoice_id, new.amount) == (status, "pending", old.invoice_id, 12000)
    assert new.created_at > old.created_at and new.provider_transaction_id != old.provider_transaction_id
    assert [payment_result(s, row, "paid", "12000.00")["status"] for row in (first, second)] == ["accepted"] * 2


def test_setup_fails_on_every_other_refusal(s, renewal):
    member, invoice = renewal
    first = payment_intent(s, member, invoice, "12000.00")
    # Still unresolved, but this amount could never be collected on the invoice.
    with pytest.raises(AssertionError, match="invoice_payment_unresolved"):
        payment_intent(s, member, invoice, "24000.01")
    payment_result(s, first, "paid", "12000.00")
    with pytest.raises(AssertionError, match="payment_exceeds_invoice_balance"):
        payment_intent(s, member, invoice)
    last = payment_intent(s, member, invoice, "12000.00")
    payment_result(s, last, "paid", "12000.00")
    with pytest.raises(AssertionError, match="invoice_not_payable"):
        payment_intent(s, member, invoice, "12000.00")
    with pytest.raises(SeedError, match="-> 404"):
        payment_intent(s, member, {"id": str(uuid4())})
    assert {uid for _, uid in stored_payments(s)} >= {first["id"], last["id"]}
    assert len([p for p in stored_payments(s).values() if p.invoice_id == invoice["id"]]) == 2


@pytest.mark.parametrize("named", ["nothing", "unknown", "another invoice", "already failed", "two payments"])
def test_setup_fails_when_the_refusal_names_the_wrong_payment(s, renewal, monkeypatch, named):
    member, invoice = renewal
    failed = payment_intent(s, member, invoice)
    payment_result(s, failed, "failed")
    first = payment_intent(s, member, invoice)
    other = next(p.id for p in stored_payments(s).values() if p.invoice_id != invoice["id"])
    detail = {"nothing": "", "unknown": str(uuid4()), "another invoice": other, "already failed": failed["id"],
              "two payments": f"{first['id']} {failed['id']}"}[named]
    before = stored_payments(s)
    monkeypatch.setattr(crm_setup, "request_payment_intent", lambda *args, **kwargs: Result(
        409, {"code": "invoice_payment_unresolved", "detail": f"check unresolved payment {detail}"}, ""))
    with pytest.raises(AssertionError, match="invoice_payment_unresolved"):
        payment_intent(s, member, invoice)
    assert stored_payments(s) == before
