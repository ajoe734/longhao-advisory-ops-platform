import type { CheckStatus } from "./types";

export const CHECK_STATUS_LABEL: Record<CheckStatus["status"], string> = {
  pending: "待處理",
  approved: "已通過",
  denied: "未通過",
};

export function checkStatusCsv(items: CheckStatus[]) {
  return ["申請 ID,檢核狀態", ...items.map(({ application_id, status }) => (
    `${application_id},${CHECK_STATUS_LABEL[status]}`
  ))].join("\r\n");
}
