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
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M03", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor] });
    const request = { url, method: init.method ?? "GET", headers: init.headers, body: init.body, signal: init.signal };
    requests.push(request);
    return respond(request);
  };
  window.eval(script);
  const panel = () => window.document.querySelector('[aria-labelledby="matching-title"]');
  await until(panel);
  const find = selector => panel().querySelector(selector);
  const button = label => [...panel().querySelectorAll("button")].find(node => node.textContent === label);
  const lookup = (id = customer) => {
    const field = find("input");
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, id);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
    button("查詢").click();
  };
  lookup();
  return { panel, button, find, lookup, requests };
}

test("lost evaluation response after commit: repeated lookup and retry cannot create a second command", async t => {
  let current = { ...view, stale: true, reason: "evaluation_stale" };
  const committed = new Set();
  const { button, find, lookup, requests } = await mount(t, request => {
    if (request.method === "GET") return Response.json(current);
    committed.add(request.headers.get("Idempotency-Key"));
    current = { ...view, version: 5, evaluation_version: 3, profile_version: "profile-2" };
    throw new TypeError("response lost after commit");
  });
  await until(() => button("重新評估"));
  button("重新評估").click();
  await until(() => find('[data-state="unknown"]') || find(".action-error"));
  lookup();
  await until(() => find("p") && !button("重新整理")?.disabled && requests.length >= 3);
  button("重新評估")?.click();
  await delay(20);
  assert.equal(committed.size, 1, "a new key would record another evaluation command");
  assert.deepEqual(requests.map(r => [r.method, r.url]), [
    ["GET", path(customer)], ["POST", path(customer) + "/evaluations"], ["GET", path(customer)],
  ]);
  assert.equal(requests[1].headers.get("If-Match"), '"4"');
  assert.equal(requests[1].headers.get("Authorization"), "synthetic-reviewer");
  assert.deepEqual(JSON.parse(requests[1].body), { action: "evaluate" });
});
