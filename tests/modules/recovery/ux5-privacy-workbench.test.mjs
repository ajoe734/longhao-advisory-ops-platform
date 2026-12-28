// Build apps/admin first. Run the shipped App and its actual identity switcher.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");
const prefix = "/api/v1/operations/privacy-requests/";
const identities = Object.entries({
  owner: ["cms_operator"], maker: ["compliance_reviewer"], checker: ["compliance_supervisor"],
  both: ["compliance_reviewer", "compliance_supervisor"], service: ["service_agent"],
  mixed: ["delivery_operator", "finance_operator", "compliance_reviewer"],
}).map(([key, roles]) => ({
  key, roles, label: key, actor_type: "human", actor_id: crypto.randomUUID(), group: "合成",
  authorization: "token-" + key,
}));

async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail("Timed out waiting for " + check);
}

function change(element, value) {
  const win = element.ownerDocument.defaultView;
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), "value").set.call(element, value);
  element.dispatchEvent(new win.Event(element.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
}

async function mount(t, who, respond) {
  const { window } = new JSDOM(html, {
    url: "https://synthetic.invalid/admin/?as=" + who + "#/operations/jobs",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const requests = [];
  window.confirm = () => true;
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ status: "ready" });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    // The left queue has its own cases in ux5-governance-queues.test.mjs.
    if (/^\/api\/v1\/operations\/[a-z-]+$/.test(url)) return Response.json({ items: [], unreadable: 0 });
    if (url.startsWith("/api/v1/operations/recovery?")) {
      return Response.json({ items: [], next_after: null, counts: { waiting: 0, unknown: 0, succeeded: 0, failed: 0 } });
    }
    const actor = identities.find(i => i.authorization === init.headers.get("Authorization"))?.key;
    const request = { url, actor, method: init.method ?? "GET", body: init.body,
      etag: init.headers.get("If-Match"), key: init.headers.get("Idempotency-Key") };
    requests.push(request);
    return respond(request);
  };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = name => [...window.document.querySelectorAll(".screen button")].find(b => b.textContent === name);
  const text = () => find(".screen")?.textContent ?? "";
  await until(() => find(".identity select")?.value === who && find("#recovery-queue"));
  return { window, find, button, text, requests };
}

for (const kind of ["delivery", "publication", "legendflow_sync"]) {
  test(`UI-34 returns from S21.3 to the ${kind} filter without preloading privacy data`, async t => {
    const { window, find, button, requests } = await mount(t, "mixed");
    const select = find(".recovery-filters select");
    assert.deepEqual([...select.options].map(o => o.value),
      ["", "signature", "delivery", "refund", "payment", "publication", "legendflow_sync"]);
    change(select, kind);
    assert.ok(button("個資請求"), "missing privacy mode at OperationsScreen");
    button("個資請求").click();
    await until(() => find("#privacy-id"));
    assert.equal(find("#recovery-queue"), null);
    assert.equal(window.document.activeElement, find("#privacy-id"));
    button("返回恢復清單").click();
    await until(() => find("#recovery-queue"));
    assert.equal(find(".recovery-filters select").value, kind);
    assert.equal(window.document.activeElement, button("個資請求"));
    assert.deepEqual(requests, []);
  });
}

// Reuse DEV-4 synthetic ports and DEV-5 TestClient without opening a socket.
// Each scenario gets a new store. "shared" uses the untouched shared App instead.
const bridge = spawn("python3", ["-u", "-c", String.raw`
import json, sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import EventCatalog, PlatformConfig
from longhao_platform.http import create_app
from test_ux5_privacy_http import Http, Scenario, catalog

config = PlatformConfig(environment="test")
with TemporaryDirectory() as tmp:
    official = catalog.__wrapped__(Path(tmp))
    for line in sys.stdin:
        args = json.loads(line)
        if "start" in args:
            kind = args["start"]
            if kind == "shared":
                client = TestClient(create_app(PlatformRuntime.bootstrap(config)))
                uid = uuid4()
            else:
                s = Scenario(EventCatalog([]) if kind == "missing-event" else official)
                h = Http(s)
                h.auth._principals["token-both"] = s.actor("compliance_reviewer", "compliance_supervisor")
                client, uid = h.client, s.uid
                if kind == "incomplete":
                    s.change(verified_subject_id=None, scope_evidence=None)
                if kind == "review":
                    h.act("owner", "receive")
                    h.act("maker", "assess")
                if kind in ("approved", "reply"):
                    h.approve()
                if kind == "reply":
                    h.act("owner", "process")
                    h.lookup(h.operations()[0])
            result = str(uid)
        elif "request" in args:
            r = args["request"]
            headers = {"Authorization": "token-" + r["actor"]}
            if r["method"] == "POST":
                headers.update({"Content-Type": "application/json", "If-Match": r["etag"], "Idempotency-Key": r["key"]})
            response = client.request(r["method"], r["url"], content=r.get("body"), headers=headers)
            result = {"status": response.status_code, "data": response.json(), "headers": dict(response.headers)}
        elif "observation" in args:
            op = h.operations()[-1]
            status = args["observation"]
            s.observation(op, "confirmed" if status == "mismatch" else status)
            if status == "mismatch":
                from dataclasses import replace
                key = UUID(op["operation_id"])
                s.source.receipts[key] = replace(s.source.receipts[key], operation_id=uuid4())
            result = op["operation_id"]
        else:
            if args.get("correct"):
                s.change(verified_subject_id=s.source.original.subject_id, scope_evidence=uuid4())
            if args.get("drift"):
                s.change(reply_sha256="a"*64)
            if args.get("reassess"):
                h.act("maker", "assess")
            if args.get("advance"):
                h.lookup(h.operations()[-1], "sent")
            if args.get("revoke"):
                s.source.granted.clear()
            result = {"version": h.version(), "events": len(s.store.outbox()), "audits": len(s.store.audits()),
                      "operations": s.record().state["operations"] if s.record() else [],
                      "lookups": [str(call[-1]) for call in s.source.calls]}
        print(json.dumps(result))
`], {
  cwd: fileURLToPath(new URL("../../../", import.meta.url)), stdio: ["pipe", "pipe", "inherit"],
  env: { ...process.env, PYTHONPATH: ".:apps/api/src:tests/modules/recovery", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
});
const bridgeExit = once(bridge, "close");
const lines = createInterface({ input: bridge.stdout })[Symbol.asyncIterator]();
test.after(async () => {
  bridge.stdin.end();
  assert.equal((await bridgeExit)[0], 0);
});
async function fixture(args = {}) {
  bridge.stdin.write(JSON.stringify(args) + "\n");
  const { value, done } = await lines.next();
  assert.ok(!done, "TestClient ended unexpectedly");
  return JSON.parse(value);
}

async function scenario(t, start, who = "owner") {
  const id = await fixture({ start });
  const posts = [];
  const transport = {
    // Pass through the core's scoped actions unless a test overrides the wire response.
    actions: undefined,
    after: (_request, response) => response,
  };
  const app = await mount(t, who, async request => {
    if (request.method === "POST") posts.push(request);
    const { status, data, headers } = await fixture({ request });
    if (status === 200 && request.method === "GET" && transport.actions) data.allowed_actions = transport.actions;
    return transport.after(request, Response.json(data, { status, headers }));
  });
  const { find, button, text } = app;
  const enter = async () => {
    await until(() => button("個資請求"));
    button("個資請求").click();
    await until(() => find("#privacy-id"));
  };
  await enter();
  const type = (value = id) => change(find("#privacy-id"), value);
  const click = async name => {
    await until(() => button(name) && !button(name).disabled);
    button(name).click();
  };
  const query = async () => {
    type();
    await click("查詢個資原案");
    await until(() => !find("#privacy-id")?.disabled && find("#privacy-detail, .workbench [role=alert]"));
  };
  const switchTo = async key => {
    change(find(".identity select"), key);
    await until(() => find("#recovery-queue"));
    await enter();
  };
  const detail = async title => until(() => find("#privacy-detail")?.textContent.includes(title));
  const alert = async message => until(() => text().includes(message) && find(".workbench [role=alert]"));
  return { ...app, id, type, enter, click, query, switchTo, detail, alert, posts, transport };
}

test("shared App rejects an unknown identity before disclosing a privacy case", async t => {
  const ui = await scenario(t, "shared");
  let observed;
  ui.transport.after = (_request, response) => {
    observed = response.clone();
    return response;
  };
  ui.type("invalid");
  await ui.click("查詢個資原案");
  await ui.alert("請輸入原案的完整 UUID");
  assert.equal(ui.requests.length, 0);
  await ui.query();
  assert.equal(observed.status, 401);
  assert.equal((await observed.json()).code, "AUTHENTICATION_REQUIRED");
  await ui.alert("登入已失效，請重新登入。");
  assert.equal(ui.find("#privacy-id").value, "");
  assert.deepEqual(ui.requests.map(r => [r.method, r.url, r.actor]), [["GET", prefix + ui.id, "owner"]]);
  assert.equal(ui.posts.length, 0);
  assert.ok(!ui.button("受理原案") && !ui.find("#privacy-detail"));
});

test("DEV-5 + missing event contract rejects receive and rolls back with no success or retry", async t => {
  const ui = await scenario(t, "missing-event");
  ui.type();
  await ui.click("受理原案");
  await ui.alert("事件契約尚未登錄");
  assert.equal(ui.posts.length, 1);
  assert.ok(!ui.find("#privacy-detail") && !ui.find("[data-state=unknown]"));
  assert.deepEqual(await fixture(), { version: 0, audits: 0, events: 0, operations: [], lookups: [] });
});

test("legacy GET without allowed_actions leaves an incomplete case read-only after intake", async t => {
  const ui = await scenario(t, "incomplete");
  ui.transport.after = async (request, response) => {
    if (request.method !== "GET" || !response.ok) return response;
    const data = await response.json();
    delete data.allowed_actions;
    return Response.json(data, { status: response.status, headers: response.headers });
  };
  ui.type();
  ui.window.confirm = () => false;
  await ui.click("受理原案");
  assert.equal(ui.requests.length, 0);
  assert.equal(ui.posts.length, 0);
  ui.window.confirm = () => true;
  await ui.click("受理原案");
  await ui.detail("待補正");
  await ui.alert("伺服器未提供個案操作權限");
  assert.match(ui.text(), /本人驗證、請求範圍/);
  assert.ok(!ui.button("重查補正資料") && !ui.button("提交安全回覆"));
  assert.equal(ui.posts[0].url, prefix + ui.id + "/actions");
  assert.equal(ui.posts[0].etag, '"0"');
  assert.deepEqual(JSON.parse(ui.posts[0].body), { action: "receive" });
  assert.match(ui.posts[0].key, /^[A-Za-z0-9._:-]{8,128}$/);
  assert.equal(ui.posts.length, 1);
  const before = await fixture();
  await ui.query();
  await ui.alert("伺服器未提供個案操作權限");
  assert.equal(ui.find(".recovery-actions button"), null);
  assert.deepEqual(ui.requests.map(r => r.method), ["POST", "GET", "GET"]);
  assert.deepEqual(await fixture(), before);
  assert.equal(before.version, 1);
});

test("core GET drives supplement, independent approval and recovery of the original unknown reply", async t => {
  const ui = await scenario(t, "incomplete");
  ui.type();
  await ui.click("受理原案");
  await ui.detail("待補正");
  assert.match(ui.text(), /本人驗證、請求範圍/);
  assert.ok(!ui.button("提交安全回覆"));
  const received = () => ui.find(".work-item dl").querySelectorAll("dd")[1].textContent;
  const intakeTime = received();
  await fixture({ correct: true });
  await ui.click("重查補正資料");
  await ui.detail("待評估");
  assert.equal(received(), intakeTime);
  assert.ok(!ui.button("送核處置或回覆"));

  await ui.switchTo("both");
  await ui.query();
  await ui.click("送核處置或回覆");
  await ui.detail("待異人核決");
  assert.ok(!ui.button("核准本版方案"), "a maker with both roles cannot approve their own plan");
  const digest = ui.find(".work-item details dd").textContent;
  await ui.switchTo("checker");
  await ui.query();
  await ui.click("核准本版方案");
  await ui.detail("已核准");
  assert.ok(!ui.button("提交核准處置"));

  await ui.switchTo("owner");
  await ui.query();
  await ui.click("提交核准處置");
  await ui.detail("處置回執待查");
  assert.ok(!ui.button("提交安全回覆") && !ui.button("提交核准處置"));
  const work = await fixture({ observation: "confirmed" });
  await ui.click("查原操作回執 · " + work);
  await ui.detail("待安全回覆");
  await ui.click("提交安全回覆");
  await ui.detail("回覆回執待查");
  const reply = await fixture({ observation: "unknown" });
  await ui.click("查原操作回執 · " + reply);
  await until(() => ui.text().includes("安全回覆 · 結果未知"));
  assert.ok(!ui.button("提交安全回覆"));

  const pending = await fixture();
  await ui.click("返回恢復清單");
  await ui.enter();
  await ui.query();
  assert.match(ui.text(), /安全回覆 · 結果未知/);
  assert.ok(!ui.button("提交安全回覆") && !ui.button("提交核准處置"));
  assert.deepEqual(await fixture(), pending, "reopening must not poll or resubmit");
  await fixture({ observation: "delivered" });
  await ui.click("查原操作回執 · " + reply);
  await ui.detail("安全回覆已送達");
  assert.match(ui.text(), /目前沒有可執行的操作/);
  assert.ok(!ui.button("查原操作回執 · " + reply));
  assert.deepEqual(ui.posts.map(p => p.actor), [
    "owner", "owner", "both", "checker", "owner", "owner", "owner", "owner", "owner",
  ]);
  assert.deepEqual(ui.posts.map(p => JSON.parse(p.body)), [
    { action: "receive" }, { action: "refresh" }, { action: "assess" }, { action: "approve", revision: 1, digest },
    { action: "process" }, { action: "lookup", operation_id: work }, { action: "reply" },
    { action: "lookup", operation_id: reply }, { action: "lookup", operation_id: reply },
  ]);
  const effects = await fixture();
  assert.deepEqual(effects.lookups, [work, reply, reply]);
  assert.deepEqual(effects.operations.map(op => op.operation_id), [work, reply]);
  assert.deepEqual([effects.version, effects.events, effects.audits], [9, 9, 9]);
});

test("overstated capabilities · supplement, same-person rejection, independent approval and original receipt mismatch", async t => {
  const ui = await scenario(t, "incomplete");
  ui.transport.actions = ["refresh"];
  ui.type();
  await ui.click("受理原案");
  await ui.detail("待補正");
  const received = ui.find(".work-item dl").querySelectorAll("dd")[1].textContent;
  await fixture({ correct: true });
  ui.transport.actions = ["assess"];
  await ui.click("重查補正資料");
  await ui.detail("待評估");
  assert.ok(ui.text().includes(received));
  assert.ok(!ui.button("送核處置或回覆"), "operator must not acquire reviewer capability");
  await ui.switchTo("both");
  await ui.query();
  ui.transport.actions = ["approve"];
  await ui.click("送核處置或回覆");
  await ui.detail("待異人核決");
  const digest = ui.find(".work-item details dd").textContent;
  await ui.click("核准本版方案");
  await ui.alert("不得核准自己的方案");
  assert.ok(!ui.text().includes(digest) && !ui.text().includes(ui.id));
  assert.equal(ui.find("#privacy-id").value, "");
  assert.equal((await fixture()).version, 3);
  await ui.switchTo("checker");
  await ui.query();
  await ui.click("核准本版方案");
  await ui.detail("已核准");
  assert.deepEqual(JSON.parse(ui.posts.at(-1).body), { action: "approve", revision: 1, digest });
  assert.equal(ui.posts.at(-1).etag, '"3"');
  assert.deepEqual(ui.posts.map(p => p.actor), ["owner", "owner", "both", "both", "checker"]);
  await ui.switchTo("owner");
  ui.transport.actions = ["process"];
  await ui.query();
  ui.transport.actions = ["lookup"];
  await ui.click("提交核准處置");
  await ui.detail("處置回執待查");
  const op = await fixture({ observation: "mismatch" });
  await ui.click("查原操作回執 · " + op);
  await ui.alert("回執不符");
  assert.ok(!ui.button("提交安全回覆"));
  const effects = await fixture();
  assert.equal(effects.version, 5);
  assert.deepEqual(effects.lookups, [op]);
  assert.deepEqual(effects.operations[0].observations, []);
  await fixture({ observation: "confirmed" });
  await ui.query();
  ui.transport.actions = ["reply"];
  await ui.click("查原操作回執 · " + op);
  await ui.detail("待安全回覆");
  assert.deepEqual(JSON.parse(ui.posts.at(-1).body), { action: "lookup", operation_id: op });
  assert.equal((await fixture()).events, 6);
});

for (const change of ["drift", "reassess"]) {
  test("proposal capabilities · 412 " + change + " requires comparison and a fresh target", async t => {
    const ui = await scenario(t, "review", "checker");
    ui.transport.actions = ["approve"];
    await ui.query();
    const before = ui.find(".work-item details dd").textContent;
    await fixture({ [change]: true });
    await ui.click("核准本版方案");
    await ui.click("比較差異");
    assert.ok(!ui.button("核准本版方案"));
    if (change === "drift") {
      await ui.alert("來源已變更");
      assert.ok(!ui.button("確認使用新版"));
      await fixture({ reassess: true });
      await ui.query();
      await ui.click("比較差異");
    }
    await until(() => ui.find("[data-state=changed]")?.textContent.includes(before));
    const current = ui.find(".work-item details dd").textContent;
    assert.notEqual(current, before);
    assert.ok(ui.find("[data-state=changed]").textContent.includes(current));
    await ui.click("確認使用新版");
    assert.equal(ui.posts.length, 1);
    await ui.click("核准本版方案");
    await ui.detail("已核准");
    assert.equal(ui.posts[1].etag, '"3"');
    assert.notEqual(ui.posts[1].key, ui.posts[0].key);
    assert.deepEqual(JSON.parse(ui.posts[1].body), { action: "approve", revision: 2, digest: current });
  });
}

for (const [start, action, label] of [["approved", "process", "提交核准處置"], ["reply", "reply", "提交安全回覆"]]) {
  test("dropped " + action + " · explicit same-key replay after newer GET, no duplicate work", async t => {
    const ui = await scenario(t, start);
    ui.transport.actions = [action];
    await ui.query();
    const posted = Promise.withResolvers();
    ui.transport.after = async (_request, response) => {
      assert.equal(response.status, 200);
      await posted.promise;
      throw new TypeError("lost response");
    };
    const send = ui.button(label);
    send.click();
    send.click();
    await until(() => ui.find("[data-state=pending]"));
    assert.equal(ui.posts.length, 1);
    posted.resolve();
    await until(() => ui.find("[data-state=unknown]"));
    const original = ui.posts[0];
    assert.equal(original.etag, action === "reply" ? '"5"' : '"3"');
    assert.deepEqual(JSON.parse(original.body), { action });
    const before = await fixture();
    ui.transport.after = (_request, response) => response;
    ui.transport.actions = ["lookup"];
    await ui.click("返回恢復清單");
    await ui.enter();
    await ui.click("查詢待核對原筆 1");
    await until(() => ui.button("以原鍵核對操作回執"));
    assert.ok(ui.text().includes(original.key));
    assert.ok(!ui.button(label));
    assert.equal(ui.posts.length, 1);
    const replay = ui.button("以原鍵核對操作回執");
    replay.click();
    replay.click();
    await until(() => ui.text().includes("已核對原命令回執"));
    assert.deepEqual(ui.posts, [original, original]);
    assert.deepEqual(await fixture(), before);
    assert.equal(before.operations.filter(o => o.kind === (action === "reply" ? "secure_reply" : "prepare_access")).length, 1);
    assert.ok(!ui.find("[data-state=unknown]"));
    assert.ok(!ui.window.localStorage.getItem(original.key));
    assert.equal(ui.window.sessionStorage.length, 0);
  });
}

test("provider unknown → sent → delivered uses only the original secure reply, never dispatches another", async t => {
  const ui = await scenario(t, "reply");
  ui.transport.actions = ["reply"];
  await ui.query();
  ui.transport.actions = ["lookup", "reply", "process"];
  await ui.click("提交安全回覆");
  await ui.detail("回覆回執待查");
  const op = (await fixture()).operations.at(-1).operation_id;
  await ui.click("查原操作回執 · " + op);
  await until(() => ui.text().includes("安全回覆 · 結果未知"));
  assert.ok(!ui.button("提交安全回覆") && !ui.button("提交核准處置"));
  await fixture({ observation: "sent" });
  await ui.click("查原操作回執 · " + op);
  await until(() => ui.text().includes("已寄送，尚未送達"));
  assert.ok(!ui.text().includes("安全回覆已送達"));
  await fixture({ observation: "delivered" });
  await ui.click("查原操作回執 · " + op);
  await ui.detail("安全回覆已送達");
  assert.deepEqual(ui.posts.map(p => JSON.parse(p.body)), [
    { action: "reply" }, ...Array(3).fill({ action: "lookup", operation_id: op }),
  ]);
  const after = await fixture();
  assert.deepEqual(after.lookups, [after.operations[0].operation_id, op, op, op]);
  assert.equal(after.operations.length, 2);
  assert.ok(!ui.button("查原操作回執 · " + op));
});

test("case-only service identity cannot load the restricted view or submit an intake", async t => {
  const ui = await mount(t, "service");
  ui.button("個資請求").click();
  await until(() => ui.find("[data-state=denied]"));
  assert.ok(!ui.find("#privacy-id") && !ui.button("受理原案"));
  assert.equal(ui.requests.length, 0);
});

for (const method of ["GET", "POST"]) {
  test("late " + method + " cannot update the new identity or start a follow-up read", async t => {
    const ui = await scenario(t, "approved");
    ui.transport.actions = ["process"];
    if (method === "POST") await ui.query();
    const arrived = Promise.withResolvers();
    const release = Promise.withResolvers();
    ui.transport.after = async (_request, response) => {
      arrived.resolve();
      await release.promise;
      return response;
    };
    ui.type();
    await ui.click(method === "POST" ? "提交核准處置" : "查詢個資原案");
    await arrived.promise;
    await ui.switchTo("checker");
    const count = ui.requests.length;
    release.resolve();
    await delay(30);
    assert.equal(ui.requests.length, count);
    assert.equal(ui.find("#privacy-id").value, "");
    assert.ok(!ui.text().includes(ui.id) && !ui.button("查詢待核對原筆 1") && !ui.find("#privacy-detail"));
    if (method === "POST") assert.ok(!ui.text().includes(ui.posts[0].key));
    ui.transport.actions = [];
    await ui.query();
    assert.ok(!ui.button("以原鍵核對操作回執"));
    assert.equal(ui.posts.length, method === "POST" ? 1 : 0);
    assert.equal(ui.requests.at(-1).actor, "checker");
  });
}

for (const deniedAt of ["read", "send", "replay"]) {
  test("revocation during " + deniedAt + " clears evidence, input, key and original action", async t => {
    const ui = await scenario(t, "approved");
    ui.transport.actions = ["process"];
    await ui.query();
    const digest = ui.find(".work-item details dd").textContent;
    if (deniedAt === "replay") {
      ui.transport.after = () => { throw new TypeError("lost"); };
      await ui.click("提交核准處置");
      await until(() => ui.find("[data-state=unknown]"));
      ui.transport.after = (_request, response) => response;
      ui.transport.actions = ["lookup"];
      await ui.click("查詢原筆");
      await until(() => ui.button("以原鍵核對操作回執"));
    }
    await fixture({ revoke: true });
    await ui.click({ read: "查詢個資原案", send: "提交核准處置", replay: "以原鍵核對操作回執" }[deniedAt]);
    await ui.alert("已無權限");
    assert.equal(ui.find("#privacy-id").value, "");
    assert.ok(!ui.text().includes(digest) && !ui.text().includes(ui.id));
    assert.ok(!ui.find("[data-state=unknown]") && !ui.find("#privacy-detail"));
    assert.ok(!ui.button("查詢待核對原筆 1") && !ui.button("以原鍵核對操作回執"));
    await ui.click("返回恢復清單");
    await ui.enter();
    assert.ok(!ui.button("查詢待核對原筆 1"));
    assert.equal((await fixture()).events, deniedAt === "replay" ? 4 : 3);
  });
}

test("no receipt recovery with same version, invalid ETag, wrong request or withdrawn actions", async t => {
  const ui = await scenario(t, "approved");
  ui.transport.actions = ["process"];
  let previous;
  ui.transport.after = async (_request, response) => {
    previous = await response.clone().json();
    return response;
  };
  await ui.query();
  ui.transport.after = () => { throw new TypeError("lost"); };
  await ui.click("提交核准處置");
  await until(() => ui.find("[data-state=unknown]"));
  for (const [data, tag] of [[previous, '"3"'], [previous, '"4"'], [{ ...previous, request_id: crypto.randomUUID() }, '"3"']]) {
    ui.transport.after = () => Response.json(data, { headers: { ETag: tag } });
    await ui.click("查詢原筆");
    await until(() => ui.find("[data-state=unknown]"));
    assert.ok(!ui.button("以原鍵核對操作回執") && !ui.button("提交核准處置"));
    assert.ok(ui.text().includes(ui.posts[0].key));
  }
  ui.transport.after = (_request, response) => response;
  ui.transport.actions = [];
  await ui.click("查詢原筆");
  await ui.detail("處置回執待查");
  assert.ok(!ui.button("以原鍵核對操作回執"));
  assert.equal(ui.posts.length, 1);
});

test("non-replayed or mismatching command receipt cannot clear unknown, old receipt cannot overwrite newer case", async t => {
  const ui = await scenario(t, "reply");
  ui.transport.actions = ["reply"];
  await ui.query();
  ui.transport.after = () => { throw new TypeError("lost"); };
  await ui.click("提交安全回覆");
  await until(() => ui.find("[data-state=unknown]"));
  ui.transport.actions = ["lookup"];
  for (const wrong of ["replayed", "action", "status", "version", "request_id"]) {
    ui.transport.after = async (request, response) => {
      if (request.method === "GET") return response;
      const data = await response.json();
      const headers = new Headers(response.headers);
      if (wrong === "replayed") headers.set("Idempotency-Replayed", "false");
      else data[wrong] = { action: "process", status: "responded", version: 9, request_id: crypto.randomUUID() }[wrong];
      return Response.json(data, { headers });
    };
    await ui.click("查詢原筆");
    await ui.click("以原鍵核對操作回執");
    await ui.alert("未取得相符的原命令回執");
    assert.ok(ui.text().includes(ui.posts[0].key));
    assert.ok(!ui.button("提交安全回覆") && !ui.text().includes("安全回覆已送達"));
  }
  ui.transport.after = (_request, response) => response;
  await fixture({ advance: true });
  await ui.click("查詢原筆");
  await ui.click("以原鍵核對操作回執");
  await until(() => ui.text().includes("已核對原命令回執"));
  await ui.detail("回覆回執待查 · v7");
  assert.match(ui.text(), /已寄送，尚未送達/);
  ui.posts.forEach(p => assert.deepEqual(p, ui.posts[0]));
  assert.equal((await fixture()).events, 7);
});

test("a claimed delivery cannot hide unfinished work or lack delivery evidence", async t => {
  const ui = await scenario(t, "reply");
  ui.transport.actions = ["reply"];
  await ui.query();
  await ui.click("提交安全回覆");
  await ui.detail("回覆回執待查");
  await fixture({ advance: true });
  for (const fault of ["missing proof", "unfinished work"]) {
    ui.transport.after = async (_request, response) => {
      const data = await response.json();
      const [work, reply] = data.operations;
      data.status = "responded";
      reply.status = reply.observations[0].status = "delivered";
      if (fault === "missing proof") reply.observations[0].evidence_id = null;
      else work.status = work.observations[0].status = "unknown";
      return Response.json(data, { headers: response.headers });
    };
    await ui.query();
    assert.ok(!ui.text().includes("安全回覆已送達"), fault);
    assert.ok(!ui.find("#privacy-detail"));
  }
  assert.equal(ui.posts.length, 1);
});

test("an older replay with an impossible reply status does not unlock the current record", async t => {
  const ui = await scenario(t, "reply");
  ui.transport.actions = ["reply"];
  await ui.query();
  ui.transport.after = () => { throw new TypeError("lost"); };
  await ui.click("提交安全回覆");
  await until(() => ui.find("[data-state=unknown]"));
  await fixture({ advance: true });
  ui.transport.actions = ["lookup"];
  ui.transport.after = async (request, response) => request.method === "POST"
    ? Response.json({ ...await response.json(), status: "responded" }, { headers: response.headers }) : response;
  await ui.click("查詢原筆");
  await ui.click("以原鍵核對操作回執");
  await until(() => !ui.find("#privacy-id").disabled);
  assert.ok(ui.find("[data-state=unknown]"), "a reply command cannot be its own delivered receipt");
  assert.ok(ui.text().includes(ui.posts[0].key));
  assert.equal((await fixture()).events, 7);
});

test("a stale reply_ready label cannot re-enable dispatch while the secure reply is unknown", async t => {
  const ui = await scenario(t, "reply");
  ui.transport.actions = ["reply"];
  await ui.query();
  ui.transport.actions = ["lookup"];
  await ui.click("提交安全回覆");
  await ui.detail("回覆回執待查");
  const op = (await fixture()).operations.at(-1).operation_id;
  await ui.click("查原操作回執 · " + op);
  await until(() => ui.text().includes("安全回覆 · 結果未知"));
  ui.transport.actions = ["reply"];
  ui.transport.after = async (_request, response) =>
    Response.json({ ...await response.json(), status: "reply_ready" }, { headers: response.headers });
  await ui.query();
  assert.ok(!ui.button("提交安全回覆"), "unknown operation still exists");
  assert.ok(!ui.find("#privacy-detail"));
  assert.equal(ui.posts.length, 2);
});

test("returned reply can be revised and approved again without repeating data processing", async t => {
  const ui = await scenario(t, "reply");
  ui.transport.actions = ["reply"];
  await ui.query();
  ui.transport.actions = ["lookup"];
  await ui.click("提交安全回覆");
  await ui.detail("回覆回執待查");
  const returned = await fixture({ observation: "returned" });
  await ui.click("查原操作回執 · " + returned);
  await ui.detail("回覆退回");
  assert.ok(!ui.button("提交安全回覆"));
  await fixture({ drift: true });
  await ui.switchTo("maker");
  ui.transport.actions = ["assess"];
  await ui.query();
  await ui.click("送核處置或回覆");
  await ui.detail("待異人核決");
  await ui.switchTo("checker");
  ui.transport.actions = ["approve"];
  await ui.query();
  await ui.click("核准本版方案");
  await ui.detail("待安全回覆");
  await ui.switchTo("owner");
  ui.transport.actions = ["reply", "process"];
  await ui.query();
  assert.ok(!ui.button("提交核准處置"));
  await ui.click("提交安全回覆");
  await ui.detail("回覆回執待查");
  const { operations } = await fixture();
  assert.deepEqual(operations.map(o => o.kind), ["prepare_access", "secure_reply", "secure_reply"]);
  assert.equal(operations[1].operation_id, returned);
  assert.notEqual(operations[2].operation_id, returned);
  assert.equal(operations[2].target.revision, 2);
});
