import { CommandAttempts, type CommandIntent } from "./CommandAttempts";

export const kinds = { annual: "年度", project: "專案" };
export const planStates = { draft: "待範圍核定", fieldwork: "取證中", evidence_ready: "證據已封存", reported: "報告已留存" };
export const findingStates = { open: "待改善", submitted: "待獨立複查", returned: "退回補正", closed: "已結案" };
export const severities = { low: "低", medium: "中", high: "高", critical: "重大" };
export const units = { finance: "財會", customer_service: "客服" };
export const evidenceStatuses = { supplemental_explanation: "補充說明", original_not_found: "明示原紀錄不存在" };
export const accessRequestStates = { pending: "待核定", approve: "已核准", reject: "已駁回" };
export const missingEvidenceStatuses = { not_found: "不存在", incomplete: "不完整", unavailable: "暫無法取得" };
export const outcomes = { success: "成功", failed: "失敗", denied: "拒絕" };
export const sources = {
  invoice: "應收", payment: "收款", settlement_import: "結算匯入", reconciliation_item: "對帳項目",
  revenue_run: "收入認列", refund: "退款", accounting_export: "會計匯出", control_exception: "內控例外",
  evidence_export: "證據匯出", research_report: "研究報告", publication_batch: "發布批次",
  member_portfolio: "會員投資組合", customer_profile: "客戶主檔", subscription_contract: "訂閱契約",
  aml_case: "AML 案件", access_role: "權限角色", compliance_rule: "法遵制度",
};
export type Scope = { aggregate_type: keyof typeof sources; aggregate_id: string };
export type Source = Scope & {
  id: string; occurred_at: string; action: string; outcome: keyof typeof outcomes;
  classification: "internal" | "aml_restricted";
};
export type SourcePage = { items: Source[]; next_cursor: string | null };
export type Snapshot = Source & {
  actor_id: string | null; correlation_id: string; evidence_asset_ids: string[];
  before_sha256: string | null; after_sha256: string | null; source_sha256: string; captured_at: string;
};
export type Sample = {
  id: string; source: Source; source_sha256: string; captured_by: string; captured_at: string;
  selection_reason: string; collection_minutes: number;
};
export type MissingEvidenceItem = {
  kind: string; status: keyof typeof missingEvidenceStatuses; note?: string;
};
export type Paper = {
  id: string; title: string; procedure: string; conclusion: string; sample_ids: string[];
  requested_owner_id?: string; control_precedence_verified?: boolean; limitations?: string; missing_evidence?: MissingEvidenceItem[];
  created_by: string; created_at: string;
};
export type Finding = {
  id: string; title: string; description: string; severity: keyof typeof severities; due_on: string; responsible_unit: keyof typeof units;
  owner_id: string; state: keyof typeof findingStates;
  related_plan_id?: string; related_finding_id?: string;
  effective_due_on?: string; original_overdue?: boolean; effective_overdue?: boolean;
  extensions?: ExtensionEntry[];
  submissions: Array<{
    id: string; summary: string; evidence_text: string; actor_id: string; at: string; sha256: string;
    root_cause?: string; corrective_actions?: string[]; evidence_asset_ids?: string[];
    control_period_start?: string; control_period_end?: string;
  }>;
  reviews: Array<{
    decision: "return" | "close"; submission_sha256: string; note: string; actor_id: string; at: string;
    unmet_conditions?: string[]; recheck_sample_ids?: string[];
  }>;
};
export type PlanReturnEntry = {
  id: string; actor_id: string; at: string; scope_sha256: string; note: string;
};
export type PopulationGapEntry = {
  id: string; at: string; actor_id: string; code: string;
  missing_scopes?: Plan["scopes"];
  missing_outcomes: Array<keyof typeof outcomes>;
  outcome_counts: Record<string, number>;
  source_version: string | null; note: string; sha256: string;
};
export type PopulationBasis = {
  plan_id: string; version: number; state: keyof typeof planStates; policy_status: "TBD";
  population: Record<string, unknown> | null;
  sample_lock: Record<string, unknown> | null;
  population_gaps: PopulationGapEntry[];
};
export type AccessRequestEntry = {
  id: string; applicant_id: string; at: string; purpose: "internal_audit"; scope: "restricted_aml";
  reason: string; state: keyof typeof accessRequestStates; sha256: string;
  decision: { decision: "approve" | "reject"; note: string; actor_id: string; at: string; request_sha256: string } | null;
};
export type AccessRequestList = {
  plan_id: string; version: number; access_requests: AccessRequestEntry[];
};
export type ExtensionDeadlines = {
  due_on: string;
  effective_due_on: string;
  original_overdue: boolean;
  effective_overdue: boolean;
};
export type ExtensionDecision = ExtensionDeadlines & {
  decision: "approve" | "reject";
  note: string;
  actor_id: string;
  at: string;
  request_sha256: string;
};
export type ExtensionEntry = ExtensionDeadlines & {
  id: string;
  actor_id: string;
  at: string;
  reason: string;
  interim_controls: string;
  residual_risk: string;
  requested_due_on: string;
  sha256: string;
  decision: ExtensionDecision | null;
};
export type FindingExtensions = ExtensionDeadlines & {
  plan_id: string;
  version: number;
  finding_id: string;
  state: keyof typeof findingStates;
  pending_id: string | null;
  extensions: ExtensionEntry[];
  policy_status: "TBD";
};
export type FindingExtensionReceipt = { extension: FindingExtensions };
export type WorkpaperResponseEntry = {
  id: string;
  actor_id: string;
  responsible_unit: keyof typeof units;
  at: string;
  explanation: string;
  evidence_status: keyof typeof evidenceStatuses;
  workpaper_sha256: string;
  sha256: string;
};
export type WorkpaperResponses = {
  plan_id: string;
  version: number;
  workpaper_id: string;
  plan_state: keyof typeof planStates;
  responses: WorkpaperResponseEntry[];
};
export type WorkpaperResponseReceipt = { workpaper_responses: WorkpaperResponses };
export type Assignment = Finding & { response_workpaper_id?: string; requested_evidence?: string[]; plan_id: string; version: number };
export type PlanSummary = {
  id: string; version: number; title: string; kind: keyof typeof kinds;
  state: keyof typeof planStates; lead_id: string; reviewer_id: string;
};
type Effort = { collection_minutes: number; elapsed_seconds: number };
export type Plan = PlanSummary & {
  tenant_id: string;
  objective: string; period_start: string; period_end: string; scopes: Scope[]; scope_sha256: string; created_at: string;
  legal_entity?: string; sampling_method?: string; resources?: string; schedule?: string; exclusion_reason?: string;
  supersedes_plan_id?: string; resource_impact?: string;
  policy_status: "TBD"; allowed_actions: string[];
  approval: { actor_id: string; at: string; scope_sha256: string; note: string } | null;
  approval_returns?: PlanReturnEntry[];
  population_gaps?: PopulationGapEntry[];
  access_requests?: AccessRequestEntry[];
  samples: Sample[]; workpapers: Paper[]; findings: Array<Finding & { workpaper_id: string }>;
  evidence_pack: (Effort & { sha256: string; sample_ids: string[]; ready_at: string; note: string }) | null;
  report_deliveries?: Array<{
    id: string; report_id: string; report_sha256: string; channel: "board" | "filing"; stage: "sent" | "received";
    asset_id: string; reference: string; actor_id: string; at: string; sha256: string;
  }>;
  report_history?: Array<NonNullable<Plan["report"]>>;
  report: (Effort & {
    due_start?: string; due_end?: string; due_count?: number; interim?: boolean;
    id: string; issued_at: string; issued_by: string; sample_ids: string[]; workpaper_ids: string[]; finding_ids: string[];
    scope_sha256: string; evidence_pack_sha256: string; report_sha256: string; note: string;
    overdue_count?: number; extended_count?: number; on_time_closed_count?: number;
    on_time_rate?: string | null; recurrence_count?: number; recurrence_rate?: string | null;
    residual_high_risk_count?: number; policy_status?: "TBD";
  }) | null;
};
export type DirectoryActor = { id: string; label: string; responsible_unit: keyof typeof units | null };
export type Workspace = {
  service_referral_tenant_id?: string;
  evidence_requests?: Array<Pick<Assignment, "plan_id" | "version" | "response_workpaper_id" | "requested_evidence">>;
  access_inbox?: AccessRequestList[];
  plans: PlanSummary[]; assignments: Assignment[]; reviewers: DirectoryActor[]; owners: DirectoryActor[]; next_cursor: string | null;
};

// A source page has no population proof. Recovery reuses the workbench's
// read-only refresh to fetch the current plan, permissions and eligible sources.
const samplingProblems: Record<string, string> = {
  AUDIT_RESTRICTED_ACCESS_REQUIRED: "核定範圍含受限紀錄，無法確認完整母體。請至 S20.2 申請限目的調閱，核准後重試。",
  AUDIT_POPULATION_UNVERIFIED: "母體尚未核實。請資料責任人核對來源版本、截止時點與完整性證明。",
  AUDIT_POPULATION_SCOPE_GAP: "母體未涵蓋全部核定主體。請資料責任人依核定範圍與期間補足來源。",
  AUDIT_POPULATION_OUTCOME_GAP: "母體缺少成功或失敗紀錄。請資料責任人核對並補足各類結果。",
  AUDIT_POPULATION_INVALID_PAGE: "無法核對母體來源頁的內容或順序。請資料責任人檢查分頁與資料時點。",
  AUDIT_SAMPLING_POLICY_REQUIRED: "抽樣政策尚未設定或設定無效。請主辦確認適用的抽樣規則。",
  AUDIT_POPULATION_INSUFFICIENT: "母體筆數不足以按規則抽樣。請核對來源範圍與抽樣數量。",
  AUDIT_SOURCE_NOT_SELECTED: "此事件不在抽樣規則選出的名單內。請核對選樣依據。",
  AUDIT_POPULATION_CHANGED: "母體來源或抽樣依據已變更。請保留原選樣紀錄，在 S20.1 建立變更版本，重新核定、申請調閱並抽樣。",
  AUDIT_SELECTION_INCOMPLETE: "選樣未齊，無法鎖定樣本。請核對規則指定的事件及已保存的樣本。",
  AUDIT_SAMPLE_CHANGED: "樣本與原始證據不符，無法鎖定樣本。請核對原件與快照。",
  AUDIT_SAMPLE_REQUIRED: "尚無樣本，無法封存證據包。請先核對選樣紀錄。",
  AUDIT_EVIDENCE_PACK_CAPACITY: "證據包已達樣本上限。請主辦核對抽樣規則與已選樣本。",
  AUDIT_SAMPLE_EXISTS: "此證據已選樣。請核對已保存的樣本。",
  AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE: "找不到核定範圍內的來源事件。請核對主體與期間。",
};
const problems: Record<string, string> = {
  AUDIT_SERVICE_SOURCE_FORBIDDEN: "目前沒有查閱這筆服務事件的權限。",
  AUDIT_SERVICE_REFERRAL_NOT_FOUND: "查無轉介或已無權查閱。",
  AUDIT_SERVICE_REFERRAL_SOURCE_NOT_FOUND: "查無原案件事件或已無權查閱。",
  AUDIT_REFERRAL_STATE_CONFLICT: "轉介已判定，請重讀原紀錄。",
  AUDIT_REFERRAL_PAYLOAD_CONFLICT: "來源內容與原收件不符，請核對事件。",
  AUDIT_SERVICE_SOURCE_INVALID: "來源事件資料不完整，請重新查詢。",
  AUDIT_SERVICE_SOURCE_UNAVAILABLE: "來源事件暫時無法確認，請稍後重查。",
  AUDIT_REFERRAL_CUTOVER_INCOMPLETE: "歷史事件識別碼仍待核對，暫停收件。",
  AUTHENTICATION_REQUIRED: "請先切換至授權身分。",
  AUTHORIZATION_DENIED: "此作業超出目前身分的權限。",
  STALE_AGGREGATE_VERSION: "資料已更新。請重新載入，核對最新版本後再提交。",
  AUDIT_SCOPE_APPROVAL_REQUIRED: "請先由指定複查員核定範圍，再重新載入計畫。",
  AUDIT_PROVIDER_UNAVAILABLE: "稽核服務暫時無法使用，請稍後重新載入。",
  AUDIT_EVIDENCE_UNAVAILABLE: "暫時無法取得來源證據，請稍後重新載入。",
  AUDIT_LEAD_REQUIRED: "只有計畫主辦可執行此作業。請重新載入並核對權限。",
  AUDIT_STAFF_REQUIRED: "請使用有稽核權限的員工身分重新載入。",
  AUDIT_LEGACY_SCOPE_CONFLICT: "舊版草案留有已移除主體，無法核定。請保留原稿並以新計畫重新送核。",
  AUDIT_PLAN_DETAILS_REQUIRED: "請退回主查補齊法人、抽樣方法、資源、排程與排除理由。",
  AUDIT_PLAN_NOT_FOUND: "找不到計畫或已無權檢視，請重新載入工作區。",
  AUDIT_STATE_CONFLICT: "計畫目前的狀態不允許此作業。請重新載入並核對最新狀態。",
  AUDIT_FINDING_STATE_CONFLICT: "缺失目前的狀態不允許此作業。",
  AUDIT_INDEPENDENT_REVIEW_REQUIRED: "須由計畫指定的獨立內稽複查。",
  AUDIT_REMEDIATION_HASH_MISMATCH: "補正證據已更新，請重新載入。",
  AUDIT_DELIVERY_SEQUENCE_INVALID: "送件與收件狀態不符，請重讀報告回執。",
  AUDIT_REPORT_HASH_MISMATCH: "報告摘要不符，請重讀報告版本。",
  AUDIT_REPORT_NOT_READY: "請確認證據已封存、每筆樣本都有底稿、所有缺失均已獨立結案。",
  AUDIT_PERIOD_INVALID: "結束日須晚於起始日。",
  AUDIT_FINDING_NOT_FOUND: "找不到缺失或已無權檢視，請重新載入工作區。",
  AUDIT_WORKPAPER_NOT_FOUND: "找不到查核底稿或已無權檢視，請重新載入工作區。",
  AUDIT_EXTENSION_PENDING: "此缺失已有待核定的展延申請，請先查詢展延紀錄並等待核定。",
  AUDIT_EXTENSION_DECIDED: "此展延申請已完成核定，請重新查詢展延紀錄。",
  AUDIT_EXTENSION_NOT_FOUND: "找不到指定的展延申請，請重新查詢展延紀錄。",
  AUDIT_EXTENSION_DUE_DATE_INVALID: "申請新期限須晚於目前有效期限且不得早於今日（UTC）。",
  AUDIT_OPERATING_PROOF_REQUIRED: "改善提交缺少根因、措施、控制期間或有效的新控制運作證明，獨立複查不得結案，請退回並列出未滿足條件。",
  AUDIT_POPULATION_COMPLETE: "目前母體已完整且符合抽樣規則，無須登記缺口。",
  AUDIT_ACCESS_APPROVER_REQUIRED: "須由具法遵主管權限且非申請人與非計畫主查者核定限目的調閱。",
  AUDIT_ACCESS_REQUEST_PENDING: "此範圍已有待核定的調閱申請，請等候核定結果。",
  AUDIT_ACCESS_REQUEST_DECIDED: "此調閱申請已完成核定，請重新查詢調閱歷程。",
  AUDIT_ACCESS_REQUEST_NOT_FOUND: "找不到指定的調閱申請，請重新查詢調閱歷程。",
  AUDIT_REQUIRED_TEXT: "必填文字欄位不可僅填空白，請補齊後再送出。",
  AUDIT_INVALID_REQUEST: "送出內容未符合契約格式，請核對欄位後再試。",
  IDEMPOTENCY_PAYLOAD_CONFLICT: "同一請求識別鍵已用於不同內容，請核對原始紀錄。",
  AUDIT_PERSISTENCE_UNAVAILABLE: "稽核儲存服務暫時無法完成寫入，請稍後核對紀錄。",
};
export const recheckHint = "請選取最新改善提交後至複查時點的事件，排除複查員本人產生的事件。無樣本缺件底稿只接受核定主體的非讀取事件。有樣本時限原主體或同類型、同動作的內部新案件。讀取樣本只接受可識別的他人同動作讀取，寫入樣本只接受非讀取事件。";
// Only these fixed S20.3 validation hints are safe to show for a generic 422.
const remediationHints = new Set([
  "控制運作期間須依序填寫，限缺失建立日至提交當日（UTC）。",
  recheckHint,
]);

export class AuditReadError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export const referralStates = { pending_triage: "待判定", linked_finding: "已連結缺失", rejected: "不接受" };
export type ReferralSource = {
  case_id: string; source_event_id: string; source_event_id_origin: "m13_event_id" | "derived_query_shim";
  action: "escalated" | "reopened"; reason_code: string | null; occurred_at: string; restricted: boolean;
  case_version: number | null; observed_case_version: number; evidence_asset_ids: string[];
};
export type Referral = {
  id: string; tenant_id: string; state: keyof typeof referralStates; source: ReferralSource; version: number;
  visibility: "standard" | "restricted_neutral"; linked_plan_id: string | null; linked_finding_id: string | null;
  decision: null | { outcome: string; rejection_reason?: string; materiality_rationale?: string };
  finding_status: null | { finding_state: keyof typeof findingStates | null; effective_due_on?: string };
  history: { state: keyof typeof referralStates; at: string }[]; policy_status: "TBD";
};
export type Inspection = {
  case_id: string; source_status: "available" | "pending_verification";
  candidates: ReferralSource[] | null; referrals: Referral[];
};
export type ReferralDecision = { plan_id: string; finding_id: string; materiality_rationale: string }
  | { rejection_reason: string };

async function unpack<T>(response: Response): Promise<T> {
  if (response.ok) return response.json() as Promise<T>;
  const body = await response.json().catch(() => ({})) as { code?: string; detail?: string; correlation_id?: string };
  const code = body.code ?? String(response.status);
  let text = problems[code] ?? (typeof body.detail === "string" && body.detail ? body.detail : code);
  if (response.status === 422 && code === "AUDIT_INVALID_REQUEST" && body.detail && remediationHints.has(body.detail)) {
    text = body.detail;
  } else if (response.status === 403 && code === "AUDIT_EVIDENCE_UNAVAILABLE") {
    text = "目前沒有讀取來源證據的權限。請確認授權後再重新載入。";
  } else if (Object.hasOwn(samplingProblems, code)) {
    const detail = code === "AUDIT_POPULATION_OUTCOME_GAP" && typeof body.detail === "string"
      && body.detail && body.detail !== code && !/^[A-Z0-9_]+$/.test(body.detail)
      ? `${body.detail}。` : "";
    text = `${samplingProblems[code]}${detail}確認後請按「重新載入」核對計畫。`;
  }
  throw new AuditReadError(response.status, body.correlation_id ? `${text}（${body.correlation_id}）` : text);
}

export class AuditApi {
  readonly attempts = new CommandAttempts();

  constructor(private readonly fetcher: typeof fetch) {}

  get<T>(path: string, signal?: AbortSignal) {
    return this.fetcher(`/api/v1/audit${path}`, { signal }).then(unpack<T>);
  }

  inspectCase(id: string, signal: AbortSignal) {
    return this.get<Inspection>(`/service-cases/${encodeURIComponent(id)}/referrals`, signal);
  }

  referrals(signal: AbortSignal, state = "", caseId = "") {
    const query = new URLSearchParams();
    if (state) query.set("state", state);
    if (caseId) query.set("case_id", caseId);
    return this.get<{ items: Referral[] }>("/service-referrals" + (query.size ? "?" + query : ""), signal);
  }

  referral(id: string, signal: AbortSignal) {
    return this.get<Referral>(`/service-referrals/${encodeURIComponent(id)}`, signal);
  }

  findingReferrals(plan: string, finding: string, signal: AbortSignal) {
    return this.get<{ plan_id: string; finding_id: string; referrals: Referral[] }>(
      `/plans/${plan}/findings/${finding}/service-referrals`, signal);
  }

  receiveReferral(source: ReferralSource, tenantId: string) {
    return this.post<Referral>("/service-referrals",
      { case_id: source.case_id, source_event_id: source.source_event_id },
      { label: "接收轉介", tenantId, scope: "request" });
  }

  decideReferral(row: Referral, body: ReferralDecision) {
    const accept = "plan_id" in body;
    return this.post<Referral>(`/service-referrals/${row.id}/${accept ? "accept" : "reject"}`, body,
      { label: accept ? "連結缺失" : "不接受", tenantId: row.tenant_id, scope: "target" }, row.version);
  }

  post<T>(path: string, data: Record<string, unknown>, command: CommandIntent, version?: number) {
    return this.send<T>("POST", path, data, command, version);
  }

  patch<T>(path: string, data: Record<string, unknown>, command: CommandIntent, version?: number) {
    return this.send<T>("PATCH", path, data, command, version);
  }

  private async send<T>(method: "POST" | "PATCH", path: string, data: Record<string, unknown>,
                        command: CommandIntent, version?: number) {
    const attempt = this.attempts.begin(path, data, version, command);
    const headers: Record<string, string> = { "Content-Type": "application/json", "Idempotency-Key": attempt.key };
    if (attempt.version !== undefined) headers["If-Match"] = `"${attempt.version}"`;
    let response: Response | undefined;
    try {
      response = await this.fetcher(`/api/v1/audit${path}`, { method, headers, body: attempt.body });
      const result = await unpack<T>(response);
      const replayed = response.headers.get("Idempotency-Replayed");
      // A retry can commit for the first time only at the original version.
      // Across versions, only the command store's replay proves the result.
      const confirmed = replayed === "true" || (replayed === "false" && attempt.version === version);
      if ((attempt.retry && !confirmed) || ![200, 201].includes(response.status)
        || !matchesReceipt(path, result, attempt.version, command.tenantId, data, method)) throw new Error();
      attempt.finish("success");
      return result;
    } catch (failure) {
      if (response && response.status >= 400 && response.status < 500 && response.status !== 408) {
        attempt.finish("rejected");
        throw failure;
      }
      attempt.finish("unknown");
      throw new Error(command.scope === "target" && !response
        ? "回應遺失" : "送出結果未知。請先按「重新載入」核對原紀錄，避免重複送出。");
    }
  }
}

// A successful HTTP status alone does not establish which record was saved.
function matchesReceipt(path: string, result: unknown, version: number | undefined,
  tenantId: string | undefined, data: Record<string, unknown>, method: "POST" | "PATCH" = "POST") {
  const [, , planId, segment, findingId, action, extensionId, subAction] = path.split("/");
  const expected = (version ?? 0) + 1;
  if (path === "/service-referrals" || path.startsWith("/service-referrals/")) {
    const saved = result as Referral;
    if (!tenantId || saved?.tenant_id !== tenantId || saved.version !== expected || !saved.id
      || saved.policy_status !== "TBD" || !saved.source || !Array.isArray(saved.history)) return false;
    if (!planId) return saved.source.case_id === data.case_id && saved.source.source_event_id === data.source_event_id
      && saved.state === "pending_triage";
    if (saved.id !== planId || saved.decision?.outcome !== saved.state) return false;
    const hidden = saved.visibility === "restricted_neutral" && saved.source.restricted;
    if (segment === "accept") return saved.state === "linked_finding" && saved.linked_plan_id === data.plan_id
      && saved.linked_finding_id === data.finding_id && (hidden || saved.decision.materiality_rationale === data.materiality_rationale);
    return segment === "reject" && saved.state === "rejected" && (hidden || saved.decision.rejection_reason === data.rejection_reason);
  }
  if (segment === "access-requests" && Boolean(findingId) && action === "decision") {
    const saved = result as AccessRequestList;
    const entry = saved?.access_requests?.find((row) => row.id === findingId);
    return Boolean(
      saved && saved.plan_id === planId && saved.version === expected
      && entry && entry.decision?.decision === data.decision && entry.decision?.note === data.note,
    );
  }
  if (segment === "findings" && action === "extensions") {
    const saved = (result as { extension?: FindingExtensions })?.extension;
    if (!saved || saved.plan_id !== planId || saved.finding_id !== findingId || saved.version !== expected
      || !Array.isArray(saved.extensions) || saved.policy_status !== "TBD"
      || typeof saved.original_overdue !== "boolean" || typeof saved.effective_overdue !== "boolean") {
      return false;
    }
    if (!extensionId && !subAction) {
      const entry = saved.extensions.at(-1);
      return saved.due_on === entry?.due_on && saved.effective_due_on === entry.effective_due_on
        && typeof saved.pending_id === "string" && saved.pending_id.length > 0
        && entry.id === saved.pending_id && entry.decision === null
        && typeof entry.sha256 === "string" && entry.sha256.length > 0
        && entry.reason === data.reason && entry.interim_controls === data.interim_controls
        && entry.residual_risk === data.residual_risk && entry.requested_due_on === data.requested_due_on;
    }
    if (extensionId && subAction === "decision") {
      const entry = saved.extensions.find(row => row.id === extensionId);
      const decision = entry?.decision;
      if (saved.pending_id !== null || !entry || !decision || saved.due_on !== entry.due_on || decision.decision !== data.decision
        || decision.note !== data.note || decision.request_sha256 !== entry.sha256) {
        return false;
      }
      return data.decision === "approve"
        ? saved.effective_due_on === entry.requested_due_on
        : saved.effective_due_on === decision.effective_due_on;
    }
    return false;
  }
  if (segment === "workpapers" && Boolean(findingId) && action === "responses") {
    const saved = (result as { workpaper_responses?: WorkpaperResponses })?.workpaper_responses;
    const entry = saved?.responses?.at(-1);
    const expectedStatus = data.evidence_status ?? "supplemental_explanation";
    return Boolean(
      saved && saved.plan_id === planId && saved.workpaper_id === findingId && saved.version === expected
      && Array.isArray(saved.responses) && entry
      && typeof entry.id === "string" && entry.id.length > 0
      && typeof entry.sha256 === "string" && entry.sha256.length > 0
      && typeof entry.workpaper_sha256 === "string" && entry.workpaper_sha256.length > 0
      && entry.explanation === data.explanation && entry.evidence_status === expectedStatus,
    );
  }
  if (action === "remediation") {
    const row = (result as { finding?: Assignment })?.finding;
    const submission = row?.submissions?.at(-1);
    return row?.plan_id === planId && row?.id === findingId && row?.version === expected && row.state === "submitted"
      && submission?.summary === data.summary && submission?.evidence_text === data.evidence_text;
  }
  const saved = result as Plan;
  if (segment === "amendments") {
    return Boolean(saved?.id && saved.id !== planId && saved.version === 1 && saved.state === "draft"
      && saved.supersedes_plan_id === planId && saved.resource_impact === data.resource_impact
      && (!tenantId || saved.tenant_id === tenantId));
  }
  if (!saved?.id || (planId && saved.id !== planId) || saved.version !== expected
    || (tenantId && saved.tenant_id !== tenantId) || !Array.isArray(saved.allowed_actions)
    || !Array.isArray(saved.samples) || !Array.isArray(saved.workpapers)
    || !Array.isArray(saved.findings) || !Array.isArray(saved.scopes)) return false;
  if (!segment) {
    return saved.state === "draft" && saved.title === data.title && saved.reviewer_id === data.reviewer_id
      && (method !== "PATCH" || saved.objective === data.objective);
  }
  if (segment === "approval") {
    return data.decision === "return"
      ? saved.state === "draft" && saved.approval_returns?.at(-1)?.note === data.note
      : saved.approval?.note === data.note;
  }
  if (segment === "population-gaps") return saved.population_gaps?.at(-1)?.note === data.note;
  if (segment === "access-requests") return saved.access_requests?.at(-1)?.reason === data.reason;
  if (segment === "report-deliveries") {
    const entry = saved.report_deliveries?.at(-1);
    return Boolean(entry && entry.report_id === data.report_id && entry.report_sha256 === data.report_sha256
      && entry.stage === data.stage && entry.channel === data.channel && entry.reference === data.reference
      && entry.asset_id === data.asset_id);
  }
  if (segment === "reports") {
    const report = data.interim ? saved.report_history?.at(-1) : saved.report;
    return saved.state === (data.interim ? "evidence_ready" : "reported")
      && report?.note === data.note && Boolean(report?.interim) === Boolean(data.interim)
      && (!data.due_start || (report?.due_start === data.due_start && report?.due_end === data.due_end));
  }
  if (segment === "workpapers") {
    const paper = saved.workpapers.at(-1);
    return paper?.requested_owner_id === data.requested_owner_id && paper?.title === data.title && paper?.procedure === data.procedure && paper?.conclusion === data.conclusion
      && JSON.stringify(paper?.sample_ids) === JSON.stringify(data.sample_ids);
  }
  if (segment === "findings" && !findingId) {
    const row = saved.findings.at(-1);
    return row?.owner_id === data.owner_id && row?.workpaper_id === data.workpaper_id && row?.title === data.title;
  }
  if (segment === "findings" && action === "recurrence") {
    const row = saved.findings.at(-1);
    return row?.related_finding_id === findingId && row?.title === data.title && row?.state === "open";
  }
  if (action === "review") {
    const review = saved.findings.find(row => row.id === findingId)?.reviews.at(-1);
    return review?.submission_sha256 === data.submission_sha256 && review?.decision === data.decision && review?.note === data.note
      && JSON.stringify(review?.recheck_sample_ids) === JSON.stringify(data.recheck_sample_ids);
  }
  return true;
}
