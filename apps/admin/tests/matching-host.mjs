// S03.1 / S03.2 mount the built App in the actual zh-Hant document.
// jsdom exercises the desktop controls and copy. Pixel layout needs a browser.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";
import { build } from "vite";

const admin = new URL("../", import.meta.url);
const html = readFileSync(new URL("index.html", admin), "utf8");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

export function matchingWindow(t, url) {
  const { window } = new JSDOM(html, { url, runScripts: "outside-only", pretendToBeVisual: true });
  t.after(() => window.close());
  Object.assign(window, { innerWidth: 1440, innerHeight: 900 });
  return window;
}

const customer = "00000000-0000-0000-0000-00000000000a";
const other = "00000000-0000-0000-0000-00000000000b";
const path = id => `/api/v1/customers/${id}/portfolio-matching`;
const candidate = {
  portfolio_ref: "synthetic-a", listing_version: 17, name: "合成模型甲", market: "TW", risk_level: "high",
  risk_as_of: "2026-11-29T04:32:00Z", description_version: "desc-9", description: "合成說明",
  state: "needs_review", reason: "risk_snapshot_unavailable", offer: null,
};
const view = {
  version: 11, evaluation_version: 4, evaluated_at: "2026-12-12T02:20:00Z",
  state: "needs_review", reason: "clarification_required", stale: false, clarification_requested: false,
  rule_version: "rule-8", profile_version: "profile-6", assessment_ref: "00000000-0000-0000-0000-00000000001a",
  cohort: null, declined: false, handoff_id: null, history: [],
  candidates: [candidate, { ...candidate, portfolio_ref: "synthetic-b", listing_version: 23, name: "合成模型乙",
    risk_as_of: "2026-12-10T03:18:00Z", state: "excluded", reason: "market_restricted" }],
};


const contract = "00000000-0000-0000-0000-0000000000c1";
const noMatch = { ...view, state: "no_match", reason: "no_eligible_listing",
  candidates: view.candidates.map(row => ({ ...row, state: "excluded", reason: "market_restricted" })) };
const record = {
  customer_id: customer, version: 11, evaluation_version: 4, stale: false,
  profile_updated_at: "2026-12-10T02:20:00Z", profile_valid_until: "2027-06-10T02:20:00Z",
  customer_profile: null, requirements: ["synthetic-a", "synthetic-b"].map(portfolio_ref =>
    ({ portfolio_ref, min_horizon_months: null, liquidity_needs: null })),
  progress: "clarifiable", website_corrections: [], judgements: [],
  allowed_actions: ["confirm_no_match", "explain", "propose_rule_review", "propose_service_handling",
    "report_source_failure", "request_correction"],
};
const saved = { evaluation_version: 4, action: "explain", reason: "合成說明內容", actor_id: customer,
  recorded_at: "2026-12-12T03:00:00Z", contract_id: null, handling: null };
const receipt = (body, replayed = "false") => Response.json(body, { headers: { "Idempotency-Replayed": replayed } });

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

const button = (root, label) => [...root.querySelectorAll("button")].find(node =>
  typeof label === "string" ? node.textContent === label : label.test(node.textContent));

export function startMatching(t, respond, { as = "reviewer", hash = "/suitability/assessments/synthetic-id" } = {}) {
  const window = matchingWindow(t, `https://example.invalid/admin/?as=${as}#${hash}`);
  const { document } = window;
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () {
    this.open = false;
    this.dispatchEvent(new window.Event("close"));
  };
  const actor = { key: "reviewer", roles: ["suitability_reviewer"], label: "合成人員", actor_type: "human",
    actor_id: "reviewer", group: "合成", authorization: "synthetic-reviewer" };
  const requests = [];
  window.fetch = async (url, init) => {
    if (url === "/health/ready") {
      return Response.json({ modules: ["M01", "M02", "M03"].map(module_id => ({ module_id, status: "loaded" })) });
    }
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [
      actor, { ...actor, key: "sales", actor_id: "sales", roles: ["sales"] },
    ] });
    const request = { url, method: init.method ?? "GET", headers: init.headers, body: init.body };
    requests.push(request);
    return respond(request);
  };
  window.eval(script);
  const fill = (field, value) => {
    const kind = { SELECT: "HTMLSelectElement", TEXTAREA: "HTMLTextAreaElement", INPUT: "HTMLInputElement" }[field.tagName];
    Object.getOwnPropertyDescriptor(window[kind].prototype, "value").set.call(field, value);
    field.dispatchEvent(new window.Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  };
  const panel = () => document.querySelector('[aria-labelledby="matching-title"]');
  const dialog = () => document.querySelector("dialog[open]");
  const ui = { window, document, requests, panel, dialog, fill, posts: () => requests.filter(row => row.method === "POST") };
  ui.open = async () => {
    button(panel(), /^檢視(需釐清事項|評估依據)$/).click();
    await until(() => dialog() && !dialog().querySelector('[data-state="loading"]'));
    return dialog();
  };
  ui.judge = async (action, reason) => {
    const drawer = await ui.open();
    fill(drawer.querySelector("select"), action);
    fill(drawer.querySelector("textarea"), reason);
    await until(() => !drawer.querySelector('button[type="submit"]').disabled);
    return drawer.querySelector('button[type="submit"]');
  };
  return ui;
}

async function mount(t, respond, options) {
  const ui = startMatching(t, respond, options);
  const { panel, fill } = ui;
  if ((options?.as ?? "reviewer") !== "reviewer") return ui;
  await until(panel);
  fill(panel().querySelector("input"), customer);
  button(panel(), "查詢").click();
  // A refused record may already have replaced the result.
  await until(() => button(panel(), "重新整理") || panel().querySelector('[data-state="denied"]'));
  return ui;
}

export { button, candidate, contract, customer, mount, noMatch, other, path, receipt, record, saved, script, until, view };
