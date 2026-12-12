export const labels: Record<string, string> = {
  valid_lead: "新客有效留資", event_contact_opt_in: "活動後明確同意聯絡", online_upgrade_signal: "線上升級訊號",
  standard_upgrade_signal: "標準升級訊號", renewable_contract: "有效契約可續約", annual_review_due: "契約年度回顧到期",
  customer_service_request: "客戶主動詢問方案", marketing: "行銷聯絡", event_followup: "活動後聯絡",
  renewal_contact: "續約聯絡", service_review: "履約回顧聯絡", requested_contact: "客戶要求聯絡",
  eligible: "符合條件", assigned: "已分派", source_condition_missing: "來源條件不符",
  contact_consent_required: "缺少有效聯絡同意", contact_consent_revoked: "聯絡同意已撤回",
  outreach_suppressed: "暫停銷售聯絡", service_restricted: "目前限制服務推薦", not_suitable: "需重評適合度",
  threshold_not_met: "未達合成篩選門檻", prior_service_mismatch: "原服務類別不符", prior_service_inactive: "原服務未有效",
  outside_renewal_window: "尚未進入續約窗口或已到期", offer_unavailable: "方案目前無法推薦",
  duplicate_open_opportunity: "已有未結商機，抑制重複",
  converted: "成交", contacted: "成功聯絡", unreachable: "未接通", interested: "有意願", deferred: "暫緩", applying: "申請中",
  declined: "客戶拒絕", unsuitable: "不適合", application_failed: "申辦失敗",
  draft: "草稿", simulated: "待核准", approved: "已核准", returned: "已退回",
  month: "月", year: "年", one_time: "一次",
};

export const label = (value: string) => labels[value] ?? value;
export const time = (value: string) => new Date(value).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" });
export const percent = (value: number | null) => value === null ? "不可計算" : value.toLocaleString("zh-TW", { style: "percent", maximumFractionDigits: 1 });
