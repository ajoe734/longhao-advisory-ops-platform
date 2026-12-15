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

function model(caseOverrides = {}) {
  return { case: serviceCase(caseOverrides), interactions: page(), responses: page() };
}

async function mount(t, state) {
  const { window } = new JSDOM("<main></main>");
  const { document } = window;
  Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); });
  const calls = { reload: 0, escalate: 0, resolve: [], reopen: [], draft: 0 };
  await act(() => app.render(createElement(CaseDetail, {
    state,
    onReload: () => calls.reload++,
    onEscalate: () => calls.escalate++,
    onResolve: (code, summary) => calls.resolve.push({ code, summary }),
    onReopen: (code, note) => calls.reopen.push({ code, note }),
    onDraftResponse: () => calls.draft++,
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

test("結案 stays disabled until a real closure type and summary are entered, then wires through what was typed", async (t) => {
  const calls = await mount(t, { kind: "ready", value: model({ allowed_actions: ["resolve_service_case"] }) });
  const resolveButton = button("結案");
  assert.equal(resolveButton.disabled, true, "resolve_service_case is allowed, but no closure type/summary was entered yet");
  await fillResolutionForm("customer_no_response", "已送達，客戶後續未回覆");
  assert.equal(resolveButton.disabled, false);
  await act(async () => resolveButton.click());
  assert.deepEqual(calls.resolve, [{ code: "customer_no_response", summary: "已送達，客戶後續未回覆" }]);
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
      return new Response(JSON.stringify(page()), { status: 200 });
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
// the case's version only advances by one as a side effect.
function interactionLogged(record, state) {
  if (record.headers["if-match"] !== `"${state.case.version}"`) {
    return new Response(JSON.stringify({
      status: 412, code: "stale_version", detail: "resource version has changed",
      correlation_id: "corr-1", retryable: false, current_version: state.case.version,
    }), { status: 412 });
  }
  state.case = { ...state.case, version: state.case.version + 1 };
  return new Response(JSON.stringify({ id: "interaction-1", version: 1, case_id: "case-1", ...record.body }), {
    status: 201, headers: { ETag: '"1"' },
  });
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

test("resolve sends the If-Match of the version actually displayed, not a version silently re-fetched first, and logs nothing once it hits a conflict", async (t) => {
  const { state, requests, fetcher } = fakeServer();
  await mountScreen(t, fetcher);
  assert.equal(state.case.version, 3);

  // Someone else changes the case in the background; the open screen is not
  // reloaded and still displays version 3.
  state.case = { ...state.case, version: 4 };

  await fillResolutionForm("resolved", "已確認問題排除");
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const resolveRequests = requests.filter((row) => row.url.endsWith("/service-cases/case-1/resolution"));
  const noticeRequests = requests.filter((row) => row.method === "POST" && row.url.endsWith("/service-cases/case-1/interactions"));
  assert.equal(resolveRequests.length, 1, "resolve must still be attempted with what is displayed on screen");
  assert.equal(resolveRequests[0].headers["if-match"], '"3"', "must use the version displayed on screen, not a freshly re-fetched one");
  assert.equal(noticeRequests.length, 0, "a resolve rejected on a version conflict must not leave a fabricated notice interaction behind");
  assert.match(document.querySelector("main").outerHTML, /版本衝突/);
});

test("resolve submits the operator's actual chosen closure type and summary, not a fixed canned claim", async (t) => {
  const { requests, fetcher } = fakeServer();
  await mountScreen(t, fetcher);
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

// Codex retry finding 1 (round 4, adjacent reproduction): logging the notice
// interaction *before* resolve let a resolve attempt rejected by a business
// rule (e.g. an unsupported closure claim) still leave a fabricated
// "customer was emailed" interaction behind even though the case never
// closed (UC-14 拒絕不寫歷程) -- the notice must only be recorded once
// resolve has actually accepted it as this round's own evidence, and a
// resolve that is rejected must write nothing to the case's own history.
test("resolve logs a real outbound interaction documenting the notice only after resolve succeeds, citing that same evidence -- not a self-fabricated asset disconnected from the case", async (t) => {
  const { requests, fetcher } = fakeServer();
  await mountScreen(t, fetcher);
  await fillResolutionForm("resolved", "已確認問題排除");
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const resolveIndex = requests.findIndex((row) => row.url.endsWith("/service-cases/case-1/resolution"));
  const noticeIndex = requests.findIndex((row) => row.url.endsWith("/service-cases/case-1/interactions"));
  assert.ok(resolveIndex >= 0, "resolve request must have been sent");
  assert.ok(noticeIndex >= 0, "an outbound interaction documenting the notice must be logged");
  assert.ok(noticeIndex > resolveIndex, "the notice must only be logged after resolve has actually succeeded, not before");
  const resolveRequest = requests[resolveIndex];
  const noticeRequest = requests[noticeIndex];
  assert.equal(noticeRequest.body.direction, "outbound");
  assert.ok(noticeRequest.body.content_asset_id);
  assert.equal(
    resolveRequest.body.customer_notice_evidence_id, noticeRequest.body.content_asset_id,
    "resolve must cite the exact evidence it then logs as this case's own notice, not a separate disconnected asset",
  );
});

test("resolve rejected by a business rule (not a version conflict) leaves no notice interaction behind", async (t) => {
  const { state, requests, fetcher } = fakeServer();
  state.onResolve = () => new Response(JSON.stringify({
    status: 422, code: "customer_no_response_unsupported", detail: "customer_no_response requires a delivered response with no reply",
    correlation_id: "corr-5", retryable: false,
  }), { status: 422 });
  await mountScreen(t, fetcher);
  await fillResolutionForm("customer_no_response", "已送達，客戶無回覆");
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  assert.equal(requests.filter((row) => row.url.endsWith("/service-cases/case-1/resolution")).length, 1);
  assert.equal(
    requests.filter((row) => row.url.endsWith("/service-cases/case-1/interactions")).length, 0,
    "a rejected resolve must not have logged a notice interaction the customer could see even though the case never closed",
  );
});

// Codex retry finding 1 (round 3/4): a specialist (e.g. compliance_reviewer
// handling a complaint) can have only resolve_service_case in
// allowed_actions -- not add_case_interaction, which is reserved for
// service_agent/the owning customer. Blindly calling /interactions before
// every resolve 403s for exactly this legitimate actor and blocks them from
// ever resolving. They instead cite the case's own handoff evidence
// (visible to them via handoff_context_asset_id, the same field the
// assigned-specialist view already exposes) as this round's notice.
test("resolve cites the case's own handoff evidence instead of logging a new interaction, for a specialist who cannot log one, using the version actually displayed", async (t) => {
  const { state, requests, fetcher } = fakeServer({
    allowed_actions: ["resolve_service_case"], handoff_context_asset_id: "handoff-evidence-1",
  });
  await mountScreen(t, fetcher);
  await fillResolutionForm("resolved", "獨立複查後確認處置並告知客戶");
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const noticeRequest = requests.find((row) => row.url.endsWith("/service-cases/case-1/interactions"));
  const resolveRequest = requests.find((row) => row.url.endsWith("/service-cases/case-1/resolution"));
  assert.equal(noticeRequest, undefined, "must not attempt to log an interaction this actor is not authorized to create");
  assert.ok(resolveRequest, "resolve request must still have been sent");
  // No interaction is logged in this branch, so the case's version is never
  // bumped before resolve -- the If-Match must be the version actually
  // displayed (3), not that version incremented as if a notice had been
  // logged first.
  assert.equal(resolveRequest.headers["if-match"], '"3"');
  assert.equal(resolveRequest.body.customer_notice_evidence_id, "handoff-evidence-1");
  assert.equal(state.case.version, 4, "resolve must actually have succeeded, not merely have been sent and then rejected");
  assert.equal(state.case.state, "resolved");
});

test("resolve is blocked with a clear message, not a silent 403, when a specialist has no interaction permission and no handoff evidence either", async (t) => {
  const { requests, fetcher } = fakeServer({ allowed_actions: ["resolve_service_case"] });
  await mountScreen(t, fetcher);
  await fillResolutionForm("resolved", "獨立複查後確認處置並告知客戶");
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  assert.equal(requests.filter((row) => row.url.endsWith("/service-cases/case-1/interactions")).length, 0);
  assert.equal(requests.filter((row) => row.url.endsWith("/service-cases/case-1/resolution")).length, 0);
  assert.match(document.querySelector("main").outerHTML, /無法記錄客戶聯繫證據/);
});

test("retrying the same resolve attempt after a transient failure reuses the same notice evidence and Idempotency-Key, not a freshly minted asset", async (t) => {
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
  await fillResolutionForm("resolved", "已確認問題排除並回覆客戶");

  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  await act(async () => button("結案").click());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

  const assetRequests = requests.filter((row) => row.url.includes("/internal/platform/world/assets"));
  assert.equal(assetRequests.length, 1, "a retried resolve attempt must cite the same notice evidence, not mint a fresh asset every click");

  const resolveRequests = requests.filter((row) => row.url.endsWith("/service-cases/case-1/resolution"));
  assert.equal(resolveRequests.length, 2, "the first attempt failed transiently and the operator retried the identical attempt");
  assert.equal(resolveRequests[0].headers["idempotency-key"], resolveRequests[1].headers["idempotency-key"],
    "an unchanged retry of the same attempt must reuse the same Idempotency-Key, not mint a fresh one");
  assert.equal(resolveRequests[0].body.customer_notice_evidence_id, resolveRequests[1].body.customer_notice_evidence_id,
    "the retried attempt must cite the same evidence asset created on the first attempt");

  const noticeRequest = requests.find((row) => row.url.endsWith("/service-cases/case-1/interactions"));
  assert.ok(noticeRequest, "the notice must be logged once the retried resolve actually succeeds");
  assert.equal(noticeRequest.body.content_asset_id, resolveRequests[1].body.customer_notice_evidence_id);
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
