// node --test tests/modules/report_signature/ux5-signature-initial-consent.test.mjs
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
const outDir = await mkdtemp(join(root, "node_modules/.signature-consent-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: { entry: "src/features/report_signature/index.ts", formats: ["cjs"], fileName: () => "m07.cjs" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { SignatureConfirmation } = require(join(outDir, "m07.cjs"));

const signer = { signerDisplayName: "合成分析師", credentialId: crypto.randomUUID(), qualificationStatus: "qualified" };
const version = {
  tenant_id: crypto.randomUUID(), report_id: crypto.randomUUID(), id: crypto.randomUUID(),
  version: 4, version_number: 2, state: "ready_to_sign", allowed_actions: ["request_analyst_signature"],
  report_content_sha256: "a".repeat(64), bundle_manifest_sha256: "b".repeat(64),
  valid_from: "2026-12-20T00:00:00Z", valid_until: "2027-01-01T00:00:00Z",
  required_review_ids: [crypto.randomUUID()],
  channel_texts: [{ channel: "sms", body: "合成通路文案", body_sha256: "c".repeat(64), recommendation_version_ids: [crypto.randomUUID()] }],
  audience_policy: { audience_policy_sha256: "d".repeat(64), service_codes: ["SYNTHETIC"], required_entitlement_state: "active" },
};
const confirm = () => document.querySelector(".m07-panel > button");

const review = () => document.querySelector('input[type="checkbox"]');

function mount(t, onConfirmSign = t.mock.fn()) {
  const app = createRoot(document.querySelector("main"));
  t.after(() => act(() => app.unmount()));
  const state = { kind: "ready", value: structuredClone(version) };
  const credential = { ...signer };
  function render() {
    act(() => app.render(createElement(SignatureConfirmation, {
      state, signer: credential, onConfirmSign, onReload: () => assert.fail("unexpected reload"),
    })));
  }
  render();
  return { state, credential, render, calls: () => onConfirmSign.mock.callCount() };
}

test("first ready preview requires explicit review before signing", t => {
  const { calls } = mount(t);
  act(() => confirm().click());
  assert.deepEqual({ checked: review()?.checked, disabled: confirm().disabled, calls: calls() },
    { checked: false, disabled: true, calls: 0 });
  assert.match(review().labels[0].textContent, /已檢視.*內容.*通路.*受眾/);
  act(() => review().click());
  assert.equal(calls(), 0);
  act(() => confirm().click());
  assert.equal(calls(), 1);
});

for (const [field, change] of [
  ["tenant", v => { v.tenant_id = crypto.randomUUID(); }],
  ["report", v => { v.report_id = crypto.randomUUID(); }],
  ["version ID", v => { v.id = crypto.randomUUID(); }],
  ["edition", v => { v.version_number++; }],
  ["CAS version", v => { v.version++; }],
  ["report digest", v => { v.report_content_sha256 = "e".repeat(64); }],
  ["bundle digest", v => { v.bundle_manifest_sha256 = "f".repeat(64); }],
  ["validity", v => { v.valid_until = "2027-02-01T00:00:00Z"; }],
  ["channel", v => { v.channel_texts[0].channel = "line"; }],
  ["channel text", v => { v.channel_texts[0].body = "更新文案"; }],
  ["channel digest", v => { v.channel_texts[0].body_sha256 = "0".repeat(64); }],
  ["recommendation", v => { v.channel_texts[0].recommendation_version_ids[0] = crypto.randomUUID(); }],
  ["service scope", v => { v.audience_policy.service_codes.push("OTHER"); }],
  ["policy digest", v => { v.audience_policy.audience_policy_sha256 = "1".repeat(64); }],
  ["required review", v => { v.required_review_ids[0] = crypto.randomUUID(); }],
  ["credential", (_, s) => { s.credentialId = crypto.randomUUID(); }],
  ["signer", (_, s) => { s.signerDisplayName = "另一位合成分析師"; }],
]) {
  test("in-place change invalidates consent for " + field, t => {
    const { state, credential, render, calls } = mount(t);
    act(() => review().click());
    render();
    assert.equal(confirm().disabled, false);
    change(state.value, credential);
    // Also exercise activation before React has rendered the mutation.
    act(() => confirm().click());
    assert.equal(calls(), 0);
    render();
    assert.equal(review().checked, false);
    assert.equal(confirm().disabled, true);
    act(() => confirm().click());
    assert.equal(calls(), 0);
    act(() => review().click());
    act(() => confirm().click());
    assert.equal(calls(), 1);
  });
}

for (const [field, block] of [
  ["qualification", (_, s) => { s.qualificationStatus = "unknown"; }],
  ["permission", v => { v.allowed_actions.length = 0; }],
  ["review state", v => { v.state = "in_review"; }],
]) {
  test("restoring " + field + " cannot restore consent", t => {
    const { state, credential, render, calls } = mount(t);
    const old = review();
    act(() => old.click());
    block(state.value, credential);
    render();
    assert.equal(review(), null);
    assert.equal(confirm().disabled, true);
    act(() => { old.click(); confirm().click(); });
    Object.assign(state.value, structuredClone(version));
    Object.assign(credential, signer);
    render();
    assert.equal(review().checked, false);
    assert.equal(confirm().disabled, true);
    act(() => confirm().click());
    assert.equal(calls(), 0);
  });
}

// jsdom requires an explicit zero-detail click for keyboard activation.
function press(target, key) {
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

test("Space toggles review separately from signing and pending locks both controls", async t => {
  const pending = Promise.withResolvers();
  const { calls, state, render } = mount(t, t.mock.fn(() => pending.promise));
  press(confirm(), "Enter");
  press(confirm(), " ");
  assert.equal(calls(), 0);
  press(review(), " ");
  assert.equal(review().checked, true);
  assert.equal(calls(), 0);
  press(review(), " ");
  assert.equal(confirm().disabled, true);
  press(review(), " ");
  press(confirm(), "Enter");
  assert.ok(review().disabled && confirm().disabled);
  assert.equal(confirm().getAttribute("aria-busy"), "true");
  state.value.channel_texts[0].body = "等待時更新";
  render();
  assert.equal(review().checked, false);
  assert.ok(review().disabled && confirm().disabled);
  act(() => review().click());
  press(confirm(), " ");
  assert.equal(calls(), 1);
  await act(async () => pending.reject(new Error("old preview")));
  assert.equal(document.querySelector('[role="alert"]'), null);
  assert.equal(review().disabled, false);
  assert.equal(review().checked, false);
  assert.equal(confirm().disabled, true);
  assert.equal(calls(), 1);
});
