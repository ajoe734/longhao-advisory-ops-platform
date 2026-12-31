import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { appendFileSync, existsSync, mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import {
  browserGuard,
  uc19Recusable, uc19Receipt, uc19Evidence, uc19Target,
  recordCustomerRows,
  ProductDefectError,
  checkDraftIsolation,
  closedPolicyScopes,
  withF17Hold,
  withRuleClock,
  provePolicyReturn,
  materialUseProof,
  submitMaterialUse,
  EXECUTION_ORDER,
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  SCOPES,
  amount,
  filtersAt,
  finalizeItemOutcome,
  findUnexpectedHttpErrors,
  hasVersionEqualsEntityCollision,
  hasVersionToken,
  linkTarget,
  parseCostHeadings,
  parseMidnightPeriod,
  parseRevenueRunSummary,
  selectRecognitionRunFromTrace,
  selectTargetRevenueRun,
  selectPeriodCloseForRun,
  formatBalancedTotals,
  MATCHING_STATE_LABELS,
  MATCHING_REASON_LABELS,
  dispatchItem,
  unknownRefundEvidence,
  runRemainingItems,
  validateDelivery,
  validatePage,
  validateTotals,
  returnReconciliation,
  verifyFlowControlCommissionAndAudit,
  verifyFlowSalesMetrics,
  verifyX10DualVersionMatureCohorts,
  verifyNeutralExport,
  verifyX1RecipientReceipts,
  x8ReplayError,
  verifyX9CrossTenantIsolation,
} from "./operations.mjs";
import { SCOPES as DEV7_SCOPES, dev10EventId, projectResponse } from "../ux4-uat-operations-windows/operations.mjs";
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
  assert.ok(pos("UC-18.return") < pos("UC-18.exception"));
  assert.ok(pos("UC-18.exception") < pos("UC-18.normal"));
  assert.ok(pos("UC-20.normal") < pos("UC-20.exception"));
  assert.ok(pos("UC-20.exception") < pos("UC-20.return"));
  assert.ok(pos("UC-20.return") < pos("UC-20.recovered"));
  assert.ok(pos("UC-20.recovered") < pos("flow-control"));
  assert.ok(pos("F20") < pos("UC-21.recovered"));
  assert.ok(pos("UC-21.recovered") < pos("X5"));
  assert.ok(pos("UC-21.recovered") < pos("F05"));
  assert.ok(pos("UC-21.recovered") < pos("F10"));
  assert.ok(pos("UC-21.recovered") < pos("F14"));
  assert.ok(pos("UC-21.recovered") < pos("forms"));
  assert.ok(pos("UC-21.recovered") < pos("handoff"));
  assert.ok(pos("UC-21.recovered") < pos("UC-15.return"));
  assert.ok(pos("UC-21.recovered") < pos("UC-16.normal"));
  assert.ok(pos("UC-16.return") < pos("UC-21.return"));
  assert.ok(pos("UC-15.recovered") < pos("F08"));
  assert.ok(pos("F07") < pos("X10"));
  assert.ok(pos("flow-sales") < pos("X10"));
  assert.ok(pos("F12") < pos("X2"));
  assert.ok(pos("receipts") < pos("X2"));
  assert.ok(pos("flow-private") < pos("X2"));
  assert.ok(pos("X2") < pos("X6"));
  assert.ok(pos("X2") < pos("F17") && pos("F17") < pos("X6"));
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

test("F13 records the extra row as a product failure even if the next tab matches", () => {
  const item = { assertions: [] };
  const source = { source: "signals", items: Array.from({ length: 14 }) };
  assert.equal(recordCustomerRows(item, source, 14), null);
  const error = recordCustomerRows(item, source, 15);
  assert.ok(error instanceof ProductDefectError);
  assert.equal(error.productCard, "UX4-PROFILE");
  assert.equal(error.actual, 15);
  assert.equal(error.expected, 14);
  assert.equal(recordCustomerRows(item, { source: "services", items: [{}] }, 1), null);
  assert.deepEqual(item.assertions.map(row => row.passed), [true, false, true]);
});

test("UC-18 ignores the previous reviewer's in-flight refresh on a role change", async () => {
  const response = role => ({
    request: () => ({ method: () => "GET", headers: () => ({ authorization: "Bearer synthetic-" + role }) }),
    url: () => "http://127.0.0.1:8000/api/v1/compliance/materials",
    status: () => 200,
    json: async () => { throw new Error(role === "marketing" ? "current queue" : "discarded page"); },
  });
  const ctx = {
    item: { id: "UC-18.exception" }, records: { material: "known" }, check() {},
    visit: async role => assert.equal(role, "marketing"),
    page: {
      waitForResponse: async matches => [response("compliance-reviewer"), response("marketing")].find(matches),
    },
  };
  await assert.rejects(dispatchItem(ctx), /current queue/);
});

test("UC-21.entry listens before opening the original work item and never reloads it", async () => {
  let subscribed = false;
  const locator = {
    count: async () => 1, waitFor: async () => {}, selectOption: async () => {},
    innerText: async () => "確認訊號交付結果", getByRole: () => locator,
    filter: () => ({ count: async () => 0 }),
    click: async () => { assert.ok(subscribed, "missed navigation"); throw new Error("observed click"); },
  };
  const ctx = {
    item: { id: "UC-21.entry", assertions: [], original_ids: {}, roles_used: [], ui_interactions: [], http_responses: [] },
    records: { recovery: { unknown: ["known"] } },
    check(name, ok, expected, actual, kind = "dom") {
      ctx.item.assertions.push({ check: name, kind, passed: Boolean(ok), expected, actual });
      assert.ok(ok, `${name}: expected=${expected} actual=${actual}`);
    },
    visit() {}, interact() {}, before() {},
    page: {
      locator: () => locator, getByRole: () => locator, waitForFunction: async () => {},
      waitForResponse: async pred => {
        const workRes = {
          request: () => ({ method: () => "GET", headers: () => ({ authorization: "Bearer synthetic-delivery-operator" }) }),
          url: () => "http://127.0.0.1:8000/api/v1/work-items",
          status: () => 200,
          json: async () => ({ items: [{ work_item_id: "delivery:known", workspace: "發布與交付" }] }),
        };
        if (pred(workRes)) return workRes;
        subscribed = true;
      },
      reload: async () => assert.fail("unexpected reload"),
    },
  };
  await assert.rejects(dispatchItem(ctx), /observed click/);
});

test("origin guard preserves the first safe diagnostic and blocks even same-item requests", async () => {
  const origin = "http://127.0.0.1:8080";
  for (const cause of ["origin", "fetch", "status 302", "fulfill", "pageerror", "crash", "off-origin"]) {
    const guard = browserGuard(origin);
    const page = new EventEmitter();
    guard.watch(page);
    guard.track({ id: "F01", ui_interactions: [{ target: "private" }], assertions: [{ actual: "private" }] });
    const calls = [];
    const route = {
      request: () => ({ url: () => origin + "/private" }),
      async fetch({ maxRedirects }) {
        calls.push("fetch");
        assert.equal(maxRedirects, 0);
        return { status: () => 200 };
      },
      async fulfill() { calls.push("fulfill"); },
      async abort() { calls.push("abort"); },
    };
    await guard.route(route);
    guard.assertHealthy();
    assert.deepEqual(calls, ["fetch", "fulfill"]);
    if (cause === "pageerror") page.emit("pageerror", new TypeError("private"));
    else if (cause === "crash") page.emit("crash");
    else if (cause === "off-origin") assert.throws(() => guard.checkOrigin("about:blank"));
    else {
      const bad = { ...route };
      if (cause === "origin") bad.request = () => ({ url: () => "https://example.invalid/private" });
      else if (cause === "status 302") bad.fetch = async () => ({ status: () => 302 });
      else bad[cause] = async () => { throw new Error("private"); };
      await guard.route(bad);
      assert.equal(calls.at(-1), "abort");
    }
    calls.length = 0;
    page.emit("pageerror", { name: "private", message: "private" });
    await guard.route(route);
    assert.deepEqual(calls, ["abort"]);
    assert.throws(guard.assertHealthy, new RegExp(cause + ".*F01 after 1 interactions, 1 checks"));
    assert.doesNotMatch(guard.failure.message, /private/);
  }
});

test("the guard keeps each API response body for the request that received it", async () => {
  const origin = "http://127.0.0.1:8080";
  const guard = browserGuard(origin);
  const send = async (path, body) => {
    const request = { url: () => origin + path };
    const order = [];
    await guard.route({
      request: () => request, abort: async () => assert.fail("aborted"),
      fetch: async () => ({ status: () => 200, body: async () => { order.push("body"); return Buffer.from(body); } }),
      fulfill: async () => { order.push("fulfill"); },
    });
    return [guard.body(request)?.toString(), order];
  };
  // The body is read before the page receives the response, so a navigation cannot lose it.
  assert.deepEqual(await send("/api/v1/publications", "first"), ["first", ["body", "fulfill"]]);
  assert.deepEqual(await send("/api/v1/publications", "second"), ["second", ["body", "fulfill"]]);
  assert.deepEqual(await send("/admin/index.html", "page"), [undefined, ["fulfill"]]);
  guard.assertHealthy();
});

test("stop after the first unhealthy page instead of attributing its failure to later IDs", async () => {
  const called = [];
  const session = {
    selectedIds: ["F01", "F02", "F03"],
    runItem(id) { called.push(id); },
    assertHealthy() {
      if (called.length) throw new Error("origin guard: fetch");
    },
  };
  await assert.rejects(runRemainingItems(session), /origin guard: fetch/);
  assert.deepEqual(called, ["F01"]);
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
  itemFailedAssert.assertions.push({ check: "x7_supervisor_suspend_buttons", kind: "dom", passed: false, expected: 0, actual: 1 });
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

const uid = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

function recipientRow(n, changes = {}) {
  return {
    id: uid(n * 10 + 1), customer_id: uid(n * 10 + 2), publication_id: uid(1), content_sha256: "a".repeat(64),
    state: "delivered", accepted_at: "2026-12-30T00:00:00Z", delivered_at: "2026-12-30T00:00:00Z", version: 3, channel: "legendflow",
    provider_message_ref: `synthetic-${n}`, entitlement_id: uid(n * 10 + 5), entitlement_version: 2,
    receipts: [{ id: uid(n * 10 + 3), event_id: uid(n * 10 + 4), state: "delivered", applied: true }], ...changes,
  };
}

/** What the fixture recorded when it sent the publication to member n. */
const sentTo = n => ({ customer: uid(n * 10 + 2), delivery: uid(n * 10 + 1), entitlement: uid(n * 10 + 5), receipt: uid(n * 10 + 3), receipt_event: uid(n * 10 + 4) });

function callbackReplay(changes = {}) {
  return {
    available: true, refund_id: uid(81), callback_refund_id: uid(81),
    callback_event_id: dev10EventId("x8-refund-callback", uid(81)),
    quarantined_event_id: dev10EventId("x8-refund-callback-repeat", uid(81)),
    exchanges: [["x8-refund-callback", "duplicate"], ["x8-refund-callback-repeat", "quarantined"]].map(([kind, status]) => ({
      request: { event_id: dev10EventId(kind, uid(81)), refund_id: uid(81), evidence_asset_id: uid(84) }, response: { status },
    })),
    duplicate_status: "duplicate", quarantined_status: "quarantined", receipt_id: uid(84),
    journal_ids_before: [uid(83)], journal_ids_after: [uid(83)], submit_count_before: 1, submit_count_after: 1,
    before_refund_version: 7, after_refund_version: 7, ...changes,
  };
}

test("X8 counts every posting and submission of the same callback before and after its replay", () => {
  assert.equal(x8ReplayError(callbackReplay(), 7), null);
  for (const changes of [
    { submit_count_after: 2 }, { submit_count_before: undefined }, { journal_ids_after: [uid(83), uid(88)] },
    { journal_ids_after: [uid(88)] }, { journal_ids_before: undefined }, { callback_refund_id: uid(82) },
    { callback_event_id: null }, { quarantined_event_id: callbackReplay().callback_event_id }, { duplicate_status: "accepted" },
    { quarantined_status: "accepted" }, { receipt_id: undefined }, { after_refund_version: 8 },
  ]) {
    assert.ok(x8ReplayError(callbackReplay(changes), 7), JSON.stringify(changes));
  }
  assert.ok(x8ReplayError(callbackReplay(), undefined));
});

test("F2 business verifiers enforce X1, X7, X8, X9, X10, flow-sales and flow-control invariants", () => {
  const h = "a".repeat(64);
  // X1: the frozen M09 list returns state, accepted_at and receipts[].id/event_id, not status or acceptance_id.
  const x1 = (rows, members = [1, 2]) => verifyX1RecipientReceipts(rows, { publication: uid(1), content: h, members: members.map(sentTo) });
  assert.equal(x1([]).outcome, "failed");
  // One recipient, an unknown recipient or a member without a row is not the publication the fixture sent.
  assert.equal(x1([recipientRow(1)]).outcome, "failed");
  assert.equal(x1([recipientRow(1)], [1]).outcome, "failed");
  assert.equal(x1([recipientRow(1), recipientRow(2)], [1, 3]).outcome, "failed");
  assert.equal(x1([recipientRow(1), recipientRow(2), recipientRow(3)]).outcome, "failed");
  assert.equal(x1([recipientRow(2), recipientRow(1)]).outcome, "passed");
  const two = x1([recipientRow(1), recipientRow(2)]);
  assert.equal(two.outcome, "passed");
  assert.deepEqual(two.recipients.map(r => [r.delivery_id, r.receipt_id, r.event_id, r.state]),
    [1, 2].map(n => [uid(n * 10 + 1), uid(n * 10 + 3), uid(n * 10 + 4), "delivered"]));
  for (const changes of [
    { content_sha256: "b".repeat(64) }, { publication_id: uid(9) }, { id: uid(11) }, { customer_id: uid(12) },
    { receipts: [] }, { receipts: undefined }, { accepted_at: null }, { state: undefined, status: "delivered" },
    { receipts: [{ id: uid(13), event_id: uid(24), state: "delivered", applied: true }] },
    { receipts: [{ id: uid(23), event_id: uid(14), state: "delivered", applied: true }] },
    { receipts: [{ id: uid(23), event_id: uid(24), state: "accepted", applied: true }] },
    { receipts: [{ id: uid(23), event_id: uid(24), state: "delivered", applied: false }] },
    { receipts: undefined, acceptance_id: uid(23), status: "delivered" },
  ]) {
    assert.equal(x1([recipientRow(1), recipientRow(2, changes)]).outcome, "failed", JSON.stringify(changes));
  }

  // X9
  const x9 = changes => verifyX9CrossTenantIsolation({
    salesCaseStatus: 403, salesDeniedText: "無權限", salesQueueText: "申請檢核狀態", crossTenantCaseStatus: 404,
    crossTenantBody: { error: "not_found" }, crossTenantVisibleText: "無權限", restrictedIds: [uid(5), uid(6)], ...changes,
  }).ok;
  assert.equal(x9({}), true);
  for (const id of [uid(5), uid(6)]) {
    for (const key of ["salesDeniedText", "salesQueueText", "crossTenantBody", "crossTenantVisibleText"]) {
      assert.equal(x9({ [key]: `無權限 ${id}` }), false, `${key} leaks ${id}`);
    }
  }
  assert.equal(x9({ salesCaseStatus: 200 }), false);
  assert.equal(x9({ crossTenantCaseStatus: 200 }), false);
  assert.equal(x9({ salesDeniedText: undefined }), false);
  assert.equal(x9({ restrictedIds: [uid(5), undefined] }), false);

  // X10
  const mktClean = { cohorts: [{ salespeople: [], opportunity_ids: [] }], comparisons: [] };
  assert.equal(verifyX10DualVersionMatureCohorts({ cohorts: [], comparisons: [] }, 1, 2, mktClean).outcome, "failed");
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
      { offer: "o", month: "m", segment: "s", campaign: "c", rule_number: 1, denominator: 5, success_rate: 0.4, maturity_days: 7, opportunity_ids: ["1"] },
      { offer: "o", month: "m", segment: "s", campaign: "c", rule_number: 2, denominator: 6, success_rate: 0.5, maturity_days: 7, opportunity_ids: ["2"] },
    ],
    comparisons: [{ offer: "o", month: "m", segment: "s", campaign: "c", baseline_number: 1, current_number: 2 }],
  }, 1, 2, mktClean).outcome, "passed");
  // The same opportunities, or another window, are not a second sample.
  for (const change of [{ opportunity_ids: ["1"] }, { maturity_days: 30 }]) {
    assert.equal(verifyX10DualVersionMatureCohorts({
      cohorts: [1, 2].map(n => ({ offer: "o", month: "m", segment: "s", campaign: "c", rule_number: n, denominator: 5, success_rate: 0.4,
        maturity_days: 7, opportunity_ids: [String(n)], ...(n === 2 ? change : {}) })),
      comparisons: [{ offer: "o", month: "m", segment: "s", campaign: "c", baseline_number: 1, current_number: 2 }],
    }, 1, 2, mktClean).outcome, "failed");
  }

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
    economicsDoc: { state: "complete", consolidated: { recognized: "1000" }, total_cost: 200, contribution: 500 },
  }).outcome, "failed");
  assert.equal(verifyFlowSalesMetrics({
    cohortsDoc: { source: "S01", cohorts: [{ denominator: 4, success_rate: 0.5 }], screening: [] },
    metricsDoc: {
      metrics: [
        { id: "same_source_upgrade_rate", state: "complete", numerator: 1, denominator: 4, value: 0.25 },
        { id: "renewal_rate", state: "complete", numerator: 2, denominator: 5, value: 0.4 },
      ],
    },
    economicsDoc: { state: "complete", consolidated: { recognized: "1000" }, total_cost: 200, contribution: 800 },
  }).outcome, "passed");

  // Recognized revenue stays on record while costs are missing. A contribution still needs both.
  const economics = economicsDoc => verifyFlowSalesMetrics({
    cohortsDoc: { source: "S01", cohorts: [], screening: [] }, metricsDoc: { metrics: [] }, economicsDoc,
  });
  const partial = economics({ state: "unavailable", consolidated: { recognized: "138285.71" }, total_cost: null, contribution: null });
  assert.deepEqual([partial.outcome, partial.recognizedRevenue, partial.totalCost, partial.contribution], ["not_run", 138285.71, null, null]);
  assert.equal(economics({ state: "unavailable", consolidated: { recognized: null }, total_cost: "3", contribution: "12" }).outcome, "failed");
  assert.equal(economics({ state: "unavailable", consolidated: { recognized: "x" }, total_cost: null, contribution: null }).outcome, "failed");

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
  }).outcome, "not_run");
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
  assert.match(source, /verifyX1RecipientReceipts\(samePub, signal\)/);
  assert.doesNotMatch(source, /planData\?\.evidence_pack\?\.sha256 \?\? "SHA-256"/);
  assert.match(source, /if \(await submittedDetails\.count\(\) === 0\)/);
  assert.match(source, /if \(await returnedAssign\.count\(\) === 0\)/);
});

// Formal caller tests invoking dispatchItem directly (in-memory fake Playwright page/ctx)
function makeFakeCtx(itemId, { records, routeHandler, cellText, control, textByRoute = {}, hasSecondTenant = true, repoDir }) {
  let currentRole = null;
  let currentRoute = "/";
  let currentMainText = "";
  let pendingResponseQueue = [];
  let roleCountMap = new Map();
  const expectedHttp = new Set();
  const expectedKey = (m, p, s) => `${String(m).toUpperCase()} ${p} ${s}`;

  const matrixMeta = manualMatrix[itemId] || {};
  const item = {
    id: itemId,
    frame: matrixMeta.frame || "F01",
    role: matrixMeta.role || "delivery-operator",
    roles_used: [],
    action: "test",
    expected: "test",
    start_ref: matrixMeta.start_ref || "test",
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
      sequence: item.http_responses.length + 1,
      method: r.method || "GET",
      path: new URL(url).pathname,
      status: r.status,
    };
    if (r.if_match !== undefined) entry.if_match = r.if_match;
    if (r.request_body !== undefined) entry.request_body = r.request_body;
    const roleHeader = r.role || currentRole;
    if (roleHeader) entry.role = roleHeader;
    if (expectedHttp.has(expectedKey(entry.method, entry.path, entry.status))) entry.expected = true;
    const readback = projectResponse(entry.path, r.status, Buffer.from(JSON.stringify(r.body ?? {})));
    if (readback !== undefined) entry.response_body = readback;
    item.http_responses.push(entry);
    return {
      url: () => url,
      status: () => r.status,
      request: () => ({ method: () => r.method || "GET", headers: () => ({ authorization: roleHeader ? `Bearer synthetic-${roleHeader}` : "Bearer synthetic" }) }),
      headers: () => ({ "content-type": "application/json", ...(r.etag ? { etag: `"${r.etag}"` } : {}) }),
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
      nth: i => cellText ? makeLocator(selectorOrText + ":nth(" + i + ")") : loc,
      filter: ({ has, hasText } = {}) => {
        if (has && cellText) return makeLocator(selectorOrText + ">>" + has.selector);
        if (hasText !== undefined) return makeLocator(selectorOrText + ">>" + String(hasText));
        return loc;
      },
      selector: selectorOrText,
      locator: (sub) => makeLocator(`${selectorOrText}>>${sub}`),
      getByRole: (role, opts = {}) => makeLocator(`role:${role}:${String(opts.name ?? "")}`),
      getByLabel: (lbl) => makeLocator(`label:${lbl}`),
      getByText: (txt) => makeLocator(`text:${String(txt)}`),
      waitFor: async () => {},
      fill: async () => {},
      selectOption: async () => {},
      innerText: async () => cellText?.(selectorOrText, currentMainText) ?? currentMainText,
      evaluateAll: async (fn, arg) => {
        if (String(selectorOrText).includes(".identity select option")) {
          const opts = hasSecondTenant ? [{ value: "tenant-2-aml-officer", textContent: "第二租戶" }] : [{ value: "sales", textContent: "sales" }];
          return typeof fn === "function" ? fn(opts, arg) : opts;
        }
        return typeof fn === "function" ? fn([], arg) : [];
      },
      count: async () => {
        const s = String(selectorOrText);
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
    if (control) control(loc, selectorOrText);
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
    repoDir,
    scenarios: {},
    async visit(role, route) {
      currentRole = role;
      currentRoute = route;
      if (!item.roles_used.includes(role)) item.roles_used.push(role);
      const count = (roleCountMap.get(`${role}:${route}`) || 0) + 1;
      roleCountMap.set(`${role}:${route}`, count);
      const res = routeHandler("visit", { role, route, count });
      pendingResponseQueue = []; // A listener never sees a response that arrived before the navigation.
      currentMainText = res?.text ?? (textByRoute[`${role}:${route}`] ?? "");
      for (const r of res?.responses || []) emitResponse(r);
      return "goto";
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
    async ensureVisibleInViewport(loc) { await loc.waitFor({ state: "visible" }); },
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

test("X5 requires the stale review 412 and the workbench notice, before checking the draft", async t => {
  const uploadDir = mkdtempSync(join(tmpdir(), "ux4-x5-"));
  t.after(() => rmSync(uploadDir, { recursive: true, force: true }));
  async function run({ status = 412, notice = "版次已更新，請重新核對後送出。", published = false, missing = "", freeze = "" } = {}) {
    const path = "/api/v1/review-cases/draft";
    const response = (url, body, method = "GET", code = 200) => ({ responses: [{ url, body, method, status: code }] });
    let version = 0, reviews = 0, versionsOpen = false;
    const v2 = { id: "v2", report_id: "report", version_number: 2, version: 2, allowed_actions: [] };
    const { ctx, item } = makeFakeCtx("X5", {
      records: { draft: "draft", model: { publication: "pub-1", delivery: "delivery-1" } },
      routeHandler(event, { route, target }) {
        if (event === "visit") {
          if (route === "/reviews/draft") return { ...response(path, { version: 1 }), text: "draft 已記錄 v1 的退回修訂。 發布範圍待整合驗證，此版可編修及覆核。" };
          if (route === "/report-versions/v2/sign") return response("/api/v1/report-versions/v2", v2);
          if (route === "/publications/synthetic-id") {
            const versionId = published ? "v2" : "signed";
            return { ...response("/api/v1/publications", { items: [{ id: "pub-1", report_version_id: versionId }] }),
              text: `pub-1 報告版本 ${versionId}` };
          }
          if (route === "/deliveries") return { ...response("/api/v1/deliveries", {
            items: [{ id: "delivery-1", publication_id: "pub-1" }],
          }), text: "交付 delivery-1" };
        }
        if (target === "role:button:查看所有報告版本") {
          versionsOpen = true;
          const row = { ...v2 };
          if (freeze === "wrong id") row.id = "another";
          if (freeze === "wrong revision") row.version++;
          if (freeze === "allowed") row.allowed_actions = ["freeze_report_version"];
          return response("/api/v1/reports/report/versions", { items: [
            { id: "v1", report_id: "report", version_number: 1 }, row,
          ] });
        }
        if (target?.endsWith(">>summary")) return {};
        if (target === "reload") return response(path + "/research-workbench", { report: {} });
        if (target.endsWith(":上傳並建立新版本")) {
          const id = "v" + ++version;
          const body = { report: { id: "report", current_version_id: id }, versions: [{ id, version_number: version, version }] };
          if (missing === id + "_current") delete body.report.current_version_id;
          if (missing === id + "_number") delete body.versions[0].version_number;
          if (missing === id + "_revision") delete body.versions[0].version;
          return response(path + "/research-versions", body, "POST", 201);
        }
        if (target.endsWith(":送出覆核")) return response(path + "/research-versions/v1/review", {
          report: { current_version_id: "v1" }, versions: [{ id: "v1", version_number: 1, version: 2 }],
        }, "POST", ++reviews === 1 ? 201 : status);
        assert.fail("unexpected X5 action");
      },
      cellText: (sel, text) => sel.startsWith("section.research-workbench > p[role='status']") ? notice :
        sel.startsWith("text:") && text.includes(sel.slice(5)) ? sel.slice(5) : text,
      control(loc, sel) {
        if (sel.includes("aria-current") && sel.endsWith(">>strong")) {
          loc.innerText = async () => freeze === "wrong row" ? "v1" : "v2";
        }
        if (sel === "role:button:凍結此版本") {
          // The sign screen never renders this action. The two version rows do.
          loc.count = async () => versionsOpen && freeze !== "absent" ? 1 : 0;
          loc.waitFor = async () => assert.ok(versionsOpen && freeze !== "absent", "missing current freeze button");
          loc.innerText = async () => "凍結此版本";
          loc.isDisabled = async () => freeze !== "enabled";
        }
        loc.setInputFiles = async () => {};
        loc.check = async () => {};
        if (sel.includes("[role='alert']")) loc.waitFor = async () => assert.fail("412 reload does not set ReviewForm.error");
      },
    });
    ctx.uploadDir = uploadDir;
    ctx.runState = {};
    ctx.page.reload = () => ctx.page.locator("reload").click();
    ctx.openIsolatedPage = async () => ({ page: ctx.page, context: { async close() {} } });
    ctx.visitOn = async () => {};
    await dispatchItem(ctx);
    return item;
  }
  const item = await run();
  for (const freeze of ["enabled", "absent", "wrong row", "wrong id", "wrong revision", "allowed"]) {
    await assert.rejects(run({ freeze }), /[Xx]5|missing current freeze button/, freeze);
  }
  assert.equal(item.original_ids.report_id, "report");
  assert.ok(item.http_responses.some(r => r.method === "GET" && r.path === "/api/v1/reports/report/versions"));
  assert.equal(item.assertions.find(x => x.check === "x5_stale_review_412_visible").actual, "版次已更新，請重新核對後送出。");
  assert.equal(item.original_ids.v2_version_id, "v2");
  await assert.rejects(run({ status: 201 }), /POST .*review/);
  await assert.rejects(run({ notice: "來源已更新" }), /x5_stale_review_412_visible/);
  await assert.rejects(run({ published: true }), /x5_zero_publication_for_draft/);
  for (const missing of ["v1_current", "v2_current", "v1_number", "v2_number", "v2_revision"]) {
    await assert.rejects(run({ missing }), /X5/, missing);
  }
});

test("forms waits for the matching response before choosing controls and corrects only the missing recognition", async () => {
  async function run({ state = "confirmed", displayed = "handoff-a", receipt = "earning-a", reason = "earned_reversal_amount requires recognition_id" } = {}) {
    const matching = "/api/v1/member/portfolio-matching";
    const selection = { declined: state === "declined", handoff_id: state === "confirmed" ? "handoff-a" : null };
    const values = new Map();
    let checked = 0, resumed = 0, previews = 0;
    const response = (url, body, status = 200, method = "GET") => ({ responses: [{ url, body, method, status }] });
    const { ctx, item } = makeFakeCtx("forms", {
      records: {
        standard: { payment_id: "payment", invoice_line_id: "line" },
        upgrade: { assessment: "case", evaluation: 1 },
        finance: { request_evidence: "evidence", recognition: "earning-a" },
      },
      routeHandler(event, { target }) {
        if (event === "visit") return {};
        if (target.endsWith(":開啟")) return { text: "請輸入訂閱申辦 ID" };
        if (target.includes("選擇模型訊號訂閱")) return response(matching, selection);
        if (target.endsWith(":重新選擇模型")) {
          resumed++;
          return response(matching + "/selection", { declined: false, handoff_id: null }, 200, "POST");
        }
        if (target.endsWith(":建立申辦")) {
          const result = response("/api/v1/subscriptions/applications", {}, 422, "POST");
          if (state !== "confirmed") result.responses.unshift({
            url: matching + "/selection", body: { handoff_id: "handoff-a" }, method: "POST", status: 200,
          });
          return result;
        }
        if (target.endsWith(":查詢")) return response("/api/v1/finance/payments/payment/trace", {
          payment_id: "payment", invoice: { version: 2, lines: [{ invoice_line_id: "line" }] },
          recognitions: [{ recognition_id: "earning-a", invoice_line_id: "line" }],
        });
        if (target.endsWith(":試算")) {
          const path = "/api/v1/finance/refunds/preview";
          assert.equal(values.get("label:原發票明細"), "line");
          assert.equal(values.get("label:已認列沖回"), "100");
          if (++previews === 1) {
            assert.ok(!values.get("label:原收入認列"));
            return response(path, {}, 422, "POST");
          }
          assert.equal(values.get("label:原收入認列"), "earning-a");
          return { ...response(path, {
            original_payment_id: "payment", requested_amount: { amount: "100", currency: "TWD" },
            allocations: [{ recognition_id: receipt, invoice_line_ref: "line", earned_reversal_amount: { amount: "100", currency: "TWD" } }],
            preview_sha256: "a".repeat(64),
          }, 200, "POST"), text: "依原發票試算退款 退款 100 TWD" };
        }
        assert.fail("unexpected forms action");
      },
      cellText(sel, text) {
        if (sel.includes("退款試算結果")) return "退款 100 TWD · 可退餘額 1200 TWD";
        if (sel.includes("preceding-contract-error")) return "原契約 ID 請填寫有效的 UUID（8-4-4-4-12 碼），非升級申辦請留空。";
        if (sel.includes("[role='alert']")) return reason;
        if (sel.startsWith("form.panel") && sel.endsWith(">>section p")) return "模型選擇已確認 · " + displayed;
        return text;
      },
      control(loc, sel) {
        // Simulate a rendered form with no controls until React commits the matching response.
        if (sel.includes("checkbox")) {
          loc.waitFor = async () => assert.notEqual(state, "confirmed", "no checkboxes for a confirmed handoff");
          loc.check = async () => { checked++; };
        }
        loc.getAttribute = async name => name === "value" ? "line" : null;
        loc.fill = loc.selectOption = async value => values.set(sel, value);
        loc.inputValue = async () => values.get(sel) ?? "";
      },
    });
    await dispatchItem(ctx);
    assert.equal(checked, state === "confirmed" ? 0 : 2);
    assert.equal(resumed, state === "declined" ? 1 : 0);
    assert.equal(previews, 2);
    assert.equal(item.original_ids.preview_sha256, "a".repeat(64));
  }
  for (const state of ["confirmed", "available", "declined"]) await run({ state });
  await assert.rejects(run({ displayed: "another" }), /forms_confirmed_handoff/);
  await assert.rejects(run({ reason: "evidence_not_found" }), /forms_missing_recognition/);
  await assert.rejects(run({ receipt: "another" }), /recognition/);
});

/** Hand the collector's own item to the Python verifier (test_r4_js_fields_round_trip). */
function exportItem({ item, isNotRun }) {
  if (process.env.UX4_R4_FIELDS !== "1") return;
  if (!isNotRun()) item.status = "passed";
  if (process.env.UX4_R4_EXPORT_FILE) appendFileSync(process.env.UX4_R4_EXPORT_FILE, JSON.stringify(item) + "\n");
  else console.log("UX4_R4_FIELDS " + JSON.stringify(item));
}

const DELIVERY_HEADER = "main.m09-stack header.m09-panel";

const CONTRACT = uid(70);
const SUSPEND_DENIED = "不具暫停權限的原因由伺服器決定，按鈕不可操作。";

function deliveryPage({ rows, enabledSuspend = 0, supervisorStatus = 403, supervisorButtons = 0, members = [1, 2], scope = uid(2) }) {
  let opened = null, viewer = null;
  const receiptLine = r => `回執 ${r.receipts[0]?.id} · 事件 ${r.receipts[0]?.event_id}`;
  const at = "2026/12/30 上午8:00:00";
  const listed = `通路交付 發布 ${uid(1)} 會員 ID 共 ${rows.length} 筆 · 未知 0 · 失敗 0 · 停止 0 · 已送達 ${rows.length} 更新回執 `
    + `快照時間：${at}・共 ${rows.length} 筆 逐客戶、逐渠道投遞狀態 操作 `
    + rows.map(r => `${r.publication_id} 交付 ${r.id} ${r.customer_id.slice(0, 8)}… legendflow 已送達 ${at} 未提供 ${at} 未提供 ${r.provider_message_ref} — 查看原始回執與對帳`).join(" ")
    + " 安全執行模式 本機環境";
  const right = { contract_id: CONTRACT, service_code: "model_signal_subscription", state: "active", version: 2, allowed_actions: [] };
  return {
    records: {
      support: { evidence: uid(71) },
      dev10: { two_members: {
        decision: uid(2), publication: uid(1), content: "a".repeat(64), version: uid(3), contract: CONTRACT, members: members.map(sentTo),
      } },
    },
    routeHandler(op, info) {
      if (op !== "visit") return {};
      viewer = info.role;
      if (info.role === "analyst") {
        return { text: `簽署確認 ${uid(3)} 決策事件 ${uid(4)}`, responses: [{ url: `/api/v1/report-versions/${uid(3)}`, status: 200,
          body: { id: uid(3), state: "signed", signature_id: uid(6), decision_scope: { decision_case_id: scope, event_id: uid(4) } } }] };
      }
      if (info.role === "service-agent") {
        return { text: uid(1), responses: [{ url: `/api/v1/publications/${uid(1)}`, status: 200,
          body: { id: uid(1), report_version_id: uid(3), signature_id: uid(6), state: "published", recipient_count: rows.length } }] };
      }
      if (info.route === `/contracts/${CONTRACT}`) {
        const url = `/api/v1/contracts/${CONTRACT}`;
        if (info.role === "contract-supervisor") return { text: "契約明細 無權限查看此契約。", responses: [{ url, status: supervisorStatus, body: {} }] };
        return {
          text: `契約與權限明細 契約編號 ${CONTRACT} 狀態 effective 服務權限明細 model_signal_subscription active ${at} ～ ${at} ${uid(72)} 暫停 ${SUSPEND_DENIED}`,
          responses: [
            { url, status: 200, body: { id: CONTRACT, customer_id: uid(12), state: "effective" } },
            { url: `/api/v1/customers/${uid(12)}/entitlements`, status: 200, body: { items: [{ ...right, id: uid(15) }] } },
          ],
        };
      }
      return { text: listed, responses: [{ url: "/api/v1/deliveries", status: 200, body: { items: rows } }] };
    },
    cellText: selector => {
      if (!selector.includes(DELIVERY_HEADER) && !selector.startsWith("text:")) return undefined;
      const r = rows.find(row => row.id === opened);
      const line = `會員 ${r.customer_id} · 交付 ${r.id}`;
      if (selector.startsWith("text:回執")) return receiptLine(r);
      if (selector.startsWith("text:會員")) return line;
      return `重驅與收件對帳 ${r.publication_id} 目前狀態：${r.state}・已嘗試 1 次・上次 provider ref：${r.provider_message_ref} ${line} 權益 ${r.entitlement_id} · 快照版本 2`;
    },
    control(loc, selector) {
      if (selector === ".m09-table-scroll tbody tr") {
        loc.count = async () => rows.length;
        loc.filter = ({ hasText }) => ({ getByRole: () => ({ click: async () => { opened = hasText; } }) });
      }
      if (selector === "role:button:暫停") {
        loc.all = async () => [{ isEnabled: async () => enabledSuspend > 0 }];
        loc.count = async () => viewer === "contract-supervisor" ? supervisorButtons : 1;
      }
    },
  };
}

test("R3 formal caller tests: X1 opens each member's own receipt and X7 records who may neither read nor suspend", async () => {
  const both = makeFakeCtx("X1", deliveryPage({ rows: [recipientRow(1), recipientRow(2)] }));
  await dispatchItem(both.ctx);
  assert.equal(both.isNotRun(), false);
  assert.deepEqual(both.item.ui_interactions.map(s => s.detail), [uid(11), uid(21)]);
  exportItem(both);

  await assert.rejects(() => dispatchItem(makeFakeCtx("X1", deliveryPage({ rows: [recipientRow(1)] })).ctx),
    /X1 verification failed: expected the deliveries of 2 members, got 1/);
  await assert.rejects(() => dispatchItem(makeFakeCtx("X1", deliveryPage({
    rows: [recipientRow(1), recipientRow(2, { receipts: [] })],
  })).ctx), /X1 verification failed: delivery .* without its own receipt/);

  await assert.rejects(() => dispatchItem(makeFakeCtx("X1", deliveryPage({ rows: [recipientRow(1), recipientRow(2)], scope: uid(9) })).ctx),
    /X1 report version belongs to another decision/);

  const rows = [recipientRow(1), recipientRow(2)];
  const x7 = makeFakeCtx("X7", deliveryPage({ rows }));
  await dispatchItem(x7.ctx);
  assert.equal(x7.isNotRun(), true);
  assert.deepEqual([x7.item.original_ids.member_b_delivery, x7.item.original_ids.suspended_entitlement_id], [uid(21), null]);
  exportItem(x7);
  // Any of these would mean the product now lets someone suspend from the page, so the reason no longer holds.
  await assert.rejects(() => dispatchItem(makeFakeCtx("X7", deliveryPage({ rows, enabledSuspend: 1 })).ctx), /x7_operator_enabled_suspend_buttons/);
  await assert.rejects(() => dispatchItem(makeFakeCtx("X7", deliveryPage({ rows, supervisorStatus: 200 })).ctx), /GET \/api\/v1\/contracts/);
  await assert.rejects(() => dispatchItem(makeFakeCtx("X7", deliveryPage({ rows, supervisorButtons: 1 })).ctx), /x7_supervisor_suspend_buttons/);
  await assert.rejects(() => dispatchItem(makeFakeCtx("X7", deliveryPage({ rows: [recipientRow(1)] })).ctx), /x7_second_delivery_visible/);
});

test("R3 formal caller tests: X8 keeps the pending and the replayed refund apart and never claims a replay on screen", async () => {
  const pending = uid(82);
  const lookup = "d".repeat(64);
  const make = (replay, { journalOnPage = uid(83), replayControl = 0 } = {}) => makeFakeCtx("X8", {
    records: { finance: { pending }, dev10: { x8_replay: replay } },
    routeHandler(op, info) {
      const recovery = `/api/v1/operations/recovery/${pending}`;
      if (op === "click" && info.target.startsWith("#recovery-refund-")) return { responses: [{ url: recovery, status: 200, body: { version: 3 } }] };
      if (op === "click" && info.target.endsWith("查詢原始結果")) {
        return { responses: [
          { method: "POST", url: `${recovery}/actions`, status: 200, if_match: '"3"', request_body: { action: "query_original" }, body: {} },
          { url: recovery, status: 200, body: { version: 4 } },
        ] };
      }
      const confirmed = {
        url: `/api/v1/finance/refunds/${uid(81)}/impact`, status: 200,
        body: { refund: { id: uid(81), state: "accounting_adjusted", version: 7 }, journal: { id: uid(83), source_id: uid(81) }, provider_receipt_asset_id: uid(84) },
      };
      if (op === "click") return { responses: [confirmed] };
      if (info.route === `/finance/refunds/${pending}`) {
        return { text: `退款 ${pending} 重查進度 目前進度 外部結果未知，待查原單 申請／核准金額`, responses: [{ url: `/api/v1/finance/refunds/${pending}/impact`, status: 200, body: {} }] };
      }
      if (info.route === `/finance/refunds/${uid(81)}`) {
        const text = `退款 ${uid(81)} 重查進度 目前進度 外部成功，已調帳 外退回執 ${uid(84)} 退款分配快照 退款調帳 2026-12-30 · ${journalOnPage} 科目 借方`;
        return { text, responses: [confirmed] };
      }
      return {};
    },
    cellText: selector => selector.includes(".recovery-facts") ? lookup : undefined,
    control(loc, selector) {
      if (selector.includes("#recovery-refund-")) loc.count = async () => 1;
      if (selector.startsWith("role:button:/重放回調")) loc.count = async () => replayControl;
    },
  });
  const ok = make(callbackReplay());
  await dispatchItem(ok.ctx);
  assert.equal(ok.isNotRun(), true);
  assert.equal(ok.item.original_ids.pending_refund_id, pending);
  assert.equal(ok.item.original_ids.confirmed_refund_id, uid(81));
  assert.deepEqual(ok.item.ui_interactions.map(s => s.detail), [pending, pending, uid(81)]);
  exportItem(ok);
  for (const [changes, options, pattern] of [
    [{ submit_count_after: 2 }, {}, /callback replay failed: submissions/],
    [{ journal_ids_after: [uid(83), uid(88)] }, {}, /callback replay failed: postings/],
    [{ after_refund_version: 4 }, {}, /callback replay failed: refund version/],
    [{ available: false }, {}, /fixture unavailable/],
    [{ refund_id: pending }, {}, /must not be the pending refund/],
    [{}, { journalOnPage: uid(88) }, /x8_confirmed_single_journal/],
    [{}, { replayControl: 1 }, /x8_no_replay_control/],
  ]) {
    await assert.rejects(() => dispatchItem(make(callbackReplay(changes), options).ctx), pattern, JSON.stringify([changes, options]));
  }
});

test("R3 formal caller tests: X9 captures sales & cross-tenant responses concurrently with no 403 fallback", async () => {
  const caseId = uid(51);
  const records = { aml: { refer_last: uid(52) } };
  const makeHandler = ({
    salesStatus = 403,
    omitSalesResp = false,
    crossStatus = 404,
    omitCrossResp = false,
    crossText = "找不到案件",
    crossBody = { error: "not_found" },
    salesText = "無權限檢視此資料",
    queueText = "申請檢核狀態",
  } = {}) => (op, info) => {
    if (op === "visit" && info.role === "aml-officer") {
      return { text: caseId, responses: [] };
    }
    if (op === "click" && String(info.target).includes("搜尋受限案件")) {
      return { text: caseId, responses: [{ url: "/api/v1/aml/cases", status: 200, body: { items: [{ id: caseId }] } }] };
    }
    if (op === "click" && String(info.target).includes(".m04-case-row")) {
      return { text: `案件 ${caseId} 目前階段：已解除（版本 1）`, responses: [{ url: `/api/v1/aml/cases/${caseId}`, status: 200, body: { id: caseId, version: 1 } }] };
    }
    if (op === "visit" && info.role === "aml-supervisor") {
      return { text: `案件 ${caseId} 目前階段：已解除（版本 1）`, responses: [{ url: `/api/v1/aml/cases/${caseId}`, status: 200, body: { id: caseId, version: 1 } }] };
    }
    if (op === "visit" && info.role === "sales" && info.route === `/aml/cases/${caseId}`) {
      return { text: salesText, responses: omitSalesResp ? [] : [{ url: `/api/v1/aml/cases/${caseId}`, status: salesStatus, body: {} }] };
    }
    if (op === "visit" && info.role === "sales" && info.route === "/aml/cases") {
      return { text: queueText, responses: [{ url: "/api/v1/aml/check-statuses", status: 200, body: { items: [] } }] };
    }
    if (op === "visit" && info.role === "tenant-2-aml-officer" && info.route === `/aml/cases/${caseId}`) {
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
  exportItem(ok);

  // Negatives (including missing sales response — no ?? 403 fallback!)
  for (const [label, opts, pattern] of [
    ["omit_sales_resp", { omitSalesResp: true }, /x9_sales_case_http_denied/],
    ["sales_200", { salesStatus: 200 }, /x9_sales_case_http_denied/],
    ["omit_cross_resp", { omitCrossResp: true }, /must return 404/],
    ["cross_200", { crossStatus: 200 }, /must return 404/],
    ["cross_dom_leaks_case_id", { crossText: `找不到 ${caseId}` }, /cross-tenant page leaked/],
    ["cross_dom_leaks_payment_id", { crossText: `找不到 ${uid(52)}` }, /cross-tenant page leaked/],
    ["sales_denied_page_leaks_ids", { salesText: `無權限檢視此資料 ${caseId} ${uid(52)}` }, /sales denied page leaked/],
    ["sales_queue_leaks_payment_id", { queueText: `申請檢核狀態 ${uid(52)}` }, /sales queue leaked/],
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

test("R3 formal caller tests: business DOM visibility checks fail when API succeeds but DOM omits values", async t => {
  // Only synthetic field assertions are exported for the Python replay.
  async function valid(probe) {
    await dispatchItem(probe.ctx);
    assert.equal(probe.isNotRun(), false);
    exportItem(probe);
  }
  const invalid = (title, probe, check) => t.test(title, () => assert.rejects(() => dispatchItem(probe.ctx), check));
  const correct = "36000 TWD ／ 720 TWD ／ 35280 TWD";
  const makeUc15 = value => makeFakeCtx("UC-15.normal", {
    records: { standard: { payment_id: "pay-1" }, finance: { settlement_import_id: "batch" } },
    cellText: selector => selector.endsWith("::dd[1]") ? value : undefined,
    control(loc, selector) {
      if (selector.includes("清算")) loc.count = async () => 1;
    },
    routeHandler: op => op === "click" ? {
      text: "原付款 36000 TWD 清算總額／費用／淨額 " + value + " 清算附件",
      responses: [{ url: "/api/v1/finance/payments/pay-1/trace", status: 200, body: { payment_id: "pay-1", invoice: { version: 1 } } }],
    } : { text: "對帳", responses: [] },
  });
  await valid(makeUc15(correct));
  for (const [title, value] of [
    ["UC-15 tenfold", "360000 TWD ／ 7200 TWD ／ 352800 TWD"],
    ["UC-15 swapped", "35280 TWD ／ 36000 TWD ／ 720 TWD"],
    ["UC-15 currency", correct.replace("720 TWD", "720 USD")],
    ["UC-15 no fields", "36000 720 35280"],
    ["UC-15 extra value", correct + " ／ 25 TWD"],
  ]) await invalid(title, makeUc15(value), /uc15_(gross|fee|net)/);

  const sha = "a".repeat(64);

  // X10: healthy API with v1=5, v2=6, DOM omitting v2 denominator must fail
  const x10Records = { sales: { S01: [1, 2, 3, 4].map(uid) } };
  const cohort = (rule_number, ids, { offer = "o", month = "2026-11", mature = true } = {}) => {
    const counts = n => ({ assigned: n, sample: mature ? n : 0, denominator: mature ? n : 0, immature: mature ? 0 : n, minimum_sample: 3, success_rate: mature ? 0.5 : null });
    return {
      offer, month, segment: "s", campaign: "c", rule_number, maturity_days: 7, ...counts(ids.length), opportunity_ids: ids.map(uid),
      salespeople: [1, 2].map(n => ({ owner_id: uid(900 + n), ...counts(3) })),
    };
  };
  const cell = c => `${c.sample}／${c.denominator}${c.sample < c.minimum_sample ? `・樣本不足（至少 ${c.minimum_sample}）` : ""}`;
  const performancePage = (cohorts, comparison = "目前缺少相同方案、月份、客群、活動與觀察期的成熟比較樣本。") => "業務績效與篩選品質 S01 新客留資 "
    + cohorts.map(c => `${c.offer}・v${c.rule_number}・${c.month} s／c・7 天觀察期 業務 指派數 來源整體 ${c.assigned}（${c.immature} 未成熟） ${cell(c)} 1・50% 下鑽 ${c.opportunity_ids.length} 筆機會`).join(" ")
    + ` 篩選品質 版本 方案／期間／客群 規則版本比較 ${comparison} 漏斗看板`;
  const history = cohort(1, [31, 32, 33]);
  const recent = mature => cohort(1, [1, 2, 3, 4], { month: "2026-12", mature });
  const clock = {
    effective_from: "2027-01-03T02:00:00.000000Z", v1_batch: "2027-01-02T02:00:00.000000Z",
    v2_batch: "2027-01-04T02:00:00.000000Z", matured: "2027-01-21T02:00:00.000000Z",
  };
  const january = { month: "2027-01" };
  const five = cohort(1, [11, 12, 13, 14, 15], january), six = cohort(2, [21, 22, 23, 24, 25, 26], january);
  const supCohorts = {
    source: "S01", as_of: clock.matured, cohorts: [history, recent(true), five, six],
    comparisons: [{ offer: "o", month: "2027-01", segment: "s", campaign: "c", baseline_number: 1, current_number: 2, review_required: false }],
  };
  const drafted = { number: 2, effective_from: clock.effective_from, settings: { maturity_days: 7, minimum_sample: 3, minimum_signals: 1, renewal_window_days: null } };
  const rulesPath = "/api/v1/crm/sources/S01/rules";
  // `shown` is what the panels display. It differs from the API only in the counterexamples.
  const makeX10 = ({ api = supCohorts, shown = api.cohorts, asOf = clock, activeRule = { v1_batch: 1, v2_batch: 2 }, batches = { 1: five, 2: six }, approvedText = "已核准" } = {}) => {
    const repoDir = mkdtempSync(join(tmpdir(), "ux4-x10-"));
    // The fake server reads the same marker files as install_rule_clock.
    const stage = () => ["matured", "v2_batch", "v1_batch"].find(name => existsSync(join(repoDir, `.x10-clock-${name}`)));
    let approved = false, receipt = "";
    const built = makeFakeCtx("X10", {
      records: { sales: { S01: [1, 2, 3, 4].map(uid) }, dev10: { rule_clock: clock } },
      repoDir,
      cellText: (selector, text) => {
        if (selector.startsWith("text:/^已處理")) return receipt;
        if (selector.includes("m10-table-scroll tbody tr")) {
          if (selector.endsWith("td:nth(0)")) return "v2";
          if (selector.endsWith("td:nth(2)")) return stage() ? "生效中" : approvedText;
        }
        const panel = /m10-panel:nth\((\d+)\)/.exec(selector);
        if (!panel) return;
        const c = shown[Number(panel[1])];
        if (selector.endsWith(">>h3")) return c ? `${c.offer}・v${c.rule_number}・${c.month}` : text;
        if (selector.endsWith(">>td:nth(1)")) return c ? cell(c) : text;
      },
      control(loc, selector) {
        if (selector === "label:篩選已處理結果的規則版本") loc.count = async () => 1;
      },
      routeHandler: (op, info) => {
        const target = String(info.target ?? "");
        const now = stage();
        const source = { source: "S01", as_of: now ? asOf[now] : "2026-12-31T00:00:00.000000Z", active_rule: activeRule[now] ?? 1, rules: [{ number: 1, revision: 1 }] };
        const rule = (action, ifMatch, status, revision, extra = {}) => ({
          text: "S01 v2",
          responses: [
            { method: "POST", url: rulesPath, status: 200, if_match: `"${ifMatch}"`, request_body: { action, number: 2, ...extra }, body: { ...drafted, status, revision } },
            { url: "/api/v1/crm/sources/S01", status: 200, body: source },
          ],
        });
        if (op === "click" && target.includes("儲存草稿")) {
          return rule("draft", 1, "draft", 1, { effective_from: "2027-01-03T02:00:00.000Z", settings: { maturity_days: 7, minimum_sample: 3, minimum_signals: 1 } });
        }
        if (op === "click" && target.includes("模擬")) return rule("simulate", 1, "simulated", 2);
        if (op === "click" && target.includes("核准生效排程")) { approved = true; return rule("approve", 2, "approved", 3); }
        if (op === "click" && target.includes("產生名單並公平分派")) {
          assert.ok(approved && now, "a batch needs the approved rule and the moved clock");
          const number = now === "v1_batch" ? 1 : 2;
          const made = batches[number].opportunity_ids;
          receipt = `已處理 ${made.length} 筆，分派 ${made.length} 筆。`;
          return { responses: [{
            method: "POST", url: "/api/v1/crm/sources/S01/generations", status: 201, if_match: `"${number === 1 ? 1 : 3}"`, request_body: { number },
            body: { decisions: made.map(opportunity_id => ({
              rule_number: number, reason: "assigned", customer_id: uid(5), opportunity_id, owner_id: uid(901), assigned_at: clock[now],
              mature_at: `2027-01-${number === 1 ? "09" : "11"}T02:00:00.000000Z`,
            })) },
          }] };
        }
        if (op === "visit" && info.route === "/crm/funnel") {
          const url = "/api/v1/crm/sources/S01/cohorts";
          if (info.role === "marketing") {
            return { text: "marketing", responses: [{ url, status: 200,
              body: { ...api, cohorts: api.cohorts.map(c => ({ ...c, salespeople: [], opportunity_ids: [] })), comparisons: [] } }] };
          }
          if (now !== "matured") {
            return { text: "S01", responses: [{ url, status: 200, body: { source: "S01", as_of: source.as_of, cohorts: [history, recent(false)], comparisons: [] } }] };
          }
          const comparison = api.comparisons.length ? "o／2027-01／s／c v1 → v2 未觀察到全體可比業務同步下降" : undefined;
          return { text: performancePage(shown, comparison), responses: [{ url, status: 200, body: { ...api, as_of: asOf.matured } }] };
        }
        return { text: "S01", responses: [{ url: "/api/v1/crm/sources/S01", status: 200, body: source }] };
      },
    });
    return { ...built, repoDir, markers: () => readdirSync(repoDir) };
  };
  const x10 = makeX10();
  await valid(x10);
  assert.deepEqual(x10.markers(), [], "the synthetic clock must be given back");
  const sized = (c, n) => ({ ...c, sample: n, denominator: n });
  const [older, december] = supCohorts.cohorts;
  const page = (...rows) => ({ shown: [older, december, ...rows] });
  await invalid("X10 swapped", makeX10(page(sized(five, 6), sized(six, 5))), /x10_v1_mature_denominator_visible/);
  await invalid("X10 tenfold", makeX10(page(sized(five, 50), sized(six, 60))), /x10_v1_mature_denominator_visible/);
  await invalid("X10 wrong version", makeX10(page({ ...five, rule_number: 2 }, { ...six, rule_number: 1 })), /x10_v1_mature_denominator_visible/);
  const { effective_from: _, ...stages } = clock;
  for (const [title, options, pattern] of [
    ["v2 not shown", page(five), /x10_v2_mature_denominator_visible/],
    ["older denominator changed", { shown: [sized(older, 2), december, five, six] }, /x10_history_mature_denominator_visible/],
    ["older denominator changed in the response too", { api: { ...supCohorts, cohorts: [sized(older, 2), december, five, six] } }, /x10_history_mature_denominator_visible/],
    ["older cohort missing", { api: { ...supCohorts, cohorts: [december, five, six] } }, /history cohort missing/],
    ["no comparison", { api: { ...supCohorts, comparisons: [] } }, /comparisons missing pair/],
    ["v2 has no sample", { api: { ...supCohorts, cohorts: [older, december, five] } }, /lacks positive mature denominators/],
    ["cohort of another batch", { batches: { 1: five, 2: older } }, /x10_v2_batch_is_the_cohort/],
    ["clock did not move", { asOf: { ...stages, v1_batch: "2026-12-31T00:00:00.000000Z" } }, /x10_v1_batch_clock/],
    ["another clock at the end", { asOf: { ...stages, matured: "2027-01-22T02:00:00.000000Z" } }, /x10_matured_clock/],
    ["v2 already in force before the batches", { approvedText: "生效中" }, /x10_v2_approved_visible/],
  ]) {
    const attempt = makeX10(options);
    await assert.rejects(() => dispatchItem(attempt.ctx), pattern, title);
    assert.deepEqual(attempt.markers(), [], `${title}: the clock must be given back after a failure`);
  }

  // flow-sales: healthy API with upgrade=7, renewal=9, DOM omitting renewal=9 must fail
  const [customer, standardApp, standardContract, upgradeApp, upgradeContract] = [31, 32, 33, 34, 35].map(uid);
  const fsRecords = {
    standard: { opportunity_id: uid(30), customer_id: customer, application_id: standardApp, contract_id: standardContract, conversion_id: uid(36) },
    sales: { S01: [1, 2, 3, 4].map(uid) }, upgrade: { application_id: upgradeApp, contract_id: upgradeContract },
  };
  const salesCohorts = [cohort(1, [41, 42, 43, 44], { offer: "model" }), recent(false)];
  const contracts = {
    [standardContract]: { id: standardContract, application_id: standardApp, customer_id: customer, preceding_contract_id: null },
    [upgradeContract]: { id: upgradeContract, application_id: upgradeApp, customer_id: customer, preceding_contract_id: standardContract },
  };
  const makeFs = (supText, finText, { contract = {}, economics = {} } = {}) => {
    const economicsRead = { url: "/api/v1/analytics/service-economics", status: 200, body: {
      mode: "module_data", currency: "TWD", state: "complete", consolidated: { recognized: "1000" }, total_cost: "200", contribution: "800", ...economics,
    } };
    return makeFakeCtx("flow-sales", {
    records: fsRecords,
    cellText: (selector, text) => {
      if (selector.includes("契約編號")) return text;
      if (selector.startsWith(".analytics > ") && selector.endsWith(">>td")) {
        const label = selector.includes("text:同源升級") ? "升級" : "續約";
        return text.match(new RegExp("\\S+% 分母：" + label + " \\S+ · 觀測 11 · 待結果 2"))?.[0] ?? "不可計算";
      }
      if (selector.endsWith(">>h3")) return "model・v1・2026-11";
      if (selector.endsWith(">>small")) {
        const label = selector.includes("text:同源升級") ? "升級" : "續約";
        return text.match(new RegExp("分母：" + label + " [^ ]+ · 觀測 11 · 待結果 2"))?.[0] ?? "—";
      }
      if (selector.endsWith(">>td:nth(1)")) return text.includes("來源整體 4（0 未成熟） 4／4") ? "4／4" : "—";
      const [amount] = [["已認列收入", "1,000"], ["總服務成本", "200"], ["服務貢獻", "800"]]
        .filter(([title]) => selector.includes(title)).map(([title, value]) => (text.includes(`${title} ${value}`) ? value : "—"));
      if (selector.includes(".analytics-economics")) return amount;
    },
    control(loc, selector) {
      if (selector === "role:button:/^S02\\b/") loc.count = async () => 1;
    },
    routeHandler: (op, info) => {
      if (op === "visit" && info.role === "sales-supervisor" && info.route === "/crm/worklists") {
        return { text: "S01", responses: [{ url: "/api/v1/crm/sources/S01", status: 200, body: { source: "S01", active_rule: 1 } }] };
      }
      if (op === "click" && info.route === "/crm/worklists") {
        const m = /S0[1-7]/.exec(String(info.target));
        const src = m ? m[0] : "S01";
        return { text: src, responses: [{ url: `/api/v1/crm/sources/${src}`, status: 200, body: { active_rule: 1 } }] };
      }
      if (op === "visit" && info.role === "sales") {
        return { text: `業務機會 客戶（遮罩）：${customer.slice(0, 8)}…・已轉換・到期`,
          responses: [{ url: "/api/v1/crm/opportunities/" + uid(30), status: 200, body: { id: uid(30), customer_id: customer, state: "converted" } }] };
      }
      if (op === "visit" && info.role === "contract-operator") {
        const id = info.route.split("/").at(-1);
        return { text: id, responses: [{ url: `/api/v1/contracts/${id}`, status: 200, body: { ...contracts[id], ...contract[id] } }] };
      }
      if (op === "visit" && info.role === "sales-supervisor" && info.route === "/crm/funnel") {
        return { text: supText, responses: [
          { url: "/api/v1/crm/funnel-metrics", status: 200, body: {} },
          { url: "/api/v1/crm/sources/S01/cohorts", status: 200, body: { source: "S01", screening: [],
            cohorts: salesCohorts, comparisons: [] } },
          { url: "/api/v1/analytics/metrics", status: 200, body: { mode: "module_data", metrics: [
            { id: "same_source_upgrade_rate", title: "同源升級", denominator_label: "升級", unit: "ratio", can_drill: true, groups: [], gaps: [], observations: 11, pending: 2, state: "complete", numerator: "1", denominator: "7", value: String(1 / 7) },
            { id: "renewal_rate", title: "續約率", denominator_label: "續約", unit: "ratio", can_drill: true, groups: [], gaps: [], observations: 11, pending: 2, state: "complete", numerator: "2", denominator: "9", value: String(2 / 9) },
          ] } },
        ] };
      }
      if (op === "visit" && info.role === "finance-operator") {
        return { text: finText, responses: [
          { url: "/api/v1/crm/funnel-metrics", status: 403, body: {} },
          { url: "/api/v1/analytics/metrics", status: 200, body: { mode: "module_data", metrics: [
            { id: "renewal_rate", state: "restricted", denominator: null },
          ] } },
          economicsRead,
        ] };
      }
      const source = /S0[12]/.exec(String(info.target))?.[0];
      if (op === "click" && source) {
        return { text: supText, responses: [{ url: `/api/v1/crm/sources/${source}/cohorts`, status: 200, body: { source, screening: [],
          cohorts: salesCohorts, comparisons: [] } }] };
      }
      if (op === "click" && String(info.target).includes("套用")) {
        return {
          text: finText,
          responses: [
            { url: "/api/v1/analytics/metrics", status: 200, body: { mode: "module_data", metrics: [] } },
            economicsRead,
          ],
        };
      }
      return { text: "", responses: [] };
    },
  });
  };
  const kpi = (title, percent, label, size) => `${title} ${percent}% 分母：${label} ${size} · 觀測 11 · 待結果 2 完整`;
  const kpis = (upgradeSize, renewalSize) => `指標 ${kpi("同源升級", "14.29", "升級", upgradeSize)} ${kpi("續約率", "22.22", "續約", renewalSize)}`;
  const salesPage = performancePage(salesCohorts);
  const salesText = `${kpis(7, 9)} ${salesPage}`;
  const financeText = "三條服務鏈的收入與成本 已認列收入 1,000 總服務成本 200 服務貢獻 800 財務紀錄";
  await valid(makeFs(salesText, financeText));
  // The converted opportunity stays with the standard application. The upgrade is listed apart.
  const sold = makeFs(salesText, financeText);
  await dispatchItem(sold.ctx);
  const soldIds = sold.item.original_ids;
  assert.deepEqual([soldIds.application_id, soldIds.contract_id, soldIds.upgrade_application_id, soldIds.upgrade_contract_id],
    [standardApp, standardContract, upgradeApp, upgradeContract]);
  // Recognized revenue is kept while costs and the contribution are missing.
  const partial = makeFs(salesText, "三條服務鏈的收入與成本 已認列收入 1,000", { economics: { state: "unavailable", total_cost: null, contribution: null } });
  await dispatchItem(partial.ctx);
  assert.equal(partial.isNotRun(), true);
  const partialIds = partial.item.original_ids;
  assert.deepEqual([partialIds.recognized_revenue, partialIds.total_cost, partialIds.service_contribution], [1000, null, null]);
  await invalid("sales contract of the upgrade application", makeFs(salesText, financeText, { contract: { [standardContract]: { application_id: upgradeApp } } }), /sales_standard_application_match/);
  await invalid("sales contract of another customer", makeFs(salesText, financeText, { contract: { [upgradeContract]: { customer_id: uid(39) } } }), /sales_upgrade_customer_match/);
  await invalid("sales upgrade of another contract", makeFs(salesText, financeText, { contract: { [upgradeContract]: { preceding_contract_id: uid(39) } } }), /sales_upgrade_follows_standard/);
  await invalid("sales revenue not on screen", makeFs(salesText, financeText.replace("已認列收入 1,000", "")), /sales_recognized_revenue_visible/);
  await invalid("sales swapped", makeFs(`${kpis(9, 7)} ${salesPage}`, financeText), /sales_upgrade_denominator_visible/);
  await invalid("sales tenfold", makeFs(`${kpis(70, 90)} ${salesPage}`, financeText), /sales_upgrade_denominator_visible/);
  await invalid("sales renewal tenfold", makeFs(`${kpis(7, 90)} ${salesPage}`, financeText), /sales_renewal_denominator_visible/);
  await assert.rejects(() => dispatchItem(makeFs(`指標 ${kpi("同源升級", "14.29", "升級", 7)} ${salesPage}`, financeText + " 分母：續約 9").ctx), /sales_renewal_metric_cell/);
  await assert.rejects(() => dispatchItem(makeFs(salesText, financeText.replace(" 服務貢獻 800", "")).ctx), /sales_contribution_visible/);

  // flow-control: two approved reversals of one refund. Dropping or altering either on screen must fail.
  const [planUuid, payment, refund, journal, amlCase, recognition] = [99, 60, 81, 83, 51, 61].map(uid);
  const reversal = (n, amount) => ({ run: uid(70), entry: uid(70 + n), person: uid(72 + n), adjustment: uid(74 + n), amount });
  const reversals = [reversal(1, "-15"), reversal(2, "-35")];
  const ledgerRow = r => `${r.run} ${r.entry} ${r.person} ${r.amount} TWD ${r.adjustment} · approved · ${r.amount} TWD`;
  const refundPage = `退款 ${refund} 重查進度 目前進度 外部成功，已調帳 原付款 ${payment} 外部退款編號 原認列 ${recognition}`
    + ` 原付款／狀態 ${payment} · paid · 36000 TWD 退款調帳 2026-12-30 · ${journal} 科目 借方 貸方 ${reversals.map(ledgerRow).join(" ")}`;
  const makeFc = (shown = reversals, { rowCount = shown.length } = {}) => makeFakeCtx("flow-control", {
    records: {
      standard: { payment_id: payment }, finance: { refund_id: refund, journal }, aml: { refer_last: payment }, material: "mat-1", audit: planUuid,
    },
    cellText: selector => {
      if (!selector.includes("退款與原獎金明細")) return undefined;
      const r = shown.find(row => selector.includes(row.entry));
      if (selector.endsWith(">>td")) return r ? `${r.run}\n${r.entry}` : "—";
      if (selector.endsWith(">>td:nth(1)")) return r?.person ?? "—";
      if (selector.endsWith(">>td:nth(3)")) return r?.amount ? `${r.adjustment} · approved · ${r.amount} TWD` : "—";
      return undefined;
    },
    control(loc, selector) {
      if (selector !== "section[aria-label='退款與原獎金明細'] tbody tr") return;
      const filter = loc.filter;
      // Real rows are told apart by their entry link.
      loc.filter = opts => filter({ hasText: opts.has.selector });
      loc.count = async () => rowCount;
    },
    routeHandler: (op, info) => {
      const audit = { url: `/api/v1/audit/plans/${planUuid}`, status: 200, body: { id: planUuid, version: 1, evidence_pack: { sha256: sha } } };
      const cases = { url: "/api/v1/aml/cases", status: 200, body: { items: [{ id: amlCase, payment_id: payment }] } };
      if (info.route === "/finance/reconciliation") {
        return { text: payment, responses: op === "click" ? [{ url: `/api/v1/finance/payments/${payment}/trace`, status: 200, body: {} }] : [] };
      }
      if (info.route === "/crm/funnel") {
        return { text: "三條服務鏈的收入與成本", responses: [
          { url: "/api/v1/crm/funnel-metrics", status: 403, body: {} },
          { url: "/api/v1/analytics/metrics", status: 200, body: {} },
          { url: "/api/v1/analytics/service-economics", status: 200, body: {} },
        ] };
      }
      if (info.route === `/finance/refunds/${refund}`) {
        return { text: refundPage, responses: [{ url: `/api/v1/finance/refunds/${refund}/impact`, status: 200, body: {
          allocation_snapshot_id: "snapshot", journal: { id: journal, source_id: refund }, provider_receipt_asset_id: "receipt",
          refund: { version: 1, id: refund, state: "accounting_adjusted", original_payment_id: payment, confirmed_at: "2026-12-10T00:00:00Z",
            allocations: [{ recognition_id: recognition, earned_reversal_amount: { amount: "500", currency: "TWD" } }] },
        } }] };
      }
      if (info.route === "/commissions") {
        const items = reversals.map(r => ({
          original_entry_id: r.entry, original_run_id: r.run, recognition_id: recognition, original_recipient_id: r.person,
          proposed_adjustment: { amount: r.amount, currency: "TWD" },
          adjustment: { id: r.adjustment, state: "approved", original_entry_id: r.entry, refund_id: refund,
            original_recipient_id: r.person, amount: { amount: r.amount, currency: "TWD" } },
        }));
        return { text: `原獎金批次與退款調整 ${shown.map(ledgerRow).join(" ")}`, responses: op === "click" ? [{
          url: `/api/v1/commissions/refunds/${refund}/trace`, status: 200, body: { refund_id: refund, allocation_snapshot_id: "snapshot", items },
        }] : [] };
      }
      if (info.role === "aml-officer") return { text: `案件 ${amlCase}`, responses: op === "click" ? [cases] : [] };
      if (info.role === "sales") return { text: "申請檢核狀態", responses: [{ url: "/api/v1/aml/check-statuses", status: 200, body: { items: [] } }] };
      if (info.role === "compliance-reviewer") return { text: "v2", responses: [{ url: "/api/v1/compliance/materials", status: 200, body: { items: [{ id: "mat-1", version: 2 }] } }] };
      if (["internal-auditor", "audit-reviewer"].includes(info.role)) return { text: `年度／專案稽核 ${sha}`, responses: op === "click" ? [audit] : [] };
      if (info.role === "compliance-supervisor") return { text: "人員資格與權限", responses: [{ url: "/api/v1/people/staff", status: 200, body: { items: [] } }] };
      if (info.role === "finance-checker") return { text: "結果", responses: [{ url: "/api/v1/operations/recovery", status: 200, body: {} }] };
      return { text: "", responses: [] };
    },
  });
  await valid(makeFc());
  const [first, second] = reversals;
  await invalid("control amount tenfold", makeFc([{ ...first, amount: "-150" }, second]), /reversal_amount_visible/);
  await invalid("control another run", makeFc([{ ...first, run: uid(79) }, second]), /commission_(run|reversal)_visible/);
  await invalid("control another recipient", makeFc([{ ...first, person: uid(79) }, second]), /commission_recipient_visible/);
  await invalid("control second reversal absent", makeFc([first], { rowCount: 2 }), /reversal_visible_2/);
  await invalid("control second reversal altered", makeFc([first, { ...second, amount: "-3" }]), /reversal_amount_visible_2/);
  await invalid("control extra row", makeFc(reversals, { rowCount: 3 }), /commission_row_count/);
});

test("UC-15 return waits for the same source, authorized form, write and fresh evidence", async () => {
  const root = "/api/v1/finance/reconciliation-items";
  const row = {
    id: "item", version: 1, difference_type: "unmatched_settlement",
    actual_amount: { amount: "1200.00", currency: "TWD" }, allowed_actions: ["resolve_reconciliation_item"],
  };
  const source = { item: row, statement_line: { import_id: "batch" } };
  const updated = { ...row, version: 2, state: "investigating" };
  const reread = { ...source, item: updated, resolution_evidence_asset_id: "asset" };
  const order = [];
  let formReady = false;
  const waiters = [];
  function reply(path, body, method = "GET") {
    const response = {
      url: () => "https://example.invalid" + root + path, status: () => 200, json: async () => body,
      request: () => ({ method: () => method, headers: () => ({ authorization: true }) }),
    };
    const index = waiters.findIndex(w => w.match(response));
    assert.notEqual(index, -1);
    waiters.splice(index, 1)[0].resolve(response);
    order.push(method + " " + path);
  }
  const visible = text => ({ waitFor: async () => {}, innerText: async () => text });
  const panel = {
    ...visible("狀態 investigating · 覆核人 尚未覆核"),
    getByText: text => visible(text.startsWith("狀態") ? "狀態 investigating · 覆核人 尚未覆核" : "覆核證據 asset"),
    locator: selector => selector === "h3" ? visible("差異 item") : {
      selectOption: async value => assert.equal(value, "reject"),
      fill: async value => assert.ok(value),
    },
    getByRole: () => ({
      waitFor: async () => { await Promise.resolve(); formReady = true; },
      click: async () => {
        assert.ok(formReady);
        reply("/item/resolution", updated, "POST");
        reply("/item/source", reread);
      },
    }),
  };
  const rows = {
    first: () => visible(""),
    nth: index => {
      assert.equal(index, 1);
      return { getByRole: () => ({ click: async () => reply("/item/source", source) }) };
    },
  };
  const ctx = {
    records: { finance: { settlement_import_id: "batch", review_evidence: "asset" } },
    page: {
      waitForResponse: match => new Promise(resolve => waiters.push({ match, resolve })),
      locator: selector => selector.startsWith("table") ? rows : panel,
    },
    visit: async role => { assert.equal(role, "finance-checker"); reply("", { items: [{ id: "other" }, row] }); },
    before: async () => {}, after: async () => {}, interact() {}, item: {},
    check: (name, ok) => assert.ok(ok, name),
    setNotRun: () => assert.fail("form was available"),
  };
  await returnReconciliation(ctx);
  assert.deepEqual(order, ["GET ", "GET /item/source", "POST /item/resolution", "GET /item/source"]);
  assert.equal(ctx.item.original_ids.reconciliation_version, 2);
  reread.resolution_evidence_asset_id = "other";
  await assert.rejects(returnReconciliation(ctx), /uc15_reread_evidence/);
  row.allowed_actions = [];
  let skipped = false;
  ctx.setNotRun = () => { skipped = true; };
  await returnReconciliation(ctx);
  assert.ok(skipped);
  assert.equal(order.filter(o => o.startsWith("POST")).length, 2);
});

// A delayed compliance refresh has the same URL as HR's read. Navigation can
// discard its body even though the response event is still delivered.
function peopleRecoveryFixture({ late = true, hrFirst = false, mutate = () => {} } = {}) {
  const path = "/api/v1/people/staff/signer";
  const decision = { id: "trade", staff_id: "signer", kind: "trade_declaration", state: "approved", revision: 2 };
  const pending = { ...decision, state: "requested", revision: 1 };
  const initial = { staff: { staff_id: "signer", revision: 6 }, history: [pending] };
  const result = { staff: { staff_id: "signer", revision: 7 }, history: [{ ...decision }] };
  const fixture = { initial, decision, result, hrEtag: '"7"', hrRole: "hr-supervisor", approved: true };
  mutate(fixture);
  const waiters = new Set();
  const reads = [];
  let selected, role, writes = 0;
  function emit(who, body, etag, method = "GET", expired = false) {
    const url = method === "GET" ? path : "/api/v1/people/changes/trade/decision";
    const response = {
      url: () => "https://example.invalid" + url,
      request: () => ({ method: () => method, headers: () => ({ authorization: "Bearer synthetic-" + who }) }),
      status: () => 200,
      headers: () => ({ "content-type": "application/json", etag }),
      json: async () => {
        if (expired) throw new Error("Network.getResponseBody: No resource with given identifier found");
        reads.push(who + " " + method);
        return body;
      },
    };
    for (const w of waiters) {
      if (w.matches(response)) { waiters.delete(w); w.resolve(response); }
    }
  }
  const { ctx, item } = makeFakeCtx("UC-19.recovered", {
    routeHandler(op, info) {
      if (op === "visit") {
        role = info.role;
        if (role === "hr-supervisor" && late) emit("compliance-supervisor", result, '"7"', "GET", true);
        selected = role === "hr-supervisor" && hrFirst ? "signer" : "other";
        if (selected === "signer") emit(fixture.hrRole, result, fixture.hrEtag);
        return { text: "人員資格與權限 " + (role === "hr-supervisor" && fixture.approved ? "個人交易申報・已核准・合成時間" : "待覆核") };
      }
      if (info.target === "role:button:核准") {
        assert.equal(role, "compliance-supervisor");
        assert.equal(++writes, 1);
        emit(role, decision, '"2"', "POST");
        return { text: "人員資格與權限 個人交易申報・已核准・合成時間" };
      }
    },
  });
  ctx.runState = { analystSignerStaffId: "signer", tradeChangeId: "trade" };
  ctx.page.getByLabel = label => {
    assert.equal(label, "選擇人員");
    return {
      waitFor: async () => {}, inputValue: async () => selected,
      locator: () => ({ count: async () => 1, getAttribute: async () => "signer" }),
      selectOption: async target => {
        assert.equal(target, "signer");
        selected = target;
        if (role === "hr-supervisor") emit(fixture.hrRole, result, fixture.hrEtag);
        else emit(role, initial, '"6"');
      },
    };
  };
  ctx.page.waitForResponse = matches => new Promise((resolve, reject) => {
    const listener = { matches, resolve };
    waiters.add(listener);
    setImmediate(() => { if (waiters.delete(listener)) reject(new Error("missing matching HR response")); });
  });
  return { ctx, item, reads, writes: () => writes };
}

test("UC-19.recovered ignores a late same-path compliance refresh after the decision", async () => {
  for (const hrFirst of [false, true]) {
    const probe = peopleRecoveryFixture({ hrFirst });
    await dispatchItem(probe.ctx);
    assert.equal(probe.writes(), 1);
    assert.deepEqual(probe.reads, ["compliance-supervisor GET", "compliance-supervisor POST", "hr-supervisor GET"]);
    assert.deepEqual(probe.item.original_ids, {
      staff_id: "signer", change_id: "trade", before_staff_revision: 6, before_change_revision: 1, change_version: 2, people_version: 7,
    });
  }
});

test("UC-19.recovered refuses a wrong-role or unrelated HR detail and never retries approval", async () => {
  for (const [mutate, error] of [
    [f => { f.hrRole = "compliance-supervisor"; }, /missing matching HR response/],
    [f => { f.result.staff.staff_id = "someone-else"; }, /staff identity/],
    [f => { f.hrEtag = '"8"'; }, /staff revision/],
    [f => { f.result.history[0].id = "another"; }, /trade history/],
    [f => { f.result.history[0].state = "requested"; }, /trade state/],
    [f => { f.result.history[0].revision = 3; }, /trade revision/],
    [f => { f.decision.id = "another"; }, /decision identity/],
    [f => { f.approved = false; }, /uc19_hr_sees_approved/],
  ]) {
    const probe = peopleRecoveryFixture({ late: false, mutate });
    await assert.rejects(() => dispatchItem(probe.ctx), error);
    assert.equal(probe.writes(), 1);
  }
});

test("sales uses real grouped samples, keeps missing denominators null and rejects restricted reads", () => {
  const sample = { key: "g1", denominator: "4", numerator: "1", value: "0.25", state: "complete" };
  const unavailable = { key: "g0", denominator: null, numerator: null, value: null, state: "unavailable" };
  const metric = id => ({ id, state: "segmented", value: null, denominator: null, groups: [unavailable, sample] });
  const upgrade = metric("same_source_upgrade_rate");
  const renewal = metric("renewal_rate");
  const input = {
    cohortsDoc: { source: "S01", cohorts: [{ denominator: 4, success_rate: 0.25 }] },
    metricsDoc: { metrics: [upgrade, renewal] },
    economicsDoc: { state: "complete", consolidated: { recognized: "100" }, total_cost: "40", contribution: "60" },
  };
  const ok = verifyFlowSalesMetrics(input);
  assert.equal(ok.outcome, "passed");
  assert.equal(ok.upgradeDenominator, 4);
  assert.equal(ok.renewalGroup, "g1");
  renewal.groups = [unavailable];
  const absent = verifyFlowSalesMetrics(input);
  assert.equal(absent.outcome, "not_run");
  assert.equal(absent.renewalDenominator, null);
  renewal.state = "restricted";
  assert.equal(verifyFlowSalesMetrics(input).outcome, "failed");
  renewal.state = "segmented";
  renewal.groups = [{ ...sample, numerator: "3" }];
  assert.equal(verifyFlowSalesMetrics(input).outcome, "failed");
});

test("control requires a confirmed earned allocation and approved adjustment for the same refund", () => {
  const money = amount => ({ amount, currency: "TWD" });
  const adjustment = {
    id: "a", state: "approved", refund_id: "r", original_entry_id: "e", original_recipient_id: "person", amount: money("-8.00"),
  };
  const row = {
    original_entry_id: "e", original_run_id: "run", recognition_id: "earned", original_recipient_id: "person",
    proposed_adjustment: money("-8.00"), adjustment,
  };
  const input = {
    commTrace: { refund_id: "r", allocation_snapshot_id: "snap", items: [row] },
    refundId: "r", planId: "plan", paymentId: "payment",
    planData: { id: "plan", evidence_pack: { sha256: "b".repeat(64) } },
    impact: {
      journal: { source_id: "r" }, allocation_snapshot_id: "snap", provider_receipt_asset_id: "receipt",
      refund: { id: "r", original_payment_id: "payment", confirmed_at: "2026-12-10T00:00:00Z",
        allocations: [{ recognition_id: "earned", earned_reversal_amount: money("500.00") }] },
    },
  };
  assert.equal(verifyFlowControlCommissionAndAudit(input).outcome, "passed");
  const other = { ...row, original_entry_id: "e2", adjustment: { ...adjustment, id: "a2", original_entry_id: "e2" } };
  input.commTrace.items = [row, other];
  assert.deepEqual(verifyFlowControlCommissionAndAudit(input).reversals.map(r => r.entry_id), ["e", "e2"]);
  input.commTrace.items = [row, { ...other, adjustment: { ...other.adjustment, state: "proposed" } }];
  assert.equal(verifyFlowControlCommissionAndAudit(input).outcome, "not_run");
  const unassigned = { ...row, original_recipient_id: null, adjustment: { ...adjustment, original_recipient_id: null } };
  input.commTrace.items = [unassigned];
  assert.equal(verifyFlowControlCommissionAndAudit(input).outcome, "not_run");
  input.commTrace.items = [unassigned, row];
  assert.equal(verifyFlowControlCommissionAndAudit(input).commissionRecipientId, "person");
  input.commTrace.items = [row];
  row.adjustment = { ...adjustment, amount: money("-8.00000000000000001") };
  assert.equal(verifyFlowControlCommissionAndAudit(input).outcome, "failed");
  row.adjustment = { ...adjustment, original_recipient_id: "person-2" };
  assert.equal(verifyFlowControlCommissionAndAudit(input).outcome, "failed");
  row.adjustment = { ...adjustment, original_recipient_id: null };
  assert.equal(verifyFlowControlCommissionAndAudit(input).outcome, "failed");
  row.adjustment = null;
  assert.equal(verifyFlowControlCommissionAndAudit(input).outcome, "not_run");
  row.adjustment = { ...adjustment, refund_id: "other" };
  assert.equal(verifyFlowControlCommissionAndAudit(input).outcome, "failed");
  row.adjustment = adjustment;
  input.impact.refund.allocations[0].earned_reversal_amount = money("0.00");
  assert.equal(verifyFlowControlCommissionAndAudit(input).outcome, "failed");
});

test("R5 version token, entity-ID-as-version collision, and assertion token helpers", () => {
  assert.equal(hasVersionToken("v2", "v2"), true);
  assert.equal(hasVersionToken("版本 v2 · 已核准", "v2"), true);
  assert.equal(hasVersionToken("v20", "v2"), false);
  assert.equal(hasVersionToken("v21 · 已核准", "v2"), false);
  assert.equal(hasVersionToken("rev2", "v2"), false);
  assert.equal(hasVersionToken("v2 · v20", "v2"), true);


  const uuid = "8a4f469f-16bb-455a-a59e-167ccb4792dd";
  assert.ok(hasVersionEqualsEntityCollision({ recognition_id: uuid, analytics_version: uuid }));
  assert.ok(hasVersionEqualsEntityCollision({ settlement_import_id: uuid, trace_version: uuid }));
  assert.ok(hasVersionEqualsEntityCollision({ unknown_delivery: uuid, recovery_version: uuid }));
  assert.equal(hasVersionEqualsEntityCollision({ assessment_id: "00000000-0000-4000-8000-000000000001", evaluation_version: uuid }), null);
  assert.equal(hasVersionEqualsEntityCollision({ refund_id: uuid, refund_version: 2 }), null);
});

test("R5 X10 rejects substring v20 or missing approved status in RuleTable row", async () => {
  const makeBadX10 = (verCell, statusCell) => makeFakeCtx("X10", {
    records: { sales: { S01: "s01-id" }, dev10: { rule_clock: { effective_from: "2027-01-03T02:00:00.000000Z" } } },
    repoDir: tmpdir(),
    cellText: selector => {
      if (!selector.includes("m10-table-scroll tbody tr")) return undefined;
      return selector.endsWith("td:nth(0)") ? verCell : selector.endsWith("td:nth(2)") ? statusCell : undefined;
    },
    routeHandler: (op, info) => {
      const target = String(info.target ?? "");
      const step = [["儲存草稿", "draft", 1, 1], ["模擬", "simulate", 1, 2], ["核准生效排程", "approve", 2, 3]].find(([button]) => target.includes(button));
      if (op === "click" && step) {
        const [, action, ifMatch, revision] = step;
        return { responses: [{ method: "POST", url: "/api/v1/crm/sources/S01/rules", status: 200, if_match: `"${ifMatch}"`,
          request_body: { action, number: 2 }, body: { number: 2, revision } }] };
      }
      if (op === "visit" && info.route === "/crm/funnel") {
        return { text: "v1", responses: [{ url: "/api/v1/crm/sources/S01/cohorts", status: 200, body: { cohorts: [{ rule_number: 1, success_rate: 0.5 }], comparisons: [] } }] };
      }
      return { text: "S01", responses: [{ url: "/api/v1/crm/sources/S01", status: 200, body: { rules: [{ number: 1, revision: 1 }] } }] };
    },
  });
  for (const [version, status] of [["v20", "已核准"], ["v2", "草稿"], ["v2", "生效中"]]) {
    await assert.rejects(() => dispatchItem(makeBadX10(version, status).ctx), /x10_v2_approved_visible/, `${version} ${status}`);
  }
});

test("withRuleClock reaches each stage once and always gives the clock back", async () => {
  const dir = mkdtempSync(join(tmpdir(), "ux4-clock-"));
  assert.equal(await withRuleClock(dir, async reach => {
    reach("v1_batch");
    reach("v2_batch");
    assert.deepEqual(readdirSync(dir).sort(), [".x10-clock-v1_batch", ".x10-clock-v2_batch"]);
    assert.throws(() => reach("v1_batch"), /EEXIST/);
    return "read";
  }), "read");
  assert.deepEqual(readdirSync(dir), []);
  await assert.rejects(withRuleClock(dir, async reach => { reach("matured"); throw new Error("page failed"); }), /page failed/);
  assert.deepEqual(readdirSync(dir), []);
});

test("unknown refund binds execution ETag, body and impact to one two-phase refund", () => {
  const before = {id:"a", state:"approved", version:2};
  const done = {id:"a", state:"reconciliation_required", version:4};
  const evidence = (b = before, e = done, i = done, etag = e.version) =>
    unknownRefundEvidence("a", b, {body:e, etagVersion:etag}, {refund:i});
  assert.deepEqual(evidence(), {refund_id:"a", before_version:2, refund_version:4});
  for (const version of [2, 3, 5, "4", true]) {
    const changed = {...done, version};
    assert.throws(() => evidence(before, changed, changed), /versions/);
  }
  for (const change of [{id:"other"}, {state:"confirmed"}, {version:5}]) {
    assert.throws(() => evidence({...before, ...change}), /UC-16/);
    assert.throws(() => evidence(before, {...done, ...change}), /UC-16/);
    assert.throws(() => evidence(before, done, {...done, ...change}), /UC-16/);
  }
  for (const etag of [null, 3, "4"]) assert.throws(() => evidence(before, done, done, etag), /versions/);
});

test("X3 observes the current customer's matching result before admitting a no-match", async () => {
  const run = async (state, candidates, label = "無匹配", conclusion = "不適合") => {
    const fake = makeFakeCtx("X3", {
      records: { upgrade: { assessment: "assessment" }, standard: { customer_id: "client" } },
      cellText: (sel, current) => sel.startsWith("header.m03-panel") ? (sel.endsWith("h1") ? conclusion : "適合度詳情") : String(sel).includes("h4") ? label : `${label} 適合度未通過，停止推薦 assessment ${current}`,
      routeHandler(event) {
        if (event === "visit") {
          return {
            text: "適合度詳情 不適合",
            responses: [{
              url: "/api/v1/suitability-assessments/assessment", status: 200,
              body: { id: "assessment", customer_id: "client", state: "not_suitable" },
            }],
          };
        }
        return { text: `${label} 適合度未通過，停止推薦 assessment`, responses: [{
          url: "/api/v1/customers/client/portfolio-matching", status: 200,
          body: { state, reason: state === "no_match" ? "suitability_denied" : null, stale: false, version: 4, candidates, assessment_ref: "assessment" },
        }] };
      },
    });
    await dispatchItem(fake.ctx);
    return fake;
  };
  assert.equal((await run("eligible", [{}])).isNotRun(), true);
  assert.equal((await run("no_match", [])).item.original_ids.version, 4);
  await assert.rejects(run("no_match", [{}]));
  await assert.rejects(run("no_match", [], "非無匹配"), /x3_no_match_empty_candidates/);
  await assert.rejects(run("no_match", [], "無匹配", "適合 其他標的：不適合"), /x3_assessment_conclusion/);
});

test("F06 cannot claim a disabled or unrelated opportunity without linked consent", async () => {
  const fake = makeFakeCtx("F06", {
    records: {},
    routeHandler(event) {
      assert.equal(event, "visit");
      return { text: "新客有效留資／行銷聯絡", responses: [
        { url: "/api/v1/crm/sources/S01", status: 200, body: { active_rule: 1, decisions: [
          { opportunity_id: "a", customer_id: "customer", consent_evidence_id: "consent", rule_number: 1 },
        ] } },
        { url: "/api/v1/crm/worklists", status: 200, body: { items: [
          { opportunity_id: "a", customer_id: "customer", allowed_actions: [] },
          { opportunity_id: "b", customer_id: "customer", allowed_actions: ["set_next_action"] },
        ] } },
      ] };
    },
  });
  await dispatchItem(fake.ctx);
  assert.equal(fake.isNotRun(), true);
  assert.equal(fake.item.http_responses.some(row => row.method === "POST"), false);
});

test("F16 compares every exported row with only the neutral application columns", () => {
  const application_id = "00000000-0000-4000-8000-000000000001";
  const rows = [{ application_id, status: "approved" }];
  const csv = "\uFEFF申請 ID,檢核狀態\r\n" + application_id + ",已通過";
  assert.match(verifyNeutralExport(rows, Buffer.from(csv)), /^[a-f0-9]{64}$/);
  for (const bad of [csv + ",case", csv.replace("已通過", "未通過"), csv.replace("0001", "0002")]) {
    assert.throws(() => verifyNeutralExport(rows, Buffer.from(bad)), /unexpected neutral export/);
  }
});

test("X5 joins the delivery to its publication and fails closed without a complete control", () => {
  const pubs = [{ id: "p", report_version_id: "signed" }, { id: "other", report_version_id: "v1" }];
  const deliveries = [{ id: "d", publication_id: "p" }];
  const check = () => checkDraftIsolation(pubs, deliveries, ["v1", "v2"]);
  assert.deepEqual(check(), { published: true, delivered: false });
  pubs[0].report_version_id = "v2";
  assert.deepEqual(check(), { published: true, delivered: true });
  pubs.pop();
  pubs[0].report_version_id = "signed";
  assert.deepEqual(check(), { published: false, delivered: false });
  deliveries[0].publication_id = "missing";
  assert.throws(check, /unknown delivery publication/);
  assert.throws(() => checkDraftIsolation([], deliveries, ["v1", "v2"]), /missing control/);
});

test("F17 checks both service-level gates and never infers closure from a TBD document", async () => {
  const items = ["model_signal_subscription", "dedicated_member_portfolio"].map(service_scope => ({
    service_scope, company_status: "approved", customer_display_allowed: true, service_activation_allowed: true,
  }));
  const readouts = new Map([
    ["模型組合訊號訂閱", "公司核定 已核定 · 對客顯示 已允許 · 服務啟用 已允許"],
    ["親帶會員專屬 Portfolio", "公司核定 已核定 · 對客顯示 已允許 · 服務啟用 已允許"],
  ]);
  const ctx = {
    page: {
      getByRole: (_, options) => options.name,
      locator: () => ({
        filter: ({ has }) => ({
          last: () => ({ locator: selector => {
            assert.equal(selector, ":scope > p");
            return { waitFor: async () => {}, innerText: async () => readouts.get(has) };
          } }),
        }),
      }),
    },
    check: (name, ok) => assert.ok(ok, name),
  };
  const run = () => closedPolicyScopes(ctx, { service_gates: { items } });
  assert.equal((await run()).size, 0);
  items[0].company_status = "TBD";
  await assert.rejects(run, /must be closed/);
  items[0].customer_display_allowed = items[0].service_activation_allowed = false;
  await assert.rejects(run, /F17_policy_tbd/);
  readouts.set("模型組合訊號訂閱", "公司核定 TBD · 對客顯示 關閉 · 服務啟用 關閉");
  assert.deepEqual([...await run()], ["model_signal_subscription"]);
  items.pop();
  await assert.rejects(run);
});

test("UC-18 use proof binds the independent decision, approved revision and single receipt", () => {
  const creator = "00000000-0000-4000-8000-000000000001";
  const reviewer = "00000000-0000-4000-8000-000000000002";
  const evidence = { asset_id: "00000000-0000-4000-8000-000000000003" };
  const detail = {
    effective_revision: 2,
    versions: [
      { state: "returned", decisions: [{ decision: "return" }] },
      { state: "approved", revision: 2, revision_sha256: "b".repeat(64), created_by: creator,
        decisions: [{ decision: "approve", actor_id: reviewer, evidence }] },
    ],
    uses: [{ id: "00000000-0000-4000-8000-000000000004", revision: 2, revision_sha256: "b".repeat(64),
      approval_evidence: evidence, purpose: "event", channel: "event", audience: "prospects",
      placement_ref: "uc18-placement-1", cost_twd_cents: 1000 }],
  };
  assert.equal(materialUseProof(detail).use_id, detail.uses[0].id);
  for (const mutate of [
    d => { d.versions[1].created_by = reviewer; },
    d => { d.uses[0].approval_evidence = { asset_id: creator }; },
    d => { d.uses[0].revision_sha256 = "a".repeat(64); },
    d => { d.uses[0].audience = "public"; },
    d => { d.uses.push(d.uses[0]); },
  ]) {
    const wrong = structuredClone(detail);
    mutate(wrong);
    assert.throws(() => materialUseProof(wrong));
  }
});

test("UC-18 reuses evidence via the form and reads M's application/problem+json rejection", async () => {
  const path = "/api/v1/compliance/materials/example/uses";
  const body = { code: "COMPLIANCE_USE_EVIDENCE_REUSED" };
  const fields = {};
  let clicked = false;
  const ctx = {
    page: {
      getByRole: () => ({ click: async () => { clicked = true; } }),
      locator: () => ({ filter: () => ({
        locator: selector => ({ fill: async value => { fields[selector] = value; } }),
      }) }),
      waitForResponse: async matches => {
        const response = {
          request: () => ({ method: () => "POST" }), url: () => "http://localhost" + path,
          headers: () => ({ "content-type": "application/problem+json" }), status: () => 409,
          json: async () => body,
        };
        assert.ok(matches(response));
        return response;
      },
    },
    check: (label, ok) => assert.ok(ok, label),
    expectHttpStatus: (...args) => assert.deepEqual(args, ["POST", path, 409]),
    interact: () => {},
  };
  assert.deepEqual(await submitMaterialUse(ctx, "example", 409), body);
  assert.equal(clicked, true);
  assert.equal(fields["textarea[name='evidence']"], "合成使用回執證據");
});

test("F17 only holds the model grant while its own evidence is collected", async () => {
  const dir = mkdtempSync(join(tmpdir(), "policy-test-"));
  const file = join(dir, ".f17-model-hold");
  try {
    const read = () => readFileSync(file, "utf8");
    assert.throws(read, { code: "ENOENT" });
    assert.equal(await withF17Hold(dir, async () => read()), "F17");
    assert.throws(read, { code: "ENOENT" });
    await assert.rejects(withF17Hold(dir, async () => {
      assert.equal(read(), "F17");
      await assert.rejects(withF17Hold(dir, async () => {}), { code: "EEXIST" });
      throw new Error("interrupted policy read");
    }), /interrupted policy read/);
    assert.throws(read, { code: "ENOENT" });
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("F17 binds the visible returned decision and creator to the same model disclosure", async () => {
  const policy = {
    state: "returned", revision: 1, revision_sha256: "a".repeat(64), created_by: "maker",
    decision: { decision: "return", actor_id: "checker", at: "2026-12-27T00:00:00Z" },
  };
  const text = { summary: "v1 · 退回補正 · 提案人 maker", record: "退修 · 2026-12-27T00:00:00Z · checker\n合成覆核決定" };
  const visible = value => ({ waitFor: async () => {}, innerText: async () => value });
  const box = {
    evaluate: async fn => fn({ open: true }),
    getByText: needle => visible(needle),
    locator: selector => {
      if (selector === ":scope > summary") return visible(text.summary);
      assert.equal(selector, ":scope > p");
      return { filter: ({ hasText }) => {
        assert.match(text.record, hasText);
        return visible(text.record);
      } };
    },
  };
  let count = 2;
  const panel = { locator: () => ({ filter: ({ has }) => {
    assert.equal(has, policy.revision_sha256);
    return { first: () => box, last: () => box, count: async () => count };
  } }) };
  const ctx = {
    item: { original_ids: {} }, check: (name, ok) => assert.ok(ok, name),
    page: {
      getByRole: (_, opts) => opts.name, getByText: value => value,
      locator: () => ({ filter: ({ has }) => {
        assert.equal(has, "模型組合訊號訂閱");
        return { last: () => panel };
      } }),
    },
  };
  const run = () => provePolicyReturn(ctx, policy);
  await run();
  assert.equal(ctx.item.original_ids.policy_checker, "checker");
  count = 3;
  await assert.rejects(run, /one document/);
  count = 2;
  text.record += " · checker";
  text.record = text.record.replace("checker", "checker-2");
  await assert.rejects(run, /F17_checker/);
  text.summary = text.summary.replace("v1", "v10");
  await assert.rejects(run, /F17_maker/);
  policy.decision.actor_id = policy.created_by;
  await assert.rejects(run, /unequal|strictly unequal/);
});

test("UC-15.recovered helpers select exact posted revenue run, linked period close, and balanced export totals", () => {
  const runs = [
    { id: "calc-1", state: "calculated", period_start: "2026-12-24", period_end: "2026-12-26" },
    { id: "calc-2", state: "calculated", period_start: "2026-12-24", period_end: "2026-12-26" },
    { id: "posted-mid", state: "posted", period_start: "2026-12-24", period_end: "2026-12-26" },
    { id: "posted-seed", state: "posted", period_start: "2026-12-01", period_end: "2027-01-01" },
  ];
  const target = selectTargetRevenueRun(runs, ["2026-12-01", "2027-01-01"]);
  assert.equal(target.id, "posted-seed");
  assert.throws(() => selectTargetRevenueRun(runs, ["2026-11-01", "2026-12-01"]), /expected exactly 1 posted revenue run/);
  assert.throws(
    () => selectTargetRevenueRun([...runs, { id: "posted-dup", state: "posted", period_start: "2026-12-01", period_end: "2027-01-01" }], ["2026-12-01", "2027-01-01"]),
    /expected exactly 1 posted revenue run/,
  );

  const closes = [
    { close_key: "2026-12-24:2026-12-26", period_start: "2026-12-24", period_end: "2026-12-26", revenue_run_ids: ["posted-mid"], accounting_export_ids: [] },
    { close_key: "2026-12-01:2027-01-01", period_start: "2026-12-01", period_end: "2027-01-01", revenue_run_ids: ["posted-seed"], accounting_export_ids: ["exp-seed"] },
  ];
  const exportsList = [
    { id: "exp-other" },
    { id: "exp-seed" },
  ];
  const matched = selectPeriodCloseForRun(closes, target, exportsList);
  assert.equal(matched.periodClose.close_key, "2026-12-01:2027-01-01");
  assert.equal(matched.exportSummary.id, "exp-seed");
  assert.throws(() => selectPeriodCloseForRun(closes, { id: "missing", period_start: "2026-12-01", period_end: "2027-01-01" }, exportsList), /expected exactly 1 period close/);
  assert.throws(
    () => selectPeriodCloseForRun(
      [{ close_key: "c1", period_start: "2026-12-01", period_end: "2027-01-01", revenue_run_ids: ["posted-seed"], accounting_export_ids: [] }],
      target,
      exportsList,
    ),
    /missing accounting_export_ids/,
  );
  assert.throws(() => selectPeriodCloseForRun(closes, target, [{ id: "exp-other" }]), /not found in exports list/);

  assert.equal(
    formatBalancedTotals({ debit_total: { amount: "34285.71", currency: "TWD" }, credit_total: { amount: "34285.71", currency: "TWD" } }),
    "34285.71 TWD ／ 34285.71 TWD",
  );
  assert.throws(
    () => formatBalancedTotals({ debit_total: { amount: "34285.71", currency: "TWD" }, credit_total: { amount: "10000.00", currency: "TWD" } }),
    /unbalanced accounting export/,
  );
  assert.throws(
    () => formatBalancedTotals({ debit_total: { amount: "34285.71", currency: "TWD" }, credit_total: { amount: "34285.71", currency: "USD" } }),
    /currency mismatch/,
  );
  assert.throws(
    () => formatBalancedTotals({ debit_total: { amount: "0", currency: "TWD" }, credit_total: { amount: "0", currency: "TWD" } }),
    /invalid debit\/credit amounts/,
  );
});

test("selectRecognitionRunFromTrace binds exact recognition_id and run_id from payment trace", () => {
  const recId = "76e44b2b-3cce-4665-9a57-460120233d3b";
  const runId = "7b09b4be-342f-4c1d-82e9-9744cd0b38e4";
  const otherRec = "11111111-2222-3333-4444-555555555555";
  const otherRun = "31be0703-80e6-4e34-b58a-5eaea1db7d1d";
  const trace = {
    recognitions: [
      { recognition_id: otherRec, run_id: otherRun, period_start: "2026-12-24", period_end: "2026-12-26" },
      { recognition_id: recId, run_id: runId, period_start: "2026-12-01", period_end: "2027-01-01" },
    ],
  };
  assert.equal(selectRecognitionRunFromTrace(trace, recId).run_id, runId);
  assert.throws(() => selectRecognitionRunFromTrace(trace, "99999999-2222-3333-4444-555555555555"), /expected exactly 1 recognition/);
  assert.throws(() => selectRecognitionRunFromTrace({ recognitions: [{ recognition_id: recId, run_id: "bad-id" }] }, recId), /invalid run_id/);
  assert.throws(() => selectRecognitionRunFromTrace({ recognitions: [trace.recognitions[1], trace.recognitions[1]] }, recId), /expected exactly 1 recognition/);
  assert.equal(MATCHING_STATE_LABELS.eligible, "符合資格");
  assert.equal(MATCHING_REASON_LABELS.fixed_offer_unavailable, "固定方案或上架版本待確認");
});

test("dispatchItem for UC-15.exception rejects wrong amounts, resolved state, and heading-only fallback", async () => {
  const mkCtx = ({ apiItems, domRows, sourceItem }) => {
    const mkTextLoc = value => ({
      waitFor: async () => {},
      innerText: async () => value,
      count: async () => 1,
      first: function () { return this; },
    });
    const tableRows = {
      first: () => ({ waitFor: async () => { if (!domRows.length) throw new Error("empty"); } }),
      count: async () => domRows.length,
      nth: i => ({
        locator: () => ({
          nth: j => mkTextLoc(domRows[i][j]),
        }),
        getByRole: () => ({
          click: async () => {},
        }),
      }),
    };
    const sourceSection = {
      locator: sel => mkTextLoc(sel === "h3" ? `差異 ${sourceItem.id}` : `狀態 ${sourceItem.state} · 覆核人 尚未覆核`),
    };
    const ctx = {
      item: { id: "UC-15.exception", assertions: [], original_ids: {}, roles_used: [], ui_interactions: [], http_responses: [] },
      records: { standard: {}, finance: { settlement_import_id: "s-1" } },
      page: {
        locator: sel => {
          if (sel === "table.m14-table-scroll tbody tr") return tableRows;
          if (sel === "section[aria-label='差異原始證據']") return sourceSection;
          return mkTextLoc("差異");
        },
        waitForResponse: async pred => {
          if (pred({ request: () => ({ method: () => "GET", headers: () => ({ authorization: "Bearer synthetic-finance-operator" }) }), url: () => "http://127.0.0.1:8000/api/v1/finance/reconciliation-items" })) {
            return { status: () => 200, json: async () => ({ items: apiItems }), headers: () => ({}) };
          }
          return {
            status: () => 200,
            json: async () => ({ item: sourceItem }),
            headers: () => ({ etag: '"1"' }),
          };
        },
        waitForFunction: async () => {},
      },
      visit: async () => {},
      before: async () => {},
      after: async () => {},
      interact: () => {},
      ensureVisibleInViewport: async () => {},
      check: (name, ok, expected, actual, kind = "dom") => {
        ctx.item.assertions.push({ check: name, kind, passed: Boolean(ok), expected, actual });
        assert.ok(ok, `${name}: expected=${expected} actual=${actual}`);
      },
    };
    return ctx;
  };
  const validItem = {
    id: "8dafb703-4632-4f80-bc0d-a1cfe0ad9e43",
    difference_type: "unmatched_settlement",
    expected_amount: { amount: "0", currency: "TWD" },
    actual_amount: { amount: "1200", currency: "TWD" },
    state: "open",
    version: 1,
  };
  const okCtx = mkCtx({ apiItems: [validItem], domRows: [["unmatched_settlement", "0 TWD", "1200 TWD", "open"]], sourceItem: validItem });
  await dispatchItem(okCtx);
  assert.equal(okCtx.item.original_ids.reconciliation_id, validItem.id);
  assert.equal(okCtx.item.original_ids.settlement_import_id, undefined);

  const badAmount = { ...validItem, actual_amount: { amount: "9999", currency: "TWD" } };
  await assert.rejects(
    () => dispatchItem(mkCtx({ apiItems: [badAmount], domRows: [["unmatched_settlement", "0 TWD", "9999 TWD", "open"]], sourceItem: badAmount })),
    /expected exactly 1 open unmatched_settlement 0\/1200 TWD/,
  );

  const badState = { ...validItem, state: "resolved" };
  await assert.rejects(
    () => dispatchItem(mkCtx({ apiItems: [badState], domRows: [["unmatched_settlement", "0 TWD", "1200 TWD", "resolved"]], sourceItem: badState })),
    /expected exactly 1 open unmatched_settlement 0\/1200 TWD/,
  );

  await assert.rejects(
    () => dispatchItem(mkCtx({ apiItems: [validItem], domRows: [["timing", "0 TWD", "500 TWD", "open"]], sourceItem: validItem })),
    /missing visible row unmatched_settlement 0 TWD \/ 1200 TWD \/ open/,
  );
});

test("dispatchItem for F03 checks current comparison table rows rather than history", async () => {
  const mkCtx = (apiCandidates, domRows) => {
    const mkTextLoc = val => ({ waitFor: async () => {}, innerText: async () => val });
    const compareRows = {
      first: () => ({ waitFor: async () => {} }),
      count: async () => domRows.length,
      nth: i => ({
        locator: () => ({
          nth: j => j === 0
            ? { locator: () => mkTextLoc(domRows[i][0]) }
            : mkTextLoc(domRows[i][1]),
        }),
      }),
    };
    const compareTable = { locator: () => compareRows };
    const matchingSection = {
      getByLabel: () => ({ waitFor: async () => {}, fill: async () => {}, focus: async () => {} }),
      getByRole: () => ({ click: async () => {} }),
      locator: sel => sel === "table" ? { filter: () => compareTable } : mkTextLoc("歷次評估 需釐清 符合資格"),
    };
    const ctx = {
      item: { id: "F03", assertions: [], original_ids: {}, roles_used: [], ui_interactions: [] },
      records: { standard: { customer_id: "c-1" }, upgrade: { assessment: "a-1" } },
      page: {
        locator: sel => sel === "section[aria-labelledby='matching-title']" ? matchingSection : mkTextLoc("適合度詳情"),
        keyboard: { press: async () => {} },
        waitForResponse: async () => ({
          status: () => 200,
          json: async () => ({ evaluation_version: 7, candidates: apiCandidates }),
        }),
        waitForFunction: async () => {},
      },
      visit: async () => {},
      before: async () => {},
      after: async () => {},
      interact: () => {},
      ensureVisibleInViewport: async () => {},
      check: (name, ok, expected, actual, kind = "dom") => {
        ctx.item.assertions.push({ check: name, kind, passed: Boolean(ok), expected, actual });
        assert.ok(ok, `${name}: expected=${expected} actual=${actual}`);
      },
    };
    return ctx;
  };
  const candidates = [
    { name: "低風險模型", state: "eligible", reason: "meets_versioned_rules" },
    { name: "待確認模型", state: "needs_review", reason: "fixed_offer_unavailable" },
    { name: "跨境模型", state: "excluded", reason: "market_restricted" },
  ];
  const okCtx = mkCtx(candidates, [
    ["低風險模型", "符合資格 · 符合目前規則"],
    ["待確認模型", "需釐清 · 固定方案或上架版本待確認"],
    ["跨境模型", "已排除 · 市場受限制"],
  ]);
  await dispatchItem(okCtx);
  assert.equal(okCtx.item.original_ids.needs_review_model, "待確認模型");

  // Mutating current pending row to 符合資格 must fail even though history text still mentions 需釐清
  await assert.rejects(
    () => dispatchItem(mkCtx(candidates, [
      ["低風險模型", "符合資格 · 符合目前規則"],
      ["待確認模型", "符合資格 · 符合目前規則"],
      ["跨境模型", "已排除 · 市場受限制"],
    ])),
    /status\/reason mismatch/,
  );
});

test("dispatchItem for flow-model verifies contract state value and decision event detail", async () => {
  const stdContractId = "11111111-1111-4111-8111-111111111111";
  const contractId = "ed7242ed-face-467f-850b-979ea94c1213";
  const decisionId = "bcb5eb70-fd67-42d3-957e-aab81e6e327e";
  const eventId = "3ac6bdcb-08cc-4e3e-9099-940e6ff49be0";
  const delivId = "22222222-2222-4222-8222-222222222222";
  const pubId = "33333333-3333-4333-8333-333333333333";
  const rcptId = "44444444-4444-4444-8444-444444444444";
  const rcptEvId = "55555555-5555-4555-8555-555555555555";
  const mkCtx = ({
    contractLabel = "已生效",
    decisionEventId = eventId,
    delivState = "delivered",
    delivItems = null,
    receipts = [{ id: rcptId, event_id: rcptEvId, applied: true }],
    pubRowCount = 1,
  } = {}) => {
    const mkTextLoc = val => ({ waitFor: async () => {}, innerText: async () => val, first: function () { return this; } });
    const contractLink = {
      waitFor: async () => {},
      innerText: async () => contractLabel,
      getAttribute: async () => `#/contracts/${contractId}`,
    };
    const defaultItems = [{ id: delivId, publication_id: pubId, state: delivState, content_sha256: "c".repeat(64), receipts }];
    const ctx = {
      item: { id: "flow-model", assertions: [], original_ids: {}, roles_used: [], ui_interactions: [] },
      records: {
        standard: { customer_id: "cust-1", contract_id: stdContractId },
        upgrade: { assessment: "ass-1", application_id: "app-1", contract_id: contractId, payment: "pay-1", signature: "sig-1" },
        model: { decision: decisionId, event: eventId, version: "ver-1", bundle: "b".repeat(64), report_sha256: "r".repeat(64), signature: "sig-m", signed_sha256: "s".repeat(64), publication: pubId, audience: "aud-1", snapshot_sha256: "p".repeat(64), delivery: delivId, receipt: rcptId, receipt_event: rcptEvId, content: "c".repeat(64) },
      },
      page: {
        locator: sel => {
          if (sel === "#main dt") return { filter: () => ({ locator: () => ({ locator: () => ({ first: () => contractLink }) }) }) };
          if (sel === "#main .m03-panel") return { first: () => mkTextLoc("") };
          if (sel === "#main button[aria-pressed]") return { first: () => ({ count: async () => 0 }) };
          if (sel === ".decision-detail") return mkTextLoc(decisionEventId);
          if (sel === ".m09-table-scroll tbody tr") {
            return {
              filter: () => ({
                count: async () => pubRowCount,
                first: () => ({ getByRole: () => ({ click: async () => {} }) }),
              }),
            };
          }
          if (sel === "main.m09-stack header.m09-panel") {
            const hdr = {
              waitFor: async () => {},
              innerText: async () => `交付 ${delivId} 目前狀態：${delivState}`,
              filter: () => hdr,
            };
            return { filter: () => hdr };
          }
          if (sel === "#main") {
            return {
              waitFor: async () => {},
              innerText: async () => `適合度詳情 synthetic-legendflow:app-1 ${eventId} ver-1 ${"b".repeat(64)} ${"r".repeat(64)} ${pubId} ${delivId} cust-1`,
              locator: () => ({
                filter: () => ({
                  waitFor: async () => {},
                  locator: () => mkTextLoc(stdContractId),
                }),
              }),
            };
          }
          return mkTextLoc(`適合度詳情 synthetic-legendflow:app-1 ${eventId} ver-1 ${"b".repeat(64)} ${"r".repeat(64)} ${pubId} ${delivId} cust-1`);
        },
        getByText: txt => mkTextLoc(txt),
        getByRole: (_role, opts) => ({
          waitFor: async () => {},
          click: async () => {},
          count: async () => opts?.name === eventId ? 1 : 0,
        }),
        waitForResponse: async pred => {
          const url = path => ({ request: () => ({ method: () => "GET", headers: () => ({ authorization: "Bearer synthetic-test" }) }), url: () => `http://127.0.0.1:8000${path}` });
          if (pred(url("/api/v1/suitability-assessments/ass-1"))) return { status: () => 200, json: async () => ({}) };
          if (pred(url("/api/v1/subscriptions/applications/app-1"))) return { status: () => 200, json: async () => ({ contract_state: "effective", contract_id: contractId, payment: { id: "pay-1" }, customer_signature: { id: "sig-1" }, evaluation_version: 2, application_version: 6 }) };
          if (pred(url(`/api/v1/decision-cases/${decisionId}`))) return { status: () => 200, json: async () => ({ id: decisionId, event: { event_id: decisionEventId } }) };
          if (pred(url("/api/v1/report-versions/ver-1"))) return { status: () => 200, json: async () => ({ version_number: 2, signature_id: "sig-m", signed_file_sha256: "s".repeat(64) }) };
          if (pred(url(`/api/v1/publications/${pubId}`))) return { status: () => 200, json: async () => ({ signature_id: "sig-m", audience_snapshot_id: "aud-1", audience: { snapshot_sha256: "p".repeat(64) } }) };
          if (pred(url("/api/v1/deliveries"))) return { status: () => 200, json: async () => ({ items: delivItems ?? defaultItems }) };
          return { status: () => 200, json: async () => ({ customer: { version: 12 } }) };
        },
        waitForFunction: async () => {},
      },
      visit: async () => {},
      before: async () => {},
      after: async () => {},
      extra: async () => {},
      interact: () => {},
      ensureVisibleInViewport: async () => {},
      check: (name, ok, expected, actual, kind = "dom") => {
        ctx.item.assertions.push({ check: name, kind, passed: Boolean(ok), expected, actual });
        assert.ok(ok, `${name}: expected=${expected} actual=${actual}`);
      },
    };
    return ctx;
  };

  const okCtx = mkCtx();
  await dispatchItem(okCtx);
  assert.equal(okCtx.item.original_ids.decision_event_id, eventId);
  assert.equal(okCtx.item.original_ids.receipt_id, rcptId);
  assert.equal(okCtx.item.original_ids.preceding_contract_id, stdContractId);

  await assert.rejects(
    () => dispatchItem(mkCtx({ contractLabel: "尚未開始" })),
    /upgrade_effective: expected=已生效 actual=尚未開始/,
  );
  await assert.rejects(
    () => dispatchItem(mkCtx({ decisionEventId: "other-event" })),
    /decision event ID mismatch/,
  );
  await assert.rejects(
    () => dispatchItem(mkCtx({ delivState: "accepted" })),
    /expected delivered state/,
  );
  await assert.rejects(
    () => dispatchItem(mkCtx({ receipts: [] })),
    /missing applied receipt/,
  );
  await assert.rejects(
    () => dispatchItem(mkCtx({ delivItems: [
      { id: delivId, publication_id: pubId, state: "delivered", content_sha256: "c".repeat(64), receipts: [{ id: rcptId, event_id: rcptEvId, applied: true }] },
      { id: "66666666-6666-4666-8666-666666666666", publication_id: pubId, state: "delivered", content_sha256: "c".repeat(64), receipts: [] },
    ] })),
    /expected single delivery/,
  );
  await assert.rejects(
    () => dispatchItem(mkCtx({ pubRowCount: 2 })),
    /model_pub_single_delivery/,
  );
});

test("dispatchItem for F08 queries trace run_id rather than first posted revenue run", async () => {
  const traceRecId = "76e44b2b-3cce-4665-9a57-460120233d3b";
  const traceRunId = "7b09b4be-342f-4c1d-82e9-9744cd0b38e4";
  const midnightRunId = "31be0703-80e6-4e34-b58a-5eaea1db7d1d";
  const reconId = "8dafb703-4632-4f80-bc0d-a1cfe0ad9e43";
  const evId = "d875bbef-e98e-5373-a88b-b4224e4adef8";
  const filledRuns = [];
  const mkTextLoc = val => ({ waitFor: async () => {}, innerText: async () => val, first: function () { return this; } });
  const ctx = {
    item: { id: "F08", assertions: [], original_ids: {}, roles_used: [], ui_interactions: [], http_responses: [] },
    records: {
      standard: { payment_id: "9d248766-9e0e-4b72-95e7-cd1422aa5996" },
      finance: { recognition: traceRecId, settlement_import_id: "4c4b5143-7d0f-4281-b091-bcab8ef8941a" },
    },
    page: {
      getByLabel: label => ({
        fill: async v => { if (label === "認列批次 ID") filledRuns.push(v); },
        locator: () => ({ getByRole: () => ({ click: async () => {} }) }),
      }),
      locator: sel => {
        if (sel === "section[aria-label='原付款及履約'] table") {
          return { filter: () => ({ locator: () => ({ filter: () => ({ locator: () => ({ nth: () => mkTextLoc(traceRunId) }) }) }) }) };
        }
        if (sel === "section[aria-label='原付款及履約'] details") {
          return { filter: () => ({ first: () => ({ locator: sel2 => sel2 === "summary" ? { click: async () => {} } : { filter: () => ({ waitFor: async () => {}, locator: () => mkTextLoc("36000 TWD ／ 720 TWD ／ 35280 TWD") }) } }) }) };
        }
        if (sel === "section.panel") {
          return {
            filter: () => ({
              getByLabel: () => ({ fill: async v => { filledRuns.push(v); } }),
              getByRole: (role, opts) => role === "heading" ? mkTextLoc(opts.name) : { click: async () => {} },
            }),
          };
        }
        if (sel === "table.m14-table-scroll tbody tr") {
          return { count: async () => 1, nth: () => ({ getByRole: () => ({ click: async () => {} }) }) };
        }
        if (sel === "section[aria-label='差異原始證據']") {
          return {
            locator: () => ({ selectOption: async () => {}, fill: async () => {} }),
            getByLabel: () => ({ selectOption: async () => {}, fill: async () => {} }),
            getByRole: () => ({ click: async () => {} }),
            getByText: s => mkTextLoc(s),
          };
        }
        return mkTextLoc("PSP 與銀行差異");
      },
      waitForResponse: async pred => {
        const hit = (path, method = "GET", role = "finance-operator") => ({
          request: () => ({ method: () => method, headers: () => ({ authorization: `Bearer synthetic-${role}` }) }),
          url: () => `http://127.0.0.1:8000${path}`,
        });
        if (pred(hit("/api/v1/finance/payments/9d248766-9e0e-4b72-95e7-cd1422aa5996/trace"))) {
          return { status: () => 200, json: async () => ({ invoice: { version: 1 }, recognitions: [{ recognition_id: traceRecId, run_id: traceRunId, period_start: "2026-12-01", period_end: "2027-01-01" }] }) };
        }
        if (pred(hit("/api/v1/finance/reconciliation-items", "GET", "finance-checker"))) {
          return { status: () => 200, json: async () => ({ items: [{ id: reconId, difference_type: "unmatched_settlement", state: "investigating" }] }) };
        }
        if (pred(hit(`/api/v1/finance/reconciliation-items/${reconId}/source`, "GET", "finance-checker"))) {
          return {
            status: () => 200,
            headers: () => ({ etag: '"3"' }),
            json: async () => ({ item: { id: reconId, version: 3, state: "resolved", resolved_by: "checker-1" }, statement_line: { import_id: "4c4b5143-7d0f-4281-b091-bcab8ef8941a" }, resolution_evidence_asset_id: evId }),
          };
        }
        if (pred(hit(`/api/v1/finance/reconciliation-items/${reconId}/resolution`, "POST", "finance-checker"))) {
          return {
            status: () => 200,
            headers: () => ({ etag: '"3"' }),
            json: async () => ({ id: reconId, version: 3, state: "resolved", resolved_by: "checker-1" }),
          };
        }
        if (pred(hit("/api/v1/finance/revenue-runs"))) {
          return { status: () => 200, json: async () => ({ items: [{ id: midnightRunId, state: "posted" }, { id: traceRunId, state: "posted" }] }) };
        }
        return { status: () => 200, json: async () => ({ id: traceRunId, state: "posted", version: 2 }) };
      },
      waitForFunction: async () => {},
    },
    visit: async () => {},
    before: async () => {},
    after: async () => {},
    extra: async () => {},
    interact: () => {},
    ensureVisibleInViewport: async () => {},
    check: (name, ok, expected, actual, kind = "dom") => {
      ctx.item.assertions.push({ check: name, kind, passed: Boolean(ok), expected, actual });
      assert.ok(ok, `${name}: expected=${expected} actual=${actual}`);
    },
    setNotRun: () => {},
  };
  await dispatchItem(ctx);
  assert.deepEqual(filledRuns, [traceRunId]);
  assert.equal(ctx.item.original_ids.revenue_run_id, traceRunId);
  assert.notEqual(ctx.item.original_ids.revenue_run_id, midnightRunId);
  assert.equal(ctx.item.original_ids.recognition_id, traceRecId);
});

// ---------------------------------------------------------------------------
// PR #625 Round 2 dispatchItem positive + negative tests (Findings 1-3)
// ---------------------------------------------------------------------------
function makeR2Ctx(id, { records = {}, page, runState = {} } = {}) {
  const ctx = {
    item: { id, assertions: [], original_ids: {}, roles_used: [], ui_interactions: [], http_responses: [] },
    records,
    runState,
    notRun: null,
    page,
    visit: async () => {},
    before: async () => {},
    after: async () => {},
    extra: async () => {},
    interact: () => {},
    expectHttpStatus: () => {},
    ensureVisibleInViewport: async () => {},
    setNotRun: (reason, prereqs) => { ctx.notRun = { reason, prereqs }; },
    check: (name, ok, expected, actual, kind = "dom") => {
      ctx.item.assertions.push({ check: name, kind, passed: Boolean(ok), expected, actual });
      assert.ok(ok, `${name}: expected=${expected} actual=${actual}`);
    },
  };
  return ctx;
}

function fakeResponse(path, body, { method = "GET", role = "hr-operator", status = 200, etag = '"1"' } = {}) {
  return {
    request: () => ({ method: () => method, headers: () => ({ authorization: `Bearer synthetic-${role}` }) }),
    url: () => `http://127.0.0.1:8000${path}`,
    status: () => status,
    headers: () => ({ "content-type": "application/json", etag }),
    json: async () => body,
    text: async () => JSON.stringify(body),
  };
}

function simpleLoc(text = "", { count = 1, attrs = {}, value = "", open = true, extra = {} } = {}) {
  const loc = {
    count: async () => count,
    waitFor: async () => {},
    click: async () => {},
    check: async () => {},
    fill: async () => {},
    selectOption: async () => {},
    innerText: async () => text,
    allInnerTexts: async () => [text],
    inputValue: async () => value,
    getAttribute: async k => attrs[k] ?? null,
    evaluate: async fn => fn({ open }),
    first: function () { return this; },
    last: function () { return this; },
    nth: function () { return this; },
    filter: function () { return this; },
    locator: function () { return this; },
    getByText: function () { return this; },
    getByRole: function () { return this; },
    getByLabel: function () { return this; },
    ...extra,
  };
  return loc;
}

test("PR625-R2 dispatchItem UC-19.entry selects analyst_signer and rejects wrong role / blank due / wrong valid_until", async () => {
  const cmsId = "0b292c70-89e6-50dc-8eb8-42f63f2a0bc9";
  const signerId = "0fac437b-eb5f-59aa-9d16-a77b3dc73c55";
  const qualId = "11111111-2222-4333-8444-555555555555";
  const runCase = async ({
    staffItems = [
      { staff_id: cmsId, roles: ["cms_operator"], revision: 1, review_due_at: null },
      { staff_id: signerId, roles: ["analyst", "analyst_signer"], revision: 97, review_due_at: "2027-01-26T11:44:32Z" },
    ],
    history = [{
      id: qualId, kind: "qualification", state: "approved",
      effective_at: "2026-12-27T11:44:33Z",
      details: { valid_until: "2027-12-27T11:44:33Z" },
    }],
    roleDueLine = "有效職務 analyst、analyst_signer・複核期限 2027/1/26 下午7:44:32",
    effLine = `異動編號 ${qualId}・預定生效 2026/12/27 下午7:44:33`,
    validUntilDd = "2027-12-27T11:44:33Z",
  } = {}) => {
    let selectedVal = cmsId;
    const staffPanel = {
      locator: sel => {
        if (sel === "p") {
          return {
            filter: opts => {
              const rx = opts?.hasText;
              if (rx instanceof RegExp) return simpleLoc(roleDueLine);
              if (typeof rx === "string" && rx.startsWith("人員 ID ")) return simpleLoc(`人員 ID ${signerId}・版本 97`);
              return simpleLoc(effLine);
            },
          };
        }
        if (sel === "details") {
          return {
            filter: () => ({
              first: () => ({
                locator: s2 => {
                  if (s2 === "summary") return simpleLoc("", {});
                  if (s2 === "p") return { filter: () => simpleLoc(effLine) };
                  if (s2 === "dt") return { filter: () => simpleLoc(validUntilDd) };
                  return simpleLoc(validUntilDd);
                },
                getByText: () => simpleLoc(validUntilDd),
              }),
            }),
          };
        }
        return simpleLoc("人員資格與權限");
      },
    };
    const page = {
      reload: async () => {},
      getByLabel: label => label === "選擇人員"
        ? simpleLoc("", { value: selectedVal, extra: { selectOption: async v => { selectedVal = v; } } })
        : simpleLoc(""),
      locator: sel => {
        if (sel === "#main section.panel") return { filter: () => ({ first: () => staffPanel }) };
        return simpleLoc("人員資格與權限");
      },
      waitForFunction: async () => {},
      waitForResponse: async pred => {
        const listResp = fakeResponse("/api/v1/people/staff", { items: staffItems, policy: { version: "ux4-people-synthetic-v1" } });
        if (pred(listResp)) return listResp;
        const detResp = fakeResponse(
          `/api/v1/people/staff/${signerId}`,
          { staff: staffItems.find(s => s.staff_id === signerId) ?? staffItems[0], history },
          { etag: '"97"' },
        );
        if (pred(detResp)) return detResp;
        throw new Error("unexpected waitForResponse predicate");
      },
    };
    const ctx = makeR2Ctx("UC-19.entry", { page });
    await dispatchItem(ctx);
    return ctx;
  };

  const ok = await runCase();
  assert.equal(ok.notRun, null);
  assert.equal(ok.item.original_ids.staff_id, signerId);
  assert.equal(ok.item.original_ids.qualification_change_id, qualId);

  const noSigner = await runCase({ staffItems: [{ staff_id: cmsId, roles: ["cms_operator"], revision: 1, review_due_at: null }] });
  assert.ok(noSigner.notRun);

  await assert.rejects(() => runCase({ roleDueLine: "有效職務 marketing・複核期限 2027/1/26 下午7:44:32" }), /uc19_signer_roles_visible/);
  await assert.rejects(() => runCase({ roleDueLine: "有效職務 analyst、analyst_signer・複核期限 —" }), /uc19_review_due_visible/);
  await assert.rejects(() => runCase({ validUntilDd: "2099-01-01T00:00:00Z" }), /uc19_qual_valid_until/);
});

test("PR625-R2 dispatchItem UC-17.normal expands restricted evidence preview and rejects wrong preview / skips when empty", async () => {
  const caseId = "9f2cd348-896f-4cd3-a435-00367d5978a5";
  const paymentId = "7e6dc4a2-3a2d-40ef-bd1d-178b8b72e36b";
  const evId = "a63b877e-327e-59a0-9b86-965fd8af45eb";
  const runCase = async ({ previews = [{ asset_id: evId, text: "AML 合成作業證據" }], domPreview = "AML 合成作業證據" } = {}) => {
    const page = {
      getByLabel: () => simpleLoc(""),
      getByRole: (_r, opts) => ({
        waitFor: async () => {},
        click: async () => {},
        selectOption: async () => {},
        fill: async () => {},
        press: async () => {},
        innerText: async () => opts?.name ?? "",
        first: function () { return this; },
        count: async () => opts?.name === "送出覆核決定" ? 0 : 1,
      }),
      waitForFunction: async () => {},
      locator: sel => {
        if (sel === ".m04-case-row button") return simpleLoc(caseId);
        if (sel === "#main details") {
          return {
            filter: () => ({
              first: () => ({
                waitFor: async () => {},
                locator: s2 => s2 === "summary"
                  ? simpleLoc("受限證據引用（1）")
                  : {
                    filter: () => ({
                      first: () => ({
                        innerText: async () => `${evId}\n${domPreview}`,
                        waitFor: async () => {},
                        locator: () => simpleLoc(domPreview),
                      }),
                    }),
                  },
              }),
            }),
          };
        }
        return simpleLoc("uc17_edd_review");
      },
      waitForResponse: async pred => {
        const casesR = fakeResponse("/api/v1/aml/cases", { items: [{ id: caseId }] }, { role: "aml-officer" });
        const detR = fakeResponse(`/api/v1/aml/cases/${caseId}`, { id: caseId, version: 1 }, { role: "aml-officer", etag: '"1"' });
        const actR = fakeResponse(`/api/v1/aml/cases/${caseId}/actions`, { id: caseId, version: 2 }, { method: "POST", role: "aml-officer", etag: '"2"' });
        const refR = fakeResponse(`/api/v1/aml/cases/${caseId}`, {
          id: caseId, version: 2, restricted_evidence_ids: [evId], evidence_previews: previews,
        }, { role: "aml-officer", etag: '"2"' });
        for (const r of [casesR, actR, refR, detR]) {
          if (pred(r)) return r;
        }
        throw new Error("unexpected waitForResponse predicate");
      },
    };
    const ctx = makeR2Ctx("UC-17.normal", { records: { aml: { refer_last: paymentId } }, page });
    await dispatchItem(ctx);
    return ctx;
  };

  const ok = await runCase();
  assert.equal(ok.notRun, null);
  assert.equal(ok.item.original_ids.restricted_evidence_id, evId);

  const empty = await runCase({ previews: [] });
  assert.ok(empty.notRun);

  await assert.rejects(() => runCase({ domPreview: "WRONG_PREVIEW" }), /uc17_restricted_evidence_preview/);
});

test("PR625-R2 dispatchItem UC-21.return checks handoff role, timeline entries, and no resubmit button", async () => {
  const refundId = "8ad64bb5-7ca7-4d87-9771-2cafdbc25a27";
  const runCase = async ({ roleText = "財務覆核員", lookupText = "2026/12/27 · 財務作業員 · 查原筆：結果未知", handoffText = "2026/12/27 · 財務作業員 · 交接 財務覆核員", resubmitCount = 0 } = {}) => {
    const facts = {
      waitFor: async () => {},
      locator: sel => sel === "dt"
        ? { filter: opts => simpleLoc(opts?.hasText?.test("原物件 ID") ? refundId : roleText) }
        : simpleLoc(""),
    };
    const timeline = {
      waitFor: async () => {},
      locator: sel => sel === "summary" ? simpleLoc("查詢與交接紀錄（2 筆）") : {
        filter: opts => simpleLoc(opts?.hasText?.includes("查原筆") ? lookupText : handoffText),
      },
    };
    const detail = {
      locator: sel => {
        if (sel === ".recovery-facts") return facts;
        if (sel === "details") return { filter: () => ({ first: () => timeline }) };
        return simpleLoc("");
      },
      getByRole: () => simpleLoc("", { count: resubmitCount }),
    };
    const page = {
      locator: sel => sel === ".recovery-detail" ? detail : simpleLoc("", { count: 1 }),
      waitForResponse: async () => fakeResponse(`/api/v1/operations/recovery/${refundId}`, { id: refundId, version: 3 }, { role: "finance-checker", etag: '"3"' }),
      waitForFunction: async () => {},
    };
    const ctx = makeR2Ctx("UC-21.return", { records: { finance: { pending: refundId } }, page });
    await dispatchItem(ctx);
    return ctx;
  };

  const ok = await runCase();
  assert.equal(ok.item.original_ids.refund_id, refundId);
  await assert.rejects(() => runCase({ roleText: "待業務人員接手" }), /uc21_handoff_role/);
  await assert.rejects(() => runCase({ handoffText: "無交接" }), /uc21_handoff_timeline_entry/);
  await assert.rejects(() => runCase({ resubmitCount: 1 }), /uc21_return_no_resubmit/);
});

test("PR625-R2 dispatchItem UC-20.entry / UC-20.return / UC-20.recovered verify scope, owner, closure, and report", async () => {
  const planId = "472186de-e0ec-5455-84c8-7ade538ed02a";
  const scopeId = "9f230ffd-39be-4518-8199-ac3d606c64ce";
  const sampleId = "1db5ba06-f622-557f-a399-3ddff3548d56";
  const scopeSha = "71beac38e1f2c93b209f72d9c4122335b559cb564df252989db615ace5c9bac3";
  const reportSha = "211aad40e4d9e00881db3b9b58a155bb946a0bc7d476c117c45f1f6fa5876e84";

  // UC-20.entry
  const runEntry = async ({ sampleAggId = scopeId, domSha = scopeSha, domSampleSource = `內控例外 · ${scopeId} · recorded` } = {}) => {
    const plan = {
      id: planId, version: 4, scope_sha256: scopeSha,
      approval: { actor_id: "f0450806-07e0-5931-b40d-1fd3acd5d570", at: "2026-12-27T11:44:04Z", note: "合成範圍覆核" },
      scopes: [{ aggregate_type: "control_exception", aggregate_id: scopeId }],
      samples: [{ id: sampleId, source: { aggregate_type: "control_exception", aggregate_id: sampleAggId } }],
    };
    const page = {
      getByRole: () => simpleLoc("年度／專案稽核"),
      locator: sel => {
        if (sel === "#main p") {
          return {
            filter: opts => opts?.hasText === "範圍 SHA-256"
              ? simpleLoc(domSha)
              : simpleLoc(`核定 ${plan.approval.at} · ${plan.approval.actor_id} · ${plan.approval.note}`),
          };
        }
        if (sel === "#main ul li") return simpleLoc(scopeId);
        if (sel === `#audit-sample-${sampleId}`) {
          return {
            locator: s2 => s2 === "dt"
              ? { filter: () => simpleLoc(domSampleSource) }
              : simpleLoc(""),
            getByRole: (_r, opts) => ({
        waitFor: async () => {},
        click: async () => {},
        selectOption: async () => {},
        fill: async () => {},
        press: async () => {},
        innerText: async () => opts?.name ?? "",
        first: function () { return this; },
        count: async () => opts?.name === "送出覆核決定" ? 0 : 1,
      }),
            waitFor: async () => {},
          };
        }
        return simpleLoc("年度／專案稽核");
      },
      waitForFunction: async () => {},
      waitForResponse: async pred => {
        const pR = fakeResponse(`/api/v1/audit/plans/${planId}`, plan, { role: "internal-auditor" });
        if (pred(pR)) return pR;
        return fakeResponse(`/api/v1/audit/plans/${planId}/samples/${sampleId}/evidence`, { aggregate_type: "control_exception", aggregate_id: sampleAggId }, { role: "internal-auditor" });
      },
    };
    const ctx = makeR2Ctx("UC-20.entry", { records: { audit: { plan_id: planId } }, page });
    await dispatchItem(ctx);
    return ctx;
  };
  const okEntry = await runEntry();
  assert.equal(okEntry.item.original_ids.scope_sha256, scopeSha);
  await assert.rejects(() => runEntry({ sampleAggId: "outside-scope-id" }), /outside approved scope/);
  await assert.rejects(() => runEntry({ domSha: "0".repeat(64) }), /uc20_scope_sha256/);

  // UC-20.return
  const runReturn = async ({ ownerText = "責任人 財會改善責任人" } = {}) => {
    const fid = "96d11e09-9044-5255-ae81-1cbcb31837e9";
    const page = {
      getByRole: () => simpleLoc("年度／專案稽核"),
      locator: sel => {
        if (sel === `#audit-finding-${fid}`) {
          return simpleLoc(ownerText, { open: true });
        }
        if (sel === "#main") return { getByText: s => simpleLoc(String(s).includes("UX4") ? "UX4 合成缺失項目 · 中 · 退回補正" : "年度／專案稽核") };
        return simpleLoc("年度／專案稽核");
      },
      waitForFunction: async () => {},
      waitForResponse: async pred => {
        const revR = fakeResponse(`/api/v1/audit/plans/${planId}/findings/${fid}/review`, { id: planId, version: 8, findings: [{ id: fid }] }, { method: "POST", role: "audit-reviewer", etag: '"8"' });
        if (pred(revR)) return revR;
        return fakeResponse(`/api/v1/audit/plans/${planId}`, { id: planId, version: 7, findings: [{ id: fid }] }, { role: "audit-reviewer", etag: '"7"' });
      },
    };
    const ctx = makeR2Ctx("UC-20.return", { records: { audit: { plan_id: planId } }, runState: { auditFindingId: fid }, page });
    await dispatchItem(ctx);
  };
  await runReturn();
  await assert.rejects(() => runReturn({ ownerText: "責任人 未知" }), /uc20_finding_owner/);

  // UC-20.recovered
  const runRecovered = async ({ findingText = "UX4 合成缺失項目 · 中 · 已結案", statusText = "專案 · 報告已留存 · 制度狀態 TBD" } = {}) => {
    const fid = "96d11e09-9044-5255-ae81-1cbcb31837e9";
    const page = {
      getByRole: () => simpleLoc("年度／專案稽核"),
      locator: sel => {
        if (sel === "#main") return { getByText: s => simpleLoc(String(s).includes("UX4") ? findingText : "年度／專案稽核") };
        if (sel === "#main .audit-workspace section.panel p") return simpleLoc(statusText);
        if (sel === "#main p") return simpleLoc(reportSha);
        return simpleLoc("年度／專案稽核");
      },
      waitForFunction: async () => {},
      waitForResponse: async pred => {
        const r1 = fakeResponse("/api/v1/audit/workspace", { assignments: [{ id: fid, version: 8 }] }, { role: "audit-finance-owner" });
        const r2 = fakeResponse(`/api/v1/audit/plans/${planId}/findings/${fid}/remediation`, { finding: { id: fid, version: 9 } }, { method: "POST", role: "audit-finance-owner", etag: '"9"' });
        const r3 = fakeResponse(`/api/v1/audit/plans/${planId}/findings/${fid}/review`, { id: planId, version: 10 }, { method: "POST", role: "audit-reviewer", etag: '"10"' });
        const r4 = fakeResponse(`/api/v1/audit/plans/${planId}/reports`, { id: planId, version: 11, report: { report_sha256: reportSha }, evidence_pack: { sha256: "e".repeat(64) } }, { method: "POST", role: "internal-auditor", status: 201, etag: '"11"' });
        const r5 = fakeResponse(`/api/v1/audit/plans/${planId}`, { id: planId, version: 10 }, { role: "audit-reviewer" });
        for (const r of [r2, r3, r4, r1, r5]) if (pred(r)) return r;
        throw new Error("unexpected waitForResponse predicate");
      },
    };
    const ctx = makeR2Ctx("UC-20.recovered", { records: { audit: { plan_id: planId } }, runState: { auditFindingId: fid }, page });
    await dispatchItem(ctx);
  };
  await runRecovered();
  await assert.rejects(() => runRecovered({ findingText: "UX4 合成缺失項目 · 中 · 退回補正" }), /uc20_finding_closed/);
  await assert.rejects(() => runRecovered({ statusText: "專案 · 證據已封存 · 制度狀態 TBD" }), /uc20_plan_report_issued/);
});

test("PR625-R2 dispatchItem F10, F15, and UC-16.recovered verify business outcomes", async () => {
  const appId = "dac65c28-434c-4edc-bb69-a6f30aaece1e";
  const newAppId = "423c3c6f-8099-4280-87bd-25c2492b7ddb";
  const rejAppId = "533c3c6f-8099-4280-87bd-25c2492b7ddc";
  const stdContract = "6c9e825e-27c1-4427-98bf-eeec577f2da9";
  const upgContract = "6530cd5f-f8b6-489e-a1c6-896968ee425e";

  const runF10 = async ({
    total = "2400.00 TWD",
    models = ["MODEL-SYN-01 · 上架 v1", "model-b · 上架 v1"],
    contractLabel = "已生效",
    syncText = `已收到合成回執 synthetic-legendflow:${appId} · 2026Z`,
    rejectedId = rejAppId,
    rejectedStatus = "拒絕",
    origStatus = "effective",
    origTerminated = "未終止",
  } = {}) => {
    const main = {
      waitFor: async () => {},
      innerText: async () => `${appId} ${total}`,
      getByText: s => simpleLoc(s),
      locator: sel => {
        if (sel === "ul[aria-label='申辦的模型'] li") return { allInnerTexts: async () => models };
        if (sel === "dt") {
          return {
            filter: opts => {
              const rx = opts?.hasText;
              if (rx.test("方案成交總額")) return simpleLoc(total);
              if (rx.test("契約生效")) return { locator: () => ({ locator: () => simpleLoc(contractLabel, { attrs: { href: `#/contracts/${upgContract}` } }) }) };
              if (rx.test("LegendFlow 同步")) return simpleLoc(syncText);
              if (rx.test("原契約")) return simpleLoc(stdContract);
              if (rx.test("申辦狀態")) return simpleLoc(rejectedStatus);
              if (rx.test("終止時間")) return simpleLoc(origTerminated);
              return simpleLoc("訂閱進度");
            },
          };
        }
        return simpleLoc("訂閱進度");
      },
    };
    const page = {
      locator: sel => {
        if (sel === "#main") return main;
        if (sel === "#main dt") {
          return {
            filter: opts => {
              const rx = opts?.hasText;
              if (rx.test("狀態")) return simpleLoc(origStatus);
              return simpleLoc(rejectedStatus);
            },
          };
        }
        if (sel === "#main dl") {
          return {
            locator: () => ({
              filter: opts => simpleLoc(opts?.hasText?.test("終止時間") ? origTerminated : origStatus),
            }),
          };
        }
        if (sel === "#preceding-contract-error[role='alert']") return simpleLoc("原契約 ID 請填寫有效的 UUID（8-4-4-4-12 碼），非升級申辦請留空。");
        if (sel === "fieldset input[type='text'], fieldset input:not([type])") return simpleLoc("", { value: "bad-contract" });
        return simpleLoc("訂閱進度");
      },
      getByRole: (_r, opts) => ({
        waitFor: async () => {},
        click: async () => {},
        selectOption: async () => {},
        fill: async () => {},
        press: async () => {},
        innerText: async () => opts?.name ?? "",
        first: function () { return this; },
        count: async () => opts?.name === "送出覆核決定" ? 0 : 1,
      }),
      waitForURL: async () => {},
      waitForFunction: async () => {},
      waitForResponse: (() => {
        let appPostCalls = 0;
        return async pred => {
          const responses = [
            fakeResponse("/api/v1/member/portfolio-matching", { candidates: [] }, { role: "member-a", etag: '"10"' }),
            fakeResponse("/api/v1/member/portfolio-matching/selection", { handoff_id: "f15e7d76-a382-47ef-97bf-7c85201acdcb" }, { method: "POST", role: "member-a", status: 200 }),
            fakeResponse(`/api/v1/applications/${newAppId}/withdrawal`, { version: 2 }, { method: "POST", role: "member-a", status: 200, etag: '"2"' }),
            fakeResponse(`/api/v1/subscriptions/applications/${appId}`, {
              contract_id: upgContract,
              portfolios: [{ portfolio_ref: "MODEL-SYN-01" }, { portfolio_ref: "model-b" }],
            }, { role: "member-a" }),
            fakeResponse(`/api/v1/subscriptions/applications/${rejectedId}`, {
              application_version: 3,
              preceding_contract_id: stdContract,
              company_acceptance: "rejected",
            }, { role: "member-a" }),
            fakeResponse(`/api/v1/contracts/${stdContract}`, { version: 4, state: origStatus }, { role: "contract-operator", etag: '"4"' }),
          ];
          const app422 = fakeResponse("/api/v1/subscriptions/applications", { application_id: newAppId }, { method: "POST", role: "member-a", status: 422 });
          const app201 = fakeResponse("/api/v1/subscriptions/applications", { application_id: newAppId, version: 1 }, { method: "POST", role: "member-a", status: 201, etag: '"1"' });
          const appResp = appPostCalls === 0 ? app422 : app201;
          if (pred(appResp)) {
            appPostCalls += 1;
            return appResp;
          }
          for (const r of responses) if (pred(r)) return r;
          throw new Error("unexpected waitForResponse predicate");
        };
      })(),
    };
    const ctx = makeR2Ctx("F10", { records: { standard: { contract_id: stdContract }, upgrade: { application_id: appId, rejected: rejectedId } }, page });
    await dispatchItem(ctx);
    return ctx;
  };
  await runF10();
  await assert.rejects(() => runF10({ total: "9999.00 TWD" }), /F10_total_amount/);
  await assert.rejects(() => runF10({ contractLabel: "尚未生效" }), /F10_contract_effective/);
  await assert.rejects(() => runF10({ syncText: `失敗 synthetic-legendflow:${appId}` }), /F10_legendflow_sync/);
  await assert.rejects(() => runF10({ models: ["MODEL-SYN-01 · 上架 v1"] }), /F10_models_count/);
  await assert.rejects(() => runF10({ rejectedId: "" }), /missing upgrade\.rejected/);
  await assert.rejects(() => runF10({ rejectedStatus: "已核准" }), /F10_rejected_status/);
  await assert.rejects(() => runF10({ origStatus: "terminated" }), /F10_original_contract_effective/);
  await assert.rejects(() => runF10({ origTerminated: "2026-12-27" }), /F10_original_not_terminated/);

  // F15 & UC-16.recovered
  const refundId = "a5b43aa7-93cc-43fe-a170-bfb2f5b5afba";
  const pendingId = "8ad64bb5-7ca7-4d87-9771-2cafdbc25a27";
  const makerId = "11111111-2222-4333-8444-555555555501";
  const approverId = "11111111-2222-4333-8444-555555555502";
  const journalId = "e77a274e-a383-49e7-92a5-78631f24c041";
  const receiptId = "96f30625-34cd-5711-b59a-d77c314ff59b";
  const paymentId = "7e6dc4a2-3a2d-40ef-bd1d-178b8b72e36b";
  const lineId = "6afca648-aa8e-48f8-afa5-9784484ab91b";
  const recId = "b409b00b-0439-480a-b3fe-9d074b66fd95";
  const mkRefundPage = (stateLabel, { pendingMaker = makerId, pendingApprover = approverId, approveBtnCount = 0, omitPending = false } = {}) => ({
    getByLabel: () => simpleLoc("", { value: "" }),
    getByRole: (_r, opts) => ({
      waitFor: async () => {},
      click: async () => {},
      count: async () => opts?.name === "送出覆核決定" ? approveBtnCount : 0,
    }),
    waitForFunction: async () => {},
    locator: sel => {
      if (sel === "#main dl") {
        return {
          first: () => ({
            locator: () => ({
              filter: opts => simpleLoc(opts?.hasText?.test("製作／核准人") ? `${pendingMaker} ／ ${pendingApprover}` : stateLabel),
            }),
          }),
        };
      }
      if (sel === "section[aria-label='退款試算結果']") return simpleLoc("退款 100 TWD · 可退餘額 36000 TWD");
      return simpleLoc(`退款工作佇列 依原發票試算退款 ${journalId} ${receiptId}`);
    },
    waitForResponse: async pred => {
      const r1 = fakeResponse(`/api/v1/finance/payments/${paymentId}/trace`, {
        payment_id: paymentId, invoice: { version: 1, lines: [{ invoice_line_id: lineId }] }, recognitions: [{ recognition_id: recId }],
      }, { role: "finance-operator" });
      const r2 = fakeResponse("/api/v1/finance/refunds/preview", {
        original_payment_id: paymentId,
        requested_amount: { amount: "100", currency: "TWD" },
        allocations: [{ invoice_line_ref: lineId, recognition_id: recId, earned_reversal_amount: { amount: "100", currency: "TWD" } }],
        preview_sha256: "e".repeat(64),
      }, { method: "POST", role: "finance-operator" });
      const r3 = fakeResponse(`/api/v1/finance/refunds/${refundId}/impact`, { refund: { version: 5, state: "accounting_adjusted" } }, { role: "finance-operator" });
      const r4 = fakeResponse(`/api/v1/finance/refunds/${pendingId}/impact`, {
        refund: omitPending ? null : { id: pendingId, version: 3, prepared_by: pendingMaker, approved_by: pendingApprover },
      }, { role: "finance-operator" });
      for (const r of [r1, r2, r3, r4]) if (pred(r)) return r;
      throw new Error("unexpected waitForResponse predicate");
    },
  });
  const records = {
    standard: { payment_id: paymentId, invoice_line_id: lineId },
    finance: { refund_id: refundId, pending: pendingId, request_evidence: "63feaa2a-e39d-57fb-92bf-5d528398c00c", recognition: recId, journal: journalId, receipt: receiptId },
  };
  await dispatchItem(makeR2Ctx("F15", { records, page: mkRefundPage("外部成功，已調帳") }));
  await assert.rejects(() => dispatchItem(makeR2Ctx("F15", { records, page: mkRefundPage("外部失敗") })), /F15_confirmed_state/);
  await assert.rejects(() => dispatchItem(makeR2Ctx("F15", { records, page: mkRefundPage("外部成功，已調帳", { omitPending: true }) })), /distinct maker\/approver/);
  await assert.rejects(() => dispatchItem(makeR2Ctx("F15", { records, page: mkRefundPage("外部成功，已調帳", { pendingApprover: makerId }) })), /distinct maker\/approver/);
  await assert.rejects(() => dispatchItem(makeR2Ctx("F15", { records, page: mkRefundPage("外部成功，已調帳", { approveBtnCount: 1 }) })), /F15_pending_maker_cannot_approve/);
  await dispatchItem(makeR2Ctx("UC-16.recovered", { records, page: mkRefundPage("外部成功，已調帳") }));
  await assert.rejects(() => dispatchItem(makeR2Ctx("UC-16.recovered", { records, page: mkRefundPage("外部失敗") })), /uc16_confirmed_state/);
});

test("PR625-R3 A2 F18 verifies owner cannot close and remediation/close actors differ", async () => {
  const planId = "10101010-1010-4010-8010-101010101010";
  const sampleId = "20202020-2020-4020-8020-202020202020";
  const paperId = "30303030-3030-4030-8030-303030303030";
  const findingId = "40404040-4040-4040-8040-404040404040";
  const remActor = "50505050-5050-4050-8050-505050505001";
  const closeActor = "50505050-5050-4050-8050-505050505002";
  const evId = "60606060-6060-4060-8060-606060606060";
  const packSha = "a".repeat(64);
  const reportSha = "b".repeat(64);

  const runF18 = async ({ ownerCloseBtn = 0, sameActor = false, ownerSummary = "UX4 合成缺失項目 · 已結案" } = {}) => {
    const closeId = sameActor ? remActor : closeActor;
    const planData = {
      id: planId,
      version: 8,
      samples: [{ id: sampleId }],
      workpapers: [{ id: paperId, title: "UX4 合成查核底稿" }],
      evidence_pack: { sha256: packSha },
      report: { report_sha256: reportSha, evidence_pack_sha256: packSha },
      findings: [{
        id: findingId,
        title: "UX4 合成缺失項目",
        state: "closed",
        submissions: [{ at: "2026-12-27T00:00:00Z", actor_id: remActor, summary: "已補正" }],
        reviews: [{ decision: "close", at: "2026-12-27T00:01:00Z", actor_id: closeId, note: "同意結案" }],
      }],
    };
    const remTxt = `補正 2026-12-27T00:00:00Z · ${remActor} · 已補正`;
    const closeTxt = `複查結案 · 2026-12-27T00:01:00Z · ${closeId} · 同意結案`;
    const page = {
      waitForFunction: async () => {},
      getByRole: (_r, opts) => ({
        waitFor: async () => {},
        click: async () => {},
        count: async () => opts?.name === "提交獨立複查" ? ownerCloseBtn : 0,
      }),
      locator: sel => {
        if (sel === "#audit-sample-" + sampleId) {
          return {
            locator: () => simpleLoc(""),
            getByRole: (_r, opts) => ({
        waitFor: async () => {},
        click: async () => {},
        selectOption: async () => {},
        fill: async () => {},
        press: async () => {},
        innerText: async () => opts?.name ?? "",
        first: function () { return this; },
        count: async () => opts?.name === "送出覆核決定" ? 0 : 1,
      }),
            waitFor: async () => {},
            innerText: async () => evId,
          };
        }
        if (sel === `#audit-paper-${paperId} summary`) return { first: () => simpleLoc("UX4 合成查核底稿") };
        if (sel === `#audit-finding-${findingId}`) {
          return {
            waitFor: async () => {},
            evaluate: async () => true,
            locator: s => {
              if (s === "p") {
                return {
                  filter: opts => ({
                    last: () => simpleLoc(opts?.hasText?.test("補正 ") ? remTxt : closeTxt),
                  }),
                };
              }
              return simpleLoc("");
            },
          };
        }
        if (sel === "section[aria-label='我的缺失改善'] details") {
          return {
            filter: () => ({
              first: () => ({
                waitFor: async () => {},
                locator: () => simpleLoc(ownerSummary),
              }),
            }),
          };
        }
        if (sel === "#main .audit-workspace ul button[aria-pressed]") return { first: () => simpleLoc("") };
        return simpleLoc(`年度／專案稽核 ${packSha} ${reportSha} ${evId}`);
      },
      waitForResponse: async pred => {
        const r1 = fakeResponse(`/api/v1/audit/plans/${planId}`, planData, { role: "internal-auditor" });
        const r2 = fakeResponse(`/api/v1/audit/plans/${planId}/samples/${sampleId}/evidence`, { id: evId }, { role: "internal-auditor" });
        const r3 = fakeResponse(`/api/v1/audit/plans/${planId}`, planData, { role: "audit-reviewer" });
        const r4 = fakeResponse("/api/v1/audit/workspace", { plans: [], assignments: [{ id: findingId }] }, { role: "audit-finance-owner" });
        for (const r of [r1, r2, r3, r4]) if (pred(r)) return r;
        throw new Error("unexpected F18 response");
      },
    };
    const ctx = makeR2Ctx("F18", { records: { audit: { plan_id: planId } }, page });
    await dispatchItem(ctx);
    return ctx;
  };
  const ok = await runF18();
  assert.equal(ok.item.original_ids.remediation_actor_id, remActor);
  assert.equal(ok.item.original_ids.close_reviewer_actor_id, closeActor);
  await assert.rejects(() => runF18({ sameActor: true }), /distinct remediation and close reviewer/);
  await assert.rejects(() => runF18({ ownerCloseBtn: 1 }), /F18_owner_cannot_close/);
  await assert.rejects(() => runF18({ ownerSummary: "UX4 合成缺失項目 · 退回補正" }), /F18_owner_sees_closed_finding/);
});

test("PR625-R3 B5 UC-16.normal verifies pending 500 TWD summary, allocation row, and distinct actors", async () => {
  const pendingId = "70707070-7070-4070-8070-707070707070";
  const paymentId = "71717171-7171-4071-8071-717171717171";
  const lineId = "72727272-7272-4072-8072-727272727272";
  const recId = "73737373-7373-4073-8073-737373737373";
  const makerId = "74747474-7474-4074-8074-747474747401";
  const approverId = "74747474-7474-4074-8074-747474747402";
  const evId = "75757575-7575-4075-8075-757575757575";

  const runUc16Normal = async ({ amt = "500", allocText = `${lineId} ${recId} 0 TWD 500 TWD 0 TWD`, sameActor = false, omitAlloc = false } = {}) => {
    const appBy = sameActor ? makerId : approverId;
    let roleIdx = 0;
    const refund = {
      id: pendingId,
      version: 1,
      original_payment_id: paymentId,
      prepared_by: makerId,
      approved_by: null,
      requested_amount: { amount: amt, currency: "TWD" },
      allocations: omitAlloc ? [] : [{ invoice_line_ref: lineId, recognition_id: recId }],
    };
    const page = {
      waitForFunction: async () => {},
      getByRole: (_r, opts) => ({
        waitFor: async () => {},
        click: async () => {},
        selectOption: async () => {},
        fill: async () => {},
        press: async () => {},
        innerText: async () => opts?.name ?? "",
        first: function () { return this; },
        count: async () => opts?.name === "送出覆核決定" ? 0 : 1,
      }),
      locator: sel => {
        if (sel === "#main dl") {
          return {
            first: () => ({
              locator: () => ({
                filter: opts => {
                  const rx = opts?.hasText;
                  if (rx.test("申請／核准金額")) return simpleLoc(`${amt} TWD ／ —`);
                  if (rx.test("製作／核准人")) return simpleLoc(roleIdx === 0 ? `${makerId} ／ 待核准` : `${makerId} ／ ${appBy}`);
                  if (rx.test("原付款")) return simpleLoc(paymentId);
                  return simpleLoc("已核准，待送出");
                },
              }),
            }),
          };
        }
        if (sel === "#main dt") return { filter: () => ({ locator: () => simpleLoc("已核准，待送出") }) };
        if (sel === "table.m14-table-scroll") {
          return { filter: () => ({ locator: () => ({ first: () => simpleLoc(allocText) }) }) };
        }
        if (sel === "select[name='decision']") return { selectOption: async () => {} };
        if (sel === "input[name='reason']" || sel === "input[name='evidence']") return { fill: async () => {} };
        return simpleLoc("");
      },
      waitForResponse: async pred => {
        const before = fakeResponse(`/api/v1/finance/refunds/${pendingId}/impact`, { refund }, { role: "finance-operator" });
        const approved = fakeResponse(`/api/v1/finance/refunds/${pendingId}/approval`, { ...refund, version: 2, approved_by: appBy }, { method: "POST", role: "finance-checker", etag: '"2"' });
        const reloaded = fakeResponse(`/api/v1/finance/refunds/${pendingId}/impact`, { refund: { ...refund, version: 2, approved_by: appBy } }, { role: "finance-checker" });
        if (pred(before)) return before;
        if (pred(approved)) return approved;
        if (pred(reloaded)) return reloaded;
        throw new Error("unexpected UC-16.normal response");
      },
    };
    const ctx = makeR2Ctx("UC-16.normal", {
      records: { standard: { payment_id: paymentId }, finance: { pending: pendingId, review_evidence: evId } },
      page,
    });
    const origVisit = ctx.visit;
    ctx.visit = async (role, path) => { roleIdx = role === "finance-checker" ? 1 : 0; return origVisit(role, path); };
    await dispatchItem(ctx);
    return ctx;
  };
  const ok = await runUc16Normal();
  assert.equal(ok.item.original_ids.prepared_by, makerId);
  assert.equal(ok.item.original_ids.approved_by, approverId);
  await assert.rejects(() => runUc16Normal({ amt: "999" }), /expected 500 TWD/);
  await assert.rejects(() => runUc16Normal({ omitAlloc: true }), /missing allocation/);
  await assert.rejects(() => runUc16Normal({ allocText: "other-row 100 TWD" }), /uc16_pending_allocation_row/);
  await assert.rejects(() => runUc16Normal({ sameActor: true }), /distinct approved_by/);
});

test("PR625-R3 B8 F02 verifies quarantined and pending_product labels before review", async () => {
  const cat1 = "80808080-8080-4080-8080-808080808001";
  const cat2 = "80808080-8080-4080-8080-808080808002";
  const sha1 = "1".repeat(64);
  const sha2 = "2".repeat(64);
  const runF02 = async ({ qLabel = "來源／績效隔離", pLabel = "待產品核對", pListing = "尚未上架" } = {}) => {
    let cur = {
      id: cat2, snapshot_version: 2, listing_state: "pending_product", version: 1,
      source_snapshot_sha256: sha2, description_version: "d2", risk_disclosure_version: "r2",
      risk_level: "moderate", published_listing_version: null, reviews: [],
    };
    const prior = {
      id: cat1, snapshot_version: 1, listing_state: "quarantined", version: 1,
      source_snapshot_sha256: sha1, description_version: "d1", risk_disclosure_version: "r1",
      risk_level: "moderate", published_listing_version: null, reviews: [],
    };
    const stateMap = { "產品核對完成": ["pending_research", "待研究核對"], "研究核對完成": ["pending_compliance", "待法遵核准"], "法遵核准上架": ["approved", "已核准上架"], "暫停上架": ["paused", "已暫停"] };
    let lastState = ["待產品核對", "尚未上架"];
    const page = {
      once: () => {},
      waitForFunction: async () => {},
      locator: sel => {
        if (sel === "#portfolio-catalog-title") return simpleLoc("模型 Portfolio Catalog");
        if (sel === ".catalog-workbench tbody tr") {
          return {
            filter: opts => {
              const isV1 = opts?.hasText?.test("快照 v1");
              return {
                getByRole: (_r, ropts) => ({
                  count: async () => 0,
                  click: async () => {
                    const [st, lbl] = stateMap[ropts.name];
                    cur = { ...cur, version: cur.version + 1, listing_state: st, published_listing_version: st === "approved" ? 2 : null, reviews: [{ evidence_ref: "ev-" + st }] };
                    lastState = [lbl, st === "approved" ? "v2" : "尚未上架"];
                  },
                }),
                locator: s => {
                  if (s === "strong") return simpleLoc(isV1 ? qLabel : (cur.version === 1 ? pLabel : lastState[0]));
                  if (s === "td") return { nth: () => simpleLoc(cur.version === 1 ? pListing : lastState[1]) };
                  return {
                    locator: () => ({
                      locator: s2 => {
                        if (s2 === "code") return simpleLoc(isV1 ? sha1 : sha2);
                        if (s2 === "dt") {
                          return {
                            filter: fopts => ({
                              waitFor: async () => {},
                              locator: () => simpleLoc(String(fopts?.hasText).includes("說明") ? (isV1 ? "d1・r1" : "d2・r2") : "中・1"),
                            }),
                          };
                        }
                        return simpleLoc("");
                      },
                    }),
                  };
                },
              };
            },
          };
        }
        return simpleLoc("");
      },
      waitForResponse: async pred => {
        const listRes = {
          request: () => ({ method: () => "GET", headers: () => ({ authorization: "Bearer synthetic-research-supervisor" }) }),
          url: () => "http://127.0.0.1:8000/api/v1/catalog/portfolios",
          status: () => 200,
          headers: () => ({}),
          json: async () => ({ items: [prior, cur] }),
        };
        const revRes = fakeResponse(`/api/v1/catalog/portfolios/${cat2}/reviews`, { ok: true }, { method: "POST", status: 200 });
        if (pred(listRes)) return listRes;
        if (pred(revRes)) return revRes;
        throw new Error("unexpected F02 response");
      },
    };
    const ctx = makeR2Ctx("F02", { records: { catalog: [{ id: cat1 }, { id: cat2 }] }, page });
    await dispatchItem(ctx);
  };
  await runF02();
  await assert.rejects(() => runF02({ qLabel: "正常" }), /F02_quarantined_state/);
  await assert.rejects(() => runF02({ pLabel: "已核准上架" }), /F02_pending_product/);
  await assert.rejects(() => runF02({ pListing: "v2" }), /F02_listing_pending_product/);
});

test("PR625-R3 C UC-21.entry and F12 negative checks fail on unauthorized visibility", async () => {
  const unknownDel = "90909090-9090-4090-8090-909090909090";
  const runUc21 = async ({ items = [{ work_item_id: `delivery:${unknownDel}`, workspace: "發布與交付" }], memberStatus = 403, memberItemsCount = 0 } = {}) => {
    let curRole = "delivery-operator";
    let workCalls = 0;
    const page = {
      waitForFunction: async () => {},
      getByRole: (_r, opts) => ({
        waitFor: async () => {},
        click: async () => {},
        selectOption: async () => {},
        fill: async () => {},
        press: async () => {},
        innerText: async () => opts?.name ?? "",
        first: function () { return this; },
        count: async () => opts?.name === "送出覆核決定" ? 0 : 1,
      }),
      locator: sel => {
        if (sel === ".work-item") return { count: async () => curRole === "member-a" ? memberItemsCount : 0, filter: () => ({ count: async () => 0 }) };
        if (sel === "#main .worklist-state h3") return simpleLoc(memberStatus === 403 ? "沒有工作台權限" : "我的工作");
        if (sel === `[id="delivery:${unknownDel}"]`) return { getByRole: () => simpleLoc("") };
        if (sel === "main.m09-stack header.m09-panel") return { filter: () => simpleLoc(`交付 ${unknownDel} 目前狀態：unknown`) };
        return simpleLoc("確認訊號交付結果");
      },
      waitForResponse: async pred => {
        const w1 = fakeResponse("/api/v1/work-items", { items }, { role: "delivery-operator" });
        const d1 = fakeResponse("/api/v1/deliveries", { items: [{ id: unknownDel, state: "unknown", version: 1 }] }, { role: "delivery-operator" });
        const w2 = fakeResponse("/api/v1/work-items", { code: "FORBIDDEN" }, { role: "member-a", status: memberStatus });
        if (pred(w1)) {
          workCalls += 1;
          return workCalls === 1 ? w1 : w2;
        }
        if (pred(d1)) return d1;
        throw new Error("unexpected UC-21.entry response");
      },
    };
    const ctx = makeR2Ctx("UC-21.entry", { records: { recovery: { unknown: [unknownDel] } }, page });
    const origVisit = ctx.visit;
    ctx.visit = async (role, path) => { curRole = role; return origVisit(role, path); };
    await dispatchItem(ctx);
  };
  await runUc21();
  await assert.rejects(() => runUc21({ items: [{ work_item_id: "refund:123", workspace: "退款覆核" }] }), /發布與交付/);
  await assert.rejects(() => runUc21({ memberStatus: 200 }), /GET \/api\/v1\/work-items/);
  await assert.rejects(() => runUc21({ memberItemsCount: 1 }), /uc21_unauthorized_zero_work_items/);

  const privContract = "91919191-9191-4091-8091-919191919191";
  const runF12 = async ({ memberAItems = [], memberAText = "目前沒有可檢視的親帶契約", bBtnCount = 0 } = {}) => {
    let curRole = "member-portfolio-advisor";
    const page = {
      waitForFunction: async () => {},
      getByRole: () => simpleLoc("撤回資料授權"),
      locator: sel => {
        if (sel === `button[data-contract="${privContract}"]`) return { click: async () => {}, count: async () => curRole === "member-a" ? bBtnCount : 1 };
        if (sel === "details") return { filter: () => ({ first: () => ({ locator: () => simpleLoc(""), waitFor: async () => {}, innerText: async () => "版本 1" }) }) };
        return simpleLoc(curRole === "member-a" ? memberAText : `${privContract} PORTFOLIO-1 執行狀態未知`);
      },
      waitForResponse: async pred => {
        const adv = fakeResponse(`/api/v1/member-portfolio-workspaces/${privContract}`, { version: 2, authorization: { version: 1 } }, { role: "member-portfolio-advisor" });
        const mb = fakeResponse(`/api/v1/member-portfolio-workspaces/${privContract}`, { version: 2, authorization: { version: 1 } }, { role: "member-b" });
        const ma = fakeResponse("/api/v1/member-portfolio-workspaces", { items: memberAItems }, { role: "member-a" });
        for (const r of [adv, mb, ma]) if (pred(r)) return r;
        throw new Error("unexpected F12 response");
      },
    };
    const ctx = makeR2Ctx("F12", { records: { private: { contract: privContract, portfolio: "PORTFOLIO-1" } }, page });
    const origVisit = ctx.visit;
    ctx.visit = async (role, path) => { curRole = role; return origVisit(role, path); };
    await dispatchItem(ctx);
  };
  await runF12();
  await assert.rejects(() => runF12({ memberAItems: [{ contract_id: privContract }] }), /empty workspace list/);
  await assert.rejects(() => runF12({ memberAText: privContract }), /F12_member_a_isolated/);
  await assert.rejects(() => runF12({ bBtnCount: 1 }), /F12_member_a_no_b_contract/);
});

test("PR625-R3 B6 KPIs and A4 F21 fail when bound sources, unavailable label, or midnight periods are wrong", async () => {
  const refundId = "92929292-9292-4092-8092-929292929201";
  const importId = "92929292-9292-4092-8092-929292929202";
  const receiptId = "92929292-9292-4092-8092-929292929203";
  const receiptEventId = "92929292-9292-4092-8092-929292929204";
  const pubId = "92929292-9292-4092-8092-929292929205";
  const delId = "92929292-9292-4092-8092-929292929206";
  const otherDelId = "92929292-9292-4092-8092-929292929207";
  const unkDelId = "92929292-9292-4092-8092-929292929208";
  const asOf = "2026-12-27T08:00:00+08:00";
  const p = { start: "2026-12-25", end: "2026-12-29", timezone: "Asia/Taipei", as_of: asOf };
  const tzClock = new Intl.DateTimeFormat("zh-TW", { timeZone: "Asia/Taipei", dateStyle: "short", timeStyle: "medium" }).format(new Date(asOf));

  const runKpiTest = async (itemId, { metricId, title, unit, source, denomLabel, srcModule, srcResource, srcId, link = null, dupReceipt = false, unavailLabel = "不可計算", beforeTotal = "1200", afterTotal = "108000", omitSource = false } = {}) => {
    const isF21 = itemId === "F21";
    const isUnavailCheck = isF21;
    const fmtVal = unit === "ratio" ? "100%" : unit === "minutes" ? "1 分鐘" : "1 元";
    const srcItems = omitSource ? [{ module: "M14", resource: "other", id: "other-1", at: asOf, version: "v1" }] : [
      ...(metricId === "valid_delivery_rate" ? [
        { module: "M08", resource: "audience_recipient", id: "ar-1", at: asOf, version: "v1" },
        { module: "M02", resource: "delivery_entitlement_check", id: "ec-1", at: asOf, version: "v1" },
        { module: "M09", resource: "delivery", id: delId, at: asOf, version: "v1", link: "/deliveries" },
        { module: "M09", resource: "delivery_attempt", id: "da-1", at: asOf, version: "v1" },
      ] : []),
      { module: srcModule, resource: srcResource, id: srcId, at: asOf, version: "v1", ...(link ? { link } : {}) },
    ];
    const recordsList = [
      { id: "r-1", at: asOf, state: "observed", numerator: "1", denominator: "1", group: null, sources: srcItems },
      ...(metricId === "valid_delivery_rate" ? [
        { id: "r-2", at: asOf, state: "pending", numerator: "0", denominator: "1", group: null, sources: [{ module: "M09", resource: "delivery", id: otherDelId, at: asOf, version: "v1" }] },
        { id: "r-3", at: asOf, state: "pending", numerator: "0", denominator: "1", group: null, sources: [{ module: "M09", resource: "delivery", id: unkDelId, at: asOf, version: "v1" }] },
      ] : []),
    ];
    const metricObj = {
      id: metricId, title, unit, source, denominator_label: denomLabel, source_version: "sv1",
      can_drill: true, state: metricId === "valid_delivery_rate" ? "partial" : "complete",
      value: metricId === "valid_delivery_rate" ? "0.333333" : "1",
      numerator: "1", denominator: metricId === "valid_delivery_rate" ? "3" : "1",
      observations: recordsList.length, pending: metricId === "valid_delivery_rate" ? 2 : 0,
      gaps: [], groups: [],
    };
    const unavailMetricObj = {
      id: "service_cost_per_customer", title: "每戶服務成本", unit: "TWD", source: "M13", denominator_label: "有效戶",
      source_version: "sv1", can_drill: false, state: "unavailable", value: null, numerator: null, denominator: null,
      observations: 0, pending: 0, gaps: [], groups: [],
    };
    const overview = { mode: "module_data", period: p, metric_version: "mv1", metrics: isUnavailCheck ? [metricObj, unavailMetricObj] : [metricObj] };
    const snapText = `${p.start} 至 ${p.end}（不含） · Asia/Taipei · 快照 ${tzClock} · 指標口徑 mv1`;
    let curRole = isF21 ? "finance-operator" : (metricId === "valid_delivery_rate" ? "delivery-operator" : "finance-operator");
    let phase = 0;
    let metricsCalls = 0;
    let curUrl = "http://127.0.0.1:8000/admin/#/crm/funnel";
    const mkRow = isU => ({
      locator: s => {
        if (s === "th strong") return simpleLoc(isU ? "每戶服務成本" : title);
        if (s === "td") {
          return {
            nth: idx => ({
              locator: s2 => s2 === "strong"
                ? simpleLoc(isU ? unavailLabel : (idx === 0 ? (metricId === "valid_delivery_rate" ? "33.33%" : fmtVal) : (metricId === "valid_delivery_rate" ? "含未完成樣本" : "完整")))
                : (s2 === "li"
                    ? { allTextContents: async () => [] }
                    : simpleLoc(idx === 0 ? `分母：${denomLabel} ${metricId === "valid_delivery_rate" ? "3" : "1"} · 觀測 ${recordsList.length} · 待結果 ${metricId === "valid_delivery_rate" ? 2 : 0}` : `${source} · sv1`)),
              allTextContents: async () => [],
            }),
          };
        }
        if (s === "td:first-of-type > ul > li") return { count: async () => 0 };
        return simpleLoc("");
      },
      getByRole: (_r, opts) => ({
        waitFor: async () => {},
        click: async () => {},
        selectOption: async () => {},
        fill: async () => {},
        press: async () => {},
        innerText: async () => opts?.name ?? "",
        first: function () { return this; },
        count: async () => opts?.name === "送出覆核決定" ? 0 : 1,
      }),
      first: function () { return this; },
    });
    const drillText = `${srcModule} ${srcResource} ${srcId}${dupReceipt ? ` ${srcId}` : ""} · ${tzClock} · v1`;
    const drillLoc = {
      waitFor: async () => {},
      innerText: async () => drillText,
      getByText: () => simpleLoc(""),
      getByRole: (_r, opts) => ({
        waitFor: async () => {},
        click: async () => {
          if (opts?.name === srcId || opts?.name === delId) curUrl = `http://127.0.0.1:8000/admin/#${link || "/deliveries"}`;
        },
        getAttribute: async attr => attr === "href" ? `#${link || "/deliveries"}` : null,
        selectOption: async () => {},
        fill: async () => {},
        press: async () => {},
        innerText: async () => opts?.name ?? "",
        first: function () { return this; },
        count: async () => 1,
      }),
      locator: s => {
        if (s === "h4") return simpleLoc(`${title}來源紀錄`);
        if (s === ".analytics-controls span") return simpleLoc(`共 ${recordsList.length} 筆授權紀錄`);
        if (s === "tbody tr") {
          return {
            first: () => simpleLoc(""),
            count: async () => recordsList.length,
            nth: i => {
              const rec = recordsList[i];
              return {
                locator: () => ({
                  nth: cIdx => {
                    if (cIdx === 0) return simpleLoc(tzClock);
                    if (cIdx === 1) return simpleLoc(rec.state === "pending" ? "待結果" : "已納入");
                    if (cIdx === 2) return simpleLoc(`${rec.numerator} / ${rec.denominator}`);
                    return {
                      locator: () => ({
                        count: async () => rec.sources.length,
                        nth: j => {
                          const sr = rec.sources[j];
                          return {
                            waitFor: async () => {},
                            innerText: async () => `${sr.module} ${sr.resource} ${sr.id} · ${tzClock} · ${sr.version}`,
                            locator: () => simpleLoc(sr.id, { attrs: { href: sr.link ? `#${sr.link}` : undefined } }),
                          };
                        },
                      }),
                    };
                  },
                }),
              };
            },
          };
        }
        return simpleLoc("");
      },
    };
    const page = {
      url: () => curUrl,
      goBack: async () => { curUrl = "http://127.0.0.1:8000/admin/#/crm/funnel"; },
      waitForFunction: async () => {},
      getByText: txt => ({ ...simpleLoc(txt), text: txt }),
      getByRole: (_r, opts) => ({
        waitFor: async () => {},
        click: async () => {},
        selectOption: async () => {},
        fill: async () => {},
        press: async () => {},
        innerText: async () => opts?.name ?? "",
        first: function () { return this; },
        count: async () => opts?.name === "送出覆核決定" ? 0 : 1,
      }),
      locator: sel => {
        if (sel === ".analytics form") {
          return {
            getByLabel: lbl => ({ inputValue: async () => lbl === "資料模式" ? "module_data" : "", fill: async () => {} }),
            getByRole: () => ({ press: async () => {} }),
          };
        }
        if (sel === ".analytics-controls") {
          return {
            getByLabel: () => ({ fill: async () => {} }),
            getByRole: () => ({ click: async () => { phase += 1; } }),
          };
        }
        if (sel === ".analytics > p:not([role])") {
          return {
            waitFor: async () => {},
            innerText: async () => snapText,
            filter: opts => simpleLoc(opts?.hasText?.includes("2026-12-26") ? "2026-12-26 至 2026-12-27（不含） · Asia/Taipei" : "2026-12-27 至 2026-12-28（不含） · Asia/Taipei"),
          };
        }
        if (sel === ".analytics > .analytics-table tbody tr") {
          return {
            filter: opts => mkRow(opts?.has?.text === "每戶服務成本"),
          };
        }
        if (sel === ".analytics > .analytics-table") return simpleLoc("");
        if (sel === ".analytics-drill") return drillLoc;
        if (sel === ".analytics-economics") {
          return {
            locator: () => ({ click: async () => {}, first: () => simpleLoc("") }),
            getByRole: () => ({ locator: () => ({ locator: () => ({ first: () => simpleLoc(phase === 1 ? beforeTotal : afterTotal) }) }) }),
          };
        }
        if (sel === ".analytics") {
          return {
            getByText: () => simpleLoc("目前身分無權查看此資料。"),
            locator: () => ({ count: async () => 0 }),
          };
        }
        if (sel === ".page-heading h2") return simpleLoc(metricId === "valid_delivery_rate" ? "通路交付" : (link?.startsWith("/finance/refunds/") ? "退款核決" : "財務對帳"));
        return simpleLoc("");
      },
      waitForResponse: async pred => {
        const deniedMetrics = fakeResponse("/api/v1/analytics/metrics", overview, { role: "compliance-reviewer", status: 403 });
        const okMetrics = fakeResponse("/api/v1/analytics/metrics?period_start=2026-12-25&period_end=2026-12-29&mode=module_data", overview, { role: curRole, status: 200 });
        const recQs = new URLSearchParams({ period_start: "2026-12-25", period_end: "2026-12-29", mode: "module_data", as_of: asOf, offset: "0" });
        if (pred(okMetrics)) {
          metricsCalls += 1;
          const denyAt = isF21 ? 6 : 4;
          return metricsCalls >= denyAt ? deniedMetrics : okMetrics;
        }
        const resps = [
          fakeResponse("/api/v1/crm/funnel-metrics", {}, { role: curRole, status: 403 }),
          fakeResponse(`/api/v1/analytics/metrics/${metricId}/records?${recQs}`, {
            mode: "module_data", metric: metricId, period: p, metric_version: "mv1", source_version: "sv1",
            total: recordsList.length, next_offset: null, records: recordsList,
          }, { role: curRole, status: 200 }),
          fakeResponse("/api/v1/analytics/service-economics", { state: "complete" }, { role: "finance-operator", status: 200 }),
          fakeResponse("/api/v1/deliveries", { items: [{ id: delId, receipts: [{ id: receiptId, event_id: receiptEventId, applied: true }] }] }, { role: "delivery-operator", status: 200 }),
          fakeResponse(`/api/v1/finance/refunds/${refundId}/impact`, { refund: { id: refundId } }, { role: "finance-operator", status: 200 }),
          fakeResponse("/api/v1/finance/reconciliation-items", { items: [] }, { role: "finance-operator", status: 200 }),
        ];
        for (const r of resps) if (pred(r)) return r;
        throw new Error(`unexpected response pred for ${itemId} role=${curRole}`);
      },
    };
    const ctx = makeR2Ctx(itemId, {
      records: {
        finance: { refund_id: refundId, settlement_import_id: importId },
        model: { delivery: delId, receipt: receiptId, receipt_event: receiptEventId },
        private: { delivery: otherDelId },
        recovery: { unknown: [unkDelId] },
      },
      scenarios: { midnight: { dates: ["2026-12-26", "2026-12-27", "2026-12-28"] } },
      page,
    });
    ctx.target = () => [isF21 ? "finance-operator" : (metricId === "valid_delivery_rate" ? "delivery-operator" : "finance-operator"), "/crm/funnel"];
    ctx.scenarios = { midnight: { dates: ["2026-12-26", "2026-12-27", "2026-12-28"] } };
    const origVisit = ctx.visit;
    ctx.visit = async (role, path) => { curRole = role; return origVisit(role, path); };
    await dispatchItem(ctx);
    return ctx;
  };

  // KPI-valid_delivery_rate positive + missing source + duplicate receipt DOM count
  const vdrOpts = { metricId: "valid_delivery_rate", title: "有效交付率", unit: "ratio", source: "M09", denomLabel: "應交付", srcModule: "M09", srcResource: "delivery_receipt", srcId: receiptId };
  const vdrOk = await runKpiTest("KPI-valid_delivery_rate", vdrOpts);
  assert.equal(vdrOk.item.original_ids.receipt_id, receiptId);
  await assert.rejects(() => runKpiTest("KPI-valid_delivery_rate", { ...vdrOpts, omitSource: true }), /missing bound live source/);
  await assert.rejects(() => runKpiTest("KPI-valid_delivery_rate", { ...vdrOpts, dupReceipt: true }), /kpi_receipt_dom_count/);

  // KPI-refund_completion_time positive + missing bound refund_id fails
  const rctOpts = { metricId: "refund_completion_time", title: "退款完成時間", unit: "minutes", source: "M14", denomLabel: "已確認退款", srcModule: "M14", srcResource: "refund_request", srcId: refundId, link: `/finance/refunds/${refundId}` };
  const rctOk = await runKpiTest("KPI-refund_completion_time", rctOpts);
  assert.equal(rctOk.item.original_ids.refund_id, refundId);
  await assert.rejects(() => runKpiTest("KPI-refund_completion_time", { ...rctOpts, omitSource: true }), /missing bound live source/);

  // KPI-automatic_reconciliation_rate positive + missing bound settlement_import_id fails
  const arrOpts = { metricId: "automatic_reconciliation_rate", title: "對帳自動匹配率", unit: "ratio", source: "M14", denomLabel: "結算列", srcModule: "M14", srcResource: "settlement_import", srcId: importId, link: "/finance/reconciliation" };
  const arrOk = await runKpiTest("KPI-automatic_reconciliation_rate", arrOpts);
  assert.equal(arrOk.item.original_ids.settlement_import_id, importId);
  await assert.rejects(() => runKpiTest("KPI-automatic_reconciliation_rate", { ...arrOpts, omitSource: true }), /missing bound live source/);

  // F21 positive + unavailable shows 0 + wrong midnight before/after totals
  const f21Opts = arrOpts;
  const f21Ok = await runKpiTest("F21", f21Opts);
  assert.equal(f21Ok.item.original_ids.settlement_import_id, importId);
  assert.equal(f21Ok.item.original_ids.unavailable_metric, "service_cost_per_customer");
  await assert.rejects(() => runKpiTest("F21", { ...f21Opts, omitSource: true }), /missing bound live source/);
  await assert.rejects(() => runKpiTest("F21", { ...f21Opts, unavailLabel: "0" }), /F21_unavailable_metric/);
  await assert.rejects(() => runKpiTest("F21", { ...f21Opts, beforeTotal: "999" }), /F21_midnight_before_total/);
  await assert.rejects(() => runKpiTest("F21", { ...f21Opts, afterTotal: "999" }), /F21_midnight_after_total/);
});

test("DEV-10 remaining pure verifiers keep missing samples and reversals not_run", () => {
  // X10 now generates both samples itself, so a missing one is a failure and never a hand-over.
  for (const cohorts of [
    [{ rule_number: 1, denominator: 6, success_rate: 0.5 }, { rule_number: 2, denominator: 0, success_rate: null }],
    [{ rule_number: 1, denominator: 3, success_rate: null }],
  ]) {
    const missing = verifyX10DualVersionMatureCohorts({ cohorts, comparisons: [] }, 1, 2, { cohorts: [], comparisons: [] });
    assert.deepEqual([missing.outcome, missing.reason], ["failed", "comparisons missing pair v1 vs v2"]);
  }

  // flow-control: refund with no commission adjustment must stay not_run
  const fcMissing = verifyFlowControlCommissionAndAudit({
    commTrace: { refund_id: "ref-1", items: [] },
    refundId: "ref-1",
    planData: { id: "plan-1", version: 1, evidence_pack: { sha256: "a".repeat(64) } },
    planId: "plan-1",
    impact: { refund: { state: "accounting_adjusted" }, journal: { id: "j1" } },
    paymentId: "pay-1",
  });
  assert.equal(fcMissing.outcome, "not_run");

  // flow-sales: immature cohort / missing denominators must stay not_run
  const fsMissing = verifyFlowSalesMetrics({
    cohortsDoc: { source: "S01", cohorts: [{ denominator: 0, success_rate: null }] },
    metricsDoc: {
      metrics: [
        { id: "same_source_upgrade_rate", state: "unavailable", denominator_label: "成熟升級" },
        { id: "renewal_rate", state: "unavailable", denominator_label: "到期續約" },
      ],
    },
    economicsDoc: { state: "unavailable" },
    expectedSource: "S01",
  });
  assert.equal(fsMissing.outcome, "not_run");
});

test("R3 formal caller tests: F11 reads the correction and the separate withdrawal without merging them", async () => {
  const [delivered, accepted, unknown, replacement] = [11, 21, 31, 41].map(uid);
  const [original, correction, withdrawn] = [1, 5, 6].map(uid);
  const make = ({ originalState = "corrected", withdrawnState = "withdrawn", available = true, replacementPublication = correction } = {}) => {
    const rows = [
      { id: delivered, state: "delivered", publication_id: original, receipts: [{ id: uid(13), event_id: uid(14), state: "delivered", applied: true }] }, { id: accepted, state: "accepted", publication_id: uid(7) },
      { id: unknown, state: "unknown", publication_id: uid(8) },
      { id: replacement, state: "accepted", publication_id: replacementPublication, replaces_delivery_id: delivered },
    ].map(r => ({ version: 3, entitlement_id: uid(9), entitlement_version: 2, customer_id: uid(12), ...r }));
    const states = { [original]: originalState, [withdrawn]: withdrawnState };
    let opened = delivered;
    return makeFakeCtx("F11", {
      records: {
        model: {}, private: { delivery: accepted }, recovery: { unknown: [unknown] },
        dev10: { f11_correction: {
          available, publication_id: original, correction_publication_id: correction, withdrawn_publication_id: withdrawn,
          delivery_id: delivered, receipt_id: uid(13), receipt_event: uid(14),
        } },
      },
      routeHandler(op, info) {
        if (op !== "visit") return {};
        if (info.role === "delivery-operator") {
          return { text: rows.map(r => `${r.publication_id} 交付 ${r.id}`).join(" "), responses: [{ url: "/api/v1/deliveries", status: 200, body: { items: rows } }] };
        }
        const id = info.route.split("/").at(-1);
        return { text: id, responses: [{ url: `/api/v1/publications/${id}`, status: 200, body: { id, state: states[id] } }] };
      },
      cellText: (selector, text) => {
        const r = rows.find(row => row.id === opened);
        if (selector.startsWith(DELIVERY_HEADER)) {
          const line = `權益 ${r.entitlement_id} · 快照版本 ${r.entitlement_version}`;
          if (selector.endsWith(">>權益 ")) return line;
          return `重驅與收件對帳 ${r.publication_id} 目前狀態：${r.state}・已嘗試 1 次 會員 ${r.customer_id} · 交付 ${r.id} ${line}`
            + (r.state === "unknown" ? " 結果未明，僅查詢原交付，不重送。" : "")
            + (r.replaces_delivery_id ? ` 更正原交付 ${r.replaces_delivery_id}` : "");
        }
        if (selector.startsWith("#main h1")) return `原發布 ${text}`;
        if (selector.startsWith("text:")) return selector.slice(5);
        return undefined;
      },
      control(loc, selector) {
        if (selector === ".m09-table-scroll tbody tr") {
          loc.filter = ({ hasText }) => ({ getByRole: () => ({ click: async () => { opened = hasText; } }) });
        }
      },
    });
  };
  const ok = make();
  await dispatchItem(ok.ctx);
  assert.equal(ok.isNotRun(), true);
  const ids = ok.item.original_ids;
  assert.deepEqual([ids.publication_id, ids.publication_state], [original, "corrected"]);
  assert.deepEqual([ids.withdrawn_publication_id, ids.withdrawn_state], [withdrawn, "withdrawn"]);
  assert.equal(ids.same_publication_withdrawal, null);
  assert.equal(ok.item.assertions.find(a => a.check === "F11_publication_state").actual, "狀態：corrected");
  exportItem(ok);
  // A withdrawn original, a missing withdrawal or another replacement is a failure, never another reading of the same item.
  await assert.rejects(() => dispatchItem(make({ originalState: "withdrawn" }).ctx), /F11 publication .* state/);
  await assert.rejects(() => dispatchItem(make({ withdrawnState: "published" }).ctx), /F11 publication .* state/);
  await assert.rejects(() => dispatchItem(make({ replacementPublication: uid(99) }).ctx), /F11 replacement delivery/);
  await assert.rejects(() => dispatchItem(make({ available: false }).ctx), /fixture unavailable/);
});

test("R3 formal caller tests: F06 claims the consented opportunity in its own row and reads the same row back", async () => {
  const [customer, owner, opportunity, consent, item, stranger] = [61, 62, 63, 64, 65, 66]
    .map(n => `${n}`.repeat(4) + "-0000-4000-8000-000000000000");
  const due_at = "2027-01-14T04:31:42.000000Z";
  const open = { id: item, opportunity_id: opportunity, customer_id: customer, owner_id: null, action_type: "call", due_at,
    reason_codes: ["unassigned_web"], state: "open", allowed_actions: ["set_next_action"] };
  const decision = { rule_number: 1, customer_id: customer, consent_evidence_id: consent, opportunity_id: opportunity };
  const line = row => `公司 Pool ${row.customer_id.slice(0, 8)}… unassigned_web call 2027/1/14 下午12:31:42 `
    + (row.owner_id ? `${row.owner_id.slice(0, 8)}… 待處理 更新下一步` : "未指派 待處理 認領");
  const make = ({ claimedBy = owner, returned = item, unclaimed = open } = {}) => {
    let rows = [unclaimed];
    const candidate = `${customer.slice(0, 8)} 初次接觸 v1 線上研究訂閱 ${consent.slice(0, 8)} 已分派 開啟 ${opportunity.slice(0, 8)}`;
    return makeFakeCtx("F06", {
      records: {},
      cellText: selector => {
        const row = rows[0];
        if (selector.includes("worklist-table")) return selector.endsWith("td:nth(5)") ? (row.owner_id ? `${row.owner_id.slice(0, 8)}…` : "未指派") : line(row);
        if (selector.includes("#/crm/opportunities/")) return selector.endsWith("td:nth(4)") ? consent.slice(0, 8) : candidate;
        return `新客有效留資／行銷聯絡 ${candidate} 快照時間：2026/12/31・共 1 筆 按優先序列的名單 ${line(row)} 安全提示`;
      },
      control(loc, selector) {
        if (selector !== "role:button:認領") return;
        const click = loc.click;
        loc.click = async () => { rows = [{ ...open, id: returned, owner_id: claimedBy }]; await click(); };
      },
      routeHandler: op => {
        const list = { url: "/api/v1/crm/worklists", status: 200, body: { items: rows } };
        if (op === "visit") return { responses: [list, { url: "/api/v1/crm/sources/S01", status: 200, body: { source: "S01", active_rule: 1, decisions: [decision] } }] };
        const path = `/api/v1/crm/opportunities/${opportunity}`;
        return { responses: [
          { url: path, status: 200, etag: 1, body: { id: opportunity, customer_id: customer, version: 1 } },
          { url: `${path}/next-actions`, method: "POST", status: 201, etag: 2, if_match: '"1"', body: { ...open, owner_id: owner },
            request_body: { owner_id: owner, action_type: "call", due_at, reason_code: "claimed_from_workbench" } },
          list,
        ] };
      },
    });
  };
  const ok = make();
  await dispatchItem(ok.ctx);
  assert.equal(ok.isNotRun(), false);
  exportItem(ok);
  const seen = Object.fromEntries(ok.item.assertions.map(a => [a.check, a.actual]));
  assert.deepEqual([seen.F06_row_before, seen.F06_row_after], [line(open), line({ ...open, owner_id: owner })]);
  assert.match(seen.F06_candidate_row, new RegExp(`${consent.slice(0, 8)}.* 開啟 ${opportunity.slice(0, 8)}$`));
  const ids = ok.item.original_ids;
  assert.deepEqual([ids.work_item_id, ids.customer_id, ids.opportunity_id, ids.consent_evidence_id, ids.owner_id], [item, customer, opportunity, consent, owner]);
  // Another item or another owner afterwards is not this claim.
  await assert.rejects(() => dispatchItem(make({ claimedBy: stranger }).ctx));
  await assert.rejects(() => dispatchItem(make({ returned: stranger }).ctx));
  // Nothing the user may claim: the item stays not_run.
  const none = make({ unclaimed: { ...open, allowed_actions: [] } });
  await dispatchItem(none.ctx);
  assert.equal(none.isNotRun(), true);
  assert.equal(none.item.original_ids.claimable_opportunity_id, null);
});

test("an item waits for its prerequisites and records which one did not pass", async () => {
  const probe = makeFakeCtx("F19", { records: {}, routeHandler: () => assert.fail("blocked item must not touch the browser") });
  probe.ctx.itemStatuses = { "UC-19.entry": "passed", "UC-19.exception": "passed", "UC-19.return": "failed", "UC-19.recovered": "not_run" };
  await dispatchItem(probe.ctx);
  assert.equal(probe.isNotRun(), true);
  assert.equal(probe.item.not_run_reason, "前置案例未通過：UC-19.return、UC-19.recovered");
  assert.deepEqual(probe.item.missing_prerequisites, ["UC-19.return", "UC-19.recovered"]);
});

test("UC-19.return binds an actionable version without falling back to a different case", () => {
  const row = { state: "ready_to_sign", allowed_actions: ["recuse"], revision: 2, report_version_id: "wanted" };
  const other = { ...row, report_version_id: "other" };
  assert.equal(uc19Recusable([other, row], "wanted"), row);
  for (const rows of [[other], [row, row], [other, { ...row, allowed_actions: [] }]]) {
    assert.throws(() => uc19Recusable(rows, "wanted"));
  }
  const page = { locator: tag => ({ filter: criteria => ({ tag, ...criteria }) }) };
  const target = uc19Target(page, { title: "A+B" });
  assert.equal(target.has.tag, "h4");
  assert.ok(target.has.hasText.test("A+B"));
  assert.ok(!target.has.hasText.test("A+B old"));
  assert.ok(!target.has.hasText.test("AAAB"));
});

test("UC-19.return waits on the selected input, rejects another row, and disposes handles", async () => {
  const sibling = { value: "sibling" };
  let created = "", released = 0;
  const input = {
    inputValue: async () => created,
    elementHandle: async () => ({ isConnected: true, value: created, dispose: () => { released++; } }),
  };
  const section = {
    locator: () => input,
    getByRole: () => ({ click: async () => { created = "chosen"; } }),
  };
  const page = { waitForFunction: async (fn, handle) => {
    assert.notEqual(handle, sibling);
    assert.ok(fn(handle));
    assert.equal(fn({ ...handle, value: " " }), false);
    assert.equal(fn({ ...handle, isConnected: false }), false);
  } };
  assert.equal(await uc19Evidence(page, section), "chosen");
  assert.equal(released, 1);
  await assert.rejects(uc19Evidence(page, section), /previous evidence/);
  created = "";
  await assert.rejects(uc19Evidence({ waitForFunction: async () => { throw Error("timeout"); } }, section), /timeout/);
  assert.equal(released, 2);
});

test("UC-19.return requires both exact revisions, original evidence and assignee", () => {
  for (const [revision, action, assignee] of [[3, "recuse", null], [4, "assign", "replacement"]]) {
    const step = { revision, action, assignee_id: assignee, evidence_id: "proof" };
    const body = { report_version_id: "report", revision, assignee_id: assignee, history: [step] };
    const verify = (changes, etagVersion = revision) => uc19Receipt(
      { body: { ...body, ...changes }, etagVersion }, "report", revision - 1, action, "proof", assignee);
    verify({});
    assert.throws(() => verify({}, revision - 1));
    for (const change of [{ report_version_id: "other" }, { revision: revision + 1 },
      { assignee_id: "wrong" }, { history: [{ ...step, evidence_id: "sibling" }] }]) {
      assert.throws(() => verify(change));
    }
  }
});

test("DEV-10 PR #738 regressions: UC-19.return prefers dev10 work item and scopes evidence_id wait to target section", () => {
  const opsSrc = readFileSync(new URL("./operations.mjs", import.meta.url), "utf8");
  assert.ok(opsSrc.includes("const preferredWorkId = ctx.records.dev10?.uc19_people?.report_version_id ?? null;"));
  // UC-19.exception accepts only the DEV-10 conflict case, never the first blocked report.
  assert.ok(!opsSrc.includes("Object.hasOwn(blocks, row.signing_block)"));
  assert.ok(opsSrc.includes("await uc19Evidence(ctx.page, recuseSection)"));
  assert.ok(opsSrc.includes("await uc19Evidence(ctx.page, assignSection)"));
  assert.ok(!opsSrc.includes('document.querySelector("section.people-work input[name=\'evidence_id\']")'));

  const pySrc = readFileSync(new URL("./run_operations.py", import.meta.url), "utf8");
  // X3 uses real M03 not_suitable assessment (no _nm_read monkeypatch)
  assert.ok(pySrc.includes('_load_dev7_module().create_no_match_customer(seeder, label_prefix="dev10-x3-nm")'));
  assert.ok(!pySrc.includes("def _nm_read("));
  // flow-control/X8 fall back to nullcontext on frozen M=7253c900 without earned_refund_window
  assert.ok(pySrc.includes('getattr(finance_qa, "earned_refund_window", nullcontext)()'));
  // UC-21.recovered ordering: DEV-10 setup runs strictly BEFORE manual_scenarios.scroll
  const scrollFnIdx = pySrc.indexOf("def scroll_with_dev10(");
  assert.ok(scrollFnIdx > 0);
  const prepIdx = pySrc.indexOf("prepare_dev10_remaining_fixture(seeder, records)", scrollFnIdx);
  const origScrollIdx = pySrc.indexOf("original_scroll(seeder, records)", scrollFnIdx);
  assert.ok(prepIdx > scrollFnIdx && origScrollIdx > prepIdx);
});

function peopleReturnFixture({ emitLateSignerOnSupVisit = true, omitSupervisorResponse = false, hideReassignedRow = false, omitReassignedRow = false, originalView = {} } = {}) {
  const reportId = "rv-uc19-return";
  const signerId = "staff-signer-1";
  const nextAssignee = "staff-analyst-2";
  const title = "研究報告待簽項";
  const workListPath = "/api/v1/people/work-items";
  const actionPath = `/api/v1/people/work-items/${reportId}/actions`;
  const initialWork = {
    report_version_id: reportId,
    title,
    state: "ready_to_sign",
    revision: 2,
    assignee_id: signerId,
    allowed_actions: ["recuse"],
    eligible_assignees: [],
  };
  const recusedWork = {
    ...initialWork,
    revision: 3,
    assignee_id: null,
    allowed_actions: ["assign"],
    eligible_assignees: [{ staff_id: nextAssignee, name: "分析師二" }],
    history: [{ revision: 3, action: "recuse", assignee_id: null, evidence_id: "ev-recuse" }],
  };
  const assignedWork = {
    ...recusedWork,
    revision: 4,
    assignee_id: nextAssignee,
    allowed_actions: [],
    history: [
      ...recusedWork.history,
      { revision: 4, action: "assign", assignee_id: nextAssignee, evidence_id: "ev-assign" },
    ],
  };

  const events = [];
  const waiters = new Set();
  let role = null;
  let postCount = 0;
  let assignRefreshed = false;
  let currentEvidence = { recuse: "", assign: "" };

  function emit(who, urlPath, body, etag, method = "GET", expired = false) {
    const response = {
      url: () => "https://example.invalid" + urlPath,
      request: () => ({ method: () => method, headers: () => ({ authorization: `Bearer synthetic-${who}` }) }),
      status: () => 200,
      headers: () => ({ "content-type": "application/json", ...(etag ? { etag } : {}) }),
      json: async () => {
        if (expired) throw new Error("response.json: Protocol error (Network.getResponseBody): No resource with given identifier found");
        events.push(`${who}:${method}:${urlPath}`);
        return body;
      },
    };
    for (const w of [...waiters]) {
      if (w.matches(response)) {
        waiters.delete(w);
        w.resolve(response);
      }
    }
  }

  function makeSection(phase) {
    const isRecuse = phase === "recuse";
    const evidenceInput = {
      inputValue: async () => currentEvidence[phase],
      elementHandle: async () => ({
        isConnected: true,
        value: currentEvidence[phase],
        dispose: () => {},
      }),
    };
    return {
      count: async () => 1,
      locator: sel => {
        if (sel === "details summary") return { filter: () => ({ click: async () => {} }) };
        if (sel === "input[name='reason']") return { fill: async () => {} };
        if (sel === "input[name='evidence_id']") return evidenceInput;
        if (sel === "p") return { nth: () => simpleLoc(`承辦 ${originalView.shownAssignee ?? nextAssignee}・本人簽署狀態：職務或核准資源範圍不符`) };
        if (sel === "select[name='assignee_id']") return { selectOption: async v => assert.equal(v, nextAssignee) };
        throw new Error(`unexpected section locator: ${sel}`);
      },
      getByRole: (_r, opts) => ({
        click: async () => {
          if (opts?.name === "建立合成證據") {
            currentEvidence[phase] = isRecuse ? "ev-recuse" : "ev-assign";
            return;
          }
          if (opts?.name === "迴避此件") {
            postCount += 1;
            emit("analyst-signer", actionPath, recusedWork, '"3"', "POST");
            setImmediate(() => emit("analyst-signer", workListPath, { items: [recusedWork] }, null, "GET"));
            return;
          }
          if (opts?.name === "改派") {
            postCount += 1;
            emit("research-supervisor", actionPath, assignedWork, '"4"', "POST");
            setImmediate(() => {
              assignRefreshed = true;
              emit("research-supervisor", workListPath, { items: [assignedWork] }, null, "GET");
            });
            return;
          }
          throw new Error(`unexpected button: ${opts?.name}`);
        },
        count: async () => 0,
      }),
      getByText: needle => ({
        first: () => ({
          waitFor: async () => {
            if (needle === nextAssignee && !assignRefreshed) {
              throw new Error("assignee checked before post-assign refresh completed");
            }
          },
        }),
      }),
      waitFor: async () => {
        if (hideReassignedRow && assignRefreshed && role === "analyst-signer") {
          throw new Error("reassigned work row is not on screen");
        }
      },
      scrollIntoViewIfNeeded: async () => {},
      innerText: async () => (assignRefreshed ? `承辦 ${nextAssignee}` : "承辦 待安排"),
    };
  }

  const page = {
    locator: sel => {
      if (sel === "section.people-work") {
        return {
          filter: () => makeSection(role === "research-supervisor" ? "assign" : "recuse"),
        };
      }
      if (sel === "#main") {
        return {
          getByText: needle => ({
            first: () => ({
              waitFor: async () => {},
              innerText: async () => needle,
            }),
          }),
        };
      }
      return {
        filter: () => ({ first: () => ({ waitFor: async () => {}, innerText: async () => "" }) }),
        first: () => ({ waitFor: async () => {}, innerText: async () => "" }),
      };
    },
    waitForFunction: async (fn, handle) => {
      if (handle === null) return;
      assert.ok(fn(handle));
    },
    waitForResponse: matches => new Promise((resolve, reject) => {
      const listener = { matches, resolve };
      waiters.add(listener);
      setTimeout(() => {
        if (waiters.delete(listener)) reject(new Error("timed out waiting for role-scoped work-items response"));
      }, 200);
    }),
  };

  const { ctx, item } = makeFakeCtx("UC-19.return", {
    records: { dev10: { uc19_people: { report_version_id: reportId } } },
  });
  ctx.page = page;
  ctx.runState = { analystSignerStaffId: signerId };
  ctx.visit = async targetRole => {
    role = targetRole;
    if (targetRole === "analyst-signer") {
      const currentRow = assignRefreshed ? { ...assignedWork, ...originalView.row } : initialWork;
      const items = assignRefreshed && omitReassignedRow ? [] : [currentRow];
      setImmediate(() => emit("analyst-signer", workListPath, { items }, null, "GET"));
    } else if (targetRole === "research-supervisor") {
      setImmediate(() => {
        if (emitLateSignerOnSupVisit) {
          emit("analyst-signer", workListPath, { items: [recusedWork] }, null, "GET", true);
        }
        if (!omitSupervisorResponse) {
          emit("research-supervisor", workListPath, { items: [recusedWork] }, null, "GET");
        }
      });
    }
  };
  return { ctx, item, events, getPostCount: () => postCount, reportId, nextAssignee };
}

test("UC-19.return scopes work-items waits by role and awaits post-recuse and post-assign refreshes", async () => {
  const probe = peopleReturnFixture({ emitLateSignerOnSupVisit: true, omitSupervisorResponse: false });
  await dispatchItem(probe.ctx);
  assert.equal(probe.getPostCount(), 2);
  assert.equal(probe.ctx.runState.reassignReportId, probe.reportId);
  assert.deepEqual(probe.item.original_ids, {
    report_version_id: probe.reportId,
    original_assignee_id: probe.item.original_ids.original_assignee_id,
    reassigned_staff_id: probe.nextAssignee,
    recuse_evidence_id: "ev-recuse",
    assign_evidence_id: "ev-assign",
    before_work_version: 2,
    recuse_revision: 3,
    work_version: 4,
  });
  assert.deepEqual(probe.events, [
    "analyst-signer:GET:/api/v1/people/work-items",
    "analyst-signer:POST:/api/v1/people/work-items/rv-uc19-return/actions",
    "analyst-signer:GET:/api/v1/people/work-items",
    "research-supervisor:GET:/api/v1/people/work-items",
    "research-supervisor:POST:/api/v1/people/work-items/rv-uc19-return/actions",
    "research-supervisor:GET:/api/v1/people/work-items",
    "analyst-signer:GET:/api/v1/people/work-items",
  ]);
  const recuseCheck = probe.item.assertions.find(a => a.check === "uc19_recuse_refreshed_unassigned");
  assert.ok(recuseCheck && recuseCheck.passed === true);
  assert.deepEqual(recuseCheck.expected, { revision: 3, assignee_id: null });
  assert.deepEqual(recuseCheck.actual, { revision: 3, assignee_id: null });
  const assignCheck = probe.item.assertions.find(a => a.check === "uc19_assign_refreshed_new_assignee");
  assert.ok(assignCheck && assignCheck.passed === true);
  assert.deepEqual(assignCheck.expected, { revision: 4, assignee_id: probe.nextAssignee });
  assert.deepEqual(assignCheck.actual, { revision: 4, assignee_id: probe.nextAssignee });
});

test("UC-19.return never treats a missing reassigned row as blocked for the original assignee", async () => {
  const probe = peopleReturnFixture({ hideReassignedRow: true });
  await assert.rejects(() => dispatchItem(probe.ctx), /reassigned work row is not on screen/);
  assert.equal(probe.item.assertions.some(a => a.check === "uc19_original_assignee_cannot_process"), false);
  for (const [options, pattern] of [
    [{ omitReassignedRow: true }, /reassigned row missing/],
    [{ originalView: { row: { allowed_actions: ["sign"] } } }, /uc19_original_assignee_cannot_process/],
    [{ originalView: { row: { assignee_id: "unrelated" } } }, /uc19_original_assignee_cannot_process/],
    [{ originalView: { shownAssignee: "unrelated" } }, /uc19_original_view_new_assignee/],
  ]) {
    await assert.rejects(() => dispatchItem(peopleReturnFixture(options).ctx), pattern, JSON.stringify(options));
  }
});

test("UC-19.return rejects wrong-role analyst-signer work-items response during research-supervisor visit", async () => {
  const probe = peopleReturnFixture({ emitLateSignerOnSupVisit: true, omitSupervisorResponse: true });
  await assert.rejects(() => dispatchItem(probe.ctx), /timed out waiting for role-scoped work-items response/);
  assert.equal(probe.getPostCount(), 1);
  assert.equal(probe.ctx.runState.reassignReportId, undefined);
});

test("F19 reads 複核期限 from 有效職務 line inside staffPanel and rejects blank", () => {
  const opsSrc = readFileSync(new URL("./operations.mjs", import.meta.url), "utf8");
  assert.ok(opsSrc.includes('const staffPanel = ctx.page.locator("#main section.panel").filter({ hasText: `人員 ID ${staff.staff_id}` }).first();'));
  assert.ok(opsSrc.includes('const roleDueText = normalizeText(await staffPanel.locator("p").filter({ hasText: /^有效職務 / }).first().innerText());'));
  assert.ok(!opsSrc.includes('ctx.page.locator("p").filter({ hasText: /^複核期限 / })'));
  assert.ok(opsSrc.includes("return { staff, change, body: { staff, history } };"));
});
