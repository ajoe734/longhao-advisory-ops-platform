export interface Money {
  amount: string;
  currency: string;
}

export interface Plan {
  plan_id: "model_signal" | "standard_member" | "dedicated_member";
  title: string | null;
  service_scope: string | null;
  fixed_price: Money | null;
  billing_interval: "month" | "year" | "one_time" | null;
  capacity: number | null;
  available: boolean;
  customer_display_allowed: boolean;
  service_activation_allowed: boolean;
  policy_status: "TBD";
  shared_model_ref: string | null;
}

export interface Progress {
  application_id: string;
  application_version: number;
  state: string;
  plan_id: Plan["plan_id"];
  package_version_id: string;
  package_sha256: string | null;
  fixed_total: Money | null;
  portfolios: Array<{ portfolio_ref: string; listing_version: number; description_version: string; offer_version: string }>;
  shared_model_ref: string | null;
  preceding_contract_id: string | null;
  customer_signature: { state: string; id: string | null; at: string | null };
  checks: { kyc: string; suitability: string; business_clearance: string };
  company_acceptance: string;
  contract_id: string | null;
  contract_state: string | null;
  effective_at: string | null;
  payment: { state: string; id: string | null };
  termination_effective_at?: string | null;
  refund?: { state: string; id: string | null; confirmed_at: string | null } | null;
  entitlement: { state: string; active_ids: string[] };
  legendflow: {
    state: string;
    receipt: { receipt_ref: string; received_at: string; portfolio_refs: string[] } | null;
    // Returned to staff only.
    event_ref?: string | null;
    submitted_at?: string | null;
    last_checked_at?: string | null;
    next_check_at?: string | null;
    escalation_required_at?: string | null;
    backfilled_at?: string | null;
    retried_at?: string | null;
  };
  can_withdraw: boolean;
  /** The company returned the signed terms, so the member may choose others or sign the same ones again. */
  can_revise?: boolean;
  as_of?: string;
  relation?: string;
  plan_title?: string | null;
  billing_interval?: string | null;
  evaluation_version?: number | null;
  service_period?: { starts_at: string; ends_at: string } | null;
  other_contracts?: Array<{ contract_id: string; state: string; service_codes: string[]; ends_at: string }>;
  company_decision?: { decision: "accept" | "reject" | "request_changes"; decided_at: string; correction_items: string[]; reason_code: string | null } | null;
  waiting_on?: string | null;
}

export interface WorkPage {
  items: Array<{ application_id: string; application_version: number; state: string; customer_id: string; plan_title: string | null;
    relation: string; waiting_on: string | null; service_period: { starts_at: string; ends_at: string } | null; view: string;
    created_at: string; updated_at: string }>;
  counts: Record<string, number>;
  as_of: string;
  next_cursor: string | null;
}

export interface SignatureLookup {
  application_id: string;
  state: string;
  session: { provider_session_ref: string; created_at: string; expires_at: string } | null;
  provider_state: string | null;
  checked_at: string;
}

export interface MatchingChoice {
  state: string;
  handoff_id: string | null;
  declined: boolean;
  candidates: Array<{ portfolio_ref: string; name: string; description: string;
    offer: { amount: string; currency: string; billing_interval: string; term_months: number } | null }>;
}

export class SubscriptionApiError extends Error {
  constructor(public status: number, public problem: { code?: string; detail?: string; correlation_id?: string },
    public field?: "preceding_contract_id") {
    super(problem.detail);
  }
}

export async function request<T>(fetcher: typeof fetch, path: string, command?: {
  body: object; key: string; etag?: string;
}): Promise<{ value: T; etag: string }> {
  const headers = new Headers({ Accept: "application/json" });
  if (command) {
    headers.set("Content-Type", "application/json");
    headers.set("Idempotency-Key", command.key);
    if (command.etag) headers.set("If-Match", command.etag);
  }
  const response = await fetcher("/api/v1" + path, {
    credentials: "same-origin", method: command ? "POST" : "GET", headers,
    body: command ? JSON.stringify(command.body) : undefined,
  });
  // A proxy may return plain text or an empty body. Keep the HTTP status for
  // access decisions, without displaying an untrusted response as a problem.
  const value = await response.json().catch((error: unknown) => {
    if (command || response.ok) throw error;
    return null;
  });
  if (!command && !response.ok && (!value || typeof value !== "object" || Array.isArray(value))) {
    throw new SubscriptionApiError(response.status, { detail: "無法讀取伺服器回應" });
  }
  // FastAPI request validation returns a list, which may include the submitted input.
  if (response.status === 422 && Array.isArray(value?.detail)) {
    const preceding = value.detail.some((issue: { loc?: unknown } | null) =>
      Array.isArray(issue?.loc) && issue.loc[0] === "body" && issue.loc[1] === "preceding_contract_id");
    throw new SubscriptionApiError(response.status, {
      code: "validation_error",
      detail: preceding ? "原契約 ID 請填寫有效的 UUID（8-4-4-4-12 碼），非升級申辦請留空。" : "請確認輸入格式後重新送出。",
      correlation_id: value.correlation_id,
    }, preceding ? "preceding_contract_id" : undefined);
  }
  if (!response.ok) throw new SubscriptionApiError(response.status, value);
  return { value: value as T, etag: response.headers.get("ETag") ?? "" };
}
