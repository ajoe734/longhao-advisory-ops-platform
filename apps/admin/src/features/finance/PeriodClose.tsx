/** S15.2 month close: recognition batches, ledger checks, the approved close version, exports and corrections. */
import { useState } from "react";
import { ActionError } from "../../screens/common";
import type { DevIdentity } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import type { AccountingExport, Money, RevenueRun } from "../finance_control/types";
import { financeRequest, type PeriodClose } from "./api";
import { money } from "./TraceDetails";
import { EvidenceField, FinanceCommandForm, List, useFinanceRecord } from "./workspace";

interface Entry {
  schedule_id: string; contract_id: string; contract_service_id: string; invoice_id: string;
  service_period_start: string; service_period_end: string; service_ended_on: string | null;
  recognized_from: string; recognized_to: string; billed_untaxed: Money; amount: Money; collected: Money; prepayment_remaining: Money;
}
interface RunDetail extends RevenueRun {
  dry_run: boolean; policy_status: "TBD"; prepared_by: string; approved_by: string | null; posted_at: string | null;
  accounting_date: string | null; adjusts_close_id: string | null; superseded: boolean; entries: Entry[];
  exceptions: Array<{ schedule_id: string; contract_id: string; service_ended_on: string | null; reason_code: string }>;
}
interface Ledger { ledger: string; status: "clear" | "open" | "unavailable"; owner_role: string; item_ids: string[] }
interface Disclosure { ledger: string; treatment: string; reason_code: string }
interface CloseDetail extends PeriodClose {
  locked: boolean; close_version: number; restated: boolean; blockers: string[]; ledgers: Ledger[]; ledgers_not_connected: string[];
  totals: Array<{ currency: string; debit: Money; credit: Money }>;
  journals: Array<{ id: string; source_type: string; source_id: string; accounting_date: string; receipt: string }>;
  control_sha256: string; allowed_actions: string[];
  versions: Array<{ id: string; close_version: number; kind: "close" | "correction"; previous_id: string | null; control_sha256: string;
    approved_by: string; approved_at: string; reason_code: string; disclosures: Disclosure[];
    adjustments: Array<{ type: string; id: string; accounting_date: string; amount: Money }> }>;
}
interface Correction {
  id: string; version: number; recognition_id: string; amount: Money; reason_code: string; evidence_asset_id: string;
  state: "review_pending" | "posted" | "rejected"; prepared_by: string; approved_by: string | null; accounting_date: string | null;
  journal_id: string | null; allowed_actions: string[];
}

const states: Record<string, string> = {
  blocked: "有差異，不可關帳", revenue_pending: "待認列過帳", open_items: "有未決項目待說明", ready_for_export: "可匯出",
  export_pending: "匯出待外部回執", approval_pending: "待覆核關帳版本", closed: "已關帳",
};
const runStates: Record<string, string> = {
  queued: "排程中", calculated: "可覆核", review_pending: "待覆核", approved: "已核准", posted: "已入帳", failed: "已退回",
};
const ledgers: Record<string, [string, string]> = {
  reconciliation: ["收款差異", "#/finance/reconciliation"],
  unsettled_receipts: ["收款待銀行結算", "#/finance/reconciliation"],
  revenue_basis: ["認列依據不足", "#/finance/revenue"], refunds: ["退款未決", "#/finance/refunds"],
  payables: ["應付、出款未知或成本待歸集", "#/finance/expenditure"],
  accruals: ["已核准未付款，須判斷估列", "#/finance/expenditure?tab=batches"], commission_payouts: ["獎金批次未決", "#/commissions"],
};
const blockers: Record<string, string> = {
  reconciliation_open: "收款差異未解", journal_unbalanced: "分錄借貸不平", revenue_run_returned: "認列批次遭退回，須重算",
  export_rejected: "會計系統拒收匯出，須重送",
};
const exceptions: Record<string, string> = {
  contract_basis_missing: "缺生效日或履約起訖，退回契約作業補依據", contract_service_ended: "服務已終止，停止排程",
  refund_balance_held: "退款保留中，暫不認列",
};
const receipts: Record<string, string> = { unexported: "未匯出", pending: "待外部回執", accepted: "會計已接收", rejected: "會計拒收" };
const sources: Record<string, string> = { revenue: "收入認列", refund: "退款", correction: "原期更正" };
const owners: Record<string, string> = { finance_operator: "財務作業員", finance_checker: "財務覆核員" };
const roles = (identity: DevIdentity | null) => ({
  operator: !!identity?.roles.includes("finance_operator"), checker: !!identity?.roles.includes("finance_checker"),
});
const value = (form: FormData, name: string) => String(form.get(name) ?? "").trim();

interface Props { fetcher: typeof fetch; identity: DevIdentity | null }

export function CloseWorkspace({ fetcher, identity, period }: Props & { period: string | null }) {
  const [revision, setRevision] = useState(0);
  const { operator } = roles(identity);
  const [exportId, setExportId] = useState("");
  const changed = () => setRevision(n => n + 1);
  function lookupExport(id: string) {
    // The same receipt determines the export list, journal status and close readiness.
    setExportId(id);
    changed();
  }
  return <>
    <section className="panel">
      <h2>月結就緒</h2>
      <List<PeriodClose> key={revision} fetcher={fetcher} path="/finance/period-closes"
        empty="尚無任何期間。送出認列試算後才會出現。">{items =>
        <table className="m14-table-scroll">
          <thead><tr><th>期間</th><th>狀態</th><th>未結差異</th><th>收入批次</th><th>總帳匯出</th></tr></thead>
          <tbody>{items.map(row => <tr key={row.close_key} aria-selected={row.close_key === period}>
            <td><a href={"#/finance/close?period=" + encodeURIComponent(row.close_key)}>{row.period_start} 至 {row.period_end}</a></td>
            <td>{states[row.state] ?? row.state}</td>
            <td><a href="#/finance/reconciliation">{row.unresolved_reconciliation_count}</a></td>
            <td>{row.revenue_run_ids.length}</td><td>{row.accounting_export_ids.length}</td>
          </tr>)}</tbody>
        </table>}
      </List>
    </section>
    {operator && <NewRun fetcher={fetcher} done={changed} />}
    {period && <Period key={period + "/" + revision} fetcher={fetcher} identity={identity} period={period} changed={changed} />}
    <Corrections changed={changed} fetcher={fetcher} identity={identity} />
    <Exports key={revision} id={exportId} lookup={lookupExport} fetcher={fetcher} />
  </>;
}

function NewRun({ fetcher, done, locked }: { fetcher: typeof fetch; done: () => void; locked?: CloseDetail }) {
  const [saved, setSaved] = useState<RevenueRun | null>(null);
  return <section className="panel">
    <h2>{locked ? "關帳後補認列" : "提交認列批次"}</h2>
    <p>政策版本由會計主管核定。未核定的版本會遭拒絕，不產生正式分錄。</p>
    {saved && <p role="status">批次 {saved.id} 已試算 {saved.entry_count} 筆、例外 {saved.exception_count} 筆，待非製單人覆核。</p>}
    <FinanceCommandForm label={locked ? "送核關帳後補認列" : "試算並送核"} impact={form => ({ subject: locked ? "原期補認列" : "本期履約中的契約", version: value(form, "policy"), amount: "依履約日數試算",
      effective: `${value(form, "start")} 至 ${value(form, "end")}（不含迄日）`, consequence: "產生待覆核批次。覆核前不入帳。" })}
      run={async (form, key) => {
        const { value: run } = await financeRequest<RevenueRun>(fetcher, "/finance/revenue-runs", { key, body: {
          period_start: value(form, "start"), period_end: value(form, "end"), recognition_policy_version: value(form, "policy"),
          cutoff_at: value(form, "end") + "T00:00:00Z", dry_run: false,
          ...(locked ? { adjustment: { reason_code: value(form, "reason"), evidence_asset_id: value(form, "evidence") } } : {}) } });
        setSaved(run);
        done();
      }}>
      <label>期間起日 <input name="start" type="date" defaultValue={locked?.period_start} readOnly={!!locked} required /></label>
      <label>期間迄日（不含） <input name="end" type="date" defaultValue={locked?.period_end} readOnly={!!locked} required /></label>
      {locked && <>
        <label>補認列理由代碼 <input name="reason" required maxLength={80} /></label>
        <EvidenceField fetcher={fetcher} name="evidence" label="補認列新證據 ID" />
      </>}
      <label>認列政策版本 <input name="policy" required maxLength={80} /></label>
    </FinanceCommandForm>
  </section>;
}

function Period({ fetcher, identity, period, changed }: Props & { period: string; changed: () => void }) {
  const path = "/finance/period-closes/" + encodeURIComponent(period);
  const { record, error } = useFinanceRecord<CloseDetail>(fetcher, path);
  const view = record?.value;
  return <section className="panel" aria-label="關帳檢核">
    <h2>關帳檢核</h2>
    <button type="button" onClick={changed}>執行關帳檢核</button>
    <ActionError error={error} />
    {!view && !error && <StatePanel kind="loading" title="勾稽各子帳" />}
    {view && <>
      <h3>{view.period_start} 至 {view.period_end} · {states[view.state] ?? view.state}</h3>
      {view.locked && <p role="status">原期間已鎖定（第 {view.close_version} 版{view.restated && "，已重編"}）。補認列與更正只能另立調整，原分錄不變。</p>}
      {view.blockers.length > 0 && <div role="alert"><p>解除下列阻擋前不可關帳：</p>
        <ul>{view.blockers.map(code => <li key={code}>{blockers[code] ?? code}</li>)}</ul></div>}
      {view.state === "export_pending" && <p role="status">匯出批次已送出，外部接收結果未知。請查原批次，不可重送相同分錄。</p>}
      <table className="m14-table-scroll">
        <caption>子帳勾稽</caption>
        <thead><tr><th>子帳</th><th>結果</th><th>負責人</th><th>未決來源</th></tr></thead>
        <tbody>{view.ledgers.map(row => <tr key={row.ledger}>
          <td><a href={ledgers[row.ledger]?.[1]}>{ledgers[row.ledger]?.[0] ?? row.ledger}</a></td>
          <td>{row.status === "clear" ? "已清" : row.status === "open" ? `未決 ${row.item_ids.length} 筆` : "來源未回應，不視為已清"}</td>
          <td>{owners[row.owner_role]}</td><td>{row.item_ids.join("、") || "—"}</td>
        </tr>)}</tbody>
      </table>
      {view.ledgers_not_connected.length > 0 && <p role="status">尚無來源可查：{view.ledgers_not_connected.map(name =>
        ledgers[name]?.[0] ?? name).join("、")}。不代表沒有未決項目。</p>}
      {view.totals.map(row => <p key={row.currency}>控制總額 借方 {money(row.debit)} ／ 貸方 {money(row.credit)}（{row.debit.amount === row.credit.amount ? "借貸相符" : <strong>借貸不平</strong>}）</p>)}
      <p>控制摘要 <code>{view.control_sha256}</code></p>
      {view.journals.length > 0 && <table className="m14-table-scroll">
        <caption>本期分錄</caption>
        <thead><tr><th>分錄</th><th>來源</th><th>入帳日</th><th>外部回執</th></tr></thead>
        <tbody>{view.journals.map(row => <tr key={row.id}><td>{row.id}</td><td>{sources[row.source_type] ?? row.source_type}</td>
          <td>{row.accounting_date}</td><td>{receipts[row.receipt] ?? row.receipt}</td></tr>)}</tbody>
      </table>}
      {view.locked && roles(identity).operator && <NewRun fetcher={fetcher} locked={view} done={changed} />}
      <h3>認列批次</h3>
      {view.revenue_run_ids.map(id => <Run key={id} fetcher={fetcher} id={id} changed={changed} />)}
      <NewExport fetcher={fetcher} identity={identity} view={view} done={changed} />
      {view.allowed_actions.includes("approve_period_close") && <SignOff fetcher={fetcher} view={view} path={path} done={changed} />}
      {view.versions.length > 0 && <><h3>關帳版本</h3><ol>{view.versions.map(row => <li key={row.id}>
        第 {row.close_version} 版 · {row.kind === "close" ? "關帳" : "關帳後更正"} · {row.approved_at} · 核准人 {row.approved_by}
        {row.disclosures.map(item => <p key={item.ledger}>{ledgers[item.ledger]?.[0] ?? item.ledger}：{item.treatment === "accrual_required"
          ? "須估列" : "明示未決"}（{item.reason_code}）</p>)}
        {row.adjustments.map(item => <p key={item.id}>調整 {money(item.amount)}，入帳 {item.accounting_date}</p>)}
      </li>)}</ol></>}
    </>}
  </section>;
}

function Run({ fetcher, id, changed }: { fetcher: typeof fetch; id: string; changed: () => void }) {
  const path = "/finance/revenue-runs/" + encodeURIComponent(id);
  const { record, error } = useFinanceRecord<RunDetail>(fetcher, path);
  const [approving, setApproving] = useState(true);
  const run = record?.value;
  return <article className="work-item">
    <ActionError error={error} />
    {run && <>
      <h3>{run.id} · {run.superseded ? "已由較新批次取代" : runStates[run.state] ?? run.state}</h3>
      {run.adjusts_close_id && <p>關帳後補認列 · 原關帳 {run.adjusts_close_id} · 入帳日 {run.accounting_date ?? "待覆核指定"}</p>}
      <p>政策 {run.recognition_policy_version}（{run.policy_status}） · 本期未稅認列 {money(run.recognized_untaxed_total)} · 預收餘額 {money(run.deferred_remaining)}</p>
      <p>製單 {run.prepared_by} · 核准 {run.approved_by ?? "待覆核"} · 入帳 {run.posted_at ?? "尚未入帳"}</p>
      <table className="m14-table-scroll">
        <thead><tr><th>契約／服務</th><th>原發票</th><th>履約起訖／終止生效</th><th>本期認列區間</th><th>收現</th><th>預收餘額</th><th>本期認列</th></tr></thead>
        <tbody>{run.entries.map(row => <tr key={row.schedule_id}>
          <td>{row.contract_id}<br />{row.contract_service_id}</td><td>{row.invoice_id}</td>
          <td>{row.service_period_start} 至 {row.service_period_end}{row.service_ended_on && <><br />終止生效 {row.service_ended_on}</>}</td>
          <td>{row.recognized_from} 至 {row.recognized_to}</td><td>{money(row.collected)}</td><td>{money(row.prepayment_remaining)}</td>
          <td>{money(row.amount)}</td></tr>)}</tbody>
      </table>
      {run.exceptions.length > 0 && <ul>{run.exceptions.map(row => <li key={row.schedule_id}>
        契約 {row.contract_id}：{exceptions[row.reason_code] ?? row.reason_code}{row.service_ended_on && `（終止生效 ${row.service_ended_on}）`}</li>)}</ul>}
      {!run.posted_at && run.entries.length > 0 && <p>分錄預覽：借 預收收入 {money(run.recognized_untaxed_total)} ／ 貸 服務收入 {money(run.recognized_untaxed_total)}。會計科目待公司核定（TBD）。</p>}
      {run.allowed_actions.includes("approve_revenue_run") && !run.superseded && <FinanceCommandForm label="送出認列覆核"
        impact={form => ({ subject: `認列批次 ${run.id}（${run.entry_count} 筆）`, version: run.version, amount: money(run.recognized_untaxed_total),
          effective: value(form, "date") || `${run.period_start} 至 ${run.period_end}`,
          consequence: value(form, "decision") === "approve" ? "核准後入帳，待另行匯出會計系統。" : "退回後須重算，本期不可關帳。" })}
        run={async (form, key) => {
          await financeRequest(fetcher, path + "/approval", { etag: record.etag, key, body: { decision: value(form, "decision"),
            calculation_manifest_sha256: run.calculation_manifest_sha256, reason_code: value(form, "reason"),
            review_evidence_id: value(form, "evidence"), ...(approving && value(form, "date") ? { accounting_date: value(form, "date") } : {}) } });
          changed();
        }}>
        <label>決定 <select name="decision" onChange={event => setApproving(event.target.value === "approve")}><option value="approve">准予入帳</option><option value="reject">退回</option></select></label>
        {run.adjusts_close_id && approving && <label>承接調整的入帳日 <input name="date" type="date" min={run.period_end} required /></label>}
        <label>理由代碼 <input name="reason" required maxLength={80} /></label>
        <EvidenceField fetcher={fetcher} name="evidence" label="覆核證據 ID" />
      </FinanceCommandForm>}
    </>}
  </article>;
}

function NewExport({ fetcher, identity, view, done }: Props & { view: CloseDetail; done: () => void }) {
  const open = view.journals.filter(row => row.receipt === "unexported" || row.receipt === "rejected");
  const stopped = view.blockers.some(code => code !== "export_rejected");
  if (!roles(identity).operator || !open.length || stopped) return null;
  return <><h3>匯出會計批次</h3>
    <FinanceCommandForm label={`匯出 ${open.length} 筆分錄`} run={async (form, key) => {
      await financeRequest(fetcher, "/finance/accounting-exports", { key, body: { period_start: view.period_start, period_end: view.period_end,
        journal_ids: open.map(row => row.id), export_format: value(form, "format"), account_mapping_version: value(form, "accounts"),
        tax_mapping_version: value(form, "tax") } });
      done();
    }}>
      <label>格式 <select name="format"><option value="csv_v1">CSV</option><option value="json_v1">JSON</option></select></label>
      <label>科目對照版本（待公司核定） <input name="accounts" required maxLength={80} /></label>
      <label>稅務對照版本 <input name="tax" required maxLength={80} /></label>
    </FinanceCommandForm></>;
}

function SignOff({ fetcher, view, path, done }: { fetcher: typeof fetch; view: CloseDetail; path: string; done: () => void }) {
  const open = view.ledgers.filter(row => row.status !== "clear");
  return <><h3>核准關帳版本</h3>
    <FinanceCommandForm key={view.control_sha256} label="核准並鎖定關帳版本" impact={{ subject: `${view.period_start} 至 ${view.period_end}`,
      version: view.control_sha256, amount: view.totals.map(row => money(row.debit)).join("、") || "無分錄", effective: "核准時",
      consequence: `鎖定原期間。${open.length ? `${open.length} 項未決事項會隨版本揭露。` : ""}之後只能另立更正。` }}
      run={async (form, key) => {
        await financeRequest(fetcher, path + "/approval", { key, body: { control_sha256: view.control_sha256, reason_code: value(form, "reason"),
          review_evidence_id: value(form, "evidence"), disclosures: open.map(row => ({ ledger: row.ledger,
            treatment: value(form, "treatment:" + row.ledger), reason_code: value(form, "why:" + row.ledger) })) } });
        done();
      }}>
      {open.map(row => <div key={row.ledger} className="worklist-controls">
        <label>{ledgers[row.ledger]?.[0] ?? row.ledger} <select name={"treatment:" + row.ledger} required defaultValue="">
          <option value="" disabled>請選擇處理方式</option><option value="disclosed_open">明示未決</option>
          <option value="accrual_required">須估列</option></select></label>
        <label>理由代碼 <input name={"why:" + row.ledger} required maxLength={80} /></label>
      </div>)}
      <label>關帳理由代碼 <input name="reason" required maxLength={80} /></label>
      <EvidenceField fetcher={fetcher} name="evidence" label="關帳覆核證據 ID" />
    </FinanceCommandForm></>;
}

function Corrections({ fetcher, identity, changed }: Props & { changed: () => void }) {
  const [revision, setRevision] = useState(0);
  const done = () => { setRevision(n => n + 1); changed(); };
  return <section className="panel">
    <h2>關帳後更正</h2>
    <List<Correction> key={revision} fetcher={fetcher} path="/finance/period-corrections" empty="沒有關帳後更正。">{rows => rows.map(row =>
      <article className="work-item" key={row.id}>
        <h3>{money(row.amount)} · {{ review_pending: "待覆核", posted: "已另立調整", rejected: "已拒絕" }[row.state]}</h3>
        <p>原認列 {row.recognition_id} · 理由 {row.reason_code} · 新證據 {row.evidence_asset_id}</p>
        <p>申請 {row.prepared_by} · 覆核 {row.approved_by ?? "待覆核"} · 入帳日 {row.accounting_date ?? "未定"} · 分錄 {row.journal_id ?? "—"}</p>
        {row.allowed_actions.includes("approve_period_correction") && <FinanceCommandForm label="送出更正決定" run={async (form, key) => {
          const approve = value(form, "decision") === "approve";
          await financeRequest(fetcher, `/finance/period-corrections/${row.id}/approval`, { etag: `"${row.version}"`, key, body: {
            decision: value(form, "decision"), reason_code: value(form, "reason"), review_evidence_id: value(form, "evidence"),
            ...(approve && value(form, "date") ? { accounting_date: value(form, "date") } : {}) } });
          done();
        }}>
          <label>決定 <select name="decision"><option value="approve">核定更正</option><option value="reject">拒絕</option></select></label>
          <label>承接調整的入帳日（核定時必填） <input name="date" type="date" /></label>
          <label>理由代碼 <input name="reason" required maxLength={80} /></label>
          <EvidenceField fetcher={fetcher} name="evidence" label="更正覆核證據 ID" />
        </FinanceCommandForm>}
      </article>)}</List>
    {roles(identity).operator && <details><summary>發起原期更正</summary>
      <FinanceCommandForm label="送核原期更正" run={async (form, key) => {
        await financeRequest(fetcher, "/finance/period-corrections", { key, body: { recognition_id: value(form, "recognition"),
          amount: { amount: value(form, "amount"), currency: value(form, "currency") }, reason_code: value(form, "reason"),
          evidence_asset_id: value(form, "evidence") } });
        done();
      }}>
        <label>原認列 ID（可由原付款軌跡查得） <input name="recognition" required /></label>
        <label>沖減金額 <input name="amount" required inputMode="decimal" pattern="[0-9]+(\.[0-9]{1,6})?" /></label>
        <label>幣別 <input name="currency" required pattern="[A-Z]{3}" defaultValue="TWD" /></label>
        <label>理由代碼 <input name="reason" required maxLength={80} /></label>
        <EvidenceField fetcher={fetcher} name="evidence" label="新證據 ID" />
      </FinanceCommandForm></details>}
  </section>;
}

const exportStates: Record<string, string> = {
  prepared: "已送出，待外部回執", approved: "已核准", exported: "已匯出，待回執", partially_acknowledged: "部分接收，其餘待回執",
  acknowledged: "會計已接收", failed: "會計拒收，可重新匯出",
};

function Exports({ fetcher, id, lookup }: { fetcher: typeof fetch; id: string; lookup: (id: string) => void }) {
  const { record, error } = useFinanceRecord<AccountingExport>(
    fetcher, id ? "/finance/accounting-exports/" + encodeURIComponent(id) : null,
  );
  const row = record?.value;
  return <section className="panel">
    <h2>會計匯出與外部回執</h2>
    <List<AccountingExport> fetcher={fetcher} path="/finance/accounting-exports" empty="尚無會計匯出。">{items =>
      <table className="m14-table-scroll">
        <thead><tr><th>匯出</th><th>期間</th><th>狀態</th><th>借貸合計</th><th>外部回執</th></tr></thead>
        <tbody>{items.map(item => <tr key={item.id}>
          <td><button type="button" onClick={() => lookup(item.id)}>{item.id}</button></td>
          <td>{item.period_start} 至 {item.period_end}</td><td>{exportStates[item.state] ?? item.state}</td>
          <td>{money(item.debit_total)} ／ {money(item.credit_total)}</td><td>{item.acknowledgement_ref ?? "待外部回執"}</td>
        </tr>)}</tbody>
      </table>}
    </List>
    <ActionError error={error} />
    {id && !row && !error && <StatePanel kind="loading" title="查詢原匯出批次" />}
    {row && <section aria-label="匯出批次明細">
      <h3>匯出 {row.id} · {exportStates[row.state] ?? row.state}</h3>
      {["prepared", "exported", "partially_acknowledged"].includes(row.state) && <StatePanel kind="unknown" request={row.id} owner="財會"
        sent={row.created_at} last={row.updated_at} guidance="請查原批次回執，相同分錄不會重新匯出。" query={() => lookup(row.id)} />}
      <dl>
        <dt>筆數</dt><dd>{row.entry_count}</dd>
        <dt>科目／稅務對照</dt><dd>{row.account_mapping_version} ／ {row.tax_mapping_version}</dd>
        <dt>借貸合計</dt><dd>{money(row.debit_total)} ／ {money(row.credit_total)}</dd>
        <dt>檔案／SHA-256</dt><dd>{row.export_asset_id ?? "—"}<br /><code>{row.export_sha256 ?? "—"}</code></dd>
        <dt>外部回執</dt><dd>{row.acknowledgement_ref ?? "待外部回執"}</dd>
      </dl>
    </section>}
  </section>;
}
