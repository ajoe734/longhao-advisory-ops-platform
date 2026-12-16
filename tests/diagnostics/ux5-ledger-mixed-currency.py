"""UX5-LEDGER W04. Exit 0 for atomic rejection, 1 for a defect, 2 if inconclusive."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import re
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
    from modules.finance_control.repository import StoreState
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


def fixture(seed: Seeder, currencies: tuple[str, str]) -> StoreState:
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
    require(not (state.revenue_runs or state.revenue_run_key_index or state.revenue_recognitions
                 or state.journals or state.recognition_key_index or state.refunds), "unexpected prior activity")
    return state


def counts(state: StoreState) -> dict[str, int]:
    return {
        "revenue_runs": len(state.revenue_runs),
        "run_keys": len(state.revenue_run_key_index),
        "recognitions": len(state.revenue_recognitions),
        "journals": len(state.journals),
        "journal_lines": sum(len(journal.lines) for journal in state.journals.values()),
        "audit": len(state.audit_events),
        "outbox": len(state.outbox),
        "idempotency": len(state.idempotency),
    }


def probe(seed: Seeder, initial: StoreState, dry_run: bool) -> bool:
    """Return True only for an observed violation. Bad inputs or controls raise."""
    repo = seed.world.modules["M14"].repository
    repo.replace_for_test(initial)
    before = repo.snapshot()
    require(list(before.service_schedules) == list(initial.service_schedules), "schedule order changed")
    schedules = list(before.service_schedules.values())
    expected_ids = [s.id for s in schedules]
    require(len(set(expected_ids)) == 2, "expected two distinct schedules")
    currencies = [s.currency for s in schedules]
    mixed = len(set(currencies)) > 1
    correlation = str(uuid4())
    response = seed.call(
        "finance-operator", "POST", "/finance/revenue-runs", {**PERIOD, "dry_run": dry_run},
        headers={"X-Correlation-Id": correlation}, expect=(202, 400, 409, 422),
    )
    after = repo.snapshot()
    start, end = counts(before), counts(after)
    delta = {key: end[key] - start[key] for key in start}
    body = response.body
    run = after.revenue_runs.get((seed.world.tenant_id, body.get("id")))
    audit = after.audit_events[len(before.audit_events):]
    print(json.dumps({
        "currencies": currencies, "dry_run": dry_run, "input_ids": expected_ids,
        "http": response.status, "code": body.get("code"), "run_id": body.get("id"),
        "state": body.get("state"), "recognized_untaxed_total": body.get("recognized_untaxed_total"),
        "deferred_remaining": body.get("deferred_remaining"),
        "entry_count": body.get("entry_count"), "exception_count": body.get("exception_count"),
        "included_schedule_ids": run.included_schedule_ids if run else None,
        "before": start, "after": end, "delta": delta, "audit_outcomes": [e.outcome for e in audit],
    }), flush=True)

    command_audit = (
        len(audit) == 1 and audit[0].action == "m14.run_revenue_recognition"
        and audit[0].correlation_id == correlation and audit[0].tenant_id == seed.world.tenant_id
        and audit[0].actor_id == seed.actor("finance-operator")
    )
    if response.status != 202:
        problem = f"{body.get('code')} {body.get('detail')}".lower().replace("_", " ")
        require(mixed and body.get("status") == response.status
                and re.search(r"\bcurrenc(?:y|ies)\b|幣別|混幣", problem) is not None,
                "unexpected rejection")
        # _run_command rolls back on DomainError and appends one denial audit separately.
        atomic = (command_audit and audit[0].outcome == "denied"
                  and after.audit_events[:-1] == before.audit_events
                  and replace(after, audit_events=before.audit_events) == before)
        return not atomic

    require(run is not None and run.dry_run is dry_run
            and sorted(run.included_schedule_ids) == sorted(expected_ids)
            and run.entry_count == body["entry_count"] == 2 and not run.exception_schedule_ids
            and run.exception_count == body["exception_count"] == 0,
            "both eligible schedules must be included in the returned run")
    if mixed:
        return True
    require(
        run.status == body["state"] == ("calculated" if dry_run else "review_pending")
        and run.recognized_untaxed_total == 2000 and run.currency == currencies[0]
        and body["recognized_untaxed_total"] == money("2000", currencies[0])
        and body["deferred_remaining"]["currency"] == currencies[0]
        and delta["revenue_runs"] == delta["run_keys"] == delta["idempotency"] == 1
        and delta["recognitions"] == delta["journals"] == delta["outbox"] == 0
        and command_audit and audit[0].outcome == "success",
        "single-currency control failed",
    )
    return False


def run_cases(controls_only: bool) -> int:
    pairs = [("TWD", "TWD"), ("USD", "USD")]
    if not controls_only:
        pairs.append(("TWD", "USD"))
    violations = 0
    for currencies in pairs:
        runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
        plugin.register(runtime)
        with TestClient(create_app(runtime)) as client:
            seed = Seeder(client, existing_world(runtime))
            original = fixture(seed, currencies)
            orders = [original]
            if currencies[0] != currencies[1]:
                # Keep both real schedule IDs, amounts and every linked record identical.
                orders.append(replace(original, service_schedules=dict(reversed(original.service_schedules.items()))))
            for dry_run in (False, True):
                for order in orders:
                    violations += probe(seed, order, dry_run)
    print(json.dumps({"controls_only": controls_only, "violations": violations}))
    return 1 if violations else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--controls-only", action="store_true", help="run the two single-currency pairs only")
    args = parser.parse_args()
    try:
        return run_cases(args.controls_only)
    except Exception as exc:
        message = str(exc).partition("\n")[0]
        print(f"INCONCLUSIVE {type(exc).__name__}: {message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
