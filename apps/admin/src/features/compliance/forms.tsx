import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode, type RefObject } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import { ComplianceApi, ComplianceError, denied, type AcceptedReceipt, findingCategories, type Decision, type Evidence, type Filing, type Material, type Metrics, type Operation, type PolicyLine, type RecordView, type UsageReview } from "./api";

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
  editor: symbol; key: string; sent: string; version?: number; viewed: string;
  kind: "pending" | "unknown" | "changed";
  request?: { body: string; principal: ComplianceApi["principal"]; verifyResult: Prepared<T>["verifyResult"] };
  edits: Record<string, string>;
  releasedWithoutSave?: boolean;
  reference?: string;
  owner?: MaterialOwner;
};
type Result<T> = { saved: T; message: string } | { denied: ComplianceError };

// One mounted reader per aggregate. The slot survives tab, row and version
// changes. A completion can notify only the current reader of this same slot.
type DraftFields = Record<string, string>;
type DraftTarget =
  | { action: string; row: Material["versions"][number] }
  | { usage: string; row?: undefined }
  | { policy: Pick<PolicyLine, "service_scope" | "document">; actorId?: string; row?: PolicyLine["versions"][number] };
type Editor = () => { dirty: boolean; save: () => void };

// Compute from the newly authorized form, never retain a row or permission callback.
function draftKey(view: RecordView, target: DraftTarget, operation: Operation, principal: ComplianceApi["principal"]) {
  const row = target.row;
  const version = [view.version, row?.revision, row?.revision_sha256, row?.created_by, row?.state];
  if ("policy" in target) {
    const { service_scope, document } = target.policy;
    if (!principal || principal.actor !== target.actorId) return;
    return JSON.stringify([principal.tenant, principal.actor, service_scope, document, operation, ...version]);
  }
  if ("usage" in target) {
    return "material_id" in view && principal
      ? JSON.stringify([principal.actor, principal.tenant, view.material_id, operation, target.usage, view.version]) : undefined;
  }
  if ("id" in view) return JSON.stringify([principal?.actor, view.tenant_id, view.id, view.created_by, target.action, ...version]);
}
type Slot<T> = {
  highestVersion: number; attempt?: Attempt<T>; notify?: (result?: Result<T>) => void;
  drafts?: Map<string, DraftFields>;
  editors?: Map<Editor, string | undefined>;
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
  return leaveEditors([slotFor<Material>(api, `/materials/${id}`), slotFor<UsageReview>(api, reviewPath(id))], "此素材");
}

export const reviewPath = (id: string) => `/materials/${id}/usage-review`;

export function leaveEditors(slots: Array<{ editors?: Map<Editor, string | undefined> }>, subject: string) {
  const editors = slots.flatMap(slot => Array.from(slot.editors ?? []));
  const edits = editors.map(([read]) => read());
  if (edits.some(edit => edit.dirty)) {
    const notice = editors.some(([, key]) => key === undefined)
      ? "無法核對登入身分，離開後須重新填寫。"
      : "同版文字將暫存，選項與證據須重新填寫。";
    if (!window.confirm(`有尚未送出的變更，確定離開${subject}？${notice}`)) return false;
  }
  edits.forEach(edit => edit.save());
  return true;
}

// Only validated current views advance the public version. CREATE shares the
// resolved material's slot with its detail reader, even across remounts.
function observeVersion(api: ComplianceApi, path: string, view: RecordView, acceptedVersion = 0) {
  const resource = path === "/materials" && "id" in view ? `/materials/${view.id}` : path;
  const target = slotFor(api, resource);
  if (view.version < Math.max(acceptedVersion, target.highestVersion)) throw new Error();
  if (view.version > target.highestVersion) target.drafts?.clear();
  target.highestVersion = view.version;
}

export type Commands<T> = {
  slot: Slot<T>; api: ComplianceApi; resource: string; current?: T; attempt?: Attempt<T>;
  begin: () => void;
  conflictForm: RefObject<HTMLFormElement | null>;
};

// HTTP projections are untrusted even on 2xx. Check the fields consumed by
// the renderers without enumerating business states or granted actions.
const objectRow = (value: unknown) => !!value && typeof value === "object" && !Array.isArray(value);
const textField = (value: unknown) => typeof value === "string";
const optionalText = (value: unknown) => value == null || textField(value);
const labelKey = (value: string) => textField(value) && !Object.hasOwn(Object.prototype, value);
const validEvidence = (asset: Evidence) => objectRow(asset)
  && [asset.asset_id, asset.sha256, asset.label].every(textField);
const validDecision = (record: Decision) => objectRow(record) && labelKey(record.decision)
  && textField(record.actor_id) && textField(record.reason) && optionalText(record.at) && validEvidence(record.evidence)
  && (record.findings === undefined || (Array.isArray(record.findings) && record.findings.every(item => objectRow(item)
    && labelKey(item.category) && [item.location, item.comment].every(textField)
    && (item.claim_index === null || Number.isSafeInteger(item.claim_index)))))
  && (record.filing === undefined || (objectRow(record.filing) && [record.filing.requirement, record.filing.basis].every(textField)));
const validRevision = (row: PolicyLine["versions"][number] | Material["versions"][number]) =>
  objectRow(row) && Number.isSafeInteger(row.revision) && textField(row.revision_sha256)
  && labelKey(row.state) && textField(row.created_by) && labelKey(row.service_scope)
  && optionalText(row.created_at) && optionalText(row.effective_at);

function validPolicyLine(line: PolicyLine) {
  if (!objectRow(line) || !labelKey(line.service_scope) || !labelKey(line.document) || !textField(line.company_status)
      || !optionalText(line.baseline_source) || !optionalText(line.gap)
      || (line.responsible_role !== undefined && !labelKey(line.responsible_role))) return false;
  // DocumentLine already renders an isolated retry alert for a null history.
  return line.versions === null || (Array.isArray(line.versions) && line.versions.every(row =>
    validRevision(row) && labelKey(row.document) && textField(row.change_summary)
    && [row.applicability, row.system_impact, row.filing_note].every(optionalText)
    && validEvidence(row.document_evidence) && (row.training_evidence === null || validEvidence(row.training_evidence))
    && (row.filing_receipt === null || validEvidence(row.filing_receipt))
    && (row.decision === null || validDecision(row.decision))
    && [row.change_source, row.transition, row.activation].every(item => item === undefined || objectRow(item))
    && [row.impacts, row.supplements].every(list => list === undefined || (Array.isArray(list) && list.every(objectRow)))
    && (!row.activation || validEvidence(row.activation.evidence))
    && (row.supplements ?? []).every(item => [item.training_evidence, item.filing_receipt]
      .every(asset => asset === null || validEvidence(asset)))));
}

function validUse(use: Material["uses"][number]) {
  return objectRow(use) && [use.id, use.placement_ref, use.revision_sha256, use.source_ref].every(textField)
    && optionalText(use.used_at) && [use.purpose, use.audience, use.channel].every(labelKey)
    && [use.revision, use.cost_twd_cents, use.opportunities, use.conversions].every(Number.isSafeInteger)
    && validEvidence(use.evidence) && validEvidence(use.approval_evidence)
    && Array.isArray(use.policy_versions) && use.policy_versions.every(ref => objectRow(ref)
      && labelKey(ref.document) && Number.isSafeInteger(ref.revision) && textField(ref.revision_sha256))
    && (use.activity === undefined || (objectRow(use.activity) && Array.isArray(use.activity.speakers)
      && use.activity.speakers.every(objectRow) && Array.isArray(use.activity.consent_refs)));
}

const validMetrics = (list: Metrics[]) => Array.isArray(list) && list.every(metrics => objectRow(metrics)
  && [metrics.source_ref, metrics.first_used_at, metrics.last_used_at].every(textField)
  && [metrics.uses, metrics.cost_twd_cents, metrics.opportunities, metrics.conversions].every(Number.isFinite)
  && [metrics.conversion_rate_bps, metrics.cost_per_conversion_twd_cents].every(n => n === null || Number.isFinite(n)));

const validFiling = (filing: Filing) => objectRow(filing) && labelKey(filing.status)
  && Array.isArray(filing.history) && filing.history.every(item => objectRow(item)
    && [item.requirement, item.basis, item.actor_id, item.at].every(textField)
    && (item.receipt === null || validEvidence(item.receipt)));

// An incomplete review must not read as "nothing live" or "everything stopped".
function validReview(view: UsageReview, path: string) {
  const observed = (list: UsageReview["deviations"][number]["observations"]) => Array.isArray(list) && list.every(item =>
    objectRow(item) && [item.channel, item.placement_ref, item.content, item.content_sha256, item.observed_at].every(textField)
    && Array.isArray(item.differences) && item.differences.every(labelKey));
  return textField(view.material_id) && path === reviewPath(view.material_id) && typeof view.new_use_blocked === "boolean"
    && view.allowed_actions.every(item => objectRow(item) && [item.action, item.subject_id].every(textField)
      && (item.target_id === null || textField(item.target_id)))
    && objectRow(view.policy_status) && validMetrics(view.matched_metrics_by_source)
    && Array.isArray(view.uses) && view.uses.every(use => validUse(use) && labelKey(use.content_status) && validFiling(use.filing)
      && (use.expense === undefined || (objectRow(use.expense) && !!use.activity && textField(use.expense.voucher_id)
        && !!use.expense.voucher_id.trim() && Number.isSafeInteger(use.expense.allocation_version) && use.expense.allocation_version > 0
        && Number.isSafeInteger(use.expense.amount_twd_cents) && use.expense.amount_twd_cents >= 0))
      && Array.isArray(use.checks) && use.checks.every(objectRow)
      && (use.match === null || (objectRow(use.match) && observed(use.match.observations)))
      && (use.confirmation === null || (objectRow(use.confirmation) && validEvidence(use.confirmation.evidence))))
    && Array.isArray(view.deviations) && view.deviations.every(item => objectRow(item) && textField(item.id) && textField(item.opened_at)
      && ["deviation", "withdrawal"].includes(item.kind) && ["open", "closed"].includes(item.state)
      && objectRow(item.approval) && (item.use === null || validUse(item.use)) && observed(item.observations) && validFiling(item.filing)
      && (item.withdrawal === null || validDecision(item.withdrawal))
      && (item.escalation === null || (objectRow(item.escalation)
        && [item.escalation.id, item.escalation.at, item.escalation.actor_id, item.escalation.reason].every(textField)
        && (item.escalation.incident_ref === null || textField(item.escalation.incident_ref))))
      && (item.closure === null || (objectRow(item.closure) && validEvidence(item.closure.evidence)))
      && Array.isArray(item.targets) && item.targets.every(validTarget));
}

function validTarget(target: UsageReview["deviations"][number]["targets"][number]) {
  if (!objectRow(target) || ![target.id, target.channel, target.placement_ref, target.last_observed_at].every(textField)
      || !Array.isArray(target.differences) || !target.differences.every(labelKey)) return false;
  const { takedown, status } = target;
  if (takedown === null) return status === "pending";
  return objectRow(takedown) && [takedown.request_id, takedown.requested_by, takedown.requested_at, takedown.reason].every(textField)
    && Array.isArray(takedown.lookups) && takedown.lookups.every(item => objectRow(item) && textField(item.at))
    && (takedown.receipt === null ? status === "unknown" : status === "stopped" && objectRow(takedown.receipt)
      && [takedown.receipt.reference, takedown.receipt.stopped_at].every(textField)
      && (takedown.receipt.evidence === undefined || validEvidence(takedown.receipt.evidence)));
}

function validRecord(view: RecordView, path: string, owner?: MaterialOwner) {
  if (!objectRow(view) || !Number.isSafeInteger(view.version) || view.version < 1
      || !Array.isArray(view.allowed_actions)) return false;
  if ("material_id" in view || path.endsWith("/usage-review")) return "material_id" in view && validReview(view, path);
  if (!view.allowed_actions.every(textField)) return false;
  if (path === "/policies") {
    return "lines" in view && Array.isArray(view.lines) && view.lines.every(validPolicyLine)
      && (view.owned_documents === undefined || (Array.isArray(view.owned_documents) && view.owned_documents.every(labelKey)))
      && (view.open_items === undefined || (Array.isArray(view.open_items) && view.open_items.every(item =>
        objectRow(item) && [item.service_scope, item.document, item.code, item.responsible_role].every(labelKey)
        && Number.isSafeInteger(item.revision) && item.revision > 0)))
      && objectRow(view.service_gates) && Array.isArray(view.service_gates.items)
      && view.service_gates.items.every(gate => objectRow(gate) && labelKey(gate.service_scope)
        && textField(gate.company_status) && [gate.customer_display_allowed, gate.service_activation_allowed]
          .every(flag => flag === undefined || typeof flag === "boolean"));
  }
  return "id" in view && textField(view.id) && !!view.id.trim() && (path === "/materials" || path === `/materials/${view.id}`)
    && textField(view.tenant_id) && !!view.tenant_id.trim()
    && textField(view.created_by) && !!view.created_by.trim()
    && (!owner || (owner.id === view.id && owner.tenant_id === view.tenant_id && owner.created_by === view.created_by))
    && (view.effective_revision === null || Number.isSafeInteger(view.effective_revision))
    && Array.isArray(view.versions) && view.versions.length > 0 && view.versions.every(row =>
      validRevision(row) && [row.title, row.source_ref, row.content].every(textField)
      && [row.purpose, row.audience, row.channel].every(labelKey) && optionalText(row.submitted_at)
      && validEvidence(row.content_evidence) && Array.isArray(row.decisions) && row.decisions.every(validDecision))
    && Array.isArray(view.uses) && view.uses.every(validUse)
    && view.versions.every(row => row.claims === undefined || (Array.isArray(row.claims) && row.claims.every(claim =>
      objectRow(claim) && textField(claim.text) && labelKey(claim.kind))))
    && (view.claim_gaps === undefined || (Array.isArray(view.claim_gaps) && view.claim_gaps.every(objectRow)))
    && validMetrics(view.metrics_by_source);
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
  const materialId = /^\/materials\/([^/]+)/.exec(resource)?.[1];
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

  // Child layout effects register only forms rendered for the current permissions.
  // Prune revoked actions even if a later GET restores them at the same version.
  useLayoutEffect(() => {
    if (!current || !slot.drafts) return;
    const visible = new Set(slot.editors?.values());
    for (const key of slot.drafts.keys()) if (!visible.has(key)) slot.drafts.delete(key);
  }, [slot, current]);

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
    const stale = () => {
      if (abort.signal.aborted) return true;
      if (original === slot.attempt) return false;
      // A policy reload unmounts the uploading editor. Its cancellation or
      // definite rejection can release the lock before this GET completes.
      if (resource !== "/policies" || read.lookup || original?.kind !== "pending") return true;
      if (!slot.attempt) return !original.releasedWithoutSave;
      return slot.attempt.key !== original.key || slot.attempt.kind !== "unknown";
    };
    const load = async () => {
      let accepted: AcceptedReceipt | undefined;
      if (read.lookup) {
        if (original?.kind !== "unknown" || !original.request) return;
        const { body, principal, verifyResult } = original.request;
        const proof = await api.lookupReceipt({
          operation: original.operation, key: original.key, version: original.version,
          materialId: original.owner?.id ?? materialId, body, principal,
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
  return { current: restricted ? undefined : current, commands, panel, reload, failed: !!error || restricted };
}

function applyFields(form: HTMLFormElement, fields: DraftFields) {
  for (const [name, text] of Object.entries(fields)) {
    const input = form.elements.namedItem(name);
    if (input instanceof HTMLTextAreaElement || input instanceof HTMLInputElement) input.value = text;
  }
}

function readDraft(form: HTMLFormElement, names: string[]) {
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
  return { dirty, fields };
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
      applyFields(form, attempt.edits);
      form.closest("details")?.setAttribute("open", "");
      finish();
    }} />;
}

export function ActionForm<T extends RecordView>({ commands, prepare, complete, children, draft, ...intent }: Intent<T> & {
  commands: Commands<T>; prepare: (data: FormData) => Promise<Prepared<T>>;
  complete: string | ((saved: T) => string); children?: ReactNode;
  draft?: DraftTarget;
}) {
  const { api, slot, current, attempt } = commands;
  const [error, setError] = useState("");
  const formRef = useRef<HTMLFormElement>(null);
  const mounted = useRef(false);
  useLayoutEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const [editor] = useState(() => Symbol());
  const key = draft && current && draftKey(current, draft, intent.operation, api.principal);
  useLayoutEffect(() => {
    const form = formRef.current;
    if (!form || !draft || !current || !intent.reapply) return;
    const names = intent.reapply.fields;
    const drafts = slot.drafts ??= new Map<string, DraftFields>();
    const editors = slot.editors ??= new Map<Editor, string | undefined>();
    const saved = key && drafts.get(key);
    // Submission removes its own draft. Sibling forms can still restore their
    // authorized text while the aggregate command lock keeps them disabled.
    if (saved) applyFields(form, saved);
    const read = () => {
      if (slot.attempt?.editor === editor) return { dirty: false, save: () => {} };
      const { dirty, fields } = readDraft(form, names);
      return { dirty, save: () => {
        if (!key) return;
        if (Object.keys(fields).length) drafts.set(key, fields);
        else drafts.delete(key);
      } };
    };
    editors.set(read, key);
    return () => { editors.delete(read); };
  }, [editor, key, slot, current]);
  const run = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (slot.attempt || !mounted.current) return;
    const data = new FormData(event.currentTarget);
    const original: Attempt<T> = {
      ...intent, editor, kind: "pending", key: idempotencyKey("uc18"), version: current?.version,
      sent: "", viewed: current ? intent.describe(current) : "新增",
      owner: current && "id" in current
        ? { id: current.id, tenant_id: current.tenant_id, created_by: current.created_by } : undefined,
      edits: Object.fromEntries((intent.reapply?.fields ?? []).map(name => [name, value(data, name)])),
    };
    setError("");
    if (key) slot.drafts?.delete(key);
    commands.begin();
    slot.attempt = original;
    slot.notify?.();
    try {
      const prepared = await prepare(data);
      // Navigation or identity change during upload must not start a command.
      if (slot.attempt !== original) return;
      if (!mounted.current) {
        original.releasedWithoutSave = true;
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
      slot.notify?.({ saved, message: typeof complete === "string" ? complete : complete(saved) });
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
        original.releasedWithoutSave = true;
        delete slot.attempt;
        slot.notify?.();
        setError(http?.message ?? (failure instanceof Incomplete ? failure.message : "證據上傳未完成，尚未送出命令。"));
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
export class Incomplete extends Error {
  constructor(message: string) { super(`${message}。尚未送出，已填內容仍保留。`); }
}
// Fields that only mean something together. A half-filled group must not be sent as if it were empty.
export function together(message: string, ...fields: Array<string | undefined>) {
  if (fields.every(Boolean)) return true;
  if (fields.some(Boolean)) throw new Incomplete(message);
  return false;
}
export function Text({ name, label, initial, maxLength = 160, required = true }: {
  name: string; label: string; initial?: string; maxLength?: number; required?: boolean;
}) {
  return <label>{label}<input name={name} required={required} maxLength={maxLength} defaultValue={initial} /></label>;
}
export function When({ name, label, initial, required = false }: { name: string; label: string; initial?: string; required?: boolean }) {
  return <label>{label}（臺北時間）<input name={name} type="datetime-local" step="1" required={required}
    defaultValue={initial && taipei(initial)} /></label>;
}
// Written the way the field itself normalizes it, or an untouched form would look edited.
const taipei = (at: string) => new Date(Date.parse(at) + 8 * 3_600_000).toISOString().slice(0, 19).replace(/:00$/, "");
// The field has no zone of its own. Every date on these pages is Taipei time, whatever the browser's zone is.
export function moment(data: FormData, key: string) {
  const text = value(data, key);
  return text ? new Date(`${text.length === 16 ? text + ":00" : text}+08:00`).toISOString() : undefined;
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
    {decision.reason}<br /><Asset evidence={decision.evidence} />
    {decision.findings?.map((item, index) => <span key={index}><br />
      {item.claim_index === null ? "" : `宣稱 ${item.claim_index + 1} · `}{item.location} · {findingCategories[item.category]} · {item.comment}</span>)}
    {decision.filing && <><br />送件／備查判斷：{decision.filing.requirement === "required" ? "需要" : "不需要"} · {decision.filing.basis}</>}
  </p>;
}
