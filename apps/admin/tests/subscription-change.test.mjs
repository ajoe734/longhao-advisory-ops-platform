// S04.1 lookups and recovery, the S04.2 decision drawer and the S04.3 change drawer, through the real screens.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { before } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const fixture = fileURLToPath(new URL("src/subscription-change-fixture.jsx", admin));
let code;
before(async () => {
  const [bundle] = await build({
    root: fileURLToPath(admin), configFile: false, logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [{
      name: "subscription-change-fixture",
      resolveId(id) { if (id === fixture) return id; },
      load(id) {
        if (id === fixture) return `
          import React from "react";
          import { flushSync } from "react-dom";
          import { createRoot } from "react-dom/client";
          import { SubscriptionApplicationScreen, SubscriptionApplicationsScreen } from "./screens/subscriptions";
          import { ContractScreen } from "./screens/onboarding";
          const root = createRoot(document.getElementById("root"));
          window.render = (name, props) => flushSync(() =>
            root.render(React.createElement({ SubscriptionApplicationScreen, SubscriptionApplicationsScreen, ContractScreen }[name], props)));
          window.unmount = () => root.unmount();
        `;
      },
    }],
    build: { write: false, lib: { entry: fixture, formats: ["iife"], name: "SubscriptionChange" } },
  });
  code = bundle.output.find(item => item.type === "chunk").code;
});

const uuid = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-21T06:00:00Z";
const appId = uuid(1), contractId = uuid(12);
const staff = { actor_type: "human", actor_id: uuid(3), key: "staff", label: "合成人員", group: "合成", authorization: "synthetic",
  roles: ["cms_operator", "company_acceptor", "contract_operator"] };
const problem = (status, code, detail = "合成錯誤說明") =>
  Response.json({ status, code, detail, correlation_id: uuid(status), retryable: false }, { status });

async function until(predicate, what) {
  for (let i = 0; i < 150; i++) {
    if (predicate()) return;
    await delay(10);
  }
  assert.fail("missing " + what);
}

function mount(t, screen, path, template, routes, identity = staff, search) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://synthetic.invalid/admin/#" + path, runScripts: "outside-only", pretendToBeVisual: true,
  });
  const { document } = window;
  Object.defineProperty(window.crypto, "subtle", { value: crypto.subtle });
  window.TextEncoder = TextEncoder;
  // jsdom has no modal dialog. Focus trapping and the 1440x900 layout need a real browser.
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  const confirms = [];
  window.confirm = message => { confirms.push(message); return true; };
  const posts = [], unexpected = [];
  const fetcher = async (url, init = {}) => {
    const method = init.method ?? "GET";
    const reply = routes[method + " " + url];
    if (method === "POST") {
      const headers = new Headers(init.headers);
      posts.push({ url, body: JSON.parse(init.body), key: headers.get("Idempotency-Key"), etag: headers.get("If-Match") });
    }
    if (!reply) { unexpected.push(method + " " + url); return problem(404, "not_found"); }
    return reply(posts.length, new Headers(init.headers), posts.at(-1));
  };
  window.eval(code);
  t.after(() => { window.unmount(); window.close(); assert.deepEqual(unexpected, []); });
  const renderAs = actor => window.render(screen, { path, template, identity: actor, fetcher, search });
  renderAs(identity);
  const text = () => document.body.textContent;
  const button = label => [...document.querySelectorAll("button")].find(row => row.textContent === label);
  const field = label => [...document.querySelectorAll("label")].find(row => row.textContent.trim().startsWith(label)).querySelector("input");
  const type = (label, value) => {
    const input = field(label);
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  };
  const pick = label => [...document.querySelectorAll("label")].find(row => row.textContent.trim().startsWith(label)).querySelector("input").click();
  return { routes, window, document, text, button, field, type, pick, posts, confirms, renderAs, waitFor: value => until(() => text().includes(value), value) };
}

// ------------------------------------------------------------- S04.1 / S04.2
const progress = {
  application_id: appId, application_version: 7, state: "review_in_progress", plan_id: "standard_member", policy_status: "TBD",
  package_version_id: uuid(6), package_sha256: null, fixed_total: null, portfolios: [], shared_model_ref: null,
  preceding_contract_id: null, handoff_id: null, evaluation_version: null,
  customer_signature: { state: "verified", at, id: uuid(7) }, checks: { kyc: "passed", suitability: "passed", business_clearance: "passed" },
  company_acceptance: "pending", contract_id: null, contract_state: null, effective_at: null, termination_effective_at: null,
  payment: { state: "pending", id: null }, refund: null, entitlement: { state: "locked", active_ids: [] },
  legendflow: { state: "pending", receipt: null }, can_withdraw: false,
};
const review = {
  id: appId, tenant_id: uuid(4), version: 7, customer_id: uuid(5), package_version_id: uuid(6), state: "review_in_progress",
  customer_signature_id: uuid(7), kyc_status: "approved", kyc_submission_id: uuid(8), suitability_status: "suitable",
  suitability_assessment_id: uuid(9), business_clearance: "approved", business_clearance_id: uuid(10), payment_status: "pending",
  payment_id: null, company_accepted_at: null, contract_id: null, decisions: [],
};
const progressUrl = "/api/v1/subscriptions/applications/" + appId;
const appUrl = "/api/v1/applications/" + appId;

function openCase(t, { value = {}, routes = {}, identity = staff } = {}) {
  return mount(t, "SubscriptionApplicationScreen", "/applications/" + appId, "/applications/:id", {
    ["GET " + progressUrl]: () => Response.json({ ...progress, ...value }),
    ["GET " + appUrl + "/company-acceptance"]: () => Response.json(review, { headers: { ETag: '"7"' } }),
    ...routes,
  }, identity);
}
const matrix = (ui, name) => [...ui.document.querySelectorAll(".case-matrix tbody tr")]
  .find(row => row.querySelector("th").textContent === name);

test("each condition shows its own state, owner and next step, and only real blockers are marked", async t => {
  const ui = openCase(t, { value: { checks: { ...progress.checks, business_clearance: "pending" } } });
  await until(() => ui.document.querySelector(".case-matrix"), "matrix");
  const rows = [...ui.document.querySelectorAll(".case-matrix tbody tr")];
  assert.deepEqual(rows.map(row => row.querySelector("th").textContent),
    ["客簽", "KYC", "適合度", "AML 業務准入", "公司承接", "契約生效", "財會收款", "訊號權益", "LegendFlow 同步"]);
  assert.deepEqual(rows.filter(row => row.dataset.blocking === "true").map(row => row.querySelector("th").textContent),
    ["AML 業務准入", "公司承接"]);
  assert.match(matrix(ui, "AML 業務准入").textContent, /待處理.*授權審查人員中性查核中/);
});

test("an unknown signature is looked up at its source and never re-signed from here", async t => {
  const ui = openCase(t, {
    value: { state: "draft", customer_signature: { state: "unknown", at: null, id: null } },
    routes: { ["GET " + appUrl + "/customer-signature"]: () => Response.json({
      application_id: appId, state: "unknown", provider_state: null, checked_at: "2026-12-21T07:00:00Z",
      session: { provider_session_ref: "synthetic-session-1", created_at: at, expires_at: at } }) },
  });
  await until(() => ui.button("查詢原簽署"), "lookup");
  assert.match(matrix(ui, "客簽").textContent, /簽署結果待查.*查明前不可重新簽署/);
  ui.button("查詢原簽署").click();
  await ui.waitFor("原簽署事件 synthetic-session-1");
  assert.match(ui.text(), /最後查詢 2026年12月21日.*結果查明前不可要求客戶重新簽署/);
  assert.equal(Boolean(ui.button("建立契約客簽")), false);
  assert.deepEqual(ui.posts, []);
});

const active = {
  state: "accepted", company_acceptance: "accepted", contract_id: contractId, contract_state: "effective", effective_at: at,
  payment: { state: "confirmed", id: uuid(20) }, entitlement: { state: "active", active_ids: [uuid(21)] },
};
test("S04.1 tracks the same unanswered renewal payment through confirmation without another charge", async t => {
  const paid = { ...progress, ...active, as_of: at, waiting_on: null,
    fixed_total: { amount: "1500.00", currency: "TWD" }, billing_interval: "month",
    legendflow: { state: "acknowledged", receipt: { receipt_ref: "synthetic-current", received_at: at } } };
  let current = { ...paid, payment: { state: "pending", id: uuid(20) }, waiting_on: "payment",
    entitlement: { state: "locked", active_ids: [] }, legendflow: { state: "pending", receipt: null } };
  const ui = openCase(t, { routes: { ["GET " + progressUrl]: () => Response.json(current) } });
  await ui.waitFor("原款項 " + uuid(20));
  const payment = () => matrix(ui, "財會收款");
  assert.match(payment().textContent, /款項待查.*查核原交易.*請勿再次付款/);
  assert.equal(payment().dataset.blocking, "true");
  assert.equal(payment().querySelector("a"), null);
  assert.match(ui.text(), /1500\.00 TWD／月/);
  assert.doesNotMatch(ui.text(), /synthetic-current/);
  const finance = openCase(t, { value: current, identity: { ...staff, roles: ["contract_operator", "finance_checker"] } });
  await finance.waitFor("收款與對帳");
  assert.equal(matrix(finance, "財會收款").querySelector("a").getAttribute("href"), "#/finance/reconciliation");
  assert.deepEqual(finance.posts, []);
  current = paid;
  ui.button("重新查詢").click();
  await ui.waitFor("synthetic-current");
  assert.match(payment().textContent, new RegExp("已確認.*原款項 " + uuid(20)));
  assert.equal(payment().dataset.blocking, "false");
  assert.deepEqual(ui.posts, []);
});

test("S04.1 keeps an unmatched receipt with finance after company acceptance", async t => {
  const value = { ...progress, state: "accepted", company_acceptance: "accepted", contract_id: contractId,
    contract_state: "accepted", payment: { state: "received", id: uuid(20) }, waiting_on: "payment" };
  const ui = openCase(t, { value });
  await ui.waitFor("原款項 " + uuid(20));
  const row = matrix(ui, "財會收款");
  assert.equal(row.dataset.blocking, "true");
  assert.match(row.textContent, /已收款.*核對契約.*查核原交易.*請勿再次付款/);
  assert.doesNotMatch(row.textContent, /必須承接/);
  assert.equal(row.querySelector("a"), null);
  assert.deepEqual(ui.posts, []);
});

test("recovery is offered to contract operators and a refusal keeps the same request key", async t => {
  const legendflow = { state: "unknown", receipt: null, event_ref: "legendflow-activation:1", submitted_at: at, last_checked_at: at,
    next_check_at: at, escalation_required_at: null, backfilled_at: null };
  const url = progressUrl + "/activation-sync/retry";
  const ui = openCase(t, { value: { ...active, legendflow }, routes: {
    ["POST " + url]: () => problem(409, "activation_result_unknown", "來源尚未確認原開通未執行，請等待查明後再恢復。") } });
  await until(() => ui.button("恢復原開通事件"), "recovery");
  for (const attempt of [1, 2]) {
    ui.button("恢復原開通事件").click();
    await until(() => ui.posts.length === attempt && /來源尚未確認原開通未執行/.test(ui.text())
      && !ui.button("恢復原開通事件").disabled, "refusal " + attempt);
  }
  assert.equal(new Set(ui.posts.map(row => row.key)).size, 1);
  for (const post of ui.posts) {
    assert.deepEqual(post.body, { reason_code: "provider_confirmed_not_executed", event_ref: legendflow.event_ref });
  }

  const reader = openCase(t, { value: { ...active, legendflow }, identity: { ...staff, roles: ["cms_operator"] } });
  await until(() => reader.document.querySelector(".case-matrix"), "matrix");
  assert.equal(reader.button("恢復原開通事件"), undefined);
});

test("a missing original activation reference requires a fresh read before recovery", async t => {
  const ui = openCase(t, { value: { ...active, legendflow: { state: "unknown", receipt: null } } });
  await ui.waitFor("網站可用性待確認");
  assert.equal(Boolean(ui.button("恢復原開通事件")), false);
  assert.ok(ui.button("重新查詢"));
  assert.deepEqual(ui.posts, []);
});

test("a declined paid case and a terminated contract each show the money separately", async t => {
  const declined = openCase(t, { value: { state: "rejected", company_acceptance: "rejected",
    payment: { state: "refund_review", id: uuid(20) }, entitlement: { state: "closed", active_ids: [] }, legendflow: { state: "stopped", receipt: null } } });
  await declined.waitFor("不承接／款項處理中");
  assert.match(matrix(declined, "財會收款").textContent, new RegExp("款項處理中原款項 " + uuid(20) + ".*沿原筆款項處理退回，不另建應收"));

  const ended = openCase(t, { value: { ...active, contract_state: "terminated", termination_effective_at: at,
    refund: { state: "reconciliation_required", id: uuid(30), confirmed_at: null }, entitlement: { state: "revoked", active_ids: [] },
    legendflow: { state: "stopped", receipt: null } } });
  await until(() => ended.document.querySelector('[aria-label="終止與退款時間線"]'), "timeline");
  const timeline = ended.document.querySelector('[aria-label="終止與退款時間線"]').textContent;
  assert.match(timeline, /權益截止2026年12月21日.*終止已生效.*退款狀態結果待查/);
});

const receiptRow = decision => ({
  id: uuid(11), tenant_id: uuid(4), application_id: appId, actor_id: staff.actor_id, version: 1, decision, allowed_actions: [],
  decided_at: at, created_at: at, updated_at: at, decision_evidence_ids: [uuid(7)], intended_effective_at: null, contract_id: null,
});
const receipt = decision => Response.json(receiptRow(decision), { headers: { ETag: '"1"' } });

const acceptor = { ...staff, key: "acceptor", roles: ["company_acceptor"] };
const acceptance = "POST " + appUrl + "/company-acceptance";
const open = async (t, options = {}) => {
  const ui = openCase(t, { identity: acceptor, ...options });
  await until(() => ui.button("請先選擇決定"), "decision form");
  return ui;
};
const submitButton = ui => ui.document.querySelector('[aria-label="公司承接決定"] button[type="submit"]');
const preview = ui => ui.document.querySelector('[aria-label="對客說明預覽"] p').textContent;
function assertBlockedAcceptance(ui) {
  assert.ok(submitButton(ui).disabled);
  assert.doesNotMatch(preview(ui), /公司可提供您申辦的服務/);
  assert.equal(ui.posts.length, 0);
}

test("the company acceptor alone reads the case, keeps the draft when the drawer closes and sends one acceptance", async t => {
  let progressReads = 0;
  const ui = await open(t, { routes: { [acceptance]: () => receipt("accept"),
    ["GET " + progressUrl]: () => { progressReads++; return Response.json(progress); } } });
  const dialog = ui.document.querySelector("dialog");
  assert.equal(dialog.open, false);
  ui.button("處理公司承接決定").click();
  assert.equal(dialog.open, true);
  assert.match(dialog.textContent, new RegExp("決定對象申辦 " + appId + "・版本 7.*只適用本申辦，不影響同客戶其他契約"));
  ui.pick("確認承接");
  await ui.waitFor("對客說明預覽");
  ui.type("理由代碼", "CASE_CHECK");
  await delay(20);
  assert.ok(submitButton(ui).disabled, "capacity has to be confirmed");
  assertBlockedAcceptance(ui);
  ui.pick("已確認合資格人員與容量");
  ui.type("約定服務起始", "2027-01-01T09:00");
  await until(() => !submitButton(ui).disabled, "complete acceptance");
  ui.button("關閉").click();
  ui.button("處理公司承接決定").click();
  assert.equal(ui.field("理由代碼").value, "CASE_CHECK");
  assert.match(ui.document.querySelector('[aria-label="對客說明預覽"]').textContent, /服務自 2027年1月1日 上午9:00（臺北） 起/);
  assert.doesNotMatch(ui.document.querySelector('[aria-label="對客說明預覽"]').textContent, /CASE_CHECK/);
  submitButton(ui).click();
  submitButton(ui).click();
  await ui.waitFor("本次公司決策：確認承接");
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.posts[0].etag, '"7"');
  assert.equal(ui.posts[0].body.intended_effective_at, "2027-01-01T01:00:00.000Z");
  assert.equal(ui.posts[0].body.service_capacity, "confirmed");
  await until(() => progressReads === 2, "progress is read again after the decision");
});

test("switching capacity cannot silently submit the later start as a confirmed arrangement", async t => {
  const ui = await open(t, { routes: { [acceptance]: () => receipt("accept") } });
  ui.pick("確認承接");
  await ui.waitFor("服務負責人與容量");
  ui.type("理由代碼", "CAPACITY");
  ui.pick("目前無合格容量，客戶已同意較晚起始");
  await ui.waitFor("客戶同意新起始的證據 ID");
  ui.type("約定服務起始", "2027-02-01T09:00");
  ui.type("客戶同意新起始的證據 ID", uuid(62));
  await until(() => !submitButton(ui).disabled, "completed later start");
  ui.pick("已確認合資格人員與容量");
  await until(() => !ui.document.body.textContent.includes("客戶同意新起始的證據 ID"), "confirmed capacity");
  assert.equal(ui.field("約定服務起始").value, "");
  ui.pick("目前無合格容量，客戶已同意較晚起始");
  await ui.waitFor("客戶同意新起始的證據 ID");
  assert.equal(ui.field("客戶同意新起始的證據 ID").value, "");
  assert.ok(submitButton(ui).disabled);
  ui.pick("已確認合資格人員與容量");
  await until(() => !submitButton(ui).disabled, "confirmed without a scheduled date");
  assert.equal(preview(ui), "公司可提供您申辦的服務，服務自約定條件完成後開始。");
  const before = Date.now();
  submitButton(ui).click();
  await until(() => ui.posts.length === 1, "acceptance");
  assert.equal(ui.posts[0].body.service_capacity, "confirmed");
  assert.equal(ui.posts[0].body.start_consent_evidence_id, undefined);
  const effective = Date.parse(ui.posts[0].body.intended_effective_at);
  assert.ok(effective >= before && effective <= Date.now());
});

test("without capacity nothing can be accepted, and a later start needs the customer's own consent", async t => {
  const ui = await open(t, { routes: { [acceptance]: () => receipt("accept") } });
  ui.pick("確認承接");
  await ui.waitFor("服務負責人與容量");
  ui.type("理由代碼", "CAPACITY");
  ui.pick("沒有可行的承接安排");
  await ui.waitFor("不可先開通再補足人員");
  assertBlockedAcceptance(ui);
  ui.pick("目前無合格容量，客戶已同意較晚起始");
  await ui.waitFor("客戶同意新起始的證據 ID");
  assertBlockedAcceptance(ui);
  ui.type("約定服務起始", "2020-02-01T09:00");
  ui.type("客戶同意新起始的證據 ID", uuid(61));
  await delay(20);
  assert.ok(submitButton(ui).disabled, "a past date cannot be a later start");
  await ui.waitFor("延後起始必須選擇未來時間");
  assertBlockedAcceptance(ui);
  submitButton(ui).click();
  assert.equal(ui.posts.length, 0);
  ui.type("約定服務起始", "2099-02-01T09:00");
  await delay(20);
  assert.ok(submitButton(ui).disabled, "consent evidence is missing");
  assertBlockedAcceptance(ui);
  ui.type("客戶同意新起始的證據 ID", "invalid");
  await delay(20);
  assert.ok(submitButton(ui).disabled, "malformed consent must not enable acceptance");
  await ui.waitFor("請核對新起始同意證據的 UUID 格式");
  assertBlockedAcceptance(ui);
  submitButton(ui).click();
  assert.equal(ui.posts.length, 0);
  ui.type("客戶同意新起始的證據 ID", uuid(62));
  await until(() => !submitButton(ui).disabled, "consented later start");
  assert.match(preview(ui), /公司可提供您申辦的服務，服務自 2099年2月1日 上午9:00（臺北） 起/);
  const clock = t.mock.method(ui.document.defaultView.Date, "now", () => Date.parse("2099-02-01T01:00:00Z"));
  try {
    submitButton(ui).click();
    await until(() => submitButton(ui).disabled && !ui.field("客戶同意新起始的證據 ID").value, "start elapsed while open");
    assert.equal(ui.posts.length, 0);
  } finally {
    clock.mock.restore();
  }
  ui.type("約定服務起始", "2099-02-01T10:00");
  ui.type("客戶同意新起始的證據 ID", uuid(64));
  await until(() => !submitButton(ui).disabled, "replacement start and evidence");
  ui.type("約定服務起始", "2099-02-02T09:00");
  await until(() => submitButton(ui).disabled && !ui.field("客戶同意新起始的證據 ID").value, "date change clears consent");
  assertBlockedAcceptance(ui);
  ui.type("客戶同意新起始的證據 ID", uuid(63));
  await until(() => !submitButton(ui).disabled, "new date consent");
  submitButton(ui).click();
  await until(() => ui.posts.length === 1, "acceptance");
  assert.equal(ui.posts[0].body.intended_effective_at, "2099-02-02T01:00:00.000Z");
  assert.equal(ui.posts[0].body.service_capacity, "later_start");
  assert.equal(ui.posts[0].body.start_consent_evidence_id, uuid(63));
});

test("a return names what to correct and by whom, and a refusal follows the original payment", async t => {
  const returned = await open(t, { routes: { [acceptance]: () => receipt("request_changes") } });
  returned.pick("退回補正");
  await returned.waitFor("補正項目（至少一項）");
  returned.type("理由代碼", "TERMS");
  await delay(20);
  assert.ok(submitButton(returned).disabled, "an item is required");
  assert.match(preview(returned), /請選擇補正項目/);
  returned.pick("方案或契約條款");
  await until(() => !submitButton(returned).disabled, "named correction");
  assert.match(returned.document.querySelector('[aria-label="對客說明預覽"]').textContent, /需要補正：方案或契約條款。.*現有的其他服務不受影響/);
  submitButton(returned).click();
  await until(() => returned.posts.length === 1, "return");
  assert.deepEqual(returned.posts[0].body.correction_items, ["contract_terms"]);

  const paid = { ...review, payment_status: "paid", payment_id: uuid(20), business_clearance: "pending" };
  const declined = await open(t, { routes: { [acceptance]: () => receipt("reject"),
    ["GET " + appUrl + "/company-acceptance"]: () => Response.json(paid, { headers: { ETag: '"7"' } }) } });
  assert.match(declined.text(), new RegExp("原款項 " + uuid(20) + "。已收款不是必須承接的理由"));
  declined.pick("確認承接");
  await declined.waitFor("尚有必要審查未通過，無法承接");
  declined.pick("不承接");
  declined.type("理由代碼", "NO_SERVICE");
  await until(() => !submitButton(declined).disabled, "refusal");
  assert.match(declined.document.querySelector('[aria-label="對客說明預覽"]').textContent, /無法承接本次申辦。已收款項由財會沿原付款處理/);
  submitButton(declined).click();
  await until(() => declined.posts.length === 1, "refusal sent");
  assert.equal(declined.posts[0].body.decision, "reject");
  assert.equal("correction_items" in declined.posts[0].body, false);
});

const items = [{ code: "risk_tolerance", name: "風險承受度" }, { code: "investment_horizon", name: "投資期間" }];
const sheetOf = (registration_items, decisions = []) => () =>
  Response.json({ ...review, decisions, ...(registration_items && { registration_items }) }, { headers: { ETag: '"7"' } });

test("a customer data return names the website items, from the list the server gives", async t => {
  const earlier = { ...receiptRow("request_changes"), id: uuid(70), correction_items: ["customer_data"], requested_fields: ["investment_horizon", "old_item"] };
  const ui = await open(t, { routes: { [acceptance]: () => receipt("request_changes"),
    ["GET " + appUrl + "/company-acceptance"]: sheetOf({ state: "available", items }, [earlier]) } });
  assert.match(ui.document.querySelector('[aria-label="先前決定"]').textContent, /客戶基本資料（投資期間、old_item）/);
  ui.pick("退回補正");
  await ui.waitFor("補正項目（至少一項）");
  ui.type("理由代碼", "DATA");
  assert.doesNotMatch(ui.text(), /請客戶更正的資料/);
  ui.pick("客戶基本資料");
  await ui.waitFor("請客戶更正的資料（1 至 20 項）");
  await delay(20);
  assert.ok(submitButton(ui).disabled, "an item is required");
  ui.pick("風險承受度");
  await until(() => !submitButton(ui).disabled, "named item");
  submitButton(ui).click();
  await until(() => ui.posts.length === 1, "return");
  assert.deepEqual(ui.posts[0].body.correction_items, ["customer_data"]);
  assert.deepEqual(ui.posts[0].body.requested_fields, ["risk_tolerance"]);
});

test("a customer data return the server refuses is not recorded and can be corrected", async t => {
  const ui = await open(t, { routes: { [acceptance]: n => n === 1 ? problem(422, "item_not_in_original") : receipt("request_changes"),
    ["GET " + appUrl + "/company-acceptance"]: sheetOf({ state: "available", items }) } });
  ui.pick("退回補正");
  await ui.waitFor("補正項目（至少一項）");
  ui.type("理由代碼", "DATA");
  ui.pick("客戶基本資料");
  await ui.waitFor("請客戶更正的資料");
  ui.pick("風險承受度");
  await until(() => !submitButton(ui).disabled, "named item");
  submitButton(ui).click();
  await ui.waitFor("所選項目已不在客戶原件內，未送出退回");
  await until(() => !submitButton(ui).disabled, "draft is still there");
  ui.pick("風險承受度");
  ui.pick("投資期間");
  await delay(20);
  submitButton(ui).click();
  await until(() => ui.posts.length === 2, "corrected return");
  assert.deepEqual(ui.posts[1].body.requested_fields, ["investment_horizon"]);
  assert.notEqual(ui.posts[1].key, ui.posts[0].key);
});

test("items chosen for a customer data return are not sent with another return", async t => {
  const ui = await open(t, { routes: { [acceptance]: () => receipt("request_changes"),
    ["GET " + appUrl + "/company-acceptance"]: sheetOf({ state: "available", items }) } });
  ui.pick("退回補正");
  await ui.waitFor("補正項目（至少一項）");
  ui.type("理由代碼", "TERMS");
  ui.pick("客戶基本資料");
  await ui.waitFor("請客戶更正的資料");
  ui.pick("風險承受度");
  ui.pick("客戶基本資料");
  ui.pick("方案或契約條款");
  await until(() => !submitButton(ui).disabled, "other return");
  submitButton(ui).click();
  await until(() => ui.posts.length === 1, "return");
  assert.deepEqual(ui.posts[0].body.correction_items, ["contract_terms"]);
  assert.equal("requested_fields" in ui.posts[0].body, false);
});

for (const [name, list] of [["unknown", { state: "unknown", items: [] }], ["missing", undefined], ["empty", { state: "available", items: [] }]])
  test(`an ${name} item list blocks a customer data return until it can be read, and keeps the draft`, async t => {
    let current = list;
    const ui = await open(t, { routes: { [acceptance]: () => receipt("request_changes"),
      ["GET " + appUrl + "/company-acceptance"]: () => sheetOf(current)() } });
    ui.pick("退回補正");
    await ui.waitFor("補正項目（至少一項）");
    ui.type("理由代碼", "DATA");
    ui.pick("客戶基本資料");
    await ui.waitFor(name === "empty" ? "來源沒有列出可更正的項目" : "可更正的項目未知");
    await delay(20);
    assert.ok(submitButton(ui).disabled);
    submitButton(ui).click();
    assert.deepEqual(ui.posts, []);

    current = { state: "available", items };
    ui.button("重新讀取項目").click();
    await ui.waitFor("風險承受度");
    assert.equal(ui.field("理由代碼").value, "DATA");
    ui.pick("風險承受度");
    await until(() => !submitButton(ui).disabled, "readable list");
  });

test("without a website receipt the return names nothing and says why", async t => {
  const earlier = { ...receiptRow("request_changes"), id: uuid(71), correction_items: ["customer_data"], requested_fields: [], no_items_reason: "no_registration" };
  const ui = await open(t, { routes: { [acceptance]: () => receipt("request_changes"),
    ["GET " + appUrl + "/company-acceptance"]: sheetOf({ state: "no_registration", items: [] }, [earlier]) } });
  assert.match(ui.document.querySelector('[aria-label="先前決定"]').textContent, /客戶基本資料（網站尚無收件，未指定項目）/);
  ui.pick("退回補正");
  await ui.waitFor("補正項目（至少一項）");
  ui.type("理由代碼", "DATA");
  ui.pick("客戶基本資料");
  await ui.waitFor("網站尚無此客戶的收件，沒有項目可選");
  assert.doesNotMatch(ui.text(), /可更正的項目未知|來源沒有列出/);
  await until(() => !submitButton(ui).disabled, "return without items");
  submitButton(ui).click();
  await until(() => ui.posts.length === 1, "return");
  assert.deepEqual(ui.posts[0].body.requested_fields, []);
});

for (const [state, held_reason, words] of [
  ["pending", null, "更正要求結果待確認，確認前不可承接"], ["failed", null, "更正要求未被接受，請契約營運查明"],
  ["correction_requested", null, "已向客戶提出更正，等待新版資料與核對"], ["held", "no_registration", "網站尚無收件，等待客戶首次送出資料並核對"],
]) test(`a customer data return shown as ${state} says what happens next`, async t => {
  const ui = await open(t, { routes: { ["GET " + appUrl + "/company-acceptance"]: () => Response.json({ ...review, kyc_status: "refresh_required",
    customer_data_return: { decision_id: uuid(72), state, held_reason } }, { headers: { ETag: '"7"' } }) } });
  assert.ok(ui.document.querySelector('[aria-label="決定對象"]').textContent.includes(words));
});

// ------------------------------------------------ the member signs again or chooses other terms on the same application
const member = { ...staff, key: "member", actor_type: "customer", roles: ["member"] };
const returned = { waiting_on: "correction", company_acceptance: "changes_requested", can_revise: true, can_withdraw: true, package_sha256: "a".repeat(64),
  company_decision: { decision: "request_changes", decided_at: at, correction_items: ["contract_terms"], reason_code: null } };
const plan = (plan_id, title) => ({ plan_id, title, service_scope: null, fixed_price: { amount: "36000.00", currency: "TWD" }, billing_interval: "year", capacity: 1,
  available: true, customer_display_allowed: true, service_activation_allowed: true, policy_status: "TBD", shared_model_ref: null });

for (const revision of [false, true]) test("unknown customer signature blocks a second session until lookup, revision=" + revision, async t => {
  const label = revision ? "以相同內容重新簽署" : "建立契約客簽";
  const session = { provider_session_ref: "original-signing", created_at: at, expires_at: at };
  const result = { application_id: appId, state: "expired", provider_state: "expired", session, checked_at: at };
  const replies = [{ ...result, application_id: uuid(99) }, { ...result, state: "unknown", provider_state: "signed" }, result];
  const ui = openCase(t, { identity: member, value: {
    ...(revision ? returned : { state: "draft", package_sha256: "a".repeat(64) }),
    customer_signature: { state: "unknown", at: null, id: null }, waiting_on: "signature_result",
  }, routes: {
    ["GET " + appUrl + "/customer-signature"]: () => Response.json(replies.shift()),
    ["POST " + appUrl + "/customer-signature"]: () => Response.json({ redirect_url: "https://signing.example.invalid/recovered" }, { status: 202 }),
  } });
  await ui.waitFor("簽署結果待查");
  assert.equal(Boolean(ui.button(label)), false);
  ui.button("查詢原簽署").click();
  await ui.waitFor("無法核對原簽署");
  assert.doesNotMatch(ui.text(), /original-signing/);
  assert.equal(Boolean(ui.button(label)), false);
  ui.button("查詢原簽署").click();
  await ui.waitFor("原簽署事件 original-signing");
  assert.equal(Boolean(ui.button(label)), false);
  assert.deepEqual(ui.posts, []);
  ui.button("查詢原簽署").click();
  await until(() => ui.button(label), "confirmed unsigned");
  assert.match(matrix(ui, "客簽").textContent, /已逾期/);
  assert.doesNotMatch(ui.text(), /查明前不可/);
  ui.type("電子簽署同意證據 ID", uuid(73));
  ui.button(label).click();
  await ui.waitFor("https://signing.example.invalid/recovered");
  assert.equal(Boolean(ui.button(label)), false);
  assert.match(matrix(ui, "客簽").textContent, /等待客戶簽署/);
  assert.deepEqual(ui.posts.map(row => [row.url, row.etag]), [[appUrl + "/customer-signature", '"7"']]);
});

test("unknown customer signature survives a pending projection until verified", async t => {
  const states = ["unknown", "pending", "verified"];
  const ui = openCase(t, { identity: member, routes: {
    ["GET " + progressUrl]: () => {
      const state = states.shift();
      return Response.json(state === "verified" ? progress : {
        ...progress, state: "draft", package_sha256: "a".repeat(64), customer_signature: { state, at: null, id: null },
      });
    },
  } });
  await ui.waitFor("簽署結果待查");
  const previous = ui.button("重新查詢");
  previous.click();
  await until(() => !previous.isConnected && ui.button("查詢原簽署"), "pending projection");
  assert.equal(Boolean(ui.button("建立契約客簽")), false);
  assert.match(ui.text(), /簽署結果待查/);
  ui.button("重新查詢").click();
  await until(() => matrix(ui, "客簽")?.textContent.includes("已驗證"), "verified signature");
  assert.doesNotMatch(ui.text(), /簽署結果待查/);
  assert.deepEqual(ui.posts, []);
});

test("a known signature cannot disappear after a pending refresh and an empty lookup", async t => {
  const states = ["unknown", "pending"];
  const session = { provider_session_ref: "original-signing", created_at: at, expires_at: at };
  const replies = [
    { state: "not_started", provider_state: null, session: null },
    { state: "expired", provider_state: "expired", session },
  ];
  const ui = openCase(t, { identity: member, routes: {
    ["GET " + progressUrl]: () => Response.json({
      ...progress, state: "draft", package_sha256: "a".repeat(64),
      customer_signature: { state: states.shift(), at: null, id: null },
    }),
    ["GET " + appUrl + "/customer-signature"]: () => Response.json({
      application_id: appId, checked_at: at, ...replies.shift(),
    }),
  } });
  await ui.waitFor("簽署結果待查");
  const previous = ui.button("重新查詢");
  previous.click();
  await until(() => !previous.isConnected && ui.button("查詢原簽署"), "pending projection");
  ui.button("查詢原簽署").click();
  await until(() => /無法核對原簽署|尚無簽署事件/.test(ui.text()), "empty lookup");
  assert.equal(Boolean(ui.button("建立契約客簽")), false);
  assert.match(ui.text(), /無法核對原簽署/);
  ui.button("查詢原簽署").click();
  await ui.waitFor("建立契約客簽");
  assert.match(ui.text(), /原簽署事件 original-signing/);
  assert.deepEqual(ui.posts, []);
});

test("a lost request with no known signature can recover when lookup confirms no session", async t => {
  const ui = openCase(t, { identity: member, value: {
    state: "draft", package_sha256: "a".repeat(64), customer_signature: { state: "pending", at: null, id: null },
  }, routes: {
    ["POST " + appUrl + "/customer-signature"]: () => { throw new TypeError("lost"); },
    ["GET " + appUrl + "/customer-signature"]: () => Response.json({
      application_id: appId, checked_at: at, state: "not_started", provider_state: null, session: null,
    }),
  } });
  await ui.waitFor("建立契約客簽");
  ui.type("電子簽署同意證據 ID", uuid(73));
  ui.button("建立契約客簽").click();
  await ui.waitFor("簽署結果待查");
  ui.button("查詢原簽署").click();
  await ui.waitFor("尚無簽署事件");
  assert.ok(ui.button("建立契約客簽"));
  assert.equal(ui.posts.length, 1);
});

test("lost customer signature response requires an original session lookup before a new attempt", async t => {
  const session = { provider_session_ref: "original-signing", created_at: at, expires_at: at };
  const replies = ["pending", "failed"];
  const ui = openCase(t, { identity: member, value: {
    state: "draft", package_sha256: "a".repeat(64), customer_signature: { state: "pending", at: null, id: null },
  }, routes: {
    ["POST " + appUrl + "/customer-signature"]: () => { throw new TypeError("lost"); },
    ["GET " + appUrl + "/customer-signature"]: () => {
      const state = replies.shift();
      return Response.json({ application_id: appId, state, provider_state: state, session, checked_at: at });
    },
  } });
  await ui.waitFor("建立契約客簽");
  ui.type("電子簽署同意證據 ID", uuid(73));
  ui.button("建立契約客簽").click();
  await ui.waitFor("簽署結果待查");
  assert.equal(Boolean(ui.button("建立契約客簽")), false);
  const refresh = async () => {
    const previous = ui.button("重新查詢");
    previous.click();
    await until(() => !previous.isConnected && ui.button("查詢原簽署"), "progress reloaded");
    assert.equal(Boolean(ui.button("建立契約客簽")), false);
    assert.match(ui.text(), /簽署結果待查/);
  };
  await refresh();
  ui.button("查詢原簽署").click();
  await ui.waitFor("原簽署事件 original-signing");
  assert.equal(Boolean(ui.button("建立契約客簽")), false);
  await refresh();
  ui.button("查詢原簽署").click();
  await ui.waitFor("建立契約客簽");
  assert.equal(ui.posts.length, 1);
});

test("a member chooses other terms on the same application, and a lost answer is sent again as the same request", async t => {
  let current = returned;
  const ui = openCase(t, { identity: member, routes: {
    ["GET " + progressUrl]: () => Response.json({ ...progress, ...current }),
    "GET /api/v1/subscriptions/plans": () => Response.json({ items: [plan("standard_member", "標準會員")] }),
    ["POST " + progressUrl + "/revision"]: n => {
      if (n === 1) throw new TypeError("lost");
      current = { ...returned, state: "draft", application_version: 8, waiting_on: "customer_signature", can_revise: false, company_acceptance: "pending",
        customer_signature: { state: "pending", id: null, at: null } };
      return Response.json({ ...progress, ...current });
    } } });
  await ui.waitFor("公司已退回原簽署，原簽署不再使用");
  assert.ok(ui.button("以相同內容重新簽署"));
  ui.button("改選方案或模型").click();
  await until(() => ui.button("選擇標準會員"), "plans");
  assert.equal(ui.button("以相同內容重新簽署"), undefined);
  ui.button("選擇標準會員").click();
  await ui.waitFor("變更原申辦 · 標準會員");
  assert.doesNotMatch(ui.text(), /原契約 ID（僅升級填寫）/);
  ui.button("確認變更").click();
  await ui.waitFor("結果尚未確認。內容已保留");
  ui.button("確認變更").click();
  await until(() => ui.button("建立契約客簽"), "new terms wait for a signature");
  assert.equal(ui.posts[0].key, ui.posts[1].key);
  for (const post of ui.posts) assert.deepEqual([post.url, post.etag, post.body],
    [progressUrl + "/revision", '"7"', { plan_id: "standard_member", handoff_id: null }]);
  assert.doesNotMatch(ui.text(), /公司已退回原簽署/);
});

test("a member signs the unchanged terms again, and nobody else is offered to", async t => {
  const ui = openCase(t, { identity: member, value: returned, routes: {
    ["POST " + appUrl + "/customer-signature"]: () => Response.json({ redirect_url: "https://signing.example.invalid/again" }, { status: 202 }) } });
  await until(() => ui.button("以相同內容重新簽署"), "sign again");
  ui.type("電子簽署同意證據 ID", uuid(73));
  ui.button("以相同內容重新簽署").click();
  await ui.waitFor("https://signing.example.invalid/again");
  assert.deepEqual([ui.posts[0].etag, ui.posts[0].body.package_version_id], ['"7"', progress.package_version_id]);

  const other = openCase(t, { value: { ...returned, can_revise: false } });
  await other.waitFor("訂閱進度");
  assert.doesNotMatch(other.text(), /重新確認申辦內容/);
});

test("a signature returned for new terms cannot carry an acceptance, but the case can still be refused", async t => {
  const row = (id, items, evidence) => ({ ...receiptRow("request_changes"), id, correction_items: items, decision_evidence_ids: [evidence] });
  const sheet = decisions => ({ ["GET " + appUrl + "/company-acceptance"]: () =>
    Response.json({ ...review, decisions }, { headers: { ETag: '"7"' } }) });
  const fill = async ui => {
    ui.pick("確認承接");
    await ui.waitFor("服務負責人與容量");
    ui.pick("已確認合資格人員與容量");
    ui.type("理由代碼", "CASE_CHECK");
    await delay(20);
  };
  const signature = review.customer_signature_id;
  const held = await open(t, { routes: { [acceptance]: () => receipt("reject"),
    ...sheet([row(uuid(71), ["service_capacity"], signature), row(uuid(70), ["contract_terms"], signature)]) } });
  await fill(held);
  assert.match(held.text(), /原簽署已退回，等待客戶重新簽署/);
  assert.match(held.text(), /客戶重新簽署前無法承接；仍可退回補正或不承接/);
  assertBlockedAcceptance(held);
  held.pick("不承接");
  await until(() => !submitButton(held).disabled, "refusal stays possible");

  // A return of an older signature, or one that needs no signing, does not hold the current one.
  const free = await open(t, { routes: sheet([row(uuid(71), ["service_capacity"], signature), row(uuid(70), ["contract_terms"], uuid(72))]) });
  await fill(free);
  await until(() => !submitButton(free).disabled, "acceptance");
});

for (const [state, shown] of [["not_suitable", "不適合"], ["pending", "待處理"]])
  test("a case whose suitability is " + state + " cannot be accepted, but can still be returned or refused", async t => {
    // The assessment is named either way: it can be one that covers only part of what this case sells.
    const ui = await open(t, { routes: { ["GET " + appUrl + "/company-acceptance"]: () =>
      Response.json({ ...review, suitability_status: state }, { headers: { ETag: '"7"' } }) } });
    const cells = [...ui.document.querySelectorAll("dialog tbody tr")].find(row => row.querySelector("th").textContent === "適合度").querySelectorAll("td");
    assert.deepEqual([...cells].map(cell => cell.textContent), [shown, review.suitability_assessment_id]);
    assert.match(ui.text(), /待決原因適合度尚未通過/);
    ui.type("理由代碼", "CASE_CHECK");
    ui.pick("確認承接");
    await ui.waitFor("尚有必要審查未通過，無法承接；仍可退回補正或不承接");
    ui.pick("已確認合資格人員與容量");
    await delay(20);
    assertBlockedAcceptance(ui);
    ui.pick("不承接");
    await until(() => !submitButton(ui).disabled, "refusal stays possible");
    assert.equal(preview(ui), "公司無法承接本次申辦。您現有的其他服務不受影響。");
    assert.equal(ui.posts.length, 0);
  });

for (const [name, reply, message] of [
  ["a changed case", () => problem(412, "stale_version"), /申辦內容已改變（原版本 7）/],
  ["a lost response", () => { throw new TypeError("synthetic disconnect"); }, /決策結果未知，勿重送。原版本 7/],
]) test(name + " keeps the draft and blocks another decision", async t => {
  let assessment = review.suitability_assessment_id;
  const ui = await open(t, { routes: { [acceptance]: reply,
    ["GET " + appUrl + "/company-acceptance"]: () =>
      Response.json({ ...review, suitability_assessment_id: assessment }, { headers: { ETag: '"7"' } }) } });
  ui.pick("不承接");
  ui.type("理由代碼", "CASE_CHECK");
  await until(() => !submitButton(ui).disabled, "refusal");
  submitButton(ui).click();
  await until(() => message.test(ui.text()), String(message));
  assessment = uuid(92);
  ui.button(name === "a changed case" ? "重載版本" : "查詢原筆").click();
  await ui.waitFor(assessment);
  assert.match(ui.text(), message);
  assert.equal(ui.field("理由代碼").value, "CASE_CHECK");
  assert.ok(ui.field("不承接").checked && submitButton(ui).disabled);
  submitButton(ui).click();
  assert.equal(ui.posts.length, 1);
});

test("a new assessment at the same application version requires review and then allows confirmation", async t => {
  let assessment = review.suitability_assessment_id;
  const ui = await open(t, { routes: { [acceptance]: () => receipt("accept"),
    ["GET " + appUrl + "/company-acceptance"]: () =>
      Response.json({ ...review, suitability_assessment_id: assessment }, { headers: { ETag: '"7"' } }) } });
  ui.pick("確認承接");
  await ui.waitFor("服務負責人與容量");
  ui.pick("已確認合資格人員與容量");
  ui.type("理由代碼", "REVIEW");
  await until(() => !submitButton(ui).disabled, "ready");
  assessment = uuid(91);
  submitButton(ui).click();
  await ui.waitFor("申辦內容已改變");
  assert.ok(submitButton(ui).disabled);
  assert.equal(ui.posts.length, 0);
  ui.button("重載版本").click();
  await ui.waitFor(assessment);
  assert.equal(ui.field("理由代碼").value, "REVIEW");
  await until(() => !submitButton(ui).disabled, "reconfirm updated assessment");
  assert.equal(ui.posts.length, 0);
  submitButton(ui).click();
  await ui.waitFor("本次公司決策：確認承接");
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.posts[0].etag, '"7"');
  assert.equal(ui.posts[0].body.suitability_assessment_id, assessment);
});

const operator = { ...staff, roles: ["contract_operator", "cms_operator"] };
const transferred = post => ({ transfer_id: post.body.transfer_id, application_id: appId, application_version: 7,
  transferred_by: staff.actor_id, assignee_id: uuid(88) });

test("without the acceptor role the drawer has no decision controls but can transfer once", async t => {
  const ui = openCase(t, { identity: operator, routes: {
    [acceptance + "/transfers"]: (_, headers, post) => Response.json(transferred(post)),
  } });
  ui.button("處理公司承接決定").click();
  await ui.waitFor("待授權承接人處理");
  assert.equal(submitButton(ui), null);
  await ui.waitFor("轉授權角色接手");
  assert.match(ui.text(), /財會收款確認不能替代承接/);
  const action = ui.button("轉授權角色接手");
  action.click();
  action.click();
  await ui.waitFor("已轉派授權承接人");
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.posts[0].etag, '"7"');
  assert.match(ui.posts[0].key, /^transfer_company_acceptance:/);
  assert.deepEqual(Object.keys(ui.posts[0].body), ["transfer_id"]);
  assert.ok(ui.text().includes(ui.posts[0].body.transfer_id));
  assert.equal(ui.button("轉授權角色接手"), undefined);
  assert.equal(submitButton(ui), null);
});

for (const status of [403, 412, 503, "offline"]) {
  test("denied transfer recovers without a second write " + status, async t => {
    const routes = { [acceptance + "/transfers"]: () => {
      if (status === "offline") throw new TypeError("network");
      return problem(status, "transfer_error");
    } };
    const ui = openCase(t, { identity: operator, routes });
    ui.button("處理公司承接決定").click();
    await ui.waitFor("轉授權角色接手");
    ui.button("轉授權角色接手").click();
    if (status === 403 || status === 412) {
      await ui.waitFor(status === 403 ? "轉派遭拒" : "申辦內容已改變");
      assert.equal(ui.button("轉授權角色接手"), undefined);
      ui.button("重載版本").click();
      await ui.waitFor("轉授權角色接手");
    } else {
      await ui.waitFor("轉派結果未知");
      const receipt = transferred(ui.posts[0]);
      let attempt = 0;
      ui.routes["GET " + appUrl + "/company-acceptance?transfer_id=" + receipt.transfer_id] = () =>
        Response.json({ ...review, version: 8, transfer: ++attempt === 1 ? { ...receipt, transfer_id: uuid(99) } : receipt },
          { headers: { ETag: '"8"' } });
      ui.button("查詢原筆轉派").click();
      await ui.waitFor("尚無可核對的回執");
      assert.equal(ui.button("轉授權角色接手"), undefined);
      ui.button("查詢原筆轉派").click();
      await ui.waitFor("已轉派授權承接人");
    }
    assert.equal(ui.posts.length, 1);
    assert.equal(submitButton(ui), null);
  });
}

test("finance confirmation cannot replace company acceptance or transfer", async t => {
  const ui = openCase(t, { identity: { ...staff, roles: ["finance_operator"] } });
  ui.button("處理公司承接決定").click();
  await ui.waitFor("待授權承接人處理");
  assert.equal(ui.button("轉授權角色接手"), undefined);
  assert.equal(submitButton(ui), null);
  assert.deepEqual(ui.posts, []);
});

test("the case names its blocker, its owner and the contracts that stay, and the member sees no internal reason", async t => {
  const value = { waiting_on: "correction", company_acceptance: "changes_requested", as_of: at, relation: "parallel", plan_title: "合成方案",
    billing_interval: "month", service_period: null, other_contracts: [{ contract_id: contractId, state: "effective", service_codes: ["RESEARCH_ACCESS"], ends_at: at }],
    company_decision: { decision: "request_changes", decided_at: at, correction_items: ["customer_data", "service_capacity"], reason_code: "INTERNAL-1" } };
  const ui = openCase(t, { value });
  await until(() => ui.document.querySelector('[aria-label="案件摘要"]'), "summary");
  assert.match(ui.document.querySelector('[aria-label="案件摘要"]').textContent,
    /服務類型並行增購目前卡在待補正負責人客戶（網站）・資料核對人員複核；服務主管.*期限依核定時限（待核定）資料時點2026年12月21日/);
  assert.match(ui.document.querySelector('[aria-label="同客戶其他有效契約"]').textContent, new RegExp(contractId + "・RESEARCH_ACCESS.*都不改變上列契約"));
  assert.match(ui.text(), /理由代碼（不對客）：INTERNAL-1/);

  const member = openCase(t, { value: { ...value, company_decision: { ...value.company_decision, reason_code: null } },
    identity: { ...staff, key: "member", actor_type: "customer", roles: ["member"] } });
  await member.waitFor("本次申辦需要補正：客戶基本資料、服務人員安排。");
  assert.doesNotMatch(member.text(), /理由代碼/);
});

test("the case list opens on the company's work, keeps the view in the address and recovers from a failed read", async t => {
  const row = { application_id: appId, application_version: 7, state: "review_in_progress", customer_id: uuid(5), plan_title: "合成方案", relation: "upgrade",
    waiting_on: "company_acceptance", service_period: null, view: "company", created_at: at, updated_at: at };
  const counts = { company: 1, external: 0, customer: 2, review: 0, technical: 0, upcoming: 0, settled: 3 };
  const list = "/api/v1/subscriptions/applications?view=";
  let failures = 1;
  const routes = {
    "GET /api/v1/subscriptions/plans": () => Response.json({ items: [] }),
    ["GET " + list + "company"]: () => Response.json({ items: [row], counts, as_of: at, next_cursor: null }),
    ["GET " + list + "upcoming"]: () => failures-- > 0 ? problem(503, "unavailable") : Response.json({ items: [], counts, as_of: at, next_cursor: null }),
  };
  const ui = mount(t, "SubscriptionApplicationsScreen", "/applications", "/applications", routes, acceptor);
  await until(() => ui.document.querySelector(".case-matrix tbody tr"), "row");
  assert.match(ui.document.querySelector(".case-matrix tbody tr").textContent, /合成方案升級／增購，原契約保留待公司決定公司授權承接人開啟公司承接決定尚未約定/);
  assert.equal(ui.document.querySelector(".case-matrix tbody a").getAttribute("href"), "#/applications/" + appId);
  assert.equal(ui.document.querySelector('.case-views [aria-current="page"]').textContent, "待公司決定（1）");
  assert.match(ui.document.querySelector(".case-views").textContent, /待客戶（2）/);
  assert.equal([...ui.document.querySelectorAll(".case-views a")].find(link => link.textContent.startsWith("近期生效")).getAttribute("href"),
    "#/applications?view=upcoming");

  const later = mount(t, "SubscriptionApplicationsScreen", "/applications", "/applications", routes, acceptor, "view=upcoming");
  await later.waitFor("申辦清單載入失敗");
  assert.doesNotMatch(later.text(), /目前沒有申辦案件/);
  later.button("重新載入").click();
  await later.waitFor("此視圖目前沒有申辦案件");
});

// -------------------------------------------------------------------- S04.3
const end = "2099-01-20T01:02:03.123456Z";
const contract = {
  id: contractId, tenant_id: uuid(4), version: 2, created_at: at, updated_at: at, customer_id: uuid(5), application_id: appId,
  allowed_actions: ["create_contract_amendment", "terminate_contract"], package_version_id: uuid(6), state: "effective",
  customer_signed_at: at, company_accepted_at: at, effective_at: at, service_starts_at: at, service_ends_at: end, terminated_at: null,
  termination_requested_at: null, termination_effective_at: null, preceding_contract_id: null,
  service_selections: [{ service_code: "RESEARCH_ACCESS", offer_version: "offer-1", quantity: 1, billing_interval: "year",
    quoted_price: { currency: "TWD", amount: "36000.00" }, tax_mapping_version: "tax-2026" }],
  services: [{ contract_service_id: uuid(13), service_code: "RESEARCH_ACCESS", service_period_start: at, service_period_end: end,
    untaxed_service_amount: { amount: "36000.00", currency: "TWD" }, status: "active" }],
};
const entitlement = (id, contract_id, service_code, state = "active") => ({
  id, contract_id, service_code, state, version: 1, tenant_id: uuid(4), customer_id: uuid(5), created_at: at, updated_at: at,
  allowed_actions: [], valid_from: at, valid_until: end, last_decision_id: uuid(14), restriction_codes: [],
});
const contractUrl = "/api/v1/contracts/" + contractId;

function openContract(t, { identity = staff, value = {}, routes = {}, refund = null } = {}) {
  const row = { ...contract, ...value };
  return mount(t, "ContractScreen", "/contracts/" + contractId, "/contracts/:id", {
    ["GET " + contractUrl]: () => Response.json(row, { headers: { ETag: `"${row.version}"` } }),
    ["GET /api/v1/customers/" + uuid(5) + "/entitlements"]: () => Response.json({ next_cursor: null, as_of: at, items: [
      entitlement(uuid(31), contractId, "RESEARCH_ACCESS", row.state === "terminated" ? "revoked" : "active"),
      entitlement(uuid(32), uuid(40), "MODEL_SIGNAL")] }),
    ["GET " + progressUrl]: () => Response.json({ ...progress, ...active, contract_state: row.state,
      termination_effective_at: row.termination_effective_at, refund }),
    ...routes,
  }, identity);
}
const drawer = ui => ui.document.querySelector("dialog")?.textContent ?? "";

test("a renewal is blocked on overlap, gap or a new price without consent, and continues the current period exactly", async t => {
  const ui = openContract(t, { routes: { ["POST " + contractUrl + "/amendments"]: () => Response.json({ id: uuid(50) }, { status: 201 }) } });
  await until(() => drawer(ui).includes("MODEL_SIGNAL"), "parallel contract");
  assert.match(drawer(ui), new RegExp("變更後仍保留的其他契約權益MODEL_SIGNAL・契約 " + uuid(40)));
  ui.type("新期間起始", "2099-01-10T09:02");
  await until(() => /與目前期間重疊 10\.0 天，會重複收費/.test(drawer(ui)), "overlap");
  assert.ok(ui.button("確認變更").disabled);
  ui.type("新期間起始", "2099-01-30T09:02");
  await until(() => /與目前期間相隔 10\.0 天沒有服務/.test(drawer(ui)), "gap");
  assert.ok(ui.button("確認變更").disabled);

  ui.button("接續目前期間").click();
  await until(() => !ui.button("確認變更").disabled, "valid renewal");
  ui.type("固定費用", "40000.00");
  await until(() => /等待客戶同意：新價尚未生效，原有效服務繼續/.test(drawer(ui)), "consent");
  assert.ok(ui.button("確認變更").disabled);
  ui.button("取消新價，維持原條件").click();
  await until(() => ui.field("固定費用").value === "36000.00" && !ui.button("確認變更").disabled, "original terms");
  ui.type("固定費用", "40000.00");
  await until(() => ui.button("確認變更").disabled, "consent again");
  ui.type("客戶同意證據 ID", uuid(60));
  await until(() => !ui.button("確認變更").disabled, "consented renewal");
  ui.type("固定費用", "41000.00");
  await until(() => ui.button("確認變更").disabled && !ui.field("客戶同意證據 ID").value, "price change clears consent");
  ui.type("客戶同意證據 ID", uuid(61));
  await until(() => !ui.button("確認變更").disabled, "new price consent");
  ui.button("確認變更").click();
  await until(() => ui.posts.length === 1, "amendment");
  assert.equal(ui.posts[0].etag, '"2"');
  assert.deepEqual(ui.posts[0].body, {
    amendment_type: "renewal", new_package_version_id: uuid(6), effective_at: end, customer_consent_evidence_id: uuid(61),
    service_selections: [{ ...contract.service_selections[0], quoted_price: { currency: "TWD", amount: "41000.00" } }],
  });
});

test("S04.3 a renewal one microsecond early must use the exact period boundary", async t => {
  const boundary = "2099-01-20T01:02:00.000001Z";
  const ui = openContract(t, {
    value: { service_ends_at: boundary, services: [{ ...contract.services[0], service_period_end: boundary }] },
    routes: { ["POST " + contractUrl + "/amendments"]: () => problem(409, "service_period_overlap") },
  });
  await ui.waitFor("接續目前期間");
  ui.button("契約變更、續期與終止").click();
  ui.type("新期間起始", "2099-01-20T09:02");
  await until(() => !ui.button("確認變更").disabled || drawer(ui).includes("重疊"), "period comparison");
  assert.ok(ui.button("確認變更").disabled, "minute selection overlaps by one microsecond");
  assert.match(drawer(ui), /與目前期間重疊.*會重複收費/);
  assert.doesNotMatch(drawer(ui), /重疊 0\.0 天/);
  assert.deepEqual(ui.posts, []);
  ui.button("接續目前期間").click();
  await until(() => !ui.button("確認變更").disabled && !drawer(ui).includes("重疊"), "exact continuation");
  ui.button("確認變更").click();
  await until(() => ui.posts.length === 1, "one precise renewal");
  assert.equal(ui.posts[0].body.effective_at, boundary);
});

test("S04.3 an unreadable renewal boundary cannot be selected or submitted", async t => {
  const ui = openContract(t, { value: {
    services: [{ ...contract.services[0], service_period_end: "2099-01-20T01:02:00.0000001Z" }],
  } });
  await ui.waitFor("無法核對目前期間的截止時間");
  assert.ok(ui.button("接續目前期間").disabled);
  ui.type("新期間起始", "2099-01-20T09:02");
  const submit = ui.button("確認變更");
  assert.ok(submit.disabled);
  submit.form.requestSubmit();
  await delay(20);
  assert.deepEqual(ui.posts, []);
  assert.deepEqual(ui.confirms, []);
});

test("the server's date refusal is shown as not saved", async t => {
  const ui = openContract(t, { routes: { ["POST " + contractUrl + "/amendments"]: () => problem(409, "service_period_overlap") } });
  await until(() => ui.button("接續目前期間"), "renewal form");
  ui.button("接續目前期間").click();
  await until(() => !ui.button("確認變更").disabled, "valid renewal");
  ui.button("確認變更").click();
  await until(() => /新期間與目前期間重疊，會重複收費，未儲存/.test(drawer(ui)), "refusal");
});

test("a termination sends the operator's own dates and names what is not affected", async t => {
  const ui = openContract(t, { routes: { ["POST " + contractUrl + "/termination"]: () => Response.json(contract) } });
  await until(() => ui.document.querySelectorAll('input[type="radio"]').length === 3, "relations");
  ui.document.querySelectorAll('input[type="radio"]')[1].click();
  await until(() => ui.button("登記終止生效"), "termination form");
  assert.ok(ui.button("登記終止生效").disabled);
  ui.type("客戶請求收到時間", "2026-12-20T10:00");
  ui.type("契約核定終止生效時間", "2027-01-31T00:00");
  ui.type("原因代碼", "customer_request");
  await delay(20);
  assert.ok(ui.button("登記終止生效").disabled);
  ui.type("終止通知證據 ID", uuid(61));
  await until(() => !ui.button("登記終止生效").disabled, "complete form");
  ui.type("原因代碼", "new_reason");
  await until(() => ui.button("登記終止生效").disabled && !ui.field("終止通知證據 ID").value, "old notice cleared");
  ui.type("原因代碼", "customer_request");
  ui.type("終止通知證據 ID", uuid(61));
  await until(() => !ui.button("登記終止生效").disabled, "notice checked");
  ui.button("登記終止生效").click();
  await until(() => ui.posts.length === 1, "termination");
  assert.deepEqual(ui.posts[0].body, { requested_at: "2026-12-20T02:00:00.000Z", effective_at: "2027-01-30T16:00:00.000Z",
    reason_code: "customer_request", customer_request_evidence_id: uuid(61), refund_evaluation_required: true });
  assert.match(ui.confirms[0], /其他契約不受影響/);
});

test("S04.1 and S04.3 a cutoff before first service cannot promise continuing service", async t => {
  const overview = openCase(t, { value: { ...active, effective_at: null, contract_state: "accepted",
    service_period: null, termination_effective_at: at, waiting_on: "refund",
    entitlement: { state: "locked", active_ids: [] }, legendflow: { state: "stopped", receipt: null },
    refund: { state: "review_pending", id: null, confirmed_at: null } } });
  const detail = openContract(t, { value: { state: "accepted", effective_at: null, allowed_actions: [],
    service_starts_at: "2026-12-22T06:00:00Z", termination_effective_at: at,
    services: [{ ...contract.services[0], status: "locked", service_period_start: "2026-12-22T06:00:00Z" }] },
    routes: { ["GET /api/v1/customers/" + uuid(5) + "/entitlements"]: () => Response.json({
      next_cursor: null, as_of: at, items: [{ ...entitlement(uuid(31), contractId, "RESEARCH_ACCESS", "locked"),
        valid_from: "2026-12-22T06:00:00Z" }],
    }) } });
  await overview.waitFor("待財會評估");
  await detail.waitFor("終止後不啟用");
  for (const ui of [overview, detail]) {
    assert.doesNotMatch(ui.text(), /服務至|服務繼續|等待服務起始|到期自動重驗/);
    assert.match(ui.text(), /本契約不會啟用/);
    assert.deepEqual(ui.posts, []);
  }
});

test("registered, ended and not yet started contracts are told apart", async t => {
  const registered = openContract(t, { value: { termination_effective_at: end, allowed_actions: [] } });
  await registered.waitFor("已登記終止，服務至");
  assert.ok(registered.button("確認變更").disabled);

  const ended = openContract(t, { refund: { state: "reconciliation_required", id: uuid(30), confirmed_at: null },
    value: { state: "terminated", terminated_at: at, termination_effective_at: at, allowed_actions: [] } });
  await until(() => /權益截止.*終止已生效退款狀態退款待查，不影響終止日期/.test(drawer(ended)), "two timelines");
  assert.match(drawer(ended), new RegExp("原退款 " + uuid(30) + "（由財會處理，本頁不執行退款）.*本契約受影響的權益RESEARCH_ACCESS・已失效.*MODEL_SIGNAL"));

  const renewed = openContract(t, { value: { services: [...contract.services, { ...contract.services[0], contract_service_id: uuid(15),
    service_period_start: end, service_period_end: "2100-01-20T01:02:03.123456Z", status: "locked" }] } });
  await renewed.waitFor("續約尚未開始：RESEARCH_ACCESS");
});

async function prepareChange(ui, kind) {
  await until(() => drawer(ui).includes("MODEL_SIGNAL"), "loaded rights");
  if (!ui.document.querySelector("dialog").open) ui.button("契約變更、續期與終止").click();
  if (kind === "termination") {
    ui.pick("單約終止");
    await ui.waitFor("登記終止生效");
    ui.type("客戶請求收到時間", "2026-12-20T10:00");
    ui.type("契約核定終止生效時間", "2026-12-21T14:00");
    ui.type("原因代碼", "customer_request");
    ui.type("終止通知證據 ID", uuid(61));
  } else {
    ui.button("接續目前期間").click();
  }
  const label = kind === "termination" ? "登記終止生效" : "確認變更";
  await until(() => !ui.button(label).disabled, "valid change");
  return ui.button(label);
}

test("S04.3 termination refreshes the refund separately and can recheck the original payment", async t => {
  let ended = false, reads = 0;
  const row = () => Response.json(ended ? { ...contract, version: 3, state: "terminated", terminated_at: at,
    termination_requested_at: "2026-12-20T02:00:00Z", termination_effective_at: at, allowed_actions: [] } : contract,
    { headers: { ETag: ended ? '"3"' : '"2"' } });
  const ui = openContract(t, { routes: {
    ["GET " + contractUrl]: row,
    ["POST " + contractUrl + "/termination"]: () => { ended = true; return row(); },
    ["GET " + progressUrl]: () => {
      reads++;
      return Response.json({ ...progress, ...active, contract_state: ended ? "terminated" : "effective",
        termination_effective_at: ended ? at : null,
        refund: ended ? { state: reads === 2 ? "review_pending" : "confirmed", id: uuid(30), confirmed_at: reads === 2 ? null : at } : null });
    },
  } });
  (await prepareChange(ui, "termination")).click();
  await ui.waitFor("終止已生效");
  await until(() => drawer(ui).includes("退款待查"), "pending refund, reads=" + reads);
  assert.equal(reads, 2);
  assert.ok(ui.document.querySelector("dialog").open);
  ui.button("重新查詢退款").click();
  await until(() => drawer(ui).includes("已確認退回"), "confirmed refund");
  assert.equal(reads, 3);
  assert.equal(ui.posts.length, 1);
});

for (const kind of ["amendments", "termination"]) {
  test("S04.3 lost " + kind + " response keeps the original operation locked", async t => {
    const ui = openContract(t, { routes: { ["POST " + contractUrl + "/" + kind]: () => { throw Error("lost"); } } });
    const submit = await prepareChange(ui, kind);
    submit.click();
    await ui.waitFor("結果尚未確認");
    submit.click();
    await delay(60);
    assert.equal(ui.posts.length, 1);
    assert.ok(submit.disabled);
    assert.ok(drawer(ui).includes(ui.posts[0].key));
  });
}

// M02 canonical_hash of the exact requests from prepareChange, including contract_id.
for (const [kind, operation, digest] of [
  ["amendments", "create_contract_amendment", "61beaa15e2cd926bbca83cf00a341a140895d3a83c08972c5d92bad2ae19db21"],
  ["termination", "terminate_contract", "74951bf5e065e260e036b300fbe12ec7a1a5b7f3ee544d8900a67402a8897974"],
]) test("S04.3 looks up only the original " + kind + " receipt after a lost response", async t => {
  const queries = [];
  let receipt;
  const ui = openContract(t, { routes: {
    ["GET " + contractUrl]: (writes, headers) => {
      if (!writes) return Response.json(contract, { headers: { ETag: '"2"' } });
      queries.push([headers.get("X-Contract-Change-Operation"), headers.get("X-Contract-Change-Key")]);
      const ended = kind === "termination" ? { state: "terminated", terminated_at: at, termination_effective_at: at, allowed_actions: [] } : {};
      return Response.json({ ...contract, ...ended, version: 4, change_receipt: receipt }, { headers: { ETag: '"4"' } });
    },
    ["POST " + contractUrl + "/" + kind]: () => { throw new TypeError("lost"); },
  } });
  (await prepareChange(ui, kind)).click();
  await ui.waitFor("結果尚未確認");
  const key = ui.posts[0].key;
  const original = { key, operation, actor_id: staff.actor_id, contract_version: 3, request_sha256: digest };
  const check = async () => {
    const count = queries.length;
    ui.button("查詢原筆").click();
    await until(() => queries.length > count && drawer(ui).includes("版本 4"), "refreshed contract");
    assert.deepEqual(queries.at(-1), [operation, key]);
  };
  for (const mismatch of [undefined, { key: key + "-other" }, { actor_id: uuid(99) }, { contract_version: 4 },
    { operation: kind === "termination" ? "create_contract_amendment" : "terminate_contract" }, { request_sha256: "a".repeat(64) }]) {
    receipt = mismatch && { ...original, ...mismatch };
    await check();
    assert.ok(drawer(ui).includes(key));
    assert.ok(ui.button("接續目前期間").disabled);
  }
  receipt = original;
  await check();
  await ui.waitFor("已核對原操作回執");
  assert.equal(ui.document.activeElement.getAttribute("role"), "status");
  assert.doesNotMatch(drawer(ui), /結果尚未確認/);
  assert.ok(!JSON.stringify(ui.window.sessionStorage).includes(key));
  assert.equal(ui.button("確認變更").disabled, true);
  if (kind === "amendments") assert.ok(!ui.button("接續目前期間").disabled);
  else assert.match(drawer(ui), /終止已生效/);
  assert.equal(ui.posts.length, 1);
});

test("S04.3 unavailable rights are not empty and both contracts recover on retry", async t => {
  let available = false;
  let finishContract;
  const ui = openContract(t, { routes: {
    ["GET " + contractUrl]: () => new Promise(resolve => { finishContract = resolve; }),
    ["GET /api/v1/customers/" + uuid(5) + "/entitlements"]: () => available
      ? Response.json({ items: [entitlement(uuid(31), contractId, "RESEARCH_ACCESS"), entitlement(uuid(32), uuid(40), "MODEL_SIGNAL")],
          next_cursor: null, as_of: at })
      : problem(503, "rights_unavailable"),
  } });
  await until(() => finishContract, "pending contract");
  const opener = ui.button("契約變更、續期與終止");
  const dialog = ui.document.querySelector("dialog");
  assert.ok(opener.disabled);
  opener.click();
  assert.ok(!dialog.open);
  finishContract(Response.json(contract, { headers: { ETag: '"2"' } }));
  await until(() => !opener.disabled, "contract loaded");
  assert.ok(!dialog.open);
  opener.focus();
  assert.equal(ui.document.activeElement, opener);
  opener.click();
  assert.ok(dialog.open);
  await ui.waitFor("rights_unavailable");
  assert.doesNotMatch(drawer(ui), /沒有權益紀錄|沒有其他有效契約權益/);
  assert.match(drawer(ui), /目前無法確認.*rights_unavailable/);
  available = true;
  ui.button("重新查詢權益").click();
  await until(() => /RESEARCH_ACCESS.*MODEL_SIGNAL/.test(drawer(ui)), "both rights");
  assert.deepEqual(ui.posts, []);
});

test("S04.3 reload drops stale refund data while loading, on 503 and on missing or mismatched data", async t => {
  let finish, reads = 0;
  const ui = openContract(t, { value: { state: "terminated", terminated_at: at, allowed_actions: [] }, routes: {
    ["GET " + progressUrl]: () => {
      reads++;
      const row = { ...progress, ...active, contract_state: "terminated", termination_effective_at: at };
      if (reads === 1) return Response.json({ ...row, refund: { state: "review_pending", id: null, confirmed_at: null } });
      if (reads === 2) return new Promise(resolve => { finish = resolve; });
      if (reads === 3) return Response.json({ ...row, contract_id: uuid(35) });
      if (reads === 4) return Response.json({ ...row, refund: undefined });
      return Response.json(row);
    },
  } });
  await ui.waitFor("退款待查");
  ui.button("契約變更、續期與終止").click();
  ui.button("重新載入契約").click();
  await until(() => !!finish && drawer(ui).includes("目前無法確認"), "loading refund");
  assert.doesNotMatch(drawer(ui), /退款待查|無退款案件/);
  finish(problem(503, "unavailable"));
  for (const n of [2, 3, 4]) {
    await until(() => reads === n && !ui.button("重新查詢退款").disabled, "unavailable " + n);
    assert.match(drawer(ui), /退款狀態目前無法確認/);
    assert.doesNotMatch(drawer(ui), /退款待查|無退款案件/);
    ui.button("重新查詢退款").click();
  }
  await ui.waitFor("無退款案件");
  assert.deepEqual(ui.posts, []);
});

test("S04.3 original key survives another contract version and is hidden from another operator", async t => {
  let version = 2;
  const ui = openContract(t, { routes: {
    ["GET " + contractUrl]: () => Response.json({ ...contract, version }, { headers: { ETag: '"' + version + '"' } }),
    ["POST " + contractUrl + "/termination"]: () => problem(503, "uncertain"),
  } });
  (await prepareChange(ui, "termination")).click();
  await ui.waitFor("結果尚未確認");
  const key = ui.posts[0].key;
  assert.match(drawer(ui), new RegExp(uuid(503)));
  const storage = JSON.stringify(ui.window.sessionStorage);
  assert.ok(storage.includes(key));
  for (const field of ["customer_request", uuid(61), "2026-12-20", staff.authorization]) assert.ok(!storage.includes(field));
  version++;
  ui.button("查詢原筆").click();
  await ui.waitFor("版本 3");
  assert.ok(drawer(ui).includes(key));
  assert.ok(ui.button("接續目前期間").disabled);
  ui.button("關閉").click();
  ui.button("契約變更、續期與終止").click();
  assert.ok(drawer(ui).includes(key));
  ui.renderAs({ ...staff, key: "second", actor_id: uuid(100) });
  await ui.waitFor("無法核對原操作");
  assert.ok(!ui.text().includes(key));
  assert.ok(ui.button("接續目前期間").disabled);
  ui.renderAs(staff);
  await ui.waitFor(key);
  assert.ok(ui.button("接續目前期間").disabled);
  assert.equal(ui.posts.length, 1);
});

test("S04.3 a refusal allows correction, an acknowledged renewal unlocks only after a new read", async t => {
  let version = 2;
  const ui = openContract(t, { routes: {
    ["GET " + contractUrl]: () => Response.json({ ...contract, version }, { headers: { ETag: '"' + version + '"' } }),
    ["POST " + contractUrl + "/amendments"]: n => n === 1 ? problem(409, "service_period_gap")
      : Response.json({ id: uuid(66), tenant_id: contract.tenant_id, customer_id: contract.customer_id, package_version_id: contract.package_version_id,
          contract_id: contract.id }, { status: 201, headers: { ETag: '"3"' } }),
  } });
  const send = await prepareChange(ui, "amendments");
  send.click();
  await ui.waitFor("有空窗，未儲存");
  assert.ok(!send.disabled);
  send.click();
  await ui.waitFor("已收到操作回執");
  assert.ok(ui.button("接續目前期間").disabled);
  version++;
  ui.button("重新載入契約").click();
  await ui.waitFor("版本 3");
  assert.ok(!ui.button("接續目前期間").disabled);
  assert.equal(ui.posts.length, 2);
});

for (const reply of [() => problem(409, "idempotency_conflict"), () => Response.json({}, { status: 202 }),
  () => Response.json({ id: uuid(66), contract_id: uuid(77) }, { status: 201, headers: { ETag: '"3"' } })]) {
  test("S04.3 ambiguous renewal acknowledgement remains locked " + reply().status, async t => {
    const ui = openContract(t, { routes: { ["POST " + contractUrl + "/amendments"]: reply } });
    (await prepareChange(ui, "amendments")).click();
    await ui.waitFor("結果尚未確認");
    assert.ok(ui.button("確認變更").disabled);
    assert.equal(ui.posts.length, 1);
    assert.ok(drawer(ui).includes(ui.posts[0].key));
  });
}

test("S04.3 the rights list only reports empty after an authorized empty response", async t => {
  let finish, reads = 0;
  const ui = openContract(t, { routes: {
    ["GET /api/v1/customers/" + uuid(5) + "/entitlements"]: () => ++reads === 1
      ? new Promise(resolve => { finish = resolve; }) : Response.json({ items: [], next_cursor: null, as_of: at }),
  } });
  await until(() => finish && drawer(ui).includes("權益載入中"), "loading");
  assert.doesNotMatch(drawer(ui), /沒有權益紀錄|沒有其他有效契約權益/);
  finish(problem(403, "forbidden"));
  await ui.waitFor("無權限查看此客戶的權益");
  assert.doesNotMatch(drawer(ui), /沒有權益紀錄|沒有其他有效契約權益/);
  ui.button("重新查詢權益").click();
  await until(() => /沒有權益紀錄.*沒有其他有效契約權益/.test(drawer(ui)), "confirmed empty");
  assert.equal(reads, 2);
});

test("S04.3 a missing second rights page cannot erase the parallel contract", async t => {
  let available = false;
  const url = "GET /api/v1/customers/" + uuid(5) + "/entitlements";
  const ui = openContract(t, { routes: {
    [url]: () => Response.json({ items: [entitlement(uuid(31), contractId, "RESEARCH_ACCESS")], next_cursor: uuid(31), as_of: at }),
    [url + "?cursor=" + uuid(31) + "&as_of=" + encodeURIComponent(at)]: () => available
      ? Response.json({ items: [entitlement(uuid(32), uuid(40), "MODEL_SIGNAL")], next_cursor: null, as_of: at })
      : problem(503, "second_page_unavailable"),
  } });
  await ui.waitFor("second_page_unavailable");
  assert.doesNotMatch(drawer(ui), /沒有其他有效契約權益/);
  available = true;
  ui.button("重新查詢權益").click();
  await until(() => /RESEARCH_ACCESS.*MODEL_SIGNAL/.test(drawer(ui)), "complete list");
  assert.deepEqual(ui.posts, []);
});

test("S04.3 incomplete rights metadata or a different snapshot cannot establish absence", async t => {
  const url = "GET /api/v1/customers/" + uuid(5) + "/entitlements";
  let reads = 0;
  const ui = openContract(t, { routes: {
    [url]: () => {
      if (++reads === 1) return Response.json({ items: [], as_of: at });
      if (reads === 2) return Response.json({ items: [], next_cursor: null });
      return Response.json({ items: [entitlement(uuid(31), contractId, "RESEARCH_ACCESS")], next_cursor: uuid(31), as_of: at });
    },
    [url + "?cursor=" + uuid(31) + "&as_of=" + encodeURIComponent(at)]: () => Response.json({
      items: reads === 3 ? [] : [entitlement(uuid(32), uuid(40), "MODEL_SIGNAL")],
      next_cursor: null, as_of: reads === 3 ? "2026-12-21T06:00:00.000001Z" : "2026-12-21T06:00:00.000000Z",
    }),
  } });
  for (const attempt of [1, 2, 3]) {
    await until(() => reads === attempt && /重新查詢權益|沒有其他有效契約權益/.test(drawer(ui)), "rights page " + attempt);
    assert.doesNotMatch(drawer(ui), /沒有權益紀錄|沒有其他有效契約權益/);
    ui.button("重新查詢權益").click();
  }
  await until(() => /RESEARCH_ACCESS.*MODEL_SIGNAL/.test(drawer(ui)), "complete snapshot");
  assert.deepEqual(ui.posts, []);
});

test("S04.3 stale or incomplete entitlement rows after termination require a fresh read", async t => {
  let reads = 0;
  const ui = openContract(t, { value: { state: "terminated", terminated_at: at, termination_effective_at: at, allowed_actions: [] },
    routes: {
      ["GET /api/v1/customers/" + uuid(5) + "/entitlements"]: () => {
        const own = entitlement(uuid(31), contractId, "RESEARCH_ACCESS", ++reads === 1 ? "active" : "revoked");
        const other = entitlement(uuid(32), uuid(40), "MODEL_SIGNAL");
        if (reads === 2) delete other.state;
        if (reads === 3) delete other.contract_id;
        if (reads === 4) other.id = own.id;
        return Response.json({ items: [own, other], next_cursor: null, as_of: at });
      },
    } });
  for (const attempt of [1, 2, 3, 4]) {
    await until(() => reads === attempt && /重新查詢權益|本契約受影響的權益/.test(drawer(ui)), "rights " + attempt);
    assert.doesNotMatch(drawer(ui), /RESEARCH_ACCESS・使用中|沒有其他有效契約權益|契約 undefined/);
    assert.match(drawer(ui), /目前無法確認本契約與其他契約的權益/);
    ui.button("重新查詢權益").click();
  }
  await until(() => /RESEARCH_ACCESS・已失效.*MODEL_SIGNAL/.test(drawer(ui)), "verified current rights");
  assert.equal(reads, 5);
  assert.deepEqual(ui.posts, []);
});

test("S04.3 renewal at the termination boundary cannot be presented as an upcoming service", async t => {
  const next = { ...contract.services[0], contract_service_id: uuid(15), service_period_start: end,
    service_period_end: "2100-01-20T01:02:03.123456Z", status: "eligible" };
  const ui = openContract(t, { value: { termination_effective_at: end, allowed_actions: [], services: [...contract.services, next] },
    routes: {
      ["GET /api/v1/customers/" + uuid(5) + "/entitlements"]: () => Response.json({ as_of: at, next_cursor: null, items: [
        entitlement(uuid(31), contractId, "RESEARCH_ACCESS"),
        { ...entitlement(uuid(32), contractId, "RESEARCH_ACCESS", "eligible"), valid_from: end, valid_until: next.service_period_end },
        entitlement(uuid(33), uuid(40), "MODEL_SIGNAL"),
      ] }),
    } });
  await until(() => drawer(ui).includes("MODEL_SIGNAL"), "scheduled rights");
  assert.doesNotMatch(drawer(ui), /續約尚未開始|等待起始/);
  assert.match(drawer(ui), /RESEARCH_ACCESS・使用中.*RESEARCH_ACCESS・終止後不啟用.*MODEL_SIGNAL/);
  assert.deepEqual(ui.posts, []);
});

test("S04.3 access withdrawn on preflight prevents both contract writes", async t => {
  for (const kind of ["termination", "amendments"]) {
    let reads = 0;
    const ui = openContract(t, { routes: {
      ["GET " + contractUrl]: () => Response.json(++reads === 1 ? contract : { ...contract, allowed_actions: [] },
        { headers: { ETag: '"2"' } }),
    } });
    (await prepareChange(ui, kind)).click();
    await ui.waitFor("無法核對本契約或操作權限，未送出");
    assert.deepEqual(ui.confirms, []);
    assert.deepEqual(ui.posts, []);
  }
});

test("S04.3 incomplete termination receipt triggers a read without releasing the key", async t => {
  let ended = false;
  const row = () => Response.json(ended ? { ...contract, version: 3, state: "terminated", terminated_at: at, allowed_actions: [] } : contract,
    { headers: { ETag: ended ? '"3"' : '"2"' } });
  const ui = openContract(t, { routes: {
    ["GET " + contractUrl]: row,
    ["POST " + contractUrl + "/termination"]: () => { ended = true; return row(); },
    ["GET " + progressUrl]: () => Response.json({ ...progress, ...active, contract_state: ended ? "terminated" : "effective",
      termination_effective_at: ended ? at : null, refund: ended
      ? { state: "review_pending", id: null, confirmed_at: null } : null }),
  } });
  (await prepareChange(ui, "termination")).click();
  await ui.waitFor("結果尚未確認");
  await ui.waitFor("退款待查");
  assert.match(drawer(ui), /終止已生效/);
  assert.ok(drawer(ui).includes(ui.posts[0].key));
  assert.equal(ui.posts.length, 1);
});

test("S04.3 notice time preserves seconds from Taipei across midnight", async t => {
  const ui = openContract(t, { routes: { ["POST " + contractUrl + "/termination"]: () => problem(422, "termination_notice_mismatch") } });
  const send = await prepareChange(ui, "termination");
  ui.type("客戶請求收到時間", "2026-12-20T00:00:17");
  ui.type("契約核定終止生效時間", "2026-12-21T14:00:59");
  await until(() => !ui.field("終止通知證據 ID").value, "old notice cleared");
  ui.type("終止通知證據 ID", uuid(62));
  await until(() => !send.disabled, "notice ready");
  assert.ok(ui.field("客戶請求收到時間").checkValidity(), "the received second must be selectable");
  send.click();
  await until(() => ui.posts.length === 1, "notice with seconds");
  assert.equal(ui.posts[0].body.requested_at, "2026-12-19T16:00:17.000Z");
  assert.equal(ui.posts[0].body.effective_at, "2026-12-21T06:00:59.000Z");
  await until(() => !send.disabled, "correction after rejection");
});

test("S04.3 a notice without refund evaluation clears the prior evidence and submits false", async t => {
  const ui = openContract(t, { routes: { ["POST " + contractUrl + "/termination"]: () => problem(422, "termination_notice_mismatch") } });
  const send = await prepareChange(ui, "termination");
  const evaluation = ui.document.querySelector('form input[name="refund_evaluation_required"]');
  assert.ok(evaluation?.checked, "the operator must be able to match the notice's refund instruction");
  evaluation.click();
  await until(() => send.disabled && !ui.field("終止通知證據 ID").value, "changed terms clear evidence");
  ui.type("終止通知證據 ID", uuid(62));
  await until(() => !send.disabled, "updated original notice");
  send.click();
  await ui.waitFor("termination_notice_mismatch");
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.posts[0].body.refund_evaluation_required, false);
  assert.equal(ui.posts[0].body.customer_request_evidence_id, uuid(62));
  assert.match(ui.confirms[0], /不新增退款評估/);
  assert.doesNotMatch(ui.confirms[0], /啟動退費評估/);
  assert.ok(!send.disabled);
});

test("S04.3 notice time accepts an exact offset timestamp and its equivalent UTC receipt", async t => {
  const ui = openContract(t, { routes: {
    ["POST " + contractUrl + "/termination"]: () => Response.json({ ...contract, version: 3,
      termination_requested_at: "2026-12-19T16:00:17.123456Z", termination_effective_at: "2026-12-21T06:00:00.000001Z" },
      { headers: { ETag: '"3"' } }),
  } });
  const send = await prepareChange(ui, "termination");
  ui.pick("貼上原通知時間");
  await until(() => send.disabled && !ui.field("終止通知證據 ID").value, "new notice needed");
  ui.type("客戶請求收到時間", "2026-12-20T00:00:17.123456+08:00");
  ui.type("契約核定終止生效時間", "2026-12-21T06:00:00.0000001Z");
  ui.type("終止通知證據 ID", uuid(62));
  await ui.waitFor("小數秒最多六位");
  assert.ok(send.disabled);
  ui.type("契約核定終止生效時間", "2026-12-21T06:00:00.000001Z");
  await until(() => !ui.field("終止通知證據 ID").value, "timestamp change clears notice");
  ui.type("終止通知證據 ID", uuid(63));
  await until(() => !send.disabled, "exact notice");
  send.click();
  await ui.waitFor("已收到操作回執");
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.posts[0].body.requested_at, "2026-12-19T16:00:17.123456Z");
  assert.equal(ui.posts[0].body.effective_at, "2026-12-21T06:00:00.000001Z");
});

test("S04.3 notice time one microsecond off cannot release an unresolved operation", async t => {
  const ui = openContract(t, { routes: {
    ["POST " + contractUrl + "/termination"]: () => Response.json({ ...contract, version: 3,
      termination_requested_at: "2026-12-20T02:00:00.000001Z", termination_effective_at: at }, { headers: { ETag: '"3"' } }),
  } });
  (await prepareChange(ui, "termination")).click();
  await until(() => /結果尚未確認|已收到操作回執/.test(drawer(ui)), "receipt outcome");
  assert.match(drawer(ui), /結果尚未確認/);
  assert.ok(drawer(ui).includes(ui.posts[0].key));
  assert.equal(ui.posts.length, 1);
});

test("S04.3 a stale progress response cannot clear the refund after termination", async t => {
  let reads = 0;
  const ui = openContract(t, { value: { state: "terminated", terminated_at: at, termination_effective_at: at, allowed_actions: [] },
    routes: { ["GET " + progressUrl]: () => {
      const current = { ...progress, ...active, contract_state: "terminated", termination_effective_at: at };
      switch (++reads) {
        case 1: return Response.json({ ...progress, ...active, refund: null });
        case 2: return Response.json({ ...current, termination_effective_at: "2026-12-21T06:00:00.000001Z" });
        case 3: return Response.json({ ...current, refund: { state: "confirmed", id: uuid(30), confirmed_at: null } });
        default: return Response.json({ ...current, refund: { state: "review_pending", id: null, confirmed_at: null } });
      }
    } },
  });
  for (const n of [1, 2, 3]) {
    await until(() => reads === n && ui.button("重新查詢退款")?.disabled === false, "refund lookup " + n);
    assert.match(drawer(ui), /退款狀態目前無法確認/);
    assert.doesNotMatch(drawer(ui), /無退款案件|已確認退回/);
    ui.button("重新查詢退款").click();
  }
  await ui.waitFor("退款待查");
  assert.deepEqual(ui.posts, []);
});

for (const [name, identity, linked] of [
  ["contract operator", staff, false],
  ["member", member, false],
  ["service agent", { ...staff, roles: [...staff.roles, "service_agent"] }, true],
  ["finance operator", { ...staff, roles: [...staff.roles, "finance_operator"] }, true],
]) {
  test("original refund navigation for " + name, async t => {
    const refund = { state: "reconciliation_required", id: uuid(30), confirmed_at: null };
    const screens = [openCase(t, { identity, value: { ...active, contract_state: "terminated", termination_effective_at: at,
      refund, entitlement: { state: "revoked", active_ids: [] }, legendflow: { state: "stopped", receipt: null } } })];
    if (identity !== member) screens.push(openContract(t, { identity, refund,
      value: { state: "terminated", terminated_at: at, termination_effective_at: at, allowed_actions: [] } }));
    for (const ui of screens) {
      const timeline = () => ui.document.querySelector('[aria-label="終止與退款時間線"]');
      await until(() => timeline()?.textContent.includes(uuid(30)), "original refund reference");
      assert.match(timeline().textContent, /終止已生效.*待查/);
      assert.equal(timeline().querySelector("a")?.getAttribute("href"), linked ? "#/finance/refunds/" + uuid(30) : undefined);
      assert.deepEqual(ui.posts, []);
    }
  });
}

for (const [name, incomplete] of [
  ["missing field", undefined],
  ["confirmation without a time", { state: "confirmed", id: uuid(30), confirmed_at: null }],
  ["invalid reference", { state: "submitted", id: "unknown", confirmed_at: null }],
  ["conflicting evidence", { state: "failed", id: uuid(30), confirmed_at: at }],
]) {
  test("S04.1 and S04.3 recover the original refund after " + name, async t => {
    let refund = incomplete;
    const routes = { ["GET " + progressUrl]: () => Response.json({
      ...progress, ...active, contract_state: "terminated", termination_effective_at: at, refund,
      entitlement: { state: "revoked", active_ids: [] }, legendflow: { state: "stopped", receipt: null },
    }) };
    const identity = { ...staff, roles: [...staff.roles, "finance_checker"] };
    const overview = openCase(t, { routes, identity });
    const detail = openContract(t, { identity, value: { state: "terminated", terminated_at: at, allowed_actions: [] }, routes });
    for (const ui of [overview, detail]) {
      await until(() => ui.document.querySelector('[aria-label="終止與退款時間線"]')
        && (ui !== detail || ui.button("重新查詢退款")?.disabled === false), "termination timeline");
      const timeline = ui.document.querySelector('[aria-label="終止與退款時間線"]');
      assert.match(timeline.textContent, /終止已生效.*退款狀態目前無法確認/);
      assert.equal(timeline.querySelector("a"), null);
    }
    refund = { state: "confirmed", id: uuid(30), confirmed_at: "2026-12-22T06:00:00Z" };
    overview.button("重新查詢").click();
    detail.button("重新查詢退款").click();
    for (const ui of [overview, detail]) {
      await ui.waitFor("已確認退回");
      const timeline = ui.document.querySelector('[aria-label="終止與退款時間線"]');
      assert.match(timeline.textContent, /12月21日.*終止已生效.*已確認退回.*12月22日/);
      assert.equal(timeline.querySelector("a").getAttribute("href"), "#/finance/refunds/" + uuid(30));
      assert.deepEqual(ui.posts, []);
    }
  });
}

test("S04.3 refund rejection and failure stay separate from pending and confirmed cash", async t => {
  for (const [state, label] of [["rejected", "不予退款"], ["failed", "退款失敗"]]) {
    const ui = openContract(t, {
      value: { state: "terminated", terminated_at: at, termination_effective_at: at, allowed_actions: [] },
      routes: { ["GET " + progressUrl]: () => Response.json({ ...progress, ...active, contract_state: "terminated",
        termination_effective_at: at, refund: { state, id: uuid(30), confirmed_at: null } }) },
    });
    await ui.waitFor("原退款");
    assert.ok(drawer(ui).includes(label), drawer(ui));
    assert.match(drawer(ui), /終止已生效/);
    assert.doesNotMatch(drawer(ui), /退款待查|已確認退回/);
    assert.deepEqual(ui.posts, []);
  }
});

// UC-11 F-E04 records the customer's instruction without amending or ending the contract.
const instructionsUrl = contractUrl + "/renewal-instructions";
const instructionAction = "record_renewal_instruction";
const instructionContract = {
  ...contract, allowed_actions: [...contract.allowed_actions, instructionAction],
  services: [{ ...contract.services[0], auto_renew: true, renewal_instruction: "authorized", can_authorize_renewal: false }],
};
async function instructionForm(ui) {
  await until(() => drawer(ui).includes("自動續訂意願"), "contract");
  assert.match(drawer(ui), /自動續訂意願/);
  ui.pick("自動續訂意願");
  await ui.waitFor("登錄續訂意願");
}
async function fillInstruction(ui, choice = "明示不續約") {
  ui.pick(choice);
  ui.type("本人原件時間", "2026-12-21T14:00:09.010012+08:00");
  ui.type("本人原件證據 ID", uuid(91));
  ui.pick("已核對本人原件");
  await until(() => !ui.button("登錄續訂意願").disabled, "explicit instruction");
}
const instructionReply = row => Response.json(row, { headers: { ETag: '"' + row.version + '"' } });

test("UC-11 F-E04 decline covers the latest paid group only and does not terminate or charge", async t => {
  const service = instructionContract.services[0];
  const next = { ...service, service_period_start: end, service_period_end: "2100-01-20T01:02:03.123456Z" };
  const row = { ...instructionContract, service_ends_at: next.service_period_end,
    service_selections: [...contract.service_selections, { ...contract.service_selections[0], service_code: "MODEL_SIGNAL" }],
    services: [{ ...next, contract_service_id: uuid(16), service_code: "MODEL_SIGNAL" }, service,
      { ...next, contract_service_id: uuid(15) }, { ...service, contract_service_id: uuid(14), service_code: "MODEL_SIGNAL" }] };
  const updated = { ...row, version: 3, services: row.services.map(item => item.service_period_start === end
    ? { ...item, auto_renew: false, renewal_instruction: "declined" } : item) };
  const ui = openContract(t, { routes: {
    ["GET " + contractUrl]: n => instructionReply(n ? updated : row),
    ["POST " + instructionsUrl]: () => instructionReply(updated),
  } });
  await instructionForm(ui);
  assert.ok(ui.button("登錄續訂意願").disabled);
  assert.ok(ui.field("授權自動續訂").disabled);
  await fillInstruction(ui);
  ui.button("登錄續訂意願").click();
  ui.button("登錄續訂意願").click();
  await ui.waitFor("已登記不續約");
  assert.equal(ui.posts.length, 1);
  const [post] = ui.posts;
  assert.deepEqual(post.body, { decision: "declined", contract_service_ids: [uuid(15), uuid(16)],
    requested_at: "2026-12-21T06:00:09.010012Z", customer_request_evidence_id: uuid(91) });
  assert.equal(post.url, instructionsUrl);
  assert.equal(post.etag, '"2"');
  assert.match(post.key, /^record_renewal_instruction:/);
  assert.match(ui.confirms[0], /不續約.*取消自動續訂/);
  assert.match(ui.confirms[0], /已付.*權益/);
  assert.match(drawer(ui), /版本 3/);
  await ui.waitFor("RESEARCH_ACCESS・使用中");
});

const beforePayment = {
  ...instructionContract, state: "accepted", effective_at: null,
  services: [{ ...instructionContract.services[0], status: "locked", auto_renew: false,
    can_authorize_renewal: true, renewal_instruction: null }],
};

test("UC-11 F-E04 authorization requires an explicit decision and fresh original evidence", async t => {
  const authorized = { ...beforePayment, version: 3, services: [{ ...beforePayment.services[0], auto_renew: true,
    can_authorize_renewal: false, renewal_instruction: "authorized" }] };
  const ui = openContract(t, { routes: {
    ["GET " + contractUrl]: n => instructionReply(n ? authorized : beforePayment),
    ["POST " + instructionsUrl]: () => instructionReply(authorized),
  } });
  await instructionForm(ui);
  assert.ok(!ui.field("授權自動續訂").checked && !ui.field("明示不續約").checked);
  assert.ok(!ui.field("已核對本人原件").checked);
  ui.type("本人原件時間", "2026-12-21T14:00:09");
  await ui.waitFor("小數秒最多六位");
  ui.type("本人原件證據 ID", "not-an-id");
  await ui.waitFor("請核對原件證據");
  await fillInstruction(ui);
  ui.pick("授權自動續訂");
  await until(() => ui.button("登錄續訂意願").disabled && !ui.field("已核對本人原件").checked, "invalidated evidence");
  assert.equal(ui.field("本人原件證據 ID").value, "");
  ui.type("本人原件證據 ID", uuid(89));
  ui.pick("已核對本人原件");
  await until(() => !ui.button("登錄續訂意願").disabled, "checked");
  ui.type("本人原件時間", at);
  await until(() => ui.field("本人原件證據 ID").value === "", "changed notice");
  ui.type("本人原件證據 ID", uuid(93));
  ui.pick("已核對本人原件");
  await until(() => !ui.button("登錄續訂意願").disabled, "authorized");
  ui.button("登錄續訂意願").click();
  await ui.waitFor("已授權自動續訂");
  assert.deepEqual(ui.posts.map(post => post.body), [{ decision: "authorized", requested_at: at,
    contract_service_ids: [uuid(13)], customer_request_evidence_id: uuid(93) }]);
});

test("UC-11 F-E04 duplicate service codes preserve each UUID and every row must permit authorization", async t => {
  const service = beforePayment.services[0];
  const ui = openContract(t, { value: { ...beforePayment, service_selections: [...contract.service_selections, ...contract.service_selections],
    services: [service, { ...service, contract_service_id: uuid(14), can_authorize_renewal: false }] } });
  await instructionForm(ui);
  assert.match(drawer(ui), new RegExp(uuid(13)));
  assert.match(drawer(ui), new RegExp(uuid(14)));
  assert.ok(ui.field("授權自動續訂").disabled);
  assert.ok(!ui.field("明示不續約").disabled);
});

test("UC-11 F-E04 unknown boundaries, missing members and duplicate ids cannot form a renewal cohort", async t => {
  const service = instructionContract.services[0];
  const second = { ...service, contract_service_id: uuid(14), service_code: "MODEL_SIGNAL" };
  for (const services of [[service], [service, { ...second, contract_service_id: service.contract_service_id }],
    [service, { ...second, service_period_start: "2026-12-21T06:00:00.000001Z" }],
    [service, { ...second, service_period_end: "2099-01-20T01:02:03.123455Z" }],
    [service, { ...second, service_period_end: "unknown" }], [service, { ...second, auto_renew: false }],
    [service, { ...second, service_code: "OTHER" }]]) {
    const ui = openContract(t, { value: { ...instructionContract, services, service_selections: [...contract.service_selections,
      { ...contract.service_selections[0], service_code: "MODEL_SIGNAL" }] } });
    await until(() => drawer(ui).includes("自動續訂意願"), "change drawer");
    ui.pick("自動續訂意願");
    await ui.waitFor("無法核對最新一期");
    assert.equal(ui.button("登錄續訂意願"), undefined);
    assert.deepEqual(ui.posts, []);
  }
});

test("UC-11 F-E04 preflight rechecks the contract, authority, UUIDs and payment even without a new version", async t => {
  for (const [expected, value] of [
    ["契約已修改", { version: 3 }], ["操作權限", { allowed_actions: [] }],
    ["操作權限", { customer_id: uuid(55) }],
    ["續訂條件已變更", { services: [{ ...beforePayment.services[0], contract_service_id: uuid(92) }] }],
    ["續訂條件已變更", { services: [{ ...beforePayment.services[0], can_authorize_renewal: false }] }],
  ]) {
    let reads = 0;
    const ui = openContract(t, { routes: {
      ["GET " + contractUrl]: () => instructionReply(++reads > 1 ? { ...beforePayment, ...value } : beforePayment),
    } });
    await instructionForm(ui);
    await fillInstruction(ui, "授權自動續訂");
    ui.button("登錄續訂意願").click();
    await ui.waitFor(expected);
    assert.deepEqual(ui.posts, []);
    assert.deepEqual(ui.confirms, []);
  }
});

test("UC-11 F-E04 only an authorized operator can attest to the customer's original notice", async t => {
  const ui = openContract(t, { value: instructionContract });
  await instructionForm(ui);
  await fillInstruction(ui);
  ui.renderAs({ ...staff, roles: ["service_agent"] });
  await instructionForm(ui);
  await ui.waitFor("目前無法代登");
  assert.ok(ui.field("本人原件證據 ID").disabled);
  assert.equal(ui.field("本人原件證據 ID").value, "");
  assert.ok(ui.button("登錄續訂意願").disabled);
  assert.deepEqual(ui.posts, []);
});

test("UC-11 F-E04 after refusal a separate renewal needs fresh consent even at the same price", async t => {
  const ui = openContract(t, { value: { ...instructionContract,
    services: [{ ...instructionContract.services[0], auto_renew: false, renewal_instruction: "declined" }] },
    routes: { ["POST " + contractUrl + "/amendments"]: () => problem(422, "customer_consent_required") } });
  await ui.waitFor("已登記不續約");
  ui.button("接續目前期間").click();
  await until(() => ui.field("新期間起始").value, "period starts");
  assert.ok(ui.button("確認變更").disabled);
  ui.type("客戶同意證據 ID", uuid(97));
  await until(() => !ui.button("確認變更").disabled, "manual continuation");
  ui.button("確認變更").click();
  await ui.waitFor("需先取得客戶同意");
  assert.deepEqual(ui.posts.map(post => post.url), [contractUrl + "/amendments"]);
  assert.equal(ui.posts[0].body.customer_consent_evidence_id, uuid(97));
});

test("UC-11 F-E04 a lost response holds all changes until the original digest and receipt are verified", async t => {
  const queries = [];
  let receipt;
  const ui = openContract(t, { routes: {
    ["GET " + contractUrl]: (writes, headers) => {
      if (!writes) return instructionReply(instructionContract);
      queries.push([headers.get("X-Contract-Change-Operation"), headers.get("X-Contract-Change-Key")]);
      return instructionReply({ ...instructionContract, version: 4, change_receipt: receipt });
    },
    ["POST " + instructionsUrl]: () => { throw Error("lost"); },
  } });
  await instructionForm(ui);
  await fillInstruction(ui);
  ui.button("登錄續訂意願").click();
  await ui.waitFor("結果尚未確認");
  const key = ui.posts[0].key;
  // M02 canonical_hash over the original UTC request body plus contract_id.
  const exact = { key, operation: instructionAction, actor_id: staff.actor_id, contract_version: 3,
    request_sha256: "21c6e0e9ad3e4214001cd170e0cdc21d580a2b4356dbb11f8cc90acc75541257" };
  assert.doesNotMatch(JSON.stringify(ui.window.sessionStorage), new RegExp(uuid(91)));
  for (const patch of [{}, { key: "other" }, { actor_id: uuid(97) }, { operation: "terminate_contract" },
    { contract_version: 4 }, { request_sha256: "b".repeat(64) }]) {
    receipt = { ...exact, ...patch };
    const n = queries.length;
    ui.button(n ? "查詢原筆" : "重新載入契約").click();
    await until(() => queries.length === n + 1 && drawer(ui).includes("版本 4"), "receipt check");
    assert.deepEqual(queries.at(-1), n ? [instructionAction, key] : [null, null]);
    assert.match(drawer(ui), /結果尚未確認/);
    assert.ok(ui.button("接續目前期間").disabled);
    assert.ok(ui.field("單約終止").matches(":disabled"));
  }
  receipt = exact;
  ui.button("查詢原筆").click();
  await ui.waitFor("續訂意願已登記，請核對最新一期的狀態");
  assert.equal(ui.posts.length, 1);
  assert.doesNotMatch(drawer(ui), /結果尚未確認/);
  assert.ok(!JSON.stringify(ui.window.sessionStorage).includes(key));
});

for (const [code, message] of [
  ["company_capability_not_approved", "請核對公司核准狀態"],
  ["subscription_terms_unavailable", "請重新核對核定方案與固定費用"],
]) test("UC-11 F-E04 authorization rejected by " + code + " leaves decline available", async t => {
  const ui = openContract(t, { value: beforePayment, routes: {
    ["POST " + instructionsUrl]: n => problem(409, n === 1 ? code : "idempotency_conflict"),
  } });
  await instructionForm(ui);
  await fillInstruction(ui, "授權自動續訂");
  ui.button("登錄續訂意願").click();
  await ui.waitFor(message);
  assert.doesNotMatch(drawer(ui), /結果尚未確認/);
  assert.ok(!JSON.stringify(ui.window.sessionStorage).includes(ui.posts[0].key));
  assert.ok(!ui.field("單約終止").matches(":disabled"));

  ui.pick("明示不續約");
  ui.type("本人原件證據 ID", uuid(92));
  ui.pick("已核對本人原件");
  await until(() => !ui.button("登錄續訂意願").disabled, "separate decline");
  ui.button("登錄續訂意願").click();
  await ui.waitFor("結果尚未確認");
  assert.deepEqual(ui.posts.map(post => post.body.decision), ["authorized", "declined"]);
  assert.notEqual(ui.posts[1].key, ui.posts[0].key);
  assert.ok(drawer(ui).includes(ui.posts[1].key));
  assert.ok(ui.field("單約終止").matches(":disabled"));
});

test("UC-11 F-E04 specialist referral suppresses sensitive details and prevents further registration", async t => {
  const ui = openContract(t, { value: instructionContract, routes: {
    ["POST " + instructionsUrl]: () => problem(409, "renewal_specialist_required", "合成專責案件內文"),
  } });
  await instructionForm(ui);
  await fillInstruction(ui);
  ui.button("登錄續訂意願").click();
  await ui.waitFor("暫停代登，請先交專責人員");
  assert.doesNotMatch(drawer(ui), /合成專責案件內文/);
  assert.ok(ui.button("登錄續訂意願").disabled);
  assert.equal(ui.posts.length, 1);
});

test("UC-11 F-E04 an ambiguous acknowledgement cannot release the contract lock", async t => {
  const ui = openContract(t, { value: instructionContract, routes: {
    ["GET " + contractUrl]: n => instructionReply({ ...instructionContract, version: n ? 3 : 2 }),
    ["POST " + instructionsUrl]: () => instructionReply({ ...instructionContract, version: 3 }),
  } });
  await instructionForm(ui);
  await fillInstruction(ui);
  ui.button("登錄續訂意願").click();
  await ui.waitFor("結果尚未確認");
  await ui.waitFor("版本 3");
  assert.ok(ui.field("單約終止").matches(":disabled"));
  assert.ok(ui.button("接續目前期間").disabled);
  assert.match(drawer(ui), new RegExp(ui.posts[0].key));
  assert.equal(ui.posts.length, 1);
});

for (const [identity, linked] of [
  [{ ...staff, roles: ["company_acceptor"] }, false],
  [{ ...staff, roles: ["cms_operator"] }, false],
  [{ ...staff, roles: ["contract_operator"] }, true],
  [member, true],
]) {
  test("S04.1 contract navigation for " + identity.roles[0], async t => {
    const original = uuid(41), parallel = uuid(42);
    const ui = openCase(t, { identity, value: { ...active, preceding_contract_id: original,
      other_contracts: [{ contract_id: parallel, state: "effective", service_codes: ["research"], ends_at: at }] } });
    await ui.waitFor(original);
    assert.ok(ui.text().includes(parallel));
    const links = [...ui.document.querySelectorAll('a[href^="#/contracts/"]')].map(a => a.getAttribute("href"));
    assert.deepEqual(links.sort(), linked ? [original, parallel, contractId].map(id => "#/contracts/" + id).sort() : []);
    assert.deepEqual(ui.posts, []);
  });
}

for (const kind of ["termination", "renewal", "repricing"]) {
  test("S04.3 rejects malformed evidence before confirmation and accepts correction: " + kind, async t => {
    const termination = kind === "termination";
    const path = termination ? "/termination" : "/amendments";
    const ui = openContract(t, { routes: { ["POST " + contractUrl + path]: () => problem(422, "validation_error") } });
    const send = await prepareChange(ui, kind);
    if (kind === "repricing") ui.type("固定費用", "40000.00");
    const field = termination ? "終止通知證據 ID" : "客戶同意證據 ID";
    ui.type(field, "notice-61");
    assert.ok(send.disabled);
    assert.match(drawer(ui), /UUID 格式/);
    send.form.dispatchEvent(new ui.window.Event("submit", { bubbles: true, cancelable: true }));
    await delay(20);
    assert.equal(ui.confirms.length, 0);
    assert.equal(ui.posts.length, 0);
    ui.type(field, " " + uuid(62) + " ");
    await until(() => !send.disabled, "corrected evidence");
    assert.doesNotMatch(drawer(ui), /UUID 格式/);
    send.click();
    await until(() => ui.posts.length === 1, "single submission");
    assert.equal(ui.posts[0].body[termination ? "customer_request_evidence_id" : "customer_consent_evidence_id"], uuid(62));
  });
}

test("S04.3 blocks malformed fixed fees until corrected and consent is renewed", async t => {
  const ui = openContract(t, { routes: { ["POST " + contractUrl + "/amendments"]: () => problem(422, "validation_error") } });
  const send = await prepareChange(ui, "renewal");
  for (const amount of ["10%", "4e4", "040000", "100000000000000", "40000.0000001"]) {
    ui.type("固定費用", amount);
    ui.type("客戶同意證據 ID", uuid(61));
    assert.ok(send.disabled, amount);
    assert.match(drawer(ui), /固定費用請填/);
    send.form.dispatchEvent(new ui.window.Event("submit", { bubbles: true, cancelable: true }));
  }
  await delay(20);
  assert.equal(ui.confirms.length, 0);
  assert.equal(ui.posts.length, 0);
  ui.type("固定費用", " 40000.123456 ");
  assert.doesNotMatch(drawer(ui), /固定費用請填/);
  assert.equal(ui.field("客戶同意證據 ID").value, "");
  assert.ok(send.disabled);
  ui.type("客戶同意證據 ID", uuid(62));
  send.click();
  await until(() => ui.posts.length === 1, "corrected fixed fee");
  assert.equal(ui.posts[0].body.service_selections[0].quoted_price.amount, "40000.123456");
  assert.equal(ui.posts[0].body.customer_consent_evidence_id, uuid(62));
});

for (const [problemName, services, boundary] of [
  ["missing latest row", contract.services, "2100-01-20T01:02:03.123456Z"],
  ["wrong service", [{ ...contract.services[0], service_code: "MODEL_SIGNAL" }], end],
]) {
  test("S04.3 manual renewal blocks " + problemName, async t => {
    const ui = openContract(t, { value: { services,
      service_ends_at: boundary } });
    await until(() => drawer(ui).includes("MODEL_SIGNAL"), "loaded rights");
    assert.ok(ui.button("接續目前期間").disabled);
    assert.match(drawer(ui), /無法核對目前期間的截止時間/);
    ui.type("新期間起始", "2099-01-20T09:02");
    const send = ui.button("確認變更");
    assert.ok(send.disabled);
    send.form.requestSubmit();
    await delay(20);
    assert.deepEqual(ui.posts, []);
    assert.ok(!(await prepareChange(ui, "termination")).disabled);
  });
}

test("S04.3 manual renewal takes the exact latest fee and end regardless of row order", async t => {
  const latest = { ...contract.services[0], contract_service_id: uuid(15), service_period_start: end,
    service_period_end: "2099-01-20T01:02:03.123457Z", untaxed_service_amount: { currency: "TWD", amount: "42000.00" } };
  const ui = openContract(t, { value: { services: [latest, ...contract.services], service_ends_at: latest.service_period_end },
    routes: { ["POST " + contractUrl + "/amendments"]: () => problem(422, "validation_error") } });
  const send = await prepareChange(ui, "renewal");
  assert.equal(ui.field("固定費用").value, "42000.00");
  send.click();
  await until(() => ui.posts.length === 1, "one renewal");
  assert.equal(ui.posts[0].body.effective_at, latest.service_period_end);
  assert.equal(ui.posts[0].body.service_selections[0].quoted_price.amount, "42000.00");
});

for (const [name, update] of [
  ["package", { package_version_id: uuid(91) }],
  ["billing interval", { service_selections: [{ ...contract.service_selections[0], billing_interval: "month" }] }],
  ["latest fee", { services: [{ ...contract.services[0], untaxed_service_amount: { currency: "TWD", amount: "42000.00" } }] }],
  ["service identity", { services: [{ ...contract.services[0], contract_service_id: uuid(92) }] }],
  ["decline", { services: [{ ...contract.services[0], auto_renew: false, renewal_instruction: "declined" }] }],
  ["termination", { termination_effective_at: end }],
]) test("S04.3 manual renewal rechecks same-version " + name + " before confirmation", async t => {
  let changed = false;
  const ui = openContract(t, { routes: {
    ["GET " + contractUrl]: () => instructionReply(changed ? { ...contract, ...update } : contract),
    ["POST " + contractUrl + "/amendments"]: () => problem(409, "customer_consent_required"),
  } });
  const send = await prepareChange(ui, "renewal");
  changed = true;
  send.click();
  await until(() => ui.confirms.length || drawer(ui).includes("續約條件已變更"), "rechecked terms");
  assert.deepEqual(ui.confirms, []);
  assert.deepEqual(ui.posts, []);
});

for (const interval of ["one_time", "month", "year"]) {
  test("S04.3 renewal billing interval " + interval, async t => {
    const selection = { ...contract.service_selections[0], billing_interval: interval };
    const ui = openContract(t, { value: { service_selections: [selection] }, routes: {
      ["POST " + contractUrl + "/amendments"]: () => problem(422, "validation_error"),
    } });
    await until(() => drawer(ui).includes("MODEL_SIGNAL"), "loaded rights");
    if (ui.button("接續目前期間")) (await prepareChange(ui, "renewal")).click();
    if (interval === "one_time") {
      await until(() => ui.confirms.length || drawer(ui).includes("一次性服務"), "renewal decision");
      assert.deepEqual(ui.confirms, []);
      assert.deepEqual(ui.posts, []);
      assert.equal(ui.button("確認變更"), undefined);
      assert.ok(!(await prepareChange(ui, "termination")).disabled);
    } else {
      await until(() => ui.posts.length === 1, "renewal sent");
      assert.deepEqual(ui.posts[0].body.service_selections, [selection]);
      assert.match(ui.confirms[0], interval === "month" ? /月繳/ : /年繳/);
    }
  });
}
