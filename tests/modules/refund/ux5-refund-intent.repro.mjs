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

function mount(fetcher, previous) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=finance-operator#/finance/refunds",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  if (previous) {
    previous.dispatchEvent(new previous.Event("pagehide"));
    for (const store of ["localStorage", "sessionStorage"]) {
      for (const [key, value] of Object.entries(previous[store])) window[store].setItem(key, value);
    }
    previous.close();
  }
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
  const rows = () => [...window.document.querySelectorAll("main fieldset fieldset")];
  function allocate(index, line, amount) {
    const row = rows()[index];
    fill(row.querySelector("select"), line);
    fill(row.querySelector("input"), amount);
  }
  return { window, find, button, fill, click, rows, allocate };
}

function allocation(invoice_line_ref, amount) {
  return { invoice_line_ref, recognition_id: null, unearned_amount: money(amount),
    earned_reversal_amount: money("0"), tax_adjustment_amount: money("0") };
}

const lostMessage = "synthetic response lost after commit";
const single = { applications: 1, providerSubmits: 0, outboxDelta: 0, journalDelta: 0 };

function changedFields(before, after) {
  const original = JSON.parse(before);
  const current = JSON.parse(after);
  const fields = new Set([...Object.keys(original), ...Object.keys(current)]);
  return [...fields].filter(key => JSON.stringify(original[key]) !== JSON.stringify(current[key]));
}

async function run(name) {
  const api = transport();
  const posts = [];
  const previews = [];
  let page, trace, impact, failure, lost = false;
  let inFlight = 0;

  async function until(condition) {
    for (let i = 0; i < 400; i++) {
      if (failure) throw failure;
      if (!inFlight && condition()) return;
      await delay(10);
    }
    assert.fail("Timed out waiting for " + condition);
  }

  async function fetcher(url, options = {}) {
    inFlight++;
    let drop = false;
    try {
      const headers = new Headers(options.headers);
      const raw = options.body;
      const result = await api.request(url, { ...options, headers });
      const { status, body, effects } = result;
      if (options.method === "POST") {
        const key = headers.get("Idempotency-Key");
        if (url === refunds + "/preview") {
          previews.push({ raw, value: body });
        } else {
          posts.push({ key, raw, effects, id: body.id });
          const original = posts[0];
          drop = name !== "control" && posts.length === 1 && status === 201;
          console.log(JSON.stringify({
            name, request: posts.length, status, drop, key, bodySha256: digest(raw),
            sameKey: key === original.key, sameBody: raw === original.raw,
            changedFields: changedFields(original.raw, raw), sameId: body.id === original.id,
            repeatPosts: posts.length - 1, duplicateApplications: Math.max(0, effects.applications - 1), ...effects,
          }));
          if (posts.length === 1) {
            assert.equal(status, 201);
            assert.deepEqual(effects, single);
            assert.equal(body.state, "approval_pending");
            assert.ok(body.id);
          }
          const preview = previews.at(-1);
          if (posts.length === 1 || raw !== original.raw) {
            assert.equal(raw, JSON.stringify({ ...JSON.parse(preview.raw), preview_sha256: preview.value.preview_sha256 }));
          }
        }
        assert.match(key, /^[A-Za-z0-9._:-]{8,128}$/);
      } else if (url.endsWith("/trace")) trace = body;
      else if (url.endsWith("/impact")) impact = body;
      else if (url.startsWith(refunds + "?")) {
        console.log(JSON.stringify({ name, list: body.items.length,
          exposesRequestKey: body.items.some(item => Object.hasOwn(item, "idempotency_key")) }));
      }
      if (!drop) {
        assert.ok(status < 300 || (url === refunds && posts.length > 1 && status === 409),
          "HTTP " + status + " " + body.code);
        return Response.json(body, { status, headers: result.headers });
      }
    } catch (error) {
      // The UI catches fetch errors. Surface all failures except the deliberate loss.
      failure = error;
      throw error;
    } finally {
      inFlight--;
    }
    lost = true;
    throw new page.window.TypeError(lostMessage);
  }

  // Only an explicit pending state with no enabled submission or a read-back
  // of the original application can substitute for the attempted edits.
  const enabled = control => control && !control.matches(":disabled");
  const detail = () => impact && page.find(".screen").textContent.includes("待獨立覆核");
  const unknown = () => page.find('.screen [data-state="unknown"]');
  function guarded() {
    if (!lost || enabled(page.button(submitLabel))) return false;
    if (detail() && impact.refund.id === posts[0].id) return true;
    // On remount, still try loading the same payment when its lookup is available.
    const originalLoaded = trace?.payment_id === JSON.parse(posts[0].raw).original_payment_id;
    return unknown() && !enabled(page.button("試算")) &&
      (originalLoaded || !enabled(page.find(".lookup input[name=id]")));
  }

  async function loadDraft(payment, evidence) {
    trace = null;
    impact = null;
    page = mount(fetcher, page?.window);
    const { find, fill, click, window } = page;
    await until(() => guarded() || (find(".lookup input[name=id]") &&
      window.document.querySelector(".identity select")?.value === "finance-operator"));
    if (guarded()) return;
    const lookup = find(".lookup input[name=id]");
    assert.match(lookup.labels[0].textContent, /原付款 ID/);
    fill(lookup, payment);
    click(lookup.form.querySelector("button"));
    await until(() => guarded() || find("input[name=reason]"));
    if (guarded()) return;
    assert.equal(trace.payment_id, payment);
    assert.equal(trace.payment_state, "paid");
    assert.ok(find('[aria-label="原付款及履約"]').textContent.includes(payment));
    fill(find("input[name=reason]"), "synthetic_request");
    fill(find("input[name=policy]"), "synthetic-TBD");
    fill(find("input[name=evidence]"), evidence);
    page.allocate(0, trace.invoice.lines[0].invoice_line_id, "100");
  }

  async function calculate(expected) {
    const index = previews.length;
    page.click(page.button("試算"));
    await until(() => previews.length > index && page.find('[aria-label="退款試算結果"]'));
    assert.equal(previews.length, index + 1);
    const { raw, value } = previews[index];
    assert.deepEqual(JSON.parse(raw), expected);
    assert.match(value.preview_sha256, /^[a-f0-9]{64}$/);
    assert.equal(value.policy_status, "TBD");
    assert.deepEqual(value.allocations, expected.allocations);
    console.log(JSON.stringify({ name, preview: index + 1, rows: value.allocations.length,
      available: value.available_payment_amount.amount, previewSha256: value.preview_sha256 }));
  }

  async function attemptAgain(expected) {
    const { original_payment_id: payment, customer_request_evidence_id: evidence } = expected;
    if (name === "remount") await loadDraft(payment, evidence);
    if (guarded()) return;
    const { find, button, fill, click, allocate, rows } = page;
    if (name === "edit") {
      expected = { ...expected, reason_code: "synthetic_corrected" };
      fill(find("input[name=reason]"), expected.reason_code);
      await until(() => !button(submitLabel));
      await calculate(expected);
      click(button("新增分配"));
      await until(() => rows().length === 2 && !button(submitLabel));
      const [first, second] = trace.invoice.lines.map(row => row.invoice_line_id);
      allocate(0, first, "60");
      allocate(1, second, "40");
      await calculate({ ...expected, allocations: [allocation(first, "60"), allocation(second, "40")] });
      click(rows()[1].querySelector("button"));
      await until(() => rows().length === 1 && !button(submitLabel));
      allocate(0, first, "100");
    }
    await calculate(expected);
    if (guarded()) return;
    click(button(submitLabel));
  }

  try {
    const { payment, evidence } = await api.fixture;
    await loadDraft(payment, evidence);
    const expected = {
      customer_id: trace.invoice.customer_id, contract_id: trace.invoice.contract_id, original_payment_id: payment,
      reason_code: "synthetic_request", calculation_policy_version: "synthetic-TBD", customer_request_evidence_id: evidence,
      requested_amount: money("100"), allocations: [allocation(trace.invoice.lines[0].invoice_line_id, "100")],
    };
    await calculate(expected);
    page.click(page.button(submitLabel));
    if (name === "control") {
      await until(detail);
      assert.equal(page.window.location.hash, "#/finance/refunds/" + posts[0].id);
      assert.equal(impact.refund.id, posts[0].id);
      assert.equal(impact.refund.state, "approval_pending");
      assert.equal(impact.refund.original_payment_id, payment);
      assert.equal(impact.customer_request_evidence_id, evidence);
      assert.equal(impact.journal, null);
    } else {
      await until(() => lost && (page.find(".action-error")?.textContent.includes(lostMessage) || unknown() || guarded()));
      await attemptAgain(expected);
      await until(() => detail() || guarded() || (posts.length > 1 && page.find(".action-error")));
    }
    // This fixture never reports non-execution. Even an exact replay would
    // be a blind retry. Compare full raw strings independently of the digests.
    const original = posts[0];
    return {
      changedKeys: posts.filter(p => p.key !== original.key).length,
      changedBodies: posts.filter(p => p.raw !== original.raw).length,
      repeatPosts: posts.length - 1, ...posts.at(-1).effects,
    };
  } finally {
    page?.window.close();
    await api.close();
  }
}

assert.ok(process.argv.length === 2 || (process.argv.length === 3 && process.argv[2] === "--control"),
  "usage: node tests/modules/refund/ux5-refund-intent.repro.mjs [--control]");
const cases = process.argv[2] ? ["control"] : ["control", "recalculate", "edit", "remount"];
for (const name of cases) {
  let observations;
  try {
    observations = await run(name);
    assert.deepEqual(observations, { changedKeys: 0, changedBodies: 0, repeatPosts: 0, ...single });
    console.log(name + " PASS");
  } catch (error) {
    if (observations) {
      console.error(name + " FAIL 安全條件不成立，產品尚未修復。", JSON.stringify(observations));
      process.exitCode ||= 1;
    } else {
      console.error(name + " ERROR 診斷未完成，不能判定安全。", error);
      process.exitCode = 2;
    }
  }
}
