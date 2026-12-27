import type { ExecutionOutcomeView, WithdrawableAuthorization, WithdrawalPage, Workspace, WorkspaceSummary } from "./types";

const BASE = "/api/v1/member-portfolio-workspaces";

export class MemberWorkspaceError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string) {
    super(code);
    this.status = status;
    this.code = code;
  }
}

// The command bus's own receipt -- the only authoritative record of what a
// mutation actually did. `version` is the aggregate version the command
// settled at (whether just now, or historically, if this is an idempotent
// replay of an already-applied command); callers must check it against the
// current workspace/authorization before describing an outcome as current.
export interface MutationReceipt {
  contract_id: string;
  version: number;
  adoption_report_id: string | null;
}

export class MemberPortfolioApi {
  private readonly fetcher: typeof fetch;

  constructor(fetcher: typeof fetch) {
    this.fetcher = fetcher;
  }

  private async rawRequest<T>(url: string, init?: RequestInit): Promise<T> {
    const response = await this.fetcher(url, init);
    if (response.status === 401 || response.status === 403) {
      const problem = await response.json().catch(() => null);
      throw new MemberWorkspaceError(response.status, problem?.code ?? "MEMBER_REQUEST_FAILED");
    }
    const body = await response.json();
    if (!response.ok) throw new MemberWorkspaceError(response.status, body.code ?? "MEMBER_REQUEST_FAILED");
    return body as T;
  }

  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    return this.rawRequest<T>(`${BASE}${path}`, init);
  }

  list(cursor?: string) {
    return this.request<{ items: WorkspaceSummary[]; next_cursor: string | null }>(
      cursor ? `?cursor=${encodeURIComponent(cursor)}` : "",
    );
  }

  listWithdrawable(cursor?: string) {
    const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : "";
    return this.request<WithdrawalPage>(`/withdrawable-authorizations${query}`);
  }

  withdraw(row: WithdrawableAuthorization, policy: Pick<WithdrawalPage, "policy_version" | "policy_sha256">, key: string) {
    return this.mutate(row.contract_id, "/authorization", row.version, key, {
      scopes: [], policy_version: policy.policy_version, policy_sha256: policy.policy_sha256,
    });
  }

  get(contract: string) {
    return this.request<Workspace>(`/${encodeURIComponent(contract)}`);
  }

  // Service purpose only -- this client method never requests internal_business_analysis.
  executionOutcome(contract: string, decisionId: string, signal?: AbortSignal) {
    return this.request<ExecutionOutcomeView>(
      `/${encodeURIComponent(contract)}/decisions/${encodeURIComponent(decisionId)}/execution-outcome`,
      signal ? { signal } : undefined,
    );
  }

  // Explicit commercial analysis read -- server enforces separate consent and role.
  commercialExecutionOutcome(contract: string, decisionId: string, signal?: AbortSignal) {
    return this.request<ExecutionOutcomeView>(
      `/${encodeURIComponent(contract)}/decisions/${encodeURIComponent(decisionId)}/execution-outcome?purpose=internal_business_analysis`,
      signal ? { signal } : undefined,
    );
  }

  requestReference(contract: string, version: number, key: string, advisorId: string) {
    return this.mutate(contract, "/reference-requests", version, key, { advisor_id: advisorId });
  }

  reconcileReference(contract: string, requestId: string, version: number, key: string) {
    return this.mutate(contract, `/reference-requests/${encodeURIComponent(requestId)}/reconcile`, version, key, {});
  }

  requestDataUpdate(contract: string, version: number, key: string, reason: string, sourceSnapshotId?: string) {
    return this.mutate(contract, "/data-requests", version, key, {
      reason,
      ...(sourceSnapshotId ? { source_snapshot_id: sourceSnapshotId } : {}),
    });
  }

  supplementDataRequest(contract: string, requestId: string, version: number, key: string, note: string, sourceSnapshotId?: string) {
    return this.mutate(contract, `/data-requests/${encodeURIComponent(requestId)}/supplement`, version, key, {
      note,
      ...(sourceSnapshotId ? { source_snapshot_id: sourceSnapshotId } : {}),
    });
  }

  resolveDataRequest(contract: string, requestId: string, version: number, key: string, resolutionNote: string, resolvedSourceSnapshotId?: string) {
    return this.mutate(contract, `/data-requests/${encodeURIComponent(requestId)}/resolve`, version, key, {
      resolution_note: resolutionNote,
      ...(resolvedSourceSnapshotId ? { resolved_source_snapshot_id: resolvedSourceSnapshotId } : {}),
    });
  }

  reportDiscrepancy(contract: string, decisionId: string, version: number, key: string, reason: string, evidenceRef?: string) {
    return this.mutate(contract, `/decisions/${encodeURIComponent(decisionId)}/discrepancies`, version, key, {
      reason,
      ...(evidenceRef ? { evidence_ref: evidenceRef } : {}),
    });
  }

  resolveDiscrepancy(
    contract: string,
    discrepancyId: string,
    version: number,
    key: string,
    resolution: "resolved_corrected" | "resolved_no_change",
    resolutionNote: string,
    correctedEvidenceVersion?: number,
  ) {
    return this.mutate(contract, `/discrepancies/${encodeURIComponent(discrepancyId)}/resolve`, version, key, {
      resolution,
      resolution_note: resolutionNote,
      ...(correctedEvidenceVersion != null ? { corrected_evidence_version: correctedEvidenceVersion } : {}),
    });
  }

  requestPrivacyDeletion(contract: string, version: number, key: string, reason: string) {
    return this.mutate(contract, "/privacy-requests", version, key, { kind: "delete", reason });
  }

  reconcileDelivery(deliveryId: string, version: number, key: string, reasonCode = "unknown_delivery_lookup") {
    return this.rawRequest<{ id: string; state: string }>(
      `/api/v1/deliveries/${encodeURIComponent(deliveryId)}/reconciliation`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json", "If-Match": `"${version}"`, "Idempotency-Key": key },
        body: JSON.stringify({ reason_code: reasonCode }),
      },
    );
  }

  openFollowUpCase(
    body: {
      customer_id: string;
      contract_id: string;
      publication_id?: string | null;
      intake_channel: "phone" | "web" | "email" | "chat";
      category: "research_question";
      subject: string;
      description: string;
      priority: "normal" | "high" | "urgent";
    },
    key: string,
  ) {
    return this.rawRequest<{ id: string; state: string; continued?: boolean }>("/api/v1/service-cases", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": key },
      body: JSON.stringify(body),
    });
  }

  mutate(contract: string, path: string, version: number, key: string, body: object) {
    return this.request<MutationReceipt>(`/${encodeURIComponent(contract)}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "If-Match": `"${version}"`, "Idempotency-Key": key },
      body: JSON.stringify(body),
    });
  }
}
