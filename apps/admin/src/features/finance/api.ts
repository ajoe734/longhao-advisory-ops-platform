import { M14ApiError, type Versioned } from "../finance_control/api";
import type { ApiProblem, Invoice, Money, ReconciliationItem, Refund, RefundAllocation } from "../finance_control/types";

export interface InvoiceLine {
  invoice_line_id: string;
  contract_service_id: string;
  service_period_start: string;
  service_period_end: string;
  untaxed_service_amount: Money;
  tax_amount: Money;
}

export interface StatementLine {
  provider: string;
  batch_ref: string;
  settlement_date: string;
  bank_line_ref: string;
  provider_transaction_ref: string;
  statement_asset_id: string;
  statement_sha256: string;
  gross: Money;
  fee: Money;
  net: Money;
}

export interface Recognition {
  recognition_id: string;
  run_id: string;
  contract_service_id: string;
  invoice_line_id: string | null;
  period_start: string;
  period_end: string;
  original_untaxed: Money;
}

export interface PaymentTrace {
  /** Opaque maker + tenant + payment binding supplied by the authorized trace. */
  refundIntentScope?: string;
  payment_id: string;
  payment_state: string;
  paid_at: string | null;
  provider_transaction_ref: string;
  payment_evidence_asset_id: string | null;
  original_payment: Money;
  refunded: Money;
  invoice: (Invoice & { lines: InvoiceLine[] }) | null;
  invoice_number: string | null;
  settlements: Array<Pick<StatementLine, "bank_line_ref" | "gross" | "fee" | "net"> & {
    id: string;
    statement_line: StatementLine | null;
  }>;
  recognitions: Recognition[];
  prepayment_remaining: Money | null;
  earned_reversed: Money;
}

export interface ReconciliationSource {
  item: ReconciliationItem;
  statement_line: StatementLine | null;
  original_payment: PaymentTrace | null;
  resolution_evidence_asset_id: string | null;
}

export interface RefundPreview {
  original_payment_id: string;
  requested_amount: Money;
  available_payment_amount: Money;
  calculation_policy_version: string;
  policy_status: "TBD";
  preview_sha256: string;
  allocations: RefundAllocation[];
}

// Only this opaque reference survives navigation. The full command, including
// the reason, evidence and allocations, stays with the authenticated M14 maker.
export interface PendingRefund {
  key: string;
  sha256: string;
  preview: string;
  sent: string;
}

export interface OriginalRefund {
  original_payment_id: string;
  customer_id: string;
  contract_id: string;
  preview_sha256: string;
  requested_amount: Money;
  allocations: RefundAllocation[];
  calculation_policy_version: string;
  reason_code: string;
  customer_request_evidence_id: string;
}

export type RefundIntentResult = {
  scope: string;
  key: string;
  sha256: string;
  original_payment_id: string;
  preview_sha256: string;
  requested_amount: Money;
} & (
  | { status: "accepted"; refund: Refund }
  | { status: "returned"; code: string }
  | { status: "retry_allowed"; body: string }
  | { status: "unknown" }
);

const digestPattern = /^[a-f0-9]{64}$/;

export function refundSlot(payment: PaymentTrace) {
  const scope = payment.refundIntentScope;
  if (!scope || !digestPattern.test(scope)) throw new Error("無法確認退款製單身分。");
  return "longhao.refund.v1." + scope;
}

export function readPendingRefund(payment: PaymentTrace): PendingRefund | null {
  const raw = window.localStorage.getItem(refundSlot(payment));
  if (raw === null) return null;
  const row: PendingRefund = JSON.parse(raw);
  if (!/^request_refund:[a-f0-9-]{36}$/.test(row.key) || !digestPattern.test(row.sha256)
    || !digestPattern.test(row.preview) || new Date(row.sent).toISOString() !== row.sent) {
    throw new Error("無法核對退款送核紀錄。");
  }
  return row;
}

export async function lookupRefundIntent(fetcher: typeof fetch, payment: PaymentTrace, pending: PendingRefund) {
  const path = "/finance/payments/" + encodeURIComponent(payment.payment_id) + "/refund-intent";
  const { value } = await financeRequest<RefundIntentResult>(fetcher, path, { lookup: pending });
  if (value.scope !== payment.refundIntentScope || value.key !== pending.key || value.sha256 !== pending.sha256 ||
      value.original_payment_id !== payment.payment_id || value.preview_sha256 !== pending.preview ||
      value.requested_amount?.currency !== payment.original_payment.currency) {
    throw new Error("無法核對原申請。");
  }
  if (value.status === "retry_allowed") {
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value.body));
    const hex = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
    if (hex !== pending.sha256) throw new Error("原送核本文摘要不符。");
  }
  return value;
}

export interface RefundImpact {
  refund: Refund;
  source: PaymentTrace;
  allocation_snapshot_id: string | null;
  refund_policy_version: string;
  policy_status: "TBD";
  customer_request_evidence_id: string;
  approval_evidence_asset_ids: string[];
  provider_receipt_asset_id: string | null;
  journal: {
    id: string;
    accounting_date: string;
    lines: Array<{ account_code: string; debit: Money; credit: Money }>;
  } | null;
}

export interface CommissionRefundTrace {
  allocation_snapshot_id: string;
  items: Array<{
    original_entry_id: string;
    original_run_id: string;
    recognition_id: string;
    original_recipient_id: string | null;
    proposed_adjustment: Money;
    adjustment: { id: string; state: string; amount: Money } | null;
  }>;
}

export interface PeriodClose {
  close_key: string;
  period_start: string;
  period_end: string;
  state: string;
  unresolved_reconciliation_count: number;
  revenue_run_ids: string[];
  accounting_export_ids: string[];
}

export async function financeRequest<T>(
  fetcher: typeof fetch,
  path: string,
  options?: { body: Record<string, unknown> | string; key: string; etag?: string; intentKey?: string; intentDigest?: string }
    | { lookup: PendingRefund },
): Promise<Versioned<T> & { scope: string | null; digest: string | null }> {
  const headers = new Headers();
  const command = options && "body" in options ? options : null;
  if (command) {
    headers.set("Content-Type", "application/json");
    headers.set("Idempotency-Key", command.key);
    if (command.etag) headers.set("If-Match", command.etag);
    if (command.intentKey) headers.set("X-Refund-Intent-Key", command.intentKey);
    if (command.intentDigest) headers.set("X-Refund-Intent-SHA256", command.intentDigest);
  } else if (options && "lookup" in options) {
    headers.set("X-Refund-Intent-Key", options.lookup.key);
    headers.set("X-Refund-Intent-SHA256", options.lookup.sha256);
  }
  const response = await fetcher("/api/v1" + path, {
    credentials: "same-origin",
    method: command ? "POST" : "GET",
    headers,
    body: command ? (typeof command.body === "string" ? command.body : JSON.stringify(command.body)) : undefined,
  });
  const body = await response.json();
  if (!response.ok) throw new M14ApiError(body as ApiProblem);
  const scope = response.headers.get("X-Refund-Intent-Scope");
  if (scope && path.endsWith("/trace") && body.payment_id) body.refundIntentScope = scope;
  return {
    value: body as T,
    scope, digest: response.headers.get("X-Refund-Intent-SHA256"),
    etag: response.headers.get("ETag") ?? "",
    replayed: response.headers.get("Idempotency-Replayed") === "true",
  };
}

export function totalMoney(values: string[]): string {
  const total = values.reduce((sum, value) => {
    if (!/^\d+(\.\d{1,6})?$/.test(value)) throw new Error("金額須為非負十進位，最多六位小數。");
    const [integer = "0", fraction = ""] = value.split(".");
    return sum + BigInt(integer) * 1_000_000n + BigInt(fraction.padEnd(6, "0"));
  }, 0n);
  const fraction = (total % 1_000_000n).toString().padStart(6, "0").replace(/0+$/, "");
  return (total / 1_000_000n).toString() + (fraction ? "." + fraction : "");
}
