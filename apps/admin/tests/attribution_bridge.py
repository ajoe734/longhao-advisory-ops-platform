"""In-process transport for the UC-12 screen tests. No listener or external service.

``control`` lines stand in for what other people and systems do: HR, the payment provider, finance
and the contract events M11 consumes. They use the same commands as the UC-12 behaviour tests.
"""
from datetime import datetime, timedelta, timezone
import json
import sys
from uuid import uuid4

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import iso, onboard_customer, seed_configuration
from longhao_platform.synthetic_world import existing_world
from modules.crm.domain import DependencyUnavailableError
from tests.modules.ownership_pool import test_ux5_attribution_subflow_behavior as uc12

runtime = PlatformRuntime.bootstrap()


def utc():
    return datetime.now(timezone.utc)


class Controls:
    def __init__(self, client):
        self.desk = uc12.Desk(client, existing_world(runtime))
        self.inputs = self.desk.m10.source_inputs
        self.signals, self.assignees = self.inputs.signals, self.inputs.assignees

    def people(self):
        return {name: self.desk.actor(name) for name in uc12.SALES}

    def feed(self, down):
        def unavailable(tenant, source):
            raise DependencyUnavailableError("synthetic feed outage")

        self.inputs.signals = unavailable if down else self.signals

    def nobody(self, away):
        self.inputs.assignees = (lambda tenant, at: ()) if away else self.assignees

    def leave(self, person):
        self.desk.policy()
        self.desk.call("hr-operator", "POST", "/ownership/departures", {
            "employee_id": self.desk.actor(person), "effective_at": iso(utc()), "reason_code": "resignation",
            "hr_evidence_asset_id": self.desk.asset("合成離職證明").asset_id})

    def later(self, days):
        self.desk.m10._clock = lambda: utc() + timedelta(days=days)

    def deal(self, hold):
        self.made = uc12.source_deal(self.desk, hold_payment=hold)
        return {"seller": self.made["seller"], "other": self.made["other"], "path": self.made["opportunity"],
                "seller_id": self.desk.actor(self.made["seller"])}

    def settle(self):
        self.desk.call("payment-adapter", "POST", "/webhooks/payments", self.made["callback"],
                       headers=self.desk.webhook_headers("payment-provider-01"))

    def claim(self):
        self.claimed, self.decision = uc12.claimed(self.desk, self.made)

    def approve(self):
        conversion = self.desk.read(uc12.CHECKER, self.made["opportunity"] + "/source-case")["conversion"]
        self.desk.call(uc12.CHECKER, "POST", self.decision, self.desk.ruling("approve", self.made["seller"]),
                       etag=f'"{conversion["version"]}"')

    def refund(self):
        with uc12.earned_refund_window():
            _closed, entries = self.desk.month_close(self.made["business"])
        request = uc12.refund_body(self.desk, self.made, 500, recognition=entries[0]["calculation"]["recognition_id"], earned=500)
        _path, refund, _key = uc12.approve_and_send(self.desk, request)
        uc12.send_callback(self.desk, uc12.confirmed_callback(self.desk, refund, 500)[0])
        return "500"

    def pool(self):
        """A served self-service customer, a lapsed one and a held one."""
        desk, now = self.desk, utc()
        desk.policy()
        served = onboard_customer(desk, seed_configuration(desk), "member-a", "合成客戶甲", "+886900000101")["customer_id"]
        desk.contract_event(served, now - timedelta(days=40), now - timedelta(days=10))
        ids = {}
        # The held customer is known to M11 only, so nothing but the list can name them.
        for key, customer in (("lapsed", desk.customer("member-b", "合成客戶乙")), ("held", str(uuid4()))):
            desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
            ids[key], = [row["id"] for row in desk.entries(customer)]
            if key == "held":
                desk.m11.restriction.restrict(desk.world.tenant_id, customer, source="aml")
        return ids

    def lapsing(self):
        """A lapsed customer whom a salesperson has kept since before the time the page evaluates."""
        desk, now = self.desk, utc()
        consumer = desk.world.modules["M11"].consumer
        clocks = [(row, row._clock) for row in (desk.m11, consumer) if hasattr(row, "_clock")]
        for row, _clock in clocks:
            row._clock = lambda: now - timedelta(hours=2)
        desk.policy()
        customer = desk.customer()
        desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
        desk.m11._clock = lambda: now - timedelta(hours=1)
        desk.assign(customer, "sales")
        for row, clock in clocks:
            row._clock = clock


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
