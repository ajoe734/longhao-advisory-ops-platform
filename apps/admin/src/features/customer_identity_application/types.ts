export type CustomerStatus = "prospect" | "applicant" | "active" | "inactive" | "blocked" | "merged";
export type ApplicationState = "draft" | "customer_signed" | "due_diligence_pending" | "review_in_progress" | "accepted" | "rejected" | "withdrawn";
export type MergeState = "proposed" | "approved" | "rejected" | "applied" | "evidence_requested";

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
  withdrawn_at?: string | null;
  withdrawal_reason_code?: string | null;
  withdrawal_note?: string | null;
}

/** null means the source could not be read. It is never shown as an empty list. */
export interface MergeImpactSide {
  side: "source" | "target";
  customer_id: string;
  linked_customer_ids: string[];
  applications: Array<{ application_id: string; state: string }>;
  consents: Array<{ consent_id: string; purpose: string; document_version: string; granted: boolean; recorded_at: string }>;
  contracts: Array<{ contract_id: string; state: string; effective_at: string | null; terminated_at: string | null }> | null;
  portfolios: Array<{ entitlement_id: string; contract_id: string; service_code: string; state: string; valid_until: string | null }> | null;
  unsettled_money: boolean | null;
}

export type MergeBlocker = "merge_impact_unavailable" | "merge_ownership_unresolved" | "merge_retention_blocked";

export interface MergeStatement {
  role: "proposal" | "review";
  actor_id: string;
  reason_code: string;
  note: string | null;
  evidence_asset_ids: string[];
  recorded_at: string;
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
  reason_code?: string;
  evidence_asset_ids?: string[];
  reviewer_evidence_asset_ids?: string[];
  identity_evidence_required?: boolean;
  statements?: MergeStatement[];
  impact?: { blockers: MergeBlocker[]; customers: MergeImpactSide[] } | null;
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
  identity_review?: { pending: boolean; case_ids: string[] };
  /** Only whether the responsible unit is handling something. The reason is never sent. */
  specialist_handling?: boolean;
}

export type LegendFlowRegistrationState = "unsubmitted" | "sync_failed" | "attachment_unreadable" | "data_inconsistent" | "validated";

export interface LegendFlowRegistrationAttachment {
  asset_id: string;
  attachment_version: number;
  sha256: string;
  media_type: string;
  state: "readable" | "unreadable";
  size_bytes?: number;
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
> & {
  has_open_correction?: boolean;
  review_state: ReviewState;
  has_source_conflict: boolean;
  has_open_investigation: boolean;
  identity_review_pending: boolean;
};

export type ReviewState = "awaiting_review" | "recheck_required" | "awaiting_correction" | "doubt_unresolved" | "not_accepted" | "checked";

export interface RegistrationQuery {
  state?: LegendFlowRegistrationState;
  customerId?: string;
  hasOpenCorrection?: boolean;
  reviewState?: ReviewState;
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
  supplements_request_id?: string | null;
  resolution?: "resolved" | "application_withdrawn" | null;
  resolved_at?: string | null;
}

export interface QuestionAnswer {
  question_id: string;
  answer_type: string;
  text_value?: string | null;
  choice_codes?: string[];
  number_value?: string | null;
  boolean_value?: boolean | null;
  date_value?: string | null;
}

export interface AnswerSheet {
  registration_version: number;
  answers_version: string | null;
  status: "available" | "unstructured" | "unverified" | "restricted";
  items: QuestionAnswer[];
}

export interface RegistrationReview {
  id: string;
  registration_id: string;
  registration_version: number;
  reviewer_id: string;
  conclusion: "accepted" | "not_accepted";
  item_codes: string[];
  reason_code: string | null;
  ruleset_version: string;
  reviewed_at: string;
}

export interface SyncInvestigation {
  id: string;
  version: number;
  created_at: string;
  allowed_actions: string[];
  registration_id: string;
  registration_version: number;
  source_event_id: string;
  asset_ids: string[];
  reason_code: string;
  requested_by: string;
  state: "open" | "repaired" | "source_damaged" | "superseded";
  resolution_reason: string | null;
  resolved_by: string | null;
  resolved_at: string | null;
}

/** Everything one person needs to conclude on one received version. Read on demand and audited. */
export interface ReviewWorkspace {
  registration_id: string;
  tenant_id: string;
  customer_id: string;
  version: number;
  state: LegendFlowRegistrationState;
  inconsistency_codes: string[];
  review_state: ReviewState;
  blockers: string[];
  allowed_actions: string[];
  versions: LegendFlowRegistration[];
  reviews: RegistrationReview[];
  checks: Array<{ id: string; registration_version: number; state: string; inconsistency_codes: string[]; checked_at: string }>;
  conflicts: Array<{ id: string; kept_version: number | null; event_id: string; event_version: number; code: string;
    answers_version: string | null; answer_snapshot_asset_id: string | null; answer_sha256: string | null; received_at: string }>;
  investigations: SyncInvestigation[];
  /** Open questions nobody is asking the customer about. Only a new version answers them. */
  doubts: Array<{ correction_request_id: string | null; decision_id: string | null; item_codes: string[]; reason_code: string; raised_at: string }>;
  company_returns: Array<{ decision_id: string; application_id: string; item_codes: string[]; decided_at: string;
    registration_id: string; registration_version: number; correction_request_id: string | null; held_reason: string | null }>;
  corrections: Array<RegistrationCorrectionRequest & { original_registration_version: number | null; note: string | null }>;
  answers: AnswerSheet[];
  customer_messages: { status: "available" | "unavailable";
    items: Array<{ case_id: string; state: string; category: string; opened_at: string }> } | null;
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
