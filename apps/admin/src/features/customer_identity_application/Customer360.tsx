import { isValidElement, type ReactNode, useEffect, useState } from "react";
import type { Customer360 as Customer360Model, SourceSlice, ViewState } from "./types";
import { StatePanel } from "../../shell/states";
import { navigate } from "../../shell/runtime";
import { reviewLabel } from "./labels";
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
  registration_id: "網站收件", registration_version: "資料版本", recorded_at: "結論時間", opened_at: "開立",
};

type Row = Record<string, unknown>;
// The original case, and who may read it. The server decides again when it is opened.
const originals: Array<{ field: string; label: string; roles: string[]; path: (id: string, row: Row, customer: string) => string }> = [
  { field: "registration_id", label: "開啟網站收件", roles: ["cms_operator", "cms_supervisor", "kyc_reviewer", "suitability_reviewer", "internal_auditor", "platform_admin"],
    path: (id, row, customer) => `/customers/${customer}?registration=${id}&version=${row.registration_version}` },
  { field: "submission_id", label: "開啟 KYC 送件", roles: ["kyc_reviewer"], path: id => `/kyc/submissions/${id}` },
  { field: "assessment_id", label: "開啟適合度評估", roles: ["suitability_reviewer"], path: id => `/suitability/assessments/${id}` },
  { field: "entitlement_id", label: "查看契約與權益", roles: ["contract_operator"], path: (_, row) => `/contracts/${row.contract_id}` },
  { field: "refund_id", label: "開啟退款案", roles: ["finance_operator", "finance_checker"], path: id => `/finance/refunds/${id}` },
  { field: "contract_id", label: "查看契約與權益", roles: ["contract_operator"], path: id => `/contracts/${id}` },
  { field: "opportunity_id", label: "開啟業務機會", roles: ["sales", "sales_supervisor"], path: id => `/crm/opportunities/${id}` },
  { field: "case_id", label: "開啟客服案件", roles: ["service_agent", "service_supervisor"], path: id => `/support/${id}` },
];
// Entry points that already select the original question and its source.
const needs = [
  { label: "建立客服需求", path: "/support", roles: ["service_agent"] },
  { label: "建立業務需求", path: "/crm/worklists", roles: ["sales"] },
];

function expired(row: Row) {
  return row.overdue === true || row.recheck_required === true;
}

function valueFor(source: string, name: string, value: unknown): string {
  if (source === "portfolios" && name === "portfolio_reference" && value == null) return "尚未建立";
  if (value == null || value === "") return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (typeof value === "string" && name.endsWith("_at")) return localTime(value);
  if (source === "profile" && value === "awaiting_registration") return "公司承接退回，等待客戶在網站提交資料";
  if (source === "profile" && name === "state") return reviewLabel[value as keyof typeof reviewLabel] ?? String(value);
  return String(value);
}

function SourceDetail({ source, retry, customer, roles }: { source: SourceSlice; retry: () => void; customer: string; roles: string[] }) {
  const isAvailable = source.source_status === "available";
  if (!isAvailable || !source.items) return <StatePanel kind="failed"
    title={source.source_status === "stale" ? "資料過期，請重查來源後再判斷" : "來源暫時失聯，不可解讀為零筆資料"}
    reference={source.error_code ?? source.source} retry={retry} />;
  const items = source.items;
  if (items.length === 0) return <p>此客戶目前沒有此分區的紀錄。</p>;
  const fields = Array.from(new Set(items.flatMap((item) => Object.keys(item)))).filter((field) => Object.hasOwn(fieldLabel, field));
  return <table className="m01-data-table"><caption>{sourceLabel[source.source] ?? source.source}安全摘要</caption><thead><tr>{fields.map((field) => <th key={field}>{fieldLabel[field] ?? field}</th>)}<th>關聯案件</th></tr></thead>
    <tbody>{items.map((item, index) => <tr key={String(item.entitlement_id ?? item.refund_id ?? item.contract_id ?? item.case_id ?? item.delivery_id ?? index)}>{fields.map((field) => <td key={field}>{valueFor(source.source, field, item[field])}
      {field === "state" && item.recheck_required === true && <strong>・網站最新資料尚未核對，不可用於新承接</strong>}
      {field === "state" && item.overdue === true && <strong>・已逾覆核日，資料過期</strong>}</td>)}<td><Original row={item} customer={customer} roles={roles} /></td></tr>)}</tbody>
  </table>;
}

function Original({ row, customer, roles }: { row: Row; customer: string; roles: string[] }) {
  const original = originals.find(item => typeof row[item.field] === "string");
  if (!original) return <>僅供查閱</>;
  if (!original.roles.some(role => roles.includes(role))) return <>須由有權角色開啟</>;
  return <button type="button" onClick={() => navigate(original.path(String(row[original.field]), row, customer))}>{original.label}</button>;
}

// Sales can read a scoped history without access to the joined KYC/finance
// summary. Use the signed-in request and route subject already supplied by
// Customer360Screen. A visible customer or an old owner label is not a grant.
function SalesHistory({ customerId, fetcher }: { customerId: string; fetcher: typeof fetch }) {
  const [allowed, setAllowed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({ customer_id: customerId, limit: "1" });
    void fetcher(`/api/v1/deliveries?${query}`, { cache: "no-store", signal: controller.signal })
      .then(async response => {
        if (response.status !== 200) return;
        const page = await response.json();
        if (!controller.signal.aborted && Array.isArray(page.items) &&
          page.items.every((row: { customer_id: string; adoption_status?: string }) =>
            row.customer_id === customerId && row.adoption_status)) setAllowed(true);
      }).catch(() => { /* No link without a current server grant. */ });
    return () => controller.abort();
  }, [customerId, fetcher]);
  return allowed ? <button type="button"
    onClick={() => navigate(`/deliveries?customer_id=${encodeURIComponent(customerId)}`)}>查看交付與會員回報</button> : null;
}

type CustomerRoute = { customerId: string; fetcher: typeof fetch; identity: { actor_id: string; actor_type: string } };

export function Customer360({
  state,
  onReload,
  onEdit,
  registrationPanel,
  identityPanel,
  roles = [],
}: {
  state: ViewState<Customer360Model>;
  onReload: () => void;
  onEdit: () => void;
  registrationPanel?: ReactNode;
  identityPanel?: ReactNode;
  roles?: string[];
}) {
  const [selectedSource, setSelectedSource] = useState<string | null>(null);
  const [receipt, select] = useState<ActiveReceipt | null>(null);
  if (state.kind === "loading") return <StatePanel kind="loading" title="載入客戶 360" />;
  const route = isValidElement<CustomerRoute>(registrationPanel) ? registrationPanel.props : null;
  const history = roles.includes("sales") && route?.identity?.actor_type === "human" && route.customerId &&
    typeof route.fetcher === "function" && <SalesHistory key={`${route.identity.actor_id}:${route.customerId}`}
      customerId={route.customerId} fetcher={route.fetcher} />;
  if (state.kind === "denied") return <>
    <StatePanel kind="denied" title="無權限查看客戶資料" reference={state.correlationId ?? "契約營運"} />
    {history}
  </>;
  if (state.kind === "error") return <StatePanel kind="failed" title="客戶資料載入失敗" reference={state.problem.correlation_id} retry={onReload} />;
  if (state.kind === "empty") return <StatePanel kind="empty" scope={state.message} updated="未提供" clear={onReload} />;
  if (state.kind === "processing") return <StatePanel kind="pending" request={state.receiptId} owner="契約營運"
    sent="未提供" last="未提供" next="重查客戶資料" query={onReload} />;
  const { customer, sources, identity_review: identity, specialist_handling: specialist } = state.value;
  if (state.kind === "conflict") return <StatePanel kind="changed" viewed={String(customer.version)}
    current={String(state.currentVersion)} differences={<button onClick={onReload}>重讀客戶資料</button>} />;
  if (state.kind === "stale") return <StatePanel kind="failed" title={state.message} reference="客戶資料" retry={onReload}
    previous={{ at: localTime(state.lastSuccessAt), content: customer.display_name }} />;
  const active = sources.find(source => source.source === selectedSource) ?? sources[0];
  const contracts = sources.find(source => source.source === "contracts" && source.source_status === "available");
  const effective = contracts?.items?.filter(item => item.state === "effective") ?? [];
  const profile = sources.find(source => source.source === "profile" && source.source_status === "available")?.items ?? [];
  const website = profile.filter(item => item.kind === "registration");
  const stale = profile.filter(expired);
  const allowed = needs.filter(need => need.roles.some(role => roles.includes(role)));
  return <div className="m01-stack">
    <header className="m01-panel">
      <p className="m01-eyebrow">客戶 360</p>
      <h2>{customer.display_name}</h2>
      <p>{customer.id}・版本 {customer.version}・更新 {localTime(customer.updated_at)}</p>
      <p>原始來源 {customer.original_marketing_attribution_id ?? "未提供"}・維護人 {customer.maintenance_owner_id ?? "未提供"}</p>
      {customer.status === "blocked" ? <p role="status">限制處理中，請聯繫專責單位。</p> : <p>客戶狀態 {customer.status}</p>}
      {specialist && <p role="status"><strong>限制處理中</strong>・部分申辦事項由專責處理，請聯繫專責單位。</p>}
      {website.map(item => <p key={String(item.registration_id)}>網站資料{item.registration_id ? `第 ${item.registration_version} 版` : ""}・{valueFor("profile", "state", item.state)}</p>)}
      {stale.length > 0 && <p role="status"><strong>資料過期</strong>・{stale.length} 項投資資料結論已逾覆核日，或網站最新資料尚未核對。完成前不可用於新承接，請由原流程更新，勿手填。</p>}
      {effective.length > 1 && <p role="status">多契約並行・有效契約 {effective.length} 份，請分別核對期間及權益。</p>}
      {route?.customerId === customer.id && history}
      {isAllowed(customer.allowed_actions, "update_customer") && <button onClick={onEdit}>更正白名單資料</button>}
      <div className="m01-needs"><span>建立具體需求</span>{allowed.length ? allowed.map(need => <button key={need.path} type="button"
        onClick={() => navigate(need.path)}>{need.label}</button>) : <span>須由客服或業務角色依客戶原問題建立</span>}</div>
    </header>
    {identity && (identity.pending || identity.case_ids.length > 0) && <section className="m01-callout" role="status" aria-label="身分疑似重複">
      <strong>身分疑似重複・{identity.pending ? "身分待釐清，已停止本次新承接" : "有另一筆客戶資料待比對"}</strong>
      <p>核定關聯前兩筆資料各自保留，不會自動合併。{identity.case_ids.length ? `覆核案 ${identity.case_ids.join("、")}` : "請洽契約營運或資料覆核人。"}</p>
    </section>}
    {identityPanel}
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
        <SourceDetail source={active} retry={onReload} customer={customer.id} roles={roles} />
      </section>}
    </section>
    <ReceiptContext.Provider value={{ customerId: customer.id, tenantId: customer.tenant_id, receipt, select }}>{registrationPanel}</ReceiptContext.Provider>
  </div>;
}
