// Run npm --prefix apps/admin run build first. No listening socket or live providers.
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
const prefix = "/api/v1/operations/vendor-engagements/";
const identities = ["owner", "checker", "other", "foreign"].map(key => ({
  key, actor_id: crypto.randomUUID(), actor_type: "human", label: key, group: "合成",
  roles: key === "checker" ? ["compliance_supervisor"] : ["contract_operator", "delivery_operator"],
  authorization: "synthetic-" + key,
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

async function mount(t, respond) {
  const { window } = new JSDOM(html, {
    url: "https://synthetic.invalid/admin/?as=owner#/operations/jobs",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const { document } = window;
  window.innerWidth = 1440;
  window.innerHeight = 900;
  document.head.append(Object.assign(document.createElement("style"), { textContent: css }));
  const requests = [], prompts = [];
  window.confirm = message => { prompts.push(message); return true; };
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ status: "ready" });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    // The left queue has its own cases in ux5-governance-queues.test.mjs.
    if (/^\/api\/v1\/operations\/[a-z-]+$/.test(url)) return Response.json({ items: [], unreadable: 0 });
    if (url.startsWith("/api/v1/operations/recovery?")) {
      return Response.json({ items: [], next_after: null, counts: { waiting: 0, unknown: 0, succeeded: 0, failed: 0 } });
    }
    const headers = init.headers;
    const actor = identities.find(i => i.authorization === headers.get("Authorization"))?.key;
    const request = { url, actor, method: init.method ?? "GET", body: init.body, cache: init.cache,
      type: headers.get("Content-Type"), etag: headers.get("If-Match"), key: headers.get("Idempotency-Key"),
      tenant: headers.has("X-Tenant-Id"), correlation: headers.has("X-Correlation-Id") };
    requests.push(request);
    return respond(request);
  };
  window.eval(script);
  const find = selector => document.querySelector(selector);
  const button = name => [...document.querySelectorAll(".screen button")].find(b => b.textContent === name);
  const text = () => find(".screen")?.textContent ?? "";
  const click = async name => {
    await until(() => button(name) && !button(name).disabled);
    button(name).click();
  };
  const enter = async () => {
    await until(() => find("#recovery-queue"));
    assert.ok(button("供應商風險與合約"), "missing S21.2 vendor entry");
    await click("供應商風險與合約");
    await until(() => find("#vendor-id"));
  };
  await until(() => find(".identity select")?.value === "owner" && find("#recovery-queue"));
  return { window, document, requests, prompts, find, button, text, click, enter };
}

test("1440 · filtered recovery queue opens S21.2 without prefetch and restores keyboard focus", async t => {
  const { window, document, find, button, enter, requests } = await mount(t);
  change(find(".recovery-filters select"), "delivery");
  await enter();
  assert.equal(window.innerWidth, 1440);
  assert.equal(find("#recovery-queue"), null);
  assert.equal(document.activeElement, find("#vendor-id"));
  assert.equal(window.getComputedStyle(find(".work-layout")).display, "grid");
  const back = button("返回恢復清單");
  back.focus();
  assert.equal(document.activeElement, back);
  // jsdom has no native Enter default. Dispatch keyboard activation with detail 0.
  if (back.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }))) {
    back.click();
  }
  await until(() => find("#recovery-queue"));
  assert.equal(find(".recovery-filters select").value, "delivery");
  assert.equal(document.activeElement, button("供應商風險與合約"));
  assert.deepEqual(requests, []);
});

// Exercise the existing DEV-11 router, command bus, ownership checks and store.
// Change synthetic inputs at the ports. The router owns the entire view.
const bridge = spawn("python3", ["-B", "-u", "-c", String.raw`
import json, sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import EventCatalog, PlatformConfig
from longhao_platform.http import create_app
from test_ux5_vendor_http import Case, Http, catalog, BEGIN, CHECK

config = PlatformConfig(environment="test")
with TemporaryDirectory() as tmp:
    official = catalog.__wrapped__(Path(tmp))
    for line in sys.stdin:
        args = json.loads(line)
        if "start" in args:
            mode = args["start"]
            case = Case(EventCatalog([]) if mode == "missing-event" else official)
            h = Http(case)
            client = TestClient(create_app(PlatformRuntime.bootstrap(config, discover_modules=False))) if mode == "shared" else h.client
            p = case.provider
            h.auth._principals["other"] = replace(case.owner, actor_id=uuid4())
            foreign = replace(case.owner, tenant_id=uuid4())
            h.auth._principals["foreign"] = foreign
            case.grant(foreign, "view", "submit")
            if mode == "incomplete":
                p.evaluate(incident=None, service_level=False)
            if mode == "review":
                h.submit()
            if mode in ("approved", "exiting", "exited"):
                h.approve()
            if mode in ("exiting", "exited"):
                h.act(BEGIN, "exiting")
            if mode == "exited":
                for op in h.read()["remaining"]:
                    case.observe(op, "deleted" if op["kind"] == "data" else "revoked")
                h.act(CHECK, "exited")
            result = str(case.uid)
        elif "request" in args:
            r = args["request"]
            headers = {"Authorization": r["actor"] or "unknown"}
            if r["method"] == "POST":
                headers.update({"Content-Type": r["type"], "If-Match": r["etag"], "Idempotency-Key": r["key"]})
            response = client.request(r["method"], r["url"], headers=headers, content=r.get("body"))
            result = {"status": response.status_code, "headers": dict(response.headers), "body": response.text}
        else:
            if args.get("drift"):
                p.source = replace(p.source, version=p.source.version+1, cost="2500.00", access_scope=("demo_export",))
                p.evaluate()
            if args.get("terms"):
                p.evaluate()
            if args.get("grant"):
                case.grant(case.owner, args["grant"])
            if args.get("checker_is_maker"):
                h.auth._principals["checker"] = case.owner
            if args.get("other_check"):
                case.grant(h.auth._principals["other"], "check_exit")
                h.act(CHECK, "exiting", who="other")
            if args.get("revoke"):
                actor = h.auth._principals[args.get("who", "owner")]
                p.grants.remove((actor, case.uid, args["revoke"]))
            if args.get("expire"):
                h.auth._principals.pop("owner")
            if args.get("observe"):
                for op in h.read()["remaining"]:
                    outcome = args["observe"].get(op["kind"])
                    if outcome == "missing":
                        case.observe(op, "revoked", evidence_id=None)
                    elif outcome:
                        case.observe(op, outcome)
            result = {"version": case.record().version if case.record() else 0, "events": len(case.store.outbox()),
                      "audits": len(case.store.audits()), "lookups": [str(o[-1]) for o in p.lookups],
                      "receipts": len(case.store._receipts), "external": p.external_actions}
        print(json.dumps(result))
`], {
  cwd: new URL("../../../", import.meta.url), stdio: ["pipe", "pipe", "inherit"],
  env: { ...process.env, PYTHONPATH: ".:apps/api/src:tests/modules/recovery", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
});
const closed = once(bridge, "close");
const lines = createInterface({ input: bridge.stdout })[Symbol.asyncIterator]();
test.after(async () => {
  bridge.stdin.end();
  assert.equal((await closed)[0], 0);
});
async function fixture(args = {}) {
  bridge.stdin.write(JSON.stringify(args) + "\n");
  const { value, done } = await lines.next();
  assert.ok(!done, "TestClient ended unexpectedly");
  return JSON.parse(value);
}

async function scenario(t, start = "new") {
  const id = await fixture({ start });
  const transport = {};
  const replies = [], posts = [];
  const app = await mount(t, async request => {
    if (request.method === "POST") posts.push(request);
    transport.before?.(request);
    const { body, status, headers } = await fixture({ request });
    const response = { status, headers, data: JSON.parse(body) };
    replies.push(response);
    if (!transport.after) return new Response(body, { status, headers });
    // Only fault and compatibility tests intercept the response.
    const result = await transport.after(request, structuredClone(response));
    return Response.json(result.data, { status: result.status, headers: result.headers });
  });
  const { requests, find, button, text, click, enter } = app;
  await enter();
  t.after(async () => {
    assert.deepEqual((await fixture()).external, []);
    for (const r of requests) {
      assert.equal(r.tenant || r.correlation, false);
      assert.ok(r.actor);
      assert.equal(r.cache, "no-store");
      assert.ok(r.url.startsWith(prefix + id));
      if (r.method === "POST") {
        assert.equal(r.url, prefix + id + "/actions");
        assert.equal(r.type, "application/json");
        assert.match(r.key, /^[A-Za-z0-9._:-]{8,128}$/);
      } else assert.equal(r.method, "GET");
    }
  });
  const type = (value = id) => change(find("#vendor-id"), value);
  const query = async () => {
    type();
    await click("查詢供應商原案");
  };
  const detail = async title => until(() => find("#vendor-detail")?.textContent.includes(title));
  const alert = async message => until(() => find(".workbench [role=alert]") && text().includes(message));
  const switchTo = async key => {
    change(find(".identity select"), key);
    await until(() => find("#recovery-queue") && find(".identity select").value === key);
    await enter();
  };
  const unknown = async () => until(() => find('[data-state="unknown"]'));
  const writes = () => posts.map(p => [p.actor, p.etag, JSON.parse(p.body)]);
  return { ...app, id, type, query, detail, alert, switchTo, posts, replies, writes, transport, unknown };
}

test("shared App has no vendor route, input validated locally and a real 404 stays blocked", async t => {
  const ui = await scenario(t, "shared");
  ui.type("../invalid");
  await ui.click("查詢供應商原案");
  await ui.alert("完整的案號");
  assert.equal(ui.find("#vendor-id").getAttribute("aria-describedby"), "vendor-error");
  assert.equal(ui.requests.length, 0);
  ui.type(ui.id.toUpperCase());
  await ui.click("查詢供應商原案");
  await ui.alert("路由尚未掛載");
  assert.equal(ui.replies[0].status, 404);
  assert.deepEqual(ui.requests.map(r => r.url), [prefix + ui.id]);
  assert.equal(ui.find("#vendor-detail"), null);
});

test("legacy view missing allowed_actions stays read-only even when eligible=true at 1440", async t => {
  const ui = await scenario(t, "approved");
  ui.transport.after = (request, response) => {
    if (request.url === prefix + ui.id) delete response.data.allowed_actions;
    return response;
  };
  await ui.query();
  await ui.detail("已核定");
  const { scope, target } = ui.replies[0].data;
  assert.deepEqual(ui.replies[0].data.allowed_actions, ["begin_exit"]);
  ui.transport.after = undefined;
  assert.equal(ui.find(".work-detail > .work-context").textContent.includes(scope.contract_version_id), true);
  assert.match(ui.find(".work-item").textContent, /fixture_analysis.*1250\.00.*demo_metrics.*demo_read/);
  assert.equal(ui.window.getComputedStyle(ui.find(".work-drawer")).display, "none");
  await ui.click("查核本版取用資格");
  await until(() => ui.text().includes("本次查核符合取用資格"));
  assert.equal(ui.requests[1].url, prefix + ui.id + "/eligible?revision=" + target.revision + "&digest=" + target.digest);
  assert.deepEqual(ui.replies[1].data, { eligible: true });
  assert.match(ui.text(), /伺服器未提供逐案操作權限/);
  assert.equal(ui.find(".work-actions button"), null);
  assert.equal(ui.posts.length, 0);
});

test("revoking approval for this case removes the command despite unchanged role and read access", async t => {
  const ui = await scenario(t, "review");
  await ui.switchTo("checker");
  await ui.query();
  await ui.detail("待異人核定");
  assert.deepEqual(ui.replies[0].data.allowed_actions, ["approve"]);
  assert.ok(ui.button("核定本版方案"));
  await fixture({ revoke: "approve", who: "checker" });
  await ui.query();
  await until(() => ui.text().includes("目前沒有符合條件的操作"));
  assert.deepEqual(ui.replies[1].data, { ...ui.replies[0].data, allowed_actions: [] });
  assert.ok(!ui.button("核定本版方案"));
  assert.equal(ui.posts.length, 0);
});

test("missing terms block approval, resubmission uses current digest, independent approval binds exact target", async t => {
  const ui = await scenario(t, "incomplete");
  await ui.query();
  await ui.detail("尚未送審 · v0");
  const { scope_digest, scope } = ui.replies[0].data;
  const confirm = ui.window.confirm;
  ui.window.confirm = () => false;
  await ui.click("送審供應商方案");
  assert.equal(ui.posts.length, 0);
  ui.window.confirm = confirm;
  const send = ui.button("送審供應商方案");
  send.click();
  send.click();
  await ui.detail("條款待補正 · v1");
  assert.ok(ui.prompts[0].includes(scope.contract_version_id) && ui.prompts[0].includes(scope.cost));
  assert.match(ui.text(), /缺少條款 · 服務水準、事故通報/);
  assert.equal(ui.find(".work-actions button"), null);
  await fixture({ terms: true });
  await ui.query();
  await ui.detail("須重新送審");
  await ui.click("送審供應商方案");
  await ui.detail("待異人核定 · v2");
  assert.equal(ui.button("核定本版方案"), undefined);
  const { target } = ui.replies.at(-1).data;
  assert.equal(target.revision, 2);
  await ui.switchTo("checker");
  await ui.query();
  await ui.click("核定本版方案");
  await ui.detail("已核定 · v3");
  assert.deepEqual(ui.writes(), [
    ["owner", '"0"', { action: "submit", scope_digest }],
    ["owner", '"1"', { action: "submit", scope_digest }],
    ["checker", '"2"', { action: "approve", ...target }],
  ]);
  assert.equal(new Set(ui.posts.map(r => r.key)).size, 3);
  assert.equal((await fixture()).events, 3);
});

test("exact approved target becomes ineligible after source drift and re-read drops the stale approval", async t => {
  const ui = await scenario(t, "approved");
  await ui.query();
  await ui.detail("已核定");
  assert.equal(ui.button("啟動退出查證"), undefined);
  await ui.click("查核本版取用資格");
  await until(() => ui.button("啟動退出查證"));
  await fixture({ drift: true });
  await ui.click("查核本版取用資格");
  await until(() => ui.text().includes("已不符合取用資格"));
  assert.equal(ui.button("啟動退出查證"), undefined);
  await ui.query();
  await ui.detail("須重新送審");
  assert.match(ui.text(), /2500\.00.*demo_export/);
  assert.equal(ui.button("查核本版取用資格"), undefined);
  assert.ok(ui.button("送審供應商方案"));
  assert.equal(ui.posts.length, 0);
});

test("exit uses only existing operations, payment stopped and absent revocation evidence cannot close", async t => {
  const ui = await scenario(t, "approved");
  await ui.query();
  await ui.click("查核本版取用資格");
  await ui.click("啟動退出查證");
  await ui.detail("退出查證中 · v3");
  const [data, access] = ui.replies.at(-1).data.obligations;
  assert.match(ui.text(), /待返還或刪除 1 項 · 待撤權 1 項/);
  await ui.click("查證未完成項目");
  await ui.detail("退出查證中 · v4");
  assert.match(ui.text(), /缺撤權證明 · 結果未知/);
  await fixture({ observe: { data: "returned", access: "payment_stopped" } });
  await ui.click("查證未完成項目");
  await ui.detail("退出查證中 · v5");
  assert.match(ui.text(), /待返還或刪除 0 項 · 待撤權 1 項.*已返還.*缺撤權證明 · 僅已停付/);
  assert.doesNotMatch(ui.text(), /退出完成/);
  await fixture({ observe: { access: "missing" } });
  await ui.click("查證未完成項目");
  await ui.alert("證明不符");
  assert.equal(ui.replies.at(-1).status, 409);
  assert.doesNotMatch(ui.text(), /退出完成/);
  await fixture({ observe: { access: "revoked" } });
  await ui.click("重新載入");
  await ui.detail("退出查證中 · v5");
  await ui.click("查證未完成項目");
  await ui.detail("退出完成 · v6");
  const { obligations } = ui.replies.at(-1).data;
  for (const op of obligations) assert.ok(op.evidence_id && ui.text().includes(op.evidence_id));
  assert.equal(ui.find(".work-actions button"), null);
  const snapshot = await fixture();
  assert.equal(snapshot.events, 6);
  assert.deepEqual(snapshot.lookups, [data, access, data, access, access, access].map(op => op.operation_id));
  assert.deepEqual(ui.writes(), [
    ["owner", '"2"', { action: "begin_exit" }],
    ...[3, 4, 5, 5].map(v => ["owner", '"' + v + '"', { action: "check_exit" }]),
  ]);
});

test("first 503 offers a GET-only retry, invalid ETag never enables commands", async t => {
  const ui = await scenario(t);
  let n = 0;
  ui.transport.after = (_, r) => {
    n++;
    if (n === 1) return { ...r, status: 503, data: { detail: "private diagnostic" } };
    if (n === 2) r.headers.etag = 'W/"0"';
    return r;
  };
  await ui.query();
  await ui.alert("服務暫時無法使用");
  assert.doesNotMatch(ui.text(), /private diagnostic|尚未送審/);
  assert.ok(ui.text().includes(ui.replies[0].headers["x-correlation-id"]));
  await ui.click("重新載入");
  await ui.alert("無法核對案件");
  assert.equal(ui.button("送審供應商方案"), undefined);
  await ui.click("重新載入");
  await ui.detail("尚未送審 · v0");
  assert.ok(ui.button("送審供應商方案"));
  assert.deepEqual(ui.requests.map(r => r.method), ["GET", "GET", "GET"]);
});

test("401 on reload, 403 on new actor and cross-tenant 404 hide the entire case and proof", async t => {
  const ui = await scenario(t, "exited");
  await ui.query();
  await ui.detail("退出完成");
  const proof = ui.replies[0].data.obligations[0].evidence_id;
  await fixture({ expire: true });
  await ui.query();
  await ui.alert("登入已失效");
  assert.equal(ui.replies.at(-1).status, 401);
  assert.equal(ui.find("#vendor-id").value, "");
  assert.ok(!ui.text().includes(proof) && !ui.text().includes(ui.id));
  await ui.switchTo("other");
  await ui.query();
  await ui.alert("無權");
  assert.equal(ui.replies.at(-1).status, 403);
  assert.equal(ui.find("#vendor-detail"), null);
  await ui.switchTo("foreign");
  await ui.query();
  await ui.alert("查無原案");
  assert.equal(ui.replies.at(-1).status, 404);
  assert.equal(ui.replies.at(-1).data.code, "VENDOR_NOT_FOUND");
  assert.ok(!ui.text().includes(proof) && !ui.text().includes(ui.id));
  assert.equal(ui.find("#vendor-detail"), null);
  assert.equal(ui.posts.length, 0);
});

test("eligible is separately authorized and its revocation clears previous eligibility and scope", async t => {
  const ui = await scenario(t, "approved");
  await ui.query();
  await ui.click("查核本版取用資格");
  await until(() => ui.button("啟動退出查證"));
  await fixture({ revoke: "eligible" });
  await ui.click("查核本版取用資格");
  await ui.alert("無權");
  assert.equal(ui.replies.at(-1).status, 403);
  assert.doesNotMatch(ui.text(), /fixture_analysis|本次查核符合|啟動退出查證/);
  assert.equal(ui.posts.length, 0);
});

test("403 during check hides evidence even with an earlier explicit grant", async t => {
  const ui = await scenario(t, "exiting");
  await ui.query();
  await ui.detail("退出查證中");
  await fixture({ revoke: "check_exit" });
  await ui.click("查證未完成項目");
  await ui.alert("無權");
  assert.equal(ui.replies.at(-1).status, 403);
  assert.doesNotMatch(ui.text(), /demo_read|demo_metrics|退出查證中|查證未完成項目/);
  assert.equal(ui.find("#vendor-id").value, "");
  assert.deepEqual(await fixture(), { version: 3, events: 3, audits: 4, lookups: [], receipts: 3, external: [] });
});

test("maker cannot approve, including when the authenticated principal changes after a checker read", async t => {
  const ui = await scenario(t, "review");
  await fixture({ grant: "approve" });
  await ui.query();
  await ui.detail("待異人核定");
  assert.deepEqual(ui.replies[0].data.allowed_actions, []);
  assert.ok(!ui.button("核定本版方案"));
  assert.equal(ui.posts.length, 0);
  await ui.switchTo("checker");
  await ui.query();
  await ui.detail("待異人核定");
  assert.deepEqual(ui.replies[1].data.allowed_actions, ["approve"]);
  // The synthetic authenticator now resolves the next request to the maker.
  await fixture({ checker_is_maker: true });
  await ui.click("核定本版方案");
  await ui.alert("須由不同人員");
  assert.equal(ui.replies.at(-1).status, 403);
  assert.equal(ui.replies.at(-1).data.code, "VENDOR_INDEPENDENT_APPROVAL_REQUIRED");
  assert.deepEqual(ui.writes(), [["checker", '"1"', { action: "approve", ...ui.replies[0].data.target }]]);
  assert.equal(ui.find("#vendor-detail"), null);
  assert.deepEqual(await fixture(), { version: 1, events: 1, audits: 2, lookups: [], receipts: 1, external: [] });
});

test("412 on changed source at unchanged v0 compares digests, reload failure never retries POST", async t => {
  const ui = await scenario(t);
  await ui.query();
  await ui.detail("尚未送審");
  const first = ui.replies[0].data.scope_digest;
  await fixture({ drift: true });
  ui.transport.after = (r, response) => r.method === "GET" ? { ...response, status: 503 } : response;
  await ui.click("送審供應商方案");
  await ui.alert("服務暫時無法使用");
  assert.equal(ui.replies[1].status, 412);
  assert.equal(ui.posts.length, 1);
  ui.transport.after = undefined;
  await ui.click("重新載入");
  await ui.click("比較差異");
  await until(() => ui.button("確認目前版本"));
  const latest = ui.replies.at(-1).data.scope_digest;
  const diff = ui.find("[data-state=changed]").textContent;
  assert.ok(first !== latest && diff.includes(first) && diff.includes(latest));
  assert.equal(ui.button("送審供應商方案"), undefined);
  await ui.click("確認目前版本");
  await until(() => ui.button("送審供應商方案"));
  assert.equal(ui.posts.length, 1);
  await ui.click("送審供應商方案");
  await ui.detail("待異人核定 · v1");
  assert.notEqual(ui.posts[0].key, ui.posts[1].key);
  assert.deepEqual(ui.writes(), [first, latest].map(scope_digest => ["owner", '"0"', { action: "submit", scope_digest }]));
});

test("lost exit receipt survives navigation, exact replay cannot repeat a lookup or confirm from GET alone", async t => {
  const ui = await scenario(t, "exiting");
  await fixture({ observe: { data: "deleted", access: "revoked" } });
  await ui.query();
  await ui.detail("退出查證中");
  ui.transport.after = (request, r) => {
    if (request.method === "POST") throw new Error("response lost after commit");
    return r;
  };
  await ui.click("查證未完成項目");
  await ui.unknown();
  const key = ui.posts[0].key;
  assert.ok(ui.text().includes(key));
  const committed = await fixture();
  assert.equal(committed.lookups.length, 2);
  assert.equal(committed.receipts, 4);
  assert.equal(ui.button("以原鍵核對操作回執"), undefined);
  await ui.click("返回恢復清單");
  await ui.enter();
  await ui.click("帶入待核對案號 1");
  await ui.click("查詢原筆");
  await ui.detail("退出結果待核對");
  assert.doesNotMatch(ui.text(), /退出完成/);
  assert.equal(ui.button("查證未完成項目"), undefined);
  assert.equal(ui.posts.length, 1);
  assert.ok(!JSON.stringify(ui.window.localStorage).includes(key));
  assert.ok(!JSON.stringify(ui.window.sessionStorage).includes(key));
  for (const corrupt of [
    r => { r.headers["idempotency-replayed"] = "false"; },
    r => { r.data.engagement_id = crypto.randomUUID(); },
    r => { r.data.action = "begin_exit"; },
    r => { r.data.status = "approved"; },
    r => { r.data.status = "exiting"; }, // legal for the action, contradicts the same-version GET
  ]) {
    ui.transport.after = (request, r) => { if (request.method === "POST") corrupt(r); return r; };
    await ui.click("以原鍵核對操作回執");
    await ui.alert("無法核對");
    await ui.unknown();
    await ui.click("查詢原筆");
    await ui.detail("退出結果待核對");
    assert.ok(ui.text().includes(key));
  }
  ui.transport.after = undefined;
  await ui.click("以原鍵核對操作回執");
  await ui.detail("退出完成");
  assert.equal(ui.posts.length, 7);
  for (const r of ui.posts.slice(1)) assert.deepEqual(r, ui.posts[0]);
  assert.deepEqual(await fixture(), committed);
  assert.equal(ui.find("[data-state=unknown]"), null);
});

test("unchanged read cannot unlock an unknown request, replay rechecks revoked grant", async t => {
  const ui = await scenario(t, "exiting");
  await ui.query();
  await ui.detail("退出查證中");
  const original = ui.replies[0];
  ui.transport.after = (request, r) => request.method === "POST" ? { ...r, status: 503, data: {} } : original;
  await ui.click("查證未完成項目");
  await ui.unknown();
  await ui.click("查詢原筆");
  await ui.detail("退出查證中 · v3");
  assert.equal(ui.button("以原鍵核對操作回執"), undefined);
  assert.equal(ui.button("查證未完成項目"), undefined);
  ui.transport.after = undefined;
  await ui.click("查詢原筆");
  await ui.detail("退出查證中 · v4");
  const snapshot = await fixture({ revoke: "check_exit" });
  await ui.click("以原鍵核對操作回執");
  await ui.alert("無權");
  assert.equal(ui.replies.at(-1).status, 403);
  assert.equal(ui.find("#vendor-detail"), null);
  assert.ok(!ui.text().includes(ui.posts[0].key));
  assert.deepEqual(ui.posts[0], ui.posts[1]);
  assert.deepEqual((await fixture()).lookups, snapshot.lookups);
});

test("confirmed receipt with failed subsequent read only retries GET", async t => {
  const ui = await scenario(t);
  await ui.query();
  await ui.detail("尚未送審");
  ui.transport.after = (request, r) => request.method === "GET" ? { ...r, status: 503 } : r;
  await ui.click("送審供應商方案");
  await ui.alert("服務暫時無法使用");
  assert.match(ui.text(), /已收到回執/);
  assert.equal(ui.find("[data-state=unknown]"), null);
  ui.transport.after = undefined;
  await ui.click("重新載入");
  await ui.detail("待異人核定 · v1");
  assert.deepEqual(ui.requests.map(r => r.method), ["GET", "POST", "GET", "GET"]);
});

test("tampered terminal views never display completion without verified data and revocation per revision", async t => {
  const ui = await scenario(t, "exited");
  for (const corrupt of [
    v => { v.obligations.pop(); },
    v => { v.obligations[1].evidence_id = null; },
    v => { v.obligations[1].observations[0].outcome = "payment_stopped"; },
    v => { v.obligations[0].observations[0].outcome = "unknown"; },
    v => { v.obligations[1].observations = []; },
    v => { v.obligations[1].revision++; },
    v => { v.obligations[1].digest = "a".repeat(64); },
    v => { v.obligations[1].evidence_id = v.obligations[1].observations[0].evidence_id = v.obligations[0].evidence_id; },
    v => { v.remaining.push(v.obligations[1]); },
  ]) {
    ui.transport.after = (_, r) => { corrupt(r.data); return r; };
    const count = ui.requests.length;
    await ui.query();
    await until(() => ui.requests.length === count + 1 && !ui.find("#vendor-id").disabled);
    await ui.alert("退出證明不完整");
    assert.doesNotMatch(ui.text(), /退出完成/);
  }
  ui.transport.after = undefined;
  await ui.query();
  await ui.detail("退出完成");
  assert.equal(ui.posts.length, 0);
});

for (const late of ["GET", "eligible", "POST"]) {
  test("late " + late + " cannot enter another identity's workspace", async t => {
    const ui = await scenario(t, late === "eligible" ? "approved" : "new");
    const hold = Promise.withResolvers(), started = Promise.withResolvers();
    ui.transport.after = async (request, r) => {
      if (late === "GET" || (late === "POST" ? request.method === "POST" : request.url.includes("/eligible?"))) {
        started.resolve();
        await hold.promise;
      }
      return r;
    };
    await ui.query();
    if (late === "eligible") await ui.click("查核本版取用資格");
    if (late === "POST") await ui.click("送審供應商方案");
    await started.promise;
    await ui.switchTo("other");
    hold.resolve();
    await delay(50);
    assert.equal(ui.find("#vendor-id").value, "");
    assert.doesNotMatch(ui.text(), /fixture_analysis|已核定|取用資格|待核對案號|原命令|操作回執/);
    assert.equal(ui.find("#vendor-detail"), null);
    assert.equal(ui.posts.length, late === "POST" ? 1 : 0);
    assert.ok(ui.requests.every(r => r.actor === "owner"));
  });
}

test("missing event contract rolls back the command and never enters receipt recovery", async t => {
  const ui = await scenario(t, "missing-event");
  await ui.query();
  await ui.click("送審供應商方案");
  await ui.alert("事件契約尚未登錄");
  assert.equal(ui.replies.at(-1).status, 500);
  assert.equal(ui.find("[data-state=unknown]"), null);
  assert.deepEqual(await fixture(), { version: 0, events: 0, audits: 0, lookups: [], receipts: 0, external: [] });
});

test("412 plus a stale identical GET cannot clear the conflict or re-enable submission", async t => {
  const ui = await scenario(t);
  await ui.query();
  await ui.detail("尚未送審");
  const stale = ui.replies[0];
  await fixture({ drift: true });
  ui.transport.after = (r, response) => r.method === "GET" ? stale : response;
  await ui.click("送審供應商方案");
  await ui.click("比較差異");
  await until(() => ui.text().includes("原操作 · 送審"));
  assert.equal(!!ui.button("確認目前版本"), false);
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.button("送審供應商方案"), undefined);
});

test("renewal exit verifies both historical revisions and only checks the remaining access items", async t => {
  const ui = await scenario(t, "approved");
  await fixture({ drift: true });
  await ui.query();
  await ui.click("送審供應商方案");
  await ui.detail("待異人核定");
  await ui.switchTo("checker");
  await ui.query();
  await ui.click("核定本版方案");
  await ui.detail("已核定 · v4");
  await ui.switchTo("owner");
  await ui.query();
  await ui.click("查核本版取用資格");
  await ui.click("啟動退出查證");
  await ui.detail("退出查證中 · v5");
  assert.match(ui.text(), /待返還或刪除 2 項 · 待撤權 2 項/);
  await fixture({ observe: { data: "deleted", access: "failed" } });
  await ui.click("查證未完成項目");
  await ui.detail("退出查證中 · v6");
  assert.match(ui.text(), /提案 v1 · 存取 · demo_read.*查證失敗.*提案 v2 · 存取 · demo_export.*查證失敗/);
  await fixture({ observe: { access: "revoked" } });
  await ui.click("查證未完成項目");
  await ui.detail("退出完成 · v7");
  const { obligations } = ui.replies.at(-1).data;
  assert.equal(new Set(obligations.map(o => o.evidence_id)).size, 4);
  const access = obligations.filter(o => o.kind === "access");
  assert.deepEqual((await fixture()).lookups, [...obligations, ...access].map(o => o.operation_id));
});

test("uncommitted exit check replay gets 412 after another actor advances the case and requires comparison", async t => {
  const ui = await scenario(t, "exiting");
  await ui.query();
  await ui.detail("退出查證中 · v3");
  const initial = await fixture();
  ui.transport.before = request => {
    if (request.method === "POST") throw new Error("connection lost before delivery");
  };
  await ui.click("查證未完成項目");
  await ui.unknown();
  ui.transport.before = undefined;
  assert.deepEqual(await fixture(), initial);
  assert.equal(ui.button("以原鍵核對操作回執"), undefined);

  const advanced = await fixture({ other_check: true });
  assert.equal(advanced.version, 4);
  await ui.click("查詢原筆");
  await ui.detail("退出查證中 · v4");
  assert.ok(ui.find("[data-state=unknown]"));
  assert.equal(ui.button("查證未完成項目"), undefined);
  await ui.click("以原鍵核對操作回執");
  await until(() => ui.find("[data-state=changed], [data-state=failed]"));
  const conflict = ui.replies[2];
  assert.equal(conflict.status, 412);
  assert.equal(conflict.data.code, "STALE_AGGREGATE_VERSION");
  assert.deepEqual(ui.posts, [ui.posts[0], ui.posts[0]]);
  assert.equal(ui.posts[0].etag, '"3"');
  assert.deepEqual([...ui.document.querySelectorAll(".workbench [data-state]")].map(el => el.dataset.state), ["changed"]);
  assert.match(ui.find("[data-state=changed]").textContent, /您看的版本 v3.*目前版本 v4/);
  assert.equal(ui.button("以原鍵核對操作回執"), undefined);
  assert.equal(ui.button("確認目前版本"), undefined);
  await ui.click("比較差異");
  await until(() => ui.button("確認目前版本"));
  assert.match(ui.find("[data-state=changed]").textContent, /原操作 · 查證未完成項目.*目前 · 退出查證中/);
  assert.equal(ui.button("查證未完成項目"), undefined);
  await ui.click("確認目前版本");
  await until(() => ui.button("查證未完成項目"));
  assert.equal(ui.find("[data-state=changed]"), null);
  assert.deepEqual(ui.requests.map(r => r.method), ["GET", "POST", "GET", "POST", "GET"]);
  assert.deepEqual(await fixture(), advanced);
});
