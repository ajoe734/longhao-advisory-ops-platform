import { type FormEvent, useState } from "react";
import { StatePanel } from "../../shell/states";
import { localTime } from "./viewState";
import type { Customer, ViewState } from "./types";

export interface SearchFilters { customerNumber: string; name: string; phoneTail: string; }

export function CustomerSearch({ state, onSearch, onOpen }: {
  state: ViewState<Customer[]>;
  onSearch: (filters: SearchFilters) => void;
  onOpen: (customerId: string) => void;
}) {
  const [filters, setFilters] = useState<SearchFilters>({ customerNumber: "", name: "", phoneTail: "" });
  const retry = () => onSearch({ ...filters });
  const clear = () => {
    const empty = { customerNumber: "", name: "", phoneTail: "" };
    setFilters(empty);
    onSearch(empty);
  };
  const submit = (event: FormEvent) => { event.preventDefault(); retry(); };
  return <section aria-labelledby="customer-search-title" className="m01-panel">
    <h1 id="customer-search-title">客戶搜尋</h1>
    <form onSubmit={submit} className="m01-search-grid" aria-describedby="customer-search-help">
      <p id="customer-search-help">結果只顯示遮罩資料；搜尋範圍由伺服器授權決定。</p>
      <label>客戶編號<input value={filters.customerNumber} onChange={event => setFilters({ ...filters, customerNumber: event.target.value })} /></label>
      <label>姓名<input value={filters.name} onChange={event => setFilters({ ...filters, name: event.target.value })} /></label>
      <label>電話末四碼<input inputMode="numeric" maxLength={4} value={filters.phoneTail} onChange={event => setFilters({ ...filters, phoneTail: event.target.value.replace(/\D/g, "") })} /></label>
      <button type="submit">搜尋</button>
    </form>
    <Results state={state} onOpen={onOpen} retry={retry} clear={clear} />
  </section>;
}

function Results({ state, onOpen, retry, clear }: {
  state: ViewState<Customer[]>; onOpen: (id: string) => void; retry: () => void; clear: () => void;
}) {
  if (state.kind === "loading") return <StatePanel kind="loading" title="載入客戶清單" />;
  if (state.kind === "empty") return <StatePanel kind="empty" scope={state.message} updated="未提供" clear={clear} />;
  if (state.kind === "denied") return <StatePanel kind="denied" title="無權限查看搜尋結果" reference={state.correlationId ?? "契約營運"} />;
  if (state.kind === "error") return <StatePanel kind="failed" title="客戶清單載入失敗" reference={state.problem.correlation_id} retry={retry} />;
  if (state.kind === "processing") return <StatePanel kind="pending" request={state.receiptId}
    owner="契約營運" sent="未提供" last="未提供" next="重查清單" query={retry} />;
  if (state.kind !== "ready") return <StatePanel kind="failed" title={state.message} reference="客戶清單" retry={retry} />;
  const rows = state.value;
  return <div className="m01-table-scroll"><table><caption>授權範圍內的客戶</caption><thead><tr><th scope="col">客戶</th><th scope="col">狀態</th><th scope="col">聯絡</th><th scope="col">更新時間</th><th scope="col">操作</th></tr></thead>
    <tbody>{rows.map(customer => <tr key={customer.id}><th scope="row">{customer.display_name}<small>{customer.id}</small></th><td>{customer.status}</td><td>{customer.masked_email ?? customer.masked_phone ?? "未提供"}</td><td>{localTime(customer.updated_at)}</td><td><button onClick={() => onOpen(customer.id)}>開啟</button></td></tr>)}</tbody></table></div>;
}
