import { useEffect, useState } from "react";
import { ResearchProblem } from "./api";
import type { Disposition, ReviewType, Snapshot } from "./api";

export const reviewLabels: Record<ReviewType, string> = { professional: "專業覆核", compliance: "法遵覆核" };
export const dispositionLabels: Record<Disposition, string> = {
  approve: "確認", request_evidence: "要求補證", return: "退回修訂", reject: "不予確認",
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
