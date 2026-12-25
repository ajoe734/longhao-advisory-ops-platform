import { StatePanel } from "../shell/states";
import { AnalyticsWorkbench } from "../features/analytics/AnalyticsWorkbench";
import { useState } from "react";
import { ActionError, IdLookup, type ScreenProps } from "./common";
import { CommissionsScreen } from "./operations";
import { routeParam } from "../shell/runtime";
import type { ReconciliationItem, Refund, RevenueRun } from "../features/finance_control/types";
import {
  financeRequest, type CommissionRefundTrace, type PaymentTrace, type ReconciliationSource, type RefundImpact,
} from "../features/finance/api";
import { Differences } from "../features/finance/Differences";
import { ExpenditureWorkspace } from "../features/finance/Expenditure";
import { CloseWorkspace } from "../features/finance/PeriodClose";
import { FinanceCommandForm, List, Lookup, useFinanceRecord } from "../features/finance/workspace";
import { RefundDraft } from "../features/finance/RefundDraft";
import { AllocationTable, money, PaymentDetails, StatementDetails } from "../features/finance/TraceDetails";

function PaymentLookup({ fetcher, draft }: { fetcher: typeof fetch; draft?: boolean }) {
  const [id, setId] = useState("");
  const { record, error, reload } = useFinanceRecord<PaymentTrace>(fetcher, id ? "/finance/payments/" + encodeURIComponent(id) + "/trace" : null);
  return <section className="panel">
    <Lookup label="原付款 ID" load={value => value === id ? reload() : setId(value)} />
    <ActionError error={error} />
    {id && !record && !error && <p role="status">查詢原付款中…</p>}
    {record && (draft ? <RefundDraft key={record.value.payment_id} fetcher={fetcher} payment={record.value} /> :
      <PaymentDetails trace={record.value} />)}
  </section>;
}

function FinanceWorkspaceNavigation({ current }: { current: "reconciliation" | "refunds" | "revenue" | "close" }) {
  const entries = [
    { key: "reconciliation", href: "#/finance/reconciliation", label: "收款與對帳" },
    { key: "refunds", href: "#/finance/refunds", label: "退款案件" },
    { key: "revenue", href: "#/finance/revenue", label: "收入認列" },
    { key: "close", href: "#/finance/close", label: "月結與匯出" },
    { key: "commissions", href: "#/commissions", label: "獎金調整" },
  ] as const;
  return <nav className="finance-workspace-nav" aria-label="財會工作台">
    {entries.map((entry) => <a key={entry.key} href={entry.href} aria-current={entry.key === current ? "page" : undefined}>{entry.label}</a>)}
  </nav>;
}

export function FinanceReconciliationScreen(props: ScreenProps) {
  const query = new URLSearchParams(props.search);
  // The Windows and Chrome probes pin the plain route word by word, so the full S15.1 page opens beside it.
  if (query.get("view") === "differences") {
    return <>
      <FinanceWorkspaceNavigation current="reconciliation" />
      <Differences fetcher={props.fetcher} item={query.get("item")} />
      <PaymentLookup fetcher={props.fetcher} />
    </>;
  }
  return <ReconciliationQueue {...props} />;
}

function ReconciliationQueue({ fetcher, search }: ScreenProps) {
  const [id, setId] = useState(() => new URLSearchParams(search).get("item") ?? "");
  const path = "/finance/reconciliation-items/" + encodeURIComponent(id);
  const { record, error, reload } = useFinanceRecord<ReconciliationSource>(fetcher, id ? path + "/source" : null);
  const source = record?.value.item.id === id ? record.value : null;
  return <>
    <FinanceWorkspaceNavigation current="reconciliation" />
    <PaymentLookup fetcher={fetcher} />
    <section className="panel">
      <h2>PSP 與銀行差異</h2>
      <List<ReconciliationItem> fetcher={fetcher} path="/finance/reconciliation-items">{items =>
        <table className="m14-table-scroll">
          <thead><tr><th>差異</th><th>應收</th><th>實收</th><th>狀態</th><th>明細</th></tr></thead>
          <tbody>{items.map(row => <tr key={row.id}>
            <td>{row.difference_type}</td><td>{money(row.expected_amount)}</td><td>{money(row.actual_amount)}</td>
            <td>{row.state}</td><td><button onClick={() => row.id === id ? reload() : setId(row.id)}>查看來源</button></td>
          </tr>)}</tbody>
        </table>}
      </List>
      <ActionError error={error} />
      {id && !record && !error && <StatePanel kind="loading" title="查詢差異原始證據中…" />}
      {source && record && <section aria-label="差異原始證據">
        <h3>差異 {source.item.id}</h3>
        <p>狀態 {source.item.state} · 覆核人 {source.item.resolved_by ?? "尚未覆核"}</p>
        {source.resolution_evidence_asset_id && <p>覆核證據 {source.resolution_evidence_asset_id}</p>}
        {source.statement_line ? <StatementDetails line={source.statement_line} /> : <p>無清算來源索引。</p>}
        {source.original_payment && <PaymentDetails trace={source.original_payment} />}
        {source.item.allowed_actions.includes("resolve_reconciliation_item") &&
          <FinanceCommandForm key={`${source.item.id}:${source.item.version}`} draftKey={`resolution:${source.item.id}:${source.item.version}:${record.etag}`} label="儲存差異覆核" run={async (form, key) => {
            const paymentId = String(form.get("payment")).trim();
            await financeRequest(fetcher, path + "/resolution", {
              etag: record.etag, key,
              body: { decision: form.get("decision"), payment_id: paymentId || null, reason_code: form.get("reason"),
                evidence_asset_id: form.get("evidence") },
            });
            reload();
          }}>
            <label>處理方式 <select name="decision">
              <option value="match">配對原付款</option><option value="correct_mapping">修正映射</option>
              <option value="accept_timing">確認期間差</option><option value="reject">拒絕</option>
              <option value="escalate">升級處理</option>
            </select></label>
            <label>原付款 ID（配對時必填） <input name="payment" defaultValue={source.item.payment_id ?? ""} /></label>
            <label>理由代碼 <input name="reason" maxLength={80} required /></label>
            <label>覆核證據 ID <input name="evidence" required /></label>
          </FinanceCommandForm>}
      </section>}
    </section>
  </>;
}

const refundStates: Record<Refund["state"], string> = {
  requested: "已申請", calculated: "已試算", approval_pending: "待獨立覆核", approved: "已核准，待送出",
  submitted: "已送出，待外部結果", confirmed: "外部已確認", failed: "外部失敗",
  reconciliation_required: "外部結果未知，待查原單", accounting_adjusted: "外部成功，已調帳",
  closed: "已結案", rejected: "已拒絕",
};

function RefundDetails({ fetcher, id, trace }: { fetcher: typeof fetch; id: string; trace: boolean }) {
  const path = "/finance/refunds/" + encodeURIComponent(id);
  const { record, error, reload } = useFinanceRecord<RefundImpact | Refund>(fetcher, trace ? path + "/impact" : path);
  const impact = record && "refund" in record.value ? record.value : null;
  const refund = record && ("refund" in record.value ? record.value.refund : record.value);
  const needsLookup = refund && ["submitted", "reconciliation_required", "failed"].includes(refund.state);
  return <section className="panel">
    <h2>退款 {id}</h2>
    <button onClick={reload}>重查進度</button>
    <ActionError error={error} />
    {!refund && !error && <StatePanel kind="loading" title="載入退款中…" />}
    {refund && <>
      <dl>
        <dt>目前進度</dt><dd>{refundStates[refund.state]}</dd>
        <dt>申請／核准金額</dt><dd>{money(refund.requested_amount)} ／ {money(refund.approved_amount)}</dd>
        <dt>製作／核准人</dt><dd>{refund.prepared_by} ／ {refund.approved_by ?? "待核准"}</dd>
        <dt>原付款</dt><dd>{refund.original_payment_id}</dd>
        <dt>外部退款編號／確認時間</dt><dd>{refund.provider_refund_ref ?? "—"} ／ {refund.confirmed_at ?? "待確認"}</dd>
      </dl>
      {refund.state === "submitted" && <StatePanel kind="pending" request={refund.provider_refund_ref ?? id}
        owner={refund.prepared_by} sent="未提供" last="未提供" next="等待 PSP 回執或重查原單" query={reload} />}
      {refund.state === "reconciliation_required" && <StatePanel kind="unknown" request={refund.provider_refund_ref ?? id}
        owner={refund.prepared_by} sent="未提供" last="未提供" guidance="請查核原付款。" query={reload} />}
      {needsLookup && <p><a href="#/operations/jobs">前往作業與事件查原單</a></p>}
      <AllocationTable rows={refund.allocations} />
      {impact && <>
        <p>試算版本 {impact.refund_policy_version} · 制度核定 {impact.policy_status}</p>
        <dl>
          <dt>申請證據</dt><dd>{impact.customer_request_evidence_id}</dd>
          <dt>獨立覆核證據</dt><dd>{impact.approval_evidence_asset_ids.join("、") || "—"}</dd>
          <dt>外退回執</dt><dd>{impact.provider_receipt_asset_id ?? "—"}</dd>
          <dt>退款分配快照</dt><dd>{impact.allocation_snapshot_id ?? "—"}</dd>
        </dl>
        <PaymentDetails trace={impact.source} />
        {impact.journal && <table className="m14-table-scroll">
          <caption>退款調帳 {impact.journal.accounting_date} · {impact.journal.id}</caption>
          <thead><tr><th>科目</th><th>借方</th><th>貸方</th></tr></thead>
          <tbody>{impact.journal.lines.map((line, index) => <tr key={index}>
            <td>{line.account_code}</td><td>{money(line.debit)}</td><td>{money(line.credit)}</td>
          </tr>)}</tbody>
        </table>}
        {refund.confirmed_at && <RefundCommissionLedger fetcher={fetcher} id={id} canAdjust={false} />}
      </>}
      {needsLookup && <p>請先核對原退款結果，無法在此重複送出。</p>}
      {!needsLookup && !refund.allowed_actions.includes("approve_refund") &&
        !(refund.state === "approved" && refund.allowed_actions.includes("execute_refund")) &&
        <p>僅限具備權限且案件已進入覆核或核准階段時操作。</p>}
      {!needsLookup && refund.allowed_actions.includes("approve_refund") && <FinanceCommandForm key={refund.version} draftKey={`approval:${id}:${refund.version}`} label="送出覆核決定"
        impact={form => ({
          subject: `退款 ${id}・原付款 ${refund.original_payment_id}（${money(impact?.source.original_payment ?? null)}）・客戶 ${refund.customer_id}・契約 ${refund.contract_id}`,
          version: refund.version, amount: money(refund.requested_amount),
          effective: form.get("decision") === "approve" ? "核准於覆核成功時生效，實際退款日待 PSP 確認" : "覆核成功時生效",
          consequence: form.get("decision") === "approve"
            ? "核准後進入待執行，尚未退款。PSP 確認成功後才反映調帳與契約權益。"
            : "拒絕本次退款申請，不會送交 PSP。",
        })} run={async (form, key) => {
        await financeRequest(fetcher, path + "/approval", {
          body: { decision: form.get("decision"), reason_code: form.get("reason"), evidence_asset_ids: [form.get("evidence")] },
          key, etag: record.etag,
        });
        reload();
      }}>
        <label>決定 <select name="decision"><option value="approve">核准</option><option value="reject">拒絕</option></select></label>
        <label>理由代碼 <input name="reason" maxLength={80} required /></label>
        <label>覆核證據 ID <input name="evidence" required /></label>
      </FinanceCommandForm>}
      {refund.state === "approved" && refund.allowed_actions.includes("execute_refund") &&
        <FinanceCommandForm label="向 PSP 送出已核准退款" impact={{
          subject: `退款 ${id}・原付款 ${refund.original_payment_id}`, version: refund.version,
          amount: money(refund.approved_amount), effective: "待 PSP 確認", consequence: "向 PSP 提交退款，結果未明前請勿重送",
        }} run={async () => {
          await financeRequest(fetcher, path + "/execution", {
            body: { approval_record_id: id, original_payment_id: refund.original_payment_id,
              provider_idempotency_key: "refund:" + id, last_provider_status: "not_submitted" },
            key: "initial-refund:" + id, etag: record.etag,
          });
          reload();
        }}><p>外部確認後才會反映調帳與契約權益。</p></FinanceCommandForm>}
    </>}
  </section>;
}

export function FinanceRefundScreen({ fetcher, identity, path, template }: ScreenProps) {
  const id = routeParam(path, template);
  const financeRole = !identity || identity.roles.some(role => role === "finance_operator" || role === "finance_checker");
  if (id) return <><FinanceWorkspaceNavigation current="refunds" /><RefundDetails key={id} fetcher={fetcher} id={id} trace={financeRole} /></>;
  return <>
    <FinanceWorkspaceNavigation current="refunds" />
    <IdLookup label="退款 ID" base="/finance/refunds" />
    {(!identity || identity.roles.includes("finance_operator")) && <PaymentLookup fetcher={fetcher} draft />}
    {financeRole && <section className="panel">
      <h2>退款工作佇列</h2>
      <List<Refund> fetcher={fetcher} path="/finance/refunds">{items => <ul>
        {items.map(row => <li key={row.id}><a href={"#/finance/refunds/" + row.id}>{row.id}</a>
          {" · "}{refundStates[row.state]}{" · "}{money(row.requested_amount)}</li>)}
      </ul>}</List>
    </section>}
  </>;
}

function RefundCommissionLedger({ fetcher, id, canAdjust }: { fetcher: typeof fetch; id: string; canAdjust: boolean }) {
  const path = "/commissions/refunds/" + encodeURIComponent(id) + "/trace";
  const { record, error, reload } = useFinanceRecord<CommissionRefundTrace>(fetcher, path);
  return <section aria-label="退款與原獎金明細">
    <h3>原獎金批次與退款調整</h3>
    <ActionError error={error} />
    {!record && !error && <p role="status">查詢原獎金批次中…</p>}
    {record && (!record.value.items.length ? <p>沒有可關聯的原獎金明細。</p> :
      <table className="m14-table-scroll">
        <thead><tr><th>原獎金批次／明細</th><th>原受領人</th><th>擬調整</th><th>調整紀錄</th></tr></thead>
        <tbody>{record.value.items.map(row => <tr key={row.original_entry_id}>
          <td>{row.original_run_id}<br /><a href={"#/commissions/" + row.original_entry_id}>{row.original_entry_id}</a></td>
          <td>{row.original_recipient_id ?? "—"}</td>
          <td>{money(row.proposed_adjustment)}</td>
          <td>{row.adjustment ? <>{row.adjustment.id} · {row.adjustment.state} · {money(row.adjustment.amount)}</> :
            canAdjust && row.proposed_adjustment.amount.startsWith("-") ?
              <FinanceCommandForm label="建立原批次調整" run={async (form, key) => {
                await financeRequest(fetcher, "/commissions/adjustments", {
                  body: { original_entry_id: row.original_entry_id, refund_id: id, attributable_recognition_id: row.recognition_id,
                    adjustment_amount: row.proposed_adjustment, reason_code: form.get("reason"), evidence_asset_id: form.get("evidence") },
                  key,
                });
                reload();
              }}>
                <label>理由代碼 <input name="reason" required maxLength={80} /></label>
                <label>證據 ID <input name="evidence" required /></label>
              </FinanceCommandForm> : "未建立"}</td>
        </tr>)}</tbody>
      </table>)}
  </section>;
}

export function FinanceCommissionsScreen(props: ScreenProps) {
  const [id, setId] = useState("");
  return <>
    <section className="panel">
      <Lookup label="已確認退款 ID" load={setId} />
      {id && <RefundCommissionLedger fetcher={props.fetcher} id={id} canAdjust={!props.identity ||
        props.identity.roles.includes("commission_operator")} />}
    </section>
    <CommissionsScreen {...props} />
  </>;
}

export function FinanceRevenueScreen({ fetcher }: ScreenProps) {
  const [id, setId] = useState("");
  const path = "/finance/revenue-runs/" + encodeURIComponent(id);
  const { record, error, reload } = useFinanceRecord<RevenueRun>(fetcher, id ? path : null);
  return <><FinanceWorkspaceNavigation current="revenue" /><AnalyticsWorkbench fetcher={fetcher} /><section className="panel">
    <h2>期間收入認列</h2>
    <Lookup label="認列批次 ID" load={value => value === id ? reload() : setId(value)} />
    <List<RevenueRun> fetcher={fetcher} path="/finance/revenue-runs">{items => <ul>
      {items.map(row => <li key={row.id}><button onClick={() => row.id === id ? reload() : setId(row.id)}>
        {row.period_start} 至 {row.period_end}</button> · {row.state} · {money(row.recognized_untaxed_total)}</li>)}
    </ul>}</List>
    <ActionError error={error} />
    {record && <>
      <h3>批次 {record.value.id}</h3>
      <p>{record.value.state} · 政策 {record.value.recognition_policy_version} · 未稅認列 {money(record.value.recognized_untaxed_total)}
        {" · "}預收餘額 {money(record.value.deferred_remaining)} · {record.value.entry_count} 筆</p>
      <p>計算 SHA-256 <code>{record.value.calculation_manifest_sha256}</code></p>
      {!!record.value.journal_ids.length && <p>總帳索引 {record.value.journal_ids.join("、")}</p>}
    </>}
  </section></>;
}

export function FinanceCloseScreen({ fetcher, identity, search }: ScreenProps) {
  const query = new URLSearchParams(search);
  // S15.3 shares this route until the registry has one of its own.
  if (query.get("view") === "expenditure") {
    return <ExpenditureWorkspace fetcher={fetcher} identity={identity} tab={query.get("tab")} item={query.get("item")} />;
  }
  return <>
    <FinanceWorkspaceNavigation current="close" />
    <p><a href="#/finance/close?view=expenditure">支出、應付、預算與資產</a></p>
    <CloseWorkspace fetcher={fetcher} identity={identity} period={query.get("period")} />
  </>;
}
