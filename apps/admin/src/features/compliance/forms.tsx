import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode, type RefObject } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import { ComplianceApi, ComplianceError, denied, type Decision, type Evidence, type Material, type PolicyBoard } from "./api";

type RecordView = Material | PolicyBoard;
type Prepared<T> = { body: object; matches: (current: T) => boolean };
type Intent<T> = {
  label: string;
  path: string;
  subject: string;
  describe: (current: T) => string;
  // Only editable text can be restored. Decisions and attachments must be supplied again.
  reapply?: { fields: string[]; allowed: (current: T) => boolean };
};
type Attempt<T> = Intent<T> & {
  key: string; sent: string; version?: number; viewed: string;
  kind: "pending" | "unknown" | "changed";
  request?: { body: string; matches: (current: T) => boolean };
  edits: Record<string, string>;
  reference?: string;
  owner?: Pick<Material, "id" | "tenant_id" | "created_by">;
};
type Result<T> = { saved: T; message: string } | { denied: true };

// One mounted reader per aggregate. The slot survives tab, row and version
// changes. A completion can notify only the current reader of this same slot.
type Slot<T> = { attempt?: Attempt<T>; notify?: (result?: Result<T>) => void };
// App memoizes authorizedFetch for one signed-in identity. Credential strings
// never become command keys or browser storage entries.
const sessions = new WeakMap<typeof fetch, Map<string, Slot<unknown>>>();
function slotFor<T>(api: ComplianceApi, resource: string): Slot<T> {
  let slots = sessions.get(api.fetcher);
  if (!slots) sessions.set(api.fetcher, slots = new Map());
  if (!slots.has(resource)) slots.set(resource, {});
  return slots.get(resource) as Slot<T>;
}

export type Commands<T> = {
  slot: Slot<T>; api: ComplianceApi; current?: T; attempt?: Attempt<T>;
  begin: () => void;
  conflictForm: RefObject<HTMLFormElement | null>;
};

function validRecord(view: RecordView, path: string, owner?: Attempt<RecordView>["owner"]) {
  if (!Number.isSafeInteger(view.version) || view.version < 1 || !Array.isArray(view.allowed_actions)) return false;
  if (path === "/policies") return "lines" in view && Array.isArray(view.lines) && Array.isArray(view.service_gates?.items);
  return "id" in view && !!view.id && (path === "/materials" || path === `/materials/${view.id}`)
    && (!owner || (owner.id === view.id && owner.tenant_id === view.tenant_id && owner.created_by === view.created_by))
    && !!view.versions?.length && Array.isArray(view.uses) && Array.isArray(view.metrics_by_source);
}

export function useCommands<T extends RecordView>(api: ComplianceApi, resource: string, options: {
  onSaved?: (next: T) => void; onDenied?: () => void; createLookup?: string;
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
  const [tick, setTick] = useState(0);
  const [lookup, setLookup] = useState<string>();
  const reload = () => {
    setLookup(options.createLookup);
    setCurrent(undefined); setError(""); setNotice(""); setReading(true); setTick(n => n + 1);
  };
  const restrict = () => {
    setCurrent(undefined); setRestricted(true); setNotice(""); setError("");
    options.onDenied?.();
  };

  useLayoutEffect(() => {
    slot.notify = result => {
      setAttempt(slot.attempt);
      if (result && "denied" in result) restrict();
      else if (result) {
        if (!create) setCurrent(result.saved);
        setNotice(result.message);
        options.onSaved?.(result.saved);
      } else if (slot.attempt?.kind === "changed") reload();
    };
    return () => { delete slot.notify; };
  });

  useEffect(() => {
    if (create && !tick) return;
    const abort = new AbortController();
    const path = create ? lookup : resource;
    if (!path) {
      setReading(false);
      setError("請先從素材清單選擇要核對的原筆。");
      return;
    }
    const original = slot.attempt;
    api.get<T>(path, abort.signal).then(next => {
      if (abort.signal.aborted || original !== slot.attempt) return;
      if (!validRecord(next, path, original?.owner)) throw new Error();
      setRestricted(false);
      if (original?.kind === "unknown" && next.version > (original.version ?? 0) && original.request?.matches(next)) {
        delete slot.attempt;
        setAttempt(undefined);
        setNotice("已查到相符的原筆紀錄，請核對版本與證據。");
        options.onSaved?.(next);
      }
      if (!create) setCurrent(next);
    }).catch((failure: unknown) => {
      if (abort.signal.aborted || original !== slot.attempt) return;
      if (denied(failure)) restrict();
      else setError(failure instanceof ComplianceError ? failure.message : "無法取得原筆，請重新查詢。");
    }).finally(() => {
      if (!abort.signal.aborted) {
        setReading(false);
        if (original) setLast(new Date().toISOString());
      }
    });
    return () => abort.abort();
  }, [api, resource, tick, lookup]);

  const commands: Commands<T> = { api, slot, current, attempt, conflictForm, begin: () => { setNotice(""); setLast("尚未查詢"); } };
  const panel = restricted ? <StatePanel kind="denied" reference="COMPLIANCE_ACCESS" /> : <>
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
    {reading && <StatePanel kind="loading" title="讀取原筆" />}
    {attempt?.kind === "pending" && <p role="status">處理中…請勿重複送出。</p>}
    {!reading && attempt?.kind === "unknown" && <StatePanel kind="unknown"
      request={`${attempt.subject} · ${attempt.label} · ${attempt.version ? "版本 " + attempt.version : "新增"} · ${attempt.key}`}
      sent={attempt.sent} owner="目前登入者" last={last}
      guidance={`尚無可核對的回執。${create ? "請重新載入清單，選擇原素材後查詢。" : ""}${attempt.reference ?? ""}`}
      query={reload} />}
    {attempt?.kind === "changed" && !reading && (
      current && current.version > (attempt.version ?? 0)
        ? <Conflict attempt={attempt} current={current} conflictForm={conflictForm} finish={() => { delete slot.attempt; setAttempt(undefined); }} />
        : <p role="alert">版本衝突，尚未取得新版。<button type="button" onClick={reload}>查詢原筆</button></p>
    )}
  </>;
  return { current, commands, panel, reload };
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

export function ActionForm<T extends RecordView>({ commands, prepare, complete, children, ...intent }: Intent<T> & {
  commands: Commands<T>; prepare: (data: FormData) => Promise<Prepared<T>>;
  complete: string; children?: ReactNode;
}) {
  const { api, slot, current, attempt } = commands;
  const [error, setError] = useState("");
  const mounted = useRef(false);
  useLayoutEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const run = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (slot.attempt || !mounted.current) return;
    const data = new FormData(event.currentTarget);
    const original: Attempt<T> = {
      ...intent, kind: "pending", key: idempotencyKey("uc18"), version: current?.version,
      sent: new Date().toISOString(), viewed: current ? intent.describe(current) : "新增",
      owner: current && "id" in current
        ? { id: current.id, tenant_id: current.tenant_id, created_by: current.created_by } : undefined,
      edits: Object.fromEntries((intent.reapply?.fields ?? []).map(name => [name, value(data, name)])),
    };
    setError("");
    commands.begin();
    slot.attempt = original;
    slot.notify?.();
    try {
      const prepared = await prepare(data);
      // Navigation or identity change during upload must not start a command.
      if (!mounted.current) {
        delete slot.attempt;
        slot.notify?.();
        return;
      }
      const body = JSON.stringify(prepared.body);
      original.request = { body, matches: prepared.matches };
      const saved = await api.post<T>(intent.path, body, original.key, original.version);
      const resource = current && "id" in current ? `/materials/${current.id}` : current ? "/policies" : "/materials";
      if (!validRecord(saved, resource, original.owner) || saved.version !== (original.version ?? 0) + 1
          || !prepared.matches(saved)) throw new Error();
      delete slot.attempt;
      slot.notify?.({ saved, message: complete });
    } catch (failure) {
      const http = failure instanceof ComplianceError ? failure : undefined;
      if (denied(failure)) {
        delete slot.attempt;
        slot.notify?.({ denied: true });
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
  return <form onSubmit={run} className="compliance-form" ref={compared ? commands.conflictForm : undefined}>
    <fieldset disabled={!!attempt}>{children}<button type="submit">{intent.label}</button></fieldset>
    {error && <p role="alert">{error}</p>}
  </form>;
}

export function sameEvidence(left: Evidence, right: Evidence) {
  return left.asset_id === right.asset_id && left.sha256 === right.sha256;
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
