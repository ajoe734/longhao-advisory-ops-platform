// S15.1 differences, the S15.2 close page and S15.3, mounted as the real screen over the real HTTP handlers.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createRequire } from "node:module";
import { delimiter } from "node:path";
import { createInterface } from "node:readline";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const repo = fileURLToPath(new URL("../../../", import.meta.url));
const require = createRequire(new URL("../package.json", import.meta.url));
const { window } = new (require("jsdom").JSDOM)("<main></main>", { url: "https://synthetic.invalid/admin/" });
// Match the desktop environment for interaction tests. jsdom does not verify layout.
Object.assign(window, { innerWidth: 1440, innerHeight: 900 });
window.document.documentElement.lang = "zh-TW";
Object.assign(globalThis, { window, document: window.document, FormData: window.FormData, IS_REACT_ACT_ENVIRONMENT: true });
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const [bundle] = await require("vite").build({
  root: fileURLToPath(new URL("..", import.meta.url)), configFile: false, logLevel: "error",
  build: { write: false, lib: { entry: "src/screens/finance.tsx", formats: ["cjs"] },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] } },
});
const screens = {};
Function("require", "exports", bundle.output.find(item => item.type === "chunk").code)(require, screens);

const bridge = spawn("python3", ["apps/admin/tests/ledger_bridge.py"], { cwd: repo, stdio: ["pipe", "pipe", "inherit"], env: {
  ...process.env, PYTHONDONTWRITEBYTECODE: "1", LONGHAO_DECISION_SQLITE_PATH: ":memory:",
  PYTHONPATH: [".", "apps/api/src"].join(delimiter) } });
const lines = createInterface({ input: bridge.stdout })[Symbol.asyncIterator]();
after(async () => { bridge.stdin.end(); assert.equal((await once(bridge, "close"))[0], 0); });
let queue = Promise.resolve();
const rpc = message => queue = queue.then(async () => {
  bridge.stdin.write(JSON.stringify(message) + "\n");
  const { value, done } = await lines.next();
  assert.ok(!done, "the bridge stopped");
  return JSON.parse(value);
});

const people = {};
const routes = { FinanceExpenditureScreen: "/finance/expenditure", FinanceCloseScreen: "/finance/close",
  FinanceReconciliationScreen: "/finance/reconciliation" };
async function mount(t) {
  const world = await rpc({ start: true });
  const { body } = await rpc({ method: "GET", path: "/internal/platform/dev-identities", headers: {} });
  for (const row of body.items) people[row.key] = row;
  const main = window.document.querySelector("main");
  const root = createRoot(main);
  t.after(() => act(async () => root.unmount()));
  const calls = [], prompts = [];
  let drop = null;
  window.confirm = text => { prompts.push(text); return true; };
  const as = key => async (path, init = {}) => {
    const headers = { ...Object.fromEntries(new Headers(init.headers)), Authorization: people[key].authorization };
    const reply = await rpc({ method: init.method ?? "GET", path, headers, body: init.body });
    calls.push({ who: key, method: init.method ?? "GET", path, key: headers["idempotency-key"], status: reply.status, body: init.body });
    if (drop?.(path, init)) { drop = null; throw new TypeError("synthetic connection loss"); }
    return Response.json(reply.body, { status: reply.status, headers: reply.headers["etag"] ? { ETag: reply.headers["etag"] } : {} });
  };
  globalThis.fetch = as("finance-operator");
  const settle = async () => { for (let i = 0; i < 12; i++) { await act(async () => { await new Promise(done => setTimeout(done, 5)); await queue; }); } };
  const ui = {
    main, calls, prompts, world, settle, text: () => main.textContent, drop: test => { drop = test; },
    posts: () => calls.filter(call => call.method === "POST" && call.path.startsWith("/api/v1")),
    async open(who, search = "", screen = "FinanceExpenditureScreen") {
      const fetcher = as(who);
      await act(async () => root.render(createElement(screens[screen], {
        key: who + search + Math.random(), path: routes[screen], template: routes[screen], search, fetcher, identity: people[who] })));
      await settle();
    },
    button: (label, scope = main) => [...scope.querySelectorAll("button")].find(row => row.textContent === label),
    async click(label, scope = main) {
      const target = ui.button(label, scope);
      assert.ok(target && !target.matches(":disabled"), "missing " + label + " in " + main.textContent);
      await act(async () => target.click());
      await settle();
    },
    async fill(values, scope = main) {
      await act(async () => {
        for (const [name, value] of Object.entries(values)) {
          const field = scope.querySelector(`[name="${name}"]`);
          assert.ok(field, "missing field " + name + " in " + scope.textContent);
          if (field.type === "checkbox") { if (field.checked !== value) field.click(); continue; }
          const type = field.tagName === "SELECT" ? window.HTMLSelectElement : window.HTMLInputElement;
          Object.getOwnPropertyDescriptor(type.prototype, "value").set.call(field, value);
          field.dispatchEvent(new window.Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
        }
      });
    },
    async pick(label, value) {
      const field = [...main.querySelectorAll("label")].find(row => row.textContent.startsWith(label)).querySelector("select");
      await act(async () => {
        field.value = value;
        field.dispatchEvent(new window.Event("change", { bubbles: true }));
      });
      await settle();
    },
    // Setup through the same API when a step is proven elsewhere.
    async send(who, path, version, body) {
      const reply = await rpc({ method: "POST", path: "/api/v1/finance/" + path, body: JSON.stringify(body), headers: {
        Authorization: people[who].authorization, "Content-Type": "application/json", "Idempotency-Key": "setup-" + crypto.randomUUID(),
        ...(version === null ? {} : { "If-Match": `"${version}"` }) } });
      assert.ok(reply.status < 300, JSON.stringify(reply.body));
      return reply.body;
    },
    async list(path) {
      return (await rpc({ method: "GET", path: "/api/v1/finance/" + path, headers: { Authorization: people["finance-checker"].authorization } })).body.items;
    },
    async proof() {
      return (await rpc({ method: "POST", path: "/internal/platform/world/assets", body: JSON.stringify({ label: "setup", classification: "internal" }),
        headers: { Authorization: people["finance-operator"].authorization, "Content-Type": "application/json" } })).body.asset_id;
    },
    async approved(index) {
      const row = (await ui.list("payable-vouchers")).find(item => item.voucher_id === world.vouchers[index]);
      const made = await ui.send("finance-operator", "payables", 0, { voucher_id: row.voucher_id, voucher_version: 1, purpose: "合成用途 " + index });
      const path = "payables/" + made.payable_id;
      await ui.send("finance-operator", path + "/verification", 1, { voucher_version: 1,
        acceptance_id: row.acceptance.acceptance_id, acceptance_version: 1 });
      await ui.send("finance-operator", path + "/submission", 2, {});
      return ui.send("finance-checker", path + "/approval", 3, {});
    },
  };
  return ui;
}
const root = "/api/v1/finance/";

test("a received voucher becomes a claim whose detail opens for its maker", async t => {
  const ui = await mount(t);
  await ui.open("finance-operator");
  assert.match(ui.text(), /查無符合條件的請款。已成功讀取/);
  const card = ui.main.querySelector("article");
  await ui.fill({ purpose: "合成資料授權" }, card);
  await ui.click("建立請款草稿", card);
  const [row] = await ui.list("payables");
  assert.equal(row.purpose, "合成資料授權");
  assert.equal(ui.main.querySelectorAll("article").length, 2, "a claimed voucher leaves the inbox");
  await ui.open("finance-operator", "item=" + row.payable_id);
  assert.match(ui.text(), /待補憑證或驗收.*待歸集/);
  assert.ok(ui.button("核對憑證與驗收"));
});

test("payment: the maker cannot release, an unknown result can only be looked up, then the bank line is shown", async t => {
  const ui = await mount(t);
  const payable = await ui.approved(2);
  await ui.open("finance-operator", "tab=batches");
  await ui.fill({ ["pay:" + payable.payable_id]: true, date: "2026-12-31" });
  await ui.click("建立付款批次並送覆核");
  const [batch] = await ui.list("payment-batches");
  assert.equal(window.location.hash, "#/finance/expenditure?tab=batches&item=" + batch.id);
  const search = "tab=batches&item=" + batch.id;
  await ui.open("finance-operator", search);
  assert.match(ui.text(), /\*\*\*\*1003.*等待非製單人/);
  assert.ok(!ui.button("送出批次決定"));

  await ui.open("finance-checker", search);
  await ui.fill({ reason: "reviewed" });
  await ui.click("送出批次決定");
  assert.match(ui.prompts.at(-1), /\*\*\*\*1003[\s\S]*1 筆，共 52500\.00 TWD[\s\S]*結果未知時不能重送/);
  assert.match(ui.text(), /出款結果未知.*不可再次付款/);
  assert.ok(ui.button("查原出款") && !ui.button("送出批次決定") && !ui.button("以原指令重送"));
  await ui.click("查原出款");
  assert.match(ui.text(), /出款未知/);
  const listed = () => ui.main.querySelectorAll("tbody a[href*='item=" + batch.id + "']").length;
  await ui.pick("批次狀態", "paid");
  assert.match(ui.text(), /查無此狀態的付款批次。資料時點/);
  await ui.pick("批次狀態", "unknown");
  assert.equal(listed(), 1);
  const { submissions } = await rpc({ rail: { status: "confirmed", reference: "r-1", bank_line_ref: "bank-77", settled_on: "2026-12-31" } });
  assert.equal(submissions.length, 1);
  await ui.click("查原出款");
  assert.match(ui.text(), /已付款（送出 1 次）.*銀行 bank-77/);
  assert.ok(!ui.button("查原出款"));
});

test("a payment the rail never ran is resent only by the checker, with proof", async t => {
  const ui = await mount(t);
  const payable = await ui.approved(2);
  const made = await ui.send("finance-operator", "payment-batches", 0, { payable_ids: [payable.payable_id], planned_payment_date: "2026-12-31" });
  await ui.send("finance-checker", `payment-batches/${made.id}/approval`, 1, { decision: "approve", reason_code: "ok" });
  await rpc({ rail: { status: "not_executed" } });
  const search = "tab=batches&item=" + made.id;
  await ui.open("finance-operator", search);
  await ui.click("查原出款");
  assert.match(ui.text(), /確認未執行.*等待覆核員核准重送/);
  await ui.open("finance-checker", search);
  await ui.click("登錄合成附件");
  await ui.fill({ reason: "rail_no_action" });
  await rpc({ rail: { status: "confirmed", reference: "r-2", bank_line_ref: "bank-2", settled_on: "2026-12-31" } });
  await ui.click("以原指令重送");
  assert.match(ui.text(), /已付款（送出 2 次）/);
  const { submissions } = await rpc({ rail: { status: "unknown" } });
  assert.equal(new Set(submissions).size, 1);
});

test("during a restore nothing is resent, the page says why, and any reader may look again", async t => {
  const ui = await mount(t);
  const payable = await ui.approved(2);
  const made = await ui.send("finance-operator", "payment-batches", 0, { payable_ids: [payable.payable_id], planned_payment_date: "2026-12-31" });
  await ui.send("finance-checker", `payment-batches/${made.id}/approval`, 1, { decision: "approve", reason_code: "ok" });
  await rpc({ rail: { status: "not_executed" }, lookup_only: true });
  const search = "tab=batches&item=" + made.id;
  await ui.open("finance-checker", search);
  await ui.click("查原出款");
  await ui.click("登錄合成附件");
  await ui.fill({ reason: "rail_no_action" });
  await ui.click("以原指令重送");
  assert.match(ui.text(), /還原核對期間只查不送/);
  assert.equal((await rpc({ rail: { status: "not_executed" }, lookup_only: true })).submissions.length, 1);
  // Anyone who may read the batch can look again without asking for a resubmission.
  await ui.open("finance-operator", search);
  assert.match(ui.text(), /確認未執行/);
  await ui.click("查原出款");
  assert.match(ui.text(), /確認未執行.*等待覆核員核准重送/);
});

test("a lost answer locks the form and the original key brings the same batch back", async t => {
  const ui = await mount(t);
  const payable = await ui.approved(0);
  await ui.open("finance-operator", "tab=batches");
  await ui.fill({ ["pay:" + payable.payable_id]: true, date: "2026-12-31" });
  ui.drop((path, init) => init.method === "POST");
  await ui.click("建立付款批次並送覆核");
  const panel = ui.main.querySelector('[data-state="unknown"]');
  assert.match(panel.textContent, /結果未知.*不可重送.*不會重複執行/);
  assert.ok(ui.button("建立付款批次並送覆核").matches(":disabled"));
  await ui.click("查詢原筆", panel);
  const [first, second] = ui.posts();
  assert.ok(first.key && first.key === second.key && first.body === second.body);
  assert.equal((await ui.list("payment-batches")).length, 1);
  assert.equal(ui.main.querySelector('[data-state="unknown"]'), null);
});

test("a refused command says what to do and keeps the form open", async t => {
  const ui = await mount(t);
  const payable = await ui.approved(0);
  await ui.open("finance-operator", "tab=batches");
  await ui.send("finance-operator", "payment-batches", 0, { payable_ids: [payable.payable_id], planned_payment_date: "2026-12-31" });
  await ui.fill({ ["pay:" + payable.payable_id]: true, date: "2026-12-31" });
  await ui.click("建立付款批次並送覆核");
  assert.match(ui.main.querySelector('[role="alert"]').textContent, /已有原付款指令，請查原批次。PAYMENT_ALREADY_INSTRUCTED/);
  assert.ok(!ui.button("建立付款批次並送覆核").matches(":disabled"));
});

test("cost: missing usage stays unallocated, then a new version is approved by someone else", async t => {
  const ui = await mount(t);
  const payable = await ui.approved(0);
  await ui.open("finance-operator", "tab=costs");
  await act(async () => {
    const select = [...ui.main.querySelectorAll("select")].at(-1);
    Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, "value").set.call(select, payable.payable_id);
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
  await ui.fill({ basis: "usage", target0: "signals", quantity0: "2", target1: "portfolio" });
  await ui.click("建立分攤並送核");
  assert.match(ui.text(), /待歸集，缺依據.*單位成本 不可計算 · 未分攤 12000\.00 TWD/);
  const card = ui.main.querySelector("article");
  await ui.fill({ quantity1: "1" }, card);
  await ui.click("登錄合成附件", card);
  await ui.click("另立方法版本", card);
  assert.match(ui.text(), /待異人覆核.*第 2 版.*8000\.00 TWD.*4000\.00 TWD/);
  assert.ok(!ui.button("送出分攤決定"));
  await ui.open("finance-checker", "tab=costs");
  await ui.fill({ reason: "basis_checked" });
  await ui.click("送出分攤決定");
  assert.match(ui.text(), /12000\.00 TWD · 已核准.*歷次方法 1/);
});

test("a deposit refund stays a request until the checker adds outside proof", async t => {
  const ui = await mount(t);
  const payable = await ui.approved(2);
  const made = await ui.send("finance-operator", "deposits", 0, { payable_id: payable.payable_id, name: "合成保證金",
    custodian_id: people["finance-operator"].actor_id, maturity_date: "2027-01-31", reason_code: "register", evidence_asset_id: await ui.proof() });
  await ui.send("finance-checker", `deposits/${made.id}/approval`, 1, { decision: "approve", reason_code: "ok" });
  await ui.open("finance-operator", "tab=deposits");
  const card = ui.main.querySelector("article");
  await ui.fill({ amount: "52500.00", reason: "lease_end" }, card);
  await ui.click("登錄合成附件", card);
  await ui.click("送核異動", card);
  assert.match(ui.text(), /異動待核.*帳面餘額52500\.00 TWD.*待核異動：保證金退回 52500\.00 TWD.*核准前不生效/);
  await ui.open("finance-checker", "tab=deposits");
  await ui.fill({ reason: "checked" });
  await ui.click("送出覆核決定");
  assert.match(ui.text(), /核准處分或退回須附外部證明/);
  await ui.click("登錄合成附件");
  await ui.click("送出覆核決定");
  assert.match(ui.text(), /已全數退回.*52500\.00 TWD → 0\.00 TWD · 外部證明/);
});

test("someone without a finance role sees no finance data and sends nothing", async t => {
  const ui = await mount(t);
  await ui.approved(0);
  await ui.open("sales");
  assert.match(ui.text(), /支出與應付僅限財會角色/);
  assert.deepEqual(ui.calls, []);
});

test("a failed list is never shown as an empty one", async t => {
  const ui = await mount(t);
  ui.drop(path => path.startsWith(root + "budgets"));
  await ui.open("finance-operator", "tab=budgets");
  assert.match(ui.main.querySelector('[role="alert"]').textContent, /操作失敗/);
  assert.doesNotMatch(ui.text(), /尚無預算/);
  await ui.click("重新整理");
  assert.match(ui.text(), /尚無預算/);
});

test("close: a batch is posted by the checker, and open payables must be explained before sign-off", async t => {
  const ui = await mount(t);
  await ui.approved(0);
  await ui.open("finance-operator", "", "FinanceCloseScreen");
  const now = new Date(), start = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 1)).toISOString().slice(0, 10);
  const end = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 1)).toISOString().slice(0, 10);
  await ui.fill({ start, end, policy: "not-approved" });
  await ui.click("試算並送核");
  assert.match(ui.text(), /操作失敗/);
  assert.equal((await ui.list("period-closes")).length, 0);
  await ui.fill({ start, end, policy: "service_period_straight_line_v1" });
  await ui.click("試算並送核");
  assert.match(ui.text(), /已試算 0 筆/);

  const search = "period=" + encodeURIComponent(start + ":" + end);
  await ui.open("finance-checker", search, "FinanceCloseScreen");
  assert.match(ui.text(), /待認列過帳.*應付、出款未知或成本待歸集未決 1 筆.*尚無來源可查：獎金批次未決。不代表沒有未決項目/);
  assert.ok(!ui.button("核准並鎖定關帳版本"));
  const run = ui.main.querySelector("article");
  await ui.fill({ reason: "reviewed" }, run);
  await ui.click("登錄合成附件", run);
  await ui.click("送出認列覆核", run);
  assert.match(ui.text(), /已入帳/);
  const form = ui.button("核准並鎖定關帳版本").closest("form");
  await ui.fill({ "treatment:payables": "disclosed_open", "why:payables": "cost_pending", "treatment:accruals": "accrual_required",
    "why:accruals": "unpaid", reason: "month_end" }, form);
  await ui.click("登錄合成附件", form);
  await ui.click("核准並鎖定關帳版本", form);
  assert.match(ui.text(), /已關帳.*原期間已鎖定（第 1 版）.*須估列（unpaid）/);
  assert.ok(!ui.button("核准並鎖定關帳版本"));
});

test("close: a batch shows the original invoice, the termination date and the entry before anyone posts it", async t => {
  const ui = await mount(t);
  const { invoice } = await rpc({ receipt: "1050", ended: "2026-01-16T00:00:00Z" });
  await ui.open("finance-operator", "", "FinanceCloseScreen");
  await ui.fill({ start: "2026-01-01", end: "2026-02-01", policy: "service_period_straight_line_v1" });
  await ui.click("試算並送核");
  const search = "period=2026-01-01:2026-02-01";
  await ui.open("finance-checker", search, "FinanceCloseScreen");
  const run = ui.main.querySelector("article");
  assert.ok(run.textContent.includes(invoice));
  assert.match(run.textContent, /2026-01-01 至 2026-02-01終止生效 2026-01-162026-01-01 至 2026-01-16/);
  assert.match(run.textContent, /分錄預覽：借 預收收入 483 TWD ／ 貸 服務收入 483 TWD。會計科目待公司核定/);
  await ui.fill({ reason: "reviewed" }, run);
  await ui.click("登錄合成附件", run);
  await ui.click("送出認列覆核", run);
  assert.match(ui.text(), /控制總額 借方 483 TWD ／ 貸方 483 TWD（借貸相符）/);
  assert.doesNotMatch(ui.text(), /分錄預覽/);
});

const s151 = "FinanceReconciliationScreen";

test("differences: three sources side by side, and only the checker decides", async t => {
  const ui = await mount(t);
  const { payment } = await rpc({ receipt: "1000" });
  const [row] = await ui.list("reconciliation-items");
  await ui.open("finance-operator", "item=" + row.id, s151);
  assert.match(ui.text(), /短收或溢收1050 TWD1000 TWD-50 TWD/);
  assert.match(ui.text(), /契約應收金流交易銀行結算.*待銀行結算，不能視為已入帳/);
  assert.ok(ui.text().includes(payment));
  assert.match(ui.text(), /須由匯入人以外的財務覆核員決定/);
  assert.ok(!ui.button("提交處理決定"));
  await ui.open("finance-checker", "item=" + row.id, s151);
  await ui.fill({ decision: "match", reason: "try_match" });
  await ui.click("登錄合成附件");
  await ui.click("提交處理決定");
  assert.match(ui.main.querySelector('[role="alert"]').textContent, /reconciliation_payment_mismatch/);
  assert.equal((await ui.list("reconciliation-items"))[0].version, row.version);
});

test("differences: a lost resolution reply can only recover the original decision", async t => {
  const ui = await mount(t);
  await rpc({ receipt: "1100" });
  const [row] = await ui.list("reconciliation-items");
  await ui.open("finance-checker", "item=" + row.id, s151);
  await ui.fill({ decision: "reject", reason: "verify_original" });
  await ui.click("登錄合成附件");
  const path = root + "reconciliation-items/" + row.id + "/resolution";
  ui.drop(url => url === path);
  await ui.click("提交處理決定");
  const panel = ui.main.querySelector('[data-state="unknown"]');
  assert.match(panel.textContent, /結果未知.*不可重送/);
  assert.ok(ui.button("提交處理決定").matches(":disabled"));
  const [saved] = await ui.list("reconciliation-items");
  assert.deepEqual([saved.id, saved.version, saved.reason_code], [row.id, row.version + 1, "verify_original"]);
  await ui.click("查詢原筆", panel);
  const attempts = ui.posts().filter(call => call.path === path);
  assert.equal(attempts.length, 2);
  assert.ok(attempts[0].key);
  assert.equal(attempts[1].key, attempts[0].key);
  assert.equal(attempts[1].body, attempts[0].body);
  assert.deepEqual(await ui.list("reconciliation-items"), [saved]);
  assert.equal(ui.main.querySelector('[data-state="unknown"]'), null);
});

test("differences: a competing decision keeps the draft and must be compared first", async t => {
  const ui = await mount(t);
  await rpc({ receipt: "1100" });
  const [row] = await ui.list("reconciliation-items");
  await ui.open("finance-checker", "item=" + row.id, s151);
  await ui.fill({ decision: "reject", reason: "my_draft" });
  await ui.click("登錄合成附件");
  await rpc({ decide: "reject" });
  await ui.click("提交處理決定");
  assert.match(ui.main.querySelector('[data-state="changed"]').textContent, /他人已修改此物件.*第 1 版.*第 2 版/);
  assert.equal(ui.main.querySelector('[name="reason"]').value, "my_draft");
  await ui.click("比較差異");
  assert.match(ui.text(), /待處理 → 查明中.*無 → competing_review/);
  await ui.click("重新套入仍有效內容");
  assert.equal(ui.main.querySelector('[name="reason"]').value, "my_draft");
  await ui.click("提交處理決定");
  const [saved] = await ui.list("reconciliation-items");
  assert.deepEqual([saved.version, saved.reason_code], [3, "my_draft"]);
});

test("differences: another payer is sent to the restricted check without showing its content", async t => {
  const ui = await mount(t);
  await rpc({ receipt: "1050", payer: true });
  const [row] = await ui.list("reconciliation-items");
  await ui.open("finance-checker", "item=" + row.id, s151);
  assert.match(ui.text(), /付款人待核對.*核實前不入帳。此頁不顯示檢核內容/);
  assert.ok(ui.button("轉受限檢核"));
  assert.doesNotMatch(ui.text(), /synthetic-other-payer/);
});

test("differences: an outage is not shown as zero", async t => {
  const ui = await mount(t);
  ui.drop(path => path.startsWith(root + "reconciliation-items"));
  await ui.open("finance-operator", "", s151);
  assert.match(ui.main.querySelector('[role="alert"]').textContent, /操作失敗/);
  assert.doesNotMatch(ui.text(), /沒有差異/);
  await ui.click("重新整理");
  assert.match(ui.text(), /已成功讀取，此狀態沒有差異（不限日期）。資料時點 \d{4}-/);
});

test("close: a late invoice goes through adjustment review and posts in an open period", async t => {
  const ui = await mount(t);
  const { invoice } = await rpc({ closed: true });
  const search = "period=2026-01-01:2026-02-01";
  await ui.open("finance-operator", search, "FinanceCloseScreen");
  const form = ui.button("送核關帳後補認列")?.closest("form");
  assert.ok(form, "missing adjustment form on the locked period");
  await ui.fill({ policy: "service_period_straight_line_v1", reason: "late_invoice" }, form);
  await ui.click("登錄合成附件", form);
  await ui.click("送核關帳後補認列", form);
  const sent = JSON.parse(ui.posts().at(-1).body);
  assert.equal(sent.adjustment.reason_code, "late_invoice");
  assert.ok(sent.adjustment.evidence_asset_id);
  assert.deepEqual([sent.period_start, sent.period_end], ["2026-01-01", "2026-02-01"]);
  assert.ok(ui.text().includes(invoice));
  assert.ok(!ui.button("送出認列覆核"));

  await ui.open("finance-checker", search, "FinanceCloseScreen");
  assert.ok(!ui.button("送核關帳後補認列"));
  const run = ui.button("送出認列覆核").closest("article");
  assert.ok(run.textContent.includes(invoice));
  await ui.fill({ date: "2026-02-03", reason: "verified" }, run);
  await ui.click("登錄合成附件", run);
  await ui.click("送出認列覆核", run);
  assert.equal(JSON.parse(ui.posts().at(-1).body).accounting_date, "2026-02-03");
  assert.equal(ui.posts().at(-1).status, 200);
  assert.match(ui.text(), /原期間已鎖定（第 2 版，已重編）.*調整 1000 TWD，入帳 2026-02-03/);
});

test("close: looking up an unknown accounting receipt refreshes the same batch and period without resending", async t => {
  const ui = await mount(t);
  const { journals, tax } = await rpc({ posted: true });
  await ui.open("finance-operator", "period=2026-01-01:2026-02-01", "FinanceCloseScreen");
  const send = "匯出 " + journals.length + " 筆分錄";
  await ui.fill({ accounts: "synthetic-accounts", tax }, ui.button(send).closest("form"));
  await ui.click(send);
  const [batch] = await ui.list("accounting-exports");
  assert.match(ui.text(), /外部接收結果未知/);
  assert.ok(!ui.button(send));
  await ui.click(batch.id);
  const detail = () => ui.main.querySelector('[aria-label="匯出批次明細"]');
  await ui.click("查詢原筆", detail());
  assert.match(detail().textContent, /相同分錄不會重新匯出/);
  const receipt = await rpc({ accept_export: batch.id, journals });
  await ui.click("查詢原筆", detail());
  assert.ok(detail().textContent.includes(receipt.acknowledgement_ref));
  assert.doesNotMatch(ui.text(), /外部接收結果未知|待外部回執/);
  assert.match(ui.text(), /待覆核關帳版本/);
  assert.equal(ui.posts().length, 1);
  assert.deepEqual(await ui.list("accounting-exports"), [receipt]);
});
