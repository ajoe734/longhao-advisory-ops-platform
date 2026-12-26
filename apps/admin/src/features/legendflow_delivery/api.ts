import { idempotencyKey, type DevIdentity } from "../../shell/runtime";
import type { ApiProblem, CallbackReceipt, Delivery, Page } from "./types";

export class M09ApiError extends Error {
  constructor(public readonly problem: ApiProblem) {
    super(problem.detail);
  }
}

type Operation = "reconcile_delivery" | "redrive_delivery_event";

// Do not persist the server's action grants, member receipts or provider data.
function target(row: Delivery) {
  const { tenant_id, id, version, customer_id, publication_id, channel, content_sha256,
    entitlement_id, entitlement_version, replaces_delivery_id, state, updated_at, last_error_code, dead_letter } = row;
  return { tenant_id, id, version, customer_id, publication_id, channel, content_sha256,
    entitlement_id, entitlement_version, replaces_delivery_id, state, updated_at, last_error_code,
    dead_letter: dead_letter && { id: dead_letter.id, event_id: dead_letter.event_id, version: dead_letter.version } };
}

type Target = ReturnType<typeof target>;
export interface Recovery {
  original: Target;
  operation: Operation;
  key: string;
  body: string;
  sent: string;
  lastQuery?: string;
  reason: string;
  phase: "submitting" | "unknown" | "conflict" | "blocked" | "accepted" | "queried";
  issue?: string;
  currentVersion?: number;
  receipt?: CallbackReceipt;
}

export function sameDelivery(a: Target | Delivery, b: Target | Delivery) {
  return a.tenant_id === b.tenant_id && a.id === b.id && a.customer_id === b.customer_id &&
    a.publication_id === b.publication_id && a.channel === b.channel && a.content_sha256 === b.content_sha256;
}

function sameLineage(a: Target, b: Delivery) {
  return sameDelivery(a, b) && a.entitlement_id === b.entitlement_id &&
    a.entitlement_version === b.entitlement_version && a.replaces_delivery_id === b.replaces_delivery_id;
}

function sameJob(a: Target, b: Delivery) {
  return a.dead_letter?.id === b.dead_letter?.id && a.dead_letter?.version === b.dead_letter?.version &&
    a.dead_letter?.event_id === b.dead_letter?.event_id;
}

function validTarget(row: Target | Delivery) {
  const job = row.dead_letter;
  return Boolean(row.tenant_id && row.id && row.customer_id && row.publication_id && row.channel && row.content_sha256 &&
    validVersion(row.version) && (!job || (job.id && job.event_id && validVersion(job.version))));
}

export function recoveryKey(row: Target | Delivery) {
  return JSON.stringify([row.tenant_id, row.id]);
}

// A competing worker can consume the dead letter and advance the original
// delivery. There is no longer a job to compare or an approval to reapply.
export function hasConflict(row: Delivery, attempt: Recovery) {
  return attempt.phase === "conflict" && !(attempt.operation === "redrive_delivery_event" &&
    !row.dead_letter && row.version > attempt.original.version && row.state !== "failed");
}

// Enqueue only advances the job version. The delivery may still say "failed"
// until the worker runs. That old failure cannot authorize another send.
export function awaitingOriginal(row: Delivery, attempt: Recovery) {
  // A newer list row may be someone else's command. Only the response to
  // this request can acknowledge it, even if the job has since disappeared.
  if (attempt.phase === "submitting" || attempt.phase === "unknown") return true;
  if (attempt.phase === "queried" && row.version < (attempt.currentVersion ?? 0)) return true;
  if (row.version <= attempt.original.version) return true;
  if (attempt.operation === "redrive_delivery_event" && row.state === "failed") {
    const previous = attempt.original.dead_letter;
    return !row.dead_letter || !previous || row.dead_letter.id !== previous.id ||
      row.dead_letter.version <= previous.version || row.dead_letter.event_id === previous.event_id;
  }
  return false;
}

export function recoveryAction(row: Delivery, actor: string | undefined, attempt?: Recovery): Operation | null {
  if (!actor || !validTarget(row) || row.delivered_at || row.read_at) return null;
  const canQuery = row.allowed_actions.includes("reconcile_delivery") &&
    ["queued", "unknown", "accepted", "failed"].includes(row.state);
  if (attempt) {
    if (!sameLineage(attempt.original, row) || hasConflict(row, attempt)) return null;
    if (awaitingOriginal(row, attempt)) {
      // Replay only a lookup with the exact original envelope. Never replay a redrive.
      return attempt.phase === "unknown" && attempt.operation === "reconcile_delivery" &&
        row.version === attempt.original.version && row.state === attempt.original.state &&
        sameJob(attempt.original, row) && canQuery ? "reconcile_delivery" : null;
    }
  }
  if (row.state === "failed" && row.dead_letter && row.allowed_actions.includes("redrive_delivery_event")) {
    return "redrive_delivery_event";
  }
  return canQuery ? "reconcile_delivery" : null;
}

function validVersion(value: number) {
  return Number.isSafeInteger(value) && value > 0;
}

function matchesReceipt(original: Target, receipt?: CallbackReceipt) {
  return receipt?.receipt_id && receipt.event_id === original.dead_letter?.event_id &&
    ["accepted", "duplicate"].includes(receipt.status);
}

function commandBody(operation: Operation, original: Target | Delivery, reason: string, actor: string) {
  const body = { reason_code: reason };
  return JSON.stringify(operation === "reconcile_delivery" ? body : {
    ...body, approved_by: actor, expected_event_id: original.dead_letter!.event_id,
    revalidate_entitlement: true, revalidate_content_expiry: true,
  });
}

function storageKey(actor: string, row: Target | Delivery) {
  return "longhao.admin.m09.v1:" + JSON.stringify([actor, row.tenant_id, row.id]);
}

// Read only the slot selected by a freshly authorized list row. Invalid or
// inaccessible storage must not be interpreted as permission to start over.
function restore(actor: string, row: Delivery): Recovery | undefined {
  const raw = window.sessionStorage.getItem(storageKey(actor, row));
  if (raw === null) return;
  const saved = JSON.parse(raw);
  const attempt: Recovery = saved.attempt;
  const { original, operation, key, reason, body, phase } = attempt;
  if (saved.actor !== actor || !validTarget(original) ||
      !["reconcile_delivery", "redrive_delivery_event"].includes(operation) ||
      !["submitting", "unknown", "conflict", "blocked", "accepted", "queried"].includes(phase) ||
      !key.startsWith(operation + ":") || !reason.trim() || reason.length > 80 ||
      (operation === "redrive_delivery_event" && (!original.dead_letter || original.state !== "failed")) ||
      (phase === "accepted" && (operation !== "redrive_delivery_event" || !matchesReceipt(original, attempt.receipt))) ||
      (phase !== "accepted" && attempt.receipt !== undefined) ||
      (phase === "queried" && (operation !== "reconcile_delivery" || !attempt.currentVersion ||
        !validVersion(attempt.currentVersion) || attempt.currentVersion <= original.version)) ||
      body !== commandBody(operation, original, reason, actor)) throw new Error("invalid_delivery_command");
  return phase === "submitting" ? { ...attempt, phase: "unknown" } : attempt;
}

// The shell keeps an identity object for one sign-in, including across route
// changes. Only mounted readers of this session can see completions.
const sessions = new WeakMap<object, FetchM09Api>();

export function deliveryClient(identity: DevIdentity | null, fetcher: typeof fetch) {
  const owner = identity ?? fetcher;
  let client = sessions.get(owner);
  if (!client) {
    client = new FetchM09Api("/api/v1", fetcher, identity?.actor_type === "human" ? identity.actor_id : undefined);
    sessions.set(owner, client);
  }
  return client;
}

export class FetchM09Api {
  constructor(private readonly baseUrl = "/api/v1", private readonly fetcher: typeof fetch = fetch,
              readonly actor?: string) {}

  // One live command per delivery, including across route remounts. The
  // external store exposes only attempts covered by the latest authorized read.
  private attempts = new Map<string, Recovery>();
  private listed = new Map<string, Delivery>();
  private readGeneration = 0;
  private state = { attempts: new Map<string, Recovery>(), refresh: 0 };
  private listeners = new Set<() => void>();
  snapshot = () => this.state;
  subscribe = (notify: () => void) => {
    this.listeners.add(notify);
    return () => { this.listeners.delete(notify); };
  };

  private notify(refresh = false) {
    const attempts = new Map<string, Recovery>();
    for (const [id, attempt] of this.attempts) {
      if (this.listed.has(id)) attempts.set(id, attempt);
    }
    this.state = { attempts, refresh: this.state.refresh + Number(refresh) };
    this.listeners.forEach(notify => notify());
  }

  private update(attempt: Recovery, refresh = false) {
    const id = recoveryKey(attempt.original);
    const actor = this.actor!;
    try {
      window.sessionStorage.setItem(storageKey(actor, attempt.original), JSON.stringify({ actor, attempt }));
    } catch {
      // Never send without the write-ahead copy. A failed completion write
      // leaves that copy as "submitting", hence unknown in the next document.
      if (attempt.phase === "submitting") {
        this.attempts.set(id, { ...attempt, phase: "blocked", issue: "無法保存原請求，未送出。請檢查分頁儲存空間。" });
        this.notify();
        return false;
      }
    }
    this.attempts.set(id, attempt);
    this.notify(refresh);
    return true;
  }

  private authorize(row: Delivery): Delivery {
    const id = recoveryKey(row);
    const readOnly = { ...row, allowed_actions: [] };
    if (!this.actor || !validTarget(row) || !Array.isArray(row.allowed_actions)) return readOnly;
    let prior = this.attempts.get(id);
    if (!prior) {
      try {
        prior = restore(this.actor, row);
      } catch {
        return readOnly;
      }
    }
    if (prior) {
      if (!sameLineage(prior.original, row) || row.version < prior.original.version) return readOnly;
      if ((prior.phase === "unknown" || prior.phase === "submitting") &&
          (!row.allowed_actions.includes(prior.operation) || !sameJob(prior.original, row))) return readOnly;
      this.attempts.set(id, prior);
    }
    this.listed.set(id, row);
    return row;
  }

  async listDeliveries(publication: string | null, original: string | null, customer?: string | null): Promise<Page<Delivery>> {
    const generation = ++this.readGeneration;
    this.listed.clear();
    const query = new URLSearchParams({ limit: "50" });
    // The two-argument host uses the published list contract and filters locally.
    // The scoped host supplies a customer filter (null for all authorized customers).
    if (customer !== undefined && publication) query.set("publication_id", publication);
    if (customer) query.set("customer_id", customer);
    const items: Delivery[] = [];
    let asOf: string | undefined;
    const cursors = new Set<string>();
    do {
      const response = await this.fetcher(`${this.baseUrl}/deliveries?${query}`, { credentials: "same-origin", cache: "no-store" });
      const page = await this.read<Page<Delivery>>(response);
      asOf ??= page.as_of;
      if (asOf !== page.as_of) throw new Error("delivery_snapshot_changed");
      for (const row of page.items) {
        if ((publication && row.publication_id !== publication) || (original && row.id !== original) ||
            (customer && row.customer_id !== customer)) continue;
        items.push(row);
      }
      if (!page.next_cursor || (original && items.length)) break;
      if (cursors.has(page.next_cursor)) throw new Error("delivery_cursor_repeated");
      cursors.add(page.next_cursor);
      query.set("cursor", page.next_cursor);
      query.set("as_of", asOf);
    } while (true);
    if (generation !== this.readGeneration) throw new Error("delivery_read_superseded");
    const visible = items.map(row => this.authorize(row));
    this.notify();
    return { items: visible, as_of: asOf, next_cursor: null, total_estimate: visible.length };
  }

  async checkReport(row: Delivery) {
    const key = recoveryKey(row);
    if (this.listed.get(key) !== row) throw new Error("delivery_not_current");
    const query = new URLSearchParams({ check_delivery_id: row.id, publication_id: row.publication_id });
    const response = await this.fetcher(`${this.baseUrl}/deliveries?${query}`, { credentials: "same-origin", cache: "no-store" });
    const page = await this.read<Page<Delivery>>(response);
    const result = page.items[0];
    if (this.listed.get(key) !== row || page.items.length !== 1 || !result || !sameDelivery(row, result)
        || row.version !== result.version || result.report_version_id !== row.report_version_id || !result.link_status) {
      return "changed" as const;
    }
    return result.link_status;
  }

  releaseConflict(row: Delivery, attempt: Recovery) {
    const id = recoveryKey(row);
    if (attempt.phase !== "conflict" || this.listed.get(id) !== row || this.attempts.get(id) !== attempt ||
        !canCompareNewVersion(row, attempt) || !recoveryAction(row, this.actor)) return;
    try {
      window.sessionStorage.removeItem(storageKey(this.actor!, row));
    } catch {
      return;
    }
    this.attempts.delete(id);
    this.notify();
  }

  async recover(row: Delivery, reason: string) {
    const id = recoveryKey(row);
    if (!this.actor || this.listed.get(id) !== row) return;
    const prior = this.attempts.get(id);
    const operation = recoveryAction(row, this.actor, prior);
    const reasonCode = reason.trim();
    if (!operation || !reasonCode || reasonCode.length > 80) return;
    const now = new Date().toISOString();
    const request: Recovery = prior?.phase === "unknown"
      ? { ...prior, phase: "submitting", lastQuery: now }
      : { original: target(row), operation, key: idempotencyKey(operation), reason: reasonCode,
          body: commandBody(operation, row, reasonCode, this.actor),
          sent: now, lastQuery: operation === "reconcile_delivery" ? now : undefined, phase: "submitting" };
    if (!this.update(request)) return;
    const { original } = request;
    try {
      if (operation === "reconcile_delivery") {
        const result = await this.command<Delivery>(request);
        if (!sameDelivery(original, result) || !validVersion(result.version) || result.version <= original.version ||
            (result.entitlement_id !== undefined && !sameLineage(original, result))) throw new Error("delivery_mismatch");
        this.update({ ...request, phase: "queried", currentVersion: result.version }, true);
      } else {
        const receipt = await this.command<CallbackReceipt>(request);
        if (!matchesReceipt(original, receipt)) throw new Error("receipt_mismatch");
        const { event_id, receipt_id, status, received_at, correlation_id } = receipt;
        this.update({ ...request, phase: "accepted", receipt: { event_id, receipt_id, status, received_at, correlation_id } }, true);
      }
    } catch (error) {
      const problem = error instanceof M09ApiError ? error.problem : undefined;
      const status = problem?.status;
      const denied = status === 401 || status === 403;
      // Authorization is checked before the server looks up an idempotency
      // receipt. A denied replay says nothing about the first request.
      const unresolved = !status || status >= 500 || status === 408 || (denied && prior?.phase === "unknown");
      const phase = status === 412 ? "conflict" : unresolved ? "unknown" : "blocked";
      if (denied) this.listed.delete(id);
      const issue = problem ? `${problem.code}（${problem.correlation_id}）` : "連線中斷或回應無法核對";
      this.update({ ...request, phase, issue, currentVersion: problem?.current_version ?? undefined },
        phase === "conflict" || denied);
    }
  }

  private async command<T>({ original, operation, key, body }: Recovery): Promise<T> {
    const path = operation === "reconcile_delivery" ? `/deliveries/${encodeURIComponent(original.id)}/reconciliation`
      : `/dead-letters/${encodeURIComponent(original.dead_letter!.id)}/redrive`;
    const version = commandVersion(original, operation);
    const response = await this.fetcher(this.baseUrl + path, {
      method: "POST", credentials: "same-origin", body,
      headers: { "Content-Type": "application/json", "Idempotency-Key": key, "If-Match": `"${version}"` },
    });
    return this.read<T>(response);
  }

  private async read<T>(response: Response): Promise<T> {
    if (response.ok) return response.json();
    const problem = await response.json().catch(() => null);
    throw new M09ApiError({ ...problem, status: response.status, code: problem?.code ?? `HTTP_${response.status}`,
      correlation_id: problem?.correlation_id ?? response.headers.get("X-Correlation-Id") ?? "未提供" });
  }
}

export function commandVersion(row: Target | Delivery, operation: Operation) {
  return operation === "redrive_delivery_event" ? row.dead_letter?.version : row.version;
}

export function canCompareNewVersion(row: Delivery, attempt: Recovery) {
  if (!sameLineage(attempt.original, row) || row.version < attempt.original.version ||
      (attempt.operation === "redrive_delivery_event" && row.dead_letter?.id !== attempt.original.dead_letter?.id)) return false;
  const next = commandVersion(row, attempt.operation);
  const viewed = commandVersion(attempt.original, attempt.operation);
  return next !== undefined && validVersion(next) && viewed !== undefined && next > viewed && next >= (attempt.currentVersion ?? next);
}
