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

function mount(t, onConfirmSign) {
  const app = createRoot(document.querySelector("main"));
  t.after(() => act(() => app.unmount()));
  const props = { state: ready, signer, onConfirmSign, onReload: () => assert.fail("unexpected reload") };
  function render(changes = {}) {
    act(() => app.render(createElement(SignatureConfirmation, { ...props, ...changes })));
  }
  render();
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
