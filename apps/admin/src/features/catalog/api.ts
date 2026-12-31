import type {
  ApiProblem, CatalogListRow, DescriptionDraft, ImpactGroup, Page, PortfolioCatalogRecord, ResumeAttempt, ResumeClient,
  ResumeCommand, ResumeReadiness, ResumeReceipt, ReviewAction, ReviewDraft, RiskConfirmation, SentCommand, ServiceImpact,
  SyncCheck,
} from "./types";
import { impactDecisions, resumeConditions } from "./types";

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
    validGroup(data.active_services) && validGroup(data.pending_applications) && validGroup(data.pending_deliveries) &&
    validGroup(data.non_resumable_services) &&
    data.non_resumable_services.items.every(item => ["contract_terminated", "member_unsubscribed"].includes(item.reason)) &&
    pending.has("existing_service_handling") === (data.active_services.count > 0) &&
    pending.has("pending_application_handling") === (data.pending_applications.count > 0) &&
    pending.has("pending_delivery_handling") === (data.pending_deliveries.count > 0);
}

// A partial, repeated or mismatched answer cannot prove which conditions remain open.
function usableReadiness(data: ResumeReadiness, row: PortfolioCatalogRecord) {
  const paused = data?.paused_source;
  if (data?.tenant_id !== row.tenant_id || data.portfolio_ref !== row.portfolio_ref || paused?.record_id !== row.id ||
      paused.version !== row.version || paused.snapshot_version !== row.snapshot_version ||
      paused.source_snapshot_sha256 !== row.source_snapshot_sha256 || paused.listing_state !== "paused" ||
      (data.action_source !== null && typeof data.action_source?.record_id !== "string") ||
      !Number.isFinite(wireTime(data.as_of)) || !Array.isArray(data.conditions) || !Array.isArray(data.open_conditions) ||
      data.conditions.length !== resumeConditions.length || !usableImpact(data.service_impact, row)) return false;
  const byName = new Map(data.conditions.map(item => [item?.condition, item]));
  if (!resumeConditions.every(name => {
    const item = byName.get(name);
    return item && ["satisfied", "unmet", "unknown"].includes(item.status) &&
      (item.status === "satisfied" ? item.reason === null : typeof item.reason === "string") &&
      (item.review === null || typeof item.review?.id === "string");
  })) return false;
  const open = data.conditions.filter(item => item.status !== "satisfied").map(item => item.condition);
  return data.restriction_retained === open.length > 0 && String(data.open_conditions) === String(open) &&
    (byName.get("service_links")!.status === "satisfied") === (data.service_impact.status === "known");
}

// Only a receipt for this exact command proves the listing was restored.
function usableReceipt(data: ResumeReceipt, row: PortfolioCatalogRecord, command: ResumeCommand) {
  const summary = data?.resume_summary;
  const scope = summary?.resume_scope;
  const sent = command.resume_scope;
  return data?.id === row.id && data.tenant_id === row.tenant_id && data.portfolio_ref === row.portfolio_ref &&
    data.source_snapshot_sha256 === row.source_snapshot_sha256 && data.version === row.version + 1 &&
    data.listing_state !== "paused" && data.listing_state === summary?.restored_state && Array.isArray(data.reviews) &&
    summary.pause_review_id === command.pause_review_id && summary.service_impact_sha256 === command.service_impact_sha256 &&
    scope?.new_subscriptions === sent.new_subscriptions && scope.existing_services === sent.existing_services &&
    scope.replay_stale_signals === false && Array.isArray(summary.resumed_service_refs) &&
    String(summary.resumed_service_refs) === String([...command.resumed_service_refs].sort()) &&
    Array.isArray(summary.non_resumable_services) && Array.isArray(summary.deferred_application_refs);
}

// Sent resumes belong to one signed-in identity, which owns the fetcher. They outlive
// the screen, so leaving the page cannot drop a request whose result is unknown.
const sentResumes = new WeakMap<typeof fetch, Map<string, ResumeAttempt>>();
const sentCommands = new WeakMap<typeof fetch, Map<string, SentCommand>>();

export class CatalogApiError extends Error {
  constructor(public readonly problem: ApiProblem) {
    super(problem.detail);
  }
}

/**
 * Whether a refusal proves the command did not take effect. The service looks up the
 * original receipt before most checks, but refuses access before that lookup, so 401
 * and 403 say nothing about a request that was already sent once.
 */
export function isSettled(error: unknown, resent: boolean): error is CatalogApiError {
  if (!(error instanceof CatalogApiError) || error.problem.code === "idempotency_payload_mismatch") return false;
  const { status } = error.problem;
  return [404, 409, 412, 422, 428].includes(status) || (!resent && [401, 403].includes(status));
}

export interface Versioned<T> {
  value: T;
  etag: string;
  replayed: boolean;
}

export class FetchCatalogApi implements ResumeClient {
  readonly resumeAttempts: Map<string, ResumeAttempt>;
  /** Commands with an unknown result, by record. The service replays the original answer for the same key. */
  readonly unconfirmed: Map<string, SentCommand>;

  constructor(private readonly baseUrl = "/api/v1", private readonly fetcher: typeof fetch = fetch) {
    this.resumeAttempts = sentResumes.get(fetcher) ?? new Map();
    sentResumes.set(fetcher, this.resumeAttempts);
    this.unconfirmed = sentCommands.get(fetcher) ?? new Map();
    sentCommands.set(fetcher, this.unconfirmed);
  }

  async list(): Promise<Page<CatalogListRow>> {
    const page = await this.read<Page<PortfolioCatalogRecord>>(
      await this.fetcher(`${this.baseUrl}/catalog/portfolios`, { credentials: "same-origin" }),
    );
    // Keep the screen's fetcher and the selected revision together, never a global current user.
    const items = page.items.map(record => {
      const row: CatalogListRow = {
        ...record,
        readServiceImpact: (previous, signal) => this.previewServiceImpact(row, previous, signal),
        resumeClient: this,
      };
      return row;
    });
    return { ...page, items };
  }

  async get(id: string): Promise<Versioned<PortfolioCatalogRecord>> {
    const response = await this.fetcher(`${this.baseUrl}/catalog/portfolios/${encodeURIComponent(id)}`, { credentials: "same-origin", cache: "no-store" });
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

  review(record: PortfolioCatalogRecord, action: ReviewAction, draft: ReviewDraft, evidenceRef: string, key: string) {
    return this.command<PortfolioCatalogRecord>(record, "reviews", { action, ...draft, evidence_ref: evidenceRef }, key);
  }

  reviseDescription(record: PortfolioCatalogRecord, draft: DescriptionDraft, evidenceRef: string, key: string) {
    return this.command<PortfolioCatalogRecord>(record, "description-revisions", { ...draft, evidence_ref: evidenceRef }, key);
  }

  confirmResumeRisk(record: PortfolioCatalogRecord, body: RiskConfirmation, evidenceRef: string, key: string) {
    return this.command<PortfolioCatalogRecord>(record, "resume-risk-confirmations", {
      expected_portfolio_ref: record.portfolio_ref, expected_source_snapshot_sha256: record.source_snapshot_sha256,
      ...body, evidence_ref: evidenceRef,
    }, key);
  }

  /** Looks up the delivery of the original decision. It never sends the approval again. */
  checkSync(record: PortfolioCatalogRecord, key: string) {
    return this.command<SyncCheck>(record, "sync-checks", {}, key);
  }

  private async command<T>(record: PortfolioCatalogRecord, route: string, body: object, key: string): Promise<Versioned<T>> {
    const response = await this.fetcher(`${this.baseUrl}/catalog/portfolios/${encodeURIComponent(record.id)}/${route}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": key, "If-Match": `"${record.version}"` },
      body: JSON.stringify(body),
      credentials: "same-origin",
    });
    return {
      value: await this.read<T>(response),
      etag: response.headers.get("ETag") ?? "",
      replayed: response.headers.get("Idempotency-Replayed") === "true",
    };
  }

  async resumeReadiness(record: PortfolioCatalogRecord, signal?: AbortSignal): Promise<ResumeReadiness> {
    const params = new URLSearchParams({
      expected_version: String(record.version),
      expected_portfolio_ref: record.portfolio_ref,
      expected_source_snapshot_sha256: record.source_snapshot_sha256,
    });
    const response = await this.fetcher(
      `${this.baseUrl}/catalog/portfolios/${encodeURIComponent(record.id)}/resume-readiness?${params}`,
      { credentials: "same-origin", cache: "no-store", signal },
    );
    const data = await this.read<ResumeReadiness>(response);
    if (response.status !== 200 || !usableReadiness(data, record)) throw new Error("Invalid or stale resume readiness");
    return data;
  }

  async resume(record: PortfolioCatalogRecord, command: ResumeCommand, key: string): Promise<Versioned<ResumeReceipt>> {
    const result = await this.command<ResumeReceipt>(record, "resumes", command, key);
    if (!usableReceipt(result.value, record, command)) throw new Error("Unverified resume receipt");
    return result;
  }

  private async read<T>(response: Response): Promise<T> {
    const body = await response.json();
    if (!response.ok) throw new CatalogApiError(body as ApiProblem);
    return body as T;
  }
}
