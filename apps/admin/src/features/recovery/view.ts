import { useEffect, useState } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { RecoveryApi, RecoveryProblem } from "./api";
import type { CaseDetail, Command, FollowUp, Input, Kind, Plan, Reason, RootCause, State, Summary, Versioned } from "./api";

export const kindLabel: Record<Kind, string> = { signature: "分析師簽章", delivery: "訊號投遞", refund: "退款", payment: "付款", publication: "發布", legendflow_sync: "LegendFlow 同步" };
export function originalLabel(row: Summary) {
  if (row.kind === "publication") {
    if (row.domain_state.startsWith("publication.withdrawn:")) return "撤回";
    if (row.domain_state.startsWith("publication.corrected:")) return "更正";
  }
  return kindLabel[row.kind];
}

export const stateLabel: Record<State, string> = {
  waiting: "等待回執", unknown: "結果未知", failed: "已失敗", succeeded: "已成功", closed: "已關閉",
};
export const roleLabel: Record<string, string> = {
  analyst_signer: "指定簽章分析師", compliance_reviewer: "法遵審查員",
  delivery_operator: "交付作業員", delivery_supervisor: "交付主管", finance_checker: "財務覆核員", finance_operator: "財務作業員",
};
export const nextRole: Record<Kind, string> = { signature: "compliance_reviewer", delivery: "delivery_operator", refund: "finance_checker", payment: "finance_checker", publication: "compliance_reviewer", legendflow_sync: "delivery_operator" };
export const reasons: Record<Reason, string> = {
  callback_evidence_required: "待核對原始回執", provider_confirmation_required: "待供應商確認", domain_follow_up: "交業務負責人續查",
};

export const planLabel: Record<Plan, string> = {
  attach_receipt: "補回原始回執", replay_event: "重播同一事件", repair_data: "修正本地資料", manual_resolution: "人工處置",
};
export const rootCauses: Record<RootCause, string> = {
  provider_timeout: "供應商逾時", callback_lost: "回呼遺失", data_mismatch: "資料不一致",
  operator_error: "操作錯誤", undetermined: "根因未明，另案追查",
};
export const followUps: Record<FollowUp, string> = {
  none: "不需後續工作", provider_improvement: "要求供應商改善", control_fix: "修正流程或控制",
  data_repair: "補正關聯資料", investigation: "繼續追查根因",
};

const taipeiTime = new Intl.DateTimeFormat("zh-TW", {
  dateStyle: "short", timeStyle: "long", timeZone: "Asia/Taipei",
});

export function time(value: string): string {
  return taipeiTime.format(new Date(value));
}

export function duration(seconds: number): string {
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} 分 ${seconds % 60} 秒`;
  return `${Math.floor(minutes / 60)} 小時 ${minutes % 60} 分`;
}

export function sourceLink(row: Summary): string | null {
  if (row.kind === "publication" || row.kind === "legendflow_sync") return null;
  if (row.kind === "signature") return `#/report-versions/${row.related_id}/sign`;
  if (row.kind === "refund") return `#/finance/refunds/${row.id}`;
  if (row.kind === "payment") return "#/finance/reconciliation";
  return "#/deliveries";
}

type Data<T> = { kind: "loading" } | { kind: "ready"; value: T } | { kind: "error"; error: unknown };
export function useRecoveryData<T>(load: (signal: AbortSignal) => Promise<T>): Data<T> {
  const [data, setData] = useState<{ load: typeof load; result: Data<T> } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).then(
      (value) => { if (!controller.signal.aborted) setData({ load, result: { kind: "ready", value } }); },
      (error: unknown) => { if (!controller.signal.aborted) setData({ load, result: { kind: "error", error } }); },
    );
    return () => controller.abort();
  }, [load]);
  return data?.load === load ? data.result : { kind: "loading" };
}

export function errorText(error: unknown): string {
  if (error instanceof RecoveryProblem) {
    if (error.status === 401) return "登入已失效，請重新登入。";
    if (error.status === 403) return "此身分沒有原業務的恢復權限。";
    if (error.status === 404) return "找不到原業務物件，或合成恢復工作區尚未啟用。";
    return [error.message, error.correlation].filter(Boolean).join(" · ");
  }
  return "服務暫時無法連線。";
}

export function accessLost(error: unknown): error is RecoveryProblem {
  return error instanceof RecoveryProblem && [401, 403, 404].includes(error.status);
}

export function rowId(row: Pick<Summary, "kind" | "id">) {
  return `recovery-${row.kind}-${row.id}`;
}

export function describe(row: Summary) {
  const lookup = row.last_lookup;
  const actions = row.allowed_actions.map(action => action === "handoff" ? "人工核對" : "查詢原始結果");
  return [
    stateLabel[row.state], row.domain_state,
    `原回執 ${row.last_receipt ? row.last_receipt.state + " · " + row.last_receipt.ref : "未取得"}`,
    `查詢觀察 ${!lookup ? "尚未查詢" : lookup.unavailable ? "無法查詢" : stateLabel[lookup.state]}`,
    ...(lookup ? [time(lookup.at), lookup.correlation_id] : []),
    `交接 ${row.responsible_role ? roleLabel[row.responsible_role] : "未交接"}`,
    `可操作 ${actions.join("、") || "無"}`,
  ].join(" · ");
}

type Draft = { input: Input; draft: Reason | "" };
export type Attempt = Draft & {
  kind: "pending" | "unknown" | "changed";
  command: Command; sent: string; checkFailed?: boolean;
  version: number; viewed: string; relatedId: string;
};
type Outcome = { kind: "saved"; message: string } | { kind: "denied"; error: RecoveryProblem }
  | { kind: "failed"; message: string } | Attempt;

// App memoizes authorizedFetch per identity. Keep the command in that session,
// independently of the selected row, route, detail load or rendered version.
const sessions = new WeakMap<typeof fetch, RecoverySession>();
let nextSession = 0;
export function sessionFor(fetcher: typeof fetch) {
  let session = sessions.get(fetcher);
  if (!session) {
    session = new RecoverySession(new RecoveryApi(fetcher));
    sessions.set(fetcher, session);
  }
  return session;
}

export function canCheckReceipt(original: Attempt, current: Versioned) {
  // The store checks the scoped receipt before CAS. Only a strictly newer
  // version guarantees this exact old request cannot execute a fresh action.
  return original.kind === "unknown" && !!current.etag && current.value.version > original.version
    && original.relatedId === current.value.related_id && rowId(original.command) === rowId(current.value)
    && current.value.allowed_actions.includes("query_original");
}

function matchesReceipt(input: Input, result: CaseDetail, current: CaseDetail) {
  const event = result.timeline.at(-1);
  return !!event?.id && !!event.correlation_id && !!event.actor_id && event.action === input.action
    && event.reason === (input.action === "handoff" ? input.reason : null)
    && (input.action === "handoff" ? event.assigned_role === result.responsible_role
      : event.correlation_id === result.last_lookup?.correlation_id)
    && current.timeline.some(item => item.id === event.id && item.correlation_id === event.correlation_id
      && item.actor_id === event.actor_id && item.action === event.action && item.reason === event.reason);
}

export class RecoverySession {
  readonly id = ++nextSession;
  readonly drafts = new Map<string, { kind: Kind; version: number; relatedId: string; reason: Reason }>();
  readonly attempts = new Map<string, Attempt>();
  detail?: { id: string; receive: (outcome: Outcome) => void };
  refresh?: () => void;

  constructor(readonly api: RecoveryApi) {}

  edit(current: Versioned, reason: Reason | "") {
    const { value, etag } = current;
    const id = rowId(value);
    if (reason && etag && value.allowed_actions.includes("handoff") && !this.attempts.has(id)) {
      this.drafts.set(id, { kind: value.kind, version: value.version, relatedId: value.related_id, reason });
    } else this.drafts.delete(id);
  }

  matchesDraft(value: Summary) {
    const draft = this.drafts.get(rowId(value));
    return draft && draft.version === value.version && draft.relatedId === value.related_id
      && value.allowed_actions.includes("handoff");
  }

  async send(current: Versioned, request: Draft | Attempt) {
    const { value, etag } = current;
    const { input, draft } = request;
    const original = "command" in request ? request : undefined;
    const id = rowId(value);
    if (!etag || this.detail?.id !== id || this.attempts.get(id) !== original) return;
    if (original ? !canCheckReceipt(original, current) : !value.allowed_actions.includes(input.action)) return;
    const pending: Attempt = original ? { ...original, kind: "pending" } : {
      kind: "pending", input, draft, sent: time(new Date().toISOString()),
      version: value.version, viewed: describe(value), relatedId: value.related_id,
      command: {
        kind: value.kind, id: value.id, etag, body: JSON.stringify(input),
        key: idempotencyKey(input.action === "handoff" ? "recovery-handoff" : "lookup-original"),
      },
    };
    // Acquire before focus changes, React updates, or the first await.
    this.drafts.delete(id);
    this.attempts.set(id, pending);
    this.detail.receive(pending);
    let outcome: Outcome;
    try {
      const { value: result, replayed } = await this.api.act(pending.command);
      if (result.related_id !== pending.relatedId
        || (original && (!replayed || !matchesReceipt(input, result, value)))) {
        throw new Error("RECOVERY_RECEIPT_UNCONFIRMED");
      }
      if (input.action === "handoff") {
        if (!result.responsible_role || result.responsible_role !== nextRole[value.kind]) {
          throw new Error("RECOVERY_HANDOFF_UNCONFIRMED");
        }
        outcome = { kind: "saved", message: `已記錄交接給${roleLabel[result.responsible_role]}。` };
      } else {
        if (!result.last_lookup?.correlation_id
          || (!original && result.last_lookup.correlation_id === value.last_lookup?.correlation_id)) {
          throw new Error("RECOVERY_LOOKUP_UNCONFIRMED");
        }
        outcome = { kind: "saved", message: "已查詢原筆，請核對供應商觀察與原業務狀態。" };
      }
    } catch (failure) {
      if (accessLost(failure)) outcome = { kind: "denied", error: failure };
      else if (failure instanceof RecoveryProblem && failure.status === 412) outcome = { ...pending, kind: "changed" };
      else if (!original && failure instanceof RecoveryProblem && [400, 409, 422, 428, 429].includes(failure.status)) {
        outcome = { kind: "failed", message: errorText(failure) };
      } else outcome = { ...pending, kind: "unknown", checkFailed: !!original };
    }
    // A denial during a reload invalidates even an outstanding POST.
    if (this.attempts.get(id) !== pending) return;
    if (outcome.kind === "unknown" || outcome.kind === "changed") this.attempts.set(id, outcome);
    else this.attempts.delete(id);
    if (outcome.kind === "failed" && this.detail?.id === id) this.edit(current, draft);
    if (outcome.kind === "denied" && outcome.error.status === 401) this.drafts.clear();
    if (this.detail?.id === id) this.detail.receive(outcome);
    const sameView = !this.detail || this.detail.id === id;
    if (outcome.kind === "denied" || (sameView && (outcome.kind === "saved" || outcome.kind === "changed"))) {
      this.refresh?.();
    }
  }
}
