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


def _review(seed, run, *, decision="approve", expect=200, etag=None):
    return seed.call("finance-checker", "POST", f"{RUNS}/{run.body['id']}/approval", {
        "decision": decision, "calculation_manifest_sha256": run.body["calculation_manifest_sha256"],
        "reason_code": "schedule_review", "review_evidence_id": seed.asset("synthetic review").asset_id,
    }, etag=etag or run.etag, expect=(expect,))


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


@pytest.mark.parametrize("currency", ["TWD", "USD"])
def test_single_currency_posts_only_reviewed_schedules_once(finance, currency):
    seed, repo = finance
    _pay(seed, currency, JAN)
    _pay(seed, currency, JAN)
    tenant = seed.world.tenant_id
    original = repo.snapshot()
    ids = [s.id for s in original.service_schedules.values()]
    assert len(ids) == 2
    seed.call("finance-checker", "POST", RUNS, PERIOD, expect=(403,))
    trial = seed.call("finance-operator", "POST", RUNS, {**PERIOD, "dry_run": True}, expect=(202,))
    assert trial.body["state"] == "calculated"
    assert _review(seed, trial, expect=409).body["code"] == "dry_run_cannot_be_approved"
    headers = {"Idempotency-Key": str(uuid4())}
    run = seed.call("finance-operator", "POST", RUNS, PERIOD, headers=headers, expect=(202,))
    assert run.body["state"] == "review_pending"
    prepared = repo.snapshot()
    for result in (trial, run):
        assert result.body["recognized_untaxed_total"] == money("2000", currency)
        # Tax is collected for the authority, so it is never part of the deferred revenue (G23).
        assert result.body["deferred_remaining"] == money("0", currency)
        assert result.body["entry_count"] == 2 and result.body["exception_count"] == 0
        assert prepared.revenue_runs[tenant, result.body["id"]].included_schedule_ids == ids
    assert prepared.outbox == original.outbox
    assert not prepared.revenue_recognitions and not prepared.journals

    # A late payment affects a new cutoff, never the original receipt or the reviewed set.
    _pay(seed, "USD" if currency == "TWD" else "TWD", JAN)
    late = repo.snapshot()
    assert seed.call("finance-operator", "POST", RUNS, PERIOD, headers=headers, expect=(202,)).body == run.body
    assert repo.snapshot() == late
    assert seed.call("finance-operator", "POST", RUNS, PERIOD, expect=(202,)).body == run.body
    reused = repo.snapshot()
    assert len(reused.revenue_runs) == len(reused.revenue_run_key_index) == 2
    conflict = seed.call("finance-operator", "POST", RUNS, {**PERIOD, "cutoff_at": "2026-02-02T00:00:00Z"},
                         expect=(409,))
    assert conflict.body["code"] == "revenue_run_mixed_currency"
    _only_denial(reused, repo.snapshot(), seed, conflict, "run_revenue_recognition", "finance-operator")
    path = f"{RUNS}/{run.body['id']}"
    review = seed.call("finance-checker", "GET", path)
    assert review.body["calculation_manifest_sha256"] == run.body["calculation_manifest_sha256"]
    assert _review(seed, review, expect=412, etag='"2"').body["code"] == "stale_version"
    posted = _review(seed, review)
    assert posted.body["state"] == "posted" and posted.body["version"] == 2
    assert posted.body.items() <= seed.call("finance-checker", "GET", path).body.items()
    state = repo.snapshot()
    assert len(state.revenue_recognitions) == len(state.recognition_key_index) == 2
    assert {r.schedule_id for r in state.revenue_recognitions.values()} == set(ids)
    for row in state.revenue_recognitions.values():
        assert row.run_id == run.body["id"] and row.currency == currency and row.untaxed_amount == 1000
    journal, = state.journals.values()
    assert posted.body["journal_ids"] == [journal.id] and journal.source_id == run.body["id"]
    assert journal.currency == currency and journal.prepared_by != journal.approved_by
    assert sum(line.debit for line in journal.lines) == sum(line.credit for line in journal.lines) == 2000
    events = [v for k, v in state.outbox.items() if k not in late.outbox]
    assert len(events) == 2 and all(e.event_type == "finance.revenue_recognized" for e in events)
    assert {e.aggregate_id for e in events} == {r.id for r in state.revenue_recognitions.values()}
    assert all(e.payload["posted_journal_id"] == journal.id for e in events)
    assert seed.call("finance-operator", "POST", RUNS, PERIOD, headers=headers, expect=(202,)).body == run.body
    assert repo.snapshot() == state


def test_denied_key_recovers_after_posting_one_period(finance):
    seed, repo = finance
    _pay(seed, "TWD", JAN)
    _pay(seed, "USD", FEB)
    combined = {**PERIOD, "period_end": FEB[1], "cutoff_at": "2026-03-01T00:00:00Z"}
    headers = {"Idempotency-Key": str(uuid4())}
    denied = seed.call("finance-operator", "POST", RUNS, combined, headers=headers, expect=(409,))
    assert denied.body["code"] == "revenue_run_mixed_currency"
    january = seed.call("finance-operator", "POST", RUNS, PERIOD, expect=(202,))
    assert january.body["recognized_untaxed_total"] == money("1000", "TWD")
    assert _review(seed, january).body["state"] == "posted"
    remaining = seed.call("finance-operator", "POST", RUNS, combined, headers=headers, expect=(202,))
    assert remaining.body["recognized_untaxed_total"] == money("1000", "USD")
    assert _review(seed, remaining).body["state"] == "posted"
    state = repo.snapshot()
    assert len(state.revenue_runs) == len(state.revenue_recognitions) == len(state.journals) == 2
    assert {j.currency for j in state.journals.values()} == {"TWD", "USD"}
    assert any(a.correlation_id == denied.body["correlation_id"] and a.outcome == "denied" for a in state.audit_events)


def test_zero_schedule_has_currency_even_when_total_is_zero(finance):
    seed, repo = finance
    _pay(seed, "USD", FREE_JAN, FEB)
    zero = seed.call("finance-operator", "POST", RUNS, {**PERIOD, "dry_run": True}, expect=(202,))
    assert zero.body["entry_count"] == 1 and zero.body["recognized_untaxed_total"] == money("0", "USD")
    _pay(seed, "TWD", JAN)
    before = repo.snapshot()
    mixed = seed.call("finance-operator", "POST", RUNS, PERIOD, expect=(409,))
    assert mixed.body["code"] == "revenue_run_mixed_currency"
    _only_denial(before, repo.snapshot(), seed, mixed, "run_revenue_recognition", "finance-operator")
    empty = seed.call("finance-operator", "POST", RUNS, {**PERIOD, "cutoff_at": "2025-12-31T00:00:00Z"})
    assert empty.body["entry_count"] == 0
    assert empty.body["recognized_untaxed_total"] == empty.body["deferred_remaining"] == money("0", "TWD")


@pytest.mark.parametrize("operation", ["run_revenue_recognition", "approve_revenue_run"])
def test_existing_mixed_batch_cannot_be_resubmitted_or_posted(finance, operation):
    seed, repo = finance
    _pay(seed, "TWD", JAN)
    _pay(seed, "TWD", JAN)
    pending = seed.call("finance-operator", "POST", RUNS, PERIOD, expect=(202,))
    # Only this legacy-state fixture changes a stored source after preparation.
    before = repo.snapshot()
    second = list(before.service_schedules.values())[1]
    second.currency = "USD"
    repo.replace_for_test(before)
    if operation == "run_revenue_recognition":
        actor = "finance-operator"
        result = seed.call(actor, "POST", RUNS, PERIOD, expect=(409,))
    else:
        actor = "finance-checker"
        result = _review(seed, pending, expect=409)
    assert result.body["code"] == "revenue_run_mixed_currency"
    _only_denial(before, repo.snapshot(), seed, result, operation, actor)
    current = seed.call("finance-checker", "GET", f"{RUNS}/{pending.body['id']}")
    assert current.body["state"] == "review_pending" and current.etag == pending.etag
    assert _review(seed, current, decision="reject").body["state"] == "failed"
    state = repo.snapshot()
    assert not state.journals and not state.revenue_recognitions and state.outbox == before.outbox


def _hold_unearned_line(seed, invoice, payment_id):
    line = invoice["lines"][-1]
    amount = line["untaxed_service_amount"]
    body = {
        "customer_id": invoice["customer_id"], "contract_id": invoice["contract_id"],
        "original_payment_id": payment_id, "reason_code": "synthetic_refund_review",
        "requested_amount": amount, "calculation_policy_version": "synthetic-refund-v1",
        "customer_request_evidence_id": seed.asset(f"synthetic refund {payment_id}").asset_id,
        "allocations": [{
            "invoice_line_ref": line["invoice_line_id"], "recognition_id": None, "unearned_amount": amount,
            "earned_reversal_amount": money("0", amount["currency"]),
            "tax_adjustment_amount": money("0", amount["currency"]),
        }],
    }
    preview = seed.call("finance-operator", "POST", "/finance/refunds/preview", body, expect=(200,))
    seed.call("finance-operator", "POST", "/finance/refunds",
              {**body, "preview_sha256": preview.body["preview_sha256"]}, expect=(201,))


def test_refund_holds_filter_before_currency_check_and_block_stale_approval(finance):
    seed, repo = finance
    twd, payment = _pay(seed, "TWD", JAN)
    pending = seed.call("finance-operator", "POST", RUNS, PERIOD, expect=(202,))
    _hold_unearned_line(seed, twd, payment)
    before = repo.snapshot()
    stale = _review(seed, pending, expect=409)
    assert stale.body["code"] == "revenue_refund_balance_stale"
    _only_denial(before, repo.snapshot(), seed, stale, "approve_revenue_run", "finance-checker")

    usd, payment = _pay(seed, "USD", JAN, FEB)
    _hold_unearned_line(seed, usd, payment)
    # TWD is fully reserved. USD has exactly 1000 available after the February hold.
    result = seed.call("finance-operator", "POST", RUNS, {**PERIOD, "dry_run": True}, expect=(202,))
    assert result.body["recognized_untaxed_total"] == money("1000", "USD")
    assert result.body["deferred_remaining"] == money("0", "USD")
    state = repo.snapshot()
    run = state.revenue_runs[seed.world.tenant_id, result.body["id"]]
    included, = run.included_schedule_ids
    excluded, = run.exception_schedule_ids
    assert state.service_schedules[seed.world.tenant_id, included].invoice_id == usd["id"]
    assert state.service_schedules[seed.world.tenant_id, excluded].invoice_id == twd["id"]
    assert not state.revenue_recognitions and not state.journals


def test_posting_respects_reserved_future_period(finance):
    seed, repo = finance
    invoice, payment = _pay(seed, "USD", JAN, FEB)
    _hold_unearned_line(seed, invoice, payment)
    january = seed.call("finance-operator", "POST", RUNS, PERIOD, expect=(202,))
    assert january.body["deferred_remaining"] == money("0", "USD")
    assert _review(seed, january).body["state"] == "posted"
    february = seed.call("finance-operator", "POST", RUNS, {
        **PERIOD, "period_start": FEB[0], "period_end": FEB[1], "cutoff_at": "2026-03-01T00:00:00Z",
    }, expect=(202,))
    assert february.body["entry_count"] == 0 and february.body["exception_count"] == 1
    assert _review(seed, february, expect=409).body["code"] == "run_has_unresolved_exceptions"
    state = repo.snapshot()
    row, = state.revenue_recognitions.values()
    assert row.run_id == january.body["id"] and row.untaxed_amount == 1000 and row.currency == "USD"
    assert len(state.journals) == 1
