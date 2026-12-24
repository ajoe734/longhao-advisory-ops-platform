import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

// Exercise the real App, identity selection, UI-08 route and command handling.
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
const candidate = {
  portfolio_ref: "synthetic-a", listing_version: 17, min_horizon_months: null, liquidity_needs: null, name: "合成模型甲", market: "TW", risk_level: "high",
  risk_as_of: "2026-11-29T04:32:00Z", description_version: "desc-9", description: "合成說明",
  state: "needs_review", reason: "risk_snapshot_unavailable", offer: null,
};
const view = {
  version: 11, evaluation_version: 4, evaluated_at: "2026-12-12T02:20:00Z",
  state: "needs_review", reason: "clarification_required", stale: false, clarification_requested: false,
  rule_version: "rule-8", profile_version: "profile-6", customer_profile: null, assessment_ref: "00000000-0000-0000-0000-00000000001a",
  cohort: null, declined: false, handoff_id: null, history: [],
  candidates: [candidate, { ...candidate, portfolio_ref: "synthetic-b", listing_version: 23, name: "合成模型乙",
    risk_as_of: "2026-12-10T03:18:00Z", state: "excluded", reason: "market_restricted" }],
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

const button = (root, label) => [...root.querySelectorAll("button")].find(node =>
  typeof label === "string" ? node.textContent === label : label.test(node.textContent));

async function mount(t, respond = () => Response.json(view)) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=reviewer#/suitability/assessments/synthetic-id",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const { document } = window;
  // JSDOM has no dialog top layer. Supply only the missing open/close primitives.
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () {
    this.open = false;
    this.dispatchEvent(new window.Event("close"));
  };
  const actor = { key: "reviewer", roles: ["suitability_reviewer"], label: "合成人員", actor_type: "human",
    actor_id: "reviewer", group: "合成", authorization: "synthetic-reviewer" };
  const requests = [];
  let version = null;
  window.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M03", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [
      actor, { ...actor, key: "second", actor_id: "second", authorization: "synthetic-second" },
      { ...actor, key: "sales", actor_id: "sales", roles: ["sales"] },
    ] });
    if (url.includes("/clarification")) return emptyRecord(url, version);
    const request = { url, method: init.method ?? "GET", headers: init.headers, body: init.body, signal: init.signal };
    requests.push(request);
    const response = await respond(request);
    if (response.ok) version = (await response.clone().json().catch(() => null))?.version ?? version;
    return response;
  };
  window.eval(script);
  const panel = () => document.querySelector('[aria-labelledby="matching-title"]');
  await until(panel);
  const lookup = (id = customer) => {
    const input = panel().querySelector("input");
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, id);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
    button(panel(), "查詢").click();
  };
  const dialog = () => document.querySelector("dialog[open]");
  const open = async () => {
    const trigger = button(panel(), /^檢視(需釐清事項|評估依據)$/);
    assert.ok(trigger, "UI-08 must expose the clarification drawer on the authorized matching result");
    trigger.focus();
    trigger.click();
    await until(dialog);
    await until(() => !dialog().querySelector('[data-state="loading"]'));
    return dialog();
  };
  lookup();
  await until(() => button(panel(), "重新整理"));
  return { window, document, requests, panel, lookup, dialog, open };
}
async function dismiss(ui) {
  button(ui.dialog(), "關閉").click();
  await until(() => !ui.document.querySelector("dialog"));
}

const eligible = { ...candidate, market: "US", risk_level: "moderate", portfolio_ref: "synthetic-c",
  name: "合成模型丙", listing_version: 31, description_version: "desc-10", risk_as_of: "2026-12-11T16:03:00Z",
  state: "eligible", reason: "meets_versioned_rules", offer: { offer_version: "fixed-15", service_name: "合成方案",
    term_months: 12, amount: "100.00", currency: "TWD", billing_interval: "year" } };
const current = { ...view, state: "eligible", reason: "eligible_listings",
  candidates: [eligible, candidate, { ...view.candidates[1], market: "JP", risk_level: "very_high" }] };
const rows = root => [...root.querySelectorAll("tbody tr")].map(row => row.textContent);

test("UI-08 pairs each eligible, review and excluded reason with its own market, risk, time and versions", async t => {
  const ui = await mount(t, () => Response.json(current));
  const drawer = await ui.open();
  const evidence = rows(drawer);
  assert.equal(evidence.length, 3);
  assert.match(evidence[0], /synthetic-c.*上架版 31.*說明版 desc-10.*方案版 fixed-15.*US／中.*2026\/12\/12.*00:03:00.*臺北時間.*符合資格.*符合該次評估規則/);
  assert.match(evidence[1], /synthetic-a.*上架版 17.*說明版 desc-9.*TW／高.*12:32:00.*需釐清.*風險資料不足或已到期/);
  assert.match(evidence[2], /synthetic-b.*上架版 23.*JP／很高.*11:18:00.*已排除.*市場受限制/);
  assert.deepEqual(rows(ui.panel()).map((text, i) => text.includes(["US／中", "TW／高", "JP／很高"][i])), [true, true, true]);
  await dismiss(ui);
  assert.deepEqual(ui.requests.map(r => [r.method, r.url]), [["GET", path(customer)]]);
});

test("history uses only the selected snapshot even for the same portfolio", async t => {
  const run = { evaluation_version: 1, rule_version: "old-rule", evaluated_at: "2026-10-01T01:00:00Z", state: "no_match" };
  const old = { ...view, ...run, profile_version: "old-profile", reason: "no_eligible_listing",
    candidates: [{ ...candidate, market: "HK", risk_level: "low", risk_as_of: "2026-09-30T05:43:00Z",
      listing_version: 2, description_version: "old-desc", state: "excluded", reason: "risk_outside_profile" }] };
  const ui = await mount(t, ({ url }) => Response.json({ ...(url === path(customer) ? current : old), history: [run] }));
  assert.match((await ui.open()).textContent, /TW／高/);
  await dismiss(ui);
  button(ui.panel(), /^第 1 次/).click();
  await until(() => ui.panel().textContent.includes("歷史評估"));
  const drawer = await ui.open();
  assert.match(drawer.textContent, /歷史評估.*old-profile.*old-rule.*synthetic-a.*上架版 2 .*old-desc.*HK／低.*2026\/9\/30.*13:43:00.*已排除.*超出有效風險範圍/);
  assert.doesNotMatch(drawer.textContent, /目前匹配資料版本|profile-6|rule-8|TW／高|desc-9|fixed-15|2026\/11/);
  await dismiss(ui);
  assert.deepEqual(ui.requests.map(r => r.url), [path(customer), path(customer) + "?evaluation_version=1"]);
});

test("unknown codes and incomplete evidence cannot substantiate an eligible result", async t => {
  const candidates = [{risk_level: "future"}, {risk_level: "constructor"}, {risk_level: ""}, {market: " "},
    {risk_as_of: "invalid"}, {description_version: ""}, {reason: ""}, {offer: null}]
    .map((fields, i) => ({ ...eligible, ...fields, portfolio_ref: "missing-" + i }));
  const ui = await mount(t, () => Response.json({ ...current, candidates, history: [{ evaluation_version: 4, state: "eligible", evaluated_at: view.evaluated_at, rule_version: view.rule_version }] }));
  const drawer = await ui.open();
  for (const root of [ui.panel(), drawer]) {
    assert.doesNotMatch(root.textContent, /符合資格|符合該次評估規則|已核定/);
    const evidence = rows(root);
    assert.equal(evidence.length, candidates.length);
    assert.match(evidence[0], /未知（future）/);
    assert.match(evidence[1], /未知（constructor）/);
    for (const text of evidence) assert.match(text, /依據不足/);
  }
  assert.match(rows(drawer)[4], /尚未取得/);
});

test("switching customers replaces risk facts without another fetch on open or close", async t => {
  const ui = await mount(t, ({ url }) => Response.json(url === path(customer) ? current :
    { ...view, candidates: [{ ...candidate, market: "KR", risk_level: "low", risk_as_of: "2026-12-01T01:05:00Z" }] }));
  assert.match((await ui.open()).textContent, /TW／高/);
  await dismiss(ui);
  ui.lookup(other);
  await until(() => ui.panel().textContent.includes("KR／低"));
  const drawer = await ui.open();
  assert.match(drawer.textContent, new RegExp(other + ".*synthetic-a.*KR／低.*09:05:00"));
  assert.doesNotMatch(drawer.textContent, /TW／高|US／中|JP／很高|12:32:00|fixed-15/);
  await dismiss(ui);
  assert.deepEqual(ui.requests.map(r => [r.method, r.url]), [["GET", path(customer)], ["GET", path(other)]]);
});

const firstRun = { evaluation_version: 1, state: "eligible", evaluated_at: "2026-10-01T01:00:00Z", rule_version: "rule-1" };
const staleCurrent = { ...current, stale: true, state: "needs_review", reason: "evaluation_stale" };

for (const [scenario, fields, expected] of [
  ["blank market", { market: " " }, "依據不足"],
  ["unknown risk", { risk_level: "future" }, "依據不足"],
  ["complete evidence", {}, "符合資格"],
]) {
  for (const historical of [false, true]) {
    test(`stale sources preserve the loaded ${historical ? "historical" : "current"} run label with ${scenario}`, async t => {
      const snapshot = { ...current, ...firstRun, stale: true, history: [firstRun], candidates: [{ ...eligible, ...fields }] };
      const ui = await mount(t, ({ url }) => Response.json(historical
        ? url === path(customer) ? { ...staleCurrent, history: [firstRun] } : snapshot
        : { ...snapshot, state: "needs_review", reason: "evaluation_stale" }));
      const reads = [path(customer)];
      if (historical) {
        button(ui.panel(), /^第 1 次/).click();
        await until(() => ui.panel().textContent.includes("歷史評估"));
        reads.push(path(customer) + "?evaluation_version=1");
      }
      const drawer = await ui.open();
      assert.match(drawer.textContent, historical ? /歷史評估 · 唯讀/ : /結果已過期 · 唯讀/);
      assert.equal(drawer.querySelector("dl + h3 + p").textContent, historical
        ? expected === "符合資格" ? "符合資格 · 已有符合資格的既有模型組合" : expected
        : "需釐清 · 來源已更新，請重新評估");
      assert.equal(drawer.querySelectorAll("button").length, 1);
      for (const root of [ui.panel(), drawer]) assert.ok(rows(root)[0].includes(expected));
      await dismiss(ui);
      assert.deepEqual(ui.requests.map(r => [r.method, r.url]), reads.map(url => ["GET", url]));
      assert.ok(button(ui.panel(), /^第 1 次/).textContent.includes(` · ${expected} · `));
    });
  }
}

for (const [scenario, fields] of [
  ["empty reference", { portfolio_ref: "" }],
  ["whitespace reference", { portfolio_ref: "  " }],
  ["empty reference and name", { portfolio_ref: "", name: "" }],
]) {
  test(`${scenario} cannot support eligibility in the page, drawer or run label`, async t => {
    const ui = await mount(t, () => Response.json({ ...current, ...firstRun, history: [firstRun],
      candidates: [{ ...eligible, ...fields }] }));
    const drawer = await ui.open();
    for (const root of [ui.panel(), drawer]) {
      assert.doesNotMatch(root.textContent, /符合資格|符合該次評估規則|已核定/);
      assert.match(rows(root)[0], /依據不足/);
    }
    assert.equal(ui.panel().querySelector("h4[aria-live]").textContent, "依據不足");
    assert.equal(drawer.querySelector("dl + h3 + p").textContent, "依據不足");
    assert.equal(drawer.querySelector("tbody th div").textContent, "尚未取得");
    assert.match(button(ui.panel(), /^第 1 次/).textContent, /依據不足/);
  });
}

test("only the identified eligible model supports a mixed result", async t => {
  const ui = await mount(t, () => Response.json({ ...current, ...firstRun, history: [firstRun],
    candidates: [{ ...eligible, portfolio_ref: " ", name: "無引用模型" }, eligible] }));
  const drawer = await ui.open();
  for (const root of [ui.panel(), drawer]) {
    assert.match(rows(root)[0], /無引用模型.*依據不足/);
    assert.match(rows(root)[1], /合成模型丙.*符合資格/);
  }
  assert.equal(ui.panel().querySelector("h4[aria-live]").textContent, "符合資格");
  assert.match(drawer.querySelector("dl + h3 + p").textContent, /^符合資格/);
  assert.match(button(ui.panel(), /^第 1 次/).textContent, /符合資格/);
});

const run4 = { evaluation_version: 4, evaluated_at: current.evaluated_at, rule_version: current.rule_version, state: "eligible" };
const history = [run4, firstRun];
const snapshot = (run, fields = {}) => ({ ...current, ...run, history, candidates: [{ ...eligible, ...fields }] });
const runLabel = (ui, version) => button(ui.panel(), new RegExp(`^第 ${version} 次`)).textContent.split(" · ")[1];

async function switchRun(ui, historical) {
  button(ui.panel(), historical ? /^第 1 次/ : "回目前版本").click();
  await until(() => button(ui.panel(), historical ? /^第 1 次/ : "回目前版本")?.disabled);
}

for (const [scenario, missing, fields] of [
  ["historical blank market", 1, { market: " " }],
  ["current empty portfolio reference", 4, { portfolio_ref: "" }],
]) {
  test(`switching runs preserves the evidence verdict for ${scenario}`, async t => {
    const ui = await mount(t, ({ url }) => {
      const run = url === path(customer) ? run4 : firstRun;
      return Response.json(snapshot(run, run.evaluation_version === missing ? fields : {}));
    });
    const reads = [path(customer)];
    const visit = async historical => {
      await switchRun(ui, historical);
      reads.push(path(customer) + (historical ? "?evaluation_version=1" : ""));
    };
    if (missing === 1) await visit(true);
    const labels = [runLabel(ui, missing)];
    await visit(missing === 4);
    labels.push(runLabel(ui, missing));
    await visit(missing === 1);
    labels.push(runLabel(ui, missing));
    assert.deepEqual(labels, ["依據不足", "依據不足", "依據不足"]);
    assert.equal(runLabel(ui, missing === 1 ? 4 : 1), "符合資格");
    assert.deepEqual(ui.requests.map(r => [r.method, r.url]), reads.map(url => ["GET", url]));
  });
}

test("summary-only eligibility stays neutral across customer and reviewer changes", async t => {
  const ui = await mount(t, ({ url }) => Response.json(snapshot(url.includes("?") ? firstRun : run4)));
  const checkSummary = () => {
    assert.equal(runLabel(ui, 1), "待查看依據");
    assert.equal(runLabel(ui, 4), "符合資格");
  };
  checkSummary();
  await switchRun(ui, true);
  assert.equal(runLabel(ui, 1), "符合資格");
  ui.lookup(other);
  await until(() => button(ui.panel(), "回目前版本")?.disabled);
  checkSummary();
  await switchRun(ui, true);
  const previous = ui.panel();
  const select = ui.document.querySelector(".identity select");
  select.value = "second";
  select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
  await until(() => ui.panel() && ui.panel() !== previous);
  ui.lookup(other);
  await until(() => button(ui.panel(), "回目前版本")?.disabled);
  checkSummary();
});

test("changed history metadata invalidates a prior positive label and keeps non-eligible states", async t => {
  const ui = await mount(t, ({ url }) => Response.json(url === path(customer) ? snapshot(run4) : {
    ...snapshot(firstRun), history: [
      { ...run4, rule_version: "replaced-rule" },
      { ...run4, evaluation_version: 3, state: "needs_review" },
      { ...run4, evaluation_version: 2, state: "no_match" },
      firstRun,
    ],
  }));
  assert.equal(runLabel(ui, 4), "符合資格");
  await switchRun(ui, true);
  assert.deepEqual([4, 3, 2, 1].map(version => runLabel(ui, version)),
    ["待查看依據", "需釐清", "無匹配", "符合資格"]);
});

const noMatch = { ...run4, state: "no_match" };
for (const [scenario, run, fields, summaries, expected] of [
  ["complete evidence", run4, {}, [run4], "符合資格"],
  ["empty portfolio reference", run4, { portfolio_ref: "" }, [run4], "依據不足"],
  ["excluded model", noMatch, { state: "excluded", reason: "risk_outside_profile", offer: null }, [noMatch], "無匹配"],
  ["missing summary", run4, {}, [firstRun], "依據不足"],
  ["mismatched summary", run4, {}, [{ ...run4, rule_version: "other" }], "依據不足"],
]) {
  test(`explicit latest history keeps its original verdict after sources change with ${scenario}`, async t => {
    const original = { ...snapshot(run, fields), history: [run],
      reason: run === noMatch ? "no_eligible_listing" : "eligible_listings" };
    const ui = await mount(t, ({ url }) => Response.json(url === path(customer) ? original : {
      ...original, stale: true, state: "needs_review", reason: "evaluation_stale", history: summaries,
    }));
    button(ui.panel(), /^第 4 次/).click();
    await until(() => ui.panel().textContent.includes("歷史評估"));
    if (summaries[0] !== firstRun) assert.equal(runLabel(ui, 4), expected);
    const drawer = await ui.open();
    assert.match(drawer.textContent, /歷史評估 · 唯讀.*當時結果不可供新申辦/);
    assert.equal(drawer.querySelectorAll("button").length, 1);
    assert.equal(drawer.querySelector("dl + h3 + p").textContent, expected);
    assert.doesNotMatch(drawer.textContent, /來源已更新/);
    if (run === noMatch) assert.match(rows(drawer)[0], /已排除 · 超出有效風險範圍/);
    await dismiss(ui);
    assert.deepEqual(ui.requests.map(r => [r.method, r.url]), [
      ["GET", path(customer)], ["GET", path(customer) + "?evaluation_version=4"],
    ]);
  });
}
