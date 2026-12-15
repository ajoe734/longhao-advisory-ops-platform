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

export interface Policy {
  status: "TBD";
  mode: "synthetic";
  version: string;
  pending_company_decisions: string[];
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
}

export interface StaffView {
  staff: Staff;
  policy: Policy;
  history: Change[];
  allowed_changes: ChangeKind[];
  can_review: boolean;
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
  type: "proposal"; staff: Staff; knownIds: Set<string>;
  body: { kind: ChangeKind; effective_at: string; details: Record<string, unknown>; reason: string; evidence_id: string };
};
type Decision = { type: "decision"; change: Change; body: { decision: "approve" | "return"; reason: string } };
type Assignment = {
  type: "work"; work: Pick<Work, "tenant_id" | "report_version_id" | "revision" | "assignee_id" | "state">;
  body: { reason: string; evidence_id: string } & ({ action: "recuse" } | { action: "assign"; assignee_id: string });
};
type Intent = Proposal | Decision | Assignment;
export type Attempt = {
  intent: Intent; actor: string; path: string; revision: number; key: string; body: string; sent: string;
  state: "pending" | "unknown" | "changed"; reference?: string; last?: string;
  fields: FormData;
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

function matchesChange(command: Proposal | Decision, actor: string, row: Change) {
  if (command.type === "proposal") {
    const { staff, body, knownIds } = command;
    return row.staff_id === staff.staff_id && !!row.id && !knownIds.has(row.id) &&
      row.maker_id === actor && row.state === "requested" && row.revision === 1 && row.kind === body.kind &&
      row.evidence_id === body.evidence_id.toLowerCase() && row.reason === body.reason.trim() &&
      Date.parse(row.effective_at) === Date.parse(body.effective_at) && sameDetails(body.details, row.details);
  }
  const { change, body } = command;
  return row.id === change.id && row.staff_id === change.staff_id && row.revision === change.revision + 1 &&
    row.maker_id === change.maker_id && row.kind === change.kind && row.evidence_id === change.evidence_id &&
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
    row.previous_assignee_id === work.assignee_id && row.assignee_id === (body.action === "assign" ? body.assignee_id : null) &&
    row.evidence_id === body.evidence_id.toLowerCase() && row.reason === body.reason.trim();
}

function matchesOriginal({ intent, actor }: Attempt, view: StaffView | WorkList) {
  if (intent.type === "work") return "items" in view && view.items.some(row => matchesWork(intent, actor, row));
  if (!("staff" in view) || view.staff.staff_id !== target(intent).resource) return false;
  if (intent.type === "proposal") {
    // A proposal has no staff revision on its own history row. Only an isolated
    // insertion immediately following the captured staff snapshot is attributable.
    if (view.staff.revision !== intent.staff.revision + 1 || view.history.length !== intent.knownIds.size + 1) return false;
    const ids = new Set(view.history.map(row => row.id));
    for (const id of intent.knownIds) if (!ids.has(id)) return false;
  }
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
  | { kind: "ready"; value: T }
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
      Array.isArray(value.history) && value.history.every(row => row?.staff_id === staff.staff_id && row.id && row.details);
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
  session.tenant = tenant;
  return true;
}

export function usePeopleQuery<T extends PeopleData>(session: PeopleSession, path: string) {
  const [result, setResult] = useState<Load<T>>({ kind: "loading" });
  const [tick, setTick] = useState(0);
  const reader = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    const controller = new AbortController();
    reader.current = controller;
    peopleRequest<T>(session.fetcher, path, { signal: controller.signal })
      .then(value => {
        if (controller.signal.aborted) return;
        if (!validView(session, path, value)) throw new Error("Invalid People view");
        setResult({ kind: "ready", value });
      })
      .catch((error: unknown) => { if (!controller.signal.aborted) setResult({ kind: "error", error }); });
    return () => controller.abort();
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

// App memoizes authorizedFetch per login. Keep only unresolved commands across
// route/row remounts in this session, without persisting credentials or drafts.
type Feedback = { receipt: string } | { error: unknown };
type Slot = { attempts: Map<string, Attempt>; notify?: (resource: string, update?: Feedback | "conflict") => void };
export type PeopleSession = { id: number; scope: string; actor: string; tenant?: string; fetcher: typeof fetch; slots: Map<string, Slot> };
const sessions = new WeakMap<typeof fetch, PeopleSession>();
let sequence = 0;
export function peopleSession(fetcher: typeof fetch, identity: DevIdentity): PeopleSession {
  const scope = JSON.stringify([identity.key, identity.actor_type, identity.actor_id, identity.group, identity.roles]);
  let session = sessions.get(fetcher);
  if (session?.scope !== scope) {
    session = { id: ++sequence, scope, actor: identity.actor_id, fetcher, slots: new Map() };
    sessions.set(fetcher, session);
  }
  return session;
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

  // Reconcile only on a fresh, authorized GET, never on a form edit or POST failure.
  useLayoutEffect(() => {
    if (result.kind === "error" && denied(result.error)) onDenied(result.error);
    if (result.kind !== "ready") return;
    for (const [resource, attempt] of slot.attempts) {
      if (attempt.state !== "unknown" || attempt.actor !== actor) continue;
      if (matchesOriginal(attempt, result.value)) {
        slot.attempts.delete(resource);
        report(resource, { receipt: "已查到相符的原筆紀錄，請核對沿革與證據。" });
        onSaved?.();
      } else {
        slot.attempts.set(resource, { ...attempt, last: new Date().toISOString() });
        render();
      }
    }
  }, [result, slot, actor]);

  async function submit(intent: Intent, fields: FormData, message: string) {
    const { resource, revision, path } = target(intent);
    if (slot.attempts.has(resource) || !slot.notify || sessions.get(fetcher) !== session) return;
    const attempt: Attempt = { intent, fields, actor, revision, path, key: idempotencyKey("people"),
      body: JSON.stringify(intent.body), sent: new Date().toISOString(), state: "pending" };
    slot.attempts.set(resource, attempt);
    slot.notify(resource);
    try {
      const saved = await peopleRequest<Work | Change>(fetcher, path, attempt);
      const verified = intent.type === "work"
        ? "report_version_id" in saved && saved.revision === revision + 1 && matchesWork(intent, actor, saved)
        : "staff_id" in saved && matchesChange(intent, actor, saved);
      if (!verified) throw new Error("Unverified People receipt");
      slot.attempts.delete(resource);
      slot.notify?.(resource, { receipt: message });
    } catch (failure) {
      const http = failure instanceof PeopleError ? failure : null;
      if (!http || http.status === 408 || http.status >= 500 || http.status === 412) {
        const conflict = http?.status === 412;
        slot.attempts.set(resource, { ...attempt, state: conflict ? "changed" : "unknown", reference: http?.reference });
        slot.notify?.(resource, conflict ? "conflict" : undefined);
      } else {
        slot.attempts.delete(resource);
        slot.notify?.(resource, { error: failure });
      }
    }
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
