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
const identities = ["owner", "checker", "other"].map(key => ({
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
// The optional projection is a test double for the missing server capabilities,
// derived from the fixture's per-person grants, never from admin role names.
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
    proposed = catalog.__wrapped__(Path(tmp))
    for line in sys.stdin:
        args = json.loads(line)
        if "start" in args:
            mode = args["start"]
            case = Case(EventCatalog.load(config.event_registry_path) if mode == "official" else proposed)
            h = Http(case)
            client = TestClient(create_app(PlatformRuntime.bootstrap(config, discover_modules=False))) if mode == "shared" else h.client
            p = case.provider
            h.auth._principals["other"] = replace(case.owner, actor_id=uuid4())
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
            data = response.json()
            if args["project"] and response.status_code == 200 and r["url"] == h.path:
                actor = h.auth._principals[r["actor"]]
                data["allowed_actions"] = [a for a in ("submit","approve","begin_exit","check_exit")
                                           if p.allowed(actor, case.uid, a)]
            result = {"status": response.status_code, "headers": dict(response.headers), "data": data}
        else:
            if args.get("drift"):
                p.source = replace(p.source, version=p.source.version+1, cost="2500.00", access_scope=("demo_export",))
                p.evaluate()
            if args.get("terms"):
                p.evaluate()
            if args.get("grant"):
                case.grant(case.owner, args["grant"])
            if args.get("revoke"):
                p.grants.discard((case.owner, case.uid, args["revoke"]))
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

async function scenario(t, start = "new", project = true) {
  const id = await fixture({ start });
  const transport = { project, after: (_request, response) => response };
  const replies = [], posts = [];
  const app = await mount(t, async request => {
    if (request.method === "POST") posts.push(request);
    const response = await fixture({ request, project: transport.project });
    replies.push(structuredClone(response));
    const result = await transport.after(request, response);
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
  const ui = await scenario(t, "shared", false);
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

test("unmodified DEV-11 and eligible=true grant no commands, real scope and context visible at 1440", async t => {
  const ui = await scenario(t, "approved", false);
  await ui.query();
  await ui.detail("已核定");
  const { scope, target } = ui.replies[0].data;
  assert.equal(ui.find(".work-detail > .work-context").textContent.includes(scope.contract_version_id), true);
  assert.match(ui.find(".work-item").textContent, /fixture_analysis.*1250\.00.*demo_metrics.*demo_read/);
  assert.equal(ui.window.getComputedStyle(ui.find(".work-drawer")).display, "none");
  await ui.click("查核本版取用資格");
  await until(() => ui.text().includes("本次查核符合取用資格"));
  assert.equal(ui.requests[1].url, prefix + ui.id + "/eligible?revision=" + target.revision + "&digest=" + target.digest);
  assert.match(ui.text(), /伺服器未提供逐案操作權限/);
  assert.equal(ui.find(".work-actions button"), null);
  assert.equal(ui.posts.length, 0);
});

test("no approval from read access, role, or missing/empty grants", async t => {
  const ui = await scenario(t, "review", false);
  await ui.switchTo("checker");
  await ui.query();
  await ui.detail("待異人核定");
  assert.equal(ui.button("核定本版方案"), undefined);
  ui.transport.project = true;
  ui.transport.after = (_, r) => { r.data.allowed_actions = []; return r; };
  await ui.query();
  await until(() => ui.text().includes("目前沒有符合條件的操作"));
  assert.equal(ui.button("核定本版方案"), undefined);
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
