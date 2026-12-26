// UC-21-F, DEV-11 single-engagement proposal. Authentication belongs to App's fetcher.
import { idempotencyKey } from "../../shell/runtime";
import { RecoveryProblem } from "./api";

const path = "/api/v1/operations/vendor-engagements/";
export const stages = {
  new: "尚未送審", pending: "條款待補正", review: "待異人核定", approved: "已核定",
  review_required: "範圍或評估已變更，須重新送審", exiting: "退出查證中", exited: "退出完成",
};
export const controls = {
  responsibility: "責任", service_level: "服務水準", data_use: "資料用途", exit: "退出與資料處理", incident: "事故通報",
};
export const outcomes = {
  unknown: "結果未知", pending: "處理中", failed: "查證失敗", payment_stopped: "僅已停付",
  returned: "已返還", deleted: "已刪除", revoked: "已撤權",
};
type Control = keyof typeof controls;
type Target = { revision: number; digest: string };
type Observation = {
  checked_at: string; observed_at?: string; outcome: keyof typeof outcomes; evidence_id?: string | null;
};
type Obligation = Target & {
  kind: "data" | "access"; item: string; operation_id: string; evidence_id: string | null; observations: Observation[];
};
type Status = keyof typeof stages;
export type VendorView = {
  version: number; status: Status; scope_digest: string; target: Target | null;
  scope: {
    tenant_id: string; engagement_id: string; vendor_id: string; service_id: string; contract_version_id: string;
    version: number; purpose: string; data_classes: string[]; access_scope: string[];
    cost: string; currency: string; synthetic: true; valid_until: string | null;
  };
  assessment: ({ assessment_id: string; assessor_id: string } & Record<Control, boolean | null>) | null;
  missing: Control[]; obligations: Obligation[]; remaining: Obligation[];
  expired: boolean; escalation: { incident_id: string; actor_id: string; at: string; operation_ids: string[] } | null;
  proposals: {
    target: Target; scope_version: number; contract_version_id: string; missing: Control[];
    assessment: VendorView["assessment"]; approval: { actor_id: string; at: string } | null;
  }[];
  // Optional server projection as in recovery. DEV-11 view alone grants no commands.
  allowed_actions?: Action[];
};
const receiptStates = {
  submit: ["pending", "review"], approve: ["approved"], begin_exit: ["exiting"], check_exit: ["exiting", "exited"],
  escalate: ["exiting"],
} satisfies Record<string, Status[]>;
export type Action = keyof typeof receiptStates;
export type VendorRow = {
  engagement_id: string; vendor_id: string; service_id: string; purpose: string; valid_until: string | null;
  version: number; status: Status; expired: boolean; allowed_actions: Action[]; remaining: number;
};
export type Command = Readonly<{
  id: string; action: Action; version: number; key: string; body: string; sent: string;
}>;
export type Receipt = { engagement_id: string; action: Action; version: number; status: Status };

export function isEngagementId(id: unknown): id is string {
  return typeof id === "string" && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(id);
}
const digest = (v: string) => typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
const positive = (v: number) => Number.isSafeInteger(v) && v > 0;
const code = (v: string) => typeof v === "string" && !!v && v === v.trim();
const inventory = (v: string[]) => Array.isArray(v) && !!v.length && v.every(code) && v.length === new Set(v).size;
const validTarget = (v: Target | null): v is Target => !!v && positive(v.revision) && digest(v.digest);
const timestamp = (v?: string) => typeof v === "string" && /(?:Z|[+-]\d\d:\d\d)$/.test(v) && Number.isFinite(Date.parse(v));

function validTerms({ assessment, target, missing, status }: VendorView) {
  if (!Array.isArray(missing)) return false;
  if (!["pending", "review", "approved"].includes(status)) return !missing.length && !target && !assessment;
  if (!validTarget(target) || (status === "pending") !== !!missing.length) return false;
  if (assessment !== null && (!isEngagementId(assessment.assessor_id) || !isEngagementId(assessment.assessment_id))) return false;
  return new Set(missing).size === missing.length && missing.every(key => Object.hasOwn(controls, key))
    && (Object.keys(controls) as Control[]).every(key => {
      const result = assessment === null ? null : assessment[key];
      return (result === null || typeof result === "boolean") && missing.includes(key) === (result !== true);
    });
}

// Never infer exit from an empty remaining list, a command receipt or payment status.
// Each historical approval must cover both data and access with distinct proof.
function validExit({ status, obligations, remaining }: VendorView) {
  if (!Array.isArray(obligations) || !Array.isArray(remaining)) return false;
  if (status !== "exiting" && status !== "exited") return !obligations.length && !remaining.length;
  const revisions = new Map<number, { digest: string; data: Set<string>; access: Set<string> }>();
  const operations = new Set<string>(), evidence = new Set<string>();
  const missing = new Map<string, Obligation>();
  for (const op of obligations) {
    if (!validTarget(op) || !isEngagementId(op.operation_id) || operations.has(op.operation_id)
      || !["data", "access"].includes(op.kind) || !code(op.item) || !Array.isArray(op.observations)) return false;
    operations.add(op.operation_id);
    const revision = revisions.get(op.revision) ?? { digest: op.digest, data: new Set<string>(), access: new Set<string>() };
    if (revision.digest !== op.digest || revision[op.kind].has(op.item)) return false;
    revision[op.kind].add(op.item);
    revisions.set(op.revision, revision);
    for (const o of op.observations) {
      if (!o || !timestamp(o.checked_at) || (o.observed_at !== undefined && !timestamp(o.observed_at))) return false;
      if (["unknown", "pending", "failed", "payment_stopped"].includes(o.outcome)) {
        if (o.evidence_id != null) return false;
      } else if (o !== op.observations.at(-1) || !o.observed_at || !isEngagementId(o.evidence_id)
        || o.evidence_id !== op.evidence_id || evidence.has(o.evidence_id)
        || !(op.kind === "access" ? o.outcome === "revoked" : ["returned", "deleted"].includes(o.outcome))) return false;
    }
    if (op.evidence_id === null) missing.set(op.operation_id, op);
    else {
      if (!isEngagementId(op.evidence_id) || op.evidence_id !== op.observations.at(-1)?.evidence_id) return false;
      evidence.add(op.evidence_id);
    }
  }
  if (!revisions.size || [...revisions.values()].some(r => !r.data.size || !r.access.size)
    || (status === "exited") !== (missing.size === 0) || remaining.length !== missing.size) return false;
  return remaining.every(item => {
    const op = missing.get(item.operation_id);
    return op && item.evidence_id === null && item.revision === op.revision && item.digest === op.digest
      && item.item === op.item && item.kind === op.kind && missing.delete(item.operation_id);
  });
}

async function read<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const ref = response.headers.get("X-Correlation-Id") ?? body?.correlation_id;
    throw new RecoveryProblem(response.status, String(body?.code ?? ""), isEngagementId(ref) ? ref : undefined);
  }
  if (response.status !== 200) throw new Error("INVALID_VENDOR_RESPONSE");
  return response.json();
}

export async function getVendor(fetcher: typeof fetch, id: string, signal: AbortSignal) {
  if (!isEngagementId(id)) throw new Error("INVALID_VENDOR_ID");
  const response = await fetcher(path + id, { signal, cache: "no-store" });
  const view = await read<VendorView>(response);
  const { scope, version, status, allowed_actions } = view;
  if (!scope || scope.synthetic !== true || scope.engagement_id !== id || !positive(scope.version)
    || ![scope.tenant_id, scope.vendor_id, scope.service_id, scope.contract_version_id].every(isEngagementId)
    || !code(scope.purpose) || !inventory(scope.data_classes) || !inventory(scope.access_scope)
    || typeof scope.cost !== "string" || !/^(0|[1-9]\d*)(\.\d+)?$/.test(scope.cost)
    || typeof scope.currency !== "string" || !/^[A-Z]{3}$/.test(scope.currency)
    || !digest(view.scope_digest) || typeof status !== "string" || !Object.hasOwn(stages, status)
    || !(status === "new" ? version === 0 : positive(version)) || response.headers.get("ETag") !== '"' + version + '"'
    || !(scope.valid_until === null || timestamp(scope.valid_until)) || typeof view.expired !== "boolean"
    || (view.expired && status === "approved") || !Array.isArray(view.proposals)
    || !view.proposals.every((item, index) => validTarget(item?.target) && item.target.revision === index + 1)
    || (view.escalation !== null && (!isEngagementId(view.escalation?.incident_id) || !["exiting", "exited"].includes(status)))
    || (allowed_actions !== undefined && !Array.isArray(allowed_actions)) || !validTerms(view)) {
    throw new Error("INVALID_VENDOR_VIEW");
  }
  if (!validExit(view)) throw new Error("INVALID_EXIT_EVIDENCE");
  return view;
}

export async function getEligibility(fetcher: typeof fetch, id: string, target: Target, signal: AbortSignal) {
  const query = new URLSearchParams({ revision: String(target.revision), digest: target.digest });
  const response = await fetcher(path + id + "/eligible?" + query, { signal, cache: "no-store" });
  const data = await read<{ eligible: boolean }>(response);
  if (typeof data?.eligible !== "boolean" || Object.keys(data).length !== 1) throw new Error("INVALID_ELIGIBILITY");
  return data.eligible;
}

export function command(view: VendorView, action: Action): Command {
  const { scope, scope_digest, target, version } = view;
  if (!view.allowed_actions?.includes(action) || (action === "approve" && !target)) throw new Error("UNAVAILABLE_ACTION");
  const input = action === "submit" ? { action, scope_digest }
    : action === "approve" ? { action, revision: target!.revision, digest: target!.digest } : { action };
  return { id: scope.engagement_id, action, version, key: idempotencyKey("vendor-" + action),
    body: JSON.stringify(input), sent: new Date().toISOString() };
}

export async function sendVendor(fetcher: typeof fetch, original: Command, signal: AbortSignal) {
  const { id, key, body, action, version } = original;
  const response = await fetcher(path + id + "/actions", {
    method: "POST", signal, cache: "no-store", body,
    headers: { "Content-Type": "application/json", "If-Match": '"' + version + '"', "Idempotency-Key": key },
  });
  const receipt = await read<Receipt>(response);
  const replay = response.headers.get("Idempotency-Replayed");
  const valid: readonly Status[] = receiptStates[action];
  if (receipt?.engagement_id !== id || receipt.action !== action || receipt.version !== version + 1
    || !positive(receipt.version) || !valid.includes(receipt.status) || response.headers.get("ETag") !== '"' + receipt.version + '"'
    || (replay !== "true" && replay !== "false")) throw new Error("INVALID_VENDOR_RECEIPT");
  return { ...receipt, replayed: replay === "true" };
}
