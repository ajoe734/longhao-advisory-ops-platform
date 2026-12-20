import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<body></body>");
const { document, FormData } = window;
Object.assign(globalThis, { window, document, FormData, IS_REACT_ACT_ENVIRONMENT: true });
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = require("vite");
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".receipt-order-"));
after(async () => {
  window.close();
  await rm(outDir, { recursive: true, force: true });
});
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir, lib: { entry: "src/features/service/ServiceFulfillmentWorkbench.tsx", formats: ["es"], fileName: () => "screen.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom", "react-dom/client"] },
  },
});
const { ServiceFulfillmentWorkbench } = await import(pathToFileURL(join(outDir, "screen.js")));

const uuid = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const [original, other, tenant, A, B] = [1, 2, 3, 4, 5].map(uuid);
const time = "2026-12-01T03:00:00Z";

function response(id, case_id) {
  const n = id === A ? 10 : 20;
  return {
    id, case_id, tenant_id: tenant, version: 3, created_at: time, updated_at: time, allowed_actions: [],
    draft_id: uuid(n), approval_id: uuid(n + 1), channel_binding_id: uuid(n + 2), channel: "web",
    content_sha256: (id === A ? "a" : "b").repeat(64), approval_mode: "human_reviewed",
    state: "delivered", provider_message_ref: "synthetic-" + n, accepted_at: time, sent_at: time,
    delivered_at: time, read_at: null, valid_until: "2026-12-02T03:00:00Z", outbound_interaction_id: uuid(n + 3),
  };
}

async function mount(t) {
  const host = document.body.appendChild(document.createElement("main"));
  const requests = [];
  const methods = [];
  function login() {
    return async (path, init = {}) => {
      methods.push(init.method ?? "GET");
      const url = new URL(path, "https://example.invalid");
      const receipt = url.pathname.match(/^\/api\/v1\/service-responses\/([^/]+)$/);
      if (receipt) {
        const { promise, resolve } = Promise.withResolvers();
        requests.push({ id: receipt[1], resolve });
        return promise;
      }
      const [, id, resource] = url.pathname.match(/^\/api\/v1\/service-cases\/([^/]+)(?:\/([^/]+))?$/);
      if (!resource) return Response.json({
        id, tenant_id: tenant, customer_id: uuid(6), version: 3, subject: "案件 " + id,
        category: "contract", work_queue: "advisory", state: "assigned", allowed_actions: [],
      }, { headers: { ETag: '"3"' } });
      const ids = id === original ? [A, B] : [uuid(7)];
      const items = resource === "responses" ? ids.map(key => ({
        id: key, record_type: "response", draft: null, approval: null, channel: "web",
        occurred_at: time, response: response(key, id),
      })) : [];
      return Response.json({ items, next_cursor: null, as_of: time });
    };
  }
  let app = createRoot(host);
  let fetcher = login();
  t.after(() => {
    act(() => app.unmount());
    host.remove();
    assert.deepEqual([...new Set(methods)], ["GET"]);
  });
  async function render(caseId = original) {
    await act(async () => app.render(createElement(ServiceFulfillmentWorkbench, { caseId, fetcher })));
    assert.equal(host.querySelector("h2")?.textContent, "案件 " + caseId);
  }
  await render();
  return {
    host, render,
    async relogin() { fetcher = login(); await render(); },
    async remount() { act(() => app.unmount()); app = createRoot(host); await render(); },
    async lookup(id) {
      const button = [...host.querySelectorAll("li button")].find(node =>
        node.textContent === "查原回執" && node.closest("li").textContent.includes(id));
      assert.ok(button && !button.disabled);
      await act(async () => button.click());
      assert.equal(requests.length, 1);
      const request = requests.shift();
      assert.equal(request.id, id);
      return async (fail = false, overrides = {}) => act(async () => request.resolve(fail
        ? Response.json({ status: 403, code: "denied", detail: "合成拒絕", correlation_id: "trace-1" }, { status: 403 })
        : Response.json({ ...response(id, original), ...overrides }, { headers: { ETag: '"3"' } })));
    },
  };
}

function expectB(host) {
  assert.ok(host.textContent.includes("回覆 " + B + "・已送達"), "應保留 B 回執");
  assert.doesNotMatch(host.textContent, new RegExp("回覆 " + A + "|合成拒絕"));
}

for (const fail of [false, true]) {
  test("B succeeds before stale A " + (fail ? "fails" : "succeeds"), async t => {
    const { host, lookup } = await mount(t);
    const first = await lookup(A);
    const second = await lookup(B);
    await second();
    expectB(host);
    await first(fail);
    expectB(host);
  });
}

test("new lookup clears previous receipt, failure clears on retry", async t => {
  const { host, lookup } = await mount(t);
  await (await lookup(A))();
  assert.ok(host.textContent.includes("回覆 " + A + "・已送達"));
  const next = await lookup(B);
  assert.ok(host.textContent.includes("正在查詢回覆 " + B));
  assert.doesNotMatch(host.textContent, /送達時間/);
  await next(true);
  assert.match(host.textContent, /合成拒絕/);
  assert.doesNotMatch(host.textContent, /正在查詢|送達時間/);
  const retry = await lookup(B);
  assert.doesNotMatch(host.textContent, /合成拒絕/);
  assert.ok(host.textContent.includes("正在查詢回覆 " + B));
  await retry();
  expectB(host);
});

test("a later lookup of the same response supersedes the first", async t => {
  const { host, lookup } = await mount(t);
  const first = await lookup(B);
  const second = await lookup(B);
  await first(true);
  assert.ok(host.textContent.includes("正在查詢回覆 " + B));
  assert.doesNotMatch(host.textContent, /合成拒絕/);
  await second();
  expectB(host);
});

for (const change of ["case", "relogin", "remount"]) {
  test("late receipt after " + change + " cannot leak into the current view", async t => {
    const page = await mount(t);
    const late = await page.lookup(A);
    if (change === "case") {
      await page.render(other);
      assert.ok(!page.host.textContent.includes(A));
      await page.render();
    } else await page[change]();
    assert.doesNotMatch(page.host.textContent, /正在查詢|送達時間/);
    await (await page.lookup(B))();
    await late(change === "relogin");
    expectB(page.host);
  });
}

for (const field of ["id", "case_id", "tenant_id"]) {
  test("reject receipt with mismatched " + field, async t => {
    const { host, lookup } = await mount(t);
    const finish = await lookup(A);
    await finish(false, { [field]: uuid(99) });
    assert.match(host.textContent, /回執與目前案件或回覆不符/);
    assert.doesNotMatch(host.textContent, /送達時間|正在查詢/);
  });
}
