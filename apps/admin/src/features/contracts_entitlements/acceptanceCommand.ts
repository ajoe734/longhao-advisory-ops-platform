import { useSyncExternalStore } from "react";
import { idempotencyKey } from "../../shell/runtime";
import type { Application } from "../customer_identity_application/types";
import type { CompanyAcceptance } from "./types";

type Marker = {
  kind: "changed" | "unknown" | "confirmed";
  actor: string;
  version: number;
  decision: CompanyAcceptance["decision"];
  key: string;
  reference?: string;
};
export type AcceptanceHold = Marker | { kind: "busy" | "blocked" };

// One tab, one case, including a simultaneous second mount. Never persist
// credentials, the reason, gate evidence or a body that could be resubmitted.
const active = new Set<string>();
const listeners = new Set<() => void>();
function notify() { listeners.forEach(listener => listener()); }
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function scopeOf(row: Application) {
  return "longhao.admin.acceptance.v1:" + JSON.stringify([row.tenant_id, row.id.toLowerCase()]);
}

function snapshot(scope: string) {
  if (active.has(scope)) return "busy";
  try { return sessionStorage.getItem(scope); }
  catch { return "blocked"; }
}

function decode(raw: string | null, actor: string): AcceptanceHold | null {
  if (raw === null) return null;
  if (raw === "busy") return { kind: "busy" };
  try {
    const marker: Marker = JSON.parse(raw);
    if (marker.actor === actor && Number.isSafeInteger(marker.version) && marker.version > 0
      && ["accept", "reject", "request_changes"].includes(marker.decision)
      && ["unknown", "changed", "confirmed"].includes(marker.kind)
      && typeof marker.key === "string" && marker.key.startsWith("decide_company_acceptance:")
      && (marker.reference === undefined || typeof marker.reference === "string")
      && (marker.kind !== "confirmed" || marker.reference)) return marker;
  } catch { /* unreadable, keep the case closed */ }
  return { kind: "blocked" };
}

export function useAcceptanceHold(scope: string | null, actor: string) {
  const raw = useSyncExternalStore(subscribe, () => scope ? snapshot(scope) : null);
  return decode(raw, actor);
}

// Only a fresh, authorized read can advance beyond a rejected version or
// an acknowledged return for changes. An M01 projection cannot identify an
// unknown M02 command, even if its version has advanced.
export function reconcile(row: Application, actor: string) {
  const scope = scopeOf(row);
  const marker = decode(snapshot(scope), actor);
  if (marker && "version" in marker && row.version > marker.version &&
      (marker.kind === "changed" || (marker.kind === "confirmed" && marker.decision === "request_changes"))) {
    sessionStorage.removeItem(scope);
    notify();
  }
}

export function acquire(scope: string) {
  if (snapshot(scope) !== null) return null;
  const key = idempotencyKey("decide_company_acceptance");
  active.add(scope);
  notify();
  let saved: string | null = null;
  function save(marker: Marker | null) {
    if (sessionStorage.getItem(scope) !== saved) throw new Error("原操作已變更。");
    saved = marker ? JSON.stringify(marker) : null;
    if (saved) sessionStorage.setItem(scope, saved);
    else sessionStorage.removeItem(scope);
    if (sessionStorage.getItem(scope) !== saved) throw new Error("無法保存原操作。");
  }
  return {
    key, save,
    // Only release the transient GET/POST reservation. An unresolved
    // write keeps the marker installed before the POST.
    finish() {
      active.delete(scope);
      notify();
    },
  };
}
