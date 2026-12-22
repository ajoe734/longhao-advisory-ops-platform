import { StatePanel } from "../../shell/states";
import { navigate } from "../../shell/runtime";
import { localTime } from "./viewState";
import type { Application, Page, ViewState } from "./types";

export function ApplicationQueue({ state, onOpen, onReload, pageNumber, onNextPage, onPreviousPage }: {
  state: ViewState<Page<Application>>;
  onOpen: (applicationId: string) => void;
  onReload: () => void;
  pageNumber: number;
  onNextPage: (cursor: string) => void;
  onPreviousPage: (() => void) | null;
}) {
  if (state.kind === "loading") return <StatePanel kind="loading" title="載入申請佇列" />;
  if (state.kind === "denied") return <StatePanel kind="denied" title="無權限查看申請佇列" reference={state.correlationId ?? "契約營運"} />;
  if (state.kind === "error") return <StatePanel kind="failed" title="申請佇列載入失敗" reference={state.problem.correlation_id} retry={onReload} />;
  if (state.kind === "empty") return <StatePanel kind="empty" scope={state.message} updated="未提供" clear={onPreviousPage ?? onReload} />;
  if (state.kind === "processing") return <StatePanel kind="pending" request={state.receiptId} owner="契約營運"
    sent="未提供" last="未提供" next="重查申請佇列" query={onReload} />;
  if (state.kind !== "ready") return <StatePanel kind="failed" title={state.message} reference="申請佇列" retry={onReload} />;
  const page = state.value;
  return <section className="m01-panel" aria-labelledby="application-queue-title">
    <h1 id="application-queue-title">申請佇列</h1>
    <p>截至 {localTime(page.as_of)}；共 {page.total_estimate ?? page.items.length} 筆。</p>
    <div className="m01-table-scroll"><table>
      <thead><tr><th>客戶</th><th>狀態</th><th>KYC</th><th>適合度</th><th>業務放行</th><th>開啟</th></tr></thead>
      <tbody>{page.items.map((application) => (
        <tr key={application.id}>
          <td>{application.customer_id}</td><td>{application.state}</td><td>{application.kyc_status}</td>
          <td>{application.suitability_status}</td><td>{application.business_clearance}</td>
          <td>
            <button onClick={() => onOpen(application.id)}>查看審查</button>
            <button onClick={() => navigate(`/customers/${encodeURIComponent(application.customer_id)}`)}>客戶 360</button>
          </td>
        </tr>
      ))}</tbody>
    </table></div>
    <nav aria-label="申請佇列分頁">
      <span>第 {pageNumber} 頁</span>
      {onPreviousPage && <button onClick={onPreviousPage}>上一頁</button>}
      {page.next_cursor && <button onClick={() => onNextPage(page.next_cursor!)}>下一頁</button>}
    </nav>
  </section>;
}
