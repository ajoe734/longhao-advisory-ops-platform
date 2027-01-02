import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { webcrypto } from "node:crypto";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../../", import.meta.url));
const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const app = bundle.output.find(item => item.type === "chunk").code;

// The App talks to DEV-13's router, controller and service. Identities, snapshots,
// service links and the in-memory repository are synthetic.
const driver = String.raw`
import sys, json
from datetime import datetime, timedelta, timezone
sys.path[:0] = [".", "apps/api/src", "tests/modules/catalog"]
from fastapi import FastAPI
from fastapi.testclient import TestClient
from dataclasses import replace
import test_ux5_resume_command as cases
from modules.catalog import CatalogRepository, PortfolioCatalogService
from modules.catalog.http import create_fastapi_router
from modules.pantheon_intake.domain import DependencyUnavailableError

class Now:
    now = property(lambda self: datetime.now(timezone.utc))
    def __call__(self):
        return self.now

port = cases.SyntheticLinks(Now())
service = PortfolioCatalogService(CatalogRepository(), clock=port.clock, service_links=port)
ready = cases._confirm_risk(service, cases._paused_approved(service, model="model-a")).data
cases._confirm_risk(service, cases._paused_approved(service, model="model-b"))
cases._confirm_risk(service, cases._review(service, cases._ingest(service, model="model-c"), "product_operator", "pause"))
cases._paused_approved(service, model="model-d")
cases._ingest(service, model="model-e")
actors = {
    "supervisor": cases.STAFF_COMPLIANCE, "reviewer": cases.STAFF_COMPLIANCE_REVIEWER,
    "product": cases.STAFF_PRODUCT, "unscoped": replace(cases.STAFF_COMPLIANCE, scopes=frozenset()),
}

def links_down(request):
    raise DependencyUnavailableError("provider-private outage")

controls = {
    "newer version": lambda: cases._confirm_risk(service, ready),
    "newer source": lambda: cases._ingest(service, 2, model="model-a"),
    "newer quarantine": lambda: cases._ingest(service, 2, model="model-a", verified=False),
    "changed links": lambda: setattr(port, "result", lambda request: port.snapshot(request, source_version=10)),
    "links down": lambda: setattr(port, "result", links_down),
    "links back": lambda: setattr(port, "result", port.snapshot),
    "count": lambda: None,
}
app = FastAPI()
app.include_router(create_fastapi_router(service, lambda request: actors[request.headers["authorization"]]), prefix="/api/v1")
client = TestClient(app, raise_server_exceptions=False)
print(json.dumps({name: actor.actor_id for name, actor in actors.items()}))
for line in sys.stdin:
    request = json.loads(line)
    if "control" in request:
        controls[request["control"]]()
        state = service.repository.snapshot()
        print(json.dumps({
            "reviews": sum(review.action == "resume" for row in state.records.values() for review in row.reviews),
            "events": sum(event.event_type == "portfolio.catalog_resumed" for event in state.outbox.values()),
        }))
        continue
    response = client.request(request["method"], request["url"], content=request.get("body"), headers=request["headers"])
    print(json.dumps({"status": response.status_code, "headers": dict(response.headers), "body": response.json()}))
`;

const list = "/api/v1/catalog/portfolios";
const [active, terminated, unsubscribed, application] = [101, 102, 103, 201]
  .map(n => "00000000-0000-0000-0000-" + n.toString(16).padStart(12, "0"));
const roles = { supervisor: "compliance_supervisor", reviewer: "compliance_reviewer", product: "product_operator", unscoped: "compliance_supervisor" };

async function until(check) {
  for (let i = 0; i < 400; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function backend(t) {
  const child = spawn("python3", ["-u", "-W", "ignore", "-c", driver], { cwd: root, stdio: ["pipe", "pipe", "inherit"] });
  t.after(() => child.stdin.end());
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let turn = Promise.resolve();
  async function read() {
    const line = await lines.next();
    assert.ok(!line.done, "catalog fixture stopped");
    return JSON.parse(line.value);
  }
  // One line in, one line out. Queue so that concurrent requests keep their own answer.
  const exchange = message => {
    const answer = turn.then(() => { child.stdin.write(JSON.stringify(message) + "\n"); return read(); });
    turn = answer.catch(() => {});
    return answer;
  };
  const actors = await read();
  const calls = [];
  const server = {
    calls,
    control: name => exchange({ control: name }),
    posts: () => calls.filter(call => call.method === "POST"),
    reads: suffix => calls.filter(call => call.method === "GET" && call.url.pathname.endsWith(suffix)),
    async fetch(path, init = {}) {
      if (path === "/health/ready") return Response.json({ modules: [{ module_id: "M05", status: "loaded" }] });
      if (path === "/internal/platform/dev-identities") return Response.json({ items: Object.keys(actors).map(key => ({
        key, actor_type: "human", actor_id: actors[key], roles: [roles[key]], group: "合成", label: key, authorization: key,
      })) });
      const call = { url: new URL(path, "https://example.invalid"), method: init.method ?? "GET", body: init.body,
        headers: Object.fromEntries(new Headers(init.headers)), cache: init.cache, signal: init.signal };
      calls.push(call);
      if (path === list) await server.listHeld;
      const early = await server.before?.(call);
      if (early) return early;
      const result = await exchange({ method: call.method, url: path, headers: call.headers, body: call.body });
      const response = Response.json(result.body, { status: result.status, headers: result.headers });
      return await server.after?.(call, response) ?? response;
    },
  };
  return server;
}

async function mount(t, as = "supervisor") {
  const server = await backend(t);
  const { window } = new JSDOM('<div id="root"></div>', {
    url: `https://example.invalid/admin/?as=${as}#/catalog`, runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  window.fetch = server.fetch;
  Object.defineProperty(window, "crypto", { value: webcrypto });
  window.eval(app);
  const { document } = window;
  const row = model => [...document.querySelectorAll(".catalog-workbench tbody tr")]
    .find(tr => tr.querySelector("small")?.textContent.includes(model));
  const panel = () => document.querySelector('[aria-labelledby="catalog-resume-title"]');
  const labelled = (scope, label) => [...scope?.querySelectorAll("button") ?? []].find(b => b.textContent === label);
  const button = label => labelled(panel(), label);
  const text = () => panel()?.textContent ?? "";
  const set = (name, value) => {
    const field = panel().querySelector(`[name="${name}"]`);
    assert.ok(field, name);
    const select = field.tagName === "SELECT";
    Object.getOwnPropertyDescriptor(window[select ? "HTMLSelectElement" : "HTMLInputElement"].prototype, "value").set.call(field, value);
    field.dispatchEvent(new window.Event(select ? "change" : "input", { bubbles: true }));
  };
  // A fast answer can end loading between two polls, or before React renders it at all.
  // Hold the list until loading is on screen, so the row that follows comes from the new read.
  const refreshed = async act => {
    const held = Promise.withResolvers();
    server.listHeld = held.promise;
    act();
    await until(() => !row("model-a"));
    server.listHeld = undefined;
    held.resolve();
    await until(() => row("model-a"));
  };
  const open = async (model = "model-a", label = "查看恢復條件") => {
    await until(() => labelled(row(model), label));
    labelled(row(model), label).click();
    await until(panel);
  };
  const ui = {
    window, document, server, row, panel, button, text, set, open,
    entry: (model, label) => labelled(row(model), label),
    screen: () => document.querySelector("#main").textContent,
    async click(label) {
      await until(() => button(label) && !button(label).disabled);
      button(label).click();
    },
    async fill(approved = true) {
      await until(() => panel()?.querySelector("form"));
      for (const [name, value] of Object.entries(fields)) set(name, value);
      if (!approved) return;
      set("existing_services", "resume_verified");
      await until(() => panel().querySelector(`[name="service:${active}"]`));
      set("service:" + active, "resume");
      set("service:" + terminated, "contract_terminated");
      set("service:" + unsubscribed, "member_unsubscribed");
    },
    async prepare(model = "model-a") {
      await open(model);
      await ui.fill(model !== "model-c");
      await ui.click("核對恢復內容");
      await until(() => button("確認恢復訂閱"));
    },
    async reload() {
      const before = server.reads("/portfolios").length;
      await refreshed(() => labelled(document.querySelector(".catalog-header"), "重新載入").click());
      assert.equal(server.reads("/portfolios").length, before + 1);
    },
    async identity(key) {
      const select = document.querySelector(".identity select");
      select.value = key;
      await refreshed(() => select.dispatchEvent(new window.Event("change", { bubbles: true })));
      assert.equal(server.calls.at(-1).headers.authorization, key);
    },
  };
  await until(() => row("model-a"));
  return ui;
}

const fields = {
  reason_code: "synthetic_resume_approved", evidence_ref: "synthetic://resume-decision",
  source_recovery_evidence_ref: "synthetic://source-recovery", source_freshness_valid_until: "2099-01-01T08:00",
  data_freshness: "synthetic://policy/freshness", display_rights: "synthetic://policy/display-rights",
};
const drop = () => { throw new TypeError("synthetic connection lost"); };
const problem = (status, code) => Response.json({ status, code, detail: "private detail", correlation_id: "trace-1", retryable: false }, { status });

function assertNotResumed(ui) {
  assert.doesNotMatch(ui.screen(), /已恢復|恢復完成|private detail|provider-private/);
}

async function assertWritten(ui, count) {
  assert.deepEqual(await ui.server.control("count"), { reviews: count, events: count });
}

test("a paused model lists its open conditions and cannot be resumed before research confirms the risk", async t => {
  const ui = await mount(t);
  await ui.open("model-d");
  await until(() => ui.text().includes("尚未滿足"));
  const [read] = ui.server.reads("/resume-readiness");
  const shown = (await listed(ui)).find(item => item.portfolio_ref === "model-d");
  assert.equal(read.url.pathname, `${list}/${shown.id}/resume-readiness`);
  assert.deepEqual(Object.fromEntries(read.url.searchParams), {
    expected_version: "5", expected_portfolio_ref: "model-d", expected_source_snapshot_sha256: shown.source_snapshot_sha256,
  });
  assert.equal(read.cache, "no-store");
  assert.equal(ui.panel().querySelectorAll("tbody tr").length, 10);
  for (const label of ["暫停解除", "研究複核", "複核早於暫停", "展示權利", "待核定", "研究主管"]) assert.ok(ui.text().includes(label), label);
  assert.ok(!ui.panel().querySelector("form") && !ui.button("確認恢復訂閱"));
  assert.equal(ui.server.posts().length, 0);
  assertNotResumed(ui);
});

async function listed(ui) {
  const response = await ui.server.fetch(list, { headers: { Authorization: "supervisor" } });
  ui.server.calls.pop();
  return (await response.json()).items;
}

test("resume sends the DEV-13 contract once and shows what was and was not restored", async t => {
  const ui = await mount(t);
  const before = (await listed(ui)).find(item => item.portfolio_ref === "model-a");
  await ui.prepare();
  assert.equal(ui.server.posts().length, 0);
  assert.match(ui.text(), /model-a[\s\S]*v6/);
  const confirm = ui.button("確認恢復訂閱");
  confirm.click();
  confirm.click();
  await until(() => ui.text().includes("恢復完成"));
  const posts = ui.server.posts();
  assert.equal(posts.length, 1);
  assert.equal(posts[0].url.pathname, `${list}/${before.id}/resumes`);
  assert.equal(posts[0].headers["if-match"], '"6"');
  assert.match(posts[0].headers["idempotency-key"], /^resume_portfolio_catalog:[a-f0-9-]{36}$/);
  const { service_impact_sha256, ...body } = JSON.parse(posts[0].body);
  assert.match(service_impact_sha256, /^[a-f0-9]{64}$/);
  assert.deepEqual(body, {
    expected_portfolio_ref: "model-a", expected_source_snapshot_sha256: before.source_snapshot_sha256,
    reason_code: fields.reason_code, evidence_ref: fields.evidence_ref,
    pause_review_id: before.reviews.find(r => r.action === "pause").id,
    research_review_id: before.reviews.findLast(r => r.action === "research_verified").id,
    source_recovery_evidence_ref: fields.source_recovery_evidence_ref,
    source_freshness_valid_until: "2099-01-01T00:00:00.000Z",
    policy_decision_refs: { data_freshness: fields.data_freshness, display_rights: fields.display_rights },
    resume_scope: { new_subscriptions: "resume", existing_services: "resume_verified", replay_stale_signals: false },
    resumed_service_refs: [active],
    excluded_service_refs: [
      { service_ref: terminated, reason: "contract_terminated" }, { service_ref: unsubscribed, reason: "member_unsubscribed" },
    ],
    note: null,
  });
  for (const id of [active, terminated, unsubscribed, application]) assert.ok(ui.text().includes(id), id);
  assert.match(ui.text(), /契約已終止[\s\S]*會員已退訂/);
  await assertWritten(ui, 1);
  // The list is still the one read before the command. Only a new read changes it.
  assert.match(ui.row("model-a").textContent, /已暫停/);
  await ui.click("重新載入型錄");
  await until(() => ui.row("model-a")?.textContent.includes("已核准上架"));
  assert.ok(!ui.panel() && !ui.row("model-a").textContent.includes("恢復"));
  assert.match(ui.row("model-b").textContent, /已暫停/);
  assert.equal(ui.server.posts().length, 1);
});

test("a model that was never approved returns to its earlier review state without opening any service", async t => {
  const ui = await mount(t);
  await ui.prepare("model-c");
  await ui.click("確認恢復訂閱");
  await until(() => ui.text().includes("恢復完成"));
  assert.deepEqual(JSON.parse(ui.server.posts()[0].body).resume_scope,
    { new_subscriptions: "keep_paused", existing_services: "keep_paused", replay_stale_signals: false });
  assert.match(ui.text(), /待產品核對/);
  await ui.click("重新載入型錄");
  await until(() => ui.row("model-c")?.textContent.includes("待產品核對"));
});

test("missing evidence or an undecided service is named, focused and never sent", async t => {
  const ui = await mount(t);
  await ui.open();
  await until(() => ui.panel().querySelector("form"));
  await ui.click("核對恢復內容");
  await until(() => ui.text().includes("個欄位需要修正"));
  assert.equal(ui.panel().querySelectorAll('[aria-invalid="true"]').length, Object.keys(fields).length + 1);
  ui.panel().querySelector('[data-state="invalid"] button').click();
  assert.equal(ui.document.activeElement.name, "existing_services");
  await ui.fill();
  ui.set("service:" + terminated, "");
  ui.set("source_freshness_valid_until", "2020-01-01T08:00");
  await ui.click("核對恢復內容");
  await until(() => ui.text().includes("有 2 個欄位需要修正"));
  assert.ok(!ui.button("確認恢復訂閱"));
  assert.equal(ui.server.posts().length, 0);
});

for (const [change, reason] of [
  ["newer version", /版本已更新[\s\S]*v6[\s\S]*v7/],
  ["newer source", /已有較新的來源/],
  ["newer quarantine", /最新來源遭隔離/],
  ["changed links", /版本仍是 v6[\s\S]*來源[\s\S]*服務關聯/],
  ["links down", /服務關聯[\s\S]*無法取得/],
]) {
  test(`${change} after the check refuses the command with a readable reason`, async t => {
    const ui = await mount(t);
    await ui.prepare();
    await ui.server.control(change);
    await ui.click("確認恢復訂閱");
    await until(() => ui.text().includes("未完成恢復"));
    assert.match(ui.panel().querySelector('[role="alert"]').textContent, reason);
    assert.ok(!ui.button("以原鍵重送") && !ui.button("確認恢復訂閱"));
    assertNotResumed(ui);
    await assertWritten(ui, 0);
    // The next reading is also refused or shows the same blocker.
    await ui.click("重新查詢恢復條件");
    await until(() => ui.server.reads("/resume-readiness").length === 2 && !ui.text().includes("查詢恢復條件中"));
    if (change !== "changed links") assert.ok(!ui.panel().querySelector("form"));
    assertNotResumed(ui);
    assert.equal(ui.server.posts().length, 1);
  });
}

test("a refused command keeps the entered evidence, and a corrected one gets its own key", async t => {
  const ui = await mount(t);
  await ui.prepare();
  await ui.server.control("links down");
  await ui.click("確認恢復訂閱");
  await until(() => ui.text().includes("未完成恢復"));
  await ui.server.control("links back");
  await ui.click("重新查詢恢復條件");
  await until(() => ui.panel().querySelector("form"));
  for (const [name, value] of Object.entries(fields)) assert.equal(ui.panel().querySelector(`[name="${name}"]`).value, value);
  assert.equal(ui.panel().querySelector('[name="existing_services"]').value, "");
  ui.set("existing_services", "resume_verified");
  await until(() => ui.panel().querySelector(`[name="service:${active}"]`));
  for (const id of [active, terminated, unsubscribed]) assert.equal(ui.panel().querySelector(`[name="service:${id}"]`).value, "");
  ui.set("service:" + active, "resume");
  ui.set("service:" + terminated, "contract_terminated");
  ui.set("service:" + unsubscribed, "member_unsubscribed");
  await ui.click("核對恢復內容");
  await ui.click("確認恢復訂閱");
  await until(() => ui.text().includes("恢復完成"));
  const [first, second] = ui.server.posts();
  assert.notEqual(first.headers["idempotency-key"], second.headers["idempotency-key"]);
  await assertWritten(ui, 1);
});

test("missing permission is named for the check and for the command", async t => {
  const ui = await mount(t, "unscoped");
  await ui.open();
  await until(() => ui.text().includes("權限不足"));
  assert.ok(!ui.panel().querySelector("form"));
  await ui.identity("product");
  await ui.prepare();
  await ui.click("確認恢復訂閱");
  await until(() => ui.text().includes("未完成恢復"));
  assert.match(ui.text(), /權限不足[\s\S]*法遵/);
  assertNotResumed(ui);
  await assertWritten(ui, 0);
});

for (const landed of [true, false]) {
  test(`a lost response ${landed ? "after" : "before"} the write is resolved with the original request and key`, async t => {
    const ui = await mount(t);
    await ui.prepare();
    ui.server[landed ? "after" : "before"] = call => call.method === "POST" ? drop() : undefined;
    await ui.click("確認恢復訂閱");
    await until(() => ui.text().includes("結果未知"));
    ui.server.after = ui.server.before = undefined;
    const [first] = ui.server.posts();
    assert.ok(ui.text().includes(first.headers["idempotency-key"]));
    assert.ok(!ui.panel().querySelector("form") && !ui.button("重新查詢恢復條件"));
    assertNotResumed(ui);

    await ui.click("查詢原筆");
    await until(() => ui.text().includes(landed ? "目前為 v7" : "目前仍是 v6"));
    assert.equal(ui.server.posts().length, 1);
    assertNotResumed(ui);

    // Neither a list read, closing the panel nor leaving the page may drop the original request.
    await ui.reload();
    ui.window.location.hash = "#/work";
    await until(() => !ui.row("model-a"));
    ui.window.location.hash = "#/catalog";
    await until(() => ui.entry("model-a", "查證恢復結果"));
    assert.ok(!ui.entry("model-a", "查看恢復條件"));
    await ui.open("model-a", "查證恢復結果");
    const resend = ui.button("以原鍵重送");
    resend.click();
    resend.click();
    await until(() => ui.text().includes("恢復完成"));
    const [, second] = ui.server.posts();
    assert.equal(ui.server.posts().length, 2);
    for (const name of ["idempotency-key", "if-match"]) assert.equal(second.headers[name], first.headers[name]);
    assert.equal(second.body, first.body);
    assert.equal(ui.text().includes("取回原收據"), landed);
    await assertWritten(ui, 1);
  });
}

for (const [name, reply] of [
  ["a gateway page", () => new Response("<html>502</html>", { status: 502 })],
  ["an unavailable service", () => problem(503, "dependency_unavailable")],
  ["an empty success", () => Response.json({})],
  ["another model's receipt", async (_, response) => Response.json({ ...await response.json(), portfolio_ref: "model-b" })],
  ["a receipt still paused", async (_, response) => Response.json({ ...await response.json(), listing_state: "paused" })],
  ["a receipt for another scope", async (_, response) => {
    const body = await response.json();
    return Response.json({ ...body, resume_summary: { ...body.resume_summary, resumed_service_refs: [] } });
  }],
]) {
  test(`${name} leaves the result unknown and keeps the original key`, async t => {
    const ui = await mount(t);
    await ui.prepare();
    ui.server.after = (call, response) => call.method === "POST" ? reply(call, response) : undefined;
    await ui.click("確認恢復訂閱");
    await until(() => ui.text().includes("結果未知"));
    assertNotResumed(ui);
    ui.server.after = undefined;
    await ui.click("以原鍵重送");
    await until(() => ui.text().includes("恢復完成"));
    const keys = ui.server.posts().map(call => call.headers["idempotency-key"]);
    assert.equal(keys.length, 2);
    assert.equal(keys[0], keys[1]);
    await assertWritten(ui, 1);
  });
}

test("a permission error on the resend cannot settle an unknown result", async t => {
  const ui = await mount(t);
  await ui.prepare();
  ui.server.after = call => call.method === "POST" ? drop() : undefined;
  await ui.click("確認恢復訂閱");
  await until(() => ui.text().includes("結果未知"));
  ui.server.after = undefined;
  ui.server.before = call => call.method === "POST" ? problem(403, "forbidden") : undefined;
  await ui.click("以原鍵重送");
  await until(() => ui.text().includes("權限不足"));
  assert.match(ui.text(), /結果未知/);
  assert.ok(!ui.button("重新查詢恢復條件"));
  assertNotResumed(ui);
});

test("a resend the server refuses after another change is settled as not accepted", async t => {
  const ui = await mount(t);
  await ui.prepare();
  ui.server.before = call => call.method === "POST" ? drop() : undefined;
  await ui.click("確認恢復訂閱");
  await until(() => ui.text().includes("結果未知"));
  ui.server.before = undefined;
  await ui.server.control("newer version");
  await ui.click("以原鍵重送");
  await until(() => ui.text().includes("未完成恢復"));
  assertNotResumed(ui);
  await assertWritten(ui, 0);
});

test("a pending command stays locked through a list reload", async t => {
  const held = Promise.withResolvers();
  const ui = await mount(t);
  await ui.prepare();
  ui.server.after = (call, response) => call.method === "POST" ? held.promise.then(() => response) : undefined;
  await ui.click("確認恢復訂閱");
  await until(() => ui.text().includes("等待伺服器回執"));
  assert.ok(!ui.button("以原鍵重送"));
  await ui.reload();
  assert.match(ui.row("model-a").textContent, /恢復處理中/);
  await ui.open("model-a", "查看恢復進度");
  assert.ok(!ui.button("以原鍵重送"));
  held.resolve();
  await until(() => ui.text().includes("恢復完成"));
  assert.equal(ui.server.posts().length, 1);
  await assertWritten(ui, 1);
});

test("leaving the page during a command keeps its key, and a late failure cannot undo the receipt", async t => {
  const held = Promise.withResolvers();
  const ui = await mount(t);
  await ui.prepare();
  ui.server.after = (call, response) => call.method === "POST" && ui.server.posts().length === 1
    ? held.promise.then(drop) : undefined;
  await ui.click("確認恢復訂閱");
  await until(() => ui.server.posts().length === 1);
  ui.window.location.hash = "#/work";
  await until(() => !ui.row("model-a"));
  ui.window.location.hash = "#/catalog";
  await ui.open("model-a", "查證恢復結果");
  assertNotResumed(ui);
  await ui.click("以原鍵重送");
  await until(() => ui.text().includes("取回原收據"));
  const shown = ui.panel().innerHTML;
  held.resolve();
  await delay(50);
  assert.equal(ui.panel().innerHTML, shown);
  await ui.click("關閉");
  await until(() => !ui.panel());
  // The list read on return already holds v7, so the settled request needs no further notice.
  assert.match(ui.row("model-a").textContent, /已核准上架/);
  assert.doesNotMatch(ui.row("model-a").textContent, /恢復/);
  const keys = ui.server.posts().map(call => call.headers["idempotency-key"]);
  assert.deepEqual(keys, [keys[0], keys[0]]);
  await assertWritten(ui, 1);
});

test("a late check for the previous model cannot replace the current one", async t => {
  const held = Promise.withResolvers();
  const ui = await mount(t);
  let reads = 0;
  ui.server.after = (call, response) => call.url.pathname.endsWith("/resume-readiness") && ++reads === 1
    ? held.promise.then(() => response) : undefined;
  await ui.open("model-a");
  await until(() => reads === 1);
  await ui.open("model-b");
  await until(() => ui.panel().querySelector("form"));
  assert.ok(ui.server.reads("/resume-readiness")[0].signal.aborted);
  ui.set("evidence_ref", "synthetic://model-b");
  const before = ui.panel().innerHTML;
  held.resolve();
  await delay(50);
  assert.equal(ui.panel().innerHTML, before);
  assert.match(ui.text(), /model-b/);
  assert.equal(ui.panel().querySelector('[name="evidence_ref"]').value, "synthetic://model-b");
});

test("a late receipt for the previous model only updates that model's row", async t => {
  const held = Promise.withResolvers();
  const ui = await mount(t);
  await ui.prepare("model-a");
  ui.server.after = (call, response) => call.method === "POST" ? held.promise.then(() => response) : undefined;
  await ui.click("確認恢復訂閱");
  await until(() => ui.server.posts().length === 1);
  await ui.open("model-b");
  await until(() => ui.panel().querySelector("form"));
  ui.set("evidence_ref", "synthetic://model-b");
  const field = ui.panel().querySelector('[name="evidence_ref"]');
  field.focus();
  const before = ui.panel().innerHTML;
  held.resolve();
  await until(() => ui.entry("model-a", "查看恢復收據"));
  assert.equal(ui.panel().innerHTML, before);
  assert.equal(ui.document.activeElement, field);
  assert.doesNotMatch(ui.row("model-b").textContent, /收據|處理中/);
  assert.equal(ui.server.reads("/portfolios").length, 1);
  await ui.open("model-a", "查看恢復收據");
  assert.match(ui.text(), /恢復完成/);
});

for (const outcome of ["receipt", "check", "failure"]) {
  test(`a late ${outcome} for the previous identity never reaches the next one`, async t => {
    const held = Promise.withResolvers();
    const ui = await mount(t);
    const slow = call => call.headers.authorization === "supervisor" &&
      (outcome === "check" ? call.url.pathname.endsWith("/resume-readiness") : call.method === "POST");
    if (outcome === "check") {
      ui.server.after = (call, response) => slow(call) ? held.promise.then(() => response) : undefined;
      await ui.open();
    } else {
      await ui.prepare();
      ui.server.after = (call, response) => slow(call)
        ? held.promise.then(() => outcome === "receipt" ? response : drop()) : undefined;
      await ui.click("確認恢復訂閱");
    }
    await until(() => ui.server.calls.some(slow));
    await ui.identity("reviewer");
    assert.ok(!ui.panel());
    const before = ui.document.querySelector("#main").innerHTML;
    held.resolve();
    await delay(50);
    assert.equal(ui.document.querySelector("#main").innerHTML, before);
    assertNotResumed(ui);
    assert.doesNotMatch(ui.screen(), /恢復結果未知|恢復處理中|恢復收據/);
  });
}

for (const [name, change] of [
  ["another record", value => { value.paused_source.record_id = "another"; }],
  ["another tenant", value => { value.tenant_id = "another"; }],
  ["an older version", value => { value.paused_source.version = 5; }],
  ["a missing condition", value => { value.conditions.pop(); }],
  ["a repeated condition", value => { value.conditions[9] = value.conditions[8]; }],
  ["a hidden open condition", value => { value.open_conditions.pop(); }],
  ["links that contradict the condition", value => {
    value.conditions.find(row => row.condition === "service_links").status = "unknown";
  }],
  ["links read for another model", value => { value.service_impact.portfolio_ref = "model-b"; }],
]) {
  test(`a check naming ${name} is not shown as evidence`, async t => {
    const ui = await mount(t);
    ui.server.after = async (call, response) => {
      if (!call.url.pathname.endsWith("/resume-readiness")) return;
      const value = await response.json();
      change(value);
      return Response.json(value);
    };
    await ui.open();
    await until(() => ui.text().includes("無法確認恢復條件"));
    assert.ok(!ui.panel().querySelector("form, tbody"));
    ui.server.after = undefined;
    await ui.click("重新查詢恢復條件");
    await until(() => ui.panel().querySelector("form"));
  });
}

test("link evidence that expires before the confirmation must be read again", async t => {
  const ui = await mount(t);
  await ui.prepare();
  const later = Date.now() + 11 * 60_000;
  ui.window.Date.now = () => later;
  await ui.click("確認恢復訂閱");
  await until(() => ui.text().includes("已過期"));
  assert.ok(!ui.button("確認恢復訂閱"));
  assert.equal(ui.server.posts().length, 0);
  assertNotResumed(ui);
});

test("cancelling returns focus to the entry and sends nothing", async t => {
  const ui = await mount(t);
  await ui.prepare();
  const confirm = ui.button("確認恢復訂閱");
  await ui.click("關閉");
  await until(() => !ui.panel());
  assert.equal(ui.document.activeElement, ui.entry("model-a", "查看恢復條件"));
  confirm.click();
  await delay(20);
  assert.equal(ui.server.posts().length, 0);
});

test("a review and a resume selection replace each other", async t => {
  const ui = await mount(t, "product");
  const review = () => ui.document.querySelector("#catalog-review-title");
  await ui.open("model-a");
  await until(() => ui.panel().querySelector("form"));
  ui.entry("model-e", "退回修正").click();
  await until(review);
  assert.ok(!ui.panel());
  await ui.open("model-a");
  assert.ok(!review());
  await until(() => ui.panel().querySelector("form"));
  assert.equal(ui.server.posts().length, 0);
});
