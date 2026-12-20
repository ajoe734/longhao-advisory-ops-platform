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
const { window } = new JSDOM("<button id='outside'>其他工作</button><main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

// Bundle the actual UI-23 entry and its M11 dependencies without a dev server.
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.release-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { ownership: "src/features/ownership_pool/index.ts", operations: "src/screens/operations.tsx" },
      formats: ["es"], fileName: (_, name) => name + ".mjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"], output: { chunkFileNames: "[name]-[hash].mjs" } },
  },
});
const { MaintenanceTimeline, M11ApiError, failedState } = await import(pathToFileURL(join(outDir, "ownership.mjs")));
const { OwnershipTransfersScreen } = await import(pathToFileURL(join(outDir, "operations.mjs")));

const main = document.querySelector("main");
const outside = document.getElementById("outside");
const first = {
  id: "assignment-a", customer_id: "customer-a", tenant_id: "tenant-a", salesperson_id: "sales-a",
  version: 3, state: "active", reason_code: "handoff", allowed_actions: ["release_maintenance_owner"],
  created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
  valid_from: "2026-12-01T00:00:00Z", valid_until: null, source_pool_entry_id: null,
  commission_entitlement_granted: false,
};
const second = { ...first, id: "assignment-b", customer_id: "customer-b", salesperson_id: "sales-b", version: 7 };
const problem = {
  status: 503, code: "history_unavailable", correlation_id: "synthetic-read",
  detail: "private detail", retryable: true,
};
const ready = (row = first) => ({ kind: "ready", value: [row] });
const button = text => [...main.querySelectorAll("button")].find(b => b.textContent === text);
const release = () => button("釋出維護關係");

function rootFor(t) {
  const app = createRoot(main);
  t.after(() => act(() => app.unmount()));
  return app;
}

function timeline(t, onRelease, onReload = assert.fail) {
  const app = rootFor(t);
  return state => act(() => {
    app.render(state && createElement(MaintenanceTimeline, { state, onRelease, onReload }));
  });
}

test("two clicks before React commits submit only one pending release", async t => {
  const pending = Promise.withResolvers();
  const send = t.mock.fn(() => pending.promise);
  timeline(t, send)(ready());
  const action = release();
  act(() => {
    action.click();
    action.click();
  });
  assert.equal(send.mock.callCount(), 1);
  assert.deepEqual(send.mock.calls[0].arguments, [first.id, '"3"']);
  assert.ok(action.disabled);
  assert.match(main.querySelector('[role="status"]').textContent, /釋出.*處理中.*3/);
  await act(async () => pending.resolve());
  assert.ok(!release().disabled);
  assert.doesNotMatch(main.textContent, /處理中|釋出成功|已釋出/);
});

for (const state of [
  { kind: "stale", value: [first], message: "資料過期" },
  failedState(new M11ApiError({ ...problem, status: 412, current_version: 4 }), [first]),
]) {
  test(`${state.kind} only permits reloading, even with an old release grant`, t => {
    const send = t.mock.fn(), reload = t.mock.fn();
    timeline(t, send, reload)(state);
    assert.ok(release().disabled);
    act(() => release().click());
    const refresh = button(state.kind === "stale" ? "重新整理" : "重載與檢視差異");
    assert.equal(refresh.type, "button");
    act(() => refresh.click());
    assert.equal(reload.mock.callCount(), 1);
    assert.equal(send.mock.callCount(), 0);
  });
}

test("failed history read exposes a read-only retry and preserves the correlation reference", t => {
  const send = t.mock.fn(), reload = t.mock.fn();
  timeline(t, send, reload)(failedState(new M11ApiError(problem)));
  assert.match(main.querySelector('[role="alert"]').textContent, /history_unavailable.*synthetic-read/);
  assert.doesNotMatch(main.textContent, /private detail/);
  assert.equal(main.querySelectorAll("button").length, 1);
  assert.equal(button("重試").type, "button");
  act(() => button("重試").click());
  assert.equal(reload.mock.callCount(), 1);
  assert.equal(send.mock.callCount(), 0);
});
