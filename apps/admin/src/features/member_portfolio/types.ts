export type Purpose = "member_portfolio_analysis" | "member_execution_reporting";
export type WorkspaceState = "service_inactive" | "authorization_required" | "source_required" | "source_stale" | "active";
export type AdoptionStatus = "adopted" | "not_adopted";
export type WorkspaceAction = "set_member_portfolio_authorization" | "bind_member_portfolio_source" | "report_member_portfolio_adoption";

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
  bound_at: string;
}

export interface DecisionReference {
  decision_id: string;
  decided_at: string;
  research_kind: "shared" | "supplemental" | null;
  report_version_id: string | null;
  publication_id: string | null;
  adoption_status: AdoptionStatus | "unknown";
  execution_status: "member_reported" | "unknown";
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
  policy_status: "TBD";
  policy_version: string;
  policy_sha256: string;
  policy_text: string;
  authorization: Authorization | null;
  authorization_history: Authorization[];
  portfolio: PortfolioReference | null;
  source_history: PortfolioReference[];
  entitlement_id: string | null;
  entitlement_valid_until: string | null;
  decisions: DecisionReference[];
  adoption_reports: AdoptionReport[];
  allowed_actions: WorkspaceAction[];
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
}
