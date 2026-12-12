import { FetchM13Api, M13ApiError } from "../service_cases/api";
import type {
  ApiProblem, CaseInteraction, EscalationQueue, Page, ResponseDraft, ServiceCase, ServiceResponse,
  ServiceResponseApproval,
} from "../service_cases/types";

export type ServiceQueue = "advisory" | "support";
export type ServiceOrigin = "contract_service" | "annual_review" | "professional_request" | "consented_event_followup";
export interface ServiceWorkspaceCase extends ServiceCase {
  work_queue?: ServiceQueue;
  service_origin?: ServiceOrigin | null;
  handoff_queue?: EscalationQueue | null;
  handoff_context_asset_id?: string | null;
  contract_service_id?: string | null;
  eligible_handlers?: { actor_id: string; label: string }[];
}
export interface FulfillmentRecord {
  id: string;
  contract_id: string;
  contract_service_id: string;
  performed_by: string;
  occurred_at: string;
  minutes_spent: number;
  outcome: "research_explained" | "review_completed" | "request_addressed" | "follow_up_required";
  outcome_summary: string;
  publication_id: string | null;
  report_version_id: string | null;
}
type StaffWorkflowEntry =
  | { id: string; record_type: "draft"; draft: ResponseDraft }
  | { id: string; record_type: "approval"; approval: ServiceResponseApproval }
  | { id: string; record_type: "response"; response: ServiceResponse };
type PublishedResponse = { id: string; state: "sent" | "delivered"; text: string; channel: string };
type CaseChannelEntry = Pick<CaseInteraction, "id" | "channel" | "direction" | "occurred_at" | "summary">;

export interface PagePosition { cursor?: string; asOf?: string }

export class ServiceWorkspaceApi {
  readonly cases: FetchM13Api;
  constructor(private readonly fetcher: typeof fetch) {
    this.cases = new FetchM13Api("/api/v1", fetcher);
  }

  list(queue: ServiceQueue, position: PagePosition = {}) {
    return this.query<Page<ServiceWorkspaceCase>>("/service-cases", { ...position, queue });
  }
  async get(id: string) {
    const result = await this.cases.getCase(id);
    return { ...result, value: result.value as ServiceWorkspaceCase };
  }
  interactions(id: string, position: PagePosition = {}) {
    return this.query<Page<CaseChannelEntry>>(`${this.path(id)}/interactions`, position);
  }
  workflow(id: string, position: PagePosition = {}) {
    return this.query<Page<StaffWorkflowEntry | PublishedResponse>>(`${this.path(id)}/responses`, position);
  }
  fulfillments(id: string, position: PagePosition = {}) {
    return this.query<Page<FulfillmentRecord>>(`${this.path(id)}/fulfillments`, position);
  }
  async recordFulfillment(id: string, version: string, body: object, key: string) {
    return this.read<FulfillmentRecord>(await this.fetcher(`/api/v1${this.path(id)}/fulfillments`, {
      method: "POST", headers: { "Content-Type": "application/json", "If-Match": version, "Idempotency-Key": key },
      body: JSON.stringify(body),
    }));
  }
  private path(id: string) { return `/service-cases/${encodeURIComponent(id)}`; }
  private async query<T>(path: string, { asOf, cursor, ...filters }: PagePosition & { queue?: ServiceQueue }) {
    const query = new URLSearchParams({ limit: "25" });
    if (filters.queue) query.set("queue", filters.queue);
    if (cursor) query.set("cursor", cursor);
    if (asOf) query.set("as_of", asOf);
    return this.read<T>(await this.fetcher(`/api/v1${path}?${query}`));
  }
  private async read<T>(response: Response): Promise<T> {
    const body = await response.json();
    if (!response.ok) throw new M13ApiError(body as ApiProblem);
    return body as T;
  }
}
