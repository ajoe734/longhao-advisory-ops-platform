import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { delimiter } from "node:path";
import { createRequire } from "node:module";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";
import { chromeDriver } from "./ux5-workspace-browser.mjs";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(window, { innerWidth: 1440, innerHeight: 900 });
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), configFile: false, logLevel: "error",
  build: {
    write: false, lib: { entry: "src/features/pricing/FixedQuoteWorkbench.tsx", formats: ["cjs"] },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const compiled = {};
Function("require", "exports", bundle.output.find(item => item.type === "chunk").code)(require, compiled);
const { FixedQuoteWorkbench } = compiled;

const id = "00000000-0000-4000-8000-000000000013";
const url = "/api/v1/pricing/quotes/" + id;
const head = { quote_id: id, version: 4, number: 2, digest: "a".repeat(64), etag: '"4"' };
const terms = {
  quote_id: id, version: 2, service_code: "synthetic", service_scope: "每月服務檢視",
  fixed_price: { amount: "1200.00", currency: "TWD" }, billing_interval: "year", relationship: "next_term",
  service_start: "2027-01-01", service_end: "2028-01-01", start_condition: "次期生效",
  withdrawal_condition: "成立前可撤回", valid_from: "2026-12-18T00:00:00+00:00", valid_until: "2026-12-21T00:00:00+00:00",
};
const work = { operation: "decide_quote", document: terms, digest: head.digest, action: "approve", evidence_id: "review" };
const checker = {
  scope: "synthetic-checker", quote_id: id, actor_type: "human", policy: "approved",
  allowed_actions: ["read_quote", "decide_quote"], current: head, work,
};
// The version a plan step acts on, as the server names it.
const target = (number, changes) => ({ number, digest: null, name: "合成服務", offer_version: "offer-" + number,
  amount: "1200", currency: "TWD", effective_from: "2027-01-01", valid_until: "2028-01-01", ...changes });
const application = "00000000-0000-4000-8000-0000000000a1";
const internal = (changes = {}, etag) => {
  const { etag: _, ...body } = { ...head, review: null, reason: null, withdrawn: false, receipts: [], ...changes };
  return Response.json(body, { headers: { ETag: etag ?? '"' + body.version + '"' } });
};
const problem = (status, code) => Response.json({ code, detail: "PROVIDER_PRIVATE" },
  { status, headers: { "X-Correlation-Id": id } });
const written = (status, changes = {}, replayed = false) => {
  const body = { quote_id: id, number: 2, version: 5, digest: head.digest, status, ...changes };
  return Response.json(body, { status: body.version === 1 ? 201 : 200,
    headers: { ETag: '"' + body.version + '"', "Idempotency-Replayed": String(replayed) } });
};

async function mount(t, source, ...responses) {
  const calls = [], confirmations = [];
  window.confirm = text => { confirmations.push(text); return true; };
  const fetcher = async (path, init) => {
    const call = { path, method: init.method, headers: Object.fromEntries(new Headers(init.headers)),
      body: init.body && JSON.parse(init.body), cache: init.cache };
    calls.push(call);
    const response = responses.shift();
    return typeof response === "function" ? response(call) : response;
  };
  const main = document.querySelector("main");
  const root = createRoot(main);
  t.after(() => act(() => root.unmount()));
  const render = (source, props) => act(async () => root.render(
    createElement(FixedQuoteWorkbench, { fetcher, source, ...props })));
  await render(source);
  const button = name => [...main.querySelectorAll("button")].find(b => b.textContent === name);
  const click = async name => {
    const b = button(name);
    assert.ok(b && !b.disabled, `expected enabled ${name} in ${main.textContent}`);
    await act(async () => b.click());
  };
  return { main, calls, confirmations, render, fetcher, button, click, text: () => main.textContent,
    paths: () => calls.map(c => c.method + " " + c.path), posts: () => calls.filter(c => c.method === "POST") };
}

test("no authority means no request or evidence input", async t => {
  const ui = await mount(t);
  assert.match(ui.text(), /缺少.*權威來源/);
  assert.equal(ui.main.querySelector("input,button"), null);
  assert.equal(ui.calls.length, 0);
});

test("an evidence reference alone cannot replace an approved policy", async t => {
  const ui = await mount(t, { ...checker, policy: undefined }, internal());
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /政策未核定/);
  assert.ok(!ui.button("核准此版"));
  assert.deepEqual(ui.paths(), ["GET " + url]);
});

test("approve only the reviewed terms, preserving the independent aggregate ETag", async t => {
  const ui = await mount(t, checker, internal(), written("awaiting_customer"));
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /狀態版 4.*條件版 2/);
  await ui.click("核准此版");
  assert.deepEqual(ui.paths(), ["GET " + url, "POST " + url + "/decisions"]);
  assert.deepEqual(ui.calls[1].body, { evidence_id: "review" });
  assert.equal(ui.calls[1].headers["if-match"], '"4"');
  assert.match(ui.calls[1].headers["idempotency-key"], /^[A-Za-z0-9._:-]{8,128}$/);
  assert.match(ui.text(), /狀態版 5.*條件版 2/);
  assert.match(ui.text(), /待客戶決定/);
});

for (const [status, code, expected] of [
  [403, "QUOTE_ACCESS_DENIED", /無權/],
  [409, "QUOTE_DECISION_INVALID", /重新檢視/],
  [503, "QUOTE_AUTHORITY_UNAVAILABLE", /權威來源.*無法/],
]) {
  test(`read ${status} remains distinct, no raw problem or automatic retry`, async t => {
    const ui = await mount(t, checker, problem(status, code));
    await ui.click("讀取最新報價");
    assert.match(ui.text(), expected);
    assert.doesNotMatch(ui.text(), /PROVIDER_PRIVATE/);
    assert.ok(!ui.button("核准此版"));
    assert.deepEqual(ui.paths(), ["GET " + url]);
  });
}

test("an unresolved receipt followed by read is still unknown, query only the original", async t => {
  const ui = await mount(t, checker,
    internal({ review: "approve", receipts: ["unknown", "read"] }),
    internal({ version: 5, review: "approve", receipts: ["unknown", "read", "accepted"] }));
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /回執未知/);
  assert.ok(!ui.button("核准此版"));
  await ui.click("查詢原筆");
  assert.match(ui.text(), /接受回執/);
  assert.deepEqual(ui.paths(), ["GET " + url, "GET " + url]);
});

const operator = { ...checker, scope: "synthetic-operator", work: undefined,
  allowed_actions: ["preview_quote", "check_accepted_quote"] };
const adapter = { ...checker, scope: "synthetic-adapter", actor_type: "service",
  allowed_actions: ["receive_quote_receipt"],
  work: { operation: "receive_quote_receipt", evidence_id: "original", digest: head.digest, document: terms } };

function changeVersion(ui, version) {
  const input = ui.main.querySelector("input");
  return act(async () => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, version);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  });
}

test("the status now, not an old receipt, decides whether a new version may start", async t => {
  const revise = { ...checker, scope: "synthetic-sales", allowed_actions: ["read_quote", "revise_quote"],
    work: { operation: "revise_quote", document: { ...terms, version: 3 }, terms_ref: "terms-3" } };
  const observed = { review: "approve", receipts: ["delivered", "unknown"] };
  const cases = [["unknown", observed, false], ["policy_unavailable", observed, false], ["expired", observed, true],
    ["accepted", { review: "approve", receipts: ["accepted"] }, false],
    ["expired", { review: "approve", receipts: ["accepted"] }, true]];
  for (const [status, read, open] of cases) {
    await t.test(status + " after " + read.receipts.at(-1), async t => {
      const ui = await mount(t, revise, internal({ ...read, status }));
      await ui.click("讀取最新報價");
      assert.equal(Boolean(ui.button("建立修訂版")), open);
      assert.match(ui.text(), /回執順序/);  // the original receipts stay visible either way
    });
  }
});

test("history is requested by aggregate, never writable, malformed input sends nothing", async t => {
  const ui = await mount(t, checker, internal({ version: 3 }), internal());
  for (const value of ["", "01", "0", "1.0", "2147483648"]) {
    await changeVersion(ui, value);
    await ui.click("查閱歷史版");
    assert.equal(ui.main.querySelector("input").getAttribute("aria-invalid"), "true");
  }
  await changeVersion(ui, "3");
  await ui.click("查閱歷史版");
  assert.match(ui.text(), /歷史版本.*狀態版 3.*條件版 2/);
  assert.ok(!ui.button("核准此版"));
  await ui.click("查閱歷史版");
  assert.match(ui.text(), /回應不符/);
  assert.ok(!ui.button("核准此版"));
  assert.deepEqual(ui.paths(), Array(2).fill("GET " + url + "?version=3"));
});

test("preview and acceptance have separate projections, permissions and version checks", async t => {
  const price = "99999999999999.999999";
  const ui = await mount(t, operator,
    Response.json({ ...terms, customer_id: "member-1", fixed_price: { ...terms.fixed_price, amount: price, cost: "SECRET" },
      reason: "SECRET", willingness: "SECRET", digest: head.digest }),
    Response.json({ quote_id: id, version: 4, accepted: false, status: "awaiting_customer" }, { headers: { ETag: '"4"' } }),
    Response.json({ ...terms, version: head.version }));
  assert.ok(!ui.button("讀取最新報價"));
  await ui.click("預覽對客報價");
  const preview = ui.main.querySelector('[aria-label="對客報價預覽"]').textContent;
  for (const part of [price, "TWD", "條件版 2", "下期切換", terms.valid_until, terms.valid_from,
    terms.service_scope, terms.service_code, terms.start_condition, terms.withdrawal_condition,
    terms.service_start, terms.service_end]) assert.ok(preview.includes(part), part);
  assert.doesNotMatch(ui.text(), /SECRET|aaaaaa/);
  assert.equal(ui.calls[0].headers["if-match"], undefined);
  await ui.click("重查接受證據");
  assert.match(ui.text(), /沒有有效/);
  assert.ok(!ui.button("查看申辦"));
  assert.equal(ui.calls[1].headers["if-match"], '"4"');
  await ui.click("預覽對客報價");
  assert.match(ui.text(), /回應不符/);
  assert.doesNotMatch(ui.text(), /每月服務檢視/);
  assert.deepEqual(ui.paths(), ["GET " + url + "/preview", "GET " + url + "/acceptance", "GET " + url + "/preview"]);
  assert.ok(ui.calls.every(c => c.cache === "no-store" && !c.body && !c.headers["idempotency-key"]));
});

test("unavailable preview without an original locator still permits manual acceptance checks", async t => {
  const viewed = [];
  const unavailable = () => problem(409, "QUOTE_PREVIEW_UNAVAILABLE");
  const acceptance = accepted => Response.json({ quote_id: id, version: head.version, accepted,
    ...(accepted ? { status: "accepted", application_id: application } : { status: "unknown" }) },
    { headers: { ETag: head.etag } });
  const ui = await mount(t, operator, unavailable, acceptance(true), unavailable, acceptance(false));
  await ui.render(operator, { onViewApplication: key => viewed.push(key) });
  for (const valid of [true, false]) {
    await ui.click("預覽對客報價");
    assert.ok(!ui.button("查詢原筆") && !ui.button("讀取最新報價") && !ui.button("查看申辦"));
    assert.equal(ui.calls.at(-1).path, url + "/preview");
    assert.ok(ui.button("重查接受證據"));
    assert.match(ui.text(), /目前無法預覽/);
    assert.doesNotMatch(ui.text(), /衝突|PROVIDER_PRIVATE|同版接受證據有效/);
    await ui.click("重查接受證據");
    assert.equal(!!ui.button("查看申辦"), valid);
    assert.equal(ui.calls.at(-1).headers["if-match"], head.etag);
  }
  assert.deepEqual(viewed, []);
  assert.deepEqual(ui.paths(), Array(2).fill(["GET " + url + "/preview", "GET " + url + "/acceptance"]).flat());
});

test("unavailable preview never grants acceptance checks to preview-only or service identities", async t => {
  const source = { ...operator, allowed_actions: ["preview_quote"] };
  const ui = await mount(t, source, problem(409, "QUOTE_PREVIEW_UNAVAILABLE"));
  await ui.click("預覽對客報價");
  assert.ok(!ui.button("重查接受證據") && !ui.button("查看申辦"));
  await ui.render({ ...operator, actor_type: "service" });
  assert.ok(!ui.button("預覽對客報價") && !ui.button("重查接受證據"));
  assert.deepEqual(ui.paths(), ["GET " + url + "/preview"]);
});

for (const [action, status, code] of [
  ["預覽對客報價", 403, "QUOTE_ACCESS_DENIED"],
  ["預覽對客報價", 409, "QUOTE_DECISION_INVALID"],
  ["重查接受證據", 409, "QUOTE_PREVIEW_UNAVAILABLE"],
  ["重查接受證據", 412, "STALE_AGGREGATE_VERSION"],
]) {
  test(`operator ${action} ${status} ${code} still blocks both queries`, async t => {
    const ui = await mount(t, operator, problem(status, code));
    await ui.render(operator, { onViewApplication: assert.fail });
    await ui.click(action);
    assert.match(ui.text(), status === 403 ? /無權/ : /衝突/);
    assert.ok(!ui.button("重查接受證據") && !ui.button("預覽對客報價") && !ui.button("查看申辦"));
    assert.deepEqual(ui.paths(), ["GET " + url + (action === "預覽對客報價" ? "/preview" : "/acceptance")]);
  });
}

test("authority must match the exact original, role and version before POST", async t => {
  const ui = await mount(t, checker, ...Array.from({ length: 9 }, () => internal()));
  for (const bad of [
    { current: { ...head, etag: 'W/"4"' } }, { current: { ...head, etag: '"2"' } },
    { work: { ...work, document: undefined } }, { work: { ...work, digest: "b".repeat(64) } },
    { work: { ...work, document: { ...terms, version: 4 } } }, { work: { ...work, evidence_id: "bad ref" } },
    { work: { ...work, action: "return", reason: "" } }, { work: { ...work, document: { ...terms, fixed_price: null } } },
    { work: adapter.work, allowed_actions: ["read_quote", "receive_quote_receipt"] },
  ]) {
    await ui.render({ ...checker, ...bad });
    await ui.click("讀取最新報價");
    assert.equal(ui.main.querySelector(".work-actions button"), null);
  }
  assert.equal(ui.calls.length, 9);
  assert.equal(ui.posts().length, 0);
});

test("cancel, double click, remount and unknown outcome preserve one POST, original GET only", async t => {
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  const ui = await mount(t, checker, internal(), () => pending, internal(), internal({ review: "approve", version: 5 }));
  await ui.click("讀取最新報價");
  const confirm = window.confirm;
  window.confirm = () => false;
  await ui.click("核准此版");
  assert.equal(ui.posts().length, 0);
  window.confirm = confirm;
  const button = ui.button("核准此版");
  await act(async () => { button.click(); button.click(); });
  assert.equal(ui.posts().length, 1);
  assert.deepEqual(ui.confirmations.length, 1);
  assert.match(ui.confirmations[0], /狀態版 4.*條件版 2[\s\S]*1200.00 TWD/);
  assert.ok(ui.button("讀取最新報價").disabled);
  await ui.render(undefined);
  await ui.render(checker);
  assert.match(ui.text(), /處理中/);
  await act(async () => { release(problem(503, "QUOTE_PERSISTENCE_UNAVAILABLE")); });
  assert.match(ui.text(), /結果未知/);
  assert.equal(ui.calls.length, 2);
  await ui.click("查詢原筆");
  assert.ok(!ui.button("核准此版"));
  await ui.click("查詢原筆");
  assert.match(ui.text(), /有核准紀錄/);
  assert.deepEqual(ui.paths(), ["GET " + url, "POST " + url + "/decisions", "GET " + url, "GET " + url]);
});

for (const [name, reply] of [
  ["network failure", () => { throw new Error("PROVIDER_PRIVATE"); }],
  ["broken JSON", () => new Response("{")], ["wrong digest", () => written("awaiting_customer", { digest: "b".repeat(64) })],
  ["wrong terms", () => written("awaiting_customer", { number: 3 })],
  ["wrong aggregate", () => written("awaiting_customer", { version: 6 })],
]) {
  test(name + " after submission cannot infer approval or resubmit", async t => {
    const ui = await mount(t, checker, internal(), reply, internal());
    await ui.click("讀取最新報價");
    await ui.click("核准此版");
    assert.match(ui.text(), /結果未知/);
    assert.doesNotMatch(ui.text(), /PROVIDER_PRIVATE|待客戶決定/);
    await ui.click("查詢原筆");
    assert.ok(!ui.button("核准此版"));
    assert.deepEqual(ui.paths(), ["GET " + url, "POST " + url + "/decisions", "GET " + url]);
  });
}

for (const status of [409, 412]) {
  test(status + " blocks stale evidence and compares only after explicit current read", async t => {
    const ui = await mount(t, checker, internal(), problem(status, "QUOTE_DECISION_INVALID"),
      internal({ version: 5, number: 3, digest: "b".repeat(64) }));
    await ui.click("讀取最新報價");
    await ui.click("核准此版");
    assert.match(ui.text(), /重新檢視/);
    assert.equal(ui.calls.length, 2);
    await ui.click("查詢原筆");
    await ui.click("比較差異");
    assert.match(ui.text(), /原條件摘要 a+.*最新摘要 b+/);
    assert.ok(!ui.button("核准此版"));
    assert.deepEqual(ui.paths(), ["GET " + url, "POST " + url + "/decisions", "GET " + url]);
  });
}

test("a different authorized fetcher cannot inherit even a late internal read", async t => {
  let resolve;
  const ui = await mount(t, checker, internal({ reason: "PRIVATE-A", review: "approve" }),
    () => new Promise(done => { resolve = done; }));
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /PRIVATE-A/);
  await ui.render(checker, { fetcher: async () => internal() });
  assert.doesNotMatch(ui.text(), /PRIVATE-A/);
  await ui.render(checker);
  await ui.click("讀取最新報價");
  await ui.render(checker, { fetcher: async () => internal() });
  await act(async () => resolve(internal({ review: "approve", reason: "PRIVATE-LATE" })));
  assert.doesNotMatch(ui.text(), /PRIVATE/);
});

test("grant loss while a receipt is pending never exposes the late response", async t => {
  let resolve;
  const ui = await mount(t, adapter, () => new Promise(done => { resolve = done; }));
  await ui.render(adapter, { onLocateOriginal() {} });
  await ui.click("核對並登錄回執");
  await ui.render({ ...adapter, allowed_actions: [] });
  await act(async () => resolve(written("accepted")));
  assert.doesNotMatch(ui.text(), /接受回執|1200|狀態版 5/);
  assert.equal(ui.posts().length, 1);
});

// In-process DEV-4 FastAPI TestClient + DEV-3 SQLite, with only synthetic identities and originals.
// A human review and provider observations are issued independently of browser-supplied references.
const driver = String.raw`
import json, sys
from pathlib import Path
from tempfile import TemporaryDirectory
from test_ux5_quote_http import isolated_app, SyntheticAuthenticator, TestClient
from test_ux5_quote_commands import (
    Sources, open_commands, counts, START, END, SALES, CHECKER, OPS, ADAPTER,
    QUOTE, VerifiedReview, VerifiedReceipt,
)
auth = SyntheticAuthenticator()
auth._principals = {"sales": SALES, "checker": CHECKER, "ops": OPS, "adapter": ADAPTER}
sources = Sources()
with TemporaryDirectory() as tmp:
    path = Path(tmp) / "test.sqlite3"
    service = open_commands(path, sources)
    with TestClient(isolated_app(auth, service)) as client:
        print(json.dumps(str(QUOTE)))
        for line in sys.stdin:
            r = json.loads(line)
            if r["expired"]:
                sources.now = END
            response = client.request(r["method"], r["path"], headers=r["headers"], content=r.get("body"))
            body = response.json()
            if response.is_success and r["method"] == "POST":
                q = service.get(SALES, QUOTE)
                if q.review is None:
                    for action in ("approve", "return", "withdraw"):
                        sources.reviews[action] = VerifiedReview(
                            quote_digest=q.snapshot.digest, actor_id=str(CHECKER.actor_id), action=action,
                            authority_ref="synthetic-band", evidence_id=action, decided_at=START, reason="請核對容量")
                if q.review and q.review.action == "approve":
                    for outcome in ("delivered", "accepted", "unknown", "rejected"):
                        sources.receipts[outcome] = VerifiedReceipt(
                            tenant_id=q.snapshot.tenant_id, customer_id=q.snapshot.customer_id,
                            quote_digest=q.snapshot.digest, approval_id=q.review.evidence_id,
                            evidence_id=outcome, outcome=outcome, occurred_at=START)
            print(json.dumps(dict(body=body, status=response.status_code, headers=dict(response.headers),
                                  counts=counts(path))))
`;

test("actual HTTP: return → revision → independent approval → preview → duplicate → unknown → acceptance → expiry", async t => {
  const repo = new URL("../../", admin);
  const child = spawn("python3", ["-u", "-c", driver], {
    cwd: repo, stdio: ["pipe", "pipe", "inherit"],
    env: { ...process.env, PYTHONPATH: [repo, new URL("apps/api/src/", repo), new URL(".", import.meta.url)]
      .map(path => fileURLToPath(path)).join(delimiter) },
  });
  const exit = once(child, "exit");
  t.after(async () => { child.stdin.end(); assert.equal((await exit)[0], 0); });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  async function receive() {
    const line = await lines.next();
    assert.ok(!line.done, "pricing TestClient stopped");
    return JSON.parse(line.value);
  }
  const quote_id = await receive();
  const ui = await mount(t);
  let expired = false, pending;
  const calls = [], located = [], viewed = [];
  const actors = {};
  for (const actor of ["sales", "checker", "adapter", "ops"]) {
    actors[actor] = (path, init) => {
      const headers = Object.fromEntries(new Headers(init.headers));
      assert.ok(!headers.authorization && !headers["x-tenant-id"] && !headers["x-role"]);
      const call = { path, headers, method: init.method, body: init.body };
      calls.push(call);
      child.stdin.write(JSON.stringify({ ...call, headers: { ...headers, authorization: actor }, expired }) + "\n");
      pending = receive().then(reply => {
        call.reply = reply;
        return Response.json(reply.body, reply);
      });
      return pending;
    };
  }
  const present = (actor, source) => ui.render({ ...source, quote_id, scope: actor }, {
    fetcher: actors[actor], onLocateOriginal: key => located.push(key), onViewApplication: key => viewed.push(key),
  });
  async function send(name, status, count, commands = count) {
    const before = calls.length;
    const button = ui.button(name);
    assert.ok(button && !button.disabled, name + " " + ui.text());
    await act(async () => { button.click(); await pending; });
    assert.equal(calls.length, before + 1);
    const { reply } = calls.at(-1);
    assert.equal(reply.status, status);
    assert.deepEqual(reply.counts, [1, count, commands, count, count]); // head, history, commands, audit, outbox
    return { ...reply.body, etag: reply.headers.etag };
  }
  const first = { ...terms, quote_id, version: 1 };
  const second = { ...terms, quote_id, fixed_price: { amount: "1350.00", currency: "TWD" } };
  const sales = { actor_type: "human", policy: "approved", allowed_actions: ["read_quote", "create_quote", "revise_quote"] };
  await present("sales", { ...sales, work: { operation: "create_quote", opportunity_id: "opportunity",
    terms_ref: "terms-1", document: first } });
  const draft = await send("建立固定報價", 201, 1);
  assert.equal(draft.status, "pending_approval");
  await present("checker", { ...checker, current: draft, work: { ...work, action: "return", evidence_id: "return",
    document: first, digest: draft.digest, reason: "請核對容量" } });
  await send("讀取最新報價", 200, 1);
  const returned = await send("退回修訂", 200, 2);
  assert.equal(returned.status, "returned");
  await present("sales", { ...sales, current: returned,
    work: { operation: "revise_quote", terms_ref: "terms-2", document: second } });
  await send("讀取最新報價", 200, 2);
  assert.match(ui.text(), /請核對容量/);
  const revised = await send("建立修訂版", 200, 3);
  assert.notEqual(revised.digest, draft.digest);
  assert.equal(revised.number, 2);
  await present("checker", { ...checker, current: revised, work: { ...work, document: second,
    digest: revised.digest, evidence_id: "approve" } });
  await send("讀取最新報價", 200, 3);
  const approved = await send("核准此版", 200, 4);
  await present("ops", { ...operator, current: approved });
  await send("預覽對客報價", 200, 4);
  assert.match(ui.text(), /1350.00 TWD/);
  assert.doesNotMatch(ui.text(), /核對容量|synthetic-band/);
  const receipt = (current, evidence_id) => present("adapter", { ...adapter, current,
    work: { ...adapter.work, digest: revised.digest, document: second, evidence_id } });
  await receipt(approved, "delivered");
  const delivered = await send("核對並登錄回執", 200, 5);
  // A later signed-in session receives the same provider original. The following lookup and
  // new observation keep this second fetcher, scope and aggregate ETag.
  actors.adapter = actors.adapter.bind(null);
  await receipt(delivered, "delivered");
  const duplicate = await send("核對並登錄回執", 200, 5, 6);
  assert.deepEqual(duplicate, delivered);
  assert.equal(calls.at(-1).reply.headers["idempotency-replayed"], "false");
  assert.ok(!ui.button("核對並登錄回執"));
  await ui.click("查詢原筆");
  assert.deepEqual(located, [quote_id]);
  await receipt(delivered, "unknown");
  const unknown = await send("核對並登錄回執", 200, 6, 7);
  assert.match(ui.text(), /回執未知/);
  assert.ok(!ui.button("讀取最新報價"));
  await ui.click("查詢原筆");
  assert.deepEqual(located, [quote_id, quote_id]);
  await present("sales", { ...sales, current: unknown });
  await send("讀取最新報價", 200, 6, 7);
  assert.match(ui.text(), /回執未知/);
  assert.match(ui.text(), /已送達 → 回執未知/);
  await receipt(unknown, "accepted");
  const accepted = await send("核對並登錄回執", 200, 7, 8);
  assert.equal(accepted.digest, approved.digest);
  assert.equal(accepted.status, "accepted");
  assert.equal(accepted.number, 2);
  assert.equal(accepted.version, 7);
  assert.ok(!ui.button("查看申辦"));
  await present("ops", { ...operator, current: accepted });
  const unavailable = await send("預覽對客報價", 409, 7, 8);
  assert.equal(unavailable.code, "QUOTE_PREVIEW_UNAVAILABLE");
  assert.ok(!ui.button("讀取最新報價") && !ui.button("查看申辦"));
  await ui.click("查詢原筆");
  assert.deepEqual(located, [quote_id, quote_id, quote_id]);
  await present("ops", { ...operator, current: accepted });
  assert.ok(!ui.button("查看申辦"));
  assert.equal((await send("重查接受證據", 200, 7, 8)).accepted, true);
  assert.match(ui.text(), /同版接受證據有效，待 UC-04 重驗/);
  // Nothing was applied for on this case, so there is nothing to open.
  assert.match(ui.text(), /尚待確認 · 申辦/);
  assert.ok(!ui.button("查看申辦"));
  expired = true;
  assert.equal((await send("重查接受證據", 200, 7, 8)).accepted, false);
  assert.ok(!ui.button("查看申辦"));
  assert.match(ui.text(), /沒有有效的同版接受證據 · 報價已過期/);
  assert.deepEqual(viewed, []);
  await receipt(accepted, "rejected");
  await send("核對並登錄回執", 409, 7, 8);
  assert.match(ui.text(), /重新檢視/);
  const posts = calls.filter(c => c.method === "POST");
  const gets = calls.filter(c => c.method === "GET");
  const base = "/api/v1/pricing/quotes/" + quote_id;
  assert.equal(calls.length, 17);
  assert.ok(calls.every(c => c.path.startsWith(base)));
  assert.deepEqual(gets.map(c => c.path.slice(base.length)), ["", "", "", "/preview", "", "/preview", "/acceptance", "/acceptance"]);
  assert.deepEqual(gets.map(c => c.headers["if-match"]), [undefined, undefined, undefined, undefined, undefined, undefined, '"7"', '"7"']);
  assert.ok(gets.every(c => !c.body && !c.headers["idempotency-key"]));
  assert.deepEqual(posts.map(c => c.headers["if-match"]), ['"0"', '"1"', '"2"', '"3"', '"4"', '"5"', '"5"', '"6"', '"7"']);
  assert.equal(new Set(posts.map(c => c.headers["idempotency-key"])).size, 9);
  assert.deepEqual(posts.map(c => JSON.parse(c.body)), [
    { opportunity_id: "opportunity", terms_ref: "terms-1" }, { evidence_id: "return" }, { terms_ref: "terms-2" },
    { evidence_id: "approve" }, { evidence_id: "delivered" }, { evidence_id: "delivered" },
    { evidence_id: "unknown" }, { evidence_id: "accepted" }, { evidence_id: "rejected" },
  ]);
});

test("withdrawal requires the same approved snapshot and a reason, then locks the old work", async t => {
  const ui = await mount(t, { ...checker, work: { ...work, action: "withdraw", reason: "容量不足" } },
    internal({ review: "approve" }), written("withdrawn"), internal({ version: 5, review: "approve", withdrawn: true }));
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /容量不足/);
  await ui.click("撤回此版");
  assert.match(ui.text(), /報價已撤回/);
  await ui.click("查詢原筆");
  assert.ok(!ui.button("撤回此版"));
  assert.ok(!ui.button("查看申辦"));
  assert.doesNotMatch(ui.text(), /他人已修改/);
  assert.deepEqual(ui.paths(), ["GET " + url, "POST " + url + "/decisions", "GET " + url]);
  assert.deepEqual(ui.posts()[0].body, { evidence_id: "review" });
});

for (const [status, message] of [
  ["rejected", /客戶已拒絕/], ["conflict", /決定衝突/], ["unknown", /回執未知/],
]) {
  test("service-only receipt: " + status + " keeps original contract, never opens an application", async t => {
    const ui = await mount(t, adapter, written(status));
    assert.ok(!ui.button("核對並登錄回執"));
    const inspected = [];
    await ui.render(adapter, { onLocateOriginal: key => inspected.push(key) });
    assert.equal(ui.main.querySelector("input,select"), null);
    await ui.click("核對並登錄回執");
    assert.match(ui.text(), message);
    assert.match(ui.text(), /不改原契約/);
    assert.ok(!ui.button("查看申辦"));
    await ui.click("查詢原筆");
    assert.deepEqual(inspected, [id]);
    assert.deepEqual(ui.paths(), ["POST " + url + "/receipts"]);
    assert.deepEqual(ui.calls[0].body, { evidence_id: "original" });
  });
}

test("a replay of earlier consent does not say that approval is current", async t => {
  const ui = await mount(t, adapter, written("accepted", {}, true));
  await ui.render(adapter, { onLocateOriginal() {} });
  await ui.click("核對並登錄回執");
  assert.match(ui.text(), /原命令重播.*非當前狀態/);
  assert.ok(!ui.button("查看申辦"));
  assert.equal(ui.calls.length, 1);
});

test("403 on decision and 404 on readback clear the old snapshot and suppress commands", async t => {
  const ui = await mount(t, checker, internal(), problem(403, "QUOTE_MAKER_CANNOT_REVIEW"), problem(404, "QUOTE_NOT_FOUND"));
  await ui.click("讀取最新報價");
  await ui.click("核准此版");
  assert.match(ui.text(), /無權/);
  assert.doesNotMatch(ui.text(), /aaaaa|1200|PROVIDER_PRIVATE/);
  await ui.click("查詢原筆");
  assert.match(ui.text(), /查無報價/);
  assert.doesNotMatch(ui.text(), /aaaaa|1200|PROVIDER_PRIVATE/);
  assert.deepEqual(ui.paths(), ["GET " + url, "POST " + url + "/decisions", "GET " + url]);
});

test("temporary read outage retains only the last successful summary and disables approvals", async t => {
  const ui = await mount(t, checker, internal(), problem(503, "QUOTE_AUTHORITY_UNAVAILABLE"), problem(403, "QUOTE_ACCESS_DENIED"));
  await ui.click("讀取最新報價");
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /舊資料.*狀態版 4/);
  assert.ok(!ui.button("核准此版"));
  await ui.click("讀取最新報價");
  assert.doesNotMatch(ui.text(), /舊資料|條件版 2|1200/);
  assert.equal(ui.calls.length, 3);
});

test("denied read keeps the original hidden through a delayed denial and outage until a successful latest read", async t => {
  let release;
  const ui = await mount(t, checker, problem(403, "QUOTE_ACCESS_DENIED"),
    () => new Promise(resolve => { release = resolve; }),
    problem(503, "QUOTE_AUTHORITY_UNAVAILABLE"), internal({ version: 3 }), internal());
  function hidden() {
    assert.doesNotMatch(ui.text(), /工作來源|狀態版 4|每月服務檢視|1200\.00 TWD/);
    assert.ok(!ui.main.querySelector('[aria-label="待核對原件"]'));
    assert.ok(!ui.button("核准此版"));
  }
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /無權/);
  hidden();
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /正在核對報價/);
  hidden();
  await act(async () => release(problem(403, "QUOTE_ACCESS_DENIED")));
  assert.match(ui.text(), /無權/);
  hidden();
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /權威來源/);
  hidden();
  await ui.render(undefined);
  await ui.render(checker);
  hidden();
  await changeVersion(ui, "3");
  await ui.click("查閱歷史版");
  assert.match(ui.text(), /歷史版本.*狀態版 3/);
  hidden();
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /工作來源.*狀態版 4.*每月服務檢視.*1200\.00 TWD/);
  assert.ok(ui.button("核准此版"));
  assert.deepEqual(ui.paths(), ["GET " + url, "GET " + url, "GET " + url, "GET " + url + "?version=3", "GET " + url]);
});

test("denied read arriving after a same-case remount clears the visible internal record too", async t => {
  let release;
  const ui = await mount(t, checker, () => new Promise(resolve => { release = resolve; }),
    internal({ review: "approve", reason: "PRIVATE-REVIEW" }), internal());
  await ui.click("讀取最新報價");
  await ui.render(undefined);
  await ui.render(checker);
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /PRIVATE-REVIEW/);
  await act(async () => release(problem(403, "QUOTE_ACCESS_DENIED")));
  assert.match(ui.text(), /無權/);
  assert.doesNotMatch(ui.text(), /PRIVATE-REVIEW|工作來源|條件版 2|1200\.00 TWD/);
  await ui.click("讀取最新報價");
  assert.ok(ui.button("核准此版"));
  assert.equal(ui.posts().length, 0);
});

test("pre-dispatch 503 distinguishes missing authority from an uncertain write", async t => {
  const ui = await mount(t, checker, internal(), problem(503, "QUOTE_AUTHORITY_UNAVAILABLE"));
  await ui.click("讀取最新報價");
  await ui.click("核准此版");
  assert.match(ui.text(), /權威來源/);
  assert.doesNotMatch(ui.text(), /結果未知/);
  assert.ok(!ui.button("核准此版"));
  assert.equal(ui.posts().length, 1);
});

test("request and recheck reject cross-quote, forged ETag, invalid number and non-boolean evidence", async t => {
  const other = id.replace(/13$/, "14");
  const ui = await mount(t, checker, internal({ quote_id: other }), internal({}, '"2"'),
    internal({ number: 5 }), internal({ version: 0 }), internal({ digest: "wrong" }),
    ...[[{ quote_id: other }], [{}, '"2"'], [{ accepted: "true" }], [{ status: "rejected" }], [{ status: "invented" }],
      [{ application_id: "application" }], [{ accepted: false, status: "unknown", application_id: application }],
    ].map(([change, tag = '"4"']) => Response.json({ quote_id: id, version: 4, accepted: true, status: "accepted", ...change },
      { headers: { ETag: tag } })));
  for (let i = 0; i < 5; i++) {
    await ui.click("讀取最新報價");
    assert.match(ui.text(), /回應不符/);
    assert.ok(!ui.button("核准此版"));
  }
  await ui.render(operator, { onViewApplication() {} });
  for (let i = 0; i < 7; i++) {
    await ui.click("重查接受證據");
    assert.match(ui.text(), /回應不符/);
    assert.ok(!ui.button("查看申辦"));
  }
  assert.equal(ui.calls.length, 12);
  assert.equal(ui.posts().length, 0);
});

const creation = { scope: "synthetic-sales", quote_id: id, actor_type: "human", policy: "approved",
  allowed_actions: ["read_quote", "create_quote"],
  work: { operation: "create_quote", opportunity_id: "opportunity", terms_ref: "terms-1", document: { ...terms, version: 1 } } };

test("reading a quote that does not exist yet still lets the original be created", async t => {
  const ui = await mount(t, creation, problem(404, "QUOTE_NOT_FOUND"), written("pending_approval", { number: 1, version: 1 }));
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /此案尚未建立報價/);
  assert.doesNotMatch(ui.text(), /無權|參考代碼/);
  await ui.click("建立固定報價");
  assert.match(ui.text(), /待核准/);
  assert.equal(ui.posts().length, 1);
});

test("a real denial stays until the server issues the case again, and is asked again then", async t => {
  const ui = await mount(t, creation, problem(403, "QUOTE_ACCESS_DENIED"), problem(403, "QUOTE_ACCESS_DENIED"));
  await ui.render(creation, { confirmed: "t1" });
  await ui.click("讀取最新報價");
  await ui.render(null);
  await ui.render(creation, { confirmed: "t1" });
  assert.match(ui.text(), /無權操作/);
  assert.ok(!ui.button("建立固定報價"));
  await ui.render(creation, { confirmed: "t2" });
  assert.ok(ui.button("建立固定報價"));
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /無權操作/);
  assert.ok(!ui.button("建立固定報價"));
  assert.equal(ui.posts().length, 0);
});

test("a definite refusal may be tried again after a newer reading, an unknown write never", async t => {
  for (const [reply, again] of [[problem(409, "QUOTE_PLAN_BLOCKED"), true], [problem(412, "STALE_AGGREGATE_VERSION"), true],
    [problem(503, "QUOTE_PERSISTENCE_UNAVAILABLE"), false], [() => { throw Error("timeout"); }, false]]) {
    await t.test(String(again) + (reply.status ?? "timeout"), async t => {
      const ui = await mount(t, creation, reply, written("pending_approval", { number: 1, version: 1 }));
      const props = { onLocateOriginal() {} };
      await ui.render(creation, { ...props, confirmed: "t1" });
      await ui.click("建立固定報價");
      assert.ok(!ui.button("建立固定報價"));
      await ui.render(null);
      await ui.render(creation, { ...props, confirmed: "t1" });
      assert.ok(!ui.button("建立固定報價"));  // the same reading proves nothing new
      await ui.render(creation, { ...props, confirmed: "t2" });
      assert.equal(!!ui.button("建立固定報價"), again);
      if (!again) return assert.equal(ui.posts().length, 1);
      await ui.click("建立固定報價");
      assert.equal(ui.posts().length, 2);
      assert.notEqual(ui.posts()[0].headers["idempotency-key"], ui.posts()[1].headers["idempotency-key"]);
    });
  }
});

test("lost capacity never reads as a missing consent, and an unverified application is never linked", async t => {
  const reply = changes => Response.json({ quote_id: id, version: 4, accepted: true, status: "accepted", ...changes },
    { headers: { ETag: head.etag } });
  const ui = await mount(t, operator,
    reply({ blocked: "capacity_insufficient", application_id: application, application_conditions: ["signature"] }),
    reply({ application_conditions: ["unknown"], contract_impact: "verify_before_action" }));
  const viewed = [];
  await ui.render(operator, { onViewApplication: key => viewed.push(key) });
  await ui.click("重查接受證據");
  assert.match(ui.text(), /同版接受證據有效.*客戶已同意，但目前無法承接 · 方案容量不足/);
  await ui.click("查看申辦");
  assert.deepEqual(viewed, [application]);
  await ui.click("重查接受證據");
  assert.match(ui.text(), /尚未核對到條件相符的申辦，不提供連結。同意仍保留/);
  assert.ok(!ui.button("查看申辦"));
});

test("a withdrawal the server holds back is explained and cannot be sent", async t => {
  const ui = await mount(t, { ...checker, work: { ...work, action: "withdraw", reason: "客戶取消", hold: "contract_exists" } },
    internal({ review: "approve", receipts: ["accepted"] }));
  await ui.click("讀取最新報價");
  assert.match(ui.text(), /正式契約已存在，變更、終止或退款請走 UC-04／UC-16/);
  assert.ok(!ui.button("撤回此版"));
});

test("known unavailable authority: explicit recovery requires exact latest read and keeps original request", async t => {
  const ui = await mount(t, checker, internal(), problem(503, "QUOTE_AUTHORITY_UNAVAILABLE"),
    internal(), written("awaiting_customer"));
  await ui.click("讀取最新報價");
  await ui.click("核准此版");
  assert.ok(!ui.button("核准此版"));
  await ui.click("查詢原筆");
  assert.equal(ui.posts().length, 1);
  await ui.click("核准此版");
  assert.deepEqual(ui.posts()[0], ui.posts()[1]);
  assert.equal(ui.confirmations.length, 2);
  assert.match(ui.text(), /待客戶決定/);
});

for (const [field, change] of [
  ["amount", copy => { copy.document.fixed_price.amount = "9999.00"; }],
  ["reason", copy => { copy.reason = "改以新容量核決"; }],
  ["withdrawal condition", copy => { copy.document.withdrawal_condition = "須書面撤回"; }],
]) {
  test("503 recovery refuses a changed " + field + " despite identical head, digest and evidence", async t => {
    const original = structuredClone({ ...work, reason: "容量已核對" });
    const ui = await mount(t, { ...checker, work: original }, internal(), problem(503, "QUOTE_AUTHORITY_UNAVAILABLE"),
      internal(), internal(), written("awaiting_customer"));
    await ui.click("讀取最新報價");
    await ui.click("核准此版");
    const changed = field === "withdrawal condition" ? original : structuredClone(original);
    change(changed);
    await ui.render({ ...checker, work: changed });
    await ui.click("查詢原筆");
    assert.ok(!ui.button("核准此版"));
    assert.doesNotMatch(ui.text(), /沿用原命令|9999\.00|改以新容量核決|須書面撤回/);
    assert.equal(ui.confirmations.length, 1);
    assert.equal(ui.posts().length, 1);
    const restored = { ...work, reason: "容量已核對", document: { ...terms, fixed_price: { currency: "TWD", amount: "1200.00" } } };
    await ui.render({ ...checker, work: restored });
    assert.ok(!ui.button("核准此版"));
    await ui.click("查詢原筆");
    await ui.click("核准此版");
    assert.equal(ui.confirmations.length, 2);
    assert.equal(ui.confirmations[0], ui.confirmations[1]);
    assert.equal(ui.posts().length, 2);
    assert.deepEqual(ui.posts()[0], ui.posts()[1]);
    assert.deepEqual(ui.posts()[1].body, { evidence_id: "review" });
  });
}

test("503 recovery rechecks nested terms at the click even if the host mutated them without rendering", async t => {
  const source = structuredClone(checker);
  const ui = await mount(t, source, internal(), problem(503, "QUOTE_AUTHORITY_UNAVAILABLE"), internal());
  await ui.click("讀取最新報價");
  await ui.click("核准此版");
  await ui.click("查詢原筆");
  source.work.document.fixed_price.amount = "9999.00";
  await ui.click("核准此版");
  assert.equal(ui.confirmations.length, 1);
  assert.equal(ui.posts().length, 1);
  assert.ok(!ui.button("核准此版"));
});

test("same-version duplicate receipt permits a fresh original once and keeps both old references closed", async t => {
  const located = [];
  const props = { onLocateOriginal: key => located.push(key) };
  const fresh = { ...adapter, work: { ...adapter.work, evidence_id: "new-accepted" } };
  const ui = await mount(t, adapter, written("awaiting_customer", { version: 4 }), written("accepted"));
  await ui.render(adapter, props);
  await ui.click("核對並登錄回執");
  assert.match(ui.text(), /狀態版 4.*待客戶決定/);
  await ui.click("查詢原筆");
  assert.deepEqual(located, [id]);
  await ui.render(adapter, props);
  assert.ok(!ui.button("核對並登錄回執"));
  await ui.render({ ...fresh, work: { ...fresh.work, document: { ...terms, service_scope: "另一份服務" } } }, props);
  assert.ok(!ui.button("核對並登錄回執"));
  await ui.render(fresh, props);
  assert.equal(ui.posts().length, 1);
  const submit = ui.button("核對並登錄回執");
  assert.ok(submit && !submit.disabled);
  await act(async () => { submit.click(); submit.click(); });
  assert.match(ui.text(), /收到接受回執/);
  const updated = { ...head, version: 5, etag: '"5"' };
  for (const source of [fresh, adapter, { ...adapter, current: updated }, { ...fresh, current: updated }]) {
    await ui.render(undefined);
    await ui.render(source, props);
    assert.ok(!ui.button("核對並登錄回執"));
  }
  assert.equal(ui.confirmations.length, 2);
  assert.deepEqual(ui.paths(), Array(2).fill("POST " + url + "/receipts"));
  assert.deepEqual(ui.posts().map(c => c.body), [{ evidence_id: "original" }, { evidence_id: "new-accepted" }]);
  assert.deepEqual(ui.posts().map(c => c.headers["if-match"]), ['"4"', '"4"']);
  assert.notEqual(ui.posts()[0].headers["idempotency-key"], ui.posts()[1].headers["idempotency-key"]);
});

test("same-version duplicate receipts cannot be resubmitted by alternating earlier originals", async t => {
  const props = { onLocateOriginal() {} };
  const second = { ...adapter, work: { ...adapter.work, evidence_id: "previously-delivered" } };
  const ui = await mount(t, adapter, written("awaiting_customer", { version: 4 }), written("awaiting_customer", { version: 4 }));
  for (const source of [adapter, second]) {
    await ui.render(source, props);
    await ui.click("核對並登錄回執");
    await ui.click("查詢原筆");
  }
  await ui.render(adapter, props);
  assert.ok(!ui.button("核對並登錄回執"));
  assert.equal(ui.posts().length, 2);
});

test("same-version duplicate cannot unlock a new receipt if its terms change before confirmation", async t => {
  const props = { onLocateOriginal() {} };
  const fresh = structuredClone(adapter);
  fresh.work.evidence_id = "new-accepted";
  const ui = await mount(t, adapter, written("awaiting_customer", { version: 4 }));
  await ui.render(adapter, props);
  await ui.click("核對並登錄回執");
  await ui.click("查詢原筆");
  await ui.render(fresh, props);
  fresh.work.document.fixed_price.amount = "9999.00";
  await ui.click("核對並登錄回執");
  assert.equal(ui.confirmations.length, 1);
  assert.equal(ui.posts().length, 1);
  assert.ok(!ui.button("核對並登錄回執"));
});

for (const [name, reply] of [
  ["uncertain write", problem(503, "QUOTE_PERSISTENCE_UNAVAILABLE")],
  ["unresolved outcome", written("unknown", { version: 4 })],
  ["stale head", written("awaiting_customer")],
  ["replay", written("awaiting_customer", { version: 4 }, true)],
  ["expired", written("expired", { version: 4 })],
]) {
  test("receipt switch during pending and after " + name + " cannot dispatch a second request", async t => {
    let release;
    const props = { onLocateOriginal() {} };
    const fresh = { ...adapter, work: { ...adapter.work, evidence_id: "new-accepted" } };
    const ui = await mount(t, adapter, () => new Promise(resolve => { release = resolve; }));
    await ui.render(adapter, props);
    await ui.click("核對並登錄回執");
    await ui.render(fresh, props);
    assert.match(ui.text(), /處理中/);
    assert.ok(!ui.button("核對並登錄回執"));
    await act(async () => release(reply));
    await ui.click("查詢原筆");
    for (const source of [adapter, fresh]) {
      await ui.render(source, props);
      assert.ok(!ui.button("核對並登錄回執"));
    }
    assert.equal(ui.confirmations.length, 1);
    assert.equal(ui.posts().length, 1);
  });
}

test("a different decision in a successful response needs verification, never infers consent", async t => {
  const ui = await mount(t, checker, internal(), written("accepted"));
  await ui.click("讀取最新報價");
  await ui.click("核准此版");
  assert.match(ui.text(), /結果未知/);
  assert.doesNotMatch(ui.text(), /收到接受回執/);
  assert.equal(ui.posts().length, 1);
});

test("latest version cannot regress to re-enable a stale grant, even after a historical read", async t => {
  const ui = await mount(t, checker, internal({ version: 5, review: "approve" }),
    internal({ version: 3 }), internal());
  await ui.click("讀取最新報價");
  await changeVersion(ui, "3");
  await ui.click("查閱歷史版");
  await ui.click("讀取最新報價");
  assert.ok(!ui.button("核准此版"));
  assert.match(ui.text(), /重新檢視/);
  assert.equal(ui.posts().length, 0);
});

test("S13.3 sends only the pinned digest after customer preview and never resends", async t => {
  const sender = { ...checker, customer_id: "member-1", allowed_actions: ["preview_quote", "send_quote"],
    work: { operation: "send_quote", document: terms, digest: head.digest } };
  const ui = await mount(t, sender, Response.json({ ...terms, customer_id: "member-1" }), written("delivery_requested"));
  await ui.render(sender, { onLocateOriginal() {} });
  assert.ok(!ui.button("送出此版報價"));
  await ui.click("預覽對客報價");
  assert.match(ui.text(), /收件人 · member-1/);
  await ui.click("送出此版報價");
  assert.match(ui.confirmations.at(-1), /收件人 · member-1/);
  assert.deepEqual(ui.paths(), ["GET " + url + "/preview", "POST " + url + "/send"]);
  assert.deepEqual(ui.posts()[0].body, { digest: head.digest });
  assert.match(ui.text(), /待核對原回執/);
  assert.ok(!ui.button("送出此版報價"));
});

test("S13.3 refuses another recipient even for identical terms", async t => {
  const sender = { ...checker, customer_id: "member-1", allowed_actions: ["preview_quote", "send_quote"],
    work: { operation: "send_quote", document: terms, digest: head.digest } };
  const ui = await mount(t, sender, Response.json({ ...terms, customer_id: "member-2" }));
  await ui.render(sender, { onLocateOriginal() {} });
  await ui.click("預覽對客報價");
  assert.match(ui.text(), /收件人與原案不符/);
  assert.ok(!ui.button("送出此版報價"));
  assert.deepEqual(ui.posts(), []);
});

test("S13.3 keeps the decision, reason and old consent separate", async t => {
  const ui = await mount(t, checker, internal({ review: "approve", reason: "核定說明", status: "rejected",
    customer_reason: "暫無需求", receipts: ["rejected"], changes: ["amount"],
    clarifications: [{ version: 2, evidence_id: "original-2" }] }));
  await ui.click("讀取最新報價");
  if (process.env.PRICING_DOM) console.log("S13.3", ui.main.innerHTML);
  for (const label of ["暫無需求", "核定說明", "original-2", "不可移用", "修訂欄位 · 固定費用"]) assert.ok(ui.text().includes(label));
  assert.equal(ui.posts().length, 0);
});

for (const status of [409, 412]) test("S13.1 translates plan fields and stops after " + status, async t => {
  window.confirm = () => true;
  const main = document.querySelector("main");
  const root = createRoot(main);
  t.after(() => act(() => root.unmount()));
  const calls = [];
  const fetcher = async (path, init) => {
    calls.push({path, init});
    if (init.method === "POST") return status === 412 ? problem(412, "STALE_AGGREGATE_VERSION")
      : Response.json({code:"PLAN_CHANGE_INVALID", detail:"plan_incomplete: capacity_limit, PROVIDER_PRIVATE"}, {status});
    return Response.json({ plan_id: id, number: 1, version: 2, digest: head.digest, status: "effective", history: [],
      changes: ["fee", "capacity"],
      terms: { name: "合成服務", amount: "1200", currency: "TWD", capacity_limit: 4, capacity_unit: "戶",
        capacity_source_ref: "capacity-v1", service_scope: "研究說明", frequency: "每月",
        effective_from: "2027-01-01", valid_until: "2028-01-01",
        costs: [{source_ref:"cost-v1", amount:"100", currency:"TWD"}] } },
      { headers: { ETag: '"2"' } });
  };
  const source = { id, scope: "test", version: 2, operation: "suspend_service_plan", reference: "stop-1", summary: "超載",
    target: target(1, { digest: head.digest }) };
  await act(async () => root.render(createElement(compiled.ServicePlanWorkbench, { source, fetcher })));
  assert.equal(main.querySelectorAll("button").length, 1);
  await act(async () => main.querySelector("button").click());
  assert.match(main.textContent, /4 戶/);
  assert.match(main.textContent, /變更欄位 · 費用、容量/);
  if (process.env.PRICING_DOM) console.log("S13.1", main.innerHTML);
  await act(async () => main.querySelectorAll("button")[1].click());
  assert.match(main.textContent, /版本或條件已變更/);
  if (status === 409) assert.match(main.textContent, /方案尚缺必要資料 · 承接上限/);
  assert.doesNotMatch(main.textContent, /plan_incomplete|capacity_limit|PROVIDER_PRIVATE/);
  assert.deepEqual([...main.querySelectorAll("button")].map(b => b.textContent), ["查詢方案原件", "比較差異"]);
  assert.equal(calls[1].init.headers["If-Match"], '"2"');
  assert.deepEqual(JSON.parse(calls[1].init.body), {evidence_id:"stop-1"});
});

test("S13.1 clears costs on fetcher change and locks unknown writes through remount", async t => {
  const main = document.querySelector("main");
  const root = createRoot(main);
  t.after(() => act(() => root.unmount()));
  const source = { id, scope:"session", version:2, operation:"submit_service_plan", summary:"送審",
    target:target(1, {digest:head.digest}) };
  let writes = 0;
  const fetcher = async (_, init) => {
    if (init.method === "POST") { writes++; throw Error("timeout"); }
    return Response.json({plan_id:id, number:1, version:2, digest:head.digest, status:"draft", history:[],
      terms:{name:"私有成本"}}, {headers:{ETag:'"2"'}});
  };
  const render = f => act(async () => root.render(f ? createElement(compiled.ServicePlanWorkbench,{source,fetcher:f}) : null));
  const click = () => act(async () => main.querySelector("button").click());
  window.confirm = () => true;
  await render(fetcher);
  await click();
  assert.match(main.textContent,/私有成本/);
  await render(async () => problem(403,"PLAN_ACCESS_DENIED"));
  assert.doesNotMatch(main.textContent,/私有成本/);
  await render(fetcher);
  await click();
  await act(async () => { const b = main.querySelectorAll("button")[1]; b.click(); b.click(); });
  await render(null);
  await render(fetcher);
  await click();
  assert.equal(writes,1);
  assert.doesNotMatch(main.textContent,/送方案核准/);
});

test("S13.1 create survives GET 404, confirms impact and validates the receipt", async t => {
  const main = document.querySelector("main");
  const root = createRoot(main);
  t.after(() => act(() => root.unmount()));
  const source = {id, scope:"sales", version:0, operation:"create_service_plan", reference:"terms", summary:"服務甲",
    target:target(1)};
  const calls = [];
  const fetcher = async (_, init) => {
    calls.push(init);
    if (init.method !== "POST") return problem(404, "PLAN_NOT_FOUND");
    return Response.json({plan_id:id, digest:head.digest, status:"draft", number:1, version:1},
      {status:201, headers:{ETag:'"1"', "Idempotency-Replayed":"false"}});
  };
  const render = scope => act(async () => root.render(createElement(compiled.ServicePlanWorkbench,
    {source:{...source,scope},fetcher})));
  await render("  ");
  assert.equal(main.querySelector("button"), null);
  await render("sales");
  await act(async () => main.querySelector("button").click());
  const create = () => main.querySelector("footer button").click();
  window.confirm = () => false;
  await act(async () => create());
  assert.equal(calls.length,1);
  window.confirm = text => text.includes("服務甲");
  await act(async () => create());
  assert.match(main.textContent,/已登記/);
  assert.equal(calls[1].headers["If-Match"],'"0"');
  assert.ok(calls[1].headers["Idempotency-Key"]);
});

test("S13.1 shows each version with its own unit and hides a reading when it lapses", async t => {
  const main = document.querySelector("main");
  const root = createRoot(main);
  t.after(() => act(() => root.unmount()));
  const source = {id, scope:"session", version:5, summary:"目前沒有待處理的方案原件"};
  const plan = (unit, limit) => ({name:"合成服務", capacity_unit:unit, capacity_limit:limit, waitlist_rule:unit + "候補規則"});
  const asOf = "2027-01-01T00:00:00.000Z", until = "2027-01-01T00:00:00.300Z";
  const reply = (capacity, state = "capacity_insufficient") => Response.json({plan_id:id, number:2, version:5, digest:head.digest, status:"draft", history:[],
    as_of:asOf, terms:plan("小時", 100), selling:{number:1, status:state, terms:plan("位客戶", 3),
      capacity}}, {headers:{ETag:'"5"'}});
  const good = {committed:3, overloaded:false, next_available_on:null, observed_at:"2026-12-31T23:59:59Z", valid_until:until};
  const replies = [reply(good), reply({...good, valid_until:good.observed_at})];
  const fetcher = async () => replies.shift();
  await act(async () => root.render(createElement(compiled.ServicePlanWorkbench,{source,fetcher})));
  const read = () => act(async () => main.querySelector("button").click());
  const part = name => main.querySelector(`[aria-label="${name}"]`).textContent;
  await read();
  assert.match(part("修訂中版本"), /100 小時.*無此版的有效讀值.*小時候補規則/);
  assert.match(part("現行銷售版本"), /容量不足.*3 位客戶.*已承接3 位客戶.*位客戶候補規則/);
  assert.doesNotMatch(part("修訂中版本"), /位客戶/);
  await act(() => new Promise(resolve => setTimeout(resolve, 400)));
  assert.match(part("現行銷售版本"), /讀值已失效，請重新查詢/);
  assert.doesNotMatch(part("現行銷售版本"), /已承接3/);
  await read();  // a reading that could never have been valid is not accepted at all
  assert.ok(main.querySelector('[data-state="failed"]'));
  // The state came from the same reading, so "can take business" goes away with it.
  replies.push(reply(good, "effective"));
  await read();
  assert.match(part("現行銷售版本"), /第 1 版 · 可承接業務可選用/);
  await act(() => new Promise(resolve => setTimeout(resolve, 400)));
  assert.match(part("現行銷售版本"), /第 1 版 · 容量來源待確認無法確認有效價格與容量，不可提出新報價/);
  assert.doesNotMatch(part("現行銷售版本"), /業務可選用|· 可承接(?!日期)/);
});

for (const [operation, name, status] of [["suspend_service_plan", "暫停新承接", "suspended"],
  ["resume_service_plan", "恢復新承接", "effective"]]) {
  test("S13.1 " + operation + " confirms the version it names, not the newest draft", async t => {
    const main = document.querySelector("main");
    const root = createRoot(main);
    t.after(() => act(() => root.unmount()));
    const sold = target(1, {digest:"b".repeat(64), amount:"36000.00"}), asked = [];
    window.confirm = text => { asked.push(text); return true; };
    const source = {id, scope:operation, version:4, operation, reference:"control", summary:name, target:sold};
    const plan = amount => ({name:"合成服務", amount, currency:"TWD", effective_from:"2027-01-01", valid_until:"2028-01-01"});
    // The second answer is about the draft. Nobody confirmed that one.
    const answers = [{number:1, digest:sold.digest}, {number:2, digest:head.digest}];
    const fetcher = async (_, init) => init.method === "POST"
      ? Response.json({plan_id:id, version:5, status, ...answers.shift()},
        {headers:{ETag:'"5"', "Idempotency-Replayed":"false"}})
      : Response.json({plan_id:id, number:2, version:4, digest:head.digest, status:"draft", history:[], terms:plan("39000.00"),
        selling:{number:1, status:"effective", terms:plan("36000.00"),
          review:{actor_id:id, decided_at:"2026-12-31T00:00:00Z", reason:null}}}, {headers:{ETag:'"4"'}});
    for (const scope of ["first", "second"]) {
      await act(async () => root.render(createElement(compiled.ServicePlanWorkbench,{source:{...source, scope},fetcher})));
      await act(async () => main.querySelector("button").click());
      assert.match(main.querySelector('[aria-label="現行銷售版本"]').textContent, new RegExp("核定人 " + id));
      assert.match(main.textContent, /對象第 1 版 · 合成服務 · 36000\.00 TWD · 生效 2027-01-01/);
      await act(async () => main.querySelector("footer button").click());
      assert.match(asked.at(-1), /版本：狀態版 4 · 第 1 版（offer-1）\n金額：36000\.00 TWD\n有效日：2027-01-01/);
      assert.doesNotMatch(asked.at(-1), /39000/);
      assert.match(main.textContent, scope === "first" ? new RegExp("已登記，請查閱最新方案 · 第 1 版") : /結果未知/);
    }
  });
}

for (const invalid of [{delivery_requested:1}, {contract_impact:"invented"}, {period_conflict:{status:"break"}}]) {
  test("reject forged quote field " + Object.keys(invalid)[0], async t => {
    const ui = await mount(t, checker, internal(invalid));
    await ui.click("讀取最新報價");
    assert.match(ui.text(), /報價、版本或回應不符/);
    assert.ok(!ui.button("核准此版"));
  });
}

test("S13.1 keeps the prior summary on read failure and clears it on denial", async t => {
  const main = document.querySelector("main");
  const root = createRoot(main);
  t.after(() => act(() => root.unmount()));
  const source = {id, scope:"session", version:2, operation:"submit_service_plan", summary:"確認",
    target:target(1)};
  const replies = [
    Response.json({plan_id:id, number:1, version:2, digest:head.digest, status:"draft", history:[],
      terms:{name:"合成成本"}}, {headers:{ETag:'"2"'}}),
    problem(503,"PLAN_AUTHORITY_UNAVAILABLE"), problem(403,"PLAN_ACCESS_DENIED"),
  ];
  const fetcher = async () => replies.shift();
  await act(async () => root.render(createElement(compiled.ServicePlanWorkbench,{source,fetcher})));
  const read = () => act(async () => main.querySelector("button").click());
  await read();
  assert.ok(main.querySelector("footer button"));
  await read();
  assert.match(main.textContent,/合成成本/);
  assert.ok(main.querySelector('[data-state="failed"]'));
  assert.equal(main.querySelector("footer button"), null);
  await read();
  assert.doesNotMatch(main.textContent,/合成成本/);
  assert.ok(main.querySelector('[data-state="denied"]'));
});

for (const bad of ["replay", "digest", "status"]) {
  test("S13.1 invalid " + bad + " cannot confirm a write", async t => {
    const main = document.querySelector("main");
    const root = createRoot(main);
    t.after(() => act(() => root.unmount()));
    window.confirm = () => true;
    const source = {id, scope:"session", version:0, operation:"create_service_plan", reference:"draft", summary:"草案",
      target:target(1)};
    const fetcher = async () => Response.json({plan_id:id, number:1, version:1,
      digest:bad === "digest" ? "x" : head.digest, status:bad === "status" ? "invented" : "draft"},
      {status:201, headers:{ETag:'"1"', "Idempotency-Replayed":bad === "replay" ? "yes" : "false"}});
    await act(async () => root.render(createElement(compiled.ServicePlanWorkbench,{source,fetcher})));
    await act(async () => main.querySelector("footer button").click());
    assert.match(main.textContent,/結果未知/);
    assert.doesNotMatch(main.textContent,/已登記/);
    assert.equal(main.querySelector("footer button"), null);
  });
}

// The same cases from the formal admin entry, with the steward patch applied to a copy.
// A test that runs out of time stops its journey too, otherwise the runner waits for it until the job is cancelled.
const journey = (mode, signal) => new Promise((resolve, reject) => {
  const child = spawn(process.execPath, [fileURLToPath(new URL("ux5-workspace-browser.mjs", import.meta.url)), ...mode],
    { stdio: ["ignore", "inherit", "inherit"], signal });
  child.once("error", reject);
  child.once("close", resolve);
});

test("the assembled admin app walks every S13 state and command", { timeout: 300_000 }, async t => {
  assert.equal(await journey(["dom"], t.signal), 0);
});

const hosted = process.env.GITHUB_ACTIONS === "true" && process.env.RUNNER_ENVIRONMENT === "github-hosted";
test("Chrome shows and captures every S13 state at 1440 by 900",
  { timeout: 600_000, skip: hosted ? false : "needs a hosted runner with Chrome" }, async t => {
    // ci.yml keeps work-*.png, browser.json and receipt.json from each directory under ux5/pair.
    assert.equal(await journey(["chrome", process.env.RUNNER_TEMP + "/ux5/pair/pricing"], t.signal), 0);
  });

// The browser is replaced here. Its waits are the subject: Playwright need not settle a body after navigation.
async function pageStandIn() {
  const listeners = {}, visited = [], shown = { url: "", next: undefined };
  const { document: content } = new JSDOM('<main id="main"><section aria-label="定價工作區">定價工作區</section></main>').window;
  const main = content.querySelector("main"), workspace = main.firstChild;
  // Every question is answered from the page of that moment and in one step, as Playwright does. What it says about
  // an element stays true only until then: shown.next runs once, directly after the next answer.
  async function answer(what, find, read, limit = 1000) {
    for (let waited = 0; ; waited += 10) {
      const found = find(), value = found === undefined ? undefined : read(found);
      const next = shown.next;
      shown.next = undefined;
      next?.();
      if (value !== undefined) return value;
      if (waited >= limit) throw new Error("Timeout exceeded waiting for " + what);
      await new Promise(resolve => setTimeout(resolve, 10));
    }
  }
  function locator(what, all) {
    const one = read => answer(what, () => all()[0], read);
    const within = (name, pick) => locator(what + " " + name, () => all().flatMap(root => [...root.querySelectorAll("*")].filter(pick)));
    return { all,
      first: () => locator(what, () => all().slice(0, 1)), last: () => locator(what, () => all().slice(-1)),
      or: other => locator(what, () => [...content.querySelectorAll("*")].filter(node => all().includes(node) || other.all().includes(node))),
      getByRole: (role, { name, disabled }) => within(role + " " + name, node => node.matches(role) && node.textContent === name
        && (disabled === undefined || node.disabled === disabled)),
      getByText: text => within(text, node => !node.children.length && text.test(node.textContent)),
      count: () => answer(what, () => all().length, count => count),
      innerText: () => one(node => node.textContent), isDisabled: () => one(node => node.disabled),
      click: () => one(node => node.click() ?? true),
      evaluate: run => one(node => { node.scrollIntoView = () => { shown.scrolled = node; }; run(node); return true; }),
      waitFor: ({ state } = {}) => answer(what, () => !all().length === (state === "detached") || undefined, done => done) };
  }
  const page = { on: (name, run) => { listeners[name] = run; }, setDefaultTimeout() {}, route: async () => {},
    goto: async url => { visited.push(url); }, url: () => shown.url,
    waitForURL: pattern => answer(pattern, () => pattern.test(shown.url) || undefined, done => done),
    screenshot: async () => { const png = Buffer.alloc(24); png.writeUInt32BE(1440, 16); png.writeUInt32BE(900, 20); return png; },
    locator: css => locator(css, () => [...content.querySelectorAll(css)]),
    getByText: text => locator("body", () => [content.body]).getByText(text) };
  const rows = [];
  const driver = await chromeDriver({ origin: "http://127.0.0.1" }, row => rows.push(row), "", {},
    async () => ({ newPage: async () => page }));
  const send = (path, json) => {
    const request = { method: () => "GET", url: () => "http://127.0.0.1" + path, headers: () => ({}), postData: () => null };
    listeners.request?.(request);
    return () => listeners.response({ request: () => request, url: request.url, status: () => 200, headers: () => ({}), json });
  };
  /** The address changes with the click. The screen for it comes when leave() runs. */
  function leaving() {
    workspace.innerHTML = '定價工作區<button>查看申辦</button><button disabled>核准此版</button>';
    workspace.firstElementChild.addEventListener("click", () => { shown.url = "http://127.0.0.1/admin/#/applications/a1"; });
    return () => { main.innerHTML = "<p>申請審查</p><p>申辦 a1</p>"; };
  }
  return { driver, rows, visited, send, shown, workspace, leaving };
}

test("a body that never arrives fails its own case by name and not the next one", { timeout: 30_000 }, async () => {
  const { driver, rows, send } = await pageStandIn();
  let release;
  send("/api/v1/pricing/lost", () => new Promise((_, reject) => { release = reject; }))();
  await assert.rejects(driver.see(/定價工作區/), /no complete answer from GET http:\/\/127\.0\.0\.1\/api\/v1\/pricing\/lost/);
  // Leaving the page settles the body at last. The case it belonged to is already over.
  release(new Error("page left"));
  await driver.see(/定價工作區/);
  assert.deepEqual(rows, []);
});

test("the page is left only after its requests have been answered and recorded", { timeout: 30_000 }, async () => {
  const { driver, rows, visited, send } = await pageStandIn();
  const answer = send("/api/v1/pricing/slow", async () => ({ ok: true }));
  const leaving = driver.open("sales", "case");
  await new Promise(resolve => setTimeout(resolve, 200));
  assert.deepEqual([visited, rows], [[], []]);
  answer();
  await leaving;
  assert.deepEqual(rows.map(row => row.response), [{ ok: true }]);
  assert.equal(visited.length, 2);
});

// Run 53031839330, UC-13-B-D: the application was on the page, and the driver still waited 15 seconds for the
// workspace it had counted a moment before. Each question below meets a workspace that goes right after the first or the second answer.
for (const [name, ask] of Object.entries({
  see: driver => driver.see(/申辦 a1/),
  lacks: driver => driver.lacks("核准此版"),
  hides: driver => driver.hides("合成內部理由"),
  trace: async driver => assert.doesNotMatch((await driver.trace("case")).text, /unreadable/),
  shot: driver => driver.shot("case"),
})) {
  test("a workspace that is left between two questions is not waited for: " + name, async () => {
    for (const answers of [1, 2]) {
      const { driver, shown, leaving } = await pageStandIn();
      const leave = leaving();
      await driver.click("查看申辦");
      await driver.see(/定價工作區/);
      shown.next = answers === 1 ? leave : () => { shown.next = leave; };
      await ask(driver);
    }
  });
}

test("following a link ends when its screen is there and not when the address changes", async () => {
  const { driver, workspace, leaving } = await pageStandIn();
  const leave = leaving();
  await driver.click("查看申辦");
  setTimeout(leave, 100);
  await driver.at(/#\/applications\/a1$/);
  assert.equal(workspace.isConnected, false);
  await driver.see(/申辦 a1/);
});

test("a disabled button counts as missing and an enabled one does not", async () => {
  const { driver, leaving } = await pageStandIn();
  leaving();
  await driver.lacks("核准此版", "撤回此版");
  await assert.rejects(driver.lacks("查看申辦"), /unexpected button 查看申辦/);
});

test("a screen is confirmed only after the answer it shows was recorded", async () => {
  const { driver, rows, send, shown } = await pageStandIn();
  shown.next = () => send("/api/v1/pricing/late", () => new Promise(resolve => setTimeout(resolve, 100, { ok: true })))();
  await driver.see(/定價工作區/);
  assert.deepEqual(rows.map(row => row.response), [{ ok: true }]);
});
