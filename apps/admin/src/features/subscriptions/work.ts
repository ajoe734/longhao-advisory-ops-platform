/** Who acts next on a case. The server decides the blocker; these are only its words. */
export const waiting: Record<string, { label: string; owner: string; next: string }> = {
  customer_signature: { label: "等待客戶簽署", owner: "客戶", next: "由客戶在網站完成簽署" },
  signature_result: { label: "簽署結果待查", owner: "契約營運", next: "查詢原簽署，查明前不可要求重簽" },
  kyc: { label: "等待 KYC 審查", owner: "KYC 審查", next: "依原審查工作處理" },
  suitability: { label: "等待適合度評估", owner: "適合度審查", next: "依原評估工作處理" },
  // Neutral on purpose: the reason stays with the authorized reviewers.
  business_clearance: { label: "中性查核中", owner: "授權審查人員", next: "等待查核結論" },
  company_acceptance: { label: "待公司決定", owner: "公司授權承接人", next: "開啟公司承接決定" },
  correction: { label: "待補正", owner: "依補正項目", next: "修正列出的項目後重新判斷" },
  payment: { label: "款項待查", owner: "財會", next: "查核原交易" },
  service_start: { label: "等待服務起始", owner: "系統", next: "到期自動重驗並啟用" },
  activation: { label: "權益待啟用", owner: "契約營運", next: "核對契約條件與權益" },
  website: { label: "前台未開通", owner: "資訊維運", next: "查原開通事件" },
  entitlement: { label: "權益已暫停", owner: "契約營運", next: "核對暫停依據" },
  refund: { label: "款項處理中", owner: "財會", next: "沿原款項處理退回" },
};
export const settled = { label: "正常，無待辦", owner: "系統", next: "無" };

export const relations: Record<string, string> = { new: "新申辦", parallel: "並行增購", upgrade: "升級／增購，原契約保留" };

/** What has to be corrected, and who has to do it. */
export const corrections = {
  customer_data: { label: "客戶基本資料", owner: "客戶（網站）・資料核對人員複核" },
  customer_signature: { label: "契約簽署", owner: "客戶（網站）" },
  suitability: { label: "投資適合度評估", owner: "適合度審查" },
  contract_terms: { label: "方案或契約條款", owner: "客戶（網站）・重新確認價格與條款" },
  service_capacity: { label: "服務人員安排", owner: "服務主管" },
  start_date: { label: "服務起始日期", owner: "客戶（網站）・同意新起始" },
} as const;
export type Correction = keyof typeof corrections;

/** The same words are previewed by staff and shown to the member. Only the listed facts, never an internal reason. */
export function customerNotice(decision: "accept" | "reject" | "request_changes", facts: {
  items?: readonly string[]; startsAt?: string | null; paid?: boolean;
}): string {
  const refund = facts.paid ? "已收款項由財會沿原付款處理，結果另行通知。" : "";
  if (decision === "accept") return `公司可提供您申辦的服務，服務自${facts.startsAt ? ` ${facts.startsAt} 起` : "約定條件完成後開始"}。`;
  if (decision === "reject") return `公司無法承接本次申辦。${refund}您現有的其他服務不受影響。`;
  const items = (facts.items ?? []).map(item => corrections[item as Correction]?.label ?? "申辦資料");
  return `本次申辦需要補正：${items.join("、") || "（請選擇補正項目）"}。補正完成後公司會依原申辦重新判斷。您現有的其他服務不受影響。`;
}
