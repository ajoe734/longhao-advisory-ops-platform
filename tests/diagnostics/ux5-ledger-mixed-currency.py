"""UX5-LEDGER W04. Exit 0 for atomic rejection, 1 for a defect, 2 if inconclusive."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests/modules/finance_control"), str(ROOT / "apps/api/src"), str(ROOT)]

try:
    from conftest import RECOGNITION_POLICY_VERSION, TAX_CODE, TAX_MAPPING_VERSION, invoice_body, money
    from test_m14_contract_worker_http import _incoming
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_seed import Seeder
    from longhao_platform.synthetic_world import existing_world
    from modules.finance_control import plugin
except Exception as exc:
    print(f"INCONCLUSIVE import: {type(exc).__name__}: {exc}", file=sys.stderr)
    sys.exit(2)


PERIOD = {
    "period_start": "2026-01-01",
    "period_end": "2026-02-01",
    "cutoff_at": "2026-02-01T00:00:00Z",
    "recognition_policy_version": RECOGNITION_POLICY_VERSION,
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def paid_invoice(seed: Seeder, currency: str) -> str:
    application, customer, contract, service = (str(uuid4()) for _ in range(4))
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
        event["tenant_id"] = seed.world.tenant_id
        event["idempotency_key"] = event["event_id"]
        result = seed.world.modules["M14"].consumer.consume(event)
        require(result.result_code == "applied", f"{event['event_type']} not applied")

    body = invoice_body(customer_id=customer, contract_id=contract, contract_service_id=service)
    line, = body["lines"]
    line["untaxed_service_amount"] = money("1000", currency)
    line["tax_amount"] = money("50", currency)
    invoice = seed.call("finance-operator", "POST", "/finance/invoices", body, expect=(201,)).body
    amount = money("1050", currency)
    intent = seed.call("finance-operator", "POST", "/finance/payment-intents", {
        "application_id": application, "invoice_id": invoice["id"], "amount": amount,
        "method": "card", "return_route": "application_progress",
    }, expect=(201,)).body
    webhook = seed.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()), "provider_transaction_ref": f"synthetic-{intent['id']}",
        "payment_intent_id": intent["id"], "status": "paid", "amount": amount,
        "provider_occurred_at": "2026-01-02T00:00:00Z",
        "evidence_asset_id": seed.asset(f"synthetic receipt {intent['id']}").asset_id,
    }, expect=(202,))
    require(webhook.body["status"] == "accepted", "payment callback not accepted")
    return invoice["id"]


def fixture(seed: Seeder, currencies: tuple[str, str]):
    tenant = seed.world.tenant_id
    seed.service("M14", "tax_mappings").approve(tenant, TAX_CODE, TAX_MAPPING_VERSION)
    invoices = [paid_invoice(seed, currency) for currency in currencies]
    state = seed.world.modules["M14"].repository.snapshot()
    for schedule, invoice_id, currency in zip(state.service_schedules.values(), invoices, currencies, strict=True):
        invoice = state.invoices[tenant, invoice_id]
        contract = state.contracts[tenant, invoice.contract_id]
        require(
            schedule.tenant_id == tenant and schedule.invoice_id == invoice_id
            and schedule.invoice_line_id == invoice.lines[0].id
            and schedule.currency == invoice.currency == currency
            and schedule.untaxed_amount == invoice.untaxed_amount == 1000 and invoice.tax_amount == 50
            and invoice.status == "paid" and invoice.paid_amount == 1050
            and contract.accepted and contract.customer_id == invoice.customer_id
            and contract.effective_at <= contract.service_starts_at
            and contract.service_starts_at.date() <= schedule.period_start
            and schedule.period_end <= contract.service_ends_at.date() and not contract.terminated_at
            and schedule.period_start.isoformat() == PERIOD["period_start"]
            and schedule.period_end.isoformat() == PERIOD["period_end"]
            and schedule.recognition_policy_version == PERIOD["recognition_policy_version"],
            f"ineligible {currency} schedule {schedule.id}",
        )
    require(not (state.revenue_runs or state.revenue_recognitions or state.journals
                 or state.recognition_key_index or state.refunds), "unexpected prior activity")
    return state
