import { useEffect, useState } from "react";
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
}
export interface ReasonCount { reason: string; count: number }
export interface Rule {
  number: number;
  revision: number;
  status: "draft" | "simulated" | "approved" | "returned";
  maker_id: string | null;
  checker_id: string | null;
  effective_from: string;
  condition: string;
  consent_purpose: string;
  settings: RuleSettings;
  simulation: { at: string; sample: number; baseline_number: number | null; baseline: ReasonCount[]; draft: ReasonCount[] } | null;
}
export type RuleCommand =
  | { action: "draft"; number: number; settings: RuleSettings; effective_from: string }
  | { action: "simulate" | "approve" | "return"; number: number };

export interface Candidate {
  signal_id: string;
  customer_id: string;
  segment: string;
  consent_evidence_id: string | null;
  rule_number: number;
  evaluated_at: string;
  reason: string;
  offer: Offer | null;
  opportunity_id: string | null;
  owner_id: string | null;
  assigned_at: string | null;
  mature_at: string | null;
  outcome: string | null;
}
export interface SourceView {
  as_of: string;
  policy_state: "TBD";
  configuration: "synthetic" | "configured";
  active_rule: number | null;
  rules: Rule[];
  preview: Candidate[];
  decisions: Candidate[];
  allowed_actions: string[];
}
export interface Kpi {
  assigned: number; sample: number; denominator: number; immature: number; successes: number;
  valid_demand: number; minimum_sample: number; success_rate: number | null; demand_rate: number | null;
  assigned_from: string; assigned_through: string;
}
interface CohortGroup { offer: string; month: string; segment: string; campaign: string }
export interface SourceKpi {
  as_of: string;
  data_state: "synthetic" | "configured";
  cohorts: (Kpi & CohortGroup & { rule_number: number; maturity_days: number; opportunity_ids: string[]; salespeople: (Kpi & { owner_id: string })[] })[];
  screening: (CohortGroup & { rule_number: number; sample: number; excluded: number; exclusion_rate: number; reasons: ReasonCount[] })[];
  comparisons: (CohortGroup & { baseline_number: number; current_number: number; review_required: boolean })[];
}

export interface SourceCase {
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
  allowed_actions: string[];
}
export type CaseCommand =
  | { action: "recommend" }
  | { action: "record_outcome"; outcome: string; next_step: string }
  | { action: "close_failed"; outcome: string };

export async function sourceRequest<T>(fetcher: typeof fetch, path: string, signal?: AbortSignal, command?: {
  version: number; body: RuleCommand | CaseCommand | { number: number }; key: string;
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

export type SourceLoad<T> = { state: "loading" } | { state: "ready"; data: T } | { state: "error"; error: unknown };

export function useSourceQuery<T>(fetcher: typeof fetch, path: string) {
  const [result, setResult] = useState<SourceLoad<T>>({ state: "loading" });
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setResult({ state: "loading" });
    sourceRequest<T>(fetcher, path, controller.signal)
      .then((data) => { if (!controller.signal.aborted) setResult({ state: "ready", data }); })
      .catch((error: unknown) => { if (!controller.signal.aborted) setResult({ state: "error", error }); });
    return () => controller.abort();
  }, [fetcher, path, revision]);
  return { result, reload: () => setRevision((value) => value + 1) };
}

/** Reuses the same key if the outcome of the previous identical request was unknown. */
export function commandKey(operation: string, pending: { current: { request: string; key: string } | null }, request: unknown) {
  const fingerprint = JSON.stringify(request);
  if (pending.current?.request !== fingerprint) pending.current = { request: fingerprint, key: idempotencyKey(operation) };
  return pending.current.key;
}
