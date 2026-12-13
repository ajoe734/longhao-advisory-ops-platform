import { useEffect, useState } from "react";

export const CHANGE_LABELS = {
  hire: "到職", transfer: "調職", departure: "離職", qualification: "資格登錄",
  training: "訓練紀錄", grant: "職權申請", revoke: "撤除職權", delegate: "代理",
  review: "職權定期複核", trade_declaration: "個人交易申報", conflict_disclosure: "揭露利益衝突",
  clear_conflict: "解除利益衝突",
} as const;

export const ROLE_LABELS = {
  analyst: "分析師", analyst_signer: "簽署分析師", analyst_reviewer: "專業覆核",
  delivery_operator: "交付作業", sales: "業務",
} as const;

export type ChangeKind = keyof typeof CHANGE_LABELS;

export interface Policy {
  status: "TBD";
  mode: "synthetic";
  version: string;
  pending_company_decisions: string[];
}

export interface Staff {
  staff_id: string;
  name: string;
  employment: "active" | "departed" | "unknown";
  roles: string[];
  revision: number;
  qualification_required: boolean;
  review_due_at: string | null;
}

export interface Change {
  id: string;
  kind: ChangeKind;
  revision: number;
  state: "requested" | "approved" | "returned";
  maker_id: string;
  checker_id: string | null;
  effective_at: string;
  proposed_at: string;
  decided_at: string | null;
  details: Record<string, string | string[] | null>;
  reason: string;
  evidence_id: string;
  decision_reason: string | null;
}

export interface StaffView {
  staff: Staff;
  policy: Policy;
  history: Change[];
  allowed_changes: ChangeKind[];
  can_review: boolean;
}

export interface Work {
  report_version_id: string;
  title: string;
  instruments: string[];
  revision: number;
  assignee_id: string | null;
  state: "draft" | "in_review" | "changes_requested" | "ready_to_sign" | "signature_pending" | "signed" | "superseded" | "withdrawn" | "expired";
  expires_at: string;
  signing_block: string | null;
  allowed_actions: Array<"recuse" | "assign">;
  eligible_assignees: Pick<Staff, "staff_id" | "name">[];
  history: Array<{
    action: "recuse" | "assign";
    actor_id: string;
    at: string;
    reason: string;
    evidence_id: string;
    previous_assignee_id: string | null;
    assignee_id: string | null;
    revision: number;
  }>;
}

export class PeopleError extends Error {
  constructor(readonly status: number, readonly code: string, detail: string, readonly reference?: string) {
    super(detail);
  }
}

export async function peopleRequest<T>(fetcher: typeof fetch, path: string, options?: {
  signal?: AbortSignal;
  body?: unknown;
  revision?: number;
  key?: string;
}): Promise<T> {
  const command = options?.body !== undefined;
  const headers = new Headers({ Accept: "application/json" });
  if (command) {
    headers.set("Content-Type", "application/json");
    headers.set("If-Match", `"${options.revision}"`);
    headers.set("Idempotency-Key", options.key ?? "");
  }
  const response = await fetcher(`/api/v1/people${path}`, {
    method: command ? "POST" : "GET", headers, signal: options?.signal, credentials: "same-origin",
    body: command ? JSON.stringify(options.body) : undefined,
  });
  const body = await response.json();
  if (!response.ok) throw new PeopleError(response.status, body.code, body.detail, body.correlation_id);
  return body as T;
}

type Load<T> =
  | { kind: "loading" }
  | { kind: "ready"; value: T }
  | { kind: "error"; error: unknown };

export function usePeopleQuery<T>(fetcher: typeof fetch, path: string) {
  const [result, setResult] = useState<Load<T>>({ kind: "loading" });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    peopleRequest<T>(fetcher, path, { signal: controller.signal })
      .then((value) => { if (!controller.signal.aborted) setResult({ kind: "ready", value }); })
      .catch((error: unknown) => { if (!controller.signal.aborted) setResult({ kind: "error", error }); });
    return () => controller.abort();
  }, [fetcher, path, tick]);
  return { result, refresh: () => setTick((value) => value + 1) };
}

export function formatTime(value: string | null): string {
  return value ? new Date(value).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" }) : "—";
}
