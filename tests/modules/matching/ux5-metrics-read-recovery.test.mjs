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
  cohort: "2026-12/rule-1", declined: false, handoff_id: null, candidates: [], history: [],
};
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
  return { panel, button, find, lookup, requests, text: () => panel()?.textContent ?? "" };
}

const metricsPath = `/api/v1/portfolio-matching/metrics?cohort=${encodeURIComponent(view.cohort)}`;
const metrics = {
  cohort: view.cohort, as_of: "2026-12-12T02:21:00.123456Z",
  evaluated_members: 4, matched_members: 3, recommended_portfolios: 5, subscribed_portfolios: 2,
  match_rate: 0.75, acceptance_rate: 0.4, no_match_reasons: [{ reason: "risk_outside_profile", members: 1 }],
  due_reassessments: 2, completed_reassessments: 1, overdue_reassessments: 1, reassessment_rate: 0.5,
};

function workspace(t, nextMetrics) {
  return mount(t, request => request.url === metricsPath ? nextMetrics(request) : Response.json(view));
}

function assertReads(ui, ...paths) {
  assert.deepEqual(ui.requests.map(r => [r.method, r.url]), paths.map(url => ["GET", url]));
}

for (const [name, response] of [
  ["object count", () => Response.json({ ...metrics, evaluated_members: { invalid: true } })],
  ["missing count", () => Response.json({ ...metrics, recommended_portfolios: undefined })],
  ["negative count", () => Response.json({ ...metrics, matched_members: -1 })],
  ["fractional count", () => Response.json({ ...metrics, subscribed_portfolios: 1.5 })],
  ["missing rate", () => Response.json({ ...metrics, acceptance_rate: undefined })],
  ["invalid rate", () => Response.json({ ...metrics, match_rate: 1.1 })],
  ["string rate", () => Response.json({ ...metrics, acceptance_rate: "0.4" })],
  ["wrong cohort", () => Response.json({ ...metrics, cohort: "another" })],
  ["invalid timestamp", () => Response.json({ ...metrics, as_of: "2026-02-30T00:00:00Z" })],
  ["extra property", () => Response.json({ ...metrics, extra: true })],
  ["invalid JSON", () => new Response("{")],
  ["503", () => problem(503)],
]) {
  test(`${name} keeps the workspace usable and retry only reads metrics`, async t => {
    let reads = 0;
    const ui = await workspace(t, () => ++reads === 1 ? response() : Response.json(metrics));
    await until(() => !ui.panel() || /暫時無法取得匹配統計|合資格匹配率/.test(ui.text()));
    assert.ok(ui.panel(), "matching workspace disappeared");
    assert.match(ui.text(), /暫時無法取得匹配統計/);
    assert.doesNotMatch(ui.text(), /合資格匹配率|推薦接受率|NaN|undefined/);
    assert.equal(ui.button("查詢").disabled, false);
    assert.equal(ui.button("重新整理").disabled, false);
    if (name === "503") assert.match(ui.text(), /request-503/);
    ui.button("重新載入").click();
    await until(() => ui.text().includes("合資格匹配率 75%（3／4）"));
    assert.match(ui.text(), /推薦接受率 40%（2／5）/);
    assert.doesNotMatch(ui.text(), /暫時無法取得匹配統計/);
    assertReads(ui, path(customer), metricsPath, metricsPath);
  });
}

test("zero denominator and null rates remain distinct from a measured zero", async t => {
  const ui = await workspace(t, () => Response.json({
    ...metrics, matched_members: 0, match_rate: 0,
    recommended_portfolios: 0, subscribed_portfolios: 0, acceptance_rate: null,
  }));
  await until(() => ui.text().includes("合資格匹配率 0%（0／4）"));
  assert.match(ui.text(), /推薦接受率 不可計算（0／0）/);
  assertReads(ui, path(customer), metricsPath);
});

for (const status of [401, 403]) {
  test(`metrics ${status} revokes the entire view on retry`, async t => {
    let reads = 0;
    const ui = await workspace(t, () => problem(++reads === 1 ? 503 : status));
    await until(() => ui.text().includes("暫時無法取得匹配統計"));
    ui.button("重新載入").click();
    await until(() => ui.text().includes("無權限或找不到評估"));
    assert.doesNotMatch(ui.text(), /profile-1|重新整理|合資格匹配率|重新載入/);
    assertReads(ui, path(customer), metricsPath, metricsPath);
  });
}

const other = "00000000-0000-0000-0000-00000000000b";
for (const status of [200, 403]) {
  test(`late ${status} cannot affect a second customer in the same cohort`, async t => {
    const pending = Promise.withResolvers();
    let reads = 0;
    const ui = await workspace(t, () => ++reads === 1 ? pending.promise : Response.json(metrics));
    await until(() => reads === 1);
    ui.lookup(other);
    await until(() => ui.text().includes("合資格匹配率 75%"));
    assert.equal(ui.requests[1].signal.aborted, true);
    pending.resolve(status === 403 ? problem(status) : Response.json({ ...metrics, matched_members: 4, match_rate: 1 }));
    await delay(30);
    assert.match(ui.text(), /合資格匹配率 75%（3／4）/);
    assertReads(ui, path(customer), metricsPath, path(other), metricsPath);
  });
}

test("switching customers clears visible metrics while the next read is pending", async t => {
  const pending = Promise.withResolvers();
  let reads = 0;
  const ui = await workspace(t, () => ++reads === 1 ? Response.json(metrics) : pending.promise);
  await until(() => ui.text().includes("合資格匹配率 75%"));
  ui.lookup(other);
  await until(() => reads === 2);
  assert.doesNotMatch(ui.text(), /合資格匹配率|推薦接受率/);
  pending.resolve(Response.json({ ...metrics, evaluated_members: 0, matched_members: 0, match_rate: null,
    recommended_portfolios: 0, subscribed_portfolios: 0, acceptance_rate: null }));
  await until(() => ui.text().includes("合資格匹配率 不可計算（0／0）"));
  assert.match(ui.text(), /推薦接受率 不可計算（0／0）/);
  assertReads(ui, path(customer), metricsPath, path(other), metricsPath);
});
