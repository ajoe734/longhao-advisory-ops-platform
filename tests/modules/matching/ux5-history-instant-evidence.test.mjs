import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

// Bundle the real UI-08 route. Only HTTP and jsdom's missing modal primitives are synthetic.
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
const path = `/api/v1/customers/${customer}/portfolio-matching`;
const utc = "2026-12-12T02:20:00Z";
const taipei = "2026-12-12T10:20:00+08:00";
const run = { evaluation_version: 4, evaluated_at: utc, rule_version: "rule-8", state: "no_match" };
const stale = {
  ...run, version: 11, state: "needs_review", reason: "evaluation_stale", stale: true,
  profile_version: "profile-6", assessment_ref: "00000000-0000-0000-0000-00000000001a",
  clarification_requested: false, declined: false, handoff_id: null, cohort: null, candidates: [], history: [run],
};

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function checkHistory(t, selected, expected) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=reviewer#/suitability/assessments/synthetic-id",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const { document } = window;
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  const actor = { key: "reviewer", roles: ["suitability_reviewer"], label: "合成人員", actor_type: "human",
    actor_id: "reviewer", group: "合成", authorization: "synthetic-reviewer" };
  const requests = [];
  window.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M03", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor] });
    requests.push([init.method ?? "GET", url]);
    return Response.json(url === path ? stale : selected);
  };
  window.eval(script);
  const panel = () => document.querySelector('[aria-labelledby="matching-title"]');
  await until(panel);
  const button = label => [...panel().querySelectorAll("button")].find(node => label.test(node.textContent));
  const input = panel().querySelector("input");
  Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, customer);
  input.dispatchEvent(new window.Event("input", { bubbles: true }));
  button(/^查詢$/).click();
  await until(() => button(/^第 4 次/));
  button(/^第 4 次/).click();
  await until(() => panel().textContent.includes("歷史評估 · 唯讀"));
  button(/^檢視評估依據$/).click();
  const dialog = () => document.querySelector("dialog[open]");
  await until(dialog);
  assert.match(dialog().textContent, /歷史評估 · 唯讀.*當時結果不可供新申辦/);
  assert.deepEqual([...dialog().querySelectorAll("button")].map(node => node.textContent), ["關閉"]);
  assert.deepEqual(requests, [["GET", path], ["GET", path + "?evaluation_version=4"]]);
  const labels = [...panel().querySelectorAll("li button:disabled")].map(node => node.textContent.split(" · ")[1]);
  assert.deepEqual({ labels, drawer: dialog().querySelector("dl + h3 + p").textContent },
    { labels: selected.history.filter(row => row.evaluation_version === 4).map(() => expected), drawer: expected });
}

test("stale no_match keeps its original verdict for UTC and +08:00", async t => {
  await checkHistory(t, { ...stale, history: [{ ...run, evaluated_at: taipei }] }, "無匹配");
});
