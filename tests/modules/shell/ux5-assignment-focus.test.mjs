// S00.1: pressing a button in the assignment notice must not drop the keyboard to <body>.
// Builds and mounts the real App. Only HTTP is simulated.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = await import(pathToFileURL(require.resolve("vite")));
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".assignment-focus-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({ root, logLevel: "error", build: { outDir, sourcemap: false, chunkSizeWarningLimit: 5000 } });

const find = selector => document.querySelector(selector);
const button = (text, scope = document) => [...scope.querySelectorAll("button")].find(node => node.textContent === text);
const panel = () => find('[aria-label="責任指派"]');
const notice = () => find("[data-assignment]");
const rowTitle = id => document.getElementById(id)?.querySelector("h3 button");
const seen = text => find("#main").textContent.includes(text);
const where = () => {
  const node = document.activeElement;
  return `${node.tagName} ${node.getAttribute("aria-label") ?? node.textContent.slice(0, 40)}`;
};
async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(`${check}\nfocus: ${where()}\n${find("#main")?.textContent}`);
}
/** jsdom does not turn Enter into a click, so do what the browser does for a focused button. */
function press(node) {
  assert.ok(node && !node.disabled, "the control must exist and be enabled");
  node.focus();
  assert.equal(document.activeElement, node, "the control must take keyboard focus");
  node.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  node.click();
}
const fill = (name, value) => {
  const field = find(`form [name="${name}"]`);
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, value);
  field.dispatchEvent(new Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
};
function focused(expected, message) {
  const node = document.activeElement;
  assert.notEqual(node, document.body, message + ": focus fell to BODY");
  assert.ok(node === expected, `${message}: focus is on ${where()}`);
  assert.ok(node.isConnected && node.matches("button:not(:disabled), input:not(:disabled), [tabindex]"), message);
  assert.equal(node.closest("[inert], [hidden]"), null, message);
}
/** The message stays in a live region that keyboard and screen reader users can reach. */
function readable(phase, text) {
  assert.equal(notice().dataset.assignment, phase);
  assert.match(notice().textContent, text);
  assert.equal(notice().getAttribute("role"), ["done", "sending"].includes(phase) ? "status" : "alert");
  assert.equal(notice().closest("[inert], [hidden], [aria-hidden=true]"), null);
}

/** Service cases with a version check and idempotency receipts, like the owning module. */
async function mount(t, ids = ["s1"]) {
  const cases = new Map(ids.map(id => [id, { version: 3, holder: null }]));
  const api = { cases, posts: [], receipts: new Map(), fault: null, listDown: false, readDown: false, listed: () => true, hold: null };
  const dom = new JSDOM(readFileSync(join(outDir, "index.html"), "utf8"), {
    url: "https://example.invalid/admin/?as=me#/work", pretendToBeVisual: true,
  });
  t.after(() => dom.window.close());
  for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement",
    "Element", "AbortController", "FormData"]) globalThis[key] = dom.window[key];
  window.scrollTo = () => {};
  const problem = (status, code) => Response.json({ status, code, detail: code }, { status });
  const view = id => ({ id, version: cases.get(id).version, assignee_id: cases.get(id).holder, state: "assigned",
    allowed_actions: ["assign_service_case"], first_response_due_at: null, resolution_due_at: null,
    eligible_handlers: [{ actor_id: "me", label: "本人" }, { actor_id: "peer", label: "合成同事" }] });
  globalThis.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M13", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [
      { key: "me", actor_id: "me", roles: ["service_supervisor"], label: "合成主管", authorization: "me" }] });
    const path = url.replace("/api/v1", "");
    if (path === "/work-items") return api.listDown ? problem(503, "down") : Response.json({
      items: ids.filter(id => api.listed(cases.get(id))).map(id => ({
        title: "合成工作 " + id, source: "合成來源", reason: "合成原因", subject: "合成對象", work_type: "合成", workspace: "合成工作區",
        next_step: "核對交接脈絡", status: "in_progress", priority: "normal", due_at: null, open_path: "/support/" + id,
        work_item_id: "w-" + id, assignee: cases.get(id).holder ?? "待指派",
        assignment: { condition: "合成條件", operation: "assign_service_case", object_id: id, offers: ["take_over", "transfer"] } })) });
    const [, id, rest] = path.match(/^\/service-cases\/(\w+)(\/.*)?$/) ?? [];
    if (!id) return problem(404, "not_found");
    if (init.method === "POST") {
      assert.equal(rest, "/assignment", "only the module's own assignment command may write");
      const version = init.headers.get("If-Match"), key = init.headers.get("Idempotency-Key");
      api.posts.push({ path, version, key, body: init.body });
      const fault = api.fault;
      api.fault = null;
      if (fault === "before") throw new TypeError("network");
      if (!api.receipts.has(key)) {
        const item = cases.get(id);
        if (version !== `"${item.version}"`) return problem(412, "stale_version");
        item.version++;
        item.holder = JSON.parse(init.body).assignee_id;
        api.receipts.set(key, view(id));
      }
      return fault === "after" ? problem(504, "gateway_timeout") : Response.json(api.receipts.get(key));
    }
    if (rest) return Response.json({ items: [], next_cursor: null });
    if (api.hold) await api.hold;
    return api.readDown ? problem(503, "down") : Response.json(view(id));
  };
  const script = new URL(find('script[type="module"]').src).pathname.replace("/admin/", "");
  await import(pathToFileURL(join(outDir, script)) + "?case=" + encodeURIComponent(t.name));
  await until(() => button("接手") && button("轉派"));
  return api;
}

async function assign(action) {
  await until(() => button(action, panel()));
  press(button(action, panel()));
  await until(() => find("form"));
  assert.ok(document.activeElement.textContent.startsWith("確認" + action));
  if (action === "轉派") {
    fill("target", "peer");
    fill("reason", "工作量調整");
  }
  press(button("確認" + action));
  await until(() => !find("form"));
}
/** The list was read again and the original was checked again. */
const settled = () => until(() => !seen("更新中") && !seen("正在核對原件"));

for (const [action, holder] of [["接手", "me"], ["轉派", "peer"]]) {
  test("知道了 keeps focus after " + action, async t => {
    const api = await mount(t);
    await assign(action);
    focused(panel(), "after confirming");
    await until(() => seen(action + "已完成"));
    await settled();
    readable("done", new RegExp(action + "已完成"));
    focused(panel(), "after the result arrived");
    press(button("知道了"));
    await until(() => !notice());
    focused(panel(), "after 知道了");
    assert.equal(api.posts.length, 1);
    assert.equal(api.cases.get("s1").holder, holder);
  });

  test("查詢原筆 that settles the command keeps focus after " + action, async t => {
    const api = await mount(t);
    api.fault = "after";
    await assign(action);
    await until(() => button("查詢原筆"));
    readable("unknown", new RegExp(action + "結果未知"));
    press(button("查詢原筆"));
    await until(() => seen("不需重送"));
    focused(panel(), "after 查詢原筆");
    await settled();
    focused(panel(), "after the list was read again");
    readable("done", /已查原件 v4/);
    assert.equal(button("知道了").closest("section"), panel(), "the remaining button is inside the focused section");
    assert.equal(api.posts.length, 1, "a query never sends the command");
    assert.equal(api.cases.get("s1").version, 4);
  });

  test("以原請求重送 keeps focus and repeats one request after " + action, async t => {
    const api = await mount(t);
    api.fault = "before";
    await assign(action);
    await until(() => button("查詢原筆"));
    press(button("查詢原筆"));
    await until(() => button("以原請求重送"));
    focused(button("查詢原筆"), "a query that leaves the button in place");
    readable("unknown", /原件仍為 v3/);
    press(button("以原請求重送"));
    await until(() => !button("以原請求重送"));
    focused(panel(), "after 以原請求重送");
    await until(() => seen(action + "已完成"));
    await settled();
    focused(panel(), "after the resent command finished");
    readable("done", new RegExp(action + "已完成"));
    assert.equal(api.posts.length, 2);
    assert.deepEqual(api.posts[0], api.posts[1], "key, version and body are unchanged");
    assert.equal(api.receipts.size, 1, "only one assignment is recorded");
    assert.equal(api.cases.get("s1").version, 4);
    assert.equal(api.cases.get("s1").holder, holder);
  });
}

test("知道了 keeps focus after a lost race", async t => {
  const api = await mount(t);
  press(button("接手"));
  await until(() => find("form"));
  Object.assign(api.cases.get("s1"), { version: 4, holder: "rival" });
  press(button("確認接手"));
  await until(() => seen("接手未成立"));
  await settled();
  readable("conflict", /v3.*v4.*rival/);
  press(button("知道了"));
  await until(() => !notice());
  focused(panel(), "after 知道了");
  assert.equal(api.cases.get("s1").holder, "rival");
});

test("the notice takes focus when its item leaves the list, then the next row does", async t => {
  const api = await mount(t, ["s1", "s2"]);
  api.listed = item => item.holder !== "peer";
  await assign("轉派");
  await until(() => !rowTitle("w-s1"));
  readable("done", /合成工作 s1：轉派已完成/);
  focused(notice(), "after the row and its section are gone");
  press(button("知道了"));
  await until(() => !notice());
  focused(rowTitle("w-s2"), "after 知道了 with the row gone");
});

test("知道了 on the last item leaves focus on the empty list's control", async t => {
  const api = await mount(t);
  api.listed = item => item.holder !== "peer";
  await assign("轉派");
  await until(() => find('[data-state="empty"]'));
  focused(notice(), "after the list became empty");
  press(button("知道了"));
  await until(() => !notice());
  focused(button("清除篩選"), "after 知道了 with an empty list");
});

test("a notice for a row that is not selected returns focus to that row", async t => {
  const api = await mount(t, ["s1", "s2"]);
  api.fault = "before";
  await assign("接手");
  await until(() => button("查詢原筆"));
  press(rowTitle("w-s2"));
  await until(() => panel().textContent.includes("目前承辦人") && !panel().contains(notice()));
  press(button("查詢原筆"));
  await until(() => button("以原請求重送"));
  press(button("以原請求重送"));
  await until(() => seen("接手已完成"));
  await settled();
  focused(rowTitle("w-s1"), "after 以原請求重送");
  press(button("知道了"));
  await until(() => !notice());
  focused(rowTitle("w-s1"), "after 知道了");
  assert.equal(api.receipts.size, 1);
});

test("知道了 beside a list that failed to load leaves focus on 重新載入", async t => {
  const api = await mount(t);
  api.listDown = true;
  await assign("接手");
  await until(() => find('[data-state="failed"]'));
  readable("done", /接手已完成/);
  focused(notice(), "after the list failed");
  press(button("知道了"));
  await until(() => !notice());
  focused(button("重新載入"), "after 知道了");
});

test("a late query result does not take focus from where the user moved", async t => {
  const api = await mount(t);
  api.fault = "after";
  await assign("接手");
  await until(() => button("查詢原筆"));
  let release;
  api.hold = new Promise(resolve => { release = resolve; });
  press(button("查詢原筆"));
  const search = find('input[type="search"]');
  search.focus();
  release();
  await until(() => seen("不需重送"));
  await settled();
  focused(search, "after the late result");
});

test("取消 and 重新核對 use the same landing place", async t => {
  const api = await mount(t);
  press(button("接手"));
  await until(() => find("form"));
  press(button("取消"));
  await until(() => !find("form"));
  focused(panel(), "after 取消");
  assert.equal(api.posts.length, 0);
  api.readDown = true;
  press(button("更新清單"));
  await until(() => button("重新核對"));
  api.readDown = false;
  press(button("重新核對"));
  await until(() => button("接手"));
  focused(panel(), "after 重新核對");
});
