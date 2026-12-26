// Hosted Windows Edge UI operations collector for UX4-UAT-DEV-8 (UC-08..UC-14).
// Reuses shared constants, helpers, and item validator directly from DEV-7.
// Pure helpers are exported for offline node:test on Linux without Playwright.
import { pathToFileURL } from "node:url";
import * as sharedOps from "../ux4-uat-operations-windows/operations.mjs";
import {
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  ProductDefectError,
  SCHEMA,
  VALID_DEFECT_CLASSES,
  VALID_INTERACTION_TYPES,
  VALID_STATUSES,
  hasOriginalVersion,
  normalizeText,
  sanitizeHttpPath,
  validateItemRecord,
} from "../ux4-uat-operations-windows/operations.mjs";

export {
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  ProductDefectError,
  SCHEMA,
  VALID_DEFECT_CLASSES,
  VALID_INTERACTION_TYPES,
  VALID_STATUSES,
  hasOriginalVersion,
  normalizeText,
  sanitizeHttpPath,
  validateItemRecord,
};

const STATES = ["entry", "normal", "exception", "return", "recovered"];

export const SCOPES = {
  "uc08-entry": ["UC-08.entry"],
  "uc08-uc14": Array.from({ length: 7 }, (_, i) =>
    STATES.map(state => `UC-${String(i + 8).padStart(2, "0")}.${state}`),
  ).flat(),
};

// UC-09.return revokes the original authorization; per manual_matrix.json it MUST
// run after UC-10 (and UC-09 positive/exception reads), and before UC-09.recovered.
export const EXECUTION_ORDER = [
  ...STATES.map(state => `UC-08.${state}`),
  "UC-09.entry",
  "UC-09.normal",
  "UC-09.exception",
  ...STATES.map(state => `UC-10.${state}`),
  ...STATES.map(state => `UC-11.${state}`),
  ...STATES.map(state => `UC-12.${state}`),
  ...STATES.map(state => `UC-13.${state}`),
  ...STATES.map(state => `UC-14.${state}`),
  "UC-09.return",
  "UC-09.recovered",
];

export function validateUc08To14Bundle(bundle, scope) {
  const errors = [];
  const expected = SCOPES[scope];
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
  return errors;
}

// Parse <details> and audience summary text from PublicationMonitor.tsx (at 7253c900).
export function parsePublicationSnapshotBlock(text) {
  const normalized = normalizeText(text);
  const reportMatch = normalized.match(/(?:^|\s)報告版本\s+([^\s]+)/);
  const sigMatch = normalized.match(/(?:^|\s)簽署\s+([^\s]+)/);
  const snapMatch = normalized.match(/(?:^|\s)快照\s+([^\s]+)/);
  const ruleDigestMatch = normalized.match(/([^\s·]+)\s*·\s*([0-9a-f]{64})/);
  const recipientMatch = normalized.match(/符合\s+(\d+)\s*人/);
  return {
    reportVersionId: reportMatch ? reportMatch[1] : null,
    signatureId: sigMatch ? sigMatch[1] : null,
    audienceSnapshotId: snapMatch ? snapMatch[1] : null,
    ruleVersion: ruleDigestMatch ? ruleDigestMatch[1] : null,
    snapshotSha256: ruleDigestMatch ? ruleDigestMatch[2] : null,
    recipientCount: recipientMatch ? Number(recipientMatch[1]) : null,
  };
}

// Parse header metadata from RedriveReconciliation.tsx (at 7253c900).
export function parseDeliveryDetailHeader(text) {
  const normalized = normalizeText(text);
  const pubMatch = normalized.match(/^重驅與收件對帳\s+([^\s]+)/);
  const memberDeliveryMatch = normalized.match(/會員\s+([^\s·]+)\s*·\s*交付\s+([^\s]+)/);
  const entMatch = normalized.match(/權益\s+([^\s·]+)\s*·\s*快照版本\s+([^\s]+)/);
  return {
    publicationId: pubMatch ? pubMatch[1] : null,
    customerId: memberDeliveryMatch ? memberDeliveryMatch[1] : null,
    deliveryId: memberDeliveryMatch ? memberDeliveryMatch[2] : null,
    entitlementId: entMatch ? entMatch[1] : null,
    entitlementVersion:
      entMatch && entMatch[2] !== "未提供" ? entMatch[2] : null,
  };
}

export function verifyPublicationMatchesDelivery(pubParsed, deliveryParsed, expectedModel) {
  const exp = expectedModel || {};
  const checks = {
    reportVersionMatches:
      Boolean(exp.version) && pubParsed?.reportVersionId === exp.version,
    signatureMatches:
      Boolean(exp.signature) && pubParsed?.signatureId === exp.signature,
    audienceSnapshotMatches:
      Boolean(exp.audience) && pubParsed?.audienceSnapshotId === exp.audience,
    snapshotSha256Matches:
      Boolean(exp.snapshot_sha256) && pubParsed?.snapshotSha256 === exp.snapshot_sha256,
    ruleVersionPresent:
      typeof pubParsed?.ruleVersion === "string" && pubParsed.ruleVersion.trim().length > 0,
    recipientCountPositive:
      typeof pubParsed?.recipientCount === "number" && pubParsed.recipientCount >= 1,
    customerMatches:
      Boolean(exp.customer) && deliveryParsed?.customerId === exp.customer,
    deliveryMatches:
      Boolean(exp.delivery) && deliveryParsed?.deliveryId === exp.delivery,
    entitlementMatches:
      Boolean(exp.entitlement) && deliveryParsed?.entitlementId === exp.entitlement,
    entitlementVersionPresent:
      typeof deliveryParsed?.entitlementVersion === "string" &&
      deliveryParsed.entitlementVersion.trim().length > 0 &&
      deliveryParsed.entitlementVersion !== "未提供",
  };
  return {
    ...checks,
    allMatched: Object.values(checks).every(Boolean),
  };
}

// UC-08.entry (F11, service-agent -> delivery-operator):
// Compare publication signed audience snapshot in DOM against per-member delivery & entitlement snapshot.
export async function runUc08Entry(ctx) {
  const model = ctx.records.model;
  const pubPath = `/api/v1/publications/${model.publication}`;
  const pubListPath = "/api/v1/publications";
  const deliveriesPath = "/api/v1/deliveries";

  const [pubListRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(pubListPath, "GET")),
    ctx.visit("service-agent", "/publications"),
  ]);
  ctx.check("publications_list_200", pubListRes.status() === 200, 200, pubListRes.status());
  const pubListBody = await pubListRes.json();
  const pubApi = (pubListBody.items || []).find(item => item.id === model.publication) || null;
  ctx.check("publication_present_in_api", Boolean(pubApi), model.publication, pubApi?.id ?? null);

  const table = ctx.page.locator('table[aria-label="發布清單"]');
  await table.waitFor();
  await ctx.before();

  const row = table.locator("tbody tr").filter({ hasText: model.publication }).first();
  await row.waitFor();
  await row.locator("details summary", { hasText: "簽署與受眾快照" }).click();
  ctx.interact("click", "簽署與受眾快照", model.publication);
  const rowText = await row.innerText();
  const pubParsed = parsePublicationSnapshotBlock(rowText);

  ctx.check("pub_report_version_in_dom", pubParsed.reportVersionId === model.version, model.version, pubParsed.reportVersionId);
  ctx.check("pub_signature_in_dom", pubParsed.signatureId === model.signature, model.signature, pubParsed.signatureId);
  ctx.check("pub_audience_snapshot_in_dom", pubParsed.audienceSnapshotId === model.audience, model.audience, pubParsed.audienceSnapshotId);
  ctx.check("pub_snapshot_sha256_in_dom", pubParsed.snapshotSha256 === model.snapshot_sha256, model.snapshot_sha256, pubParsed.snapshotSha256);
  ctx.check("pub_rule_version_in_dom", Boolean(pubParsed.ruleVersion), "non-empty rule_version", pubParsed.ruleVersion);
  ctx.check("pub_recipient_count_in_dom", typeof pubParsed.recipientCount === "number" && pubParsed.recipientCount >= 1, ">= 1", pubParsed.recipientCount);

  await ctx.ensureVisibleInViewport(row, "UC-08.entry publication snapshot row", "center");
  await ctx.extra("publication");

  // Follow the row action to /deliveries?publication=... as service-agent, and read original publication handoff.
  const [audienceRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(pubPath, "GET")),
    ctx.visit(...ctx.handoff("audience")),
  ]);
  ctx.check("publication_detail_200", audienceRes.status() === 200, 200, audienceRes.status());
  const audienceBody = await audienceRes.json();

  // Switch to delivery-operator using handoff("model") -> /deliveries?delivery=<id>.
  const [delRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(deliveriesPath, "GET")),
    ctx.visit(...ctx.handoff("model")),
  ]);
  ctx.check("deliveries_get_200", delRes.status() === 200, 200, delRes.status());
  const delBody = await delRes.json();
  const delApi = (delBody.items || []).find(item => item.id === model.delivery) || null;
  ctx.check("delivery_present_in_api", Boolean(delApi), model.delivery, delApi?.id ?? null);

  const detailHeader = ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "重驅與收件對帳" }).first();
  await detailHeader.waitFor();
  ctx.interact("click", "開啟交付明細（handoff model）", model.delivery);
  const headerText = await detailHeader.innerText();
  const deliveryParsed = parseDeliveryDetailHeader(headerText);
  const matched = verifyPublicationMatchesDelivery(pubParsed, deliveryParsed, model);

  ctx.check("delivery_publication_in_dom", deliveryParsed.publicationId === model.publication, model.publication, deliveryParsed.publicationId);
  ctx.check("delivery_customer_in_dom", matched.customerMatches, model.customer, deliveryParsed.customerId);
  ctx.check("delivery_id_in_dom", matched.deliveryMatches, model.delivery, deliveryParsed.deliveryId);
  ctx.check("delivery_entitlement_in_dom", matched.entitlementMatches, model.entitlement, deliveryParsed.entitlementId);
  ctx.check("delivery_entitlement_version_in_dom", matched.entitlementVersionPresent, "non-empty entitlement_version", deliveryParsed.entitlementVersion);
  ctx.check("publication_delivery_snapshot_match", matched.allMatched, true, matched);

  ctx.item.original_ids = {
    publication_id: model.publication,
    publication_version: audienceBody.version ?? pubApi?.version ?? null,
    report_version_id: model.version,
    signature_id: model.signature,
    audience_snapshot_id: model.audience,
    snapshot_sha256: model.snapshot_sha256,
    rule_version: pubParsed.ruleVersion,
    delivery_id: model.delivery,
    delivery_version: delApi?.version ?? null,
    customer_id: model.customer,
    entitlement_id: model.entitlement,
    entitlement_version: deliveryParsed.entitlementVersion,
  };

  await ctx.ensureVisibleInViewport(detailHeader, "UC-08.entry delivery detail header", "center");
  await ctx.after();
}

export async function runBrowserOperations(args) {
  if (typeof sharedOps.runOperationsSession !== "function") {
    throw new Error(
      "shared tools/ux4-uat-operations-windows/operations.mjs does not yet export runOperationsSession; " +
      "request write_scopes expansion for tools/ux4-uat-operations-windows/operations.mjs and " +
      "tools/ux4-uat-operations-windows/run_operations.py before hosted Edge execution"
    );
  }
  return sharedOps.runOperationsSession(args, {
    scopes: SCOPES,
    executionOrder: EXECUTION_ORDER,
    handlers: {
      "UC-08.entry": runUc08Entry,
    },
  });
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const parseCliArgs = sharedOps.parseCliArgs;
  if (typeof parseCliArgs !== "function") {
    console.error("shared operations.mjs does not yet export parseCliArgs");
    process.exitCode = 1;
  } else {
    runBrowserOperations(parseCliArgs(process.argv.slice(2))).catch(err => {
      console.error(err instanceof Error ? err.message : String(err));
      process.exitCode ||= 1;
    });
  }
}
