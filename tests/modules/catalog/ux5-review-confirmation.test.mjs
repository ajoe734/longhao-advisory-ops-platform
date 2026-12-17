import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");

// Render the actual workbench with its own React renderer. Only the parent callbacks are spies.
const entry = fileURLToPath(new URL("src/catalog-confirmation-fixture.js", admin));
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  plugins: [{
    name: "catalog-confirmation-fixture",
    resolveId(id) { if (id === entry) return id; },
    load(id) {
      if (id === entry) return `
        import { createElement } from "react";
        import { flushSync } from "react-dom";
        import { createRoot } from "react-dom/client";
        import { CatalogWorkbench } from "./features/catalog";
        const root = createRoot(document.getElementById("root"));
        window.render = props => flushSync(() => root.render(createElement(CatalogWorkbench, props)));
        window.unmount = () => root.unmount();
      `;
    },
  }],
  build: { write: false, lib: { entry, formats: ["iife"], name: "Workbench" } },
});

function model() {
  const at = "2026-12-12T02:20:00Z";
  return {
    id: "00000000-0000-0000-0000-000000000001", tenant_id: "00000000-0000-0000-0000-000000000010",
    version: 7, created_at: at, updated_at: at, snapshot_version: 3, portfolio_ref: "model-a",
    portfolio_name: "合成模型甲", strategy_category: "平衡", market: "TW", agent_ref: "agent-a",
    pool_ref: "pool-a", pool_legal_entity_name: "合成投資公司", source_occurred_at: at,
    risk_level: "moderate", risk_as_of: at, performance_as_of: at, performance_verified: true,
    performance_period_start: "2026-12-01T00:00:00Z", performance_period_end: at, performance_return_bps: 375,
    description_version: "copy-21", risk_disclosure_version: "risk-12", published_listing_version: 2,
    source_snapshot_sha256: "a1".repeat(32), client_description: "合成說明", reviews: [],
    source_refs: {}, integrity_codes: [], listing_state: "pending_compliance",
    allowed_actions: ["compliance_approved", "request_changes", "pause"],
  };
}

function mount(t, records = [model()]) {
  const { window } = new JSDOM('<div id="root"></div>', { runScripts: "outside-only", pretendToBeVisual: true });
  window.eval(bundle.output.find(item => item.type === "chunk").code);
  t.after(() => { window.unmount(); window.close(); });
  const calls = [];
  const onReview = (record, action) => { calls.push([record, action]); };
  const render = (state = { kind: "ready", value: records }) => window.render({ state, onReview, onReload() {} });
  render();
  const panel = () => window.document.querySelector('[aria-labelledby="catalog-review-title"]');
  const button = label => [...window.document.querySelectorAll("button")].find(b => b.textContent === label);
  return { window, records, render, calls, panel, button };
}

test("a row action only opens review of the selected version, before any onReview call", async t => {
  const selected = model();
  const ui = mount(t, [{ ...model(), id: "00000000-0000-0000-0000-000000000002",
    portfolio_ref: "model-b", portfolio_name: "合成模型乙", allowed_actions: [] }, selected]);
  ui.button("法遵核准上架").click();
  await delay(0);
  assert.equal(ui.calls.length, 0, "selecting the row must not call onReview");
  const panel = ui.panel();
  assert.ok(panel);
  for (const value of [selected.id, selected.portfolio_name, selected.portfolio_ref, "v7", "v3",
    selected.source_snapshot_sha256, "copy-21", "risk-12", "待法遵核准", "法遵核准上架"]) {
    assert.ok(panel.textContent.includes(value), value);
  }
  assert.doesNotMatch(panel.textContent, /合成模型乙|服務影響已核定|已恢復服務/);
  ui.button("確認法遵核准上架").click();
  assert.equal(ui.calls.length, 1);
  assert.equal(ui.calls[0][0], selected);
  assert.equal(ui.calls[0][1], "compliance_approved");
  await delay(0);
  assert.ok(!ui.panel());
});
