import type { ApiProblem, Application, Customer, Customer360, LegendFlowRegistration, MergeCase, Page, RegistrationCorrectionRequest, RegistrationPage, RegistrationQuery, RegistrationReview, ReviewWorkspace, SyncInvestigation } from "./types";

export class M01ApiError extends Error {
  constructor(public readonly problem: ApiProblem) {
    super(problem.detail);
  }
}

export interface Versioned<T> {
  value: T;
  etag: string;
  replayed: boolean;
}

// Customer360Screen re-reads just before writing and handles errors itself.
// Bind its existing callback to the actual row the reviewer saw. A newer GET
// cannot silently become the basis for a decision. The shell creates a new
// authorized fetcher on identity change, including when returning to an account.
type Reviewed = LegendFlowRegistration | MergeCase;
type Request = { request: string; sent: string; version: number };
type CorrectionResult = Versioned<RegistrationCorrectionRequest> | { kind: "lookup_required" };
type Outcome =
  | { kind: "idle" | "checking" | "reload" | "denied" }
  | { kind: "failed"; reference: string }
  | ({ kind: "sending" | "reconciling" | "unknown" | "acknowledged" } & Request);

function belongsToReceipt(row: LegendFlowRegistration, request: RegistrationCorrectionRequest) {
  return request.registration_id === row.id && request.tenant_id === row.tenant_id
    && request.customer_id === row.customer_id;
}

function sameSubject(a: Reviewed, b: Reviewed) {
  if (a.id !== b.id || a.tenant_id !== b.tenant_id) return false;
  if ("customer_id" in a) return "customer_id" in b && a.customer_id === b.customer_id;
  return "source_customer_id" in b && a.source_customer_id === b.source_customer_id
    && a.target_customer_id === b.target_customer_id;
}

function denied(status?: number) {
  return status === 401 || status === 403 || status === 404;
}

function scopeChanged() {
  return new M01ApiError({ status: 403, code: "scope_changed", detail: "無法讀取此資料。",
    correlation_id: "M01", retryable: false });
}

function checkRegistrationVersion(row: Pick<LegendFlowRegistration, "version" | "event_version">, etag?: string) {
  if (!Number.isSafeInteger(row.version) || row.version < 1 || row.event_version !== row.version
      || (etag !== undefined && etag !== '"' + row.version + '"')) {
    throw new M01ApiError({ status: 503, code: "registration_version_unavailable",
      detail: "無法核對收件版本。", correlation_id: "M01", retryable: true });
  }
}

export class Review {
  private listeners = new Set<() => void>();
  private outcome: Outcome = { kind: "idle" };
  private pinned?: Reviewed;
  private cancelled = false;
  private staleVersion?: number;

  // A preflight can finish after the shell has left this subject or account.
  // Once a POST has started, its outcome must still be recorded for the owner.
  detach(row: Reviewed) {
    if (this.pinned === row && this.outcome.kind === "checking") this.cancelled = true;
  }

  snapshot = () => this.outcome;
  subscribe = (notify: () => void) => {
    this.listeners.add(notify);
    return () => { this.listeners.delete(notify); };
  };
  private update(next: Outcome) {
    this.outcome = next;
    this.listeners.forEach(notify => notify());
  }

  async submit(row: Reviewed, action: () => Promise<void>) {
    if (this.outcome.kind !== "idle") return;
    this.pinned = row;
    this.cancelled = false;
    this.update({ kind: "checking" });
    try {
      await action();
    } finally {
      this.pinned = undefined;
      if (this.snapshot().kind === "checking") this.update({ kind: "reload" });
    }
  }

  observe(row: Reviewed, etag: string, operation: string) {
    // After a 412 a lagging reader can still serve the rejected version.
    if (this.staleVersion !== undefined && row.version <= this.staleVersion) {
      throw new M01ApiError({ status: 409, code: "awaiting_new_version", detail: "新版尚未可讀。",
        correlation_id: "awaiting_new_version", retryable: true });
    }
    this.staleVersion = undefined;
    const hasOpen = "customer_id" in row && !!row.open_corrections?.length;
    if (this.pinned && this.outcome.kind === "checking") {
      if (hasOpen && sameSubject(this.pinned, row)) {
        this.update({ kind: "reload" });
        throw new Error("已有未結要求，請核對原筆。");
      }
      if (!sameSubject(this.pinned, row) || !row.allowed_actions.includes(operation)) {
        this.update({ kind: "denied" });
        throw new Error("權限或資料歸屬已變更。");
      }
      if (this.pinned.version !== row.version || etag !== '"' + this.pinned.version + '"') {
        if (this.pinned.version !== row.version) this.staleVersion = this.pinned.version;
        this.update({ kind: "reload" });
        throw new Error("資料已更新，請檢視差異。");
      }
    } else if (this.outcome.kind === "reconciling" && !hasOpen) {
      this.update({ ...this.outcome, kind: "unknown" });
    } else if (this.outcome.kind === "reload" || this.outcome.kind === "denied" || this.outcome.kind === "failed"
        || (this.outcome.kind !== "sending" && hasOpen)
        || (this.outcome.kind === "unknown" && "status" in row
          && row.version > this.outcome.version && row.status !== "proposed")) {
      this.update({ kind: "idle" });
    }
  }

  readFailed(error: unknown) {
    if (this.outcome.kind !== "checking") return;
    const problem = error instanceof M01ApiError ? error.problem : null;
    this.update(denied(problem?.status) ? { kind: "denied" }
      : { kind: "failed", reference: problem?.correlation_id ?? "讀取原件失敗" });
  }

  async write<T extends RegistrationCorrectionRequest | MergeCase>(
    etag: string, key: string, command: () => Promise<Versioned<T>>,
  ) {
    const row = this.pinned;
    if (this.cancelled && this.outcome.kind === "checking") {
      this.update({ kind: "idle" });
      throw new Error("原核對畫面已關閉，未送出。");
    }
    if (!row || this.outcome.kind !== "checking" || etag !== '"' + row.version + '"') {
      throw new Error("請重新核對原件。");
    }
    const request = { request: key, version: row.version, sent: new Date().toISOString() };
    this.update({ kind: "sending", ...request });
    try {
      const result = await command();
      const value = result.value;
      if ("registration_id" in value) {
        if (!("customer_id" in row) || !belongsToReceipt(row, value)
            || value.original_answers_version !== row.answers_version || !value.id || !value.created_at) {
          throw new Error("無法確認更正收據。");
        }
        // A 202 (including an idempotent replay) is only an acknowledgement.
        // The registration GET owns the current notification and receipt.
        this.update({ kind: "acknowledged", request: value.id, sent: value.created_at, version: row.version });
      } else {
        if (!sameSubject(row, value)) throw new Error("無法確認覆核結果。");
        this.update({ kind: "reload" });
      }
      return result;
    } catch (error) {
      const problem = error instanceof M01ApiError ? error.problem : null;
      if (!problem || problem.status >= 500 || problem.status === 408) {
        this.update({ kind: "customer_id" in row ? "reconciling" : "unknown", ...request });
        throw new Error("未取得可確認的回覆，請查原筆，勿重送。");
      }
      if (problem.status === 412) this.staleVersion = row.version;
      const reload = problem.status === 412 || problem.code === "correction_already_open";
      this.update(denied(problem.status) ? { kind: "denied" } : reload ? { kind: "reload" }
        : { kind: "failed", reference: problem.correlation_id });
      throw new Error("請重新核對原件及權限。");
    }
  }
}

const byRow = new WeakMap<Reviewed, Review>();
const sessions = new WeakMap<typeof fetch, Map<string, Review>>();
export function reviewFor(row: Reviewed) {
  return byRow.get(row);
}

export interface M01Api {
  listCustomers(params?: { state?: string; cursor?: string; limit?: number; asOf?: string }): Promise<Page<Customer>>;
  getCustomer(customerId: string): Promise<Versioned<Customer>>;
  getCustomer360(customerId: string): Promise<Versioned<Customer360>>;
  listLegendFlowRegistrations(params?: RegistrationQuery): Promise<RegistrationPage>;
  getLegendFlowRegistration(registrationId: string): Promise<Versioned<LegendFlowRegistration>>;
  requestLegendFlowCorrection(registrationId: string, etag: string, body: Record<string, unknown>, key: string): Promise<CorrectionResult>;
  getRegistrationReview(registrationId: string): Promise<Versioned<ReviewWorkspace>>;
  completeRegistrationReview(registrationId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<RegistrationReview>>;
  supplementCorrection(registrationId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<RegistrationCorrectionRequest>>;
  requestSyncInvestigation(registrationId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<SyncInvestigation>>;
  resolveSyncInvestigation(investigationId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<SyncInvestigation>>;
  updateCustomer(customerId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<Customer>>;
  linkIdentity(customerId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<Record<string, unknown>>>;
  createApplication(body: Record<string, unknown>, key: string): Promise<Versioned<Application>>;
  listApplications(params?: { state?: string; customerId?: string; cursor?: string; limit?: number; asOf?: string }): Promise<Page<Application>>;
  getApplication(applicationId: string): Promise<Versioned<Application>>;
  withdrawApplication(applicationId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<Application>>;
  recordConsent(customerId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<Record<string, unknown>>>;
  proposeMerge(body: Record<string, unknown>, key: string): Promise<Versioned<MergeCase>>;
  listMerges(params?: { state?: string; cursor?: string; limit?: number; asOf?: string }): Promise<Page<MergeCase>>;
  getMerge(mergeCaseId: string): Promise<Versioned<MergeCase>>;
  decideMerge(mergeCaseId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<MergeCase>>;
}

export class FetchM01Api implements M01Api {
  constructor(private readonly baseUrl = "/api/v1", private readonly fetcher: typeof fetch = fetch) {}

  private customer?: Customer;
  private identityCases: string[] = [];
  private receipt?: LegendFlowRegistration;

  private review(path: string) {
    let session = sessions.get(this.fetcher);
    if (!session) sessions.set(this.fetcher, session = new Map());
    const key = JSON.stringify([this.baseUrl, this.customer?.tenant_id, this.customer?.id, path]);
    let review = session.get(key);
    if (!review) session.set(key, review = new Review());
    return review;
  }

  private async readReview<T extends Reviewed>(path: string, id: string, operation: string) {
    const review = this.review(path);
    try {
      const result = await this.versioned<T>(path, operation === "request_legendflow_correction"
        ? { "X-Include-Open-Corrections": "true" } : undefined);
      const row = result.value;
      const customer = this.customer;
      if (!customer || row.tenant_id !== customer.tenant_id || row.id !== id.toLowerCase()
          || (operation === "request_legendflow_correction") !== ("customer_id" in row)
          || ("customer_id" in row ? row.customer_id !== customer.id
            || row.open_corrections?.some(item => !belongsToReceipt(row, item.request))
            : ![...this.receipt?.duplicate_review_case_ids ?? [], ...this.identityCases].includes(row.id)
              || ![row.source_customer_id, row.target_customer_id].includes(customer.id))) {
        throw scopeChanged();
      }
      if ("customer_id" in row) checkRegistrationVersion(row, result.etag);
      review.observe(row, result.etag, operation);
      byRow.set(row, review);
      return result;
    } catch (error) {
      review.readFailed(error);
      // The existing screen renders caught detail verbatim outside the scoped
      // panel. Only pass a neutral description and correlation reference.
      if (error instanceof M01ApiError) {
        throw new M01ApiError({ ...error.problem, detail: "無法核對原件，請確認讀取權限與版本。" });
      }
      throw new Error("無法核對原件，請重新讀取。");
    }
  }

  listCustomers(params: { state?: string; cursor?: string; limit?: number; asOf?: string } = {}) {
    return this.query<Page<Customer>>("/customers", params);
  }
  getCustomer(customerId: string) { return this.versioned<Customer>(`/customers/${encodeURIComponent(customerId)}`); }
  async getCustomer360(customerId: string) {
    this.customer = undefined;
    this.receipt = undefined;
    this.identityCases = [];
    const result = await this.versioned<Customer360>(`/customers/${encodeURIComponent(customerId)}/360`);
    if (!result.value.customer.tenant_id || result.value.customer.id !== customerId.toLowerCase()) throw scopeChanged();
    this.customer = result.value.customer;
    this.identityCases = result.value.identity_review?.case_ids ?? [];
    return result;
  }
  // Stateless page reads. Propagate conflicts so callers can clear displayed
  // pages before restarting, and never turn a failed read into an empty page.
  async listLegendFlowRegistrations({ state, customerId, hasOpenCorrection, reviewState, cursor, limit }: RegistrationQuery = {}) {
    const page = await this.query<RegistrationPage>("/legendflow/registrations", {
      state, customerId, has_open_correction: hasOpenCorrection, review_state: reviewState, cursor, limit,
    });
    for (const row of page.items) {
      if (customerId && row.customer_id !== customerId.toLowerCase()) throw scopeChanged();
      checkRegistrationVersion(row);
    }
    return page;
  }
  async getLegendFlowRegistration(registrationId: string) {
    const path = `/legendflow/registrations/${encodeURIComponent(registrationId.toLowerCase())}`;
    const result = await this.readReview<LegendFlowRegistration>(path, registrationId, "request_legendflow_correction");
    this.receipt = result.value;
    return result;
  }
  async requestLegendFlowCorrection(registrationId: string, etag: string, body: Record<string, unknown>, key: string): Promise<CorrectionResult> {
    const path = `/legendflow/registrations/${encodeURIComponent(registrationId.toLowerCase())}`;
    const review = this.review(path);
    try {
      return await review.write(etag, key, () =>
        this.command<RegistrationCorrectionRequest>("POST", path + "/correction-requests", body, key, etag));
    } catch (error) {
      // Customer360Screen reloads on a resolved callback. Let the original GET
      // reconcile a lost reply instead of leaving a permanent "failed" alert.
      if (review.snapshot().kind === "reconciling") return { kind: "lookup_required" };
      throw error;
    }
  }
  private registration(registrationId: string) {
    return `/legendflow/registrations/${encodeURIComponent(registrationId.toLowerCase())}`;
  }
  async getRegistrationReview(registrationId: string) {
    const result = await this.versioned<ReviewWorkspace>(this.registration(registrationId) + "/review");
    const row = result.value;
    if (!this.customer || row.tenant_id !== this.customer.tenant_id || row.customer_id !== this.customer.id
        || row.registration_id !== registrationId.toLowerCase()) throw scopeChanged();
    if (result.etag !== '"' + row.version + '"') {
      throw new M01ApiError({ status: 503, code: "registration_version_unavailable", detail: "無法核對收件版本。",
        correlation_id: "M01", retryable: true });
    }
    return result;
  }
  completeRegistrationReview(registrationId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<RegistrationReview>("POST", this.registration(registrationId) + "/reviews", body, key, etag);
  }
  supplementCorrection(registrationId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<RegistrationCorrectionRequest>("POST", this.registration(registrationId) + "/correction-requests", body, key, etag);
  }
  requestSyncInvestigation(registrationId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<SyncInvestigation>("POST", this.registration(registrationId) + "/sync-investigations", body, key, etag);
  }
  resolveSyncInvestigation(investigationId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<SyncInvestigation>("POST", `/legendflow/sync-investigations/${encodeURIComponent(investigationId)}/resolution`, body, key, etag);
  }
  updateCustomer(customerId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<Customer>("PATCH", `/customers/${encodeURIComponent(customerId)}`, body, key, etag);
  }
  linkIdentity(customerId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<Record<string, unknown>>("POST", `/customers/${encodeURIComponent(customerId)}/identity-links`, body, key, etag);
  }
  createApplication(body: Record<string, unknown>, key: string) { return this.command<Application>("POST", "/applications", body, key); }
  listApplications(params: { state?: string; customerId?: string; cursor?: string; limit?: number; asOf?: string } = {}) {
    return this.query<Page<Application>>("/applications", params);
  }
  getApplication(applicationId: string) { return this.versioned<Application>(`/applications/${encodeURIComponent(applicationId)}`); }
  withdrawApplication(applicationId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<Application>("POST", `/applications/${encodeURIComponent(applicationId)}/withdrawal`, body, key, etag);
  }
  recordConsent(customerId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<Record<string, unknown>>("POST", `/customers/${encodeURIComponent(customerId)}/consents`, body, key, etag);
  }
  proposeMerge(body: Record<string, unknown>, key: string) { return this.command<MergeCase>("POST", "/customer-merges", body, key); }
  listMerges(params: { state?: string; cursor?: string; limit?: number; asOf?: string } = {}) {
    return this.query<Page<MergeCase>>("/customer-merges", params);
  }
  getMerge(mergeCaseId: string) {
    return this.readReview<MergeCase>(`/customer-merges/${encodeURIComponent(mergeCaseId)}`, mergeCaseId, "decide_customer_merge");
  }
  decideMerge(mergeCaseId: string, etag: string, body: Record<string, unknown>, key: string) {
    const path = `/customer-merges/${encodeURIComponent(mergeCaseId)}`;
    return this.review(path).write(etag, key, () =>
      this.command<MergeCase>("POST", path + "/decision", body, key, etag));
  }

  private async query<T>(path: string, values: Record<string, unknown>): Promise<T> {
    const query = new URLSearchParams();
    Object.entries(values).forEach(([name, value]) => {
      if (value === undefined) return;
      query.set(name === "asOf" ? "as_of" : name === "customerId" ? "customer_id" : name, String(value));
    });
    const response = await this.fetcher(`${this.baseUrl}${path}${query.size ? `?${query}` : ""}`, { credentials: "same-origin" });
    return this.read<T>(response);
  }

  private async versioned<T>(path: string, headers?: HeadersInit): Promise<Versioned<T>> {
    const response = await this.fetcher(`${this.baseUrl}${path}`, { credentials: "same-origin", headers });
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
    if (response.ok) return await response.json() as T;
    // Gateway and authentication errors need not have an RFC 7807 body.
    const body = await response.json().catch(() => null);
    throw new M01ApiError({
      status: response.status, code: body?.code ?? "http_error", detail: body?.detail ?? "無法完成操作。",
      correlation_id: body?.correlation_id ?? response.headers.get("X-Correlation-Id") ?? "未提供",
      retryable: body?.retryable ?? false, current_version: body?.current_version,
    });
  }
}
