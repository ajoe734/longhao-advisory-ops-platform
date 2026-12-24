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
const other = "00000000-0000-0000-0000-00000000000b";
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

test("lost evaluation response after commit: repeated lookup and retry cannot create a second command", async t => {
  let current = { ...view, stale: true, reason: "evaluation_stale" };
  const committed = new Set();
  const { button, find, lookup, requests, text } = await mount(t, request => {
    if (request.method === "GET") return Response.json(current);
    committed.add(request.headers.get("Idempotency-Key"));
    current = { ...view, version: 5, evaluation_version: 3, profile_version: "profile-2" };
    throw new TypeError("response lost after commit");
  });
  await until(() => button("重新評估"));
  button("重新評估").click();
  await until(() => find('[data-state="unknown"]') || find(".action-error"));
  lookup();
  await until(() => text().includes("profile-2"));
  button("重新評估").click();
  await delay(20);
  assert.equal(committed.size, 1, "a new key would record another evaluation command");
  assert.deepEqual(requests.map(r => [r.method, r.url]), [
    ["GET", path(customer)], ["POST", path(customer) + "/evaluations"], ["GET", path(customer)],
  ]);
  assert.equal(requests[1].headers.get("If-Match"), '"4"');
  assert.match(requests[1].headers.get("Idempotency-Key"), /^portfolio-matching:[a-f0-9-]+$/);
  assert.equal(requests[1].headers.get("Authorization"), "synthetic-reviewer");
  assert.deepEqual(JSON.parse(requests[1].body), { action: "evaluate" });
  assert.match(text(), /已查到較新的評估/);
  assert.ok(button("重新評估").disabled);
});

test("unknown clarification survives failed reads, denied access, customer and history changes", async t => {
  let current = { ...view, history: [run] };
  const { button, find, text, lookup, posts, requests } = await mount(t, ({ method, url }) => {
    if (method === "POST") return problem(503);
    if (url === path(other)) return Response.json({ ...view, profile_version: "other-profile" });
    if (url.endsWith("?evaluation_version=1")) return Response.json({
      ...view, ...run, history: [run], version: 5, clarification_requested: true,
    });
    return typeof current === "number" ? problem(current) : Response.json(current);
  });
  await until(() => button("請求釐清"));
  button("請求釐清").click();
  await until(() => button("查詢原筆"));
  const key = posts()[0].headers.get("Idempotency-Key");
  assert.deepEqual(JSON.parse(posts()[0].body), { action: "request_clarification" });
  assert.ok(text().includes(key));
  current = 503;
  button("查詢原筆").click();
  await until(() => find('[data-state="failed"]'));
  assert.equal(requests.at(-1).url, path(customer));
  assert.ok(!button("重新評估"));
  current = 403;
  button("重新載入").click();
  await until(() => find('[data-state="denied"]'));
  assert.ok(!text().includes(key) && !text().includes("profile-1"));
  lookup(other);
  await until(() => text().includes("other-profile"));
  assert.ok(!button("請求釐清").disabled && !text().includes(key));
  current = { ...view, history: [run] };
  lookup(customer.toUpperCase());
  await until(() => button("查詢原筆"));
  assert.ok(text().includes(key));
  assert.ok(button("重新評估").disabled && button("請求釐清").disabled);
  button(/^第 1 次/).click();
  await until(() => text().includes("歷史評估"));
  assert.ok(!button("重新評估") && !button("請求釐清") && !button("查詢原筆"));
  button("回目前版本").click();
  await until(() => button("查詢原筆"));
  assert.ok(text().includes(key));
  current = { ...view, version: 5, clarification_requested: true };
  button("查詢原筆").click();
  await until(() => text().includes("已登記釐清"));
  assert.equal(requests.at(-1).url, path(customer));
  assert.ok(!button("查詢原筆") && button("請求釐清").disabled);
  assert.equal(posts().length, 1);
});

test("unreadable success and unrelated version increments cannot prove a new evaluation", async t => {
  let current = view;
  const { button, posts, text } = await mount(t, ({ method }) =>
    method === "POST" ? new Response("{") : Response.json(current));
  await until(() => button("重新評估"));
  button("重新評估").click();
  await until(() => button("查詢原筆"));
  button("查詢原筆").click();
  await until(() => text().includes("profile-1"));
  assert.ok(button("重新評估").disabled);
  current = { ...view, version: 5, clarification_requested: true, profile_version: "same-evaluation" };
  button("查詢原筆").click();
  await until(() => text().includes("same-evaluation"));
  assert.doesNotMatch(text(), /已查到較新的評估/);
  assert.ok(button("查詢原筆") && button("重新評估").disabled);
  assert.equal(posts().length, 1);
});

test("412 retains the rejected version through read failures and requires comparison and a fresh intent", async t => {
  let current = view;
  const { button, find, posts, text, requests } = await mount(t, request => {
    if (request.method === "GET") return current ? Response.json(current) : problem(502);
    if (request.headers.get("If-Match") === '"4"') return problem(412);
    return Response.json({ ...current, version: 9, evaluation_version: 4, stale: false, profile_version: "after-review" });
  });
  await until(() => button("重新評估"));
  button("重新評估").click();
  await until(() => text().includes("request-412"));
  assert.match(text(), /版本衝突.*版本 4/);
  assert.ok(!button("重新評估") && !button("請求釐清"));
  current = null;
  button("重新整理").click();
  await until(() => find('[data-state="failed"]'));
  assert.match(text(), /request-412/);
  current = view;
  button("重新載入").click();
  await until(() => button("重新評估"));
  assert.ok(button("重新評估").disabled && !button("比較差異"));
  current = { ...view, version: 8, evaluation_version: 3, stale: true, reason: "evaluation_stale" };
  button("重新整理").click();
  await until(() => button("比較差異"));
  assert.match(text(), /您看的版本 4.*目前版本 8/);
  assert.ok(button("重新評估").disabled && !button("已核對最新版本"));
  button("比較差異").click();
  await until(() => button("已核對最新版本"));
  assert.match(text(), /request-412.*原評估 2.*評估 3/);
  assert.ok(button("重新評估").disabled);
  button("已核對最新版本").click();
  await until(() => !button("重新評估").disabled);
  assert.equal(posts().length, 1);
  assert.ok(button("請求釐清").disabled);
  button("重新評估").click();
  await until(() => text().includes("after-review"));
  assert.deepEqual(posts().map(r => r.headers.get("If-Match")), ['"4"', '"8"']);
  assert.notEqual(posts()[0].headers.get("Idempotency-Key"), posts()[1].headers.get("Idempotency-Key"));
  assert.ok(requests.filter(r => r.method === "GET").every(r => r.url === path(customer)));
});

test("a 412 on clarification cannot override the latest decision", async t => {
  let current = view;
  const { button, posts, text } = await mount(t, ({ method }) => {
    if (method === "GET") return Response.json(current);
    current = { ...view, version: 5, clarification_requested: true };
    return problem(412);
  });
  await until(() => button("請求釐清"));
  button("請求釐清").click();
  await until(() => text().includes("request-412"));
  button("重新整理").click();
  await until(() => button("比較差異"));
  button("比較差異").click();
  await until(() => button("已核對最新版本"));
  button("已核對最新版本").click();
  await until(() => !button("比較差異"));
  assert.ok(button("請求釐清").disabled);
  assert.equal(posts().length, 1);
});

test("only a current, successful no_match is an empty result; stale, failure and source loss stay distinct", async t => {
  let current = { ...view, state: "no_match", reason: "no_eligible_listing" };
  const { find, button, text, posts } = await mount(t, () => current ? Response.json(current) : problem(503));
  await until(() => text().includes("目前無可提供的合適組合"));
  assert.ok(!button("請求釐清").disabled, "a disputed No Match can be clarified");
  current = null;
  button("重新整理").click();
  await until(() => find('[data-state="failed"]'));
  assert.match(text(), /暫時無法評估.*舊結果已過期/);
  assert.doesNotMatch(text(), /無可提供|無匹配/);
  assert.ok(!button("重新評估"));
  current = { ...view, reason: "source_unavailable" };
  button("重新載入").click();
  await until(() => text().includes("型錄或固定方案來源暫不可用"));
  assert.match(text(), /暫時無法評估/);
  assert.doesNotMatch(text(), /無可提供|無匹配/);
  current = { ...view, stale: true, reason: "evaluation_stale" };
  button("重新整理").click();
  await until(() => text().includes("結果已過期"));
  assert.match(text(), /不可供新申辦/);
  assert.ok(button("請求釐清").disabled && !button("重新評估").disabled);
  assert.equal(posts().length, 0);
});

test("403 clears the matching view and late metrics, and sales cannot access the entry", async t => {
  const metrics = Promise.withResolvers();
  const { window, panel, button, find, text, requests, posts } = await mount(t, ({ method, url }) => {
    if (url.includes("/metrics?")) return metrics.promise;
    if (method === "POST") return problem(403);
    return Response.json({ ...view, cohort: "2026-12/rule-1", history: [run] });
  });
  await until(() => requests.length === 2);
  button("請求釐清").click();
  await until(() => find('[data-state="denied"]'));
  metrics.resolve(Response.json({ match_rate: 1, acceptance_rate: 1 }));
  await delay(20);
  assert.doesNotMatch(text(), /profile-1|歷次評估|結果未知|匹配與訂閱/);
  assert.ok(!button("重新評估") && !button("查詢原筆"));
  const select = window.document.querySelector(".identity select");
  select.value = "sales";
  select.dispatchEvent(new window.Event("change", { bubbles: true }));
  await until(() => !panel());
  assert.equal(posts().length, 1);
  assert.equal(requests.length, 3);
});

test("a late POST cannot replace another customer or an open historical evaluation", async t => {
  const late = Promise.withResolvers();
  const { button, lookup, posts, text, requests } = await mount(t, ({ url, method }) => {
    if (method === "POST") return late.promise;
    if (url === path(other)) return Response.json({ ...view, history: [run], profile_version: "other-profile" });
    if (url.includes("?evaluation_version=1")) return Response.json({
      ...view, ...run, profile_version: "other-history", history: [run],
    });
    return Response.json(view);
  });
  await until(() => button("重新評估"));
  const evaluate = button("重新評估");
  evaluate.click();
  evaluate.click();
  await until(() => text().includes("送出中"));
  lookup(other);
  await until(() => text().includes("other-profile"));
  assert.equal(posts().length, 1);
  assert.ok(!button("重新評估").disabled);
  button(/^第 1 次/).click();
  await until(() => text().includes("other-history"));
  assert.equal(requests.at(-1).url, path(other) + "?evaluation_version=1");
  late.resolve(Response.json({ ...view, version: 7, profile_version: "late-profile" }));
  await delay(20);
  assert.match(text(), /歷史評估.*other-history/);
  assert.doesNotMatch(text(), /late-profile|結果未知/);
  assert.ok(!button("重新評估"));
  button("回目前版本").click();
  await until(() => text().includes("other-profile"));
  lookup();
  await until(() => button("查詢原筆"));
  assert.ok(text().includes(posts()[0].headers.get("Idempotency-Key")));
  assert.equal(posts().length, 1);
});

test("late historical and current GETs cannot replace a later lookup even when transport ignores abort", async t => {
  const history = Promise.withResolvers();
  const pending = Promise.withResolvers();
  const { button, requests, text, lookup } = await mount(t, ({ url }) => {
    if (url.includes("?evaluation_version=")) return history.promise;
    if (url === path(other)) return pending.promise;
    return Response.json({ ...view, history: [run] });
  });
  await until(() => button(/^第 1 次/));
  button(/^第 1 次/).click();
  await until(() => requests.length === 2);
  lookup(other);
  await until(() => requests.length === 3);
  lookup();
  await until(() => text().includes("profile-1"));
  history.resolve(Response.json({ ...view, ...run, profile_version: "late-history" }));
  pending.resolve(problem(403));
  await delay(20);
  assert.match(text(), /profile-1/);
  assert.doesNotMatch(text(), /歷史評估|late-history|無權限/);
  assert.ok(button("重新評估") && !button("重新評估").disabled);
});

test("returning through UI-08 keeps an unresolved attempt for the same sign-in", async t => {
  const { window, panel, button, posts, text, lookup } = await mount(t, ({ method }) =>
    method === "POST" ? problem(500) : Response.json(view));
  await until(() => button("重新評估"));
  button("重新評估").click();
  await until(() => button("查詢原筆"));
  window.location.hash = "/applications";
  await until(() => !panel());
  window.location.hash = "/suitability/assessments/synthetic-id";
  await until(panel);
  lookup();
  await until(() => button("查詢原筆"));
  assert.ok(text().includes(posts()[0].headers.get("Idempotency-Key")));
  assert.ok(button("重新評估").disabled);
  assert.equal(posts().length, 1);
});

test("a reviewable candidate supports clarification and a definite rejection stays separate from unknown", async t => {
  const current = { ...view, state: "eligible", reason: "eligible_listings", candidates: [
    { portfolio_ref: "model-a", listing_version: 2, name: "合成模型甲", market: "TW", risk_level: "low",
      risk_as_of: view.evaluated_at, description_version: "desc-1", description: "合成說明",
      state: "eligible", reason: "meets_versioned_rules", offer: { offer_version: "fixed-v1", service_name: "合成服務",
        term_months: 12, amount: "1500.00", currency: "TWD", billing_interval: "year" } },
    { portfolio_ref: "model-b", listing_version: 1, name: "合成模型乙", market: "TW", risk_level: "low",
      risk_as_of: view.evaluated_at, description_version: "desc-1", description: "合成說明",
      state: "needs_review", reason: "fixed_offer_unavailable", offer: null },
  ] };
  let reject = true;
  const { button, text, posts } = await mount(t, ({ method }) => {
    if (method === "GET") return Response.json(current);
    if (reject) return Response.json({ code: "matching_clarification_unavailable",
      detail: "重新整理匹配結果後再送出釐清。" }, { status: 409 });
    return Response.json({ ...current, version: 5, clarification_requested: true });
  });
  await until(() => text().includes("合成模型乙"));
  assert.match(text(), /符合資格.*合成模型甲.*合成模型乙.*需釐清/);
  button("請求釐清").click();
  await until(() => text().includes("重新整理匹配結果後再送出釐清"));
  assert.ok(!button("查詢原筆"));
  reject = false;
  button("重新整理").click();
  await until(() => !text().includes("matching_clarification_unavailable") && button("請求釐清"));
  button("請求釐清").click();
  await until(() => text().includes("已登記釐清"));
  assert.ok(button("請求釐清").disabled);
  assert.equal(posts().length, 2);
  assert.ok(posts().every(r => r.headers.get("If-Match") === '"4"' && JSON.parse(r.body).action === "request_clarification"));
});
