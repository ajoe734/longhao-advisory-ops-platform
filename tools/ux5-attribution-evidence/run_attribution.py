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

CHANNELS = {"chrome": "chrome.exe", "msedge": "msedge.exe"}
TARGET = dict(os="win32", channels=list(CHANNELS), width=1440, height=900, locale="zh-TW", zone="Asia/Taipei")



def require(ok, reason):
    if not ok:
        raise ValueError(reason)


# ------------------------------------------------------------ synthetic world
class Controls:
    """What other systems and people do. Everything with a published route goes through that route.

    The rest is the synthetic upstream the product's own UC-12 tests replace: clocks, the source
    feed, assignees, the restriction flag and M02 contract events.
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

    def compare(self):
        from unittest.mock import patch

        desk, cases = self.s, self.cases
        self.start("2030-01-10T00:00:00+00:00")
        desk.generate()
        cases.enact(desk, self, 2, '"1"')
        desk.generate()
        with patch.dict(cases.OFFERS, online=replace(cases.OFFERS["online"], version="offer-next", amount="9000.00")):
            self.leads(6, {"campaign": "新活動"})
            desk.generate()
        self.advance(192)
        return dict(mixed=True)

    def grow_sample(self):
        self.leads(4, {"segment": "既有客戶"})
        self.s.generate()
        self.advance(192)

    def comparable(self):
        self.leads(6, {})
        self.s.generate()
        self.advance(192)

    def member(self):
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
                "recognition": self.entries[0]["calculation"]["recognition_id"],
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
            "rounding_mode": "ROUND_HALF_UP", "rounding_scale": 2}).body

    def restrict(self, customer, on):
        port = self.s.service("M11", "restriction")
        (port.restrict if on else port.clear)(self.s.world.tenant_id, customer)

    def redevelopment(self):
        """Prepare a separate case after claim. Never credit this setup as a UI creation."""
        cases, desk = self.cases, self.s
        self.configuration = cases.seed_configuration(desk)
        self.business = cases.seed_business_configuration(desk)
        self.first = cases.onboard_customer(desk, self.configuration, "member-a", "合成客戶甲",
                                            "+886900000101", salesperson="sales")
        customer = self.first["customer_id"]
        desk.assign(customer, "sales")
        self.depart("sales")
        _, path, etag = desk.available(customer)
        seller = "sales-2"
        desk.call(seller, "POST", path, desk.pool_claim(seller), etag=etag)
        opened = desk.call(seller, "POST", "/crm/opportunities", {
            "customer_id": customer, "type": "reactivation", "service_code": cases.synthetic_seed.SERVICE_CODE,
            "reason_code": "pool_redevelopment", "owner_id": desk.actor(seller),
            "due_at": cases.iso(desk.now + timedelta(days=5))})
        return dict(customer=customer, seller=seller, opportunity_id=opened.body["id"],
                    previous=self.first["contract_id"], notes=desk.asset("合成需求面談").asset_id,
                    reply=desk.asset("合成客戶回應").asset_id)

    def renewal(self):
        self.s.now = datetime.now(timezone.utc)
        second = self.cases.onboard_customer(self.s, self.configuration, "member-a", "合成客戶甲", "+886900000101")
        require(second["customer_id"] == self.first["customer_id"] and
                second["contract_id"] != self.first["contract_id"], "distinct contract for same customer")
        return {key: second[key] for key in ("application_id", "contract_id", "contract_service_id", "payment_id")}

    def prepare(self, scene):
        desk = self.s
        if scene in ("existing", "claim", "race", "coverage", "draftPool", "restricted"):
            self.policy(scene != "draftPool")
            customer = desk.customer()
            now = datetime.now(timezone.utc)
            desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
            if scene == "existing":
                _, path, etag = desk.available(customer)
                desk.call("sales", "POST", path, desk.pool_claim("sales"), etag=etag)
                opened = desk.call("sales", "POST", "/crm/opportunities", {
                    "customer_id": customer, "type": "reactivation", "service_code": self.cases.synthetic_seed.SERVICE_CODE,
                    "reason_code": "pool_redevelopment", "owner_id": desk.actor("sales"),
                    "due_at": self.cases.iso(desk.now + timedelta(days=5))})
                return dict(customer=customer, existing=opened.body["id"])
            if scene == "coverage":
                desk.contract_event(customer, now - timedelta(days=40), now + timedelta(days=325))
            if scene == "restricted":
                self.restrict(customer, True)
            if scene in ("draftPool", "coverage"):
                desk.assign(customer, "sales")
            return dict(customer=customer, policy="company_pool_lapse:1")
        if scene == "redevelop":
            return self.redevelopment()
        if scene == "self":
            return dict(customer=self.member())
        if scene == "compare":
            return self.compare()
        if scene in ("dispute", "reject", "award", "rival"):
            result = self.deal(False)
            result.update(customer=result["customer_id"], ruling=desk.ruling("approve", result["seller"]))
            if scene == "award":
                self.assign(result["customer"], result["other"])
            return result
        if scene in ("deal", "payment", "refund", "entries", "undecided"):
            result = self.deal(scene == "payment")
            if scene == "payment":
                claim, path = self.cases.claimed(desk, self.sale)
                result.update(claim=claim.body, decision_path=path, ruling=desk.ruling("approve", result["seller"]))
            if scene == "undecided":
                result.update(policy=self.commission_draft(), evidence=desk.asset("合成政策證據").asset_id)
            if scene in ("refund", "entries", "undecided"):
                result["decision"] = self.approve()
                self.assign(result["customer_id"], result["seller"])
                result["month"] = self.month(True)
                if scene == "refund":
                    result["adjustment"] = self.refund()
            return result
        if scene in ("excluded", "sampling"):
            self.start("2030-01-10T00:00:00+00:00")
            self.leads(1, {})
            key = next(reversed(self.inputs.signal_records))
            self.inputs.signal_records[key] = replace(self.inputs.signal_records[key], consent_evidence_id=None)
            return dict(excluded=key)
        if scene == "capacity":
            self.staffing(False)
        if scene == "small":
            self.start("2030-01-10T00:00:00+00:00")
            self.leads(2, {"segment": "既有客戶"})
        if scene in ("mature", "small", "early"):
            self.start("2030-01-10T00:00:00+00:00")
            rows = desk.generate()
            if scene != "early":
                self.advance(192)
            return dict(rows=rows, sellers=[desk.seller(r) for r in rows])
        if scene in ("contact", "miss", "denied", "tenant", "stop", "departure", "promise", "unknown", "interested", "decline", "correct", "returnList", "release"):
            customer = self.lead()
            row = next(r for r in desk.generate() if r["customer_id"] == customer)
            seller = desk.seller(row)
            if scene == "contact":
                self.policy(True)
                self.assign(customer, next(x for x in self.cases.SALES if x != seller))
            if scene in ("departure", "release"):
                self.policy(True)
                self.assign(customer, seller)
                if scene == "departure":
                    self.depart(seller)
            if scene == "promise":
                return dict(customer=customer, opportunity_id=row["opportunity_id"], seller=seller,
                            evidence=desk.asset("合成承諾覆核").asset_id)
            if scene == "tenant":
                tenant = self.outsider()
            return dict(customer=customer, tenant=tenant if scene == "tenant" else None, opportunity_id=row["opportunity_id"], seller=seller,
                        other=next(x for x in self.cases.SALES if x != seller))
        return {}

    def next_batch(self, effective):
        self.start(effective)
        self.advance(1)
        self.leads(1, {"campaign": "合成新批次"})
        return next(reversed(self.inputs.signal_records))

    def snapshot(self):
        # Compare the actual repositories, including idempotency and outbox.
        books = self.s.books()
        # M12 also acknowledges the ownership event. Preserve this receipt separately.
        books["inbox"] = books["M12"].pop("inbox")
        books["conversions"] = books["M10"]["conversions"]
        result = {name: digest(repr(value).encode()) for name, value in books.items()}
        result["counts"] = {key: len(books["M12"][key]) for key in
                            ("entries", "adjustments", "runs", "payout_batches", "payout_lines", "pending_adjustment_drafts")}
        result["counts"]["conversions"] = len(books["conversions"])
        return result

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
        setup = []
        identities = {person["authorization"]: person for person in runtime.base_authenticator.personas()}

        def record_setup(response):
            request = response.request
            if not request.url.path.startswith(("/api/v1/crm/", "/api/v1/ownership/", "/api/v1/commissions/",
                                               "/api/v1/contracts/", "/api/v1/finance/payment-intents")):
                return
            person = identities.get(request.headers.get("authorization"), {})
            setup.append(dict(role=person.get("key"), actor=person.get("actor_id"), method=request.method,
                              path=request.url.raw_path.decode(), match=request.headers.get("if-match"),
                              key=request.headers.get("idempotency-key"), body=request.content.decode(),
                              status=response.status_code, raw=response.read().decode(), etag=response.headers.get("etag")))

        for line in sys.stdin:
            if not line.strip():
                continue
            message = json.loads(line)
            if "control" in message:
                require(message["control"] in {"prepare", "next_batch", "pay", "feed", "staffing", "consent",
                                                "restrict", "comparable", "grow_sample", "renewal"}, "fixture")
                seen = len(desk.log)
                setup.clear()
                client.event_hooks["response"].append(record_setup)
                try:
                    value = getattr(controls, message["control"])(*message["args"])
                    result = {"value": value, "requests": desk.log[seen:], "http": setup}
                except Exception as exc:
                    result = {"error": str(exc), "requests": desk.log[seen:], "http": setup}
                finally:
                    client.event_hooks["response"].remove(record_setup)
            else:
                path = message["path"]
                require(path.startswith(("/api/v1/", "/internal/platform/", "/health")) and "://" not in path, "local HTTP")
                before = controls.snapshot() if message["method"] == "POST" or message.get("readback") else None
                response = client.request(message["method"], path, headers=message["headers"],
                                          content=message["body"], follow_redirects=False)
                result = {"before": before, "after": controls.snapshot() if message["method"] == "POST" else None, "status": response.status_code, "raw": response.content.decode("utf-8"),
                          "headers": {k: v for k, v in response.headers.items()
                                      if k in ("etag", "idempotency-replayed", "content-type", "x-correlation-id")}}
            print(json.dumps(result), flush=True)


def digest(data):
    return sha256(data).hexdigest()


def png(data):
    require(data.startswith(b"\x89PNG\r\n\x1a\n"), "PNG signature")
    pos, pixels, colors = 8, bytearray(), None
    while pos < len(data):
        require(pos + 12 <= len(data), "truncated PNG")
        size, tag = struct.unpack(">I4s", data[pos:pos+8])
        end = pos + 8 + size
        block = data[pos+8:end]
        require(zlib.crc32(tag + block) == int.from_bytes(data[end:end+4], "big"), "PNG CRC")
        if pos == 8:
            width, height, depth, colors, comp, filt, interlace = struct.unpack(">IIBBBBB", block)
            require(tag == b"IHDR" and (width, height, depth, comp, filt, interlace) == (1440, 900, 8, 0, 0, 0)
                    and colors in (2, 6), "PNG viewport")
        if tag == b"IDAT":
            pixels.extend(block)
        pos = end + 4
        if tag == b"IEND":
            require(pos == len(data) and not size, "PNG end")
            break
    require(tag == b"IEND", "incomplete PNG")
    stride = 1 + 1440 * (3 if colors == 2 else 4)
    raw = zlib.decompress(pixels)
    require(len(raw) == stride * 900 and max(raw[::stride]) <= 4, "PNG pixels")


def check_capture(trace):
    label = trace["scene"]
    require(not trace.get("error") and not trace.get("failure") and not trace["errors"], label + " capture error")
    require(trace["shots"] and all(
        (s["locale"], s["lang"], s["zone"]) == ("zh-TW", "zh-Hant", "Asia/Taipei")
        for s in trace["shots"]), label + " missing or wrong locale screenshots")
    require(any(c["via"] == "ui" and c.get("status") and c.get("raw")
                for c in trace["calls"]), label + " missing UI HTTP")


def verify(root, meta, expected, *, audit=False):
    data = (root / "receipt.json").read_bytes()
    require(digest(data) == expected, "console digest")
    receipt = json.loads(data)
    require(receipt["meta"] == meta and receipt["target"] == TARGET, "run identity")
    for channel, executable in CHANNELS.items():
        folder = root / channel
        require(channel in receipt["channels"], "missing browser")
        index = receipt["channels"][channel]
        require(index["browser"]["executable"] == executable, "browser")
        for name, checksum in index["files"].items():
            require(re.fullmatch(r"[A-Za-z0-9_-]+\.(png|json)", name), "filename")
            content = (folder / name).read_bytes()
            require(digest(content) == checksum, name)
            if name.endswith(".png"):
                png(content)
    passed = all(not row["dateLimits"] and row["totals"]["passed"] == row["totals"]["total"] for row in receipt["channels"].values())
    replay = subprocess.run(["node", str(DRIVER), "verify", str(root), json.dumps(meta), expected],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    require(replay.returncode == (0 if passed else 1) and not replay.stderr, replay.stderr or "replay mismatch")
    if audit:
        for channel, index in receipt["channels"].items():
            require(not index["toolErrors"], channel + " tool errors")
            for name in index["files"]:
                if name.endswith(".json") and name != "browser.json":
                    check_capture(json.loads((root / channel / name).read_bytes()))
            print(channel, index["totals"])
    return passed


def main():
    if sys.argv[1:] == ["bridge"]:
        return bridge()
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["collect", "verify", "audit"])
    for field in ("product-sha", "tool-sha", "run", "attempt"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--sha256")
    parser.add_argument("--root", type=Path, default=Path("evidence"))
    args = parser.parse_args()
    meta = dict(product=args.product_sha, tool=args.tool_sha, run=args.run, attempt=args.attempt)
    require(meta["product"] == PRODUCT and re.fullmatch("[a-f0-9]{40}", meta["tool"])
            and PRODUCT != meta["tool"] and all(re.fullmatch("[1-9][0-9]*", meta[x]) for x in ("run", "attempt")), "revisions")
    root = args.root.resolve()
    if args.operation == "collect":
        require(sys.platform == "win32" and os.getenv("GITHUB_ACTIONS") == "true", "Windows Actions only")
        for path, key in ((HERE, "tool"), ("product", "product")):
            require(subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip() == meta[key], key)
        root.mkdir()
        (root / "run.json").write_text(json.dumps(dict(meta=meta, target=TARGET)))
        result = subprocess.run(["node", str(DRIVER), "collect", str(root), sys.executable], cwd="product")
        receipt = root / "receipt.json"
        if receipt.exists():
            print("Receipt SHA256", digest(receipt.read_bytes()), flush=True)
        result.check_returncode()
    elif args.operation == "audit":
        passed = verify(root, meta, args.sha256, audit=True)
        if not passed:
            print("::warning::產品驗收未通過。此 PR 僅檢查收證工具，逐項結果見 report.md")
    elif not verify(root, meta, args.sha256):
        raise SystemExit("完整收據含未通過項目，請查逐項結果")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, struct.error, zlib.error, subprocess.CalledProcessError) as exc:
        print("收證工具或完整性錯誤", exc, file=sys.stderr)
        sys.exit(2)
