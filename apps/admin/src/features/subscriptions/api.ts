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
  entitlement: { state: string; active_ids: string[] };
  legendflow: { state: string; receipt: { receipt_ref: string; received_at: string; portfolio_refs: string[] } | null };
  can_withdraw: boolean;
}

export interface MatchingChoice {
  state: string;
  handoff_id: string | null;
  declined: boolean;
  candidates: Array<{ portfolio_ref: string; name: string; description: string;
    offer: { amount: string; currency: string; billing_interval: string; term_months: number } | null }>;
}

export class SubscriptionApiError extends Error {
  constructor(public status: number, public problem: { code?: string; detail?: string; correlation_id?: string }) {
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
  const value = await response.json();
  if (!response.ok) throw new SubscriptionApiError(response.status, value);
  return { value: value as T, etag: response.headers.get("ETag") ?? "" };
}
