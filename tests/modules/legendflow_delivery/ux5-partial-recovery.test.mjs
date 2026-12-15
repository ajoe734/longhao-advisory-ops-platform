// node --test tests/modules/legendflow_delivery/ux5-partial-recovery.test.mjs
// Bundle the real App -> UI-18 -> DeliveriesScreen with only HTTP and confirm replaced.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const now = "2026-12-12T02:00:00Z";
const actor = { key: "operator", actor_id: crypto.randomUUID(), actor_type: "human", label: "合成交付主管",
  roles: ["delivery_operator", "delivery_supervisor", "service_agent"], authorization: "synthetic-operator" };
const publication = { id: crypto.randomUUID(), tenant_id: crypto.randomUUID(), report_version_id: crypto.randomUUID() };
const letter = { id: crypto.randomUUID(), event_id: crypto.randomUUID(), version: 9 };
const delivered = {
  id: crypto.randomUUID(), tenant_id: publication.tenant_id, publication_id: publication.id,
  customer_id: crypto.randomUUID(), channel: "legendflow", version: 4, content_sha256: "a".repeat(64),
  state: "delivered", updated_at: now, created_at: now, attempt_count: 1, read_capability: "unknown",
  accepted_at: now, sent_at: now, delivered_at: now, read_at: null, last_error_code: null, allowed_actions: [],
  provider_message_ref: "delivered-ref", entitlement_version: 1, entitlement_id: crypto.randomUUID(),
  receipts: [{ id: "receipt-of-success", event_id: "delivered-event", applied: true, state: "delivered",
    occurred_at: now, received_at: now, asset_id: "success-evidence", sha256: "b".repeat(64) }],
};
const unknown = {
  ...delivered, id: crypto.randomUUID(), customer_id: crypto.randomUUID(), entitlement_id: crypto.randomUUID(),
  state: "unknown", provider_message_ref: "unknown-original", accepted_at: null, sent_at: null, delivered_at: null,
  last_error_code: "provider_result_unknown", allowed_actions: ["reconcile_delivery"], receipts: [],
};
const failed = {
  ...unknown, id: crypto.randomUUID(), customer_id: crypto.randomUUID(), entitlement_id: crypto.randomUUID(),
  state: "failed", provider_message_ref: null, last_error_code: "provider_rejected", attempt_count: 5,
  allowed_actions: ["reconcile_delivery", "redrive_delivery_event"], dead_letter: letter,
};
const lookup = "/api/v1/deliveries/" + unknown.id + "/reconciliation";
const retry = "/api/v1/dead-letters/" + letter.id + "/redrive";
const problem = (status, code, current_version) => Response.json({
  status, code, current_version, detail: "synthetic", correlation_id: "ref-" + code,
}, { status });
const answer = value => Response.json(value, { status: 202 });
const receipt = { receipt_id: "original-job-receipt", event_id: letter.event_id, status: "accepted",
  received_at: now, correlation_id: "job-correlation" };

async function until(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, post, items = [delivered, unknown, failed]) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=operator#/deliveries?publication=" + publication.id,
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const requests = [], confirmations = [];
  const data = { items, read: null, confirm: true };
  window.confirm = message => { confirmations.push(message); return data.confirm; };
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M09", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [
      actor, { ...actor, key: "viewer", actor_id: crypto.randomUUID(), roles: ["service_agent"], authorization: "viewer" },
    ] });
    const request = { url, method: init.method ?? "GET", headers: init.headers, body: init.body };
    requests.push(request);
    if (request.method === "POST") return post(request, data);
    if (url === "/api/v1/publications/" + publication.id) return Response.json(publication);
    if (!url.startsWith("/api/v1/deliveries?")) throw new Error(url);
    return data.read?.(request) ?? Response.json({ items: data.items, as_of: now });
  };
  window.eval(script);
  const find = selector => window.document.querySelector(".screen " + selector);
  const text = () => window.document.querySelector(".screen")?.textContent ?? "";
  const button = name => [...window.document.querySelectorAll(".screen button")].find(b => b.textContent.trim() === name);
  const detail = () => [...window.document.querySelectorAll(".screen .m09-stack")].find(n => n.querySelector("h2")?.textContent === "原始回執");
  const select = async row => {
    const entry = [...window.document.querySelectorAll(".screen tbody tr")].find(tr => tr.textContent.includes(row.id));
    assert.ok(entry, "missing delivery " + row.id);
    entry.querySelector("button").click();
    await until(() => detail()?.textContent.includes(row.customer_id));
  };
  const input = (field, value) => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, value);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
  };
  const reason = async () => {
    input(find("#m09-reason"), "query original");
    await delay(10);
  };
  const posts = () => requests.filter(r => r.method === "POST");
  const reads = () => requests.filter(r => r.url.startsWith("/api/v1/deliveries?"));
  await until(() => find("tbody tr"));
  return { window, data, confirmations, find, text, button, detail, select, reason, posts, reads, input };
}

const query = "查詢供應商並對帳";
const redrive = "重試已確認失敗項";
const enabled = button => !!button && !button.disabled;

test("a failed original lookup keeps its cause, key, body and version on the same member", async t => {
  const ui = await mount(t, () => problem(503, "lookup_unavailable"));
  await ui.select(unknown);
  await ui.reason();
  ui.button(query).click();
  await until(() => ui.text().includes("lookup_unavailable"));
  const [first] = ui.posts();
  assert.equal(first.url, lookup);
  assert.equal(first.headers.get("If-Match"), '"4"');
  assert.equal(first.headers.get("Authorization"), actor.authorization);
  assert.deepEqual(JSON.parse(first.body), { reason_code: "query original" });
  assert.ok(first.headers.get("Idempotency-Key"));
  assert.ok(!enabled(ui.button(redrive)));
  ui.button(query).click();
  await until(() => ui.posts().length === 2);
  assert.equal(ui.posts()[1].headers.get("Idempotency-Key"), first.headers.get("Idempotency-Key"));
  assert.equal(ui.posts()[1].body, first.body);
  assert.equal(ui.posts()[1].url, lookup);
  assert.equal(ui.posts()[1].headers.get("If-Match"), '"4"');
  await ui.select(delivered);
  assert.doesNotMatch(ui.text(), /lookup_unavailable/);
  assert.match(ui.detail().textContent, /receipt-of-success/);
  await ui.select(unknown);
  assert.match(ui.detail().textContent, /ref-lookup_unavailable/);
  assert.ok(ui.detail().textContent.includes(first.headers.get("Idempotency-Key")));
  assert.doesNotMatch(ui.detail().textContent, /receipt-of-success/);
});

test("double click is locked immediately and late lookup failure belongs only to the original member", async t => {
  const pending = Promise.withResolvers();
  const ui = await mount(t, () => pending.promise);
  await ui.select(unknown);
  await ui.reason();
  const check = ui.button(query);
  check.click();
  check.click();
  await ui.select(failed);
  pending.resolve(problem(503, "late_failure"));
  await delay(30);
  assert.doesNotMatch(ui.text(), /late_failure/);
  assert.equal(ui.posts().length, 1);
  await ui.select(unknown);
  assert.match(ui.detail().textContent, /late_failure/);
});

test("lost response after enqueue blocks further sends even on a stale read or failed refresh", async t => {
  const ui = await mount(t, () => { throw new TypeError("lost after commit"); });
  await ui.select(failed);
  await ui.reason();
  if (ui.find("#m09-approved-by") && !ui.find("#m09-approved-by").readOnly) {
    ui.input(ui.find("#m09-approved-by"), actor.actor_id);
    await delay(10);
  }
  const send = ui.button(redrive) ?? ui.button("送出重驅申請");
  assert.ok(enabled(send));
  send.click();
  await until(() => ui.posts().length);
  await delay(20);
  send.click();
  await delay(20);
  assert.equal(ui.posts().length, 1);
  const [command] = ui.posts();
  assert.equal(command.url, retry);
  assert.equal(command.headers.get("If-Match"), '"9"');
  assert.deepEqual(JSON.parse(command.body), { reason_code: "query original", approved_by: actor.actor_id,
    expected_event_id: letter.event_id, revalidate_entitlement: true, revalidate_content_expiry: true });
  const key = command.headers.get("Idempotency-Key");
  assert.ok(key && ui.detail().textContent.includes(key));
  await ui.select(delivered);
  await ui.select(failed);
  ui.data.read = () => problem(503, "list_unavailable");
  ui.button("查詢原筆").click();
  await until(() => ui.text().includes("list_unavailable"));
  assert.ok(ui.text().includes(key));
  ui.data.read = null;
  ui.button("重新載入").click();
  await until(() => ui.button("查詢原筆"));
  assert.ok(!enabled(ui.button(redrive)));
  assert.ok(ui.detail().textContent.includes(key));
  assert.equal(ui.posts().length, 1);
});

test("412 requires version comparison, never repeats a stale reconciliation", async t => {
  const ui = await mount(t, (_, data) => {
    data.items = [delivered, { ...unknown, version: 5 }, failed];
    return problem(412, "version_conflict", 5);
  });
  await ui.select(unknown);
  await ui.reason();
  ui.button(query).click();
  await until(() => ui.posts().length);
  await delay(30);
  assert.ok(!enabled(ui.button(query)));
  await until(() => ui.button("比較差異"));
  assert.match(ui.detail().textContent, /v4.*v5/);
  ui.button("比較差異").click();
  await until(() => ui.button("重新套入仍有效內容"));
  ui.button("重新套入仍有效內容").click();
  await until(() => enabled(ui.button(query)));
  assert.equal(ui.posts().length, 1);
  ui.button(query).click();
  await until(() => ui.posts().length === 2);
  assert.equal(ui.posts()[1].headers.get("If-Match"), '"5"');
  assert.notEqual(ui.posts()[1].headers.get("Idempotency-Key"), ui.posts()[0].headers.get("Idempotency-Key"));
});
