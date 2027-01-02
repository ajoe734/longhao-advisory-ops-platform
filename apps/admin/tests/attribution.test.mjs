// UC-12 screens S12.1 to S12.4: the built App in jsdom against the composed API over stdio.
// jsdom has no layout. The 1440x900 rendering is in attribution-layout.test.mjs, for a host with Chrome.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { backend } from "./opportunity-host.mjs";

const admin = new URL("../", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const host = t => backend(t, "attribution_bridge.py");

async function until(check, what = String(check)) {
  for (let i = 0; i < 1500; i++) {
    const found = check();
    if (found) return found;
    await delay(20);
  }
  assert.fail(what);
}

/** The whole App as one signed-in person sees it. */
async function open(t, server, actor, hash) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: `https://synthetic.invalid/admin/?as=${actor}#${hash}`, runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const { document } = window;
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  window.HTMLElement.prototype.scrollIntoView = () => {};
  window.confirm = () => true;
  Object.defineProperty(window.crypto, "randomUUID", { value: () => crypto.randomUUID() });
  const posts = [];
  const page = { document, posts, loseNextAnswer: false };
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
  return Object.assign(page, {
    region, button, text,
    see: (pattern, root) => until(() => pattern.test(text(root?.())), `${pattern} not in: ${text(root?.()).slice(0, 3000)}`),
    async click(name, root = () => document) {
      const node = await until(() => root() && button(name, root()), `button ${name}`);
      assert.ok(!node.disabled, `${name} is disabled`);
      node.click();
      return node;
    },
    fill(node, value) {
      assert.ok(node, `field for ${value}`);
      const prototype = { INPUT: "HTMLInputElement", SELECT: "HTMLSelectElement", TEXTAREA: "HTMLTextAreaElement" }[node.tagName];
      Object.getOwnPropertyDescriptor(window[prototype].prototype, "value").set.call(node, value);
      node.dispatchEvent(new window.Event(node.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
    },
  });
}

const taipei = minutes => new Date(Date.now() + 8 * 3_600_000 + minutes * 60_000).toISOString().slice(0, 16);
const DAY = 24 * 60;
const at = (ui, name) => () => ui.region(name);

test("S12.1 previews the load, keeps what exceeds capacity and continues the same batch", async t => {
  const server = await host(t);
  const ui = await open(t, server, "sales-supervisor", "/crm/worklists");
  const list = at(ui, "機會來源清單"), load = at(ui, "承辦容量與分層");
  await ui.click("預覽可分派名單", list);
  await ui.see(/各業務承接數與客群難度.*預計新增.*初次接觸 3.*初次接觸 3/s, load);
  assert.equal(ui.posts.length, 0, "a preview writes nothing");
  load().querySelector('input[type="checkbox"]').click();
  const limits = await until(() => load().querySelectorAll('input[type="number"]').length === 2 && load().querySelectorAll('input[type="number"]'));
  ui.fill(limits[0], "1");
  ui.fill(limits[1], "2");
  await ui.click("產生名單並公平分派", list);
  await ui.see(/已處理 3 筆，分派 3 筆。容量不足，仍有 3 筆待派/);
  await until(() => ui.button("待派 3", list()) && ui.button("進行 3", list()));
  await ui.click("預覽可分派名單", list);
  await ui.click("產生名單並公平分派", list);
  await until(() => ui.button("待派 0", list()) && ui.button("進行 6", list()));
  assert.equal((await server.api("sales-supervisor", "/crm/sources/S01/cohorts")).body.cohorts[0].assigned, 6);
});

test("S12.1 says nobody can take the batch, and assigns nothing", async t => {
  const server = await host(t);
  await server.control("nobody", true);
  const ui = await open(t, server, "sales-supervisor", "/crm/worklists");
  const list = at(ui, "機會來源清單");
  await ui.click("預覽可分派名單", list);
  await ui.see(/無可用承辦。本批 6 筆保留待派/, list);
  assert.ok(ui.button("產生名單並公平分派", list()).disabled);
});

test("S12.1 hands a departed owner's case over, then reviews a duplicate independently", async t => {
  const server = await host(t);
  const rows = await server.generate("S01");
  const people = await server.control("people");
  const row = rows.find(item => item.owner_id === people.sales);
  const path = `/crm/opportunities/${row.opportunity_id}`;
  await server.control("leave", "sales");

  const former = await open(t, server, "sales", path);
  await former.see(/此資源超出你的授權範圍/);
  const ui = await open(t, server, "sales-supervisor", "/crm/worklists");
  const list = at(ui, "機會來源清單");
  await ui.see(/轉交中：3 筆的承辦已離職，權限已停止/, list);
  await ui.click("待轉交 3", list);

  const review = await open(t, server, "sales-supervisor", path);
  const form = at(review, "申請轉交");
  await review.see(/原承辦 .* 已離職，權限已停止/);
  await until(form);
  review.fill(form().querySelector("select"), people["sales-2"]);
  review.fill(form().querySelector("textarea"), "原承辦離職，待回電");
  await review.click("檢查轉交", form);
  await review.see(/原指派日、分母與聯絡紀錄不變/);
  await review.click("核准轉交");
  await review.see(/轉交紀錄.*原承辦離職，待回電/s);

  const owner = await open(t, server, "sales-2", path);
  const ask = at(owner, "申請分母更正");
  await until(ask);
  owner.fill(ask().querySelector("input"), "同一申請重複匯入");
  await owner.click("送出更正申請", ask);
  await owner.see(/分母更正申請・待覆核.*覆核前原分母不變/s);
  assert.ok(!owner.region("更正分類"), "the applicant cannot approve it");
  const checker = await open(t, server, "sales-supervisor-2", path);
  const approve = at(checker, "更正分類");
  await until(approve);
  checker.fill(approve().querySelector("input"), "核對匯入批次屬實");
  await checker.click("檢查更正分類", approve);
  await checker.click("確認結束本次機會");
  await checker.see(/分母更正申請・已核准.*核對匯入批次屬實/s);
});

test("S12.1 and S12.3 show a failed read with its reference and recover", async t => {
  const server = await host(t);
  await server.control("feed", true);
  const ui = await open(t, server, "sales-supervisor", "/crm/worklists");
  const list = at(ui, "機會來源清單");
  await ui.see(/來源尚未更新，候選數不可計算/, list);
  await server.control("feed", false);
  await ui.click("重新載入", list);
  await until(() => ui.button("待派 6", list()));
});

test("S12.2 claims from listed records, survives a lost answer, and is returned for evidence", async t => {
  const server = await host(t);
  const deal = await server.control("deal", false);
  const ui = await open(t, server, deal.seller, deal.path);
  const panel = at(ui, "成交歸屬、爭議與獎金連結"), claim = at(ui, "提交歸因");
  await ui.see(/計獎政策未核定（TBD）/, panel);
  await until(claim);
  assert.equal(claim().querySelectorAll('input:not([type="radio"]):not([type="checkbox"])').length, 0, "no number is typed");
  await ui.click("提交歸因", claim);
  await ui.see(/請勾選成交前的活動紀錄/, claim);
  assert.equal(ui.posts.length, 0);
  claim().querySelector('input[type="checkbox"]').click();
  ui.loseNextAnswer = true;
  await ui.click("提交歸因", claim);
  await ui.see(/結果未知/, panel);
  await ui.click("查詢原筆", panel);
  await ui.see(/已查回原操作結果/, panel);
  assert.equal(new Set(ui.posts.map(row => row.key)).size, 1, "the lookup repeats the original command");
  assert.equal(ui.posts.length, 2);
  await ui.see(/裁定權限不足：轉交無利益衝突的業務主管/, panel);

  const other = await open(t, server, deal.other, deal.path);
  await other.see(/此資源超出你的授權範圍/);
  assert.ok(!other.region("成交歸屬、爭議與獎金連結"));

  const review = await open(t, server, "sales-supervisor", deal.path);
  const back = at(review, "退回補證");
  await until(back);
  review.fill(back().querySelector("textarea"), "客戶回覆原件");
  await review.click("退回補證", back);
  await review.see(/補證中.*缺件：客戶回覆原件/s);
  assert.ok(!review.region("退回補證"), "one request at a time");

  const ruling = at(review, "裁定歸屬");
  review.fill(ruling().querySelector('select[name="person"]'), deal.seller_id);
  await review.click("送出裁定", ruling);
  await review.see(/歸屬已生效/);
  await review.see(/實際促成人.*歸因狀態已核准/s);
  assert.ok(!review.region("裁定歸屬"));
});

test("S12.2 lists an unconfirmed deal and freezes a disputed one", async t => {
  const server = await host(t);
  const deal = await server.control("deal", true);
  const ui = await open(t, server, deal.seller, deal.path);
  await ui.see(/待確認交易.*尚缺：.*原付款結果待查.*契約尚未生效/s);
  assert.ok(!ui.region("提交歸因"));
  await server.control("settle");
  await server.control("claim");

  const review = await open(t, server, "sales-supervisor", deal.path);
  const ruling = at(review, "裁定歸屬");
  await until(ruling);
  review.fill(ruling().querySelector('select[name="decision"]'), "dispute");
  await review.click("送出裁定", ruling);
  await review.see(/爭議中.*有爭議的獎金已凍結。客戶服務不中止/s);
});

test("S12.2 shows a refund beside the original deal and batch", async t => {
  const server = await host(t);
  const deal = await server.control("deal", false);
  await server.control("claim");
  await server.control("approve");
  const amount = await server.control("refund");
  const after = await open(t, server, "sales-supervisor", deal.path);
  await after.see(new RegExp(`已生效後退費.*原歸屬與原批次保留.*調整金額 \\$${amount}`, "s"));
  await after.see(/獎金明細由財會與受領人查閱/);
});

test("S12.3 tells immature, mature and mixed batches apart and never ranks across sources", async t => {
  const server = await host(t);
  await server.generate("S01");
  const early = await open(t, server, "sales-supervisor", "/crm/funnel");
  await early.see(/尚未成熟：6 筆仍在觀察期，預計成熟日/);
  await server.control("later", 8);
  const ui = await open(t, server, "sales-supervisor", "/crm/funnel");
  await ui.see(/正常成熟批次/);
  await ui.see(/原分母 6・更正排除 0・有效分母 6/);
  await ui.see(/未聯絡 6 筆.*降價留存：沒有資料來源，無法判定/s);
  await ui.see(/履約及取得成本未入帳，待財會結算實際貢獻暫估，成本結算前不可計算/);
  await ui.see(/業務未執行（未聯絡）6業務主管/);
  await ui.see(/整批名單，含未聯絡、拒絕、退款與流失/);
  [...ui.document.querySelectorAll("label")].find(node => /顯示不同來源合計/.test(node.textContent)).querySelector("input").click();
  await ui.see(/不以混合轉換率比較業務能力.*合計6.*不合計，請看各來源/s);

  const marketing = await open(t, server, "marketing", "/crm/funnel");
  await marketing.see(/正常成熟批次/);
  assert.doesNotMatch(marketing.text(), /實收|整批名單，含未聯絡/);
});

test("S12.3 stops a rule after a serious misdispatch and starts its replacement from the earlier version", async t => {
  const server = await host(t);
  await server.generate("S01");
  const ui = await open(t, server, "sales-supervisor", "/crm/worklists");
  const stop = at(ui, "停止新派案");
  await until(stop);
  ui.fill(stop().querySelector("input"), "誤派原服務問題");
  await ui.click("停止新派案", stop);
  await ui.see(/已停止新派案.*誤派原服務問題.*已派名單保留原版本/s);
  await until(() => ui.button("預覽可分派名單")?.disabled);
  await until(() => ui.button("進行 6"));
});

test("S12.4 separates served, lapsed and held customers, and one claim opens one case", async t => {
  const server = await host(t);
  const pool = await server.control("pool");
  const ui = await open(t, server, "sales", "/ownership/pool");
  await until(() => ui.button("有效自助客戶 1") && ui.button("待再開發 1") && ui.button("受限待處理 1"));
  await ui.click("受限待處理 1");
  await ui.see(/受限（不可促銷）/);
  assert.doesNotMatch(ui.document.querySelector(".m11-panel").textContent, /aml|申訴|退款|法遵/i);
  await ui.click("有效自助客戶 1");
  await ui.see(/官網自助，公司維護.*已結束.*合併後仍有涵蓋，不可回收為流失/s);

  await ui.click("待再開發 1");
  const rival = await open(t, server, "sales-2", "/ownership/pool");
  await rival.click("待再開發 1");
  for (const page of [ui, rival]) {
    const due = await until(() => page.document.querySelector('.m11-panel tbody input[type="datetime-local"]'));
    page.fill(due, taipei(DAY));
  }
  await ui.click("認領");
  await until(() => ui.button("待再開發 0") && ui.button("已認領 1"));
  await rival.click("認領");
  await rival.see(/本次未認領；請重新整理名單/);

  await ui.click("已認領 1");
  await ui.click("聯絡依據與既有機會");
  const detail = at(ui, "客戶再開發"), form = at(ui, "開立再開發機會");
  await until(form);
  await ui.see(/獎金基礎未成立。認領與正常自動續訂都不計獎/, detail);
  ui.fill(form().querySelector("input"), taipei(5 * DAY));
  ui.loseNextAnswer = true;
  await ui.click("開立再開發機會", form);
  await ui.see(/結果未知/, detail);
  await ui.click("查詢原筆", detail);
  await until(() => detail()?.querySelector('a[href^="#/crm/opportunities/"]'));
  const made = ui.posts.filter(row => row.path.endsWith("/crm/opportunities"));
  assert.equal(new Set(made.map(row => row.key)).size, 1);
  assert.equal(made[0].body.source_pool_entry_id, pool.lapsed);
});

test("S12.4 previews an approved policy, then returns only the customer the supervisor named", async t => {
  const server = await host(t);
  await server.control("lapsing");
  const ui = await open(t, server, "sales-supervisor", "/ownership/pool");
  const preview = async () => {
    const input = await until(() => ui.document.querySelector('input[type="datetime-local"][step="1"]'));
    await until(() => ui.document.querySelector('input[aria-readonly="true"]')?.value);
    ui.fill(input, taipei(-1));
    await ui.click("預演（dry_run）");
  };
  await preview();
  const form = at(ui, "確認政策內回收");
  await ui.see(/模擬候選（符合條件）/);
  await until(form);
  assert.ok(ui.button("確認政策內回收", form()).disabled);
  form().querySelector('input[type="checkbox"]').click();
  await ui.click("確認政策內回收", form);
  await ui.see(/已依核定政策回收 1 位客戶。原歸屬與歷史保留，不產生獎金/);
  const sent = ui.posts.at(-1).body;
  assert.equal(sent.dry_run, false);
  assert.equal(sent.customer_ids.length, 1);
  await until(() => ui.button("待再開發 1"));
});
