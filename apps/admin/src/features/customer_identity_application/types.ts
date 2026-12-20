export type CustomerStatus = "prospect" | "applicant" | "active" | "inactive" | "blocked" | "merged";
export type ApplicationState = "draft" | "customer_signed" | "due_diligence_pending" | "review_in_progress" | "accepted" | "rejected" | "withdrawn";
export type MergeState = "proposed" | "approved" | "rejected" | "applied";

export interface Customer {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  status: CustomerStatus;
  display_name: string;
  masked_email: string | null;
  masked_phone: string | null;
  maintenance_owner_id?: string | null;
  original_marketing_attribution_id?: string | null;
  merged_into_customer_id?: string | null;
}

export interface Application {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  customer_id: string;
  package_version_id: string;
  state: ApplicationState;
  customer_signed_at: string | null;
  company_accepted_at: string | null;
  /** Current gate records projected by M01; the acceptance command re-validates them server-side. */
  customer_signature_id?: string | null;
  kyc_submission_id?: string | null;
  suitability_assessment_id?: string | null;
  business_clearance_id?: string | null;
  kyc_status: "not_started" | "pending" | "approved" | "rejected" | "refresh_required";
  suitability_status: "pending" | "suitable" | "conditional" | "not_suitable";
  business_clearance: "pending" | "approved" | "denied" | "expired";
  payment_status: "not_required" | "pending" | "authorized" | "paid" | "refunded" | "disputed";
  contract_id?: string | null;
}

export interface MergeCase {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  source_customer_id: string;
  target_customer_id: string;
  status: MergeState;
  proposer_id: string;
  reviewer_id: string | null;
}

export interface SourceSlice<T = Record<string, unknown>> {
  source: string;
  source_status: "available" | "degraded" | "stale";
  last_success_at: string | null;
  items: T[] | null;
  error_code: string | null;
}

export interface Customer360 {
  customer: Customer;
  sources: SourceSlice[];
}

export type LegendFlowRegistrationState = "unsubmitted" | "sync_failed" | "attachment_unreadable" | "data_inconsistent" | "validated";

export interface LegendFlowRegistrationAttachment {
  asset_id: string;
  attachment_version: number;
  sha256: string;
  media_type: string;
  state: "readable" | "unreadable";
}

export interface LegendFlowRegistration {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  customer_id: string;
  event_id: string;
  event_version: number;
  submission_state: "unsubmitted" | "submitted" | "sync_failed";
  state: LegendFlowRegistrationState;
  occurred_at: string;
  reason_code: string | null;
  answers_version: string | null;
  answer_snapshot_asset_id: string | null;
  answer_sha256: string | null;
  attachments: LegendFlowRegistrationAttachment[];
  consents: Array<{ purpose: string; document_version: string; granted: boolean }>;
  inconsistency_codes: string[];
  duplicate_review_case_ids: string[];
  open_corrections?: OpenCorrection[];
}

export type LegendFlowRegistrationSummary = Pick<LegendFlowRegistration,
  "id" | "customer_id" | "version" | "event_id" | "event_version" | "answers_version"
  | "submission_state" | "state" | "occurred_at" | "created_at"
> & { has_open_correction?: boolean };

export interface RegistrationQuery {
  state?: LegendFlowRegistrationState;
  customerId?: string;
  hasOpenCorrection?: boolean;
  cursor?: string;
  limit?: number;
}

export type RegistrationPage = Omit<Page<LegendFlowRegistrationSummary>, "total_estimate">;

export interface OpenCorrection {
  request: RegistrationCorrectionRequest;
  job_id: string | null;
  original_registration_version: number | null;
}

export interface RegistrationCorrectionRequest {
  version: number;
  updated_at: string;
  allowed_actions: string[];
  tenant_id: string;
  created_at: string;
  id: string;
  registration_id: string;
  customer_id: string;
  original_answers_version: string | null;
  requested_fields: string[];
  reason_code: string;
  state: "queued" | "sent" | "retry" | "manual_recovery";
  provider_reference: string | null;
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
  | { kind: "stale"; value: T; message: string; lastSuccessAt?: string | null }
  | { kind: "conflict"; value: T; currentVersion: number; message: string }
  | { kind: "processing"; value?: T; receiptId: string }
  | { kind: "error"; problem: ApiProblem }
  | { kind: "ready"; value: T; message?: string };
