import { useContext, useLayoutEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Drafts, useDraft } from "../../shell/drafts";
import { attachSyntheticEvidence, type DevIdentity } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import {
  CHANGE_LABELS, ROLE_LABELS, REVIEW_ROLES, PeopleError, accessRules, denied, formatTime, peopleSession, scoped,
  usePeopleCommand, usePeopleQuery, type AccessRule, type Attempt, type Change, type ChangeKind, type PeopleSession,
  type WorkList, type StaffList, type Staff, type StaffView, type Work,
} from "./api";
import { Ux5ScreenPanel } from "./Ux5ScreenPanel";
import {
  PEOPLE_SCREEN_MODES, canViewPersonalTrades, isDisclosureResolved, parseScreenMode, type PeopleScreenMode,
} from "./ux5State";

const STAFF_STATES = { active: "在職", departed: "離職", unknown: "未核定任職" };
const WORK_STATES: Record<Work["state"], string> = {
  draft: "草稿", in_review: "覆核中", changes_requested: "退修", ready_to_sign: "待簽署",
  signature_pending: "等待簽署回呼", signed: "已簽署", superseded: "已被新版取代", withdrawn: "已撤回", expired: "已過期",
};
const CHANGE_STATES = { requested: "待覆核", approved: "已核准", returned: "已退回" };
const BLOCKS: Record<string, string> = {
  PEOPLE_EMPLOYMENT_INACTIVE: "任職未生效或已離職",
  PEOPLE_ROLE_OUT_OF_SCOPE: "職務或核准資源範圍不符",
  PEOPLE_SCOPE_DENIED: "用途或資料分類不符",
  PEOPLE_ACCESS_REVIEW_MISSING: "尚未完成職權定期複核",
  PEOPLE_ACCESS_REVIEW_EXPIRED: "職權複核期限已到",
  PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING: "資格缺少或已到期",
  PEOPLE_TRAINING_EXPIRED_OR_MISSING: "未完成有效訓練",
  PEOPLE_INSTRUMENT_CONFLICT: "有未解除的標的利益衝突",
  PEOPLE_DISCLOSURE_NOT_RESOLVED: "原申報尚未核定或完成補正核定",
  PEOPLE_SOD_CONFLICT: "職務組合違反職責分離規則",
  PEOPLE_WORK_RECUSED: "本人已迴避",
  PEOPLE_WORK_ASSIGNED_ELSEWHERE: "已由其他人承辦",
};

function Failure({ error, refresh }: { error: unknown; refresh?: () => void }) {
  const problem = error instanceof PeopleError ? error : null;
  if (denied(error)) return <StatePanel kind="denied" reference={problem?.reference ?? "PEOPLE_ACCESS"} />;
  const sourceOutage = problem !== null && problem.status === 503;
  return <div role="alert" className="action-error"
    {...(sourceOutage ? { "data-ux5-screen": "S19.1", "data-specific-state": "核驗來源故障" } : {})}>
    {sourceOutage && <p><strong>核驗來源故障：</strong>資料未取得，保留原證明並查核，不默認合格。</p>}
    <p>{problem ? `${problem.message}${problem.reference ? `（${problem.reference}）` : ""}` : "作業未完成，請確認連線或重新查詢。"}</p>
    {refresh && <button type="button" onClick={refresh}>重新載入</button>}
  </div>;
}

type Command = ReturnType<typeof usePeopleCommand>;

function CommandFeedback({ command, resource }: { command: Command; resource: string }) {
  const result = command.feedback.get(resource);
  if (!result) return null;
  return "receipt" in result ? <p role="status">{result.receipt}</p> : <Failure error={result.error}
    refresh={result.error instanceof PeopleError && result.error.code === "PEOPLE_POLICY_CHANGED" ? command.refresh : undefined} />;
}

function CommandStatus({ command, attempt, current, after, reapply }: {
  command: Command; attempt: Attempt; current?: number; after: string; reapply?: () => void;
}) {
  const { intent, state, revision, sent, key, reference } = attempt;
  const subject = intent.type === "work" ? intent.work.report_version_id :
    intent.type === "proposal" ? intent.staff.staff_id : intent.change.id;
  if (state === "pending") return <p role="status">處理中，請勿重複送出。</p>;
  if (state === "unknown") return <StatePanel kind="unknown" request={`${subject}・版本 ${revision}・${key}`}
    sent={sent} owner="目前登入者" last={attempt.last ?? "尚未查詢"} query={command.refresh}
    guidance={`尚無可核對的原筆紀錄。${reference ?? ""}`} />;
  if (!current || current <= revision) return <p role="alert">版本衝突，尚未取得可比較的新版。
    <button type="button" onClick={command.refresh}>查詢原筆</button></p>;
  return <StatePanel kind="changed" viewed={String(revision)} current={String(current)}
    differences={<>
      <p>原件 {subject}・{reference}</p>
      <p>原版 {attempt.draft?.before}</p><p>新版 {after}</p>
      {reapply ? <>
        <p>原草稿理由 {intent.body.reason}</p>
        {"evidence_id" in intent.body && <p>原證據 {intent.body.evidence_id}，請重新確認並填入證據。</p>}
        <p>套入後請重新核對，再送出新版操作。</p>
      </> : <p>目前狀態或權限不允許套回。</p>}
      <button type="button" onClick={() => command.release(attempt)}>捨棄原輸入，查看新版</button>
    </>} reapplyValid={reapply} />;
}

function EvidenceField({ fetcher, locked }: { fetcher: typeof fetch; locked: boolean }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const creating = useRef(false);
  async function create() {
    if (creating.current) return;
    creating.current = true;
    setBusy(true);
    setError(null);
    try { setValue(await attachSyntheticEvidence(fetcher, "UX4 人員與權限合成證據")); }
    catch (failure) { setError(failure); }
    finally { creating.current = false; setBusy(false); }
  }
  return <>
    <label>證據 ID <input name="evidence_id" required value={value} onChange={(event) => setValue(event.target.value)} /></label>
    <button type="button" disabled={busy || locked} onClick={() => void create()}>建立合成證據</button>
    {error !== null && <Failure error={error} />}
  </>;
}

function RoleSelect({ name }: { name: string }) {
  return <select name={name} required>{Object.entries(ROLE_LABELS).map(([code, label]) => <option key={code} value={code}>{label}</option>)}</select>;
}

function durationLabel(seconds: number) {
  if (seconds % 86400 === 0) return `${seconds / 86400} 天`;
  if (seconds % 3600 === 0) return `${seconds / 3600} 小時`;
  return seconds % 60 === 0 ? `${seconds / 60} 分鐘` : `${seconds} 秒`;
}

function AccessFields({ rules, kind }: { rules: AccessRule[]; kind: ChangeKind }) {
  const [choice, setChoice] = useState("");
  const selected = rules.find(rule => JSON.stringify(rule) === choice);
  return <>
    <label style={{ minWidth: 0 }}>職務、用途、資料分類及資源
      <select name="access_rule" required value={choice} style={{ minWidth: 0 }} onChange={event => setChoice(event.target.value)}>
        <option value="">請選擇申請範圍</option>
        {rules.map(rule => <option key={JSON.stringify(rule)} value={JSON.stringify(rule)}>
          {ROLE_LABELS[rule.role]}・{rule.purpose}・{rule.classification}・
          {rule.resource === "tenant" ? "本租戶全部" : rule.resource === "report_version" ? "指定報告版本" : rule.resource}
        </option>)}
      </select>
    </label>
    {selected && <p role="status">最長授權期間 {durationLabel(selected.max_seconds)}</p>}
    {selected?.resource === "report_version" && <label>限用的報告版本 ID <input required name="resource_id" /></label>}
    {kind === "delegate" && <label>被代理人 ID <input required name="delegator_id" /></label>}
  </>;
}

function ChangeFields({ kind, rules }: { kind: ChangeKind; rules: AccessRule[] }) {
  if (kind === "hire" || kind === "transfer") return <fieldset>
    <legend>生效職務</legend>
    {Object.entries(ROLE_LABELS).map(([code, title]) => <label key={code}><input name="roles" type="checkbox" value={code} /> {title}</label>)}
  </fieldset>;
  if (kind === "departure") return <p>生效後撤除職務與代理，歷史紀錄保留。</p>;
  if (kind === "revoke") return <>
    <label>撤除的職務 <RoleSelect name="role" /></label>
    <label>限撤回指定資源 ID（留空則撤除全部）<input name="resource_id" /></label>
  </>;
  if (kind === "review") return <label>下一次複核期限（台北時間）<input required name="review_due_at" type="datetime-local" /></label>;
  if (kind === "clear_conflict") return <label>原申報 ID <input required name="disclosure_id" /></label>;
  if (kind === "trade_declaration" || kind === "conflict_disclosure") return <>
    {kind === "trade_declaration" && <label>申報期間 <input required name="period" type="month" /></label>}
    <label>關聯標的（例如 TWSE:2330，多筆用逗號）<input name="instruments" required={kind === "conflict_disclosure"} /></label>
  </>;
  return <>
    {kind === "qualification" && <label>現有簽署憑證 ID <input required name="credential_id" /></label>}
    {kind === "training" && <label>課程代碼 <input required name="course_code" defaultValue="analyst_report" /></label>}
    {scoped(kind) && <AccessFields kind={kind} rules={rules} />}
    <label>有效期限（台北時間）<input required name="valid_until" type="datetime-local" /></label>
  </>;
}

const taipeiDate = (value: string) => new Date(`${value}+08:00`).toISOString();

function changeDetails(kind: ChangeKind, fields: FormData, rule?: AccessRule): Record<string, unknown> {
  const value = (name: string) => String(fields.get(name) ?? "").trim();
  switch (kind) {
    case "hire":
    case "transfer": return { roles: fields.getAll("roles") };
    case "departure": return {};
    case "qualification": return { credential_id: value("credential_id"), valid_until: taipeiDate(value("valid_until")) };
    case "training": return { course_code: value("course_code"), valid_until: taipeiDate(value("valid_until")) };
    case "revoke": {
      const resourceId = value("resource_id");
      return resourceId ? { role: value("role"), resource_id: resourceId } : { role: value("role") };
    }
    case "review": return { review_due_at: taipeiDate(value("review_due_at")) };
    case "clear_conflict": return { disclosure_id: value("disclosure_id") };
    case "trade_declaration":
    case "conflict_disclosure": return {
      instruments: value("instruments").toUpperCase().split(/[,、，]/).map((symbol) => symbol.trim()).filter(Boolean),
      ...(kind === "trade_declaration" ? { period: value("period") } : {}),
    };
    case "delegate":
    case "grant": {
      if (!rule) throw new Error("Missing access rule");
      return {
        role: rule.role, purpose: rule.purpose, classification: rule.classification,
        resource_id: rule.resource === "tenant" ? null : rule.resource === "report_version" ? value("resource_id") : rule.resource,
        valid_until: taipeiDate(value("valid_until")),
        ...(kind === "delegate" ? { delegator_id: value("delegator_id") } : {}),
      };
    }
  }
}

function canDecide(view: StaffView, change: Change, identity: DevIdentity) {
  return view.can_review && change.state === "requested" && change.staff_id === view.staff.staff_id &&
    change.maker_id !== identity.actor_id && change.staff_id !== identity.actor_id &&
    (!["trade_declaration", "conflict_disclosure", "clear_conflict"].includes(change.kind) || identity.roles.includes("compliance_supervisor"));
}

// Only user-editable values may cross a form boundary. Evidence, credentials,
// authority, referenced objects and the decision itself need a fresh selection.
const editable = new Set(["reason", "effective_at", "roles", "role", "valid_until", "course_code",
  "review_due_at", "period", "instruments"]);
type StaffDraft = {
  staff: string; revision: number; policy: string; purpose: string; fields: [string, string][];
};

function reviewKey(row: Change) {
  return JSON.stringify([row.id, row.revision, row.kind, row.maker_id, row.evidence_id, row.policy_version]);
}

function editableFields(data: FormData): [string, string][] {
  return [...data].filter((item): item is [string, string] => editable.has(item[0]) && typeof item[1] === "string");
}

function readEdits(form: HTMLFormElement) {
  let dirty = false;
  const fields: [string, string][] = [];
  for (const field of form.elements) {
    if (field instanceof HTMLSelectElement) {
      if (!field.name || field.selectedIndex <= 0) continue;
    } else if (field instanceof HTMLInputElement) {
      // The controlled evidence input mirrors its current value into defaultValue.
      const initial = field.name === "evidence_id" ? "" : field.defaultValue;
      if (field.type === "checkbox" ? !field.checked : field.value === initial) continue;
    } else continue;
    dirty = true;
    if (editable.has(field.name)) fields.push([field.name, field.value]);
  }
  return { dirty, fields };
}

function draftKey(view: StaffView, purpose: string) {
  return { staff: view.staff.staff_id, revision: view.staff.revision, policy: view.policy.version, purpose };
}

function sameView(draft: StaffDraft, view: StaffView) {
  return draft.staff === view.staff.staff_id && draft.revision === view.staff.revision && draft.policy === view.policy.version;
}

function workDraftKey(work: Work, policy: string) {
  return JSON.stringify([work.tenant_id, work.report_version_id, work.revision, work.assignee_id,
    policy, [...work.allowed_actions].sort()]);
}

type PeopleDrafts = { staff: StaffDraft[]; work: Record<string, string> };

// One shell draft for the login. A single leave decision covers all open and
// collapsed forms for this person, but a type switch only replaces the proposal.
function usePeopleDrafts(session: PeopleSession) {
  const key = `people:${session.id}`;
  const shell = useContext(Drafts);
  const [saved, save] = useDraft(key);
  useLayoutEffect(() => {
    // A hash-only remount renders before the previous useDraft cleanup asks
    // whether to keep edits. Consume that handoff after cleanup, before any GET resolves.
    const kept = shell?.get(key);
    if (kept) update(JSON.parse(kept));
  }, [shell, key]);
  const snapshot = useMemo<PeopleDrafts>(() => saved ? JSON.parse(saved) : { staff: [], work: {} }, [saved]);
  // Staff and research reads can complete in the same commit. Apply both
  // cleanups to the latest contents, even before the next render.
  const current = useRef(snapshot);
  function update(next: PeopleDrafts) {
    current.current = next;
    save(next.staff.length || Object.keys(next.work).length ? JSON.stringify(next) : "");
  }
  function setReason(key: string, reason: string) {
    const work = { ...current.current.work };
    if (reason) work[key] = reason;
    else delete work[key];
    update({ ...current.current, work });
  }
  function retainWork(valid: Set<string>) {
    const work = { ...current.current.work };
    const removed = Object.keys(work).filter(key => !valid.has(key));
    if (!removed.length) return;
    for (const key of removed) delete work[key];
    update({ ...current.current, work });
  }
  const [forms] = useState(() => new Map<HTMLFormElement, ReturnType<typeof draftKey>>());

  function persist(next: StaffDraft[]) {
    update({ ...current.current, staff: next });
  }
  function remove(matches: (entry: StaffDraft) => boolean) {
    const entries = current.current.staff;
    const next = entries.filter(row => !matches(row));
    if (next.length !== entries.length) persist(next);
  }
  function put(...changes: StaffDraft[]) {
    const other = current.current.staff.filter(row => !changes.some(edit => edit.staff === row.staff && edit.purpose === row.purpose));
    persist([...changes.filter(row => row.fields.length), ...other]);
  }
  function leave(destination: string, purpose?: string) {
    const changes: StaffDraft[] = [];
    for (const [form, key] of forms) {
      if ((purpose && key.purpose !== purpose) || form.hasAttribute("inert")) continue;
      const { dirty, fields } = readEdits(form);
      if (dirty) changes.push({ ...key, fields });
    }
    if (!changes.length) return true;
    const action = changes.some(change => change.fields.length) ? "保留草稿並切換" : "切換";
    if (!window.confirm(`尚有未送出的內容。確定要${action}至「${destination}」嗎？\n證據、憑證、關聯 ID 和授權範圍須重新填選。取消會留在原表單。`)) return false;
    // Capture live inputs again, including edits still on screen after a rejected POST.
    put(...changes);
    return true;
  }
  return {
    staff: { entries: snapshot.staff, forms, put, remove, leave },
    work: { reasons: snapshot.work, setReason, retainWork },
  };
}

type StaffDrafts = ReturnType<typeof usePeopleDrafts>["staff"];
type WorkDrafts = ReturnType<typeof usePeopleDrafts>["work"];

function StaffForm({ drafts, view, purpose, locked, submit, onEdit, children }: {
  drafts: StaffDrafts; view: StaffView; purpose: string; locked: boolean; onEdit?: () => void;
  submit: (event: FormEvent<HTMLFormElement>) => void; children: ReactNode;
}) {
  const form = useRef<HTMLFormElement>(null);
  const { forms } = drafts;
  const entry = drafts.entries.find(row => sameView(row, view) && row.purpose === purpose);
  const [{ initial, reset }, setForm] = useState({ initial: entry, reset: 0 });
  useLayoutEffect(() => {
    const node = form.current!;
    forms.set(node, draftKey(view, purpose));
    if (reset) node.querySelector<HTMLElement>("select, input")?.focus();
    if (initial) {
      for (const field of node.elements) {
        if (!(field instanceof HTMLInputElement || field instanceof HTMLSelectElement)) continue;
        const values = initial.fields.filter(([name]) => field.name === name).map(([, value]) => value);
        if (field instanceof HTMLInputElement && field.type === "checkbox") field.checked = values.includes(field.value);
        else if (values[0] !== undefined) field.value = values[0];
      }
      node.closest("details")?.setAttribute("open", "");
    }
    return () => { forms.delete(node); };
  }, [forms, view, initial, purpose, reset]);
  return <form key={reset} className="people-form" ref={form} inert={locked} onSubmit={submit} onChange={event => {
    if (locked || !event.target.name) return;
    onEdit?.();
    drafts.put({ ...draftKey(view, purpose), fields: readEdits(event.currentTarget).fields });
  }}>
    {initial && entry && <span role="status">已恢復未送出的草稿，請重新核對。</span>}
    {children}
    {entry && !locked && <button type="button" onClick={() => {
      drafts.remove(row => sameView(row, view) && row.purpose === purpose);
      setForm({ initial: undefined, reset: reset + 1 });
      onEdit?.();
    }}>捨棄本表單草稿</button>}
  </form>;
}

function allowedChanges(view: StaffView) {
  return view.allowed_changes.filter(item => !scoped(item) || accessRules(view.policy, item).length);
}

function staffSummary(staff: Staff) {
  return `${STAFF_STATES[staff.employment]}・職務 ${staff.roles.join("、") || "—"}・複核期限 ${formatTime(staff.review_due_at)}`;
}

function StaffDetail({ id, session, identity, drafts, mode, workItems, onSelectMode, onFocusWork, onRefresh, onDenied }: {
  drafts: StaffDrafts;
  mode: PeopleScreenMode;
  workItems?: Work[];
  onSelectMode: (mode: PeopleScreenMode) => void;
  onFocusWork: () => void;
  onDenied: (error: unknown) => void;
  id: string; session: PeopleSession; identity: DevIdentity; onRefresh: () => void;
}) {
  const command = usePeopleCommand<StaffView>(session, `/staff/${encodeURIComponent(id)}`, onDenied, onRefresh);
  const { result } = command;
  const attempt = command.attempts.get(id);
  const [selected, setSelected] = useState<ChangeKind | null>(null);
  const [openProposal, setOpenProposal] = useState(false);
  const refocusKind = useRef(false);
  const proposalRef = useRef<HTMLDetailsElement>(null);
  const [invalidScope, setInvalidScope] = useState("");
  const allowed = result.kind === "ready" ? allowedChanges(result.value) : [];
  const saved = result.kind === "ready" ? drafts.entries.find(row => sameView(row, result.value) &&
    allowed.some(item => item === row.purpose)) : undefined;
  const kind = selected && allowed.includes(selected) ? selected : allowed.find(item => item === saved?.purpose) ?? allowed[0];
  useLayoutEffect(() => {
    if (result.kind !== "ready") return;
    const view = result.value;
    if (kind) setSelected(kind);
    const valid = new Set<string>(allowed);
    for (const change of view.history) if (canDecide(view, change, identity)) valid.add(reviewKey(change));
    drafts.remove(row => row.staff === id && (!sameView(row, view) || !valid.has(row.purpose)));
  }, [result, id, identity]);
  useLayoutEffect(() => {
    if (openProposal && proposalRef.current) {
      proposalRef.current.open = true;
      setOpenProposal(false);
    }
  }, [openProposal, kind]);
  if (result.kind === "loading") return <p role="status">正在載入人員資格與職權歷史…</p>;
  if (result.kind === "error") return <QueryFailure command={command} error={result.error} />;
  const view = result.value;

  function startProposal(nextKind: ChangeKind) {
    if (attempt || !allowed.includes(nextKind)) return;
    if (kind && nextKind !== kind && !drafts.leave(CHANGE_LABELS[nextKind], kind)) return;
    setInvalidScope("");
    setSelected(nextKind);
    setOpenProposal(true);
    if (proposalRef.current) proposalRef.current.open = true;
  }

  function propose(event: FormEvent<HTMLFormElement>, proposal: ChangeKind) {
    event.preventDefault();
    if (attempt || !allowed.includes(proposal)) return;
    const fields = new FormData(event.currentTarget);
    const { staff_id, revision } = view.staff;
    const effective = taipeiDate(String(fields.get("effective_at")));
    const rule = accessRules(view.policy, proposal).find(item => JSON.stringify(item) === fields.get("access_rule"));
    if (scoped(proposal)) {
      const duration = Date.parse(taipeiDate(String(fields.get("valid_until")))) - Date.parse(effective);
      if (!rule || duration <= 0 || duration > rule.max_seconds * 1000 ||
          (rule.resource === "report_version" && !String(fields.get("resource_id") ?? "").trim())) {
        setInvalidScope("請核對授權範圍。有效期限須晚於生效時間且不可超過政策上限。");
        return;
      }
    }
    setInvalidScope("");
    void command.submit({ type: "proposal", staff: { staff_id, revision }, knownIds: view.history.map(item => item.id), body: {
      kind: proposal, effective_at: effective, details: changeDetails(proposal, fields, rule),
      ...(rule ? { policy_version: view.policy.version } : {}),
      reason: String(fields.get("reason")), evidence_id: String(fields.get("evidence_id")),
    } }, fields, "異動已送出，等待獨立覆核。", staffSummary(view.staff));
    if (command.attempts.has(id)) drafts.remove(row => row.staff === id && row.purpose === proposal);
  }

  function review(event: FormEvent<HTMLFormElement>, change: Change) {
    event.preventDefault();
    const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value");
    const disclosureUnresolved = change.kind === "clear_conflict"
      && !isDisclosureResolved(view.history, String(change.details.disclosure_id ?? "")).resolved;
    if (attempt || (action !== "approve" && action !== "return") || !canDecide(view, change, identity) ||
        (action === "approve" && (disclosureUnresolved || (scoped(change.kind) && change.policy_version !== view.policy.version)))) return;
    const fields = new FormData(event.currentTarget);
    const { staff_id, id, revision, kind, maker_id, evidence_id, policy_version } = change;
    void command.submit({ type: "decision", change: { staff_id, id, revision, kind, maker_id, evidence_id, policy_version },
      staffRevision: view.staff.revision, body: { decision: action, reason: String(fields.get("reason")) } },
      fields, action === "approve" ? "核准已記錄。" : "退回原因已記錄。", CHANGE_STATES[change.state]);
    if (command.attempts.has(staff_id)) drafts.remove(row => row.staff === staff_id && row.purpose === reviewKey(change));
  }

  function status(original: Attempt) {
    const intent = original.intent;
    if (intent.type === "proposal") return <CommandStatus command={command} attempt={original}
      after={staffSummary(view.staff)} current={view.staff.revision}
      reapply={!allowed.includes(intent.body.kind) ||
        (scoped(intent.body.kind) && intent.body.policy_version !== view.policy.version) ? undefined : () => {
        setSelected(intent.body.kind);
        if (original.draft) drafts.put({ ...draftKey(view, intent.body.kind), fields: editableFields(original.draft.fields) });
        command.release(original);
      }} />;
    if (intent.type !== "decision") return null;
    const row = view.history.find(item => item.id === intent.change.id && item.staff_id === id);
    return <CommandStatus command={command} attempt={original} current={row?.revision}
      after={row ? CHANGE_STATES[row.state] : "無可見紀錄"}
      reapply={!row || !canDecide(view, row, identity) || row.evidence_id !== intent.change.evidence_id ? undefined : () => {
        if (original.draft) drafts.put({ ...draftKey(view, reviewKey(row)), fields: editableFields(original.draft.fields) });
        command.release(original);
      }} />;
  }

  const hideSensitiveDisclosures = !canViewPersonalTrades(view, identity);
  const visibleHistory = hideSensitiveDisclosures
    ? view.history.filter(item => item.kind !== "trade_declaration" && item.kind !== "conflict_disclosure")
    : view.history;
  const hasHiddenDisclosures = visibleHistory.length < view.history.length || Boolean(view.disclosures_redacted);

  return <section className="panel people-stack">
    <h3>{view.staff.name}・{STAFF_STATES[view.staff.employment]}</h3>
    <p>人員 ID {view.staff.staff_id}・版本 {view.staff.revision}</p>
    <p>有效職務 {view.staff.roles.join("、") || "—"}・複核期限 {formatTime(view.staff.review_due_at)}</p>
    <CommandFeedback command={command} resource={id} />
    {attempt && status(attempt)}
    <Ux5ScreenPanel
      mode={mode}
      view={view}
      identity={identity}
      allowed={allowed}
      locked={!!attempt}
      workItems={workItems}
      onSelectMode={onSelectMode}
      onStartProposal={startProposal}
      onRefresh={command.refresh}
      onFocusWork={onFocusWork}
    />
    {(view.policy.access_rules?.length === 0 || allowed.length !== view.allowed_changes.length) &&
      <p role="status">目前無符合政策的授權範圍。</p>}
    {kind && attempt?.state !== "changed" && <details key={view.staff.revision} ref={proposalRef}>
      <summary>提出人員異動或申報</summary>
      <StaffForm key={kind} drafts={drafts} view={view} purpose={kind} locked={!!attempt}
        onEdit={() => setInvalidScope("")} submit={(event) => propose(event, kind)}>
        <label>異動類型 <select value={kind} ref={node => {
          if (node && refocusKind.current) {
            refocusKind.current = false;
            node.focus();
          }
        }} onChange={event => {
          const next = event.target.value as ChangeKind;
          if (!attempt && next !== kind && allowed.includes(next) && drafts.leave(CHANGE_LABELS[next], kind)) {
            refocusKind.current = document.activeElement === event.target;
            setInvalidScope("");
            setSelected(next);
          }
        }}>
          {allowed.map((item) => <option key={item} value={item}>{CHANGE_LABELS[item]}</option>)}
        </select></label>
        <label>預定生效時間（台北時間）<input required name="effective_at" type="datetime-local" /></label>
        {scoped(kind) && <p>授權政策 {view.policy.version}，送出後須由他人覆核。</p>}
        <ChangeFields key={kind} kind={kind} rules={accessRules(view.policy, kind)} />
        {invalidScope && <p role="alert">{invalidScope}</p>}
        <label>提出原因 <input required name="reason" maxLength={400} /></label>
        <EvidenceField locked={!!attempt} fetcher={session.fetcher} />
        <button type="submit" disabled={!!attempt}>送出異動</button>
      </StaffForm>
    </details>}
    <h4>沿革與證據</h4>
    {hideSensitiveDisclosures && (mode === "S19.3" || hasHiddenDisclosures) && (
      <p role="status">已依權限隱藏個人交易明細與利益衝突細節；一般主管僅見必要職務限制。</p>
    )}
    {visibleHistory.length === 0 && (
      <p>{hasHiddenDisclosures ? "目前沒有可檢視的異動。" : "目前沒有已記錄的異動。"}</p>
    )}
    {[...visibleHistory].reverse().map((item) => {
      const clearance = item.kind === "clear_conflict"
        ? isDisclosureResolved(view.history, String(item.details.disclosure_id ?? ""))
        : null;
      const approveBlocked = (scoped(item.kind) && item.policy_version !== view.policy.version)
        || (clearance !== null && !clearance.resolved);
      return <details key={item.id} data-change-id={item.id}>
      <summary>{CHANGE_LABELS[item.kind]}・{CHANGE_STATES[item.state]}・{formatTime(item.proposed_at)}</summary>
      <p>異動編號 {item.id}・預定生效 {formatTime(item.effective_at)}</p>
      <p>提出人 {item.maker_id}・證據 {item.evidence_id}・{item.reason}</p>
      {scoped(item.kind) && <p>授權政策 {item.policy_version}
        {item.details.resource_id === null && "・本租戶全部"}
        {item.state === "approved" && (view.effective_access?.includes(item.id) ? "・目前生效" : "・目前未生效")}
        {item.policy_version !== view.policy.version && "・政策已變更，須重新申請"}
      </p>}
      {clearance !== null && <p role="status">原申報狀態：{clearance.resolved
        ? "已核定／已完成補正核定（可審查解除）"
        : `${clearance.original ? CHANGE_STATES[clearance.original.state] : "未找到"}・${clearance.reason}`}</p>}
      {item.checker_id && <p>核決人 {item.checker_id}・{formatTime(item.decided_at)}・{item.decision_reason}</p>}
      <dl>{Object.entries(item.details).filter(([, value]) => value !== null).map(([field, value]) =>
        <div key={field}><dt>{detailLabel(field)}</dt><dd>{Array.isArray(value) ? (value.join("、") || "—") : value}</dd></div>)}</dl>
      {attempt?.state !== "changed" && canDecide(view, item, identity) &&
        <StaffForm key={reviewKey(item)} drafts={drafts} view={view} purpose={reviewKey(item)} locked={!!attempt}
          submit={event => review(event, item)}>
          <label>決定原因 <input required name="reason" maxLength={400} /></label>
          <button type="submit" value="approve" disabled={!!attempt || approveBlocked}>核准</button>
          <button type="submit" value="return" disabled={!!attempt}>退回</button>
        </StaffForm>}
    </details>;
    })}
  </section>;
}

function detailLabel(value: string) {
  const labels: Record<string, string> = {
    roles: "職務", role: "職務", purpose: "用途", classification: "資料分類", resource_id: "資源 ID",
    valid_until: "有效期限", credential_id: "憑證", course_code: "課程", delegator_id: "被代理人",
    review_due_at: "下次複核", period: "期間", instruments: "標的", disclosure_id: "原申報",
  };
  return labels[value] ?? value;
}

function QueryFailure({ command, error }: { command: Command; error: unknown }) {
  if (error instanceof PeopleError && error.code === "PEOPLE_TARGET" && !command.attempts.size) {
    return <p role="alert">{error.message}<button type="button" onClick={command.refresh}>查詢原筆</button></p>;
  }
  if (denied(error) || !command.attempts.size) return <Failure error={error} refresh={command.refresh} />;
  return <>
    <p role="alert">原筆讀取失敗，請重新查詢。</p>
    {[...command.attempts.values()].map(attempt => <CommandStatus key={attempt.key} command={command}
      attempt={attempt} after="" />)}
  </>;
}

function workSummary(row: Pick<Work, "state" | "assignee_id">) {
  return `${WORK_STATES[row.state]}・承辦 ${row.assignee_id ?? "待安排"}`;
}

function WorkRow({ work, command, fetcher, drafts, draftId }: {
  work: Work; command: Command; fetcher: typeof fetch; drafts: WorkDrafts; draftId: string;
}) {
  const attempt = command.attempts.get(work.report_version_id);
  const intent = attempt?.intent;
  const [initial, setInitial] = useState(() => ({
    reason: attempt ? "" : drafts.reasons[draftId] ?? "", assignee: "",
  }));
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value");
    if (attempt || (action !== "assign" && action !== "recuse") || !work.allowed_actions.includes(action)) return;
    const fields = new FormData(event.currentTarget);
    const { tenant_id, report_version_id, assignee_id, revision } = work;
    if (action === "assign" && !work.eligible_assignees.some(row => row.staff_id === fields.get("assignee_id"))) return;
    void command.submit({ type: "work", work: { tenant_id, report_version_id, assignee_id, revision }, body: {
      ...(action === "assign" ? { action, assignee_id: String(fields.get("assignee_id")) } : { action }),
      reason: String(fields.get("reason")), evidence_id: String(fields.get("evidence_id")),
    } }, fields, action === "assign" ? "改派已記錄。" : "迴避已記錄。", workSummary(work));
    if (command.attempts.has(report_version_id)) drafts.setReason(draftId, "");
  }
  const eligible = intent?.type === "work" && intent.work.tenant_id === work.tenant_id &&
    work.allowed_actions.includes(intent.body.action) &&
    (intent.body.action === "recuse" || work.eligible_assignees.map(row => row.staff_id).includes(intent.body.assignee_id));
  return <section className="people-work">
    {attempt && intent?.type === "work" && <CommandStatus attempt={attempt} command={command}
      current={work.revision} after={workSummary(work)}
      reapply={!eligible ? undefined : () => {
        // Only explicit comparison can bring a still-eligible target forward.
        // A subsequent refresh retains just the reason, like any unsent edit.
        const { body } = intent;
        setInitial({ reason: body.reason, assignee: body.action === "assign" ? body.assignee_id : "" });
        drafts.setReason(draftId, body.reason);
        command.release(attempt);
      }} />}
    <h4>{work.title}</h4>
    <CommandFeedback command={command} resource={work.report_version_id} />
    <p>{work.instruments.join("、")}・{WORK_STATES[work.state]}・{formatTime(work.expires_at)}</p>
    <p>承辦 {work.assignee_id ?? "待安排"}{work.signing_block ? `・本人簽署狀態：${BLOCKS[work.signing_block] ?? work.signing_block}` : ""}{work.assignee_signing_block ? `・承辦人受阻：${BLOCKS[work.assignee_signing_block] ?? work.assignee_signing_block}` : ""}</p>
    {!work.signing_block && work.state === "ready_to_sign" && <a href={`#/report-versions/${work.report_version_id}/sign`}>開啟簽署</a>}
    {attempt?.state !== "changed" && work.allowed_actions.length > 0 && <details open={!!initial.reason}>
      <summary>記錄迴避或改派</summary>
      <form className="people-form" inert={!!attempt} onSubmit={submit}>
        {work.allowed_actions.includes("assign") && <label>可改派的人員 <select name="assignee_id"
          required={!attempt && work.eligible_assignees.length > 0 && !work.allowed_actions.includes("recuse")} defaultValue={initial.assignee}>
          <option value="">選擇承辦人</option>{work.eligible_assignees.map((person) =>
            <option key={person.staff_id} value={person.staff_id}>{person.name}</option>)}
        </select></label>}
        <label>原因 <input required name="reason" maxLength={400} defaultValue={initial.reason}
          onChange={event => { if (!attempt) drafts.setReason(draftId, event.target.value); }} /></label>
        <EvidenceField locked={!!attempt} fetcher={fetcher} />
        {work.allowed_actions.includes("recuse") && <button type="submit" value="recuse" disabled={!!attempt}>迴避此件</button>}
        {work.allowed_actions.includes("assign") && <button type="submit" value="assign" disabled={!!attempt || !work.eligible_assignees.length}>改派</button>}
      </form>
    </details>}
    {work.history.length > 0 && <details>
      <summary>待辦異動歷史</summary>
      <ul>{work.history.map((row) => <li key={row.revision}>{row.action === "recuse" ? "迴避" : "改派"}・{formatTime(row.at)}
        ・{row.reason}・證據 {row.evidence_id}</li>)}</ul>
    </details>}
  </section>;
}

function ResearchWork({ session, drafts, onDenied, onLoaded }: {
  session: PeopleSession; drafts: WorkDrafts; onDenied: (error: unknown) => void;
  onLoaded?: (items: Work[]) => void;
}) {
  const command = usePeopleCommand<WorkList>(session, "/work-items", onDenied);
  const { result } = command;
  useLayoutEffect(() => {
    if (result.kind !== "ready") return;
    const { items, policy } = result.value;
    onLoaded?.(items);
    drafts.retainWork(new Set(items.filter(work => work.allowed_actions.length &&
      !result.pending.has(work.report_version_id) && !command.attempts.has(work.report_version_id))
      .map(work => workDraftKey(work, policy.version))));
  }, [result]);
  if (result.kind === "loading") return <p role="status">正在載入研究簽署待辦…</p>;
  if (result.kind === "error") return <QueryFailure command={command} error={result.error} />;
  const items = result.value.items;
  const missing = [...result.pending].some(id => !items.some(item => item.report_version_id === id));
  return <section id="people-research-work" className="panel people-stack">
    <h3>研究簽署待辦與沿革</h3>
    {missing && <p role="alert">原待辦目前無法核對，仍待查。
      <button type="button" onClick={command.refresh}>查詢原筆</button></p>}
    {!missing && items.length === 0 && <p>目前沒有可處理的簽署待辦。</p>}
    {items.map(work => {
      const draftId = workDraftKey(work, result.value.policy.version);
      return <WorkRow key={draftId} draftId={draftId} drafts={drafts} work={work} command={command} fetcher={session.fetcher} />;
    })}
  </section>;
}

export function PeopleWorkbench({ fetcher, identity }: { fetcher: typeof fetch; identity: DevIdentity | null }) {
  if (!identity) return <StatePanel kind="denied" reference="PEOPLE_ACCESS" />;
  const session = peopleSession(fetcher, identity);
  return <PeopleContent key={session.id} session={session} identity={identity} />;
}

function PeopleContent({ session, identity }: { session: PeopleSession; identity: DevIdentity }) {
  const staff = usePeopleQuery<StaffList>(session, "/staff");
  const { staff: drafts, work: workDrafts } = usePeopleDrafts(session);
  const [chosen, setChosen] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const [mode, setMode] = useState<PeopleScreenMode>(() => parseScreenMode(window.location.hash));
  const [workItems, setWorkItems] = useState<Work[] | undefined>(undefined);
  const list = staff.result.kind === "ready" ? staff.result.value.items : [];
  const pending = staff.result.kind === "ready" ? staff.result.pending : undefined;
  const missing = pending && [...pending].some(id => !list.some(row => row.staff_id === id));
  const preferred = list.find(row => pending?.has(row.staff_id))?.staff_id;
  const selected = list.some((row) => row.staff_id === chosen) ? chosen : preferred ?? list[0]?.staff_id;
  useLayoutEffect(() => {
    if (preferred && selected === preferred) setChosen(preferred);
  }, [preferred, selected]);
  const restricted = staff.result.kind === "error" && denied(staff.result.error);
  useLayoutEffect(() => {
    if (restricted) {
      drafts.remove(() => true);
      workDrafts.retainWork(new Set());
    }
    if (staff.result.kind === "ready") drafts.remove(entry => !list.some(row => row.staff_id === entry.staff));
  }, [staff.result, restricted]);
  function selectMode(nextMode: PeopleScreenMode) {
    if (nextMode === mode) return;
    const target = PEOPLE_SCREEN_MODES.find(item => item.id === nextMode);
    if (target && drafts.leave(target.label)) setMode(nextMode);
  }
  function focusWork() {
    document.getElementById("people-research-work")?.scrollIntoView?.({ block: "start" });
  }
  return <section className="people-stack" aria-label="人員資格與權限">
    <h2>人員資格與權限</h2>
    {staff.result.kind === "ready" && <nav className="people-tabs" role="tablist" aria-label="人員與權限檢視模式">
      {PEOPLE_SCREEN_MODES.map(tab => <button key={tab.id} type="button" role="tab"
        aria-selected={mode === tab.id} className={mode === tab.id ? "active" : undefined}
        onClick={() => selectMode(tab.id)}>{tab.shortLabel}</button>)}
    </nav>}
    {staff.result.kind === "loading" && <p role="status">載入人員名錄…</p>}
    {staff.result.kind === "error" && <Failure error={staff.result.error} refresh={staff.refresh} />}
    {staff.result.kind === "ready" && <>
      <p>公司制度 {staff.result.value.policy.status}・合成規則 {staff.result.value.policy.version}。</p>
      <details><summary>待公司核定項目</summary>
        <ul>{staff.result.value.policy.pending_company_decisions.map((item) => <li key={item}>{item}</li>)}</ul>
      </details>
      {missing && <p role="alert">原人員目前無法核對，仍待查。
        <button type="button" onClick={staff.refresh}>查詢原筆</button></p>}
      {selected ? <label>選擇人員 <select value={selected} onChange={event => {
        const next = list.find(row => row.staff_id === event.target.value);
        if (next && next.staff_id !== selected && drafts.leave(next.name)) setChosen(next.staff_id);
      }}>
        {list.map((row) => <option key={row.staff_id} value={row.staff_id}>{row.name}（{STAFF_STATES[row.employment]}）</option>)}
      </select></label> : <p>沒有可檢視的人員。</p>}
    </>}
    {selected && <StaffDetail key={selected} id={selected} session={session} identity={identity} drafts={drafts}
      mode={mode} workItems={workItems} onSelectMode={selectMode} onFocusWork={focusWork} onDenied={staff.restrict}
      onRefresh={() => {
        drafts.remove(row => row.staff === selected);
        staff.refresh();
        setReloadKey((value) => value + 1);
      }} />}
    {!restricted && identity.roles.some(role => REVIEW_ROLES.includes(role)) &&
      <ResearchWork key={reloadKey} session={session} drafts={workDrafts} onLoaded={setWorkItems} onDenied={error => {
        workDrafts.retainWork(new Set());
        if (error instanceof PeopleError && error.status === 401) staff.restrict(error);
      }} />}
  </section>;
}
