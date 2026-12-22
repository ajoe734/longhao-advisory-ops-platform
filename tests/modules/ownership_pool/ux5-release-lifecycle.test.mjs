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
const { window } = new JSDOM("<button id='outside'>其他工作</button><main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

// Bundle the actual UI-23 entry and its M11 dependencies without a dev server.
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.release-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { ownership: "src/features/ownership_pool/index.ts", operations: "src/screens/operations.tsx" },
      formats: ["es"], fileName: (_, name) => name + ".mjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"], output: { chunkFileNames: "[name]-[hash].mjs" } },
  },
});
const { MaintenanceTimeline, M11ApiError, failedState } = await import(pathToFileURL(join(outDir, "ownership.mjs")));
const { OwnershipTransfersScreen } = await import(pathToFileURL(join(outDir, "operations.mjs")));

const main = document.querySelector("main");
const outside = document.getElementById("outside");
const first = {
  id: "assignment-a", customer_id: "customer-a", tenant_id: "tenant-a", salesperson_id: "sales-a",
  version: 3, state: "active", reason_code: "handoff", allowed_actions: ["release_maintenance_owner"],
  created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
  valid_from: "2026-12-01T00:00:00Z", valid_until: null, source_pool_entry_id: null,
  commission_entitlement_granted: false,
};
const second = { ...first, id: "assignment-b", customer_id: "customer-b", salesperson_id: "sales-b", version: 7 };
const problem = {
  status: 503, code: "history_unavailable", correlation_id: "synthetic-read",
  detail: "private detail", retryable: true,
};
const ready = (row = first) => ({ kind: "ready", value: [row] });
const button = text => [...main.querySelectorAll("button")].find(b => b.textContent === text);
const release = () => button("釋出維護關係");

function rootFor(t) {
  const app = createRoot(main);
  t.after(() => act(() => app.unmount()));
  return app;
}

function timeline(t, onRelease, onReload = assert.fail) {
  const app = rootFor(t);
  return state => act(() => {
    app.render(state && createElement(MaintenanceTimeline, { state, onRelease, onReload }));
  });
}

const historyPath = row => `/api/v1/customers/${row.customer_id}/ownership-history`;
const poolPath = "/api/v1/ownership/company-pool?limit=50";
const page = items => Response.json({ items, next_cursor: null, as_of: first.updated_at });
const choose = row => act(async () => button(row.customer_id).click());

async function transfers(t, history, result) {
  const app = rootFor(t);
  const reads = [], posts = [];
  const fetcher = async (url, init) => {
    if (init.method === "POST") {
      posts.push({ url, headers: new Headers(init.headers), body: JSON.parse(init.body) });
      return typeof result === "function" ? result(posts.length) : result;
    }
    reads.push(url);
    if (url === poolPath) return page([first, second].map(row => ({
      id: "pool-" + row.id, customer_id: row.customer_id, entry_reason: "manual_release", claimed_by: null,
    })));
    const customer = [first, second].find(row => historyPath(row) === url);
    assert.ok(customer, url);
    return history(customer);
  };
  const render = (sessionFetch, identity) => act(async () => {
    app.render(createElement(OwnershipTransfersScreen, {
      path: "/ownership/transfers", template: "/ownership/transfers", fetcher: sessionFetch, identity,
    }));
  });
  await render(fetcher, null);
  return {
    reads, posts, remove: () => act(() => app.render(null)),
    switchSession: (change = "both") => render(
      change === "identity" ? fetcher : (...args) => fetcher(...args),
      change === "fetcher" ? null : {
        key: "new-user", actor_id: "new-actor", roles: ["sales_supervisor"], actor_type: "human",
      },
    ),
  };
}

test("two clicks before React commits submit only one pending release", async t => {
  const pending = Promise.withResolvers();
  const send = t.mock.fn(() => pending.promise);
  timeline(t, send)(ready());
  const action = release();
  act(() => {
    action.click();
    action.click();
  });
  assert.equal(send.mock.callCount(), 1);
  assert.deepEqual(send.mock.calls[0].arguments, [first.id, '"3"']);
  assert.ok(action.disabled);
  assert.match(main.querySelector('[role="status"]').textContent, /釋出.*處理中.*3/);
  await act(async () => pending.resolve());
  assert.ok(!release().disabled);
  assert.doesNotMatch(main.textContent, /處理中|釋出成功|已釋出/);
});

for (const state of [
  { kind: "stale", value: [first], message: "資料過期" },
  failedState(new M11ApiError({ ...problem, status: 412, current_version: 4 }), [first]),
]) {
  test(`${state.kind} only permits reloading, even with an old release grant`, t => {
    const send = t.mock.fn(), reload = t.mock.fn();
    timeline(t, send, reload)(state);
    assert.ok(release().disabled);
    act(() => release().click());
    const refresh = button(state.kind === "stale" ? "重新整理" : "重載與檢視差異");
    assert.equal(refresh.type, "button");
    act(() => refresh.click());
    assert.equal(reload.mock.callCount(), 1);
    assert.equal(send.mock.callCount(), 0);
  });
}

test("failed history read exposes a read-only retry and preserves the correlation reference", t => {
  const send = t.mock.fn(), reload = t.mock.fn();
  timeline(t, send, reload)(failedState(new M11ApiError(problem)));
  assert.match(main.querySelector('[role="alert"]').textContent, /history_unavailable.*synthetic-read/);
  assert.doesNotMatch(main.textContent, /private detail/);
  assert.equal(main.querySelectorAll("button").length, 1);
  assert.equal(button("重試").type, "button");
  act(() => button("重試").click());
  assert.equal(reload.mock.callCount(), 1);
  assert.equal(send.mock.callCount(), 0);
});

test("UI-23 retries only the failed history GET and reassesses access on the response", async t => {
  const retry = Promise.withResolvers();
  let attempts = 0;
  const { reads, posts } = await transfers(t, () => ++attempts === 1
    ? Response.json(problem, { status: 503 }) : retry.promise);
  await choose(first);
  assert.match(main.textContent, /history_unavailable.*synthetic-read/);
  await act(async () => button("重試").click());
  assert.match(main.textContent, /時間軸載入中/);
  assert.equal(release(), undefined);
  outside.focus();
  await act(async () => retry.resolve(page([{ ...first, allowed_actions: [] }])));
  assert.equal(document.activeElement, outside);
  assert.ok(release().disabled);
  act(() => release().click());
  assert.deepEqual(reads, [poolPath, historyPath(first), historyPath(first)]);
  assert.equal(posts.length, 0);
});

test("UI-23 ignores an old history retry after customer change, denial and unmount", async t => {
  const retry = Promise.withResolvers(), late = Promise.withResolvers();
  let attempts = 0;
  const { reads, posts, remove } = await transfers(t, row => {
    if (row === second) return page([second]);
    switch (++attempts) {
      case 1: return Response.json(problem, { status: 503 });
      case 2: return retry.promise;
      case 3: return Response.json({ ...problem, status: 403 }, { status: 403 });
      default: return late.promise;
    }
  });
  await choose(first);
  await act(async () => button("重試").click());
  await choose(second);
  outside.focus();
  await act(async () => retry.resolve(page([first])));
  assert.equal(document.activeElement, outside);
  assert.match(main.textContent, /sales-b/);
  assert.doesNotMatch(main.textContent, /sales-a|history_unavailable/);
  await choose(first);
  assert.match(main.textContent, /沒有權限.*synthetic-read/);
  assert.doesNotMatch(main.textContent, /sales-a|sales-b|重試|釋出/);
  await choose(first);
  remove();
  await act(async () => late.resolve(page([first])));
  assert.equal(main.childElementCount, 0);
  assert.equal(document.activeElement, outside);
  assert.deepEqual(reads, [poolPath, ...[first, first, second, first, first].map(historyPath)]);
  assert.equal(posts.length, 0);
});

test("synchronous reentry and a newer version stay locked through loading until the callback settles", async t => {
  const pending = Promise.withResolvers();
  const calls = [];
  const render = timeline(t, async (...args) => {
    calls.push(args);
    if (calls.length === 1) {
      // HTMLElement.click() itself suppresses recursive click() calls.
      release().dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
      await pending.promise;
    }
  });
  render(ready());
  act(() => release().click());
  assert.equal(calls.length, 1);
  render({ kind: "loading" });
  assert.equal(release(), undefined);
  render(ready({ ...first, version: 4 }));
  assert.match(main.querySelector('[role="status"]').textContent, /處理中.*版本 3/);
  assert.ok(release().disabled);
  act(() => release().click());
  outside.focus();
  await act(async () => pending.resolve());
  assert.equal(document.activeElement, outside);
  assert.deepEqual(calls, [[first.id, '"3"']]);
  assert.ok(!release().disabled);
  await act(async () => release().click());
  assert.deepEqual(calls, [[first.id, '"3"'], [first.id, '"4"']]);
});

test("a rejected callback offers a read-only check without disclosing details or replaying the request", async t => {
  const pending = Promise.withResolvers();
  const send = t.mock.fn(() => pending.promise), reload = t.mock.fn();
  const render = timeline(t, send, reload);
  render(ready());
  act(() => release().click());
  outside.focus();
  await act(async () => pending.reject(new Error("private detail")));
  assert.equal(document.activeElement, outside);
  assert.match(main.querySelector('[role="alert"]').textContent, /尚未確認/);
  assert.doesNotMatch(main.textContent, /處理中|成功|已釋出|private detail/);
  assert.ok(release().disabled);
  act(() => button("重新整理").click());
  assert.equal(reload.mock.callCount(), 1);
  render({ kind: "loading" });
  render(ready({ ...first, version: 4 }));
  assert.equal(send.mock.callCount(), 1);
  assert.equal(main.querySelector('[role="alert"]'), null);
  assert.ok(!release().disabled);
  send.mock.mockImplementation(async () => {});
  await act(async () => release().click());
  assert.deepEqual(send.mock.calls[1].arguments, [first.id, '"4"']);
});

for (const outcome of ["resolve", "reject"]) {
  test(`${outcome} cannot restore a revoked action or enable a historical row`, async t => {
    const pending = Promise.withResolvers();
    const send = t.mock.fn(() => pending.promise);
    const render = timeline(t, send);
    render(ready());
    act(() => release().click());
    render(ready({ ...first, allowed_actions: [] }));
    await act(async () => pending[outcome]());
    assert.ok(release().disabled);
    act(() => release().click());
    assert.doesNotMatch(main.textContent, /處理中|已釋出|成功|尚未確認/);
    for (const state of ["released", "superseded", "departure"]) {
      render(ready({ ...first, state, valid_until: first.updated_at }));
      assert.equal(release(), undefined);
    }
    render(failedState(new M11ApiError({ ...problem, status: 404 })));
    assert.doesNotMatch(main.textContent, /sales-a|重試|釋出/);
    assert.equal(send.mock.callCount(), 1);
    render(ready({ ...first, version: 5 }));
    assert.ok(!release().disabled);
  });
}

test("switching customers keeps requests independent, including returning to an in-flight assignment", async t => {
  const a = Promise.withResolvers(), b = Promise.withResolvers();
  const send = t.mock.fn(id => id === first.id ? a.promise : b.promise);
  const render = timeline(t, send);
  render(ready());
  act(() => release().click());
  render(ready(second));
  assert.ok(!release().disabled);
  act(() => release().click());
  render(ready({ ...first, version: 4 }));
  assert.ok(release().disabled);
  act(() => release().click());
  render(ready(second));
  outside.focus();
  await act(async () => a.reject(new Error("former customer")));
  assert.equal(document.activeElement, outside);
  assert.ok(release().disabled);
  assert.match(main.textContent, /sales-b.*處理中.*版本 7/);
  assert.doesNotMatch(main.textContent, /sales-a|former customer|尚未確認/);
  await act(async () => b.resolve());
  assert.ok(!release().disabled);
  assert.deepEqual(send.mock.calls.map(call => call.arguments), [[first.id, '"3"'], [second.id, '"7"']]);
});

test("late settlement after unmount cannot clear a new lock or move focus", async t => {
  const old = Promise.withResolvers(), current = Promise.withResolvers();
  const send = t.mock.fn(() => current.promise);
  send.mock.mockImplementationOnce(() => old.promise);
  const render = timeline(t, send);
  render(ready());
  act(() => release().click());
  render(null);
  render(ready());
  act(() => release().click());
  outside.focus();
  await act(async () => old.reject(new Error("former request")));
  assert.equal(document.activeElement, outside);
  assert.equal(main.querySelector('[role="alert"]'), null);
  assert.ok(release().disabled);
  render(null);
  await act(async () => current.resolve());
  assert.equal(main.childElementCount, 0);
  assert.equal(send.mock.callCount(), 2);
});

test("a delayed rejection of the old version does not block an explicitly authorized newer version", async t => {
  const pending = Promise.withResolvers();
  const send = t.mock.fn(async () => {});
  send.mock.mockImplementationOnce(() => pending.promise);
  const render = timeline(t, send);
  render(ready());
  act(() => release().click());
  render(ready({ ...first, version: 6 }));
  assert.ok(release().disabled);
  await act(async () => pending.reject(new Error("former version")));
  assert.ok(!release().disabled);
  assert.equal(main.querySelector('[role="alert"]'), null);
  assert.equal(send.mock.callCount(), 1);
  await act(async () => release().click());
  assert.deepEqual(send.mock.calls[1].arguments, [first.id, '"6"']);
});

test("reused assignment IDs in another tenant do not inherit locks or unconfirmed results", async t => {
  const old = Promise.withResolvers();
  const send = t.mock.fn(async () => {});
  send.mock.mockImplementationOnce(() => old.promise);
  const render = timeline(t, send);
  render(ready());
  act(() => release().click());
  render(ready({ ...first, tenant_id: "tenant-b" }));
  assert.ok(!release().disabled);
  await act(async () => old.reject(new Error("other tenant")));
  assert.equal(main.querySelector('[role="alert"]'), null);
  await act(async () => release().click());
  assert.equal(send.mock.callCount(), 2);
});

test("UI-23 sends one versioned release through a same-customer refresh and renders the authoritative history", async t => {
  const result = Promise.withResolvers();
  let version = 2;
  const { reads, posts } = await transfers(t, row => {
    version++;
    return page([{ ...row, version, ...(version === 5
      ? { state: "released", allowed_actions: [], valid_until: "2026-12-02T00:00:00Z" } : {}) }]);
  }, result.promise);
  await choose(first);
  act(() => {
    release().click();
    release().click();
  });
  await choose(first);
  assert.equal(release().type, "button");
  assert.ok(release().disabled);
  assert.match(main.textContent, /處理中.*版本 3/);
  act(() => release().click());
  assert.equal(posts.length, 1);
  const [{ url, headers, body }] = posts;
  assert.equal(url, "/api/v1/ownership/assignments/assignment-a/release");
  assert.equal(headers.get("If-Match"), '"3"');
  assert.match(headers.get("Idempotency-Key"), /^release_maintenance_owner:[a-f0-9-]+$/);
  assert.deepEqual(body, { reason_code: "handoff" });
  outside.focus();
  await act(async () => result.resolve(Response.json({ id: "pool-a" }, { status: 201 })));
  assert.equal(document.activeElement, outside);
  assert.deepEqual(reads, [poolPath, historyPath(first), historyPath(first), poolPath, historyPath(first)]);
  assert.equal(posts.length, 1);
  assert.match(main.textContent, /released/);
  assert.equal(release(), undefined);
  assert.doesNotMatch(main.textContent, /處理中|釋出成功/);
});

test("P3 UI-23 blocks another click on the rejected version after a 412", async t => {
  const result = Promise.withResolvers();
  let current = first;
  const { reads, posts } = await transfers(t, () => page([current]), attempt => attempt === 1
    ? result.promise : Response.json({ id: "pool-a" }, { status: 201 }));
  await choose(first);
  act(() => release().click());
  outside.focus();
  await act(async () => result.resolve(Response.json({
    ...problem, status: 412, code: "stale_version", current_version: 4, correlation_id: "synthetic-412",
  }, { status: 412 })));
  assert.match(main.querySelector(".action-error").textContent, /stale_version.*synthetic-412/);
  assert.equal(document.activeElement, outside);
  assert.doesNotMatch(main.textContent, /釋出成功|已釋出|處理中/);
  assert.deepEqual(reads, [poolPath, historyPath(first)]);
  assert.equal(posts.length, 1);
  const disabled = release().disabled;
  const canReload = !!button("重載與檢視差異");
  await act(async () => release().click());
  assert.deepEqual({ disabled, canReload, versions: posts.map(post => post.headers.get("If-Match")) },
    { disabled: true, canReload: true, versions: ['"3"'] });
  assert.doesNotMatch(main.textContent, /private detail/);
  current = { ...first, version: 4, allowed_actions: [] };
  await act(async () => button("重載與檢視差異").click());
  assert.deepEqual(reads, [poolPath, historyPath(first), historyPath(first)]);
  assert.match(main.textContent, /版本 3.*版本 4/);
  assert.ok(release().disabled);
  current = { ...first, version: 5 };
  await choose(first);
  assert.equal(posts.length, 1);
  assert.ok(!release().disabled);
  current = { ...first, version: 6, state: "released", allowed_actions: [], valid_until: first.updated_at };
  await act(async () => release().click());
  assert.deepEqual(posts.map(post => post.headers.get("If-Match")), ['"3"', '"5"']);
  assert.notEqual(posts[0].headers.get("Idempotency-Key"), posts[1].headers.get("Idempotency-Key"));
  assert.equal(release(), undefined);
});

test("unmounting UI-23 before a late release response leaves the next screen alone", async t => {
  const result = Promise.withResolvers();
  const { reads, posts, remove } = await transfers(t, row => page([row]), result.promise);
  await choose(first);
  act(() => release().click());
  remove();
  outside.focus();
  await act(async () => result.resolve(Response.json({ id: "pool-a" }, { status: 201 })));
  assert.equal(main.childElementCount, 0);
  assert.equal(document.activeElement, outside);
  assert.deepEqual(reads, [poolPath, historyPath(first)]);
  assert.equal(posts.length, 1);
});

for (const [id, status] of [["P1", 412], ["P2", 201]]) {
  test(`${id} UI-23 ignores a former customer's late POST ${status}`, async t => {
    const response = Promise.withResolvers();
    const { reads, posts } = await transfers(t, row => page([row]), response.promise);
    await choose(first);
    act(() => release().click());
    await choose(second);
    assert.match(main.textContent, /sales-b/);
    assert.deepEqual(reads, [poolPath, historyPath(first), historyPath(second)]);
    outside.focus();
    await act(async () => response.resolve(status === 201
      ? Response.json({ id: "entry-a" }, { status })
      : Response.json({ ...problem, status, code: "stale_version", current_version: 4, correlation_id: "old-a" }, { status })));
    assert.equal(document.activeElement, outside);
    assert.equal(posts.length, 1);
    assert.match(main.textContent, /sales-b/);
    assert.doesNotMatch(main.textContent, /sales-a|private detail|old-a|stale_version|尚未確認/);
    assert.equal(main.querySelector(".action-error"), null);
    assert.ok(!release().disabled);
    assert.deepEqual(reads, [poolPath, historyPath(first), historyPath(second)]);
  });
}

test("R1 a rejected 412 callback keeps stale reads locked until the indicated version and grant arrive", async t => {
  const send = t.mock.fn(async () => {}), reload = t.mock.fn();
  send.mock.mockImplementationOnce(async () => {
    throw new M11ApiError({ ...problem, status: 412, code: "stale_version", current_version: 5, correlation_id: "conflict-a" });
  });
  const render = timeline(t, send, reload);
  render(ready());
  await act(async () => release().click());
  assert.match(main.querySelector('[role="alert"]').textContent, /版本 3.*版本 5/);
  assert.match(main.textContent, /stale_version.*conflict-a/);
  assert.doesNotMatch(main.textContent, /private detail|成功|尚未確認/);
  for (const version of [3, 4]) {
    assert.ok(release().disabled);
    act(() => release().click());
    act(() => button("重載與檢視差異").click());
    render({ kind: "loading" });
    render(ready({ ...first, version: version + 1, allowed_actions: version === 4 ? [] : first.allowed_actions }));
  }
  assert.ok(release().disabled);
  assert.equal(reload.mock.callCount(), 2);
  assert.equal(send.mock.callCount(), 1);
  render(ready({ ...first, version: 6 }));
  assert.ok(!release().disabled);
  assert.equal(main.querySelector('[role="alert"]'), null);
  await act(async () => release().click());
  assert.deepEqual(send.mock.calls.map(call => call.arguments), [[first.id, '"3"'], [first.id, '"6"']]);
});

test("R2 an unknown release survives a failed read and an unchanged authorized version", async t => {
  const send = t.mock.fn(async () => { throw new Error("private detail"); });
  const reload = t.mock.fn();
  const render = timeline(t, send, reload);
  render(ready());
  await act(async () => release().click());
  act(() => button("重新整理").click());
  render({ kind: "loading" });
  render(failedState(new M11ApiError(problem)));
  act(() => button("重試").click());
  render({ kind: "loading" });
  render(ready());
  assert.ok(release().disabled);
  act(() => release().click());
  assert.match(main.textContent, /尚未確認/);
  assert.doesNotMatch(main.textContent, /private detail|成功/);
  assert.equal(send.mock.callCount(), 1);
  assert.equal(reload.mock.callCount(), 2);
  render(ready(second));
  assert.ok(!release().disabled);
  assert.doesNotMatch(main.textContent, /尚未確認/);
  render(ready({ ...first, version: 4 }));
  assert.ok(!release().disabled);
});

test("P4 UI-23 recovers a lost POST response with history GETs only", async t => {
  let current = first;
  const { reads, posts } = await transfers(t, () => page([current]), async () => {
    throw new TypeError("private detail");
  });
  await choose(first);
  await act(async () => release().click());
  assert.ok(release().disabled);
  assert.match(main.textContent, /尚未確認/);
  assert.doesNotMatch(main.textContent, /private detail|已釋出|成功/);
  await act(async () => button("重新整理").click());
  assert.ok(release().disabled);
  await act(async () => release().click());
  assert.equal(posts.length, 1);
  current = { ...first, version: 4 };
  await act(async () => button("重新整理").click());
  assert.ok(!release().disabled);
  assert.deepEqual(reads, [poolPath, historyPath(first), historyPath(first), historyPath(first)]);
  assert.equal(posts.length, 1);
});

test("P5 UI-23 ignores a late success after leaving and returning to the same customer", async t => {
  const result = Promise.withResolvers();
  const { reads, posts } = await transfers(t, row => page([row]), result.promise);
  await choose(first);
  act(() => release().click());
  await choose(second);
  await choose(first);
  assert.ok(release().disabled);
  const before = [...reads];
  await act(async () => result.resolve(Response.json({ id: "pool-a" }, { status: 201 })));
  assert.deepEqual(reads, before);
  assert.equal(posts.length, 1);
  assert.match(main.textContent, /sales-a/);
  assert.doesNotMatch(main.textContent, /sales-b|處理中|已釋出|成功/);
  assert.ok(release().disabled);
  await act(async () => button("重新整理").click());
  assert.deepEqual(reads, [...before, historyPath(first)]);
  assert.ok(release().disabled);
  assert.equal(posts.length, 1);
});

test("P6 UI-23 ignores a former session's 412 on the same customer", async t => {
  const result = Promise.withResolvers();
  const { reads, posts, switchSession } = await transfers(t, row => page([row]), result.promise);
  await choose(first);
  act(() => release().click());
  await switchSession();
  await choose(first);
  assert.match(main.textContent, /sales-a/);
  const before = [...reads];
  await act(async () => result.resolve(Response.json({
    ...problem, status: 412, code: "stale_version", current_version: 4, correlation_id: "old-session",
  }, { status: 412 })));
  assert.doesNotMatch(main.textContent, /private detail|old-session|stale_version|尚未確認|處理中/);
  assert.ok(!release().disabled);
  assert.deepEqual(reads, before);
  assert.equal(posts.length, 1);
});

for (const [id, outcome] of [["P7", "412"], ["P8", "lost response"]]) {
  test(`${id} UI-23 keeps v3 locked after A → B → A and a late ${outcome}`, async t => {
    const result = Promise.withResolvers();
    let current = first;
    const { reads, posts } = await transfers(t, row => page([row === first ? current : row]),
      attempt => attempt === 1 ? result.promise : new Promise(() => {}));
    await choose(first);
    act(() => release().click());
    await choose(second);
    assert.ok(!release().disabled);
    await choose(first);
    assert.ok(release().disabled);
    act(() => release().click());
    outside.focus();
    await act(async () => {
      if (outcome === "412") result.resolve(Response.json({
        ...problem, status: 412, code: "stale_version", current_version: 4, correlation_id: "former-selection",
      }, { status: 412 }));
      else result.reject(new TypeError("lost"));
    });
    assert.equal(document.activeElement, outside);
    assert.match(main.textContent, /sales-a/);
    assert.doesNotMatch(main.textContent, /sales-b|private detail|lost|stale_version|former-selection|處理中|成功|已釋出/);
    if (outcome === "412") assert.doesNotMatch(main.textContent, /尚未確認/);
    const initialReads = [poolPath, historyPath(first), historyPath(second), historyPath(first)];
    assert.deepEqual(reads, initialReads);
    assert.equal(posts.length, 1);
    const disabled = release().disabled;
    await act(async () => release().click());
    assert.deepEqual({ disabled, versions: posts.map(post => post.headers.get("If-Match")) },
      { disabled: true, versions: ['"3"'] });

    const reload = () => button(outcome === "412" ? "重載與檢視差異" : "重新整理");
    assert.equal(reload().type, "button");
    await act(async () => reload().click());
    assert.ok(release().disabled);
    current = { ...first, version: 4, allowed_actions: [] };
    await act(async () => reload().click());
    assert.ok(release().disabled);
    await act(async () => release().click());
    current = { ...first, version: 4 };
    await choose(first);
    assert.deepEqual(reads, [...initialReads, historyPath(first), historyPath(first), historyPath(first)]);
    assert.equal(posts.length, 1);
    assert.ok(!release().disabled);
    await act(async () => release().click());
    assert.deepEqual(posts.map(post => post.headers.get("If-Match")), ['"3"', '"4"']);
    assert.notEqual(posts[0].headers.get("Idempotency-Key"), posts[1].headers.get("Idempotency-Key"));
  });
}

test("P9 UI-23 preserves the conflict version when A's response arrives on B before returning to A", async t => {
  const result = Promise.withResolvers();
  let current = first;
  const { reads, posts } = await transfers(t, row => page([row === first ? current : row]), result.promise);
  await choose(first);
  act(() => release().click());
  await choose(second);
  await act(async () => result.resolve(Response.json({
    ...problem, status: 412, code: "stale_version", current_version: 5, correlation_id: "former-selection",
  }, { status: 412 })));
  assert.match(main.textContent, /sales-b/);
  assert.equal(main.querySelector('[role="alert"]'), null);
  assert.ok(!release().disabled);
  current = { ...first, version: 4 };
  await choose(first);
  assert.ok(release().disabled);
  assert.doesNotMatch(main.textContent, /private detail|stale_version|former-selection/);
  current = { ...first, version: 5 };
  await act(async () => button("重載與檢視差異").click());
  assert.ok(!release().disabled);
  assert.deepEqual(reads, [poolPath, historyPath(first), historyPath(second), historyPath(first), historyPath(first)]);
  assert.equal(posts.length, 1);
});

for (const change of ["identity", "fetcher"]) {
  test(`UI-23 isolates a new pending release when only the ${change} changes`, async t => {
    const old = Promise.withResolvers(), current = Promise.withResolvers();
    const { reads, posts, switchSession } = await transfers(t, row => page([row]), attempt =>
      attempt === 1 ? old.promise : current.promise);
    await choose(first);
    act(() => release().click());
    await switchSession(change);
    assert.equal(Boolean(release()), false);
    assert.doesNotMatch(main.textContent, /sales-a|處理中/);
    await choose(first);
    assert.ok(!release().disabled);
    act(() => release().click());
    assert.equal(posts.length, 2);
    assert.notEqual(posts[0].headers.get("Idempotency-Key"), posts[1].headers.get("Idempotency-Key"));
    outside.focus();
    await act(async () => old.resolve(Response.json({ id: "old-entry" }, { status: 201 })));
    assert.equal(document.activeElement, outside);
    assert.match(main.textContent, /處理中.*版本 3/);
    assert.ok(release().disabled);
    act(() => release().click());
    await act(async () => current.reject(new TypeError("private detail")));
    assert.match(main.textContent, /尚未確認/);
    assert.doesNotMatch(main.textContent, /private detail|成功|處理中/);
    assert.deepEqual(reads, [poolPath, historyPath(first), poolPath, historyPath(first)]);
    assert.equal(posts.length, 2);
  });
}
