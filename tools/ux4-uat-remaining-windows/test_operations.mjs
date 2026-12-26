import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  EXECUTION_ORDER,
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  KNOWN_PRODUCT_FAILURES_AT_M,
  SCHEMA,
  SCOPES,
  amount,
  filtersAt,
  finalizeItemOutcome,
  findUnexpectedHttpErrors,
  isValidOriginalVersion,
  linkTarget,
  parseCostHeadings,
  parseMidnightPeriod,
  parseRevenueRunSummary,
  dispatchItem,
  runRemainingItems,
  validateDelivery,
  validatePage,
  validateRemainingBundle,
  validateTotals,
  verifyFlowControlCommissionAndAudit,
  verifyFlowSalesMetrics,
  verifyX10DualVersionMatureCohorts,
  verifyX1MultiRecipientDeliveries,
  verifyX7PostRevocation,
  verifyX8SingleSubmissionAndPosting,
  verifyX9CrossTenantIsolation,
} from "./operations.mjs";
import { SCOPES as DEV7_SCOPES } from "../ux4-uat-operations-windows/operations.mjs";
import { SCOPES as DEV8_SCOPES } from "../ux4-uat-operations-uc08-14/operations.mjs";

const manualMatrix = JSON.parse(
  readFileSync(new URL("../../tests/e2e/ux4_uat/windows/manual_matrix.json", import.meta.url), "utf8"),
);

test("remaining scopes cover exact 89 non-prototype IDs disjoint from DEV-7 (35) and DEV-8 (35)", () => {
  assert.equal(SCOPES.kpi.length, 13);
  assert.equal(SCOPES.interactions.length, 5);
  assert.equal(SCOPES.flows.length, 5);
  assert.equal(SCOPES.screens.length, 21);
  assert.equal(SCOPES.cross.length, 10);
  assert.equal(SCOPES["uc15-uc21"].length, 35);
  assert.equal(SCOPES["remaining-all"].length, 89);
  assert.equal(new Set(SCOPES["remaining-all"]).size, 89);

  const prior = new Set([...DEV7_SCOPES["uc01-uc07"], ...DEV8_SCOPES["uc08-uc14"]]);
  assert.equal(prior.size, 70);
  for (const id of SCOPES["remaining-all"]) {
    assert.ok(!prior.has(id), `overlap with DEV-7/8: ${id}`);
  }
  const union = new Set([...prior, ...SCOPES["remaining-all"]]);
  assert.equal(union.size, 159);
  assert.deepEqual([...union].sort(), Object.keys(manualMatrix).sort());
});

test("EXECUTION_ORDER preserves all 89 IDs and critical mutation ordering invariants", () => {
  assert.equal(EXECUTION_ORDER.length, 89);
  assert.deepEqual([...EXECUTION_ORDER].sort(), [...SCOPES["remaining-all"]].sort());
  const pos = id => EXECUTION_ORDER.indexOf(id);
  for (const kpi of SCOPES.kpi) {
    assert.ok(pos(kpi) < pos("UC-17.entry"), `${kpi} must run before UC-17 referral`);
    assert.ok(pos(kpi) < pos("X2"), `${kpi} must run before X2 revocation`);
    assert.ok(pos(kpi) < pos("X10"), `${kpi} must run before X10 v2 rule approval`);
  }
  assert.ok(pos("midnight") < pos("UC-16.normal"));
  assert.ok(pos("UC-16.exception") < pos("UC-16.return"));
  assert.ok(pos("UC-16.recovered") < pos("X8"));
  assert.ok(pos("UC-18.return") < pos("UC-18.normal"));
  assert.ok(pos("UC-20.normal") < pos("UC-20.exception"));
  assert.ok(pos("UC-20.exception") < pos("UC-20.return"));
  assert.ok(pos("UC-20.return") < pos("UC-20.recovered"));
  assert.ok(pos("UC-20.recovered") < pos("flow-control"));
  assert.ok(pos("F20") < pos("UC-21.recovered"));
  assert.ok(pos("UC-21.recovered") < pos("UC-16.normal"));
  assert.ok(pos("UC-16.return") < pos("UC-21.return"));
  assert.ok(pos("F07") < pos("X10"));
  assert.ok(pos("flow-sales") < pos("X10"));
  assert.ok(pos("F12") < pos("X2"));
  assert.ok(pos("receipts") < pos("X2"));
  assert.ok(pos("flow-private") < pos("X2"));
  assert.ok(pos("X2") < pos("X6"));
  assert.equal(EXECUTION_ORDER.at(-1), "X6");
});

test("runRemainingItems dispatches each selected ID once to the harness", async () => {
  const calls = [];
  await runRemainingItems({
    selectedIds: SCOPES.kpi,
    runItem(id, fn) {
      assert.equal(typeof fn, "function");
      calls.push(id);
    },
  });
  assert.deepEqual(calls, [...SCOPES.kpi]);
});

test("findUnexpectedHttpErrors rejects all 5xx and unexpected 4xx while allowing expected 4xx", () => {
  assert.deepEqual(findUnexpectedHttpErrors([
    { method: "GET", path: "/api/v1/ok", status: 200 },
    { method: "GET", path: "/api/v1/denied", status: 403, expected: true },
    { method: "POST", path: "/api/v1/gone", status: 404, expected: true },
  ]), []);
  assert.equal(findUnexpectedHttpErrors([{ method: "GET", path: "/api/v1/err", status: 500 }]).length, 1);
  assert.equal(findUnexpectedHttpErrors([{ method: "GET", path: "/api/v1/err", status: 503, expected: true }]).length, 1);
  assert.equal(findUnexpectedHttpErrors([{ method: "GET", path: "/api/v1/forb", status: 403 }]).length, 1);
});

// Integrated KPI helper tests from UX4-UAT.patch (8d5a4cbf)
const overview = {
  mode: "module_data",
  metric_version: "v1",
  period: { start: "2026-12-01", end: "2027-01-01", timezone: "Asia/Taipei", as_of: "2026-12-29T00:00:00Z" },
};
const metric = { id: "valid_delivery_rate", source_version: "m09-v2" };
const source = (resource, id) => ({ module: "M09", id, resource, version: "2", at: "2026-12-01T04:00:00Z" });
const kpiRow = (id, delivered = false) => ({
  id,
  group: null,
  at: "2026-12-01T03:00:00Z",
  numerator: delivered ? "1" : "0",
  denominator: "1",
  state: delivered ? "observed" : "pending",
  sources: delivered
    ? [
        source("audience_recipient", "a"),
        source("delivery_entitlement_check", "b"),
        source("delivery", id),
        source("delivery_attempt", "c"),
        source("delivery_receipt", "receipt"),
      ]
    : [source("delivery", id)],
});
const kpiItems = [kpiRow("model", true), kpiRow("private"), kpiRow("unknown")];
const kpiPage = { ...overview, metric: metric.id, source_version: metric.source_version, total: 3, records: kpiItems, next_offset: null };
const kpiSummary = { observations: 3, state: "partial", pending: 2, numerator: "1", denominator: "3", value: "0.333333" };

test("finalizeItemOutcome turns observed errors into failed even when explicitlyNotRun is true", () => {
  const mkBase = () => ({
    id: "X7",
    status: "not_run",
    not_run_reason: "missing fixture",
    missing_prerequisites: ["two recipients"],
    assertions: [],
    http_responses: [],
    original_ids: { version: 1 },
    first_failure_assertion: null,
    defect_classification: null,
    product_card: null,
  });

  const item500 = mkBase();
  item500.http_responses.push({ method: "GET", path: "/api/v1/deliveries", status: 500 });
  const r500 = finalizeItemOutcome(item500, { explicitlyNotRun: true });
  assert.equal(r500.failed, true);
  assert.equal(item500.status, "failed");
  assert.equal(item500.defect_classification, "product");
  assert.ok(item500.product_card);
  assert.match(item500.first_failure_assertion, /500/);

  const item403 = mkBase();
  item403.http_responses.push({ method: "GET", path: "/api/v1/deliveries", status: 403 });
  const r403 = finalizeItemOutcome(item403, { explicitlyNotRun: true });
  assert.equal(r403.failed, true);
  assert.equal(item403.status, "failed");
  assert.equal(item403.defect_classification, "operation");

  const itemClean = mkBase();
  itemClean.http_responses.push({ method: "GET", path: "/api/v1/deliveries", status: 200 });
  itemClean.http_responses.push({ method: "GET", path: "/api/v1/denied", status: 403, expected: true });
  const rClean = finalizeItemOutcome(itemClean, { explicitlyNotRun: true });
  assert.equal(rClean.failed, false);
  assert.equal(itemClean.status, "not_run");

  const itemFailedAssert = mkBase();
  itemFailedAssert.assertions.push({ check: "x7_revoke_effective", kind: "dom", passed: false, expected: 403, actual: 200 });
  const rAssert = finalizeItemOutcome(itemFailedAssert, { explicitlyNotRun: true });
  assert.equal(rAssert.failed, true);
  assert.equal(itemFailedAssert.status, "failed");
});

test("KPI Taipei half-open date window follows snapshot across year boundary", () => {
  assert.deepEqual(filtersAt("2026-12-31T16:00:00Z"), {
    period_start: "2026-12-30",
    period_end: "2027-01-03",
    mode: "module_data",
  });
  assert.throws(() => filtersAt(""));
});

test("KPI null results, zero, percentages and units remain distinct", () => {
  assert.equal(amount(null, "ratio"), "—");
  assert.equal(amount("0", "ratio"), "0%");
  assert.equal(amount("0.333333", "ratio"), "33.33%");
  assert.equal(amount("1.75", "minutes"), "1.75 分鐘");
  assert.equal(amount("5000", "TWD"), "5,000 元");
  assert.throws(() => amount("NaN"));
});

test("KPI validatePage rejects drift, missing versions, future records and out-of-window rows", () => {
  validatePage(overview, metric, null, kpiPage, 0);
  validatePage(overview, metric, null, { ...kpiPage, records: kpiItems.slice(0, 2), next_offset: 2 }, 0);
  for (const change of [
    { mode: "mock_reconciliation" },
    { metric_version: "v0" },
    { source_version: "old" },
    { metric: "foreign" },
    { period: { ...kpiPage.period, as_of: "2026-12-30T00:00:00Z" } },
    { next_offset: 1 },
    { total: 2 },
    { records: [] },
  ]) assert.throws(() => validatePage(overview, metric, null, { ...kpiPage, ...change }, 0));
  for (const mutate of [
    r => { r.sources = []; },
    r => { r.sources[0].version = ""; },
    r => { r.sources[0].at = "2026-12-30T00:00:00Z"; },
    r => { r.at = "2026-11-30T15:59:59Z"; },
  ]) {
    const copy = structuredClone(kpiPage);
    mutate(copy.records[0]);
    assert.throws(() => validatePage(overview, metric, null, copy, 0));
  }
});

test("KPI validateTotals, linkTarget and validateDelivery enforce strict reconciliation", () => {
  validateTotals(kpiSummary, kpiItems);
  assert.throws(() => validateTotals(kpiSummary, [kpiItems[0], kpiItems[1], kpiItems[1]]));
  assert.throws(() => validateTotals({ ...kpiSummary, denominator: "4" }, kpiItems));
  const empty = { state: "unavailable", observations: 0, pending: 0, numerator: null, denominator: "0", value: null };
  validateTotals(empty, []);
  assert.throws(() => validateTotals({ ...empty, value: "0" }, []));

  const ref = { resource: "refund_request", id: "r1", link: "/finance/refunds/r1" };
  assert.equal(linkTarget(ref).at(-1), "/finance/refunds/r1/impact");
  for (const link of ["/finance/refunds/r2", "//example.invalid", "/support/r1"]) {
    assert.throws(() => linkTarget({ ...ref, link }));
  }

  const fixture = {
    model: { delivery: "model", receipt: "receipt", receipt_event: "event" },
    private: { delivery: "private" },
    recovery: { unknown: ["unknown"] },
  };
  const rcpt = { id: "receipt", event_id: "event", applied: true };
  validateDelivery(kpiItems, fixture, [{ id: "model", receipts: [rcpt] }]);
  assert.throws(() => validateDelivery(kpiItems, fixture, [{ id: "model", receipts: [rcpt, rcpt] }]));
});

test("midnight, cost headings and revenue run parsers validate exact totals", () => {
  const pid = "00000000-0000-4000-8000-000000000001";
  const parsed = parseMidnightPeriod(
    "2026-12-23 至 2026-12-24（不含） · Asia/Taipei · 快照 2026/12/27 上午12:00:00 · 指標口徑 v1",
    "1,200",
    [`實收 線上訂閱 1,200 · M14 confirmed_payment ${pid} · 2026/12/23 下午11:59:59`],
    [{ formatted: "2026/12/23 下午11:59:59", local: "2026-12-23 23:59:59" }],
    [{ id: pid }],
  );
  assert.equal(parsed.total, 1200);
  assert.equal(parsed.payments[0].local, "2026-12-23 23:59:59");

  const costs = parseCostHeadings(["共用研究 300.01", "AI 150", "資料 90", "人工 300", "履約 60"]);
  assert.equal(costs["共用研究"], 300.01);
  assert.throws(() => parseCostHeadings(["共用研究 300.01", "共用研究 10"]));

  const rid = "00000000-0000-4000-8000-000000000002";
  const jid = "00000000-0000-4000-8000-000000000003";
  const rev = parseRevenueRunSummary(
    `批次 ${rid}`,
    "posted · 政策 service_period_straight_line_v1 · 未稅認列 104000 TWD · 預收餘額 0 TWD · 3 筆",
    [`總帳索引 ${jid}`],
  );
  assert.deepEqual(rev, { id: rid, state: "posted", count: 3, total: "104000", journals: 1 });
});

test("validateRemainingBundle rejects missing, duplicate, wrong target, 5xx, api-only, placeholder, reused screenshot and known failures", () => {
  const mkItem = id => ({
    id,
    status: "passed",
    ui_interactions: [{ type: "click", target: "套用" }],
    assertions: [{ check: "dom_heading", kind: "dom", passed: true, expected: "ok", actual: "ok" }],
    http_responses: [{ method: "GET", path: "/api/v1/analytics/metrics", status: 200 }],
    original_ids: { version: 1 },
    roles_used: ["finance-operator"],
    screenshots: {
      before: { file: `${id}-b.png`, sha256: "1".repeat(64) },
      after: { file: `${id}-a.png`, sha256: "2".repeat(64) },
      failure: null,
      extra: [],
    },
  });
  const makeBundle = scope => {
    const items = SCOPES[scope].map(mkItem);
    const images = {};
    for (const it of items) {
      images[it.screenshots.before.file] = it.screenshots.before.sha256;
      images[it.screenshots.after.file] = it.screenshots.after.sha256;
    }
    return {
      schema: SCHEMA,
      product_sha: EXPECTED_PRODUCT_SHA,
      target: EXPECTED_PRODUCT_SHA,
      tool_sha: EXPECTED_TOOL_SHA,
      runner_sha: "a".repeat(40),
      run_id: "00000000-0000-4000-8000-000000000010",
      uat_pr: EXPECTED_UAT_PR,
      images,
      items,
    };
  };

  assert.deepEqual(validateRemainingBundle(makeBundle("interactions"), "interactions"), []);

  const missing = makeBundle("interactions");
  missing.items.pop();
  assert.ok(validateRemainingBundle(missing, "interactions").some(e => e.includes("missing id")));

  const dup = makeBundle("interactions");
  dup.items.push(structuredClone(dup.items[0]));
  assert.ok(validateRemainingBundle(dup, "interactions").some(e => e.includes("duplicate id")));

  const wrongTarget = makeBundle("interactions");
  wrongTarget.target = "0".repeat(40);
  assert.ok(validateRemainingBundle(wrongTarget, "interactions").some(e => e.includes("wrong target")));

  const apiOnly = makeBundle("interactions");
  apiOnly.items[0].assertions = [{ check: "http_status", kind: "http", passed: true, expected: 200, actual: 200 }];
  assert.ok(validateRemainingBundle(apiOnly, "interactions").some(e => e.includes("visible passing assertion")));

  const server5xx = makeBundle("interactions");
  server5xx.items[0].http_responses = [{ method: "GET", path: "/api/v1/x", status: 500 }];
  assert.ok(validateRemainingBundle(server5xx, "interactions").some(e => e.includes("5xx")));

  const placeholder = makeBundle("interactions");
  placeholder.items[0].original_ids = { audit_plan_id: "seeded", version: 1 };
  assert.ok(validateRemainingBundle(placeholder, "interactions").some(e => e.includes("placeholder")));

  const reused = makeBundle("interactions");
  reused.items[1].screenshots.before = reused.items[0].screenshots.before;
  assert.ok(validateRemainingBundle(reused, "interactions").some(e => e.includes("reused")));

  const missingKind = makeBundle("interactions");
  delete missingKind.items[0].assertions[0].kind;
  assert.ok(validateRemainingBundle(missingKind, "interactions").some(e => e.includes("explicit kind")));

  const badVer = makeBundle("interactions");
  badVer.items[0].original_ids = { version: "-1" };
  assert.ok(validateRemainingBundle(badVer, "interactions").some(e => e.includes("valid original version")));

  const badExpectedActual = makeBundle("interactions");
  badExpectedActual.items[0].assertions = [{ check: "dom_heading", kind: "dom", passed: true, expected: "OK", actual: "ERROR" }];
  assert.ok(validateRemainingBundle(badExpectedActual, "interactions").some(e => e.includes("inconsistent")));

  const badIfMatch = makeBundle("interactions");
  badIfMatch.items[0].http_responses.push({ method: "POST", path: "/api/v1/x", status: 200, if_match: "unrelated" });
  assert.ok(validateRemainingBundle(badIfMatch, "interactions").some(e => e.includes("if_match")));

  const masked500 = makeBundle("interactions");
  masked500.items[0].status = "not_run";
  masked500.items[0].not_run_reason = "missing fixture";
  masked500.items[0].missing_prerequisites = ["fixture"];
  masked500.items[0].http_responses.push({ method: "GET", path: "/api/v1/deliveries", status: 500 });
  assert.ok(validateRemainingBundle(masked500, "interactions").some(e => e.includes("masked observed HTTP error")));

  for (const v of [1, "v1", "synthetic-v1", "ux4-kpi-v2", "m08/m09:subscription:v1", "5f8aa0e9-7f65-47d4-b8ed-ad1953cb225c"]) {
    assert.equal(isValidOriginalVersion(v), true, `expected valid version: ${String(v)}`);
  }
  for (const v of [0, -1, "-1", "0", "", "unrelated", "seeded", null, false]) {
    assert.equal(isValidOriginalVersion(v), false, `expected invalid version: ${String(v)}`);
  }

  assert.equal(KNOWN_PRODUCT_FAILURES_AT_M.length, 5);
});

test("F2 business verifiers enforce X1, X7, X8, X9, X10, flow-sales and flow-control invariants", () => {
  const h = "a".repeat(64);
  // X1
  assert.equal(verifyX1MultiRecipientDeliveries([{ customer_id: "c1" }], "p1", h).outcome, "not_run");
  assert.equal(verifyX1MultiRecipientDeliveries([
    { id: "d1", customer_id: "c1", publication_id: "p1", content_sha256: "b".repeat(64), acceptance_id: "a1" },
    { id: "d2", customer_id: "c2", publication_id: "p1", content_sha256: h, acceptance_id: "a2" },
  ], "p1", h).outcome, "failed");
  assert.equal(verifyX1MultiRecipientDeliveries([
    { id: "d1", customer_id: "c1", publication_id: "p1", content_sha256: h, status: "delivered", receipts: [] },
    { id: "d2", customer_id: "c2", publication_id: "p1", content_sha256: h },
  ], "p1", h).outcome, "failed");
  assert.equal(verifyX1MultiRecipientDeliveries([
    { id: "d1", customer_id: "c1", publication_id: "p1", content_sha256: h, acceptance_id: "a1", status: "accepted" },
    { id: "d2", customer_id: "c2", publication_id: "p1", content_sha256: h, acceptance_id: "a2", status: "delivered", receipts: [{ id: "r1" }] },
  ], "p1", h).outcome, "passed");

  // X7
  assert.equal(verifyX7PostRevocation({ revokeStatus: 200, memberADetailStatus: 200, memberAFeedItems: [], memberBDetailStatus: 200, memberBFeedItems: [{ publication_id: "p1", id: "d2" }], publicationId: "p1", memberADeliveryId: "d1", memberBDeliveryId: "d2" }).ok, false);
  assert.equal(verifyX7PostRevocation({ revokeStatus: 200, memberADetailStatus: 403, memberAFeedItems: [{ publication_id: "p1", id: "d1" }], memberBDetailStatus: 200, memberBFeedItems: [{ publication_id: "p1", id: "d2" }], publicationId: "p1", memberADeliveryId: "d1", memberBDeliveryId: "d2" }).ok, false);
  assert.equal(verifyX7PostRevocation({ revokeStatus: 200, memberADetailStatus: 403, memberAFeedItems: [], memberBDetailStatus: 403, memberBFeedItems: [], publicationId: "p1", memberADeliveryId: "d1", memberBDeliveryId: "d2" }).ok, false);
  assert.equal(verifyX7PostRevocation({ revokeStatus: 200, memberADetailStatus: 403, memberAFeedItems: [], memberBDetailStatus: 200, memberBFeedItems: [{ publication_id: "p1", id: "d2" }], publicationId: "p1", memberADeliveryId: "d1", memberBDeliveryId: "d2" }).ok, true);

  // X8
  const baseImp = { refund: { state: "accounting_adjusted" }, journal: { id: "j1" } };
  assert.equal(verifyX8SingleSubmissionAndPosting({ replayStatus: 200, beforeImpact: baseImp, afterImpact: { ...baseImp, submission_count: 2 }, expectedJournalId: "j1" }).ok, false);
  assert.equal(verifyX8SingleSubmissionAndPosting({ replayStatus: 200, beforeImpact: baseImp, afterImpact: { ...baseImp, journals: [{ id: "j1" }, { id: "j2" }] }, expectedJournalId: "j1" }).ok, false);
  assert.equal(verifyX8SingleSubmissionAndPosting({ replayStatus: 200, beforeImpact: baseImp, afterImpact: { ...baseImp, submission_count: 1, journals: [{ id: "j1" }] }, expectedJournalId: "j1" }).ok, true);

  // X9
  assert.equal(verifyX9CrossTenantIsolation({ salesCaseStatus: 403, crossTenantCaseStatus: 200, crossTenantBody: { id: "c1" }, caseId: "c1" }).ok, false);
  assert.equal(verifyX9CrossTenantIsolation({ salesCaseStatus: 403, salesAttachmentStatus: 200, crossTenantCaseStatus: 404, caseId: "c1" }).ok, false);
  assert.equal(verifyX9CrossTenantIsolation({ salesCaseStatus: 403, crossTenantCaseStatus: 404, crossTenantBody: { error: "leaked c1" }, caseId: "c1" }).ok, false);
  assert.equal(verifyX9CrossTenantIsolation({ salesCaseStatus: 403, salesAttachmentStatus: 403, crossTenantCaseStatus: 404, crossTenantBody: { error: "not_found" }, caseId: "c1" }).ok, true);

  // X10
  const mktClean = { cohorts: [{ salespeople: [], opportunity_ids: [] }], comparisons: [] };
  assert.equal(verifyX10DualVersionMatureCohorts({ cohorts: [], comparisons: [] }, 1, 2, mktClean).outcome, "not_run");
  assert.equal(verifyX10DualVersionMatureCohorts({
    cohorts: [
      { offer: "o", month: "m", segment: "s", campaign: "c", rule_number: 1, denominator: 0, success_rate: 0.5 },
    ],
    comparisons: [],
  }, 1, 2, mktClean).outcome, "failed");
  assert.equal(verifyX10DualVersionMatureCohorts({
    cohorts: [
      { offer: "o", month: "m", segment: "s", campaign: "c", rule_number: 1, denominator: 5, success_rate: 0.4 },
      { offer: "o", month: "m", segment: "s", campaign: "c", rule_number: 2, denominator: 0, success_rate: null },
    ],
    comparisons: [{ offer: "o", month: "m", segment: "s", campaign: "c", baseline_number: 1, current_number: 2 }],
  }, 1, 2, mktClean).outcome, "failed");
  assert.equal(verifyX10DualVersionMatureCohorts({
    cohorts: [
      { offer: "o", month: "m", segment: "s", campaign: "c", rule_number: 1, denominator: 5, success_rate: 0.4 },
      { offer: "o", month: "m", segment: "s", campaign: "c", rule_number: 2, denominator: 6, success_rate: 0.5 },
    ],
    comparisons: [{ offer: "o", month: "m", segment: "s", campaign: "c", baseline_number: 1, current_number: 2 }],
  }, 1, 2, mktClean).outcome, "passed");

  // flow-sales
  assert.equal(verifyFlowSalesMetrics({
    cohortsDoc: { source: "S01", cohorts: [], screening: [] },
    metricsDoc: { metrics: [{ id: "same_source_upgrade_rate", state: "unavailable", value: null }] },
    economicsDoc: { state: "unavailable", contribution: null },
  }).outcome, "not_run");
  assert.equal(verifyFlowSalesMetrics({
    cohortsDoc: { source: "S01", cohorts: [{ denominator: 0, success_rate: 0.5 }], screening: [] },
    metricsDoc: { metrics: [] },
    economicsDoc: { state: "unavailable", contribution: null },
  }).outcome, "failed");
  assert.equal(verifyFlowSalesMetrics({
    cohortsDoc: { source: "S01", cohorts: [{ denominator: 4, success_rate: 0.5 }], screening: [] },
    metricsDoc: {
      metrics: [
        { id: "same_source_upgrade_rate", state: "complete", numerator: 1, denominator: 4, value: 0.25 },
        { id: "renewal_rate", state: "complete", numerator: 2, denominator: 5, value: 0.4 },
      ],
    },
    economicsDoc: { state: "complete", consolidated: { recognized_revenue: 1000 }, total_cost: 200, contribution: 500 },
  }).outcome, "failed");
  assert.equal(verifyFlowSalesMetrics({
    cohortsDoc: { source: "S01", cohorts: [{ denominator: 4, success_rate: 0.5 }], screening: [] },
    metricsDoc: {
      metrics: [
        { id: "same_source_upgrade_rate", state: "complete", numerator: 1, denominator: 4, value: 0.25 },
        { id: "renewal_rate", state: "complete", numerator: 2, denominator: 5, value: 0.4 },
      ],
    },
    economicsDoc: { state: "complete", consolidated: { recognized_revenue: 1000 }, total_cost: 200, contribution: 800 },
  }).outcome, "passed");

  // flow-control
  assert.equal(verifyFlowControlCommissionAndAudit({
    commTrace: { refund_id: "r1", items: [] },
    refundId: "r1",
    planData: { id: "p1", evidence_pack: { sha256: h } },
    planId: "p1",
  }).outcome, "not_run");
  assert.equal(verifyFlowControlCommissionAndAudit({
    commTrace: { refund_id: "r1", items: [{ original_entry_id: "e1", original_run_id: "run1", proposed_adjustment: { amount: "100" } }] },
    refundId: "r1",
    planData: { id: "p1", evidence_pack: { sha256: h } },
    planId: "p1",
  }).outcome, "failed");
  assert.equal(verifyFlowControlCommissionAndAudit({
    commTrace: { refund_id: "r1", items: [] },
    refundId: "r1",
    planData: { id: "p1", evidence_pack: { sha256: "SHA-256" } },
    planId: "p1",
  }).outcome, "failed");
  assert.equal(verifyFlowControlCommissionAndAudit({
    commTrace: { refund_id: "r1", items: [{ original_entry_id: "e1", original_run_id: "run1", proposed_adjustment: { amount: "-100" } }] },
    refundId: "r1",
    planData: { id: "p1", evidence_pack: { sha256: h } },
    planId: "p1",
  }).outcome, "passed");
});

test("operations.mjs enforces real flows, no seeded placeholder, no ambiguous main selectors, and conditional skips", () => {
  const source = readFileSync(new URL("./operations.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(source, /locator\(["']main(?:\s|"|'|\[)/);
  assert.doesNotMatch(source, /\/api\/v1\/member-portfolios\/contracts\//);
  assert.match(source, /\/api\/v1\/member-portfolio-workspaces\/\$\{priv\.contract\}\/authorization/);
  assert.doesNotMatch(source, /\?\?\s*["']seeded["']/);
  assert.match(source, /finalizeItemOutcome\(item,/);
  assert.match(source, /\["S02", "S03", "S04", "S05", "S06", "S07", "S01"\]/);
  assert.doesNotMatch(source, /analytics_visible.*指標口徑/);
  assert.match(source, /verifyX1MultiRecipientDeliveries\(samePub, model\.publication, model\.content\)/);
  assert.doesNotMatch(source, /planData\?\.evidence_pack\?\.sha256 \?\? "SHA-256"/);
  assert.match(source, /if \(!hasNoMatch\)/);
  assert.match(source, /if \(await submittedDetails\.count\(\) === 0\)/);
  assert.match(source, /if \(await returnedAssign\.count\(\) === 0\)/);
});

// Formal caller tests invoking dispatchItem directly (in-memory fake Playwright page/ctx)
function makeFakeCtx(itemId, { records, routeHandler, textByRoute = {}, hasRevokeBtn = true, hasSecondTenant = true, hasReplayBtn = true, hasDraftDetails = false }) {
  let currentRole = null;
  let currentRoute = "/";
  let currentMainText = "";
  let pendingResponseQueue = [];
  let roleCountMap = new Map();
  const expectedHttp = new Set();
  const expectedKey = (m, p, s) => `${String(m).toUpperCase()} ${p} ${s}`;

  const item = {
    id: itemId,
    frame: "F01",
    role: "delivery-operator",
    roles_used: [],
    action: "test",
    expected: "test",
    start_ref: "test",
    status: "running",
    ui_interactions: [],
    assertions: [],
    http_responses: [],
    original_ids: {},
    screenshots: { before: null, after: null, failure: null, extra: [] },
    not_run_reason: null,
    missing_prerequisites: [],
  };

  const makeResp = (r) => {
    const url = r.url.startsWith("http") ? r.url : `http://127.0.0.1:45678${r.url}`;
    const entry = {
      method: r.method || "GET",
      path: new URL(url).pathname,
      status: r.status,
    };
    if (currentRole) entry.role = currentRole;
    if (expectedHttp.has(expectedKey(entry.method, entry.path, entry.status))) entry.expected = true;
    item.http_responses.push(entry);
    return {
      url: () => url,
      status: () => r.status,
      request: () => ({ method: () => r.method || "GET", headers: () => ({ authorization: "Bearer synthetic" }) }),
      headers: () => ({ "content-type": "application/json" }),
      json: async () => r.body ?? {},
      text: async () => (typeof r.body === "string" ? r.body : JSON.stringify(r.body ?? "")),
    };
  };

  const emitResponse = (r) => {
    if (!r) return;
    pendingResponseQueue.push(makeResp(r));
  };

  const makeLocator = (selectorOrText) => {
    const loc = {
      first: () => loc,
      last: () => loc,
      nth: () => loc,
      filter: () => loc,
      locator: (sub) => makeLocator(`${selectorOrText}>>${sub}`),
      getByRole: (role, opts = {}) => makeLocator(`role:${role}:${String(opts.name ?? "")}`),
      getByLabel: (lbl) => makeLocator(`label:${lbl}`),
      getByText: (txt) => makeLocator(`text:${String(txt)}`),
      waitFor: async () => {},
      fill: async () => {},
      selectOption: async () => {},
      innerText: async () => currentMainText,
      evaluateAll: async (fn) => {
        if (String(selectorOrText).includes(".identity select option")) {
          const opts = hasSecondTenant ? [{ value: "tenant-2", textContent: "第二租戶" }] : [{ value: "sales", textContent: "sales" }];
          return typeof fn === "function" ? fn(opts) : opts;
        }
        return typeof fn === "function" ? fn([]) : [];
      },
      count: async () => {
        const s = String(selectorOrText);
        if (s.includes("撤除單戶權益")) return hasRevokeBtn ? 1 : 0;
        if (s.includes("重放回調")) return hasReplayBtn ? 1 : 0;
        if (s.includes("建立下一版草稿")) return hasDraftDetails ? 1 : 0;
        if (s.includes("attachments") || s.includes("附件")) return 0;
        if (s.includes("查看來源規則與候選")) return 0;
        if (s.includes("向 PSP 送出已核准退款")) return 0;
        if (s.startsWith("#main>>text:")) {
          const needle = s.slice("#main>>text:".length);
          const parts = currentMainText.split(needle);
          return Math.max(0, parts.length - 1);
        }
        if (s.includes(".recovery-detail")) return 1;
        return 0;
      },
      click: async () => {
        const res = routeHandler("click", { role: currentRole, route: currentRoute, target: selectorOrText });
        if (res?.text !== undefined) currentMainText = res.text;
        for (const r of res?.responses || []) emitResponse(r);
      },
    };
    return loc;
  };

  const page = {
    url: () => `http://127.0.0.1:45678/admin/?as=${encodeURIComponent(currentRole || "anon")}#${currentRoute}`,
    locator: (sel) => makeLocator(sel),
    getByRole: (role, opts = {}) => makeLocator(`role:${role}:${String(opts.name ?? "")}`),
    getByLabel: (lbl) => makeLocator(`label:${lbl}`),
    getByText: (txt) => makeLocator(`text:${String(txt)}`),
    waitForFunction: async () => {},
    waitForResponse: async (pred, opts = {}) => {
      const deadline = Date.now() + Math.min(opts.timeout ?? 200, 120);
      while (true) {
        const idx = pendingResponseQueue.findIndex(r => {
          try { return pred(r); } catch { return false; }
        });
        if (idx >= 0) {
          const [hit] = pendingResponseQueue.splice(idx, 1);
          return hit;
        }
        if (Date.now() >= deadline) {
          throw new Error("fake waitForResponse timeout");
        }
        await new Promise(r => setTimeout(r, 5));
      }
    },
  };

  let explicitlyNotRun = false;
  const ctx = {
    item,
    page,
    records,
    scenarios: {},
    async visit(role, route) {
      currentRole = role;
      currentRoute = route;
      if (!item.roles_used.includes(role)) item.roles_used.push(role);
      const count = (roleCountMap.get(`${role}:${route}`) || 0) + 1;
      roleCountMap.set(`${role}:${route}`, count);
      const res = routeHandler("visit", { role, route, count });
      currentMainText = res?.text ?? (textByRoute[`${role}:${route}`] ?? "");
      for (const r of res?.responses || []) emitResponse(r);
    },
    interact(type, target, detail) {
      const step = { type, target };
      if (detail !== undefined) step.detail = detail;
      item.ui_interactions.push(step);
    },
    expectHttpStatus(method, path, expectedStatus) {
      const key = expectedKey(method, path, expectedStatus);
      expectedHttp.add(key);
      for (const resp of item.http_responses) {
        if (expectedKey(resp.method, resp.path, resp.status) === key) resp.expected = true;
      }
    },
    observedVersion() { return 1; },
    check(name, condition, expected, actual, kind = "dom") {
      const passed = Boolean(condition);
      item.assertions.push({ check: name, kind, passed, expected, actual });
      if (!passed) throw new Error(`Assertion failed [${name}]: expected=${JSON.stringify(expected)} actual=${JSON.stringify(actual)}`);
    },
    async before() { item.screenshots.before = { file: `${itemId}-b.png`, sha256: "1".repeat(64) }; },
    async after() { item.screenshots.after = { file: `${itemId}-a.png`, sha256: "2".repeat(64) }; },
    async extra() {},
    setNotRun(reason, prerequisites) {
      explicitlyNotRun = true;
      item.status = "not_run";
      item.not_run_reason = reason;
      item.missing_prerequisites = prerequisites;
    },
  };
  return { ctx, item, isNotRun: () => explicitlyNotRun };
}

test("R3 formal caller tests: X7 enforces revoke action/entity, member-a denial, member-b detail readability, and missing responses", async () => {
  const pubId = "pub-1";
  const dA = "deliv-a";
  const dB = "deliv-b";
  const records = {
    model: { delivery: dA, publication: pubId, content: "a".repeat(64), version: 1 },
    private: { delivery: "priv-1" },
  };
  const makeHandler = ({
    revokePath = `/api/v1/deliveries/${dA}/revoke`,
    revokeStatus = 200,
    revokeText = "已撤除單戶權益",
    aFeedItems = [],
    aFeedText = "無交付",
    aDetailStatus = 403,
    aDetailText = "無權限檢視此交付",
    bFeedItems = [{ id: dB, publication_id: pubId, customer_id: "cust-b" }],
    bDetailStatus = 200,
    bDetailText = `交付明細 ${dB}`,
    omitADetail = false,
    omitBDetail = false,
    singleRecipient = false,
  } = {}) => (op, info) => {
    if (op === "visit" && info.role === "delivery-operator") {
      const items = singleRecipient
        ? [{ id: dA, publication_id: pubId, customer_id: "cust-a" }]
        : [
            { id: dA, publication_id: pubId, customer_id: "cust-a" },
            { id: dB, publication_id: pubId, customer_id: "cust-b" },
          ];
      return { text: `交付 ${dA} ${dB}`, responses: [{ url: "/api/v1/deliveries", status: 200, body: { items } }] };
    }
    if (op === "click" && String(info.target).includes("撤除單戶權益")) {
      return { text: revokeText, responses: [{ method: "POST", url: revokePath, status: revokeStatus, body: {} }] };
    }
    if (op === "visit" && info.role === "member-a" && info.route === "/deliveries") {
      return { text: aFeedText, responses: [{ url: "/api/v1/deliveries", status: 200, body: { items: aFeedItems } }] };
    }
    if (op === "visit" && info.role === "member-a" && info.route === `/deliveries/${dA}`) {
      return { text: aDetailText, responses: omitADetail ? [] : [{ url: `/api/v1/deliveries/${dA}`, status: aDetailStatus, body: {} }] };
    }
    if (op === "visit" && info.role === "member-b" && info.route === "/deliveries") {
      return { text: `清單 ${dB}`, responses: [{ url: "/api/v1/deliveries", status: 200, body: { items: bFeedItems } }] };
    }
    if (op === "visit" && info.role === "member-b" && info.route === `/deliveries/${dB}`) {
      return { text: bDetailText, responses: omitBDetail ? [] : [{ url: `/api/v1/deliveries/${dB}`, status: bDetailStatus, body: { id: dB } }] };
    }
    return { text: "", responses: [] };
  };

  // Positive
  const ok = makeFakeCtx("X7", { records, routeHandler: makeHandler() });
  await dispatchItem(ok.ctx);
  assert.equal(ok.isNotRun(), false);
  assert.deepEqual(ok.item.roles_used, ["delivery-operator", "member-a", "member-b"]);
  assert.equal(ok.item.original_ids.member_b_delivery, dB);
  assert.ok(ok.item.http_responses.some(r => r.role === "member-b" && r.path === `/api/v1/deliveries/${dB}` && r.status === 200));

  // Negative cases
  const badCases = [
    ["wrong_revoke_action_retry", { revokePath: `/api/v1/deliveries/other/retry` }, /unexpected revocation action path/],
    ["wrong_revoke_entity", { revokePath: `/api/v1/deliveries/other/revoke` }, /wrong delivery/],
    ["a_still_readable_detail", { aDetailStatus: 200 }, /member-a could still read/],
    ["a_still_in_feed", { aFeedItems: [{ id: dA, publication_id: pubId, customer_id: "cust-a" }] }, /member-a feed still contains/],
    ["b_lost_access", { bDetailStatus: 403 }, /member-b lost access/],
    ["b_dom_missing_id", { bDetailText: "空白明細" }, /x7_member_b_still_readable/],
    ["missing_a_detail_response", { omitADetail: true }, /response missing/],
    ["missing_b_detail_response", { omitBDetail: true }, /response missing/],
  ];
  for (const [label, opts, pattern] of badCases) {
    const fc = makeFakeCtx("X7", { records, routeHandler: makeHandler(opts) });
    await assert.rejects(() => dispatchItem(fc.ctx), pattern, label);
  }

  // Honest not_run when single recipient
  const nr = makeFakeCtx("X7", { records, routeHandler: makeHandler({ singleRecipient: true }) });
  await dispatchItem(nr.ctx);
  assert.equal(nr.isNotRun(), true);
  assert.equal(nr.item.status, "not_run");
});

test("R3 formal caller tests: X9 captures sales & cross-tenant responses concurrently with no 403 fallback", async () => {
  const caseId = "aml-case-1";
  const records = { aml: { refer_last: "pay-1" } };
  const makeHandler = ({
    salesStatus = 403,
    omitSalesResp = false,
    crossStatus = 404,
    omitCrossResp = false,
    crossText = "找不到案件",
    crossBody = { error: "not_found" },
  } = {}) => (op, info) => {
    if (op === "visit" && info.role === "aml-officer") {
      return { text: caseId, responses: [] };
    }
    if (op === "click" && String(info.target).includes("搜尋受限案件")) {
      return { text: caseId, responses: [{ url: "/api/v1/aml/cases", status: 200, body: { items: [{ id: caseId }] } }] };
    }
    if (op === "click" && String(info.target).includes(".m04-case-row")) {
      return { text: `案件 ${caseId}`, responses: [{ url: `/api/v1/aml/cases/${caseId}`, status: 200, body: { id: caseId, version: 1 } }] };
    }
    if (op === "visit" && info.role === "aml-supervisor") {
      return { text: `案件 ${caseId}`, responses: [{ url: `/api/v1/aml/cases/${caseId}`, status: 200, body: { id: caseId, version: 1 } }] };
    }
    if (op === "visit" && info.role === "sales" && info.route === `/aml/cases/${caseId}`) {
      return { text: "無權限檢視此資料", responses: omitSalesResp ? [] : [{ url: `/api/v1/aml/cases/${caseId}`, status: salesStatus, body: {} }] };
    }
    if (op === "visit" && info.role === "sales" && info.route === "/aml/cases") {
      return { text: "申請檢核狀態", responses: [] };
    }
    if (op === "visit" && info.role === "tenant-2" && info.route === `/aml/cases/${caseId}`) {
      return { text: crossText, responses: omitCrossResp ? [] : [{ url: `/api/v1/aml/cases/${caseId}`, status: crossStatus, body: crossBody }] };
    }
    return { text: "", responses: [] };
  };

  // Positive
  const ok = makeFakeCtx("X9", { records, routeHandler: makeHandler() });
  await dispatchItem(ok.ctx);
  assert.equal(ok.isNotRun(), false);
  assert.ok(ok.item.assertions.some(a => a.check === "x9_sales_case_http_denied" && a.kind === "http" && a.actual === 403));
  assert.ok(ok.item.assertions.some(a => a.check === "x9_cross_tenant_not_found" && a.kind === "dom" && !a.actual.includes(caseId)));

  // Negatives (including missing sales response — no ?? 403 fallback!)
  for (const [label, opts, pattern] of [
    ["omit_sales_resp", { omitSalesResp: true }, /x9_sales_case_http_denied/],
    ["sales_200", { salesStatus: 200 }, /x9_sales_case_http_denied/],
    ["omit_cross_resp", { omitCrossResp: true }, /must return 404/],
    ["cross_200", { crossStatus: 200 }, /must return 404/],
    ["cross_dom_leaks_case_id", { crossText: `找不到 ${caseId}` }, /leaked caseId/],
    ["cross_blank_dom", { crossText: "   " }, /x9_cross_tenant_not_found/],
  ]) {
    const fc = makeFakeCtx("X9", { records, routeHandler: makeHandler(opts) });
    await assert.rejects(() => dispatchItem(fc.ctx), pattern, label);
  }

  // Honest not_run when single tenant
  const nr = makeFakeCtx("X9", { records, hasSecondTenant: false, routeHandler: makeHandler() });
  await dispatchItem(nr.ctx);
  assert.equal(nr.isNotRun(), true);
});

test("R3 formal caller tests: business DOM visibility checks fail when API succeeds but DOM omits values", async () => {
  const sha = "a".repeat(64);
  const shaPrefix = sha.slice(0, 12);

  // X1: healthy API with 2 recipients, missing DOM values must fail
  const x1Records = { model: { decision: "dec-1", publication: "pub-1", delivery: "d1", content: sha, version: 1 } };
  const x1Items = [
    { id: "d1", customer_id: "c1", publication_id: "pub-1", content_sha256: sha, acceptance_id: "acc-1", status: "accepted" },
    { id: "d2", customer_id: "c2", publication_id: "pub-1", content_sha256: sha, acceptance_id: "acc-2", status: "accepted" },
  ];
  const makeX1 = (mainText) => makeFakeCtx("X1", {
    records: x1Records,
    routeHandler: (op, info) => {
      if (op === "visit" && info.role === "service-agent") return { text: "pub-1", responses: [{ url: "/api/v1/publications/pub-1", status: 200, body: { id: "pub-1" } }] };
      if (op === "visit" && info.role === "delivery-operator") return { text: mainText, responses: [{ url: "/api/v1/deliveries", status: 200, body: { items: x1Items } }] };
      return { text: mainText, responses: [] };
    },
  });
  await dispatchItem(makeX1(`d1 d2 ${shaPrefix} acc-1 acc-2`).ctx);
  await assert.rejects(() => dispatchItem(makeX1(`d1 ${shaPrefix} acc-1 acc-2`).ctx), /x1_multi_recipient_deliveries_visible/);
  await assert.rejects(() => dispatchItem(makeX1(`d1 d2 acc-1 acc-2`).ctx), /x1_multi_recipient_content_match/);
  await assert.rejects(() => dispatchItem(makeX1(`d1 d2 ${shaPrefix} acc-1`).ctx), /x1_distinct_acceptance_ids/);
  await assert.rejects(() => dispatchItem(makeX1(`d1 d2 ${shaPrefix} acc-1 acc-2 已送達`).ctx), /x1_delivery_not_presumed/);

  // X10: healthy API with v1=5, v2=6, DOM omitting v2 denominator must fail
  const x10Records = { sales: { S01: "s01-id" } };
  const supCohorts = {
    cohorts: [
      { offer: "o", month: "m", segment: "s", campaign: "c", rule_number: 1, denominator: 5, success_rate: 0.4 },
      { offer: "o", month: "m", segment: "s", campaign: "c", rule_number: 2, denominator: 6, success_rate: 0.5 },
    ],
    comparisons: [{ offer: "o", month: "m", segment: "s", campaign: "c", baseline_number: 1, current_number: 2 }],
  };
  const makeX10 = (supText) => makeFakeCtx("X10", {
    records: x10Records,
    hasDraftDetails: false,
    routeHandler: (op, info) => {
      if (op === "visit" && info.role === "sales-supervisor" && info.route === "/crm/funnel") {
        return { text: supText, responses: [{ url: "/api/v1/crm/sources/S01/cohorts", status: 200, body: supCohorts }] };
      }
      if (op === "visit" && info.role === "marketing" && info.route === "/crm/funnel") {
        return { text: "marketing", responses: [{ url: "/api/v1/crm/sources/S01/cohorts", status: 200, body: { cohorts: [], comparisons: [] } }] };
      }
      return { text: "S01", responses: [] };
    },
  });
  await dispatchItem(makeX10("v1 分母 5 / v2 分母 6").ctx);
  await assert.rejects(() => dispatchItem(makeX10("v1 分母 5").ctx), /x10_v2_mature_denominator_visible/);

  // flow-sales: healthy API with upgrade=7, renewal=9, DOM omitting renewal=9 must fail
  const fsRecords = { standard: { opportunity_id: "opp-1" }, sales: { S01: "s01" }, upgrade: { application_id: "app-1" } };
  const makeFs = (supText, finText) => makeFakeCtx("flow-sales", {
    records: fsRecords,
    routeHandler: (op, info) => {
      if (op === "visit" && info.role === "sales-supervisor" && info.route === "/crm/worklists") {
        return { text: "S01", responses: [{ url: "/api/v1/crm/sources/S01", status: 200, body: { active_rule: 1 } }] };
      }
      if (op === "click" && info.route === "/crm/worklists") {
        const m = /S0[1-7]/.exec(String(info.target));
        const src = m ? m[0] : "S01";
        return { text: src, responses: [{ url: `/api/v1/crm/sources/${src}`, status: 200, body: { active_rule: 1 } }] };
      }
      if (op === "visit" && info.role === "sales") {
        return { text: "業務機會 已轉換", responses: [{ url: "/api/v1/crm/opportunities/opp-1", status: 200, body: { id: "opp-1" } }] };
      }
      if (op === "visit" && info.role === "sales-supervisor" && info.route === "/crm/funnel") {
        return { text: supText, responses: [{ url: "/api/v1/crm/sources/S01/cohorts", status: 200, body: { source: "S01", cohorts: [{ denominator: 4, success_rate: 0.5 }], screening: [] } }] };
      }
      if (op === "visit" && info.role === "finance-operator") {
        return {
          text: finText,
          responses: [{
            url: "/api/v1/analytics/metrics",
            status: 200,
            body: {
              metrics: [
                { id: "same_source_upgrade_rate", state: "complete", numerator: 1, denominator: 7, value: 1 / 7 },
                { id: "renewal_rate", state: "complete", numerator: 2, denominator: 9, value: 2 / 9 },
              ],
            },
          }],
        };
      }
      if (op === "click" && String(info.target).includes("套用")) {
        return {
          text: finText,
          responses: [{ url: "/api/v1/analytics/service-economics", status: 200, body: { state: "complete", consolidated: { recognized_revenue: 1000 }, total_cost: 200, contribution: 800 } }],
        };
      }
      return { text: "", responses: [] };
    },
  });
  await dispatchItem(makeFs("篩選品質 成熟 4", "三條服務鏈的收入與成本 升級分母 7 續約分母 9 貢獻 800").ctx);
  await assert.rejects(() => dispatchItem(makeFs("篩選品質 成熟 4", "三條服務鏈的收入與成本 升級分母 7 貢獻 800").ctx), /sales_renewal_denominator_visible/);

  // flow-control: healthy API with commissionEntryId="comm-1" & -100, DOM omitting ID/amount must fail
  const planUuid = "00000000-0000-4000-8000-000000000099";
  const fcRecords = {
    standard: { payment_id: "pay-1" },
    finance: { refund_id: "ref-1", journal: "jrn-1" },
    aml: { refer_last: "pay-1" },
    material: "mat-1",
    audit: planUuid,
  };
  const makeFc = (commText) => makeFakeCtx("flow-control", {
    records: fcRecords,
    routeHandler: (op, info) => {
      if (op === "visit" && info.route === "/finance/reconciliation") return { text: "pay-1", responses: [] };
      if (op === "click" && info.route === "/finance/reconciliation") return { text: "pay-1", responses: [{ url: "/api/v1/finance/payments/pay-1/trace", status: 200, body: {} }] };
      if (op === "visit" && info.route === "/crm/funnel") {
        return {
          text: "三條服務鏈的收入與成本",
          responses: [
            { url: "/api/v1/crm/funnel-metrics", status: 403, body: {} },
            { url: "/api/v1/analytics/metrics", status: 200, body: {} },
          ],
        };
      }
      if (op === "visit" && info.route === "/finance/refunds/ref-1") return { text: "jrn-1", responses: [{ url: "/api/v1/finance/refunds/ref-1/impact", status: 200, body: { refund: { version: 1 } } }] };
      if (op === "visit" && info.route === "/commissions") return { text: "原獎金批次與退款調整", responses: [] };
      if (op === "click" && info.route === "/commissions") {
        return {
          text: commText,
          responses: [{
            url: "/api/v1/commissions/refunds/ref-1/trace",
            status: 200,
            body: { refund_id: "ref-1", items: [{ original_entry_id: "comm-1", original_run_id: "run-1", proposed_adjustment: { amount: "-100" } }] },
          }],
        };
      }
      if (op === "visit" && info.role === "aml-officer") return { text: "案件", responses: [] };
      if (op === "click" && info.role === "aml-officer") return { text: "案件", responses: [{ url: "/api/v1/aml/cases", status: 200, body: { items: [] } }] };
      if (op === "visit" && info.role === "sales") return { text: "申請檢核狀態", responses: [] };
      if (op === "visit" && info.role === "compliance-reviewer") return { text: "v2", responses: [{ url: "/api/v1/compliance/materials", status: 200, body: { items: [{ id: "mat-1", version: 2 }] } }] };
      if (op === "visit" && info.role === "internal-auditor") return { text: sha, responses: [] };
      if (op === "click" && info.role === "internal-auditor") {
        return { text: sha, responses: [{ url: `/api/v1/audit/plans/${planUuid}`, status: 200, body: { id: planUuid, version: 1, evidence_pack: { sha256: sha } } }] };
      }
      if (op === "visit" && info.role === "compliance-supervisor") return { text: "人員資格與權限", responses: [] };
      if (op === "visit" && info.role === "finance-checker") return { text: "結果", responses: [{ url: "/api/v1/operations/recovery", status: 200, body: {} }] };
      return { text: "", responses: [] };
    },
  });
  await dispatchItem(makeFc("原獎金批次與退款調整 comm-1 調整 -100").ctx);
  await assert.rejects(() => dispatchItem(makeFc("原獎金批次與退款調整 -100").ctx), /flow_control_commission_reversal_visible/);
  await assert.rejects(() => dispatchItem(makeFc("原獎金批次與退款調整 comm-1").ctx), /flow_control_commission_reversal_amount_visible/);
});
