// node tests/modules/refund/ux5-refund-intent.repro.mjs [--control]
// Real admin entry and M14 HTTP handlers. TestClient uses stdio, never a listener.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { once } from "node:events";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const root = new URL("../../../", import.meta.url);
const admin = new URL("apps/admin/", root);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk" && item.isEntry).code;

// Like apps/admin/tests/subscription_bridge.py, keep one synthetic runtime alive
// across document reloads. Only the observer sees the repository snapshot.
const bridge = String.raw`
import json, sys
from uuid import uuid4
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder, iso
from longhao_platform.synthetic_world import existing_world
from tests.modules.finance_control.conftest import TAX_CODE, TAX_MAPPING_VERSION, invoice_body, money

runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=True))
with TestClient(create_app(runtime)) as client:
    demo = Seeder(client, existing_world(runtime))
    repo = demo.world.modules["M14"].repository
    provider = demo.service("M14", "refund_provider")
    if not (repo.is_fake and provider.is_fake):
        raise RuntimeError("synthetic adapters required")
    demo.service("M14", "tax_mappings").approve(demo.world.tenant_id, TAX_CODE, TAX_MAPPING_VERSION)
    invoice = invoice_body(customer_id=str(uuid4()), contract_id=str(uuid4()), contract_service_id=str(uuid4()))
    invoice["lines"].append({**invoice["lines"][0], "contract_service_id": str(uuid4())})
    bill = demo.call("finance-operator", "POST", "/finance/invoices", invoice).body
    payment = demo.call("finance-operator", "POST", "/finance/payment-intents", {
        "application_id": str(uuid4()), "invoice_id": bill["id"], "amount": money("2100"),
        "method": "card", "return_route": "application_progress",
    }).body["id"]
    demo.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()), "provider_transaction_ref": "synthetic-refund-probe",
        "payment_intent_id": payment, "status": "paid", "amount": money("2100"),
        "provider_occurred_at": iso(demo.now), "evidence_asset_id": demo.asset("synthetic payment").asset_id,
    }, headers=demo.webhook_headers("payment-provider-01"))
    baseline = repo.snapshot()
    if baseline.refunds or provider.submit_calls:
        raise RuntimeError("expected an unused payment")
    print(json.dumps(dict(payment=payment, evidence=demo.asset("synthetic refund").asset_id)))

    for line in sys.stdin:
        request = json.loads(line)
        response = client.request(**request)
        state = repo.snapshot()
        effects = dict(applications=len(state.refunds), providerSubmits=len(provider.submit_calls),
                       outboxDelta=len(state.outbox) - len(baseline.outbox),
                       journalDelta=len(state.journals) - len(baseline.journals))
        body = response.json()
        if request["url"] == "/api/v1/finance/refunds" and response.status_code == 201:
            saved = state.refunds[(demo.world.tenant_id, body["id"])]
            if saved.idempotency_key != request["headers"]["idempotency-key"] or saved.status != "approval_pending":
                raise RuntimeError("refund not committed under the submitted key")
        print(json.dumps(dict(status=response.status_code, headers=dict(response.headers), body=body, effects=effects)))
`;

const refunds = "/api/v1/finance/refunds";
const submitLabel = "送交獨立覆核";
const digest = raw => createHash("sha256").update(raw).digest("hex");
const money = amount => ({ amount, currency: "TWD" });

function transport() {
  const child = spawn("python3", ["-B", "-u", "-c", bridge], {
    cwd: root, stdio: ["pipe", "pipe", "inherit"], env: { ...process.env, PYTHONPATH: ".:apps/api/src" },
  });
  const closed = once(child, "close");
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  async function receive() {
    const { done, value } = await lines.next();
    assert.ok(!done, "TestClient closed before responding");
    return JSON.parse(value);
  }
  return {
    fixture: receive(),
    async request(url, { method = "GET", headers, body }) {
      const read = method === "GET" && (url === "/health/ready" || url === "/internal/platform/dev-identities" ||
        url.startsWith("/api/v1/finance/"));
      const write = method === "POST" && (url === refunds || url === refunds + "/preview");
      assert.ok(read || write, "unexpected HTTP operation blocked");
      child.stdin.write(JSON.stringify({ url, method, headers: Object.fromEntries(headers), content: body }) + "\n");
      return receive();
    },
    async close() {
      child.stdin.end();
      const [code] = await closed;
      assert.equal(code, 0, "TestClient failed");
    },
  };
}

function mount(fetcher) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=finance-operator#/finance/refunds",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  window.fetch = fetcher;
  window.eval(script);
  const find = selector => window.document.querySelector("main " + selector);
  const button = label => [...window.document.querySelectorAll("main button")].find(b => b.textContent === label);
  function fill(field, value) {
    assert.ok(field && !field.matches(":disabled"), "field must be editable");
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, value);
    field.dispatchEvent(new window.Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
    assert.equal(field.value, value);
  }
  function click(control) {
    assert.ok(control && !control.matches(":disabled"), "action must be enabled");
    control.click();
  }
  return { window, find, button, fill, click };
}

async function run(name) {
  const api = transport();
  const posts = [];
  const previews = [];
  let page, trace, impact, failure;
  async function until(condition) {
    for (let i = 0; i < 400; i++) {
      if (failure) throw failure;
      if (condition()) return;
      await delay(10);
    }
    assert.fail("Timed out waiting for " + condition);
  }
  async function fetcher(url, options = {}) {
    try {
      const headers = new Headers(options.headers);
      const key = headers.get("Idempotency-Key");
      const raw = options.body;
      const result = await api.request(url, { ...options, headers });
      const { status, body, effects } = result;
      if (options.method === "POST") {
        assert.match(key, /^[A-Za-z0-9._:-]{8,128}$/);
        if (url === refunds + "/preview") {
          previews.push({ raw, value: body });
        } else {
          posts.push({ key, raw, effects, id: body.id });
          console.log(JSON.stringify({ name, request: posts.length, key, bodySha256: digest(raw), ...effects }));
          assert.equal(status, 201);
        }
      } else if (url.endsWith("/trace")) trace = body;
      else if (url.endsWith("/impact")) impact = body;
      assert.ok(status < 300, "HTTP " + status + " " + body.code);
      return Response.json(body, { status, headers: result.headers });
    } catch (error) {
      // The UI handles fetch errors. Keep fixture and assertion failures visible to the runner.
      failure = error;
      throw error;
    }
  }

  try {
    const { payment, evidence } = await api.fixture;
    page = mount(fetcher);
    const { find, fill, click, button } = page;
    await until(() => find(".lookup input[name=id]") &&
      page.window.document.querySelector(".identity select")?.value === "finance-operator");
    const lookup = find(".lookup input[name=id]");
    assert.match(lookup.labels[0].textContent, /原付款 ID/);
    fill(lookup, payment);
    click(lookup.form.querySelector("button"));
    await until(() => find("input[name=reason]"));
    assert.equal(trace.payment_id, payment);
    assert.equal(trace.payment_state, "paid");
    assert.ok(find('[aria-label="原付款及履約"]').textContent.includes(payment));
    const line = trace.invoice.lines[0].invoice_line_id;
    fill(find("input[name=reason]"), "synthetic_request");
    fill(find("input[name=policy]"), "synthetic-TBD");
    fill(find("input[name=evidence]"), evidence);
    fill(find("fieldset fieldset select"), line);
    fill(find("fieldset fieldset input"), "100");
    click(button("試算"));
    await until(() => button(submitLabel));
    const expected = {
      customer_id: trace.invoice.customer_id, contract_id: trace.invoice.contract_id, original_payment_id: payment,
      reason_code: "synthetic_request", calculation_policy_version: "synthetic-TBD", customer_request_evidence_id: evidence,
      requested_amount: money("100"), allocations: [{
        invoice_line_ref: line, recognition_id: null, unearned_amount: money("100"),
        earned_reversal_amount: money("0"), tax_adjustment_amount: money("0"),
      }],
    };
    assert.equal(previews.length, 1);
    assert.deepEqual(JSON.parse(previews[0].raw), expected);
    assert.match(previews[0].value.preview_sha256, /^[a-f0-9]{64}$/);
    click(button(submitLabel));
    await until(() => impact && find(".screen").textContent.includes("待獨立覆核"));
    assert.equal(posts.length, 1);
    const [post] = posts;
    assert.equal(post.raw, JSON.stringify({ ...expected, preview_sha256: previews[0].value.preview_sha256 }));
    assert.deepEqual(post.effects, { applications: 1, providerSubmits: 0, outboxDelta: 0, journalDelta: 0 });
    assert.equal(page.window.location.hash, "#/finance/refunds/" + post.id);
    assert.equal(impact.refund.id, post.id);
    assert.equal(impact.refund.state, "approval_pending");
    assert.equal(impact.refund.original_payment_id, payment);
    assert.equal(impact.customer_request_evidence_id, evidence);
    assert.equal(impact.journal, null);
  } finally {
    page?.window.close();
    await api.close();
  }
}
await run("control");
