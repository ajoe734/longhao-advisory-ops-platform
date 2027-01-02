"""UC-15-D and UC-15-G subflow behavior verification through formal HTTP entrypoints.

Business state changes strictly go through assembled FastAPI HTTP routes or
``world.tick()``. Repository snapshots are read-only observations and are never
mutated. All identities, revenue recognitions, conversions, policies, rates,
decay modes and provider callbacks use synthetic trial values (試算值／合成測試參數)
and do not represent company-approved production parameters.

Product gaps are marked ``@product_gap`` (strict xfail raising ``SpecGap``, a
subclass of ``AssertionError``) so setup failures always fail loudly instead of
being masked as expected failures.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sys
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
for _entry in (str(ROOT / "apps" / "api" / "src"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from fastapi.testclient import TestClient
import pytest

from longhao_platform import synthetic_seed as seed
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world


# Synthetic dual-role bearer tokens used only to exercise HTTP maker/checker
# segregation-of-duties checks with the exact same actor_id as the maker.
COMMISSION_MAKER_CHECKER_AUTH = "Bearer synthetic-commission-maker-checker"
PAYROLL_MAKER_CHECKER_AUTH = "Bearer synthetic-payroll-maker-checker"

# Synthetic trial policy values (試算值，非公司正式核定參數).
TRIAL_RATE = "0.10"
TRIAL_RATE_V2 = "0.15"
TRIAL_MARKETING_YEAR_1 = "1.0"
TRIAL_MARKETING_YEAR_2 = "0.5"
TRIAL_MARKETING_YEAR_3_AUTO = "0.25"
TRIAL_ASSISTED_MARKETING_SHARE = "0.3"
TRIAL_ASSISTED_SALES_SHARE = "0.7"


class SpecGap(AssertionError):
    """Product behavior does not yet match the UC-15-D / UC-15-G specification."""


def product_gap(gap_id: str, reason: str):
    return pytest.mark.xfail(strict=True, raises=SpecGap, reason=f"{gap_id}: {reason}")


def require_spec(condition: bool, actual: str) -> None:
    if not condition:
        raise SpecGap(actual)


def money(amount: Any, currency: str = "TWD") -> dict[str, str]:
    return {"amount": str(amount), "currency": currency}


def auth(persona: str) -> str:
    return PERSONAS_BY_KEY[persona].authorization


class DualRoleSyntheticAuthenticator(SyntheticAuthenticator):
    """Extend fixed synthetic personas with two dual-role SoD test tokens."""

    def authenticate(self, request):
        header = request.headers.get("authorization")
        if header == COMMISSION_MAKER_CHECKER_AUTH:
            base = super().authenticate(
                replace(request, headers={"authorization": auth("commission-operator")})
            )
            return replace(base, roles=frozenset({"commission_operator", "commission_approver"}))
        if header == PAYROLL_MAKER_CHECKER_AUTH:
            base = super().authenticate(
                replace(request, headers={"authorization": auth("payroll-operator")})
            )
            return replace(base, roles=frozenset({"payroll_operator", "commission_approver"}))
        return super().authenticate(request)


class BonusPlatform:
    """In-process assembled FastAPI platform helper for UC-15-D and UC-15-G."""

    def __init__(self, client: TestClient, runtime: PlatformRuntime) -> None:
        self.client = client
        self.runtime = runtime
        self.world = existing_world(runtime)
        assert self.world is not None
        self.tenant_id = self.world.tenant_id
        self.demo = seed.Seeder(client, self.world)
        self.config: dict[str, Any] = {}
        self.business: dict[str, Any] = {}

    def seed_base(self) -> tuple[dict[str, Any], dict[str, Any]]:
        self.config = seed.seed_configuration(self.demo)
        self.business = seed.seed_business_configuration(self.demo)
        return self.config, self.business

    def onboard_paid(
        self,
        member: str,
        display_name: str,
        phone: str,
        *,
        salesperson: str | None = "sales",
        assign_maintenance: bool = True,
    ) -> dict[str, Any]:
        customer = seed.onboard_customer(
            self.demo, self.config, member, display_name, phone, salesperson=salesperson
        )
        if assign_maintenance and salesperson:
            customer["maintenance_assignment_id"] = seed.assign_owner(
                self.demo, customer["customer_id"], salesperson
            )
        return customer

    def pay_accepted_customer(self, customer: dict[str, Any], annual_fee: str = "36000.00") -> dict[str, Any]:
        """Complete invoice, payment intent and payment confirmation for an accepted customer."""
        contract_id = customer["contract_id"]
        application_id = customer["application_id"]
        contract = self.demo.call("contract-operator", "GET", f"/contracts/{contract_id}").body
        service_row = contract["services"][0]
        untaxed = f"{float(annual_fee) / 1.05:.2f}"
        tax = f"{float(annual_fee) - float(untaxed):.2f}"
        invoice_body = self.demo.call("finance-operator", "POST", "/finance/invoices", {
            "customer_id": customer["customer_id"],
            "contract_id": contract_id,
            "invoice_date": self.demo.now.date().isoformat(),
            "due_date": (self.demo.now + timedelta(days=14)).date().isoformat(),
            "invoice_type": "service",
            "lines": [{
                "contract_service_id": service_row["contract_service_id"],
                "service_code": service_row["service_code"],
                "service_period_start": service_row["service_period_start"][:10],
                "service_period_end": service_row["service_period_end"][:10],
                "quantity": 1,
                "untaxed_service_amount": money(untaxed),
                "tax_amount": money(tax),
                "tax_code": seed.TAX_CODE,
                "tax_mapping_version": seed.TAX_MAPPING_VERSION,
            }],
        }).body
        invoice_id = invoice_body["id"]
        invoice_line_id = invoice_body["lines"][0]["invoice_line_id"]
        intent_id = self.demo.call("finance-operator", "POST", "/finance/payment-intents", {
            "application_id": application_id,
            "invoice_id": invoice_id,
            "amount": money(annual_fee),
            "method": "card",
            "return_route": "application_progress",
        }).body["id"]
        receipt = self.demo.asset(f"payment receipt {intent_id}", content=f"synthetic receipt {intent_id}")
        self.demo.call("payment-adapter", "POST", "/webhooks/payments", {
            "event_id": str(uuid4()),
            "provider_transaction_ref": f"ptx-{intent_id[:8]}",
            "payment_intent_id": intent_id,
            "status": "paid",
            "amount": money(annual_fee),
            "provider_occurred_at": seed.iso(self.demo.now),
            "evidence_asset_id": receipt.asset_id,
        }, headers=self.demo.webhook_headers("payment-provider-01"))
        self.world.tick()
        payment_id = seed.latest_event(
            self.world, "finance.payment_confirmed", application_id=application_id
        )["payload"]["payment_id"]
        customer.update(
            invoice_id=invoice_id,
            invoice_line_id=invoice_line_id,
            payment_intent_id=intent_id,
            payment_id=payment_id,
            contract_service_id=service_row["contract_service_id"],
            stage="effective",
        )
        return customer

    def onboard_paid_with_disputed_conversion(
        self, member: str, display_name: str, phone: str
    ) -> dict[str, Any]:
        """Onboard a paid customer whose M10 conversion claim is marked disputed.

        Follow-up activity is recorded BEFORE payment so M10 temporal causality
        passes when the supervisor later adjudicates the dispute as approved.
        """
        customer = seed.onboard_customer(
            self.demo, self.config, member, display_name, phone, stop_after="accepted"
        )
        customer.update(seed._follow_up(self.demo, customer["customer_id"], "sales"))
        self.pay_accepted_customer(customer)
        opportunity = self.demo.call("sales", "GET", f"/crm/opportunities/{customer['opportunity_id']}")
        claim = self.demo.call("sales", "POST", f"/crm/opportunities/{customer['opportunity_id']}/conversion-claims", {
            "application_id": customer["application_id"],
            "contract_id": customer["contract_service_id"],
            "finance_transaction_ref": customer["payment_id"],
            "sales_activity_ids": [customer["sales_activity_id"]],
            "conversion_type": "new_subscription",
            "claimed_salesperson_id": self.demo.actor("sales"),
            "reason_code": "disputed_claim_setup",
        }, etag=opportunity.etag)
        dispute_evidence = self.demo.asset(f"dispute evidence {claim.body['id']}")
        disputed = self.demo.call("sales-supervisor", "POST", f"/crm/conversions/{claim.body['id']}/decision", {
            "decision": "dispute",
            "reason_code": "pending_attribution_review",
            "causality_evidence_asset_id": dispute_evidence.asset_id,
        }, etag=claim.etag)
        assert disputed.body["state"] == "disputed"
        assert disputed.body["version"] == 2
        self.world.tick()
        customer.update(
            conversion_id=claim.body["id"],
            conversion_state=disputed.body["state"],
            conversion_etag=disputed.etag,
        )
        return customer

    def recognize_month(self) -> tuple[str, str, str, str]:
        return self._recognize_period(*seed._month(self.demo.now))

    def recognize_service_days(self, customer, days: int) -> tuple[str, str, str, str]:
        """A 500 TWD earned reversal needs six days of this annual service, even at month-end."""
        contract = self.demo.call("contract-operator", "GET", f"/contracts/{customer['contract_id']}").body
        service, = [row for row in contract["services"] if row["contract_service_id"] == customer["contract_service_id"]]
        start = datetime.fromisoformat(service["service_period_start"]).date()
        service_end = datetime.fromisoformat(service["service_period_end"]).date()
        end = start + timedelta(days=days)
        result = self._recognize_period(start.isoformat(), end.isoformat())
        row, = [r for r in self.m14_snapshot().revenue_recognitions.values() if r.run_id == result[2]]
        assert (row.period_start, row.period_end) == (start, end)
        assert row.untaxed_amount == Decimal("34285.71") * days // (service_end - start).days
        return result

    def _recognize_period(self, period_start: str, period_end: str) -> tuple[str, str, str, str]:
        cutoff_iso = seed.iso(datetime.now(timezone.utc) + timedelta(seconds=5))
        revenue_run = self.demo.call("finance-operator", "POST", "/finance/revenue-runs", {
            "period_start": period_start,
            "period_end": period_end,
            "recognition_policy_version": "service_period_straight_line_v1",
            "cutoff_at": cutoff_iso,
            "dry_run": False,
        })
        review = self.demo.asset(f"revenue review {revenue_run.body['id']}")
        self.demo.call("finance-checker", "POST", f"/finance/revenue-runs/{revenue_run.body['id']}/approval", {
            "decision": "approve",
            "calculation_manifest_sha256": revenue_run.body["calculation_manifest_sha256"],
            "reason_code": "schedule_reconciled",
            "review_evidence_id": review.asset_id,
        }, etag=revenue_run.etag)
        self.world.tick()
        return period_start, period_end, revenue_run.body["id"], cutoff_iso

    def raw(
        self,
        method: str,
        path: str,
        *,
        authorization: str,
        body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        if_match: str | None = None,
        headers: dict[str, str] | None = None,
    ):
        sent = {"Authorization": authorization}
        if idempotency_key is not None:
            sent["Idempotency-Key"] = idempotency_key
        elif method != "GET":
            sent["Idempotency-Key"] = f"test-{uuid4()}"
        if if_match is not None:
            sent["If-Match"] = if_match
        if headers:
            sent.update(headers)
        return self.client.request(
            method,
            f"/api/v1{path}",
            json=body if method != "GET" else None,
            headers=sent,
        )

    def policy_body(self, **overrides: Any) -> dict[str, Any]:
        # All numeric rates and mode selections below are synthetic trial values.
        year_start = self.demo.now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        body: dict[str, Any] = {
            "policy_code": f"trial-{uuid4().hex[:8]}",
            "effective_from": seed.iso(year_start),
            "base_pool_rate": TRIAL_RATE,
            "marketing_year_1": TRIAL_MARKETING_YEAR_1,
            "marketing_year_2": TRIAL_MARKETING_YEAR_2,
            "marketing_year_3_auto": TRIAL_MARKETING_YEAR_3_AUTO,
            "assisted_marketing_share": TRIAL_ASSISTED_MARKETING_SHARE,
            "assisted_sales_share": TRIAL_ASSISTED_SALES_SHARE,
            "allocation_interpretation": "marketing_decay_only",
            "age_anchor": "first_paid_effective_start",
            "service_lineage_rule": "sticky_assisted_share",
            "year3_assisted_marketing_rule": "zero_unless_continuous_auto",
            "pool_policy_version": self.business["pool_policy_version"],
            "recognition_policy_version": "service_period_straight_line_v1",
            "rounding_mode": "ROUND_HALF_UP",
            "rounding_scale": 2,
        }
        body.update(overrides)
        return body

    def create_policy(self, **overrides: Any) -> tuple[dict[str, Any], str]:
        response = self.raw(
            "POST",
            "/commissions/policies",
            authorization=auth("commission-operator"),
            body=self.policy_body(**overrides),
        )
        assert response.status_code == 201, response.text
        return response.json(), response.headers["ETag"]

    def approve_policy(
        self,
        policy: dict[str, Any],
        etag: str,
        *,
        approved_base_pool_rate: str = TRIAL_RATE,
        effective_from: str | None = None,
        reason_code: str = "trial_finance_approved",
    ) -> tuple[dict[str, Any], str]:
        evidence = self.demo.asset(f"policy approval {policy['id']}")
        response = self.raw(
            "POST",
            f"/commissions/policies/{policy['id']}/approval",
            authorization=auth("commission-approver"),
            body={
                "decision": "approve",
                "policy_sha256": policy["policy_sha256"],
                "approved_base_pool_rate": approved_base_pool_rate,
                "parameter_decision_evidence_asset_id": evidence.asset_id,
                "effective_from": effective_from or policy["effective_from"],
                "reason_code": reason_code,
            },
            if_match=etag,
        )
        assert response.status_code == 200, response.text
        return response.json(), response.headers["ETag"]

    def create_and_approve_run(
        self,
        policy_id: str,
        period_start: str,
        period_end: str,
        cutoff_iso: str,
        *,
        recognition_ids: list[str] | None = None,
    ) -> tuple[dict[str, Any], str]:
        payload: dict[str, Any] = {
            "policy_id": policy_id,
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_iso,
        }
        if recognition_ids is not None:
            payload["recognition_ids"] = recognition_ids
        created = self.raw(
            "POST", "/commissions/runs", authorization=auth("commission-operator"), body=payload
        )
        assert created.status_code == 202, created.text
        run_id = created.json()["id"]
        self.world.tick()
        calculated = self.raw(
            "GET", f"/commissions/runs/{run_id}", authorization=auth("commission-approver")
        )
        assert calculated.status_code == 200, calculated.text
        assert calculated.json()["state"] == "calculated"
        approved = self.raw(
            "POST",
            f"/commissions/runs/{run_id}/approval",
            authorization=auth("commission-approver"),
            body={"decision": "approve", "reason_code": "independent_review"},
            if_match=calculated.headers["ETag"],
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["state"] == "approved"
        return approved.json(), approved.headers["ETag"]

    def create_payout_batch(self, run_ids: list[str], period_start: str) -> tuple[dict[str, Any], str]:
        created = self.raw(
            "POST",
            "/commissions/payout-batches",
            authorization=auth("payroll-operator"),
            body={
                "approved_run_ids": run_ids,
                "payout_period": period_start[:7],
                "payroll_mapping_version": "payroll-v1",
            },
        )
        assert created.status_code == 202, created.text
        batch_id = created.json()["id"]
        self.world.tick()
        fetched = self.raw(
            "GET", f"/commissions/payout-batches/{batch_id}", authorization=auth("commission-approver")
        )
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["state"] == "approval_pending"
        return fetched.json(), fetched.headers["ETag"]

    def approve_payout_batch(self, batch_id: str, etag: str) -> tuple[dict[str, Any], str]:
        approved = self.raw(
            "POST",
            f"/commissions/payout-batches/{batch_id}/approval",
            authorization=auth("commission-approver"),
            body={"decision": "approve", "reason_code": "control_total_checked"},
            if_match=etag,
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["state"] == "approved"
        return approved.json(), approved.headers["ETag"]

    def acknowledge_payout_batch(
        self,
        batch: dict[str, Any],
        *,
        status: str,
        accepted_entry_ids: list[str],
        rejected_entry_ids: list[str],
        event_id: str | None = None,
        external_batch_ref: str = "synthetic-payroll-ref",
        evidence_id: str | None = None,
        idempotency_key: str | None = None,
    ):
        receipt_id = evidence_id or self.demo.asset(f"payroll ack {batch['id']}").asset_id
        body = {
            "event_id": event_id or str(uuid4()),
            "external_batch_ref": external_batch_ref,
            "control_sha256": batch["control_sha256"],
            "status": status,
            "accepted_entry_ids": accepted_entry_ids,
            "rejected_entry_ids": rejected_entry_ids,
            "acknowledgement_evidence_id": receipt_id,
        }
        return self.raw(
            "POST",
            f"/commissions/payout-batches/{batch['id']}/acknowledgement",
            authorization=auth("payroll-adapter"),
            body=body,
            idempotency_key=idempotency_key,
        ), receipt_id, body

    def entries_for_run(self, run_id: str) -> list[dict[str, Any]]:
        response = self.raw(
            "GET", "/commissions/entries?limit=200", authorization=auth("commission-approver")
        )
        assert response.status_code == 200, response.text
        return [item for item in response.json()["items"] if item["run_id"] == run_id]

    def confirm_earned_refund(
        self, customer: dict[str, Any], recognition_id: str, amount: int
    ) -> tuple[str, str, dict[str, Any], dict[str, str]]:
        """Execute and confirm a synthetic earned refund via formal M14 routes and webhook."""
        req_evidence = self.demo.asset(f"refund request {uuid4()}")
        body = {
            "customer_id": customer["customer_id"],
            "contract_id": customer["contract_id"],
            "original_payment_id": customer["payment_id"],
            "reason_code": "synthetic_late_refund",
            "requested_amount": money(amount),
            "calculation_policy_version": "synthetic-trial-refund-v1",
            "customer_request_evidence_id": req_evidence.asset_id,
            "allocations": [{
                "invoice_line_ref": customer["invoice_line_id"],
                "recognition_id": recognition_id,
                "unearned_amount": money(0),
                "earned_reversal_amount": money(amount),
                "tax_adjustment_amount": money(0),
            }],
        }
        preview = self.demo.call("finance-operator", "POST", "/finance/refunds/preview", body).body
        refund = self.demo.call(
            "finance-operator",
            "POST",
            "/finance/refunds",
            {**body, "preview_sha256": preview["preview_sha256"]},
        )
        refund_id = refund.body["id"]
        path = f"/finance/refunds/{refund_id}"
        approval_ev = self.demo.asset(f"refund approval {refund_id}")
        approved = self.demo.call("finance-checker", "POST", f"{path}/approval", {
            "decision": "approve",
            "reason_code": "synthetic_verified",
            "evidence_asset_ids": [approval_ev.asset_id],
        }, etag=refund.etag)
        provider_key = f"trial-refund-{refund_id}"
        self.demo.service("M14", "refund_provider").register(provider_key, "timeout")
        executed = self.demo.call("refund-service", "POST", f"{path}/execution", {
            "approval_record_id": refund_id,
            "original_payment_id": customer["payment_id"],
            "provider_idempotency_key": provider_key,
            "last_provider_status": "not_submitted",
        }, etag=approved.etag, expect=(202,))
        assert executed.body["state"] == "reconciliation_required"
        receipt_id = self.demo.asset(f"refund receipt {refund_id}").asset_id
        callback_body = {
            "event_id": str(uuid4()),
            "refund_id": refund_id,
            "provider_refund_ref": f"synthetic-ref-{refund_id}",
            "status": "confirmed",
            "amount": money(amount),
            "provider_occurred_at": seed.iso(self.demo.now),
            "evidence_asset_id": receipt_id,
        }
        callback_headers = self.demo.webhook_headers("payment-provider-01")
        result = self.demo.call(
            "payment-adapter", "POST", "/webhooks/refunds", callback_body, headers=callback_headers
        ).body
        assert result["status"] == "accepted"
        self.world.tick()
        return refund_id, receipt_id, callback_body, callback_headers

    def m12_snapshot(self):
        return self.world.modules["M12"].repository.snapshot()

    def m14_snapshot(self):
        return self.world.modules["M14"].repository.snapshot()


@pytest.fixture
def env():
    runtime = PlatformRuntime.bootstrap(
        PlatformConfig(environment="test", synthetic_providers=True),
        authenticator=DualRoleSyntheticAuthenticator(),
    )
    with TestClient(create_app(runtime)) as client:
        platform = BonusPlatform(client, runtime)
        platform.seed_base()
        yield platform


# ---------------------------------------------------------------------------
# Stage 1: UC-15-D E02 & E03
# ---------------------------------------------------------------------------


def test_uc15_d_e02_unknown_payout_keeps_unpaid_payable_blocks_second_payout_and_settles_on_receipt(env: BonusPlatform):
    env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()
    run, _ = env.create_and_approve_run(
        env.business["commission_policy_id"], period_start, period_end, cutoff_iso
    )
    entries = env.entries_for_run(run["id"])
    payable_ids = sorted(e["id"] for e in entries if e["recipient_type"] in {"marketing", "sales"})
    assert len(payable_ids) == 2

    batch, batch_etag = env.create_payout_batch([run["id"]], period_start)
    assert batch["version"] == 1
    assert batch["state"] == "approval_pending"
    audits_before = len(env.m12_snapshot().audit_events)

    # Maker self-approval rejected with 403 segregation_conflict.
    self_approve = env.raw(
        "POST",
        f"/commissions/payout-batches/{batch['id']}/approval",
        authorization=PAYROLL_MAKER_CHECKER_AUTH,
        body={"decision": "approve", "reason_code": "self_check"},
        if_match=batch_etag,
    )
    assert self_approve.status_code == 403
    assert self_approve.json()["code"] == "segregation_conflict"

    # Unauthorized role rejected with 403.
    wrong_role = env.raw(
        "POST",
        f"/commissions/payout-batches/{batch['id']}/approval",
        authorization=auth("finance-operator"),
        body={"decision": "approve", "reason_code": "wrong_role"},
        if_match=batch_etag,
    )
    assert wrong_role.status_code == 403

    # Stale version rejected with 412.
    stale = env.raw(
        "POST",
        f"/commissions/payout-batches/{batch['id']}/approval",
        authorization=auth("commission-approver"),
        body={"decision": "approve", "reason_code": "stale_try"},
        if_match='"99"',
    )
    assert stale.status_code == 412
    assert stale.json()["code"] == "stale_version"
    assert stale.json()["current_version"] == 1

    # Distinct approver succeeds; replay with same Idempotency-Key does not duplicate.
    approve_key = f"batch-approve-{uuid4()}"
    approved = env.raw(
        "POST",
        f"/commissions/payout-batches/{batch['id']}/approval",
        authorization=auth("commission-approver"),
        body={"decision": "approve", "reason_code": "control_total_checked"},
        if_match=batch_etag,
        idempotency_key=approve_key,
    )
    assert approved.status_code == 200
    assert approved.headers["Idempotency-Replayed"] == "false"
    assert approved.json()["state"] == "approved"
    assert approved.json()["version"] == 2
    assert approved.json()["export_asset_id"] is None

    audits_after_approve = env.m12_snapshot().audit_events
    assert len(audits_after_approve) > audits_before
    assert any(
        ev.action == "m12.approve_commission_payout_batch"
        and ev.aggregate_id == batch["id"]
        and ev.aggregate_version == 2
        and ev.result == "succeeded"
        for ev in audits_after_approve
    )
    assert any(
        ev.action == "m12.approve_commission_payout_batch"
        and ev.result == "rejected"
        and ev.reason_code == "segregation_conflict"
        for ev in audits_after_approve
    )

    replayed = env.raw(
        "POST",
        f"/commissions/payout-batches/{batch['id']}/approval",
        authorization=auth("commission-approver"),
        body={"decision": "approve", "reason_code": "control_total_checked"},
        if_match=batch_etag,
        idempotency_key=approve_key,
    )
    assert replayed.status_code == 200
    assert replayed.headers["Idempotency-Replayed"] == "true"
    assert replayed.json()["version"] == 2
    assert len(env.m12_snapshot().audit_events) == len(audits_after_approve)

    # While payout receipt is unknown: remains unpaid payable and blocks second payout batch.
    snap = env.m12_snapshot()
    stored_batch = snap.payout_batches[(env.tenant_id, batch["id"])]
    assert stored_batch.paid_at is None
    assert all(line.accepted is None for line in snap.payout_lines.values() if line.batch_id == batch["id"])
    assert all(e["state"] == "approved" for e in env.entries_for_run(run["id"]) if e["id"] in payable_ids)

    second_batch = env.raw(
        "POST",
        "/commissions/payout-batches",
        authorization=auth("payroll-operator"),
        body={
            "approved_run_ids": [run["id"]],
            "payout_period": period_start[:7],
            "payroll_mapping_version": "payroll-v1",
        },
    )
    assert second_batch.status_code == 409
    assert second_batch.json()["code"] == "entry_already_batched"
    assert len(env.m12_snapshot().payout_batches) == 1

    # Querying the original payout batch is read-only and returns the exact same batch.
    queried = env.raw(
        "GET", f"/commissions/payout-batches/{batch['id']}", authorization=auth("payroll-operator")
    )
    assert queried.status_code == 200
    assert queried.json()["id"] == batch["id"]
    assert queried.json()["version"] == 2
    assert queried.json()["state"] == "approved"
    assert queried.json()["control_sha256"] == approved.json()["control_sha256"]

    # Delayed receipt confirms payment; duplicate webhook event_id with new Idempotency-Key deduplicates.
    ack_event_id = str(uuid4())
    ack_resp, ack_evidence_id, ack_body = env.acknowledge_payout_batch(
        approved.json(),
        status="accepted",
        accepted_entry_ids=payable_ids,
        rejected_entry_ids=[],
        event_id=ack_event_id,
        idempotency_key=f"ack-first-{uuid4()}",
    )
    assert ack_resp.status_code == 202
    assert ack_resp.json()["state"] == "acknowledged"
    assert ack_resp.json()["version"] == 3
    assert ack_resp.json()["export_asset_id"] == ack_evidence_id

    snap_paid = env.m12_snapshot()
    paid_batch = snap_paid.payout_batches[(env.tenant_id, batch["id"])]
    assert paid_batch.paid_at is not None
    assert paid_batch.ack_event_ids == (ack_event_id,)
    assert all(line.accepted is True for line in snap_paid.payout_lines.values() if line.batch_id == batch["id"])
    assert all(e["state"] == "exported" for e in env.entries_for_run(run["id"]) if e["id"] in payable_ids)

    dup_ack = env.raw(
        "POST",
        f"/commissions/payout-batches/{batch['id']}/acknowledgement",
        authorization=auth("payroll-adapter"),
        body=ack_body,
        idempotency_key=f"ack-replay-{uuid4()}",
    )
    assert dup_ack.status_code == 202
    assert dup_ack.json()["version"] == 3
    assert env.m12_snapshot().payout_batches[(env.tenant_id, batch["id"])].ack_event_ids == (ack_event_id,)


def test_uc15_d_e02_five_days_reject_excess_earned_reversals_without_submission(env: BonusPlatform):
    customer = env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    _, _, run_id, _ = env.recognize_service_days(customer, 5)
    before = env.m14_snapshot()
    recognition, = [row for row in before.revenue_recognitions.values() if row.run_id == run_id]
    assert recognition.untaxed_amount == Decimal("469")
    provider = env.demo.service("M14", "refund_provider")
    for requested in (500, int(recognition.untaxed_amount) + 1):
        with pytest.raises(seed.SeedError, match="refund_allocation_exceeds_source") as error:
            env.confirm_earned_refund(customer, recognition.id, requested)
        assert "/finance/refunds/preview -> 409" in str(error.value)
        assert env.m14_snapshot().refunds == before.refunds
        assert not provider.submit_calls


def test_uc15_d_e02_late_refund_after_paid_batch_creates_linked_adjustment_once_and_preserves_batch(env: BonusPlatform):
    customer = env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_service_days(customer, 6)
    run, _ = env.create_and_approve_run(
        env.business["commission_policy_id"], period_start, period_end, cutoff_iso
    )
    payable_entries = [e for e in env.entries_for_run(run["id"]) if e["recipient_type"] in {"marketing", "sales"}]
    batch, batch_etag = env.create_payout_batch([run["id"]], period_start)
    approved_batch, _ = env.approve_payout_batch(batch["id"], batch_etag)
    ack_resp, _, _ = env.acknowledge_payout_batch(
        approved_batch,
        status="accepted",
        accepted_entry_ids=[e["id"] for e in payable_entries],
        rejected_entry_ids=[],
    )
    assert ack_resp.status_code == 202

    before = env.m12_snapshot()
    recognition_id = next(iter(env.m14_snapshot().revenue_recognitions.values())).id

    # Late earned refund of 500 TWD under trial policy 10% (30/70): marketing -15, sales -35.
    refund_id, receipt_id, callback_body, callback_headers = env.confirm_earned_refund(
        customer, recognition_id, 500
    )
    trace_resp = env.raw(
        "GET", f"/commissions/refunds/{refund_id}/trace", authorization=auth("commission-operator")
    )
    assert trace_resp.status_code == 200
    trace = trace_resp.json()
    assert len(trace["items"]) == 2

    expected_offsets = {"marketing": "-15", "sales": "-35"}
    by_entry_type = {e["id"]: e["recipient_type"] for e in payable_entries}
    created_ids: dict[str, str] = {}
    for item in trace["items"]:
        rtype = by_entry_type[item["original_entry_id"]]
        assert item["original_run_id"] == run["id"]
        assert item["proposed_adjustment"] == money(expected_offsets[rtype])
        adj_body = {
            "original_entry_id": item["original_entry_id"],
            "refund_id": refund_id,
            "attributable_recognition_id": item["recognition_id"],
            "adjustment_amount": item["proposed_adjustment"],
            "reason_code": "late_refund_clawback",
            "evidence_asset_id": receipt_id,
        }
        adj_key = f"late-adj-{uuid4()}"
        first = env.raw(
            "POST", "/commissions/adjustments", authorization=auth("commission-operator"),
            body=adj_body, idempotency_key=adj_key,
        )
        assert first.status_code == 201
        assert first.headers["Idempotency-Replayed"] == "false"
        assert first.json()["payroll_offset_allowed"] is False
        assert first.json()["original_recipient_id"] == item["original_recipient_id"]
        created_ids[item["original_entry_id"]] = first.json()["id"]

        # Same Idempotency-Key replays cached response.
        same_key = env.raw(
            "POST", "/commissions/adjustments", authorization=auth("commission-operator"),
            body=adj_body, idempotency_key=adj_key,
        )
        assert same_key.status_code == 201
        assert same_key.headers["Idempotency-Replayed"] == "true"
        assert same_key.json()["id"] == first.json()["id"]

        # Different Idempotency-Key still deduplicates by (original_entry_id, refund_id).
        diff_key = env.raw(
            "POST", "/commissions/adjustments", authorization=auth("commission-operator"),
            body=adj_body, idempotency_key=f"late-adj-retry-{uuid4()}",
        )
        assert diff_key.status_code == 201
        assert diff_key.json()["id"] == first.json()["id"]

    # Replaying refund webhook returns duplicate and creates no extra adjustment.
    dup_cb = env.demo.call(
        "payment-adapter", "POST", "/webhooks/refunds", callback_body, headers=callback_headers
    ).body
    assert dup_cb["status"] == "duplicate"
    env.world.tick()

    after = env.m12_snapshot()
    assert len(after.adjustments) == 2
    for adj in after.adjustments.values():
        assert adj.prepared_by != adj.approved_by
        assert adj.recovery_method == "manual_review"
    assert sorted(
        ev.payload["adjustment_id"]
        for ev in after.outbox.values()
        if ev.event_type == "commission.adjustment_recorded"
    ) == sorted(created_ids.values())
    # Historical run, entries, payout batch and lines are completely untouched.
    assert after.runs == before.runs
    assert after.entries == before.entries
    assert after.payout_batches == before.payout_batches
    assert after.payout_lines == before.payout_lines


def test_uc15_d_e03_missing_policy_rate_or_decay_mode_only_previews_and_full_payout_rejection_rebatches(env: BonusPlatform):
    env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()

    missing_rate, _ = env.create_policy(base_pool_rate=None)
    missing_mode, mode_etag = env.create_policy(allocation_interpretation="unresolved")

    for policy, expected_flag in (
        (missing_rate, "base_pool_rate:unresolved_simulated_as_zero"),
        (missing_mode, "allocation_interpretation:unresolved"),
    ):
        preview = env.raw(
            "POST",
            "/commissions/previews",
            authorization=auth("commission-operator"),
            body={
                "policy_id": policy["id"],
                "period_start": period_start,
                "period_end": period_end,
                "revenue_cutoff_at": cutoff_iso,
            },
        )
        assert preview.status_code == 201
        assert preview.json()["live_payable"] is False
        assert expected_flag in preview.json()["unapproved_assumptions"]

        live_attempt = env.raw(
            "POST",
            "/commissions/runs",
            authorization=auth("commission-operator"),
            body={
                "policy_id": policy["id"],
                "period_start": period_start,
                "period_end": period_end,
                "revenue_cutoff_at": cutoff_iso,
            },
        )
        assert live_attempt.status_code == 422
        assert live_attempt.json()["code"] == "policy_not_approved"

    assert len(env.m12_snapshot().runs) == 0

    # Approving a policy whose decay mode is unresolved is rejected with 409.
    ev = env.demo.asset("unresolved mode approval attempt")
    approve_unresolved = env.raw(
        "POST",
        f"/commissions/policies/{missing_mode['id']}/approval",
        authorization=auth("commission-approver"),
        body={
            "decision": "approve",
            "policy_sha256": missing_mode["policy_sha256"],
            "approved_base_pool_rate": TRIAL_RATE,
            "parameter_decision_evidence_asset_id": ev.asset_id,
            "effective_from": missing_mode["effective_from"],
            "reason_code": "invalid_unresolved_mode",
        },
        if_match=mode_etag,
    )
    assert approve_unresolved.status_code == 409
    assert approve_unresolved.json()["code"] == "policy_unresolved_rules"

    # Once a complete policy is approved, run succeeds; full payout rejection allows re-batching.
    complete_draft, complete_etag = env.create_policy()
    approved_policy, _ = env.approve_policy(complete_draft, complete_etag)
    run, _ = env.create_and_approve_run(approved_policy["id"], period_start, period_end, cutoff_iso)
    payable_ids = sorted(
        e["id"] for e in env.entries_for_run(run["id"]) if e["recipient_type"] in {"marketing", "sales"}
    )

    batch1, batch1_etag = env.create_payout_batch([run["id"]], period_start)
    approved_batch1, _ = env.approve_payout_batch(batch1["id"], batch1_etag)
    rej_resp, _, _ = env.acknowledge_payout_batch(
        approved_batch1,
        status="rejected",
        accepted_entry_ids=[],
        rejected_entry_ids=payable_ids,
    )
    assert rej_resp.status_code == 202
    assert rej_resp.json()["state"] == "failed"

    snap_rej = env.m12_snapshot()
    assert snap_rej.payout_batches[(env.tenant_id, batch1["id"])].paid_at is None
    assert all(line.accepted is False for line in snap_rej.payout_lines.values() if line.batch_id == batch1["id"])
    assert all(e["state"] == "approved" for e in env.entries_for_run(run["id"]) if e["id"] in payable_ids)

    batch2, batch2_etag = env.create_payout_batch([run["id"]], period_start)
    assert batch2["id"] != batch1["id"]
    approved_batch2, _ = env.approve_payout_batch(batch2["id"], batch2_etag)
    ack2, _, _ = env.acknowledge_payout_batch(
        approved_batch2,
        status="accepted",
        accepted_entry_ids=payable_ids,
        rejected_entry_ids=[],
    )
    assert ack2.status_code == 202
    assert ack2.json()["state"] == "acknowledged"
    assert env.m12_snapshot().payout_batches[(env.tenant_id, batch1["id"])].status == "reversed"


@product_gap(
    "G1",
    "acknowledge_commission_payout_batch rejects status='unknown' and M12 exposes no external payout lookup route or unknown state",
)
def test_uc15_d_e02_gap_g1_unknown_payout_has_no_explicit_unknown_state_or_original_lookup_command(env: BonusPlatform):
    env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()
    run, _ = env.create_and_approve_run(
        env.business["commission_policy_id"], period_start, period_end, cutoff_iso
    )
    batch, batch_etag = env.create_payout_batch([run["id"]], period_start)
    approved_batch, _ = env.approve_payout_batch(batch["id"], batch_etag)
    resp, _, _ = env.acknowledge_payout_batch(
        approved_batch,
        status="unknown",
        accepted_entry_ids=[],
        rejected_entry_ids=[],
    )
    from modules.commissions.http import ROUTES

    has_lookup_route = any("lookup" in op or "reconcil" in op or "status" in path for _, path, op in ROUTES)
    require_spec(
        resp.status_code in {200, 202} and has_lookup_route,
        f"ack(status='unknown')={resp.status_code} ({resp.json().get('detail')}); has_lookup_route={has_lookup_route}",
    )


@product_gap(
    "G2",
    "CommissionAdjustment and get_refund_commission_trace omit original_payout_batch_id",
)
def test_uc15_d_e02_gap_g2_adjustment_and_refund_trace_omit_original_payout_batch_reference(env: BonusPlatform):
    customer = env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_service_days(customer, 6)
    run, _ = env.create_and_approve_run(
        env.business["commission_policy_id"], period_start, period_end, cutoff_iso
    )
    payable_entries = [e for e in env.entries_for_run(run["id"]) if e["recipient_type"] in {"marketing", "sales"}]
    batch, batch_etag = env.create_payout_batch([run["id"]], period_start)
    approved_batch, _ = env.approve_payout_batch(batch["id"], batch_etag)
    ack_resp, _, _ = env.acknowledge_payout_batch(
        approved_batch,
        status="accepted",
        accepted_entry_ids=[e["id"] for e in payable_entries],
        rejected_entry_ids=[],
    )
    assert ack_resp.status_code == 202
    recognition_id = next(iter(env.m14_snapshot().revenue_recognitions.values())).id
    refund_id, receipt_id, _, _ = env.confirm_earned_refund(customer, recognition_id, 500)
    trace = env.raw(
        "GET", f"/commissions/refunds/{refund_id}/trace", authorization=auth("commission-operator")
    )
    assert trace.status_code == 200
    item = trace.json()["items"][0]
    adj = env.raw(
        "POST",
        "/commissions/adjustments",
        authorization=auth("commission-operator"),
        body={
            "original_entry_id": item["original_entry_id"],
            "refund_id": refund_id,
            "attributable_recognition_id": item["recognition_id"],
            "adjustment_amount": item["proposed_adjustment"],
            "reason_code": "batch_ref_check",
            "evidence_asset_id": receipt_id,
        },
    )
    assert adj.status_code == 201
    trace_has_batch = any("batch" in key for key in item)
    adj_has_batch = any("batch" in key for key in adj.json())
    require_spec(
        trace_has_batch and adj_has_batch,
        f"trace_item_keys={sorted(item.keys())}; adjustment_keys={sorted(adj.json().keys())}",
    )


def test_uc15_d_e03_gap_g3_partial_payout_rejection_marks_rejected_entry_as_exported(env: BonusPlatform):
    env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()
    run, _ = env.create_and_approve_run(
        env.business["commission_policy_id"], period_start, period_end, cutoff_iso
    )
    payable = [e for e in env.entries_for_run(run["id"]) if e["recipient_type"] in {"marketing", "sales"}]
    accepted_entry, rejected_entry = payable[0], payable[1]
    batch, batch_etag = env.create_payout_batch([run["id"]], period_start)
    approved_batch, _ = env.approve_payout_batch(batch["id"], batch_etag)
    ack_resp, _, _ = env.acknowledge_payout_batch(
        approved_batch,
        status="partial",
        accepted_entry_ids=[accepted_entry["id"]],
        rejected_entry_ids=[rejected_entry["id"]],
    )
    assert ack_resp.status_code == 202
    entries_after = {e["id"]: e for e in env.entries_for_run(run["id"])}
    assert entries_after[accepted_entry["id"]]["state"] == "exported"
    require_spec(
        entries_after[rejected_entry["id"]]["state"] != "exported",
        f"rejected_entry_state={entries_after[rejected_entry['id']]['state']!r} despite accepted=False",
    )


def test_uc15_d_e03_gap_g4_partial_payout_rejection_blocks_rebatching_failed_entry_without_repaying_accepted(env: BonusPlatform):
    env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()
    run, _ = env.create_and_approve_run(
        env.business["commission_policy_id"], period_start, period_end, cutoff_iso
    )
    payable = [e for e in env.entries_for_run(run["id"]) if e["recipient_type"] in {"marketing", "sales"}]
    accepted_entry, rejected_entry = payable[0], payable[1]
    batch, batch_etag = env.create_payout_batch([run["id"]], period_start)
    approved_batch, _ = env.approve_payout_batch(batch["id"], batch_etag)
    ack_resp, _, _ = env.acknowledge_payout_batch(
        approved_batch,
        status="partial",
        accepted_entry_ids=[accepted_entry["id"]],
        rejected_entry_ids=[rejected_entry["id"]],
    )
    assert ack_resp.status_code == 202
    retry_batch = env.raw(
        "POST",
        "/commissions/payout-batches",
        authorization=auth("payroll-operator"),
        body={
            "approved_run_ids": [run["id"]],
            "payout_period": period_start[:7],
            "payroll_mapping_version": "payroll-v1",
        },
    )
    require_spec(
        retry_batch.status_code == 202,
        f"status={retry_batch.status_code}, code={retry_batch.json().get('code')}",
    )
    env.world.tick()
    retry_id = retry_batch.json()["id"]
    snapshot = env.m12_snapshot()
    retry = snapshot.payout_batches[env.tenant_id, retry_id]
    assert retry.status == "approval_pending" and retry.line_count == 1
    assert retry.total_amount == Decimal(rejected_entry["amount"]["amount"])
    assert [line.entry_id for line in snapshot.payout_lines.values()
            if line.batch_id == retry_id] == [rejected_entry["id"]]

    returned = env.raw(
        "POST", f"/commissions/payout-batches/{retry_id}/approval",
        authorization=auth("commission-approver"),
        body={"decision": "reject", "reason_code": "revise_mapping"},
        if_match=f'"{retry.version}"',
    )
    assert returned.status_code == 200
    released = env.m12_snapshot()
    for entry, accepted in ((accepted_entry, True), (rejected_entry, False)):
        line_id = released.payout_line_by_entry[env.tenant_id, entry["id"]]
        line = released.payout_lines[env.tenant_id, line_id]
        assert line.batch_id == batch["id"] and line.accepted is accepted

    third, etag = env.create_payout_batch([run["id"]], period_start)
    assert third["line_count"] == 1 and third["total"] == rejected_entry["amount"]
    approved, _ = env.approve_payout_batch(third["id"], etag)
    receipt, _, _ = env.acknowledge_payout_batch(
        approved, status="accepted", accepted_entry_ids=[rejected_entry["id"]], rejected_entry_ids=[],
    )
    assert receipt.status_code == 202
    assert all(e["state"] == "exported" for e in env.entries_for_run(run["id"])
               if e["recipient_type"] in {"marketing", "sales"})
    assert env.m12_snapshot().payout_batches[env.tenant_id, batch["id"]] == snapshot.payout_batches[env.tenant_id, batch["id"]]


# ---------------------------------------------------------------------------
# Stage 2: UC-15-D N01 & E01
# ---------------------------------------------------------------------------


def test_uc15_d_n01_full_http_settlement_chain_excludes_claim_only_enforces_sod_and_hides_from_customer(env: BonusPlatform):
    # Customer A: paid, effective, approved M10 conversion and M11 owner.
    cust_a = env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    # Customer B: accepted + assigned owner (unpaid) must NOT produce any recognition yet.
    cust_b = seed.onboard_customer(
        env.demo, env.config, "member-b", "合成客戶乙", "+886900000102", stop_after="accepted"
    )
    seed.assign_owner(env.demo, cust_b["customer_id"], "sales")
    period_start, period_end, _rev_1, cutoff_1 = env.recognize_month()
    recs_before_b_pay = [
        r for r in env.m14_snapshot().revenue_recognitions.values()
        if r.contract_id == cust_b["contract_id"]
    ]
    assert recs_before_b_pay == []

    # Complete payment and recognition for Customer B WITHOUT any approved M10 conversion.
    env.pay_accepted_customer(cust_b)
    period_start, period_end, _rev_2, cutoff_2 = env.recognize_month()
    recs_by_contract = {
        r.contract_id: r.id for r in env.m14_snapshot().revenue_recognitions.values()
    }
    rec_a = recs_by_contract[cust_a["contract_id"]]
    rec_b = recs_by_contract[cust_b["contract_id"]]

    # Preview creates no persistent run, entry or outbox event.
    preview = env.raw(
        "POST",
        "/commissions/previews",
        authorization=auth("commission-operator"),
        body={
            "policy_id": env.business["commission_policy_id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_2,
            "recognition_ids": [rec_a, rec_b],
        },
    )
    assert preview.status_code == 201
    assert preview.json()["live_payable"] is False
    assert len(env.m12_snapshot().runs) == 0
    assert len(env.m12_snapshot().entries) == 0
    assert len(env.m12_snapshot().outbox) == 0

    lines_by_rec = {line["recognition_id"]: line for line in preview.json()["lines"]}
    assert lines_by_rec[rec_a]["salesperson_id"] == env.demo.actor("sales")
    assert Decimal(lines_by_rec[rec_a]["sales_award"]["amount"]) > 0
    # Ownership assignment alone never awards sales commission (year-1 organic goes to marketing pool, conserving base_pool).
    assert lines_by_rec[rec_b]["salesperson_id"] is None
    assert lines_by_rec[rec_b]["sales_award"]["amount"] == "0"
    assert (
        Decimal(lines_by_rec[rec_b]["marketing_award"]["amount"])
        + Decimal(lines_by_rec[rec_b]["sales_award"]["amount"])
        + Decimal(lines_by_rec[rec_b]["company_retained"]["amount"])
        == Decimal(lines_by_rec[rec_b]["base_pool"]["amount"])
    )

    # Create live run + idempotent replay (does not duplicate run or calculation job).
    run_body = {
        "policy_id": env.business["commission_policy_id"],
        "period_start": period_start,
        "period_end": period_end,
        "revenue_cutoff_at": cutoff_2,
        "recognition_ids": [rec_a, rec_b],
    }
    run_key = f"n01-run-{uuid4()}"
    run_resp = env.raw(
        "POST", "/commissions/runs", authorization=auth("commission-operator"),
        body=run_body, idempotency_key=run_key,
    )
    assert run_resp.status_code == 202
    assert run_resp.headers["Idempotency-Replayed"] == "false"
    run_id = run_resp.json()["id"]
    run_replay = env.raw(
        "POST", "/commissions/runs", authorization=auth("commission-operator"),
        body=run_body, idempotency_key=run_key,
    )
    assert run_replay.status_code == 202
    assert run_replay.headers["Idempotency-Replayed"] == "true"
    assert run_replay.json()["id"] == run_id
    assert len(env.m12_snapshot().jobs) == 1

    env.world.tick()
    calculated = env.raw(
        "GET", f"/commissions/runs/{run_id}", authorization=auth("commission-approver")
    )
    assert calculated.status_code == 200
    assert calculated.json()["state"] == "calculated"
    assert calculated.json()["entry_count"] == 6
    run_etag = calculated.headers["ETag"]

    # Negative checks: maker self-approve, unauthorized staff, customer access, stale version.
    self_approve = env.raw(
        "POST",
        f"/commissions/runs/{run_id}/approval",
        authorization=COMMISSION_MAKER_CHECKER_AUTH,
        body={"decision": "approve", "reason_code": "self_approve"},
        if_match=run_etag,
    )
    assert self_approve.status_code == 403
    assert self_approve.json()["code"] == "segregation_conflict"

    sales_denied = env.raw(
        "POST",
        f"/commissions/runs/{run_id}/approval",
        authorization=auth("sales"),
        body={"decision": "approve", "reason_code": "sales_override"},
        if_match=run_etag,
    )
    assert sales_denied.status_code == 403

    for customer_path in ("/commissions/entries", f"/commissions/runs/{run_id}"):
        cust_denied = env.raw("GET", customer_path, authorization=auth("member-a"))
        assert cust_denied.status_code == 403
        assert cust_denied.json()["code"] == "PRINCIPAL_NOT_ALLOWED"

    stale = env.raw(
        "POST",
        f"/commissions/runs/{run_id}/approval",
        authorization=auth("commission-approver"),
        body={"decision": "approve", "reason_code": "stale_approve"},
        if_match='"99"',
    )
    assert stale.status_code == 412
    assert stale.json()["code"] == "stale_version"
    assert stale.json()["current_version"] == 1

    # Distinct approver approves run, creates audit + outbox, then settles payout batch.
    approved = env.raw(
        "POST",
        f"/commissions/runs/{run_id}/approval",
        authorization=auth("commission-approver"),
        body={"decision": "approve", "reason_code": "reviewed"},
        if_match=run_etag,
    )
    assert approved.status_code == 200
    assert approved.json()["state"] == "approved"
    assert approved.json()["version"] == 2
    snap = env.m12_snapshot()
    assert any(
        ev.action == "m12.approve_commission_run"
        and ev.aggregate_id == run_id
        and ev.aggregate_version == 2
        and ev.result == "succeeded"
        for ev in snap.audit_events
    )
    outbox_types = {ev.event_type for ev in snap.outbox.values()}
    assert {"commission.run_calculated", "commission.run_approved"} <= outbox_types

    payable_ids = sorted(
        e["id"]
        for e in env.entries_for_run(run_id)
        if e["recipient_type"] in {"marketing", "sales"} and Decimal(e["amount"]["amount"]) > 0
    )
    batch, batch_etag = env.create_payout_batch([run_id], period_start)
    approved_batch, _ = env.approve_payout_batch(batch["id"], batch_etag)
    ack_resp, _, _ = env.acknowledge_payout_batch(
        approved_batch,
        status="accepted",
        accepted_entry_ids=payable_ids,
        rejected_entry_ids=[],
    )
    assert ack_resp.status_code == 202
    assert ack_resp.json()["state"] == "acknowledged"
    assert ack_resp.json()["version"] == 3


def test_uc15_d_e01_undisputed_row_settles_independently_while_disputed_conversion_gets_zero_sales_award(env: BonusPlatform):
    cust_a = env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    cust_b = env.onboard_paid_with_disputed_conversion("member-b", "合成客戶乙", "+886900000102")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()
    recs_by_contract = {
        r.contract_id: r.id for r in env.m14_snapshot().revenue_recognitions.values()
    }
    rec_a = recs_by_contract[cust_a["contract_id"]]
    rec_b = recs_by_contract[cust_b["contract_id"]]

    preview = env.raw(
        "POST",
        "/commissions/previews",
        authorization=auth("commission-operator"),
        body={
            "policy_id": env.business["commission_policy_id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_iso,
            "recognition_ids": [rec_a, rec_b],
        },
    )
    assert preview.status_code == 201
    lines = {line["recognition_id"]: line for line in preview.json()["lines"]}
    assert lines[rec_a]["salesperson_id"] == env.demo.actor("sales")
    assert Decimal(lines[rec_a]["sales_award"]["amount"]) > 0
    assert lines[rec_b]["salesperson_id"] is None
    assert lines[rec_b]["sales_award"]["amount"] == "0"

    # Scoped live run containing only undisputed Customer A settles cleanly.
    run_a, _ = env.create_and_approve_run(
        env.business["commission_policy_id"],
        period_start,
        period_end,
        cutoff_iso,
        recognition_ids=[rec_a],
    )
    assert run_a["state"] == "approved"
    assert run_a["version"] == 2
    entries_a = env.entries_for_run(run_a["id"])
    assert {e["calculation"]["recognition_id"] for e in entries_a} == {rec_a}


@product_gap(
    "G5",
    "preview lines, CommissionEntry and CommissionRun do not expose quality condition / quality hold fields or gates",
)
def test_uc15_d_n01_gap_g5_no_quality_hold_condition_gate_on_preview_or_run(env: BonusPlatform):
    env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()
    preview = env.raw(
        "POST",
        "/commissions/previews",
        authorization=auth("commission-operator"),
        body={
            "policy_id": env.business["commission_policy_id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_iso,
        },
    )
    assert preview.status_code == 201
    line = preview.json()["lines"][0]
    run, _ = env.create_and_approve_run(
        env.business["commission_policy_id"], period_start, period_end, cutoff_iso
    )
    entry = env.entries_for_run(run["id"])[0]
    has_quality_field = any(
        "quality" in key or "hold" in key
        for container in (line, run, entry)
        for key in container
    )
    require_spec(
        has_quality_field,
        f"line_keys={sorted(line.keys())}; run_keys={sorted(run.keys())}; entry_keys={sorted(entry.keys())}",
    )


@product_gap(
    "G6",
    "disputed M10 conversion is not projected as disputed into M12 and does not block run approval",
)
def test_uc15_d_e01_gap_g6_disputed_attribution_row_is_not_blocked_from_run_approval(env: BonusPlatform):
    cust_b = env.onboard_paid_with_disputed_conversion("member-b", "合成客戶乙", "+886900000102")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()
    rec_b = next(
        r.id for r in env.m14_snapshot().revenue_recognitions.values()
        if r.contract_id == cust_b["contract_id"]
    )
    created = env.raw(
        "POST",
        "/commissions/runs",
        authorization=auth("commission-operator"),
        body={
            "policy_id": env.business["commission_policy_id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_iso,
            "recognition_ids": [rec_b],
        },
    )
    assert created.status_code == 202
    run_id = created.json()["id"]
    env.world.tick()
    calculated = env.raw(
        "GET", f"/commissions/runs/{run_id}", authorization=auth("commission-approver")
    )
    assert calculated.status_code == 200
    assert calculated.json()["state"] == "calculated"
    approval = env.raw(
        "POST",
        f"/commissions/runs/{run_id}/approval",
        authorization=auth("commission-approver"),
        body={"decision": "approve", "reason_code": "disputed_row_test"},
        if_match=calculated.headers["ETag"],
    )
    require_spec(
        calculated.json()["exception_count"] > 0 and approval.status_code in {409, 422},
        f"exception_count={calculated.json()['exception_count']}, approval_status={approval.status_code} ({approval.json().get('state')})",
    )


@product_gap(
    "G7",
    "resolving a disputed M10 conversion emits crm.conversion_decided but M12 does not project it or recalculate that single row",
)
def test_uc15_d_e01_gap_g7_resolving_disputed_conversion_does_not_recalculate_only_disputed_row(env: BonusPlatform):
    cust_a = env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    cust_b = env.onboard_paid_with_disputed_conversion("member-b", "合成客戶乙", "+886900000102")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()
    recs_by_contract = {
        r.contract_id: r.id for r in env.m14_snapshot().revenue_recognitions.values()
    }
    rec_a = recs_by_contract[cust_a["contract_id"]]
    rec_b = recs_by_contract[cust_b["contract_id"]]

    # Settle undisputed Customer A first.
    run_a, _ = env.create_and_approve_run(
        env.business["commission_policy_id"], period_start, period_end, cutoff_iso,
        recognition_ids=[rec_a],
    )
    assert run_a["state"] == "approved"

    # Adjudicate Customer B's disputed conversion as approved via formal M10 route.
    adjudication_ev = env.demo.asset(f"adjudication {cust_b['conversion_id']}")
    resolved = env.demo.call(
        "sales-supervisor",
        "POST",
        f"/crm/conversions/{cust_b['conversion_id']}/decision",
        {
            "decision": "approve",
            "reason_code": "dispute_resolved_in_favor_of_sales",
            "approved_salesperson_id": env.demo.actor("sales"),
            "qualifying_activity_ids": [cust_b["sales_activity_id"]],
            "causality_evidence_asset_id": adjudication_ev.asset_id,
        },
        etag=cust_b["conversion_etag"],
    )
    assert resolved.body["state"] == "approved"
    assert resolved.body["version"] == 3
    env.world.tick()

    inbox_codes = [
        receipt.result_code
        for receipt in env.m12_snapshot().inbox.values()
        if receipt.event_type == "crm.conversion_decided"
    ]
    assert "conversion_projection_noted:approved" in inbox_codes

    # Re-preview Customer B after adjudication: M12 still lacks the approved conversion projection.
    re_preview = env.raw(
        "POST",
        "/commissions/previews",
        authorization=auth("commission-operator"),
        body={
            "policy_id": env.business["commission_policy_id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_iso,
            "recognition_ids": [rec_b],
        },
    )
    assert re_preview.status_code == 201
    line_b = re_preview.json()["lines"][0]
    require_spec(
        line_b["salesperson_id"] == env.demo.actor("sales")
        and Decimal(line_b["sales_award"]["amount"]) > 0,
        f"salesperson_id={line_b['salesperson_id']!r}, sales_award={line_b['sales_award']['amount']!r} after crm.conversion_decided=approved",
    )


# ---------------------------------------------------------------------------
# Stage 3: UC-15-G N01 & E01–E03
# ---------------------------------------------------------------------------


def test_uc15_g_n01_ab_comparison_policy_maker_checker_approval_and_live_run_snapshot(env: BonusPlatform):
    env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()

    # Create two synthetic trial policy drafts (A: marketing_decay_only, B: whole_pool_decay).
    create_key_a = f"policy-a-{uuid4()}"
    body_a = env.policy_body(policy_code="trial-ab-a", allocation_interpretation="marketing_decay_only")
    resp_a = env.raw(
        "POST", "/commissions/policies", authorization=auth("commission-operator"),
        body=body_a, idempotency_key=create_key_a,
    )
    assert resp_a.status_code == 201
    assert resp_a.headers["Idempotency-Replayed"] == "false"
    policy_a, etag_a = resp_a.json(), resp_a.headers["ETag"]

    resp_a_replay = env.raw(
        "POST", "/commissions/policies", authorization=auth("commission-operator"),
        body=body_a, idempotency_key=create_key_a,
    )
    assert resp_a_replay.status_code == 201
    assert resp_a_replay.headers["Idempotency-Replayed"] == "true"
    assert resp_a_replay.json()["id"] == policy_a["id"]

    policy_b, etag_b = env.create_policy(
        policy_code="trial-ab-b", allocation_interpretation="whole_pool_decay"
    )

    # Side-by-side A/B comparison binds one shared basis snapshot and never creates runs/entries.
    compare = env.raw(
        "POST",
        "/commissions/previews",
        authorization=auth("commission-operator"),
        body={
            "policy_id": policy_a["id"],
            "compare_policy_id": policy_b["id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_iso,
            "recognition_ids": [],
        },
    )
    assert compare.status_code == 201
    comp = compare.json()
    assert comp["live_payable"] is False
    assert comp["a"]["basis_sha256"] == comp["b"]["basis_sha256"] == comp["basis_sha256"]
    for side in (comp["a"], comp["b"]):
        for line in side["lines"]:
            assert (
                Decimal(line["marketing_award"]["amount"])
                + Decimal(line["sales_award"]["amount"])
                + Decimal(line["company_retained"]["amount"])
                == Decimal(line["base_pool"]["amount"])
            )
    assert len(env.m12_snapshot().runs) == 0
    assert len(env.m12_snapshot().entries) == 0

    # Policy approval negatives: maker self-approval, unauthorized role, stale ETag, hash mismatch.
    ev = env.demo.asset("policy n01 approval evidence")
    approval_body = {
        "decision": "approve",
        "policy_sha256": policy_a["policy_sha256"],
        "approved_base_pool_rate": TRIAL_RATE,
        "parameter_decision_evidence_asset_id": ev.asset_id,
        "effective_from": policy_a["effective_from"],
        "reason_code": "trial_policy_approved",
    }
    self_approve = env.raw(
        "POST", f"/commissions/policies/{policy_a['id']}/approval",
        authorization=COMMISSION_MAKER_CHECKER_AUTH, body=approval_body, if_match=etag_a,
    )
    assert self_approve.status_code == 403
    assert self_approve.json()["code"] == "maker_checker_violation"

    wrong_role = env.raw(
        "POST", f"/commissions/policies/{policy_a['id']}/approval",
        authorization=auth("finance-operator"), body=approval_body, if_match=etag_a,
    )
    assert wrong_role.status_code == 403

    stale = env.raw(
        "POST", f"/commissions/policies/{policy_a['id']}/approval",
        authorization=auth("commission-approver"), body=approval_body, if_match='"99"',
    )
    assert stale.status_code == 412
    assert stale.json()["code"] == "stale_version"
    assert stale.json()["current_version"] == 1

    bad_hash = env.raw(
        "POST", f"/commissions/policies/{policy_a['id']}/approval",
        authorization=auth("commission-approver"),
        body={**approval_body, "policy_sha256": "0" * 64},
        if_match=etag_a,
    )
    assert bad_hash.status_code == 409
    assert bad_hash.json()["code"] == "policy_content_mismatch"

    # Distinct approver approves Policy A and rejects Policy B (retired).
    approved_a = env.raw(
        "POST", f"/commissions/policies/{policy_a['id']}/approval",
        authorization=auth("commission-approver"), body=approval_body, if_match=etag_a,
    )
    assert approved_a.status_code == 200
    assert approved_a.json()["state"] == "approved"
    assert approved_a.json()["version"] == 2
    assert approved_a.json()["unresolved_parameters"] == []

    ev_b = env.demo.asset("policy b rejected")
    rejected_b = env.raw(
        "POST", f"/commissions/policies/{policy_b['id']}/approval",
        authorization=auth("commission-approver"),
        body={
            "decision": "reject",
            "policy_sha256": policy_b["policy_sha256"],
            "approved_base_pool_rate": TRIAL_RATE,
            "parameter_decision_evidence_asset_id": ev_b.asset_id,
            "effective_from": policy_b["effective_from"],
            "reason_code": "decay_mode_not_selected",
        },
        if_match=etag_b,
    )
    assert rejected_b.status_code == 200
    assert rejected_b.json()["state"] == "retired"
    assert rejected_b.json()["version"] == 2

    # Retired Policy B cannot start a live run; approved Policy A binds snapshot and still requires batch SoD.
    retired_run = env.raw(
        "POST", "/commissions/runs", authorization=auth("commission-operator"),
        body={
            "policy_id": policy_b["id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_iso,
        },
    )
    assert retired_run.status_code == 422
    assert retired_run.json()["code"] == "policy_not_approved"

    created_run = env.raw(
        "POST", "/commissions/runs", authorization=auth("commission-operator"),
        body={
            "policy_id": policy_a["id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_iso,
        },
    )
    assert created_run.status_code == 202
    run_id = created_run.json()["id"]
    env.world.tick()
    stored_run = env.m12_snapshot().runs[(env.tenant_id, run_id)]
    assert stored_run.policy_id == policy_a["id"]
    assert stored_run.policy_sha256 == approved_a.json()["policy_sha256"]
    assert any(
        ev.action == "m12.approve_commission_policy"
        and ev.aggregate_id == policy_a["id"]
        and ev.aggregate_version == 2
        and ev.result == "succeeded"
        for ev in env.m12_snapshot().audit_events
    )


def test_uc15_g_e01_unresolved_rate_or_decay_mode_blocks_formal_run_while_preserving_ab_comparison(env: BonusPlatform):
    env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()

    draft_no_rate, _ = env.create_policy(policy_code="trial-no-rate", base_pool_rate=None)
    draft_no_mode, no_mode_etag = env.create_policy(
        policy_code="trial-no-mode", allocation_interpretation="unresolved"
    )

    compare_key = f"ab-unresolved-{uuid4()}"
    compare_body = {
        "policy_id": draft_no_rate["id"],
        "compare_policy_id": draft_no_mode["id"],
        "period_start": period_start,
        "period_end": period_end,
        "revenue_cutoff_at": cutoff_iso,
        "recognition_ids": [],
    }
    compare = env.raw(
        "POST", "/commissions/previews", authorization=auth("commission-operator"),
        body=compare_body, idempotency_key=compare_key,
    )
    assert compare.status_code == 201
    assert compare.json()["live_payable"] is False
    assert "policy:base_pool_rate" in compare.json()["a"]["unapproved_assumptions"]
    assert "policy:allocation_interpretation" in compare.json()["b"]["unapproved_assumptions"]

    ev = env.demo.asset("cannot approve unresolved mode")
    approve_no_mode = env.raw(
        "POST", f"/commissions/policies/{draft_no_mode['id']}/approval",
        authorization=auth("commission-approver"),
        body={
            "decision": "approve",
            "policy_sha256": draft_no_mode["policy_sha256"],
            "approved_base_pool_rate": TRIAL_RATE,
            "parameter_decision_evidence_asset_id": ev.asset_id,
            "effective_from": draft_no_mode["effective_from"],
            "reason_code": "unresolved_mode_blocked",
        },
        if_match=no_mode_etag,
    )
    assert approve_no_mode.status_code == 409
    assert approve_no_mode.json()["code"] == "policy_unresolved_rules"

    for draft in (draft_no_rate, draft_no_mode):
        blocked = env.raw(
            "POST", "/commissions/runs", authorization=auth("commission-operator"),
            body={
                "policy_id": draft["id"],
                "period_start": period_start,
                "period_end": period_end,
                "revenue_cutoff_at": cutoff_iso,
            },
        )
        assert blocked.status_code == 422
        assert blocked.json()["code"] == "policy_not_approved"
    assert len(env.m12_snapshot().runs) == 0
    assert len(env.m12_snapshot().jobs) == 0

    # After approving a complete policy draft, formal runs unlock while prior A/B comparison stays intact.
    draft_complete, complete_etag = env.create_policy(policy_code="trial-complete")
    approved_complete, _ = env.approve_policy(draft_complete, complete_etag)
    unlocked = env.raw(
        "POST", "/commissions/runs", authorization=auth("commission-operator"),
        body={
            "policy_id": approved_complete["id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_iso,
        },
    )
    assert unlocked.status_code == 202

    replay = env.raw(
        "POST", "/commissions/previews", authorization=auth("commission-operator"),
        body=compare_body, idempotency_key=compare_key,
    )
    assert replay.status_code == 201
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == compare.json()


def test_uc15_g_e03_new_policy_version_preserves_old_run_policy_snapshot_and_paid_amounts(env: BonusPlatform):
    customer = env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    # Four weeks give 2630 TWD. Both 10% and 15% trial pools split
    # exactly at cents, isolating the policy-version check from rounding.
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_service_days(customer, 28)

    shared_code = f"trial-versioned-{uuid4().hex[:6]}"
    v1_draft, v1_etag = env.create_policy(
        policy_code=shared_code,
        base_pool_rate=TRIAL_RATE,
        allocation_interpretation="marketing_decay_only",
    )
    v1_policy, _ = env.approve_policy(v1_draft, v1_etag, approved_base_pool_rate=TRIAL_RATE)

    run1, _ = env.create_and_approve_run(v1_policy["id"], period_start, period_end, cutoff_iso)
    payable = [e for e in env.entries_for_run(run1["id"]) if e["recipient_type"] in {"marketing", "sales"}]
    batch1, batch1_etag = env.create_payout_batch([run1["id"]], period_start)
    approved_batch1, _ = env.approve_payout_batch(batch1["id"], batch1_etag)
    ack1, _, _ = env.acknowledge_payout_batch(
        approved_batch1,
        status="accepted",
        accepted_entry_ids=[e["id"] for e in payable],
        rejected_entry_ids=[],
    )
    assert ack1.status_code == 202

    before = env.m12_snapshot()
    stored_v1_before = before.policies[(env.tenant_id, v1_policy["id"])]
    stored_run1_before = before.runs[(env.tenant_id, run1["id"])]
    stored_batch1_before = before.payout_batches[(env.tenant_id, batch1["id"])]

    # Create and approve Policy v2 with higher trial rate (15%) and future effective date.
    next_year_start = seed.iso(
        env.demo.now.replace(year=env.demo.now.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    )
    v2_draft, v2_etag = env.create_policy(
        policy_code=shared_code,
        base_pool_rate=TRIAL_RATE_V2,
        allocation_interpretation="whole_pool_decay",
        effective_from=next_year_start,
    )
    v2_policy, _ = env.approve_policy(
        v2_draft, v2_etag, approved_base_pool_rate=TRIAL_RATE_V2, effective_from=next_year_start
    )
    assert env.m12_snapshot().policies[(env.tenant_id, v2_policy["id"])].policy_version == 2

    # Old Policy v1, Run 1 snapshot, entries and paid batch are completely unchanged.
    after = env.m12_snapshot()
    assert after.policies[(env.tenant_id, v1_policy["id"])] == stored_v1_before
    assert after.runs[(env.tenant_id, run1["id"])] == stored_run1_before
    assert after.payout_batches[(env.tenant_id, batch1["id"])] == stored_batch1_before
    assert after.entries == before.entries
    assert after.payout_lines == before.payout_lines

    # A/B comparison highlights cost delta between v1 and v2 without touching Run 1.
    compare = env.raw(
        "POST",
        "/commissions/previews",
        authorization=auth("commission-operator"),
        body={
            "policy_id": v1_policy["id"],
            "compare_policy_id": v2_policy["id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_iso,
            "recognition_ids": [],
        },
    )
    assert compare.status_code == 201
    assert Decimal(compare.json()["delta"]["amount"]) > 0

    # Late refund on Run 1's recognition still reverses using Policy v1 (10%: -15 / -35), NOT v2 (15%).
    recognition_id = next(iter(env.m14_snapshot().revenue_recognitions.values())).id
    refund_id, _, _, _ = env.confirm_earned_refund(customer, recognition_id, 500)
    trace = env.raw(
        "GET", f"/commissions/refunds/{refund_id}/trace", authorization=auth("commission-operator")
    )
    assert trace.status_code == 200
    by_id = {e["id"]: e["recipient_type"] for e in payable}
    for item in trace.json()["items"]:
        expected = "-15" if by_id[item["original_entry_id"]] == "marketing" else "-35"
        assert item["proposed_adjustment"] == money(expected)


def test_uc15_g_n01_gap_g8_policy_approval_allows_unresolved_age_anchor_and_year3_rule(env: BonusPlatform):
    draft, etag = env.create_policy(
        policy_code="trial-unresolved-cohort",
        age_anchor="unresolved",
        year3_assisted_marketing_rule="unresolved",
    )
    ev = env.demo.asset("approve with unresolved cohort rules")
    resp = env.raw(
        "POST",
        f"/commissions/policies/{draft['id']}/approval",
        authorization=auth("commission-approver"),
        body={
            "decision": "approve",
            "policy_sha256": draft["policy_sha256"],
            "approved_base_pool_rate": TRIAL_RATE,
            "parameter_decision_evidence_asset_id": ev.asset_id,
            "effective_from": draft["effective_from"],
            "reason_code": "incomplete_policy_test",
        },
        if_match=etag,
    )
    require_spec(
        resp.status_code in {409, 422},
        f"status={resp.status_code}, state={resp.json().get('state')!r}, unresolved_parameters={resp.json().get('unresolved_parameters')}",
    )


@product_gap(
    "G9",
    "approve_commission_policy rejects decision='request_changes' (reject retires permanently) and exposes no GET /commissions/policies/{id}",
)
def test_uc15_g_e01_gap_g9_policy_return_for_revision_not_supported(env: BonusPlatform):
    draft, etag = env.create_policy(policy_code="trial-return-revision", base_pool_rate=None)
    ev = env.demo.asset("return policy for revision")
    resp = env.raw(
        "POST",
        f"/commissions/policies/{draft['id']}/approval",
        authorization=auth("commission-approver"),
        body={
            "decision": "request_changes",
            "policy_sha256": draft["policy_sha256"],
            "approved_base_pool_rate": TRIAL_RATE,
            "parameter_decision_evidence_asset_id": ev.asset_id,
            "effective_from": draft["effective_from"],
            "reason_code": "missing_rate_return",
        },
        if_match=etag,
    )
    require_spec(
        resp.status_code == 200,
        f"status={resp.status_code}, detail={resp.json().get('detail')!r}",
    )


def test_uc15_g_e02_gap_g10_same_recognition_can_be_settled_twice_across_runs(env: BonusPlatform):
    env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()
    recognition_id = next(iter(env.m14_snapshot().revenue_recognitions.values())).id

    run1, _ = env.create_and_approve_run(
        env.business["commission_policy_id"],
        period_start,
        period_end,
        cutoff_iso,
        recognition_ids=[recognition_id],
    )
    assert run1["state"] == "approved"

    later_cutoff = seed.iso(datetime.fromisoformat(cutoff_iso.replace("Z", "+00:00")) + timedelta(seconds=1))
    run2_resp = env.raw(
        "POST",
        "/commissions/runs",
        authorization=auth("commission-operator"),
        body={
            "policy_id": env.business["commission_policy_id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": later_cutoff,
            "recognition_ids": [recognition_id],
        },
    )
    if run2_resp.status_code == 202:
        env.world.tick()
    entries_for_rec = [
        e for e in env.m12_snapshot().entries.values() if e.recognition_id == recognition_id
    ]
    require_spec(
        run2_resp.status_code in {409, 422} and len(entries_for_rec) == 3,
        f"run2_status={run2_resp.status_code}, entries_for_same_recognition={len(entries_for_rec)} (expected 3)",
    )


def test_uc15_g_e03_gap_g11_new_policy_effective_from_not_enforced_against_run_period(env: BonusPlatform):
    env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()

    next_year_start = seed.iso(
        env.demo.now.replace(year=env.demo.now.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    )
    future_draft, future_etag = env.create_policy(
        policy_code="trial-future-policy",
        base_pool_rate=TRIAL_RATE_V2,
        effective_from=next_year_start,
    )
    future_policy, _ = env.approve_policy(
        future_draft, future_etag, approved_base_pool_rate=TRIAL_RATE_V2, effective_from=next_year_start
    )
    run_resp = env.raw(
        "POST",
        "/commissions/runs",
        authorization=auth("commission-operator"),
        body={
            "policy_id": future_policy["id"],
            "period_start": period_start,
            "period_end": period_end,
            "revenue_cutoff_at": cutoff_iso,
        },
    )
    require_spec(
        run_resp.status_code in {409, 422},
        f"status={run_resp.status_code} accepted future policy effective_from={next_year_start} for period={period_start}..{period_end}",
    )


def test_uc15_g_e03_gap_g12_retroactive_policy_approval_overlapping_settled_period_is_not_guarded(env: BonusPlatform):
    env.onboard_paid("member-a", "合成客戶甲", "+886900000101", salesperson="sales")
    period_start, period_end, _rev_run, cutoff_iso = env.recognize_month()
    shared_code = f"trial-retro-{uuid4().hex[:6]}"
    v1_draft, v1_etag = env.create_policy(policy_code=shared_code, base_pool_rate=TRIAL_RATE)
    v1_policy, _ = env.approve_policy(v1_draft, v1_etag, approved_base_pool_rate=TRIAL_RATE)
    run1, _ = env.create_and_approve_run(v1_policy["id"], period_start, period_end, cutoff_iso)
    payable = [e["id"] for e in env.entries_for_run(run1["id"]) if e["recipient_type"] in {"marketing", "sales"}]
    batch1, batch1_etag = env.create_payout_batch([run1["id"]], period_start)
    approved_batch1, _ = env.approve_payout_batch(batch1["id"], batch1_etag)
    ack1, _, _ = env.acknowledge_payout_batch(
        approved_batch1, status="accepted", accepted_entry_ids=payable, rejected_entry_ids=[]
    )
    assert ack1.status_code == 202

    prior_year_start = seed.iso(
        env.demo.now.replace(year=env.demo.now.year - 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    )
    v2_draft, v2_etag = env.create_policy(
        policy_code=shared_code, base_pool_rate=TRIAL_RATE_V2, effective_from=prior_year_start
    )
    ev = env.demo.asset("retroactive policy approval without guard")
    resp = env.raw(
        "POST",
        f"/commissions/policies/{v2_draft['id']}/approval",
        authorization=auth("commission-approver"),
        body={
            "decision": "approve",
            "policy_sha256": v2_draft["policy_sha256"],
            "approved_base_pool_rate": TRIAL_RATE_V2,
            "parameter_decision_evidence_asset_id": ev.asset_id,
            "effective_from": prior_year_start,
            "reason_code": "retroactive_change_no_auth",
        },
        if_match=v2_etag,
    )
    require_spec(
        resp.status_code in {409, 422},
        f"status={resp.status_code}, state={resp.json().get('state')!r}, effective_from={resp.json().get('effective_from')!r}",
    )
