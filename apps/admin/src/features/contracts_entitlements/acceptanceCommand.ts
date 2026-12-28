import { clearReservation, reserve, snapshot, useReservation } from "./commandReservation";
import type { AcceptanceReview, CompanyAcceptance } from "./types";

type Marker = {
  kind: "changed" | "unknown" | "confirmed";
  actor: string;
  version: number;
  decision: CompanyAcceptance["decision"];
  key: string;
  reference?: string;
  gatesOnly?: boolean;
};
export type AcceptanceHold = Marker | { kind: "busy" | "blocked" };

export function scopeOf(row: AcceptanceReview) {
  return "longhao.admin.acceptance.v1:" + JSON.stringify([row.tenant_id, row.id.toLowerCase()]);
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
  return decode(useReservation(scope), actor);
}

// Only a fresh, authorized read can advance beyond a rejected version or
// an acknowledged return for changes. An M01 projection cannot identify an
// unknown M02 command, even if its version has advanced.
export function reconcile(row: AcceptanceReview, actor: string) {
  const scope = scopeOf(row);
  const marker = decode(snapshot(scope), actor);
  if (!marker || !("version" in marker)) return;
  // Gate providers can advance independently of the application ETag.
  // Only a preflight read can set gatesOnly. A POST conflict still needs a newer version.
  if (marker.kind === "changed" && marker.gatesOnly === true && row.version === marker.version) {
    clearReservation(scope);
  } else if (row.version > marker.version &&
      (marker.kind === "changed" || (marker.kind === "confirmed" && marker.decision === "request_changes"))) {
    clearReservation(scope);
  }
}

export function acquire(scope: string) {
  return reserve<Marker>(scope, "decide_company_acceptance");
}
