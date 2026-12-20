import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode, type RefObject } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import { ComplianceApi, ComplianceError, denied, type AcceptedReceipt, type Decision, type Evidence, type Material, type Operation, type PolicyBoard } from "./api";

type RecordView = Material | PolicyBoard;
type Prepared<T> = { body: object; verifyResult: (saved: T, actor?: string) => boolean };
type Intent<T> = {
  operation: Operation;
  label: string;
  path: string;
  subject: string;
  describe: (current: T) => string;
  // Only editable text can be restored. Decisions and attachments must be supplied again.
  reapply?: { fields: string[]; allowed: (current: T) => boolean };
};
type MaterialOwner = Pick<Material, "id" | "tenant_id" | "created_by">;
type Attempt<T> = Intent<T> & {
  key: string; sent: string; version?: number; viewed: string;
  kind: "pending" | "unknown" | "changed";
  request?: { body: string; principal: ComplianceApi["principal"]; verifyResult: Prepared<T>["verifyResult"] };
  edits: Record<string, string>;
  reference?: string;
  owner?: MaterialOwner;
};
type Result<T> = { saved: T; message: string } | { denied: ComplianceError };

// One mounted reader per aggregate. The slot survives tab, row and version
// changes. A completion can notify only the current reader of this same slot.
type DraftFields = Record<string, string>;
type MaterialDraft = {
  version: number; tenant: string; creator: string; principal: ComplianceApi["principal"];
  revision: number; digest: string; fields: DraftFields;
};
type Slot<T> = {
  highestVersion: number; attempt?: Attempt<T>; notify?: (result?: Result<T>) => void;
  drafts?: Map<string, MaterialDraft>;
  editors?: Set<() => { dirty: boolean; save: () => void }>;
};
// App memoizes authorizedFetch for one signed-in identity. Credential strings
// never become command keys or browser storage entries.
const sessions = new WeakMap<typeof fetch, Map<string, Slot<unknown>>>();
export function forgetAttempts(api: ComplianceApi) {
  sessions.get(api.fetcher)?.forEach(slot => {
    delete slot.attempt;
    slot.highestVersion = 0;
    slot.drafts?.clear();
  });
}

function slotFor<T>(api: ComplianceApi, resource: string): Slot<T> {
  let slots = sessions.get(api.fetcher);
  if (!slots) sessions.set(api.fetcher, slots = new Map());
  if (!slots.has(resource)) slots.set(resource, { highestVersion: 0 });
  return slots.get(resource) as Slot<T>;
}

// Sample the mounted controls only when leaving. Cancellation changes neither
// the selection nor the controls, including evidence and the chosen decision.
export function leaveMaterial(api: ComplianceApi, id: string) {
  const slot = slotFor<Material>(api, `/materials/${id}`);
  if (slot.attempt || !slot.editors) return true;
  const edits = Array.from(slot.editors, read => read());
  if (edits.some(edit => edit.dirty) &&
      !window.confirm("有尚未送出的變更，確定離開此素材？同版文字將暫存，選項與證據須重新填寫。")) return false;
  edits.forEach(edit => edit.save());
  return true;
}

// Only validated current views advance the public version. CREATE shares the
// resolved material's slot with its detail reader, even across remounts.
function observeVersion(api: ComplianceApi, path: string, view: RecordView, acceptedVersion = 0) {
  const resource = path === "/materials" && "id" in view ? `/materials/${view.id}` : path;
  const target = slotFor(api, resource);
  if (view.version < Math.max(acceptedVersion, target.highestVersion)) throw new Error();
  target.highestVersion = view.version;
  if ("id" in view && target.drafts) {
    for (const [action, draft] of target.drafts) {
      const row = action === "withdraw_compliance_material" || action === "record_compliance_material_use"
        ? view.versions.find(item => item.revision === view.effective_revision) : view.versions.at(-1);
      if (draft.version !== view.version || draft.tenant !== view.tenant_id || draft.creator !== view.created_by
          || draft.principal !== api.principal || !view.allowed_actions.includes(action)
          || draft.revision !== row?.revision || draft.digest !== row.revision_sha256) target.drafts.delete(action);
    }
  }
}

export type Commands<T> = {
  slot: Slot<T>; api: ComplianceApi; resource: string; current?: T; attempt?: Attempt<T>;
  begin: () => void;
  conflictForm: RefObject<HTMLFormElement | null>;
};

function validRecord(view: RecordView, path: string, owner?: MaterialOwner) {
  if (!Number.isSafeInteger(view.version) || view.version < 1 || !Array.isArray(view.allowed_actions)) return false;
  if (path === "/policies") return "lines" in view && Array.isArray(view.lines) && Array.isArray(view.service_gates?.items);
  return "id" in view && !!view.id && (path === "/materials" || path === `/materials/${view.id}`)
    && typeof view.tenant_id === "string" && !!view.tenant_id.trim()
    && typeof view.created_by === "string" && !!view.created_by.trim()
    && (!owner || (owner.id === view.id && owner.tenant_id === view.tenant_id && owner.created_by === view.created_by))
    && !!view.versions?.length && Array.isArray(view.uses) && Array.isArray(view.metrics_by_source);
}

export function useCommands<T extends RecordView>(api: ComplianceApi, resource: string, options: {
  onSaved?: (next: T) => void; onDenied?: () => void;
} = {}) {
  const create = resource === "/materials";
  const slot = slotFor<T>(api, resource);
  const conflictForm = useRef<HTMLFormElement>(null);
  const [attempt, setAttempt] = useState(slot.attempt);
  const [current, setCurrent] = useState<T>();
  const [error, setError] = useState("");
  const [restricted, setRestricted] = useState(false);
  const [notice, setNotice] = useState("");
  const [last, setLast] = useState("尚未查詢");
  const [reading, setReading] = useState(!create);
  const [read, setRead] = useState(() => create ? undefined : { lookup: false });
  const startRead = (lookup: boolean) => {
    setCurrent(undefined); setError(""); setNotice(""); setReading(true); setRead({ lookup });
  };
  const reload = () => startRead(false);
  const restrict = (failure: ComplianceError) => {
    slot.drafts?.clear();
    // A missing object hides the view but says nothing about pending keys.
    if (failure.status !== 404) {
      forgetAttempts(api);
      setAttempt(undefined);
    }
    setCurrent(undefined); setRestricted(true); setNotice(""); setError("");
    options.onDenied?.();
  };

  useLayoutEffect(() => {
    slot.notify = result => {
      setAttempt(slot.attempt);
      if (result && "denied" in result) restrict(result.denied);
      else if (result) {
        if (!create) setCurrent(result.saved);
        setNotice(result.message);
        options.onSaved?.(result.saved);
      } else if (slot.attempt?.kind === "changed") reload();
    };
    return () => { delete slot.notify; };
  });

  useEffect(() => {
    if (!read) return;
    const abort = new AbortController();
    const original = slot.attempt;
    const stale = () => abort.signal.aborted || original !== slot.attempt;
    const load = async () => {
      let accepted: AcceptedReceipt | undefined;
      if (read.lookup) {
        if (original?.kind !== "unknown" || !original.request) return;
        const { body, principal, verifyResult } = original.request;
        const proof = await api.lookupReceipt({
          operation: original.operation, key: original.key, version: original.version,
          materialId: original.owner?.id, body, principal,
        }, (result, actor) => validRecord(result, resource, original.owner) && verifyResult(result as T, actor), abort.signal);
        if (stale() || proof.kind !== "accepted") return;
        accepted = proof;
      }
      const path = accepted?.path ?? resource;
      const next = await api.get<T>(path, abort.signal);
      if (stale()) return;
      if (!validRecord(next, path, original?.owner)
          || (create && "id" in next && next.created_by !== original?.request?.principal?.actor)
          || (accepted && !await accepted.verifyCurrent(next))) throw new Error();
      if (stale()) return;
      observeVersion(api, path, next, accepted?.version);
      setRestricted(false);
      if (accepted) {
        delete slot.attempt;
        setAttempt(undefined);
        setNotice("原命令已確認提交。已重新讀取目前版本與操作權限。");
        options.onSaved?.(next);
      }
      if (!create) setCurrent(next);
    };
    load().catch((failure: unknown) => {
      if (stale()) return;
      if (denied(failure) && !(read.lookup && failure.status === 404)) restrict(failure);
      else setError(!read.lookup && failure instanceof ComplianceError ? failure.message : "無法取得原筆，請重新查詢。");
    }).finally(() => {
      if (!abort.signal.aborted) {
        setReading(false);
        if (original) setLast(new Date().toISOString());
      }
    });
    return () => abort.abort();
  }, [api, read, resource, slot]);

  const commands: Commands<T> = {
    api, slot, resource, current, attempt, conflictForm,
    begin: () => { setNotice(""); setLast("尚未查詢"); },
  };
  const panel = restricted ? <StatePanel kind="denied" reference="COMPLIANCE_ACCESS" /> : <>
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
    {reading && <StatePanel kind="loading" title="讀取原筆" />}
    {attempt?.kind === "pending" && <p role="status">處理中…請勿重複送出。</p>}
    {!reading && attempt?.kind === "unknown" && <StatePanel kind="unknown"
      request={`${attempt.subject} · ${attempt.label} · ${attempt.version ? "版本 " + attempt.version : "新增"} · ${attempt.key}`}
      sent={attempt.sent} owner="目前登入者" last={last}
      guidance={`尚未完成原鍵收據與目前權限核對。${attempt.reference ?? ""}`}
      query={() => startRead(true)} />}
    {attempt?.kind === "changed" && !reading && (
      current && current.version > (attempt.version ?? 0)
        ? <Conflict attempt={attempt} current={current} conflictForm={conflictForm} finish={() => { delete slot.attempt; setAttempt(undefined); }} />
        : <p role="alert">版本衝突，尚未取得新版。<button type="button" onClick={reload}>查詢原筆</button></p>
    )}
  </>;
  return { current: restricted ? undefined : current, commands, panel, reload };
}

function Conflict<T extends RecordView>({ attempt, current, conflictForm, finish }: {
  attempt: Attempt<T>; current: T; conflictForm: Commands<T>["conflictForm"]; finish: () => void;
}) {
  const valid = attempt.reapply?.allowed(current);
  return <StatePanel kind="changed" viewed={String(attempt.version)} current={String(current.version)}
    differences={<>
      <p>{attempt.subject} · {attempt.label} · {attempt.reference}</p>
      <p>原版：{attempt.viewed}</p><p>新版：{attempt.describe(current)}</p>
      <p>請重新確認決定及證據。{!valid && "此版本無可沿用的輸入。"}</p>
      <button type="button" onClick={finish}>捨棄原輸入，查看新版</button>
    </>}
    reapplyValid={!valid ? undefined : () => {
      const form = conflictForm.current;
      if (!form) return;
      for (const [name, text] of Object.entries(attempt.edits)) {
        const input = form.elements.namedItem(name);
        if (input instanceof HTMLTextAreaElement || input instanceof HTMLInputElement) input.value = text;
      }
      form.closest("details")?.setAttribute("open", "");
      finish();
    }} />;
}

export function ActionForm<T extends RecordView>({ commands, prepare, complete, children, draft, ...intent }: Intent<T> & {
  commands: Commands<T>; prepare: (data: FormData) => Promise<Prepared<T>>;
  complete: string; children?: ReactNode;
  draft?: { action: string; row: Material["versions"][number] };
}) {
  const { api, slot, current, attempt } = commands;
  const [error, setError] = useState("");
  const formRef = useRef<HTMLFormElement>(null);
  const mounted = useRef(false);
  useLayoutEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  // MaterialDetail remounts per aggregate/version. A fresh authorized GET
  // has already pruned stale drafts before these controls can be mounted.
  useLayoutEffect(() => {
    const form = formRef.current;
    if (!form || !draft || !current || !("id" in current) || !intent.reapply) return;
    const { action, row } = draft;
    const names = intent.reapply.fields;
    const drafts = slot.drafts ??= new Map<string, MaterialDraft>();
    const editors = slot.editors ??= new Set();
    const saved = drafts.get(action);
    if (saved && !slot.attempt) {
      for (const [name, text] of Object.entries(saved.fields)) {
        const input = form.elements.namedItem(name);
        if (input instanceof HTMLTextAreaElement || input instanceof HTMLInputElement) input.value = text;
      }
    }
    const read = () => {
      let dirty = false;
      const fields: DraftFields = {};
      for (const input of Array.from(form.elements)) {
        if (input instanceof HTMLSelectElement) {
          const initial = Array.from(input.options).find(option => option.defaultSelected) ?? input.options[0];
          if (input.value !== initial?.value) dirty = true;
        } else if ((input instanceof HTMLTextAreaElement || input instanceof HTMLInputElement)
            && input.value !== input.defaultValue) {
          dirty = true;
          if (names.includes(input.name)) fields[input.name] = input.value;
        }
      }
      return { dirty, save: () => {
        if (!Object.keys(fields).length) drafts.delete(action);
        else drafts.set(action, { fields, version: current.version, principal: api.principal,
          tenant: current.tenant_id, creator: current.created_by, revision: row.revision, digest: row.revision_sha256 });
      } };
    };
    editors.add(read);
    return () => { editors.delete(read); };
  }, [api, slot, current]);
  const run = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (slot.attempt || !mounted.current) return;
    const data = new FormData(event.currentTarget);
    const original: Attempt<T> = {
      ...intent, kind: "pending", key: idempotencyKey("uc18"), version: current?.version,
      sent: "", viewed: current ? intent.describe(current) : "新增",
      owner: current && "id" in current
        ? { id: current.id, tenant_id: current.tenant_id, created_by: current.created_by } : undefined,
      edits: Object.fromEntries((intent.reapply?.fields ?? []).map(name => [name, value(data, name)])),
    };
    setError("");
    if (draft) slot.drafts?.delete(draft.action);
    commands.begin();
    slot.attempt = original;
    slot.notify?.();
    try {
      const prepared = await prepare(data);
      // Navigation or identity change during upload must not start a command.
      if (slot.attempt !== original) return;
      if (!mounted.current) {
        delete slot.attempt;
        slot.notify?.();
        return;
      }
      const body = JSON.stringify(prepared.body);
      original.sent = new Date().toISOString();
      original.request = { body, principal: api.principal, verifyResult: prepared.verifyResult };
      const saved = await api.post<T>(intent.path, body, original.key, original.version);
      if (slot.attempt !== original) return;
      if (!validRecord(saved, commands.resource, original.owner) || saved.version !== (original.version ?? 0) + 1
          || !prepared.verifyResult(saved, original.request.principal?.actor)) throw new Error();
      observeVersion(api, commands.resource, saved);
      delete slot.attempt;
      slot.notify?.({ saved, message: complete });
    } catch (failure) {
      if (slot.attempt !== original) return;
      const http = failure instanceof ComplianceError ? failure : undefined;
      if (denied(failure)) {
        delete slot.attempt;
        slot.notify?.({ denied: failure });
      } else if (original.request && (!http || http.status === 412 || http.status === 408 || http.status < 400 || http.status >= 500)) {
        slot.attempt = { ...original, kind: http?.status === 412 ? "changed" : "unknown", reference: http?.reference };
        slot.notify?.();
      } else {
        delete slot.attempt;
        slot.notify?.();
        setError(http?.message ?? "證據上傳未完成，尚未送出命令。");
      }
    }
  };
  const compared = attempt?.kind === "changed" && attempt.path === intent.path && attempt.subject === intent.subject;
  return <form onSubmit={run} className="compliance-form" ref={form => {
    formRef.current = form;
    if (compared) commands.conflictForm.current = form;
  }}>
    <fieldset disabled={!!attempt}>{children}<button type="submit" disabled={!!attempt}>{intent.label}</button></fieldset>
    {error && <p role="alert">{error}</p>}
  </form>;
}

export function sameEvidence(left: Evidence, right: Evidence) {
  return left.asset_id === right.asset_id && left.sha256 === right.sha256 && left.label === right.label;
}

export function value(data: FormData, key: string): string {
  return String(data.get(key) ?? "").trim();
}
export function Text({ name, label, initial, maxLength = 160 }: { name: string; label: string; initial?: string; maxLength?: number }) {
  return <label>{label}<input name={name} required maxLength={maxLength} defaultValue={initial} /></label>;
}
export function Notes({ name, label, initial, maxLength = 2000, required = true }: {
  name: string; label: string; initial?: string; maxLength?: number; required?: boolean;
}) {
  return <label>{label}<textarea name={name} required={required} maxLength={maxLength} defaultValue={initial} rows={3} /></label>;
}
export function Choices({ name, label, options, initial }: {
  name: string; label: string; options: Record<string, string>; initial?: string;
}) {
  return <label>{label}<select name={name} defaultValue={initial}>
    {Object.entries(options).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
  </select></label>;
}
export function Asset({ evidence }: { evidence: Evidence }) {
  return <>{evidence.label}（<code>{evidence.asset_id}</code>，SHA-256 <code>{evidence.sha256}</code>）</>;
}
export function DecisionRecord({ decision }: { decision: Decision }) {
  const labels = { approve: "核准", return: "退修", withdraw: "撤回" };
  return <p>{labels[decision.decision]} · {decision.at} · {decision.actor_id}<br />
    {decision.reason}<br /><Asset evidence={decision.evidence} /></p>;
}
