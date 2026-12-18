// node --test tests/modules/publication/ux5-correction-inflight.test.mjs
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
const { window } = new JSDOM('<div id="root"></div>', { url: "https://synthetic.invalid/admin/" });
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.correction-inflight-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { workspace: "src/features/publication/CorrectionWorkspace.tsx", screen: "src/screens/research.tsx" },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] },
  },
});
const { CorrectionWorkspace } = require(join(outDir, "workspace.cjs"));
const { PublicationScreen } = require(join(outDir, "screen.cjs"));

const original = {
  id: crypto.randomUUID(), tenant_id: crypto.randomUUID(), report_version_id: crypto.randomUUID(),
  state: "published", version: 3, recipient_count: 17, valid_until: "2027-01-01T00:00:00Z",
  allowed_actions: ["link_publication_correction"],
};
const replacement = { ...original, id: crypto.randomUUID(), report_version_id: crypto.randomUUID(), allowed_actions: [] };
const ready = value => ({ kind: "ready", value });
const find = selector => document.querySelector(selector);
const field = () => find("#replacement-publication-id");
const reason = () => find("#correction-reason");
const lookup = () => find('form button[type="button"]');
const submit = () => find('form button[type="submit"]');
const click = button => act(() => button.click());

function dispatchSubmit() {
  const event = new window.Event("submit", { bubbles: true, cancelable: true });
  find("form").dispatchEvent(event);
  assert.ok(event.defaultPrevented);
}

function fill() {
  act(() => {
    for (const [input, value] of [[field(), " " + replacement.id + " "], [reason(), " correct "]]) {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
      input.dispatchEvent(new window.Event("input", { bubbles: true }));
    }
  });
}

function mount(t, onSubmit) {
  const app = createRoot(find("#root"));
  t.after(() => act(() => app.unmount()));
  const calls = [];
  const lookups = [];
  function render(source, result = ready(replacement)) {
    act(() => app.render(createElement(CorrectionWorkspace, {
      original: ready(source), replacement: result,
      onLookup: id => lookups.push(id),
      onReload: () => assert.fail("unexpected reload"),
      onSubmit: (...args) => {
        calls.push(args);
        return onSubmit(calls.length);
      },
    })));
  }
  function prepare(source) {
    render(source, null);
    fill();
    click(lookup());
    render(source, { kind: "loading" });
    render(source);
    assert.equal(submit().disabled, false);
  }
  prepare(original);
  return { app, calls, lookups, render, prepare };
}

test("two synthetic submits in one turn invoke the pending callback once", async t => {
  const pending = Promise.withResolvers();
  const { calls } = mount(t, () => pending.promise);
  act(() => {
    dispatchSubmit();
    dispatchSubmit();
  });
  assert.deepEqual({ invocations: calls.length, disabled: submit().disabled }, { invocations: 1, disabled: true });
  assert.match(find('form [role="status"]').textContent, /處理中/);
  await act(async () => pending.resolve());
  assert.equal(submit().disabled, false);
  assert.deepEqual(calls, [[replacement.id, replacement.report_version_id, "correct"]]);
});
