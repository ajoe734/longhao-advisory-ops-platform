import type { QuestionAnswer, ReviewState } from "./types";

export const reviewLabel: Record<ReviewState, string> = {
  awaiting_review: "待人工核對",
  recheck_required: "先前已核對，須重新核對",
  awaiting_correction: "等待客戶更正",
  doubt_unresolved: "疑點尚未釐清，須由新版解除",
  not_accepted: "本版不接受",
  checked: "已完成核對",
};

export const codeLabel: Record<string, string> = {
  answer_snapshot_unreadable: "本地沒有問卷原件",
  answer_sha256_mismatch: "問卷內容與網站雜湊不符",
  attachment_unreadable: "本地沒有附件原件",
  attachment_sha256_mismatch: "附件內容與網站雜湊不符",
  attachment_size_mismatch: "附件大小與網站不符",
  attachment_source_damaged: "網站回報原檔無法閱讀",
  source_damage_confirmed: "調查確認源檔損壞",
  consent_evidence_unverified: "授權證據無法核對本人",
};

/** Why a version cannot be accepted, or a command was refused. Every text names the next step. */
export const blockerLabel: Record<string, string> = {
  registration_not_submitted: "客戶尚未在網站提交",
  source_check_required: "來源原件尚未查明，請先轉同步調查",
  content_unresolved: "仍有未釐清的內容疑點，請提出更正",
  source_conflict_open: "同版內容衝突，等待來源送回可驗證版本",
  correction_awaiting_new_version: "本版疑點未釐清，須等客戶在網站提交新版",
  identity_review_pending: "身分待釐清，完成覆核後再核對",
  review_already_recorded: "本版已完成核對",
  item_not_in_original: "所選項目不在客戶原始答案中",
  correction_not_open: "原更正要求已結案，請重新讀取",
  correction_notice_unconfirmed: "前一則通知結果待查，查明前不再送出",
  correction_already_open: "已有未結要求，請補充原要求",
  source_verified: "原件已通過核對，不需要調查",
  investigation_already_open: "已有進行中的同步調查",
  investigation_closed: "此調查已結束，請重新讀取",
  source_still_unverified: "原件仍無法核對版本、雜湊或大小，不能解除",
  source_damage_not_applicable: "本版沒有可回報為損壞的原檔",
  source_damage_confirmed: "已確認源檔損壞，請向客戶提出更正",
  application_terminal: "此申辦已結束，不能再取消",
  evidence_already_recorded: "此依據已在原案中",
  evidence_not_found: "找不到這筆依據，請確認編號",
  sign_up_proof_not_evidence: "這是帳號註冊時的驗證紀錄，不能作為本人驗證依據",
  identity_evidence_required: "聯絡資料相同不足以認定本人，須先由另一位人員補入本人驗證依據",
  merge_impact_unavailable: "契約或款項來源暫時無法取得，不能核准",
  merge_ownership_unresolved: "兩邊都有未了結的契約或款項，須先由契約與財務人員完成歸屬",
  merge_retention_blocked: "保存或法律保留政策禁止合併",
};

/** Why a company return did not ask the customer at once. */
export const heldLabel: Record<string, string> = {
  newer_version_received: "退回時客戶已送新版，核對新版即可",
  registration_not_submitted: "客戶正在網站修改，尚未提交",
  source_check_required: "來源原件尚未查明，查明後再提出更正",
  application_closed: "申辦已結束，未向客戶追問",
};

export function answerText(row?: QuestionAnswer) {
  if (!row) return "未作答";
  if (row.choice_codes?.length) return row.choice_codes.join("、");
  if (typeof row.boolean_value === "boolean") return row.boolean_value ? "是" : "否";
  return row.text_value ?? row.number_value ?? row.date_value ?? "未作答";
}
