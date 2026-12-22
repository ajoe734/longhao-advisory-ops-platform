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

// A list row can carry a read bound to its screen's authorized client. Plain
// records (e.g. a history response) do not carry that client or grant access.
export interface CatalogListRow extends PortfolioCatalogRecord {
  readonly readServiceImpact?: (previous?: string, signal?: AbortSignal) => Promise<ServiceImpact>;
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
