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
