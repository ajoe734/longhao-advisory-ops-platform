import React from "react";
import type { Application, Page, ViewState } from "./types";

export function ApplicationQueue({ state, onOpen, onReload, pageNumber, onNextPage, onPreviousPage }: {
  state: ViewState<Page<Application>>;
  onOpen: (applicationId: string) => void;
  onReload: () => void;
  pageNumber: number;
  onNextPage: (cursor: string) => void;
  onPreviousPage: (() => void) | null;
}) {
  if (state.kind === "loading") return <main aria-busy="true"><p role="status">申請佇列載入中…</p></main>;
  if (state.kind === "denied") return <main><h1>無權限</h1><p>此佇列只會回傳已授權租戶內的申請。</p></main>;
  if (state.kind === "error") return <main><h1>資料載入失敗</h1><p role="alert">{state.problem.code}（{state.problem.correlation_id}）</p><button onClick={onReload}>重試</button></main>;
  if (state.kind === "empty") return <main><p>{state.message}</p></main>;
  if (state.kind === "processing") return <main><p role="status">背景處理中，收據：{state.receiptId}</p></main>;
  const page = state.value;
  return <section className="m01-panel" aria-labelledby="application-queue-title">
    {state.kind === "stale" && <p role="status">{state.message}<button onClick={onReload}>重新整理</button></p>}
    {state.kind === "conflict" && <p role="alert">{state.message}<button onClick={onReload}>重載</button></p>}
    <h1 id="application-queue-title">申請佇列</h1>
    <p>截至 {new Date(page.as_of).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" })}；共 {page.total_estimate ?? page.items.length} 筆。</p>
    <table>
      <thead><tr><th>客戶</th><th>狀態</th><th>KYC</th><th>適合度</th><th>業務放行</th><th>開啟</th></tr></thead>
      <tbody>{page.items.map((application) => (
        <tr key={application.id}>
          <td>{application.customer_id}</td><td>{application.state}</td><td>{application.kyc_status}</td>
          <td>{application.suitability_status}</td><td>{application.business_clearance}</td>
          <td><button onClick={() => onOpen(application.id)}>查看審查</button></td>
        </tr>
      ))}</tbody>
    </table>
    <nav aria-label="申請佇列分頁">
      <span>第 {pageNumber} 頁</span>
      {onPreviousPage && <button onClick={onPreviousPage}>上一頁</button>}
      {page.next_cursor && <button onClick={() => onNextPage(page.next_cursor!)}>下一頁</button>}
    </nav>
  </section>;
}
