import { useEffect, useState } from "react";
import { ResearchProblem } from "./api";
import type { AttachmentRole, Disposition, IssueCategory, IssueOwner, IssueSide, ReviewType, Snapshot, Stage, Topic, Workspace } from "./api";

export const reviewLabels: Record<ReviewType, string> = { professional: "專業覆核", compliance: "法遵覆核" };
export const dispositionLabels: Record<Disposition, string> = {
  approve: "確認", request_evidence: "要求補證", return: "退回修訂", reject: "不予確認",
};
export const issueCategories: Record<IssueCategory, string> = {
  source: "來源", assumption: "假設", figure: "數字", risk: "風險", conclusion: "結論", other: "其他",
};
export const issueOwners: Record<IssueOwner, string> = { analyst: "分析師", research_ops: "研究營運（來源補件）" };
export const issueSides: Record<IssueSide, string> = { analyst: "承辦分析師", ...reviewLabels };
export const issueStates = { open: "待回覆", answered: "已回覆，待原提出職務確認", resolved: "已解決" };
export const topicLabels: Record<Topic, string> = {
  figure: "數值", direction: "方向", source: "來源", risk: "風險", conclusion: "結論與假設",
};
export const attachmentRoles: Record<AttachmentRole, string> = {
  internal_source: "內部來源", common_research: "共用正式研究", member_private: "本人私密補充",
};
/** What S06.1 shows first, who acts next and what they do. */
const stages: Record<Stage, { label: string; owner: string; next: string }> = {
  original_available: { label: "原稿可用", owner: "承辦分析師", next: "核對後直接採用原稿" },
  source_insufficient: { label: "來源不足", owner: "承辦分析師", next: "逐項回覆退修問題" },
  review_required: { label: "需第二覆核", owner: "指定覆核人", next: "完成必要覆核" },
  scope_required: { label: "待確認發布範圍", owner: "承辦分析師", next: "確認決策、訊息與受眾" },
  ready_to_confirm: { label: "可確認內容", owner: "承辦分析師", next: "確認內容並前往簽署" },
  ready_to_sign: { label: "待簽署", owner: "合格簽署分析師", next: "簽署前整包預覽" },
  signature_pending: { label: "簽署結果待查", owner: "合格簽署分析師", next: "查詢原簽署" },
  signed: { label: "已簽署", owner: "系統", next: "檢視發布與可讀狀態" },
  source_changed: { label: "版本被更新", owner: "承辦分析師", next: "比較變動後重新判斷" },
  takeover_required: { label: "待接手確認", owner: "接手分析師", next: "重新確認目前版本" },
  eligibility_blocked: { label: "資格／衝突阻擋", owner: "研究主管", next: "改派合格分析師" },
  closed: { label: "已結束", owner: "無", next: "無待辦" },
};

export function workStage({ stage, closure, open_issues: issues = [] }: Workspace) {
  if (closure) return stages.closed;
  if (!stage) return null;
  // The next duty is the same for all viewers. Only the server grants actions to the current actor.
  if ((stage === "review_required" || stage === "source_insufficient") && issues.length) {
    if (issues.some(issue => issue.state === "open")) return stages.source_insufficient;
    const owners = new Set(issues.map(issue => issueSides[issue.raised_as]));
    return { label: issueStates.answered, owner: [...owners].join("、"), next: "逐項確認補件，未解決則退回同一問題" };
  }
  return stages[stage];
}

export const denialLabels: Record<string, string> = {
  RESEARCH_INSTRUMENT_CONFLICT: "您已揭露與本標的相關的利益衝突，尚未解除。",
  RESEARCH_DUTY_INACTIVE: "您目前沒有有效的研究職務。",
};

export const stateLabels: Record<string, string> = {
  draft: "草稿", in_review: "覆核中", changes_requested: "待補正", ready_to_sign: "待簽署",
  signature_pending: "等待簽署回執", signed: "已簽署", superseded: "已有後續版次", withdrawn: "已撤回",
};

type Load = { state: "loading" } | { state: "ready"; snapshot: Snapshot } | { state: "error"; error: unknown };

export function useWorkspace(read: (signal: AbortSignal) => Promise<Snapshot>): Load {
  const [result, setResult] = useState<{ read: typeof read; load: Load } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    read(controller.signal).then(
      (snapshot) => { if (!controller.signal.aborted) setResult({ read, load: { state: "ready", snapshot } }); },
      (error: unknown) => { if (!controller.signal.aborted) setResult({ read, load: { state: "error", error } }); },
    );
    return () => controller.abort();
  }, [read]);
  return result?.read === read ? result.load : { state: "loading" };
}

export function errorText(error: unknown) {
  if (error instanceof ResearchProblem) return [error.message, error.correlationId].filter(Boolean).join(" · ");
  return error instanceof Error ? error.message : "暫時無法取得研究資料。";
}

export const time = (value: string) => new Intl.DateTimeFormat("zh-TW", {
  dateStyle: "short", timeStyle: "short", timeZone: "Asia/Taipei",
}).format(new Date(value));
