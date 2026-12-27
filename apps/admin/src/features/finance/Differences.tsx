/** S15.1 receipt differences: the queue on the left, contract, provider and bank side by side, then the reviewed decision. */
import { useState } from "react";
import { ActionError } from "../../screens/common";
import { StatePanel } from "../../shell/states";
import { M14ApiError } from "../finance_control/api";
import type { Money, ReconciliationItem } from "../finance_control/types";
import { financeRequest, type ReconciliationSource } from "./api";
import { money } from "./TraceDetails";
import { EvidenceField, FinanceCommandForm, List, useFinanceRecord } from "./workspace";

type Item = Omit<ReconciliationItem, "difference_type"> & {
  difference_type: ReconciliationItem["difference_type"] | "third_party_payer"; difference_amount: Money; business_date: string | null;
  owner_role: string | null; reason_code: string | null; case_handoff: "refund_review" | "aml_payer_check" | null;
};
type Source = Omit<ReconciliationSource, "item"> & { item: Item };

const types: Record<Item["difference_type"], string> = {
  unmatched_payment: "收款未配對", unmatched_settlement: "結算未配對", amount_mismatch: "短收或溢收", duplicate: "疑似重複",
  fee_mismatch: "手續費不符", timing: "結算時差", third_party_payer: "付款人待核對",
};
const views: Array<[string, string, Array<Item["difference_type"]>]> = [
  ["", "全部", []], ["unmatched", "未配對", ["unmatched_payment", "unmatched_settlement"]],
  ["amount", "短溢收與費用", ["amount_mismatch", "fee_mismatch"]], ["payer", "第三人付款", ["third_party_payer"]],
  ["duplicate", "重複", ["duplicate"]], ["timing", "結算時差", ["timing"]],
];
const states: Record<Item["state"], string> = { open: "待處理", investigating: "查明中", escalated: "已轉其他流程", resolved: "已結案" };
const owners: Record<string, string> = { finance_operator: "財務作業員", finance_checker: "財務覆核員" };
const value = (form: FormData, name: string) => String(form.get(name) ?? "").trim();

export function Differences({ fetcher, item }: { fetcher: typeof fetch; item: string | null }) {
  // Opening a row keeps the queue, its filters and its scroll position. Opening the same row again reads it again.
  const [opened, setOpened] = useState({ item, time: 0 });
  const [view, setView] = useState("");
  const [state, setState] = useState("open");
  const [revision, setRevision] = useState(0);
  const wanted = views.find(([key]) => key === view)?.[2] ?? [];
  return <>
    <section className="panel">
      <h2>收款對帳差異</h2>
      <div className="worklist-controls">
        <label>差異類型 <select value={view} onChange={event => setView(event.target.value)}>
          {views.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        <label>處理狀態 <select value={state} onChange={event => setState(event.target.value)}>
          <option value="">全部</option>{Object.entries(states).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      </div>
      <List<Item> key={state + revision} fetcher={fetcher} path="/finance/reconciliation-items" state={state}
        empty="已成功讀取，此狀態沒有差異（不限日期）。">{rows => {
        const shown = wanted.length ? rows.filter(row => wanted.includes(row.difference_type)) : rows;
        return shown.length ? <table className="m14-table-scroll">
          <thead><tr><th>差異</th><th>應收</th><th>實收</th><th>差額</th><th>日期</th><th>狀態</th><th>負責人</th><th>明細</th></tr></thead>
          <tbody>{shown.map(row => <tr key={row.id} aria-selected={row.id === opened.item}>
            <td>{types[row.difference_type]}</td>
            <td>{money(row.expected_amount)}</td><td>{money(row.actual_amount)}</td><td><strong>{money(row.difference_amount)}</strong></td>
            <td>{row.business_date ?? "—"}</td><td>{states[row.state]}</td><td>{row.owner_role ? owners[row.owner_role] : "—"}</td>
            <td><button type="button" onClick={() => setOpened(last => ({ item: row.id, time: last.time + 1 }))}>查看來源</button></td>
          </tr>)}</tbody>
        </table> : <p>此頁沒有這類差異，可換頁或改選類型。</p>;
      }}</List>
    </section>
    {opened.item && <Difference key={opened.item + opened.time} fetcher={fetcher} id={opened.item} changed={() => setRevision(n => n + 1)} />}
  </>;
}

function summary(row: Item) {
  return `第 ${row.version} 版・${states[row.state]}・差額 ${money(row.difference_amount)}`;
}

function Difference({ fetcher, id, changed }: { fetcher: typeof fetch; id: string; changed: () => void }) {
  const path = "/finance/reconciliation-items/" + encodeURIComponent(id);
  const { record, error, reload } = useFinanceRecord<Source>(fetcher, path + "/source");
  // A competing decision keeps the form, and the newer record is shown beside it before anything is sent again.
  const [newer, setNewer] = useState<typeof record>(null);
  const [accepted, setAccepted] = useState<typeof record>(null);
  const current = accepted ?? record;
  if (!current) return <section className="panel">
    {error ? <><ActionError error={error} /><button type="button" onClick={reload}>重查原交易</button></>
      : <StatePanel kind="loading" title="查詢原應收、金流與銀行資料" />}
  </section>;
  const { item: row, statement_line: bank, original_payment: payment } = current.value;
  const refresh = () => { setAccepted(null); setNewer(null); reload(); changed(); };
  return <section className="panel" aria-label="收款差異明細">
    <h2>{types[row.difference_type]} · {states[row.state]}</h2>
    <p role="status"><strong>差額 {money(row.difference_amount)}</strong>（系統計算） · 負責 {row.owner_role ? owners[row.owner_role] : "已結案"}
      {row.reason_code && ` · 理由 ${row.reason_code}`}</p>
    <p>差異 {row.id} · 第 {row.version} 版 · 覆核人 {row.resolved_by ?? "尚未覆核"}
      {current.value.resolution_evidence_asset_id && ` · 覆核附件 ${current.value.resolution_evidence_asset_id}`}</p>
    <table className="m14-table-scroll">
      <caption>唯讀原始資料</caption>
      <thead><tr><th>項目</th><th>契約應收</th><th>金流交易</th><th>銀行結算</th></tr></thead>
      <tbody>
        <tr><th>識別</th>
          <td>{payment?.invoice ? <>發票 {payment.invoice_number}<br /><a href={"#/contracts/" + payment.invoice.contract_id}>契約 {payment.invoice.contract_id}</a></> : "尚未連到應收"}</td>
          <td>{payment ? <>{payment.payment_id}<br />{payment.provider_transaction_ref}</> : "查無原付款"}</td>
          <td>{bank ? <>{bank.provider} · {bank.batch_ref}<br />金流編號 {bank.provider_transaction_ref}<br />{bank.bank_line_ref}</> : payment?.settlements.map(line => line.bank_line_ref).join("、") || "尚未結算"}</td></tr>
        <tr><th>金額</th>
          <td>{money(payment?.invoice?.total_amount ?? null)}<br />未稅 {money(payment?.invoice?.untaxed_service_amount ?? null)} ／ 稅 {money(payment?.invoice?.tax_amount ?? null)}</td>
          <td>通知實收 {money(row.actual_amount)}<br />已退款 {money(payment?.refunded ?? null)}</td>
          <td>{bank ? <>總額 {money(bank.gross)}<br />費用 {money(bank.fee)} ／ 淨額 {money(bank.net)}</> : "待銀行結算，不能視為已入帳"}</td></tr>
        <tr><th>時點與依據</th>
          <td>{payment?.invoice?.due_date ? `到期 ${payment.invoice.due_date}` : "—"}</td>
          <td>{payment?.paid_at ?? "尚未確認收款"}<br />附件 {payment?.payment_evidence_asset_id ?? "—"}</td>
          <td>{bank ? <>{bank.settlement_date}<br />附件 {bank.statement_asset_id}<br />SHA-256 <code>{bank.statement_sha256}</code></> : "—"}</td></tr>
      </tbody>
    </table>
    <p>會計科目與成本中心：無核定對照表，待設定。</p>
    <button type="button" onClick={refresh}>查原交易</button>
    {row.case_handoff === "refund_review" && <p>溢收須先由退款流程處理。<a href="#/finance/refunds">前往退款案件</a></p>}
    {row.case_handoff === "aml_payer_check" && <PayerCheck fetcher={fetcher} payment={row.payment_id} />}
    {newer && <StatePanel kind="changed" viewed={summary(row)} current={summary(newer.value.item)} differences={<ul>
      <li>狀態：{states[row.state]} → {states[newer.value.item.state]}</li>
      <li>理由：{row.reason_code ?? "無"} → {newer.value.item.reason_code ?? "無"}</li>
      <li>配對付款：{row.payment_id ?? "無"} → {newer.value.item.payment_id ?? "無"}（實收 {money(newer.value.item.actual_amount)}）</li></ul>}
      reapplyValid={newer.value.item.allowed_actions.includes("resolve_reconciliation_item")
        ? () => { setAccepted(newer); setNewer(null); } : undefined} />}
    {row.allowed_actions.includes("resolve_reconciliation_item") ? <FinanceCommandForm label="提交處理決定" draftKey={`resolution:${id}:${record?.value.item.version}`} impact={form => ({
      subject: `${types[row.difference_type]}・原付款 ${value(form, "payment") || "未指定"}`, version: row.version,
      amount: `${money(row.actual_amount)}，差額 ${money(row.difference_amount)}`, effective: "儲存時",
      consequence: value(form, "decision") === "match" ? "配對後更新收款事實，由申辦流程重新判定權益，不直接開通。" : "保留原始差異與本次依據。",
    })} run={async (form, key) => {
      try {
        await financeRequest(fetcher, path + "/resolution", { etag: current.etag, key, body: { decision: value(form, "decision"),
          payment_id: value(form, "payment") || null, reason_code: value(form, "reason"), evidence_asset_id: value(form, "evidence") } });
      } catch (failure) {
        if (failure instanceof M14ApiError && failure.problem.status === 412) {
          setNewer(await financeRequest<Source>(fetcher, path + "/source"));
        }
        throw failure;
      }
      refresh();
    }}>
      <label>處理方式 <select name="decision">
        <option value="match">提交配對</option><option value="correct_mapping">修正對應</option>
        <option value="accept_timing">確認為結算時差</option><option value="reject">退回查明</option>
        <option value="escalate">建立差異處理</option></select></label>
      <label>原付款 ID（配對時必填） <input name="payment" defaultValue={row.payment_id ?? ""} /></label>
      <label>差異理由代碼 <input name="reason" required maxLength={80} /></label>
      <EvidenceField fetcher={fetcher} name="evidence" label="依據附件 ID" />
    </FinanceCommandForm> : <p>{row.state === "resolved" ? "此差異已結案，原決定與附件保留，不可改寫。"
      : "須由匯入人以外的財務覆核員決定。"}</p>}
  </section>;
}

function PayerCheck({ fetcher, payment }: { fetcher: typeof fetch; payment: string | null }) {
  const [received, setReceived] = useState(false);
  if (!payment) return null;
  return <>
    <p role="status">付款人關係須先完成受限檢核，核實前不入帳。此頁不顯示檢核內容。</p>
    {received ? <p role="status">已收件，由受限單位處理。</p> : <FinanceCommandForm label="轉受限檢核" run={async (_, key) => {
      await financeRequest(fetcher, "/aml/payment-referrals", { key, body: { original_payment_id: payment } });
      setReceived(true);
    }} />}
  </>;
}
