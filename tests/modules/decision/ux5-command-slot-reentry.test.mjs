import assert from "node:assert/strict";
import test from "node:test";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
const admin = new URL("../../../apps/admin/", import.meta.url);
const nodeRequire = createRequire(new URL("package.json", admin));
const { JSDOM } = nodeRequire("jsdom");
const { build } = nodeRequire("vite");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
test.after(() => window.close());
const { act, createElement } = nodeRequire("react");
const { createRoot } = nodeRequire("react-dom/client");

const adminRoot = fileURLToPath(admin);
const outDir = await mkdtemp(join(adminRoot, "node_modules/.decision-slot-test-"));
test.after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root: adminRoot, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { details: "src/features/decision/DecisionDetails.tsx", api: "src/features/decision/api.ts" },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { DecisionDetails } = nodeRequire(join(outDir, "details.cjs"));
const { DecisionApi: BuiltDecisionApi } = nodeRequire(join(outDir, "api.cjs"));

const path = id => "/api/v1/decision-cases/" + id;
const button = label => [...document.querySelectorAll("button")].find(b => b.textContent === label);
const click = label => act(async () => button(label).click());
const submit = () => document.querySelector("form").dispatchEvent(
  new window.Event("submit", { bubbles: true, cancelable: true }),
);
async function prepare() {
  for (const [selector, value, type] of [["select", "take", "change"], ["textarea", "  合成原因  ", "input"]]) {
    const field = document.querySelector(selector);
    assert.ok(!field.matches(":disabled"));
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, value);
    await act(async () => field.dispatchEvent(new window.Event(type, { bubbles: true })));
  }
}

function fixture(t) {
  const root = createRoot(document.querySelector("main"));
  const queue = [], changes = [];
  const uuid = t.mock.method(crypto, "randomUUID");
  const api = new BuiltDecisionApi((url, options) => {
    const { promise, resolve, reject } = Promise.withResolvers();
    queue.push({ url, options, resolve, reject });
    return promise;
  });
  t.after(async () => {
    await act(async () => root.unmount());
    assert.equal(queue.length, 0, "unexpected requests");
  });
  function next(method, url) {
    assert.equal(queue.length, 1, JSON.stringify(queue.map(q => [q.url, q.options.headers?.["Idempotency-Key"]])));
    const request = queue.shift();
    assert.equal(request.url, url);
    assert.equal(request.options.method ?? "GET", method);
    return request;
  }
  async function read(id, version = 1, actions = ["take"], etag = '"' + version + '"') {
    const request = next("GET", path(id));
    const time = "2026-12-12T08:00:00Z";
    await act(async () => request.resolve(Response.json({
      id, version, state: "received", allowed_actions: actions, received_at: time,
      changes: [], conflicts: [], formal_research: [], eligible_analysts: [], timeline: [],
      event: {
        event_id: id, event_version: 1, portfolio: { kind: "member", portfolio_ref: "synthetic" },
        instrument: { market: "TWSE", instrument_code: "2317" }, decision_type: "entry",
        data_at: time, decided_at: time, before: [], after: [], evidence: [],
      },
    }, { headers: { ETag: etag } })));
  }
  async function open(id) {
    await act(async () => root.render(createElement(DecisionDetails, {
      key: id, api, id, onChanged: () => changes.push(id), onClose: () => root.render(null),
    })));
    await read(id);
  }
  function post(id, version = 1) {
    const { options, resolve, reject } = next("POST", path(id) + "/actions");
    const key = options.headers["Idempotency-Key"];
    assert.match(key, /^decision-action:.+/);
    assert.equal(options.headers["If-Match"], '"' + version + '"');
    assert.deepEqual(JSON.parse(options.body), { action: "take", reason: "合成原因" });
    return {
      options, key,
      lost: () => act(async () => reject(new Error("response lost"))),
      finish: (status = 200) => act(async () => resolve(Response.json(
        status === 200 ? { id, version: version + 1 } : { status, code: "TEST", detail: "合成錯誤" },
        { status },
      ))),
    };
  }
  function check(keys, ...expected) {
    assert.equal(queue.length, 0);
    assert.equal(uuid.mock.callCount(), keys);
    assert.deepEqual(changes, expected);
  }
  return { open, post, read, check };
}

test("synchronous submits issue one command and one key, then refresh once", async t => {
  const { open, post, read, check } = fixture(t);
  await open("A");
  await prepare();
  await act(async () => { submit(); submit(); });
  const first = post("A");
  assert.match(document.body.textContent, /處理中/);
  await act(async () => { submit(); });
  check(1);
  await first.finish();
  await read("A", 2);
  check(1, "A");
  assert.equal(document.querySelector("textarea").value, "");
});

test("unknown result permits one synchronous replay with identical wire data after each check", async t => {
  const { open, post, read, check } = fixture(t);
  await open("A");
  await prepare();
  await act(async () => { submit(); });
  const first = post("A");
  await first.lost();
  for (const round of [1, 2]) {
    assert.match(document.body.textContent, /結果未知/);
    assert.equal(button("重送原操作"), undefined);
    await act(async () => { submit(); });
    check(1, ...Array(round - 1).fill("A"));
    await click("查看原筆目前狀態");
    await read("A");
    const retry = button("重送原操作");
    await act(async () => { retry.click(); retry.click(); submit(); });
    const replay = post("A");
    assert.deepEqual(replay.options, first.options);
    check(1, ...Array(round).fill("A"));
    await replay.finish(round === 1 ? 503 : 200);
  }
  await read("A", 2);
  check(1, "A", "A", "A");
});
