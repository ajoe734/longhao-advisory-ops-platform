// S00.2, S01.1 and S01.2. The production App against the composed application.
// jsdom has no layout engine, so this proves behavior and wording at the 1440x900
// viewport setting, not pixels. Pixels need the hosted or Windows browser run.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import test, { after } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";
import { build } from "vite";

const admin = new URL("../", import.meta.url);
const repo = fileURLToPath(new URL("../../../", import.meta.url));
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "App" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

const bridge = spawn("python3", [fileURLToPath(new URL("profile_bridge.py", import.meta.url))], {
  cwd: repo, stdio: ["pipe", "pipe", "inherit"],
  env: { ...process.env, PYTHONPATH: ".:apps/api/src", PYTHONDONTWRITEBYTECODE: "1", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
});
const replies = [];
createInterface({ input: bridge.stdout }).on("line", line => replies.shift()?.resolve(JSON.parse(line)));
bridge.on("exit", code => replies.splice(0).forEach(reply => reply.reject(new Error("bridge ended " + code))));
after(() => { bridge.stdin.end(); });
function ask(message) {
  const reply = Promise.withResolvers();
  replies.push(reply);
  bridge.stdin.write(JSON.stringify(message) + "\n");
  return reply.promise;
}
const website = async (act, args = [], named = {}) => (await ask({ act, args, named })).body;

async function login(t, actor, path) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: `https://example.invalid/admin/?as=${actor}#${path}`, runScripts: "outside-only", pretendToBeVisual: true,
  });
  Object.assign(window, { innerWidth: 1440, innerHeight: 900 });
  const { document } = window;
  const writes = [], confirmations = [];
  const hooks = {};
  const find = selector => document.querySelector(selector);
  const button = label => [...document.querySelectorAll("button")].find(item => item.textContent.trim() === label);
  const text = () => find("main")?.textContent ?? "";
  window.confirm = message => { confirmations.push(message); return !hooks.refuse; };
  window.scrollTo = () => {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  window.fetch = async (url, init = {}) => {
    const headers = Object.fromEntries(new Headers(init.headers));
    const method = init.method ?? "GET";
    if (method !== "GET") writes.push({ url, method, headers, body: JSON.parse(init.body) });
    if (method !== "GET" && hooks.answer) {
      const status = hooks.answer;
      hooks.answer = 0;
      return new Response(JSON.stringify({ status, code: "synthetic", detail: "合成回覆", correlation_id: "corr-1" }), { status });
    }
    const reply = await ask({ method, path: String(url), headers, body: init.body });
    if (method !== "GET" && hooks.lose) { hooks.lose = false; throw new TypeError("connection lost"); }
    return new Response(JSON.stringify(reply.body), { status: reply.status, headers: reply.etag ? { ETag: reply.etag } : {} });
  };
  t.after(() => window.close());
  window.eval(script);
  async function until(check, what = check) {
    for (let i = 0; i < 500; i++) {
      const found = check();
      if (found) return found;
      await delay(10);
    }
    assert.fail("No match for " + what + " — " + text());
  }
  const seen = value => until(() => text().includes(value), value);
  async function press(label) {
    (await until(() => { const item = button(label); return item && !item.disabled && item; }, label)).click();
    await delay(0);
  }
  async function change(selector, value) {
    const input = await until(() => find(selector), selector);
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), "value").set.call(input, value);
    input.dispatchEvent(new window.Event(input.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
    await delay(0);
  }
  async function check(selector) {
    (await until(() => find(selector), selector)).click();
    await delay(0);
  }
  return { window, document, find, button, text, writes, confirmations, hooks, until, seen, press, change, check };
}
const link = row => `/customers/${row.customer}?registration=${row.rid}&version=${row.version}`;
async function review(t, actor, row) {
  const ui = await login(t, actor, link(row));
  await ui.press("開始核對");
  await ui.seen("版本與核對紀錄");
  return ui;
}
const opinion = 'input[name="review_reason"]';

test("UC-01-A: My Work leads to the original answers, one conclusion and no more waiting work", async t => {
  const row = await website("submit", ["complete"], { horizon: "三年", occupation: "教師" });
  const ui = await login(t, "cms-operator", "/work");
  const item = await ui.until(() => ui.find(`[id="registration:${row.rid}"] > button`), "registration in My Work");
  item.click();
  await ui.seen("客戶 360・資料核對模式");
  // The sensitive answers are read only when the reviewer starts, not when the receipt opens.
  assert.ok(!ui.text().includes("三年"));
  await ui.press("開始核對");
  await ui.seen("三年");
  assert.match(ui.text(), /待人工核對.*固定核對第 1 版/s);
  assert.ok(!ui.find("textarea") && !ui.find('input[type="file"]'), "answers and files cannot be edited or uploaded here");
  await ui.press("記錄本版不接受");
  await ui.seen("不接受時請在原始答案或附件勾選至少一個項目");
  assert.equal(ui.writes.length, 0);
  await ui.press("完成本次核對");
  await ui.seen("已完成核對・固定核對第 1 版");
  // A checked version is final on the screen as it is on the server.
  assert.ok(ui.button("完成本次核對").disabled && ui.button("記錄本版不接受").disabled && !ui.find(opinion));
  assert.match(ui.text(), /本版已完成核對，不能撤回。事後發現疑點請提出更正要求/);
  assert.deepEqual(ui.writes.map(sent => [sent.url, sent.headers["if-match"], sent.body]),
    [[`/api/v1/legendflow/registrations/${row.rid}/reviews`, '"1"', { conclusion: "accepted" }]]);
  await ui.seen("網站資料第 1 版・已完成核對");
  assert.match(ui.confirmations.at(-1), /版本：1[^]*不代表已簽約、付款或開通/);
  ui.window.location.hash = "/work";
  await ui.until(() => ui.button("開啟工作") || ui.text().includes("無待辦"), "work list");
  assert.ok(!ui.find(`[id="registration:${row.rid}"]`));
});

test("UC-01-A: other roles read what they may and are told why they cannot decide", async t => {
  const row = await website("submit", ["readers"], { horizon: "三年" });
  const supervisor = await review(t, "cms-supervisor", row);
  assert.ok(supervisor.text().includes("三年") && !supervisor.find(opinion));
  assert.ok(supervisor.button("完成本次核對").disabled && supervisor.button("轉同步調查").disabled);
  assert.match(supervisor.text(), /目前角色不能作核對結論/);
  const finance = await login(t, "finance-operator", link(row));
  await finance.seen("無權限查看網站註冊收件");
  assert.ok(!finance.text().includes("三年") && !finance.button("開始核對"));
  assert.deepEqual([...supervisor.writes, ...finance.writes], []);
});

test("UC-01-A: a version that arrives during the review keeps the opinion as a draft only", async t => {
  const row = await website("submit", ["race"], { horizon: "三年", income: "未提供" });
  const before = await website("rows", ["registration_reviews"]);
  const ui = await review(t, "cms-operator", row);
  await ui.check('input[aria-label="標記疑點 horizon"]');
  await ui.change(opinion, "期限與用途不一致");
  await website("submit", ["race", 2], { horizon: "五年", income: "未提供" });
  await ui.press("記錄本版不接受");
  await ui.seen("網站已有新版，本次結果尚未送出");
  assert.equal(await website("rows", ["registration_reviews"]), before);
  await ui.press("重新載入");
  await ui.press("比較差異");
  await ui.press("核對新版");
  await ui.seen("第 1 版未送出的意見（僅供參考）");
  assert.match(ui.text(), /horizon三年五年已變更/);
  assert.match(ui.text(), /income未提供未提供相同/);
  assert.equal(ui.find(opinion).value, "");
  assert.ok(!ui.find('input[aria-label="標記疑點 horizon"]').checked);
  assert.equal(ui.writes.length, 1);
});

test("a lost reply is looked up and never recorded twice", async t => {
  const row = await website("submit", ["lost"], { horizon: "三年" });
  const before = await website("rows", ["registration_reviews"]);
  const ui = await review(t, "kyc-reviewer", row);
  ui.hooks.lose = true;
  await ui.press("完成本次核對");
  await ui.until(() => ui.find('[data-state="unknown"]'), "unknown result");
  assert.ok(ui.text().includes(ui.writes[0].headers["idempotency-key"]));
  await ui.press("查詢原筆");
  await ui.seen("已完成核對・固定核對第 1 版");
  assert.ok(ui.button("完成本次核對").disabled);
  assert.equal(ui.writes.length, 1);
  assert.equal(await website("rows", ["registration_reviews"]), before + 1);
});

test("UC-01-B: a file that never arrived goes to technical staff, not back to the customer", async t => {
  const row = await website("submit", ["transfer"], { lose_file: true, horizon: "三年" });
  const asked = await website("rows", ["correction_requests"]);
  const ui = await review(t, "cms-operator", row);
  assert.match(ui.text(), /文件不可讀・來源待查/);
  assert.match(ui.text(), /來源原件尚未查明，請先轉同步調查/);
  assert.ok(!ui.button("提出更正要求") && ui.button("帶入更正要求").disabled && ui.button("完成本次核對").disabled);
  await ui.press("轉同步調查");
  await ui.seen("等待技術修復");
  assert.ok(ui.button("轉同步調查").disabled && !ui.button("確認源檔損壞"));

  const technical = await review(t, "platform-admin", row);
  await technical.change('input[name="investigation_reason"]', "重新傳送原檔");
  await technical.press("重新驗證原檔並解除");
  await technical.seen("原件仍無法核對版本、雜湊或大小，不能解除");
  await website("restore", ["transfer"]);
  await technical.press("重新驗證原檔並解除");
  await technical.seen("原檔已重新通過檢核");

  // The same reviewer resumes at the same version without a new submission.
  const again = await review(t, "cms-operator", row);
  assert.ok(!again.button("完成本次核對").disabled);
  assert.match(again.text(), /系統重新檢核・通過/);
  assert.equal(await website("rows", ["correction_requests"]), asked);
});

for (const [differs, reason] of [["answers", "問卷內容與網站雜湊不符"], ["file", "附件內容與網站雜湊不符"], ["size", "附件大小與網站不符"]]) {
  test(`UC-01-B: a copy that differs (${differs}) is investigated first, and only confirmed damage reaches the customer`, async t => {
    const name = "differs-" + differs;
    const row = await website("submit", [name], { differs, horizon: "三年" });
    const asked = await website("rows", ["correction_requests"]);
    const ui = await review(t, "cms-operator", row);
    // One instruction, and every button agrees with it.
    assert.match(ui.text(), /文件校驗不符・來源待查[^]*請勿要求客戶重送/);
    assert.ok(ui.text().includes(reason) && ui.text().includes("來源原件尚未查明，請先轉同步調查"));
    assert.ok(!ui.button("提出更正要求") && ui.button("帶入更正要求").disabled);
    assert.ok(ui.button("完成本次核對").disabled && ui.button("記錄本版不接受").disabled);
    await ui.press("轉同步調查");
    await ui.seen("等待技術修復");
    assert.ok(ui.button("帶入更正要求").disabled);

    const technical = await review(t, "platform-admin", row);
    await technical.change('input[name="investigation_reason"]', "網站原件與宣告內容不同");
    await technical.press("確認源檔損壞");
    await technical.seen("已確認源檔損壞，轉內容更正");
    assert.equal(await website("rows", ["correction_requests"]), asked);

    const again = await review(t, "cms-operator", row);
    assert.ok(!again.text().includes("請勿要求客戶重送") && again.button("提出更正要求"));
    await again.press("帶入更正要求");
    await again.until(() => again.find("dialog[open]"), "correction drawer");
    await again.check('dialog[open] input[value="answers_version"]');
    await again.change('dialog[open] input[name="reason_code"]', "原檔損壞，請回網站重新提交");
    await again.press("送出更正要求");
    await again.seen("網站通知已送出");
    assert.equal(await website("rows", ["correction_requests"]), asked + 1);
  });
}

test("UC-01-B: a new version that is still incomplete keeps a way out", async t => {
  const row = await website("submit", ["renewed"], { lose_file: true, horizon: "三年" });
  const ui = await review(t, "cms-operator", row);
  await ui.press("轉同步調查");
  await ui.seen("等待技術修復");
  await website("submit", ["renewed", 2], { lose_file: true, horizon: "三年" });
  const technical = await review(t, "platform-admin", { ...row, version: 2 });
  assert.match(technical.text(), /網站已有新版，本次調查未作結論・調查 \S+・第 1 版/);
  assert.match(technical.text(), /等待技術修復・調查 \S+・第 2 版/);
  assert.equal(technical.document.querySelectorAll('input[name="investigation_reason"]').length, 1);
  await technical.change('input[name="investigation_reason"]', "網站原檔無法開啟");
  await technical.press("確認源檔損壞");
  await technical.seen("已確認源檔損壞，轉內容更正");
  const again = await review(t, "cms-operator", { ...row, version: 2 });
  assert.ok(!again.button("帶入更正要求").disabled && again.button("提出更正要求"));
});

test("the review never offers a drawer the opened receipt does not have", async t => {
  const row = await website("submit", ["outdated"], { lose_file: true, horizon: "三年" });
  const ui = await login(t, "cms-operator", link(row));
  await ui.seen("文件不可讀・來源待查");
  // The original arrives between opening the receipt and starting the review.
  await website("restore", ["outdated"]);
  await website("resend", ["outdated"]);
  await ui.press("開始核對");
  await ui.seen("版本與核對紀錄");
  assert.ok(ui.button("帶入更正要求").disabled);
  assert.match(ui.text(), /收件狀態已變更，請重新讀取/);
});

test("UC-01-C: marked questions become one request, which is supplemented and closed by the accepted version", async t => {
  const row = await website("submit", ["correct"], { horizon: "三年", purpose: "退休" });
  const ui = await review(t, "cms-operator", row);
  await ui.check('input[aria-label="標記疑點 horizon"]');
  await ui.press("帶入更正要求");
  await ui.until(() => ui.find("dialog[open]"), "correction drawer");
  assert.ok(ui.find('dialog[open] input[value="horizon"]').checked);
  await ui.change('dialog[open] input[name="reason_code"]', "請確認預計使用資金的時間，回網站修改原答案");
  await ui.change('dialog[open] input[name="internal_note"]', "內部：與申辦說明矛盾");
  await ui.press("送出更正要求");
  await ui.seen("網站通知已送出");
  const [sent] = ui.writes;
  assert.deepEqual(sent.body, { requested_fields: ["horizon"], reason_code: "請確認預計使用資金的時間，回網站修改原答案", note: "內部：與申辦說明矛盾" });
  // One question for one command, and it is the impact that leaves the internal note out.
  assert.equal(ui.confirmations.length, 1);
  assert.match(ui.confirmations[0], /影響對象：[^]*向網站提出 horizon 更正要求。請確認預計使用資金的時間/);
  assert.ok(!ui.confirmations[0].includes("內部："), "the internal note is not part of what the customer is told");

  await ui.seen("本版疑點未釐清，須等客戶在網站提交新版");
  assert.ok(ui.button("完成本次核對").disabled && ui.button("帶入更正要求").disabled);
  await ui.press("補充原更正要求");
  await ui.change('dialog[open] input[name="supplement_reason"]', "請改第三題，不是文件日期");
  await ui.press("送出補充");
  await ui.seen("補充原要求");
  assert.ok(ui.writes[1].body.supplements_request_id && ui.text().includes(ui.writes[1].body.supplements_request_id));
  await website("submit", ["correct", 2], { horizon: "五年", purpose: "退休" });

  const fresh = await review(t, "cms-operator", { ...row, version: 2 });
  assert.match(fresh.text(), /horizon三年五年已變更/);
  await fresh.press("完成本次核對");
  await fresh.seen("已由核對結論結案");
  assert.match(fresh.confirmations.at(-1), /結束 2 筆更正要求/);
  assert.ok(!fresh.text().includes("已有未結要求"));
});

const marked = 'input[aria-label="標記疑點 horizon"]';
async function question(t, name) {
  const row = await website("submit", [name], { horizon: "三年" });
  const ui = await review(t, "cms-operator", row);
  await ui.check(marked);
  await ui.press("帶入更正要求");
  await ui.change('dialog[open] input[name="reason_code"]', "請確認期限");
  await ui.change('dialog[open] input[name="internal_note"]', "內部：待主管確認");
  return ui;
}

test("UC-01-C: refusing the impact question sends nothing and keeps both forms as they were", async t => {
  const ui = await question(t, "refuse");
  ui.hooks.refuse = true;
  await ui.press("送出更正要求");
  await delay(50);
  assert.equal(ui.confirmations.length, 1);
  assert.match(ui.confirmations[0], /影響對象：/);
  assert.ok(!ui.confirmations[0].includes("內部："));
  assert.deepEqual(ui.writes, []);
  assert.ok(ui.find(marked).checked && ui.find('dialog[open] input[value="horizon"]').checked);
  assert.equal(ui.find('dialog[open] input[name="reason_code"]').value, "請確認期限");
  assert.equal(ui.find('dialog[open] input[name="internal_note"]').value, "內部：待主管確認");

  ui.hooks.refuse = false;
  await ui.press("送出更正要求");
  await ui.seen("網站通知已送出");
  assert.equal(ui.confirmations.length, 2);
  assert.equal(ui.confirmations[1], ui.confirmations[0], "the second question is the same impact, not one about a draft");
  assert.equal(ui.writes.length, 1);
});

test("UC-01-C: a refused correction request keeps the marked questions for another attempt", async t => {
  const ui = await question(t, "refused");
  ui.hooks.answer = 422;
  await ui.press("送出更正要求");
  await ui.seen("更正要求未送出");
  await ui.press("重新載入");
  await ui.until(() => ui.find(marked), "review after the refusal");
  assert.ok(ui.find(marked).checked);
  assert.equal(ui.confirmations.length, 1);
  assert.match(ui.confirmations[0], /影響對象：/);
  await ui.press("提出更正要求");
  assert.equal(ui.find('dialog[open] input[name="reason_code"]').value, "請確認期限");
  await ui.press("送出更正要求");
  await ui.seen("網站通知已送出");
  assert.deepEqual([ui.writes.length, ui.confirmations.length], [2, 2]);
});

test("UC-01-C: a correction request with a lost answer keeps the marked questions and is not sent again", async t => {
  const ui = await question(t, "answer-lost");
  ui.hooks.lose = true;
  await ui.press("送出更正要求");
  await ui.until(() => ui.writes.length === 1 && ui.find(marked) && ui.text().includes("已有未結要求"), "original request");
  assert.ok(ui.find(marked).checked && ui.button("帶入更正要求").disabled);
  assert.deepEqual([ui.writes.length, ui.confirmations.length], [1, 1]);
});

test("UC-01-C: an unknown result returns to the marked questions once the original is found", async t => {
  const ui = await question(t, "unknown");
  ui.hooks.answer = 503;
  await ui.press("送出更正要求");
  await ui.until(() => ui.find('[data-state="unknown"]'), "unknown result");
  assert.ok(!ui.find(marked) && !ui.button("送出更正要求"), "nothing can be sent while the result is unknown");
  // The request arrives late, as it was sent.
  const [sent] = ui.writes;
  assert.equal((await ask({ method: sent.method, path: sent.url, headers: sent.headers, body: JSON.stringify(sent.body) })).status, 202);
  await ui.press("查詢原筆");
  await ui.until(() => ui.find(marked) && ui.text().includes("已有未結要求"), "original request");
  assert.ok(ui.find(marked).checked && ui.button("帶入更正要求").disabled);
  assert.deepEqual([ui.writes.length, ui.confirmations.length], [1, 1]);
});

test("UC-01-C: leaving the page with a marked question still asks about the draft", async t => {
  const row = await website("submit", ["leave"], { horizon: "三年" });
  const ui = await review(t, "cms-operator", row);
  await ui.check(marked);
  ui.window.location.hash = "/work";
  await ui.until(() => ui.confirmations.length, "draft question");
  assert.deepEqual(ui.confirmations, ["尚有未送出內容。是否保留草稿以便返回？取消將捨棄草稿。"]);
  assert.deepEqual(ui.writes, []);
});

test("UC-01-C: cancelling one application stops the follow-up and says so to the customer", async t => {
  const row = await website("submit", ["cancel"], { horizon: "三年" });
  const application = await website("application", ["cancel"]);
  const ui = await review(t, "cms-operator", row);
  await ui.check('input[aria-label="標記疑點 horizon"]');
  await ui.press("帶入更正要求");
  await ui.change('dialog[open] input[name="reason_code"]', "請確認期限");
  await ui.press("送出更正要求");
  await ui.seen("網站通知已送出");
  await ui.press("客戶取消本次申辦");
  await ui.press("載入可取消的申辦");
  await ui.check('dialog[open] input[name="application"]');
  await ui.change('dialog[open] input[name="cancel_reason"]', "customer_cancelled");
  await ui.change('dialog[open] input[name="cancel_reply"]', "已依您的要求取消本次申辦");
  await ui.press("確認取消此申辦");
  await ui.until(() => ui.writes.at(-1).url.endsWith("/withdrawal") && !ui.text().includes("已有未結要求"), "follow-up stopped");
  assert.equal(ui.writes.at(-1).url, `/api/v1/applications/${application.id}/withdrawal`);
  assert.deepEqual(ui.writes.at(-1).body, { reason_code: "customer_cancelled", note: "已依您的要求取消本次申辦" });
  await ui.seen("申辦已取消，停止追蹤");
  assert.match(ui.confirmations.at(-1), /未釐清的疑點會保留，客戶送新版並完成核對前不可用於新承接/);

  // The question outlives the application. It stays in My Work until a new version is checked.
  assert.match(ui.text(), /疑點尚未釐清，須由新版解除・固定核對第 1 版[^]*申辦已取消，停止追蹤・疑點未釐清/);
  assert.match(ui.text(), /尚未釐清的疑點[^]*目前也沒有向客戶追問[^]*已取消申辦的更正要求　horizon　請確認期限/);
  const work = await login(t, "cms-operator", "/work");
  const item = await work.until(() => work.find(`[id="registration:${row.rid}"]`), "registration in My Work");
  assert.match(item.textContent, /疑點未釐清[^]*提出更正要求，等待客戶送新版/);
  const peer = await review(t, "kyc-reviewer", row);
  assert.match(peer.text(), /horizon　請確認期限/);
  assert.ok(peer.button("完成本次核對").disabled, "nobody inside can answer a question put to the customer");
  await ui.check('input[aria-label="標記疑點 horizon"]');
  await ui.press("帶入更正要求");
  await ui.change('dialog[open] input[name="reason_code"]', "請再次確認期限");
  await ui.press("送出更正要求");
  await ui.seen("等待客戶更正・固定核對第 1 版");
  await website("submit", ["cancel", 2], { horizon: "五年" });
  const fresh = await review(t, "kyc-reviewer", { ...row, version: 2 });
  assert.ok(!fresh.text().includes("尚未釐清的疑點"));
  await fresh.press("完成本次核對");
  await fresh.seen("已完成核對・固定核對第 2 版");
});

test("UC-01-C: a company return shows its source, asks once and outlives the application", async t => {
  const row = await website("submit", ["returned"], { horizon: "三年", purpose: "退休" });
  const application = await website("application", ["returned"]);
  const asked = await website("send_back", [application.id, ["horizon"]]);
  const ui = await review(t, "cms-operator", row);
  assert.match(ui.text(), /等待客戶更正・固定核對第 1 版/);
  const source = () => ui.find('section[aria-label="公司承接退回"]').textContent;
  for (const shown of [asked.decision_id, application.id, "horizon", "併入要求 " + asked.correction_request_id])
    assert.ok(source().includes(shown), shown);
  assert.ok(ui.button("完成本次核對").disabled);
  // The same items again join the request the customer already has.
  const again = await website("send_back", [application.id, ["horizon"]]);
  assert.equal(again.correction_request_id, asked.correction_request_id);

  await website("withdrawn", [application.id]);
  const late = await website("send_back", [application.id, ["purpose"]]);
  assert.deepEqual([late.state, late.held_reason], ["held", "application_closed"]);
  const held = await review(t, "cms-operator", row);
  assert.match(held.text(), /尚未釐清的疑點[^]*已取消申辦的更正要求　horizon[^]*公司承接退回　purpose/);
  assert.match(held.text(), /申辦已結束，未向客戶追問/);
  assert.ok(held.button("完成本次核對").disabled);
  await website("submit", ["returned", 2], { horizon: "五年", purpose: "退休" });
  const fresh = await review(t, "cms-operator", { ...row, version: 2 });
  assert.ok(!fresh.text().includes("尚未釐清的疑點") && fresh.text().includes(late.decision_id));
  await fresh.press("完成本次核對");
  await fresh.seen("已完成核對・固定核對第 2 版");
});

test("UC-01-A: a late conflict about an old version is shown without holding the new one", async t => {
  const row = await website("submit", ["late"], { horizon: "三年" });
  await website("submit", ["late", 2], { horizon: "五年" });
  assert.equal(await website("contradict", ["late", 1]), 409);
  const ui = await review(t, "cms-operator", { ...row, version: 2 });
  assert.match(ui.text(), /來源衝突原件（未覆蓋已收版本）[^]*牴觸第 1 版，已由後續版本取代/);
  assert.ok(!ui.button("完成本次核對").disabled && !ui.text().includes("同版內容衝突"));
  assert.equal(await website("contradict", ["late", 2]), 409);
  const held = await review(t, "cms-operator", { ...row, version: 2 });
  assert.match(held.text(), /待來源釐清/);
  assert.ok(held.button("完成本次核對").disabled);
});

test("UC-01-D: a shared phone needs the person's own evidence and another reviewer", async t => {
  await website("submit", ["known"], { horizon: "三年" });
  const row = await website("submit", ["again"], { shares: "known", horizon: "三年" });
  const supervisor = await login(t, "cms-supervisor", "/customers/" + row.customer);
  await supervisor.seen("身分待釐清，已停止本次新承接");
  const open = await supervisor.until(() => [...supervisor.document.querySelectorAll("button")]
    .find(item => item.textContent.startsWith("核對身分案")), "identity case");
  const caseId = open.textContent.replace("核對身分案 ", "");
  const hint = await website("sign_up_proof", ["again"]);
  const evidence = ui => [...ui.document.querySelectorAll("dt")].find(item => item.textContent === "本人驗證依據").nextElementSibling.textContent;
  const missing = "尚未提供，目前只有聯絡資料相同的提示";
  open.click();
  await supervisor.seen("影響清單");
  assert.equal(evidence(supervisor), missing);
  assert.match(supervisor.text(), /聯絡資料相同不足以認定本人，須先由另一位人員補入本人驗證依據/);
  assert.ok(supervisor.find('input[value="approve"]').disabled && !supervisor.find('input[name="identity_evidence"]'));
  await supervisor.check('input[value="request_changes"]');
  await supervisor.change('input[name="merge_reason"]', "仍無法確認本人");
  await supervisor.press("送出身分判定");
  await supervisor.until(() => supervisor.writes.length === 1 && supervisor.button("核對身分案 " + caseId), "case still open");
  assert.deepEqual(supervisor.writes[0].body, { decision: "request_changes", reason_code: "仍無法確認本人" });

  const operator = await login(t, "cms-operator", "/customers/" + row.customer);
  await operator.press("核對身分案 " + caseId);
  await operator.seen("身分待釐清，等待本人驗證依據");
  assert.ok(!operator.button("送出身分判定"));
  // The request changed the case, not what is known about the person.
  assert.equal(evidence(operator), missing);
  await operator.change('input[name="identity_evidence"]', hint);
  await operator.change('input[name="identity_reason"]', "同一支電話");
  await operator.press("送交覆核");
  await operator.seen("未送出：這是帳號註冊時的驗證紀錄，不能作為本人驗證依據");
  assert.equal(evidence(operator), missing);
  const proof = await website("evidence", ["again"]);
  await operator.change('input[name="identity_evidence"]', proof.asset_id);
  await operator.change('input[name="identity_reason"]', "網站身分驗證完成");
  await operator.press("送交覆核");
  const next = await operator.until(() => [...operator.document.querySelectorAll("button")]
    .find(item => item.textContent.startsWith("核對身分案") && !item.textContent.includes(caseId)), "new case");
  const nextId = next.textContent.replace("核對身分案 ", "");

  await website("holds", ["cms-operator", "cms_operator", "cms_supervisor"]);
  const maker = await login(t, "cms-operator", "/customers/" + row.customer);
  await maker.press("核對身分案 " + nextId);
  await maker.seen("僅限有權限且與提案人不同的覆核人決定待審案件");
  assert.ok(evidence(maker) === proof.asset_id && !maker.button("送出身分判定"));
  await website("holds", ["cms-operator", "cms_operator"]);

  const reviewer = await login(t, "cms-supervisor", "/customers/" + row.customer);
  await reviewer.press("核對身分案 " + nextId);
  await reviewer.seen(proof.asset_id);
  assert.equal(evidence(reviewer), proof.asset_id);
  assert.match(reviewer.text(), /判定理由紀錄（唯讀）[^]*提出依據・\S*?網站身分驗證完成/);
  await reviewer.check('input[value="approve"]');
  await reviewer.change('input[name="merge_reason"]', "本人驗證相符");
  await reviewer.press("送出身分判定");
  await reviewer.until(() => reviewer.writes.length === 1 && !reviewer.text().includes("身分疑似重複"), "merged");
});

test("UC-01-D: conflicting accounts with different contacts open one blocked review in Customer 360", async t => {
  const row = await website("submit", ["distinct_a"], { horizon: "三年" });
  await website("submit", ["distinct_b"], { horizon: "五年" });
  const proof = await website("sign_up_proof", ["distinct_b"]);
  for (let n = 0; n < 2; n++) {
    assert.deepEqual(await website("link_account", ["distinct_a", "distinct_b"]), { status: 409, code: "identity_link_conflict" });
  }
  const page = "/customers/" + row.customer;
  const supervisor = await login(t, "cms-supervisor", page);
  await supervisor.seen("身分待釐清，已停止本次新承接");
  const buttons = () => [...supervisor.document.querySelectorAll("button")].filter(b => b.textContent.startsWith("核對身分案"));
  await supervisor.until(() => buttons().length, "conflict visible");
  assert.equal(buttons().length, 1);
  const label = buttons()[0].textContent;
  await supervisor.press(label);
  await supervisor.seen("尚未提供，帳號連結衝突仍待釐清");
  assert.ok(!supervisor.text().includes(proof) && supervisor.find('input[value="approve"]').disabled);
  await supervisor.check('input[value="request_changes"]');
  await supervisor.change('input[name="merge_reason"]', "仍需本人釐清");
  await supervisor.press("送出身分判定");
  await supervisor.until(() => supervisor.writes.length === 1 && supervisor.button(label), "asked for evidence");
  const operator = await login(t, "cms-operator", page);
  await operator.press(label);
  await operator.seen("尚未提供，帳號連結衝突仍待釐清");
  assert.ok(operator.find('input[name="identity_evidence"]') && !operator.button("送出身分判定"));
  assert.ok(!operator.text().includes(proof));
});

test("UC-01-D: a link conflict with a sign-up proof still hides it from identity evidence and blocks approval", async t => {
  await website("submit", ["link_a"], { horizon: "三年" });
  const row = await website("submit", ["link_b"], { shares: "link_a", horizon: "三年" });
  const hintA = await website("sign_up_proof", ["link_a"]);
  const hintB = await website("sign_up_proof", ["link_b"]);
  const evidence = ui => [...ui.document.querySelectorAll("dt")].find(item => item.textContent === "本人驗證依據").nextElementSibling.textContent;
  const missing = "尚未提供，目前只有聯絡資料相同的提示";

  const supervisor = await login(t, "cms-supervisor", "/customers/" + row.customer);
  const open = await supervisor.until(() => [...supervisor.document.querySelectorAll("button")]
    .find(item => item.textContent.startsWith("核對身分案")), "first identity case");
  const firstCaseId = open.textContent.replace("核對身分案 ", "");
  open.click();
  await supervisor.seen("影響清單");
  await supervisor.check('input[value="request_changes"]');
  await supervisor.change('input[name="merge_reason"]', "仍無法確認本人");
  await supervisor.press("送出身分判定");
  await supervisor.until(() => supervisor.writes.length === 1 && supervisor.button("核對身分案 " + firstCaseId), "case waiting for evidence");

  for (const pair of [["link_b", "link_a"], ["link_a", "link_b"]]) {
    assert.deepEqual(await website("link_account", pair), { status: 409, code: "identity_link_conflict" });
  }

  const after = await login(t, "cms-supervisor", "/customers/" + row.customer);
  await after.press("核對身分案 " + firstCaseId);
  await after.seen("身分待釐清，等待本人驗證依據");
  assert.equal(evidence(after), missing);
  for (const proof of [hintA, hintB]) assert.ok(!after.text().includes(proof));
  assert.ok(!after.find('input[value="approve"]') && !after.button("送出身分判定"));
  assert.ok(![...after.document.querySelectorAll("button")].some(item =>
    item.textContent.startsWith("核對身分案") && !item.textContent.includes(firstCaseId)));
  assert.deepEqual(after.writes, []);
});

test("S00.2: one person's contract, outdated conclusions and related cases by role", async t => {
  const member = await website("member");
  await website("submit", ["member"], { horizon: "三年" });
  await website("submit", ["member", 2], { horizon: "五年" });
  const path = "/customers/" + member.customer_id;
  const ui = await login(t, "cms-operator", path);
  await ui.seen("網站資料第 2 版・待人工核對");
  await ui.seen("資料過期・2 項投資資料結論");
  await ui.seen("網站最新資料尚未核對。完成前不可用於新承接");
  assert.match(ui.text(), /建立具體需求須由客服或業務角色依客戶原問題建立/);
  await ui.until(() => ui.text().includes(member.contract_id), "contract row");
  assert.match(ui.text(), /須由有權角色開啟/);
  const contracts = await login(t, "contract-operator", path);
  await contracts.press("查看契約與權益");
  await contracts.until(() => contracts.window.location.hash === "#/contracts/" + member.contract_id, "contract page");
  assert.deepEqual([...ui.writes, ...contracts.writes], []);
});

test("S00.2: restricted handling follows the screening answer and says nothing about it", async t => {
  const entry = await website("screening", ["member-b"]);
  const path = "/customers/" + entry.customer_id;
  const shown = async () => {
    const ui = await login(t, "cms-operator", path);
    await ui.seen("客戶狀態");
    return ui;
  };
  assert.ok(!(await shown()).text().includes("限制處理中"), "a request without an answer is not a restriction");
  await website("screened", [entry.screening_id, "possible_match"]);
  const ui = await shown();
  const notice = [...ui.document.querySelectorAll('[role="status"]')].filter(item => item.textContent.includes("限制處理中"));
  assert.deepEqual(notice.map(item => item.textContent), ["限制處理中・部分申辦事項由專責處理，請聯繫專責單位。"]);
  for (const secret of [entry.screening_id, "possible_match", "clearance", "AML", "洗錢", "命中"])
    assert.ok(!ui.text().includes(secret), secret);
  assert.equal(await website("released", [entry.application_id]), "approved");
  assert.ok(!(await shown()).text().includes("限制處理中"));
  assert.deepEqual(ui.writes, []);
});

test("the queue separates finished work from an outage", async t => {
  const ui = await login(t, "cms-operator", "/customers?registrations");
  await ui.until(() => ui.find('[aria-label="網站註冊收件"] tbody tr'), "queue");
  await ui.change('select[name="review_state"]', "checked");
  await ui.until(() => [...ui.document.querySelectorAll('[aria-label="網站註冊收件"] tbody tr')].every(item => item.textContent.includes("已完成核對"))
    && ui.find('[aria-label="網站註冊收件"] tbody tr'), "completed rows");
  await ui.change('select[name="review_state"]', "not_accepted");
  await ui.seen("目前沒有待核對資料");
  assert.ok(!ui.find('[data-state="failed"]'));
});

test("UC-01-D: a legacy mixed proposal accepts the independent evidence alone on the same case", async t => {
  const known = await website("submit", ["prior"], { horizon: "三年" });
  const row = await website("submit", ["mixed"], { shares: "prior", horizon: "五年" });
  const { id, asset, proof } = await website("legacy_mixed_case", ["mixed"]);
  const path = "/customers/" + row.customer;
  const label = "核對身分案 " + id;
  const operator = await login(t, "cms-operator", path);
  await operator.press(label);
  await operator.seen("尚無合格依據。請單獨補入本人驗證依據");
  assert.ok(!operator.text().includes(proof) && !operator.text().includes(asset));
  await operator.change('input[name="identity_evidence"]', asset);
  await operator.change('input[name="identity_reason"]', "本人驗證原件");
  await operator.press("送交覆核");
  await operator.until(() => operator.writes.length === 1 && !operator.find("dialog[open]"), "evidence submitted");
  assert.deepEqual(operator.writes[0].body, {
    source_customer_id: row.customer, target_customer_id: known.customer,
    evidence_asset_ids: [asset], reason_code: "本人驗證原件",
  });
  const reviewer = await login(t, "cms-supervisor", path);
  await reviewer.press(label);
  await reviewer.seen("本人驗證原件");
  const field = [...reviewer.document.querySelectorAll("dt")].find(item => item.textContent === "本人驗證依據");
  assert.equal(field.nextElementSibling.textContent, asset);
  assert.ok(!reviewer.text().includes(proof) && !reviewer.find('input[value="approve"]').disabled);
});
