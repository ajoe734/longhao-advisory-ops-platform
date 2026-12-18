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

for (const state of [stale, conflict]) {
  test(`ready → ${state.kind} blocks both click paths despite retained actions`, t => {
    const { render, calls } = mount(t);
    render(state);
    assertBlocked(calls);
  });
}
