import type { ImprovementPort, ImprovementWorkRef } from "./AnalyticsImprovementHandoff";

type Request = Parameters<ImprovementPort["submit"]>[0];
type Outcome = "pending" | "unknown" | "confirmed" | "denied" | "conflict" | "rejected" | "not_connected";
type Snapshot = { request: Request; state: Outcome; work?: string };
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
  private attempts = new Map<string, Attempt>();
  private confirmed: readonly ImprovementWorkRef[] = EMPTY_WORKS;
  private workListeners = new Set<() => void>();

  open(source: string) {
    return this.attempts.get(source) ?? new Attempt(this.attempts, source, ref => this.rememberConfirmed(ref));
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
class Attempt {
  private snapshot?: Snapshot;
  private listeners = new Set<() => void>();

  constructor(
    private attempts: Map<string, Attempt>,
    private source: string,
    private onConfirmed: (ref: ImprovementWorkRef) => void,
  ) {}

  read = () => this.snapshot;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  reset() {
    if (this.attempts.get(this.source) === this) return;
    this.snapshot = undefined;
    this.listeners.forEach(listener => listener());
  }

  release() {
    if (this.attempts.get(this.source) === this) this.attempts.delete(this.source);
  }

  finish(state: Outcome, work?: string) {
    if (!this.snapshot || this.attempts.get(this.source) !== this) return;
    const req = this.snapshot.request;
    this.snapshot = { request: req, state, work };
    if (state === "confirmed" && work?.trim()) {
      this.onConfirmed({
        work_id: work.trim(),
        metric: req.selection.metric,
        observe_from: req.observe_from,
        observe_until: req.observe_until,
      });
    }
    if (state !== "unknown" && state !== "confirmed") this.release();
    this.listeners.forEach(listener => listener());
  }

  async submit(port: ImprovementPort, request: Request) {
    const current = this.attempts.get(this.source);
    if (current && (current !== this || this.snapshot?.state !== "unknown" || this.snapshot.request !== request)) return;
    const replay = !!current;
    this.attempts.set(this.source, this);
    this.snapshot = { request, state: "pending" };
    this.listeners.forEach(listener => listener());
    try {
      const payload = { ...request, selection: { ...request.selection } };
      const result = replay && port.recover ? await port.recover(payload) : await port.submit(payload);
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

export type DataGapRequestLike = {
  scope: "metric" | "economics" | "customer_results" | "forecast";
  metric: string | null;
  group?: string | null;
  source?: string | null;
  service?: string | null;
  rule_version?: string | null;
  start: string;
  end: string;
  as_of: string;
  module: "M02" | "M06" | "M10" | "M13" | "M14";
  owner_id: string;
  gap_summary: string;
  expected_version: number;
  idempotency_key: string;
};
export type DataGapDispatchPortLike = {
  expected_version: number;
  dispatch(request: DataGapRequestLike): Promise<{ state: "not_connected" | "unknown" | "confirmed"; work_id?: string | null }>;
  recover?(request: DataGapRequestLike): Promise<{ state: "not_connected" | "unknown" | "confirmed"; work_id?: string | null }>;
};
type DataGapOutcome = "pending" | "unknown" | "confirmed" | "denied" | "conflict" | "rejected" | "not_connected";
type DataGapSnapshot = { request: DataGapRequestLike; state: DataGapOutcome; work?: string };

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
  private attempts = new Map<string, DataGapAttempt>();

  open(key: string) {
    return this.attempts.get(key) ?? new DataGapAttempt(this.attempts, key);
  }

  activeAttempt(prefix: string) {
    for (const [key, attempt] of this.attempts.entries()) {
      const snap = attempt.read();
      if (key.startsWith(prefix) && snap && (snap.state === "unknown" || snap.state === "pending")) {
        return attempt;
      }
    }
    return undefined;
  }

  revoke() {
    for (const attempt of this.attempts.values()) {
      attempt.finish("denied");
    }
  }
}

export class DataGapAttempt {
  private snapshot?: DataGapSnapshot;
  private listeners = new Set<() => void>();

  constructor(private attempts: Map<string, DataGapAttempt>, readonly key: string) {}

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

  finish(state: DataGapOutcome, work?: string) {
    if (!this.snapshot || this.attempts.get(this.key) !== this) return;
    this.snapshot = { request: this.snapshot.request, state, work };
    if (state !== "unknown" && state !== "confirmed") this.release();
    this.listeners.forEach(listener => listener());
  }

  async dispatch(port: DataGapDispatchPortLike, request: DataGapRequestLike) {
    const current = this.attempts.get(this.key);
    if (current && (current !== this || this.snapshot?.state !== "unknown" || this.snapshot.request !== request)) return;
    const replay = !!current;
    this.attempts.set(this.key, this);
    this.snapshot = { request, state: "pending" };
    this.listeners.forEach(listener => listener());
    try {
      const payload = { ...request };
      const res = replay && port.recover ? await port.recover(payload) : await port.dispatch(payload);
      if (res.state === "confirmed" && res.work_id?.trim()) this.finish("confirmed", res.work_id);
      else if (res.state === "not_connected" && !replay) this.finish("not_connected");
      else this.finish("unknown");
    } catch (failure) {
      const status = (failure as { status?: number } | null)?.status;
      if (status === 401 || status === 403) this.finish("denied");
      else if (status === 409 || status === 412) this.finish("conflict");
      else if (status === 400 || status === 422) this.finish("rejected");
      else this.finish("unknown");
    }
  }
}
