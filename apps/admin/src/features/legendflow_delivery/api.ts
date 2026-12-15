import { idempotencyKey, type DevIdentity } from "../../shell/runtime";
import type { ApiProblem, CallbackReceipt, Delivery, Page } from "./types";

export class M09ApiError extends Error {
  constructor(public readonly problem: ApiProblem) {
    super(problem.detail);
  }
}

type Operation = "reconcile_delivery" | "redrive_delivery_event";
export interface Recovery {
  original: Delivery;
  operation: Operation;
  key: string;
  sent: string;
  lastQuery?: string;
  reason: string;
  phase: "submitting" | "unknown" | "conflict" | "blocked" | "accepted" | "queried";
  issue?: string;
  currentVersion?: number;
  receipt?: CallbackReceipt;
}

export function sameDelivery(a: Delivery, b: Delivery) {
  return a.tenant_id === b.tenant_id && a.id === b.id && a.customer_id === b.customer_id &&
    a.publication_id === b.publication_id && a.channel === b.channel && a.content_sha256 === b.content_sha256;
}

export function recoveryKey(row: Delivery) {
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
  if (attempt.phase === "submitting") return true;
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
  const canQuery = row.allowed_actions.includes("reconcile_delivery") &&
    ["queued", "unknown", "accepted", "failed"].includes(row.state);
  if (attempt) {
    if (!sameDelivery(attempt.original, row) || hasConflict(row, attempt)) return null;
    if (awaitingOriginal(row, attempt)) {
      // Replay only a lookup with the exact original envelope. Never replay a redrive.
      return attempt.phase === "unknown" && attempt.operation === "reconcile_delivery" &&
        row.version === attempt.original.version && canQuery ? "reconcile_delivery" : null;
    }
  }
  const job = row.dead_letter;
  if (row.state === "failed" && !row.delivered_at && !row.read_at && actor &&
      job?.id && job.event_id && job.version > 0 && row.allowed_actions.includes("redrive_delivery_event")) {
    return "redrive_delivery_event";
  }
  return canQuery ? "reconcile_delivery" : null;
}

// The shell keeps an identity object for one sign-in, including across route
// changes. Only mounted readers of this session can see completions.
const sessions = new WeakMap<object, FetchM09Api>();

export function deliveryClient(identity: DevIdentity | null, fetcher: typeof fetch) {
  const owner = identity ?? fetcher;
  let client = sessions.get(owner);
  if (!client) {
    client = new FetchM09Api("/api/v1", fetcher, identity?.actor_id);
    sessions.set(owner, client);
  }
  return client;
}

export class FetchM09Api {
  constructor(private readonly baseUrl = "/api/v1", private readonly fetcher: typeof fetch = fetch,
              readonly actor?: string) {}

  private state = { attempts: new Map<string, Recovery>(), refresh: 0 };
  private listeners = new Set<() => void>();
  snapshot = () => this.state;
  subscribe = (notify: () => void) => {
    this.listeners.add(notify);
    return () => { this.listeners.delete(notify); };
  };

  private update(id: string, attempt?: Recovery, refresh = false) {
    const attempts = new Map(this.state.attempts);
    if (attempt) attempts.set(id, attempt);
    else attempts.delete(id);
    this.state = { attempts, refresh: this.state.refresh + Number(refresh) };
    this.listeners.forEach(notify => notify());
  }

  async listDeliveries(publication: string | null, original: string | null): Promise<Page<Delivery>> {
    const query = new URLSearchParams({ limit: "50" });
    const items: Delivery[] = [];
    let asOf: string | undefined;
    const cursors = new Set<string>();
    do {
      const response = await this.fetcher(`${this.baseUrl}/deliveries?${query}`, { credentials: "same-origin" });
      const page = await this.read<Page<Delivery>>(response);
      asOf ??= page.as_of;
      if (asOf !== page.as_of) throw new Error("delivery_snapshot_changed");
      for (const row of page.items) {
        if ((publication && row.publication_id !== publication) || (original && row.id !== original)) continue;
        const prior = this.state.attempts.get(recoveryKey(row));
        if (prior && (!sameDelivery(prior.original, row) || prior.original.entitlement_id !== row.entitlement_id ||
            prior.original.replaces_delivery_id !== row.replaces_delivery_id)) throw new Error("delivery_mismatch");
        items.push(row);
      }
      if (!page.next_cursor || (original && items.length)) break;
      if (cursors.has(page.next_cursor)) throw new Error("delivery_cursor_repeated");
      cursors.add(page.next_cursor);
      query.set("cursor", page.next_cursor);
      query.set("as_of", asOf);
    } while (true);
    return { items, as_of: asOf, next_cursor: null, total_estimate: items.length };
  }

  releaseConflict(row: Delivery, attempt: Recovery) {
    const id = recoveryKey(row);
    if (attempt.phase === "conflict" && this.state.attempts.get(id) === attempt && sameDelivery(row, attempt.original)
        && canCompareNewVersion(row, attempt)) this.update(id);
  }

  async recover(row: Delivery, reason: string) {
    const id = recoveryKey(row);
    const prior = this.state.attempts.get(id);
    const operation = recoveryAction(row, this.actor, prior);
    if (!operation || !reason.trim() || reason.trim().length > 80) return;
    const now = new Date().toISOString();
    const request: Recovery = prior?.phase === "unknown" && awaitingOriginal(row, prior)
      ? { ...prior, phase: "submitting", lastQuery: now }
      : { original: row, operation, key: idempotencyKey(operation), reason: reason.trim(),
          sent: now, lastQuery: operation === "reconcile_delivery" ? now : undefined, phase: "submitting" };
    this.update(id, request);
    const { original, key } = request;
    const body = { reason_code: request.reason };
    try {
      if (operation === "reconcile_delivery") {
        const result = await this.command<Delivery>(`/deliveries/${encodeURIComponent(original.id)}/reconciliation`,
          original.version, body, key);
        if (!sameDelivery(original, result) || !(result.version > original.version)) throw new Error("delivery_mismatch");
        this.update(id, { ...request, phase: "queried", currentVersion: result.version }, true);
      } else {
        const job = original.dead_letter!;
        const receipt = await this.command<CallbackReceipt>(`/dead-letters/${encodeURIComponent(job.id)}/redrive`,
          job.version, { ...body, approved_by: this.actor, expected_event_id: job.event_id,
            revalidate_entitlement: true, revalidate_content_expiry: true }, key);
        if (receipt.event_id !== job.event_id || !receipt.receipt_id ||
            !["accepted", "duplicate"].includes(receipt.status)) throw new Error("receipt_mismatch");
        this.update(id, { ...request, phase: "accepted", receipt }, true);
      }
    } catch (error) {
      const problem = error instanceof M09ApiError ? error.problem : undefined;
      const status = problem?.status;
      const phase = status === 412 ? "conflict" : !status || status >= 500 || status === 408 ? "unknown" : "blocked";
      const issue = problem ? `${problem.code}（${problem.correlation_id}）` : "連線中斷或回應無法核對";
      this.update(id, { ...request, phase, issue, currentVersion: problem?.current_version ?? undefined },
        phase === "conflict" || status === 403 || status === 401);
    }
  }

  private async command<T>(path: string, version: number, body: Record<string, unknown>, key: string): Promise<T> {
    const response = await this.fetcher(this.baseUrl + path, {
      method: "POST", credentials: "same-origin", body: JSON.stringify(body),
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

export function commandVersion(row: Delivery, operation: Operation) {
  return operation === "redrive_delivery_event" ? row.dead_letter?.version : row.version;
}

export function canCompareNewVersion(row: Delivery, attempt: Recovery) {
  const next = commandVersion(row, attempt.operation);
  const viewed = commandVersion(attempt.original, attempt.operation);
  return next !== undefined && viewed !== undefined && next > viewed && next >= (attempt.currentVersion ?? next);
}
