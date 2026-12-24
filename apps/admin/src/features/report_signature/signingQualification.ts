import type { Versioned } from "./api";
import type { ApiProblem, ReportVersion } from "./types";

// Contract: database/proposals/ux-v5/people/signing-qualification-contract.md
export type SigningQualification =
  | { kind: "qualified"; credentialId: string; validUntil: string }
  | { kind: "blocked"; reason: string };

const QUERY_TIMEOUT_MS = 10_000;
const uuid = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i;
const zoned = /^\d{4}-\d\d-\d\dT.+(?:Z|[+-]\d\d:\d\d)$/;

const blockingReasons: Record<string, string> = {
  version_unavailable: "此報告版本目前不可簽署，請重新檢視原版本",
  work_restricted: "此工作目前受限，請洽權責人員",
  credential_unverified: "簽署憑證尚未確認",
};
const problemReasons: Record<string, string> = {
  PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING: "本人簽署資格未完成或已失效，請重新核對",
  PEOPLE_TRAINING_EXPIRED_OR_MISSING: "必要訓練未完成或已失效，請重新核對",
  PEOPLE_ACCESS_REVIEW_MISSING: "尚未完成權限複核，請重新核對",
  PEOPLE_ACCESS_REVIEW_EXPIRED: "權限複核已逾期，請重新核對",
  PEOPLE_POLICY_NOT_CONFIGURED: "簽署資格服務尚未啟用",
};
const statusReasons: Record<number, string> = {
  401: "登入已失效，請重新登入後再查詢",
  403: "目前無權簽署此版本",
  404: "找不到可由本人簽署的工作，請核對報告版本",
  503: "簽署資格服務暫時無法使用，請稍後重新查詢",
};
const unverifiable = "簽署資格回應無法核對，請重新查詢";

const blocked = (reason: string): SigningQualification => ({ kind: "blocked", reason });

function refusal(status: number, body: unknown) {
  const problem = body as Partial<ApiProblem> | null;
  const reason = problemReasons[String(problem?.code)] ?? statusReasons[status] ?? unverifiable;
  return blocked(typeof problem?.correlation_id === "string" ? `${reason}（${problem.correlation_id}）` : reason);
}

// A positive answer counts only for this signer and the exact version on screen.
function decide(body: unknown, { value: version, etag }: Versioned<ReportVersion>, actorId: string) {
  const answer = (body as { signing_qualification?: Record<string, unknown> } | null)?.signing_qualification;
  if (answer?.qualified === false) {
    return blocked(blockingReasons[String(answer.blocking_reason)] ?? unverifiable);
  }
  const scope = answer?.service_scope as Record<string, unknown> | undefined;
  const { credential_id: credentialId, valid_until: validUntil } = answer ?? {};
  if (answer?.qualified !== true || answer.blocking_reason !== null ||
      answer.actor_id !== actorId || answer.tenant_id !== version.tenant_id ||
      answer.report_version_id !== version.id || answer.report_revision !== version.version ||
      etag !== `"${version.version}"` || scope?.role !== "analyst_signer" || scope.purpose !== "analyst_report" ||
      scope.classification !== "research_confidential" || scope.resource_id !== version.id ||
      typeof credentialId !== "string" || !uuid.test(credentialId) ||
      typeof validUntil !== "string" || !zoned.test(validUntil) || !Number.isFinite(Date.parse(validUntil))) {
    return blocked(unverifiable);
  }
  if (Date.parse(validUntil) <= Date.now()) return blocked("簽署資格已逾期，請重新查詢");
  return { kind: "qualified" as const, credentialId, validUntil };
}

/** The signed-in person's qualification for this version. Every failure is a blocking reason, never a prior answer. */
export async function querySigningQualification(
  fetcher: typeof fetch, reviewed: Versioned<ReportVersion>, actorId: string,
): Promise<SigningQualification> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<SigningQualification>(resolve => {
    timer = setTimeout(() => {
      resolve(blocked("簽署資格查詢逾時，請重新查詢"));
      controller.abort();
    }, QUERY_TIMEOUT_MS);
  });
  const query = async () => {
    const response = await fetcher(
      `/api/v1/people/work-items?report_version_id=${encodeURIComponent(reviewed.value.id)}`,
      { credentials: "same-origin", cache: "no-store", signal: controller.signal },
    );
    const body: unknown = await response.json().catch(() => null);
    return response.ok ? decide(body, reviewed, actorId) : refusal(response.status, body);
  };
  try {
    return await Promise.race([query(), timeout]);
  } catch {
    return blocked("無法連線查詢簽署資格，請重新查詢");
  } finally {
    clearTimeout(timer);
  }
}
