import { useSyncExternalStore } from "react";
import { idempotencyKey } from "../../shell/runtime";

// One tab, one case, including a simultaneous second mount. Never persist
// credentials, the reason, gate evidence or a body that could be resubmitted.
const active = new Set<string>();
const listeners = new Set<() => void>();
function notify() { listeners.forEach(listener => listener()); }
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function snapshot(scope: string) {
  if (active.has(scope)) return "busy";
  try { return sessionStorage.getItem(scope); }
  catch { return "blocked"; }
}

export function useReservation(scope: string | null) {
  return useSyncExternalStore(subscribe, () => scope ? snapshot(scope) : null);
}

export function clearReservation(scope: string) {
  sessionStorage.removeItem(scope);
  notify();
}

export function reserve<Marker>(scope: string, operation: string) {
  if (snapshot(scope) !== null) return null;
  const key = idempotencyKey(operation);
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
