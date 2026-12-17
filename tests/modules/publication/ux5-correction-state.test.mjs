// node --test tests/modules/publication/ux5-correction-state.test.mjs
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

// Bundle the production component and error mapping with the renderer's React.
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.correction-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: { entry: "src/features/publication/index.ts", formats: ["cjs"], fileName: () => "m08.cjs" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { CorrectionWorkspace, M08ApiError, failedState } = require(join(outDir, "m08.cjs"));

const original = {
  id: crypto.randomUUID(), tenant_id: crypto.randomUUID(), report_version_id: crypto.randomUUID(),
  version: 3, state: "published", recipient_count: 17, valid_until: "2027-01-01T00:00:00Z",
  allowed_actions: ["link_publication_correction"],
};
const replacement = { ...original, id: crypto.randomUUID(), report_version_id: crypto.randomUUID(), allowed_actions: [] };
const ready = value => ({ kind: "ready", value });
const conflict = failedState(new M08ApiError({
  status: 412, code: "version_conflict", current_version: 5, detail: "版本衝突",
  correlation_id: "synthetic-conflict", retryable: false,
}), original);
const stale = { kind: "stale", value: original, message: "原發布資料已過期。" };
const revoked = ready({ ...original, allowed_actions: ["withdraw_publication"] });
const find = selector => document.querySelector(selector);
const field = () => find("#replacement-publication-id");
const reason = () => find("#correction-reason");
const lookup = () => find('form button[type="button"]');
const submit = () => find('form button[type="submit"]');
const click = element => act(() => element.click());

function enter(input, value) {
  act(() => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  });
}

function mount(t) {
  const app = createRoot(find("#root"));
  t.after(() => act(() => app.unmount()));
  const calls = { lookups: [], submits: [], reloads: 0 };
  const props = {
    onLookup: id => calls.lookups.push(id),
    onReload: () => { calls.reloads++; },
    onSubmit: (...args) => calls.submits.push(args),
  };
  function render(state, result = ready(replacement)) {
    act(() => app.render(createElement(CorrectionWorkspace, { ...props, original: state, replacement: result })));
  }
  render(ready(original), null);
  enter(field(), " " + replacement.id + " ");
  enter(reason(), " correct ");
  click(lookup());
  render(ready(original), { kind: "loading" });
  render(ready(original));
  assert.deepEqual(calls.lookups, [replacement.id]);
  assert.equal(submit().disabled, false);
  return { render, calls };
}

function attemptSubmit() {
  click(submit());
  const event = new window.Event("submit", { bubbles: true, cancelable: true });
  act(() => { find("form").dispatchEvent(event); });
  assert.equal(event.defaultPrevented, true);
}

for (const [label, state] of [["conflict", conflict], ["stale", stale], ["revoked action", revoked]]) {
  test(label + " blocks editing, lookup, click and synthetic submit despite the previous valid result", t => {
    const { render, calls } = mount(t);
    render(state);
    attemptSubmit();
    click(lookup());
    assert.deepEqual({
      disabled: [field(), reason(), lookup(), submit()].map(control => control.disabled),
      lookups: calls.lookups.length, submits: calls.submits.length,
    }, { disabled: [true, true, true, true], lookups: 1, submits: 0 });
    for (const fact of [original.id, original.report_version_id, "受眾人數：17", "狀態：published"]) {
      assert.ok(document.body.textContent.includes(fact), fact);
    }
    if (state.kind !== "ready") {
      assert.ok(find("aside").textContent.includes(state.message));
      click(find("aside button"));
      assert.equal(calls.reloads, 1);
    }
  });
}
