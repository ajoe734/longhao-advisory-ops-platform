export type PackageState = "draft" | "approved" | "retired";
export type SignatureSessionStatus = "pending" | "verified" | "failed" | "expired";
export type ContractState = "pending_company_acceptance" | "accepted" | "effective" | "suspended" | "expired" | "terminated";
export type EntitlementState = "locked" | "eligible" | "active" | "suspended" | "expired" | "revoked";
export type EntitlementDecisionWord = "grant" | "keep" | "suspend" | "expire" | "revoke" | "deny";

export interface DocumentRef {
  asset_id: string;
  sha256: string;
  media_type: string;
  classification: string;
  scan_status: "pending" | "clean" | "rejected";
}

export interface ContractPackage {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  package_code: string;
  version_label: string;
  documents: DocumentRef[];
  state: PackageState;
  approved_by: string | null;
  effective_from: string;
  acceptance_terms_version: string;
}

export interface SignatureSession {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  purpose: string;
  subject_id: string;
  provider_session_ref: string;
  redirect_url: string;
  expires_at: string;
  status: SignatureSessionStatus;
}

export interface CompanyAcceptance {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  application_id: string;
  decision: "accept" | "reject" | "request_changes";
  actor_id: string;
  decided_at: string;
  decision_evidence_ids: string[];
  intended_effective_at: string | null;
  contract_id: string | null;
  correction_items?: string[];
  requested_fields?: string[];
  /** Why a customer_data return names no item. */
  no_items_reason?: "no_registration";
  service_capacity?: "confirmed" | "later_start";
}

export interface AcceptanceTransfer {
  transfer_id: string;
  application_id: string;
  application_version: number;
  assignee_id: string;
  transferred_by: string;
}

/** What a company decision has to name. The company acceptor reads it here, not in the M01 application. */
export interface AcceptanceReview {
  transfer?: AcceptanceTransfer | null;
  id: string;
  tenant_id: string;
  version: number;
  customer_id: string;
  package_version_id: string;
  state: string;
  customer_signature_id: string | null;
  kyc_status: "pending" | "approved" | "rejected" | "refresh_required";
  kyc_submission_id: string | null;
  suitability_status: "pending" | "suitable" | "conditional" | "not_suitable";
  suitability_assessment_id: string | null;
  business_clearance: "pending" | "approved" | "denied" | "expired";
  business_clearance_id: string | null;
  payment_status: "pending" | "paid";
  payment_id: string | null;
  company_accepted_at: string | null;
  contract_id: string | null;
  decisions: CompanyAcceptance[];
  /** What a customer_data return may ask the customer to correct. Only the company acceptor gets it. Unknown is not empty. */
  registration_items?: { state: "available" | "no_registration" | "unknown"; items: { code: string; name: string }[] };
  /** Whether M01 has recorded the latest customer_data return. Until it has, nothing can be accepted. */
  customer_data_return?: { decision_id: string; state: "pending" | "correction_requested" | "held" | "failed"; held_reason: string | null } | null;
}

export interface ServiceSelection {
  service_code: string;
  offer_version: string;
  quantity: number;
  billing_interval: "month" | "year" | "one_time";
  quoted_price: { currency: string; amount: string };
  tax_mapping_version: string;
}

export type RenewalInstruction = {
  decision: "declined" | "authorized";
  contract_service_ids: string[];
  requested_at: string;
  customer_request_evidence_id: string;
};

export interface ChangeLookup {
  operation: "create_contract_amendment" | "terminate_contract" | "record_renewal_instruction";
  key: string;
}

export interface Contract {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  customer_id: string;
  application_id: string;
  package_version_id: string;
  state: ContractState;
  customer_signed_at: string;
  company_accepted_at: string | null;
  effective_at: string | null;
  service_starts_at: string | null;
  service_ends_at: string | null;
  terminated_at: string | null;
  termination_requested_at?: string | null;
  termination_effective_at?: string | null;
  change_receipt?: ChangeLookup & { actor_id: string; contract_version: number; request_sha256: string };
  services?: Array<{ contract_service_id: string; service_code: string; service_period_start: string;
    auto_renew: boolean; can_authorize_renewal: boolean; renewal_instruction?: RenewalInstruction["decision"] | null;
    service_period_end: string; untaxed_service_amount: { amount: string; currency: string }; status: EntitlementState }>;
  service_selections: ServiceSelection[];
  preceding_contract_id: string | null;
}

export interface Entitlement {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  customer_id: string;
  contract_id: string;
  service_code: string;
  state: EntitlementState;
  valid_from: string;
  valid_until: string;
  last_decision_id: string;
  restriction_codes: string[];
}

export interface GateSnapshot {
  gate: string;
  result: "pass" | "pending" | "fail" | "expired";
  record_id: string;
  record_version: number;
  evaluated_at: string;
}

export interface EntitlementDecision {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  contract_id: string;
  decision: EntitlementDecisionWord;
  policy_version: string;
  condition_snapshots: GateSnapshot[];
  entitlement_ids: string[];
  decided_at: string;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
  as_of: string;
  total_estimate?: number | null;
}

export interface ApiProblem {
  status: number;
  code: string;
  detail: string;
  correlation_id: string;
  retryable: boolean;
  current_version?: number | null;
}

export type ViewState<T> =
  | { kind: "loading" }
  | { kind: "empty"; message: string }
  | { kind: "denied"; correlationId?: string }
  | { kind: "stale"; value: T; message: string }
  | { kind: "conflict"; value: T; currentVersion: number; message: string }
  | { kind: "processing"; value?: T; receiptId: string }
  | { kind: "error"; problem: ApiProblem }
  | { kind: "ready"; value: T; message?: string };
