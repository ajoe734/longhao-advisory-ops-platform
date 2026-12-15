// UX5-PROFILE W04 / S01.2. Exercise Customer360Screen, its authorized fetcher,
// Review and Drafts together. Only the HTTP responses and native dialogs are fake.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const entry = fileURLToPath(new URL("src/correction-draft-fixture.js", admin));
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  plugins: [{
    name: "correction-draft-fixture",
    resolveId(id) { if (id === entry) return id; },
    load(id) {
      if (id === entry) return `
        import { createElement } from "react";
        import { createRoot } from "react-dom/client";
        import { Drafts } from "./shell/drafts";
        import { authorizedFetch } from "./shell/runtime";
        import { Customer360Screen } from "./screens/onboarding";
        const root = createRoot(document.getElementById("root"));
        window.login = identity => {
          const fetcher = authorizedFetch(identity);
          const drafts = new Map();
          window.mount = customer => {
            const path = "/customers/" + customer;
            root.render(createElement(Drafts.Provider, { value: drafts },
              createElement(Customer360Screen, { key: identity.key + path, path,
                template: "/customers/:id", identity, fetcher })));
          };
          return drafts;
        };
      `;
    },
  }],
  build: { write: false, sourcemap: false, lib: { entry, formats: ["iife"], name: "CorrectionFixture" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-12T02:00:00Z";
const base = { tenant_id: id(1), created_at: at, updated_at: at, version: 1, allowed_actions: [] };
const operator = { actor_id: id(2), key: "operator", roles: ["cms_operator"], authorization: "synthetic-operator" };
const customer = { ...base, id: id(3), status: "active", display_name: "合成客戶" };
const receipt = { ...base, id: id(4), customer_id: customer.id, event_id: id(5), event_version: 1,
  submission_state: "submitted", state: "validated", occurred_at: at, answers_version: "Q-01",
  answer_sha256: "a".repeat(64), attachments: [], inconsistency_codes: [], duplicate_review_case_ids: [],
  consents: [{ purpose: "synthetic", document_version: "v1", granted: true }],
  allowed_actions: ["request_legendflow_correction"], open_corrections: [] };
const path = "/api/v1/legendflow/registrations/" + receipt.id;
const reason = "  請回網站核對合成問卷與授權日期  ";
const fields = ["consents", "answers_version"];
const json = value => Response.json(value, { headers: { ETag: '"' + value.version + '"' } });
const failure = status => Response.json({ code: "synthetic", detail: "private-detail", correlation_id: id(6) }, { status });

async function screen(t) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/", runScripts: "outside-only", pretendToBeVisual: true,
  });
  const { document } = window;
  const reads = [], writes = [], unexpected = [], confirmations = [];
  const server = { customer, receipt, post: Promise.withResolvers() };
  t.after(() => { window.close(); assert.deepEqual(unexpected, []); });
  const find = selector => document.querySelector(selector);
  const button = label => [...document.querySelectorAll("button")].find(b => b.textContent.trim() === label);
  const text = () => document.body.textContent;
  const input = () => find('input[name="reason_code"]');
  const checkbox = field => find('input[value="' + field + '"]');
  async function until(check) {
    for (let i = 0; i < 200; i++) {
      if (check()) return;
      await delay(10);
    }
    assert.fail(String(check) + " — " + text());
  }
  function change(field, value) {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, value);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
  }
  window.confirm = message => { confirmations.push(message); return true; };
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  window.fetch = async (url, init) => {
    if (url === "/api/v1/customers/" + server.customer.id + "/360") return json({ customer: server.customer, sources: [] });
    if (url === path && (!init.method || init.method === "GET")) {
      reads.push(init.headers.get("X-Include-Open-Corrections"));
      return server.read ? server.read() : json(server.receipt);
    }
    if (url === path + "/correction-requests" && init.method === "POST") {
      writes.push({ headers: init.headers, body: JSON.parse(init.body) });
      return server.post.promise;
    }
    unexpected.push(url);
    return failure(404);
  };
  window.eval(script);
  const drafts = window.login(operator);
  async function mount() {
    window.mount(server.customer.id);
    await until(() => button("開啟收件") && !find('input[placeholder="UUID"]').value);
    change(find('input[placeholder="UUID"]'), receipt.id);
    await delay(0);
    button("開啟收件").click();
    await until(() => text().includes(receipt.answer_sha256) || find('[data-state="denied"]'));
  }
  async function open() {
    button("提出更正要求").click();
    await until(() => find("dialog[open]"));
  }
  async function fill(value = reason) {
    await open();
    for (const field of fields) checkbox(field).click();
    change(input(), value);
    await until(() => text().includes(value));
  }
  async function submit() {
    await fill();
    const send = button("送出更正要求");
    send.click();
    send.click();
    await until(() => writes.length && !input());
    assert.equal(writes.length, 1);
    assert.deepEqual(writes[0].body, { requested_fields: fields, reason_code: reason.trim() });
    assert.equal(writes[0].headers.get("Authorization"), operator.authorization);
    assert.equal(writes[0].headers.get("If-Match"), '"1"');
    assert.ok(writes[0].headers.get("Idempotency-Key"));
    assert.deepEqual(reads, ["true", "true"]);
  }
  await mount();
  return { window, server, drafts, reads, writes, confirmations, until, find, text, button, input, checkbox,
    mount, open, fill, submit };
}

for (const [status, state] of [[422, "failed"], [503, "unknown"]]) {
  test("delayed " + status + " retains every selected field and the untrimmed reason", async t => {
    const ui = await screen(t);
    await ui.submit();
    const pending = [...ui.drafts.values()].map(JSON.parse);
    ui.server.post.resolve(failure(status));
    await ui.until(() => ui.find('[data-state="' + state + '"]'));
    const settled = [...ui.drafts.values()].map(JSON.parse);
    assert.deepEqual({ pending, settled }, { pending: [{ fields, reason }], settled: [{ fields, reason }] });
    assert.ok(ui.text().includes(reason) && fields.every(field => ui.text().includes(field)));
    assert.ok(!ui.input() && !ui.button("提出更正要求"));
    assert.equal(ui.confirmations.length, 1, "no discard prompt or duplicate confirmation");
    assert.doesNotMatch(ui.text(), /private-detail|網站通知已送出/);
    if (status === 422) {
      ui.button("重新載入").click();
      await ui.until(() => ui.button("提出更正要求"));
      await ui.open();
      assert.equal(ui.input().value, reason);
      assert.ok(fields.every(field => ui.checkbox(field).checked));
    } else {
      const count = ui.reads.length;
      ui.button("查詢原筆").click();
      await ui.until(() => ui.reads.length > count && ui.find('[data-state="unknown"]'));
      assert.deepEqual(ui.reads.slice(count), ["true"]);
      assert.ok(ui.text().includes(reason) && ui.text().includes(ui.writes[0].headers.get("Idempotency-Key")));
      assert.ok(!ui.button("送出更正要求"));
    }
    assert.equal(ui.writes.length, 1);
  });
}
