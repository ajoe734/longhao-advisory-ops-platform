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
const prefix = "/api/v1/operations/security-incidents/";
const identities = ["owner", "checker", "verifier", "other", "foreign"].map(key => ({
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
    assert.ok(button("資安事件"), "missing S21.3 incident entry");
    await click("資安事件");
    await until(() => find("#incident-id"));
  };
  await until(() => find(".identity select")?.value === "owner" && find("#recovery-queue"));
  return { window, document, requests, prompts, find, button, text, click, enter };
}

test("1440 · filtered recovery queue opens S21.3 without prefetch and restores keyboard focus", async t => {
  const { window, document, find, button, enter, requests } = await mount(t);
  change(find(".recovery-filters select"), "delivery");
  await enter();
  assert.equal(window.innerWidth, 1440);
  assert.equal(find("#recovery-queue"), null);
  assert.equal(document.activeElement, find("#incident-id"));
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
  assert.equal(document.activeElement, button("資安事件"));
  assert.deepEqual(requests, []);
});

// Feed the built UI's wire requests to DEV-10 without a listening socket.
const bridge = spawn("python3", ["-B", "-u", "-c", String.raw`
import json, sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from test_ux5_security_incident_http import Case, Http, catalog

with TemporaryDirectory() as tmp:
    registry = catalog.__wrapped__(Path(tmp))
    for line in sys.stdin:
        args = json.loads(line)
        if "start" in args:
            case = Case(registry)
            h = Http(case)
            p = case.source
            case.grant(case.checker, "notice")
            other = replace(case.owner, actor_id=uuid4())
            foreign = replace(case.owner, tenant_id=uuid4())
            h.auth._principals.update(other=other, foreign=foreign)
            case.grant(other, "view", "lookup")
            case.grant(foreign, "view", "investigation", "notice", "lookup")
            mode = args["start"]
            if mode == "unknown":
                p.facts = replace(p.facts, unresolved=("groups", "systems"), policy_version=None, notices=None)
            if mode == "multiple":
                second = replace(p.facts.notices[0], operation_id=uuid4(), audience_id=uuid4())
                p.facts = replace(p.facts, notices=p.facts.notices + (second,))
            if mode in ("controls", "unknown"):
                case.controls()
            if mode in ("approved", "multiple", "repaired"):
                case.approve()
            if mode == "repaired":
                case.prove("verify", "passed")
            result = {"id": str(case.uid), "operations": [str(n.operation_id) for n in p.facts.notices or ()],
                      "digest": p.facts.digest, "secret": str(p.facts.investigation_id)}
        elif "request" in args:
            r = args["request"]
            headers = {"Authorization": r["actor"] or "unknown"}
            if r["method"] == "POST":
                headers.update({"Content-Type": r["type"], "If-Match": r["etag"], "Idempotency-Key": r["key"]})
            resp = h.client.request(r["method"], r["url"], headers=headers, content=r.get("body"))
            result = {"status": resp.status_code, "headers": dict(resp.headers), "data": resp.json()}
        else:
            actor = h.auth._principals[args.get("who", "owner")]
            case.grant(actor, *args.get("grant", []))
            for permission in args.get("revoke", []):
                p.grants.remove((actor, case.uid, permission))
            if args.get("drift"):
                p.facts = replace(p.facts, revision=p.facts.revision+1, systems=("fixture-new",))
            if args.get("stage"):
                action, outcome = args["stage"]
                proof = case.stage(action, outcome)
                if action == "approve":
                    case.approval = proof
            if args.get("observe"):
                case.receipt(args["observe"], index=args.get("index", 0))
            if args.get("other_lookup"):
                h.act("lookup", "other", operation_id=h.operation)
            result = {"version": case.row().version if case.row() else 0, "events": len(case.store.outbox()),
                      "lookups": [str(row[-1]) for row in p.lookups], "external": p.external_calls}
        assert not p.external_calls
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
async function http(request) {
  const { status, headers, data } = await fixture({ request });
  return Response.json(data, { status, headers });
}
async function open(t, start, respond = http) {
  const info = await fixture({ start });
  const ui = await mount(t, respond);
  await ui.enter();
  const query = async (id = info.id) => {
    change(ui.find("#incident-id"), id);
    await ui.click("查詢資安原案");
  };
  const ready = async version => until(() => ui.find("#incident-summary")?.textContent.includes("v" + version + " ·"));
  const switchTo = async actor => {
    change(ui.find(".identity select"), actor);
    await until(() => ui.find(".identity select").value === actor && ui.find("#recovery-queue"));
    await ui.enter();
    assert.equal(ui.find("#incident-id").value, "");
  };
  const state = name => until(() => ui.find('[data-state="' + name + '"]'));
  return { ...ui, ...info, query, ready, state, switchTo, posts: () => ui.requests.filter(r => r.method === "POST") };
}

test("general GET enables authorized actions and becomes read-only after revocation at the same version", async t => {
  const u = await open(t, "repaired");
  const before = await fixture();
  await u.query("not-an-id");
  await until(() => u.find("#incident-error"));
  assert.equal(u.requests.length, 0);
  assert.equal(u.document.activeElement, u.find("#incident-id"));
  await u.query();
  await u.ready(5);
  assert.match(u.text(), /驗證通過.*通知未知/);
  for (const label of ["查閱受限調查", "查原通知回執", "記錄修復驗證"]) {
    assert.equal(u.button(label)?.disabled, false, label);
  }
  assert.equal(u.button("查核定通知摘要"), undefined);
  assert.ok(!u.text().includes(u.secret) && !u.text().includes(u.digest));
  assert.equal(u.requests.length, 1);

  await fixture({ revoke: ["assess", "contain", "investigation", "lookup", "preserve", "verify"] });
  await u.query();
  await u.ready(5);
  assert.match(u.text(), /驗證通過.*通知未知.*未取得逐案操作權限/);
  assert.equal(u.find(".work-detail button"), null);
  assert.equal(u.find("#incident-operation"), null);
  assert.deepEqual(u.requests.map(r => [r.actor, r.method, r.url, r.cache]),
    Array(2).fill(["owner", "GET", prefix + u.id, "no-store"]));
  assert.deepEqual(await fixture(), before);
});

test("legacy GET missing allowed_actions is read-only without role inference or prefetch", async t => {
  const u = await open(t, "repaired", async r => {
    const res = await http(r);
    const data = await res.json();
    delete data.allowed_actions;
    return Response.json(data, { status: res.status, headers: res.headers });
  });
  await u.query();
  await u.ready(5);
  assert.match(u.text(), /驗證通過.*通知未知/);
  assert.match(u.text(), /未取得逐案操作權限/);
  assert.ok(!u.text().includes(u.secret) && !u.text().includes(u.digest));
  assert.equal(u.find(".work-detail button"), null);
  assert.deepEqual(u.requests.map(r => [r.method, r.url]), [["GET", prefix + u.id]]);
  assert.deepEqual((await fixture()).lookups, []);
});

test("failure, invalid ETag, contradictory completion and unknown permissions recover by GET only", async t => {
  let n = 0;
  const u = await open(t, "approved", async r => {
    n++;
    if (n === 1) return Response.json({ detail: "restricted-log" }, { status: 503 });
    const res = await http(r);
    const data = await res.json();
    if (n === 2) res.headers.set("ETag", 'W/"4"');
    if (n === 3) data.complete = true;
    if (n === 4) data.allowed_actions = "investigation";
    return Response.json(data, { headers: res.headers });
  });
  await u.query();
  for (let i = 0; i < 3; i++) {
    await u.state("failed");
    assert.doesNotMatch(u.text(), /restricted-log|各軸均已核實/);
    assert.equal(u.find("#incident-summary"), null);
    await u.click("重新載入");
  }
  await u.ready(4);
  assert.match(u.text(), /僅供查閱/);
  assert.equal(u.find(".work-detail button"), null);
  assert.equal(u.requests.length, 4);
  assert.equal(u.posts().length, 0);
});

async function investigate(u) {
  await u.click("查閱受限調查");
  await until(() => u.find("#incident-investigation"));
}
async function lookup(u, index = 0) {
  change(u.find("#incident-operation"), u.operations[index]);
  await u.click("查原通知回執");
}

test("known and unresolved dimensions coexist, restricted history stays out of the ordinary view", async t => {
  const u = await open(t, "unknown");
  await u.query();
  await u.ready(3);
  assert.match(u.text(), /範圍待查.*已有圍堵證明.*已有保全證明.*待核定.*期限待核定/);
  assert.equal(u.requests.length, 1);
  assert.ok(!u.text().includes(u.secret));
  assert.equal(u.button("查核定通知摘要"), undefined);
  await investigate(u);
  assert.match(u.text(), /監控.*分級 high.*fixture-1.*fixture-class.*fixture-group.*待查範圍 · 人群、系統/);
  assert.match(u.text(), /通知對象待判定.*評估與處置歷程.*已圍堵.*已保全/);
  assert.ok(u.text().includes(u.secret));
  assert.equal(u.button("核對原核定證明"), undefined);
  assert.deepEqual(u.requests.map(r => r.url), [prefix + u.id, prefix + u.id + "/investigation"]);
  await u.query();
  await u.ready(3);
  assert.ok(!u.text().includes(u.secret));
  assert.equal(u.requests.length, 3);
});

test("notice-only access checks UUID, hides investigation and never records delivery", async t => {
  const u = await open(t, "approved");
  await u.switchTo("checker");
  await u.query();
  await u.ready(4);
  assert.equal(u.button("查閱受限調查"), undefined);
  assert.equal(u.button("查原通知回執"), undefined);
  change(u.find("#incident-operation"), "bad");
  await u.click("查核定通知摘要");
  await until(() => u.find("#operation-error"));
  assert.equal(u.document.activeElement, u.find("#incident-operation"));
  assert.equal(u.requests.length, 1);
  change(u.find("#incident-operation"), crypto.randomUUID());
  await u.click("查核定通知摘要");
  await u.state("failed");
  assert.doesNotMatch(u.text(), /核定內容 SHA/);
  await u.click("重新載入");
  await u.ready(4);
  change(u.find("#incident-operation"), u.operations[0]);
  await u.click("查核定通知摘要");
  await until(() => u.text().includes("a".repeat(64)));
  assert.ok(!u.text().includes(u.secret) && !u.text().includes(u.digest));
  assert.match(u.text(), /通知未知/);
  assert.equal(u.requests.at(-1).url, prefix + u.id + "/notices/" + u.operations[0]);
  change(u.find("#incident-operation"), crypto.randomUUID());
  assert.doesNotMatch(u.text(), /核定內容 SHA/);
  assert.equal(u.posts().length, 0);
  assert.deepEqual((await fixture()).lookups, []);
});

test("assess and controls bind evidence to the original, handle cancellation, double click and rejected proof", async t => {
  const u = await open(t, "new");
  await u.query();
  await u.ready(0);
  assert.equal(u.button("記錄影響評估"), undefined);
  await investigate(u);
  const confirm = u.window.confirm;
  u.window.confirm = () => false;
  await u.click("記錄影響評估");
  assert.equal(u.posts().length, 0);
  u.window.confirm = confirm;
  const submit = u.button("記錄影響評估");
  submit.click();
  submit.click();
  await u.ready(1);
  assert.equal(u.posts().length, 1);
  assert.ok(u.prompts[0].includes(u.digest) && u.prompts[0].includes(u.id));
  assert.equal(u.find("#incident-investigation"), null);
  for (const [action, outcome, label, version] of [
    ["contain", "contained", "記錄圍堵證明", 2], ["preserve", "preserved", "記錄保全證明", 3],
  ]) {
    await u.click(label);
    await u.state("failed");
    assert.equal((await fixture()).version, version - 1);
    await fixture({ stage: [action, outcome] });
    await u.click("重新載入");
    await u.ready(version - 1);
    await u.click(label);
    await u.ready(version);
    assert.equal(u.button(label), undefined);
  }
  assert.match(u.text(), /已有圍堵證明.*已有保全證明.*待核定/);
  assert.deepEqual(u.posts().map(r => JSON.parse(r.body)), [
    { action: "assess", digest: u.digest }, { action: "contain" }, { action: "contain" },
    { action: "preserve" }, { action: "preserve" },
  ]);
  assert.deepEqual(u.posts().map(r => r.etag), ['"0"', '"1"', '"1"', '"2"', '"2"']);
  assert.equal(new Set(u.posts().map(r => r.key)).size, 5);
  for (const r of u.requests) {
    assert.ok(r.actor === "owner" && !r.tenant && !r.correlation && r.cache === "no-store");
    if (r.method === "POST") assert.ok(r.type === "application/json" && r.url === prefix + u.id + "/actions");
  }
  assert.deepEqual(await fixture(), { version: 3, events: 3, lookups: [], external: [] });
});

test("core rejects maker approval even with grant, checker reopens and binds original proof", async t => {
  const u = await open(t, "controls");
  await fixture({ grant: ["approve"], stage: ["approve", "approved"] });
  await u.query();
  await u.ready(3);
  await investigate(u);
  await u.click("核對原核定證明");
  await u.state("denied");
  assert.match(u.text(), /製單與核定須由不同人員/);
  assert.ok(!u.text().includes(u.secret) && !u.text().includes(u.id));
  await fixture({ who: "checker", grant: ["investigation"] });
  await u.switchTo("checker");
  await u.query();
  await u.ready(3);
  assert.equal(u.button("核對原核定證明"), undefined);
  await investigate(u);
  await u.click("核對原核定證明");
  await u.ready(4);
  assert.match(u.text(), /核定有效.*待驗證.*通知未知/);
  assert.equal(u.posts().length, 2);
  assert.deepEqual(JSON.parse(u.posts()[1].body), { action: "approve", digest: u.digest });
  assert.equal(u.posts()[1].actor, "checker");
  assert.equal(u.posts()[1].etag, '"3"');
  assert.equal((await fixture()).events, 4);
});

test("failed repair, new verification, unknown, sent and delivered stay distinct through recheck", async t => {
  const u = await open(t, "approved");
  await u.switchTo("verifier");
  await u.query();
  await u.ready(4);
  await fixture({ stage: ["verify", "failed"] });
  await u.click("記錄修復驗證");
  await u.ready(5);
  await u.state("returned");
  await fixture({ stage: ["verify", "passed"] });
  await u.click("記錄修復驗證");
  await u.ready(6);
  assert.match(u.text(), /驗證通過.*通知未知/);
  assert.deepEqual(u.posts().map(r => r.actor), ["verifier", "verifier"]);
  await u.switchTo("owner");
  await u.query();
  await u.ready(6);
  assert.match(u.text(), /驗證通過.*通知未知/);
  assert.equal(u.button("查核定通知摘要"), undefined);
  await u.click("查原通知回執");
  await until(() => u.find("#operation-error"));
  assert.equal(u.posts().length, 2);
  for (const [observe, version, expected] of [[null, 7, "通知未知"], ["sent", 8, "已寄送，尚未送達"], ["delivered", 9, "已送達"]]) {
    if (observe) await fixture({ observe });
    await lookup(u);
    await u.ready(version);
    assert.ok(u.text().includes(expected));
    assert.equal(u.text().includes("各軸均已核實"), version === 9);
    assert.deepEqual(JSON.parse(u.posts().at(-1).body), { action: "lookup", operation_id: u.operations[0] });
  }
  await investigate(u);
  assert.match(u.find("details").textContent, /失敗.*通過.*未知.*已寄送.*已送達/);
  assert.deepEqual(await fixture(), { version: 9, events: 9, lookups: Array(3).fill(u.operations[0]), external: [] });
  await fixture({ drift: true });
  await u.query();
  await u.ready(9);
  assert.match(u.text(), /核定失效/);
  assert.doesNotMatch(u.text(), /各軸均已核實|已送達/);
  assert.equal(u.button("記錄修復驗證"), undefined);
  assert.equal(u.button("查原通知回執"), undefined);
  await investigate(u);
  assert.match(u.text(), /fixture-new/);
  await u.click("記錄影響評估");
  await u.ready(10);
  assert.match(u.text(), /原範圍已圍堵，新範圍待補.*待核實保全.*待核定/);
});

test("different recipients stay partial, no automatic second lookup", async t => {
  const u = await open(t, "multiple");
  await u.query();
  await u.ready(4);
  await fixture({ observe: "delivered", index: 1 });
  await lookup(u, 1);
  await u.ready(5);
  assert.match(u.text(), /部分完成，須逐筆核對/);
  assert.doesNotMatch(u.text(), /各軸均已核實/);
  assert.equal(u.posts().length, 1);
  assert.deepEqual((await fixture()).lookups, [u.operations[1]]);
});

test("lost response after commit survives navigation, replays exact body only after GET and validates each receipt", async t => {
  let writes = 0;
  const u = await open(t, "repaired", async r => {
    const res = await http(r);
    if (r.method !== "POST") return res;
    writes++;
    if (writes === 1) throw new Error("lost response");
    const data = await res.json();
    if (writes === 2) data.incident_id = crypto.randomUUID();
    if (writes === 3) data.action = "verify";
    if (writes === 4) data.version++;
    if (writes === 5) res.headers.set("ETag", '"8"');
    if (writes === 6) res.headers.set("Idempotency-Replayed", "false");
    if (writes === 7) res.headers.delete("Idempotency-Replayed");
    return Response.json(data, { headers: res.headers });
  });
  await fixture({ observe: "delivered" });
  await u.query();
  await u.ready(5);
  await lookup(u);
  await u.state("unknown");
  assert.equal(u.posts().length, 1);
  assert.equal(u.button("以原鍵核對操作回執"), undefined);
  await u.click("返回恢復清單");
  await u.enter();
  assert.equal(u.find("#incident-id").value, "");
  assert.ok(!u.text().includes(u.operations[0]));
  await u.click("帶入待核對案號 1");
  assert.equal(u.find("#incident-id").value, u.id);
  assert.equal(u.requests.length, 2);
  for (let n = 1; n <= 7; n++) {
    await u.state("unknown");
    await u.click("查詢原筆");
    await u.ready(6);
    assert.equal(u.posts().length, n);
    assert.equal(u.button("查原通知回執"), undefined);
    assert.doesNotMatch(u.text(), /各軸均已核實|已核對操作回執/);
    await u.click("以原鍵核對操作回執");
  }
  await u.ready(6);
  assert.match(u.text(), /已核對操作回執.*各軸均已核實/);
  assert.equal(writes, 8);
  for (const post of u.posts()) assert.deepEqual(post, u.posts()[0]);
  assert.deepEqual(await fixture(), { version: 6, events: 6, lookups: u.operations, external: [] });
});

test("lost request before commit cannot run on unchanged version, other writer advances, replay 412 requires comparison", async t => {
  let lost = false;
  const u = await open(t, "approved", r => {
    if (r.method === "POST" && !lost) {
      lost = true;
      throw new Error("offline");
    }
    return http(r);
  });
  await u.query();
  await u.ready(4);
  await lookup(u);
  await u.state("unknown");
  await u.click("查詢原筆");
  await u.ready(4);
  assert.equal(u.button("以原鍵核對操作回執"), undefined);
  assert.equal(u.button("查原通知回執"), undefined);
  assert.deepEqual((await fixture()).lookups, []);
  await fixture({ other_lookup: true, observe: "sent" });
  await u.click("查詢原筆");
  await u.ready(5);
  await u.click("以原鍵核對操作回執");
  await u.state("changed");
  assert.match(u.text(), /您看的版本 v4.*目前版本 v5/);
  assert.equal(u.button("確認目前版本"), undefined);
  assert.equal(u.button("查原通知回執"), undefined);
  await u.click("比較差異");
  await until(() => u.text().includes("原操作 · 查原通知回執"));
  assert.match(u.text(), /通知未知.*已寄送/);
  await u.click("確認目前版本");
  assert.deepEqual(u.requests.map(r => r.method), ["GET", "POST", "GET", "GET", "POST", "GET"]);
  assert.deepEqual(u.posts()[1], u.posts()[0]);
  assert.deepEqual(await fixture(), { version: 5, events: 5, lookups: u.operations, external: [] });
  await lookup(u);
  await u.ready(6);
  assert.notEqual(u.posts()[2].key, u.posts()[0].key);
  assert.equal(u.posts()[2].etag, '"5"');
});

test("412 material drift at v0 requires new restricted read, comparison, fresh confirmation and digest", async t => {
  const u = await open(t, "new");
  await u.query();
  await u.ready(0);
  await investigate(u);
  await fixture({ drift: true });
  await u.click("記錄影響評估");
  await u.state("changed");
  assert.equal(u.find("#incident-investigation"), null);
  await u.click("比較差異");
  await until(() => u.text().includes("尚未讀到差異"));
  assert.ok(!u.text().includes(u.digest));
  assert.equal(u.button("確認目前版本"), undefined);
  await investigate(u);
  await u.click("比較差異");
  await until(() => u.text().includes("原材料摘要"));
  assert.ok(u.text().includes(u.digest) && u.text().includes("fixture-new"));
  await u.click("確認目前版本");
  assert.equal(u.posts().length, 1);
  await u.click("記錄影響評估");
  await u.ready(1);
  assert.notEqual(JSON.parse(u.posts()[1].body).digest, u.digest);
  assert.notEqual(u.posts()[0].key, u.posts()[1].key);
  assert.equal(u.prompts.length, 2);
});

test("first 412, failed comparison GET and unchanged GET keep controls locked until a later comparison", async t => {
  let n = 0;
  const u = await open(t, "approved", r => {
    n++;
    if (n === 2) return Response.json({ title: "STALE_AGGREGATE_VERSION" }, { status: 412 });
    if (n === 3) return Response.json({}, { status: 503 });
    return http(r);
  });
  await u.query();
  await u.ready(4);
  await lookup(u);
  await u.state("failed");
  await u.click("重新載入");
  await u.state("changed");
  await u.click("比較差異");
  await until(() => u.text().includes("尚未讀到差異"));
  assert.equal(u.button("確認目前版本"), undefined);
  assert.equal(u.button("查原通知回執"), undefined);
  await fixture({ other_lookup: true });
  await u.query();
  await u.state("changed");
  await u.click("比較差異");
  await u.click("確認目前版本");
  await until(() => u.button("查原通知回執"));
  assert.equal(u.posts().length, 1);
});

test("valid receipt plus failed or older reread retries only GET", async t => {
  let n = 0, old;
  const u = await open(t, "approved", async r => {
    n++;
    if (n === 3) return Response.json({}, { status: 503 });
    if (n === 4) return old;
    const response = await http(r);
    if (n === 1) old = response.clone();
    return response;
  });
  await u.query();
  await u.ready(4);
  await lookup(u);
  for (let i = 0; i < 2; i++) {
    await u.state("failed");
    assert.match(u.text(), /已收到回執，待重查原案/);
    assert.equal(u.button("以原鍵核對操作回執"), undefined);
    await u.click("重新載入");
  }
  await u.ready(5);
  assert.match(u.text(), /已核對操作回執.*通知未知/);
  assert.equal(u.posts().length, 1);
});

for (const kind of ["investigation", "notice", "send"]) {
  test(kind + " · revoked before server check clears all data, same actor can requery after regrant", async t => {
    const u = await open(t, "approved");
    await fixture({ grant: ["notice"] });
    await u.query();
    await u.ready(4);
    await investigate(u);
    const action = kind === "send" ? "lookup" : kind;
    await fixture({ revoke: [action] });
    if (kind === "investigation") await u.click("查閱受限調查");
    if (kind === "notice") {
      change(u.find("#incident-operation"), u.operations[0]);
      await u.click("查核定通知摘要");
    }
    if (kind === "send") await lookup(u);
    await u.state("denied");
    assert.equal(u.find("#incident-id").value, "");
    assert.equal(u.find("#incident-summary"), null);
    assert.ok(!u.text().includes(u.secret) && !u.text().includes(u.operations[0]) && !u.text().includes(u.id));
    await fixture({ grant: [action] });
    await u.query();
    await u.ready(4);
    await investigate(u);
    assert.ok(u.text().includes(u.secret));
    assert.deepEqual((await fixture()).lookups, []);
  });
}

test("revoked command cannot replay after lost response and refresh with reduced permissions", async t => {
  const u = await open(t, "approved", async r => {
    const res = await http(r);
    if (r.method === "POST") throw new Error("lost");
    return res;
  });
  await u.query();
  await u.ready(4);
  await lookup(u);
  await u.state("unknown");
  await fixture({ revoke: ["lookup"] });
  await u.click("查詢原筆");
  await u.ready(5);
  assert.equal(u.button("以原鍵核對操作回執"), undefined);
  assert.equal(u.button("記錄修復驗證"), undefined);
  assert.equal(u.posts().length, 1);
});

test("inconsistent versions or mismatched restricted records fail closed and require a fresh explicit read", async t => {
  let n = 0;
  const u = await open(t, "approved", async r => {
    const response = await http(r);
    if (!r.url.endsWith("/investigation")) return response;
    n++;
    const data = await response.json();
    if (n === 1) data.material.incident_id = crypto.randomUUID();
    if (n === 2) data.revisions[0].material.tenant_id = crypto.randomUUID();
    if (n === 3) data.repair = "passed";
    return Response.json(data, { headers: response.headers });
  });
  await u.query();
  for (let i = 0; i < 3; i++) {
    await u.ready(4);
    await u.click("查閱受限調查");
    await u.state("failed");
    assert.equal(u.find("#incident-summary"), null);
    assert.ok(!u.text().includes(u.secret));
    await u.click("重新載入");
  }
  await u.ready(4);
  await investigate(u);
  assert.equal(u.requests.length, 8);
  assert.equal(u.posts().length, 0);
});

for (const kind of ["general", "investigation", "notice", "send"]) {
  for (const target of ["case", "identity"]) {
    test(kind + " late response cannot replace a new " + target + " or reuse the previous command", async t => {
      const gate = Promise.withResolvers();
      let held = false;
      const other = crypto.randomUUID();
      const u = await open(t, "approved", async r => {
        if (r.url === prefix + other) return Response.json({
          version: 0, impact: "unknown", contained: false, containment: "none", preserved: false, approval: "pending",
          deadline: "pending_approval", repair: "unverified", notification: "pending_approval", complete: false,
        }, { headers: { ETag: '"0"' } });
        const response = await http(r);
        if (!held && (kind === "general" || (kind === "investigation" && r.url.endsWith("/investigation"))
          || (kind === "notice" && r.url.includes("/notices/")) || (kind === "send" && r.method === "POST"))) {
          held = true;
          await gate.promise; // deliberately ignore the abort signal
        }
        return response;
      });
      await fixture({ grant: ["notice"] });
      await u.query();
      if (kind !== "general") await u.ready(4);
      if (kind === "investigation") await u.click("查閱受限調查");
      if (kind === "notice") {
        change(u.find("#incident-operation"), u.operations[0]);
        await u.click("查核定通知摘要");
      }
      if (kind === "send") await lookup(u);
      await until(() => held);
      await u.state(kind === "send" ? "pending" : "loading");
      if (target === "identity") {
        await u.switchTo("foreign");
        await u.query();
        await u.state("denied");
        assert.equal(u.button("帶入待核對案號 1"), undefined);
      } else {
        await u.query(other);
        await u.ready(0);
      }
      const count = u.requests.length;
      gate.resolve();
      await delay(40);
      assert.equal(u.requests.length, count);
      assert.equal(u.find("#incident-id").value, target === "identity" ? "" : other);
      assert.ok(!u.text().includes(u.secret) && !u.text().includes(u.id) && !u.text().includes("a".repeat(64)));
      assert.doesNotMatch(u.text(), /原命令待核對|已核對操作回執|核定有效/);
      assert.equal(u.posts().length, kind === "send" ? 1 : 0);
      if (kind === "send" && target === "case") {
        await u.click("帶入待核對案號 1");
        await u.click("查詢原筆");
        await u.ready(5);
        await u.click("以原鍵核對操作回執");
        await until(() => u.text().includes("已核對操作回執"));
        assert.deepEqual(u.posts()[1], u.posts()[0]);
        assert.deepEqual((await fixture()).lookups, u.operations);
      }
    });
  }
}

test("the investigation timeline distinguishes repair failure from failed notification", async t => {
  const u = await open(t, "approved");
  await u.switchTo("verifier");
  await u.query();
  await u.ready(4);
  await fixture({ stage: ["verify", "failed"], observe: "failed" });
  await u.click("記錄修復驗證");
  await u.ready(5);
  await u.switchTo("owner");
  await u.query();
  await u.ready(5);
  await lookup(u);
  await u.ready(6);
  await investigate(u);
  const history = [...u.find("#incident-investigation").closest("section").querySelectorAll("ol li")];
  assert.match(history.at(-2).textContent, /驗證失敗/);
  assert.doesNotMatch(history.at(-2).textContent, /通知失敗/);
  assert.match(history.at(-1).textContent, /通知失敗/);
});

test("temporary restricted failure retains only an inert dated general summary, never evidence", async t => {
  let investigationReads = 0;
  const u = await open(t, "approved", r => {
    if (r.url.endsWith("/investigation") && ++investigationReads === 2) {
      return Response.json({ detail: "hidden-detail" }, { status: 503 });
    }
    return http(r);
  });
  await u.query();
  await u.ready(4);
  await investigate(u);
  await u.click("查閱受限調查");
  await u.state("failed");
  assert.match(u.text(), /舊資料.*最後成功載入/);
  assert.match(u.find("[inert]").textContent, /v4.*核定有效.*通知未知/);
  assert.ok(!u.text().includes(u.secret) && !u.text().includes("hidden-detail"));
  assert.equal(u.find(".work-detail"), null);
  await u.click("重新載入");
  await u.ready(4);
  assert.equal(investigationReads, 2);
  await investigate(u);
  assert.equal(investigationReads, 3);
});

test("incorrect notice payload exposes neither extra fields nor a false hash, recovers after explicit requery", async t => {
  let count = 0;
  const u = await open(t, "approved", r => {
    if (r.url.includes("/notices/") && ++count === 1) {
      return Response.json({ content_sha256: "e".repeat(64), investigation: "hidden-detail" });
    }
    return http(r);
  });
  await u.switchTo("checker");
  await u.query();
  await u.ready(4);
  change(u.find("#incident-operation"), u.operations[0]);
  await u.click("查核定通知摘要");
  await u.state("failed");
  assert.ok(!u.text().includes("e".repeat(64)) && !u.text().includes("hidden-detail"));
  await u.click("重新載入");
  await u.ready(4);
  assert.equal(u.find("#incident-operation").value, "");
  change(u.find("#incident-operation"), u.operations[0]);
  await u.click("查核定通知摘要");
  await until(() => u.text().includes("a".repeat(64)));
  assert.equal(u.posts().length, 0);
});

test("expired identity removes unresolved keys, restricted data and controls before another login", async t => {
  let expired = false;
  const u = await open(t, "approved", async r => {
    if (expired) return Response.json({ title: "AUTHENTICATION_REQUIRED" }, { status: 401 });
    const result = await http(r);
    if (r.method === "POST") {
      expired = true;
      throw new Error("lost");
    }
    return result;
  });
  await u.query();
  await u.ready(4);
  await investigate(u);
  await lookup(u);
  await u.state("unknown");
  assert.ok(u.text().includes(u.posts()[0].key));
  await u.click("查詢原筆");
  await u.state("denied");
  assert.ok(!u.text().includes(u.secret) && !u.text().includes(u.id) && !u.text().includes(u.posts()[0].key));
  assert.match(u.text(), /登入已失效/);
  expired = false;
  await u.switchTo("other");
  await u.query();
  await u.ready(5);
  assert.equal(u.button("以原鍵核對操作回執"), undefined);
  assert.equal(u.button("查閱受限調查"), undefined);
  assert.equal(u.posts().length, 1);
});
