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
    lib: {
      entry: { pool: "src/features/ownership_pool/CompanyPoolWorkbench.tsx", operations: "src/screens/operations.tsx" },
      formats: ["es"], fileName: (_, name) => name + ".mjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"], output: { chunkFileNames: "[name]-[hash].mjs" } },
  },
});
const { CompanyPoolWorkbench } = await import(pathToFileURL(join(outDir, "pool.mjs")));
const { CompanyPoolScreen } = await import(pathToFileURL(join(outDir, "operations.mjs")));

const first = {
  id: "entry-a", tenant_id: "tenant", customer_id: "customer-a", version: 3,
  state: "available", allowed_actions: ["claim_pool_customer"], claimed_by: null,
  entry_reason: "manual_release", paid_service_lapse_started_at: null, policy_version: "policy-1",
  created_at: "2026-12-12T02:20:00Z", updated_at: "2026-12-12T02:20:00Z", entered_at: "2026-12-12T02:20:00Z",
};
const second = { ...first, id: "entry-b", customer_id: "customer-b", version: 8 };
const due = "2027-01-02T10:30";
const later = "2027-01-03T11:00";

function rootFor(t) {
  const app = createRoot(document.querySelector("main"));
  t.after(() => act(() => app.unmount()));
  return app;
}

function mount(t, onClaim, entries = [first]) {
  const app = rootFor(t);
  const render = (value, kind = "ready") => act(() => {
    app.render(createElement(CompanyPoolWorkbench, { state: { kind, value }, onClaim, onReload: assert.fail }));
  });
  render(entries);
  return { render, remove: () => act(() => app.render(null)) };
}

function row(index = 0) {
  const tr = document.querySelectorAll("tbody tr")[index];
  const field = tr.querySelector("input");
  const button = tr.querySelector("button");
  const change = value => act(() => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, value);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
  });
  return { tr, field, button, change, click: () => act(() => button.click()) };
}

test("two clicks before React commits the disabled state submit one claim", async t => {
  const pending = Promise.withResolvers();
  const claim = t.mock.fn(() => pending.promise);
  mount(t, claim);
  const { tr, field, button, change, click } = row();
  assert.ok(button.disabled);
  change(due);
  assert.ok(!button.disabled);
  act(() => {
    button.click();
    button.click();
  });
  assert.equal(claim.mock.callCount(), 1);
  assert.ok(field.disabled && button.disabled);
  assert.match(tr.querySelector('[role="status"]').textContent, /認領處理中.*版本 3/);
  change(later);
  click();
  assert.equal(field.value, due);
  assert.equal(claim.mock.callCount(), 1);
  assert.deepEqual(claim.mock.calls[0].arguments, [first, due]);
  await act(async () => pending.resolve());
  assert.ok(!field.disabled && !button.disabled);
  assert.equal(field.value, due);
  assert.equal(tr.querySelector('[role="status"]'), null);
  assert.doesNotMatch(tr.textContent, /已認領|認領成功|已收款|付款成功|已成交|獎金/);
});

test("independent claims survive reordering, removal and a refreshed version", async t => {
  const a = Promise.withResolvers(), b = Promise.withResolvers();
  const claim = t.mock.fn(entry => entry.id === first.id ? a.promise : b.promise);
  const { render } = mount(t, claim, [first, second]);
  row().change(due);
  row().click();
  assert.ok(!row(1).field.disabled);
  row(1).change(later);
  row(1).click();
  render([second, first]);
  assert.equal(row().field.value, later);
  assert.equal(row(1).field.value, due);
  await act(async () => b.resolve());
  assert.ok(!row().button.disabled && row(1).button.disabled);
  render([second]);
  const newer = { ...first, version: 4 };
  render([newer]);
  assert.equal(row().field.value, due);
  assert.match(row().tr.textContent, /版本 3/);
  assert.ok(row().field.disabled && row().button.disabled);
  row().click();
  await act(async () => a.resolve());
  assert.deepEqual(claim.mock.calls.map(c => c.arguments), [[first, due], [second, later]]);
  assert.equal(row().field.value, "");
  assert.ok(row().button.disabled);
  row().change(later);
  await act(async () => row().button.click());
  assert.deepEqual(claim.mock.calls[2].arguments, [newer, later]);
});

test("rejection releases the draft for explicit correction without reporting success or resubmitting", async t => {
  const pending = Promise.withResolvers();
  const claim = t.mock.fn(async () => {});
  claim.mock.mockImplementationOnce(() => pending.promise);
  mount(t, claim);
  row().change(due);
  row().click();
  await act(async () => pending.reject(new Error("private detail")));
  assert.equal(claim.mock.callCount(), 1);
  assert.match(row().tr.querySelector('[role="alert"]').textContent, /尚未確認/);
  assert.doesNotMatch(row().tr.textContent, /private detail|成功/);
  assert.equal(row().field.value, due);
  assert.ok(!row().field.disabled);
  row().change(later);
  await act(async () => row().button.click());
  assert.deepEqual(claim.mock.calls.map(c => c.arguments), [[first, due], [first, later]]);
  assert.equal(row().tr.querySelector('[role="alert"]'), null);
});

test("revocation wins over settlement, including restricted rows with an obsolete allowed action", async t => {
  const pending = Promise.withResolvers();
  const claim = t.mock.fn(() => pending.promise);
  const { render } = mount(t, claim);
  row().change(due);
  row().click();
  render([{ ...first, allowed_actions: [] }]);
  await act(async () => pending.resolve());
  function assertLocked() {
    assert.ok(row().field.disabled && row().button.disabled);
    row().click();
    assert.equal(claim.mock.callCount(), 1);
  }
  assertLocked();
  for (const state of ["suppressed", "claimed"]) {
    render([{ ...first, state }]);
    assertLocked();
  }
  for (const kind of ["stale", "conflict"]) {
    render([first], kind);
    assertLocked();
  }
  render(undefined, "denied");
  assert.equal(document.querySelector("tbody"), null);
  assert.ok(!document.body.textContent.includes(first.customer_id));
});

test("an old request settling after unmount cannot affect a new workbench", async t => {
  const old = Promise.withResolvers(), current = Promise.withResolvers();
  const claim = t.mock.fn(() => current.promise);
  claim.mock.mockImplementationOnce(() => old.promise);
  const { remove, render } = mount(t, claim);
  row().change(due);
  row().click();
  remove();
  render([{ ...first, tenant_id: "other" }]);
  assert.equal(row().field.value, "");
  row().change(later);
  row().click();
  await act(async () => old.reject(new Error("former request")));
  assert.ok(row().button.disabled);
  assert.equal(row().field.value, later);
  assert.equal(row().tr.querySelector('[role="alert"]'), null);
  assert.equal(claim.mock.callCount(), 2);
  remove();
  await act(async () => current.resolve());
  assert.equal(document.querySelector("main").childElementCount, 0);
});

// Exercise the UI-22 caller and FetchM11Api. Only the HTTP responses are synthetic.
test("CompanyPoolScreen sends one versioned POST per row and keeps the other claim locked through reload", async t => {
  const app = rootFor(t);
  const a = Promise.withResolvers(), b = Promise.withResolvers();
  const posts = [];
  let reads = 0;
  const fetcher = async (url, init) => {
    if (init.method === "POST") {
      posts.push({ url, headers: new Headers(init.headers), body: JSON.parse(init.body) });
      return url.endsWith("/entry-a/claim") ? a.promise : b.promise;
    }
    assert.equal(url, "/api/v1/ownership/company-pool?limit=50");
    const items = ++reads === 1 ? [first, second] : [first, { ...second, state: "claimed", allowed_actions: [] }];
    return Response.json({ items, next_cursor: null, as_of: first.updated_at });
  };
  await act(async () => {
    app.render(createElement(CompanyPoolScreen, {
      path: "/ownership/pool", template: "/ownership/pool", fetcher,
      identity: { actor_id: "sales-a", roles: ["sales"] },
    }));
  });
  row().change(due);
  act(() => {
    row().button.click();
    row().button.click();
  });
  row(1).change(later);
  row(1).click();
  assert.deepEqual(posts.map(p => p.url), [
    "/api/v1/ownership/pool-entries/entry-a/claim", "/api/v1/ownership/pool-entries/entry-b/claim",
  ]);
  assert.deepEqual(posts.map(p => p.headers.get("If-Match")), ['"3"', '"8"']);
  const keys = posts.map(p => p.headers.get("Idempotency-Key"));
  for (const key of keys) assert.match(key, /^claim_pool_customer:[a-f0-9-]+$/);
  assert.notEqual(keys[0], keys[1]);
  assert.deepEqual(posts.map(p => p.body), [due, later].map(local => ({
    salesperson_id: "sales-a", first_contact_due_at: local + ":00+08:00", reason_code: "pool_claim",
  })));
  await act(async () => b.resolve(Response.json({ id: "assignment-b" }, { status: 201 })));
  assert.equal(reads, 2);
  assert.ok(row(1).button.disabled);
  assert.equal(row().field.value, due);
  assert.ok(row().field.disabled && row().button.disabled);
  assert.match(row().tr.textContent, /認領處理中/);
  row().click();
  await act(async () => a.resolve(Response.json({
    code: "stale_version", current_version: 4, correlation_id: "ref-412",
  }, { status: 412 })));
  assert.match(document.querySelector(".action-error").textContent, /stale_version.*ref-412/);
  assert.doesNotMatch(document.body.textContent, /認領處理中|認領成功|付款成功|已成交/);
  assert.equal(row().field.value, due, "the same entry and version keep their draft after another row's reload");
  assert.equal(posts.length, 2);
  assert.equal(reads, 2);
});
