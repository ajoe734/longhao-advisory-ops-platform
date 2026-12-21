// node --test tests/modules/report_signature/ux5-signature-conflict.test.mjs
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

// Load the same component and 412 mapping as the screen, with one React runtime.
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.signature-test-"));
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
  valid_from: "2026-12-17T00:00:00Z", valid_until: "2026-12-20T00:00:00Z",
  channel_texts: [{ channel: "sms", body: "合成通路文案" }],
  audience_policy: { service_codes: ["SYNTHETIC"], required_entitlement_state: "active" },
};
function conflict(currentVersion = 5) {
  return failedState(new M07ApiError({
    status: 412, code: "version_conflict", current_version: currentVersion, detail: "版本衝突",
    correlation_id: crypto.randomUUID(), retryable: false,
  }), version);
}

function mount(t) {
  const app = createRoot(document.querySelector("main"));
  t.after(() => act(() => app.unmount()));
  const calls = { sign: 0, reload: 0 };
  const onConfirmSign = () => { calls.sign++; };
  const onReload = () => { calls.reload++; };
  function render(state, credential = signer) {
    act(() => app.render(createElement(SignatureConfirmation, { state, signer: credential, onConfirmSign, onReload })));
  }
  return { calls, render };
}
const button = label => [...document.querySelectorAll("button")].find(b => b.textContent.startsWith(label));
const confirm = () => button("確認簽署");

test("412 retains a signable snapshot but clicking confirm must not invoke the signer", t => {
  const { calls, render } = mount(t);
  const state = conflict();
  assert.equal(state.kind, "conflict");
  assert.equal(state.value, version);
  assert.ok(state.currentVersion > state.value.version);
  render(state);
  const sign = confirm();
  act(() => sign.click());
  assert.deepEqual({ disabled: sign.disabled, ...calls }, { disabled: true, sign: 0, reload: 0 });
});

const ready = (patch = {}) => ({ kind: "ready", value: { ...version, ...patch } });
const stale = { kind: "stale", value: version, message: "上次讀取結果可能已過期。" };
const review = () => document.querySelector('input[type="checkbox"]');
const reload = () => button("重載版本");

function press(target, key) {
  // jsdom does not implement the browser's keyboard-to-click default action.
  // Dispatch the zero-detail activation too, even on a now-disabled button.
  act(() => {
    target.focus();
    const init = { key, bubbles: true, cancelable: true };
    const activate = () => target.dispatchEvent(new window.MouseEvent("click", { ...init, detail: 0 }));
    const down = target.dispatchEvent(new window.KeyboardEvent("keydown", init));
    if (down && key === "Enter") activate();
    const up = target.dispatchEvent(new window.KeyboardEvent("keyup", init));
    if (down && up && key === " ") activate();
  });
}

function assertBlocked(calls, reason) {
  const sign = confirm();
  assert.ok(sign?.disabled);
  assert.match(sign.title, reason);
  assert.equal(document.getElementById(sign.getAttribute("aria-describedby"))?.textContent, sign.title);
  const before = calls.reload;
  act(() => sign.click());
  press(sign, "Enter");
  press(sign, " ");
  assert.deepEqual(calls, { sign: 0, reload: before });
}

for (const [state, role, reason] of [
  [conflict(), "alert", /版本衝突.*重載.*重新檢視/],
  [stale, "status", /過期.*重載.*重新檢視/],
]) {
  test(state.kind + " blocks mouse, Enter and Space even after focus, and only offers reload", t => {
    const { render, calls } = mount(t);
    render(ready());
    act(() => review().click());
    confirm().focus();
    assert.equal(document.activeElement, confirm());
    render(state);
    assertBlocked(calls, reason);
    const notice = reload().closest('[role="' + role + '"]');
    assert.ok(notice.textContent.includes(state.message));
    assert.match(notice.textContent, reason);
    assert.equal(review(), null);
    assert.equal(reload().disabled, false);
    press(reload(), "Enter");
    assert.deepEqual(calls, { sign: 0, reload: 1 });
    assertBlocked(calls, reason);
  });
}

test("failed reload, repeated 412, stale and an older ready response cannot release the conflict", t => {
  const { render, calls } = mount(t);
  render(conflict());
  act(() => reload().click());
  render({ kind: "loading" });
  assert.equal(confirm(), undefined);
  render(failedState(new M07ApiError({
    status: 503, code: "read_failed", detail: "讀取失敗", correlation_id: "synthetic-reload", retryable: true,
  })));
  assert.match(document.querySelector('[role="alert"]').textContent, /read_failed.*synthetic-reload/);
  assert.equal(confirm(), undefined);
  assert.equal(review(), null);
  act(() => reload().click());
  render(conflict(6));
  assertBlocked(calls, /版本衝突/);
  act(() => reload().click());
  render(stale);
  assertBlocked(calls, /過期/);
  act(() => reload().click());
  render(ready({ version: 5, version_number: 12 }));
  assertBlocked(calls, /版本衝突/);
  assert.equal(review(), null);
  assert.deepEqual(calls, { sign: 0, reload: 4 });
});

for (const previous of [conflict(), stale]) {
  test(previous.kind + " recovery requires reviewing the reloaded preview and a separate confirm", t => {
    const { render, calls } = mount(t);
    render(previous);
    act(() => reload().click());
    render({ kind: "loading" });
    const snapshot = ready({
      version: 5, report_content_sha256: "c".repeat(64), bundle_manifest_sha256: "d".repeat(64),
      channel_texts: [{ channel: "sms", body: "重新載入的合成文案" }],
      audience_policy: { service_codes: ["UPDATED"], required_entitlement_state: "active" },
    });
    render(snapshot);
    assert.equal(reload(), undefined);
    assertBlocked(calls, /重新檢視/);
    for (const text of [snapshot.value.report_content_sha256, snapshot.value.bundle_manifest_sha256,
      "重新載入的合成文案", "UPDATED", "簽署後自動發布"]) {
      assert.ok(document.body.textContent.includes(text), text);
    }
    assert.equal(document.body.textContent.includes(version.bundle_manifest_sha256), false);
    assert.match(review().labels[0].textContent, /重新檢視/);
    act(() => review().click());
    assert.equal(confirm().disabled, false);
    act(() => review().click());
    assertBlocked(calls, /重新檢視/);
    act(() => review().click());
    assert.deepEqual(calls, { sign: 0, reload: 1 });
    press(confirm(), " ");
    assert.deepEqual(calls, { sign: 1, reload: 1 });
  });
}

test("reinspection cannot follow a changed credential, a replaced preview or a new conflict", t => {
  const { render, calls } = mount(t);
  render(conflict());
  const snapshot = ready({ version: 5 });
  render(snapshot);
  act(() => review().click());
  const nextSigner = { ...signer, credentialId: crypto.randomUUID() };
  render(snapshot, nextSigner);
  assertBlocked(calls, /重新檢視/);
  act(() => review().click());
  render(ready({ version: 6, bundle_manifest_sha256: "f".repeat(64) }), nextSigner);
  assertBlocked(calls, /重新檢視/);
  act(() => review().click());
  render(conflict(7), nextSigner);
  assertBlocked(calls, /版本衝突/);
  assert.equal(review(), null);
});

test("ready with no action, unconfirmed qualification or unfinished review stays blocked before and after reload", t => {
  const { render, calls } = mount(t);
  for (const n of [4, 5]) {
    if (n === 5) {
      render(conflict());
      act(() => reload().click());
    }
    render(ready({ version: n, allowed_actions: ["record_report_review"] }));
    assertBlocked(calls, /不允許簽署/);
    assert.equal(review(), null);
    render(ready({ version: n }), { ...signer, qualificationStatus: "unknown" });
    assertBlocked(calls, /資格未確認/);
    assert.equal(review(), null);
    render(ready({ version: n, state: "in_review" }));
    assertBlocked(calls, /必要覆核/);
    assert.equal(review(), null);
  }
});

test("denied, processing, loading and empty never retain the sign control or preview", t => {
  const { render, calls } = mount(t);
  for (const state of [
    { kind: "denied" }, { kind: "processing", receiptId: "synthetic-receipt", value: version },
    { kind: "loading" }, { kind: "empty", message: "沒有版本" },
  ]) {
    render(ready());
    act(() => review().click());
    const old = confirm();
    render(state);
    assert.equal(confirm(), undefined);
    assert.equal(document.body.textContent.includes(version.report_content_sha256), false);
    act(() => old.click());
    assert.deepEqual(calls, { sign: 0, reload: 0 });
  }
});

test("a new edition of the same report requires review but has its own CAS version", t => {
  const { render, calls } = mount(t);
  render(conflict());
  act(() => reload().click());
  render(ready({ id: crypto.randomUUID(), version: 1, version_number: 3 }));
  assertBlocked(calls, /重新檢視/);
  assert.equal(reload(), undefined);
  act(() => review().click());
  assert.equal(confirm().disabled, false);
  assert.deepEqual(calls, { sign: 0, reload: 1 });
});

test("a conflict does not attach a previous report's review to an unrelated ready report", t => {
  const { render, calls } = mount(t);
  render(conflict());
  render(ready({ report_id: crypto.randomUUID(), id: crypto.randomUUID() }));
  assert.equal(review().checked, false);
  assert.doesNotMatch(review().labels[0].textContent, /重新檢視/);
  assertBlocked(calls, /已檢視/);
  act(() => review().click());
  assert.equal(confirm().disabled, false);
  assert.deepEqual(calls, { sign: 0, reload: 0 });
});

for (const key of ["click", "Enter", " "]) {
  test("normal ready accepts one explicit " + (key === " " ? "Space" : key), t => {
    const { render, calls } = mount(t);
    render(ready());
    assert.equal(review().checked, false);
    assertBlocked(calls, /已檢視/);
    act(() => review().click());
    assert.equal(confirm().disabled, false);
    assert.equal(confirm().hasAttribute("title"), false);
    if (key === "click") act(() => confirm().click());
    else press(confirm(), key);
    assert.deepEqual(calls, { sign: 1, reload: 0 });
  });
}
