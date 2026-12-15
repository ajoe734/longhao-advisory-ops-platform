// Exercise the actual App and its authenticated Customer360Screen callbacks.
// No web server. Missing admin packages are a hard failure.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const root = new URL("../../../apps/admin/", import.meta.url);
const admin = createRequire(new URL("package.json", root));
const { JSDOM } = admin("jsdom");
const { build } = await import(admin.resolve("vite"));
const [bundle] = await build({
  root: fileURLToPath(root), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "App" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-12T02:00:00Z";
const base = { tenant_id: id(1), created_at: at, updated_at: at, version: 1, allowed_actions: [] };
const customer = { ...base, id: id(2), status: "active", display_name: "合成客戶" };
const receipt = { ...base, id: id(3), customer_id: customer.id, event_id: id(4), event_version: 1,
  submission_state: "submitted", state: "validated", occurred_at: at, answers_version: "Q-01",
  answer_sha256: "a".repeat(64), attachments: [], inconsistency_codes: [], consents: [], duplicate_review_case_ids: [] };
const path = "/api/v1/legendflow/registrations/" + receipt.id;
const reason = "請回網站確認合成問卷日期";
const command = { requested_fields: ["answers_version"], reason_code: reason };
const reference = "synthetic-receipt-123";
function entry(state, provider_reference = null) {
  return { job_id: id(6), original_registration_version: 1, request: { ...base, id: id(5), ...command,
    registration_id: receipt.id, customer_id: customer.id, original_answers_version: "Q-01", state, provider_reference } };
}

async function login(t, server, actor = "first") {
  const dom = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=" + actor + "#/customers/" + customer.id,
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => dom.window.close());
  const { window } = dom;
  const { document } = window;
  const find = selector => document.querySelector(selector);
  const button = label => [...document.querySelectorAll("button")].find(b => b.textContent.trim() === label);
  const text = () => find(".screen")?.textContent ?? "";
  async function until(check) {
    for (let i = 0; i < 200; i++) {
      if (check()) return;
      await delay(10);
    }
    assert.fail(String(check) + " — " + text());
  }
  function change(input, value) {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), "value").set.call(input, value);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  }
  window.confirm = () => true;
  window.scrollTo = () => {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  const identity = { actor_id: id(actor === "first" ? 7 : 8), key: actor, group: "合成", label: "營運",
    actor_type: "human", roles: ["cms_operator"], authorization: "synthetic-" + actor };
  const json = value => Response.json(value, { headers: { ETag: '"' + value.version + '"' } });
  window.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M01", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [identity] });
    assert.equal(init.headers.get("Authorization"), identity.authorization);
    if (url === "/api/v1/customers/" + customer.id + "/360") return json({ customer, sources: [] });
    if (url === path && (!init.method || init.method === "GET")) {
      server.reads.push(init.headers.get("X-Include-Open-Corrections"));
      if (server.restricted) return json(receipt);
      const current = { ...receipt, ...server.version, allowed_actions: server.open.length ? [] : ["request_legendflow_correction"] };
      if (server.reads.at(-1) === "true") current.open_corrections = server.open;
      return json(current);
    }
    if (url === path + "/correction-requests" && init.method === "POST") {
      server.writes.push(init);
      server.open = server.lagging ? [] : [entry("queued")];
      if (server.conflict) {
        server.open[0].request.reason_code = "另一筆已受理的更正說明";
        return Response.json({ code: "correction_already_open" }, { status: 409 });
      }
      if (server.lost) throw new TypeError("response lost");
      return Response.json(server.open[0].request, { status: 202 });
    }
    server.unexpected.push(url);
    return Response.json({}, { status: 404 });
  };
  window.eval(script);
  await until(() => button("開啟收件"));
  change(find('.screen input[placeholder="UUID"]'), receipt.id);
  await delay(10);
  button("開啟收件").click();
  await until(() => text().includes(receipt.answer_sha256) || find('[data-state="denied"]'));
  async function send() {
    button("提出更正要求").click();
    await until(() => find("dialog[open]"));
    find('input[value="answers_version"]').click();
    change(find('input[name="reason_code"]'), reason);
    await delay(10);
    button("送出更正要求").click();
  }
  return { find, button, text, send, until, close: () => window.close() };
}

function source(t, ...open) {
  const server = { open, reads: [], writes: [], unexpected: [] };
  t.after(() => assert.deepEqual(server.unexpected, []));
  return server;
}

test("202, leave App, fresh login and another operator see the same work and confirmed receipt", async t => {
  const server = source(t);
  const original = await login(t, server);
  await original.send();
  await original.until(() => original.find('[data-state="pending"]'));
  assert.equal(server.writes.length, 1);
  assert.deepEqual(JSON.parse(server.writes[0].body), command);
  assert.equal(server.writes[0].headers.get("If-Match"), '"1"');
  assert.ok(server.writes[0].headers.get("Idempotency-Key"));
  original.close();
  const next = await login(t, server);
  assert.ok(next.find('[data-state="pending"]'), "fresh session lost queued notification");
  assert.ok(next.text().includes(id(5)) && next.text().includes(id(6)) && next.text().includes(reason));
  assert.doesNotMatch(next.text(), /已送出|已通知|已聯絡/);
  assert.ok(!next.button("提出更正要求"));
  server.open = [entry("sent", reference)];
  next.button("查詢原筆").click();
  await next.until(() => next.text().includes(reference));
  next.close();
  const other = await login(t, server, "second");
  assert.ok(other.text().includes(reference) && other.text().includes(id(5)));
  assert.ok(!other.button("提出更正要求"));
  server.restricted = true;
  other.button("查詢原筆").click();
  await other.until(() => other.text().includes(receipt.answer_sha256) && !other.text().includes(reference));
  assert.ok(!other.text().includes(reason) && !other.text().includes(id(5)) && !other.button("提出更正要求"));
  assert.ok(server.reads.every(include => include === "true"));
  assert.equal(server.writes.length, 1);
});

test("lost POST, GET only recovery, newer answers never resolve the open request", async t => {
  const server = source(t);
  server.lost = true;
  server.lagging = true;
  const ui = await login(t, server);
  await ui.send();
  await ui.until(() => ui.find('[data-state="unknown"]'));
  assert.ok(!ui.button("提出更正要求"));
  const key = server.writes[0].headers.get("Idempotency-Key");
  assert.ok(ui.text().includes(key));
  assert.ok(!ui.find(".action-error"));
  const reads = server.reads.length;
  server.open = [entry("manual_recovery")];
  server.version = { version: 2, event_version: 2, answers_version: "Q-02" };
  ui.button("查詢原筆").click();
  await ui.until(() => ui.find('[data-state="changed"]'));
  assert.equal(server.reads.length, reads + 1);
  assert.ok(ui.find('[data-state="unknown"]') && ui.text().includes(id(5)) && !ui.text().includes(key));
  ui.button("比較差異").click();
  await ui.until(() => ui.button("核對新版"));
  ui.button("核對新版").click();
  await ui.until(() => !ui.find('[data-state="changed"]'));
  assert.ok(ui.text().includes("Q-01") && ui.text().includes("Q-02"));
  assert.ok(!ui.button("提出更正要求"));
  server.open = [entry("sent", reference)];
  ui.button("查詢原筆").click();
  await ui.until(() => ui.text().includes(reference));
  assert.ok(!ui.button("提出更正要求"));
  assert.equal(server.writes.length, 1);
});

test("lost POST with a readable request reconciles without a second command or failure alert", async t => {
  const server = source(t);
  server.lost = true;
  const ui = await login(t, server);
  await ui.send();
  await ui.until(() => ui.find('[data-state="pending"]') && ui.text().includes(id(6)));
  assert.ok(ui.text().includes(id(5)) && !ui.find(".action-error") && !ui.button("提出更正要求"));
  assert.equal(server.writes.length, 1);
});

test("a peer's request between editing and preflight stops creation and shows the original", async t => {
  const server = source(t);
  const ui = await login(t, server);
  server.open = [entry("retry")];
  await ui.send();
  await ui.until(() => ui.find('[data-state="unknown"]') || ui.find('[data-state="denied"]'));
  assert.ok(ui.text().includes(id(5)) && !ui.button("提出更正要求"));
  assert.equal(server.writes.length, 0);
});

test("409 after preflight restores the peer's original and keeps the rejected draft separate", async t => {
  const server = source(t);
  server.conflict = true;
  const ui = await login(t, server);
  await ui.send();
  await ui.until(() => ui.find('[data-state="pending"]'));
  assert.match(ui.text(), /另一筆已受理的更正說明.*未送出草稿.*請回網站確認合成問卷日期/s);
  assert.ok(!ui.button("提出更正要求"));
  assert.equal(server.writes.length, 1);
});

test("sent without a receipt cannot establish notification success", async t => {
  const ui = await login(t, source(t, entry("sent", "  ")));
  assert.ok(ui.find('[data-state="unknown"]'));
  assert.doesNotMatch(ui.text(), /已送出|已通知|已聯絡/);
  assert.ok(!ui.button("提出更正要求"));
});

for (const field of ["tenant_id", "customer_id", "registration_id"]) {
  test("mismatched correction " + field + " hides evidence and actions", async t => {
    const wrong = entry("sent", reference);
    wrong.request[field] = id(99);
    const ui = await login(t, source(t, wrong));
    assert.ok(ui.find('[data-state="denied"]'));
    assert.ok(!ui.text().includes(reference) && !ui.text().includes(reason) && !ui.button("提出更正要求"));
  });
}
