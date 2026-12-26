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
  findUnexpectedHttpErrors,
  linkTarget,
  parseCostHeadings,
  parseMidnightPeriod,
  parseRevenueRunSummary,
  runRemainingItems,
  validateDelivery,
  validatePage,
  validateRemainingBundle,
  validateTotals,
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

  assert.equal(KNOWN_PRODUCT_FAILURES_AT_M.length, 5);
});

test("operations.mjs enforces real flows, no seeded placeholder, no ambiguous main selectors, and conditional skips", () => {
  const source = readFileSync(new URL("./operations.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(source, /locator\(["']main(?:\s|"|'|\[)/);
  assert.doesNotMatch(source, /\/api\/v1\/member-portfolios\/contracts\//);
  assert.match(source, /\/api\/v1\/member-portfolio-workspaces\/\$\{priv\.contract\}\/authorization/);
  assert.doesNotMatch(source, /\?\?\s*["']seeded["']/);
  assert.match(source, /findUnexpectedHttpErrors\(item\.http_responses\)/);
  assert.match(source, /\["S02", "S03", "S04", "S05", "S06", "S07", "S01"\]/);
  assert.doesNotMatch(source, /analytics_visible.*指標口徑/);
  assert.match(source, /if \(recipients\.size >= 2\)/);
  assert.match(source, /if \(!hasNoMatch\)/);
  assert.match(source, /if \(await submittedDetails\.count\(\) === 0\)/);
  assert.match(source, /if \(await returnedAssign\.count\(\) === 0\)/);
});
