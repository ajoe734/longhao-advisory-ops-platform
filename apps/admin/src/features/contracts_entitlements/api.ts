import type { AcceptanceReview, AcceptanceTransfer, ApiProblem, ChangeLookup, CompanyAcceptance, Contract, ContractPackage, Entitlement, EntitlementDecision, Page, RenewalInstruction, SignatureSession } from "./types";

export class M02ApiError extends Error {
  constructor(public readonly problem: ApiProblem) {
    super(problem.detail);
  }
}

export interface Versioned<T> {
  value: T;
  etag: string;
  replayed: boolean;
}

export interface M02Api {
  createContractPackage(body: Record<string, unknown>, key: string): Promise<Versioned<ContractPackage>>;
  approveContractPackage(packageVersionId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<ContractPackage>>;
  getContractPackage(packageVersionId: string): Promise<Versioned<ContractPackage>>;
  createCustomerSignature(applicationId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<SignatureSession>>;
  getAcceptanceReview(applicationId: string): Promise<Versioned<AcceptanceReview>>;
  decideCompanyAcceptance(applicationId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<CompanyAcceptance>>;
  getContract(contractId: string, lookup?: ChangeLookup): Promise<Versioned<Contract>>;
  createContractAmendment(contractId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<Record<string, unknown>>>;
  recordRenewalInstruction(contractId: string, etag: string, body: RenewalInstruction, key: string): Promise<Versioned<Contract>>;
  terminateContract(contractId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<Contract>>;
  listCustomerEntitlements(customerId: string, params?: { state?: string; cursor?: string; limit?: number; asOf?: string }): Promise<Page<Entitlement>>;
  evaluateEntitlements(contractId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<EntitlementDecision>>;
  suspendEntitlement(entitlementId: string, etag: string, body: Record<string, unknown>, key: string): Promise<Versioned<Entitlement>>;
}

export class FetchM02Api implements M02Api {
  constructor(private readonly baseUrl = "/api/v1", private readonly fetcher: typeof fetch = fetch) {}

  createContractPackage(body: Record<string, unknown>, key: string) {
    return this.command<ContractPackage>("POST", "/contract-packages", body, key);
  }
  approveContractPackage(packageVersionId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<ContractPackage>("POST", `/contract-packages/${encodeURIComponent(packageVersionId)}/approval`, body, key, etag);
  }
  getContractPackage(packageVersionId: string) { return this.versioned<ContractPackage>(`/contract-packages/${encodeURIComponent(packageVersionId)}`); }
  createCustomerSignature(applicationId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<SignatureSession>("POST", `/applications/${encodeURIComponent(applicationId)}/customer-signature`, body, key, etag);
  }
  getAcceptanceReview(applicationId: string, transferId?: string) {
    const query = transferId ? "?transfer_id=" + encodeURIComponent(transferId) : "";
    return this.versioned<AcceptanceReview>(`/applications/${encodeURIComponent(applicationId)}/company-acceptance` + query);
  }
  transferAcceptance(applicationId: string, version: number, transferId: string, key: string) {
    return this.command<AcceptanceTransfer>("POST", `/applications/${encodeURIComponent(applicationId)}/company-acceptance/transfers`,
      { transfer_id: transferId }, key, `"${version}"`, response => this.readChange(response, 200));
  }
  decideCompanyAcceptance(applicationId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<CompanyAcceptance>("POST", `/applications/${encodeURIComponent(applicationId)}/company-acceptance`,
      body, key, etag, async response => {
        // Only a synchronous 200 can carry a completed decision. Authorization
        // failures at the gateway may have no Problem body at all.
        if (response.status === 200) return this.read<CompanyAcceptance>(response);
        const problem = await response.json().catch(() => null);
        throw new M02ApiError({
          status: response.status, code: problem?.code ?? "acceptance_unconfirmed",
          detail: problem?.detail ?? "無法確認公司決策結果。",
          correlation_id: response.headers.get("X-Correlation-Id") ?? problem?.correlation_id ?? "",
          retryable: false,
        });
      });
  }
  getContract(contractId: string, lookup?: ChangeLookup) {
    return this.versioned<Contract>(`/contracts/${encodeURIComponent(contractId)}`, lookup && {
      "X-Contract-Change-Operation": lookup.operation, "X-Contract-Change-Key": lookup.key,
    });
  }
  createContractAmendment(contractId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<Record<string, unknown>>("POST", `/contracts/${encodeURIComponent(contractId)}/amendments`, body, key, etag,
      response => this.readChange<Record<string, unknown>>(response, 201));
  }
  recordRenewalInstruction(contractId: string, etag: string, body: RenewalInstruction, key: string) {
    return this.command<Contract>("POST", `/contracts/${encodeURIComponent(contractId)}/renewal-instructions`, body, key, etag,
      response => this.readChange<Contract>(response, 200));
  }
  terminateContract(contractId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<Contract>("POST", `/contracts/${encodeURIComponent(contractId)}/termination`, body, key, etag,
      response => this.readChange<Contract>(response, 200));
  }
  listCustomerEntitlements(customerId: string, params: { state?: string; cursor?: string; limit?: number; asOf?: string } = {}) {
    return this.query<Page<Entitlement>>(`/customers/${encodeURIComponent(customerId)}/entitlements`, params);
  }
  evaluateEntitlements(contractId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<EntitlementDecision>("POST", `/contracts/${encodeURIComponent(contractId)}/entitlement-evaluations`, body, key, etag);
  }
  suspendEntitlement(entitlementId: string, etag: string, body: Record<string, unknown>, key: string) {
    return this.command<Entitlement>("POST", `/entitlements/${encodeURIComponent(entitlementId)}/suspension`, body, key, etag);
  }

  private async readChange<T>(response: Response, expected: number): Promise<T> {
    if (response.status === expected) return this.read<T>(response);
    const problem = await response.json().catch(() => null);
    throw new M02ApiError({
      status: response.status, code: problem?.code ?? "change_unconfirmed",
      detail: problem?.detail ?? "契約變更結果尚未確認。",
      correlation_id: response.headers.get("X-Correlation-Id") ?? problem?.correlation_id ?? "",
      retryable: false,
    });
  }

  private async query<T>(path: string, values: Record<string, unknown>): Promise<T> {
    const query = new URLSearchParams();
    Object.entries(values).forEach(([name, value]) => value !== undefined && query.set(name === "asOf" ? "as_of" : name, String(value)));
    const response = await this.fetcher(`${this.baseUrl}${path}${query.size ? `?${query}` : ""}`, { credentials: "same-origin" });
    return this.read<T>(response);
  }

  private async versioned<T>(path: string, headers?: HeadersInit): Promise<Versioned<T>> {
    const response = await this.fetcher(`${this.baseUrl}${path}`, { credentials: "same-origin", headers });
    return { value: await this.read<T>(response), etag: response.headers.get("ETag") ?? "", replayed: false };
  }

  private async command<T>(method: string, path: string, body: Record<string, unknown>, key: string, etag?: string,
    read = (response: Response) => this.read<T>(response)): Promise<Versioned<T>> {
    const headers: Record<string, string> = { "Content-Type": "application/json", "Idempotency-Key": key };
    if (etag) headers["If-Match"] = etag;
    const response = await this.fetcher(`${this.baseUrl}${path}`, { method, headers, body: JSON.stringify(body), credentials: "same-origin" });
    return {
      value: await read(response),
      etag: response.headers.get("ETag") ?? "",
      replayed: response.headers.get("Idempotency-Replayed") === "true",
    };
  }

  private async read<T>(response: Response): Promise<T> {
    const body = await response.json();
    if (!response.ok) throw new M02ApiError(body as ApiProblem);
    return body as T;
  }
}
