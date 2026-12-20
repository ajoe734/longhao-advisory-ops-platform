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

// Exercise the component and the screen's actual async callback without a server.
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.preview-inflight-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { preview: "src/features/ownership_pool/PolicyPreview.tsx", operations: "src/screens/operations.tsx" },
      formats: ["es"], fileName: (_, name) => name + ".mjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"], output: { chunkFileNames: "[name]-[hash].mjs" } },
  },
});
const { PolicyPreview } = await import(pathToFileURL(join(outDir, "preview.mjs")));
const { CompanyPoolScreen } = await import(pathToFileURL(join(outDir, "operations.mjs")));
const main = document.querySelector("main");
const policy = { policy_version: "company_pool_lapse:1", approval_status: "approved", lapse_days: 7, departure_immediate: true };
const ready = { kind: "ready", value: policy };
const first = "2026-12-20T00:30:47";
const later = "2026-12-21T08:15";
const field = () => main.querySelector('input[type="datetime-local"]');
const button = () => main.querySelector('button[type="submit"]');
const version = () => main.querySelector("input[readonly]").value;

function mount(t) {
  const app = createRoot(main);
  t.after(() => act(() => app.unmount()));
  return app;
}

function preview(t, onPreview) {
  const app = mount(t);
  const render = (policyState = ready) => act(() => app.render(createElement(PolicyPreview, {
    policyState, state: { kind: "empty", message: "尚未試算" }, onPreview,
  })));
  render();
  enter(first);
  return { render, remove: () => act(() => app.render(null)) };
}

function enter(value) {
  act(() => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field(), value);
    field().dispatchEvent(new window.Event("input", { bubbles: true }));
  });
}

function submitDirectly() {
  const event = new window.Event("submit", { bubbles: true, cancelable: true });
  field().form.dispatchEvent(event);
  assert.ok(event.defaultPrevented);
}

for (const [name, submit] of [["form submits", submitDirectly], ["clicks", () => button().click()]]) {
  test("two " + name + " before React commits the disabled state start one preview", async t => {
    const pending = Promise.withResolvers();
    const run = t.mock.fn(() => pending.promise);
    preview(t, run);
    act(() => { submit(); submit(); });
    assert.equal(run.mock.callCount(), 1);
    assert.deepEqual(run.mock.calls[0].arguments, [policy.policy_version, first + "+08:00"]);
    assert.ok(field().disabled && button().disabled);
    assert.equal(field().form.getAttribute("aria-busy"), "true");
    assert.doesNotMatch(main.textContent, /尚未試算/);
    act(submitDirectly);
    await act(async () => pending.resolve());
    assert.equal(run.mock.callCount(), 1);
    assert.ok(!field().disabled && !button().disabled);
    assert.equal(field().form.getAttribute("aria-busy"), "false");
    assert.equal(main.querySelector('[role="status"]'), null);
  });
}

test("pending preview retains the submitted version and Taipei time through edits and policy refresh", async t => {
  const pending = Promise.withResolvers();
  const run = t.mock.fn(async () => {});
  run.mock.mockImplementationOnce(() => pending.promise);
  const { render } = preview(t, run);
  const initialValue = field().value; // datetime-local can normalize whole seconds to .000.
  act(() => button().click());
  assert.equal(button().disabled, true);
  enter(later);
  const newer = { ...policy, policy_version: "company_pool_lapse:2" };
  render({ kind: "ready", value: newer });
  act(submitDirectly);
  assert.equal(version(), policy.policy_version);
  assert.equal(field().value, initialValue);
  const status = main.querySelector('[role="status"]').textContent;
  assert.match(status, /預演中/);
  assert.ok(status.includes(policy.policy_version) && status.includes(first + "+08:00"));
  await act(async () => pending.resolve());
  assert.equal(run.mock.callCount(), 1);
  assert.equal(version(), newer.policy_version);
  assert.equal(field().value, initialValue);
  enter(later);
  await act(async () => button().click());
  assert.deepEqual(run.mock.calls[1].arguments, [newer.policy_version, later + ":00+08:00"]);
});

test("a rejected callback lets the user correct the time and submit explicitly", async t => {
  const pending = Promise.withResolvers();
  const run = t.mock.fn(async () => {});
  run.mock.mockImplementationOnce(() => pending.promise);
  preview(t, run);
  const initialValue = field().value;
  act(submitDirectly);
  await act(async () => pending.reject(new Error("private detail")));
  assert.equal(run.mock.callCount(), 1);
  assert.match(main.querySelector('[role="alert"]').textContent, /預演/);
  assert.doesNotMatch(main.textContent, /private detail|預演中|成功/);
  assert.equal(field().value, initialValue);
  assert.ok(!field().disabled && !button().disabled);
  enter(later);
  await act(async () => button().click());
  assert.equal(run.mock.callCount(), 2);
  assert.deepEqual(run.mock.calls[1].arguments, [policy.policy_version, later + ":00+08:00"]);
  assert.equal(main.querySelector('[role="alert"]'), null);
});

test("losing policy access hides the submitted version and keeps submission blocked after settlement", async t => {
  const pending = Promise.withResolvers();
  const run = t.mock.fn(() => pending.promise);
  const { render } = preview(t, run);
  act(submitDirectly);
  render({ kind: "denied" });
  assert.equal(version(), "");
  assert.ok(!main.textContent.includes(policy.policy_version));
  act(submitDirectly);
  await act(async () => pending.resolve());
  assert.ok(button().disabled);
  act(submitDirectly);
  assert.equal(run.mock.callCount(), 1);
  assert.match(main.textContent, /沒有權限讀取/);
});

test("late rejection after unmount cannot release or report an error on a new preview", async t => {
  const old = Promise.withResolvers(), current = Promise.withResolvers();
  const run = t.mock.fn(() => current.promise);
  run.mock.mockImplementationOnce(() => old.promise);
  const { remove, render } = preview(t, run);
  act(submitDirectly);
  remove();
  render();
  assert.equal(field().value, "");
  enter(later);
  act(submitDirectly);
  await act(async () => old.reject(new Error("old request")));
  assert.ok(button().disabled && field().disabled);
  assert.equal(field().value, later);
  assert.equal(main.querySelector('[role="alert"]'), null);
  act(submitDirectly);
  await act(async () => current.resolve());
  assert.equal(run.mock.callCount(), 2);
  assert.equal(button().disabled, false);
});

test("CompanyPoolScreen sends one dry run while waiting and preserves the supervisor's 403", async t => {
  const app = mount(t);
  const response = Promise.withResolvers();
  const posts = [];
  const fetcher = async (url, init) => {
    if (url === "/api/v1/ownership/company-pool?limit=50") return Response.json({ items: [], next_cursor: null });
    if (url === "/api/v1/ownership/company-pool-policies/current") return Response.json(policy);
    posts.push({ url, init });
    return response.promise;
  };
  await act(async () => app.render(createElement(CompanyPoolScreen, {
    fetcher, identity: { roles: ["sales_supervisor"] }, search: "",
  })));
  enter(first);
  act(() => { button().click(); field().form.requestSubmit(); });
  assert.equal(posts.length, 1);
  assert.ok(button().disabled && field().disabled);
  const [{ url, init }] = posts;
  assert.equal(url, "/api/v1/ownership/pool-evaluations");
  assert.equal(init.method, "POST");
  assert.match(init.headers["Idempotency-Key"], /^evaluate_company_pool:/);
  assert.deepEqual(JSON.parse(init.body), { policy_version: policy.policy_version, as_of: first + "+08:00", dry_run: true });
  await act(async () => response.resolve(Response.json({ status: 403, correlation_id: "denied-1" }, { status: 403 })));
  assert.match(main.textContent, /沒有權限執行政策預演.*denied-1/);
  assert.doesNotMatch(main.textContent, /預演中/);
  assert.ok(!button().disabled && !field().disabled);
  assert.equal(posts.length, 1);
});
