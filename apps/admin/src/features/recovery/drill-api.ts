// UC-21-G. Batches, targets and results come from the server; this page sends decisions only.
import { idempotencyKey } from "../../shell/runtime";
import { RecoveryProblem } from "./api";
import { readInbox } from "./CaseQueue";

const path = "recovery-drills";
export const stages = {
  review: "待異人核定", returned: "退回補正", approved: "已核定，待隔離執行",
  verifying: "還原完成，待獨立驗證", failed: "演練未通過", verified: "本範圍已驗證可恢復",
};
export const returnReasons = {
  scope_unclear: "範圍或目的不清", isolation_unconfirmed: "隔離或外部封鎖未確認", point_unsuitable: "復原點不適用",
  plan_changed: "送核後批次或復原目標已變更",
};
export const planChanges = {
  point: "備份批次已變更或不在核定清單", targets: "復原目標已變更",
};
export const targetResults = {
  target_not_approved: "目標未核定，不判定達標", not_measured: "尚無可比較的實測",
  met: "符合核定目標", missed: "未達核定目標，列入改善",
};
export const checks: Record<string, string> = {
  batch_integrity: "備份批次完整性", record_counts: "各模組資料筆數", research_versions: "研究版本",
  signature_evidence: "簽署證據", entitlements: "權益狀態", deliveries: "交付狀態", payments_paid: "已收款總額",
  refunds: "退款狀態", journal_balance: "分錄借貸差額", approved_batch: "與核定批次相符", no_external_effect: "沒有新增外部動作",
};
export type Action = "request" | "approve" | "return" | "run" | "verify";
export type Point = { point_id: string; label: string; datasets: string[]; batch_sha256: string; taken_at: string };
export type Attempt = {
  attempt: number; point: Point; digest: string; requested_by: string; requested_at: string;
  targets: { policy_version: string; recovery_time_seconds: number; recovery_point_seconds: number } | null;
  returned: { actor_id: string; at: string; reason: keyof typeof returnReasons } | null;
  approval: { actor_id: string; at: string } | null; run_by: string | null;
  report: {
    started_at: string; finished_at: string; recovery_ms: number; loss_window_seconds: number; batch_sha256: string;
    checks: { code: string; passed: boolean; expected: string; actual: string }[];
    blocked_actions: number; external_effects: number; passed: boolean;
  } | null;
  verification: { actor_id: string; at: string; accepted: boolean } | null;
  target_result: keyof typeof targetResults;
};
export type Drill = {
  drill_id: string; version: number; status: keyof typeof stages; attempts: Attempt[]; allowed_actions: Action[];
  plan_change: keyof typeof planChanges | null;
};
export type Board = { items: Drill[]; points: Point[]; targets: Attempt["targets"]; allowed_actions: Action[] };
export type Input = { action: "request"; point_id: string } | { action: "approve"; attempt: number; digest: string }
  | { action: "return"; attempt: number; digest: string; reason: keyof typeof returnReasons }
  | { action: "run" } | { action: "verify"; accepted: boolean };
export type Command = Readonly<{ id: string; version: number; action: Action; body: string; key: string; sent: string }>;

const known = (labels: object, code: unknown) => typeof code === "string" && Object.hasOwn(labels, code);

function validDrill(drill: Drill) {
  const last = drill?.attempts?.at(-1);
  if (!last || !Number.isSafeInteger(drill.version) || drill.version < 1 || !known(stages, drill.status)
    || (drill.plan_change !== null && !known(planChanges, drill.plan_change))
    || !Array.isArray(drill.allowed_actions) || !drill.attempts.every((row, i) => row.attempt === i + 1
      && known(targetResults, row.target_result) && !!row.point?.point_id)) return false;
  // Never show a scope as recoverable without its own passed report, no external effect and a separate verifier.
  return drill.status !== "verified" || (last.report?.passed === true && last.report.external_effects === 0
    && last.report.checks.every(item => item.passed) && last.verification?.accepted === true
    && ![last.requested_by, last.run_by, last.approval?.actor_id].includes(last.verification.actor_id));
}

export async function getBoard(fetcher: typeof fetch, signal: AbortSignal) {
  const board = await readInbox<Board>(fetcher, path, signal);
  if (!Array.isArray(board.points) || !Array.isArray(board.allowed_actions) || !board.items.every(validDrill)) {
    throw new Error("INVALID_DRILL_BOARD");
  }
  return board;
}

export function command(id: string, version: number, input: Input): Command {
  return { id, version, action: input.action, body: JSON.stringify(input), key: idempotencyKey("drill-" + input.action),
    sent: new Date().toISOString() };
}

export async function sendDrill(fetcher: typeof fetch, original: Command, signal: AbortSignal) {
  const response = await fetcher(`/api/v1/operations/${path}/${original.id}/actions`, {
    method: "POST", signal, cache: "no-store", body: original.body,
    headers: { "Content-Type": "application/json", "If-Match": `"${original.version}"`, "Idempotency-Key": original.key },
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new RecoveryProblem(response.status, String(body?.code ?? ""), response.headers.get("X-Correlation-Id") ?? undefined);
  }
  if (response.status !== 200 || body?.drill_id !== original.id || body.action !== original.action
    || body.version !== original.version + 1 || !known(stages, body.status)) throw new Error("INVALID_DRILL_RECEIPT");
  return body as { version: number; status: keyof typeof stages };
}
