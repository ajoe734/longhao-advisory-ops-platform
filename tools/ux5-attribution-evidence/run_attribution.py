"""UC-12 / S12 synthetic evidence. Only ``collect`` drives the hosted browsers."""
import argparse
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
from uuid import uuid4
import zlib

PRODUCT = "72ec973a42b4e3a4f9af4533e1ce490bb896a286"
HERE = Path(__file__).resolve().parent
DRIVER = HERE / "attribution.mjs"
LEDGER = HERE.parents[1] / "project/reviews/2026-12-15-ux5"
CHANNELS = {"chrome": "chrome.exe", "msedge": "msedge.exe"}
TARGET = dict(os="win32", channels=list(CHANNELS), width=1440, height=900, locale="zh-TW", zone="Asia/Taipei")
STATUSES = {"passed": "通過", "failed": "失敗", "not_run": "未執行", "tool_error": "工具錯誤"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


# ------------------------------------------------------------ synthetic world
class Controls:
    """What other systems and people do. Everything with a published route goes through that route.

    The rest is the synthetic upstream the product's own UC-12 tests replace: clocks, the source
    feed, assignees, offers, the restriction flag and M02 contract events.
    """

    def __init__(self, desk, runtime, cases):
        self.s, self.runtime, self.cases = desk, runtime, cases
        self.inputs = desk.m10.source_inputs
        require(self.inputs.is_fake, "requires the synthetic source provider")
        self.original = {name: getattr(self.inputs, name) for name in ("signals", "assignees")}

    def start(self, at):
        """A fixed M10 day, so that one batch never straddles two months."""
        self.now = datetime.fromisoformat(at)
        self.s.m10._clock = lambda: self.now

    def advance(self, hours):
        self.now += timedelta(hours=hours)

    def policy(self, approved):
        return self.s.policy(approved=approved).body["policy_version"]

    def lead(self):
        """The first S01 event belongs to a real M01 customer."""
        customer = self.s.customer()
        self.s.lead(customer)
        return customer

    def leads(self, count, fields):
        self.s.leads(count, self.now, **fields)

    def stop(self, index):
        signal = list(self.inputs.signal_records.values())[index]
        self.s.call("service-agent", "POST", "/crm/suppressions", {
            "customer_id": signal.customer_id, "scope": "sales_contact", "reason_category": "customer_request",
            "reason_ref": self.s.asset("合成停止聯絡要求", customer_id=signal.customer_id).asset_id, "expires_at": None})
        return signal.customer_id

    def consent(self, customer, granted):
        proof = self.s.asset("合成聯絡意願", customer_id=customer)
        current = self.s.call("cms-operator", "GET", f"/customers/{customer}")
        self.s.call("member-a", "POST", f"/customers/{customer}/consents", {
            "purpose": "marketing", "document_version": f"synthetic-{granted}", "document_sha256": proof.sha256,
            "evidence_asset_id": proof.asset_id, "granted": granted}, etag=current.etag)

    def feed(self, down):
        from modules.crm.domain import DependencyUnavailableError

        def unavailable(tenant, source):
            raise DependencyUnavailableError("synthetic feed outage")
        self.inputs.signals = unavailable if down else self.original["signals"]

    def staffing(self, available):
        self.inputs.assignees = self.original["assignees"] if available else lambda tenant, at: ()

    def offer(self, version, amount):
        offers = self.cases.OFFERS
        offers["online"] = replace(offers["online"], version=version, amount=amount)

    def assign(self, customer, person):
        return self.s.assign(customer, person).body["id"]

    def depart(self, person):
        return self.s.call("hr-operator", "POST", "/ownership/departures", {
            "employee_id": self.s.actor(person), "effective_at": self.cases.iso(datetime.now(timezone.utc)),
            "hr_evidence_asset_id": self.s.asset("合成離職證明").asset_id, "reason_code": "resignation"}).body

    def deal(self, hold):
        """A recommended case, two-way evidence, then the customer's own application and payment."""
        self.sale = self.cases.source_deal(self.s, hold_payment=hold)
        sale = self.sale
        return {**{key: sale[key] for key in ("application_id", "contract_id", "contract_service_id", "payment_id",
                                              "customer_id", "seller", "other")},
                "opportunity_id": sale["opportunity"].split("/")[-1], "activity_id": sale["activity"].body["id"]}

    def pay(self):
        """The provider reports the original payment. Nothing is charged again."""
        self.s.call("payment-adapter", "POST", "/webhooks/payments", self.sale["callback"],
                    headers=self.s.webhook_headers("payment-provider-01"))

    def approve(self):
        claim, path = self.cases.claimed(self.s, self.sale)
        decided = self.s.call("sales-supervisor", "POST", path, self.s.ruling("approve", self.sale["seller"]), etag=claim.etag)
        return decided.body

    def rivals(self):
        """One deal on a manually opened case. The published API accepts a claim from each salesperson."""
        cases, desk = self.cases, self.s
        configuration = cases.seed_configuration(desk)
        cases.seed_business_configuration(desk)
        original = cases.synthetic_seed._claim_conversion
        cases.synthetic_seed._claim_conversion = lambda *args: {}
        try:
            deal = cases.onboard_customer(desk, configuration, "member-a", "合成客戶甲", "+886900000101", salesperson="sales")
        finally:
            cases.synthetic_seed._claim_conversion = original
        path = f"/crm/opportunities/{deal['opportunity_id']}"
        for person in cases.SALES:
            etag = desk.call("sales-supervisor", "GET", path).etag
            claim = desk.call(person, "POST", path + "/conversion-claims",
                              desk.claim_body(person, deal, deal["sales_activity_id"]), etag=etag).body
        return {"opportunity_id": deal["opportunity_id"], "conversion_id": claim["id"], "state": claim["state"],
                "claimants": [desk.actor(person) for person in cases.SALES]}

    def member(self, seller=None):
        """A customer with an effective contract. Without a seller nobody followed the application up."""
        self.configuration = self.cases.seed_configuration(self.s)
        self.business = self.cases.seed_business_configuration(self.s)
        return self.cases.onboard_customer(self.s, self.configuration, "member-a", "合成客戶甲", "+886900000101")["customer_id"]

    def month(self, earned):
        business = getattr(self, "business", None) or self.sale["business"]
        with self.cases.earned_refund_window() if earned else nullcontext():
            closed, self.entries = self.s.month_close(business)
        batch = self.s.read("commission-approver", f"/commissions/payout-batches/{closed['payout_batch_id']}")
        return {"run": closed["commission_run_id"], "batch": batch["state"],
                "entries": [{"id": row["id"], "state": row["state"], "type": row["recipient_type"], "recipient": row["recipient_id"],
                             "amount": row["amount"]["amount"], "conversion": row["calculation"]["conversion_id"]} for row in self.entries]}

    def refund(self):
        """A confirmed refund of earned revenue, then the termination. Returns what the adjustment form asks for."""
        cases, desk = self.cases, self.s
        recognition = self.entries[0]["calculation"]["recognition_id"]
        _path, refund, _key = cases.approve_and_send(desk, cases.refund_body(desk, self.sale, 500, recognition=recognition, earned=500))
        callback, receipt = cases.confirmed_callback(desk, refund, 500)
        cases.send_callback(desk, callback)
        desk.terminate(self.sale)
        item = next(row for row in desk.read("commission-operator", f"/commissions/refunds/{refund}/trace")["items"]
                    if row["original_recipient_id"] == desk.actor(self.sale["seller"]))
        return {"refund": refund, "recognition": recognition, "entry": item["original_entry_id"], "evidence": receipt,
                "amount": item["proposed_adjustment"]["amount"], "recipient": item["original_recipient_id"]}

    def commission_draft(self):
        """Every business parameter of this version is still undecided."""
        return self.s.call("commission-operator", "POST", "/commissions/policies", {
            "policy_code": "synthetic-undecided", "effective_from": self.cases.iso(self.s.now.replace(day=1, hour=0)),
            "base_pool_rate": None, "marketing_year_1": "1.0", "marketing_year_2": "0.5", "marketing_year_3_auto": "0.25",
            "assisted_marketing_share": "0.3", "assisted_sales_share": "0.7", "allocation_interpretation": "unresolved",
            "age_anchor": "unresolved", "service_lineage_rule": "unresolved", "year3_assisted_marketing_rule": "unresolved",
            "pool_policy_version": "company_pool_lapse:1", "recognition_policy_version": "service_period_straight_line_v1",
            "rounding_mode": "ROUND_HALF_UP", "rounding_scale": 2}).body["id"]

    def coverage(self, customer):
        """M02 reports a monthly plan that has ended and an annual plan still in force."""
        now = datetime.now(timezone.utc)
        self.s.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
        self.s.contract_event(customer, now - timedelta(days=40), now + timedelta(days=325))

    def restrict(self, customer, on):
        port = self.s.service("M11", "restriction")
        (port.restrict if on else port.clear)(self.s.world.tenant_id, customer)

    def asset(self, label):
        return self.s.asset(label).asset_id

    def deliveries(self):
        """Which module received which event, from the synthetic relay."""
        return [[row.event_type, row.target, row.status] for row in self.s.world.deliveries
                if row.event_type.startswith(("crm.", "ownership."))]

    def outsider(self):
        """A supervisor of another tenant, known to the synthetic identity provider only."""
        from longhao_platform.types import Principal

        base, token = self.runtime.base_authenticator, "Bearer other-synthetic-tenant"
        other = Principal(uuid4(), uuid4(), "other-tenant@synthetic.invalid", frozenset({"sales_supervisor", "sales"}))
        personas, authenticate = base.personas(), base.authenticate
        base.personas = lambda: [*personas, {
            "key": "other-tenant", "label": "他租戶業務主管", "group": "他租戶", "roles": sorted(other.roles), "actor_type": "human",
            "actor_id": str(other.actor_id), "authorization": token}]
        base.authenticate = lambda request: other if request.headers.get("authorization") == token else authenticate(request)
        return str(other.tenant_id)


def bridge():
    """Serve one fresh in-process world over stdio. There is no listener."""
    sys.path[:0] = [str(Path.cwd()), str(Path("apps/api/src").resolve())]
    os.environ["LONGHAO_DECISION_SQLITE_PATH"] = ":memory:"
    from tests.modules.ownership_pool import test_ux5_attribution_subflow_behavior as cases

    runtime = cases.PlatformRuntime.bootstrap()
    with cases.TestClient(cases.create_app(runtime), raise_server_exceptions=False) as client:
        desk = cases.Desk(client, cases.existing_world(runtime))
        controls = Controls(desk, runtime, cases)
        for line in sys.stdin:
            message = json.loads(line)
            if "control" in message:
                require(not message["control"].startswith("_"), "fixture")
                seen = len(desk.log)
                value = getattr(controls, message["control"])(*message["args"])
                result = {"value": value, "requests": desk.log[seen:]}
            else:
                path = message["path"]
                require(path.startswith(("/api/v1/", "/internal/platform/", "/health")) and "://" not in path, "local HTTP")
                response = client.request(message["method"], path, headers=message["headers"],
                                          content=message["body"], follow_redirects=False)
                result = {"status": response.status_code, "raw": response.content.decode("utf-8"),
                          "headers": {k: v for k, v in response.headers.items()
                                      if k in ("etag", "idempotency-replayed", "content-type", "x-correlation-id")}}
            print(json.dumps(result), flush=True)
