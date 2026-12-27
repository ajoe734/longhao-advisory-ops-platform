// The host supplies the authenticated transport. Claims and payments are created in features/finance/Expenditure.
interface Money { amount: string; currency: string }
interface Voucher {
  tenant_id: string; voucher_id: string; version: number; supplier_id: string; supplier_version: number;
  gross: Money; untaxed_amount: string; tax_amount: string; tax_code: string;
  period_start: string; period_end: string; expense_category: string; cost_center: string;
  cost_driver: string | null; allocation_version: number | null;
  budget_cleared: boolean; account_verified: boolean;
}
interface Acceptance {
  tenant_id: string; acceptance_id: string; version: number;
  voucher_id: string; voucher_version: number; supplier_id: string; accepted: true;
}
interface Policy {
  tenant_id: string; approval_version: string; ceiling: Money; tax_version: string; tax_code: string; tax_rate: string;
}
export interface Review {
  status: "draft" | "verified" | "submitted" | "approved";
  version: number;
  voucher: Voucher;
  acceptance: Acceptance | null;
  policy: Policy | null;
  submitted_by: string | null;
}
const paymentStatuses = ["not_initiated", "in_batch", "unknown", "not_executed", "failed", "paid"] as const;
const costStatuses = ["pending", "basis_recorded", "assigned"] as const;
export interface FollowUp {
  payment_status: typeof paymentStatuses[number]; payment_batch_id: string | null;
  cost_status: typeof costStatuses[number]; similar_payable_ids: string[];
}
export interface Payable extends Review, FollowUp {
  payable_id: string; purpose: string; created_by: string; approved_by: string | null;
  previous_reviews: Review[]; simulation_only: true;
  etag: string;
}
export type Decision =
  | { action: "verification"; voucher_version: number; acceptance_id: string; acceptance_version: number }
  | { action: "submission" | "approval" };

export class PayableError extends Error {
  constructor(readonly status: number, readonly code: string, readonly reference = "未提供") {
    super(code);
  }
}

export function validId(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(value);
}
function version(value: number) {
  return Number.isSafeInteger(value) && value > 0;
}
function amount(value: string) {
  return typeof value === "string" && /^(0|[1-9]\d{0,13})(\.\d{1,6})?$/.test(value);
}
function code(value: string) {
  return typeof value === "string" && /^[A-Za-z0-9._:-]{1,80}$/.test(value);
}

// Reject misrouted originals and unsafe numeric revisions before enabling any decision.
function consistent(row: Review, head: Payable, tenant: string) {
  const v = row?.voucher, a = row?.acceptance, p = row?.policy;
  const submitted = row?.status === "submitted" || row?.status === "approved";
  return version(row?.version) && ["draft", "verified", "submitted", "approved"].includes(row.status)
    && v?.tenant_id === tenant && v.voucher_id === head.voucher.voucher_id && validId(v.voucher_id)
    && v.supplier_id === head.voucher.supplier_id && validId(v.supplier_id)
    && version(v.version) && version(v.supplier_version) && amount(v.gross?.amount)
    && typeof v.gross.currency === "string" && /^[A-Z]{3}$/.test(v.gross.currency)
    && amount(v.untaxed_amount) && amount(v.tax_amount) && code(v.tax_code)
    && code(v.period_start) && code(v.period_end) && code(v.expense_category) && code(v.cost_center)
    && (v.cost_driver === null || code(v.cost_driver)) && (v.allocation_version === null || version(v.allocation_version))
    && typeof v.budget_cleared === "boolean" && typeof v.account_verified === "boolean"
    && (row.status === "draft" ? a === null
      : a?.tenant_id === tenant && a.accepted === true && validId(a.acceptance_id) && version(a.version)
        && a.voucher_id === v.voucher_id && a.voucher_version === v.version && a.supplier_id === v.supplier_id)
    && (submitted ? row.submitted_by === head.created_by && v.budget_cleared && v.account_verified
      && p?.tenant_id === tenant && code(p.approval_version) && code(p.tax_version)
      && p.ceiling?.currency === v.gross.currency && amount(p.ceiling.amount) && p.tax_code === v.tax_code && amount(p.tax_rate)
      : row.submitted_by === null && p === null);
}

async function request(fetcher: typeof fetch, tenant: string, id: string, init: RequestInit, suffix = "") {
  if (!validId(id) || !validId(tenant)) throw new PayableError(422, "PAYABLE_INPUT_INVALID");
  const response = await fetcher(`/api/v1/finance/payables/${id}${suffix}`, { ...init, cache: "no-store" });
  const correlation = response.headers.get("x-correlation-id");
  const reference = validId(correlation) ? correlation : undefined;
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new PayableError(response.status, code(body?.code) ? body.code : "REQUEST_FAILED", reference);
  }
  const etag = response.headers.get("etag");
  const row: Payable = body;
  if (response.status !== 200 || row?.payable_id !== id || !etag || etag !== `"${row.version}"`
    || row.simulation_only !== true
    || !paymentStatuses.includes(row.payment_status) || !costStatuses.includes(row.cost_status)
    || (row.payment_status === "not_initiated") !== (row.payment_batch_id === null)
    || (row.status !== "approved" && row.payment_status !== "not_initiated")
    || !Array.isArray(row.similar_payable_ids) || !row.similar_payable_ids.every(other => validId(other) && other !== id)
    || !validId(row.created_by) || typeof row.purpose !== "string" || !row.purpose.trim()
    || !consistent(row, row, tenant) || !Array.isArray(row.previous_reviews)
    || !row.previous_reviews.every(r => consistent(r, row, tenant) && r.version < row.version && r.status !== "approved")
    || (row.status === "approved" ? !validId(row.approved_by) || row.approved_by === row.created_by : row.approved_by !== null)) {
    throw new PayableError(0, "INVALID_PAYABLE_RESPONSE", reference);
  }
  return { row: { ...row, etag }, replay: response.headers.get("idempotency-replayed") };
}

export async function readPayable(fetcher: typeof fetch, tenant: string, id: string, signal: AbortSignal) {
  return (await request(fetcher, tenant, id, { method: "GET", signal })).row;
}

export async function decidePayable(fetcher: typeof fetch, original: Payable, decision: Decision, key: string) {
  const action = decision.action;
  const next = { verification: "verified", submission: "submitted", approval: "approved" } as const;
  if (!Object.hasOwn(next, action) || original.etag !== `"${original.version}"`) {
    throw new PayableError(422, "PAYABLE_INPUT_INVALID");
  }
  const body = action === "verification" ? {
    voucher_version: decision.voucher_version,
    acceptance_id: decision.acceptance_id,
    acceptance_version: decision.acceptance_version,
  } : {};
  const { row, replay } = await request(fetcher, original.voucher.tenant_id, original.payable_id, {
    method: "POST", body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", "If-Match": original.etag, "Idempotency-Key": key },
  }, "/" + action);
  if (row.status !== next[action] || row.version !== original.version + 1
    || row.voucher.voucher_id !== original.voucher.voucher_id || row.created_by !== original.created_by
    || (replay !== "true" && replay !== "false")) throw new PayableError(0, "INVALID_PAYABLE_RESPONSE");
  return { version: row.version, replayed: replay === "true" };
}
