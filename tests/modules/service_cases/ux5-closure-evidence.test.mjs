// Build the real workspace, including both tabs. Use TestClient for the specialist projection.
import { execFileSync } from "node:child_process";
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

const screenOutDir = await mkdtemp(join(root, ".operations-test-"));
after(() => rm(screenOutDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir: screenOutDir, lib: { entry: "src/screens/serviceWorkspace.tsx", formats: ["es"], fileName: () => "operations.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom", "react-dom/client"] },
  },
});
const { ServiceWorkspaceCaseScreen } = await import(pathToFileURL(join(screenOutDir, "operations.js")));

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

function fakeServer(overrides = {}) {
  const state = {
    case: serviceCase({
      version: 3, allowed_actions: ["resolve_service_case", "reopen_service_case", "add_case_interaction"], ...overrides,
    }),
    interactions: [],
    notice: "notice-asset-1",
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
      if (state.onGet) return state.onGet();
      return Response.json(state.case, { headers: {
        ETag: `"${state.case.version}"`,
        ...(state.block ? { "X-Service-Closure-Block": state.block } : {}),
        ...(state.notice ? { "X-Service-Notice-Id": state.notice, "X-Service-Notice-State": "delivered",
          "X-Service-Notice-At": "2026-12-15T00:03:00Z" } : {}),
      } });
    }
    if (method === "GET" && url.includes("/interactions")) return Response.json(page(state.interactions));
    if (method === "GET" && /\/(responses|fulfillments)/.test(url)) return Response.json(page());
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
  state.notice = null;
  state.block = nextStatus === "reopened" ? "notice_required" : null;
  state.case = { ...state.case, version: state.case.version + 1, state: nextStatus,
    allowed_actions: nextStatus === "resolved" ? ["reopen_service_case"] : ["add_case_interaction"] };
  return new Response(JSON.stringify(state.case), { status: 200, headers: { ETag: `"${state.case.version}"` } });
}


async function mountScreen(t, fetcher, tab = "history", id = "case-1") {
  const { window } = new JSDOM("<main></main>");
  const { document } = window;
  Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); });
  await act(async () => app.render(createElement(ServiceWorkspaceCaseScreen, {
    path: "/support/" + id, template: "/support/:id", fetcher, identity: null,
  })));
  if (tab === "history") await click("案件歷程");
}

async function click(label) {
  assert.ok(button(label), label + " missing: " + document.body.textContent);
  await act(async () => button(label).click());
}

function posts(requests) { return requests.filter(row => row.method === "POST"); }

for (const [block, text] of [
  ["refund_outcome_pending", "仍待退款結果"], ["refund_ownership_mismatch", "退款歸屬待查"],
  ["technical_result_pending", "仍待技術結果"], ["response_outcome_unknown", "請查原筆發送紀錄"],
  ["notice_required", "尚無本輪通知證據"],
]) {
  test("server reason overrides the intake category: " + block, async t => {
    const { state, fetcher, requests } = fakeServer({ category: "access", allowed_actions: [] });
    state.block = block;
    state.notice = null;
    await mountScreen(t, fetcher);
    assert.ok(button("結案").disabled);
    assert.ok(document.body.textContent.includes(text));
    assert.equal(posts(requests).length, 0);
  });
}

for (const tab of ["history", "work"]) {
  test(tab + " never manufactures evidence or reuses an arbitrary outbound asset", async t => {
    const { state, fetcher, requests } = fakeServer();
    state.notice = null;
    state.interactions.push(outboundInteraction());
    await mountScreen(t, fetcher, tab);
    await fillResolutionForm("resolved", "處置完成");
    assert.ok(button("結案").disabled);
    assert.equal(button("送出聯繫紀錄"), undefined);
    await click("結案");
    assert.equal(posts(requests).length, 0);
  });

  test(tab + " requires a disposition, preserves the exact notice and clears controls on reopen", async t => {
    const { state, fetcher, requests } = fakeServer({ allowed_actions: ["resolve_service_case"] });
    state.interactions.push(outboundInteraction({ content_asset_id: "old-asset" }));
    await mountScreen(t, fetcher, tab);
    assert.ok(button("結案").disabled && button("重開案件").disabled);
    await fillResolutionForm("customer_no_response", "   ");
    assert.ok(button("結案").disabled);
    await fillResolutionForm("customer_no_response", " 已送達，觀察期內沒有回覆 ");
    await click("結案");
    const [resolution] = posts(requests);
    assert.equal(resolution.headers["if-match"], '"3"');
    assert.deepEqual(resolution.body, { resolution_code: "customer_no_response",
      resolution_summary: "已送達，觀察期內沒有回覆", customer_notice_evidence_id: "notice-asset-1" });
    assert.doesNotMatch(document.body.textContent, /仍待退款結果/);
    assert.ok(button("重開案件").disabled);
    await fillReopenForm("same_problem_recurred", "再次無法登入");
    await click("重開案件");
    const reopen = posts(requests)[1];
    assert.equal(reopen.headers["if-match"], '"4"');
    assert.deepEqual(reopen.body, { reason_code: "same_problem_recurred", note: "再次無法登入" });
    assert.equal(document.querySelector('textarea[aria-label="對客處置摘要"]').value, "");
    assert.ok(button("結案").disabled);
    assert.match(document.body.textContent, /尚無本輪通知證據/);
    assert.equal(posts(requests).length, 2);
  });

  test(tab + " stops on 412, compares both versions and requires a fresh decision", async t => {
    const { state, fetcher, requests } = fakeServer();
    await mountScreen(t, fetcher, tab);
    state.case.version++;
    await fillResolutionForm("resolved", "登入已恢復");
    await click("結案");
    assert.equal(posts(requests)[0].headers["if-match"], '"3"');
    assert.match(document.body.textContent, /版本衝突/);
    assert.ok(button("結案").disabled);
    await click("查詢原案");
    assert.match(document.body.textContent, /v3.*v4/);
    assert.equal(button("沿用原請求重試"), undefined);
    await click("核對差異");
    assert.ok(button("結案").disabled);
    assert.equal(document.querySelector('select[aria-label="結案類型"]').value, "");
    assert.equal(posts(requests).length, 1);
  });
}

test("unsupported result leaves no fabricated interaction", async t => {
  const { state, fetcher, requests } = fakeServer();
  state.onResolve = () => Response.json({ status: 422, detail: "客戶已回覆" }, { status: 422 });
  await mountScreen(t, fetcher);
  await fillResolutionForm("customer_no_response", "等待回覆");
  await click("結案");
  assert.match(document.body.textContent, /客戶已回覆/);
  assert.equal(posts(requests).length, 1);
  assert.ok(posts(requests)[0].url.endsWith("/resolution"));
});

for (const kind of ["resolve", "reopen"]) {
  test(kind + " keeps the original request across tabs and replays only after checking the original case", async t => {
    const reopens = kind === "reopen";
    const { state, requests, fetcher } = fakeServer({ state: reopens ? "resolved" : "assigned" });
    const action = reopens ? "onReopen" : "onResolve";
    state[action] = () => Response.json({ status: 503, detail: "unknown" }, { status: 503 });
    await mountScreen(t, fetcher);
    if (reopens) await fillReopenForm("resolution_incomplete", "原因尚未查明");
    else await fillResolutionForm("resolved", "已確認處置");
    await click(reopens ? "重開案件" : "結案");
    await click("處理與履約");
    assert.match(document.body.textContent, /結果未知/);
    assert.ok(button("結案").disabled && button("重開案件").disabled);
    assert.equal(button("沿用原請求重試"), undefined);
    state.onGet = () => { throw new TypeError("offline"); };
    await click("查詢原案");
    assert.equal(button("沿用原請求重試"), undefined);
    state.onGet = null;
    state[action] = null;
    await click("查詢原案");
    await click("沿用原請求重試");
    const commands = posts(requests);
    assert.equal(commands.length, 2);
    assert.ok(commands[0].headers["idempotency-key"]);
    assert.deepEqual(commands[1], commands[0]);
  });
}

test("real TestClient specialist projection supports both tabs without exposing timeline assets", async t => {
  const cwd = fileURLToPath(new URL("../../../", import.meta.url));
  const data = JSON.parse(execFileSync("python3", ["-B", "-c",
    "import json; from qa.test_ux_v4_service import specialist_projection; print(json.dumps(specialist_projection()))"],
    { cwd, encoding: "utf8", env: { ...process.env, PYTHONPATH: "apps/api/src:." } }));
  assert.ok(data.interactions.items.length);
  assert.equal(data.interactions.items[0].content_asset_id, undefined);
  assert.ok(!data.case.allowed_actions.includes("add_case_interaction"));
  const commands = [];
  const fetcher = async (input, init) => {
    if (init?.method === "POST") {
      commands.push(JSON.parse(init.body));
      return Response.json({ status: 422, detail: "fixture" }, { status: 422 });
    }
    for (const path of ["interactions", "responses", "fulfillments"]) {
      if (input.includes("/" + path)) return Response.json(data[path] ?? page());
    }
    return Response.json(data.case, { headers: data.headers });
  };
  await mountScreen(t, fetcher, "work", data.case.id);
  for (const tab of ["處理與履約", "案件歷程"]) {
    await click(tab);
    await fillResolutionForm("resolved", "獨立複查完成");
    await click("結案");
    assert.equal(commands.at(-1).customer_notice_evidence_id, data.expected);
  }
  assert.equal(commands.length, 2);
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

test("a failed second lookup invalidates the prior replay decision", async t => {
  const { state, fetcher, requests } = fakeServer();
  state.onResolve = () => { throw new TypeError("offline"); };
  await mountScreen(t, fetcher);
  await fillResolutionForm("resolved", "核對原案");
  await click("結案");
  await click("查詢原案");
  assert.ok(button("沿用原請求重試"));
  state.onGet = () => { throw new TypeError("offline"); };
  await click("查詢原案");
  assert.equal(button("沿用原請求重試"), undefined);
  state.onGet = null;
  state.case.allowed_actions = [];
  await click("查詢原案");
  assert.equal(button("沿用原請求重試"), undefined);
  assert.equal(posts(requests).length, 1);
});

test("a replacement notice never changes an unknown request", async t => {
  const { state, fetcher, requests } = fakeServer();
  state.onResolve = () => { throw new TypeError("response lost"); };
  await mountScreen(t, fetcher, "work");
  await fillResolutionForm("resolved", "原通知");
  await click("結案");
  state.notice = "another-asset";
  await click("查詢原案");
  assert.equal(button("沿用原請求重試"), undefined);
  assert.equal(posts(requests).length, 1);
});
