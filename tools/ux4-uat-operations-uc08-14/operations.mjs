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

// Parse workspace status banner from MemberPortfolioScreen.tsx (at 7253c900).
export function parseMemberWorkspaceStatus(text) {
  const normalized = normalizeText(text);
  const match = normalized.match(/^(.+?)\s*・\s*工作區版本\s+(\d+)$/);
  return {
    statusLabel: match ? match[1].trim() : null,
    version: match ? Number(match[2]) : null,
  };
}

// Pure check confirming Checkout.tsx exposes zero editable price/amount/currency/discount inputs.
export function findEditablePriceInputs(controls) {
  const list = Array.isArray(controls) ? controls : [];
  const pricePattern = /(price|amount|currency|discount|cost|fee|total|售價|價格|金額|折扣|幣別)/i;
  return list.filter(ctrl => {
    if (!ctrl || ctrl.disabled || ctrl.readOnly) return false;
    const type = String(ctrl.type || "").toLowerCase();
    if (["checkbox", "radio", "submit", "button", "hidden"].includes(type)) return false;
    const descriptor = `${ctrl.name || ""} ${ctrl.id || ""} ${ctrl.label || ""}`;
    return pricePattern.test(descriptor);
  });
}

const WORKSPACE_BASE = "/api/v1/member-portfolio-workspaces";
const SOURCES = ["S01", "S02", "S03", "S04", "S05", "S06", "S07"];
export const CRM_SOURCE_NAMES = {
  S01: "新客留資",
  S02: "活動後同意聯絡",
  S03: "線上升標準",
  S04: "標準升親帶",
  S05: "續約",
  S06: "年度回顧",
  S07: "客戶主動提出",
};

// Pure helpers for R1, R3, and R8 assertions (unit-tested in test_operations.mjs).
export function evaluateComplaintResolveGuard({ workResolveButtons, historyResolveButton }) {
  const workButtons = Array.isArray(workResolveButtons)
    ? workResolveButtons.map(label => normalizeText(label))
    : null;
  const workTabNoRecordResolve = Boolean(workButtons) && !workButtons.includes("記錄結案");
  const historyTabResolveDisabled = Boolean(
    historyResolveButton &&
    historyResolveButton.present === true &&
    historyResolveButton.disabled === true,
  );
  return {
    workTabNoRecordResolve,
    historyTabResolveDisabled,
    blocked: workTabNoRecordResolve && historyTabResolveDisabled,
  };
}

export function evaluatePositiveResolveControl({ workResolveButtons, historyResolveButton }) {
  const workButtons = Array.isArray(workResolveButtons)
    ? workResolveButtons.map(label => normalizeText(label))
    : null;
  const workTabHasRecordResolve = Boolean(workButtons) && workButtons.includes("記錄結案");
  const historyTabResolveEnabled = Boolean(
    historyResolveButton &&
    historyResolveButton.present === true &&
    historyResolveButton.disabled === false,
  );
  return {
    workTabHasRecordResolve,
    historyTabResolveEnabled,
    allowed: workTabHasRecordResolve && historyTabResolveEnabled,
  };
}

export function isActiveCrmSourceStatus(statusText, sourceCode) {
  const label = CRM_SOURCE_NAMES[sourceCode];
  if (!label) return false;
  return normalizeText(statusText).startsWith(`${label}・`);
}

export function parseCrmCohortCard(headingText, metaText) {
  const heading = normalizeText(headingText);
  const meta = normalizeText(metaText);
  const hMatch = heading.match(/^(.+?)\s*・\s*(v\d+)\s*・\s*(\d{4}-\d{2})$/);
  const mMatch = meta.match(/^(.+?)／(.+?)\s*・\s*(\d+)\s*天觀察期$/);
  if (!hMatch || !mMatch) return null;
  const offer = hMatch[1].trim();
  const ruleVersion = hMatch[2].trim();
  const month = hMatch[3].trim();
  const segment = mMatch[1].trim();
  const campaign = mMatch[2].trim();
  const maturityDays = Number(mMatch[3]);
  if (!offer || !ruleVersion || !month || !segment || !campaign || !Number.isInteger(maturityDays) || maturityDays <= 0) {
    return null;
  }
  return { offer, ruleVersion, month, segment, campaign, maturityDays };
}

export function compareCohortSnapshots(beforeList, afterList) {
  if (!Array.isArray(beforeList) || !Array.isArray(afterList) || beforeList.length === 0) {
    return { matched: false, count: 0, diffs: ["empty cohort snapshot"] };
  }
  if (beforeList.length !== afterList.length) {
    return {
      matched: false,
      count: beforeList.length,
      diffs: [`length mismatch: ${beforeList.length} vs ${afterList.length}`],
    };
  }
  const fields = ["offer", "ruleVersion", "month", "segment", "campaign", "maturityDays"];
  const diffs = [];
  for (let i = 0; i < beforeList.length; i += 1) {
    const before = beforeList[i];
    const after = afterList[i];
    if (!before || !after) {
      diffs.push(`cohort[${i}]: unparseable entry`);
      continue;
    }
    for (const field of fields) {
      if (before[field] !== after[field]) {
        diffs.push(`cohort[${i}].${field}: ${String(before[field])} !== ${String(after[field])}`);
      }
    }
  }
  return { matched: diffs.length === 0, count: beforeList.length, diffs };
}

export function evaluateEntitlementRows(rows, expectedCount) {
  const validRows = Array.isArray(rows) ? rows : [];
  const countMatches =
    Number.isInteger(expectedCount) && expectedCount >= 1 && validRows.length === expectedCount;
  const allActiveModelSignal =
    validRows.length > 0 &&
    validRows.every(
      row =>
        row &&
        normalizeText(row.service_code) === "model_signal_subscription" &&
        normalizeText(row.state) === "active",
    );
  return {
    countMatches,
    allActiveModelSignal,
    passed: countMatches && allActiveModelSignal,
  };
}

// =====================================================================
// Helpers shared across handlers in a single Stage 2 session
// =====================================================================

async function openMemberWorkspace(ctx, role, contractId) {
  const [listRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(WORKSPACE_BASE, "GET")),
    ctx.visit(role, "/entitlements"),
  ]);
  ctx.check("workspaces_list_200", listRes.status() === 200, 200, listRes.status());
  const btn = ctx.page.locator(`button[data-contract="${contractId}"]`);
  await btn.waitFor();
  const [detailRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`${WORKSPACE_BASE}/${contractId}`, "GET")),
    btn.click(),
  ]);
  ctx.interact("click", `開啟親帶契約 ${contractId}`);
  ctx.check("workspace_detail_200", detailRes.status() === 200, 200, detailRes.status());
  const detail = await detailRes.json();
  const statusEl = ctx.page.locator('.member-workspace p[role="status"]').filter({ hasText: "工作區版本" }).first();
  await statusEl.waitFor();
  const parsedStatus = parseMemberWorkspaceStatus(await statusEl.innerText());
  return { detail, statusEl, parsedStatus };
}

async function selectSourceTab(ctx, source, expectEndpoint = `/api/v1/crm/sources/${source}`) {
  const tab = ctx.page.getByRole("button", { name: new RegExp(`^${source}\\b`) }).first();
  await tab.waitFor();
  const [res] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(expectEndpoint, "GET")),
    tab.click(),
  ]);
  ctx.interact("click", `來源頁籤 ${source}`);
  return res;
}

async function openDecisionInboxCase(ctx, eventId, caseId) {
  await ctx.visit("analyst", "/research/candidates/decision-inbox");
  await ctx.page.locator("#decision-events-heading").waitFor();
  const closeBtn = ctx.page.locator(".decision-detail").getByRole("button", { name: "返回佇列", exact: true });
  if ((await closeBtn.count()) > 0 && (await closeBtn.isVisible())) {
    await closeBtn.click();
    ctx.interact("click", "返回佇列");
    await ctx.page.locator(".decision-detail").waitFor({ state: "detached" });
  }
  await ctx.page.locator('table[aria-label="決策事件"]').waitFor();
  await ctx.page.getByLabel("搜尋事件").fill(eventId);
  ctx.interact("fill", "搜尋事件", eventId);
  await Promise.all([
    ctx.page.waitForResponse(res =>
      new URL(res.url()).pathname === "/api/v1/decision-cases" &&
      res.request().method() === "GET" &&
      res.url().includes(encodeURIComponent(eventId)),
    ),
    ctx.page.locator("form.decision-filter button[type='submit']").click(),
  ]);
  ctx.interact("click", "搜尋");
  const row = ctx.page.locator('table[aria-label="決策事件"] tbody tr').filter({ hasText: eventId }).first();
  await row.waitFor();
  const [detailRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/decision-cases/${caseId}`, "GET")),
    row.getByRole("button", { name: eventId }).click(),
  ]);
  ctx.interact("click", `開啟事件 ${eventId}`);
  await ctx.page.locator("#decision-detail-title").waitFor();
  return { detailRes, detail: await detailRes.json() };
}

async function openCrmSource(ctx, role, route, source, cohorts = false) {
  const pattern = cohorts
    ? /^\/api\/v1\/crm\/sources\/S0[1-7]\/cohorts$/
    : /^\/api\/v1\/crm\/sources\/S0[1-7]$/;
  const [initRes] = await Promise.all([
    ctx.page.waitForResponse(res => pattern.test(new URL(res.url()).pathname) && res.request().method() === "GET"),
    ctx.visit(role, route),
  ]);
  const loadedSource = new URL(initRes.url()).pathname.split("/")[5];
  if (loadedSource === source) {
    return initRes;
  }
  const targetEndpoint = cohorts ? `/api/v1/crm/sources/${source}/cohorts` : `/api/v1/crm/sources/${source}`;
  return selectSourceTab(ctx, source, targetEndpoint);
}

async function createAndSimulateCrmRule(ctx, source, effectiveFromLocal, expectedNumber) {
  const res = await openCrmSource(ctx, "sales-supervisor", "/crm/worklists", source);
  ctx.check(`crm_${source}_get_200`, res.status() === 200, 200, res.status());
  const details = ctx.page.locator("details").filter({ hasText: "建立下一版草稿" }).first();
  await details.waitFor();
  if (!(await details.evaluate(el => el.open))) {
    await details.locator("summary").click();
    ctx.interact("click", "建立下一版草稿");
  }
  const form = details.locator("form.m10-source-form");
  await form.locator('input[name="effective_from"]').fill(effectiveFromLocal);
  ctx.interact("fill", "生效時間（台北）", effectiveFromLocal);
  await form.locator('input[name="maturity_days"]').fill("30");
  await form.locator('input[name="minimum_sample"]').fill("5");
  await form.locator('input[name="minimum_signals"]').fill("1");
  const [draftRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/crm/sources/${source}/rules`, "POST")),
    form.getByRole("button", { name: "儲存草稿", exact: true }).click(),
  ]);
  ctx.interact("click", `儲存草稿 v${expectedNumber}`);
  ctx.check(`draft_v${expectedNumber}_200`, draftRes.status() === 200 || draftRes.status() === 201, "200/201", draftRes.status());
  const draftBody = await draftRes.json();
  ctx.check(`draft_v${expectedNumber}_number`, draftBody.number === expectedNumber, expectedNumber, draftBody.number);

  const ruleRow = ctx.page.locator(".m10-table-scroll tbody tr").filter({ has: ctx.page.locator("td", { hasText: new RegExp(`^v${expectedNumber}$`) }) }).first();
  await ruleRow.waitFor();
  const [simRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/crm/sources/${source}/rules`, "POST")),
    ruleRow.getByRole("button", { name: "模擬", exact: true }).click(),
  ]);
  ctx.interact("click", `模擬 v${expectedNumber}`);
  ctx.check(`simulate_v${expectedNumber}_200`, simRes.status() === 200, 200, simRes.status());
  const simBody = await simRes.json();
  await ruleRow.filter({ hasText: "待核准" }).waitFor();
  return { ruleRow, simBody };
}

// =====================================================================
// UC-08 (F11): Publication & Per-Member Delivery / Recovery
// =====================================================================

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

async function runUc08Normal(ctx) {
  const { model, private: priv } = ctx.records;
  const [mRole, mPath] = ctx.handoff("model");
  const [mRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/deliveries", "GET")),
    ctx.visit(mRole, mPath),
  ]);
  ctx.check("model_deliveries_200", mRes.status() === 200, 200, mRes.status());
  const mBody = await mRes.json();
  const mItem = (mBody.items || []).find(item => item.id === model.delivery);
  ctx.check("model_item_present", Boolean(mItem), model.delivery, mItem?.id ?? null);

  const modelRow = ctx.page.locator(".m09-table-scroll tbody tr").filter({ hasText: model.delivery }).first();
  await modelRow.waitFor();
  const modelRowText = normalizeText(await modelRow.innerText());
  ctx.check("model_delivered_not_read_in_dom",
    modelRowText.includes("已送達") && !modelRowText.includes("已讀"),
    "已送達且未讀", modelRowText);
  const modelCells = await modelRow.locator("td").allInnerTexts();
  ctx.check("model_read_at_unprovided", normalizeText(modelCells[7]) === "未提供" || normalizeText(modelCells[7]).includes("不支援"), "未提供 or 不支援", normalizeText(modelCells[7]));
  await ctx.ensureVisibleInViewport(modelRow, "UC-08.normal model row", "center");
  await ctx.before();

  await modelRow.getByRole("button", { name: "查看原始回執與對帳", exact: true }).click();
  ctx.interact("click", "查看原始回執與對帳", model.delivery);
  const modelHeader = ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "重驅與收件對帳" }).first();
  await modelHeader.waitFor();
  const mHeaderText = normalizeText(await modelHeader.innerText());
  ctx.check("model_header_delivered", mHeaderText.includes("目前狀態：delivered") && mHeaderText.includes(model.customer), "delivered / member-a", mHeaderText);
  await ctx.ensureVisibleInViewport(modelHeader, "UC-08.normal model detail", "center");
  await ctx.extra("model-detail");

  const [pRole, pPath] = ctx.handoff("private");
  const [pRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/deliveries", "GET")),
    ctx.visit(pRole, pPath),
  ]);
  ctx.check("private_deliveries_200", pRes.status() === 200, 200, pRes.status());
  const pBody = await pRes.json();
  const pItem = (pBody.items || []).find(item => item.id === priv.delivery);
  ctx.check("private_item_present", Boolean(pItem), priv.delivery, pItem?.id ?? null);

  const privRow = ctx.page.locator(".m09-table-scroll tbody tr").filter({ hasText: priv.delivery }).first();
  await privRow.waitFor();
  const privCells = await privRow.locator("td").allInnerTexts();
  const privRowText = normalizeText(await privRow.innerText());
  ctx.check("private_accepted_not_delivered_in_dom",
    privRowText.includes("供應商已受理") && normalizeText(privCells[6]) === "未提供",
    "供應商已受理 / delivered_at 未提供", privRowText);
  await privRow.getByRole("button", { name: "查看原始回執與對帳", exact: true }).click();
  ctx.interact("click", "查看原始回執與對帳", priv.delivery);
  const privHeader = ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "重驅與收件對帳" }).first();
  await privHeader.waitFor();
  const pHeaderText = normalizeText(await privHeader.innerText());
  ctx.check("private_header_accepted_distinct",
    pHeaderText.includes("目前狀態：accepted") &&
    pHeaderText.includes(priv.customer) &&
    priv.delivery !== model.delivery &&
    priv.customer !== model.customer,
    "accepted / member-b distinct from model", pHeaderText);

  ctx.item.original_ids = {
    model_delivery_id: model.delivery,
    model_delivery_version: mItem?.version ?? null,
    model_state: mItem?.state ?? null,
    private_delivery_id: priv.delivery,
    private_delivery_version: pItem?.version ?? null,
    private_state: pItem?.state ?? null,
  };
  await ctx.ensureVisibleInViewport(privHeader, "UC-08.normal private detail", "center");
  await ctx.after();
}

async function runUc08Exception(ctx) {
  const unknownId = ctx.records.recovery.unknown[0];
  const [res] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/deliveries", "GET")),
    ctx.visit("delivery-operator", `/deliveries?delivery=${encodeURIComponent(unknownId)}`),
  ]);
  ctx.check("unknown_deliveries_200", res.status() === 200, 200, res.status());
  const body = await res.json();
  const item = (body.items || []).find(row => row.id === unknownId);
  ctx.check("unknown_item_present", Boolean(item), unknownId, item?.id ?? null);

  const unknownRow = ctx.page.locator(".m09-table-scroll tbody tr").filter({ hasText: unknownId }).first();
  await unknownRow.waitFor();
  await unknownRow.getByRole("button", { name: "查看原始回執與對帳", exact: true }).click();
  ctx.interact("click", "查看原始回執與對帳", unknownId);

  const detailHeader = ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "重驅與收件對帳" }).first();
  await detailHeader.waitFor();
  await ctx.ensureVisibleInViewport(detailHeader, "UC-08.exception unknown header", "center");
  await ctx.before();

  const headerText = normalizeText(await detailHeader.innerText());
  ctx.check("unknown_state_and_no_resend_warning",
    headerText.includes("目前狀態：unknown") &&
    headerText.includes("結果未明，僅查詢原交付，不重送。"),
    "unknown / 結果未明，僅查詢原交付，不重送。", headerText);

  const redriveBtn = ctx.page.getByRole("button", { name: "送出重驅申請", exact: true });
  await redriveBtn.waitFor();
  const redriveDisabled = await redriveBtn.isDisabled();
  ctx.check("redrive_button_disabled_for_unknown", redriveDisabled, true, redriveDisabled);

  ctx.item.original_ids = {
    delivery_id: unknownId,
    delivery_version: item?.version ?? null,
    delivery_state: item?.state ?? null,
    redrive_disabled: redriveDisabled,
  };
  await ctx.ensureVisibleInViewport(redriveBtn, "UC-08.exception disabled redrive button", "center");
  await ctx.after();
}

async function runUc08Return(ctx) {
  const recoverableId = ctx.records.recovery.recoverable;
  const [res] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/deliveries", "GET")),
    ctx.visit("delivery-operator", `/deliveries?delivery=${encodeURIComponent(recoverableId)}`),
  ]);
  ctx.check("recoverable_deliveries_200", res.status() === 200, 200, res.status());
  const beforeBody = await res.json();
  const beforeItem = (beforeBody.items || []).find(row => row.id === recoverableId);
  ctx.check("recoverable_initial_unknown", beforeItem?.state === "unknown", "unknown", beforeItem?.state ?? null);

  const detailHeader = ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "重驅與收件對帳" }).first();
  await detailHeader.waitFor();
  await ctx.ensureVisibleInViewport(detailHeader, "UC-08.return before reconcile", "center");
  await ctx.before();

  const reasonInput = ctx.page.locator("#m09-reason");
  await reasonInput.fill("uc08_reconcile_original");
  ctx.interact("fill", "對帳原因", "uc08_reconcile_original");
  const reconcileBtn = ctx.page.getByRole("button", { name: "查詢供應商並對帳", exact: true });
  await reconcileBtn.waitFor();

  const [recRes, reloadRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/deliveries/${recoverableId}/reconciliation`, "POST")),
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/deliveries", "GET")),
    reconcileBtn.click(),
  ]);
  ctx.interact("click", "查詢供應商並對帳", recoverableId);
  ctx.check("reconciliation_post_202", recRes.status() === 200 || recRes.status() === 202, "200/202", recRes.status());
  const recBody = await recRes.json();
  const reloadBody = await reloadRes.json().catch(() => ({}));
  const afterItem = (reloadBody.items || []).find(row => row.id === recoverableId) || recBody;

  await ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "synthetic-original-message" }).waitFor();
  const afterText = normalizeText(await detailHeader.innerText());
  ctx.check("delivery_id_preserved_in_dom", afterText.includes(`交付 ${recoverableId}`), recoverableId, afterText);
  ctx.check("provider_ref_reconciled_in_dom", afterText.includes("synthetic-original-message"), "synthetic-original-message", afterText);
  ctx.check("reconciled_state_not_unknown", !afterText.includes("目前狀態：unknown"), "not unknown", afterText);
  const afterVersion = afterItem.version ?? recBody.version ?? 0;
  ctx.check("delivery_version_incremented", afterVersion > (beforeItem?.version ?? 0), `> ${beforeItem?.version}`, afterVersion);

  ctx.item.original_ids = {
    delivery_id: recoverableId,
    delivery_version_before: beforeItem?.version ?? null,
    delivery_version_after: afterVersion,
    delivery_version: afterVersion,
    state_before: beforeItem?.state ?? null,
    state_after: afterItem.state ?? recBody.state ?? null,
    provider_message_ref: afterItem.provider_message_ref ?? recBody.provider_message_ref ?? null,
    reconciliation_http_status: recRes.status(),
  };
  await ctx.ensureVisibleInViewport(detailHeader, "UC-08.return reconciled header", "center");
  await ctx.after();
}

async function runUc08Recovered(ctx) {
  const model = ctx.records.model;
  const [mRole, mPath] = ctx.handoff("model");
  const [delRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/deliveries", "GET")),
    ctx.visit(mRole, mPath),
  ]);
  ctx.check("deliveries_get_200", delRes.status() === 200, 200, delRes.status());
  const delBody = await delRes.json();
  const delItem = (delBody.items || []).find(item => item.id === model.delivery);

  const receiptsSection = ctx.page.locator("section.m09-panel").filter({ hasText: "原始回執" }).first();
  await receiptsSection.waitFor();
  const articles = receiptsSection.locator("article");
  const receiptCount = await articles.count();
  const sectionText = normalizeText(await receiptsSection.innerText());
  ctx.check("deduplicated_single_receipt_in_dom", receiptCount === 1, 1, receiptCount);
  ctx.check("receipt_id_and_event_visible",
    sectionText.includes(model.receipt) && sectionText.includes(model.receipt_event),
    `${model.receipt} / ${model.receipt_event}`, sectionText);
  await ctx.ensureVisibleInViewport(receiptsSection, "UC-08.recovered single receipt", "center");
  await ctx.before();

  // R5: Check UI-17 CorrectionWorkspace as analyst-reviewer, the sole role with
  // link_publication_correction (apps/api/src/modules/publication/service.py:327,928).
  // Separate the role/read-permission check from the missing 2nd published replacement data gap.
  const [, audPath] = ctx.handoff("audience");
  const [pubRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/publications/${model.publication}`, "GET")),
    ctx.visit("analyst-reviewer", audPath),
  ]);
  const pubStatus = pubRes.status();
  if (pubStatus === 403) {
    const deniedHeading = ctx.page.getByRole("heading", { name: "無權限", exact: true });
    await deniedHeading.waitFor();
    const deniedMain = ctx.page.locator("main").first();
    const deniedText = normalizeText(await deniedMain.innerText());
    await ctx.ensureVisibleInViewport(deniedMain, "UC-08.recovered analyst-reviewer 403", "center");
    await ctx.after();

    ctx.item.original_ids = {
      delivery_id: model.delivery,
      delivery_version: delItem?.version ?? null,
      receipt_id: model.receipt,
      receipt_event: model.receipt_event,
      receipt_count_in_dom: receiptCount,
      publication_id: model.publication,
      authorized_correction_role: "analyst-reviewer",
      analyst_reviewer_get_status: pubStatus,
      analyst_reviewer_dom_message: deniedText,
      separate_data_gap: "MODEL-SYN-01 僅預置單一已發布版本，另缺第二筆已發布替代發布與撤回情境（追 #111）",
    };
    throw new ProductDefectError(
      `analyst-reviewer 具 link_publication_correction 權限（publication/service.py:327,928），但 get_publication（publication/service.py:393）遺漏 analyst_reviewer 致開啟 UI-17 回 HTTP 403「無權限」無法查看更正表單；資料缺件另列：MODEL-SYN-01 僅預置單一已發布版本，缺第二筆已發布替代發布與撤回情境（追 #111）`,
      {
        productCard: "UX5-DELIVERY",
        productFile: "apps/api/src/modules/publication/service.py",
        devFixCommit: "未修正（截至 dev，publication/service.py get_publication 仍僅授權 analyst/service_agent/compliance_reviewer，未含 analyst_reviewer）",
        expected: "HTTP 200 and enabled 建立更正關聯 form",
        actual: `HTTP ${pubStatus}: ${deniedText}`,
      },
    );
  }

  ctx.check("publication_get_200", pubStatus === 200, 200, pubStatus);
  const pubBody = await pubRes.json();
  const corrForm = ctx.page.locator('form[aria-label="建立更正關聯"]');
  await corrForm.waitFor();
  const replacementInput = corrForm.locator("#replacement-publication-id");
  await replacementInput.waitFor();
  const inputDisabled = await replacementInput.isDisabled();
  await ctx.ensureVisibleInViewport(corrForm, "UC-08.recovered correction form", "center");
  await ctx.after();

  ctx.item.original_ids = {
    delivery_id: model.delivery,
    delivery_version: delItem?.version ?? null,
    receipt_id: model.receipt,
    receipt_event: model.receipt_event,
    receipt_count_in_dom: receiptCount,
    publication_id: model.publication,
    publication_version: pubBody.version ?? null,
    authorized_correction_role: "analyst-reviewer",
    analyst_reviewer_get_status: pubStatus,
    correction_input_disabled: inputDisabled,
  };
  if (inputDisabled) {
    const formText = normalizeText(await corrForm.innerText());
    throw new ProductDefectError(
      `analyst-reviewer 讀取 published 發布回 HTTP 200，但建立更正關聯表單仍停用（${formText}）；資料缺件另列：MODEL-SYN-01 僅預置單一已發布版本`,
      {
        productCard: "UX5-DELIVERY",
        productFile: "apps/api/src/modules/publication/service.py",
        devFixCommit: "未修正（截至 dev，publication/service.py get_publication 仍僅授權 analyst/service_agent/compliance_reviewer，未含 analyst_reviewer）",
        expected: "enabled replacement input for analyst-reviewer",
        actual: formText,
      },
    );
  }
  ctx.setNotRun(
    `已在畫面核對 model.delivery (${model.delivery}) 之原始回執去重：僅 1 筆回執（${model.receipt}）與對應事件（${model.receipt_event}），且 analyst-reviewer 可開啟並使用 UI-17 更正表單。但手動合成環境（manual_scenarios.py）對 MODEL-SYN-01 僅預置單一已發布版本（${model.publication}），缺第二份已發布的替代發布可供驗證更正連結（link_publication_correction）與撤回後重查情境（追 #111），故記 not_run。`,
    [
      "同組合（MODEL-SYN-01）之第二筆已發布替代發布（replacement_publication_id），以於 UI-17 驗證更正連結與撤回追溯",
    ],
  );
}

// =====================================================================
// UC-09 (F12): Dedicated Portfolio Authorization (entry/normal/exception BEFORE UC-10;
// return/recovered VERY LAST per EXECUTION_ORDER)
// =====================================================================

async function runUc09Entry(ctx) {
  const contractId = ctx.records.private.contract;
  const { detail, statusEl, parsedStatus } = await openMemberWorkspace(ctx, "member-portfolio-advisor", contractId);
  await ctx.before();
  ctx.check("advisor_workspace_active_in_dom", parsedStatus.statusLabel === "專屬投組可使用", "專屬投組可使用", parsedStatus.statusLabel);
  const headingText = normalizeText(await ctx.page.locator("h2").filter({ hasText: contractId }).first().innerText());
  ctx.check("advisor_contract_heading_in_dom", headingText.includes(contractId), contractId, headingText);
  const expiryEl = ctx.page.locator("p").filter({ hasText: "親帶權益效期" }).first();
  await expiryEl.waitFor();
  const expiryVisible = await expiryEl.isVisible();
  const expiryText = normalizeText(await expiryEl.innerText());
  const expiryTimeText = normalizeText(await expiryEl.locator("time").innerText());
  ctx.check("advisor_entitlement_expiry_visible", expiryVisible && expiryTimeText.length > 0, "visible 親帶權益效期 with timestamp", expiryText);
  ctx.item.original_ids = {
    contract_id: contractId,
    workspace_version: detail.version,
    status: detail.status,
    entitlement_id: detail.entitlement_id ?? null,
    entitlement_valid_until_in_dom: expiryTimeText,
  };
  await ctx.ensureVisibleInViewport(statusEl, "UC-09.entry advisor workspace status", "start");
  await ctx.after();
}

async function runUc09Normal(ctx) {
  const priv = ctx.records.private;
  const { detail, statusEl, parsedStatus } = await openMemberWorkspace(ctx, "member-portfolio-supervisor", priv.contract);
  await ctx.before();
  const authSection = ctx.page.locator("section.panel.member-workspace").filter({ hasText: "資料授權" }).first();
  const authDl = await ctx.readDefinitionList(authSection.locator("dl.member-fields"));
  ctx.check("auth_scope_analysis_in_dom", (authDl["授權用途"] || "").includes("專屬投組分析"), "專屬投組分析", authDl["授權用途"]);
  ctx.check("auth_version_in_dom", Boolean(authDl["授權版本"]) && Number(authDl["授權版本"]) >= 1, ">= 1", authDl["授權版本"]);

  const sourceSection = ctx.page.locator("section.panel.member-workspace").filter({ hasText: "Agent 與資料來源" }).first();
  const srcDl = await ctx.readDefinitionList(sourceSection.locator("dl.member-fields"));
  ctx.check("portfolio_ref_matches_in_dom", srcDl["Member Portfolio reference"] === priv.portfolio, priv.portfolio, srcDl["Member Portfolio reference"]);
  ctx.check("agent_ref_present_in_dom", Boolean(srcDl["Pantheon Agent reference"]), "non-empty agent_ref", srcDl["Pantheon Agent reference"]);
  ctx.check("status_active_in_dom", parsedStatus.statusLabel === "專屬投組可使用", "專屬投組可使用", parsedStatus.statusLabel);

  ctx.item.original_ids = {
    contract_id: priv.contract,
    workspace_version: detail.version,
    authorization_version: detail.authorization?.version ?? null,
    member_portfolio_ref: srcDl["Member Portfolio reference"],
    agent_ref: srcDl["Pantheon Agent reference"],
    advisor_id: detail.portfolio?.advisor_id ?? null,
  };
  await ctx.ensureVisibleInViewport(sourceSection, "UC-09.normal supervisor source binding", "center");
  await ctx.after();
}

async function runUc09Exception(ctx) {
  const priv = ctx.records.private;
  const [listRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(WORKSPACE_BASE, "GET")),
    ctx.visit("member-a", "/entitlements"),
  ]);
  ctx.check("member_a_workspaces_200", listRes.status() === 200, 200, listRes.status());
  const emptyMsg = ctx.page.locator("#ux4-12").getByText("目前沒有可檢視的親帶契約。", { exact: true });
  await emptyMsg.waitFor();
  await ctx.page.locator("#ux4-12").getByText("目前沒有可撤回的資料授權。", { exact: true }).waitFor();
  await ctx.before();
  const privateContractCount = await ctx.page.locator(`button[data-contract="${priv.contract}"]`).count();
  ctx.check("private_contract_absent_for_member_a", privateContractCount === 0, 0, privateContractCount);
  const bodyText = normalizeText(await ctx.page.locator("#ux4-12").innerText());
  ctx.check("member_a_empty_workspace_text",
    bodyText.includes("目前沒有可檢視的親帶契約。") && bodyText.includes("目前沒有可撤回的資料授權。"),
    "目前沒有可檢視的親帶契約。 / 目前沒有可撤回的資料授權。", bodyText);
  const skipLink = ctx.page.getByRole("link", { name: "跳到主要內容", exact: true });
  await skipLink.focus();
  await ctx.page.keyboard.press("Enter");
  ctx.interact("keyboard", "跳到主要內容", "Enter");

  // Confirm member-a's own upgrade application version for traceable original_ids.
  const [upRole, upPath] = ctx.handoff("upgrade");
  const [upRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/subscriptions/applications/${ctx.records.upgrade.application_id}`, "GET")),
    ctx.visit(upRole, upPath),
  ]);
  ctx.check("member_a_upgrade_200", upRes.status() === 200, 200, upRes.status());
  const upBody = await upRes.json();

  ctx.item.original_ids = {
    denied_contract_id: priv.contract,
    member_a_application_id: ctx.records.upgrade.application_id,
    member_a_application_version: upBody.application_version ?? null,
    member_a_workspaces_count: 0,
  };
  await ctx.ensureVisibleInViewport(ctx.page.locator('section[aria-labelledby="subscription-progress"]'), "UC-09.exception member-a own contract", "start");
  await ctx.after();
}

async function runUc09Return(ctx) {
  const priv = ctx.records.private;
  const [listRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(WORKSPACE_BASE, "GET")),
    ctx.visit("member-b", "/entitlements"),
  ]);
  ctx.check("member_b_workspaces_200", listRes.status() === 200, 200, listRes.status());

  const wdSection = ctx.page.locator('section[aria-labelledby="member-withdrawal-heading"]');
  await wdSection.waitFor();
  const wdRow = wdSection.locator("li").filter({ hasText: priv.contract }).first();
  await wdRow.waitFor();
  await ctx.ensureVisibleInViewport(wdSection, "UC-09.return withdrawable authorization", "start");
  await ctx.before();

  await wdRow.getByRole("button", { name: "撤回這筆授權", exact: true }).click();
  ctx.interact("click", "撤回這筆授權", priv.contract);
  const confirmBtn = wdRow.getByRole("button", { name: "確認撤回資料授權", exact: true });
  await confirmBtn.waitFor();
  const [wdRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`${WORKSPACE_BASE}/${priv.contract}/authorization`, "POST")),
    confirmBtn.click(),
  ]);
  ctx.interact("click", "確認撤回資料授權", priv.contract);
  ctx.check("withdraw_auth_post_200", wdRes.status() === 200, 200, wdRes.status());
  const wdBody = await wdRes.json();

  await wdSection.getByText("目前沒有可撤回的資料授權。", { exact: true }).waitFor();
  await ctx.extra("withdrawn");

  const { detail, statusEl, parsedStatus } = await openMemberWorkspace(ctx, "member-b", priv.contract);
  ctx.check("workspace_requires_reauth_in_dom",
    parsedStatus.statusLabel === "待會員確認資料用途",
    "待會員確認資料用途", parsedStatus.statusLabel);
  const authSection = ctx.page.locator("section.panel.member-workspace").filter({ hasText: "資料授權" }).first();
  const authDl = await ctx.readDefinitionList(authSection.locator("dl.member-fields"));
  ctx.check("no_active_auth_scope_in_dom",
    (authDl["授權用途"] || "").includes("尚無有效用途授權"),
    "尚無有效用途授權", authDl["授權用途"]);
  // Per member_portfolio/service.py:239, the member self-view intentionally retains historical portfolio display.
  const memberSourceSection = ctx.page.locator("section.panel.member-workspace").filter({ hasText: "Agent 與資料來源" }).first();
  await memberSourceSection.waitFor();
  const memberSrcDl = await ctx.readDefinitionList(memberSourceSection.locator("dl.member-fields"));
  ctx.check(
    "member_self_view_retains_historical_portfolio",
    memberSrcDl["Member Portfolio reference"] === priv.portfolio,
    priv.portfolio,
    memberSrcDl["Member Portfolio reference"] ?? null,
  );
  await ctx.ensureVisibleInViewport(statusEl, "UC-09.return member post-withdrawal status", "start");
  await ctx.extra("member-post-withdrawal");

  // Confirm member-portfolio-advisor loses access to the contract after revocation.
  const [advListRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(WORKSPACE_BASE, "GET")),
    ctx.visit("member-portfolio-advisor", "/entitlements"),
  ]);
  ctx.check("advisor_list_200_after_revocation", advListRes.status() === 200, 200, advListRes.status());
  const advRoot = ctx.page.locator("#ux4-12");
  await advRoot.getByText("目前沒有可檢視的親帶契約。", { exact: true }).waitFor();
  const advContractCount = await ctx.page.locator(`button[data-contract="${priv.contract}"]`).count();
  ctx.check("advisor_contract_hidden_after_revocation", advContractCount === 0, 0, advContractCount);
  await ctx.ensureVisibleInViewport(advRoot, "UC-09.return advisor hidden after revocation", "start");
  await ctx.extra("advisor-hidden");

  // Confirm member-portfolio-supervisor sees revoked status and NO usable binding.
  const { detail: supDetail, parsedStatus: supStatus } = await openMemberWorkspace(
    ctx, "member-portfolio-supervisor", priv.contract,
  );
  ctx.check("supervisor_status_requires_reauth",
    supStatus.statusLabel === "待會員確認資料用途",
    "待會員確認資料用途", supStatus.statusLabel);
  const supSourceSection = ctx.page.locator("section.panel.member-workspace").filter({ hasText: "Agent 與資料來源" }).first();
  await supSourceSection.waitFor();
  const supSourceText = normalizeText(await supSourceSection.innerText());
  const supBindingFieldsCount = await supSourceSection.locator("dl.member-fields").count();
  ctx.check(
    "supervisor_binding_unavailable_in_dom",
    supSourceText.includes("目前沒有可使用的來源與 Agent 關聯。") && supBindingFieldsCount === 0,
    "目前沒有可使用的來源與 Agent 關聯。 (0 binding fields)",
    { text: supSourceText, binding_fields_count: supBindingFieldsCount },
  );

  ctx.item.original_ids = {
    contract_id: priv.contract,
    workspace_version: detail.version ?? wdBody.version ?? null,
    supervisor_workspace_version: supDetail.version ?? null,
    authorization_version: detail.authorization?.version ?? null,
    status_after_withdrawal: detail.status,
    member_self_view_retained_portfolio_ref: memberSrcDl["Member Portfolio reference"] ?? null,
    member_self_view_note: "member_portfolio/service.py:239 對本人保留顯示原 Portfolio／Agent 關聯，主管與顧問已無可用關聯。",
    advisor_contract_button_count: advContractCount,
    supervisor_binding_fields_count: supBindingFieldsCount,
  };
  await ctx.ensureVisibleInViewport(supSourceSection, "UC-09.return supervisor binding unavailable", "center");
  await ctx.after();
}

async function runUc09Recovered(ctx) {
  const priv = ctx.records.private;
  // Per member_portfolio/service.py, staff sees revoked status & cleared binding,
  // while authorization_history is visible only to the member (member-b).
  const { detail: supDetail, statusEl: supStatusEl, parsedStatus: supStatus } = await openMemberWorkspace(
    ctx, "member-portfolio-supervisor", priv.contract,
  );
  ctx.check("supervisor_sees_revoked_status",
    supStatus.statusLabel === "待會員確認資料用途",
    "待會員確認資料用途", supStatus.statusLabel);
  const sourceSection = ctx.page.locator("section.panel.member-workspace").filter({ hasText: "Agent 與資料來源" }).first();
  const sourceText = normalizeText(await sourceSection.innerText());
  ctx.check("supervisor_source_binding_unavailable",
    sourceText.includes("目前沒有可使用的來源與 Agent 關聯。"),
    "目前沒有可使用的來源與 Agent 關聯。", sourceText);
  await ctx.ensureVisibleInViewport(supStatusEl, "UC-09.recovered supervisor revoked view", "start");
  await ctx.before();

  const { detail: memDetail } = await openMemberWorkspace(ctx, "member-b", priv.contract);
  const historyDetails = ctx.page.locator("details").filter({ hasText: "授權履歷" }).first();
  await historyDetails.waitFor();
  if (!(await historyDetails.evaluate(el => el.open))) {
    await historyDetails.locator("summary").click();
    ctx.interact("click", "授權履歷");
  }
  const items = await historyDetails.locator("li").allInnerTexts();
  ctx.check("auth_history_has_grant_and_revocation",
    items.length >= 2 && items[0].includes("撤回") && items.slice(1).some(line => line.includes("分析")),
    ">= 2 entries with latest 撤回 and prior 分析", items);

  ctx.item.original_ids = {
    contract_id: priv.contract,
    supervisor_workspace_version: supDetail.version,
    member_workspace_version: memDetail.version,
    authorization_history_count: items.length,
    latest_history_entry: normalizeText(items[0]),
  };
  await ctx.ensureVisibleInViewport(historyDetails, "UC-09.recovered authorization history", "center");
  await ctx.after();
}

// =====================================================================
// UC-10 (F04, F11, F12): Dedicated Decision, Exclusive Delivery & Adoption
// (Runs BEFORE UC-09.return!)
// =====================================================================

async function runUc10Entry(ctx) {
  const priv = ctx.records.private;
  await ctx.visit("analyst", "/research/candidates/decision-inbox");
  await ctx.page.locator("#decision-events-heading").waitFor();
  await ctx.before();
  const { detailRes, detail } = await openDecisionInboxCase(ctx, priv.event, priv.decision);
  ctx.check("private_decision_200", detailRes.status() === 200, 200, detailRes.status());
  const detailText = normalizeText(await ctx.page.locator(".decision-detail").innerText());
  ctx.check("event_and_portfolio_in_dom",
    detailText.includes(priv.event) && detailText.includes(priv.portfolio),
    `${priv.event} / ${priv.portfolio}`, detailText.slice(0, 260));
  ctx.item.original_ids = {
    decision_case_id: priv.decision,
    decision_version: detail.version ?? null,
    event_id: priv.event,
    member_portfolio_ref: priv.portfolio,
  };
  await ctx.ensureVisibleInViewport(ctx.page.locator(".decision-detail"), "UC-10.entry private decision detail", "start");
  await ctx.after();
}

async function runUc10Normal(ctx) {
  const { private: priv, standard } = ctx.records;
  const [delRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/deliveries", "GET")),
    ctx.visit("delivery-operator", `/deliveries?publication=${encodeURIComponent(priv.publication)}`),
  ]);
  ctx.check("private_pub_deliveries_200", delRes.status() === 200, 200, delRes.status());
  const body = await delRes.json();
  const privItem = (body.items || []).find(item => item.id === priv.delivery);
  const summaryPanel = ctx.page.locator("section.panel").filter({ hasText: `發布 ${priv.publication}` }).first();
  await summaryPanel.waitFor();
  const summaryText = normalizeText(await summaryPanel.innerText());
  ctx.check("single_exclusive_recipient_count", summaryText.includes("共 1 筆"), "共 1 筆", summaryText);
  const rows = ctx.page.locator(".m09-table-scroll tbody tr");
  await rows.first().waitFor();
  const rowCount = await rows.count();
  ctx.check("single_row_in_table", rowCount === 1, 1, rowCount);
  const rowText = normalizeText(await rows.first().innerText());
  ctx.check("member_b_present_and_member_a_excluded",
    rowText.includes(priv.customer.slice(0, 8)) && !rowText.includes(standard.customer_id.slice(0, 8)),
    `${priv.customer.slice(0, 8)} (no ${standard.customer_id.slice(0, 8)})`, rowText);
  await ctx.ensureVisibleInViewport(rows.first(), "UC-10.normal sole recipient row", "center");
  await ctx.before();

  await rows.first().getByRole("button", { name: "查看原始回執與對帳", exact: true }).click();
  ctx.interact("click", "查看原始回執與對帳", priv.delivery);
  const header = ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "重驅與收件對帳" }).first();
  await header.waitFor();
  const parsed = parseDeliveryDetailHeader(await header.innerText());
  ctx.check("exclusive_recipient_is_member_b", parsed.customerId === priv.customer, priv.customer, parsed.customerId);
  ctx.check("exclusive_delivery_matches", parsed.deliveryId === priv.delivery, priv.delivery, parsed.deliveryId);
  ctx.item.original_ids = {
    publication_id: priv.publication,
    delivery_id: priv.delivery,
    delivery_version: privItem?.version ?? null,
    sole_customer_id: priv.customer,
    excluded_customer_id: standard.customer_id,
    entitlement_version: parsed.entitlementVersion,
  };
  await ctx.ensureVisibleInViewport(header, "UC-10.normal exclusive recipient header", "center");
  await ctx.after();
}

async function runUc10Exception(ctx) {
  const priv = ctx.records.private;
  const [listRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(WORKSPACE_BASE, "GET")),
    ctx.visit("member-a", "/entitlements"),
  ]);
  ctx.check("member_a_workspaces_200", listRes.status() === 200, 200, listRes.status());
  const root = ctx.page.locator("#ux4-12");
  await root.waitFor();
  await root.getByText("目前沒有可檢視的親帶契約。", { exact: true }).waitFor();
  await ctx.before();
  const privContractCount = await ctx.page.locator(`button[data-contract="${priv.contract}"]`).count();
  ctx.check("member_a_cannot_see_private_contract", privContractCount === 0, 0, privContractCount);
  const reportBtnCount = await ctx.page.getByRole("button", { name: "送出本人回報", exact: true }).count();
  ctx.check("member_a_cannot_report_adoption", reportBtnCount === 0, 0, reportBtnCount);
  const skipLink = ctx.page.getByRole("link", { name: "跳到主要內容", exact: true });
  await skipLink.focus();
  await ctx.page.keyboard.press("Enter");
  ctx.interact("keyboard", "跳到主要內容", "Enter");

  const [upRole, upPath] = ctx.handoff("upgrade");
  const [upRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/subscriptions/applications/${ctx.records.upgrade.application_id}`, "GET")),
    ctx.visit(upRole, upPath),
  ]);
  const upBody = await upRes.json();
  ctx.item.original_ids = {
    blocked_contract_id: priv.contract,
    blocked_decision_id: priv.adoption_decision,
    member_a_application_version: upBody.application_version ?? null,
  };
  await ctx.ensureVisibleInViewport(ctx.page.locator('section[aria-labelledby="subscription-progress"]'), "UC-10.exception member-a isolated", "start");
  await ctx.after();
}

async function runUc10Return(ctx) {
  const priv = ctx.records.private;
  const { detail } = await openMemberWorkspace(ctx, "member-portfolio-supervisor", priv.contract);
  const srcSection = ctx.page.locator("section.panel.member-workspace").filter({ hasText: "Agent 與資料來源" }).first();
  const bindForm = srcSection.locator("form.lookup");
  await bindForm.waitFor();
  await ctx.ensureVisibleInViewport(bindForm, "UC-10.return bind source form", "center");
  await ctx.before();

  const missingSource = "00000000-0000-0000-0000-000000000099";
  await bindForm.getByLabel("已驗證來源快照 ID").fill(missingSource);
  ctx.interact("fill", "已驗證來源快照 ID", missingSource);
  if (detail.portfolio?.advisor_id) {
    await bindForm.getByLabel("指派顧問 ID").fill(detail.portfolio.advisor_id);
    ctx.interact("fill", "指派顧問 ID", detail.portfolio.advisor_id);
  }
  ctx.expectHttpStatus("POST", `${WORKSPACE_BASE}/${priv.contract}/portfolio`, 404);
  const [bindRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`${WORKSPACE_BASE}/${priv.contract}/portfolio`, "POST")),
    bindForm.getByRole("button", { name: "儲存來源與 Agent 關聯", exact: true }).click(),
  ]);
  ctx.interact("click", "儲存來源與 Agent 關聯");
  ctx.check("missing_source_rejected_404", bindRes.status() === 404, 404, bindRes.status());
  const alertEl = ctx.page.locator('.member-workspace p[role="alert"]').first();
  await alertEl.waitFor();
  const alertText = normalizeText(await alertEl.innerText());
  ctx.check("missing_source_error_visible", alertText.includes("找不到屬於本會員的已驗證資料來源"), "找不到屬於本會員的已驗證資料來源", alertText);
  const srcDl = await ctx.readDefinitionList(srcSection.locator("dl.member-fields"));
  ctx.check("existing_portfolio_binding_unchanged", srcDl["Member Portfolio reference"] === priv.portfolio, priv.portfolio, srcDl["Member Portfolio reference"]);

  ctx.item.original_ids = {
    contract_id: priv.contract,
    workspace_version: detail.version,
    rejected_source_snapshot_id: missingSource,
    retained_portfolio_ref: srcDl["Member Portfolio reference"],
    http_status: bindRes.status(),
  };
  await ctx.ensureVisibleInViewport(alertEl, "UC-10.return error alert", "start");
  await ctx.after();
}

async function runUc10Recovered(ctx) {
  const priv = ctx.records.private;
  const { detail } = await openMemberWorkspace(ctx, "member-b", priv.contract);
  const decisionCard = ctx.page.locator("article.member-decision").filter({ hasText: priv.adoption_decision }).first();
  await decisionCard.waitFor();
  const cardText = normalizeText(await decisionCard.innerText());
  ctx.check("adoption_decision_not_adopted_no_exec",
    cardText.includes("未採納") && cardText.includes("執行狀態未知"),
    "未採納 / 執行狀態未知", cardText);
  const positiveReportBtnCount = await decisionCard.getByRole("button", { name: "送出本人回報", exact: true }).count();
  ctx.check("positive_control_member_b_sees_report_button", positiveReportBtnCount >= 1, ">= 1", positiveReportBtnCount);
  await ctx.ensureVisibleInViewport(decisionCard, "UC-10.recovered existing adoption decision", "center");
  await ctx.before();

  const histDetails = ctx.page.locator("details").filter({ hasText: "回報歷史" }).first();
  await histDetails.waitFor();
  if (!(await histDetails.evaluate(el => el.open))) {
    await histDetails.locator("summary").click();
    ctx.interact("click", "回報歷史");
  }
  const histText = normalizeText(await histDetails.innerText());
  ctx.check("adoption_history_no_execution_evidence",
    histText.includes(priv.adoption_decision) && histText.includes("未採納") && histText.includes("執行狀態未知"),
    "未採納 / 執行狀態未知", histText);
  await ctx.ensureVisibleInViewport(histDetails, "UC-10.recovered adoption history", "center");
  await ctx.after();

  const hasPrivateDecision = (detail.decisions || []).some(d => d.decision_id === priv.decision);
  ctx.item.original_ids = {
    contract_id: priv.contract,
    workspace_version: detail.version,
    adoption_decision_id: priv.adoption_decision,
    private_decision_id: priv.decision,
    private_decision_in_f12: hasPrivateDecision,
  };
  if (!hasPrivateDecision) {
    ctx.setNotRun(
      `已於畫面核對既有合成決策 ${priv.adoption_decision} 顯示「未採納・執行狀態未知」，且展開「回報歷史」確認無成交證據。但補研決策 private.decision (${priv.decision}) 未出現在 F12 工作區 decisions 清單（manual_matrix.json 註記：乙的既有回報為另筆合成決策，不得當成 private.decision 的回報），故維持 not_run。`,
      [
        `將補研決策 ${priv.decision} 關聯至 F12 工作區 decisions 清單，以驗證同筆補研決策的本人回報與無成交證據`,
      ],
    );
    return;
  }
  const privCard = ctx.page.locator("article.member-decision").filter({ hasText: priv.decision }).first();
  await privCard.locator("select").selectOption("not_adopted");
  ctx.interact("select", "採納結果", "not_adopted");
  const [repRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`${WORKSPACE_BASE}/${priv.contract}/decisions/${priv.decision}/adoption-reports`, "POST")),
    privCard.getByRole("button", { name: "送出本人回報", exact: true }).click(),
  ]);
  ctx.interact("click", "送出本人回報", priv.decision);
  ctx.check("private_decision_report_200", repRes.status() === 200 || repRes.status() === 201, "200/201", repRes.status());
  await privCard.filter({ hasText: "未採納" }).waitFor();
  await ctx.ensureVisibleInViewport(privCard, "UC-10.recovered private decision reported", "center");
  await ctx.after();
}

// =====================================================================
// UC-11 (F06): CRM Sources, Fair Assignment & Suppression
// =====================================================================

let salesAssignedOppId = null;

async function runUc11Entry(ctx) {
  const firstRes = await openCrmSource(ctx, "sales-supervisor", "/crm/worklists", "S01");
  ctx.check("s01_get_200", firstRes.status() === 200, 200, firstRes.status());
  const firstBody = await firstRes.json();
  await ctx.page.locator("section.m10-panel").filter({ hasText: "來源規則與版本" }).waitFor();
  await ctx.before();

  const seenRules = {};
  for (const src of SOURCES) {
    if (src !== "S01") {
      const res = await selectSourceTab(ctx, src);
      ctx.check(`${src}_get_200`, res.status() === 200, 200, res.status());
      const body = await res.json();
      seenRules[src] = { active_rule: body.active_rule, revision: body.rules?.[0]?.revision ?? null, condition: body.rules?.[0]?.condition ?? null };
    } else {
      seenRules[src] = { active_rule: firstBody.active_rule, revision: firstBody.rules?.[0]?.revision ?? null, condition: firstBody.rules?.[0]?.condition ?? null };
      const genBtnCount = await ctx.page.getByRole("button", { name: "產生名單並公平分派", exact: true }).count();
      ctx.check("positive_control_supervisor_sees_generate_button", genBtnCount === 1, 1, genBtnCount);
    }
    await ctx.page.locator(`button[aria-pressed="true"]`).filter({ hasText: new RegExp(`^${src}\\b`) }).first().waitFor();
    const tableText = normalizeText(await ctx.page.locator("section.m10-panel").filter({ hasText: "來源規則與版本" }).innerText());
    ctx.check(`${src}_rule_active_in_dom`, tableText.includes("v1") && tableText.includes("生效中"), "v1 / 生效中", tableText.slice(0, 180));
    if (src === "S04") {
      await ctx.ensureVisibleInViewport(ctx.page.locator("section.m10-panel").filter({ hasText: "來源規則與版本" }), "UC-11.entry S04", "start");
      await ctx.extra("s04");
    }
  }
  const distinctConditions = new Set(Object.values(seenRules).map(r => r.condition).filter(Boolean));
  ctx.check("seven_sources_distinct_rules", distinctConditions.size === 7, 7, distinctConditions.size);
  ctx.item.original_ids = {
    sources_checked: SOURCES.length,
    distinct_conditions: distinctConditions.size,
    s01_rule_version: seenRules.S01.active_rule,
    s01_rule_revision: seenRules.S01.revision,
    rules: seenRules,
  };
  await ctx.ensureVisibleInViewport(ctx.page.locator("section.m10-panel").filter({ hasText: "來源規則與版本" }), "UC-11.entry S07", "start");
  await ctx.after();
}

async function runUc11Normal(ctx) {
  const res = await openCrmSource(ctx, "sales", "/crm/worklists", "S01");
  ctx.check("sales_s01_get_200", res.status() === 200, 200, res.status());
  const body = await res.json();
  await ctx.page.getByRole("heading", { name: "指派給我的商機", exact: true }).waitFor();
  ctx.check("sales_cannot_generate",
    (await ctx.page.getByRole("button", { name: "產生名單並公平分派", exact: true }).count()) === 0,
    0, await ctx.page.getByRole("button", { name: "產生名單並公平分派", exact: true }).count());
  const ownIds = (body.decisions || []).map(d => d.opportunity_id).filter(Boolean);
  ctx.check("sales_has_own_opportunities", ownIds.length >= 1, ">= 1", ownIds.length);
  ctx.check("sales_sees_subset_not_all", ownIds.length < ctx.records.sales.S01.length, `< ${ctx.records.sales.S01.length}`, ownIds.length);
  await ctx.before();

  salesAssignedOppId = ownIds[0];
  const oppLink = ctx.page.locator(`a[href="#/crm/opportunities/${salesAssignedOppId}"]`).first();
  await oppLink.waitFor();
  const [oppRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/crm/opportunities/${salesAssignedOppId}/source-case`, "GET")),
    oppLink.click(),
  ]);
  ctx.interact("click", `開啟指派商機 ${salesAssignedOppId}`);
  ctx.check("opp_case_get_200", oppRes.status() === 200, 200, oppRes.status());
  const oppBody = await oppRes.json();
  const casePanel = ctx.page.locator('section[aria-label="來源商機與方案推薦"]');
  await casePanel.waitFor();
  const dl = await ctx.readDefinitionList(casePanel.locator("dl.m10-source-facts"));
  ctx.check("opp_owner_present_in_dom", Boolean(dl["機會承辦"]) && dl["機會承辦"] !== "未分派", "assigned owner", dl["機會承辦"]);
  ctx.check("opp_consent_and_condition_in_dom", Boolean(dl["入選條件"]) && Boolean(dl["聯絡同意"]), "non-empty", { cond: dl["入選條件"], consent: dl["聯絡同意"] });

  ctx.item.original_ids = {
    source: "S01",
    opportunity_id: salesAssignedOppId,
    opportunity_version: oppBody.opportunity?.version ?? null,
    rule_number: oppBody.rule_number,
    sales_visible_count: ownIds.length,
    total_s01_assigned: ctx.records.sales.S01.length,
  };
  await ctx.ensureVisibleInViewport(casePanel, "UC-11.normal assigned opportunity", "start");
  await ctx.after();
}

async function runUc11Exception(ctx) {
  const s02Res = await openCrmSource(ctx, "sales-supervisor", "/crm/worklists", "S02");
  ctx.check("s02_loaded_200", s02Res.status() === 200, 200, s02Res.status());
  const s02Body = await s02Res.json();
  const section = ctx.page.locator("section.m10-panel").filter({ hasText: "已處理候選與商機" }).first();
  await section.waitFor();
  await ctx.ensureVisibleInViewport(section, "UC-11.exception S02 decisions", "start");
  await ctx.before();

  const dupRow = section.locator("tbody tr").filter({ hasText: "已有未結商機，抑制重複" }).first();
  await dupRow.waitFor();
  const dupText = normalizeText(await dupRow.innerText());
  const dupLinksCount = await dupRow.locator("a").count();
  ctx.check("duplicate_suppressed_no_link",
    dupText.includes("已有未結商機，抑制重複") && dupLinksCount === 0,
    "suppressed without opportunity link", { dupText, dupLinksCount });
  const assignedOppLinksCount = await section.locator('tbody tr a[href^="#/crm/opportunities/"]').count();
  ctx.check("positive_control_assigned_rows_have_links", assignedOppLinksCount >= 1, ">= 1", assignedOppLinksCount);
  const dupCandidate = (s02Body.decisions || []).find(d => d.reason === "duplicate_open_opportunity");
  ctx.item.original_ids = {
    source: "S02",
    rule_number: dupCandidate?.rule_number ?? s02Body.active_rule,
    rule_version: dupCandidate?.rule_number ?? s02Body.active_rule,
    rule_revision: s02Body.rules?.[0]?.revision ?? null,
    suppressed_signal_id: dupCandidate?.signal_id ?? null,
    suppressed_reason: dupCandidate?.reason ?? null,
  };
  await ctx.ensureVisibleInViewport(dupRow, "UC-11.exception duplicate suppressed row", "center");
  await ctx.after();
}

async function runUc11Return(ctx) {
  const res = await openCrmSource(ctx, "sales", "/crm/worklists", "S01");
  ctx.check("sales_s01_200", res.status() === 200, 200, res.status());
  const body = await res.json();
  await ctx.page.locator("section.m10-panel").filter({ hasText: "指派給我的商機" }).waitFor();
  await ctx.before();

  const revokedRow = (body.decisions || []).find(d => d.reason === "contact_consent_revoked");
  if (!revokedRow) {
    await ctx.after();
    ctx.item.original_ids = {
      source: "S01",
      rule_number: body.active_rule,
      rule_version: body.active_rule,
      revoked_candidates_found: 0,
    };
    ctx.setNotRun(
      "已檢視 F06 /crm/worklists（S01）：合成環境未預置「聯絡同意已撤回」（contact_consent_revoked）之候選，且 F06 畫面無撤回聯絡同意操作入口（manual_matrix.json 註記：撤銷與跨案件負例另跑 crm），故維持 not_run。",
      [
        "已撤回聯絡同意（contact_consent_revoked / outreach_suppressed）之合成客戶或於 F06 提供撤回同意操作入口",
      ],
    );
    return;
  }
  const row = ctx.page.locator("tbody tr").filter({ hasText: "聯絡同意已撤回" }).first();
  await row.waitFor();
  await ctx.ensureVisibleInViewport(row, "UC-11.return revoked consent row", "center");
  await ctx.after();
}

async function runUc11Recovered(ctx) {
  const oppId = salesAssignedOppId || ctx.records.sales.S01[0];
  const [beforeRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/crm/opportunities/${oppId}/source-case`, "GET")),
    ctx.visit("sales", `/crm/opportunities/${oppId}`),
  ]);
  ctx.check("opp_before_get_200", beforeRes.status() === 200, 200, beforeRes.status());
  const beforeBody = await beforeRes.json();
  const casePanel = ctx.page.locator('section[aria-label="來源商機與方案推薦"]');
  await casePanel.waitFor();
  await ctx.ensureVisibleInViewport(casePanel, "UC-11.recovered before outcome", "start");
  await ctx.before();

  const outcomeForm = casePanel.locator("form.m10-source-form").filter({ has: ctx.page.getByLabel("聯絡結果") }).first();
  await outcomeForm.waitFor();
  await outcomeForm.getByLabel("聯絡結果").selectOption("contacted");
  ctx.interact("select", "聯絡結果", "contacted");
  await outcomeForm.getByLabel("下一步").fill("uc11_follow_up");
  ctx.interact("fill", "下一步", "uc11_follow_up");
  const [saveRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/crm/opportunities/${oppId}/source-case`, "POST")),
    outcomeForm.getByRole("button", { name: "記錄結果", exact: true }).click(),
  ]);
  ctx.interact("click", "記錄結果", oppId);
  ctx.check("record_outcome_200", saveRes.status() === 200, 200, saveRes.status());
  const afterBody = await saveRes.json();

  // Verify as sales-supervisor on the exact same original opportunity ID.
  const [supRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/crm/opportunities/${oppId}/source-case`, "GET")),
    ctx.visit("sales-supervisor", `/crm/opportunities/${oppId}`),
  ]);
  ctx.check("sup_verify_opp_200", supRes.status() === 200, 200, supRes.status());
  const dl = await ctx.readDefinitionList(casePanel.locator("dl.m10-source-facts"));
  ctx.check("outcome_points_to_original_opp_in_dom",
    (dl["結果"] || "").includes("成功聯絡") && (dl["結果"] || "").includes("uc11_follow_up"),
    "成功聯絡 / uc11_follow_up", dl["結果"]);
  ctx.check("opp_version_incremented", (afterBody.opportunity?.version ?? 0) > (beforeBody.opportunity?.version ?? 0), `> ${beforeBody.opportunity?.version}`, afterBody.opportunity?.version);

  ctx.item.original_ids = {
    opportunity_id: oppId,
    opportunity_version: afterBody.opportunity?.version ?? null,
    opportunity_version_before: beforeBody.opportunity?.version ?? null,
    opportunity_version_after: afterBody.opportunity?.version ?? null,
    rule_number: afterBody.rule_number,
    outcome: afterBody.outcome,
  };
  await ctx.ensureVisibleInViewport(casePanel, "UC-11.recovered supervisor outcome check", "start");
  await ctx.after();
}

// =====================================================================
// UC-12 (F07 & F06): CRM Performance Cohorts & Rule Governance
// =====================================================================

async function readDomCohorts(page, perf, sourceCode) {
  const statusEl = perf.locator('p[role="status"]').filter({ hasText: new RegExp(`^${CRM_SOURCE_NAMES[sourceCode]}・`) }).first();
  await statusEl.waitFor();
  const cohortCards = perf.locator("section.m10-panel").filter({
    has: page.locator("h3", { hasText: /・v\d+・\d{4}-\d{2}/ }),
  });
  await cohortCards.first().waitFor();
  const statusText = normalizeText(await statusEl.innerText());
  const rawCards = await cohortCards.evaluateAll(nodes =>
    nodes.map(node => ({
      heading: node.querySelector("h3")?.textContent ?? "",
      meta: node.querySelector("p")?.textContent ?? "",
    })),
  );
  const cohorts = rawCards.map(card => parseCrmCohortCard(card.heading, card.meta));
  return { statusText, rawCards, cohorts, firstCard: cohortCards.first() };
}

async function runUc12Entry(ctx) {
  const res = await openCrmSource(ctx, "sales-supervisor", "/crm/funnel", "S01", true);
  ctx.check("s01_cohorts_200", res.status() === 200, 200, res.status());
  const body = await res.json();
  const perf = ctx.page.locator('section[aria-label="原型 07 業務績效與篩選品質"]');
  await perf.waitFor();

  const beforeSnap = await readDomCohorts(ctx.page, perf, "S01");
  ctx.check(
    "s01_active_status_before",
    isActiveCrmSourceStatus(beforeSnap.statusText, "S01"),
    `${CRM_SOURCE_NAMES.S01}・...`,
    beforeSnap.statusText,
  );
  ctx.check(
    "s01_cohort_cards_parsed_before",
    beforeSnap.cohorts.length >= 1 && beforeSnap.cohorts.every(Boolean),
    ">= 1 parseable cohort cards",
    beforeSnap.rawCards,
  );
  await ctx.ensureVisibleInViewport(beforeSnap.firstCard, "UC-12.entry S01 cohorts before", "start");
  await ctx.before();

  // Switch away to S02 and verify the active status banner changes to S02 (not S01).
  const s02Res = await selectSourceTab(ctx, "S02", "/api/v1/crm/sources/S02/cohorts");
  ctx.check("s02_cohorts_200", s02Res.status() === 200, 200, s02Res.status());
  const s02StatusEl = perf.locator('p[role="status"]').filter({ hasText: new RegExp(`^${CRM_SOURCE_NAMES.S02}・`) }).first();
  await s02StatusEl.waitFor();
  const s02StatusText = normalizeText(await s02StatusEl.innerText());
  ctx.check(
    "s02_active_status_switched",
    isActiveCrmSourceStatus(s02StatusText, "S02") && !isActiveCrmSourceStatus(s02StatusText, "S01"),
    `${CRM_SOURCE_NAMES.S02}・...`,
    s02StatusText,
  );

  // Switch back to the SAME source (S01) and verify offer, rule version, month,
  // segment, campaign, and maturity days match field-by-field in the DOM.
  const backRes = await selectSourceTab(ctx, "S01", "/api/v1/crm/sources/S01/cohorts");
  ctx.check("s01_return_cohorts_200", backRes.status() === 200, 200, backRes.status());
  const afterSnap = await readDomCohorts(ctx.page, perf, "S01");
  ctx.check(
    "s01_active_status_after",
    isActiveCrmSourceStatus(afterSnap.statusText, "S01"),
    `${CRM_SOURCE_NAMES.S01}・...`,
    afterSnap.statusText,
  );
  const cmp = compareCohortSnapshots(beforeSnap.cohorts, afterSnap.cohorts);
  ctx.check(
    "s01_cohort_conditions_unchanged_after_roundtrip",
    cmp.matched,
    beforeSnap.cohorts,
    { after: afterSnap.cohorts, diffs: cmp.diffs },
  );

  const first = afterSnap.cohorts[0];
  ctx.item.original_ids = {
    source: "S01",
    switched_via_source: "S02",
    rule_number: body.cohorts?.[0]?.rule_number ?? 1,
    rule_version: first?.ruleVersion ?? null,
    cohorts_compared: cmp.count,
    before_cohorts: beforeSnap.cohorts,
    after_cohorts: afterSnap.cohorts,
    s01_screening_count: body.screening?.length ?? 0,
  };
  await ctx.ensureVisibleInViewport(afterSnap.firstCard, "UC-12.entry S01 cohorts after roundtrip", "start");
  await ctx.after();
}

export function parseSampleDenominatorCell(text) {
  const normalized = normalizeText(text);
  const match = normalized.match(/^(\d+)\s*／\s*(\d+)(?:\s*・\s*樣本不足（至少\s*(\d+)）)?$/);
  if (!match) return null;
  const sample = Number(match[1]);
  const denominator = Number(match[2]);
  const minimumSample = match[3] ? Number(match[3]) : null;
  if (!Number.isInteger(sample) || sample < 0 || !Number.isInteger(denominator) || denominator < 0) {
    return null;
  }
  return {
    sample,
    denominator,
    insufficientSample: Boolean(match[3]),
    minimumSample,
  };
}

const COHORT_UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

function isUniqueUuidList(value, expectedLength = null) {
  if (!Array.isArray(value)) return false;
  if (expectedLength !== null && value.length !== expectedLength) return false;
  const set = new Set();
  for (const id of value) {
    if (typeof id !== "string" || !COHORT_UUID_RE.test(id) || set.has(id)) return false;
    set.add(id);
  }
  return true;
}

export function matchMatureCohortInDom(apiCohorts, domCards) {
  const list = Array.isArray(apiCohorts) ? apiCohorts : [];
  const matureApi = list.filter(c => c && Number.isInteger(c.denominator) && c.denominator > 0);
  if (matureApi.length === 0) {
    return {
      hasMature: false,
      matureCount: 0,
      apiCohort: null,
      domCard: null,
      denominatorMatched: false,
      ruleAndWindowMatched: false,
      reasons: ["no mature cohorts in post-roundtrip API response"],
    };
  }
  const apiCohort = matureApi[0];
  const reasons = [];
  if (!Number.isInteger(apiCohort.rule_number) || apiCohort.rule_number < 1) {
    reasons.push(`invalid api rule_number: ${String(apiCohort.rule_number)}`);
  }
  if (!Number.isInteger(apiCohort.maturity_days) || apiCohort.maturity_days < 1) {
    reasons.push(`invalid api maturity_days: ${String(apiCohort.maturity_days)}`);
  }
  if (apiCohort.sample !== apiCohort.denominator) {
    reasons.push(`api sample (${String(apiCohort.sample)}) must equal denominator (${String(apiCohort.denominator)})`);
  }
  const hasAssignedSplit = Number.isInteger(apiCohort.assigned) && apiCohort.assigned >= apiCohort.denominator
    && Number.isInteger(apiCohort.immature) && apiCohort.immature >= 0
    && apiCohort.assigned === apiCohort.sample + apiCohort.immature;
  if (!hasAssignedSplit) {
    reasons.push(`invalid api assigned/immature split: assigned=${String(apiCohort.assigned)} sample=${String(apiCohort.sample)} immature=${String(apiCohort.immature)}`);
  }
  const hasUniqueIds = hasAssignedSplit && isUniqueUuidList(apiCohort.opportunity_ids, apiCohort.assigned);
  if (!hasUniqueIds) {
    reasons.push(`invalid api opportunity_ids: expected ${String(apiCohort.assigned)} unique UUIDs`);
  }
  const expectedRuleVersion = Number.isInteger(apiCohort.rule_number) ? `v${apiCohort.rule_number}` : null;
  const cards = Array.isArray(domCards) ? domCards : [];
  const domCard = cards.find(card => {
    const p = card?.parsed;
    return Boolean(
      p &&
      p.offer === apiCohort.offer &&
      p.ruleVersion === expectedRuleVersion &&
      p.month === apiCohort.month &&
      p.segment === apiCohort.segment &&
      p.campaign === apiCohort.campaign,
    );
  }) ?? null;
  if (!domCard) {
    reasons.push("matching mature cohort card not found in post-roundtrip DOM");
  }
  const denominatorMatched = Boolean(
    hasAssignedSplit &&
    hasUniqueIds &&
    apiCohort.sample === apiCohort.denominator &&
    domCard &&
    domCard.overall &&
    domCard.overall.sample === apiCohort.sample &&
    domCard.overall.denominator === apiCohort.denominator &&
    domCard.overall.sample === domCard.overall.denominator &&
    domCard.overall.denominator > 0,
  );
  if (!denominatorMatched) {
    reasons.push(
      `DOM sample/denominator mismatch: expected ${apiCohort.sample}／${apiCohort.denominator}, got ${domCard?.overallCellText ?? "missing"}`,
    );
  }
  const ruleAndWindowMatched = Boolean(
    domCard &&
    domCard.parsed &&
    expectedRuleVersion !== null &&
    domCard.parsed.ruleVersion === expectedRuleVersion &&
    Number.isInteger(apiCohort.maturity_days) &&
    apiCohort.maturity_days > 0 &&
    domCard.parsed.maturityDays === apiCohort.maturity_days,
  );
  if (!ruleAndWindowMatched) {
    reasons.push(
      `DOM rule/window mismatch: expected ${expectedRuleVersion}/${apiCohort.maturity_days}d, got ${domCard?.parsed ? `${domCard.parsed.ruleVersion}/${domCard.parsed.maturityDays}d` : "missing"}`,
    );
  }
  return {
    hasMature: true,
    matureCount: matureApi.length,
    apiCohort,
    domCard,
    denominatorMatched,
    ruleAndWindowMatched,
    reasons,
  };
}

async function readDomCohortDetails(page, perf, sourceCode) {
  const statusEl = perf.locator('p[role="status"]').filter({ hasText: new RegExp(`^${CRM_SOURCE_NAMES[sourceCode]}・`) }).first();
  await statusEl.waitFor();
  const cohortCards = perf.locator("section.m10-panel").filter({
    has: page.locator("h3", { hasText: /・v\d+・\d{4}-\d{2}/ }),
  });
  await cohortCards.first().waitFor();
  const statusText = normalizeText(await statusEl.innerText());
  const rawCards = await cohortCards.evaluateAll(nodes =>
    nodes.map(node => {
      const heading = node.querySelector("h3")?.textContent ?? "";
      const meta = node.querySelector("p")?.textContent ?? "";
      const rows = [...node.querySelectorAll("tbody tr")];
      const overallRow = rows.find(tr => tr.querySelector("th")?.textContent?.trim() === "來源整體") ?? null;
      const cells = overallRow ? [...overallRow.querySelectorAll("td")] : [];
      const overallCellText = cells[1]?.textContent ?? "";
      return { heading, meta, overallCellText };
    }),
  );
  const cards = rawCards.map(raw => ({
    heading: normalizeText(raw.heading),
    meta: normalizeText(raw.meta),
    overallCellText: normalizeText(raw.overallCellText),
    parsed: parseCrmCohortCard(raw.heading, raw.meta),
    overall: parseSampleDenominatorCell(raw.overallCellText),
  }));
  return { statusText, cards, firstCard: cohortCards.first() };
}

async function runUc12Normal(ctx) {
  const initRes = await openCrmSource(ctx, "sales-supervisor", "/crm/funnel", "S01", true);
  ctx.check("s01_cohorts_200", initRes.status() === 200, 200, initRes.status());
  const initBody = await initRes.json();
  const perf = ctx.page.locator('section[aria-label="原型 07 業務績效與篩選品質"]');
  await perf.waitFor();
  await ctx.ensureVisibleInViewport(perf, "UC-12.normal cohort maturity", "start");
  const beforeSnap = await readDomCohortDetails(ctx.page, perf, "S01");
  const beforeMatch = matchMatureCohortInDom(initBody.cohorts, beforeSnap.cards);
  if (beforeMatch.hasMature) {
    // Kept on its own: the values read after the round trip cannot stand in for these.
    const card = beforeMatch.domCard;
    ctx.check(
      "s01_mature_cohort_visible_before_roundtrip",
      beforeMatch.denominatorMatched && beforeMatch.ruleAndWindowMatched,
      { sample: beforeMatch.apiCohort.sample, denominator: beforeMatch.apiCohort.denominator },
      card && { heading: card.heading, meta: card.meta, cell: card.overallCellText },
    );
  }
  await ctx.before();

  // Switch away to S02 and verify banner changes before returning to S01.
  const s02Res = await selectSourceTab(ctx, "S02", "/api/v1/crm/sources/S02/cohorts");
  ctx.check("s02_cohorts_200", s02Res.status() === 200, 200, s02Res.status());
  await perf.locator('p[role="status"]').filter({ hasText: /^活動後同意聯絡・/ }).waitFor();

  // Switch back to S01 and use ONLY this post-roundtrip response and current DOM.
  const backRes = await selectSourceTab(ctx, "S01", "/api/v1/crm/sources/S01/cohorts");
  ctx.check("s01_return_cohorts_200", backRes.status() === 200, 200, backRes.status());
  const backBody = await backRes.json();
  const afterSnap = await readDomCohortDetails(ctx.page, perf, "S01");
  const match = matchMatureCohortInDom(backBody.cohorts, afterSnap.cards);

  if (!match.hasMature) {
    const firstCohort = Array.isArray(backBody.cohorts) ? backBody.cohorts[0] : null;
    ctx.item.original_ids = {
      source: "S01",
      rule_number: firstCohort?.rule_number ?? null,
      rule_version: firstCohort?.rule_number != null ? `v${firstCohort.rule_number}` : null,
      cohorts_count: backBody.cohorts?.length ?? 0,
      mature_cohorts_count: 0,
      mature_denominator: null,
      observation_window_days: firstCohort?.maturity_days ?? null,
      comparisons_count: backBody.comparisons?.length ?? 0,
    };
    await ctx.ensureVisibleInViewport(perf, "UC-12.normal comparisons panel", "end");
    await ctx.after();
    ctx.setNotRun(
      "切回 S01 後已核對實際回應與當前 DOM，群組仍為未成熟（denominator=0）。因尚未滿觀察期且不得補值或沿用切換前回應，故維持 not_run。",
      [
        "已滿觀察期之成熟分群樣本（denominator > 0），以驗證切回 S01 後之成熟分母、規則與觀察窗 DOM",
      ],
    );
    return;
  }

  const apiC = match.apiCohort;
  const beforeC = beforeMatch.apiCohort;
  const sortedIds = arr => Array.isArray(arr) ? [...arr].sort() : [];
  assert.ok(
    beforeMatch.hasMature && beforeC &&
    beforeC.offer === apiC.offer &&
    beforeC.month === apiC.month &&
    beforeC.rule_number === apiC.rule_number &&
    beforeC.maturity_days === apiC.maturity_days &&
    beforeC.sample === apiC.sample &&
    beforeC.denominator === apiC.denominator &&
    beforeC.assigned === apiC.assigned &&
    beforeC.immature === apiC.immature &&
    JSON.stringify(sortedIds(beforeC.opportunity_ids)) === JSON.stringify(sortedIds(apiC.opportunity_ids)),
    "UC-12.normal mature cohort changed across S01 -> S02 -> S01 roundtrip",
  );
  const expectedRuleVersion = Number.isInteger(apiC.rule_number) ? `v${apiC.rule_number}` : null;
  ctx.check(
    "s01_mature_denominator_visible_after_roundtrip",
    match.denominatorMatched,
    { sample: apiC.sample, denominator: apiC.denominator },
    match.domCard ? {
      sample: match.domCard.overall?.sample ?? null,
      denominator: match.domCard.overall?.denominator ?? null,
      cell: match.domCard.overallCellText,
    } : null,
  );
  ctx.check(
    "s01_rule_and_window_visible_after_roundtrip",
    match.ruleAndWindowMatched,
    { rule_version: expectedRuleVersion, observation_window_days: apiC.maturity_days },
    match.domCard?.parsed ? {
      rule_version: match.domCard.parsed.ruleVersion,
      observation_window_days: match.domCard.parsed.maturityDays,
      heading: match.domCard.heading,
      meta: match.domCard.meta,
    } : null,
  );

  ctx.item.original_ids = {
    source: "S01",
    rule_number: apiC.rule_number ?? null,
    rule_version: expectedRuleVersion,
    cohorts_count: backBody.cohorts.length,
    mature_cohorts_count: match.matureCount,
    mature_sample: apiC.sample ?? null,
    mature_denominator: apiC.denominator ?? null,
    mature_assigned: apiC.assigned ?? null,
    mature_immature: apiC.immature ?? null,
    minimum_sample: apiC.minimum_sample ?? null,
    mature_opportunity_ids: Array.isArray(apiC.opportunity_ids) ? [...apiC.opportunity_ids] : [],
    observation_window_days: apiC.maturity_days ?? null,
    comparisons_count: backBody.comparisons?.length ?? 0,
    mature_cohort: {
      offer: apiC.offer ?? null,
      month: apiC.month ?? null,
      segment: apiC.segment ?? null,
      campaign: apiC.campaign ?? null,
    },
  };
  await ctx.ensureVisibleInViewport(afterSnap.firstCard, "UC-12.normal mature cohort after roundtrip", "start");
  await ctx.after();
  if (!match.denominatorMatched || !match.ruleAndWindowMatched) {
    throw new Error(`UC-12.normal post-roundtrip DOM verification failed: ${match.reasons.join("; ")}`);
  }
}

async function runUc12Exception(ctx) {
  const res = await openCrmSource(ctx, "sales-supervisor", "/crm/funnel", "S01", true);
  ctx.check("s01_cohorts_200", res.status() === 200, 200, res.status());
  const body = await res.json();
  const perf = ctx.page.locator('section[aria-label="原型 07 業務績效與篩選品質"]');
  await perf.waitFor();
  await ctx.before();

  await selectSourceTab(ctx, "S02", "/api/v1/crm/sources/S02/cohorts");
  await perf.locator('p[role="status"]').filter({ hasText: /^活動後同意聯絡・/ }).waitFor();
  await selectSourceTab(ctx, "S01", "/api/v1/crm/sources/S01/cohorts");
  await perf.locator('p[role="status"]').filter({ hasText: /^新客留資・/ }).waitFor();
  const overallRow = perf.locator("tbody tr").filter({ hasText: "來源整體" }).first();
  await overallRow.waitFor();
  const rowText = normalizeText(await overallRow.innerText());
  ctx.check("insufficient_sample_not_zero_percent",
    rowText.includes("樣本不足") && rowText.includes("不可計算") && !rowText.includes("0%"),
    "樣本不足 / 不可計算 (not 0%)", rowText);
  await ctx.ensureVisibleInViewport(overallRow, "UC-12.exception insufficient sample row", "center");

  ctx.item.original_ids = {
    source: "S01",
    rule_number: body.cohorts?.[0]?.rule_number ?? 1,
    rule_version: body.cohorts?.[0]?.rule_number ?? 1,
    sample: body.cohorts?.[0]?.sample ?? null,
    denominator: body.cohorts?.[0]?.denominator ?? null,
    success_rate: body.cohorts?.[0]?.success_rate ?? null,
  };
  await ctx.after();
}

async function runUc12Return(ctx) {
  const { ruleRow: v2Row, simBody } = await createAndSimulateCrmRule(ctx, "S01", "2027-02-01T09:00", 2);
  await ctx.ensureVisibleInViewport(v2Row, "UC-12.return simulated v2 before return", "center");
  await ctx.before();

  const sup2Res = await openCrmSource(ctx, "sales-supervisor-2", "/crm/worklists", "S01");
  ctx.check("sup2_s01_200", sup2Res.status() === 200, 200, sup2Res.status());
  const sup2V2Row = ctx.page.locator(".m10-table-scroll tbody tr").filter({ has: ctx.page.locator("td", { hasText: /^v2$/ }) }).first();
  await sup2V2Row.waitFor();
  const [retRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/crm/sources/S01/rules", "POST")),
    sup2V2Row.getByRole("button", { name: "退回", exact: true }).click(),
  ]);
  ctx.interact("click", "退回 v2");
  ctx.check("return_v2_200", retRes.status() === 200, 200, retRes.status());
  const retBody = await retRes.json();

  await sup2V2Row.filter({ hasText: "已退回" }).waitFor();
  const v1Row = ctx.page.locator(".m10-table-scroll tbody tr").filter({ has: ctx.page.locator("td", { hasText: /^v1$/ }) }).first();
  const v1Text = normalizeText(await v1Row.innerText());
  ctx.check("v1_remains_active_in_dom", v1Text.includes("生效中"), "生效中", v1Text);

  ctx.item.original_ids = {
    source: "S01",
    rule_version: retBody.number,
    returned_rule_number: retBody.number,
    returned_rule_revision: retBody.revision,
    returned_rule_status: retBody.status,
    simulated_sample: simBody.simulation?.sample ?? null,
    active_rule_preserved: 1,
  };
  await ctx.ensureVisibleInViewport(sup2V2Row, "UC-12.return v2 returned while v1 active", "center");
  await ctx.after();
}

async function runUc12Recovered(ctx) {
  const { ruleRow: v3Row } = await createAndSimulateCrmRule(ctx, "S01", "2027-03-01T09:00", 3);
  await ctx.ensureVisibleInViewport(v3Row, "UC-12.recovered simulated v3 before approve", "center");
  await ctx.before();

  const sup2Res = await openCrmSource(ctx, "sales-supervisor-2", "/crm/worklists", "S01");
  ctx.check("sup2_s01_200", sup2Res.status() === 200, 200, sup2Res.status());
  const sup2V3Row = ctx.page.locator(".m10-table-scroll tbody tr").filter({ has: ctx.page.locator("td", { hasText: /^v3$/ }) }).first();
  await sup2V3Row.waitFor();
  const [appRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/crm/sources/S01/rules", "POST")),
    sup2V3Row.getByRole("button", { name: "核准生效排程", exact: true }).click(),
  ]);
  ctx.interact("click", "核准生效排程 v3");
  ctx.check("approve_v3_200", appRes.status() === 200, 200, appRes.status());
  const appBody = await appRes.json();

  await sup2V3Row.filter({ hasText: "已核准" }).waitFor();
  await ctx.ensureVisibleInViewport(sup2V3Row, "UC-12.recovered v3 approved", "center");
  await ctx.extra("worklist-after");

  // Confirm historical cohorts in /crm/funnel still retain v1.
  const funnelRes = await openCrmSource(ctx, "sales-supervisor-2", "/crm/funnel", "S01", true);
  ctx.check("funnel_get_200", funnelRes.status() === 200, 200, funnelRes.status());
  const funnelBody = await funnelRes.json();
  const perf = ctx.page.locator('section[aria-label="原型 07 業務績效與篩選品質"]');
  await perf.waitFor();
  const afterSnap = await readDomCohorts(ctx.page, perf, "S01");
  ctx.check(
    "history_retains_v1_in_dom",
    afterSnap.cohorts.length >= 1 && afterSnap.cohorts.every(c => c && c.ruleVersion === "v1"),
    "all historical cohort cards remain v1",
    afterSnap.cohorts,
  );

  ctx.item.original_ids = {
    source: "S01",
    rule_version: appBody.number,
    historical_rule_version: funnelBody.cohorts?.[0]?.rule_number ?? 1,
    approved_rule_number: appBody.number,
    approved_rule_revision: appBody.revision,
    approved_rule_status: appBody.status,
    historical_cohort_rule_number: funnelBody.cohorts?.[0]?.rule_number ?? null,
    historical_cohort_cards: afterSnap.cohorts,
  };
  await ctx.ensureVisibleInViewport(afterSnap.firstCard, "UC-12.recovered historical cohort retains v1", "start");
  await ctx.after();
}

// =====================================================================
// UC-13 (F09 & F10): Fixed Subscription Plans & Rejected Upgrade Safety
// =====================================================================

async function runUc13Entry(ctx) {
  // Expected RBAC: sales sees fixed catalog (/subscriptions/plans 200) while back-office queue (/applications) returns 403.
  ctx.expectHttpStatus("GET", "/api/v1/applications", 403);
  const [plansRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/subscriptions/plans", "GET")),
    ctx.visit("sales", "/applications"),
  ]);
  ctx.check("plans_get_200", plansRes.status() === 200, 200, plansRes.status());
  const plansBody = await plansRes.json();
  const catalog = ctx.page.locator('section[aria-labelledby="subscription-catalog"]');
  await catalog.waitFor();
  await catalog.locator(".data-grid section.panel").first().waitFor();
  await ctx.ensureVisibleInViewport(catalog, "UC-13.entry fixed plans catalog", "start");
  await ctx.before();

  const catText = normalizeText(await catalog.innerText());
  ctx.check("fixed_prices_and_capacity_visible",
    catText.includes("TWD / 月") || catText.includes("TWD／月"),
    "TWD / 月", catText);
  ctx.check("capacity_visible", catText.includes("容量"), "容量", catText);
  const memberSelectBtns = await catalog.getByRole("button", { name: /^選擇/ }).count();
  ctx.check("sales_has_no_checkout_buttons", memberSelectBtns === 0, 0, memberSelectBtns);
  const skipLink = ctx.page.getByRole("link", { name: "跳到主要內容", exact: true });
  await skipLink.focus();
  await ctx.page.keyboard.press("Enter");
  ctx.interact("keyboard", "跳到主要內容", "Enter");

  const [conRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/contracts/${ctx.records.upgrade.contract_id}`, "GET")),
    ctx.visit("contract-operator", `/contracts/${ctx.records.upgrade.contract_id}`),
  ]);
  const conBody = conRes.status() === 200 ? await conRes.json() : {};
  ctx.item.original_ids = {
    plans_count: plansBody.items?.length ?? 0,
    available_plans: (plansBody.items || []).filter(p => p.available).map(p => p.plan_id),
    expected_rbac_denied_queue_http_status: 403,
    upgrade_contract_id: ctx.records.upgrade.contract_id,
    contract_version: conBody.version ?? null,
  };
  await ctx.ensureVisibleInViewport(ctx.page.locator('section[aria-labelledby="contract-detail-title"]'), "UC-13.entry contract check", "start");
  await ctx.after();
}

async function runUc13Normal(ctx) {
  await ctx.visit("member-a", "/applications");
  const pickBtn = ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ });
  await pickBtn.waitFor();
  await ctx.before();

  const [matchRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/member/portfolio-matching", "GET")),
    pickBtn.click(),
  ]);
  ctx.interact("click", "選擇模型訊號訂閱");
  ctx.check("matching_get_200", matchRes.status() === 200, 200, matchRes.status());
  const matchBody = await matchRes.json();

  const boxes = ctx.page.locator('form input[type="checkbox"]');
  await boxes.first().waitFor();
  await boxes.nth(0).check();
  ctx.interact("click", "勾選模型 1");
  const statusEl = ctx.page.locator('form p[role="status"]');
  const oneText = normalizeText(await statusEl.innerText());
  ctx.check("one_model_price_1200", oneText.includes("已選 1 個模型") && oneText.includes("1200.00 TWD"), "已選 1 個模型 / 1200.00 TWD", oneText);

  await boxes.nth(1).check();
  ctx.interact("click", "勾選模型 2");
  const twoText = normalizeText(await statusEl.innerText());
  ctx.check("two_models_price_2400", twoText.includes("已選 2 個模型") && twoText.includes("2400.00 TWD"), "已選 2 個模型 / 2400.00 TWD", twoText);

  ctx.item.original_ids = {
    matching_version: matchBody.version ?? null,
    evaluation_version: matchBody.evaluation_version ?? null,
    one_model_total: "1200.00 TWD",
    two_model_total: "2400.00 TWD",
  };
  await ctx.ensureVisibleInViewport(statusEl, "UC-13.normal computed total", "center");
  await ctx.after();
  await ctx.page.getByRole("button", { name: "返回方案", exact: true }).click();
}

async function runUc13Exception(ctx) {
  await ctx.visit("member-a", "/applications");
  const pickBtn = ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ });
  await pickBtn.waitFor();
  const [matchRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/member/portfolio-matching", "GET")),
    pickBtn.click(),
  ]);
  ctx.interact("click", "選擇模型訊號訂閱");
  const matchBody = await matchRes.json();
  const form = ctx.page.locator("section[aria-labelledby='subscription-catalog'] form");
  await form.waitFor();
  await ctx.ensureVisibleInViewport(form, "UC-13.exception checkout form", "center");
  await ctx.before();

  const controls = await form.evaluate(el =>
    Array.from(el.querySelectorAll("input, select, textarea")).map(node => ({
      name: node.getAttribute("name") || "",
      id: node.getAttribute("id") || "",
      type: node.getAttribute("type") || node.tagName.toLowerCase(),
      disabled: node.hasAttribute("disabled"),
      readOnly: node.hasAttribute("readonly"),
      label: node.closest("label")?.textContent?.trim() || "",
    })),
  );
  const priceInputs = findEditablePriceInputs(controls);
  ctx.check("no_custom_price_input_in_dom", priceInputs.length === 0, 0, priceInputs);
  ctx.item.original_ids = {
    matching_version: matchBody.version ?? null,
    evaluation_version: matchBody.evaluation_version ?? null,
    form_controls_checked: controls.length,
    editable_price_inputs: priceInputs.length,
    note: "API-level tampered price payload tests covered separately per manual_matrix.json gap.",
  };
  await ctx.ensureVisibleInViewport(form, "UC-13.exception read-only pricing", "center");
  await ctx.after();
  await ctx.page.getByRole("button", { name: "返回方案", exact: true }).click();
}

async function runUc13Return(ctx) {
  const [rejRole, rejPath] = ctx.handoff("rejected");
  const [rejRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/subscriptions/applications/${ctx.records.upgrade.rejected}`, "GET")),
    ctx.visit(rejRole, rejPath),
  ]);
  ctx.check("rejected_app_200", rejRes.status() === 200, 200, rejRes.status());
  const rejBody = await rejRes.json();
  const progressSection = ctx.page.locator('section[aria-labelledby="subscription-progress"]');
  await progressSection.waitFor();
  const dl = await ctx.readDefinitionList(progressSection.locator("dl"));
  ctx.check("rejected_company_acceptance_in_dom",
    ["已拒絕", "拒絕", "reject"].some(label => (dl["公司承接"] || "").includes(label)),
    "拒絕 / 已拒絕", dl["公司承接"]);
  await ctx.ensureVisibleInViewport(progressSection, "UC-13.return rejected upgrade", "start");
  await ctx.before();

  await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/subscriptions/applications/${ctx.records.upgrade.rejected}`, "GET")),
    progressSection.getByRole("button", { name: "重新查詢", exact: true }).click(),
  ]);
  ctx.interact("click", "重新查詢", ctx.records.upgrade.rejected);

  const [conRole, conPath] = ctx.handoff("contract");
  const [conRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/contracts/${ctx.records.standard.contract_id}`, "GET")),
    ctx.visit(conRole, conPath),
  ]);
  ctx.check("orig_contract_200", conRes.status() === 200, 200, conRes.status());
  const conBody = await conRes.json();
  const conDl = await ctx.readDefinitionList(ctx.page.locator('section[aria-labelledby="contract-detail-title"] dl'));
  ctx.check("orig_contract_still_effective_in_dom", conDl["狀態"] === "effective", "effective", conDl["狀態"]);

  ctx.item.original_ids = {
    rejected_application_id: ctx.records.upgrade.rejected,
    rejected_application_version: rejBody.application_version ?? null,
    original_contract_id: ctx.records.standard.contract_id,
    original_contract_version: conBody.version ?? null,
    original_contract_state: conDl["狀態"],
  };
  await ctx.ensureVisibleInViewport(ctx.page.locator('section[aria-labelledby="contract-detail-title"]'), "UC-13.return original contract effective", "start");
  await ctx.after();
}

async function runUc13Recovered(ctx) {
  // Expected RBAC: sales sees fixed catalog (/subscriptions/plans 200) while back-office queue (/applications) returns 403.
  ctx.expectHttpStatus("GET", "/api/v1/applications", 403);
  const [plansRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth("/api/v1/subscriptions/plans", "GET")),
    ctx.visit("sales", "/applications"),
  ]);
  ctx.check("sales_plans_200", plansRes.status() === 200, 200, plansRes.status());
  await ctx.page.locator('section[aria-labelledby="subscription-catalog"]').waitFor();
  await ctx.before();

  const skipLink = ctx.page.getByRole("link", { name: "跳到主要內容", exact: true });
  await skipLink.focus();
  await ctx.page.keyboard.press("Enter");
  ctx.interact("keyboard", "跳到主要內容", "Enter");

  const [conRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/contracts/${ctx.records.upgrade.contract_id}`, "GET")),
    ctx.visit("contract-operator", `/contracts/${ctx.records.upgrade.contract_id}`),
  ]);
  ctx.check("upgrade_contract_200", conRes.status() === 200, 200, conRes.status());
  const conBody = await conRes.json();
  const conSection = ctx.page.locator('section[aria-labelledby="contract-detail-title"]');
  await conSection.waitFor();
  const conDl = await ctx.readDefinitionList(conSection.locator("dl"));
  ctx.check("upgrade_contract_effective_in_dom", conDl["狀態"] === "effective", "effective", conDl["狀態"]);
  await conSection.locator("tbody tr").first().waitFor();
  const entRows = await conSection.locator("tbody tr").evaluateAll(nodes =>
    nodes.map(tr => {
      const cells = Array.from(tr.querySelectorAll("td")).map(td => (td.textContent ?? "").trim());
      return { service_code: cells[0] ?? "", state: cells[1] ?? "" };
    }),
  );
  const expectedEntCount = (ctx.records.upgrade.entitlements || []).length;
  const entCheck = evaluateEntitlementRows(entRows, expectedEntCount);
  ctx.check(
    "entitlements_all_active_in_dom",
    entCheck.passed,
    `${expectedEntCount} model_signal_subscription rows all active`,
    entRows,
  );

  ctx.item.original_ids = {
    upgrade_contract_id: ctx.records.upgrade.contract_id,
    contract_version: conBody.version ?? null,
    expected_entitlement_count: expectedEntCount,
    active_entitlement_rows: entRows.length,
    entitlements_in_dom: entRows,
  };
  await ctx.ensureVisibleInViewport(conSection.locator("table"), "UC-13.recovered active entitlements", "center");
  await ctx.after();
}

// =====================================================================
// UC-14 (F14): Service Queues, Unqualified Guard, Independent Complaint & 35m Fulfillment
// =====================================================================

async function runUc14Entry(ctx) {
  const caseId = ctx.records.support.case_id;
  const [caseRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/service-cases/${caseId}`, "GET")),
    ctx.visit("service-agent", `/support/${caseId}`),
  ]);
  ctx.check("support_case_200", caseRes.status() === 200, 200, caseRes.status());
  const caseBody = await caseRes.json();
  const intForm = ctx.page.locator("section.panel").filter({ hasText: "跨通路受理" }).locator("form.ux-service-form").first();
  await intForm.waitFor();
  await ctx.ensureVisibleInViewport(intForm, "UC-14.entry interaction form", "center");
  await ctx.before();

  await intForm.getByLabel("沿用本案的通路").selectOption("line");
  ctx.interact("select", "沿用本案的通路", "line");
  await intForm.locator('input[name="occurred"]').fill("2026-12-26T09:00");
  await intForm.locator('input[name="asset"]').fill(ctx.records.support.evidence);
  await intForm.locator('textarea[name="summary"]').fill("uc14_cross_channel_check");
  ctx.interact("fill", "對客摘要", "uc14_cross_channel_check");
  const [addRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/service-cases/${caseId}/interactions`, "POST")),
    intForm.getByRole("button", { name: "附加於原案件", exact: true }).click(),
  ]);
  ctx.interact("click", "附加於原案件", caseId);
  ctx.check("add_interaction_201", addRes.status() === 200 || addRes.status() === 201, "200/201", addRes.status());

  await ctx.page.getByRole("button", { name: "案件歷程", exact: true }).click();
  ctx.interact("click", "案件歷程");
  const timeline = ctx.page.locator('section[aria-labelledby="timeline"]');
  await timeline.waitFor();
  const tlText = normalizeText(await timeline.innerText());
  ctx.check("cross_channel_interaction_in_timeline",
    tlText.includes("line") && tlText.includes("uc14_cross_channel_check"),
    "line / uc14_cross_channel_check", tlText);

  ctx.item.original_ids = {
    case_id: caseId,
    case_version: caseBody.version ?? null,
    added_channel: "line",
  };
  await ctx.ensureVisibleInViewport(timeline, "UC-14.entry cross-channel timeline", "center");
  await ctx.after();
}

async function runUc14Normal(ctx) {
  const [supRes] = await Promise.all([
    ctx.page.waitForResponse(res =>
      new URL(res.url()).pathname === "/api/v1/service-cases" &&
      res.url().includes("queue=support"),
    ),
    ctx.visit("service-agent", "/support"),
  ]);
  ctx.check("support_queue_200", supRes.status() === 200, 200, supRes.status());
  const supBtn = ctx.page.getByRole("button", { name: "行政客服與申訴", exact: true });
  const advBtn = ctx.page.getByRole("button", { name: "顧問服務", exact: true });
  if ((await supBtn.getAttribute("aria-pressed")) !== "true") {
    await Promise.all([
      ctx.page.waitForResponse(res => new URL(res.url()).pathname === "/api/v1/service-cases" && res.url().includes("queue=support")),
      supBtn.click(),
    ]);
  }
  await ctx.ensureVisibleInViewport(ctx.page.locator("#ux4-14"), "UC-14.normal support queue", "start");
  await ctx.before();

  const [advRes] = await Promise.all([
    ctx.page.waitForResponse(res => new URL(res.url()).pathname === "/api/v1/service-cases" && res.url().includes("queue=advisory")),
    advBtn.click(),
  ]);
  ctx.interact("click", "顧問服務");
  ctx.check("advisory_queue_200", advRes.status() === 200, 200, advRes.status());
  ctx.check("advisory_queue_active", (await advBtn.getAttribute("aria-pressed")) === "true", "true", await advBtn.getAttribute("aria-pressed"));
  await ctx.extra("advisory");

  const caseId = ctx.records.support.case_id;
  const [caseRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/service-cases/${caseId}`, "GET")),
    ctx.visit("service-agent", `/support/${caseId}`),
  ]);
  ctx.check("support_case_200", caseRes.status() === 200, 200, caseRes.status());
  const caseBody = await caseRes.json();
  const respSection = ctx.page.locator("section.panel").filter({ hasText: "回覆草稿、覆核與回執" }).first();
  await respSection.waitFor();
  const respText = normalizeText(await respSection.innerText());
  ctx.check("draft_visible_in_dom", respText.includes(ctx.records.support.draft), ctx.records.support.draft, respText.slice(0, 240));

  ctx.item.original_ids = {
    case_id: caseId,
    case_version: caseBody.version ?? null,
    draft_id: ctx.records.support.draft,
  };
  await ctx.ensureVisibleInViewport(respSection, "UC-14.normal draft response section", "center");
  await ctx.after();
}

async function runUc14Exception(ctx) {
  const stdCaseId = ctx.records.standard.case_id;
  const [caseRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/service-cases/${stdCaseId}`, "GET")),
    ctx.visit("service-agent", `/support/${stdCaseId}`),
  ]);
  const status = caseRes.status();
  ctx.check("service_case_200_read_only", status === 200, 200, status);
  const caseBody = await caseRes.json();

  // Wait for the full ServiceFulfillmentWorkbench to finish loading before capturing/counting.
  const header = ctx.page.locator(".ux-service-stack header").first();
  await header.locator("h2").waitFor();
  await header.filter({ hasText: "承辦人" }).waitFor();
  const fulfillSection = ctx.page.locator("section.panel").filter({ has: ctx.page.locator("h3", { hasText: /^實際履約$/ }) }).first();
  await fulfillSection.waitFor();
  await ctx.page.locator("section.panel").filter({ hasText: "回覆草稿、覆核與回執" }).first().waitFor();

  await ctx.ensureVisibleInViewport(header, "UC-14.exception advisory case loaded", "start");
  await ctx.before();

  const fulfillBtn = await ctx.page.getByRole("button", { name: "記錄實際履約", exact: true }).count();
  const assignBtn = await ctx.page.getByRole("button", { name: "核對並指派", exact: true }).count();
  ctx.check("unqualified_cannot_fulfill_or_take_analysis", fulfillBtn === 0 && assignBtn === 0, "0 / 0", { fulfillBtn, assignBtn });

  await ctx.ensureVisibleInViewport(fulfillSection, "UC-14.exception fulfillment guard", "center");
  await ctx.after();

  // Positive control 1: qualified analyst-signer on the SAME case sees 記錄實際履約.
  const [analystRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/service-cases/${stdCaseId}`, "GET")),
    ctx.visit("analyst-signer", `/support/${stdCaseId}`),
  ]);
  ctx.check("positive_control_analyst_get_200", analystRes.status() === 200, 200, analystRes.status());
  await fulfillSection.waitFor();
  const analystFulfillBtn = fulfillSection.getByRole("button", { name: "記錄實際履約", exact: true });
  await analystFulfillBtn.waitFor();
  const analystFulfillCount = await analystFulfillBtn.count();
  ctx.check("positive_control_analyst_sees_fulfill_button", analystFulfillCount === 1, 1, analystFulfillCount);
  await ctx.ensureVisibleInViewport(analystFulfillBtn, "UC-14.exception positive control analyst", "center");
  await ctx.extra("positive-control-analyst");

  // Positive control 2: service-supervisor on the SAME case sees 核對並指派.
  const [supRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/service-cases/${stdCaseId}`, "GET")),
    ctx.visit("service-supervisor", `/support/${stdCaseId}`),
  ]);
  ctx.check("positive_control_supervisor_get_200", supRes.status() === 200, 200, supRes.status());
  const handoffSection = ctx.page.locator("section.panel").filter({ hasText: "原案件交接" }).first();
  await handoffSection.waitFor();
  const supAssignCount = await handoffSection.getByRole("button", { name: "核對並指派", exact: true }).count();
  ctx.check("positive_control_supervisor_sees_assign_button", supAssignCount === 1, 1, supAssignCount);

  await ctx.page.getByRole("link", { name: "返回佇列", exact: true }).click();
  ctx.interact("click", "返回佇列");
  await ctx.page.locator("#ux4-14").waitFor();

  ctx.item.original_ids = {
    advisory_case_id: stdCaseId,
    case_version: caseBody.version ?? null,
    fulfill_button_count: fulfillBtn,
    assign_button_count: assignBtn,
    positive_control_analyst_fulfill_count: analystFulfillCount,
    positive_control_supervisor_assign_count: supAssignCount,
  };
}

async function runUc14Return(ctx) {
  const [role, path] = ctx.handoff("assign");
  const complaintId = ctx.records.support.complaint;
  const [caseRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/service-cases/${complaintId}`, "GET")),
    ctx.visit(role, path),
  ]);
  ctx.check("complaint_get_200", caseRes.status() === 200, 200, caseRes.status());
  const beforeBody = await caseRes.json();
  const handoffSection = ctx.page.locator("section.panel").filter({ hasText: "原案件交接" }).first();
  await handoffSection.waitFor();
  await ctx.ensureVisibleInViewport(handoffSection, "UC-14.return handoff section", "center");
  await ctx.before();

  const handlerOptions = beforeBody.eligible_handlers || [];
  ctx.check("eligible_handlers_present", handlerOptions.length >= 1, ">= 1", handlerOptions.length);
  const chosen = handlerOptions[0];
  const assignForm = handoffSection.locator("form.ux-service-form").filter({ has: ctx.page.getByRole("button", { name: "核對並指派", exact: true }) }).first();
  await assignForm.locator('select[name="handler"]').selectOption(chosen.actor_id);
  ctx.interact("select", "佇列承辦人", chosen.label);
  await assignForm.locator('input[name="reason"]').fill("uc14_independent_complaint_assign");
  const [assignRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/service-cases/${complaintId}/assignment`, "POST")),
    assignForm.getByRole("button", { name: "核對並指派", exact: true }).click(),
  ]);
  ctx.interact("click", "核對並指派", complaintId);
  ctx.check("assign_complaint_200", assignRes.status() === 200, 200, assignRes.status());
  const afterBody = await assignRes.json();

  const assignedHeader = ctx.page.locator(".ux-service-stack header").filter({ hasText: chosen.actor_id }).first();
  await assignedHeader.waitFor();
  await ctx.ensureVisibleInViewport(assignedHeader, "UC-14.return assigned header", "start");
  await ctx.extra("assigned");

  // Positive control: service-agent on support.case_id (own assigned non-specialist case)
  // sees 記錄結案 on 處理與履約 and an ENABLED 結案 button on 案件歷程.
  const supportCaseId = ctx.records.support.case_id;
  const [posRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/service-cases/${supportCaseId}`, "GET")),
    ctx.visit("service-agent", `/support/${supportCaseId}`),
  ]);
  ctx.check("positive_control_support_get_200", posRes.status() === 200, 200, posRes.status());
  const posHeader = ctx.page.locator(".ux-service-stack header").first();
  await posHeader.locator("h2").waitFor();
  await posHeader.filter({ hasText: "承辦人" }).waitFor();
  await ctx.page.locator("section.panel").filter({ hasText: "回覆草稿、覆核與回執" }).first().waitFor();
  const posWorkButtons = await ctx.page.locator(".ux-service-stack button").allInnerTexts();
  await ctx.page.getByRole("button", { name: "案件歷程", exact: true }).click();
  ctx.interact("click", "案件歷程", supportCaseId);
  await ctx.page.locator('section[aria-labelledby="timeline"]').waitFor();
  const posHistoryResolveBtn = ctx.page.getByRole("button", { name: "結案", exact: true });
  await posHistoryResolveBtn.waitFor();
  const posHistoryResolveState = {
    present: (await posHistoryResolveBtn.count()) === 1,
    disabled: await posHistoryResolveBtn.isDisabled(),
  };
  const posCheck = evaluatePositiveResolveControl({
    workResolveButtons: posWorkButtons,
    historyResolveButton: posHistoryResolveState,
  });
  ctx.check(
    "positive_control_service_agent_can_resolve_support_case",
    posCheck.allowed,
    { workTabHasRecordResolve: true, historyTabResolveEnabled: true },
    { posCheck, posHistoryResolveState },
  );

  // Confirm original service-agent cannot resolve the independently assigned complaint:
  // wait for full load, verify 記錄結案 is absent on 處理與履約, then switch to 案件歷程
  // and verify 結案 is disabled (with tooltip).
  const [agentRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/service-cases/${complaintId}`, "GET")),
    ctx.visit("service-agent", path),
  ]);
  const agentStatus = agentRes.status();
  ctx.check("service_agent_complaint_get_200", agentStatus === 200, 200, agentStatus);
  // Same-role hash navigation keeps ServiceWorkspaceCaseScreen mounted on the prior tab (案件歷程).
  const workTabBtn = ctx.page.getByRole("button", { name: "處理與履約", exact: true });
  await workTabBtn.waitFor();
  if ((await workTabBtn.getAttribute("aria-pressed")) !== "true") {
    await workTabBtn.click();
    ctx.interact("click", "處理與履約", complaintId);
  }
  const negHeader = ctx.page.locator(".ux-service-stack header").first();
  await negHeader.locator("h2").waitFor();
  await negHeader.filter({ hasText: `承辦人 ${chosen.actor_id}` }).waitFor();
  const negRespSection = ctx.page.locator("section.panel").filter({ hasText: "回覆草稿、覆核與回執" }).first();
  await negRespSection.waitFor();

  const negWorkButtons = await ctx.page.locator(".ux-service-stack button").allInnerTexts();
  const negRecordResolveCount = await ctx.page.getByRole("button", { name: "記錄結案", exact: true }).count();
  await ctx.ensureVisibleInViewport(negRespSection, "UC-14.return complaint work tab without resolve form", "end");
  await ctx.extra("complaint-work-tab");

  await ctx.page.getByRole("button", { name: "案件歷程", exact: true }).click();
  ctx.interact("click", "案件歷程", complaintId);
  await ctx.page.locator('section[aria-labelledby="timeline"]').waitFor();
  const caseDetailHeader = ctx.page.locator("main.m13-stack header.m13-panel").filter({ hasText: "案件詳情" });
  await caseDetailHeader.locator("h1").waitFor();
  const negHistoryResolveBtn = caseDetailHeader.getByRole("button", { name: "結案", exact: true });
  await negHistoryResolveBtn.waitFor();
  const negHistoryResolveState = {
    present: (await negHistoryResolveBtn.count()) === 1,
    disabled: await negHistoryResolveBtn.isDisabled(),
    title: await negHistoryResolveBtn.getAttribute("title"),
  };
  const guardCheck = evaluateComplaintResolveGuard({
    workResolveButtons: negWorkButtons,
    historyResolveButton: negHistoryResolveState,
  });
  ctx.check(
    "service_agent_cannot_resolve_complaint",
    guardCheck.blocked && negRecordResolveCount === 0 && negHistoryResolveState.title === "目前角色或狀態不允許結案",
    {
      workTabNoRecordResolve: true,
      historyTabResolveDisabled: true,
      title: "目前角色或狀態不允許結案",
    },
    { guardCheck, negRecordResolveCount, negHistoryResolveState },
  );

  ctx.item.original_ids = {
    complaint_id: complaintId,
    case_version: afterBody.version ?? null,
    case_version_before: beforeBody.version ?? null,
    case_version_after: afterBody.version ?? null,
    assigned_handler_id: chosen.actor_id,
    assigned_handler_label: chosen.label,
    original_agent_check_status: agentStatus,
    work_tab_record_resolve_count: negRecordResolveCount,
    history_tab_resolve_disabled: negHistoryResolveState.disabled,
    history_tab_resolve_title: negHistoryResolveState.title,
    positive_control_case_id: supportCaseId,
    positive_control_allowed: posCheck.allowed,
  };
  await ctx.ensureVisibleInViewport(negHistoryResolveBtn, "UC-14.return disabled resolve button", "center");
  await ctx.after();
}

async function runUc14Recovered(ctx) {
  const std = ctx.records.standard;
  const [caseRes] = await Promise.all([
    ctx.page.waitForResponse(ctx.matchAuth(`/api/v1/service-cases/${std.case_id}`, "GET")),
    ctx.visit("analyst-signer", `/support/${std.case_id}`),
  ]);
  ctx.check("std_case_200", caseRes.status() === 200, 200, caseRes.status());
  const caseBody = await caseRes.json();
  await ctx.before();

  const fulfillSection = ctx.page.locator("section.panel").filter({ hasText: "實際履約" }).first();
  await fulfillSection.waitFor();
  const fulfillText = normalizeText(await fulfillSection.innerText());
  ctx.check("fulfillment_35_minutes_in_dom", fulfillText.includes("35 分鐘"), "35 分鐘", fulfillText);
  ctx.check("fulfillment_contract_service_in_dom", fulfillText.includes(std.contract_service_id), std.contract_service_id, fulfillText);
  ctx.check("fulfillment_report_version_in_dom", fulfillText.includes(std.report_version_id), std.report_version_id, fulfillText);
  await ctx.page.getByRole("button", { name: "案件歷程", exact: true }).click();
  ctx.interact("click", "案件歷程");
  await ctx.page.locator('section[aria-labelledby="timeline"]').waitFor();
  await ctx.page.getByRole("button", { name: "處理與履約", exact: true }).click();
  ctx.interact("click", "處理與履約");
  await fulfillSection.waitFor();

  ctx.item.original_ids = {
    case_id: std.case_id,
    case_version: caseBody.version ?? null,
    contract_service_id: std.contract_service_id,
    report_version_id: std.report_version_id,
    minutes_spent: 35,
  };
  await ctx.ensureVisibleInViewport(fulfillSection, "UC-14.recovered 35-minute fulfillment", "center");
  await ctx.after();
}

export const HANDLERS = {
  "UC-08.entry": runUc08Entry,
  "UC-08.normal": runUc08Normal,
  "UC-08.exception": runUc08Exception,
  "UC-08.return": runUc08Return,
  "UC-08.recovered": runUc08Recovered,
  "UC-09.entry": runUc09Entry,
  "UC-09.normal": runUc09Normal,
  "UC-09.exception": runUc09Exception,
  "UC-09.return": runUc09Return,
  "UC-09.recovered": runUc09Recovered,
  "UC-10.entry": runUc10Entry,
  "UC-10.normal": runUc10Normal,
  "UC-10.exception": runUc10Exception,
  "UC-10.return": runUc10Return,
  "UC-10.recovered": runUc10Recovered,
  "UC-11.entry": runUc11Entry,
  "UC-11.normal": runUc11Normal,
  "UC-11.exception": runUc11Exception,
  "UC-11.return": runUc11Return,
  "UC-11.recovered": runUc11Recovered,
  "UC-12.entry": runUc12Entry,
  "UC-12.normal": runUc12Normal,
  "UC-12.exception": runUc12Exception,
  "UC-12.return": runUc12Return,
  "UC-12.recovered": runUc12Recovered,
  "UC-13.entry": runUc13Entry,
  "UC-13.normal": runUc13Normal,
  "UC-13.exception": runUc13Exception,
  "UC-13.return": runUc13Return,
  "UC-13.recovered": runUc13Recovered,
  "UC-14.entry": runUc14Entry,
  "UC-14.normal": runUc14Normal,
  "UC-14.exception": runUc14Exception,
  "UC-14.return": runUc14Return,
  "UC-14.recovered": runUc14Recovered,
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
