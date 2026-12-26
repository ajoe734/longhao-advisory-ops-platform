// Run npm --prefix apps/admin run build first. The vendor response body passes through verbatim.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const read = path => readFileSync(new URL("dist/" + path, admin), "utf8");
const html = read("index.html");
const script = read(html.match(/src="\/admin\/([^"]+)"/)[1]);
const css = read(html.match(/href="\/admin\/([^"]+)"/)[1]);

async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail("Timed out waiting for " + check);
}

async function openCase(t) {
  const bridge = spawn("python3", ["-B", "-u", "tests/modules/recovery/test_ux5_vendor_capabilities.py"], {
    cwd: new URL("../../../", import.meta.url), stdio: ["pipe", "pipe", "inherit"],
    env: { ...process.env, PYTHONPATH: ".:apps/api/src", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
  });
  const closed = once(bridge, "close");
  t.after(async () => {
    bridge.stdin.end();
    assert.equal((await closed)[0], 0);
  });
  const lines = createInterface({ input: bridge.stdout })[Symbol.asyncIterator]();
  const receive = async () => {
    const { done, value } = await lines.next();
    assert.ok(!done, "TestClient stopped before replying");
    return JSON.parse(value);
  };
  const exchange = request => {
    bridge.stdin.write(JSON.stringify(request) + "\n");
    return receive();
  };
  const { id, actors } = await receive();
  const { window } = new JSDOM(html, {
    url: "https://synthetic.invalid/admin/?as=owner#/operations/jobs",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const { document } = window;
  window.innerWidth = 1440;
  window.innerHeight = 900;
  document.head.append(Object.assign(document.createElement("style"), { textContent: css }));
  window.confirm = () => true;
  const calls = [];
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ status: "ready" });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: actors });
    // The left queue has its own cases in ux5-governance-queues.test.mjs.
    if (/^\/api\/v1\/operations\/[a-z-]+$/.test(url)) return Response.json({ items: [], unreadable: 0 });
    if (url.startsWith("/api/v1/operations/recovery?")) {
      return Response.json({ items: [], next_after: null, counts: { waiting: 0, unknown: 0, succeeded: 0, failed: 0 } });
    }
    const request = { method: init.method ?? "GET", url, headers: Object.fromEntries(init.headers), content: init.body };
    const reply = await exchange(request);
    calls.push({ ...request, status: reply.status, data: JSON.parse(reply.body) });
    return new Response(reply.body, { status: reply.status, headers: reply.headers });
  };
  window.eval(script);
  const find = selector => document.querySelector(selector);
  const button = label => [...document.querySelectorAll(".screen button")].find(b => b.textContent === label);
  const click = async label => {
    await until(() => button(label)?.disabled === false);
    button(label).click();
  };
  const change = (element, value) => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), "value").set.call(element, value);
    element.dispatchEvent(new window.Event(element.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  };
  const detail = title => until(() => find("#vendor-detail")?.textContent === title);
  const open = async actor => {
    if (actor) change(find(".identity select"), actor);
    await click("供應商風險與合約");
    await until(() => find("#vendor-id"));
    change(find("#vendor-id"), id);
    await click("查詢供應商原案");
  };
  const view = async (title, expected) => {
    await detail(title);
    const reply = calls.at(-1);
    assert.equal(reply.method, "GET");
    assert.equal(reply.status, 200);
    assert.deepEqual(reply.data.allowed_actions, expected);
    return reply.data;
  };
  await open();
  await detail("尚未送審 · v0");
  return { id, calls, button, click, find, open, view, fixture: fixture => exchange({ fixture }) };
}

test("S21.2 opens the submit command from an unmodified HTTP view", async t => {
  const ui = await openCase(t);
  assert.equal(ui.calls[0].url, "/api/v1/operations/vendor-engagements/" + ui.id);
  assert.equal(ui.calls[0].status, 200);
  assert.ok(ui.button("送審供應商方案"), ui.find(".work-actions")?.textContent);
  assert.deepEqual(ui.calls[0].data.allowed_actions, ["submit"]);
});

async function approve(ui) {
  await ui.click("送審供應商方案");
  const review = "待異人核定 · v1";
  const { target } = await ui.view(review, []);
  assert.ok(!ui.button("核定本版方案"));
  await ui.open("assessor");
  await ui.view(review, []);
  assert.ok(!ui.button("核定本版方案"));
  await ui.open("checker");
  await ui.view(review, ["approve"]);
  await ui.click("核定本版方案");
  await ui.view("已核定 · v2", []);
  return target;
}

test("S21.2 binds independent approval and checks only the outstanding original exit operations", async t => {
  const ui = await openCase(t);
  const { scope_digest } = ui.calls[0].data;
  const target = await approve(ui);
  await ui.open("owner");
  await ui.view("已核定 · v2", ["begin_exit"]);
  assert.ok(!ui.button("啟動退出查證"));
  await ui.click("查核本版取用資格");
  await ui.click("啟動退出查證");
  const { remaining } = await ui.view("退出查證中 · v3", ["check_exit"]);
  const [data, account] = remaining.map(op => op.operation_id);
  assert.deepEqual(await ui.fixture("data"), []);
  await ui.click("查證未完成項目");
  const pending = await ui.view("退出查證中 · v4", ["check_exit"]);
  assert.deepEqual(pending.remaining.map(op => op.operation_id), [account]);
  assert.match(ui.find(".work-item").textContent, /缺撤權證明 · 結果未知/);
  assert.deepEqual(await ui.fixture("access"), [data, account]);
  await ui.click("查證未完成項目");
  const closed = await ui.view("退出完成 · v5", []);
  assert.deepEqual(closed.remaining, []);
  assert.deepEqual(await ui.fixture("lookups"), [data, account, account]);
  assert.ok(!ui.find(".work-actions button"));
  const posts = ui.calls.filter(r => r.method === "POST");
  assert.deepEqual(posts.map(r => [r.headers.authorization, r.headers["if-match"], JSON.parse(r.content)]), [
    ["owner", '"0"', { action: "submit", scope_digest }],
    ["checker", '"1"', { action: "approve", ...target }],
    ["owner", '"2"', { action: "begin_exit" }],
    ["owner", '"3"', { action: "check_exit" }],
    ["owner", '"4"', { action: "check_exit" }],
  ]);
  assert.equal(new Set(posts.map(r => r.headers["idempotency-key"])).size, 5);
});

test("S21.2 eligibility alone cannot restore revoked exit authority, renewal drops the old target", async t => {
  const ui = await openCase(t);
  await approve(ui);
  await ui.fixture("revoke_begin_exit");
  await ui.open("owner");
  await ui.view("已核定 · v2", []);
  await ui.click("查核本版取用資格");
  await until(() => ui.find(".work-item").textContent.includes("本次查核符合取用資格"));
  assert.deepEqual(ui.calls.at(-1).data, { eligible: true });
  assert.ok(!ui.button("啟動退出查證"));
  await ui.fixture("renew");
  await ui.click("查詢供應商原案");
  const fresh = await ui.view("範圍或評估已變更，須重新送審 · v2", ["submit"]);
  assert.equal(fresh.target, null);
  assert.ok(ui.button("送審供應商方案"));
  assert.ok(!ui.button("啟動退出查證"));
  assert.equal(ui.calls.filter(r => r.method === "POST").length, 2);
});

test("S21.2 rejects stale scope at v0 and rechecks a withdrawn grant after manual comparison", async t => {
  const ui = await openCase(t);
  await ui.fixture("renew");
  await ui.click("送審供應商方案");
  await ui.click("比較差異");
  assert.equal(ui.calls[1].status, 412);
  assert.equal(ui.calls[1].data.code, "VENDOR_SCOPE_CHANGED");
  assert.notEqual(ui.calls[0].data.scope_digest, ui.calls[2].data.scope_digest);
  assert.ok(!ui.button("送審供應商方案"));
  await ui.click("確認目前版本");
  await ui.fixture("revoke_submit");
  await ui.click("送審供應商方案");
  await until(() => ui.find(".workbench [role=alert]")?.textContent.includes("無權"));
  assert.equal(ui.calls.at(-1).status, 403);
  assert.equal(ui.calls.at(-1).data.code, "VENDOR_ACCESS_DENIED");
  assert.equal(ui.find("#vendor-id").value, "");
  assert.ok(!ui.find("#vendor-detail"));
  assert.deepEqual(ui.calls.map(r => r.method), ["GET", "POST", "GET", "POST"]);
});
