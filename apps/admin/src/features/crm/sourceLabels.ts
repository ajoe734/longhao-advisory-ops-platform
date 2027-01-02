import type { Candidate, Rule, Source } from "./sourceApi";
import type { ConversionState, OpportunityState, OpportunityType, SalesActivityType } from "./types";

export const opportunityStates: Record<OpportunityState, string> = {
  open: "開放", qualified: "已篩選", proposal: "已提案", awaiting_customer: "待客戶回覆",
  converted: "已轉換", lost: "已流失", suppressed: "已抑制／待重評",
};
export const opportunityTypes: Record<OpportunityType, string> = {
  new_subscription: "新申辦", renewal: "續約", upgrade: "升級", retention: "留存", reactivation: "重新開發",
};
export const conversionStates: Record<ConversionState, string> = {
  claimed: "已認領", under_review: "覆核中", approved: "已核准", rejected: "已駁回", disputed: "有爭議", reversed: "已沖回",
};
export const activityTypes: Record<SalesActivityType, string> = {
  two_way_message: "雙向訊息", completed_call: "完成通話", meeting: "會談",
  needs_resolution: "需求處理", proposal: "提案（單向）", follow_up: "追蹤（單向）",
};

export const labels: Record<string, string> = {
  valid_lead: "新客有效留資", event_contact_opt_in: "活動後明確同意聯絡", online_upgrade_signal: "線上會員提出互動需求",
  standard_upgrade_signal: "標準會員提出深度互動需求", renewable_contract: "有效契約可續約", annual_review_due: "契約年度回顧到期",
  customer_service_request: "客戶主動詢問方案", support_question: "客服詢問", marketing: "行銷聯絡", event_followup: "活動後聯絡",
  renewal_contact: "續約聯絡", service_review: "履約回顧聯絡", requested_contact: "客戶要求聯絡",
  eligible: "符合條件", assigned: "已分派", source_condition_missing: "來源條件不符",
  contact_consent_required: "缺少有效聯絡同意", contact_consent_revoked: "聯絡同意已撤回",
  outreach_suppressed: "客戶要求停止聯絡", service_restricted: "原服務問題未解", not_suitable: "適合度評估不通過",
  threshold_not_met: "未達合成篩選門檻", prior_service_mismatch: "原服務類別不符", prior_service_inactive: "原服務未有效",
  outside_renewal_window: "尚未進入續約窗口或已到期", offer_unavailable: "方案目前無法推薦",
  duplicate_open_opportunity: "已有未結商機，來源已接回原案",
  need_already_answered: "上次機會已處理同一需求，須有客戶新的要求", renewal_period_closed: "本期續約已有結果，不再派案",
  already_renewed: "已續新約，不再派案", renewal_closed_service_issue: "本期續約已有結果，客戶另表示不滿或取消，交客服處理",
  demand_confirmation_required: "需求待確認，沒有具體提問或要求", data_required: "等待客戶補充必要資料",
  target_assessment_required: "尚未完成目標服務再評估，不能報價",
  need_reconfirmation_required: "原問題已處理，待客戶確認仍有需求", need_confirmation_required: "尚未確認客戶需求",
  non_renewal_registered: "已登記不續約或終止，停止續約提案，原服務依契約履行",
  contract_dates_conflict: "到期日與正式契約不一致", automatic_renewal: "正常自動續訂，不派業務",
  paid_pending_activation: "續約已付款，請契約營運追查原權益同步案件，勿再聯絡報價或收款",
  payment_result_unknown: "原付款結果待查，不可再次收款", payment_obstacle: "續約款項未收足，先排除付款障礙",
  already_entitled: "原方案已包含此服務", capacity_insufficient: "服務容量已滿，可候補", capacity_unknown: "無法確認服務容量",
  contact_cooldown: "聯絡冷卻期內", annual_reference_mismatch: "引用的年度回顧不符", capacity_available: "目前有服務容量，不需候補",
  annual_obligation_missing: "缺少年度回顧義務資料", annual_obligation_mismatch: "年度回顧義務與契約資料不符",
  annual_dates_require_clarification: "年度回顧日期待釐清", contract_service_unavailable: "契約服務不在有效期間",
  annual_review_unclassified: "年度回顧待分類", annual_review_received: "已交服務案處理年度回顧", annual_review_pending: "年度回顧交接待確認",
  promise_review_pending: "承諾待覆核，須重新取得同意", promise_reviewer_undecided: "法遵審核窗口待公司核定",
  promise_step_unavailable: "承諾已在其他步驟，請重新載入",
  dispatch_stopped: "已停止新派案", owner_departed: "承辦已離職", invalid_transferee: "請選擇另一位可承接的業務",
  correction_pending: "分母更正待覆核", correction_not_pending: "沒有待覆核的分母更正", confirmed_duplicate: "確認為重複名單",
  rejected: "已駁回", pending: "待覆核",
  company_acceptance_pending: "公司尚未承接", payment_not_received: "尚未收款", contract_not_effective: "契約尚未生效",
  entitlement_not_active: "服務權益尚未開通",
  evidence_insufficient: "引用的活動不足以證明促成", evidence_not_added: "請補上尚未引用的既有活動",
  evidence_already_requested: "已退回補證，等待申請人回覆", conversion_already_decided: "歸屬已裁定",
  conversion_not_effective: "正式交易尚未成立", source_conversion_not_effective: "公司承接、收款與權益尚未全部成立",
  conversion_lineage_mismatch: "此交易屬於另一個業務機會", self_claim_required: "只能為本人提出歸因",
  recommendation_required: "須先提出固定報價", late_entry_pending_approval: "成交後補述，不作為事前證據",
  evidence_insufficient_not_two_way: "沒有客戶回應，不作為促成證據",
  need_confirmed: "確認需求後成交", proposal_accepted: "客戶接受提案後成交", obstacle_removed: "排除障礙後成交",
  claim_not_current: "目前沒有你的有效認領", claim_owner_mismatch: "此客戶已由其他業務承辦",
  converted_new_subscription: "新申辦成交", converted_upgrade: "升級成交", converted_renewal: "續約成交", converted_reactivation: "再開發成交",
  refunded: "成交後退款", churned: "原服務已流失", declined_service_kept: "拒絕，原服務與原價保留", uncontacted: "未聯絡",
  in_progress: "處理中", reclassified: "更正後排除", closed: "已結束", price_reduced_retention: "降價留存",
  offer: "方案", segment: "客群", campaign: "活動",
  converted: "成交", contacted: "已接觸", unreachable: "未接通", interested: "有需求", deferred: "暫緩", applying: "申請中",
  waitlisted: "候補容量", declined: "客戶拒絕", unsuitable: "不適合", application_failed: "申辦失敗",
  no_new_service_need: "沒有新增服務需求", withdrawn: "客戶撤回要求", misclassified: "分類已更正",
  service_request: "屬於服務問題，轉服務案", source_corrected: "來源資料已更正",
  draft: "草稿", simulated: "已試算，待抽樣", sample_failed: "抽樣不合格", submitted: "待核定", approved: "已核准", returned: "已退回",
  month: "月", year: "年", one_time: "一次",
  policy_parameters_pending: "政策參數待公司核定，只可試算", data_use_not_approved: "有資料欄位未核准用於此目的",
  rule_version_undecided: "事件當時的規則參數未核定，本事件不派案",
  rule_not_approved: "規則尚未核定，只可試算", simulation_required: "請先試算這個版本", sample_review_required: "請先完成抽樣並送覆核",
  required_field_missing: "缺少此來源必要的資料欄位", rule_under_review: "此版本覆核中，不能修改",
  maker_checker_violation: "提出人不能覆核自己的版本", rule_effective_time_passed: "生效時間已過，請修訂後重新送審",
  already_recommended: "固定報價已提出", assessment_already_requested: "已送需求評估", opportunity_terminal: "此機會已結束",
  conversion_pending: "請先完成待覆核的成交歸屬", active_rule_changed: "生效規則已更換，請重新載入",
  no_assignee: "目前沒有可承接的業務", dependency_unavailable: "來源暫時無法使用，資料沒有變更",
  phone: "電話", message: "訊息", email: "電子郵件", meeting: "會談",
  valid: "有效", missing: "尚未提供", expired: "已過期", misjudged: "誤判", data_missing: "資料缺漏",
  question: "客戶提問", request: "客戶要求", dissatisfaction: "客戶表示不滿", cancellation: "客戶要求取消",
  suitability_assessment: "投資屬性評估", target_service_assessment: "目標服務再評估", portfolio_holdings: "會員持倉",
  maturity_days: "成熟期（天）", minimum_sample: "最低樣本", minimum_signals: "最低互動次數", renewal_window_days: "續約窗口（天）",
  observation_window_days: "需求觀察窗口（天）", contact_cooldown_days: "聯絡冷卻期（天）",
  contact_basis: "聯絡依據", lead_request: "留資內容", event_attendance: "活動出席", service_entitlement: "現行服務權益",
  service_demand: "客戶提問或要求", suitability_result: "適合度結果", contract_term: "契約期間", annual_obligation: "年度回顧義務",
  customer_request: "客戶要求", portfolio_profit: "投資獲利",
};

export const checkLabels: Record<string, string> = {
  source_condition: "來源事件符合", annual_reference: "引用的年度回顧相符", contact_basis: "有本次用途的聯絡依據",
  contact_limits: "沒有停止聯絡或未結申訴", suitability: "沒有適合度限制", prior_service: "原服務類別相符",
  prior_service_active: "原服務有效", demand: "有具體提問或要求", signal_count: "互動次數達門檻",
  renewal_notice: "沒有已登記的不續約或終止通知", renewal_service_hold: "沒有停止聯絡或服務限制",
  contract_dates: "到期日與契約一致", renewal_window: "在續約窗口內", renewal_payment: "原付款與續期權益狀態允許提案",
  renewal_mode: "需要人工續約", offer: "固定方案已核准", existing_entitlement: "原方案未包含此服務",
  customer_data: "必要資料有效", capacity: "有服務容量", contact_cooldown: "不在聯絡冷卻期", duplicate: "沒有同目的未結機會",
  new_need: "不是上次機會已處理的需求", renewal_period: "本期續約尚無結果",
  rule_approval: "事件適用的規則版本可派案",
};
/** Conditions that stop a candidate even when every requirement is met. */
export const EXCLUSIONS = new Set(["contact_limits", "existing_entitlement", "capacity", "contact_cooldown", "duplicate", "renewal_payment", "renewal_mode", "new_need", "renewal_period"]);

const COMMON = ["source_condition", "contact_basis", "contact_limits", "suitability", "signal_count", "offer", "duplicate"];
const NEW_SERVICE = ["existing_entitlement", "new_need"];
const UPGRADE = [...NEW_SERVICE, "prior_service", "prior_service_active", "demand", "customer_data", "capacity", "contact_cooldown"];
export const SOURCE_CHECKS: Record<Source, string[]> = {
  S01: [...COMMON, ...NEW_SERVICE, "contact_cooldown"], S02: [...COMMON, ...NEW_SERVICE, "contact_cooldown"],
  S03: [...COMMON, ...UPGRADE], S04: [...COMMON, ...UPGRADE],
  S05: [...COMMON, "prior_service_active", "contract_dates", "renewal_notice", "renewal_window", "renewal_period", "renewal_payment", "renewal_mode"],
  S06: [], S07: [...COMMON, ...NEW_SERVICE],
};

const handlers: Record<string, string> = {
  service: "客服", marketing: "行銷營運", sales: "業務承辦", customer: "客戶於 LegendFlow 補充", suitability: "適合度覆核",
  contract_operations: "契約營運", finance: "財會", service_supervisor: "服務主管", sales_supervisor: "業務主管",
};
export const handler = (value: string | null) => value === null ? "不需處理" : handlers[value] ?? value;
// Source snapshots use plan levels. Opportunity.service_code identifies the target entitlement.
const plans = { online: "線上研究訂閱", standard: "標準顧問方案", guided: "親帶顧問方案" };
export const serviceNames: Record<string, string> = {
  ...plans, RESEARCH_ACCESS: plans.online, STANDARD_ADVISORY: plans.standard, GUIDED_ADVISORY: plans.guided,
};
export const serviceName = (code: string) => Object.hasOwn(serviceNames, code) ? serviceNames[code] : code;
export const paymentLabels: Record<string, string> = { none: "沒有續約付款", unknown: "原付款結果待查", failed: "續約款項未收足", settled: "已收款" };

export const label = (value: string) => labels[value] ?? value;
export const time = (value: string) => new Date(value).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" });
export const day = (value: string) => new Date(value).toLocaleDateString("zh-TW", { timeZone: "Asia/Taipei" });
export const percent = (value: number | null) => value === null ? "不可計算" : value.toLocaleString("zh-TW", { style: "percent", maximumFractionDigits: 1 });
export const short = (value: string | null) => value ? value.slice(0, 8) : "—";
/** datetime-local value typed as Taipei time. */
export const fromTaipei = (value: string) => new Date(`${value}:00+08:00`).toISOString();

export const VIEWS = { ready: "待派", active: "進行", paused: "暫緩", ended: "結束", excluded: "已排除" } as const;
export type View = keyof typeof VIEWS;

export function viewOf(row: Candidate): View {
  if (row.opportunity_id) {
    if (row.opportunity_state === "converted" || row.opportunity_state === "lost") return "ended";
    return row.outcome === "deferred" || row.outcome === "waitlisted" ? "paused" : "active";
  }
  if (row.reason === "eligible") return "ready";
  return row.waiting ? "paused" : "excluded";
}

export function ruleState(rule: Rule, active: number | null, asOf: string): string {
  if (rule.status !== "approved") return label(rule.status);
  if (rule.number === active) return "生效中";
  return Date.parse(rule.effective_from) > Date.parse(asOf) ? "已核准，待生效" : "已停用";
}
