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
  const detail = () => find('[aria-labelledby="catalog-details-title"]');
  const buttons = label => [...find(".screen").querySelectorAll("button,a")].filter(el => el.textContent === label);
  const action = label => buttons(label)[0];
  const select = (selector, value) => {
    const control = find(selector);
    control.value = value;
    control.dispatchEvent(new window.Event("change", { bubbles: true }));
  };
  window.eval(app);
  await until(() => find(".catalog-workbench") || find('.screen [role="alert"]'));
  return { find, screen, calls, detail, action, buttons, select };
}

const model2 = {
  ...base, id: "00000000-0000-0000-0000-000000000003", portfolio_ref: "model-b", portfolio_name: "合成模型乙",
  client_description: "乙模型說明", pool_legal_entity_name: "乙法人", description_version: "copy-b",
  risk_disclosure_version: "risk-b", source_snapshot_sha256: "c".repeat(64),
};

test("selected row shows entity, sources, disclosure versions, description and review history", async t => {
  const review = { id: "r1", actor_id: "合成審查員", role: "product_operator", action: "product_verified",
    reason_code: "checked", evidence_ref: "evid-1", decided_at: at, note: null };
  const ui = await mount(t, () => page({ ...base, reviews: [review] }, model2));
  assert.ok(!ui.detail());
  ui.buttons("核對詳情")[0].click();
  await until(() => ui.detail());
  const text = ui.detail().textContent;
  for (const expected of ["合成法人", "pool-a", "agent-a", "copy-1", "risk-1", "a".repeat(64), "原始說明",
    "demo-legal_entity", "demo-performance_snapshot", "3.75%", "evid-1", "合成審查員", "不代表已取得展示授權"]) {
    assert.ok(text.includes(expected), expected);
  }
  assert.ok(!text.includes("乙模型說明"));
  assert.ok(!ui.detail().querySelector('[role="alert"]'), "complete verified data has no warning");
  ui.buttons("核對詳情")[1].click();
  await until(() => ui.detail().textContent.includes("乙模型說明"));
  assert.ok(!ui.detail().textContent.includes("原始說明"), "switching models drops the old detail");
  ui.action("關閉詳情").click();
  await until(() => !ui.detail());
  assert.deepEqual(ui.calls, [["GET", list, "synthetic-first"]]);
});

test("missing sources and unverified performance are flagged and never imply display rights", async t => {
  const gappy = { ...base, performance_verified: false, source_refs: { ...refs, pool: null, agent: { system: "pantheon", kind: "agent" } }, risk_disclosure_version: "" };
  const ui = await mount(t, () => page(gappy));
  ui.action("核對詳情").click();
  await until(() => ui.detail());
  const text = ui.detail().textContent;
  assert.match(text, /Pool來源引用缺漏/);
  assert.match(text, /Agent來源引用缺漏/);
  assert.match(text, /風險揭露版本缺漏/);
  assert.match(text, /績效尚未驗證/);
  assert.match(text, /缺少來源/);
  assert.match(text, /不代表已取得展示授權/);
  assert.ok(!/已取得展示授權(?!，)/.test(text.replace("不代表已取得展示授權", "")));
});

test("reload replaces the list and drops the old detail even when the id recurs", async t => {
  const ui = await mount(t, n => page(n === 1 ? base : { ...base, portfolio_name: "新版模型", client_description: "新版說明", version: 5 }));
  ui.action("核對詳情").click();
  await until(() => ui.detail());
  ui.action("重新載入").click();
  await until(() => ui.screen().includes("新版模型"));
  assert.ok(!ui.detail(), "reload must not keep the previous detail");
  assert.ok(!ui.screen().includes("原始說明"));
  ui.action("核對詳情").click();
  await until(() => ui.detail()?.textContent.includes("新版說明"));
});

test("a row that disappears on reload clears the detail", async t => {
  const ui = await mount(t, n => n === 1 ? page(base, model2) : page(model2));
  ui.buttons("核對詳情")[0].click();
  await until(() => ui.detail());
  ui.action("重新載入").click();
  await until(() => ui.calls.length === 2 && ui.find(".catalog-workbench") && !ui.screen().includes("合成模型甲"));
  assert.ok(!ui.detail());
  assert.ok(!ui.screen().includes("原始說明"));
});

for (const status of [403, 503]) {
  test(`HTTP ${status} on reload clears detail and recovery shows no stale data`, async t => {
    const ui = await mount(t, n => n === 2 ? problem(status) : page(base));
    ui.action("核對詳情").click();
    await until(() => ui.detail());
    ui.action("重新載入").click();
    await until(() => ui.find('.screen [role="alert"]'));
    assert.ok(!ui.detail());
    assert.ok(!ui.screen().includes("原始說明"));
    ui.action(status === 403 ? "權限恢復後重新查詢" : "重試").click();
    await until(() => ui.find(".catalog-workbench"));
    assert.ok(!ui.detail(), "recovery requires a fresh selection");
  });
}

test("identity switch remounts the workspace without the previous detail", async t => {
  const ui = await mount(t, n => page(n === 1 ? base : model2));
  ui.action("核對詳情").click();
  await until(() => ui.detail());
  ui.select(".identity select", "second");
  await until(() => ui.calls.length === 2 && ui.find(".catalog-workbench") && ui.screen().includes("合成模型乙") && !ui.detail());
  assert.ok(!ui.screen().includes("原始說明"));
  assert.equal(ui.calls[1][2], "synthetic-second");
});

test("detail controls are keyboard operable native buttons", async t => {
  const ui = await mount(t, () => page(base));
  const open = ui.action("核對詳情");
  assert.equal(open.tagName, "BUTTON");
  assert.equal(open.getAttribute("type"), "button");
  open.click();
  await until(() => ui.detail());
  assert.equal(open.getAttribute("aria-pressed"), "true");
  assert.equal(ui.action("關閉詳情").tagName, "BUTTON");
});

test("integrity codes raise a quarantine alert and show listing/publish versions, strategy and market", async t => {
  const quarantined = { ...base, listing_state: "quarantined", integrity_codes: ["model_member_funds_mixed", "source_version_stale"], version: 7, published_listing_version: 2 };
  const ui = await mount(t, () => page(quarantined));
  ui.action("核對詳情").click();
  await until(() => ui.detail());
  const alert = ui.detail().querySelector('[role="alert"]');
  assert.ok(alert, "integrity codes must raise an alert even when every field is present");
  for (const expected of ["model_member_funds_mixed", "模型資金與會員資產混用", "source_version_stale", "來源版本過舊"]) {
    assert.ok(alert.textContent.includes(expected), expected);
  }
  const text = ui.detail().textContent;
  for (const expected of ["來源／績效隔離", "v7", "v2", "平衡", "TW"]) assert.ok(text.includes(expected), expected);
});

test("non-pantheon source refs, invalid versions and blank strings are flagged and shown as 未提供", async t => {
  const bad = { ...base, snapshot_version: 0, pool_ref: "   ", market: "  ", strategy_category: "",
    source_refs: { ...refs, pool: { system: "other", kind: "pool", external_id: "x" } },
    risk_as_of: "", performance_return_bps: null };
  const ui = await mount(t, () => page(bad));
  ui.action("核對詳情").click();
  await until(() => ui.detail());
  const text = ui.detail().textContent;
  for (const expected of ["Pool來源引用缺漏", "來源快照版本無效", "Pool 缺漏", "市場缺漏", "策略類別缺漏", "風險資料時間缺漏或無效", "來源報酬缺漏"]) {
    assert.ok(text.includes(expected), expected);
  }
  const cells = [...ui.detail().querySelectorAll("tbody td")].map(td => td.textContent);
  assert.ok(!cells.some(cell => cell.trim() === ""), "no blank cell");
  assert.ok(cells.filter(cell => cell === "未提供").length >= 4);
});

test("review actions render Traditional Chinese labels", async t => {
  const review = { id: "r1", actor_id: "a", role: "product_operator", action: "request_changes", reason_code: "x", evidence_ref: "e", decided_at: at, note: "  " };
  const ui = await mount(t, () => page({ ...base, reviews: [review] }));
  ui.action("核對詳情").click();
  await until(() => ui.detail());
  assert.ok(ui.detail().querySelector("ol").textContent.includes("退回補正"));
  assert.ok(!ui.detail().querySelector("ol").textContent.includes("request_changes"));
});

test("re-pressing the selected button closes the detail and toggles aria-pressed", async t => {
  const ui = await mount(t, () => page(base));
  const open = ui.action("核對詳情");
  open.click();
  await until(() => ui.detail());
  assert.equal(open.getAttribute("aria-pressed"), "true");
  open.click();
  await until(() => !ui.detail());
  assert.equal(open.getAttribute("aria-pressed"), "false");
});

test("stale response from the previous identity cannot overwrite the new identity", async t => {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  const ui = await mount(t, n => n === 2 ? gate.then(() => page(base)) : n === 3 ? page(model2) : page(base));
  ui.select(".identity select", "second");
  await until(() => ui.calls.length === 2);
  ui.select(".identity select", "first");
  await until(() => ui.calls.length === 3 && ui.screen().includes("合成模型乙"));
  release();
  await delay(80);
  assert.ok(ui.screen().includes("合成模型乙"));
  assert.ok(!ui.screen().includes("原始說明"));
});

test("controls use the shared workbench token styles", async t => {
  const ui = await mount(t, () => page(base));
  ui.action("核對詳情").click();
  await until(() => ui.detail());
  assert.ok(ui.find(".catalog-workbench").classList.contains("workbench"));
  assert.ok(ui.detail().classList.contains("workbench"));
  const css = (await import("node:fs")).readFileSync(new URL("src/styles.css", admin), "utf8");
  assert.match(css, /--control-height:\s*36px/);
  assert.match(css, /\.workbench :is\(button, input, select\)[\s\S]*?min-height: var\(--control-height\)[\s\S]*?border-radius: var\(--radius-md\)/);
  assert.match(css, /\.workbench button\[aria-pressed="true"\]/);
  for (const button of ui.find(".screen").querySelectorAll(".workbench button")) assert.ok(button.closest(".workbench"));
});
