import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.preview-context-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: { entry: "src/features/ownership_pool/PolicyPreview.tsx", formats: ["es"], fileName: () => "preview.mjs" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { PolicyPreview } = await import(pathToFileURL(join(outDir, "preview.mjs")));
const main = document.querySelector("main");
const v1 = "company_pool_lapse:1";
const policy = { policy_version: v1, approval_status: "approved", lapse_days: 7, departure_immediate: true };
const ready = { kind: "ready", value: policy };
const newer = { kind: "ready", value: { ...policy, policy_version: "company_pool_lapse:2" } };
const result = { kind: "ready", value: {
  evaluation_id: "synthetic-evaluation", policy_version: v1, dry_run: true, rule_status: "approved",
  evaluated_count: 137, eligible_count: 53, blocked_count: 84, evidence_export_asset_id: "synthetic-export",
} };

function mount(t, onPreview) {
  const app = createRoot(main);
  t.after(() => act(() => app.unmount()));
  return (policyState, state = result) => {
    act(() => app.render(createElement(PolicyPreview, { policyState, state, onPreview })));
  };
}

function assertHidden(reason) {
  assert.doesNotMatch(main.textContent, /評估人數|符合候選|受限（不列入促銷）|137|53|84/);
  assert.match(main.textContent, reason);
  assert.ok(!main.textContent.includes(v1));
}

function assertVisible() {
  assert.match(main.textContent, /預演政策版本company_pool_lapse:1規則狀態已核准評估人數137符合候選53受限（不列入促銷）84/);
}

const changes = [
  [{ kind: "loading" }, /正在讀取/],
  [{ kind: "denied" }, /沒有權限讀取/],
  [newer, /版本.*不符.*重新預演/],
];

for (const [changed, reason] of changes) {
  const name = changed.value?.policy_version ?? changed.kind;
  test("hide prior counts on " + name + " and restore only a matching result", t => {
    const run = t.mock.fn();
    const render = mount(t, run);
    render(ready);
    assert.match(main.textContent, /評估人數137/);
    render(changed);
    assertHidden(reason);
    render(ready);
    assertVisible();
    assert.equal(run.mock.callCount(), 0);
  });

  test("late preview response stays hidden on " + name + " without resubmission", async t => {
    const pending = Promise.withResolvers();
    const run = t.mock.fn(() => pending.promise);
    const render = mount(t, run);
    const empty = { kind: "empty", message: "尚未預演" };
    render(ready, empty);
    const input = main.querySelector('input[type="datetime-local"]');
    act(() => {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, "2026-12-20T00:30");
      input.dispatchEvent(new window.Event("input", { bubbles: true }));
    });
    act(() => main.querySelector("button").click());
    assert.deepEqual(run.mock.calls[0].arguments, [v1, "2026-12-20T00:30:00+08:00"]);
    render(changed, empty);
    assert.match(main.textContent, /預演中/);
    render(changed, result);
    await act(async () => pending.resolve());
    assert.equal(input.form.getAttribute("aria-busy"), "false");
    assertHidden(reason);
    render(ready);
    assertVisible();
    assert.equal(run.mock.callCount(), 1);
  });
}

for (const kind of ["stale", "conflict"]) {
  test(kind + " results follow the same version check and keep matching diagnostics", t => {
    const render = mount(t, t.mock.fn());
    const state = { ...result, kind, message: "請核對資料", currentVersion: 2 };
    render(newer, state);
    assertHidden(/版本.*不符/);
    render(ready, state);
    assertVisible();
    assert.match(main.textContent, /請核對資料/);
  });
}

test("unreadable policy hides counts even with a processing value and preserves preview denial", t => {
  const render = mount(t, t.mock.fn());
  render({ kind: "processing", value: policy, receiptId: "receipt" });
  assertHidden(/政策資料處理中/);
  render({ kind: "empty", message: "尚無政策" });
  assertHidden(/尚無政策/);
  render({ kind: "error", problem: { status: 503, code: "unavailable", detail: "", retryable: true, correlation_id: "ref" } });
  assertHidden(/unavailable.*ref/);
  render({ kind: "denied" }, { kind: "denied", correlationId: "preview-ref" });
  assert.match(main.textContent, /沒有權限執行政策預演.*preview-ref/);
});

test("matching result identifies the actual second policy version", t => {
  const render = mount(t, t.mock.fn());
  render(newer, { ...result, value: { ...result.value, policy_version: newer.value.policy_version } });
  assert.match(main.textContent, /預演政策版本company_pool_lapse:2/);
  assert.match(main.textContent, /評估人數137/);
});
