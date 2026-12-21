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
  channel_texts: [{ channel: "sms", body: "合成通路文案" }],
  audience_policy: { service_codes: ["SYNTHETIC"], required_entitlement_state: "active" },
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
