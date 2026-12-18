// UC-21-D, DEV-10 proposal. All requests use App's identity-bound fetcher.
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
  approval: keyof typeof approvals; deadline: keyof typeof deadlines;
  repair: keyof typeof repairs; notification: keyof typeof notifications; complete: boolean;
};
export type Incident = Axes & {
  // DEV-10 does not supply this projection yet. Never infer grants from roles.
  allowed_actions?: Permission[];
};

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

const axisKeys = ["version", "impact", "contained", "preserved", "approval", "deadline", "repair", "notification", "complete"] as const;
const named = (codes: object, value: string) => typeof value === "string" && Object.hasOwn(codes, value);
function validAxes(view: Axes, response: Response) {
  const { version, impact, contained, preserved, approval, deadline, repair, notification, complete } = view;
  if (!Number.isSafeInteger(version) || version < 0 || response.headers.get("ETag") !== '"' + version + '"'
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
