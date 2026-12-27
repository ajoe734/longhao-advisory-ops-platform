// Hosted Windows Edge UI operations collector for UX4-UAT-DEV-9 (remaining 89 product items).
// Integrates draft KPI logic from UX4-UAT.patch (8d5a4cbf) into this single unified entrypoint.
// Pure helpers are exported for offline node:test on Linux without Playwright.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

import {
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  ProductDefectError,
  VALID_DEFECT_CLASSES,
  VALID_INTERACTION_TYPES,
  VALID_STATUSES,
  assertInViewport,
  ensureVisibleInViewport,
  findUnexpected4xx,
  hasOriginalVersion,
  matchAuth,
  normalizeText,
  parseCliArgs,
  readDefinitionList,
  readStreamSha256,
  resolveRef,
  sanitizeHttpPath,
  selectExecutionPlan,
} from "../ux4-uat-operations-windows/operations.mjs";

export {
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  ProductDefectError,
  assertInViewport,
  ensureVisibleInViewport,
  findUnexpected4xx,
  hasOriginalVersion,
  matchAuth,
  normalizeText,
  parseCliArgs,
  readDefinitionList,
  readStreamSha256,
  resolveRef,
  sanitizeHttpPath,
  selectExecutionPlan,
};

export const SCHEMA = "UX4-UAT-Remaining-Windows/1";
export const MATRIX_BASE = "aac0ca10cd5289f4028e986dd6cdf77168df2b08";
export const KNOWN_PRODUCT_FAILURES_AT_M = Object.freeze([
  "UC-01.return",
  "UC-02.return",
  "UC-06.entry",
  "UC-06.recovered",
  "UC-08.recovered",
]);

const WRITE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const ROLE_RE = /^[a-z][a-z0-9-]{0,63}$/;
const SECOND_TENANT_IDENTITY_RE = /^tenant-(?:[2-9]|[1-9]\d+)(?:-[a-z][a-z0-9-]{0,40})?$/;
const AUTH_SYNTHETIC_ROLE_RE = /^Bearer synthetic-([a-z][a-z0-9-]{0,63})$/;
const VALID_SYNTHETIC_ROLES = new Set([
  "accounting-adapter", "aml-adapter", "aml-officer", "aml-officer-2", "aml-supervisor",
  "analyst", "analyst-2", "analyst-reviewer", "analyst-signer",
  "audit-finance-owner", "audit-reviewer", "audit-service-owner",
  "cms-operator", "cms-supervisor", "commission-approver", "commission-operator",
  "company-acceptor", "compliance-reviewer", "compliance-supervisor",
  "contract-operator", "contract-supervisor", "delivery-operator", "delivery-supervisor",
  "entitlement-service", "finance-checker", "finance-operator",
  "hr-maker-checker", "hr-operator", "hr-supervisor", "internal-auditor", "kyc-reviewer",
  "legendflow-adapter", "marketing", "member-a", "member-b",
  "member-portfolio-advisor", "member-portfolio-advisor-2", "member-portfolio-supervisor",
  "ownership-service", "pantheon-adapter", "payment-adapter", "payroll-adapter", "payroll-operator",
  "platform-admin", "product-operator", "refund-service", "research-intake-service",
  "research-supervisor", "sales", "sales-2", "sales-supervisor", "sales-supervisor-2",
  "servant-adapter", "service-agent", "service-agent-2", "service-messaging-adapter",
  "service-response-service", "service-supervisor", "signature-adapter",
  "suitability-authorizer", "suitability-reviewer", "worker",
]);
const HEX40 = /^[0-9a-f]{40}$/;
const HEX64 = /^[0-9a-f]{64}$/;
const UUID_RE = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/;
const NON_DOM_CHECK_RE = /^(?:api_only_|http_status$|status_code$|response_json$|response_body$|api_|http_|json_|(?:GET|POST|PUT|PATCH|DELETE)\s+\/|^query:)/i;
const PLACEHOLDER_VALUES = new Set(["seeded", "placeholder", "unknown", "n/a", "tbd", "todo"]);
const INVALID_VERSION_TOKENS = new Set([...PLACEHOLDER_VALUES, "null", "none", "error", "invalid", "unrelated", "fake", "bogus", "nan", "true", "false", "wrong"]);
const POSITIVE_INT_STR_RE = /^[1-9]\d*$/;
const VALID_VERSION_TOKEN_RE = /^(?:[A-Za-z0-9][A-Za-z0-9._:/-]{0,70}[-:/_.])?v[1-9]\d*(?:\.\d+)*$/;
const VALID_SEMVER_RE = /^[1-9]\d*\.\d+(?:\.\d+)?$/;
const VALID_IF_MATCH_RE = /^(?:W\/)?"?(?:[1-9]\d*|v[1-9]\d*(?:\.\d+)*|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"?$/;

export function isValidOriginalVersion(value) {
  if (typeof value === "number") return Number.isInteger(value) && value >= 1;
  if (typeof value === "string") {
    if (!value || value !== value.trim()) return false;
    if (INVALID_VERSION_TOKENS.has(value.toLowerCase())) return false;
    return POSITIVE_INT_STR_RE.test(value)
      || UUID_RE.test(value)
      || VALID_VERSION_TOKEN_RE.test(value)
      || VALID_SEMVER_RE.test(value);
  }
  return false;
}

function isVersionKey(key) {
  return key === "version" || key.endsWith("_version") || key.endsWith("_version_number");
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function hasVersionToken(text, token) {
  if (typeof text !== "string" || typeof token !== "string" || !token.trim()) return false;
  const re = new RegExp(`(?<![A-Za-z0-9])${escapeRegExp(token.trim())}(?![0-9])`);
  return re.test(text);
}

export function hasVersionEqualsEntityCollision(originalIds) {
  if (!originalIds || typeof originalIds !== "object") return null;
  const entityValues = new Set();
  for (const [k, v] of Object.entries(originalIds)) {
    if (isVersionKey(k) || k.endsWith("_sha256") || k === "period" || k === "dates" || k === "state_notes" || k === "records") continue;
    if (typeof v === "string" && v.trim()) entityValues.add(v.trim());
    else if (Array.isArray(v)) {
      for (const el of v) {
        if (typeof el === "string" && el.trim()) entityValues.add(el.trim());
      }
    }
  }
  for (const [k, v] of Object.entries(originalIds)) {
    if (!isVersionKey(k)) continue;
    if (typeof v === "string" && entityValues.has(v.trim())) {
      return `${k}==${v}`;
    }
  }
  return null;
}

function canonicalJsonString(value) {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonicalJsonString).join(",") + "]";
  const keys = Object.keys(value).sort();
  return "{" + keys.map(k => JSON.stringify(k) + ":" + canonicalJsonString(value[k])).join(",") + "}";
}

function canonicalJsonSha256(value) {
  return sha256Hex(Buffer.from(canonicalJsonString(value), "utf8"));
}

export function isPassedAssertionConsistent(a) {
  const { kind, expected, actual } = a;
  if (expected === null || expected === undefined || actual === null || actual === undefined) return false;
  if (typeof expected === "string" && !expected.trim()) return false;
  if (typeof actual === "string" && !actual.trim()) return false;
  if (typeof expected === "number" && !Number.isFinite(expected)) return false;
  if (typeof actual === "number" && !Number.isFinite(actual)) return false;
  if (Array.isArray(expected) && !expected.length) return false;
  if (Array.isArray(actual) && !actual.length) return false;
  if (typeof expected === "object" && expected && !Array.isArray(expected) && !Object.keys(expected).length) return false;
  if (typeof actual === "object" && actual && !Array.isArray(actual) && !Object.keys(actual).length) return false;
  if (expected === actual) return true;
  if (kind === "http") {
    if (expected === "2xx") return typeof actual === "number" && Number.isInteger(actual) && actual >= 200 && actual < 300;
    if (expected === "200 or 204") return actual === 200 || actual === 204;
    if (expected === "403 or 404") return actual === 403 || actual === 404;
    return false;
  }
  if (kind === "dom") {
    if (typeof expected === "string" && expected.startsWith("token ") && expected.length > 6) {
      return typeof actual === "string" && hasVersionToken(actual, expected.slice(6));
    }
    if (typeof expected === "string" && expected.startsWith("includes ") && expected.length > 9) {
      return typeof actual === "string" && actual.includes(expected.slice(9));
    }
    if (typeof expected === "string" && expected.includes(" or ")) {
      return typeof actual === "string" && expected.split(" or ").some(p => p.trim() && actual.includes(p.trim()));
    }
    if (expected === "64-hex sha256 and bytes > 0") {
      return Boolean(actual && typeof actual === "object" && HEX64.test(String(actual.sha256 || "")) && Number.isInteger(actual.bytes) && actual.bytes > 0);
    }
    return typeof expected === "string" && expected.trim() !== "" && typeof actual === "string" && actual.includes(expected);
  }
  if (kind === "data") {
    if (typeof expected === "string" && expected.startsWith("includes ") && expected.length > 9) {
      return typeof actual === "string" && actual.includes(expected.slice(9));
    }
    if (typeof expected === "string") {
      const m = expected.trim().match(/^(?:[a-z0-9_]+\s+)?>=\s*(\d+(?:\.\d+)?)(?:\s+\w+)?$/i);
      if (m && typeof actual === "number") return actual >= Number(m[1]);
      if (expected.trim() === "< 0" && typeof actual === "number") return Number.isFinite(actual) && actual < 0;
      if (expected === "service_cost_per_customer present") return actual === "service_cost_per_customer";
      if (expected === "M13 fulfilment source") return Array.isArray(actual) && actual.length > 0;
      return expected.trim() !== "" && typeof actual === "string" && actual.includes(expected);
    }
  }
  return false;
}

export function findUnexpectedHttpErrors(httpResponses) {
  return (httpResponses || []).filter(resp => {
    const status = resp?.status;
    if (typeof status !== "number") return true;
    if (status >= 500) return true;
    if (status >= 400 && status < 500 && resp?.expected !== true) return true;
    return false;
  });
}

export function finalizeItemOutcome(item, { explicitlyNotRun = false, observedVersionFn = null } = {}) {
  const unexpected = findUnexpectedHttpErrors(item.http_responses);
  if (unexpected.length) {
    const first = unexpected[0];
    const msg = `Unexpected HTTP error response: ${first.method} ${first.path} -> ${first.status}`;
    item.assertions = item.assertions || [];
    item.assertions.push({
      check: "no_unexpected_http_errors",
      kind: "http",
      passed: false,
      expected: "no 5xx or unexpected 4xx",
      actual: msg,
    });
    item.status = "failed";
    item.first_failure_assertion = msg;
    if (first.status >= 500) {
      item.defect_classification = "product";
      item.product_card = item.product_card || "UX4-UAT-HTTP-5XX";
    } else {
      item.defect_classification = item.defect_classification || "operation";
    }
    return { failed: true, error: msg };
  }
  const failedAssertions = (item.assertions || []).filter(a => a?.passed === false);
  if (failedAssertions.length) {
    const first = failedAssertions[0];
    const msg = item.first_failure_assertion
      || `Assertion failed [${first.check}]: expected=${JSON.stringify(first.expected)} actual=${JSON.stringify(first.actual)}`;
    item.status = "failed";
    item.first_failure_assertion = msg;
    item.defect_classification = item.defect_classification || "operation";
    return { failed: true, error: msg };
  }
  if (explicitlyNotRun) {
    item.status = "not_run";
    return { failed: false };
  }
  item.status = "passed";
  return { failed: false };
}

function findPlaceholderValue(obj) {
  if (!obj || typeof obj !== "object") return null;
  for (const [k, v] of Object.entries(obj)) {
    if (k === "version" || k.endsWith("_version") || k.endsWith("_version_number") || k.endsWith("_id")) {
      if (typeof v === "string" && PLACEHOLDER_VALUES.has(v.trim().toLowerCase())) {
        return `${k}=${v}`;
      }
    }
  }
  return null;
}

function resolveAuditPlanId(audit) {
  const planId = typeof audit === "string" ? audit : (audit?.plan_id ?? audit?.id ?? null);
  assert.ok(typeof planId === "string" && UUID_RE.test(planId), `expected real audit plan UUID, got ${String(planId)}`);
  return planId;
}

const matrix = JSON.parse(
  readFileSync(new URL("../../tests/e2e/ux4_uat/windows/manual_matrix.json", import.meta.url), "utf8"),
);
const STATES = ["entry", "normal", "exception", "return", "recovered"];
const KPI_IDS = Object.keys(matrix).filter(key => key.startsWith("KPI-"));
const INTERACTION_IDS = ["keyboard", "forms", "handoff", "receipts", "midnight"];
const FLOW_IDS = ["flow-model", "flow-standard", "flow-private", "flow-sales", "flow-control"];
const SCREEN_IDS = Array.from({ length: 21 }, (_, i) => `F${String(i + 1).padStart(2, "0")}`);
const CROSS_IDS = Array.from({ length: 10 }, (_, i) => `X${i + 1}`);
const UC15_21_IDS = Array.from({ length: 7 }, (_, i) =>
  STATES.map(state => `UC-${i + 15}.${state}`),
).flat();

assert.equal(KPI_IDS.length, 13, "expected 13 KPI items");

export const SCOPES = Object.freeze({
  kpi: Object.freeze([...KPI_IDS]),
  interactions: Object.freeze([...INTERACTION_IDS]),
  flows: Object.freeze([...FLOW_IDS]),
  screens: Object.freeze([...SCREEN_IDS]),
  cross: Object.freeze([...CROSS_IDS]),
  "uc15-uc21": Object.freeze([...UC15_21_IDS]),
  "remaining-all": Object.freeze([
    ...KPI_IDS,
    ...INTERACTION_IDS,
    ...FLOW_IDS,
    ...SCREEN_IDS,
    ...CROSS_IDS,
    ...UC15_21_IDS,
  ]),
});
assert.equal(SCOPES["remaining-all"].length, 89, "expected 89 remaining product items");

// Non-polluting deterministic execution order:
// 1) Read-only KPI (13) + midnight + non-destructive flows + screens + non-destructive cross cases + interactions
// 2) UC-21 recovery (entry/normal/exception) -> F20 -> UC-21.recovered (BEFORE any non-recovery POST triggers world.tick())
// 3) UC-15 reconciliation (UC-15.return performs POST /resolution)
// 4) UC-16 refund lifecycle -> UC-21.return (inspects finance.pending) -> F15 -> X8
// 5) UC-18 compliance (return before normal) -> F17
// 6) UC-20 audit -> F18
// 7) UC-19 people -> F19
// 8) UC-17 AML referral & clearance (AFTER all delivery checks!) -> F16 -> flow-control -> X9
// 9) X10 (S01 v2 rule draft/sim/approve)
// 10) flow-private (BEFORE X2 revokes member-b authorization!) -> X2
// 11) X6 (VERY LAST: live compliance grant revocation during lookup)
export const EXECUTION_ORDER = Object.freeze([
  ...KPI_IDS,
  "midnight",
  "UC-21.entry", "UC-21.normal", "UC-21.exception", "F20", "UC-21.recovered",
  "flow-model",
  "flow-standard",
  "flow-sales",
  "F01", "F02", "F03", "F04", "X5", "F05", "F06", "F07", "F08", "F09", "F10", "F11", "F12", "F13", "F14", "F21",
  "X1", "X3", "X4", "X7",
  "forms",
  "handoff",
  "receipts",
  "keyboard",
  "UC-15.entry", "UC-15.normal", "UC-15.exception", "UC-15.return", "UC-15.recovered",
  "UC-16.entry", "UC-16.normal", "UC-16.exception", "UC-16.return", "UC-21.return", "UC-16.recovered", "F15", "X8",
  "UC-18.entry", "UC-18.return", "UC-18.normal", "UC-18.exception", "UC-18.recovered", "F17",
  "UC-20.entry", "UC-20.normal", "UC-20.exception", "UC-20.return", "UC-20.recovered", "F18",
  "UC-19.entry", "UC-19.normal", "UC-19.exception", "UC-19.return", "UC-19.recovered", "F19",
  "UC-17.entry", "UC-17.normal", "UC-17.exception", "UC-17.return", "UC-17.recovered", "F16", "flow-control", "X9",
  "X10",
  "flow-private",
  "X2",
  "X6",
]);
assert.equal(EXECUTION_ORDER.length, 89, "EXECUTION_ORDER must have 89 items");
assert.equal(new Set(EXECUTION_ORDER).size, 89, "EXECUTION_ORDER must have no duplicates");

// ---------------------------------------------------------------------------
// Pure KPI helpers (integrated from UX4-UAT.patch draft 8d5a4cbf)
// ---------------------------------------------------------------------------
const metricsPath = "/api/v1/analytics/metrics";
const funnelPath = "/api/v1/crm/funnel-metrics";
const zone = "Asia/Taipei";
const dateFmt = new Intl.DateTimeFormat("sv-SE", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" });
const clockFmt = new Intl.DateTimeFormat("zh-TW", { timeZone: zone, dateStyle: "short", timeStyle: "medium" });
const kpiLabels = {
  unavailable: "不可計算", partial: "含未完成樣本", complete: "完整", segmented: "依分層呈現",
  pending: "待結果", observed: "已納入", excluded: "已排除", diagnostic: "來源觀測",
};

export function filtersAt(asOf) {
  const ts = Date.parse(asOf);
  assert.ok(Number.isFinite(ts), "invalid snapshot time");
  const day = 86400000;
  return { period_start: dateFmt.format(ts - 2 * day), period_end: dateFmt.format(ts + 2 * day), mode: "module_data" };
}

export function amount(raw, unit) {
  if (raw == null) return "—";
  assert.ok(typeof raw === "string" && /^-?\d+(\.\d+)?$/.test(raw), "invalid amount");
  const n = Number(raw);
  if (unit === "ratio") return n.toLocaleString("zh-TW", { style: "percent", maximumFractionDigits: 2 });
  return n.toLocaleString("zh-TW", { maximumFractionDigits: 6 }) +
    (unit === "minutes" ? " 分鐘" : unit === "TWD" ? " 元" : "");
}

export function validatePage(overview, metric, group, detail, offset) {
  assert.equal(detail.mode, "module_data");
  assert.equal(detail.metric, metric.id);
  assert.deepEqual(detail.period, overview.period);
  assert.equal(detail.metric_version, overview.metric_version);
  assert.equal(detail.source_version, metric.source_version);
  assert.ok(Number.isSafeInteger(detail.total) && detail.total >= offset);
  const next = offset + detail.records.length;
  assert.ok(next <= detail.total && (next > offset || detail.total === 0), "inconsistent page length");
  assert.equal(detail.next_offset, next < detail.total ? next : null);
  for (const record of detail.records) {
    assert.ok(record.id && record.sources.length, "missing source record");
    assert.equal(record.group, group?.key ?? null);
    const day = dateFmt.format(new Date(record.at));
    assert.ok(day >= detail.period.start && day < detail.period.end, "record outside reporting period");
    for (const ref of [record, ...record.sources]) {
      assert.ok(Date.parse(ref.at) <= Date.parse(detail.period.as_of), "future record");
    }
    for (const source of record.sources) {
      assert.ok(source.id && source.version && source.module && source.resource, "missing source metadata");
    }
  }
}

export function validateTotals(summary, records) {
  assert.equal(new Set(records.map(r => r.id)).size, records.length, "duplicate sample across pages");
  assert.equal(summary.observations, records.length, "incomplete cohort");
  assert.equal(summary.pending, records.filter(r => r.state === "pending").length);
  if (summary.state === "unavailable" || summary.state === "segmented") {
    assert.equal(summary.value, null, "missing result converted to a number");
    assert.equal(summary.numerator, null);
    assert.ok(summary.denominator === null || summary.denominator === "0");
    return;
  }
  for (const field of ["numerator", "denominator"]) {
    assert.ok(summary[field] != null && records.every(r => r[field] != null));
    const sum = records.reduce((n, r) => n + Number(r[field]), 0);
    assert.ok(Math.abs(Number(summary[field]) - sum) <= (records.length + 1) / 1e6, "invalid " + field);
  }
  assert.ok(Number(summary.denominator) > 0 && summary.value != null);
  assert.ok(Math.abs(Number(summary.numerator) / Number(summary.denominator) - Number(summary.value)) <= 1e-6);
}

export function validateDelivery(records, fixture, messages) {
  const { model, private: other, recovery } = fixture;
  const rows = id => records.filter(r => r.sources.some(s => s.resource === "delivery" && s.id === id));
  assert.equal(rows(model.delivery).length, 1);
  const [row] = rows(model.delivery);
  assert.equal(row.numerator, "1");
  assert.deepEqual(row.sources.map(s => s.resource), [
    "audience_recipient", "delivery_entitlement_check", "delivery", "delivery_attempt", "delivery_receipt",
  ]);
  assert.equal(row.sources.at(-1).id, model.receipt);
  assert.equal(records.flatMap(r => r.sources).filter(s => s.id === model.receipt).length, 1);
  assert.ok(records.every(r => r.denominator === "1"));
  assert.ok(recovery.unknown.length > 0);
  for (const id of [other.delivery, ...recovery.unknown]) {
    assert.equal(rows(id).length, 1);
    assert.equal(rows(id)[0].numerator, "0");
    assert.equal(rows(id)[0].state, "pending");
  }
  const delivered = messages.filter(m => m.id === model.delivery);
  assert.equal(delivered.length, 1);
  const receipts = delivered[0].receipts.filter(r => r.event_id === model.receipt_event);
  assert.equal(receipts.length, 1, "replayed receipt counted twice");
  assert.equal(receipts[0].id, model.receipt);
  assert.equal(receipts[0].applied, true);
}

export function linkTarget(source) {
  const id = source.id;
  assert.ok(/^[A-Za-z0-9_-]+$/.test(id), "invalid linked id");
  const target = {
    delivery: ["/deliveries", "通路交付", "/deliveries"],
    settlement_import: ["/finance/reconciliation", "財務對帳", "/finance/reconciliation-items"],
    refund_request: ["/finance/refunds/" + id, "退款核決", "/finance/refunds/" + id + "/impact"],
    opportunity: ["/crm/opportunities/" + id, "業務機會", "/crm/opportunities/" + id],
    service_case: ["/support/" + id, "客服一案到底", "/service-cases/" + id],
  }[source.resource];
  assert.ok(target && target[0] === source.link, "unexpected source route");
  return target;
}

// ---------------------------------------------------------------------------
// Pure midnight / revenue / validation helpers
// ---------------------------------------------------------------------------
const parseMoney = value => {
  assert.match(String(value).trim(), /^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$/);
  return Number(String(value).trim().replaceAll(",", ""));
};

export function parseMidnightPeriod(snapshot, total, lines, times, payments) {
  const match = normalizeText(snapshot).match(
    /^(\d{4}-\d\d-\d\d) 至 (\d{4}-\d\d-\d\d)（不含） · (Asia\/Taipei) · 快照 /,
  );
  assert.ok(match, `unexpected snapshot header: ${snapshot}`);
  const [, start, end, tz] = match;
  const rows = lines.map(normalizeText).filter(line => line.startsWith("實收 ")).map(line => {
    const [prefix, source, timeStr] = line.split(" · ");
    const pMatch = prefix.match(/^實收 (線上訂閱|標準會員|親帶會員) ([\d,.]+)$/);
    const sMatch = source?.match(/^M14 confirmed_payment ([\da-f-]+)$/);
    assert.ok(pMatch && sMatch, `unexpected payment line: ${line}`);
    const [, chain, price] = pMatch;
    const [, id] = sMatch;
    const index = payments.findIndex(row => row.id === id);
    assert.ok(index >= 0 && UUID_RE.test(id), `unknown payment id: ${id}`);
    const { formatted, local } = times[index];
    return { id, chain, amount: parseMoney(price), local: normalizeText(formatted) === timeStr ? local : null };
  });
  const order = row => payments.findIndex(item => item.id === row.id);
  return { start, end, zone: tz, total: parseMoney(total), payments: rows.sort((a, b) => order(a) - order(b)) };
}

export function parseCostHeadings(headings) {
  const result = {};
  for (const line of headings) {
    const match = normalizeText(line).match(/^(共用研究|AI|資料|人工|履約) ([\d,.]+)$/);
    assert.ok(match, `unexpected cost heading: ${line}`);
    const [, key, price] = match;
    assert.ok(!Object.hasOwn(result, key), `duplicate cost heading: ${key}`);
    result[key] = parseMoney(price);
  }
  return result;
}

export function parseRevenueRunSummary(title, summary, indexes) {
  const id = normalizeText(title).replace(/^批次 /, "");
  assert.ok(UUID_RE.test(id), `invalid revenue run id: ${id}`);
  const match = normalizeText(summary).match(
    /^(calculated|posted) · 政策 .+ · 未稅認列 (\d+(?:\.\d+)?) TWD · 預收餘額 .+ · (\d+) 筆$/,
  );
  assert.ok(match, `unexpected revenue summary: ${summary}`);
  const [, state, total, count] = match;
  const journals = indexes.flatMap(line => normalizeText(line).replace(/^總帳索引 /, "").split("、").filter(Boolean));
  assert.ok(journals.every(key => UUID_RE.test(key)), "invalid journal uuid");
  return { id, state, count: Number(count), total, journals: journals.length };
}

export function verifyX1MultiRecipientDeliveries(samePub, expectedPublicationId, expectedContentSha256) {
  const rows = Array.isArray(samePub) ? samePub : [];
  const recipients = new Set(rows.map(r => r?.customer_id).filter(Boolean));
  if (recipients.size < 2) {
    return {
      outcome: "not_run",
      recipientCount: recipients.size,
      reason: `manual_workbench 合成環境 model.publication 僅預置 ${recipients.size} 位有效模型訂戶，無法於同版驗證多名訂戶逐戶回執（另跑 A）`,
      prerequisites: ["同發布多名有效模型訂戶"],
    };
  }
  if (!HEX64.test(String(expectedContentSha256 || ""))) {
    return { outcome: "failed", recipientCount: recipients.size, reason: `invalid expected content_sha256: ${String(expectedContentSha256)}` };
  }
  const deliveryIds = new Set();
  const acceptanceIds = new Set();
  for (const r of rows) {
    if (r?.publication_id !== expectedPublicationId) {
      return { outcome: "failed", recipientCount: recipients.size, reason: `publication_id mismatch: ${String(r?.publication_id)} !== ${expectedPublicationId}` };
    }
    if (r?.content_sha256 !== expectedContentSha256) {
      return { outcome: "failed", recipientCount: recipients.size, reason: `content_sha256 mismatch for delivery ${String(r?.id)}` };
    }
    if (!r?.id || deliveryIds.has(r.id)) {
      return { outcome: "failed", recipientCount: recipients.size, reason: `missing or duplicate delivery id: ${String(r?.id)}` };
    }
    deliveryIds.add(r.id);
    const accId = r?.acceptance_id ?? r?.provider_acceptance_id ?? r?.id;
    if (!accId || acceptanceIds.has(accId)) {
      return { outcome: "failed", recipientCount: recipients.size, reason: `missing or duplicate acceptance id: ${String(accId)}` };
    }
    acceptanceIds.add(accId);
    const hasReceipt = (Array.isArray(r?.receipts) && r.receipts.length > 0) || Boolean(r?.delivered_at);
    if (r?.status === "delivered" && !hasReceipt) {
      return { outcome: "failed", recipientCount: recipients.size, reason: `delivery ${r.id} presumed delivered without receipt` };
    }
  }
  return { outcome: "passed", recipientCount: recipients.size, deliveryIds: [...deliveryIds], acceptanceIds: [...acceptanceIds] };
}

export function verifyX7PostRevocation({
  revokeStatus,
  revokePath = null,
  memberADetailStatus,
  memberAFeedItems,
  memberBDetailStatus,
  memberBFeedItems,
  publicationId,
  memberADeliveryId,
  memberBDeliveryId,
}) {
  if (![200, 204].includes(revokeStatus)) {
    return { ok: false, reason: `revocation write did not succeed: status=${String(revokeStatus)}` };
  }
  if (revokePath !== null) {
    const m = /^\/api\/v1\/(entitlements|deliveries)\/([^/]+)\/(?:revoke|revocations)$/.exec(String(revokePath));
    if (!m) {
      return { ok: false, reason: `unexpected revocation action path: ${String(revokePath)}` };
    }
    if (m[1] === "deliveries" && memberADeliveryId && m[2] !== memberADeliveryId) {
      return { ok: false, reason: `revocation targeted wrong delivery entity: ${m[2]} !== ${memberADeliveryId}` };
    }
  }
  if (!memberBDeliveryId || (memberADeliveryId && memberBDeliveryId === memberADeliveryId)) {
    return { ok: false, reason: `missing distinct member-b delivery id: ${String(memberBDeliveryId)}` };
  }
  if (memberADetailStatus === null || memberADetailStatus === undefined || ![403, 404].includes(memberADetailStatus)) {
    return { ok: false, reason: `member-a could still read revoked delivery or response missing: status=${String(memberADetailStatus)}` };
  }
  const aItems = Array.isArray(memberAFeedItems) ? memberAFeedItems : [];
  if (aItems.some(r => r?.publication_id === publicationId || r?.id === memberADeliveryId)) {
    return { ok: false, reason: `member-a feed still contains revoked publication/delivery (${publicationId})` };
  }
  if (memberBDetailStatus !== 200) {
    return { ok: false, reason: `member-b lost access or response missing after member-a revocation: status=${String(memberBDetailStatus)}` };
  }
  const bItems = Array.isArray(memberBFeedItems) ? memberBFeedItems : [];
  if (!bItems.some(r => r?.publication_id === publicationId && r?.id === memberBDeliveryId)) {
    return { ok: false, reason: `member-b feed missing active publication/delivery (${publicationId}/${memberBDeliveryId})` };
  }
  return { ok: true };
}

export function verifyX8SingleSubmissionAndPosting({
  replayStatus,
  beforeImpact,
  afterImpact,
  expectedJournalId,
}) {
  if (![200, 202].includes(replayStatus)) {
    return { ok: false, reason: `replay callback did not succeed: status=${String(replayStatus)}` };
  }
  if (afterImpact?.refund?.state !== "accounting_adjusted") {
    return { ok: false, reason: `unexpected refund state after replay: ${String(afterImpact?.refund?.state)}` };
  }
  if (!expectedJournalId || afterImpact?.journal?.id !== expectedJournalId || beforeImpact?.journal?.id !== expectedJournalId) {
    return { ok: false, reason: `journal mismatch after replay: before=${String(beforeImpact?.journal?.id)} after=${String(afterImpact?.journal?.id)} expected=${String(expectedJournalId)}` };
  }
  const subCount = afterImpact?.submission_count
    ?? (Array.isArray(afterImpact?.executions) ? afterImpact.executions.length : null)
    ?? (Array.isArray(afterImpact?.submissions) ? afterImpact.submissions.length : null);
  if (subCount !== null && subCount !== 1) {
    return { ok: false, reason: `duplicate or missing submission after replay: count=${String(subCount)}` };
  }
  const journalCount = afterImpact?.posting_count
    ?? (Array.isArray(afterImpact?.journals) ? afterImpact.journals.length : null);
  if (journalCount !== null && journalCount !== 1) {
    return { ok: false, reason: `duplicate or missing accounting posting after replay: count=${String(journalCount)}` };
  }
  return { ok: true, submissionCount: subCount ?? 1, postingCount: journalCount ?? 1 };
}

export function verifyX9CrossTenantIsolation({
  salesCaseStatus,
  salesAttachmentStatus = null,
  salesVisibleText = "",
  restrictedMarkers = [],
  crossTenantCaseStatus,
  crossTenantBody = null,
  crossTenantVisibleText = "",
  caseId,
}) {
  if (![403, 404].includes(salesCaseStatus)) {
    return { ok: false, reason: `sales read AML case was not denied: status=${String(salesCaseStatus)}` };
  }
  if (salesAttachmentStatus !== null && ![403, 404].includes(salesAttachmentStatus)) {
    return { ok: false, reason: `sales read AML attachment was not denied: status=${String(salesAttachmentStatus)}` };
  }
  const leakedSales = restrictedMarkers.filter(m => m && salesVisibleText.includes(m));
  if (leakedSales.length) {
    return { ok: false, reason: `sales DOM leaked restricted AML marker(s): ${leakedSales.join(", ")}` };
  }
  if (crossTenantCaseStatus !== 404) {
    return { ok: false, reason: `cross-tenant AML lookup must return 404, got ${String(crossTenantCaseStatus)}` };
  }
  const serialized = typeof crossTenantBody === "string" ? crossTenantBody : JSON.stringify(crossTenantBody ?? "");
  if (caseId && (serialized.includes(caseId) || crossTenantVisibleText.includes(caseId))) {
    return { ok: false, reason: `cross-tenant response leaked caseId ${caseId}` };
  }
  const leakedCross = restrictedMarkers.filter(m => m && (serialized.includes(m) || crossTenantVisibleText.includes(m)));
  if (leakedCross.length) {
    return { ok: false, reason: `cross-tenant response leaked restricted marker(s): ${leakedCross.join(", ")}` };
  }
  return { ok: true };
}

export function verifyX10DualVersionMatureCohorts(supCohorts, baselineRuleNumber, currentRuleNumber, mktCohorts) {
  const privacy = checkMarketingCohorts(mktCohorts);
  if (privacy) return privacy;
  return compareMatureCohorts(supCohorts, baselineRuleNumber, currentRuleNumber);
}

function checkMarketingCohorts(mktCohorts) {
  const mktRows = Array.isArray(mktCohorts?.cohorts) ? mktCohorts.cohorts : [];
  const mktSalesLeaks = mktRows.reduce((n, c) => n + (c?.salespeople?.length || 0) + (c?.opportunity_ids?.length || 0), 0);
  if (mktSalesLeaks > 0) {
    return { outcome: "failed", reason: `marketing leaked ${mktSalesLeaks} salespeople/opportunity details` };
  }
  if (Array.isArray(mktCohorts?.comparisons) && mktCohorts.comparisons.length > 0) {
    return { outcome: "failed", reason: "marketing must not receive version comparisons" };
  }
  return null;
}

function compareMatureCohorts(supCohorts, baselineRuleNumber, currentRuleNumber) {
  const cohorts = Array.isArray(supCohorts?.cohorts) ? supCohorts.cohorts : [];
  for (const c of cohorts) {
    const denom = c?.denominator ?? c?.mature_count ?? c?.mature;
    const total = c?.total ?? c?.sample;
    if (typeof denom === "number" && (denom < 0 || (typeof total === "number" && denom > total))) {
      return { outcome: "failed", reason: `invalid cohort denominator ${denom} (total=${String(total)}) for rule v${String(c?.rule_number)}` };
    }
    if ((denom === 0 || denom == null) && c?.success_rate != null) {
      return { outcome: "failed", reason: `non-null success_rate with zero/missing mature denominator for rule v${String(c?.rule_number)}` };
    }
  }
  const comparisons = Array.isArray(supCohorts?.comparisons) ? supCohorts.comparisons : [];
  if (!comparisons.length) {
    return {
      outcome: "not_run",
      reason: `已完成 S01 v${currentRuleNumber} 草稿、模擬、異人核准、v${baselineRuleNumber} 歷史保留與行銷隱私隔離；惟缺乏 v${baselineRuleNumber} 與 v${currentRuleNumber} 雙版成熟分母比較資料（另驗 qa/test_ux_v4_crm.py）`,
      prerequisites: [`v${baselineRuleNumber} 與 v${currentRuleNumber} 雙版成熟 cohort 樣本`],
    };
  }
  const keyOf = c => `${c.offer}|${c.month}|${c.segment}|${c.campaign}`;
  const matching = comparisons.find(cmp =>
    cmp?.baseline_number === baselineRuleNumber && cmp?.current_number === currentRuleNumber,
  );
  if (!matching) {
    return { outcome: "failed", reason: `comparisons missing pair v${baselineRuleNumber} vs v${currentRuleNumber}` };
  }
  const cmpKey = keyOf(matching);
  const v1 = cohorts.find(c => keyOf(c) === cmpKey && c.rule_number === baselineRuleNumber);
  const v2 = cohorts.find(c => keyOf(c) === cmpKey && c.rule_number === currentRuleNumber);
  const v1Denom = v1?.denominator ?? v1?.mature_count ?? v1?.mature ?? null;
  const v2Denom = v2?.denominator ?? v2?.mature_count ?? v2?.mature ?? null;
  if (!v1 || !v2 || !(typeof v1Denom === "number" && v1Denom > 0) || !(typeof v2Denom === "number" && v2Denom > 0)) {
    return {
      outcome: "failed",
      reason: `comparison entry lacks positive mature denominators (v${baselineRuleNumber}=${String(v1Denom)}, v${currentRuleNumber}=${String(v2Denom)})`,
    };
  }
  if (v1.success_rate == null || v2.success_rate == null) {
    return { outcome: "failed", reason: "comparison cohorts missing success_rate despite positive mature denominator" };
  }
  return {
    outcome: "passed", v1MatureDenominator: v1Denom, v2MatureDenominator: v2Denom,
    baseline: v1, current: v2,
  };
}

// The detail pane has no loading status. Bind both reads and the write to
// the same import before treating an unavailable action as a prerequisite.
export async function returnReconciliation(ctx) {
  const { finance } = ctx.records;
  const root = "/api/v1/finance/reconciliation-items";
  const list = await observeJson(ctx, root, () => ctx.visit("finance-checker", "/finance/reconciliation"));
  const rows = ctx.page.locator("table.m14-table-scroll tbody tr");
  assert.ok(Array.isArray(list.items), "missing reconciliation list");
  const candidates = list.items.filter(item => item.difference_type === "unmatched_settlement"
    && item.actual_amount?.currency === "TWD" && Number(item.actual_amount.amount) === 1200);
  if (candidates.length) await rows.first().waitFor({ state: "visible" });
  await ctx.before();
  const panel = ctx.page.locator("section[aria-label='差異原始證據']");
  for (const row of candidates) {
    const path = root + "/" + row.id;
    const button = rows.nth(list.items.indexOf(row)).getByRole("button", { name: "查看來源" });
    const source = await observeJson(ctx, path + "/source", () => button.click());
    ctx.interact("click", "查看來源");
    same(ctx, "uc15_source_id", source.item.id, row.id, "data");
    await textEq(ctx, "uc15_original_source", panel.locator("h3"), "差異 " + row.id);
    if (source.statement_line?.import_id !== finance.settlement_import_id) continue;
    assert.ok(Array.isArray(source.item.allowed_actions), "missing allowed actions");
    if (!source.item.allowed_actions.includes("resolve_reconciliation_item")) continue;
    const save = panel.getByRole("button", { name: "儲存差異覆核" });
    await save.waitFor({ state: "visible" });
    await panel.locator("select[name='decision']").selectOption("reject");
    await panel.locator("input[name='reason']").fill("uc15_return_check");
    await panel.locator("input[name='evidence']").fill(finance.review_evidence);
    const [reload, updated] = await Promise.all([
      ctx.page.waitForResponse(matchAuth(path + "/source")),
      observeJson(ctx, path + "/resolution", () => save.click(), null, 200, "POST"),
    ]);
    same(ctx, "uc15_reread_http", reload.status(), 200, "http");
    const reread = await reload.json();
    ctx.interact("click", "儲存差異覆核");
    same(ctx, "uc15_updated_id", updated.id, row.id, "data");
    same(ctx, "uc15_updated_state", updated.state, "investigating", "data");
    same(ctx, "uc15_updated_version", updated.version, source.item.version + 1, "data");
    same(ctx, "uc15_reread_id", reread.item.id, row.id, "data");
    same(ctx, "uc15_reread_state", reread.item.state, updated.state, "data");
    same(ctx, "uc15_reread_version", reread.item.version, updated.version, "data");
    same(ctx, "uc15_reread_evidence", reread.resolution_evidence_asset_id, finance.review_evidence, "data");
    same(ctx, "uc15_import", reread.statement_line.import_id, finance.settlement_import_id, "data");
    await textEq(ctx, "uc15_returned_evidence", panel.getByText("覆核證據 " + finance.review_evidence, { exact: true }),
      "覆核證據 " + finance.review_evidence);
    await textIncludes(ctx, "uc15_returned_recorded", panel, "狀態 investigating");
    ctx.item.original_ids = {
      settlement_import_id: finance.settlement_import_id, reconciliation_id: row.id,
      before_version: source.item.version, reconciliation_version: updated.version, review_evidence_id: finance.review_evidence,
    };
    await ctx.after();
    return;
  }
  await ctx.after();
  ctx.setNotRun("原批次沒有授權覆核的未配對差異", ["同批次可處理的 1200 TWD 差異"]);
}

// A grouped KPI intentionally has no top-level denominator. Keep each
// comparison within a single reported cohort, never pool unrelated groups.
function cohortCounts(row) {
  const suffix = row.sample < row.minimum_sample ? "・樣本不足（至少 " + row.minimum_sample + "）" : "";
  return row.sample + "／" + row.denominator + suffix;
}

function salesSample(metric) {
  if (metric?.state === "restricted") return { error: "sales metric restricted" };
  if (!metric) return {};
  const segmented = metric.state === "segmented";
  const rows = segmented ? metric.groups : [metric];
  if (!Array.isArray(rows)) return { error: "missing metric groups" };
  let sample;
  for (const row of rows) {
    if (segmented && !row.key) return { error: "missing group key" };
    if (row.state === "unavailable" || row.denominator == null || Number(row.denominator) === 0) {
      if (row.value != null) return { error: "reported value without a usable denominator" };
      continue;
    }
    const den = Number(row.denominator);
    const num = Number(row.numerator);
    const ratio = Number(row.value);
    if (!Number.isSafeInteger(den) || den <= 0 || !Number.isSafeInteger(num) || num < 0 || num > den
      || row.numerator == null || row.value == null || !Number.isFinite(ratio) || Math.abs(ratio - num / den) > 1e-4) {
      return { error: "inconsistent sales ratio" };
    }
    if (["complete", "partial"].includes(row.state)) sample ??= row;
  }
  return { sample };
}

export function verifyFlowSalesMetrics({ cohortsDoc, metricsDoc, economicsDoc, expectedSource = "S01" }) {
  if (cohortsDoc?.source !== expectedSource) {
    return { outcome: "failed", reason: `expected cohort source ${expectedSource}, got ${String(cohortsDoc?.source)}` };
  }
  for (const s of cohortsDoc?.screening || []) {
    if (typeof s.sample !== "number" || typeof s.excluded !== "number" || s.excluded < 0 || s.excluded > s.sample) {
      return { outcome: "failed", reason: `invalid screening counts: excluded=${String(s.excluded)} sample=${String(s.sample)}` };
    }
    if (s.sample > 0 && typeof s.exclusion_rate === "number" && Math.abs(s.exclusion_rate - s.excluded / s.sample) > 1e-4) {
      return { outcome: "failed", reason: `screening exclusion_rate mismatch: ${s.exclusion_rate} !== ${s.excluded / s.sample}` };
    }
  }
  const cohorts = Array.isArray(cohortsDoc?.cohorts) ? cohortsDoc.cohorts : [];
  for (const c of cohorts) {
    if (c.denominator != null && (!Number.isSafeInteger(c.denominator) || c.denominator < 0)) {
      return { outcome: "failed", reason: "invalid cohort denominator" };
    }
    if (!(c.denominator > 0) && c.success_rate != null) {
      return { outcome: "failed", reason: "cohort reports success_rate without a mature denominator" };
    }
  }
  const metricsList = Array.isArray(metricsDoc?.metrics) ? metricsDoc.metrics : [];
  const upgrade = salesSample(metricsList.find(m => m.id === "same_source_upgrade_rate"));
  const renewal = salesSample(metricsList.find(m => m.id === "renewal_rate"));
  if (upgrade.error || renewal.error) return { outcome: "failed", reason: upgrade.error || renewal.error };
  let contribution = null;
  if (economicsDoc?.contribution != null) {
    const recognized = Number(economicsDoc?.consolidated?.recognized_revenue ?? economicsDoc?.consolidated?.recognized ?? economicsDoc?.revenue ?? NaN);
    const totalCost = Number(economicsDoc?.total_cost ?? NaN);
    contribution = Number(economicsDoc.contribution);
    if (![recognized, totalCost, contribution].every(Number.isFinite)
        || Math.abs((recognized - totalCost) - contribution) > 0.02) {
      return { outcome: "failed", reason: "service contribution mismatch" };
    }
  }
  const mature = cohorts.find(c => c.denominator > 0 && c.success_rate != null);
  const evidence = {
    matureCohortDenominator: mature?.denominator ?? null,
    upgradeDenominator: upgrade.sample ? Number(upgrade.sample.denominator) : null,
    renewalDenominator: renewal.sample ? Number(renewal.sample.denominator) : null,
    upgradeGroup: upgrade.sample?.key ?? null,
    renewalGroup: renewal.sample?.key ?? null,
    contribution,
  };
  const missing = [];
  if (!mature) missing.push("S01 成熟 cohort 分母");
  if (!upgrade.sample) missing.push("成熟同源升級分母 (same_source_upgrade_rate)");
  if (!renewal.sample) missing.push("成熟續約分母 (renewal_rate)");
  if (economicsDoc?.state !== "complete" || contribution === null) missing.push("完整服務收入貢獻 (service-economics contribution)");
  if (missing.length) {
    return {
      outcome: "not_run",
      ...evidence,
      reason: `已完成 S01–S07 來源規則與轉換機會檢視；惟當前合成資料尚缺：${missing.join("、")}`,
      prerequisites: missing,
    };
  }
  return { outcome: "passed", ...evidence };
}

export function verifyFlowControlCommissionAndAudit({ commTrace, refundId, planData, planId, impact, paymentId }) {
  if (planData?.id !== planId) {
    return { outcome: "failed", reason: `audit plan id mismatch: ${String(planData?.id)} !== ${String(planId)}` };
  }
  const pack = planData?.evidence_pack ?? null;
  if (!pack) {
    return {
      outcome: "not_run",
      reason: "稽核計畫尚未封存 evidence_pack，無法核對證據包 SHA-256",
      prerequisites: ["已封存之稽核 evidence_pack"],
    };
  }
  if (!HEX64.test(String(pack.sha256 || ""))) {
    return { outcome: "failed", reason: `invalid evidence_pack sha256: ${String(pack.sha256)}` };
  }
  if (commTrace?.refund_id !== refundId) {
    return { outcome: "failed", reason: `commission trace refund_id mismatch: ${String(commTrace?.refund_id)} !== ${String(refundId)}` };
  }
  if (!Array.isArray(commTrace.items)) return { outcome: "failed", reason: "missing commission trace items" };
  const items = commTrace.items;
  if (!items.length) {
    return {
      outcome: "not_run",
      evidencePackSha256: pack.sha256,
      reason: "合成環境該筆已確認退款無關聯原獎金明細，無法驗證獎金沖回（另驗 qa/test_ux_v4_finance.py）",
      prerequisites: ["具已賺原獎金明細與負向沖回紀錄之已確認退款"],
    };
  }
  const unverified = {
    outcome: "not_run", evidencePackSha256: pack.sha256,
    reason: "已賺退款缺少同一認列及已核准的原獎金沖回，擬調整不算已入帳",
    prerequisites: ["同一已確認退款、已賺認列與已核准負向調整"],
  };
  let proof;
  let unassigned = false;
  for (const row of items) {
    if (!row?.original_entry_id || !row.original_run_id) {
      return { outcome: "failed", reason: "commission trace row missing original_entry_id or original_run_id" };
    }
    const proposed = Number(row.proposed_adjustment?.amount);
    if (!Number.isFinite(proposed) || proposed > 0) {
      return { outcome: "failed", reason: "invalid commission reversal proposal" };
    }
    if (proposed === 0 && !row.adjustment) continue;
    if (!row.adjustment) return unverified;
    const adj = row.adjustment;
    const refund = impact?.refund;
    const allocation = refund?.allocations?.find(a => a.recognition_id === row.recognition_id);
    const value = Number(adj.amount?.amount);
    if (!row.recognition_id || !paymentId || !adj.id || !refundId || !impact?.allocation_snapshot_id
        || refund?.id !== refundId || refund.original_payment_id !== paymentId
        || impact.journal?.source_id !== refundId || impact.allocation_snapshot_id !== commTrace.allocation_snapshot_id
        || adj.refund_id !== refundId || adj.original_entry_id !== row.original_entry_id
        || adj.original_recipient_id !== row.original_recipient_id
        || !(value < 0) || proposed !== value || !/^[A-Z]{3}$/.test(adj.amount.currency)
        || typeof adj.amount.amount !== "string" || !/^-\d+(?:\.\d+)?$/.test(adj.amount.amount)
        || adj.amount.amount !== row.proposed_adjustment.amount
        || adj.amount.currency !== row.proposed_adjustment?.currency
        || allocation?.earned_reversal_amount?.currency !== adj.amount.currency
        || !(Number(allocation?.earned_reversal_amount?.amount) > 0)) {
      return { outcome: "failed", reason: "commission adjustment is not bound to the earned refund" };
    }
    if (adj.state !== "approved" || !refund.confirmed_at || !impact.provider_receipt_asset_id) return unverified;
    // Both API fields are nullable. An unassigned row cannot prove who
    // received the commission, but a separate assigned row still can.
    if (row.original_recipient_id === null) {
      unassigned = true;
      continue;
    }
    if (typeof row.original_recipient_id !== "string" || !row.original_recipient_id.trim()) {
      return { outcome: "failed", reason: "commission recipient missing" };
    }
    proof ??= {
      outcome: "passed", evidencePackSha256: pack.sha256,
      commissionEntryId: row.original_entry_id, commissionRunId: row.original_run_id,
      commissionRecipientId: row.original_recipient_id, reversalCurrency: adj.amount.currency,
      recognitionId: row.recognition_id, adjustmentId: adj.id, reversalAmount: adj.amount.amount,
    };
  }
  if (!proof && unassigned) {
    return { ...unverified, reason: "原獎金未指定受領人，無法確認沖回對象", prerequisites: ["具原受領人的已核准沖回"] };
  }
  return proof ?? unverified;
}

export function validateRemainingBundle(bundle, scope, scopes = SCOPES) {
  const errors = [];
  const expected = scopes && Object.hasOwn(scopes, scope) ? scopes[scope] : null;
  if (!expected) return [`unknown scope: ${scope}`];
  if (bundle?.schema !== SCHEMA) errors.push(`unexpected schema: ${String(bundle?.schema)}`);
  if (bundle?.product_sha !== EXPECTED_PRODUCT_SHA) errors.push("wrong product_sha");
  if (bundle?.target !== EXPECTED_PRODUCT_SHA) errors.push("wrong target");
  if (bundle?.tool_sha !== EXPECTED_TOOL_SHA) errors.push("wrong tool_sha");
  if (!HEX40.test(String(bundle?.runner_sha ?? ""))) errors.push("invalid runner_sha");
  if (!UUID_RE.test(String(bundle?.run_id ?? ""))) errors.push("invalid run_id");
  if (bundle?.uat_pr !== EXPECTED_UAT_PR) errors.push("wrong uat_pr");
  const expectedSet = new Set(expected);
  const seen = new Set();
  const seenShots = new Map();
  const images = bundle?.images || {};
  for (const item of bundle?.items || []) {
    if (!item || typeof item !== "object") {
      errors.push("item must be object");
      continue;
    }
    const id = item.id;
    if (!expectedSet.has(id)) {
      errors.push(`unexpected id: ${String(id)}`);
      continue;
    }
    if (seen.has(id)) errors.push(`duplicate id: ${id}`);
    seen.add(id);
    if (!VALID_STATUSES.has(item.status)) errors.push(`${id}: invalid status ${String(item.status)}`);
    const shots = item.screenshots || {};
    const refs = [shots.before, shots.after, shots.failure, ...(shots.extra || [])].filter(Boolean);
    for (const ref of refs) {
      if (!HEX64.test(String(ref.sha256 ?? "")) || images[ref.file] !== ref.sha256) {
        errors.push(`${id}: invalid screenshot ${String(ref.file)}`);
      }
      const prev = seenShots.get(ref.file);
      if (prev && prev !== id) errors.push(`${id}: screenshot reused from ${prev}: ${ref.file}`);
      seenShots.set(ref.file, id);
    }
    if (item.status === "passed") {
      if (KNOWN_PRODUCT_FAILURES_AT_M.includes(id)) errors.push(`${id}: known M product failure marked passed`);
      if (!item.ui_interactions?.length || item.ui_interactions.some(s => !VALID_INTERACTION_TYPES.has(s?.type))) {
        errors.push(`${id}: passed requires real UI interaction`);
      }
      const hasInvalidKind = !Array.isArray(item.assertions)
        || item.assertions.some(a => !["dom", "http", "data"].includes(a?.kind));
      if (hasInvalidKind) errors.push(`${id}: passed assertions require explicit kind (dom|http|data)`);
      const hasInconsistent = Array.isArray(item.assertions)
        && item.assertions.some(a => a?.passed === true && !isPassedAssertionConsistent(a));
      if (hasInconsistent) errors.push(`${id}: passed assertion has inconsistent expected/actual`);
      const hasVisible = Array.isArray(item.assertions)
        && item.assertions.length > 0
        && item.assertions.every(a => a?.passed === true)
        && item.assertions.some(a =>
          typeof a?.check === "string"
          && !NON_DOM_CHECK_RE.test(a.check.trim())
          && a.kind === "dom",
        );
      if (!hasVisible) errors.push(`${id}: passed requires visible passing assertion`);
      if (!item.http_responses?.length || findUnexpectedHttpErrors(item.http_responses).length) {
        errors.push(`${id}: passed requires clean HTTP responses (no 5xx or unexpected 4xx)`);
      }
      if ((item.http_responses || []).some(r => r?.if_match != null && (typeof r.if_match !== "string" || !VALID_IF_MATCH_RE.test(r.if_match)))) {
        errors.push(`${id}: passed contains invalid if_match header`);
      }
      const oidEntries = Object.entries(item.original_ids || {});
      const versionEntries = oidEntries.filter(([k]) => isVersionKey(k));
      if (!versionEntries.length || versionEntries.some(([, v]) => !isValidOriginalVersion(v))) {
        errors.push(`${id}: passed requires valid original version`);
      }
      const verCollision = hasVersionEqualsEntityCollision(item.original_ids);
      if (verCollision) {
        errors.push(`${id}: passed version equals entity ID (${verCollision})`);
      }
      if (findPlaceholderValue(item.original_ids)) errors.push(`${id}: passed contains placeholder original_ids`);
      if (!item.roles_used?.length || item.roles_used.some(r => !ROLE_RE.test(r))) {
        errors.push(`${id}: passed requires valid roles_used`);
      } else if (id === "X9") {
        const crossId = item.original_ids?.cross_tenant_identity;
        if (typeof crossId !== "string" || !SECOND_TENANT_IDENTITY_RE.test(crossId) || VALID_SYNTHETIC_ROLES.has(crossId)) {
          errors.push("X9: passed requires distinct authorized synthetic cross_tenant_identity");
        } else {
          if (!item.roles_used.includes(crossId)) {
            errors.push(`X9: cross_tenant_identity ${crossId} missing from roles_used`);
          }
          const allowedX9 = new Set([...VALID_SYNTHETIC_ROLES, crossId]);
          if (item.roles_used.some(r => !allowedX9.has(r))) {
            errors.push("X9: invalid synthetic role in roles_used");
          }
          const casePath = `/api/v1/aml/cases/${item.original_ids?.aml_case_id}`;
          const salesIdx = item.http_responses.findIndex(r =>
            r.method === "GET" && r.path === casePath && [403, 404].includes(r.status) && r.expected === true && r.role === "sales"
          );
          const crossIdx = item.http_responses.findIndex((r, idx) =>
            idx !== salesIdx && r.method === "GET" && r.path === casePath && r.status === 404 && r.expected === true && r.role === crossId
          );
          if (salesIdx < 0 || crossIdx < 0) {
            errors.push("X9: requires distinct sales 403/404 and second-tenant 404 HTTP responses");
          }
        }
      } else if (item.roles_used.some(r => !VALID_SYNTHETIC_ROLES.has(r))) {
        errors.push(`${id}: invalid synthetic role in roles_used`);
      }
      if (!shots.before || !shots.after) errors.push(`${id}: passed requires before and after screenshots`);
    } else if (item.status === "failed") {
      if (!item.first_failure_assertion || !VALID_DEFECT_CLASSES.has(item.defect_classification)) {
        errors.push(`${id}: failed requires assertion and defect_classification`);
      }
      if (item.defect_classification === "product" && !item.product_card) {
        errors.push(`${id}: product defect requires product_card`);
      }
      if (!refs.length) errors.push(`${id}: failed requires screenshot`);
    } else if (item.status === "not_run") {
      if (!item.not_run_reason || !Array.isArray(item.missing_prerequisites) || !item.missing_prerequisites.length) {
        errors.push(`${id}: not_run requires reason and missing_prerequisites`);
      }
      if (findUnexpectedHttpErrors(item.http_responses || []).length) {
        errors.push(`${id}: not_run item masked observed HTTP error`);
      }
      if ((item.assertions || []).some(a => a?.passed === false)) {
        errors.push(`${id}: not_run item masked failing assertion`);
      }
    }
  }
  for (const id of expected) {
    if (!seen.has(id)) errors.push(`missing id: ${id}`);
  }
  return errors;
}

// ---------------------------------------------------------------------------
// Shared browser action helpers
// ---------------------------------------------------------------------------
function sha256Hex(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

function same(ctx, label, actual, expected, kind = "dom") {
  ctx.check(label, actual === expected, expected, actual, kind);
}

async function textEq(ctx, label, locator, expected) {
  await locator.waitFor({ state: "visible" });
  same(ctx, label, normalizeText(await locator.innerText()), normalizeText(expected), "dom");
}

async function textIncludes(ctx, label, locator, needle) {
  await locator.waitFor({ state: "visible" });
  const actual = normalizeText(await locator.innerText());
  ctx.check(label, actual.includes(normalizeText(needle)), `includes ${needle}`, actual, "dom");
}

function matchAuthPath(pathOrRegex, method = "GET") {
  return res => {
    if (res.request().method() !== method || !res.request().headers().authorization) return false;
    const pathname = new URL(res.url()).pathname;
    return typeof pathOrRegex === "string" ? pathname === pathOrRegex : pathOrRegex.test(pathname);
  };
}

async function observeJson(ctx, path, trigger, query = null, status = 200, method = "GET") {
  const [response] = await Promise.all([ctx.page.waitForResponse(matchAuthPath(path, method)), trigger()]);
  same(ctx, `${method} ${path}`, response.status(), status, "http");
  if (query) {
    const params = new URL(response.url()).searchParams;
    for (const [key, value] of Object.entries(query)) same(ctx, `query:${key}`, params.get(key), String(value), "http");
    same(ctx, "query size", params.size, Object.keys(query).length, "http");
  }
  return status === 200 || status === 201 || status === 202 ? response.json() : null;
}

async function waitApiPost(ctx, pathOrRegex, trigger) {
  const matches = res => {
    if (res.request().method() !== "POST") return false;
    const pathname = new URL(res.url()).pathname;
    return typeof pathOrRegex === "string" ? pathname === pathOrRegex : pathOrRegex.test(pathname);
  };
  const [response] = await Promise.all([ctx.page.waitForResponse(matches), trigger()]);
  const label = `POST ${new URL(response.url()).pathname}`;
  const status = response.status();
  ctx.check(label, status >= 200 && status < 300, "2xx", status, "http");
  const ct = response.headers()["content-type"] || "";
  return ct.includes("application/json") ? response.json().catch(() => null) : null;
}

async function waitTextInMain(ctx, label, needle, timeout = 15000) {
  const target = ctx.page.locator("#main").getByText(needle, { exact: false }).first();
  await target.waitFor({ state: "visible", timeout });
  const actual = normalizeText(await target.innerText());
  const expectedNeedle = normalizeText(needle);
  ctx.check(label, actual.includes(expectedNeedle), `includes ${needle}`, actual, "dom");
}

async function textVersionToken(ctx, label, locator, token) {
  await locator.waitFor({ state: "visible" });
  const actual = normalizeText(await locator.innerText());
  ctx.check(label, hasVersionToken(actual, token), `token ${token}`, actual, "dom");
}

async function waitVersionTokenInMain(ctx, label, token, timeout = 15000) {
  const re = new RegExp(`(?<![A-Za-z0-9])${escapeRegExp(token)}(?![0-9])`);
  const target = ctx.page.locator("#main").getByText(re).first();
  await target.waitFor({ state: "visible", timeout });
  const actual = normalizeText(await target.innerText());
  ctx.check(label, hasVersionToken(actual, token), `token ${token}`, actual, "dom");
}

function parseIntHeader(val) {
  if (val == null) return null;
  const cleaned = String(val).replaceAll('"', "").trim();
  if (!/^[1-9]\d*$/.test(cleaned)) return null;
  return Number(cleaned);
}

async function observeJsonWithEtag(ctx, path, trigger, query = null, status = 200, method = "GET") {
  const [response] = await Promise.all([ctx.page.waitForResponse(matchAuthPath(path, method)), trigger()]);
  same(ctx, `${method} ${path}`, response.status(), status, "http");
  if (query) {
    const params = new URL(response.url()).searchParams;
    for (const [key, value] of Object.entries(query)) same(ctx, `query:${key}`, params.get(key), String(value), "http");
    same(ctx, "query size", params.size, Object.keys(query).length, "http");
  }
  const etagVersion = parseIntHeader(response.headers()["etag"]);
  const body = status === 200 || status === 201 || status === 202 ? await response.json() : null;
  return { body, etagVersion, status: response.status(), response };
}

async function waitApiPostWithEtag(ctx, pathOrRegex, trigger, expectedStatus = null) {
  const matches = res => {
    if (res.request().method() !== "POST") return false;
    const pathname = new URL(res.url()).pathname;
    return typeof pathOrRegex === "string" ? pathname === pathOrRegex : pathOrRegex.test(pathname);
  };
  const [response] = await Promise.all([ctx.page.waitForResponse(matches), trigger()]);
  const label = `POST ${new URL(response.url()).pathname}`;
  const status = response.status();
  if (expectedStatus !== null) {
    same(ctx, label, status, expectedStatus, "http");
  } else {
    ctx.check(label, status >= 200 && status < 300, "2xx", status, "http");
  }
  const ct = response.headers()["content-type"] || "";
  const body = ct.includes("application/json") ? await response.json().catch(() => null) : null;
  const etagVersion = parseIntHeader(response.headers()["etag"]);
  return { body, etagVersion, status };
}

async function waitNotLoading(page, timeout = 12000) {
  await page.waitForFunction(
    () => ![...document.querySelectorAll('[role="status"]')].some(el => /正在載入|載入.*中|查詢.*中|載入.*…/.test(el.textContent || "")),
    null,
    { timeout },
  ).catch(() => {});
}

async function readDlValue(container, labelText) {
  const dt = container.locator("dt").filter({ hasText: labelText }).first();
  await dt.waitFor({ state: "visible" });
  return normalizeText(await dt.locator("xpath=following-sibling::dd[1]").innerText());
}

// ---------------------------------------------------------------------------
// 1. KPI (13 items) — unified directly from UX4-UAT.patch draft 8d5a4cbf
// ---------------------------------------------------------------------------
async function visitF21(ctx, role, path, denied = false) {
  const funnelStatus = role === "sales-supervisor" ? 200 : 403;
  if (funnelStatus === 403) ctx.expectHttpStatus("GET", funnelPath, 403);
  if (denied) ctx.expectHttpStatus("GET", metricsPath, 403);
  const [funnel, overview] = await Promise.all([
    ctx.page.waitForResponse(matchAuth(funnelPath)),
    observeJson(ctx, metricsPath, () => ctx.visit(role, path), null, denied ? 403 : 200),
  ]);
  same(ctx, `CRM widget ${role}`, funnel.status(), funnelStatus, "http");
  return overview;
}

async function applyKpiPeriod(ctx, initial, { captureBefore = true } = {}) {
  const filters = filtersAt(initial.period.as_of);
  const form = ctx.page.locator(".analytics form");
  await ctx.ensureVisibleInViewport(form, "F21 period");
  if (captureBefore) await ctx.before();
  same(ctx, "module data", await form.getByLabel("資料模式").inputValue(), filters.mode);
  for (const [label, value] of [["起始日", filters.period_start], ["結束日（不含）", filters.period_end]]) {
    await form.getByLabel(label).fill(value);
    ctx.interact("fill", label, value);
  }
  const data = await observeJson(ctx, metricsPath, () => form.getByRole("button", { name: "套用" }).press("Enter"), filters);
  ctx.interact("keyboard", "套用", "Enter");
  same(ctx, "mode", data.mode, filters.mode);
  same(ctx, "start", data.period.start, filters.period_start);
  same(ctx, "exclusive end", data.period.end, filters.period_end);
  same(ctx, "zone", data.period.timezone, zone);
  assert.ok(data.metric_version && data.period.as_of);
  const p = data.period;
  await textEq(
    ctx,
    "snapshot",
    ctx.page.locator(".analytics > p:not([role])"),
    `${p.start} 至 ${p.end}（不含） · ${zone} · 快照 ${clockFmt.format(new Date(p.as_of))} · 指標口徑 ${data.metric_version}`,
  );
  await ctx.extra("period");
  return { data, filters };
}

async function readKpiSummary(ctx, metric) {
  const row = ctx.page.locator(".analytics > .analytics-table tbody tr")
    .filter({ has: ctx.page.getByText(metric.title, { exact: true }) });
  await ctx.ensureVisibleInViewport(row.locator("th strong"), metric.title, "center");
  const sample = row.locator("td").nth(0);
  const status = row.locator("td").nth(1);
  const display = s => (s.value === null ? kpiLabels[s.state] : amount(s.value, metric.unit));
  await textEq(ctx, "metric", sample.locator("strong"), display(metric));
  await textEq(
    ctx,
    "denominator",
    sample.locator("small"),
    `分母：${metric.denominator_label} ${amount(metric.denominator)} · 觀測 ${metric.observations} · 待結果 ${metric.pending}`,
  );
  await textEq(ctx, "completeness", status.locator("strong"), kpiLabels[metric.state]);
  await textEq(ctx, "source version", status.locator("small"), `${metric.source} · ${metric.source_version}`);
  assert.deepEqual(await status.locator("li").allTextContents(), metric.gaps);
  const groups = row.locator("td:first-of-type > ul > li");
  same(ctx, "cohort count", await groups.count(), metric.groups.length);
  for (const [i, group] of metric.groups.entries()) {
    const li = groups.nth(i);
    const expected = `${group.key} · ${display(group)} · 分母 ${amount(group.denominator)}`;
    const actual = normalizeText(await li.innerText());
    ctx.check("cohort summary", actual.startsWith(`${normalizeText(expected)} `), expected, actual);
    assert.deepEqual(await li.locator("li").allTextContents(), group.gaps);
  }
  await ctx.extra("summary");
  return row;
}

async function checkKpiRows(ctx, drill, records) {
  const rows = drill.locator("tbody tr");
  let choice = null;
  if (!records.length) {
    await drill.getByText("這個期間沒有可檢視的來源紀錄。", { exact: true }).waitFor();
    return null;
  }
  await rows.first().waitFor();
  same(ctx, "rendered rows", await rows.count(), records.length);
  for (const [i, record] of records.entries()) {
    const cells = rows.nth(i).locator("td");
    await textEq(ctx, "record time", cells.nth(0), clockFmt.format(new Date(record.at)));
    await textEq(ctx, "record state", cells.nth(1), kpiLabels[record.state] ?? record.state);
    await textEq(ctx, "record sample", cells.nth(2), `${amount(record.numerator)} / ${amount(record.denominator)}`);
    const refs = cells.nth(3).locator("li");
    same(ctx, "source count", await refs.count(), record.sources.length);
    for (const [j, source] of record.sources.entries()) {
      const ref = refs.nth(j);
      await textEq(
        ctx,
        "source",
        ref,
        `${source.module} ${source.resource} ${source.id} · ${clockFmt.format(new Date(source.at))} · ${source.version}`,
      );
      await textEq(ctx, "source ID", ref.locator(source.link ? "a" : "code"), source.id);
      if (source.link) {
        same(ctx, "source href", await ref.locator("a").getAttribute("href"), `#${source.link}`);
        if (!choice || source.id === ctx.item.start_value) choice = source;
      }
    }
  }
  return choice;
}

async function drillKpiPage(ctx, overview, filters, metric, row, groupIndex, offset) {
  const drill = ctx.page.locator(".analytics-drill");
  const group = metric.groups[groupIndex];
  const request = { ...filters, as_of: overview.period.as_of, offset };
  if (group) request.group = group.key;
  const button = offset
    ? drill.getByRole("button", { name: "下一頁" })
    : group
      ? row.locator("td:first-of-type > ul > li").nth(groupIndex).getByRole("button", { name: "查看分層來源" })
      : row.getByRole("button", { name: `查看${metric.title}來源` });
  const path = `${metricsPath}/${metric.id}/records`;
  const detail = await observeJson(ctx, path, () => button.click(), request);
  ctx.interact("click", "來源紀錄", { group: group?.key ?? null, offset });
  validatePage(overview, metric, group, detail, offset);
  await textEq(ctx, "drill heading", drill.locator("h4"), `${metric.title}來源紀錄${group ? ` · ${group.key}` : ""}`);
  await textEq(ctx, "drill count", drill.locator(".analytics-controls span"), `共 ${detail.total} 筆授權紀錄`);
  return detail;
}

async function drillKpiAll(ctx, data, filters, metric, row) {
  const drill = ctx.page.locator(".analytics-drill");
  const all = [];
  let target = null;
  for (let i = 0; i < Math.max(1, metric.groups.length); i++) {
    const group = metric.groups[i];
    const cohort = [];
    let offset = 0;
    do {
      const page = await drillKpiPage(ctx, data, filters, metric, row, i, offset);
      const source = await checkKpiRows(ctx, drill, page.records);
      if (source && (!target || source.id === ctx.item.start_value)) target = { source, index: i, offset };
      await ctx.ensureVisibleInViewport(drill.locator("h4"), "drill title");
      await ctx.extra(`cohort-${i}-${offset}`);
      cohort.push(...page.records);
      same(ctx, "page length", cohort.length, page.next_offset ?? page.total);
      offset = page.next_offset;
    } while (offset !== null);
    if (group) validateTotals(group, cohort);
    all.push(...cohort);
    await drill.getByRole("button", { name: "收合來源紀錄" }).click();
    ctx.interact("click", "收合來源紀錄");
    await drill.waitFor({ state: "detached" });
  }
  validateTotals(metric, all);
  ctx.item.original_ids.records = all.map(r => ({ id: r.id, sources: r.sources.map(s => s.id) }));
  return { target, all };
}

async function followKpiSource(ctx, data, filters, metric, row, target, all) {
  const { source, index, offset } = target;
  const [link, heading, endpoint] = linkTarget(source);
  let page = await drillKpiPage(ctx, data, filters, metric, row, index, 0);
  while (page.next_offset !== null && page.next_offset <= offset) {
    page = await drillKpiPage(ctx, data, filters, metric, row, index, page.next_offset);
  }
  const ref = ctx.page.locator(".analytics-drill").getByRole("link", { name: source.id, exact: true }).first();
  await ctx.ensureVisibleInViewport(ref, "linked source", "center");
  same(ctx, "destination", await ref.getAttribute("href"), `#${link}`);
  await ctx.extra("source-id");
  const result = await observeJson(ctx, `/api/v1${endpoint}`, () => ref.click());
  ctx.interact("click", `來源 ${source.id}`);
  await textEq(ctx, "destination heading", ctx.page.locator(".page-heading h2"), heading);
  same(ctx, "source route", new URL(ctx.page.url()).hash, `#${link}`);
  if (metric.id === "valid_delivery_rate") {
    validateDelivery(all, ctx.records, result.items);
    ctx.item.original_ids.receipt = ctx.records.model.receipt;
    ctx.item.original_ids.receipt_event = ctx.records.model.receipt_event;
  }
  await ctx.extra("destination");
  await observeJson(ctx, metricsPath, () => ctx.page.goBack());
  await ctx.page.locator(".analytics > .analytics-table").waitFor();
  same(ctx, "return to F21", new URL(ctx.page.url()).hash, `#${ctx.target()[1]}`);
}

async function runKpiMetric(ctx) {
  const [role, path] = ctx.target();
  const initial = await visitF21(ctx, role, path);
  const { data, filters } = await applyKpiPeriod(ctx, initial);
  const id = ctx.item.id.slice(4);
  const metric = data.metrics.find(m => m.id === id);
  assert.ok(metric?.can_drill && metric.source_version, `assigned persona cannot drill ${id}`);
  Object.assign(ctx.item.original_ids, {
    metric: id,
    metric_version: data.metric_version,
    source_version: metric.source_version,
    period: data.period,
  });
  const row = await readKpiSummary(ctx, metric);
  const { target, all } = await drillKpiAll(ctx, data, filters, metric, row);
  if (target) await followKpiSource(ctx, data, filters, metric, row, target, all);
  await ctx.ensureVisibleInViewport(row.locator("th strong"), "returned metric", "center");
  await ctx.extra("returned");
  await visitF21(ctx, "compliance-reviewer", path, true);
  const section = ctx.page.locator(".analytics");
  await ctx.ensureVisibleInViewport(section.getByText("目前身分無權查看此資料。", { exact: true }), "denied");
  same(ctx, "no metrics or records after denial", await section.locator(".analytics-table, .analytics-drill").count(), 0);
  await ctx.after();
  same(ctx, "unexpected HTTP rejection", findUnexpected4xx(ctx.item.http_responses).length, 0, "http");
  if (!target) {
    const reason = all.length ? "當輪明細只顯示來源識別碼，無可回跳連結" : "當輪無授權來源明細";
    ctx.setNotRun(reason, ["可核對並回跳的 module_data 來源"]);
  }
}

// ---------------------------------------------------------------------------
// 2. Midnight (cross-day Taipei periods + M14 trials & posted run)
// ---------------------------------------------------------------------------
async function runMidnight(ctx) {
  const ledger = ctx.scenarios.midnight;
  const [a, b, c] = ledger.dates;
  const book = ctx.page.locator(".analytics-economics");
  const expected = {
    before: { start: a, end: b, total: 1200, count: 1 },
    after: { start: b, end: c, total: 108000, count: 2 },
    midnight: { start: a, end: c, total: 109200, count: 3 },
  };
  await ctx.visit("finance-operator", "/crm/funnel");
  ctx.expectHttpStatus("GET", funnelPath, 403);
  await ctx.page.locator(".analytics form").waitFor();
  await ctx.before();

  for (const key of ["before", "after", "midnight"]) {
    const exp = expected[key];
    const controls = ctx.page.locator(".analytics-controls");
    await controls.getByLabel("資料模式").selectOption("module_data");
    ctx.interact("select", "資料模式", "module_data");
    await controls.getByLabel("起始日").fill(exp.start);
    await controls.getByLabel("結束日（不含）").fill(exp.end);
    ctx.interact("fill", "期間", `${exp.start}..${exp.end}`);
    await observeJson(ctx, metricsPath, () => controls.getByRole("button", { name: "套用" }).click());
    ctx.interact("click", "套用");
    const snapshot = ctx.page.locator(".analytics > p").filter({ hasText: `${exp.start} 至 ${exp.end}` });
    await snapshot.waitFor({ state: "visible" });
    await book.locator("summary").click();
    ctx.interact("click", "展開財務紀錄與分攤依據");
    const entries = book.locator("details[open] > ul > li");
    await entries.first().waitFor({ state: "visible" });
    const collected = book.getByRole("rowheader", { name: "實收", exact: true });
    const totalStr = await collected.locator("..").locator("td").first().innerText();
    const times = await ctx.page.evaluate(payments => {
      const fmt = new Intl.DateTimeFormat("zh-TW", { timeZone: "Asia/Taipei", dateStyle: "short", timeStyle: "medium" });
      return payments.map(({ at }) => ({
        formatted: fmt.format(new Date(at)),
        local: new Date(Date.parse(at) + 8 * 3600000).toISOString().slice(0, 19).replace("T", " "),
      }));
    }, ledger.payments);
    const parsed = parseMidnightPeriod(await snapshot.innerText(), totalStr, await entries.allInnerTexts(), times, ledger.payments);
    same(ctx, `midnight:${key}:total`, parsed.total, exp.total);
    same(ctx, `midnight:${key}:count`, parsed.payments.length, exp.count);
    same(ctx, `midnight:${key}:zone`, parsed.zone, "Asia/Taipei");
    if (key === "midnight") {
      const headings = book.locator("details[open] > section > h4");
      const costs = parseCostHeadings(await headings.allInnerTexts());
      same(ctx, "cost:shared_research", costs["共用研究"], 300.01);
      same(ctx, "cost:ai", costs.AI, 150);
      same(ctx, "cost:data", costs["資料"], 90);
      same(ctx, "cost:labor", costs["人工"], 300);
      same(ctx, "cost:fulfilment", costs["履約"], 60);
      const costSum = Number(Object.values(costs).reduce((s, n) => s + n, 0).toFixed(2));
      same(ctx, "cost:sum", costSum, 900.01);
      await ctx.extra("costs");
    }
    await book.locator("summary").click();
  }

  await ctx.visit("finance-operator", "/finance/revenue");
  const panel = ctx.page.locator("section.panel").filter({ has: ctx.page.getByLabel("認列批次 ID") });
  const runs = [...ledger.trials.map(row => ({ ...row, state: "calculated", journals: 0 })), { id: ledger.approved, count: 3, total: "104000", state: "posted", journals: 1 }];
  for (const run of runs) {
    await panel.getByLabel("認列批次 ID").fill(run.id);
    ctx.interact("fill", "認列批次 ID", run.id);
    await observeJson(ctx, `/api/v1/finance/revenue-runs/${run.id}`, () => panel.getByRole("button", { name: "查詢", exact: true }).click());
    ctx.interact("click", "查詢");
    const title = panel.getByRole("heading", { name: `批次 ${run.id}`, exact: true });
    await title.waitFor({ state: "visible" });
    const parsed = parseRevenueRunSummary(
      await title.innerText(),
      await panel.locator("h3 + p").innerText(),
      await panel.locator("p").filter({ hasText: /^總帳索引/ }).allInnerTexts(),
    );
    same(ctx, `revenue:${run.state}:${run.count}:total`, parsed.total, run.total);
    same(ctx, `revenue:${run.state}:${run.count}:journals`, parsed.journals, run.journals);
  }
  ctx.item.original_ids = {
    dates: ledger.dates,
    approved_run_id: ledger.approved,
    trial_ids: ledger.trials.map(t => t.id),
    payment_ids: ledger.payments.map(p => p.id),
    version: "synthetic-v1",
  };
  await ctx.after();
}

// ---------------------------------------------------------------------------
// 3. Non-destructive & end-to-end flows
// ---------------------------------------------------------------------------
async function runFlowModel(ctx) {
  const { standard, upgrade, model } = ctx.records;
  await ctx.visit("suitability-reviewer", `/suitability/assessments/${upgrade.assessment}`);
  await waitNotLoading(ctx.page);
  await ctx.before();
  await textIncludes(ctx, "f03_suitability_detail", ctx.page.locator("#main"), "適合度詳情");
  await ctx.ensureVisibleInViewport(ctx.page.locator("#main .m03-panel").first(), "F03 assessment");
  await ctx.extra("f03");

  await ctx.visit("member-a", `/applications/${upgrade.application_id}`);
  await waitNotLoading(ctx.page);
  const appData = await observeJson(
    ctx,
    `/api/v1/subscriptions/applications/${upgrade.application_id}`,
    () => ctx.page.getByRole("button", { name: "重新查詢" }).click(),
  );
  ctx.interact("click", "重新查詢");
  await textIncludes(ctx, "upgrade_effective", ctx.page.locator("#main"), "生效");
  await textIncludes(ctx, "legendflow_sync", ctx.page.locator("#main"), `synthetic-legendflow:${upgrade.application_id}`);
  same(ctx, "model_upgrade_contract_state", appData?.contract_state, "effective", "data");
  same(ctx, "model_upgrade_payment_id", appData?.payment?.id, upgrade.payment, "data");
  same(ctx, "model_upgrade_signature_id", appData?.customer_signature?.id, upgrade.signature, "data");

  await ctx.visit("research-supervisor", "/research/candidates/decision-inbox");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "model_decision_inbox_visible", ctx.page.locator("#main"), "決策");
  const refreshInbox = ctx.page.getByRole("button", { name: /重新整理|查詢/ }).first();
  if (await refreshInbox.count() > 0) {
    await refreshInbox.click();
    ctx.interact("click", "重新整理決策收件匣");
    await waitNotLoading(ctx.page);
  }

  const versionData = await observeJson(
    ctx,
    `/api/v1/report-versions/${model.version}`,
    () => ctx.visit("analyst", `/report-versions/${model.version}/sign`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "model_version_visible", ctx.page.locator("#main"), model.version);
  await textIncludes(ctx, "model_bundle_visible", ctx.page.locator("#main"), model.bundle);
  await textIncludes(ctx, "model_report_sha_visible", ctx.page.locator("#main"), model.report_sha256);
  await textIncludes(ctx, "model_decision_event_visible", ctx.page.locator("#main"), model.event);
  same(ctx, "model_signature_id_data", versionData?.signature_id, model.signature, "data");
  same(ctx, "model_signed_sha_data", versionData?.signed_file_sha256, model.signed_sha256, "data");

  const pubData = await observeJson(
    ctx,
    `/api/v1/publications/${model.publication}`,
    () => ctx.visit("service-agent", `/publications/${model.publication}`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "model_publication_visible", ctx.page.locator("#main"), model.publication);
  await textIncludes(ctx, "model_pub_version_visible", ctx.page.locator("#main"), model.version);
  same(ctx, "model_pub_signature_match", pubData?.signature_id, model.signature, "data");
  same(ctx, "model_pub_audience_match", pubData?.audience_snapshot_id, model.audience, "data");
  same(ctx, "model_pub_snapshot_sha", pubData?.audience?.snapshot_sha256, model.snapshot_sha256, "data");

  const delivList = await observeJson(
    ctx,
    "/api/v1/deliveries",
    () => ctx.visit("delivery-operator", `/deliveries?delivery=${model.delivery}`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "model_delivery_visible", ctx.page.locator("#main"), model.delivery);
  const delivRow = (delivList?.items || []).find(r => r.id === model.delivery);
  ctx.check("model_delivery_content_sha", delivRow?.content_sha256 === model.content, model.content, delivRow?.content_sha256 ?? null, "data");

  const customerData = await observeJson(
    ctx,
    `/api/v1/customers/${standard.customer_id}/360`,
    () => ctx.visit("cms-operator", `/customers/${standard.customer_id}`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "customer_360_visible", ctx.page.locator("#main"), standard.customer_id);
  const summaryBtn = ctx.page.locator("#main button[aria-pressed]").first();
  if (await summaryBtn.count() > 0) {
    await summaryBtn.click();
    ctx.interact("click", "查看實際摘要");
  }
  await ctx.after();
  ctx.item.original_ids = {
    customer_id: standard.customer_id,
    customer_version: customerData?.version ?? appData?.evaluation_version ?? upgrade.evaluation,
    assessment_id: upgrade.assessment,
    application_id: upgrade.application_id,
    contract_id: upgrade.contract_id,
    decision_id: model.decision,
    report_version_id: model.version,
    report_version_number: versionData?.version_number ?? versionData?.version ?? null,
    signature_id: model.signature,
    bundle_manifest_sha256: model.bundle,
    publication_id: model.publication,
    delivery_id: model.delivery,
    receipt_id: model.receipt,
    content_sha256: model.content,
    evaluation_version: appData?.evaluation_version ?? upgrade.evaluation,
  };
}

async function runFlowStandard(ctx) {
  const { standard } = ctx.records;
  const custData = await observeJson(
    ctx,
    `/api/v1/customers/${standard.customer_id}/360`,
    () => ctx.visit("cms-operator", `/customers/${standard.customer_id}`),
  );
  await waitNotLoading(ctx.page);
  await ctx.before();
  await textIncludes(ctx, "standard_customer", ctx.page.locator("#main"), standard.customer_id);
  const summaryBtn = ctx.page.locator("#main button[aria-pressed]").first();
  if (await summaryBtn.count() > 0) {
    await summaryBtn.click();
    ctx.interact("click", "查看實際摘要");
  }

  const caseData = await observeJson(
    ctx,
    `/api/v1/service-cases/${standard.case_id}`,
    () => ctx.visit("analyst-signer", `/support/${standard.case_id}`),
  );
  await waitNotLoading(ctx.page);
  await waitTextInMain(ctx, "fulfillment_35_min", "35 分鐘");
  await waitTextInMain(ctx, "fulfillment_contract_service", standard.contract_service_id);
  const historyBtn = ctx.page.getByRole("button", { name: "案件歷程" }).first();
  if (await historyBtn.count() > 0) {
    await historyBtn.click();
    ctx.interact("click", "案件歷程");
  }
  await ctx.extra("f14");

  const initial = await visitF21(ctx, "service-supervisor", "/crm/funnel");
  const { data, filters } = await applyKpiPeriod(ctx, initial, { captureBefore: false });
  const costMetric = data.metrics.find(m => m.id === "service_cost_per_customer");
  ctx.check("standard_cost_metric_present", Boolean(costMetric), "service_cost_per_customer present", costMetric?.id ?? null, "data");
  const row = ctx.page.locator(".analytics > .analytics-table tbody tr")
    .filter({ has: ctx.page.getByText("每戶服務成本", { exact: true }) });
  await ctx.ensureVisibleInViewport(row.first(), "service_cost_per_customer");
  await textIncludes(ctx, "cost_unavailable_no_invented_rate", row.first(), "不可計算");
  const drillBtn = row.first().getByRole("button", { name: "查看每戶服務成本來源" });
  const drillDetail = await observeJson(
    ctx,
    `${metricsPath}/service_cost_per_customer/records`,
    () => drillBtn.click(),
    { ...filters, as_of: data.period.as_of, offset: 0 },
  );
  ctx.interact("click", "查看每戶服務成本來源");
  ctx.check(
    "standard_cost_has_m13_source",
    drillDetail.records.some(r => r.sources.some(s => s.module === "M13")),
    "M13 fulfilment source",
    drillDetail.records.map(r => r.sources.map(s => `${s.module}:${s.resource}`)),
    "data",
  );
  await textIncludes(ctx, "standard_cost_drill_visible", ctx.page.locator(".analytics-drill"), "每戶服務成本來源紀錄");
  await ctx.after();
  ctx.item.original_ids = {
    customer_id: standard.customer_id,
    customer_version: custData?.version ?? ctx.observedVersion("/customers/"),
    contract_id: standard.contract_id,
    case_id: standard.case_id,
    case_version: caseData?.version ?? ctx.observedVersion("/service-cases/"),
    contract_service_id: standard.contract_service_id,
    report_version_id: standard.report_version_id,
    metric_version: data.metric_version,
    source_version: costMetric?.source_version ?? null,
  };
}

async function runFlowPrivate(ctx) {
  const { private: priv } = ctx.records;
  await ctx.visit("member-portfolio-advisor", "/entitlements");
  await waitNotLoading(ctx.page);
  await ctx.before();
  const advisorHasContract = (await ctx.page.locator(`button[data-contract="${priv.contract}"]`).count()) > 0;

  let wsVersion = null;
  let authVersion = null;
  if (advisorHasContract) {
    const advisorWs = await observeJson(
      ctx,
      `/api/v1/member-portfolio-workspaces/${priv.contract}`,
      () => ctx.page.locator(`button[data-contract="${priv.contract}"]`).click(),
    );
    ctx.interact("click", "開啟親帶契約詳情");
    await waitNotLoading(ctx.page);
    await waitTextInMain(ctx, "advisor_sees_portfolio", priv.portfolio);
    wsVersion = advisorWs?.version ?? null;
    authVersion = advisorWs?.authorization?.version ?? null;

    await ctx.visit("member-portfolio-supervisor", "/entitlements");
    await waitNotLoading(ctx.page);
    await observeJson(
      ctx,
      `/api/v1/member-portfolio-workspaces/${priv.contract}`,
      () => ctx.page.locator(`button[data-contract="${priv.contract}"]`).click(),
    );
    ctx.interact("click", "主管開啟親帶契約詳情");
    await waitNotLoading(ctx.page);
    await waitTextInMain(ctx, "supervisor_sees_portfolio", priv.portfolio);
  } else {
    await textIncludes(ctx, "advisor_isolated_after_withdrawal", ctx.page.locator("#main"), "目前沒有可檢視的親帶契約");
    await ctx.visit("member-portfolio-supervisor", "/entitlements");
    await waitNotLoading(ctx.page);
    await textIncludes(ctx, "supervisor_requires_auth_after_withdrawal", ctx.page.locator("#main"), "待會員確認資料用途");
  }

  await ctx.visit("member-b", "/entitlements");
  await waitNotLoading(ctx.page);
  const memberBtn = ctx.page.locator(`button[data-contract="${priv.contract}"]`);
  const memberWs = await observeJson(
    ctx,
    `/api/v1/member-portfolio-workspaces/${priv.contract}`,
    () => memberBtn.click(),
  );
  ctx.interact("click", "會員乙開啟親帶契約詳情");
  await waitNotLoading(ctx.page);
  wsVersion = memberWs?.version ?? wsVersion;
  authVersion = memberWs?.authorization?.version ?? authVersion;
  const authHist = ctx.page.locator("details").filter({ hasText: "授權履歷" }).first();
  if (await authHist.count() > 0) {
    await authHist.locator("summary").click();
    ctx.interact("click", "展開授權履歷");
    await textIncludes(ctx, "private_auth_history_visible", authHist, "版本");
  }
  const reportHist = ctx.page.locator("details").filter({ hasText: "回報歷史" }).first();
  if (await reportHist.count() > 0) {
    await reportHist.locator("summary").click();
    ctx.interact("click", "展開回報歷史");
    await textIncludes(ctx, "private_adoption_not_execution", reportHist, "執行狀態未知");
  } else {
    await textIncludes(ctx, "private_execution_status_separated", ctx.page.locator("#main"), "執行狀態未知");
  }

  await ctx.visit("member-a", "/entitlements");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "member_a_isolated", ctx.page.locator("#main"), "目前沒有可檢視的親帶契約");

  const privVerData = await observeJson(
    ctx,
    `/api/v1/report-versions/${priv.version}`,
    () => ctx.visit("analyst", `/report-versions/${priv.version}/sign`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "private_version_visible", ctx.page.locator("#main"), priv.version);
  await textIncludes(ctx, "private_bundle_visible", ctx.page.locator("#main"), priv.bundle);
  same(ctx, "private_signature_id_data", privVerData?.signature_id, priv.signature, "data");

  const privDelivList = await observeJson(
    ctx,
    "/api/v1/deliveries",
    () => ctx.visit("delivery-operator", `/deliveries?publication=${priv.publication}`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "private_delivery_visible", ctx.page.locator("#main"), priv.delivery);
  const matching = (privDelivList?.items || []).filter(r => r.publication_id === priv.publication);
  same(ctx, "private_single_recipient_delivery", matching.length, 1, "data");
  same(ctx, "private_recipient_is_member_b", matching[0]?.customer_id, priv.customer, "data");
  await ctx.after();
  ctx.item.original_ids = {
    contract_id: priv.contract,
    portfolio_ref: priv.portfolio,
    authorization_id: priv.authorization,
    authorization_version: authVersion ?? wsVersion,
    workspace_version: wsVersion,
    decision_id: priv.decision,
    report_version_id: priv.version,
    report_version_number: privVerData?.version_number ?? privVerData?.version ?? null,
    signature_id: priv.signature,
    publication_id: priv.publication,
    delivery_id: priv.delivery,
    content_sha256: priv.content,
    adoption_decision_id: priv.adoption_decision,
  };
}

async function runFlowSales(ctx) {
  const { sales, standard, upgrade } = ctx.records;
  const s01Initial = await observeJson(
    ctx,
    "/api/v1/crm/sources/S01",
    () => ctx.visit("sales-supervisor", "/crm/worklists"),
  );
  await waitNotLoading(ctx.page);
  await ctx.before();
  let observedRuleVersion = s01Initial?.active_rule ? `v${s01Initial.active_rule}` : null;
  await textIncludes(ctx, "worklist_s01_visible", ctx.page.locator("#main"), "S01");
  ctx.check("sales_source_S01_has_rule", Boolean(s01Initial?.active_rule), "active_rule >= 1", s01Initial?.active_rule ?? null, "data");
  for (const src of ["S02", "S03", "S04", "S05", "S06", "S07", "S01"]) {
    const tab = ctx.page.getByRole("button", { name: new RegExp(`^${src}\\b`) }).first();
    await tab.waitFor({ state: "visible" });
    const srcView = await observeJson(
      ctx,
      `/api/v1/crm/sources/${src}`,
      () => tab.click(),
    );
    ctx.interact("click", `切換來源 ${src}`);
    await waitNotLoading(ctx.page);
    if (src === "S01" && srcView?.active_rule) observedRuleVersion = `v${srcView.active_rule}`;
    ctx.check(`sales_source_${src}_has_rule`, Boolean(srcView?.active_rule), "active_rule >= 1", srcView?.active_rule ?? null, "data");
  }

  ctx.expectHttpStatus("GET", `/api/v1/crm/opportunities/${standard.opportunity_id}/source-case`, 404);
  const oppData = await observeJson(
    ctx,
    `/api/v1/crm/opportunities/${standard.opportunity_id}`,
    () => ctx.visit("sales", `/crm/opportunities/${standard.opportunity_id}`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "sales_opportunity_visible", ctx.page.locator("#main"), "業務機會");
  await textIncludes(ctx, "sales_opportunity_converted", ctx.page.locator("#main"), "已轉換");
  same(ctx, "sales_opportunity_id_match", oppData?.id, standard.opportunity_id, "data");

  const cohortPath = "/api/v1/crm/sources/S01/cohorts";
  const [cohortResponse, metricsDoc] = await Promise.all([
    ctx.page.waitForResponse(matchAuth(cohortPath)),
    visitF21(ctx, "sales-supervisor", "/crm/funnel"),
  ]);
  same(ctx, "sales_cohorts_http", cohortResponse.status(), 200, "http");
  let cohorts = await cohortResponse.json();
  same(ctx, "sales_metric_mode", metricsDoc.mode, "module_data", "data");
  await waitNotLoading(ctx.page);
  const perfSection = ctx.page.locator("section[aria-label='原型 07 業務績效與篩選品質']");
  const s02PerfTab = perfSection.getByRole("button", { name: /^S02\b/ }).first();
  if (await s02PerfTab.count() > 0) {
    await observeJson(ctx, "/api/v1/crm/sources/S02/cohorts", () => s02PerfTab.click());
    ctx.interact("click", "切換 S02 績效");
    await waitNotLoading(ctx.page);
    const s01PerfTab = perfSection.getByRole("button", { name: /^S01\b/ }).first();
    cohorts = await observeJson(ctx, cohortPath, () => s01PerfTab.click());
    ctx.interact("click", "切回 S01 績效");
    await waitNotLoading(ctx.page);
  }
  await textIncludes(ctx, "funnel_screening_visible", ctx.page.locator("#main"), "篩選品質");
  ctx.check("sales_cohorts_source_s01", cohorts?.source === "S01", "S01", cohorts?.source ?? null, "data");

  const matureIndex = cohorts.cohorts.findIndex(c => c.denominator > 0 && c.success_rate != null);
  if (matureIndex >= 0) {
    const cohort = cohorts.cohorts[matureIndex];
    const section = perfSection.locator("section.m10-panel").nth(matureIndex);
    await textEq(ctx, "sales_cohort_version", section.locator("h3"), cohort.offer + "・v" + cohort.rule_number + "・" + cohort.month);
    await textEq(ctx, "sales_mature_cohort_visible", section.locator("tbody tr").first().locator("td").nth(1),
      cohortCounts(cohort));
  }
  for (const [id, check] of [
    ["same_source_upgrade_rate", "sales_upgrade_denominator_visible"],
    ["renewal_rate", "sales_renewal_denominator_visible"],
  ]) {
    const metric = metricsDoc.metrics.find(m => m.id === id);
    const { sample, error } = salesSample(metric);
    if (error) throw new Error(id + ": " + error);
    if (!sample) continue;
    const row = ctx.page.locator(".analytics > .analytics-table tbody tr")
      .filter({ has: ctx.page.getByText(metric.title, { exact: true }) });
    const cell = sample.key
      ? row.locator("td:first-of-type > ul > li").nth(metric.groups.indexOf(sample))
      : row.locator("td").first().locator("small");
    const prefix = sample.key
      ? sample.key + " · " + amount(sample.value, metric.unit) + " · 分母 "
      : "分母：" + metric.denominator_label + " ";
    await ctx.ensureVisibleInViewport(cell, metric.title);
    // A group may have nested gap text and a drill-down button. Neither
    // supplies a denominator. The non-grouped KPI includes observation counts.
    const value = sample.key ? await cell.evaluate(el =>
      [...el.childNodes].filter(node => node.nodeType === 3).map(node => node.textContent).join("")
    ) : await cell.innerText();
    const tail = sample.key ? "" : " · 觀測 " + metric.observations + " · 待結果 " + metric.pending;
    same(ctx, check, normalizeText(value), normalizeText(prefix + amount(sample.denominator) + tail));
  }

  // Only the finance persona can see economics. Never reuse its masked KPIs.
  await visitF21(ctx, "finance-operator", "/crm/funnel");
  await waitNotLoading(ctx.page);
  const econ = await observeJson(
    ctx,
    "/api/v1/analytics/service-economics",
    () => ctx.page.locator(".analytics-controls").getByRole("button", { name: "套用" }).click(),
  );
  ctx.interact("click", "套用經營分析");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "sales_economics_visible", ctx.page.locator("#main"), "三條服務鏈的收入與成本");
  same(ctx, "sales_economics_mode", econ.mode, "module_data", "data");
  const salesCheck = verifyFlowSalesMetrics({ cohortsDoc: cohorts, metricsDoc, economicsDoc: econ, expectedSource: "S01" });
  ctx.item.original_ids = {
    opportunity_id: standard.opportunity_id,
    sales_s01: sales.S01,
    application_id: upgrade.application_id,
    rule_version: observedRuleVersion ?? ctx.observedVersion("/crm/sources/S01"),
    currency: econ?.currency ?? null,
    economics_state: econ?.state ?? null,
    mature_cohort_denominator: salesCheck.matureCohortDenominator ?? null,
    upgrade_denominator: salesCheck.upgradeDenominator ?? null,
    renewal_denominator: salesCheck.renewalDenominator ?? null,
    upgrade_label: metricsDoc.metrics.find(m => m.id === "same_source_upgrade_rate")?.denominator_label ?? null,
    renewal_label: metricsDoc.metrics.find(m => m.id === "renewal_rate")?.denominator_label ?? null,
    upgrade_group: salesCheck.upgradeGroup ?? null,
    renewal_group: salesCheck.renewalGroup ?? null,
    service_contribution: salesCheck.contribution ?? null,
  };
  if (salesCheck.outcome === "failed") {
    throw new Error(`flow-sales business check failed: ${salesCheck.reason}`);
  }
  if (salesCheck.outcome === "not_run") {
    await ctx.after();
    ctx.setNotRun(salesCheck.reason, salesCheck.prerequisites);
    return;
  }
  const contribution = ctx.page.locator(".analytics-economics tbody tr")
    .filter({ has: ctx.page.getByRole("rowheader", { name: "服務貢獻", exact: true }) }).locator("td").first();
  await textEq(ctx, "sales_contribution_visible", contribution, amount(econ.contribution));
  await ctx.after();
}

// ---------------------------------------------------------------------------
// 4. Individual screens (F01..F21)
// ---------------------------------------------------------------------------
async function runGenericScreenCheck(ctx, { role, hash, expectedText, interactFn, originalIds, stateNotes = [] }) {
  await ctx.visit(role, hash);
  await waitNotLoading(ctx.page);
  await ctx.before();
  if (interactFn) await interactFn();
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, `${ctx.item.id}_visible`, ctx.page.locator("#main"), expectedText);
  await ctx.after();
  ctx.item.original_ids = { ...originalIds, state_notes: stateNotes };
}

async function runScreen(ctx) {
  const { standard, upgrade, support, finance, model, private: priv, recovery, catalog, draft, conflict, material, audit, sales } = ctx.records;
  switch (ctx.item.id) {
    case "F01": {
      await ctx.visit("service-agent", "/work");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const filter = ctx.page.getByRole("combobox", { name: "顯示狀態" });
      await filter.selectOption("completed");
      ctx.interact("select", "顯示狀態", "completed");
      await waitNotLoading(ctx.page);
      let cards = ctx.page.getByRole("article");
      let selectedFilter = "completed";
      if ((await cards.count()) === 0) {
        await filter.selectOption("all");
        ctx.interact("select", "顯示狀態", "all");
        selectedFilter = "all";
        await waitNotLoading(ctx.page);
      }
      await cards.first().waitFor({ state: "visible" });
      const row = cards.last();
      const targetId = await row.getAttribute("id");
      const openBtn = row.getByRole("button", { name: "開啟工作" });
      await openBtn.scrollIntoViewIfNeeded();
      await openBtn.focus();
      const savedY = await ctx.page.evaluate(() => Math.round(window.scrollY));
      let caseVersion = null;
      let openedCaseId = support.case_id;
      if (targetId?.startsWith("support:")) {
        openedCaseId = targetId.slice("support:".length);
        const detailResp = await observeJson(
          ctx,
          `/api/v1/service-cases/${openedCaseId}`,
          () => openBtn.press("Enter"),
        );
        caseVersion = detailResp?.version ?? ctx.observedVersion(`/service-cases/${openedCaseId}`);
      } else {
        await openBtn.press("Enter");
      }
      ctx.interact("keyboard", "開啟工作", "Enter");
      await waitNotLoading(ctx.page);
      const backBtn = ctx.page.getByRole("button", { name: "返回原工作清單", exact: true });
      await backBtn.waitFor({ state: "visible" });
      await backBtn.click();
      ctx.interact("click", "返回原工作清單");
      await ctx.page.waitForURL(url => url.hash === "#/work");
      await ctx.page.waitForFunction(
        ({ id, y }) => document.activeElement?.id === id && Math.abs(window.scrollY - y) <= 2,
        { id: targetId, y: savedY },
        { timeout: 10000 },
      );
      same(ctx, "F01_filter_preserved", await filter.inputValue(), selectedFilter, "dom");
      const focusRestored = await ctx.page.evaluate(({ id, y }) => document.activeElement?.id === id && Math.abs(window.scrollY - y) <= 2, { id: targetId, y: savedY });
      same(ctx, "F01_return_focus_scroll", focusRestored, true, "dom");
      await textIncludes(ctx, "F01_visible", ctx.page.locator("#main"), "我的工作");
      const hasRowActions = (await ctx.page.locator(".work-item button").filter({ hasText: /接手|退回|轉派/ }).count()) > 0;
      await ctx.after();
      ctx.item.original_ids = { case_id: openedCaseId, case_version: caseVersion };
      if (!hasRowActions) {
        ctx.setNotRun(
          "已完成 F01 狀態篩選、開啟工作與返回保留篩選／焦點／捲動驗證；惟 /work 工作清單未提供逐筆接手、退回、轉派操作控制項",
          ["F01 工作清單逐筆接手、退回、轉派 UI 控制項"],
        );
      }
      break;
    }
    case "F02": {
      const catList = await observeJson(ctx, "/api/v1/catalog/portfolios", () => ctx.visit("research-supervisor", "/catalog"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F02_visible", ctx.page.locator("#main"), "Catalog");
      const targetRow = (catList?.items || []).find(c => c.id === catalog[1]?.id) ?? (catList?.items || [])[0] ?? null;
      const reloadBtn = ctx.page.getByRole("button", { name: "重新載入" }).first();
      if (await reloadBtn.count() > 0) {
        await reloadBtn.click();
        ctx.interact("click", "重新載入型錄");
        await waitNotLoading(ctx.page);
      }
      const hasSnapshotSwitch = (await ctx.page.locator("#main button, #main select").filter({ hasText: /快照|來源版本|上架|下架|暫停/ }).count()) > 0;
      await ctx.after();
      ctx.item.original_ids = { catalog_ids: catalog.map(c => c.id), version: targetRow?.version ?? null };
      if (!hasSnapshotSwitch) {
        ctx.setNotRun(
          "已完成 F02 型錄檢視與重載；惟當前合成環境未提供切換來源／風險快照與上架／下架／版次操作控制項",
          ["F02 來源與風險快照切換及上下架操作控制項"],
        );
      }
      break;
    }
    case "F03": {
      const assess = await observeJson(
        ctx,
        `/api/v1/suitability-assessments/${upgrade.assessment}`,
        () => ctx.visit("suitability-reviewer", `/suitability/assessments/${upgrade.assessment}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F03_visible", ctx.page.locator("#main"), "適合度詳情");
      const matchingSection = ctx.page.locator("section[aria-labelledby='matching-title']");
      const customerInput = matchingSection.getByLabel("客戶 ID");
      await customerInput.waitFor({ state: "visible" });
      await customerInput.fill(standard.customer_id);
      ctx.interact("fill", "F03 客戶 ID", standard.customer_id);
      const matchView = await observeJson(
        ctx,
        `/api/v1/customers/${standard.customer_id}/portfolio-matching`,
        () => matchingSection.getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "F03 查詢匹配");
      await waitNotLoading(ctx.page);
      await customerInput.focus();
      await ctx.page.keyboard.press("Tab");
      ctx.interact("keyboard", "F03 鍵盤篩選切換", "Tab");
      await textIncludes(ctx, "F03_eligible_visible", matchingSection, "符合資格");
      await textIncludes(ctx, "F03_exclusion_visible", matchingSection, "已排除");
      await textIncludes(ctx, "F03_needs_review_visible", matchingSection, "需釐清");
      await ctx.after();
      ctx.item.original_ids = {
        assessment_id: upgrade.assessment,
        customer_id: standard.customer_id,
        evaluation_version: matchView?.evaluation_version ?? assess?.evaluation_version ?? upgrade.evaluation,
      };
      break;
    }
    case "F04": {
      const inbox = await observeJson(
        ctx,
        "/api/v1/decision-cases",
        () => ctx.visit("research-supervisor", "/research/candidates/decision-inbox"),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F04_visible", ctx.page.locator("#main"), "決策");
      const firstRowBtn = ctx.page.locator("button.decision-event-link").first();
      let caseVersion = null;
      let canAssign = false;
      if (await firstRowBtn.count() > 0) {
        const detail = await observeJson(
          ctx,
          /\/api\/v1\/decision-cases\/[^/]+$/,
          () => firstRowBtn.click(),
        );
        ctx.interact("click", "開啟決策事件詳情");
        await waitNotLoading(ctx.page);
        caseVersion = detail?.version ?? null;
        canAssign = Array.isArray(detail?.allowed_actions) && detail.allowed_actions.includes("assign_research");
      }
      const conflictRow = (inbox?.items || []).find(r => r.id === conflict.decision);
      await ctx.after();
      ctx.item.original_ids = {
        conflict_decision: conflict.decision,
        return_decision: ctx.records.return,
        version: caseVersion ?? conflictRow?.version ?? null,
      };
      if (!canAssign) {
        ctx.setNotRun(
          "已完成 F04 決策收件匣與詳情檢視（來源／去重／隔離）；惟當前合成環境尚無待指派研究（assign_research）之新決策案件",
          ["可供 research-supervisor 指派研究之未指派決策案件"],
        );
      }
      break;
    }
    case "F05": {
      const reviewCase = await observeJson(
        ctx,
        `/api/v1/review-cases/${draft}`,
        () => ctx.visit("analyst", `/reviews/${draft}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await waitTextInMain(ctx, "F05_visible", draft);
      const downloadBtn = ctx.page.getByRole("button", { name: "下載原研究文件" });
      await downloadBtn.waitFor({ state: "visible" });
      const [download] = await Promise.all([
        ctx.page.waitForEvent("download"),
        downloadBtn.click(),
      ]);
      ctx.interact("click", "下載原研究文件");
      const { sha256: dlSha, bytes: dlBytes } = await ctx.readStreamSha256(download);
      ctx.check("f05_source_download_sha256", HEX64.test(dlSha) && dlBytes > 0, "64-hex sha256 and bytes > 0", { sha256: dlSha, bytes: dlBytes });

      const wbInit = await observeJson(
        ctx,
        `/api/v1/review-cases/${draft}/research-workbench`,
        () => ctx.page.reload(),
      );
      await waitNotLoading(ctx.page);
      const uploadPath = join(ctx.uploadDir, "f05-revision.md");
      writeFileSync(uploadPath, "# F05 修訂版本\n\n已核對來源數據並更新風險提示。\n", "utf8");
      const fileInput = ctx.page.locator("input[name='file']");
      await fileInput.waitFor({ state: "visible" });
      if (!wbInit?.report) {
        await ctx.page.locator("input[name='title']").fill("UX4 F05 修訂研究");
        const marketInput = ctx.page.locator("input[name='market']");
        if (!(await marketInput.inputValue())) await marketInput.fill("TWSE");
        const codeInput = ctx.page.locator("input[name='instrument_code']");
        if (!(await codeInput.inputValue())) await codeInput.fill("2330");
      }
      await fileInput.setInputFiles(uploadPath);
      await ctx.page.locator("textarea[name='change_summary']").fill("F05 修訂與版本比較");
      await ctx.page.locator("textarea[name='signal_text']").fill("合成對客訊號修訂文案");
      const uploaded = await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions`,
        () => ctx.page.getByRole("button", { name: "上傳並建立新版本" }).click(),
        201,
      );
      ctx.interact("file_upload", "上傳修訂版本");
      await waitNotLoading(ctx.page);
      const latestVer = uploaded.body?.versions?.find(v => v.id === uploaded.body?.report?.current_version_id) ?? uploaded.body?.versions?.[0] ?? null;
      const latestVerId = latestVer?.id ?? null;
      const reviewVersion = latestVer?.version ?? uploaded.etagVersion ?? reviewCase?.version ?? null;
      await waitTextInMain(ctx, "f05_diff_visible", "版本比較");

      // Independent professional review
      await ctx.visit("analyst-reviewer", `/reviews/${draft}`);
      await waitNotLoading(ctx.page);
      const profForm = ctx.page.locator("form").filter({ has: ctx.page.getByRole("button", { name: "送出覆核" }) }).first();
      await profForm.waitFor({ state: "visible" });
      await profForm.locator("select[name='review_type']").selectOption("professional").catch(() => {});
      await profForm.getByLabel("覆核結果").selectOption("approve");
      for (const box of ["source_confirmed", "figures_confirmed", "risks_confirmed"]) {
        await profForm.locator(`input[name='${box}']`).check();
      }
      await profForm.locator("textarea[name='note']").fill("F05 獨立專業覆核通過");
      const profRes = await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions/${latestVerId}/review`,
        () => profForm.getByRole("button", { name: "送出覆核" }).click(),
        201,
      );
      ctx.interact("click", "送出獨立專業覆核");
      await waitNotLoading(ctx.page);

      // Independent compliance review
      ctx.expectHttpStatus("GET", "/api/v1/decision-cases", 403);
      ctx.expectHttpStatus("GET", `/api/v1/review-cases/${draft}`, 403);
      await ctx.visit("compliance-reviewer", `/reviews/${draft}`);
      await waitNotLoading(ctx.page);
      const compForm = ctx.page.locator("form").filter({ has: ctx.page.getByRole("button", { name: "送出覆核" }) }).first();
      await compForm.waitFor({ state: "visible" });
      await compForm.locator("select[name='review_type']").selectOption("compliance").catch(() => {});
      await compForm.getByLabel("覆核結果").selectOption("approve");
      for (const box of ["source_confirmed", "figures_confirmed", "risks_confirmed"]) {
        await compForm.locator(`input[name='${box}']`).check();
      }
      await compForm.locator("textarea[name='note']").fill("F05 獨立法遵覆核通過");
      await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions/${latestVerId}/review`,
        () => compForm.getByRole("button", { name: "送出覆核" }).click(),
        201,
      );
      ctx.interact("click", "送出獨立法遵覆核");
      await waitNotLoading(ctx.page);

      // Qualified signer previews the exact formal signed version
      const signedVer = await observeJson(
        ctx,
        `/api/v1/report-versions/${model.version}`,
        () => ctx.visit("analyst-signer", `/report-versions/${model.version}/sign`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "f05_signer_preview_visible", ctx.page.locator("#main"), model.version);
      await ctx.after();
      ctx.item.original_ids = {
        review_case_id: draft,
        uploaded_version_id: latestVerId,
        model_version: model.version,
        report_version_number: signedVer?.version_number ?? signedVer?.version ?? null,
        source_download_sha256: dlSha,
        review_version: profRes.etagVersion ?? reviewVersion,
      };
      // Simulated signing on the newly revised draft requires formal publication scope + registered credential ID.
      ctx.setNotRun(
        "已完成 F05 下載、修改、上傳、版本比較、雙重異人覆核及正式版次預覽；惟合成環境未於畫面提供待簽草稿之合資格憑證 ID 以完成模擬簽署",
        ["待簽草稿之正式範圍凍結與合資格模擬簽署憑證"],
      );
      break;
    }
    case "F06": {
      const s01 = await observeJson(ctx, "/api/v1/crm/sources/S01", () => ctx.visit("sales", "/crm/worklists"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F06_visible", ctx.page.locator("#main"), "商機");
      const tab = ctx.page.getByRole("button", { name: /^S02\b/ }).first();
      if (await tab.count() > 0) {
        await observeJson(ctx, "/api/v1/crm/sources/S02", () => tab.click());
        ctx.interact("click", "選取 S02 來源頁籤");
        await waitNotLoading(ctx.page);
      }
      const hasClaimBtn = (await ctx.page.locator("#main button").filter({ hasText: /接手|認領/ }).count()) > 0;
      await ctx.after();
      ctx.item.original_ids = {
        opportunity_id: standard.opportunity_id,
        sales_s01: sales.S01,
        rule_version: s01?.active_rule ? `v${s01.active_rule}` : null,
      };
      if (!hasClaimBtn) {
        ctx.setNotRun(
          "已完成 F06 業務機會來源搜尋與入選／同意欄位檢視；惟當前合成商機均已指派，無可操作之個人接手按鈕",
          ["待個人接手之未指派合成商機"],
        );
      }
      break;
    }
    case "F07": {
      await ctx.page.evaluate(() => {
        try { window.sessionStorage.removeItem("longhao.crm.source"); } catch {}
      }).catch(() => {});
      const s01 = await observeJson(ctx, "/api/v1/crm/sources/S01/cohorts", () => ctx.visit("sales-supervisor", "/crm/funnel"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F07_visible", ctx.page.locator("#main"), "績效");
      const perfSection = ctx.page.locator("section[aria-label='原型 07 業務績效與篩選品質']");
      const s02Tab = perfSection.getByRole("button", { name: /^S02\b/ }).first();
      if (await s02Tab.count() > 0) {
        await observeJson(ctx, "/api/v1/crm/sources/S02/cohorts", () => s02Tab.click());
        ctx.interact("click", "切換 S02 績效");
        await waitNotLoading(ctx.page);
        await observeJson(ctx, "/api/v1/crm/sources/S01/cohorts", () => perfSection.getByRole("button", { name: /^S01\b/ }).first().click());
        ctx.interact("click", "切回 S01 績效");
        await waitNotLoading(ctx.page);
      }
      const ruleNum = s01?.cohorts?.[0]?.rule_number ?? s01?.screening?.[0]?.rule_number ?? s01?.active_rule ?? null;
      await ctx.after();
      ctx.item.original_ids = { sales_s01: sales.S01, rule_version: ruleNum ? `v${ruleNum}` : null };
      break;
    }
    case "F08": {
      await ctx.visit("finance-operator", "/finance/reconciliation");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.getByLabel("原付款 ID");
      await lookup.fill(standard.payment_id);
      ctx.interact("fill", "原付款 ID", standard.payment_id);
      const trace = await observeJson(
        ctx,
        `/api/v1/finance/payments/${standard.payment_id}/trace`,
        () => lookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "查詢");
      await textIncludes(ctx, "F08_visible", ctx.page.locator("#main"), "PSP 與銀行差異");
      await textIncludes(ctx, "F08_trace_amounts", ctx.page.locator("#main"), "36000 TWD");
      await ctx.visit("finance-checker", "/finance/reconciliation");
      await waitNotLoading(ctx.page);
      const reconList = await observeJson(ctx, "/api/v1/finance/revenue-runs", () => ctx.visit("finance-operator", "/finance/revenue"));
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F08_revenue_visible", ctx.page.locator("#main"), "期間收入認列");
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        settlement_import_id: finance.settlement_import_id,
        invoice_version: trace?.invoice?.version ?? null,
        revenue_run_version: reconList?.items?.[0]?.version ?? null,
      };
      break;
    }
    case "F09": {
      ctx.expectHttpStatus("GET", "/api/v1/applications", 403);
      const plansData = await observeJson(ctx, "/api/v1/subscriptions/plans", () => ctx.visit("sales", "/applications"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F09_sales_plan_visible", ctx.page.locator("#main"), "1200");
      await textIncludes(ctx, "F09_sales_queue_denied", ctx.page.locator("#main"), "無權限");
      const activePlans = (plansData?.items || []);
      same(ctx, "F09_no_disabled_plan_shown", activePlans.every(p => p.enabled !== false && p.active !== false), true, "data");
      await ctx.visit("member-a", "/applications");
      await waitNotLoading(ctx.page);
      const pickBtn = ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ }).first();
      await pickBtn.click();
      ctx.interact("click", "選擇模型訊號訂閱");
      const backBtn = ctx.page.getByRole("button", { name: "返回方案" });
      await backBtn.waitFor({ state: "visible" });
      await backBtn.click();
      ctx.interact("click", "返回方案");
      await ctx.after();
      ctx.item.original_ids = { models: upgrade.models, evaluation_version: upgrade.evaluation };
      break;
    }
    case "F10": {
      await ctx.visit("member-a", "/applications");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ }).first().click();
      ctx.interact("click", "選擇模型訊號訂閱");
      const checks = ctx.page.locator("input[type='checkbox']");
      await checks.nth(1).waitFor({ state: "visible" });
      await checks.nth(0).check();
      await checks.nth(1).check();
      ctx.interact("click", "勾選兩個模型");
      const preceding = ctx.page.locator("fieldset input[type='text'], fieldset input:not([type])").first();
      await preceding.fill("bad-contract");
      ctx.expectHttpStatus("POST", "/api/v1/subscriptions/applications", 422);
      await waitApiPostWithEtag(
        ctx,
        "/api/v1/subscriptions/applications",
        () => ctx.page.getByRole("button", { name: "建立申辦" }).click(),
        422,
      );
      ctx.interact("click", "送出格式錯誤原契約 ID");
      await waitTextInMain(ctx, "F10_error_preserved", "原契約 ID");
      same(ctx, "F10_input_kept", await preceding.inputValue(), "bad-contract", "dom");

      // Fix preceding contract, submit valid application, then withdraw it
      await preceding.fill("   ");
      const created = await waitApiPostWithEtag(
        ctx,
        "/api/v1/subscriptions/applications",
        () => ctx.page.getByRole("button", { name: "建立申辦" }).click(),
        201,
      );
      ctx.interact("click", "修正後建立申辦");
      const newAppId = created.body?.application_id ?? null;
      assert.ok(newAppId, "F10 missing created application_id");
      await ctx.page.waitForURL(url => url.hash === `#/applications/${newAppId}`);
      await waitTextInMain(ctx, "F10_new_app_progress_visible", "訂閱進度");
      const withdrawBtn = ctx.page.getByRole("button", { name: "放棄本次申辦" });
      await withdrawBtn.waitFor({ state: "visible" });
      const withdrawn = await waitApiPostWithEtag(
        ctx,
        `/api/v1/applications/${newAppId}/withdrawal`,
        () => withdrawBtn.click(),
        200,
      );
      ctx.interact("click", "放棄本次申辦");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "F10_withdrawn_visible", "已放棄");

      // Also verify completed stage receipts on upgrade application
      const appData = await observeJson(
        ctx,
        `/api/v1/subscriptions/applications/${upgrade.application_id}`,
        () => ctx.visit("member-a", `/applications/${upgrade.application_id}`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F10_visible", ctx.page.locator("#main"), upgrade.application_id);
      await textIncludes(ctx, "F10_receipts_visible", ctx.page.locator("#main"), "LegendFlow 同步");
      await ctx.after();
      ctx.item.original_ids = {
        application_id: upgrade.application_id,
        withdrawn_application_id: newAppId,
        contract_id: standard.contract_id,
        before_version: created.etagVersion ?? created.body?.application_version ?? created.body?.version ?? null,
        application_version: withdrawn.etagVersion ?? withdrawn.body?.version ?? withdrawn.body?.application_version ?? null,
        evaluation_version: appData?.evaluation_version ?? upgrade.evaluation,
      };
      break;
    }
    case "F11": {
      const delivData = await observeJson(
        ctx,
        "/api/v1/deliveries",
        () => ctx.visit("delivery-operator", `/deliveries?delivery=${model.delivery}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F11_visible", ctx.page.locator("#main"), model.delivery);
      const modelRow = (delivData?.items || []).find(r => r.id === model.delivery);
      await ctx.visit("delivery-operator", `/deliveries?delivery=${recovery.unknown[0]}`);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F11_unknown_notice", ctx.page.locator("#main"), "結果未明，僅查詢原交付，不重送。");
      const hasCorrectionOrRevoked = (delivData?.items || []).some(r => r.correction_of || r.state === "suppressed" || r.state === "revoked");
      await ctx.after();
      ctx.item.original_ids = {
        model_delivery: model.delivery,
        private_delivery: priv.delivery,
        unknown_delivery: recovery.unknown[0],
        delivery_version: modelRow?.version ?? null,
      };
      if (!hasCorrectionOrRevoked) {
        ctx.setNotRun(
          "已完成 F11 模型交付受理／送達與 unknown 查原檢視；惟合成資料缺乏更正連結與撤回紀錄以核對完整 F11 清單",
          ["具更正連結與撤回狀態之合成交付紀錄"],
        );
      }
      break;
    }
    case "F12": {
      await ctx.visit("member-portfolio-advisor", "/entitlements");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F12_contract_visible", ctx.page.locator("#main"), priv.contract);
      const advisorWs = await observeJson(
        ctx,
        `/api/v1/member-portfolio-workspaces/${priv.contract}`,
        () => ctx.page.locator(`button[data-contract="${priv.contract}"]`).click(),
      );
      ctx.interact("click", "開啟親帶契約詳情");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "F12_portfolio_visible", priv.portfolio);
      await ctx.visit("member-b", "/entitlements");
      await waitNotLoading(ctx.page);
      const memberBtn = ctx.page.locator(`button[data-contract="${priv.contract}"]`);
      const memberWs = await observeJson(
        ctx,
        `/api/v1/member-portfolio-workspaces/${priv.contract}`,
        () => memberBtn.click(),
      );
      ctx.interact("click", "會員乙切換檢視授權歷史與回報");
      await waitNotLoading(ctx.page);
      const authHist = ctx.page.locator("details").filter({ hasText: "授權履歷" }).first();
      if (await authHist.count() > 0) {
        await authHist.locator("summary").click();
        ctx.interact("click", "展開授權履歷");
      }
      await textIncludes(ctx, "F12_member_report_visible", ctx.page.locator("#main"), "執行狀態未知");
      await ctx.after();
      ctx.item.original_ids = {
        contract_id: priv.contract,
        portfolio_ref: priv.portfolio,
        workspace_version: memberWs?.version ?? advisorWs?.version ?? null,
      };
      break;
    }
    case "F13": {
      await ctx.visit("cms-operator", "/customers");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("姓名").fill("合成客戶甲");
      await observeJson(ctx, "/api/v1/customers", () => ctx.page.getByRole("button", { name: "搜尋" }).click());
      ctx.interact("click", "搜尋合成客戶甲");
      await waitNotLoading(ctx.page);
      const custData = await observeJson(
        ctx,
        `/api/v1/customers/${standard.customer_id}/360`,
        () => ctx.page.getByRole("button", { name: "開啟" }).first().click(),
      );
      ctx.interact("click", "開啟客戶 360");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F13_visible", ctx.page.locator("#main"), standard.customer_id);
      const btns = ctx.page.locator("#main button[aria-pressed]");
      if ((await btns.count()) > 0) {
        await btns.first().click();
        ctx.interact("click", "查看實際摘要");
      }
      ctx.expectHttpStatus("GET", `/api/v1/customers/${standard.customer_id}/360`, 403);
      ctx.expectHttpStatus("GET", `/api/v1/customers/${standard.customer_id}/360`, 404);
      await ctx.visit("member-b", `/customers/${standard.customer_id}`);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F13_cross_customer_denied", ctx.page.locator("#main"), "無權限");
      await ctx.after();
      ctx.item.original_ids = {
        customer_id: standard.customer_id,
        contract_id: standard.contract_id,
        customer_version: custData?.customer?.version ?? custData?.version ?? null,
      };
      break;
    }
    case "F14": {
      await ctx.visit("service-agent", "/support");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const advBtn = ctx.page.getByRole("button", { name: "顧問服務" }).first();
      if (await advBtn.count() > 0) {
        await observeJson(ctx, "/api/v1/service-cases", () => advBtn.click());
        ctx.interact("click", "切換顧問服務佇列");
        await waitNotLoading(ctx.page);
      }
      const supBtn = ctx.page.getByRole("button", { name: "行政客服與申訴" }).first();
      if (await supBtn.count() > 0) {
        await observeJson(ctx, "/api/v1/service-cases", () => supBtn.click());
        ctx.interact("click", "切換行政客服佇列");
        await waitNotLoading(ctx.page);
      }
      const caseBefore = await observeJsonWithEtag(
        ctx,
        `/api/v1/service-cases/${support.case_id}`,
        () => ctx.visit("service-agent", `/support/${support.case_id}`),
      );
      await waitNotLoading(ctx.page);
      const beforeVer = caseBefore.etagVersion ?? caseBefore.body?.version ?? null;
      let afterVer = beforeVer;
      const scopeSel = ctx.page.getByLabel("摘要可見範圍");
      if (await scopeSel.count() > 0) {
        await scopeSel.selectOption("internal");
        const occVal = new Intl.DateTimeFormat("sv-SE", {
          timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit",
          hour: "2-digit", minute: "2-digit", hour12: false,
        }).format(new Date()).replace(" ", "T");
        await ctx.page.locator("input[name='occurred']").fill(occVal);
        await ctx.page.locator("input[name='asset']").fill(support.evidence);
        await ctx.page.getByRole("textbox", { name: "內部筆記" }).fill("F14 內部處理筆記（不對客顯示）");
        const [added, refreshedRes] = await Promise.all([
          waitApiPostWithEtag(
            ctx,
            `/api/v1/service-cases/${support.case_id}/interactions`,
            () => ctx.page.getByRole("button", { name: "附加於原案件" }).click(),
          ),
          ctx.page.waitForResponse(matchAuthPath(`/api/v1/service-cases/${support.case_id}`, "GET")),
        ]);
        void added;
        ctx.interact("click", "附加內部筆記");
        await waitNotLoading(ctx.page);
        const refreshedBody = await refreshedRes.json().catch(() => null);
        afterVer = parseIntHeader(refreshedRes.headers()["etag"]) ?? refreshedBody?.version ?? afterVer;
        await waitTextInMain(ctx, "F14_internal_note_separated", "內部筆記");
      }
      await ctx.page.getByRole("button", { name: "案件歷程" }).first().click();
      ctx.interact("click", "開啟案件歷程");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F14_visible", ctx.page.locator("#main"), "客服");
      await textIncludes(ctx, "F14_timeline_internal_separated", ctx.page.locator("#main"), "內部筆記：");
      await ctx.visit("service-supervisor", `/support/${support.complaint}`);
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "F14_handoff_visible", "獨立法遵／申訴");
      await ctx.after();
      ctx.item.original_ids = {
        support_case_id: support.case_id,
        complaint_id: support.complaint,
        before_version: beforeVer,
        case_version: afterVer,
      };
      break;
    }
    case "F15": {
      await ctx.visit("finance-operator", "/finance/refunds");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.getByLabel("原付款 ID");
      await lookup.fill(standard.payment_id);
      ctx.interact("fill", "原付款 ID", standard.payment_id);
      const trace = await observeJson(
        ctx,
        `/api/v1/finance/payments/${standard.payment_id}/trace`,
        () => lookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "查詢原付款");
      await textIncludes(ctx, "F15_visible", ctx.page.locator("#main"), "退款工作佇列");
      const impact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.refund_id}/impact`,
        () => ctx.visit("finance-operator", `/finance/refunds/${finance.refund_id}`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F15_journal_visible", ctx.page.locator("#main"), finance.journal);
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        refund_id: finance.refund_id,
        pending_id: finance.pending,
        invoice_version: trace?.invoice?.version ?? null,
        refund_version: impact?.refund?.version ?? null,
      };
      break;
    }
    case "F16": {
      const amlList = await observeJson(ctx, "/api/v1/aml/cases", () => ctx.visit("aml-officer", "/aml/cases"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "aml_restricted_heading", ctx.page.locator("#main"), "AML/CFT 受限工作區");
      const firstCaseId = amlList?.items?.[0]?.id ?? null;
      let amlVer = amlList?.items?.[0]?.version ?? null;
      if (firstCaseId) {
        const officerDetail = await observeJson(
          ctx,
          `/api/v1/aml/cases/${firstCaseId}`,
          () => ctx.visit("aml-officer", `/aml/cases/${firstCaseId}`),
        );
        amlVer = officerDetail?.version ?? amlVer;
        await ctx.visit("aml-supervisor", `/aml/cases/${firstCaseId}`);
        await waitNotLoading(ctx.page);
      }
      await ctx.visit("sales", "/aml/cases");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "sales_neutral_panel", ctx.page.locator("#main"), "申請檢核狀態");
      const exportBtn = ctx.page.getByRole("button", { name: /匯出/ }).first();
      if (await exportBtn.count() > 0) {
        await exportBtn.click();
        ctx.interact("click", "匯出中性狀態");
      }
      await ctx.after();
      ctx.item.original_ids = { referred_payment_id: ctx.records.aml.refer_last, aml_case_id: firstCaseId, aml_version: amlVer };
      break;
    }
    case "F17": {
      const matDetail = await observeJson(
        ctx,
        `/api/v1/compliance/materials/${material}`,
        () => ctx.visit("compliance-reviewer", "/compliance"),
      ).catch(() => null);
      void matDetail;
      await waitNotLoading(ctx.page);
      await ctx.before();
      const policiesData = await observeJson(
        ctx,
        "/api/v1/compliance/policies",
        () => ctx.page.getByRole("button", { name: "制度版本", exact: true }).click(),
      );
      ctx.interact("click", "制度版本");
      await waitTextInMain(ctx, "F17_policy_heading", "制度版本與公司核定");
      await waitTextInMain(ctx, "F17_policy_tbd", "公司核定 TBD");
      const firstPolicyVer = policiesData?.items?.[0]?.revision ?? policiesData?.items?.[0]?.version ?? policiesData?.version ?? null;
      await ctx.after();
      ctx.item.original_ids = { material_id: material, policy_version: firstPolicyVer };
      break;
    }
    case "F18": {
      await ctx.visit("internal-auditor", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await openAuditPlansTab(ctx);
      const planBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await planBtn.waitFor({ state: "visible" });
      const planId = resolveAuditPlanId(audit);
      const planData = await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => planBtn.click(),
      );
      ctx.interact("click", "選取稽核計畫");
      await waitNotLoading(ctx.page);
      const sampleSummary = ctx.page.locator("details[id^='audit-sample-'] summary").first();
      if (await sampleSummary.count() > 0) {
        await sampleSummary.click();
        await ctx.page.getByRole("button", { name: "唯讀查看原始證據" }).first().click();
        ctx.interact("click", "唯讀查看原始證據");
        await waitNotLoading(ctx.page);
      }
      await ctx.visit("audit-reviewer", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await openAuditPlansTab(ctx);
      await ctx.after();
      ctx.item.original_ids = { audit_plan_id: planId, version: planData?.version ?? null };
      break;
    }
    case "F19": {
      const staffList = await observeJson(ctx, "/api/v1/people/staff", () => ctx.visit("hr-operator", "/admin/access"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F19_visible", ctx.page.locator("#main"), "人員資格與權限");
      const firstStaff = staffList?.items?.[0] ?? null;
      let staffRev = null;
      if (firstStaff?.staff_id) {
        const detail = await observeJson(ctx, `/api/v1/people/staff/${firstStaff.staff_id}`, () =>
          ctx.page.getByLabel("選擇人員").selectOption(firstStaff.staff_id),
        ).catch(() => null);
        staffRev = detail?.revision ?? null;
      }
      await ctx.after();
      ctx.item.original_ids = {
        staff_id: firstStaff?.staff_id ?? null,
        people_version: staffRev,
        policy_version: staffList?.policy?.version ?? null,
      };
      ctx.setNotRun(
        "已完成 F19 資格有效期與交易申報檢視；惟合成環境缺乏 ready_to_sign 且具第二位合資格承辦人之待辦以操作迴避改派",
        ["F19 可操作迴避與改派之待簽研究工作項"],
      );
      break;
    }
    case "F20": {
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const stateSelect = ctx.page.locator(".recovery-filters").getByLabel("結果");
      await stateSelect.selectOption("unknown");
      ctx.interact("select", "結果", "unknown");
      const recList = await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click());
      ctx.interact("click", "搜尋");
      await waitNotLoading(ctx.page);
      const lastRow = ctx.page.locator(".recovery-scroll tbody button.recovery-link").last();
      await lastRow.waitFor({ state: "visible" });
      let recVer = recList?.items?.[0]?.version ?? null;
      await lastRow.scrollIntoViewIfNeeded();
      const savedScroll = await ctx.page.evaluate(() => ({
        y: window.scrollY,
        top: document.querySelector(".recovery-scroll")?.scrollTop ?? 0,
      }));
      const detailRes = await observeJson(ctx, /\/api\/v1\/operations\/recovery\/[^/]+$/, () => lastRow.press("Enter"));
      ctx.interact("keyboard", "開啟未知列", "Enter");
      recVer = detailRes?.version ?? recVer;
      await ctx.page.locator(".recovery-detail").waitFor({ state: "visible" });
      await ctx.page.locator(".recovery-detail").getByRole("button", { name: "返回佇列" }).press("Enter");
      ctx.interact("keyboard", "返回佇列", "Enter");
      await ctx.page.locator(".recovery-detail").waitFor({ state: "detached" });
      const restoredScroll = await ctx.page.evaluate(() => ({
        y: window.scrollY,
        top: document.querySelector(".recovery-scroll")?.scrollTop ?? 0,
      }));
      same(ctx, "F20_dual_scroll_restored", Math.abs(restoredScroll.y - savedScroll.y) <= 2 && Math.abs(restoredScroll.top - savedScroll.top) <= 2, true, "dom");
      ctx.expectHttpStatus("GET", "/api/v1/operations/recovery", 403);
      await ctx.visit("member-a", "/operations/jobs");
      await waitNotLoading(ctx.page);
      same(ctx, "no_residual_recovery_rows_after_switch", await ctx.page.locator(".recovery-scroll tbody tr").count(), 0);
      await ctx.after();
      ctx.item.original_ids = { unknown_delivery: recovery.unknown[0], recovery_version: recVer };
      break;
    }
    case "F21": {
      await visitF21(ctx, "finance-operator", "/crm/funnel");
      await ctx.before();
      const controls = ctx.page.locator(".analytics-controls");
      await controls.getByLabel("資料模式").selectOption("module_data");
      ctx.interact("select", "資料模式", "module_data");
      const metricsData = await observeJson(ctx, metricsPath, () => controls.getByRole("button", { name: "套用" }).click());
      ctx.interact("click", "套用");
      await textIncludes(ctx, "f21_snapshot_visible", ctx.page.locator(".analytics > p:not([role])"), "指標口徑");
      await textIncludes(ctx, "f21_taipei_zone_visible", ctx.page.locator(".analytics > p:not([role])"), "Asia/Taipei");
      const recRow = ctx.page.locator(".analytics > .analytics-table tbody tr").filter({ has: ctx.page.getByText("對帳自動匹配率", { exact: true }) }).first();
      await recRow.waitFor({ state: "visible" });
      await observeJson(ctx, `${metricsPath}/automatic_reconciliation_rate/records`, () => recRow.getByRole("button", { name: /查看.*來源/ }).click());
      ctx.interact("click", "下鑽對帳自動匹配率來源");
      await waitNotLoading(ctx.page);
      await visitF21(ctx, "compliance-reviewer", "/crm/funnel", true);
      await textIncludes(ctx, "f21_denied_visible", ctx.page.locator(".analytics"), "目前身分無權查看此資料。");
      await ctx.after();
      ctx.item.original_ids = {
        dates: ctx.scenarios.midnight.dates,
        metric_version: metricsData?.metric_version ?? null,
      };
      break;
    }
    default:
      throw new Error(`Unhandled screen ID: ${ctx.item.id}`);
  }
}

// ---------------------------------------------------------------------------
// 5. Cross-flow checks (X1..X10)
// ---------------------------------------------------------------------------
async function runCross(ctx) {
  const { standard, upgrade, model, private: priv, finance, draft, sales } = ctx.records;
  switch (ctx.item.id) {
    case "X1": {
      const pubData = await observeJson(
        ctx,
        `/api/v1/publications/${model.publication}`,
        () => ctx.visit("service-agent", `/publications/${model.publication}`),
      );
      void pubData;
      const delivList = await observeJson(
        ctx,
        "/api/v1/deliveries",
        () => ctx.visit("delivery-operator", `/deliveries?publication=${model.publication}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "x1_model_delivery_visible", ctx.page.locator("#main"), model.delivery);
      const reloadBtn = ctx.page.getByRole("button", { name: /重新整理|查詢/ }).first();
      if (await reloadBtn.count() > 0) {
        await reloadBtn.click();
        ctx.interact("click", "重新整理交付列表");
        await waitNotLoading(ctx.page);
      }
      const samePub = (delivList?.items || []).filter(r => r.publication_id === model.publication);
      const x1Res = verifyX1MultiRecipientDeliveries(samePub, model.publication, model.content);
      ctx.item.original_ids = {
        decision_id: model.decision,
        publication_id: model.publication,
        delivery_id: model.delivery,
        recipient_count: x1Res.recipientCount,
        content_sha256: model.content,
        version: model.version,
      };
      if (x1Res.outcome === "failed") {
        throw new Error(`X1 verification failed: ${x1Res.reason}`);
      }
      if (x1Res.outcome === "not_run") {
        await ctx.after();
        ctx.setNotRun(x1Res.reason, x1Res.prerequisites);
        break;
      }
      same(ctx, "x1_data_content_sha_match", samePub.every(r => r.content_sha256 === model.content), true, "data");
      same(ctx, "x1_data_distinct_acceptance_ids", x1Res.acceptanceIds.length, x1Res.recipientCount, "data");
      const x1MainText = normalizeText(await ctx.page.locator("#main").innerText());
      const missingDeliveryDom = x1Res.deliveryIds.filter(id => !x1MainText.includes(id));
      const secondDeliveryId = x1Res.deliveryIds.find(id => id !== model.delivery) ?? x1Res.deliveryIds[0];
      ctx.check(
        "x1_multi_recipient_deliveries_visible",
        missingDeliveryDom.length === 0,
        `includes ${secondDeliveryId}`,
        x1MainText,
        "dom",
      );
      const contentPrefix = model.content.slice(0, 12);
      ctx.check(
        "x1_multi_recipient_content_match",
        x1MainText.includes(model.content) || x1MainText.includes(contentPrefix),
        `includes ${contentPrefix}`,
        x1MainText,
        "dom",
      );
      const missingAccDom = x1Res.acceptanceIds.filter(id => !x1MainText.includes(id));
      ctx.check(
        "x1_distinct_acceptance_ids",
        missingAccDom.length === 0,
        `includes ${x1Res.acceptanceIds[0]}`,
        x1MainText,
        "dom",
      );
      const anyDelivered = samePub.some(r => (Array.isArray(r.receipts) && r.receipts.length > 0) || Boolean(r.delivered_at));
      const presumedLeak = !anyDelivered && /(?:已送達|delivered)/i.test(x1MainText);
      ctx.check(
        "x1_delivery_not_presumed",
        !presumedLeak && x1MainText.includes(model.delivery),
        `includes ${model.delivery}`,
        x1MainText,
        "dom",
      );
      await ctx.after();
      break;
    }
    case "X2": {
      await ctx.visit("member-a", "/entitlements");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "x2_member_a_empty", ctx.page.locator("#main"), "目前沒有可檢視的親帶契約");
      await ctx.visit("member-b", "/entitlements");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x2_member_b_has_contract", ctx.page.locator("#main"), priv.contract);
      const startWithdraw = ctx.page.getByRole("button", { name: "撤回這筆授權" }).first();
      if (await startWithdraw.count() === 0) {
        await ctx.after();
        ctx.setNotRun("member-b 畫面無可點擊之撤回授權按鈕", ["可撤回授權操作入口"]);
        break;
      }
      await startWithdraw.click();
      ctx.interact("click", "撤回這筆授權");
      const confirmWithdraw = ctx.page.getByRole("button", { name: "確認撤回資料授權" });
      await confirmWithdraw.waitFor({ state: "visible" });
      const authResp = await observeJsonWithEtag(
        ctx,
        `/api/v1/member-portfolio-workspaces/${priv.contract}/authorization`,
        () => confirmWithdraw.click(),
        null,
        200,
        "POST",
      );
      ctx.interact("click", "確認撤回資料授權");
      await waitTextInMain(ctx, "x2_withdrawal_confirmed", "已撤回資料授權。");
      await ctx.extra("withdrawn");
      await ctx.visit("member-portfolio-advisor", "/entitlements");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x2_advisor_revoked", ctx.page.locator("#main"), "目前沒有可檢視的親帶契約");
      await ctx.visit("member-portfolio-supervisor", "/entitlements");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x2_supervisor_revoked", ctx.page.locator("#main"), "待會員確認資料用途");
      await ctx.after();
      ctx.item.original_ids = {
        contract_id: priv.contract,
        authorization_id: priv.authorization,
        authorization_version: authResp.etagVersion ?? authResp.body?.authorization?.version ?? authResp.body?.version ?? null,
      };
      break;
    }
    case "X3": {
      await ctx.visit("suitability-reviewer", `/suitability/assessments/${upgrade.assessment}`);
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "x3_assessment_visible", ctx.page.locator("#main"), "適合度詳情");
      const mainText = normalizeText(await ctx.page.locator("#main").innerText());
      const hasNoMatch = Boolean(ctx.records.no_match_assessment) || (mainText.includes("No Match") && !mainText.includes("Eligible"));
      const lookupInput = ctx.page.locator("#main input").first();
      if (await lookupInput.count() > 0) {
        await lookupInput.fill(standard.customer_id);
        ctx.interact("fill", "客戶 ID", standard.customer_id);
        const btn = ctx.page.getByRole("button", { name: /查詢|篩選/ }).first();
        if (await btn.count() > 0) {
          await btn.click();
          ctx.interact("click", "查詢評估");
          await waitNotLoading(ctx.page);
        }
      }
      ctx.item.original_ids = { assessment_id: upgrade.assessment, version: upgrade.evaluation };
      if (!hasNoMatch) {
        await ctx.after();
        ctx.setNotRun(
          "當前合成會員甲狀態仍符合資格，缺乏當前 no_match / suitability_denied 會員以驗證全拒禁止申辦（另跑 matching）",
          ["當前狀態為 no_match / suitability_denied 之合成會員"],
        );
        break;
      }
      await textIncludes(ctx, "x3_no_match_empty_candidates", ctx.page.locator("#main"), "No Match");
      await ctx.after();
      break;
    }
    case "X4": {
      const appData = await observeJson(
        ctx,
        `/api/v1/subscriptions/applications/${upgrade.rejected}`,
        () => ctx.visit("member-a", `/applications/${upgrade.rejected}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "x4_rejected_status", ctx.page.locator("#main"), "拒絕");
      const recheckBtn = ctx.page.getByRole("button", { name: "重新查詢" });
      if (await recheckBtn.count() > 0) {
        await recheckBtn.click();
        ctx.interact("click", "重新查詢拒絕升級案");
        await waitNotLoading(ctx.page);
      }
      const origContract = await observeJson(
        ctx,
        `/api/v1/contracts/${standard.contract_id}`,
        () => ctx.visit("contract-operator", `/contracts/${standard.contract_id}`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x4_original_effective", ctx.page.locator("#main"), "effective");
      await ctx.after();
      ctx.item.original_ids = {
        rejected_application_id: upgrade.rejected,
        original_contract_id: standard.contract_id,
        application_version: appData?.version ?? upgrade.evaluation,
        contract_version: origContract?.version ?? upgrade.evaluation,
      };
      break;
    }
    case "X5": {
      const currentUpload = (result, number) => {
        const currentId = result?.report?.current_version_id;
        const versions = result?.versions?.filter(row => row.id === currentId);
        assert.ok(currentId && versions?.length === 1, "X5 missing unique current version");
        const [current] = versions;
        assert.equal(current.version_number, number, "X5 unexpected upload number");
        assert.ok(Number.isSafeInteger(current.version) && current.version > 0, "X5 missing revision");
        return current;
      };
      await observeJson(
        ctx,
        `/api/v1/review-cases/${draft}`,
        () => ctx.visit("analyst", `/reviews/${draft}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "x5_draft_visible", ctx.page.locator("#main"), draft);
      const wbInit = await observeJson(
        ctx,
        `/api/v1/review-cases/${draft}/research-workbench`,
        () => ctx.page.reload(),
      );
      await waitNotLoading(ctx.page);

      // 1) Upload v1 draft
      const v1Path = join(ctx.uploadDir, "x5-v1.md");
      writeFileSync(v1Path, "# X5 草稿 v1\n\n待退修初版內容。\n", "utf8");
      if (!wbInit?.report) {
        await ctx.page.locator("input[name='title']").fill("UX4 X5 退修草稿");
        const mInput = ctx.page.locator("input[name='market']");
        if (!(await mInput.inputValue())) await mInput.fill("TWSE");
        const cInput = ctx.page.locator("input[name='instrument_code']");
        if (!(await cInput.inputValue())) await cInput.fill("2330");
      }
      await ctx.page.locator("input[name='file']").setInputFiles(v1Path);
      await ctx.page.locator("textarea[name='change_summary']").fill("X5 v1 初版");
      await ctx.page.locator("textarea[name='signal_text']").fill("X5 合成訊號 v1");
      const v1Upload = await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions`,
        () => ctx.page.getByRole("button", { name: "上傳並建立新版本" }).click(),
        201,
      );
      ctx.interact("file_upload", "上傳 X5 v1 草稿");
      await waitNotLoading(ctx.page);
      const v1 = currentUpload(v1Upload.body, 1);

      // 2) Reviewer returns v1
      await ctx.visit("analyst-reviewer", `/reviews/${draft}`);
      await waitNotLoading(ctx.page);
      const revForm = ctx.page.locator("form").filter({ has: ctx.page.getByRole("button", { name: "送出覆核" }) }).first();
      await revForm.waitFor({ state: "visible" });
      await revForm.getByLabel("覆核結果").selectOption("return");
      await revForm.locator("textarea[name='note']").fill("X5 退回補正");
      await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions/${v1.id}/review`,
        () => revForm.getByRole("button", { name: "送出覆核" }).click(),
        201,
      );
      ctx.interact("click", "退回 X5 v1 草稿");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "x5_v1_returned_visible", "退回");

      // 3) Stale-version review 412: keep ctx.page on returned v1 form while page2 uploads v2
      await ctx.page.reload();
      await waitNotLoading(ctx.page);
      const staleForm = ctx.page.locator("form").filter({ has: ctx.page.getByRole("button", { name: "送出覆核" }) }).first();
      await staleForm.waitFor({ state: "visible" });

      const { context: ctx2, page: page2 } = await ctx.openIsolatedPage("analyst");
      let v2 = null;
      try {
        if (!ctx.item.roles_used.includes("analyst")) ctx.item.roles_used.push("analyst");
        await ctx.visitOn(page2, "analyst", `/reviews/${draft}`);
        await waitNotLoading(page2);
        const v2Path = join(ctx.uploadDir, "x5-v2.md");
        writeFileSync(v2Path, "# X5 草稿 v2\n\n補正後待範圍驗證。\n", "utf8");
        await page2.locator("input[name='file']").setInputFiles(v2Path);
        await page2.locator("textarea[name='change_summary']").fill("X5 v2 補正版");
        await page2.locator("textarea[name='signal_text']").fill("X5 合成訊號 v2");
        const [v2Res] = await Promise.all([
          page2.waitForResponse(r =>
            r.request().method() === "POST"
            && new URL(r.url()).pathname === `/api/v1/review-cases/${draft}/research-versions`,
          ),
          page2.getByRole("button", { name: "上傳並建立新版本" }).click(),
        ]);
        same(ctx, "POST x5 v2 upload", v2Res.status(), 201, "http");
        v2 = currentUpload(await v2Res.json(), 2);
        assert.ok(v2?.id && v2.id !== v1.id, "X5 missing distinct v2 version id");
      } finally {
        await ctx2.close().catch(() => {});
      }

      // Now submit stale review on v1 in ctx.page -> expect 412!
      ctx.expectHttpStatus("POST", `/api/v1/review-cases/${draft}/research-versions/${v1.id}/review`, 412);
      await staleForm.getByLabel("覆核結果").selectOption("approve");
      for (const box of ["source_confirmed", "figures_confirmed", "risks_confirmed"]) {
        await staleForm.locator(`input[name='${box}']`).check();
      }
      await staleForm.locator("textarea[name='note']").fill("X5 舊版覆核應回 412");
      await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions/${v1.id}/review`,
        () => staleForm.getByRole("button", { name: "送出覆核" }).click(),
        412,
      );
      ctx.interact("click", "舊版覆核觸發 412");
      // A 412 reloads ResearchWorkbench and replaces the review form.
      const message = "版次已更新，請重新核對後送出。";
      const notice = ctx.page.locator("section.research-workbench > p[role='status']").filter({ hasText: message });
      await textEq(ctx, "x5_stale_review_412_visible", notice, message);

      // 4) Reload as analyst -> scope pending & freeze refused
      await ctx.visit("analyst", `/reviews/${draft}`);
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "x5_scope_pending_visible", "發布範圍待整合驗證");
      const v2Detail = await observeJson(
        ctx,
        `/api/v1/report-versions/${v2.id}`,
        () => ctx.visit("analyst", `/report-versions/${v2.id}/sign`),
      );
      await waitNotLoading(ctx.page);
      const canFreeze = Array.isArray(v2Detail?.allowed_actions) && v2Detail.allowed_actions.includes("freeze_report_version");
      const freezeBtn = ctx.page.getByRole("button", { name: "凍結此版本" });
      same(ctx, "x5_draft_cannot_freeze", !canFreeze && ((await freezeBtn.count()) === 0 || await freezeBtn.first().isDisabled()), true, "dom");

      // 5) Zero publication & zero delivery for v1/v2 (never fill review_case_id into member filter!)
      const pubList = await observeJson(ctx, "/api/v1/publications", () => ctx.visit("service-agent", "/publications"));
      await waitNotLoading(ctx.page);
      const draftPubs = (pubList?.items || []).filter(p => p.report_version_id === v1.id || p.report_version_id === v2.id);
      const pubMainText = normalizeText(await ctx.page.locator("#main").innerText());
      same(
        ctx,
        "x5_zero_publication_for_draft",
        draftPubs.length > 0 || pubMainText.includes(v1.id) || pubMainText.includes(v2.id),
        false,
        "dom",
      );
      const delivData = await observeJson(ctx, "/api/v1/deliveries", () => ctx.visit("delivery-operator", "/deliveries"));
      await waitNotLoading(ctx.page);
      const draftDelivs = (delivData?.items || []).filter(r =>
        r.report_version_id === v1.id || r.report_version_id === v2.id,
      );
      same(ctx, "x5_zero_delivery_for_draft", draftDelivs.length > 0, false, "data");
      await ctx.after();
      ctx.runState.draftV1Id = v1.id;
      ctx.runState.draftV2Id = v2.id;
      ctx.item.original_ids = {
        review_case_id: draft,
        v1_version_id: v1.id,
        v2_version_id: v2.id,
        v1_version_number: v1.version_number,
        v2_version_number: v2.version_number,
        review_version: v2.version,
      };
      break;
    }
    case "X6": {
      const x = ctx.scenarios.X6;
      const recoveryPath = "/api/v1/operations/recovery";
      const actionsPath = `${recoveryPath}/${x.signature}/actions`;
      const versionPath = `/api/v1/report-versions/${x.version}`;
      const row = ctx.page.locator(`#recovery-signature-${x.signature}`);
      const detail = ctx.page.locator(".recovery-detail");
      const query = detail.getByRole("button", { name: "查詢原始結果" });
      const back = detail.getByRole("button", { name: "返回佇列" });
      const drill = ctx.page.getByRole("button", { name: "查看Unknown 未解時間來源", exact: true });

      const statusSign = await observeJson(ctx, versionPath, () => ctx.visit("compliance-reviewer", `/report-versions/${x.version}/sign`));
      void statusSign;
      await ctx.before();
      const signBtn = ctx.page.locator(".m07-panel button").filter({ hasText: "確認簽署" });
      same(ctx, "x6_sign_disabled", await signBtn.isDisabled(), true);
      await ctx.page.getByRole("link", { name: "查詢分析師簽章原筆與安全恢復" }).click();
      ctx.interact("click", "查詢分析師簽章原筆與安全恢復");
      await row.press("Enter");
      ctx.interact("keyboard", "展開原筆簽章列", "Enter");
      await query.waitFor({ state: "visible" });
      await back.press("Enter");
      ctx.interact("keyboard", "返回佇列", "Enter");
      await detail.waitFor({ state: "detached" });
      const backState = await row.evaluate(btn => ({
        sameRow: document.activeElement === btn,
        focusVisible: btn.matches(":focus-visible"),
        collapsed: btn.getAttribute("aria-expanded") === "false",
      }));
      same(ctx, "x6_return_same_row", backState.sameRow, true);
      same(ctx, "x6_return_focus_visible", backState.focusVisible, true);
      same(ctx, "x6_return_collapsed", backState.collapsed, true);

      await ctx.page.keyboard.press("Enter");
      ctx.interact("keyboard", "重新展開原筆簽章列", "Enter");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const original = await readDlValue(detail.locator(".recovery-facts"), "原物件 ID");
      same(ctx, "x6_original_id", original, x.signature);

      let postCount = 0;
      const counter = req => {
        if (new URL(req.url()).pathname === actionsPath && req.method() === "POST") postCount++;
      };
      ctx.page.on("request", counter);
      try {
        ctx.expectHttpStatus("POST", actionsPath, 404);
        await Promise.all([
          ctx.page.waitForResponse(matchAuth(actionsPath, "POST")),
          ctx.page.waitForResponse(matchAuth(recoveryPath)),
          query.click(),
        ]);
        ctx.interact("click", "查詢原始結果");
        const alert = detail.getByRole("alert");
        await alert.waitFor({ state: "visible" });
        await textIncludes(ctx, "x6_revoked_alert", alert, "找不到原業務物件");
        same(ctx, "x6_single_lookup_post", postCount, 1);
        same(ctx, "x6_no_residual_rows", await row.count(), 0);
        same(ctx, "x6_no_residual_facts", await detail.locator(".recovery-facts").count(), 0);
        same(ctx, "x6_no_residual_actions", await detail.locator(".recovery-actions").count(), 0);
      } finally {
        ctx.page.off("request", counter);
      }
      await ctx.extra("revoked");

      await back.press("Enter");
      await detail.waitFor({ state: "detached" });
      ctx.expectHttpStatus("GET", versionPath, 404);
      await observeJson(ctx, versionPath, () => ctx.visit("compliance-reviewer", `/report-versions/${x.version}/sign`), null, 404);
      await textEq(ctx, "x6_version_denied", ctx.page.getByText("無權限或版本不存在。", { exact: true }), "無權限或版本不存在。");
      same(ctx, "x6_no_m07_panels", await ctx.page.locator(".m07-panel").count(), 0);

      await visitF21(ctx, "compliance-reviewer", "/crm/funnel", true);
      await textIncludes(ctx, "x6_kpi_denied", ctx.page.locator(".analytics"), "目前身分無權查看此資料。");
      same(ctx, "x6_kpi_no_drill", await drill.count(), 0);

      await visitF21(ctx, "analyst-reviewer", "/crm/funnel");
      await observeJson(ctx, `${metricsPath}/unknown_resolution_time/records`, () => drill.click());
      ctx.interact("click", "查看Unknown 未解時間來源");
      await textIncludes(ctx, "x6_reviewer_sees_pending", ctx.page.locator(".analytics-drill"), x.signature);

      await ctx.visit("analyst-reviewer", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await row.press("Enter");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      same(ctx, "x6_reviewer_original_id", await readDlValue(detail.locator(".recovery-facts"), "原物件 ID"), x.signature);
      await ctx.after();
      ctx.item.original_ids = {
        signature_id: x.signature,
        report_version_id: x.version,
        report_version_number: statusSign?.version_number ?? statusSign?.version ?? null,
      };
      break;
    }
    case "X7": {
      const delivData = await observeJson(
        ctx,
        "/api/v1/deliveries",
        () => ctx.visit("delivery-operator", `/deliveries?delivery=${model.delivery}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "x7_delivery_visible", ctx.page.locator("#main"), model.delivery);
      const samePub = (delivData?.items || []).filter(r => r.publication_id === model.publication);
      const memberARow = samePub.find(r => r.id === model.delivery) ?? null;
      const memberBDelivery = samePub.find(r =>
        r.id !== model.delivery && (!memberARow?.customer_id || r.customer_id !== memberARow.customer_id),
      )?.id ?? samePub.find(r => r.id !== model.delivery)?.id ?? null;
      const distinctRecipients = new Set(samePub.map(r => r.customer_id));
      const revokeBtn = ctx.page.getByRole("button", { name: /撤除單戶權益|撤回單戶/ });
      ctx.item.original_ids = {
        model_delivery: model.delivery,
        member_b_delivery: memberBDelivery,
        revocation_target_id: model.delivery,
        private_delivery: priv.delivery,
        model_publication: model.publication,
        recipient_count: distinctRecipients.size,
        version: model.version,
      };
      if (distinctRecipients.size < 2 || !memberBDelivery || (await revokeBtn.count()) === 0) {
        await ctx.after();
        ctx.setNotRun(
          `本輪 model.publication 僅 ${distinctRecipients.size} 戶且管理端無同版發布後撤除單戶權益之操作入口（另跑 delivery）`,
          ["同版雙戶發布及單戶撤權操作入口"],
        );
        break;
      }
      const [revokeResp] = await Promise.all([
        ctx.page.waitForResponse(res =>
          res.request().method() === "POST"
          && /^\/api\/v1\/(?:entitlements|deliveries)\//.test(new URL(res.url()).pathname),
        ),
        revokeBtn.first().click(),
      ]);
      ctx.interact("click", "撤除單戶權益");
      await waitNotLoading(ctx.page);
      const revokePath = new URL(revokeResp.url()).pathname;
      const revokeMatch = /^\/api\/v1\/(entitlements|deliveries)\/([^/]+)\/(?:revoke|revocations)$/.exec(revokePath);
      if (!revokeMatch) {
        throw new Error(`X7 unexpected revocation action path: ${revokePath}`);
      }
      if (revokeMatch[1] === "deliveries" && revokeMatch[2] !== model.delivery) {
        throw new Error(`X7 revocation targeted wrong delivery: ${revokeMatch[2]} !== ${model.delivery}`);
      }
      ctx.item.original_ids.revocation_target_id = revokeMatch[2];
      ctx.check("x7_revoke_http", [200, 204].includes(revokeResp.status()), "200 or 204", revokeResp.status(), "http");
      const revokeMainText = normalizeText(await ctx.page.locator("#main").innerText());
      ctx.check("x7_revoke_effective", /已撤除|已撤回|撤銷|revoked/i.test(revokeMainText), "已撤除 or 已撤回 or revoked", revokeMainText, "dom");

      const aFeed = await observeJson(ctx, "/api/v1/deliveries", () => ctx.visit("member-a", "/deliveries"));
      await waitNotLoading(ctx.page);
      const aFeedText = normalizeText(await ctx.page.locator("#main").innerText());
      ctx.expectHttpStatus("GET", `/api/v1/deliveries/${model.delivery}`, 403);
      ctx.expectHttpStatus("GET", `/api/v1/deliveries/${model.delivery}`, 404);
      const [aDetailRes] = await Promise.all([
        ctx.page.waitForResponse(
          res => res.request().method() === "GET" && new URL(res.url()).pathname === `/api/v1/deliveries/${model.delivery}`,
          { timeout: 10000 },
        ).catch(() => null),
        ctx.visit("member-a", `/deliveries/${model.delivery}`),
      ]);
      await waitNotLoading(ctx.page);
      const aDetailText = normalizeText(await ctx.page.locator("#main").innerText());

      const bFeed = await observeJson(ctx, "/api/v1/deliveries", () => ctx.visit("member-b", "/deliveries"));
      await waitNotLoading(ctx.page);
      const [bDetailRes] = await Promise.all([
        ctx.page.waitForResponse(
          res => res.request().method() === "GET" && new URL(res.url()).pathname === `/api/v1/deliveries/${memberBDelivery}`,
          { timeout: 10000 },
        ).catch(() => null),
        ctx.visit("member-b", `/deliveries/${memberBDelivery}`),
      ]);
      await waitNotLoading(ctx.page);
      const bDetailText = normalizeText(await ctx.page.locator("#main").innerText());

      const aDetailStatus = aDetailRes?.status() ?? null;
      const bDetailStatus = bDetailRes?.status() ?? null;
      const x7Res = verifyX7PostRevocation({
        revokeStatus: revokeResp.status(),
        revokePath,
        memberADetailStatus: aDetailStatus,
        memberAFeedItems: aFeed?.items ?? [],
        memberBDetailStatus: bDetailStatus,
        memberBFeedItems: bFeed?.items ?? [],
        publicationId: model.publication,
        memberADeliveryId: model.delivery,
        memberBDeliveryId: memberBDelivery,
      });
      if (!x7Res.ok) {
        throw new Error(`X7 post-revocation check failed: ${x7Res.reason}`);
      }
      ctx.check("x7_member_a_detail_http", [403, 404].includes(aDetailStatus), "403 or 404", aDetailStatus, "http");
      same(ctx, "x7_member_b_detail_http", bDetailStatus, 200, "http");
      same(ctx, "x7_member_a_feed_data_empty", (aFeed?.items || []).filter(r => r.publication_id === model.publication || r.id === model.delivery).length, 0, "data");
      same(ctx, "x7_member_a_feed_empty", aFeedText.includes(model.delivery), false, "dom");
      ctx.check(
        "x7_member_a_denied",
        /無權限|找不到|不存在|查無|denied|403|404/i.test(aDetailText) && !aDetailText.includes(model.content),
        "無權限 or 找不到 or 查無",
        aDetailText,
        "dom",
      );
      ctx.check("x7_member_b_still_readable", bDetailText.includes(memberBDelivery), `includes ${memberBDelivery}`, bDetailText, "dom");
      await ctx.after();
      break;
    }
    case "X8": {
      await ctx.visit("finance-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const row = ctx.page.locator(`#recovery-refund-${finance.pending}`);
      if (await row.count() === 0) {
        await ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click();
        await waitNotLoading(ctx.page);
      }
      await row.click();
      ctx.interact("click", "開啟待查原退款列");
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const keyBefore = await readDlValue(detail.locator(".recovery-facts"), "原查詢鍵指紋");
      const queryBtn = detail.getByRole("button", { name: "查詢原始結果" });
      await observeJson(ctx, `/api/v1/operations/recovery/${finance.pending}/actions`, () => queryBtn.click(), null, 200, "POST");
      ctx.interact("click", "同鍵查詢原始結果");
      await waitNotLoading(ctx.page);
      const keyAfter = await readDlValue(detail.locator(".recovery-facts"), "原查詢鍵指紋");
      same(ctx, "x8_same_lookup_key", keyAfter, keyBefore, "dom");

      await ctx.visit("finance-operator", `/finance/refunds/${finance.pending}`);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x8_pending_unknown", ctx.page.locator("#main"), "外部結果未知，待查原單");
      same(ctx, "x8_no_resubmit_button", await ctx.page.getByRole("button", { name: "向 PSP 送出已核准退款" }).count(), 0, "dom");

      await ctx.visit("finance-operator", `/finance/refunds/${finance.refund_id}`);
      await waitNotLoading(ctx.page);
      const impact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.refund_id}/impact`,
        () => ctx.page.getByRole("button", { name: "重查進度" }).click(),
      );
      ctx.interact("click", "重查原退款調帳影響");
      await waitNotLoading(ctx.page);
      same(ctx, "x8_refund_adjusted_state", impact?.refund?.state, "accounting_adjusted", "data");
      same(ctx, "x8_journal_matches_record", impact?.journal?.id, finance.journal, "data");
      same(ctx, "x8_receipt_matches_record", impact?.provider_receipt_asset_id, finance.receipt, "data");
      await textIncludes(ctx, "x8_confirmed_single_journal", ctx.page.locator("#main"), finance.journal);
      const replayBtn = ctx.page.getByRole("button", { name: /重放回調|重送回調|webhook/i });
      ctx.item.original_ids = {
        pending_refund_id: finance.pending,
        confirmed_refund_id: finance.refund_id,
        journal_id: finance.journal,
        receipt_id: finance.receipt,
        lookup_key_sha256: keyAfter,
        refund_version: impact?.refund?.version ?? ctx.observedVersion("/refunds/"),
      };
      if ((await replayBtn.count()) === 0) {
        await ctx.after();
        ctx.setNotRun(
          "已完成 pending 同鍵查原、禁重送與原案單一分錄核對；惟管理端無重放 PSP 退款回調入口（同鍵回調重放另驗 qa/test_ux_v4_finance.py）",
          ["管理端或受控工作階段可觸發 PSP 退款回調重放入口"],
        );
        break;
      }
      const [replayResp] = await Promise.all([
        ctx.page.waitForResponse(res =>
          res.request().method() === "POST"
          && new RegExp(`^/api/v1/finance/refunds/${finance.refund_id}/(?:callback|webhook|replay)`).test(new URL(res.url()).pathname),
        ),
        replayBtn.first().click(),
      ]);
      ctx.interact("click", "重放 PSP 退款回調");
      await waitNotLoading(ctx.page);
      const afterImpact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.refund_id}/impact`,
        () => ctx.page.getByRole("button", { name: "重查進度" }).click(),
      );
      const x8Res = verifyX8SingleSubmissionAndPosting({
        replayStatus: replayResp.status(),
        beforeImpact: impact,
        afterImpact,
        expectedJournalId: finance.journal,
      });
      if (!x8Res.ok) {
        throw new Error(`X8 replay verification failed: ${x8Res.reason}`);
      }
      same(ctx, "x8_data_single_submission_after_replay", x8Res.submissionCount, 1, "data");
      same(ctx, "x8_data_single_posting_after_replay", x8Res.postingCount, 1, "data");
      await textIncludes(ctx, "x8_single_submission_after_replay", ctx.page.locator("#main"), finance.receipt);
      same(ctx, "x8_single_posting_after_replay", await ctx.page.locator("#main").getByText(finance.journal).count(), 1, "dom");
      await ctx.after();
      break;
    }
    case "X9": {
      const paymentId = ctx.records.aml.refer_last;
      await ctx.visit("aml-officer", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
      ctx.interact("fill", "案件、申請或原付款 ID", paymentId);
      await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      ctx.interact("click", "搜尋受限案件");
      const caseBtn = ctx.page.locator(".m04-case-row button").first();
      await caseBtn.waitFor({ state: "visible" });
      const caseId = normalizeText(await caseBtn.innerText());
      const officerCase = await observeJson(
        ctx,
        `/api/v1/aml/cases/${caseId}`,
        () => caseBtn.click(),
      );
      ctx.interact("click", "AML 專責開啟受限案件");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x9_officer_sees_case", ctx.page.locator("#main"), caseId);

      const supCase = await observeJson(
        ctx,
        `/api/v1/aml/cases/${caseId}`,
        () => ctx.visit("aml-supervisor", `/aml/cases/${caseId}`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x9_supervisor_sees_case", ctx.page.locator("#main"), caseId);

      ctx.expectHttpStatus("GET", `/api/v1/aml/cases/${caseId}`, 403);
      ctx.expectHttpStatus("GET", `/api/v1/aml/cases/${caseId}`, 404);
      const [salesCaseRes] = await Promise.all([
        ctx.page.waitForResponse(
          res => res.request().method() === "GET" && new URL(res.url()).pathname === `/api/v1/aml/cases/${caseId}`,
          { timeout: 10000 },
        ).catch(() => null),
        ctx.visit("sales", `/aml/cases/${caseId}`),
      ]);
      await waitNotLoading(ctx.page);
      const salesCaseStatus = salesCaseRes?.status() ?? null;
      ctx.check("x9_sales_case_http_denied", [403, 404].includes(salesCaseStatus), "403 or 404", salesCaseStatus, "http");
      await textIncludes(ctx, "x9_sales_denied_aml_case", ctx.page.locator("#main"), "無權限檢視此資料");
      const salesAttCount = await ctx.page.locator("a[href*='/attachments'], button:has-text('附件')").count();
      same(ctx, "x9_sales_no_restricted_attachment", salesAttCount, 0, "dom");

      await ctx.visit("sales", "/aml/cases");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x9_sales_neutral_panel", ctx.page.locator("#main"), "申請檢核狀態");
      const salesVisibleText = normalizeText(await ctx.page.locator("#main").innerText());
      const secondTenantOpt = await ctx.page.locator(".identity select option").evaluateAll(opts => {
        const hit = opts.find(o => /tenant-?2|第二租戶|他租戶/i.test(o.textContent || "") || /^tenant-(?:[2-9]|[1-9]\d+)/i.test(o.value || ""));
        return hit ? hit.value : null;
      });
      const validSecondTenant = (
        typeof secondTenantOpt === "string"
        && SECOND_TENANT_IDENTITY_RE.test(secondTenantOpt)
        && !VALID_SYNTHETIC_ROLES.has(secondTenantOpt)
      ) ? secondTenantOpt : null;
      ctx.item.original_ids = {
        aml_case_id: caseId,
        payment_id: paymentId,
        case_version: supCase?.version ?? officerCase?.version ?? ctx.observedVersion("/aml/cases/"),
        cross_tenant_identity: validSecondTenant,
      };
      if (!validSecondTenant) {
        await ctx.after();
        ctx.setNotRun(
          "已完成 AML 專責／主管覆核與業務 403/404 拒讀及中性視圖驗證；惟管理端合成工作階段僅具單一租戶身分，無法於瀏覽器驗證跨租戶查無（另驗 qa/test_ux_v4_aml.py）",
          ["第二租戶合成身分"],
        );
        break;
      }
      ctx.expectHttpStatus("GET", `/api/v1/aml/cases/${caseId}`, 404);
      const [crossRes] = await Promise.all([
        ctx.page.waitForResponse(
          res => res.request().method() === "GET" && new URL(res.url()).pathname === `/api/v1/aml/cases/${caseId}`,
          { timeout: 10000 },
        ).catch(() => null),
        ctx.visit(validSecondTenant, `/aml/cases/${caseId}`),
      ]);
      await waitNotLoading(ctx.page);
      const crossStatus = crossRes?.status() ?? null;
      const crossBody = crossRes ? await crossRes.text().catch(() => "") : "";
      const crossVisible = normalizeText(await ctx.page.locator("#main").innerText());
      const x9Res = verifyX9CrossTenantIsolation({
        salesCaseStatus,
        salesVisibleText,
        restrictedMarkers: [caseId],
        crossTenantCaseStatus: crossStatus,
        crossTenantBody: crossBody,
        crossTenantVisibleText: crossVisible,
        caseId,
      });
      if (!x9Res.ok) {
        throw new Error(`X9 cross-tenant isolation failed: ${x9Res.reason}`);
      }
      same(ctx, "x9_cross_tenant_http_status", crossStatus, 404, "http");
      ctx.check(
        "x9_cross_tenant_not_found",
        /找不到|不存在|查無|無權限|not found/i.test(crossVisible) && !crossVisible.includes(caseId),
        "找不到 or 不存在 or 無權限",
        crossVisible,
        "dom",
      );
      await ctx.after();
      break;
    }
    case "X10": {
      await ctx.visit("sales-supervisor", "/crm/worklists");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const s01Tab = ctx.page.getByRole("button", { name: /^S01\b/ }).first();
      await s01Tab.click();
      ctx.interact("click", "切換 S01 來源規則");
      await waitNotLoading(ctx.page);
      const draftDetails = ctx.page.locator("details").filter({ hasText: "建立下一版草稿" }).first();
      if (await draftDetails.count() === 0) {
        ctx.item.original_ids = {
          sales_s01: sales.S01,
          rule_version: ctx.observedVersion("/crm/sources/S01/rules"),
          baseline_rule_version: "v1",
          v1_mature_denominator: 0,
          v2_mature_denominator: 0,
        };
        await ctx.after();
        ctx.setNotRun(
          "S01 目前無可建立下一版草稿並異人核准之入口",
          ["可建立並異人核准之 S01 規則版本入口"],
        );
        break;
      }
      let v2RuleVersion = null;
      await draftDetails.locator("summary").click();
      ctx.interact("click", "展開建立下一版草稿");
      const futureTaipei = new Intl.DateTimeFormat("sv-SE", {
        timeZone: "Asia/Taipei",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(new Date(Date.now() + 2 * 86400_000)).replace(" ", "T");
      await draftDetails.locator("input[name='effective_from']").fill(futureTaipei);
      const drafted = await waitApiPost(ctx, "/api/v1/crm/sources/S01/rules", () =>
        draftDetails.getByRole("button", { name: "儲存草稿" }).click(),
      );
      ctx.interact("click", "儲存 v2 草稿");
      await waitNotLoading(ctx.page);
      v2RuleVersion = drafted?.number ?? null;
      const simBtn = ctx.page.getByRole("button", { name: "模擬" }).first();
      await simBtn.waitFor({ state: "visible" });
      await waitApiPost(ctx, "/api/v1/crm/sources/S01/rules", () => simBtn.click());
      ctx.interact("click", "模擬 v2 規則");
      await waitNotLoading(ctx.page);

      await ctx.visit("sales-supervisor-2", "/crm/worklists");
      await waitNotLoading(ctx.page);
      await ctx.page.getByRole("button", { name: /^S01\b/ }).first().click();
      await waitNotLoading(ctx.page);
      const approveBtn = ctx.page.getByRole("button", { name: "核准生效排程" }).first();
      await approveBtn.waitFor({ state: "visible" });
      const approved = await waitApiPost(ctx, "/api/v1/crm/sources/S01/rules", () => approveBtn.click());
      ctx.interact("click", "異人核准 v2 生效排程");
      await waitNotLoading(ctx.page);
      v2RuleVersion = approved?.number ?? v2RuleVersion;
      assert.ok(Number.isInteger(v2RuleVersion) && v2RuleVersion >= 2, `X10 expected rule version >= 2, got ${String(v2RuleVersion)}`);
      const ruleRow = ctx.page.locator(".m10-table-scroll tbody tr").filter({
        has: ctx.page.locator("td:first-child", { hasText: new RegExp(`^v${v2RuleVersion}$`) }),
      }).first();
      await ruleRow.waitFor({ state: "visible" });
      const ruleVerText = normalizeText(await ruleRow.locator("td").nth(0).innerText());
      const ruleStatusText = normalizeText(await ruleRow.locator("td").nth(2).innerText());
      const rowActual = `${ruleVerText} · ${ruleStatusText}`;
      ctx.check(
        "x10_v2_approved_visible",
        ruleVerText === `v${v2RuleVersion}` && (ruleStatusText === "已核准" || ruleStatusText === "生效中"),
        `v${v2RuleVersion} · 已核准 or v${v2RuleVersion} · 生效中`,
        rowActual,
        "dom",
      );

      const verFilter = ctx.page.getByLabel("篩選已處理結果的規則版本");
      if (await verFilter.count() > 0) {
        await verFilter.selectOption("1");
        ctx.interact("select", "篩選規則版本", "1");
        await waitNotLoading(ctx.page);
      }
      const supCohorts = await observeJson(
        ctx,
        "/api/v1/crm/sources/S01/cohorts",
        () => ctx.visit("sales-supervisor", "/crm/funnel"),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x10_funnel_v1", ctx.page.locator("#main"), "v1");
      // The supervisor's matching panels disappear after switching to marketing.
      const pair = compareMatureCohorts(supCohorts, 1, v2RuleVersion ?? 2);
      if (pair.outcome === "passed") {
        const panels = ctx.page.locator("section[aria-label='原型 07 業務績效與篩選品質']").locator("section.m10-panel");
        for (const [version, row] of [["v1", pair.baseline], ["v2", pair.current]]) {
          const panel = panels.nth(supCohorts.cohorts.indexOf(row));
          const heading = panel.locator("h3");
          const cell = panel.locator("tbody tr").first().locator("td").nth(1);
          await ctx.ensureVisibleInViewport(cell, "來源整體樣本／分母");
          const actual = normalizeText(await heading.innerText()) + " · " + normalizeText(await cell.innerText());
          const expected = row.offer + "・v" + row.rule_number + "・" + row.month + " · " + cohortCounts(row);
          same(ctx, "x10_" + version + "_mature_denominator_visible", actual, expected);
        }
      }

      const mktCohorts = await observeJson(
        ctx,
        "/api/v1/crm/sources/S01/cohorts",
        () => ctx.visit("marketing", "/crm/funnel"),
      );
      ctx.interact("click", "行銷檢視 S01 績效");
      await waitNotLoading(ctx.page);
      same(ctx, "x10_marketing_no_drill_link", await ctx.page.getByRole("link", { name: "查看來源規則與候選" }).count(), 0, "dom");
      const x10Res = checkMarketingCohorts(mktCohorts) ?? pair;
      ctx.item.original_ids = {
        sales_s01: sales.S01,
        rule_version: pair.current ? "v" + pair.current.rule_number : ctx.observedVersion("/crm/sources/S01/rules"),
        baseline_rule_version: "v1",
        v1_mature_denominator: x10Res.v1MatureDenominator ?? 0,
        v2_mature_denominator: x10Res.v2MatureDenominator ?? 0,
      };
      if (x10Res.outcome === "failed") {
        throw new Error(`X10 verification failed: ${x10Res.reason}`);
      }
      if (x10Res.outcome === "not_run") {
        await ctx.after();
        ctx.setNotRun(x10Res.reason, x10Res.prerequisites);
        break;
      }
      ctx.check(
        "x10_data_dual_mature_denominators",
        x10Res.v1MatureDenominator > 0 && x10Res.v2MatureDenominator > 0,
        ">= 1",
        Math.min(x10Res.v1MatureDenominator, x10Res.v2MatureDenominator),
        "data",
      );
      await ctx.after();
      break;
    }
    default:
      throw new Error(`Unhandled cross ID: ${ctx.item.id}`);
  }
}

// ---------------------------------------------------------------------------
// 6. Interactions (keyboard, forms, handoff, receipts)
// ---------------------------------------------------------------------------
async function runInteraction(ctx) {
  const { standard, support, draft, model, private: priv, audit, finance } = ctx.records;
  switch (ctx.item.id) {
    case "forms": {
      // 1) Blank submission (空白) on /applications lookup
      await ctx.visit("member-a", "/applications");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.locator(".lookup input").first();
      await lookup.fill("   ");
      ctx.interact("fill", "空白申辦查詢", "   ");
      await ctx.page.getByRole("button", { name: "開啟", exact: true }).click();
      ctx.interact("click", "送出空白查詢");
      await waitTextInMain(ctx, "forms_blank_error", "請輸入訂閱申辦 ID");

      // 2) Format error (格式錯) with input preserved
      // Checkout renders the form before the matching request chooses its controls.
      const matchingPath = "/api/v1/member/portfolio-matching";
      const form = ctx.page.locator("form.panel").filter({ has: ctx.page.getByRole("heading", { name: /訂閱申辦 · 模型訊號訂閱/ }) });
      let matching = await observeJson(ctx, matchingPath,
        () => ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ }).first().click());
      if (matching.declined) {
        matching = await observeJson(ctx, matchingPath + "/selection",
          () => form.getByRole("button", { name: "重新選擇模型" }).click(), null, 200, "POST");
      }
      if (matching.handoff_id) {
        await textEq(ctx, "forms_confirmed_handoff", form.locator("section p"), `模型選擇已確認 · ${matching.handoff_id}`);
      } else {
        const checks = form.locator("input[type='checkbox']:enabled");
        await checks.nth(1).waitFor({ state: "visible" });
        await checks.nth(0).check();
        await checks.nth(1).check();
      }
      const preceding = form.getByLabel("原契約 ID（僅升級填寫）");
      await preceding.fill("bad-contract");
      ctx.expectHttpStatus("POST", "/api/v1/subscriptions/applications", 422);
      await waitApiPostWithEtag(
        ctx,
        "/api/v1/subscriptions/applications",
        () => ctx.page.getByRole("button", { name: "建立申辦" }).click(),
        422,
      );
      ctx.interact("click", "送出格式錯誤原契約 ID");
      await textIncludes(ctx, "forms_format_error_preserved", form.locator("#preceding-contract-error[role='alert']"), "原契約 ID 請填寫有效的 UUID");
      same(ctx, "forms_format_input_kept", await preceding.inputValue(), "bad-contract", "dom");

      // 3) Cross-field contradiction (跨欄矛盾) on F15 refund preview -> 422 + preserved input
      await ctx.visit("finance-operator", "/finance/refunds");
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("原付款 ID").fill(standard.payment_id);
      const trace = await observeJson(
        ctx,
        `/api/v1/finance/payments/${standard.payment_id}/trace`,
        () => ctx.page.getByLabel("原付款 ID").locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("fill", "F15 原付款 ID", standard.payment_id);
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("退款理由代碼").fill("form_validation_check");
      await ctx.page.getByLabel("試算政策版本").fill("v1");
      await ctx.page.getByLabel("客戶退款申請證據 ID").fill(finance.request_evidence);
      // An overpayment is a 409. The matrix calls for an earned reversal without a recognition (422).
      assert.ok(standard.invoice_line_id && finance.recognition && trace?.payment_id === standard.payment_id);
      assert.ok(trace.invoice?.lines.some(line => line.invoice_line_id === standard.invoice_line_id));
      assert.ok(trace.recognitions?.some(row => row.recognition_id === finance.recognition));
      await ctx.page.getByLabel("原發票明細").first().selectOption(standard.invoice_line_id);
      const recognition = ctx.page.getByLabel("原收入認列").first();
      const earnedInput = ctx.page.getByLabel("已認列沖回").first();
      assert.equal(await recognition.inputValue(), "");
      await earnedInput.fill("100");
      ctx.expectHttpStatus("POST", "/api/v1/finance/refunds/preview", 422);
      await waitApiPostWithEtag(
        ctx,
        "/api/v1/finance/refunds/preview",
        () => ctx.page.getByRole("button", { name: "試算" }).click(),
        422,
      );
      ctx.interact("click", "已認列沖回未選原收入認列");
      const reason = "earned_reversal_amount requires recognition_id";
      await textIncludes(ctx, "forms_missing_recognition", ctx.page.locator("#main [role='alert']").filter({ hasText: reason }), reason);
      same(ctx, "forms_cross_field_input_kept", await earnedInput.inputValue(), "100", "dom");
      await ctx.extra("f15-validation");

      // 4) Corrected state & receipt (修正後狀態及回執)
      await recognition.selectOption(finance.recognition);
      const previewRes = await waitApiPostWithEtag(
        ctx,
        "/api/v1/finance/refunds/preview",
        () => ctx.page.getByRole("button", { name: "試算" }).click(),
        200,
      );
      ctx.interact("click", "補選原收入認列後重送試算");
      const preview = previewRes.body;
      assert.equal(preview?.original_payment_id, standard.payment_id);
      assert.deepEqual(preview.requested_amount, { amount: "100", currency: "TWD" });
      assert.equal(preview.allocations?.length, 1);
      assert.equal(preview.allocations[0].invoice_line_ref, standard.invoice_line_id);
      assert.equal(preview.allocations[0].recognition_id, finance.recognition, "forms preview recognition mismatch");
      assert.deepEqual(preview.allocations[0].earned_reversal_amount, preview.requested_amount);
      assert.ok(HEX64.test(preview.preview_sha256));
      const previewPanel = ctx.page.locator("section[aria-label='退款試算結果']");
      await previewPanel.waitFor({ state: "visible" });
      await textIncludes(ctx, "forms_corrected_preview_receipt", previewPanel, "退款 100 TWD");
      await textIncludes(ctx, "forms_f15_visible", ctx.page.locator("#main"), "依原發票試算退款");
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        assessment_id: ctx.records.upgrade.assessment,
        preview_sha256: previewRes.body?.preview_sha256 ?? null,
        invoice_version: trace?.invoice?.version ?? null,
        evaluation_version: ctx.records.upgrade.evaluation,
      };
      break;
    }
    case "handoff": {
      // 1) Self-approval denial vs independent checker control
      const impact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}/impact`,
        () => ctx.visit("finance-operator", `/finance/refunds/${finance.pending}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      same(ctx, "maker_cannot_self_approve_refund", await ctx.page.getByRole("button", { name: "送出覆核決定" }).count(), 0, "dom");
      await ctx.visit("finance-checker", `/finance/refunds/${finance.pending}`);
      await waitNotLoading(ctx.page);
      const approveBtn = ctx.page.getByRole("button", { name: "送出覆核決定" });
      same(ctx, "checker_sees_approval_control", await approveBtn.count(), 1, "dom");
      await ctx.page.getByRole("button", { name: "重查進度" }).click();
      ctx.interact("click", "重查待核退款權限");
      await waitNotLoading(ctx.page);

      // 2) Unauthorized role denial (越權拒絕)
      ctx.expectHttpStatus("GET", `/api/v1/finance/refunds/${finance.pending}`, 403);
      await ctx.visit("sales", `/finance/refunds/${finance.pending}`);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "handoff_unauthorized_denied", ctx.page.locator("#main [role='alert']").first(), "forbidden");

      // 3) Invalidated / stale handoff version (失效, 412) on dedicated recovery row unknown[4]
      const staleId = ctx.records.recovery.unknown[4];
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.page.locator(".recovery-filters").getByLabel("原物件／Correlation ID／Provider").fill(staleId);
      await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click());
      const staleRow = ctx.page.locator(`#recovery-delivery-${staleId}`);
      const initialRec = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${staleId}`,
        () => staleRow.click(),
      );
      const staleDetail = ctx.page.locator(".recovery-detail");
      await staleDetail.locator(".recovery-facts").waitFor({ state: "visible" });
      const staleBeforeVer = initialRec.etagVersion ?? initialRec.body?.version ?? null;

      const { context: ctx2, page: page2 } = await ctx.openIsolatedPage("delivery-operator");
      try {
        if (!ctx.item.roles_used.includes("delivery-operator")) ctx.item.roles_used.push("delivery-operator");
        await ctx.visitOn(page2, "delivery-operator", "/operations/jobs");
        await waitNotLoading(page2);
        await page2.locator(".recovery-filters").getByLabel("原物件／Correlation ID／Provider").fill(staleId);
        await Promise.all([
          page2.waitForResponse(matchAuthPath("/api/v1/operations/recovery")),
          page2.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click(),
        ]);
        await page2.locator(`#recovery-delivery-${staleId}`).click();
        await page2.locator(".recovery-detail .recovery-facts").waitFor({ state: "visible" });
        const [advRes] = await Promise.all([
          page2.waitForResponse(r =>
            r.request().method() === "POST"
            && new URL(r.url()).pathname === `/api/v1/operations/recovery/${staleId}/actions`,
          ),
          page2.locator(".recovery-detail").getByRole("button", { name: "查詢原始結果" }).click(),
        ]);
        same(ctx, "POST stale handoff advance", advRes.status(), 200, "http");
      } finally {
        await ctx2.close().catch(() => {});
      }

      ctx.expectHttpStatus("POST", `/api/v1/operations/recovery/${staleId}/actions`, 412);
      await waitApiPostWithEtag(
        ctx,
        `/api/v1/operations/recovery/${staleId}/actions`,
        () => staleDetail.getByRole("button", { name: "查詢原始結果" }).click(),
        412,
      );
      ctx.interact("click", "過期版本操作觸發 412");
      const staleAlert = staleDetail
        .locator("[role='status'], [role='alert']")
        .filter({ hasText: "更新" })
        .first();
      await staleAlert.waitFor({ state: "visible" });
      await textIncludes(ctx, "handoff_stale_version_412_visible", staleAlert, "更新");

      // 4) Complaint handoff before/after roles & version
      const complaintData = await observeJson(
        ctx,
        `/api/v1/service-cases/${support.complaint}`,
        () => ctx.visit("service-supervisor", `/support/${support.complaint}`),
      );
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "handoff_complaint_section", "原案件交接");
      await waitTextInMain(ctx, "handoff_complaint_queue", "獨立法遵／申訴");
      await ctx.after();
      ctx.item.original_ids = {
        pending_refund_id: finance.pending,
        refund_version: impact?.refund?.version ?? null,
        stale_recovery_id: staleId,
        stale_before_version: staleBeforeVer,
        complaint_id: support.complaint,
        complaint_version: complaintData?.version ?? null,
      };
      break;
    }
    case "receipts": {
      const planId = resolveAuditPlanId(audit);
      const verData = await observeJson(
        ctx,
        `/api/v1/report-versions/${model.version}`,
        () => ctx.visit("analyst", `/report-versions/${model.version}/sign`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "receipts_model_version", ctx.page.locator("#main"), model.version);
      await textIncludes(ctx, "receipts_bundle_sha", ctx.page.locator("#main"), model.bundle);

      const pubData = await observeJson(
        ctx,
        `/api/v1/publications/${model.publication}`,
        () => ctx.visit("service-agent", `/publications/${model.publication}`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "receipts_publication_visible", ctx.page.locator("#main"), model.publication);
      await textIncludes(ctx, "receipts_pub_version_visible", ctx.page.locator("#main"), model.version);
      same(ctx, "receipts_pub_signature", pubData?.signature_id, model.signature, "data");
      same(ctx, "receipts_pub_audience", pubData?.audience_snapshot_id, model.audience, "data");
      same(ctx, "receipts_snapshot_sha", pubData?.audience?.snapshot_sha256, model.snapshot_sha256, "data");

      const delivData = await observeJson(
        ctx,
        "/api/v1/deliveries",
        () => ctx.visit("delivery-operator", `/deliveries?delivery=${model.delivery}`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "receipts_model_delivery", ctx.page.locator("#main"), model.delivery);
      const delivRow = (delivData?.items || []).find(r => r.id === model.delivery);
      same(ctx, "receipts_content_sha_matches", delivRow?.content_sha256, model.content, "data");

      await ctx.visit("internal-auditor", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await openAuditPlansTab(ctx);
      const planBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await planBtn.waitFor({ state: "visible" });
      const planData = await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => planBtn.click(),
      );
      ctx.interact("click", "選取已封存稽核計畫");
      await waitNotLoading(ctx.page);
      const auditPackSha = planData?.evidence_pack?.sha256 ?? null;
      if (!planData?.evidence_pack) {
        await ctx.after();
        ctx.setNotRun("稽核計畫尚未封存 evidence_pack，無法核對證據包 SHA-256", ["已封存之稽核 evidence_pack"]);
        break;
      }
      same(ctx, "receipts_audit_pack_sha_valid", HEX64.test(String(auditPackSha || "")), true, "data");
      await textIncludes(ctx, "receipts_audit_pack_sha", ctx.page.locator("#main"), auditPackSha);

      // Recompute evidence pack SHA-256 matching apps/api/src/modules/audit/service.py:digest
      const { sha256: _dropSha, ...packWithoutSha } = planData.evidence_pack;
      void _dropSha;
      const sampleShas = (planData.samples || []).map(s => s.source_sha256);
      const recomputedPackSha = canonicalJsonSha256({ pack: packWithoutSha, sources: sampleShas });
      same(ctx, "receipts_recomputed_pack_sha_match", recomputedPackSha, auditPackSha, "data");

      // Check raw audit events tab
      await observeJson(
        ctx,
        "/api/v1/audit/events",
        () => ctx.page.getByRole("button", { name: "原始稽核證據", exact: true }).click(),
      );
      ctx.interact("click", "切換原始稽核證據核對 audit events");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "receipts_audit_events_visible", ctx.page.locator("#main"), "稽核事件");
      await ctx.after();
      ctx.item.original_ids = {
        signature_id: model.signature,
        report_version_id: model.version,
        report_version_number: verData?.version_number ?? verData?.version ?? null,
        bundle_manifest_sha256: model.bundle,
        policy_sha256: model.policy_sha256,
        snapshot_sha256: model.snapshot_sha256,
        delivery_id: model.delivery,
        content_sha256: model.content,
        private_delivery_id: priv.delivery,
        audit_plan_id: planId,
        audit_pack_sha256: auditPackSha,
        recomputed_pack_sha256: recomputedPackSha,
        audit_plan_version: planData?.version ?? null,
      };
      // Admin UI at M=7253c900 has no outbox view (/internal/platform/outbox is not mounted in admin).
      ctx.setNotRun(
        "已完成研究、建議、通路文案、受眾摘要、發布與逐戶回執核對，並重算證據包 SHA-256 及核對原始稽核事件；惟管理端未掛載 outbox 檢視畫面，無法於瀏覽器完成 audit/outbox 對照（另驗 tests/e2e/ux4_uat/test_bound_receipts.py）",
        ["管理端 outbox 檢視畫面以完成瀏覽器端 audit/outbox 對照"],
      );
      break;
    }
    case "keyboard": {
      // F01 keyboard focus check as service-agent (matches coverage.json frames: ["F01", "F20"])
      await observeJson(ctx, "/api/v1/work-items", () => ctx.visit("service-agent", "/work"));
      await waitNotLoading(ctx.page);
      const workControl = ctx.page.locator("#main select, #main button, #main a").first();
      if ((await workControl.count()) > 0) {
        await workControl.focus();
        await ctx.page.keyboard.press("Tab");
        ctx.interact("keyboard", "F01 Tab 焦點檢查", "Tab");
      }

      const targetId = ctx.records.recovery.unknown[5];
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();

      // Record forward Tab & reverse Shift+Tab order with visible focus
      const filters = ctx.page.locator(".recovery-filters");
      const queryInput = filters.getByLabel("原物件／Correlation ID／Provider");
      await queryInput.focus();
      await queryInput.fill(targetId);
      const tabOrder = [];
      for (let i = 0; i < 4; i++) {
        await ctx.page.keyboard.press("Tab");
        const activeTag = await ctx.page.evaluate(() => ({
          tag: document.activeElement?.tagName,
          text: (document.activeElement?.textContent || "").trim().slice(0, 30),
          visible: document.activeElement?.matches(":focus-visible") ?? false,
        }));
        tabOrder.push(activeTag);
      }
      ctx.interact("keyboard", "Tab 順序記錄", tabOrder);
      await ctx.page.keyboard.press("Shift+Tab");
      ctx.interact("keyboard", "Shift+Tab 反向焦點", "Shift+Tab");
      same(ctx, "keyboard_tab_order_recorded", tabOrder.length === 4 && tabOrder.some(t => t.visible), true, "dom");

      // Pure keyboard search
      const searchBtn = filters.getByRole("button", { name: "搜尋" });
      await searchBtn.focus();
      await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.page.keyboard.press("Enter"));
      ctx.interact("keyboard", "Enter 搜尋目標異常", "Enter");

      const rowBtn = ctx.page.locator(`#recovery-delivery-${targetId}`);
      await rowBtn.waitFor({ state: "visible" });
      await rowBtn.scrollIntoViewIfNeeded();
      await rowBtn.focus();
      const savedScroll = await ctx.page.evaluate(() => ({
        y: Math.round(window.scrollY),
        top: Math.round(document.querySelector(".recovery-scroll")?.scrollTop ?? 0),
      }));

      // Cycle 1: Query original via keyboard and return
      const open1 = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${targetId}`, () => ctx.page.keyboard.press("Enter"));
      ctx.interact("keyboard", "Enter 展開原筆（查原）", "Enter");
      const beforeVer = open1.etagVersion ?? open1.body?.version ?? null;
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const queryBtn = detail.getByRole("button", { name: "查詢原始結果" });
      await queryBtn.focus();
      const queried = await waitApiPostWithEtag(ctx, `/api/v1/operations/recovery/${targetId}/actions`, () => ctx.page.keyboard.press("Enter"), 200);
      ctx.interact("keyboard", "Enter 查詢原始結果", "Enter");
      const afterQueryVer = queried.etagVersion ?? queried.body?.version ?? null;
      await waitTextInMain(ctx, "keyboard_query_receipt", "已查詢原筆");
      const backBtn1 = detail.getByRole("button", { name: "返回佇列" });
      await backBtn1.focus();
      await ctx.page.keyboard.press("Enter");
      ctx.interact("keyboard", "Enter 返回佇列（查原後）", "Enter");
      await detail.waitFor({ state: "detached" });
      const ret1 = await rowBtn.evaluate((el, saved) => ({
        sameRow: document.activeElement === el,
        focusVisible: el.matches(":focus-visible"),
        dy: Math.abs(window.scrollY - saved.y),
        dtop: Math.abs((document.querySelector(".recovery-scroll")?.scrollTop ?? 0) - saved.top),
      }), savedScroll);
      same(ctx, "keyboard_after_query_return_ok", ret1.sameRow && ret1.focusVisible && ret1.dy <= 2 && ret1.dtop <= 2, true, "dom");

      // Cycle 2: Handoff via keyboard and return
      await ctx.page.keyboard.press("Enter");
      ctx.interact("keyboard", "Enter 展開原筆（交接）", "Enter");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const handoffSelect = detail.locator("select").first();
      await handoffSelect.focus();
      await ctx.page.keyboard.press("ArrowDown");
      ctx.interact("keyboard", "ArrowDown 選擇交接原因", "ArrowDown");
      const handoffBtn = detail.getByRole("button", { name: "開啟人工核對" });
      await handoffBtn.focus();
      const handed = await waitApiPostWithEtag(ctx, `/api/v1/operations/recovery/${targetId}/actions`, () => ctx.page.keyboard.press("Enter"), 200);
      ctx.interact("keyboard", "Enter 開啟人工核對", "Enter");
      const afterHandoffVer = handed.etagVersion ?? handed.body?.version ?? null;
      await waitTextInMain(ctx, "keyboard_handoff_receipt", "已記錄交接");
      const backBtn2 = detail.getByRole("button", { name: "返回佇列" });
      await backBtn2.focus();
      await ctx.page.keyboard.press("Enter");
      ctx.interact("keyboard", "Enter 返回佇列（交接後）", "Enter");
      await detail.waitFor({ state: "detached" });
      const ret2 = await rowBtn.evaluate((el, saved) => ({
        sameRow: document.activeElement === el,
        focusVisible: el.matches(":focus-visible"),
        dy: Math.abs(window.scrollY - saved.y),
        dtop: Math.abs((document.querySelector(".recovery-scroll")?.scrollTop ?? 0) - saved.top),
      }), savedScroll);
      same(ctx, "keyboard_return_focus_visible", ret2.sameRow && ret2.focusVisible && ret2.dy <= 2 && ret2.dtop <= 2, true, "dom");
      await ctx.after();
      ctx.item.original_ids = {
        case_id: targetId,
        before_version: beforeVer,
        after_query_version: afterQueryVer,
        recovery_version: afterHandoffVer,
      };
      break;
    }
    default:
      throw new Error(`Unhandled interaction ID: ${ctx.item.id}`);
  }
}

// ---------------------------------------------------------------------------
// 7. UC-15..UC-21 (35 items)
// ---------------------------------------------------------------------------
async function runUc15(ctx) {
  const { standard, finance } = ctx.records;
  switch (ctx.item.id) {
    case "UC-15.entry": {
      await ctx.visit("finance-operator", "/finance/reconciliation");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.getByLabel("原付款 ID");
      await lookup.fill(standard.payment_id);
      ctx.interact("fill", "原付款 ID", standard.payment_id);
      await observeJson(ctx, `/api/v1/finance/payments/${standard.payment_id}/trace`, () =>
        lookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "查詢");
      await textIncludes(ctx, "uc15_contract_link_visible", ctx.page.locator("#main"), standard.contract_id);
      ctx.expectHttpStatus("GET", `/api/v1/contracts/${standard.contract_id}`, 403);
      await ctx.page.locator(`a[href="#/contracts/${standard.contract_id}"]`).first().click();
      ctx.interact("click", "點選原契約連結（驗證財務拒讀）");
      await waitNotLoading(ctx.page);
      await ctx.extra("finance-denied");
      const contractData = await observeJsonWithEtag(
        ctx,
        `/api/v1/contracts/${standard.contract_id}`,
        () => ctx.visit("contract-operator", `/contracts/${standard.contract_id}`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc15_contract_operator_reads_effective", ctx.page.locator("#main"), "effective");
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        contract_id: standard.contract_id,
        contract_version: contractData.etagVersion ?? contractData.body?.version ?? null,
      };
      break;
    }
    case "UC-15.normal": {
      await ctx.visit("finance-operator", "/finance/reconciliation");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.getByLabel("原付款 ID");
      await lookup.fill(standard.payment_id);
      const trace = await observeJson(ctx, `/api/v1/finance/payments/${standard.payment_id}/trace`, () =>
        lookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "查詢原付款清算");
      const settlement = ctx.page.locator("section[aria-label='原付款及履約'] details").filter({ hasText: "清算" }).first();
      if (await settlement.count() > 0) {
        await settlement.locator("summary").click();
        ctx.interact("click", "展開清算明細");
      }
      const amounts = settlement.locator("dt").filter({ hasText: /^清算總額／費用／淨額$/ })
        .locator("xpath=following-sibling::dd[1]");
      await ctx.ensureVisibleInViewport(amounts, "清算總額／費用／淨額");
      const fields = normalizeText(await amounts.innerText()).split(" ／ ");
      same(ctx, "uc15_gross_36000", fields.length === 3 ? fields[0] : fields.join(" ／ "), "36000 TWD");
      same(ctx, "uc15_fee_720", fields[1], "720 TWD");
      same(ctx, "uc15_net_35280", fields[2], "35280 TWD");
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        settlement_import_id: finance.settlement_import_id,
        invoice_version: trace?.invoice?.version ?? null,
      };
      break;
    }
    case "UC-15.exception": {
      const reconList = await observeJson(ctx, "/api/v1/finance/reconciliation-items", () => ctx.visit("finance-operator", "/finance/reconciliation"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      const row = ctx.page.locator("table.m14-table-scroll tbody tr").filter({ hasText: "1200" }).first();
      let reconVer = null;
      let reconId = null;
      if (await row.count() > 0) {
        const src = await observeJsonWithEtag(ctx, /\/api\/v1\/finance\/reconciliation-items\/[^/]+\/source$/, () => row.getByRole("button", { name: "查看來源" }).click());
        reconVer = src.etagVersion ?? src.body?.item?.version ?? null;
        reconId = src.body?.item?.id ?? null;
        ctx.interact("click", "查看來源");
        await waitNotLoading(ctx.page);
      } else {
        const src = await observeJsonWithEtag(ctx, /\/api\/v1\/finance\/reconciliation-items\/[^/]+\/source$/, () => ctx.page.locator("table.m14-table-scroll tbody tr button").first().click());
        reconVer = src.etagVersion ?? src.body?.item?.version ?? null;
        reconId = src.body?.item?.id ?? null;
        ctx.interact("click", "查看差異來源");
        await waitNotLoading(ctx.page);
      }
      await textIncludes(ctx, "uc15_unmatched_discrepancy", ctx.page.locator("#main"), "差異");
      await ctx.after();
      ctx.item.original_ids = {
        settlement_import_id: finance.settlement_import_id,
        reconciliation_id: reconId ?? reconList?.items?.[0]?.id ?? null,
        reconciliation_version: reconVer ?? reconList?.items?.[0]?.version ?? null,
      };
      break;
    }
    case "UC-15.return":
      await returnReconciliation(ctx);
      break;
    case "UC-15.recovered": {
      // 1) Check revenue run (認列)
      const runsList = await observeJson(ctx, "/api/v1/finance/revenue-runs", () => ctx.visit("finance-operator", "/finance/revenue"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      const postedRun = (runsList?.items || []).find(r => r.state === "posted") ?? (runsList?.items || [])[0] ?? null;
      assert.ok(postedRun?.id, "UC-15.recovered missing revenue run");
      const revSection = ctx.page.locator("section.panel").filter({ has: ctx.page.getByRole("heading", { name: "期間收入認列" }) });
      const runBtn = revSection.locator("ul button").filter({ hasText: `${postedRun.period_start} 至 ${postedRun.period_end}` }).first();
      await runBtn.waitFor({ state: "visible" });
      const runDetail = await observeJson(
        ctx,
        `/api/v1/finance/revenue-runs/${postedRun.id}`,
        () => runBtn.click(),
      );
      ctx.interact("click", "開啟已過帳認列批次");
      await waitTextInMain(ctx, "uc15_revenue_run_posted", `批次 ${postedRun.id}`);

      // 2) Check period close & accounting export (結帳)
      const [closes, exportsList] = await Promise.all([
        ctx.page.waitForResponse(matchAuth("/api/v1/finance/period-closes")).then(r => r.json()),
        ctx.page.waitForResponse(matchAuth("/api/v1/finance/accounting-exports")).then(r => r.json()),
        ctx.visit("finance-operator", "/finance/close"),
      ]);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc15_period_close_visible", ctx.page.locator("#main"), "月結就緒");
      const firstExport = (exportsList?.items || [])[0] ?? null;
      let exportDetail = null;
      if (firstExport?.id) {
        const expLookup = ctx.page.getByLabel("會計匯出 ID");
        await expLookup.fill(firstExport.id);
        exportDetail = await observeJson(
          ctx,
          `/api/v1/finance/accounting-exports/${firstExport.id}`,
          () => expLookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
        );
        ctx.interact("click", "查詢會計匯出回執");
        await textIncludes(ctx, "uc15_accounting_export_balanced", ctx.page.locator("#main"), firstExport.id);
      }

      // 3) Check F21 metric detail (明細)
      const initial = await visitF21(ctx, "finance-operator", "/crm/funnel");
      await waitNotLoading(ctx.page);
      const { data: metricsData } = await applyKpiPeriod(ctx, initial, { captureBefore: false });
      const recRow = ctx.page.locator(".analytics > .analytics-table tbody tr").filter({ has: ctx.page.getByText("對帳自動匹配率", { exact: true }) }).first();
      await recRow.waitFor({ state: "visible" });
      await observeJson(
        ctx,
        `${metricsPath}/automatic_reconciliation_rate/records`,
        () => recRow.getByRole("button", { name: /查看.*來源/ }).click(),
      );
      ctx.interact("click", "下鑽對帳自動匹配率明細");
      await textIncludes(ctx, "uc15_f21_reconciliation_detail_visible", ctx.page.locator(".analytics-drill"), "對帳自動匹配率來源紀錄");
      await ctx.after();
      ctx.item.original_ids = {
        recognition_id: finance.recognition,
        revenue_run_id: postedRun.id,
        revenue_run_version: runDetail?.version ?? postedRun.version ?? null,
        export_id: exportDetail?.id ?? firstExport?.id ?? null,
        period_close_count: Array.isArray(closes?.items) ? closes.items.length : 0,
        period: finance.period,
        metric_version: metricsData?.metric_version ?? null,
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-15 ID: ${ctx.item.id}`);
  }
}

export function unknownRefundEvidence(id, before, execution, impact) {
  const after = execution?.body;
  const checked = impact?.refund;
  assert.ok(id && [before, after, checked].every(row => row?.id === id), "UC-16.exception refund ID");
  assert.ok(before.state === "approved" && after.state === "reconciliation_required"
    && checked.state === after.state, "UC-16.exception refund states");
  assert.ok(Number.isSafeInteger(before.version) && before.version > 0
    && Number.isSafeInteger(after.version) && after.version === before.version + 2
    && execution.etagVersion === after.version && checked.version === after.version,
  "UC-16.exception refund versions");
  return { refund_id: id, before_version: before.version, refund_version: after.version };
}

async function runUc16(ctx) {
  const { standard, finance } = ctx.records;
  switch (ctx.item.id) {
    case "UC-16.entry": {
      await ctx.visit("finance-operator", "/finance/refunds");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.getByLabel("原付款 ID");
      await lookup.fill(standard.payment_id);
      const trace = await observeJson(ctx, `/api/v1/finance/payments/${standard.payment_id}/trace`, () =>
        lookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "查詢原付款");
      await textIncludes(ctx, "uc16_payment_visible", ctx.page.locator("#main"), standard.payment_id);
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        invoice_version: trace?.invoice?.version ?? null,
      };
      break;
    }
    case "UC-16.normal": {
      const beforeImpact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}/impact`,
        () => ctx.visit("finance-operator", `/finance/refunds/${finance.pending}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      same(ctx, "uc16_maker_cannot_self_approve", await ctx.page.getByRole("button", { name: "送出覆核決定" }).count(), 0);
      await ctx.visit("finance-checker", `/finance/refunds/${finance.pending}`);
      await waitNotLoading(ctx.page);
      await ctx.page.locator("select[name='decision']").selectOption("approve");
      await ctx.page.locator("input[name='reason']").fill("uc16_independent_approve");
      await ctx.page.locator("input[name='evidence']").fill(finance.review_evidence);
      const approved = await observeJsonWithEtag(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}/approval`,
        () => ctx.page.getByRole("button", { name: "送出覆核決定" }).click(),
        null,
        200,
        "POST",
      );
      ctx.interact("click", "送出覆核決定");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc16_approved_state", ctx.page.locator("#main"), "已核准，待送出");
      await ctx.after();
      ctx.item.original_ids = {
        refund_id: finance.pending,
        before_version: beforeImpact?.refund?.version ?? null,
        refund_version: approved.etagVersion ?? approved.body?.version ?? null,
      };
      break;
    }
    case "UC-16.exception": {
      const beforeRefund = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}`,
        () => ctx.visit("refund-service", `/finance/refunds/${finance.pending}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      const execBtn = ctx.page.getByRole("button", { name: "向 PSP 送出已核准退款" });
      await execBtn.waitFor({ state: "visible" });
      const execRes = await observeJsonWithEtag(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}/execution`,
        () => execBtn.click(),
        null,
        202,
        "POST",
      );
      ctx.interact("click", "向 PSP 送出已核准退款");
      await waitNotLoading(ctx.page);
      const afterImpact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}/impact`,
        () => ctx.visit("finance-operator", `/finance/refunds/${finance.pending}`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc16_timeout_unknown", ctx.page.locator("#main"), "外部結果未知，待查原單");
      same(ctx, "uc16_no_resubmit_button", await ctx.page.getByRole("button", { name: "向 PSP 送出已核准退款" }).count(), 0);
      await ctx.after();
      ctx.item.original_ids = unknownRefundEvidence(finance.pending, beforeRefund, execRes, afterImpact);
      break;
    }
    case "UC-16.return": {
      await ctx.visit("finance-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const row = ctx.page.locator(`#recovery-refund-${finance.pending}`);
      if (await row.count() === 0) {
        await ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click();
        await waitNotLoading(ctx.page);
      }
      const initialRec = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${finance.pending}`,
        () => row.click(),
      );
      ctx.interact("click", "開啟退款異常列");
      const beforeVer = initialRec.etagVersion ?? initialRec.body?.version ?? null;
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const keyFingerprint = await readDlValue(detail.locator(".recovery-facts"), "原查詢鍵指紋");
      const queryBtn = detail.getByRole("button", { name: "查詢原始結果" });
      const queried = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${finance.pending}/actions`,
        () => queryBtn.click(),
        null,
        200,
        "POST",
      );
      ctx.interact("click", "查詢原始結果");
      const afterQueryVer = queried.etagVersion ?? queried.body?.version ?? null;
      await waitNotLoading(ctx.page);
      const handoffSelect = detail.locator("select").first();
      const val = await handoffSelect.locator("option").nth(1).getAttribute("value");
      await handoffSelect.selectOption(val);
      ctx.interact("select", "交接原因", val);
      const handoffBtn = detail.getByRole("button", { name: "開啟人工核對" });
      await handoffBtn.waitFor({ state: "visible" });
      const handed = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${finance.pending}/actions`,
        () => handoffBtn.click(),
        null,
        200,
        "POST",
      );
      ctx.interact("click", "開啟人工核對");
      const afterHandoffVer = handed.etagVersion ?? handed.body?.version ?? null;
      await waitNotLoading(ctx.page);
      await ctx.visit("finance-checker", "/operations/jobs");
      await waitNotLoading(ctx.page);
      const checkerRec = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${finance.pending}`,
        () => row.click(),
      );
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const checkerKey = await readDlValue(detail.locator(".recovery-facts"), "原查詢鍵指紋");
      same(ctx, "uc16_same_lookup_key_after_handoff", checkerKey, keyFingerprint);
      await ctx.after();
      ctx.item.original_ids = {
        refund_id: finance.pending,
        lookup_key_sha256: keyFingerprint,
        before_version: beforeVer,
        after_query_version: afterQueryVer,
        recovery_version: checkerRec.etagVersion ?? checkerRec.body?.version ?? afterHandoffVer,
      };
      break;
    }
    case "UC-16.recovered": {
      const impact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.refund_id}/impact`,
        () => ctx.visit("finance-operator", `/finance/refunds/${finance.refund_id}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      const rechecked = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.refund_id}/impact`,
        () => ctx.page.getByRole("button", { name: "重查進度" }).click(),
      );
      ctx.interact("click", "重查原退款調帳分錄");
      await waitTextInMain(ctx, "uc16_journal_visible", finance.journal);
      await textIncludes(ctx, "uc16_receipt_visible", ctx.page.locator("#main"), finance.receipt);
      const journalHits = (await ctx.page.locator("#main").innerText()).split(finance.journal).length - 1;
      same(ctx, "uc16_single_journal_entry", journalHits, 1, "dom");
      await ctx.after();
      ctx.item.original_ids = {
        refund_id: finance.refund_id,
        receipt_id: finance.receipt,
        journal_id: finance.journal,
        refund_version: rechecked?.refund?.version ?? impact?.refund?.version ?? ctx.observedVersion("/refunds/"),
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-16 ID: ${ctx.item.id}`);
  }
}

async function runUc17(ctx) {
  const paymentId = ctx.records.aml.refer_last;
  switch (ctx.item.id) {
    case "UC-17.entry": {
      await ctx.visit("finance-operator", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("第三人付款的原付款 ID").fill(paymentId);
      ctx.interact("fill", "第三人付款的原付款 ID", paymentId);
      await waitApiPost(ctx, "/api/v1/aml/payment-referrals", () =>
        ctx.page.getByRole("button", { name: "轉介原付款" }).click(),
      );
      ctx.interact("click", "轉介原付款");
      await waitTextInMain(ctx, "uc17_referral_received", "已收件。");
      await ctx.visit("aml-officer", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
      await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      ctx.interact("click", "搜尋受限案件");
      const caseBtn = ctx.page.locator(".m04-case-row button").first();
      const caseId = normalizeText(await caseBtn.innerText());
      const amlDetail = await observeJsonWithEtag(
        ctx,
        `/api/v1/aml/cases/${caseId}`,
        () => caseBtn.click(),
      );
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc17_case_links_payment", paymentId);
      await ctx.after();
      ctx.item.original_ids = {
        aml_case_id: caseId,
        payment_id: paymentId,
        aml_version: amlDetail.etagVersion ?? amlDetail.body?.version ?? null,
      };
      break;
    }
    case "UC-17.normal": {
      await ctx.visit("aml-officer", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
      await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      await waitNotLoading(ctx.page);
      const caseBtn = ctx.page.locator(".m04-case-row button").first();
      const caseId = normalizeText(await caseBtn.innerText());
      const opened = await observeJsonWithEtag(ctx, `/api/v1/aml/cases/${caseId}`, () => caseBtn.click());
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("調查動作").selectOption("request_edd");
      await ctx.page.getByLabel("調查或處置理由").fill("uc17_edd_review");
      const acted = await waitApiPostWithEtag(ctx, `/api/v1/aml/cases/${caseId}/actions`, () =>
        ctx.page.getByRole("button", { name: "送出調查作業" }).click(),
        200,
      );
      ctx.interact("click", "送出調查作業");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc17_edd_recorded", "uc17_edd_review");
      await ctx.after();
      ctx.item.original_ids = {
        aml_case_id: caseId,
        payment_id: paymentId,
        before_version: opened.etagVersion ?? opened.body?.version ?? null,
        aml_version: acted.etagVersion ?? acted.body?.version ?? null,
      };
      break;
    }
    case "UC-17.exception": {
      const listed = await (async () => {
        await ctx.visit("aml-officer", "/aml/cases");
        await waitNotLoading(ctx.page);
        await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
        return observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      })();
      await waitNotLoading(ctx.page);
      const caseId = normalizeText(await ctx.page.locator(".m04-case-row button").first().innerText());
      const listedRow = (listed?.items || []).find(r => r.id === caseId);
      await ctx.visit("sales", `/aml/cases/${caseId}`);
      await ctx.before();
      ctx.expectHttpStatus("GET", `/api/v1/aml/cases/${caseId}`, 403);
      ctx.expectHttpStatus("GET", `/api/v1/aml/cases/${caseId}`, 404);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc17_sales_denied_case", ctx.page.locator("#main"), "無權限檢視此資料");
      await ctx.page.getByRole("link", { name: "返回工作佇列" }).click();
      ctx.interact("click", "返回中性狀態檢核佇列");
      await waitNotLoading(ctx.page);
      await ctx.after();
      ctx.item.original_ids = {
        aml_case_id: caseId,
        payment_id: paymentId,
        case_version: listedRow?.version ?? null,
      };
      break;
    }
    case "UC-17.return": {
      await ctx.visit("aml-officer", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
      await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      await waitNotLoading(ctx.page);
      const caseBtn = ctx.page.locator(".m04-case-row button").first();
      const caseId = normalizeText(await caseBtn.innerText());
      const opened = await observeJsonWithEtag(ctx, `/api/v1/aml/cases/${caseId}`, () => caseBtn.click());
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("調查動作").selectOption("escalate");
      await ctx.page.getByLabel("調查或處置理由").fill("uc17_escalate_for_return");
      const escalated = await waitApiPostWithEtag(ctx, `/api/v1/aml/cases/${caseId}/actions`, () =>
        ctx.page.getByRole("button", { name: "送出調查作業" }).click(),
        200,
      );
      ctx.interact("click", "移交主管");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc17_escalate_recorded", "uc17_escalate_for_return");
      await ctx.visit("aml-supervisor", `/aml/cases/${caseId}`);
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("核定或退回理由").fill("uc17_supervisor_return_info");
      const decided = await waitApiPostWithEtag(ctx, `/api/v1/aml/cases/${caseId}/decision`, () =>
        ctx.page.getByRole("button", { name: "退回補正" }).click(),
        200,
      );
      ctx.interact("click", "退回補正");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc17_return_reason_visible", "uc17_supervisor_return_info");
      await ctx.after();
      ctx.item.original_ids = {
        aml_case_id: caseId,
        payment_id: paymentId,
        before_version: opened.etagVersion ?? opened.body?.version ?? null,
        after_escalate_version: escalated.etagVersion ?? escalated.body?.version ?? null,
        case_version: decided.etagVersion ?? decided.body?.version ?? null,
      };
      break;
    }
    case "UC-17.recovered": {
      await ctx.visit("aml-officer", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
      await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      await waitNotLoading(ctx.page);
      const caseBtn = ctx.page.locator(".m04-case-row button").first();
      const caseId = normalizeText(await caseBtn.innerText());
      const opened = await observeJsonWithEtag(ctx, `/api/v1/aml/cases/${caseId}`, () => caseBtn.click());
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("調查動作").selectOption("escalate");
      await ctx.page.getByLabel("調查或處置理由").fill("uc17_re_escalate");
      const escalated = await waitApiPostWithEtag(ctx, `/api/v1/aml/cases/${caseId}/actions`, () =>
        ctx.page.getByRole("button", { name: "送出調查作業" }).click(),
        200,
      );
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc17_re_escalate_recorded", "uc17_re_escalate");
      await ctx.visit("aml-supervisor", `/aml/cases/${caseId}`);
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("核定或退回理由").fill("uc17_approve_clearance");
      const decided = await waitApiPostWithEtag(ctx, `/api/v1/aml/cases/${caseId}/decision`, () =>
        ctx.page.getByRole("button", { name: "核定解除" }).click(),
        200,
      );
      ctx.interact("click", "核定解除");
      await waitNotLoading(ctx.page);
      await ctx.visit("sales", "/aml/cases");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc17_neutral_status_only", ctx.page.locator("#main"), "申請檢核狀態");
      const text = normalizeText(await ctx.page.locator("#main").innerText());
      same(ctx, "uc17_no_restricted_note_leak", text.includes("uc17_supervisor_return_info"), false);
      await ctx.after();
      ctx.item.original_ids = {
        aml_case_id: caseId,
        payment_id: paymentId,
        before_version: opened.etagVersion ?? opened.body?.version ?? null,
        after_escalate_version: escalated.etagVersion ?? escalated.body?.version ?? null,
        case_version: decided.etagVersion ?? decided.body?.version ?? null,
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-17 ID: ${ctx.item.id}`);
  }
}

async function openMaterial(ctx, role, materialId) {
  await ctx.visit(role, "/compliance");
  await waitNotLoading(ctx.page);
  const btn = ctx.page.locator("#main button").filter({ hasText: materialId }).first();
  if (await btn.count() > 0) {
    await btn.click();
  } else {
    const first = ctx.page.locator("#main ul button").first();
    if (await first.count() > 0) await first.click();
  }
  await waitNotLoading(ctx.page);
}

async function runUc18(ctx) {
  const { material } = ctx.records;
  switch (ctx.item.id) {
    case "UC-18.entry": {
      const matList = await observeJson(
        ctx,
        "/api/v1/compliance/materials",
        () => ctx.visit("compliance-reviewer", "/compliance"),
      );
      await waitNotLoading(ctx.page);
      const mat = (matList?.items || []).find(m => m.id === material);
      const byTitle = mat?.title
        ? ctx.page.locator("#main ul button").filter({ hasText: mat.title }).first()
        : ctx.page.locator("#main ul button").filter({ hasText: material }).first();
      const btn = (await byTitle.count() > 0) ? byTitle : ctx.page.locator("#main ul button").first();
      await btn.waitFor({ state: "visible" });
      const matDetail = await observeJson(
        ctx,
        `/api/v1/compliance/materials/${material}`,
        () => btn.click(),
      );
      ctx.interact("click", "開啟送審素材");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "uc18_material_submitted", ctx.page.locator("#main"), "待法遵覆核");
      await textIncludes(ctx, "uc18_sha_visible", ctx.page.locator("#main"), "版次 SHA-256");
      await ctx.after();
      ctx.item.original_ids = { material_id: material, version: matDetail?.version ?? mat?.version ?? null };
      break;
    }
    case "UC-18.return": {
      const initDetail = await observeJsonWithEtag(
        ctx,
        `/api/v1/compliance/materials/${material}`,
        async () => { await openMaterial(ctx, "compliance-reviewer", material); },
      ).catch(async () => {
        await openMaterial(ctx, "compliance-reviewer", material);
        return { body: null, etagVersion: null };
      });
      await ctx.before();
      await ctx.page.locator("select[name='decision']").selectOption("return");
      await ctx.page.locator("textarea[name='reason']").fill("uc18_return_for_revision");
      await ctx.page.locator("textarea[name='evidence']").fill("合成退修證據");
      const returned = await waitApiPostWithEtag(ctx, `/api/v1/compliance/materials/${material}/decisions`, () =>
        ctx.page.getByRole("button", { name: "提交覆核決定" }).click(),
        200,
      );
      ctx.interact("click", "退回補正");
      await waitTextInMain(ctx, "uc18_returned_state", "退回補正");
      await openMaterial(ctx, "marketing", material);
      const revDetails = ctx.page.locator("details").filter({ hasText: "另立新版本" }).first();
      await revDetails.locator("summary").click();
      await revDetails.locator("textarea[name='content']").fill("合成補正後內容 v2");
      const revised = await waitApiPostWithEtag(ctx, `/api/v1/compliance/materials/${material}/versions`, () =>
        revDetails.getByRole("button", { name: "建立補正版" }).click(),
        201,
      );
      ctx.interact("click", "建立補正版");
      const submitBtn = ctx.page.getByRole("button", { name: "送審 v2" });
      await submitBtn.waitFor({ state: "visible" });
      const submitted = await waitApiPostWithEtag(ctx, `/api/v1/compliance/materials/${material}/submissions`, () =>
        submitBtn.click(),
        200,
      );
      ctx.interact("click", "送審 v2");
      await waitVersionTokenInMain(ctx, "uc18_v2_visible", "v2");
      await waitTextInMain(ctx, "uc18_v2_submitted", "待法遵覆核");
      await ctx.after();
      const v2Rev = submitted.body?.versions?.find(v => v.revision === 2) ?? revised.body?.versions?.find(v => v.revision === 2) ?? null;
      ctx.item.original_ids = {
        material_id: material,
        before_version: initDetail.etagVersion ?? initDetail.body?.version ?? (returned.etagVersion ? returned.etagVersion - 1 : null),
        after_return_version: returned.etagVersion ?? returned.body?.version ?? null,
        after_revise_version: revised.etagVersion ?? revised.body?.version ?? null,
        material_version: submitted.etagVersion ?? submitted.body?.version ?? null,
        revised_revision: v2Rev?.revision ?? 2,
        revised_revision_sha256: v2Rev?.revision_sha256 ?? null,
      };
      break;
    }
    case "UC-18.normal": {
      const initDetail = await observeJsonWithEtag(
        ctx,
        `/api/v1/compliance/materials/${material}`,
        async () => { await openMaterial(ctx, "compliance-reviewer", material); },
      ).catch(async () => {
        await openMaterial(ctx, "compliance-reviewer", material);
        return { body: null, etagVersion: null };
      });
      await ctx.before();
      const decisionSelect = ctx.page.locator("select[name='decision']");
      await decisionSelect.waitFor({ state: "visible" });
      await decisionSelect.selectOption("approve");
      await ctx.page.locator("textarea[name='reason']").fill("uc18_approve_v2");
      await ctx.page.locator("textarea[name='evidence']").fill("合成核准證據 v2");
      const approved = await waitApiPostWithEtag(ctx, `/api/v1/compliance/materials/${material}/decisions`, () =>
        ctx.page.getByRole("button", { name: "提交覆核決定" }).click(),
        200,
      );
      ctx.interact("click", "核准 v2");
      await waitTextInMain(ctx, "uc18_approved_saved", "已保存法遵決定。");
      const approvedVer = approved.body?.versions?.find(v => v.status === "approved" || v.revision === 2) ?? approved.body?.versions?.at(-1) ?? null;
      const approvedRev = approvedVer?.revision ?? null;
      const approvedRevSha = approvedVer?.revision_sha256 ?? null;
      await openMaterial(ctx, "marketing", material);
      const useBtn = ctx.page.getByRole("button", { name: /記錄 v\d+ 合成使用/ });
      let usedRes = { etagVersion: null, body: null };
      if (await useBtn.count() > 0) {
        await useBtn.waitFor({ state: "visible" });
        await ctx.page.locator("input[name='placement']").fill("uc18-placement-1");
        await ctx.page.locator("textarea[name='evidence']").fill("合成使用回執證據");
        await ctx.page.locator("input[name='cost']").fill("1000");
        await ctx.page.locator("input[name='opportunities']").fill("2");
        await ctx.page.locator("input[name='conversions']").fill("1");
        usedRes = await waitApiPostWithEtag(ctx, `/api/v1/compliance/materials/${material}/uses`, () =>
          useBtn.click(),
          201,
        );
        ctx.interact("click", "記錄合成使用");
        await waitTextInMain(ctx, "uc18_use_recorded", "uc18-placement-1");
      } else {
        await ctx.after();
        ctx.setNotRun("核准後畫面無可記錄合成使用之按鈕入口", ["核准素材使用回執操作入口"]);
        break;
      }
      await ctx.after();
      ctx.item.original_ids = {
        material_id: material,
        before_version: initDetail.etagVersion ?? initDetail.body?.version ?? (approved.etagVersion ? approved.etagVersion - 1 : null),
        after_approve_version: approved.etagVersion ?? approved.body?.version ?? null,
        material_version: usedRes.etagVersion ?? usedRes.body?.version ?? null,
        approved_revision: approvedRev,
        approved_revision_sha256: approvedRevSha,
      };
      break;
    }
    case "UC-18.exception": {
      await ctx.visit("marketing", "/compliance");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const polData = await observeJson(
        ctx,
        "/api/v1/compliance/policies",
        () => ctx.page.getByRole("button", { name: "制度版本", exact: true }).click(),
      );
      ctx.interact("click", "制度版本");
      await waitTextInMain(ctx, "uc18_policy_gate_closed", "TBD");
      same(ctx, "uc18_marketing_cannot_decide", await ctx.page.getByRole("button", { name: "提交覆核決定" }).count(), 0);
      await ctx.after();
      const polVer = polData?.items?.[0]?.revision ?? polData?.items?.[0]?.version ?? polData?.version ?? null;
      ctx.item.original_ids = { material_id: material, policy_version: polVer };
      break;
    }
    case "UC-18.recovered": {
      const matList = await observeJson(
        ctx,
        "/api/v1/compliance/materials",
        () => ctx.visit("compliance-reviewer", "/compliance"),
      );
      await waitNotLoading(ctx.page);
      const mat = (matList?.items || []).find(m => m.id === material);
      const byTitle = mat?.title
        ? ctx.page.locator("#main ul button").filter({ hasText: mat.title }).first()
        : ctx.page.locator("#main ul button").filter({ hasText: material }).first();
      const btn = (await byTitle.count() > 0) ? byTitle : ctx.page.locator("#main ul button").first();
      await btn.waitFor({ state: "visible" });
      const matDetail = await observeJson(
        ctx,
        `/api/v1/compliance/materials/${material}`,
        () => btn.click(),
      );
      ctx.interact("click", "開啟已核素材核對回執");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "uc18_recovered_history", ctx.page.locator("#main"), "來源與成本");
      await ctx.after();
      ctx.item.original_ids = { material_id: material, version: matDetail?.version ?? mat?.version ?? null };
      break;
    }
    default:
      throw new Error(`Unhandled UC-18 ID: ${ctx.item.id}`);
  }
}

async function runUc19(ctx) {
  switch (ctx.item.id) {
    case "UC-19.entry": {
      const staffList = await observeJson(ctx, "/api/v1/people/staff", () => ctx.visit("hr-operator", "/admin/access"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      await waitTextInMain(ctx, "uc19_people_visible", "人員資格與權限");
      await waitTextInMain(ctx, "uc19_review_due_visible", "複核期限");
      await ctx.page.locator("#main details summary").filter({ hasText: "待公司核定項目" }).first().click();
      ctx.interact("click", "展開待公司核定項目");
      const firstStaff = staffList?.items?.[0] ?? null;
      await ctx.after();
      ctx.item.original_ids = {
        staff_id: firstStaff?.staff_id ?? null,
        policy_version: staffList?.policy?.version ?? null,
        people_version: firstStaff?.revision ?? ctx.observedVersion("/people/staff/"),
      };
      break;
    }
    case "UC-19.normal": {
      await ctx.visit("analyst-signer", "/admin/access");
      await waitNotLoading(ctx.page);
      await ctx.page.locator("#main").getByText("沿革與證據", { exact: false }).first().waitFor({ state: "visible" });
      await ctx.before();
      const proposeDetails = ctx.page.locator("details").filter({ hasText: "提出人員異動或申報" }).first();
      if (await proposeDetails.count() === 0) {
        await ctx.after();
        ctx.setNotRun("analyst-signer 畫面無可提出交易申報表單", ["交易申報操作入口"]);
        break;
      }
      await proposeDetails.locator("summary").click();
      ctx.interact("click", "展開提出人員異動或申報");
      const kindSelect = proposeDetails.getByLabel("異動類型");
      const hasTrade = (await kindSelect.locator("option[value='trade_declaration']").count()) > 0;
      if (!hasTrade) {
        await ctx.after();
        ctx.setNotRun("目前人員選項不含 trade_declaration", ["可申報交易之人員記錄"]);
        break;
      }
      const taipeiPast = new Intl.DateTimeFormat("sv-SE", {
        timeZone: "Asia/Taipei",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(new Date(Date.now() - 120_000)).replace(" ", "T");
      const period = taipeiPast.slice(0, 7);
      await kindSelect.selectOption("trade_declaration");
      await proposeDetails.locator("input[name='effective_at']").fill(taipeiPast);
      await proposeDetails.locator("input[name='period']").fill(period);
      await proposeDetails.locator("input[name='instruments']").fill("TWSE:2330");
      await proposeDetails.locator("input[name='reason']").fill("uc19_trade_decl");
      await proposeDetails.getByRole("button", { name: "建立合成證據" }).click();
      await ctx.page.waitForFunction(() => {
        const el = document.querySelector("input[name='evidence_id']");
        return Boolean(el && el.value && el.value.trim().length > 0);
      }, null, { timeout: 15000 });
      const staffSelect = ctx.page.getByLabel("選擇人員");
      const selectedStaff = (await staffSelect.count()) > 0 ? await staffSelect.inputValue() : null;
      if (selectedStaff) ctx.runState.analystSignerStaffId = selectedStaff;
      const beforeStaffRev = ctx.observedVersion(selectedStaff ? `/people/staff/${selectedStaff}` : "/people/staff/");
      const staffRefreshed = ctx.page.waitForResponse(res =>
        res.request().method() === "GET"
        && /^\/api\/v1\/people\/staff\/[^/]+$/.test(new URL(res.url()).pathname)
        && res.status() === 200,
      );
      const [created] = await Promise.all([
        waitApiPostWithEtag(ctx, /\/api\/v1\/people\/staff\/[^/]+\/changes$/, () =>
          proposeDetails.getByRole("button", { name: "送出異動" }).click(),
          201,
        ),
        staffRefreshed,
      ]);
      const createdChange = created.body;
      if (createdChange?.staff_id) ctx.runState.analystSignerStaffId = createdChange.staff_id;
      if (createdChange?.id) ctx.runState.tradeChangeId = createdChange.id;
      ctx.interact("click", "送出個人交易申報");
      await waitTextInMain(ctx, "uc19_trade_submitted", "待覆核");
      await ctx.after();
      ctx.item.original_ids = {
        staff_id: ctx.runState.analystSignerStaffId ?? null,
        change_id: createdChange?.id ?? null,
        period,
        before_staff_revision: beforeStaffRev,
        change_version: created.etagVersion ?? createdChange?.revision ?? null,
      };
      break;
    }
    case "UC-19.exception": {
      const staffList = await observeJson(ctx, "/api/v1/people/staff", () => ctx.visit("hr-operator", "/admin/access"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      const hrSelect = ctx.page.getByLabel("選擇人員");
      let staffRev = null;
      if (await hrSelect.count() > 0) {
        const targetId = ctx.runState.analystSignerStaffId;
        const opt = targetId
          ? hrSelect.locator(`option[value="${targetId}"]`)
          : hrSelect.locator("option").filter({ hasText: /簽章分析師|分析師甲/ }).first();
        if (await opt.count() > 0) {
          const val = await opt.getAttribute("value");
          if (val && (await hrSelect.inputValue()) !== val) {
            const detail = await observeJsonWithEtag(ctx, `/api/v1/people/staff/${val}`, () => hrSelect.selectOption(val));
            staffRev = detail.etagVersion ?? detail.body?.revision ?? null;
            ctx.interact("select", "選擇人員", val);
            await waitNotLoading(ctx.page);
          }
        }
      }
      await waitTextInMain(ctx, "uc19_hr_people_visible", "人員資格與權限");
      const pendingPolicy = ctx.page.locator("#main details summary").filter({ hasText: "待公司核定項目" }).first();
      await pendingPolicy.waitFor({ state: "visible" });
      await pendingPolicy.click();
      ctx.interact("click", "展開待公司核定項目");
      await ctx.visit("analyst-signer", "/admin/access");
      await waitNotLoading(ctx.page);
      same(ctx, "uc19_self_cannot_approve_own_change", await ctx.page.getByRole("button", { name: "核准" }).count(), 0, "dom");
      await ctx.after();
      ctx.item.original_ids = {
        period: "2026-12",
        policy_version: staffList?.policy?.version ?? null,
        people_version: staffRev ?? ctx.observedVersion("/people/staff/"),
      };
      break;
    }
    case "UC-19.return": {
      const signerWork = await observeJson(
        ctx,
        "/api/v1/people/work-items",
        () => ctx.visit("analyst-signer", "/admin/access"),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      const recusable = (signerWork?.items || []).find(w =>
        w.state === "ready_to_sign"
        && Array.isArray(w.allowed_actions)
        && w.allowed_actions.includes("recuse"),
      ) ?? null;
      if (!recusable) {
        const supWork = await observeJson(
          ctx,
          "/api/v1/people/work-items",
          () => ctx.visit("research-supervisor", "/admin/access"),
        );
        void supWork;
        await ctx.after();
        ctx.item.original_ids = {
          policy_version: signerWork?.policy?.version ?? null,
        };
        ctx.setNotRun(
          "合成環境尚無 ready_to_sign 且具第二位合資格改派承辦人之待簽研究工作項，無法完成迴避後改派（另驗 qa/test_ux_v4_people.py）",
          ["ready_to_sign 狀態且具可改派合資格承辦人之待簽研究工作項"],
        );
        break;
      }
      const reportVerId = recusable.report_version_id;
      const beforeWorkVer = recusable.revision ?? null;
      const recuseSection = ctx.page.locator("section.people-work").filter({ hasText: recusable.title }).first();
      await recuseSection.locator("details summary").filter({ hasText: "記錄迴避或改派" }).click();
      await recuseSection.locator("input[name='reason']").fill("uc19_instrument_conflict_recuse");
      await recuseSection.getByRole("button", { name: "建立合成證據" }).click();
      await ctx.page.waitForFunction(() => {
        const el = document.querySelector("section.people-work input[name='evidence_id']");
        return Boolean(el && el.value && el.value.trim().length > 0);
      }, null, { timeout: 15000 });
      const recused = await waitApiPostWithEtag(
        ctx,
        `/api/v1/people/work-items/${reportVerId}/actions`,
        () => recuseSection.getByRole("button", { name: "迴避此件" }).click(),
        200,
      );
      ctx.interact("click", "迴避此件");
      await waitTextInMain(ctx, "uc19_recuse_recorded", "迴避已記錄。");

      const supWork = await observeJson(
        ctx,
        "/api/v1/people/work-items",
        () => ctx.visit("research-supervisor", "/admin/access"),
      );
      await waitNotLoading(ctx.page);
      const supItem = (supWork?.items || []).find(w => w.report_version_id === reportVerId) ?? null;
      const nextAssignee = supItem?.eligible_assignees?.[0]?.staff_id ?? null;
      if (!supItem || !nextAssignee || !supItem.allowed_actions?.includes("assign")) {
        await ctx.after();
        ctx.item.original_ids = {
          report_version_id: reportVerId,
          before_work_version: beforeWorkVer,
          work_version: recused.etagVersion ?? recused.body?.revision ?? null,
        };
        ctx.setNotRun(
          "已完成迴避；惟缺乏第二位合資格改派承辦人，無法完成轉派（另驗 qa/test_ux_v4_people.py）",
          ["具第二位合資格簽署承辦人之待簽研究工作項"],
        );
        break;
      }
      const assignSection = ctx.page.locator("section.people-work").filter({ hasText: supItem.title }).first();
      await assignSection.locator("details summary").filter({ hasText: "記錄迴避或改派" }).click();
      await assignSection.locator("select[name='assignee_id']").selectOption(nextAssignee);
      await assignSection.locator("input[name='reason']").fill("uc19_supervisor_reassign");
      await assignSection.getByRole("button", { name: "建立合成證據" }).click();
      await ctx.page.waitForFunction(() => {
        const el = document.querySelector("section.people-work input[name='evidence_id']");
        return Boolean(el && el.value && el.value.trim().length > 0);
      }, null, { timeout: 15000 });
      const assigned = await waitApiPostWithEtag(
        ctx,
        `/api/v1/people/work-items/${reportVerId}/actions`,
        () => assignSection.getByRole("button", { name: "改派" }).click(),
        200,
      );
      ctx.interact("click", "改派");
      await waitTextInMain(ctx, "uc19_reassign_recorded", "改派已記錄。");
      await textIncludes(ctx, "uc19_reassigned_assignee_visible", assignSection, nextAssignee);
      await ctx.after();
      ctx.item.original_ids = {
        report_version_id: reportVerId,
        reassigned_staff_id: nextAssignee,
        before_work_version: beforeWorkVer,
        recuse_revision: recused.etagVersion ?? recused.body?.revision ?? null,
        work_version: assigned.etagVersion ?? assigned.body?.revision ?? null,
      };
      break;
    }
    case "UC-19.recovered": {
      const { analystSignerStaffId: staffId, tradeChangeId: changeId } = ctx.runState;
      assert.ok(staffId && changeId, "UC-19 requires the original trade request");
      const path = `/api/v1/people/staff/${staffId}`;
      const readTrade = async (role, state) => {
        // StaffDetail refreshes the same URL after approval. A response from
        // that page can arrive during navigation and lose its body. Subscribe
        // once before visiting, including when the signer is already selected.
        const matches = matchAuthPath(path);
        const [response] = await Promise.all([
          ctx.page.waitForResponse(res => matches(res)
            && AUTH_SYNTHETIC_ROLE_RE.exec(res.request().headers().authorization)?.[1] === role),
          (async () => {
            await ctx.visit(role, "/admin/access");
            const select = ctx.page.getByLabel("選擇人員");
            await select.waitFor({ state: "visible" });
            if (await select.inputValue() !== staffId) {
              await select.selectOption(staffId);
              ctx.interact("select", "選擇人員", staffId);
            }
            assert.equal(await select.inputValue(), staffId, "UC-19 selected staff identity");
          })(),
        ]);
        same(ctx, `GET ${path}`, response.status(), 200, "http");
        const { staff, history } = await response.json();
        assert.equal(staff?.staff_id, staffId, "UC-19 staff identity");
        assert.ok(Number.isSafeInteger(staff.revision) && staff.revision > 0, "UC-19 staff revision");
        assert.equal(response.headers().etag, `"${staff.revision}"`, "UC-19 staff revision ETag");
        const changes = history.filter(row => row.id === changeId);
        assert.equal(changes.length, 1, "UC-19 trade history");
        const [change] = changes;
        assert.equal(change.staff_id, staffId, "UC-19 trade staff identity");
        assert.equal(change.kind, "trade_declaration", "UC-19 trade kind");
        assert.equal(change.state, state, "UC-19 trade state");
        assert.ok(Number.isSafeInteger(change.revision) && change.revision > 0, "UC-19 trade revision");
        return { staff, change };
      };
      const before = await readTrade("compliance-supervisor", "requested");
      const details = ctx.page.locator("#main details").filter({
        has: ctx.page.locator("p", { hasText: `異動編號 ${changeId}・` }),
      });
      const pendingDetails = details.filter({ has: ctx.page.locator("summary", { hasText: "待覆核" }) });
      await pendingDetails.waitFor({ state: "visible" });
      await ctx.before();
      await waitTextInMain(ctx, "uc19_compliance_supervisor_view", "人員資格與權限");
      await pendingDetails.locator("summary").click();
      ctx.interact("click", "展開待覆核異動");
      await pendingDetails.locator("input[name='reason']").fill("uc19_independent_approve");
      const approveBtn = pendingDetails.getByRole("button", { name: "核准", exact: true });
      await approveBtn.waitFor({ state: "visible" });
      const decided = await waitApiPostWithEtag(
        ctx,
        `/api/v1/people/changes/${changeId}/decision`,
        () => approveBtn.click(),
        200,
      );
      ctx.interact("click", "獨立核准異動");
      assert.equal(decided.body?.id, changeId, "UC-19 decision identity");
      assert.equal(decided.body.staff_id, staffId, "UC-19 decision staff identity");
      assert.equal(decided.body.state, "approved", "UC-19 decision state");
      assert.equal(decided.body.revision, before.change.revision + 1, "UC-19 decision revision");
      assert.equal(decided.etagVersion, decided.body.revision, "UC-19 decision ETag");
      const approved = details.locator("summary").filter({ hasText: "已核准" });
      await textIncludes(ctx, "uc19_independent_approved", approved, "已核准");

      const hr = await readTrade("hr-supervisor", "approved");
      assert.equal(hr.change.revision, decided.body.revision, "UC-19 trade revision");
      assert.equal(hr.staff.revision, before.staff.revision + 1, "UC-19 staff revision");
      await waitTextInMain(ctx, "uc19_hr_supervisor_view", "人員資格與權限");
      await textIncludes(ctx, "uc19_hr_sees_approved", approved, "已核准");
      await ctx.after();
      ctx.item.original_ids = {
        staff_id: hr.staff.staff_id,
        change_id: hr.change.id,
        before_staff_revision: before.staff.revision,
        before_change_revision: before.change.revision,
        change_version: hr.change.revision,
        people_version: hr.staff.revision,
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-19 ID: ${ctx.item.id}`);
  }
}

async function openAuditPlansTab(ctx) {
  const plansTab = ctx.page.getByRole("button", { name: "稽核計畫與改善", exact: true });
  await plansTab.waitFor({ state: "visible" });
  await plansTab.click();
  ctx.interact("click", "稽核計畫與改善");
  await waitTextInMain(ctx, "audit_plans_heading", "年度／專案稽核");
}

async function runUc20(ctx) {
  const { audit } = ctx.records;
  const planId = resolveAuditPlanId(audit);
  switch (ctx.item.id) {
    case "UC-20.entry": {
      await ctx.visit("internal-auditor", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await openAuditPlansTab(ctx);
      const btn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      const planData = await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => btn.click(),
      );
      ctx.interact("click", "選取稽核計畫");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc20_plan_selected", "證據包封存");
      ctx.check("uc20_has_samples", Array.isArray(planData?.samples) && planData.samples.length >= 1, ">= 1 sample", planData?.samples?.length ?? 0, "data");
      await ctx.after();
      ctx.item.original_ids = {
        audit_plan_id: planId,
        scope_sha256: planData?.scope_sha256 ?? null,
        version: planData?.version ?? ctx.observedVersion("/audit/plans/"),
      };
      break;
    }
    case "UC-20.normal": {
      await ctx.visit("internal-auditor", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await openAuditPlansTab(ctx);
      const planBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await planBtn.waitFor({ state: "visible" });
      const planData = await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => planBtn.click(),
      );
      ctx.interact("click", "選取稽核計畫");
      await waitNotLoading(ctx.page);
      const sampleSummary = ctx.page.locator("details[id^='audit-sample-'] summary").first();
      await sampleSummary.click();
      ctx.interact("click", "展開樣本");
      await ctx.page.getByRole("button", { name: "唯讀查看原始證據" }).first().click();
      ctx.interact("click", "唯讀查看原始證據");
      await waitNotLoading(ctx.page);
      const packSha = planData?.evidence_pack?.sha256 ?? null;
      assert.ok(HEX64.test(String(packSha || "")), `UC-20.normal missing 64-hex evidence_pack sha256: ${String(packSha)}`);
      await textIncludes(ctx, "uc20_evidence_pack_sha", ctx.page.locator("#main"), packSha);

      let latestVersion = planData?.version ?? null;
      let afterWorkpaperVersion = null;
      const wpForm = ctx.page.locator("form.audit-form").filter({ has: ctx.page.getByRole("button", { name: "新增底稿" }) }).first();
      if (await wpForm.count() > 0) {
        await wpForm.locator("input[name='title']").fill("UX4 合成查核底稿");
        await wpForm.locator("textarea[name='procedure']").fill("核對封存證據雜湊與原始事件");
        await wpForm.locator("textarea[name='conclusion']").fill("發現一項待改善之流程控管缺失");
        const sampleSelect = wpForm.locator("select[name='sample']");
        const sampleVals = await sampleSelect.locator("option").evaluateAll(opts => opts.map(o => o.value));
        await sampleSelect.selectOption(sampleVals);
        const savedWp = await waitApiPostWithEtag(ctx, `/api/v1/audit/plans/${planId}/workpapers`, () =>
          wpForm.getByRole("button", { name: "新增底稿" }).click(),
          201,
        );
        ctx.interact("click", "新增底稿");
        await waitNotLoading(ctx.page);
        afterWorkpaperVersion = savedWp.etagVersion ?? savedWp.body?.version ?? null;
        latestVersion = afterWorkpaperVersion ?? latestVersion;
      }

      const findForm = ctx.page.locator("form.audit-form").filter({ has: ctx.page.getByRole("button", { name: "指派分級缺失" }) }).first();
      let findingId = null;
      if (await findForm.count() > 0) {
        const dueUtc = new Date(Date.now() + 7 * 86400_000).toISOString().slice(0, 10);
        await findForm.locator("input[name='title']").fill("UX4 合成缺失項目");
        await findForm.locator("textarea[name='description']").fill("請補齊獨立核對憑證並回覆改善說明");
        await findForm.locator("select[name='severity']").selectOption("medium");
        await findForm.locator("input[name='due']").fill(dueUtc);
        const ownerSelect = findForm.locator("select[name='owner']");
        const finOwnerOpt = ownerSelect.locator("option").filter({ hasText: "財會" }).first();
        const ownerVal = (await finOwnerOpt.count()) > 0
          ? await finOwnerOpt.getAttribute("value")
          : await ownerSelect.locator("option").first().getAttribute("value");
        await ownerSelect.selectOption(ownerVal);
        const savedFinding = await waitApiPostWithEtag(ctx, `/api/v1/audit/plans/${planId}/findings`, () =>
          findForm.getByRole("button", { name: "指派分級缺失" }).click(),
          201,
        );
        ctx.interact("click", "指派分級缺失");
        await waitNotLoading(ctx.page);
        latestVersion = savedFinding.etagVersion ?? savedFinding.body?.version ?? latestVersion;
        findingId = savedFinding.body?.findings?.at(-1)?.id ?? null;
      }
      await ctx.after();
      ctx.runState.auditFindingId = findingId;
      ctx.item.original_ids = {
        audit_plan_id: planId,
        finding_id: findingId,
        evidence_pack_sha256: planData?.evidence_pack?.sha256 ?? null,
        before_version: planData?.version ?? null,
        after_workpaper_version: afterWorkpaperVersion,
        version: latestVersion,
      };
      break;
    }
    case "UC-20.exception": {
      const ws = await observeJson(ctx, "/api/v1/audit/workspace", () => ctx.visit("audit-finance-owner", "/audit/evidence"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      same(ctx, "uc20_owner_cannot_close_finding", await ctx.page.getByRole("button", { name: "提交獨立複查" }).count(), 0, "dom");
      const assignDetails = ctx.page.locator("section[aria-label='我的缺失改善'] details").first();
      if (await assignDetails.count() === 0) {
        await ctx.after();
        ctx.setNotRun("受查責任人尚無已指派缺失可供驗證提交改善（需先執行 UC-20.normal）", ["已指派給財會改善責任人之缺失"]);
        break;
      }
      const beforeVer = ws?.assignments?.[0]?.version ?? null;
      await assignDetails.locator("summary").click();
      ctx.interact("click", "展開我的缺失改善");
      await assignDetails.locator("textarea[name='summary']").fill("首次提交改善說明");
      await assignDetails.locator("textarea[name='evidence']").fill("合成首次改善證據 v1");
      const savedRem = await waitApiPostWithEtag(ctx, new RegExp(`/api/v1/audit/plans/${planId}/findings/[^/]+/remediation$`), () =>
        assignDetails.getByRole("button", { name: /提交改善證據|重新提送補正/ }).click(),
        200,
      );
      ctx.interact("click", "提交改善證據");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc20_remediation_submitted", "已提交改善證據");
      await ctx.after();
      const fid = savedRem.body?.finding?.id ?? ctx.runState.auditFindingId ?? ws?.assignments?.[0]?.id ?? null;
      ctx.runState.auditFindingId = fid;
      ctx.item.original_ids = {
        audit_plan_id: planId,
        finding_id: fid,
        before_version: beforeVer,
        version: savedRem.etagVersion ?? savedRem.body?.finding?.version ?? null,
      };
      break;
    }
    case "UC-20.return": {
      await ctx.visit("audit-reviewer", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await openAuditPlansTab(ctx);
      await waitTextInMain(ctx, "uc20_reviewer_workspace", "年度／專案稽核");
      const planBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await planBtn.waitFor({ state: "visible" });
      const planData = await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => planBtn.click(),
      );
      ctx.interact("click", "開啟稽核計畫進行獨立複查");
      await waitNotLoading(ctx.page);
      const submittedDetails = ctx.page.locator("details[id^='audit-finding-']").filter({
        has: ctx.page.locator("button", { hasText: "提交獨立複查" }),
      }).first();
      if (await submittedDetails.count() === 0) {
        await ctx.after();
        ctx.setNotRun(
          "本輪稽核計畫未有已提交待退回之缺失改善（需先執行 UC-20.normal 與 UC-20.exception）",
          ["已指派並提交改善證據之缺失"],
        );
        break;
      }
      await submittedDetails.locator("summary").click();
      ctx.interact("click", "展開待複查缺失");
      await submittedDetails.locator("select[name='decision']").selectOption("return");
      await submittedDetails.locator("textarea[name='note']").fill("uc20_independent_return");
      const returned = await waitApiPostWithEtag(ctx, new RegExp(`/api/v1/audit/plans/${planId}/findings/[^/]+/review$`), () =>
        submittedDetails.getByRole("button", { name: "提交獨立複查" }).click(),
        200,
      );
      ctx.interact("click", "退回缺失改善");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc20_finding_returned", "退回補正");
      await ctx.after();
      const fid = ctx.runState.auditFindingId ?? returned.body?.findings?.at(-1)?.id ?? planData?.findings?.at(-1)?.id ?? null;
      ctx.item.original_ids = {
        audit_plan_id: planId,
        finding_id: fid,
        before_version: planData?.version ?? null,
        version: returned.etagVersion ?? returned.body?.version ?? null,
      };
      break;
    }
    case "UC-20.recovered": {
      const ws = await observeJson(ctx, "/api/v1/audit/workspace", () => ctx.visit("audit-finance-owner", "/audit/evidence"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      const returnedAssign = ctx.page.locator("section[aria-label='我的缺失改善'] details").filter({
        has: ctx.page.locator("button", { hasText: /重新提送補正|提交改善證據/ }),
      }).first();
      if (await returnedAssign.count() === 0) {
        await ctx.after();
        ctx.setNotRun(
          "本輪稽核計畫未有退回待重送之缺失改善（需先執行 UC-20.return）",
          ["退回補正待重新提送之缺失"],
        );
        break;
      }
      const beforeVer = ws?.assignments?.[0]?.version ?? null;
      await returnedAssign.locator("summary").click();
      ctx.interact("click", "展開退回缺失補正");
      await returnedAssign.locator("textarea[name='summary']").fill("依複查意見完成補正說明");
      await returnedAssign.locator("textarea[name='evidence']").fill("合成補正後改善證據 v2");
      const remRes = await waitApiPostWithEtag(ctx, new RegExp(`/api/v1/audit/plans/${planId}/findings/[^/]+/remediation$`), () =>
        returnedAssign.getByRole("button", { name: /重新提送補正|提交改善證據/ }).click(),
        200,
      );
      ctx.interact("click", "重新提送補正");
      await waitNotLoading(ctx.page);

      await ctx.visit("audit-reviewer", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await openAuditPlansTab(ctx);
      const revPlanBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await revPlanBtn.waitFor({ state: "visible" });
      await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => revPlanBtn.click(),
      );
      await waitNotLoading(ctx.page);
      const reviewDetails = ctx.page.locator("details[id^='audit-finding-']").filter({
        has: ctx.page.locator("button", { hasText: "提交獨立複查" }),
      }).first();
      await reviewDetails.locator("summary").click();
      ctx.interact("click", "展開複查補正後缺失");
      await reviewDetails.locator("select[name='decision']").selectOption("close");
      await reviewDetails.locator("textarea[name='note']").fill("uc20_independent_close");
      const revRes = await waitApiPostWithEtag(ctx, new RegExp(`/api/v1/audit/plans/${planId}/findings/[^/]+/review$`), () =>
        reviewDetails.getByRole("button", { name: "提交獨立複查" }).click(),
        200,
      );
      ctx.interact("click", "確認獨立結案");
      await waitNotLoading(ctx.page);

      await ctx.visit("internal-auditor", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await openAuditPlansTab(ctx);
      const leadPlanBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await leadPlanBtn.waitFor({ state: "visible" });
      await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => leadPlanBtn.click(),
      );
      await waitNotLoading(ctx.page);
      const reportForm = ctx.page.locator("form.audit-form").filter({ has: ctx.page.getByRole("button", { name: "留存董事會報告" }) }).first();
      await reportForm.locator("textarea[name='note']").fill("UX4 合成獨立複查結案後董事會查核報告");
      const finalRes = await waitApiPostWithEtag(ctx, `/api/v1/audit/plans/${planId}/reports`, () =>
        reportForm.getByRole("button", { name: "留存董事會報告" }).click(),
        201,
      );
      ctx.interact("click", "留存董事會報告");
      await waitNotLoading(ctx.page);
      const finalPlan = finalRes.body;
      const reportSha = finalPlan?.report?.report_sha256 ?? null;
      assert.ok(HEX64.test(String(reportSha || "")), `UC-20.recovered missing 64-hex report_sha256: ${String(reportSha)}`);
      await textIncludes(ctx, "uc20_board_report_sha", ctx.page.locator("#main"), reportSha);
      await ctx.after();
      ctx.item.original_ids = {
        audit_plan_id: planId,
        finding_id: remRes.body?.finding?.id ?? ctx.runState.auditFindingId ?? ws?.assignments?.[0]?.id ?? null,
        before_version: beforeVer,
        after_remediation_version: remRes.etagVersion ?? remRes.body?.finding?.version ?? null,
        after_review_version: revRes.etagVersion ?? revRes.body?.version ?? null,
        report_sha256: reportSha,
        evidence_pack_sha256: finalPlan?.evidence_pack?.sha256 ?? null,
        version: finalRes.etagVersion ?? finalPlan?.version ?? null,
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-20 ID: ${ctx.item.id}`);
  }
}

async function runUc21(ctx) {
  const { recovery, finance } = ctx.records;
  switch (ctx.item.id) {
    case "UC-21.entry": {
      await ctx.visit("delivery-operator", "/work");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const filter = ctx.page.getByRole("combobox", { name: "顯示狀態" });
      await filter.selectOption("unknown_external_result");
      ctx.interact("select", "顯示狀態", "unknown_external_result");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc21_unknown_todo_visible", ctx.page.locator("#main"), "確認訊號交付結果");
      const unknownCard = ctx.page.locator(`[id="delivery:${recovery.unknown[0]}"]`);
      let recVer = null;
      if (await unknownCard.count() > 0) {
        await unknownCard.getByRole("button", { name: "開啟工作" }).click();
        ctx.interact("click", "開啟未知交付工作");
        await waitNotLoading(ctx.page);
        const delivList = await observeJson(ctx, "/api/v1/deliveries", () => ctx.page.reload()).catch(() => null);
        recVer = (delivList?.items || []).find(r => r.id === recovery.unknown[0])?.version ?? null;
      }
      await ctx.after();
      ctx.item.original_ids = {
        unknown_delivery: recovery.unknown[0],
        recovery_version: recVer,
      };
      break;
    }
    case "UC-21.normal": {
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const stateSelect = ctx.page.locator(".recovery-filters").getByLabel("結果");
      await stateSelect.selectOption("unknown");
      await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click());
      ctx.interact("click", "搜尋未知項目");
      const btn = ctx.page.locator(`#recovery-delivery-${recovery.unknown[0]}`);
      const detailRes = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${recovery.unknown[0]}`, () => btn.click());
      ctx.interact("click", "開啟未知交付原件");
      await ctx.page.locator(".recovery-detail .recovery-facts").waitFor({ state: "visible" });
      same(ctx, "uc21_original_delivery_matches", await readDlValue(ctx.page.locator(".recovery-detail .recovery-facts"), "原物件 ID"), recovery.unknown[0]);
      await ctx.after();
      ctx.item.original_ids = {
        unknown_delivery: recovery.unknown[0],
        recovery_version: detailRes.etagVersion ?? detailRes.body?.version ?? null,
      };
      break;
    }
    case "UC-21.exception": {
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const stateSelect = ctx.page.locator(".recovery-filters").getByLabel("結果");
      await stateSelect.selectOption("unknown");
      await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click());
      const opened = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${recovery.unknown[0]}`, () =>
        ctx.page.locator(`#recovery-delivery-${recovery.unknown[0]}`).click(),
      );
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const acted = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${recovery.unknown[0]}/actions`, () =>
        detail.getByRole("button", { name: "查詢原始結果" }).click(),
        null,
        200,
        "POST",
      );
      ctx.interact("click", "查詢原始結果");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc21_still_unknown_not_failed", detail, "結果未知");
      await ctx.after();
      ctx.item.original_ids = {
        unknown_delivery: recovery.unknown[0],
        before_version: opened.etagVersion ?? opened.body?.version ?? null,
        recovery_version: acted.etagVersion ?? acted.body?.version ?? null,
      };
      break;
    }
    case "UC-21.return": {
      await ctx.visit("finance-checker", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const btn = ctx.page.locator(`#recovery-refund-${finance.pending}`);
      if (await btn.count() === 0) {
        await ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click();
        await waitNotLoading(ctx.page);
      }
      const opened = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${finance.pending}`, () => btn.click());
      ctx.interact("click", "檢視交接後之退款原件");
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      same(ctx, "uc21_refund_id_preserved", await readDlValue(detail.locator(".recovery-facts"), "原物件 ID"), finance.pending);
      await ctx.after();
      ctx.item.original_ids = {
        refund_id: finance.pending,
        recovery_version: opened.etagVersion ?? opened.body?.version ?? null,
      };
      break;
    }
    case "UC-21.recovered": {
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const filters = ctx.page.locator(".recovery-filters");

      // 1) Measure focus & dual-container scroll return on unknown queue
      await filters.getByLabel("結果").selectOption("unknown");
      await observeJson(ctx, "/api/v1/operations/recovery", () => filters.getByRole("button", { name: "搜尋" }).click());
      const scrollBtn = ctx.page.locator(".recovery-scroll tbody button.recovery-link").last();
      await scrollBtn.waitFor({ state: "visible" });
      await scrollBtn.scrollIntoViewIfNeeded();
      await scrollBtn.focus();
      const savedScroll = await ctx.page.evaluate(() => ({
        y: Math.round(window.scrollY),
        top: Math.round(document.querySelector(".recovery-scroll")?.scrollTop ?? 0),
      }));
      await scrollBtn.press("Enter");
      await ctx.page.locator(".recovery-detail").waitFor({ state: "visible" });
      await ctx.page.locator(".recovery-detail").getByRole("button", { name: "返回佇列" }).press("Enter");
      await ctx.page.locator(".recovery-detail").waitFor({ state: "detached" });
      const returnCheck = await scrollBtn.evaluate((el, saved) => ({
        sameRow: document.activeElement === el,
        focusVisible: el.matches(":focus-visible"),
        scrollOk: Math.abs(window.scrollY - saved.y) <= 2 && Math.abs((document.querySelector(".recovery-scroll")?.scrollTop ?? 0) - saved.top) <= 2,
      }), savedScroll);
      same(ctx, "uc21_return_same_row", returnCheck.sameRow, true, "dom");
      same(ctx, "uc21_return_focus_visible", returnCheck.focusVisible, true, "dom");
      same(ctx, "uc21_return_scroll_restored", returnCheck.scrollOk, true, "dom");

      // 2) Recover the recoverable delivery with exact If-Match
      await filters.getByLabel("結果").selectOption("");
      await filters.getByLabel("原物件／Correlation ID／Provider").fill(recovery.recoverable);
      ctx.interact("fill", "原物件查詢", recovery.recoverable);
      await Promise.all([
        ctx.page.waitForResponse(res =>
          res.request().method() === "GET"
          && new URL(res.url()).pathname === "/api/v1/operations/recovery"
          && new URL(res.url()).searchParams.get("q") === recovery.recoverable
          && res.status() === 200,
        ),
        filters.getByRole("button", { name: "搜尋" }).click(),
      ]);
      ctx.interact("click", "搜尋可恢復交付");
      const btn = ctx.page.locator(`#recovery-delivery-${recovery.recoverable}`);
      const opened = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${recovery.recoverable}`, () => btn.click());
      const beforeVer = opened.etagVersion ?? opened.body?.version ?? null;
      ctx.interact("click", "開啟可恢復原交付");
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      same(ctx, "uc21_recoverable_original_id", await readDlValue(detail.locator(".recovery-facts"), "原物件 ID"), recovery.recoverable);
      const queryBtn = detail.getByRole("button", { name: "查詢原始結果" }).first();
      await queryBtn.waitFor({ state: "visible" });
      const acted = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${recovery.recoverable}/actions`,
        () => queryBtn.click(),
        null,
        200,
        "POST",
      );
      ctx.interact("click", "查詢原始結果（恢復）");
      await waitNotLoading(ctx.page);
      const detailText = normalizeText(await detail.innerText());
      ctx.check(
        "uc21_recoverable_succeeded_state",
        detailText.includes("已成功") || detailText.includes("供應商已回報成功"),
        "已成功 or 供應商已回報成功",
        detailText,
      );
      same(ctx, "uc21_recoverable_original_id_after", await readDlValue(detail.locator(".recovery-facts"), "原物件 ID"), recovery.recoverable);
      await Promise.all([
        ctx.page.waitForResponse(res => {
          const url = new URL(res.url());
          return res.request().method() === "GET"
            && url.pathname === "/api/v1/operations/recovery"
            && url.searchParams.get("q") === recovery.recoverable
            && url.searchParams.get("state") === "unknown"
            && res.status() === 200;
        }),
        filters.getByLabel("結果").selectOption("unknown"),
      ]);
      ctx.interact("select", "結果", "unknown");
      same(ctx, "uc21_absent_from_unknown_queue", await ctx.page.locator(`#recovery-delivery-${recovery.recoverable}`).count(), 0);

      // 3) Live permission check (current role denied)
      ctx.expectHttpStatus("GET", "/api/v1/operations/recovery", 403);
      await ctx.visit("member-a", "/operations/jobs");
      await waitNotLoading(ctx.page);
      same(ctx, "uc21_live_access_denied_zero_rows", await ctx.page.locator(".recovery-scroll tbody tr").count(), 0, "dom");

      // 4) KPI receipt drill on F21
      const initial = await visitF21(ctx, "finance-operator", "/crm/funnel");
      await waitNotLoading(ctx.page);
      const { data: metricsData } = await applyKpiPeriod(ctx, initial, { captureBefore: false });
      const kpiRow = ctx.page.locator(".analytics > .analytics-table tbody tr").filter({ has: ctx.page.getByText("Unknown 未解時間", { exact: true }) }).first();
      await kpiRow.waitFor({ state: "visible" });
      await observeJson(
        ctx,
        `${metricsPath}/unknown_resolution_time/records`,
        () => kpiRow.getByRole("button", { name: /查看.*來源/ }).click(),
      );
      ctx.interact("click", "下鑽 Unknown 未解時間 KPI 回執");
      await textIncludes(ctx, "uc21_kpi_unknown_resolution_receipt", ctx.page.locator(".analytics-drill"), "Unknown 未解時間來源紀錄");
      await ctx.after();
      ctx.item.original_ids = {
        recoverable_delivery: recovery.recoverable,
        before_version: beforeVer,
        recovery_version: acted.etagVersion ?? acted.body?.version ?? null,
        metric_version: metricsData?.metric_version ?? null,
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-21 ID: ${ctx.item.id}`);
  }
}

async function runFlowControl(ctx) {
  const { standard, finance, material, audit } = ctx.records;
  const planId = resolveAuditPlanId(audit);
  await ctx.visit("finance-operator", "/finance/reconciliation");
  await waitNotLoading(ctx.page);
  await ctx.before();
  await ctx.page.getByLabel("原付款 ID").fill(standard.payment_id);
  await observeJson(
    ctx,
    `/api/v1/finance/payments/${standard.payment_id}/trace`,
    () => ctx.page.getByLabel("原付款 ID").locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
  );
  ctx.interact("click", "查詢原付款鏈");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_payment", ctx.page.locator("#main"), standard.payment_id);

  await visitF21(ctx, "finance-operator", "/crm/funnel");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_economics", ctx.page.locator("#main"), "三條服務鏈的收入與成本");

  const impact = await observeJson(
    ctx,
    `/api/v1/finance/refunds/${finance.refund_id}/impact`,
    () => ctx.visit("finance-operator", `/finance/refunds/${finance.refund_id}`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_refund", ctx.page.locator("#main"), finance.journal);

  await ctx.visit("finance-operator", "/commissions");
  await waitNotLoading(ctx.page);
  const refundLookup = ctx.page.getByLabel("已確認退款 ID");
  await refundLookup.fill(finance.refund_id);
  const commTrace = await observeJson(
    ctx,
    `/api/v1/commissions/refunds/${finance.refund_id}/trace`,
    () => refundLookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
  );
  ctx.interact("click", "查詢退款與原獎金批次");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_commission_trace", ctx.page.locator("#main"), "原獎金批次與退款調整");
  const ledger = ctx.page.locator("section[aria-label='退款與原獎金明細'] tbody tr");
  let assigned = 0;
  for (const row of commTrace.items) {
    if (!row.adjustment) continue;
    // The API proof stores the first assigned row. Still verify every other
    // displayed adjustment, without mixing observations across rows.
    const suffix = row.original_recipient_id == null ? "_unassigned" : (++assigned === 1 ? "" : "_" + assigned);
    const line = ledger.filter({ has: ctx.page.getByRole("link", { name: row.original_entry_id, exact: true }) });
    const cell = line.locator("td").first();
    await ctx.ensureVisibleInViewport(cell, "原獎金批次／明細");
    const actual = normalizeText(await cell.innerText());
    const matches = actual === row.original_run_id + " " + row.original_entry_id;
    ctx.check("flow_control_commission_reversal_visible" + suffix, matches, "includes " + row.original_entry_id, actual);
    ctx.check("flow_control_commission_run_visible" + suffix, matches, "includes " + row.original_run_id, actual);
    await textEq(ctx, "flow_control_commission_recipient_visible" + suffix, line.locator("td").nth(1), row.original_recipient_id ?? "—");
    await textEq(ctx, "flow_control_commission_reversal_amount_visible" + suffix, line.locator("td").nth(3),
      [row.adjustment.id, row.adjustment.state, row.adjustment.amount.amount + " " + row.adjustment.amount.currency].join(" · "));
  }

  await ctx.visit("aml-officer", "/aml/cases");
  await waitNotLoading(ctx.page);
  await ctx.page.getByLabel("案件、申請或原付款 ID").fill(ctx.records.aml.refer_last);
  await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
  ctx.interact("click", "搜尋受限 AML 案件");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_aml_case", ctx.page.locator("#main"), "案件");

  await ctx.visit("sales", "/aml/cases");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_sales_neutral_aml", ctx.page.locator("#main"), "申請檢核狀態");

  const matList = await observeJson(ctx, "/api/v1/compliance/materials", () => ctx.visit("compliance-reviewer", "/compliance"));
  await waitNotLoading(ctx.page);
  const matBtn = ctx.page.locator("#main button").filter({ hasText: material }).first();
  if (await matBtn.count() > 0) {
    await matBtn.click();
    ctx.interact("click", "開啟法遵素材紀錄");
    await waitNotLoading(ctx.page);
  }
  await textIncludes(ctx, "flow_control_material_visible", ctx.page.locator("#main"), "v2");

  await ctx.visit("internal-auditor", "/audit/evidence");
  await waitNotLoading(ctx.page);
  await openAuditPlansTab(ctx);
  const planData = await observeJson(
    ctx,
    `/api/v1/audit/plans/${planId}`,
    () => ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first().click(),
  );
  ctx.interact("click", "選取稽核計畫與封包");
  await waitNotLoading(ctx.page);
  const packSha = planData?.evidence_pack?.sha256 ?? null;
  if (HEX64.test(String(packSha || ""))) {
    await textIncludes(ctx, "flow_control_audit_pack_sha", ctx.page.locator("#main"), packSha);
  }

  await ctx.visit("compliance-supervisor", "/admin/access");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_people_visible", ctx.page.locator("#main"), "人員資格與權限");

  await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.visit("finance-checker", "/operations/jobs"));
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_recovery_visible", ctx.page.locator("#main"), "結果");

  const mat = (matList?.items || []).find(m => m.id === material);
  const fcCheck = verifyFlowControlCommissionAndAudit({
    commTrace, refundId: finance.refund_id, planData, planId, impact, paymentId: standard.payment_id,
  });
  ctx.item.original_ids = {
    payment_id: standard.payment_id,
    refund_id: finance.refund_id,
    refund_version: impact?.refund?.version ?? ctx.observedVersion("/refunds/"),
    journal_id: finance.journal,
    commission_entry_id: fcCheck.commissionEntryId ?? null,
    commission_run_id: fcCheck.commissionRunId ?? null,
    commission_recipient_id: fcCheck.commissionRecipientId ?? null,
    reversal_currency: fcCheck.reversalCurrency ?? null,
    recognition_id: fcCheck.recognitionId ?? null,
    adjustment_id: fcCheck.adjustmentId ?? null,
    reversal_amount: fcCheck.reversalAmount ?? null,
    referred_payment_id: ctx.records.aml.refer_last,
    material_id: material,
    material_version: mat?.version ?? mat?.current_version ?? (Array.isArray(mat?.versions) && mat.versions.length ? mat.versions.length : ctx.observedVersion("/compliance/")),
    audit_plan_id: planId,
    audit_plan_version: planData?.version ?? ctx.observedVersion("/audit/plans/"),
    evidence_pack_sha256: fcCheck.evidencePackSha256 ?? packSha,
  };
  if (fcCheck.outcome === "failed") {
    throw new Error(`flow-control business check failed: ${fcCheck.reason}`);
  }
  if (fcCheck.outcome === "not_run") {
    await ctx.after();
    ctx.setNotRun(fcCheck.reason, fcCheck.prerequisites);
    return;
  }
  ctx.check("flow_control_data_commission_reversal", Number(fcCheck.reversalAmount) < 0, "< 0", Number(fcCheck.reversalAmount), "data");
  await ctx.after();
}

// ---------------------------------------------------------------------------
// Dispatch + session runner
// ---------------------------------------------------------------------------
export async function dispatchItem(ctx) {
  const id = ctx.item.id;
  if (id.startsWith("KPI-")) return runKpiMetric(ctx);
  if (id === "midnight") return runMidnight(ctx);
  if (id === "flow-model") return runFlowModel(ctx);
  if (id === "flow-standard") return runFlowStandard(ctx);
  if (id === "flow-private") return runFlowPrivate(ctx);
  if (id === "flow-sales") return runFlowSales(ctx);
  if (id === "flow-control") return runFlowControl(ctx);
  if (/^F\d\d$/.test(id)) return runScreen(ctx);
  if (/^X\d+$/.test(id)) return runCross(ctx);
  if (["forms", "handoff", "receipts", "keyboard"].includes(id)) return runInteraction(ctx);
  if (id.startsWith("UC-15.")) return runUc15(ctx);
  if (id.startsWith("UC-16.")) return runUc16(ctx);
  if (id.startsWith("UC-17.")) return runUc17(ctx);
  if (id.startsWith("UC-18.")) return runUc18(ctx);
  if (id.startsWith("UC-19.")) return runUc19(ctx);
  if (id.startsWith("UC-20.")) return runUc20(ctx);
  if (id.startsWith("UC-21.")) return runUc21(ctx);
  throw new Error(`No handler for item ID: ${id}`);
}

export async function runRemainingItems(session) {
  for (const id of session.selectedIds) {
    await session.runItem(id, dispatchItem);
  }
}

export async function runRemainingSession(args) {
  const origin = args.origin;
  const output = resolve(args.output);
  const toolDir = resolve(args["tool-dir"]);
  const repoDir = resolve(args["repo-dir"]);
  const scope = args.scope;
  const candidateSha = args["candidate-sha"];
  const productSha = args["product-sha"];
  const runnerSha = args["runner-sha"];
  const runId = args["run-id"] || randomUUID();
  const uatPr = Number(args["uat-pr"]);
  const recordsSha256 = args["records-sha256"];

  assert.equal(process.platform, "win32", "Windows runner required");
  assert.equal(candidateSha, EXPECTED_TOOL_SHA, "tool SHA mismatch");
  assert.equal(productSha, EXPECTED_PRODUCT_SHA, "product SHA mismatch");
  assert.ok(HEX40.test(runnerSha), "invalid runner SHA");
  assert.ok(runnerSha !== candidateSha && runnerSha !== productSha, "runner SHA must differ from C and M");
  assert.ok(UUID_RE.test(runId), "invalid run_id");
  assert.equal(uatPr, EXPECTED_UAT_PR, "UAT PR mismatch");

  const selectedIds = selectExecutionPlan(scope, SCOPES, EXECUTION_ORDER);
  const { localOrigin, manualTarget, handoffs } = await import(
    pathToFileURL(join(toolDir, "browser.mjs")).href
  );
  localOrigin(origin);

  const records = JSON.parse(readFileSync(join(repoDir, "records.json"), "utf8"));
  const scenarios = JSON.parse(readFileSync(join(repoDir, "scenarios.json"), "utf8"));
  const guide = JSON.parse(readFileSync(join(repoDir, "instructions.json"), "utf8"));
  const handoffMap = handoffs(records);
  const { chromium } = createRequire(resolve(repoDir, "apps/admin/package.json"))("playwright");

  const evidence = {
    schema: SCHEMA,
    run_id: runId,
    origin,
    platform: process.platform,
    channel: "msedge",
    edge: null,
    viewport: [1440, 900],
    ready: null,
    product_sha: productSha,
    target: productSha,
    tool_sha: candidateSha,
    runner_sha: runnerSha,
    uat_pr: uatPr,
    scope,
    records_sha256: recordsSha256,
    outcome: "running",
    images: {},
    items: [],
  };
  const save = () => {
    const dest = join(output, "operations.json");
    writeFileSync(dest + ".tmp", JSON.stringify(evidence, null, 2));
    renameSync(dest + ".tmp", dest);
  };

  let browser;
  const uploadDir = mkdtempSync(join(tmpdir(), "ux4-rem-uploads-"));
  const runState = {};
  let unhealthy = false;
  let currentHttp = null;
  let currentExpectedHttp = null;
  let currentObservedVersions = null;
  let currentRole = null;
  const expectedKey = (method, path, status) => `${String(method).toUpperCase()} ${path} ${status}`;

  try {
    const readyRes = await fetch(`${origin}/health/ready`, {
      redirect: "manual",
      signal: AbortSignal.timeout(5000),
    });
    assert.equal(readyRes.status, 200);
    const { status, environment, provider_mode, loaded_modules } = await readyRes.json();
    assert.equal(status, "ready");
    evidence.ready = { environment, provider_mode, loaded_modules };
    assert.deepEqual(evidence.ready, { environment: "test", provider_mode: "synthetic", loaded_modules: 14 });

    browser = await chromium.launch({
      channel: "msedge",
      headless: false,
      args: ["--no-proxy-server"],
    });
    const attachOriginGuard = async targetContext => {
      await targetContext.route("**/*", async route => {
        try {
          const url = new URL(route.request().url());
          assert.ok(url.origin === origin && !url.username && !url.password);
          const response = await route.fetch({ maxRedirects: 0 });
          assert.ok(response.status() < 300 || response.status() >= 400);
          await route.fulfill({ response });
        } catch {
          unhealthy = true;
          await route.abort().catch(() => {});
        }
      });
      await targetContext.routeWebSocket("**/*", socket => socket.close());
    };
    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      locale: "zh-TW",
      serviceWorkers: "block",
      acceptDownloads: true,
    });
    await attachOriginGuard(context);
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    assert.match(await page.evaluate(() => navigator.userAgent), / Edg\/\d+/);
    await page.goto(`${origin}/health/ready`);
    evidence.edge = await page.evaluate(async () => {
      const hints = await navigator.userAgentData.getHighEntropyValues(["fullVersionList"]);
      return hints.fullVersionList?.find(entry => entry.brand === "Microsoft Edge")?.version;
    });
    assert.match(evidence.edge, /^\d+\.\d+\.\d+\.\d+$/);
    const attachPageListener = (targetPage, fixedRole = null) => {
      targetPage.on("pageerror", () => { unhealthy = true; });
      targetPage.on("crash", () => { unhealthy = true; });
      targetPage.on("response", response => {
        if (!currentHttp) return;
        try {
          const url = new URL(response.url());
          if (url.origin === origin && url.pathname.startsWith("/api/")) {
            const method = response.request().method();
            const path = sanitizeHttpPath(response.url());
            const statusCode = response.status();
            const entry = { method, path, status: statusCode };
            const reqHeaders = response.request().headers();
            const authHeader = reqHeaders["authorization"] || "";
            const authRoleMatch = AUTH_SYNTHETIC_ROLE_RE.exec(authHeader);
            const observedRole = authRoleMatch ? authRoleMatch[1] : (fixedRole ?? currentRole);
            if (observedRole) entry.role = observedRole;
            if (WRITE_METHODS.has(method)) {
              const postData = response.request().postData();
              if (postData) {
                try {
                  entry.request_body = JSON.parse(postData);
                } catch {
                  entry.request_body = postData.slice(0, 2000);
                }
              }
              const ifMatch = reqHeaders["if-match"];
              if (ifMatch !== undefined) entry.if_match = ifMatch;
              if (ifMatch && currentObservedVersions) {
                currentObservedVersions.push({ path, value: ifMatch.replaceAll('"', "") });
              }
            }
            const respEtag = response.headers()["etag"];
            if (respEtag && currentObservedVersions && statusCode >= 200 && statusCode < 300) {
              currentObservedVersions.push({ path, value: respEtag.replaceAll('"', "") });
            }
            if (currentExpectedHttp?.has(expectedKey(method, path, statusCode))) entry.expected = true;
            currentHttp.push(entry);
          }
        } catch {
          // Ignore unparseable URLs.
        }
      });
    };
    attachPageListener(page);
    save();

    const captureScreenshot = async (filename, targetPage = page) => {
      assert.ok(!unhealthy && new URL(targetPage.url()).origin === origin, "browser unhealthy or off-origin");
      const png = await targetPage.screenshot({
        mask: [
          targetPage.locator('input[type="password"], input[autocomplete="one-time-code"]'),
          targetPage.getByLabel("資格憑證 ID"),
          targetPage.locator(".m07-panel dl, .m07-panel section, .recovery-detail small"),
          targetPage.locator(".recovery-facts dd:nth-of-type(n+3):nth-of-type(-n+6)"),
          targetPage.locator(".recovery-facts dd:nth-of-type(8), .recovery-facts dd:nth-of-type(9)"),
        ],
      });
      writeFileSync(join(output, filename), png, { flag: "wx" });
      const digest = sha256Hex(png);
      evidence.images[filename] = digest;
      console.log(`Captured ${filename} ${digest}`);
      return { file: filename, sha256: digest };
    };

    const visitOn = async (targetPage, role, hashPath) => {
      const dest = `${origin}/admin/?as=${encodeURIComponent(role)}#${hashPath}`;
      if (targetPage.url() === dest) await targetPage.reload();
      else await targetPage.goto(dest);
      await targetPage.locator(".identity select").waitFor();
      assert.equal(await targetPage.locator(".identity select").inputValue(), role);
    };

    const runItem = async (id, fn) => {
      const task = guide[id];
      assert.ok(task, `missing guide entry for ${id}`);
      let explicitlyNotRun = false;
      const expectedHttp = new Set();
      const observedVersions = [];
      const item = {
        id,
        frame: task.frame,
        role: task.role,
        roles_used: [],
        action: task.action,
        expected: task.expected,
        start_ref: task.start_ref,
        start_value: resolveRef(records, task.start_ref),
        status: "running",
        ui_interactions: [],
        assertions: [],
        http_responses: [],
        original_ids: {},
        screenshots: { before: null, after: null, failure: null, extra: [] },
        not_run_reason: null,
        missing_prerequisites: [],
        first_failure_assertion: null,
        defect_classification: null,
        product_card: null,
        product_file: null,
        dev_fix_commit: null,
      };
      const ctx = {
        item,
        page,
        context,
        browser,
        origin,
        uploadDir,
        runState,
        records,
        scenarios,
        task,
        handoffMap,
        matchAuth,
        ensureVisibleInViewport,
        assertInViewport,
        readDefinitionList,
        readStreamSha256,
        visitOn,
        attachPage: attachPageListener,
        async openIsolatedPage(fixedRole) {
          const isoContext = await browser.newContext({
            viewport: { width: 1440, height: 900 },
            locale: "zh-TW",
            serviceWorkers: "block",
            acceptDownloads: true,
          });
          await attachOriginGuard(isoContext);
          const isoPage = await isoContext.newPage();
          isoPage.setDefaultTimeout(15000);
          attachPageListener(isoPage, fixedRole);
          return { context: isoContext, page: isoPage };
        },
        target(param) {
          const resolved = manualTarget(task, records, param);
          assert.ok(resolved, `manualTarget returned null for ${id}`);
          return resolved;
        },
        handoff(name) {
          const resolved = handoffMap.get(name);
          assert.ok(resolved, `handoffs missing key ${name}`);
          return resolved;
        },
        async visit(role, hashPath, targetPage = page) {
          currentRole = role;
          if (!item.roles_used.includes(role)) item.roles_used.push(role);
          await visitOn(targetPage, role, hashPath);
        },
        interact(type, target, detail = undefined) {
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
        observedVersion(pathHint = null, fallback = null) {
          if (!pathHint) return fallback;
          for (let i = observedVersions.length - 1; i >= 0; i--) {
            const rec = observedVersions[i];
            if (rec.path.includes(pathHint)) {
              const num = Number(rec.value);
              return Number.isInteger(num) && num >= 1 ? num : rec.value;
            }
          }
          return fallback;
        },
        check(name, condition, expected, actual, kind = "dom") {
          const passed = Boolean(condition);
          item.assertions.push({ check: name, kind, passed, expected, actual });
          if (!passed) {
            throw new Error(`Assertion failed [${name}]: expected=${JSON.stringify(expected)} actual=${JSON.stringify(actual)}`);
          }
        },
        async before(targetPage = page) {
          item.screenshots.before = await captureScreenshot(`${id}-before.png`, targetPage);
        },
        async after(targetPage = page) {
          item.screenshots.after = await captureScreenshot(`${id}-after.png`, targetPage);
        },
        async extra(suffix, targetPage = page) {
          item.screenshots.extra.push(await captureScreenshot(`${id}-${suffix}.png`, targetPage));
        },
        setNotRun(reason, prerequisites) {
          explicitlyNotRun = true;
          item.status = "not_run";
          item.not_run_reason = reason;
          item.missing_prerequisites = prerequisites;
        },
      };

      currentHttp = item.http_responses;
      currentExpectedHttp = expectedHttp;
      currentObservedVersions = observedVersions;
      console.log(`=== START ${id} ===`);
      try {
        await fn(ctx);
        const finalized = finalizeItemOutcome(item, {
          explicitlyNotRun,
        });
        if (finalized.failed) {
          if (!item.screenshots.after && !item.screenshots.failure) {
            item.screenshots.failure = await captureScreenshot(`${id}-fail.png`).catch(() => null);
          }
          console.error(`=== FAILED ${id} (${item.defect_classification}): ${finalized.error} ===`);
        }
      } catch (err) {
        item.status = "failed";
        const message = err instanceof Error ? err.message : String(err);
        item.first_failure_assertion = message;
        if (err instanceof ProductDefectError) {
          item.defect_classification = "product";
          item.product_card = err.productCard;
          item.product_file = err.productFile;
          item.dev_fix_commit = err.devFixCommit;
          item.assertions.push({
            check: "product_requirement",
            kind: "dom",
            passed: false,
            expected: err.expected ?? task.expected,
            actual: err.actual ?? message,
          });
        } else {
          item.defect_classification = "operation";
        }
        if (!item.screenshots.after && !item.screenshots.failure) {
          item.screenshots.failure = await captureScreenshot(`${id}-fail.png`).catch(() => null);
        }
        console.error(`=== FAILED ${id} (${item.defect_classification}): ${message} ===`);
      } finally {
        currentHttp = null;
        currentExpectedHttp = null;
        currentObservedVersions = null;
        currentRole = null;
        if (!item.roles_used.length && item.status === "not_run") item.roles_used.push(task.role);
        evidence.items.push(item);
        save();
        console.log(`=== END ${id} -> ${item.status} ===`);
      }
    };

    await runRemainingItems({
      scope,
      selectedIds,
      records,
      scenarios,
      guide,
      handoffMap,
      manualTarget,
      page,
      context,
      origin,
      output,
      uploadDir,
      runItem,
    });

    assert.ok(!unhealthy && !page.isClosed(), "browser page became unhealthy");
    evidence.outcome = "finished";
  } catch (err) {
    evidence.outcome = "failed";
    console.error("Remaining operations runner aborted:", err instanceof Error ? err.message : String(err));
    throw err;
  } finally {
    rmSync(uploadDir, { recursive: true, force: true });
    try {
      save();
    } finally {
      await browser?.close();
    }
  }

  if (evidence.items.some(item => item.status === "failed")) {
    process.exitCode = 1;
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  runRemainingSession(parseCliArgs(process.argv.slice(2))).catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
