import type {
  ApiProblem, ApprovalDecision, ApprovalMode, CaseCategory, CasePriority, CaseState, DispatchState, DraftState, IntakeChannel, InteractionDirection,
  ServiceResponse,
} from "./types";

// One wording for every service screen. Staff never read a stored code.
export const CHANNELS: Record<IntakeChannel, string> = { web: "網站", line: "LINE", email: "電子郵件", phone: "電話", onsite: "現場" };
export const RESPONSE_CHANNELS: Record<ServiceResponse["channel"], string> = { email: CHANNELS.email, web: CHANNELS.web, line: CHANNELS.line, sms: "簡訊" };
export const CATEGORY: Record<CaseCategory, string> = {
  billing: "帳務", access: "登入與權益", technical: "網站問題", contract: "契約服務", research_question: "研究說明或個別建議",
  application: "申辦", refund: "退款", complaint: "申訴", other: "其他",
};
export const PRIORITY: Record<CasePriority, string> = { normal: "一般", high: "高", urgent: "緊急" };
export const CASE_STATE: Record<CaseState, string> = {
  new: "新受理", triaged: "已分流", assigned: "已指派", waiting_customer: "待客戶回覆",
  waiting_internal: "待內部處理", resolved: "已結案", closed: "已關閉", reopened: "已重開",
};
export const DIRECTION: Record<InteractionDirection, string> = {
  inbound: "客戶來訊", outbound: "對客發送", internal: "內部筆記",
};
export const DRAFT_STATE: Record<DraftState, string> = {
  queued: "待起草", drafted: "已起草，待覆核", requires_human: "需要合資格人工處理", blocked: "已阻擋", failed: "起草失敗",
};
export const DECISION: Record<ApprovalDecision, string> = { approve: "核准", reject: "退回" };
export const APPROVAL_MODE: Record<ApprovalMode, string> = { human_reviewed: "人工覆核", approved_low_risk_template: "已核准的低風險範本" };
export const DELIVERY: Record<DispatchState, string> = {
  queued: "已排程", accepted: "通路已接受", sent: "已送出", delivered: "已送達",
  failed: "送出失敗", unknown: "結果待查", cancelled: "已取消", expired: "已過期",
};

// S14.3 結案類型: 已解決／已提供服務／客戶拒絕／撤回／無法處理 -- distinct
// quality denominators, never a default "success". customer_no_response and
// refund_rejected each assert a specific result resolve_service_case
// verifies against the case's own evidence before accepting it.
export const RESOLUTION_CODES: Record<string, string> = {
  resolved: "已解決",
  service_provided: "已提供服務",
  customer_no_response: "已送達，客戶無回覆（滿意度未知）",
  refund_rejected: "退款已確認拒絕",
  customer_rejected: "客戶拒絕",
  withdrawn: "客戶撤回",
  cannot_process: "無法處理",
};
export const REOPEN_REASON_CODES: Record<string, string> = {
  same_problem_recurred: "同一問題再次發生",
  resolution_incomplete: "原處置不足或未完成",
  customer_disputes_resolution: "客戶不認同處置結果",
};
export const RETURN_REASON_CODES: Record<string, string> = {
  missing_customer_answer: "未回答原問題",
  missing_evidence: "缺少證據",
  unfinished_subtask: "子任務未完成",
  time_record_unclear: "工時需校正",
};
const REASONS: Record<string, string> = {
  ...RESOLUTION_CODES, ...REOPEN_REASON_CODES, ...RETURN_REASON_CODES,
  same_problem_confirmed: "已核對為同一問題",
  new_advice_requested: "客戶提出新的個別建議需求",
  needs_supervisor: "需客服主管處理",
  billing_queue: "由帳務佇列分派",
  analyst_withdrawal: "分析師撤回",
  source_data_error: "來源資料錯誤",
};

/** Hand-over and assignment reasons are typed by a person, so an unlisted reason is shown as written. */
export function reasonText(code: string): string {
  return (Object.hasOwn(REASONS, code) && REASONS[code]) || code;
}

/** Retain actionable Chinese explanations, but never substitute a raw server code. */
export function problemText(problem: ApiProblem, fallback: string): string {
  if (/\p{Script=Han}/u.test(problem.detail)) return problem.detail;
  return problem.correlation_id ? `${fallback}追蹤編號 ${problem.correlation_id}` : fallback;
}
