import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

// Mount the real screen so ReceiptContext, the preflight, the POST and error
// handling are all exercised. Keep the shell's per-login draft store observable.
const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const entry = fileURLToPath(new URL("src/merge-review-fixture.js", admin));
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  plugins: [{
    name: "merge-review-fixture",
    resolveId(id) { if (id === entry) return id; },
    load(id) {
      if (id === entry) return `
        import { createElement } from "react";
        import { createRoot } from "react-dom/client";
        import { Drafts } from "./shell/drafts";
        import { authorizedFetch } from "./shell/runtime";
        import { Customer360Screen } from "./screens/onboarding";
        const root = createRoot(document.getElementById("root"));
        window.mount = (customer, identity, drafts) => {
          const path = "/customers/" + customer;
          root.render(createElement(Drafts.Provider, { value: drafts },
            createElement(Customer360Screen, { key: identity.key + path, path,
              template: "/customers/:id", identity, fetcher: authorizedFetch(identity) })));
        };
      `;
    },
  }],
  build: { write: false, sourcemap: false, lib: { entry, formats: ["iife"], name: "ReviewFixture" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-12T02:00:00Z";
const base = { tenant_id: id(1), created_at: at, updated_at: at, version: 1, allowed_actions: [] };
const reviewer = { actor_id: id(2), key: "reviewer", roles: ["cms_supervisor"], authorization: "synthetic-reviewer" };
const customer = { ...base, id: id(3), status: "active", display_name: "合成客戶" };
const merge = { ...base, id: id(4), source_customer_id: customer.id, target_customer_id: id(5),
  proposer_id: id(6), reviewer_id: null, status: "proposed", allowed_actions: ["decide_customer_merge"] };
const receipt = { ...base, id: id(7), customer_id: customer.id, event_id: id(8), event_version: 1,
  submission_state: "submitted", state: "validated", occurred_at: at, answers_version: "Q-01",
  answer_sha256: "a".repeat(64), attachments: [], inconsistency_codes: [], consents: [], duplicate_review_case_ids: [merge.id] };
const registrationPath = "/api/v1/legendflow/registrations/" + receipt.id;
const mergePath = "/api/v1/customer-merges/" + merge.id;
const reason = "  已比對合成身分證據  ";
const json = value => Response.json(value, { headers: { ETag: '"' + value.version + '"' } });
const failure = status => Response.json({ code: "synthetic", detail: "private-detail", correlation_id: id(9) }, { status });

async function screen(t) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/", runScripts: "outside-only", pretendToBeVisual: true,
  });
  const drafts = new Map(), reads = [], writes = [], unexpected = [], confirmations = [];
  t.after(() => { window.close(); assert.deepEqual(unexpected, []); });
  const find = selector => window.document.querySelector(selector);
  const button = label => [...window.document.querySelectorAll("button")].find(b => b.textContent.trim() === label);
  const text = () => window.document.body.textContent;
  const input = () => find('input[name="merge_reason"]');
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
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  const post = Promise.withResolvers();
  const server = { customer, receipt, merge, post };
  window.fetch = async (url, init) => {
    if (init.method === "POST") {
      writes.push({ url, headers: init.headers, body: JSON.parse(init.body) });
      return server.post.promise;
    }
    reads.push(url);
    if (url === "/api/v1/customers/" + server.customer.id + "/360") return json({ customer: server.customer, sources: [] });
    if (url === registrationPath) return json(server.receipt);
    if (url === mergePath) return server.readMerge ? server.readMerge() : json(server.merge);
    unexpected.push(url);
    return failure(404);
  };
  window.eval(script);
  async function mount(actor = reviewer, store = drafts) {
    window.mount(server.customer.id, actor, store);
    await until(() => button("開啟收件") && !find('input[placeholder="UUID"]').value);
    change(find('input[placeholder="UUID"]'), receipt.id);
    await delay(0);
    button("開啟收件").click();
    await open();
  }
  async function open() {
    await until(() => button("開啟合併覆核 " + merge.id));
    button("開啟合併覆核 " + merge.id).click();
    await until(() => find("dialog[open]") || find('[data-state="denied"]'));
  }
  async function close() {
    button("關閉覆核").click();
    await until(() => !find("dialog[open]"));
  }
  async function fill(choice = "approve", value = reason) {
    find('input[value="' + choice + '"]').click();
    change(input(), value);
    await delay(0);
  }
  async function submit(choice = "approve") {
    await fill(choice);
    const send = button("送出身分判定");
    send.click();
    send.click();
    await until(() => writes.length && find('dialog [data-state="loading"]'));
    assert.equal(writes.length, 1);
    assert.equal(writes[0].url, mergePath + "/decision");
    assert.equal(writes[0].headers.get("Authorization"), reviewer.authorization);
    assert.equal(writes[0].headers.get("If-Match"), '"1"');
    assert.ok(writes[0].headers.get("Idempotency-Key"));
    assert.deepEqual(writes[0].body, { decision: choice, reason_code: reason.trim() });
    assert.ok(!button("送出身分判定"));
  }
  await mount();
  return { drafts, server, post, reads, writes, confirmations, find, button, text, input, until, mount, open, close, fill, submit };
}

for (const [status, outcome] of [[422, "failed"], [503, "unknown"]]) {
  test("delayed " + status + " preserves the original reason through close and reopen", async t => {
    const ui = await screen(t);
    await ui.submit();
    const pending = [...ui.drafts.values()];
    ui.post.resolve(failure(status));
    await ui.until(() => ui.find('dialog [data-state="' + outcome + '"]'));
    assert.ok(pending.includes(reason), "reason lost before the POST settled");
    assert.ok(ui.text().includes(reason), "missing read-only draft");
    assert.doesNotMatch(ui.text(), /已核准|核准成功|private-detail/);
    assert.ok(!ui.button("送出身分判定"));
    assert.equal(ui.confirmations.length, 1, "sending must not prompt to discard the draft");
    await ui.close();
    await ui.open();
    if (outcome === "failed") {
      assert.equal(ui.input().value, reason);
      assert.ok(!ui.find('input[name="decision"]:checked'));
    } else {
      assert.ok(ui.text().includes(reason) && ui.text().includes(ui.writes[0].headers.get("Idempotency-Key")));
      const count = ui.reads.length;
      ui.button("查詢原筆").click();
      await ui.until(() => ui.reads.length > count && ui.find('[data-state="unknown"]'));
      assert.deepEqual(ui.reads.slice(count), [mergePath]);
      assert.ok(ui.text().includes(reason) && !ui.button("送出身分判定"));
    }
    assert.equal(ui.writes.length, 1);
  });
}

for (const [decision, status] of [["approve", "applied"], ["reject", "rejected"]]) {
  test("confirmed " + status + " clears only the submitted version's draft", async t => {
    const ui = await screen(t);
    ui.drafts.set("other", "其他草稿");
    await ui.submit(decision);
    assert.ok([...ui.drafts.values()].includes(reason));
    ui.server.merge = { ...merge, version: 2, reviewer_id: reviewer.actor_id, status, allowed_actions: [] };
    ui.server.receipt = { ...receipt, duplicate_review_case_ids: [] };
    ui.post.resolve(json(ui.server.merge));
    await ui.until(() => ui.reads.filter(url => url === registrationPath).length === 2
      && ui.text().includes(receipt.answer_sha256) && !ui.text().includes(merge.id));
    assert.deepEqual([...ui.drafts], [["other", "其他草稿"]]);
    assert.ok(!ui.text().includes(reason) && !ui.button("送出身分判定"));
    assert.equal(ui.writes.length, 1);
  });
}

test("412 locks a stale read, then requires comparison and a fresh decision", async t => {
  const ui = await screen(t);
  await ui.submit();
  ui.post.resolve(failure(412));
  await ui.until(() => ui.find('[data-state="failed"]'));
  assert.ok(!ui.button("送出身分判定"));
  assert.ok([...ui.drafts.values()].includes(reason));
  ui.server.merge = { ...merge, version: 2 };
  ui.button("重新載入").click();
  await ui.until(() => ui.find('[data-state="changed"]'));
  assert.ok(!ui.input() && !ui.button("送出身分判定"));
  ui.button("比較差異").click();
  await ui.until(() => ui.button("重新核對身分"));
  assert.ok(ui.text().includes(reason) && !ui.button("送出身分判定"));
  ui.button("重新核對身分").click();
  await ui.until(ui.input);
  assert.equal(ui.input().value, "");
  assert.ok(!ui.find('input[name="decision"]:checked'));
  ui.button("送出身分判定").click();
  await ui.until(() => ui.find('[data-state="invalid"]'));
  assert.equal(ui.writes.length, 1);
  const updated = "新版已核實為不同客戶";
  const second = ui.server.post = Promise.withResolvers();
  await ui.fill("reject", updated);
  ui.button("送出身分判定").click();
  await ui.until(() => ui.writes.length === 2);
  assert.deepEqual(ui.writes[1].body, { decision: "reject", reason_code: updated });
  assert.equal(ui.writes[1].headers.get("If-Match"), '"2"');
  assert.notEqual(ui.writes[0].headers.get("Idempotency-Key"), ui.writes[1].headers.get("Idempotency-Key"));
  ui.server.merge = { ...merge, version: 3, status: "rejected", reviewer_id: reviewer.actor_id, allowed_actions: [] };
  ui.server.receipt = { ...receipt, duplicate_review_case_ids: [] };
  second.resolve(json(ui.server.merge));
  await ui.until(() => ui.reads.filter(url => url === registrationPath).length === 2
    && ui.text().includes(receipt.answer_sha256) && !ui.text().includes(merge.id));
  assert.deepEqual([...ui.drafts.values()], [reason], "only v2 was accepted");
  assert.equal(ui.writes.length, 2);
});

test("the refreshed registration may remove a successful case before the detail read returns", async t => {
  const ui = await screen(t);
  await ui.submit();
  const detail = Promise.withResolvers();
  ui.server.readMerge = () => detail.promise;
  ui.server.receipt = { ...receipt, duplicate_review_case_ids: [] };
  const applied = { ...merge, version: 2, reviewer_id: reviewer.actor_id, status: "applied", allowed_actions: [] };
  ui.post.resolve(json(applied));
  await ui.until(() => ui.reads.filter(url => url === registrationPath).length === 2
    && ui.text().includes(receipt.answer_sha256) && !ui.text().includes(merge.id));
  detail.resolve(json(applied));
  await ui.until(() => ui.drafts.size === 0);
  assert.ok(!ui.text().includes(reason) && !ui.button("送出身分判定"));
  assert.equal(ui.writes.length, 1);
});

test("a peer's matching decision after 412 is not a confirmation of this POST", async t => {
  const ui = await screen(t);
  await ui.submit();
  ui.server.merge = { ...merge, version: 2, status: "applied", reviewer_id: id(10), allowed_actions: [] };
  ui.post.resolve(failure(412));
  await ui.until(() => ui.find('[data-state="changed"]'));
  ui.button("比較差異").click();
  await ui.until(() => ui.button("重新核對身分"));
  assert.ok([...ui.drafts.values()].includes(reason));
  assert.ok(!ui.text().includes(reason) && !ui.button("送出身分判定"));
  await ui.close();
  ui.button("查來源證據").click();
  await ui.until(() => ui.reads.filter(url => url === registrationPath).length === 2);
  await ui.open();
  assert.ok([...ui.drafts.values()].includes(reason), "a later manual refresh must not settle a 412");
  assert.equal(ui.writes.length, 1);
});

test("closing while the POST is pending preserves its lock and original reason", async t => {
  const ui = await screen(t);
  await ui.submit("reject");
  await ui.close();
  await ui.open();
  assert.ok(ui.find('dialog [data-state="loading"]') && !ui.button("送出身分判定"));
  ui.post.reject(new TypeError("connection lost"));
  await ui.until(() => ui.find('[data-state="unknown"]'));
  assert.ok(ui.text().includes(reason) && !ui.button("送出身分判定"));
  assert.equal(ui.writes.length, 1);
});

test("reopened drawer observes a late successful POST with a still-listed case", async t => {
  const ui = await screen(t);
  await ui.submit("reject");
  await ui.close();
  await ui.open();
  assert.ok(!ui.button("送出身分判定"));
  ui.server.merge = { ...merge, version: 2, reviewer_id: reviewer.actor_id, status: "rejected", allowed_actions: [] };
  ui.post.resolve(json(ui.server.merge));
  await ui.until(() => ui.text().includes("不同客戶，未合併"));
  // It is the reviewer's own confirmed decision, so it is not reported as someone else's change.
  assert.ok(!ui.find('[data-state="changed"]') && !ui.button("送出身分判定"));
  assert.equal(ui.drafts.size, 0);
  assert.equal(ui.writes.length, 1);
});

test("closing during preflight cancels dispatch and returns the reason without a choice", async t => {
  const ui = await screen(t);
  const preflight = Promise.withResolvers();
  ui.server.readMerge = () => preflight.promise;
  await ui.fill();
  ui.button("送出身分判定").click();
  await ui.until(() => ui.reads.filter(url => url === mergePath).length === 2);
  await ui.close();
  ui.server.readMerge = undefined;
  preflight.resolve(json(merge));
  await ui.open();
  await ui.until(ui.input);
  assert.equal(ui.input().value, reason);
  assert.ok(!ui.find('input[name="decision"]:checked'));
  assert.equal(ui.writes.length, 0);
});

test("maker and revoked reviewer cannot view or send a saved reason", async t => {
  const ui = await screen(t);
  await ui.fill();
  ui.server.merge = { ...merge, allowed_actions: [] };
  ui.button("送出身分判定").click();
  await ui.until(() => ui.find('[data-state="denied"]'));
  assert.ok(!ui.input() && !ui.text().includes(reason) && !ui.text().includes(merge.target_customer_id));
  const maker = { ...reviewer, key: "maker", actor_id: merge.proposer_id, authorization: "synthetic-maker" };
  await ui.mount(maker, new Map());
  assert.ok(!ui.input() && !ui.button("送出身分判定"));
  assert.match(ui.text(), /與提案人不同/);
  assert.equal(ui.writes.length, 0);
});

test("POST 403 and a read-only reopen hide the submitted draft", async t => {
  const ui = await screen(t);
  await ui.submit();
  ui.post.resolve(failure(403));
  await ui.until(() => ui.find('[data-state="denied"]'));
  assert.ok(!ui.text().includes(reason) && !ui.text().includes(merge.target_customer_id));
  ui.server.merge = { ...merge, allowed_actions: [] };
  ui.button("開啟收件").click();
  await ui.until(() => !ui.find('[data-state="denied"]'));
  await ui.open();
  assert.ok(!ui.text().includes(reason) && !ui.input() && !ui.button("送出身分判定"));
  assert.equal(ui.writes.length, 1);
});

test("the other customer of the same case and another login do not inherit the reason", async t => {
  const ui = await screen(t);
  await ui.submit();
  ui.post.resolve(failure(409));
  await ui.until(() => ui.find('dialog [data-state="failed"]'));
  ui.button("重新載入").click();
  await ui.until(ui.input);
  assert.equal(ui.input().value, reason);
  await ui.close();
  ui.server.customer = { ...customer, id: merge.target_customer_id };
  ui.server.receipt = { ...receipt, customer_id: merge.target_customer_id };
  await ui.mount();
  assert.equal(ui.input().value, "");
  assert.ok(!ui.text().includes(reason));
  ui.server.customer = customer;
  ui.server.receipt = receipt;
  await ui.mount();
  assert.equal(ui.input().value, reason);
  await ui.mount({ ...reviewer, key: "other", actor_id: id(11), authorization: "synthetic-other" }, new Map());
  assert.equal(ui.input().value, "");
  assert.ok(!ui.text().includes(reason));
  assert.equal(ui.writes.length, 1);
});

for (const field of ["tenant_id", "source_customer_id", "target_customer_id"]) {
  test("changed " + field + " at preflight blocks the original decision", async t => {
    const ui = await screen(t);
    await ui.fill();
    ui.server.merge = { ...merge, [field]: id(12) };
    ui.button("送出身分判定").click();
    await ui.until(() => ui.find('[data-state="denied"]'));
    assert.ok(!ui.button("送出身分判定") && !ui.input() && !ui.text().includes(reason));
    assert.equal(ui.writes.length, 0);
  });
}
