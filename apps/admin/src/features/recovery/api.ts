export const kinds = ["signature", "delivery", "refund"] as const;
export const states = ["waiting", "unknown", "failed", "succeeded", "closed"] as const;
export type Kind = typeof kinds[number];
export type State = typeof states[number];
export type Action = "query_original" | "handoff";
export type Reason = "callback_evidence_required" | "provider_confirmation_required" | "domain_follow_up";
export type Input = { action: Action; reason?: Reason };

export type Summary = {
  id: string; kind: Kind; related_id: string; state: State; domain_state: string; version: number;
  provider: string | null; provider_ref: string | null; correlation_id: string | null;
  lookup_key_sha256: string | null; started_at: string; wait_seconds: number;
  last_receipt: { kind: "callback" | "attempt"; ref: string; state: string; at: string } | null;
  last_lookup: { state: State; unavailable: boolean; provider_ref: string | null; at: string; correlation_id: string } | null;
  responsible_role: string | null; allowed_actions: Action[];
};

export type CaseDetail = Summary & { timeline: Array<{
  id: string; action: Action; actor_id: string; actor_role: string; assigned_role: string | null;
  reason: Reason | null; at: string; correlation_id: string; observation: State | null;
}> };

type Page = { items: Summary[]; counts: Record<State, number>; next_after: string | null };
type Versioned = { value: CaseDetail; etag: string };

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
    return { value: await this.read<CaseDetail>(response), etag: response.headers.get("ETag") ?? "" };
  }

  async act(kind: Kind, id: string, input: Input, etag: string, key: string): Promise<CaseDetail> {
    const response = await this.fetcher(`/api/v1/operations/recovery/${encodeURIComponent(id)}/actions?kind=${kind}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "If-Match": etag, "Idempotency-Key": key },
      body: JSON.stringify(input),
    });
    return this.read<CaseDetail>(response);
  }

  private async read<T>(response: Response): Promise<T> {
    if (!response.ok) {
      const data = await response.json().catch(() => ({})) as { detail?: string; correlation_id?: string };
      throw new RecoveryProblem(response.status, data.detail ?? "無法取得處理結果。", data.correlation_id);
    }
    return await response.json() as T;
  }
}
