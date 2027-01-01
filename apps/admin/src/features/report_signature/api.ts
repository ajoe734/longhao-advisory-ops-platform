import type { ApiProblem, AdvisoryReport, Page, ReportVersion, SigningPreview, ReviewDecision, SignatureSession, SignatureRevocation } from "./types";
import type { SigningBatch, SigningCandidate, SigningOutcomeModel, SigningPackage } from "./types";
import type { Summary } from "../recovery/api";
import { recoverSignatureRequest, requestSignature } from "./signatureRequestRecovery";
export { SignatureRequestUnknown } from "./signatureRequestRecovery";

export class M07ApiError extends Error {
  constructor(public readonly problem: ApiProblem) {
    super(problem.detail);
  }
}

export interface Versioned<T> {
  value: T;
  etag: string;
  replayed: boolean;
}

export interface M07Api {
  createReport(body: Record<string, unknown>, key: string): Promise<Versioned<AdvisoryReport>>;
  createReportVersion(reportId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<ReportVersion>>;
  getReport(reportId: string): Promise<Versioned<AdvisoryReport>>;
  listReportVersions(reportId: string, params?: { cursor?: string; limit?: number }): Promise<Page<ReportVersion>>;
  getReportVersion(reportVersionId: string): Promise<Versioned<ReportVersion>>;
  previewSigning(reviewed: Versioned<ReportVersion>, actorId: string, credentialId: string): Promise<Versioned<SigningPreview>>;
  recordReview(reportVersionId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<ReviewDecision>>;
  freezeReportVersion(reportVersionId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<ReportVersion>>;
  requestSignature(reportVersionId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<SignatureSession>>;
  recoverSignatureRequest(reportVersionId: string, requestId?: string): Promise<Summary | null>;
  getSigningPackage(reportVersionId: string): Promise<SigningPackage>;
  getSigningOutcome(reportVersionId: string): Promise<SigningOutcomeModel>;
  listSigningCandidates(reportVersionId: string): Promise<SigningCandidate[]>;
  queryOriginalSignature(reportVersionId: string, requestId: string, key: string): Promise<{ result: string }>;
  requestSigningBatch(body: Record<string, unknown>, key: string): Promise<SigningBatch>;
  findSigningBatch(key: string): Promise<SigningBatch>;
  getSigningBatch(id: string): Promise<SigningBatch>;
  revokeSignature(signatureId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<SignatureRevocation>>;
}

function signingEvidence(row: Omit<SigningPreview, "qualification">): string {
  return JSON.stringify([
    row.tenant_id, row.actor_id, row.credential_id, row.report_id, row.report_version_id, row.version,
    row.version_number, row.report_content_sha256, row.bundle_manifest_sha256, row.recommendation_version_ids,
    row.channels.map(c => [c.channel, c.body_sha256, c.recommendation_version_ids]),
    row.audience_policy_sha256, row.required_review_ids,
  ]);
}

export class FetchM07Api implements M07Api {
  constructor(private readonly baseUrl = "/api/v1", private readonly fetcher: typeof fetch = fetch) {}

  createReport(body: Record<string, unknown>, key: string) { return this.command<AdvisoryReport>("POST", "/reports", body, key); }
  createReportVersion(reportId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<ReportVersion>("POST", `/reports/${encodeURIComponent(reportId)}/versions`, body, key, etag);
  }
  getReport(reportId: string) { return this.versioned<AdvisoryReport>(`/reports/${encodeURIComponent(reportId)}`); }
  listReportVersions(reportId: string, params: { cursor?: string; limit?: number } = {}) {
    return this.query<Page<ReportVersion>>(`/reports/${encodeURIComponent(reportId)}/versions`, params);
  }
  getReportVersion(reportVersionId: string) { return this.versioned<ReportVersion>(`/report-versions/${encodeURIComponent(reportVersionId)}`); }
  async previewSigning(reviewed: Versioned<ReportVersion>, actorId: string, credentialId: string): Promise<Versioned<SigningPreview>> {
    const { etag, value: version } = reviewed;
    const mismatch = "簽署資料不一致，請重新核對身分與報告版本。";
    if (!/^"[1-9]\d*"$/.test(etag) || etag !== `"${version.version}"`) throw new Error(mismatch);
    const snapshot = JSON.stringify(reviewed);
    const expected = signingEvidence({
      ...version, report_version_id: version.id, actor_id: actorId, credential_id: credentialId,
      channels: version.channel_texts, audience_policy_sha256: version.audience_policy.audience_policy_sha256,
    });
    const path = `/report-versions/${encodeURIComponent(version.id)}/signing-preview`;
    const response = await this.fetcher(this.baseUrl + path, {
      method: "POST", credentials: "same-origin", cache: "no-store",
      headers: { "Content-Type": "application/json", "If-Match": etag },
      body: JSON.stringify({ credential_id: credentialId }),
    });
    const value = await this.read<SigningPreview>(response);
    if (response.headers.get("ETag") !== etag || JSON.stringify(reviewed) !== snapshot ||
        !["valid", "invalid", "unknown"].includes(value.qualification) || signingEvidence(value) !== expected) {
      throw new Error(mismatch);
    }
    return { value, etag, replayed: false };
  }
  recordReview(reportVersionId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<ReviewDecision>("POST", `/report-versions/${encodeURIComponent(reportVersionId)}/reviews`, body, key, etag);
  }
  freezeReportVersion(reportVersionId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<ReportVersion>("POST", `/report-versions/${encodeURIComponent(reportVersionId)}/freeze`, body, key, etag);
  }
  requestSignature(reportVersionId: string, etag: string, body: Record<string, unknown>, key: string) {
    return requestSignature({
      read: id => this.getReportVersion(id), fetcher: this.fetcher, baseUrl: this.baseUrl,
      problem: problem => new M07ApiError(problem),
    }, reportVersionId, etag, body, key);
  }
  recoverSignatureRequest(reportVersionId: string, requestId?: string) {
    return recoverSignatureRequest(id => this.getReportVersion(id), this.fetcher, reportVersionId, requestId);
  }
  getSigningPackage(reportVersionId: string) {
    return this.fresh<SigningPackage>(`/report-versions/${encodeURIComponent(reportVersionId)}/signing-package`);
  }
  getSigningOutcome(reportVersionId: string) {
    return this.fresh<SigningOutcomeModel>(`/report-versions/${encodeURIComponent(reportVersionId)}/signing-outcome`);
  }
  async listSigningCandidates(reportVersionId: string) {
    return (await this.fresh<{ items: SigningCandidate[] }>(`/report-versions/${encodeURIComponent(reportVersionId)}/signing-candidates`)).items;
  }
  /** Asks about the request already sent. It never opens another signing session. */
  async queryOriginalSignature(reportVersionId: string, requestId: string, key: string) {
    return (await this.command<{ result: string }>("POST", `/report-versions/${encodeURIComponent(reportVersionId)}/signature-query`, { signature_request_id: requestId }, key)).value;
  }
  async requestSigningBatch(body: Record<string, unknown>, key: string) {
    return (await this.command<SigningBatch>("POST", "/signing-batches", body, key)).value;
  }
  findSigningBatch(key: string) { return this.fresh<SigningBatch>(`/signing-batches/by-request/${encodeURIComponent(key)}`); }
  getSigningBatch(id: string) { return this.fresh<SigningBatch>(`/signing-batches/${encodeURIComponent(id)}`); }
  revokeSignature(signatureId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<SignatureRevocation>("POST", `/signatures/${encodeURIComponent(signatureId)}/revocation`, body, key, etag);
  }

  private async fresh<T>(path: string): Promise<T> {
    return this.read<T>(await this.fetcher(`${this.baseUrl}${path}`, { credentials: "same-origin", cache: "no-store" }));
  }

  private async versioned<T>(path: string): Promise<Versioned<T>> {
    const response = await this.fetcher(`${this.baseUrl}${path}`, { credentials: "same-origin", cache: "no-store" });
    return { value: await this.read<T>(response), etag: response.headers.get("ETag") ?? "", replayed: false };
  }

  private async query<T>(path: string, values: Record<string, unknown>): Promise<T> {
    const query = new URLSearchParams();
    Object.entries(values).forEach(([name, value]) => value !== undefined && query.set(name, String(value)));
    const response = await this.fetcher(`${this.baseUrl}${path}${query.size ? `?${query}` : ""}`, { credentials: "same-origin" });
    return this.read<T>(response);
  }

  private async command<T>(method: string, path: string, body: Record<string, unknown>, key: string, etag?: string): Promise<Versioned<T>> {
    const headers: Record<string, string> = { "Content-Type": "application/json", "Idempotency-Key": key };
    if (etag) headers["If-Match"] = etag;
    const response = await this.fetcher(`${this.baseUrl}${path}`, { method, headers, body: JSON.stringify(body), credentials: "same-origin" });
    return {
      value: await this.read<T>(response),
      etag: response.headers.get("ETag") ?? "",
      replayed: response.headers.get("Idempotency-Replayed") === "true",
    };
  }

  private async read<T>(response: Response): Promise<T> {
    const body = await response.json();
    if (!response.ok) throw new M07ApiError(body as ApiProblem);
    return body as T;
  }
}
