// Hosted Windows Edge UI operations collector for UX4-UAT-DEV-7.
// Pure helpers are exported for offline node:test on Linux without Playwright.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

export const SCHEMA = "UX4-UAT-Operations-Windows/1";
export const EXPECTED_PRODUCT_SHA = "7253c90065bbc2c5591360c4e25bb14255fe3efa";
export const EXPECTED_TOOL_SHA = "6d0f8743eeb086827dec7559f3f8f829a19edeec";
export const EXPECTED_UAT_PR = 120;

export const STATES = ["entry", "normal", "exception", "return", "recovered"];
export const SCOPES = {
  uc01: STATES.map(state => `UC-01.${state}`),
  "uc01-uc07": Array.from({ length: 7 }, (_, i) =>
    STATES.map(state => `UC-${String(i + 1).padStart(2, "0")}.${state}`),
  ).flat(),
};

const WRITE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

const pick = (row, keys) => Object.fromEntries(keys.split(" ").map(key => [key, row?.[key] ?? null]));
const pickAll = (rows, keys) => (Array.isArray(rows) ? rows.map(row => pick(row, keys)) : null);
const COHORT_COUNTS = "assigned sample denominator immature minimum_sample success_rate";
const LISTING = "id portfolio_ref snapshot_version listing_version listing_state published_listing_version version";
const REPORT_VERSION = "id report_id version version_number state signature_id signed_file_sha256 report_content_sha256 bundle_manifest_sha256";
const PUBLICATION = "id report_version_id signature_id audience_snapshot_id bundle_manifest_sha256 state version recipient_count";
const KPI = "state value numerator denominator observations pending gaps";
const WORK_ITEM = "id opportunity_id customer_id owner_id action_type due_at reason_codes state allowed_actions";
const REVIEW_VERSIONS = body => ({
  report: pick(body.report, "id current_version_id"),
  versions: pickAll(body.versions, "id version_number version state"),
});

/** The response fields each screen reads. The validators compare them with the screen and the original IDs. */
const RESPONSE_READBACKS = [
  [/^\/crm\/sources\/S0[1-7]\/cohorts$/, body => ({
    ...pick(body, "source as_of"),
    cohorts: (body.cohorts ?? []).map(row => ({
      ...pick(row, `offer rule_number month segment campaign maturity_days ${COHORT_COUNTS} opportunity_ids`),
      salespeople: pickAll(row.salespeople, `owner_id ${COHORT_COUNTS}`),
    })),
    comparisons: pickAll(body.comparisons, "offer month segment campaign baseline_number current_number review_required"),
  })],
  [/^\/crm\/sources\/S0[1-7]$/, body => ({
    ...pick(body, "source active_rule as_of"),
    rules: pickAll(body.rules, "number revision status effective_from settings"),
    decisions: pickAll(body.decisions, "rule_number customer_id consent_evidence_id opportunity_id owner_id"),
  })],
  [/^\/crm\/sources\/S0[1-7]\/rules$/, body => pick(body, "number revision status effective_from settings maker_id checker_id")],
  [/^\/crm\/sources\/S0[1-7]\/generations$/, body => ({
    decisions: pickAll(body.decisions, "rule_number reason customer_id opportunity_id owner_id assigned_at mature_at"),
  })],
  [/^\/crm\/worklists$/, body => ({ items: pickAll(body.items, WORK_ITEM) })],
  [/^\/crm\/opportunities\/[^/]+$/, body => pick(body, "id customer_id owner_id type state version converted_at")],
  [/^\/crm\/opportunities\/[^/]+\/next-actions$/, body => pick(body, WORK_ITEM)],
  [/^\/analytics\/metrics$/, body => ({
    mode: body.mode,
    metrics: (body.metrics ?? []).filter(row => ["same_source_upgrade_rate", "renewal_rate"].includes(row.id))
      .map(row => ({ ...pick(row, `id title denominator_label unit can_drill ${KPI}`), groups: pickAll(row.groups, `key ${KPI}`) })),
  })],
  [/^\/analytics\/service-economics$/, body => pick(body, "mode currency state consolidated total_cost contribution")],
  [/^\/deliveries$/, body => ({
    items: (body.items ?? []).map(row => ({
      ...pick(row, "id publication_id customer_id channel state version accepted_at sent_at delivered_at read_at last_error_code provider_message_ref content_sha256 entitlement_id entitlement_version replaces_delivery_id"),
      receipts: pickAll(row.receipts, "id event_id state applied"),
    })),
  })],
  [/^\/publications$/, body => ({ items: pickAll(body.items, PUBLICATION) })],
  [/^\/publications\/[^/]+$/, body => pick(body, PUBLICATION)],
  [/^\/report-versions\/[^/]+$/, body => ({
    ...pick(body, REPORT_VERSION), decision_scope: pick(body.decision_scope, "decision_case_id event_id event_sha256"),
  })],
  [/^\/review-cases\/[^/]+\/(?:research-workbench|research-versions(?:\/[^/]+\/review)?)$/, REVIEW_VERSIONS],
  [/^\/customers\/[^/]+\/entitlements$/, body => ({
    items: pickAll(body.items, "id contract_id service_code state version allowed_actions"),
  })],
  [/^\/contracts\/[^/]+$/, body => pick(body, "id application_id customer_id preceding_contract_id state version")],
  [/^\/subscriptions\/applications\/[^/]+$/, body => ({
    ...pick(body, "application_id application_version evaluation_version package_version_id preceding_contract_id contract_id contract_state effective_at company_acceptance state fixed_total checks"),
    customer_signature: pick(body.customer_signature, "state id at"),
    payment: pick(body.payment, "state id"),
    entitlement: pick(body.entitlement, "state active_ids"),
    legendflow: {
      state: body.legendflow?.state ?? null,
      receipt: body.legendflow?.receipt ? pick(body.legendflow.receipt, "application_id receipt_ref received_at") : null,
    },
  })],
  [/^\/legendflow\/registrations\/[^/]+$/, body => ({
    ...pick(body, "id customer_id state event_version answers_version answer_sha256"),
    attachments: pickAll(body.attachments, "attachment_version media_type state sha256"),
  })],
  [/^\/(?:member\/)?catalog\/portfolios$/, body => ({ items: pickAll(body.items, LISTING) })],
  [/^\/catalog\/portfolios\/[^/]+\/reviews$/, body => pick(body, LISTING)],
  [/^\/suitability-assessments\/[^/]+$/, body => pick(body, "id customer_id application_id state")],
  [/^\/customers\/[^/]+\/portfolio-matching$/, body => ({
    ...pick(body, "state reason stale assessment_ref evaluation_version evaluated_at rule_version version"),
    candidates: pickAll(body.candidates, "portfolio_ref market state reason"),
  })],
  [/^\/member\/portfolio-matching$/, body => ({
    ...pick(body, "state reason declined handoff_id evaluation_version evaluated_at rule_version version"),
    candidates: pickAll(body.candidates, "portfolio_ref state"),
  })],
  [/^\/people\/work-items$/, body => ({ items: pickAll(body.items, "report_version_id revision assignee_id state signing_block") })],
  [/^\/people\/work-items\/[^/]+\/actions$/, body => pick(body, "report_version_id revision assignee_id state")],
  [/^\/finance\/refunds\/[^/]+\/impact$/, body => ({
    refund: pick(body.refund, "id version state"), journal: body.journal ? pick(body.journal, "id source_id") : null,
    provider_receipt_asset_id: body.provider_receipt_asset_id ?? null,
  })],
];

/** Undefined when there is nothing to keep. The request itself stays on record and the validators reject the gap. */
export function projectResponse(path, status, raw) {
  if (status < 200 || status >= 300 || raw == null) return undefined;
  const read = RESPONSE_READBACKS.find(([pattern]) => pattern.test(path.replace(/^\/api\/v1/, "")))?.[1];
  try {
    return read?.(JSON.parse(raw.toString("utf8")));
  } catch {
    return undefined;
  }
}

const TEXT = "text", UUID = "uuid", TIME = "time", HASH = "hex64", COUNT = "int0", POSITIVE = "int1", LIST = "list", IDS = "uuids";
const MATERIAL_KIND = "advertisement|event", MATERIAL_AUDIENCE = "public|prospects|members", MATERIAL_CHANNEL = "website|email|social|event|print";
const MONEY = { amount: "decimal", currency: "currency" };
/**
 * Request bodies of the write endpoints these collectors use, from api/openapi.yaml at product 7253c900.
 * The product rejects a missing or an undeclared field, so a recorded success must carry exactly these.
 * A trailing "?" marks an optional field and "a|b" the allowed values.
 */
export const WRITE_CONTRACTS = {
  "/aml/cases/*/actions": [{ action: "=request_edd|request_information|escalate|record_investigation|record_filing_reference", reason_code: TEXT, restricted_note_asset_id: UUID, "restricted_evidence_ids?": "uuids0", "due_at?": "time?" }],
  "/aml/cases/*/decision": [{ decision: "=approve|deny|request_information", risk_level: "=low|standard|high", reason_code: TEXT, restricted_evidence_ids: IDS, "independent_reviewer_id?": "uuid?", "expires_at?": "time?" }],
  "/aml/payment-referrals": [{ original_payment_id: UUID }],
  "/applications/*/withdrawal": [{ reason_code: TEXT, "note?": TEXT, "evidence_asset_ids?": "uuids0" }],
  "/audit/plans/*/findings": [{ title: TEXT, description: TEXT, severity: "=low|medium|high|critical", due_on: "date", workpaper_id: UUID, responsible_unit: "=finance|customer_service", owner_id: UUID }],
  "/audit/plans/*/findings/*/remediation": [{ summary: TEXT, evidence_text: TEXT }],
  "/audit/plans/*/findings/*/review": [{ decision: "=return|close", submission_sha256: HASH, note: TEXT }],
  "/audit/plans/*/reports": [{ note: TEXT }],
  "/audit/plans/*/workpapers": [{ title: TEXT, procedure: TEXT, conclusion: TEXT, sample_ids: IDS }],
  "/catalog/portfolios/*/reviews": [{ action: "=product_verified|research_verified|compliance_approved|request_changes|pause", reason_code: TEXT, evidence_ref: TEXT, "note?": "text?" }],
  "/compliance/materials/*/decisions": [{ revision: POSITIVE, revision_sha256: HASH, decision: "=approve|return|withdraw", reason: TEXT, evidence_asset_id: UUID }],
  "/compliance/materials/*/submissions": [{ revision: POSITIVE, revision_sha256: HASH }],
  "/compliance/materials/*/uses": [{ revision: POSITIVE, revision_sha256: HASH, purpose: "=" + MATERIAL_KIND, audience: "=" + MATERIAL_AUDIENCE, channel: "=" + MATERIAL_CHANNEL, placement_ref: TEXT, evidence_asset_id: UUID, cost_twd_cents: COUNT, opportunities: COUNT, conversions: COUNT }],
  "/compliance/materials/*/versions": [{ title: TEXT, purpose: "=" + MATERIAL_KIND, audience: "=" + MATERIAL_AUDIENCE, channel: "=" + MATERIAL_CHANNEL, service_scope: "=existing_services|model_signal_subscription|dedicated_member_portfolio", source_ref: TEXT, content_asset_id: UUID }],
  "/crm/opportunities/*/next-actions": [{ owner_id: UUID, action_type: "=call|message|meeting|complete_documents|renewal_offer|upgrade_assessment|resolve_issue", due_at: TIME, reason_code: TEXT, "note?": TEXT }],
  "/crm/opportunities/*/source-case": [
    { action: "=recommend" },
    { action: "=record_outcome", outcome: "=contacted|unreachable|interested|deferred|applying", next_step: TEXT },
    { action: "=close_failed", outcome: "=declined|unsuitable|application_failed" },
  ],
  "/crm/sources/*/generations": [{ number: POSITIVE }],
  "/crm/sources/*/rules": [
    { action: "=draft", number: POSITIVE, effective_from: TIME, settings: { maturity_days: POSITIVE, minimum_sample: POSITIVE, minimum_signals: COUNT, "renewal_window_days?": "int1?" } },
    { action: "=simulate|approve|return", number: POSITIVE },
  ],
  "/customers/*/portfolio-matching/evaluations": [{ action: "=evaluate|request_clarification" }],
  "/decision-cases/*/actions": [
    { action: "=take|request_evidence|return_to_source|reopen|retain_original|supplement", reason: TEXT },
    { action: "=link_research", reason: TEXT, report_version_id: UUID },
    { action: "=assign_research", reason: TEXT, analyst_id: UUID },
  ],
  "/deliveries/*/reconciliation": [{ reason_code: TEXT, "last_known_provider_message_ref?": "text?" }],
  "/finance/reconciliation-items/*/resolution": [{ decision: "=match|correct_mapping|accept_timing|reject|escalate", "payment_id?": "uuid?", reason_code: TEXT, evidence_asset_id: UUID }],
  "/finance/refunds/preview": [{ customer_id: UUID, contract_id: UUID, original_payment_id: UUID, "case_id?": "uuid?", reason_code: TEXT, requested_amount: MONEY, allocations: LIST, calculation_policy_version: TEXT, customer_request_evidence_id: UUID, "preview_sha256?": HASH }],
  "/finance/refunds/*/approval": [{ decision: "=approve|reject|request_changes", reason_code: TEXT, "note?": TEXT, "evidence_asset_ids?": "uuids0" }],
  "/finance/refunds/*/execution": [{ approval_record_id: UUID, original_payment_id: UUID, provider_idempotency_key: TEXT, last_provider_status: "=not_submitted|confirmed_absent" }],
  "/legendflow/registrations/*/correction-requests": [{ requested_fields: LIST, reason_code: TEXT, "note?": TEXT }],
  "/member-portfolio-workspaces/*/authorization": [{ scopes: "list0", policy_version: TEXT, policy_sha256: HASH }],
  "/member-portfolio-workspaces/*/portfolio": [{ source_snapshot_id: UUID, advisor_id: UUID }],
  "/member/portfolio-matching/selection": [{ action: "=select|decline|resume", portfolio_refs: "list0" }],
  "/operations/recovery/*/actions": [
    { action: "=query_original", "reason?": "null" },
    { action: "=handoff", reason: "=callback_evidence_required|provider_confirmation_required|domain_follow_up" },
  ],
  "/people/changes/*/decision": [{ decision: "=approve|return", reason: TEXT }],
  "/people/staff/*/changes": [{ kind: "=trade_declaration", details: { period: "month", instruments: LIST }, effective_at: TIME, reason: TEXT, evidence_id: UUID }],
  "/people/work-items/*/actions": [
    { action: "=recuse", reason: TEXT, evidence_id: UUID },
    { action: "=assign", assignee_id: UUID, reason: TEXT, evidence_id: UUID },
  ],
  "/report-versions/*/freeze": [{ report_content_sha256: HASH, bundle_manifest_sha256: HASH, required_review_ids: "uuids0", canonicalization: "=RFC8785" }],
  "/review-cases/*/research-versions": [{ filename: TEXT, content: TEXT, change_summary: TEXT, signal_text: TEXT, "base_version_id?": "uuid?", "title?": "text?", "instrument?": { market: TEXT, instrument_code: TEXT, instrument_type: "=equity|etf|fund|bond|other_approved" } }],
  "/review-cases/*/research-versions/*/publication-scope": [{ action: "=entry|update|exit|hold|correction", rationale: TEXT, signal_text: TEXT, template_version: TEXT, audience_policy: { policy_id: UUID, policy_version: TEXT, service_codes: LIST, restriction_policy_version: TEXT }, valid_from: TIME, valid_until: TIME, "supersedes_recommendation_version_id?": "uuid?" }],
  "/review-cases/*/research-versions/*/review": [{ review_type: "=professional|compliance", disposition: "=approve|request_evidence|return|reject", note: TEXT, checklist: { source_confirmed: "bool", figures_confirmed: "bool", risks_confirmed: "bool" } }],
  "/service-cases/*/assignment": [{ assignee_id: UUID, reason_code: TEXT, "effective_at?": TIME }],
  "/service-cases/*/interactions": [{ channel: "=web|line|email|phone|onsite", direction: "=inbound|outbound|internal", occurred_at: TIME, content_asset_id: UUID, summary: TEXT, "publication_reference_ids?": "uuids0", "recording_consent_evidence_id?": "uuid?", "external_message_id?": "text?" }],
  "/service-cases/*/response-drafts": [{ knowledge_version: TEXT, approved_source_refs: LIST, intent: "=status|procedure|approved_report_explanation|billing_explanation", requested_tone: "=professional|concise", model_policy_version: TEXT }],
  "/service-response-drafts/*/approval": [{ draft_content_sha256: HASH, decision: "=approve|reject", approval_mode: "=human_reviewed|approved_low_risk_template", template_version: TEXT, policy_version: TEXT, reason_code: TEXT, publication_reference_ids: "uuids0", valid_until: TIME }],
  "/subscriptions/applications": [{ plan_id: "=model_signal|standard_member|dedicated_member", "handoff_id?": "uuid?", "preceding_contract_id?": "uuid?" }],
};

const FIELD_PATTERNS = {
  uuid: /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/, hex64: /^[0-9a-f]{64}$/,
  time: /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/, date: /^\d{4}-\d{2}-\d{2}$/, month: /^\d{4}-(?:0[1-9]|1[0-2])$/,
  decimal: /^-?(?:0|[1-9]\d{0,13})(?:\.\d{1,6})?$/, currency: /^[A-Z]{3}$/, text: /\S/,
};
function fieldMatches(type, value) {
  if (typeof type === "object") return bodyMatches(type, value, true);
  if (type === "null") return value === null;
  if (type.startsWith("=")) return typeof value === "string" && type.slice(1).split("|").includes(value);
  if (type.endsWith("?")) return value === null || fieldMatches(type.slice(0, -1), value);
  if (type === "bool") return typeof value === "boolean";
  if (type.startsWith("int")) return Number.isSafeInteger(value) && value >= Number(type.slice(3));
  if (type.startsWith("list")) return Array.isArray(value) && (type === "list0" || value.length > 0);
  if (type.startsWith("uuids")) {
    return Array.isArray(value) && (type === "uuids0" || value.length > 0) && value.every(id => fieldMatches("uuid", id));
  }
  return typeof value === "string" && FIELD_PATTERNS[type].test(value);
}
function bodyMatches(shape, body, typed) {
  if (!body || typeof body !== "object" || Array.isArray(body)) return false;
  const fields = new Map(Object.entries(shape).map(([key, type]) => [key.replace(/\?$/, ""), [type, key.endsWith("?")]]));
  return Object.keys(body).every(key => fields.has(key))
    && [...fields].every(([key, [type, optional]]) => (Object.hasOwn(body, key) ? !typed || fieldMatches(type, body[key]) : optional));
}
/** Null when the recorded request is one the product at M accepts. A 422 rejects a value, so only its fields count. */
export function writeContractError(response) {
  if (!WRITE_METHODS.has(response?.method)) return null;
  const path = String(response.path).replace(/^\/api\/v1/, "");
  const shapes = Object.entries(WRITE_CONTRACTS)
    .find(([pattern]) => new RegExp(`^${pattern.replaceAll("*", "[^/]+")}$`).test(path))?.[1];
  if (!shapes) return `no request contract for ${response.method} ${response.path}`;
  return shapes.some(shape => bodyMatches(shape, response.request_body, response.status !== 422)) ? null
    : `request body of ${response.method} ${response.path} does not match the product contract`;
}

const DEV10_EVENT_NAMESPACE = "9d0c1f5e-6c0a-5c53-9b53-0d1ed1a90010";
/** The synthetic provider derives each event ID from the record it is about, so an ID of another event never matches. */
export function dev10EventId(kind, ...parts) {
  const digest = createHash("sha1").update(Buffer.from(DEV10_EVENT_NAMESPACE.replaceAll("-", ""), "hex"))
    .update([kind, ...parts].join(":"), "utf8").digest().subarray(0, 16);
  digest[6] = (digest[6] & 0x0f) | 0x50;
  digest[8] = (digest[8] & 0x3f) | 0x80;
  return digest.toString("hex").replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, "$1-$2-$3-$4-$5");
}

export function findUnexpected4xx(httpResponses) {
  if (!Array.isArray(httpResponses)) return [];
  return httpResponses.filter(
    resp =>
      resp &&
      typeof resp.status === "number" &&
      resp.status >= 400 &&
      resp.status < 500 &&
      resp.expected !== true,
  );
}

export function selectExecutionPlan(scope, scopes, executionOrder = null) {
  assert.ok(scopes && typeof scopes === "object", "scopes map required");
  assert.ok(Object.hasOwn(scopes, scope), `unknown scope: ${scope}`);
  const expected = scopes[scope];
  assert.ok(Array.isArray(expected) && expected.length > 0, `empty scope: ${scope}`);
  const expectedSet = new Set(expected);
  assert.equal(expectedSet.size, expected.length, `duplicate IDs in scope: ${scope}`);
  if (executionOrder == null) return [...expected];
  assert.ok(Array.isArray(executionOrder), "executionOrder must be an array");
  const orderSet = new Set(executionOrder);
  assert.equal(orderSet.size, executionOrder.length, "duplicate IDs in executionOrder");
  const filtered = executionOrder.filter(id => expectedSet.has(id));
  const missing = expected.filter(id => !orderSet.has(id));
  assert.equal(missing.length, 0, `scope IDs missing from executionOrder: ${missing.join(", ")}`);
  assert.equal(filtered.length, expected.length, `executionOrder mismatch for scope: ${scope}`);
  return filtered;
}

export const VALID_STATUSES = new Set(["passed", "failed", "not_run"]);
export const VALID_INTERACTION_TYPES = new Set([
  "click",
  "fill",
  "select",
  "keyboard",
  "file_upload",
  "dialog",
]);
export const VALID_DEFECT_CLASSES = new Set(["product", "operation", "environment"]);

export class ProductDefectError extends Error {
  constructor(message, { productCard, productFile, devFixCommit = null, expected = null, actual = null } = {}) {
    super(message);
    this.name = "ProductDefectError";
    this.defectClassification = "product";
    this.productCard = productCard;
    this.productFile = productFile;
    this.devFixCommit = devFixCommit;
    this.expected = expected;
    this.actual = actual;
  }
}

export function normalizeText(text) {
  return String(text ?? "").replace(/\s+/g, " ").trim();
}

export function sanitizeHttpPath(rawUrl) {
  const url = new URL(rawUrl);
  return url.pathname;
}

function sha256Hex(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

function nonEmptyString(value) {
  return typeof value === "string" && value.trim().length > 0;
}

export function hasOriginalVersion(originalIds) {
  if (!originalIds || typeof originalIds !== "object" || Array.isArray(originalIds)) return false;
  return Object.entries(originalIds).some(([key, value]) => {
    const isVersionKey = key === "version" || key.endsWith("_version") || key.endsWith("_version_number");
    if (!isVersionKey) return false;
    if (typeof value === "number") return Number.isInteger(value) && value >= 1;
    return typeof value === "string" && value.trim().length > 0;
  });
}

export function extractPortfolioRefFromDomItem(text) {
  const normalized = normalizeText(text);
  if (!normalized) return "";
  const [ref] = normalized.split(/\s*·\s*/);
  return ref.trim();
}

export function compareReceiptModelsWithSelection(domSelectedItems, receiptPortfolioRefs, expectedCount = 2) {
  const rawDom = Array.isArray(domSelectedItems) ? domSelectedItems : [];
  const rawReceipt = Array.isArray(receiptPortfolioRefs) ? receiptPortfolioRefs : [];
  const domRefs = rawDom.map(item => extractPortfolioRefFromDomItem(item));
  const receiptRefs = rawReceipt.map(item => (typeof item === "string" ? item.trim() : ""));

  const domNoEmpty = domRefs.every(ref => ref.length > 0);
  const domUnique = new Set(domRefs);
  const domSelectionValid =
    domRefs.length === expectedCount && domNoEmpty && domUnique.size === domRefs.length;

  const receiptNoEmpty = receiptRefs.every(ref => ref.length > 0);
  const receiptUnique = new Set(receiptRefs);
  const receiptValid =
    receiptRefs.length === expectedCount && receiptNoEmpty && receiptUnique.size === receiptRefs.length;

  const sortedDom = [...domRefs].sort();
  const sortedReceipt = [...receiptRefs].sort();
  const matches =
    domSelectionValid &&
    receiptValid &&
    sortedDom.length === sortedReceipt.length &&
    sortedDom.every((ref, idx) => ref === sortedReceipt[idx]);

  return {
    domSelectionRefs: sortedDom,
    domSelectionCount: domRefs.length,
    domSelectionValid,
    receiptRefs: sortedReceipt,
    receiptValid,
    matches,
  };
}

export function parseAssessmentIdFromDom(text) {
  const normalized = normalizeText(text);
  const match = normalized.match(/^適合度評估\s+([^\s·]+)\s*·/);
  return match ? match[1] : null;
}

export function verifyDomAssessmentMatchesExpected(assessmentLineText, expectedAssessmentId) {
  const expected = typeof expectedAssessmentId === "string" ? expectedAssessmentId.trim() : "";
  const domAssessmentId = parseAssessmentIdFromDom(assessmentLineText);
  return {
    domAssessmentId,
    expectedAssessmentId: expected,
    matches: Boolean(expected) && domAssessmentId === expected,
  };
}

export function verifyUc01ReplayReadback({
  beforeCustomerId,
  afterCustomerId,
  searchRowCount,
  beforeAnswersVersion,
  afterAnswersVersion,
  beforeAnswerSha,
  afterAnswerSha,
  replayMeta = null,
} = {}) {
  const reasons = [];
  if (!nonEmptyString(beforeCustomerId) || !nonEmptyString(afterCustomerId)) {
    reasons.push("missing before/after customer_id");
  } else if (beforeCustomerId !== afterCustomerId) {
    reasons.push(`customer_id changed after replay: ${beforeCustomerId} !== ${afterCustomerId}`);
  }
  if (searchRowCount !== 1) {
    reasons.push(`expected exactly 1 customer row after replay, got ${searchRowCount}`);
  }
  const validAnsVer =
    (typeof beforeAnswersVersion === "string" && beforeAnswersVersion.trim().length > 0) ||
    (Number.isInteger(beforeAnswersVersion) && beforeAnswersVersion >= 1);
  if (!validAnsVer || String(beforeAnswersVersion) !== String(afterAnswersVersion)) {
    reasons.push(`answers_version mismatch: ${beforeAnswersVersion} !== ${afterAnswersVersion}`);
  }
  if (!nonEmptyString(beforeAnswerSha) || beforeAnswerSha !== afterAnswerSha) {
    reasons.push("answer_sha256 mismatch after replay");
  }
  if (replayMeta && typeof replayMeta === "object") {
    if (replayMeta.replay_status !== 200 && replayMeta.replay_status !== 202) {
      reasons.push(`unexpected replay HTTP status: ${replayMeta.replay_status}`);
    }
    if (
      !nonEmptyString(replayMeta.replay_outcome) ||
      ["quarantined", "rejected", "failed"].includes(replayMeta.replay_outcome.toLowerCase())
    ) {
      reasons.push(`invalid replay_outcome: ${String(replayMeta.replay_outcome)}`);
    }
    if (!nonEmptyString(replayMeta.replay_event_id) || replayMeta.exchange?.request?.event_id !== replayMeta.replay_event_id) {
      reasons.push("missing or unrelated replay_event_id");
    }
    if (replayMeta.customer_id && replayMeta.customer_id !== beforeCustomerId) {
      reasons.push("replayMeta.customer_id mismatch");
    }
  }
  return { ok: reasons.length === 0, reasons };
}

export function verifyUc02PausedNoFallback({
  snapshotVersion,
  priorApprovedVersion,
  priorApprovedRef,
  listingState,
  publishedListingVersion,
  memberVisibleBeforeApproveRefs,
  memberVisibleAfterApproveRefs,
  memberVisibleAfterPauseRefs,
  pausedRef = null,
} = {}) {
  const reasons = [];
  if (!Number.isInteger(snapshotVersion) || snapshotVersion < 3) {
    reasons.push(`expected snapshotVersion >= 3, got ${snapshotVersion}`);
  }
  if (!nonEmptyString(pausedRef)) {
    reasons.push("missing pausedRef");
  }
  if (!nonEmptyString(priorApprovedRef) || priorApprovedRef === pausedRef) {
    reasons.push("priorApprovedRef must be non-empty and distinct from pausedRef");
  }
  if (!Number.isInteger(priorApprovedVersion) || priorApprovedVersion < 1 || priorApprovedVersion >= snapshotVersion) {
    reasons.push(`expected 1 <= priorApprovedVersion < ${snapshotVersion}, got ${String(priorApprovedVersion)}`);
  }
  if (listingState !== "paused") {
    reasons.push(`expected listingState 'paused', got ${String(listingState)}`);
  }
  if (publishedListingVersion !== null) {
    reasons.push(`expected publishedListingVersion null after pause (no rollback), got ${String(publishedListingVersion)}`);
  }
  if (!Array.isArray(memberVisibleBeforeApproveRefs) || !memberVisibleBeforeApproveRefs.includes(priorApprovedRef) || memberVisibleBeforeApproveRefs.includes(pausedRef)) {
    reasons.push("member catalog before approval must include priorApprovedRef and exclude pausedRef");
  }
  if (!Array.isArray(memberVisibleAfterApproveRefs) || !memberVisibleAfterApproveRefs.includes(pausedRef) || memberVisibleAfterApproveRefs.includes(priorApprovedRef)) {
    reasons.push("member catalog after approval must replace priorApprovedRef with pausedRef");
  }
  if (!Array.isArray(memberVisibleAfterPauseRefs) || memberVisibleAfterPauseRefs.length !== 0 || memberVisibleAfterPauseRefs.includes(pausedRef) || memberVisibleAfterPauseRefs.includes(priorApprovedRef)) {
    reasons.push(`member catalog after pause must be empty with no rollback, got ${JSON.stringify(memberVisibleAfterPauseRefs)}`);
  }
  return { ok: reasons.length === 0, reasons };
}

// A historical evaluation has the same pathname as the current matching view.
export function matchUc03Current(origin, path) {
  const authenticated = matchAuth(path);
  return response => {
    const url = new URL(response.url());
    return url.origin === new URL(origin).origin && !url.search && authenticated(response);
  };
}

function uc03OwnsAssessment(fixture, assessment) {
  return ["customer_id", "application_id", "assessment_ref"].every(key => nonEmptyString(fixture?.[key]))
    && assessment?.id === fixture.assessment_ref
    && assessment.customer_id === fixture.customer_id
    && assessment.application_id === fixture.application_id
    && assessment.state === "not_suitable";
}

export function verifyUc03NoMatchReadback({ fixture, assessment, matching, dom } = {}) {
  const reasons = [];
  if (!uc03OwnsAssessment(fixture, assessment)) reasons.push("assessment owner or decision mismatch");
  if (!nonEmptyString(matching?.assessment_ref) || matching.assessment_ref !== assessment?.id
      || matching.state !== "no_match" || matching.reason !== "suitability_denied"
      || matching.stale !== false || !Array.isArray(matching.candidates) || matching.candidates.length !== 0) {
    reasons.push("expected a current denied assessment with zero candidates");
  }
  if (!Number.isSafeInteger(matching?.evaluation_version) || matching.evaluation_version <= 0
      || !nonEmptyString(matching.rule_version)
      || matching.evaluation_version !== fixture?.evaluation_version || matching.rule_version !== fixture?.rule_version
      || matching.state !== fixture?.state || matching.reason !== fixture?.reason || fixture?.candidates_count !== 0) {
    reasons.push("matching evaluation differs from the dedicated fixture");
  }
  const versionText = normalizeText(dom?.versionText);
  if (dom?.customerId !== assessment?.customer_id || dom?.heading !== "無匹配"
      || dom.reason !== "適合度未通過，停止推薦" || dom.rowCount !== 0 || dom.current !== true
      || !verifyDomAssessmentMatchesExpected(dom.assessmentText, assessment?.id).matches
      || !versionText.startsWith(`評估 ${matching?.evaluation_version} · `)
      || !versionText.endsWith(` · ${matching?.rule_version}`)) {
    reasons.push("matching DOM is stale or belongs to another evaluation");
  }
  return { ok: reasons.length === 0, reasons };
}

/**
 * The member sees no assessment ID. The evaluation instant and versions tie the F10 answer to the one the reviewer read.
 */
export function verifyUc03CheckoutBlocked({ matching, member, dom } = {}) {
  const reasons = [];
  if (!nonEmptyString(matching?.evaluated_at)
      || !["evaluation_version", "evaluated_at", "rule_version", "version"].every(key => member?.[key] === matching[key])) {
    reasons.push("the member reads another evaluation");
  }
  if (member?.state !== "no_match" || member.handoff_id !== null || member.declined !== false
      || !Array.isArray(member.candidates) || member.candidates.length !== 0) {
    reasons.push("expected no selectable model and no confirmed selection");
  }
  if (dom?.message !== "目前沒有可申辦的模型。" || dom.checkboxes !== 0 || dom.submitDisabled !== true) {
    reasons.push("the checkout form can still be submitted");
  }
  return { ok: reasons.length === 0, reasons };
}

export function recordUc03NoMatch(ctx, evidence) {
  const result = verifyUc03NoMatchReadback(evidence);
  ctx.check("current_no_match_verified", result.ok, "same customer and current denied assessment", result.reasons);
  const { assessment, matching, dom } = evidence;
  Object.assign(ctx.item.original_ids, {
    no_match_customer_id: assessment.customer_id,
    no_match_application_id: assessment.application_id,
    no_match_assessment_ref: matching.assessment_ref,
    no_match_evaluation_version: matching.evaluation_version,
    no_match_evaluated_at: matching.evaluated_at,
    current_no_match_state: matching.state,
    current_no_match_dom_rows: dom.rowCount,
    rule_version: matching.rule_version,
    version: matching.version,
  });
}

const DELAYED_COMPLETED_RE = /已完成|已同步|acknowledged|completed|已收到合成回執|synthetic-legendflow:/i;
const DELAYED_PENDING_RE = /未知|待確認|延遲|待同步|尚未|待查原回執|unknown|pending/i;

export function verifyUc04DelayedReadback({
  legendflowState,
  receiptRef,
  domSyncText,
} = {}) {
  const reasons = [];
  if (legendflowState !== "unknown" && legendflowState !== "pending") {
    reasons.push(`expected delayed state unknown/pending, got ${String(legendflowState)}`);
  }
  if (receiptRef !== null && receiptRef !== undefined) {
    reasons.push(`expected null receiptRef while delayed, got ${String(receiptRef)}`);
  }
  const text = normalizeText(domSyncText);
  if (!text) {
    reasons.push("empty LegendFlow sync DOM text");
  } else {
    if (DELAYED_COMPLETED_RE.test(text)) {
      reasons.push(`delayed item must not display completed receipt in DOM: ${text}`);
    }
    if (!DELAYED_PENDING_RE.test(text)) {
      reasons.push(`delayed item DOM must indicate unknown/pending state: ${text}`);
    }
  }
  return { ok: reasons.length === 0, reasons };
}

// The failure case needs a complete page and a positive, already-signed control.
export function checkUc07Readback(failed, version, model, page) {
  assert.ok(nonEmptyString(failed?.report_version_id) && nonEmptyString(failed.signature_request_id));
  assert.equal(failed.callback_http_status, 202);
  assert.equal(failed.callback_status, "failed");
  assert.equal(failed.callback_receipt_status, "accepted", "quarantined callback must not pass UC-07.return");
  assert.ok(nonEmptyString(failed.callback_receipt_id), "missing callback_receipt_id");
  assert.ok(nonEmptyString(failed.callback_event_id), "missing callback_event_id");
  assert.equal(failed.callback_audit_reason, "provider_verification_failed");
  assert.equal(failed.publications_for_version, 0);
  assert.equal(version.id, failed.report_version_id);
  assert.equal(version.report_id, failed.report_id);
  assert.equal(version.version_number, failed.version_number);
  assert.equal(version.version, failed.version);
  assert.equal(version.state, "ready_to_sign");
  assert.equal(version.signature_id, null);
  assert.ok([model.version, model.publication, model.signature].every(nonEmptyString));
  assert.notEqual(version.id, model.version);
  assert.ok(Array.isArray(page.items) && page.items.length > 0);
  assert.equal(page.next_cursor, null, "partial page cannot establish zero publications");
  assert.equal(page.items.length, page.total_estimate);
  assert.equal(new Set(page.items.map(row => row.id)).size, page.items.length);
  assert.ok(page.items.every(row => nonEmptyString(row.id) && nonEmptyString(row.report_version_id)));
  const control = page.items.filter(row => row.report_version_id === model.version);
  assert.equal(control.length, 1);
  assert.equal(control[0].id, model.publication);
  assert.equal(control[0].signature_id, model.signature);
  assert.equal(control[0].state, "published");
  const result = verifyUc07FailedSigNoPublication({
    reportVersionId: version.id, signatureId: version.signature_id,
    callbackStatus: failed.callback_status,
    callbackReceiptStatus: failed.callback_receipt_status,
    publications: page.items,
  });
  assert.ok(result.ok, result.reasons.join(", "));
  return result;
}

export function verifyUc07FailedSigNoPublication({
  reportVersionId,
  signatureId,
  callbackStatus,
  callbackReceiptStatus = "accepted",
  publications = [],
} = {}) {
  const reasons = [];
  if (!nonEmptyString(reportVersionId)) {
    reasons.push("missing reportVersionId");
  }
  if (signatureId !== null && signatureId !== undefined) {
    reasons.push(`failed signature must leave signatureId null, got ${String(signatureId)}`);
  }
  if (callbackStatus !== "failed") {
    reasons.push(`expected callbackStatus 'failed', got ${String(callbackStatus)}`);
  }
  if (callbackReceiptStatus !== "accepted") {
    reasons.push(`expected callbackReceiptStatus 'accepted' (reject quarantined), got ${String(callbackReceiptStatus)}`);
  }
  const matched = Array.isArray(publications)
    ? publications.filter(p => p && p.report_version_id === reportVersionId)
    : [];
  if (matched.length !== 0) {
    reasons.push(`expected 0 publications for ${reportVersionId}, got ${matched.length}`);
  }
  return { ok: reasons.length === 0, reasons, publicationsForVersion: matched.length };
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const isUuid = value => typeof value === "string" && UUID_RE.test(value);
const isUniqueUuidList = (value, expectedLength = null) => {
  if (!Array.isArray(value)) return false;
  if (expectedLength !== null && value.length !== expectedLength) return false;
  const seen = new Set();
  for (const el of value) {
    if (!isUuid(el) || seen.has(el)) return false;
    seen.add(el);
  }
  return true;
};

let _cachedManualMatrix = null;
function loadManualMatrix() {
  if (_cachedManualMatrix) return _cachedManualMatrix;
  const matrixUrl = new URL("../../tests/e2e/ux4_uat/windows/manual_matrix.json", import.meta.url);
  _cachedManualMatrix = JSON.parse(readFileSync(matrixUrl, "utf8"));
  return _cachedManualMatrix;
}

const isPositiveInt = value => Number.isInteger(value) && value >= 1;
// The identity run_operations.py signs in as the customer of the denied assessment.
const NO_MATCH_MEMBER_KEY = "dev10-no-match-member";
const findPassingAssertion = (assertions, check) =>
  Array.isArray(assertions) ? assertions.find(a => a && a.check === check && a.passed === true) : undefined;

const ANY = Symbol("compared with the response in dev10ReadbackErrors");
const ISO_TIME = "\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(?:\\.\\d{1,6})?Z";
const textOf = (...parts) => new RegExp(`^${parts.join("")}$`);
const SAMPLE_CELL_RE = /^([0-9]+)／([0-9]+)(?:・樣本不足（至少 ([0-9]+)）)?$/;
const sameJson = (a, b) => {
  const plain = value => Array.isArray(value) ? value.map(plain)
    : value && typeof value === "object"
      ? Object.fromEntries(Object.keys(value).sort().map(key => [key, plain(value[key])]))
      : value;
  return JSON.stringify(plain(a)) === JSON.stringify(plain(b));
};

/**
 * Exact steps, business requests and observed values of a DEV-10 item or the control read beside it.
 * `ui` lists every [type, target, detail]. `http` lists every "METHOD path" in order, except the
 * page-load reads named in `ambient`. `checks` lists every assertion in order with its actual value or
 * the pattern its whole text must match. ANY marks a value compared with the response it was read from.
 */
function dev10Operation(id, ids) {
  const get = (...paths) => paths.map(path => `GET ${path}`);
  if (id === "UC-01.entry" || id === "UC-01.recovered") {
    return {
      roles: ["cms-operator"],
      ui: [
        ["fill", "客戶編號", ids.customer_id],
        ["click", "搜尋"],
        ["click", "開啟"],
        ["fill", "LegendFlow 註冊收件 ID", ids.registration_id],
        ["click", "開啟收件"],
      ],
      http: get("/api/v1/customers", "/api/v1/customers", `/api/v1/customers/${ids.customer_id}/360`,
        `/api/v1/legendflow/registrations/${ids.registration_id}`),
      checks: id === "UC-01.entry" ? [
        ["registration_get_200", 200],
        ["state_and_version_visible", `附件無法讀取 · 來源版次 ${ids.event_version}`],
        ["receipt_id_matches", ids.registration_id],
        ["customer_id_matches", ids.customer_id],
        ["questionnaire_version_submitted", ids.answers_version],
        ["questionnaire_hash_sha256", ids.answer_sha256],
        ["attachment_unreadable_and_sha256", textOf("\\d+ \\S+ unreadable ", ids.attachment_sha256)],
      ] : [
        ["replay_receipt_get_200", 200],
        ["replay_preserves_customer_and_answers", {
          searchRows: 1, customer: ids.customer_id, answersVersion: ids.answers_version, reasons: [],
        }],
      ],
    };
  }
  if (id === "UC-02.exception") {
    return {
      roles: ["product-operator"],
      ui: [["click", "重新載入"], ["click", "核對來源、績效與對客說明 (快照 v1)"]],
      http: get("/api/v1/catalog/portfolios", "/api/v1/catalog/portfolios"),
      checks: [
        ["catalog_reload_200", 200],
        ["quarantined_state", textOf(".+ 快照 v", ids.snapshot_version, " .+ · 未驗證 來源／績效隔離 performance_not_verified 尚未上架")],
        ["not_published", textOf(".+ 快照 v", ids.snapshot_version, " .+ · 未驗證 來源／績效隔離 performance_not_verified 尚未上架")],
        ["no_review_actions_on_quarantined", 0],
        ["performance_unverified_in_details", textOf("-?[\\d.,]+%・未驗證・\\S.*")],
      ],
    };
  }
  if (id === "UC-02.normal" || id === "UC-02.recovered") {
    const review = `POST /api/v1/catalog/portfolios/${ids.catalog_id}/reviews`;
    const steps = [
      ["product-operator", "產品核對完成", "product", "uc02_product_verified"],
      ["research-supervisor", "研究核對完成", "research", "uc02_research_verified"],
      ["compliance-reviewer", "法遵核准上架", "approved", "uc02_compliance_approved"],
    ];
    if (id === "UC-02.normal") {
      return {
        roles: steps.map(([role]) => role),
        ui: steps.flatMap(([role, button, , reason]) => [
          ["dialog", "window.prompt", `${role}: ${reason}`], ["click", `${button} (${role})`],
        ]),
        http: [review, review, review],
        ambient: ["/api/v1/catalog/portfolios"],
        checks: [
          ["catalog_review_product-operator_200", 200],
          ["after_product_not_published", textOf("pending_research / .+ 快照 v", ids.snapshot_version, " .+ 待研究核對 尚未上架(?: 退回補正| 暫停上架)*")],
          ["catalog_review_research-supervisor_200", 200],
          ["after_research_not_published", textOf("pending_compliance / .+ 快照 v", ids.snapshot_version, " .+ 待法遵核准 尚未上架(?: 退回補正| 暫停上架)*")],
          ["catalog_review_compliance-reviewer_200", 200],
          [`after_compliance_approved_v${ids.snapshot_version}`, `approved / v${ids.snapshot_version}`],
        ],
      };
    }
    const v = ids.snapshot_version;
    const [member] = get("/api/v1/member/catalog/portfolios");
    return {
      roles: ["member-a", "product-operator", "research-supervisor", "compliance-reviewer"],
      ui: [...steps, ["product-operator", "暫停上架", "paused"]].flatMap(([role, button, step]) => [
        ["dialog", "window.prompt", `${role}: uc02_dev10_${step}`], ["click", `${button} (v${v} ${role})`],
      ]),
      // The member reads the catalogue before the first review, between approval and pause, and after pause.
      http: [member, review, review, review, member, review, member],
      ambient: ["/api/v1/catalog/portfolios", "/api/v1/subscriptions/plans"],
      checks: [
        ["member_catalog_before_approve_200", 200],
        ["member_visible_before_approve", [ids.prior_approved_catalog_id]],
        [`catalog_v${v}_product-operator_200`, 200],
        [`catalog_v${v}_research-supervisor_200`, 200],
        [`catalog_v${v}_compliance-reviewer_200`, 200],
        ["member_catalog_after_approve_200", 200],
        ["member_visible_after_approve", [ids.catalog_id]],
        [`catalog_v${v}_product-operator_200`, 200],
        ["member_catalog_after_pause_200", 200],
        ["member_hidden_after_pause", []],
        ["v3_paused_no_rollback", ANY],
      ],
    };
  }
  if (id === "UC-03.exception") {
    const matching = customer => `/api/v1/customers/${customer}/portfolio-matching`;
    return {
      roles: ["suitability-reviewer", NO_MATCH_MEMBER_KEY],
      ui: [
        ["fill", "客戶 ID", ids.customer_id],
        ["click", "查詢"],
        ["click", "歷次評估 無匹配"],
        ["click", "回目前版本"],
        ["fill", "客戶 ID (no_match)", ids.no_match_customer_id],
        ["click", "查詢 (no_match)"],
        ["click", "選擇模型訊號訂閱"],
      ],
      http: get(
        `/api/v1/suitability-assessments/${ids.assessment_ref}`, matching(ids.customer_id), matching(ids.customer_id),
        `/api/v1/suitability-assessments/${ids.no_match_assessment_ref}`, matching(ids.no_match_customer_id),
        "/api/v1/member/portfolio-matching",
      ),
      ambient: ["/api/v1/portfolio-matching/metrics", "/api/v1/subscriptions/plans"],
      checks: [
        ["matching_get_200", 200],
        ["single_cross_border_excluded", textOf("跨境模型.* 已排除 · 市場受限制 —")],
        ["historical_no_match_get_200", 200],
        ["historical_no_match_state_in_dom", "無匹配"],
        ["historical_no_match_reason_visible", ids.historical_no_match_reason_label],
        ["current_assessment_get_200", 200],
        ["current_assessment_owner", true],
        ["current_no_match_get_200", 200],
        ["current_no_match_verified", []],
        ["member_matching_get_200", 200],
        ["f10_checkout_blocked", { message: "目前沒有可申辦的模型。", checkboxes: 0, submitDisabled: true, reasons: [] }],
      ],
    };
  }
  if (id === "UC-04.normal" || id === "UC-04.exception") {
    const delayed = id === "UC-04.exception";
    return {
      roles: ["member-a"],
      ui: [["fill", "訂閱申辦 ID", ids.application_id], ["click", delayed ? "查詢延遲申辦" : "查詢申辦"]],
      http: get(`/api/v1/subscriptions/applications/${ids.application_id}`),
      ambient: ["/api/v1/subscriptions/plans"],
      checks: !delayed ? [
        ["progress_get_200", 200],
        ["signature_verified", textOf("已驗證 ", ISO_TIME)],
        ["checks_passed", { kyc: "通過", suit: "通過", aml: "通過" }],
        ["acceptance_effective_entitlement_separate", ANY],
        ["fixed_total_matches", textOf("\\d+\\.\\d{2} [A-Z]{3}")],
      ] : [
        ["delayed_progress_get_200", 200],
        ["delayed_sync_not_completed", { state: "unknown", dom: "待查原回執", reasons: [] }],
      ],
    };
  }
  if (id === "UC-07.entry") {
    return {
      roles: ["analyst"],
      ui: [["click", "查看所有報告版本"]],
      http: get(
        `/api/v1/report-versions/${ids.report_version_id}`,
        `/api/v1/reports/${ids.report_id}`,
        `/api/v1/reports/${ids.report_id}/versions`,
      ),
      checks: [
        ["report_version_get_200", 200],
        ["exact_version_shown", `${ids.report_version_id}（v${ids.version_number}）`],
        ["content_hash_matches", ids.report_content_sha256],
        ["bundle_hash_matches", ids.bundle_manifest_sha256],
        ["decision_event_matches", textOf("[0-9a-f-]{36} · [0-9a-f]{64}")],
        ["already_signed_cannot_resign", true],
      ],
    };
  }
  if (id === "UC-07.normal") {
    return {
      roles: ["service-agent", "analyst-reviewer", "delivery-operator"],
      ui: [["click", "開啟發布報告"], ["fill", "會員 ID", ids.customer_id]],
      http: get(
        "/api/v1/publications",
        `/api/v1/publications/${ids.publication_id}`,
        `/api/v1/report-versions/${ids.report_version_id}`,
        `/api/v1/report-versions/${ids.report_version_id}`,
        "/api/v1/deliveries",
      ),
      httpStatuses: [200, 200, 403, 200, 200],
      checks: [
        ["publication_get_200", 200],
        ["publication_state_and_audience", textOf("原內容 狀態：published 受眾人數：[1-9]\\d* 報告版本：", ids.report_version_id, " 有效期限：\\S.*")],
        ["publication_signature_and_snapshot", {
          signature: ids.signature_id, audience: ids.audience_snapshot_id,
        }],
        ["service_agent_sign_denied_403", 403],
        ["sign_version_get_200", 200],
        ["sign_content_hash_matches", ANY],
        ["sign_bundle_hash_matches", ANY],
        ["sign_button_disabled", true],
        ["deliveries_get_200", 200],
        ["unique_delivery_row_for_publication_and_member", 1],
        ["delivery_summary_unique_delivered", `發布 ${ids.publication_id} 會員 ID 共 1 筆 · 未知 0 · 失敗 0 · 停止 0 · 已送達 1`],
        ["target_row_delivered_in_dom", textOf(ids.publication_id, " 交付 ", ids.delivery_id, " ", String(ids.customer_id).slice(0, 8), "… \\S+ 已送達 .+ 查看原始回執與對帳")],
        ["single_publication_for_member_content", [ids.publication_id]],
      ],
    };
  }
  if (id === "UC-07.return") {
    return {
      roles: ["analyst-signer", "service-agent"],
      ui: [["click", "簽署與受眾快照"]],
      http: get(`/api/v1/report-versions/${ids.report_version_id}`, "/api/v1/publications"),
      checks: [
        ["failed_sig_version_get_200", 200],
        ["failed_version_visible", `${ids.report_version_id}（v${ids.version_number}）`],
        ["publications_get_200", 200],
        ["signed_control_visible", ANY],
        ["failed_sig_creates_no_publication", { ok: true, reasons: [], publicationsForVersion: 0 }],
      ],
    };
  }
  if (id === "UC-12.entry" || id === "UC-12.normal") {
    return {
      roles: ["sales-supervisor"],
      ui: [["click", "來源頁籤 S02"], ["click", "來源頁籤 S01"]],
      http: get(...["S01", "S02", "S01"].map(source => `/api/v1/crm/sources/${source}/cohorts`)),
      ambient: ["/api/v1/crm/funnel-metrics", "/api/v1/analytics/metrics"],
      checks: id === "UC-12.entry" ? [
        ["s01_cohorts_200", 200],
        ["s01_active_status_before", textOf("新客留資・\\S.* 更新（台北）・合成資料")],
        ["s01_cohort_cards_parsed_before", ANY],
        ["s02_cohorts_200", 200],
        ["s02_active_status_switched", textOf("活動後同意聯絡・\\S.* 更新（台北）・合成資料")],
        ["s01_return_cohorts_200", 200],
        ["s01_active_status_after", textOf("新客留資・\\S.* 更新（台北）・合成資料")],
        ["s01_cohort_conditions_unchanged_after_roundtrip", ANY],
      ] : [
        ["s01_cohorts_200", 200],
        ["s01_mature_cohort_visible_before_roundtrip", ANY],
        ["s02_cohorts_200", 200],
        ["s01_return_cohorts_200", 200],
        ["s01_mature_denominator_visible_after_roundtrip", ANY],
        ["s01_rule_and_window_visible_after_roundtrip", ANY],
      ],
    };
  }
  return null;
}

/** Require the recorded steps, requests and values themselves; `passed` alone proves nothing. */
function validateDev10Operation(item) {
  const id = item.id;
  const list = value => Array.isArray(value) ? value : [];
  const operation = dev10Operation(id, item.original_ids ?? {});
  if (!operation) return [];
  const errors = [];
  if (!sameJson(item.roles_used, operation.roles)) errors.push(`${id}: roles do not match the required operation`);
  const ui = list(item.ui_interactions).map(step => [step?.type, step?.target, step?.detail ?? null]);
  if (!sameJson(ui, operation.ui.map(([type, target, detail]) => [type, target, detail ?? null]))) {
    errors.push(`${id}: UI steps do not match the required operation`);
  }
  const responses = list(item.http_responses);
  const ambient = operation.ambient ?? [];
  const business = responses.filter(r => r?.method !== "GET" || !ambient.includes(r.path));
  const trace = business.map(r => `${r?.method} ${r?.path}`);
  if (!sameJson(trace, operation.http)) errors.push(`${id}: request order does not match the required operation`);
  if (operation.httpStatuses) {
    if (responses.some(r => ambient.includes(r?.path) && r?.method === "GET" && r?.status !== 200)) {
      errors.push(`${id}: ambient request has a non-200 response`);
    }
    if (!sameJson(business.map(r => r?.status), operation.httpStatuses)) {
      errors.push(`${id}: HTTP statuses do not match the required operation`);
    }
  } else if (responses.some(r => r?.status !== 200)) {
    errors.push(`${id}: operation has a non-200 response`);
  }
  if (!operation.checks) return errors;
  const checks = list(item.assertions);
  if (!sameJson(checks.map(a => a?.check), operation.checks.map(([name]) => name))) {
    errors.push(`${id}: assertions do not match the required operation`);
  } else {
    for (const [i, [name, value]] of operation.checks.entries()) {
      const actual = checks[i].actual;
      const matches = value === ANY
        || (value instanceof RegExp ? typeof actual === "string" && value.test(actual) : sameJson(actual, value));
      if (!matches) errors.push(`${id}: ${name} observed another value`);
    }
  }
  return errors;
}

/**
 * What a passed UC-01..UC-14 item without a dev10Operation has to hold, the same in five full Windows runs.
 * run_operations.py reads this same object, so it stays plain JSON.
 * `ids` are the original IDs it needs. `ui` is every [type, target, detail] in order. `http` is every "METHOD path status":
 * the writes in order and, between them, at least the reads listed there. `checks` is every [name, expected, observed] in order.
 * Without `observed` the actual value equals the expected one, null compares ">= 1", "< 6" or "200/201", and a list holds the
 * parts the actual text contains, or lacks after "!". {key} is an original ID. <uuid>, <sha> and <id8> are any ID of that form.
 */
export const PASSED_OPERATIONS = {
  "UC-01.normal": {
    "roles": ["cms-operator"],
    "ids": ["customer_id", "registration_id", "customer_rows_found", "customer_status", "event_version"],
    "ui": [
      ["fill", "客戶編號", "{customer_id}"], ["click", "搜尋"], ["click", "開啟"], ["click", "投資 Profile 查看實際摘要"], ["fill", "LegendFlow 註冊收件 ID", "{registration_id}"],
      ["click", "開啟收件"]
    ],
    "http": [
      "GET /api/v1/customers 200", "GET /api/v1/customers 200", "GET /api/v1/customers/{customer_id}/360 200",
      "GET /api/v1/legendflow/registrations/{registration_id} 200"
    ],
    "checks": [
      ["single_customer_row", 1], ["customer_prospect", "{customer_id} · prospect"], ["registration_get_200", 200], ["receipt_customer_consolidation", "{customer_id}"]
    ]
  },
  "UC-01.exception": {
    "roles": ["cms-operator"],
    "ids": ["customer_id", "other_customer_id", "registration_id", "merge_case_id", "source_customer_id", "target_customer_id", "event_version"],
    "ui": [
      ["fill", "客戶編號", "{customer_id}"], ["click", "搜尋"], ["click", "開啟"], ["fill", "LegendFlow 註冊收件 ID", "{registration_id}"], ["click", "開啟收件"],
      ["click", "開啟合併覆核", "{merge_case_id}"]
    ],
    "http": [
      "GET /api/v1/customers 200", "GET /api/v1/customers 200", "GET /api/v1/customers/{customer_id}/360 200",
      "GET /api/v1/legendflow/registrations/{registration_id} 200", "GET /api/v1/customer-merges/{merge_case_id} 200"
    ],
    "checks": [
      ["distinct_customers_not_auto_merged", true], ["registration_get_200", 200], ["duplicate_callout_visible", "疑似重複資料 / 不會自動合併客戶", ["疑似重複資料", "不會自動合併客戶"]],
      ["merge_get_200", 200],
      ["merge_distinct_customers", "distinct source/target", ["\"來源客戶\":\"{source_customer_id}\"", "\"保留客戶\":\"{target_customer_id}\"", "\"狀態\":\"proposed\""]],
      ["merge_proposed", "proposed"], ["approve_disabled_for_cms_operator", true]
    ]
  },
  "UC-02.entry": {
    "roles": ["product-operator"],
    "ids": ["catalog_id", "snapshot_version", "source_snapshot_sha256", "disclosure_version"],
    "ui": [["click", "核對來源、績效與對客說明 (快照 v2)"]],
    "http": ["GET /api/v1/catalog/portfolios 200"],
    "checks": [
      ["snapshot_sha256_present", "64-hex sha256", ["{source_snapshot_sha256}"]], ["risk_time_present", "non-empty risk", ["・2026/"]],
      ["performance_verified", "已驗證", ["已驗證"]], ["disclosure_version_present", "non-empty disclosure version", ["{disclosure_version}"]],
      ["source_refs_listed", ">=1", null]
    ]
  },
  "UC-03.entry": {
    "roles": ["suitability-reviewer"],
    "ids": ["customer_id", "expected_assessment_ref", "assessment_ref", "evaluation_version", "rule_version"],
    "ui": [["fill", "客戶 ID", "{customer_id}"], ["click", "查詢"]],
    "http": [
      "GET /api/v1/suitability-assessments/{expected_assessment_ref} 200", "GET /api/v1/suitability-assessments/{expected_assessment_ref} 200",
      "GET /api/v1/customers/{customer_id}/portfolio-matching 200", "GET /api/v1/portfolio-matching/metrics 200"
    ],
    "checks": [["matching_get_200", 200], ["suitability_suitable", "適合", ["適合"]], ["assessment_matches_start_ref_in_dom", "{expected_assessment_ref}"]]
  },
  "UC-03.normal": {
    "roles": ["suitability-reviewer", "member-a"],
    "ids": ["customer_id", "assessment_ref", "eligible_count", "evaluation_version"],
    "ui": [["fill", "客戶 ID", "{customer_id}"], ["click", "查詢"], ["click", "選擇模型訊號訂閱"], ["click", "勾選模型 1"], ["click", "勾選模型 2"], ["click", "返回方案"]],
    "http": [
      "GET /api/v1/suitability-assessments/{assessment_ref} 200", "GET /api/v1/customers/{customer_id}/portfolio-matching 200",
      "GET /api/v1/portfolio-matching/metrics 200", "GET /api/v1/subscriptions/plans 200", "GET /api/v1/member/portfolio-matching 200"
    ],
    "checks": [
      ["matching_get_200", 200], ["two_eligible_models", 2], ["reviewer_cannot_select", 0], ["prices_visible", "1200.00", ["1200.00"]], ["member_sees_two_checkboxes", 2],
      ["two_models_total_2400", "已選 2 個模型 / 2400.00 TWD", ["已選 2 個模型", "2400.00 TWD"]]
    ]
  },
  "UC-03.return": {
    "roles": ["suitability-reviewer"],
    "ids": ["customer_id", "evaluation_version", "rule_version", "clarification_requested", "needs_review_row_status"],
    "ui": [["fill", "客戶 ID", "{customer_id}"], ["click", "查詢"], ["click", "請求釐清"]],
    "http": [
      "GET /api/v1/customers/{customer_id}/portfolio-matching 200", "GET /api/v1/portfolio-matching/metrics 200", "GET /api/v1/suitability-assessments/<uuid> 200",
      "POST /api/v1/customers/{customer_id}/portfolio-matching/evaluations 200", "GET /api/v1/portfolio-matching/metrics 200"
    ],
    "checks": [
      ["clarification_post_200", 200], ["clarification_message_visible", "已登記釐清，補齊來源後可重新評估。", ["已登記釐清，補齊來源後可重新評估。"]], ["clarification_button_disabled", true],
      ["needs_review_row_reason_visible", "需釐清 · <non-empty reason>", ["{needs_review_row_status}", "需釐清 · "]]
    ]
  },
  "UC-04.entry": {
    "roles": ["member-a"],
    "ids": ["customer_id", "models", "fixed_total", "evaluation_version", "matching_version", "rule_version", "offer_versions"],
    "ui": [["click", "選擇模型訊號訂閱"], ["click", "勾選模型 1"], ["click", "勾選模型 2"], ["click", "返回方案"]],
    "http": ["GET /api/v1/subscriptions/plans 200", "GET /api/v1/member/portfolio-matching 200"],
    "checks": [["member_matching_get_200", 200], ["fixed_total_2400", "已選 2 個模型 / 2400.00 TWD", ["已選 2 個模型", "2400.00 TWD"]]]
  },
  "UC-04.return": {
    "roles": ["member-a", "contract-operator"],
    "ids": [
      "draft_application_id", "draft_application_version", "package_version_id", "original_contract_id", "original_contract_version", "original_contract_state"
    ],
    "ui": [
      ["click", "選擇標準會員"], ["fill", "原契約 ID（僅升級填寫）", "bad-contract"], ["click", "建立申辦 (無效 UUID)"], ["fill", "原契約 ID（僅升級填寫）", "{original_contract_id}"], ["click", "建立申辦"],
      ["click", "放棄本次申辦"]
    ],
    "http": [
      "GET /api/v1/subscriptions/plans 200", "POST /api/v1/subscriptions/applications 422", "POST /api/v1/subscriptions/applications 201",
      "GET /api/v1/subscriptions/applications/{draft_application_id} 200", "POST /api/v1/applications/{draft_application_id}/withdrawal 200",
      "GET /api/v1/subscriptions/applications/{draft_application_id} 200", "GET /api/v1/contracts/{original_contract_id} 200",
      "GET /api/v1/customers/<uuid>/entitlements 200"
    ],
    "checks": [
      ["invalid_preceding_422", 422], ["inline_uuid_error_visible", "UUID message", ["有效的 UUID"]], ["input_preserved", "bad-contract"], ["create_draft_201", 201],
      ["withdraw_200", 200], ["draft_withdrawn_entitlement_closed", "已放棄 / 已關閉", ["已放棄", "已關閉"]], ["original_contract_get_200", 200],
      ["original_contract_still_effective", "effective"]
    ]
  },
  "UC-04.recovered": {
    "roles": ["member-a"],
    "ids": [
      "application_id", "application_version", "evaluation_version", "package_version_id", "handoff_id", "receipt_ref", "selected_models_in_dom",
      "receipt_portfolio_refs", "ui_unrendered_fields_checked_via_api"
    ],
    "ui": [["click", "重新查詢"]],
    "http": ["GET /api/v1/subscriptions/applications/{application_id} 200", "GET /api/v1/subscriptions/applications/{application_id} 200"],
    "checks": [
      ["progress_reload_200", 200], ["legendflow_acknowledged", "已收到合成回執 + receipt_ref", ["已收到合成回執 {receipt_ref} · "]],
      ["selected_models_two_in_dom", "exactly 2 unique models in ul[aria-label='申辦的模型']", ["\"count\":2,\"refs\":[\"MODEL-SYN-01\",\"model-b\"]"]],
      ["api_only_receipt_models_match_dom_selection", ["MODEL-SYN-01", "model-b"]], ["api_only_handoff_id_matches", "{handoff_id}"]
    ]
  },
  "UC-05.entry": {
    "roles": ["analyst"],
    "ids": ["decision_case_id", "event_id", "event_version", "payload_sha256", "version"],
    "ui": [["fill", "搜尋事件", "{event_id}"], ["click", "搜尋"], ["click", "開啟事件 {event_id}"], ["click", "前後持倉快照"]],
    "http": ["GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases/{decision_case_id} 200"],
    "checks": [
      ["decision_detail_200", 200], ["event_and_holdings_visible", "event_id + 變動前 + 變動後", ["Event ID／來源版次 {event_id} · v{event_version} ", " 變動前 ", " 變動後 "]],
      ["evidence_sha256_visible", "{payload_sha256}", ["checked in detailText"]]
    ]
  },
  "UC-05.normal": {
    "roles": ["analyst"],
    "ids": ["decision_case_id", "event_id", "event_version", "version", "matching_rows", "receive_entries_in_dom"],
    "ui": [["fill", "搜尋事件", "{event_id}"], ["click", "搜尋"], ["click", "開啟事件 {event_id}"], ["click", "處理紀錄"]],
    "http": ["GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases/{decision_case_id} 200"],
    "checks": [["deduplicated_single_row", 1], ["decision_detail_200", 200], ["single_receive_event_in_dom", 1]]
  },
  "UC-05.exception": {
    "roles": ["analyst"],
    "ids": ["decision_case_id", "event_id", "event_version", "conflict_count", "version"],
    "ui": [["fill", "搜尋事件", "{event_id}"], ["click", "搜尋"], ["click", "開啟事件 {event_id}"]],
    "http": ["GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases/{decision_case_id} 200"],
    "checks": [
      ["conflict_detail_200", 200], ["quarantine_banner_visible", "異 hash 隔離中 / 待研究主管核對", [" 異 hash 隔離中 ", "Event ID／來源版次 {event_id} · v{event_version} "]],
      ["analyst_cannot_take_quarantined", false]
    ]
  },
  "UC-05.return": {
    "roles": ["analyst"],
    "ids": ["decision_case_id", "event_id", "event_version", "version", "reason"],
    "ui": [
      ["fill", "搜尋事件", "{event_id}"], ["click", "搜尋"], ["click", "開啟事件 {event_id}"], ["select", "選擇操作", "return_to_source"],
      ["fill", "操作原因", "uc05_missing_source_evidence"], ["click", "確認送出"], ["click", "處理紀錄"]
    ],
    "http": [
      "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases/{decision_case_id} 200",
      "POST /api/v1/decision-cases/{decision_case_id}/actions 200", "GET /api/v1/decision-cases/{decision_case_id} 200", "GET /api/v1/decision-cases 200"
    ],
    "checks": [
      ["return_case_found_in_inbox", "non-null event_id", ["{event_id}"]], ["return_detail_200", 200], ["return_action_200", 200],
      ["state_returned_and_reason_kept", "returned / uc05_missing_source_evidence", ["returned"]]
    ]
  },
  "UC-05.recovered": {
    "roles": ["research-supervisor"],
    "ids": [
      "conflict_decision_id", "conflict_event_id", "conflict_version", "return_decision_id", "return_event_id", "return_version", "conflict_pending", "reopened_state"
    ],
    "ui": [
      ["fill", "搜尋事件", "{conflict_event_id}"], ["click", "搜尋"], ["click", "開啟事件 {conflict_event_id}"], ["select", "選擇操作", "retain_original"],
      ["fill", "操作原因", "uc05_supervisor_retain_original"], ["click", "確認送出 (保留原件)"], ["click", "處理紀錄 (衝突案)"], ["click", "返回佇列"], ["fill", "搜尋事件", "{return_event_id}"],
      ["click", "搜尋"], ["click", "開啟事件 {return_event_id}"], ["select", "選擇操作", "reopen"], ["fill", "操作原因", "uc05_supervisor_reopen"], ["click", "確認送出 (重新驗證並接案)"],
      ["click", "處理紀錄 (退件案)"]
    ],
    "http": [
      "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases/{conflict_decision_id} 200",
      "POST /api/v1/decision-cases/{conflict_decision_id}/actions 200", "GET /api/v1/decision-cases/{conflict_decision_id} 200",
      "GET /api/v1/decision-cases/{return_decision_id} 200", "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases 200",
      "POST /api/v1/decision-cases/{return_decision_id}/actions 200", "GET /api/v1/decision-cases/{return_decision_id} 200", "GET /api/v1/decision-cases 200"
    ],
    "checks": [
      ["retain_original_200", 200], ["retain_reload_200", 200], ["conflict_header_cleared_in_dom", "no 異 hash 隔離中", ["待接案", "!異 hash 隔離中"]],
      ["conflict_confirmed_original_in_dom", "已確認原件 (not 待研究主管核對)", ["已確認原件", "!待研究主管核對"]],
      ["conflict_timeline_reason_in_dom", "核對後保留原始事件 / uc05_supervisor_retain_original", ["核對後保留原始事件", "uc05_supervisor_retain_original"]],
      ["return_event_id_found", "non-null event_id", ["{return_event_id}"]], ["reopen_200", 200], ["reopen_reload_200", 200],
      ["reopened_state_in_dom", "待選研究 (not 已退回來源)", ["待選研究", "!已退回來源"]],
      ["reopen_timeline_reason_in_dom", "重新驗證並接案 / uc05_supervisor_reopen", ["重新驗證並接案", "uc05_supervisor_reopen"]]
    ]
  },
  "UC-06.normal": {
    "roles": ["analyst"],
    "ids": ["review_case_id", "report_id", "report_version_id", "version", "version_number", "report_content_sha256", "source_sha256"],
    "ui": [
      ["fill", "報告標題", "合成 UC-06 研究報告"], ["file_upload", "編修文件", "research-v1.md"], ["fill", "修改摘要"], ["fill", "對客訊號草案"], ["click", "上傳並建立新版本"], ["click", "訊號、版次與覆核證據"]
    ],
    "http": [
      "GET /api/v1/decision-cases 200", "GET /api/v1/review-cases/{review_case_id} 200", "GET /api/v1/review-cases/{review_case_id}/research-workbench 200",
      "POST /api/v1/review-cases/{review_case_id}/research-versions 201", "GET /api/v1/review-cases/{review_case_id}/research-workbench 200"
    ],
    "checks": [
      ["upload_v1_201", 201], ["source_sha256_visible_in_dom", "64-hex 來源 SHA-256 in DOM", ["{source_sha256}"]], ["v1_digest_visible_in_dom", "{report_content_sha256}"],
      ["v1_digest_differs_from_source_in_dom", "DOM 文件 SHA-256 !== DOM 來源 SHA-256", ["\"dom_source_sha256\":\"{source_sha256}\"", "\"dom_v1_sha256\":\"{report_content_sha256}\""]]
    ]
  },
  "UC-06.exception": {
    "roles": ["analyst-reviewer"],
    "ids": ["review_case_id", "stale_version_id", "stale_version_number", "stale_version", "stale_etag", "http_status"],
    "ui": [
      ["select", "覆核結果 (舊版分頁)", "approve"], ["click", "勾選 source_confirmed (舊版分頁)"], ["click", "勾選 figures_confirmed (舊版分頁)"], ["click", "勾選 risks_confirmed (舊版分頁)"],
      ["fill", "覆核原因 (舊版分頁)", "uc06_stale_etag_attempt"], ["click", "送出覆核 (舊版 ETag)"]
    ],
    "http": [
      "POST /api/v1/review-cases/{review_case_id}/research-versions/{stale_version_id}/review 412", "GET /api/v1/review-cases/{review_case_id}/research-workbench 200"
    ],
    "checks": [
      ["v1_id_available", "non-null v1 id", ["{stale_version_id}"]], ["stale_review_rejected_412", 412],
      ["stale_if_match_header_present", "quoted ETag (e.g. \"1\")", ["{stale_etag}"]], ["stale_notice_shown", "版次已更新", ["版次已更新"]]
    ]
  },
  "UC-06.return": {
    "roles": ["analyst-reviewer", "analyst"],
    "ids": [
      "review_case_id", "report_id", "v1_id", "v1_version", "v1_version_number", "v2_id", "v2_version", "v2_version_number", "v1_sha256", "v2_sha256", "return_note"
    ],
    "ui": [
      ["select", "覆核結果", "return"], ["fill", "覆核原因", "uc06_return_for_revision"], ["click", "送出覆核 (退回修訂)"], ["file_upload", "編修文件", "research-v2.md"],
      ["fill", "修改摘要", "依退修意見修訂 v2"], ["fill", "對客訊號草案", "合成修訂訊號 v2"], ["click", "上傳並建立新版本 (v2)"], ["click", "訊號、版次與覆核證據 (v2)"], ["select", "查看報告版本", "v1"],
      ["click", "訊號、版次與覆核證據 (v1)"]
    ],
    "http": [
      "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases 200", "GET /api/v1/review-cases/{review_case_id} 200",
      "GET /api/v1/review-cases/{review_case_id} 200", "GET /api/v1/review-cases/{review_case_id}/research-workbench 200",
      "GET /api/v1/review-cases/{review_case_id}/research-workbench 200", "POST /api/v1/review-cases/{review_case_id}/research-versions/{v1_id}/review 201",
      "GET /api/v1/decision-cases 200", "GET /api/v1/review-cases/{review_case_id} 200", "GET /api/v1/review-cases/{review_case_id}/research-workbench 200",
      "POST /api/v1/review-cases/{review_case_id}/research-versions 201", "GET /api/v1/review-cases/{review_case_id}/research-workbench 200",
      "GET /api/v1/review-cases/{review_case_id}/research-workbench 200"
    ],
    "checks": [
      ["v1_id_available", "non-null v1 id", ["{v1_id}"]], ["return_review_201", 201], ["upload_v2_201", 201],
      ["v2_digest_visible_and_differs_in_dom", "{v2_sha256}", ["{v2_sha256}"]], ["v1_workbench_get_200", 200],
      ["v1_state_changes_requested_in_dom", "v1 / 待補正", ["v1", "待補正"]],
      ["v1_return_reason_in_dom", "退回修訂 / uc06_return_for_revision", ["退回修訂", "uc06_return_for_revision"]], ["v1_sha256_in_dom", "{v1_sha256}", ["checked in v1 details"]]
    ]
  },
  "UC-07.exception": {
    "roles": ["compliance-reviewer", "analyst-reviewer"],
    "ids": ["signature_id", "version_id", "report_version", "report_version_number", "action_posts", "history_entries"],
    "ui": [
      ["click", "查詢分析師簽章原筆與安全恢復"], ["keyboard", "#recovery-signature-{signature_id}", "Enter"], ["click", "查詢原始結果"], ["keyboard", "返回佇列", "Enter"],
      ["keyboard", "#recovery-signature-{signature_id} (analyst-reviewer)", "Enter"], ["click", "恢復歷史"]
    ],
    "http": [
      "GET /api/v1/report-versions/{version_id} 200", "GET /api/v1/operations/recovery 200", "GET /api/v1/operations/recovery/{signature_id} 200",
      "POST /api/v1/operations/recovery/{signature_id}/actions 404", "GET /api/v1/operations/recovery 200", "GET /api/v1/operations/recovery 200",
      "GET /api/v1/report-versions/{version_id} 404", "GET /api/v1/operations/recovery/{signature_id} 200"
    ],
    "checks": [
      ["x6_initial_version_200", 200], ["x6_sign_disabled", true], ["x6_original_id_matches", "{signature_id}"],
      ["x6_timeout_observed", "查詢服務暫時無法使用...", ["查詢服務暫時無法使用 · "]], ["x6_no_receipt", "未取得"], ["x6_single_lookup_post", 1], ["x6_action_revoked_404", 404],
      ["x6_alert_not_found", "找不到原業務物件", ["找不到原業務物件"]], ["x6_no_row_residual", 0], ["x6_no_facts_residual", 0], ["x6_no_actions_residual", 0],
      ["x6_revisit_version_404", 404], ["x6_denied_banner", true, ["checked"]], ["x6_history_preserved", 1]
    ]
  },
  "UC-07.recovered": {
    "roles": ["analyst-reviewer"],
    "ids": [
      "report_version_id", "version", "version_number", "signature_id", "signed_file_sha256", "bundle_manifest_sha256", "state", "ui_unrendered_fields_checked_via_api"
    ],
    "ui": [["click", "查看所有報告版本"]],
    "http": ["GET /api/v1/report-versions/{report_version_id} 200", "GET /api/v1/reports/<uuid> 200", "GET /api/v1/reports/<uuid>/versions 200"],
    "checks": [
      ["report_version_get_200", 200], ["sign_page_version_in_dom", "{report_version_id}（v2）"], ["sign_page_bundle_sha256_in_dom", "{bundle_manifest_sha256}"],
      ["sign_page_content_sha256_in_dom", "b2b3f5c9e63a68b8f1339597376b267d7383a6581ad50a98c307382f9bc5181c"], ["api_only_signature_id_matches", "{signature_id}"],
      ["api_only_signed_file_sha256_matches", "{signed_file_sha256}"], ["api_only_state_signed", "signed"], ["target_version_row_unique", 1],
      ["target_version_row_aria_current", "step"], ["target_version_row_signed_in_dom", "v2 / 目前階段：signed", ["v2", "目前階段：signed"]],
      ["target_version_row_hash_prefix_in_dom", "b2b3f5c9e63a", ["b2b3f5c9e63a"]]
    ]
  },
  "UC-08.entry": {
    "roles": ["service-agent", "delivery-operator"],
    "ids": [
      "publication_id", "publication_version", "report_version_id", "signature_id", "audience_snapshot_id", "snapshot_sha256", "rule_version", "delivery_id",
      "delivery_version", "customer_id", "entitlement_id", "entitlement_version", "ui_unrendered_fields_checked_via_api"
    ],
    "ui": [["fill", "會員 ID", "{customer_id}"], ["click", "查看原始回執與對帳", "{delivery_id}"]],
    "http": ["GET /api/v1/publications 200", "GET /api/v1/publications/{publication_id} 200", "GET /api/v1/deliveries 200"],
    "checks": [
      ["publication_detail_200", 200], ["pub_state_in_dom", "published"], ["pub_recipient_count_in_dom", 1], ["pub_report_version_in_dom", "{report_version_id}"],
      ["api_only_pub_signature_matches", "{signature_id}"], ["api_only_pub_audience_snapshot_matches", "{audience_snapshot_id}"],
      ["api_only_pub_snapshot_sha256_matches", "{snapshot_sha256}"], ["api_only_pub_rule_version_present", "non-empty rule_version", ["{rule_version}"]],
      ["deliveries_get_200", 200], ["delivery_present_in_api", "{delivery_id}"], ["filtered_deliveries_count_one", "共 1 筆", ["共 1 筆"]],
      ["delivery_publication_in_dom", "{publication_id}"], ["delivery_customer_in_dom", "{customer_id}"], ["delivery_id_in_dom", "{delivery_id}"],
      ["delivery_entitlement_in_dom", "{entitlement_id}"], ["delivery_entitlement_version_in_dom", "non-empty entitlement_version", ["{entitlement_version}"]],
      ["publication_delivery_snapshot_match", true, ["\"allMatched\":true", "!false"]]
    ]
  },
  "UC-08.normal": {
    "roles": ["delivery-operator"],
    "ids": ["model_delivery_id", "model_delivery_version", "model_state", "private_delivery_id", "private_delivery_version", "private_state"],
    "ui": [["click", "查看原始回執與對帳", "{model_delivery_id}"], ["click", "查看原始回執與對帳", "{private_delivery_id}"]],
    "http": ["GET /api/v1/deliveries 200", "GET /api/v1/deliveries 200"],
    "checks": [
      ["model_deliveries_200", 200], ["model_item_present", "{model_delivery_id}"], ["model_delivered_not_read_in_dom", "已送達且未讀", [" 交付 {model_delivery_id} ", " 已送達 "]],
      ["model_read_at_unprovided", "未提供 or 不支援", ["未提供"]], ["model_header_delivered", "delivered / member-a", ["目前狀態：delivered・", " · 交付 {model_delivery_id} "]],
      ["private_deliveries_200", 200], ["private_item_present", "{private_delivery_id}"],
      ["private_accepted_not_delivered_in_dom", "供應商已受理 / delivered_at 未提供", [" 交付 {private_delivery_id} ", " 供應商已受理 ", "!已送達"]],
      ["private_header_accepted_distinct", "accepted / member-b distinct from model", ["目前狀態：accepted・", " · 交付 {private_delivery_id} "]]
    ]
  },
  "UC-08.exception": {
    "roles": ["delivery-operator"],
    "ids": ["delivery_id", "delivery_version", "delivery_state", "redrive_disabled"],
    "ui": [["click", "查看原始回執與對帳", "{delivery_id}"]],
    "http": ["GET /api/v1/deliveries 200"],
    "checks": [
      ["unknown_deliveries_200", 200], ["unknown_item_present", "{delivery_id}"],
      ["unknown_state_and_no_resend_warning", "unknown / 結果未明，僅查詢原交付，不重送。", ["unknown", "結果未明，僅查詢原交付，不重送。"]], ["redrive_button_disabled_for_unknown", true]
    ]
  },
  "UC-08.return": {
    "roles": ["delivery-operator"],
    "ids": [
      "delivery_id", "delivery_version_before", "delivery_version_after", "delivery_version", "state_before", "state_after", "provider_message_ref",
      "reconciliation_http_status"
    ],
    "ui": [["fill", "對帳原因", "uc08_reconcile_original"], ["click", "查詢供應商並對帳", "{delivery_id}"]],
    "http": ["GET /api/v1/deliveries 200", "POST /api/v1/deliveries/{delivery_id}/reconciliation 202", "GET /api/v1/deliveries 200"],
    "checks": [
      ["recoverable_deliveries_200", 200], ["recoverable_initial_unknown", "unknown"], ["reconciliation_post_202", "200/202", null],
      ["delivery_id_preserved_in_dom", "{delivery_id}", ["{delivery_id}"]],
      ["provider_ref_reconciled_in_dom", "synthetic-original-message", ["synthetic-original-message"]],
      ["reconciled_state_not_unknown", "not unknown", ["目前狀態：{state_after}・", " · 交付 {delivery_id} ", "!目前狀態：unknown"]], ["delivery_version_incremented", "> 6", null]
    ]
  },
  "UC-09.entry": {
    "roles": ["member-portfolio-advisor"],
    "ids": ["contract_id", "workspace_version", "status", "entitlement_id", "entitlement_valid_until_in_dom"],
    "ui": [["click", "開啟親帶契約 {contract_id}"]],
    "http": ["GET /api/v1/member-portfolio-workspaces 200", "GET /api/v1/member-portfolio-workspaces/{contract_id} 200"],
    "checks": [
      ["workspaces_list_200", 200], ["workspace_detail_200", 200], ["advisor_workspace_active_in_dom", "專屬投組可使用"],
      ["advisor_contract_heading_in_dom", "{contract_id}", ["{contract_id}"]],
      ["advisor_entitlement_expiry_visible", "visible 親帶權益效期 with timestamp", ["親帶權益效期 {entitlement_valid_until_in_dom}"]]
    ]
  },
  "UC-09.normal": {
    "roles": ["member-portfolio-supervisor"],
    "ids": ["contract_id", "workspace_version", "authorization_version", "member_portfolio_ref", "agent_ref", "advisor_id"],
    "ui": [["click", "開啟親帶契約 {contract_id}"]],
    "http": ["GET /api/v1/member-portfolio-workspaces 200", "GET /api/v1/member-portfolio-workspaces/{contract_id} 200"],
    "checks": [
      ["workspaces_list_200", 200], ["workspace_detail_200", 200], ["auth_scope_analysis_in_dom", "專屬投組分析", ["專屬投組分析"]], ["auth_version_in_dom", ">= 1", null],
      ["portfolio_ref_matches_in_dom", "{member_portfolio_ref}"], ["agent_ref_present_in_dom", "non-empty agent_ref", ["{agent_ref}"]],
      ["status_active_in_dom", "專屬投組可使用"]
    ]
  },
  "UC-09.exception": {
    "roles": ["member-a"],
    "ids": ["denied_contract_id", "member_a_application_id", "member_a_application_version", "member_a_workspaces_count"],
    "ui": [["keyboard", "跳到主要內容", "Enter"]],
    "http": [
      "GET /api/v1/member-portfolio-workspaces/withdrawable-authorizations 200", "GET /api/v1/member-portfolio-workspaces 200",
      "GET /api/v1/subscriptions/applications/{member_a_application_id} 200"
    ],
    "checks": [
      ["member_a_workspaces_200", 200], ["private_contract_absent_for_member_a", 0],
      ["member_a_empty_workspace_text", "目前沒有可檢視的親帶契約。 / 目前沒有可撤回的資料授權。", ["目前沒有可檢視的親帶契約。", "目前沒有可撤回的資料授權。"]], ["member_a_upgrade_200", 200]
    ]
  },
  "UC-09.return": {
    "roles": ["member-b", "member-portfolio-advisor", "member-portfolio-supervisor"],
    "ids": [
      "contract_id", "workspace_version", "supervisor_workspace_version", "authorization_version", "status_after_withdrawal", "member_self_view_retained_portfolio_ref",
      "member_self_view_note", "advisor_contract_button_count", "supervisor_binding_fields_count"
    ],
    "ui": [
      ["click", "撤回這筆授權", "{contract_id}"], ["click", "確認撤回資料授權", "{contract_id}"], ["click", "開啟親帶契約 {contract_id}"], ["click", "開啟親帶契約 {contract_id}"]
    ],
    "http": [
      "GET /api/v1/member-portfolio-workspaces/withdrawable-authorizations 200", "GET /api/v1/member-portfolio-workspaces 200",
      "POST /api/v1/member-portfolio-workspaces/{contract_id}/authorization 200", "GET /api/v1/member-portfolio-workspaces/withdrawable-authorizations 200",
      "GET /api/v1/member-portfolio-workspaces/withdrawable-authorizations 200", "GET /api/v1/member-portfolio-workspaces 200",
      "GET /api/v1/member-portfolio-workspaces 200", "GET /api/v1/member-portfolio-workspaces 200", "GET /api/v1/member-portfolio-workspaces 200",
      "GET /api/v1/member-portfolio-workspaces/{contract_id} 200", "GET /api/v1/member-portfolio-workspaces/{contract_id} 200"
    ],
    "checks": [
      ["member_b_workspaces_200", 200], ["withdraw_auth_post_200", 200], ["workspaces_list_200", 200], ["workspace_detail_200", 200],
      ["workspace_requires_reauth_in_dom", "待會員確認資料用途"], ["no_active_auth_scope_in_dom", "尚無有效用途授權"],
      ["member_self_view_retains_historical_portfolio", "{member_self_view_retained_portfolio_ref}"], ["advisor_list_200_after_revocation", 200],
      ["advisor_contract_hidden_after_revocation", 0], ["workspaces_list_200", 200], ["workspace_detail_200", 200], ["supervisor_status_requires_reauth", "待會員確認資料用途"],
      ["supervisor_binding_unavailable_in_dom", "目前沒有可使用的來源與 Agent 關聯。 (0 binding fields)", ["目前沒有可使用的來源與 Agent 關聯。", "\"binding_fields_count\":0"]]
    ]
  },
  "UC-09.recovered": {
    "roles": ["member-portfolio-supervisor", "member-b"],
    "ids": ["contract_id", "supervisor_workspace_version", "member_workspace_version", "authorization_history_count", "latest_history_entry"],
    "ui": [["click", "開啟親帶契約 {contract_id}"], ["click", "開啟親帶契約 {contract_id}"], ["click", "授權履歷"]],
    "http": [
      "GET /api/v1/member-portfolio-workspaces 200", "GET /api/v1/member-portfolio-workspaces 200", "GET /api/v1/member-portfolio-workspaces/{contract_id} 200",
      "GET /api/v1/member-portfolio-workspaces/{contract_id} 200", "GET /api/v1/member-portfolio-workspaces/withdrawable-authorizations 200"
    ],
    "checks": [
      ["workspaces_list_200", 200], ["workspace_detail_200", 200], ["supervisor_sees_revoked_status", "待會員確認資料用途"],
      ["supervisor_source_binding_unavailable", "目前沒有可使用的來源與 Agent 關聯。", ["目前沒有可使用的來源與 Agent 關聯。"]], ["workspaces_list_200", 200], ["workspace_detail_200", 200],
      ["auth_history_has_grant_and_revocation", ">= 2 entries with latest 撤回 and prior 分析", ["[\"{latest_history_entry}\"", "・撤回\"", "・分析與回報\"]"]]
    ]
  },
  "UC-10.entry": {
    "roles": ["analyst"],
    "ids": ["decision_case_id", "decision_version", "event_id", "member_portfolio_ref"],
    "ui": [["fill", "搜尋事件", "{event_id}"], ["click", "搜尋"], ["click", "開啟事件 {event_id}"]],
    "http": [
      "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases 200", "GET /api/v1/decision-cases/{decision_case_id} 200"
    ],
    "checks": [["private_decision_200", 200], ["event_and_portfolio_in_dom", "{event_id} / {member_portfolio_ref}", ["{event_id}", "{member_portfolio_ref}"]]]
  },
  "UC-10.normal": {
    "roles": ["delivery-operator"],
    "ids": ["publication_id", "delivery_id", "delivery_version", "sole_customer_id", "excluded_customer_id", "entitlement_version"],
    "ui": [["click", "查看原始回執與對帳", "{delivery_id}"]],
    "http": ["GET /api/v1/deliveries 200"],
    "checks": [
      ["private_pub_deliveries_200", 200], ["single_exclusive_recipient_count", "共 1 筆", ["共 1 筆"]], ["single_row_in_table", 1],
      ["member_b_present_and_member_a_excluded", "<id8> (no <id8>)", ["{publication_id} 交付 {delivery_id} "]], ["exclusive_recipient_is_member_b", "{sole_customer_id}"],
      ["exclusive_delivery_matches", "{delivery_id}"]
    ]
  },
  "UC-10.exception": {
    "roles": ["member-a"],
    "ids": ["blocked_contract_id", "blocked_decision_id", "member_a_application_version"],
    "ui": [["keyboard", "跳到主要內容", "Enter"]],
    "http": [
      "GET /api/v1/member-portfolio-workspaces/withdrawable-authorizations 200", "GET /api/v1/member-portfolio-workspaces 200",
      "GET /api/v1/subscriptions/applications/<uuid> 200"
    ],
    "checks": [["member_a_workspaces_200", 200], ["member_a_cannot_see_private_contract", 0], ["member_a_cannot_report_adoption", 0]]
  },
  "UC-10.return": {
    "roles": ["member-portfolio-supervisor"],
    "ids": ["contract_id", "workspace_version", "rejected_source_snapshot_id", "retained_portfolio_ref", "http_status"],
    "ui": [
      ["click", "開啟親帶契約 {contract_id}"], ["fill", "已驗證來源快照 ID", "{rejected_source_snapshot_id}"], ["fill", "指派顧問 ID", "633175c8-2ba7-5d54-ac72-2989a984b7f5"],
      ["click", "儲存來源與 Agent 關聯"]
    ],
    "http": [
      "GET /api/v1/member-portfolio-workspaces 200", "GET /api/v1/member-portfolio-workspaces/{contract_id} 200",
      "POST /api/v1/member-portfolio-workspaces/{contract_id}/portfolio 404", "GET /api/v1/member-portfolio-workspaces/{contract_id} 200"
    ],
    "checks": [
      ["workspaces_list_200", 200], ["workspace_detail_200", 200], ["missing_source_rejected_404", 404],
      ["missing_source_error_visible", "找不到屬於本會員的已驗證資料來源", ["找不到屬於本會員的已驗證資料來源"]], ["existing_portfolio_binding_unchanged", "{retained_portfolio_ref}"]
    ]
  },
  "UC-11.entry": {
    "roles": ["sales-supervisor"],
    "ids": ["sources_checked", "distinct_conditions", "s01_rule_version", "s01_rule_revision", "rules"],
    "ui": [["click", "來源頁籤 S02"], ["click", "來源頁籤 S03"], ["click", "來源頁籤 S04"], ["click", "來源頁籤 S05"], ["click", "來源頁籤 S06"], ["click", "來源頁籤 S07"]],
    "http": [
      "GET /api/v1/crm/sources/S01 200", "GET /api/v1/crm/worklists 200", "GET /api/v1/crm/sources/S02 200", "GET /api/v1/crm/sources/S03 200",
      "GET /api/v1/crm/sources/S04 200", "GET /api/v1/crm/sources/S05 200", "GET /api/v1/crm/sources/S06 200", "GET /api/v1/crm/sources/S07 200"
    ],
    "checks": [
      ["s01_get_200", 200], ["positive_control_supervisor_sees_generate_button", 1], ["S01_rule_active_in_dom", "v1 / 生效中", ["v1", "生效中"]], ["S02_get_200", 200],
      ["S02_rule_active_in_dom", "v1 / 生效中", ["v1", "生效中"]], ["S03_get_200", 200], ["S03_rule_active_in_dom", "v1 / 生效中", ["v1", "生效中"]], ["S04_get_200", 200],
      ["S04_rule_active_in_dom", "v1 / 生效中", ["v1", "生效中"]], ["S05_get_200", 200], ["S05_rule_active_in_dom", "v1 / 生效中", ["v1", "生效中"]], ["S06_get_200", 200],
      ["S06_rule_active_in_dom", "v1 / 生效中", ["v1", "生效中"]], ["S07_get_200", 200], ["S07_rule_active_in_dom", "v1 / 生效中", ["v1", "生效中"]],
      ["seven_sources_distinct_rules", 7]
    ]
  },
  "UC-11.normal": {
    "roles": ["sales"],
    "ids": ["source", "opportunity_id", "opportunity_version", "rule_number", "sales_visible_count", "total_s01_assigned"],
    "ui": [["click", "來源頁籤 S01"], ["click", "開啟指派商機 {opportunity_id}"]],
    "http": [
      "GET /api/v1/crm/sources/S07 200", "GET /api/v1/crm/worklists 200", "GET /api/v1/crm/sources/S01 200",
      "GET /api/v1/crm/opportunities/{opportunity_id}/source-case 200"
    ],
    "checks": [
      ["sales_s01_get_200", 200], ["sales_cannot_generate", 0], ["sales_has_own_opportunities", ">= 1", null], ["sales_sees_subset_not_all", "< 6", null],
      ["opp_case_get_200", 200], ["opp_owner_present_in_dom", "assigned owner", ["3c4e11d4-71ff-5c5f-be11-d4133354d779"]],
      ["opp_consent_and_condition_in_dom", "non-empty", ["\"cond\":\"新客有效留資・", "\"consent\":\"行銷聯絡・"]]
    ]
  },
  "UC-11.exception": {
    "roles": ["sales-supervisor"],
    "ids": ["source", "rule_number", "rule_version", "rule_revision", "suppressed_signal_id", "suppressed_reason"],
    "ui": [["click", "來源頁籤 S02"]],
    "http": ["GET /api/v1/crm/sources/S01 200", "GET /api/v1/crm/worklists 200", "GET /api/v1/crm/sources/S02 200"],
    "checks": [
      ["s02_loaded_200", 200], ["duplicate_suppressed_no_link", "suppressed without opportunity link", ["已有未結商機，抑制重複", "\"dupLinksCount\":0"]],
      ["positive_control_assigned_rows_have_links", ">= 1", null]
    ]
  },
  "UC-11.recovered": {
    "roles": ["sales", "sales-supervisor"],
    "ids": ["opportunity_id", "opportunity_version", "opportunity_version_before", "opportunity_version_after", "rule_number", "outcome"],
    "ui": [["select", "聯絡結果", "contacted"], ["fill", "下一步", "uc11_follow_up"], ["click", "記錄結果", "{opportunity_id}"]],
    "http": [
      "GET /api/v1/crm/opportunities/{opportunity_id}/source-case 200", "POST /api/v1/crm/opportunities/{opportunity_id}/source-case 200",
      "GET /api/v1/crm/opportunities/{opportunity_id}/source-case 200", "GET /api/v1/crm/opportunities/{opportunity_id}/source-case 200"
    ],
    "checks": [
      ["opp_before_get_200", 200], ["record_outcome_200", 200], ["sup_verify_opp_200", 200],
      ["outcome_points_to_original_opp_in_dom", "成功聯絡 / uc11_follow_up", ["成功聯絡", "uc11_follow_up"]], ["opp_version_incremented", "> 1", null]
    ]
  },
  "UC-12.exception": {
    "roles": ["sales-supervisor"],
    "ids": ["source", "rule_number", "rule_version", "sample", "denominator"],
    "ui": [["click", "來源頁籤 S02"], ["click", "來源頁籤 S01"]],
    "http": [
      "GET /api/v1/crm/sources/S01/cohorts 200", "GET /api/v1/crm/sources/S01/cohorts 200", "GET /api/v1/crm/funnel-metrics 200", "GET /api/v1/analytics/metrics 200",
      "GET /api/v1/crm/sources/S02/cohorts 200"
    ],
    "checks": [["s01_cohorts_200", 200], ["insufficient_sample_not_zero_percent", "樣本不足 / 不可計算 (not 0%)", ["・樣本不足（至少 ", "・不可計算", "!0%"]]]
  },
  "UC-12.return": {
    "roles": ["sales-supervisor", "sales-supervisor-2"],
    "ids": ["source", "rule_version", "returned_rule_number", "returned_rule_revision", "returned_rule_status", "simulated_sample", "active_rule_preserved"],
    "ui": [["click", "建立下一版草稿"], ["fill", "生效時間（台北）", "2027-02-01T09:00"], ["click", "儲存草稿 v2"], ["click", "模擬 v2"], ["click", "退回 v2"]],
    "http": [
      "GET /api/v1/crm/sources/S01 200", "GET /api/v1/crm/worklists 200", "POST /api/v1/crm/sources/S01/rules 200", "GET /api/v1/crm/sources/S01 200",
      "POST /api/v1/crm/sources/S01/rules 200", "GET /api/v1/crm/sources/S01 200", "GET /api/v1/crm/sources/S01 200", "GET /api/v1/crm/worklists 200",
      "POST /api/v1/crm/sources/S01/rules 200", "GET /api/v1/crm/sources/S01 200"
    ],
    "checks": [
      ["crm_S01_get_200", 200], ["draft_v2_200", "200/201", null], ["draft_v2_number", 2], ["simulate_v2_200", 200], ["sup2_s01_200", 200], ["return_v2_200", 200],
      ["v1_remains_active_in_dom", "生效中", ["生效中"]]
    ]
  },
  "UC-12.recovered": {
    "roles": ["sales-supervisor", "sales-supervisor-2"],
    "ids": [
      "source", "rule_version", "historical_rule_version", "approved_rule_number", "approved_rule_revision", "approved_rule_status", "historical_cohort_rule_number",
      "historical_cohort_cards"
    ],
    "ui": [["click", "建立下一版草稿"], ["fill", "生效時間（台北）", "2027-03-01T09:00"], ["click", "儲存草稿 v3"], ["click", "模擬 v3"], ["click", "核准生效排程 v3"]],
    "http": [
      "GET /api/v1/crm/sources/S01 200", "GET /api/v1/crm/worklists 200", "POST /api/v1/crm/sources/S01/rules 200", "GET /api/v1/crm/sources/S01 200",
      "POST /api/v1/crm/sources/S01/rules 200", "GET /api/v1/crm/sources/S01 200", "GET /api/v1/crm/sources/S01 200", "GET /api/v1/crm/worklists 200",
      "POST /api/v1/crm/sources/S01/rules 200", "GET /api/v1/crm/sources/S01 200", "GET /api/v1/crm/sources/S01/cohorts 200", "GET /api/v1/crm/funnel-metrics 200",
      "GET /api/v1/analytics/metrics 200"
    ],
    "checks": [
      ["crm_S01_get_200", 200], ["draft_v3_200", "200/201", null], ["draft_v3_number", 3], ["simulate_v3_200", 200], ["sup2_s01_200", 200], ["approve_v3_200", 200],
      ["funnel_get_200", 200],
      ["history_retains_v1_in_dom", "all historical cohort cards remain v1", ["\"ruleVersion\":\"v1\"", "!\"ruleVersion\":\"v2\"", "!\"ruleVersion\":\"v3\""]]
    ]
  },
  "UC-13.entry": {
    "roles": ["sales", "contract-operator"],
    "ids": ["plans_count", "available_plans", "expected_rbac_denied_queue_http_status", "upgrade_contract_id", "contract_version"],
    "ui": [["keyboard", "跳到主要內容", "Enter"]],
    "http": [
      "GET /api/v1/applications 403", "GET /api/v1/subscriptions/plans 200", "GET /api/v1/contracts/{upgrade_contract_id} 200",
      "GET /api/v1/customers/<uuid>/entitlements 200"
    ],
    "checks": [
      ["plans_get_200", 200], ["fixed_prices_and_capacity_visible", "TWD / 月", ["TWD", "月"]], ["capacity_visible", "容量", ["容量"]], ["sales_has_no_checkout_buttons", 0]
    ]
  },
  "UC-13.normal": {
    "roles": ["member-a"],
    "ids": ["matching_version", "evaluation_version", "one_model_total", "two_model_total"],
    "ui": [["click", "選擇模型訊號訂閱"], ["click", "勾選模型 1"], ["click", "勾選模型 2"]],
    "http": ["GET /api/v1/subscriptions/plans 200", "GET /api/v1/member/portfolio-matching 200"],
    "checks": [
      ["matching_get_200", 200], ["one_model_price_1200", "已選 1 個模型 / 1200.00 TWD", ["已選 1 個模型", "1200.00 TWD"]],
      ["two_models_price_2400", "已選 2 個模型 / 2400.00 TWD", ["已選 2 個模型", "2400.00 TWD"]]
    ]
  },
  "UC-13.exception": {
    "roles": ["member-a"],
    "ids": ["matching_version", "evaluation_version", "form_controls_checked", "editable_price_inputs", "note"],
    "ui": [["click", "選擇模型訊號訂閱"]],
    "http": ["GET /api/v1/subscriptions/plans 200", "GET /api/v1/member/portfolio-matching 200"],
    "checks": [["no_custom_price_input_in_dom", 0, ["[]"]]]
  },
  "UC-13.return": {
    "roles": ["member-a", "contract-operator"],
    "ids": ["rejected_application_id", "rejected_application_version", "original_contract_id", "original_contract_version", "original_contract_state"],
    "ui": [["click", "重新查詢", "{rejected_application_id}"]],
    "http": [
      "GET /api/v1/subscriptions/applications/{rejected_application_id} 200", "GET /api/v1/subscriptions/applications/{rejected_application_id} 200",
      "GET /api/v1/contracts/{original_contract_id} 200", "GET /api/v1/customers/<uuid>/entitlements 200"
    ],
    "checks": [
      ["rejected_app_200", 200], ["rejected_company_acceptance_in_dom", "拒絕 / 已拒絕", ["拒絕"]], ["orig_contract_200", 200],
      ["orig_contract_still_effective_in_dom", "effective"]
    ]
  },
  "UC-13.recovered": {
    "roles": ["sales", "contract-operator"],
    "ids": ["upgrade_contract_id", "contract_version", "expected_entitlement_count", "active_entitlement_rows", "entitlements_in_dom"],
    "ui": [["keyboard", "跳到主要內容", "Enter"]],
    "http": [
      "GET /api/v1/applications 403", "GET /api/v1/subscriptions/plans 200", "GET /api/v1/contracts/{upgrade_contract_id} 200",
      "GET /api/v1/customers/<uuid>/entitlements 200"
    ],
    "checks": [
      ["sales_plans_200", 200], ["upgrade_contract_200", 200], ["upgrade_contract_effective_in_dom", "effective"],
      ["entitlements_all_active_in_dom", "2 model_signal_subscription rows all active", ["[{\"service_code\":\"model_signal_subscription\",\"state\":\"active\"},{\"service_code\":\"model_signal_subscription\",\"state\":\"active\"}]"]]
    ]
  },
  "UC-14.entry": {
    "roles": ["service-agent"],
    "ids": ["case_id", "case_version", "added_channel"],
    "ui": [["select", "沿用本案的通路", "line"], ["fill", "對客摘要", "uc14_cross_channel_check"], ["click", "附加於原案件", "{case_id}"], ["click", "案件歷程"]],
    "http": [
      "GET /api/v1/service-cases/{case_id} 200", "GET /api/v1/service-cases/{case_id}/interactions 200", "GET /api/v1/service-cases/{case_id}/responses 200",
      "GET /api/v1/service-cases/{case_id}/fulfillments 200", "POST /api/v1/service-cases/{case_id}/interactions 201", "GET /api/v1/service-cases/{case_id} 200",
      "GET /api/v1/service-cases/{case_id} 200", "GET /api/v1/service-cases/{case_id}/interactions 200", "GET /api/v1/service-cases/{case_id}/interactions 200",
      "GET /api/v1/service-cases/{case_id}/responses 200", "GET /api/v1/service-cases/{case_id}/responses 200", "GET /api/v1/service-cases/{case_id}/fulfillments 200"
    ],
    "checks": [
      ["support_case_200", 200], ["add_interaction_201", "200/201", null],
      ["cross_channel_interaction_in_timeline", "line / uc14_cross_channel_check", ["line", "uc14_cross_channel_check"]]
    ]
  },
  "UC-14.normal": {
    "roles": ["service-agent"],
    "ids": ["case_id", "case_version", "draft_id"],
    "ui": [["click", "顧問服務"]],
    "http": [
      "GET /api/v1/service-cases 200", "GET /api/v1/service-cases 200", "GET /api/v1/service-cases/{case_id} 200", "GET /api/v1/service-cases/{case_id}/interactions 200",
      "GET /api/v1/service-cases/{case_id}/responses 200", "GET /api/v1/service-cases/{case_id}/fulfillments 200"
    ],
    "checks": [
      ["support_queue_200", 200], ["advisory_queue_200", 200], ["advisory_queue_active", "true"], ["support_case_200", 200],
      ["draft_visible_in_dom", "{draft_id}", ["{draft_id}"]]
    ]
  },
  "UC-14.exception": {
    "roles": ["service-agent", "analyst-signer", "service-supervisor"],
    "ids": [
      "advisory_case_id", "case_version", "fulfill_button_count", "assign_button_count", "positive_control_analyst_fulfill_count",
      "positive_control_supervisor_assign_count"
    ],
    "ui": [["click", "返回佇列"]],
    "http": [
      "GET /api/v1/service-cases/{advisory_case_id} 200", "GET /api/v1/service-cases/{advisory_case_id} 200", "GET /api/v1/service-cases/{advisory_case_id} 200",
      "GET /api/v1/service-cases/{advisory_case_id}/interactions 200", "GET /api/v1/service-cases/{advisory_case_id}/interactions 200",
      "GET /api/v1/service-cases/{advisory_case_id}/interactions 200", "GET /api/v1/service-cases/{advisory_case_id}/responses 200",
      "GET /api/v1/service-cases/{advisory_case_id}/responses 200", "GET /api/v1/service-cases/{advisory_case_id}/responses 200",
      "GET /api/v1/service-cases/{advisory_case_id}/fulfillments 200", "GET /api/v1/service-cases/{advisory_case_id}/fulfillments 200",
      "GET /api/v1/service-cases/{advisory_case_id}/fulfillments 200"
    ],
    "checks": [
      ["service_case_200_read_only", 200], ["unqualified_cannot_fulfill_or_take_analysis", "0 / 0", ["0", "0"]], ["positive_control_analyst_get_200", 200],
      ["positive_control_analyst_sees_fulfill_button", 1], ["positive_control_supervisor_get_200", 200], ["positive_control_supervisor_sees_assign_button", 1]
    ]
  },
  "UC-14.return": {
    "roles": ["service-supervisor", "service-agent"],
    "ids": [
      "complaint_id", "case_version", "case_version_before", "case_version_after", "assigned_handler_id", "assigned_handler_label", "original_agent_check_status",
      "work_tab_record_resolve_count", "history_tab_resolve_disabled", "history_tab_resolve_title", "positive_control_case_id", "positive_control_allowed"
    ],
    "ui": [
      ["select", "佇列承辦人", "法遵審查員"], ["click", "核對並指派", "{complaint_id}"], ["click", "案件歷程", "{positive_control_case_id}"], ["click", "案件歷程", "{complaint_id}"]
    ],
    "http": [
      "GET /api/v1/service-cases/{complaint_id} 200", "GET /api/v1/service-cases/{complaint_id}/interactions 200",
      "GET /api/v1/service-cases/{complaint_id}/responses 200", "GET /api/v1/service-cases/{complaint_id}/fulfillments 200",
      "POST /api/v1/service-cases/{complaint_id}/assignment 200", "GET /api/v1/service-cases/{complaint_id} 200",
      "GET /api/v1/service-cases/{positive_control_case_id} 200", "GET /api/v1/service-cases/{positive_control_case_id} 200",
      "GET /api/v1/service-cases/{complaint_id} 200", "GET /api/v1/service-cases/{complaint_id} 200", "GET /api/v1/service-cases/{complaint_id}/interactions 200",
      "GET /api/v1/service-cases/{positive_control_case_id}/interactions 200", "GET /api/v1/service-cases/{positive_control_case_id}/interactions 200",
      "GET /api/v1/service-cases/{complaint_id}/interactions 200", "GET /api/v1/service-cases/{complaint_id}/interactions 200",
      "GET /api/v1/service-cases/{complaint_id}/responses 200", "GET /api/v1/service-cases/{positive_control_case_id}/responses 200",
      "GET /api/v1/service-cases/{positive_control_case_id}/responses 200", "GET /api/v1/service-cases/{complaint_id}/responses 200",
      "GET /api/v1/service-cases/{complaint_id}/responses 200", "GET /api/v1/service-cases/{complaint_id}/fulfillments 200",
      "GET /api/v1/service-cases/{positive_control_case_id}/fulfillments 200", "GET /api/v1/service-cases/{complaint_id}/fulfillments 200"
    ],
    "checks": [
      ["complaint_get_200", 200], ["eligible_handlers_present", ">= 1", null], ["assign_complaint_200", 200], ["positive_control_support_get_200", 200],
      ["positive_control_service_agent_can_resolve_support_case", {"workTabHasRecordResolve": true, "historyTabResolveEnabled": true}, ["\"allowed\":true", "\"disabled\":false"]],
      ["service_agent_complaint_get_200", 200],
      ["service_agent_cannot_resolve_complaint", {"workTabNoRecordResolve": true, "historyTabResolveDisabled": true, "title": "目前角色或狀態不允許結案"}, ["\"blocked\":true", "\"disabled\":true", "\"title\":\"{history_tab_resolve_title}\""]]
    ]
  },
  "UC-14.recovered": {
    "roles": ["analyst-signer"],
    "ids": ["case_id", "case_version", "contract_service_id", "report_version_id", "minutes_spent"],
    "ui": [["click", "案件歷程"], ["click", "處理與履約"]],
    "http": [
      "GET /api/v1/service-cases/{case_id} 200", "GET /api/v1/service-cases/{case_id} 200", "GET /api/v1/service-cases/{case_id} 200",
      "GET /api/v1/service-cases/{case_id}/interactions 200", "GET /api/v1/service-cases/{case_id}/interactions 200",
      "GET /api/v1/service-cases/{case_id}/interactions 200", "GET /api/v1/service-cases/{case_id}/responses 200", "GET /api/v1/service-cases/{case_id}/responses 200",
      "GET /api/v1/service-cases/{case_id}/responses 200", "GET /api/v1/service-cases/{case_id}/fulfillments 200", "GET /api/v1/service-cases/{case_id}/fulfillments 200"
    ],
    "checks": [
      ["std_case_200", 200], ["fulfillment_35_minutes_in_dom", "35 分鐘", ["35 分鐘"]],
      ["fulfillment_contract_service_in_dom", "{contract_service_id}", ["{contract_service_id}"]],
      ["fulfillment_report_version_in_dom", "{report_version_id}", ["{report_version_id}"]]
    ]
  }
};

const ID_FORMS = { "<uuid>": "[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", "<sha>": "[0-9a-f]{64}", "<id8>": "[0-9a-f]{8}" };
const fillIds = (template, ids) => template.replace(/\{(\w+)\}/g, (_, key) => String(ids[key]));
function matchesTemplate(template, value, ids) {
  if (typeof template !== "string") return sameJson(value, template);
  const source = template.split(/(<(?:uuid|sha|id8)>)/)
    .map(part => ID_FORMS[part] ?? fillIds(part, ids).replace(/[\\^$.*+?()[\]{}|]/g, "\\$&")).join("");
  return typeof value === "string" && new RegExp(`^${source}$`).test(value);
}
function observedMatches({ expected, actual }, observed, ids) {
  if (observed === undefined) return sameJson(actual, expected);
  if (observed === null) {
    if (!/^\d+$/.test(String(actual))) return false;
    const bound = /^(>=|>|<) ?(\d+)$/.exec(expected);
    if (!bound) return expected.split("/").includes(String(actual));
    const difference = Number(actual) - Number(bound[2]);
    return bound[1] === "<" ? difference < 0 : bound[1] === ">" ? difference > 0 : difference >= 0;
  }
  const text = typeof actual === "string" ? actual : JSON.stringify(actual);
  return observed.every(part => (part.startsWith("!") ? !text.includes(fillIds(part.slice(1), ids)) : text.includes(fillIds(part, ids))));
}

/** A status change alone never makes an item pass: its own steps, requests and observed values have to be on record. */
function validatePassedOperation(item) {
  const { id, original_ids: ids } = item;
  if (dev10Operation(id, ids ?? {})) return [];
  const operation = Object.hasOwn(PASSED_OPERATIONS, id) ? PASSED_OPERATIONS[id] : null;
  if (!operation) return [`${id}: cannot pass at M=${EXPECTED_PRODUCT_SHA.slice(0, 8)}, no recorded operation completes it`];
  const missing = operation.ids.filter(key => ids?.[key] == null);
  if (missing.length) return [`${id}: missing original IDs ${missing.join(", ")}`];
  const errors = [];
  if (!sameJson(item.roles_used, operation.roles)) errors.push(`${id}: roles do not match the required operation`);
  const steps = item.ui_interactions ?? [];
  if (steps.length !== operation.ui.length || !operation.ui.every(([type, target, detail], i) => steps[i]?.type === type
    && matchesTemplate(target, steps[i].target, ids) && matchesTemplate(detail ?? null, steps[i].detail ?? null, ids))) {
    errors.push(`${id}: UI steps do not match the required operation`);
  }
  const bySegment = (rows, isWrite) => rows.reduce((all, row) => {
    if (isWrite(row)) all.push([row], []);
    else all.at(-1).push(row);
    return all;
  }, [[]]);
  const required = bySegment(operation.http, line => !line.startsWith("GET "));
  const recorded = bySegment((item.http_responses ?? []).map(r => `${r?.method} ${r?.path} ${r?.status}`), line => !line.startsWith("GET "));
  if (required.length !== recorded.length || !required.every((lines, i) => lines.every(line => {
    const found = recorded[i].findIndex(row => matchesTemplate(line, row, ids));
    return found >= 0 && recorded[i].splice(found, 1);
  }))) {
    errors.push(`${id}: requests do not match the required operation`);
  }
  const checks = item.assertions ?? [];
  if (checks.length !== operation.checks.length || !operation.checks.every(([name], i) => matchesTemplate(name, checks[i]?.check, ids))) {
    errors.push(`${id}: assertions do not match the required operation`);
  } else {
    for (const [i, [name, expected, observed]] of operation.checks.entries()) {
      if (!matchesTemplate(expected, checks[i].expected, ids) || !observedMatches(checks[i], observed, ids)) {
        errors.push(`${id}: ${name} observed another value`);
      }
    }
  }
  return errors;
}

const cohortKey = row => JSON.stringify(["offer", "rule_number", "month", "segment", "campaign", "maturity_days"].map(key => row?.[key]));
const cohortCard = row => ({
  offer: row.offer, ruleVersion: `v${row.rule_number}`, month: row.month,
  segment: row.segment, campaign: row.campaign, maturityDays: row.maturity_days,
});
const cohortText = row => ({
  heading: `${row.offer}・v${row.rule_number}・${row.month}`,
  meta: `${row.segment}／${row.campaign}・${row.maturity_days} 天觀察期`,
});
const cohortCell = row =>
  `${row.sample}／${row.denominator}${row.sample < row.minimum_sample ? `・樣本不足（至少 ${row.minimum_sample}）` : ""}`;

/** Compare a DEV-10 item, or its control read, with the responses its own page visits received. */
function dev10ReadbackErrors(item) {
  const { id, original_ids: ids } = item;
  const errors = [];
  const seen = Object.fromEntries((item.assertions ?? []).map(a => [a?.check, a?.actual]));
  const same = (label, actual, expected) => {
    if (!sameJson(actual, expected)) errors.push(`${id}: ${label} does not match the response read for this item`);
  };
  const read = (path, method = "GET") => (item.http_responses ?? [])
    .filter(r => r?.method === method && r.path === `/api/v1${path}` && r.status >= 200 && r.status < 300)
    .map(r => r.response_body ?? {});
  const fields = (row, expected) => Object.fromEntries(Object.keys(expected).map(key => [key, row?.[key]]));
  const matches = (label, row, expected) => same(label, fields(row, expected), expected);

  if (id === "UC-01.entry" || id === "UC-01.recovered") {
    const receipt = {
      id: ids.registration_id, customer_id: ids.customer_id, state: "attachment_unreadable",
      event_version: ids.event_version, answers_version: ids.answers_version, answer_sha256: ids.answer_sha256,
    };
    const [registration] = read(`/legendflow/registrations/${ids.registration_id}`);
    matches("registration receipt", registration, receipt);
    if (id === "UC-01.entry") {
      same("attachment_unreadable_and_sha256", [seen.attachment_unreadable_and_sha256],
        (registration?.attachments ?? []).filter(row => row.sha256 === ids.attachment_sha256)
          .map(row => `${row.attachment_version} ${row.media_type} ${row.state} ${row.sha256}`));
    } else {
      const { state, id: registrationId, ...answers } = receipt;
      same("replay_exchange", ids.replay_exchange, {
        request: { event_id: ids.replay_event_id, registration_id: registrationId, ...answers },
        status: ids.replay_status,
        response: receipt,
      });
      same("replay_event_id", ids.replay_event_id, dev10EventId("uc01-replay", ids.registration_id, ids.event_version));
    }
  } else if (id === "UC-02.exception") {
    matches("quarantined listing", (read("/catalog/portfolios").at(-1)?.items ?? []).find(row => row.id === ids.catalog_id), {
      snapshot_version: ids.snapshot_version, listing_state: "quarantined", published_listing_version: null,
    });
  } else if (id === "UC-02.normal" || id === "UC-02.recovered") {
    const v = ids.snapshot_version;
    // An earlier approved snapshot stays listed until this one is approved. A pause withdraws both.
    const prior = ids.prior_approved_snapshot_version ?? null;
    const states = [["pending_research", prior], ["pending_compliance", prior], ["approved", v], ["paused", null]]
      .slice(0, id === "UC-02.normal" ? 3 : 4);
    same("review responses", read(`/catalog/portfolios/${ids.catalog_id}/reviews`, "POST")
      .map(row => [row.id, row.snapshot_version, row.listing_state, row.published_listing_version, row.version]),
    states.map(([state, published], i) => [ids.catalog_id, v, state, published, ids.version - states.length + 1 + i]));
    if (id === "UC-02.recovered") {
      same("member catalogue", read("/member/catalog/portfolios")
        .map(page => (page.items ?? []).filter(row => row.portfolio_ref === ids.portfolio_ref).map(row => row.id)),
      [ids.member_visible_before_approve, ids.member_visible_after_approve, ids.member_visible_after_pause]);
    }
  } else if (id === "UC-04.normal" || id === "UC-04.exception") {
    const [progress] = read(`/subscriptions/applications/${ids.application_id}`);
    matches("application", progress, {
      application_id: ids.application_id, application_version: ids.application_version,
      evaluation_version: ids.evaluation_version, contract_id: ids.contract_id,
    });
    if (id === "UC-04.exception") {
      same("LegendFlow state", progress?.legendflow, { state: ids.legendflow_state, receipt: ids.receipt_ref });
    } else {
      const { customer_signature: signature, payment, entitlement, legendflow, fixed_total: total } = progress ?? {};
      matches("application links", progress, {
        package_version_id: ids.package_version_id, preceding_contract_id: ids.preceding_contract_id,
        checks: { kyc: "passed", suitability: "passed", business_clearance: "passed" },
        company_acceptance: "accepted", contract_state: "effective",
      });
      same("signature", [signature?.state, signature?.id], ["verified", ids.signature_id]);
      same("payment", payment, { state: "confirmed", id: ids.payment_id });
      same("entitlement", entitlement, { state: "active", active_ids: ids.entitlements });
      same("LegendFlow receipt", [legendflow?.state, legendflow?.receipt?.application_id], ["acknowledged", ids.application_id]);
      const shown = {
        "申辦狀態": "已承接", "方案成交總額": `${total?.amount} ${total?.currency}`, "客簽": `已驗證 ${signature?.at}`,
        KYC: "通過", "適合度": "通過", "AML 業務准入": "通過", "公司承接": "已承接",
        "契約生效": `已生效 ${progress?.effective_at}`, "財會收款": `已確認 ${payment?.id}`,
        "訊號權益": `已開通 ${(entitlement?.active_ids ?? []).join("、")}`,
        "LegendFlow 同步": `已收到合成回執 ${legendflow?.receipt?.receipt_ref} · ${legendflow?.receipt?.received_at}`,
        "原契約": ids.preceding_contract_id,
      };
      same("acceptance_effective_entitlement_separate", seen.acceptance_effective_entitlement_separate, shown);
      same("signature_verified", seen.signature_verified, shown["客簽"]);
      same("fixed_total_matches", seen.fixed_total_matches, shown["方案成交總額"]);
    }
  } else if (id === "UC-07.entry") {
    const [version] = read(`/report-versions/${ids.report_version_id}`);
    matches("report version", version, {
      id: ids.report_version_id, report_id: ids.report_id, version: ids.version, version_number: ids.version_number, state: "signed",
      signature_id: ids.signature_id, bundle_manifest_sha256: ids.bundle_manifest_sha256, report_content_sha256: ids.report_content_sha256,
    });
    same("decision_event_matches", seen.decision_event_matches, `${version?.decision_scope?.event_id} · ${version?.decision_scope?.event_sha256}`);
  } else if (id === "UC-07.normal") {
    const publication = {
      id: ids.publication_id, report_version_id: ids.report_version_id, signature_id: ids.signature_id,
      audience_snapshot_id: ids.audience_snapshot_id, version: ids.publication_version, state: "published",
    };
    const [detail] = read(`/publications/${ids.publication_id}`);
    matches("publication", detail, publication);
    same("publication audience", String(seen.publication_state_and_audience).match(/受眾人數：(\d+)/)?.[1], String(detail?.recipient_count));
    const [version] = read(`/report-versions/${ids.report_version_id}`);
    matches("report version", version, {
      id: ids.report_version_id, version: ids.report_version, version_number: ids.report_version_number,
      state: "signed", signature_id: ids.signature_id,
    });
    same("sign_content_hash_matches", seen.sign_content_hash_matches, version?.report_content_sha256);
    same("sign_bundle_hash_matches", seen.sign_bundle_hash_matches, version?.bundle_manifest_sha256);
    const rows = (read("/deliveries")[0]?.items ?? []).filter(row => row.publication_id === ids.publication_id);
    same("delivery", rows.map(row => [row.id, row.customer_id, row.version, row.state]),
      [[ids.delivery_id, ids.customer_id, ids.delivery_version, "delivered"]]);
  } else if (id === "UC-07.return") {
    matches("failed report version", read(`/report-versions/${ids.report_version_id}`)[0], {
      id: ids.report_version_id, version: ids.version, version_number: ids.version_number, state: "ready_to_sign", signature_id: null,
    });
    const publications = read("/publications")[0]?.items ?? [];
    same("publications of the failed version", publications.filter(row => row.report_version_id === ids.report_version_id), []);
    const control = publications.filter(row => row.report_version_id === ids.model_report_version_id);
    same("signed control", control.map(row => [row.signature_id, row.state]), [[ids.model_signature_id, "published"]]);
    if (!String(seen.signed_control_visible).startsWith(`${control[0]?.id} 簽署與受眾快照 報告版本 ${ids.model_report_version_id} `
      + `簽署 ${ids.model_signature_id} 快照 ${control[0]?.audience_snapshot_id} `)) {
      errors.push("UC-07.return: signed_control_visible is not the publication read for the control version");
    }
    same("callback_exchange", ids.callback_exchange, {
      request: {
        event_id: ids.callback_event_id, signature_request_id: ids.signature_request_id,
        report_version_id: ids.report_version_id, verification_result: ids.callback_status,
      },
      status: 202,
      response: { status: ids.callback_receipt_status, event_id: ids.callback_event_id, receipt_id: ids.callback_receipt_id },
    });
    same("callback_event_id", ids.callback_event_id, dev10EventId("uc07-failed-callback", ids.signature_request_id));
  } else if (id === "UC-12.entry" || id === "UC-12.normal") {
    const [before, after] = read("/crm/sources/S01/cohorts").map(body => body.cohorts ?? []);
    same("source", [...read("/crm/sources/S01/cohorts"), ...read("/crm/sources/S02/cohorts")].map(body => body.source), ["S01", "S01", "S02"]);
    if (id === "UC-12.entry") {
      same("before_cohorts", ids.before_cohorts, before?.map(cohortCard));
      same("after_cohorts", ids.after_cohorts, after?.map(cohortCard));
      same("s01_cohort_cards_parsed_before", seen.s01_cohort_cards_parsed_before, before?.map(cohortText));
      return errors;
    }
    const key = cohortKey({ ...ids.mature_cohort, rule_number: ids.rule_number, maturity_days: ids.observation_window_days });
    for (const [side, rows, shown] of [
      ["before", before, seen.s01_mature_cohort_visible_before_roundtrip],
      ["after", after, {
        ...fields(seen.s01_rule_and_window_visible_after_roundtrip, { heading: 0, meta: 0 }),
        cell: seen.s01_mature_denominator_visible_after_roundtrip?.cell,
      }],
    ]) {
      const found = (rows ?? []).filter(row => cohortKey(row) === key);
      if (found.length !== 1) {
        errors.push(`UC-12.normal: the ${side} response has no single matching mature cohort`);
        continue;
      }
      const [row] = found;
      matches(`${side} cohort`, { ...row, opportunity_ids: [...(row.opportunity_ids ?? [])].sort() }, {
        sample: ids.mature_sample, denominator: ids.mature_denominator, assigned: ids.mature_assigned,
        immature: ids.mature_immature, minimum_sample: ids.minimum_sample,
        opportunity_ids: [...(ids.mature_opportunity_ids ?? [])].sort(),
      });
      same(`${side} screen`, shown, { ...cohortText(row), cell: cohortCell(row) });
    }
    same("cohort counts", [ids.cohorts_count, ids.mature_cohorts_count, ids.comparisons_count], [
      after?.length, after?.filter(row => row.denominator > 0).length, read("/crm/sources/S01/cohorts")[1]?.comparisons?.length,
    ]);
  } else if (id === "UC-12.exception") {
    const row = read("/crm/sources/S01/cohorts")[0]?.cohorts?.[0];
    matches("first cohort", row, { rule_number: ids.rule_number, sample: ids.sample, denominator: ids.denominator, success_rate: ids.success_rate });
    if (!row || !String(seen.insufficient_sample_not_zero_percent).startsWith(`來源整體 ${row.assigned}（${row.immature} 未成熟） ${cohortCell(row)} `)) {
      errors.push("UC-12.exception: insufficient_sample_not_zero_percent does not show the first cohort");
    }
  } else if (id === "UC-03.exception") {
    const matching = customer => read(`/customers/${customer}/portfolio-matching`);
    const [current, historical] = matching(ids.customer_id);
    const [denied] = matching(ids.no_match_customer_id);
    matches("current assessment", read(`/suitability-assessments/${ids.assessment_ref}`)[0], { id: ids.assessment_ref, customer_id: ids.customer_id });
    matches("current matching", current, { evaluation_version: ids.current_evaluation_version, assessment_ref: ids.assessment_ref });
    if (!(current?.candidates ?? []).some(row => sameJson(fields(row, { market: 0, state: 0, reason: 0 }),
      { market: "US", state: "excluded", reason: "market_restricted" }))) {
      errors.push("UC-03.exception: the current matching response has no market-restricted US candidate");
    }
    matches("historical matching", historical, {
      state: "no_match", reason: ids.historical_no_match_reason, evaluation_version: ids.historical_no_match_evaluation_version, candidates: [],
    });
    matches("denied assessment", read(`/suitability-assessments/${ids.no_match_assessment_ref}`)[0], {
      id: ids.no_match_assessment_ref, customer_id: ids.no_match_customer_id, application_id: ids.no_match_application_id, state: "not_suitable",
    });
    matches("denied matching", denied, {
      state: ids.current_no_match_state, reason: "suitability_denied", stale: false, assessment_ref: ids.no_match_assessment_ref,
      evaluation_version: ids.no_match_evaluation_version, evaluated_at: ids.no_match_evaluated_at,
      rule_version: ids.rule_version, version: ids.version, candidates: [],
    });
    matches("member matching", read("/member/portfolio-matching")[0], {
      state: "no_match", evaluation_version: ids.no_match_evaluation_version, evaluated_at: ids.no_match_evaluated_at,
      rule_version: ids.rule_version, version: ids.version, declined: false, handoff_id: null, candidates: [],
    });
  }
  return errors;
}

/** A passed `*_200` style check must have observed the status in its own name. */
function statusAssertionErrors(id, assertions) {
  return (assertions ?? []).flatMap(a => {
    const suffix = /_([1-5]\d\d)$/.exec(String(a?.check));
    if (!suffix) return [];
    const allowed = typeof a.expected === "string" && /^\d{3}(?:\/\d{3})*$/.test(a.expected)
      ? a.expected.split("/").map(Number) : [a.expected];
    return Number.isInteger(a.actual) && allowed.includes(a.actual) && allowed.includes(Number(suffix[1]))
      ? [] : [`${id}: ${a.check} observed ${JSON.stringify(a.actual)}`];
  });
}

const DEV10_PORTFOLIO_REF = "pantheon-model-portfolio-dev10";
// Passed DEV-10 items and the items that read the same records on their own page visits.
const DEV10_CONTROLS = {
  "UC-01.recovered": ["UC-01.entry"],
  "UC-02.recovered": ["UC-02.exception", "UC-02.normal"],
  "UC-04.exception": ["UC-04.normal"],
  "UC-07.return": ["UC-07.entry", "UC-07.normal"],
  "UC-12.normal": ["UC-12.entry", "UC-12.exception"],
};

export function validateDev10Controls(items) {
  const errors = [];
  const byId = new Map(items.map(item => [item?.id, item]));
  for (const [id, controlIds] of Object.entries(DEV10_CONTROLS)) {
    const item = byId.get(id);
    const controls = controlIds.map(c => byId.get(c)).filter(Boolean);
    // Partial scopes and prerequisites are accounted for separately.
    if (item?.status !== "passed" || controls.length !== controlIds.length) continue;
    const blocked = controls.filter(c => c.status !== "passed");
    if (blocked.length) {
      errors.push(...blocked.map(c => `${id}: cannot pass while control ${c.id} is ${c.status}`));
      continue;
    }
    const ids = item.original_ids ?? {};
    const seen = controls.map(c => c.original_ids ?? {});
    const same = (key, expected) => {
      if (expected == null || ids[key] !== expected) errors.push(`${id}: ${key} does not match ${controlIds.join(", ")}`);
    };
    if (id === "UC-01.recovered") {
      for (const key of ["registration_id", "customer_id", "answers_version", "answer_sha256", "event_version"]) same(key, seen[0][key]);
      const header = findPassingAssertion(controls[0].assertions, "state_and_version_visible");
      if (header?.actual !== `附件無法讀取 · 來源版次 ${ids.event_version}`) {
        errors.push("UC-01.recovered: replayed receipt state and version do not match the UC-01.entry screen");
      }
    } else if (id === "UC-02.recovered") {
      same("catalog_id_v1", seen[0].catalog_id);
      same("catalog_id_v2", seen[1].catalog_id);
    } else if (id === "UC-04.exception") {
      for (const key of ["application_id", "contract_id"]) {
        if (seen[0][key] == null || ids[key] === seen[0][key]) {
          errors.push(`UC-04.exception: ${key} must differ from the synchronised application in UC-04.normal`);
        }
      }
    } else if (id === "UC-07.return") {
      same("model_report_version_id", seen[0].report_version_id);
      same("model_report_version_id", seen[1].report_version_id);
      same("model_signature_id", seen[0].signature_id);
      same("model_signature_id", seen[1].signature_id);
      for (const [check, key] of [["sign_content_hash_matches", "report_content_sha256"], ["sign_bundle_hash_matches", "bundle_manifest_sha256"]]) {
        if (findPassingAssertion(controls[1].assertions, check)?.actual !== seen[0][key]) {
          errors.push(`UC-07.return: ${check} in UC-07.normal is not the version UC-07.entry read`);
        }
      }
      const exc = byId.get("UC-07.exception")?.original_ids;
      if (exc && (ids.model_report_version_id === exc.version_id || ids.model_signature_id === exc.signature_id)) {
        errors.push("UC-07.return: model control cannot be borrowed from UC-07.exception");
      }
    } else {
      const cards = Array.isArray(seen[0].after_cohorts) ? seen[0].after_cohorts : null;
      same("cohorts_count", cards?.length);
      const mature = { ...ids.mature_cohort, ruleVersion: ids.rule_version, maturityDays: ids.observation_window_days };
      const matches = (cards ?? []).filter(card =>
        card && Object.keys(card).length === Object.keys(mature).length
        && Object.entries(mature).every(([key, value]) => card[key] === value));
      if (matches.length !== 1) errors.push("UC-12.normal: mature_cohort is not one of the UC-12.entry cohort cards");
      // Each item reads the same synthetic cohort on its own page visit.
      const key = cohortKey({ ...ids.mature_cohort, rule_number: ids.rule_number, maturity_days: ids.observation_window_days });
      const cohorts = [item, ...controls].map(row => (row.http_responses ?? [])
        .filter(r => r?.path === "/api/v1/crm/sources/S01/cohorts")
        .map(r => (r.response_body?.cohorts ?? []).filter(cohort => cohortKey(cohort) === key))).flat();
      if (cohorts.length < 6 || cohorts.some(found => found.length !== 1 || !sameJson(found, cohorts[0]))) {
        errors.push("UC-12.normal: UC-12.entry and UC-12.exception read another sample for the same cohort");
      }
    }
  }
  return errors;
}

export function validateDev10PassedItem(item) {
  if (!item || item.status !== "passed") return [];
  const errors = [...validateDev10Operation(item), ...validatePassedOperation(item), ...dev10ReadbackErrors(item)];
  const ids = item.original_ids || {};
  const resps = Array.isArray(item.http_responses) ? item.http_responses : [];
  const assertions = Array.isArray(item.assertions) ? item.assertions : [];

  if (item.id === "UC-01.entry") {
    const attach = findPassingAssertion(assertions, "attachment_unreadable_and_sha256");
    if (!attach || !String(attach.actual).endsWith(`unreadable ${ids.attachment_sha256}`)) {
      errors.push("UC-01.entry: attachment_unreadable_and_sha256 must match attachment_sha256");
    }
  } else if (item.id === "UC-01.recovered") {
    if (!isUuid(ids.registration_id)) errors.push("UC-01.recovered: registration_id must be a valid UUID");
    if (!isUuid(ids.customer_id) || !isUuid(ids.before_customer_id) || ids.before_customer_id !== ids.after_customer_id || ids.before_customer_id !== ids.customer_id) {
      errors.push("UC-01.recovered: before_customer_id must equal after_customer_id and customer_id (UUID)");
    }
    const validAnsVer = nonEmptyString(ids.answers_version) || isPositiveInt(ids.answers_version);
    if (!validAnsVer) errors.push("UC-01.recovered: answers_version must be non-empty string or positive int");
    if (!nonEmptyString(ids.answer_sha256) || !/^[0-9a-f]{64}$/.test(ids.answer_sha256)) {
      errors.push("UC-01.recovered: answer_sha256 must be 64-hex");
    }
    if (![200, 202].includes(ids.replay_status)) errors.push("UC-01.recovered: replay_status must be 200 or 202");
    // The seeded receipt; UC-01.entry reads the same state as 附件無法讀取.
    if (ids.replay_outcome !== "attachment_unreadable") errors.push("UC-01.recovered: replay_outcome must keep the original receipt state");
    if (!isUuid(ids.replay_event_id)) errors.push("UC-01.recovered: replay_event_id must be a valid UUID");
    if (new Set([ids.registration_id, ids.customer_id, ids.replay_event_id]).size !== 3) {
      errors.push("UC-01.recovered: registration_id, customer_id and replay_event_id must be distinct");
    }
    if (!isPositiveInt(ids.event_version)) errors.push("UC-01.recovered: event_version must be positive int");
  } else if (item.id === "UC-02.normal") {
    const reviews = resps.filter(r => r?.method === "POST" && r?.path === `/api/v1/catalog/portfolios/${ids.catalog_id}/reviews`);
    const steps = ["product_verified", "research_verified", "compliance_approved"];
    const reasons = ["uc02_product_verified", "uc02_research_verified", "uc02_compliance_approved"];
    if (
      reviews.length !== steps.length
      || reviews.some((r, step) => r.request_body?.action !== steps[step]
        || r.if_match !== `"${ids.version - 3 + step}"`
        || r.request_body?.reason_code !== reasons[step]
        || !nonEmptyString(r.request_body?.evidence_ref))
    ) {
      errors.push("UC-02.normal: reviews must verify and approve in order with evidence_ref");
    }
  } else if (item.id === "UC-02.recovered") {
    const idList = [ids.catalog_id, ids.catalog_id_v1, ids.catalog_id_v2, ids.prior_approved_catalog_id];
    if (!idList.every(nonEmptyString) || new Set(idList).size !== 4) {
      errors.push("UC-02.recovered: catalog IDs (v1, v2, prior_approved, candidate) must be distinct non-empty strings");
    }
    if (ids.portfolio_ref !== DEV10_PORTFOLIO_REF) errors.push("UC-02.recovered: portfolio_ref must be the DEV-10 fixture lineage");
    if (!Number.isInteger(ids.snapshot_version) || ids.snapshot_version < 3) {
      errors.push("UC-02.recovered: snapshot_version must be >= 3");
    }
    if (ids.prior_approved_snapshot_version !== ids.snapshot_version - 1) {
      errors.push("UC-02.recovered: invalid prior_approved_snapshot_version");
    }
    if (ids.approved_published_listing_version !== ids.snapshot_version) {
      errors.push("UC-02.recovered: approved_published_listing_version must equal snapshot_version");
    }
    if (!Object.hasOwn(ids, "paused_published_listing_version") || ids.paused_published_listing_version !== null) {
      errors.push("UC-02.recovered: paused_published_listing_version must be null");
    }
    for (const [key, visible] of [
      ["member_visible_before_approve", [ids.prior_approved_catalog_id]],
      ["member_visible_after_approve", [ids.catalog_id]],
      ["member_visible_after_pause", []],
    ]) {
      if (!sameJson(ids[key], visible)) errors.push(`UC-02.recovered: ${key} must be ${JSON.stringify(visible)}`);
    }
    if (!isPositiveInt(ids.version)) errors.push("UC-02.recovered: version must be positive int");
    const reviews = resps.filter(r => r?.method === "POST" && r?.path === `/api/v1/catalog/portfolios/${ids.catalog_id}/reviews`);
    const steps = ["product_verified", "research_verified", "compliance_approved", "pause"];
    if (
      reviews.length !== steps.length
      || reviews.some((r, step) => r.request_body?.action !== steps[step] || r.if_match !== `"${ids.version - 4 + step}"`
        || r.request_body?.reason_code !== `uc02_dev10_${["product", "research", "approved", "paused"][step]}`
        || !nonEmptyString(r.request_body?.evidence_ref))
    ) {
      errors.push("UC-02.recovered: reviews must verify, approve and pause the candidate in order with evidence_ref");
    }
    const pAssert = findPassingAssertion(assertions, "v3_paused_no_rollback");
    const rowText = typeof pAssert?.actual?.rowText === "string" ? pAssert.actual.rowText : "";
    if (!pAssert || !Array.isArray(pAssert.actual?.reasons) || pAssert.actual.reasons.length !== 0
      || !rowText.includes(` 快照 v${ids.snapshot_version} `) || !rowText.endsWith(" 已暫停 尚未上架")) {
      errors.push("UC-02.recovered: v3_paused_no_rollback actual missing paused/unpublished DOM proof");
    }
  } else if (item.id === "UC-03.exception") {
    for (const key of ["customer_id", "assessment_ref", "no_match_customer_id", "no_match_application_id", "no_match_assessment_ref"]) {
      if (!isUuid(ids[key])) errors.push(`UC-03.exception: ${key} must be a valid UUID`);
    }
    if (
      ids.customer_id === ids.no_match_customer_id || ids.assessment_ref === ids.no_match_assessment_ref
      || !["current_evaluation_version", "historical_no_match_evaluation_version", "no_match_evaluation_version", "version"]
        .every(key => isPositiveInt(ids[key]))
      || ids.historical_no_match_evaluation_version >= ids.current_evaluation_version
      || ids.current_no_match_state !== "no_match"
      || !["historical_no_match_candidates_count", "historical_no_match_dom_rows", "current_no_match_dom_rows"].every(key => ids[key] === 0)
      || !nonEmptyString(ids.rule_version) || !nonEmptyString(ids.no_match_evaluated_at)
      || !nonEmptyString(ids.historical_no_match_reason_label)
      || ids.member_key !== NO_MATCH_MEMBER_KEY
    ) {
      errors.push("UC-03.exception: current, historical and member no-match readbacks are incomplete");
    }
    const extras = (item.screenshots?.extra ?? []).map(shot => shot?.file);
    if (!sameJson(extras, UC03_EXTRA_SHOTS)) errors.push(`UC-03.exception: requires ${UC03_EXTRA_SHOTS.join(" and ")}`);
  } else if (item.id === "UC-04.exception") {
    if (!isUuid(ids.application_id)) errors.push("UC-04.exception: application_id must be a valid UUID");
    if (!isUuid(ids.contract_id)) errors.push("UC-04.exception: contract_id must be a valid UUID");
    if (ids.application_id === ids.contract_id) errors.push("UC-04.exception: contract_id must differ from application_id");
    if (!isPositiveInt(ids.application_version)) errors.push("UC-04.exception: application_version must be positive int");
    if (!isPositiveInt(ids.evaluation_version)) errors.push("UC-04.exception: evaluation_version must be positive int");
    if (ids.legendflow_state !== "unknown") errors.push("UC-04.exception: legendflow_state must be 'unknown'");
    if (!Object.hasOwn(ids, "receipt_ref") || ids.receipt_ref !== null) {
      errors.push("UC-04.exception: receipt_ref must be explicitly null while delayed");
    }
  } else if (item.id === "UC-07.return") {
    const sixKeys = [
      "report_version_id", "signature_request_id", "model_report_version_id",
      "model_signature_id", "callback_receipt_id", "callback_event_id",
    ];
    for (const key of sixKeys) {
      if (!isUuid(ids[key])) errors.push(`UC-07.return: ${key} must be a valid UUID`);
    }
    if (new Set(sixKeys.map(key => ids[key])).size !== 6) {
      errors.push("UC-07.return: report version, signature request, control version/signature, callback receipt and event IDs must all be distinct");
    }
    if (ids.callback_status !== "failed") errors.push("UC-07.return: callback_status must be 'failed'");
    if (ids.callback_receipt_status !== "accepted") errors.push("UC-07.return: callback_receipt_status must be 'accepted'");
    if (ids.callback_audit_reason !== "provider_verification_failed") {
      errors.push("UC-07.return: callback_audit_reason must be 'provider_verification_failed'");
    }
    if (ids.publications_for_version !== 0) errors.push("UC-07.return: publications_for_version must be 0");
    if (!isPositiveInt(ids.version)) errors.push("UC-07.return: version must be positive int");
    if (!isPositiveInt(ids.version_number)) errors.push("UC-07.return: version_number must be positive int");
    const ctrl = findPassingAssertion(assertions, "signed_control_visible");
    const ctrlTxt = String(ctrl?.actual ?? "");
    if (!ctrl || !ctrlTxt.includes(` 報告版本 ${ids.model_report_version_id} 簽署 ${ids.model_signature_id} `)
      || ctrlTxt.includes(ids.report_version_id)) {
      errors.push("UC-07.return: signed_control_visible missing control version/signature");
    }
  } else if (item.id === "UC-12.entry") {
    const cond = findPassingAssertion(assertions, "s01_cohort_conditions_unchanged_after_roundtrip");
    if (!cond || !sameJson(cond.actual?.diffs, []) || !sameJson(cond.actual?.after, ids.after_cohorts)) {
      errors.push("UC-12.entry: s01_cohort_conditions_unchanged_after_roundtrip must have empty diffs matching after_cohorts");
    }
  } else if (item.id === "UC-12.normal") {
    if (ids.source !== "S01") errors.push("UC-12.normal: source must be S01");
    if (!isPositiveInt(ids.rule_number)) errors.push("UC-12.normal: rule_number must be positive int");
    if (!nonEmptyString(ids.rule_version)) {
      errors.push("UC-12.normal: missing rule_version");
    } else if (isPositiveInt(ids.rule_number) && ids.rule_version !== `v${ids.rule_number}`) {
      errors.push(`UC-12.normal: rule_version must equal v${ids.rule_number}, got ${ids.rule_version}`);
    }
    if (!isPositiveInt(ids.cohorts_count)) errors.push("UC-12.normal: cohorts_count must be positive int");
    if (!Number.isInteger(ids.comparisons_count) || ids.comparisons_count < 0) errors.push("UC-12.normal: comparisons_count must be a non-negative int");
    if (!isPositiveInt(ids.mature_cohorts_count)) errors.push("UC-12.normal: mature_cohorts_count must be >= 1");
    if (!isPositiveInt(ids.mature_denominator)) errors.push("UC-12.normal: mature_denominator must be >= 1");
    if (!isPositiveInt(ids.observation_window_days)) errors.push("UC-12.normal: observation_window_days must be >= 1");
    if (!isPositiveInt(ids.mature_sample) || ids.mature_sample !== ids.mature_denominator) {
      errors.push("UC-12.normal: mature_sample must equal mature_denominator (>= 1)");
    }
    if (!isPositiveInt(ids.mature_assigned) || !Number.isInteger(ids.mature_immature) || ids.mature_immature < 0
      || ids.mature_assigned !== ids.mature_sample + ids.mature_immature) {
      errors.push("UC-12.normal: mature_assigned must equal mature_sample + mature_immature");
    }
    if (!isPositiveInt(ids.minimum_sample)) {
      errors.push("UC-12.normal: minimum_sample must be positive int");
    }
    if (!isUniqueUuidList(ids.mature_opportunity_ids, ids.mature_assigned)) {
      errors.push("UC-12.normal: mature_opportunity_ids must contain mature_assigned unique UUIDs");
    }
    const denomAssertion = findPassingAssertion(assertions, "s01_mature_denominator_visible_after_roundtrip");
    const denom = denomAssertion?.actual;
    const cell = SAMPLE_CELL_RE.exec(String(denom?.cell));
    const expectsInsufficient = isPositiveInt(ids.minimum_sample) && ids.mature_sample < ids.minimum_sample;
    const cellSuffixOk = cell && (expectsInsufficient
      ? cell[3] !== undefined && Number(cell[3]) === ids.minimum_sample
      : cell[3] === undefined);
    if (
      !denomAssertion
      || !sameJson(denomAssertion.expected, { sample: ids.mature_sample, denominator: ids.mature_denominator })
      || ids.mature_cohorts_count > ids.cohorts_count
      || denom?.sample !== ids.mature_sample
      || denom?.denominator !== ids.mature_denominator
      || !cell
      || Number(cell[1]) !== ids.mature_sample
      || Number(cell[2]) !== ids.mature_denominator
      || !cellSuffixOk
    ) {
      errors.push("UC-12.normal: mature sample and denominator must match expected, actual and visible cohort cell exactly");
    }
    const cohort = ids.mature_cohort ?? {};
    const rwAssertion = findPassingAssertion(assertions, "s01_rule_and_window_visible_after_roundtrip");
    if (
      !rwAssertion
      || !sameJson(rwAssertion.expected, { rule_version: ids.rule_version, observation_window_days: ids.observation_window_days })
      || !["offer", "month", "segment", "campaign"].every(key => nonEmptyString(cohort[key]))
      || !sameJson(rwAssertion.actual, {
        rule_version: ids.rule_version,
        observation_window_days: ids.observation_window_days,
        heading: `${cohort.offer}・${ids.rule_version}・${cohort.month}`,
        meta: `${cohort.segment}／${cohort.campaign}・${ids.observation_window_days} 天觀察期`,
      })
    ) {
      errors.push("UC-12.normal: mature_cohort must match expected, actual and visible cohort rule, window and heading");
    }
  }
  return errors;
}

const UC03_EXTRA_SHOTS = ["historical-no-match", "current-no-match"].map(name => `UC-03.exception-${name}.png`);

export function validateItemRecord(item, expectedIds, images) {
  const errors = [];
  if (!item || typeof item !== "object") return ["item must be an object"];
  if (!nonEmptyString(item.id) || !expectedIds.has(item.id)) {
    errors.push(`unexpected or missing item id: ${String(item.id)}`);
    return errors;
  }
  const id = item.id;
  if (!VALID_STATUSES.has(item.status)) {
    errors.push(`${id}: invalid status ${String(item.status)}`);
  }
  for (const field of ["frame", "role", "action", "expected", "start_ref"]) {
    if (!nonEmptyString(item[field])) errors.push(`${id}: missing ${field}`);
  }
  const matrix = loadManualMatrix();
  const matrixEntry = Object.hasOwn(matrix, id) ? matrix[id] : null;
  if (!matrixEntry) {
    errors.push(`${id}: missing entry in manual_matrix.json`);
  } else {
    for (const field of ["frame", "role", "action", "expected", "start_ref"]) {
      if (item[field] !== matrixEntry[field]) {
        errors.push(`${id}: ${field} does not match manual_matrix.json`);
      }
    }
  }
  if (!Array.isArray(item.ui_interactions)) {
    errors.push(`${id}: ui_interactions must be array`);
  } else {
    for (const [i, step] of item.ui_interactions.entries()) {
      if (!step || !VALID_INTERACTION_TYPES.has(step.type) || !nonEmptyString(step.target)) {
        errors.push(`${id}: invalid ui_interactions[${i}]`);
      }
    }
  }
  if (!Array.isArray(item.assertions)) {
    errors.push(`${id}: assertions must be array`);
  }
  if (!Array.isArray(item.http_responses)) {
    errors.push(`${id}: http_responses must be array`);
  } else {
    for (const [i, resp] of item.http_responses.entries()) {
      if (!resp || typeof resp !== "object") {
        errors.push(`${id}: invalid http_responses[${i}]`);
        continue;
      }
      if (!nonEmptyString(resp.method)) errors.push(`${id}: missing http_responses[${i}].method`);
      if (!nonEmptyString(resp.path) || resp.path.includes("?") || resp.path.includes("#")) {
        errors.push(`${id}: invalid http_responses[${i}].path`);
      }
      if (!Number.isInteger(resp.status) || resp.status < 100 || resp.status > 599) {
        errors.push(`${id}: invalid http_responses[${i}].status`);
      }
      if (resp.expected !== undefined && typeof resp.expected !== "boolean") {
        errors.push(`${id}: http_responses[${i}].expected must be boolean`);
      }
      if (resp.if_match !== undefined && resp.if_match !== null && typeof resp.if_match !== "string") {
        errors.push(`${id}: http_responses[${i}].if_match must be string or null`);
      }
      const contractError = writeContractError(resp);
      if (contractError) errors.push(`${id}: ${contractError}`);
    }
  }
  if (!item.original_ids || typeof item.original_ids !== "object" || Array.isArray(item.original_ids)) {
    errors.push(`${id}: original_ids must be object`);
  }
  if (!Array.isArray(item.roles_used)) {
    errors.push(`${id}: roles_used must be array`);
  }
  const shots = item.screenshots || {};
  const checkShot = (ref, slot) => {
    if (!ref || !nonEmptyString(ref.file) || !/^[0-9a-f]{64}$/.test(ref.sha256)) {
      errors.push(`${id}: invalid screenshot ${slot}`);
      return;
    }
    if (images[ref.file] !== ref.sha256) {
      errors.push(`${id}: screenshot ${slot} digest not in images map`);
    }
  };
  if (shots.before != null) checkShot(shots.before, "before");
  if (shots.after != null) checkShot(shots.after, "after");
  if (shots.failure != null) checkShot(shots.failure, "failure");
  for (const [i, extra] of (shots.extra || []).entries()) checkShot(extra, `extra[${i}]`);

  if (item.status === "passed") {
    if (!item.ui_interactions?.length) errors.push(`${id}: passed requires UI interaction`);
    if (!item.assertions?.length || item.assertions.some(a => a?.passed !== true)) {
      errors.push(`${id}: passed requires passing assertions`);
    }
    errors.push(...statusAssertionErrors(id, item.assertions));
    if (
      item.not_run_reason != null || item.first_failure_assertion != null || item.defect_classification != null
      || shots.failure != null || !Array.isArray(item.missing_prerequisites) || item.missing_prerequisites.length
    ) {
      errors.push(`${id}: passed item retains skip or failure evidence`);
    }
    if (item.http_responses?.some(r => r?.status >= 500)) errors.push(`${id}: passed item has 5xx HTTP response`);
    if (!item.http_responses?.length) {
      errors.push(`${id}: passed requires HTTP response`);
    } else {
      const unexpected = findUnexpected4xx(item.http_responses);
      if (unexpected.length) {
        const first = unexpected[0];
        errors.push(
          `${id}: passed item has unexpected 4xx HTTP response (${first.method} ${first.path} -> ${first.status})`,
        );
      }
    }
    if (!Object.keys(item.original_ids || {}).length) errors.push(`${id}: passed requires original_ids`);
    if (!hasOriginalVersion(item.original_ids)) {
      errors.push(`${id}: passed requires original version in original_ids`);
    }
    errors.push(...validateDev10PassedItem(item));
    if (!item.roles_used?.length) errors.push(`${id}: passed requires roles_used`);
    if (!shots.before || !shots.after) errors.push(`${id}: passed requires before and after screenshots`);
  } else if (item.status === "failed") {
    if (!nonEmptyString(item.first_failure_assertion)) {
      errors.push(`${id}: failed requires first_failure_assertion`);
    }
    if (!VALID_DEFECT_CLASSES.has(item.defect_classification)) {
      errors.push(`${id}: invalid defect_classification`);
    }
    if (item.defect_classification === "product" && !nonEmptyString(item.product_card)) {
      errors.push(`${id}: product defect requires product_card`);
    }
    if (!shots.before && !shots.after && !shots.failure) {
      errors.push(`${id}: failed requires at least one screenshot`);
    }
  } else if (item.status === "not_run") {
    if (!nonEmptyString(item.not_run_reason)) errors.push(`${id}: not_run requires not_run_reason`);
    if (!Array.isArray(item.missing_prerequisites) || !item.missing_prerequisites.length) {
      errors.push(`${id}: not_run requires missing_prerequisites`);
    }
    // The fixture supplies its member, so nothing is left to hand over.
    if (id === "UC-03.exception") errors.push(`${id}: the collector performs this operation, it either passes or fails`);
  }
  return errors;
}

export function validateEvidenceBundle(bundle, scope, scopes = SCOPES) {
  const errors = [];
  const expected = scopes && Object.hasOwn(scopes, scope) ? scopes[scope] : null;
  if (!expected) return [`unknown scope: ${scope}`];
  if (bundle?.schema !== SCHEMA) errors.push(`unexpected schema: ${String(bundle?.schema)}`);
  if (bundle?.product_sha !== EXPECTED_PRODUCT_SHA) errors.push("wrong product_sha");
  if (bundle?.tool_sha !== EXPECTED_TOOL_SHA) errors.push("wrong tool_sha");
  if (bundle?.uat_pr !== EXPECTED_UAT_PR) errors.push("wrong uat_pr");
  const expectedSet = new Set(expected);
  const seen = new Set();
  for (const item of bundle?.items || []) {
    if (seen.has(item?.id)) errors.push(`duplicate id: ${item.id}`);
    seen.add(item?.id);
    errors.push(...validateItemRecord(item, expectedSet, bundle?.images || {}));
  }
  for (const id of expected) {
    if (!seen.has(id)) errors.push(`missing id: ${id}`);
  }
  errors.push(...validateDev10Controls(bundle?.items || []));
  return errors;
}

export function resolveRef(records, ref) {
  let value = records;
  for (const part of ref.split(".")) {
    if (value == null) return undefined;
    value = Array.isArray(value) ? value[Number(part)] : value[part];
  }
  return value;
}

export function parseCliArgs(argv) {
  const parsed = {};
  for (let i = 0; i < argv.length; i += 2) {
    const key = argv[i];
    const value = argv[i + 1];
    assert.ok(key?.startsWith("--") && value !== undefined, `invalid arg: ${key}`);
    parsed[key.slice(2)] = value;
  }
  return parsed;
}

export async function readDefinitionList(container) {
  return container.evaluate(el => {
    const result = {};
    for (const dt of el.querySelectorAll("dt")) {
      const dd = dt.nextElementSibling;
      if (dd && dd.tagName === "DD") {
        result[dt.textContent.trim()] = dd.textContent.trim();
      }
    }
    return result;
  });
}

export async function readStreamSha256(download) {
  const stream = await download.createReadStream();
  const hash = createHash("sha256");
  const chunks = [];
  for await (const chunk of stream) {
    hash.update(chunk);
    chunks.push(chunk);
  }
  return { sha256: hash.digest("hex"), bytes: Buffer.concat(chunks).length };
}

export const matchAuth = (path, method = "GET") => res =>
  new URL(res.url()).pathname === path &&
  res.request().method() === method &&
  Boolean(res.request().headers().authorization);

export async function ensureVisibleInViewport(locator, label, block = "start") {
  await locator.waitFor({ state: "visible" });
  await locator.evaluate((el, b) => el.scrollIntoView({ block: b, inline: "nearest" }), block);
  await locator.page().waitForTimeout(120);
  const inViewport = await locator.evaluate(el => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < window.innerHeight;
  });
  assert.ok(inViewport, `Element not visible in viewport before screenshot: ${label}`);
}

export async function assertInViewport(locator, label) {
  await locator.waitFor({ state: "visible" });
  const inViewport = await locator.evaluate(el => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < window.innerHeight;
  });
  assert.ok(inViewport, `Secondary element not visible in viewport before screenshot: ${label}`);
}

export async function runOperationsSession(args, { scopes, executionOrder = null, run }) {
  const origin = args.origin;
  const output = resolve(args.output);
  const toolDir = resolve(args["tool-dir"]);
  const repoDir = resolve(args["repo-dir"]);
  const scope = args.scope;
  const candidateSha = args["candidate-sha"];
  const productSha = args["product-sha"];
  const uatPr = Number(args["uat-pr"]);
  const recordsSha256 = args["records-sha256"];

  assert.equal(process.platform, "win32", "Windows runner required");
  assert.equal(candidateSha, EXPECTED_TOOL_SHA, "tool SHA mismatch");
  assert.equal(productSha, EXPECTED_PRODUCT_SHA, "product SHA mismatch");
  assert.equal(uatPr, EXPECTED_UAT_PR, "UAT PR mismatch");
  assert.equal(typeof run, "function", "run callback required");
  const selectedIds = selectExecutionPlan(scope, scopes, executionOrder);

  const { localOrigin, manualTarget, handoffs } = await import(
    pathToFileURL(join(toolDir, "browser.mjs")).href
  );
  localOrigin(origin);

  const records = JSON.parse(readFileSync(join(repoDir, "records.json"), "utf8"));
  const guide = JSON.parse(readFileSync(join(repoDir, "instructions.json"), "utf8"));
  const handoffMap = handoffs(records);
  assert.ok(handoffMap instanceof Map, "handoffs() must return a Map");

  const { chromium } = createRequire(resolve(repoDir, "apps/admin/package.json"))("playwright");

  const evidence = {
    schema: SCHEMA,
    origin,
    platform: process.platform,
    channel: "msedge",
    edge: null,
    viewport: [1440, 900],
    ready: null,
    product_sha: productSha,
    tool_sha: candidateSha,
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
  const cleanups = [];
  const registerCleanup = fn => {
    if (typeof fn === "function") cleanups.push(fn);
  };
  const uploadDir = mkdtempSync(join(tmpdir(), "ux4-ops-uploads-"));
  let unhealthy = false;
  let currentHttp = null;
  let currentExpectedHttp = null;

  const expectedKey = (method, path, status) =>
    `${String(method).toUpperCase()} ${path} ${status}`;

  try {
    const readyRes = await fetch(origin + "/health/ready", {
      redirect: "manual",
      signal: AbortSignal.timeout(5000),
    });
    assert.equal(readyRes.status, 200);
    const { status, environment, provider_mode, loaded_modules } = await readyRes.json();
    assert.equal(status, "ready");
    evidence.ready = { environment, provider_mode, loaded_modules };
    assert.deepEqual(evidence.ready, {
      environment: "test",
      provider_mode: "synthetic",
      loaded_modules: 14,
    });

    browser = await chromium.launch({
      channel: "msedge",
      headless: false,
      args: ["--no-proxy-server"],
    });
    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      locale: "zh-TW",
      serviceWorkers: "block",
      acceptDownloads: true,
    });
    const bodies = new WeakMap();
    await context.route("**/*", async route => {
      try {
        const url = new URL(route.request().url());
        assert.ok(url.origin === origin && !url.username && !url.password);
        const response = await route.fetch({ maxRedirects: 0 });
        assert.ok(response.status() < 300 || response.status() >= 400);
        // Read here: the browser drops a response body on the next navigation.
        if (url.pathname.startsWith("/api/")) bodies.set(route.request(), await response.body());
        await route.fulfill({ response });
      } catch {
        unhealthy = true;
        await route.abort().catch(() => {});
      }
    });
    await context.routeWebSocket("**/*", socket => socket.close());
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    assert.match(await page.evaluate(() => navigator.userAgent), / Edg\/\d+/);
    await page.goto(origin + "/health/ready");
    evidence.edge = await page.evaluate(async () => {
      const hints = await navigator.userAgentData.getHighEntropyValues(["fullVersionList"]);
      return hints.fullVersionList?.find(entry => entry.brand === "Microsoft Edge")?.version;
    });
    assert.match(evidence.edge, /^\d+\.\d+\.\d+\.\d+$/);
    page.on("pageerror", () => { unhealthy = true; });
    page.on("crash", () => { unhealthy = true; });
    const attachHttpListener = targetPage => {
      targetPage.on("response", response => {
        if (!currentHttp) return;
        try {
          const url = new URL(response.url());
          if (url.origin === origin && url.pathname.startsWith("/api/")) {
            const method = response.request().method();
            const path = sanitizeHttpPath(response.url());
            const status = response.status();
            const entry = { method, path, status };
            const readback = projectResponse(path, status, bodies.get(response.request()));
            if (readback !== undefined) entry.response_body = readback;
            if (WRITE_METHODS.has(method)) {
              const postData = response.request().postData();
              if (postData) {
                try {
                  entry.request_body = JSON.parse(postData);
                } catch {
                  entry.request_body = postData.slice(0, 2000);
                }
              }
              const ifMatch = response.request().headers()["if-match"];
              if (ifMatch !== undefined) {
                entry.if_match = ifMatch;
              }
            }
            if (currentExpectedHttp?.has(expectedKey(method, path, status))) {
              entry.expected = true;
            }
            currentHttp.push(entry);
          }
        } catch {
          // Ignore unparseable URLs.
        }
      });
    };
    attachHttpListener(page);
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
      if (targetPage.url() === dest) {
        await targetPage.reload();
      } else {
        await targetPage.goto(dest);
      }
      await targetPage.locator(".identity select").waitFor();
      assert.equal(await targetPage.locator(".identity select").inputValue(), role);
    };

    const runItem = async (id, fn) => {
      const task = guide[id];
      assert.ok(task, `missing guide entry for ${id}`);
      let explicitlyNotRun = false;
      const expectedHttp = new Set();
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
        origin,
        uploadDir,
        records,
        task,
        handoffMap,
        matchAuth,
        ensureVisibleInViewport,
        assertInViewport,
        readDefinitionList,
        readStreamSha256,
        visitOn,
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
            if (expectedKey(resp.method, resp.path, resp.status) === key) {
              resp.expected = true;
            }
          }
        },
        check(name, condition, expected, actual) {
          const passed = Boolean(condition);
          item.assertions.push({ check: name, passed, expected, actual });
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
      console.log(`=== START ${id} ===`);
      try {
        await fn(ctx);
        if (!explicitlyNotRun) {
          const unexpected = findUnexpected4xx(item.http_responses);
          if (unexpected.length) {
            const first = unexpected[0];
            const msg = `Unexpected 4xx HTTP response: ${first.method} ${first.path} -> ${first.status}`;
            item.assertions.push({
              check: "no_unexpected_4xx",
              passed: false,
              expected: "no unexpected 4xx",
              actual: msg,
            });
            throw new Error(msg);
          }
          item.status = "passed";
        } else {
          item.status = "not_run";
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
        if (!item.roles_used.length && item.status === "not_run") {
          item.roles_used.push(task.role);
        }
        evidence.items.push(item);
        save();
        console.log(`=== END ${id} -> ${item.status} ===`);
      }
    };

    const session = {
      scope,
      selectedIds,
      records,
      guide,
      handoffMap,
      manualTarget,
      page,
      context,
      origin,
      output,
      uploadDir,
      attachHttpListener,
      registerCleanup,
      runItem,
      matchAuth,
      ensureVisibleInViewport,
      assertInViewport,
      readDefinitionList,
      readStreamSha256,
      visitOn,
    };

    await run(session);

    assert.ok(!unhealthy && !page.isClosed(), "browser page became unhealthy");
    evidence.outcome = "finished";
  } catch (err) {
    evidence.outcome = "failed";
    console.error("Operations runner aborted:", err instanceof Error ? err.message : String(err));
    throw err;
  } finally {
    for (const cleanup of cleanups.reverse()) {
      await Promise.resolve(cleanup()).catch(() => {});
    }
    rmSync(uploadDir, { recursive: true, force: true });
    try {
      save();
    } finally {
      await browser?.close();
    }
  }

  const hasFailures = evidence.items.some(item => item.status === "failed");
  if (hasFailures) {
    process.exitCode = 1;
  }
}

async function runUc01To07(session) {
  const {
    scope,
    records,
    guide,
    manualTarget,
    context,
    uploadDir,
    attachHttpListener,
    registerCleanup,
    runItem,
  } = session;
  let stalePage = null;
  registerCleanup(async () => {
    await stalePage?.close().catch(() => {});
  });

    // Shared state and helpers across Phase A and Phase B
    const reg0 = records.registration[0];
    const reg1 = records.registration[1];
    let uploadedReportId = null;
    let v1Digest = null;
    let v1VersionId = null;

    const openInbox = async ctx => {
      await ctx.visit("analyst", "/research/candidates/decision-inbox");
      await ctx.page.locator("#decision-events-heading").waitFor();
      const closeBtn = ctx.page.locator(".decision-detail").getByRole("button", { name: "返回佇列", exact: true });
      if ((await closeBtn.count()) > 0 && (await closeBtn.isVisible())) {
        await closeBtn.click();
        ctx.interact("click", "返回佇列");
        await ctx.page.locator(".decision-detail").waitFor({ state: "detached" });
      }
      await ctx.page.locator('table[aria-label="決策事件"]').waitFor();
    };

    const searchInboxAndOpen = async (ctx, eventId, caseId) => {
      await ctx.page.getByLabel("搜尋事件").fill(eventId);
      ctx.interact("fill", "搜尋事件", eventId);
      const [listRes] = await Promise.all([
        ctx.page.waitForResponse(res =>
          new URL(res.url()).pathname === "/api/v1/decision-cases" &&
          res.request().method() === "GET" &&
          res.url().includes(encodeURIComponent(eventId)),
        ),
        ctx.page.locator("form.decision-filter button[type='submit']").click(),
      ]);
      ctx.interact("click", "搜尋");
      const row = ctx.page.locator('table[aria-label="決策事件"] tbody tr').filter({ hasText: eventId });
      await row.first().waitFor();
      const rowCount = await row.count();
      const [detailRes] = await Promise.all([
        ctx.page.waitForResponse(matchAuth(`/api/v1/decision-cases/${caseId}`, "GET")),
        row.first().getByRole("button", { name: eventId }).click(),
      ]);
      ctx.interact("click", `開啟事件 ${eventId}`);
      await ctx.page.locator("#decision-detail-title").waitFor();
      await ctx.page.locator(".decision-facts").first().waitFor();
      return { rowCount, listStatus: listRes.status(), detailStatus: detailRes.status(), detail: await detailRes.json() };
    };

    const openCustomerSearch = async ctx => {
      await ctx.visit("cms-operator", "/customers");
      await ctx.page.getByRole("heading", { name: "客戶搜尋", exact: true }).waitFor();
      await ctx.page.locator("table caption").filter({ hasText: "授權範圍內的客戶" }).waitFor();
    };

    const searchAndOpenCustomer = async (ctx, customerId) => {
      await ctx.page.getByLabel("客戶編號").fill(customerId);
      ctx.interact("fill", "客戶編號", customerId);
      await Promise.all([
        ctx.page.waitForResponse(matchAuth("/api/v1/customers", "GET")),
        ctx.page.getByRole("button", { name: "搜尋", exact: true }).click(),
      ]);
      ctx.interact("click", "搜尋");
      await ctx.page.locator("table caption").filter({ hasText: "授權範圍內的客戶" }).waitFor();
      const row = ctx.page.locator("tbody tr").filter({ hasText: customerId });
      await row.first().waitFor();
      const rowCount = await row.count();
      await row.first().getByRole("button", { name: "開啟", exact: true }).click();
      ctx.interact("click", "開啟");
      await ctx.page.waitForURL(url => url.hash === `#/customers/${customerId}`);
      await ctx.page.locator(".m01-eyebrow").filter({ hasText: "Customer 360" }).waitFor();
      return rowCount;
    };

    const openRegistrationReceipt = async (ctx, registrationId) => {
      await ctx.page.getByLabel("LegendFlow 註冊收件 ID").fill(registrationId);
      ctx.interact("fill", "LegendFlow 註冊收件 ID", registrationId);
      const [regRes] = await Promise.all([
        ctx.page.waitForResponse(matchAuth(`/api/v1/legendflow/registrations/${registrationId}`, "GET")),
        ctx.page.getByRole("button", { name: "開啟收件", exact: true }).click(),
      ]);
      ctx.interact("click", "開啟收件");
      await ctx.page.locator("#legendflow-receipt-title").waitFor();
      await ctx.page.locator(".m01-detail-list").waitFor();
      return { status: regRes.status(), body: await regRes.json() };
    };

    // =================================================================
    // PHASE A: READS & POSITIVE OPERATIONS
    // =================================================================

    // --- UC-01 reads/exception ---
    await runItem("UC-01.entry", async ctx => {
      await openCustomerSearch(ctx);
      await ctx.before();
      await searchAndOpenCustomer(ctx, reg0.customer);
      const { status, body } = await openRegistrationReceipt(ctx, reg0.registration);
      ctx.check("registration_get_200", status === 200, 200, status);
      const section = ctx.page.locator('section[aria-labelledby="legendflow-receipt-title"]');
      const headerText = normalizeText(await section.locator("p").first().innerText());
      ctx.check("state_and_version_visible",
        headerText.includes("附件無法讀取") && headerText.includes("來源版次 2"),
        "附件無法讀取 · 來源版次 2", headerText);
      const dl = await readDefinitionList(section.locator(".m01-detail-list"));
      ctx.check("receipt_id_matches", dl["收件 ID"] === reg0.registration, reg0.registration, dl["收件 ID"]);
      ctx.check("customer_id_matches", dl["客戶"] === reg0.customer, reg0.customer, dl["客戶"]);
      ctx.check("questionnaire_version_submitted",
        Boolean(dl["問卷版本"]) && dl["問卷版本"] !== "尚未提交",
        "non-empty version", dl["問卷版本"]);
      ctx.check("questionnaire_hash_sha256",
        /^[0-9a-f]{64}$/.test(dl["問卷雜湊"] || ""),
        "64-hex sha256", dl["問卷雜湊"]);
      const attText = normalizeText(await section.locator("tbody tr").first().innerText());
      ctx.check("attachment_unreadable_and_sha256",
        attText.includes("unreadable") && /[0-9a-f]{64}/.test(attText),
        "unreadable + 64-hex sha256", attText);
      ctx.item.original_ids = {
        customer_id: reg0.customer,
        registration_id: reg0.registration,
        event_version: body.event_version,
        answers_version: body.answers_version,
        answer_sha256: body.answer_sha256,
        attachment_sha256: body.attachments?.[0]?.sha256 ?? null,
      };
      await ensureVisibleInViewport(section, "UC-01.entry receipt", "start");
      await assertInViewport(section.locator("tbody tr").first(), "UC-01.entry attachment row");
      await ctx.after();
    });

    await runItem("UC-01.normal", async ctx => {
      await openCustomerSearch(ctx);
      await ctx.before();
      await ctx.page.getByLabel("客戶編號").fill(reg0.customer);
      ctx.interact("fill", "客戶編號", reg0.customer);
      await Promise.all([
        ctx.page.waitForResponse(matchAuth("/api/v1/customers", "GET")),
        ctx.page.getByRole("button", { name: "搜尋", exact: true }).click(),
      ]);
      ctx.interact("click", "搜尋");
      await ctx.page.locator("table caption").filter({ hasText: "授權範圍內的客戶" }).waitFor();
      const row = ctx.page.locator("tbody tr").filter({ hasText: reg0.customer });
      await row.first().waitFor();
      const rowCount = await row.count();
      ctx.check("single_customer_row", rowCount === 1, 1, rowCount);
      await ensureVisibleInViewport(row.first(), "UC-01.normal search row", "center");
      await ctx.extra("search");
      await row.first().getByRole("button", { name: "開啟", exact: true }).click();
      ctx.interact("click", "開啟");
      await ctx.page.waitForURL(url => url.hash === `#/customers/${reg0.customer}`);
      await ctx.page.locator(".m01-eyebrow").filter({ hasText: "Customer 360" }).waitFor();
      const headerLine = normalizeText(await ctx.page.locator("header.m01-panel p").nth(1).innerText());
      ctx.check("customer_prospect",
        headerLine.includes(reg0.customer) && headerLine.includes("prospect"),
        `${reg0.customer} · prospect`, headerLine);
      const profileBtn = ctx.page.locator('article[aria-label="投資 Profile"] button');
      if ((await profileBtn.count()) > 0) {
        await profileBtn.first().click();
        ctx.interact("click", "投資 Profile 查看實際摘要");
      }
      const { status, body } = await openRegistrationReceipt(ctx, reg0.registration);
      ctx.check("registration_get_200", status === 200, 200, status);
      const receiptSection = ctx.page.locator('section[aria-labelledby="legendflow-receipt-title"]');
      const dl = await readDefinitionList(receiptSection.locator(".m01-detail-list"));
      ctx.check("receipt_customer_consolidation", dl["客戶"] === reg0.customer, reg0.customer, dl["客戶"]);
      ctx.item.original_ids = {
        customer_id: reg0.customer,
        registration_id: reg0.registration,
        customer_rows_found: rowCount,
        customer_status: "prospect",
        event_version: body.event_version,
      };
      await ensureVisibleInViewport(receiptSection, "UC-01.normal receipt", "start");
      await assertInViewport(receiptSection.locator(".m01-detail-list"), "UC-01.normal detail list");
      await ctx.after();
    });

    await runItem("UC-01.exception", async ctx => {
      await openCustomerSearch(ctx);
      await ctx.before();
      const bothVisible =
        (await ctx.page.locator("tbody tr").filter({ hasText: reg0.customer }).count()) === 1 &&
        (await ctx.page.locator("tbody tr").filter({ hasText: reg1.customer }).count()) === 1;
      ctx.check("distinct_customers_not_auto_merged", bothVisible, true, bothVisible);
      await searchAndOpenCustomer(ctx, reg1.customer);
      const { status, body } = await openRegistrationReceipt(ctx, reg1.registration);
      ctx.check("registration_get_200", status === 200, 200, status);
      const callout = ctx.page.locator("aside.m01-callout");
      await callout.waitFor();
      const calloutText = normalizeText(await callout.innerText());
      ctx.check("duplicate_callout_visible",
        calloutText.includes("疑似重複資料") && calloutText.includes("不會自動合併客戶"),
        "疑似重複資料 / 不會自動合併客戶", calloutText);
      const mergeBtn = callout.getByRole("button", { name: /^開啟合併覆核 / });
      const mergeCaseId = normalizeText(await mergeBtn.innerText()).replace(/^開啟合併覆核\s+/, "").trim();
      const [mergeRes] = await Promise.all([
        ctx.page.waitForResponse(matchAuth(`/api/v1/customer-merges/${mergeCaseId}`, "GET")),
        mergeBtn.click(),
      ]);
      ctx.interact("click", "開啟合併覆核", mergeCaseId);
      ctx.check("merge_get_200", mergeRes.status() === 200, 200, mergeRes.status());
      const mergePanel = ctx.page.locator('section[aria-labelledby="merge-title"]');
      await mergePanel.waitFor();
      const mergeDl = await readDefinitionList(mergePanel.locator("dl"));
      ctx.check("merge_distinct_customers",
        mergeDl["來源客戶"] !== mergeDl["保留客戶"],
        "distinct source/target", mergeDl);
      ctx.check("merge_proposed", mergeDl["狀態"] === "proposed", "proposed", mergeDl["狀態"]);
      const approveDisabled = await mergePanel.getByRole("button", { name: "核准合併", exact: true }).isDisabled();
      ctx.check("approve_disabled_for_cms_operator", approveDisabled, true, approveDisabled);
      ctx.item.original_ids = {
        customer_id: reg1.customer,
        other_customer_id: reg0.customer,
        registration_id: reg1.registration,
        merge_case_id: mergeCaseId,
        source_customer_id: mergeDl["來源客戶"],
        target_customer_id: mergeDl["保留客戶"],
        event_version: body.event_version,
      };
      await ensureVisibleInViewport(mergePanel, "UC-01.exception merge panel", "start");
      await ctx.after();
    });

    if (scope === "uc01-uc07") {
      // --- UC-02 reads/exception/positive ---
      const catQuarantined = records.catalog[0];
      const catValid = records.catalog[1];
      const catalogRowFor = versionLabel =>
        ctxPage => ctxPage.locator("table.data tbody tr").filter({ hasText: versionLabel });

      await runItem("UC-02.entry", async ctx => {
        await ctx.visit("product-operator", "/catalog");
        await ctx.page.locator("#portfolio-catalog-title").waitFor();
        const row = catalogRowFor("快照 v2")(ctx.page);
        await row.first().waitFor();
        await ctx.before();
        const evidenceRow = row.first().locator("xpath=following-sibling::tr[1]");
        await evidenceRow.locator("summary").click();
        ctx.interact("click", "核對來源、績效與對客說明 (快照 v2)");
        await evidenceRow.locator("dl").waitFor();
        const dl = await readDefinitionList(evidenceRow.locator("dl"));
        ctx.check("snapshot_sha256_present",
          /^[0-9a-f]{64}$/.test(dl["核對來源快照 SHA-256"] || ""),
          "64-hex sha256", dl["核對來源快照 SHA-256"]);
        ctx.check("risk_time_present", Boolean(dl["風險等級"]), "non-empty risk", dl["風險等級"]);
        ctx.check("performance_verified",
          (dl["來源報酬"] || "").includes("已驗證"),
          "已驗證", dl["來源報酬"]);
        ctx.check("disclosure_version_present",
          Boolean(dl["說明與風險揭露版次"]),
          "non-empty disclosure version", dl["說明與風險揭露版次"]);
        const refsCount = await evidenceRow.locator("ul[aria-label='來源引用'] li").count();
        ctx.check("source_refs_listed", refsCount >= 1, ">=1", refsCount);
        ctx.item.original_ids = {
          catalog_id: catValid.id,
          snapshot_version: 2,
          source_snapshot_sha256: dl["核對來源快照 SHA-256"],
          disclosure_version: dl["說明與風險揭露版次"],
        };
        await ensureVisibleInViewport(evidenceRow, "UC-02.entry evidence row", "center");
        await ctx.after();
      });

      await runItem("UC-02.exception", async ctx => {
        await ctx.visit("product-operator", "/catalog");
        await ctx.page.locator("#portfolio-catalog-title").waitFor();
        const [reloadRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth("/api/v1/catalog/portfolios", "GET")),
          ctx.page.getByRole("button", { name: "重新載入", exact: true }).click(),
        ]);
        ctx.interact("click", "重新載入");
        ctx.check("catalog_reload_200", reloadRes.status() === 200, 200, reloadRes.status());
        const row = catalogRowFor("快照 v1")(ctx.page).first();
        await row.waitFor();
        await ctx.before();
        const rowText = normalizeText(await row.innerText());
        ctx.check("quarantined_state",
          rowText.includes("來源／績效隔離") && rowText.includes("performance_not_verified"),
          "來源／績效隔離 + performance_not_verified", rowText);
        ctx.check("not_published", rowText.includes("尚未上架"), "尚未上架", rowText);
        const actionCount = await row.locator(".catalog-actions button").count();
        ctx.check("no_review_actions_on_quarantined", actionCount === 0, 0, actionCount);
        const evidenceRow = row.locator("xpath=following-sibling::tr[1]");
        await evidenceRow.locator("summary").click();
        ctx.interact("click", "核對來源、績效與對客說明 (快照 v1)");
        const dl = await readDefinitionList(evidenceRow.locator("dl"));
        ctx.check("performance_unverified_in_details",
          (dl["來源報酬"] || "").includes("未驗證"),
          "未驗證", dl["來源報酬"]);
        ctx.item.original_ids = {
          catalog_id: catQuarantined.id,
          snapshot_version: 1,
          listing_state: "quarantined",
          action_buttons: actionCount,
        };
        await ensureVisibleInViewport(evidenceRow, "UC-02.exception evidence row", "center");
        await ctx.after();
      });

      const performCatalogReview = async (ctx, role, buttonLabel, reasonCode) => {
        await ctx.visit(role, "/catalog");
        await ctx.page.locator("#portfolio-catalog-title").waitFor();
        const row = catalogRowFor("快照 v2")(ctx.page).first();
        await row.waitFor();
        const btn = row.getByRole("button", { name: buttonLabel, exact: true });
        await btn.waitFor();
        ctx.page.once("dialog", async dialog => {
          ctx.interact("dialog", "window.prompt", `${role}: ${reasonCode}`);
          await dialog.accept(reasonCode);
        });
        const [reviewRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/catalog/portfolios/${catValid.id}/reviews`, "POST")),
          btn.click(),
        ]);
        ctx.interact("click", `${buttonLabel} (${role})`);
        ctx.check(`catalog_review_${role}_200`, reviewRes.status() === 200, 200, reviewRes.status());
        const body = await reviewRes.json();
        await ctx.page.waitForTimeout(200);
        return { body, rowText: normalizeText(await row.innerText()) };
      };

      await runItem("UC-02.normal", async ctx => {
        await ctx.visit("product-operator", "/catalog");
        await ctx.page.locator("#portfolio-catalog-title").waitFor();
        await ctx.before();
        const r1 = await performCatalogReview(ctx, "product-operator", "產品核對完成", "uc02_product_verified");
        ctx.check("after_product_not_published",
          r1.body.listing_state === "pending_research" && r1.rowText.includes("尚未上架"),
          "pending_research / 尚未上架", `${r1.body.listing_state} / ${r1.rowText}`);
        const r2 = await performCatalogReview(ctx, "research-supervisor", "研究核對完成", "uc02_research_verified");
        ctx.check("after_research_not_published",
          r2.body.listing_state === "pending_compliance" && r2.rowText.includes("尚未上架"),
          "pending_compliance / 尚未上架", `${r2.body.listing_state} / ${r2.rowText}`);
        const r3 = await performCatalogReview(ctx, "compliance-reviewer", "法遵核准上架", "uc02_compliance_approved");
        ctx.check("after_compliance_approved_v2",
          r3.body.listing_state === "approved" && r3.body.published_listing_version === 2 &&
          r3.rowText.includes("已核准上架") && r3.rowText.includes("v2"),
          "approved / v2", `${r3.body.listing_state} / v${r3.body.published_listing_version}`);
        ctx.item.original_ids = {
          catalog_id: catValid.id,
          snapshot_version: 2,
          version: r3.body.version,
          published_listing_version: r3.body.published_listing_version,
        };
        await ensureVisibleInViewport(catalogRowFor("快照 v2")(ctx.page).first(), "UC-02.normal approved row", "center");
        await ctx.after();
      });

      // --- UC-03 reads/positive/gap ---
      const stdCustomerId = records.standard.customer_id;
      const [f03Role, f03Path] = manualTarget(guide["UC-03.entry"], records);

      const queryMatching = async ctx => {
        await ctx.visit(f03Role, f03Path);
        await ctx.page.locator("#matching-title").waitFor();
        await ctx.page.getByLabel("客戶 ID").fill(stdCustomerId);
        ctx.interact("fill", "客戶 ID", stdCustomerId);
        const [matchRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/customers/${stdCustomerId}/portfolio-matching`, "GET")),
          ctx.page.getByRole("button", { name: "查詢", exact: true }).click(),
        ]);
        ctx.interact("click", "查詢");
        ctx.check("matching_get_200", matchRes.status() === 200, 200, matchRes.status());
        const body = await matchRes.json();
        await ctx.page.locator('section[aria-labelledby="matching-title"] table').waitFor();
        return body;
      };

      await runItem("UC-03.entry", async ctx => {
        const expectedAssessmentId = records.upgrade.assessment;
        await ctx.visit(f03Role, f03Path);
        await ctx.page.locator("#matching-title").waitFor();
        await ctx.before();
        const body = await queryMatching(ctx);
        const matchingPanel = ctx.page.locator('section[aria-labelledby="matching-title"]');
        const headerText = normalizeText(await ctx.page.locator("header.m03-panel").innerText());
        ctx.check("suitability_suitable", headerText.includes("適合"), "適合", headerText);
        const assessmentPara = matchingPanel.locator("p").filter({ hasText: /^適合度評估\s/ }).first();
        await assessmentPara.waitFor();
        const assessmentLineText = normalizeText(await assessmentPara.innerText());
        const assessmentCheck = verifyDomAssessmentMatchesExpected(assessmentLineText, expectedAssessmentId);
        ctx.check(
          "assessment_matches_start_ref_in_dom",
          assessmentCheck.matches,
          expectedAssessmentId,
          assessmentCheck.domAssessmentId ?? assessmentLineText,
        );
        ctx.item.original_ids = {
          customer_id: stdCustomerId,
          expected_assessment_ref: expectedAssessmentId,
          assessment_ref: assessmentCheck.domAssessmentId,
          evaluation_version: body.evaluation_version,
          rule_version: body.rule_version,
        };
        await ensureVisibleInViewport(matchingPanel, "UC-03.entry matching panel", "start");
        await assertInViewport(assessmentPara, "UC-03.entry assessment_ref");
        await ctx.after();
      });

      await runItem("UC-03.normal", async ctx => {
        const body = await queryMatching(ctx);
        await ctx.before();
        const matchingPanel = ctx.page.locator('section[aria-labelledby="matching-title"]');
        const rows = matchingPanel.locator("tbody tr");
        const eligibleRows = rows.filter({ hasText: "符合資格" });
        const eligibleCount = await eligibleRows.count();
        ctx.check("two_eligible_models", eligibleCount === 2, 2, eligibleCount);
        const reviewerCheckboxes = await matchingPanel.locator('input[type="checkbox"]').count();
        ctx.check("reviewer_cannot_select", reviewerCheckboxes === 0, 0, reviewerCheckboxes);
        const tableText = normalizeText(await matchingPanel.locator("table").innerText());
        ctx.check("prices_visible", tableText.includes("1200.00"), "1200.00", tableText);
        await ensureVisibleInViewport(matchingPanel, "UC-03.normal reviewer compare", "start");
        await ctx.extra("reviewer-compare");

        await ctx.visit("member-a", "/applications");
        const pickBtn = ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ });
        await pickBtn.waitFor();
        await pickBtn.click();
        ctx.interact("click", "選擇模型訊號訂閱");
        const checkboxes = ctx.page.locator('form input[type="checkbox"]');
        await checkboxes.first().waitFor();
        const boxCount = await checkboxes.count();
        ctx.check("member_sees_two_checkboxes", boxCount === 2, 2, boxCount);
        await checkboxes.nth(0).check();
        ctx.interact("click", "勾選模型 1");
        await checkboxes.nth(1).check();
        ctx.interact("click", "勾選模型 2");
        const totalEl = ctx.page.locator('form p[role="status"]');
        const totalText = normalizeText(await totalEl.innerText());
        ctx.check("two_models_total_2400",
          totalText.includes("已選 2 個模型") && totalText.includes("2400.00 TWD"),
          "已選 2 個模型 / 2400.00 TWD", totalText);
        ctx.item.original_ids = {
          customer_id: stdCustomerId,
          assessment_ref: body.assessment_ref,
          eligible_count: eligibleCount,
          evaluation_version: body.evaluation_version,
        };
        await ensureVisibleInViewport(totalEl, "UC-03.normal total", "center");
        await ctx.after();
        await ctx.page.getByRole("button", { name: "返回方案", exact: true }).click();
        ctx.interact("click", "返回方案");
      });

      await runItem("UC-03.exception", async ctx => {
        const currBody = await queryMatching(ctx);
        const matchingPanel = ctx.page.locator('section[aria-labelledby="matching-title"]');
        const crossBorderRow = matchingPanel.locator("tbody tr").filter({ hasText: "跨境模型" }).first();
        await crossBorderRow.waitFor();
        const crossBorderText = normalizeText(await crossBorderRow.innerText());
        ctx.check("single_cross_border_excluded",
          crossBorderText.includes("已排除") && crossBorderText.includes("市場受限制") && crossBorderText.endsWith("—"),
          "已排除 / 市場受限制 / 無固定方案", crossBorderText);
        const noMatchBtn = matchingPanel.locator("ul button").filter({ hasText: "無匹配" }).first();
        await noMatchBtn.waitFor();
        await ensureVisibleInViewport(noMatchBtn, "UC-03.exception history no_match button", "center");
        await ctx.before();

        const [histRes] = await Promise.all([
          ctx.page.waitForResponse(res =>
            new URL(res.url()).pathname === `/api/v1/customers/${stdCustomerId}/portfolio-matching` &&
            res.request().method() === "GET" &&
            res.url().includes("evaluation_version="),
          ),
          noMatchBtn.click(),
        ]);
        ctx.interact("click", "歷次評估 無匹配");
        ctx.check("historical_no_match_get_200", histRes.status() === 200, 200, histRes.status());
        const histBody = await histRes.json();
        await matchingPanel.locator("h4").filter({ hasText: "無匹配" }).waitFor();
        const h4Text = normalizeText(await matchingPanel.locator("h4").first().innerText());
        const reasonText = normalizeText(await matchingPanel.locator('p[role="status"]').first().innerText());
        const histCandCount = await matchingPanel.locator("table tbody tr").count();
        ctx.check("historical_no_match_state_in_dom", h4Text === "無匹配", "無匹配", h4Text);
        ctx.check("historical_no_match_reason_visible", Boolean(reasonText), "non-empty reason", reasonText);
        await ensureVisibleInViewport(matchingPanel, "UC-03.exception historical no_match", "start");
        await assertInViewport(matchingPanel.locator("h4").first(), "UC-03.exception 無匹配 heading");
        const nmFixture = records.dev10?.uc03_no_match;
        assert.equal(nmFixture?.member_key, NO_MATCH_MEMBER_KEY, "missing the member of the denied assessment");
        await ctx.extra("historical-no-match");

        await matchingPanel.getByRole("button", { name: "回目前版本", exact: true }).click();
        ctx.interact("click", "回目前版本");
        const ref = nmFixture.assessment_ref;
        const [detailRes] = await Promise.all([
          ctx.page.waitForResponse(matchUc03Current(ctx.origin, `/api/v1/suitability-assessments/${encodeURIComponent(ref)}`)),
          ctx.visit(f03Role, `/suitability/assessments/${encodeURIComponent(ref)}`),
        ]);
        ctx.check("current_assessment_get_200", detailRes.status() === 200, 200, detailRes.status());
        const assessment = await detailRes.json();
        const ownerMatches = uc03OwnsAssessment(nmFixture, assessment);
        ctx.check("current_assessment_owner", ownerMatches, true, ownerMatches);
        await ctx.page.locator("header.m03-panel h1").filter({ hasText: /^不適合$/ }).waitFor();
        const lookup = matchingPanel.getByLabel("客戶 ID");
        await lookup.fill(assessment.customer_id);
        ctx.interact("fill", "客戶 ID (no_match)", assessment.customer_id);
        const path = `/api/v1/customers/${encodeURIComponent(assessment.customer_id)}/portfolio-matching`;
        const [nmRes] = await Promise.all([
          ctx.page.waitForResponse(matchUc03Current(ctx.origin, path)),
          matchingPanel.getByRole("button", { name: "查詢", exact: true }).click(),
        ]);
        ctx.interact("click", "查詢 (no_match)");
        ctx.check("current_no_match_get_200", nmRes.status() === 200, 200, nmRes.status());
        const nmBody = await nmRes.json();
        // The old historical panel also says 無匹配. Wait for the new assessment and current-only action.
        const assessmentLine = matchingPanel.locator("p").filter({ hasText: `適合度評估 ${assessment.id} ·` });
        const evaluate = matchingPanel.getByRole("button", { name: "重新評估", exact: true });
        await assessmentLine.waitFor();
        await evaluate.waitFor();
        await ensureVisibleInViewport(matchingPanel, "UC-03.exception current no_match", "start");
        await assertInViewport(assessmentLine, "UC-03.exception current assessment");
        const dom = {
          customerId: await lookup.inputValue(),
          heading: normalizeText(await matchingPanel.locator("h4").first().innerText()),
          reason: normalizeText(await matchingPanel.locator('p[role="status"]').innerText()),
          assessmentText: await assessmentLine.innerText(),
          versionText: await matchingPanel.locator("p").filter({ hasText: /^評估\s/ }).innerText(),
          current: await evaluate.isEnabled(),
          rowCount: await matchingPanel.locator("tbody tr").count(),
        };
        ctx.item.original_ids = {
          customer_id: stdCustomerId,
          assessment_ref: currBody.assessment_ref,
          current_evaluation_version: currBody.evaluation_version,
          historical_no_match_evaluation_version: histBody.evaluation_version,
          historical_no_match_reason: histBody.reason,
          historical_no_match_reason_label: reasonText,
          historical_no_match_candidates_count: histBody.candidates?.length ?? 0,
          historical_no_match_dom_rows: histCandCount,
        };
        recordUc03NoMatch(ctx, { fixture: nmFixture, assessment, matching: nmBody, dom });
        await ctx.extra("current-no-match");

        // The same customer now tries to apply on F10.
        await ctx.visit(nmFixture.member_key, "/applications");
        const pickBtn = ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ });
        await pickBtn.waitFor();
        const [memberRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth("/api/v1/member/portfolio-matching", "GET")),
          pickBtn.click(),
        ]);
        ctx.interact("click", "選擇模型訊號訂閱");
        ctx.check("member_matching_get_200", memberRes.status() === 200, 200, memberRes.status());
        const checkout = ctx.page.locator("form.panel").filter({ hasText: "訂閱申辦" });
        const emptyNote = checkout.locator("p").filter({ hasText: /^目前沒有可申辦的模型。$/ });
        const submitBtn = checkout.getByRole("button", { name: "建立申辦", exact: true });
        await emptyNote.waitFor();
        // The whole form is disabled while loading, which would hide an enabled submit button.
        await checkout.locator("fieldset:not([disabled])").waitFor();
        const checkoutDom = {
          message: normalizeText(await emptyNote.innerText()),
          checkboxes: await checkout.locator('input[type="checkbox"]').count(),
          submitDisabled: await submitBtn.isDisabled(),
        };
        const blocked = verifyUc03CheckoutBlocked({ matching: nmBody, member: await memberRes.json(), dom: checkoutDom });
        ctx.check("f10_checkout_blocked", blocked.ok, "no model to select and 建立申辦 disabled", { ...checkoutDom, reasons: blocked.reasons });
        ctx.item.original_ids.member_key = nmFixture.member_key;
        await ensureVisibleInViewport(submitBtn, "UC-03.exception blocked checkout", "center");
        await assertInViewport(emptyNote, "UC-03.exception no model to apply for");
        await ctx.after();
      });

      // --- UC-04 reads/positive/gap ---
      const upgradeInfo = records.upgrade;

      await runItem("UC-04.entry", async ctx => {
        await ctx.visit("member-a", "/applications");
        const pickBtn = ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ });
        await pickBtn.waitFor();
        await ctx.before();
        const [matchRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth("/api/v1/member/portfolio-matching", "GET")),
          pickBtn.click(),
        ]);
        ctx.interact("click", "選擇模型訊號訂閱");
        ctx.check("member_matching_get_200", matchRes.status() === 200, 200, matchRes.status());
        const matchBody = await matchRes.json();
        const checkboxes = ctx.page.locator('form input[type="checkbox"]');
        await checkboxes.first().waitFor();
        await checkboxes.nth(0).check();
        ctx.interact("click", "勾選模型 1");
        await checkboxes.nth(1).check();
        ctx.interact("click", "勾選模型 2");
        const totalEl = ctx.page.locator('form p[role="status"]');
        const totalText = normalizeText(await totalEl.innerText());
        ctx.check("fixed_total_2400",
          totalText.includes("已選 2 個模型") && totalText.includes("2400.00 TWD"),
          "已選 2 個模型 / 2400.00 TWD", totalText);
        ctx.item.original_ids = {
          customer_id: stdCustomerId,
          models: upgradeInfo.models,
          fixed_total: "2400.00 TWD",
          evaluation_version: matchBody.evaluation_version,
          matching_version: matchBody.version,
          rule_version: matchBody.rule_version,
          offer_versions: (matchBody.candidates || []).map(c => c.offer?.offer_version).filter(Boolean),
        };
        await ensureVisibleInViewport(totalEl, "UC-04.entry total", "center");
        await ctx.after();
        await ctx.page.getByRole("button", { name: "返回方案", exact: true }).click();
        ctx.interact("click", "返回方案");
      });

      await runItem("UC-04.normal", async ctx => {
        await ctx.visit("member-a", "/applications");
        await ctx.page.getByLabel("訂閱申辦 ID").waitFor();
        await ctx.before();
        await ctx.page.getByLabel("訂閱申辦 ID").fill(upgradeInfo.application_id);
        ctx.interact("fill", "訂閱申辦 ID", upgradeInfo.application_id);
        const [progRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/subscriptions/applications/${upgradeInfo.application_id}`, "GET")),
          ctx.page.locator("form.lookup button[type='submit']").click(),
        ]);
        ctx.interact("click", "查詢申辦");
        ctx.check("progress_get_200", progRes.status() === 200, 200, progRes.status());
        const prog = await progRes.json();
        const progressSection = ctx.page.locator('section[aria-labelledby="subscription-progress"]');
        await progressSection.waitFor();
        const dl = await readDefinitionList(progressSection.locator("dl"));
        ctx.check("signature_verified", (dl["客簽"] || "").includes("已驗證"), "已驗證", dl["客簽"]);
        ctx.check("checks_passed",
          dl["KYC"] === "通過" && dl["適合度"] === "通過" && dl["AML 業務准入"] === "通過",
          "KYC/適合度/AML 通過", { kyc: dl["KYC"], suit: dl["適合度"], aml: dl["AML 業務准入"] });
        ctx.check("acceptance_effective_entitlement_separate",
          dl["公司承接"] === "已承接" && (dl["契約生效"] || "").includes("已生效") &&
          (dl["財會收款"] || "").includes("已確認") && (dl["訊號權益"] || "").includes("已開通"),
          "已承接 / 已生效 / 已確認 / 已開通", dl);
        ctx.check("fixed_total_matches", dl["方案成交總額"] === "2400.00 TWD", "2400.00 TWD", dl["方案成交總額"]);
        ctx.item.original_ids = {
          application_id: upgradeInfo.application_id,
          application_version: prog.application_version,
          evaluation_version: prog.evaluation_version,
          package_version_id: prog.package_version_id,
          contract_id: upgradeInfo.contract_id,
          preceding_contract_id: prog.preceding_contract_id,
          signature_id: prog.customer_signature?.id,
          payment_id: prog.payment?.id,
          entitlements: prog.entitlement?.active_ids,
        };
        await ensureVisibleInViewport(progressSection, "UC-04.normal progress section", "start");
        await ctx.after();
      });

      await runItem("UC-04.recovered", async ctx => {
        const [role, path] = ctx.handoff("upgrade");
        await ctx.visit(role, path);
        const progressSection = ctx.page.locator('section[aria-labelledby="subscription-progress"]');
        await progressSection.waitFor();
        await ctx.before();
        const [progRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/subscriptions/applications/${upgradeInfo.application_id}`, "GET")),
          ctx.page.getByRole("button", { name: "重新查詢", exact: true }).click(),
        ]);
        ctx.interact("click", "重新查詢");
        ctx.check("progress_reload_200", progRes.status() === 200, 200, progRes.status());
        const prog = await progRes.json();
        await progressSection.waitFor();
        const selectedList = progressSection.locator('ul[aria-label="申辦的模型"]');
        await selectedList.locator("li").first().waitFor();
        const dl = await readDefinitionList(progressSection.locator("dl"));
        ctx.check("legendflow_acknowledged",
          (dl["LegendFlow 同步"] || "").includes("已收到合成回執") &&
          (dl["LegendFlow 同步"] || "").includes(`synthetic-legendflow:${upgradeInfo.application_id}`),
          "已收到合成回執 + receipt_ref", dl["LegendFlow 同步"]);
        const domSelectedItems = await selectedList.locator("li").allInnerTexts();
        const modelCheck = compareReceiptModelsWithSelection(
          domSelectedItems,
          prog.legendflow?.receipt?.portfolio_refs || [],
          2,
        );
        ctx.check(
          "selected_models_two_in_dom",
          modelCheck.domSelectionValid && modelCheck.domSelectionCount === 2,
          "exactly 2 unique models in ul[aria-label='申辦的模型']",
          { count: modelCheck.domSelectionCount, refs: modelCheck.domSelectionRefs, raw: domSelectedItems },
        );
        // Explicit note: ProgressPanel.tsx renders receipt_ref and original selected models,
        // but does not render legendflow.receipt.portfolio_refs or handoff_id in DOM.
        ctx.check(
          "api_only_receipt_models_match_dom_selection",
          modelCheck.matches,
          modelCheck.domSelectionRefs,
          modelCheck.receiptRefs,
        );
        ctx.check(
          "api_only_handoff_id_matches",
          prog.handoff_id === upgradeInfo.handoff,
          upgradeInfo.handoff,
          prog.handoff_id,
        );
        ctx.item.original_ids = {
          application_id: upgradeInfo.application_id,
          application_version: prog.application_version,
          evaluation_version: prog.evaluation_version,
          package_version_id: prog.package_version_id,
          handoff_id: prog.handoff_id,
          receipt_ref: prog.legendflow?.receipt?.receipt_ref,
          selected_models_in_dom: modelCheck.domSelectionRefs,
          receipt_portfolio_refs: modelCheck.receiptRefs,
          ui_unrendered_fields_checked_via_api: ["legendflow.receipt.portfolio_refs", "handoff_id"],
        };
        await ensureVisibleInViewport(progressSection, "UC-04.recovered progress section", "start");
        await assertInViewport(selectedList, "UC-04.recovered selected models list");
        await ctx.after();
      });

      await runItem("UC-04.exception", async ctx => {
        const delayed = records.dev10?.uc04_delayed;
        if (!delayed?.application_id) {
          ctx.item.original_ids = {
            application_id: upgradeInfo.application_id,
            legendflow_state: "acknowledged",
          };
          ctx.setNotRun(
            "同一合成環境之 upgrade 申辦已完成 LegendFlow 同步回執（acknowledged），且管理端畫面未提供注入同步延遲的控制入口。",
            [
              "未同步／延遲回執狀態之合成申辦案或注入入口（gap: 延遲由 subscriptions delayed 測）",
            ],
          );
          return;
        }
        await ctx.visit("member-a", "/applications");
        await ctx.page.getByLabel("訂閱申辦 ID").waitFor();
        await ctx.before();
        await ctx.page.getByLabel("訂閱申辦 ID").fill(delayed.application_id);
        ctx.interact("fill", "訂閱申辦 ID", delayed.application_id);
        const [progRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/subscriptions/applications/${delayed.application_id}`, "GET")),
          ctx.page.locator("form.lookup button[type='submit']").click(),
        ]);
        ctx.interact("click", "查詢延遲申辦");
        ctx.check("delayed_progress_get_200", progRes.status() === 200, 200, progRes.status());
        const prog = await progRes.json();
        const progressSection = ctx.page.locator('section[aria-labelledby="subscription-progress"]');
        await progressSection.waitFor();
        const dl = await readDefinitionList(progressSection.locator("dl"));
        const delayedCheck = verifyUc04DelayedReadback({
          legendflowState: prog.legendflow?.state,
          receiptRef: prog.legendflow?.receipt?.receipt_ref ?? null,
          domSyncText: dl["LegendFlow 同步"] ?? "",
        });
        ctx.check("delayed_sync_not_completed", delayedCheck.ok, "unknown without receipt", {
          state: prog.legendflow?.state,
          dom: dl["LegendFlow 同步"],
          reasons: delayedCheck.reasons,
        });
        ctx.item.original_ids = {
          application_id: delayed.application_id,
          application_version: prog.application_version,
          evaluation_version: prog.evaluation_version,
          contract_id: delayed.contract_id,
          legendflow_state: prog.legendflow?.state,
          receipt_ref: prog.legendflow?.receipt?.receipt_ref ?? null,
        };
        await ensureVisibleInViewport(progressSection, "UC-04.exception delayed progress", "start");
        await ctx.after();
      });

      // --- UC-05 reads/exception ---
      await runItem("UC-05.entry", async ctx => {
        await openInbox(ctx);
        await ctx.before();
        const { detailStatus, detail } = await searchInboxAndOpen(ctx, records.model.event, records.model.decision);
        ctx.check("decision_detail_200", detailStatus === 200, 200, detailStatus);
        const holdingsDetails = ctx.page.locator(".decision-detail details").filter({ hasText: "前後持倉快照" });
        await holdingsDetails.locator("summary").click();
        ctx.interact("click", "前後持倉快照");
        const detailText = normalizeText(await ctx.page.locator(".decision-detail").innerText());
        ctx.check("event_and_holdings_visible",
          detailText.includes(records.model.event) && detailText.includes("變動前") && detailText.includes("變動後"),
          "event_id + 變動前 + 變動後", detailText.slice(0, 300));
        ctx.check("evidence_sha256_visible",
          detailText.includes(detail.event.payload_sha256),
          detail.event.payload_sha256, "checked in detailText");
        ctx.item.original_ids = {
          decision_case_id: records.model.decision,
          event_id: records.model.event,
          event_version: detail.event?.event_version,
          payload_sha256: detail.event.payload_sha256,
          version: detail.version,
        };
        await ensureVisibleInViewport(holdingsDetails, "UC-05.entry holdings details", "center");
        await ctx.after();
      });

      await runItem("UC-05.normal", async ctx => {
        await openInbox(ctx);
        await ctx.before();
        const { rowCount, detailStatus, detail } = await searchInboxAndOpen(ctx, records.model.event, records.model.decision);
        ctx.check("deduplicated_single_row", rowCount === 1, 1, rowCount);
        ctx.check("decision_detail_200", detailStatus === 200, 200, detailStatus);
        const timelineDetails = ctx.page.locator(".decision-detail details").filter({ hasText: "處理紀錄" });
        await timelineDetails.locator("summary").click();
        ctx.interact("click", "處理紀錄");
        const receiveItems = timelineDetails.locator("ol li").filter({ hasText: "驗證收件" });
        const domReceiveCount = await receiveItems.count();
        ctx.check("single_receive_event_in_dom", domReceiveCount === 1, 1, domReceiveCount);
        ctx.item.original_ids = {
          decision_case_id: records.model.decision,
          event_id: records.model.event,
          event_version: detail.event?.event_version,
          version: detail.version,
          matching_rows: rowCount,
          receive_entries_in_dom: domReceiveCount,
        };
        await ensureVisibleInViewport(timelineDetails, "UC-05.normal timeline details", "center");
        await assertInViewport(receiveItems.first(), "UC-05.normal 驗證收件 row");
        await ctx.after();
      });

      await runItem("UC-05.exception", async ctx => {
        await openInbox(ctx);
        await ctx.before();
        const { detailStatus, detail } = await searchInboxAndOpen(ctx, records.conflict.event, records.conflict.decision);
        ctx.check("conflict_detail_200", detailStatus === 200, 200, detailStatus);
        const detailPanel = ctx.page.locator(".decision-detail");
        const detailText = normalizeText(await detailPanel.innerText());
        ctx.check("quarantine_banner_visible",
          detailText.includes("異 hash 隔離中") && detailText.includes("異 hash 隔離回執") &&
          detailText.includes("待研究主管核對"),
          "異 hash 隔離中 / 待研究主管核對", detailText.slice(0, 300));
        const actionSelect = ctx.page.locator("form .decision-command select");
        let hasTake = false;
        if ((await actionSelect.count()) > 0) {
          const opts = await actionSelect.first().locator("option").allInnerTexts();
          hasTake = opts.some(text => text.includes("接手開案"));
        }
        ctx.check("analyst_cannot_take_quarantined", !hasTake, false, hasTake);
        ctx.item.original_ids = {
          decision_case_id: records.conflict.decision,
          event_id: records.conflict.event,
          event_version: detail.event?.event_version,
          conflict_count: detail.conflicts?.length ?? 0,
          version: detail.version,
        };
        await ensureVisibleInViewport(detailPanel, "UC-05.exception detail panel", "start");
        await ctx.after();
      });

      // --- UC-06 reads/positive ---
      const draftCaseId = records.draft;

      await runItem("UC-06.entry", async ctx => {
        await ctx.visit("analyst", "/reviews");
        await ctx.page.locator("#review-queue-title").waitFor();
        const queueRowsLocator = ctx.page.locator(".m06-table-scroll tbody tr");
        await queueRowsLocator.first().waitFor();
        await ctx.before();
        const queueRows = await queueRowsLocator.evaluateAll(trs =>
          trs.map(tr => {
            const th = tr.querySelector("th");
            const idText = (th?.childNodes[0]?.textContent || th?.textContent || "").trim();
            const tds = tr.querySelectorAll("td");
            return {
              id: idText,
              state: (tds[0]?.textContent || "").trim(),
              assignee: (tds[1]?.textContent || "").trim(),
            };
          }),
        );
        const draftRow = queueRowsLocator.filter({ hasText: draftCaseId });
        await draftRow.first().waitFor();
        await ensureVisibleInViewport(draftRow.first(), "UC-06.entry draft row", "center");
        await ctx.extra("draft-row");
        const draftRowMeta = queueRows.find(r => r.id === draftCaseId);
        ctx.check("draft_row_present_in_queue", Boolean(draftRowMeta), draftCaseId, draftRowMeta ?? null);
        ctx.check("draft_row_is_assigned",
          Boolean(draftRowMeta?.assignee) && draftRowMeta.assignee !== "未指派",
          "assigned actor id", draftRowMeta?.assignee);

        const [caseRes, wsRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/review-cases/${draftCaseId}`, "GET")),
          ctx.page.waitForResponse(
            res => new URL(res.url()).pathname === `/api/v1/review-cases/${draftCaseId}/research-workbench` &&
              res.request().method() === "GET",
          ),
          draftRow.first().getByRole("button", { name: "開啟", exact: true }).click(),
        ]);
        ctx.interact("click", "開啟覆核案件", draftCaseId);
        await ctx.page.waitForURL(url => url.hash === `#/reviews/${draftCaseId}`);
        ctx.check("review_case_get_200", caseRes.status() === 200, 200, caseRes.status());
        ctx.check("workspace_get_200", wsRes.status() === 200, 200, wsRes.status());
        const caseBody = await caseRes.json();
        const ws = await wsRes.json();
        ctx.check("draft_assignee_matches_analyst",
          Boolean(ws.assignee_id) && draftRowMeta?.assignee === ws.assignee_id,
          ws.assignee_id, draftRowMeta?.assignee);
        await ctx.page.locator("#research-workbench-title").waitFor();
        const dlBtn = ctx.page.getByRole("button", { name: "下載原研究文件", exact: true });
        await dlBtn.waitFor();
        const [download] = await Promise.all([
          ctx.page.waitForEvent("download"),
          dlBtn.click(),
        ]);
        ctx.interact("click", "下載原研究文件");
        const { sha256, bytes } = await readStreamSha256(download);
        const sourceSha = ws.source_artifact?.sha256 || ws.source_ref?.checksum_sha256;
        ctx.check("downloaded_source_sha_matches", sha256 === sourceSha, sourceSha, sha256);

        const nonSelfAssigned = queueRows.filter(r => r.assignee !== ws.assignee_id);
        const unassignedCount = queueRows.filter(r => r.assignee === "未指派").length;
        ctx.item.original_ids = {
          review_case_id: draftCaseId,
          review_case_version: caseBody.version,
          assignee_id: ws.assignee_id,
          source_artifact_id: ws.source_artifact?.id,
          source_sha256: sourceSha,
          downloaded_bytes: bytes,
          queue_total_rows: queueRows.length,
          queue_non_self_assigned_rows: nonSelfAssigned.length,
          queue_unassigned_rows: unassignedCount,
        };
        await ensureVisibleInViewport(ctx.page.locator("#research-workbench-title"), "UC-06.entry workbench", "start");
        await ctx.after();

        if (nonSelfAssigned.length > 0) {
          throw new ProductDefectError(
            `預期「只見本人受派原稿」，但 /reviews 佇列共顯示 ${queueRows.length} 筆，其中 ${nonSelfAssigned.length} 筆非本人受派（含 ${unassignedCount} 筆「未指派」）；AgoraReviewService.list_review_cases 僅依 tenant_id 篩選，未依 analyst 的 assignee_id 過濾。`,
            {
              productCard: "M06-AGORA-REVIEW / UX4-RESEARCH",
              productFile: "apps/api/src/modules/agora_review/service.py",
              devFixCommit: "未修正（截至 dev，list_review_cases 仍僅依 tenant_id 篩選，未限制 analyst 只見本人受派案件）",
              expected: "只見本人受派原稿（/reviews 佇列全列指派人皆為本人）",
              actual: `佇列共 ${queueRows.length} 筆，其中 ${nonSelfAssigned.length} 筆非本人受派（含 ${unassignedCount} 筆未指派）`,
            },
          );
        }
        ctx.check("queue_only_self_assigned", nonSelfAssigned.length === 0, 0, nonSelfAssigned.length);
      });

      await runItem("UC-06.normal", async ctx => {
        const [role, path] = ctx.handoff("draft");
        await ctx.visit(role, path);
        await ctx.page.locator("#research-workbench-title").waitFor();
        await ctx.page.locator("input[name='title']").waitFor();
        await ctx.before();

        const v1Path = join(uploadDir, "research-v1.md");
        const v1Content = "# 合成研究初版 v1\n\n- 指標: 100\n- 結論: 初步正向觀察\n";
        writeFileSync(v1Path, v1Content, "utf8");
        await ctx.page.locator("input[name='title']").fill("合成 UC-06 研究報告");
        ctx.interact("fill", "報告標題", "合成 UC-06 研究報告");
        await ctx.page.locator("input[name='file']").setInputFiles(v1Path);
        ctx.interact("file_upload", "編修文件", "research-v1.md");
        await ctx.page.locator("textarea[name='change_summary']").fill("建立 UC-06 初版 UTF-8 稿");
        ctx.interact("fill", "修改摘要");
        await ctx.page.locator("textarea[name='signal_text']").fill("合成初版訊號 v1");
        ctx.interact("fill", "對客訊號草案");

        const [postRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/review-cases/${draftCaseId}/research-versions`, "POST")),
          ctx.page.getByRole("button", { name: "上傳並建立新版本", exact: true }).click(),
        ]);
        ctx.interact("click", "上傳並建立新版本");
        ctx.check("upload_v1_201", postRes.status() === 201, 201, postRes.status());
        const ws = await postRes.json();
        const v1Entry = (ws.versions || []).find(v => v.version_number === 1) || ws.versions?.[0];
        uploadedReportId = ws.report?.id;
        v1VersionId = v1Entry?.id;
        v1Digest = v1Entry?.report_content_sha256;
        const originPanel = ctx.page.locator("section.panel").filter({ hasText: "決策與研究依據" }).first();
        await originPanel.waitFor();
        const originDl = await readDefinitionList(originPanel.locator("dl.research-facts").first());
        const domSourceSha = originDl["來源 SHA-256"] || "";
        ctx.check(
          "source_sha256_visible_in_dom",
          /^[0-9a-f]{64}$/.test(domSourceSha),
          "64-hex 來源 SHA-256 in DOM",
          domSourceSha,
        );
        const evidenceDetails = ctx.page.locator("details").filter({ hasText: "訊號、版次與覆核證據" });
        await evidenceDetails.locator("summary").click();
        ctx.interact("click", "訊號、版次與覆核證據");
        const evidenceDl = await readDefinitionList(evidenceDetails.locator("dl.research-facts").first());
        const domV1Sha = evidenceDl["文件 SHA-256"] || "";
        ctx.check(
          "v1_digest_visible_in_dom",
          /^[0-9a-f]{64}$/.test(domV1Sha) && domV1Sha === v1Digest,
          v1Digest,
          domV1Sha,
        );
        ctx.check(
          "v1_digest_differs_from_source_in_dom",
          domV1Sha !== domSourceSha,
          "DOM 文件 SHA-256 !== DOM 來源 SHA-256",
          { dom_source_sha256: domSourceSha, dom_v1_sha256: domV1Sha },
        );
        ctx.item.original_ids = {
          review_case_id: draftCaseId,
          report_id: uploadedReportId,
          report_version_id: v1VersionId,
          version: v1Entry?.version ?? 1,
          version_number: v1Entry?.version_number ?? 1,
          report_content_sha256: domV1Sha,
          source_sha256: domSourceSha,
        };
        await ensureVisibleInViewport(evidenceDetails, "UC-06.normal v1 evidence details", "center");
        await assertInViewport(evidenceDetails.locator("code").filter({ hasText: domV1Sha }), "UC-06.normal v1 digest");
        await ctx.after();
      });

      // --- UC-07 reads/positive/gap (BEFORE X6 revocation!) ---
      const modelInfo = records.model;
      let modelReportId = null;

      await runItem("UC-07.entry", async ctx => {
        const [role, path] = ctx.handoff("signed");
        let versionBody = null;
        const [verRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/report-versions/${modelInfo.version}`, "GET")),
          ctx.visit(role, path),
        ]);
        ctx.check("report_version_get_200", verRes.status() === 200, 200, verRes.status());
        versionBody = await verRes.json();
        modelReportId = versionBody.report_id;
        await ctx.page.locator("#sign-confirm-title").waitFor();
        await ctx.before();

        const dl = await readDefinitionList(ctx.page.locator(".m07-panel dl"));
        ctx.check("exact_version_shown",
          (dl["將簽的精確版本"] || "").startsWith(modelInfo.version + "（"),
          modelInfo.version, dl["將簽的精確版本"]);
        ctx.check("content_hash_matches", dl["內容雜湊"] === modelInfo.report_sha256, modelInfo.report_sha256, dl["內容雜湊"]);
        ctx.check("bundle_hash_matches", dl["訊息包雜湊"] === modelInfo.bundle, modelInfo.bundle, dl["訊息包雜湊"]);
        ctx.check("decision_event_matches",
          (dl["已簽決策事件"] || "").includes(modelInfo.event),
          modelInfo.event, dl["已簽決策事件"]);
        const signDisabled = await ctx.page.locator(".m07-panel button").filter({ hasText: "確認簽署" }).isDisabled();
        ctx.check("already_signed_cannot_resign", signDisabled, true, signDisabled);
        await ctx.page.getByRole("button", { name: "查看所有報告版本", exact: true }).click();
        ctx.interact("click", "查看所有報告版本");
        await ctx.page.waitForURL(url => url.hash === `#/reports/${modelReportId}/versions`);
        await ctx.page.locator("#version-list").waitFor();
        ctx.item.original_ids = {
          report_id: modelReportId,
          report_version_id: modelInfo.version,
          version: versionBody.version,
          version_number: versionBody.version_number,
          signature_id: modelInfo.signature,
          bundle_manifest_sha256: modelInfo.bundle,
          report_content_sha256: modelInfo.report_sha256,
        };
        await ensureVisibleInViewport(ctx.page.locator("#version-list"), "UC-07.entry version list", "start");
        await ctx.after();
      });

      await runItem("UC-07.normal", async ctx => {
        const [audRole, audPath] = ctx.handoff("audience");
        const [pubRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/publications/${modelInfo.publication}`, "GET")),
          ctx.visit(audRole, audPath),
        ]);
        ctx.check("publication_get_200", pubRes.status() === 200, 200, pubRes.status());
        const pub = await pubRes.json();
        await ctx.page.getByRole("heading", { name: `原發布 ${modelInfo.publication}`, exact: true }).waitFor();
        await ctx.before();

        const origText = normalizeText(await ctx.page.locator('article[aria-labelledby="original-heading"]').innerText());
        ctx.check("publication_state_and_audience",
          origText.includes("狀態：published") && origText.includes("受眾人數：1") &&
          origText.includes(`報告版本：${modelInfo.version}`),
          `published / 1 / ${modelInfo.version}`, origText);
        ctx.check("publication_signature_and_snapshot",
          pub.signature_id === modelInfo.signature && pub.audience_snapshot_id === modelInfo.audience,
          { signature: modelInfo.signature, audience: modelInfo.audience },
          { signature: pub.signature_id, audience: pub.audience_snapshot_id });

        ctx.expectHttpStatus("GET", `/api/v1/report-versions/${modelInfo.version}`, 403);
        const [deniedSignRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/report-versions/${modelInfo.version}`, "GET")),
          ctx.page.getByRole("button", { name: "開啟發布報告", exact: true }).click(),
        ]);
        ctx.interact("click", "開啟發布報告");
        ctx.check("service_agent_sign_denied_403", deniedSignRes.status() === 403, 403, deniedSignRes.status());
        await ctx.page.waitForURL(url => url.hash === `#/report-versions/${modelInfo.version}/sign`);
        const [signVerRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/report-versions/${modelInfo.version}`, "GET")),
          ctx.visit("analyst-reviewer", `/report-versions/${modelInfo.version}/sign`),
        ]);
        ctx.check("sign_version_get_200", signVerRes.status() === 200, 200, signVerRes.status());
        const signVer = await signVerRes.json();
        await ctx.page.locator("#sign-confirm-title").waitFor();
        const signDl = await readDefinitionList(ctx.page.locator(".m07-panel dl"));
        ctx.check("sign_content_hash_matches",
          signDl["內容雜湊"] === modelInfo.report_sha256,
          modelInfo.report_sha256, signDl["內容雜湊"]);
        ctx.check("sign_bundle_hash_matches",
          signDl["訊息包雜湊"] === modelInfo.bundle,
          modelInfo.bundle, signDl["訊息包雜湊"]);
        const signDisabled = await ctx.page.locator(".m07-panel button").filter({ hasText: "確認簽署" }).isDisabled();
        ctx.check("sign_button_disabled", signDisabled, true, signDisabled);
        await ensureVisibleInViewport(ctx.page.locator(".m07-panel"), "UC-07.normal sign panel", "start");
        await ctx.extra("sign");

        const [delRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth("/api/v1/deliveries", "GET")),
          ctx.visit("delivery-operator", `/deliveries?publication=${encodeURIComponent(modelInfo.publication)}`),
        ]);
        ctx.check("deliveries_get_200", delRes.status() === 200, 200, delRes.status());
        const delPage = await delRes.json();
        await ctx.page.getByLabel("會員 ID").fill(records.standard.customer_id);
        ctx.interact("fill", "會員 ID", records.standard.customer_id);
        const delRows = ctx.page.locator("table tbody tr");
        await delRows.first().waitFor();
        const delRowCount = await delRows.count();
        ctx.check("unique_delivery_row_for_publication_and_member", delRowCount === 1, 1, delRowCount);
        const filterSummary = normalizeText(await ctx.page.locator("section.panel").first().innerText());
        ctx.check("delivery_summary_unique_delivered",
          filterSummary.includes(`發布 ${modelInfo.publication}`) &&
          filterSummary.includes("共 1 筆") &&
          filterSummary.includes("已送達 1") &&
          filterSummary.includes("未知 0") &&
          filterSummary.includes("失敗 0"),
          `發布 ${modelInfo.publication} / 共 1 筆 / 未知 0 / 失敗 0 / 已送達 1`,
          filterSummary);
        const singleRowText = normalizeText(await delRows.first().innerText());
        ctx.check("target_row_delivered_in_dom",
          singleRowText.includes(modelInfo.publication) &&
          singleRowText.includes(modelInfo.delivery) &&
          singleRowText.includes(records.standard.customer_id.slice(0, 8)) &&
          singleRowText.includes("已送達"),
          `${modelInfo.publication} / ${modelInfo.delivery} / 已送達`,
          singleRowText);
        const memberDeliveriesSameContent = (delPage.items || []).filter(r =>
          r.customer_id === records.standard.customer_id &&
          (r.publication_id === modelInfo.publication || r.content_sha256 === modelInfo.content),
        );
        const uniquePubIds = [...new Set(memberDeliveriesSameContent.map(r => r.publication_id))];
        ctx.check("single_publication_for_member_content",
          uniquePubIds.length === 1 && uniquePubIds[0] === modelInfo.publication,
          [modelInfo.publication], uniquePubIds);
        const deliveryObj = (delPage.items || []).find(r => r.id === modelInfo.delivery);
        ctx.item.original_ids = {
          report_version_id: modelInfo.version,
          report_version: signVer.version,
          report_version_number: signVer.version_number,
          signature_id: modelInfo.signature,
          publication_id: modelInfo.publication,
          publication_version: pub.version,
          audience_snapshot_id: modelInfo.audience,
          delivery_id: modelInfo.delivery,
          delivery_version: deliveryObj?.version ?? 1,
          customer_id: records.standard.customer_id,
          matching_delivery_rows_in_dom: delRowCount,
          unique_publication_ids: uniquePubIds,
        };
        const filterPanel = ctx.page.locator("section.panel").first();
        await ensureVisibleInViewport(filterPanel, "UC-07.normal filter summary", "start");
        await assertInViewport(delRows.first(), "UC-07.normal single delivered row");
        await ctx.after();
      });

      await runItem("UC-07.recovered", async ctx => {
        const [verRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/report-versions/${modelInfo.version}`, "GET")),
          ctx.visit("analyst-reviewer", `/report-versions/${modelInfo.version}/sign`),
        ]);
        ctx.check("report_version_get_200", verRes.status() === 200, 200, verRes.status());
        const ver = await verRes.json();
        await ctx.page.locator("#sign-confirm-title").waitFor();
        await ctx.page.locator(".m07-panel dl").waitFor();
        const signDl = await readDefinitionList(ctx.page.locator(".m07-panel dl"));
        ctx.check("sign_page_version_in_dom",
          signDl["將簽的精確版本"] === `${modelInfo.version}（v${ver.version_number}）`,
          `${modelInfo.version}（v${ver.version_number}）`, signDl["將簽的精確版本"]);
        ctx.check("sign_page_bundle_sha256_in_dom",
          signDl["訊息包雜湊"] === modelInfo.bundle,
          modelInfo.bundle, signDl["訊息包雜湊"]);
        ctx.check("sign_page_content_sha256_in_dom",
          signDl["內容雜湊"] === modelInfo.report_sha256,
          modelInfo.report_sha256, signDl["內容雜湊"]);
        await ensureVisibleInViewport(ctx.page.locator(".m07-panel"), "UC-07.recovered sign page", "start");
        await ctx.before();

        // Explicit note: SignatureConfirmation.tsx does not render signature_id or signed_file_sha256 in DOM.
        ctx.check("api_only_signature_id_matches", ver.signature_id === modelInfo.signature, modelInfo.signature, ver.signature_id);
        ctx.check("api_only_signed_file_sha256_matches", ver.signed_file_sha256 === modelInfo.signed_sha256, modelInfo.signed_sha256, ver.signed_file_sha256);
        ctx.check("api_only_state_signed", ver.state === "signed", "signed", ver.state);

        await ctx.page.getByRole("button", { name: "查看所有報告版本", exact: true }).click();
        ctx.interact("click", "查看所有報告版本");
        await ctx.page.locator("#version-list").waitFor();
        const targetRow = ctx.page.locator(".m07-timeline li").filter({
          has: ctx.page.locator("strong", { hasText: new RegExp(`^v${ver.version_number}$`) }),
        });
        await targetRow.first().waitFor();
        const targetCount = await targetRow.count();
        ctx.check("target_version_row_unique", targetCount === 1, 1, targetCount);
        const ariaCurrent = await targetRow.first().getAttribute("aria-current");
        ctx.check("target_version_row_aria_current", ariaCurrent === "step", "step", ariaCurrent);
        const rowText = normalizeText(await targetRow.first().innerText());
        ctx.check("target_version_row_signed_in_dom",
          rowText.includes(`v${ver.version_number}`) && rowText.includes("目前階段：signed"),
          `v${ver.version_number} / 目前階段：signed`, rowText);
        ctx.check("target_version_row_hash_prefix_in_dom",
          rowText.includes(ver.report_content_sha256.slice(0, 12)),
          ver.report_content_sha256.slice(0, 12), rowText);
        ctx.item.original_ids = {
          report_version_id: modelInfo.version,
          version: ver.version,
          version_number: ver.version_number,
          signature_id: ver.signature_id,
          signed_file_sha256: ver.signed_file_sha256,
          bundle_manifest_sha256: ver.bundle_manifest_sha256,
          state: ver.state,
          ui_unrendered_fields_checked_via_api: ["signature_id", "signed_file_sha256"],
        };
        await ensureVisibleInViewport(targetRow.first(), "UC-07.recovered target version row", "center");
        await ctx.after();
      });

      await runItem("UC-07.return", async ctx => {
        const failedSig = records.dev10?.uc07_failed_sig;
        if (!failedSig?.report_version_id) {
          ctx.item.original_ids = {
            model_report_version_id: modelInfo.version,
            model_signature_id: modelInfo.signature,
          };
          ctx.setNotRun(
            "本合成環境未預置未簽版之取消簽署／簽署失敗案件（依任務規格：UC-07.return 目前沒有預置取消案，不得推定通過）。",
            [
              "未簽版之取消簽署或簽署失敗合成案例與獲准簽署操作人員情境（gap: 本輪未預置取消案，待獲准簽署操作人員及失敗情境）",
            ],
          );
          return;
        }
        const [rvRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/report-versions/${failedSig.report_version_id}`, "GET")),
          ctx.visit("analyst-signer", `/report-versions/${failedSig.report_version_id}/sign`),
        ]);
        ctx.check("failed_sig_version_get_200", rvRes.status() === 200, 200, rvRes.status());
        const rvBody = await rvRes.json();
        const details = ctx.page.locator('.m07-panel[aria-labelledby="sign-confirm-title"] dl');
        await details.waitFor();
        const fields = await readDefinitionList(details);
        const expected = `${failedSig.report_version_id}（v${failedSig.version_number}）`;
        ctx.check("failed_version_visible", fields["將簽的精確版本"] === expected, expected, fields["將簽的精確版本"]);
        await ctx.before();
        const [pubRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth("/api/v1/publications", "GET")),
          ctx.visit("service-agent", "/publications/synthetic-id"),
        ]);
        ctx.check("publications_get_200", pubRes.status() === 200, 200, pubRes.status());
        const pubBody = await pubRes.json();
        const sigCheck = checkUc07Readback(failedSig, rvBody, modelInfo, pubBody);
        const table = ctx.page.getByRole("table", { name: "發布清單", exact: true });
        await table.waitFor();
        const rows = table.locator("tbody tr");
        assert.equal(await rows.count(), pubBody.items.length);
        const control = rows.filter({ hasText: modelInfo.publication });
        assert.equal(await control.count(), 1);
        await control.locator("summary").click();
        ctx.interact("click", "簽署與受眾快照");
        const proof = normalizeText(await control.innerText());
        ctx.check("signed_control_visible",
          proof.includes(`報告版本 ${modelInfo.version}`) && proof.includes(`簽署 ${modelInfo.signature}`),
          `${modelInfo.version} / ${modelInfo.signature}`, proof);
        await ensureVisibleInViewport(control, "UC-07.return signed control", "center");
        ctx.check("failed_sig_creates_no_publication", sigCheck.ok, "unsigned / 0 publications", sigCheck);
        ctx.item.original_ids = {
          report_version_id: failedSig.report_version_id,
          signature_request_id: failedSig.signature_request_id,
          model_report_version_id: modelInfo.version,
          model_signature_id: modelInfo.signature,
          callback_status: failedSig.callback_status,
          callback_receipt_status: failedSig.callback_receipt_status,
          callback_receipt_id: failedSig.callback_receipt_id,
          callback_event_id: failedSig.callback_event_id,
          callback_exchange: failedSig.exchange,
          callback_audit_reason: failedSig.callback_audit_reason,
          publications_for_version: sigCheck.publicationsForVersion,
          version: rvBody.version,
          version_number: rvBody.version_number,
        };
        await ctx.after();
      });
    }

    // =================================================================
    // PHASE B: RETURNS, WITHDRAWALS, MUTATIONS & RECOVERY
    // =================================================================

    // --- UC-01 return / recovered ---
    await runItem("UC-01.return", async ctx => {
      await ctx.visit("cms-operator", `/customers/${reg0.customer}`);
      await ctx.page.locator(".m01-eyebrow").filter({ hasText: "Customer 360" }).waitFor();
      const { body: beforeReg } = await openRegistrationReceipt(ctx, reg0.registration);
      const section = ctx.page.locator('section[aria-labelledby="legendflow-receipt-title"]');
      const beforeDl = await readDefinitionList(section.locator(".m01-detail-list"));
      await ctx.before();

      await section.getByLabel("欄位代碼（以逗號分隔）").fill("risk_tolerance");
      ctx.interact("fill", "欄位代碼（以逗號分隔）", "risk_tolerance");
      await section.getByLabel("原因代碼").fill("source_data_inconsistent");
      ctx.interact("fill", "原因代碼", "source_data_inconsistent");

      let postSeen = false;
      const postPromise = ctx.page.waitForResponse(res => {
        const hit = new URL(res.url()).pathname === `/api/v1/legendflow/registrations/${reg0.registration}/correction-requests` &&
          res.request().method() === "POST";
        if (hit) postSeen = true;
        return hit;
      });
      const reloadPromise = ctx.page.waitForResponse(res =>
        postSeen &&
        new URL(res.url()).pathname === `/api/v1/legendflow/registrations/${reg0.registration}` &&
        res.request().method() === "GET",
      );
      await section.getByRole("button", { name: "送出更正要求", exact: true }).click();
      ctx.interact("click", "送出更正要求");
      const postRes = await postPromise;
      ctx.check("correction_post_202", postRes.status() === 202, 202, postRes.status());
      const correctionBody = await postRes.json();
      const correctionId = correctionBody.id;
      const reloadRes = await reloadPromise;
      ctx.check("reload_get_200", reloadRes.status() === 200, 200, reloadRes.status());
      await ctx.page.waitForTimeout(300);

      const afterDl = await readDefinitionList(section.locator(".m01-detail-list"));
      ctx.check("original_answers_preserved",
        afterDl["問卷版本"] === beforeDl["問卷版本"] && afterDl["問卷雜湊"] === beforeDl["問卷雜湊"],
        { version: beforeDl["問卷版本"], sha256: beforeDl["問卷雜湊"] },
        { version: afterDl["問卷版本"], sha256: afterDl["問卷雜湊"] });
      ctx.item.original_ids = {
        customer_id: reg0.customer,
        registration_id: reg0.registration,
        correction_request_id: correctionId,
        original_answers_version: beforeReg.answers_version,
        original_answer_sha256: beforeReg.answer_sha256,
      };
      await ctx.after();

      const visibleText = await section.innerText();
      if (!visibleText.includes(correctionId)) {
        throw new ProductDefectError(
          `更正要求已送出（POST 202，correction_request_id=${correctionId}），但畫面未顯示任何更正回執或 ID（LegendFlowRegistrationReceipt 捨棄 POST 202 回應）。`,
          {
            productCard: "UX4-PROFILE",
            productFile: "apps/admin/src/features/customer_identity_application/LegendFlowRegistrationReceipt.tsx",
            devFixCommit: "2dadb61e / b2431440 (UX5-PROFILE-DEV / UX5-PROFILE-DEV-2)",
            expected: `畫面應顯示更正要求回執 ${correctionId}`,
            actual: "畫面與送出前相同，無更正回執文字或 ID",
          },
        );
      }
      ctx.check("correction_receipt_visible", visibleText.includes(correctionId), correctionId, "visible");
    });

    await runItem("UC-01.recovered", async ctx => {
      const replay = records.dev10?.uc01_replay;
      if (!replay?.registration_id) {
        ctx.item.original_ids = {
          customer_id: reg0.customer,
          registration_id: reg0.registration,
        };
        ctx.setNotRun(
          "管理端 F13 畫面未提供 LegendFlow 註冊事件重送（webhook replay）操作介面；POST /api/v1/webhooks/legendflow/registrations 為外部 legendflow-adapter 入口，依規不得僅由 API 冒充畫面通過。",
          [
            "網站端授權之重送觸發入口或測試介面（gap: 重送及重複聯絡由 profile API 驗，網站待授權）",
            "不直接改寫儲存狀態或以 API 重送折抵畫面操作",
          ],
        );
        return;
      }
      await openCustomerSearch(ctx);
      await ctx.before();
      const searchRows = await ctx.page.locator("tbody tr").filter({ hasText: reg0.customer }).count();
      await searchAndOpenCustomer(ctx, reg0.customer);
      const { status, body } = await openRegistrationReceipt(ctx, reg0.registration);
      ctx.check("replay_receipt_get_200", status === 200, 200, status);
      assert.equal(replay.registration_id, reg0.registration);
      assert.equal(body.id, reg0.registration);
      assert.equal(body.customer_id, replay.before_customer_id);
      assert.equal(String(body.answers_version), String(replay.answers_version));
      assert.equal(body.answer_sha256, replay.answer_sha256);
      const section = ctx.page.locator('section[aria-labelledby="legendflow-receipt-title"]');
      const dl = await readDefinitionList(section.locator(".m01-detail-list"));
      const replayCheck = verifyUc01ReplayReadback({
        beforeCustomerId: replay.before_customer_id,
        afterCustomerId: dl["客戶"],
        searchRowCount: searchRows,
        beforeAnswersVersion: replay.answers_version,
        afterAnswersVersion: dl["問卷版本"],
        beforeAnswerSha: replay.answer_sha256,
        afterAnswerSha: dl["問卷雜湊"],
        replayMeta: replay,
      });
      ctx.check("replay_preserves_customer_and_answers", replayCheck.ok, "1 customer / unchanged answers", {
        searchRows,
        customer: dl["客戶"],
        answersVersion: dl["問卷版本"],
        reasons: replayCheck.reasons,
      });
      ctx.item.original_ids = {
        customer_id: reg0.customer,
        registration_id: reg0.registration,
        before_customer_id: replay.before_customer_id,
        after_customer_id: dl["客戶"],
        answers_version: replay.answers_version,
        answer_sha256: replay.answer_sha256,
        replay_status: replay.replay_status,
        replay_outcome: replay.replay_outcome,
        replay_event_id: replay.replay_event_id,
        replay_exchange: replay.exchange,
        event_version: body.event_version,
      };
      await ensureVisibleInViewport(section, "UC-01.recovered receipt", "start");
      await ctx.after();
    });

    if (scope === "uc01-uc07") {
      // --- UC-02 return / recovered ---
      const catValid = records.catalog[1];
      await runItem("UC-02.return", async ctx => {
        await ctx.visit("compliance-reviewer", "/catalog");
        await ctx.page.locator("#portfolio-catalog-title").waitFor();
        const row = ctx.page.locator("table.data tbody tr").filter({ hasText: "快照 v2" }).first();
        await row.waitFor();
        const evidenceRow = row.locator("xpath=following-sibling::tr[1]");
        await evidenceRow.locator("summary").click();
        ctx.interact("click", "核對來源、績效與對客說明 (退修前)");
        const beforeDl = await readDefinitionList(evidenceRow.locator("dl"));
        await ctx.before();

        const reason = "source_or_description_correction";
        ctx.page.once("dialog", async dialog => {
          ctx.interact("dialog", "window.prompt", reason);
          await dialog.accept(reason);
        });
        const [reviewRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/catalog/portfolios/${catValid.id}/reviews`, "POST")),
          row.getByRole("button", { name: "退回補正", exact: true }).click(),
        ]);
        ctx.interact("click", "退回補正");
        ctx.check("catalog_return_200", reviewRes.status() === 200, 200, reviewRes.status());
        const body = await reviewRes.json();
        await ctx.page.waitForTimeout(250);
        const updatedRow = ctx.page.locator("table.data tbody tr").filter({ hasText: "快照 v2" }).first();
        const updatedEvidence = updatedRow.locator("xpath=following-sibling::tr[1]");
        await updatedEvidence.locator("summary").click().catch(() => {});
        const rowText = normalizeText(await updatedRow.innerText());
        const fullText = normalizeText(await ctx.page.locator(".catalog-workbench").innerText());
        ctx.check("state_changes_requested",
          body.listing_state === "changes_requested" && rowText.includes("已退修"),
          "changes_requested / 已退修", `${body.listing_state} / ${rowText}`);
        ctx.check("disclosure_version_preserved",
          fullText.includes(beforeDl["說明與風險揭露版次"]),
          beforeDl["說明與風險揭露版次"], "checked in workbench");
        ctx.item.original_ids = {
          catalog_id: catValid.id,
          snapshot_version: 2,
          version: body.version,
          return_reason_code: reason,
        };
        await ctx.after();

        if (!fullText.includes(reason)) {
          throw new ProductDefectError(
            `型錄退回補正已寫入（POST 200，listing_state=changes_requested，reason_code=${reason}），但 CatalogWorkbench.tsx 未於畫面顯示審查紀錄或退修理由。`,
            {
              productCard: "UX4-CATALOG",
              productFile: "apps/admin/src/features/catalog/CatalogWorkbench.tsx",
              devFixCommit: "8908fc66 (UX5-CATALOG-DEV-3)",
              expected: `畫面應顯示退修理由 ${reason}`,
              actual: "僅顯示「已退修」，無退修理由或 reviews 紀錄",
            },
          );
        }
        ctx.check("return_reason_visible", fullText.includes(reason), reason, "visible");
      });

      await runItem("UC-02.recovered", async ctx => {
        const cand = records.dev10?.uc02_v3;
        if (!cand?.id || !cand?.prior_approved_id || !cand?.portfolio_ref) {
          ctx.item.original_ids = {
            catalog_id_v1: records.catalog[0].id,
            catalog_id_v2: records.catalog[1].id,
          };
          ctx.setNotRun(
            "同一合成環境僅預置 v1（quarantined）與 v2（已於 UC-02.return 退修），管理端 F02 無 Pantheon 新版 snapshot intake 介面可建立同系舊版核准與新版再核上架，亦無前版已上架對照可驗證暫停不回舊版。",
            [
              "Pantheon 同系已核准舊版與新版 snapshot（gap: 來源限合成 intake，非 Pantheon 實接）",
            ],
          );
          return;
        }
        const readMemberCatalog = async label => {
          await ctx.visit("member-a", "/applications");
          const [catRes, fetched] = await Promise.all([
            ctx.page.waitForResponse(
              matchAuth("/api/v1/member/catalog/portfolios", "GET"),
              { timeout: 15000 },
            ),
            ctx.page.evaluate(async () => {
              const controller = new AbortController();
              const timer = setTimeout(() => controller.abort(), 10000);
              try {
                const resp = await fetch("/api/v1/member/catalog/portfolios", {
                  headers: { Authorization: "Bearer synthetic-member-a" },
                  credentials: "same-origin",
                  signal: controller.signal,
                });
                const text = await resp.text();
                return { status: resp.status, text };
              } finally {
                clearTimeout(timer);
              }
            }),
          ]);
          assert.equal(fetched.status, 200);
          ctx.check(`member_catalog_${label}_200`, catRes.status() === 200 && fetched.status === 200, 200, catRes.status());
          const body = JSON.parse(fetched.text);
          return (body.items || []).filter(item => item.portfolio_ref === cand.portfolio_ref).map(item => item.id);
        };

        const candVer = cand.snapshot_version;
        const catalogRowCand = ctxPage => ctxPage.locator("table.data tbody tr").filter({ hasText: `快照 v${candVer}` });
        const reviewCand = async (role, buttonLabel, reasonCode) => {
          await ctx.visit(role, "/catalog");
          await ctx.page.locator("#portfolio-catalog-title").waitFor();
          const row = catalogRowCand(ctx.page).first();
          await row.waitFor();
          const btn = row.getByRole("button", { name: buttonLabel, exact: true });
          await btn.waitFor();
          ctx.page.once("dialog", async dialog => {
            ctx.interact("dialog", "window.prompt", `${role}: ${reasonCode}`);
            await dialog.accept(reasonCode);
          });
          const [reviewRes] = await Promise.all([
            ctx.page.waitForResponse(matchAuth(`/api/v1/catalog/portfolios/${cand.id}/reviews`, "POST")),
            btn.click(),
          ]);
          ctx.interact("click", `${buttonLabel} (v${candVer} ${role})`);
          ctx.check(`catalog_v${candVer}_${role}_200`, reviewRes.status() === 200, 200, reviewRes.status());
          return reviewRes.json();
        };

        const memberBefore = await readMemberCatalog("before_approve");
        ctx.check(
          "member_visible_before_approve",
          memberBefore.includes(cand.prior_approved_id) && !memberBefore.includes(cand.id),
          [cand.prior_approved_id],
          memberBefore,
        );

        await ctx.visit("product-operator", "/catalog");
        await ctx.page.locator("#portfolio-catalog-title").waitFor();
        await ctx.before();
        await reviewCand("product-operator", "產品核對完成", "uc02_dev10_product");
        await reviewCand("research-supervisor", "研究核對完成", "uc02_dev10_research");
        const approvedCand = await reviewCand("compliance-reviewer", "法遵核准上架", "uc02_dev10_approved");
        const memberAfterApprove = await readMemberCatalog("after_approve");
        ctx.check(
          "member_visible_after_approve",
          memberAfterApprove.includes(cand.id) && !memberAfterApprove.includes(cand.prior_approved_id),
          [cand.id],
          memberAfterApprove,
        );

        const pausedCand = await reviewCand("product-operator", "暫停上架", "uc02_dev10_paused");
        await catalogRowCand(ctx.page).filter({ hasText: "已暫停" }).first().waitFor({ timeout: 15000 });
        const rowText = normalizeText(await catalogRowCand(ctx.page).first().innerText());
        await ensureVisibleInViewport(catalogRowCand(ctx.page).first(), `UC-02.recovered v${candVer} paused`, "center");
        await ctx.after();

        const memberAfterPause = await readMemberCatalog("after_pause");
        ctx.check(
          "member_hidden_after_pause",
          memberAfterPause.length === 0,
          [],
          memberAfterPause,
        );

        const hasNullPublished = Object.hasOwn(pausedCand, "published_listing_version") && pausedCand.published_listing_version === null;
        const pauseCheck = verifyUc02PausedNoFallback({
          snapshotVersion: approvedCand.snapshot_version,
          priorApprovedVersion: cand.prior_approved_snapshot_version,
          priorApprovedRef: cand.prior_approved_id,
          listingState: pausedCand.listing_state,
          publishedListingVersion: hasNullPublished ? null : pausedCand.published_listing_version,
          memberVisibleBeforeApproveRefs: memberBefore,
          memberVisibleAfterApproveRefs: memberAfterApprove,
          memberVisibleAfterPauseRefs: memberAfterPause,
          pausedRef: cand.id,
        });
        ctx.check("v3_paused_no_rollback", pauseCheck.ok && rowText.includes("已暫停") && rowText.includes("尚未上架"), "paused / 尚未上架 / no rollback", { rowText, reasons: pauseCheck.reasons });
        ctx.item.original_ids = {
          catalog_id: cand.id,
          catalog_id_v1: records.catalog[0].id,
          catalog_id_v2: records.catalog[1].id,
          prior_approved_catalog_id: cand.prior_approved_id,
          prior_approved_snapshot_version: cand.prior_approved_snapshot_version,
          portfolio_ref: cand.portfolio_ref,
          snapshot_version: approvedCand.snapshot_version,
          approved_published_listing_version: approvedCand.published_listing_version,
          paused_published_listing_version: hasNullPublished ? null : pausedCand.published_listing_version,
          member_visible_before_approve: memberBefore,
          member_visible_after_approve: memberAfterApprove,
          member_visible_after_pause: memberAfterPause,
          version: pausedCand.version,
        };
      });

      // --- UC-03 return / recovered ---
      const stdCustomerId = records.standard.customer_id;
      const [f03Role, f03Path] = manualTarget(guide["UC-03.entry"], records);
      let prevEvalVersion = null;
      let prevRuleVersion = null;

      await runItem("UC-03.return", async ctx => {
        await ctx.visit(f03Role, f03Path);
        await ctx.page.locator("#matching-title").waitFor();
        await ctx.page.getByLabel("客戶 ID").fill(stdCustomerId);
        ctx.interact("fill", "客戶 ID", stdCustomerId);
        const [getRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/customers/${stdCustomerId}/portfolio-matching`, "GET")),
          ctx.page.getByRole("button", { name: "查詢", exact: true }).click(),
        ]);
        ctx.interact("click", "查詢");
        const beforeBody = await getRes.json();
        prevEvalVersion = beforeBody.evaluation_version;
        prevRuleVersion = beforeBody.rule_version;
        await ctx.page.getByRole("button", { name: "請求釐清", exact: true }).waitFor();
        await ctx.before();

        const [clarRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/customers/${stdCustomerId}/portfolio-matching/evaluations`, "POST")),
          ctx.page.getByRole("button", { name: "請求釐清", exact: true }).click(),
        ]);
        ctx.interact("click", "請求釐清");
        ctx.check("clarification_post_200", clarRes.status() === 200, 200, clarRes.status());
        const afterBody = await clarRes.json();
        const returnPanel = ctx.page.locator('section[aria-labelledby="matching-title"]');
        const text = normalizeText(await returnPanel.innerText());
        ctx.check("clarification_message_visible",
          afterBody.clarification_requested === true && text.includes("已登記釐清，補齊來源後可重新評估。"),
          "已登記釐清，補齊來源後可重新評估。", text);
        const clarDisabled = await ctx.page.getByRole("button", { name: "請求釐清", exact: true }).isDisabled();
        ctx.check("clarification_button_disabled", clarDisabled, true, clarDisabled);
        const needsReviewRow = returnPanel
          .locator("tbody tr")
          .filter({ has: ctx.page.locator("td:nth-child(3)", { hasText: /^需釐清\s*·/ }) })
          .first();
        await needsReviewRow.waitFor();
        const needsReviewStatusCell = normalizeText(await needsReviewRow.locator("td").nth(2).innerText());
        const needsReviewReason = needsReviewStatusCell.replace(/^需釐清\s*·\s*/, "").trim();
        ctx.check(
          "needs_review_row_reason_visible",
          needsReviewStatusCell.startsWith("需釐清") && needsReviewReason.length > 0,
          "需釐清 · <non-empty reason>",
          needsReviewStatusCell,
        );
        ctx.item.original_ids = {
          customer_id: stdCustomerId,
          evaluation_version: afterBody.evaluation_version,
          rule_version: afterBody.rule_version,
          clarification_requested: afterBody.clarification_requested,
          needs_review_row_status: needsReviewStatusCell,
        };
        await ensureVisibleInViewport(returnPanel, "UC-03.return matching panel", "start");
        await assertInViewport(
          returnPanel.getByText("已登記釐清，補齊來源後可重新評估。"),
          "UC-03.return clarification text",
        );
        await ctx.after();
        const rowFullyVisible = await needsReviewRow.evaluate(el => {
          const r = el.getBoundingClientRect();
          return r.width > 0 && r.height > 0 && r.top >= 0 && r.bottom <= window.innerHeight;
        });
        if (!rowFullyVisible) {
          await ensureVisibleInViewport(needsReviewRow, "UC-03.return needs_review row", "center");
          await ctx.extra("needs-review-row");
        }
      });

      await runItem("UC-03.recovered", async ctx => {
        ctx.item.original_ids = {
          customer_id: stdCustomerId,
          assessment_ref: records.upgrade.assessment,
          current_evaluation_version: prevEvalVersion,
          rule_version: prevRuleVersion,
        };
        ctx.setNotRun(
          `同一合成環境下，管理端 F03／型錄介面未提供變更 SyntheticMatchingInputs（適合度評估版本、核定屬性或匹配型錄快照）之操作入口；產品 apps/api/src/modules/matching/service.py _update 在來源決策未變時維持冪等，不建立新 evaluation_version（重評仍為第 ${prevEvalVersion} 次，無法產生 > ${prevEvalVersion} 之新版），因此無法於畫面驗證「重評產生新版並保留舊版規則及釐清原因」。`,
          [
            "可由畫面變更適合度評估／核定屬性或匹配型錄來源之操作入口，使重新評估建立 evaluation_version > 前版之新版後，再切回前版核對舊規則與釐清紀錄",
          ],
        );
      });

      // --- UC-04 return ---
      await runItem("UC-04.return", async ctx => {
        await ctx.visit("member-a", "/applications");
        const pickBtn = ctx.page.getByRole("button", { name: /選擇標準會員/ });
        await pickBtn.waitFor();
        await ctx.before();
        await pickBtn.click();
        ctx.interact("click", "選擇標準會員");
        const precedingInput = ctx.page.getByLabel("原契約 ID（僅升級填寫）");
        await precedingInput.fill("bad-contract");
        ctx.interact("fill", "原契約 ID（僅升級填寫）", "bad-contract");
        ctx.expectHttpStatus("POST", "/api/v1/subscriptions/applications", 422);
        const [badRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth("/api/v1/subscriptions/applications", "POST")),
          ctx.page.getByRole("button", { name: "建立申辦", exact: true }).click(),
        ]);
        ctx.interact("click", "建立申辦 (無效 UUID)");
        ctx.check("invalid_preceding_422", badRes.status() === 422, 422, badRes.status());
        const errText = normalizeText(await ctx.page.locator("#preceding-contract-error").innerText());
        ctx.check("inline_uuid_error_visible", errText.includes("UUID"), "UUID message", errText);
        ctx.check("input_preserved", (await precedingInput.inputValue()) === "bad-contract", "bad-contract", await precedingInput.inputValue());

        await precedingInput.fill(records.standard.contract_id);
        ctx.interact("fill", "原契約 ID（僅升級填寫）", records.standard.contract_id);
        const [createRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth("/api/v1/subscriptions/applications", "POST")),
          ctx.page.getByRole("button", { name: "建立申辦", exact: true }).click(),
        ]);
        ctx.interact("click", "建立申辦");
        ctx.check("create_draft_201", createRes.status() === 201, 201, createRes.status());
        const draftApp = await createRes.json();
        await ctx.page.waitForURL(url => url.hash === `#/applications/${draftApp.application_id}`);
        const withdrawBtn = ctx.page.getByRole("button", { name: "放棄本次申辦", exact: true });
        await withdrawBtn.waitFor();
        const [wdRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/applications/${draftApp.application_id}/withdrawal`, "POST")),
          withdrawBtn.click(),
        ]);
        ctx.interact("click", "放棄本次申辦");
        ctx.check("withdraw_200", wdRes.status() === 200, 200, wdRes.status());
        const wdBody = await wdRes.json();
        await ctx.page.waitForTimeout(250);
        const withdrawnPanel = ctx.page.locator('section[aria-labelledby="subscription-progress"]');
        const progDl = await readDefinitionList(withdrawnPanel.locator("dl"));
        ctx.check("draft_withdrawn_entitlement_closed",
          progDl["申辦狀態"] === "已放棄" && (progDl["訊號權益"] || "").includes("已關閉"),
          "已放棄 / 已關閉", progDl);
        await ensureVisibleInViewport(withdrawnPanel, "UC-04.return withdrawn progress", "start");
        await ctx.extra("withdrawn");

        const [contractRole, contractPath] = ctx.handoff("contract");
        const [contractRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/contracts/${records.standard.contract_id}`, "GET")),
          ctx.visit(contractRole, contractPath),
        ]);
        ctx.check("original_contract_get_200", contractRes.status() === 200, 200, contractRes.status());
        const contractBody = await contractRes.json();
        await ctx.page.locator("#contract-detail-title").waitFor();
        const contractPanel = ctx.page.locator("section.m02-panel");
        const contractDl = await readDefinitionList(contractPanel.locator("dl"));
        ctx.check("original_contract_still_effective", contractDl["狀態"] === "effective", "effective", contractDl["狀態"]);
        ctx.item.original_ids = {
          draft_application_id: draftApp.application_id,
          draft_application_version: wdBody.version ?? draftApp.application_version,
          package_version_id: draftApp.package_version_id,
          original_contract_id: records.standard.contract_id,
          original_contract_version: contractBody.version,
          original_contract_state: contractDl["狀態"],
        };
        await ensureVisibleInViewport(contractPanel, "UC-04.return original contract", "start");
        await ctx.after();
      });

      // --- UC-05 return / recovered ---
      const findEventIdForCase = async (ctx, caseId, role = "analyst") => {
        const [listRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth("/api/v1/decision-cases", "GET")),
          ctx.visit(role, "/research/candidates/decision-inbox"),
        ]);
        const listBody = await listRes.json();
        const match = (listBody.items || []).find(row => row.id === caseId);
        return match?.event_id ?? null;
      };

      let returnEventId = null;
      await runItem("UC-05.return", async ctx => {
        returnEventId = await findEventIdForCase(ctx, records.return);
        ctx.check("return_case_found_in_inbox", Boolean(returnEventId), "non-null event_id", returnEventId);
        await ctx.page.locator("#decision-events-heading").waitFor();
        await ctx.before();
        const { detailStatus } = await searchInboxAndOpen(ctx, returnEventId, records.return);
        ctx.check("return_detail_200", detailStatus === 200, 200, detailStatus);
        const form = ctx.page.locator("form .decision-command");
        await form.getByLabel("選擇操作").selectOption("return_to_source");
        ctx.interact("select", "選擇操作", "return_to_source");
        const reason = "uc05_missing_source_evidence";
        await form.getByLabel("操作原因").fill(reason);
        ctx.interact("fill", "操作原因", reason);
        const [actRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/decision-cases/${records.return}/actions`, "POST")),
          form.getByRole("button", { name: "確認送出", exact: true }).click(),
        ]);
        ctx.interact("click", "確認送出");
        ctx.check("return_action_200", actRes.status() === 200, 200, actRes.status());
        const updated = await actRes.json();
        await ctx.page.waitForTimeout(250);
        const timelineDetails = ctx.page.locator(".decision-detail details").filter({ hasText: "處理紀錄" });
        await timelineDetails.locator("summary").click();
        ctx.interact("click", "處理紀錄");
        const detailText = normalizeText(await ctx.page.locator(".decision-detail").innerText());
        ctx.check("state_returned_and_reason_kept",
          updated.state === "returned" && detailText.includes("已退回來源") && detailText.includes(reason),
          `returned / ${reason}`, `${updated.state}`);
        ctx.item.original_ids = {
          decision_case_id: records.return,
          event_id: returnEventId,
          event_version: updated.event?.event_version,
          version: updated.version,
          reason,
        };
        await ensureVisibleInViewport(timelineDetails, "UC-05.return timeline details", "center");
        await ctx.after();
      });

      await runItem("UC-05.recovered", async ctx => {
        await ctx.visit("research-supervisor", "/research/candidates/decision-inbox");
        await ctx.page.locator("#decision-events-heading").waitFor();
        await ctx.before();

        // 1) Retain original on conflict.decision
        await searchInboxAndOpen(ctx, records.conflict.event, records.conflict.decision);
        const form1 = ctx.page.locator("form .decision-command");
        await form1.getByLabel("選擇操作").selectOption("retain_original");
        ctx.interact("select", "選擇操作", "retain_original");
        const retainReason = "uc05_supervisor_retain_original";
        await form1.getByLabel("操作原因").fill(retainReason);
        ctx.interact("fill", "操作原因", retainReason);
        let retainPostSeen = false;
        const retainPostPromise = ctx.page.waitForResponse(res => {
          const hit = new URL(res.url()).pathname === `/api/v1/decision-cases/${records.conflict.decision}/actions` &&
            res.request().method() === "POST";
          if (hit) retainPostSeen = true;
          return hit;
        });
        const retainReloadPromise = ctx.page.waitForResponse(res =>
          retainPostSeen &&
          new URL(res.url()).pathname === `/api/v1/decision-cases/${records.conflict.decision}` &&
          res.request().method() === "GET",
        );
        await form1.getByRole("button", { name: "確認送出", exact: true }).click();
        ctx.interact("click", "確認送出 (保留原件)");
        const retainRes = await retainPostPromise;
        ctx.check("retain_original_200", retainRes.status() === 200, 200, retainRes.status());
        const retained = await retainRes.json();
        const retainReloadRes = await retainReloadPromise;
        ctx.check("retain_reload_200", retainReloadRes.status() === 200, 200, retainReloadRes.status());

        const conflictDetail = ctx.page.locator(".decision-detail");
        const conflictSection = conflictDetail.locator("details").filter({ hasText: "異 hash 隔離回執" });
        await conflictSection.filter({ hasText: "已確認原件" }).waitFor();
        const conflictIdsText = normalizeText(await conflictDetail.locator("p.decision-ids").innerText());
        ctx.check("conflict_header_cleared_in_dom",
          !conflictIdsText.includes("異 hash 隔離中"),
          "no 異 hash 隔離中", conflictIdsText);
        const conflictReceiptText = normalizeText(await conflictSection.innerText());
        ctx.check("conflict_confirmed_original_in_dom",
          conflictReceiptText.includes("已確認原件") && !conflictReceiptText.includes("待研究主管核對"),
          "已確認原件 (not 待研究主管核對)", conflictReceiptText);
        const conflictTimeline = conflictDetail.locator("details").filter({ hasText: "處理紀錄" });
        await conflictTimeline.locator("summary").click();
        ctx.interact("click", "處理紀錄 (衝突案)");
        const conflictTimelineText = normalizeText(await conflictTimeline.innerText());
        ctx.check("conflict_timeline_reason_in_dom",
          conflictTimelineText.includes("核對後保留原始事件") && conflictTimelineText.includes(retainReason),
          `核對後保留原始事件 / ${retainReason}`, conflictTimelineText);
        await ensureVisibleInViewport(conflictSection, "UC-05.recovered conflict receipt", "center");
        await assertInViewport(conflictSection, "UC-05.recovered 已確認原件 section");
        await ctx.extra("conflict-after");

        await conflictDetail.getByRole("button", { name: "返回佇列", exact: true }).click();
        ctx.interact("click", "返回佇列");
        await conflictDetail.waitFor({ state: "detached" });

        // 2) Reopen returned case separately
        const evId = returnEventId || (await findEventIdForCase(ctx, records.return, "research-supervisor"));
        ctx.check("return_event_id_found", Boolean(evId), "non-null event_id", evId);
        await searchInboxAndOpen(ctx, evId, records.return);
        const form2 = ctx.page.locator("form .decision-command");
        await form2.getByLabel("選擇操作").selectOption("reopen");
        ctx.interact("select", "選擇操作", "reopen");
        const reopenReason = "uc05_supervisor_reopen";
        await form2.getByLabel("操作原因").fill(reopenReason);
        ctx.interact("fill", "操作原因", reopenReason);
        let reopenPostSeen = false;
        const reopenPostPromise = ctx.page.waitForResponse(res => {
          const hit = new URL(res.url()).pathname === `/api/v1/decision-cases/${records.return}/actions` &&
            res.request().method() === "POST";
          if (hit) reopenPostSeen = true;
          return hit;
        });
        const reopenReloadPromise = ctx.page.waitForResponse(res =>
          reopenPostSeen &&
          new URL(res.url()).pathname === `/api/v1/decision-cases/${records.return}` &&
          res.request().method() === "GET",
        );
        await form2.getByRole("button", { name: "確認送出", exact: true }).click();
        ctx.interact("click", "確認送出 (重新驗證並接案)");
        const reopenRes = await reopenPostPromise;
        ctx.check("reopen_200", reopenRes.status() === 200, 200, reopenRes.status());
        const reopened = await reopenRes.json();
        const reopenReloadRes = await reopenReloadPromise;
        ctx.check("reopen_reload_200", reopenReloadRes.status() === 200, 200, reopenReloadRes.status());

        const reopenDetail = ctx.page.locator(".decision-detail");
        await reopenDetail.locator("p.decision-ids").filter({ hasText: "待選研究" }).waitFor();
        const reopenIdsText = normalizeText(await reopenDetail.locator("p.decision-ids").innerText());
        ctx.check("reopened_state_in_dom",
          reopenIdsText.includes("待選研究") && !reopenIdsText.includes("已退回來源"),
          "待選研究 (not 已退回來源)", reopenIdsText);
        await ensureVisibleInViewport(reopenDetail.locator("p.decision-ids"), "UC-05.recovered reopen header", "start");
        await ctx.extra("reopen-header");

        const reopenTimeline = reopenDetail.locator("details").filter({ hasText: "處理紀錄" });
        await reopenTimeline.locator("summary").click();
        ctx.interact("click", "處理紀錄 (退件案)");
        const reopenTimelineText = normalizeText(await reopenTimeline.innerText());
        ctx.check("reopen_timeline_reason_in_dom",
          reopenTimelineText.includes("重新驗證並接案") && reopenTimelineText.includes(reopenReason),
          `重新驗證並接案 / ${reopenReason}`, reopenTimelineText);

        ctx.item.original_ids = {
          conflict_decision_id: records.conflict.decision,
          conflict_event_id: records.conflict.event,
          conflict_version: retained.version,
          return_decision_id: records.return,
          return_event_id: evId,
          return_version: reopened.version,
          conflict_pending: retained.conflict_pending,
          reopened_state: reopened.state,
        };
        await ensureVisibleInViewport(reopenTimeline, "UC-05.recovered reopen timeline", "center");
        await assertInViewport(reopenTimeline.locator("ol li").filter({ hasText: reopenReason }).first(), "UC-05.recovered reopen reason");
        await ctx.after();
      });

      // --- UC-06 return / exception (2-tab real stale-ETag 412!) / recovered ---
      const draftCaseId = records.draft;
      await runItem("UC-06.return", async ctx => {
        ctx.check("v1_id_available", Boolean(v1VersionId), "non-null v1 id", v1VersionId);
        // Open a second tab BEFORE returning v1 so it holds stale version "1".
        stalePage = await context.newPage();
        stalePage.setDefaultTimeout(15000);
        attachHttpListener(stalePage);
        const [revRole, revPath] = ctx.handoff("review");
        await ctx.visit(revRole, revPath, stalePage);
        await stalePage.locator("h3").filter({ hasText: "覆核確切版本" }).waitFor();

        await ctx.visit(revRole, revPath);
        await ctx.page.locator("h3").filter({ hasText: "覆核確切版本" }).waitFor();
        await ctx.before();

        const reviewForm = ctx.page.locator("fieldset.research-form").filter({ has: ctx.page.getByLabel("覆核結果") });
        await reviewForm.getByLabel("覆核結果").selectOption("return");
        ctx.interact("select", "覆核結果", "return");
        const returnNote = "uc06_return_for_revision";
        await reviewForm.getByLabel("覆核原因").fill(returnNote);
        ctx.interact("fill", "覆核原因", returnNote);
        const [retRes] = await Promise.all([
          ctx.page.waitForResponse(res =>
            new URL(res.url()).pathname === `/api/v1/review-cases/${draftCaseId}/research-versions/${v1VersionId}/review` &&
            res.request().method() === "POST",
          ),
          reviewForm.getByRole("button", { name: "送出覆核", exact: true }).click(),
        ]);
        ctx.interact("click", "送出覆核 (退回修訂)");
        ctx.check("return_review_201", retRes.status() === 201, 201, retRes.status());

        // Switch back to analyst and upload revised v2.
        const [draftRole, draftPath] = ctx.handoff("draft");
        await ctx.visit(draftRole, draftPath);
        await ctx.page.locator("input[name='file']").waitFor();
        const v2Path = join(uploadDir, "research-v2.md");
        writeFileSync(v2Path, "# 合成研究修訂版 v2\n\n- 指標: 120\n- 結論: 依退修意見補正風險說明\n", "utf8");
        await ctx.page.locator("input[name='file']").setInputFiles(v2Path);
        ctx.interact("file_upload", "編修文件", "research-v2.md");
        await ctx.page.locator("textarea[name='change_summary']").fill("依退修意見修訂 v2");
        ctx.interact("fill", "修改摘要", "依退修意見修訂 v2");
        await ctx.page.locator("textarea[name='signal_text']").fill("合成修訂訊號 v2");
        ctx.interact("fill", "對客訊號草案", "合成修訂訊號 v2");
        const [v2Res] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/review-cases/${draftCaseId}/research-versions`, "POST")),
          ctx.page.getByRole("button", { name: "上傳並建立新版本", exact: true }).click(),
        ]);
        ctx.interact("click", "上傳並建立新版本 (v2)");
        ctx.check("upload_v2_201", v2Res.status() === 201, 201, v2Res.status());
        const wsV2 = await v2Res.json();
        const v2Obj = (wsV2.versions || []).find(v => v.version_number === 2);
        const v1Obj = (wsV2.versions || []).find(v => v.id === v1VersionId);
        const versionSelect = ctx.page.getByLabel("查看報告版本");
        await versionSelect.waitFor();
        await ctx.page.waitForFunction(
          expectedId => {
            const sel = Array.from(document.querySelectorAll("select")).find(s =>
              s.closest("label")?.textContent?.includes("查看報告版本"),
            );
            return sel && sel.value === expectedId;
          },
          v2Obj.id,
        );
        const v2Details = ctx.page.locator("details").filter({ hasText: "訊號、版次與覆核證據" });
        const v2AlreadyOpen = await v2Details.evaluate(el => el.open);
        if (!v2AlreadyOpen) {
          await v2Details.locator("summary").click();
          ctx.interact("click", "訊號、版次與覆核證據 (v2)");
        }
        const v2DetailsText = normalizeText(await v2Details.innerText());
        ctx.check("v2_digest_visible_and_differs_in_dom",
          Boolean(v2Obj?.report_content_sha256) &&
          v2Obj.report_content_sha256 !== v1Digest &&
          v2DetailsText.includes(v2Obj.report_content_sha256),
          v2Obj?.report_content_sha256, v2DetailsText.slice(0, 260));
        await ensureVisibleInViewport(v2Details, "UC-06.return v2 evidence details", "center");
        await assertInViewport(v2Details.locator("code").filter({ hasText: v2Obj.report_content_sha256 }), "UC-06.return v2 digest");
        await ctx.extra("v2-after");

        // Switch back to v1 in the UI and verify changes_requested + return reason in DOM.
        const [v1WsRes] = await Promise.all([
          ctx.page.waitForResponse(res =>
            new URL(res.url()).pathname === `/api/v1/review-cases/${draftCaseId}/research-workbench` &&
            res.request().method() === "GET" &&
            res.url().includes(`version_id=${v1VersionId}`),
          ),
          versionSelect.selectOption(v1VersionId),
        ]);
        ctx.interact("select", "查看報告版本", "v1");
        ctx.check("v1_workbench_get_200", v1WsRes.status() === 200, 200, v1WsRes.status());
        const v1Header = ctx.page.locator(".research-workbench p").filter({ has: ctx.page.locator("strong", { hasText: /^v1$/ }) }).first();
        await v1Header.filter({ hasText: "待補正" }).waitFor();
        const v1HeaderText = normalizeText(await v1Header.innerText());
        ctx.check("v1_state_changes_requested_in_dom",
          v1HeaderText.includes("v1") && v1HeaderText.includes("待補正"),
          "v1 / 待補正", v1HeaderText);
        const v1Details = ctx.page.locator("details").filter({ hasText: "訊號、版次與覆核證據" });
        const v1AlreadyOpen = await v1Details.evaluate(el => el.open);
        if (!v1AlreadyOpen) {
          await v1Details.locator("summary").click();
          ctx.interact("click", "訊號、版次與覆核證據 (v1)");
        }
        const v1DetailsText = normalizeText(await v1Details.innerText());
        ctx.check("v1_return_reason_in_dom",
          v1DetailsText.includes("退回修訂") && v1DetailsText.includes(returnNote),
          `退回修訂 / ${returnNote}`, v1DetailsText);
        ctx.check("v1_sha256_in_dom", v1DetailsText.includes(v1Digest), v1Digest, "checked in v1 details");

        ctx.item.original_ids = {
          review_case_id: draftCaseId,
          report_id: uploadedReportId,
          v1_id: v1VersionId,
          v1_version: v1Obj?.version,
          v1_version_number: v1Obj?.version_number ?? 1,
          v2_id: v2Obj?.id,
          v2_version: v2Obj?.version,
          v2_version_number: v2Obj?.version_number ?? 2,
          v1_sha256: v1Digest,
          v2_sha256: v2Obj?.report_content_sha256,
          return_note: returnNote,
        };
        await ensureVisibleInViewport(v1Details, "UC-06.return v1 evidence details", "center");
        await assertInViewport(v1Details.getByText(returnNote), "UC-06.return reason visible");
        await ctx.after();
      });

      await runItem("UC-06.exception", async ctx => {
        ctx.item.roles_used.push("analyst-reviewer");
        ctx.check("v1_id_available", Boolean(v1VersionId), "non-null v1 id", v1VersionId);
        if (!stalePage) {
          throw new Error("stalePage was not opened in UC-06.return");
        }
        await ctx.before(stalePage);
        const staleForm = stalePage.locator("fieldset.research-form").filter({ has: stalePage.getByLabel("覆核結果") });
        await staleForm.getByLabel("覆核結果").selectOption("approve");
        ctx.interact("select", "覆核結果 (舊版分頁)", "approve");
        for (const name of ["source_confirmed", "figures_confirmed", "risks_confirmed"]) {
          await staleForm.locator(`input[name='${name}']`).check();
          ctx.interact("click", `勾選 ${name} (舊版分頁)`);
        }
        await staleForm.getByLabel("覆核原因").fill("uc06_stale_etag_attempt");
        ctx.interact("fill", "覆核原因 (舊版分頁)", "uc06_stale_etag_attempt");
        ctx.expectHttpStatus("POST", `/api/v1/review-cases/${draftCaseId}/research-versions/${v1VersionId}/review`, 412);
        const [staleRes] = await Promise.all([
          stalePage.waitForResponse(res =>
            new URL(res.url()).pathname === `/api/v1/review-cases/${draftCaseId}/research-versions/${v1VersionId}/review` &&
            res.request().method() === "POST",
          ),
          staleForm.getByRole("button", { name: "送出覆核", exact: true }).click(),
        ]);
        ctx.interact("click", "送出覆核 (舊版 ETag)");
        ctx.check("stale_review_rejected_412", staleRes.status() === 412, 412, staleRes.status());
        const actualIfMatch = staleRes.request().headers()["if-match"] ?? null;
        ctx.check("stale_if_match_header_present", Boolean(actualIfMatch), 'quoted ETag (e.g. "1")', actualIfMatch);
        const parsedStaleVersion = actualIfMatch ? Number(actualIfMatch.replace(/^"|"$/g, "")) : null;
        const noticeEl = stalePage.locator(".research-workbench p[role='status']").first();
        await noticeEl.waitFor();
        const noticeText = normalizeText(await noticeEl.innerText());
        ctx.check("stale_notice_shown",
          noticeText.includes("版次已更新"),
          "版次已更新", noticeText);
        ctx.item.original_ids = {
          review_case_id: draftCaseId,
          stale_version_id: v1VersionId,
          stale_version_number: 1,
          stale_version: Number.isInteger(parsedStaleVersion) && parsedStaleVersion >= 1 ? parsedStaleVersion : undefined,
          stale_etag: actualIfMatch,
          http_status: staleRes.status(),
        };
        await ensureVisibleInViewport(noticeEl, "UC-06.exception stale notice", "start");
        await assertInViewport(noticeEl, "UC-06.exception 版次已更新");
        await ctx.after(stalePage);
        await stalePage.close();
        stalePage = null;
      });

      const approveLatest = async (ctx, role, expectedVersionId) => {
        await ctx.visit(role, `/reviews/${draftCaseId}`);
        await ctx.page.locator("h3").filter({ hasText: "覆核確切版本" }).waitFor();
        const form = ctx.page.locator("fieldset.research-form").filter({ has: ctx.page.getByLabel("覆核結果") });
        await form.getByLabel("覆核結果").selectOption("approve");
        ctx.interact("select", `覆核結果 (${role})`, "approve");
        for (const name of ["source_confirmed", "figures_confirmed", "risks_confirmed"]) {
          await form.locator(`input[name='${name}']`).check();
          ctx.interact("click", `勾選 ${name} (${role})`);
        }
        await form.getByLabel("覆核原因").fill(`uc06_approve_${role}`);
        ctx.interact("fill", `覆核原因 (${role})`);
        const [res] = await Promise.all([
          ctx.page.waitForResponse(r =>
            new URL(r.url()).pathname === `/api/v1/review-cases/${draftCaseId}/research-versions/${expectedVersionId}/review` &&
            r.request().method() === "POST",
          ),
          form.getByRole("button", { name: "送出覆核", exact: true }).click(),
        ]);
        ctx.interact("click", `送出覆核 (${role})`);
        ctx.check(`approve_${role}_${expectedVersionId.slice(0, 8)}_201`, res.status() === 201, 201, res.status());
        return res.json();
      };

      await runItem("UC-06.recovered", async ctx => {
        const [wsRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/review-cases/${draftCaseId}/research-workbench`, "GET")),
          ctx.visit("analyst-reviewer", `/reviews/${draftCaseId}`),
        ]);
        const wsStart = await wsRes.json();
        const v2Id = wsStart.report?.current_version_id;
        ctx.check("v2_present", Boolean(v2Id), "non-null v2 id", v2Id);
        await ctx.before();

        // Approve v2 by both professional and compliance reviewers.
        await approveLatest(ctx, "analyst-reviewer", v2Id);
        await approveLatest(ctx, "compliance-reviewer", v2Id);

        // Analyst defines publication scope -> creates formal v3.
        await ctx.visit("analyst", `/reviews/${draftCaseId}`);
        const scopeForm = ctx.page.locator("fieldset.research-form").filter({ has: ctx.page.getByLabel("受眾政策 ID（UUID）") });
        await scopeForm.waitFor();
        await scopeForm.getByLabel("建議理由").fill("uc06_formal_scope_confirmation");
        ctx.interact("fill", "建議理由");
        await scopeForm.getByLabel("受眾政策 ID（UUID）").fill(randomUUID());
        ctx.interact("fill", "受眾政策 ID（UUID）");
        await scopeForm.getByLabel("受眾政策版本").fill("v1");
        ctx.interact("fill", "受眾政策版本", "v1");
        await scopeForm.getByLabel("服務代碼（逗號分隔）").fill("model_signal_subscription");
        ctx.interact("fill", "服務代碼（逗號分隔）", "model_signal_subscription");
        await scopeForm.getByLabel("限制政策版本").fill("restrict-v1");
        ctx.interact("fill", "限制政策版本", "restrict-v1");
        const [scopeRes] = await Promise.all([
          ctx.page.waitForResponse(r =>
            new URL(r.url()).pathname === `/api/v1/review-cases/${draftCaseId}/research-versions/${v2Id}/publication-scope` &&
            r.request().method() === "POST",
          ),
          scopeForm.getByRole("button", { name: "建立正式簽章包", exact: true }).click(),
        ]);
        ctx.interact("click", "建立正式簽章包");
        ctx.check("publication_scope_201", scopeRes.status() === 201, 201, scopeRes.status());
        const wsV3 = await scopeRes.json();
        const v3Id = wsV3.report?.current_version_id;
        ctx.check("v3_created", Boolean(v3Id) && v3Id !== v2Id, "new formal version id", v3Id);

        // Verify v3 cannot be frozen before fresh dual review.
        await ctx.visit("analyst", `/reports/${uploadedReportId}/versions`);
        await ctx.page.locator("#version-list").waitFor();
        const v3Item = ctx.page.locator(".m07-timeline li").filter({ hasText: "v3" });
        await v3Item.waitFor();
        const freezeDisabledBefore = await v3Item.getByRole("button", { name: "凍結此版本", exact: true }).isDisabled();
        ctx.check("freeze_disabled_before_rereview", freezeDisabledBefore, true, freezeDisabledBefore);

        // Re-review v3 by both reviewers.
        await approveLatest(ctx, "analyst-reviewer", v3Id);
        await approveLatest(ctx, "compliance-reviewer", v3Id);

        // Freeze v3 as analyst.
        await ctx.visit("analyst", `/reports/${uploadedReportId}/versions`);
        await ctx.page.locator("#version-list").waitFor();
        const v3Ready = ctx.page.locator(".m07-timeline li").filter({ hasText: "v3" });
        await v3Ready.waitFor();
        const [freezeRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(`/api/v1/report-versions/${v3Id}/freeze`, "POST")),
          v3Ready.getByRole("button", { name: "凍結此版本", exact: true }).click(),
        ]);
        ctx.interact("click", "凍結此版本 (v3)");
        if (freezeRes.status() === 422) {
          const errBanner = ctx.page.locator('[role="alert"]').first();
          await errBanner.waitFor().catch(() => {});
          await errBanner.scrollIntoViewIfNeeded().catch(() => {});
          const errText = normalizeText(await errBanner.innerText().catch(() => ""));
          const errBody = await freezeRes.json().catch(() => ({}));
          ctx.item.original_ids = {
            review_case_id: draftCaseId,
            report_id: uploadedReportId,
            v2_id: v2Id,
            v3_id: v3Id,
            freeze_http_status: 422,
            error_code: errBody.code ?? null,
          };
          await ctx.after();
          throw new ProductDefectError(
            `v3 已獲專業與法遵雙覆核核准且「凍結此版本」按鈕已啟用，但按下後 POST /api/v1/report-versions/${v3Id}/freeze 回傳 422（ReportVersionsScreen.freeze 送出凍結前必為空陣列的 required_review_ids，後端要求 1–10 筆）。${errText ? " 畫面訊息：" + errText : ""}`,
            {
              productCard: "UX4-RESEARCH / M07",
              productFile: "apps/admin/src/screens/research.tsx & apps/api/src/modules/report_signature/service.py",
              devFixCommit: "未修正（截至 dev 0f73cebd，HEAD 之 research.tsx:287-295 與 service.py 仍相同）",
              expected: "POST /api/v1/report-versions/{id}/freeze HTTP 200 且 state=ready_to_sign",
              actual: `HTTP 422（code=${errBody.code ?? "validation_error"}；畫面顯示需求覆核 0 筆）`,
            },
          );
        }
        ctx.check("freeze_v3_200", freezeRes.status() === 200, 200, freezeRes.status());
        const frozen = await freezeRes.json();
        ctx.check("v3_ready_to_sign", frozen.state === "ready_to_sign", "ready_to_sign", frozen.state);
        ctx.item.original_ids = {
          review_case_id: draftCaseId,
          report_id: uploadedReportId,
          v2_id: v2Id,
          v3_id: v3Id,
          frozen_state: frozen.state,
          bundle_manifest_sha256: frozen.bundle_manifest_sha256,
        };
        await ctx.after();
      });

      // =================================================================
      // PHASE C: VERY LAST — DESTRUCTIVE X6 REVOCATION (UC-07.exception)
      // =================================================================
      await runItem("UC-07.exception", async ctx => {
        const x = records.X6;
        const recoveryPath = "/api/v1/operations/recovery";
        const actionsPath = `${recoveryPath}/${x.signature}/actions`;
        const versionPath = `/api/v1/report-versions/${x.version}`;
        const row = ctx.page.locator(`#recovery-signature-${x.signature}`);
        const detail = ctx.page.locator(".recovery-detail");
        const queryBtn = detail.getByRole("button", { name: "查詢原始結果" });
        const backBtn = detail.getByRole("button", { name: "返回佇列" });

        // 1) Compliance reviewer checks disabled sign button on X6 version
        const [vRes1] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(versionPath, "GET")),
          ctx.visit("compliance-reviewer", `/report-versions/${x.version}/sign`),
        ]);
        ctx.check("x6_initial_version_200", vRes1.status() === 200, 200, vRes1.status());
        const v1Body = await vRes1.json();
        const signBtn = ctx.page.locator(".m07-panel button").filter({ hasText: "確認簽署" });
        await signBtn.scrollIntoViewIfNeeded();
        ctx.check("x6_sign_disabled", await signBtn.isDisabled(), true, await signBtn.isDisabled());
        await ctx.before();

        // 2) Navigate via recovery link and inspect unknown signature
        await ctx.page.getByRole("link", { name: "查詢分析師簽章原筆與安全恢復" }).click();
        ctx.interact("click", "查詢分析師簽章原筆與安全恢復");
        await row.waitFor();
        await row.press("Enter");
        ctx.interact("keyboard", `#recovery-signature-${x.signature}`, "Enter");
        await queryBtn.waitFor();
        const fields = detail.locator(".recovery-facts");
        await fields.waitFor();
        const dlBefore = await readDefinitionList(fields);
        ctx.check("x6_original_id_matches", dlBefore["原物件 ID"] === x.signature, x.signature, dlBefore["原物件 ID"]);
        ctx.check("x6_timeout_observed",
          (dlBefore["最後查詢觀察"] || "").startsWith("查詢服務暫時無法使用"),
          "查詢服務暫時無法使用...", dlBefore["最後查詢觀察"]);
        ctx.check("x6_no_receipt", dlBefore["最後原業務回執"] === "未取得", "未取得", dlBefore["最後原業務回執"]);

        // 3) Trigger ONE query_original -> provider revokes grant -> HTTP 404
        let actionPosts = 0;
        const countReq = req => {
          if (new URL(req.url()).pathname === actionsPath && req.method() === "POST") actionPosts++;
        };
        ctx.page.on("request", countReq);
        ctx.expectHttpStatus("POST", actionsPath, 404);
        ctx.expectHttpStatus("GET", versionPath, 404);
        let actionRes;
        try {
          [actionRes] = await Promise.all([
            ctx.page.waitForResponse(matchAuth(actionsPath, "POST")),
            ctx.page.waitForResponse(matchAuth(recoveryPath, "GET")),
            queryBtn.click(),
          ]);
          ctx.interact("click", "查詢原始結果");
        } finally {
          ctx.page.off("request", countReq);
        }
        ctx.check("x6_single_lookup_post", actionPosts === 1, 1, actionPosts);
        ctx.check("x6_action_revoked_404", actionRes.status() === 404, 404, actionRes.status());
        const alert = detail.getByRole("alert");
        await alert.waitFor();
        ctx.check("x6_alert_not_found",
          (await alert.innerText()).includes("找不到原業務物件"),
          "找不到原業務物件", await alert.innerText());
        ctx.check("x6_no_row_residual", (await row.count()) === 0, 0, await row.count());
        ctx.check("x6_no_facts_residual", (await detail.locator(".recovery-facts").count()) === 0, 0, await detail.locator(".recovery-facts").count());
        ctx.check("x6_no_actions_residual", (await detail.locator(".recovery-actions").count()) === 0, 0, await detail.locator(".recovery-actions").count());

        // 4) Return and revisit version -> HTTP 404
        await backBtn.press("Enter");
        ctx.interact("keyboard", "返回佇列", "Enter");
        await detail.waitFor({ state: "detached" });
        const [vRes2] = await Promise.all([
          ctx.page.waitForResponse(matchAuth(versionPath, "GET")),
          ctx.visit("compliance-reviewer", `/report-versions/${x.version}/sign`),
        ]);
        ctx.check("x6_revisit_version_404", vRes2.status() === 404, 404, vRes2.status());
        ctx.check("x6_denied_banner",
          await ctx.page.getByText("無權限或版本不存在。", { exact: true }).isVisible(),
          true, "checked");

        // 5) Analyst reviewer still sees original timeout & history unchanged
        await ctx.visit("analyst-reviewer", "/operations/jobs");
        await row.waitFor();
        await row.press("Enter");
        ctx.interact("keyboard", `#recovery-signature-${x.signature} (analyst-reviewer)`, "Enter");
        await detail.locator("details summary").click();
        ctx.interact("click", "恢復歷史");
        const historyCount = await detail.locator("details li").count();
        ctx.check("x6_history_preserved", historyCount === 1, 1, historyCount);
        ctx.item.original_ids = {
          signature_id: x.signature,
          version_id: x.version,
          report_version: v1Body.version,
          report_version_number: v1Body.version_number,
          action_posts: actionPosts,
          history_entries: historyCount,
        };
        await ensureVisibleInViewport(detail, "UC-07.exception history detail", "center");
        await ctx.after();
    });
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  runOperationsSession(parseCliArgs(process.argv.slice(2)), {
    scopes: SCOPES,
    run: runUc01To07,
  }).catch(() => {
    process.exitCode ||= 1;
  });
}
