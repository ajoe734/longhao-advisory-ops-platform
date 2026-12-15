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
const newer = { ...receipt, version: 2, event_version: 2, answers_version: "Q-02" };
// M01 sorts requested_fields and increments the request version independently.
const request = { ...base, id: id(7), customer_id: customer.id, registration_id: receipt.id,
  original_answers_version: receipt.answers_version, requested_fields: [...fields].sort(),
  reason_code: reason.trim(), state: "queued", provider_reference: null };
const acknowledged = () => Response.json(request, { status: 202 });
function withOpen(row, changes = {}, originalVersion = 1) {
  return { ...row, allowed_actions: [], open_corrections: [
    { request: { ...request, ...changes }, job_id: id(8), original_registration_version: originalVersion },
  ] };
}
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
      assert.equal(count, 3, "one automatic GET after the 503");
      ui.button("查詢原筆").click();
      await ui.until(() => ui.reads.length > count && ui.find('[data-state="unknown"]'));
      assert.deepEqual(ui.reads.slice(count), ["true"]);
      assert.ok(ui.text().includes(reason) && ui.text().includes(ui.writes[0].headers.get("Idempotency-Key")));
      assert.ok(!ui.button("送出更正要求"));
    }
    assert.equal(ui.writes.length, 1);
  });
}

test("202 waits for the original GET and a queued request clears only the exact draft", async t => {
  const ui = await screen(t);
  await ui.submit();
  const [[key, draft]] = ui.drafts;
  ui.drafts.set("other", "保留其他草稿");
  ui.server.post.resolve(acknowledged());
  await ui.until(() => ui.reads.length === 3 && ui.find('[data-state="pending"]'));
  assert.equal(ui.drafts.get(key), draft, "a 202 alone is not the original GET");
  assert.ok(ui.text().includes(reason) && !ui.button("提出更正要求"));
  ui.server.receipt = withOpen(receipt);
  ui.button("查詢原筆").click();
  await ui.until(() => ui.text().includes(id(8)));
  assert.deepEqual([...ui.drafts.keys()], ["other"]);
  assert.equal(ui.drafts.get("other"), "保留其他草稿");
  assert.ok(ui.find('[data-state="pending"]') && ui.text().includes(request.id));
  assert.doesNotMatch(ui.text(), /草稿|網站通知已送出/);
  assert.equal(ui.writes.length, 1);
});

test("failed confirmation GET keeps v1 until an authorized newer receipt includes that exact v1 request", async t => {
  const ui = await screen(t);
  await ui.submit();
  ui.server.read = () => failure(503);
  ui.server.post.resolve(acknowledged());
  await ui.until(() => ui.find('[data-state="failed"]'));
  assert.deepEqual([...ui.drafts.values()].map(JSON.parse), [{ fields, reason }]);
  assert.ok(!ui.input() && !ui.text().includes(reason.trim()));
  ui.server.read = undefined;
  ui.server.receipt = withOpen(newer);
  ui.button("重新載入").click();
  await ui.until(() => ui.button("比較差異"));
  ui.button("比較差異").click();
  await ui.until(() => ui.button("核對新版"));
  assert.equal(ui.drafts.size, 0);
  assert.ok(ui.text().includes(request.id) && ui.text().includes("Q-02"));
  assert.doesNotMatch(ui.text(), /草稿|網站通知已送出/);
  assert.equal(ui.writes.length, 1);
});

for (const [label, row] of [
  ["peer with identical text", withOpen(receipt, { id: id(9) })],
  ["missing original version", withOpen(receipt, {}, null)],
  ["different original version", withOpen(receipt, {}, 2)],
  ["different questionnaire", withOpen(receipt, { original_answers_version: "Q-02" })],
  ["different reason", withOpen(receipt, { reason_code: "另一原因" })],
  ["different selection", withOpen(receipt, { requested_fields: ["answers_version"] })],
  ["newer receipt alone", newer],
]) {
  test("202 followed by " + label + " cannot settle this draft", async t => {
    const ui = await screen(t);
    await ui.submit();
    ui.server.receipt = row;
    ui.server.post.resolve(acknowledged());
    await ui.until(() => ui.text().includes(id(8)) || ui.find('[data-state="changed"]'));
    assert.deepEqual([...ui.drafts.values()].map(JSON.parse), [{ fields, reason }]);
    assert.ok(!ui.button("提出更正要求"));
    if (row === newer) {
      ui.button("比較差異").click();
      await ui.until(() => ui.button("核對新版"));
      assert.ok(ui.text().includes(reason));
      ui.button("核對新版").click();
      await ui.until(() => !ui.find('[data-state="changed"]'));
      assert.ok(!ui.text().includes(reason) && !ui.button("送出更正要求"));
    }
    assert.equal(ui.writes.length, 1);
  });
}

test("lost POST has no acknowledged ID even if a matching open request appears", async t => {
  const ui = await screen(t);
  await ui.submit();
  ui.server.post.reject(new TypeError("lost response"));
  await ui.until(() => ui.find('[data-state="unknown"]'));
  assert.ok(ui.text().includes(reason) && !ui.button("提出更正要求"));
  ui.server.receipt = withOpen(receipt, { state: "sent", provider_reference: "synthetic-receipt" });
  ui.button("查詢原筆").click();
  await ui.until(() => ui.text().includes("synthetic-receipt"));
  assert.deepEqual([...ui.drafts.values()].map(JSON.parse), [{ fields, reason }]);
  assert.ok(!ui.button("提出更正要求"));
  assert.equal(ui.writes.length, 1);
});

test("412 keeps v1 for comparison and a new v2 confirmation clears v2 only", async t => {
  const ui = await screen(t);
  await ui.submit();
  ui.server.post.resolve(failure(412));
  await ui.until(() => ui.text().includes("新版尚未可讀"));
  assert.ok(!ui.input() && !ui.button("提出更正要求"));
  ui.server.receipt = newer;
  ui.button("重新載入").click();
  await ui.until(() => ui.find('[data-state="changed"]'));
  ui.button("比較差異").click();
  await ui.until(() => ui.button("核對新版"));
  assert.ok(ui.text().includes(reason) && !ui.input());
  ui.button("核對新版").click();
  await ui.until(() => ui.button("提出更正要求"));
  assert.equal(ui.input().value, "");
  assert.ok(fields.every(field => !ui.checkbox(field).checked));
  assert.equal(ui.writes.length, 1);

  const secondReason = "請檢視第二版合成資料";
  const second = { ...request, id: id(10), original_answers_version: newer.answers_version, reason_code: secondReason };
  ui.server.post = Promise.withResolvers();
  await ui.fill(secondReason);
  ui.button("送出更正要求").click();
  await ui.until(() => ui.writes.length === 2);
  assert.equal(ui.drafts.size, 2);
  assert.equal(ui.writes[1].headers.get("If-Match"), '"2"');
  assert.notEqual(ui.writes[0].headers.get("Idempotency-Key"), ui.writes[1].headers.get("Idempotency-Key"));
  assert.deepEqual(ui.writes[1].body, { requested_fields: fields, reason_code: secondReason });
  ui.server.receipt = withOpen(newer, { ...second, version: 3, state: "sent", provider_reference: "synthetic-v2" }, 2);
  ui.server.post.resolve(Response.json(second, { status: 202 }));
  await ui.until(() => ui.text().includes("synthetic-v2"));
  assert.deepEqual([...ui.drafts.values()].map(JSON.parse), [{ fields, reason }]);
  assert.ok(!ui.text().includes(reason) && !ui.text().includes("草稿"));
  assert.equal(ui.writes.length, 2);
});

test("close, reopen and a peer's request during delayed preflight keep the exact unsent edit", async t => {
  const ui = await screen(t);
  await ui.fill();
  ui.button("關閉並保留草稿").click();
  await ui.open();
  assert.equal(ui.input().value, reason);
  assert.ok(fields.every(field => ui.checkbox(field).checked));
  const preflight = Promise.withResolvers();
  ui.server.read = () => preflight.promise;
  ui.button("送出更正要求").click();
  await ui.until(() => ui.reads.length === 2 && !ui.input());
  assert.deepEqual([...ui.drafts.values()].map(JSON.parse), [{ fields, reason }]);
  ui.server.read = undefined;
  ui.server.receipt = withOpen(receipt, { reason_code: "另一人的更正要求" });
  preflight.resolve(json(ui.server.receipt));
  await ui.until(() => ui.text().includes("另一人的更正要求"));
  assert.ok(ui.text().includes(reason) && !ui.input());
  assert.equal(ui.confirmations.length, 1);
  assert.equal(ui.writes.length, 0);
});

test("revoked POST and a read-only reopening hide the reason, fields and command", async t => {
  const ui = await screen(t);
  await ui.submit();
  ui.server.post.resolve(failure(403));
  await ui.until(() => ui.find('[data-state="denied"]'));
  assert.ok(!ui.text().includes(reason.trim()) && !ui.input());
  ui.server.receipt = { ...receipt, allowed_actions: [], open_corrections: undefined };
  ui.button("重新核對收件權限").click();
  await ui.until(() => ui.text().includes(receipt.answer_sha256));
  assert.ok(!ui.text().includes(reason.trim()) && !ui.input() && !ui.button("提出更正要求"));
  assert.equal(ui.writes.length, 1);
});

test("an unknown request stays private on a read-only refresh and after the account changes", async t => {
  const ui = await screen(t);
  await ui.submit();
  ui.server.post.resolve(failure(503));
  await ui.until(() => ui.find('[data-state="unknown"]'));
  const key = ui.writes[0].headers.get("Idempotency-Key");
  ui.server.receipt = { ...newer, allowed_actions: [], open_corrections: undefined };
  ui.button("查詢原筆").click();
  await ui.until(() => ui.find('[data-state="changed"]'));
  ui.button("比較差異").click();
  await ui.until(() => ui.button("核對新版"));
  assert.ok(!ui.text().includes(reason.trim()) && !ui.text().includes(key) && !ui.input());
  ui.server.receipt = receipt;
  const other = ui.window.login({ ...operator, key: "other", actor_id: id(11), authorization: "synthetic-other" });
  await ui.mount();
  await ui.open();
  assert.equal(other.size, 0);
  assert.equal(ui.input().value, "");
  assert.ok(!ui.text().includes(reason.trim()) && fields.every(field => !ui.checkbox(field).checked));
  assert.equal(ui.writes.length, 1);
});

async function returnDuringPost(ui) {
  await ui.submit();
  ui.server.customer = { ...customer, id: id(12) };
  ui.server.receipt = { ...receipt, customer_id: ui.server.customer.id };
  await ui.mount();
  await ui.fill("另一客戶的草稿");
  assert.ok(!ui.text().includes(reason.trim()));
  ui.button("關閉並保留草稿").click();
  ui.server.customer = customer;
  ui.server.receipt = receipt;
  await ui.mount();
  assert.ok(ui.text().includes(reason) && !ui.button("提出更正要求") && !ui.input());
  assert.equal(ui.drafts.size, 2);
}

test("customer switch and return during POST keep the original lock until the late 202 and GET", async t => {
  const ui = await screen(t);
  await returnDuringPost(ui);
  ui.server.receipt = withOpen(receipt);
  ui.server.post.resolve(acknowledged());
  await ui.until(() => ui.button("查詢原筆"));
  ui.button("查詢原筆").click();
  await ui.until(() => ui.text().includes(id(8)));
  assert.deepEqual([...ui.drafts.values()].map(JSON.parse), [{ fields, reason: "另一客戶的草稿" }]);
  assert.ok(!ui.text().includes("草稿"));
  assert.equal(ui.writes.length, 1);
});

for (const status of [412, 503]) {
  test("a late " + status + " on return allows GET recovery without losing either customer's draft", async t => {
    const ui = await screen(t);
    await returnDuringPost(ui);
    const count = ui.reads.length;
    if (status === 412) ui.server.receipt = newer;
    ui.server.post.resolve(failure(status));
    if (status === 412) {
      await ui.until(() => ui.button("比較差異"));
      ui.button("比較差異").click();
      await ui.until(() => ui.button("核對新版"));
    } else {
      await ui.until(() => ui.button("查詢原筆"));
      ui.button("查詢原筆").click();
      await ui.until(() => ui.reads.length === count + 2 && ui.find('[data-state="unknown"]'));
    }
    assert.deepEqual(ui.reads.slice(count), status === 412 ? ["true"] : ["true", "true"]);
    assert.ok(ui.text().includes(reason) && !ui.text().includes("另一客戶的草稿") && !ui.input());
    assert.equal(ui.drafts.size, 2);
    assert.equal(ui.writes.length, 1);
  });
}

test("a late acknowledgment cannot affect another login editing the same customer and version", async t => {
  const ui = await screen(t);
  await ui.submit();
  const other = ui.window.login({ ...operator, key: "other", actor_id: id(11), authorization: "synthetic-other" });
  await ui.mount();
  assert.equal(ui.input().value, "");
  const edit = "第二人仍在編輯";
  await ui.fill(edit);
  ui.server.post.resolve(acknowledged());
  await delay(0);
  assert.equal(ui.input().value, edit);
  assert.ok(!ui.text().includes(reason.trim()) && !ui.text().includes(request.id));
  ui.button("關閉並保留草稿").click();
  ui.server.receipt = withOpen(receipt, { id: id(13), reason_code: "另一個未結要求" });
  ui.button("查來源證據").click();
  await ui.until(() => ui.text().includes(id(13)));
  assert.deepEqual([...other.values()].map(JSON.parse), [{ fields, reason: edit }]);
  assert.ok(!ui.text().includes(reason.trim()) && ui.text().includes(edit));
  assert.equal(ui.writes.length, 1);
});
