import type { Workspace, WorkspaceSummary } from "./types";

const BASE = "/api/v1/member-portfolio-workspaces";

export class MemberWorkspaceError extends Error {
  constructor(readonly status: number, readonly code: string) {
    super(code);
  }
}

export class MemberPortfolioApi {
  constructor(private readonly fetcher: typeof fetch) {}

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
