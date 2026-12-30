// S14.1 to S14.3. Compile the real screens and drive them. Only the HTTP boundary is synthetic.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<body></body>", { url: "https://example.invalid/" });
const { document, FormData, sessionStorage } = window;
Object.assign(globalThis, { window, document, FormData, sessionStorage, IS_REACT_ACT_ENVIRONMENT: true });
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = require("vite");
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".service-workspace-"));
after(async () => { window.close(); await rm(outDir, { recursive: true, force: true }); });
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir, lib: { entry: "src/screens/serviceWorkspace.tsx", formats: ["es"], fileName: () => "workspace.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom", "react-dom/client"] },
  },
});
const { ServiceWorkspaceCaseScreen, ServiceWorkspaceQueueScreen } = await import(pathToFileURL(join(outDir, "workspace.js")));

const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const [CASE, CUSTOMER, CONTRACT, ADVISER, PUBLICATION, OLDER, ACTIVITY] = [1, 2, 3, 4, 5, 6, 7].map(id);
const AT = "2026-12-22T02:00:00.000000Z";
const SLOT = "2026-12-24T02:00:00.000000Z";
const RAW_TIME = /\d{4}-\d\d-\d\dT\d/;
// A stored code such as service_provided or web, as staff would see it. IDs, times and LINE are not codes.
const CODE = /[a-z]+_[a-z]+|\b(?:web|line|phone|onsite|email|sms|access|technical|contract|application|refund|complaint|other|high|urgent|triaged|resolved|closed|reopened|blocked|sent|unknown|cancelled|expired|pending|open|unscheduled|scheduled|rescheduled|exceeded|unassigned|unqualified|unavailable|complete|ended|incomplete|declined|completed|support|compliance|finance|analyst|billing|normal|new|assigned|internal|inbound|outbound|drafted|approve|reject|accepted|delivered|queued|failed)\b/;
const AGENT = { key: "service-agent", label: "客服", roles: ["service_agent"] };
const page = (items, extra = {}) => ({ items, next_cursor: null, as_of: AT, total_estimate: items.length, ...extra });

const duty = (extra = {}) => ({
  case_id: CASE, version: 3, case_state: "assigned", customer_id: CUSTOMER, contract_id: CONTRACT, obligation_id: "obligation-000005",
  cycle_id: "cycle-1", purpose: "契約年度回顧", views: ["open", "unscheduled"], review_status: "pending", initial_due_at: AT, due_at: AT,
  service_ends_at: "2027-01-22T02:00:00.000000Z", appointment_at: null, last_reason: null, assignee_id: ADVISER, assignee_qualified: true,
  capacity: "open", open_slots: [SLOT], entitlement: { id: id(8), used_count: 0 }, publication_id: null, ...extra,
});
const schedule = (items, extra = {}) => page(items, { source_state: "complete", missing_obligations: 0, ...extra });
const context = (extra = {}) => ({
  description: "我的扣款失敗了，但卡片有紀錄", original_content_asset_id: null,
  events: [{ action: "started", occurred_at: AT, actor_id: ADVISER, target_queue: null, restricted: false, reason_code: "case_opened",
    note: null, next_step: null, next_step_due_at: null }],
  resolutions: [], progress: null, contract: { id: CONTRACT, state: "effective", ended_at: null }, payment: null, refund: null,
  delivery: null, research: null, related_cases: [], work_sessions: [], activity: null, ...extra,
});
const event = (action, extra = {}) => ({ ...context().events[0], action, ...extra });
const serviceCase = (extra = {}, facts = {}) => ({
  id: CASE, tenant_id: id(9), version: 3, created_at: AT, updated_at: AT, customer_id: CUSTOMER, intake_channel: "web", category: "billing",
  subject: "帳務問題", state: "assigned", priority: "normal", assignee_id: ADVISER, maintenance_owner_id: null, first_response_due_at: AT,
  resolution_due_at: AT, sla_paused_reason: null, linked_contract_id: CONTRACT, linked_publication_id: null, linked_refund_id: null,
  work_queue: "support", service_origin: null, contract_service_id: null, handoff_queue: null,
  allowed_actions: ["save_case_progress"], ...extra, context: context(facts),
});

/** Answers by path. A handler may return a body, a Response, or throw like a lost connection. */
function server(routes) {
  const posts = [];
  const fetcher = async (input, init = {}) => {
    const url = new URL(input, "https://example.invalid");
    const path = url.pathname.replace("/api/v1", "");
    if (init.method === "POST") {
      const headers = new Headers(init.headers);
      const sent = { path, body: JSON.parse(init.body), key: headers.get("Idempotency-Key"), etag: headers.get("If-Match") };
      posts.push(sent);
      const answer = await routes.post?.(sent, posts.length);
      return answer instanceof Response ? answer : Response.json(answer ?? { id: "recorded" });
    }
    const handler = Object.entries(routes.get).find(([route]) => path === route)?.[1];
    assert.ok(handler, `Unexpected request ${path}`);
    const answer = typeof handler === "function" ? await handler(url.searchParams) : handler;
    if (answer instanceof Response) return answer;
    return Response.json(answer, answer.version ? { headers: { ETag: `"${answer.version}"`, ...answer.__headers } } : undefined);
  };
  return { fetcher, posts };
}
const taipei = at => new Intl.DateTimeFormat("zh-TW", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Taipei" }).format(new Date(at)) + "（臺北）";
const problem = (status, code) => Response.json({ status, code, detail: "synthetic detail", correlation_id: "trace-1", retryable: false }, { status });

async function mount(t, element) {
  const host = document.body.appendChild(document.createElement("main"));
  const app = createRoot(host);
  t.after(() => { act(() => app.unmount()); host.remove(); });
  window.confirm = () => true;
  await act(async () => app.render(element));
  return host;
}
const queue = (fetcher, identity = AGENT) => createElement(ServiceWorkspaceQueueScreen, { path: "/support", template: "/support", fetcher, identity });
const caseScreen = (item, extra = {}) => {
  const base = `/service-cases/${CASE}`;
  const api = server({
    get: {
      [base]: item, [`${base}/interactions`]: page([]), [`${base}/responses`]: page([]), [`${base}/fulfillments`]: page([]), ...extra.get,
    },
    post: extra.post,
  });
  return { ...api, element: createElement(ServiceWorkspaceCaseScreen, { path: `/support/${CASE}`, template: "/support/:id", fetcher: api.fetcher, identity: AGENT }) };
};
const button = (host, label) => [...host.querySelectorAll("button")].find(node => node.textContent.includes(label));
async function click(host, label) {
  const node = button(host, label);
  assert.ok(node && !node.disabled && !node.matches(":disabled"), `Expected enabled ${label}`);
  await act(async () => node.click());
}
async function put(host, name, value) {
  const node = host.querySelector(`[name="${name}"]`) ?? [...host.querySelectorAll("label")].find(row => row.textContent.startsWith(name))?.querySelector("input,select,textarea");
  assert.ok(node, `Missing field ${name}`);
  const proto = node.tagName === "SELECT" ? window.HTMLSelectElement : node.tagName === "TEXTAREA" ? window.HTMLTextAreaElement : window.HTMLInputElement;
  await act(async () => {
    Object.getOwnPropertyDescriptor(proto.prototype, "value").set.call(node, value);
    node.dispatchEvent(new window.Event(node.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  });
}
async function openSchedule(t, answer, extra = {}) {
  const api = server({
    get: { "/service-cases": page([]), "/service-schedule": answer, [`/service-cases/${CASE}/annual-review`]: { case_id: CASE, version: 3, history: [] }, ...extra.get },
    post: extra.post,
  });
  const host = await mount(t, queue(api.fetcher, extra.identity));
  await click(host, "履約日程");
  return { host, ...api };
}

// ---- S14.1 ----

test("S14.1 a due duty shows its source, original due date and bookable times, then books the chosen one", async t => {
  const ui = await openSchedule(t, schedule([duty()]));
  assert.match(ui.host.textContent, /契約年度回顧/);
  await click(ui.host, "義務 …000005");
  const text = ui.host.textContent;
  assert.doesNotMatch(text, CODE);
  assert.match(text, /obligation-000005/);
  assert.match(text, /改期不會改寫/);
  assert.match(text, /缺少正式研究引用，不假設已知持倉/);
  assert.equal(button(ui.host, "安排服務").disabled, true);
  await put(ui.host, "可約時段", SLOT);
  await click(ui.host, "安排服務");
  assert.deepEqual(ui.posts.map(({ path, body, etag }) => ({ path, body, etag })), [
    { path: `/service-cases/${CASE}/annual-review`, body: { action: "scheduled", appointment_at: SLOT }, etag: '"3"' }]);
});

test("S14.1 no due work is only claimed when the source answered completely", async t => {
  const empty = await openSchedule(t, schedule([]));
  assert.match(empty.host.textContent, /目前沒有待安排的到期義務/);
  assert.match(empty.host.textContent, /不另建例行關懷/);
  for (const [state, missing, words] of [["unavailable", null, /實際到期件數未知/], ["incomplete", 2, /另有 2 筆到期義務尚未建立工作/]]) {
    const ui = await openSchedule(t, schedule([], { source_state: state, missing_obligations: missing }));
    assert.match(ui.host.textContent, /到期義務清單未完整載入/);
    assert.match(ui.host.textContent, words);
    assert.doesNotMatch(ui.host.textContent, /目前沒有/);
  }
});

test("S14.1 full capacity and a lapsed qualification block booking and keep the promise", async t => {
  for (const [capacity, words] of [["exceeded", /原承諾仍保留/], ["unqualified", /請主管改派合格顧問/], ["unavailable", /暫時讀不到顧問排程/]]) {
    const ui = await openSchedule(t, schedule([duty({ capacity, open_slots: [], views: ["open", "blocked"], assignee_qualified: capacity !== "unqualified" })]));
    await click(ui.host, "義務 …000005");
    assert.match(ui.host.textContent, words);
    assert.equal(button(ui.host, "安排服務").disabled, true);
    assert.equal(ui.posts.length, 0);
  }
});

test("S14.1 a move needs a reason, and an unanswered invitation needs its receipt", async t => {
  const ui = await openSchedule(t, schedule([duty({ review_status: "scheduled", appointment_at: AT, views: ["open"] })]));
  await click(ui.host, "義務 …000005");
  await put(ui.host, "可約時段", SLOT);
  assert.equal(button(ui.host, "調整約定時間").disabled, true);
  await put(ui.host, "改期原因", "客戶未出席");
  await click(ui.host, "調整約定時間");
  assert.deepEqual(ui.posts[0].body, { action: "rescheduled", appointment_at: SLOT, reason: "客戶未出席" });
  assert.match(ui.host.textContent, /已結束/);
});

test("S14.1 a lost answer can only repeat the original booking", async t => {
  const ui = await openSchedule(t, schedule([duty()]), {
    post: (_sent, count) => { if (count === 1) throw new TypeError("network"); return { case_id: CASE }; },
  });
  await click(ui.host, "義務 …000005");
  await put(ui.host, "可約時段", SLOT);
  await click(ui.host, "安排服務");
  assert.match(ui.host.textContent, /結果未知/);
  assert.equal(button(ui.host, "安排服務").disabled, true);
  await click(ui.host, "沿用原請求確認結果");
  assert.equal(ui.posts.length, 2);
  assert.deepEqual(ui.posts[1], ui.posts[0]);
});

test("S14.1 a refused booking explains itself, and a reader without the right sees no controls", async t => {
  const ui = await openSchedule(t, schedule([duty()]), { post: () => problem(409, "annual_slot_unavailable") });
  await click(ui.host, "義務 …000005");
  await put(ui.host, "可約時段", SLOT);
  await click(ui.host, "安排服務");
  assert.match(ui.host.textContent, /這個時段已不可用/);
  const denied = await openSchedule(t, () => problem(403, "forbidden"));
  assert.match(denied.host.textContent, /目前無權查看履約日程/);
  const adviser = await openSchedule(t, schedule([duty()]), { identity: { key: "analyst", label: "顧問", roles: ["analyst"] } });
  await click(adviser.host, "義務 …000005");
  assert.equal(button(adviser.host, "安排服務"), undefined);
  assert.equal(button(adviser.host, "會員活動"), undefined);
});

// ---- S14.2 ----

test("S14.2 keeps the customer's words, the promise and both unresolved facts in view", async t => {
  const ui = caseScreen(serviceCase({}, {
    contract: { id: CONTRACT, state: "terminated", ended_at: AT }, refund: { id: id(11), state: "reconciliation_required" },
    payment: { id: id(12), state: "pending" }, progress: event("progress", { next_step: "等待財會回覆原筆結果", next_step_due_at: AT }),
    delivery: { id: id(13), state: "delivered", affected_at: AT, recovered_at: null },
    events: [event("started"), event("escalated", { target_queue: "finance", reason_code: "payment_outcome_inquiry" })],
  }));
  const text = (await mount(t, ui.element)).textContent;
  assert.match(text, /我的扣款失敗了，但卡片有紀錄/);
  assert.match(text, /等待財會回覆原筆結果/);
  assert.match(text, /契約已依有效日終止，退款仍待查/);
  assert.match(text, /結果待查，不可標為失敗或要求再付一次/);
  assert.match(text, /已送達，不代表已讀/);
  assert.match(text, /尚未確認恢復/);
  assert.match(text, /轉交至財會/);
});

test("S14.2 saving progress sends only what changed and never a closing", async t => {
  const ui = caseScreen(serviceCase());
  const host = await mount(t, ui.element);
  const form = host.querySelector('[data-draft="save_case_progress"]');
  await put(form, "note", "已核對原帳單與付款編號");
  await put(form, "next", "等待財會回覆");
  await put(form, "category", "complaint");
  assert.match(form.textContent, /需重新指派合資格承辦/);
  await click(form, "儲存處理");
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.posts[0].path, `/service-cases/${CASE}/progress`);
  assert.equal(ui.posts[0].etag, '"3"');
  assert.deepEqual(ui.posts[0].body, { note: "已核對原帳單與付款編號", next_step: "等待財會回覆", category: "complaint" });
});

test("S14.2 a case opened without its contract can be given the original contract and payment", async t => {
  const bare = serviceCase({ linked_contract_id: null }, { contract: null });
  const ui = caseScreen(bare, { get: {
    [`/service-cases/${CASE}`]: () => Response.json(bare, { headers: { ETag: '"3"', "X-Service-Closure-Block": "refund_ownership_mismatch" } }) } });
  const host = await mount(t, ui.element);
  assert.match(host.textContent, /請先在「儲存處理」補連原契約與原付款/);
  const form = host.querySelector('[data-draft="save_case_progress"]');
  await put(form, "contract", CONTRACT);
  await put(form, "payment", id(12));
  await put(form, "note", "已核對客戶的契約與原付款");
  await put(form, "next", "說明退款結果");
  await click(form, "儲存處理");
  assert.deepEqual(ui.posts[0].body, {
    note: "已核對客戶的契約與原付款", next_step: "說明退款結果", contract_id: CONTRACT, payment_id: id(12) });
  const linked = await mount(t, caseScreen(serviceCase()).element);
  assert.equal(linked.querySelector('[data-draft="save_case_progress"] [name="contract"]'), null);
});

test("S14.2 withdrawn research is named and never cited, and new advice goes to research", async t => {
  const item = serviceCase({
    category: "research_question", work_queue: "advisory", linked_publication_id: PUBLICATION,
    allowed_actions: ["draft_service_response", "request_case_research"],
  }, { research: {
    publication_id: PUBLICATION, state: "withdrawn", title: "合成研究", report_version_id: id(14), valid_until: AT,
    withdrawal_reason: "source_data_error", review_case_id: id(15), replacement_publication_id: null, request: null } });
  const ui = caseScreen(item);
  const host = await mount(t, ui.element);
  assert.match(host.textContent, /研究已撤回，不能用於新的回覆/);
  assert.match(host.textContent, /撤回原因 來源資料錯誤/);
  assert.equal(host.querySelector('[data-draft="draft_service_response"] [name="publication"]').value, "");
  const ask = host.querySelector('[data-draft="request_case_research"]');
  await put(ask, "question", "是否調整持股比重");
  await put(ask, "scope", "單一標的");
  await click(ask, "送研究確認");
  assert.deepEqual([ui.posts[0].path, ui.posts[0].body], [
    `/service-cases/${CASE}/research-requests`, { question: "是否調整持股比重", scope: "單一標的" }]);
});

test("S14.2 a question outside the contract is answered with its boundary before any sale", async t => {
  const ui = caseScreen(serviceCase({ category: "research_question", work_queue: "advisory", linked_contract_id: null }, { contract: null }));
  const text = (await mount(t, ui.element)).textContent;
  assert.match(text, /請先明確回覆可處理與超出的範圍/);
  assert.match(text, /不以升級作為處理原問題的條件/);
});

test("S14.2 a restricted matter shows only a neutral status, also after ordinary work on the case", async t => {
  const handoff = event("escalated", { target_queue: "compliance", restricted: true, reason_code: null });
  for (const events of [[event("started"), handoff], [event("started"), handoff, event("progress", { note: "已回覆客戶處理進度" })]]) {
    const text = (await mount(t, caseScreen(serviceCase({ state: "waiting_internal", handoff_queue: "compliance" }, { events })).element)).textContent;
    assert.match(text, /此事項由專責人員處理中/);
    assert.match(text, /請勿向客戶說明原因/);
    assert.match(text, /交接佇列 專責處理中/);
    assert.match(text, /轉交・專責處理中/);
    assert.doesNotMatch(text, /理由|法遵/);
  }
  // A complaint sent for independent review is ordinary work, and so is a later hand-over to finance.
  const review = event("escalated", { target_queue: "compliance", reason_code: "申訴需獨立檢視" });
  const complaint = await mount(t, caseScreen(serviceCase({ category: "complaint", handoff_queue: "compliance" }, { events: [review] })).element);
  assert.match(complaint.textContent, /交接佇列 獨立法遵／申訴/);
  assert.match(complaint.textContent, /轉交至獨立法遵／申訴・理由 申訴需獨立檢視/);
  const finance = event("escalated", { target_queue: "finance", reason_code: "查原付款" });
  const later = await mount(t, caseScreen(serviceCase({ handoff_queue: "finance" }, { events: [handoff, finance] })).element);
  assert.match(later.textContent, /交接佇列 財會/);
  assert.doesNotMatch(later.textContent, /此事項由專責人員處理中|法遵/);
});

test("S14.2 every fixed reason in the history is worded, and a typed reason is shown as written", async t => {
  const events = [
    event("returned", { reason_code: "missing_evidence" }), event("joined", { reason_code: "same_problem_confirmed" }),
    event("research_requested", { reason_code: "new_advice_requested" }), event("met", { reason_code: "service_provided" }),
    event("breached", { reason_code: "customer_no_response" }), event("reopened", { reason_code: "same_problem_recurred" }),
    event("escalated", { target_queue: "service_supervisor", reason_code: "needs_supervisor" }), event("assigned", { reason_code: "客戶指定原承辦" }),
  ];
  const text = (await mount(t, caseScreen(serviceCase({}, { events })).element)).textContent;
  assert.doesNotMatch(text, CODE);
  for (const line of ["退回補正・理由 缺少證據", "併入原案・理由 已核對為同一問題", "送研究確認・理由 客戶提出新的個別建議需求", "結案・理由 已提供服務",
    "逾期結案・理由 已送達，客戶無回覆（滿意度未知）", "重開・理由 同一問題再次發生", "轉交至客服主管・理由 需客服主管處理", "指派・理由 客戶指定原承辦"])
    assert.ok(text.includes(line), line);
});

test("S14.2 handoff and assignment preserve staff wording, including identifiers", async t => {
  const events = [
    event("assigned", { reason_code: "保留原承辦 A_team" }),
    event("escalated", { target_queue: "technical", reason_code: "查 login_provider_check" }),
  ];
  const host = await mount(t, caseScreen(serviceCase({ handoff_queue: "technical" }, { events })).element);
  assert.match(host.textContent, /指派・理由 保留原承辦 A_team/);
  assert.match(host.textContent, /轉交至資訊・理由 查 login_provider_check/);
});

test("S14.2 a possible duplicate is only joined after staff confirm the person and the problem", async t => {
  const related = [{ id: OLDER, case_number: "SC-OLDER", relation: "possible_duplicate", subject: "同一帳務問題", state: "assigned",
    intake_channel: "phone", created_at: "2026-12-20T02:00:00.000000Z" }];
  const ui = caseScreen(serviceCase({ allowed_actions: ["link_original_case"] }, { related_cases: related }));
  const host = await mount(t, ui.element);
  assert.equal(button(host, "併入這件原案").disabled, true);
  await act(async () => host.querySelector('[aria-label="相關案件"] input[type="checkbox"]').click());
  await click(host, "併入這件原案");
  assert.deepEqual([ui.posts[0].path, ui.posts[0].body], [
    `/service-cases/${CASE}/original-case`, { original_case_id: OLDER, reason_code: "same_problem_confirmed" }]);
});

test("S14.2 a case whose history did not load cannot be worked on from memory", async t => {
  const item = serviceCase();
  delete item.context;
  const host = await mount(t, caseScreen(item).element);
  assert.match(host.textContent, /原案脈絡未載入，無法確認原問題與前次承諾/);
  assert.equal(host.querySelector('[data-draft="save_case_progress"]'), null);
  const failed = caseScreen(serviceCase(), { get: { [`/service-cases/${CASE}/interactions`]: () => problem(503, "dependency_unavailable") } });
  const other = await mount(t, failed.element);
  assert.ok(button(other, "重新整理"));
});

test("S14.2 the queue and the case history are worded in Chinese, with every time in Taipei time", async t => {
  const list = await mount(t, queue(server({ get: { "/service-cases": page([serviceCase()]) } }).fetcher));
  assert.ok(list.querySelector("table").textContent.includes(taipei(AT)));
  assert.doesNotMatch(list.textContent, CODE);
  assert.deepEqual([...list.querySelectorAll("tbody td")].slice(1, 5).map(cell => cell.textContent), ["網站", `客戶 …${CUSTOMER.slice(-6)}`, "帳務", "一般"]);
  assert.doesNotMatch(list.textContent, RAW_TIME);

  const base = `/service-cases/${CASE}`;
  const step = (record_type, value) => ({ id: id(40), record_type, occurred_at: AT, channel: null, draft: null, approval: null, response: null, [record_type]: value });
  const host = await mount(t, caseScreen(serviceCase(), { get: {
    [`${base}/interactions`]: page([{ id: id(41), channel: "web", direction: "internal", occurred_at: AT, summary: "核對帳單" }]),
    [`${base}/responses`]: page([
      step("draft", { state: "drafted", allowed_actions: [] }), step("approval", { decision: "approve", approval_mode: "human_reviewed" }),
      step("response", { channel: "email", state: "delivered", sent_at: AT, delivered_at: SLOT }),
    ]),
  } }).element);
  await click(host, "案件歷程");
  assert.doesNotMatch(host.textContent, CODE);
  const text = host.textContent;
  for (const line of [`${CASE} · 已指派 · 優先 一般`, `網站 · 內部筆記 · ${taipei(AT)}`, `${taipei(AT)} · 回覆草稿`, "狀態：已起草，待覆核", `${taipei(AT)} · 草稿核定`,
    "核准 · 人工覆核", `${taipei(AT)} · 電子郵件回覆`, "送達狀態：已送達", "分類：帳務 · 優先：一般", "草稿狀態：已起草，待覆核", "已確認送達",
    `已送出 ${taipei(AT)}；已送達 ${taipei(SLOT)}`, `資料快照：${taipei(AT)}`]) assert.ok(text.includes(line), line);
  assert.doesNotMatch(text, RAW_TIME);
});

test("S14.2 losing the connection while reading explains itself and keeps what was typed", async t => {
  let down = false;
  const ui = caseScreen(serviceCase(), { get: { [`/service-cases/${CASE}/interactions`]: () => {
    if (down) throw new TypeError("Failed to fetch");
    return page([]);
  } } });
  const host = await mount(t, ui.element);
  await put(host, "note", "尚未送出的事實");
  down = true;
  await click(host, "重讀原案");
  assert.match(host.textContent, /原案未完整載入，無法確認原問題與前次承諾。未送出的內容仍會保留。/);
  assert.doesNotMatch(host.textContent, /Failed to fetch/);
  assert.equal(host.querySelector('[data-draft="save_case_progress"]'), null);
  down = false;
  await click(host, "重新整理");
  assert.equal(host.querySelector('[data-draft="save_case_progress"] [name="note"]').value, "尚未送出的事實");
  assert.equal(ui.posts.length, 0);
});

// ---- S14.3 ----

test("S14.3 each unfinished item names its owner and keeps closing disabled", async t => {
  for (const [block, words] of [
    ["payment_outcome_pending", /勿請客戶再付一次/], ["refund_outcome_pending", /仍待退款結果/], ["technical_result_pending", /仍待技術結果/],
    ["research_pending", /正式研究發布並說明後才能結案/], ["returned_work_pending", /請先補正缺漏/],
  ]) {
    const base = serviceCase({ allowed_actions: [] });
    const host = await mount(t, caseScreen(base, { get: {
      [`/service-cases/${CASE}`]: () => Response.json(base, { headers: { ETag: '"3"', "X-Service-Closure-Block": block } }) } }).element);
    assert.match(host.textContent, words);
    assert.doesNotMatch(host.textContent, CODE);
    assert.ok(host.querySelector(".m13-resolution").disabled);
  }
});

test("S14.3 a reviewer returns the case with a named gap and the handler sees it", async t => {
  const ui = caseScreen(serviceCase({ allowed_actions: ["return_service_case"] }, {
    events: [event("started"), event("returned", { reason_code: "missing_customer_answer", note: "尚未回答客戶原問題" })] }));
  const host = await mount(t, ui.element);
  assert.match(host.textContent, /退回補正/);
  assert.match(host.textContent, /尚未回答客戶原問題/);
  const form = host.querySelector('[data-draft="return_service_case"]');
  await put(form, "missing", "缺少付款查詢結果");
  await click(form, "退回承辦補正");
  assert.deepEqual(ui.posts[0].body, { reason_code: "missing_customer_answer", note: "缺少付款查詢結果" });
});

test("S14.3 time comes from the call record, and a difference needs a reason", async t => {
  const sessions = [{ source_id: "call-1", performed_by: ADVISER, occurred_at: AT, minutes: 18, recorded: false }];
  const ui = caseScreen(serviceCase({ allowed_actions: ["record_service_fulfillment"] }, { work_sessions: sessions }));
  const host = await mount(t, ui.element);
  const form = host.querySelector('[data-draft="record_service_fulfillment"]');
  await put(form, "source", "call-1");
  assert.equal(form.elements.namedItem("minutes").value, "18");
  assert.equal(form.elements.namedItem("correction"), null);
  await put(form, "minutes", "15");
  await put(form, "correction", "扣除等待轉接");
  await put(form, "summary", "合成行政處理");
  await click(form, "記錄實際履約");
  assert.deepEqual(ui.posts[0].body, {
    occurred_at: AT, minutes_spent: 15, outcome: "request_addressed", outcome_summary: "合成行政處理",
    publication_id: null, contract_service_id: null, work_source_id: "call-1", time_correction_reason: "扣除等待轉接",
  });
});

const CORRECT = ["correct_fulfillment_time"];
const work = (n, extra = {}) => ({ id: id(n), contract_id: null, contract_service_id: null, performed_by: ADVISER, occurred_at: AT,
  minutes_spent: 18, outcome: "request_addressed", outcome_summary: "合成行政處理", publication_id: null, report_version_id: null,
  source_minutes: null, correction_reason: null, corrects_id: null, superseded_by: null, allowed_actions: [], ...extra });
const corrections = host => [...host.querySelectorAll('[data-draft^="correct:"]')].map(form => form.dataset.draft);

test("S14.3 a corrected entry keeps the first value and only the current one can be corrected", async t => {
  const rows = [work(20, { superseded_by: id(21) }),
    work(21, { minutes_spent: 15, source_minutes: 18, correction_reason: "扣除等待", corrects_id: id(20), allowed_actions: CORRECT })];
  // The case never lists this permission. The server gives it per entry.
  const ui = caseScreen(serviceCase({ allowed_actions: [] }), { get: { [`/service-cases/${CASE}/fulfillments`]: () => page(rows) },
    post: () => { rows[1] = { ...rows[1], superseded_by: id(22), allowed_actions: [] };
      rows.push(work(22, { minutes_spent: 12, source_minutes: 18, correction_reason: "再次核對", corrects_id: id(21), allowed_actions: CORRECT })); } });
  const host = await mount(t, ui.element);
  assert.match(host.textContent, /已由校正後紀錄取代，不計入成本/);
  assert.match(host.textContent, /來源紀錄 18 分鐘・校正理由：扣除等待/);
  assert.deepEqual(corrections(host), [`correct:${id(21)}`]);
  const form = host.querySelector('[data-draft^="correct:"]');
  await put(form, "minutes", "12");
  await put(form, "reason", "再次核對");
  await click(form, "送出校正");
  assert.deepEqual([ui.posts[0].path, ui.posts[0].body], [
    `/service-cases/${CASE}/fulfillments/${id(21)}/corrections`, { minutes_spent: 12, reason: "再次核對" }]);
  assert.match(host.textContent, /作業已記錄/);
  assert.deepEqual(corrections(host), [`correct:${id(22)}`]);
});

test("S14.3 work by two people offers a correction only on the reader's own entry", async t => {
  const read = rows => mount(t, caseScreen(serviceCase({ allowed_actions: ["record_service_fulfillment", "correct_fulfillment_time"] }), {
    get: { [`/service-cases/${CASE}/fulfillments`]: page(rows) } }).element);
  const own = await read([work(20, { performed_by: OLDER }), work(21, { allowed_actions: CORRECT })]);
  assert.deepEqual(corrections(own), [`correct:${id(21)}`]);
  // A permission named on the case itself says nothing about whose entry it is.
  const others = await read([work(20, { performed_by: OLDER }), work(21, { performed_by: OLDER })]);
  assert.deepEqual(corrections(others), []);
  assert.doesNotMatch(others.textContent, /校正工時/);
  const unread = await read([work(20, { allowed_actions: undefined })]);
  assert.match(unread.textContent, /無法確認操作權限/);
});

for (const [name, now, allowed] of [
  ["the entry is still theirs to correct", [work(20, { performed_by: OLDER }), work(21, { allowed_actions: CORRECT })], true],
  ["another entry is theirs but this one no longer is", [work(20, { allowed_actions: CORRECT }), work(21)], false],
  ["the entry is no longer listed", [work(20, { allowed_actions: CORRECT })], false],
]) {
  test(`S14.3 a correction with an unknown result is repeated only while ${name}`, async t => {
    let rows = [work(20, { performed_by: OLDER }), work(21, { allowed_actions: CORRECT })];
    const ui = caseScreen(serviceCase({ allowed_actions: CORRECT }), {
      get: { [`/service-cases/${CASE}/fulfillments`]: () => page(rows) },
      post: (_, count) => { if (count === 1) throw new TypeError("Failed to fetch"); } });
    const host = await mount(t, ui.element);
    const form = host.querySelector('[data-draft^="correct:"]');
    await put(form, "minutes", "12");
    await put(form, "reason", "再次核對");
    await click(form, "送出校正");
    assert.match(host.textContent, /校正工時（原案 v3）結果尚未確認/);
    rows = now;
    await click(host, "重讀原案件");
    if (allowed) {
      await click(host, "重送原請求");
      assert.deepEqual(ui.posts[1], ui.posts[0]);
      assert.match(host.textContent, /作業已記錄/);
      // What was sent is no longer an unsent draft.
      assert.equal(host.querySelector('[data-draft^="correct:"] [name="reason"]').value, "");
    } else {
      assert.match(host.textContent, /無法確認原履約紀錄或校正權限/);
      assert.equal(button(host, "重送原請求"), undefined);
      assert.equal(ui.posts.length, 1);
    }
  });
}

test("S14.3 administrative time recorded before the contract was linked is shown, and another contract's is not", async t => {
  const entry = extra => ({ fulfillment_id: id(20), version: 1, contract_id: null, contract_service_id: null, entitlement_id: null,
    performed_by: ADVISER, occurred_at: AT, recorded_at: AT, minutes_spent: 30, rate: null, labor: null, allocations: [], ...extra });
  const read = async (item, extra) => {
    const host = await mount(t, caseScreen(serviceCase(item), { get: { [`/service-cases/${CASE}/costs`]: {
      case_id: CASE, customer_id: CUSTOMER, method: "weighted_largest_remainder_v1", finance_version: 1, currency: "TWD", status: "unknown",
      gaps: ["missing_approved_rate"], budget: null, estimate: null, total: null, revision: "ab".repeat(32), items: [entry(extra)] } } }).element);
    await click(host, "查看成本明細");
    return host.querySelector('[aria-label="原案成本"]').textContent;
  };
  const advisory = { category: "research_question", work_queue: "advisory" };
  assert.match(await read({}, {}), /行政客服投入・契約 未連結・不使用契約服務次數/);
  assert.match(await read({}, { contract_id: CONTRACT }), new RegExp(`行政客服投入・契約 ${CONTRACT}`));
  assert.match(await read({ linked_contract_id: null }, {}), /契約 未連結/);
  // The same work stays part of the case after it was reclassified as a professional question.
  assert.match(await read(advisory, {}), /契約 未連結/);
  const line = { contract_service_id: id(31), entitlement_id: id(32) };
  for (const [item, extra] of [
    [{}, { contract_id: id(30) }], [{ linked_contract_id: null }, { contract_id: CONTRACT }],
    [advisory, line], [{ ...advisory, linked_contract_id: null }, line], [{}, { entitlement_id: id(32) }],
    [advisory, { ...line, contract_id: id(30) }],
  ]) assert.match(await read(item, extra), /無法核對原案成本證據/, JSON.stringify(extra));
});

test("S14.3 an unsettled activity is shown as an estimate, never as the actual cost", async t => {
  const costs = {
    case_id: CASE, customer_id: CUSTOMER, method: "weighted_largest_remainder_v1", finance_version: 1, currency: "TWD", status: "estimated",
    gaps: ["incomplete_finance_evidence", "incomplete_allocation"], budget: "900", estimate: "1160", total: null, revision: "ab".repeat(32),
    items: [{ fulfillment_id: id(20), version: 1, contract_id: CONTRACT, contract_service_id: null, entitlement_id: null, performed_by: ADVISER,
      occurred_at: AT, recorded_at: AT, minutes_spent: 30, rate: null, labor: null, allocations: [] }],
  };
  const host = await mount(t, caseScreen(serviceCase(), { get: { [`/service-cases/${CASE}/costs`]: costs } }).element);
  await click(host, "查看成本明細");
  const text = host.querySelector('[aria-label="原案成本"]').textContent;
  assert.doesNotMatch(text, CODE);
  assert.match(text, /分攤方式 加權最大餘數法/);
  assert.match(text, /暫估成本 1160 TWD（費用未結，非實際成本）/);
  assert.match(text, /預算 900・含人工暫估 1160・\s*實際 未結/);
  assert.doesNotMatch(text, /實際成本 /);
  assert.ok(text.includes(`履約 ${taipei(AT)}・登錄 ${taipei(AT)}`));
  assert.doesNotMatch(text, RAW_TIME);
});

// ---- UC-14-E ----

test("UC-14-E attendance and willingness are recorded apart, and unknown is never counted as present", async t => {
  const activity = {
    id: ACTIVITY, version: 2, allowed_actions: ["record_activity_attendance", "cancel_service_activity"], state: "planned", title: "合成說明會",
    scheduled_at: AT, publication_id: PUBLICATION, budget: { amount: "3000", currency: "TWD" }, cancel_reason: null,
    attended_count: 0, absent_count: 0, unknown_count: 1,
    participants: [{ customer_id: CUSTOMER, contract_id: CONTRACT, attendance: "unknown", follow_up: "unknown", contact_consent_id: null, revisions: [] }],
  };
  const api = server({ get: { "/service-cases": page([]), "/service-activities": page([activity]) } });
  const host = await mount(t, queue(api.fetcher));
  await click(host, "會員活動");
  await click(host, "合成說明會");
  const panel = host.querySelector('[aria-label="選中活動"]');
  assert.match(panel.textContent, /一律為未知/);
  assert.match(panel.textContent, /不派銷售案/);
  await put(panel, "attendance", "attended");
  await put(panel, "後續聯絡意願", "granted");
  await put(panel, "consent", id(30));
  await put(panel, "evidence", id(31));
  await put(panel, "reason", "依現場簽到");
  await click(panel, "登錄本次紀錄");
  assert.deepEqual([api.posts[0].path, api.posts[0].etag, api.posts[0].body], [`/service-activities/${ACTIVITY}/attendance`, '"2"', {
    customer_id: CUSTOMER, attendance: "attended", follow_up: "granted", evidence_asset_id: id(31), reason: "依現場簽到", contact_consent_id: id(30) }]);
});

test("UC-14-E follow-up opens only for a consenting attendee and replays the same intake", async t => {
  const person = { customer_id: CUSTOMER, contract_id: CONTRACT, attendance: "attended", follow_up: "granted", contact_consent_id: id(30), revisions: [] };
  const activity = { id: ACTIVITY, version: 2, allowed_actions: [], state: "planned", title: "會員說明會", scheduled_at: AT,
    publication_id: PUBLICATION, budget: { amount: "3000", currency: "TWD" }, participants: [person] };
  async function open(row, identity = AGENT) {
    const api = server({ get: { "/service-cases": page([]), "/service-activities": page([row]) },
      post: (_, n) => {
        if (n === 1) throw new TypeError("lost");
        return Response.json(serviceCase(), { status: 201, headers: { ETag: '"1"' } });
      } });
    const host = await mount(t, queue(api.fetcher, identity));
    await click(host, "會員活動");
    await click(host, row.title);
    return { host, posts: api.posts };
  }
  const label = "受理活動後聯絡";
  for (const diff of [{ attendance: "unknown" }, { attendance: "absent" }, { follow_up: "declined" }, { contact_consent_id: null }]) {
    assert.equal(button((await open({ ...activity, participants: [{ ...person, ...diff }] })).host, label), undefined);
  }
  assert.equal(button((await open({ ...activity, state: "cancelled" })).host, label), undefined);
  assert.equal(button((await open(activity, { roles: ["service_supervisor"] })).host, label), undefined);
  const { host, posts } = await open(activity);
  await click(host, label);
  assert.equal(posts.length, 0);
  const form = host.querySelector('[aria-label="選中活動"] details[open] form');
  await put(form, "subject", "諮詢活動");
  await put(form, "description", "希望補充說明");
  await click(form, "建立案件");
  assert.equal(posts[0].path, "/service-cases");
  const { customer_id, activity_id, contact_consent_id, service_origin } = posts[0].body;
  assert.deepEqual([customer_id, activity_id, contact_consent_id, service_origin], [CUSTOMER, ACTIVITY, id(30), "consented_event_followup"]);
  assert.ok(posts[0].key);
  await click(form, "重送原請求");
  assert.deepEqual(posts, [posts[0], posts[0]]);
  assert.equal(window.location.hash, "#/support/" + CASE);
});

for (const [code, reason] of Object.entries({
  contract_reference_mismatch: "契約不屬於本案客戶", payment_reference_mismatch: "付款不屬於本案客戶",
  original_case_ended: "原案已結案", original_case_mismatch: "原案與本案", maker_checker_violation: "獨立覆核",
  approval_expired: "核准已過期", approval_mismatch: "核准內容", channel_binding_not_verified: "通路尚未驗證",
  new_investment_judgment_blocked: "新的投資判斷", research_already_requested: "已提出研究需求",
  work_time_already_recorded: "工時已登錄", refund_outcome_pending: "退款結果尚未確認",
  case_assignee_not_eligible: "承辦顧問資格不符", evidence_not_found: "找不到這份證據",
  publication_not_usable: "研究已撤回、更正", future_code: "作業遭拒",
})) test("S14.2 refusal " + code, async t => {
  let withdrawn = false;
  const dispatch = code === "publication_not_usable";
  const item = () => serviceCase({ linked_publication_id: PUBLICATION,
    allowed_actions: [dispatch ? "send_service_response" : "save_case_progress"] }, { research: {
    publication_id: PUBLICATION, state: withdrawn ? "withdrawn" : "published", title: "合成研究", report_version_id: id(14) } });
  const approval = { id: id(35), draft_id: id(36), decision: "approve", draft_content_sha256: "a".repeat(64),
    approval_mode: "human_reviewed", template_version: "manual", valid_until: "2099-12-31T00:00:00Z" };
  const status = ["maker_checker_violation", "new_investment_judgment_blocked", "case_assignee_not_eligible"].includes(code)
    ? 403 : ["channel_binding_not_verified", "evidence_not_found"].includes(code) ? 422 : 409;
  const ui = caseScreen(item, {
    get: dispatch ? { [`/service-cases/${CASE}/responses`]: page([{ id: approval.id, record_type: "approval", approval }]) } : {},
    post: () => { withdrawn = true; return problem(status, code); },
  });
  const host = await mount(t, ui.element);
  if (dispatch) {
    await put(host, "binding", id(37));
    await click(host, "排程已核准回覆");
    assert.equal(ui.posts[0].path, `/service-cases/${CASE}/responses`);
    assert.deepEqual(ui.posts[0].body.publication_reference_ids, [PUBLICATION]);
  } else {
    const form = host.querySelector('[data-draft="save_case_progress"]');
    await put(form, "note", "核對原始資料");
    await put(form, "next", "等待回覆");
    await click(form, "儲存處理");
  }
  assert.ok(host.textContent.includes(reason), reason);
  assert.doesNotMatch(host.textContent, /請重試|synthetic detail/);
  if (code === "publication_not_usable") {
    assert.ok(host.querySelector('[data-state="research-unusable"]').textContent.includes(PUBLICATION));
  }
});
