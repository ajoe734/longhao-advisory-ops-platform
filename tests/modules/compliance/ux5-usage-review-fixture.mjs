// The usage review a server returns for a material with nothing recorded in it yet.
export const isReview = url => url.endsWith("/usage-review");
export const materialUrl = url => url.replace(/\/usage-review$/, "");

export function emptyReview(material, changes = {}) {
  return {
    material_id: material.id, version: material.version, new_use_blocked: false, uses: [], deviations: [],
    policy_status: { filing_type: "TBD", retention_period: "TBD", validity_period: "TBD" },
    matched_metrics_by_source: [], allowed_actions: [], ...changes,
  };
}

// Follows the material's own reply, so a broken or refused material read stays the case under test.
export function reviewOf(material, id) {
  if (typeof material === "number") return material;
  return emptyReview({ id, version: Number.isSafeInteger(material?.version) ? material.version : 1 });
}
