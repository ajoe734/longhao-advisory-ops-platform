import { FetchM13Api, M13ApiError } from "../service_cases/api";
import type {
  ApiProblem, CaseInteraction, CaseState, EscalationQueue, IntakeChannel, Page, ResponseDraft, ServiceCase,
  ServiceResponse, ServiceResponseApproval,
} from "../service_cases/types";

export type ServiceQueue = "advisory" | "support";
export type ServiceOrigin = "contract_service" | "annual_review" | "professional_request" | "consented_event_followup";
export interface CaseEvent {
  action: string;
  occurred_at: string;
  actor_id: string;
  target_queue: EscalationQueue | null;
  restricted: boolean;
  reason_code: string | null;
  note: string | null;
  next_step: string | null;
  next_step_due_at: string | null;
}
export interface WorkSession { source_id: string; performed_by: string; occurred_at: string; minutes: number; recorded: boolean }
/** What the case keeps so that nobody has to ask the customer again. Owners supply the current states. */
export interface CaseContextValue {
  description: string;
  original_content_asset_id: string | null;
  events: CaseEvent[];
  resolutions: {
    resolution_code: string; resolution_summary: string; resolved_by: string; resolved_at: string;
    customer_notice_evidence_id: string; linked_refund_id: string | null; follow_up_due_at: string | null;
  }[];
  progress: CaseEvent | null;
  contract: { id: string; state: string; ended_at: string | null } | null;
  payment: { id: string; state: string } | null;
  refund: { id: string | null; state: string } | null;
  delivery: { id: string; state: string; affected_at: string; recovered_at: string | null } | null;
  research: {
    publication_id: string | null; state: string | null; title: string | null; report_version_id: string | null;
    valid_until: string | null; withdrawal_reason: string | null; review_case_id: string | null;
    replacement_publication_id: string | null;
    request: { question: string; scope: string; state: "pending" | "answered"; requested_at: string; publication_id: string | null } | null;
  } | null;
  related_cases: {
    id: string; case_number: string; relation: "original" | "joined" | "possible_duplicate"; subject: string;
    state: CaseState; intake_channel: IntakeChannel; created_at: string;
  }[];
  work_sessions: WorkSession[] | null;
  activity: { id: string; title: string; scheduled_at: string; state: string } | null;
}
export interface ServiceWorkspaceCase extends ServiceCase {
  context?: CaseContextValue;
  work_queue?: ServiceQueue;
  service_origin?: ServiceOrigin | null;
  handoff_queue?: EscalationQueue | null;
  handoff_context_asset_id?: string | null;
  contract_service_id?: string | null;
  eligible_handlers?: { actor_id: string; label: string }[];
}
export interface FulfillmentRecord {
  id: string;
  contract_id: string | null;
  contract_service_id: string | null;
  performed_by: string;
  occurred_at: string;
  minutes_spent: number;
  outcome: "research_explained" | "review_completed" | "request_addressed" | "follow_up_required";
  outcome_summary: string;
  publication_id: string | null;
  report_version_id: string | null;
  source_minutes?: number | null;
  correction_reason?: string | null;
  corrects_id?: string | null;
  superseded_by?: string | null;
  /** Correcting time belongs to the performer of this one entry, never to the case. */
  allowed_actions: string[];
}
export type ScheduleView = "open" | "unscheduled" | "waiting_customer" | "blocked" | "ended";
export interface ScheduleItem {
  case_id: string;
  version: number;
  case_state: CaseState;
  customer_id: string;
  contract_id: string;
  obligation_id: string;
  cycle_id: string;
  purpose: string;
  views: ScheduleView[];
  review_status: "pending" | "scheduled" | "rescheduled" | "no_response" | "completed" | "declined";
  initial_due_at: string;
  due_at: string;
  service_ends_at: string;
  appointment_at: string | null;
  last_reason: string | null;
  assignee_id: string | null;
  assignee_qualified: boolean | null;
  capacity: "open" | "exceeded" | "unassigned" | "unqualified" | "unavailable" | "closed";
  open_slots: string[];
  entitlement: { id: string; used_count: number };
  publication_id: string | null;
}
export interface SchedulePage extends Page<ScheduleItem> {
  source_state: "complete" | "incomplete" | "unavailable";
  missing_obligations: number | null;
}
export interface AnnualReview {
  case_id: string;
  version: number;
  history: { action: string; recorded_at: string; assignee_id: string | null; appointment_at: string | null; reason: string | null; notice_id: string | null }[];
}
type Attendance = "attended" | "absent" | "unknown";
type FollowUp = "granted" | "declined" | "unknown";
export interface ServiceActivity {
  id: string;
  version: number;
  allowed_actions: string[];
  state: "planned" | "cancelled";
  title: string;
  scheduled_at: string;
  publication_id: string;
  budget: { amount: string; currency: string };
  participants: {
    customer_id: string; contract_id: string; attendance: Attendance; follow_up: FollowUp; contact_consent_id: string | null;
    revisions: { attendance: Attendance; follow_up: FollowUp; reason: string; recorded_at: string }[];
  }[];
  attended_count: number;
  absent_count: number;
  unknown_count: number;
  cancel_reason: string | null;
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
  schedule(view: ScheduleView, cursor?: string) {
    return this.query<SchedulePage>("/service-schedule", { cursor, view });
  }
  annualReview(id: string) { return this.query<AnnualReview>(`${this.path(id)}/annual-review`, {}); }
  activities(position: PagePosition = {}) { return this.query<Page<ServiceActivity>>("/service-activities", position); }
  /** Every command sends the version and key it was first given, so a retry can only repeat the original. */
  async post<T>(path: string, body: object, key: string, etag?: string) {
    return this.read<T>(await this.fetcher(`/api/v1${path}`, {
      method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": key, ...(etag ? { "If-Match": etag } : {}) },
      body: JSON.stringify(body),
    }));
  }
  caseCommand(id: string, action: string, etag: string, body: object, key: string) {
    return this.post(`${this.path(id)}/${action}`, body, key, etag);
  }
  async recordFulfillment(id: string, version: string, body: object, key: string) {
    return this.read<FulfillmentRecord>(await this.fetcher(`/api/v1${this.path(id)}/fulfillments`, {
      method: "POST", headers: { "Content-Type": "application/json", "If-Match": version, "Idempotency-Key": key },
      body: JSON.stringify(body),
    }));
  }
  private path(id: string) { return `/service-cases/${encodeURIComponent(id)}`; }
  private async query<T>(path: string, { asOf, cursor, ...filters }: PagePosition & { queue?: ServiceQueue; view?: ScheduleView }) {
    const query = new URLSearchParams({ limit: "25" });
    if (filters.queue) query.set("queue", filters.queue);
    if (filters.view) query.set("view", filters.view);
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
