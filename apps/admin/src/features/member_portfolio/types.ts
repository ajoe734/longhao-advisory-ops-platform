export type Purpose = "member_portfolio_analysis" | "member_execution_reporting" | "internal_business_analysis";
export type WorkspaceState =
  | "service_inactive"
  | "authorization_required"
  | "source_required"
  | "mapping_pending"
  | "reference_confirmed"
  | "source_conflict"
  | "source_stale"
  | "active";
export type AdoptionStatus = "adopted" | "not_adopted";
export type WorkspaceAction =
  | "set_member_portfolio_authorization"
  | "bind_member_portfolio_source"
  | "report_member_portfolio_adoption"
  | "request_member_external_reference"
  | "reconcile_member_external_reference"
  | "request_member_data_update"
  | "report_member_execution_discrepancy"
  | "supplement_member_data_update"
  | "resolve_member_data_update"
  | "resolve_member_remaining_review"
  | "resolve_member_execution_discrepancy"
  | "open_member_follow_up"
  | "reconcile_delivery";

export interface WorkspaceSummary {
  contract_id: string;
  customer_id: string;
  member_portfolio_ref: string | null;
  version: number;
  status: WorkspaceState;
}

export interface Authorization {
  id: string;
  version: number;
  scopes: Purpose[];
  profile_version: number | null;
  policy_version: string;
  recorded_at: string;
}

export interface PortfolioReference {
  member_portfolio_ref: string;
  advisor_id: string;
  profile_version: number;
  agent_ref: string;
  source_snapshot_id: string;
  source_ref: string;
  source_kind: "member_self_report" | "authorized_member_snapshot";
  source_as_of: string;
  source_received_at: string;
  source_valid_until: string;
  source_sha256: string;
  investment_condition_ref: string;
  holdings_digest?: string | null;
  bound_at: string;
}

export interface ReferenceRequest {
  id: string;
  contract_id?: string;
  customer_id?: string;
  advisor_id?: string;
  status: "pending_unknown" | "confirmed" | "not_found" | "mismatch";
  agent_ref?: string | null;
  provider_ref?: string | null;
  requested_at: string;
  resolved_at: string | null;
  last_checked_at?: string;
}

export interface SourceConflict {
  detected_at: string;
  source_as_of: string;
  source_snapshot_ids: string[];
  resolved_at: string | null;
  resolved_by?: string;
  resolved_by_snapshot_id?: string;
  resolution_reason?: string;
}

export interface FreshSourceNotice {
  source_snapshot_id?: string;
  source_kind: "member_self_report" | "authorized_member_snapshot";
  source_ref?: string;
  observed_at: string;
  valid_until: string;
  usable: false;
  reason: string;
}

export interface DataUpdateRequest {
  id: string;
  contract_id: string;
  customer_id: string;
  reason: string;
  source_snapshot_id?: string | null;
  requested_by: string;
  requested_at: string;
  status: "requested" | "supplemented" | "resolved" | string;
  supplement_note?: string;
  supplemented_at?: string;
  resolution_note?: string;
  resolved_at?: string;
}

export interface DiscrepancyReport {
  closure_mode?: "verified" | "administrative" | "blocked";
  restriction?: string;
  id: string;
  contract_id: string;
  decision_id: string;
  reason: string;
  evidence_ref?: string | null;
  evidence_version?: number | null;
  reported_by: string;
  reported_at: string;
  status: "open" | "resolved_corrected" | "resolved_no_change" | string;
  resolution_note?: string;
  corrected_evidence_version?: number | null;
  resolved_at?: string;
}

export interface DecisionReference {
  decision_id: string;
  decided_at: string;
  research_kind: "shared" | "supplemental" | null;
  report_version_id: string | null;
  publication_id: string | null;
  adoption_status: AdoptionStatus | "unknown";
  execution_status: "member_reported" | "unknown";
  follow_up_allowed?: boolean;
  delivery_id?: string;
  delivery_version?: number | null;
  delivery_state?: string;
  accepted_at?: string | null;
  delivered_at?: string | null;
  read_at?: string | null;
}

export interface AdoptionReport {
  id: string;
  decision_id: string;
  publication_id: string;
  adoption: AdoptionStatus;
  report_version_id: string;
  research_kind: "shared" | "supplemental";
  recorded_at: string;
  authorization_version: number;
  execution_evidence: { id: string; source: "member_self_report"; executed_at: string } | null;
}

export interface Workspace extends WorkspaceSummary {
  policy_status: "TBD" | "approved";
  policy_version: string;
  policy_sha256: string;
  policy_text: string;
  authorization: Authorization | null;
  authorization_history: Authorization[];
  portfolio: PortfolioReference | null;
  source_history: PortfolioReference[];
  entitlement_id: string | null;
  entitlement_valid_until: string | null;
  remaining_reviews?: { review_id: string; reason: string; recorded_at: string; remaining_scopes: Purpose[] }[];
  decision_history?: { decision_id: string; publication_id: string; report_version_id: string; restriction: string }[];
  decisions: DecisionReference[];
  adoption_reports: AdoptionReport[];
  allowed_actions: WorkspaceAction[];
  reference_requests?: ReferenceRequest[];
  source_conflict?: SourceConflict | null;
  fresh_source_notice?: FreshSourceNotice | null;
  data_requests?: DataUpdateRequest[];
  discrepancies?: DiscrepancyReport[];
}

export interface WithdrawableAuthorization {
  contract_id: string;
  version: number;
  authorization_version: number;
  scopes: Purpose[];
}

export interface WithdrawalPage {
  items: WithdrawableAuthorization[];
  next_cursor: string | null;
  policy_version: string;
  policy_sha256: string;
}

export type ExecutionUnavailable = "no_provider" | "access_denied" | "provider_unavailable" | "no_source" | "invalid_source";
export type ExecutionCorrection = "fill_cancelled" | "valuation_adjusted" | "other";

export interface BenchmarkReference {
  kind: "model" | "pool";
  reference_id: string;
  label: string;
  period_start: string | null;
  period_end: string | null;
  return_bps: number | null;
  policy_status: "TBD" | "approved";
}

// `execution_view.project` on the API side. Self-report fields and
// provider-verified dealing fields never derive from one another; this type
// keeps that split instead of merging them into one "outcome" shape.
export interface ExecutionOutcomeView {
  decision_id: string;
  purpose: "service" | "internal_business_analysis";
  unavailable: ExecutionUnavailable | null;
  adoption_status: AdoptionStatus | "unknown";
  execution_status: "member_reported" | "unknown";
  report_id: string | null;
  reported_at: string | null;
  reported_execution_at: string | null;
  verified_execution: boolean | null;
  source_kind: string | null;
  observed_at: string | null;
  period_start: string | null;
  period_end: string | null;
  currency: "TWD" | null;
  method: string | null;
  gaps: string[];
  net_profit_minor: number | null;
  change_minor: number | null;
  version: number | null;
  previous_version: number | null;
  correction_reason: ExecutionCorrection | null;
  evidence_ref: string | null;
  member_return_bps?: number | null;
  return_method_status?: "TBD" | "approved" | null;
  model_reference?: BenchmarkReference | null;
  pool_reference?: BenchmarkReference | null;
  original_version?: number | null;
  original_net_profit_minor?: number | null;
  original_currency?: "TWD" | null;
  original_period_start?: string | null;
  original_period_end?: string | null;
  previous_net_profit_minor?: number | null;
  previous_currency?: "TWD" | null;
  previous_period_start?: string | null;
  previous_period_end?: string | null;
}
