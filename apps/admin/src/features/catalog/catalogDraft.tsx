import { useContext, useLayoutEffect, useRef, useState } from "react";
import { Drafts } from "../../shell/drafts";
import { existingServiceLabels, newSubscriptionLabels, riskLabels } from "./modelStatus";
import type { CatalogListRow, PortfolioCatalogRecord, ReviewAction } from "./types";

export type DraftAction = ReviewAction | "description" | "risk" | "resume";
type Values = Record<string, string>;
const labels: Values = {
  version: "說明版本名稱", risk_disclosure_version: "風險揭露版本", text: "對客說明", reason_code: "原因代碼",
  note: "說明", new_subscriptions: "新訂閱處理", existing_services: "既有訂閱處理", follow_up_owner: "後續處理責任人",
  contract_basis_ref: "契約依據引用", notification_plan_ref: "通知方案引用", evidence_ref: "恢復核定佐證",
  source_recovery_evidence_ref: "來源恢復佐證", source_freshness_valid_until: "資料有效期限（台北時間）",
  data_freshness: "資料新鮮度核定依據", display_rights: "展示權利核定依據",
};

// Only editable inputs. Never retain a preview, emergency confirmation, approval,
// resume scope or per-service decisions, even when reopening the very same row.
function reusable(action: DraftAction, name: string) {
  if (name === "reason_code" || name === "note") return true;
  if (action === "description") return ["version", "risk_disclosure_version", "text"].includes(name);
  if (action === "resume") return ["evidence_ref", "source_recovery_evidence_ref", "source_freshness_valid_until",
    "data_freshness", "display_rights"].includes(name);
  if (action === "pause" && ["new_subscriptions", "existing_services", "follow_up_owner"].includes(name)) return true;
  return (action === "pause" || action === "compliance_approved") && ["contract_basis_ref", "notification_plan_ref"].includes(name);
}

function base(row: PortfolioCatalogRecord) {
  return {
    id: row.id, version: row.version, snapshot: row.snapshot_version, hash: row.source_snapshot_sha256,
    revision: row.description_revision ?? 1, description: row.description_version,
    risk: row.risk_disclosure_version, level: row.risk_level, state: row.listing_state,
  };
}

type Saved = { base: ReturnType<typeof base>; edits: Values; reselect: boolean };

// App creates a new Drafts map for every login. Tuple encoding also keeps external
// references containing separators distinct. A description revision may share a snapshot.
function group(row: PortfolioCatalogRecord, action: DraftAction) {
  return "catalog:" + JSON.stringify([row.tenant_id, row.portfolio_ref, row.agent_ref, row.pool_ref, action]) + ":";
}

function keyFor(row: PortfolioCatalogRecord, action: DraftAction) {
  return group(row, action) + JSON.stringify(base(row));
}

// The receipt can arrive after the operator has closed the form or changed rows.
export function useClearResumeDraft() {
  const store = useContext(Drafts);
  return (sent: PortfolioCatalogRecord) => store?.delete(keyFor(sent, "resume"));
}

async function stillCurrent(row: CatalogListRow, action: DraftAction) {
  const expected = keyFor(row, action);
  const fresh = (await row.resumeClient?.get(row.id))?.value;
  if (!fresh || keyFor(fresh, action) !== expected || keyFor(row, action) !== expected ||
      fresh.published_listing_version !== row.published_listing_version ||
      fresh.source_change?.record_id !== row.source_change?.record_id || !Array.isArray(fresh.allowed_actions)) return false;
  // Description uses the current product role. Resume and risk also require
  // the dedicated readiness read. None of these three is a review action.
  if (action === "description") return fresh.listing_state !== "quarantined" &&
    row.allowed_actions.every(item => fresh.allowed_actions.includes(item));
  if (action === "resume" || action === "risk") return fresh.listing_state === "paused";
  return fresh.allowed_actions.includes(action);
}

type Status = "checking" | "blocked" | "ready";
export type DraftOptions = { editable?: boolean; submitted?: boolean; correction?: Values };

/** One live form. Only an explicit keep writes to the shell's identity-scoped memory. */
export function useCatalogDraft(record: CatalogListRow, action: DraftAction | undefined, initial: Values,
  { editable = true, submitted = false, correction }: DraftOptions = {}) {
  const store = useContext(Drafts);
  const key = action && keyFor(record, action);
  const [form, setForm] = useState(correction ?? initial);
  const [status, setStatus] = useState<Status>(key && store ? "checking" : "ready");
  const [restored, setRestored] = useState<Saved>();
  const latest = useRef(form);
  const defaults = useRef(initial);
  const edited = useRef(false);
  const canEdit = editable && status === "ready";
  const leave = useRef({ canEdit, submitted });
  useLayoutEffect(() => { leave.current = { canEdit, submitted }; }, [canEdit, submitted]);

  // Read after the outgoing panel's layout cleanup, including a click on the
  // same action twice. A cancelled lookup cannot populate the next selection.
  useLayoutEffect(() => {
    if (!key || !store || !action) return;
    if (!editable) { setStatus("checking"); return; }
    let active = true;
    const raw = store.get(key);
    if (!raw) setStatus("ready");
    else {
      setStatus("checking");
      void stillCurrent(record, action).catch(() => false).then(valid => {
        if (!active) return;
        if (!valid) { setStatus("blocked"); return; }
        // A readiness retry must not overwrite the operator's newer evidence.
        if (!edited.current) {
          const saved: Saved = JSON.parse(raw);
          latest.current = { ...defaults.current, ...saved.edits };
          setForm(latest.current);
          setRestored(saved);
        }
        setStatus("ready");
      });
    }
    return () => { active = false; };
  }, [key, store, action, record, editable]);

  // Temporarily hiding the form for a recheck or receipt is not leaving the panel.
  useLayoutEffect(() => {
    if (!key || !store || !action) return;
    const origin = base(record);
    // StrictMode probes a mount before the operator can interact with it.
    let mounted = false;
    queueMicrotask(() => { mounted = true; });
    return () => {
      if (!mounted) return;
      if (leave.current.submitted) { store.delete(key); return; }
      if (!leave.current.canEdit) return;
      const changed = Object.entries(latest.current).filter(([name, value]) => value !== (defaults.current[name] ?? ""));
      if (!changed.length) {
        if (edited.current) store.delete(key);
        return;
      }
      if (!window.confirm("尚有未送出內容。是否保留草稿以便返回？核定、緊急確認及恢復決定須重選。取消將捨棄草稿。")) {
        store.delete(key);
        return;
      }
      const allowed = changed.filter(([name]) => reusable(action, name));
      const saved: Saved = { base: origin, edits: Object.fromEntries(allowed), reselect: allowed.length !== changed.length };
      store.set(key, JSON.stringify(saved));
    };
  }, [key, store, action, record]);

  function update(values: Values) {
    edited.current = true;
    latest.current = { ...latest.current, ...values };
    setForm(latest.current);
    // Keep the last explicit save while a resume can still be refused.
    if (key && action !== "resume") store?.delete(key);
  }

  function resetDecisions() {
    if (!action) return;
    const obsolete = Object.keys(latest.current).filter(name => !reusable(action, name));
    if (obsolete.length) update(Object.fromEntries(obsolete.map(name => [name, ""])));
  }

  function clear() {
    leave.current.submitted = true;
    if (key) store?.delete(key);
  }

  const dirty = canEdit && !submitted && Object.entries(form).some(([name, value]) => value !== (defaults.current[name] ?? ""));
  useLayoutEffect(() => {
    if (!dirty) return;
    const unload = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true; };
    window.addEventListener("beforeunload", unload);
    return () => window.removeEventListener("beforeunload", unload);
  }, [dirty]);

  const guard = status === "checking" ? <p role="status">正在重新核對草稿版本與權限…</p>
    : status === "blocked" ? <p role="alert">無法確認草稿版本或操作權限，請重新載入型錄後核對。草稿仍保留。</p> : null;
  const notice = action && <>
    {restored && <p role="status">已保留本版草稿。{restored.reselect && "核定、緊急確認及恢復決定須重新選擇。"}</p>}
    <CompareDraft record={record} action={action} form={form} apply={update} />
  </>;
  return { form, update, clear, resetDecisions, guard, notice };
}

function display(name: string, value: string | undefined) {
  if (!value) return "（空白）";
  if (name === "new_subscriptions") return newSubscriptionLabels[value as keyof typeof newSubscriptionLabels];
  if (name === "existing_services") return existingServiceLabels[value as keyof typeof existingServiceLabels];
  return value;
}

function CompareDraft({ record, action, form, apply }: {
  record: CatalogListRow; action: DraftAction; form: Values; apply: (values: Values) => void;
}) {
  const store = useContext(Drafts);
  const [comparison, setComparison] = useState<Saved | "checking" | "blocked">();
  const prefix = group(record, action);
  const current = keyFor(record, action);
  const others = [...store ?? []].filter(([key]) => key.startsWith(prefix) && key !== current);
  if (!others.length) return null;
  const prior = others.map(([, raw]) => JSON.parse(raw) as Saved).filter(({ base: before, edits }) =>
    Object.keys(edits).length && (before.id === record.id || before.id === record.baseline?.record_id ||
    before.snapshot < record.snapshot_version || (before.snapshot === record.snapshot_version &&
      before.hash === record.source_snapshot_sha256 && before.revision < (record.description_revision ?? 1))));
  if (!prior.length) return null;

  async function compare(saved: Saved) {
    setComparison("checking");
    try {
      if (saved.base.id !== record.id) {
        const source = (await record.resumeClient?.get(saved.base.id))?.value;
        if (!source || source.id !== saved.base.id || group(source, action) !== prefix ||
            source.snapshot_version !== saved.base.snapshot || source.source_snapshot_sha256 !== saved.base.hash) {
          setComparison("blocked");
          return;
        }
      }
      setComparison(await stillCurrent(record, action) ? saved : "blocked");
    } catch {
      setComparison("blocked");
    }
  }

  return <section aria-label="其他版本的草稿">
    <p>有其他版本的草稿。先比較差異，再決定是否採用。</p>
    {prior.map(saved => <button key={JSON.stringify(saved.base)} type="button" disabled={comparison === "checking"}
      onClick={() => void compare(saved)}>比較草稿（快照 v{saved.base.snapshot}・{saved.base.description}・紀錄 v{saved.base.version}）</button>)}
    {comparison === "blocked" && <p role="alert">無法確認版本或權限，請重新載入型錄。</p>}
    {comparison === "checking" && <p role="status">正在核對版本與權限…</p>}
    {comparison && typeof comparison === "object" && <>
      <div className="catalog-table-scroll"><table className="data">
        <caption>保留草稿與目前內容</caption>
        <thead><tr><th>欄位</th><th>草稿</th><th>目前</th></tr></thead>
        <tbody>
          <tr><th>紀錄</th><td>{comparison.base.id} v{comparison.base.version}</td><td>{record.id} v{record.version}</td></tr>
          <tr><th>快照</th><td>v{comparison.base.snapshot}</td><td>v{record.snapshot_version}</td></tr>
          <tr><th>原說明／揭露</th><td>{comparison.base.description}／{comparison.base.risk}</td>
            <td>{record.description_version}／{record.risk_disclosure_version}</td></tr>
          <tr><th>風險等級</th><td>{riskLabels[comparison.base.level]}</td><td>{riskLabels[record.risk_level]}</td></tr>
          {Object.entries(comparison.edits).map(([name, value]) =>
            <tr key={name}><th>{labels[name]}</th><td>{display(name, value)}</td><td>{display(name, form[name])}</td></tr>)}
        </tbody>
      </table></div>
      <button type="button" onClick={() => { apply(comparison.edits); setComparison(undefined); }}>採用已比較的草稿欄位</button>
    </>}
  </section>;
}
