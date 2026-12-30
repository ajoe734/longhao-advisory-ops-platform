import { validId } from "./api";
import type { AssessmentHost } from "./ValueAssessmentPanel";

type Read = AssessmentHost["read"];
type Scope = Parameters<Read>[0];
type Reply = Awaited<ReturnType<Read>>;
type Authorized = Extract<Reply, { kind: "authorized" }>;

// Hidden assignment (404), superseded revision (412) and no identity (401) are all
// "this exact request is not currently valid" — never distinguishable from access denial.
const DENIED_STATUSES = new Set([401, 403, 404, 412]);

function text(value: unknown): value is string {
  return typeof value === "string" && value !== "" && value.trim() === value;
}

function authorized(body: Record<string, unknown>, etag: string | null): Authorized | null {
  const { case_id, identity_scope, revision, source_version, result } = body;
  if (!text(case_id) || !text(identity_scope) || !text(revision)) return null;
  if (source_version !== null && !text(source_version)) return null;
  // The grant's revision is the single source of truth; the header must echo the same value.
  if (etag !== `"${revision}"`) return null;
  if (result == null || typeof result !== "object" || Array.isArray(result)) return null;
  const saved = body.saved_choice;
  const version = body.saved_version;
  if (version !== undefined && (typeof version !== "number" || !Number.isInteger(version) || version < 0)) return null;
  if (saved != null && (!version || !["trial", "original", "proposal"].includes(String(saved)))) return null;
  return {
    ...(version !== undefined ? { savedVersion: version,
      savedChoice: saved === "original" ? "保留原方案" : saved === "proposal" ? "提案" : saved === "trial" ? "僅試算" : undefined } : {}),
    kind: "authorized", caseId: case_id, identityScope: identity_scope, revision,
    sourceVersion: source_version ?? null, result,
  };
}

function envelope(value: unknown, etag: string | null, expectedRevision: string): Reply {
  if (!value || typeof value !== "object" || Array.isArray(value)) return { kind: "failed" };
  const body = value as Record<string, unknown>;
  if (body.kind === "unknown") {
    // "No source" still carries the grant's revision in the ETag; an unknown reply with a
    // missing or mismatched ETag is not distinguishable from a stale or substituted response.
    return etag === `"${expectedRevision}"` ? { kind: "unknown" } : { kind: "failed" };
  }
  if (body.kind !== "authorized") return { kind: "failed" };
  return authorized(body, etag) ?? { kind: "failed" };
}

/**
 * Read-only HTTP adapter for ValueAssessmentPanel's AssessmentHost. Binds every request to one
 * case and one expected revision and forwards the caller's AbortSignal; never retries, writes or
 * falls back to a derived or cached case. Every field in an authorized reply comes from this one
 * response, never from the request scope, so a stale or substituted source cannot pass review.
 */
export function createAssessmentHostRead(fetcher: typeof fetch): Read {
  return async function read(scope: Scope, signal: AbortSignal): Promise<Reply> {
    if (!validId(scope.caseId) || !text(scope.identityScope) || !text(scope.revision)) {
      return { kind: "failed" };
    }
    const response = await fetcher(`/api/v1/pricing/opportunities/${scope.caseId}/assessment`, {
      method: "GET", cache: "no-store", redirect: "error", credentials: "same-origin",
      headers: { "If-Match": `"${scope.revision}"` }, signal,
    });
    // Read every reply to the end, refusals too. The browser keeps a request open while its body is unread.
    const value = await response.json().catch(() => null);
    if (!response.ok) {
      if (response.status === 403 && value?.code === "ASSESSMENT_PURPOSE_RESTRICTED") {
        return { kind: "restricted" };
      }
      return { kind: DENIED_STATUSES.has(response.status) ? "denied" : "failed" };
    }
    return envelope(value, response.headers.get("ETag"), scope.revision);
  };
}

export function createAssessmentSave(fetcher: typeof fetch): NonNullable<AssessmentHost["save"]> {
  return async (scope, choice, key, version) => {
    if (!validId(scope.caseId) || !Number.isInteger(version) || version < 0) throw Error("invalid assessment");
    const response = await fetcher(`/api/v1/pricing/opportunities/${scope.caseId}/assessment`, {
      method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error",
      headers: { "If-Match": `"${scope.revision}"`, "Idempotency-Key": key, "Content-Type": "application/json" },
      body: JSON.stringify({ choice, version: String(version) }),
    });
    const result = await response.json().catch(() => null);
    if (!response.ok) throw Object.assign(Error("assessment unavailable"), {status: response.status});
    if (response.status !== 200 || !["true", "false"].includes(response.headers.get("Idempotency-Replayed") ?? "")
      || result?.version !== version + 1 || result.choice !== choice) throw Error("invalid assessment receipt");
    return result.version;
  };
}
