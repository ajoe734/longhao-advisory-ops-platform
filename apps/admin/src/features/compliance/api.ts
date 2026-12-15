export const purposes = { advertisement: "廣告", event: "活動" };
export const audiences = { public: "一般公眾", prospects: "潛在客戶", members: "會員" };
export const channels = { website: "網站", email: "電子郵件", social: "社群", event: "活動現場", print: "印刷品" };
export const services = {
  existing_services: "既有服務",
  model_signal_subscription: "模型組合訊號訂閱",
  dedicated_member_portfolio: "親帶會員專屬 Portfolio",
};
export const documents = { business_plan_v25: "營業計畫 v25", internal_control: "內部管理制度", contract: "服務契約", disclosure: "對客揭露" };
export const states = {
  draft: "草稿", submitted: "待法遵覆核", returned: "退回補正", approved: "合成核准",
  superseded: "已被新版取代", withdrawn: "已撤回",
};
export type Evidence = { asset_id: string; sha256: string; label: string };
export type Decision = { decision: "approve" | "return" | "withdraw"; actor_id: string; at: string; reason: string; evidence: Evidence };
type Revision = { revision: number; revision_sha256: string; state: keyof typeof states; created_at: string; created_by: string; effective_at: string | null };
export type Variant = Revision & {
  title: string; purpose: keyof typeof purposes; audience: keyof typeof audiences;
  channel: keyof typeof channels; service_scope: keyof typeof services; source_ref: string;
  content: string; content_evidence: Evidence; submitted_at: string | null; decisions: Decision[];
};
export type Use = Pick<Variant, "revision" | "revision_sha256" | "purpose" | "audience" | "channel" | "source_ref"> & {
  id: string; placement_ref: string; used_at: string; actor_id: string; evidence: Evidence; approval_evidence: Evidence;
  policy_versions: Array<{ document: keyof typeof documents; revision: number; revision_sha256: string }>;
  cost_twd_cents: number; opportunities: number; conversions: number; mode: "synthetic";
};
export type Material = {
  id: string; tenant_id: string; created_by: string; version: number; effective_revision: number | null; versions: Variant[]; uses: Use[]; allowed_actions: string[];
  metrics_by_source: Array<{
    source_ref: string; uses: number; first_used_at: string; last_used_at: string; cost_twd_cents: number;
    opportunities: number; conversions: number; conversion_rate_bps: number | null; cost_per_conversion_twd_cents: number | null;
  }>;
};
export type Queue = {
  items: Array<{ id: string; title: string; latest_revision: number; effective_revision: number | null; state: keyof typeof states }>;
  next_cursor: string | null;
};
export type PolicyVersion = Revision & {
  change_summary: string; applicability: string; system_impact: string; filing_note: string;
  document_evidence: Evidence; training_evidence: Evidence; filing_receipt: Evidence | null; decision: Decision | null;
};
export type PolicyLine = {
  service_scope: Exclude<keyof typeof services, "existing_services">; document: keyof typeof documents;
  baseline_source: string; gap: string; responsible_role: string; company_status: "TBD"; versions: PolicyVersion[];
};
export type PolicyBoard = {
  version: number; lines: PolicyLine[]; allowed_actions: string[];
  service_gates: { items: Array<{
    service_scope: PolicyLine["service_scope"]; company_status: "TBD" | "approved";
    customer_display_allowed: boolean; service_activation_allowed: boolean;
  }> };
};
export function target(row: Revision) {
  return { revision: row.revision, revision_sha256: row.revision_sha256 };
}

const problems: Record<string, string> = {
  AUTHENTICATION_REQUIRED: "請選擇有權限的身分。",
  AUTHORIZATION_DENIED: "目前身分沒有此操作權限。",
  STALE_AGGREGATE_VERSION: "資料已被其他作業更新，請重讀並核對版本。",
  COMPLIANCE_POLICY_REVIEW_REQUIRED: "須先完成此服務四類制度的合成覆核。",
  COMPLIANCE_EFFECTIVE_VERSION_REQUIRED: "只有目前有效的核准版本可使用。",
  COMPLIANCE_USE_EVIDENCE_REUSED: "已存在相同使用證據，請核對使用紀錄。",
  COMPLIANCE_EVIDENCE_UNAVAILABLE: "找不到可使用的合成證據，請確認資料分級。",
  COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE: "合成證據服務目前不可用。",
};
export class ComplianceError extends Error {
  constructor(readonly status: number, readonly code: string, readonly reference: string) {
    const message = problems[code] ?? `無法完成操作（HTTP ${status}）`;
    super(reference ? `${message}（${reference}）` : message);
  }
}

export function denied(error: unknown) {
  return error instanceof ComplianceError && [401, 403, 404].includes(error.status);
}

async function unpack<T>(response: Response): Promise<T> {
  const value = await response.json().catch(() => null);
  if (response.ok && response.status !== 202 && value !== null) return value as T;
  // A proxy can return an empty/non-JSON 412 or 403. Keep the HTTP status,
  // and never display raw transport errors or a server's request echo.
  throw new ComplianceError(response.status, value?.code ?? "",
    response.headers.get("X-Correlation-Id") ?? value?.correlation_id ?? "");
}

// App memoizes authorizedFetch for one identity. Keep that boundary across
// route remounts without copying credentials or using browser storage.
const sessions = new WeakMap<typeof fetch, object>();

export class ComplianceApi {
  readonly session: object;

  constructor(private readonly fetcher: typeof fetch) {
    this.session = sessions.get(fetcher) ?? {};
    sessions.set(fetcher, this.session);
  }

  get<T>(path: string, signal?: AbortSignal) {
    return this.fetcher(`/api/v1/compliance${path}`, { signal }).then(unpack<T>);
  }

  post<T>(path: string, body: string, key: string, version?: number) {
    const headers: Record<string, string> = { "Content-Type": "application/json", "Idempotency-Key": key };
    if (version !== undefined) headers["If-Match"] = `"${version}"`;
    return this.fetcher(`/api/v1/compliance${path}`, {
      method: "POST", headers, body,
    }).then(unpack<T>);
  }

  evidence(label: string, content: string) {
    return this.fetcher("/internal/platform/world/assets", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label, classification: "internal", content }),
    }).then(unpack<Evidence>);
  }
}
