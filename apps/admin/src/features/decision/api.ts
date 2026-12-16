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
export type CaseState = "received" | "opened" | "needs_evidence" | "returned" | "handed_off";
export type InboxAction = "take" | "request_evidence" | "return_to_source" | "reopen" | "retain_original" | "link_research" | "supplement" | "assign_research";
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
  state: CaseState;
  decided_at: string;
  received_at: string;
  decision_type: Direction;
  primary_change: Change;
  linked_report_version_id: string | null;
  review_case_id: string | null;
  conflict_pending: boolean;
};

type Conflict = {
  payload_sha256: string; received_at: string; resolved_at: string | null; resolution_reason: string | null;
  query_state: "not_found" | "confirmed" | null; source_time: string | null; queried_at: string | null;
};
// The backend's source_quarantine rows (intake-time isolation) never carry a
// resolution_reason or query_state -- those only exist on a case's own
// conflicts, resolved through retain_original, not through this read-only
// receipt list.
type SourceQuarantine = Omit<Conflict, "query_state" | "resolution_reason" | "queried_at"> & {
  event_id: string; reason_code: string; correlation_id: string;
};
export type SourceBlock = {
  reason_code: string; source_time: string | null; blocked_at: string; resolved_at: string | null;
};
type FormalResearch = {
  report_id: string;
  report_version_id: string;
  publication_id: string;
  title: string;
  version_number: number;
  report_content_sha256: string;
  signed_at: string;
  published_at: string;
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
  state: CaseState;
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
  conflicts: Array<Conflict & { event_version: number }>;
  conflict_pending: boolean;
  source_block: SourceBlock | null;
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
};
type InboxQuery = { portfolio_kind?: string; q?: string; after_id?: string; review_case_id?: string };
type InboxPage = {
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
