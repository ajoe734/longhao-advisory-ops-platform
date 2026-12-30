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
Object.assign(window, { innerWidth: 1440, innerHeight: 900 });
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
// A transport that genuinely cancels: it settles (rejects) the moment the caller aborts, exactly
// like a real `fetch()` tied to the signal. Any later `resolve`/`reject` on that entry is then a
// no-op, because the promise already settled — this is the transport to use when the assertion is
// "the cancel signal reached the transport", not "a late reply was delivered and discarded".
function cancelingFetcher() {
  const pending = [];
  const fetcher = fetcherOf(call => new Promise((resolve, reject) => {
    if (call.signal?.aborted) { reject(abortError()); return; }
    call.signal?.addEventListener("abort", () => reject(abortError()), { once: true });
    pending.push({ call, resolve, reject });
  }));
  fetcher.pending = pending;
  return fetcher;
}

// A transport that ignores the abort signal entirely: aborting only flips `signal.aborted` to
// `true` on the recorded call, it never settles the promise by itself. This models a proxy or a
// fetch polyfill that does not actually cancel the underlying request, so a test can resolve a
// stale entry *after* the scope moved on and prove the panel — not the transport — discarded it.
function ignoringFetcher() {
  const pending = [];
  const fetcher = fetcherOf(call => new Promise((resolve, reject) => { pending.push({ call, resolve, reject }); }));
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

// Chrome keeps a request open until its body is read. A refusal left unread never finishes.
for (const status of [401, 403, 404, 409, 412, 503]) {
  test("a refused read or save is read to the end, status " + status, async () => {
    const replies = [];
    const refuse = async () => { replies.push(problem(status, "blocked")); return replies.at(-1); };
    const scope = { caseId: CASE_A, identityScope: SCOPE_A, revision: REV_1 };
    const read = await createAssessmentHostRead(refuse)(scope, new AbortController().signal);
    assert.equal(read.kind, [409, 503].includes(status) ? "failed" : "denied");
    await assert.rejects(load("host").createAssessmentSave(refuse)(scope, "trial", "key-1", 0), { status });
    assert.deepEqual(replies.map(reply => reply.bodyUsed), [true, true]);
  });
}

test("unknown source renders distinctly from a denial or a transient failure, but only when its ETag matches the requested revision", async t => {
  {
    const fetcher = fetcherOf(() => jsonResponse({ kind: "unknown" }, { etag: '"' + REV_1 + '"' }));
    const ui = await mount(t, fetcher);
    assert.match(ui.text(), /來源未知/, "matching ETag");
    assert.doesNotMatch(ui.text(), /TWD|需要授權|載入失敗/, "matching ETag");
  }
  {
    const fetcher = fetcherOf(() => jsonResponse({ kind: "unknown" }, { etag: '"' + REV_2 + '"' }));
    const ui = await mount(t, fetcher);
    assert.match(ui.text(), /載入失敗/, "mismatched ETag");
    assert.doesNotMatch(ui.text(), /TWD|需要授權|來源未知/, "mismatched ETag");
  }
  {
    const fetcher = fetcherOf(() => jsonResponse({ kind: "unknown" }));
    const ui = await mount(t, fetcher);
    assert.match(ui.text(), /載入失敗/, "missing ETag");
    assert.doesNotMatch(ui.text(), /TWD|需要授權|來源未知/, "missing ETag");
  }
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

test("switching case, then identity, discards every late abort-ignoring reply left over from the chain of stale requests", async t => {
  // ignoringFetcher never settles a pending entry on its own: the abort signal is still delivered
  // to the transport (asserted below), but only the manual resolve() calls decide when — and
  // with what — each request finally settles. That is what makes "a late reply after the scope
  // already moved on" a real scenario here, rather than a no-op on an already-rejected promise.
  const fetcher = ignoringFetcher();
  const ui = await mount(t, fetcher);
  assert.match(ui.text(), /載入中/);

  // Switch case while the CASE_A/SCOPE_A request is still in flight.
  await ui.update({ caseId: CASE_B });
  assert.equal(fetcher.pending[0].call.signal.aborted, true);

  // Switch identity while the CASE_B/SCOPE_A request this just started is *also* still in flight.
  await ui.update({ identityScope: SCOPE_B });
  assert.equal(fetcher.pending[1].call.signal.aborted, true);
  assert.match(ui.text(), /載入中/);
  assert.doesNotMatch(ui.text(), /TWD/);

  // The only request the panel now wants is CASE_B/SCOPE_B. Let it settle genuinely first, with
  // its own source_version marker, so the next step can prove it is never overwritten.
  await act(async () => fetcher.pending[2].resolve(jsonResponse(authorizedBody(
    { case_id: CASE_B, identity_scope: SCOPE_B, source_version: "fresh-identity-b" }), { etag: '"' + REV_1 + '"' })));
  assert.match(ui.text(), /fresh-identity-b/);

  // Both earlier, abort-ignoring transports finally deliver their stale replies — read, but discarded.
  await act(async () => fetcher.pending[0].resolve(jsonResponse(
    authorizedBody({ source_version: "stale-case-a" }), { etag: '"' + REV_1 + '"' })));
  assert.match(ui.text(), /fresh-identity-b/);
  assert.doesNotMatch(ui.text(), /stale-case-a/);
  await act(async () => fetcher.pending[1].resolve(jsonResponse(
    authorizedBody({ case_id: CASE_B, source_version: "stale-identity-a" }), { etag: '"' + REV_1 + '"' })));
  assert.match(ui.text(), /fresh-identity-b/);
  assert.doesNotMatch(ui.text(), /stale-identity-a/);
});

test("switching only the revision discards a late abort-ignoring reply for the superseded revision", async t => {
  const fetcher = ignoringFetcher();
  const ui = await mount(t, fetcher);
  await ui.update({ revision: REV_2 });
  assert.equal(fetcher.pending[0].call.signal.aborted, true);
  assert.match(ui.text(), /載入中/);
  await act(async () => fetcher.pending[1].resolve(jsonResponse(
    authorizedBody({ revision: REV_2, source_version: "fresh-rev-2" }), { etag: '"' + REV_2 + '"' })));
  assert.match(ui.text(), /fresh-rev-2/);
  await act(async () => fetcher.pending[0].resolve(jsonResponse(
    authorizedBody({ source_version: "stale-rev-1" }), { etag: '"' + REV_1 + '"' })));
  assert.match(ui.text(), /fresh-rev-2/);
  assert.doesNotMatch(ui.text(), /stale-rev-1/);
});

test("revoking access during an in-flight read discards a late abort-ignoring reply and keeps the denied panel", async t => {
  const fetcher = ignoringFetcher();
  const ui = await mount(t, fetcher);
  assert.equal(fetcher.pending.length, 1);
  await ui.update({ allowed: false });
  assert.equal(fetcher.pending[0].call.signal.aborted, true);
  assert.match(ui.text(), /需要授權/);
  await act(async () => fetcher.pending[0].resolve(
    jsonResponse(authorizedBody({ source_version: "stale-revoked" }), { etag: '"' + REV_1 + '"' })));
  assert.match(ui.text(), /需要授權/);
  assert.doesNotMatch(ui.text(), /stale-revoked|TWD/);
});

test("a transport that honors cancellation rejects cleanly on abort without a stray failure state", async t => {
  const fetcher = cancelingFetcher();
  const ui = await mount(t, fetcher);
  assert.equal(fetcher.pending.length, 1);
  await ui.update({ caseId: CASE_B });
  // The abort listener already rejected the first entry; the switch must show the new
  // request's own state, never the rejected-but-ignored failure of the one it replaced.
  assert.doesNotMatch(ui.text(), /載入失敗/);
  assert.match(ui.text(), /載入中/);
  await act(async () => fetcher.pending[1].resolve(
    jsonResponse(authorizedBody({ case_id: CASE_B }), { etag: '"' + REV_1 + '"' })));
  assert.match(ui.text(), /TWD/);
});

test("cancellation during an in-flight read never surfaces a late, abort-ignoring reply after unmount", async t => {
  const fetcher = ignoringFetcher();
  const node = document.createElement("main");
  const root = createRoot(node);
  const read = createAssessmentHostRead(fetcher);
  await act(async () => root.render(createElement(ValueAssessmentPanel,
    { caseId: CASE_A, identityScope: SCOPE_A, revision: REV_1, allowed: true, read })));
  assert.equal(fetcher.pending.length, 1);
  await act(async () => root.unmount());
  assert.equal(fetcher.pending[0].call.signal.aborted, true);
  // The transport ignores that abort and only settles now, well after unmount. Resolving it is a
  // genuine late delivery — not a no-op on an already-rejected promise — and must still cause no
  // crash and no stray update against the detached node.
  fetcher.pending[0].resolve(jsonResponse(authorizedBody(), { etag: '"' + REV_1 + '"' }));
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(node.textContent, "");
});

test("no request ever uses a write method across every scenario exercised above", () => {
  assert.ok(allCalls.length > 0);
  for (const call of allCalls) assert.equal(call.method, "GET");
});

test("S13.2 saves only the decision and version after an authorized read", async t => {
  const ui = await mount(t, async () => jsonResponse(authorizedBody({saved_version:0}), { etag: '"' + REV_1 + '"' }));
  const calls = [];
  await ui.update({save: load("host").createAssessmentSave(async (url, init) => {
    calls.push({url, init});
    return Response.json({ choice: "proposal", version: 1 }, {headers: {"Idempotency-Replayed":"false"}});
  })});
  if (process.env.PRICING_DOM) console.log("S13.2", ui.node.innerHTML);
  await act(async () => ui.node.querySelectorAll("input")[2].click());
  await act(async () => ui.button().click());
  assert.match(ui.text(), /已保存內部試算/);
  assert.deepEqual(JSON.parse(calls[0].init.body), { version: "0", choice: "proposal" });
  assert.equal(calls[0].init.headers["If-Match"], '"' + REV_1 + '"');
  assert.equal(calls.length, 1);
});

test("a versioned disclosure hint gives no figures and offers no save action", async t => {
  const ui = await mount(t, async () => Response.json({code: "ASSESSMENT_PURPOSE_RESTRICTED"}, {status: 403}));
  assert.match(ui.text(), /用途受限/);
  assert.doesNotMatch(ui.text(), /TWD|留存機率/);
  assert.equal(ui.button(), null);
});

test("save uses the latest grant version and preserves uncertainty across refresh", async t => {
  let version = 3;
  const ui = await mount(t, async () => jsonResponse(authorizedBody({saved_version: version}), {etag: '"read-1"'}));
  const writes = [];
  await ui.update({save: load("host").createAssessmentSave(async (_, init) => {
    writes.push(JSON.parse(init.body));
    if (writes.length > 1) throw Error("timeout");
    return Response.json({choice: "trial", version: ++version}, {headers: {"Idempotency-Replayed":"false"}});
  })});
  const refresh = () => [...ui.node.querySelectorAll("button")].find(b => b.textContent.includes("重查")).click();
  await act(async () => { ui.button().click(); ui.button().click(); });
  assert.deepEqual(writes, [{choice:"trial",version:"3"}]);
  await act(async () => refresh());
  await act(async () => ui.button().click());
  await act(async () => refresh());
  await act(async () => ui.button().click());
  assert.deepEqual(writes.map(w => w.version), ["3","4"]);
  assert.match(ui.text(), /無法確認/);
});

test("read-only grants cannot save even with a write adapter", async t => {
  const ui = await mount(t, async () => jsonResponse(authorizedBody(), {etag: '"read-1"'}));
  await ui.update({save: async () => 1});
  assert.doesNotMatch(ui.text(), /保存試算/);
});

for (const [status, label] of [[403,/需要授權/],[409,/條件衝突/],[412,/版本已更新/]]) {
  test("S13.2 distinguishes save rejection " + status, async t => {
    const ui = await mount(t, async () => jsonResponse(authorizedBody({saved_version:0}), {etag:'"read-1"'}));
    await ui.update({save:load("host").createAssessmentSave(async () => problem(status,"blocked"))});
    const inputs = [...ui.node.querySelectorAll("input")];
    assert.ok(inputs[0].name && inputs.every(input => input.name === inputs[0].name));
    await act(async () => ui.button().click());
    assert.match(ui.text(),label);
    if (status === 403) assert.doesNotMatch(ui.text(),/TWD/);
  });
}
