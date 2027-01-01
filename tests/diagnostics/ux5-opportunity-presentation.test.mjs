// node --test tests/diagnostics/ux5-opportunity-presentation.test.mjs
// Render the checked-out App and stylesheet. The CRM bridge uses TestClient over
// stdio. Only the read-only vocabulary cases vary fields in GET responses.
import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { backend } from "../../apps/admin/tests/opportunity-host.mjs";

const admin = new URL("../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const html = readFileSync(new URL("index.html", admin), "utf8");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const css = bundle.output.find(item => item.fileName.endsWith(".css")).source;

// Optional static panels for offline layout inspection. No scripts or request data.
function snapshot(name, panel) {
  const directory = process.env.UX5_OPPORTUNITY_HTML;
  if (directory) writeFileSync(join(directory, name + ".html"),
    `<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><style>${css}</style><body class="m10-stack">${panel.outerHTML}</body></html>`);
}

async function until(check, message = String(check)) {
  for (let i = 0; i < 1000; i++) {
    const result = check();
    if (result) return result;
    await delay(15);
  }
  assert.fail(message);
}

function open(t, api, actor, path, varyRead) {
  const { window } = new JSDOM(html, {
    url: `https://synthetic.invalid/admin/?as=${actor}#${path}`, runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  Object.assign(window, { innerWidth: 1440, innerHeight: 900 });
  const { document } = window;
  assert.equal(document.documentElement.lang, "zh-Hant");
  const style = document.createElement("style");
  style.textContent = css;
  document.head.append(style);
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  window.HTMLElement.prototype.scrollIntoView = () => {};
  const writes = [];
  window.fetch = async (url, init = {}) => {
    const method = init.method ?? "GET";
    const headers = Object.fromEntries(new Headers(init.headers));
    const result = await api.http({ method, path: url, headers, body: init.body });
    if (method === "POST") {
      writes.push({ url, body: JSON.parse(init.body), status: result.status,
        version: headers["if-match"], key: headers["idempotency-key"] });
    } else if (varyRead && result.status === 200) {
      varyRead(url, result.body);
    }
    return Response.json(result.body, { status: result.status, headers: result.etag ? { ETag: result.etag } : {} });
  };
  window.eval(script);
  const find = selector => document.querySelector(selector);
  const button = title => [...document.querySelectorAll("button")].find(el => el.textContent.trim() === title);
  async function click(title) {
    const control = await until(() => button(title), title);
    assert.equal(control.disabled, false, title);
    control.click();
  }
  function fill(control, value) {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(control), "value").set.call(control, value);
    control.dispatchEvent(new window.Event(control.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  }
  return { window, find, button, click, fill, writes };
}

async function assigned(t, source) {
  const api = await backend(t);
  if (source === "S03") await api.control("member", "online");
  await api.generate(source);
  for (const actor of ["sales", "sales-2"]) {
    const row = (await api.api(actor, "/crm/sources/" + source)).body.decisions.find(item => item.opportunity_id);
    if (!row?.opportunity_id) continue;
    const path = "/crm/opportunities/" + row.opportunity_id;
    const endpoint = path + "/source-case";
    const read = async () => (await api.api(actor, endpoint)).body;
    return { api, actor, path, endpoint, read };
  }
  assert.fail("no assigned opportunity for " + source);
}

test("S11.1 S07 distinguishes a support question from a sales enquiry in the list and drawer", async t => {
  const api = await backend(t);
  const { click, find, writes } = open(t, api, "sales-supervisor", "/crm/worklists");
  await click("S07 客戶主動提出");
  const list = await until(() => find('[aria-label="機會來源清單"]'));
  const rows = [...list.querySelectorAll("tbody tr")];
  const excluded = rows.find(row => row.cells[5].textContent.includes("來源條件不符"));
  assert.ok(excluded);
  assert.equal(excluded.querySelector("a"), null);
  excluded.querySelector("button").click();
  const drawer = await until(() => find("dialog[open]"));
  assert.match(excluded.cells[2].textContent, /客服詢問/);
  assert.match(drawer.textContent, /客服詢問/);
  assert.doesNotMatch(list.textContent + drawer.textContent, /support_question|customer_service_request/);
  assert.equal(rows.filter(row => row.cells[2].textContent.includes("客戶主動詢問方案")).length, 2);
  assert.equal(writes.length, 0);
});

test("S11.1 S06 shows annual review exceptions as service work, with no sales links", async t => {
  const api = await backend(t);
  const reasons = {
    annual_obligation_missing: "缺少年度回顧義務資料", annual_obligation_mismatch: "年度回顧義務與契約資料不符",
    annual_dates_require_clarification: "年度回顧日期待釐清", contract_service_unavailable: "契約服務不在有效期間",
    annual_review_unclassified: "年度回顧待分類", annual_review_pending: "年度回顧交接待確認",
    annual_review_received: "已交服務案處理年度回顧",
  };
  const { click, find, writes } = open(t, api, "sales-supervisor", "/crm/worklists", (url, body) => {
    if (!url.endsWith("/crm/sources/S06")) return;
    body.preview = Object.keys(reasons).map(reason => ({
      signal_id: crypto.randomUUID(), customer_id: crypto.randomUUID(), source: "S06", reason,
      campaign: "合成年度回顧", condition: "annual_review_due", occurred_at: body.as_of,
      current_service: "standard", rule_number: 1, opportunity_id: null, linked_opportunity_id: null,
    }));
  });
  await click("S06 年度回顧");
  const list = await until(() => find('[aria-label="機會來源清單"] tbody'));
  assert.deepEqual([...list.rows].map(row => row.cells[5].textContent), Object.values(reasons));
  assert.equal(list.querySelector("a"), null);
  assert.equal(writes.length, 0);
});

test("S11.2 compares both states after 412 and only saves the retained draft on explicit resubmission", async t => {
  const { api, actor, path, endpoint, read } = await assigned(t, "S07");
  const { find, fill, click, button, writes } = open(t, api, actor, path);
  const form = await until(() => find('[aria-label="聯絡結果"] form'));
  const next = form.querySelector('input[maxlength="500"]');
  fill(form.querySelector("select"), "unreachable");
  fill(next, "明天再撥");
  const { version } = (await read()).opportunity;
  const other = await api.api(actor, endpoint,
    { action: "record_outcome", outcome: "unreachable", next_step: "另一視窗的紀錄" }, version);
  assert.equal(other.status, 200);
  const assessed = await api.api(actor, endpoint, { action: "request_assessment" }, other.body.opportunity.version);
  assert.equal(assessed.status, 200);
  assert.equal(assessed.body.opportunity.state, "qualified");
  await click("儲存聯絡結果");
  await click("比較差異");
  const table = await until(() => find('[data-state="changed"] table'));
  snapshot("conflict", table.closest("section"));
  const state = [...table.rows].find(row => row.cells[0].textContent === "狀態");
  assert.deepEqual([...state.cells].map(cell => cell.textContent), ["狀態", "開放", "已篩選（已變更）"]);
  assert.match(table.textContent, /另一視窗的紀錄（已變更）/);
  assert.equal(button("儲存聯絡結果").disabled, true);
  await click("重新套入仍有效內容");
  await until(() => !button("儲存聯絡結果").disabled);
  assert.equal(next.value, "明天再撥");
  assert.equal(writes.length, 1);
  await click("儲存聯絡結果");
  await until(() => writes.length === 2 && next.value === "");
  assert.deepEqual(writes.map(write => write.status), [412, 200]);
  assert.deepEqual(writes.map(write => write.version), [`"${version}"`, `"${assessed.body.opportunity.version}"`]);
  for (const write of writes) {
    assert.ok(write.key);
    assert.equal(write.url, "/api/v1" + endpoint);
    assert.deepEqual(write.body, { action: "record_outcome", outcome: "unreachable", next_step: "明天再撥",
      contacted_at: null, channel: null, next_step_due_at: null, need_summary: null });
  }
  assert.notEqual(writes[0].key, writes[1].key);
  assert.deepEqual((await read()).contacts.map(row => row.next_step), ["明天再撥", "另一視窗的紀錄"]);
});

for (const source of ["S01", "S03"]) {
  test(`S11.2 ${source} confirms closure once and separates the impact from the next sentence`, async t => {
    const { api, actor, path, read } = await assigned(t, source);
    const { find, fill, click, writes } = open(t, api, actor, path);
    const reason = await until(() => find('select[name="reason"]'));
    fill(reason, "declined");
    await click("檢查結束機會");
    await click("取消");
    assert.equal(writes.length, 0);
    await click("檢查結束機會");
    await click("確認結束本次機會");
    const terminal = await until(() => find('[data-state="terminal"]'));
    snapshot("closed-" + source, terminal);
    assert.deepEqual(writes.map(write => write.body), [{ action: "close_failed", outcome: "declined", withdrawn_at: null }]);
    const closed = await read();
    assert.equal(closed.opportunity.state, "lost");
    assert.equal(Boolean(closed.current_contract_id), source === "S03");
    assert.equal(find('[aria-label="聯絡結果"]'), null);
    const impact = source === "S03" ? "原服務與原契約不受影響。" : "";
    assert.ok(terminal.textContent.endsWith(`本次目標因「客戶拒絕」結束。${impact}新事實請建立有引用的新案。`), terminal.textContent);
  });
}

test("S11.2 zh-Hant desktop contact controls stretch together and keep validation and focus", async t => {
  const { api, actor, path } = await assigned(t, "S03");
  const { window, find, click, writes } = open(t, api, actor, path);
  const form = await until(() => find('[aria-label="聯絡結果"] form'));
  snapshot("contact", form.closest("section"));
  const header = await until(() => find("header.m10-panel"));
  assert.equal(header.querySelector("h1").textContent, "標準顧問方案");
  assert.equal(header.querySelector(".m10-eyebrow").textContent, "業務機會・升級");
  const activity = find('select[name="activity_type"]');
  assert.equal(activity.value, "completed_call");
  assert.deepEqual([...activity.options].map(item => item.value),
    ["two_way_message", "completed_call", "meeting", "needs_resolution", "proposal", "follow_up"]);
  await click("儲存聯絡結果");
  await click("前往第一個錯誤：請選擇聯絡結果");
  const fields = [...form.querySelectorAll("input, select, textarea")];
  assert.equal(fields.length, 6);
  assert.equal(window.document.activeElement, fields[0]);
  assert.equal(fields[0].getAttribute("aria-invalid"), "true");
  assert.equal(writes.length, 0);
  // jsdom resolves selectors but has no pixel layout.
  assert.equal(window.getComputedStyle(form).flexDirection, "column");
  assert.equal(window.getComputedStyle(form).alignItems, "stretch");
  for (const field of fields) {
    assert.equal(field.labels.length, 1);
    assert.equal(window.getComputedStyle(field.labels[0]).flexDirection, "column");
  }
});

test("S11.2 renders all opportunity types, states, target services and conversion decisions", async t => {
  const { api, actor, path, read } = await assigned(t, "S03");
  const original = await read();
  assert.equal(original.opportunity.type, "upgrade");
  assert.equal(original.opportunity.service_code, "STANDARD_ADVISORY");
  const cases = [
    ["upgrade", "升級", "STANDARD_ADVISORY", "標準顧問方案", "open", "開放", "claimed", "已認領"],
    ["new_subscription", "新申辦", "RESEARCH_ACCESS", "線上研究訂閱", "qualified", "已篩選", "under_review", "覆核中"],
    ["renewal", "續約", "GUIDED_ADVISORY", "親帶顧問方案", "proposal", "已提案", "approved", "已核准"],
    ["retention", "留存", "online", "線上研究訂閱", "awaiting_customer", "待客戶回覆", "rejected", "已駁回"],
    ["reactivation", "重新開發", "guided", "親帶顧問方案", "converted", "已轉換", "disputed", "有爭議"],
    ["upgrade", "升級", "standard", "標準顧問方案", "lost", "本次商機已結束", "reversed", "已沖回"],
    ["renewal", "續約", "CUSTOM_PLAN", "CUSTOM_PLAN", "suppressed", "已抑制／待重評", "claimed", "已認領"],
  ];
  const conditions = [
    ["valid_lead", "新客有效留資"], ["event_contact_opt_in", "活動後明確同意聯絡"],
    ["online_upgrade_signal", "線上會員提出互動需求"], ["standard_upgrade_signal", "標準會員提出深度互動需求"],
    ["renewable_contract", "有效契約可續約"], ["annual_review_due", "契約年度回顧到期"],
    ["customer_service_request", "客戶主動詢問方案"],
  ];
  for (const [index, [type, kind, service_code, service, state, status, decision, verdict]] of cases.entries()) {
    const [condition, description] = conditions[index];
    const { find, writes } = open(t, api, actor, path, (url, entry) => {
      if (!url.endsWith("/source-case")) return;
      Object.assign(entry.opportunity, { type, service_code, state });
      entry.conversion = { state: decision, claimed_salesperson_id: entry.opportunity.owner_id, allowed_actions: [] };
      entry.sources[0].condition = condition;
      if (state === "suppressed") entry.outreach_exclusion = "promise_review_pending";
    });
    const header = await until(() => find("header.m10-panel"));
    assert.deepEqual([header.querySelector(".m10-eyebrow").textContent, header.querySelector("h1").textContent,
      header.querySelector(".m10-state").textContent], ["業務機會・" + kind, service, status]);
    assert.equal(find('[aria-labelledby="decision-form"] strong').textContent, verdict);
    assert.ok(find('[aria-label="入選依據"]').textContent.includes(description), condition);
    if (state === "suppressed") assert.equal(find(".m10-notice h4").textContent, "承諾待覆核，須重新取得同意");
    assert.equal(writes.length, 0);
  }
});
