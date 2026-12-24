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
export type Adoption = {
  source_digest: string; title: string; instrument: Instrument; signal_text: string; risks: string; audience: string;
  source_confirmed: boolean; recommendation_confirmed: boolean; risks_confirmed: boolean; audience_confirmed: boolean;
};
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
    linked_report_version_id: string | null;
  } | null;
  source_needs_attention: boolean;
  report: { id: string; title: string; current_version_id: string | null } | null;
  versions: Revision[]; preview: string | null; selected_version_id: string | null;
  comparison_base_asset_id: string | null;
  comparison: {
    before_sha256: string; after_sha256: string; change_count: number; truncated: boolean;
    lines: Array<{ before_line: number | null; after_line: number | null; before: string | null; after: string | null;
      changed_numbers: boolean; classification: "text" | "table" }>;
  } | null;
  allowed_upload: boolean; allowed_reviews: ReviewType[]; allowed_publication_scope: boolean;
};
export type Upload = {
  filename: string; content: string; change_summary: string; signal_text: string;
  base_version_id?: string; title?: string; instrument?: Instrument;
};
export type Review = {
  review_type: ReviewType; disposition: Disposition; note: string;
  checklist: { source_confirmed: boolean; figures_confirmed: boolean; risks_confirmed: boolean };
};
export type PublicationScope = {
  action: "entry" | "update" | "exit" | "hold" | "correction";
  rationale: string; signal_text: string; template_version: string;
  audience_policy: { policy_id: string; policy_version: string; service_codes: string[]; restriction_policy_version: string };
  valid_from: string; valid_until: string; supersedes_recommendation_version_id?: string;
};
export type Snapshot = { value: Workspace; etag: string };

export class ResearchProblem extends Error {
  constructor(public readonly status: number, detail: string, public readonly correlationId?: string,
    public readonly code?: string) { super(detail); }
}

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

  private async command(path: string, body: Adoption | Upload | Review | PublicationScope, etag: string, key: string) {
    return this.snapshot(await this.fetcher(this.path + path, {
      method: "POST", headers: { "Content-Type": "application/json", "If-Match": etag, "Idempotency-Key": key },
      body: JSON.stringify(body),
    }));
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
    throw new ResearchProblem(response.status, problem?.detail ?? "暫時無法取得研究資料。",
      problem?.correlation_id, problem?.code);
  }
}
