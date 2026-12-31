import { useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Drafts } from "../../shell/drafts";
import { riskLabels } from "./modelStatus";
import type { CatalogListRow, PortfolioCatalogRecord, ReviewAction } from "./types";

type Action = ReviewAction | "description" | "risk" | "resume";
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
function reusable(action: Action, name: string) {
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
function group(row: PortfolioCatalogRecord, action: Action) {
  return "catalog:" + JSON.stringify([row.tenant_id, row.portfolio_ref, row.agent_ref, row.pool_ref, action]) + ":";
}

function keyFor(row: PortfolioCatalogRecord, action: Action) {
  return group(row, action) + JSON.stringify(base(row));
}

async function stillCurrent(row: CatalogListRow, action: Action) {
  const expected = keyFor(row, action);
  const answer = await row.resumeClient?.get(row.id);
  const fresh = answer?.value;
  return !!fresh && keyFor(fresh, action) === expected && keyFor(row, action) === expected &&
    fresh.published_listing_version === row.published_listing_version &&
    fresh.source_change?.record_id === row.source_change?.record_id &&
    Array.isArray(fresh.allowed_actions) && (action === "description" ? fresh.listing_state !== "quarantined"
      : action === "resume" || action === "risk" ? fresh.listing_state === "paused" : fresh.allowed_actions.includes(action));
}

type Status = "checking" | "blocked" | "ready";

/** One live form. Only an explicit keep writes to the shell's identity-scoped memory. */
export function useCatalogDraft(record: CatalogListRow, action: Action | undefined, initial: Values, submitted = false) {
  const store = useContext(Drafts);
  const key = action && keyFor(record, action);
  const [form, setForm] = useState(initial);
  const [status, setStatus] = useState<Status>("ready");
  const [restored, setRestored] = useState<Saved>();
  const latest = useRef(form);
  const defaults = useRef(initial);
  const sent = useRef(submitted);
  useLayoutEffect(() => { sent.current = submitted; }, [submitted]);

  // Read after the outgoing panel's layout cleanup, including a click on the
  // same action twice. A cancelled lookup cannot populate the next selection.
  useLayoutEffect(() => {
    if (!key || !store || !action) return;
    let active = true;
    const raw = store.get(key);
    if (raw) {
      setStatus("checking");
      // Resume and risk inputs are shown only after the version-bound readiness read.
      const check = action === "resume" || action === "risk" ? Promise.resolve(true) : stillCurrent(record, action);
      void check.catch(() => false).then(valid => {
        if (!active) return;
        if (!valid) { setStatus("blocked"); return; }
        const saved: Saved = JSON.parse(raw);
        latest.current = { ...defaults.current, ...saved.edits };
        setForm(latest.current);
        setRestored(saved);
        setStatus("ready");
      });
    }
    return () => {
      active = false;
      if (sent.current) { store.delete(key); return; }
      const changed = Object.entries(latest.current).filter(([name, value]) => value !== (defaults.current[name] ?? ""));
      if (!changed.length) return;
      if (!window.confirm("尚有未送出內容。是否保留草稿以便返回？核定、緊急確認及恢復決定須重選。取消將捨棄草稿。")) {
        store.delete(key);
        return;
      }
      const allowed = changed.filter(([name]) => reusable(action, name));
      const saved: Saved = { base: base(record), edits: Object.fromEntries(allowed), reselect: allowed.length !== changed.length };
      store.set(key, JSON.stringify(saved));
    };
  }, [key, store, action, record]);

  function update(values: Values) {
    latest.current = { ...latest.current, ...values };
    setForm(latest.current);
    if (key) store?.delete(key);
  }

  function clear() {
    sent.current = true;
    if (key) store?.delete(key);
  }

  const dirty = !submitted && Object.entries(form).some(([name, value]) => value !== (defaults.current[name] ?? ""));
  useEffect(() => {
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
  return { form, update, clear, guard, notice };
}

function CompareDraft({ record, action, form, apply }: {
  record: CatalogListRow; action: Action; form: Values; apply: (values: Values) => void;
}) {
  const store = useContext(Drafts);
  const [comparison, setComparison] = useState<Saved | "checking" | "blocked">();
  const prefix = group(record, action);
  const others = [...store ?? []].filter(([key]) => key.startsWith(prefix) && key !== keyFor(record, action));
  if (!others.length) return null;
  const prior = others.map(([, raw]) => JSON.parse(raw) as Saved).filter(({ base: before }) =>
    before.id === record.id || before.id === record.baseline?.record_id ||
    before.snapshot < record.snapshot_version || (before.snapshot === record.snapshot_version &&
      before.hash === record.source_snapshot_sha256 && before.revision < (record.description_revision ?? 1)));
  if (!prior.length) return null;

  async function compare(saved: Saved) {
    setComparison("checking");
    setComparison(await stillCurrent(record, action).catch(() => false) ? saved : "blocked");
  }

  return <section aria-label="其他版本的草稿">
    <p>有其他版本的草稿，請先比較差異。尚未套用。</p>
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
            <tr key={name}><th>{labels[name]}</th><td>{value || "（空白）"}</td><td>{form[name] || "（空白）"}</td></tr>)}
        </tbody>
      </table></div>
      <button type="button" onClick={() => { apply(comparison.edits); setComparison(undefined); }}>採用已比較的草稿欄位</button>
    </>}
  </section>;
}
