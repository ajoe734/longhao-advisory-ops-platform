import type { AmlCase, AmlCaseInvestigation, AmlDeclarationReceipt, AmlScreening, ApiProblem, BusinessClearance, CaseListView,
  CheckStatusList, CursorList, FilingCommand, FilingHistory, FilingListView, FilingRevision, FilingSummary, FilingWorkItem,
  NoFilingDecision, Page, ScreeningEntry } from "./types";

export class M04ApiError extends Error {
  constructor(public readonly problem: ApiProblem) {
    super(problem.detail);
  }
}

export interface Versioned<T> {
  value: T;
  etag: string;
  replayed: boolean;
}

// The GET schema permits a summary even on the detail route.
export type CaseSnapshot = AmlCase & Partial<AmlCaseInvestigation>;

export interface M04Api {
  submitDeclaration(applicationId: string, body: Record<string, unknown>, key: string, etag?: string): Promise<Versioned<AmlDeclarationReceipt>>;
  startScreening(body: Record<string, unknown>, key: string): Promise<Versioned<AmlScreening>>;
  listScreenings(params?: { application_id?: string; cursor?: string; limit?: number }): Promise<CursorList<ScreeningEntry>>;
  listFilings(params?: { view?: FilingListView; cursor?: string; limit?: number }): Promise<CursorList<FilingWorkItem>>;
  listCases(params?: { state?: string; view?: CaseListView; reference?: string; cursor?: string; limit?: number; asOf?: string }): Promise<Page<AmlCase>>;
  getCase(caseId: string): Promise<Versioned<CaseSnapshot>>;
  getFiling(item: AmlCase): Promise<Versioned<FilingHistory>>;
  commandFiling(caseId: string, etag: string, body: FilingCommand, key: string): Promise<Versioned<FilingSummary | NoFilingDecision>>;
  listCheckStatuses(params?: { application_id?: string; cursor?: string; limit?: number }): Promise<CheckStatusList>;
  referThirdPartyPayment(originalPaymentId: string, key: string): Promise<Versioned<{ status: "received" }>>;
  addCaseAction(caseId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<AmlCase>>;
  decideCase(caseId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<BusinessClearance>>;
  getBusinessClearance(applicationId: string): Promise<Versioned<BusinessClearance>>;
}

export class FetchM04Api implements M04Api {
  constructor(private readonly baseUrl = "/api/v1", private readonly fetcher: typeof fetch = fetch) {}

  submitDeclaration(applicationId: string, body: Record<string, unknown>, key: string, etag?: string) {
    return this.command<AmlDeclarationReceipt>("POST", `/applications/${encodeURIComponent(applicationId)}/aml-declarations`, body, key, etag);
  }
  startScreening(body: Record<string, unknown>, key: string) {
    return this.command<AmlScreening>("POST", "/aml/screenings", body, key);
  }
  listScreenings(params: { application_id?: string; cursor?: string; limit?: number } = {}) {
    return this.query<CursorList<ScreeningEntry>>("/aml/screenings", params);
  }
  listFilings(params: { view?: FilingListView; cursor?: string; limit?: number } = {}) {
    return this.query<CursorList<FilingWorkItem>>("/aml/filings", params);
  }
  listCases(params: { state?: string; view?: CaseListView; reference?: string; cursor?: string; limit?: number; asOf?: string } = {}) {
    return this.query<Page<AmlCase>>("/aml/cases", params);
  }
  getCase(caseId: string) {
    return this.versioned<CaseSnapshot>(`/aml/cases/${encodeURIComponent(caseId)}`);
  }
  async getFiling(item: AmlCase) {
    const response = await this.fetcher(`${this.baseUrl}/aml/cases/${encodeURIComponent(item.id)}/filing`,
      { credentials: "same-origin", cache: "no-store", redirect: "error" });
    const value = await this.read<FilingHistory>(response);
    const etag = response.headers.get("ETag");
    if (response.status !== 200 || !positive(value.version) || etag !== `"${value.version}"`
      || !Array.isArray(value.revisions) || !Array.isArray(value.no_filing_decisions)
      || !value.no_filing_decisions.every(row => validNoFiling(row) && row.version <= value.version
        && (row.revision ?? 0) <= value.revisions.length)) throw new Error("Invalid filing history");
    await Promise.all(value.revisions.map((row, index) => verifyRevision(item, value, row, index)));
    return { value, etag, replayed: false };
  }
  async commandFiling(caseId: string, etag: string, body: FilingCommand, key: string) {
    const response = await this.fetcher(`${this.baseUrl}/aml/cases/${encodeURIComponent(caseId)}/filing`, {
      method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error",
      headers: { "Content-Type": "application/json", "If-Match": etag, "Idempotency-Key": key },
      body: JSON.stringify(body),
    });
    const value = await this.read<FilingSummary | NoFilingDecision>(response);
    const returned = response.headers.get("ETag");
    const replay = response.headers.get("Idempotency-Replayed");
    if (response.status !== (value.state === "pending" ? 202 : 200) || returned !== `"${value.version}"`
      || (replay !== "true" && replay !== "false")) throw new Error("Invalid filing response");
    return { value, etag: returned, replayed: replay === "true" };
  }
  listCheckStatuses(params: { application_id?: string; cursor?: string; limit?: number } = {}) {
    return this.query<CheckStatusList>("/aml/check-statuses", params);
  }
  referThirdPartyPayment(originalPaymentId: string, key: string) {
    return this.command<{ status: "received" }>("POST", "/aml/payment-referrals", { original_payment_id: originalPaymentId }, key);
  }
  addCaseAction(caseId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<AmlCase>("POST", `/aml/cases/${encodeURIComponent(caseId)}/actions`, body, key, etag);
  }
  decideCase(caseId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<BusinessClearance>("POST", `/aml/cases/${encodeURIComponent(caseId)}/decision`, body, key, etag);
  }
  getBusinessClearance(applicationId: string) {
    return this.versioned<BusinessClearance>(`/applications/${encodeURIComponent(applicationId)}/business-clearance`);
  }

  private async query<T>(path: string, values: Record<string, unknown>): Promise<T> {
    const query = new URLSearchParams();
    Object.entries(values).forEach(([name, value]) => value !== undefined && query.set(name === "asOf" ? "as_of" : name, String(value)));
    const response = await this.fetcher(`${this.baseUrl}${path}${query.size ? `?${query}` : ""}`, { credentials: "same-origin" });
    return this.read<T>(response);
  }

  private async versioned<T>(path: string): Promise<Versioned<T>> {
    const response = await this.fetcher(`${this.baseUrl}${path}`, { credentials: "same-origin", cache: "no-store" });
    return { value: await this.read<T>(response), etag: response.headers.get("ETag") ?? "", replayed: false };
  }

  private async command<T>(method: string, path: string, body: Record<string, unknown>, key: string, etag?: string): Promise<Versioned<T>> {
    const headers: Record<string, string> = { "Content-Type": "application/json", "Idempotency-Key": key };
    if (etag) headers["If-Match"] = etag;
    const response = await this.fetcher(`${this.baseUrl}${path}`, { method, headers, body: JSON.stringify(body), credentials: "same-origin" });
    return {
      value: await this.read<T>(response),
      etag: response.headers.get("ETag") ?? "",
      replayed: response.headers.get("Idempotency-Replayed") === "true",
    };
  }

  private async read<T>(response: Response): Promise<T> {
    // A gateway may deny access without returning a problem document.
    if (!response.ok && [401, 403, 404].includes(response.status)) {
      const problem = await response.json().catch(() => null);
      throw new M04ApiError({
        status: response.status, code: problem?.code ?? "access_denied", detail: "無權限或資料不存在。",
        correlation_id: problem?.correlation_id ?? "unknown", retryable: false,
      });
    }
    // A missing problem body cannot make a failed precondition safe to replay.
    if (response.status === 412) {
      const problem = await response.json().catch(() => null);
      throw new M04ApiError({
        status: 412, code: "stale_version", detail: "請重載並檢視差異。",
        current_version: problem?.current_version, correlation_id: problem?.correlation_id ?? "unknown", retryable: false,
      });
    }
    const body = await response.json();
    if (!response.ok) throw new M04ApiError({ ...body, status: response.status });
    return body as T;
  }
}

export const filingId = (id: unknown): id is string =>
  typeof id === "string" && /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/.test(id);
const positive = (n: number) => Number.isSafeInteger(n) && n > 0;
const sha = (s: unknown) => typeof s === "string" && /^[a-f\d]{64}$/.test(s);
const text = (s: unknown) => typeof s === "string" && !!s.trim();
const timestamp = (s: string) => text(s) && Number.isFinite(Date.parse(s)) && s.endsWith("Z");

// domain.canonical_hash uses sorted keys and the exact wire_time strings.
// Both signed objects are flat, apart from the ordered evidence tuples.
async function digest(value: object) {
  const bytes = new TextEncoder().encode(JSON.stringify(value, Object.keys(value).sort()));
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
}

export function validSummary(row: FilingSummary, tenant: string) {
  const { state, approval_sha256, submission_id, receipt } = row;
  const delivered = state === "accepted" || state === "correction_required";
  const submitted = delivered || state === "pending";
  return positive(row.version) && positive(row.revision) && sha(row.document_sha256)
    && (submitted || state === "approved" || state === "draft" || state === "returned")
    && (submitted || state === "approved" ? sha(approval_sha256) : approval_sha256 === null)
    && (submitted ? filingId(submission_id) : submission_id === null)
    && (delivered ? receipt?.outcome === state && receipt.tenant_id === tenant && receipt.submission_id === submission_id
      && receipt.approval_sha256 === approval_sha256 && text(receipt.provider) && text(receipt.receipt_id) : receipt === null);
}

export function validNoFiling(row: NoFilingDecision) {
  return row.state === "no_filing" && positive(row.version) && (row.revision === null || positive(row.revision))
    && filingId(row.reviewer_id) && timestamp(row.decided_at) && text(row.reason)
    && Array.isArray(row.restricted_evidence_ids) && row.restricted_evidence_ids.length > 0 && row.restricted_evidence_ids.every(filingId);
}

async function verifyRevision(item: AmlCase, history: FilingHistory, row: FilingRevision, index: number) {
  const { document: doc, decision, intent, receipt } = row;
  const parent = doc.correction_of;
  const invalid = () => { throw new Error("Invalid filing revision"); };
  if (!validSummary(row, item.tenant_id) || row.version > history.version || row.revision !== index + 1
    || row.version <= (history.revisions[index - 1]?.version ?? 0)
    || doc.revision !== row.revision || doc.tenant_id !== item.tenant_id || doc.case_id !== item.id
    || !filingId(doc.maker_id) || !timestamp(doc.created_at) || !text(doc.content)
    || !Array.isArray(doc.evidence) || !doc.evidence.length
    || !doc.evidence.every(pair => Array.isArray(pair) && pair.length === 2 && filingId(pair[0]) && sha(pair[1]))
    || new Set(doc.evidence.map(pair => pair[0])).size !== doc.evidence.length
    || (parent === null ? doc.original_receipt_id !== null : !positive(parent) || parent >= row.revision
      || !text(doc.original_receipt_id) || history.revisions[parent - 1]?.receipt?.receipt_id !== doc.original_receipt_id)
    || await digest(doc) !== row.document_sha256) invalid();
  if (row.state === "draft" ? decision !== null
    : !decision || decision.document_sha256 !== row.document_sha256 || !filingId(decision.reviewer_id)
      || !timestamp(decision.decided_at) || !text(decision.reason) || !positive(decision.case_version)
      || (intent ? decision.case_version >= row.version : decision.case_version !== row.version)
      || decision.reviewer_id === doc.maker_id
      || (row.state === "returned" ? decision.decision !== "return"
        : decision.decision !== "approve" || await digest(decision) !== row.approval_sha256)) invalid();
  if (row.submission_id === null ? intent !== null
    : !intent || intent.tenant_id !== item.tenant_id || intent.submission_id !== row.submission_id
      || intent.approval_sha256 !== row.approval_sha256 || !text(intent.provider)
      || !filingId(intent.submitted_by) || !timestamp(intent.submitted_at)) invalid();
  if (receipt ? receipt.provider !== intent?.provider || !row.received_at || !timestamp(row.received_at)
    : row.received_at !== null) invalid();
}
