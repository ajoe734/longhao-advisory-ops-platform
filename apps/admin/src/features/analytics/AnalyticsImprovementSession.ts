import type { ImprovementPort } from "./AnalyticsImprovementHandoff";

type Request = Parameters<ImprovementPort["submit"]>[0];
type Outcome = "pending" | "unknown" | "confirmed" | "denied" | "conflict" | "rejected" | "not_connected";
type Snapshot = { request: Request; state: Outcome; work?: string };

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

  open(source: string) {
    return this.attempts.get(source) ?? new Attempt(this.attempts, source);
  }

  revoke(metric?: string) {
    for (const attempt of this.attempts.values()) {
      if (!metric || attempt.read()?.request.selection.metric === metric) attempt.finish("denied");
    }
  }
}

// Only submitted requests survive unmount. A late response updates its own attempt,
// never the currently open form or a replacement created after revocation.
class Attempt {
  private snapshot?: Snapshot;
  private listeners = new Set<() => void>();

  constructor(private attempts: Map<string, Attempt>, private source: string) {}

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
    this.snapshot = { request: this.snapshot.request, state, work };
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
      const result = await port.submit({ ...request, selection: { ...request.selection } });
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
