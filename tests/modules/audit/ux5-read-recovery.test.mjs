import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const React = require("react");
const { act, createElement } = React;
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.audit-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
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
const summary = (n, title) => ({
  id: id(n), title, kind: "annual", state: "draft", version: 1, lead_id: id(3), reviewer_id: id(4),
});
const a = summary(1, "甲計畫");
const b = summary(2, "乙計畫");
const workspace = (...plans) => ({ plans, assignments: [], reviewers: [], owners: [], next_cursor: null });
const detail = plan => ({
  ...plan, objective: plan.title + "查核目的", policy_status: "TBD", allowed_actions: [],
  tenant_id: id(5), created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
  period_start: "2026-01-01", period_end: "2026-12-01", scope_sha256: "a".repeat(64),
  scopes: [{ aggregate_type: "control_exception", aggregate_id: id(6) }],
  approval: null, samples: [], workpapers: [], findings: [], evidence_pack: null, report: null,
});
const path = plan => "/plans/" + plan.id;
const page = () => document.body.textContent;
const alert = () => document.querySelector('[role="alert"]');
async function click(label, within = document) {
  const button = [...within.querySelectorAll("button")].find(item => item.textContent.startsWith(label));
  assert.ok(button && !button.disabled, "可操作的按鈕 " + label);
  await act(async () => button.click());
}

// Keep the real AuditApi response handling. The transport deliberately settles
// even after cancellation, just as an already buffered response can.
function source() {
  const reads = [];
  const api = new AuditApi((url, { signal, method = "GET" }) => {
    const { promise, resolve, reject } = Promise.withResolvers();
    reads.push({
      url, method, signal,
      succeed: data => act(async () => resolve(Response.json(data))),
      fail: message => act(async () => reject(new Error(message))),
      deny: () => act(async () => resolve(Response.json({ code: "AUTHORIZATION_DENIED" }, { status: 403 }))),
    });
    return promise;
  });
  function take(...paths) {
    assert.deepEqual(reads.map(r => [r.method, r.url]), paths.map(p => ["GET", "/api/v1/audit" + p]));
    return reads.splice(0);
  }
  return { api, take };
}

async function mount(t) {
  const app = createRoot(document.querySelector("main"));
  const render = api => act(async () => app.render(createElement(AuditWorkbench, { api })));
  const remove = () => act(async () => app.render(null));
  t.after(async () => { await act(async () => app.unmount()); });
  const first = source();
  await render(first.api);
  const [initial] = first.take("/workspace");
  return { initial, take: first.take, render, remove };
}

for (const outcome of ["success", "failure"]) {
  const settle = (read, data) => outcome === "success" ? read.succeed(data) : read.fail("舊讀取失敗");

  test("select B while A is pending, then ignore late A " + outcome, async t => {
    const { initial, take } = await mount(t);
    await initial.succeed(workspace(a, b));
    await click(a.title);
    const [old] = take(path(a));
    await click(b.title);
    const [current] = take(path(b));
    assert.equal(old.signal.aborted, true);
    await current.succeed(detail(b));
    assert.match(page(), /乙計畫查核目的/);
    const before = page();
    await settle(old, detail(a));
    assert.equal(page(), before);
    assert.match(document.querySelector('[aria-pressed="true"]').textContent, /乙計畫/);
    assert.equal(alert(), null);
    take();
  });

  test("new API workspace survives late old workspace " + outcome, async t => {
    const { initial, render } = await mount(t);
    const next = source();
    await render(next.api);
    assert.equal(initial.signal.aborted, true);
    const [current] = next.take("/workspace");
    await current.succeed(workspace(b));
    assert.match(page(), /乙計畫/);
    const before = page();
    await settle(initial, workspace(a));
    assert.equal(page(), before);
    assert.equal(alert(), null);
    next.take();
  });

  test("same plan ID on a new API ignores old detail " + outcome, async t => {
    const { initial, take, render } = await mount(t);
    await initial.succeed(workspace(a));
    await click(a.title);
    const [old] = take(path(a));
    const next = source();
    await render(next.api);
    assert.equal(old.signal.aborted, true);
    const [list] = next.take("/workspace");
    await list.succeed(workspace(a));
    await click(a.title);
    const [current] = next.take(path(a));
    await current.succeed({ ...detail(a), objective: "新身分的查核目的" });
    await settle(old, detail(a));
    assert.match(page(), /新身分的查核目的/);
    assert.doesNotMatch(page(), /甲計畫查核目的/);
    assert.equal(alert(), null);
    next.take();
  });

  test("unmount cancels both reads and neither setter runs on late " + outcome, async t => {
    // React silently ignores updates to detached trees. Observe calls while
    // forwarding to the real hooks and setters, including before unmount.
    const useState = React.useState;
    let writes = 0;
    t.mock.method(React, "useState", (...args) => {
      const [value, setValue] = useState(...args);
      return [value, update => { writes++; setValue(update); }];
    });
    const { initial, take, remove } = await mount(t);
    await initial.succeed(workspace(a));
    await click(a.title);
    const [old] = take(path(a));
    await click("重新載入");
    assert.equal(old.signal.aborted, true);
    const [list, plan] = take("/workspace", path(a));
    await remove();
    assert.ok(writes > 0);
    assert.ok(list.signal.aborted && plan.signal.aborted);
    const before = writes;
    await settle(list, workspace(a));
    await settle(plan, detail(a));
    await old.fail("更早的讀取失敗");
    assert.equal(writes, before);
    assert.equal(page(), "");
    take();
  });
}

test("switching API drops the loaded page, selection and detail before fetching", async t => {
  const { initial, take, render } = await mount(t);
  await initial.succeed({ ...workspace(a), next_cursor: a.id });
  await click("下一頁");
  const [second] = take("/workspace?cursor=" + a.id);
  await second.succeed(workspace(b));
  await click(b.title);
  const [plan] = take(path(b));
  await plan.succeed(detail(b));
  assert.match(page(), /乙計畫查核目的/);
  const next = source();
  await render(next.api);
  assert.doesNotMatch(page(), /乙計畫|回第一頁|尚無指派/);
  assert.match(page(), /載入稽核工作區/);
  const [current] = next.take("/workspace");
  await current.succeed(workspace());
  assert.match(page(), /尚無指派/);
  assert.doesNotMatch(page(), /乙計畫|載入計畫/);
  next.take();
});

test("new API never inherits the previous failure or retries its selected plan", async t => {
  const { initial, take, render } = await mount(t);
  await initial.succeed(workspace(a));
  await click(a.title);
  const [plan] = take(path(a));
  await plan.deny();
  assert.match(alert().textContent, /權限/);
  const next = source();
  await render(next.api);
  const [list] = next.take("/workspace");
  await list.fail("新工作區失敗");
  assert.doesNotMatch(page(), /甲計畫|權限/);
  assert.match(alert().textContent, /新工作區失敗/);
  const last = source();
  await render(last.api);
  assert.equal(alert(), null);
  const [current] = last.take("/workspace");
  await current.succeed(workspace(b));
  assert.match(page(), /乙計畫/);
  assert.equal(alert(), null);
});

test("workspace retry clears the error during loading and reuses the failed cursor", async t => {
  const { initial, take } = await mount(t);
  await initial.succeed({ ...workspace(a), next_cursor: a.id });
  await click("下一頁");
  const [list] = take("/workspace?cursor=" + a.id);
  await list.fail("讀取清單失敗");
  assert.match(alert().textContent, /讀取清單失敗/);
  assert.doesNotMatch(page(), /甲計畫|尚無指派/);
  await click("重新載入");
  const [retry] = take("/workspace?cursor=" + a.id);
  assert.equal(alert(), null);
  assert.match(page(), /載入稽核工作區/);
  await retry.succeed(workspace(b));
  assert.match(page(), /乙計畫/);
  assert.equal(alert(), null);
  take();
});

test("changing page invalidates the previous selection even if its detail arrives later", async t => {
  const { initial, take } = await mount(t);
  await initial.succeed({ ...workspace(a), next_cursor: a.id });
  await click(a.title);
  const [old] = take(path(a));
  await click("下一頁");
  const [second] = take("/workspace?cursor=" + a.id);
  await second.succeed(workspace(b));
  await old.succeed(detail(a));
  assert.ok(old.signal.aborted);
  assert.match(page(), /乙計畫/);
  assert.doesNotMatch(page(), /甲計畫|載入計畫/);
  await click(b.title);
  const [current] = take(path(b));
  await current.fail("明細失敗");
  assert.match(alert().textContent, /明細失敗/);
  await click("回第一頁");
  assert.equal(alert(), null);
  const [first] = take("/workspace");
  await first.succeed(workspace(a));
  assert.doesNotMatch(page(), /乙計畫|載入計畫/);
  take();
});

test("retrying a failed workspace refresh does not repeat a successful detail read", async t => {
  const { initial, take } = await mount(t);
  await initial.succeed(workspace(a));
  await click(a.title);
  const [first] = take(path(a));
  await first.succeed(detail(a));
  await click("重新載入");
  const [list, plan] = take("/workspace", path(a));
  await plan.succeed({ ...detail(a), objective: "重讀成功" });
  await list.fail("清單失敗");
  assert.match(alert().textContent, /清單失敗/);
  assert.doesNotMatch(page(), /查核目的|載入計畫|重讀成功/);
  await click("重新載入", alert());
  const [retry] = take("/workspace");
  assert.equal(alert(), null);
  await retry.succeed(workspace(a));
  assert.match(page(), /重讀成功/);
  assert.equal(alert(), null);
  take();
});

test("retry the failed detail in place without another workspace request", async t => {
  const { initial, take } = await mount(t);
  await initial.succeed(workspace(a, b));
  await click(a.title);
  const [first] = take(path(a));
  await first.fail("讀取明細失敗");
  assert.match(alert().textContent, /讀取明細失敗/);
  assert.match(page(), /乙計畫/);
  await click("重新載入", alert());
  const [retry] = take(path(a));
  assert.equal(alert(), null);
  assert.match(page(), /載入計畫/);
  await retry.succeed(detail(a));
  assert.match(page(), /甲計畫查核目的/);
  assert.equal(alert(), null);
  take();
});

test("reselecting a plan hides stale detail and a late success cannot mask denial", async t => {
  const { initial, take } = await mount(t);
  await initial.succeed(workspace(a, b));
  await click(a.title);
  const [first] = take(path(a));
  await first.succeed(detail(a));
  await click(a.title);
  const [again] = take(path(a));
  assert.doesNotMatch(page(), /甲計畫查核目的/);
  await click(b.title);
  const [current] = take(path(b));
  await current.deny();
  await again.succeed(detail(a));
  assert.match(alert().textContent, /權限/);
  assert.doesNotMatch(page(), /查核目的/);
  await click(a.title);
  assert.equal(alert(), null);
  const [retry] = take(path(a));
  await retry.succeed(detail(a));
  assert.match(page(), /甲計畫查核目的/);
  take();
});
