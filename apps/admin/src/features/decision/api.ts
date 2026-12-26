type Instrument = { market: string; instrument_code: string };
export type Portfolio = {
  kind: "model" | "member";
  portfolio_ref: string;
  agent_ref: string;
  agent_ref_version?: string;
  owner_ref: string;
  pool_ref: string | null;
};

export type Direction = "entry" | "increase" | "decrease" | "exit" | "rebalance";
type Stage = "received" | "opened" | "needs_evidence" | "returned" | "handed_off";
// The shared queue label dictionary also accepts source-specific labels.
export type CaseState = Stage | "declined" | `source_${string}`;
type DecisionState = Stage | "declined" | "source_expired" | "source_withdrawn";
export type InboxAction = "take" | "request_evidence" | "return_to_source" | "reopen" | "retain_original" | "link_research" | "supplement" | "assign_research"
  | "query_source" | "adopt_version" | "decline" | "set_deadline" | "classify_anomaly";
export type NextStep = "take" | "select_research" | "await_source" | "query_source" | "resolve_conflict"
  | "assign_research" | "continue_research" | "closed";
export type EvidenceField = "evidence" | "rationale" | "assumptions" | "risks" | "data_at" | "decided_at"
  | "executed_at" | "research_at" | "before" | "after" | "portfolio";
export type CorrectionField = Exclude<EvidenceField, "assumptions" | "risks"> | "schema_version" | "instrument" | "decision_type";
export type AddedClass = "missing_field" | "time_reversed" | "entity_mismatch";
export type AnomalyClass = AddedClass | "content_conflict";
export type Anomaly = {
  target_payload_sha256: string | null; open: boolean; system_classes: AnomalyClass[];
  added: Array<{ anomaly_class: AddedClass; reason: string; recorded_by: string; recorded_at: string }>;
};
type InboxRole = "pantheon_adapter" | "analyst" | "research_supervisor";

type Holding = { instrument: Instrument; weight_pct: string };
type Change = { instrument: Instrument; before_pct: string; after_pct: string; delta_pct: string };
type DecisionEvent = {
  event_id: string;
  event_version: number;
  payload_sha256: string;
  portfolio: Portfolio;
  instrument: Instrument;
  decision_type: Direction;
  rationale: string;
  data_at: string;
  decided_at: string;
  executed_at: string | null;
  research_at: string | null;
  before: Holding[];
  after: Holding[];
  evidence: Array<{ asset_id: string; sha256: string }>;
};

export type CaseSummary = {
  id: string;
  event_id: string;
  portfolio: Portfolio;
  instrument: Instrument;
  state: DecisionState;
  decided_at: string;
  received_at: string;
  decision_type: Direction;
  primary_change: Change;
  linked_report_version_id: string | null;
  review_case_id: string | null;
  conflict_pending: boolean;
  source_block: SourceBlock | null;
  event_version: number;
  data_at: string;
  owner_actor_id: string | null;
  assigned_analyst_id: string | null;
  due_at: string | null;
  next_step: NextStep;
};

export type QueryResult = "confirmed" | "not_found" | "identity_mismatch" | "evidence_invalid"
  | "content_invalid" | "digest_mismatch";
export type Conflict = {
  resolution: "retained" | "adopted" | "declined" | null;
  payload_sha256: string; received_at: string; event_version: number; resolved_at: string | null;
  resolution_reason: string | null; resolved_by: string | null;
  query_state: QueryResult | null; query_reason: string | null; authority_sha256: string | null;
  source_time: string | null; queried_at: string | null;
  changed_fields: string[] | null; conflicting_rationale: string | null;
};
type SourceQuarantine = Pick<Conflict, "payload_sha256" | "received_at" | "resolved_at" | "source_time"> & {
  event_id: string; reason_code: string; correlation_id: string;
  portfolio_kind: Portfolio["kind"]; event_version: number | null; system_classes?: AnomalyClass[];
  correction_fields?: CorrectionField[];
};
export type SourceBlock = {
  reason_code: string; source_time: string | null; blocked_at: string; resolved_at: string | null;
  source_version: number | null; event_version: number | null;
};
type ResearchSupport = {
  direction: "long" | "short";
  supported_decision_types: Direction[];
  as_of: string;
  valid_until: string;
  assumptions: Array<{ id: string; statement: string; valid_until: string }>;
  risks: Array<{ code: string; summary: string }>;
};
export type FormalResearch = {
  support?: ResearchSupport;
  report_id: string;
  report_version_id: string;
  publication_id: string;
  title: string;
  version_number: number;
  report_content_sha256: string;
  signed_at: string;
  published_at: string;
};
export type EvidenceRequest = {
  items: Array<{ field: EvidenceField; data_period: string | null; reference: string | null; note: string | null }>;
  due_at: string | null; reason: string; requested_at: string; requested_by: string; resolved_at: string | null;
};
export type SupersededVersion = {
  event: DecisionEvent; changes: Change[]; received_at: string; replaced_at: string; replaced_by: string;
  reason: string; linked_research: FormalResearch | null;
};
export type SourceStatus = {
  decision_case_id: string;
  case_version: number;
  checked_at: string;
  source: {
    state: "current" | "expired" | "withdrawn" | "changed" | "unknown";
    reason_code: string | null; source_time: string | null; source_version: number | null;
  };
  evidence: Array<{ asset_id: string; sha256: string; state: "available" | "missing" | "unknown" }>;
  receipt_count: number;
  receipts: Array<{ received_at: string; payload_sha256: string; kind: "original" | "duplicate" | "conflict" }>;
  impact: {
    state: "none" | "affected" | "unknown"; unsigned_reports: number | null; signed_reports: number | null;
    publications: Array<{
      publication_id: string; report_version_id: string; state: string; recipient_count: number;
      event_sha256: string | null; published_at: string | null;
    }>;
  };
  excluded_research: Array<{
    report_id: string; report_version_id: string; title: string; version_number: number; reasons: string[];
  }>;
};
type MemberBinding = {
  member_id: string;
  customer_id: string;
  authorization_version: number;
  profile_version: number;
  entitlement_version: number;
};

export type DecisionCase = {
  id: string;
  version: number;
  state: DecisionState;
  event: DecisionEvent;
  received_at: string;
  changes: Change[];
  owner_actor_id: string | null;
  review_case_id: string | null;
  assigned_analyst_id: string | null;
  eligible_analysts: Array<{ actor_id: string; label: string }>;
  allowed_actions: InboxAction[];
  linked_research: FormalResearch | null;
  formal_research: FormalResearch[];
  member_binding: MemberBinding | null;
  conflicts: Conflict[];
  source_history: SourceBlock[];
  conflict_pending: boolean;
  source_block: SourceBlock | null;
  next_step: NextStep | null;
  deadline: { due_at: string; approved_by: string; approved_at: string; reason: string } | null;
  event_received_at: string;
  evidence_requests: EvidenceRequest[];
  superseded_versions: SupersededVersion[];
  anomalies: Anomaly[];
  timeline: Array<{
    action: InboxAction | "receive" | "quarantine";
    actor_id: string;
    actor_role: InboxRole;
    next_role: InboxRole | null;
    reason: string | null;
    recorded_at: string;
    correlation_id: string;
  }>;
};

export type ActionRequest = {
  action: InboxAction; reason: string; report_version_id?: string; analyst_id?: string;
  target_payload_sha256?: string;
  anomaly_class?: AddedClass;
  items?: Array<{ field: EvidenceField; data_period?: string; reference?: string; note?: string }>;
  due_at?: string;
};
type InboxQuery = { portfolio_kind?: string; q?: string; after_id?: string; review_case_id?: string };
export type InboxPage = {
  items: CaseSummary[];
  next_after_id: string | null;
  counts: Record<"pending" | "needs_evidence" | "returned" | "quarantined", number>;
  source_quarantine: SourceQuarantine[];
};
type Problem = { code: string; detail: string; correlation_id?: string };
export type VersionedCase = { value: DecisionCase; etag: string };

export class DecisionProblem extends Error {
  readonly status: number;
  readonly problem: Problem;

  constructor(status: number, problem: Problem) {
    super(problem.detail);
    this.status = status;
    this.problem = problem;
  }
}

export class DecisionApi {
  private readonly fetcher: typeof fetch;

  constructor(fetcher: typeof fetch) {
    this.fetcher = fetcher;
  }

  async list(options: InboxQuery, signal?: AbortSignal): Promise<InboxPage> {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(options)) {
      if (value) query.set(key, value);
    }
    const response = await this.fetcher(`/api/v1/decision-cases?${query}`, { signal });
    return this.read(response);
  }

  async get(id: string, signal?: AbortSignal): Promise<VersionedCase> {
    const response = await this.fetcher(`/api/v1/decision-cases/${encodeURIComponent(id)}`, { signal });
    return { value: await this.read(response), etag: response.headers.get("ETag") ?? "" };
  }

  /** Asks the source again. Reading it changes nothing on the case. */
  async status(id: string, signal?: AbortSignal): Promise<SourceStatus> {
    return this.read(await this.fetcher(`/api/v1/decision-cases/${encodeURIComponent(id)}/source-status`, { signal }));
  }

  async act(id: string, etag: string, key: string, body: ActionRequest): Promise<DecisionCase> {
    const response = await this.fetcher(`/api/v1/decision-cases/${encodeURIComponent(id)}/actions`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "If-Match": etag, "Idempotency-Key": key },
      body: JSON.stringify(body),
    });
    return this.read(response);
  }

  private async read<T>(response: Response): Promise<T> {
    if (!response.ok) {
      const body = await response.json().catch(() => ({
        code: "DECISION_RESPONSE_UNAVAILABLE", detail: "無法讀取服務回應，請稍後重試。",
      }));
      throw new DecisionProblem(response.status, body as Problem);
    }
    return await response.json() as T;
  }
}
