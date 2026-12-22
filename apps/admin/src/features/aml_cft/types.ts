export type ScreeningState = "pending" | "clear" | "possible_match" | "confirmed_match" | "identity_conflict" | "edd_required" | "error";
export type CaseState = "open" | "under_review" | "escalated" | "cleared" | "rejected" | "closed";
export type RiskLevel = "low" | "standard" | "high";
export type ClearanceDecision = "pending" | "approved" | "denied" | "expired";

export interface AmlScreening {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  application_id: string;
  customer_id: string;
  provider_ref: string;
  policy_version: string;
  list_version: string | null;
  state: ScreeningState;
  result_asset_id: string | null;
  screened_at: string | null;
  expires_at: string | null;
  case_id: string | null;
}

export interface AmlCase {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  customer_id: string;
  application_id: string;
  screening_ids: string[];
  state: CaseState;
  risk_level: RiskLevel;
  assignee_id: string | null;
  restricted_evidence_ids: string[];
  opened_at: string;
  next_review_due_at: string | null;
}

export interface AmlCaseInvestigation extends AmlCase {
  policy_status: "TBD";
  evidence_previews: { asset_id: string; text: string }[];
  screenings: {
    id: string; provider: string; list_version: string | null; result: ScreeningState;
    policy_version: string; screened_at: string; result_asset_id: string | null;
  }[];
  third_party_payments: { original_payment_id: string; policy_version: string }[];
  actions: { id: string; actor_id: string; action: string; reason_code: string; occurred_at: string; note_asset_id: string }[];
}

export interface CheckStatus {
  application_id: string;
  status: "pending" | "approved" | "denied";
}

export interface CheckStatusList {
  items: CheckStatus[];
  next_cursor: string | null;
  allowed_actions: string[];
}

export type InvestigationAction = "request_edd" | "record_investigation" | "escalate";
export type ReviewAction = "approve" | "deny" | "request_information";

export interface BusinessClearance {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  application_id: string;
  customer_id: string;
  decision: ClearanceDecision;
  decided_at: string | null;
  expires_at: string | null;
  policy_version: string;
}

export interface AmlDeclarationReceipt {
  id: string;
  tenant_id: string;
  version: number;
  created_at: string;
  updated_at: string;
  allowed_actions: string[];
  application_id: string;
  received_at: string;
  state: "received" | "requires_information";
  is_business_clearance: false;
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

// Every M04 restricted screen must cover all eight states below; a server
// `allowed_actions` list, never a client-side role guess, decides which
// buttons render enabled.
export type ViewState<T> =
  | { kind: "loading" }
  | { kind: "empty"; message: string }
  | { kind: "denied"; correlationId?: string }
  | { kind: "stale"; value: T; message: string; lastSuccessAt?: string | null }
  | { kind: "conflict"; value: T; currentVersion: number; message: string }
  | { kind: "processing"; value?: T; receiptId: string }
  | { kind: "error"; problem: ApiProblem }
  | { kind: "ready"; value: T; message?: string };

// DEV-4 /aml/cases/{aml_case_id}/filing. Never project these into AmlCase.
export type FilingCommand =
  | { action: "draft"; content: string; restricted_evidence_ids: string[] }
  | { action: "correct"; content: string; restricted_evidence_ids: string[]; correction_of: number }
  | { action: "approve" | "return"; revision: number; document_sha256: string; reason: string }
  | { action: "submit"; revision: number; approval_sha256: string };

interface FilingChannel {
  tenant_id: string;
  submission_id: string;
  provider: string;
  approval_sha256: string;
}

export interface FilingSummary {
  version: number;
  revision: number;
  state: "draft" | "returned" | "approved" | "pending" | "accepted" | "correction_required";
  document_sha256: string;
  approval_sha256: string | null;
  submission_id: string | null;
  receipt: (FilingChannel & { receipt_id: string; outcome: "accepted" | "correction_required" }) | null;
}

export interface FilingRevision extends FilingSummary {
  document: {
    tenant_id: string;
    case_id: string;
    revision: number;
    maker_id: string;
    created_at: string;
    content: string;
    evidence: [string, string][];
    correction_of: number | null;
    original_receipt_id: string | null;
  };
  decision: {
    document_sha256: string;
    reviewer_id: string;
    decided_at: string;
    case_version: number;
    decision: "approve" | "return";
    reason: string;
  } | null;
  intent: (FilingChannel & { submitted_by: string; submitted_at: string }) | null;
  received_at: string | null;
}

export interface FilingHistory {
  version: number;
  revisions: FilingRevision[];
}
