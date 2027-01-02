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
  signature_id: crypto.randomUUID(), version: 3, state: "published", recipient_count: 17, valid_until: "2027-01-01T00:00:00Z",
  allowed_actions: ["link_publication_correction"],
};
const replacement = { ...original, signature_id: crypto.randomUUID(), id: crypto.randomUUID(), report_version_id: crypto.randomUUID(), allowed_actions: [] };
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

test("replacement cannot reuse the original signature", t => {
  const { render, calls } = mount(t);
  render(ready(original), ready({ ...replacement, signature_id: original.signature_id }));
  assert.equal(submit().disabled, true);
  attemptSubmit();
  assert.equal(calls.submits.length, 0);
});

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

function assertBlocked(calls) {
  attemptSubmit();
  assert.equal(submit().disabled, true);
  assert.deepEqual(calls.submits, []);
}

const failure = failedState(new M08ApiError({
  status: 503, code: "read_failed", detail: "讀取失敗", correlation_id: "synthetic-reload", retryable: true,
}));
const updated = ready({ ...original, version: 5, state: "partially_failed" });

for (const state of [conflict, stale]) {
  test(state.kind + " survives failed and repeated reloads, preserving the draft but requiring a fresh lookup", t => {
    const { render, calls } = mount(t);
    render(state);
    click(find("aside button"));
    render({ kind: "loading" });
    assert.equal(find("form"), null);
    render(failure);
    assert.equal(find("form"), null);
    assert.match(find('[role="alert"]').textContent, /read_failed.*synthetic-reload/);
    const retry = find("button");
    assert.ok(retry, "a retryable read error must offer reload");
    click(retry);
    render(state);
    assertBlocked(calls);
    click(find("aside button"));
    assert.equal(calls.reloads, 3);
    render(updated);
    assert.equal(field().value.trim(), replacement.id);
    assert.equal(reason().value.trim(), "correct");
    assert.match(document.body.textContent, /狀態：partially_failed/);
    assert.equal(document.body.textContent.includes(replacement.report_version_id), false);
    assertBlocked(calls);
    click(lookup());
    assert.deepEqual(calls.lookups, [replacement.id, replacement.id]);
    assertBlocked(calls); // The parent still holds the previous result.
    render(updated, { kind: "loading" });
    assertBlocked(calls);
    render(updated, failure);
    assertBlocked(calls);
    click(lookup());
    const fresh = { ...replacement, report_version_id: crypto.randomUUID() };
    render(updated, ready(fresh));
    assert.ok(document.body.textContent.includes(fresh.report_version_id));
    assert.deepEqual(calls.submits, []);
    click(submit());
    assert.deepEqual(calls.submits, [[fresh.id, fresh.report_version_id, "correct"]]);
  });
}

test("a second conflict cannot be cleared by a stale snapshot or an older ready response", t => {
  const { render, calls } = mount(t);
  render(conflict);
  render({ ...conflict, currentVersion: 6 });
  render(stale);
  render(updated);
  assertBlocked(calls);
  assert.equal(lookup().disabled, true);
  click(find("aside button"));
  render(ready({ ...original, version: 6 }));
  assert.equal(lookup().disabled, false);
  assertBlocked(calls);
});

test("same-version stale recovery cannot reuse the previous response even after pressing lookup", t => {
  const { render, calls } = mount(t);
  render(stale);
  click(find("aside button"));
  render(ready(original));
  assertBlocked(calls);
  click(lookup());
  assertBlocked(calls);
  render(ready(original), { kind: "loading" });
  render(ready(original), ready(replacement));
  click(submit());
  assert.deepEqual(calls.submits, [[replacement.id, replacement.report_version_id, "correct"]]);
});

test("a failed, denied or stale replacement invalidates the old lookup, even if the parent restores its cache", t => {
  const { render, calls } = mount(t);
  for (const failed of [failure, { kind: "denied" }, { ...stale, value: replacement }]) {
    render(ready(original), failed);
    assertBlocked(calls);
    render(ready(original));
    assertBlocked(calls);
    click(lookup());
    render(ready(original), { kind: "loading" });
    render(ready(original), ready({ ...replacement }));
    assert.equal(submit().disabled, false);
  }
});

test("restoring the action or advancing the original version invalidates even a late matching result", t => {
  const { render, calls } = mount(t);
  render(revoked);
  render(ready(original), ready({ ...replacement }));
  assertBlocked(calls);
  click(lookup());
  render(ready(original), ready({ ...replacement }));
  assert.equal(submit().disabled, false);
  render(updated);
  assertBlocked(calls);
  click(lookup());
  render(updated, { kind: "loading" });
  render(stale, { kind: "loading" });
  render(updated, ready({ ...replacement }));
  assertBlocked(calls);
});

test("only the requested, published replacement can supply the IDs and the trimmed reason", t => {
  const { render, calls } = mount(t);
  enter(reason(), "   ");
  assertBlocked(calls);
  enter(reason(), "  revised  ");
  const next = { ...replacement, id: crypto.randomUUID(), report_version_id: crypto.randomUUID() };
  enter(field(), next.id);
  assertBlocked(calls);
  enter(field(), replacement.id);
  assert.equal(submit().disabled, false);
  enter(field(), original.id);
  click(lookup());
  render(ready(original), ready(original));
  assertBlocked(calls);
  enter(field(), next.id);
  click(lookup());
  render(ready(original), ready({ ...next, state: "withdrawn" }));
  assertBlocked(calls);
  click(lookup());
  render(ready(original), ready({ ...next, tenant_id: crypto.randomUUID() }));
  assertBlocked(calls);
  click(lookup());
  render(ready(original), ready(next));
  click(submit());
  assert.deepEqual(calls.submits, [[next.id, next.report_version_id, "revised"]]);
});

test("denied, empty and processing originals have no form or actionable replacement", t => {
  const { render, calls } = mount(t);
  for (const state of [{ kind: "processing", receiptId: "reference" }, { kind: "empty", message: "查無發布" }, { kind: "denied" }]) {
    render(state);
    assert.equal(find("form"), null);
    assert.equal(find("button"), null);
    assert.equal(document.body.textContent.includes(replacement.report_version_id), false);
  }
  assert.deepEqual(calls.submits, []);
});
