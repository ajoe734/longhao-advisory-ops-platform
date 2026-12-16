import { RecoveryApi, type Summary } from "../recovery/api";
import type { Versioned } from "./api";
import type { ApiProblem, ReportVersion, SignatureSession } from "./types";

type ReadVersion = (id: string) => Promise<Versioned<ReportVersion>>;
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

const uuid = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i;
const digest = /^[\da-f]{64}$/;
const inFlight = new Set<string>();
const unknown = "簽署結果待查，請先查明原筆，勿重新簽署。";
const storageError = "無法核對分頁內的簽署紀錄，請先查明原筆。";

export class SignatureRequestUnknown extends Error {
  constructor() { super(unknown); }
}

// Never persist extra fields from the generic command interface. Compare the
// frozen package but keep the caller's exact JSON, including review order.
function matchesPackage(body: string, row: ReportVersion) {
  const value = JSON.parse(body);
  const reviews = value?.required_review_ids;
  return value?.signing_intent_confirmed === true && Object.keys(value).length === 5 &&
    typeof value.credential_id === "string" && uuid.test(value.credential_id) &&
    digest.test(row.report_content_sha256) && value.report_content_sha256 === row.report_content_sha256 &&
    digest.test(row.bundle_manifest_sha256) && value.bundle_manifest_sha256 === row.bundle_manifest_sha256 &&
    Array.isArray(reviews) && reviews.length >= 1 && reviews.length <= 10 &&
    reviews.every(id => typeof id === "string" && uuid.test(id)) &&
    JSON.stringify([...reviews].sort()) === JSON.stringify([...row.required_review_ids].sort());
}

// The two-argument SignScreen client has an authorized fetcher, not an actor ID.
// A report-wide interlock also covers a replacement version or a new sign-in.
// Never infer the signer from the identity menu or return this envelope to a caller.
async function target(read: ReadVersion, id: string) {
  const { value, etag } = await read(id);
  if (!uuid.test(id) || value.id !== id.toLowerCase() || !uuid.test(value.tenant_id) || !uuid.test(value.report_id) ||
      !Number.isSafeInteger(value.version) || value.version < 1 || etag !== `"${value.version}"`) {
    throw new Error("無法核對簽署版本與租戶。");
  }
  const scope = "longhao.admin.m07.v1:" + JSON.stringify([value.tenant_id, value.report_id]);
  return { scope, value, etag };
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

export async function requestSignature(
  read: ReadVersion, fetcher: typeof fetch, baseUrl: string, reportVersionId: string,
  etag: string, input: Record<string, unknown>, key: string, problem: (value: ApiProblem) => Error,
): Promise<Versioned<SignatureSession>> {
  const id = reportVersionId.toLowerCase();
  if (inFlight.has(id)) throw new SignatureRequestUnknown();
  inFlight.add(id);
  try {
    const body = JSON.stringify(input);
    const current = await target(read, id);
    const { scope, value } = current;
    if (stored(scope) !== null) throw new SignatureRequestUnknown();
    if (etag !== current.etag || value.state !== "ready_to_sign" ||
        !value.allowed_actions.includes("request_analyst_signature") || !matchesPackage(body, value) ||
        !/^[A-Za-z0-9._:-]{8,128}$/.test(key)) {
      throw new Error("版本、簽署內容或權限不符，請重新檢視後確認。");
    }

    const original: Original = {
      scope, reportVersionId, etag, body, key, sent: new Date().toISOString(), correlation: crypto.randomUUID(),
    };
    const raw = JSON.stringify(original);
    replace(scope, null, raw);
    let response: Response;
    let result;
    try {
      response = await fetcher(`${baseUrl}/report-versions/${encodeURIComponent(reportVersionId)}/signature`, {
        method: "POST", credentials: "same-origin", body,
        headers: { "Content-Type": "application/json", "If-Match": etag,
          "Idempotency-Key": key, "X-Correlation-Id": original.correlation },
      });
      result = await response.json();
    } catch { throw new SignatureRequestUnknown(); }

    if ([400, 401, 403, 404, 409, 412, 422, 428].includes(response.status) &&
        result?.status === response.status && result.retryable === false && result.code &&
        result.code !== "idempotency_conflict" && result.correlation_id && result.detail) {
      replace(scope, raw, null);
      throw problem(result);
    }
    const replay = response.headers.get("Idempotency-Replayed");
    const receiptTag = response.headers.get("ETag");
    if (response.status !== 202 || !uuid.test(result?.id) || result.purpose !== "analyst_report" ||
        result.subject_id !== id || result.tenant_id !== value.tenant_id ||
        !Number.isSafeInteger(result.version) || result.version < 1 || receiptTag !== `"${result.version}"` ||
        (replay !== "true" && replay !== "false") || !["pending", "verified", "failed", "expired"].includes(result.status)) {
      throw new SignatureRequestUnknown();
    }
    replace(scope, raw, null);
    return { value: result, etag: receiptTag, replayed: replay === "true" };
  } finally {
    inFlight.delete(id);
  }
}

export async function recoverSignatureRequest(
  read: ReadVersion, fetcher: typeof fetch, reportVersionId: string,
): Promise<Summary | null> {
  const id = reportVersionId.toLowerCase();
  if (inFlight.has(id)) throw new SignatureRequestUnknown();
  const { scope, value } = await target(read, id);
  const raw = stored(scope);
  if (raw === null) return null;
  let original: Original;
  try {
    original = JSON.parse(raw);
    if (original.scope !== scope || original.reportVersionId.toLowerCase() !== id ||
        !uuid.test(original.correlation) || !/^[A-Za-z0-9._:-]{8,128}$/.test(original.key) ||
        !/^"[1-9]\d*"$/.test(original.etag) || !matchesPackage(original.body, value) ||
        (original.requestId !== undefined && !uuid.test(original.requestId))) throw new Error();
  } catch { throw new Error(storageError); }

  // UC-21 filters by current tenant, role and original ownership. Only send
  // the freshly authorized version, never the stored key, credential or body.
  const api = new RecoveryApi(fetcher);
  let requestId = original.requestId;
  if (!requestId) {
    const page = await api.list(new URLSearchParams({ kind: "signature", q: id }));
    const matches = page.items.filter(row => row.kind === "signature" && row.related_id === id &&
      row.correlation_id === original.correlation);
    if (page.next_after !== null || matches.length !== 1 || !uuid.test(matches[0]!.id)) throw new SignatureRequestUnknown();
    requestId = matches[0]!.id;
  }
  const { value: detail, etag } = await api.get("signature", requestId);
  if (!etag || detail.related_id !== id || detail.correlation_id !== original.correlation ||
      value.version <= Number(original.etag.slice(1, -1))) throw new SignatureRequestUnknown();

  if (detail.domain_state === "pending" && (detail.state === "waiting" || detail.state === "unknown")) {
    // Completed sessions may disappear from the queue. Remember only the
    // verified server ID for subsequent authorized detail reads.
    replace(scope, raw, JSON.stringify({ ...original, requestId }));
  } else if ((detail.domain_state === "failed" && detail.state === "failed") ||
             (detail.domain_state === "expired" && detail.state === "closed") ||
             (detail.domain_state === "verified" && detail.state === "succeeded")) {
    replace(scope, raw, null);
  } else throw new SignatureRequestUnknown();
  return detail;
}
