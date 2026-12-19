import type { ApiProblem, CatalogListRow, ImpactGroup, Page, PortfolioCatalogRecord, ReviewAction, ServiceImpact } from "./types";
import { impactDecisions } from "./types";

function wireTime(value: string) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/.test(value)) return NaN;
  const date = new Date(value);
  // Reject normalized dates (e.g. February 30) instead of silently rolling into the next month.
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 19) === value.slice(0, 19) ? date.getTime() : NaN;
}

function validGroup(group: ImpactGroup) {
  if (!Array.isArray(group?.items) || group.count !== group.items.length) return false;
  const ids = new Set<string>();
  for (const item of group.items) {
    if (typeof item?.id !== "string" || !/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(item.id) ||
        item.id === "00000000-0000-0000-0000-000000000000" || ids.has(item.id) ||
        !Number.isSafeInteger(item.version) || item.version < 1) return false;
    ids.add(item.id);
  }
  return true;
}

// Check the wire evidence before displaying even a zero. The service owns the projection.
function usableImpact(data: ServiceImpact, row: PortfolioCatalogRecord, previous?: string) {
  if (data?.tenant_id !== row.tenant_id || data.record_id !== row.id || data.portfolio_ref !== row.portfolio_ref ||
      data.version !== row.version || data.snapshot_version !== row.snapshot_version ||
      data.source_snapshot_sha256 !== row.source_snapshot_sha256 ||
      data.published_listing_version !== row.published_listing_version ||
      (data.published_listing_version !== null && (!Number.isSafeInteger(data.published_listing_version) || data.published_listing_version < 1)) ||
      !Array.isArray(data.pending_decisions) ||
      !data.pending_decisions.every(decision => impactDecisions.includes(decision)) ||
      (previous !== undefined && data.preview_sha256 !== previous)) return false;
  const pending = new Set(data.pending_decisions);
  if (pending.size !== data.pending_decisions.length ||
      !pending.has("change_classification") || !pending.has("new_subscription_handling")) return false;
  if (data.status === "unknown") {
    return pending.size === 2 && data.association_snapshot === null && data.active_services === null && data.pending_applications === null &&
      data.preview_sha256 === null && ["unavailable", "incomplete", "unverified", "expired"].includes(data.reason);
  }
  const source = data.association_snapshot;
  const now = Date.now();
  return data.status === "known" && data.reason === null && typeof data.preview_sha256 === "string" &&
    /^[a-f0-9]{64}$/.test(data.preview_sha256) && source?.complete === true &&
    Number.isSafeInteger(source.source_version) && source.source_version > 0 &&
    wireTime(source.observed_at) <= now && now < wireTime(source.valid_until) &&
    validGroup(data.active_services) && validGroup(data.pending_applications) &&
    pending.has("existing_service_handling") === (data.active_services.count > 0) &&
    pending.has("pending_application_handling") === (data.pending_applications.count > 0);
}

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

  async list(): Promise<Page<CatalogListRow>> {
    const page = await this.read<Page<PortfolioCatalogRecord>>(
      await this.fetcher(`${this.baseUrl}/catalog/portfolios`, { credentials: "same-origin" }),
    );
    // Keep the screen's fetcher and the selected revision together, never a global current user.
    const items = page.items.map(record => {
      const row: CatalogListRow = {
        ...record,
        readServiceImpact: (previous, signal) => this.previewServiceImpact(row, previous, signal),
      };
      return row;
    });
    return { ...page, items };
  }

  async get(id: string): Promise<Versioned<PortfolioCatalogRecord>> {
    const response = await this.fetcher(`${this.baseUrl}/catalog/portfolios/${encodeURIComponent(id)}`, { credentials: "same-origin" });
    return { value: await this.read<PortfolioCatalogRecord>(response), etag: response.headers.get("ETag") ?? "", replayed: false };
  }

  async previewServiceImpact(record: PortfolioCatalogRecord, previous?: string, signal?: AbortSignal): Promise<ServiceImpact> {
    const params = new URLSearchParams({
      expected_version: String(record.version),
      expected_portfolio_ref: record.portfolio_ref,
      expected_source_snapshot_sha256: record.source_snapshot_sha256,
    });
    if (previous !== undefined) params.set("expected_preview_sha256", previous);
    const response = await this.fetcher(
      `${this.baseUrl}/catalog/portfolios/${encodeURIComponent(record.id)}/service-impact?${params}`,
      { credentials: "same-origin", cache: "no-store", signal },
    );
    const data = await this.read<ServiceImpact>(response);
    if (response.status !== 200 || !usableImpact(data, record, previous)) throw new Error("Invalid or stale service impact");
    return data;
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
