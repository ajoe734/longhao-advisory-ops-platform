// S05.1 and S05.2 mounted in jsdom from the product build. Only fetch is synthetic.
import assert from "node:assert/strict";
import test from "node:test";
import { spawnSync } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const nodeRequire = createRequire(new URL("package.json", admin));
const { JSDOM } = nodeRequire("jsdom");
const { build } = nodeRequire("vite");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
test.after(() => window.close());
const { act, createElement } = nodeRequire("react");
const { createRoot } = nodeRequire("react-dom/client");

const adminRoot = fileURLToPath(admin);
const outDir = await mkdtemp(join(adminRoot, "node_modules/.decision-repair-test-"));
test.after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root: adminRoot, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { inbox: "src/features/decision/DecisionInbox.tsx", drafts: "src/shell/drafts.ts" },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { DecisionInbox } = nodeRequire(join(outDir, "inbox.cjs"));
const { Drafts } = nodeRequire(join(outDir, "drafts.cjs"));

const uid = (n) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const ID = uid(4);
const instrument = { market: "TWSE", instrument_code: "2330" };
const portfolio = { kind: "model", portfolio_ref: "MODEL-SYN-01", agent_ref: "AGENT-SYN", owner_ref: "COMPANY-SYN", pool_ref: "POOL-SYN" };
const event = {
  event_id: uid(1), event_version: 1, payload_sha256: "a".repeat(64), portfolio, instrument, decision_type: "increase",
  rationale: "合成理由", data_at: "2026-12-12T02:00:00Z", decided_at: "2026-12-12T02:05:00Z", executed_at: null, research_at: null,
  before: [{ instrument, weight_pct: "10" }], after: [{ instrument, weight_pct: "12" }],
  evidence: [{ asset_id: uid(3), sha256: "b".repeat(64) }],
};
const change = { instrument, before_pct: "10", after_pct: "12", delta_pct: "2" };
const summary = (overrides = {}) => ({
  id: ID, event_id: event.event_id, event_version: 1, portfolio, instrument, state: "received", decision_type: "increase",
  data_at: event.data_at, decided_at: event.decided_at, received_at: "2026-12-12T02:06:00Z", primary_change: change,
  linked_report_version_id: null, review_case_id: null, conflict_pending: false, source_block: null,
  owner_actor_id: null, assigned_analyst_id: null, due_at: null, next_step: "take", ...overrides,
});
const detail = (overrides = {}) => ({
  id: ID, version: 1, state: "opened", event, changes: [change], received_at: "2026-12-12T02:06:00Z",
  event_received_at: "2026-12-12T02:06:00Z", owner_actor_id: uid(7), review_case_id: null, assigned_analyst_id: null,
  eligible_analysts: [], allowed_actions: [], linked_research: null, formal_research: [], member_binding: null,
  conflicts: [], conflict_pending: false, timeline: [], source_block: null, source_history: [], next_step: "select_research",
  deadline: null, evidence_requests: [], superseded_versions: [], anomalies: [], ...overrides,
});
const conflict = (overrides = {}) => ({
  payload_sha256: "c".repeat(64), event_version: 2, received_at: "2026-12-12T03:00:00Z", resolved_at: null, resolution: null,
  resolution_reason: null, resolved_by: null, query_state: "confirmed", query_reason: "DECISION_SOURCE_CONFIRMED",
  authority_sha256: "c".repeat(64), source_time: "2026-12-12T02:59:00Z", queried_at: "2026-12-12T03:00:00Z",
  changed_fields: ["event_version", "rationale"], conflicting_rationale: "來源新版理由", ...overrides,
});
const sourceStatus = (overrides = {}) => ({
  decision_case_id: ID, case_version: 1, checked_at: "2026-12-12T04:00:00Z",
  source: { state: "current", reason_code: null, source_time: null, source_version: null },
  evidence: [{ asset_id: uid(3), sha256: "b".repeat(64), state: "available" }], receipt_count: 1,
  receipts: [{ received_at: "2026-12-12T02:06:00Z", payload_sha256: event.payload_sha256, kind: "original" }],
  impact: { state: "none", unsigned_reports: 1, signed_reports: 0, publications: [] }, excluded_research: [], ...overrides,
});
const page = (items, overrides = {}) => ({
  items, next_after_id: null, counts: { pending: items.length, needs_evidence: 0, returned: 0, quarantined: 0 },
  source_quarantine: [], ...overrides,
});
const refusal = (status, code, text) => Response.json(
  { type: "about:blank", title: code, status, code, detail: text, correlation_id: "corr-9" }, { status });

// A small synthetic server. Each test changes what it answers next.
function server(state) {
  const calls = [];
  const fetcher = async (url, options = {}) => {
    calls.push({ url, method: options.method ?? "GET", headers: options.headers, body: options.body && JSON.parse(options.body) });
    if (options.method === "POST") return state.post();
    if (url.endsWith("/source-status")) return state.status instanceof Function ? state.status() : Response.json(state.status ?? sourceStatus());
    if (url.includes("decision-cases?")) return state.list instanceof Function ? state.list(url) : Response.json(state.list ?? page([summary()]));
    return state.detail instanceof Function ? state.detail()
      : Response.json(state.detail, { headers: { ETag: `"${state.detail.version}"` } });
  };
  return { fetcher, calls, posts: () => calls.filter((call) => call.method === "POST") };
}
const text = () => document.body.textContent;
const button = (label) => [...document.querySelectorAll("button")].find((item) => item.textContent.startsWith(label));
const click = async (label) => {
  const target = button(label);
  assert.ok(target && !target.matches(":disabled"), "可操作的按鈕 " + label);
  await act(async () => target.click());
};
const field = (label, index = 0) => {
  const found = [...document.querySelectorAll("label")].filter((item) => item.textContent.startsWith(label))[index];
  assert.ok(found, "找不到欄位 " + label);
  return found.querySelector("select, textarea, input");
};
async function fill(target, value) {
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(target), "value").set.call(target, value);
  const type = target.tagName === "SELECT" ? "change" : "input";
  await act(async () => target.dispatchEvent(new window.Event(type, { bubbles: true })));
}
const options = (label) => [...field(label).options].map((item) => item.value).filter(Boolean);
async function show(t, api, { initialCase, drafts = new Map() } = {}) {
  const root = createRoot(document.querySelector("main"));
  let mounted = true;
  const close = async () => { if (mounted) { mounted = false; await act(async () => root.unmount()); } };
  t.after(close);
  await act(async () => root.render(createElement(Drafts.Provider, { value: drafts },
    createElement(DecisionInbox, { fetcher: api.fetcher, initialCase, canReadCandidates: true }))));
  return { close, drafts };
}
// Leaving a draft and confirming an impact both ask. The default keeps the draft.
window.confirm = () => true;
function answers(reply) {
  const asked = [];
  window.confirm = (message) => { asked.push(message); return reply; };
  return asked;
}

test("S05.1 lists clocks, company, owner, deadline and the next step of each event", async (t) => {
  const due = "2026-12-20T02:00:00Z";
  await show(t, server({ list: page([
    summary({ conflict_pending: true, next_step: "resolve_conflict", owner_actor_id: uid(7), due_at: due }),
    summary({ id: uid(5), event_id: uid(6) }),
  ]) }));
  const [stopped, fresh] = [...document.querySelectorAll("tbody tr")].map((row) => row.textContent);
  for (const part of ["來源 v1", "COMPANY-SYN", "10% → 12%", "資料 ", "決策 ", "收件 ", uid(7), "來源衝突", "研究主管處置來源衝突"]) {
    assert.ok(stopped.includes(part), part);
  }
  assert.doesNotMatch(stopped, /待核定/);
  assert.match(fresh, /未分派.*依核定時限（待核定）.*待接案.*分析師接手並檢視研究/);
});

test("S05.1 keeps an empty queue and a failed read apart, and marks old rows as old", async (t) => {
  const state = { list: page([]) };
  const api = server(state);
  await show(t, api);
  assert.equal(document.querySelector("[data-state]").dataset.state, "empty");
  state.list = page([summary()]);
  await click("清除篩選");
  assert.ok(button(event.event_id));
  state.list = () => refusal(503, "UNAVAILABLE", "服務暫停");
  await click("重新整理");
  const failed = document.querySelector('[data-state="failed"]');
  assert.match(failed.textContent, /不代表沒有待辦.*corr-9.*舊資料・最後成功載入/);
  assert.ok(failed.querySelector("[inert]").textContent.includes(event.event_id));
  assert.equal(document.querySelector('[data-state="empty"]'), null);
  state.list = () => refusal(403, "DECISION_ACCESS_DENIED", "需要有效研究職務");
  await click("重新載入");
  assert.match(document.querySelector('[data-state="denied"]').textContent, /需要有效研究職務/);
  assert.ok(!text().includes(event.event_id), "a denial shows no earlier rows");
});

test("S05.1 shows a source refused before any case exists and who has to correct it", async (t) => {
  await show(t, server({ list: page([], { source_quarantine: [{
    event_id: uid(8), event_version: 1, portfolio_kind: "model", payload_sha256: "d".repeat(64),
    reason_code: "DECISION_SOURCE_SCOPE", received_at: "2026-12-12T02:06:00Z", resolved_at: null, source_time: null, correlation_id: "corr-1",
    system_classes: ["entity_mismatch"],
  }] }) }));
  assert.match(text(), /來源權責人修正.*來源尚未上架或投資公司不符 · 異常分類 法人或來源身分不符 · 模型組合 · .*待來源查核/);
});

test("leaving and returning keeps the filter and an unsent draft, and a newer version is compared", async (t) => {
  const state = { detail: detail({ allowed_actions: ["supplement"] }) };
  const api = server(state);
  const asked = answers(true);
  const first = await show(t, api);
  await fill(field("搜尋事件"), "2330");
  await click("搜尋");
  await click(event.event_id);
  await fill(field("選擇操作"), "supplement");
  await fill(field("操作原因"), "未送出的理由");
  await first.close();
  assert.equal(asked.length, 1);

  state.detail = detail({ version: 3, allowed_actions: ["supplement"] });
  await show(t, api, { drafts: first.drafts });
  assert.equal(field("搜尋事件").value, "2330");
  assert.ok(api.calls.filter((call) => call.url.includes("decision-cases?")).at(-1).url.includes("q=2330"));
  await click(event.event_id);
  assert.equal(field("操作原因").value, "未送出的理由");
  assert.match(text(), /案件已從 v1 更新到 v3/);
  assert.deepEqual(api.posts(), []);
});

test("S05.2 asks for named items and a reply time, never just a note", async (t) => {
  const state = { detail: detail({ allowed_actions: ["request_evidence"] }) };
  const api = server(state);
  await show(t, api, { initialCase: ID });
  await fill(field("選擇操作"), "request_evidence");
  await fill(field("操作原因"), "請補件");
  assert.ok(button("確認送出").disabled, "a reason alone is not a request");
  await fill(field("缺少的欄位"), "risks");
  await fill(field("資料期"), "2026-11");
  await fill(field("要求回覆時間"), "2020-01-01T09:00");
  assert.match(text(), /時間必須晚於現在/);
  assert.ok(button("確認送出").disabled);
  await fill(field("要求回覆時間"), "2099-01-01T09:00");
  await click("新增補充項目");
  assert.ok(button("確認送出").disabled, "every listed item names its field");
  await fill(field("缺少的欄位", 1), "evidence");
  const asked = { items: [
    { field: "risks", data_period: "2026-11", reference: null, note: null },
    { field: "evidence", data_period: null, reference: null, note: null },
  ], due_at: "2099-01-01T01:00:00Z", reason: "請補件", requested_at: "2026-12-12T05:00:00Z", requested_by: uid(7), resolved_at: null };
  state.post = () => {
    state.detail = detail({ version: 2, state: "needs_evidence", next_step: "await_source", evidence_requests: [asked] });
    return Response.json(state.detail);
  };
  await click("確認送出");
  assert.deepEqual(api.posts()[0].body, {
    action: "request_evidence", reason: "請補件", due_at: "2099-01-01T01:00:00.000Z",
    items: [{ field: "risks", data_period: "2026-11" }, { field: "evidence" }],
  });
  assert.match(document.querySelector('[data-state="returned"]').textContent, /風險說明，資料期 2026-11；來源附件.*平台不代填原始內容.*要求回覆時間/);
});

test("S05.2 adopts only a confirmed version, after the impact is shown and accepted", async (t) => {
  const refused = conflict({ payload_sha256: "e".repeat(64), event_version: 3, query_state: "not_found", authority_sha256: null });
  const state = {
    detail: detail({ version: 5, conflict_pending: true, next_step: "resolve_conflict", conflicts: [conflict(), refused],
      allowed_actions: ["query_source", "retain_original", "adopt_version", "decline", "set_deadline"] }),
    status: sourceStatus({ impact: { state: "affected", unsigned_reports: 0, signed_reports: 1, publications: [{
      publication_id: uid(20), report_version_id: uid(21), state: "published", recipient_count: 8,
      event_sha256: event.payload_sha256, published_at: "2026-12-12T03:30:00Z",
    }] } }),
  };
  const api = server(state);
  await show(t, api, { initialCase: ID });
  assert.match(text(), /來源已明確回覆查無此版本.*不可自行建立來源事件/);
  assert.deepEqual(options("選擇操作"), ["retain_original", "adopt_version", "decline", "set_deadline"]);
  await fill(field("選擇操作"), "adopt_version");
  await fill(field("操作原因"), "已核驗第 2 版");
  let asked = answers(false);
  await click("確認送出");
  assert.match(asked[0], /v1 改採 v2[\s\S]*舊版保留[\s\S]*已對客發布 1 件，受眾合計 8 位/);
  assert.deepEqual(api.posts(), [], "cancelling sends nothing");

  asked = answers(true);
  state.post = () => {
    state.detail = detail({ version: 6, event: { ...event, event_version: 2, payload_sha256: "c".repeat(64), rationale: "來源新版理由" },
      conflicts: [conflict({ resolved_at: "2026-12-12T05:00:00Z", resolution: "adopted", resolution_reason: "已核驗第 2 版",
        resolved_by: uid(9), changed_fields: [], conflicting_rationale: null })],
      superseded_versions: [{ event, changes: [change], received_at: "2026-12-12T02:06:00Z", replaced_at: "2026-12-12T05:00:00Z",
        replaced_by: uid(9), reason: "已核驗第 2 版", linked_research: null }] });
    return Response.json(state.detail);
  };
  await click("確認送出");
  const [sent] = api.posts();
  assert.deepEqual(sent.body, { action: "adopt_version", reason: "已核驗第 2 版", target_payload_sha256: "c".repeat(64) });
  assert.equal(sent.headers["If-Match"], '"5"');
  assert.match(text(), /目前採用 v2.*採用新版 v2 · 決定人 .*已核驗第 2 版.*被取代的版本 v1.*合成理由/);
  assert.match(text(), /依據已被取代的來源版本/);
});

test("S05.2 shows the system's classes and lets a person add another without deciding anything", async (t) => {
  const second = conflict({ payload_sha256: "e".repeat(64), event_version: 3 });
  const added = { anomaly_class: "time_reversed", reason: "附件日期晚於決策", recorded_by: uid(9), recorded_at: "2026-12-12T05:00:00Z" };
  const anomalies = [
    { target_payload_sha256: "c".repeat(64), open: true, system_classes: ["content_conflict"], added: [] },
    { target_payload_sha256: "e".repeat(64), open: true, system_classes: ["content_conflict", "entity_mismatch"], added: [] },
    { target_payload_sha256: null, open: true, system_classes: ["missing_field"], added: [] },
  ];
  const blocked = { version: 5, conflict_pending: true, next_step: "resolve_conflict", conflicts: [conflict(), second],
    allowed_actions: ["retain_original", "classify_anomaly"] };
  const state = { detail: detail({ ...blocked, anomalies }) };
  const api = server(state);
  await show(t, api, { initialCase: ID });
  const shown = () => document.querySelector('[aria-label="異常分類"]').textContent;
  assert.match(shown(), /重送版本 v2.*系統分類：同編號異內容.*重送版本 v3.*同編號異內容、法人或來源身分不符.*本案來源系統分類：缺欄或缺件/);

  await fill(field("選擇操作"), "classify_anomaly");
  await fill(field("操作原因"), "附件日期晚於決策");
  assert.deepEqual(options("補充分類"), [], "the anomaly is chosen first");
  await fill(field("分類對象"), "e".repeat(64));
  assert.deepEqual(options("補充分類"), ["missing_field", "time_reversed"], "nothing already listed, and never a content conflict");
  await fill(field("補充分類"), "missing_field");
  await fill(field("分類對象"), "case");
  assert.equal(field("補充分類").value, "", "another anomaly needs its own choice");
  assert.ok(button("確認送出").disabled);
  await fill(field("補充分類"), "time_reversed");
  state.post = () => refusal(503, "DECISION_PERSISTENCE_UNAVAILABLE", "未完成");
  await click("確認送出");
  await click("查看原筆目前狀態");
  state.post = () => {
    state.detail = detail({ ...blocked, version: 6, anomalies: [...anomalies.slice(0, 2), { ...anomalies[2], added: [added] }] });
    return Response.json(state.detail);
  };
  await click("重送原操作");
  const [lost, replay] = api.posts();
  assert.deepEqual(replay.body, { action: "classify_anomaly", reason: "附件日期晚於決策", anomaly_class: "time_reversed" });
  assert.deepEqual([replay.body, replay.headers["Idempotency-Key"]], [lost.body, lost.headers["Idempotency-Key"]]);
  assert.match(shown(), /本案來源系統分類：缺欄或缺件承辦補充：時間倒置 · .*附件日期晚於決策/);
  assert.match(text(), /已補充異常分類，案件仍維持原來的阻擋與處置步驟/);

  await fill(field("選擇操作"), "classify_anomaly");
  await fill(field("操作原因"), "身分不同");
  await fill(field("分類對象"), "c".repeat(64));
  await fill(field("補充分類"), "entity_mismatch");
  await click("確認送出");
  assert.deepEqual(api.posts()[2].body, {
    action: "classify_anomaly", reason: "身分不同", anomaly_class: "entity_mismatch", target_payload_sha256: "c".repeat(64),
  });
});

test("S05.2 shows an unanswered query as unknown and asks about the same event only once", async (t) => {
  const waiting = conflict({ query_state: null, query_reason: "DECISION_SOURCE_QUERY_UNKNOWN", authority_sha256: null, source_time: null });
  const state = { detail: detail({ version: 2, state: "handed_off", conflict_pending: true, next_step: "query_source", conflicts: [waiting],
    allowed_actions: ["query_source", "retain_original", "decline"] }) };
  const api = server(state);
  await show(t, api, { initialCase: ID });
  const panel = document.querySelector('[data-state="unknown"]');
  assert.match(panel.textContent, /結果未知.*最後查詢.*不代表原事件不存在/);
  assert.ok(!options("選擇操作").includes("query_source"));
  let release;
  state.post = () => new Promise((resolve) => { release = resolve; });
  await act(async () => { button("查詢原筆").click(); button("查詢原事件").click(); });
  assert.equal(api.posts().length, 1);
  assert.equal(button("查詢原事件"), undefined, "no second query while one is in flight");
  state.detail = detail({ ...state.detail, version: 3, next_step: "resolve_conflict",
    conflicts: [conflict({ query_state: "digest_mismatch", authority_sha256: event.payload_sha256 })] });
  await act(async () => release(Response.json(state.detail)));
  assert.equal(api.posts()[0].body.action, "query_source");
  assert.match(text(), /原事件查詢已記錄.*權威摘要不符/);
  assert.equal(document.querySelector('[data-state="unknown"]'), null);
});

test("asking the source leaves no draft behind, whatever the answer", async (t) => {
  const waiting = conflict({ query_state: null, query_reason: "DECISION_SOURCE_QUERY_UNKNOWN", authority_sha256: null });
  const original = detail({ version: 2, conflict_pending: true, next_step: "query_source", conflicts: [waiting], allowed_actions: ["query_source"] });
  for (const [status, code] of [[409, "DECISION_ACTION_UNAVAILABLE"], [503, "DECISION_PERSISTENCE_UNAVAILABLE"]]) {
    const state = { detail: original, post: () => refusal(status, code, "未完成") };
    const api = server(state);
    const asked = answers(true);
    const view = await show(t, api, { initialCase: ID });
    await click("查詢原事件");
    assert.equal(api.posts().length, 1);
    assert.match(text(), /未完成/);
    await click("返回佇列");
    await click(event.event_id);
    await view.close();
    assert.deepEqual(asked, [], "nothing was typed, so nothing is offered to keep");
  }
});

test("a source query whose own result is lost can be replayed after the case is read again", async (t) => {
  const waiting = conflict({ query_state: null, query_reason: "DECISION_SOURCE_QUERY_UNKNOWN", authority_sha256: null });
  const state = { detail: detail({ version: 2, conflict_pending: true, next_step: "query_source", conflicts: [waiting],
    allowed_actions: ["query_source", "retain_original"] }), post: () => refusal(503, "DECISION_PERSISTENCE_UNAVAILABLE", "未完成") };
  const api = server(state);
  await show(t, api, { initialCase: ID });
  await click("查詢原事件");
  assert.equal(button("重送原操作"), undefined, "read the case first");
  await click("查看原筆目前狀態");
  state.post = () => {
    state.detail = detail({ version: 3, conflict_pending: true, next_step: "resolve_conflict", conflicts: [conflict()], allowed_actions: ["retain_original"] });
    return Response.json(state.detail);
  };
  await click("重送原操作");
  const [lost, replay] = api.posts();
  assert.deepEqual(replay.body, lost.body);
  assert.equal(replay.headers["Idempotency-Key"], lost.headers["Idempotency-Key"]);
  assert.ok(!field("選擇操作").matches(":disabled"));
});

test("S05.2 ends a withdrawn case with its impact and links, and offers no way to reopen it", async (t) => {
  const block = { reason_code: "DECISION_SOURCE_WITHDRAWN", source_time: "2026-12-12T06:00:00Z", source_version: 7,
    event_version: 1, blocked_at: "2026-12-12T06:01:00Z", resolved_at: null };
  const state = {
    detail: detail({ version: 9, state: "source_withdrawn", next_step: "closed", source_block: block }),
    status: () => refusal(503, "UNAVAILABLE", "暫停"),
  };
  await show(t, server(state), { initialCase: ID });
  assert.match(document.querySelector('[data-state="terminal"]').textContent, /已撤回.*對客影響尚未查明，不可視為未對客/);
  assert.match(document.querySelector('[data-state="failed"]').textContent, /來源現況載入失敗/);
  state.status = sourceStatus({ source: { state: "withdrawn", reason_code: "DECISION_SOURCE_WITHDRAWN", source_time: block.source_time, source_version: 7 },
    impact: { state: "affected", unsigned_reports: 0, signed_reports: 1, publications: [{ publication_id: uid(20), report_version_id: uid(21),
      state: "published", recipient_count: 8, event_sha256: event.payload_sha256, published_at: "2026-12-12T03:30:00Z" }] } });
  await click("重新查詢來源現況");
  assert.match(document.querySelector('[data-state="terminal"]').textContent, /已對客發布 1 件，受眾合計 8 位/);
  assert.ok(document.querySelector(`a[href="#/publications/${uid(20)}"]`));
  assert.match(text(), /新事實請由來源建立新事件/);
  assert.doesNotMatch(text(), /選擇操作|查詢原事件/);
});

test("S05.1 compares candidate reports and names why the others do not fit", async (t) => {
  const support = { direction: "long", supported_decision_types: ["entry", "increase"], as_of: "2026-12-01T00:00:00Z", valid_until: "2026-12-31T00:00:00Z",
    assumptions: [{ id: "A1", statement: "毛利率維持（合成）", valid_until: "2026-12-31T00:00:00Z" }], risks: [{ code: "R1", summary: "需求下滑（合成）" }] };
  await show(t, server({
    detail: detail({ allowed_actions: ["link_research", "supplement"], formal_research: [{ report_id: uid(30), report_version_id: uid(31),
      publication_id: uid(32), title: "合成共用研究", version_number: 2, report_content_sha256: "f".repeat(64),
      signed_at: "2026-12-02T00:00:00Z", published_at: "2026-12-02T01:00:00Z", support }] }),
    status: sourceStatus({ excluded_research: [{ report_id: uid(33), report_version_id: uid(34), title: "合成相反研究", version_number: 1,
      reasons: ["方向與本次決策相反", "重要假設已過期或失效"] }] }),
  }), { initialCase: ID });
  assert.match(text(), /偏多 · 新增、增持.*毛利率維持（合成）.*需求下滑（合成）.*引用不代表已簽署本次決策/);
  assert.match(text(), /合成相反研究 v1：方向與本次決策相反、重要假設已過期或失效/);
});

test("a reader without a command sees why, and a denied case shows no facts", async (t) => {
  const state = { detail: detail({ version: 2, conflict_pending: true, next_step: "resolve_conflict", conflicts: [conflict()] }) };
  const api = server(state);
  const first = await show(t, api, { initialCase: ID });
  assert.match(text(), /來源衝突待研究主管處置，處置前不可簽署或交付/);
  assert.equal(document.querySelector("form textarea"), null);
  await first.close();
  state.detail = () => refusal(403, "DECISION_ACCESS_DENIED", "需要有效研究職務及其授權範圍。");
  await show(t, api, { initialCase: ID });
  assert.match(document.querySelector('.decision-detail [data-state="denied"]').textContent, /需要有效研究職務/);
  assert.doesNotMatch(text(), /合成理由|選擇操作|來源現況與對客影響/);
  assert.deepEqual(api.posts(), []);
});

test("S05.1 names what a refused first receipt lacks, and shows when the source has corrected it", async (t) => {
  const row = (n, reason_code, system_classes, correction_fields) => ({
    event_id: uid(n), event_version: 1, portfolio_kind: "model", payload_sha256: String(n).repeat(64), reason_code, system_classes,
    correction_fields, received_at: "2026-12-12T02:06:00Z", resolved_at: null, source_time: null, correlation_id: "corr-" + n,
  });
  const rows = [
    row(1, "DECISION_SCHEMA_INVALID", ["missing_field"], ["instrument", "rationale"]),
    row(2, "DECISION_RATIONALE_REQUIRED", ["missing_field"], ["rationale"]),
    row(3, "DECISION_EVIDENCE_INVALID", ["missing_field"], ["evidence"]),
    row(4, "DECISION_TIME_ORDER", ["time_reversed"], ["data_at", "decided_at"]),
    row(5, "DECISION_DIRECTION_MISMATCH", [], ["decision_type", "before", "after"]),
    row(6, "DECISION_HOLDINGS_INVALID", [], ["before", "after"]),
  ];
  const counts = (quarantined) => ({ pending: 0, needs_evidence: 0, returned: 0, quarantined });
  const state = { list: page([], { source_quarantine: rows, counts: counts(6) }) };
  const api = server(state);
  await show(t, api);
  const lines = () => [...document.querySelectorAll("details li")].map((item) => item.textContent);
  const expected = [
    "缺少必填內容 · 異常分類 缺欄或缺件 · 須更正或補上 標的、決策理由 · ",
    "缺少決策理由 · 異常分類 缺欄或缺件 · 須更正或補上 決策理由 · ",
    "來源附件缺漏、重複或無法核對 · 異常分類 缺欄或缺件 · 須更正或補上 來源附件 · ",
    "資料、決策、成交或研究時點順序矛盾 · 異常分類 時間倒置 · 須更正或補上 資料時點、決策時點 · ",
    "決策方向與持倉變化矛盾 · 異常分類 未歸類 · 須更正或補上 決策方向、變動前持倉、變動後持倉 · ",
    "持倉標的重複或權重超出範圍 · 異常分類 未歸類 · 須更正或補上 變動前持倉、變動後持倉 · ",
  ];
  assert.equal(lines().length, 6);
  lines().forEach((line, index) => {
    assert.ok(line.startsWith(expected[index]), line);
    assert.match(line, /待來源更正/);
  });
  assert.match(text(), /待查隔離6.*由來源更正列出的項目，平台不代填.*以同一事件編號重送/);
  assert.ok(document.querySelector("details").open);

  state.list = page([summary({ event_id: uid(1) })], {
    source_quarantine: rows.map((item) => ({ ...item, resolved_at: "2026-12-12T03:00:00Z" })), counts: { ...counts(0), pending: 1 },
  });
  await click("重新整理");
  lines().forEach((line, index) => {
    assert.ok(line.startsWith(expected[index]), "the reason stays: " + line);
    assert.match(line, /已更正並建立案件/);
    assert.doesNotMatch(line, /待來源更正/);
  });
  assert.doesNotMatch(text(), /待查隔離/);
  assert.equal(document.querySelector("details").open, false);
  assert.deepEqual(api.posts(), [], "nobody fills in the original content here");
});

const command = {
  request_evidence: async () => { await fill(field("缺少的欄位"), "risks"); return field("要求回覆時間（台北時間）"); },
  set_deadline: async () => field("處理期限（台北時間）"),
};
async function draftDue(action, due) {
  await fill(field("選擇操作"), action);
  await fill(field("操作原因"), "核定期限（合成）");
  await fill(await command[action](), due);
}
function inZone(t, zone) {
  const before = process.env.TZ;
  t.after(() => { if (before === undefined) delete process.env.TZ; else process.env.TZ = before; });
  process.env.TZ = zone;
  assert.equal(Intl.DateTimeFormat().resolvedOptions().timeZone, zone);
}

test("both deadline commands send what the published contract and the real route accept, from any browser zone", async (t) => {
  // New York skips 02:30 on 8 March 2099, so a conversion through the browser's own zone cannot pass.
  const due = "2099-03-08T02:30", sent = [];
  for (const zone of ["Asia/Taipei", "UTC", "America/New_York"]) await t.test(zone, async (t) => {
    inZone(t, zone);
    for (const action of Object.keys(command)) {
      const state = { detail: detail({ allowed_actions: [action] }) };
      const api = server(state);
      const view = await show(t, api, { initialCase: ID });
      await draftDue(action, due);
      state.post = () => Response.json(state.detail);
      await click("確認送出");
      const [{ body }] = api.posts();
      assert.equal(Date.parse(body.due_at), Date.parse("2099-03-07T18:30:00Z"), action);
      sent.push(body);
      await view.close();
    }
  });
  assert.equal(sent.length, 6);
  // The same command with a local offset proves that the check below can refuse.
  const offset = Object.keys(command).map((action) => ({ ...sent.find((body) => body.action === action), due_at: `${due}:00+08:00` }));
  const run = spawnSync("python3", [fileURLToPath(new URL("ux5_screen_commands.py", import.meta.url))], {
    input: JSON.stringify([...sent, ...offset]), encoding: "utf8", cwd: fileURLToPath(new URL("../../../", import.meta.url)),
    env: { ...process.env, PYTHONPATH: ".:apps/api/src", PYTHONDONTWRITEBYTECODE: "1", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
  });
  assert.equal(run.status, 0, run.stderr);
  const answers = JSON.parse(run.stdout.trim().split("\n").at(-1));
  for (const answer of answers.slice(0, 6)) {
    assert.deepEqual([answer.contract, answer.status, answer.code], [[], 200, null], answer.action);
    assert.equal(Date.parse(answer.due_at), Date.parse("2099-03-07T18:30:00Z"));
  }
  for (const answer of answers.slice(6)) {
    assert.deepEqual([answer.contract, answer.status, answer.code], [["due_at"], 422, "DECISION_SCHEMA_INVALID"], answer.action);
  }
});

for (const action of Object.keys(command)) {
  test(`an unanswered ${action} comes back in Taipei time and is replayed unchanged`, async (t) => {
    inZone(t, "America/New_York");
    const state = { detail: detail({ allowed_actions: [action] }), post: () => refusal(503, "DECISION_PERSISTENCE_UNAVAILABLE", "未完成") };
    const api = server(state);
    answers(true);
    await show(t, api, { initialCase: ID });
    await draftDue(action, "2099-01-01T09:00");
    await click("確認送出");
    await click("返回佇列");
    await click(event.event_id);
    assert.equal(field(action === "set_deadline" ? "處理期限" : "要求回覆時間").value, "2099-01-01T09:00");
    assert.doesNotMatch(text(), /時間必須晚於現在/);
    state.post = () => Response.json(state.detail);
    await click("重送原操作");
    const [lost, replay] = api.posts();
    assert.equal(Date.parse(lost.body.due_at), Date.parse("2099-01-01T01:00:00Z"));
    assert.deepEqual([replay.body, replay.headers["Idempotency-Key"], replay.headers["If-Match"]],
      [lost.body, lost.headers["Idempotency-Key"], lost.headers["If-Match"]]);
  });
}

test("an empty or impossible deadline is shown without failing and is never sent", async (t) => {
  for (const action of Object.keys(command)) for (const due of ["", "12026-01-01T09:00", "2099-02-30T09:00", "2099-01-01T25:00", "未定"]) {
    const drafts = new Map([[`decision-case:${ID}`, JSON.stringify({
      action, reason: "核定期限（合成）", report: "", analyst: "", target: "", anomaly: "", due, seenVersion: 1,
      items: [{ field: "risks", data_period: "", reference: "", note: "" }],
    })]]);
    const api = server({ detail: detail({ allowed_actions: [action] }), post: () => assert.fail("sent " + due) });
    const view = await show(t, api, { initialCase: ID, drafts });
    assert.equal(field("操作原因").value, "核定期限（合成）", "the stored draft is on screen");
    assert.ok(button("確認送出").disabled, `${action} ${due}`);
    await act(async () => document.querySelector(".decision-detail form").dispatchEvent(
      new window.Event("submit", { bubbles: true, cancelable: true })));
    assert.deepEqual(api.posts(), [], `${action} ${due}`);
    await view.close();
  }
});
