import { clearReservation, reserve, snapshot, useReservation } from "./commandReservation";
import type { Contract } from "./types";

export type ChangeOperation = "create_contract_amendment" | "terminate_contract";
type Marker = {
  kind: "unknown" | "confirmed" | "changed";
  operation: ChangeOperation;
  actor: string;
  key: string;
  version: number;
  sent: string;
  reference?: string;
};
type Hold = Marker | { kind: "busy" | "blocked" };

function scope(row: Contract) {
  // Both commands affect the same contract. A different operator may not
  // bypass an unresolved write or see the original operator's reference.
  return "longhao.admin.contract-change.v1:" + JSON.stringify([row.tenant_id, row.id.toLowerCase()]);
}

function decode(raw: string | null, actor: string): Hold | null {
  if (raw === null) return null;
  if (raw === "busy") return { kind: "busy" };
  try {
    const marker: Marker = JSON.parse(raw);
    if (marker.actor === actor && Number.isSafeInteger(marker.version) && marker.version > 0
      && ["create_contract_amendment", "terminate_contract"].includes(marker.operation)
      && ["unknown", "confirmed", "changed"].includes(marker.kind)
      && typeof marker.key === "string" && marker.key.startsWith(marker.operation + ":")
      && Number.isFinite(Date.parse(marker.sent))
      && (marker.reference === undefined || typeof marker.reference === "string")) return marker;
  } catch { /* Keep unreadable operations locked. */ }
  return { kind: "blocked" };
}

export function useChangeHold(row: Contract | null, actor: string) {
  return decode(useReservation(row ? scope(row) : null), actor);
}

export function reserveChange(row: Contract, operation: ChangeOperation) {
  return reserve<Marker>(scope(row), operation);
}

// GET reports the current version, not the outcome of a particular key.
// A newer version only clears a definite acknowledgement or CAS rejection.
export function reconcileChange(row: Contract, actor: string) {
  const name = scope(row);
  const marker = decode(snapshot(name), actor);
  if (marker && "version" in marker && marker.kind !== "unknown" && row.version > marker.version) {
    clearReservation(name);
  }
}
