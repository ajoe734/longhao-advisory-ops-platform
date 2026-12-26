"""The refund whose result is unknown, shared by the UC-21-C suites.

Kept apart from the suites that need PostgreSQL. A suite that imports only this case runs in memory.
"""
from uuid import uuid4

from longhao_platform.synthetic_seed import Seeder, iso, run
from longhao_platform.types import utc_now
from qa.test_ux_v4_recovery import act, auth, get

SERVICE = "service-agent"
OPERATOR, FINANCE_CHECKER = "finance-operator", "finance-checker"


class Refund:
    """One approved refund whose provider call timed out."""

    def __init__(self, client, world):
        self.client, self.world = client, world
        self.summary = run(client, world)
        self.uid = self.summary["finance"]["refund_id"]
        self.seed = Seeder(client, world)
        self.provider = world.service("M14", "refund_provider")
        self.key = f"synthetic-refund:{self.uid}"
        self.provider.register(self.key, "timeout")
        self.path = f"/finance/refunds/{self.uid}"
        original = self.seed.call(OPERATOR, "GET", self.path)
        approved = self.seed.call(FINANCE_CHECKER, "POST", self.path + "/approval", {
            "decision": "approve", "reason_code": "synthetic_approval",
        }, etag=original.etag)
        self.amount = approved.body["approved_amount"]
        self.payment = original.body["original_payment_id"]
        self.execute("not_submitted")

    def execute(self, last_status):
        result = self.seed.call("refund-service", "POST", self.path + "/execution", {
            "approval_record_id": self.uid, "original_payment_id": self.payment,
            "provider_idempotency_key": self.key, "last_provider_status": last_status,
        }, etag=self.seed.call(OPERATOR, "GET", self.path).etag)
        assert result.body["state"] == "reconciliation_required"

    def read(self, who=OPERATOR):
        response = get(self.client, "refund", self.uid, who)
        assert response.status_code == 200, response.text
        return response

    def act(self, seen, who, action="query_original", **options):
        response = act(self.client, "refund", seen, who, action, **options)
        assert response.status_code == 200, response.text
        assert response.json()["version"] == seen.json()["version"] + 1
        assert self.read(who).json()["timeline"] == response.json()["timeline"]
        return response

    def refuse(self, seen, who, status, action="query_original", **options):
        before = self.read().json()
        response = act(self.client, "refund", seen, who, action, **options)
        assert response.status_code == status and "timeline" not in response.json(), response.text
        after = self.read().json()
        assert (after["version"], after["timeline"]) == (before["version"], before["timeline"])

    def request_again(self, amount):
        """Another refund request against the same payment."""
        customer = self.summary["customers"][0]
        zero = {"amount": "0.00", "currency": "TWD"}
        value = {"amount": amount, "currency": "TWD"}
        evidence = self.seed.asset("synthetic refund request", customer_id=customer["customer_id"])
        return self.client.post("/api/v1/finance/refunds", json={
            "customer_id": customer["customer_id"], "contract_id": customer["contract_id"],
            "original_payment_id": self.payment, "case_id": self.summary["service_cases"][0]["case_id"],
            "reason_code": "service_start_dispute", "requested_amount": value,
            "allocations": [{"invoice_line_ref": customer["invoice_line_id"], "recognition_id": None,
                             "unearned_amount": value, "earned_reversal_amount": zero, "tax_adjustment_amount": zero}],
            "calculation_policy_version": "refund-policy-2026.11", "customer_request_evidence_id": evidence.asset_id,
        }, headers={**auth(SERVICE), "Idempotency-Key": f"again:{uuid4()}"})

    def confirm(self, times=1):
        """The provider's verified callback for the original request."""
        body = {
            "event_id": str(uuid4()), "refund_id": self.uid, "provider_refund_ref": "synthetic-original",
            "status": "confirmed", "amount": self.amount, "provider_occurred_at": iso(utc_now()),
            "evidence_asset_id": self.seed.asset("synthetic refund callback").asset_id,
        }
        for _ in range(times):
            self.seed.call("payment-adapter", "POST", "/webhooks/refunds", body)

    def entitlements(self):
        rows = self.world.modules["M02"].repository.snapshot().entitlements.values()
        return {row.id: (row.contract_id, row.status, row.valid_until) for row in rows}

    def journals(self):
        state = self.world.modules["M14"].repository.snapshot()
        return sum(row.source_id == self.uid for row in state.journals.values())
