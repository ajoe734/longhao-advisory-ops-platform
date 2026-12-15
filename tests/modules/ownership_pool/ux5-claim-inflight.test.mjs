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

// Resolve React from the same admin package as the real workbench.
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.pool-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: { entry: "src/features/ownership_pool/CompanyPoolWorkbench.tsx", formats: ["es"], fileName: () => "pool.mjs" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { CompanyPoolWorkbench } = await import(pathToFileURL(join(outDir, "pool.mjs")));

const first = {
  id: "entry-a", tenant_id: "tenant", customer_id: "customer-a", version: 3,
  state: "available", allowed_actions: ["claim_pool_customer"], claimed_by: null,
  entry_reason: "manual_release", paid_service_lapse_started_at: null, policy_version: "policy-1",
  created_at: "2026-12-12T02:20:00Z", updated_at: "2026-12-12T02:20:00Z", entered_at: "2026-12-12T02:20:00Z",
};
const due = "2027-01-02T10:30";

function mount(t, onClaim, entries = [first]) {
  const app = createRoot(document.querySelector("main"));
  t.after(() => act(() => app.unmount()));
  const render = value => act(() => {
    app.render(createElement(CompanyPoolWorkbench, { state: { kind: "ready", value }, onClaim, onReload: assert.fail }));
  });
  render(entries);
  return render;
}

function row(index = 0) {
  const tr = document.querySelectorAll("tbody tr")[index];
  const field = tr.querySelector("input");
  const button = tr.querySelector("button");
  const change = value => act(() => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, value);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
  });
  return { tr, field, button, change };
}

test("two clicks before React commits the disabled state submit one claim", async t => {
  const pending = Promise.withResolvers();
  const claim = t.mock.fn(() => pending.promise);
  mount(t, claim);
  const { button, change } = row();
  assert.ok(button.disabled);
  change(due);
  assert.ok(!button.disabled);
  act(() => {
    button.click();
    button.click();
  });
  assert.equal(claim.mock.callCount(), 1);
  assert.deepEqual(claim.mock.calls[0].arguments, [first, due]);
  await act(async () => pending.resolve());
});
