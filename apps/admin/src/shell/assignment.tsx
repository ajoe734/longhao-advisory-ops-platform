// S00.1 take-over and transfer. Every change goes through the owning module's
// existing command. The shell stores no assignment of its own.
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type FormEvent } from "react";
import type { ReviewCase } from "../features/agora_review/types";
import type { PoolEntry } from "../features/ownership_pool/types";
import type { Work } from "../features/people/api";
import type { ServiceWorkspaceApi, ServiceWorkspaceCase } from "../features/service/api";
import { attachSyntheticEvidence, idempotencyKey, taipeiTime, type DevIdentity } from "./runtime";

type Action = "take_over" | "transfer";
type Person = { id: string; name: string };

/** The work-item projection. ``offers`` narrows what to check, never what is allowed. */
export interface WorkAssignment {
  condition: string;
  operation: string | null;
  object_id: string | null;
  offers: Action[];
}

/** The part of a work item this module needs. */
interface Item {
  work_item_id: string;
  title: string;
  next_step: string;
  assignment?: WorkAssignment;
}

/** The original object as its module returns it now. */
interface Original {
  version: number;
  holder: string | null;
  canTake: boolean;
  people: Person[];
  open: string[];
  history: string[];
}

type Reader = <T>(path: string) => Promise<T>;
interface Command {
  read(get: Reader, id: string, actor: string): Promise<Original>;
  path(id: string): string;
  body(target: string, fields: { reason: string; evidence: string; due: string }): Record<string, unknown>;
  needs: { reason: "transfer" | "always"; evidence?: true; due?: true; reasonLength: number };
  /** Where the owning module keeps the previous holder. */
  keeps: string;
}

const actionLabel: Record<Action, string> = { take_over: "接手", transfer: "轉派" };

const COMMANDS: Record<string, Command> = {
  assign_service_case: {
    async read(get, id, actor) {
      const path = `/service-cases/${encodeURIComponent(id)}`;
      const [item, workflow] = await Promise.all([
        get<ServiceWorkspaceCase>(path),
        get<Awaited<ReturnType<ServiceWorkspaceApi["workflow"]>>>(`${path}/responses?limit=50`),
      ]);
      const drafts = workflow.items.filter(row => "draft" in row && row.draft.state === "drafted").length;
      const responses = workflow.items.filter(row => "response" in row &&
        !["delivered", "cancelled", "expired"].includes(row.response.state)).length;
      const allowed = item.allowed_actions.includes("assign_service_case");
      // M13 lists eligible handlers only when its command checks their qualification.
      const people = (item.eligible_handlers ?? []).map(row => ({ id: row.actor_id, name: row.label }));
      return {
        version: item.version, holder: item.assignee_id,
        canTake: allowed && !item.assignee_id && (!item.eligible_handlers || people.some(row => row.id === actor)),
        people: allowed ? people : [],
        open: [
          `案件狀態：${item.state}`, `首次回應期限：${taipeiTime(item.first_response_due_at)}`,
          `結案期限：${taipeiTime(item.resolution_due_at)}`,
          `待覆核草稿 ${drafts} 件・尚未確認送達的回覆 ${responses} 件${workflow.next_cursor ? "（僅計前 50 筆）" : ""}`,
        ],
        history: [],
      };
    },
    path: id => `/service-cases/${encodeURIComponent(id)}/assignment`,
    body: (target, { reason }) => ({ assignee_id: target, reason_code: reason || "self_assigned" }),
    needs: { reason: "transfer", reasonLength: 80 },
    keeps: "原承辦人保留在案件的前任承辦紀錄，本次指派另記稽核。期限不重新起算。",
  },
  assign_review_case: {
    async read(get, id) {
      const item = await get<ReviewCase>(`/review-cases/${encodeURIComponent(id)}`);
      return {
        version: item.version, holder: item.assignee_id,
        canTake: item.allowed_actions.includes("assign_review_case") && !item.assignee_id, people: [],
        open: [`覆核狀態：${item.state}`, `未完成修訂 ${item.pending_revision_ids.length} 件`], history: [],
      };
    },
    path: id => `/review-cases/${encodeURIComponent(id)}/assignment`,
    body: target => ({ assignee_id: target, reason_code: "self_assigned" }),
    needs: { reason: "transfer", reasonLength: 80 },
    keeps: "本次指派記入研究覆核稽核。",
  },
  change_people_work_item: {
    async read(get, id, actor) {
      const { items } = await get<{ items: Work[] }>("/people/work-items");
      const item = items.find(row => row.report_version_id === id);
      if (!item) throw new Refused(404, "ORIGINAL_NOT_FOUND");
      const people = item.allowed_actions.includes("assign")
        ? item.eligible_assignees.map(row => ({ id: row.staff_id, name: row.name })) : [];
      return {
        version: item.revision, holder: item.assignee_id,
        canTake: !item.assignee_id && people.some(row => row.id === actor), people,
        open: [`簽署狀態：${item.state}`, `簽署期限：${taipeiTime(item.expires_at)}`],
        history: item.history.map(row => `${taipeiTime(row.at)}・${row.action === "assign" ? "改派" : "迴避"}・` +
          `${row.previous_assignee_id ?? "待安排"} → ${row.assignee_id ?? "待安排"}・${row.reason}`),
      };
    },
    path: id => `/people/work-items/${encodeURIComponent(id)}/actions`,
    body: (target, { reason, evidence }) => ({ action: "assign", assignee_id: target, reason, evidence_id: evidence }),
    needs: { reason: "always", evidence: true, reasonLength: 400 },
    keeps: "原承辦人、理由與證據會新增至待辦異動歷史。",
  },
  claim_pool_customer: {
    async read(get, id) {
      const seen = new Set<string>();
      let query = "limit=200";
      for (;;) {
        const page = await get<{ items: PoolEntry[]; next_cursor: string | null; as_of: string }>(`/ownership/company-pool?${query}`);
        const item = page.items.find(row => row.id === id);
        if (item) return {
          version: item.version, holder: item.claimed_by, people: [],
          canTake: item.state === "available" && !item.claimed_by && item.allowed_actions.includes("claim_pool_customer"),
          open: ["首次聯絡尚未完成"], history: [],
        };
        const cursor = page.next_cursor;
        if (!cursor) throw new Refused(404, "ORIGINAL_NOT_FOUND");
        if (seen.has(cursor)) throw new Error("Invalid pool cursor");
        seen.add(cursor);
        query = new URLSearchParams({ limit: "200", cursor, as_of: page.as_of }).toString();
      }
    },
    path: id => `/ownership/pool-entries/${encodeURIComponent(id)}/claim`,
    // datetime-local supplies Taipei wall time, as on the company pool screen.
    body: (target, { due }) => ({ salesperson_id: target,
      first_contact_due_at: (due.length === 16 ? due + ":00" : due) + "+08:00", reason_code: "pool_claim" }),
    needs: { reason: "transfer", due: true, reasonLength: 80 },
    keeps: "前一段歸屬保留在歸屬歷史。認領不代表成交，也不產生獎金。",
  },
};

/** The module answered and did not apply the command. */
class Refused extends Error {
  constructor(readonly status: number, readonly code: string, detail?: string) { super(detail ?? code); }
}

async function request<T>(fetcher: typeof fetch, path: string, command?: { version: number; key: string; body: string }): Promise<T> {
  const response = await fetcher(`/api/v1${path}`, {
    credentials: "same-origin", cache: "no-store",
    ...(command ? { method: "POST", body: command.body, headers: {
      "Content-Type": "application/json", "If-Match": `"${command.version}"`, "Idempotency-Key": command.key,
    } } : { headers: { Accept: "application/json" } }),
  });
  const value = await response.json().catch(() => null);
  if (response.ok && value) return value;
  // A timeout, gateway failure or unreadable success cannot tell whether a command was applied.
  if (response.ok || response.status === 408 || response.status >= 500) throw new Error(`HTTP_${response.status}`);
  throw new Refused(response.status, value?.code ?? `HTTP_${response.status}`, value?.detail);
}

type Attempt = {
  phase: "sending" | "unknown";
  item: Pick<Item, "work_item_id" | "title">;
  operation: string; objectId: string; action: Action; target: Person;
  version: number; key: string; body: string; sent: string;
  /** Set only after the original was read and still had the version this command was sent against. */
  unchanged?: true; checked?: string; note?: string;
};
type Outcome = { phase: "done" | "conflict" | "refused"; item: Attempt["item"]; text: string };
type Entry = Attempt | Outcome;
const unresolved = (entry?: Entry): entry is Attempt => entry?.phase === "sending" || entry?.phase === "unknown";

class Assignments {
  private rows: ReadonlyMap<string, Entry> = new Map();
  private listeners = new Set<() => void>();
  private readers = new Set<() => void>();
  constructor(private readonly fetcher: typeof fetch) {}

  snapshot = () => this.rows;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  onSettled(reader: () => void) {
    this.readers.add(reader);
    return () => { this.readers.delete(reader); };
  }

  private set(id: string, entry?: Entry) {
    const rows = new Map(this.rows);
    if (entry) rows.set(id, entry);
    else rows.delete(id);
    this.rows = rows;
    this.listeners.forEach(notify => notify());
  }
  private settle(attempt: Attempt, phase: Outcome["phase"], text: string) {
    this.set(attempt.item.work_item_id, { phase, item: attempt.item, text });
    this.readers.forEach(read => read());
  }
  dismiss(id: string) {
    if (!unresolved(this.rows.get(id))) this.set(id);
  }

  read(operation: string, objectId: string, actor: string) {
    return COMMANDS[operation]!.read(path => request(this.fetcher, path), objectId, actor);
  }

  /** One unresolved command per work item, across refreshes and page changes. */
  submit(attempt: Omit<Attempt, "phase" | "sent" | "key">) {
    const id = attempt.item.work_item_id;
    if (unresolved(this.rows.get(id))) return;
    void this.send({ ...attempt, phase: "sending", key: idempotencyKey(attempt.operation), sent: new Date().toISOString() });
  }
  /** Repeat the same command: key, version and body never change. */
  resend(id: string) {
    const attempt = this.rows.get(id);
    if (attempt?.phase === "unknown" && attempt.unchanged) void this.send(attempt);
  }

  private async send(original: Attempt) {
    const { item, action, target, operation, objectId } = original;
    const attempt: Attempt = { ...original, phase: "sending", unchanged: undefined, note: undefined };
    this.set(item.work_item_id, attempt);
    try {
      const saved = await request<{ assignee_id?: string; salesperson_id?: string }>(
        this.fetcher, COMMANDS[operation]!.path(objectId), attempt);
      if ((saved.assignee_id ?? saved.salesperson_id) !== target.id) throw new Error("ASSIGNMENT_RESPONSE_INVALID");
      this.settle(attempt, "done", `${actionLabel[action]}已完成，負責人為 ${target.name}。`);
    } catch (error) {
      if (!(error instanceof Refused)) {
        this.set(item.work_item_id, { ...attempt, phase: "unknown" });
        return;
      }
      const raced = error.status === 409 || error.status === 412;
      const now = raced ? await this.read(operation, objectId, target.id).catch(() => null) : null;
      this.settle(attempt, raced ? "conflict" : "refused", `${actionLabel[action]}未成立（${error.code}），未覆寫原件。` +
        (now ? `您看的版本 v${attempt.version}，目前 v${now.version}，目前承辦人：${now.holder ?? "待指派"}。`
          : raced ? "請查看原件確認目前承辦人。" : error.message === error.code ? "" : error.message));
    }
  }

  /** Read the original before anything can be sent again. */
  async query(id: string) {
    const attempt = this.rows.get(id);
    if (attempt?.phase !== "unknown") return;
    const checked = new Date().toISOString();
    let now: Original | null = null;
    try { now = await this.read(attempt.operation, attempt.objectId, attempt.target.id); } catch { /* still unknown */ }
    if (this.rows.get(id) !== attempt) return;
    if (!now) {
      this.set(id, { ...attempt, checked, unchanged: undefined, note: "目前無法讀取原件，結果仍未知，請稍後再查或洽主管。" });
    } else if (now.version === attempt.version) {
      this.set(id, { ...attempt, checked, unchanged: true, note: `原件仍為 v${now.version}，尚未記錄這次${actionLabel[attempt.action]}。` });
    } else if (now.holder === attempt.target.id) {
      this.settle(attempt, "done", `已查原件 v${now.version}，目前負責人為 ${attempt.target.name}，不需重送。`);
    } else {
      this.settle(attempt, "conflict", `原件已由 v${attempt.version} 更新為 v${now.version}，` +
        `目前承辦人：${now.holder ?? "待指派"}。原${actionLabel[attempt.action]}不再重送。`);
    }
  }
}

// App memoizes authorizedFetch per login, so another identity never sees these commands.
const sessions = new WeakMap<typeof fetch, Assignments>();

export function useAssignments(fetcher: typeof fetch, reload: () => void) {
  let session = sessions.get(fetcher);
  if (!session) sessions.set(fetcher, session = new Assignments(fetcher));
  const entries = useSyncExternalStore(session.subscribe, session.snapshot);
  useLayoutEffect(() => session.onSettled(reload), [session, reload]);
  return { session, entries };
}

const panelId = (id: string) => "assignment-panel:" + id;
const noticeId = (id: string) => "assignment-notice:" + id;

/** The one place that decides where the keyboard goes: this item's section, its row, its notice, then the list. */
function land(id: string) {
  if (document.activeElement !== document.body) return;
  const panel = document.getElementById(panelId(id));
  if (panel) panel.focus({ preventScroll: true });
  // Rows and list controls can be off screen, so these scroll into view.
  else (document.getElementById(id)?.querySelector<HTMLElement>("h3 button") ?? document.getElementById(noticeId(id))
    ?? document.querySelector<HTMLElement>('.workbench .work-item h3 button, .workbench [data-state="empty"] button')
    ?? document.querySelector<HTMLElement>('[data-state="failed"] button') ?? document.getElementById("main"))?.focus();
}
/** Ref for every control and region here that can disappear while it holds focus. */
const handsOver = (id: string) => (element: HTMLElement | null) => () => {
  // React runs this before removing the element. What replaces it is only known once the
  // commit is complete: the same update can also remove the row or move the notice.
  if (element?.contains(document.activeElement)) queueMicrotask(() => land(id));
};

export function AssignmentNotice({ session, entry }: { session: Assignments; entry: Entry }) {
  const id = entry.item.work_item_id;
  const region = { ref: handsOver(id), id: noticeId(id), tabIndex: -1, "data-assignment": entry.phase };
  if (!unresolved(entry)) return <div {...region} role={entry.phase === "done" ? "status" : "alert"}>
    <p>{entry.item.title}：{entry.text}</p>
    <button type="button" ref={handsOver(id)} onClick={() => session.dismiss(id)}>知道了</button>
  </div>;
  const label = actionLabel[entry.action];
  if (entry.phase === "sending") return <p {...region} role="status">
    {entry.item.title}：{label}送出中，對象 {entry.target.name}，請勿重複送出。</p>;
  return <div {...region} role="alert">
    <p>{entry.item.title}：{label}結果未知，對象 {entry.target.name}，送出 {taipeiTime(entry.sent)}，
      最後查詢 {entry.checked ? taipeiTime(entry.checked) : "尚未查詢"}。請先查詢原筆，確認前不可另送。</p>
    {entry.note && <p>{entry.note}</p>}
    <button type="button" ref={handsOver(id)} onClick={() => void session.query(id)}>查詢原筆</button>
    {entry.unchanged && <button type="button" ref={handsOver(id)} onClick={() => session.resend(id)}>以原請求重送</button>}
  </div>;
}

type Draft = { action: Action; original: Original };

export function AssignmentPanel({ item, identity, fetcher, session, entry, revision }: {
  item: Item; identity: DevIdentity; fetcher: typeof fetch; session: Assignments; entry?: Entry;
  /** Changes whenever the list was read again. */
  revision?: string;
}) {
  const { condition, operation, object_id: objectId, offers } = item.assignment ?? { condition: "", operation: null, object_id: null, offers: [] };
  const supported = operation !== null && objectId !== null && Object.hasOwn(COMMANDS, operation) && offers.length > 0;
  const [original, setOriginal] = useState<Original | "loading" | "failed">("loading");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [attempt, setAttempt] = useState(0);
  const actor = identity.actor_id;
  useEffect(() => {
    if (!supported) return;
    let live = true;
    setOriginal("loading");
    session.read(operation, objectId, actor).then(value => { if (live) setOriginal(value); },
      () => { if (live) setOriginal("failed"); });
    return () => { live = false; };
  }, [session, supported, operation, objectId, actor, revision, attempt]);

  if (!item.assignment) return null;
  const busy = unresolved(entry);
  const handOver = handsOver(item.work_item_id);
  let choices = null;
  if (supported && !busy && !draft) {
    if (original === "loading") choices = <p role="status">正在核對原件的承辦人與資格…</p>;
    else if (original === "failed") choices = <p role="alert">無法核對原件，暫不提供接手或轉派。
      <button type="button" ref={handOver} onClick={() => setAttempt(value => value + 1)}>重新核對</button></p>;
    else {
      const take = offers.includes("take_over") && original.canTake;
      const transfer = offers.includes("transfer") && original.people.some(row => row.id !== original.holder);
      choices = <>
        <p>原件 v{original.version}・目前承辦人：{original.holder ?? "待指派"}</p>
        {take && <button type="button" ref={handOver} onClick={() => setDraft({ action: "take_over", original })}>接手</button>}
        {transfer && <button type="button" ref={handOver} onClick={() => setDraft({ action: "transfer", original })}>轉派</button>}
        {!take && <p>不可接手：{original.holder ? "此工作已有承辦人。" : offers.includes("take_over") ? "您目前不符合接手條件。" : condition}</p>}
        {!transfer && <p>不可轉派：{offers.includes("transfer") ? "目前沒有合資格的接手人。" : condition}</p>}
      </>;
    }
  }
  return <section ref={handOver} id={panelId(item.work_item_id)} tabIndex={-1} aria-label="責任指派">
    <h4>接手與轉派</h4>
    {entry && <AssignmentNotice session={session} entry={entry} />}
    {!supported && <p>不提供接手或轉派：{condition}</p>}
    {choices}
    {draft && !busy && supported && <AssignmentForm item={item} draft={draft} identity={identity} command={COMMANDS[operation]!}
      fetcher={fetcher} cancel={() => setDraft(null)} submit={(target, body) => {
        session.submit({ item: { work_item_id: item.work_item_id, title: item.title }, operation, objectId,
          action: draft.action, target, version: draft.original.version, body });
        setDraft(null);
      }} />}
  </section>;
}

/** Shows who will be responsible, what is still open and what stays on record before anything is sent. */
function AssignmentForm({ item, draft: { action, original }, identity, command, fetcher, submit, cancel }: {
  item: Item; draft: Draft; identity: DevIdentity; command: Command; fetcher: typeof fetch;
  submit: (target: Person, body: string) => void; cancel: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const [evidence, setEvidence] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");
  useLayoutEffect(() => { heading.current?.focus(); }, []);
  const { needs } = command;
  const label = actionLabel[action];
  const people = original.people.filter(row => row.id !== original.holder);
  const create = async () => {
    setCreating(true);
    setError("");
    try { setEvidence(await attachSyntheticEvidence(fetcher, "UX5 工作指派合成證據")); }
    catch { setError("合成證據建立失敗，請重試。"); }
    finally { setCreating(false); }
  };
  const send = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const text = (name: string) => String(fields.get(name) ?? "").trim();
    const target = action === "take_over" ? { id: identity.actor_id, name: identity.label } : people.find(row => row.id === text("target"));
    if (!target) return;
    submit(target, JSON.stringify(command.body(target.id, { reason: text("reason"), evidence: text("evidence"), due: text("due") })));
  };
  return <form ref={handsOver(item.work_item_id)} onSubmit={send} aria-label={`確認${label}`}>
    <h4 ref={heading} tabIndex={-1}>確認{label}：{item.title}</h4>
    <p>原件 v{original.version}・目前承辦人：{original.holder ?? "待指派"}</p>
    {action === "take_over" && <p>接手人：{identity.label}（{identity.actor_id}）</p>}
    <p>未完項目</p>
    <ul>{original.open.map(row => <li key={row}>{row}</li>)}<li>下一步：{item.next_step}</li></ul>
    <p>{command.keeps}</p>
    {original.history.length > 0 && <><p>原責任歷史</p><ul>{original.history.map((row, index) => <li key={index}>{row}</li>)}</ul></>}
    {action === "transfer" && <p><label>轉派對象 <select name="target" required defaultValue="">
      <option value="">選擇合資格的接手人</option>
      {people.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
    </select></label></p>}
    {(action === "transfer" || needs.reason === "always") &&
      <p><label>{label}理由 <input name="reason" required maxLength={needs.reasonLength} pattern=".*\S.*" /></label></p>}
    {needs.evidence && <p><label>證據 ID <input name="evidence" required value={evidence} onChange={event => setEvidence(event.target.value)} /></label>
      <button type="button" disabled={creating} onClick={() => void create()}>建立合成證據</button></p>}
    {needs.due && <p><label>首次聯絡期限（台北時間） <input name="due" type="datetime-local" required /></label></p>}
    {error && <p role="alert">{error}</p>}
    <button type="button" onClick={cancel}>取消</button> <button type="submit">確認{label}</button>
  </form>;
}
