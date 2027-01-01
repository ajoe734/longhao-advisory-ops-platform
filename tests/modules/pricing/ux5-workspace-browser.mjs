// S13.1 to S13.3 from the formal admin entry, in a copy with pricing-host.patch applied.
//
//   node tests/modules/pricing/ux5-workspace-browser.mjs dom [new output directory]
//   node tests/modules/pricing/ux5-workspace-browser.mjs chrome <new output directory>   (hosted runner only)
//   node tests/modules/pricing/ux5-workspace-browser.mjs verify <downloaded pair/pricing directory>
//
// Both run the same cases. dom mounts App in jsdom over an in-process client and proves behaviour, not
// layout. chrome uses the built admin site, a loopback server and real HTTP, and keeps the screenshots.
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const repo = fileURLToPath(new URL("../../../", import.meta.url));
const patch = "project/ux-v5-evidence/UX5-PRICING/pricing-host.patch";
const git = (...args) => execFileSync("git", args, { cwd: repo });
const sha256 = bytes => createHash("sha256").update(bytes).digest("hex");
const host = "tests/modules/pricing/test_ux5_workspace_host.py";
const env = { ...process.env, PYTHONPATH: [".", "apps/api/src"].join(delimiter), PYTHONDONTWRITEBYTECODE: "1" };
const WORKSPACE = '[aria-label="定價工作區"]';
const PLAN = "S13.1 服務方案及容量", ASSESS = "S13.2 內部評估", QUOTE = "S13.3 報價與客戶決定";
const READ = "讀取最新報價", RELOAD = "重新取得原件", LOCATE = "重查原報價與回執";
const originalReads = new Map([
  [READ, /\/pricing\/quotes\/[^/?]+$/],
  [RELOAD, /\/pricing\/workspaces\/[^/?]+$/],
  [LOCATE, /\/pricing\/workspaces\/[^/?]+$/],
  ["查詢方案原件", /\/pricing\/plans\/[^/?]+$/],
  ["重新載入", /\/pricing\/plans\/[^/?]+$/],
  ["預覽對客報價", /\/pricing\/quotes\/[^/?]+\/preview$/],
  ["重查接受證據", /\/pricing\/quotes\/[^/?]+\/acceptance$/],
]);

// The fifteen states of S13.1 to S13.3 by design name, then the flows and the shared negative and recovery
// cases. sends is how many times the provider may receive a document while the case runs.
const cases = [
  { id: "S13.1-draft", state: "草案", async run(ui) {
    await ui.open("sales", await ui.scenario("draft"));
    await ui.press(PLAN, "查詢方案原件");
    await ui.see(/方案草案/, /草案不能對客採用/, /尚缺 · .*承接上限/, /無此版的有效讀值/);
  } },
  { id: "S13.1-effective", state: "有效", async run(ui) {
    await ui.open("sales", await ui.scenario("effective"));
    await ui.press(PLAN, "查詢方案原件");
    await ui.see(/· 可承接/, /核定人/, /業務可選用/, /生效期間/, /已承接 ?1 位客戶/, /有效至/);
  } },
  { id: "S13.1-capacity", state: "容量不足", async run(ui) {
    await ui.open("sales", await ui.scenario("capacity"));
    await ui.press(PLAN, "查詢方案原件");
    await ui.see(/· 容量不足/, /可承接日期 2027-03-01/, /依登記順序候補/, /共用研究分攤 50 TWD/, /不強制變更既有契約/);
  } },
  { id: "S13.1-lapsed", state: "版本失效", async run(ui) {
    await ui.open("sales", await ui.scenario("superseded"));
    await ui.press(PLAN, "查詢方案原件");
    await ui.see(/· 已到期/, /已簽契約不會因方案下架自動終止/);
  } },
  { id: "S13.1-failed", state: "載入失敗", async run(ui) {
    await ui.open("sales", await ui.scenario("outage"));
    await ui.press(PLAN);
    await ui.act("outage", { on: true });
    await ui.press("查詢方案原件");
    await ui.see(/方案查詢失敗/, /無法確認有效價格與容量，取得原版本前不可提出新報價/);
    await ui.shot("S13.1-failed");
    await ui.act("outage", { on: false });
    await ui.press("重新載入");
    await ui.see(/· 可承接/);
    await ui.shot("S13.1-recovered");
  }, shots: ["S13.1-failed", "S13.1-recovered"] },
  { id: "S13.1-versions", async run(ui) {
    await ui.open("sales", await ui.scenario("versions"));
    await ui.press(PLAN, "查詢方案原件");
    await ui.see(/修訂中版本.*方案草案.*100 小時.*無此版的有效讀值.*依需求時數排序/,
      /現行銷售版本.*容量不足.*3 位客戶.*已承接 ?3 位客戶.*依登記順序候補/);
    await ui.shot("S13.1-versions");
    await ui.act("load", { committed: 9, lapsed: true });
    await ui.press("查詢方案原件");
    await ui.see(/現行銷售版本.*容量來源待確認/);
    await ui.hides("9 位客戶");
    await ui.shot("S13.1-reading-lapsed");
    // The reading runs out while the page is open. The state it supported goes with it.
    await ui.act("load", { committed: 1, seconds: 3 });
    await ui.press("查詢方案原件");
    await ui.see(/現行銷售版本[^。]*第 1 版 · 可承接/, /業務可選用/);
    await ui.see(/現行銷售版本[^。]*第 1 版 · 容量來源待確認/, /讀值已失效，請重新查詢/);
    await ui.hides("業務可選用");
    await ui.shot("S13.1-reading-ran-out");
  }, shots: ["S13.1-versions", "S13.1-reading-lapsed", "S13.1-reading-ran-out"] },
  { id: "S13.1-target", async run(ui) {
    const id = await ui.scenario("effective");
    await ui.act("plan", { operation: "revise_service_plan", terms: { amount: "39000.00" } });
    await ui.open("sales", id);
    await ui.press(PLAN, "查詢方案原件", "建立修訂版");
    await ui.confirmed(/第 2 版/, /金額：39000\.00 TWD/);
    await ui.see(/已登記，請查閱最新方案 · 第 2 版 · 方案草案/);
    for (const [action, name, state] of [["suspend", "暫停新承接", "暫停新承接"], ["resume", "恢復新承接", "可承接"]]) {
      await ui.act("sign_plan", { action });
      await ui.open("sales-supervisor", id);
      await ui.press(PLAN, "查詢方案原件");
      await ui.see(/修訂中版本[^。]*第 2 版 · 方案草案/, /現行銷售版本.*核定人/, /對象第 1 版 · .*36000\.00 TWD/);
      await ui.shot("S13.1-target-" + action);
      await ui.press(name);
      await ui.confirmed(/第 1 版/, /金額：36000\.00 TWD/);
      await ui.see(new RegExp("已登記，請查閱最新方案 · 第 1 版 · " + state));
      await ui.act("clear");
    }
  }, shots: ["S13.1-target-suspend", "S13.1-target-resume"] },
  { id: "UC-13-A", async run(ui) {
    const id = await ui.scenario("new-plan");
    const plan = async (persona, ...names) => {
      await ui.open(persona, id);
      await ui.press(PLAN, ...names);
      await ui.see(/已登記，請查閱最新方案/);
      await ui.act("clear");
    };
    await plan("sales", "建立方案草案");
    await ui.act("plan", { operation: "edit_service_plan" });
    await plan("sales", "查詢方案原件", "更新方案草案");
    await plan("sales", "查詢方案原件", "送方案核准");
    await ui.act("sign_plan", { action: "return", reason: "容量依據須更新" });
    await plan("sales-supervisor", "查詢方案原件", "登錄核決原件");
    await ui.act("plan", { operation: "revise_service_plan" });
    await ui.open("sales", id);
    await ui.press(PLAN, "查詢方案原件");
    await ui.see(/已退回/, /容量依據須更新/, /請依退回理由建立修訂版/);
    await ui.shot("UC-13-A-returned");
    await ui.press("建立修訂版");
    await ui.see(/已登記/);
    await ui.act("clear");
    await plan("sales", "查詢方案原件", "送方案核准");
    await ui.act("sign_plan", { action: "approve" });
    await plan("sales-supervisor", "查詢方案原件", "登錄核決原件");
    await ui.act("later", { by: { minutes: 11 } });
    await ui.act("sign_plan", { action: "suspend", reason: "服務品質超負荷" });
    await plan("sales-supervisor", "查詢方案原件", "暫停新承接");
    await ui.press("查詢方案原件");
    await ui.see(/暫停新承接/, /既有契約繼續履行/);
    await ui.shot("UC-13-A-suspended");
    await ui.act("sign_plan", { action: "resume" });
    await plan("sales-supervisor", "查詢方案原件", "恢復新承接");
    await ui.press("查詢方案原件");
    await ui.see(/· 可承接/, /第 2 版/);
    await ui.shot("UC-13-A-effective");
  }, shots: ["UC-13-A-returned", "UC-13-A-suspended", "UC-13-A-effective"] },
  { id: "S13.2-trial", state: "僅可試算", async run(ui) {
    await ui.open("sales", await ui.scenario("trial"));
    await ui.press(ASSESS);
    await ui.see(/僅可試算 · 個別固定報價政策尚未核定/, /預期貢獻差額/, /保存本次假設與選擇/, /政策未核定，僅可試算/);
    await ui.press("保存試算");
    await ui.see(/已保存內部試算 · 版本 1/);
    await ui.shot("S13.2-trial");
    await ui.lacks("送固定報價核准");
    await ui.press(QUOTE);
    await ui.see(/個別報價政策未核定，僅供內部試算/);
    await ui.lacks("建立固定報價");
  }, shots: ["S13.2-trial"] },
  { id: "S13.2-unknown", state: "資料未知", async run(ui) {
    await ui.open("sales", await ui.scenario("unknown"));
    await ui.press(ASSESS);
    await ui.see(/來源未知，無可用試算/, /客戶主動需求/, /報價類型與固定條件/);
  } },
  { id: "S13.2-declining", state: "預期效益下降", async run(ui) {
    await ui.open("sales", await ui.scenario("declining"));
    await ui.press(ASSESS);
    await ui.see(/-220\.0 TWD · 預期效益下降/, /請比較原價與其他核定方案/, /客戶實際投資結果：未知/);
  } },
  { id: "S13.2-band", state: "超出授權帶", async run(ui) {
    await ui.open("sales", await ui.scenario("band"));
    await ui.press(ASSESS);
    await ui.see(/超出授權帶 · 須由 上級核決者（合成） 核決，業務不可自行突破/, /個別固定報價政策已核定/,
      /待送核條件版 1 48000\.00 TWD.*與試算提案不同，這份試算不能當作此版本的評估依據/);
    await ui.hides("個別固定報價政策尚未核定");
  } },
  { id: "S13.2-changed", state: "客戶需求已變", async run(ui) {
    await ui.open("sales", await ui.scenario("changed"));
    await ui.press(ASSESS);
    await ui.see(/客戶需求或來源已變/, /版本 1 不適用於目前資料。舊快照保留/);
  } },
  { id: "S13.3-pending", state: "待核准", sends: 1, async run(ui) {
    const id = await ui.scenario("journey");
    await ui.open("sales", id);
    await ui.see(/報價類型 · 新增服務/);
    await ui.press(READ);
    await ui.see(/此案尚未建立報價，可核對下列原件後建立/);
    await ui.press(RELOAD, "建立固定報價");
    await ui.see(/狀態版 1.* · 待核准/);
    await ui.act("clear");
    await ui.reload(1);
    await ui.press(READ);
    await ui.see(/授權帶內 · 核決者 業務主管（合成）/, /待決理由 · 尚無此版的核決原件/, /尚無核決紀錄/);
    await ui.shot("S13.3-pending");

    await ui.act("sign", { action: "return", reason: "金額與內容不符", fields: ["amount", "start_condition"] });
    await ui.open("sales-supervisor", id);
    await ui.press(READ);
    await ui.see(/須修改 · 固定費用/);
    await ui.press("退回修訂");
    await ui.see(/狀態版 2.*已退回，請修訂新版本/);
    await ui.shot("S13.3-returned");

    await ui.act("terms", { terms: { amount: "37000.00" } });
    await ui.open("sales", id);
    await ui.press(ASSESS);
    await ui.see(/尚未修改 開始條件，不能送核/);
    await ui.lacks("送固定報價核准");
    await ui.press(QUOTE, READ);
    await ui.lacks("建立修訂版");
    await ui.act("terms", { terms: { amount: "37000.00", start_condition: "公司承諾後開始" } });
    await ui.press(RELOAD, READ, "建立修訂版");
    await ui.see(/條件版 2 · 待核准/);
    await ui.act("clear");
    await ui.reload(3);
    await ui.press(READ);
    await ui.see(/固定費用 · 36000\.00 → 37000\.00/);
    await ui.shot("S13.3-revised");

    await ui.act("sign");
    await ui.open("sales-supervisor", id);
    await ui.press(READ, "核准此版");
    await ui.see(/狀態版 4.*待客戶決定/);

    await ui.open("contract-operator", id);
    await ui.lacks(PLAN, ASSESS);
    await ui.press("預覽對客報價");
    await ui.see(/對客報價預覽/, ui.recipient(), /每年 37000\.00 TWD/);
    for (const secret of ["合成內部理由", "synthetic-band", "核決者", "留存機率", "預期貢獻"]) await ui.hides(secret);
    await ui.shot("S13.3-preview");
    await ui.deliveries(0);
    await ui.press("送出此版報價");
    await ui.confirmed(ui.recipient());
    await ui.see(/已登記送出，待核對原回執/);
    await ui.shot("S13.3-sent");
    await ui.deliveries(1);
    await ui.press(RELOAD);
    await ui.see(/供應端已確認收件/);
    await ui.lacks("送出此版報價");
  }, shots: ["S13.3-pending", "S13.3-returned", "S13.3-revised", "S13.3-preview", "S13.3-sent"] },
  { id: "S13.3-awaiting", state: "待客戶決定", async run(ui) {
    const id = await ui.scenario("awaiting");
    await ui.open("sales", id);
    await ui.press(READ);
    await ui.see(/待客戶決定/, /回執順序：已送達/, /尚無接受回執/);
    await ui.shot("S13.3-awaiting");
    await ui.open("contract-operator", id);
    await ui.see(/報價現況 · 待客戶決定/, /已送達、已讀或未回覆都不等於同意/, /供應端已確認收件/, /回執 ?已送達/, /有效期/);
    await ui.press("重查接受證據");
    await ui.see(/目前沒有有效的同版接受證據 · 待客戶決定/);
    await ui.shot("S13.3-awaiting-operator");
  }, shots: ["S13.3-awaiting", "S13.3-awaiting-operator"] },
  { id: "S13.3-accepted", state: "接受但尚未成立", async run(ui) {
    await ui.open("contract-operator", await ui.scenario("accepted"));
    await ui.press("重查接受證據");
    await ui.see(/同版接受證據有效，待 UC-04 重驗/, /尚待確認 · .*客戶簽署.*公司承接.*付款條件.*契約生效/,
      /不等於契約成立或已付款/, /已有申辦進行中/);
    await ui.shot("S13.3-accepted");
    await ui.act("load", { committed: 3 });
    await ui.press("重查接受證據");
    await ui.see(/同版接受證據有效.*客戶已同意，但目前無法承接 · 方案容量不足/);
    await ui.shot("S13.3-accepted-blocked");
    await ui.act("load", { committed: 1 });
    await ui.press("重查接受證據");
    await ui.application();
    await ui.shot("S13.3-application");
  }, shots: ["S13.3-accepted", "S13.3-accepted-blocked", "S13.3-application"] },
  { id: "S13.3-accepted-original", async run(ui) {
    // This page was opened while the customer was still deciding.
    const id = await ui.scenario("awaiting");
    await ui.act("terms", { terms: { amount: "37000.00" } });
    await ui.open("sales", id);
    await ui.act("receipt", { outcome: "accepted" });
    await ui.press(READ);
    await ui.see(/回執順序：已送達 → 接受回執/);
    await ui.lacks("建立修訂版");
    await ui.press(RELOAD, READ);
    await ui.see(/客戶已接受此版，請回原案續辦。撤回、到期或原申辦結束前，不另發新報價/);
    await ui.lacks("建立修訂版");
    await ui.shot("S13.3-accepted-original");
  }, shots: ["S13.3-accepted-original"] },
  { id: "UC-13-D-tracking", async run(ui) {
    await ui.open("contract-operator", await ui.scenario("accepted"));
    await ui.press("重查接受證據");
    await ui.see(/同版接受證據有效/);
    await ui.act("later", { by: { days: 4 } });
    await ui.press("重查接受證據");
    await ui.see(/沒有有效的同版接受證據 · 報價已過期/);
    await ui.lacks("查看申辦");
    await ui.press(RELOAD);
    await ui.see(/報價現況 · 報價已過期/, /這份同意已不能用於新交易。原先開立的申辦仍可查閱進度/);
    await ui.lacks("查看申辦", "送出此版報價");
    await ui.shot("UC-13-D-tracking");
    await ui.track();
  }, shots: ["UC-13-D-tracking"] },
  { id: "UC-13-C-E02", async run(ui) {
    const id = await ui.scenario("awaiting");
    await ui.act("terms", { terms: { amount: "35000.00" } });
    await ui.act("step", { persona: "sales" });
    const refused = { status: 409, code: "QUOTE_DECISION_INVALID", advanced: false };
    assert.deepEqual(await ui.act("consent", { answered: 3 }), refused);
    await ui.open("contract-operator", id);
    await ui.see(/報價現況 · 待核准/, /同意待澄清 · .*同意的是條件版 1，與目前條件版不符。.*此同意不推進報價/, /尚無回執/);
    await ui.press("查原件 · 條件版 1");
    await ui.see(/每年 36000\.00 TWD/);
    for (const secret of ["合成內部理由", "synthetic-band", "核決者"]) await ui.hides(secret);
    await ui.lacks("查看申辦", "送出此版報價");
    await ui.shot("UC-13-C-E02-old");

    await ui.act("sign");
    await ui.act("step", { persona: "sales-supervisor" });
    await ui.act("later", { by: { days: 4 } });
    assert.deepEqual(await ui.act("consent", { answered: 6 }), refused);
    await ui.press(RELOAD);
    await ui.see(/報價現況 · 報價已過期/, /同意的是條件版 2，該版當時已過期/, /尚無回執/);
    await ui.press("重查接受證據");
    await ui.see(/沒有有效的同版接受證據 · 報價已過期/);
    await ui.lacks("查看申辦");
    await ui.shot("UC-13-C-E02-expired");
  }, shots: ["UC-13-C-E02-old", "UC-13-C-E02-expired"] },
  { id: "UC-13-C-E03", sends: 1, async run(ui) {
    const id = await ui.scenario("approved");
    await ui.act("provider", { lost: true });
    await ui.open("contract-operator", id);
    await ui.press("預覽對客報價", "送出此版報價");
    await ui.see(/已登記送出/);
    await ui.deliveries(1);
    await ui.press(RELOAD);
    await ui.see(/已保留，是否送達待查，請由營運向供應端核對原件，勿重送/);
    await ui.lacks("送出此版報價");
    await ui.shot("UC-13-C-E03-delivery");
    await ui.act("terms", { terms: { amount: "37000.00" } });
    await ui.open("sales", id);
    await ui.press(READ);
    await ui.see(/修訂限制 · 這一版已保留，是否送達待查，查明原件前不能改價重送或撤回/);
    await ui.lacks("建立修訂版");
    await ui.act("sign", { action: "withdraw", reason: "承接容量不足" });
    await ui.open("sales-supervisor", id);
    await ui.press(READ);
    await ui.see(/查明原件前不能改價重送或撤回/);
    await ui.lacks("撤回此版");

    await ui.act("receipt", { outcome: "unknown" });
    await ui.act("provider", { lost: false });
    await ui.act("restart");
    await ui.deliveries(1);
    await ui.open("contract-operator", id);
    await ui.see(/報價現況 · 回執未知/, /供應端已確認收件/);
    await ui.shot("UC-13-C-E03-found");
    // The version expires with its reply still unknown. Its receipts stay, and new terms may start.
    await ui.act("later", { by: { days: 4 } });
    await ui.act("terms", { terms: { amount: "37000.00" } });
    await ui.open("sales", id);
    await ui.press(READ);
    await ui.see(/報價已過期/, /回執順序：回執未知/);
    await ui.press("建立修訂版");
    await ui.see(/條件版 2 · 待核准/);
    await ui.shot("UC-13-C-E03-revised");
    await ui.deliveries(1);
  }, shots: ["UC-13-C-E03-delivery", "UC-13-C-E03-found", "UC-13-C-E03-revised"] },
  { id: "UC-13-C-E03-expired", sends: 1, async run(ui) {
    const id = await ui.scenario("approved");
    await ui.act("provider", { lost: true });
    await ui.open("contract-operator", id);
    await ui.press("預覽對客報價", "送出此版報價");
    await ui.see(/已登記送出/);
    await ui.act("receipt", { outcome: "unknown" });
    await ui.act("later", { by: { days: 4 } });
    await ui.act("terms", { terms: { amount: "37000.00" } });
    await ui.act("restart");
    await ui.open("sales", id);
    await ui.press(READ);
    await ui.see(/報價已過期/, /查明原件前不能改價重送或撤回/);
    await ui.lacks("建立修訂版");
    await ui.shot("UC-13-C-E03-expired");
    await ui.act("provider", { lost: false });
    await ui.act("restart");
    await ui.press(RELOAD);
    await ui.see(/報價已過期/, /供應端已確認收件/);
    await ui.deliveries(1);
  }, shots: ["UC-13-C-E03-expired"] },
  { id: "S13.3-rejected", state: "拒絕／過期", async run(ui) {
    const rejected = await ui.scenario("rejected");
    await ui.open("sales", rejected);
    await ui.press(READ);
    await ui.see(/客戶已拒絕/, /客戶拒絕理由：太貴/, /現行服務與權益不變/);
    await ui.shot("S13.3-rejected");
    await ui.open("contract-operator", rejected);
    await ui.press("重查接受證據");
    await ui.see(/報價現況 · 客戶已拒絕/, /客戶理由 ?太貴/, /沒有有效的同版接受證據 · 客戶已拒絕/);
    await ui.shot("S13.3-rejected-operator");
    // The company files another price. Without a new request nobody can offer it.
    await ui.act("terms", { terms: { amount: "35000.00" } });
    await ui.open("sales", rejected);
    await ui.press(READ);
    await ui.see(/客戶已拒絕同一服務或設有聯絡限制/);
    await ui.lacks("建立修訂版");

    const expired = await ui.scenario("expired");
    await ui.open("sales", expired);
    await ui.press(READ);
    await ui.see(/報價已過期/, /現行服務與權益不變/);
    await ui.shot("S13.3-expired");
    await ui.open("contract-operator", expired);
    await ui.press("重查接受證據");
    await ui.see(/報價現況 · 報價已過期/, /沒有有效的同版接受證據 · 報價已過期/);
    await ui.shot("S13.3-expired-operator");
  }, shots: ["S13.3-rejected", "S13.3-rejected-operator", "S13.3-expired", "S13.3-expired-operator"] },
  { id: "S13.3-unknown", state: "回執未知", async run(ui) {
    const id = await ui.scenario("receipt-unknown");
    await ui.act("terms", { terms: { amount: "37000.00" } });
    await ui.open("sales", id);
    await ui.press(READ);
    await ui.see(/結果未知/, /確認未成立前不可重送/, /查詢原筆/, /回執未知，請先查明原版的交付與同意，不能改價重送或撤回/);
    await ui.lacks("建立修訂版");
    await ui.shot("S13.3-unknown");
    await ui.act("clear");
    await ui.open("contract-operator", id);
    await ui.lacks("送出此版報價");
    await ui.press("重查接受證據");
    await ui.see(/報價現況 · 回執未知/, /回執未知不等於拒絕。請查原報價的交付與同意事件，勿重送/);
    await ui.shot("S13.3-unknown-operator");
    await ui.act("receipt", { outcome: "accepted" });
    await ui.press(LOCATE, "重查接受證據");
    await ui.see(/同版接受證據有效/, /尚待確認 · 申辦/);
    await ui.lacks("查看申辦");
    await ui.shot("S13.3-unknown-resolved");
  }, shots: ["S13.3-unknown", "S13.3-unknown-operator", "S13.3-unknown-resolved"] },
  { id: "UC-13-B-D", sends: 1, async run(ui) {
    const id = await ui.scenario("renewal");
    await ui.open("sales", id);
    await ui.see(/有多份固定條件原件，請先到 S13\.2 選擇/);
    await ui.lacks("建立固定報價");
    await ui.press(ASSESS, "保存試算");
    await ui.see(/已保存內部試算 · 版本 1/);
    await ui.choose("新增服務");
    await ui.see(/原機會記錄的需求是同服務下期固定報價，不能以新增服務報價/);
    await ui.lacks("送固定報價核准");
    await ui.choose("同服務下期固定報價");
    await ui.choose("38000.00 TWD");
    await ui.see(/待送核條件版 1 38000\.00 TWD.*與試算提案不同/);
    await ui.shot("UC-13-B-choice");
    await ui.press("送固定報價核准", "建立固定報價");
    await ui.see(/狀態版 1.* · 待核准/);
    await ui.act("clear");

    await ui.act("sign", { action: "return", reason: "請改回原價", fields: ["amount"] });
    await ui.open("sales-supervisor", id);
    await ui.press(READ, "退回修訂");
    await ui.see(/已退回，請修訂新版本/);
    await ui.act("terms", { terms: {} });
    await ui.act("assess", { state: "better", revision: "read-2" });
    await ui.open("sales", id);
    await ui.see(/客戶需求或來源已變，請先到 S13\.2 重新評估/);
    await ui.lacks("建立修訂版");
    await ui.press(ASSESS);
    await ui.see(/主管退回 · 請改回原價 · 須修改 固定費用/, /與條件版 1 的差異 · 固定費用 · 38000\.00 → 36000\.00/,
      /上次評估依據的需求或來源已變/);
    await ui.lacks("送固定報價核准");
    await ui.shot("UC-13-B-returned");
    await ui.press("保存試算");
    await ui.see(/已保存內部試算 · 版本 2/);
    await ui.press("送固定報價核准", READ, "建立修訂版");
    await ui.see(/條件版 2 · 待核准/);
    await ui.act("clear");

    await ui.act("sign");
    await ui.open("sales-supervisor", id);
    await ui.press(READ, "核准此版");
    await ui.see(/待客戶決定/);
    await ui.open("contract-operator", id);
    await ui.press("預覽對客報價");
    await ui.see(/每年 36000\.00 TWD/, /下期切換/);
    await ui.press("送出此版報價");
    await ui.see(/已登記送出/);
    await ui.act("receipt", { outcome: "delivered" });
    await ui.act("receipt", { outcome: "accepted" });
    await ui.press(RELOAD, "重查接受證據");
    await ui.see(/尚待確認 · 申辦/);
    await ui.lacks("查看申辦");
    await ui.act("apply");
    await ui.press("重查接受證據");
    await ui.application();
    await ui.shot("UC-13-D-application");
  }, shots: ["UC-13-B-choice", "UC-13-B-returned", "UC-13-D-application"] },
  { id: "UC-13-D-mismatch", async run(ui) {
    await ui.open("contract-operator", await ui.scenario("mismatched"));
    await ui.press("重查接受證據");
    await ui.see(/同版接受證據有效/, /待查原申辦/, /尚未核對到條件相符的申辦，不提供連結。同意仍保留/);
    await ui.lacks("查看申辦");
  } },
  { id: "denied", async run(ui) {
    await ui.open("sales-2", await ui.scenario("awaiting"));
    await ui.see(/無權查閱此案的定價資料，或查無此案/);
    await ui.lacks(READ);
  } },
  { id: "wrong-contract", async run(ui) {
    await ui.open("sales", await ui.scenario("wrong-contract"));
    await ui.see(/原契約待確認/, /原機會指定的契約查無此客戶的有效紀錄，不會改用其他契約/);
    await ui.lacks(READ);
  } },
  { id: "moved-contract", async run(ui) {
    const id = await ui.scenario("accepted");
    await ui.act("contract", { moved: true });
    for (const persona of ["contract-operator", "sales", "sales-supervisor"]) {
      await ui.open(persona, id);
      await ui.see(/原機會目前指定的客戶或契約，與已存報價不同/);
      await ui.lacks(READ, "重查接受證據", "查看申辦", "追蹤既有申辦");
      await ui.hides("報價現況");
    }
    await ui.shot("moved-contract");
    await ui.act("contract", { moved: false });
    await ui.open("contract-operator", id);
    await ui.see(/報價現況 · 收到接受回執/);
  }, shots: ["moved-contract"] },
  { id: "S13.2-stale-page", async run(ui) {
    // The need changes after this page was opened. The server stops the version, not only the page.
    await ui.open("sales", await ui.scenario("assessed"));
    await ui.press(ASSESS);
    await ui.see(/已保存版本 1/);
    await ui.act("assess", { state: "better", revision: "read-2" });
    await ui.press("重查評估原件");
    await ui.see(/需要授權/);
    await ui.press(QUOTE, "建立固定報價");
    await ui.see(/客戶需求或評估來源已變，請由承辦業務重新評估並送新版本/);
    await ui.lacks("建立固定報價");
    await ui.shot("S13.2-stale-page");
    await ui.press(RELOAD);
    await ui.see(/請先到 S13\.2 重新評估並保存/);
    // No result can be assessed any more. The recorded need and the approved plan take over, and the page says so.
    await ui.act("assess", { state: "unknown", revision: "read-3" });
    await ui.press(RELOAD, ASSESS);
    await ui.see(/上次評估不適用於目前的需求或來源，且目前無法重新試算。新版本改以原機會現行需求及核定方案為據/);
    await ui.shot("S13.2-need-only");
    await ui.press(QUOTE, "建立固定報價");
    await ui.see(/狀態版 1.* · 待核准/);
  }, shots: ["S13.2-stale-page", "S13.2-need-only"] },
  { id: "restricted", async run(ui) {
    await ui.open("sales", await ui.scenario("restricted"));
    await ui.press(ASSESS);
    await ui.see(/此資料用途受限，無法顯示試算/);
  } },
  { id: "conflict", async run(ui) {
    const id = await ui.scenario("journey");
    await ui.act("step", { persona: "sales" });
    await ui.act("sign");
    await ui.open("sales-supervisor", id);
    await ui.press(READ);
    // Somebody else revises the terms while this page still shows version 1.
    await ui.act("terms", { terms: { amount: "35000.00" } });
    await ui.act("step", { persona: "sales" });
    await ui.press("核准此版");
    await ui.see(/版本、有效期或原件衝突/);
    await ui.lacks("核准此版");
    await ui.press("查詢原筆");
    await ui.see(/他人已修改此物件/);
    await ui.shot("conflict");
    await ui.act("sign");
    await ui.reload(2);
    await ui.press(READ, "核准此版");
    await ui.see(/狀態版 3.*待客戶決定/);
    await ui.shot("conflict-recovered");
  }, shots: ["conflict", "conflict-recovered"] },
  { id: "refused-then-recovered", async run(ui) {
    await ui.open("sales", await ui.scenario("journey"));
    await ui.act("load", { committed: 3 });
    await ui.press("建立固定報價");
    await ui.see(/方案容量不足，已停止新承接。 參考代碼/);
    await ui.lacks("建立固定報價");
    await ui.shot("refused");
    await ui.act("load", { committed: 1 });
    await ui.press(RELOAD, "建立固定報價");
    await ui.see(/狀態版 1.* · 待核准/);
    await ui.shot("refused-recovered");
  }, shots: ["refused", "refused-recovered"] },
  { id: "contact", async run(ui) {
    await ui.open("sales-2", await ui.scenario("refused"));
    await ui.see(/客戶已拒絕同一服務或設有聯絡限制/);
    await ui.lacks("建立固定報價");
    await ui.shot("contact");
    // This page was opened before the customer refused the other salesperson. The server still stops it.
    await ui.open("sales-2", await ui.scenario("refused-late"));
    await ui.act("receipt", { outcome: "rejected", reason: "無新增需求" });
    await ui.press("建立固定報價");
    await ui.see(/合併重複機會，取得新的有效要求後再提出。 參考代碼/);
    await ui.shot("contact-late");
  }, shots: ["contact", "contact-late"] },
  { id: "UC-13-E-withdraw", async run(ui) {
    const open = await ui.scenario("awaiting");
    await ui.act("sign", { action: "withdraw", reason: "承接容量不足" });
    await ui.open("sales-supervisor", open);
    await ui.press(READ, "撤回此版");
    await ui.see(/報價已撤回/);
    await ui.shot("UC-13-E-withdrawn");
    const signed = await ui.scenario("signed");
    await ui.open("sales-supervisor", signed);
    await ui.press(READ);
    await ui.see(/正式契約已存在，變更、終止或退款請走 UC-04／UC-16/);
    await ui.lacks("撤回此版");
    await ui.shot("UC-13-E-signed");
    await ui.open("sales", signed);
    await ui.press(READ);
    await ui.see(/修訂限制 · 正式契約已存在/, /原契約 .* · 有效/);
    await ui.lacks("建立修訂版");
    await ui.open("contract-operator", signed);
    await ui.press("重查接受證據");
    for (const text of ["承接限制", "客戶已拒絕", "聯絡限制", "目前無法承接"]) await ui.hides(text);
    await ui.see(/已有契約，變更或終止請走 UC-04／UC-16/);
  }, shots: ["UC-13-E-withdrawn", "UC-13-E-signed"] },
];

function check(patterns, text) {
  return patterns.filter(pattern => !pattern.test(text));
}

async function bridge(cwd, listen) {
  const child = spawn("python3", ["-B", "-u", host, "serve", ...(listen ? ["--listen"] : [])],
    { cwd, env, stdio: ["pipe", "pipe", "inherit"] });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let turn = Promise.resolve();
  async function receive() {
    const line = await lines.next();
    assert.ok(!line.done, "the platform bridge closed early");
    return JSON.parse(line.value);
  }
  const { origin } = await receive();
  return { origin,
    ask(body) {
      const reply = turn.then(() => { child.stdin.write(JSON.stringify(body) + "\n"); return receive(); });
      turn = reply.catch(() => {});
      return reply;
    },
    async close() {
      child.stdin.end();
      const late = setTimeout(() => child.kill(), 10_000);
      if (child.exitCode === null) await new Promise(resolve => child.once("close", resolve));
      clearTimeout(late);
      assert.equal(child.exitCode, 0);
    } };
}

// Every request is kept with the person and the action behind it, and what the server really answered.
function recorder(exchanges, at) {
  return ({ method, path, headers, body, status, reply, response }) => {
    if (!/\/(pricing|subscriptions)\//.test(path)) return;
    const pick = (from, ...names) => Object.fromEntries(names.filter(name => from[name] != null).map(name => [name, from[name]]));
    exchanges.push({ ...at, method, path, request: { headers: pick(headers, "if-match", "idempotency-key"), body: body ?? null },
      status, response: { headers: pick(reply, "etag", "idempotency-replayed", "x-correlation-id"), body: response } });
  };
}

function steps(platform, driver, exchanges, at) {
  let name, customer, sent = 0, delivered = 0;
  const effects = () => platform.ask({ do: "effects" });
  async function settle() {
    const result = await effects();
    assert.equal(result.attempts.length, result.sent, "duplicate delivery attempted");
    delivered += result.sent - sent;
  }
  return { ...driver,
    async scenario(next) {
      if (name) await settle();  // sends made while preparing the next case are not the ones under test
      name = next;
      const made = await platform.ask({ do: "scenario", name });
      customer = made.customer;
      sent = made.sent;
      return made.id;
    },
    recipient() { return new RegExp("收件人 · " + customer); },
    act(action, options) {
      at.action = "outside: " + action;
      return platform.ask({ do: action, name, ...options });
    },
    async open(persona, id) {
      Object.assign(at, { persona, action: "open" });
      await driver.open(persona, id);
    },
    async press(...names) {
      for (const item of names) {
        at.action = item;
        const from = exchanges.length;
        await driver.click(item);
        const endpoint = originalReads.get(item);
        if (!endpoint) continue;
        // The standing can already contain the text we expect. Wait for this click's
        // actual JSON before changing roles, otherwise navigation can discard its body.
        for (let i = 0; ; i++) {
          const read = exchanges.slice(from).find(row => row.method === "GET" && endpoint.test(row.path));
          if (read) {
            assert.notEqual(read.response.body, null, item + " lost its response");
            break;
          }
          assert.ok(i < 400, item + " did not read the original");
          await delay(25);
        }
        await driver.see(/定價工作區/);
      }
    },
    async choose(label) {
      at.action = "choose " + label;
      await driver.pick(label);
    },
    async deliveries(count) { assert.equal((await effects()).sent - sent, count, "documents handed to the provider"); },
    /** All documents the provider received since start(), from this case alone. */
    async total() {
      await settle();
      const count = delivered;
      name = undefined;
      delivered = 0;
      return count;
    },
    /** Follow the link and prove that UC-04 shows the application this consent was checked against. */
    async application() {
      at.action = "查看申辦";
      await driver.click("查看申辦");
      const check = exchanges.findLast(row => row.path.endsWith("/acceptance")).response.body;
      assert.equal(check.contract_impact, "application_review");
      await driver.at(new RegExp("#/applications/" + check.application_id + "$"));
      await driver.see(new RegExp(check.application_id), /標準會員/, /36000\.00 TWD/);
      const original = exchanges.findLast(row => row.path === "/api/v1/subscriptions/applications/" + check.application_id);
      assert.deepEqual([original.status, original.response.body.fixed_total.amount, original.response.body.contract_id],
        [200, "36000.00", null]);
    },
    /** A consent that has ended still leads to the application opened with it, for reading only. */
    async track() {
      at.action = "追蹤既有申辦";
      const { application_id: id } = exchanges.findLast(row => row.path.includes("/workspaces/")).response.body.quote;
      await driver.click("追蹤既有申辦");
      await driver.at(new RegExp("#/applications/" + id + "$"));
      await driver.see(new RegExp(id), /標準會員/);
    },
    /** What the last confirmation asked the person to agree to. */
    async confirmed(...patterns) { assert.deepEqual(check(patterns, driver.asked.at(-1) ?? ""), []); },
    async reload(version) {
      await this.press(RELOAD);
      await driver.see(new RegExp("工作來源 · 狀態版 " + version + "（"));
    } };
}

async function domDriver(copy, platform, record) {
  const admin = join(copy, "apps/admin");
  const require = createRequire(join(repo, "apps/admin/package.json"));
  const { JSDOM } = require("jsdom");
  const dom = new JSDOM("<!doctype html><main></main>", { url: "http://127.0.0.1/admin/" });
  const { window } = dom;
  Object.assign(globalThis, { window, document: window.document });
  const asked = [];
  window.confirm = text => { asked.push(text); return true; };
  const { createElement } = require("react");
  const { createRoot } = require("react-dom/client");
  const [bundle] = await require("vite").build({ root: admin, configFile: false, logLevel: "error",
    build: { write: false, lib: { entry: "src/App.tsx", formats: ["cjs"] },
      rolldownOptions: { external: ["react", "react/jsx-runtime"] } } });
  const compiled = {};
  Function("require", "exports", bundle.output.find(item => item.type === "chunk").code)(require, compiled);
  globalThis.fetch = async (path, init = {}) => {
    const headers = Object.fromEntries(new Headers(init.headers));
    const wire = await platform.ask({ do: "http", method: init.method ?? "GET", path, headers, body: init.body });
    const reply = new Response(Buffer.from(wire.body, "base64"), { status: wire.status, headers: wire.headers });
    record({ method: init.method ?? "GET", path, headers, body: init.body, status: wire.status,
      reply: Object.fromEntries(reply.headers), response: await reply.clone().json().catch(() => null) });
    return reply;
  };
  let root;
  const area = () => window.document.querySelector(WORKSPACE) ?? window.document.querySelector("#main");
  const visible = node => !node.closest("[hidden]");
  function text() {
    const copyOf = area()?.cloneNode(true);
    copyOf?.querySelectorAll("[hidden]").forEach(node => node.remove());
    return copyOf?.textContent ?? "";
  }
  const button = name => [...(area()?.querySelectorAll("button") ?? [])].find(b => visible(b) && b.textContent === name && !b.disabled);
  async function until(test, describe) {
    for (let i = 0; i < 400; i++) {
      if (test()) return;
      await delay(25);
    }
    assert.fail(describe() + "\n" + text());
  }
  return { asked,
    async open(persona, id) {
      root?.unmount();
      dom.reconfigure({ url: `http://127.0.0.1/admin/?as=${persona}#/crm/opportunities/${id}` });
      root = createRoot(window.document.querySelector("main"));
      root.render(createElement(compiled.App));
      await until(() => /定價工作區|無權查閱此案/.test(text()), () => "the workspace did not open for " + persona);
    },
    async click(name) {
      await until(() => button(name), () => "no enabled button " + name);
      button(name).click();
    },
    async pick(label) {
      const input = () => [...(area()?.querySelectorAll("label") ?? [])]
        .find(node => visible(node) && node.textContent.trim().startsWith(label))?.querySelector("input:not(:disabled)");
      await until(input, () => "no choice " + label);
      input().click();
    },
    see: (...patterns) => until(() => !check(patterns, text()).length, () => "missing " + check(patterns, text()).join(" ")),
    async lacks(...names) { for (const name of names) assert.ok(!button(name), "unexpected button " + name); },
    async hides(secret) { assert.ok(!text().includes(secret), "exposed " + secret); },
    at: pattern => until(() => pattern.test(window.location.href) && !window.document.querySelector(WORKSPACE),
      () => "still at " + window.location.href),
    async shot() {},
    async trace() { return { url: window.location.href, text: text().slice(0, 1500) }; },
    async close() { root?.unmount(); window.close(); },
  };
}

const launch = () => createRequire(join(repo, "apps/admin/package.json"))("playwright")
  .chromium.launch({ channel: "chrome", args: ["--no-proxy-server"] });

export async function chromeDriver(platform, record, folder, images, start = launch) {
  const browser = await start();
  const page = await browser.newPage({ locale: "zh-TW", timezoneId: "Asia/Taipei", serviceWorkers: "block",
    viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(15000);
  const problems = [];
  page.on("pageerror", error => problems.push(error.name));
  const asked = [];
  page.on("dialog", dialog => { asked.push(dialog.message()); return dialog.accept(); });
  const unfinished = new Map(), abandoned = new WeakSet();
  page.on("request", request => unfinished.set(request, request.method() + " " + request.url()));
  page.on("requestfailed", request => unfinished.delete(request));
  page.on("response", response => {
    const request = response.request(), url = new URL(response.url());
    response.json().catch(() => null).then(body => abandoned.has(request) || record({ method: request.method(),
      path: url.pathname + url.search, headers: request.headers(), body: request.postData(), status: response.status(),
      reply: response.headers(), response: body })).finally(() => unfinished.delete(request));
  });
  // Chrome does not finish a request whose body the page never reads, and leaving the page only then settles it.
  // Finish every request before leaving a page, and name the one that does not finish. It fails this case, and
  // an answer that comes later is not recorded under the next.
  async function finished() {
    for (let i = 0; unfinished.size; i++) {
      if (i >= 400) {
        const late = [...unfinished.values()].join(", ");
        for (const request of unfinished.keys()) abandoned.add(request);
        unfinished.clear();
        assert.fail("no complete answer from " + late);
      }
      await delay(25);
    }
  }
  await page.route("**/*", route => {
    if (new URL(route.request().url()).origin === platform.origin) return route.continue();
    problems.push("external request");
    return route.abort();
  });
  // The workspace while it is there, otherwise the page around it. The browser chooses again for every question.
  // Choosing here first and asking next waits for a workspace that was left in between, until the timeout.
  const area = page.locator("#main, " + WORKSPACE).last();
  const button = (name, options) => area.getByRole("button", { name, exact: true, ...options });
  let last;
  return { asked, problems,
    async open(persona, id) {
      await finished();
      // A hash change alone keeps the previous identity. Load the entry again for each person.
      await page.goto("about:blank");
      await page.goto(`${platform.origin}/admin/?as=${persona}#/crm/opportunities/${id}`);
      await page.getByText(/^定價工作區$|無權查閱此案的定價資料/).first().waitFor();
    },
    click: name => button(name).click(),
    pick: label => area.locator("label").filter({ hasText: new RegExp("^\\s*" + label.replaceAll(".", "\\.")) })
      .locator("input").first().check(),
    async see(...patterns) {
      for (let i = 0; ; i++) {
        await finished();  // a page can show an answer before its body was recorded
        const missing = check(patterns, (await area.innerText()).replace(/\s*\n\s*/g, " "));
        if (!missing.length) break;
        assert.ok(i < 60, "missing " + missing.join(" "));
        await delay(250);
      }
      await finished();  // a request that started after the first wait can already be on the page
      last = patterns[0];
    },
    async lacks(...names) {
      for (const name of names) assert.equal(await button(name, { disabled: false }).count(), 0, "unexpected button " + name);
    },
    async hides(secret) { assert.ok(!(await area.innerText()).includes(secret), "exposed " + secret); },
    // The address changes before the page does. The step ends when the workspace has gone.
    async at(pattern) {
      await page.waitForURL(pattern);
      await page.locator(WORKSPACE).waitFor({ state: "detached" });
    },
    async shot(id) {
      await area.getByText(last).first().or(area).last().evaluate(node => node.scrollIntoView({ block: "center" }));
      const bytes = await page.screenshot({ path: join(folder, `work-${id}.png`) });
      assert.deepEqual([bytes.readUInt32BE(16), bytes.readUInt32BE(20)], [1440, 900]);
      images[id] = sha256(bytes);
    },
    /** What the page showed when a case failed. The picture is not evidence and verify() rejects the folder. */
    async trace(id) {
      const waiting = [...unfinished.values()];
      const shown = await page.screenshot({ path: join(folder, `work-failed-${id}.png`) }).then(() => area.innerText())
        .catch(error => "unreadable: " + error.message);
      return { url: page.url(), waiting, text: shown.slice(0, 1500) };
    },
    async close() { await browser.close(); },
  };
}

// Re-read the actual artifact files. A DOM receipt can never satisfy a Chrome verification.
function verify(folder, mode) {
  const receipt = JSON.parse(readFileSync(join(folder, "receipt.json"), "utf8"));
  const bytes = readFileSync(join(folder, "browser.json"));
  const rows = JSON.parse(bytes.toString("utf8"));
  assert.equal(receipt.head, git("rev-parse", "HEAD").toString().trim());
  assert.equal(receipt.patch, sha256(git("show", "HEAD:" + patch)));
  assert.equal(receipt.http_sha256, sha256(bytes));
  assert.equal(receipt.mode, mode);
  assert.deepEqual([receipt.total, receipt.states, receipt.passed, receipt.failed, receipt.skipped, receipt.not_run],
    [cases.length, 15, cases.length, 0, 0, 0]);
  assert.deepEqual([receipt.problems, receipt.failures], [[], []]);
  assert.equal(receipt.requests, rows.length);
  assert.equal(receipt.cases.length, cases.length);
  assert.equal(new Set(cases.map(c => c.id)).size, cases.length);
  assert.ok(rows.every(row => row.persona && row.action && row.response?.body != null));
  const { attempts, lookups, sent, failures, unchanged } = receipt.effects;
  assert.deepEqual([attempts.length, new Set(attempts).size, failures, unchanged], [sent, sent, 0, true]);
  assert.ok(lookups.length && lookups.every(key => attempts.includes(key)));
  const expected = [];
  let count = 0;
  for (const [i, item] of cases.entries()) {
    const seen = rows.filter(row => row.case === item.id);
    count += seen.length;
    const images = item.shots ?? [item.id];
    assert.ok(seen.length, item.id);
    assert.deepEqual(receipt.cases[i], { id: item.id, state: item.state ?? null, requests: seen.length,
      commands: seen.filter(row => row.method === "POST").length, deliveries: item.sends ?? 0, images });
    if (mode === "chrome") expected.push(...images);
  }
  assert.equal(count, rows.length);
  assert.equal(receipt.viewport, mode === "chrome" ? "1440x900" : null);
  assert.deepEqual(Object.keys(receipt.images).sort(), expected.sort());
  assert.deepEqual(readdirSync(folder).filter(n => /^work-.*\.png$/.test(n)).sort(),
    expected.map(id => `work-${id}.png`).sort());
  for (const id of expected) {
    const png = readFileSync(join(folder, `work-${id}.png`));
    assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
    assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [1440, 900]);
    assert.equal(sha256(png), receipt.images[id], id);
  }
  console.log("verified", mode, receipt.head, "cases", cases.length, "HTTP", count, "PNG", expected.length);
}

/** Nothing on the page or the platform may hold the run longer than this. A run that cannot go on says where it stopped. */
class Stuck extends Error {}
async function within(ms, what, work) {
  const timer = new AbortController();
  try {
    return await Promise.race([work, delay(ms, undefined, { signal: timer.signal })
      .then(() => { throw new Stuck(what + " did not finish in " + ms / 1000 + " seconds"); })]);
  } finally {
    timer.abort();
  }
}

async function main(mode, folder) {
  if (mode === "verify") return verify(folder, "chrome");
  assert.ok(["dom", "chrome"].includes(mode) && (mode === "dom" || folder), "usage: dom [directory] | chrome <directory>");
  const chrome = mode === "chrome";
  assert.ok(!chrome || (process.env.GITHUB_ACTIONS === "true" && process.env.RUNNER_ENVIRONMENT === "github-hosted"),
    "the browser and its loopback server run only on a hosted runner");
  assert.equal(new Set(cases.filter(item => item.state).map(item => item.state)).size, 15);
  if (folder) mkdirSync(folder, { recursive: true });
  const copy = mkdtempSync(join(tmpdir(), "pricing-host-"));
  const exchanges = [], images = {}, passed = [], failed = [], at = {}, record = recorder(exchanges, at);
  let platform, driver, stopped = false;
  try {
    execFileSync("python3", ["-B", host, "assemble", copy], { cwd: repo, env, stdio: "inherit" });
    if (folder) {
      assert.equal(sha256(readFileSync(join(copy, patch))), sha256(git("show", "HEAD:" + patch)));
      git("diff", "--exit-code", "--quiet", "HEAD", "--", "apps", "tests/modules/pricing");
    }
    if (chrome) execFileSync("npm", ["run", "build", "--prefix", "apps/admin", "--", "--outDir", join(copy, "pricing-admin")],
      { cwd: copy, stdio: "inherit" });
    platform = await bridge(copy, chrome);
    driver = chrome ? await chromeDriver(platform, record, folder, images) : await domDriver(copy, platform, record);
    const ui = steps(platform, driver, exchanges, at);
    for (const item of cases) {
      const from = exchanges.length;
      at.case = item.id;
      try {
        await within(90_000, item.id, item.run(ui));
        if (!item.shots) await ui.shot(item.id);
        const seen = exchanges.slice(from), delivered = await ui.total();
        assert.ok(seen.length, "no pricing request was observed");
        assert.ok(seen.every(row => row.response.body !== null), "a response was not recorded");
        assert.equal(delivered, item.sends ?? 0, "documents handed to the provider");
        passed.push({ id: item.id, state: item.state ?? null, requests: seen.length,
          commands: seen.filter(row => row.method === "POST").length, deliveries: delivered, images: item.shots ?? [item.id] });
      } catch (error) {
        const row = { id: item.id, state: item.state ?? null, error: String(error?.message ?? error).slice(0, 1500),
          persona: at.persona, action: at.action,
          recent: exchanges.slice(from).slice(-4).map(seen => [seen.method, seen.path, seen.status].join(" ")) };
        failed.push(row);
        try {
          Object.assign(row, await within(20_000, "the page", driver.trace(item.id)));
          console.error("case failed", JSON.stringify(row));  // kept in the log even if the run is stopped later
          if (error instanceof Stuck) throw error;
          await within(20_000, "the platform", (async () => {
            await ui.total();
            await platform.ask({ do: "outage", on: false });
            await platform.ask({ do: "provider", lost: false });
            await platform.ask({ do: "contract", moved: false });
          })());
        } catch (cause) {
          if (!(cause instanceof Stuck)) throw cause;
          console.error("stopped after", item.id, cause.message);
          stopped = true;
          break;
        }
      }
    }
    const effects = stopped ? null : await platform.ask({ do: "effects" });
    const summary = { mode, total: cases.length, states: 15, passed: passed.length, failed: failed.length, skipped: 0,
      not_run: cases.length - passed.length - failed.length, requests: exchanges.length, effects, problems: driver.problems ?? [] };
    if (folder) {
      const http = JSON.stringify(exchanges, null, 2);
      writeFileSync(join(folder, "browser.json"), http);
      writeFileSync(join(folder, "receipt.json"), JSON.stringify({ ...summary, head: git("rev-parse", "HEAD").toString().trim(),
        patch: sha256(readFileSync(join(copy, patch))), http_sha256: sha256(http),
        run: process.env.GITHUB_RUN_ID, attempt: process.env.GITHUB_RUN_ATTEMPT,
        viewport: chrome ? "1440x900" : null, cases: passed, failures: failed, images }, null, 2));
    }
    console.log(JSON.stringify({ ...summary, failures: failed }, null, 2));
    assert.deepEqual(failed, []);
    assert.equal(summary.not_run, 0);
    assert.deepEqual(summary.problems, []);
    assert.deepEqual([effects.unchanged, effects.failures], [true, 0]);
    if (folder) verify(folder, mode);
  } finally {
    await driver?.close();
    await platform?.close();
    rmSync(copy, { recursive: true, force: true });
  }
}

if (realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) await main(...process.argv.slice(2));
