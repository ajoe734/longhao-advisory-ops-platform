import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createRequire } from "node:module";
import { delimiter } from "node:path";
import { createInterface } from "node:readline";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const root = new URL("../../../", import.meta.url);
const admin = new URL("apps/admin/", root);
const require = createRequire(new URL("package.json", admin));
const { window } = new (require("jsdom").JSDOM)("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), configFile: false, logLevel: "error",
  build: { write: false, lib: { entry: "src/features/payables/PayableWorkbench.tsx", formats: ["cjs"] },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] } },
});
const compiled = {};
Function("require", "exports", bundle.output.find(item => item.type === "chunk").code)(require, compiled);

// No socket. DEV-3 Case installs compose_payables and the isolated event proposal.
// Check the real store around EVERY request, including fixture setup and competing writes.
const bridge = String.raw`
import json, sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4, UUID
from fastapi.testclient import TestClient
from longhao_platform.http import create_app
from modules.payables.domain import CREATE, VERIFY, SUBMIT, APPROVE
from test_commands import Case, proposal, MAKER, CHECKER, TENANT
from test_http import ROOT, OPERATOR, REVIEWER, write

def identity(actor):
    return dict(tenant_id=str(actor.tenant_id), actor_id=str(actor.actor_id), actor_type=actor.actor_type,
                roles=sorted(actor.roles), enabled=actor.enabled)

def checked(request, actor, key, operation):
    before = case.snapshot()
    response = request()
    after = case.snapshot()
    data = response.json()
    row = case.store.aggregate(TENANT, "payable", case.uid)
    if response.is_success:
        assert response.headers["etag"] == '"%s"' % data["version"]
        assert data["payment_status"] == "not_initiated" and data["simulation_only"] is True
        assert row.state == {k:v for k,v in data.items() if k not in ("version", "payable_id")}
        assert str(case.uid) == data["payable_id"] and row.version == data["version"]
    if operation and response.is_success:
        assert response.headers["idempotency-replayed"] == "false"
        assert case.counts() == (1, len(before[1])+1, len(before[2])+1, len(before[3])+1)
        receipt = after[1][TENANT, actor.actor_id, operation, key].result
        audit, event = after[2][-1], after[3][-1]
        assert receipt.response == data and receipt.event_ids == (event.event_id,)
        assert receipt.version == event.aggregate_version == event.sequence_no == row.version
        assert audit.action == operation and audit.outcome == "success" and audit.classification == "financial"
        assert audit.actor_id == actor.actor_id and audit.resource_id == event.aggregate_id == case.uid
        assert audit.correlation_id == event.correlation_id == UUID(response.headers["x-correlation-id"])
        assert event.event_type == "finance.payable_changed" and event.payload["status"] == data["status"]
    elif operation and response.status_code == 403:
        assert after[:2] == before[:2] and after[3] == before[3] and after[2][:-1] == before[2]
        denial = after[2][-1]
        assert denial.outcome == "denied" and denial.actor_id == actor.actor_id
        assert denial.resource_id == case.uid and denial.correlation_id == UUID(response.headers["x-correlation-id"])
    else:
        assert before == after
    return dict(status=response.status_code, headers=dict(response.headers), data=data,
                state=row.state["status"], version=row.version, counts=case.counts())

def setup(step):
    return checked(lambda: write(client, case, step), MAKER, "original-%s"%step, (CREATE, VERIFY, SUBMIT)[step])

def handle(msg):
    global case, client, principals
    if "start" in msg:
        if client:
            client.__exit__(None, None, None)
        case = Case(config)
        auth = case.runtime.base_authenticator
        auth._principals = principals = dict(auth._principals)
        if msg.get("dual"):
            principals[OPERATOR] = replace(MAKER, roles=MAKER.roles | CHECKER.roles)
        if msg.get("blocked"):
            case.source.voucher = case.source.voucher.model_copy(update={msg["blocked"]: False})
        client = TestClient(create_app(case.runtime))
        client.__enter__()
        for step in range(msg["start"]):
            result = setup(step)
            assert result["status"] == (201 if not step else 200)
        return dict(id=str(case.uid), proof=case.proof, voucher=case.claim["voucher_id"],
                    maker=identity(principals[OPERATOR]), checker=identity(CHECKER), counts=case.counts())
    if "compete" in msg:
        return setup(msg["compete"])
    if "source" in msg:
        source = case.source
        change = msg["source"]
        if change == "offline": source.offline = True
        elif change == "online": source.offline = False
        elif change == "missing": source.acceptance = None
        elif change == "noPolicy": source.policy = None
        elif change == "policy2": source.policy = source.policy.model_copy(update={"approval_version":"trial-2"})
        elif change == "acceptance3": source.acceptance = source.acceptance.model_copy(update={"version":3})
        elif change == "voucher8":
            source.voucher = source.voucher.model_copy(update={"version":8})
            source.acceptance = source.acceptance.model_copy(update={"version":3, "voucher_version":8})
        elif change == "revoke": principals[OPERATOR] = replace(MAKER, enabled=False)
        elif change == "self": principals[REVIEWER] = replace(MAKER, roles=MAKER.roles | CHECKER.roles)
        elif change == "tenant": principals[OPERATOR] = replace(MAKER, tenant_id=uuid4())
        else: raise ValueError(change)
        return case.counts()
    token = {"maker":OPERATOR, "checker":REVIEWER}[msg["who"]]
    headers = msg["headers"]
    assert "authorization" not in headers and "x-tenant-id" not in headers
    operation = None
    if msg["method"] == "POST":
        operation = {"verification":VERIFY, "submission":SUBMIT, "approval":APPROVE}[msg["path"].split("/")[-1]]
    return checked(lambda: client.request(msg["method"], msg["path"], content=msg.get("body"),
                   headers={**headers,"Authorization":token}), principals[token], headers.get("idempotency-key"), operation)

with TemporaryDirectory() as tmp:
    config = proposal(Path(tmp))
    client = None
    try:
        for line in sys.stdin:
            print(json.dumps(handle(json.loads(line))), flush=True)
    finally:
        if client: client.__exit__(None, None, None)
`;
const env = { ...process.env, LONGHAO_DECISION_SQLITE_PATH: ":memory:",
  PYTHONPATH: ["tests/modules/payables", "apps/api/src", "."].join(delimiter) };
delete env.LONGHAO_SYNTHETIC_PEOPLE_DB;
const py = spawn(process.platform === "win32" ? "python" : "python3", ["-B", "-u", "-c", bridge], {
  cwd: root, env, stdio: ["pipe", "pipe", "inherit"],
});
const closed = once(py, "close");
const lines = createInterface({ input: py.stdout })[Symbol.asyncIterator]();
async function rpc(request) {
  py.stdin.write(JSON.stringify(request) + "\n");
  const reply = await lines.next();
  assert.ok(!reply.done, "TestClient exited before completing its store assertions");
  return JSON.parse(reply.value);
}
after(async () => {
  py.stdin.end();
  window.close();
  assert.equal((await closed)[0], 0);
});

const verify = "核對憑證與驗收", submit = "送核請款", approve = "核准應付", query = "查詢原筆";
const api = "/api/v1/finance/payables/";
async function mount(t, options = {}) {
  const data = await rpc({ start: 1, ...options });
  const calls = [], confirms = [], pending = new Set();
  const main = document.querySelector("main");
  const app = createRoot(main);
  t.after(() => act(() => app.unmount()));
  window.confirm = text => { confirms.push(text); return true; };
  let next;
  const host = who => (path, init) => {
    const entry = { who, method: init.method, path, headers: Object.fromEntries(new Headers(init.headers)), body: init.body };
    calls.push(entry);
    const intercept = next;
    next = undefined;
    const promise = rpc(entry).then(reply => {
      entry.reply = reply;
      const deliver = () => Response.json(reply.data, { status: reply.status, headers: reply.headers });
      return intercept ? intercept(reply, deliver) : deliver();
    });
    pending.add(promise);
    const remove = () => pending.delete(promise);
    promise.then(remove, remove);
    return promise;
  };
  const hosts = { maker: host("maker"), checker: host("checker") };
  const settle = async () => {
    while (pending.size) await act(async () => { await Promise.allSettled([...pending]); });
  };
  const render = async (who = "maker", id = data.id, identity = data[who], wait = true) => {
    await act(async () => app.render(createElement(compiled.PayableWorkbench, { identity, payableId: id, fetcher: hosts[who] })));
    if (wait) await settle();
  };
  const button = name => [...main.querySelectorAll("button")].find(b => b.textContent === name);
  const click = async (name, wait = true, times = 1) => {
    const target = button(name);
    assert.ok(target && !target.disabled, "missing " + name + " in " + main.textContent);
    await act(async () => { for (let i = 0; i < times; i++) target.click(); });
    if (wait) await settle();
  };
  const fill = async (proof = data.proof) => {
    const inputs = [...main.querySelectorAll("input")];
    assert.equal(inputs.length, 3);
    await act(async () => {
      [proof.voucher_version, proof.acceptance_id, proof.acceptance_version].forEach((value, i) => {
        Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(inputs[i], String(value));
        inputs[i].dispatchEvent(new window.Event("input", { bubbles: true }));
      });
    });
  };
  const trace = () => calls.map(({ who, method, path, reply }) => {
    const action = method === "POST" ? "POST/" + path.split("/").at(-1) : method;
    assert.equal(path, api + data.id + action.slice(method.length));
    return [who, action, reply.status, reply.state, reply.version, ...reply.counts].join(" ");
  });
  return { ...data, calls, confirms, main, render, click, fill, button, settle, trace, text: () => main.textContent,
    intercept: handler => { next = handler; }, posts: () => calls.filter(c => c.method === "POST") };
}

test("existing draft → verification → submission → independent approval, only the reviewed ETags", async t => {
  const ui = await mount(t, { dual: true });
  assert.deepEqual(ui.counts, [1, 1, 1, 1]);
  await ui.render();
  assert.ok(ui.text().includes(ui.voucher));
  assert.match(ui.text(), /合成資料授權.*草稿.*供應商.*v3.*1050\.00.*1000\.00.*50\.00.*待歸集.*尚未核對驗收/);
  await ui.fill();
  await ui.click(verify);
  assert.ok(ui.text().includes(ui.proof.acceptance_id));
  await ui.click(submit);
  assert.match(ui.text(), /待異人覆核.*trial-1.*tax-1.*不可自核/);
  assert.ok(!ui.button(approve));
  await ui.render("checker");
  assert.equal(ui.main.querySelector("input"), null);
  assert.ok(!ui.button("補件重新核對"));
  await ui.click(approve);
  assert.match(ui.text(), /僅合成試算.*尚未支付.*已核准/);
  assert.ok(ui.text().includes(ui.checker.actor_id));
  assert.deepEqual([...ui.main.querySelectorAll("button")].map(b => b.textContent), [query]);
  assert.deepEqual(ui.trace(), [
    "maker GET 200 draft 1 1 1 1 1",
    "maker POST/verification 200 verified 2 1 2 2 2",
    "maker GET 200 verified 2 1 2 2 2",
    "maker POST/submission 200 submitted 3 1 3 3 3",
    "maker GET 200 submitted 3 1 3 3 3",
    "checker GET 200 submitted 3 1 3 3 3",
    "checker POST/approval 200 approved 4 1 4 4 4",
    "checker GET 200 approved 4 1 4 4 4",
  ]);
  assert.deepEqual(ui.posts().map(c => JSON.parse(c.body)), [ui.proof, {}, {}]);
  const keys = new Set();
  for (const [i, call] of ui.posts().entries()) {
    const tag = '"' + (i + 1) + '"';
    assert.equal(call.headers["if-match"], tag);
    assert.match(call.headers["idempotency-key"], /^[A-Za-z0-9._:-]{8,128}$/);
    keys.add(call.headers["idempotency-key"]);
    for (const value of [ui.id, tag, "1050.00", ui.proof.acceptance_id]) assert.ok(ui.confirms[i].includes(value));
  }
  assert.equal(keys.size, 3);
});

test("no usable identity, no finance role or invalid case ID never preload evidence", async t => {
  const ui = await mount(t);
  for (const identity of [null, { ...ui.maker, enabled: false }, { ...ui.maker, actor_type: "service" },
    { ...ui.maker, roles: ["platform_admin"] }, { ...ui.maker, tenant_id: "" }]) {
    await ui.render("maker", ui.id, identity);
    assert.match(ui.text(), /無權查閱/);
    assert.equal(ui.main.querySelector("button,input"), null);
  }
  await ui.render("maker", "../" + ui.id);
  assert.match(ui.text(), /有效的應付案件/);
  assert.equal(ui.calls.length, 0);
  await ui.render("checker");
  assert.match(ui.text(), /僅原製單人/);
  assert.ok(!ui.button(verify));
  assert.deepEqual(ui.trace(), ["checker GET 200 draft 1 1 1 1 1"]);
});

test("invalid UUID, unsafe or fractional revisions and cancelled confirmation send nothing", async t => {
  const ui = await mount(t);
  await ui.render();
  for (const change of [{ acceptance_id: "" }, { acceptance_id: "not-an-id" }, { voucher_version: "6" },
    { acceptance_version: "1.1" }, { voucher_version: "9007199254740993" }, { acceptance_version: 0 }]) {
    await ui.fill({ ...ui.proof, ...change });
    await ui.click(verify);
    const invalid = ui.main.querySelector('[aria-invalid="true"]');
    assert.ok(document.getElementById(invalid.getAttribute("aria-describedby")));
    await ui.click(ui.main.querySelector('[data-state="invalid"] button').textContent);
    assert.equal(document.activeElement, invalid);
  }
  assert.equal(ui.confirms.length, 0);
  window.confirm = () => false;
  await ui.fill();
  await ui.click(verify);
  assert.deepEqual(ui.trace(), ["maker GET 200 draft 1 1 1 1 1"]);
});

for (const [source, start, action, message, expected] of [
  ["missing", 1, verify, /查無驗收/, "maker POST/verification 404 draft 1 1 1 1 1"],
  ["noPolicy", 2, submit, /缺少核決或稅務政策/, "maker POST/submission 409 verified 2 1 2 2 2"],
  ["offline", 3, approve, /原件來源暫時失聯/, "checker POST/approval 503 submitted 3 1 3 3 3"],
  ["policy2", 3, approve, /政策已變更/, "checker POST/approval 412 submitted 3 1 3 3 3"],
  ["acceptance3", 3, approve, /驗收已變更/, "checker POST/approval 412 submitted 3 1 3 3 3"],
]) {
  test(source + " blocks the transition without retry or state effects", async t => {
    const ui = await mount(t, { start });
    const who = start === 3 ? "checker" : "maker";
    await ui.render(who);
    if (start === 1) await ui.fill();
    await rpc({ source });
    await ui.click(action);
    assert.match(ui.text(), message);
    assert.ok(!ui.button(action));
    const initial = who + " GET 200 " + expected.split(" ").slice(3).join(" ");
    assert.deepEqual(ui.trace(), [initial, expected]);
    await ui.click(query);
    assert.deepEqual(ui.trace(), [initial, expected, initial]);
    if (expected.includes("412")) {
      await ui.click("比較差異");
      assert.ok(!ui.button(approve));
      assert.match(ui.text(), /製單人重新核對/);
    }
    if (source === "offline") {
      await rpc({ source: "online" });
      await ui.click(approve);
      assert.deepEqual(ui.trace().slice(3), ["checker POST/approval 200 approved 4 1 4 4 4", "checker GET 200 approved 4 1 4 4 4"]);
    }
  });
}

for (const [blocked, message] of [["budget_cleared", /預算未通過/], ["account_verified", /帳戶未核實/]]) {
  test(blocked + " leaves verification available without a submission override", async t => {
    const ui = await mount(t, { blocked, start: 2 });
    await ui.render();
    assert.match(ui.text(), message);
    assert.ok(!ui.button(submit));
    await ui.click("補件重新核對");
    assert.equal(ui.main.querySelectorAll("input").length, 3);
    await ui.click("取消補件");
    assert.deepEqual(ui.trace(), ["maker GET 200 verified 2 1 2 2 2"]);
  });
}

test("stale aggregate never switches the If-Match to the competing version", async t => {
  const ui = await mount(t);
  await ui.render();
  await ui.fill();
  const other = await rpc({ compete: 1 });
  assert.deepEqual(other.counts, [1, 2, 2, 2]);
  await ui.click(verify);
  assert.match(ui.text(), /應付案件已變版/);
  assert.equal(ui.posts()[0].headers["if-match"], '"1"');
  await ui.click(query);
  assert.match(ui.text(), /您看的版本 第 1 版.*目前版本 第 2 版/);
  assert.ok(!ui.button(submit));
  await ui.click("比較差異");
  assert.ok(ui.button(submit));
  assert.deepEqual(ui.trace(), ["maker GET 200 draft 1 1 1 1 1", "maker POST/verification 412 verified 2 1 2 2 2",
    "maker GET 200 verified 2 1 2 2 2"]);
});

test("reverify the revised original explicitly, cancel submission and retain the old review and policies", async t => {
  const ui = await mount(t, { start: 3 });
  await ui.render("checker");
  await rpc({ source: "voucher8" });
  await ui.click(approve);
  assert.match(ui.text(), /憑證已變更/);
  await ui.render();
  await ui.click("補件重新核對");
  const newer = { ...ui.proof, voucher_version: 8, acceptance_version: 3 };
  await ui.fill(newer);
  await ui.click(verify);
  assert.deepEqual(JSON.parse(ui.posts()[1].body), newer);
  assert.match(ui.confirms[1], /v8.*v3.*撤銷既有送核/s);
  assert.match(ui.text(), /已核對.*v8.*驗收.*v3.*尚未送核/);
  assert.match(ui.main.querySelector("details").textContent, /第 1 版.*草稿.*第 3 版.*待異人覆核.*v7.*v2.*trial-1.*tax-1/);
  await rpc({ source: "policy2" });
  await ui.click(submit);
  await ui.render("checker");
  await ui.click(query);
  await ui.click("比較差異");
  await ui.click(approve);
  assert.match(ui.text(), /已核准.*trial-2.*trial-1/);
  assert.deepEqual(ui.trace(), [
    "checker GET 200 submitted 3 1 3 3 3", "checker POST/approval 412 submitted 3 1 3 3 3",
    "maker GET 200 submitted 3 1 3 3 3", "maker POST/verification 200 verified 4 1 4 4 4",
    "maker GET 200 verified 4 1 4 4 4", "maker POST/submission 200 submitted 5 1 5 5 5",
    "maker GET 200 submitted 5 1 5 5 5", "checker GET 200 submitted 5 1 5 5 5",
    "checker POST/approval 200 approved 6 1 6 6 6", "checker GET 200 approved 6 1 6 6 6",
  ]);
});
