import { useEffect, useRef, useState, type FormEvent } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import { M11ApiError, type FetchM11Api } from "./api";
import type { ApiProblem, MaintenanceAssignment, PoolEntry } from "./types";

interface Redevelopment {
  contact_basis: "available" | "missing";
  contactable_services: string[];
  claimed_by: string | null;
  pool_entry_id: string | null;
  opportunities: { id: string; type: string; service_code: string; state: string; owner_id: string | null }[];
  other_open: number;
  blockers: string[];
}
type Load = { state: "loading" } | { state: "failed"; reference: string; denied: boolean }
  | { state: "ready"; view: Redevelopment; history: MaintenanceAssignment[] };

const BLOCKERS: Record<string, string> = {
  service_restricted: "受限待處理，不可再開發。交原專責案件處理",
  contact_consent_required: "缺少可聯絡依據，不得再行銷",
  claim_not_current: "尚未由你認領。認領後才能開立機會",
};
const SERVICES: Record<string, string> = { RESEARCH_ACCESS: "線上研究訂閱", STANDARD_ADVISORY: "標準顧問方案", GUIDED_ADVISORY: "親帶顧問方案" };
const STATES: Record<string, string> = {
  open: "開放", qualified: "已篩選", proposal: "已提案", awaiting_customer: "待客戶回覆", converted: "已轉換", lost: "已結束", suppressed: "已抑制",
};
const time = (value: string) => new Date(value).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" });
const short = (value: string | null) => value?.slice(0, 8) ?? "—";

async function answer<T>(response: Response): Promise<T> {
  const body = await response.json();
  if (!response.ok) throw new M11ApiError(body as ApiProblem);
  return body as T;
}

/** S12.4: one company-owned customer. Whether they may be approached, who kept them, and the work that exists. */
export function CustomerRedevelopment({ entry, api, fetcher, actorId, sales }: {
  entry: PoolEntry; api: FetchM11Api; fetcher: typeof fetch; actorId: string; sales: boolean;
}) {
  const [load, setLoad] = useState<Load>({ state: "loading" });
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; alert: boolean } | null>(null);
  // A lost answer is asked again with the same key and body, so at most one case is opened.
  const unanswered = useRef<{ key: string; body: string; sent: string } | null>(null);

  useEffect(() => {
    let current = true;
    setLoad({ state: "loading" });
    Promise.all([
      fetcher(`/api/v1/crm/customers/${encodeURIComponent(entry.customer_id)}/redevelopment`, { credentials: "same-origin" }).then(answer<Redevelopment>),
      api.getOwnershipHistory(entry.customer_id),
    ]).then(([view, history]) => { if (current) setLoad({ state: "ready", view, history: history.items }); })
      .catch((error: unknown) => {
        const problem = error instanceof M11ApiError ? error.problem : null;
        if (current) setLoad({ state: "failed", reference: problem?.correlation_id ?? "尚未取得", denied: problem?.status === 403 });
      });
    return () => { current = false; };
  }, [api, fetcher, entry.customer_id, entry.version, revision]);

  async function send(command: { key: string; body: string; sent: string }) {
    setBusy(true);
    setMessage(null);
    unanswered.current = command;
    try {
      const made = await fetcher("/api/v1/crm/opportunities", {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "Idempotency-Key": command.key }, body: command.body,
      }).then(answer<{ id: string }>);
      unanswered.current = null;
      setMessage({ text: `已開立再開發機會 ${short(made.id)}。認領與開案都不計獎。`, alert: false });
      setRevision((value) => value + 1);
    } catch (error) {
      const problem = error instanceof M11ApiError ? error.problem : null;
      if (problem?.code && problem.status < 500) {
        unanswered.current = null;
        setMessage({ text: `未開立：${BLOCKERS[problem.code] ?? (problem.code === "duplicate_open_opportunity" ? "已有同客戶同目的機會，請查看既有機會" : problem.detail)}。參考代碼：${problem.correlation_id}`, alert: true });
        setRevision((value) => value + 1);
      } else setMessage(null);
    } finally { setBusy(false); }
  }
  function open(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void send({ key: idempotencyKey("create_opportunity"), sent: new Date().toISOString(), body: JSON.stringify({
      customer_id: entry.customer_id, type: "reactivation", service_code: form.get("service"), reason_code: "pool_redevelopment",
      owner_id: actorId, due_at: `${form.get("due")}:00+08:00`, source_pool_entry_id: entry.id,
    }) });
  }

  if (load.state === "loading") return <p role="status">正在讀取聯絡依據與既有機會…</p>;
  if (load.state === "failed") return load.denied ? <StatePanel kind="denied" reference={load.reference} />
    : <StatePanel kind="failed" title="再開發資料無法讀取" reference={load.reference} retry={() => setRevision((value) => value + 1)} />;
  const { view, history } = load;
  const mine = view.claimed_by === actorId && view.pool_entry_id === entry.id;
  return <section className="m11-panel" aria-label="客戶再開發">
    <h3>客戶 {short(entry.customer_id)}</h3>
    {message && <p role={message.alert ? "alert" : "status"}>{message.text}</p>}
    {unanswered.current && !busy && <StatePanel kind="unknown" request="開立再開發機會" owner="原送出人" sent={time(unanswered.current.sent)} last="尚未查到結果"
      guidance="查詢沿用原操作編號，不會另建第二案。" query={() => void send(unanswered.current!)} />}
    <dl>
      <dt>可聯絡依據與目的</dt><dd>{view.contact_basis === "available" ? `可洽談：${view.contactable_services.map((code) => SERVICES[code] ?? code).join("、")}`
        : "沒有可用依據。歸屬公司不等於可再行銷"}</dd>
      <dt>目前維護</dt><dd>{view.claimed_by ? `業務 ${short(view.claimed_by)} 已接手` : "公司維護"}</dd>
      <dt>獎金基礎</dt><dd>未成立。認領與正常自動續訂都不計獎，只有後續合格成交才提出歸因</dd>
    </dl>
    <h4>各契約服務期間</h4>
    <ServicePeriods entry={entry} />
    <h4>歷史維護人</h4>
    {history.length === 0 ? <p>沒有業務維護紀錄。</p> : <ol>{history.map((row) => <li key={row.id}>業務 {short(row.salesperson_id)}・{time(row.valid_from)} ～ {row.valid_until ? time(row.valid_until) : "目前"}</li>)}</ol>}
    <h4>既有機會</h4>
    {view.opportunities.length === 0 && view.other_open === 0 && <p>沒有同客戶的機會。</p>}
    <ul>{view.opportunities.map((row) => <li key={row.id}><a href={`#/crm/opportunities/${row.id}`}>查看既有機會 {short(row.id)}</a>
      ・{SERVICES[row.service_code] ?? row.service_code}・{STATES[row.state] ?? row.state}</li>)}</ul>
    {view.other_open > 0 && <p>另有 {view.other_open} 件由其他承辦處理，請洽業務主管。</p>}
    {sales && view.blockers.length > 0 && <ul>{view.blockers.map((code) => <li key={code}>{BLOCKERS[code] ?? code}</li>)}</ul>}
    {sales && mine && view.blockers.length === 0 && <form aria-label="開立再開發機會" onSubmit={open}>
      <label>再開發目的 <select name="service" required>{view.contactable_services.map((code) => <option key={code} value={code}>{SERVICES[code] ?? code}</option>)}</select></label>
      <label>預計完成（台北時間） <input name="due" type="datetime-local" required /></label>
      <button type="submit" disabled={busy || unanswered.current !== null}>開立再開發機會</button>
    </form>}
  </section>;
}

/** Every known service of the customer. One that is still in force keeps the whole customer covered. */
export function ServicePeriods({ entry }: { entry: PoolEntry }) {
  const coverage = entry.coverage;
  if (!coverage) return <p>服務期間未提供，請勿判定中斷。</p>;
  if (!coverage.services.length) return <p>沒有已知的付費服務期間。</p>;
  return <><ul>{coverage.services.map((row) => <li key={row.contract_id}>契約 {short(row.contract_id)}・{time(row.starts_at)} ～ {time(row.ends_at)}
    ・{row.active ? "有效" : "已結束"}</li>)}</ul>
    <p role="status">{coverage.active ? `全部服務合併後仍有效至 ${time(coverage.ends_at!)}，不具回收資格。` : `全部付費服務已於 ${time(coverage.ends_at!)} 結束。`}</p></>;
}
