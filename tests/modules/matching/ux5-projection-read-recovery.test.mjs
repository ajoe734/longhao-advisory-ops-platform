import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

// Bundle the production UI-08 route in memory. Only the HTTP boundary is synthetic.
const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const customer = "00000000-0000-0000-0000-00000000000a";
const path = id => `/api/v1/customers/${id}/portfolio-matching`;
const view = {
  version: 4, evaluation_version: 2, evaluated_at: "2026-12-12T02:20:00Z",
  state: "needs_review", reason: "profile_incomplete", stale: false, clarification_requested: false,
  rule_version: "rule-1", profile_version: "profile-1", assessment_ref: customer,
  cohort: null, declined: false, handoff_id: null, candidates: [], history: [],
};
const run = { evaluated_at: view.evaluated_at, evaluation_version: 1, rule_version: "history-1", state: "no_match" };
const problem = status => new Response(null, { status, headers: { "X-Correlation-Id": "request-" + status } });

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, respond) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=reviewer#/suitability/assessments/synthetic-id",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const actor = { key: "reviewer", roles: ["suitability_reviewer"], label: "合成人員",
    actor_id: "reviewer", group: "合成", authorization: "synthetic-reviewer" };
  const requests = [];
  window.fetch = async (url, init) => {
    // The page's own read of answers and requirements is covered by ux5-clarification-case.test.mjs.
    if (url.includes("/clarification") && !init.method && !window.document.querySelector("dialog[open]")) return new Promise(() => {});
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M03", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [
      actor, { ...actor, key: "sales", actor_id: "sales", roles: ["sales"] },
    ] });
    const request = { url, method: init.method ?? "GET", headers: init.headers, body: init.body, signal: init.signal };
    requests.push(request);
    return respond(request);
  };
  window.eval(script);
  const panel = () => window.document.querySelector('[aria-labelledby="matching-title"]');
  await until(panel);
  const find = selector => panel().querySelector(selector);
  const button = label => [...panel().querySelectorAll("button")].find(node =>
    typeof label === "string" ? node.textContent === label : label.test(node.textContent));
  const lookup = (id = customer) => {
    const field = find("input");
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, id);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
    button("查詢").click();
  };
  lookup();
  return { window, panel, button, find, lookup, requests, text: () => panel().textContent,
    posts: () => requests.filter(r => r.method === "POST") };
}

const candidate = {
  portfolio_ref: "synthetic", listing_version: 1, name: "合成模型", market: "", risk_level: "future",
  risk_as_of: view.evaluated_at, description_version: "", description: "",
  state: "eligible", reason: "", offer: null,
};
const valid = { ...view, candidates: [candidate], history: [run] };

for (const [name, patch] of [
  ["null candidate", { candidates: [null] }],
  ["null history row", { history: [null] }],
  ["missing candidate description", { candidates: [{ ...candidate, description: undefined }] }],
  ["invalid candidate state", { candidates: [{ ...candidate, state: "no_match" }] }],
  ["incomplete offer", { candidates: [{ ...candidate, offer: { amount: 42 } }] }],
  ["invalid history version", { history: [{ ...run, evaluation_version: "1" }] }],
  ["invalid history state", { history: [{ ...run, state: "excluded" }] }],
  ["invalid profile version", { profile_version: {} }],
]) {
  test(name + " fails safely and retries only the customer GET", async t => {
    let current = { ...valid, ...patch };
    const { find, button, requests, text } = await mount(t, () => Response.json(current));
    await until(() => find('[data-state="failed"]') || button("重新整理"));
    assert.match(text(), /MATCHING_READ/);
    assert.ok(!button("重新評估") && !button("請求釐清"));
    current = valid;
    button("重新載入").click();
    await until(() => button("重新整理"));
    assert.match(text(), /合成模型.*依據不足/);
    assert.deepEqual(requests.map(r => [r.method, r.url]), Array(2).fill(["GET", path(customer)]));
  });
}

for (const status of [401, 403]) {
  test("retry respects " + status + " and removes prior details", async t => {
    const replies = [Response.json(valid), Response.json({ ...valid, history: [null] }), problem(status)];
    const { button, find, text, requests } = await mount(t, () => replies.shift());
    await until(() => button("重新整理"));
    button("重新整理").click();
    await until(() => find('[data-state="failed"]'));
    button("重新載入").click();
    await until(() => find('[data-state="denied"]'));
    assert.doesNotMatch(text(), /合成模型|rule-1|重新載入|重新評估|請求釐清/);
    assert.deepEqual(requests.map(r => r.method), ["GET", "GET", "GET"]);
  });
}

test("retry keeps the selected historical version read-only", async t => {
  const replies = [valid, { ...valid, ...run, candidates: [null] }, { ...valid, ...run }];
  const { button, text, requests } = await mount(t, () => Response.json(replies.shift()));
  await until(() => button(/^第 1 次/));
  button(/^第 1 次/).click();
  await until(() => button("重新載入"));
  button("重新載入").click();
  await until(() => text().includes("歷史評估 · 唯讀"));
  assert.ok(!button("重新評估") && !button("請求釐清"));
  const history = path(customer) + "?evaluation_version=1";
  assert.deepEqual(requests.map(r => [r.method, r.url]), [
    ["GET", path(customer)], ["GET", history], ["GET", history],
  ]);
});

test("invalid 200 receipt and replay preflight preserve the original command until explicit replay", async t => {
  const stale = { ...valid, state: "needs_review", reason: "evaluation_stale", stale: true };
  const invalid = { ...valid, history: [null] };
  const replies = [stale, invalid, valid, invalid, valid, valid].map(data => Response.json(data));
  replies.push(Response.json(valid, { headers: { "Idempotency-Replayed": "true" } }), Response.json(valid));
  const { button, posts, requests } = await mount(t, () => replies.shift());
  await until(() => button("重新評估"));
  button("重新評估").click();
  await until(() => button("查詢原筆"));
  button("查詢原筆").click();
  await until(() => button("以原鍵重播"));
  button("以原鍵重播").click();
  await until(() => button("重新載入"));
  assert.equal(posts().length, 1);
  // Retry the failed preflight as a read. A new explicit click is required.
  button("重新載入").click();
  await until(() => button("以原鍵重播"));
  assert.equal(posts().length, 1);
  button("以原鍵重播").click();
  await until(() => button("重新評估") && !button("以原鍵重播"));
  assert.deepEqual(requests.map(r => r.method), ["GET", "POST", "GET", "GET", "GET", "GET", "POST", "GET"]);
  const key = posts()[0].headers.get("Idempotency-Key");
  assert.ok(key);
  for (const post of posts()) {
    assert.equal(post.url, path(customer) + "/evaluations");
    assert.equal(post.headers.get("Idempotency-Key"), key);
    assert.equal(post.headers.get("If-Match"), '"4"');
    assert.deepEqual(JSON.parse(post.body), { action: "evaluate" });
  }
});

test("412 survives malformed reload until version comparison", async t => {
  const stale = { ...valid, state: "needs_review", reason: "evaluation_stale", stale: true };
  const replies = [Response.json(stale), problem(412), Response.json({ ...valid, history: [null] }),
    Response.json({ ...valid, version: 5 })];
  const { button, text, posts } = await mount(t, () => replies.shift());
  await until(() => button("重新評估"));
  button("重新評估").click();
  await until(() => text().includes("request-412"));
  button("重新整理").click();
  await until(() => button("重新載入"));
  assert.match(text(), /request-412/);
  button("重新載入").click();
  await until(() => button("比較差異"));
  assert.match(text(), /您看的版本 4.*目前版本 5/);
  assert.ok(button("重新評估").disabled);
  assert.equal(posts().length, 1);
});
