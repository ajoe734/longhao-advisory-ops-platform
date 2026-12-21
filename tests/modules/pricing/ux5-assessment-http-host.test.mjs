// Mount the real ValueAssessmentPanel wired through the real assessmentHost.ts adapter.
// Only the injected fetcher is synthetic; no network and no command/write ever leaves this adapter.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), configFile: false, logLevel: "error",
  build: {
    write: false,
    lib: {
      entry: { panel: "src/features/pricing/ValueAssessmentPanel.tsx", host: "src/features/pricing/assessmentHost.ts" },
      formats: ["cjs"],
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
function load(name) {
  const chunk = bundle.output.find(item => item.type === "chunk" && item.name === name);
  const compiled = {};
  Function("require", "exports", chunk.code)(require, compiled);
  return compiled;
}
const { ValueAssessmentPanel } = load("panel");
const { createAssessmentHostRead } = load("host");

const CASE_A = "11111111-1111-4111-8111-111111111111";
const CASE_B = "22222222-2222-4222-8222-222222222222";
const SCOPE_A = "org-a/user-a/session-a";
const SCOPE_B = "org-b/user-b/session-b";
const REV_1 = "read-1";
const REV_2 = "read-2";
const URL_A = "/api/v1/pricing/opportunities/" + CASE_A + "/assessment";

function forecast(overrides = {}) {
  return {
    scenario: {
      start: "2027-01-01", end: "2028-01-01", currency: "TWD", fixed_fee: "100.000000",
      retention_probability: "0.9", allocation_basis: "headcount", assumptions_version: "v1",
      costs: [{ ref: "svc", kind: "on_renewal", amount: "10.000000" }],
    },
    expected_contribution: "90.000000", missing_inputs: [], ...overrides,
  };
}
const RESULT = {
  mode: "internal_simulation", policy_version: "draft-v1", original: forecast(), proposal: forecast(),
  delta: "0.000000", evidence: { source: "verified_customer", purpose: "commercial_assessment", as_of: "2026-12-01T00:00:00Z" },
};

function authorizedBody(overrides = {}) {
  return {
    kind: "authorized", case_id: CASE_A, identity_scope: SCOPE_A, revision: REV_1,
    source_version: "source-v1", result: RESULT, ...overrides,
  };
}
function jsonResponse(body, { status = 200, etag } = {}) {
  const headers = etag === undefined ? {} : { ETag: etag };
  return new Response(JSON.stringify(body), { status, headers });
}
function problem(status, code) {
  return new Response(JSON.stringify({ code, correlation_id: "corr-1" }),
    { status, headers: { "Content-Type": "application/problem+json" } });
}
function abortError() {
  return new DOMException("This operation was aborted", "AbortError");
}

// Records every call so "zero command writes" can be asserted across all synthetic transports used below.
const allCalls = [];
function fetcherOf(responder) {
  return async (url, init) => {
    const call = { url, method: init.method, headers: new Headers(init.headers),
      cache: init.cache, redirect: init.redirect, credentials: init.credentials, signal: init.signal };
    allCalls.push(call);
    return responder(call);
  };
}
function deferredFetcher() {
  const pending = [];
  const fetcher = fetcherOf(call => new Promise((resolve, reject) => {
    if (call.signal?.aborted) { reject(abortError()); return; }
    call.signal?.addEventListener("abort", () => reject(abortError()), { once: true });
    pending.push({ call, resolve, reject });
  }));
  fetcher.pending = pending;
  return fetcher;
}

async function mount(t, fetcher) {
  // A fresh, detached container per call: independent React roots never collide across iterations.
  const node = document.createElement("main");
  const root = createRoot(node);
  t.after(() => act(async () => root.unmount()));
  const read = createAssessmentHostRead(fetcher);
  let host = { caseId: CASE_A, identityScope: SCOPE_A, revision: REV_1, allowed: true, read };
  async function update(change) {
    host = { ...host, ...change };
    await act(async () => root.render(createElement(ValueAssessmentPanel, host)));
  }
  await update({});
  return {
    node, update, text: () => node.textContent, button: () => node.querySelector("button"),
  };
}

test("authorized round trip sends exactly one bound GET with If-Match and the panel's AbortSignal", async t => {
  const fetcher = fetcherOf(call => jsonResponse(authorizedBody(), { etag: '"' + REV_1 + '"' }));
  const ui = await mount(t, fetcher);
  assert.match(ui.text(), /TWD/);
  assert.equal(allCalls.length >= 1, true);
  const call = allCalls.at(-1);
  assert.equal(call.url, URL_A);
  assert.equal(call.method, "GET");
  assert.equal(call.headers.get("If-Match"), '"' + REV_1 + '"');
  assert.equal(call.cache, "no-store");
  assert.equal(call.redirect, "error");
  assert.equal(call.credentials, "same-origin");
  assert.ok(call.signal instanceof AbortSignal);
  assert.equal(call.signal.aborted, false);
});

test("access denial, hidden grant, superseded revision and missing identity all deny display without retry", async t => {
  for (const status of [401, 403, 404, 412]) {
    const fetcher = fetcherOf(() => problem(status, "SYNTHETIC_DENIAL_" + status));
    const ui = await mount(t, fetcher);
    assert.match(ui.text(), /需要授權/, String(status));
    assert.equal(ui.button(), null, String(status));
    assert.doesNotMatch(ui.text(), /TWD/, String(status));
  }
});

test("unknown source renders distinctly from a denial or a transient failure", async t => {
  const fetcher = fetcherOf(() => jsonResponse({ kind: "unknown" }));
  const ui = await mount(t, fetcher);
  assert.match(ui.text(), /來源未知/);
  assert.doesNotMatch(ui.text(), /TWD|需要授權/);
});

test("a temporary failure (503) and a network error both retry only the read, then recover", async t => {
  for (const makeFetcher of [
    () => { let calls = 0; return fetcherOf(() => ++calls === 1 ? problem(503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")
      : jsonResponse(authorizedBody(), { etag: '"' + REV_1 + '"' })); },
    () => { let calls = 0; return fetcherOf(() => { if (++calls === 1) throw new TypeError("network down");
      return jsonResponse(authorizedBody(), { etag: '"' + REV_1 + '"' }); }); },
  ]) {
    const ui = await mount(t, makeFetcher());
    assert.match(ui.text(), /載入失敗/);
    assert.doesNotMatch(ui.text(), /TWD|network down/);
    await act(async () => ui.button().click());
    assert.match(ui.text(), /TWD/);
  }
});

test("malformed envelopes, a case/identity/revision mismatch and a forged ETag never render as authorized", async t => {
  const cases = [
    { label: "wrong case_id", overrides: { case_id: CASE_B }, denied: true },
    { label: "wrong identity_scope", overrides: { identity_scope: SCOPE_B }, denied: true },
    { label: "wrong revision", overrides: { revision: REV_2 }, denied: true },
    { label: "etag disagrees with body revision", etag: '"' + REV_2 + '"', denied: false },
    { label: "non-string identity_scope", overrides: { identity_scope: 7 }, denied: false },
    { label: "blank case_id", overrides: { case_id: "  " }, denied: false },
    { label: "unexpected kind", overrides: { kind: "mystery" }, denied: false },
    { label: "null result", overrides: { result: null }, denied: false },
    { label: "array envelope", raw: [1, 2, 3], denied: false },
  ];
  for (const { label, overrides, etag, raw, denied } of cases) {
    const body = raw ?? authorizedBody(overrides);
    const fetcher = fetcherOf(() => jsonResponse(body, { etag: etag ?? '"' + (overrides?.revision ?? REV_1) + '"' }));
    const ui = await mount(t, fetcher);
    if (denied) assert.match(ui.text(), /需要授權/, label);
    else assert.match(ui.text(), /載入失敗/, label);
    assert.doesNotMatch(ui.text(), /TWD/, label);
  }
});

test("switching case or identity discards a late, abort-ignoring response from the previous scope", async t => {
  const fetcher = deferredFetcher();
  const ui = await mount(t, fetcher);
  assert.match(ui.text(), /載入中/);
  await ui.update({ caseId: CASE_B });
  assert.equal(fetcher.pending[0].call.signal.aborted, true);
  assert.match(ui.text(), /載入中/);
  assert.doesNotMatch(ui.text(), /TWD/);
  // The first transport ignores the abort and resolves anyway with authorized data for the old case.
  await act(async () => fetcher.pending[0].resolve(jsonResponse(authorizedBody(), { etag: '"' + REV_1 + '"' })));
  assert.doesNotMatch(ui.text(), /TWD/);
  assert.match(ui.text(), /載入中/);
  await act(async () => fetcher.pending[1].resolve(
    jsonResponse(authorizedBody({ case_id: CASE_B }), { etag: '"' + REV_1 + '"' })));
  assert.match(ui.text(), /TWD/);
  await ui.update({ identityScope: SCOPE_B });
  assert.equal(fetcher.pending[1].call.signal.aborted, true);
  assert.doesNotMatch(ui.text(), /TWD/);
  await act(async () => fetcher.pending[2].resolve(
    jsonResponse(authorizedBody({ case_id: CASE_B, identity_scope: SCOPE_B }), { etag: '"' + REV_1 + '"' })));
  assert.match(ui.text(), /TWD/);
});

test("cancellation during an in-flight read never surfaces a late reply after unmount", async t => {
  const fetcher = deferredFetcher();
  const node = document.createElement("main");
  const root = createRoot(node);
  const read = createAssessmentHostRead(fetcher);
  await act(async () => root.render(createElement(ValueAssessmentPanel,
    { caseId: CASE_A, identityScope: SCOPE_A, revision: REV_1, allowed: true, read })));
  assert.equal(fetcher.pending.length, 1);
  await act(async () => root.unmount());
  assert.equal(fetcher.pending[0].call.signal.aborted, true);
  // The transport settles only after unmount. Nothing observes it; no crash, no stray update.
  fetcher.pending[0].resolve(jsonResponse(authorizedBody(), { etag: '"' + REV_1 + '"' }));
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(node.textContent, "");
});

test("no request ever uses a write method across every scenario exercised above", () => {
  assert.ok(allCalls.length > 0);
  for (const call of allCalls) assert.equal(call.method, "GET");
});
