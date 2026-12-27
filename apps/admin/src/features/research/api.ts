export type ReviewType = "professional" | "compliance";
export type Disposition = "approve" | "request_evidence" | "return" | "reject";
export type Instrument = { market: string; instrument_code: string; instrument_type: string };
export type Artifact = { id: string; filename: string; sha256: string; media_type: string; size_bytes: number };
export type Revision = {
  id: string; version: number; version_number: number; state: string; created_at: string; author_id: string;
  adoption?: { risks: string; audience: string; confirmed_at: string; digest: string };
  change_summary: string | null; publication_scope_pending: boolean; report_content_sha256: string;
  bundle_manifest_sha256: string; artifact: Artifact | null;
  decision_scope: {
    decision_case_id: string; event_id: string; event_sha256: string; portfolio_kind: "model" | "member";
    portfolio_ref: string; instrument: Pick<Instrument, "market" | "instrument_code">; data_at: string; decided_at: string;
  } | null;
  recommendation_version_ids: string[];
  channel_texts: Array<{ body: string; body_sha256: string; channel: string }>;
  reviews: Array<{
    id: string; review_type: ReviewType; decision: string; reviewer_id: string; reviewed_at: string;
    disposition: Disposition | null; note: string | null; checklist_result_asset_id: string;
  }>;
};
export type IssueSide = "analyst" | ReviewType;
export type IssueCategory = "source" | "assumption" | "figure" | "risk" | "conclusion" | "other";
export type IssueOwner = "analyst" | "research_ops";
export type Issue = {
  id: string; raised_as: IssueSide; category: IssueCategory; description: string; responsible_role: IssueOwner;
  version_id: string | null; version_number: number | null; state: "open" | "answered" | "resolved";
  rounds: Array<{ kind: "raised" | "answered" | "returned" | "resolved"; text: string; version_number: number | null; actor_id: string; at: string }>;
};
export type IssueInput = { category: IssueCategory; description: string; responsible_role: IssueOwner; issue_id?: string };
export type Topic = "figure" | "direction" | "source" | "risk" | "conclusion";
export type Comparison = {
  before_sha256: string; after_sha256: string; change_count: number; truncated: boolean;
  lines: Array<{ before_line: number | null; after_line: number | null; before: string | null; after: string | null;
    changed_numbers: boolean; classification: "text" | "table"; part?: "signal" | "report"; topics?: Topic[] }>;
};
export type Stage = "original_available" | "source_insufficient" | "review_required" | "scope_required" | "ready_to_confirm"
  | "ready_to_sign" | "signature_pending" | "signed" | "source_changed" | "takeover_required" | "eligibility_blocked" | "closed";
export type CaseAction = "return_to_source" | "respond_issues" | "resolve_issues" | "confirm_takeover" | "continue_on_source"
  | "not_adopt" | "reassign";
export type Adoption = {
  source_digest: string; title: string; instrument: Instrument; signal_text: string; risks: string; audience: string;
  source_confirmed: boolean; recommendation_confirmed: boolean; risks_confirmed: boolean; audience_confirmed: boolean;
  resolved_issue_ids?: string[];
};
export type AttachmentRole = "internal_source" | "common_research" | "member_private";
export type Workspace = {
  adoption_blocker?: string;
  adoption?: {
    digest: string; artifact: { version: string; external_id: string }; available_at: string; created_at: string;
    license: string; attachments: Array<{ id: string; preview: string; ref: { external_id: string; checksum_sha256: string } }>;
  };
  review_case_id: string; candidate_id: string; assignee_id: string | null;
  source_ref: { system: string; external_id: string; checksum_sha256?: string }; source_artifact: Artifact | null;
  decision: {
    id: string; event_id: string; event_sha256: string; portfolio_kind: "model" | "member"; portfolio_ref: string;
    instrument: Pick<Instrument, "market" | "instrument_code">; data_at: string; decided_at: string;
    decision_type?: string | null; rationale?: string | null; linked_report_version_id: string | null;
  } | null;
  source_needs_attention: boolean;
  report: { id: string; title: string; current_version_id: string | null } | null;
  versions: Revision[]; preview: string | null; selected_version_id: string | null;
  comparison_base_asset_id: string | null;
  comparison: Comparison | null;
  allowed_upload: boolean; allowed_reviews: ReviewType[]; allowed_publication_scope: boolean;
  stage?: Stage; case_version?: number; allowed_actions?: CaseAction[]; due_at?: string | null;
  open_issues?: Issue[]; resolved_issues?: Issue[];
  privacy_check?: { kinds: string[]; policy_version: string; policy_status: "pending_approval" } | null;
  download_scope?: Array<{ role: AttachmentRole; name: string; asset_id: string | null; downloadable: boolean; reason: string | null }>;
  source_changes?: {
    kind: "candidate" | "decision"; fields: Array<{ field: string; before: string | null; after: string | null }>;
    comparison: Comparison | null; continue_case_id: string | null; ready: boolean;
  } | null;
  continued_from?: { review_case_id: string; candidate_id: string } | null;
  takeover?: { required: boolean; previous_author_id: string | null; confirmed_at: string | null };
  eligibility?: {
    checked: boolean; own_denial: string | null; assignee_state: "unassigned" | "blocked" | "clear";
    awaiting_qualified_analyst: boolean; available_analysts: Array<{ actor_id: string; label: string }>;
  };
  review_requirement?: { types: ReviewType[]; missing: ReviewType[]; policy_version: string; policy_status: string } | null;
  signing?: { report_version_id: string; state: string; can_freeze: boolean; blocker: { code: string; detail: string } | null } | null;
  closure?: {
    status: "not_adopted" | "source_ended"; reason: string | null; actor_id: string; effective_at: string;
    stopped_version_ids: string[]; decision_case_id: string | null; decision_state: "stopped" | "awaiting_supervisor" | null;
  } | null;
};
export type Upload = {
  filename: string; content: string; change_summary: string; signal_text: string;
  base_version_id?: string; title?: string; instrument?: Instrument;
};
export type Review = {
  review_type: ReviewType; disposition: Disposition; note: string;
  checklist: { source_confirmed: boolean; figures_confirmed: boolean; risks_confirmed: boolean };
  issues?: IssueInput[]; resolved_issue_ids?: string[];
};
/** Commands that move the case without a new report version. */
export type StepBody =
  | { issues: IssueInput[] } | { responses: Array<{ issue_id: string; response: string }> }
  | { issue_ids: string[]; note: string } | { report_version_id: string; note: string } | { reason: string };
export type StepName = "return-to-source" | "issue-responses" | "issue-resolutions" | "takeover-confirmation" | "not-adopt";
export type PublicationScope = {
  action: "entry" | "update" | "exit" | "hold" | "correction";
  rationale: string; signal_text: string; template_version: string;
  audience_policy: { policy_id: string; policy_version: string; service_codes: string[]; restriction_policy_version: string };
  valid_from: string; valid_until: string; supersedes_recommendation_version_id?: string;
  common_reading?: { source_distribution_ref: string };
};
export type Snapshot = { value: Workspace; etag: string };

export class ResearchProblem extends Error {
  constructor(public readonly status: number, detail: string, public readonly correlationId?: string,
    public readonly code?: string) { super(detail); }
}

/** The latest approval of each review discipline. A freeze names exactly those. */
function approvals(version: Revision): string[] {
  const last = new Map(version.reviews.map((row) => [row.review_type, row]));
  return [...last.values()].filter((row) => row.decision === "approve").map((row) => row.id);
}

// M06 and M07 answer these in English. The rest already names the next step.
const problemTexts: Record<string, string> = {
  RESEARCH_INSTRUMENT_CONFLICT: "此人與本標的有未解除的利益衝突，請選擇其他分析師。",
  RESEARCH_DUTY_INACTIVE: "此人目前沒有有效的分析師職務，請選擇其他分析師。",
  stale_version: "版本已更新，請重新載入並核對後再送出。",
  report_version_not_ready: "內容狀態已變更，請重新載入。",
  missing_review: "必要覆核不足或已失效，請重新載入核對。",
  source_candidate_superseded: "來源已有新版，請先比較變動。",
  replacement_not_ready: "新版來源尚未完成驗證，請稍後再試。",
};

export class ResearchApi {
  private readonly path: string;
  constructor(private readonly fetcher: typeof fetch, caseId: string) {
    this.path = `/api/v1/review-cases/${encodeURIComponent(caseId)}`;
  }

  async get(version: string, base: string, signal: AbortSignal): Promise<Snapshot> {
    const query = new URLSearchParams();
    if (version) query.set("version_id", version);
    if (base) query.set("compare_from_asset_id", base);
    return this.snapshot(await this.fetcher(`${this.path}/research-workbench?${query}`, { signal }));
  }

  async download(file: Artifact): Promise<Blob> {
    const response = await this.fetcher(`${this.path}/research-artifacts/${encodeURIComponent(file.id)}`);
    await this.check(response);
    return response.blob();
  }

  adopt(body: Adoption, etag: string, key: string) {
    return this.command("/research-versions/adopt-source", body, etag, key);
  }

  upload(body: Upload, etag: string, key: string) {
    return this.command("/research-versions", body, etag, key);
  }

  review(id: string, body: Review, version: number, key: string) {
    return this.command(`/research-versions/${encodeURIComponent(id)}/review`, body, `"${version}"`, key);
  }

  scope(id: string, body: PublicationScope, etag: string, key: string) {
    return this.command(`/research-versions/${encodeURIComponent(id)}/publication-scope`, body, etag, key);
  }

  step(name: StepName, body: StepBody, etag: string, key: string) {
    return this.command(`/${name}`, body, etag, key);
  }

  async continueOnSource(etag: string, key: string): Promise<{ review_case_id: string }> {
    const response = await this.post(`${this.path}/source-continuation`, {}, etag, key);
    await this.check(response);
    return await response.json() as { review_case_id: string };
  }

  /** Fix the exact content for signing. M07 refuses it when the reviews, issues or people no longer allow it. */
  async freeze(version: Revision, key: string): Promise<void> {
    await this.check(await this.post(`/api/v1/report-versions/${encodeURIComponent(version.id)}/freeze`, {
      report_content_sha256: version.report_content_sha256, bundle_manifest_sha256: version.bundle_manifest_sha256,
      required_review_ids: approvals(version), canonicalization: "RFC8785",
    }, `"${version.version}"`, key));
  }

  /** Reassign the case exactly as the supervisor saw it. */
  async reassign(caseVersion: number, to: string, key: string): Promise<void> {
    await this.check(await this.post(`${this.path}/assignment`, { assignee_id: to, reason_code: "qualification_reassignment" },
      `"${caseVersion}"`, key));
  }

  private async command(path: string, body: Adoption | Upload | Review | PublicationScope | StepBody, etag: string, key: string) {
    return this.snapshot(await this.post(this.path + path, body, etag, key));
  }

  private post(path: string, body: object, etag: string, key: string) {
    return this.fetcher(path, {
      method: "POST", headers: { "Content-Type": "application/json", "If-Match": etag, "Idempotency-Key": key },
      body: JSON.stringify(body),
    });
  }

  private async snapshot(response: Response): Promise<Snapshot> {
    await this.check(response);
    return { value: await response.json() as Workspace, etag: response.headers.get("ETag") ?? "" };
  }

  private async check(response: Response): Promise<void> {
    if (response.ok) return;
    const problem = await response.json().catch(() => null) as {
      detail?: string; correlation_id?: string; code?: string;
    } | null;
    throw new ResearchProblem(response.status, problemTexts[problem?.code ?? ""] ?? problem?.detail ?? "暫時無法取得研究資料。",
      problem?.correlation_id, problem?.code);
  }
}
