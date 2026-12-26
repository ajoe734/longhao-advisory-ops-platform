import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { webcrypto } from "node:crypto";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

// Feed the actual browser requests to DEV-4's unmounted controller over stdin.
// DEV-3's fake channel counts submissions separately from M04 POSTs and lookups.
const driver = String.raw`
import sys, json
from dataclasses import asdict
import conftest as fixtures
from test_ux5_filing_lifecycle import Scenario, case_id
from modules.aml_cft.http import M04Controller
officer, reviewer = fixtures.officer.__wrapped__(), fixtures.supervisor.__wrapped__()
actors = {"officer": officer, "reviewer": reviewer, "other": fixtures.officer_b.__wrapped__()}
m04 = fixtures.m04.__wrapped__()
case = case_id.__wrapped__(m04, officer, fixtures.adapter.__wrapped__())
flow = Scenario(m04, case, officer, reviewer)
controller = M04Controller(flow.service)
if sys.argv[1:] == ["deny"]:
    flow.service.decide_aml_case(reviewer, case, {"decision": "deny", "risk_level": "high", "reason_code": "synthetic",
        "restricted_evidence_ids": [fixtures.EVIDENCE_2]}, expected_version=1, idempotency_key="decide-01")
print(json.dumps({"id": case, "actors": {k: v.actor_id for k,v in actors.items()}, "asset": fixtures.EVIDENCE_2}))
for line in sys.stdin:
    req = json.loads(line)
    for k,v in req["channel"].items():
        setattr(flow.provider, k, v)
    headers = req["headers"]
    res = controller.handle(req["operation"], actors[headers["authorization"]],
        path={"aml_case_id": case}, headers=headers, body=req.get("body"))
    print(json.dumps({**asdict(res), "submissions": len(flow.provider.submissions), "lookups": len(flow.provider.lookups)}))
`;

async function fixture(t, ...setup) {
  const child = spawn("python3", ["-u", "-c", driver, ...setup], {
    cwd: fileURLToPath(new URL(".", import.meta.url)), stdio: ["pipe", "pipe", "inherit"],
  });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  t.after(() => child.stdin.end());
  async function read() {
    const line = await lines.next();
    assert.ok(!line.done, "M04 fixture stopped");
    return JSON.parse(line.value);
  }
  const { id, actors, asset } = await read();
  const identities = Object.entries(actors).map(([key, actor_id]) => ({
    key, actor_id, actor_type: "human", roles: [key === "reviewer" ? "aml_supervisor" : "aml_officer"],
    label: key === "reviewer" ? "合成主管" : "合成專責", group: "合成", authorization: key,
  }));
  const url = "/api/v1/aml/cases/" + id;
  const calls = [];
  const channel = {};
  const backend = {
    id, url, identities, asset, calls, channel,
    posts: () => calls.filter(call => call.method === "POST"),
    async fetch(path, init = {}) {
      if (path === "/health/ready") return Response.json({
        status: "degraded", environment: "test", provider_mode: "synthetic", module_count: 14,
        loaded_modules: 1, missing_module_count: 13, broken_module_count: 0, release_gate_passed: false,
        modules: [{ module_id: "M04", slug: "aml_cft", title: "AML/CFT", status: "loaded", error_code: null }],
      });
      if (path === "/internal/platform/dev-identities") return Response.json({ items: identities });
      const method = init.method ?? "GET";
      const call = { path, method, headers: Object.fromEntries(new Headers(init.headers)), body: init.body, cache: init.cache };
      // Readiness may resolve before the identity list on a real network.
      if (!actors[call.headers.authorization]) return new Response(null, { status: 401 });
      calls.push(call);
      const response = await backend.intercept?.(call);
      if (response) return response;
      assert.ok([url, url + "/filing", url + "/actions"].includes(path), path);
      const operation = path === url ? "get_aml_case" : path === url + "/actions" ? "add_aml_case_action" : method === "GET" ? "get_aml_filing" : "command_aml_filing";
      child.stdin.write(JSON.stringify({ operation, headers: call.headers, body: init.body && JSON.parse(init.body), channel }) + "\n");
      const result = await read();
      call.result = result;
      return await backend.after?.(call) ?? Response.json(result.body, { status: result.status, headers: result.headers });
    },
  };
  return backend;
}

async function until(check) {
  for (let i = 0; i < 400; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, backend, as = "officer") {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=" + as + "#/aml/cases/" + backend.id,
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  window.fetch = backend.fetch;
  window.confirm = () => true;
  Object.defineProperty(window, "crypto", { value: webcrypto });
  window.TextEncoder = TextEncoder;
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = label => [...window.document.querySelectorAll("#main button")].find(b => b.textContent === label);
  const text = () => find("#main").textContent;
  const click = async label => {
    await until(() => button(label) && !button(label).disabled);
    button(label).click();
  };
  const ready = () => find(".m04-filing-layout");
  const switchTo = async key => {
    const select = find(".identity select");
    select.value = key;
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
    await until(() => find("#aml-case-detail-title") && select.value === key);
  };
  const enter = async key => {
    if (key) await switchTo(key);
    await click("受限申報");
    await until(ready);
  };
  const fill = (value, index = 0) => {
    const field = window.document.querySelectorAll("textarea")[index];
    Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value").set.call(field, value);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
  };
  const draft = async content => {
    const details = find(".m04-filing textarea").closest("details");
    if (!details.open) details.querySelector("summary").click();
    fill(content);
    find(".m04-filing input[type=checkbox]").click();
    await click("送申報核決");
  };
  const decide = async (action, reason) => {
    fill(reason);
    await click(action === "return" ? "退回申報稿" : "核准此版本");
  };
  const shows = value => until(() => ready() && text().includes(value));
  await until(() => find("#aml-case-detail-title"));
  return { window, find, button, text, click, enter, switchTo, fill, draft, decide, shows };
}

test("UI-10 opens S17.3 only on request and handles an unmounted filing route", async t => {
  const server = await fixture(t);
  server.intercept = call => call.path.endsWith("/filing") ? new Response(null, { status: 404 }) : null;
  const ui = await mount(t, server);
  assert.equal(server.calls.length, 1);
  assert.ok(ui.button("受限申報"), "UI-10 lacks a filing work mode");
  assert.match(ui.find(".topbar").textContent, /1\/14 已載入・本機降級模式/);
  await ui.click("受限申報");
  await until(() => ui.text().includes("申報功能目前不可用"));
  assert.equal(server.calls.filter(c => c.path.endsWith("/filing")).length, 1);
  assert.equal(server.posts().length, 0);
  assert.equal(ui.find("textarea"), null);
});

const content = " 合成查核依據及事實\n附件一，請核對。 ";
const reason = "合成主管核決依據";

async function approved(t, server) {
  const ui = await mount(t, server);
  await ui.enter();
  await ui.draft(content);
  await ui.shows("第 1 版・待核決");
  await ui.enter("reviewer");
  await ui.decide("approve", reason);
  await ui.shows("第 1 版・已核准");
  await ui.enter("officer");
  return ui;
}

function checkReplay(server, statuses, submissions, lookups) {
  const posts = server.posts().filter(call => JSON.parse(call.body).action === "submit");
  assert.deepEqual(posts.map(call => call.result.status), statuses);
  assert.deepEqual(posts.map(call => call.result.submissions), submissions);
  assert.deepEqual(posts.map(call => call.result.lookups), lookups);
  for (const call of posts.slice(1)) {
    assert.equal(call.path, posts[0].path);
    assert.equal(call.headers["if-match"], posts[0].headers["if-match"]);
    assert.equal(call.headers["idempotency-key"], posts[0].headers["idempotency-key"]);
    assert.equal(call.headers.authorization, posts[0].headers.authorization);
    assert.equal(call.body, posts[0].body);
    assert.equal(call.result.headers["Idempotency-Replayed"], "true");
  }
}

test("draft, return, revise, approve, correction receipt and reapproval bind every version and digest", async t => {
  const server = await fixture(t);
  const ui = await mount(t, server);
  await ui.enter();
  assert.ok(ui.button("送申報核決").disabled);
  await ui.draft(content);
  await ui.shows("第 1 版・待核決");
  assert.ok(ui.text().includes(content));
  assert.equal(ui.button("核准此版本"), undefined);
  await ui.enter("reviewer");
  assert.equal(ui.button("送申報核決"), undefined);
  await ui.decide("return", "缺少合成時點");
  await ui.shows("第 1 版・核決退回");
  await ui.enter("officer");
  assert.ok(ui.text().includes("缺少合成時點"));
  await ui.draft(content + "補足時點");
  await ui.shows("第 2 版・待核決");
  await ui.enter("reviewer");
  await ui.decide("approve", reason);
  await ui.shows("第 2 版・已核准");
  assert.equal(ui.button("提交核准版本"), undefined);
  await ui.enter("officer");
  server.channel.outcome = "correction_required";
  await ui.click("提交核准版本");
  await ui.shows("第 2 版・通路要求補正");
  assert.ok(ui.text().includes("synthetic-proof-1"));
  assert.equal(ui.button("提交核准版本"), undefined);
  await ui.draft(content + "指定補正");
  await ui.shows("第 3 版・待核決");
  assert.ok(ui.text().includes("補正第 2 版・原回執 synthetic-proof-1"));
  assert.equal(ui.button("提交核准版本"), undefined);
  await ui.enter("reviewer");
  await ui.decide("approve", "補正核准");
  await ui.shows("第 3 版・已核准");
  await ui.enter("officer");
  server.channel.outcome = "accepted";
  await ui.click("提交核准版本");
  await ui.shows("第 3 版・已取得收件回執");
  assert.ok(ui.text().includes("synthetic-proof-2"));
  await ui.click("第 1 版・核決退回");
  await ui.shows("缺少合成時點");
  assert.equal(ui.find("textarea"), null);
  const posts = server.posts();
  const [one, , two, approve, , three, reapprove] = posts.map(c => c.result.body);
  const refs = [server.asset];
  assert.deepEqual(posts.map(c => JSON.parse(c.body)), [
    { action: "draft", content, restricted_evidence_ids: refs },
    { action: "return", revision: 1, document_sha256: one.document_sha256, reason: "缺少合成時點" },
    { action: "draft", content: content + "補足時點", restricted_evidence_ids: refs },
    { action: "approve", revision: 2, document_sha256: two.document_sha256, reason },
    { action: "submit", revision: 2, approval_sha256: approve.approval_sha256 },
    { action: "correct", content: content + "指定補正", restricted_evidence_ids: refs, correction_of: 2 },
    { action: "approve", revision: 3, document_sha256: three.document_sha256, reason: "補正核准" },
    { action: "submit", revision: 3, approval_sha256: reapprove.approval_sha256 },
  ]);
  assert.deepEqual(posts.map(c => c.headers["if-match"]), [1,2,3,4,5,7,8,9].map(v => '"' + v + '"'));
  assert.deepEqual(posts.map(c => c.result.submissions), [0,0,0,0,1,1,1,2]);
  assert.equal(new Set(posts.map(c => c.headers["idempotency-key"])).size, 8);
  assert.ok(server.calls.every(c => c.cache === "no-store"));
  for (const store of [ui.window.localStorage, ui.window.sessionStorage]) {
    assert.doesNotMatch(JSON.stringify(store), /合成查核|核決依據|synthetic-proof/);
  }
  assert.doesNotMatch(ui.window.document.querySelector(".topbar").textContent, /合成查核|核決依據/);
});

test("acceptance followed by HTTP loss stays unknown across navigation until same-key lookup", async t => {
  const server = await fixture(t);
  const ui = await approved(t, server);
  server.after = call => {
    if (call.method === "POST") {
      server.after = undefined;
      throw new TypeError("synthetic response lost");
    }
  };
  await ui.click("提交核准版本");
  await until(() => ui.text().includes("結果未知"));
  assert.equal(server.posts().at(-1).result.body.state, "accepted");
  assert.equal(ui.button("提交核准版本"), undefined);
  await ui.click("重讀申報紀錄");
  await ui.shows("原請求待查");
  assert.doesNotMatch(ui.text(), /已取得收件回執|synthetic-proof/);
  await ui.enter("other");
  assert.equal(ui.button("查原申報／回存回執"), undefined);
  await ui.enter("officer");
  await ui.shows("原請求待查");
  checkReplay(server, [200], [1], [0]);
  await ui.click("查原申報／回存回執");
  await ui.shows("已取得收件回執");
  assert.ok(ui.text().includes("synthetic-proof-1"));
  checkReplay(server, [200, 200], [1, 1], [0, 0]);
});

test("202 pending only queries the original provider intent, even after inconclusive lookup", async t => {
  const server = await fixture(t);
  const ui = await approved(t, server);
  server.channel.lose_response = true;
  server.channel.unknown = true;
  await ui.click("提交核准版本");
  await ui.shows("等待外部結果");
  assert.equal(ui.button("提交核准版本"), undefined);
  assert.equal(ui.button("送申報核決"), undefined);
  await ui.click("查原申報／回存回執");
  await until(() => server.posts().at(-1).result?.lookups === 1 && ui.button("查原申報／回存回執"));
  server.channel.unknown = false;
  await ui.click("查原申報／回存回執");
  await ui.shows("已取得收件回執");
  checkReplay(server, [202, 202, 200], [1, 1, 1], [0, 1, 2]);
});

test("412 retains the original for comparison and blocks stale reads before fresh confirmation", async t => {
  const server = await fixture(t);
  const ui = await mount(t, server);
  await ui.enter();
  const stale = server.calls.slice(0, 2);
  const competing = await server.fetch(server.url + "/filing", {
    method: "POST", headers: { authorization: "other", "If-Match": '"1"', "Idempotency-Key": "competing-1" },
    body: JSON.stringify({ action: "draft", content: "另一位專責的新稿", restricted_evidence_ids: [server.asset] }),
  });
  assert.equal(competing.status, 200);
  await ui.draft(content);
  await until(() => ui.text().includes("原案件版本 1"));
  assert.equal(server.posts().at(-1).result.status, 412);
  assert.equal(ui.find("textarea"), null);
  server.intercept = () => Response.json(stale[0].result.body, { headers: stale[0].result.headers });
  await ui.click("重讀申報紀錄");
  await until(() => ui.text().includes("尚未讀到最新案件版本"));
  assert.equal(ui.button("確認差異並使用新版"), undefined);
  server.intercept = undefined;
  await ui.click("重新載入");
  await ui.shows("您看的版本 1・目前版本 2");
  assert.equal(ui.button("送申報核決"), undefined);
  await ui.click("比較差異");
  assert.ok(ui.text().includes("另一位專責的新稿"));
  await ui.shows("原輸入內容");
  assert.ok(ui.text().includes(content));
  await ui.click("確認差異並使用新版");
  await until(() => ui.find("textarea"));
  assert.equal(ui.find("textarea").value, "");
  assert.equal(server.posts().length, 2);
  await ui.draft("再次核對後的合成新稿");
  await ui.shows("第 2 版・待核決");
  const mine = server.posts().filter(call => call.headers.authorization === "officer");
  assert.deepEqual(mine.map(call => call.headers["if-match"]), ['"1"', '"2"']);
  assert.deepEqual(mine.map(call => call.result.submissions), [0, 0]);
});

test("unproven staff identity and missing server authority never expose commands", async t => {
  const server = await fixture(t);
  delete server.identities[0].actor_type;
  const ui = await mount(t, server);
  assert.equal(ui.button("受限申報"), undefined);
  assert.equal(server.calls.length, 1);
  server.after = call => call.path === server.url
    ? Response.json({ ...call.result.body, allowed_actions: [] }, { headers: call.result.headers }) : null;
  await ui.enter("other");
  assert.match(ui.text(), /無可確認的申報操作權限/);
  assert.equal(ui.find("textarea"), null);
  assert.equal(server.posts().length, 0);
});

test("dedicated read rejects altered text, digest, cross-case documents and a stale approval", async t => {
  const server = await fixture(t);
  const ui = await approved(t, server);
  for (const alter of [
    row => { row.document.content = "未核准的合成內容"; },
    row => { row.approval_sha256 = "a".repeat(64); },
    row => { row.document.case_id = server.asset; },
    row => { row.document.tenant_id = server.asset; },
    row => { row.decision = null; },
  ]) {
    const count = server.calls.length;
    server.after = call => {
      if (call.path === server.url) return;
      alter(call.result.body.revisions[0]);
      return Response.json(call.result.body, { headers: call.result.headers });
    };
    await ui.click("重讀申報紀錄");
    await until(() => server.calls.length >= count + 2 && ui.text().includes("無法驗證申報紀錄"));
    assert.doesNotMatch(ui.text(), /合成查核|未核准的合成內容/);
    assert.equal(ui.button("提交核准版本"), undefined);
  }
  server.after = call => Response.json({ ...call.result.body, version: 4 }, { headers: { ETag: '"4"' } });
  await ui.click("重讀申報紀錄");
  await ui.shows("案件已異動");
  assert.equal(ui.button("提交核准版本"), undefined);
  assert.equal(server.posts().length, 2);
});

test("a denied lookup and revoked case scope remove replay and content without freeing a fresh submit", async t => {
  const server = await fixture(t);
  const ui = await approved(t, server);
  server.channel.lose_response = true;
  await ui.click("提交核准版本");
  await ui.shows("等待外部結果");
  server.intercept = call => call.method === "POST" ? new Response(null, { status: 403 }) : null;
  await ui.click("查原申報／回存回執");
  await until(() => ui.text().includes("申報功能目前不可用"));
  assert.doesNotMatch(ui.text(), /合成查核|核決依據|synthetic-proof/);
  assert.equal(ui.button("查原申報／回存回執"), undefined);
  server.intercept = undefined;
  server.after = call => call.path === server.url
    ? Response.json({ ...call.result.body, allowed_actions: [] }, { headers: call.result.headers }) : null;
  await ui.click("重讀申報紀錄");
  await ui.shows("無法核對原意圖或操作權限");
  assert.equal(ui.button("查原申報／回存回執"), undefined);
  assert.equal(ui.button("提交核准版本"), undefined);
  server.after = undefined;
  await ui.click("重讀申報紀錄");
  await ui.click("查原申報／回存回執");
  await ui.shows("已取得收件回執");
  const posts = server.posts().slice(2);
  assert.equal(posts.length, 3);
  assert.equal(new Set(posts.map(c => c.headers["idempotency-key"])).size, 1);
  assert.deepEqual(posts.map(c => c.result?.submissions), [1, undefined, 1]);
  server.intercept = call => call.path.endsWith("/filing") ? new Response(null, { status: 403 }) : null;
  await ui.click("重讀申報紀錄");
  await until(() => ui.text().includes("申報功能目前不可用"));
  assert.doesNotMatch(ui.text(), /合成查核|核決依據|synthetic-proof/);
});

test("lost request with no recorded intent cannot be submitted under a new or old key", async t => {
  const server = await fixture(t);
  const ui = await approved(t, server);
  server.intercept = call => { if (call.method === "POST") throw new TypeError("synthetic disconnect"); };
  await ui.click("提交核准版本");
  await until(() => ui.text().includes("結果未知"));
  await ui.click("重讀申報紀錄");
  await ui.shows("無法核對原意圖或操作權限");
  assert.equal(ui.button("查原申報／回存回執"), undefined);
  assert.equal(ui.button("提交核准版本"), undefined);
  assert.equal(ui.button("送申報核決"), undefined);
  assert.equal(server.posts().length, 3);
  assert.equal(server.calls.at(-1).result.submissions, 0);
});

for (const change of ["case", "identity"]) {
  test("late submission cannot disclose the previous filing after a change of " + change, async t => {
    const server = await fixture(t);
    const ui = await approved(t, server);
    const late = Promise.withResolvers();
    server.after = call => call.method === "POST" ? late.promise : null;
    await ui.click("提交核准版本");
    await until(() => server.posts().at(-1).result?.submissions === 1);
    const second = "77777777-0000-0000-0000-000000000002";
    if (change === "case") {
      const previous = server.calls.find(c => c.path === server.url).result.body;
      server.intercept = call => call.path.endsWith(second)
        ? Response.json({ ...previous, id: second, evidence_previews: [], restricted_evidence_ids: [], screenings: [] }) : null;
      ui.window.location.hash = "#/aml/cases/" + second;
      await until(() => ui.text().includes(second));
    } else await ui.switchTo("other");
    assert.doesNotMatch(ui.text(), /合成查核|核決依據|synthetic-proof/);
    late.resolve();
    await delay(30);
    assert.doesNotMatch(ui.text(), /合成查核|核決依據|synthetic-proof|已取得收件回執/);
    if (change === "case") {
      ui.window.location.hash = "#/aml/cases/" + server.id;
      await until(() => ui.text().includes(server.id));
      await ui.enter();
    } else await ui.enter("officer");
    await ui.shows("原請求待查");
    await ui.click("查原申報／回存回執");
    await ui.shows("已取得收件回執");
    checkReplay(server, [200, 200], [1, 1], [0, 0]);
  });
}

test("loss of the lookup response also keeps a stored receipt unconfirmed until original-key recovery", async t => {
  const server = await fixture(t);
  const ui = await approved(t, server);
  server.channel.lose_response = true;
  await ui.click("提交核准版本");
  await ui.shows("等待外部結果");
  server.after = call => {
    if (call.method === "POST") {
      server.after = undefined;
      throw new TypeError("synthetic receipt response loss");
    }
  };
  await ui.click("查原申報／回存回執");
  await until(() => ui.text().includes("結果未知"));
  await ui.click("重讀申報紀錄");
  await until(() => ui.button("查原申報／回存回執"));
  assert.equal(ui.text().includes("已取得收件回執"), false);
  assert.ok(ui.text().includes("結果未知"));
  await ui.click("查原申報／回存回執");
  await ui.shows("已取得收件回執");
  checkReplay(server, [202, 200, 200], [1, 1, 1], [0, 1, 1]);
});

test("historical reference cannot establish a receipt and a previous maker cannot review their own draft", async t => {
  const server = await fixture(t);
  server.identities[1].actor_id = server.identities[0].actor_id;
  server.after = call => {
    if (call.path !== server.url) return;
    const item = call.result.body;
    item.actions.push({
      id: server.id, actor_id: server.identities[0].actor_id, action: "record_filing_reference",
      reason_code: "合成舊引用", occurred_at: item.updated_at, note_asset_id: server.asset,
    });
    return Response.json(item, { headers: call.result.headers });
  };
  const ui = await mount(t, server);
  assert.ok(ui.text().includes("登錄歷史申報引用"));
  await ui.enter();
  assert.ok(ui.text().includes("尚未建稿"));
  assert.equal(ui.button("查原申報／回存回執"), undefined);
  await ui.draft(content);
  await ui.shows("第 1 版・待核決");
  await ui.enter("reviewer");
  assert.equal(ui.button("核准此版本"), undefined);
  assert.equal(ui.button("退回申報稿"), undefined);
  assert.equal(server.posts().length, 1);
  assert.equal(server.calls.at(-1).result.submissions, 0);
});

test("a late restricted history cannot cross identity and an unrelated intent cannot authorize recovery", async t => {
  const server = await fixture(t);
  const ui = await approved(t, server);
  const late = Promise.withResolvers();
  const started = Promise.withResolvers();
  server.after = call => {
    if (call.path.endsWith("/filing")) {
      started.resolve();
      return late.promise;
    }
  };
  await ui.click("重讀申報紀錄");
  await started.promise;
  await ui.switchTo("other");
  late.resolve();
  await delay(30);
  assert.doesNotMatch(ui.text(), /合成查核|核決依據|已核准，待申報/);
  server.after = undefined;
  await ui.enter("officer");
  server.channel.lose_response = true;
  await ui.click("提交核准版本");
  await ui.shows("等待外部結果");
  server.after = call => {
    if (call.path === server.url) return;
    call.result.body.revisions[0].intent.submitted_by = server.identities[2].actor_id;
    return Response.json(call.result.body, { headers: call.result.headers });
  };
  await ui.click("重讀申報紀錄");
  await ui.shows("無法核對原意圖或操作權限");
  assert.equal(ui.button("查原申報／回存回執"), undefined);
  checkReplay(server, [202], [1], [0]);
});

test("a mismatched receipt is not success and recovery requires the original replay header", async t => {
  const server = await fixture(t);
  const ui = await approved(t, server);
  server.after = call => {
    if (call.method !== "POST") return;
    const { body, headers } = call.result;
    if (server.posts().length === 3) body.receipt.submission_id = server.asset;
    else headers["Idempotency-Replayed"] = "false";
    return Response.json(body, { headers });
  };
  await ui.click("提交核准版本");
  for (const count of [3, 4]) {
    await until(() => ui.text().includes("結果未知") && !ui.find(".m04-filing-layout"));
    assert.equal(server.posts().length, count);
    await ui.click("重讀申報紀錄");
    await ui.shows("原請求待查");
    assert.doesNotMatch(ui.text(), /已取得收件回執|synthetic-proof/);
    if (count === 4) server.after = undefined;
    await ui.click("查原申報／回存回執");
  }
  await ui.shows("已取得收件回執");
  const posts = server.posts().slice(2);
  assert.equal(new Set(posts.map(c => c.headers["idempotency-key"])).size, 1);
  assert.deepEqual(posts.map(c => c.result.submissions), [1, 1, 1]);
});

// The existing ux5-uat job pins the checkout, builds dist and installs CJK
// glyphs. Keep this evidence separate from the S00.1 pair and its receipts.
// No server, live account, provider, or VM browser is used.
if (process.env.GITHUB_ACTIONS === "true" && process.env.UX5_SHA && process.env.RUNNER_TEMP) {
  test("hosted S17.3 Traditional Chinese 1440x900 workbench and receipt evidence", async t => {
    const { mkdir, readFile, writeFile } = await import("node:fs/promises");
    const { join } = await import("node:path");
    const { execFileSync } = await import("node:child_process");
    const sha = execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim();
    assert.equal(sha, process.env.UX5_SHA);
    const out = join(process.env.RUNNER_TEMP, "ux5", "pair", "aml-filing");
    await mkdir(out, { recursive: true });
    const server = await fixture(t);
    const browser = await require("playwright").chromium.launch({ channel: "chrome", headless: true });
    t.after(() => browser.close());
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, locale: "zh-TW" });
    page.on("dialog", dialog => dialog.accept());
    await page.route("**/*", async route => {
      const request = route.request();
      const { origin, pathname } = new URL(request.url());
      if (origin !== "https://example.invalid") return route.abort();
      if (pathname === "/admin/" || /^\/admin\/assets\/[\w.-]+\.(js|css)$/.test(pathname)) {
        const file = pathname === "/admin/" ? "index.html" : pathname.slice("/admin/".length);
        const data = await readFile(new URL("dist/" + file, admin));
        const contentType = file.endsWith(".js") ? "text/javascript" : file.endsWith(".css") ? "text/css" : "text/html";
        return route.fulfill({ body: data, contentType: contentType + "; charset=utf-8" });
      }
      if (!/^\/(api|internal|health)\//.test(pathname)) return route.abort();
      const res = await server.fetch(pathname, {
        method: request.method(), headers: await request.allHeaders(), body: request.postData() ?? undefined,
      });
      return route.fulfill({ body: await res.text(), status: res.status, headers: Object.fromEntries(res.headers) });
    });
    const click = name => page.getByRole("button", { name, exact: true }).click();
    const capture = async (state, expected) => {
      await page.locator(".m04-filing-layout").getByText(expected, { exact: false }).first().waitFor();
      await page.evaluate(async () => { await document.fonts.ready; window.scrollTo(0, 0); });
      assert.match(await page.locator(".topbar").innerText(), /1\/14 已載入・本機降級模式/);
      if (state === "pending") await page.locator(".m04-filing").scrollIntoViewIfNeeded();
      assert.equal(await page.locator("html").getAttribute("lang"), "zh-Hant");
      assert.ok(await page.locator(".screen").evaluate(el => el.scrollWidth <= el.clientWidth));
      await page.screenshot({ path: join(out, "work-aml-" + state + "-1440.png") });
    };
    await page.goto("https://example.invalid/admin/?as=officer#/aml/cases/" + server.id);
    await click("受限申報");
    await page.locator(".m04-filing textarea").fill(content);
    await page.locator(".m04-filing input[type=checkbox]").check();
    await capture("draft", "送申報核決");
    await click("送申報核決");
    await page.getByRole("heading", { name: "第 1 版・待核決" }).waitFor();
    await page.locator(".identity select").selectOption("reviewer");
    await click("受限申報");
    await page.locator(".m04-filing textarea").fill(reason);
    await capture("review", "核准此版本");
    await click("核准此版本");
    await page.getByRole("heading", { name: "第 1 版・已核准，待申報" }).waitFor();
    await page.locator(".identity select").selectOption("officer");
    await click("受限申報");
    server.channel.lose_response = true;
    await click("提交核准版本");
    await capture("pending", "等待外部結果");
    await click("查原申報／回存回執");
    await capture("receipt", "synthetic-proof-1");
    checkReplay(server, [202, 200], [1, 1], [0, 1]);
    const effects = server.posts().map(c => ({
      action: JSON.parse(c.body).action, version: c.headers["if-match"], status: c.result.status,
      submissions: c.result.submissions, lookups: c.result.lookups,
    }));
    await writeFile(join(out, "effects-aml-filing.json"), JSON.stringify({ sha, synthetic: true, effects }, null, 2));
  });
}

test("closing needs a receipt or a supervisor's decision not to file, and a new draft reopens that decision", async t => {
  const server = await fixture(t, "deny");
  const ui = await mount(t, server);
  const field = label => [...ui.window.document.querySelectorAll("#main label")].find(node => node.textContent.startsWith(label))
    ?.querySelector("input, select, textarea");
  const set = (label, value) => {
    const node = field(label);
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(node), "value").set.call(node, value);
    node.dispatchEvent(new ui.window.Event(node.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  };
  const close = async () => {
    set("調查動作", "close_case");
    await until(() => field("下次覆核日"));
    set("調查或處置理由", "synthetic_close");
    set("下次覆核日", "2099-01-31");
    ui.find('.m04-filing input[type="radio"]').click();
    await ui.click("送出調查作業");
  };
  const decline = async value => {
    const details = field("不申報的理由").closest("details");
    if (!details.open) details.querySelector("summary").click();
    set("不申報的理由", value);
    details.querySelector("input[type=checkbox]").click();
    await ui.click("決定不申報");
  };
  const commands = action => server.posts().filter(call => JSON.parse(call.body).action === action);

  await ui.enter();
  await ui.shows("主管也沒有決定不申報，目前不能結案");
  assert.equal(ui.button("決定不申報"), undefined, "an officer cannot decide it");
  await close();
  await ui.shows("主管尚未判斷本案是否申報，不能結案");

  // The answer is lost once. The original request is checked with its own key, never sent as a second decision.
  await ui.enter("reviewer");
  assert.ok(ui.text().includes("適用標準待法遵核定（TBD）") && ui.button("決定不申報").disabled);
  let lost = false;
  server.after = call => {
    if (lost || !call.body || JSON.parse(call.body).action !== "no_filing") return null;
    lost = true;
    throw new TypeError("lost response");
  };
  await decline("合成理由：無可疑事實，維持關係限制");
  await until(() => ui.text().includes("請先重讀申報紀錄，再核對原請求"));
  await ui.click("重讀申報紀錄");
  await ui.click("核對原請求");
  await until(() => commands("no_filing")[1]?.result);
  await until(() => ui.text().includes("不申報，改採其他處置・有效") && !ui.button("核對原請求"));
  const [first, again] = commands("no_filing");
  assert.deepEqual([again.body, again.headers["idempotency-key"], again.headers["if-match"], again.result.headers["Idempotency-Replayed"]],
    [first.body, first.headers["idempotency-key"], first.headers["if-match"], "true"]);
  assert.equal(ui.button("決定不申報"), undefined, "nothing is left to decide");

  await ui.enter("officer");
  await ui.shows("主管已決定不申報。");
  assert.ok(ui.text().includes("合成理由：無可疑事實，維持關係限制"));
  await ui.draft(content);
  await ui.shows("不申報，改採其他處置・已有新稿，須重新判斷");
  assert.ok(ui.text().includes("目前不能結案"));
  await ui.enter("reviewer");
  await decline("合成理由：新稿內容不構成可疑事實");
  await ui.shows("不申報，改採其他處置・有效");
  assert.equal(ui.button("核准此版本"), undefined, "the judged draft is withdrawn");
  await ui.enter("officer");
  await close();
  await until(() => ui.text().includes("已受限結案"));
  assert.equal(commands("no_filing").length, 3);
  assert.equal(commands("close_case").at(-1).result.body.state, "closed");
});
