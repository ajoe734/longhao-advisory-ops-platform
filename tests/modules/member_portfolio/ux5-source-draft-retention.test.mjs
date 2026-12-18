// Exercise the real /entitlements route, forms and HTTP client. Only transport is synthetic.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { act, createElement } = require("react");
let out;
test.before(async () => {
  out = await mkdtemp(fileURLToPath(new URL(".ux5-source-draft-", admin)));
  await build({
    root: fileURLToPath(admin), configFile: false, logLevel: "error",
    build: {
      outDir: out,
      lib: { entry: "src/App.tsx", formats: ["es"], fileName: () => "app.js" },
      rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] },
    },
  });
});
test.after(async () => { if (out) await rm(out, { recursive: true, force: true }); });

const base = "/api/v1/member-portfolio-workspaces";
const contract = "10000000-0000-4000-8000-000000000001";
const other = "10000000-0000-4000-8000-000000000002";
const source = "20000000-0000-4000-8000-000000000001";
const advisor = "30000000-0000-4000-8000-000000000001";
const assigned = "30000000-0000-4000-8000-000000000002";
const save = "儲存來源與 Agent 關聯";
const back = "返回契約清單";
const discard = "捨棄來源草稿";
const retry = "重送原請求";
const reapply = "重新套入仍有效內容";

function workspace(contract_id) {
  return {
    contract_id, customer_id: "40000000-0000-4000-8000-000000000001", member_portfolio_ref: null,
    version: 2, status: "source_required", policy_status: "TBD", policy_version: "synthetic-v1",
    policy_sha256: "a".repeat(64), policy_text: "合成測試用途",
    authorization: {
      id: "50000000-0000-4000-8000-000000000001", version: 1, scopes: ["member_portfolio_analysis"],
      profile_version: 1, policy_version: "synthetic-v1", recorded_at: "2026-12-01T00:00:00Z",
    },
    authorization_history: [], portfolio: null, source_history: [],
    entitlement_id: "60000000-0000-4000-8000-000000000001", entitlement_valid_until: "2027-01-01T00:00:00Z",
    decisions: [], adoption_reports: [], allowed_actions: ["bind_member_portfolio_source"],
  };
}

function bound(version, advisor_id = assigned) {
  const portfolio = {
    member_portfolio_ref: "70000000-0000-4000-8000-000000000001", advisor_id, profile_version: 1,
    agent_ref: "synthetic-agent", source_snapshot_id: "20000000-0000-4000-8000-000000000002",
    source_ref: "synthetic-source", source_kind: "authorized_member_snapshot",
    source_as_of: "2026-12-02T00:00:00Z", source_received_at: "2026-12-02T01:00:00Z",
    source_valid_until: "2027-01-01T00:00:00Z", source_sha256: "b".repeat(64),
    investment_condition_ref: "synthetic-conditions", bound_at: "2026-12-02T02:00:00Z",
  };
  return { ...workspace(contract), version, status: "active", portfolio,
    member_portfolio_ref: portfolio.member_portfolio_ref, source_history: [portfolio] };
}

async function mount(t) {
  const { window } = new JSDOM("<main></main>", { url: "https://example.invalid/admin/?as=supervisor-a#/entitlements" });
  Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
  // React DOM detects input event support at import time.
  const { createRoot } = require("react-dom/client");
  const root = createRoot(document.querySelector("main"));
  const originalFetch = globalThis.fetch;
  t.after(() => {
    act(() => root.unmount());
    window.close();
    globalThis.fetch = originalFetch;
  });
  const identities = ["supervisor-a", "supervisor-b"].map(key => ({
    key, label: key, roles: ["member_portfolio_supervisor"], authorization: key,
  }));
  const ui = { posts: [], reads: [], row: workspace(contract), other: workspace(other) };
  globalThis.fetch = async (url, init = {}) => {
    if (init.method === "POST") {
      const headers = new Headers(init.headers);
      ui.posts.push({ url, match: headers.get("If-Match"), key: headers.get("Idempotency-Key"), body: init.body });
      return ui.post ? ui.post() : new Response(null, { status: 500 });
    }
    if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M02", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    if (url === "/api/v1/work-items") return Response.json({ items: [] });
    ui.reads.push(url);
    if (url === base) {
      const items = [ui.row, ui.other].map(({ contract_id, customer_id, member_portfolio_ref, version, status }) =>
        ({ contract_id, customer_id, member_portfolio_ref, version, status }));
      return Response.json({ items, next_cursor: null });
    }
    if (url === base + "/" + contract) return ui.detail ? ui.detail() : Response.json(ui.row);
    if (url === base + "/" + other) return Response.json(ui.other);
    throw new Error("Unexpected GET " + url);
  };
  const { App } = await import(pathToFileURL(join(out, "app.js")).href);
  await act(async () => root.render(createElement(App)));
  await flush();
  assert.ok(document.querySelector("#ux4-12"), document.body.textContent);
  return ui;
}

async function flush() {
  // Let a mount or receipt and the subsequent resource GET each reach React.
  for (let i = 0; i < 2; i++) await act(async () => { await new Promise(resolve => setImmediate(resolve)); });
}
const text = () => document.querySelector("#ux4-12").textContent;
const button = label => [...document.querySelectorAll("#ux4-12 button")].find(el => el.textContent === label);
async function click(label) {
  const target = button(label);
  assert.ok(target && !target.disabled, "Expected enabled button " + label);
  await act(async () => target.click());
  await flush();
}
const input = label => [...document.querySelectorAll("#ux4-12 label")].find(el => el.textContent === label)?.control;
const fields = () => [input("已驗證來源快照 ID"), input("指派顧問 ID")];
const values = () => fields().map(field => field?.value);
async function edit(snapshot = source, assignee = advisor) {
  const set = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  for (const [i, value] of [snapshot, assignee].entries()) {
    const field = fields()[i];
    assert.ok(field && !field.disabled);
    await act(async () => {
      set.call(field, value);
      field.dispatchEvent(new window.Event("input", { bubbles: true }));
    });
  }
  assert.deepEqual(values(), [snapshot, assignee]);
}

async function remount() {
  for (const hash of ["#/work", "#/entitlements"]) {
    await act(async () => {
      window.history.replaceState(null, "", hash);
      window.dispatchEvent(new window.Event("hashchange"));
    });
    await flush();
    assert.equal(!!document.querySelector("#ux4-12"), hash === "#/entitlements");
  }
}

async function login(key) {
  const select = document.querySelector(".identity select");
  await act(async () => {
    select.value = key;
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
  await flush();
  assert.equal(select.value, key);
}

function noDraftVisible() {
  assert.deepEqual(values(), [undefined, undefined]);
  for (const label of [save, discard, retry, reapply, "比較差異"]) assert.equal(button(label), undefined);
  assert.ok(!text().includes(source) && !text().includes(advisor));
}

function checkBind(ui, version, count = 1) {
  assert.equal(ui.posts.length, count);
  const post = ui.posts.at(-1);
  assert.equal(post.url, base + "/" + contract + "/portfolio");
  assert.equal(post.match, '"' + version + '"');
  assert.ok(post.key);
  assert.deepEqual(JSON.parse(post.body), { source_snapshot_id: source, advisor_id: advisor });
}

function success(ui, version) {
  ui.row = bound(version, advisor);
  ui.row.portfolio.source_snapshot_id = source;
  return Response.json({ contract_id: contract, version, adoption_report_id: null });
}

test("same version retains both unsent fields after returning to the list with zero POSTs", async t => {
  const ui = await mount(t);
  await click(contract);
  await edit();
  await click(back);
  assert.equal(document.activeElement, button(contract));
  await click(contract);
  assert.deepEqual(ui.reads, [base, base + "/" + contract, base, base + "/" + contract]);
  assert.equal(ui.posts.length, 0);
  assert.deepEqual(values(), [source, advisor]);
});

test("the full screen can unmount and each contract keeps only its own draft", async t => {
  const ui = await mount(t);
  await click(contract);
  await edit();
  await remount();
  noDraftVisible();
  await click(other);
  assert.deepEqual(values(), ["", ""]);
  await edit("partial", "");
  await click(back);
  await click(contract);
  assert.deepEqual(values(), [source, advisor]);
  await click(discard);
  assert.deepEqual(values(), ["", ""]);
  await remount();
  await click(other);
  assert.deepEqual(values(), ["partial", ""]);
  assert.ok(button(save).disabled);
  await click(back);
  await click(contract);
  assert.deepEqual(values(), ["", ""]);
  assert.equal(ui.posts.length, 0);
});

test("a new supervisor login and a later login by the original actor both start clean", async t => {
  const ui = await mount(t);
  await click(contract);
  await edit();
  await login("supervisor-b");
  await click(contract);
  assert.deepEqual(values(), ["", ""]);
  await edit("another", "different");
  await login("supervisor-a");
  await click(contract);
  assert.deepEqual(values(), ["", ""]);
  assert.equal(ui.posts.length, 0);
});

test("an explicitly cleared advisor stays empty until discard restores the server default", async t => {
  const ui = await mount(t);
  ui.row = bound(3);
  await click(contract);
  assert.deepEqual(values(), ["", assigned]);
  await edit(source, "");
  await click(back);
  await click(contract);
  assert.deepEqual(values(), [source, ""]);
  assert.ok(button(save).disabled);
  await click(discard);
  assert.deepEqual(values(), ["", assigned]);
  assert.equal(ui.posts.length, 0);
});

test("a newer list locks a regressed detail, then comparison and reapply require a separate current-version submit", async t => {
  const ui = await mount(t);
  await click(contract);
  await edit(" " + source, advisor + " ");
  ui.row = bound(3);
  ui.detail = () => Response.json(workspace(contract));
  await click(back);
  await click(contract);
  noDraftVisible();
  ui.detail = null;
  await click("重新讀取最新版本");
  assert.match(text(), /您看的版本 2・目前版本 3/);
  assert.equal(button(save), undefined);
  assert.equal(button(reapply), undefined);
  await click("比較差異");
  for (const value of [source, advisor, ui.row.portfolio.source_snapshot_id, assigned]) assert.ok(text().includes(value));
  assert.equal(button(save), undefined);
  await click(reapply);
  assert.deepEqual(values(), [" " + source, advisor + " "]);
  assert.equal(ui.posts.length, 0);
  ui.post = () => success(ui, 4);
  await click(save);
  checkBind(ui, 3);
  assert.match(text(), /已於版本 4 生效/);
  assert.deepEqual(values(), ["", advisor]);
  await remount();
  await click(contract);
  assert.deepEqual(values(), ["", advisor]);
  assert.equal(button(discard), undefined);
  checkBind(ui, 3);
});

test("412 preserves the rejected input for comparison but never reuses its version or key for a new bind", async t => {
  const ui = await mount(t);
  await click(contract);
  await edit();
  ui.post = () => Response.json({ code: "STALE_AGGREGATE_VERSION" }, { status: 412 });
  await click(save);
  checkBind(ui, 2);
  noDraftVisible();
  assert.ok(button("重新讀取最新版本"));
  ui.row = bound(3);
  await click("重新讀取最新版本");
  await click("比較差異");
  assert.ok(text().includes(source) && text().includes(advisor));
  await click(reapply);
  checkBind(ui, 2);
  ui.post = () => success(ui, 4);
  await click(save);
  checkBind(ui, 3, 2);
  assert.notEqual(ui.posts[0].key, ui.posts[1].key);
});

for (const result of ["no bind action", 403, 404, "wrong contract"]) {
  test("draft stays private during a new GET and after " + result, async t => {
    const ui = await mount(t);
    await click(contract);
    await edit();
    await click(back);
    const gate = Promise.withResolvers();
    ui.detail = () => gate.promise;
    await click(contract);
    assert.match(text(), /載入工作區/);
    noDraftVisible();
    const response = result === "no bind action" ? Response.json({ ...ui.row, version: 3, allowed_actions: [] })
      : result === "wrong contract" ? Response.json(ui.other)
      : Response.json({ code: "MEMBER_WORKSPACE_NOT_FOUND" }, { status: result });
    await act(async () => gate.resolve(response));
    await flush();
    assert.match(text(), result === "no bind action" ? /工作區版本 3/
      : result === "wrong contract" ? /讀取失敗/ : /無法檢視此工作區/);
    noDraftVisible();
    assert.equal(ui.posts.length, 0);
  });
}

test("401 clears this login's unsent drafts across contracts, even after fresh reads", async t => {
  const ui = await mount(t);
  await click(contract);
  await edit();
  await click(back);
  await click(other);
  await edit("other", "other-advisor");
  await click(back);
  ui.detail = () => new Response(null, { status: 401 });
  await click(contract);
  assert.match(text(), /無法檢視此工作區/);
  noDraftVisible();
  ui.detail = null;
  await remount();
  for (const id of [contract, other]) {
    await click(id);
    assert.deepEqual(values(), ["", ""]);
    await click(back);
  }
  assert.equal(ui.posts.length, 0);
});

test("the same workspace version still needs fresh permission before showing the draft", async t => {
  const ui = await mount(t);
  await click(contract);
  await edit();
  await click(back);
  ui.detail = () => Response.json({ ...ui.row, allowed_actions: [] });
  await click(contract);
  assert.match(text(), /工作區版本 2/);
  noDraftVisible();
  await click(back);
  ui.detail = null;
  await click(contract);
  assert.deepEqual(values(), [source, advisor]);
  assert.equal(ui.posts.length, 0);
});

test("a lost bind survives navigation and denied reads, only an explicit authorized replay recovers the receipt", async t => {
  const ui = await mount(t);
  await click(contract);
  await edit();
  ui.post = () => { throw new TypeError("synthetic lost response"); };
  await click(save);
  checkBind(ui, 2);
  assert.ok(button(save).disabled);
  await click(back);
  assert.match(text(), /尚無法確認儲存結果/);
  noDraftVisible();
  ui.detail = () => new Response(null, { status: 403 });
  await click(contract);
  noDraftVisible();
  ui.detail = () => Response.json({ ...ui.row, allowed_actions: [] });
  await click("重讀資料");
  noDraftVisible();
  ui.detail = null;
  const receipt = success(ui, 3);
  await click("重讀資料");
  await click("比較差異");
  assert.equal(button(reapply), undefined);
  assert.equal(button(save), undefined);
  checkBind(ui, 2);
  ui.post = () => receipt;
  await click(retry);
  assert.deepEqual(ui.posts, [ui.posts[0], ui.posts[0]]);
  assert.match(text(), /已於版本 3 生效/);
  assert.equal(button(retry), undefined);
  assert.deepEqual(values(), ["", advisor]);
});

test("a successful bind that settles off screen retires only its own draft", async t => {
  const ui = await mount(t);
  await click(other);
  await edit("other", "other-advisor");
  await click(back);
  await click(contract);
  await edit();
  const gate = Promise.withResolvers();
  ui.post = () => gate.promise;
  await click(save);
  assert.ok(button(back).disabled);
  await remount();
  assert.match(text(), /送出中/);
  await act(async () => gate.resolve(success(ui, 3)));
  await flush();
  assert.match(text(), /已於版本 3 生效/);
  await click(contract);
  assert.deepEqual(values(), ["", advisor]);
  await click(back);
  await click(other);
  assert.deepEqual(values(), ["other", "other-advisor"]);
  checkBind(ui, 2);
});
