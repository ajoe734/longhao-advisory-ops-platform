import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const app = bundle.output.find(item => item.type === "chunk").code;

const at = "2026-12-12T02:20:00Z";
const list = "/api/v1/catalog/portfolios";
const kinds = ["legal_entity", "pool", "agent", "portfolio", "risk_snapshot", "performance_snapshot"];
const refs = Object.fromEntries(kinds.map(kind => [kind, { system: "pantheon", kind, external_id: "demo-" + kind }]));
const base = {
  id: "00000000-0000-0000-0000-000000000001", tenant_id: "00000000-0000-0000-0000-000000000010",
  version: 4, created_at: at, updated_at: at, snapshot_version: 1, portfolio_ref: "model-a",
  portfolio_name: "合成模型甲", strategy_category: "平衡", market: "TW", agent_ref: "agent-a",
  pool_ref: "pool-a", pool_legal_entity_name: "合成法人", source_occurred_at: at,
  risk_level: "moderate", risk_as_of: at, performance_as_of: at, performance_verified: true,
  performance_period_start: "2026-12-01T00:00:00Z", performance_period_end: at, performance_return_bps: 375,
  description_version: "copy-1", risk_disclosure_version: "risk-1", published_listing_version: 1,
  source_snapshot_sha256: "a".repeat(64), client_description: "原始說明", reviews: [],
  source_refs: refs, integrity_codes: [], listing_state: "approved", allowed_actions: [],
};
const revision = {
  ...base, id: "00000000-0000-0000-0000-000000000002", snapshot_version: 2, version: 1,
  description_version: "copy-2", client_description: "更正後的說明", source_snapshot_sha256: "b".repeat(64),
  listing_state: "pending_product", source_refs: { ...refs, portfolio: { ...refs.portfolio, version: "rev-2" } },
};
const page = (...items) => Response.json({ items, next_cursor: null, as_of: at });
const problem = status => Response.json({
  status, detail: "讀取中斷", code: "read_error", correlation_id: "query-" + status, retryable: status === 503,
}, { status });

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

// Mount the production route, including identity selection, authorizedFetch, useViewState and CatalogWorkbench.
async function mount(t, respond) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=first#/catalog", runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const identities = ["first", "second"].map(key => ({
    key, actor_type: "human", actor_id: key, roles: ["product_operator"], group: "合成",
    label: key, authorization: "synthetic-" + key,
  }));
  const calls = [];
  window.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M05", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    calls.push([init.method ?? "GET", url, init.headers.get("Authorization")]);
    return respond(calls.length);
  };
  const find = selector => window.document.querySelector(selector);
  const screen = () => find(".screen").textContent;
  const comparison = () => find('[aria-label="來源版本比較"]');
  const result = () => comparison()?.querySelector("table");
  const action = label => [...find(".screen").querySelectorAll("button,a")].find(el => el.textContent === label);
  const select = (selector, value) => {
    const control = find(selector);
    assert.ok(control, "missing " + selector);
    control.value = value;
    assert.equal(control.value, value);
    control.dispatchEvent(new window.Event("change", { bubbles: true }));
  };
  const pick = (side, row) => select(`select[name="${side}"]`, row?.id ?? "");
  async function compare(before = base, after = revision) {
    pick("base", before);
    pick("current", after);
    await until(() => action("比較版本")?.disabled === false);
    action("比較版本").click();
    await until(() => result()?.querySelectorAll("thead th").length === 3);
    return result();
  }
  window.eval(app);
  await until(() => find(".catalog-workbench") || find('.screen [role="alert"]'));
  return { find, screen, calls, comparison, result, action, select, pick, compare };
}

test("authorized list supports a copy-only comparison and single snapshot evidence with no review authority", async t => {
  const ui = await mount(t, () => page(revision, base));
  assert.equal(ui.find(".catalog-actions").textContent, "");
  assert.ok(ui.comparison(), "兩筆已授權快照應能從工作台選取比較");
  assert.ok(ui.action("比較版本").disabled);
  ui.pick("base", base);
  await until(() => ui.result()?.textContent.includes(base.client_description));
  assert.match(ui.result().textContent, /3.75%/);
  assert.match(ui.result().textContent, /demo-performance_snapshot/);
  const table = await ui.compare();
  assert.match(ui.comparison().textContent, /僅說明變更/);
  assert.match(ui.comparison().textContent, /未建立會員重評/);
  assert.match(table.textContent, /model-a/);
  assert.match(table.textContent, /demo-portfolio.*rev-2/);
  assert.match(table.textContent, /copy-1.*copy-2/);
  assert.match(table.textContent, /原始說明.*更正後的說明/);
  assert.ok(table.textContent.includes(base.source_snapshot_sha256));
  assert.ok(table.textContent.includes(revision.source_snapshot_sha256));
  assert.ok(!ui.find(".catalog-actions button"));
  assert.equal(ui.screen().split(base.client_description).length - 1, 1);
  assert.deepEqual(ui.calls, [["GET", list, "synthetic-first"]]);
});

for (const status of [403, 503]) {
  test(`HTTP ${status} gives a traceable read-only recovery path`, async t => {
    const ui = await mount(t, n => n === 1 ? problem(status) : page(revision, base));
    assert.match(ui.screen(), status === 403 ? /沒有此型錄工作區權限/ : /型錄讀取失敗/);
    assert.match(ui.screen(), new RegExp("query-" + status));
    assert.ok(!ui.comparison());
    const retry = ui.action(status === 403 ? "權限恢復後重新查詢" : "重新載入");
    assert.ok(retry, "讀取失敗後須提供查詢恢復路徑");
    retry.click();
    await until(() => ui.comparison());
    assert.ok(!ui.result());
    await ui.compare();
    assert.deepEqual(ui.calls, Array(2).fill(["GET", list, "synthetic-first"]));
  });
}

function values(table, label) {
  const row = [...table.querySelectorAll("tbody tr")].find(tr => tr.cells[0].textContent.startsWith(label));
  assert.ok(row, label);
  return [...row.cells].map(cell => cell.textContent);
}

for (const [label, patch, before, after] of [
  ["風險等級", { risk_level: "very_high" }, "中", "極高"],
  ["風險揭露版本", { risk_disclosure_version: "risk-2" }, "risk-1", "risk-2"],
]) {
  test(`${label} changes take precedence over a simultaneous description edit`, async t => {
    const current = { ...revision, ...patch, allowed_actions: ["request_changes"] };
    const ui = await mount(t, () => page(base, current));
    const table = await ui.compare();
    assert.deepEqual(values(table, label), [label + "（已變更）", before, after]);
    assert.deepEqual(values(table, "來源快照版本"), ["來源快照版本（已變更）", "v1", "v2"]);
    assert.deepEqual(values(table, "對客說明"), ["對客說明（已變更）", base.client_description, current.client_description]);
    assert.match(ui.comparison().textContent, /風險欄位變更.*不代表核定.*未建立會員重評/);
    assert.doesNotMatch(ui.comparison().textContent, /僅說明變更/);
    assert.equal(ui.find(".catalog-actions button").textContent, "退回修正");
    assert.equal(ui.find(".catalog-workbench").querySelectorAll(".catalog-actions button").length, 1);
    assert.deepEqual(ui.calls, [["GET", list, "synthetic-first"]]);
  });
}

test("a renamed model still matches, metric receipts may advance and switching versions clears the result", async t => {
  const renamed = { ...revision, portfolio_name: "更名後的模型", client_description: base.client_description,
    description_version: base.description_version, source_refs: { ...refs,
      performance_snapshot: { ...refs.performance_snapshot, external_id: "perf-2" },
      risk_snapshot: { ...refs.risk_snapshot, external_id: "risk-2" },
    } };
  const third = { ...revision, id: "00000000-0000-0000-0000-000000000003", snapshot_version: 3,
    performance_return_bps: 0, source_snapshot_sha256: "c".repeat(64) };
  const ui = await mount(t, () => page(third, renamed, base));
  const table = await ui.compare();
  assert.match(ui.comparison().textContent, /僅說明變更/);
  assert.deepEqual(values(table, "模型名稱"), ["模型名稱（已變更）", base.portfolio_name, renamed.portfolio_name]);
  assert.match(table.textContent, /demo-risk_snapshot.*risk-2/);
  ui.pick("current", third);
  assert.ok(!ui.result());
  assert.doesNotMatch(ui.comparison().textContent, /僅說明變更/);
  ui.action("比較版本").click();
  await until(() => ui.result());
  assert.deepEqual(values(ui.result(), "來源報酬"), ["來源報酬（已變更）", "3.75%", "0%"]);
  assert.doesNotMatch(ui.comparison().textContent, /僅說明變更/);
  assert.equal(ui.calls.length, 1);
});

test("same display name cannot join a different tenant, external model or source chain", async t => {
  const patches = [
    { tenant_id: "00000000-0000-0000-0000-000000000011" }, { portfolio_ref: "model-b" },
    { agent_ref: "agent-b" }, { pool_ref: "pool-b" },
    ...["legal_entity", "pool", "agent", "portfolio"].map(name => ({
      source_refs: { ...refs, [name]: { ...refs[name], external_id: "different" } },
    })),
    { source_refs: { ...refs, portfolio: { ...refs.portfolio, kind: "other" } } },
  ];
  const rows = patches.map((patch, i) => ({ ...revision, ...patch,
    id: `00000000-0000-0000-0000-00000000001${i}`, snapshot_version: i + 3 }));
  const ui = await mount(t, () => page(base, revision, ...rows));
  await ui.compare();
  for (const row of rows) {
    ui.pick("current", row);
    assert.match(ui.comparison().querySelector('[role="alert"]').textContent, /來源不同/);
    assert.ok(ui.action("比較版本").disabled);
    assert.ok(!ui.result());
  }
  ui.pick("current", base);
  assert.match(ui.comparison().textContent, /兩筆不同快照/);
  ui.pick("base", revision);
  assert.ok(ui.action("比較版本").disabled);
  assert.ok(!ui.result());
  await ui.compare();
  assert.equal(ui.calls.length, 1);
});

test("missing or ambiguous revisions and absent evidence fail closed without losing the list", async t => {
  const patches = [
    { snapshot_version: undefined }, { snapshot_version: 0 }, { snapshot_version: base.snapshot_version },
    { version: undefined }, { description_version: " " }, { risk_disclosure_version: null },
    { source_snapshot_sha256: "" }, { portfolio_ref: "" }, { risk_level: undefined }, { client_description: "" },
    { source_occurred_at: undefined }, { strategy_category: " " }, { risk_as_of: null },
    { source_refs: undefined }, { source_refs: { ...refs, risk_snapshot: null } },
    { source_refs: { ...refs, portfolio: { ...refs.portfolio, system: "other" } } },
  ];
  const rows = patches.map((patch, i) => ({ ...revision, id: `00000000-0000-0000-0000-0000000000${20 + i}`,
    snapshot_version: i + 3, ...patch }));
  const ui = await mount(t, () => page(base, revision, ...rows));
  await ui.compare();
  for (const row of rows) {
    ui.pick("current", row);
    assert.match(ui.comparison().textContent, /無法比較/, row.id);
    assert.ok(ui.action("比較版本").disabled);
    assert.ok(!ui.result());
  }
  ui.pick("base", rows[0]);
  ui.pick("current", revision);
  assert.match(ui.comparison().textContent, /版本缺漏/);
  assert.ok(ui.action("比較版本").disabled);
  await ui.compare();
  assert.equal(ui.calls.length, 1);
});

test("reload drops the pair during the read and forces a fresh comparison even for reused IDs", async t => {
  const reload = Promise.withResolvers();
  const changed = { ...revision, version: 2, snapshot_version: 3, risk_level: "high", description_version: "copy-3",
    client_description: "最新說明", source_snapshot_sha256: "c".repeat(64) };
  const switched = { ...changed, source_refs: { ...refs, portfolio: { ...refs.portfolio, external_id: "different" } } };
  const ui = await mount(t, n => n === 1 ? page(revision, base) : n === 2 ? reload.promise : page(base, switched));
  await ui.compare();
  ui.action("重新載入").click();
  await until(() => ui.screen().includes("載入模型"));
  assert.ok(!ui.comparison());
  assert.doesNotMatch(ui.screen(), /更正後的說明/);
  reload.resolve(page(base, changed));
  await until(() => ui.comparison());
  assert.match(ui.comparison().textContent, /原比較失效/);
  assert.ok(!ui.result());
  assert.ok(ui.action("比較版本").disabled);
  assert.equal(ui.find('select[name="base"]').value, "");
  assert.equal(ui.find('select[name="current"]').value, "");
  await ui.compare();
  assert.match(ui.comparison().textContent, /風險欄位變更/);
  assert.match(ui.result().textContent, /copy-3.*最新說明/);
  assert.doesNotMatch(ui.screen(), /更正後的說明/);
  ui.action("重新載入").click();
  await until(() => ui.calls.length === 3 && ui.comparison() && !ui.result());
  ui.pick("base", base);
  ui.pick("current", revision);
  assert.match(ui.comparison().textContent, /來源不同/);
  assert.ok(ui.action("比較版本").disabled);
  assert.ok(!ui.result());
  assert.deepEqual(ui.calls, Array(3).fill(["GET", list, "synthetic-first"]));
});

test("failed and revoked reloads remove the old result, and a later empty response is distinct", async t => {
  const ui = await mount(t, n => [() => page(revision, base), () => problem(503), () => problem(403),
    () => page(), () => page(base)][n - 1]());
  await ui.compare();
  ui.action("重新載入").click();
  await until(() => ui.screen().includes("query-503"));
  assert.doesNotMatch(ui.screen(), /尚無|合成模型甲|更正後的說明/);
  assert.ok(!ui.result());
  ui.action("重新載入").click();
  await until(() => ui.screen().includes("query-403"));
  assert.doesNotMatch(ui.screen(), /合成模型甲|更正後的說明|copy-2/);
  assert.ok(!ui.comparison());
  ui.action("權限恢復後重新查詢").click();
  await until(() => ui.screen().includes("尚無可檢視型錄"));
  ui.action("重新載入").click();
  await until(() => ui.comparison());
  assert.ok(!ui.result());
  assert.equal(ui.find('select[name="current"]').options.length, 2);
  assert.deepEqual(ui.calls, Array(5).fill(["GET", list, "synthetic-first"]));
});

test("an earlier identity's late reload cannot overwrite another operator's new comparison", async t => {
  const late = Promise.withResolvers();
  const replacement = { ...revision, risk_level: "high", client_description: "新身分核對內容" };
  const ui = await mount(t, n => n === 1 ? page(base, revision) : n === 2 ? late.promise : page(base, replacement));
  await ui.compare();
  ui.action("重新載入").click();
  await until(() => ui.calls.length === 2 && !ui.comparison());
  ui.select(".identity select", "second");
  await until(() => ui.calls.length === 3 && ui.comparison());
  assert.ok(!ui.result());
  await ui.compare();
  const old = page(base, { ...revision, client_description: "舊身分遲到內容" });
  late.resolve(old);
  await until(() => old.bodyUsed);
  await delay(20);
  assert.match(ui.comparison().textContent, /風險欄位變更.*新身分核對內容/);
  assert.doesNotMatch(ui.screen(), /舊身分遲到內容|更正後的說明/);
  assert.deepEqual(ui.calls, ["first", "first", "second"].map(key => ["GET", list, "synthetic-" + key]));
});
