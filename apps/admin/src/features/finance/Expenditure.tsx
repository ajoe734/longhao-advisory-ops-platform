/** S15.3 supplier payment, cost allocation, budget, assets and deposits. The server decides every permission again. */
import { useContext, useState, type ReactNode } from "react";
import { ActionError } from "../../screens/common";
import { Drafts } from "../../shell/drafts";
import type { DevIdentity } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import type { Money } from "../finance_control/types";
import { costs, PayableWorkbench, payments } from "../payables/PayableWorkbench";
import type { FollowUp } from "../payables/api";
import { financeRequest } from "./api";
import { money } from "./TraceDetails";
import { EvidenceField, FinanceCommandForm, List, useFinanceRecord } from "./workspace";

interface PayableRow extends FollowUp {
  payable_id: string; tenant_id: string; version: number; status: string; purpose: string; created_by: string; supplier_id: string;
  gross: Money; period_start: string; period_end: string; expense_category: string; cost_center: string;
  budget_cleared: boolean; account_verified: boolean;
}
interface ReceivedVoucher {
  voucher_id: string; status: "received" | "claimed"; payable_id: string | null;
  voucher: { version: number; supplier_id: string; gross: Money; untaxed_amount: string; tax_amount: string;
    period_start: string; period_end: string; expense_category: string; cost_center: string };
  acceptance: { acceptance_id: string; version: number } | null;
}
interface Payment {
  payable_id: string; purpose: string; supplier_id: string; supplier_version: number; masked_account: string;
  account_changed_since_approval: boolean; distinct_from: string[]; gross: Money; instruction_key: string;
  status: "pending" | "submitted" | "unknown" | "not_executed" | "failed" | "confirmed"; attempts: number;
  reference: string | null; bank_line_ref: string | null; settled_on: string | null;
  checks: Array<{ at: string; by: string; action: string; status: string; reason_code: string | null }>;
}
interface Batch {
  id: string; version: number; status: "review_pending" | "returned" | "unknown" | "repair_required" | "paid";
  prepared_by: string; released_by: string | null; planned_payment_date: string; total: Money; item_count: number; items: Payment[];
}
interface CostMethod {
  method_version: number; basis_code: string; substitute: boolean; unallocated: string; allocated: string; unit_cost: string | null;
  unit_cost_status: "computed" | "substitute" | "not_computable"; prepared_by: string; approved_by: string | null;
  shares: Array<{ target: string; quantity: string | null; amount: string | null }>;
}
interface Allocation {
  id: string; version: number; status: "basis_missing" | "review_pending" | "approved" | "returned"; payable_id: string;
  total: Money; period_start: string; period_end: string; method: CostMethod; effective: CostMethod | null; previous_methods: CostMethod[];
}
interface Register {
  id: string; version: number; status: "review_pending" | "returned" | "active" | "change_pending" | "disposed" | "refunded";
  amount: string; original_amount: string; currency: string; prepared_by: string; approved_by: string | null;
  pending_change: { change: string; amount?: string; custodian_id?: string | null; prepared_by: string; reason_code: string } | null;
  events: Array<{ action: string; decision: string; before: Snapshot; after: Snapshot; decided_by: string;
    external_proof_id: string | null; at: string }>;
  name?: string; payable_id?: string; custodian_id?: string; useful_life_months?: number | null; maturity_date?: string | null;
  cost_center?: string; expense_category?: string; period_start?: string; period_end?: string;
  position?: { paid: string; committed: string; forecast: string; remaining: string; over_budget: boolean };
}
interface Snapshot { amount: string; custodian_id?: string }

const statuses: Record<string, string> = {
  draft: "待補憑證或驗收", verified: "已核對，待送核", submitted: "待異人覆核", approved: "已核准", returned: "已退回",
  review_pending: "待異人覆核", unknown: "出款未知", repair_required: "有付款待修正", paid: "已付款", basis_missing: "待歸集，缺依據",
  active: "有效", change_pending: "異動待核", disposed: "已處分", refunded: "已全數退回",
};
const instructions: Record<Payment["status"], string> = {
  pending: "待覆核", submitted: "已授權，結果待查", unknown: "結果未知", not_executed: "確認未執行", failed: "明確失敗", confirmed: "已付款",
};
const actions: Record<string, string> = {
  register: "登錄", adjust: "調整預算", transfer: "移轉保管人", dispose: "資產處分", return: "保證金退回",
  submit: "送出", inquiry: "查詢原筆", resend: "核准重送",
};
// Why the service only looked, or did not accept what the rail said. See modules/finance/journal.py.
const holds: Record<string, string> = {
  payment_lookup_only: "只查不送，未送出",
  payment_history_missing: "付款日誌缺少歷史指令，核對前不送出",
  payment_terms_mismatch: "與原付款的帳戶或金額不符，待人工核對",
  payment_terms_unproven: "付款端已有此指令，但無法證明原收款帳戶，待人工核對",
  payment_evidence_conflict: "付款端前後結果矛盾，待人工核對",
  payment_journal_unavailable: "付款日誌無法讀寫，請稍後再查",
};
const root = "#/finance/expenditure";
const tabs = [["payables", "請款與應付"], ["batches", "付款批次"], ["costs", "成本分攤"], ["budgets", "預算"],
  ["assets", "資產"], ["deposits", "營業保證金"]] as const;
type Tab = typeof tabs[number][0];

type Fetcher = typeof fetch;
interface Props { fetcher: Fetcher; identity: DevIdentity | null }
interface Actor extends Props { operator: boolean; checker: boolean; me: string | undefined }

const value = (form: FormData, name: string) => String(form.get(name) ?? "").trim();
const optional = (form: FormData, name: string) => value(form, name) || null;
const send = (fetcher: Fetcher, path: string, version: number, body: Record<string, unknown>, key: string) =>
  financeRequest(fetcher, "/finance/" + path, { etag: `"${version}"`, body, key });

export function ExpenditureWorkspace({ fetcher, identity, tab, item }: Props & { tab: string | null; item: string | null }) {
  const current: Tab = tabs.find(([key]) => key === tab)?.[0] ?? "payables";
  const actor: Actor = { fetcher, identity, me: identity?.actor_id,
    operator: !!identity?.roles.includes("finance_operator"), checker: !!identity?.roles.includes("finance_checker") };
  if (identity && !actor.operator && !actor.checker) {
    return <StatePanel kind="denied" title="支出與應付僅限財會角色" reference="PAYABLE_ACCESS_DENIED" />;
  }
  return <>
    <nav className="finance-workspace-nav" aria-label="支出工作檢視">
      {tabs.map(([key, label]) => <a key={key} href={root + "?tab=" + key} aria-current={key === current ? "page" : undefined}>{label}</a>)}
    </nav>
    <p className="team-summary">合成演練，不連銀行。付款日程、分攤、資產化門檻、折舊與核決金額待公司核定（TBD）。</p>
    {current === "payables" ? <Payables {...actor} item={item} />
      : current === "batches" ? <Batches {...actor} item={item} />
      : current === "costs" ? <Costs {...actor} item={item} />
      : <Registers key={current} {...actor} kind={current} />}
  </>;
}

function Payables({ item, ...actor }: Actor & { item: string | null }) {
  const { fetcher, identity } = actor;
  const [state, setState] = useState("");
  const [revision, setRevision] = useState(0);
  const drafts = useContext(Drafts);
  const [fallback] = useState(() => ({}));
  return <>
    <section className="panel">
      <h2>請款與應付</h2>
      <label>狀態 <select value={state} onChange={event => setState(event.target.value)}>
        <option value="">全部</option>
        {["draft", "verified", "submitted", "approved"].map(key => <option key={key} value={key}>{statuses[key]}</option>)}
      </select></label>
      <List<PayableRow> key={state + revision} fetcher={fetcher} path="/finance/payables" state={state}
        empty="查無符合條件的請款。已成功讀取，非載入失敗。">{rows => <>
        <table className="m14-table-scroll">
          <thead><tr><th>用途</th><th>供應商／期間</th><th>總額</th><th>狀態</th><th>付款</th><th>成本歸集</th><th>阻擋與提示</th></tr></thead>
          <tbody>{rows.map(row => <tr key={row.payable_id} aria-selected={row.payable_id === item}>
            <td><a href={root + "?item=" + row.payable_id}>{row.purpose}</a><br />{row.expense_category} · {row.cost_center}</td>
            <td>{row.supplier_id}<br />{row.period_start} 至 {row.period_end}</td>
            <td>{money(row.gross)}</td><td>{statuses[row.status]}</td>
            <td>{payments[row.payment_status]}{row.payment_batch_id &&
              <><br /><a href={root + "?tab=batches&item=" + row.payment_batch_id}>原批次</a></>}</td>
            <td>{costs[row.cost_status]}</td>
            <td>{[!row.budget_cleared && "預算未通過", !row.account_verified && "帳戶未核實",
              row.similar_payable_ids.length > 0 && "疑似重複憑證"].filter(Boolean).join("、") || "—"}</td>
          </tr>)}</tbody>
        </table>
        {item && rows.filter(row => row.payable_id === item).map(row => <PayableWorkbench key={row.payable_id} fetcher={fetcher}
          session={drafts ?? fallback} payableId={row.payable_id}
          identity={identity && { ...identity, tenant_id: row.tenant_id, enabled: true }} />)}
        {item && !rows.some(row => row.payable_id === item) && <p role="status">原應付不在此頁，請清除狀態篩選或換頁。</p>}
      </>}</List>
    </section>
    {actor.operator && <section className="panel">
      <h2>待請款原憑證</h2>
      <List<ReceivedVoucher> key={revision} fetcher={fetcher} path="/finance/payable-vouchers" state="received"
        empty="沒有待請款的原憑證。">{rows => rows.map(row => <article className="work-item" key={row.voucher_id}>
        <h3>{row.voucher.expense_category} · {money(row.voucher.gross)}</h3>
        <dl>
          <div><dt>供應商</dt><dd>{row.voucher.supplier_id}</dd></div>
          <div><dt>費用期間</dt><dd>{row.voucher.period_start} 至 {row.voucher.period_end}</dd></div>
          <div><dt>未稅／稅額</dt><dd>{row.voucher.untaxed_amount} ／ {row.voucher.tax_amount}</dd></div>
          <div><dt>成本中心</dt><dd>{row.voucher.cost_center}</dd></div>
          <div><dt>驗收</dt><dd>{row.acceptance ? `${row.acceptance.acceptance_id} v${row.acceptance.version}` : "缺驗收，可建草稿但不能送核"}</dd></div>
        </dl>
        <FinanceCommandForm label="建立請款草稿" draftKey={"claim:" + row.voucher_id} run={async (form, key) => {
          await send(fetcher, "payables", 0, { voucher_id: row.voucher_id, voucher_version: row.voucher.version,
            purpose: value(form, "purpose") }, key);
          setRevision(n => n + 1);
        }}><label>具體用途 <input name="purpose" required maxLength={240} /></label></FinanceCommandForm>
      </article>)}</List>
    </section>}
  </>;
}

function Batches({ item, ...actor }: Actor & { item: string | null }) {
  const { fetcher } = actor;
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState("");
  const { record, error, reload } = useFinanceRecord<Batch>(fetcher, item ? "/finance/payment-batches/" + encodeURIComponent(item) : null);
  const changed = () => { reload(); setRevision(n => n + 1); };
  return <>
    {actor.operator && <NewBatch key={"new" + revision} fetcher={fetcher} />}
    <section className="panel">
      <h2>付款批次</h2>
      <label>批次狀態 <select value={state} onChange={event => setState(event.target.value)}>
        <option value="">全部</option>
        {["review_pending", "unknown", "repair_required", "paid", "returned"].map(key => <option key={key} value={key}>{statuses[key]}</option>)}
      </select></label>
      <List<Batch> key={state + revision} fetcher={fetcher} path="/finance/payment-batches" state={state} empty="查無此狀態的付款批次。">{rows =>
        <table className="m14-table-scroll">
          <thead><tr><th>批次</th><th>預定付款日</th><th>筆數</th><th>總額</th><th>狀態</th></tr></thead>
          <tbody>{rows.map(row => <tr key={row.id} aria-selected={row.id === item}>
            <td><a href={root + "?tab=batches&item=" + row.id}>{row.id}</a></td><td>{row.planned_payment_date}</td>
            <td>{row.item_count}</td><td>{money(row.total)}</td><td>{statuses[row.status]}</td>
          </tr>)}</tbody>
        </table>}</List>
    </section>
    {item && <section className="panel" aria-label="付款批次明細">
      <ActionError error={error} />
      {!record && !error && <StatePanel kind="loading" title="查詢付款批次" />}
      {record && <BatchDetail {...actor} batch={record.value} changed={changed} />}
    </section>}
  </>;
}

function NewBatch({ fetcher }: { fetcher: Fetcher }) {
  return <section className="panel">
    <h2>建立付款批次</h2>
    <List<PayableRow> fetcher={fetcher} path="/finance/payables" state="approved" empty="沒有已核准應付。">{rows => {
      const ready = rows.filter(row => ["not_initiated", "failed"].includes(row.payment_status));
      if (!ready.length) return <p>已核准應付都已有付款指令。</p>;
      return <FinanceCommandForm label="建立付款批次並送覆核" run={async (form, key) => {
        const chosen = ready.filter(row => form.get("pay:" + row.payable_id));
        const { value: batch } = await financeRequest<Batch>(fetcher, "/finance/payment-batches", { etag: '"0"', key, body: {
          payable_ids: chosen.map(row => row.payable_id), planned_payment_date: value(form, "date"),
          distinct_from: [...new Set(chosen.filter(row => form.get("distinct:" + row.payable_id)).flatMap(row => row.similar_payable_ids))],
        } });
        window.location.hash = root.slice(1) + "?tab=batches&item=" + batch.id;
      }}>
        <table className="m14-table-scroll">
          <thead><tr><th>選取</th><th>用途</th><th>供應商</th><th>總額</th><th>重複憑證</th></tr></thead>
          <tbody>{ready.map(row => <tr key={row.payable_id}>
            <td><input type="checkbox" name={"pay:" + row.payable_id} aria-label={"選取 " + row.purpose} /></td>
            <td>{row.purpose}{row.payment_status === "failed" && "（前次付款失敗）"}</td><td>{row.supplier_id}</td><td>{money(row.gross)}</td>
            <td>{row.similar_payable_ids.length ? <label><input type="checkbox" name={"distinct:" + row.payable_id} />
              已比對 {row.similar_payable_ids.join("、")}，不是同一筆</label> : "—"}</td>
          </tr>)}</tbody>
        </table>
        <label>預定付款日 <input name="date" type="date" required /></label>
      </FinanceCommandForm>;
    }}</List>
  </section>;
}

function BatchDetail({ batch, changed, ...actor }: Actor & { batch: Batch; changed: () => void }) {
  const { fetcher } = actor;
  const path = "payment-batches/" + batch.id;
  const mine = batch.prepared_by === actor.me;
  const inquire = async (_: FormData, key: string) => { await send(fetcher, path + "/inquiry", batch.version, {}, key); changed(); };
  return <>
    <h3>付款批次 {batch.id} · {statuses[batch.status]}</h3>
    <dl>
      <dt>筆數／總額</dt><dd>{batch.item_count} ／ {money(batch.total)}</dd>
      <dt>製單人／放行人</dt><dd>{batch.prepared_by} ／ {batch.released_by ?? "待覆核"}</dd>
      <dt>預定付款日</dt><dd>{batch.planned_payment_date}（付款日程政策 TBD）</dd>
    </dl>
    <table className="m14-table-scroll">
      <thead><tr><th>用途／供應商</th><th>收款帳戶</th><th>金額</th><th>付款狀態</th><th>原指令與回執</th></tr></thead>
      <tbody>{batch.items.map(row => <tr key={row.payable_id}>
        <td><a href={root + "?item=" + row.payable_id}>{row.purpose}</a><br />{row.supplier_id}</td>
        <td>{row.masked_account} v{row.supplier_version}{row.account_changed_since_approval &&
          <><br /><strong>核准後帳戶已變更</strong>，核准時版本見原應付</>}</td>
        <td>{money(row.gross)}</td><td>{instructions[row.status]}（送出 {row.attempts} 次）</td>
        <td>{row.instruction_key}<br />回執 {row.reference ?? "—"} · 銀行 {row.bank_line_ref ?? "—"} · {row.settled_on ?? "未入帳"}
          {row.checks.length > 0 && <details><summary>查詢紀錄 {row.checks.length}</summary><ul>{row.checks.map((check, index) =>
            <li key={index}>{check.at} · {actions[check.action]} · {instructions[check.status as Payment["status"]]}
              {check.reason_code && ` · ${holds[check.reason_code] ?? check.reason_code}`}</li>)}</ul></details>}
          {holds[row.checks.at(-1)?.reason_code ?? ""] && <><br /><strong>{holds[row.checks.at(-1)!.reason_code!]}</strong></>}</td>
      </tr>)}</tbody>
    </table>
    {batch.status === "unknown" && <section data-state="unknown" className="panel" role="status">
      <h3>出款結果未知</h3>
      <p>不可再次付款。只能以原指令查詢，最後查詢 {batch.items.flatMap(row => row.checks.map(check => check.at)).sort().at(-1) ?? "尚未查詢"}。</p>
      <FinanceCommandForm label="查原出款" run={inquire} />
    </section>}
    {batch.status === "review_pending" && actor.checker && !mine && <FinanceCommandForm label="送出批次決定" impact={form => ({
      subject: `付款批次 ${batch.id}・${batch.items.map(row => row.masked_account).join("、")}`, version: batch.version,
      amount: `${batch.item_count} 筆，共 ${money(batch.total)}`, effective: batch.planned_payment_date,
      consequence: value(form, "decision") === "approve" ? "向付款端送出原指令。結果未知時不能重送。" : "退回製單人，應付可重新入批。",
    })} run={async (form, key) => {
      await send(fetcher, path + "/approval", batch.version, { decision: value(form, "decision"), reason_code: value(form, "reason") }, key);
      changed();
    }}><Verdict approve="核准出款" /></FinanceCommandForm>}
    {batch.status === "review_pending" && (mine || !actor.checker) && <p>等待非製單人的財會覆核員放行。</p>}
    {batch.status === "repair_required" && batch.items.filter(row => row.status === "not_executed").map(row => actor.checker && !mine
      ? <FinanceCommandForm key={row.payable_id} label="以原指令重送" impact={{ subject: `${row.purpose}・${row.masked_account}`,
          version: batch.version, amount: money(row.gross), effective: "即時", consequence: "付款端已確認未執行，以同一指令再送一次。" }}
        run={async (form, key) => {
          await send(fetcher, path + "/resubmission", batch.version, { payable_id: row.payable_id, reason_code: value(form, "reason"),
            evidence_asset_id: value(form, "evidence") }, key);
          changed();
        }}><h3>重送 {row.purpose}</h3><Reason /><EvidenceField fetcher={fetcher} name="evidence" label="未執行證明 ID" /></FinanceCommandForm>
      : <p key={row.payable_id}>{row.purpose} 已確認未執行，等待覆核員核准重送。</p>)}
    {batch.status === "repair_required" && batch.items.some(row => row.status === "not_executed") &&
      <FinanceCommandForm label="查原出款" run={inquire} />}
    {batch.items.some(row => row.status === "failed") && <p>明確失敗的應付可重新入批，本批次紀錄保留。</p>}
  </>;
}

function Reason() { return <label>理由代碼 <input name="reason" required maxLength={80} pattern="[A-Za-z0-9._:\-]+" /></label>; }
function Verdict({ approve }: { approve: string }) {
  return <>
    <label>決定 <select name="decision"><option value="approve">{approve}</option><option value="return">退回補正</option></select></label>
    <Reason />
  </>;
}

function MethodFields({ fetcher, method }: { fetcher: Fetcher; method?: CostMethod }) {
  const [count, setCount] = useState(method?.shares.length ?? 2);
  return <>
    <label>分攤基礎代碼 <input name="basis" required maxLength={80} defaultValue={method?.basis_code} /></label>
    {Array.from({ length: count }, (_, index) => <div key={index} className="worklist-controls">
      <label>分攤對象 {index + 1} <input name={"target" + index} required maxLength={80} defaultValue={method?.shares[index]?.target} /></label>
      <label>使用量（未知請留空） <input name={"quantity" + index} inputMode="decimal" pattern="[0-9]+(\.[0-9]{1,6})?"
        defaultValue={method?.shares[index]?.quantity ?? ""} /></label>
    </div>)}
    <button type="button" onClick={() => setCount(n => n + 1)}>增加分攤對象</button>
    {count > 1 && <button type="button" onClick={() => setCount(n => n - 1)}>移除最後一項</button>}
    <label><input type="checkbox" name="substitute" /> 使用會計主管核定的替代基礎</label>
    <EvidenceField fetcher={fetcher} name="evidence" label="使用量依據 ID" required={false} />
  </>;
}
function methodBody(form: FormData) {
  const shares = [];
  for (let index = 0; form.has("target" + index); index++) {
    shares.push({ target: value(form, "target" + index), quantity: optional(form, "quantity" + index) });
  }
  return { basis_code: value(form, "basis"), evidence_asset_id: optional(form, "evidence"), substitute: form.has("substitute"), shares };
}

function Costs({ item, ...actor }: Actor & { item: string | null }) {
  const { fetcher } = actor;
  const [revision, setRevision] = useState(0);
  const changed = () => setRevision(n => n + 1);
  return <>
    <section className="panel">
      <h2>成本分攤</h2>
      <List<Allocation> key={revision} fetcher={fetcher} path="/finance/cost-allocations" empty="尚無分攤紀錄。">{rows => rows.map(row =>
        <article className="work-item" key={row.id} aria-current={row.id === item || undefined}>
          <h3>{money(row.total)} · {statuses[row.status]}</h3>
          <p><a href={root + "?item=" + row.payable_id}>原應付 {row.payable_id}</a> · {row.period_start} 至 {row.period_end}</p>
          <MethodTable method={row.method} currency={row.total.currency} />
          {row.effective && row.effective.method_version !== row.method.method_version &&
            <p>現行有效為第 {row.effective.method_version} 版，重算核准前不變。</p>}
          {row.previous_methods.length > 0 && <details><summary>歷次方法 {row.previous_methods.length}</summary>
            {row.previous_methods.map(old => <MethodTable key={old.method_version} method={old} currency={row.total.currency} />)}</details>}
          {row.status === "review_pending" && actor.checker && row.method.prepared_by !== actor.me &&
            <FinanceCommandForm label="送出分攤決定" run={async (form, key) => {
              await send(fetcher, `cost-allocations/${row.id}/approval`, row.version,
                { decision: value(form, "decision"), reason_code: value(form, "reason") }, key);
              changed();
            }}><Verdict approve="核定分攤" /></FinanceCommandForm>}
          {row.status === "basis_missing" && <p role="status">缺使用量或依據，單位成本不可計算。請責任單位補來源，或另附核定替代基礎。</p>}
          {actor.operator && <details><summary>補來源並重算</summary>
            <FinanceCommandForm label="另立方法版本" run={async (form, key) => {
              await send(fetcher, `cost-allocations/${row.id}/revision`, row.version, methodBody(form), key);
              changed();
            }}><MethodFields fetcher={fetcher} method={row.method} /></FinanceCommandForm></details>}
        </article>)}</List>
    </section>
    {actor.operator && <PickPayable key={"pick" + revision} fetcher={fetcher} title="歸集已核准支出">{payable =>
      <FinanceCommandForm label="建立分攤並送核" run={async (form, key) => {
        await send(fetcher, "cost-allocations", 0, { payable_id: payable, ...methodBody(form) }, key);
        changed();
      }}><MethodFields fetcher={fetcher} /></FinanceCommandForm>}</PickPayable>}
  </>;
}

function MethodTable({ method, currency }: { method: CostMethod; currency: string }) {
  return <table className="m14-table-scroll">
    <caption>第 {method.method_version} 版 · {method.basis_code}{method.substitute && " · 替代基礎"} · 單位成本 {method.unit_cost
      ? `${method.unit_cost} ${currency}${method.unit_cost_status === "substitute" ? "（暫估）" : ""}` : "不可計算"} · 未分攤 {method.unallocated} {currency}</caption>
    <thead><tr><th>分攤對象</th><th>使用量</th><th>分攤金額</th></tr></thead>
    <tbody>{method.shares.map(share => <tr key={share.target}>
      <td>{share.target}</td><td>{share.quantity ?? "待補"}</td><td>{share.amount ? `${share.amount} ${currency}` : "未計算"}</td>
    </tr>)}</tbody>
  </table>;
}

function PickPayable({ fetcher, title, children }: { fetcher: Fetcher; title: string; children: (id: string) => ReactNode }) {
  const [id, setId] = useState("");
  return <section className="panel">
    <h2>{title}</h2>
    <List<PayableRow> fetcher={fetcher} path="/finance/payables" state="approved" empty="沒有已核准應付。">{rows => {
      const open = rows.filter(row => row.cost_status !== "assigned");
      return <label>原應付 <select value={id} onChange={event => setId(event.target.value)}>
        <option value="">{open.length ? "請選擇" : "此頁支出都已歸集"}</option>
        {open.map(row => <option key={row.payable_id} value={row.payable_id}>{row.purpose} · {money(row.gross)}</option>)}
      </select></label>;
    }}</List>
    {id && children(id)}
  </section>;
}

const registers = {
  budgets: { title: "預算", empty: "尚無預算。" },
  assets: { title: "資產", empty: "尚無資產。" },
  deposits: { title: "營業保證金", empty: "尚無營業保證金。" },
};
type Kind = keyof typeof registers;

function RegisterFields({ kind, fetcher, row }: { kind: Kind; fetcher: Fetcher; row?: Register }) {
  return <>
    {kind === "budgets" ? <label>核定金額 <Amount defaultValue={row?.amount} /></label> : <>
      <label>名稱 <input name="name" required maxLength={240} defaultValue={row?.name} /></label>
      <label>保管責任人 ID <input name="custodian" required defaultValue={row?.custodian_id} /></label>
      {kind === "assets" ? <label>耐用月數（政策待核定可留空） <input name="life" type="number" min={1} max={1200}
        defaultValue={row?.useful_life_months ?? ""} /></label>
        : <label>到期日（未約定可留空） <input name="maturity" type="date" defaultValue={row?.maturity_date ?? ""} /></label>}
    </>}
    <Reason /><EvidenceField fetcher={fetcher} name="evidence" label="依據文件 ID" />
  </>;
}
function Amount({ defaultValue }: { defaultValue?: string }) {
  return <input name="amount" required inputMode="decimal" pattern="[0-9]+(\.[0-9]{1,6})?" defaultValue={defaultValue} />;
}
function registerBody(kind: Kind, form: FormData) {
  const common = { reason_code: value(form, "reason"), evidence_asset_id: value(form, "evidence") };
  if (kind === "budgets") return { ...common, amount: value(form, "amount") };
  const held = { ...common, name: value(form, "name"), custodian_id: value(form, "custodian") };
  return kind === "assets" ? { ...held, useful_life_months: value(form, "life") ? Number(value(form, "life")) : null }
    : { ...held, maturity_date: optional(form, "maturity") };
}

function Registers({ kind, ...actor }: Actor & { kind: Kind }) {
  const { fetcher } = actor;
  const { title, empty } = registers[kind];
  const [revision, setRevision] = useState(0);
  const changed = () => setRevision(n => n + 1);
  const create = (extra: (form: FormData) => Record<string, unknown>) => async (form: FormData, key: string) => {
    await send(fetcher, kind, 0, { ...extra(form), ...registerBody(kind, form) }, key);
    changed();
  };
  return <>
    <section className="panel">
      <h2>{title}</h2>
      <List<Register> key={revision} fetcher={fetcher} path={"/finance/" + kind} empty={empty}>{rows => rows.map(row =>
        <RegisterCard key={row.id} {...actor} kind={kind} row={row} changed={changed} />)}</List>
    </section>
    {actor.operator && (kind === "budgets" ? <section className="panel" key={"new" + revision}>
      <h2>申請預算</h2>
      <FinanceCommandForm label="送核預算" run={create(form => ({ cost_center: value(form, "center"), expense_category: value(form, "category"),
        period_start: value(form, "start"), period_end: value(form, "end"), currency: value(form, "currency") }))}>
        <label>成本中心 <input name="center" required maxLength={80} /></label>
        <label>費用類別 <input name="category" required maxLength={80} /></label>
        <label>起日 <input name="start" type="date" required /></label><label>迄日 <input name="end" type="date" required /></label>
        <label>幣別 <input name="currency" required pattern="[A-Z]{3}" defaultValue="TWD" /></label>
        <RegisterFields kind={kind} fetcher={fetcher} />
      </FinanceCommandForm>
    </section> : <PickPayable key={"new" + revision} fetcher={fetcher} title={`由已核准支出登錄${title}`}>{payable =>
      <FinanceCommandForm label={`送核${title}登錄`} run={create(() => ({ payable_id: payable }))}>
        <RegisterFields kind={kind} fetcher={fetcher} /></FinanceCommandForm>}</PickPayable>)}
  </>;
}

function RegisterCard({ kind, row, changed, ...actor }: Actor & { kind: Kind; row: Register; changed: () => void }) {
  const { fetcher } = actor;
  const [change, setChange] = useState(kind === "budgets" ? "adjust" : kind === "assets" ? "transfer" : "return");
  const amount = (figure: string) => `${figure} ${row.currency}`;
  const request = row.pending_change;
  const requester = request?.prepared_by ?? row.prepared_by;
  const act = (step: string, body: (form: FormData) => Record<string, unknown>) => async (form: FormData, key: string) => {
    await send(fetcher, `${kind}/${row.id}/${step}`, row.version, body(form), key);
    changed();
  };
  const proof = request && ["dispose", "return"].includes(request.change);
  return <article className="work-item">
    <h3>{row.name ?? `${row.cost_center} · ${row.expense_category}`} · {statuses[row.status]}</h3>
    <dl>
      <div><dt>{kind === "deposits" ? "帳面餘額" : "目前核定金額"}</dt><dd>{amount(row.amount)}</dd></div>
      <div><dt>原始金額</dt><dd>{amount(row.original_amount)}</dd></div>
      {row.position && <>
        <div><dt>已付款</dt><dd>{amount(row.position.paid)}</dd></div>
        <div><dt>已承諾未付款</dt><dd>{amount(row.position.committed)}</dd></div>
        <div><dt>已送核預測</dt><dd>{amount(row.position.forecast)}</dd></div>
        <div><dt>可用餘額</dt><dd>{amount(row.position.remaining)}</dd></div>
      </>}
      {row.period_start && <div><dt>期間</dt><dd>{row.period_start} 至 {row.period_end}</dd></div>}
      {row.custodian_id && <div><dt>保管責任人</dt><dd>{row.custodian_id}</dd></div>}
      {kind === "assets" && <div><dt>耐用月數／折舊</dt><dd>{row.useful_life_months ?? "未定"} ／ 政策待核定</dd></div>}
      {kind === "deposits" && <div><dt>到期日</dt><dd>{row.maturity_date ?? "未約定"}</dd></div>}
      {row.payable_id && <div><dt>來源支出</dt><dd><a href={root + "?item=" + row.payable_id}>{row.payable_id}</a></dd></div>}
    </dl>
    {row.position?.over_budget && <p role="alert">超出核定預算。獨立核准調整前，相關應付不能出款。</p>}
    {request && <p role="status">待核異動：{actions[request.change]}{request.amount && ` ${amount(request.amount)}`}
      {request.custodian_id && ` → ${request.custodian_id}`}（{request.reason_code}）。核准前不生效。</p>}
    {["review_pending", "change_pending"].includes(row.status) && (actor.checker && requester !== actor.me
      ? <FinanceCommandForm label="送出覆核決定" run={act("approval", form => ({ decision: value(form, "decision"), reason_code: value(form, "reason"),
          ...(optional(form, "proof") ? { external_proof_id: value(form, "proof") } : {}) }))}>
          <Verdict approve="核准" />
          {proof && <EvidenceField fetcher={fetcher} name="proof" label="外部證明 ID（核准必填）" required={false} />}
        </FinanceCommandForm>
      : <p>等待申請人以外的財會覆核員決定。</p>)}
    {actor.operator && row.status === "returned" && <FinanceCommandForm label="補正後重新送核" run={act("revision", form => registerBody(kind, form))}>
      <RegisterFields kind={kind} fetcher={fetcher} row={row} /></FinanceCommandForm>}
    {actor.operator && row.status === "active" && <details><summary>申請異動</summary>
      <FinanceCommandForm label="送核異動" run={act("changes", form => ({ change, reason_code: value(form, "reason"), evidence_asset_id: value(form, "evidence"),
        ...(change === "transfer" ? { custodian_id: value(form, "custodian") } : change === "dispose" ? {} : { amount: value(form, "amount") }) }))}>
        {kind === "assets" && <label>異動 <select value={change} onChange={event => setChange(event.target.value)}>
          <option value="transfer">移轉保管人</option><option value="dispose">資產處分</option></select></label>}
        {change === "transfer" && <label>新保管責任人 ID <input name="custodian" required /></label>}
        {change === "adjust" && <label>調整後金額 <Amount /></label>}
        {change === "return" && <label>退回金額 <Amount /></label>}
        <Reason /><EvidenceField fetcher={fetcher} name="evidence" label="申請依據 ID" />
      </FinanceCommandForm></details>}
    {row.events.length > 0 && <details><summary>歷次事件 {row.events.length}</summary><ul>{row.events.map((event, index) => <li key={index}>
      {event.at} · {actions[event.action]} · {event.decision === "approve" ? "核准" : "退回"} · {amount(event.before.amount)} → {amount(event.after.amount)}
      {event.before.custodian_id !== event.after.custodian_id && ` · ${event.before.custodian_id} → ${event.after.custodian_id}`}
      {event.external_proof_id && ` · 外部證明 ${event.external_proof_id}`}</li>)}</ul></details>}
  </article>;
}
