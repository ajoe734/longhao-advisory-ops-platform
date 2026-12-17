import { createContext, useContext, useLayoutEffect, useSyncExternalStore } from "react";
import type { ResearchCandidate } from "../features/pantheon_intake/types";
import type { DevIdentity } from "../shell/runtime";

type Decision = { unknown: ResearchCandidate; key: string; sent: string; last?: string } | "pending" | { conflict: ResearchCandidate } | { error: string };

// One registry per App. Identity objects belong to the current sign-in session.
export class CandidateDecisions {
  private rows = new Map<string, Decision>();
  private listeners = new Set<() => void>();
  private readers = new Set<(id: string) => void>();

  snapshot = () => this.rows;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  onComplete(reader: (id: string) => void) {
    this.readers.add(reader);
    return () => { this.readers.delete(reader); };
  }

  observe(row: ResearchCandidate) {
    const decision = this.rows.get(row.id);
    if (!decision || decision === "pending" || !("unknown" in decision)) return;
    if (row.version === decision.unknown.version) {
      this.update(row.id, { ...decision, last: new Date().toISOString() }, false);
      return;
    }
    if (!(row.version > decision.unknown.version)) return;
    // The original version can no longer commit. A newer open version needs comparison.
    this.update(row.id, row.state === "rejected" ? undefined : { conflict: decision.unknown }, false);
  }

  update(id: string, decision?: Decision, refresh = true) {
    this.rows = new Map(this.rows);
    if (decision) this.rows.set(id, decision);
    else this.rows.delete(id);
    if (refresh && decision !== "pending") this.readers.forEach(read => read(id));
    this.listeners.forEach(notify => notify());
  }
}

export function createCandidateRegistry() {
  const sessions = new Map<DevIdentity | null, CandidateDecisions>();
  return (identity: DevIdentity | null) => {
    if (!sessions.has(identity)) sessions.set(identity, new CandidateDecisions());
    return sessions.get(identity)!;
  };
}

export const CandidateSession = createContext<CandidateDecisions | null>(null);

export function useCandidateDecisions(reload: () => void, detailId?: string | null) {
  const session = useContext(CandidateSession);
  if (!session) throw new Error("Missing candidate session");
  const decisions = useSyncExternalStore(session.subscribe, session.snapshot);
  // Only mounted readers refresh, using their own authorization and current filters.
  useLayoutEffect(() => session.onComplete(id => {
    if (!detailId || id === detailId) reload();
  }), [session, reload, detailId]);
  return { session, decisions };
}
