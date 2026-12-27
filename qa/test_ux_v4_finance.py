"""UC-15/16 product entrypoints with M14, M02 and M12 in one synthetic world."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import ROOT, PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.finance_control.ports import SettlementLine


def money(amount):
    return {"amount": str(amount), "currency": "TWD"}


class TwoTenantAuthenticator(SyntheticAuthenticator):
    def authenticate(self, request):
        if request.headers.get("authorization") == "Bearer synthetic-other-finance":
            original = super().authenticate(replace(request, headers={"authorization": "Bearer synthetic-finance-operator"}))
            return replace(original, tenant_id=uuid4())
        return super().authenticate(request)


def earned_refund_window():
    """Use four service weeks for synthetic earned refunds, even on the last day of a month.

    Only the input period changes. Exercise the real recognition, approval and
    commission handlers with the same payment, refund amount and current cutoff.
    """
    def window(now):
        start = now.date()
        return start.isoformat(), (start + timedelta(days=28)).isoformat()

    return patch.object(synthetic_seed, "_month", window)


@pytest.mark.parametrize("day", ["2024-02-29", "2025-02-28", "2026-12-31", "2027-01-01", "2027-04-30"])
def test_earned_refund_window_restores_calendar_close_after_interruption(day):
    now = datetime.fromisoformat(day).replace(tzinfo=UTC)
    original = synthetic_seed._month
    with pytest.raises(RuntimeError, match="interrupted"), earned_refund_window():
        assert synthetic_seed._month(now) == (day, (now.date() + timedelta(days=28)).isoformat())
        raise RuntimeError("interrupted")
    assert synthetic_seed._month is original
    assert synthetic_seed._month(now)[0] == now.date().replace(day=1).isoformat()


@pytest.fixture(scope="module")
def platform():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=TwoTenantAuthenticator())
    app = create_app(runtime)
    with TestClient(app) as client:
        demo = synthetic_seed.Seeder(client, existing_world(runtime))
        with earned_refund_window():
            summary = synthetic_seed.seed_app(app, runtime)
        yield demo, summary


@pytest.fixture(scope="module")
def validator():
    return Draft202012Validator(yaml.safe_load((ROOT / "api/openapi.yaml").read_text()), format_checker=FormatChecker())


def validate(validator, name, body):
    validator.evolve(schema={"$ref": f"#/components/schemas/{name}"}).validate(body)


def refund_body(demo, entry, total, *, recognition=None, unearned=0, earned=0, tax=0):
    evidence = demo.asset(f"synthetic refund request {uuid4()}")
    return {
        "customer_id": entry["customer_id"], "contract_id": entry["contract_id"],
        "original_payment_id": entry["payment_id"], "reason_code": "synthetic_refund_review",
        "requested_amount": money(total), "calculation_policy_version": "synthetic-finance-ux4",
        "customer_request_evidence_id": evidence.asset_id,
        "allocations": [{"invoice_line_ref": entry["invoice_line_id"], "recognition_id": recognition,
                         "unearned_amount": money(unearned), "earned_reversal_amount": money(earned),
                         "tax_adjustment_amount": money(tax)}],
    }


def approve_and_send(demo, body):
    preview = demo.call("finance-operator", "POST", "/finance/refunds/preview", body).body
    refund = demo.call("finance-operator", "POST", "/finance/refunds", {**body, "preview_sha256": preview["preview_sha256"]})
    identifier = refund.body["id"]
    path = f"/finance/refunds/{identifier}"
    provider = demo.service("M14", "refund_provider")
    provider_key = f"ux4-finance-{identifier}"
    provider.register(provider_key, "timeout")
    approval_evidence = demo.asset(f"synthetic refund review {identifier}")
    approved = demo.call("finance-checker", "POST", path + "/approval", {
        "decision": "approve", "reason_code": "synthetic_checker_review",
        "evidence_asset_ids": [approval_evidence.asset_id],
    }, etag=refund.etag)
    assert approved.body["state"] == "approved"
    service_view = demo.call("refund-service", "GET", path)
    assert service_view.body["allowed_actions"] == ["execute_refund"] and service_view.etag == approved.etag
    assert "execute_refund" not in demo.call("finance-operator", "GET", path).body["allowed_actions"]
    assert provider_key not in provider.submit_calls
    approved_trace = demo.call("finance-checker", "GET", path + "/impact").body
    assert approved_trace["journal"] is None
    assert approved_trace["approval_evidence_asset_ids"] == [approval_evidence.asset_id]
    execution = {"approval_record_id": identifier, "original_payment_id": body["original_payment_id"],
                 "provider_idempotency_key": provider_key, "last_provider_status": "not_submitted"}
    pending = demo.call("refund-service", "POST", path + "/execution", execution, etag=approved.etag)
    assert pending.body["state"] == "reconciliation_required"
    assert demo.call("finance-operator", "GET", path + "/impact").body["journal"] is None

    # Existing M14 recovery semantics query the original key before another submission.
    checked = demo.call("refund-service", "POST", path + "/execution",
                        {**execution, "last_provider_status": "confirmed_absent"}, etag=pending.etag)
    assert checked.body["state"] == "reconciliation_required"
    assert provider.submit_calls.count(provider_key) == 1
    return path, identifier, provider_key


def confirmed_callback(demo, refund_id, amount):
    evidence = demo.asset(f"synthetic external refund receipt {refund_id}")
    body = {
        "event_id": str(uuid4()), "refund_id": refund_id, "provider_refund_ref": f"synthetic-refund-{refund_id}",
        "status": "confirmed", "amount": money(amount), "provider_occurred_at": synthetic_seed.iso(demo.now),
        "evidence_asset_id": evidence.asset_id,
    }
    return body, evidence.asset_id


def send_callback(demo, body):
    return demo.call("payment-adapter", "POST", "/webhooks/refunds", body,
                     headers=demo.webhook_headers("payment-provider-01")).body


def test_uc15_original_receivable_bank_fees_and_close(platform, validator):
    demo, seed = platform
    entry = seed["customers"][0]
    trace = demo.call("finance-operator", "GET", f"/finance/payments/{entry['payment_id']}/trace").body
    validate(validator, "FinancePaymentTrace", trace)
    assert trace["invoice"]["id"] == entry["invoice_id"] and trace["invoice"]["contract_id"] == entry["contract_id"]
    assert trace["payment_evidence_asset_id"] and trace["provider_transaction_ref"]
    statement = trace["settlements"][0]["statement_line"]
    assert statement["import_id"] == seed["finance"]["settlement_import_id"] and statement["bank_line_ref"] == "bank-line-0001"
    assert Decimal(statement["gross"]["amount"]) - Decimal(statement["fee"]["amount"]) == Decimal(statement["net"]["amount"])
    assert trace["recognitions"][0]["run_id"] == seed["month_close"]["revenue_run_id"]

    item = next(row for row in demo.call("finance-operator", "GET", "/finance/reconciliation-items").body["items"]
                if row["difference_type"] == "unmatched_settlement")
    path = f"/finance/reconciliation-items/{item['id']}"
    source = demo.call("finance-checker", "GET", path + "/source")
    validate(validator, "FinanceReconciliationSource", source.body)
    assert source.body["statement_line"]["provider_transaction_ref"] == "ptx-unknown01"
    assert source.body["original_payment"] is None
    assert source.body["statement_line"]["bank_line_ref"] == "bank-line-0002"
    assert any(row["state"] == "blocked" for row in demo.call("finance-checker", "GET", "/finance/period-closes").body["items"])
    missing = demo.client.get(f"/api/v1{path}/source", headers={"Authorization": "Bearer synthetic-other-finance"})
    assert missing.status_code == 404
    demo.call("sales", "GET", path + "/source", expect=(403,))
    evidence = demo.asset("synthetic timing difference evidence")
    resolved = demo.call("finance-checker", "POST", path + "/resolution", {
        "decision": "accept_timing", "reason_code": "synthetic_bank_period_confirmed", "evidence_asset_id": evidence.asset_id,
    }, etag=source.etag)
    assert resolved.body["state"] == "resolved"
    reviewed_source = demo.call("finance-checker", "GET", path + "/source").body
    assert reviewed_source["resolution_evidence_asset_id"] == evidence.asset_id
    assert any(row["state"] == "export_pending" for row in demo.call("finance-checker", "GET", "/finance/period-closes").body["items"])



@pytest.fixture
def paid_customer():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        demo = synthetic_seed.Seeder(client, existing_world(runtime))
        configuration = synthetic_seed.seed_configuration(demo)
        entry = synthetic_seed.onboard_customer(demo, configuration, "member-a", "合成銀行覆核會員", "+886900000192")
        yield demo, entry


def test_uc15_settlement_control_totals_and_reviewed_link(paid_customer, validator):
    demo, entry = paid_customer
    payment_path = f"/finance/payments/{entry['payment_id']}/trace"
    original = demo.call("finance-operator", "GET", payment_path).body
    gross = Decimal(original["original_payment"]["amount"])
    fee = Decimal("10")
    statement = demo.asset("synthetic settlement requiring manual match")
    ref = f"unlinked-{statement.asset_id}"
    line = SettlementLine(ref, gross, fee, gross - fee, "TWD", "bank-review-line")
    demo.service("M14", "statements").register(demo.world.tenant_id, statement.asset_id, statement.sha256, [line])
    request = {
        "provider": original["provider"], "batch_ref": f"review-{statement.asset_id}",
        "settlement_date": demo.now.date().isoformat(), "statement_asset_id": statement.asset_id,
        "statement_sha256": statement.sha256, "declared_gross": money(gross), "declared_fee": money(fee),
        "declared_net": money(gross - fee), "declared_count": 1, "format_version": "settlement-csv-v1",
    }
    rejected = demo.call("finance-operator", "POST", "/finance/settlement-imports",
                         {**request, "declared_fee": money(fee + 1)}).body
    assert rejected["state"] == "rejected"
    imported = demo.call("finance-operator", "POST", "/finance/settlement-imports", request).body
    assert imported["state"] == "exceptions"
    pending = None
    for item in demo.call("finance-operator", "GET", "/finance/reconciliation-items").body["items"]:
        path = f"/finance/reconciliation-items/{item['id']}"
        source = demo.call("finance-checker", "GET", path + "/source")
        if source.body["statement_line"] and source.body["statement_line"]["provider_transaction_ref"] == ref:
            pending = path, source
            break
    assert pending is not None
    path, source = pending
    assert source.body["original_payment"] is None
    approval = {"decision": "match", "payment_id": entry["payment_id"], "reason_code": "synthetic_reviewed_trace",
                "evidence_asset_id": demo.asset("synthetic bank linkage evidence").asset_id}
    demo.call("finance-operator", "POST", path + "/resolution", approval, etag=source.etag, expect=(403,))
    demo.call("finance-checker", "POST", path + "/resolution", approval, etag=source.etag)
    reviewed = demo.call("finance-checker", "GET", path + "/source").body
    validate(validator, "FinanceReconciliationSource", reviewed)
    assert reviewed["item"]["state"] == "resolved"
    linked = demo.call("finance-operator", "GET", payment_path).body
    settlements = [row for row in linked["settlements"] if row["bank_line_ref"] == line.bank_line_ref]
    assert len(settlements) == 1 and settlements[0]["statement_line"]["statement_sha256"] == statement.sha256
    assert Decimal(settlements[0]["fee"]["amount"]) == fee


def test_uc16_earned_refund_reaches_original_commission_once(platform, validator):
    demo, seed = platform
    entry = seed["customers"][0]
    payment_path = f"/finance/payments/{entry['payment_id']}/trace"
    source = demo.call("finance-operator", "GET", payment_path).body
    recognition = source["recognitions"][0]
    limit = Decimal(recognition["original_untaxed"]["amount"])
    assert limit >= 500
    excessive = refund_body(demo, entry, limit + 1, recognition=recognition["recognition_id"], earned=limit + 1)
    provider = demo.service("M14", "refund_provider")
    previous = list(provider.submit_calls)
    denied = demo.call("finance-operator", "POST", "/finance/refunds/preview", excessive, expect=(409,))
    assert denied.body["code"] == "refund_allocation_exceeds_source"
    assert demo.call("finance-operator", "GET", payment_path).body == source
    assert provider.submit_calls == previous
    body = refund_body(demo, entry, 500, recognition=recognition["recognition_id"], earned=500)
    preview = demo.call("finance-operator", "POST", "/finance/refunds/preview", body).body
    validate(validator, "FinanceRefundPreview", preview)
    assert preview["policy_status"] == "TBD" and preview["invoice_id"] == entry["invoice_id"]
    demo.call("finance-operator", "POST", "/finance/refunds/preview", {**body, "contract_id": str(uuid4())}, expect=(422,))
    demo.call("finance-operator", "POST", "/finance/refunds", {**body, "preview_sha256": "0" * 64}, expect=(409,))
    path, refund_id, provider_key = approve_and_send(demo, body)
    commission_path = f"/commissions/refunds/{refund_id}/trace"
    demo.call("commission-operator", "GET", commission_path, expect=(404,))
    callback, receipt_id = confirmed_callback(demo, refund_id, 500)
    assert send_callback(demo, callback)["status"] == "accepted"
    assert send_callback(demo, callback)["status"] == "duplicate"
    assert send_callback(demo, {**callback, "event_id": str(uuid4())})["status"] == "quarantined"
    assert demo.service("M14", "refund_provider").submit_calls.count(provider_key) == 1

    impact = demo.call("finance-checker", "GET", path + "/impact").body
    validate(validator, "FinanceRefundImpact", impact)
    assert impact["refund"]["state"] == "accounting_adjusted" and impact["provider_receipt_asset_id"] == receipt_id
    assert impact["journal"]["source_id"] == refund_id
    accounts = {row["account_code"]: row for row in impact["journal"]["lines"]}
    assert Decimal(accounts["service_revenue"]["debit"]["amount"]) == 500
    assert Decimal(accounts["cash_refunded"]["credit"]["amount"]) == 500
    assert Decimal(impact["source"]["earned_reversed"]["amount"]) == 500
    assert impact["source"]["payment_state"] == "paid"
    rows = demo.call("contract-operator", "GET", f"/customers/{entry['customer_id']}/entitlements").body["items"]
    assert rows[0]["state"] == "active"  # A partial refund does not invent termination.

    traced = demo.call("commission-operator", "GET", commission_path).body
    validate(validator, "FinanceRefundCommissionTrace", traced)
    assert traced["allocation_snapshot_id"] == impact["allocation_snapshot_id"]
    assert traced["items"] and {row["original_run_id"] for row in traced["items"]} == {seed["month_close"]["commission_run_id"]}
    assert {row["recognition_id"] for row in traced["items"]} == {recognition["recognition_id"]}
    adjustment_count = 0
    for row in traced["items"]:
        amount = Decimal(row["proposed_adjustment"]["amount"])
        if amount == 0:
            continue
        assert amount < 0
        request = {"original_entry_id": row["original_entry_id"], "refund_id": refund_id,
                   "attributable_recognition_id": row["recognition_id"], "adjustment_amount": money(amount),
                   "reason_code": "synthetic_verified_reversal", "evidence_asset_id": receipt_id}
        demo.call("commission-operator", "POST", "/commissions/adjustments",
                  {**request, "adjustment_amount": money(amount - 1)}, expect=(422,))
        first = demo.call("commission-operator", "POST", "/commissions/adjustments", request).body
        again = demo.call("commission-operator", "POST", "/commissions/adjustments", request).body
        assert first["id"] == again["id"] and first["original_recipient_id"] == row["original_recipient_id"]
        adjustment_count += 1
    posted = demo.call("finance-checker", "GET", commission_path).body
    assert sum(row["adjustment"] is not None for row in posted["items"]) == adjustment_count > 0
    assert len([event for event in demo.world.events if event["event_type"] == "finance.refund_confirmed"
                and event["payload"]["refund_id"] == refund_id]) == 1


def test_uc16_full_unearned_refund_removes_payment_condition(validator):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        demo = synthetic_seed.Seeder(client, existing_world(runtime))
        configuration = synthetic_seed.seed_configuration(demo)
        entry = synthetic_seed.onboard_customer(demo, configuration, "member-a", "合成全退會員", "+886900000191")
        trace = demo.call("finance-operator", "GET", f"/finance/payments/{entry['payment_id']}/trace").body
        invoice = trace["invoice"]
        unearned, tax = Decimal(invoice["untaxed_service_amount"]["amount"]), Decimal(invoice["tax_amount"]["amount"])
        assert not trace["recognitions"] and Decimal(trace["prepayment_remaining"]["amount"]) == unearned
        body = refund_body(demo, entry, unearned + tax, unearned=unearned, tax=tax)
        path, refund_id, provider_key = approve_and_send(demo, body)
        callback, _ = confirmed_callback(demo, refund_id, unearned + tax)
        assert send_callback(demo, callback)["status"] == "accepted"
        impact = demo.call("finance-operator", "GET", path + "/impact").body
        validate(validator, "FinanceRefundImpact", impact)
        assert impact["source"]["payment_state"] == "refunded"
        assert Decimal(impact["source"]["prepayment_remaining"]["amount"]) == 0
        assert Decimal(impact["source"]["earned_reversed"]["amount"]) == 0
        assert "unearned_prepayment_liability" in {line["account_code"] for line in impact["journal"]["lines"]}
        rows = demo.call("contract-operator", "GET", f"/customers/{entry['customer_id']}/entitlements").body["items"]
        assert rows[0]["state"] != "active"
        assert demo.service("M14", "refund_provider").submit_calls.count(provider_key) == 1
        commissions = demo.call("commission-operator", "GET", f"/commissions/refunds/{refund_id}/trace").body
        assert commissions["affected_recognition_ids"] == commissions["items"] == []
        assert not demo.world.failures


def test_uc15_16_catalog_contains_new_operations():
    ids = {"get_reconciliation_source", "get_payment_trace", "preview_refund", "get_refund_impact", "get_refund_commission_trace"}
    cases = json.loads((ROOT / "qa/test-catalog.json").read_text())["tests"]
    assert ids <= {op for case in cases if case["id"].startswith("UAT-UX4-FINANCE-") for op in case["operation_ids"]}


def test_uc16_refund_draft_has_a_normal_workspace_route():
    """The no-ID branch creates a refund from its original payment, so it needs a registered route."""
    screens = json.loads((ROOT / "apps/admin/src/registry.json").read_text())
    assert any(row == {
        "id": "UX4-15", "moduleId": "M14", "group": "營運與財會",
        "path": "/finance/refunds", "title": "退款案件",
    } for row in screens)

    screen_index = (ROOT / "apps/admin/src/screens/index.ts").read_text()
    finance_screen = (ROOT / "apps/admin/src/screens/finance.tsx").read_text()
    assert '"UX4-15": FinanceRefundScreen' in screen_index
    assert 'href: "#/finance/refunds", label: "退款案件"' in finance_screen
    assert '<FinanceWorkspaceNavigation current="refunds" />' in finance_screen
