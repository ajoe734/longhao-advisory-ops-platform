// Synthetic M04 answers for the S17.1 to S17.3 screens. No real customer, provider or filing.
// tests/modules/aml_cft/test_ux5_screen_fixture.py checks every answer against api/openapi.yaml.
import { createHash } from "node:crypto";
import { pathToFileURL } from "node:url";

export const uid = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-12T02:00:00Z", later = "2026-12-12T06:00:00Z", past = "2026-12-14T15:59:59Z", future = "2099-01-31T15:59:59Z";
const tenant = uid(900), officerId = uid(901), supervisorId = uid(902);
export const NOTE = "合成調查筆記：付款關係待核實";
export const IDENTITY = "合成客戶核實資料：姓名甲、出生年 1980";
export const HIT = "合成名單候選：姓名甲、出生年 1965";
export const FILING_TEXT = "合成申報全文：事實時間線與適用依據";
export const DECLINED_TEXT = "合成不申報理由：付款關係已核實";
export const CONDITION = "合成條件：付款關係經核實";

export const identities = [
  ["aml-officer", officerId, "aml_officer", "合成承辦"], ["aml-supervisor", supervisorId, "aml_supervisor", "合成主管"],
  ["sales", uid(903), "sales", "合成業務"],
].map(([key, actor_id, role, label]) => ({ key, label, actor_id, actor_type: "human", roles: [role], group: "test", authorization: `synthetic-${key}` }));

const base = { tenant_id: tenant, created_at: at, updated_at: later };
const action = (n, name, detail = {}) => ({
  id: uid(n), actor_id: name.startsWith("decision_") ? supervisorId : officerId, action: name, reason_code: `synthetic_${name}`,
  occurred_at: `2026-12-12T03:00:${String(n % 60).padStart(2, "0")}Z`, note_asset_id: uid(700), due_at: null, requested_items: [],
  recommendation: null, restriction_scope: [], release_conditions: [], related_case_id: null, ...detail,
});
const officerActions = ["record_investigation", "request_edd", "request_information", "escalate"];
const settledActions = ["open_related_review", "close_case"];

function amlCase(n, state, { officer, supervisor = [], ...detail }) {
  return {
    officer, supervisor,
    body: {
      ...base, id: uid(n), version: 4, customer_id: uid(n + 100), application_id: uid(n + 200), screening_ids: [], state,
      risk_level: "standard", assignee_id: null, restricted_evidence_ids: [uid(700)], opened_at: at, next_review_due_at: null,
      policy_status: "TBD", evidence_previews: [{ asset_id: uid(700), text: NOTE }], screenings: [], third_party_payments: [], actions: [],
      triggers: ["payment_exception"], original_decision: null, customer_submission: null,
      neutral_status: { version: 2, decision: "pending", decided_at: at, expires_at: future, delivery: "published" }, ...detail,
    },
  };
}

const payment = n => [{ original_payment_id: uid(n + 300), policy_version: "policy-v1" }];
const restriction = { restriction_scope: ["payment_refund"], release_conditions: [CONDITION] };
export const CASE = { match: uid(1), returned: uid(2), escalated: uid(3), restricted: uid(4), closed: uid(5), review: uid(6), declined: uid(7), undecided: uid(8) };
const cases = new Map([
  amlCase(1, "open", {
    officer: officerActions, triggers: ["new_match"], screening_ids: [uid(401)], restricted_evidence_ids: [uid(700), uid(702)],
    evidence_previews: [{ asset_id: uid(700), text: NOTE }, { asset_id: uid(702), text: HIT }],
    screenings: [{
      id: uid(401), provider: "synthetic", list_version: "list-v18", result: "possible_match", policy_version: "policy-v2", screened_at: later,
      result_asset_id: uid(702), trigger: "periodic_review", requested_at: at, identity_asset_id: uid(701), identity_preview: IDENTITY, result_preview: HIT,
    }],
  }),
  amlCase(2, "under_review", {
    officer: officerActions, third_party_payments: payment(2), next_review_due_at: past,
    actions: [
      action(11, "request_edd", { requested_items: ["payer_relationship", "source_of_funds"], due_at: past }),
      action(12, "escalate", { recommendation: "restrict", restriction_scope: ["payment_refund"] }),
      action(13, "decision_request_information", { requested_items: ["source_of_funds"] }),
    ],
    customer_submission: { version: 2, state: "received", received_at: later, documents: [{ asset_id: uid(703), text: "合成客戶補件：資金來源說明" }] },
  }),
  amlCase(3, "escalated", {
    officer: officerActions, supervisor: ["decide_aml_case"], third_party_payments: payment(3),
    actions: [action(21, "escalate", { recommendation: "unable_to_complete" })],
  }),
  amlCase(4, "rejected", {
    officer: settledActions, supervisor: ["command_aml_filing"], third_party_payments: payment(4), risk_level: "high",
    actions: [action(31, "record_investigation"), action(32, "decision_deny", restriction)],
    neutral_status: { version: 3, decision: "denied", decided_at: later, expires_at: null, delivery: "failed" },
  }),
  amlCase(5, "closed", {
    officer: ["open_related_review"], supervisor: ["command_aml_filing"], third_party_payments: payment(5), next_review_due_at: future,
    actions: [action(41, "decision_approve"), action(42, "close_case", { due_at: future })],
    neutral_status: { version: 3, decision: "approved", decided_at: later, expires_at: future, delivery: "published" },
  }),
  amlCase(6, "open", {
    officer: officerActions, triggers: ["related_review"],
    actions: [action(51, "open_related_review", { related_case_id: uid(4) })],
    original_decision: { case_id: uid(4), decision: "deny", reason_code: "synthetic_decision_deny", decided_at: later, ...restriction },
    neutral_status: { version: 3, decision: "denied", decided_at: later, expires_at: null, delivery: "published" },
  }),
  amlCase(7, "cleared", {
    officer: settledActions, supervisor: ["command_aml_filing"], third_party_payments: payment(7),
    actions: [action(61, "record_investigation"), action(62, "decision_approve")],
    neutral_status: { version: 3, decision: "approved", decided_at: later, expires_at: future, delivery: "published" },
  }),
  amlCase(8, "rejected", {
    officer: settledActions, supervisor: ["command_aml_filing"], third_party_payments: payment(8), risk_level: "high",
    actions: [action(71, "record_investigation"), action(72, "decision_deny", restriction)],
    neutral_status: { version: 3, decision: "denied", decided_at: later, expires_at: null, delivery: "published" },
  }),
].map(row => [row.body.id, row]));

function caseFor(row, role) {
  const officer = role === "aml-officer";
  return { ...row.body, available_case_actions: officer ? row.officer : [],
    allowed_actions: officer ? ["add_aml_case_action", "command_aml_filing"] : row.supervisor };
}

const listed = ({ policy_status, evidence_previews, screenings, third_party_payments, actions, available_case_actions,
  original_decision, neutral_status, customer_submission, ...row }) => row;

const VIEW = {
  new_match: row => row.triggers.includes("new_match"), data_conflict: () => false,
  payment_exception: row => row.triggers.includes("payment_exception") && ["open", "under_review", "escalated"].includes(row.state),
  review_due: row => row.id === CASE.returned, awaiting_supervisor: row => row.state === "escalated",
};

const digest = value => createHash("sha256").update(JSON.stringify(value, Object.keys(value).sort())).digest("hex");

function revision(row, outcome) {
  const document = { tenant_id: tenant, case_id: row.id, revision: 1, maker_id: officerId, created_at: at, content: FILING_TEXT,
    evidence: [[uid(700), "a".repeat(64)]], correction_of: null, original_receipt_id: null };
  const decision = { document_sha256: digest(document), reviewer_id: supervisorId, decided_at: later, case_version: 2, decision: "approve", reason: "合成核准" };
  const channel = { tenant_id: tenant, submission_id: uid(row === cases.get(CASE.closed).body ? 802 : 801), provider: "synthetic", approval_sha256: digest(decision) };
  const receipt = outcome === "accepted" ? { ...channel, receipt_id: "synthetic-receipt-1", outcome } : null;
  return {
    version: outcome === "accepted" ? 4 : 3, revision: 1, state: outcome, document_sha256: decision.document_sha256,
    approval_sha256: channel.approval_sha256, submission_id: channel.submission_id, receipt, document, decision,
    intent: { ...channel, submitted_by: officerId, submitted_at: later }, received_at: receipt ? later : null,
  };
}

const filings = new Map([[CASE.restricted, "pending"], [CASE.closed, "accepted"], [CASE.declined, "no_filing"], [CASE.undecided, "undecided"]]);
const NO_DRAFT = ["no_filing", "undecided"];
const FILING_VIEW = { awaiting_decision: ["undecided"], awaiting_receipt: ["pending"], monitoring: ["accepted", "no_filing"] };
const declined = { version: 4, revision: null, state: "no_filing", reviewer_id: supervisorId, decided_at: later,
  reason: DECLINED_TEXT, restricted_evidence_ids: [uid(700)] };

const check = (n, state, detail) => ({
  ...base, id: uid(n), version: 2, allowed_actions: [], application_id: uid(250), customer_id: uid(150), provider_ref: `synthetic-${n}`,
  policy_version: "policy-v1", list_version: null, state, result_asset_id: null, screened_at: null, expires_at: null, case_id: null,
  kyc_submission_id: uid(650), scope: ["sanctions"], reason_code: "periodic_review", restricted_identity_asset_id: uid(701),
  manual_required: false, dispatch_state: "done", dispatch_error_code: null, ...detail,
});
const checks = [
  check(412, "error", { manual_required: true, dispatch_state: "dead_letter", dispatch_error_code: "screening_provider_timeout" }),
  check(411, "clear", { list_version: "list-v17", screened_at: at, reason_code: "synthetic_onboarding" }),
];

const refusal = { type: "https://errors.longgood.example/forbidden", title: "Forbidden", status: 403, code: "forbidden", detail: "無權限或資料不存在。", correlation_id: uid(990), retryable: false };
const none = { items: [], next_cursor: null };

/** Every GET these screens make. Returns { schema, status, body, version }. */
export function answer(role, path, query = new URLSearchParams()) {
  const ok = (schema, body, version) => ({ schema, status: 200, body, version });
  if (path === "/aml/check-statuses") {
    return ok("AmlCheckStatusList", { items: [{ application_id: uid(204), status: "denied" }], next_cursor: null, allowed_actions: [] });
  }
  if (!path.startsWith("/aml/")) return ok(null, none);
  if (!role.startsWith("aml-")) return { schema: "Problem", status: 403, body: refusal };
  if (path === "/aml/cases") {
    const reference = query.get("reference"), view = query.get("view");
    const items = [...cases.values()].map(row => listed(caseFor(row, role)))
      .filter(row => (!view || VIEW[view](row)) && (!reference || [row.id, row.application_id].includes(reference)));
    return ok("AmlCasePage", { items, next_cursor: null, as_of: later, total_estimate: items.length });
  }
  if (path === "/aml/screenings") {
    const history = query.get("application_id");
    const items = history ? checks.filter(row => row.application_id === history) : checks.slice(0, 1);
    return ok("AmlScreeningList", { ...none, items: items.map((row, index) => ({
      ...row, allowed_actions: index === 0 && role === "aml-officer" ? ["start_aml_screening"] : [],
    })) });
  }
  if (path === "/aml/filings") {
    const view = query.get("view");
    const items = [...filings].filter(([, state]) => !view || FILING_VIEW[view]?.includes(state)).map(([id, state]) => {
      const { application_id, state: case_state, version, updated_at, next_review_due_at } = cases.get(id).body;
      return { case_id: id, application_id, case_state, case_version: version, revision: NO_DRAFT.includes(state) ? null : 1, state, updated_at, next_review_due_at };
    });
    return ok("AmlFilingWorkList", { ...none, items });
  }
  const [, id, filing] = path.match(/^\/aml\/cases\/([^/]+)(\/filing)?$/) ?? [];
  const row = cases.get(id);
  if (!row) return { schema: "Problem", status: 404, body: { ...refusal, type: "https://errors.longgood.example/not_found", title: "Not found", status: 404, code: "not_found" } };
  if (!filing) return ok("AmlCase", caseFor(row, role), 4);
  const state = filings.get(id);
  return ok("AmlFilingHistory", { version: 4, revisions: state && !NO_DRAFT.includes(state) ? [revision(row.body, state)] : [],
    ...(state === "no_filing" && { no_filing_decisions: [declined] }) }, 4);
}

export const PATHS = [
  "/aml/cases", ...Object.keys(VIEW).map(view => `/aml/cases?view=${view}`), ...Object.values(CASE).map(id => `/aml/cases/${id}`),
  "/aml/screenings", `/aml/screenings?application_id=${uid(250)}`, "/aml/filings", "/aml/filings?view=awaiting_receipt",
  ...Object.values(CASE).map(id => `/aml/cases/${id}/filing`), "/aml/check-statuses",
];

// `node aml-fixture.mjs` prints every answer for the contract check.
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.stdout.write(JSON.stringify(identities.flatMap(({ key }) => PATHS.map(target => {
    const { pathname, searchParams } = new URL(target, "https://synthetic.invalid");
    return { role: key, target, ...answer(key, pathname, searchParams) };
  }))));
}
