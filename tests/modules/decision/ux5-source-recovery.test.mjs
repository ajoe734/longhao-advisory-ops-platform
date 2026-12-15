// UX5-DECISION-DEV: contract-layer evidence for the formal DecisionDetails
// entry point (apps/admin/src/features/decision/{api.ts,DecisionDetails.tsx}).
//
// UX5-DECISION keeps its own real-browser acceptance; this file only proves,
// through DecisionApi (the exact boundary DecisionDetails.tsx calls), that:
//   - a denied request (negative permission) surfaces as a typed, readable
//     DecisionProblem instead of being swallowed or crashing the client;
//   - a stale version (412) and a not-yet-confirmed source query (503,
//     retryable) are both distinguishable DecisionProblem shapes, and a
//     retry of the exact same action/idempotency key against the same case
//     recovers cleanly (the contract DecisionActionForm's retry button and
//     onStale handler rely on);
//   - the new per-conflict resolution_reason field (UX5 gap: preserving the
//     supervisor's verification conclusion for an isolated version) passes
//     through DecisionApi unchanged.
import assert from "node:assert/strict";
import test from "node:test";
import { DecisionApi, DecisionProblem } from "../../../apps/admin/src/features/decision/api.ts";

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
