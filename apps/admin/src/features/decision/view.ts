import { useEffect, useState } from "react";
import { DecisionProblem } from "./api";
import type {
  AddedClass, AnomalyClass, CaseState, CorrectionField, DecisionCase, Direction, EvidenceField, InboxAction, NextStep, Portfolio, SourceStatus,
} from "./api";

// The legacy M05 detail route reserves this subpath for the Inbox. Candidate IDs are UUIDs.
export const INBOX_PATH = "/research/candidates/decision-inbox";
export const inboxLink = (id?: string) => `#${INBOX_PATH}${id ? `?case=${encodeURIComponent(id)}` : ""}`;

export const actionLabels: Record<InboxAction, string> = {
  take: "接手並檢視研究", request_evidence: "要求來源補齊", return_to_source: "退回來源",
  reopen: "重新驗證並接案", retain_original: "維持原版",
  assign_research: "指派研究覆核",
  link_research: "關聯正式研究並交覆核", supplement: "建立補研工作",
  query_source: "查詢原事件", adopt_version: "接受經核驗新版", decline: "不採用並結案",
  set_deadline: "核定本案處理期限", classify_anomaly: "補充異常分類",
};
// Only the system finds a content conflict, by comparing digests. A person adds one of the other three.
export const addedClassLabels: Record<AddedClass, string> = {
  missing_field: "缺欄或缺件", time_reversed: "時間倒置", entity_mismatch: "法人或來源身分不符",
};
export const anomalyLabels: Record<AnomalyClass, string> = { ...addedClassLabels, content_conflict: "同編號異內容" };
export const nextStepLabels: Record<NextStep, string> = {
  take: "分析師接手並檢視研究", select_research: "比對可用研究，引用或補研", await_source: "等待來源補齊",
  query_source: "查詢原事件", resolve_conflict: "研究主管處置來源衝突", assign_research: "研究主管指派分析師",
  continue_research: "分析師檢視研究", closed: "已結案，不再派工",
};
export const evidenceFieldLabels: Record<EvidenceField, string> = {
  evidence: "來源附件", rationale: "決策理由", assumptions: "關鍵假設", risks: "風險說明",
  data_at: "資料時點", decided_at: "決策時點", executed_at: "模型執行時點", research_at: "來源研究時點",
  before: "變動前持倉", after: "變動後持倉", portfolio: "來源身分",
};
export const correctionFieldLabels: Record<CorrectionField, string> = {
  ...evidenceFieldLabels, schema_version: "格式版本", instrument: "標的", decision_type: "決策方向",
};
export const sourceReasonLabels: Record<string, string> = {
  DECISION_SOURCE_SCOPE: "來源尚未上架或投資公司不符",
  DECISION_MEMBER_BINDING_MISSING: "查無權威會員投組",
  DECISION_MEMBER_BINDING_MISMATCH: "會員／Agent 歸屬不符",
  DECISION_MEMBER_BINDING_INACTIVE: "授權或權益已失效",
  DECISION_MEMBER_BINDING_EXPIRED: "會員來源已過期",
  DECISION_MEMBER_BINDING_CHANGED: "會員授權、Profile 或權益版本已變更",
  DECISION_SOURCE_EXPIRED: "決策來源已過期",
  DECISION_SOURCE_WITHDRAWN: "決策來源已撤銷",
  DECISION_SOURCE_QUERY_UNKNOWN: "來源查詢未完成，結果未知",
  DECISION_SOURCE_RESPONSE_INVALID: "來源回執無法核對，結果未知",
  DECISION_RATIONALE_REQUIRED: "缺少決策理由",
  DECISION_EVIDENCE_INVALID: "來源附件缺漏、重複或無法核對",
  DECISION_TIME_ORDER: "資料、決策、成交或研究時點順序矛盾",
  DECISION_DIRECTION_MISMATCH: "決策方向與持倉變化矛盾",
  DECISION_HOLDINGS_INVALID: "持倉標的重複或權重超出範圍",
  DECISION_SCHEMA_INVALID: "缺少必填內容",
};
/** The source did not answer. This is never the same as "does not exist". */
export const isUnanswered = (code: string | undefined) =>
  code === "DECISION_SOURCE_QUERY_UNKNOWN" || code === "DECISION_SOURCE_RESPONSE_INVALID";
export const sourceStateLabels: Record<SourceStatus["source"]["state"], string> = {
  current: "來源有效", expired: "來源已過期", withdrawn: "來源已撤銷", changed: "來源綁定已變更", unknown: "查詢未完成，結果未知",
};
// BIZ-RES-01 is pending. No limit is derived until the research supervisor sets one.
export const dueText = (due: string | null | undefined) => due ? timeText(due) : "依核定時限（待核定）";
export const stateLabels: Record<CaseState, string> = {
  received: "待接案", opened: "待選研究", needs_evidence: "待補證據", returned: "已退回來源", handed_off: "已交研究",
  declined: "不採用，已結案", source_expired: "來源已過期", source_withdrawn: "來源已撤銷",
};
export const directionLabels: Record<Direction, string> = {
  entry: "新增", increase: "增持", decrease: "減持", exit: "退出", rebalance: "配置變動",
};
export const roleLabels: Record<DecisionCase["timeline"][number]["actor_role"], string> = {
  pantheon_adapter: "Pantheon 接收端", analyst: "分析師", research_supervisor: "研究主管",
};
export const kindLabel = (kind: Portfolio["kind"]) => kind === "model" ? "模型組合" : "會員專屬";
export const timeText = (value: string | null) => value ? new Intl.DateTimeFormat("zh-TW", {
  timeZone: "Asia/Taipei", dateStyle: "medium", timeStyle: "medium",
}).format(new Date(value)) : "未提供";

export type Result<T> = { kind: "loading" } | { kind: "ready"; value: T; at: string } | { kind: "error"; error: unknown };

export function useDecisionQuery<T>(load: (signal: AbortSignal) => Promise<T>): Result<T> {
  const [current, setCurrent] = useState<{ load: typeof load; result: Result<T> } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).then(
      (value) => { if (!controller.signal.aborted) setCurrent({ load, result: { kind: "ready", value, at: new Date().toISOString() } }); },
      (error: unknown) => { if (!controller.signal.aborted) setCurrent({ load, result: { kind: "error", error } }); },
    );
    return () => controller.abort();
  }, [load]);
  return current?.load === load ? current.result : { kind: "loading" };
}

export const isDenied = (error: unknown) => error instanceof DecisionProblem && [401, 403].includes(error.status);
export const errorReference = (error: unknown) => error instanceof DecisionProblem
  ? error.problem.correlation_id ?? error.problem.code : "連線中斷，沒有伺服器回執";

export function errorText(error: unknown): string {
  if (error instanceof DecisionProblem) {
    if (error.status === 401 || error.status === 403) {
      return error.problem.detail || "目前身分沒有研究案件權限。";
    }
    return [error.problem.detail || error.problem.code, error.problem.correlation_id].filter(Boolean).join(" · ");
  }
  return "無法連線，請重新載入或重送原操作。";
}
