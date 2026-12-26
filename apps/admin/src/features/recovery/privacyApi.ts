// UC-21-E. The server owns every verification, decision and receipt shown here.
import { idempotencyKey } from "../../shell/runtime";
import { RecoveryProblem } from "./api";

const path = "/api/v1/operations/privacy-requests/";
export function isRequestId(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(value);
}

type Target = { revision: number; digest: string };
export type Input = { action: "receive" | "refresh" | "assess" | "process" | "reply" }
  | ({ action: "approve" } & Target) | { action: "lookup"; operation_id: string };
export type Action = Input["action"];
export type Command = Readonly<{
  id: string; version: number; action: Action; body: string; key: string; sent: string;
}>;
export function command(id: string, version: number, input: Input): Command {
  return { id, version, action: input.action, body: JSON.stringify(input),
    key: idempotencyKey("privacy-" + input.action), sent: new Date().toISOString() };
}

export const stages = {
  needs_supplement: "待補正", ready: "待評估", review: "待異人核決", approved: "已核准，待處置",
  processing: "處置回執待查", reply_ready: "待安全回覆", reply_pending: "回覆回執待查",
  returned: "回覆退回，須修正重核", responded: "安全回覆已送達",
};
// DEV-4 command receipts are summaries, never evidence of later work. A
// replay may be older than GET, so checking only the two versions is insufficient.
const receiptStatuses: Record<Action, readonly (keyof typeof stages)[]> = {
  receive: ["needs_supplement", "ready"], refresh: ["needs_supplement", "ready"],
  assess: ["review"], approve: ["approved", "reply_ready"], process: ["processing", "reply_ready"],
  reply: ["reply_pending"], lookup: ["processing", "reply_ready", "reply_pending", "returned", "responded"],
};
export const kinds = { access: "查詢", correct: "更正", stop_use: "停止利用", delete: "刪除" };
export const missingLabels = { identity: "本人驗證", scope: "請求範圍", secure_channel: "安全通路" };
export const operations = {
  prepare_access: "準備查詢資料", append_version: "建立更正版", stop_use: "停止利用",
  deletion_preview: "刪除試算", reassess_services: "重評服務", check_copy: "查核外部副本", secure_reply: "安全回覆",
};
export const results = {
  pending: "處理中", unknown: "結果未知", failed: "失敗", confirmed: "已確認",
  sent: "已寄送，尚未送達", delivered: "已送達", returned: "退回",
};
export const categories = {
  contact: "聯絡資料", profile: "基本資料", consent: "授權", contract: "契約",
  advice: "建議依據", financial: "財務", restricted: "受限資料",
};
export const reasons = {
  limited: "限縮處理", preservation_required: "須保存證據", schedule_pending: "銷毀時程待核定", permitted: "可處理",
};
export const origins = { legendflow: "會員網站", service_case: "客服原案" };
export const purposes = { service: "服務", marketing: "行銷", evidence: "證據" };
export const retention = { clear: "無保留限制", retain: "須保存", hold: "保全中" };
type Decision = {
  category: keyof typeof categories; purpose: keyof typeof purposes; retention: keyof typeof retention;
  action: "retain" | "prepare_access" | "append_version" | "stop_use" | "deletion_preview";
  reason: keyof typeof reasons; basis_id: string; version_id: string; copy_ids: string[];
};
type Operation = {
  operation_id: string; target: Target; kind: keyof typeof operations; status: keyof typeof results;
  category: Decision["category"] | null; copy_id: string | null; version_id: string | null;
  observations: { checked_at: string; observed_at?: string; evidence_id?: string | null;
    new_version_id?: string; status: keyof typeof results }[];
};
export type PrivacyView = {
  request_id: string; version: number; status: keyof typeof stages; received_at: string; kind: keyof typeof kinds;
  missing: (keyof typeof missingLabels)[]; target: Target | null; approval: (Target & { actor_id: string; at: string }) | null;
  evidence: { identity_evidence: string; scope_evidence: string; channel_id: string;
    reply_sha256: string; correction_sha256: string | null } | null;
  decisions: Decision[]; operations: Operation[];
  // Optional permission projection from the server. DEV-5 alone is read-only after intake.
  allowed_actions?: Action[];
};

export type PrivacyRow = Pick<PrivacyView, "request_id" | "version" | "kind" | "received_at" | "missing"> & {
  origin: keyof typeof origins; status: PrivacyView["status"] | "new"; allowed_actions: Action[];
};

const timestamp = (v: string) => typeof v === "string" && v.endsWith("Z") && Number.isFinite(Date.parse(v));
const known = (labels: object, code: unknown) => typeof code === "string" && Object.hasOwn(labels, code);
const digest = (v: unknown) => typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
const target = (v: Target | null): v is Target => !!v && Number.isSafeInteger(v.revision) && v.revision > 0 && digest(v.digest);
const sameTarget = (a: Target, b: Target) => a.revision === b.revision && a.digest === b.digest;
const validDecision = (item: Decision) => item && known(categories, item.category)
  && known(purposes, item.purpose) && known(reasons, item.reason) && known(retention, item.retention)
  && ["retain", "prepare_access", "append_version", "stop_use", "deletion_preview"].includes(item.action)
  && isRequestId(item.basis_id) && isRequestId(item.version_id)
  && Array.isArray(item.copy_ids) && item.copy_ids.every(isRequestId);

function validOperation(op: Operation) {
  if (!op || !isRequestId(op.operation_id) || !target(op.target) || !known(operations, op.kind)
    || !Array.isArray(op.observations)) return false;
  const reply = op.kind === "secure_reply";
  if (reply ? op.category !== null || op.version_id !== null : !known(categories, op.category) || !isRequestId(op.version_id)) return false;
  if (op.kind === "check_copy" ? !isRequestId(op.copy_id) : op.copy_id !== null) return false;
  const evidenced = reply ? ["sent", "delivered", "returned"] : ["confirmed", "failed"];
  return op.status === (op.observations.at(-1)?.status ?? "pending")
    && op.observations.every(o => o && timestamp(o.checked_at)
      && (!o.observed_at || timestamp(o.observed_at)) && (!o.evidence_id || isRequestId(o.evidence_id))
      && (o.new_version_id === undefined || isRequestId(o.new_version_id))
      && (["unknown", "pending"].includes(o.status)
        || (evidenced.includes(o.status) && !!o.observed_at && isRequestId(o.evidence_id)))
      && (op.kind !== "append_version" || o.status !== "confirmed"
        || (isRequestId(o.new_version_id) && o.new_version_id !== op.version_id)));
}

function validView(v: PrivacyView) {
  if (!timestamp(v.received_at) || !known(kinds, v.kind)
    || !Array.isArray(v.missing) || !v.missing.every(m => known(missingLabels, m))
    || !Array.isArray(v.decisions) || !v.decisions.every(validDecision)
    || new Set(v.decisions.map(item => item.category)).size !== v.decisions.length
    || !Array.isArray(v.operations) || !v.operations.every(validOperation)
    || new Set(v.operations.map(op => op.operation_id)).size !== v.operations.length
    || (v.allowed_actions !== undefined && !Array.isArray(v.allowed_actions))) return false;
  const { evidence, approval } = v;
  if (v.status === "needs_supplement" || v.status === "ready") {
    return (v.status === "needs_supplement") === !!v.missing.length && v.target === null
      && evidence === null && approval === null && !v.decisions.length && !v.operations.length;
  }
  if (!target(v.target) || v.missing.length || !v.decisions.length || !evidence
    || !isRequestId(evidence.identity_evidence) || !isRequestId(evidence.scope_evidence)
    || !isRequestId(evidence.channel_id) || !digest(evidence.reply_sha256)
    || (v.kind === "correct" ? !digest(evidence.correction_sha256) : evidence.correction_sha256 !== null)) return false;
  // A returned reply can be revised without repeating the confirmed data work.
  // Unresolved data or copy operations cannot coexist with a reply.
  const unfinished = v.operations.some(op => op.kind !== "secure_reply" && op.status !== "confirmed");
  if ((v.status === "processing") !== unfinished || (v.status === "approved" && v.operations.length)) return false;
  const hasReply = ["reply_pending", "returned", "responded"].includes(v.status);
  const previous = hasReply ? v.operations.slice(0, -1) : v.operations;
  if (previous.some(op => op.kind === "secure_reply" && (op.status !== "returned" || op.target.revision >= v.target!.revision))) return false;
  if (v.status === "review") return approval === null;
  if (!target(approval) || !sameTarget(approval, v.target) || !timestamp(approval.at) || !isRequestId(approval.actor_id)) return false;
  if (hasReply) {
    const reply = v.operations.at(-1);
    return reply?.kind === "secure_reply" && sameTarget(reply.target, v.target)
      && (v.status === "responded" ? reply.status === "delivered"
        : v.status === "returned" ? reply.status === "returned" : ["pending", "unknown", "sent"].includes(reply.status));
  }
  return true;
}

async function read<T extends Pick<PrivacyView, "request_id" | "status" | "version">>(response: Response, id: string): Promise<T> {
  if (!response.ok) {
    const problem = await response.json().catch(() => null);
    const ref = response.headers.get("X-Correlation-Id") ?? problem?.correlation_id;
    throw new RecoveryProblem(response.status, String(problem?.code ?? problem?.title ?? ""), isRequestId(ref) ? ref : undefined);
  }
  const value = await response.json() as T;
  if (response.status !== 200 || value?.request_id !== id || !Number.isSafeInteger(value.version) || value.version < 1
    || response.headers.get("ETag") !== '"' + value.version + '"' || !known(stages, value.status)) {
    throw new Error("INVALID_PRIVACY_RESPONSE");
  }
  return value;
}

export async function getPrivacy(fetcher: typeof fetch, id: string, signal: AbortSignal) {
  const response = await fetcher(path + id, { signal, cache: "no-store" });
  const view = await read<PrivacyView>(response, id);
  if (!validView(view)) throw new Error("INVALID_PRIVACY_VIEW");
  return view;
}

export async function sendPrivacy(fetcher: typeof fetch, original: Command, signal: AbortSignal) {
  const { id, version, key, action, body } = original;
  const response = await fetcher(path + id + "/actions", {
    method: "POST", signal, headers: {
      "Content-Type": "application/json", "If-Match": '"' + version + '"', "Idempotency-Key": key,
    }, body,
  });
  const receipt = await read<Pick<PrivacyView, "request_id" | "status" | "version"> & { action: Action }>(response, id);
  const replay = response.headers.get("Idempotency-Replayed");
  if (receipt.action !== action || receipt.version !== version + 1 || !receiptStatuses[action].includes(receipt.status)
    || (replay !== "true" && replay !== "false")) {
    throw new Error("INVALID_PRIVACY_RECEIPT");
  }
  return { ...receipt, replayed: replay === "true" };
}
