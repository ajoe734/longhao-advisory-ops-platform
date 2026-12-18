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
// Only explicitly opted-in scenarios supplement GET with DEV-9's synthetic grants.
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
            data = resp.json()
            if args["grants"] and r["url"] == h.path and resp.status_code == 200:
                actor = h.auth._principals[r["actor"]]
                data["allowed_actions"] = sorted(action for a, uid, action in p.grants
                    if a == actor and uid == case.uid and action != "view")
            result = {"status": resp.status_code, "headers": dict(resp.headers), "data": data}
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
async function http(request, grants = true) {
  const { status, headers, data } = await fixture({ request, grants });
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

test("unmodified DEV-10 general projection is read-only, no role-based access or prefetch", async t => {
  const u = await open(t, "repaired", r => http(r, false));
  await u.query("not-an-id");
  await until(() => u.find("#incident-error"));
  assert.equal(u.requests.length, 0);
  assert.equal(u.document.activeElement, u.find("#incident-id"));
  await u.query();
  await u.ready(5);
  assert.match(u.text(), /驗證通過.*通知未知/);
  assert.match(u.text(), /未取得逐案操作權限/);
  assert.ok(!u.text().includes(u.secret) && !u.text().includes(u.digest));
  assert.equal(u.find(".work-detail button"), null);
  assert.deepEqual(u.requests.map(r => r.url), [prefix + u.id]);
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
