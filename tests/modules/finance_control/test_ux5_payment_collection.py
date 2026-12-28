"""UC-11-F / UC-15-A / UC-16-B. Real HTTP commands, synthetic identities and PSP notices."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.finance_control import plugin
from tests.modules.finance_control.test_ux5_postgres_persistence import (
    API, APPLICATION, ASSET, CONTRACT_ID, CUSTOMER, MAKER, SERVICE, TENANT,
    HostAuthenticator, cluster, desk, headers, history, host, money, pg,  # noqa: F401 (PostgreSQL fixtures)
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
    replacement = billing.open()
    assert replacement != uid and billing.notify(replacement) == "accepted"
    assert billing.state.invoices[TENANT, billing.invoice].paid_amount == 24000
