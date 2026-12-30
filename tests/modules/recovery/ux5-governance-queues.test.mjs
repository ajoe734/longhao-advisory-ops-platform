// Run npm --prefix apps/admin run build first. No listening socket or live providers.
// The built App talks to the ordinary create_app with its own synthetic cases, at 1440 by 900.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import test, { after } from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const read = path => readFileSync(new URL("dist/" + path, admin), "utf8");
const html = read("index.html");
const script = read(html.match(/src="\/admin\/([^"]+)"/)[1]);
const css = read(html.match(/href="\/admin\/([^"]+)"/)[1]);

const bridge = spawn("python3", ["-B", "-u", "-c", String.raw`
import json, sys
import pytest
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.recovery.drill_ports import Targets
from test_ux5_remaining_gap_fix import delivery, refund
from test_ux5_resolution import provider_says, receipts

client = original = None
for line in sys.stdin:
    r = json.loads(line)
    if r.get("reset"):
        client = TestClient(create_app(PlatformRuntime.bootstrap(PlatformConfig(environment="test"))))
        if r.get("publication"):
            from datetime import timedelta
            from test_recovery_workers import publication, publication_envelope, utc_now, LocalEventBus, OutboxPublisher
            world = existing_world(client.app.state.runtime)
            binding = world.modules["M08"]
            bus = binding.services["publication_lookup"] = LocalEventBus()
            for name in ("publication.created", "publication.corrected", "publication.withdrawn"):
                uid = publication(world, name)
            now = utc_now()
            publisher = OutboxPublisher(binding.repository, bus, clock=lambda: now)
            bus.failure_mode = "timeout"
            publisher.run_once("worker")
            bus.envelopes[uid] = publication_envelope(world, uid)
        if r.get("refund"):
            original = refund(client, existing_world(client.app.state.runtime), pytest.MonkeyPatch())
            provider_says(original, "confirmed")
        if r.get("delivery"):
            original = delivery(client, existing_world(client.app.state.runtime), pytest.MonkeyPatch())
            receive = receipts(original)
        result = {}
    elif r.get("publish"):
        now += timedelta(minutes=10)
        bus.failure_mode = None
        bus.lookup_mode = "confirmed_not_sent"
        publisher.run_once("worker")
        result = {}
    elif r.get("receipt"):
        receive(r["receipt"])
        result = {}
    elif r.get("targets"):
        # Test values only. OPS-01 has not approved a target.
        client.app.state.runtime._recovery_services.drills.source._approved_targets = Targets("TEST-ONLY", 3600, 3600)
        result = {}
    elif r.get("confirm"):
        original.confirm()
        result = {"effects": original.effects()[1]}
    else:
        reply = client.request(r["method"], r["url"], headers=r["headers"], content=r.get("body"))
        result = {"status": reply.status_code, "headers": dict(reply.headers), "body": reply.text}
    print(json.dumps(result), flush=True)
`], { cwd: new URL("../../../", import.meta.url), stdio: ["pipe", "pipe", "inherit"],
  env: { ...process.env, PYTHONPATH: ".:apps/api/src:tests/modules/recovery", LONGHAO_DECISION_SQLITE_PATH: ":memory:" } });
const replies = createInterface({ input: bridge.stdout })[Symbol.asyncIterator]();
let turn = Promise.resolve();
function call(message) {
  const next = turn.then(async () => {
    bridge.stdin.write(JSON.stringify(message) + "\n");
    return JSON.parse((await replies.next()).value);
  });
  turn = next.catch(() => {});
  return next;
}
after(async () => { bridge.stdin.end(); await once(bridge, "exit"); });

async function until(check, what = check) {
  for (let i = 0; i < 1500; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail("Timed out waiting for " + what);
}

async function mount(t, who, { intercept } = {}) {
  const { window } = new JSDOM(html, {
    url: `https://synthetic.invalid/admin/?as=${who}#/operations/jobs`, runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const { document } = window;
  window.innerWidth = 1440;
  window.innerHeight = 900;
  document.head.append(Object.assign(document.createElement("style"), { textContent: css }));
  const posts = [];
  window.confirm = () => true;
  window.HTMLDialogElement.prototype.showModal ??= function () { this.open = true; };
  window.fetch = async (url, init = {}) => {
    const headers = Object.fromEntries(new Headers(init.headers ?? {}));
    const request = { url, method: init.method ?? "GET", headers, body: init.body };
    if (request.method === "POST") posts.push(request);
    const held = await intercept?.(request, () => call(request));
    const { status, headers: replyHeaders, body } = held ?? await call(request);
    return new Response(body, { status, headers: replyHeaders });
  };
  window.eval(script);
  const screen = () => document.querySelector(".screen");
  const text = () => screen()?.textContent ?? "";
  const button = name => [...screen().querySelectorAll("button")].find(node => node.textContent.startsWith(name));
  const click = async name => {
    await until(() => button(name) && !button(name).disabled, "button " + name);
    button(name).click();
  };
  const as = async key => {
    const select = document.querySelector(".identity select");
    Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, "value").set.call(select, key);
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
    await until(() => document.querySelector("#recovery-queue") && select.value === key, "identity " + key);
  };
  await until(() => document.querySelector("#recovery-queue"), "recovery page");
  return { window, document, posts, text, button, click, as, see: (value, what) => until(() => text().includes(value), what ?? value) };
}

test("1440 · S21.2 and S21.3 tabs open real queues, and an unauthorized person sees no cases", async t => {
  await call({ reset: true });
  const ui = await mount(t, "contract-operator");
  assert.match(ui.text(), /S21\.2 系統營運供應商風險與合約備份與復原演練S21\.3 資安與個資資安事件個資請求/);
  await ui.click("供應商風險與合約");
  await ui.see("供應商服務清單（3 件）");
  assert.match(ui.text(), /尚未送審 · 到期 /);
  await ui.click("返回恢復清單");
  await ui.click("備份與復原演練");
  await ui.see("此身分無權執行演練操作。");
  assert.doesNotMatch(ui.text(), /合成備份批次/);
  await ui.click("返回恢復清單");
  await ui.click("資安事件");
  await ui.see("此身分沒有可查的資安事件清單");
  assert.equal(ui.button("查閱受限調查"), undefined);
  await ui.click("返回恢復清單");
  await ui.click("個資請求");
  await ui.see("此區內容需要授權角色");
  await ui.see("PRIVACY_ACCESS_DENIED");
  assert.equal(ui.document.querySelector("#privacy-id, .screen .recovery-link"), null);
  assert.equal(ui.button("受理原案"), undefined);
  assert.deepEqual(ui.posts, []);
});

test("vendor journey from the queue: approval by another person, unproven exit and its incident", async t => {
  await call({ reset: true });
  const ui = await mount(t, "contract-operator");
  await ui.click("供應商風險與合約");
  await ui.click("合成文件儲存");
  await ui.click("送審供應商方案");
  await ui.see("待異人核定 · v1");
  await ui.as("contract-supervisor");
  await ui.click("供應商風險與合約");
  await ui.click("合成文件儲存");
  await ui.click("核定本版方案");
  await ui.see("已核定 · v2");
  await ui.as("contract-operator");
  await ui.click("供應商風險與合約");
  await ui.click("合成文件儲存");
  await ui.click("查核本版取用資格");
  await ui.click("啟動退出查證");
  await ui.see("退出查證中 · v3");
  assert.equal(ui.button("轉資安事件處理"), undefined);
  await ui.click("查證未完成項目");
  await ui.see("僅已停付");
  await ui.click("轉資安事件處理");
  await ui.see("轉資安事件 ");
  assert.match(ui.text(), /退出證明齊備前不結案/);
  await ui.as("platform-admin");
  await ui.click("資安事件");
  await ui.see("資安事件清單（3 件）");
  assert.match(ui.text(), /供應商通報/);
});

test("a wider incident scope keeps the first containment on screen", async t => {
  await call({ reset: true });
  const ui = await mount(t, "platform-admin");
  await ui.click("資安事件");
  await ui.see("資安事件清單（2 件）");
  const row = [...ui.document.querySelectorAll(".recovery-link")].find(node => node.textContent.includes("監控"));
  row.click();
  await ui.click("查閱受限調查");
  await ui.click("記錄影響評估");
  await ui.click("記錄圍堵證明");
  await ui.see("已有圍堵證明");
  assert.match(ui.text(), /範圍待查，持續補證/);
  await ui.click("記錄保全證明");
  await ui.see("原範圍已圍堵，新範圍待補");
  assert.match(ui.text(), /核定失效，須重新評估/);
});

test("a new privacy request is received from the queue and asks for the missing verification", async t => {
  await call({ reset: true });
  const ui = await mount(t, "cms-operator");
  await ui.click("個資請求");
  await ui.see("個資請求清單（4 件）");
  assert.match(ui.text(), /更正 · 待受理/);
  await ui.click("更正 · 待受理");
  await ui.click("受理原案");
  await ui.see("本人驗證，暫停資料交付");
  await ui.click("重查補正資料");
  await ui.see("更正 · 待評估");
});

test("a failed drill keeps its result, another point passes, and no target is claimed", async t => {
  await call({ reset: true });
  const ui = await mount(t, "platform-admin");
  const rehearse = async index => {
    await ui.see("備份批次與復原點");
    ui.document.querySelectorAll("[name=drill-point]")[index].click();
    await ui.click("送核隔離復原演練");
    await ui.see("待異人核定");
    await ui.as("compliance-supervisor");
    await ui.click("備份與復原演練");
    await ui.click("待異人核定");
    await ui.click("核定隔離演練");
    await ui.see("已核定，待隔離執行 · v");
    await ui.as("platform-admin");
    await ui.click("備份與復原演練");
    await ui.click("已核定，待隔離執行");
    await ui.click("執行核准演練");
  };
  await ui.click("備份與復原演練");
  await rehearse(0);
  await ui.see("演練未通過 · v3");
  assert.match(ui.text(), /備份批次完整性不符/);
  assert.match(ui.text(), /資料損失窗口/);
  await rehearse(1);
  await ui.see("還原完成，待獨立驗證 · v6");
  assert.match(ui.text(), /第 1 次（保留原結果）/);
  assert.match(ui.text(), /目標未核定，不判定達標/);
  assert.equal(ui.button("驗證通過"), undefined);
  await ui.as("finance-checker");
  await ui.click("備份與復原演練");
  await ui.click("還原完成，待獨立驗證");
  await ui.click("驗證通過");
  await ui.see("本範圍已驗證可恢復 · v7");
});

test("an approved drill whose targets changed says why and is requested again in the same case", async t => {
  await call({ reset: true });
  const ui = await mount(t, "platform-admin");
  await ui.click("備份與復原演練");
  await ui.see("備份批次與復原點");
  ui.document.querySelectorAll("[name=drill-point]")[1].click();
  await ui.click("送核隔離復原演練");
  await ui.see("待異人核定");
  await ui.as("compliance-supervisor");
  await ui.click("備份與復原演練");
  await ui.click("待異人核定");
  assert.doesNotMatch(ui.text(), /送核後批次或復原目標已變更/);
  await ui.click("核定隔離演練");
  await ui.see("已核定，待隔離執行 · v");
  await call({ targets: true });

  await ui.as("platform-admin");
  await ui.click("備份與復原演練");
  await ui.click("已核定，待隔離執行");
  await ui.see("復原目標已變更，不能依原內容執行");
  assert.equal(ui.button("執行核准演練"), undefined);
  await ui.see("請先在左側選擇要重驗的復原點");
  ui.document.querySelectorAll("[name=drill-point]")[1].click();
  await ui.click("送核隔離復原演練");
  await ui.see("待異人核定 · v3");
  assert.match(ui.text(), /第 1 次（保留原結果）.*· 核定 /);
  assert.doesNotMatch(ui.text(), /不能依原內容/);
});

test("a lost drill reply keeps its key, and the receipt check never runs the restore twice", async t => {
  await call({ reset: true });
  let lose = false;
  const ui = await mount(t, "platform-admin", { intercept: async (request, send) => {
    if (!lose || request.method !== "POST") return;
    lose = false;
    await send();
    throw new TypeError("connection lost");
  } });
  await ui.click("備份與復原演練");
  await ui.see("備份批次與復原點");
  ui.document.querySelectorAll("[name=drill-point]")[1].click();
  lose = true;
  await ui.click("送核隔離復原演練");
  await ui.see("外部是否已發生尚未確定");
  assert.ok(ui.button("送核隔離復原演練").disabled);
  await ui.click("以原鍵核對操作回執");
  await ui.see("已記錄送核隔離復原演練");
  assert.equal(ui.posts.length, 2);
  assert.equal(ui.posts[0].headers["idempotency-key"], ui.posts[1].headers["idempotency-key"]);
  assert.equal(ui.posts[0].body, ui.posts[1].body);
  await ui.see("演練紀錄（1 件）");
});

test("a queue that cannot be read is an error with retry, never an empty list", async t => {
  await call({ reset: true });
  let broken = true;
  const ui = await mount(t, "cms-operator", { intercept: async request =>
    broken && request.url.endsWith("/privacy-requests")
      ? { status: 503, headers: {}, body: JSON.stringify({ code: "GOVERNANCE_LIST_UNAVAILABLE" }) } : undefined });
  await ui.click("個資請求");
  await ui.see("個資請求清單無法載入");
  assert.doesNotMatch(ui.text(), /目前沒有案件/);
  broken = false;
  await ui.click("重新載入");
  await ui.see("個資請求清單（4 件）");
});

test("a refund plan is proposed, approved and closed by two people around the original callback", async t => {
  await call({ reset: true, refund: true });
  const ui = await mount(t, "finance-operator");
  const pick = (label, value) => {
    const select = [...ui.document.querySelectorAll(".recovery-detail label")].find(node => node.textContent.startsWith(label)).querySelector("select");
    Object.getOwnPropertyDescriptor(ui.window.HTMLSelectElement.prototype, "value").set.call(select, value);
    select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
  };
  await ui.click("退款 ");
  await ui.see("尚未查原筆");
  assert.doesNotMatch(ui.text(), /恢復方案與結案/);
  await ui.click("查詢原始結果");
  await ui.see("可依前置證據提出方案");
  // The provider confirmed the original, so repeating it is not even listed.
  assert.doesNotMatch(ui.text(), /重播同一事件/);
  pick("恢復方案", "attach_receipt");
  await ui.click("送核恢復方案");
  await ui.see("待另一人核定");
  assert.equal(ui.button("核定恢復方案"), undefined);

  await ui.as("finance-checker");
  await ui.click("退款 ");
  await ui.click("核定恢復方案");
  await ui.see("請由原業務模組執行");
  assert.equal(ui.button("驗證結果並結案"), undefined);
  assert.deepEqual(await call({ confirm: true }), { effects: 1 });
  await ui.click("重新載入");
  await ui.click("退款 ");
  await until(() => ui.button("驗證結果並結案"), "closure");
  const followUps = () => [...ui.document.querySelectorAll(".recovery-detail label")]
    .find(node => node.textContent.startsWith("後續工作")).textContent;
  pick("根因", "undetermined");
  await until(() => !followUps().includes("不需後續工作"), "an unknown cause leaves work to do");
  pick("根因", "callback_lost");
  await until(() => ui.button("驗證結果並結案").disabled && followUps().includes("不需後續工作"), "follow-up is required");
  pick("後續工作", "provider_improvement");
  await ui.click("驗證結果並結案");
  await ui.see("根因 回呼遺失，後續工作 要求供應商改善");
  assert.match(ui.text(), /原業務成立 1 次/);
  assert.equal(ui.posts.length, 4);
});

test("delivery progress keeps the closure, and a later failure reopens the case beside it", async t => {
  await call({ reset: true, delivery: true });
  const ui = await mount(t, "delivery-operator");
  const pick = (label, value) => {
    const select = [...ui.document.querySelectorAll(".recovery-detail label")].find(node => node.textContent.startsWith(label)).querySelector("select");
    Object.getOwnPropertyDescriptor(ui.window.HTMLSelectElement.prototype, "value").set.call(select, value);
    select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
  };
  const reopen = async receipt => {
    await call({ receipt });
    await ui.click("重新載入");
    await ui.click("訊號投遞 ");
  };
  await ui.click("訊號投遞 ");
  await ui.click("查詢原始結果");
  await ui.see("恢復方案與結案");
  await call({ receipt: "accepted" });
  await ui.as("delivery-supervisor");
  await ui.click("訊號投遞 ");
  await until(() => ui.button("驗證結果並結案"), "closure");
  pick("根因", "callback_lost");
  pick("後續工作", "provider_improvement");
  await until(() => !ui.button("驗證結果並結案").disabled, "a complete closure");
  await ui.click("驗證結果並結案");
  await ui.see("原業務成立 1 次，結案時狀態 accepted。");

  await reopen("sent");
  await ui.see("結案時狀態 accepted，目前狀態 sent");
  assert.doesNotMatch(ui.text(), /本案已重開/);
  assert.equal(ui.button("驗證結果並結案"), undefined);

  await reopen("failed");
  await ui.see("本案已重開");
  assert.match(ui.text(), /已由交付主管 .* 結案。根因 回呼遺失，後續工作 要求供應商改善/);
  assert.doesNotMatch(ui.text(), /恢復完成/);
});

test("1440 · S21.2 distinguishes publication events and preserves an investigation for independent closure", async t => {
  await call({ reset: true, publication: true });
  const ui = await mount(t, "compliance-reviewer");
  await ui.see("撤回 ");
  assert.ok(ui.button("發布 ") && ui.button("更正 "));
  await ui.click("撤回 ");
  await ui.click("查詢原始結果");
  await ui.see("供應商已回報成功");
  const pick = (label, value) => {
    const select = [...ui.document.querySelectorAll(".recovery-detail label")].find(node => node.textContent.startsWith(label)).querySelector("select");
    Object.getOwnPropertyDescriptor(ui.window.HTMLSelectElement.prototype, "value").set.call(select, value);
    select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
  };
  pick("交接給", "domain_follow_up");
  await ui.click("開啟人工核對");
  await ui.see("已交接，請追蹤原業務模組");
  assert.doesNotMatch(ui.text(), /請先查原筆或交接|驗證結果並結案/);
  await call({ publish: true });
  await ui.as("compliance-reviewer-2");
  await ui.click("撤回 ");
  await ui.see("查詢與交接紀錄（2 筆）");
  assert.equal(ui.button("更正 "), undefined);
  assert.equal(ui.button("發布 "), undefined);
  pick("根因", "provider_timeout");
  pick("後續工作", "provider_improvement");
  await ui.click("驗證結果並結案");
  await ui.see("原業務成立 1 次");
  assert.deepEqual(ui.posts.map(post => JSON.parse(post.body).action), ["query_original", "handoff", "close"]);
});
