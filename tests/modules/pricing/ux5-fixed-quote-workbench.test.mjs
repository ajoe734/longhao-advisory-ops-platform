import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), configFile: false, logLevel: "error",
  build: {
    write: false, lib: { entry: "src/features/pricing/FixedQuoteWorkbench.tsx", formats: ["cjs"] },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const compiled = {};
Function("require", "exports", bundle.output.find(item => item.type === "chunk").code)(require, compiled);
const { FixedQuoteWorkbench } = compiled;

const id = "00000000-0000-4000-8000-000000000013";
const url = "/api/v1/pricing/quotes/" + id;
const head = { quote_id: id, version: 4, number: 2, digest: "a".repeat(64), etag: '"4"' };
const terms = {
  quote_id: id, version: 2, service_code: "synthetic", service_scope: "每月服務檢視",
  fixed_price: { amount: "1200.00", currency: "TWD" }, billing_interval: "year", relationship: "next_term",
  service_start: "2027-01-01", service_end: "2028-01-01", start_condition: "次期生效",
  withdrawal_condition: "成立前可撤回", valid_from: "2026-12-18T00:00:00+00:00", valid_until: "2026-12-21T00:00:00+00:00",
};
const work = { operation: "decide_quote", document: terms, digest: head.digest, action: "approve", evidence_id: "review" };
const checker = {
  scope: "synthetic-checker", quote_id: id, actor_type: "human", policy: "approved",
  allowed_actions: ["read_quote", "decide_quote"], current: head, work,
};
const internal = (changes = {}, etag) => {
  const { etag: _, ...body } = { ...head, review: null, reason: null, withdrawn: false, receipts: [], ...changes };
  return Response.json(body, { headers: { ETag: etag ?? '"' + body.version + '"' } });
};
const problem = (status, code) => Response.json({ code, detail: "PROVIDER_PRIVATE" },
  { status, headers: { "X-Correlation-Id": id } });
const written = (status, changes = {}, replayed = false) => {
  const body = { quote_id: id, number: 2, version: 5, digest: head.digest, status, ...changes };
  return Response.json(body, { status: body.version === 1 ? 201 : 200,
    headers: { ETag: '"' + body.version + '"', "Idempotency-Replayed": String(replayed) } });
};

async function mount(t, source, ...responses) {
  const calls = [], confirmations = [];
  window.confirm = text => { confirmations.push(text); return true; };
  const fetcher = async (path, init) => {
    const call = { path, method: init.method, headers: Object.fromEntries(new Headers(init.headers)),
      body: init.body && JSON.parse(init.body), cache: init.cache };
    calls.push(call);
    const response = responses.shift();
    return typeof response === "function" ? response(call) : response;
  };
  const main = document.querySelector("main");
  const root = createRoot(main);
  t.after(() => act(() => root.unmount()));
  const render = (source, props) => act(async () => root.render(
    createElement(FixedQuoteWorkbench, { fetcher, source, ...props })));
  await render(source);
  const button = name => [...main.querySelectorAll("button")].find(b => b.textContent === name);
  const click = async name => {
    const b = button(name);
    assert.ok(b && !b.disabled, `expected enabled ${name} in ${main.textContent}`);
    await act(async () => b.click());
  };
  return { main, calls, confirmations, render, fetcher, button, click, text: () => main.textContent,
    paths: () => calls.map(c => c.method + " " + c.path), posts: () => calls.filter(c => c.method === "POST") };
}

test("no authority means no request or evidence input", async t => {
  const ui = await mount(t);
  assert.match(ui.text(), /缺少.*權威來源/);
  assert.equal(ui.main.querySelector("input,button"), null);
  assert.equal(ui.calls.length, 0);
});

test("an evidence reference alone cannot replace an approved policy", async t => {
  const ui = await mount(t, { ...checker, policy: undefined }, internal());
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /政策未核定/);
  assert.ok(!ui.button("核准此版"));
  assert.deepEqual(ui.paths(), ["GET " + url]);
});

test("approve only the reviewed terms, preserving the independent aggregate ETag", async t => {
  const ui = await mount(t, checker, internal(), written("awaiting_customer"));
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /狀態版 4.*條件版 2/);
  await ui.click("核准此版");
  assert.deepEqual(ui.paths(), ["GET " + url, "POST " + url + "/decisions"]);
  assert.deepEqual(ui.calls[1].body, { evidence_id: "review" });
  assert.equal(ui.calls[1].headers["if-match"], '"4"');
  assert.match(ui.calls[1].headers["idempotency-key"], /^[A-Za-z0-9._:-]{8,128}$/);
  assert.match(ui.text(), /狀態版 5.*條件版 2/);
  assert.match(ui.text(), /待客戶決定/);
});

for (const [status, code, expected] of [
  [403, "QUOTE_ACCESS_DENIED", /無權/],
  [409, "QUOTE_DECISION_INVALID", /重新檢視/],
  [503, "QUOTE_AUTHORITY_UNAVAILABLE", /權威來源.*無法/],
]) {
  test(`read ${status} remains distinct, no raw problem or automatic retry`, async t => {
    const ui = await mount(t, checker, problem(status, code));
    await ui.click("讀取最新報價");
    assert.match(ui.text(), expected);
    assert.doesNotMatch(ui.text(), /PROVIDER_PRIVATE/);
    assert.ok(!ui.button("核准此版"));
    assert.deepEqual(ui.paths(), ["GET " + url]);
  });
}

test("an unresolved receipt followed by read is still unknown, query only the original", async t => {
  const ui = await mount(t, checker,
    internal({ review: "approve", receipts: ["unknown", "read"] }),
    internal({ version: 5, review: "approve", receipts: ["unknown", "read", "accepted"] }));
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /回執未知/);
  assert.ok(!ui.button("核准此版"));
  await ui.click("查詢原筆");
  assert.match(ui.text(), /接受回執/);
  assert.deepEqual(ui.paths(), ["GET " + url, "GET " + url]);
});

const operator = { ...checker, scope: "synthetic-operator", work: undefined,
  allowed_actions: ["preview_quote", "check_accepted_quote"] };
const adapter = { ...checker, scope: "synthetic-adapter", actor_type: "service",
  allowed_actions: ["receive_quote_receipt"],
  work: { operation: "receive_quote_receipt", evidence_id: "original", digest: head.digest, document: terms } };

function changeVersion(ui, version) {
  const input = ui.main.querySelector("input");
  return act(async () => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, version);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  });
}

test("history is requested by aggregate, never writable, malformed input sends nothing", async t => {
  const ui = await mount(t, checker, internal({ version: 3 }), internal());
  for (const value of ["", "01", "0", "1.0", "2147483648"]) {
    await changeVersion(ui, value);
    await ui.click("查閱歷史版");
    assert.equal(ui.main.querySelector("input").getAttribute("aria-invalid"), "true");
  }
  await changeVersion(ui, "3");
  await ui.click("查閱歷史版");
  assert.match(ui.text(), /歷史版本.*狀態版 3.*條件版 2/);
  assert.ok(!ui.button("核准此版"));
  await ui.click("查閱歷史版");
  assert.match(ui.text(), /回應不符/);
  assert.ok(!ui.button("核准此版"));
  assert.deepEqual(ui.paths(), Array(2).fill("GET " + url + "?version=3"));
});

test("preview and acceptance have separate projections, permissions and version checks", async t => {
  const price = "99999999999999.999999";
  const ui = await mount(t, operator,
    Response.json({ ...terms, fixed_price: { ...terms.fixed_price, amount: price, cost: "SECRET" },
      reason: "SECRET", willingness: "SECRET", digest: head.digest }),
    Response.json({ quote_id: id, version: 4, accepted: false }, { headers: { ETag: '"4"' } }),
    Response.json({ ...terms, version: head.version }));
  assert.ok(!ui.button("讀取最新報價"));
  await ui.click("預覽對客報價");
  const preview = ui.main.querySelector('[aria-label="對客報價預覽"]').textContent;
  for (const part of [price, "TWD", "條件版 2", "下期切換", terms.valid_until, terms.valid_from,
    terms.service_scope, terms.service_code, terms.start_condition, terms.withdrawal_condition,
    terms.service_start, terms.service_end]) assert.ok(preview.includes(part), part);
  assert.doesNotMatch(ui.text(), /SECRET|aaaaaa/);
  assert.equal(ui.calls[0].headers["if-match"], undefined);
  await ui.click("重查接受證據");
  assert.match(ui.text(), /沒有有效/);
  assert.ok(!ui.button("查看申辦"));
  assert.equal(ui.calls[1].headers["if-match"], '"4"');
  await ui.click("預覽對客報價");
  assert.match(ui.text(), /回應不符/);
  assert.doesNotMatch(ui.text(), /每月服務檢視/);
  assert.deepEqual(ui.paths(), ["GET " + url + "/preview", "GET " + url + "/acceptance", "GET " + url + "/preview"]);
  assert.ok(ui.calls.every(c => c.cache === "no-store" && !c.body && !c.headers["idempotency-key"]));
});

test("authority must match the exact original, role and version before POST", async t => {
  const ui = await mount(t, checker, ...Array.from({ length: 9 }, () => internal()));
  for (const bad of [
    { current: { ...head, etag: 'W/"4"' } }, { current: { ...head, etag: '"2"' } },
    { work: { ...work, document: undefined } }, { work: { ...work, digest: "b".repeat(64) } },
    { work: { ...work, document: { ...terms, version: 4 } } }, { work: { ...work, evidence_id: "bad ref" } },
    { work: { ...work, action: "return", reason: "" } }, { work: { ...work, document: { ...terms, fixed_price: null } } },
    { work: adapter.work, allowed_actions: ["read_quote", "receive_quote_receipt"] },
  ]) {
    await ui.render({ ...checker, ...bad });
    await ui.click("讀取最新報價");
    assert.equal(ui.main.querySelector(".work-actions button"), null);
  }
  assert.equal(ui.calls.length, 9);
  assert.equal(ui.posts().length, 0);
});

test("cancel, double click, remount and unknown outcome preserve one POST, original GET only", async t => {
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  const ui = await mount(t, checker, internal(), () => pending, internal(), internal({ review: "approve", version: 5 }));
  await ui.click("讀取最新報價");
  const confirm = window.confirm;
  window.confirm = () => false;
  await ui.click("核准此版");
  assert.equal(ui.posts().length, 0);
  window.confirm = confirm;
  const button = ui.button("核准此版");
  await act(async () => { button.click(); button.click(); });
  assert.equal(ui.posts().length, 1);
  assert.deepEqual(ui.confirmations.length, 1);
  assert.match(ui.confirmations[0], /狀態版 4.*條件版 2[\s\S]*1200.00 TWD/);
  assert.ok(ui.button("讀取最新報價").disabled);
  await ui.render(undefined);
  await ui.render(checker);
  assert.match(ui.text(), /處理中/);
  await act(async () => { release(problem(503, "QUOTE_PERSISTENCE_UNAVAILABLE")); });
  assert.match(ui.text(), /結果未知/);
  assert.equal(ui.calls.length, 2);
  await ui.click("查詢原筆");
  assert.ok(!ui.button("核准此版"));
  await ui.click("查詢原筆");
  assert.match(ui.text(), /有核准紀錄/);
  assert.deepEqual(ui.paths(), ["GET " + url, "POST " + url + "/decisions", "GET " + url, "GET " + url]);
});

for (const [name, reply] of [
  ["network failure", () => { throw new Error("PROVIDER_PRIVATE"); }],
  ["broken JSON", () => new Response("{")], ["wrong digest", () => written("awaiting_customer", { digest: "b".repeat(64) })],
  ["wrong terms", () => written("awaiting_customer", { number: 3 })],
  ["wrong aggregate", () => written("awaiting_customer", { version: 6 })],
]) {
  test(name + " after submission cannot infer approval or resubmit", async t => {
    const ui = await mount(t, checker, internal(), reply, internal());
    await ui.click("讀取最新報價");
    await ui.click("核准此版");
    assert.match(ui.text(), /結果未知/);
    assert.doesNotMatch(ui.text(), /PROVIDER_PRIVATE|待客戶決定/);
    await ui.click("查詢原筆");
    assert.ok(!ui.button("核准此版"));
    assert.deepEqual(ui.paths(), ["GET " + url, "POST " + url + "/decisions", "GET " + url]);
  });
}

for (const status of [409, 412]) {
  test(status + " blocks stale evidence and compares only after explicit current read", async t => {
    const ui = await mount(t, checker, internal(), problem(status, "QUOTE_DECISION_INVALID"),
      internal({ version: 5, number: 3, digest: "b".repeat(64) }));
    await ui.click("讀取最新報價");
    await ui.click("核准此版");
    assert.match(ui.text(), /重新檢視/);
    assert.equal(ui.calls.length, 2);
    await ui.click("查詢原筆");
    await ui.click("比較差異");
    assert.match(ui.text(), /原條件摘要 a+.*最新摘要 b+/);
    assert.ok(!ui.button("核准此版"));
    assert.deepEqual(ui.paths(), ["GET " + url, "POST " + url + "/decisions", "GET " + url]);
  });
}

test("a different authorized fetcher cannot inherit even a late internal read", async t => {
  let resolve;
  const ui = await mount(t, checker, internal({ reason: "PRIVATE-A", review: "approve" }),
    () => new Promise(done => { resolve = done; }));
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /PRIVATE-A/);
  await ui.render(checker, { fetcher: async () => internal() });
  assert.doesNotMatch(ui.text(), /PRIVATE-A/);
  await ui.render(checker);
  await ui.click("讀取最新報價");
  await ui.render(checker, { fetcher: async () => internal() });
  await act(async () => resolve(internal({ review: "approve", reason: "PRIVATE-LATE" })));
  assert.doesNotMatch(ui.text(), /PRIVATE/);
});

test("grant loss while a receipt is pending never exposes the late response", async t => {
  let resolve;
  const ui = await mount(t, adapter, () => new Promise(done => { resolve = done; }));
  await ui.render(adapter, { onLocateOriginal() {} });
  await ui.click("核對並登錄回執");
  await ui.render({ ...adapter, allowed_actions: [] });
  await act(async () => resolve(written("accepted")));
  assert.doesNotMatch(ui.text(), /接受回執|1200|狀態版 5/);
  assert.equal(ui.posts().length, 1);
});
