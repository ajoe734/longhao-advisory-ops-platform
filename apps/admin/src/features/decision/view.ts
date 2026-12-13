import { useEffect, useState } from "react";
import { DecisionProblem } from "./api";
import type { CaseState, DecisionCase, Direction, InboxAction, Portfolio } from "./api";

// The legacy M05 detail route reserves this subpath for the Inbox. Candidate IDs are UUIDs.
export const INBOX_PATH = "/research/candidates/decision-inbox";
export const inboxLink = (id?: string) => `#${INBOX_PATH}${id ? `?case=${encodeURIComponent(id)}` : ""}`;

export const actionLabels: Record<InboxAction, string> = {
  take: "接手開案", request_evidence: "要求補資料", return_to_source: "退回來源",
  reopen: "重新驗證並接案", retain_original: "核對後保留原始事件",
  assign_research: "指派研究覆核",
  link_research: "關聯正式研究並交覆核", supplement: "建立補研工作",
};
export const stateLabels: Record<CaseState, string> = {
  received: "待接案", opened: "待選研究", needs_evidence: "待補證據", returned: "已退回來源", handed_off: "已交研究",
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

type Result<T> = { kind: "loading" } | { kind: "ready"; value: T } | { kind: "error"; error: unknown };

export function useDecisionQuery<T>(load: (signal: AbortSignal) => Promise<T>): Result<T> {
  const [current, setCurrent] = useState<{ load: typeof load; result: Result<T> } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).then(
      (value) => { if (!controller.signal.aborted) setCurrent({ load, result: { kind: "ready", value } }); },
      (error: unknown) => { if (!controller.signal.aborted) setCurrent({ load, result: { kind: "error", error } }); },
    );
    return () => controller.abort();
  }, [load]);
  return current?.load === load ? current.result : { kind: "loading" };
}

export function errorText(error: unknown): string {
  if (error instanceof DecisionProblem) {
    if (error.status === 401 || error.status === 403) {
      return error.problem.detail || "目前身分沒有研究案件權限。";
    }
    return [error.problem.detail || error.problem.code, error.problem.correlation_id].filter(Boolean).join(" · ");
  }
  return "無法連線，請重新載入或重送原操作。";
}
