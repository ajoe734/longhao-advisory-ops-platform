"""Two earned refunds through authenticated M14 commands, relay and M12 approval."""
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "apps/api/src"), str(ROOT)]

from longhao_platform import synthetic_seed as seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.finance_control.ports import RefundProviderResult
from qa.test_ux_v4_finance import confirmed_callback, money, refund_body, send_callback


@pytest.fixture
def account(monkeypatch):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=True))
    with TestClient(create_app(runtime)) as client:
        demo = seed.Seeder(client, existing_world(runtime))
        config = seed.seed_configuration(demo)
        business = seed.seed_business_configuration(demo)
        customer = seed.onboard_customer(demo, config, "member-a", "合成甲", "+886900000101", salesperson="sales")
        seed.assign_owner(demo, customer["customer_id"], "sales")
        # Use four service weeks even across month-end. Cover both confirmed
        # refunds (500 + 300) and the intervening 100 TWD attempt.
        contract = demo.call("contract-operator", "GET", f"/contracts/{customer['contract_id']}").body
        service, = [row for row in contract["services"] if row["contract_service_id"] == customer["contract_service_id"]]
        start = datetime.fromisoformat(service["service_period_start"]).date()
        service_end = datetime.fromisoformat(service["service_period_end"]).date()
        end = start + timedelta(days=28)
        with monkeypatch.context() as period:
            period.setattr(seed, "_month", lambda now: (start.isoformat(), end.isoformat()))
            month = seed.close_month(demo, business)
        recognition, = demo.world.modules["M14"].repository.snapshot().revenue_recognitions.values()
        assert (recognition.period_start, recognition.period_end) == (start, end)
        assert recognition.untaxed_amount == Decimal("34285.71") * 28 // (service_end - start).days == Decimal("2630")
        yield demo, customer, month


def acknowledge(demo, batch_id, entries):
    path = f"/commissions/payout-batches/{batch_id}"
    batch = demo.call("payroll-operator", "GET", path)
    approved = demo.call("commission-approver", "POST", path + "/approval", {
        "decision": "approve", "reason_code": "synthetic_review",
    }, etag=batch.etag)
    demo.call("payroll-adapter", "POST", path + "/acknowledgement", {
        "event_id": str(uuid4()), "external_batch_ref": "synthetic-payroll",
        "control_sha256": approved.body["control_sha256"], "status": "accepted",
        "accepted_entry_ids": list(entries), "rejected_entry_ids": [],
        "acknowledgement_evidence_id": demo.asset("synthetic payroll receipt").asset_id,
    }, expect=(202,))


def effects(demo, *, include_refunds=True):
    """Exclude command receipts and access audits, which may grow on denial."""
    f = demo.world.modules["M14"].repository.snapshot()
    c = demo.world.modules["M12"].repository.snapshot()
    return (f.refunds if include_refunds else None, f.payments, f.revenue_recognitions, f.journals, f.outbox,
            c.entries, c.payout_lines, c.payout_batches, c.pending_adjustment_drafts,
            c.adjustments, c.outbox, f.commission_adjustment_receipts)


def submit(demo, customer, recognition_id, amount, *, fail=False):
    provider = demo.service("M14", "refund_provider")
    assert provider.is_fake
    before = effects(demo, include_refunds=False)
    body = refund_body(demo, customer, amount, recognition=recognition_id, earned=amount)
    preview = demo.call("finance-operator", "POST", "/finance/refunds/preview", body)
    refund = demo.call("finance-operator", "POST", "/finance/refunds",
                       {**body, "preview_sha256": preview.body["preview_sha256"]}, expect=(201,))
    rid = refund.body["id"]
    path = f"/finance/refunds/{rid}"
    approved = demo.call("finance-checker", "POST", path + "/approval", {
        "decision": "approve", "reason_code": "verified",
        "evidence_asset_ids": [demo.asset(f"review {rid}").asset_id],
    }, etag=refund.etag)
    key = f"fake-{rid}"
    provider.register(key, RefundProviderResult("failed", None, demo.now) if fail else "timeout")
    command = {"approval_record_id": rid, "original_payment_id": customer["payment_id"],
               "provider_idempotency_key": key, "last_provider_status": "not_submitted"}
    execution = path + "/execution"
    repo = demo.world.modules["M14"].repository
    saved = repo.snapshot().refunds
    demo.call("finance-operator", "POST", execution, command, etag=approved.etag, expect=(403,))
    stale = demo.call("refund-service", "POST", execution, command, etag=refund.etag, expect=(412,))
    assert stale.body["code"] == "stale_version"
    assert key not in provider.submit_calls and repo.snapshot().refunds == saved
    assert effects(demo, include_refunds=False) == before

    headers = {"Idempotency-Key": f"execute-{rid}"}
    result = demo.call("refund-service", "POST", execution, command, etag=approved.etag,
                       headers=headers, expect=(202,))
    assert result.body["state"] == ("failed" if fail else "reconciliation_required")
    saved = repo.snapshot().refunds
    replay = demo.call("refund-service", "POST", execution, command, etag=approved.etag,
                       headers=headers, expect=(202,))
    assert replay.body == result.body and repo.snapshot().refunds == saved
    assert provider.submit_calls.count(key) == 1
    demo.call("commission-operator", "GET", f"/commissions/refunds/{rid}/trace", expect=(404,))
    assert effects(demo, include_refunds=False) == before
    return rid, (execution, command, approved.etag, headers, result.body)


def approve_adjustments(demo, event, impact, entries, amount, paid):
    rid = event["payload"]["refund_id"]
    path = f"/commissions/refunds/{rid}/trace"
    trace = demo.call("commission-operator", "GET", path).body
    assert trace["allocation_snapshot_id"] == impact["allocation_snapshot_id"] == event["payload"]["allocation_snapshot_id"]
    assert sorted(row["original_entry_id"] for row in trace["items"]) == sorted(entries)
    for row in trace["items"]:
        entry = entries[row["original_entry_id"]]
        assert row["adjustment"] is None
        assert row["original_run_id"] == entry.run_id and row["recognition_id"] == entry.recognition_id
        assert row["original_recipient_id"] == entry.beneficiary_actor_id
        assert row["refund_earned_reversal"] == money(amount)
        # Synthetic approved policy: 10% pool, first-year assisted split 30/70.
        offset = -amount * (3 if entry.beneficiary_type == "marketing" else 7) // 100
        assert row["proposed_adjustment"] == money(offset)
        command = {"original_entry_id": entry.id, "refund_id": rid,
                   "attributable_recognition_id": entry.recognition_id, "adjustment_amount": money(offset),
                   "reason_code": "verified_reversal", "evidence_asset_id": impact["provider_receipt_asset_id"]}
        headers = {"Idempotency-Key": f"adjust-{uuid4()}"}
        args = ("commission-operator", "POST", "/commissions/adjustments", command)
        before = effects(demo)
        demo.call("finance-operator", *args[1:], expect=(403,))
        assert effects(demo) == before
        result = demo.call(*args, headers=headers, expect=(201,)).body
        assert result["payroll_offset_allowed"] is (not paid)
        assert result["original_recipient_id"] == entry.beneficiary_actor_id
        saved = effects(demo)
        assert demo.call(*args, headers=headers, expect=(201,)).body == result
        assert effects(demo) == saved


@pytest.mark.parametrize("paid", [False, True], ids=["unpaid", "paid"])
def test_two_partial_refunds(account, paid):
    demo, customer, month = account
    tenant = demo.world.tenant_id
    finance = demo.world.modules["M14"].repository
    bonus = demo.world.modules["M12"]
    assert finance.is_fake and bonus.repository.is_fake
    initial = bonus.repository.snapshot()
    entries = {e.id: e for e in initial.entries.values() if e.award_amount > 0}
    assert len(entries) == 2
    assert {e.beneficiary_type for e in entries.values()} == {"marketing", "sales"}
    if paid:
        acknowledge(demo, month["payout_batch_id"], entries)
    original = bonus.repository.snapshot()
    assert {line.entry_id for line in original.payout_lines.values()} == entries.keys()
    assert all(line.accepted is (True if paid else None) for line in original.payout_lines.values())
    run = original.runs[tenant, month["commission_run_id"]]
    policy = original.policies[tenant, run.policy_id]
    assert policy.state == run.state == "approved" and policy.policy_version == 1
    assert policy.effective_from <= run.revenue_cutoff_at and policy.effective_until is None
    start = finance.snapshot()
    recognition, = start.revenue_recognitions.values()
    assert recognition.contract_id == customer["contract_id"]
    assert recognition.policy_version == policy.recognition_policy_version
    for entry in entries.values():
        assert entry.run_id == run.id and entry.recognition_id == recognition.id
        assert entry.currency == recognition.currency == "TWD"
        assert entry.calculation_snapshot["contract_id"] == customer["contract_id"]
        assert entry.calculation_snapshot["policy_id"] == policy.id
        assert entry.beneficiary_actor_id

    confirmed = {}
    deliveries = []
    for amount in (500, 300):
        if confirmed:
            failed, _ = submit(demo, customer, recognition.id, 100, fail=True)
            assert finance.snapshot().refunds[tenant, failed].status == "failed"
        rid, execution = submit(demo, customer, recognition.id, amount)
        callback, receipt = confirmed_callback(demo, rid, amount)
        assert send_callback(demo, callback)["status"] == "accepted"
        confirmed[rid] = amount
        impact = demo.call("finance-checker", "GET", f"/finance/refunds/{rid}/impact").body
        assert impact["refund"]["state"] == "accounting_adjusted"
        assert impact["provider_receipt_asset_id"] == receipt
        cumulative = sum(confirmed.values())
        assert impact["source"]["earned_reversed"] == money(cumulative)
        state = finance.snapshot()
        journals = [j for j in state.journals.values() if j.source_type == "refund"]
        assert len(journals) == len(confirmed)
        assert {j.source_id for j in journals} == confirmed.keys()
        for journal in journals:
            value = confirmed[journal.source_id]
            assert journal.currency == "TWD" and journal.status == "posted"
            assert [(line.account_code, line.debit, line.credit) for line in journal.lines] == [
                ("service_revenue", value, 0), ("cash_refunded", 0, value)]
        events = [e for e in state.outbox.values() if e.event_type == "finance.refund_confirmed"]
        assert sorted(e.payload["refund_id"] for e in events) == sorted(confirmed)
        event, = [e for e in demo.world.events if e["event_type"] == "finance.refund_confirmed"
                  and e["payload"]["refund_id"] == rid]
        assert event["payload"]["contract_id"] == customer["contract_id"]
        assert event["payload"]["original_payment_id"] == customer["payment_id"]
        approve_adjustments(demo, event, impact, entries, amount, paid)

        saved = effects(demo)
        deliveries.append((execution, callback, event))
        for (path, body, etag, headers, response), old_callback, envelope in deliveries:
            replay = demo.call("refund-service", "POST", path, body, etag=etag, headers=headers, expect=(202,))
            assert replay.body == response
            assert send_callback(demo, old_callback)["status"] == "duplicate"
            assert bonus.consumer.consume(envelope).status == "duplicate"
        assert effects(demo) == saved
        current = bonus.repository.snapshot()
        assert current.entries == initial.entries and current.policies == initial.policies
        assert current.payout_lines == original.payout_lines
        assert current.payout_batches == original.payout_batches
        assert finance.snapshot().revenue_recognitions == start.revenue_recognitions
        assert len(current.adjustments) == len(confirmed) * len(entries)
        recorded = [e.payload["adjustment_id"] for e in current.outbox.values()
                    if e.event_type == "commission.adjustment_recorded"]
        assert sorted(recorded) == sorted(a.id for a in current.adjustments.values())
        for entry in entries.values():
            rows = [a for a in current.adjustments.values() if a.original_entry_id == entry.id]
            assert sorted(a.refund_id for a in rows) == sorted(confirmed)
            for adjustment in rows:
                assert adjustment.currency == "TWD" and adjustment.prepared_by != adjustment.approved_by
                assert adjustment.original_recipient_id == entry.beneficiary_actor_id
                assert adjustment.recovery_method == ("manual_review" if paid else "ledger_offset")
            share = Decimal("0.03" if entry.beneficiary_type == "marketing" else "0.07")
            assert sum(a.amount for a in rows) == -cumulative * share
            net = demo.service("M12", "service")._payable_entry_amount(current, entry)
            assert net == entry.award_amount - (0 if paid else cumulative * share)

    assert len(confirmed) == 2 and sum(confirmed.values()) == 800
    assert len(demo.service("M14", "refund_provider").submit_calls) == 3
