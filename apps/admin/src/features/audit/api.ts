export const kinds = { annual: "年度", project: "專案" };
export const planStates = { draft: "待範圍核定", fieldwork: "取證中", evidence_ready: "證據已封存", reported: "報告已留存" };
export const findingStates = { open: "待改善", submitted: "待獨立複查", returned: "退回補正", closed: "已結案" };
export const severities = { low: "低", medium: "中", high: "高", critical: "重大" };
export const units = { finance: "財會", customer_service: "客服" };
export const outcomes = { success: "成功", failed: "失敗", denied: "拒絕" };
export const sources = {
  invoice: "應收", payment: "收款", settlement_import: "結算匯入", reconciliation_item: "對帳項目",
  revenue_run: "收入認列", refund: "退款", accounting_export: "會計匯出", control_exception: "內控例外",
  evidence_export: "證據匯出",
};
export type Scope = { aggregate_type: keyof typeof sources; aggregate_id: string };
export type Source = Scope & { id: string; occurred_at: string; action: string; outcome: keyof typeof outcomes; classification: "internal" };
export type SourcePage = { items: Source[]; next_cursor: string | null };
export type Snapshot = Source & {
  actor_id: string | null; correlation_id: string; evidence_asset_ids: string[];
  before_sha256: string | null; after_sha256: string | null; source_sha256: string; captured_at: string;
};
export type Sample = {
  id: string; source: Source; source_sha256: string; captured_by: string; captured_at: string;
  selection_reason: string; collection_minutes: number;
};
export type Paper = {
  id: string; title: string; procedure: string; conclusion: string; sample_ids: string[];
  created_by: string; created_at: string;
};
export type Finding = {
  id: string; title: string; description: string; severity: keyof typeof severities; due_on: string; responsible_unit: keyof typeof units;
  owner_id: string; state: keyof typeof findingStates; submissions: Array<{
    id: string; summary: string; evidence_text: string; actor_id: string; at: string; sha256: string;
  }>; reviews: Array<{ decision: "return" | "close"; submission_sha256: string; note: string; actor_id: string; at: string }>;
};
export type Assignment = Finding & { plan_id: string; version: number };
export type PlanSummary = {
  id: string; version: number; title: string; kind: keyof typeof kinds;
  state: keyof typeof planStates; lead_id: string; reviewer_id: string;
};
type Effort = { collection_minutes: number; elapsed_seconds: number };
export type Plan = PlanSummary & {
  objective: string; period_start: string; period_end: string; scopes: Scope[]; scope_sha256: string; created_at: string;
  policy_status: "TBD"; allowed_actions: string[];
  approval: { actor_id: string; at: string; scope_sha256: string; note: string } | null;
  samples: Sample[]; workpapers: Paper[]; findings: Array<Finding & { workpaper_id: string }>;
  evidence_pack: (Effort & { sha256: string; sample_ids: string[]; ready_at: string; note: string }) | null;
  report: (Effort & {
    id: string; issued_at: string; issued_by: string; sample_ids: string[]; workpaper_ids: string[]; finding_ids: string[];
    scope_sha256: string; evidence_pack_sha256: string; report_sha256: string; note: string;
  }) | null;
};
export type DirectoryActor = { id: string; label: string; responsible_unit: keyof typeof units | null };
export type Workspace = {
  plans: PlanSummary[]; assignments: Assignment[]; reviewers: DirectoryActor[]; owners: DirectoryActor[]; next_cursor: string | null;
};

const problems: Record<string, string> = {
  AUTHENTICATION_REQUIRED: "請先切換至授權身分。",
  AUTHORIZATION_DENIED: "此作業超出目前身分的權限。",
  STALE_AGGREGATE_VERSION: "資料已更新。請重新載入，核對最新版本後再提交。",
  AUDIT_SCOPE_APPROVAL_REQUIRED: "請先由指定複查員核定範圍。",
  AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE: "找不到核准範圍內的來源事件。",
  AUDIT_SAMPLE_EXISTS: "此證據已選樣。",
  AUDIT_STATE_CONFLICT: "計畫目前的狀態不允許此作業。",
  AUDIT_FINDING_STATE_CONFLICT: "缺失目前的狀態不允許此作業。",
  AUDIT_INDEPENDENT_REVIEW_REQUIRED: "須由計畫指定的獨立內稽複查。",
  AUDIT_REMEDIATION_HASH_MISMATCH: "補正證據已更新，請重新載入。",
  AUDIT_REPORT_NOT_READY: "請確認證據已封存、每筆樣本都有底稿、所有缺失均已獨立結案。",
  AUDIT_PERIOD_INVALID: "結束日須晚於起始日。",
};
async function unpack<T>(response: Response): Promise<T> {
  if (response.ok) return response.json() as Promise<T>;
  const body = await response.json().catch(() => ({})) as { code?: string; detail?: string; correlation_id?: string };
  const code = body.code ?? String(response.status);
  const text = problems[code] ?? (typeof body.detail === "string" && body.detail ? body.detail : code);
  throw new Error(body.correlation_id ? `${text}（${body.correlation_id}）` : text);
}

export class AuditApi {
  constructor(private readonly fetcher: typeof fetch) {}

  get<T>(path: string, signal?: AbortSignal) {
    return this.fetcher(`/api/v1/audit${path}`, { signal }).then(unpack<T>);
  }

  post<T>(path: string, data: object, key: string, version?: number) {
    const headers: Record<string, string> = { "Content-Type": "application/json", "Idempotency-Key": key };
    if (version !== undefined) headers["If-Match"] = `"${version}"`;
    return this.fetcher(`/api/v1/audit${path}`, { method: "POST", headers, body: JSON.stringify(data) }).then(unpack<T>);
  }
}
