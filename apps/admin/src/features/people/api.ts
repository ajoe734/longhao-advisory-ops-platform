import { useLayoutEffect, useReducer, useRef, useState } from "react";
import { idempotencyKey, type DevIdentity } from "../../shell/runtime";

export const CHANGE_LABELS = {
  hire: "到職", transfer: "調職", departure: "離職", qualification: "資格登錄",
  training: "訓練紀錄", grant: "職權申請", revoke: "撤除職權", delegate: "代理",
  review: "職權定期複核", trade_declaration: "個人交易申報", conflict_disclosure: "揭露利益衝突",
  clear_conflict: "解除利益衝突",
} as const;

export const ROLE_LABELS = {
  analyst: "分析師", analyst_signer: "簽署分析師", analyst_reviewer: "專業覆核",
  delivery_operator: "交付作業", sales: "業務",
} as const;

export type ChangeKind = keyof typeof CHANGE_LABELS;

export interface AccessRule {
  role: keyof typeof ROLE_LABELS;
  purpose: string;
  classification: string;
  resource: string;
  max_seconds: number;
  delegable: boolean;
}

export interface Policy {
  status: "TBD";
  mode: "synthetic";
  version: string;
  pending_company_decisions: string[];
  access_rules?: AccessRule[];
}

export function scoped(kind: ChangeKind) {
  return kind === "grant" || kind === "delegate";
}

const uuid = /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i;
export function accessRules(policy: Policy, kind: ChangeKind) {
  if (!scoped(kind) || !Array.isArray(policy.access_rules) || !policy.version?.trim()) return [];
  return policy.access_rules.filter(rule => rule && Object.hasOwn(ROLE_LABELS, rule.role) &&
    typeof rule.purpose === "string" && rule.purpose.trim() &&
    typeof rule.classification === "string" && rule.classification.trim() &&
    (rule.resource === "tenant" || rule.resource === "report_version" || uuid.test(rule.resource)) &&
    Number.isSafeInteger(rule.max_seconds) && rule.max_seconds > 0 &&
    (kind !== "delegate" || rule.delegable === true));
}

export interface Staff {
  staff_id: string;
  name: string;
  employment: "active" | "departed" | "unknown";
  roles: string[];
  revision: number;
  qualification_required: boolean;
  review_due_at: string | null;
}

export interface Change {
  staff_id: string;
  id: string;
  kind: ChangeKind;
  revision: number;
  state: "requested" | "approved" | "returned";
  maker_id: string;
  checker_id: string | null;
  effective_at: string;
  proposed_at: string;
  decided_at: string | null;
  details: Record<string, string | string[] | null>;
  reason: string;
  evidence_id: string;
  decision_reason: string | null;
  policy_version: string;
}

export interface StaffView {
  staff: Staff;
  policy: Policy;
  history: Change[];
  allowed_changes: ChangeKind[];
  can_review: boolean;
  effective_access?: string[];
  active_conflict_count?: number;
  disclosures_redacted?: boolean;
}

export interface Work {
  tenant_id: string;
  report_version_id: string;
  title: string;
  instruments: string[];
  revision: number;
  assignee_id: string | null;
  state: "draft" | "in_review" | "changes_requested" | "ready_to_sign" | "signature_pending" | "signed" | "superseded" | "withdrawn" | "expired";
  expires_at: string;
  signing_block: string | null;
  assignee_signing_block?: string | null;
  allowed_actions: Array<"recuse" | "assign">;
  eligible_assignees: Pick<Staff, "staff_id" | "name">[];
  history: Array<{
    action: "recuse" | "assign";
    actor_id: string;
    at: string;
    reason: string;
    evidence_id: string;
    previous_assignee_id: string | null;
    assignee_id: string | null;
    revision: number;
  }>;
}

export class PeopleError extends Error {
  constructor(readonly status: number, readonly code: string, detail: string, readonly reference?: string) {
    super(detail);
  }
}

export type WorkList = { items: Work[]; policy: Policy };
export type StaffList = { items: Staff[]; policy: Policy };
type Proposal = {
  type: "proposal"; staff: Pick<Staff, "staff_id" | "revision">; knownIds: string[];
  body: { kind: ChangeKind; effective_at: string; details: Record<string, unknown>; reason: string; evidence_id: string;
    policy_version?: string };
};
type Decision = {
  type: "decision"; staffRevision: number;
  change: Pick<Change, "staff_id" | "id" | "revision" | "kind" | "maker_id" | "evidence_id" | "policy_version">;
  body: { decision: "approve" | "return"; reason: string };
};
type Assignment = {
  type: "work"; work: Pick<Work, "tenant_id" | "report_version_id" | "revision" | "assignee_id">;
  body: { reason: string; evidence_id: string } & ({ action: "recuse" } | { action: "assign"; assignee_id: string });
};
type Intent = Proposal | Decision | Assignment;
export type Attempt = {
  intent: Intent; actor: string; path: string; revision: number; key: string; body: string; sent: string;
  state: "pending" | "unknown" | "changed"; reference?: string; last?: string;
  draft?: { fields: FormData; before: string };
};

function target(intent: Intent) {
  switch (intent.type) {
    case "proposal": return { resource: intent.staff.staff_id, revision: intent.staff.revision,
      path: `/staff/${encodeURIComponent(intent.staff.staff_id)}/changes` };
    case "decision": return { resource: intent.change.staff_id, revision: intent.change.revision,
      path: `/changes/${encodeURIComponent(intent.change.id)}/decision` };
    case "work": return { resource: intent.work.report_version_id, revision: intent.work.revision,
      path: `/work-items/${encodeURIComponent(intent.work.report_version_id)}/actions` };
  }
}

// The service normalizes UTC instants, UUIDs and sets of roles/instruments.
function sameDetails(expected: Record<string, unknown>, actual: Change["details"]) {
  return !!actual && Object.keys(expected).length === Object.keys(actual).length &&
    Object.entries(expected).every(([name, value]) => {
      const result = actual[name];
      if (Array.isArray(value)) return Array.isArray(result) &&
        JSON.stringify([...new Set(value)].sort()) === JSON.stringify([...result].sort());
      if (typeof value !== "string") return value === result;
      if (name === "valid_until" || name === "review_due_at") return typeof result === "string" && Date.parse(value) === Date.parse(result);
      return (name.endsWith("_id") ? value.toLowerCase() : value) === result;
    });
}

// Pre-version envelopes refer only to the original synthetic v1. This is
// receipt attribution, never a fallback policy for a new command.
function samePolicy(original: { kind: ChangeKind; policy_version?: string }, row: Change) {
  return !scoped(original.kind) || row.policy_version === (original.policy_version ?? "ux4-people-synthetic-v1");
}

function sameChange(change: Decision["change"], row: Change) {
  return row.id === change.id && row.staff_id === change.staff_id && row.maker_id === change.maker_id &&
    samePolicy(change, row) &&
    row.kind === change.kind && row.evidence_id === change.evidence_id;
}

function matchesChange(command: Proposal | Decision, actor: string, row: Change) {
  if (command.type === "proposal") {
    const { staff, body, knownIds } = command;
    return row.staff_id === staff.staff_id && !!row.id && !knownIds.includes(row.id) &&
      samePolicy(body, row) &&
      row.maker_id === actor && row.state === "requested" && row.revision === 1 && row.kind === body.kind &&
      row.evidence_id === body.evidence_id.toLowerCase() && row.reason === body.reason.trim() &&
      Date.parse(row.effective_at) === Date.parse(body.effective_at) && sameDetails(body.details, row.details);
  }
  const { change, body } = command;
  return sameChange(change, row) && row.revision === change.revision + 1 &&
    row.checker_id === actor && row.decision_reason === body.reason.trim() && !!row.decided_at &&
    row.state === (body.decision === "approve" ? "approved" : "returned");
}

function matchesWork({ work, body }: Assignment, actor: string, current: Work) {
  const revision = work.revision + 1;
  if (current.tenant_id !== work.tenant_id || current.report_version_id !== work.report_version_id ||
      !(current.revision >= revision)) return false;
  const rows = current.history.filter(row => row.revision === revision);
  const row = rows[0];
  return rows.length === 1 && !!row && row.actor_id === actor && row.action === body.action &&
    (current.revision !== revision || current.assignee_id === row.assignee_id) &&
    row.previous_assignee_id === work.assignee_id && row.assignee_id === (body.action === "assign" ? body.assignee_id : null) &&
    row.evidence_id === body.evidence_id.toLowerCase() && row.reason === body.reason.trim();
}

function matchesOriginal({ intent, actor }: Attempt, view: StaffView | WorkList) {
  if (intent.type === "work") return "items" in view && view.items.some(row => matchesWork(intent, actor, row));
  if (!("staff" in view) || view.staff.staff_id !== target(intent).resource) return false;
  if (intent.type === "proposal") {
    // A proposal has no staff revision on its own history row. Only an isolated
    // insertion immediately following the captured staff snapshot is attributable.
    if (view.staff.revision !== intent.staff.revision + 1 || view.history.length !== intent.knownIds.length + 1) return false;
    const known = new Set(intent.knownIds);
    const added = view.history.filter(row => !known.has(row.id));
    return added.length === 1 && !!added[0] && matchesChange(intent, actor, added[0]);
  }
  if (view.staff.revision <= intent.staffRevision) return false;
  return view.history.some(row => matchesChange(intent, actor, row));
}

export function denied(error: unknown) {
  return error instanceof PeopleError && [401, 403, 404].includes(error.status);
}

async function peopleRequest<T>(fetcher: typeof fetch, path: string, options: { signal: AbortSignal } | Attempt): Promise<T> {
  const headers = new Headers({ Accept: "application/json" });
  const post = "body" in options;
  if (post) {
    headers.set("Content-Type", "application/json");
    headers.set("If-Match", `"${options.revision}"`);
    headers.set("Idempotency-Key", options.key);
  }
  const response = await fetcher(`/api/v1/people${path}`, {
    headers, credentials: "same-origin", cache: "no-store",
    ...(post ? { method: "POST", body: options.body } : { method: "GET", signal: options.signal }),
  });
  if (!response.ok) {
    const problem = await response.json().catch(() => null);
    throw new PeopleError(response.status, problem?.code ?? "PEOPLE_HTTP_ERROR",
      problem?.detail ?? "人員作業無法完成。", problem?.correlation_id ?? response.headers.get("X-Correlation-Id"));
  }
  if (response.status !== (post && options.intent.type === "proposal" ? 201 : 200)) throw new Error("Unexpected People response");
  return response.json();
}

type Load<T> =
  | { kind: "loading" }
  | { kind: "ready"; value: T; pending: Set<string> }
  | { kind: "error"; error: unknown };

type PeopleData = StaffList | StaffView | WorkList;

// The directory and staff detail are scoped by the authenticated GET. Only
// work items expose a tenant, which must stay consistent throughout the session.
function validView(session: PeopleSession, path: string, value: PeopleData) {
  if (!value?.policy) return false;
  if ("staff" in value) {
    const staff = value.staff;
    return !!staff?.staff_id && path === `/staff/${encodeURIComponent(staff.staff_id)}` &&
      Number.isSafeInteger(staff.revision) && Array.isArray(staff.roles) && Array.isArray(value.allowed_changes) &&
      Array.isArray(value.history) && new Set(value.history.map(row => row.id)).size === value.history.length &&
      value.history.every(row => row?.staff_id === staff.staff_id && row.id && row.details);
  }
  if (!Array.isArray(value.items)) return false;
  if (path === "/staff") return Array.isArray(value.policy.pending_company_decisions) &&
    value.items.every(row => row && "staff_id" in row && row.staff_id);
  if (path !== "/work-items") return false;
  const items = (value as WorkList).items;
  const tenant = session.tenant ?? items[0]?.tenant_id;
  if (!items.every(row => row?.tenant_id && row.tenant_id === tenant && row.report_version_id &&
    Number.isSafeInteger(row.revision) && Array.isArray(row.history) && row.history.every(Boolean) &&
    Array.isArray(row.allowed_actions) && Array.isArray(row.eligible_assignees) && Array.isArray(row.instruments))) return false;
  return new Set(items.map(row => row.report_version_id)).size === items.length;
}

export function usePeopleQuery<T extends PeopleData>(session: PeopleSession, path: string) {
  const [result, setResult] = useState<Load<T>>({ kind: "loading" });
  const [tick, setTick] = useState(0);
  const reader = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    const controller = new AbortController();
    reader.current = controller;
    peopleRequest<T>(session.fetcher, path, { signal: controller.signal })
      .then(async value => {
        if (controller.signal.aborted) return;
        if (!validView(session, path, value)) throw new Error("Invalid People view");
        const work = path === "/work-items" ? value as WorkList : undefined;
        await verifyIdentity(session, controller.signal, work);
        if (!controller.signal.aborted) setResult({ kind: "ready", value,
          pending: "items" in value ? pendingResources(session, path) : new Set() });
      })
      .catch((error: unknown) => { if (!controller.signal.aborted) setResult({ kind: "error", error }); });
    const hide = () => controller.abort();
    const show = (event: PageTransitionEvent) => { if (event.persisted) refresh(); };
    window.addEventListener("pagehide", hide);
    window.addEventListener("pageshow", show);
    return () => {
      controller.abort();
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("pageshow", show);
    };
  }, [session, path, tick]);
  function refresh() {
    reader.current?.abort();
    if (path !== "/staff") setResult({ kind: "loading" });
    setTick(value => value + 1);
  }
  function restrict(error: unknown) {
    reader.current?.abort();
    setResult({ kind: "error", error });
  }
  return { result, refresh, restrict };
}

// App memoizes authorizedFetch per login. The live slots own the UI and 412
// drafts only. Every unresolved POST also has a tab-scoped record.
type Feedback = { receipt: string } | { error: unknown };
type Slot = { attempts: Map<string, Attempt>; notify?: (resource: string, update?: Feedback | "conflict") => void };
export type PeopleSession = { id: number; identity: DevIdentity; actor: string; tenant?: string; fetcher: typeof fetch; slots: Map<string, Slot> };
const sessions = new WeakMap<typeof fetch, PeopleSession>();
let sequence = 0;
export function peopleSession(fetcher: typeof fetch, identity: DevIdentity): PeopleSession {
  let session = sessions.get(fetcher);
  if (session?.identity !== identity) {
    session = { id: ++sequence, identity, actor: identity.actor_id, fetcher, slots: new Map() };
    sessions.set(fetcher, session);
  }
  return session;
}

// The shell retains the selected menu entry, not the roster's tenant. Bind the
// exact authorization used by authorizedFetch to one current human, both ways.
// The authenticated People GET still decides visibility of the actual resource.
async function verifyIdentity(session: PeopleSession, signal: AbortSignal, work?: WorkList) {
  const { identity, actor, fetcher } = session;
  const response = await fetcher("/internal/platform/dev-identities", {
    headers: { Accept: "application/json" }, cache: "no-store", credentials: "same-origin", signal,
  });
  const mismatch = new PeopleError(403, "PEOPLE_IDENTITY", "無法核對目前身分，請重新登入。");
  if (!response.ok) throw mismatch;
  const roster: { tenant_id?: string; items: DevIdentity[] } = await response.json();
  const matches = roster.items.filter(row => row.key === identity.key || row.actor_id === actor ||
    row.authorization === identity.authorization);
  const current = matches[0];
  if (!actor || !identity.authorization || identity.actor_type !== "human" || matches.length !== 1 ||
      current?.actor_type !== "human" || current.key !== identity.key || current.actor_id !== actor || current.authorization !== identity.authorization ||
      JSON.stringify([...current.roles].sort()) !== JSON.stringify([...identity.roles].sort())) throw mismatch;

  // Older rosters omit tenant_id. Only an authorized, non-empty, single-tenant
  // research list can supply it in that case. Staff summaries have no tenant.
  if (roster.tenant_id === undefined && !work && identity.roles.some(role => REVIEW_ROLES.includes(role))) {
    work = await peopleRequest<WorkList>(fetcher, "/work-items", { signal });
    if (!validView(session, "/work-items", work)) throw mismatch;
  }
  const tenant = roster.tenant_id ?? work?.items[0]?.tenant_id;
  if (typeof tenant !== "string" || !tenant || (session.tenant && tenant !== session.tenant) ||
      work?.items.some(row => row.tenant_id !== tenant)) throw mismatch;
  signal.throwIfAborted();
  session.tenant = tenant;
}

export const REVIEW_ROLES = ["analyst", "analyst_signer", "research_supervisor"];

function storageKey(session: PeopleSession, route: string, resource = "") {
  if (!session.tenant) throw new Error("Missing People tenant");
  const group = route === "/work-items" ? "work" : "staff";
  return "longhao.admin.people.v1:" + JSON.stringify([session.tenant, session.actor, group]) + ":" + resource;
}

// An authorized directory may omit a previously visible subject. Count such
// entries as unresolved without opening the envelope or rendering its ID.
function pendingResources(session: PeopleSession, route: string) {
  const prefix = storageKey(session, route);
  const result = new Set<string>();
  const storage = window.sessionStorage;
  for (let i = 0; i < storage.length; i++) {
    const key = storage.key(i);
    if (key?.startsWith(prefix)) result.add(key.slice(prefix.length));
  }
  return result;
}

// Only the command's wire bytes and comparison identifiers cross documents.
// No drafts, roster, permission flags, response bodies or server error text.
function envelope(session: PeopleSession, attempt: Attempt) {
  const { body: _, ...binding } = attempt.intent;
  const { actor, key, sent, body } = attempt;
  return JSON.stringify({ tenant: session.tenant, actor, key, sent, body, binding });
}

function restore(session: PeopleSession, route: string, resource: string): Attempt | undefined {
  const raw = window.sessionStorage.getItem(storageKey(session, route, resource));
  if (raw === null) return;
  const { tenant, actor, key, sent, body, binding } = JSON.parse(raw);
  const intent: Intent = { ...binding, body: JSON.parse(body) };
  const { revision, path, resource: subject } = target(intent);
  if (tenant !== session.tenant || actor !== session.actor || subject !== resource ||
      (intent.type === "work") !== (route === "/work-items") || !Number.isSafeInteger(revision) || revision < 1 ||
      typeof key !== "string" || !/^people:[\da-f-]{36}$/i.test(key) || !Number.isFinite(Date.parse(sent)) ||
      typeof intent.body.reason !== "string" ||
      (intent.type === "proposal" && (!Array.isArray(intent.knownIds) || !intent.body.details ||
        !Object.hasOwn(CHANGE_LABELS, intent.body.kind) || typeof intent.body.evidence_id !== "string")) ||
      (intent.type === "decision" && (!intent.change.id || !Number.isSafeInteger(intent.staffRevision) ||
        !["approve", "return"].includes(intent.body.decision))) ||
      (intent.type === "work" && (intent.work.tenant_id !== tenant || typeof intent.body.evidence_id !== "string" ||
        !["recuse", "assign"].includes(intent.body.action)))) throw new Error("Invalid pending People command");
  return { intent, actor, key, sent, body, revision, path, state: "unknown" };
}

function clearOriginal(session: PeopleSession, route: string, resource: string, attempt: Attempt) {
  const name = storageKey(session, route, resource);
  if (window.sessionStorage.getItem(name) !== envelope(session, attempt)) throw new Error("People command changed");
  window.sessionStorage.removeItem(name);
}

export function usePeopleCommand<T extends StaffView | WorkList>(
  session: PeopleSession, route: string, onDenied: (error: unknown) => void, onSaved?: () => void,
) {
  const { fetcher, actor, slots } = session;
  const { result, refresh, restrict } = usePeopleQuery<T>(session, route);
  if (!slots.has(route)) slots.set(route, { attempts: new Map() });
  const slot = slots.get(route)!;
  const [feedback, setFeedback] = useState(new Map<string, Feedback>());
  const [, render] = useReducer(value => value + 1, 0);

  function report(resource: string, update?: Feedback) {
    setFeedback(previous => {
      const next = new Map(previous);
      if (update) next.set(resource, update);
      else next.delete(resource);
      return next;
    });
  }

  useLayoutEffect(() => {
    slot.notify = (resource, update) => {
      if (result.kind === "error" && denied(result.error)) return;
      report(resource, update === "conflict" ? undefined : update);
      if (update === "conflict") refresh();
      else if (update && "error" in update) {
        if (denied(update.error)) restrict(update.error);
      } else if (update) {
        refresh();
        onSaved?.();
      }
    };
    return () => { delete slot.notify; };
  });

  const lifetime = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    const activate = () => {
      if (!lifetime.current || lifetime.current.signal.aborted) lifetime.current = new AbortController();
    };
    const leave = () => {
      lifetime.current?.abort();
      for (const [resource, attempt] of slot.attempts) {
        if (attempt.state !== "changed") slot.attempts.delete(resource);
      }
    };
    activate();
    window.addEventListener("pagehide", leave);
    window.addEventListener("pageshow", activate);
    return () => {
      leave();
      window.removeEventListener("pagehide", leave);
      window.removeEventListener("pageshow", activate);
    };
  }, [slot]);

  function storageFailure() {
    restrict(new PeopleError(503, "PEOPLE_STORAGE", "無法核對本分頁的原命令，請確認分頁儲存可用後重新查詢。"));
  }

  // Hydrate only resources present in this authorized read. Re-read the same
  // envelope on every lookup, including in the document that sent the POST.
  useLayoutEffect(() => {
    if (result.kind === "error" && denied(result.error)) onDenied(result.error);
    if (result.kind !== "ready" || lifetime.current?.signal.aborted) return;
    const resources = "staff" in result.value ? [result.value.staff.staff_id] :
      result.value.items.map(row => row.report_version_id);
    try {
      for (const resource of resources) {
        const live = slot.attempts.get(resource);
        if (live && live.state !== "unknown") continue;
        const attempt = restore(session, route, resource);
        if (!attempt) continue;
        const intent = attempt.intent;
        if (intent.type === "decision" && (!("staff" in result.value) ||
            !result.value.history.some(row => sameChange(intent.change, row)))) {
          restrict(new PeopleError(503, "PEOPLE_TARGET", "原異動目前無法核對，仍待查。"));
          return;
        }
        if (matchesOriginal(attempt, result.value)) {
          clearOriginal(session, route, resource, attempt);
          slot.attempts.delete(resource);
          report(resource, { receipt: "已查到相符的原筆紀錄，請核對沿革與證據。" });
          onSaved?.();
        } else {
          slot.attempts.set(resource, { ...attempt, last: new Date().toISOString() });
          render();
        }
      }
    } catch { storageFailure(); }
  }, [result, slot, session, route]);

  async function submit(intent: Intent, fields: FormData, message: string, before: string) {
    const { resource, revision, path } = target(intent);
    const signal = lifetime.current?.signal;
    if (result.kind !== "ready" || !signal || signal.aborted || slot.attempts.has(resource) ||
        !slot.notify || sessions.get(fetcher) !== session) return;
    const attempt: Attempt = { intent, actor, revision, path, key: idempotencyKey("people"),
      body: JSON.stringify(intent.body), sent: new Date().toISOString(), state: "pending" };
    slot.attempts.set(resource, attempt);
    slot.notify(resource);
    // Keep the authorized form, reservation and dispatch in one turn. A
    // subsequent identity change detaches the response, never the reservation.
    try {
      const name = storageKey(session, route, resource);
      if (window.sessionStorage.getItem(name) !== null) throw new Error("Unresolved People command");
      window.sessionStorage.setItem(name, envelope(session, attempt));
    } catch {
      slot.attempts.delete(resource);
      storageFailure();
      return;
    }

    let feedback: Feedback | "conflict" = { receipt: message };
    try {
      const saved = await peopleRequest<Work | Change>(fetcher, path, attempt);
      const verified = intent.type === "work"
        ? "report_version_id" in saved && saved.revision === revision + 1 && matchesWork(intent, actor, saved)
        : "staff_id" in saved && matchesChange(intent, actor, saved);
      if (!verified) throw new Error("Unverified People receipt");
    } catch (failure) {
      if (signal.aborted) return;
      const http = failure instanceof PeopleError ? failure : null;
      if (!http || http.status === 408 || http.status >= 500) {
        slot.attempts.set(resource, { ...attempt, state: "unknown", reference: http?.reference });
        slot.notify?.(resource);
        return;
      }
      feedback = http.status === 412 ? "conflict" : { error: failure };
    }
    if (signal.aborted) return;
    try {
      clearOriginal(session, route, resource, attempt);
    } catch {
      slot.attempts.delete(resource);
      storageFailure();
      return;
    }
    if (feedback === "conflict") {
      slot.attempts.set(resource, { ...attempt, state: "changed", draft: { fields, before } });
    } else slot.attempts.delete(resource);
    slot.notify?.(resource, feedback);
  }

  function release(attempt: Attempt) {
    const { resource } = target(attempt.intent);
    if (attempt.state !== "changed" || slot.attempts.get(resource) !== attempt) return;
    slot.attempts.delete(resource);
    render();
  }
  return { submit, attempts: slot.attempts, result, refresh, release, feedback };
}

export function formatTime(value: string | null): string {
  return value ? new Date(value).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" }) : "—";
}
