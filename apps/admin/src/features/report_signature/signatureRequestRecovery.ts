import { RecoveryApi, type Summary } from "../recovery/api";
import type { Versioned } from "./api";
import type { ApiProblem, ReportVersion, SignatureSession } from "./types";

type ReadVersion = (id: string) => Promise<Versioned<ReportVersion>>;
type SignatureTransport = {
  read: ReadVersion;
  fetcher: typeof fetch;
  baseUrl: string;
  problem: (value: ApiProblem) => Error;
};
type Original = {
  scope: string;
  reportVersionId: string;
  etag: string;
  body: string;
  key: string;
  sent: string;
  correlation: string;
  requestId?: string;
};

const isId = (id: unknown): id is string =>
  typeof id === "string" && /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(id);
const validKey = (key: unknown) => typeof key === "string" && /^[A-Za-z0-9._:-]{8,128}$/.test(key);
const digest = /^[\da-f]{64}$/;
const sessions = new WeakMap<typeof fetch, Set<string>>();
const storageError = "無法核對分頁內的簽署紀錄，請先查明原筆。";

export class SignatureRequestUnknown extends Error {
  constructor() { super("簽署結果待查，請先查明原筆，勿重新簽署。"); }
}

// Never persist extra fields from the generic command interface. Compare the
// frozen package but keep the caller's exact JSON, including review order.
function matchesPackage(body: string, row: ReportVersion) {
  let value;
  try { value = JSON.parse(body); }
  catch { return false; }
  const reviews = value?.required_review_ids;
  return value?.signing_intent_confirmed === true && Object.keys(value).length === 5 &&
    isId(value.credential_id) &&
    digest.test(row.report_content_sha256) && value.report_content_sha256 === row.report_content_sha256 &&
    digest.test(row.bundle_manifest_sha256) && value.bundle_manifest_sha256 === row.bundle_manifest_sha256 &&
    Array.isArray(reviews) && reviews.length >= 1 && reviews.length <= 10 &&
    reviews.every(isId) && Array.isArray(row.required_review_ids) &&
    JSON.stringify([...reviews].sort()) === JSON.stringify([...row.required_review_ids].sort());
}

// The two-argument SignScreen client has an authorized fetcher, not an actor ID.
// A report-wide interlock also covers a replacement version or a new sign-in.
// Never infer the signer from the identity menu or return this envelope to a caller.
async function target(read: ReadVersion, id: string) {
  if (!isId(id)) throw new Error("報告版本 ID 格式不符。");
  const { value, etag } = await read(id);
  if (value.id !== id || !isId(value.tenant_id) || !isId(value.report_id) ||
      !Number.isSafeInteger(value.version) || value.version < 1 || etag !== `"${value.version}"`) {
    throw new Error("無法核對簽署版本與租戶。");
  }
  const scope = reportScope(value);
  return { scope, value, etag };
}

function reportScope(value: ReportVersion) {
  return "longhao.admin.m07.v1:" + JSON.stringify([value.tenant_id, value.report_id]);
}

export function hasOriginal(value: ReportVersion) {
  return stored(reportScope(value)) !== null;
}

function stored(scope: string) {
  try { return window.sessionStorage.getItem(scope); }
  catch { throw new Error(storageError); }
}

function replace(scope: string, before: string | null, after: string | null) {
  try {
    if (stored(scope) !== before) throw new Error();
    if (after === null) window.sessionStorage.removeItem(scope);
    else window.sessionStorage.setItem(scope, after);
    if (stored(scope) !== after) throw new Error();
  } catch { throw new Error(storageError); }
}

function rejected(status: number, result: unknown): result is ApiProblem {
  const error = result as Partial<ApiProblem> | null;
  return [400, 401, 403, 404, 409, 412, 422, 428].includes(status) &&
    error?.status === status && error.retryable === false && typeof error.code === "string" &&
    !!error.code && error.code !== "idempotency_conflict" && isId(error.correlation_id) &&
    typeof error.detail === "string";
}

function validSession(result: unknown, row: ReportVersion): result is SignatureSession {
  const receipt = result as Partial<SignatureSession> | null;
  return isId(receipt?.id) && receipt.purpose === "analyst_report" &&
    receipt.subject_id === row.id && receipt.tenant_id === row.tenant_id &&
    Number.isSafeInteger(receipt.version) && Number(receipt.version) > 0 &&
    typeof receipt.provider_session_ref === "string" && !!receipt.provider_session_ref &&
    typeof receipt.redirect_url === "string" && receipt.redirect_url.startsWith("https://") &&
    [receipt.created_at, receipt.updated_at, receipt.expires_at].every(at =>
      typeof at === "string" && Number.isFinite(Date.parse(at))) &&
    Array.isArray(receipt.allowed_actions) && typeof receipt.status === "string" &&
    ["pending", "verified", "failed", "expired"].includes(receipt.status);
}

export async function requestSignature(
  { read, fetcher, baseUrl, problem }: SignatureTransport,
  reportVersionId: string, etag: string, input: Record<string, unknown>, key: string,
): Promise<Versioned<SignatureSession>> {
  const id = reportVersionId.toLowerCase();
  // App memoizes the authorized fetcher per identity. Reserve before any await.
  let inFlight = sessions.get(fetcher);
  if (!inFlight) sessions.set(fetcher, inFlight = new Set());
  if (inFlight.has(id)) throw new SignatureRequestUnknown();
  inFlight.add(id);
  try {
    const body = JSON.stringify(input);
    const current = await target(read, id);
    const { scope, value } = current;
    if (stored(scope) !== null) throw new SignatureRequestUnknown();
    if (etag !== current.etag || value.state !== "ready_to_sign" ||
        !value.allowed_actions.includes("request_analyst_signature") || !matchesPackage(body, value) ||
        !validKey(key)) {
      throw new Error("版本、簽署內容或權限不符，請重新檢視後確認。");
    }

    const original: Original = {
      scope, reportVersionId, etag, body, key, sent: new Date().toISOString(), correlation: crypto.randomUUID(),
    };
    const raw = JSON.stringify(original);
    replace(scope, null, raw);
    let response: Response;
    let result: unknown;
    try {
      response = await fetcher(`${baseUrl}/report-versions/${encodeURIComponent(reportVersionId)}/signature`, {
        method: "POST", credentials: "same-origin", body,
        headers: { "Content-Type": "application/json", "If-Match": etag,
          "Idempotency-Key": key, "X-Correlation-Id": original.correlation },
      });
      result = await response.json();
    } catch { throw new SignatureRequestUnknown(); }

    if (rejected(response.status, result)) {
      replace(scope, raw, null);
      throw problem(result);
    }
    const replay = response.headers.get("Idempotency-Replayed");
    const receiptTag = response.headers.get("ETag");
    if (response.status !== 202 || !validSession(result, value) || receiptTag !== `"${result.version}"` ||
        (replay !== "true" && replay !== "false")) {
      throw new SignatureRequestUnknown();
    }
    replace(scope, raw, null);
    return { value: result, etag: receiptTag, replayed: replay === "true" };
  } finally {
    inFlight.delete(id);
  }
}

function restore(scope: string, raw: string): Original {
  try {
    const original: Original = JSON.parse(raw);
    if (original.scope !== scope || !isId(original.reportVersionId) || !isId(original.correlation) ||
        !validKey(original.key) || typeof original.etag !== "string" || !/^"[1-9]\d*"$/.test(original.etag) ||
        !Number.isFinite(Date.parse(original.sent)) || typeof original.body !== "string" ||
        (original.requestId !== undefined && !isId(original.requestId))) throw new Error();
    return original;
  } catch { throw new Error(storageError); }
}

function terminal(row: ReportVersion, detail: Summary) {
  if (row.state === "signed" && isId(row.signature_id)) {
    return detail.domain_state === "verified" && detail.state === "succeeded";
  }
  return row.state === "ready_to_sign" && (
    (detail.domain_state === "failed" && detail.state === "failed") ||
    (detail.domain_state === "expired" && detail.state === "closed")
  );
}

export async function recoverSignatureRequest(
  read: ReadVersion, fetcher: typeof fetch, reportVersionId: string, knownId?: string,
): Promise<Summary | null> {
  const id = reportVersionId.toLowerCase();
  if (sessions.get(fetcher)?.has(id)) throw new SignatureRequestUnknown();
  const { scope, value } = await target(read, id);
  const raw = stored(scope);
  if (raw === null) return null;
  const original = restore(scope, raw);
  if (original.reportVersionId.toLowerCase() !== id || !matchesPackage(original.body, value) ||
      value.version <= Number(original.etag.slice(1, -1))) throw new SignatureRequestUnknown();

  // UC-21 filters by current tenant, role and original ownership. A known
  // case ID only locates a record. It cannot establish a match by itself.
  const api = new RecoveryApi((path, init) => fetcher(path, { ...init, cache: "no-store", credentials: "same-origin" }));
  if (knownId !== undefined && (!isId(knownId) || (original.requestId && knownId !== original.requestId))) {
    throw new SignatureRequestUnknown();
  }
  let requestId = original.requestId ?? knownId;
  if (!requestId) {
    const page = await api.list(new URLSearchParams({ kind: "signature", q: id }));
    const matches = page.items.filter(row => row.kind === "signature" && row.related_id === id &&
      row.correlation_id === original.correlation);
    const [match] = matches;
    if (page.next_after !== null || matches.length !== 1 || !isId(match?.id)) throw new SignatureRequestUnknown();
    requestId = match.id;
  }
  const { value: detail, etag } = await api.get("signature", requestId);
  if (!etag || detail.related_id !== id || detail.correlation_id !== original.correlation) throw new SignatureRequestUnknown();

  if (value.state === "signature_pending" && detail.domain_state === "pending" &&
      (detail.state === "waiting" || detail.state === "unknown")) {
    // Completed sessions may disappear from the queue. Remember only the
    // verified server ID for subsequent authorized detail reads.
    replace(scope, raw, JSON.stringify({ ...original, requestId }));
  } else if (terminal(value, detail)) {
    replace(scope, raw, null);
  } else throw new SignatureRequestUnknown();
  return detail;
}
