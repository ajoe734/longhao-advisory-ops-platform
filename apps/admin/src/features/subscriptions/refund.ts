import { taipeiTime } from "../../shell/runtime";
import { utcInstantMicros } from "../analytics/AnalyticsTime";
import type { Progress } from "./api";

const labels: Record<string, string> = {
  review_pending: "待財會評估", approval_pending: "待核准", approved: "已核准，待執行", submitted: "已送出，待結果",
  reconciliation_required: "結果待查", confirmed: "已確認退回", accounting_adjusted: "已確認退回並完成調整", failed: "退款失敗", rejected: "不予退款",
};
const reference = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const unknown = { overview: "目前無法確認", impact: "目前無法確認", id: null };

/** Only explicit null means no case. Never link to an unverified refund or infer a payout from its state alone. */
export function refundDisplay(refund: Progress["refund"]) {
  if (refund === null) return { overview: "不需退款評估", impact: "無退款案件", id: null };
  if (!refund || typeof refund.state !== "string" || !Object.hasOwn(labels, refund.state)) return unknown;
  const { state, id, confirmed_at: at } = refund;
  if (!(state === "review_pending" && id === null) && (typeof id !== "string" || !reference.test(id))) return unknown;
  const label = labels[state];
  if (state === "confirmed" || state === "accounting_adjusted") {
    if (typeof at !== "string" || utcInstantMicros(at) === null) return unknown;
    const date = taipeiTime(at);
    return { overview: label + " · " + date, impact: "已確認退回 " + date, id };
  }
  if (at !== null) return unknown;
  return { overview: label, impact: state === "failed" || state === "rejected" ? label : "退款待查，不影響終止日期", id };
}

/** Human roles allowed to read the original case via M14 get_refund. */
export function canReadRefund(roles: readonly string[]) {
  return roles.some(role => ["finance_operator", "finance_checker", "service_agent"].includes(role));
}
