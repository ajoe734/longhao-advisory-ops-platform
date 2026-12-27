import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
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
        import "./styles.css";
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
    source_refs: Object.fromEntries(["legal_entity", "pool", "agent", "portfolio", "risk_snapshot", "performance_snapshot"]
      .map(kind => [kind, { system: "pantheon", external_id: "demo-" + kind, kind }])),
    performance_fee_basis: "合成淨額", performance_trade_evidence_ref: "synthetic://trades/1",
    display_rights: { evidence_ref: "synthetic://rights/1", source_ref: { system: "pantheon", external_id: "rights", kind: "display_rights" } },
    integrity_codes: [], listing_state: "pending_compliance",
    allowed_actions: ["compliance_approved", "request_changes", "pause"],
  };
}

function mount(t, records = [model()]) {
  const { window } = new JSDOM('<div id="root"></div>', { runScripts: "outside-only", pretendToBeVisual: true });
  window.eval(bundle.output.find(item => item.type === "chunk").code);
  t.after(() => { window.unmount(); window.close(); });
  const calls = [];
  const onReview = (record, action) => { calls.push([record, action]); };
  let reloads = 0;
  const onReload = () => { reloads++; };
  const render = (state = { kind: "ready", value: records }) => window.render({ state, onReview, onReload });
  render();
  const panel = () => window.document.querySelector('[aria-labelledby="catalog-review-title"]');
  const button = label => [...window.document.querySelectorAll("button")].find(b => b.textContent === label);
  async function choose(label = "核定此版本") {
    button(label).click();
    await delay(0);
    const confirm = button(label === "評估暫停影響" ? "確認限制範圍" : "確認" + label);
    assert.ok(confirm && panel()?.contains(confirm));
    const set = (name, value) => {
      const field = panel().querySelector(`[name="${name}"]`);
      Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, value);
      field.dispatchEvent(new window.Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
    };
    if (label === "退回修正") set("note", "補上風險說明");
    if (label === "評估暫停影響") {
      set("new_subscriptions", "pause");
      set("existing_services", "keep_active");
      set("emergency", "yes");
    }
    await delay(0);
    return confirm;
  }
  return { window, records, render, calls, panel, button, choose, reloads: () => reloads };
}

test("a row action only opens review of the selected version, before any onReview call", async t => {
  const selected = model();
  const ui = mount(t, [{ ...model(), id: "00000000-0000-0000-0000-000000000002",
    portfolio_ref: "model-b", portfolio_name: "合成模型乙", allowed_actions: [] }, selected]);
  ui.button("核定此版本").click();
  await delay(0);
  assert.equal(ui.calls.length, 0, "selecting the row must not call onReview");
  const panel = ui.panel();
  assert.ok(panel);
  assert.deepEqual(Object.fromEntries([...panel.querySelectorAll("dt")].map(term =>
    [term.textContent, term.nextElementSibling.textContent])), {
    "模型": "合成模型甲（model-a）", "紀錄 ID": selected.id, "審查版本": "v7", "來源快照版本": "v3",
    "來源快照 SHA-256": selected.source_snapshot_sha256, "說明版本": "copy-21", "風險揭露版本": "risk-12",
    "目前狀態": "待法遵核准", "目前新訂閱／既有交付狀態": "未提供", "預定動作": "核定此版本",
    "生效時間": "待核定", "期限": "依核定時限（待核定）",
  });
  assert.match(panel.textContent, /服務影響未知，這份清單未提供查詢連線/);
  assert.doesNotMatch(panel.textContent, /服務影響需另行評估|既有服務 0 件|待簽申辦 0 件/);
  assert.equal(ui.button("查詢服務影響"), undefined);
  assert.equal(ui.button("重新查證服務影響"), undefined);
  assert.doesNotMatch(panel.textContent, /合成模型乙|服務影響已核定|已恢復服務/);
  ui.button("確認核定此版本").click();
  assert.equal(ui.calls.length, 1);
  assert.equal(ui.calls[0][0], selected);
  assert.equal(ui.calls[0][1], "compliance_approved");
  await delay(0);
  assert.ok(!ui.panel());
});

test("each server action requires a distinct confirmation, including after cancellation", async t => {
  const ui = mount(t);
  for (const [action, label, state] of [
    ["product_verified", "送出上架審查", "pending_product"],
    ["research_verified", "研究核對完成", "pending_research"],
    ["compliance_approved", "核定此版本", "pending_compliance"],
    ["request_changes", "退回修正", "pending_product"],
    ["pause", "評估暫停影響", "approved"],
  ]) {
    const row = { ...model(), listing_state: state, allowed_actions: [action] };
    ui.render({ kind: "ready", value: [row] });
    const count = ui.calls.length;
    const cancelled = await ui.choose(label);
    assert.equal(ui.calls.length, count);
    assert.equal(ui.window.document.querySelectorAll(".catalog-actions button").length, 1);
    ui.button("取消").click();
    cancelled.click(); // Same event turn before the panel is removed.
    await delay(0);
    assert.ok(!ui.panel());
    assert.ok(ui.window.document.activeElement === ui.button(label));
    const fresh = await ui.choose(label);
    cancelled.click();
    assert.equal(ui.calls.length, count);
    fresh.click();
    fresh.click();
    await delay(0);
    assert.equal(ui.calls.length, count + 1);
    assert.equal(ui.calls.at(-1)[0], row);
    assert.equal(ui.calls.at(-1)[1], action);
    assert.ok(!ui.panel());
  }
  assert.equal(ui.reloads(), 0);
});

test("only the latest row and action can be confirmed, even across same-turn switches", async t => {
  const first = model();
  const second = { ...model(), id: "00000000-0000-0000-0000-000000000002", portfolio_name: "合成模型乙",
    portfolio_ref: "model-b", allowed_actions: ["request_changes"] };
  const ui = mount(t, [first, second]);
  const old = await ui.choose();
  const rows = ui.window.document.querySelectorAll(".catalog-actions");
  rows[1].querySelector("button").click();
  old.click();
  await delay(0);
  assert.equal(ui.window.document.querySelectorAll("#catalog-review-title").length, 1);
  assert.match(ui.panel().textContent, /合成模型乙/);
  assert.doesNotMatch(ui.panel().textContent, /合成模型甲|核定此版本/);
  old.click();
  assert.equal(ui.calls.length, 0);
  const note = ui.panel().querySelector('textarea[name="note"]');
  ui.button("確認退回修正").click();
  await delay(0);
  assert.equal(ui.calls.length, 0, "a correction needs its own items");
  assert.match(ui.panel().querySelector('[data-state="invalid"]').textContent, /具體退修項目/);
  Object.getOwnPropertyDescriptor(ui.window.HTMLTextAreaElement.prototype, "value").set.call(note, "補上風險說明");
  note.dispatchEvent(new ui.window.Event("input", { bubbles: true }));
  await delay(0);
  ui.button("確認退回修正").click();
  await delay(0);
  assert.deepEqual(ui.calls, [[second, "request_changes"]]);
  const stale = await ui.choose();
  ui.button("核對詳情").click();
  stale.click();
  await delay(0);
  assert.ok(!ui.panel());
  assert.ok(ui.window.document.querySelector("#catalog-details-title"));
  assert.equal(ui.calls.length, 1);
});

test("reload immediately consumes the confirmation even before parent loading starts", async t => {
  const ui = mount(t);
  const old = await ui.choose();
  ui.button("重新載入").click();
  old.click();
  await delay(0);
  assert.ok(!ui.panel());
  ui.render();
  assert.ok(!ui.panel());
  assert.equal(ui.reloads(), 1);
  assert.equal(ui.calls.length, 0);
});

test("all non-ready states and list replacements permanently discard the old choice", async t => {
  const ui = mount(t);
  for (const state of [
    { kind: "loading" }, { kind: "empty", message: "空" }, { kind: "denied", correlationId: "denied" },
    { kind: "error", problem: { correlation_id: "unavailable" } },
    { kind: "conflict", value: ui.records, currentVersion: 8, message: "已變更" },
    { kind: "ready", value: [...ui.records] }, { kind: "ready", value: [model()] },
    { kind: "ready", value: [] }, { kind: "ready", value: [{ ...model(), allowed_actions: [] }] },
  ]) {
    const stale = await ui.choose();
    ui.render(state);
    assert.ok(!ui.panel(), state.kind);
    ui.render();
    assert.ok(!ui.panel(), state.kind);
    stale.click();
    assert.equal(ui.calls.length, 0);
  }
});

test("confirm rechecks the live record and all bound fields without relying on a rerender", async t => {
  const ui = mount(t);
  for (const patch of [
    { id: "changed" }, { tenant_id: "other" }, { version: 8 }, { snapshot_version: 4 },
    { portfolio_ref: "model-b" }, { portfolio_name: "改名" }, { source_snapshot_sha256: "b".repeat(64) },
    { description_version: "copy-22" }, { risk_disclosure_version: "risk-13" },
    { listing_state: "paused" }, { published_listing_version: 3 }, { allowed_actions: ["request_changes"] },
    { allowed_actions: ["compliance_approved"] },
  ]) {
    const stale = await ui.choose();
    Object.assign(ui.records[0], patch);
    stale.click();
    await delay(0);
    assert.equal(ui.calls.length, 0, Object.keys(patch)[0]);
    assert.ok(!ui.panel());
    Object.assign(ui.records[0], model());
    ui.render();
    assert.ok(!ui.panel());
  }
  const removed = await ui.choose();
  ui.records.splice(0, 1, model());
  removed.click();
  await delay(0);
  assert.equal(ui.calls.length, 0);
  assert.ok(!ui.panel());
});

test("in-place revocation and subsequent restoration cannot resurrect the previous confirmation", async t => {
  const ui = mount(t);
  const old = await ui.choose();
  ui.records[0].allowed_actions.length = 0;
  ui.render();
  assert.ok(!ui.panel());
  assert.ok(!ui.button("核定此版本"));
  ui.records[0].allowed_actions.push("compliance_approved");
  ui.render();
  assert.ok(!ui.panel());
  old.click();
  assert.equal(ui.calls.length, 0);
  (await ui.choose()).click();
  assert.equal(ui.calls.length, 1);
});

test("incomplete version evidence or an unsupported action cannot be confirmed", async t => {
  const ui = mount(t);
  for (const patch of [
    { tenant_id: "" }, { version: 0 }, { snapshot_version: -1 }, { description_version: " " },
    { risk_disclosure_version: undefined }, { source_snapshot_sha256: "bad" }, { source_snapshot_sha256: ["a".repeat(64)] },
    { listing_state: "unknown" }, { allowed_actions: ["unknown"] },
  ]) {
    ui.render({ kind: "ready", value: [{ ...model(), ...patch }] });
    const actions = ui.window.document.querySelectorAll(".catalog-actions button");
    assert.ok(actions.length > 0 && [...actions].every(button => button.disabled));
    for (const button of actions) button.click();
    await delay(0);
    assert.ok(!ui.panel());
    assert.equal(ui.calls.length, 0);
  }
});

test("the panel receives focus and uses shared control sizing for confirm and cancel", async t => {
  const ui = mount(t);
  const doc = ui.window.document;
  const css = bundle.output.find(item => item.fileName.endsWith(".css")).source;
  const style = doc.createElement("style");
  style.textContent = css;
  doc.head.append(style);
  const tokens = JSON.parse(readFileSync(new URL("../../../design/tokens.json", import.meta.url), "utf8"));
  const confirm = await ui.choose();
  assert.equal(doc.activeElement.id, "catalog-review-title");
  const root = ui.window.getComputedStyle(doc.documentElement);
  const resolve = value => value.replace(/var\((--[\w-]+)\)/g, (_, name) => root.getPropertyValue(name).trim());
  for (const button of [ui.button("取消"), confirm]) {
    const computed = ui.window.getComputedStyle(button);
    assert.equal(resolve(computed.minHeight), tokens.layout["control-height"]);
    assert.equal(resolve(computed.borderRadius), tokens.radius["radius-md"]);
    button.focus();
    assert.ok(doc.activeElement === button);
  }
});
