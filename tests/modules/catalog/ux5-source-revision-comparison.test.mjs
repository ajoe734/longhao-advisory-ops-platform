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
  assert.ok(!ui.find(".catalog-workbench details"));
  assert.deepEqual(ui.calls, [["GET", list, "synthetic-first"]]);
});

for (const status of [403, 503]) {
  test(`HTTP ${status} gives a traceable read-only recovery path`, async t => {
    const ui = await mount(t, n => n === 1 ? problem(status) : page(revision, base));
    assert.match(ui.screen(), status === 403 ? /沒有此型錄工作區權限/ : /查詢結果未知/);
    assert.match(ui.screen(), new RegExp("query-" + status));
    assert.ok(!ui.comparison());
    const retry = ui.action(status === 403 ? "權限恢復後重新查詢" : "重試");
    assert.ok(retry, "讀取失敗後須提供查詢恢復路徑");
    retry.click();
    await until(() => ui.comparison());
    assert.ok(!ui.result());
    await ui.compare();
    assert.deepEqual(ui.calls, Array(2).fill(["GET", list, "synthetic-first"]));
  });
}
