import { clearReservation, reserve, snapshot, useReservation } from "./commandReservation";
import type { ChangeLookup, Contract } from "./types";

export type ChangeOperation = ChangeLookup["operation"];
type Marker = ChangeLookup & {
  kind: "unknown" | "confirmed" | "changed";
  actor: string;
  digest?: string;
  version: number;
  sent: string;
  reference?: string;
};
type Hold = Marker | { kind: "busy" | "blocked" };

function scope(row: Contract) {
  // All changes affect the same contract. A different operator may not
  // bypass an unresolved write or see the original operator's reference.
  return "longhao.admin.contract-change.v1:" + JSON.stringify([row.tenant_id, row.id.toLowerCase()]);
}

function decode(raw: string | null, actor: string): Hold | null {
  if (raw === null) return null;
  if (raw === "busy") return { kind: "busy" };
  try {
    const marker: Marker = JSON.parse(raw);
    if (marker.actor === actor && Number.isSafeInteger(marker.version) && marker.version > 0
      && ["create_contract_amendment", "terminate_contract", "record_renewal_instruction"].includes(marker.operation)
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

// M02 canonical_hash sorts even the nested service and price fields. Keep
// only the fingerprint so a reload can verify the receipt without a POST body.
export async function changeDigest(contractId: string, body: object) {
  const json = JSON.stringify({ contract_id: contractId, ...body }, (_, value) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value);
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(json));
  return Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, "0")).join("");
}

// A newer version alone only clears a definite acknowledgement or CAS rejection.
export function reconcileChange(row: Contract, actor: string, lookup?: ChangeLookup) {
  const name = scope(row);
  const marker = decode(snapshot(name), actor);
  if (!marker || !("version" in marker) || row.version <= marker.version) return;
  if (marker.kind === "unknown") {
    const receipt = row.change_receipt;
    if (lookup?.key !== marker.key || lookup.operation !== marker.operation
      || receipt?.actor_id !== actor || receipt.operation !== marker.operation || receipt.key !== marker.key
      || receipt.contract_version !== marker.version + 1 || typeof marker.digest !== "string"
      || !/^[a-f0-9]{64}$/.test(marker.digest) || receipt.request_sha256 !== marker.digest) return;
  }
  clearReservation(name);
  return marker.kind === "unknown" ? marker.operation : undefined;
}
