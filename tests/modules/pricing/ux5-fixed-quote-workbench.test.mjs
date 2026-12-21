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
