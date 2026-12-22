// S20.1: mount the shipped workbench. Only HTTP delivery and the browser event
// boundary are synthetic. No listener, Playwright browser or wall-clock sleeps.
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";
import { observe, verifyReload } from "./audit.mjs";

const root = fileURLToPath(new URL("../../../apps/admin/", import.meta.url));
const require = createRequire(join(root, "package.json"));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, FormData: window.FormData, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const outDir = await mkdtemp(join(root, "node_modules/.audit-reload-"));
after(() => rm(outDir, { recursive: true, force: true }));
await require("vite").build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { workbench: "src/features/audit/Workbench.tsx", api: "src/features/audit/api.ts" },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { AuditWorkbench } = require(join(outDir, "workbench.cjs"));
const { AuditApi } = require(join(outDir, "api.cjs"));

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-11-03T00:00:00Z";
const scope = { aggregate_type: "control_exception", aggregate_id: id(5) };
const samples = ["success", "failed", "denied"].map((outcome, i) => ({
  id: id(10 + i), source_sha256: String(i).repeat(64), captured_by: id(2), captured_at: at,
  source: { ...scope, id: id(20 + i), occurred_at: at, classification: "internal", action: "合成事件" + i, outcome },
  selection_reason: "合成選樣", collection_minutes: 10,
}));
const ready = {
  id: id(1), title: "合成抽樣", kind: "annual", version: 5, state: "fieldwork",
  tenant_id: id(4), lead_id: id(2), reviewer_id: id(3), objective: "合成稽核", policy_status: "TBD",
  period_start: "2026-11-01", period_end: "2026-12-01", created_at: at, updated_at: at,
  scopes: [scope], scope_sha256: "a".repeat(64), approval: { actor_id: id(3), at, scope_sha256: "a".repeat(64), note: "核定" },
  samples, workpapers: [], findings: [], evidence_pack: null, report: null,
  allowed_actions: ["seal_audit_evidence_pack", "create_audit_workpaper"],
};
const sealed = {
  ...ready, state: "evidence_ready", version: 6, allowed_actions: ["create_audit_workpaper"],
  evidence_pack: {
    sha256: "b".repeat(64), scope_sha256: ready.scope_sha256, note: "合成鎖樣", prepared_by: ready.lead_id,
    ready_at: at, elapsed_seconds: 0, collection_minutes: 30, sample_ids: samples.map(s => s.id),
  },
};
const workspace = ({ id, title, kind, state, version, lead_id, reviewer_id }) => ({
  plans: [{ id, title, kind, state, version, lead_id, reviewer_id }],
  assignments: [], reviewers: [], owners: [], next_cursor: null,
});
const list = "/api/v1/audit/workspace";
const plan = "/api/v1/audit/plans/" + ready.id;
const seal = plan + "/evidence-pack";
const text = () => document.body.textContent;
async function click(label, within = document) {
  const button = [...within.querySelectorAll("button")].find(b => b.textContent === label);
  assert.ok(button && !button.matches(":disabled"), label);
  await act(async () => button.click());
}

function transport(t) {
  const page = new EventEmitter();
  const queue = [];
  const commands = [];
  const events = [];
  t.after(() => t.diagnostic(events.join(" → ")));

  let sequence = 0;
  const api = new AuditApi((path, init) => {
    const method = init.method ?? "GET";
    const label = (path === list ? "list" : path === plan ? "plan" : method) + ++sequence;
    const mark = event => events.push(label + "." + event);
    if (method !== "GET") commands.push([method, path, init.headers["If-Match"], JSON.parse(init.body)]);
    const headers = Promise.withResolvers();
    const body = Promise.withResolvers();
    const request = { url: () => path, method: () => method };
    // Deliver headers to both consumers before completing either JSON read.
    const response = { url: request.url, request: () => request, status: () => 200, ok: () => true,
      json: async () => {
        mark("probe");
        const result = JSON.parse(await body.promise);
        mark("parsed");
        return result;
      } };
    let done = false;
    init.signal?.addEventListener("abort", () => { if (!done) mark("abort"); });
    queue.push({
      path, init, request, response,
      headers() {
        mark("headers");
        page.emit("response", response);
        headers.resolve(new Response(new ReadableStream({
          start(controller) {
            body.promise.then(json => {
              controller.enqueue(new TextEncoder().encode(json));
              controller.close();
            }, error => controller.error(error));
          },
        })));
      },
      async finish(value) {
        done = true;
        mark(value instanceof Error ? "failed" : value ? "body" : "cancelled");
        await act(async () => {
          if (value instanceof Error) body.reject(value);
          else if (value) body.resolve(JSON.stringify(value));
          else {
            page.emit("requestfailed", request);
            body.reject(init.signal.reason);
          }
        });
      },
      async reply(value) {
        this.headers();
        await this.finish(value);
      },
    });
    mark("start");
    page.emit("request", request);
    return headers.promise;
  });
  function take(path) {
    const call = queue.shift();
    assert.equal(call?.path, path);
    return call;
  }
  const app = createRoot(document.querySelector("main"));
  t.after(async () => {
    await act(async () => app.unmount());
    assert.deepEqual(page.eventNames(), []);
    assert.deepEqual(queue.map(r => r.path), []);
    assert.deepEqual(commands, [["POST", seal, '"5"', { note: sealed.evidence_pack.note }]]);
  });
  return { api, app, page, take, events };
}

function assertSealed() {
  assert.match(text(), /計畫版本 6 · 證據已封存/);
  assert.ok(text().includes(sealed.evidence_pack.sha256));
  assert.doesNotMatch(text(), /選樣並保存取證工時|封存證據包|處理中/);
  assert.equal(document.querySelector('[role="alert"]'), null);
  assert.equal(document.querySelectorAll('details[id^="audit-sample-"]').length, 3);
}

async function sealPlan(t) {
  const { api, app, page, take, events } = transport(t);
  await act(async () => app.render(createElement(AuditWorkbench, { api })));
  await take(list).reply(workspace(ready));
  await click("合成抽樣 · 年度 · 取證中");
  await take(plan).reply(ready);
  document.querySelector('[name="note"]').value = sealed.evidence_pack.note;
  const locked = await observe(page, seal, "POST", async () => {
    await click("封存證據包");
    const lock = take(seal);
    assert.match(lock.init.headers["Idempotency-Key"], /^uc20:[\da-f-]{36}$/);
    lock.headers();
    assert.match(text(), /計畫版本 5 · 取證中/);
    await lock.finish(sealed);
  }, { autoRead: plan });
  assertSealed();
  events.push("UI.v6");
  await take(list).reply(workspace(sealed));
  return { page, take, events, locked, auto: take(plan) };
}

for (const order of ["normal", "cancelled body", "late buffered body", "old headers after new start"]) {
  test("seal v5 and reload v6: " + order, async t => {
    const { page, take, events, locked, auto } = await sealPlan(t);
    if (order === "normal") await auto.reply(sealed);

    let fresh;
    const observed = observe(page, plan, "GET", async () => {
      // The auto response arrives as Playwright prepares the click.
      if (order === "cancelled body" || order === "late buffered body") auto.headers();
      await click("重新載入");
      assert.ok(auto.init.signal.aborted);
      assert.doesNotMatch(text(), /計畫版本|證據包封存/);
      events.push("UI.loading");
      await take(list).reply(workspace(sealed));
      fresh = take(plan);
      if (order === "cancelled body") await auto.finish(null);
      if (order === "old headers after new start") {
        await auto.reply(ready);
        assert.match(text(), /載入計畫中/);
        assert.doesNotMatch(text(), /計畫版本 5/);
      }
      await fresh.reply(sealed);
      assertSealed();
      events.push("UI.reloaded.v6");
      if (order === "late buffered body") await auto.finish(sealed);
      assertSealed();
      assert.equal(fresh.init.signal.aborted, false);
    });
    const { response, body } = await observed;
    const read = { body, step: {} };
    verifyReload(locked, read);
    assert.equal(read.body.version, 6);
    assert.equal(read.step.pack_sha256, sealed.evidence_pack.sha256);
    assert.notEqual(response.request(), auto.request, "the auto GET cannot stand in for the manual GET");
    assert.equal(response.request(), fresh.request);
    assert.deepEqual(events.filter(e => e.endsWith(".parsed")), ["POST3.parsed", "plan7.parsed"]);
  });
}

test("a failed manual body stays failed even when the old v6 body succeeds", async t => {
  const { page, take, events, auto } = await sealPlan(t);
  const check = {};
  const started = Promise.withResolvers();
  const observation = observe(page, plan, "GET", async () => {
    auto.headers();
    await click("重新載入");
    started.resolve();
  }, { check });
  await Promise.race([started.promise, observation]);
  assert.ok(auto.init.signal.aborted);
  await take(list).reply(workspace(sealed));
  const fresh = take(plan);
  fresh.headers();
  const failure = new Error("合成明細本文讀取失敗");
  const rejected = assert.rejects(observation, failure);
  await fresh.finish(failure);
  await rejected;
  assert.equal(check.http, 200);
  await auto.finish(sealed);
  assert.match(document.querySelector('[role="alert"]').textContent, /合成明細本文讀取失敗.*重新載入計畫/);
  assert.doesNotMatch(text(), /計畫版本|證據包封存|選樣並保存取證工時/);
  events.push("UI.detailError");
});

test("headers and click completion alone cannot finish a read", async () => {
  const page = new EventEmitter();
  const request = { url: () => plan, method: () => "GET" };
  const body = Promise.withResolvers();
  const response = { request: () => request, status: () => 200, json: () => body.promise };
  const read = observe(page, plan, "GET", () => {
    page.emit("request", request);
    page.emit("response", response);
  });
  let completed = false;
  const result = read.then(value => { completed = true; return value; });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(completed, false);
  body.resolve(sealed);
  assert.deepEqual(await result, { response, body: sealed });
  assert.deepEqual(page.eventNames(), []);
});

test("arm reload only after the post-seal plan GET starts, without waiting for its headers", async () => {
  const page = new EventEmitter();
  const lock = { url: () => seal, method: () => "POST" };
  const auto = { url: () => plan, method: () => "GET" };
  const response = { request: () => lock, status: () => 200, ok: () => true, json: async () => sealed };
  const observed = observe(page, seal, "POST", () => {
    page.emit("request", { url: () => seal, method: () => "GET" });
    page.emit("request", lock);
    page.emit("request", auto); // A plan read before the lock response cannot be its follow-up.
    page.emit("response", response);
    page.emit("request", { url: () => list, method: () => "GET" });
    page.emit("request", { url: () => plan, method: () => "POST" });
  }, { autoRead: plan });
  let completed = false;
  const result = observed.then(value => { completed = true; return value; });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(completed, false);
  page.emit("request", { ...auto });
  assert.equal((await result).response, response);
  assert.deepEqual(page.eventNames(), []);
});

for (const event of ["requestfailed", "close", "crash", "click error", "timeout"]) {
  test("observer cleans up on " + event, async t => {
    const page = new EventEmitter();
    const request = { url: () => plan, method: () => "GET" };
    const other = () => {};
    page.on("request", other);
    if (event === "timeout") t.mock.timers.enable({ apis: ["setTimeout"] });
    const read = observe(page, plan, "GET", () => {
      if (event === "click error") throw new Error("click failed");
      page.emit("request", request);
      if (event === "timeout") t.mock.timers.tick(15000);
      else page.emit(event, request);
    });
    const expected = { requestfailed: /request failed/, "click error": /click failed/, timeout: { name: "TimeoutError" } };
    await assert.rejects(read, expected[event] ?? /page unavailable/);
    assert.deepEqual(page.eventNames(), ["request"]);
    assert.deepEqual(page.listeners("request"), [other]);
  });
}

test("reject changed originals, mismatched sample order, non-v6 and reopened sampling", () => {
  const altered = structuredClone(sealed);
  altered.samples[0].source_sha256 = "f".repeat(64);
  assert.throws(() => verifyReload({ body: sealed }, { body: altered, step: {} }), assert.AssertionError);
  const reversed = structuredClone(sealed);
  reversed.evidence_pack.sample_ids.reverse();
  for (const body of [reversed, { ...sealed, version: 5 }, { ...sealed, allowed_actions: ["sample_audit_evidence"] }]) {
    assert.throws(() => verifyReload({ body }, { body: structuredClone(body), step: {} }), assert.AssertionError);
  }
});
