"""In-process transport for the UC-11 screen tests. No listener or external service.

Requests run through the composed FastAPI app. ``control`` lines stand in for what other
systems do: the upstream feed, plan capacity, undecided policy values and the service desk.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import sys
from uuid import uuid4

from fastapi.testclient import TestClient

from longhao_platform import synthetic_seed as seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.crm.domain import DependencyUnavailableError
from modules.crm.source_policy import Capacity, DemandEvidence
from modules.crm.synthetic_sources import OFFERS
from qa.test_ux_v4_crm import reassess
from qa.test_ux_v4_service import handoff, open_case, verified_call

runtime = PlatformRuntime.bootstrap()


class Controls:
    def __init__(self, client):
        self.s = seed.Seeder(client, existing_world(runtime))
        self.inputs = self.s.service("M10", "service").source_inputs
        self.original = {name: getattr(self.inputs, name) for name in ("signals", "initial_rule", "capacity")}

    def member(self, level):
        """One member holding an effective contract at this level."""
        seed.SERVICE_CODE = OFFERS[level].service_code
        row = seed.onboard_customer(self.s, seed.seed_configuration(self.s), "member-a", "合成會員", "+886900000301",
                                    annual_fee=OFFERS[level].amount)
        assert row["stage"] == "effective"
        self.enrolled = row
        return row["customer_id"]

    def renewal_window(self):
        from tests.diagnostics.test_ux5_opportunity_subflow_exceptions import at, ends_at, originals

        self.contract, rights = originals(self.s, self.enrolled)
        at(self.s, ends_at(rights) - timedelta(days=20))

    def pay_renewal(self, amount="24000.00"):
        from tests.diagnostics.test_ux5_opportunity_subflow_exceptions import payment_intent, payment_result, renewal_invoice

        invoice = renewal_invoice(self.s, self.enrolled, self.contract)
        paid, failed = [payment_intent(self.s, self.enrolled, invoice, amount) for _ in range(2)]
        payment_result(self.s, paid, "paid", amount)
        payment_result(self.s, failed, "failed", amount)
        return paid["id"] if amount == "24000.00" else failed["id"]

    def reassess(self, *levels):
        """The suitability reviewer assesses that member for these services."""
        return reassess(self.s, self.enrolled, *(OFFERS[level].service_code for level in levels)).body["id"]

    def feed(self, down):
        def unavailable(tenant, source):
            raise DependencyUnavailableError("synthetic feed outage")

        self.inputs.signals = unavailable if down else self.original["signals"]

    def ask(self, source, customer, new):
        """The same customer again, as a new event: with a new question, or with the one already on file."""
        first, = [row for row in self.original["signals"](self.s.world.tenant_id, source) if row.customer_id == customer]
        now = datetime.now(timezone.utc)
        demand = DemandEvidence(str(uuid4()), "request", "合成新要求：希望每月說明研究", now) if new else first.demand
        event = replace(first, id=str(uuid4()), occurred_at=now, demand=demand)
        self.inputs.signals = lambda tenant, wanted: (event,) if wanted == source else ()
        return event.id

    def hold(self, customer, level):
        """M02 already gives this customer the service of this level."""
        def grant(state):
            row, = [item for item in state.entitlements.values() if item.customer_id == customer]
            added = replace(row, id=str(uuid4()), feature_code=OFFERS[level].service_code)
            state.entitlements[added.tenant_id, added.id] = added
            return added.id
        return self.s.world.modules["M02"].repository.atomic(grant)

    def undecided(self, source):
        def initial(tenant, wanted):
            rule = self.original["initial_rule"](tenant, wanted)
            return replace(rule, settings=replace(rule.settings, observation_window_days=None)) if wanted == source else rule

        self.inputs.initial_rule = initial

    def capacity(self, status):
        self.inputs.capacity = (lambda tenant, offer, at: Capacity(status)) if status else self.original["capacity"]

    def complaint(self, customer):
        return open_case(self.s, customer, "complaint").body["id"]

    def solve(self, case):
        etag = self.s.call("service-agent", "GET", f"/service-cases/{case}").etag
        moved = handoff(self.s, case, etag, "compliance", self.s.asset("合成交接").asset_id, target=self.s.actor("compliance-reviewer"))
        notice = verified_call(self.s, case, moved.etag)
        ready = self.s.call("compliance-reviewer", "GET", f"/service-cases/{case}")
        self.s.call("compliance-reviewer", "POST", f"/service-cases/{case}/resolution", {
            "resolution_code": "independent_review_done", "resolution_summary": "合成履約問題已處理",
            "customer_notice_evidence_id": notice}, etag=ready.etag)

    def stop(self, customer):
        self.s.call("service-agent", "POST", "/crm/suppressions", {
            "customer_id": customer, "scope": "sales_contact", "reason_category": "customer_request",
            "reason_ref": self.s.asset("合成停止聯絡要求", customer_id=customer).asset_id, "expires_at": None})


with TestClient(create_app(runtime)) as client:
    controls = Controls(client)
    for line in sys.stdin:
        request = json.loads(line)
        if "control" in request:
            answer = {"value": getattr(controls, request["control"])(*request["args"])}
        else:
            response = client.request(request["method"], request["path"], headers=request["headers"], content=request.get("body"))
            answer = {"status": response.status_code, "body": response.json(), "etag": response.headers.get("ETag")}
        print(json.dumps(answer), flush=True)
