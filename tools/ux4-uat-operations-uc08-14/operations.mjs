// Hosted Windows Edge UI operations collector for UX4-UAT-DEV-8 (UC-08..UC-14).
// Uses the single shared session, CLI, visibility, and validator entrypoint in
// ../ux4-uat-operations-windows/operations.mjs (no duplicate harness or wrappers).
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
import {
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  ProductDefectError,
  SCHEMA,
  STATES,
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
  runOperationsSession,
  sanitizeHttpPath,
  selectExecutionPlan,
  validateEvidenceBundle,
  validateItemRecord,
} from "../ux4-uat-operations-windows/operations.mjs";

export {
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  ProductDefectError,
  SCHEMA,
  STATES,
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
  runOperationsSession,
  sanitizeHttpPath,
  selectExecutionPlan,
  validateEvidenceBundle,
  validateItemRecord,
};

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

// Parse original card text from CorrectionWorkspace.tsx (/publications/:id at 7253c900).
// Note: UI-17 at 7253c900 only mounts /publications/:id (no /publications list route);
// CorrectionWorkspace renders state, recipient_count, and report_version_id in DOM,
// while signature_id, audience_snapshot_id, rule_version, and snapshot_sha256 are unrendered.
export function parsePublicationOriginalCard(text) {
  const normalized = normalizeText(text);
  const stateMatch = normalized.match(/狀態：([^\s]+)/);
  const recipientMatch = normalized.match(/受眾人數：(\d+)/);
  const reportMatch = normalized.match(/報告版本：([^\s]+)/);
  return {
    state: stateMatch ? stateMatch[1] : null,
    recipientCount: recipientMatch ? Number(recipientMatch[1]) : null,
    reportVersionId: reportMatch ? reportMatch[1] : null,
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
    publicationStatePublished: pubParsed?.state === "published",
    reportVersionMatches:
      Boolean(exp.version) && pubParsed?.reportVersionId === exp.version,
    recipientCountOne:
      typeof pubParsed?.recipientCount === "number" && pubParsed.recipientCount === 1,
    publicationMatches:
      Boolean(exp.publication) && deliveryParsed?.publicationId === exp.publication,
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
// Open scenario audience (/publications/:id, CorrectionWorkspace) and cross-check
// against scenario model (/deliveries?publication=..., RedriveReconciliation).
export async function runUc08Entry(ctx) {
  const model = ctx.records.model;
  const pubPath = `/api/v1/publications/${model.publication}`;
  const deliveriesPath = "/api/v1/deliveries";

  const [audRole, audHashPath] = ctx.handoff("audience");
  const [audienceRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(pubPath, "GET")),
    ctx.visit(audRole, audHashPath),
  ]);
  ctx.check("publication_detail_200", audienceRes.status() === 200, 200, audienceRes.status());
  const pubApi = await audienceRes.json();

  await ctx.page.getByRole("heading", { name: `原發布 ${model.publication}`, exact: true }).waitFor();
  const origArticle = ctx.page.locator('article[aria-labelledby="original-heading"]');
  await origArticle.waitFor();
  await ctx.ensureVisibleInViewport(origArticle, "UC-08.entry publication original card", "start");
  await ctx.before();

  const origText = await origArticle.innerText();
  const pubParsed = parsePublicationOriginalCard(origText);
  ctx.check("pub_state_in_dom", pubParsed.state === "published", "published", pubParsed.state);
  ctx.check("pub_recipient_count_in_dom", pubParsed.recipientCount === 1, 1, pubParsed.recipientCount);
  ctx.check("pub_report_version_in_dom", pubParsed.reportVersionId === model.version, model.version, pubParsed.reportVersionId);

  // Explicit note: UI-17 at 7253c900 only mounts /publications/:id (CorrectionWorkspace),
  // which does not render signature_id, audience_snapshot_id, rule_version, or snapshot_sha256 in DOM.
  ctx.check("api_only_pub_signature_matches", pubApi.signature_id === model.signature, model.signature, pubApi.signature_id);
  ctx.check("api_only_pub_audience_snapshot_matches", pubApi.audience_snapshot_id === model.audience, model.audience, pubApi.audience_snapshot_id);
  ctx.check("api_only_pub_snapshot_sha256_matches", pubApi.audience?.snapshot_sha256 === model.snapshot_sha256, model.snapshot_sha256, pubApi.audience?.snapshot_sha256 ?? null);
  ctx.check("api_only_pub_rule_version_present", Boolean(pubApi.audience?.rule_version), "non-empty rule_version", pubApi.audience?.rule_version ?? null);

  // Switch to delivery-operator on /deliveries?publication=<id> and filter by member customer ID.
  const [delRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(deliveriesPath, "GET")),
    ctx.visit("delivery-operator", `/deliveries?publication=${encodeURIComponent(model.publication)}`),
  ]);
  ctx.check("deliveries_get_200", delRes.status() === 200, 200, delRes.status());
  const delBody = await delRes.json();
  const delApi = (delBody.items || []).find(item => item.id === model.delivery) || null;
  ctx.check("delivery_present_in_api", Boolean(delApi), model.delivery, delApi?.id ?? null);

  const memberFilter = ctx.page.getByLabel("會員 ID");
  await memberFilter.waitFor();
  await memberFilter.fill(model.customer);
  ctx.interact("fill", "會員 ID", model.customer);

  const summaryPanel = ctx.page.locator("section.panel").filter({ hasText: `發布 ${model.publication}` }).first();
  await summaryPanel.waitFor();
  const summaryText = normalizeText(await summaryPanel.innerText());
  ctx.check("filtered_deliveries_count_one", summaryText.includes("共 1 筆"), "共 1 筆", summaryText);

  const delRow = ctx.page.locator(".m09-table-scroll tbody tr").filter({ hasText: model.delivery }).first();
  await delRow.waitFor();
  await ctx.ensureVisibleInViewport(delRow, "UC-08.entry filtered delivery row", "center");
  await ctx.extra("deliveries-list");

  await delRow.getByRole("button", { name: "查看原始回執與對帳", exact: true }).click();
  ctx.interact("click", "查看原始回執與對帳", model.delivery);

  const detailHeader = ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "重驅與收件對帳" }).first();
  await detailHeader.waitFor();
  const headerText = await detailHeader.innerText();
  const deliveryParsed = parseDeliveryDetailHeader(headerText);
  const matched = verifyPublicationMatchesDelivery(pubParsed, deliveryParsed, model);

  ctx.check("delivery_publication_in_dom", matched.publicationMatches, model.publication, deliveryParsed.publicationId);
  ctx.check("delivery_customer_in_dom", matched.customerMatches, model.customer, deliveryParsed.customerId);
  ctx.check("delivery_id_in_dom", matched.deliveryMatches, model.delivery, deliveryParsed.deliveryId);
  ctx.check("delivery_entitlement_in_dom", matched.entitlementMatches, model.entitlement, deliveryParsed.entitlementId);
  ctx.check("delivery_entitlement_version_in_dom", matched.entitlementVersionPresent, "non-empty entitlement_version", deliveryParsed.entitlementVersion);
  ctx.check("publication_delivery_snapshot_match", matched.allMatched, true, matched);

  ctx.item.original_ids = {
    publication_id: model.publication,
    publication_version: pubApi.version ?? null,
    report_version_id: model.version,
    signature_id: pubApi.signature_id,
    audience_snapshot_id: pubApi.audience_snapshot_id,
    snapshot_sha256: pubApi.audience?.snapshot_sha256 ?? null,
    rule_version: pubApi.audience?.rule_version ?? null,
    delivery_id: model.delivery,
    delivery_version: delApi?.version ?? null,
    customer_id: model.customer,
    entitlement_id: model.entitlement,
    entitlement_version: deliveryParsed.entitlementVersion,
    ui_unrendered_fields_checked_via_api: [
      "signature_id",
      "audience_snapshot_id",
      "audience.snapshot_sha256",
      "audience.rule_version",
    ],
  };

  await ctx.ensureVisibleInViewport(detailHeader, "UC-08.entry delivery detail header", "center");
  await ctx.after();
}

export const HANDLERS = {
  "UC-08.entry": runUc08Entry,
};

export async function runUc08To14(session) {
  for (const id of session.selectedIds) {
    const handler = HANDLERS[id];
    assert.equal(typeof handler, "function", `missing handler for ${id}`);
    await session.runItem(id, handler);
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  runOperationsSession(parseCliArgs(process.argv.slice(2)), {
    scopes: SCOPES,
    executionOrder: EXECUTION_ORDER,
    run: runUc08To14,
  }).catch(err => {
    console.error(err instanceof Error ? err.message : String(err));
    process.exitCode ||= 1;
  });
}
