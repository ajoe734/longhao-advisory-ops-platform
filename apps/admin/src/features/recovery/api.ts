export const kinds = ["signature", "delivery", "refund", "payment", "publication", "legendflow_sync"] as const;
export const states = ["waiting", "unknown", "failed", "succeeded", "closed"] as const;
export type Kind = typeof kinds[number];
export type State = typeof states[number];
export type Action = "query_original" | "handoff";
export type Reason = "callback_evidence_required" | "provider_confirmation_required" | "domain_follow_up";
export type Plan = "attach_receipt" | "replay_event" | "repair_data" | "manual_resolution";
export type RootCause = "provider_timeout" | "callback_lost" | "data_mismatch" | "operator_error" | "undetermined";
export type FollowUp = "none" | "provider_improvement" | "control_fix" | "data_repair" | "investigation";
export type Step = { action: "propose_plan"; plan: Plan } | { action: "approve_plan" } | { action: "close"; root_cause: RootCause; follow_up: FollowUp };
export type Input = { action: "query_original" } | { action: "handoff"; reason: Reason };

export type Summary = {
  id: string; kind: Kind; related_id: string; state: State; domain_state: string; version: number;
  provider: string | null; provider_ref: string | null; correlation_id: string | null;
  lookup_key_sha256: string | null; started_at: string; wait_seconds: number;
  last_receipt: { kind: "callback" | "attempt"; ref: string; state: string; at: string } | null;
  last_lookup: { state: State; unavailable: boolean; provider_ref: string | null; at: string; correlation_id: string } | null;
  responsible_role: string | null; allowed_actions: Action[]; resolution?: CaseResolution;
};

type Lookup = NonNullable<Summary["last_lookup"]>;
export type CaseResolution = {
  plans: Plan[]; allowed_actions: Step["action"][];
  plan: {
    plan: Plan; proposed_by: string; proposed_role: string; proposed_at: string; evidence: Lookup | null; current: boolean;
    approval: { actor_id: string; actor_role: string; at: string } | null;
  } | null;
  closure: { root_cause: RootCause; follow_up: FollowUp; actor_id: string; actor_role: string; at: string; effects: number; domain_state: string; current: boolean } | null;
};

export type CaseDetail = Summary & { timeline: Array<{
  id: string; action: Action | Step["action"]; plan?: Plan; root_cause?: RootCause; follow_up?: FollowUp; actor_id: string; actor_role: string; assigned_role: string | null;
  reason: Reason | null; at: string; correlation_id: string; observation: State | null;
}> };

type Page = { items: Summary[]; counts: Record<State, number>; next_after: string | null };
export type Versioned = { value: CaseDetail; etag: string; readAt: string };
export type Command = Readonly<{
  kind: Kind; id: string; etag: string; body: string; key: string;
}>;

export class RecoveryProblem extends Error {
  constructor(public readonly status: number, detail: string, public readonly correlation?: string) { super(detail); }
}

export class RecoveryApi {
  constructor(private readonly fetcher: typeof fetch) {}

  async list(query: URLSearchParams, signal?: AbortSignal): Promise<Page> {
    const response = await this.fetcher(`/api/v1/operations/recovery?${query}`, { signal });
    return this.read<Page>(response);
  }

  async get(kind: Kind, id: string, signal?: AbortSignal): Promise<Versioned> {
    const response = await this.fetcher(`/api/v1/operations/recovery/${encodeURIComponent(id)}?kind=${kind}`, { signal });
    const value = await this.readCase(response, kind, id);
    const etag = response.headers.get("ETag");
    return { value, etag: etag === `"${value.version}"` ? etag : "", readAt: new Date().toISOString() };
  }

  async act({ kind, id, etag, key, body }: Command) {
    const response = await this.fetcher(`/api/v1/operations/recovery/${encodeURIComponent(id)}/actions?kind=${kind}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "If-Match": etag, "Idempotency-Key": key },
      body,
    });
    const value = await this.readCase(response, kind, id);
    if (etag !== `"${value.version - 1}"`) throw new Error("RECOVERY_VERSION_MISMATCH");
    return { value, replayed: response.headers.get("Idempotency-Replayed") === "true" };
  }

  private async readCase(response: Response, kind: Kind, id: string): Promise<CaseDetail> {
    const value = await this.read<CaseDetail>(response);
    if (response.status !== 200 || value?.id !== id || value.kind !== kind
      || !Number.isSafeInteger(value.version) || value.version < 1
      || !Array.isArray(value.allowed_actions) || !Array.isArray(value.timeline)) {
      throw new Error("INVALID_RECOVERY_CASE");
    }
    return value;
  }

  private async read<T>(response: Response): Promise<T> {
    if (!response.ok) {
      const data = await response.json().catch(() => ({})) as { detail?: string; correlation_id?: string };
      throw new RecoveryProblem(response.status, data?.detail ?? "無法取得處理結果。", data?.correlation_id);
    }
    return await response.json() as T;
  }
}
