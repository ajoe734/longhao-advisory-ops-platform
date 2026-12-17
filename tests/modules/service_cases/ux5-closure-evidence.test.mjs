// node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs
// Render the actual CaseDetail.tsx and operations.tsx (SupportCaseScreen)
// built straight from source. Only React/jsdom plumbing and a scripted
// fetcher are supplied by this fixture: the allowed_actions gating, form
// wiring and the outgoing request contract are the real component code.
// This covers the UX5-SERVICE-DEV admin-side half of UC-14/S14.3
// (docs/ux-v5/text/S14_3.txt):
// - the server stops advertising resolve_service_case/reopen_service_case
//   while a refund/technical result is still pending (AGENTS.md: 前端不能只
//   隱藏按鈕 -- the button must reflect the server's own allowed_actions);
// - 結案/重開案件 require the operator to pick a real closure type or reopen
//   reason and type a real summary, instead of sending a fixed canned claim;
// - the outgoing If-Match uses the version actually displayed, never a
//   version silently re-fetched right before the request, and a 412 stops
//   for comparison instead of being retried with the newer version; and
// - a retried request after a transient failure replays the same
//   Idempotency-Key instead of minting a fresh one every click.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
// react-dom's module-load-time feature detection (canUseDOM /
// isInputEventSupported) only runs once per process and caches its result;
// without a real window/document present at that first require, it
// permanently falls back to an IE9 propertychange polyfill that never fires
// on a jsdom-dispatched "input"/"change" event. Bootstrap a throwaway DOM
// before requiring react/react-dom so controlled <input>/<textarea> fields
// are actually interactive in every test below.
Object.assign(globalThis, {
  window: new JSDOM("<main></main>").window,
  IS_REACT_ACT_ENVIRONMENT: true,
});
globalThis.document = globalThis.window.document;
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = await import(pathToFileURL(require.resolve("vite")));
const root = fileURLToPath(admin);

const outDir = await mkdtemp(join(root, ".service-cases-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir, lib: { entry: "src/features/service_cases/CaseDetail.tsx", formats: ["es"], fileName: () => "case-detail.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { CaseDetail } = await import(pathToFileURL(join(outDir, "case-detail.js")));

const screenOutDir = await mkdtemp(join(root, ".operations-test-"));
after(() => rm(screenOutDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir: screenOutDir, lib: { entry: "src/screens/operations.tsx", formats: ["es"], fileName: () => "operations.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom", "react-dom/client"] },
  },
});
const { SupportCaseScreen } = await import(pathToFileURL(join(screenOutDir, "operations.js")));

function page(items = []) {
  return { items, next_cursor: null, as_of: "2026-12-15T00:00:00Z", total_estimate: items.length };
}

function serviceCase(overrides = {}) {
  return {
    id: "case-1", tenant_id: "tenant-1", version: 1, created_at: "2026-12-15T00:00:00Z", updated_at: "2026-12-15T00:00:00Z",
    allowed_actions: [], customer_id: "customer-1", intake_channel: "web", category: "billing", subject: "帳單問題",
    state: "assigned", priority: "normal", assignee_id: null, maintenance_owner_id: null,
    first_response_due_at: "2026-12-16T00:00:00Z", resolution_due_at: "2026-12-20T00:00:00Z",
    sla_paused_reason: null, linked_contract_id: null, linked_publication_id: null, linked_refund_id: null,
    ...overrides,
  };
}

function outboundInteraction(overrides = {}) {
  return {
    id: "interaction-1", tenant_id: "tenant-1", version: 1, created_at: "2026-12-15T00:05:00Z", updated_at: "2026-12-15T00:05:00Z",
    allowed_actions: [], case_id: "case-1", channel: "email", direction: "outbound", occurred_at: "2026-12-15T00:05:00Z",
    recorded_by: "agent-1", content_asset_id: "notice-asset-1", summary: "已以email告知客戶處置結果", publication_reference_ids: [],
    ...overrides,
  };
}

function model(caseOverrides = {}, interactionItems = []) {
  return { case: serviceCase(caseOverrides), interactions: page(interactionItems), responses: page() };
}

async function mount(t, state) {
  const { window } = new JSDOM("<main></main>");
  const { document } = window;
  Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); });
  const calls = { reload: 0, escalate: 0, resolve: [], reopen: [], draft: 0, logContact: [] };
  await act(() => app.render(createElement(CaseDetail, {
    state,
    onReload: () => calls.reload++,
    onEscalate: () => calls.escalate++,
    onResolve: (code, summary, noticeAssetId) => calls.resolve.push({ code, summary, noticeAssetId }),
    onReopen: (code, note) => calls.reopen.push({ code, note }),
    onDraftResponse: () => calls.draft++,
    onLogContact: (summary) => calls.logContact.push(summary),
    interactionPageNumber: 1,
    responsePageNumber: 1,
    onNextInteractionPage: () => {},
    onPreviousInteractionPage: null,
    onNextResponsePage: () => {},
    onPreviousResponsePage: null,
  })));
  return calls;
}

function button(text) {
  return [...document.querySelectorAll("button")].find((b) => b.textContent.includes(text));
}

function setValue(node, value) {
  const proto = Object.getPrototypeOf(node);
  const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
  setter.call(node, value);
  node.dispatchEvent(new window.Event("input", { bubbles: true }));
  node.dispatchEvent(new window.Event("change", { bubbles: true }));
}

async function fillResolutionForm(resolutionCode, resolutionSummary) {
  await act(async () => {
    setValue(document.querySelector('select[aria-label="結案類型"]'), resolutionCode);
    setValue(document.querySelector('textarea[aria-label="對客處置摘要"]'), resolutionSummary);
  });
}

async function fillReopenForm(reasonCode, note) {
  await act(async () => {
    setValue(document.querySelector('select[aria-label="重開類別"]'), reasonCode);
    setValue(document.querySelector('textarea[aria-label="原處置不足的具體原因"]'), note);
  });
}

async function fillContactForm(summary) {
  await act(async () => {
    setValue(document.querySelector('textarea[aria-label="聯繫摘要"]'), summary);
  });
}

test("結案 is disabled once the server stops advertising resolve_service_case, and shows the actual pending item and next step", async (t) => {
  await mount(t, { kind: "ready", value: model({ category: "billing", linked_refund_id: null, allowed_actions: ["escalate_service_case"] }) });
  const resolveButton = button("結案");
  assert.ok(resolveButton.disabled);
  assert.match(resolveButton.title, /仍待退款結果/);
  assert.match(resolveButton.title, /尚未連結對應的退款紀錄/);
  assert.match(resolveButton.title, /下一步/);
});

test("結案 blocked title distinguishes a linked-but-unconfirmed refund from one never linked", async (t) => {
  await mount(t, { kind: "ready", value: model({ category: "refund", linked_refund_id: "refund-1", allowed_actions: [] }) });
  const resolveButton = button("結案");
  assert.match(resolveButton.title, /已連結的退款尚未確認終態/);
});

test("結案 blocked title distinguishes a pending technical result from a pending refund result", async (t) => {
  await mount(t, { kind: "ready", value: model({ category: "technical", allowed_actions: [] }) });
  const resolveButton = button("結案");
  assert.match(resolveButton.title, /仍待技術結果/);
  assert.doesNotMatch(resolveButton.title, /退款/);
});

test("結案 stays disabled until a real closure type and summary are entered, then wires through what was typed, citing this round's own logged contact", async (t) => {
  const calls = await mount(t, {
    kind: "ready",
    value: model({ allowed_actions: ["resolve_service_case", "add_case_interaction"] }, [outboundInteraction()]),
  });
  const resolveButton = button("結案");
  assert.equal(resolveButton.disabled, true, "resolve_service_case is allowed, but no closure type/summary was entered yet");
  await fillResolutionForm("customer_no_response", "已送達，客戶後續未回覆");
  assert.equal(resolveButton.disabled, false);
  await act(async () => resolveButton.click());
  assert.deepEqual(calls.resolve, [{ code: "customer_no_response", summary: "已送達，客戶後續未回覆", noticeAssetId: "notice-asset-1" }]);
});

// Codex retry finding 1 (five consecutive rounds): resolve itself must never
// manufacture the customer_notice_evidence_id it then cites -- it may only
// cite a notice that already exists as this case's own, independently
// recorded outbound contact this round. With none recorded yet, 結案 must
// stay disabled (and say why) no matter what closure type/summary is typed.
test("結案 stays disabled with a clear message when this round has no logged customer contact yet, even with a real closure type and summary", async (t) => {
  const calls = await mount(t, {
    kind: "ready",
    value: model({ allowed_actions: ["resolve_service_case", "add_case_interaction"] }),
  });
  const resolveButton = button("結案");
  await fillResolutionForm("resolved", "已確認問題排除");
  assert.equal(resolveButton.disabled, true, "resolve_service_case is allowed and the form is filled, but nothing was logged as this round's own contact");
  assert.match(resolveButton.title, /結案需引用本案本輪已記錄的客戶聯繫/);
  assert.match(resolveButton.title, /記錄客戶聯繫/);
  await act(async () => resolveButton.click());
  assert.deepEqual(calls.resolve, []);
});

test("記錄客戶聯繫 stays disabled without add_case_interaction permission, and until a real summary is entered, then wires through what was typed", async (t) => {
  const denied = await mount(t, { kind: "ready", value: model({ allowed_actions: ["resolve_service_case"] }) });
  assert.equal(button("送出聯繫紀錄").disabled, true, "no add_case_interaction permission at all");

  const calls = await mount(t, { kind: "ready", value: model({ allowed_actions: ["resolve_service_case", "add_case_interaction"] }) });
  const logButton = button("送出聯繫紀錄");
  assert.equal(logButton.disabled, true, "add_case_interaction is allowed, but no contact summary was entered yet");
  await fillContactForm("已致電客戶說明處置結果");
  assert.equal(logButton.disabled, false);
  await act(async () => logButton.click());
  assert.deepEqual(calls.logContact, ["已致電客戶說明處置結果"]);
  assert.deepEqual(denied.logContact, []);
});

test("重開案件 stays disabled while the server has not offered reopen_service_case", async (t) => {
  await mount(t, { kind: "ready", value: model({ state: "assigned", allowed_actions: [] }) });
  const reopenButton = button("重開案件");
  assert.ok(reopenButton, "the case detail screen must offer a reopen action at all");
  assert.ok(reopenButton.disabled);
});

test("重開案件 stays disabled until a real reopen reason is entered, then continues the same resolved case", async (t) => {
  const calls = await mount(t, { kind: "ready", value: model({ state: "resolved", allowed_actions: ["reopen_service_case"] }) });
  const reopenButton = button("重開案件");
  assert.equal(reopenButton.disabled, true, "reopen_service_case is allowed, but no reason was entered yet");
  assert.match(reopenButton.title, /請先選擇重開原因/);
  await fillReopenForm("same_problem_recurred", "客戶表示昨日修復後今天又出現同樣錯誤");
  assert.equal(reopenButton.disabled, false);
  await act(async () => reopenButton.click());
  assert.deepEqual(calls.reopen, [{ code: "same_problem_recurred", note: "客戶表示昨日修復後今天又出現同樣錯誤" }]);
  assert.deepEqual(calls.resolve, []);
});

// ---- the real SupportCaseScreen wiring (apps/admin/src/screens/operations.tsx) ----

function fakeServer(overrides = {}) {
  const state = {
    case: serviceCase({
      version: 3, allowed_actions: ["resolve_service_case", "reopen_service_case", "add_case_interaction"], ...overrides,
    }),
    interactions: [],
  };
  const requests = [];
  const fetcher = async (input, init) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const headers = init?.headers ? Object.fromEntries(new Headers(init.headers)) : {};
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    const record = { url, method, headers, body };
    requests.push(record);
    if (method === "GET" && url.endsWith("/service-cases/case-1")) {
      return new Response(JSON.stringify(state.case), { status: 200, headers: { ETag: `"${state.case.version}"` } });
    }
    if (method === "GET" && url.includes("/service-cases/case-1/interactions")) {
      // Real server behaviour: whatever has actually been logged this round
      // is exactly what resolve's own candidate search (and this screen's)
      // must see -- a static empty page here would hide a just-logged
      // contact and defeat the very evidence check being tested.
      return new Response(JSON.stringify(page(state.interactions)), { status: 200 });
    }
    if (method === "GET" && url.includes("/service-cases/case-1/responses")) {
      return new Response(JSON.stringify(page()), { status: 200 });
    }
    if (method === "POST" && url.includes("/internal/platform/world/assets")) {
      return new Response(JSON.stringify({ asset_id: `asset-${requests.length}` }), { status: 201 });
    }
    if (method === "POST" && url.endsWith("/service-cases/case-1/interactions")) {
      return state.onAddInteraction ? state.onAddInteraction(record, state) : interactionLogged(record, state);
    }
    if (method === "POST" && url.endsWith("/service-cases/case-1/resolution")) {
      return state.onResolve ? state.onResolve(record, state) : conflictOrSuccess(record, state, "resolved");
    }
    if (method === "POST" && url.endsWith("/service-cases/case-1/reopen")) {
      return state.onReopen ? state.onReopen(record, state) : conflictOrSuccess(record, state, "reopened");
    }
    throw new Error(`unhandled request in fake server: ${method} ${url}`);
  };
  return { state, requests, fetcher };
}

function conflictOrSuccess(record, state, nextStatus) {
  if (record.headers["if-match"] !== `"${state.case.version}"`) {
    return new Response(JSON.stringify({
      status: 412, code: "stale_version", detail: "resource version has changed",
      correlation_id: "corr-1", retryable: false, current_version: state.case.version,
    }), { status: 412 });
  }
  state.case = { ...state.case, version: state.case.version + 1, state: nextStatus };
  return new Response(JSON.stringify(state.case), { status: 200, headers: { ETag: `"${state.case.version}"` } });
}

// Mirrors the real add_case_interaction response shape: its own ETag is
// always the interaction's own version ("1"), not the case's new version --
// the case's version only advances by one as a side effect. The logged
// interaction is kept on state.interactions so it reappears on reload, the
// same way the real case_interactions projection would.
function interactionLogged(record, state) {
  if (record.headers["if-match"] !== `"${state.case.version}"`) {
    return new Response(JSON.stringify({
      status: 412, code: "stale_version", detail: "resource version has changed",
      correlation_id: "corr-1", retryable: false, current_version: state.case.version,
    }), { status: 412 });
  }
  state.case = { ...state.case, version: state.case.version + 1 };
  const interaction = { id: `interaction-${state.interactions.length + 1}`, version: 1, case_id: "case-1", ...record.body };
  state.interactions.push(interaction);
  return new Response(JSON.stringify(interaction), { status: 201, headers: { ETag: '"1"' } });
}

async function logContactViaUi(summary = "已以email通知客戶處置結果") {
  await fillContactForm(summary);
  await act(async () => button("送出聯繫紀錄").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
}

async function mountScreen(t, fetcher) {
  const { window } = new JSDOM("<main></main>");
  const { document } = window;
  Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); });
  await act(() => app.render(createElement(SupportCaseScreen, {
    path: "/support/case-1", template: "/support/:id", fetcher, identity: null,
  })));
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
}

// Codex retry finding 1 (five consecutive rounds): resolve itself must never
// manufacture its own customer_notice_evidence_id -- 記錄客戶聯繫 is the
// explicit, independent existing operation (add_case_interaction) that
// records a real outbound contact *before* resolve is even attempted, and
// resolve only ever cites that already-recorded evidence.
test("結案 stays disabled until 記錄客戶聯繫 has actually logged this round's own contact; resolve then cites that exact evidence", async (t) => {
  const { requests, fetcher } = fakeServer();
  await mountScreen(t, fetcher);
  assert.equal(button("結案").disabled, true, "no contact has been logged yet this round");
  assert.equal(requests.filter((row) => row.url.endsWith("/service-cases/case-1/resolution")).length, 0);

  // Logging the contact bumps the case's own version (a real side effect of
  // add_case_interaction), which this screen correctly treats as "the case
  // moved" and resets the in-progress resolution form -- so the resolution
  // type/summary are filled only after the contact is already logged.
  await logContactViaUi("已以email告知客戶處置結果");
  const contactRequests = requests.filter((row) => row.method === "POST" && row.url.endsWith("/service-cases/case-1/interactions"));
  assert.equal(contactRequests.length, 1, "記錄客戶聯繫 must call the real, independent add_case_interaction entry point");
  assert.equal(contactRequests[0].body.direction, "outbound");
  assert.equal(contactRequests[0].body.summary, "已以email告知客戶處置結果");

  await fillResolutionForm("resolved", "已確認問題排除");
  assert.equal(button("結案").disabled, false, "resolve becomes available once this round's own contact exists");
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const resolveRequests = requests.filter((row) => row.url.endsWith("/service-cases/case-1/resolution"));
  assert.equal(resolveRequests.length, 1, "resolve must have been attempted once the notice was already logged");
  assert.equal(
    resolveRequests[0].body.customer_notice_evidence_id, contactRequests[0].body.content_asset_id,
    "resolve must cite the exact contact already logged, not a separate disconnected asset",
  );
});

test("resolve submits the operator's actual chosen closure type and summary, not a fixed canned claim", async (t) => {
  const { requests, fetcher } = fakeServer();
  await mountScreen(t, fetcher);
  await logContactViaUi();
  await fillResolutionForm("customer_no_response", "已送達客戶，截至目前尚未收到任何回覆");
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const resolveRequest = requests.find((row) => row.url.endsWith("/service-cases/case-1/resolution"));
  assert.ok(resolveRequest, "resolve request must have been sent");
  assert.equal(resolveRequest.body.resolution_code, "customer_no_response");
  assert.equal(resolveRequest.body.resolution_summary, "已送達客戶，截至目前尚未收到任何回覆");
  assert.notEqual(resolveRequest.body.resolution_code, "answered");
  assert.notEqual(resolveRequest.body.resolution_summary, "已回覆客戶並確認處理完畢。");
});

test("resolve sends the If-Match of the version actually displayed, not a version silently re-fetched first, and logs no further interaction once it hits a conflict", async (t) => {
  const { state, requests, fetcher } = fakeServer();
  await mountScreen(t, fetcher);
  await logContactViaUi();
  const displayedVersion = state.case.version;
  const contactCountBeforeConflict = state.interactions.length;

  // Someone else changes the case in the background; the open screen is not
  // reloaded again and still displays the version from right after logging
  // the contact above.
  state.case = { ...state.case, version: displayedVersion + 1 };

  await fillResolutionForm("resolved", "已確認問題排除");
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const resolveRequests = requests.filter((row) => row.url.endsWith("/service-cases/case-1/resolution"));
  assert.equal(resolveRequests.length, 1, "resolve must still be attempted with what is displayed on screen");
  assert.equal(resolveRequests[0].headers["if-match"], `"${displayedVersion}"`, "must use the version displayed on screen, not a freshly re-fetched one");
  assert.equal(state.interactions.length, contactCountBeforeConflict, "a resolve rejected on a version conflict must not add a new interaction");
  assert.match(document.querySelector("main").outerHTML, /版本衝突/);
});

// Codex retry finding 1 (round 4, adjacent reproduction): a resolve rejected
// by a business rule (e.g. an unsupported closure claim) must leave no
// fabricated history behind either -- UC-14 拒絕不寫歷程 -- even though a
// real contact was already, legitimately logged beforehand.
test("resolve rejected by a business rule (not a version conflict) does not add any further interaction", async (t) => {
  const { state, requests, fetcher } = fakeServer();
  state.onResolve = () => new Response(JSON.stringify({
    status: 422, code: "customer_no_response_unsupported", detail: "customer_no_response requires a delivered response with no reply",
    correlation_id: "corr-5", retryable: false,
  }), { status: 422 });
  await mountScreen(t, fetcher);
  await logContactViaUi();
  const contactCountBeforeReject = state.interactions.length;

  await fillResolutionForm("customer_no_response", "已送達，客戶無回覆");
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  assert.equal(requests.filter((row) => row.url.endsWith("/service-cases/case-1/resolution")).length, 1);
  assert.equal(
    state.interactions.length, contactCountBeforeReject,
    "a rejected resolve must not add any further interaction even though the case never closed",
  );
});

// With add_case_interaction now granted to the case's own assigned
// specialist (not only service_agent), a specialist handling e.g. a
// complaint logs the real contact themselves via the same independent
// action -- there is no longer a "cite unrelated handoff evidence instead"
// fallback inside resolve.
test("a specialist who is granted add_case_interaction for this case logs contact themselves, then resolves citing it", async (t) => {
  const { requests, fetcher } = fakeServer({ allowed_actions: ["resolve_service_case", "add_case_interaction"] });
  await mountScreen(t, fetcher);
  await logContactViaUi("獨立複查結果已以email告知客戶");
  await fillResolutionForm("resolved", "獨立複查後確認處置並告知客戶");
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const contactRequest = requests.find((row) => row.method === "POST" && row.url.endsWith("/service-cases/case-1/interactions"));
  const resolveRequest = requests.find((row) => row.url.endsWith("/service-cases/case-1/resolution"));
  assert.ok(contactRequest, "the specialist must be able to log their own contact via the real add_case_interaction entry point");
  assert.ok(resolveRequest, "resolve request must have been sent");
  assert.equal(resolveRequest.body.customer_notice_evidence_id, contactRequest.body.content_asset_id);
});

test("結案 stays disabled with a clear message, never a silent 403, for an actor with neither add_case_interaction permission nor any logged contact", async (t) => {
  const { requests, fetcher } = fakeServer({ allowed_actions: ["resolve_service_case"] });
  await mountScreen(t, fetcher);
  await fillResolutionForm("resolved", "獨立複查後確認處置並告知客戶");
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  assert.equal(requests.filter((row) => row.url.endsWith("/service-cases/case-1/interactions")).length, 0);
  assert.equal(requests.filter((row) => row.url.endsWith("/service-cases/case-1/resolution")).length, 0);
  assert.match(document.querySelector("main").outerHTML, /結案需引用本案本輪已記錄的客戶聯繫/);
});

test("retrying the same 記錄客戶聯繫 attempt after a transient failure reuses the same evidence asset and Idempotency-Key, not a freshly minted one", async (t) => {
  let attempt = 0;
  const { requests, fetcher } = fakeServer();
  const wrapped = async (input, init) => {
    const url = String(input);
    if (String(init?.method) === "POST" && url.endsWith("/service-cases/case-1/interactions")) {
      attempt += 1;
      if (attempt === 1) {
        requests.push({ url, method: "POST", headers: Object.fromEntries(new Headers(init.headers)), body: JSON.parse(String(init.body)) });
        return new Response(JSON.stringify({
          status: 503, code: "dependency_unavailable", detail: "temporarily unavailable", correlation_id: "corr-4", retryable: true,
        }), { status: 503 });
      }
    }
    return fetcher(input, init);
  };
  await mountScreen(t, wrapped);
  await fillContactForm("已以email告知客戶處置結果");
  await act(async () => button("送出聯繫紀錄").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  await act(async () => button("送出聯繫紀錄").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const assetRequests = requests.filter((row) => row.url.includes("/internal/platform/world/assets"));
  assert.equal(assetRequests.length, 1, "a retried 記錄客戶聯繫 attempt must cite the same evidence, not mint a fresh asset every click");

  const contactRequests = requests.filter((row) => row.url.endsWith("/service-cases/case-1/interactions"));
  assert.equal(contactRequests.length, 2, "the first attempt failed transiently and the operator retried the identical attempt");
  assert.equal(contactRequests[0].headers["idempotency-key"], contactRequests[1].headers["idempotency-key"],
    "an unchanged retry of the same attempt must reuse the same Idempotency-Key, not mint a fresh one");
  assert.equal(contactRequests[0].body.content_asset_id, contactRequests[1].body.content_asset_id,
    "the retried attempt must cite the same evidence asset created on the first attempt");
});

test("retrying the same resolve attempt after a transient failure replays the same Idempotency-Key and notice evidence", async (t) => {
  let resolveAttempt = 0;
  const { requests, fetcher } = fakeServer();
  const wrapped = async (input, init) => {
    const url = String(input);
    if (String(init?.method) === "POST" && url.endsWith("/service-cases/case-1/resolution")) {
      resolveAttempt += 1;
      if (resolveAttempt === 1) {
        requests.push({ url, method: "POST", headers: Object.fromEntries(new Headers(init.headers)), body: JSON.parse(String(init.body)) });
        return new Response(JSON.stringify({
          status: 503, code: "dependency_unavailable", detail: "temporarily unavailable", correlation_id: "corr-4", retryable: true,
        }), { status: 503 });
      }
    }
    return fetcher(input, init);
  };
  await mountScreen(t, wrapped);
  await logContactViaUi();
  await fillResolutionForm("resolved", "已確認問題排除並回覆客戶");

  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const resolveRequests = requests.filter((row) => row.url.endsWith("/service-cases/case-1/resolution"));
  assert.equal(resolveRequests.length, 2, "the first attempt failed transiently and the operator retried the identical attempt");
  assert.equal(resolveRequests[0].headers["idempotency-key"], resolveRequests[1].headers["idempotency-key"],
    "an unchanged retry of the same attempt must reuse the same Idempotency-Key, not mint a fresh one");
  assert.equal(resolveRequests[0].body.customer_notice_evidence_id, resolveRequests[1].body.customer_notice_evidence_id,
    "the retried attempt must cite the same already-logged notice evidence");
});

test("reopen submits the operator's actual chosen reason and note, not a fixed reason_code", async (t) => {
  const { requests, fetcher } = fakeServer({ state: "resolved" });
  await mountScreen(t, fetcher);
  await fillReopenForm("customer_disputes_resolution", "客戶來信表示退款金額仍不正確");
  await act(async () => button("重開案件").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const reopenRequest = requests.find((row) => row.url.endsWith("/service-cases/case-1/reopen"));
  assert.ok(reopenRequest, "reopen request must have been sent");
  assert.equal(reopenRequest.body.reason_code, "customer_disputes_resolution");
  assert.equal(reopenRequest.body.note, "客戶來信表示退款金額仍不正確");
  assert.notEqual(reopenRequest.body.reason_code, "same_problem_reported_again");
});

test("retrying the same reopen attempt after a transient failure replays the same Idempotency-Key", async (t) => {
  let attempt = 0;
  const { requests, fetcher } = fakeServer({ state: "resolved" });
  const server = { onReopen: null };
  const wrapped = async (input, init) => {
    const url = String(input);
    if (String(init?.method) === "POST" && url.endsWith("/service-cases/case-1/reopen")) {
      attempt += 1;
      if (attempt === 1) {
        requests.push({ url, method: "POST", headers: Object.fromEntries(new Headers(init.headers)), body: JSON.parse(String(init.body)) });
        return new Response(JSON.stringify({
          status: 503, code: "dependency_unavailable", detail: "temporarily unavailable", correlation_id: "corr-2", retryable: true,
        }), { status: 503 });
      }
    }
    return fetcher(input, init);
  };
  await mountScreen(t, wrapped);
  await fillReopenForm("same_problem_recurred", "同一問題再次發生，需要重新處理");

  await act(async () => button("重開案件").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  await act(async () => button("重開案件").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const reopenRequests = requests.filter((row) => row.url.endsWith("/service-cases/case-1/reopen"));
  assert.equal(reopenRequests.length, 2, "the first call failed transiently and the operator retried the identical attempt");
  assert.equal(reopenRequests[0].headers["idempotency-key"], reopenRequests[1].headers["idempotency-key"],
    "an unchanged retry of the same attempt must reuse the same Idempotency-Key, not mint a fresh one");
});

for (const kind of ["resolve", "reopen"]) {
  test(`lost ${kind} response forces a read before another decision`, async (t) => {
    const reopens = kind === "reopen";
    const { state, requests, fetcher } = fakeServer({ state: reopens ? "resolved" : "assigned" });
    if (!reopens) state.interactions.push(outboundInteraction());
    state[reopens ? "onReopen" : "onResolve"] = (record, server) => {
      conflictOrSuccess(record, server, reopens ? "reopened" : "resolved");
      throw new TypeError("response lost");
    };
    await mountScreen(t, fetcher);
    const edit = (text) => reopens ? fillReopenForm("same_problem_recurred", text) : fillResolutionForm("resolved", text);
    const label = reopens ? "重開案件" : "結案";
    await edit("首次說明");
    await act(async () => button(label).click());
    await edit("修改說明");
    await act(async () => button(label).click());
    assert.equal(requests.filter(row => row.method === "POST").length, 1);
    await act(async () => button("查詢原案").click());
    assert.equal(requests.filter(row => row.method === "POST").length, 1);
    assert.ok(requests.some((row, i) => row.method === "GET" && i > requests.findIndex(r => r.method === "POST")));
    assert.match(document.body.textContent, /v4/);
  });
}
