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
  profile_version: "profile-6", customer_profile: null, assessment_ref: "00000000-0000-0000-0000-00000000001a",
  clarification_requested: false, declined: false, handoff_id: null, cohort: null, candidates: [], history: [run],
};

// The drawer also reads its own clarification record. These cases cover the evaluation,
// so answer with an empty record of the same version and leave that read out of the request list.
const emptyRecord = (url, version) => Response.json({ customer_id: url.split("/")[4], version, evaluation_version: null,
  stale: false, profile_updated_at: null, profile_valid_until: null, progress: null, website_corrections: null,
  judgements: [], allowed_actions: [] });

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function checkHistory(t, selected, expected, expectedLabels = [expected]) {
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
    if (url.includes("/clarification")) return emptyRecord(url, stale.version);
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
  await until(() => !dialog().querySelector('[data-state="loading"]'));
  assert.match(dialog().textContent, /歷史評估 · 唯讀.*當時結果不可供新申辦/);
  assert.deepEqual([...dialog().querySelectorAll("button")].map(node => node.textContent), ["關閉"]);
  assert.deepEqual(requests, [["GET", path], ["GET", path + "?evaluation_version=4"]]);
  const labels = [...panel().querySelectorAll("li button:disabled")].map(node => node.textContent.split(" · ")[1]);
  assert.deepEqual({ labels, drawer: dialog().querySelector("dl + h3 + p").textContent },
    { labels: expectedLabels, drawer: expected });
}

test("stale no_match keeps its original verdict for UTC and +08:00", async t => {
  await checkHistory(t, { ...stale, history: [{ ...run, evaluated_at: taipei }] }, "無匹配");
});

for (const [name, detail, summary] of [
  ["unchanged UTC", utc, utc],
  ["swapped offset and UTC", taipei, utc],
  ["previous day with a negative offset", utc, "2026-12-11T21:20:00-05:00"],
  ["non-hour offset across leap day", "2024-03-01T05:15:00+05:30", "2024-02-29T23:45:00Z"],
  ["zero fractional seconds", utc, "2026-12-12T02:20:00.000000Z"],
  ["equivalent fractional widths", "2026-12-12T02:20:00.1234Z", "2026-12-12T10:20:00.123400+08:00"],
  ["full microseconds", "2026-12-12T02:20:00.123456Z", "2026-12-12T10:20:00.123456+08:00"],
]) {
  test(`history recognizes the same instant with ${name}`, async t => {
    await checkHistory(t, { ...stale, evaluated_at: detail, history: [{ ...run, evaluated_at: summary }] }, "無匹配");
  });
}

for (const [name, detail, summary = detail] of [
  ["a different second", utc, "2026-12-12T10:20:01+08:00"],
  ["the same wall clock in a different zone", utc, "2026-12-12T02:20:00+08:00"],
  ["one microsecond within the same millisecond", "2026-12-12T02:20:00.123456Z", "2026-12-12T10:20:00.123457+08:00"],
  ["one microsecond after a whole second", "2026-12-12T02:20:00.000001Z", utc],
  ["null detail time", null, utc],
  ["empty summary time", utc, ""],
  ["two empty times", ""],
  ["identical malformed times", "invalid"],
  ["missing zone", "2026-12-12T02:20:00"],
  ["impossible calendar date", "2026-02-29T02:20:00Z"],
  ["24-hour rollover", "2026-12-12T24:00:00Z"],
  ["invalid zone", "2026-12-12T02:20:00+08:60"],
  ["excess precision", "2026-12-12T02:20:00.1234567Z"],
]) {
  test(`history rejects ${name}`, async t => {
    await checkHistory(t, { ...stale, evaluated_at: detail, history: [{ ...run, evaluated_at: summary }] }, "依據不足");
  });
}

test("two rows for the same version cannot establish the original decision", async t => {
  await checkHistory(t, { ...stale, history: [run, { ...run, evaluated_at: taipei }] },
    "依據不足", ["依據不足", "依據不足"]);
});

test("another evaluation version cannot supply missing evidence", async t => {
  await checkHistory(t, { ...stale, history: [{ ...run, evaluation_version: 3 }] }, "依據不足", []);
});

test("the same instant under a different rule cannot supply evidence", async t => {
  await checkHistory(t, { ...stale, history: [{ ...run, rule_version: "rule-9" }] }, "依據不足");
});

const eligible = {
  portfolio_ref: "synthetic-a", listing_version: 17, min_horizon_months: null, liquidity_needs: null, name: "合成模型", market: "TW", risk_level: "low",
  risk_as_of: "2026-12-11T02:20:00Z", description_version: "desc-9", description: "合成說明",
  state: "eligible", reason: "meets_versioned_rules",
  offer: { offer_version: "fixed-15", service_name: "合成方案", term_months: 12,
    amount: "100.00", currency: "TWD", billing_interval: "year" },
};

for (const [name, candidate, expected] of [
  ["complete", eligible, "符合資格"],
  ["missing portfolio reference", { ...eligible, portfolio_ref: "" }, "依據不足"],
]) {
  test(`equivalent instants still require candidate evidence for eligibility (${name})`, async t => {
    await checkHistory(t, { ...stale, candidates: [candidate],
      history: [{ ...run, evaluated_at: taipei, state: "eligible" }] }, expected);
  });
}
