import type { Money, RefundAllocation } from "../finance_control/types";
import type { OriginalRefund, PaymentTrace, StatementLine } from "./api";

export const money = (value: Money | null) => value ? value.amount + " " + value.currency : "—";

export function StatementDetails({ line }: { line: StatementLine }) {
  return <dl>
    <dt>PSP／批次</dt><dd>{line.provider} · {line.batch_ref}</dd>
    <dt>PSP 原交易</dt><dd>{line.provider_transaction_ref}</dd>
    <dt>銀行入帳</dt><dd>{line.settlement_date} · {line.bank_line_ref}</dd>
    <dt>清算總額／費用／淨額</dt><dd>{money(line.gross)} ／ {money(line.fee)} ／ {money(line.net)}</dd>
    <dt>清算附件及 SHA-256</dt><dd>{line.statement_asset_id}<br /><code>{line.statement_sha256}</code></dd>
  </dl>;
}

export function PaymentDetails({ trace }: { trace: PaymentTrace }) {
  return <section aria-label="原付款及履約">
    <dl>
      <dt>原付款／狀態</dt><dd>{trace.payment_id} · {trace.payment_state} · {money(trace.original_payment)}</dd>
      <dt>PSP 交易及入款證據</dt><dd>{trace.provider_transaction_ref} · {trace.paid_at ?? "待入款"} · {trace.payment_evidence_asset_id ?? "無附件"}</dd>
      <dt>原發票應收</dt><dd>{trace.invoice_number ?? "未連結"} · {money(trace.invoice?.total_amount ?? null)}</dd>
      <dt>原契約</dt><dd>{trace.invoice ? <a href={"#/contracts/" + trace.invoice.contract_id}>{trace.invoice.contract_id}</a> : "未連結"}</dd>
      <dt>預收餘額／累計退款／已認列沖回</dt><dd>{money(trace.prepayment_remaining)} ／ {money(trace.refunded)} ／ {money(trace.earned_reversed)}</dd>
    </dl>
    {trace.invoice && <details>
      <summary>原發票明細</summary>
      <table className="m14-table-scroll">
        <thead><tr><th>發票明細</th><th>契約履約期間</th><th>未稅應收</th><th>原稅額</th></tr></thead>
        <tbody>{trace.invoice.lines.map(row => <tr key={row.invoice_line_id}>
          <td>{row.invoice_line_id}</td><td>{row.service_period_start} 至 {row.service_period_end}</td>
          <td>{money(row.untaxed_service_amount)}</td><td>{money(row.tax_amount)}</td>
        </tr>)}</tbody>
      </table>
    </details>}
    {trace.settlements.length === 0 && <p>無清算紀錄。</p>}
    {trace.settlements.map(row => <details key={row.id}>
      <summary>清算 {row.bank_line_ref} · 淨額 {money(row.net)}</summary>
      {row.statement_line ? <StatementDetails line={row.statement_line} /> :
        <p>總額 {money(row.gross)} · 費用 {money(row.fee)} · 此舊筆無清算附件索引。</p>}
    </details>)}
    <table className="m14-table-scroll">
      <caption>原收入認列</caption>
      <thead><tr><th>履約期間</th><th>認列批次</th><th>原未稅認列</th></tr></thead>
      <tbody>{trace.recognitions.map(row => <tr key={row.recognition_id}>
        <td>{row.period_start} 至 {row.period_end}</td><td>{row.run_id}</td><td>{money(row.original_untaxed)}</td>
      </tr>)}</tbody>
    </table>
    {!trace.recognitions.length && <p>尚無認列紀錄。</p>}
  </section>;
}

export function OriginalRefundDetails({ original }: { original: OriginalRefund }) {
  return <section aria-label="原送核試算">
    <dl>
      <dt>原申請金額</dt><dd>{money(original.requested_amount)}</dd>
      <dt>試算政策版本</dt><dd>{original.calculation_policy_version}</dd>
      <dt>退款理由代碼</dt><dd>{original.reason_code}</dd>
      <dt>客戶退款申請證據 ID</dt><dd>{original.customer_request_evidence_id}</dd>
    </dl>
    <AllocationTable rows={original.allocations} />
  </section>;
}

export function AllocationTable({ rows }: { rows: RefundAllocation[] }) {
  return <table className="m14-table-scroll">
    <caption>原發票與認列分配</caption>
    <thead><tr><th>原發票明細</th><th>原認列</th><th>未履約沖還</th><th>已認列沖回</th><th>稅額調整</th></tr></thead>
    <tbody>{rows.map((row, index) => <tr key={index}>
      <td>{row.invoice_line_ref}</td><td>{row.recognition_id ?? "—"}</td>
      <td>{money(row.unearned_amount)}</td><td>{money(row.earned_reversal_amount)}</td><td>{money(row.tax_adjustment_amount)}</td>
    </tr>)}</tbody>
  </table>;
}
