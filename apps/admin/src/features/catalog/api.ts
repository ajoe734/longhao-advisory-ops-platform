import type { ApiProblem, Page, PortfolioCatalogRecord, ReviewAction } from "./types";

export class CatalogApiError extends Error {
  constructor(public readonly problem: ApiProblem) {
    super(problem.detail);
  }
}

export interface Versioned<T> {
  value: T;
  etag: string;
  replayed: boolean;
}

export class FetchCatalogApi {
  constructor(private readonly baseUrl = "/api/v1", private readonly fetcher: typeof fetch = fetch) {}

  async list(): Promise<Page<PortfolioCatalogRecord>> {
    return this.read<Page<PortfolioCatalogRecord>>(await this.fetcher(`${this.baseUrl}/catalog/portfolios`, { credentials: "same-origin" }));
  }

  async get(id: string): Promise<Versioned<PortfolioCatalogRecord>> {
    const response = await this.fetcher(`${this.baseUrl}/catalog/portfolios/${encodeURIComponent(id)}`, { credentials: "same-origin" });
    return { value: await this.read<PortfolioCatalogRecord>(response), etag: response.headers.get("ETag") ?? "", replayed: false };
  }

  async review(id: string, etag: string, action: ReviewAction, reasonCode: string, evidenceRef: string, key: string): Promise<Versioned<PortfolioCatalogRecord>> {
    const response = await this.fetcher(`${this.baseUrl}/catalog/portfolios/${encodeURIComponent(id)}/reviews`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": key, "If-Match": etag },
      body: JSON.stringify({ action, reason_code: reasonCode, evidence_ref: evidenceRef }),
      credentials: "same-origin",
    });
    return {
      value: await this.read<PortfolioCatalogRecord>(response),
      etag: response.headers.get("ETag") ?? "",
      replayed: response.headers.get("Idempotency-Replayed") === "true",
    };
  }

  private async read<T>(response: Response): Promise<T> {
    const body = await response.json();
    if (!response.ok) throw new CatalogApiError(body as ApiProblem);
    return body as T;
  }
}
