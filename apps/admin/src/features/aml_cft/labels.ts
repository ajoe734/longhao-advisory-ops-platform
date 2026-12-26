import type { CaseListView, CaseState, CaseTrigger, ClearanceDecision, FilingListView, InvestigationAction, Recommendation,
  RequestedItem, RestrictionScope } from "./types";

export const CASE_STATE_LABEL: Record<CaseState, string> = {
  open: "待分派", under_review: "審查中", escalated: "已升級", cleared: "已解除", rejected: "已拒絕", closed: "已結案",
};
export const RISK_LABEL = { low: "低", standard: "一般", high: "高" };
export const TRIGGER_LABEL: Record<CaseTrigger, string> = {
  new_match: "名單命中", data_conflict: "資料矛盾", enhanced_review: "需加強審查", payment_exception: "付款例外", related_review: "關聯複核",
};
export const CASE_VIEW_LABEL: Record<CaseListView, string> = {
  new_match: "新命中", data_conflict: "資料矛盾", payment_exception: "付款例外", review_due: "週期到期", awaiting_supervisor: "待主管",
};
export const FILING_VIEW_LABEL: Record<FilingListView, string> = {
  awaiting_decision: "待核決", awaiting_submission: "待申報", awaiting_receipt: "待回執", correction: "補正", monitoring: "後續監測",
};
export const FILING_STATE_LABEL = {
  undecided: "尚無申報判斷", no_filing: "主管決定不申報",
  draft: "待核決", returned: "核決退回", approved: "已核准，待申報",
  pending: "等待外部結果", accepted: "已取得收件回執", correction_required: "通路要求補正",
};

// Synthetic code lists. The approved items, scopes and customer template are pending (BIZ-AML-01).
export const ITEM_LABEL: Record<RequestedItem, string> = {
  identity_document: "身分證明文件", payer_relationship: "付款人與本人關係說明", source_of_funds: "資金來源說明",
  payment_account_ownership: "付款或收款帳戶持有證明", business_relationship_purpose: "往來目的說明", other_document: "其他補充文件",
};
export const SCOPE_LABEL: Record<RestrictionScope, string> = {
  new_relationship: "新承接", payment_refund: "收款與退款", service_delivery: "特定服務交付",
};
export const RECOMMENDATION_LABEL: Record<Recommendation, string> = {
  exclude_match: "建議排除誤判", enhanced_review: "建議升級加強審查", restrict: "建議限制特定範圍", maintain: "建議維持關係",
  unable_to_complete: "無法完成審查，交主管判斷",
};
export const INVESTIGATION_LABEL: Record<InvestigationAction, string> = {
  record_investigation: "記錄調查", request_edd: "要求加強審查", request_information: "要求釐清或補件", escalate: "移交主管",
  open_related_review: "以新證據建立關聯複核", close_case: "完成受限結案",
};
export const CLEARANCE_LABEL: Record<ClearanceDecision, string> = {
  pending: "待處理", approved: "通過", denied: "不通過", expired: "已到期，待處理",
};
export const DELIVERY_LABEL = {
  pending: "核決已保存，業務端尚未更新", published: "業務端已更新", not_recorded: "沒有同步紀錄",
  failed: "同步失敗，業務端尚未更新。請維運在異常中心重播原事件，不需重新核決",
};

// Refusals an operator can act on. Anything else keeps its reference code.
export const REFUSAL_TEXT: Record<string, string> = {
  review_already_open: "此申請已有進行中的複核案，請在該案處理。",
  case_not_decided: "案件尚未核決，不能結案或建立關聯複核。",
  case_already_resolved: "案件已核決或結案，請重新讀取。",
  filing_unresolved: "申報尚未取得收件回執，也沒有有效的不申報決定，不能結案。請先查原申報、完成補正或交主管判斷。",
  filing_undecided: "主管尚未判斷本案是否申報，不能結案。請送申報稿核決，或由主管決定不申報。",
  maker_checker_violation: "你已參與本案調查，不能核決。請由其他主管處理。",
};

export const list = <K extends string>(labels: Record<K, string>, codes: readonly K[]) =>
  codes.map(code => labels[code] ?? code).join("、");
export const codes = <K extends string>(labels: Record<K, string>) => Object.keys(labels) as K[];
