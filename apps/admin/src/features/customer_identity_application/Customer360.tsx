import React, { type ReactNode, useState } from "react";
import type { Customer360 as Customer360Model, SourceSlice, ViewState } from "./types";
import { isAllowed } from "./viewState";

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
  return String(value);
}

function SourceDetail({ source }: { source: SourceSlice }) {
  const isAvailable = source.source_status === "available";
  if (!isAvailable) return <p role="alert">來源暫時失聯；不可解讀為零筆資料。{source.error_code && `（${source.error_code}）`}</p>;
  const items = source.items ?? [];
  if (items.length === 0) return <p>此客戶目前沒有此分區的紀錄。</p>;
  const fields = Array.from(new Set(items.flatMap((item) => Object.keys(item)))).filter((field) => field !== "_as_of");
  return <table className="m01-data-table"><caption>{sourceLabel[source.source] ?? source.source}安全摘要</caption><thead><tr>{fields.map((field) => <th key={field}>{fieldLabel[field] ?? field}</th>)}</tr></thead>
    <tbody>{items.map((item, index) => <tr key={String(item.id ?? item.contract_id ?? item.case_id ?? item.delivery_id ?? index)}>{fields.map((field) => <td key={field}>{valueFor(source.source, field, item[field])}</td>)}</tr>)}</tbody>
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
  if (state.kind === "loading") return <main aria-busy="true"><p role="status">正在載入客戶 360…</p></main>;
  if (state.kind === "denied") return <main><h1>無權限</h1><p>此資源不存在或不在你的授權範圍。</p></main>;
  if (state.kind === "error") return <main><h1>資料載入失敗</h1><p role="alert">{state.problem.code}（{state.problem.correlation_id}）</p><button onClick={onReload}>重試</button></main>;
  if (state.kind === "empty") return <main><p>{state.message}</p></main>;
  if (state.kind === "processing") return <main><p role="status">背景處理中，收據：{state.receiptId}</p></main>;
  const model = state.value;
  return <main className="m01-stack">
    {state.kind === "conflict" && <aside role="alert"><strong>版本衝突</strong><p>{state.message} 伺服器版本：{state.currentVersion}</p><button onClick={onReload}>重載並比較</button></aside>}
    {state.kind === "stale" && <aside role="status"><strong>部分資料已過期</strong><p>{state.message}</p></aside>}
    <header className="m01-panel"><p className="m01-eyebrow">Customer 360</p><h1>{model.customer.display_name}</h1><p>{model.customer.id} · {model.customer.status}</p>
      <button disabled={!isAllowed(model.customer.allowed_actions, "update_customer")} title={!isAllowed(model.customer.allowed_actions, "update_customer") ? "目前角色或狀態不允許更正" : undefined} onClick={onEdit}>更正白名單資料</button>
    </header>
    <section aria-labelledby="source-summary" className="m01-panel"><h2 id="source-summary">依權限可查看的服務與案件</h2>
      {model.sources.length === 0 ? <p>目前角色只能查看客戶基本摘要；沒有額外的業務分區授權。</p> : <>
        <div className="m01-source-grid">{model.sources.map((source) => <article key={source.source} aria-label={sourceLabel[source.source] ?? source.source}><h3>{sourceLabel[source.source] ?? source.source}</h3><p>來源狀態：{source.source_status}</p><p>上次成功：{source.last_success_at ? new Date(source.last_success_at).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" }) : "尚無"}</p>
          <button onClick={() => setSelectedSource(source.source)} aria-pressed={(model.sources.find((item) => item.source === selectedSource) ?? model.sources[0])?.source === source.source}>查看實際摘要（{source.items?.length ?? 0}）</button></article>)}</div>
        {(() => { const active = model.sources.find((source) => source.source === selectedSource) ?? model.sources[0]; return active ? <section className="m01-source-detail" aria-live="polite"><h3>{sourceLabel[active.source] ?? active.source}</h3><SourceDetail source={active} /></section> : null; })()}
      </>}
    </section>
    {registrationPanel}
  </main>;
}
