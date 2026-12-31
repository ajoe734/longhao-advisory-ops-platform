import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

import {
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  PASSED_OPERATIONS,
  SCHEMA,
  SCOPES,
  WRITE_CONTRACTS,
  compareReceiptModelsWithSelection,
  dev10EventId,
  extractPortfolioRefFromDomItem,
  findUnexpected4xx,
  normalizeText,
  parseAssessmentIdFromDom,
  projectResponse,
  sanitizeHttpPath,
  selectExecutionPlan,
  validateEvidenceBundle,
  verifyDomAssessmentMatchesExpected,
  verifyUc01ReplayReadback,
  verifyUc02PausedNoFallback,
  verifyUc03NoMatchReadback,
  matchUc03Current,
  recordUc03NoMatch,
  verifyUc04DelayedReadback,
  verifyUc07FailedSigNoPublication,
  checkUc07Readback,
  writeContractError,
} from "./operations.mjs";
import { SCOPES as DEV8_SCOPES } from "../ux4-uat-operations-uc08-14/operations.mjs";
import { SCOPES as DEV9_SCOPES } from "../ux4-uat-remaining-windows/operations.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const RUN_OPERATIONS = join(HERE, "run_operations.py");
const MANUAL_MATRIX = JSON.parse(readFileSync(join(HERE, "../../tests/e2e/ux4_uat/windows/manual_matrix.json"), "utf8"));
const MATRIX_BY_ID = new Map(Object.entries(MANUAL_MATRIX));

const SETUP_COMMANDS = [
  "node", "npm", "product", "archive", "venv",
  "dependencies", "admin", "build", "fixture", "browser",
];

// Minimal valid 1440x900 PNG signature/IHDR/IEND satisfying strict receipt checks.
const FAKE_PNG = Buffer.concat([
  Buffer.from([
    0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a,
    0x00, 0x00, 0x00, 0x0d, 0x49, 0x48, 0x44, 0x52,
    0x00, 0x00, 0x05, 0xa0, 0x00, 0x00, 0x03, 0x84,
  ]),
  Buffer.alloc(96, 0x41),
  Buffer.from([0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4e, 0x44, 0xae, 0x42, 0x60, 0x82]),
]);

function sha256(buf) {
  return createHash("sha256").update(buf).digest("hex");
}

const okGet = path => ({ method: "GET", path, status: 200 });
const passing = (check, actual, expected = actual) => ({ check, passed: true, expected, actual });

function customerReceiptOperation(custId, regId = "00000000-0000-4000-8000-000000000011") {
  return {
    ui_interactions: [
      { type: "fill", target: "客戶編號", detail: custId },
      { type: "click", target: "搜尋" },
      { type: "click", target: "開啟" },
      { type: "fill", target: "LegendFlow 註冊收件 ID", detail: regId },
      { type: "click", target: "開啟收件" },
    ],
    http_responses: [
      "/api/v1/customers", "/api/v1/customers", `/api/v1/customers/${custId}/360`, `/api/v1/legendflow/registrations/${regId}`,
    ].map(okGet),
  };
}

function catalogReviews(id, reasons) {
  return ["product_verified", "research_verified", "compliance_approved", "pause"].slice(0, reasons.length).map((action, i) => ({
    method: "POST", path: `/api/v1/catalog/portfolios/${id}/reviews`, status: 200,
    request_body: { action, reason_code: reasons[i], evidence_ref: `ev-${action}-${i + 1}` }, if_match: `"${i + 1}"`,
  }));
}

const REVIEW_BUTTONS = [
  ["product-operator", "產品核對完成"], ["research-supervisor", "研究核對完成"],
  ["compliance-reviewer", "法遵核准上架"], ["product-operator", "暫停上架"],
];
const reviewSteps = (reasons, label) => reasons.flatMap((reason, i) => [
  { type: "dialog", target: "window.prompt", detail: `${REVIEW_BUTTONS[i][0]}: ${reason}` },
  { type: "click", target: `${REVIEW_BUTTONS[i][1]} (${label}${REVIEW_BUTTONS[i][0]})` },
]);

/** Attach the response fields the collector keeps. An array answers repeated reads of one path in order. */
function attachResponses(item, answers) {
  for (const [key, answer] of Object.entries(answers)) {
    const [method, path] = key.split(" ");
    const rows = item.http_responses.filter(r => r.method === method && r.path === `/api/v1${path}` && r.status === 200);
    assert.ok(rows.length, `${item.id}: no request for ${key}`);
    rows.forEach((row, i) => { row.response_body = structuredClone(Array.isArray(answer) ? answer[i] : answer); });
  }
}

const sampleField = kind => {
  if (typeof kind === "object") return sampleBody(kind);
  if (kind.startsWith("=")) return kind.slice(1).split("|")[0];
  return {
    uuid: "00000000-0000-4000-8000-000000000001", hex64: "a".repeat(64), time: "2026-12-27T00:00:00.000Z", text: "synthetic", bool: true,
    null: null, list: ["synthetic"], list0: [], uuids: ["00000000-0000-4000-8000-000000000001"], uuids0: [], int0: 0, int1: 1,
  }[kind];
};
const sampleBody = shape => Object.fromEntries(
  Object.entries(shape).filter(([key]) => !key.endsWith("?")).map(([key, kind]) => [key, sampleField(kind)]));

/** The steps, requests and values PASSED_OPERATIONS asks of an item, or a not_run when no operation completes it at M. */
function recordedOperation(id) {
  const operation = PASSED_OPERATIONS[id];
  if (!operation) return { status: "not_run", not_run_reason: "M 沒有可完成的操作", missing_prerequisites: ["操作入口"] };
  const uid = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
  const ids = Object.fromEntries(operation.ids.map((key, n) =>
    [key, key.includes("sha256") ? "a".repeat(64) : key.includes("version") && !key.endsWith("_id") ? 1 : uid(n + 1)]));
  const fill = value => (typeof value !== "string" ? value : value.replace(/\{(\w+)\}/g, (_, key) => ids[key])
    .replaceAll("<uuid>", uid(99)).replaceAll("<sha>", "b".repeat(64)).replaceAll("<id8>", "0".repeat(8)));
  const observe = (expected, observed) => {
    if (observed === undefined) return fill(expected);
    if (observed) return observed.filter(part => !part.startsWith("!")).map(fill).join(" ");
    const [, sign, number] = /^(>=|>|<)? ?(\d+)/.exec(expected);
    return Number(number) + ({ "<": -1, ">": 1 }[sign] ?? 0);
  };
  return {
    roles_used: operation.roles,
    original_ids: ids,
    ui_interactions: operation.ui.map(([type, target, detail]) => ({ type, target: fill(target), ...(detail === undefined ? {} : { detail: fill(detail) }) })),
    http_responses: operation.http.map(line => {
      const [method, path, status] = fill(line).split(" ");
      const response = { method, path, status: Number(status), ...(Number(status) >= 400 ? { expected: true } : {}) };
      if (method !== "GET") {
        const [, shapes] = Object.entries(WRITE_CONTRACTS).find(([pattern]) => new RegExp(`^/api/v1${pattern.replaceAll("*", "[^/]+")}$`).test(path));
        response.request_body = sampleBody(shapes[0]);
      }
      return response;
    }),
    assertions: operation.checks.map(([name, expected, observed]) =>
      ({ check: fill(name), passed: true, expected: fill(expected), actual: observe(expected, observed) })),
  };
}

function applyDev10Defaults(item) {
  if (!OWN_OPERATION.has(item.id)) return Object.assign(item, recordedOperation(item.id));
  const custId = "00000000-0000-4000-8000-000000000001";
  const regId = "00000000-0000-4000-8000-000000000011";
  const replayEvId = dev10EventId("uc01-replay", regId, 2);
  const appDelayedId = "00000000-0000-4000-8000-000000000041";
  const contractDelayedId = "00000000-0000-4000-8000-000000000042";
  const appSyncedId = "00000000-0000-4000-8000-000000000043";
  const contractSyncedId = "00000000-0000-4000-8000-000000000044";
  const rvUnsigned = "00000000-0000-4000-8000-000000000071";
  const sigReq1 = "00000000-0000-4000-8000-000000000072";
  const rvModelSigned = "00000000-0000-4000-8000-000000000073";
  const sigModel1 = "00000000-0000-4000-8000-000000000074";
  const rcpt1 = "00000000-0000-4000-8000-000000000075";
  const evCb1 = dev10EventId("uc07-failed-callback", sigReq1);
  const reportId = "00000000-0000-4000-8000-000000000077";
  const pubId = "00000000-0000-4000-8000-000000000078";
  const audSnapId = "00000000-0000-4000-8000-000000000079";
  const deliveryId = "00000000-0000-4000-8000-000000000080";
  const decisionId = "00000000-0000-4000-8000-000000000081";
  const shaA = "a".repeat(64);
  const shaB = "b".repeat(64);
  const receipt = {
    id: regId, customer_id: custId, state: "attachment_unreadable", event_version: 2, answers_version: 2, answer_sha256: shaA,
  };
  const registration = {
    ...receipt, attachments: [{ attachment_version: 2, media_type: "application/pdf", state: "unreadable", sha256: shaB }],
  };
  const listing = (id, snapshot, state, published, version) => ({
    id, portfolio_ref: "pantheon-model-portfolio-dev10", snapshot_version: snapshot, listing_state: state,
    published_listing_version: published, version,
  });
  const signedVersion = {
    id: rvModelSigned, report_id: reportId, version: 2, version_number: 2, state: "signed", signature_id: sigModel1,
    report_content_sha256: shaA, bundle_manifest_sha256: shaB, decision_scope: { event_id: decisionId, event_sha256: shaA },
  };
  const publication = {
    id: pubId, report_version_id: rvModelSigned, signature_id: sigModel1, audience_snapshot_id: audSnapId,
    state: "published", version: 1, recipient_count: 1,
  };
  if (item.id === "UC-01.recovered") {
    item.roles_used = ["cms-operator"];
    Object.assign(item, customerReceiptOperation(custId, regId));
    item.original_ids = {
      customer_id: custId,
      registration_id: regId,
      before_customer_id: custId,
      after_customer_id: custId,
      answers_version: 2,
      answer_sha256: shaA,
      replay_status: 202,
      replay_outcome: "attachment_unreadable",
      replay_event_id: replayEvId,
      replay_exchange: {
        request: { event_id: replayEvId, registration_id: regId, customer_id: custId, event_version: 2, answers_version: 2, answer_sha256: shaA },
        status: 202,
        response: receipt,
      },
      event_version: 2,
    };
    attachResponses(item, { [`GET /legendflow/registrations/${regId}`]: registration });
    item.assertions = [
      { check: "replay_receipt_get_200", passed: true, expected: 200, actual: 200 },
      {
        check: "replay_preserves_customer_and_answers",
        passed: true,
        expected: "1 customer / unchanged answers",
        actual: { searchRows: 1, customer: custId, answersVersion: 2, reasons: [] },
      },
    ];
  } else if (item.id === "UC-02.recovered") {
    item.roles_used = ["member-a", "product-operator", "research-supervisor", "compliance-reviewer"];
    const reasons = ["product", "research", "approved", "paused"].map(step => `uc02_dev10_${step}`);
    const reviews = catalogReviews("cat-v4", reasons);
    const member = () => okGet("/api/v1/member/catalog/portfolios");
    item.ui_interactions = reviewSteps(reasons, "v4 ");
    item.http_responses = [
      okGet("/api/v1/subscriptions/plans"), member(), okGet("/api/v1/catalog/portfolios"),
      ...reviews.slice(0, 3), member(), reviews[3], member(),
    ];
    item.original_ids = {
      catalog_id: "cat-v4",
      catalog_id_v1: "cat-v1",
      catalog_id_v2: "cat-v2",
      prior_approved_catalog_id: "cat-v3",
      prior_approved_snapshot_version: 3,
      portfolio_ref: "pantheon-model-portfolio-dev10",
      snapshot_version: 4,
      approved_published_listing_version: 4,
      paused_published_listing_version: null,
      member_visible_before_approve: ["cat-v3"],
      member_visible_after_approve: ["cat-v4"],
      member_visible_after_pause: [],
      version: 5,
    };
    item.assertions = [
      passing("member_catalog_before_approve_200", 200),
      passing("member_visible_before_approve", ["cat-v3"]),
      passing("catalog_v4_product-operator_200", 200),
      passing("catalog_v4_research-supervisor_200", 200),
      passing("catalog_v4_compliance-reviewer_200", 200),
      passing("member_catalog_after_approve_200", 200),
      passing("member_visible_after_approve", ["cat-v4"]),
      passing("catalog_v4_product-operator_200", 200),
      passing("member_catalog_after_pause_200", 200),
      passing("member_hidden_after_pause", []),
      {
        check: "v3_paused_no_rollback",
        passed: true,
        expected: "paused / 尚未上架 / no rollback",
        actual: { rowText: "平衡模型 · 快照 v4 已驗證 已暫停 尚未上架", reasons: [] },
      },
    ];
    attachResponses(item, {
      "GET /member/catalog/portfolios": [["cat-v3"], ["cat-v4"], []].map(ids => ({ items: ids.map(id => listing(id)) })),
      "POST /catalog/portfolios/cat-v4/reviews": [
        ["pending_research", 3], ["pending_compliance", 3], ["approved", 4], ["paused", null],
      ].map(([state, published], i) => listing("cat-v4", 4, state, published, i + 2)),
    });
  } else if (item.id === "UC-04.exception") {
    item.roles_used = ["member-a"];
    item.ui_interactions = [
      { type: "fill", target: "訂閱申辦 ID", detail: appDelayedId },
      { type: "click", target: "查詢延遲申辦" },
    ];
    item.http_responses = [
      { method: "GET", path: `/api/v1/subscriptions/applications/${appDelayedId}`, status: 200 },
    ];
    item.original_ids = {
      application_id: appDelayedId,
      application_version: 2,
      evaluation_version: 3,
      contract_id: contractDelayedId,
      legendflow_state: "unknown",
      receipt_ref: null,
    };
    item.assertions = [
      { check: "delayed_progress_get_200", passed: true, expected: 200, actual: 200 },
      {
        check: "delayed_sync_not_completed",
        passed: true,
        expected: "unknown without receipt",
        actual: { state: "unknown", dom: "待查原回執", reasons: [] },
      },
    ];
    attachResponses(item, { [`GET /subscriptions/applications/${appDelayedId}`]: {
      application_id: appDelayedId, application_version: 2, evaluation_version: 3, contract_id: contractDelayedId,
      legendflow: { state: "unknown", receipt: null },
    } });
  } else if (item.id === "UC-07.entry") {
    item.roles_used = ["analyst"];
    item.ui_interactions = [{ type: "click", target: "查看所有報告版本" }];
    item.http_responses = [
      okGet(`/api/v1/report-versions/${rvModelSigned}`),
      okGet(`/api/v1/reports/${reportId}`),
      okGet(`/api/v1/reports/${reportId}/versions`),
    ];
    item.original_ids = {
      report_version_id: rvModelSigned,
      report_id: reportId,
      signature_id: sigModel1,
      version_number: 2,
      report_content_sha256: shaA,
      bundle_manifest_sha256: shaB,
      version: 2,
    };
    item.assertions = [
      passing("report_version_get_200", 200),
      passing("exact_version_shown", `${rvModelSigned}（v2）`),
      passing("content_hash_matches", shaA),
      passing("bundle_hash_matches", shaB),
      passing("decision_event_matches", `${decisionId} · ${shaA}`, decisionId),
      passing("already_signed_cannot_resign", true),
    ];
    attachResponses(item, { [`GET /report-versions/${rvModelSigned}`]: signedVersion });
  } else if (item.id === "UC-07.normal") {
    item.roles_used = ["service-agent", "analyst-reviewer", "delivery-operator"];
    item.ui_interactions = [
      { type: "click", target: "開啟發布報告" },
      { type: "fill", target: "會員 ID", detail: custId },
    ];
    item.http_responses = [
      okGet("/api/v1/publications"),
      okGet(`/api/v1/publications/${pubId}`),
      { method: "GET", path: `/api/v1/report-versions/${rvModelSigned}`, status: 403, expected: true },
      okGet(`/api/v1/report-versions/${rvModelSigned}`),
      okGet("/api/v1/deliveries"),
    ];
    item.original_ids = {
      publication_id: pubId,
      report_version_id: rvModelSigned,
      signature_id: sigModel1,
      audience_snapshot_id: audSnapId,
      customer_id: custId,
      report_version: 2,
      report_version_number: 2,
      publication_version: 1,
      delivery_id: deliveryId,
      delivery_version: 3,
    };
    item.assertions = [
      passing("publication_get_200", 200),
      passing("publication_state_and_audience", `原內容 狀態：published 受眾人數：1 報告版本：${rvModelSigned} 有效期限：2027/1/30 上午4:31:57`),
      passing("publication_signature_and_snapshot", { signature: sigModel1, audience: audSnapId }),
      passing("service_agent_sign_denied_403", 403),
      passing("sign_version_get_200", 200),
      passing("sign_content_hash_matches", shaA),
      passing("sign_bundle_hash_matches", shaB),
      passing("sign_button_disabled", true),
      passing("deliveries_get_200", 200),
      passing("unique_delivery_row_for_publication_and_member", 1),
      passing("delivery_summary_unique_delivered", `發布 ${pubId} 會員 ID 共 1 筆 · 未知 0 · 失敗 0 · 停止 0 · 已送達 1`),
      passing("target_row_delivered_in_dom", `${pubId} 交付 ${deliveryId} ${custId.slice(0, 8)}… legendflow 已送達 2026/12/31 上午4:31:58 查看原始回執與對帳`),
      passing("single_publication_for_member_content", [pubId]),
    ];
    attachResponses(item, {
      "GET /publications": { items: [publication] },
      [`GET /publications/${pubId}`]: publication,
      [`GET /report-versions/${rvModelSigned}`]: signedVersion,
      "GET /deliveries": { items: [{ id: deliveryId, publication_id: pubId, customer_id: custId, state: "delivered", version: 3 }] },
    });
  } else if (item.id === "UC-07.return") {
    item.roles_used = ["analyst-signer", "service-agent"];
    item.ui_interactions = [{ type: "click", target: "簽署與受眾快照" }];
    item.http_responses = [
      { method: "GET", path: `/api/v1/report-versions/${rvUnsigned}`, status: 200 },
      { method: "GET", path: "/api/v1/publications", status: 200 },
    ];
    item.original_ids = {
      report_version_id: rvUnsigned,
      signature_request_id: sigReq1,
      model_report_version_id: rvModelSigned,
      model_signature_id: sigModel1,
      callback_status: "failed",
      callback_receipt_status: "accepted",
      callback_receipt_id: rcpt1,
      callback_event_id: evCb1,
      callback_exchange: {
        request: { event_id: evCb1, signature_request_id: sigReq1, report_version_id: rvUnsigned, verification_result: "failed" },
        status: 202,
        response: { status: "accepted", event_id: evCb1, receipt_id: rcpt1 },
      },
      callback_audit_reason: "provider_verification_failed",
      publications_for_version: 0,
      version: 2,
      version_number: 1,
    };
    item.assertions = [
      { check: "failed_sig_version_get_200", passed: true, expected: 200, actual: 200 },
      { check: "failed_version_visible", passed: true, expected: `${rvUnsigned}（v1）`, actual: `${rvUnsigned}（v1）` },
      { check: "publications_get_200", passed: true, expected: 200, actual: 200 },
      {
        check: "signed_control_visible",
        passed: true,
        expected: `${rvModelSigned} / ${sigModel1}`,
        actual: `${pubId} 簽署與受眾快照 報告版本 ${rvModelSigned} 簽署 ${sigModel1} 快照 ${audSnapId} subscription:v1`,
      },
      { check: "failed_sig_creates_no_publication", passed: true, expected: "unsigned / 0 publications", actual: { ok: true, reasons: [], publicationsForVersion: 0 } },
    ];
    attachResponses(item, {
      [`GET /report-versions/${rvUnsigned}`]: { id: rvUnsigned, version: 2, version_number: 1, state: "ready_to_sign", signature_id: null },
      "GET /publications": { items: [publication] },
    });
  } else {
    item.original_ids = { customer_id: custId, version: 1 };
    if (item.id === "UC-01.entry") {
      Object.assign(item.original_ids, {
        registration_id: regId, answers_version: 2, answer_sha256: shaA, event_version: 2, attachment_sha256: shaB,
      });
      Object.assign(item, customerReceiptOperation(custId, regId));
      item.assertions = [
        passing("registration_get_200", 200),
        passing("state_and_version_visible", "附件無法讀取 · 來源版次 2"),
        passing("receipt_id_matches", regId),
        passing("customer_id_matches", custId),
        passing("questionnaire_version_submitted", 2),
        passing("questionnaire_hash_sha256", shaA),
        passing("attachment_unreadable_and_sha256", `2 application/pdf unreadable ${shaB}`),
      ];
      attachResponses(item, { [`GET /legendflow/registrations/${regId}`]: registration });
    }
    if (item.id === "UC-02.exception") {
      Object.assign(item.original_ids, { catalog_id: "cat-v1", snapshot_version: 1 });
      const quarantined = "平衡模型 · TW · 快照 v1 agent-1 · 未驗證 來源／績效隔離 performance_not_verified 尚未上架";
      item.roles_used = ["product-operator"];
      item.ui_interactions = ["重新載入", "核對來源、績效與對客說明 (快照 v1)"].map(target => ({ type: "click", target }));
      item.http_responses = [okGet("/api/v1/catalog/portfolios"), okGet("/api/v1/catalog/portfolios")];
      item.assertions = [
        passing("catalog_reload_200", 200),
        passing("quarantined_state", quarantined),
        passing("not_published", quarantined),
        passing("no_review_actions_on_quarantined", 0),
        passing("performance_unverified_in_details", "3.75%・未驗證・2026/12/10 上午8:00:00"),
      ];
      attachResponses(item, { "GET /catalog/portfolios": { items: [listing("cat-v1", 1, "quarantined", null, 1)] } });
    }
    if (item.id === "UC-02.normal") {
      const reasons = ["uc02_product_verified", "uc02_research_verified", "uc02_compliance_approved"];
      item.original_ids.catalog_id = "cat-v2";
      item.original_ids.snapshot_version = 2;
      item.original_ids.version = 4;
      item.roles_used = ["product-operator", "research-supervisor", "compliance-reviewer"];
      item.ui_interactions = reviewSteps(reasons, "");
      item.http_responses = catalogReviews("cat-v2", reasons);
      item.assertions = [
        passing("catalog_review_product-operator_200", 200),
        passing("after_product_not_published", "pending_research / 平衡模型 · TW · 快照 v2 agent-1 · 已驗證 待研究核對 尚未上架 退回補正 暫停上架"),
        passing("catalog_review_research-supervisor_200", 200),
        passing("after_research_not_published", "pending_compliance / 平衡模型 · TW · 快照 v2 agent-1 · 已驗證 待法遵核准 尚未上架 退回補正"),
        passing("catalog_review_compliance-reviewer_200", 200),
        passing("after_compliance_approved_v2", "approved / v2"),
      ];
      attachResponses(item, { "POST /catalog/portfolios/cat-v2/reviews": [
        ["pending_research", null], ["pending_compliance", null], ["approved", 2],
      ].map(([state, published], i) => listing("cat-v2", 2, state, published, i + 2)) });
    }
    if (item.id === "UC-04.normal") {
      const [packageId, precedingId, signatureId, paymentId, ...entitlements] = [45, 46, 47, 48, 49, 50]
        .map(n => `00000000-0000-4000-8000-0000000000${n}`);
      const [signedAt, effectiveAt, receivedAt] = [1, 2, 3].map(n => `2026-12-30T20:31:0${n}.000000Z`);
      Object.assign(item.original_ids, {
        application_id: appSyncedId, contract_id: contractSyncedId, application_version: 6, evaluation_version: 2,
        package_version_id: packageId, preceding_contract_id: precedingId, signature_id: signatureId, payment_id: paymentId, entitlements,
      });
      item.roles_used = ["member-a"];
      item.ui_interactions = [{ type: "fill", target: "訂閱申辦 ID", detail: appSyncedId }, { type: "click", target: "查詢申辦" }];
      item.http_responses = [okGet(`/api/v1/subscriptions/applications/${appSyncedId}`)];
      item.assertions = [
        passing("progress_get_200", 200),
        passing("signature_verified", `已驗證 ${signedAt}`),
        passing("checks_passed", { kyc: "通過", suit: "通過", aml: "通過" }),
        passing("acceptance_effective_entitlement_separate", {
          "申辦狀態": "已承接", "方案成交總額": "2400.00 TWD", "客簽": `已驗證 ${signedAt}`, KYC: "通過", "適合度": "通過",
          "AML 業務准入": "通過", "公司承接": "已承接", "契約生效": `已生效 ${effectiveAt}`, "財會收款": `已確認 ${paymentId}`,
          "訊號權益": `已開通 ${entitlements.join("、")}`, "LegendFlow 同步": `已收到合成回執 receipt-1 · ${receivedAt}`, "原契約": precedingId,
        }),
        passing("fixed_total_matches", "2400.00 TWD"),
      ];
      attachResponses(item, { [`GET /subscriptions/applications/${appSyncedId}`]: {
        application_id: appSyncedId, application_version: 6, evaluation_version: 2, contract_id: contractSyncedId,
        package_version_id: packageId, preceding_contract_id: precedingId, contract_state: "effective", effective_at: effectiveAt,
        company_acceptance: "accepted", fixed_total: { amount: "2400.00", currency: "TWD" },
        checks: { kyc: "passed", suitability: "passed", business_clearance: "passed" },
        customer_signature: { state: "verified", id: signatureId, at: signedAt }, payment: { state: "confirmed", id: paymentId },
        entitlement: { state: "active", active_ids: entitlements },
        legendflow: { state: "acknowledged", receipt: { application_id: appSyncedId, receipt_ref: "receipt-1", received_at: receivedAt } },
      } });
    }
  }
  return item;
}

function makePassedItem(id, images, dir) {
  const beforeName = `${id}-before.png`;
  const afterName = `${id}-after.png`;
  const pngBefore = Buffer.concat([FAKE_PNG.subarray(0, 40), Buffer.from(id + "B"), FAKE_PNG.subarray(40 + id.length + 1)]);
  const pngAfter = Buffer.concat([FAKE_PNG.subarray(0, 40), Buffer.from(id + "A"), FAKE_PNG.subarray(40 + id.length + 1)]);
  const beforeHash = sha256(pngBefore);
  const afterHash = sha256(pngAfter);
  images[beforeName] = beforeHash;
  images[afterName] = afterHash;
  if (dir) {
    writeFileSync(join(dir, beforeName), pngBefore);
    writeFileSync(join(dir, afterName), pngAfter);
  }
  const m = MATRIX_BY_ID.get(id);
  assert.ok(m, `missing matrix entry for ${id}`);
  return applyDev10Defaults({
    id,
    frame: m.frame,
    role: m.role,
    roles_used: [m.role],
    action: m.action,
    expected: m.expected,
    start_ref: m.start_ref,
    status: "passed",
    ui_interactions: [{ type: "click", target: "搜尋" }],
    assertions: [{ check: "dom_ok", passed: true, expected: "ok", actual: "ok" }],
    http_responses: [{ method: "GET", path: "/api/v1/customers", status: 200 }],
    original_ids: { customer_id: "00000000-0000-0000-0000-000000000001", version: 1 },
    screenshots: {
      before: { file: beforeName, sha256: beforeHash },
      after: { file: afterName, sha256: afterHash },
      failure: null,
      extra: [],
    },
    not_run_reason: null,
    missing_prerequisites: [],
    first_failure_assertion: null,
    defect_classification: null,
    product_card: null,
    product_file: null,
    dev_fix_commit: null,
  });
}

// These carry the exact steps of dev10Operation, see applyDev10Defaults.
const OWN_OPERATION = new Set([
  "UC-01.entry", "UC-01.recovered", "UC-02.exception", "UC-02.normal", "UC-02.recovered",
  "UC-04.normal", "UC-04.exception", "UC-07.entry", "UC-07.normal", "UC-07.return",
]);

/** A not_run UC-03.exception with every F03 readback its reason claims. */
function uc03Handoff() {
  const id = n => `00000000-0000-4000-8000-00000000000${n}`;
  const matching = (customer, response_body) => ({
    ...okGet(`/api/v1/customers/${customer}/portfolio-matching`),
    response_body: { stale: false, rule_version: "synthetic-match-v1", candidates: [], ...response_body },
  });
  const assessment = response_body => ({ ...okGet(`/api/v1/suitability-assessments/${response_body.id}`), response_body });
  return {
    status: "not_run",
    not_run_reason: "已於 F03 核對當前無匹配及零候選。尚未由同一會員在 F10 實際驗證全拒時不得申辦。",
    missing_prerequisites: ["同一客戶與評估所屬的 F10 會員原件、實際申辦操作與受阻畫面"],
    roles_used: ["suitability-reviewer"],
    original_ids: {
      customer_id: id(1), assessment_ref: id(2), current_evaluation_version: 11,
      historical_no_match_evaluation_version: 9, historical_no_match_reason: "no_eligible_listing",
      historical_no_match_reason_label: "目前沒有可推薦的組合",
      historical_no_match_candidates_count: 0, historical_no_match_dom_rows: 0,
      no_match_customer_id: id(3), no_match_application_id: id(4), no_match_assessment_ref: id(5),
      no_match_evaluation_version: 1, current_no_match_state: "no_match", current_no_match_dom_rows: 0,
      rule_version: "synthetic-match-v1",
    },
    ui_interactions: [
      { type: "fill", target: "客戶 ID", detail: id(1) },
      { type: "click", target: "查詢" },
      { type: "click", target: "歷次評估 無匹配" },
      { type: "click", target: "回目前版本" },
      { type: "fill", target: "客戶 ID (no_match)", detail: id(3) },
      { type: "click", target: "查詢 (no_match)" },
    ],
    http_responses: [
      assessment({ id: id(2), customer_id: id(1), application_id: id(6), state: "suitable" }),
      matching(id(1), { state: "eligible", evaluation_version: 11, assessment_ref: id(2),
        candidates: [{ portfolio_ref: "model-foreign", market: "US", state: "excluded", reason: "market_restricted" }] }),
      okGet("/api/v1/portfolio-matching/metrics"),
      matching(id(1), { state: "no_match", reason: "no_eligible_listing", evaluation_version: 9 }),
      assessment({ id: id(5), customer_id: id(3), application_id: id(4), state: "not_suitable" }),
      matching(id(3), { state: "no_match", reason: "suitability_denied", evaluation_version: 1, assessment_ref: id(5) }),
    ],
    assertions: [
      passing("matching_get_200", 200),
      passing("single_cross_border_excluded", "跨境模型 US／低 已排除 · 市場受限制 —"),
      passing("historical_no_match_get_200", 200),
      passing("historical_no_match_state_in_dom", "無匹配"),
      passing("historical_no_match_reason_visible", "目前沒有可推薦的組合"),
      passing("current_assessment_get_200", 200),
      passing("current_assessment_owner", true),
      passing("current_no_match_get_200", 200),
      passing("current_no_match_verified", [], "same customer and current denied assessment"),
    ],
  };
}

function buildBundle(dir, scope, mutator) {
  const images = {};
  const ids = SCOPES[scope];
  const items = ids.map(id => makePassedItem(id, images, dir));
  const blocked = items.find(item => item.id === "UC-03.exception");
  if (blocked) {
    const extraName = "UC-03.exception-historical-no-match.png";
    const pngExtra = Buffer.concat([FAKE_PNG.subarray(0, 40), Buffer.from("UC03EX"), FAKE_PNG.subarray(46)]);
    const extraHash = sha256(pngExtra);
    images[extraName] = extraHash;
    if (dir) writeFileSync(join(dir, extraName), pngExtra);
    Object.assign(blocked, uc03Handoff());
    blocked.screenshots.extra = [{ file: extraName, sha256: extraHash }];
  }
  const ops = {
    schema: SCHEMA,
    origin: "http://127.0.0.1:45678",
    platform: "win32",
    channel: "msedge",
    edge: "159.0.4402.55",
    viewport: [1440, 900],
    ready: { environment: "test", provider_mode: "synthetic", loaded_modules: 14 },
    product_sha: EXPECTED_PRODUCT_SHA,
    tool_sha: EXPECTED_TOOL_SHA,
    uat_pr: EXPECTED_UAT_PR,
    scope,
    records_sha256: "a".repeat(64),
    outcome: "finished",
    images,
    items,
  };
  const statusMap = Object.fromEntries(items.map(i => [i.id, i.status]));
  const receipt = {
    schema: SCHEMA,
    uat_pr: EXPECTED_UAT_PR,
    product_sha: EXPECTED_PRODUCT_SHA,
    tool_sha: EXPECTED_TOOL_SHA,
    runner_sha: "b".repeat(40),
    scope,
    expected_ids: ids,
    matrix_sha256: "c".repeat(64),
    records_sha256: ops.records_sha256,
    operations_sha256: "",
    system: "Windows",
    windows: "10.0.26100",
    python: "3.12.10",
    node: "v24.24.0",
    edge: ops.edge,
    origin: ops.origin,
    started_utc: "2026-12-25T10:00:00+00:00",
    ended_utc: "2026-12-25T10:05:00+00:00",
    stage: "closed",
    commands: Object.fromEntries(SETUP_COMMANDS.map(c => [c, 0])),
    summary: {
      total: ids.length,
      passed: items.filter(item => item.status === "passed").length,
      failed: 0,
      not_run: items.filter(item => item.status === "not_run").length,
      remaining_manual_matrix_not_run: 159 - ids.length,
      remaining_prototype_nav_not_run: 231,
    },
    item_statuses: statusMap,
    visual_review_required: true,
    acceptance: "pending",
  };
  if (mutator) mutator({ ops, receipt, dir });
  const opsRaw = Buffer.from(JSON.stringify(ops, null, 2), "utf8");
  writeFileSync(join(dir, "operations.json"), opsRaw);
  if (!receipt.operations_sha256) receipt.operations_sha256 = sha256(opsRaw);
  const receiptRaw = Buffer.from(JSON.stringify(receipt, null, 2), "utf8");
  writeFileSync(join(dir, "operations-receipt.json"), receiptRaw);
  return { ops, receipt, receiptHash: sha256(receiptRaw) };
}

function runVerify(dir, receiptHash, scope, extraArgs = []) {
  return spawnSync(
    "python3",
    [
      "-B", RUN_OPERATIONS,
      "--verify", dir,
      "--sha256", receiptHash,
      "--candidate-sha", EXPECTED_TOOL_SHA,
      "--product-sha", EXPECTED_PRODUCT_SHA,
      "--uat-pr", String(EXPECTED_UAT_PR),
      "--scope", scope,
      ...extraArgs,
    ],
    { encoding: "utf8" },
  );
}

function withTemp(fn) {
  const dir = mkdtempSync(join(tmpdir(), "ux4-ops-test-"));
  try {
    fn(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test("scope sizes match UC-01 (5) and UC-01..UC-07 (35)", () => {
  assert.equal(SCOPES.uc01.length, 5);
  assert.equal(SCOPES["uc01-uc07"].length, 35);
  assert.equal(new Set(SCOPES["uc01-uc07"]).size, 35);
  assert.equal(normalizeText("  a \n b\t c  "), "a b c");
  assert.equal(sanitizeHttpPath("http://127.0.0.1:8080/api/v1/test?foo=bar#baz"), "/api/v1/test");
});

test("valid uc01 and uc01-uc07 bundles pass offline verification", () => {
  for (const scope of ["uc01", "uc01-uc07"]) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, scope);
      assert.deepEqual(validateEvidenceBundle(ops, scope), []);
      const res = runVerify(dir, receiptHash, scope);
      assert.equal(res.status, 0, res.stderr || res.stdout);
      const out = JSON.parse(res.stdout);
      assert.equal(out.schema, SCHEMA);
      const notRun = ops.items.filter(item => item.status === "not_run").length;
      assert.equal(notRun, scope === "uc01-uc07" ? 6 : 1);
      assert.equal(out.total, SCOPES[scope].length);
      assert.equal(out.passed, SCOPES[scope].length - notRun);
      assert.equal(out.not_run, notRun);
      assert.equal(out.failed, 0);
      assert.equal(out.acceptance, "pending");
      assert.equal(out.visual_review_required, true);
    });
  }
});

test("every passed item without its own dev10Operation needs its recorded steps, requests, values and IDs", () => {
  withTemp(dir => {
    const { ops } = buildBundle(dir, "uc01-uc07");
    assert.deepEqual(validateEvidenceBundle(ops, "uc01-uc07"), []);
    const rejected = (id, label, change) => {
      const copy = structuredClone(ops);
      change(copy.items.find(item => item.id === id));
      assert.ok(validateEvidenceBundle(copy, "uc01-uc07").some(error => error.startsWith(`${id}:`)), `JS should reject ${id} ${label}`);
    };
    for (const row of ops.items) {
      if (row.status === "not_run") {
        rejected(row.id, "with only its status changed", item => Object.assign(item, { status: "passed", not_run_reason: null, missing_prerequisites: [] }));
      } else if (PASSED_OPERATIONS[row.id]) {
        for (const field of ["ui_interactions", "http_responses", "assertions"]) {
          row[field].forEach((_, n) => rejected(row.id, `without ${field}[${n}]`, item => item[field].splice(n, 1)));
        }
        for (const key of PASSED_OPERATIONS[row.id].ids) rejected(row.id, `without ${key}`, item => { delete item.original_ids[key]; });
        for (const n of row.assertions.keys()) {
          rejected(row.id, `with another actual[${n}]`, item => { item.assertions[n].actual = "無關內容"; });
          rejected(row.id, `with another expected and actual[${n}]`, item => Object.assign(item.assertions[n], { expected: "無關內容", actual: "無關內容" }));
        }
      }
    }
  });
});

test("rejects missing item ID", () => {
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops }) => {
      const removed = ops.items.pop();
      delete ops.images[removed.screenshots.before.file];
      delete ops.images[removed.screenshots.after.file];
      rmSync(join(dir, removed.screenshots.before.file));
      rmSync(join(dir, removed.screenshots.after.file));
    });
    assert.ok(validateEvidenceBundle(ops, "uc01-uc07").some(e => e.includes("missing id")));
    const res = runVerify(dir, receiptHash, "uc01-uc07");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /missing item ids/);
  });
});

test("rejects duplicate item ID", () => {
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01", ({ ops }) => {
      ops.items.push({ ...ops.items[0] });
    });
    assert.ok(validateEvidenceBundle(ops, "uc01").some(e => e.includes("duplicate id")));
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /duplicate item id/);
  });
});

test("rejects wrong product SHA and wrong tool SHA", () => {
  const wrongSha = "0".repeat(40);
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      ops.product_sha = wrongSha;
      receipt.product_sha = wrongSha;
    });
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /product_sha mismatch/);
  });
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      ops.tool_sha = wrongSha;
      receipt.tool_sha = wrongSha;
    });
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /tool_sha mismatch/);
  });
});

test("rejects tampered PNG bytes / screenshot digest mismatch", () => {
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01");
    const targetPng = join(dir, ops.items[0].screenshots.after.file);
    const bytes = Buffer.from(FAKE_PNG);
    bytes[50] ^= 0xff;
    writeFileSync(targetPng, bytes);
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /sha256 mismatch/);
  });
});

test("rejects passed item with no UI interactions (API-only / page-open-only)", () => {
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01", ({ ops }) => {
      ops.items[0].ui_interactions = [];
    });
    assert.ok(validateEvidenceBundle(ops, "uc01").some(e => e.includes("UI interaction")));
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /real UI interaction/);
  });
});

test("rejects passed item missing before or after screenshot", () => {
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops }) => {
      ops.items[0].screenshots.after = null;
    });
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /missing after screenshot/);
  });
});

test("rejects not_run item missing reason or prerequisites", () => {
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      ops.items[4].status = "not_run";
      ops.items[4].not_run_reason = "";
      ops.items[4].missing_prerequisites = [];
      receipt.item_statuses[ops.items[4].id] = "not_run";
      receipt.summary.passed -= 1;
      receipt.summary.not_run += 1;
    });
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /not_run_reason/);
  });
});

test("rejects invalid status and impersonated Edge/2 schema or acceptance=passed", () => {
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      ops.items[0].status = "captured";
      receipt.item_statuses[ops.items[0].id] = "captured";
    });
    assert.notEqual(runVerify(dir, receiptHash, "uc01").status, 0);
  });
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ receipt }) => {
      receipt.schema = "UX4-UAT-Edge/2";
    });
    assert.notEqual(runVerify(dir, receiptHash, "uc01").status, 0);
  });
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ receipt }) => {
      receipt.acceptance = "passed";
    });
    assert.notEqual(runVerify(dir, receiptHash, "uc01").status, 0);
  });
});

test("rejects unexpected extra file in sealed evidence folder", () => {
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01");
    writeFileSync(join(dir, "stray.txt"), "unexpected");
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /unexpected or missing files/);
  });
});

test("failed item fails strict verify, passes integrity verify with --allow-item-failures, and requires assertion", () => {
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      const target = ops.items[3];
      target.status = "failed";
      target.first_failure_assertion = "receipt missing from DOM";
      target.defect_classification = "product";
      target.product_card = "UX4-PROFILE";
      receipt.item_statuses[target.id] = "failed";
      receipt.summary.not_run -= 1;
      receipt.summary.failed += 1;
      receipt.commands.browser = 1;
    });
    const strict = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(strict.status, 0);
    assert.match(strict.stderr, /1 failed item/);
    const integrity = runVerify(dir, receiptHash, "uc01", ["--allow-item-failures"]);
    assert.equal(integrity.status, 0, integrity.stderr);
    assert.equal(JSON.parse(integrity.stdout).failed, 1);
  });
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ receipt }) => {
      receipt.commands.browser = 1;
    });
    const res = runVerify(dir, receiptHash, "uc01", ["--allow-item-failures"]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /without recording a failed item/);
  });
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      const target = ops.items[3];
      target.status = "failed";
      target.first_failure_assertion = "";
      target.defect_classification = "product";
      target.product_card = "UX4-PROFILE";
      receipt.item_statuses[target.id] = "failed";
      receipt.summary.not_run -= 1;
      receipt.summary.failed += 1;
    });
    const res = runVerify(dir, receiptHash, "uc01", ["--allow-item-failures"]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /first_failure_assertion/);
  });
});

test("rejects passed item missing original version in original_ids", () => {
  const invalidCases = [
    { label: "no version key", ids: { customer_id: "00000000-0000-0000-0000-000000000001" } },
    { label: "only *_version_id UUID", ids: { report_version_id: "00000000-0000-0000-0000-000000000002" } },
    { label: "version is 0", ids: { customer_id: "00000000-0000-0000-0000-000000000001", version: 0 } },
    { label: "version is empty string", ids: { customer_id: "00000000-0000-0000-0000-000000000001", version: "" } },
    { label: "version is boolean true", ids: { customer_id: "00000000-0000-0000-0000-000000000001", version: true } },
  ];
  for (const { label, ids } of invalidCases) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, "uc01", ({ ops }) => {
        ops.items[0].original_ids = ids;
      });
      assert.ok(
        validateEvidenceBundle(ops, "uc01").some(e => /original version/i.test(e)),
        `JS validator should reject case: ${label}`,
      );
      const res = runVerify(dir, receiptHash, "uc01");
      assert.notEqual(res.status, 0, `Python verifier should reject case: ${label}`);
      assert.match(res.stderr, /original version/i, `stderr mismatch for case: ${label}`);
    });
  }
});

const README_REL = "tools/ux4-uat-operations-windows/README.md";
const WORKFLOW_REL = ".github/workflows/ux4-uat-operations-windows.yml";
const OPS_MJS_REL = "tools/ux4-uat-operations-windows/operations.mjs";
const RUN_PY_REL = "tools/ux4-uat-operations-windows/run_operations.py";

function git(cwd, ...args) {
  const res = spawnSync("git", args, { cwd, encoding: "utf8" });
  assert.equal(res.status, 0, `git ${args.join(" ")} failed: ${res.stderr || res.stdout}`);
  return res.stdout.trim();
}

function makeReadmeFixture({
  evidenceSha,
  runId = 51788556931,
  attempt = 1,
  receiptSha = "4".repeat(64),
  passed = 25,
  failed = 4,
  notRun = 6,
  collectExit = 1,
  includeCommitARow = true,
  toolSha = EXPECTED_TOOL_SHA,
  productSha = EXPECTED_PRODUCT_SHA,
}) {
  const failedMap = new Map([
    ["UC-01.return", "UX4-PROFILE"],
    ["UC-02.return", "UX4-CATALOG"],
    ["UC-06.entry", "M06-AGORA-REVIEW / UX4-RESEARCH"],
    ["UC-06.recovered", "UX4-RESEARCH / M07"],
  ]);
  const notRunSet = new Set([
    "UC-01.recovered",
    "UC-02.recovered",
    "UC-03.exception",
    "UC-03.recovered",
    "UC-04.exception",
    "UC-07.return",
  ]);
  const rows = SCOPES["uc01-uc07"].map(id => {
    if (failedMap.has(id)) {
      return `| \`${id}\` | \`failed\` | \`tester\` | \`POST 422\` | \`${id}.png\` | **產品缺陷（\`${failedMap.get(id)}\`）**：詳見下節 |`;
    }
    if (notRunSet.has(id)) {
      return `| \`${id}\` | \`not_run\` | \`tester\` | — | — | synthetic missing prerequisite |`;
    }
    return `| \`${id}\` | \`passed\` | \`tester\` | \`GET 200\` | \`${id}.png\` | synthetic ok |`;
  });
  return [
    "# Fixture README",
    "",
    "| 項目 | 值 |",
    "| --- | --- |",
    `| 工具基準／PR #120 候選 \`C\` | \`${toolSha}\`（\`refs/pull/120/head\`） |`,
    `| 受測產品合併版 \`M\` | \`${productSha}\`（PR \`#120\`） |`,
    "",
    "## 執行紀錄",
    "",
    "| 項目 | 結果 |",
    "| --- | --- |",
    ...(includeCommitARow ? [`| 收證提交（Commit A） | \`${evidenceSha}\` |`] : []),
    `| Run／attempt | [${runId}](https://example.invalid/runs/${runId})／${attempt} |`,
    `| 主控台 Operations Receipt SHA-256 | \`${receiptSha}\` |`,
    `| 35 項結果統計 | **\`passed: ${passed}\`、\`failed: ${failed}\`、\`not_run: ${notRun}\`** |`,
    `| \`collect\` 退出碼 | \`${collectExit}\`（synthetic status） |`,
    "",
    "## 35 項逐項結果",
    "",
    "| ID | 狀態 | 角色 | HTTP 狀態 | 截圖原件 | 說明／缺件／產品缺陷 |",
    "| --- | --- | --- | --- | --- | --- |",
    ...rows,
    "",
  ].join("\n");
}

function writeRepoFile(repoDir, relPath, content) {
  const full = join(repoDir, relPath);
  mkdirSync(dirname(full), { recursive: true });
  writeFileSync(full, content, "utf8");
}

function initSkipTestRepo(repoDir) {
  git(repoDir, "init");
  git(repoDir, "config", "user.name", "Test User");
  git(repoDir, "config", "user.email", "test@example.invalid");
  git(repoDir, "config", "core.autocrlf", "false");
  writeRepoFile(repoDir, WORKFLOW_REL, "name: fixture\n");
  writeRepoFile(repoDir, OPS_MJS_REL, "// ops v1\n");
  writeRepoFile(repoDir, RUN_PY_REL, "# py v1\n");
  writeRepoFile(repoDir, README_REL, "# initial\n");
  git(repoDir, "add", ".");
  git(repoDir, "commit", "-m", "Commit A");
  const shaA = git(repoDir, "rev-parse", "HEAD");
  return { shaA };
}

function runCheckSkip(repoDir, headSha, extraArgs = []) {
  const res = spawnSync(
    "python3",
    [
      "-B", RUN_OPERATIONS,
      "--check-skip", repoDir,
      "--head-sha", headSha,
      "--candidate-sha", EXPECTED_TOOL_SHA,
      "--product-sha", EXPECTED_PRODUCT_SHA,
      "--uat-pr", String(EXPECTED_UAT_PR),
      "--scope", "uc01-uc07",
      ...extraArgs,
    ],
    { encoding: "utf8" },
  );
  assert.equal(res.status, 0, res.stderr || res.stdout);
  return JSON.parse(res.stdout);
}

test("check-skip returns skip=true and writes failure-preserving summary for README-only Commit B", () => {
  withTemp(repoDir => {
    const { shaA } = initSkipTestRepo(repoDir);
    writeRepoFile(repoDir, README_REL, makeReadmeFixture({ evidenceSha: shaA }));
    git(repoDir, "add", README_REL);
    git(repoDir, "commit", "-m", "Commit B README only");
    const shaB = git(repoDir, "rev-parse", "HEAD");
    const summaryPath = join(repoDir, "summary.md");
    const out = runCheckSkip(repoDir, shaB, ["--summary-file", summaryPath]);
    assert.equal(out.skip, true, out.reason);
    assert.equal(out.evidence_sha, shaA);
    assert.deepEqual(out.changed_files, [README_REL]);
    const summary = readFileSync(summaryPath, "utf8");
    assert.ok(summary.includes(shaA));
    assert.ok(summary.includes("51788556931"));
    assert.ok(summary.includes("4".repeat(64)));
    assert.ok(summary.includes("略過不算通過"));
    assert.ok(summary.includes("失敗"));
    for (const [id, card] of [
      ["UC-01.return", "UX4-PROFILE"],
      ["UC-02.return", "UX4-CATALOG"],
      ["UC-06.entry", "M06-AGORA-REVIEW / UX4-RESEARCH"],
      ["UC-06.recovered", "UX4-RESEARCH / M07"],
    ]) {
      assert.ok(summary.includes(id), `summary missing ${id}`);
      assert.ok(summary.includes(card), `summary missing ${card}`);
    }
  });
});

test("check-skip rejects non-ancestor and missing Commit A SHAs", () => {
  withTemp(repoDir => {
    const { shaA } = initSkipTestRepo(repoDir);
    git(repoDir, "checkout", "-b", "sibling");
    writeRepoFile(repoDir, OPS_MJS_REL, "// sibling change\n");
    git(repoDir, "add", OPS_MJS_REL);
    git(repoDir, "commit", "-m", "Sibling commit");
    const shaOther = git(repoDir, "rev-parse", "HEAD");
    git(repoDir, "checkout", shaA);
    git(repoDir, "checkout", "-b", "main-line");
    writeRepoFile(repoDir, README_REL, makeReadmeFixture({ evidenceSha: shaOther }));
    git(repoDir, "add", README_REL);
    git(repoDir, "commit", "-m", "Commit B citing sibling");
    const shaB = git(repoDir, "rev-parse", "HEAD");
    const nonAncestor = runCheckSkip(repoDir, shaB);
    assert.equal(nonAncestor.skip, false);
    assert.match(nonAncestor.reason, /not an ancestor/i);

    const missingSha = "f".repeat(40);
    writeRepoFile(repoDir, README_REL, makeReadmeFixture({ evidenceSha: missingSha }));
    git(repoDir, "add", README_REL);
    git(repoDir, "commit", "-m", "Commit C citing missing SHA");
    const shaC = git(repoDir, "rev-parse", "HEAD");
    const missing = runCheckSkip(repoDir, shaC);
    assert.equal(missing.skip, false);
    assert.match(missing.reason, /not found/i);
  });
});

test("check-skip rejects malformed SHAs and missing Commit A row", () => {
  const badShas = [
    { label: "short sha", value: "1234567890ab" },
    { label: "uppercase sha", value: "A".repeat(40) },
    { label: "non-hex sha", value: "g".repeat(40) },
  ];
  for (const { label, value } of badShas) {
    withTemp(repoDir => {
      initSkipTestRepo(repoDir);
      writeRepoFile(repoDir, README_REL, makeReadmeFixture({ evidenceSha: value }));
      git(repoDir, "add", README_REL);
      git(repoDir, "commit", "-m", `bad ${label}`);
      const shaB = git(repoDir, "rev-parse", "HEAD");
      const out = runCheckSkip(repoDir, shaB);
      assert.equal(out.skip, false, label);
      assert.match(out.reason, /invalid.*sha/i, label);
    });
  }
  withTemp(repoDir => {
    initSkipTestRepo(repoDir);
    writeRepoFile(repoDir, README_REL, makeReadmeFixture({ evidenceSha: "a".repeat(40), includeCommitARow: false }));
    git(repoDir, "add", README_REL);
    git(repoDir, "commit", "-m", "missing Commit A row");
    const shaB = git(repoDir, "rev-parse", "HEAD");
    const out = runCheckSkip(repoDir, shaB);
    assert.equal(out.skip, false);
    assert.match(out.reason, /README/i);
  });
  withTemp(repoDir => {
    initSkipTestRepo(repoDir);
    const out = runCheckSkip(repoDir, "not-a-sha");
    assert.equal(out.skip, false);
    assert.match(out.reason, /invalid head_sha/i);
  });
});

test("check-skip rejects README changes accompanied by tool, workflow, or other files", () => {
  const extraFiles = [
    { label: "operations.mjs", rel: OPS_MJS_REL, content: "// ops v2\n" },
    { label: "run_operations.py", rel: RUN_PY_REL, content: "# py v2\n" },
    { label: "workflow", rel: WORKFLOW_REL, content: "name: fixture v2\n" },
    { label: "other doc", rel: "docs/note.md", content: "unrelated\n" },
  ];
  for (const { label, rel, content } of extraFiles) {
    withTemp(repoDir => {
      const { shaA } = initSkipTestRepo(repoDir);
      writeRepoFile(repoDir, README_REL, makeReadmeFixture({ evidenceSha: shaA }));
      writeRepoFile(repoDir, rel, content);
      git(repoDir, "add", README_REL, rel);
      git(repoDir, "commit", "-m", `README plus ${label}`);
      const shaB = git(repoDir, "rev-parse", "HEAD");
      const out = runCheckSkip(repoDir, shaB);
      assert.equal(out.skip, false, label);
      assert.match(out.reason, /non-README changes/i, label);
    });
  }
});

test("check-skip enforces same-commit, event, scope, shallow history, and README consistency", () => {
  withTemp(baseDir => {
    const repoDir = join(baseDir, "repo");
    mkdirSync(repoDir);
    const { shaA } = initSkipTestRepo(repoDir);
    writeRepoFile(repoDir, README_REL, makeReadmeFixture({ evidenceSha: shaA }));
    git(repoDir, "add", README_REL);
    git(repoDir, "commit", "-m", "Commit B");
    const shaB = git(repoDir, "rev-parse", "HEAD");

    const sameCommit = runCheckSkip(repoDir, shaB, ["--evidence-sha", shaB]);
    assert.equal(sameCommit.skip, false);
    assert.match(sameCommit.reason, /equals head_sha/i);

    const dispatch = runCheckSkip(repoDir, shaB, ["--event-name", "workflow_dispatch"]);
    assert.equal(dispatch.skip, false);
    assert.match(dispatch.reason, /pull_request/i);

    const partialScopeRes = spawnSync(
      "python3",
      [
        "-B", RUN_OPERATIONS,
        "--check-skip", repoDir,
        "--head-sha", shaB,
        "--candidate-sha", EXPECTED_TOOL_SHA,
        "--product-sha", EXPECTED_PRODUCT_SHA,
        "--uat-pr", String(EXPECTED_UAT_PR),
        "--scope", "uc01",
      ],
      { encoding: "utf8" },
    );
    assert.equal(partialScopeRes.status, 0, partialScopeRes.stderr);
    const partialScope = JSON.parse(partialScopeRes.stdout);
    assert.equal(partialScope.skip, false);
    assert.match(partialScope.reason, /uc01-uc07/i);

    const shallowDir = join(baseDir, "shallow");
    git(baseDir, "clone", "--depth", "1", pathToFileURL(repoDir).href, shallowDir);
    const shallowHead = git(shallowDir, "rev-parse", "HEAD");
    const shallowOut = runCheckSkip(shallowDir, shallowHead);
    assert.equal(shallowOut.skip, false);
    assert.match(shallowOut.reason, /shallow/i);

    writeRepoFile(repoDir, README_REL, makeReadmeFixture({ evidenceSha: shaA, collectExit: 0 }));
    git(repoDir, "add", README_REL);
    git(repoDir, "commit", "-m", "Inconsistent README");
    const shaInconsistent = git(repoDir, "rev-parse", "HEAD");
    const inconsistentOut = runCheckSkip(repoDir, shaInconsistent);
    assert.equal(inconsistentOut.skip, false);
    assert.match(inconsistentOut.reason, /exit code mismatch/i);
  });
});

test("G1: compareReceiptModelsWithSelection checks DOM selection against receipt models", () => {
  assert.equal(
    extractPortfolioRefFromDomItem("MODEL-SYN-01 · 上架 v1 · 方案 offer-v1"),
    "MODEL-SYN-01",
  );
  assert.equal(extractPortfolioRefFromDomItem("   "), "");

  const domTwo = [
    "MODEL-SYN-01 · 上架 v1 · 方案 offer-v1",
    "model-b · 上架 v1 · 方案 offer-v1",
  ];
  const valid = compareReceiptModelsWithSelection(domTwo, ["model-b", "MODEL-SYN-01"], 2);
  assert.equal(valid.matches, true);
  assert.equal(valid.domSelectionValid, true);
  assert.equal(valid.domSelectionCount, 2);
  assert.deepEqual(valid.domSelectionRefs, ["MODEL-SYN-01", "model-b"]);
  assert.deepEqual(valid.receiptRefs, ["MODEL-SYN-01", "model-b"]);

  // Exact minimal repro from review: different receipt model must fail.
  const mismatch = compareReceiptModelsWithSelection(domTwo, ["MODEL-SYN-01", "model-x"], 2);
  assert.equal(mismatch.matches, false);
  assert.equal(mismatch.domSelectionValid, true);
  assert.equal(mismatch.receiptValid, true);

  // Count, duplicate, and empty-entry negative cases.
  const oneDom = compareReceiptModelsWithSelection([domTwo[0]], ["MODEL-SYN-01"], 2);
  assert.equal(oneDom.matches, false);
  assert.equal(oneDom.domSelectionValid, false);

  const threeDom = compareReceiptModelsWithSelection([...domTwo, "model-c · 上架 v1 · 方案 offer-v1"], ["MODEL-SYN-01", "model-b"], 2);
  assert.equal(threeDom.matches, false);
  assert.equal(threeDom.domSelectionValid, false);

  const dupDom = compareReceiptModelsWithSelection([domTwo[0], domTwo[0]], ["MODEL-SYN-01", "MODEL-SYN-01"], 2);
  assert.equal(dupDom.matches, false);
  assert.equal(dupDom.domSelectionValid, false);

  const missingReceipt = compareReceiptModelsWithSelection(domTwo, ["MODEL-SYN-01"], 2);
  assert.equal(missingReceipt.matches, false);
  assert.equal(missingReceipt.receiptValid, false);

  const emptyReceipt = compareReceiptModelsWithSelection(domTwo, ["MODEL-SYN-01", "  "], 2);
  assert.equal(emptyReceipt.matches, false);
  assert.equal(emptyReceipt.receiptValid, false);
});

test("G2: verifyDomAssessmentMatchesExpected compares DOM assessment ID to expected start_ref", () => {
  const expectedId = "aa5cf7eb-1111-2222-3333-444444444444";
  const otherId = "bb6df8fc-0000-0000-0000-000000000000";
  const lineOk = `適合度評估 ${expectedId} · Profile 版本 v1`;
  const lineOther = `適合度評估 ${otherId} · Profile 版本 v1`;

  assert.equal(parseAssessmentIdFromDom(lineOk), expectedId);
  assert.equal(parseAssessmentIdFromDom("無效文字"), null);

  const ok = verifyDomAssessmentMatchesExpected(lineOk, expectedId);
  assert.equal(ok.matches, true);
  assert.equal(ok.domAssessmentId, expectedId);

  // Different assessment ID must fail.
  const wrong = verifyDomAssessmentMatchesExpected(lineOther, expectedId);
  assert.equal(wrong.matches, false);
  assert.equal(wrong.domAssessmentId, otherId);

  // Unparseable line, prefix-only mismatch, and empty expected ID must fail.
  assert.equal(verifyDomAssessmentMatchesExpected("評估資訊遺失", expectedId).matches, false);
  assert.equal(verifyDomAssessmentMatchesExpected(`適合度評估 ${expectedId.slice(0, 8)} · Profile 版本 v1`, expectedId).matches, false);
  assert.equal(verifyDomAssessmentMatchesExpected(lineOk, "").matches, false);
});

test("selectExecutionPlan selects exact batch scopes and rejects cross-batch, unknown, or broken orders", () => {
  assert.equal(selectExecutionPlan("uc01", SCOPES).length, 5);
  assert.deepEqual(selectExecutionPlan("uc01", SCOPES), SCOPES.uc01);
  assert.equal(selectExecutionPlan("uc01-uc07", SCOPES).length, 35);
  assert.throws(() => selectExecutionPlan("uc08-entry", SCOPES), /unknown scope/);
  assert.throws(() => selectExecutionPlan("uc08-uc14", SCOPES), /unknown scope/);

  const customScopes = {
    "batch-b-one": ["UC-08.entry"],
    "batch-b-pair": ["UC-09.return", "UC-10.entry"],
  };
  assert.deepEqual(selectExecutionPlan("batch-b-one", customScopes), ["UC-08.entry"]);
  assert.deepEqual(
    selectExecutionPlan("batch-b-pair", customScopes, ["UC-10.entry", "UC-09.return"]),
    ["UC-10.entry", "UC-09.return"],
  );
  assert.throws(() => selectExecutionPlan("uc01", customScopes), /unknown scope/);
  assert.throws(
    () => selectExecutionPlan("batch-b-pair", customScopes, ["UC-10.entry"]),
    /missing from executionOrder/,
  );
  assert.throws(
    () => selectExecutionPlan("batch-b-pair", customScopes, ["UC-10.entry", "UC-10.entry", "UC-09.return"]),
    /duplicate IDs/,
  );
});

test("rejects unexpected 4xx HTTP response on passed item while permitting expected=true negative check", () => {
  assert.deepEqual(findUnexpected4xx([{ method: "GET", path: "/api/v1/ok", status: 200 }]), []);
  assert.deepEqual(
    findUnexpected4xx([{ method: "POST", path: "/api/v1/x", status: 422, expected: true }]),
    [],
  );
  assert.equal(
    findUnexpected4xx([{ method: "POST", path: "/api/v1/x", status: 422 }]).length,
    1,
  );
  assert.equal(
    findUnexpected4xx([{ method: "GET", path: "/api/v1/x", status: 403, expected: false }]).length,
    1,
  );

  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01", ({ ops }) => {
      ops.items[0].http_responses.push({
        method: "POST",
        path: "/api/v1/subscriptions/applications",
        status: 422,
        request_body: { plan_id: "standard_member", preceding_contract_id: "bad-contract" },
      });
    });
    assert.ok(validateEvidenceBundle(ops, "uc01", SCOPES).some(e => e.includes("unexpected 4xx")));
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /unexpected 4xx/i);
  });

  withTemp(dir => {
    // UC-04.return sends an invalid preceding contract on purpose.
    const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops }) => {
      const denied = ops.items.find(i => i.id === "UC-04.return").http_responses.find(r => r.status === 422);
      Object.assign(denied, { if_match: '"1"', request_body: { plan_id: "standard_member", preceding_contract_id: "bad-contract" } });
    });
    assert.deepEqual(validateEvidenceBundle(ops, "uc01-uc07", SCOPES), []);
    const res = runVerify(dir, receiptHash, "uc01-uc07");
    assert.equal(res.status, 0, res.stderr || res.stdout);
  });
});

test("check-skip allows dual-batch Commit B READMEs when own README is included, and rejects sibling-only or extra files", () => {
  const SIBLING_README_REL = "tools/ux4-uat-operations-uc08-14/README.md";
  withTemp(repoDir => {
    const { shaA } = initSkipTestRepo(repoDir);
    writeRepoFile(repoDir, README_REL, makeReadmeFixture({ evidenceSha: shaA }));
    writeRepoFile(repoDir, SIBLING_README_REL, makeTriadReadme("DEV-8", DEV8_SCOPES["uc08-uc14"], shaA, "8".repeat(64), "UC-08.recovered", "UX5-DELIVERY"));
    git(repoDir, "add", README_REL, SIBLING_README_REL);
    git(repoDir, "commit", "-m", "Commit B both batch READMEs");
    const shaBoth = git(repoDir, "rev-parse", "HEAD");

    const summaryPath = join(repoDir, "summary-both.md");
    const ok = runCheckSkip(repoDir, shaBoth, ["--summary-file", summaryPath]);
    assert.equal(ok.skip, true, ok.reason);
    assert.deepEqual([...ok.changed_files].sort(), [README_REL, SIBLING_README_REL].sort());
    const summary = readFileSync(summaryPath, "utf8");
    assert.ok(summary.includes(README_REL));
    assert.ok(summary.includes(SIBLING_README_REL));
  });

  withTemp(repoDir => {
    const { shaA } = initSkipTestRepo(repoDir);
    writeRepoFile(repoDir, README_REL, makeReadmeFixture({ evidenceSha: shaA }));
    git(repoDir, "add", README_REL);
    git(repoDir, "commit", "-m", "Base with DEV-7 README");
    const shaWithRecord = git(repoDir, "rev-parse", "HEAD");

    writeRepoFile(repoDir, SIBLING_README_REL, "# only sibling touched\n");
    git(repoDir, "add", SIBLING_README_REL);
    git(repoDir, "commit", "-m", "Sibling only");
    const shaSiblingOnly = git(repoDir, "rev-parse", "HEAD");

    const siblingOnly = runCheckSkip(repoDir, shaSiblingOnly, ["--evidence-sha", shaWithRecord]);
    assert.equal(siblingOnly.skip, false);
    assert.match(siblingOnly.reason, /does not include/i);

    writeRepoFile(repoDir, README_REL, makeReadmeFixture({ evidenceSha: shaA }) + "\n<!-- note -->\n");
    writeRepoFile(repoDir, "docs/other.md", "extra\n");
    git(repoDir, "add", README_REL, "docs/other.md");
    git(repoDir, "commit", "-m", "Both plus extra doc");
    const shaExtra = git(repoDir, "rev-parse", "HEAD");

    const extra = runCheckSkip(repoDir, shaExtra, ["--evidence-sha", shaA]);
    assert.equal(extra.skip, false);
    assert.match(extra.reason, /non-README changes/i);
  });
});

test("DEV-10 pure readback helpers accept valid causal evidence and reject mismatches", () => {
  assert.equal(
    verifyUc01ReplayReadback({
      beforeCustomerId: "cust-1",
      afterCustomerId: "cust-1",
      searchRowCount: 1,
      beforeAnswersVersion: "questionnaire-v2",
      afterAnswersVersion: "questionnaire-v2",
      beforeAnswerSha: "a".repeat(64),
      afterAnswerSha: "a".repeat(64),
      replayMeta: { replay_status: 202, replay_outcome: "duplicate", replay_event_id: "ev-1", exchange: { request: { event_id: "ev-1" } }, customer_id: "cust-1" },
    }).ok,
    true,
  );
  assert.equal(
    verifyUc01ReplayReadback({
      beforeCustomerId: "cust-1",
      afterCustomerId: "cust-1",
      searchRowCount: 1,
      beforeAnswersVersion: "questionnaire-v2",
      afterAnswersVersion: "questionnaire-v2",
      beforeAnswerSha: "a".repeat(64),
      afterAnswerSha: "a".repeat(64),
      replayMeta: { replay_status: 202, replay_outcome: "quarantined", replay_event_id: "ev-1", exchange: { request: { event_id: "ev-1" } }, customer_id: "cust-1" },
    }).ok,
    false,
  );
  assert.equal(
    verifyUc01ReplayReadback({
      beforeCustomerId: "cust-1",
      afterCustomerId: "cust-2",
      searchRowCount: 2,
      beforeAnswersVersion: 2,
      afterAnswersVersion: 3,
      beforeAnswerSha: "a".repeat(64),
      afterAnswerSha: "b".repeat(64),
    }).ok,
    false,
  );

  assert.equal(
    verifyUc02PausedNoFallback({
      snapshotVersion: 4,
      priorApprovedVersion: 3,
      priorApprovedRef: "cat-v3",
      listingState: "paused",
      publishedListingVersion: null,
      memberVisibleBeforeApproveRefs: ["cat-v3"],
      memberVisibleAfterApproveRefs: ["cat-v4"],
      memberVisibleAfterPauseRefs: [],
      pausedRef: "cat-v4",
    }).ok,
    true,
  );
  // Codex #738 Finding 3 repro: older approved v2 left visible after pausing v3 MUST fail!
  assert.equal(
    verifyUc02PausedNoFallback({
      snapshotVersion: 3,
      priorApprovedVersion: 2,
      priorApprovedRef: "cat-v2",
      listingState: "paused",
      publishedListingVersion: null,
      memberVisibleBeforeApproveRefs: ["v2"],
      memberVisibleAfterApproveRefs: ["v3"],
      memberVisibleAfterPauseRefs: ["v2"],
      pausedRef: "v3",
    }).ok,
    false,
  );

  assert.equal(
    verifyUc03NoMatchReadback(uc03Evidence()).ok,
    true,
  );
  assert.equal(
    verifyUc03NoMatchReadback({ state: "eligible", candidatesCount: 1, domRowCount: 1, f10Blocked: false }).ok,
    false,
  );

  assert.equal(
    verifyUc04DelayedReadback({ legendflowState: "unknown", receiptRef: null, domSyncText: "同步結果未知" }).ok,
    true,
  );
  // Real DOM text rendered by frozen M for delayed LegendFlow sync.
  assert.equal(
    verifyUc04DelayedReadback({ legendflowState: "unknown", receiptRef: null, domSyncText: "待查原回執" }).ok,
    true,
  );
  assert.equal(
    verifyUc04DelayedReadback({ legendflowState: "unknown", receiptRef: null, domSyncText: "待查原回執（已完成）" }).ok,
    false,
  );
  assert.equal(
    verifyUc04DelayedReadback({ legendflowState: "unknown", receiptRef: null, domSyncText: "待查原回執 已收到合成回執" }).ok,
    false,
  );
  // Codex #738 Finding 2 repro: completed wording MUST fail delayed readback!
  assert.equal(
    verifyUc04DelayedReadback({ legendflowState: "unknown", receiptRef: null, domSyncText: "已完成" }).ok,
    false,
  );
  assert.equal(
    verifyUc04DelayedReadback({
      legendflowState: "acknowledged",
      receiptRef: "synthetic-legendflow:1",
      domSyncText: "已收到合成回執 synthetic-legendflow:1",
    }).ok,
    false,
  );

  assert.equal(
    verifyUc07FailedSigNoPublication({
      reportVersionId: "rv-1",
      signatureId: null,
      callbackStatus: "failed",
      callbackReceiptStatus: "accepted",
      publications: [{ report_version_id: "rv-other" }],
    }).ok,
    true,
  );
  assert.equal(
    verifyUc07FailedSigNoPublication({
      reportVersionId: "rv-1",
      signatureId: null,
      callbackStatus: "failed",
      callbackReceiptStatus: "quarantined",
      publications: [{ report_version_id: "rv-other" }],
    }).ok,
    false,
  );
  assert.equal(
    verifyUc07FailedSigNoPublication({
      reportVersionId: "rv-1",
      signatureId: "sig-1",
      callbackStatus: "failed",
      publications: [{ report_version_id: "rv-1" }],
    }).ok,
    false,
  );
});

test("DEV-10 verifier rejects forged passed causal fields while allowing historical not_run", () => {
  // UC-01.recovered forged passed with mismatched customer IDs
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01", ({ ops }) => {
      const target = ops.items.find(i => i.id === "UC-01.recovered");
      target.original_ids.after_customer_id = "cust-2";
    });
    assert.ok(validateEvidenceBundle(ops, "uc01", SCOPES).some(e => e.includes("UC-01.recovered")));
    const res = runVerify(dir, receiptHash, "uc01");
    assert.notEqual(res.status, 0);
  });

  // UC-01.recovered valid passed
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01");
    assert.deepEqual(validateEvidenceBundle(ops, "uc01", SCOPES), []);
    const res = runVerify(dir, receiptHash, "uc01");
    assert.equal(res.status, 0, res.stderr || res.stdout);
  });

  // UC-01.recovered historical not_run remains valid under integrity verify
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01", ({ ops, receipt }) => {
      const target = ops.items.find(i => i.id === "UC-01.recovered");
      target.status = "not_run";
      target.not_run_reason = "historical missing replay";
      target.missing_prerequisites = ["replay entrypoint"];
      receipt.item_statuses["UC-01.recovered"] = "not_run";
      receipt.summary.passed -= 1;
      receipt.summary.not_run += 1;
    });
    assert.deepEqual(validateEvidenceBundle(ops, "uc01", SCOPES), []);
    const res = runVerify(dir, receiptHash, "uc01");
    assert.equal(res.status, 0, res.stderr || res.stdout);
  });

  // Codex #738 Finding 2: replacing UI/HTTP/assertions with unrelated click + GET /unrelated + unrelated=true MUST fail!
  for (const targetId of ["UC-01.recovered", "UC-02.recovered", "UC-04.exception", "UC-07.return"]) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops }) => {
        const it = ops.items.find(i => i.id === targetId);
        it.ui_interactions = [{ type: "click", target: "unrelated button" }];
        it.http_responses = [{ method: "GET", path: "/unrelated", status: 200 }];
        it.assertions = [{ check: "unrelated", passed: true, expected: true, actual: true }];
        if (targetId === "UC-01.recovered") {
          delete it.original_ids.replay_status;
          delete it.original_ids.event_version;
          delete it.original_ids.answer_sha256;
        } else if (targetId === "UC-02.recovered") {
          delete it.original_ids.catalog_id_v1;
          delete it.original_ids.catalog_id_v2;
        } else if (targetId === "UC-04.exception") {
          it.original_ids.receipt_ref = "completed";
        } else if (targetId === "UC-07.return") {
          delete it.original_ids.signature_request_id;
          delete it.original_ids.model_report_version_id;
          delete it.original_ids.model_signature_id;
        }
      });
      assert.ok(validateEvidenceBundle(ops, "uc01-uc07", SCOPES).some(e => e.includes(targetId)), `${targetId} should be rejected by JS`);
      const res = runVerify(dir, receiptHash, "uc01-uc07");
      assert.notEqual(res.status, 0, `${targetId} should be rejected by Python`);
    });
  }

  // UC-07.return quarantined receipt status MUST fail even with HTTP 202
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops }) => {
      ops.items.find(i => i.id === "UC-07.return").original_ids.callback_receipt_status = "quarantined";
    });
    assert.ok(validateEvidenceBundle(ops, "uc01-uc07", SCOPES).some(e => e.includes("UC-07.return")));
    assert.notEqual(runVerify(dir, receiptHash, "uc01-uc07").status, 0);
  });

  // UC-02.recovered, UC-04.exception, UC-07.return forged passed rejected
  for (const [badId, mutate] of [
    ["UC-02.recovered", it => { it.original_ids.paused_published_listing_version = 2; }],
    ["UC-02.recovered", it => { it.original_ids.version = 9; }],
    ["UC-02.recovered", it => { it.http_responses.filter(r => r.method === "POST").at(-1).request_body.action = "compliance_approved"; }],
    ["UC-04.exception", it => { it.original_ids.legendflow_state = "acknowledged"; }],
    ["UC-07.return", it => { it.original_ids.publications_for_version = 1; }],
  ]) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops }) => {
        mutate(ops.items.find(i => i.id === badId));
      });
      assert.ok(validateEvidenceBundle(ops, "uc01-uc07", SCOPES).some(e => e.includes(badId)));
      const res = runVerify(dir, receiptHash, "uc01-uc07");
      assert.notEqual(res.status, 0);
    });
  }

  // PR #749 Group 6 regression suite (JS & Python must both reject!)
  const g6Cases = [
    ["UC-07.return", "borrow UC-07.exception IDs", (ops) => {
      const ret = ops.items.find(i => i.id === "UC-07.return");
      const exc = ops.items.find(i => i.id === "UC-07.exception");
      exc.original_ids.version_id = "00000000-0000-4000-8000-000000000091";
      exc.original_ids.signature_id = "00000000-0000-4000-8000-000000000092";
      ret.original_ids.model_report_version_id = exc.original_ids.version_id;
      ret.original_ids.model_signature_id = exc.original_ids.signature_id;
    }],
    ["UC-07.entry", "UC-07.entry not_run blocks UC-07.return", (ops, receipt) => {
      const en = ops.items.find(i => i.id === "UC-07.entry");
      en.status = "not_run";
      en.not_run_reason = "cleared";
      en.missing_prerequisites = ["missing"];
      en.assertions = [];
      receipt.item_statuses["UC-07.entry"] = "not_run";
      receipt.summary.passed -= 1;
      receipt.summary.not_run += 1;
    }],
    ["UC-01.recovered", "replay_event_id missing", (ops) => {
      ops.items.find(i => i.id === "UC-01.recovered").original_ids.replay_event_id = "missing";
    }],
    ["UC-01.recovered", "replay_event_id equals registration_id", (ops) => {
      const ids = ops.items.find(i => i.id === "UC-01.recovered").original_ids;
      ids.replay_event_id = ids.registration_id;
    }],
    ["UC-04.exception", "contract_id equals application_id", (ops) => {
      const ids = ops.items.find(i => i.id === "UC-04.exception").original_ids;
      ids.contract_id = ids.application_id;
    }],
    ["UC-07.return", "3 IDs reuse report_version_id", (ops) => {
      const ids = ops.items.find(i => i.id === "UC-07.return").original_ids;
      ids.signature_request_id = ids.callback_receipt_id = ids.callback_event_id = ids.report_version_id;
    }],
    ["UC-02.recovered", "POST missing evidence_ref", (ops) => {
      for (const r of ops.items.find(i => i.id === "UC-02.recovered").http_responses) {
        if (r.method === "POST") delete r.request_body.evidence_ref;
      }
    }],
    ["UC-02.normal", "3 POST actions all pause", (ops) => {
      for (const r of ops.items.find(i => i.id === "UC-02.normal").http_responses) {
        if (r.method === "POST") r.request_body.action = "pause";
      }
    }],
    ["UC-04.exception", "matrix metadata mismatch", (ops) => {
      Object.assign(ops.items.find(i => i.id === "UC-04.exception"), { frame: "F99", role: "nobody", action: "fake", expected: "fake", start_ref: "fake.ref" });
    }],
    ["UC-03.exception", "empty roles/screenshots/metrics 500", (ops) => {
      const it = ops.items.find(i => i.id === "UC-03.exception");
      it.roles_used = [];
      it.screenshots.before = it.screenshots.after = null;
      it.screenshots.extra = [];
      for (const r of it.http_responses) {
        if (r.path === "/api/v1/portfolio-matching/metrics") r.status = 500;
      }
    }],
    ["UC-03.exception", "missing reason_label and reason_visible", (ops) => {
      const it = ops.items.find(i => i.id === "UC-03.exception");
      delete it.original_ids.historical_no_match_reason_label;
      it.assertions = it.assertions.filter(a => a.check !== "historical_no_match_reason_visible");
    }],
    ...["UC-01.entry", "UC-02.exception", "UC-02.normal", "UC-04.normal", "UC-07.entry", "UC-07.normal"].map(ctrlId => [
      ctrlId, "control unrelated assertion", (ops) => {
        ops.items.find(i => i.id === ctrlId).assertions = [{ check: "unrelated", passed: true, expected: true, actual: true }];
      },
    ]),
  ];
  for (const [targetId, label, mut] of g6Cases) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops, receipt }) => mut(ops, receipt));
      const jsErrs = validateEvidenceBundle(ops, "uc01-uc07", SCOPES);
      assert.ok(jsErrs.length > 0, `JS should reject G6 ${targetId} ${label}`);
      const res = runVerify(dir, receiptHash, "uc01-uc07");
      assert.notEqual(res.status, 0, `Python should reject G6 ${targetId} ${label}`);
    });
  }

  // Values another item read on its own page visit: changing either side must fail in JS and Python.
  for (const [badId, changedId, change] of [
    ["UC-01.recovered", "UC-01.recovered", { answer_sha256: "e".repeat(64) }],
    ["UC-01.recovered", "UC-01.recovered", { event_version: 93 }],
    ["UC-01.recovered", "UC-01.recovered", { replay_outcome: "validated" }],
    ["UC-01.recovered", "UC-01.entry", { answer_sha256: "e".repeat(64) }],
    ["UC-01.recovered", "UC-01.entry", { event_version: 99 }],
    ["UC-02.recovered", "UC-02.recovered", { catalog_id_v1: "cat-other" }],
    ["UC-02.recovered", "UC-02.recovered", { catalog_id_v2: "cat-other" }],
    ["UC-02.recovered", "UC-02.recovered", { catalog_id_v1: "cat-v2", catalog_id_v2: "cat-v1" }],
    ["UC-02.recovered", "UC-02.recovered", { portfolio_ref: "pantheon-model-portfolio-001" }],
    ["UC-04.exception", "UC-04.exception", { contract_id: "00000000-0000-4000-8000-000000000044" }],
  ]) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops }) => {
        const changed = ops.items.find(i => i.id === changedId);
        Object.assign(changed.original_ids, change);
        if (changedId === "UC-01.entry") Object.assign(changed.http_responses.at(-1).response_body, change);
        if (changedId === "UC-01.entry" && "answer_sha256" in change) {
          changed.assertions.find(a => a.check === "questionnaire_hash_sha256").actual = change.answer_sha256;
        }
        if (changedId === "UC-01.entry" && "event_version" in change) {
          changed.assertions.find(a => a.check === "state_and_version_visible").actual = `附件無法讀取 · 來源版次 ${change.event_version}`;
        }
      });
      const label = `${changedId} ${JSON.stringify(change)}`;
      assert.ok(validateEvidenceBundle(ops, "uc01-uc07", SCOPES).some(e => e.startsWith(`${badId}:`)), `JS should reject ${label}`);
      const res = runVerify(dir, receiptHash, "uc01-uc07");
      assert.notEqual(res.status, 0, `Python should reject ${label}`);
      assert.match(res.stderr, new RegExp(badId.replace(".", "\\.")), label);
    });
  }

  // A recovered item has nothing to compare with once its control did not pass.
  withTemp(dir => {
    const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops, receipt }) => {
      const it = ops.items.find(i => i.id === "UC-02.normal");
      it.status = "not_run";
      it.not_run_reason = "control not exercised";
      it.missing_prerequisites = ["catalog v2 review"];
      receipt.item_statuses[it.id] = "not_run";
      receipt.summary.passed -= 1;
      receipt.summary.not_run += 1;
    });
    assert.ok(validateEvidenceBundle(ops, "uc01-uc07", SCOPES).some(e => e.includes("while control UC-02.normal is not_run")));
    const res = runVerify(dir, receiptHash, "uc01-uc07", ["--allow-item-failures"]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /while control UC-02\.normal is 'not_run'/);
  });

  // Codex #738 Finding 1: --verify --allow-item-failures rejects wrong --runner-sha B
  withTemp(dir => {
    const { receiptHash } = buildBundle(dir, "uc01", ({ receipt }) => {
      receipt.runner_sha = "1".repeat(40);
    });
    const wrongRunner = runVerify(dir, receiptHash, "uc01", ["--allow-item-failures", "--runner-sha", "2".repeat(40)]);
    assert.notEqual(wrongRunner.status, 0);
    assert.match(wrongRunner.stderr, /runner_sha mismatch/i);
    const rightRunner = runVerify(dir, receiptHash, "uc01", ["--allow-item-failures", "--runner-sha", "1".repeat(40)]);
    assert.equal(rightRunner.status, 0, rightRunner.stderr || rightRunner.stdout);
  });
});

test("DEV-10 items need the recorded operation, not only passed flags", () => {
  const byCheck = (item, check) => item.assertions.find(a => a.check === check);
  const swap = (item, make) => {
    item.http_responses = make(item.http_responses);
  };
  const memberRead = r => r.path === "/api/v1/member/catalog/portfolios";
  const normalApp = "00000000-0000-4000-8000-000000000043";
  for (const [id, label, mutate] of [
    ["UC-01.recovered", "only the search click", it => { it.ui_interactions = [{ type: "click", target: "搜尋" }]; }],
    ["UC-01.recovered", "another customer searched", it => { it.ui_interactions[0].detail = "00000000-0000-0000-0000-000000000009"; }],
    ["UC-01.recovered", "receipt read returned 500", it => { byCheck(it, "replay_receipt_get_200").actual = 500; }],
    ["UC-01.recovered", "receipt opened before the customer", it => swap(it, rows => [rows[0], rows[1], rows[3], rows[2]])],
    ["UC-02.recovered", "all member reads before approval", it => swap(it, rows => [
      ...rows.filter(memberRead), ...rows.filter(r => !memberRead(r)),
    ])],
    ["UC-02.recovered", "member still saw the old version", it => { byCheck(it, "member_hidden_after_pause").actual = ["cat-v3"]; }],
    ["UC-02.recovered", "snapshot 88 against a v4 screen", it => {
      Object.assign(it.original_ids, { snapshot_version: 88, approved_published_listing_version: 88, prior_approved_snapshot_version: 87 });
    }],
    ["UC-02.recovered", "snapshot 88 everywhere except the row", it => {
      Object.assign(it.original_ids, { snapshot_version: 88, approved_published_listing_version: 88, prior_approved_snapshot_version: 87 });
      for (const step of it.ui_interactions) step.target = step.target.replace("(v4 ", "(v88 ");
      for (const a of it.assertions) a.check = a.check.replace("catalog_v4_", "catalog_v88_");
    }],
    ["UC-02.recovered", "unrelated review reasons", it => { it.http_responses.find(r => r.method === "POST").request_body.reason_code = "other"; }],
    ["UC-04.exception", "looked up the normal application", it => { it.ui_interactions[0].detail = normalApp; }],
    ["UC-04.exception", "another state on screen", it => { byCheck(it, "delayed_sync_not_completed").actual.dom = "待確認其他申辦"; }],
    ["UC-07.return", "publication exists", it => {
      byCheck(it, "failed_sig_creates_no_publication").actual = { ok: false, publicationsForVersion: 1, reasons: ["published"] };
    }],
    ["UC-07.return", "control row is the failed version", it => {
      byCheck(it, "signed_control_visible").actual += ` 報告版本 ${it.original_ids.report_version_id}`;
    }],
    ...["UC-01.recovered", "UC-02.recovered", "UC-04.exception", "UC-07.return"].flatMap(target => [
      [target, "keeps missing prerequisites", it => { it.missing_prerequisites = ["still missing"]; }],
      [target, "keeps a skip reason", it => { it.not_run_reason = "not exercised"; }],
      [target, "hides a 5xx", it => { it.http_responses.push({ method: "GET", path: "/api/v1/catalog/portfolios", status: 503 }); }],
      [target, "adds an unrelated click", it => { it.ui_interactions.push({ type: "click", target: "無關" }); }],
    ]),
    // The control items must have performed their own reads too.
    ...["UC-01.entry", "UC-02.exception", "UC-02.normal", "UC-04.normal"].flatMap(control => [
      [control, "control has an unrelated click", it => { it.ui_interactions = [{ type: "click", target: "無關" }]; }],
      [control, "control has an unrelated GET", it => { it.http_responses = [okGet("/api/v1/unrelated")]; }],
    ]),
  ]) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops }) => {
        mutate(ops.items.find(i => i.id === id));
      });
      assert.ok(validateEvidenceBundle(ops, "uc01-uc07").some(e => e.startsWith(`${id}:`)), `JS should reject ${id} ${label}`);
      const res = runVerify(dir, receiptHash, "uc01-uc07", ["--allow-item-failures"]);
      assert.equal(res.status, 1, `Python should reject ${id} ${label}`);
      assert.match(res.stderr, new RegExp(id.replace(".", "\\.")), label);
    });
  }
});

test("DEV-10 values must match the screen text and the response read for the same item", () => {
  const byCheck = (it, check) => it.assertions.find(a => a.check === check);
  const show = (check, value) => it => { byCheck(it, check).actual = value; };
  const swapText = (check, from, to) => it => { byCheck(it, check).actual = byCheck(it, check).actual.replace(from, to); };
  const respond = (path, change) => it => {
    const rows = it.http_responses.filter(r => r.path.endsWith(path) && r.response_body);
    assert.ok(rows.length, path);
    rows.forEach(r => change(r.response_body));
  };
  const other = "00000000-0000-4000-8000-0000000000ee";
  for (const [id, label, mutate] of [
    // Screen text that contradicts its own check, the #738 counterexamples first.
    ["UC-02.exception", "listed", show("not_published", "已上架")],
    ["UC-02.exception", "listed at the end of the row", swapText("not_published", "尚未上架", "已上架")],
    ["UC-02.exception", "not quarantined", show("quarantined_state", "已核准")],
    ["UC-02.exception", "verified performance", swapText("performance_unverified_in_details", "未驗證", "已驗證")],
    ["UC-02.normal", "listed after the product review", show("after_product_not_published", "approved / 已上架")],
    ["UC-02.normal", "listed after the research review", show("after_research_not_published", "approved / 已上架")],
    ["UC-04.normal", "unsigned", show("signature_verified", "未驗證")],
    ["UC-04.normal", "another total", show("fixed_total_matches", "1.00 TWD")],
    ["UC-04.normal", "payment pending", it => { byCheck(it, "acceptance_effective_entitlement_separate").actual["財會收款"] = "待確認"; }],
    ["UC-07.entry", "another decision", show("decision_event_matches", `${other} · ${"a".repeat(64)}`)],
    ["UC-07.normal", "zero bundle hash", show("sign_bundle_hash_matches", "0".repeat(64))],
    ["UC-07.normal", "zero content hash", show("sign_content_hash_matches", "0".repeat(64))],
    ["UC-07.normal", "withdrawn", swapText("publication_state_and_audience", "published", "withdrawn")],
    ["UC-07.normal", "undelivered summary", swapText("delivery_summary_unique_delivered", "已送達 1", "已送達 0")],
    ["UC-07.normal", "failed delivery row", swapText("target_row_delivered_in_dom", "已送達", "失敗（可重試）")],
    ["UC-03.exception", "historical read returned 500", show("historical_no_match_get_200", 500)],
    // An event, receipt or request that belongs to another record.
    ["UC-01.recovered", "event of another callback", it => { it.original_ids.replay_event_id = dev10EventId("uc07-failed-callback", other); }],
    ["UC-01.recovered", "event of another receipt in both places", it => {
      it.original_ids.replay_event_id = it.original_ids.replay_exchange.request.event_id = dev10EventId("uc01-replay", other, 2);
    }],
    ["UC-01.recovered", "no exchange", it => { delete it.original_ids.replay_exchange; }],
    ["UC-07.return", "another signature request", it => { it.original_ids.signature_request_id = other; }],
    ["UC-07.return", "another signature request in both places", it => {
      it.original_ids.signature_request_id = it.original_ids.callback_exchange.request.signature_request_id = other;
    }],
    ["UC-07.return", "another callback receipt", it => { it.original_ids.callback_receipt_id = other; }],
    ["UC-04.exception", "another contract", it => { it.original_ids.contract_id = other; }],
    // The response alone says something else.
    ["UC-01.entry", "receipt was read again as validated", respond("000000000011", b => { b.state = "validated"; })],
    ["UC-02.exception", "listing is approved", respond("/catalog/portfolios", b => { b.items[0].listing_state = "approved"; })],
    ["UC-02.normal", "approval changed nothing", respond("/reviews", b => { b.listing_state = "pending_research"; })],
    ["UC-02.recovered", "pause kept the listing", respond("/reviews", b => { b.published_listing_version = 4; })],
    ["UC-04.normal", "payment is pending", respond("000000000043", b => { b.payment.state = "pending"; })],
    ["UC-04.exception", "receipt arrived", respond("000000000041", b => { b.legendflow.receipt = { receipt_ref: "receipt-2" }; })],
    ["UC-07.return", "signed after all", respond("000000000071", b => { b.signature_id = other; })],
    ["UC-07.return", "failed version was published", respond("/publications", b => { b.items.push({ ...b.items[0], report_version_id: "00000000-0000-4000-8000-000000000071" }); })],
    ["UC-03.exception", "historical evaluation has candidates", it => { it.http_responses.filter(r => r.path.endsWith("portfolio-matching"))[1].response_body.candidates = [{}]; }],
    ["UC-04.exception", "no response kept", it => { delete it.http_responses[0].response_body; }],
    // Requests the product would refuse.
    ["UC-02.normal", "review without a reason", it => { delete it.http_responses[0].request_body.reason_code; }],
    ["UC-02.normal", "undeclared field", it => { it.http_responses[0].request_body.force = true; }],
  ]) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops }) => mutate(ops.items.find(i => i.id === id)));
      assert.ok(validateEvidenceBundle(ops, "uc01-uc07", SCOPES).some(e => e.startsWith(`${id}:`)), `JS should reject ${id} ${label}`);
      const res = runVerify(dir, receiptHash, "uc01-uc07", ["--allow-item-failures"]);
      assert.equal(res.status, 1, `Python should reject ${id} ${label}`);
      assert.match(res.stderr, new RegExp(id.replace(".", "\\.")), label);
    });
  }
});

test("request contracts and event IDs are the same in JS and Python", () => {
  const python = code => {
    const res = spawnSync("python3", ["-B", "-c", `import json, sys; sys.path.insert(0, ${JSON.stringify(HERE)}); import run_operations as ro; ${code}`], { encoding: "utf8" });
    assert.equal(res.status, 0, res.stderr);
    return JSON.parse(res.stdout);
  };
  assert.deepEqual(python("print(json.dumps(ro.WRITE_CONTRACTS))"), JSON.parse(JSON.stringify(WRITE_CONTRACTS)));
  assert.equal(python('print(json.dumps(ro.dev10_event_id("uc01-replay", "收件", 2)))'), dev10EventId("uc01-replay", "收件", 2));
  const uuid = "00000000-0000-4000-8000-000000000001";
  const due = "2027-01-14T00:00:00.000Z";
  const post = (path, request_body, status = 200) => ({ method: "POST", path: `/api/v1${path}`, status, request_body });
  const claim = { owner_id: uuid, action_type: "call", due_at: due, reason_code: "claimed_from_workbench" };
  const settings = { maturity_days: 7, minimum_sample: 3, minimum_signals: 0 };
  const checklist = { source_confirmed: true, figures_confirmed: true, risks_confirmed: true };
  const without = (body, ...keys) => Object.fromEntries(Object.entries(body).filter(([key]) => !keys.includes(key)));
  const draft = { action: "draft", number: 2, effective_from: due, settings };
  const trade = { kind: "trade_declaration", effective_at: due, details: { period: "2026-12", instruments: ["TWSE:2330"] }, reason: "r", evidence_id: uuid };
  const upload = { filename: "a.md", content: "a", change_summary: "a", signal_text: "a" };
  const review = { review_type: "professional", disposition: "approve", note: "n", checklist };
  const cases = [
    [true, post(`/crm/opportunities/${uuid}/next-actions`, claim, 201)],
    [false, post(`/crm/opportunities/${uuid}/next-actions`, without(claim, "action_type", "due_at"), 201)],
    [false, post(`/crm/opportunities/${uuid}/next-actions`, { ...claim, action_type: "協助完成申辦" }, 201)],
    [true, post("/crm/sources/S01/rules", draft)],
    [false, post("/crm/sources/S01/rules", without(draft, "effective_from", "settings"))],
    [false, post("/crm/sources/S01/rules", { ...draft, settings: { ...settings, maturity_days: 0 } })],
    [true, post("/crm/sources/S01/rules", { action: "approve", number: 2 })],
    [false, post("/crm/sources/S01/rules", { action: "approve", number: 2, settings })],
    [true, post(`/people/work-items/${uuid}/actions`, { action: "recuse", reason: "r", evidence_id: uuid })],
    [false, post(`/people/work-items/${uuid}/actions`, { action: "recuse", evidence_id: uuid })],
    [false, post(`/people/work-items/${uuid}/actions`, { action: "assign", reason: "r", evidence_id: uuid })],
    [true, post(`/people/staff/${uuid}/changes`, trade, 201)],
    [false, post(`/people/staff/${uuid}/changes`, without(trade, "effective_at"), 201)],
    [false, post(`/people/changes/${uuid}/decision`, { decision: "approve" })],
    [true, post(`/review-cases/${uuid}/research-versions`, upload, 201)],
    [false, post(`/review-cases/${uuid}/research-versions`, { filename: "a.md" }, 201)],
    [true, post(`/review-cases/${uuid}/research-versions/${uuid}/review`, review, 201)],
    [false, post(`/review-cases/${uuid}/research-versions/${uuid}/review`, without(review, "note", "checklist"), 201)],
    [false, post(`/review-cases/${uuid}/research-versions/${uuid}/review`, { ...review, checklist: { ...checklist, risks_confirmed: 1 } }, 201)],
    [true, post("/subscriptions/applications", { plan_id: "standard_member", preceding_contract_id: "bad-contract" }, 422)],
    [false, post("/subscriptions/applications", { plan_id: "standard_member", preceding_contract_id: "bad-contract" }, 201)],
    [false, post("/unknown", {})],
    [true, { method: "GET", path: "/api/v1/unknown", status: 200 }],
  ];
  const verdicts = python(`print(json.dumps([ro.write_contract_error(r) is None for r in json.loads(${JSON.stringify(JSON.stringify(cases.map(([, r]) => r)))})]))`);
  for (const [i, [accepted, response]] of cases.entries()) {
    assert.equal(writeContractError(response) === null, accepted, `JS ${i} ${JSON.stringify(response)}`);
    assert.equal(verdicts[i], accepted, `Python ${i} ${JSON.stringify(response)}`);
  }
});

test("only the fields a screen reads are kept, and only from a successful response", () => {
  const raw = body => Buffer.from(JSON.stringify(body));
  const keep = (path, body, status = 200) => projectResponse(`/api/v1${path}`, status, raw(body));
  assert.deepEqual(keep("/crm/opportunities/1", { id: "1", version: 2, tenant_id: "t", state: "open" }),
    { id: "1", customer_id: null, owner_id: null, type: null, state: "open", version: 2, converted_at: null });
  assert.deepEqual(keep("/publications", { items: [] }), { items: [] });
  const cohort = { offer: "o", rule_number: 1, opportunity_ids: ["1"], salespeople: [{ owner_id: "p", valid_demand: 9 }], assigned_from: "x" };
  const [kept] = keep("/crm/sources/S01/cohorts", { source: "S01", cohorts: [cohort], comparisons: [] }).cohorts;
  assert.deepEqual([kept.opportunity_ids, kept.salespeople[0].owner_id, "assigned_from" in kept, "valid_demand" in kept.salespeople[0]], [["1"], "p", false, false]);
  assert.deepEqual(keep("/analytics/metrics", { mode: "module_data", metrics: [{ id: "renewal_rate", groups: [] }, { id: "valid_delivery_rate" }] }).metrics.map(m => m.id), ["renewal_rate"]);
  assert.equal(keep("/publications", { detail: "denied" }, 403), undefined);
  assert.equal(projectResponse("/api/v1/publications", 200, undefined), undefined);
  for (const text of ["", "not json", "null"]) assert.equal(projectResponse("/api/v1/publications", 200, Buffer.from(text)), undefined, text);
  assert.equal(keep("/customers", { items: [{ name: "x" }] }), undefined);
});

test("UC-03.exception handoff keeps the F03 readbacks its reason claims", () => {
  for (const [label, mutate] of [
    ["no original IDs", it => { it.original_ids = {}; }],
    ["no denied customer", it => { delete it.original_ids.no_match_customer_id; }],
    ["blank zero counts", it => { it.original_ids.current_no_match_dom_rows = null; }],
    ["no screen readbacks", it => { it.assertions = []; }],
    ["no lookups", it => { it.ui_interactions = []; }],
    ["no reads", it => { it.http_responses = []; }],
    ["another reason", it => { it.not_run_reason = "未執行"; }],
  ]) {
    withTemp(dir => {
      const { ops, receiptHash } = buildBundle(dir, "uc01-uc07", ({ ops }) => {
        mutate(ops.items.find(i => i.id === "UC-03.exception"));
      });
      assert.ok(validateEvidenceBundle(ops, "uc01-uc07").some(e => e.startsWith("UC-03.exception:")), `JS should reject ${label}`);
      const res = runVerify(dir, receiptHash, "uc01-uc07");
      assert.equal(res.status, 1, `Python should reject ${label}`);
      assert.match(res.stderr, /UC-03\.exception/, label);
    });
  }
});

test("UC-07.return needs a complete negative result and the signed model control", () => {
  const failed = {
    report_version_id: "unsigned", report_id: "report", signature_request_id: "request",
    callback_http_status: 202, callback_status: "failed",
    callback_receipt_status: "accepted", callback_receipt_id: "rcpt-1",
    callback_event_id: "ev-cb-1", callback_audit_reason: "provider_verification_failed",
    publications_for_version: 0, version: 8, version_number: 1,
  };
  const version = { id: "unsigned", report_id: "report", version: 8, version_number: 1,
    signature_id: null, state: "ready_to_sign" };
  const model = { version: "signed", signature: "existing", publication: "publication" };
  const row = { id: "publication", report_version_id: "signed", signature_id: "existing", state: "published" };
  const page = { items: [row], total_estimate: 1, next_cursor: null };
  const verify = (v = {}, p = {}, f = {}) =>
    checkUc07Readback({ ...failed, ...f }, { ...version, ...v }, model, { ...page, ...p });
  assert.equal(verify().publicationsForVersion, 0);
  for (const v of [{ id: "other" }, { version: 7 }, { signature_id: "present" },
    { signature_id: undefined }, { state: "signed" }, { report_id: "different" }]) {
    assert.throws(() => verify(v));
  }
  for (const p of [{ items: undefined }, { items: [], total_estimate: 0 }, { next_cursor: "more" },
    { total_estimate: 2 }, { items: [row, row], total_estimate: 2 },
    { items: [{ ...row, signature_id: "other" }] },
    { items: [row, { ...row, id: "new", report_version_id: "unsigned" }], total_estimate: 2 }]) {
    assert.throws(() => verify({}, p));
  }
  for (const f of [{ callback_http_status: 200 }, { callback_status: "verified" }, { callback_receipt_status: "quarantined" }, { callback_audit_reason: "signature_payload_mismatch" }, { signature_request_id: "" }]) {
    assert.throws(() => verify({}, {}, f));
  }
});

test("DEV-10 PR #738 regression guards in operations run_operations.py", () => {
  const pySrc = readFileSync(RUN_OPERATIONS, "utf8");
  // UC-03.exception uses real M03 not_suitable assessment (no _nm_read monkeypatch)
  assert.ok(pySrc.includes("def _create_real_no_match_customer("));
  assert.ok(!pySrc.includes("def _nm_read("));
  // UC-07.return uses shared model lineage so analyst-signer gets HTTP 200
  assert.ok(pySrc.includes('params={"portfolio_kind": "model"}'));
  assert.ok(pySrc.includes('seeder.call("analyst-signer", "GET", f"/report-versions/{rv_id}", expect=(200,))'));
  // UC-12.normal + UC-12.exception boundary: 2 signals -> denominator=2 > 0 & insufficient_sample
  assert.ok(pySrc.includes("for idx in range(2):"));
  assert.ok(pySrc.includes('cohorts[0].get("data_completeness") == "insufficient_sample"'));
});

test("DEV-10 UC-03 keeps the upgrade assessment tied to its own application", () => {
  const pySrc = readFileSync(RUN_OPERATIONS, "utf8");
  const start = pySrc.indexOf("def prepare_dev10_operations_fixture(");
  const end = pySrc.indexOf("def serve_operations_scenario(", start);
  assert.ok(start >= 0 && end > start);
  const fixture = pySrc.slice(start, end);
  // Supplement the API checks. A matching screen ID alone cannot prove ownership.
  assert.doesNotMatch(fixture, /(?:records\[["']upgrade["']\]|original)\[["']assessment["']\]\s*=(?!=)/);
  assert.ok(fixture.includes('delayed_app != records["upgrade"]["application_id"]'));
  assert.ok(fixture.includes('original = records["upgrade"]'));
  assert.ok(fixture.includes(`"/suitability-assessments/{original['assessment']}"`));
  assert.ok(fixture.includes('staff_match["assessment_ref"] == assessment["id"] == original["assessment"]'));
  assert.ok(fixture.includes('assessment["application_id"] == original["application_id"]'));
  assert.ok(fixture.includes('assessment["customer_id"] == std_info["customer_id"]'));
  assert.ok(fixture.includes('len(eligible) == 2 and set(eligible) == set(original["models"])'));
  assert.ok(fixture.includes('c["market"] == "US" and c["state"] == "excluded"'));
  assert.ok(fixture.includes('c["reason"] == "market_restricted" and c["offer"] is None'));
});


const DENIED = {
  customer: "00000000-0000-4000-8000-000000000003",
  application: "00000000-0000-4000-8000-000000000004",
  assessment: "00000000-0000-4000-8000-000000000005",
};

function uc03Evidence() {
  const fixture = {
    customer_id: DENIED.customer, application_id: DENIED.application, assessment_ref: DENIED.assessment,
    state: "no_match", reason: "suitability_denied", candidates_count: 0,
    evaluation_version: 2, rule_version: "rule-v1",
  };
  const assessment = {
    customer_id: DENIED.customer, application_id: DENIED.application, id: DENIED.assessment, state: "not_suitable",
  };
  const matching = {
    assessment_ref: DENIED.assessment, state: "no_match", reason: "suitability_denied",
    evaluation_version: 2, rule_version: "rule-v1", stale: false, candidates: [],
  };
  const dom = {
    customerId: DENIED.customer, heading: "無匹配", reason: "適合度未通過，停止推薦",
    assessmentText: `適合度評估 ${DENIED.assessment} · Profile 版本 1`,
    versionText: "評估 2 · 合成時間 · rule-v1", current: true, rowCount: 0,
  };
  return { fixture, assessment, matching, dom };
}

test("UC-03 accepts only an authenticated current GET for the exact customer", () => {
  const origin = "https://fixture.invalid";
  const path = `/api/v1/customers/${DENIED.customer}/portfolio-matching`;
  const match = matchUc03Current(origin, path);
  const current = new URL(path, origin);
  const historical = new URL(current);
  historical.searchParams.set("evaluation_version", "2");
  const response = (url, method = "GET", authorized = true) => ({
    url: () => url.href, request: () => ({ method: () => method, headers: () => ({ authorization: authorized }) }),
  });
  assert.equal(match(response(current)), true);
  for (const wrong of [response(historical), response(current, "POST"), response(current, "GET", false),
    response(new URL(path.replace(DENIED.customer, "other"), origin)), response(new URL(path, "https://other.invalid"))]) {
    assert.equal(match(wrong), false);
  }
});

test("UC-03 rejects a mismatched assessment, stale API or stale no-match DOM", () => {
  const mismatches = {
    fixture: [{ application_id: undefined }, { assessment_ref: "" }, { candidates_count: 1 }, { state: "eligible" }],
    assessment: [{ id: "previous" }, { customer_id: "other" }, { application_id: "prior" }, { state: "suitable" }],
    matching: [{ assessment_ref: "other" }, { assessment_ref: null }, { state: "suitability_denied" },
      { state: "eligible" }, { reason: "no_eligible_listing" }, { stale: true }, { stale: undefined },
      { evaluation_version: 1 }, { rule_version: "old" }, { candidates: {} }, { candidates: [{}] }],
    dom: [{ customerId: "other" }, { heading: "符合資格" }, { reason: "目前沒有可推薦的組合" },
      { assessmentText: "適合度評估 assessment-old · Profile 版本 1" }, { current: false },
      { versionText: "評估 20 · 合成時間 · rule-v1" }, { versionText: "評估 2 · 合成時間 · old" }, { rowCount: 1 }],
  };
  for (const [section, cases] of Object.entries(mismatches)) {
    for (const change of cases) {
      const evidence = uc03Evidence();
      Object.assign(evidence[section], change);
      assert.equal(verifyUc03NoMatchReadback(evidence).ok, false, section + " " + Object.keys(change)[0]);
    }
  }
});

test("UC-03 reviewer readback and any persona flag leave F10 not_run", () => {
  for (const flag of [true, false, null, undefined, "true", 1]) {
    const evidence = uc03Evidence();
    evidence.fixture.f10_member_persona_available = flag;
    const item = { original_ids: { customer_id: "standard" } };
    const ctx = {
      item,
      check(name, ok) { assert.ok(ok, name); },
      setNotRun(reason, missing) {
        assert.match(reason, /F10/);
        assert.ok(missing.length);
        item.status = "not_run";
      },
    };
    recordUc03NoMatch(ctx, evidence);
    assert.equal(item.status, "not_run");
    assert.equal(item.original_ids.customer_id, "standard");
    assert.equal(item.original_ids.no_match_customer_id, evidence.assessment.customer_id);
    assert.equal(item.original_ids.no_match_assessment_ref, evidence.matching.assessment_ref);
    assert.equal(verifyUc03NoMatchReadback({
      state: "no_match", candidatesCount: 0, domRowCount: 0, f10Blocked: flag,
    }).ok, false);
  }
});

test("UC-03 bundle rejects a passed F10 based on a persona flag", () => {
  withTemp(dir => {
    const { ops } = buildBundle(dir, "uc01-uc07");
    const item = ops.items.find(row => row.id === "UC-03.exception");
    assert.deepEqual(validateEvidenceBundle(ops, "uc01-uc07"), []);
    Object.assign(item, { status: "passed", not_run_reason: null, missing_prerequisites: [] });
    item.original_ids.f10_member_persona_available = true;
    assert.ok(validateEvidenceBundle(ops, "uc01-uc07").some(error => error.includes("UC-03.exception:") && error.includes("F10")));
  });
});

function withUc03Receipt(status, flag, check, omitPrerequisite = false) {
  withTemp(dir => {
    const scope = "uc01-uc07";
    const { ops, receiptHash } = buildBundle(dir, scope, ({ ops, receipt }) => {
      const item = ops.items.find(row => row.id === "UC-03.exception");
      const evidence = uc03Evidence();
      item.assertions.pop(); // Recorded again below from the readback itself.
      Object.assign(item.http_responses.at(-1).response_body, evidence.matching);
      recordUc03NoMatch({
        item,
        check(name, ok, expected, actual) {
          assert.ok(ok, name);
          item.assertions.push({ check: name, passed: true, expected, actual });
        },
        setNotRun(reason, missing) {
          item.status = "not_run";
          item.not_run_reason = reason;
          item.missing_prerequisites = missing;
        },
      }, evidence);
      assert.equal(item.status, "not_run");
      if (flag !== undefined) item.original_ids.f10_member_persona_available = flag;
      if (status !== "not_run") {
        item.status = status;
        item.not_run_reason = null;
        item.missing_prerequisites = [];
      }
      if (omitPrerequisite) item.missing_prerequisites = [];
      if (status === "failed") {
        item.first_failure_assertion = "synthetic stale F03 panel";
        item.defect_classification = "operation";
      }
      receipt.item_statuses[item.id] = item.status;
      for (const key of ["passed", "not_run", "failed"]) {
        receipt.summary[key] = ops.items.filter(row => row.status === key).length;
      }
    });
    check(validateEvidenceBundle(ops, scope), (...args) => runVerify(dir, receiptHash, scope, args));
  });
}

test("UC-03 Python checks unsupported F10 passes with missing, false and true flags", () => {
  for (const flag of [undefined, false, true]) {
    withUc03Receipt("passed", flag, (errors, verify) => {
      assert.ok(errors.some(error => error.includes("UC-03.exception") && error.includes("F10")));
      const result = verify();
      assert.equal(result.status, 1);
      assert.match(result.stderr, /UC-03\.exception: .*same-member F10 checkout evidence/);
      if (flag === true) {
        const relaxed = verify("--allow-item-failures");
        assert.equal(relaxed.status, 1);
        assert.match(relaxed.stderr, /UC-03\.exception: .*same-member F10 checkout evidence/);
      }
    });
  }
});

test("UC-03 Python keeps legitimate not_run and the 35-case denominator", () => {
  withUc03Receipt("not_run", true, (errors, verify) => {
    assert.deepEqual(errors, []);
    const result = verify();
    assert.equal(result.status, 0);
    const { total, passed, failed, not_run } = JSON.parse(result.stdout);
    assert.deepEqual([total, passed, failed, not_run], [35, 29, 0, 6]);
  });
});

test("UC-03 Python keeps the required prerequisite on not_run", () => {
  withUc03Receipt("not_run", false, (errors, verify) => {
    assert.ok(errors.some(error => error.includes("missing_prerequisites")));
    const result = verify();
    assert.equal(result.status, 1);
    assert.match(result.stderr, /UC-03\.exception\.missing_prerequisites/);
  }, true);
});

test("UC-03 Python retains failed status under the existing opt-in switch only", () => {
  withUc03Receipt("failed", undefined, (errors, verify) => {
    assert.deepEqual(errors, []);
    const declined = verify();
    assert.equal(declined.status, 1);
    assert.match(declined.stderr, /bundle contains 1 failed item/);
    const accepted = verify("--allow-item-failures");
    assert.equal(accepted.status, 0);
    const { total, passed, failed, not_run } = JSON.parse(accepted.stdout);
    assert.deepEqual([total, passed, failed, not_run], [35, 29, 1, 5]);
  });
});

test("UC-03.exception captures historical snapshot as extra and avoids duplicate ctx.after() EEXIST", () => {
  const opsSrc = readFileSync(new URL("./operations.mjs", import.meta.url), "utf8");
  const start = opsSrc.indexOf('await runItem("UC-03.exception", async ctx => {');
  const end = opsSrc.indexOf("// --- UC-04 reads/positive/gap ---", start);
  assert.ok(start >= 0 && end > start);
  const block = opsSrc.slice(start, end);
  assert.ok(block.includes("const hasNoMatchFixture = Boolean(nmFixture?.customer_id && nmFixture?.assessment_ref);"));
  assert.ok(block.includes('if (hasNoMatchFixture) {\n          await ctx.extra("historical-no-match");\n        } else {\n          await ctx.after();\n        }'));
  assert.equal((block.match(/\bctx\.after\(\)/g) || []).length, 2);
  assert.ok(block.includes("if (hasNoMatchFixture) {"));

  withTemp(dir => {
    const scope = "uc01-uc07";
    const { ops, receiptHash } = buildBundle(dir, scope, ({ ops, receipt, dir: outDir }) => {
      const item = ops.items.find(row => row.id === "UC-03.exception");
      const extraName = "UC-03.exception-historical-no-match.png";
      const extraPng = Buffer.concat([FAKE_PNG.subarray(0, 40), Buffer.from("UC-03-HIST"), FAKE_PNG.subarray(50)]);
      const extraHash = sha256(extraPng);
      writeFileSync(join(outDir, extraName), extraPng);
      ops.images[extraName] = extraHash;
      item.screenshots.extra = [{ file: extraName, sha256: extraHash }];
      item.status = "not_run";
      item.not_run_reason = "已於 F03 核對當前無匹配及零候選。尚未由同一會員在 F10 實際驗證全拒時不得申辦。";
      item.missing_prerequisites = ["同一客戶與評估所屬的 F10 會員原件、實際申辦操作與受阻畫面"];
      receipt.item_statuses[item.id] = "not_run";
      for (const key of ["passed", "not_run", "failed"]) {
        receipt.summary[key] = ops.items.filter(row => row.status === key).length;
      }
    });
    assert.deepEqual(validateEvidenceBundle(ops, scope), []);
    const verified = runVerify(dir, receiptHash, scope);
    assert.equal(verified.status, 0, verified.stderr || verified.stdout);
  });
});

const TRIAD_DEV7_README = "tools/ux4-uat-operations-windows/README.md";
const TRIAD_DEV8_README = "tools/ux4-uat-operations-uc08-14/README.md";
const TRIAD_DEV9_README = "tools/ux4-uat-remaining-windows/README.md";
const TRIAD_DEV7_PY = join(HERE, "run_operations.py");
const TRIAD_DEV8_PY = join(HERE, "../ux4-uat-operations-uc08-14/run_operations.py");
const TRIAD_DEV9_PY = join(HERE, "../ux4-uat-remaining-windows/run_operations.py");

function makeTriadReadme(title, ids, evidenceSha, receiptSha, failedId = null, productCard = "UX4-PROFILE") {
  const rows = ids.map(id => {
    if (failedId && id === failedId) {
      return `| \`${id}\` | \`failed\` | \`tester\` | \`POST 422\` | \`${id}.png\` | 產品缺陷（\`${productCard}\`）：synthetic defect |`;
    }
    return `| \`${id}\` | \`passed\` | \`tester\` | \`GET 200\` | \`${id}.png\` | synthetic ok |`;
  });
  const failed = failedId ? 1 : 0;
  const passed = ids.length - failed;
  const collectExit = failed > 0 ? 1 : 0;
  return [
    `# ${title}`,
    "",
    "| 項目 | 值 |",
    "| --- | --- |",
    `| 工具基準／PR #120 候選 \`C\` | \`${EXPECTED_TOOL_SHA}\`（\`refs/pull/120/head\`） |`,
    `| 受測產品合併版 \`M\` | \`${EXPECTED_PRODUCT_SHA}\`（PR \`#120\`） |`,
    "",
    "## 執行紀錄",
    "",
    "| 項目 | 結果 |",
    "| --- | --- |",
    `| 收證提交（Commit A） | \`${evidenceSha}\` |`,
    "| Run／attempt | [52699999999](https://example.invalid/runs/52699999999)／1 |",
    `| 主控台 Operations Receipt SHA-256 | \`${receiptSha}\` |`,
    `| ${ids.length} 項結果統計 | **\`passed: ${passed}\`、\`failed: ${failed}\`、\`not_run: 0\`** |`,
    `| \`collect\` 退出碼 | \`${collectExit}\`（synthetic status） |`,
    "",
    `## ${ids.length} 項逐項結果`,
    "",
    "| ID | 狀態 | 角色 | HTTP 狀態 | 截圖原件 | 說明 |",
    "| --- | --- | --- | --- | --- | --- |",
    ...rows,
    "",
  ].join("\n");
}

function runRunnerCheckSkip(runnerPy, repoDir, headSha, scope, extraArgs = []) {
  const res = spawnSync(
    "python3",
    [
      "-B", runnerPy,
      "--check-skip", repoDir,
      "--head-sha", headSha,
      "--candidate-sha", EXPECTED_TOOL_SHA,
      "--product-sha", EXPECTED_PRODUCT_SHA,
      "--uat-pr", String(EXPECTED_UAT_PR),
      "--scope", scope,
      ...extraArgs,
    ],
    { encoding: "utf8" },
  );
  assert.equal(res.status, 0, res.stderr || res.stdout);
  return JSON.parse(res.stdout);
}

function initTriadRepo(repoDir) {
  git(repoDir, "init");
  git(repoDir, "config", "user.name", "Test User");
  git(repoDir, "config", "user.email", "test@example.invalid");
  git(repoDir, "config", "core.autocrlf", "false");
  const prevSha = "1".repeat(40);
  writeRepoFile(repoDir, "tools/ux4-uat-operations-windows/run_operations.py", "# dev7 v1\n");
  writeRepoFile(repoDir, "tools/ux4-uat-operations-uc08-14/run_operations.py", "# dev8 v1\n");
  writeRepoFile(repoDir, "tools/ux4-uat-remaining-windows/run_operations.py", "# dev9 v1\n");
  writeRepoFile(repoDir, TRIAD_DEV7_README, makeTriadReadme("DEV-7", SCOPES["uc01-uc07"], prevSha, "a".repeat(64), "UC-01.return"));
  writeRepoFile(repoDir, TRIAD_DEV8_README, makeTriadReadme("DEV-8", DEV8_SCOPES["uc08-uc14"], prevSha, "b".repeat(64), "UC-08.recovered", "UX5-DELIVERY"));
  writeRepoFile(repoDir, TRIAD_DEV9_README, makeTriadReadme("DEV-9", DEV9_SCOPES["remaining-all"], prevSha, "c".repeat(64), "F13"));
  git(repoDir, "add", ".");
  git(repoDir, "commit", "-m", "Commit A");
  return git(repoDir, "rev-parse", "HEAD");
}

function writeAllTriadReadmes(repoDir, shaA, { r7 = "d".repeat(64), r8 = "e".repeat(64), r9 = "f".repeat(64), e7 = shaA, e8 = shaA, e9 = shaA } = {}) {
  writeRepoFile(repoDir, TRIAD_DEV7_README, makeTriadReadme("DEV-7", SCOPES["uc01-uc07"], e7, r7, "UC-01.return"));
  writeRepoFile(repoDir, TRIAD_DEV8_README, makeTriadReadme("DEV-8", DEV8_SCOPES["uc08-uc14"], e8, r8, "UC-08.recovered", "UX5-DELIVERY"));
  writeRepoFile(repoDir, TRIAD_DEV9_README, makeTriadReadme("DEV-9", DEV9_SCOPES["remaining-all"], e9, r9, "F13"));
}

test("tri-batch check-skip allows simultaneous updates of all three READMEs and rejects non-README, non-parent, bad receipt, and missing record", () => {
  const runners = [
    ["DEV-7", TRIAD_DEV7_PY, "uc01-uc07"],
    ["DEV-8", TRIAD_DEV8_PY, "uc08-uc14"],
    ["DEV-9", TRIAD_DEV9_PY, "remaining-all"],
  ];

  // (a) Positive: all 3 READMEs updated together citing direct parent Commit A with distinct receipts.
  withTemp(repoDir => {
    const shaA = initTriadRepo(repoDir);
    writeAllTriadReadmes(repoDir, shaA);
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Commit B all three READMEs");
    const shaB = git(repoDir, "rev-parse", "HEAD");
    for (const [label, py, scope] of runners) {
      const out = runRunnerCheckSkip(py, repoDir, shaB, scope);
      assert.equal(out.skip, true, `${label}: ${out.reason}`);
      assert.deepEqual([...out.changed_files].sort(), [TRIAD_DEV7_README, TRIAD_DEV8_README, TRIAD_DEV9_README].sort());
    }
  });

  // (b) Negative: all 3 READMEs + 1 non-README file.
  withTemp(repoDir => {
    const shaA = initTriadRepo(repoDir);
    writeAllTriadReadmes(repoDir, shaA);
    writeRepoFile(repoDir, "docs/extra.md", "non-readme\n");
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Commit B plus extra file");
    const shaB = git(repoDir, "rev-parse", "HEAD");
    for (const [label, py, scope] of runners) {
      const out = runRunnerCheckSkip(py, repoDir, shaB, scope);
      assert.equal(out.skip, false, label);
      assert.match(out.reason, /non-README changes/i, label);
    }
  });

  // (c) Negative: recorded Commit A is NOT the direct parent of HEAD.
  withTemp(repoDir => {
    const shaA = initTriadRepo(repoDir);
    writeRepoFile(repoDir, TRIAD_DEV7_README, makeTriadReadme("DEV-7", SCOPES["uc01-uc07"], shaA, "1".repeat(64), "UC-01.return"));
    git(repoDir, "add", TRIAD_DEV7_README);
    git(repoDir, "commit", "-m", "Intermediate commit");
    writeAllTriadReadmes(repoDir, shaA);
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Commit B citing grandparent");
    const shaB = git(repoDir, "rev-parse", "HEAD");
    for (const [label, py, scope] of runners) {
      const out = runRunnerCheckSkip(py, repoDir, shaB, scope);
      assert.equal(out.skip, false, label);
      assert.match(out.reason, /not the direct parent/i, label);
    }
  });

  // (d) Negative: receipt digest mismatch (expected flag, unchanged from parent, duplicate across batches, malformed).
  withTemp(repoDir => {
    const shaA = initTriadRepo(repoDir);
    writeAllTriadReadmes(repoDir, shaA);
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Commit B valid");
    const shaB = git(repoDir, "rev-parse", "HEAD");
    for (const [label, py, scope] of runners) {
      const out = runRunnerCheckSkip(py, repoDir, shaB, scope, ["--receipt-sha256", "9".repeat(64)]);
      assert.equal(out.skip, false, label);
      assert.match(out.reason, /receipt SHA-256 mismatch/i, label);
    }
  });
  withTemp(repoDir => {
    const shaA = initTriadRepo(repoDir);
    writeAllTriadReadmes(repoDir, shaA, { r9: "c".repeat(64) });
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Commit B stale DEV-9 receipt");
    const shaB = git(repoDir, "rev-parse", "HEAD");
    for (const [label, py, scope] of runners) {
      const out = runRunnerCheckSkip(py, repoDir, shaB, scope);
      assert.equal(out.skip, false, label);
      assert.match(out.reason, /unchanged from direct parent/i, label);
    }
  });
  withTemp(repoDir => {
    const shaA = initTriadRepo(repoDir);
    writeAllTriadReadmes(repoDir, shaA, { r7: "d".repeat(64), r8: "d".repeat(64) });
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Commit B duplicate receipt");
    const shaB = git(repoDir, "rev-parse", "HEAD");
    for (const [label, py, scope] of runners) {
      const out = runRunnerCheckSkip(py, repoDir, shaB, scope);
      assert.equal(out.skip, false, label);
      assert.match(out.reason, /duplicate receipt SHA-256/i, label);
    }
  });

  // (e) Negative: missing any one batch README update or broken sibling record.
  for (const omit of [TRIAD_DEV7_README, TRIAD_DEV8_README, TRIAD_DEV9_README]) {
    withTemp(repoDir => {
      const shaA = initTriadRepo(repoDir);
      writeAllTriadReadmes(repoDir, shaA);
      git(repoDir, "checkout", shaA, "--", omit);
      git(repoDir, "add", ".");
      git(repoDir, "commit", "-m", `Commit B missing ${omit}`);
      const shaB = git(repoDir, "rev-parse", "HEAD");
      for (const [label, py, scope] of runners) {
        const out = runRunnerCheckSkip(py, repoDir, shaB, scope);
        assert.equal(out.skip, false, `${label} omitting ${omit}`);
        assert.match(out.reason, /missing required batch README update|does not include|evidence_sha not found/i, `${label} omitting ${omit}`);
      }
    });
  }
  withTemp(repoDir => {
    const shaA = initTriadRepo(repoDir);
    writeAllTriadReadmes(repoDir, shaA, { e8: "2".repeat(40) });
    git(repoDir, "add", ".");
    git(repoDir, "commit", "-m", "Commit B sibling cites wrong SHA");
    const shaB = git(repoDir, "rev-parse", "HEAD");
    for (const [label, py, scope] of runners) {
      const out = runRunnerCheckSkip(py, repoDir, shaB, scope);
      assert.equal(out.skip, false, label);
      assert.match(out.reason, /cites evidence_sha|not the direct parent|evidence_sha not found/i, label);
    }
  });
});
