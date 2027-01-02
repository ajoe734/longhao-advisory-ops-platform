import { useContext, useEffect, useState } from "react";
import { Drafts } from "../../shell/drafts";
import { idempotencyKey } from "../../shell/runtime";
import { M10ApiError } from "./api";
import type { ApiProblem, Conversion, Opportunity, SalesActivity } from "./types";

export const SOURCE_NAMES = {
  S01: "新客留資", S02: "活動後同意聯絡", S03: "線上升標準", S04: "標準升親帶",
  S05: "續約", S06: "年度回顧", S07: "客戶主動提出",
} as const;
export type Source = keyof typeof SOURCE_NAMES;
export const SOURCES = Object.keys(SOURCE_NAMES) as Source[];

export interface Offer {
  code: string;
  version: string;
  title: string;
  amount: string;
  currency: string;
  billing_interval: "month" | "year" | "one_time";
  terms: string;
}
export interface RuleSettings {
  maturity_days: number;
  minimum_sample: number;
  minimum_signals: number;
  renewal_window_days?: number | null;
  /** null: the company has not decided this value. The version can only be tried out. */
  observation_window_days?: number | null;
  contact_cooldown_days?: number | null;
}
export interface ReasonCount { reason: string; count: number }
export type RuleStatus = "draft" | "simulated" | "sample_failed" | "submitted" | "approved" | "returned";
export type Finding = "valid" | "misjudged" | "data_missing";
export interface Rule {
  number: number;
  revision: number;
  status: RuleStatus;
  maker_id: string | null;
  checker_id: string | null;
  effective_from: string;
  condition: string;
  consent_purpose: string;
  settings: RuleSettings;
  simulation: {
    at: string; sample: number; baseline_number: number | null; baseline: ReasonCount[]; draft: ReasonCount[];
    candidates: { signal_id: string; customer_id: string; reason: string }[];
    examples?: { signal_id: string; before: string; after: string }[];
  } | null;
  hypothesis?: string | null;
  stop?: { reason: string; actor_id: string; at: string } | null;
  undecided_parameters: string[];
  data_fields: string[];
  sample_review: {
    at: string; actor_id: string; note: string;
    rows: { signal_id: string; customer_id: string; finding: Finding; reason: string | null }[];
  } | null;
  return_reason: string | null;
  first_batch_at?: string | null;
}
export type RuleCommand =
  | { action: "draft" | "revise"; number: number; settings: RuleSettings; effective_from: string; data_fields: string[]; hypothesis?: string }
  | { action: "submit"; number: number; note: string; sample: { signal_id: string; finding: Finding; reason: string | null }[] }
  | { action: "return" | "stop"; number: number; reason: string }
  | { action: "simulate" | "approve"; number: number };

export interface Demand { evidence_id: string; kind: string; summary: string; recorded_at: string }
export interface DataUse { field: string; purpose: string; approved: boolean; version: string; reason: string | null }
export interface Facts {
  data_items: { item: string; purpose: string; status: "valid" | "missing" | "expired" | "unsuitable"; required: boolean; version: string | null }[];
  capacity: { status: "available" | "full" | "unknown"; next_available_on: string | null } | null;
  renewal: { ends_at: string; mode: "manual" | "automatic"; payment: "none" | "unknown" | "failed" | "settled"; payment_id: string | null; successor_contract_id: string | null } | null;
  existing_entitlement_id: string | null;
}
/** The latest finished case for the same customer and service. */
export interface PriorOpportunity { opportunity_id: string; source: Source | null; owner_id: string | null; outcome: string; closed_at: string }
export interface Candidate extends Facts {
  signal_id: string;
  customer_id: string;
  source: Source;
  segment: string;
  campaign: string;
  condition: string;
  consent_purpose: string;
  consent_evidence_id: string | null;
  rule_number: number;
  occurred_at: string;
  evaluated_at: string;
  reason: string;
  offer: Offer | null;
  opportunity_id: string | null;
  opportunity_state: string | null;
  linked_opportunity_id: string | null;
  prior_opportunity: PriorOpportunity | null;
  owner_id: string | null;
  current_owner_id?: string | null;
  maintenance_owner_id?: string | null;
  correction_state?: "pending" | "approved" | "rejected" | null;
  assigned_at: string | null;
  mature_at: string | null;
  outcome: string | null;
  next_step_due_at: string | null;
  current_service: string | null;
  current_contract_id: string | null;
  demand: Demand | null;
  checks: { code: string; passed: boolean; reason: string | null }[];
  waiting: boolean;
  handler: string | null;
  history: { evaluated_at: string; rule_number: number; reason: string }[];
}
export interface SourceView {
  as_of: string;
  policy_state: "TBD";
  configuration: "synthetic" | "configured";
  feed_state: "ready" | "unavailable";
  assignable: boolean;
  blockers: string[];
  data_uses: DataUse[];
  active_rule: number | null;
  rules: Rule[];
  workloads?: { owner_id: string; open: number; segments: Record<string, number>; proposed: number; proposed_segments: Record<string, number> }[];
  /** Salespeople who left while still holding an open case. */
  unavailable_owner_ids?: string[];
  preview: Candidate[];
  decisions: Candidate[];
  allowed_actions: string[];
}
export interface Generation { decisions: Candidate[]; pending_signal_ids?: string[] }
export interface Kpi {
  original_denominator?: number; refund_adjustments?: number; net_successes?: number;
  assigned: number; sample: number; denominator: number; immature: number; misclassified: number; successes: number;
  valid_demand: number; minimum_sample: number; success_rate: number | null; demand_rate: number | null;
  assigned_from: string; assigned_through: string;
}
interface CohortGroup { offer: string; month: string; segment: string; campaign: string }
export interface SourceKpi {
  as_of: string;
  data_state: "synthetic" | "configured";
  cohorts: (Kpi & CohortGroup & { rule_number: number; maturity_days: number; opportunity_ids: string[]; salespeople: (Kpi & { owner_id: string })[];
    outcomes?: { outcome: string; count: number }[];
    unreported_outcomes?: string[];
    cases?: { opportunity_id: string; owner_id: string; outcome: string; original_service_active: boolean | null; mature: boolean }[];
    /** Cash, recognized revenue and refunds stay apart. null cost: finance has not settled it. */
    realized?: {
      currency: string; collected: string; recognized: string; refunded: string; cost: string | null; contribution: string | null;
      cost_state: string; expected_state: string;
    } | null;
    matures_through?: string;
  })[];
  screening: (CohortGroup & { rule_number: number; sample: number; excluded: number; exclusion_rate: number; reasons: ReasonCount[] })[];
  comparisons: (CohortGroup & { baseline_number: number; current_number: number; review_required: boolean })[];
  comparison_limits?: {
    baseline_number: number; current_number: number; month: string; changed: string[];
    before: Record<string, string | number>; after: Record<string, string | number>;
  }[];
}

export interface SourceCase extends Facts {
  opportunity: Opportunity;
  source: Source;
  rule_number: number;
  condition: string;
  segment: string;
  consent_purpose: string;
  consent_evidence_id: string | null;
  outreach_exclusion: string | null;
  assigned_at: string;
  mature_at: string;
  offer: Offer;
  recommended_at: string | null;
  current_service: string | null;
  current_contract_id: string | null;
  current_entitlement_id: string | null;
  original_service_active: boolean | null;
  failure_reason: string | null;
  outcome: string;
  next_step: string | null;
  maintenance_owner_id: string | null;
  current_maintenance_owner_id: string | null;
  facilitator_id: string | null;
  commission_recipient_id: string | null;
  conversion: Conversion | null;
  activities: SalesActivity[];
  conversion_progress: { accepted: boolean; paid: boolean; active: boolean };
  sources: { signal_id: string; source: Source; condition: string; occurred_at: string; recorded_at: string; campaign: string; consent_purpose: string; original: boolean }[];
  prior_opportunity: PriorOpportunity | null;
  demand: Demand | null;
  need_summary: string | null;
  need_confirmed: boolean;
  need_confirmed_at: string | null;
  contacts: { recorded_at: string; actor_id: string; outcome: string; next_step: string; contacted_at: string | null; channel: string | null; need_summary: string | null; next_step_due_at: string | null }[];
  next_step_due_at: string | null;
  assessment_requested_at: string | null;
  assessment_blockers: string[];
  offer_blockers: string[];
  restricted_since: string | null;
  service_cases: { id: string; category: string; priority: string; open: boolean; resolved_at: string | null }[];
  date_corrections: { signal_id: string; before: string; after: string; reason: string; recorded_at: string }[];
  withdrawn_at: string | null;
  original_owner_id?: string;
  owner_available?: boolean | null;
  transfers?: { from: string; to: string; reason: string; actor_id: string; at: string }[];
  transferees?: string[];
  open_work?: { id: string; next_action: string; due_at: string; owner_id: string | null }[];
  correction?: {
    classification: string; reason: string; state: "pending" | "approved" | "rejected"; requested_by: string; requested_at: string;
    reviewed_by: string | null; reviewed_at: string | null; review_reason: string | null;
  } | null;
  contact_attempts?: number;
  attempt_limit?: number | null;
  attempt_cooldown_days?: number | null;
  refund_adjustment?: { refund_id: string | null; conversion_id: string; at: string; state: string } | null;
  reclassified: { classification: string; reason: string; actor_id: string; recorded_at: string; service_case_id: string | null } | null;
  allowed_actions: string[];
}
export type CaseCommand =
  | { action: "recommend" | "request_assessment" }
  | {
    action: "record_outcome"; outcome: string; next_step: string; contacted_at: string | null; channel: string | null;
    need_summary: string | null; next_step_due_at: string | null;
  }
  | { action: "close_failed"; outcome: string; withdrawn_at: string | null }
  | { action: "reclassify" | "request_correction"; classification: string; reason: string }
  | { action: "reject_correction"; reason: string }
  | { action: "transfer"; owner_id: string; reason: string };

export async function sourceRequest<T>(fetcher: typeof fetch, path: string, signal?: AbortSignal, command?: {
  version: number; body: object; key: string;
}): Promise<T> {
  const headers = new Headers({ Accept: "application/json" });
  if (command) {
    headers.set("Content-Type", "application/json");
    headers.set("If-Match", `"${command.version}"`);
    headers.set("Idempotency-Key", command.key);
  }
  const response = await fetcher(`/api/v1${path}`, {
    signal, credentials: "same-origin", headers, method: command ? "POST" : "GET",
    body: command ? JSON.stringify(command.body) : undefined,
  });
  const body = await response.json();
  if (!response.ok) throw new M10ApiError(body as ApiProblem);
  return body as T;
}

export type SourceLoad<T> = { state: "loading" } | { state: "ready"; data: T } | { state: "error"; error: unknown; previous?: T };

const denied = (error: unknown) => error instanceof M10ApiError && [401, 403, 404].includes(error.problem.status);

export function useSourceQuery<T>(fetcher: typeof fetch, path: string) {
  const [stored, setStored] = useState<{ fetcher: typeof fetch; path: string; load: SourceLoad<T> } | null>(null);
  const [revision, setRevision] = useState(0);
  // Another path or another identity never shows the previous result.
  const result: SourceLoad<T> = stored?.fetcher === fetcher && stored.path === path ? stored.load : { state: "loading" };
  useEffect(() => {
    const controller = new AbortController();
    sourceRequest<T>(fetcher, path, controller.signal)
      .then((data) => { if (!controller.signal.aborted) setStored({ fetcher, path, load: { state: "ready", data } }); })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        // A failed refresh keeps the last result for reading. A lost permission removes it.
        setStored((old) => {
          const same = old?.fetcher === fetcher && old.path === path && !denied(error) ? old.load : null;
          const previous = same?.state === "ready" ? same.data : same?.state === "error" ? same.previous : undefined;
          return { fetcher, path, load: { state: "error", error, previous } };
        });
      });
    return () => controller.abort();
  }, [fetcher, path, revision]);
  return {
    result, reload: () => setRevision((value) => value + 1),
    replace: (data: T) => setStored({ fetcher, path, load: { state: "ready", data } }),
  };
}

type Command = { url: string; version: number; body: object; key: string; sent: string; label: string };

/** Only an answer that names its problem is a result. Anything else leaves the original command open. */
function settled(error: unknown): error is M10ApiError {
  return error instanceof M10ApiError && Boolean(error.problem?.code)
    && (error.problem.status < 500 || error.problem.code === "dependency_unavailable");
}

/**
 * Sends one versioned command at a time. While its answer is unknown no other command
 * may start, and the lookup repeats the same key, so the server never applies it twice.
 */
export function useSourceCommand<T>(fetcher: typeof fetch, scope: string) {
  const store = useContext(Drafts);
  const slot = `crm-command:${scope}`;
  const [unknown, setUnknown] = useState<Command | null>(() => {
    const saved = store?.get(slot);
    return saved ? JSON.parse(saved) as Command : null;
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<M10ApiError | null>(null);

  async function send(command: Command): Promise<T | null> {
    setBusy(true);
    setError(null);
    try {
      const response = await sourceRequest<T>(fetcher, command.url, undefined, command);
      store?.delete(slot);
      setUnknown(null);
      return response;
    } catch (failure) {
      if (settled(failure)) {
        store?.delete(slot);
        setUnknown(null);
        setError(failure);
      } else {
        store?.set(slot, JSON.stringify(command));
        setUnknown(command);
      }
      return null;
    } finally { setBusy(false); }
  }

  return {
    busy: busy || unknown !== null, sending: busy, error, unknown,
    clear: () => setError(null),
    run: (url: string, version: number, body: Command["body"], label: string) =>
      send({ url, version, body, label, key: idempotencyKey("crm-source"), sent: new Date().toISOString() }),
    query: () => unknown ? send(unknown) : Promise.resolve(null),
  };
}
