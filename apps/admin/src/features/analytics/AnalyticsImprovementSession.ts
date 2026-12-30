import type { DataGapRequest } from "./AnalyticsDataGaps";
import type { ImprovementPort, ImprovementWorkRef, ProposalSourceSummary } from "./AnalyticsImprovementHandoff";

type Request = Parameters<ImprovementPort["submit"]>[0];
type Outcome = "pending" | "unknown" | "confirmed" | "denied" | "conflict" | "rejected" | "not_connected";
type Snapshot<T, M = undefined> = { request: T; state: Outcome; work?: string; meta?: M };
const EMPTY_WORKS: readonly ImprovementWorkRef[] = Object.freeze([]);

// App replaces authorizedFetch on identity changes. Never persist requests in route or draft storage.
const sessions = new WeakMap<typeof fetch, ImprovementSession>();

export function improvementSession(fetcher: typeof fetch) {
  let session = sessions.get(fetcher);
  if (!session) {
    session = new ImprovementSession();
    sessions.set(fetcher, session);
  }
  return session;
}

export class ImprovementSession {
  private attempts = new Map<string, Attempt<Request, ProposalSourceSummary>>();
  private confirmed: readonly ImprovementWorkRef[] = EMPTY_WORKS;
  private workListeners = new Set<() => void>();

  open(source: string) {
    return this.openPendingOrKey(source, source);
  }

  openPendingOrKey(scope: string, key: string) {
    for (const attempt of this.attempts.values()) {
      const snap = attempt.read();
      if (attempt.scope === scope && snap && (snap.state === "unknown" || snap.state === "pending")) {
        return attempt;
      }
    }
    return this.attempts.get(key) ?? new Attempt<Request, ProposalSourceSummary>(this.attempts, key, (req, work_id) => this.rememberConfirmed({
      work_id, selection: req.selection, metric: req.selection.metric, observe_from: req.observe_from, observe_until: req.observe_until,
    }), scope);
  }

  readWorks = () => this.confirmed;

  subscribeWorks = (listener: () => void) => {
    this.workListeners.add(listener);
    return () => { this.workListeners.delete(listener); };
  };

  rememberConfirmed(ref: ImprovementWorkRef) {
    const id = ref.work_id.trim();
    if (!id) return;
    const next: ImprovementWorkRef = { ...ref, work_id: id };
    const existingIndex = this.confirmed.findIndex(item => item.work_id === id);
    if (existingIndex >= 0) {
      const updated = this.confirmed.slice();
      updated[existingIndex] = { ...updated[existingIndex], ...next };
      this.confirmed = Object.freeze(updated);
    } else {
      this.confirmed = Object.freeze([next, ...this.confirmed]);
    }
    this.workListeners.forEach(listener => listener());
  }

  revoke(metric?: string) {
    for (const attempt of this.attempts.values()) {
      if (!metric || attempt.read()?.request.selection.metric === metric) attempt.finish("denied");
    }
    const filtered = metric ? this.confirmed.filter(item => item.metric !== metric) : EMPTY_WORKS;
    if (filtered.length !== this.confirmed.length) {
      this.confirmed = filtered.length ? Object.freeze(filtered) : EMPTY_WORKS;
      this.workListeners.forEach(listener => listener());
    }
  }
}

// Only submitted requests survive unmount. A late response updates its own attempt,
// never the currently open form or a replacement created after revocation.
class Attempt<T extends Request | DataGapRequest, M = undefined> {
  private snapshot?: Snapshot<T, M>;
  private listeners = new Set<() => void>();

  constructor(
    private attempts: Map<string, Attempt<T, M>>,
    readonly key: string,
    private onConfirmed?: (request: T, work: string) => void,
    readonly scope?: string,
  ) {}

  read = () => this.snapshot;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  reset() {
    if (this.attempts.get(this.key) === this) return;
    this.snapshot = undefined;
    this.listeners.forEach(listener => listener());
  }

  release() {
    if (this.attempts.get(this.key) === this) this.attempts.delete(this.key);
  }

  finish(state: Outcome, work?: string) {
    if (!this.snapshot || this.attempts.get(this.key) !== this) return;
    const req = this.snapshot.request;
    this.snapshot = { request: req, state, work, meta: this.snapshot.meta };
    if (state === "confirmed" && work?.trim()) {
      this.onConfirmed?.(req, work.trim());
    }
    if (state !== "unknown" && state !== "confirmed") this.release();
    this.listeners.forEach(listener => listener());
  }

  async run(request: T, send: (payload: T) => ReturnType<ImprovementPort["submit"]>,
    recover?: (payload: T) => ReturnType<ImprovementPort["submit"]>, meta?: M) {
    const current = this.attempts.get(this.key);
    if (current && (current !== this || this.snapshot?.state !== "unknown" || this.snapshot.request !== request)) return;
    const replay = !!current;
    const action = replay ? recover : send;
    if (!action) return;
    const keptMeta = replay ? (this.snapshot?.meta ?? meta) : meta;
    this.attempts.set(this.key, this);
    this.snapshot = { request, state: "pending", meta: keptMeta };
    this.listeners.forEach(listener => listener());
    try {
      const payload = "selection" in request ? { ...request, selection: { ...request.selection } } : { ...request };
      const result = await action(payload);
      if (result.state === "confirmed" && result.work_id?.trim()) this.finish("confirmed", result.work_id);
      else this.finish(result.state === "not_connected" && !replay ? "not_connected" : "unknown");
    } catch (failure) {
      const status = (failure as { status?: number } | null)?.status;
      if (status === 401 || status === 403) this.finish("denied");
      else if (status === 409 || status === 412) this.finish("conflict");
      else if (status === 400 || status === 422) this.finish("rejected");
      else this.finish("unknown");
    }
  }
}

const gapSessions = new WeakMap<typeof fetch, DataGapSession>();

export function dataGapSession(fetcher: typeof fetch) {
  let session = gapSessions.get(fetcher);
  if (!session) {
    session = new DataGapSession();
    gapSessions.set(fetcher, session);
  }
  return session;
}

export class DataGapSession {
  private attempts = new Map<string, Attempt<DataGapRequest>>();

  open(key: string, scope?: string) {
    return this.attempts.get(key) ?? new Attempt(this.attempts, key, undefined, scope);
  }

  activeAttempt(scope: string) {
    for (const [key, attempt] of this.attempts.entries()) {
      const snap = attempt.read();
      if ((attempt.scope === scope || key.startsWith(scope)) && snap && (snap.state === "unknown" || snap.state === "pending")) {
        return attempt;
      }
    }
    return undefined;
  }

  revoke(allowed?: (request: DataGapRequest) => boolean) {
    for (const attempt of this.attempts.values()) {
      const request = attempt.read()?.request;
      if (!request || !allowed?.(request)) attempt.finish("denied");
    }
  }
}
