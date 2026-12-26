// UC-11 screens S11.1 to S11.3: the built App in jsdom against the composed API over stdio.
// jsdom has no layout. The 1440x900 rendering is checked in the Windows acceptance environment.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../", import.meta.url);
const repository = fileURLToPath(new URL("../../", admin));
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

async function until(check, what = String(check)) {
  for (let i = 0; i < 1500; i++) {
    const found = check();
    if (found) return found;
    await delay(20);
  }
  assert.fail(what);
}

/** The composed API in one child process. Requests are answered in order. */
async function backend(t) {
  const child = spawn(process.env.PYTHON ?? "python3", ["apps/admin/tests/opportunity_bridge.py"], {
    cwd: repository, stdio: ["pipe", "pipe", "inherit"],
    env: { ...process.env, PYTHONPATH: ".:apps/api/src", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
  });
  t.after(async () => {
    const closed = new Promise(resolve => child.on("close", resolve));
    // Drain queued requests before closing the stdio bridge.
    await turn;
    child.stdin.end();
    await closed;
  });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let turn = Promise.resolve();
  const ask = message => {
    const answer = turn.then(async () => {
      child.stdin.write(JSON.stringify(message) + "\n");
      const { value, done } = await lines.next();
      assert.ok(!done, "the API process stopped");
      return JSON.parse(value);
    });
    turn = answer.catch(() => {});
    return answer;
  };
  const { items: identities } = (await ask({ method: "GET", path: "/internal/platform/dev-identities", headers: {} })).body;
  return {
    http: ask,
    control: async (name, ...args) => (await ask({ control: name, args })).value,
    async api(actor, path, body, version) {
      const headers = { Authorization: identities.find(row => row.key === actor).authorization, "Content-Type": "application/json" };
      if (body) Object.assign(headers, { "Idempotency-Key": crypto.randomUUID(), "If-Match": `"${version}"` });
      return ask({ method: body ? "POST" : "GET", path: `/api/v1${path}`, headers, body: body && JSON.stringify(body) });
    },
    async generate(source) {
      const page = (await this.api("sales-supervisor", `/crm/sources/${source}`)).body;
      const rule = page.rules.find(row => row.number === page.active_rule);
      const done = await this.api("sales-supervisor", `/crm/sources/${source}/generations`, { number: rule.number }, rule.revision);
      assert.equal(done.status, 201, JSON.stringify(done.body));
      return done.body.decisions;
    },
  };
}

/** The whole App as one signed-in person sees it. */
async function open(t, server, actor, hash) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: `https://synthetic.invalid/admin/?as=${actor}#${hash}`, runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const { document } = window;
  // jsdom has no modal top layer. Supply only the missing open and close.
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  window.HTMLElement.prototype.scrollIntoView = () => {};
  window.confirm = () => true;
  Object.defineProperty(window.crypto, "randomUUID", { value: () => crypto.randomUUID() });
  const posts = [];
  const page = { window, document, posts, loseNextAnswer: false };
  window.fetch = async (input, init = {}) => {
    const headers = Object.fromEntries(new Headers(init.headers));
    const method = init.method ?? "GET";
    const result = await server.http({ method, path: String(input), headers, body: init.body });
    if (method === "POST") posts.push({ path: String(input), key: headers["idempotency-key"], body: JSON.parse(init.body), status: result.status });
    if (page.loseNextAnswer && method === "POST") {
      page.loseNextAnswer = false;
      throw new TypeError("synthetic connection loss");
    }
    return Response.json(result.body, { status: result.status, headers: result.etag ? { ETag: result.etag } : {} });
  };
  window.eval(script);
  const region = name => document.querySelector(`[aria-label="${name}"]`);
  const button = (name, root = document) => [...root?.querySelectorAll("button") ?? []].find(node =>
    typeof name === "string" ? node.textContent.trim() === name : name.test(node.textContent));
  const text = (root = document.getElementById("root")) => root?.textContent ?? "";
  Object.assign(page, {
    region, button, text,
    see: (pattern, root) => until(() => pattern.test(text(root?.())), `${pattern} not in: ${text().slice(0, 4000)}`),
    async click(name, root = () => document) {
      const node = await until(() => root() && button(name, root()), `button ${name}`);
      assert.ok(!node.disabled, `${name} is disabled`);
      node.focus();
      node.click();
      return node;
    },
    /** The control inside the label that starts with this text. */
    field(name, root = document) {
      const label = [...root.querySelectorAll("label")].find(node => node.textContent.trim().startsWith(name));
      assert.ok(label, `field ${name}`);
      return label.querySelector("input, select, textarea");
    },
    fill(node, value) {
      const prototype = { INPUT: "HTMLInputElement", SELECT: "HTMLSelectElement", TEXTAREA: "HTMLTextAreaElement" }[node.tagName];
      Object.getOwnPropertyDescriptor(window[prototype].prototype, "value").set.call(node, value);
      node.dispatchEvent(new window.Event(node.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
    },
  });
  return page;
}

/** Taipei wall time for a datetime-local input. */
const taipei = minutes => new Date(Date.now() + 8 * 3_600_000 + minutes * 60_000).toISOString().slice(0, 16);
const DAY = 24 * 60;
const list = ui => () => ui.region("機會來源清單");
const rules = ui => () => ui.region("來源規則與逐筆入選證據");

test("S11.1 previews, dispatches once and explains every exclusion", async t => {
  const server = await backend(t);
  const ui = await open(t, server, "sales-supervisor", "/crm/worklists");
  await ui.see(/生效規則 v1・已分派 0 筆/, list(ui));
  assert.ok(ui.button("待派 6", list(ui)()));
  await ui.click("預覽可分派名單", list(ui));
  await ui.see(/可分派 6 筆、排除或暫緩 0 筆，其中 0 筆接回原案/, list(ui));
  assert.equal(ui.posts.length, 0, "a preview writes nothing");
  await ui.click("產生名單並公平分派", list(ui));
  await ui.see(/已處理 6 筆，分派 6 筆/);
  await until(() => ui.button("進行 6", list(ui)()));

  // The second source: one new case, one joined to the open case, one kept out for lack of consent.
  await ui.click("S02 活動後同意聯絡");
  await until(() => ui.button("待派 1", list(ui)()));
  await ui.click("預覽可分派名單", list(ui));
  await ui.see(/可分派 1 筆、排除或暫緩 2 筆，其中 1 筆接回原案/, list(ui));
  await ui.click("產生名單並公平分派", list(ui));
  await ui.see(/已處理 3 筆，分派 1 筆/);
  const trigger = await ui.click("查看排除原因", list(ui));
  const drawer = () => ui.document.querySelector("dialog[open]");
  await ui.see(/待釐清不等於不適合/, drawer);
  assert.equal(ui.document.activeElement, ui.button(/關閉/, drawer()));
  await ui.click(/缺少有效聯絡同意/, drawer);
  await ui.see(/必要條件.*未通過　有本次用途的聯絡依據.*排除條件/s, drawer);
  await ui.see(/來源資料完整度必要資料齊全負責處理行銷營運/, drawer);
  await ui.click(/已有未結商機/, drawer);
  const original = await until(() => drawer().querySelector('a[href^="#/crm/opportunities/"]'));
  await ui.click(/關閉/, drawer);
  await until(() => !drawer());
  assert.equal(ui.document.activeElement, trigger);

  // The filter survives a visit to the case, and the case shows both sources.
  await ui.click("已排除 2", list(ui));
  ui.window.location.hash = original.getAttribute("href");
  await ui.see(/來源事件 2 筆/);
  await ui.see(/S01・.*（原始來源）.*S02・/s);
  ui.window.location.hash = "#/crm/worklists";
  await until(() => ui.button("已排除 2", list(ui)())?.getAttribute("aria-pressed") === "true");
});

test("S11.1 tells an empty list, a failed feed, an undecided rule and a contact stop apart", async t => {
  const server = await backend(t);
  await server.control("undecided", "S07");
  const ui = await open(t, server, "sales-supervisor", "/crm/worklists");
  await ui.click("S03 線上升標準");
  await ui.see(/本次規則沒有符合者。資料時點.*可查看排除原因，不能繞過條件補名單/, list(ui));

  await ui.click("S07 客戶主動提出");
  await ui.see(/僅可檢視試算名單，不會分派：政策參數待公司核定，只可試算/, list(ui));
  assert.ok(ui.button("預覽可分派名單", list(ui)()).disabled);
  assert.ok(list(ui)().querySelectorAll("tbody tr").length > 0, "the trial list stays readable");

  await server.control("feed", true);
  await ui.click("S01 新客留資");
  await ui.see(/來源尚未更新，候選數不可計算/, list(ui));
  assert.ok(ui.button("待派 不可計算", list(ui)()) && ui.button("預覽可分派名單", list(ui)()).disabled);
  assert.doesNotMatch(ui.text(list(ui)()), /本次規則沒有符合者/);
  await server.control("feed", false);
  await ui.click("重新載入", list(ui));
  await until(() => ui.button("待派 6", list(ui)()));

  const page = (await server.api("sales-supervisor", "/crm/sources/S01")).body;
  await server.control("stop", page.preview[0].customer_id);
  await ui.click("S02 活動後同意聯絡");
  await ui.click("S01 新客留資");
  await until(() => ui.button("待派 5", list(ui)()));
  await ui.click("查看排除原因", list(ui));
  await ui.see(/客戶要求停止聯絡　1 筆/, () => ui.document.querySelector("dialog[open]"));
});

test("S11.1 shows salespeople only their own cases and other roles nothing", async t => {
  const server = await backend(t);
  await server.generate("S01");
  const seller = await open(t, server, "sales", "/crm/worklists");
  await seller.see(/已分派 3 筆/, list(seller));
  for (const name of ["預覽可分派名單", "查看排除原因", "建立下一版草稿", "試算這個版本"]) assert.ok(!seller.button(name), name);
  assert.ok(!seller.button(/待派/, list(seller)()));
  const own = (await server.api("sales", "/crm/sources/S01")).body.decisions.map(row => row.opportunity_id);
  const all = (await server.api("sales-supervisor", "/crm/sources/S01")).body.decisions.map(row => row.opportunity_id);
  const foreign = await open(t, server, "sales", `/crm/opportunities/${all.find(id => !own.includes(id))}`);
  await foreign.see(/此資源超出你的授權範圍/);
  assert.ok(!foreign.region("機會詳情與聯絡結果"));
  const marketing = await open(t, server, "marketing", "/crm/worklists");
  await until(() => marketing.document.querySelector(".screen"));
  await marketing.see(/工作清單沒有待辦。/);
  assert.ok(!marketing.region("業務機會中心"));
});

test("S11.3 drafts, tries out, samples and approves with a second supervisor", async t => {
  const server = await backend(t);
  const ui = await open(t, server, "sales-supervisor", "/crm/worklists");
  await ui.click("建立下一版草稿", rules(ui));
  const form = () => rules(ui)().querySelector("form.m10-source-form");
  await until(form);
  ui.fill(ui.field("生效時間", form()), taipei(2 * DAY));
  ui.fill(ui.field("需求觀察窗口", form()), "");
  await ui.click("儲存草稿", form);
  await ui.see(/v2・草稿.*尚未生效，名單不會派給業務/s, rules(ui));
  await ui.see(/需求觀察窗口（天）待公司核定（TBD）　v1 為 90/, rules(ui));
  assert.equal(ui.posts.at(-1).body.settings.observation_window_days, null);

  await ui.click("試算這個版本", rules(ui));
  await ui.see(/試算結果・.*6 筆僅供審閱，沒有分派，也沒有聯絡客戶/s, rules(ui));
  assert.equal((await server.api("sales-supervisor", "/crm/sources/S01")).body.decisions.length, 0);
  const sample = () => ui.region("抽樣與送覆核");
  await ui.click("送規則覆核", sample);
  await ui.see(/至少核對一筆候選/, sample);
  const [first, second] = sample().querySelectorAll("tbody tr");
  ui.fill(first.querySelector("select"), "misjudged");
  await ui.click("送規則覆核", sample);
  await ui.see(/的誤判或缺漏原因/, sample);
  ui.fill(first.querySelector("input"), "客戶只索取簡章");
  ui.fill(second.querySelector("select"), "valid");
  ui.fill(sample().querySelector("textarea"), "人工核對兩筆");
  await ui.click("送規則覆核", sample);
  await ui.see(/抽樣不合格客戶 \w{8}：客戶只索取簡章/, rules(ui));

  // The maker revises the same draft. The earlier trial and sample no longer apply.
  await ui.click("修改草稿", rules(ui));
  ui.fill(ui.field("需求觀察窗口", form()), "90");
  await ui.click("儲存修改", form);
  await ui.see(/v2・草稿/, rules(ui));
  assert.ok(!ui.region("試算結果"));
  await ui.click("試算這個版本", rules(ui));
  await until(sample);
  ui.fill(sample().querySelector("tbody select"), "valid");
  ui.fill(sample().querySelector("textarea"), "重新核對");
  await ui.click("送規則覆核", sample);
  await ui.see(/已送覆核。提出人不能核定自己的版本/, rules(ui));
  assert.ok(!ui.button("核准生效排程") && !ui.button("修改草稿"));

  const checker = await open(t, server, "sales-supervisor-2", "/crm/worklists");
  await checker.see(/v2・待核定/, rules(checker));
  assert.ok(checker.button("退回", rules(checker)()).disabled, "a return needs its reason");
  await checker.click("核准生效排程", rules(checker));
  await checker.see(/v2・已核准，待生效/, rules(checker));
  await checker.see(/生效規則 v1/, list(checker));
  const history = [...rules(checker)().querySelectorAll("a")].find(node => node.textContent === "查看歷史結果");
  checker.window.location.hash = history.getAttribute("href");
  await checker.see(/只顯示規則 v2 的原批次/);
  await checker.see(/規則 v2 尚無已分派 cohort/);
});

test("S11.3 stops a version that reads data not approved for the purpose", async t => {
  const server = await backend(t);
  const ui = await open(t, server, "sales-supervisor", "/crm/worklists");
  await ui.click("S03 線上升標準");
  await ui.click("建立下一版草稿", rules(ui));
  const form = () => rules(ui)().querySelector("form.m10-source-form");
  await until(form);
  ui.fill(ui.field("生效時間", form()), taipei(2 * DAY));
  form().querySelector('input[value="portfolio_profit"]').click();
  await ui.click("儲存草稿", form);
  await ui.see(/資料用途不符投資獲利：獲利資料未核准用於篩選業務機會/, rules(ui));
  assert.ok(ui.button("試算這個版本", rules(ui)()).disabled);
  await ui.click("修改草稿", rules(ui));
  form().querySelector('input[value="portfolio_profit"]').click();
  await ui.click("儲存修改", form);
  await until(() => !/資料用途不符/.test(ui.text(rules(ui)())));
  assert.ok(!ui.button("試算這個版本", rules(ui)()).disabled);
});

/** An S03 case of one online member, opened by the salesperson who owns it. */
async function upgradeCase(t) {
  const server = await backend(t);
  const customer = await server.control("member", "online");
  const row = (await server.generate("S03")).find(item => item.customer_id === customer);
  assert.equal(row.reason, "assigned");
  const seller = (await server.api("sales", "/crm/sources/S03")).body.decisions.length ? "sales" : "sales-2";
  const path = `/crm/opportunities/${row.opportunity_id}/source-case`;
  const ui = await open(t, server, seller, `/crm/opportunities/${row.opportunity_id}`);
  const contact = () => ui.region("聯絡結果");
  await until(contact);
  const reopen = async () => {
    const hash = ui.window.location.hash;
    ui.window.location.hash = "#/crm/worklists";
    await until(() => ui.region("業務機會中心"));
    ui.window.location.hash = hash;
    await until(() => ui.region("機會詳情與聯絡結果"));
  };
  return { server, customer, seller, path, ui, contact, reopen, read: async () => (await server.api(seller, path)).body };
}

test("S11.2 records contacts, waits for the customer and offers only after a confirmed need", async t => {
  const { server, ui, contact, reopen, read } = await upgradeCase(t);
  await ui.see(/待聯絡這次要確認：合成提問/);
  await ui.see(/需求與服務差距原方案未包含標準/);
  assert.ok(ui.button("送需求評估").disabled && ui.button("提出固定報價").disabled);
  await ui.see(/提出報價前須排除：尚未確認客戶需求/);
  await ui.click("儲存聯絡結果", contact);
  await ui.see(/有 2 個欄位需要修正/, contact);
  await ui.click(/前往第一個錯誤/, contact);
  assert.equal(ui.document.activeElement, ui.field("聯絡結果", contact()));

  ui.fill(ui.field("聯絡結果", contact()), "deferred");
  ui.fill(ui.field("下一步", contact()), "客戶約定下週再談");
  await ui.click("儲存聯絡結果", contact);
  await ui.see(/暫緩須有約定的再接洽時間/, contact);
  assert.equal(ui.posts.length, 0, "nothing incomplete is sent");
  ui.fill(ui.field("約定再接洽時間", contact()), taipei(7 * DAY));
  await ui.click("儲存聯絡結果", contact);
  await ui.see(/等客戶回覆約定時間.*客戶約定下週再談/);
  await until(() => ui.field("聯絡結果", contact()).value === "");

  ui.fill(ui.field("聯絡結果", contact()), "interested");
  ui.fill(ui.field("聯絡時間", contact()), taipei(-5));
  ui.fill(ui.field("通路", contact()), "phone");
  ui.fill(ui.field("主要需求", contact()), "客戶希望每月說明研究");
  ui.fill(ui.field("下一步", contact()), "送需求評估");
  await ui.click("儲存聯絡結果", contact);
  await ui.see(/已確認需求客戶希望每月說明研究/);
  await ui.click("送需求評估");
  await ui.see(/已送需求評估・/);
  // What can be introduced is not yet what can be quoted.
  await ui.see(/目標服務再評估：尚未提供\s*（報價前須完成）/);
  await ui.see(/提出報價前須排除：尚未完成目標服務再評估，不能報價/);
  assert.ok(ui.button("提出固定報價").disabled);
  await server.control("reassess", "online", "standard");
  await reopen();
  await ui.see(/目標服務再評估：有效/);
  await ui.click("提出固定報價");
  await ui.see(/已提出固定報價・.*由客戶在申辦流程確認/);
  assert.ok(ui.button("提出固定報價").disabled);
  assert.deepEqual((await read()).contacts.map(row => row.outcome), ["interested", "deferred"]);

  // Ending this goal asks once more, stops the work and keeps the contract.
  const end = () => ui.region("結束本次機會");
  ui.fill(ui.field("結束原因", end()), "withdrawn");
  await ui.click("檢查結束機會", end);
  await ui.see(/請填客戶撤回的時間/);
  ui.fill(ui.field("結束原因", end()), "declined");
  await ui.click("檢查結束機會", end);
  await ui.see(/以「客戶拒絕」結束本次機會並停止相關待辦。原契約與原服務不變/);
  await ui.click("確認結束本次機會");
  await ui.see(/已終止.*本次目標因「客戶拒絕」結束。原服務與原契約不受影響/s);
  assert.ok(!contact() && !ui.button("提出固定報價"));
  assert.equal((await read()).original_service_active, true);
});

const isSeller = async (server, path) => (await server.api("sales", path)).status === 200 ? "sales" : "sales-2";

/** Records on the contact form what the customer asked for. */
async function recordNeed(ui, contact, need) {
  ui.fill(ui.field("聯絡結果", contact()), "interested");
  ui.fill(ui.field("聯絡時間", contact()), taipei(-1));
  ui.fill(ui.field("通路", contact()), "phone");
  ui.fill(ui.field("主要需求", contact()), need);
  ui.fill(ui.field("下一步", contact()), "送需求評估");
  await ui.click("儲存聯絡結果", contact);
}

test("S11.2 a refusal takes a new question to reopen, and the new case names the refused one", async t => {
  const { server, customer, seller, path, ui, read } = await upgradeCase(t);
  assert.ok(![...ui.document.querySelectorAll("dt")].some(node => node.textContent === "原案"), "the first case continues nothing");
  const first = path.split("/")[3];
  const closed = await server.api(seller, path, { action: "close_failed", outcome: "declined" }, (await read()).opportunity.version);
  assert.equal(closed.status, 200);

  // The same question delivered again joins the finished case.
  await server.control("ask", "S03", customer, false);
  const board = await open(t, server, "sales-supervisor", "/crm/worklists");
  await board.click("S03 線上升標準");
  await board.click("預覽可分派名單", list(board));
  await board.see(/可分派 0 筆、排除或暫緩 1 筆，其中 1 筆接回原案/, list(board));
  await board.click("查看排除原因", list(board));
  const drawer = () => board.document.querySelector("dialog[open]");
  await board.click(/上次機會已處理同一需求，須有客戶新的要求/, drawer);
  await board.see(/排除條件.*未通過　不是上次機會已處理的需求/s, drawer);
  await board.see(/上次同目的機會S03・因「客戶拒絕」結束・/, drawer);
  assert.ok(drawer().querySelector(`a[href="#/crm/opportunities/${first}"]`));
  const [old] = await server.generate("S03");
  assert.deepEqual([old.reason, old.linked_opportunity_id], ["need_already_answered", first]);

  await server.control("ask", "S03", customer, true);
  const [row] = await server.generate("S03");
  assert.equal(row.reason, "assigned");
  const owner = await isSeller(server, `/crm/opportunities/${row.opportunity_id}/source-case`);
  for (const actor of [owner, "sales-supervisor"]) {
    const next = await open(t, server, actor, `/crm/opportunities/${row.opportunity_id}`);
    await next.see(/原案S03・因「客戶拒絕」結束・/);
    // Naming the case gives nobody a page they may not open.
    const link = next.document.querySelector(`a[href="#/crm/opportunities/${first}"]`);
    if (actor === "sales-supervisor" || owner === seller) {
      next.window.location.hash = link.getAttribute("href");
      await next.see(/本次目標因「客戶拒絕」結束/);
    } else {
      assert.equal(link, null);
      await next.see(/由其他承辦負責，請洽業務主管/);
    }
  }
});

test("S11.2 stops the assessment and the offer once the customer already has the service", async t => {
  const { server, customer, ui, contact, reopen } = await upgradeCase(t);
  await recordNeed(ui, contact, "客戶希望每月說明研究");
  await until(() => !ui.button("送需求評估").disabled);
  await server.control("hold", customer, "standard");
  await reopen();
  await ui.see(/需求與服務差距原方案已包含，先依原案履約/);
  await ui.see(/提出報價前須排除：原方案已包含此服務/);
  assert.ok(ui.button("送需求評估").disabled && ui.button("提出固定報價").disabled);
});

test("S11.2 quotes a lead only after its need is recorded", async t => {
  const server = await backend(t);
  const [row] = await server.generate("S01");
  const seller = await isSeller(server, `/crm/opportunities/${row.opportunity_id}/source-case`);
  const ui = await open(t, server, seller, `/crm/opportunities/${row.opportunity_id}`);
  const contact = () => ui.region("聯絡結果");
  await until(contact);
  await ui.see(/已確認需求尚未確認/);
  await ui.see(/提出報價前須排除：尚未確認客戶需求/);
  assert.ok(ui.button("送需求評估").disabled && ui.button("提出固定報價").disabled);
  await recordNeed(ui, contact, "客戶想訂閱線上研究");
  await ui.see(/已確認需求客戶想訂閱線上研究/);
  await until(() => !ui.button("提出固定報價").disabled && !ui.button("送需求評估").disabled);
});

test("S11.2 pauses for an unsolved service problem and for missing capacity", async t => {
  const { server, customer, ui, contact, reopen } = await upgradeCase(t);
  await server.control("reassess", "online", "standard");
  const complaint = await server.control("complaint", customer);
  await reopen();
  await ui.see(/原服務問題未解服務案 \w{8}・處理中先交客服完成原服務，不以此問題推銷加價方案/);
  assert.equal(ui.document.querySelector(`a[href="#/support/${complaint}"]`).textContent, `服務案 ${complaint.slice(0, 8)}`);
  assert.ok(!contact() && ui.button("提出固定報價").disabled);
  await server.control("solve", complaint);
  await reopen();
  await ui.see(/原問題已處理，待客戶確認仍有需求/);
  assert.ok(ui.button("提出固定報價").disabled);
  ui.fill(ui.field("聯絡結果", contact()), "interested");
  ui.fill(ui.field("聯絡時間", contact()), taipei(0));
  ui.fill(ui.field("通路", contact()), "phone");
  ui.fill(ui.field("主要需求", contact()), "客戶仍希望每月說明研究");
  ui.fill(ui.field("下一步", contact()), "確認容量");
  await ui.click("儲存聯絡結果", contact);
  // The minute typed can still be before the complaint was solved; the server uses its own record time.
  await until(() => !ui.button("提出固定報價").disabled);

  await server.control("capacity", "unknown");
  await reopen();
  await ui.see(/服務容量無法確認，不得承諾開始日/);
  assert.ok(ui.button("提出固定報價").disabled);
  await server.control("capacity", null);
  await reopen();
  await until(() => !ui.button("提出固定報價").disabled);
});

test("S11.2 keeps the draft when someone else changed the case and never repeats an unknown result", async t => {
  const { server, seller, path, ui, contact, read } = await upgradeCase(t);
  const version = (await read()).opportunity.version;
  ui.fill(ui.field("聯絡結果", contact()), "unreachable");
  ui.fill(ui.field("下一步", contact()), "明天再撥");
  const other = await server.api(seller, path, { action: "record_outcome", outcome: "unreachable", next_step: "另一視窗已記錄" }, version);
  assert.equal(other.status, 200);
  await ui.click("儲存聯絡結果", contact);
  await ui.see(/他人已修改此物件/);
  assert.equal(ui.posts.at(-1).status, 412);
  await ui.click("比較差異");
  await ui.see(/下一步—另一視窗已記錄（已變更）/);
  assert.equal(ui.field("下一步", contact()).value, "明天再撥");
  assert.ok(ui.button("儲存聯絡結果").disabled, "nothing is sent before the comparison");
  await ui.click("重新套入仍有效內容");
  await until(() => !ui.button("儲存聯絡結果").disabled);
  assert.equal(ui.field("下一步", contact()).value, "明天再撥");

  ui.loseNextAnswer = true;
  await ui.click("儲存聯絡結果", contact);
  await ui.see(/結果未知.*確認未成立前不可重送/s);
  assert.ok(ui.button("儲存聯絡結果").disabled && ui.button("檢查結束機會").disabled);
  // Leaving the page does not lose the open command.
  const hash = ui.window.location.hash;
  ui.window.location.hash = "#/crm/worklists";
  await until(() => ui.region("業務機會中心"));
  ui.window.location.hash = hash;
  await until(contact);
  await ui.see(/結果未知/);
  await ui.click("查詢原筆");
  await until(() => !/結果未知/.test(ui.text()));
  const [lost, asked] = ui.posts.slice(-2);
  assert.ok(lost.key && lost.key === asked.key);
  assert.deepEqual((await read()).contacts.map(row => row.next_step), ["明天再撥", "另一視窗已記錄"]);
  assert.equal(ui.field("下一步", contact()).value, "");

  // Looking up another command leaves the unsent contact result alone.
  ui.fill(ui.field("聯絡結果", contact()), "interested");
  ui.fill(ui.field("聯絡時間", contact()), taipei(-1));
  ui.fill(ui.field("通路", contact()), "phone");
  ui.fill(ui.field("主要需求", contact()), "客戶希望每月說明研究");
  ui.fill(ui.field("下一步", contact()), "送需求評估");
  await ui.click("儲存聯絡結果", contact);
  await until(() => !ui.button("送需求評估").disabled);
  ui.fill(ui.field("下一步", contact()), "尚未送出的草稿");
  ui.loseNextAnswer = true;
  await ui.click("送需求評估");
  await ui.see(/結果未知/);
  await ui.click("查詢原筆");
  await ui.see(/已送需求評估・/);
  assert.equal(ui.field("下一步", contact()).value, "尚未送出的草稿");
});

test("S11.2 lets only a supervisor correct a misfiled case and links the service case", async t => {
  const server = await backend(t);
  const row = (await server.generate("S07")).find(item => item.reason === "assigned");
  const seller = (await server.api("sales", `/crm/opportunities/${row.opportunity_id}/source-case`)).status === 200 ? "sales" : "sales-2";
  const own = await open(t, server, seller, `/crm/opportunities/${row.opportunity_id}`);
  await until(() => own.region("聯絡結果"));
  assert.ok(!own.region("更正分類"));
  const ui = await open(t, server, "sales-supervisor", `/crm/opportunities/${row.opportunity_id}`);
  const form = () => ui.region("更正分類");
  await until(form);
  assert.ok(!ui.region("聯絡結果") && !ui.region("結束本次機會"));
  await ui.click("檢查更正分類", form);
  assert.ok(!ui.region("確認結束機會"), "a correction needs its reason");
  ui.fill(ui.field("更正原因", form()), "客戶問的是登入問題");
  await ui.click("檢查更正分類", form);
  await ui.click("確認結束本次機會");
  await ui.see(/分類更正：屬於服務問題，轉服務案・客戶問的是登入問題/);
  assert.ok(ui.document.querySelector('a[href^="#/support/"]'));
  assert.ok(!form());
});
