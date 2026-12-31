import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { currentPath } from "../../platform";
import { FetchM03Api, M03ApiError } from "../kyc_suitability/api";
import type { SuitabilityAssessment } from "../kyc_suitability/types";
import { ActionError, describe, type ScreenProps } from "../../screens/common";
import { StatePanel } from "../../shell/states";
import { fetchDevIdentities, idempotencyKey } from "../../shell/runtime";
import { ClarificationDrawer, historyLabel, marketRisk, resultLabel, reasonText, supportsEligibility, timestamp } from "./ClarificationDrawer";
import { validClarification } from "./ClarificationCase";
import { EvaluationFacts } from "./CustomerProfileFacts";
import { ContractImpactPanel, type HandlingDraft } from "./ContractImpactPanel";
import { handlingLabels, judgementLabels, type Judgement, type JudgementAction } from "./judgements";

export type MatchingState = "eligible" | "needs_review" | "excluded" | "no_match";

interface MatchingRun {
  evaluation_version: number;
  evaluated_at: string;
  state: MatchingState;
  rule_version: string;
}

interface Candidate {
  portfolio_ref: string;
  listing_version: number;
  name: string;
  market: string;
  risk_level: string;
  risk_as_of: string;
  description_version: string;
  description: string;
  state: MatchingState;
  reason: string;
  sale_status?: "available" | "unavailable" | "unknown";
  offer: {
    offer_version: string;
    service_name: string;
    term_months: number;
    amount: string;
    currency: string;
    billing_interval: string;
  } | null;
}

export interface MatchingView {
  version: number;
  evaluation_version: number | null;
  evaluated_at: string | null;
  rule_version: string | null;
  profile_version: string | null;
  assessment_ref: string | null;
  cohort: string | null;
  state: MatchingState;
  reason: string;
  stale: boolean;
  clarification_requested: boolean;
  candidates: Candidate[];
  history: MatchingRun[];
}

interface Metrics {
  cohort: string;
  as_of: string;
  evaluated_members: number;
  matched_members: number;
  recommended_portfolios: number;
  subscribed_portfolios: number;
  match_rate: number | null;
  acceptance_rate: number | null;
  no_match_reasons: { reason: string; members: number }[];
  due_reassessments: number;
  completed_reassessments: number;
  overdue_reassessments: number;
  reassessment_rate: number | null;
}

const intervalLabels: Record<string, string> = { year: "年繳", month: "月繳", one_time: "單次" };
const percentage = (value: number | null) => value === null ? "不可計算" : new Intl.NumberFormat("zh-TW", {
  style: "percent", maximumFractionDigits: 1,
}).format(value);

const noDrafts = {
  judgement: { action: "", reason: "" }, handling: { contract_id: "", handling: "", reason: "" } as HandlingDraft,
};
const actionLabels = { evaluate: "重新評估", request_clarification: "請求釐清", ...judgementLabels };
type Action = keyof typeof actionLabels;
type Attempt = {
  kind: "unknown" | "changed";
  scope: string;
  action: Action;
  key: string;
  sent: string;
  version: number;
  evaluation: number | null;
  reference?: string;
  minimumVersion?: number;
  // Only for a professional judgement. The replay must send the exact original body.
  judgement?: Judgement;
};
type Page = { endpoint: string; run: number | null; attempt?: Attempt; recoverRun?: number } & (
  | { kind: "loading" | "sending" | "check" }
  | { kind: "denied"; reference: string }
  | { kind: "mismatch" }
  | { kind: "recovery"; scope: string; attempt: Attempt; at: string; view: Pick<MatchingView, "version" | "evaluation_version"> }
  | { kind: "failed"; reference: string; previous?: { at: string; content: string } }
  | { kind: "ready"; scope: string; view: MatchingView; runLabels: ReadonlyMap<string, string>; at: string;
      error?: string; earlierRuns?: number[] }
);

function runKey(run: MatchingRun) {
  return JSON.stringify([run.evaluation_version, run.evaluated_at, run.rule_version, run.state]);
}

// Keep only labels for unchanged summaries in this authorized customer's history.
function historyLabels(view: MatchingView, scope: string, previous: Page | null) {
  const prior = previous?.kind === "ready" && previous.scope === scope ? previous.runLabels : undefined;
  return new Map(view.history.map(run => {
    const key = runKey(run);
    return [key, historyLabel(view, run, prior?.get(key))];
  }));
}

// Only App knows which identity it used to construct authorizedFetch.
// A fresh roster can disqualify that identity, never select a replacement.
export async function requestScope(identity: ScreenProps["identity"], endpoint: string, signal: AbortSignal) {
  const reviewer = "suitability_reviewer";
  if (!identity?.key || !identity.actor_id || !identity.roles.includes(reviewer)) return null;
  // An unavailable roster cannot confirm access. Keep cancellation distinct so a
  // superseded read (or a contract timeout) cannot revoke a newer view.
  const roster = await fetchDevIdentities(signal).catch(() => null);
  signal.throwIfAborted();
  if (!Array.isArray(roster)) return null;
  const matches = roster.filter(row => row?.key === identity.key);
  if (matches.length !== 1) return null;
  const [actor] = matches;
  if (!actor || actor.actor_id !== identity.actor_id || actor.actor_type !== identity.actor_type
    || !Array.isArray(actor.roles) || !actor.roles.includes(reviewer)) return null;
  return JSON.stringify(["portfolio-matching:v1", identity.actor_id, endpoint]);
}

const isJudgement = (action: string): action is JudgementAction => Object.hasOwn(judgementLabels, action);

function validJudgement(row: Attempt) {
  if (!isJudgement(row.action)) return row.judgement === undefined;
  const judgement: unknown = row.judgement;
  if (!isRecord(judgement) || judgement.action !== row.action || typeof judgement.reason !== "string"
    || !judgement.reason.trim() || [...judgement.reason].length > 1000) return false;
  const names = Object.keys(judgement).sort().join();
  return row.action !== "propose_service_handling" ? names === "action,reason"
    : names === "action,contract_id,handling,reason" && typeof judgement.contract_id === "string"
      && /^[0-9a-f-]{36}$/.test(judgement.contract_id) && typeof judgement.handling === "string"
      && Object.hasOwn(handlingLabels, judgement.handling);
}

// The v1 command contract fixes POST, the suffix of each action and the entire
// JSON body. Never deserialize arbitrary URLs, headers or responses.
function readAttempt(scope: string): Attempt | undefined {
  const raw = sessionStorage.getItem(scope);
  if (raw === null) return;
  const row: Attempt = JSON.parse(raw);
  if (row.scope !== scope || !["unknown", "changed"].includes(row.kind)
    || !Object.hasOwn(actionLabels, row.action) || !validJudgement(row)
    || typeof row.key !== "string" || !/^portfolio-matching:[a-f0-9-]{36}$/.test(row.key)
    || !Number.isSafeInteger(row.version) || row.version < 1
    || !(row.evaluation === null || Number.isSafeInteger(row.evaluation) && row.evaluation > 0)
    || typeof row.sent !== "string" || !Number.isFinite(Date.parse(row.sent))
    || (row.minimumVersion !== undefined && (!Number.isSafeInteger(row.minimumVersion) || row.minimumVersion < row.version))
    || (row.reference !== undefined && typeof row.reference !== "string")) throw new Error("MATCHING_RECORD");
  return row;
}

// The authorization check is per reviewer and customer. The pending request is
// narrower: a later assessment for that customer must not inherit a judgement.
function attemptScope(scope: string, assessmentRef: string | null, evaluation: number | null) {
  if (assessmentRef !== null) return JSON.stringify([scope, assessmentRef]);
  // Only the very first evaluation has no run. A missing Profile on a committed
  // run still has an immutable evaluation number, even without a detail route.
  return evaluation === null ? scope : `${scope}:evaluation:${evaluation}`;
}

// The server's history list is capped at 20. Discover only this reviewer's
// local run numbers. Opening a receipt still requires an authorized history GET.
function earlierRuns(scope: string, current: MatchingView, legacy?: Attempt) {
  const prefix = `${scope}:evaluation:`;
  const runs = new Set<number>();
  if (legacy && superseded(legacy, current)) runs.add(legacy.evaluation);
  for (const name of Object.keys(sessionStorage)) {
    if (!name.startsWith(prefix)) continue;
    const run = Number(name.slice(prefix.length));
    if (positiveInteger(run) && run < (current.evaluation_version ?? 0) && name === attemptScope(scope, null, run)) {
      runs.add(run);
    }
  }
  return [...runs].sort((a, b) => b - a);
}

function replaceAttempt(scope: string, before?: Attempt, after?: Attempt) {
  if (JSON.stringify(readAttempt(scope)) !== JSON.stringify(before)) throw new Error("MATCHING_CHANGED");
  if (after) sessionStorage.setItem(scope, JSON.stringify(after));
  else sessionStorage.removeItem(scope);
}

function minimumVersion(attempt: Attempt) {
  return attempt.minimumVersion ?? attempt.version;
}

// Only authorized current reads advance the floor. Historical views and
// replay receipts can legitimately be older than the latest workspace.
function observeCurrent(attempt: Attempt, version: number) {
  if (version <= minimumVersion(attempt)) return attempt;
  const updated = { ...attempt, minimumVersion: version };
  replaceAttempt(attempt.scope, attempt, updated);
  return updated;
}

// With a strictly older If-Match the service can return the original receipt
// or reject the command (412), but cannot apply it to the newer assessment.
function superseded(attempt: Attempt, current: MatchingView): attempt is Attempt & { evaluation: number } {
  return attempt.evaluation !== null && current.evaluation_version !== null
    && current.evaluation_version > attempt.evaluation && current.version > attempt.version
    && current.version >= minimumVersion(attempt);
}

export function reference(response: Response) {
  return response.headers.get("X-Correlation-Id") ?? `HTTP ${response.status}`;
}

export function denied(response: Response) {
  return [401, 403, 404].includes(response.status);
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function positiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

export function strings(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(item => typeof item === "string");
}

export function nullableString(value: unknown) {
  return value === null || typeof value === "string";
}

function evaluationState(value: unknown) {
  return value === "eligible" || value === "needs_review" || value === "no_match";
}

function validRun(row: unknown): row is MatchingRun {
  return isRecord(row) && positiveInteger(row.evaluation_version) && evaluationState(row.state)
    && typeof row.evaluated_at === "string" && typeof row.rule_version === "string";
}

function validOffer(offer: unknown): offer is Candidate["offer"] {
  return offer === null || (isRecord(offer) && typeof offer.offer_version === "string"
    && typeof offer.service_name === "string" && positiveInteger(offer.term_months)
    && typeof offer.amount === "string" && typeof offer.currency === "string"
    && (offer.billing_interval === "month" || offer.billing_interval === "year" || offer.billing_interval === "one_time"));
}

// Evidence quality (including unknown risk codes and incomplete display text)
// belongs to resultLabel. Only reject malformed projection fields here.
function validCandidate(row: unknown): row is Candidate {
  return isRecord(row) && typeof row.portfolio_ref === "string" && positiveInteger(row.listing_version)
    && typeof row.name === "string" && typeof row.market === "string" && typeof row.risk_level === "string"
    && typeof row.risk_as_of === "string" && typeof row.description_version === "string"
    && typeof row.description === "string" && typeof row.reason === "string"
    && (row.state === "eligible" || row.state === "needs_review" || row.state === "excluded")
    && (row.sale_status === undefined || row.sale_status === "available"
      || row.sale_status === "unavailable" || row.sale_status === "unknown")
    && validOffer(row.offer);
}

function validView(data: unknown): data is MatchingView {
  return isRecord(data) && positiveInteger(data.version) && evaluationState(data.state)
    && (data.evaluation_version === null || positiveInteger(data.evaluation_version))
    && nullableString(data.evaluated_at) && nullableString(data.rule_version) && typeof data.reason === "string"
    && typeof data.declined === "boolean" && nullableString(data.handoff_id)
    && nullableString(data.profile_version) && nullableString(data.assessment_ref) && nullableString(data.cohort)
    && typeof data.stale === "boolean" && typeof data.clarification_requested === "boolean"
    && Array.isArray(data.candidates) && data.candidates.every(validCandidate)
    && Array.isArray(data.history) && data.history.every(validRun);
}

async function readView(response: Response): Promise<MatchingView> {
  const data: unknown = await response.json();
  if (response.status !== 200 || !validView(data)) throw new Error("INVALID_MATCHING_VIEW");
  return data;
}

function summary(view: MatchingView) {
  return `評估 ${view.evaluation_version ?? "尚未建立"} · ${view.rule_version ?? "尚無規則版"}`;
}

function customerEndpoint(id: string) {
  return `/api/v1/customers/${encodeURIComponent(id)}/portfolio-matching`;
}

const uuid = /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i;

// The route and every retry must resolve the same immutable M03 record.
export async function readAssessment(fetcher: typeof fetch, id: string, signal?: AbortSignal) {
  const api = new FetchM03Api("/api/v1", async (url, init) => {
    const response = await fetcher(url, { ...init, signal, cache: "no-store" });
    // A refusal may have no JSON body. Never render provider details or distinguish a hidden record.
    if (denied(response)) {
      // Drain it so the browser can finish the exchange, but never delay the refusal on a stalled body.
      void response.text().catch(() => undefined);
      throw new M03ApiError({ status: 403, code: "assessment_denied",
        correlation_id: reference(response), detail: "無權限或找不到評估", retryable: false });
    }
    return response;
  });
  const { value, etag } = await api.getSuitabilityAssessment(id);
  if (!uuid.test(id) || value.id !== id.toLowerCase() || !uuid.test(value.customer_id)
    || !positiveInteger(value.version) || etag !== `"${value.version}"`
    || !strings(value.conditions) || !strings(value.allowed_actions)) {
    throw new Error("INVALID_ASSESSMENT");
  }
  return value;
}

export function MatchingScreen({ fetcher, identity, path, assessment, renderDetail }: Pick<ScreenProps, "fetcher" | "identity" | "path"> & {
  assessment: SuitabilityAssessment | null;
  renderDetail?: (value: SuitabilityAssessment) => ReactNode;
}) {
  const original = assessment?.customer_id.toLowerCase();
  const [detail, setDetail] = useState<SuitabilityAssessment | null>(null);
  const [lookup, setLookup] = useState(original ?? "");
  const input = useRef<HTMLInputElement>(null);
  const customer = lookup.trim().toLowerCase();
  const different = !!original && customer !== original;
  const lookupTarget = customer && !different ? customerEndpoint(customer) : null;
  const [page, setPage] = useState<Page | null>(null);
  // Unsent text survives closing the drawer and a failed command, never a change of customer.
  const [drafts, setDrafts] = useState(noDrafts);
  const draftRun = useRef<string | null>(null);
  const [verified, setVerified] = useState<MatchingView | null>(null);
  function selectRun(data: MatchingView) {
    const key = JSON.stringify([customer, data.assessment_ref, data.evaluation_version]);
    if (draftRun.current !== key) setDrafts(noDrafts);
    draftRun.current = key;
  }
  const [notice, setNotice] = useState<string | null>(null);
  const [eligibleOnly, setEligibleOnly] = useState(false);
  const concealed = !!assessment && (!detail || page?.kind === "denied");
  useLayoutEffect(() => {
    if (page?.kind !== "denied") return;
    setDetail(null);
    setDrafts(noDrafts);
    setVerified(null);
    setNotice(null);
    setEligibleOnly(false);
  }, [page?.kind]);
  const active = useRef<AbortController | null>(null);
  useLayoutEffect(() => () => active.current?.abort(), [fetcher, identity, path]);
  useEffect(() => {
    if (original) void load(customerEndpoint(original));
  }, [original]);

  function editLookup(value: string) {
    // Invalidate synchronously, including a preflight that hasn't issued the POST yet.
    active.current?.abort();
    setLookup(value);
    setPage(null);
    setDrafts(noDrafts);
    setNotice(null);
    setEligibleOnly(false);
  }

  function isTarget(endpoint: string) {
    return endpoint === lookupTarget && input.current?.value.trim().toLowerCase() === customer
      && currentPath().split("?")[0] === path;
  }

  function begin() {
    active.current?.abort();
    active.current = new AbortController();
    return active.current.signal;
  }

  const view = page?.kind === "ready" ? page.view : null;
  // Metrics and the staff view share the same reviewer authorization. A late
  // refusal belongs only to the view which started that metrics request.
  const denyView = useCallback((reference: string) => {
    setPage(current => current?.kind === "ready" && current.view === view
      ? { kind: "denied", endpoint: current.endpoint, run: current.run, reference } : current);
  }, [view]);
  const requestedRun = page?.run ?? null;
  const attempt = page?.attempt;
  const checked = page?.kind === "ready" || page?.kind === "recovery" ? page : null;
  const status = attempt?.kind === "changed" && checked && checked.view.version > attempt.version
    && checked.view.version >= minimumVersion(attempt) ? "compare" : attempt?.kind;
  const clarified = attempt?.action === "request_clarification" && view && view.version > attempt.version
    && view.evaluation_version === attempt.evaluation && view.clarification_requested;
  const aligned = view !== null && page?.endpoint === lookupTarget && requestedRun === null && (!assessment || verified === view);
  const canReplay = aligned || (page?.kind === "recovery" && page.endpoint === lookupTarget);
  const editable = aligned && !attempt;
  const eligible = view && !view.stale && requestedRun === null && view.state === "eligible" && view.reason === "eligible_listings"
    ? view.candidates.filter(row => row.sale_status === "available" && supportsEligibility(view, row)) : [];
  const needsReview = !!view && (view.state === "needs_review" || view.candidates.some(row => row.state === "needs_review"));
  // Only a withdrawn No Match can be renewed with unchanged inputs. An
  // unavailable catalogue also yields source_unavailable, but its run was needs_review.
  const withdrawnNoMatch = view?.reason === "source_unavailable" && view.history.some(run =>
    run.evaluation_version === view.evaluation_version && run.state === "no_match");
  const canReevaluate = view && (view.stale || view.evaluation_version === null || withdrawnNoMatch);
  const allowed = {
    evaluate: editable && canReevaluate,
    // The customer can dispute a No Match too. The clarification itself changes no conclusion.
    request_clarification: editable && (needsReview || view.state === "no_match") && !view.stale
      && view.evaluation_version !== null && !view.clarification_requested,
  };

  // The immutable run, not the newest assessment for this customer, identifies
  // the source of an old command. A failed lookup never releases the lock.
  async function readOriginal(endpoint: string, evaluation: number, signal: AbortSignal) {
    const response = await fetcher(endpoint + `?evaluation_version=${evaluation}`, { signal, cache: "no-store" });
    if (signal.aborted) return;
    if (denied(response)) {
      setPage({ endpoint, run: null, kind: "denied", reference: reference(response) });
      return;
    }
    const prior = await readView(response);
    if (signal.aborted) return;
    if (prior.evaluation_version !== evaluation || (prior.assessment_ref !== null && !prior.assessment_ref.trim())) {
      throw new Error("MATCHING_ORIGINAL_UNKNOWN");
    }
    return prior;
  }

  async function load(endpoint: string, run: number | null = null, saved: string | null = null, recoverRun?: number) {
    // While concealed there is no input. Only the original, current read may start.
    if (concealed) {
      if (!original || endpoint !== customerEndpoint(original) || different || run !== null
        || recoverRun !== undefined || currentPath().split("?")[0] !== path) return;
    } else if (!isTarget(endpoint)) return;
    const signal = begin();
    setNotice(saved);
    setEligibleOnly(false);
    if (page?.endpoint !== endpoint) setDrafts(noDrafts);
    const samePage = page?.endpoint === endpoint && page.run === run && page.recoverRun === recoverRun;
    const target = { endpoint, run, recoverRun,
      attempt: samePage && attempt?.kind === "changed" ? attempt : undefined };
    const previous = !samePage ? undefined
      : page.kind === "ready" ? { at: page.at, content: `${summary(page.view)} · 舊結果已過期，不可供新申辦` }
      : page.kind === "failed" ? page.previous : undefined;
    setPage({ endpoint, run, kind: "loading" });
    try {
      // The first load follows the host's GET. Following a denial, discard that snapshot
      // and keep the replacement out of the DOM until matching and history agree.
      let resolved = detail ?? assessment;
      if (assessment && concealed && page) {
        resolved = await readAssessment(fetcher, assessment.id, signal);
        if (signal.aborted) return;
        if (resolved.customer_id.toLowerCase() !== original || resolved.version !== assessment.version
          || resolved.tenant_id !== assessment.tenant_id || resolved.application_id !== assessment.application_id
          || resolved.kyc_submission_id !== assessment.kyc_submission_id) {
          throw new Error("INVALID_ASSESSMENT");
        }
      }
      const response = await fetcher(endpoint + (run === null ? "" : `?evaluation_version=${run}`), { signal, cache: "no-store" });
      if (signal.aborted) return;
      if (denied(response)) {
        setPage({ endpoint, run, kind: "denied", reference: reference(response) });
      } else if (!response.ok) {
        setPage({ ...target, kind: "failed", reference: reference(response), previous });
      } else {
        const data = await readView(response);
        if (signal.aborted) return;
        if (run !== null && data.evaluation_version !== run) throw new Error("WRONG_MATCHING_RUN");
        const scope = await requestScope(identity, endpoint, signal);
        if (signal.aborted) return;
        if (!scope) {
          setPage({ endpoint, run, kind: "denied", reference: "MATCHING_IDENTITY" });
          return;
        }
        let pending: Attempt | undefined;
        let earlier: number[] | undefined;
        if (run === null) {
          // The v1 key can coexist with a later assessment's own request.
          // Leave the v1 record untouched when it belongs to another assessment.
          const legacy = readAttempt(scope);
          let source = data.assessment_ref;
          if (legacy && legacy.evaluation !== null && legacy.evaluation !== data.evaluation_version) {
            const prior = await readOriginal(endpoint, legacy.evaluation, signal);
            if (signal.aborted || prior === undefined) return;
            source = prior.assessment_ref;
          }
          // A null reference from a verified history row belongs to that run,
          // never to the newly supplied Profile. It has no assessment route.
          const targetRef = recoverRun !== undefined ? null : assessment?.id ?? data.assessment_ref;
          const targetScope = attemptScope(scope, targetRef, recoverRun ?? data.evaluation_version);
          // A first evaluation has no prior run. Keep its lock through the first result.
          const legacyScope = legacy && attemptScope(scope, source, legacy.evaluation ?? data.evaluation_version);
          const entry = legacyScope === targetScope ? legacy : readAttempt(targetScope);
          if (recoverRun !== undefined || (assessment && targetRef !== data.assessment_ref)) {
            setDrafts(noDrafts);
            if (!entry || !superseded(entry, data)
              || (recoverRun !== undefined && (assessment || entry.evaluation !== recoverRun))) {
              setDetail(resolved);
              setPage({ endpoint, run, kind: "mismatch" });
              return;
            }
            // Even a case-scoped key must agree with the authorized history.
            if (entry !== legacy) {
              const prior = await readOriginal(endpoint, entry.evaluation, signal);
              if (signal.aborted || prior === undefined) return;
              if (prior.assessment_ref !== targetRef) throw new Error("MATCHING_ORIGINAL_UNKNOWN");
            }
            const { version, evaluation_version } = data;
            const observed = observeCurrent(entry, version);
            setDetail(resolved);
            setPage({ endpoint, run, scope, recoverRun, kind: "recovery", attempt: observed,
              view: { version, evaluation_version }, at: new Date().toISOString() });
            return;
          }
          if (!assessment) earlier = earlierRuns(scope, data, source === null ? legacy : undefined);
          if (entry) pending = observeCurrent(entry, data.version);
          selectRun(data);
        }
        const runLabels = historyLabels(data, scope, page);
        setDetail(resolved);
        setPage({ endpoint, run, scope, attempt: pending, earlierRuns: earlier,
          kind: "ready", view: data, runLabels, at: new Date().toISOString() });
      }
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof M03ApiError && error.problem.status === 403) {
        setPage({ endpoint, run, kind: "denied", reference: error.problem.correlation_id });
      } else setPage({ ...target, kind: "failed", reference: "MATCHING_READ", previous });
    }
  }

  function lookupCustomer(event: FormEvent) {
    event.preventDefault();
    if (lookupTarget) void load(lookupTarget);
  }

  // Ignore a second click from the same render once begin() replaces its signal.
  const renderedSignal = active.current?.signal;
  async function command(action: Action, replay?: Attempt, judgement?: Judgement) {
    if (!checked || renderedSignal?.aborted || !isTarget(checked.endpoint)) return;
    const { endpoint, scope } = checked;
    let request: Attempt;
    if (replay) {
      if (!canReplay || replay !== attempt || replay.kind !== "unknown") return;
      request = replay;
    } else {
      if (checked.kind !== "ready" || !editable || (isJudgement(action) ? !judgement : !allowed[action])) return;
      request = {
        scope: attemptScope(scope, checked.view.assessment_ref, checked.view.evaluation_version), kind: "unknown", action,
        key: idempotencyKey("portfolio-matching"), sent: new Date().toISOString(),
        version: checked.view.version, evaluation: checked.view.evaluation_version, ...(judgement && { judgement }),
      };
    }
    const storage = request.scope;
    setNotice(null);
    setEligibleOnly(false);
    const signal = begin();
    const target = { endpoint, run: null, recoverRun: checked.recoverRun };
    setPage({ ...target, kind: "sending" });
    try {
      if (replay) {
        // Replay can execute a never-received request. Require explicit intent
        // and a fresh authorized read of the original target before that POST.
        const current = await fetcher(endpoint, { signal, cache: "no-store" });
        if (signal.aborted) return;
        if (denied(current)) {
          setPage({ ...target, kind: "denied", reference: reference(current) });
          return;
        }
        const latest = await readView(current);
        if (signal.aborted) return;
        if (checked.kind === "recovery") {
          if (!superseded(replay, latest) || (assessment ? latest.assessment_ref === assessment.id
            : checked.recoverRun !== replay.evaluation)) {
            throw new Error("MATCHING_STALE");
          }
          const prior = await readOriginal(endpoint, replay.evaluation, signal);
          if (signal.aborted || prior === undefined) return;
          if (prior.assessment_ref !== (assessment?.id ?? null)) throw new Error("MATCHING_ORIGINAL_UNKNOWN");
        } else if (latest.assessment_ref !== checked.view.assessment_ref
          || (latest.assessment_ref === null && latest.evaluation_version !== checked.view.evaluation_version)) {
          if (!assessment) return void load(endpoint);
          setPage({ ...target, kind: "mismatch" });
          return;
        }
        if (latest.version < minimumVersion(replay)
          || (latest.version === replay.version && latest.evaluation_version !== replay.evaluation)) {
          throw new Error("MATCHING_STALE");
        }
        request = { ...replay, minimumVersion: latest.version };
      }
      const verified = await requestScope(identity, endpoint, signal);
      if (signal.aborted || !isTarget(endpoint)) return;
      if (verified !== scope) {
        setPage({ ...target, kind: "denied", reference: "MATCHING_IDENTITY" });
        return;
      }
      replaceAttempt(storage, replay, request);
    } catch {
      if (!signal.aborted) setPage({ ...target, kind: "failed", reference: "MATCHING_RECOVERY" });
      return;
    }
    try {
      const response = await fetcher(endpoint + (request.judgement ? "/clarification" : "/evaluations"), {
        method: "POST", signal,
        headers: { "Content-Type": "application/json", "If-Match": `"${request.version}"`,
          "Idempotency-Key": request.key },
        body: JSON.stringify(request.judgement ?? { action: request.action }),
      });
      if (signal.aborted) return;
      if (response.status === 412) {
        const changed: Attempt = { ...request, kind: "changed", reference: reference(response) };
        replaceAttempt(storage, request, changed);
        setPage({ ...target, kind: "check", attempt: changed });
        return;
      }
      if (denied(response)) {
        if (!replay) {
          try { replaceAttempt(storage, request); } catch { /* Keep the view denied even if storage is unavailable. */ }
        }
        setPage({ ...target, kind: "denied", reference: reference(response) });
        return;
      }
      if (!replay && checked.kind === "ready" && [400, 409, 422, 428, 429].includes(response.status)) {
        const problem = await response.json().catch(() => null);
        if (signal.aborted) return;
        replaceAttempt(storage, request);
        setPage({ ...checked, error: problem?.code ? describe({ problem }) : `請核對資料後再操作（${reference(response)}）` });
        return;
      }
      const replayed = response.headers.get("Idempotency-Replayed");
      if (checked.kind === "recovery" && replayed !== "true") {
        throw new Error("MATCHING_RECEIPT");
      }
      if (response.ok && request.judgement) {
        const data: unknown = await response.json();
        if (signal.aborted) return;
        const customer = decodeURIComponent(endpoint.split("/")[4] ?? "");
        if (response.status !== 200 || !validClarification(data, customer) || data.version < request.version
          || data.evaluation_version !== request.evaluation
          || !["true", "false"].includes(replayed ?? "")) throw new Error("MATCHING_RECEIPT");
        replaceAttempt(storage, request);
        const kind = request.action === "propose_service_handling" ? "handling" : "judgement";
        setDrafts(current => ({ ...current, [kind]: noDrafts[kind] }));
        if (checked.kind === "recovery") confirmReceipt(endpoint, request);
        else await load(endpoint, null, `已保存：${actionLabels[request.action]}。規則結果與契約不變。`);
        return;
      }
      if (response.ok) {
        const data = await readView(response);
        // Clarification records the existing run. Only evaluate can produce a new one.
        const originalRef = checked.kind === "ready" ? checked.view.assessment_ref : assessment?.id ?? null;
        if (signal.aborted) return;
        if (data.version < request.version || (replay && !["true", "false"].includes(replayed ?? ""))
          || (request.action === "request_clarification"
            && (!data.clarification_requested || data.evaluation_version !== request.evaluation
              || data.assessment_ref !== originalRef))) {
          throw new Error("MATCHING_RECEIPT");
        }
        replaceAttempt(storage, request);
        // A receipt may be older than the currently displayed evaluation.
        if (checked.kind === "recovery") confirmReceipt(endpoint, request);
        else if (replay || checked.earlierRuns?.length || (assessment && data.assessment_ref !== assessment.id)) await load(endpoint);
        else {
          selectRun(data);
          setPage({ ...target, scope, kind: "ready", view: data,
            runLabels: historyLabels(data, scope, page), at: new Date().toISOString() });
        }
        return;
      }
    } catch {
      if (signal.aborted) return;
      // A dropped response, including an unreadable 200, cannot prove the write failed.
    }
    setPage({ ...target, kind: "check", attempt: request });
  }

  function confirmReceipt(endpoint: string, request: Attempt) {
    const message = `已核對原命令收據（${actionLabels[request.action]}），未再次執行。`;
    if (!assessment) return void load(endpoint, null, message);
    setNotice(message);
    setPage({ endpoint, run: null, kind: "mismatch" });
  }

  const refresh = () => { if (page) void load(page.endpoint, page.run, null, page.recoverRun); };
  const checking = page?.kind === "check" || !!checked;
  const subject = checked ? decodeURIComponent(checked.endpoint.split("/")[4] ?? "") : "";
  const panel = <section className="panel" aria-labelledby="matching-title">
    <h3 id="matching-title">投資屬性與模型組合匹配</h3>
    {concealed ? <button type="button" disabled={!page || page.kind === "loading"}
      onClick={() => original && void load(customerEndpoint(original))}>查詢</button> : <>
      {detail && <p>原案客戶 {original} · 適合度評估 {detail.id}（版本 {detail.version}）</p>}
      <form className="lookup" onSubmit={lookupCustomer}>
        <label>客戶 ID<input ref={input} required type="text" value={lookup} aria-invalid={different}
          onChange={(event) => editLookup(event.target.value)} /></label>
        <button type="submit" disabled={different}>查詢</button>
        {different && original && <button type="button" onClick={() => editLookup(original)}>帶回原案客戶</button>}
      </form>
      {different && <p role="alert">客戶 ID 與原案不符。請帶回原案客戶後重新查詢，或由其他客戶的 360 開啟評估。</p>}
    </>}
    {page?.kind === "mismatch" && <p role={notice ? "status" : "alert"}>
      {notice ?? "目前匹配結果與原案評估不符，無法送出。"}
      <a href={`#/customers/${customer}`}>回客戶 360 核對評估</a></p>}
    {page?.kind === "recovery" && <p role="status">目前已有新評估。原案僅可核對第 {page.attempt.evaluation} 次評估的原命令。
      {assessment ? <a href={`#/customers/${customer}`}>回客戶 360 核對評估</a>
        : <button onClick={() => void load(page.endpoint)}>回目前版本</button>}</p>}
    {notice && page?.kind === "ready" && <p role="status">{notice}</p>}
    {page?.kind === "loading" && <StatePanel kind="loading" title="載入評估中" />}
    {page?.kind === "sending" && <p role="status">送出中，請勿重送。</p>}
    {page?.kind === "denied" && <StatePanel kind="denied" reference={page.reference}
      title={page.reference === "MATCHING_IDENTITY" ? "無法確認審查權限，請重新查詢" : "無權限或找不到評估"} />}
    {page?.kind === "failed" && <StatePanel kind="failed" title="暫時無法評估" reference={page.reference}
      previous={page.previous} retry={refresh} />}
    {attempt && status === "unknown" && <StatePanel kind="unknown" request={attempt.key}
      sent={timestamp(attempt.sent)} owner="適合度授權人員" query={checking && !clarified ? refresh : undefined}
      last={checked ? timestamp(checked.at) : page.kind === "failed" ? "查詢失敗" : "尚未查詢"}
      guidance={`${actionLabels[attempt.action]}送出時為版本 ${attempt.version}，請查詢目前評估。`} />}
    {attempt && status === "changed" && <p role="alert">
      匹配版本衝突（412），送出版本 {attempt.version}。請重新載入並核對新版。參考代碼 {attempt.reference}
    </p>}
    {checking && (status !== "unknown" || clarified) && <button onClick={refresh}>重新整理</button>}
    {checked && <>
      {attempt && status === "unknown" && <>
        <p role="status">原客戶 {subject}。
          {(checked.view.evaluation_version ?? 0) > (attempt.evaluation ?? 0) && "已查到較新的評估。"}
          {checked.kind === "recovery" ? "以送出時的版本核對收據，不會套用到新評估。"
            : "目前資料無法確認原請求結果。若原請求未送達，重播將執行原操作。"}</p>
        <button disabled={!canReplay || checked.view.version < minimumVersion(attempt)}
          onClick={() => void command(attempt.action, attempt)}>以原鍵重播</button>
      </>}
      {attempt && status === "compare" && <StatePanel kind="changed" viewed={String(attempt.version)}
        current={view ? `${view.version} · 規則版本 ${view.rule_version ?? "尚未取得"}` : String(checked.view.version)}
        differences={<>
          <p>版本衝突（412）· {attempt.reference}
            原評估 {attempt.evaluation ?? "尚未建立"} → 評估 {checked.view.evaluation_version ?? "尚未建立"} · {
              !view ? "原命令未套用到新評估" : view.clarification_requested ? "已登記釐清" : "未登記釐清"}</p>
          <button onClick={() => {
            try {
              replaceAttempt(attempt.scope, attempt);
            } catch {
              refresh();
              return;
            }
            if (checked.kind === "recovery" && !assessment) return void load(checked.endpoint);
            setPage(checked.kind === "ready" ? { ...checked, attempt: undefined }
              : { endpoint: checked.endpoint, kind: "mismatch", run: null });
          }}>已核對最新版本</button>
        </>} />}
    </>}
    {page?.kind === "ready" && view && <>
      <ActionError error={page.error ?? null} />
      {page.earlierRuns?.map(run => <button key={run} onClick={() => void load(page.endpoint, null, null, run)}>
        核對第 {run} 次評估的原命令
      </button>)}
      <h4 aria-live="polite">{requestedRun !== null ? "歷史評估 · 唯讀" : view.stale ? "結果已過期"
        : view.reason === "source_unavailable" ? `暫時無法評估 · ${reasonText(view.reason)}`
        : view.evaluation_version === null ? "尚未評估"
        : view.state === "no_match" ? "目前無可提供的合適組合" : resultLabel(view)}</h4>
      {(view.stale || requestedRun !== null) && <p>此結果不可供新申辦，請先核對目前評估。</p>}
      {view.evaluation_version !== null && <p>Profile 版本 {view.profile_version ?? "尚未取得"} · 評估 {view.evaluation_version}</p>}
      {view.clarification_requested && <p role="status">已登記釐清。</p>}
      {view.evaluation_version !== null && <EvaluationFacts key={`facts:${page.scope}:${requestedRun}:${view.version}`}
        view={view} subject={subject} historical={requestedRun !== null} fetcher={fetcher} endpoint={page.endpoint}
        onDenied={denyView} onVerified={assessment ? setVerified : undefined} />}
      <ClarificationDrawer key={`${page.scope}:${requestedRun}:${view.version}`} view={view} subject={subject}
        historical={requestedRun !== null} needsReview={needsReview} pending={attempt?.kind}
        fetcher={fetcher} endpoint={page.endpoint} onDenied={denyView}
        draft={drafts.judgement} onDraft={judgement => setDrafts(current => ({ ...current, judgement }))}
        onJudge={editable ? judgement => void command(judgement.action, undefined, judgement) : undefined}>
        {requestedRun === null && <>
          <button type="button" className="worklist-reload" disabled={!allowed.evaluate}
            aria-describedby={editable && !canReevaluate ? "matching-evaluate-reason" : undefined}
            onClick={() => void command("evaluate")}>重新評估</button>
          {editable && !canReevaluate && <small id="matching-evaluate-reason">
            {view.reason === "source_unavailable"
              ? "來源仍無法取得，請在來源恢復後按「重新整理」確認最新資料。"
              : "尚無新資料、新規則或核定重評事件，暫不需重新評估。"}
          </small>}
          <button type="button" className="worklist-reload" disabled={!allowed.request_clarification}
            onClick={() => void command("request_clarification")}>請求釐清</button>
        </>}
      </ClarificationDrawer>
      <ContractImpactPanel key={`impact:${page.scope}:${requestedRun}:${view.version}`} fetcher={fetcher} identity={identity}
        scope={page.scope} endpoint={page.endpoint} subject={subject} view={view}
        historical={requestedRun !== null} onDenied={denyView}
        draft={drafts.handling} onDraft={handling => setDrafts(current => ({ ...current, handling }))}
        onPropose={editable ? judgement => void command(judgement.action, undefined, judgement) : undefined} />
      {eligible.length > 0 && <button type="button" className="worklist-reload" aria-pressed={eligibleOnly}
        onClick={() => setEligibleOnly(value => !value)}>{eligibleOnly ? "顯示全部組合" : "查看可申辦服務"}</button>}
      {eligibleOnly && <p>僅列出符合資格且目前可訂閱的組合。最終選擇由會員在網站決定，選擇時會再次驗證。</p>}
      {view.candidates.length > 0 && <table>
        <caption>模型組合比較{(view.stale || requestedRun !== null) && "（當時結果，僅供查閱）"}</caption>
        <thead><tr><th>組合與核准說明</th><th>市場／風險</th><th>狀態</th><th>固定方案</th></tr></thead>
        <tbody>{(eligibleOnly ? eligible : view.candidates).map((row) => <tr key={row.portfolio_ref}>
          <td><strong>{row.name}</strong><div>{row.description}</div></td>
          <td>{marketRisk(row)}</td>
          <td>{resultLabel(view, row)}</td>
          <td>
            {requestedRun === null && (row.sale_status === "unavailable" || row.reason === "listing_unavailable"
              ? <strong>目前不可訂閱</strong>
              : row.state === "eligible" && row.sale_status !== "available" && <strong>可售狀態待確認，暫不可申辦</strong>)}
            {row.offer ? <><div>{row.offer.service_name}</div><div>{row.offer.currency} {row.offer.amount} · {
            intervalLabels[row.offer.billing_interval]}</div><small>{row.offer.term_months} 個月</small></> : "—"}</td>
        </tr>)}</tbody>
      </table>}
      {view.history.length > 0 && <div>
        <h4>歷次評估</h4>
        <button disabled={requestedRun === null} onClick={() => void load(page.endpoint)}>回目前版本</button>
        <ul>{view.history.map((run) => <li key={run.evaluation_version}>
          <button disabled={requestedRun === run.evaluation_version}
            onClick={() => void load(page.endpoint, run.evaluation_version)}>
            第 {run.evaluation_version} 次 · {page.runLabels.get(runKey(run))} · {timestamp(run.evaluated_at)}
          </button>
        </li>)}</ul>
      </div>}
      {view.cohort && <MatchingMetrics key={`${page.endpoint}:${requestedRun}:${view.version}:${view.cohort}`}
        fetcher={fetcher} cohort={view.cohort} onDenied={denyView} />}
    </>}
  </section>;
  return <>{!concealed && detail && renderDetail?.(detail)}{panel}</>;
}

function validMetrics(data: unknown, cohort: string): data is Metrics {
  if (!isRecord(data) || Object.keys(data).length !== 13 || data.cohort !== cohort
    || [...cohort].length > 100 || typeof data.as_of !== "string"
    || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/.test(data.as_of)) return false;
  // Date.parse may normalize invalid calendar days. Compare through whole seconds.
  const time = Date.parse(data.as_of);
  if (!Number.isFinite(time) || new Date(time).toISOString().slice(0, 19) !== data.as_of.slice(0, 19)) return false;
  if (!Array.isArray(data.no_match_reasons) || !data.no_match_reasons.every(row =>
    isRecord(row) && typeof row.reason === "string" && positiveInteger(row.members))) return false;
  return [data.evaluated_members, data.matched_members, data.recommended_portfolios, data.subscribed_portfolios,
    data.due_reassessments, data.completed_reassessments, data.overdue_reassessments]
    .every(value => value === 0 || positiveInteger(value))
    && [data.match_rate, data.acceptance_rate, data.reassessment_rate].every(value =>
      value === null || (typeof value === "number" && value >= 0 && value <= 1));
}

function MatchingMetrics({ fetcher, cohort, onDenied }: {
  fetcher: typeof fetch; cohort: string; onDenied: (reference: string) => void;
}) {
  const [result, setResult] = useState<Metrics | { error: string } | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function loadMetrics() {
      let code = "MATCHING_METRICS";
      try {
        const response = await fetcher(`/api/v1/portfolio-matching/metrics?cohort=${encodeURIComponent(cohort)}`,
          { signal, cache: "no-store" });
        if (signal.aborted) return;
        if (response.status === 401 || response.status === 403) {
          onDenied(reference(response));
          return;
        }
        if (response.status !== 200) {
          setResult({ error: reference(response) });
          return;
        }
        code = response.headers.get("X-Correlation-Id") ?? code;
        const data: unknown = await response.json();
        if (!signal.aborted) setResult(validMetrics(data, cohort) ? data : { error: code });
      } catch {
        if (!signal.aborted) setResult({ error: code });
      }
    }
    setResult(null);
    void loadMetrics();
    return () => controller.abort();
  }, [cohort, fetcher, onDenied, retry]);
  if (!result) return <p role="status">載入匹配統計中…</p>;
  if ("error" in result) return <StatePanel kind="failed" title="暫時無法取得匹配統計"
    reference={result.error} retry={() => setRetry(value => value + 1)} />;
  const metrics = result;
  return <div>
    <h4>匹配與訂閱 · {cohort}</h4>
    <p>合資格匹配率 {percentage(metrics.match_rate)}（{metrics.matched_members}／{metrics.evaluated_members}）</p>
    <p>推薦接受率 {percentage(metrics.acceptance_rate)}（{metrics.subscribed_portfolios}／{metrics.recommended_portfolios}）</p>
    <p>到期重評完成率 {percentage(metrics.reassessment_rate)}（{metrics.completed_reassessments}／{metrics.due_reassessments}）
      · 逾期未重評 {metrics.overdue_reassessments}</p>
    {metrics.no_match_reasons.length > 0 && <p>無匹配原因 {metrics.no_match_reasons.map(row =>
      `${reasonText(row.reason)} ${row.members} 人`).join("、")}</p>}
  </div>;
}
