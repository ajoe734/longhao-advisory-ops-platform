// node --test tests/modules/report_signature/ux5-signature-confirm-inflight.test.mjs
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
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.signature-inflight-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: { entry: "src/features/report_signature/index.ts", formats: ["cjs"], fileName: () => "m07.cjs" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { SignatureConfirmation, M07ApiError, failedState } = require(join(outDir, "m07.cjs"));

const signer = { signerDisplayName: "合成分析師", credentialId: crypto.randomUUID(), qualificationStatus: "qualified" };
const version = {
  tenant_id: crypto.randomUUID(), report_id: crypto.randomUUID(), id: crypto.randomUUID(),
  version: 4, version_number: 2, state: "ready_to_sign", allowed_actions: ["request_analyst_signature"],
  report_content_sha256: "a".repeat(64), bundle_manifest_sha256: "b".repeat(64),
  valid_from: "2026-12-20T00:00:00Z", valid_until: "2027-01-01T00:00:00Z",
  channel_texts: [{ channel: "sms", body: "合成通路文案" }],
  audience_policy: { service_codes: ["SYNTHETIC"], required_entitlement_state: "active" },
};
const ready = { kind: "ready", value: version };
const confirm = () => document.querySelector(".m07-panel > button");

function acceptPreview() {
  const review = document.querySelector('input[type="checkbox"]');
  assert.equal(review.checked, false);
  assert.equal(confirm().disabled, true);
  act(() => review.click());
  assert.equal(confirm().disabled, false);
}

function mount(t, onConfirmSign) {
  const app = createRoot(document.querySelector("main"));
  t.after(() => act(() => app.unmount()));
  const props = { state: ready, signer, onConfirmSign, onReload: () => assert.fail("unexpected reload") };
  function render(changes = {}) {
    act(() => app.render(createElement(SignatureConfirmation, { ...props, ...changes })));
  }
  render();
  acceptPreview();
  return render;
}

test("two clicks in the same turn invoke the callback once until it settles", async t => {
  const pending = Promise.withResolvers();
  const sign = t.mock.fn(() => pending.promise);
  mount(t, sign);
  const button = confirm();
  act(() => { button.click(); button.click(); });
  assert.deepEqual({ callbacks_before_first_settles: sign.mock.callCount(), disabled: button.disabled },
    { callbacks_before_first_settles: 1, disabled: true });
  assert.equal(button.getAttribute("aria-busy"), "true");
  const status = document.getElementById(button.getAttribute("aria-describedby"));
  assert.equal(status.getAttribute("role"), "status");
  assert.match(status.textContent, /簽署.*送出中/);
  await act(async () => pending.resolve());
  assert.equal(confirm().disabled, false);
  assert.doesNotMatch(document.body.textContent, /送出中|簽署成功|已發布/);
  assert.equal(sign.mock.callCount(), 1);
  assert.deepEqual(sign.mock.calls[0].arguments, []);
});

// jsdom does not turn keyboard events into clicks. Supply the zero-detail
// activation as well, including attempts made after the button is disabled.
function press(button, key) {
  button.focus();
  const init = { key, bubbles: true, cancelable: true };
  const activate = () => button.dispatchEvent(new window.MouseEvent("click", { ...init, detail: 0 }));
  const down = button.dispatchEvent(new window.KeyboardEvent("keydown", init));
  if (down && key === "Enter") activate();
  const up = button.dispatchEvent(new window.KeyboardEvent("keyup", init));
  if (down && up && key === " ") activate();
}

for (const key of ["Enter", " "]) {
  test((key === " " ? "Space" : key) + " shares the guard with reentrant clicks and key repeats", async t => {
    const pending = Promise.withResolvers();
    let calls = 0;
    mount(t, () => {
      if (++calls === 1) confirm().click(); // Reenter before the callback returns its promise.
      return pending.promise;
    });
    act(() => { press(confirm(), key); press(confirm(), key); });
    assert.equal(confirm().disabled, true);
    act(() => { confirm().click(); press(confirm(), key); });
    assert.equal(calls, 1);
    await act(async () => pending.resolve());
    assert.equal(confirm().disabled, false);
    assert.equal(calls, 1);
  });
}

for (const outcome of ["resolve", "reject", "sync", "throw"]) {
  test(outcome + " releases the guard and requires another explicit confirmation", async t => {
    const pending = Promise.withResolvers();
    const failure = new Error("synthetic private detail");
    let calls = 0;
    mount(t, () => {
      if (++calls > 1 || outcome === "sync") return;
      if (outcome === "throw") throw failure;
      return pending.promise;
    });
    await act(async () => { confirm().click(); confirm().click(); });
    if (outcome === "resolve" || outcome === "reject") {
      assert.equal(confirm().disabled, true);
      await act(async () => {
        if (outcome === "resolve") pending.resolve();
        else pending.reject(failure);
      });
    }
    assert.equal(calls, 1);
    assert.equal(confirm().disabled, false);
    assert.notEqual(confirm().getAttribute("aria-busy"), "true");
    assert.doesNotMatch(document.body.textContent, /送出中|synthetic private detail|簽署成功|已發布/);
    if (outcome === "reject" || outcome === "throw") {
      assert.match(document.querySelector('[role="alert"]').textContent, /查詢原筆/);
    }
    await act(async () => confirm().click());
    assert.equal(calls, 2);
    assert.equal(document.querySelector('[role="alert"]'), null);
  });
}

test("a replacement callback, signer or preview cannot restart a pending confirmation", async t => {
  const pending = Promise.withResolvers();
  const first = t.mock.fn(() => pending.promise);
  const next = t.mock.fn();
  const render = mount(t, first);
  act(() => confirm().click());
  const updated = { ...version, version: 5, bundle_manifest_sha256: "c".repeat(64) };
  const otherSigner = { ...signer, credentialId: crypto.randomUUID() };
  for (const changes of [
    {}, { state: { ...ready } }, { signer: otherSigner }, { state: { kind: "loading" } },
    { state: { kind: "ready", value: updated }, signer: otherSigner },
  ]) {
    render({ ...changes, onConfirmSign: next });
    if (changes.state?.kind === "loading") {
      assert.equal(confirm(), null);
      continue;
    }
    assert.equal(confirm().disabled, true);
    assert.match(document.body.textContent, /簽署.*送出中/);
    act(() => { confirm().click(); press(confirm(), "Enter"); });
  }
  assert.ok(document.body.textContent.includes(updated.bundle_manifest_sha256));
  assert.ok(document.body.textContent.includes(otherSigner.credentialId));
  await act(async () => pending.reject(new Error("old preview")));
  assert.equal(document.querySelector('[role="alert"]'), null);
  assert.equal(first.mock.callCount(), 1);
  assert.equal(next.mock.callCount(), 0);
  acceptPreview();
  await act(async () => confirm().click());
  assert.equal(next.mock.callCount(), 1);
});

test("late rejection after remount cannot clear a newer pending confirmation", async t => {
  const old = Promise.withResolvers();
  const current = Promise.withResolvers();
  const next = t.mock.fn(() => current.promise);
  const render = mount(t, () => old.promise);
  act(() => confirm().click());
  render({ key: "new-mount", onConfirmSign: next });
  acceptPreview();
  act(() => confirm().click());
  assert.equal(next.mock.callCount(), 1);
  await act(async () => old.reject(new Error("old operation")));
  assert.equal(document.querySelector('[role="alert"]'), null);
  assert.equal(confirm().disabled, true);
  assert.match(document.body.textContent, /簽署.*送出中/);
  act(() => confirm().click());
  assert.equal(next.mock.callCount(), 1);
  await act(async () => current.resolve());
  assert.equal(confirm().disabled, false);
});

function assertBlocked(reason) {
  const button = confirm();
  assert.equal(button.disabled, true);
  assert.match(document.getElementById(button.getAttribute("aria-describedby")).textContent, reason);
  act(() => { button.click(); press(button, "Enter"); press(button, " "); });
}

for (const [change, reason] of [
  [{ signer: { ...signer, qualificationStatus: "unknown" } }, /資格未確認/],
  [{ state: { kind: "ready", value: { ...version, allowed_actions: [] } } }, /不允許簽署/],
]) {
  test("settlement cannot override the current block " + reason, async t => {
    const pending = Promise.withResolvers();
    const sign = t.mock.fn(() => pending.promise);
    const render = mount(t, sign);
    render(change);
    assertBlocked(reason);
    assert.equal(sign.mock.callCount(), 0);
    render();
    acceptPreview();
    act(() => confirm().click());
    render(change);
    assertBlocked(reason);
    render();
    assert.equal(confirm().disabled, true);
    act(() => confirm().click());
    render(change);
    await act(async () => pending.resolve());
    assert.doesNotMatch(document.body.textContent, /送出中/);
    assertBlocked(reason);
    assert.equal(sign.mock.callCount(), 1);
  });
}

test("412 during confirmation preserves reload and reinspection gates after rejection", async t => {
  const first = Promise.withResolvers();
  const second = Promise.withResolvers();
  const sign = t.mock.fn(() => first.promise);
  const reload = t.mock.fn();
  const render = mount(t, sign);
  act(() => confirm().click());
  const error = new M07ApiError({
    status: 412, code: "version_conflict", current_version: 5, detail: "版本衝突",
    correlation_id: crypto.randomUUID(), retryable: false,
  });
  render({ state: failedState(error, version), onReload: reload });
  const retry = document.querySelector('[role="alert"] button');
  assertBlocked(/版本衝突/);
  assert.equal(retry.disabled, true);
  act(() => retry.click());
  assert.equal(reload.mock.callCount(), 0);
  await act(async () => first.reject(error));
  assertBlocked(/版本衝突/);
  assert.equal(retry.disabled, false);
  act(() => retry.click());
  assert.equal(reload.mock.callCount(), 1);
  render();
  assertBlocked(/版本衝突/);
  assert.equal(sign.mock.callCount(), 1);
  const next = t.mock.fn(() => second.promise);
  render({ state: { kind: "ready", value: { ...version, version: 5 } }, onConfirmSign: next });
  assertBlocked(/重新檢視/);
  const review = document.querySelector('input[type="checkbox"]');
  act(() => review.click());
  assert.equal(next.mock.callCount(), 0);
  act(() => confirm().click());
  assert.ok(review.disabled && confirm().disabled);
  act(() => { review.click(); confirm().click(); });
  assert.equal(review.checked, true);
  await act(async () => second.resolve());
  assert.equal(review.disabled, false);
  assert.equal(next.mock.callCount(), 1);
});

test("an error reload waits for settlement and a processing receipt never enables confirmation", async t => {
  const pending = Promise.withResolvers();
  const sign = t.mock.fn(() => pending.promise);
  const reload = t.mock.fn();
  const render = mount(t, sign);
  act(() => confirm().click());
  render({ state: failedState(new Error("synthetic read failure")), onReload: reload });
  const retry = document.querySelector('[role="alert"] button');
  assert.equal(retry.disabled, true);
  act(() => retry.click());
  assert.equal(reload.mock.callCount(), 0);
  render({ state: { kind: "processing", receiptId: "synthetic-receipt" } });
  await act(async () => pending.resolve());
  assert.match(document.querySelector('[role="status"]').textContent, /處理中.*synthetic-receipt/);
  assert.equal(confirm(), null);
  assert.equal(sign.mock.callCount(), 1);
});
