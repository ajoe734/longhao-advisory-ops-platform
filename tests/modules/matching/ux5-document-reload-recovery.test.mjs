import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

// Bundle the production UI-08 route in memory. Only the HTTP boundary is synthetic.
const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const customer = "00000000-0000-0000-0000-00000000000a";
const path = id => `/api/v1/customers/${id}/portfolio-matching`;
const view = {
  version: 4, evaluation_version: 2, evaluated_at: "2026-12-12T02:20:00Z",
  state: "needs_review", reason: "profile_incomplete", stale: false, clarification_requested: false,
  rule_version: "rule-1", profile_version: "profile-1", assessment_ref: customer,
  cohort: null, declined: false, handoff_id: null, candidates: [], history: [],
};
const stale = { ...view, stale: true, reason: "evaluation_stale" };
const problem = status => new Response(null, { status, headers: { "X-Correlation-Id": "request-" + status } });

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

// Transfer only the tab's serialized Storage. Each document starts App, React,
// shell identities, authorizedFetch and the matching module from scratch.
function tab(t, respond) {
  let previous;
  const requests = [];
  return async (actor = "a", key = actor, laterActor = actor, roster = row => [row]) => {
    const entries = previous ? Object.entries(previous.sessionStorage) : [];
    previous?.close();
    const { window } = new JSDOM('<div id="root"></div>', {
      url: "https://example.invalid/admin/?as=" + key + "#/suitability/assessments/synthetic-id",
      runScripts: "outside-only", pretendToBeVisual: true,
    });
    previous = window;
    t.after(() => window.close());
    for (const [name, value] of entries) window.sessionStorage.setItem(name, value);
    const identity = { actor_id: actor, key, actor_type: "human", label: "合成", group: "審查",
      roles: ["suitability_reviewer"], authorization: "synthetic-" + actor };
    let rosterReads = 0;
    window.fetch = async (url, init) => {
      // The page's own read of answers and requirements is covered by ux5-clarification-case.test.mjs.
      if (url.includes("/clarification") && !init.method && !window.document.querySelector("dialog[open]")) return new Promise(() => {});
      if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M03", status: "loaded" }] });
      if (url === "/internal/platform/dev-identities") {
        const row = rosterReads++ === 0 ? identity
          : { ...identity, actor_id: laterActor, authorization: "synthetic-" + laterActor };
        return Response.json({ items: roster(row, rosterReads) });
      }
      const request = { url, method: init.method ?? "GET", body: init.body, headers: Object.fromEntries(init.headers) };
      requests.push(request);
      return respond(request);
    };
    window.eval(script);
    const panel = () => window.document.querySelector('[aria-labelledby="matching-title"]');
    await until(panel);
    const button = label => [...panel().querySelectorAll("button")].find(b => b.textContent === label);
    const lookup = (id = customer) => {
      const field = panel().querySelector("input");
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, id);
      field.dispatchEvent(new window.Event("input", { bubbles: true }));
      button("查詢").click();
    };
    return { window, button, lookup, text: () => panel().textContent,
      posts: () => requests.filter(r => r.method === "POST"), requests };
  };
}

async function lose(reload, action = "重新評估") {
  const first = await reload();
  first.lookup();
  await until(() => first.button(action));
  first.button(action).click();
  await until(() => first.button("查詢原筆"));
  const original = first.posts()[0];
  assert.equal(original.url, path(customer) + "/evaluations");
  assert.equal(original.headers["if-match"], '"4"');
  assert.deepEqual(JSON.parse(original.body), { action: action === "重新評估" ? "evaluate" : "request_clarification" });
  const saved = JSON.stringify(first.window.sessionStorage);
  assert.doesNotMatch(saved, /synthetic-a|profile-1|profile_incomplete|rule-1|assessment_ref|candidates/);
  return original;
}

test("document reload keeps the original command locked even after another reviewer's newer evaluation", async t => {
  let current = stale;
  const receipts = new Set();
  const reload = tab(t, request => {
    if (request.method === "GET") return Response.json(current);
    const key = request.headers["idempotency-key"];
    if (receipts.has(key)) return Response.json(view, { headers: { "Idempotency-Replayed": "true" } });
    receipts.add(key);
    throw new TypeError("lost after commit");
  });
  const original = await lose(reload);
  current = { ...view, version: 7, evaluation_version: 5, stale: true, profile_version: "other-review" };
  const ui = await reload();
  assert.ok(!ui.text().includes(original.headers["idempotency-key"]));
  ui.lookup(customer.toUpperCase());
  await until(() => ui.text().includes("other-review"));
  assert.ok(ui.button("重新評估").disabled, "another review must not unlock a fresh command");
  assert.ok(ui.text().includes(original.headers["idempotency-key"]));
  assert.equal(ui.posts().length, 1);
  ui.button("以原鍵重播").click();
  await until(() => ui.posts().length === 2 && ui.text().includes("other-review") && !ui.button("以原鍵重播"));
  assert.deepEqual(ui.posts()[1], original);
  assert.equal(receipts.size, 1);
  assert.ok(!ui.button("重新評估").disabled);
});

test("only the original actor and customer can open a missing-Profile receipt outside the latest 20 runs", async t => {
  const old = { ...view, assessment_ref: null, profile_version: null };
  const history = path(customer) + "?evaluation_version=2";
  const open = "核對第 2 次評估的原命令";
  let current = old;
  const reload = tab(t, ({ url, method }) => {
    if (method === "POST") return problem(503);
    return Response.json(url === history ? { ...old, version: current.version } : current);
  });
  const original = await lose(reload, "請求釐清");
  current = { ...view, version: 25, evaluation_version: 23,
    history: Array.from({ length: 20 }, (_, i) => ({ evaluation_version: 23 - i,
      evaluated_at: view.evaluated_at, state: view.state, rule_version: view.rule_version })) };
  for (const [actor, id] of [["b", customer], ["a", customer.slice(0, -1) + "b"]]) {
    const other = await reload(actor, "a");
    other.lookup(id);
    await until(() => other.button("請求釐清"));
    assert.ok(!other.button(open) && !other.button("以原鍵重播"));
    assert.ok(!other.text().includes(original.headers["idempotency-key"]));
    assert.ok(!other.requests.some(r => r.url.includes("?evaluation_version=")));
  }
  const ui = await reload();
  ui.lookup();
  await until(() => ui.button(open));
  ui.button(open).click();
  await until(() => ui.button("以原鍵重播"));
  assert.equal(ui.requests.at(-1).url, history);
  assert.ok(ui.text().includes(original.headers["idempotency-key"]));
  assert.deepEqual(ui.posts(), [original]);
});

test("same selector key with a different actor, another target and revoked reads cannot recover the command", async t => {
  let status = 200;
  const reload = tab(t, ({ method }) => method === "POST" ? problem(503)
    : status === 200 ? Response.json(view) : problem(status));
  const original = await lose(reload, "請求釐清");
  const key = original.headers["idempotency-key"];
  const other = await reload("b", "a");
  other.lookup();
  await until(() => other.button("請求釐清"));
  assert.equal(other.requests.at(-1).headers.authorization, "synthetic-b");
  assert.ok(!other.text().includes(key) && !other.button("以原鍵重播"));
  assert.ok(!other.button("請求釐清").disabled);
  const ui = await reload();
  ui.lookup(customer.slice(0, -1) + "b");
  await until(() => ui.button("重新評估"));
  assert.ok(!ui.text().includes(key) && !ui.button("以原鍵重播"));
  status = 403;
  ui.lookup();
  await until(() => ui.text().includes("無權限"));
  assert.ok(!ui.text().includes(key) && !ui.text().includes("profile-1"));
  status = 200;
  ui.lookup();
  await until(() => ui.button("以原鍵重播"));
  assert.ok(ui.text().includes(key));
  status = 403;
  ui.button("以原鍵重播").click();
  await until(() => ui.text().includes("無權限"));
  assert.ok(!ui.text().includes(key) && !ui.text().includes("profile-1"));
  assert.equal(ui.posts().length, 1);
  status = 200;
  const restored = await reload();
  restored.lookup();
  await until(() => restored.button("以原鍵重播"));
  assert.ok(restored.text().includes(key));
});

test("unchanged, stale and failed reads or missing receipt evidence keep clarification pending", async t => {
  let current = view;
  let result = 503;
  const reload = tab(t, ({ method }) => {
    if (method === "GET") return current ? Response.json(current) : problem(502);
    return result === 200 ? Response.json(view) : problem(result);
  });
  const original = await lose(reload, "請求釐清");
  current = null;
  const ui = await reload();
  ui.lookup();
  await until(() => ui.button("重新載入"));
  assert.ok(!ui.text().includes(original.headers["idempotency-key"]));
  current = { ...view, version: 3, evaluation_version: 1 };
  ui.button("重新載入").click();
  await until(() => ui.button("以原鍵重播"));
  assert.ok(ui.button("以原鍵重播").disabled && ui.button("重新評估").disabled);
  current = view;
  ui.button("查詢原筆").click();
  await until(() => ui.button("以原鍵重播") && !ui.button("以原鍵重播").disabled);
  assert.ok(ui.button("請求釐清").disabled);
  current = null;
  ui.button("以原鍵重播").click();
  await until(() => ui.button("重新載入"));
  assert.equal(ui.posts().length, 1);
  current = view;
  for (result of [503, 409, 200, 403]) {
    ui.lookup();
    await until(() => ui.button("以原鍵重播"));
    assert.ok(ui.text().includes(original.headers["idempotency-key"]));
    ui.button("以原鍵重播").click();
    await until(() => result === 403 ? ui.text().includes("無權限") : ui.button("查詢原筆") && !ui.button("以原鍵重播"));
    assert.deepEqual(ui.posts().at(-1), original);
  }
  assert.equal(ui.posts().length, 5);
  const restored = await reload();
  restored.lookup();
  await until(() => restored.button("以原鍵重播"));
  assert.ok(restored.text().includes(original.headers["idempotency-key"]));
});

test("replay 412 survives a further reload and requires comparison before a new intent", async t => {
  let current = stale;
  let writes = 0;
  const reload = tab(t, ({ method }) => {
    if (method === "GET") return Response.json(current);
    writes++;
    return problem(writes === 1 ? 503 : 412);
  });
  const original = await lose(reload);
  const ui = await reload();
  current = { ...stale, version: 6, evaluation_version: 3 };
  ui.lookup();
  await until(() => ui.button("以原鍵重播"));
  ui.button("以原鍵重播").click();
  await until(() => ui.text().includes("request-412"));
  assert.deepEqual(ui.posts()[1], original);
  const next = await reload();
  current = { ...view, version: 5 };
  next.lookup();
  await until(() => next.button("重新整理"));
  assert.ok(!next.button("比較差異") && next.button("重新評估").disabled);
  current = { ...stale, version: 6, evaluation_version: 3 };
  next.button("重新整理").click();
  await until(() => next.button("比較差異"));
  assert.ok(!next.button("以原鍵重播") && next.button("重新評估").disabled);
  next.button("比較差異").click();
  await until(() => next.button("已核對最新版本"));
  assert.match(next.text(), /request-412.*原評估 2.*評估 3/);
  next.button("已核對最新版本").click();
  await until(() => !next.button("重新評估").disabled);
  assert.equal(writes, 2);
  next.button("重新評估").click();
  await until(() => writes === 3);
  assert.notEqual(next.posts()[2].headers["idempotency-key"], original.headers["idempotency-key"]);
  assert.equal(next.posts()[2].headers["if-match"], '"6"');
});

test("storage write failure prevents sending an unrecoverable command", async t => {
  const ui = await tab(t, () => Response.json(stale))();
  ui.lookup();
  await until(() => ui.button("重新評估"));
  ui.window.Storage.prototype.setItem = () => { throw new Error("quota"); };
  ui.button("重新評估").click();
  await until(() => ui.button("重新載入"));
  assert.equal(ui.posts().length, 0);
});

test("explicit replay can execute a never-delivered clarification exactly once after authorization", async t => {
  let current = view;
  let attempts = 0;
  const reload = tab(t, ({ method }) => {
    if (method === "GET") return Response.json(current);
    if (++attempts === 1) throw new TypeError("lost before delivery");
    current = { ...view, version: 5, clarification_requested: true };
    return Response.json(current, { headers: { "Idempotency-Replayed": "false" } });
  });
  const original = await lose(reload, "請求釐清");
  const ui = await reload();
  ui.lookup();
  await until(() => ui.button("以原鍵重播"));
  const replay = ui.button("以原鍵重播");
  replay.click();
  replay.click();
  await until(() => ui.text().includes("已登記釐清") && !ui.button("以原鍵重播"));
  assert.deepEqual(ui.posts(), [original, original]);
  assert.deepEqual(ui.requests.map(r => r.method), ["GET", "POST", "GET", "GET", "POST", "GET"]);
  assert.ok(ui.requests.filter(r => r.method === "GET").every(r => r.url === path(customer)));
  current = { ...current, stale: true, reason: "evaluation_stale" };
  const next = await reload();
  next.lookup();
  await until(() => next.button("重新評估"));
  assert.ok(!next.button("重新評估").disabled && next.button("請求釐清").disabled);
  assert.ok(!next.text().includes(original.headers["idempotency-key"]));
});

test("R1 stale roster cannot give the mounted reviewer another actor's command", async t => {
  const reload = tab(t, ({ method }) => method === "POST" ? problem(503) : Response.json(stale));
  const original = await lose(reload);
  const ui = await reload("b", "a", "a");
  ui.lookup();
  await until(() => ui.button("重新評估") || ui.text().includes("MATCHING_IDENTITY"));
  assert.equal(ui.requests.at(-1).headers.authorization, "synthetic-b");
  const exposed = ui.text().includes(original.headers["idempotency-key"]);
  const replay = ui.button("以原鍵重播");
  if (replay && !replay.disabled) {
    replay.click();
    await until(() => ui.posts().length > 1 || ui.text().includes("MATCHING_IDENTITY"));
  }
  assert.deepEqual({ exposed, replay: !!replay, posts: ui.posts().length },
    { exposed: false, replay: false, posts: 1 });
});

test("R1 another tab's preference cannot replace the mounted identity on return", async t => {
  const reload = tab(t, ({ method }) => method === "POST" ? problem(503) : Response.json(stale));
  const original = await lose(reload);
  const ui = await reload();
  const { location, document, localStorage } = ui.window;
  const route = location.hash;
  location.hash = "/applications";
  await until(() => !document.getElementById("matching-title"));
  localStorage.setItem("longhao.admin.identity", "sales");
  location.hash = route;
  await until(() => document.getElementById("matching-title"));
  assert.equal(document.querySelector(".identity select").value, "a");
  ui.lookup();
  await until(() => ui.button("以原鍵重播") || ui.text().includes("MATCHING_IDENTITY"));
  assert.equal(ui.requests.at(-1).headers.authorization, "synthetic-a");
  assert.ok(ui.text().includes(original.headers["idempotency-key"]));
  ui.button("以原鍵重播").click();
  await until(() => ui.posts().length === 2);
  assert.deepEqual(ui.posts()[1], original);
});

test("R2 conflict cannot be acknowledged below the highest version seen before reload", async t => {
  let version = 4;
  let writes = 0;
  const reload = tab(t, ({ method }) => method === "POST" ? problem(++writes === 1 ? 503 : 412)
    : Response.json({ ...stale, version, rule_version: "current-" + version }));
  const original = await lose(reload);
  const ui = await reload();
  version = 6;
  ui.lookup();
  await until(() => ui.button("以原鍵重播"));
  ui.button("以原鍵重播").click();
  await until(() => ui.text().includes("request-412"));
  version = 8;
  ui.button("重新整理").click();
  await until(() => ui.button("比較差異") && ui.text().includes("current-8"));
  const next = await reload();
  version = 7;
  next.lookup();
  await until(() => next.button("重新評估"));
  assert.ok(!next.button("比較差異") && next.button("重新評估").disabled);
  assert.deepEqual(next.posts(), [original, original]);
  version = 8;
  next.button("重新整理").click();
  await until(() => next.button("比較差異"));
  next.button("比較差異").click();
  await until(() => next.button("已核對最新版本"));
  next.button("已核對最新版本").click();
  await until(() => !next.button("重新評估").disabled);
  next.button("重新評估").click();
  await until(() => writes === 3);
  assert.equal(next.posts()[2].headers["if-match"], '"8"');
  assert.notEqual(next.posts()[2].headers["idempotency-key"], original.headers["idempotency-key"]);
});

test("R2 unknown command remembers both lookup and preflight versions across reloads", async t => {
  let version = 4;
  const reload = tab(t, ({ method }) => method === "POST" ? problem(503)
    : Response.json({ ...view, version, profile_version: "private-" + version }));
  const original = await lose(reload, "請求釐清");
  const ui = await reload();
  version = 8;
  ui.lookup();
  await until(() => ui.text().includes("private-8"));
  assert.doesNotMatch(JSON.stringify(ui.window.sessionStorage), /private-/);
  const next = await reload();
  version = 6;
  next.lookup();
  await until(() => next.button("以原鍵重播"));
  const staleReplay = next.button("以原鍵重播");
  staleReplay.click();
  if (!staleReplay.disabled) {
    await until(() => next.posts().length > 1 || next.button("重新載入"));
  }
  assert.deepEqual(next.posts(), [original]);
  version = 8;
  next.lookup();
  await until(() => next.text().includes("private-8"));
  version = 6;
  next.button("以原鍵重播").click();
  await until(() => next.button("重新載入"));
  assert.deepEqual(next.posts(), [original]);
  version = 8;
  next.button("重新載入").click();
  await until(() => next.text().includes("private-8"));
  version = 9;
  next.button("以原鍵重播").click();
  await until(() => next.button("查詢原筆") && !next.button("以原鍵重播"));
  assert.deepEqual(next.posts(), [original, original]);
  const last = await reload();
  version = 8;
  last.lookup();
  await until(() => last.button("以原鍵重播"));
  assert.ok(last.button("以原鍵重播").disabled);
});

test("R1 stale roster on first lookup cannot file B's pending command under A", async t => {
  const reload = tab(t, ({ method }) => method === "POST" ? problem(503) : Response.json(stale));
  const b = await reload("b", "a", "a");
  b.lookup();
  await until(() => b.button("重新評估") || b.text().includes("MATCHING_IDENTITY"));
  assert.equal(b.requests.at(-1).headers.authorization, "synthetic-b");
  if (b.button("重新評估") && !b.button("重新評估").disabled) {
    b.button("重新評估").click();
    await until(() => b.button("查詢原筆") || b.text().includes("MATCHING_IDENTITY"));
  }
  const a = await reload();
  a.lookup();
  await until(() => a.button("重新評估"));
  assert.equal(a.requests.at(-1).headers.authorization, "synthetic-a");
  assert.deepEqual({ posts: a.posts().length, replay: !!a.button("以原鍵重播") },
    { posts: 0, replay: false });
});

for (const [reason, changedRoster] of [
  ["missing row", () => []],
  ["duplicate key", row => [row, { ...row, actor_id: "b" }]],
  ["key", row => [{ ...row, key: "other" }]],
  ["actor_id", row => [{ ...row, actor_id: "b" }]],
  ["actor_type", row => [{ ...row, actor_type: "service" }]],
  ["reviewer role", row => [{ ...row, roles: ["sales"] }]],
]) {
  test(`R1 changed ${reason} after lookup blocks both first send and replay`, async t => {
    const reload = tab(t, ({ method }) => method === "POST" ? problem(503) : Response.json(stale));
    const changedBeforePost = (row, read) => read < 3 ? [row] : changedRoster(row);
    const first = await reload("a", "a", "a", changedBeforePost);
    first.lookup();
    await until(() => first.button("重新評估"));
    first.button("重新評估").click();
    await until(() => first.text().includes("MATCHING_IDENTITY"));
    assert.equal(first.posts().length, 0);

    const original = await lose(reload);
    const denied = await reload("a", "a", "a", (row, read) => read === 1 ? [row] : changedRoster(row));
    denied.lookup();
    await until(() => denied.text().includes("MATCHING_IDENTITY"));
    assert.equal(denied.button("以原鍵重播"), undefined);
    assert.equal(denied.button("重新評估"), undefined);
    assert.ok(!denied.text().includes(original.headers["idempotency-key"]));
    assert.equal(denied.posts().length, 1);

    const next = await reload("a", "a", "a", changedBeforePost);
    next.lookup();
    await until(() => next.button("以原鍵重播"));
    next.button("以原鍵重播").click();
    await until(() => next.text().includes("MATCHING_IDENTITY"));
    assert.equal(next.posts().length, 1);
    assert.ok(!next.text().includes(original.headers["idempotency-key"]));

    const restored = await reload();
    restored.lookup();
    await until(() => restored.button("以原鍵重播"));
    assert.ok(restored.text().includes(original.headers["idempotency-key"]));
  });
}
