// node --test tests/modules/publication/ux5-publication-monitor-state.test.mjs
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const { JSDOM } = require("jsdom");
const { window } = new JSDOM('<div id="root"></div>');
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.publication-monitor-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: { entry: "src/features/publication/index.ts", formats: ["cjs"], fileName: () => "m08.cjs" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { PublicationMonitor, M08ApiError, failedState } = require(join(outDir, "m08.cjs"));

const withdraw = "withdraw_publication";
const correct = "link_publication_correction";
const publication = {
  id: crypto.randomUUID(), tenant_id: crypto.randomUUID(), version: 3, state: "published",
  allowed_actions: [withdraw, correct], report_version_id: crypto.randomUUID(), signature_id: crypto.randomUUID(),
  published_at: "2026-12-12T01:00:00Z", audience_snapshot_id: crypto.randomUUID(), recipient_count: 17,
  audience: { kind: "model", portfolio_ref: "model-1", rule_version: "rule-2", snapshot_sha256: "a".repeat(64), stopped: 2 },
};
const page = { items: [publication], next_cursor: null, as_of: "2026-12-12T02:00:00Z" };
const ready = { kind: "ready", value: page };
const stale = { kind: "stale", value: page, message: "發布清單已過期。" };
const conflict = failedState(new M08ApiError({
  status: 412, code: "version_conflict", current_version: 5, detail: "版本衝突",
  correlation_id: "synthetic-conflict", retryable: false,
}), page);
const failure = failedState(new M08ApiError({
  status: 503, code: "read_failed", detail: "讀取失敗", correlation_id: "synthetic-reload", retryable: true,
}));
const refreshed = (...items) => ({ kind: "ready", value: { ...page, items, as_of: "2026-12-12T03:00:00Z" } });

function mount(t, withDeliveries = true) {
  const app = createRoot(document.querySelector("#root"));
  t.after(() => act(() => app.unmount()));
  const calls = { withdrawals: [], corrections: [], reports: [], deliveries: [], reloads: 0 };
  const props = {
    onWithdraw: row => calls.withdrawals.push(row),
    onLinkCorrection: row => calls.corrections.push(row),
    onOpenReportVersion: id => calls.reports.push(id),
    onDeliveries: withDeliveries ? id => calls.deliveries.push(id) : undefined,
    onReload: () => { calls.reloads++; },
  };
  function render(state) {
    act(() => app.render(createElement(PublicationMonitor, { ...props, state })));
  }
  render(ready);
  assert.deepEqual(actions().map(button => button.disabled), [false, false]);
  return { render, calls };
}

function button(text, scope = document) {
  const match = [...scope.querySelectorAll("button")].find(node => node.textContent.trim() === text);
  assert.ok(match, text);
  return match;
}

const actions = scope => [button("撤回", scope), button("建立更正", scope)];
const click = node => act(() => node.click());

function assertBlocked(calls) {
  const controls = actions();
  for (const control of controls) {
    click(control);
    act(() => { control.dispatchEvent(new window.MouseEvent("click", { bubbles: true, cancelable: true })); });
  }
  assert.deepEqual({
    disabled: controls.map(node => node.disabled),
    withdrawals: calls.withdrawals.length, corrections: calls.corrections.length,
  }, { disabled: [true, true], withdrawals: 0, corrections: 0 });
}

function reload(state) {
  const banner = document.querySelector(state.kind === "conflict" ? 'aside[role="alert"]' : 'aside[role="status"]');
  assert.ok(banner?.textContent.includes(state.message));
  if (state.kind === "conflict") assert.ok(banner.textContent.includes(`伺服器版本：${state.currentVersion}`));
  click(button(state.kind === "conflict" ? "重載並比較" : "重新載入", banner));
}

for (const state of [stale, conflict]) {
  test(`ready → ${state.kind} blocks both click paths despite retained actions`, t => {
    const { render, calls } = mount(t);
    render(state);
    assertBlocked(calls);
  });

  test(`${state.kind} preserves publication evidence, read navigation and reload`, t => {
    const { render, calls } = mount(t);
    render(state);
    const row = document.querySelector("tbody tr");
    click(row.querySelector("summary"));
    assert.equal(row.querySelector("details").open, true);
    for (const fact of [publication.id, publication.report_version_id, publication.signature_id,
      publication.audience_snapshot_id, publication.audience.rule_version, publication.audience.snapshot_sha256,
      "符合 17 人", "停止 2", "發布版本 3"]) {
      assert.ok(row.textContent.includes(fact), fact);
    }
    click(button("開啟發布報告"));
    click(button("追蹤逐會員交付"));
    reload(state);
    assert.deepEqual(calls, {
      withdrawals: [], corrections: [], reports: [publication.report_version_id], deliveries: [publication.id], reloads: 1,
    });
  });

  test(`${state.kind} → failed read → repeated conflict → revoked actions → fresh grants`, t => {
    const { render, calls } = mount(t);
    render(state);
    reload(state);
    render({ kind: "loading" });
    assert.equal(document.querySelector("button"), null);
    render(failure);
    assert.equal(document.querySelector("table"), null);
    assert.match(document.querySelector('[role="alert"]').textContent, /read_failed.*synthetic-reload/);
    click(button("重試"));
    for (const currentVersion of [5, 6]) {
      const next = { ...conflict, currentVersion };
      render(next);
      assertBlocked(calls);
      reload(next);
    }
    assert.equal(calls.reloads, 4);
    const revoked = { ...publication, version: 6, allowed_actions: [] };
    render(refreshed(revoked));
    assertBlocked(calls);
    render({ ...stale, value: refreshed(revoked).value });
    reload(stale);
    const latest = { ...publication, version: 7, state: "partially_failed", recipient_count: 19 };
    render(refreshed(latest));
    assert.match(document.querySelector("tbody").textContent, /發布版本 7.*部分失敗.*符合 19 人/);
    assert.deepEqual(calls, { withdrawals: [], corrections: [], reports: [], deliveries: [], reloads: 5 });
    for (const control of actions()) click(control);
    assert.deepEqual(calls.withdrawals, [latest]);
    assert.deepEqual(calls.corrections, [latest]);
  });

  test(`${state.kind} with no cached rows still offers reload`, t => {
    const { render, calls } = mount(t);
    render({ ...state, value: { ...page, items: [] } });
    reload(state);
    assert.equal(calls.reloads, 1);
    assert.equal(document.querySelector("tbody tr"), null);
  });
}

test("ready applies each row's current actions and keeps optional delivery navigation absent", t => {
  const { render, calls } = mount(t, false);
  const first = { ...publication, allowed_actions: [withdraw] };
  const second = { ...publication, id: crypto.randomUUID(), report_version_id: crypto.randomUUID(), allowed_actions: [correct] };
  render(refreshed(first, second));
  const rows = [...document.querySelectorAll("tbody tr")];
  assert.deepEqual(rows.map(row => actions(row).map(node => node.disabled)), [[false, true], [true, false]]);
  assert.ok(!document.body.textContent.includes("追蹤逐會員交付"));
  for (const row of rows) {
    click(button("開啟發布報告", row));
    for (const node of actions(row)) click(node);
  }
  assert.deepEqual(calls, {
    withdrawals: [first], corrections: [second], reports: [first.report_version_id, second.report_version_id],
    deliveries: [], reloads: 0,
  });
});

test("denial, processing and empty states expose no previous rows or actions", t => {
  const { render } = mount(t);
  for (const state of [{ kind: "denied" }, { kind: "processing", value: page, receiptId: "test-receipt" },
    { kind: "empty", message: "無資料" }, refreshed()]) {
    render(ready);
    render(state);
    assert.equal(document.querySelector("table, button"), null);
    assert.ok(!document.body.textContent.includes(publication.id));
  }
});
