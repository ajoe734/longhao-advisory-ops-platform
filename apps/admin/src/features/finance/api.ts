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
  requested_amount: Money;
  available_payment_amount: Money;
  calculation_policy_version: string;
  policy_status: "TBD";
  preview_sha256: string;
  allocations: RefundAllocation[];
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
  options?: { body: Record<string, unknown>; key: string; etag?: string },
): Promise<Versioned<T>> {
  const headers = new Headers();
  if (options) {
    headers.set("Content-Type", "application/json");
    headers.set("Idempotency-Key", options.key);
    if (options.etag) headers.set("If-Match", options.etag);
  }
  const response = await fetcher("/api/v1" + path, {
    credentials: "same-origin",
    method: options ? "POST" : "GET",
    headers,
    body: options ? JSON.stringify(options.body) : undefined,
  });
  const body = await response.json();
  if (!response.ok) throw new M14ApiError(body as ApiProblem);
  return {
    value: body as T,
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
