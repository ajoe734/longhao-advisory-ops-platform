import { useEffect, useState } from "react";
import { RecoveryProblem } from "./api";
import type { Kind, Reason, State, Summary } from "./api";

export const kindLabel: Record<Kind, string> = { signature: "分析師簽章", delivery: "訊號投遞", refund: "退款" };
export const stateLabel: Record<State, string> = {
  waiting: "等待回執", unknown: "結果未知", failed: "已失敗", succeeded: "已成功", closed: "已關閉",
};
export const roleLabel: Record<string, string> = {
  analyst_signer: "指定簽章分析師", compliance_reviewer: "法遵審查員",
  delivery_operator: "交付作業員", finance_checker: "財務覆核員", finance_operator: "財務作業員",
};
export const nextRole: Record<Kind, string> = { signature: "compliance_reviewer", delivery: "delivery_operator", refund: "finance_checker" };
export const reasons: Record<Reason, string> = {
  callback_evidence_required: "待核對原始回執", provider_confirmation_required: "待供應商確認", domain_follow_up: "交業務負責人續查",
};

const taipeiTime = new Intl.DateTimeFormat("zh-TW", {
  dateStyle: "short", timeStyle: "long", timeZone: "Asia/Taipei",
});

export function time(value: string): string {
  return taipeiTime.format(new Date(value));
}

export function duration(seconds: number): string {
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} 分 ${seconds % 60} 秒`;
  return `${Math.floor(minutes / 60)} 小時 ${minutes % 60} 分`;
}

export function sourceLink(row: Summary): string {
  if (row.kind === "signature") return `#/report-versions/${row.related_id}/sign`;
  if (row.kind === "refund") return `#/finance/refunds/${row.id}`;
  return "#/deliveries";
}

type Data<T> = { kind: "loading" } | { kind: "ready"; value: T } | { kind: "error"; error: unknown };
export function useRecoveryData<T>(load: (signal: AbortSignal) => Promise<T>): Data<T> {
  const [data, setData] = useState<{ load: typeof load; result: Data<T> } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).then(
      (value) => { if (!controller.signal.aborted) setData({ load, result: { kind: "ready", value } }); },
      (error: unknown) => { if (!controller.signal.aborted) setData({ load, result: { kind: "error", error } }); },
    );
    return () => controller.abort();
  }, [load]);
  return data?.load === load ? data.result : { kind: "loading" };
}

export function errorText(error: unknown): string {
  if (error instanceof RecoveryProblem) {
    if (error.status === 403) return "此身分沒有原業務的恢復權限。";
    if (error.status === 404) return "找不到原業務物件，或合成恢復工作區尚未啟用。";
    return [error.message, error.correlation].filter(Boolean).join(" · ");
  }
  return "服務暫時無法連線。";
}
