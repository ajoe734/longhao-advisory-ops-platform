// UC-21-D, DEV-10 proposal. All requests use App's identity-bound fetcher.
import { idempotencyKey } from "../../shell/runtime";
import { RecoveryProblem } from "./api";

const path = "/api/v1/operations/security-incidents/";
export const approvals = { pending: "待核定", stale: "核定失效，須重新評估", approved: "核定有效" };
export const deadlines = { pending_approval: "期限待核定", specified: "依原案核定期限", not_required: "核定免通知" };
export const repairs = { unverified: "待驗證", passed: "驗證通過", failed: "驗證失敗，退回修補" };
export const notifications = {
  pending_approval: "待核定", not_required: "核定免通知", unknown: "通知未知，待查原回執",
  pending: "處理中", sent: "已寄送，尚未送達", delivered: "已送達", failed: "通知失敗",
  returned: "通知退回，待修正", partial: "部分完成，須逐筆核對",
};
export const actions = {
  assess: "記錄影響評估", contain: "記錄圍堵證明", preserve: "記錄保全證明",
  approve: "核對原核定證明", verify: "記錄修復驗證", lookup: "查原通知回執",
};
export type Action = keyof typeof actions;
type Permission = Action | "investigation" | "notice";
export type Axes = {
  version: number; impact: "known" | "unknown"; contained: boolean; preserved: boolean;
  containment: "none" | "current" | "earlier_scope";
  approval: keyof typeof approvals; deadline: keyof typeof deadlines;
  repair: keyof typeof repairs; notification: keyof typeof notifications; complete: boolean;
};
export type Incident = Axes & {
  // DEV-10 does not supply this projection yet. Never infer grants from roles.
  allowed_actions?: Permission[];
};

export type IncidentRow = Incident & { incident_id: string; origin: keyof typeof origins; severity: string; detected_at: string };

export function isId(value: unknown): value is string {
  return typeof value === "string" && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(value);
}
function route(id: string) {
  if (!isId(id)) throw new Error("INVALID_INCIDENT_ID");
  return path + id;
}

async function read<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const reference = response.headers.get("X-Correlation-Id") ?? body?.correlation_id;
    throw new RecoveryProblem(response.status, body?.title ?? body?.code ?? "", isId(reference) ? reference : undefined);
  }
  if (response.status !== 200) throw new Error("INVALID_INCIDENT_RESPONSE");
  return response.json();
}

const axisKeys = ["version", "impact", "contained", "containment", "preserved", "approval", "deadline", "repair", "notification", "complete"] as const;
const named = (codes: object, value: string) => typeof value === "string" && Object.hasOwn(codes, value);
function validAxes(view: Axes, response: Response) {
  const { version, impact, contained, preserved, approval, deadline, repair, notification, complete } = view;
  if (!Number.isSafeInteger(version) || version < 0 || response.headers.get("ETag") !== '"' + version + '"'
    || !["none", "current", "earlier_scope"].includes(view.containment) || contained !== (view.containment === "current")
    || (impact !== "known" && impact !== "unknown") || typeof contained !== "boolean" || typeof preserved !== "boolean"
    || !named(approvals, approval) || !named(deadlines, deadline) || !named(repairs, repair)
    || !named(notifications, notification)) return false;
  // Reject contradictory projections. Only the server supplies the actual disposition.
  if (approval !== "approved") return complete === false && deadline === "pending_approval"
    && repair === "unverified" && notification === "pending_approval"
    && (version > 0 || (impact === "unknown" && !contained && !preserved && approval === "pending"));
  return version > 0 && impact === "known" && contained && preserved && deadline !== "pending_approval"
    && notification !== "pending_approval" && (deadline === "not_required") === (notification === "not_required")
    && complete === (repair === "passed" && (notification === "delivered" || notification === "not_required"));
}

export async function getIncident(fetcher: typeof fetch, id: string, signal: AbortSignal) {
  const response = await fetcher(route(id), { cache: "no-store", signal });
  const view = await read<Incident>(response);
  if (!validAxes(view, response) || Object.keys(view).some(k => k !== "allowed_actions" && !axisKeys.some(axis => axis === k))) {
    throw new Error("INVALID_INCIDENT_VIEW");
  }
  const grants = view.allowed_actions;
  if (!Array.isArray(grants) || !grants.every(k => k === "investigation" || k === "notice" || named(actions, k))) {
    delete view.allowed_actions;
  }
  return view;
}

export const dimensions = { systems: "系統", data_classes: "資料類別", groups: "人群" };
export const origins = { monitor: "監控", staff: "員工通報", vendor: "供應商通報" };
type Material = {
  tenant_id: string; incident_id: string; revision: number; synthetic: true; owner_id: string;
  origin: keyof typeof origins; detected_at: string; severity: string; investigation_id: string;
  systems: string[]; data_classes: string[]; groups: string[]; unresolved: (keyof typeof dimensions)[];
  policy_version: string | null; repair_sha256: string | null;
  notices: { operation_id: string; audience_id: string; content_sha256: string; due_at: string | null }[] | null;
};
const outcomes: Record<Action, Record<string, string>> = {
  assess: {}, contain: { contained: "已圍堵" }, preserve: { preserved: "已保全" }, approve: { approved: "已核定" },
  verify: { passed: repairs.passed, failed: repairs.failed },
  lookup: {
    pending: notifications.pending, unknown: notifications.unknown, sent: notifications.sent,
    failed: notifications.failed, returned: notifications.returned, delivered: notifications.delivered,
  },
};
type Entry = {
  action: Action; at: string; version: number; outcome?: string; operation_id?: string;
  actor_id: string; correlation_id: string; observed_at?: string; evidence_id?: string;
};
export function outcomeLabel(item: Entry) {
  return item.outcome && outcomes[item.action][item.outcome];
}
export type Investigation = {
  material: Material; digest: string;
  revisions: { material: Material; digest: string; maker: string; history: Entry[] }[];
};

const hash = (v: string) => typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
const code = (v: string) => typeof v === "string" && !!v.trim();
const timestamp = (v: string) => typeof v === "string" && /(?:Z|[+-]\d\d:\d\d)$/.test(v) && Number.isFinite(Date.parse(v));
const codes = (list: string[]) => Array.isArray(list) && list.every(code) && new Set(list).size === list.length;

function validMaterial(m: Material, id: string, tenant: string) {
  return m.synthetic === true && m.incident_id === id && m.tenant_id === tenant && isId(tenant)
    && isId(m.owner_id) && isId(m.investigation_id) && Number.isSafeInteger(m.revision) && m.revision > 0
    && named(origins, m.origin) && timestamp(m.detected_at) && code(m.severity)
    && [m.systems, m.data_classes, m.groups, m.unresolved].every(codes) && m.unresolved.every(k => named(dimensions, k))
    && (m.policy_version === null || code(m.policy_version)) && (m.repair_sha256 === null || hash(m.repair_sha256))
    && (m.notices === null || (Array.isArray(m.notices) && m.notices.every(n => isId(n.operation_id)
      && isId(n.audience_id) && hash(n.content_sha256) && (n.due_at === null || timestamp(n.due_at)))
      && new Set(m.notices.map(n => n.operation_id)).size === m.notices.length));
}

function validHistory({ material, revisions }: Investigation, id: string, version: number) {
  let sequence = 0, revision = 0;
  if (!Array.isArray(revisions)) return false;
  for (const r of revisions) {
    if (!validMaterial(r.material, id, material.tenant_id) || r.material.revision <= revision
      || !isId(r.maker) || !hash(r.digest) || !Array.isArray(r.history) || r.history[0]?.action !== "assess") return false;
    revision = r.material.revision;
    for (const item of r.history) {
      if (item.version !== ++sequence || !named(actions, item.action) || !isId(item.actor_id)
        || !isId(item.correlation_id) || !timestamp(item.at)
        || (item.observed_at !== undefined && !timestamp(item.observed_at))
        || (item.evidence_id !== undefined && !isId(item.evidence_id))
        || (item.action === "assess" ? item.outcome !== undefined
          : !item.outcome || !named(outcomes[item.action], item.outcome))
        || (item.action === "lookup" ? !r.material.notices?.some(n => n.operation_id === item.operation_id)
          : item.operation_id !== undefined)) return false;
    }
  }
  return sequence === version;
}

export async function investigate(fetcher: typeof fetch, id: string, view: Incident, signal: AbortSignal) {
  if (!view.allowed_actions?.includes("investigation")) throw new Error("UNAVAILABLE_INVESTIGATION");
  const response = await fetcher(route(id) + "/investigation", { cache: "no-store", signal });
  const data = await read<Axes & Investigation>(response);
  if (!validAxes(data, response) || !hash(data.digest) || !validMaterial(data.material, id, data.material.tenant_id)
    || !validHistory(data, id, data.version)) throw new Error("INVALID_INVESTIGATION");
  // Authorization or approval can change while the aggregate version stays the same.
  if (axisKeys.some(k => view[k] !== data[k])) throw new RecoveryProblem(412, "INCIDENT_MATERIAL_CHANGED");
  return { material: data.material, digest: data.digest, revisions: data.revisions };
}

export async function getNotice(fetcher: typeof fetch, id: string, view: Incident, operation: string, signal: AbortSignal) {
  if (!isId(operation) || !view.allowed_actions?.includes("notice") || view.approval !== "approved"
    || view.deadline !== "specified") throw new Error("UNAVAILABLE_NOTICE");
  const response = await fetcher(route(id) + "/notices/" + operation, { cache: "no-store", signal });
  const data = await read<{ content_sha256: string }>(response);
  if (!hash(data.content_sha256) || Object.keys(data).length !== 1) throw new Error("INVALID_NOTICE");
  return data.content_sha256;
}

export type Command = Readonly<{
  id: string; action: Action; version: number; key: string; body: string; sent: string;
}>;
export function command(id: string, view: Incident, action: Action, detail?: Investigation, operation?: string): Command {
  if (!isId(id) || !view.allowed_actions?.includes(action)) throw new Error("UNAVAILABLE_ACTION");
  if ((action === "assess" || action === "approve") && (!detail || detail.material.incident_id !== id || !hash(detail.digest))) {
    throw new Error("INVALID_INCIDENT_TARGET");
  }
  if (action === "lookup" && !isId(operation)) throw new Error("INVALID_INCIDENT_TARGET");
  const input = action === "assess" || action === "approve" ? { action, digest: detail?.digest }
    : action === "lookup" ? { action, operation_id: operation } : { action };
  return { id, version: view.version, action, key: idempotencyKey("incident-" + action),
    body: JSON.stringify(input), sent: new Date().toISOString() };
}

export async function sendIncident(fetcher: typeof fetch, original: Command, signal: AbortSignal) {
  const { id, version, body, key, action } = original;
  const response = await fetcher(route(id) + "/actions", {
    method: "POST", signal, body, cache: "no-store",
    headers: { "If-Match": '"' + version + '"', "Idempotency-Key": key, "Content-Type": "application/json" },
  });
  const receipt = await read<{ incident_id: string; action: Action; version: number }>(response);
  const replay = response.headers.get("Idempotency-Replayed");
  if (receipt.incident_id !== id || receipt.action !== action || receipt.version !== version + 1
    || !Number.isSafeInteger(receipt.version) || Object.keys(receipt).length !== 3
    || response.headers.get("ETag") !== '"' + receipt.version + '"' || (replay !== "true" && replay !== "false")) {
    throw new Error("INVALID_INCIDENT_RECEIPT");
  }
  return { version: receipt.version, replayed: replay === "true" };
}
