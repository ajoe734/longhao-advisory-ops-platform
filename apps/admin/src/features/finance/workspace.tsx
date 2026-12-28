/** Parts every finance work page shares: one record, one paged list and one command form. */
import { createContext, useContext, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { ActionError, describe } from "../../screens/common";
import { useDraft } from "../../shell/drafts";
import { attachSyntheticEvidence, idempotencyKey } from "../../shell/runtime";
import { confirmImpact, StatePanel } from "../../shell/states";
import { M14ApiError } from "../finance_control/api";
import type { Page } from "../finance_control/types";
import { financeRequest } from "./api";

export function useFinanceRecord<T>(fetcher: typeof fetch, path: string | null) {
  const [record, setRecord] = useState<Awaited<ReturnType<typeof financeRequest<T>>> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    setRecord(null);
    setError(null);
    if (path) financeRequest<T>(fetcher, path).then(result => {
      if (active) setRecord(result);
    }).catch(failure => {
      if (active) setError(describe(failure));
    });
    return () => { active = false; };
  }, [fetcher, path, revision]);
  return { record, error, reload: () => setRevision(value => value + 1) };
}

export function Lookup({ label, load }: { label: string; load: (id: string) => void }) {
  return <form className="lookup" onSubmit={event => {
    event.preventDefault();
    const value = String(new FormData(event.currentTarget).get("id")).trim();
    if (value) load(value);
  }}>
    <label>{label}<input name="id" required /></label><button type="submit">查詢</button>
  </form>;
}

export function List<T>({ fetcher, path, children, state, empty = "此頁沒有紀錄。" }: {
  fetcher: typeof fetch; path: string; children: (items: T[]) => ReactNode; state?: string; empty?: string;
}) {
  const [cursor, setCursor] = useState<string | null>(null);
  const { record, error, reload } = useFinanceRecord<Page<T>>(fetcher, path + "?limit=30" +
    (state ? "&state=" + encodeURIComponent(state) : "") + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""));
  return <>
    <button type="button" onClick={() => cursor ? setCursor(null) : reload()}>重新整理</button>
    <ActionError error={error} />
    {!record && !error && <p role="status">載入中…</p>}
    {record && (record.value.items.length ? children(record.value.items) : <p>{empty}資料時點 {record.value.as_of}。</p>)}
    {record?.value.next_cursor && <button type="button" onClick={() => setCursor(record.value.next_cursor)}>下一頁</button>}
  </>;
}

/** The gateway failed or no answer came back, so the command may already have been recorded. */
function lost(failure: unknown) {
  if (!(failure instanceof M14ApiError)) return true;
  return failure.problem.status >= 500 && !failure.problem.retryable;
}

const guidance: Record<string, string> = {
  PAYMENT_ALREADY_INSTRUCTED: "已有原付款指令，請查原批次。",
  PAYMENT_POSSIBLE_DUPLICATE: "與另一筆應付的供應商、金額及期間相同，請先比對原憑證。",
  PAYMENT_ACCOUNT_UNVERIFIED: "收款帳戶尚未由獨立來源核實，不能出款。",
  PAYMENT_ACCOUNT_CHANGED: "建立批次後收款帳戶已變更，請退回批次並核對新帳戶。",
  PAYMENT_OVER_BUDGET: "超出核定預算，須先核准預算調整。",
  PAYMENT_RESEND_BLOCKED: "只有確認原指令未執行後才能重送。還原核對期間只查不送。",
  PAYMENT_JOURNAL_UNAVAILABLE: "付款日誌無法讀寫，沒有放行也沒有出款，請稍後再試。",
  COST_ALREADY_RECORDED: "這筆支出已歸入其他成本紀錄，不能重複認列。",
  COST_BASIS_MISSING: "缺使用量或依據，不能核准。",
  SPENDING_SELF_APPROVAL: "製單人不能核准自己的單據。",
  SPENDING_EXTERNAL_PROOF_REQUIRED: "核准處分或退回須附外部證明。",
  STALE_AGGREGATE_VERSION: "他人已更新此筆，請重新載入後再判斷。",
  period_close_blocked: "本期仍有未解差異，請先處理。",
};
function explain(failure: unknown) {
  const code = failure instanceof M14ApiError ? failure.problem.code : "";
  return (Object.hasOwn(guidance, code) ? guidance[code] : "") + describe(failure);
}

/** Values a kept draft gives back to fields that hold their own state, and how such a field reports a new value. */
const DraftFields = createContext<{ saved: Record<string, string>; keep: (name: string, value: string) => void } | null>(null);

export function FinanceCommandForm({ children, label, run, draftKey, impact }: {
  draftKey?: string;
  impact?: Parameters<typeof confirmImpact>[0] | ((body: FormData) => Parameters<typeof confirmImpact>[0]);
  /** ``key`` stays the same until the server gives a definite answer. */
  children?: ReactNode; label: string; run: (body: FormData, key: string) => Promise<unknown>;
}) {
  const [error, setError] = useState<string | null>(null);
  const [draft, saveDraft] = useDraft(draftKey ?? label);
  const [busy, setBusy] = useState(false);
  const [unknown, setUnknown] = useState<{ body: FormData; key: string; sent: string; last: string } | null>(null);
  const send = async (body: FormData, key: string, sent: string) => {
    setBusy(true);
    setError(null);
    try {
      await run(body, key);
      setUnknown(null);
      saveDraft("");
    } catch (failure) {
      setUnknown(lost(failure) ? { body, key, sent, last: new Date().toISOString() } : null);
      setError(explain(failure));
    } finally {
      setBusy(false);
    }
  };
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const body = new FormData(event.currentTarget);
    if (busy || unknown || (impact && !confirmImpact(typeof impact === "function" ? impact(body) : impact))) return;
    void send(body, idempotencyKey("finance"), new Date().toISOString());
  };
  const saved: Record<string, string> = draftKey && draft ? JSON.parse(draft) : {};
  return <form onSubmit={submit} onChange={event => {
    if (draftKey) saveDraft(JSON.stringify(Object.fromEntries(new FormData(event.currentTarget))));
  }} ref={form => {
    if (!form || !draftKey || !draft || busy) return;
    for (const field of form.querySelectorAll<HTMLInputElement | HTMLSelectElement>("input[name], select[name]")) {
      const value = saved[field.name];
      if (typeof value === "string") field.value = value;
    }
  }}>
    <ActionError error={error} />
    {unknown && <StatePanel kind="unknown" request={unknown.key} owner="財會" sent={unknown.sent} last={unknown.last}
      guidance="查詢會以同一編號取回原結果，不會重複執行。"
      query={busy ? undefined : () => void send(unknown.body, unknown.key, unknown.sent)} />}
    <DraftFields.Provider value={{ saved, keep: (name, value) => { if (draftKey) saveDraft(JSON.stringify({ ...saved, [name]: value })); } }}>
      <fieldset disabled={busy || !!unknown}>{children}<button type="submit">{label}</button></fieldset>
    </DraftFields.Provider>
  </form>;
}

/** An evidence reference. Development can register a synthetic file here instead of pasting an ID. */
export function EvidenceField({ fetcher, name, label, required = true }: {
  fetcher: typeof fetch; name: string; label: string; required?: boolean;
}) {
  const draft = useContext(DraftFields);
  const [value, setValue] = useState(() => draft?.saved[name] ?? "");
  const [error, setError] = useState<string | null>(null);
  return <div>
    <label>{label} <input name={name} value={value} required={required} onChange={event => setValue(event.target.value)} /></label>
    <button type="button" onClick={() => attachSyntheticEvidence(fetcher, label).then(id => { setValue(id); draft?.keep(name, id); setError(null); },
      failure => setError(describe(failure)))}>登錄合成附件</button>
    <ActionError error={error} />
  </div>;
}
