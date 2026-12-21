"""UC-15-B / G20-08 through the M14 HTTP router with synthetic contracts and payments."""
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from conftest import RECOGNITION_POLICY_VERSION, TAX_CODE, TAX_MAPPING_VERSION, invoice_body, money
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder
from longhao_platform.synthetic_world import existing_world
from modules.finance_control import plugin
from test_m14_contract_worker_http import _incoming


RUNS = "/finance/revenue-runs"
JAN = ("2026-01-01", "2026-02-01", "1000", "50")
FEB = ("2026-02-01", "2026-03-01", "1000", "50")
FREE_JAN = ("2026-01-01", "2026-02-01", "0", "0")
PERIOD = {
    "period_start": JAN[0], "period_end": JAN[1], "cutoff_at": "2026-02-01T00:00:00Z",
    "recognition_policy_version": RECOGNITION_POLICY_VERSION, "dry_run": False,
}


@pytest.fixture
def finance():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    plugin.register(runtime)
    with TestClient(create_app(runtime)) as client:
        seed = Seeder(client, existing_world(runtime))
        seed.service("M14", "tax_mappings").approve(seed.world.tenant_id, TAX_CODE, TAX_MAPPING_VERSION)
        yield seed, seed.world.modules["M14"].repository


def _pay(seed, currency, *periods):
    application, contract, customer = (str(uuid4()) for _ in range(3))
    for event in (
        _incoming("application.company_decided", "M02", "application", application, 1, {
            "application_id": application, "acceptance_id": str(uuid4()),
            "decision": "accept", "contract_id": contract,
        }),
        _incoming("contract.effective", "M02", "contract", contract, 1, {
            "contract_id": contract, "customer_id": customer,
            "effective_at": "2025-12-01T00:00:00Z", "service_starts_at": "2026-01-01T00:00:00Z",
            "service_ends_at": "2027-01-01T00:00:00Z",
        }),
    ):
        event.update(tenant_id=seed.world.tenant_id, idempotency_key=event["event_id"])
        assert seed.world.modules["M14"].consumer.consume(event).result_code == "applied"

    body = invoice_body(customer_id=customer, contract_id=contract, contract_service_id=str(uuid4()))
    template, = body["lines"]
    body["lines"] = [
        {**template, "service_period_start": start, "service_period_end": end,
         "untaxed_service_amount": money(untaxed, currency), "tax_amount": money(tax, currency)}
        for start, end, untaxed, tax in periods
    ]
    invoice = seed.call("finance-operator", "POST", "/finance/invoices", body, expect=(201,)).body
    intent = seed.call("finance-operator", "POST", "/finance/payment-intents", {
        "application_id": application, "invoice_id": invoice["id"], "amount": invoice["total_amount"],
        "method": "card", "return_route": "application_progress",
    }, expect=(201,)).body
    receipt = seed.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()), "provider_transaction_ref": f"synthetic-{intent['id']}",
        "payment_intent_id": intent["id"], "status": "paid", "amount": invoice["total_amount"],
        "provider_occurred_at": "2026-01-02T00:00:00Z",
        "evidence_asset_id": seed.asset(f"synthetic payment {intent['id']}").asset_id,
    }, expect=(202,))
    assert receipt.body["status"] == "accepted"
    return invoice, intent["id"]


def _only_denial(before, after, seed, response, operation, actor):
    audit, = after.audit_events[len(before.audit_events):]
    assert audit.action == f"m14.{operation}" and audit.outcome == "denied"
    assert audit.tenant_id == seed.world.tenant_id and audit.actor_id == seed.actor(actor)
    assert audit.correlation_id == response.body["correlation_id"]
    assert replace(after, audit_events=after.audit_events[:-1]) == before


@pytest.mark.parametrize("currencies", [("TWD", "USD"), ("USD", "TWD")])
@pytest.mark.parametrize("dry_run", [False, True])
def test_mixed_currency_denies_atomically_on_first_call_and_retry(finance, currencies, dry_run):
    seed, repo = finance
    for currency in currencies:
        _pay(seed, currency, JAN)
    assert [s.currency for s in repo.snapshot().service_schedules.values()] == list(currencies)
    key = str(uuid4())
    for _ in range(2):
        before = repo.snapshot()
        correlation = str(uuid4())
        result = seed.call("finance-operator", "POST", RUNS, {**PERIOD, "dry_run": dry_run},
                           headers={"Idempotency-Key": key, "X-Correlation-Id": correlation}, expect=(409,))
        assert result.body["status"] == 409 and result.body["code"] == "revenue_run_mixed_currency"
        assert result.body["correlation_id"] == correlation
        assert "currency" in result.body["detail"] and "id" not in result.body
        _only_denial(before, repo.snapshot(), seed, result, "run_revenue_recognition", "finance-operator")
