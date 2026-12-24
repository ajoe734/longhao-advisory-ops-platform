export type ListingState = "pending_product" | "pending_research" | "pending_compliance" | "approved" | "changes_requested" | "paused" | "quarantined";
export type ReviewAction = "product_verified" | "research_verified" | "compliance_approved" | "request_changes" | "pause";

export interface SourceRef {
  system: string;
  external_id: string;
  kind: string;
  version?: string;
  checksum_sha256?: string;
}

export interface CatalogReview {
  id: string;
  actor_id: string;
  role: string;
  action: ReviewAction;
  reason_code: string;
  evidence_ref: string;
  decided_at: string;
  note: string | null;
}

export interface PortfolioCatalogRecord {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: ReviewAction[];
  portfolio_ref: string;
  portfolio_name: string;
  strategy_category: string;
  market: string;
  agent_ref: string;
  pool_ref: string;
  pool_legal_entity_name: string;
  snapshot_version: number;
  listing_state: ListingState;
  integrity_codes: string[];
  source_occurred_at: string;
  risk_as_of: string;
  risk_level: string;
  performance_period_start: string;
  performance_period_end: string;
  performance_as_of: string;
  performance_return_bps?: number | null;
  performance_verified: boolean;
  description_version: string;
  risk_disclosure_version: string;
  published_listing_version: number | null;
  source_snapshot_sha256: string;
  client_description: string;
  source_refs: Record<string, SourceRef | null>;
  reviews: CatalogReview[];
}

export const impactDecisions = [
  "change_classification", "new_subscription_handling", "existing_service_handling", "pending_application_handling",
] as const;
export type ImpactDecision = typeof impactDecisions[number];

interface ImpactSource {
  tenant_id: string;
  record_id: string;
  portfolio_ref: string;
  version: number;
  snapshot_version: number;
  source_snapshot_sha256: string;
  published_listing_version: number | null;
  pending_decisions: ImpactDecision[];
}

export interface ImpactGroup {
  count: number;
  items: { id: string; version: number }[];
}

export interface KnownImpact extends ImpactSource {
  status: "known";
  reason: null;
  association_snapshot: { source_version: number; observed_at: string; valid_until: string; complete: true };
  active_services: ImpactGroup;
  pending_applications: ImpactGroup;
  preview_sha256: string;
}

export interface UnknownImpact extends ImpactSource {
  status: "unknown";
  reason: "unavailable" | "expired" | "unverified" | "incomplete";
  association_snapshot: null;
  active_services: null;
  pending_applications: null;
  preview_sha256: null;
}

export type ServiceImpact = KnownImpact | UnknownImpact;

export const resumeConditions = [
  "pause_release", "current_approval", "source_recovery", "risk_level", "product_review", "research_review",
  "compliance_review", "service_links", "data_freshness", "display_rights",
] as const;
export type ResumeConditionName = typeof resumeConditions[number];

export interface ResumeSource {
  record_id: string;
  version: number;
  snapshot_version: number;
  source_snapshot_sha256: string;
  listing_state: ListingState;
  received_at: string;
  integrity_codes: string[];
}

export interface ResumeCondition {
  condition: ResumeConditionName;
  status: "satisfied" | "unmet" | "unknown";
  reason: string | null;
  source: ResumeSource;
  review: CatalogReview | null;
  pending_role: string | null;
  details: Record<string, unknown>;
}

export interface ResumeReadiness {
  tenant_id: string;
  portfolio_ref: string;
  paused_source: ResumeSource;
  action_source: ResumeSource | null;
  restriction_retained: boolean;
  open_conditions: ResumeConditionName[];
  pending_roles: string[];
  conditions: ResumeCondition[];
  service_impact: ServiceImpact;
  as_of: string;
}

export type ExclusionReason = "contract_terminated" | "member_unsubscribed" | "pending_individual_review";

export interface ResumeScope {
  new_subscriptions: "resume" | "keep_paused";
  existing_services: "resume_verified" | "keep_paused";
  replay_stale_signals: false;
}

// Resume is its own command with its own route. It is not a ReviewAction.
export interface ResumeCommand {
  expected_portfolio_ref: string;
  expected_source_snapshot_sha256: string;
  reason_code: string;
  evidence_ref: string;
  pause_review_id: string;
  research_review_id: string;
  source_recovery_evidence_ref: string;
  source_freshness_valid_until: string;
  policy_decision_refs: { data_freshness: string; display_rights: string };
  service_impact_sha256: string;
  resume_scope: ResumeScope;
  resumed_service_refs: string[];
  excluded_service_refs: { service_ref: string; reason: ExclusionReason }[];
  note: string | null;
}

export interface ResumeReceipt extends PortfolioCatalogRecord {
  resume_summary: {
    restored_state: ListingState;
    pause_review_id: string;
    resume_review_id: string;
    service_impact_sha256: string;
    resume_scope: ResumeScope;
    resumed_service_refs: string[];
    non_resumable_services: { service_ref: string; reason: ExclusionReason; resumable: false; in_service_impact: boolean }[];
    deferred_application_refs: string[];
  };
}

export type ResumeOutcome =
  | { kind: "unknown"; message?: string }
  | { kind: "refused"; message: string }
  | { kind: "confirmed"; receipt: ResumeReceipt; replayed: boolean };

// The request exactly as first sent. A resend reuses the key, version and body.
export interface ResumeAttempt {
  readonly key: string;
  readonly record: PortfolioCatalogRecord;
  readonly command: ResumeCommand;
  readonly sent: string;
  readonly outcome: ResumeOutcome;
}

export interface ResumeClient {
  readonly resumeAttempts: Map<string, ResumeAttempt>;
  get(id: string): Promise<{ value: PortfolioCatalogRecord }>;
  resumeReadiness(record: PortfolioCatalogRecord, signal?: AbortSignal): Promise<ResumeReadiness>;
  resume(record: PortfolioCatalogRecord, command: ResumeCommand, key: string): Promise<{ value: ResumeReceipt; replayed: boolean }>;
}

// A list row can carry a read bound to its screen's authorized client. Plain
// records (e.g. a history response) do not carry that client or grant access.
export interface CatalogListRow extends PortfolioCatalogRecord {
  readonly readServiceImpact?: (previous?: string, signal?: AbortSignal) => Promise<ServiceImpact>;
  readonly resumeClient?: ResumeClient;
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
  | { kind: "conflict"; value: T; currentVersion: number; message: string }
  | { kind: "error"; problem: ApiProblem }
  | { kind: "ready"; value: T };
