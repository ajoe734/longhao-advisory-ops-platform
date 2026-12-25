// UX5-DECISION-DEV: contract-layer and real-component evidence for the formal
// DecisionDetails entry point (apps/admin/src/features/decision/{api.ts,
// DecisionDetails.tsx}).
//
// UX5-DECISION keeps its own real-browser acceptance; this file only proves,
// first through DecisionApi (the exact boundary DecisionDetails.tsx calls)
// and then through the real, jsdom-mounted DecisionDetails component (the
// same build-then-require idiom already used by
// tests/modules/audit/ux5-read-recovery.test.mjs and
// tests/modules/ownership_pool/ux5-claim-inflight.test.mjs), that:
//   - a denied request (negative permission) surfaces as a typed, readable
//     DecisionProblem instead of being swallowed or crashing the client, and
//     the mounted detail view shows no case content for it;
//   - a stale version (412) and a not-yet-confirmed source query (503,
//     retryable) are both distinguishable DecisionProblem shapes, and a
//     retry of the exact same action/idempotency key against the same case
//     recovers cleanly -- the mounted component's retry button resends the
//     identical attempt, and the operator's typed draft is never silently
//     cleared by either failure;
//   - the new per-conflict resolution_reason field (UX5 gap: preserving the
//     supervisor's verification conclusion for an isolated version) passes
//     through DecisionApi unchanged, and a persisted source_block renders
//     its reason/source time and clears once the case recovers.
import assert from "node:assert/strict";
import test from "node:test";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { DecisionApi, DecisionProblem } from "../../../apps/admin/src/features/decision/api.ts";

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
const outDir = await mkdtemp(join(adminRoot, "node_modules/.decision-details-test-"));
test.after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root: adminRoot, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { inbox: "src/features/decision/DecisionInbox.tsx", details: "src/features/decision/DecisionDetails.tsx", api: "src/features/decision/api.ts" },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { DecisionInbox } = nodeRequire(join(outDir, "inbox.cjs"));
const { DecisionDetails } = nodeRequire(join(outDir, "details.cjs"));
const { DecisionApi: BuiltDecisionApi } = nodeRequire(join(outDir, "api.cjs"));

const problem = (status, code, detail, extra = {}) =>
  Response.json({ type: "about:blank", title: code, status, code, detail, correlation_id: "corr-1", ...extra }, { status });

test("negative permission on the formal entry point surfaces as a readable, typed denial", async () => {
  const api = new DecisionApi(async () => problem(403, "DECISION_ACCESS_DENIED", "需要有效研究職務及其授權範圍。"));
  await assert.rejects(() => api.get("case-1"), (error) => (
    error instanceof DecisionProblem && error.status === 403 && error.problem.code === "DECISION_ACCESS_DENIED"
    && error.message === "需要有效研究職務及其授權範圍。"
  ));
});

test("a stale version (412) is distinguishable from an unknown, retryable source query (503)", async () => {
  const stale = new DecisionApi(async () => problem(412, "DECISION_VERSION_STALE", "案件已更新，請重新載入。"));
  await assert.rejects(() => stale.act("case-1", '"3"', "k", { action: "take", reason: "r" }), (error) => (
    error instanceof DecisionProblem && error.status === 412
  ));

  const unknown = new DecisionApi(async () => problem(503, "DECISION_SOURCE_QUERY_UNKNOWN", "會員來源目前無法查核，請稍後重試。", { retryable: true }));
  await assert.rejects(() => unknown.act("case-1", '"3"', "k", { action: "supplement", reason: "r" }), (error) => (
    error instanceof DecisionProblem && error.status === 503 && error.problem.code === "DECISION_SOURCE_QUERY_UNKNOWN"
  ));
});

test("retrying the exact same action and idempotency key after an unknown source query recovers the same case", async () => {
  const calls = [];
  let attempt = 0;
  const api = new DecisionApi(async (url, options) => {
    calls.push({ url, options });
    attempt += 1;
    if (attempt === 1) return problem(503, "DECISION_SOURCE_QUERY_UNKNOWN", "請稍後重試。", { retryable: true });
    return Response.json({ id: "case-1", version: 4, review_case_id: "review-1" }, { headers: { ETag: '"4"' } });
  });
  const body = { action: "supplement", reason: "合成重送" };
  await assert.rejects(() => api.act("case-1", '"3"', "retry-key", body));
  const recovered = await api.act("case-1", '"3"', "retry-key", body);
  assert.equal(recovered.id, "case-1");
  assert.equal(recovered.review_case_id, "review-1");
  assert.equal(calls.length, 2);
  for (const call of calls) {
    assert.equal(call.url, "/api/v1/decision-cases/case-1/actions");
    assert.equal(call.options.headers["Idempotency-Key"], "retry-key");
    assert.equal(call.options.headers["If-Match"], '"3"');
    assert.deepEqual(JSON.parse(call.options.body), body);
  }
});

test("the per-conflict verification conclusion (resolution_reason) passes through unchanged", async () => {
  const conflict = {
    payload_sha256: "a".repeat(64), event_version: 2, received_at: "2026-12-12T10:00:00Z",
    resolved_at: "2026-12-12T10:05:00Z", resolution_reason: "已核對來源時間與法人，確認原版正確",
  };
  const pending = {
    payload_sha256: "b".repeat(64), event_version: 3, received_at: "2026-12-12T10:10:00Z",
    resolved_at: null, resolution_reason: null,
  };
  const api = new DecisionApi(async () => Response.json(
    { id: "case-1", version: 5, conflicts: [conflict, pending], conflict_pending: true },
    { headers: { ETag: '"5"' } },
  ));
  const { value, etag } = await api.get("case-1");
  assert.equal(etag, '"5"');
  assert.deepEqual(value.conflicts, [conflict, pending]);
  assert.equal(value.conflicts[0].resolution_reason, "已核對來源時間與法人，確認原版正確");
  assert.equal(value.conflicts[1].resolution_reason, null);
});

// Everything below actually mounts the real DecisionDetails component (not a
// stub). The api-level tests above only proved DecisionApi's contract
// shapes; these prove the negative-permission and recovery behaviour the
// real component renders.
const uid = (n) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");

function baseCase(overrides = {}) {
  const event = {
    event_id: uid(1), event_version: 1, payload_sha256: "a".repeat(64),
    portfolio: {
      kind: "member", portfolio_ref: "MEMBER-SYN-01", agent_ref: "AGENT-SYN-MEMBER",
      agent_ref_version: "1", owner_ref: uid(2), pool_ref: null,
    },
    instrument: { market: "TWSE", instrument_code: "2317" },
    decision_type: "entry", rationale: "合成理由", data_at: "2026-12-12T08:00:00.000000Z",
    decided_at: "2026-12-12T09:00:00.000000Z", executed_at: null, research_at: null,
    before: [], after: [{ instrument: { market: "TWSE", instrument_code: "2317" }, weight_pct: "8" }],
    evidence: [{ asset_id: uid(3), sha256: "b".repeat(64) }],
  };
  return {
    id: uid(4), version: 1, state: "received", event, received_at: "2026-12-12T09:05:00.000000Z",
    changes: [{ instrument: event.instrument, before_pct: "0", after_pct: "8", delta_pct: "8" }],
    owner_actor_id: null, review_case_id: null, assigned_analyst_id: null, eligible_analysts: [],
    allowed_actions: ["take"], linked_research: null, formal_research: [], member_binding: null,
    conflicts: [], conflict_pending: false, timeline: [], source_block: null,
    ...overrides,
  };
}
const sourceStatus = () => ({
  decision_case_id: uid(4), case_version: 1, checked_at: "2026-12-12T10:30:00.000000Z",
  source: { state: "current", reason_code: null, source_time: null, source_version: null },
  evidence: [], receipt_count: 0, receipts: [],
  impact: { state: "none", unsigned_reports: 0, signed_reports: 0, publications: [] }, excluded_research: [],
});
const withEtag = (value, headers = {}) =>
  Response.json(value, { headers: { ETag: `"${value.version}"`, ...headers } });

function source() {
  const reads = [];
  const fetcher = (_url, _options = {}) => {
    // The read-only source status has its own cases in ux5-source-repair-screen.test.mjs.
    if (_url.endsWith("/source-status")) return Promise.resolve(Response.json(sourceStatus()));
    const { promise, resolve, reject } = Promise.withResolvers();
    reads.push({
      url: _url, options: _options,
      succeed: (value, headers) => act(async () => resolve(withEtag(value, headers))),
      fail: (message) => act(async () => reject(new Error(message))),
      problem: (status, code, detail, extra = {}) => act(async () => resolve(Response.json(
        { type: "about:blank", title: code, status, code, detail, correlation_id: "corr-1", ...extra }, { status },
      ))),
    });
    return promise;
  };
  const take = (count = 1) => reads.splice(0, count);
  return { api: new BuiltDecisionApi(fetcher), fetcher, take };
}

const page = () => document.body.textContent;
const alertText = () => document.querySelector('[role="alert"]')?.textContent ?? null;
// React tracks each controlled element's "last known value" on the instance;
// writing `.value =` directly leaves that tracker unaware a change happened,
// so the dispatched event is ignored. Go through the native prototype setter
// instead, exactly as @testing-library/react's fireEvent does.
function setNativeValue(element, value) {
  const proto = Object.getPrototypeOf(element);
  const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set
    ?? Object.getOwnPropertyDescriptor(Object.getPrototypeOf(proto), "value")?.set;
  setter.call(element, value);
}
async function choose(select, value) {
  setNativeValue(select, value);
  await act(async () => select.dispatchEvent(new window.Event("change", { bubbles: true })));
}
async function type(textarea, value) {
  setNativeValue(textarea, value);
  await act(async () => textarea.dispatchEvent(new window.Event("input", { bubbles: true })));
}
function field(labelText) {
  const label = [...document.querySelectorAll("label")].find((item) => item.textContent.startsWith(labelText));
  assert.ok(label, "找不到欄位 " + labelText);
  return label.querySelector("select, textarea");
}
async function click(label, within = document) {
  const button = [...within.querySelectorAll("button")].find((item) => item.textContent.startsWith(label));
  assert.ok(button && !button.disabled, "可操作的按鈕 " + label);
  await act(async () => button.click());
}

async function mount(t) {
  const app = createRoot(document.querySelector("main"));
  const render = (api, id = uid(4)) => act(async () => app.render(createElement(DecisionDetails, {
    api, id, onChanged: () => {}, onClose: () => {},
  })));
  t.after(async () => { await act(async () => app.unmount()); });
  return { render };
}

test("negative permission on the mounted detail view shows no case facts and a retry that re-reads the case", async (t) => {
  const { render } = await mount(t);
  const { api, take } = source();
  await render(api);
  const [first] = take();
  assert.equal(first.url, `/api/v1/decision-cases/${uid(4)}`);
  await first.problem(403, "DECISION_ACCESS_DENIED", "需要有效研究職務及其授權範圍。");
  assert.match(alertText(), /需要有效研究職務及其授權範圍/);
  assert.doesNotMatch(page(), /事件 SHA-256|決策與持倉/, "a denied request must not leak any case content");
  await click("重新載入案件");
  const [retry] = take();
  assert.equal(retry.url, first.url);
});

test("a stale version (412) keeps the operator's typed draft and shows the old/new version instead of clearing it", async (t) => {
  const { render } = await mount(t);
  const { api, take } = source();
  await render(api);
  const [initial] = take();
  await initial.succeed(baseCase({ allowed_actions: ["take"] }));
  await choose(field("選擇操作"), "take");
  const draftReason = "操作人輸入中的草稿理由";
  await type(field("操作原因"), draftReason);
  await click("確認送出");
  const [attempt] = take();
  await attempt.problem(412, "DECISION_VERSION_STALE", "案件已更新，請重新載入。");
  const [reget] = take();
  await reget.succeed(baseCase({ version: 3, allowed_actions: ["take"] }));
  assert.match(page(), /案件已從 v1 更新到 v3/);
  assert.equal(field("操作原因").value, draftReason, "the stale-version reload must not silently clear the draft");
});

test("an unknown source-authority query during an action keeps the draft and the failure visible, then the identical retry recovers", async (t) => {
  const { render } = await mount(t);
  const { api, take } = source();
  await render(api);
  const [initial] = take();
  const original = baseCase({ allowed_actions: ["supplement"] });
  await initial.succeed(original);
  await choose(field("選擇操作"), "supplement");
  const draftReason = "合成補研理由";
  await type(field("操作原因"), draftReason);
  await click("確認送出");
  const [attempt] = take();
  await attempt.problem(503, "DECISION_SOURCE_QUERY_UNKNOWN", "會員來源目前無法查核，請稍後重試。", { retryable: true });
  assert.match(alertText(), /會員來源目前無法查核/, "the unknown-query failure must stay visible, not just offer a bare retry");
  assert.equal(field("操作原因").value, draftReason, "an unknown-query failure must not clear the draft");
  await click("查看原筆目前狀態");
  const [lookup] = take();
  await lookup.succeed(original);
  await click("重送原操作");
  const [retry] = take();
  assert.equal(retry.options.body, attempt.options.body);
  assert.equal(retry.options.headers["Idempotency-Key"], attempt.options.headers["Idempotency-Key"]);
  await retry.succeed({ ...original, version: 2, state: "handed_off", review_case_id: uid(9) });
  const [reget] = take();
  await reget.succeed({ ...original, version: 2, state: "handed_off", review_case_id: uid(9) });
  assert.match(page(), /已交研究/, "a successful retry must reveal the now-updated, persisted case facts");
});

test("a persisted source-authority block renders its reason and source time, and clears once the action recovers", async (t) => {
  const { render } = await mount(t);
  const { api, take } = source();
  await render(api);
  const [initial] = take();
  await initial.succeed(baseCase({
    allowed_actions: ["take"],
    source_block: {
      reason_code: "DECISION_MEMBER_BINDING_MISSING", source_time: null,
      blocked_at: "2026-12-12T09:10:00.000000Z", resolved_at: null,
    },
  }));
  assert.match(page(), /DECISION_MEMBER_BINDING_MISSING/);
  assert.match(page(), /待來源權威重新確認/);
  await choose(field("選擇操作"), "take");
  await type(field("操作原因"), "恢復後重新接案");
  await click("確認送出");
  const recovered = baseCase({
    version: 2, state: "opened", allowed_actions: ["link_research", "supplement", "request_evidence", "return_to_source"],
    source_block: {
      reason_code: "DECISION_MEMBER_BINDING_MISSING", source_time: null,
      blocked_at: "2026-12-12T09:10:00.000000Z", resolved_at: "2026-12-12T09:20:00.000000Z",
    },
  });
  const [recovery] = take();
  await recovery.succeed(recovered);
  const [reget] = take();
  await reget.succeed(recovered);
  assert.match(page(), /已恢復/);
});

// --- Codex second-round reopen finding 5 (candidate_generation 2aaa64d9...) ---

const conflictRow = (overrides = {}) => ({
  payload_sha256: "a".repeat(64), event_version: 2, received_at: "2026-12-12T10:00:00Z",
  resolved_at: null, resolution_reason: null, query_state: null, source_time: null, queried_at: null,
  ...overrides,
});

test("a retain_original target pinned against a single pending conflict is invalidated once a stale reload changes which version is pending", async (t) => {
  const { render } = await mount(t);
  const { api, take } = source();
  await render(api);
  const [initial] = take();
  const v2 = conflictRow();
  await initial.succeed(baseCase({ allowed_actions: ["retain_original"], conflicts: [v2], conflict_pending: true }));
  await choose(field("選擇操作"), "retain_original");
  const draftReason = "只核對 v2";
  await type(field("操作原因"), draftReason);
  await click("確認送出");
  const [attempt] = take();
  const sentBody = JSON.parse(attempt.options.body);
  assert.equal(
    sentBody.target_payload_sha256, v2.payload_sha256,
    "the single pending conflict must be auto-pinned as the target the moment the action is chosen",
  );
  await attempt.problem(412, "DECISION_VERSION_STALE", "案件已更新，請重新載入。");
  const v3 = conflictRow({ payload_sha256: "b".repeat(64), event_version: 3, received_at: "2026-12-12T10:10:00Z" });
  const [reget] = take();
  await reget.succeed(baseCase({
    version: 4, allowed_actions: ["retain_original"],
    conflicts: [{ ...v2, resolved_at: "2026-12-12T10:20:00Z", resolution_reason: "他人已處理" }, v3],
    conflict_pending: true,
  }));
  assert.equal(
    field("選擇操作").value, "",
    "once v2 is no longer pending, the stale pin on it must force reselection instead of silently resolving v3 with v2's reason",
  );
  assert.equal(field("操作原因").value, draftReason, "the typed reason itself is still kept for the operator to reuse");
});

test("a 409 action-unavailable failure (not just 412) triggers the same reload-and-reconfirm recovery", async (t) => {
  const { render } = await mount(t);
  const { api, take } = source();
  await render(api);
  const [initial] = take();
  await initial.succeed(baseCase({ allowed_actions: ["take"] }));
  await choose(field("選擇操作"), "take");
  await type(field("操作原因"), "409 重讀測試");
  await click("確認送出");
  const [attempt] = take();
  await attempt.problem(409, "DECISION_ACTION_UNAVAILABLE", "案件目前狀態無法執行此操作。");
  const [reget] = take();
  await reget.succeed(baseCase({ version: 2, state: "opened", allowed_actions: ["supplement"] }));
  assert.match(page(), /案件已從 v1 更新到 v2/, "a 409 must reload and show the same compare-versions recovery as a 412");
});

test("an unknown source-authority 503 also offers a plain refresh that re-reads the case without resending", async (t) => {
  const { render } = await mount(t);
  const { api, take } = source();
  await render(api);
  const [initial] = take();
  await initial.succeed(baseCase({ allowed_actions: ["supplement"] }));
  await choose(field("選擇操作"), "supplement");
  await type(field("操作原因"), "合成補研理由");
  await click("確認送出");
  const [attempt] = take();
  await attempt.problem(503, "DECISION_SOURCE_QUERY_UNKNOWN", "會員來源目前無法查核，請稍後重試。", { retryable: true });
  await click("查看原筆目前狀態");
  const [refresh] = take();
  assert.equal(refresh.url, `/api/v1/decision-cases/${uid(4)}`);
  await refresh.succeed(baseCase({ allowed_actions: ["supplement"] }));
});

// Exercise the actual Inbox composition, including the parent list refresh.
async function openInbox(t, original) {
  const { fetcher, take } = source();
  const root = createRoot(document.querySelector("main"));
  t.after(async () => act(async () => root.unmount()));
  await act(async () => root.render(createElement(DecisionInbox, {
    fetcher, initialCase: uid(4), canReadCandidates: false,
  })));
  async function readPair(detail) {
    const requests = take(2);
    assert.ok(requests.every((request) => !request.options.method || request.options.method === "GET"));
    const list = requests.find((r) => r.url.startsWith("/api/v1/decision-cases?"));
    if (list) await list.succeed({ items: [], source_quarantine: [], counts: {}, next_after_id: null });
    const get = requests.find((r) => r.url === "/api/v1/decision-cases/" + uid(4));
    assert.ok(get, "GET the original case without posting");
    if (detail) await get.succeed(detail);
    return get;
  }
  const initial = await readPair(original);
  return { take, readPair, initial };
}

test("Inbox denies a deep link without rendering facts or commands", async (t) => {
  const { initial, take } = await openInbox(t);
  await initial.problem(403, "DECISION_ACCESS_DENIED", "無權查詢");
  assert.match(alertText(), /無權查詢/);
  assert.doesNotMatch(page(), /事件 SHA-256|選擇操作|合成理由/);
  assert.deepEqual(take(), []);
});

test("Inbox keeps a concrete 409 even after a same-version refresh", async (t) => {
  const original = baseCase();
  const { take, readPair } = await openInbox(t, original);
  await choose(field("選擇操作"), "take");
  await type(field("操作原因"), "核對授權");
  await click("確認送出");
  const [post] = take();
  await post.problem(409, "DECISION_MEMBER_BINDING_CHANGED", "會員授權或 Profile 已變更");
  await readPair(original);
  assert.match(page(), /會員授權或 Profile 已變更/);
  assert.doesNotMatch(page(), /案件已更新/);
  assert.equal(field("操作原因").value, "核對授權");
});

for (const failure of ["lost", "503"]) {
  test("Inbox " + failure + " requires a GET then reuses the original key, ETag and body", async (t) => {
    const original = baseCase({ state: "opened", allowed_actions: ["supplement"] });
    const { take, readPair } = await openInbox(t, original);
    await choose(field("選擇操作"), "supplement");
    await type(field("操作原因"), "保留原始本文");
    await click("確認送出");
    const [post] = take();
    if (failure === "lost") await post.fail("offline");
    else await post.problem(503, "DECISION_SOURCE_QUERY_UNKNOWN", "來源查詢未完成");
    assert.ok(![...document.querySelectorAll("button")].some((b) => b.textContent === "重送原操作" && !b.disabled));
    await click("查看原筆目前狀態");
    await readPair(original);
    assert.match(page(), /結果未知/);
    assert.ok(field("選擇操作").matches(":disabled"));
    await click("重送原操作");
    const [replay] = take();
    assert.equal(replay.url, post.url);
    assert.equal(replay.options.body, post.options.body);
    assert.deepEqual(replay.options.headers, post.options.headers);
    assert.equal(replay.options.headers["If-Match"], '"1"');
    assert.ok(replay.options.headers["Idempotency-Key"]);
    assert.equal(JSON.parse(replay.options.body).reason, "保留原始本文");
    const done = { ...original, state: "handed_off", version: 2, review_case_id: uid(9), allowed_actions: [] };
    await replay.succeed(done);
    await readPair(done);
    assert.doesNotMatch(page(), /重送原操作|結果未知/);
  });
}

test("Inbox separates verification, field differences and the supervisor's disposition", async (t) => {
  const first = conflictRow({
    query_state: "confirmed", resolved_at: "2026-12-12T10:05:00Z", resolved_by: uid(6),
    resolution_reason: "保留已交接的版本", conflicting_rationale: "來源新版理由",
    changed_fields: ["rationale", "event_version"], authority_sha256: "e".repeat(64),
  });
  const second = conflictRow({ ...first, payload_sha256: "c".repeat(64), query_state: "not_found",
    resolution_reason: "來源查無此稿", authority_sha256: null });
  await openInbox(t, baseCase({ conflicts: [first, second], state: "source_withdrawn", allowed_actions: [],
    source_block: { reason_code: "DECISION_SOURCE_WITHDRAWN", source_time: "2026-12-12T10:10:00Z",
      blocked_at: "2026-12-12T10:11:00Z", resolved_at: null, source_version: 7 },
  }));
  assert.match(page(), /核驗結果.*權威摘要相符/);
  assert.match(page(), /核驗結果.*原事件查無/);
  assert.match(page(), /處置決定.*保留已交接的版本/);
  assert.ok(page().includes(uid(6)) && page().includes("來源新版理由") && page().includes("e".repeat(64)));
  assert.match(page(), /來源已撤銷/);
  assert.doesNotMatch(page(), /選擇操作|已確認原件/);
});

test("denial on recheck hides the original command and a later authorized GET retains its identity", async (t) => {
  const original = baseCase({ allowed_actions: ["take"] });
  const { take, readPair } = await openInbox(t, original);
  await choose(field("選擇操作"), "take");
  await type(field("操作原因"), "待查草稿");
  await click("確認送出");
  const [post] = take();
  await post.fail("offline");
  await click("查看原筆目前狀態");
  const check = await readPair();
  await check.problem(403, "DECISION_ACCESS_DENIED", "已無權限");
  assert.doesNotMatch(page(), /合成理由|待查草稿|重送原操作|事件 SHA-256/);
  assert.ok(!page().includes(post.options.headers["Idempotency-Key"]));
  await click("重新載入案件");
  const [recover] = take();
  await recover.succeed(original);
  await click("重送原操作");
  const [replay] = take();
  assert.deepEqual(replay.options, post.options);
  await replay.problem(403, "DECISION_ACCESS_DENIED", "操作被拒");
  assert.match(alertText(), /操作被拒/);
  assert.doesNotMatch(page(), /合成理由|選擇操作|事件 SHA-256/);
});

test("returning from the list to the same case keeps the unknown operation in this Inbox session", async (t) => {
  const original = baseCase({ allowed_actions: ["take"] });
  const { fetcher, take } = source();
  const root = createRoot(document.querySelector("main"));
  t.after(async () => act(async () => root.unmount()));
  await act(async () => root.render(createElement(DecisionInbox, { fetcher, canReadCandidates: false })));
  const [list] = take();
  await list.succeed({
    items: [{ ...original, ...original.event, id: original.id, primary_change: original.changes[0] }],
    counts: {}, next_after_id: null, source_quarantine: [],
  });
  await click(original.event.event_id);
  const [initial] = take();
  await initial.succeed(original);
  await choose(field("選擇操作"), "take");
  await type(field("操作原因"), "查原筆");
  await click("確認送出");
  const [post] = take();
  await post.fail("response lost");
  await click("返回佇列");
  await click(original.event.event_id);
  const [reopened] = take();
  await reopened.succeed(original);
  assert.match(page(), /結果未知/);
  assert.equal(field("操作原因").value, "查原筆");
  assert.ok(field("選擇操作").matches(":disabled"));
  await click("重送原操作");
  const [replay] = take();
  assert.deepEqual(replay.options, post.options);
});
