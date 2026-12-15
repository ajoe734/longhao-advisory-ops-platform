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
const problem = status => new Response(null, { status, headers: { "X-Correlation-Id": "request-" + status } });

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

// Transfer only the tab's serialized Storage. Each document starts App, React,
// shell identities, authorizedFetch and the matching module from scratch.
function tab(t, respond) {
  let previous;
  const requests = [];
  return async (actor = "a", key = actor) => {
    const entries = previous ? Object.entries(previous.sessionStorage) : [];
    previous?.close();
    const { window } = new JSDOM('<div id="root"></div>', {
      url: "https://example.invalid/admin/?as=" + key + "#/suitability/assessments/synthetic-id",
      runScripts: "outside-only", pretendToBeVisual: true,
    });
    previous = window;
    t.after(() => window.close());
    for (const [name, value] of entries) window.sessionStorage.setItem(name, value);
    const identity = { actor_id: actor, key, actor_type: "human", label: "合成", group: "審查",
      roles: ["suitability_reviewer"], authorization: "synthetic-" + actor };
    window.fetch = async (url, init) => {
      if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M03", status: "loaded" }] });
      if (url === "/internal/platform/dev-identities") return Response.json({ items: [identity] });
      const request = { url, method: init.method ?? "GET", body: init.body, headers: Object.fromEntries(init.headers) };
      requests.push(request);
      return respond(request);
    };
    window.eval(script);
    const panel = () => window.document.querySelector('[aria-labelledby="matching-title"]');
    await until(panel);
    const button = label => [...panel().querySelectorAll("button")].find(b => b.textContent === label);
    const lookup = (id = customer) => {
      const field = panel().querySelector("input");
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, id);
      field.dispatchEvent(new window.Event("input", { bubbles: true }));
      button("查詢").click();
    };
    return { window, button, lookup, text: () => panel().textContent,
      posts: () => requests.filter(r => r.method === "POST"), requests };
  };
}

async function lose(reload, action = "重新評估") {
  const first = await reload();
  first.lookup();
  await until(() => first.button(action));
  first.button(action).click();
  await until(() => first.button("查詢原筆"));
  const original = first.posts()[0];
  assert.equal(original.url, path(customer) + "/evaluations");
  assert.equal(original.headers["if-match"], '"4"');
  assert.deepEqual(JSON.parse(original.body), { action: action === "重新評估" ? "evaluate" : "request_clarification" });
  const saved = JSON.stringify(first.window.sessionStorage);
  assert.doesNotMatch(saved, /synthetic-a|profile-1|profile_incomplete|rule-1|assessment_ref|candidates/);
  return original;
}

test("document reload keeps the original command locked even after another reviewer's newer evaluation", async t => {
  let current = view;
  const receipts = new Set();
  const reload = tab(t, request => {
    if (request.method === "GET") return Response.json(current);
    const key = request.headers["idempotency-key"];
    if (receipts.has(key)) return Response.json(view, { headers: { "Idempotency-Replayed": "true" } });
    receipts.add(key);
    throw new TypeError("lost after commit");
  });
  const original = await lose(reload);
  current = { ...view, version: 7, evaluation_version: 5, stale: true, profile_version: "other-review" };
  const ui = await reload();
  assert.ok(!ui.text().includes(original.headers["idempotency-key"]));
  ui.lookup(customer.toUpperCase());
  await until(() => ui.text().includes("other-review"));
  assert.ok(ui.button("重新評估").disabled, "another review must not unlock a fresh command");
  assert.ok(ui.text().includes(original.headers["idempotency-key"]));
  assert.equal(ui.posts().length, 1);
  ui.button("以原鍵重播").click();
  await until(() => ui.posts().length === 2 && ui.text().includes("other-review") && !ui.button("以原鍵重播"));
  assert.deepEqual(ui.posts()[1], original);
  assert.equal(receipts.size, 1);
  assert.ok(!ui.button("重新評估").disabled);
});
