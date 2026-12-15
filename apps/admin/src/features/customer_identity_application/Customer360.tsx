import { type ReactNode, useState } from "react";
import type { Customer360 as Customer360Model, SourceSlice, ViewState } from "./types";
import { StatePanel } from "../../shell/states";
import { isAllowed, localTime, ReceiptContext, type ActiveReceipt } from "./viewState";

const sourceLabel: Record<string, string> = {
  contracts: "契約與權益", profile: "投資 Profile", portfolios: "Portfolio", signals: "訊號與研究交付",
  opportunities: "業務機會", services: "服務與客服", finance: "財務摘要",
};

const fieldLabel: Record<string, string> = {
  contract_id: "契約", application_id: "申請", state: "狀態", effective_at: "生效", terminated_at: "終止",
  service_count: "服務數", kind: "類型", submission_id: "KYC 送件", assessment_id: "適合度評估",
  form_version: "表單版本", questionnaire_version: "問卷版本", rule_version: "規則版本", next_review_due_at: "下次覆核",
  entitlement_id: "權益", service_code: "服務代碼", valid_until: "有效至", portfolio_reference: "Portfolio 引用",
  delivery_id: "交付", publication_id: "發布", channel: "渠道", accepted_at: "受理", delivered_at: "交付",
  opportunity_id: "商機", type: "類型", due_at: "到期", owner_id: "負責人", case_id: "案件", category: "分類",
  priority: "優先序", assignee_id: "承辦人", payment_id: "收款", refund_id: "退款", currency: "幣別",
};

function valueFor(source: string, name: string, value: unknown): string {
  if (source === "portfolios" && name === "portfolio_reference" && value == null) return "尚未建立";
  if (value == null || value === "") return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (typeof value === "string" && name.endsWith("_at")) return localTime(value);
  return String(value);
}

function SourceDetail({ source, retry }: { source: SourceSlice; retry: () => void }) {
  const isAvailable = source.source_status === "available";
  if (!isAvailable || !source.items) return <StatePanel kind="failed"
    title={source.source_status === "stale" ? "資料過期，請重查來源後再判斷" : "來源暫時失聯，不可解讀為零筆資料"}
    reference={source.error_code ?? source.source} retry={retry} />;
  const items = source.items;
  if (items.length === 0) return <p>此客戶目前沒有此分區的紀錄。</p>;
  const fields = Array.from(new Set(items.flatMap((item) => Object.keys(item)))).filter((field) => Object.hasOwn(fieldLabel, field));
  return <table className="m01-data-table"><caption>{sourceLabel[source.source] ?? source.source}安全摘要</caption><thead><tr>{fields.map((field) => <th key={field}>{fieldLabel[field] ?? field}</th>)}</tr></thead>
    <tbody>{items.map((item, index) => <tr key={String(item.entitlement_id ?? item.refund_id ?? item.contract_id ?? item.case_id ?? item.delivery_id ?? index)}>{fields.map((field) => <td key={field}>{valueFor(source.source, field, item[field])}</td>)}</tr>)}</tbody>
  </table>;
}

export function Customer360({
  state,
  onReload,
  onEdit,
  registrationPanel,
}: {
  state: ViewState<Customer360Model>;
  onReload: () => void;
  onEdit: () => void;
  registrationPanel?: ReactNode;
}) {
  const [selectedSource, setSelectedSource] = useState<string | null>(null);
  const [receipt, select] = useState<ActiveReceipt | null>(null);
  if (state.kind === "loading") return <StatePanel kind="loading" title="載入客戶 360" />;
  if (state.kind === "denied") return <StatePanel kind="denied" title="無權限查看客戶資料" reference={state.correlationId ?? "契約營運"} />;
  if (state.kind === "error") return <StatePanel kind="failed" title="客戶資料載入失敗" reference={state.problem.correlation_id} retry={onReload} />;
  if (state.kind === "empty") return <StatePanel kind="empty" scope={state.message} updated="未提供" clear={onReload} />;
  if (state.kind === "processing") return <StatePanel kind="pending" request={state.receiptId} owner="契約營運"
    sent="未提供" last="未提供" next="重查客戶資料" query={onReload} />;
  const { customer, sources } = state.value;
  if (state.kind === "conflict") return <StatePanel kind="changed" viewed={String(customer.version)}
    current={String(state.currentVersion)} differences={<button onClick={onReload}>重讀客戶資料</button>} />;
  if (state.kind === "stale") return <StatePanel kind="failed" title={state.message} reference="客戶資料" retry={onReload}
    previous={{ at: localTime(state.lastSuccessAt), content: customer.display_name }} />;
  const active = sources.find(source => source.source === selectedSource) ?? sources[0];
  const contracts = sources.find(source => source.source === "contracts" && source.source_status === "available");
  const effective = contracts?.items?.filter(item => item.state === "effective") ?? [];
  return <div className="m01-stack">
    <header className="m01-panel">
      <p className="m01-eyebrow">客戶 360</p>
      <h2>{customer.display_name}</h2>
      <p>{customer.id}・版本 {customer.version}・更新 {localTime(customer.updated_at)}</p>
      <p>原始來源 {customer.original_marketing_attribution_id ?? "未提供"}・維護人 {customer.maintenance_owner_id ?? "未提供"}</p>
      {customer.status === "blocked" ? <p role="status">限制處理中，請聯繫專責單位。</p> : <p>客戶狀態 {customer.status}</p>}
      {effective.length > 1 && <p role="status">多契約並行・有效契約 {effective.length} 份，請分別核對期間及權益。</p>}
      {isAllowed(customer.allowed_actions, "update_customer") && <button onClick={onEdit}>更正白名單資料</button>}
    </header>
    <section aria-labelledby="source-summary" className="m01-panel"><h2 id="source-summary">依權限可查看的服務與案件</h2>
      {!sources.length && <p>目前角色只能查看客戶基本摘要，沒有額外的業務分區授權。</p>}
      <div className="m01-source-grid">
        {sources.map(source => <article key={source.source} aria-label={sourceLabel[source.source]}>
          <h3>{sourceLabel[source.source]}</h3>
          <p>上次成功 {localTime(source.last_success_at)}</p>
          <button onClick={() => setSelectedSource(source.source)} aria-pressed={active === source}>
            {source.source_status === "available" && source.items ? `查看實際摘要（${source.items.length}）`
              : source.source_status === "stale" ? "資料過期・查看影響" : "來源暫時失聯・查看詳情"}
          </button>
        </article>)}
      </div>
      {active && <section className="m01-source-detail" aria-live="polite">
        <h3>{sourceLabel[active.source]}</h3>
        <SourceDetail source={active} retry={onReload} />
      </section>}
    </section>
    <ReceiptContext.Provider value={{ customerId: customer.id, tenantId: customer.tenant_id, receipt, select }}>{registrationPanel}</ReceiptContext.Provider>
  </div>;
}
