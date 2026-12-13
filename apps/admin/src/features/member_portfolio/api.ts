import type { WithdrawableAuthorization, WithdrawalPage, Workspace, WorkspaceSummary } from "./types";

const BASE = "/api/v1/member-portfolio-workspaces";

export class MemberWorkspaceError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string) {
    super(code);
    this.status = status;
    this.code = code;
  }
}

export class MemberPortfolioApi {
  private readonly fetcher: typeof fetch;

  constructor(fetcher: typeof fetch) {
    this.fetcher = fetcher;
  }

  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    const response = await this.fetcher(`${BASE}${path}`, init);
    const body = await response.json();
    if (!response.ok) throw new MemberWorkspaceError(response.status, body.code ?? "MEMBER_REQUEST_FAILED");
    return body as T;
  }

  list(cursor?: string) {
    return this.request<{ items: WorkspaceSummary[]; next_cursor: string | null }>(
      cursor ? `?cursor=${encodeURIComponent(cursor)}` : "",
    );
  }

  listWithdrawable(cursor?: string) {
    const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : "";
    return this.request<WithdrawalPage>(`/withdrawable-authorizations${query}`);
  }

  withdraw(row: WithdrawableAuthorization, policy: Pick<WithdrawalPage, "policy_version" | "policy_sha256">, key: string) {
    return this.mutate(row.contract_id, "/authorization", row.version, key, {
      scopes: [], policy_version: policy.policy_version, policy_sha256: policy.policy_sha256,
    });
  }

  get(contract: string) {
    return this.request<Workspace>(`/${encodeURIComponent(contract)}`);
  }

  mutate(contract: string, path: string, version: number, key: string, body: object) {
    return this.request(`/${encodeURIComponent(contract)}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "If-Match": `"${version}"`, "Idempotency-Key": key },
      body: JSON.stringify(body),
    });
  }
}
