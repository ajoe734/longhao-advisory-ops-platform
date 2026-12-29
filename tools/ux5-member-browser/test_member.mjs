import test from "node:test";
import assert from "node:assert/strict";
import { checkAdoption } from "./member.mjs";

test("the observed command must bind the original version, a key and no inferred trade", () => {
  const headers = { "if-match": '"3"', "idempotency-key": "synthetic" };
  const body = { adoption: "adopted", executed_at: null };
  checkAdoption(headers, body, 3);
  assert.throws(() => checkAdoption(headers, body, 4));
  assert.throws(() => checkAdoption({ ...headers, "idempotency-key": "" }, body, 3));
  assert.throws(() => checkAdoption(headers, { ...body, executed_at: "2026-01-01" }, 3));
});

import { checkCommand, checkOutcome, privateRow } from "./member.mjs";

const fixture = {
  contract: "contract", customer: "owner", advisor: "advisor", decision: "advice", snapshot: "source",
  publication: "publication", report: "report", request: "original", source: "new",
  policy_version: "test", policy_sha256: "a".repeat(64),
};
const headers = { "if-match": '"5"', "idempotency-key": "synthetic-key" };
const root = "/api/v1/member-portfolio-workspaces/contract";
function write(name, suffix, body, actualHeaders = headers) {
  checkCommand(name, root + suffix, actualHeaders, body, 5, fixture);
}

test("only a lookup of the original mapping and an explicit matching grant are authorized", () => {
  write("reconcile", "/reference-requests/original/reconcile", {});
  assert.throws(() => write("reconcile", "/reference-requests/other/reconcile", {}));
  assert.throws(() => write("reconcile", "/reference-requests", { advisor_id: "advisor" }));
  const scopes = ["member_portfolio_analysis", "member_execution_reporting"];
  const policy = { policy_version: "test", policy_sha256: fixture.policy_sha256 };
  write("grant", "/authorization", { ...policy, scopes });
  write("withdraw", "/authorization", { ...policy, scopes: [] });
  assert.throws(() => write("grant", "/authorization", { ...policy, scopes: [...scopes, "internal_business_analysis"] }));
  assert.throws(() => write("withdraw", "/authorization", { ...policy, scopes }));
  assert.throws(() => write("withdraw", "/authorization", { ...policy, scopes: [] }, { ...headers, "if-match": '"6"' }));
  assert.throws(() => write("sign", "/signature", {}));
  assert.throws(() => write("publish", "/publications", {}));
});

test("conflicting data requires the new source and the reason, stale versions cannot bind", () => {
  const body = { advisor_id: "advisor", source_snapshot_id: "new" };
  write("bind", "/portfolio", body);
  write("resolve", "/portfolio", { ...body, conflict_resolution_reason: "已向來源核對新快照" });
  assert.throws(() => write("resolve", "/portfolio", body));
  assert.throws(() => write("bind", "/portfolio", { ...body, source_snapshot_id: "source" }));
  assert.throws(() => write("bind", "/portfolio", body, { ...headers, "if-match": '"4"' }));
  assert.throws(() => write("bind", "/portfolio", body, { ...headers, "idempotency-key": " " }));
});

test("the private decision must match the displayed owner, snapshot, report and publication", () => {
  const data = { contract_id: "contract", customer_id: "owner", portfolio: { source_snapshot_id: "source" },
    decisions: [{ decision_id: "advice", publication_id: "publication", report_version_id: "report" }] };
  assert.equal(privateRow(data, fixture), data.decisions[0]);
  for (const key of ["contract", "customer", "snapshot", "decision", "publication", "report"])
    assert.throws(() => privateRow(data, { ...fixture, [key]: "wrong" }));
  assert.throws(() => privateRow({ ...data, decisions: [] }, fixture));
});

test("without a grant self-report, execution, profit and purpose stay separate", () => {
  const denied = { decision_id: "advice", purpose: "service", unavailable: "access_denied",
    adoption_status: "adopted", execution_status: "unknown", member_return_bps: null,
    net_profit_minor: null, verified_execution: null, evidence_ref: null };
  checkOutcome("unknown", denied, fixture);
  checkOutcome("unverified", { ...denied, execution_status: "member_reported" }, fixture);
  checkOutcome("purposeDenied", { ...denied, purpose: "internal_business_analysis", adoption_status: "unknown" }, fixture);
  assert.throws(() => checkOutcome("purposeDenied", denied, fixture));
  assert.throws(() => checkOutcome("unknown", { ...denied, unavailable: "no_provider" }, fixture));
  assert.throws(() => checkOutcome("unverified", denied, fixture));
  for (const key of ["net_profit_minor", "member_return_bps", "verified_execution", "evidence_ref"])
    assert.throws(() => checkOutcome("unknown", { ...denied, [key]: 0 }, fixture));
});

test("cost gaps, new versions and a reversal are checked against actual result fields", () => {
  const base = { decision_id: "advice", purpose: "service", unavailable: null, verified_execution: true,
    source_kind: "verified_member_statement", period_start: "start", period_end: "end", observed_at: "now",
    method: "method", version: 1, currency: "TWD", net_profit_minor: 700, gaps: [],
    model_reference: { kind: "model" }, pool_reference: { kind: "pool" },
    return_method_status: "TBD", member_return_bps: null };
  checkOutcome("verified", base, fixture);
  assert.throws(() => checkOutcome("verified", { ...base, member_return_bps: 111 }, fixture));
  const partial = { ...base, net_profit_minor: null, gaps: ["cash_flow", "costs"] };
  checkOutcome("incomplete", partial, fixture);
  assert.throws(() => checkOutcome("incomplete", { ...partial, net_profit_minor: 0 }, fixture));
  checkOutcome("completed", { ...base, version: 2, previous_version: 1 }, fixture);
  const revision = { ...base, version: 2, previous_version: 1, net_profit_minor: -600,
    change_minor: -1300, original_net_profit_minor: 700, correction_reason: "valuation_adjusted" };
  checkOutcome("corrected", revision, fixture);
  for (const key of ["original_net_profit_minor", "change_minor", "net_profit_minor", "previous_version"])
    assert.throws(() => checkOutcome("corrected", { ...revision, [key]: 0 }, fixture));
});
