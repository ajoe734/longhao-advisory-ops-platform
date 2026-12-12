import React from "react";
import type { AccountingExport, Page, PeriodClose, Refund, RevenueRun, ViewState } from "./types";

function StateMessage<T>({ state, noun }: { state: ViewState<Page<T>>; noun: string }) {
  if (state.kind === "loading") return <p role="status">正在載入{noun}…</p>;
  if (state.kind === "denied") return <p role="alert">沒有權限讀取{noun}。</p>;
  if (state.kind === "error") return <p role="alert">{state.problem.code}（{state.problem.correlation_id}）</p>;
  if (state.kind === "empty") return <p role="status">{state.message}</p>;
  if (state.kind === "processing") return <p role="status">背景處理中，收據：{state.receiptId}</p>;
  return null;
}

function pageOf<T>(state: ViewState<Page<T>>): Page<T> | null {
  return state.kind === "ready" || state.kind === "stale" || state.kind === "conflict" ? state.value : null;
}

function CursorPager<T>({ label, page, pageNumber, onNextPage, onPreviousPage }: {
  label: string;
  page: Page<T>;
  pageNumber: number;
  onNextPage: (cursor: string, asOf: string) => void;
  onPreviousPage: (() => void) | null;
}) {
  return <nav aria-label={`${label}分頁`}>
    <p role="status">第 {pageNumber} 頁；資料快照：{page.as_of}{page.total_estimate != null ? `；約 ${page.total_estimate} 筆` : ""}</p>
    <button disabled={!onPreviousPage} onClick={() => onPreviousPage?.()}>上一頁</button>
    <button disabled={!page.next_cursor} onClick={() => page.next_cursor && onNextPage(page.next_cursor, page.as_of)}>下一頁</button>
  </nav>;
}

export function RefundList({ state, onOpen, onReload, pageNumber, onNextPage, onPreviousPage }: {
  state: ViewState<Page<Refund>>;
  onOpen: (id: string) => void;
  onReload: () => void;
  pageNumber: number;
  onNextPage: (cursor: string, asOf: string) => void;
  onPreviousPage: (() => void) | null;
}) {
  const page = pageOf(state);
  return <section className="m14-panel" aria-labelledby="refund-list-title">
    <h1 id="refund-list-title">退款佇列</h1><StateMessage state={state} noun="退款佇列" />
    {state.kind === "stale" && <p role="status">{state.message}<button onClick={onReload}>重新整理</button></p>}
    {page && <table><thead><tr><th>申請</th><th>狀態</th><th>金額</th><th>原付款</th><th>開啟</th></tr></thead><tbody>{page.items.map((refund) => <tr key={refund.id}><td>{refund.created_at}</td><td>{refund.state}</td><td>{refund.requested_amount.amount} {refund.requested_amount.currency}</td><td>{refund.original_payment_id}</td><td><button onClick={() => onOpen(refund.id)}>查看退款</button></td></tr>)}</tbody></table>}
    {page && <CursorPager label="退款佇列" page={page} pageNumber={pageNumber} onNextPage={onNextPage} onPreviousPage={onPreviousPage} />}
  </section>;
}

export function RevenueRunList({ state, onReload, pageNumber, onNextPage, onPreviousPage }: {
  state: ViewState<Page<RevenueRun>>;
  onReload: () => void;
  pageNumber: number;
  onNextPage: (cursor: string, asOf: string) => void;
  onPreviousPage: (() => void) | null;
}) {
  const page = pageOf(state);
  return <section className="m14-panel" aria-labelledby="revenue-list-title">
    <h1 id="revenue-list-title">收入認列批次</h1><StateMessage state={state} noun="收入認列批次" />
    {state.kind === "stale" && <p role="status">{state.message}<button onClick={onReload}>重新整理</button></p>}
    {page && <table><thead><tr><th>期間</th><th>狀態</th><th>已認列</th><th>遞延餘額</th><th>例外</th></tr></thead><tbody>{page.items.map((run) => <tr key={run.id}><td>{run.period_start} ～ {run.period_end}</td><td>{run.state}</td><td>{run.recognized_untaxed_total.amount} {run.recognized_untaxed_total.currency}</td><td>{run.deferred_remaining.amount} {run.deferred_remaining.currency}</td><td>{run.exception_count}</td></tr>)}</tbody></table>}
    {page && <CursorPager label="收入認列批次" page={page} pageNumber={pageNumber} onNextPage={onNextPage} onPreviousPage={onPreviousPage} />}
  </section>;
}

export function CloseReadinessList({
  exportsState, closesState, onReload,
  exportPageNumber, closePageNumber, onNextExportPage, onPreviousExportPage, onNextClosePage, onPreviousClosePage,
}: {
  exportsState: ViewState<Page<AccountingExport>>;
  closesState: ViewState<Page<PeriodClose>>;
  onReload: () => void;
  exportPageNumber: number;
  closePageNumber: number;
  onNextExportPage: (cursor: string, asOf: string) => void;
  onPreviousExportPage: (() => void) | null;
  onNextClosePage: (cursor: string, asOf: string) => void;
  onPreviousClosePage: (() => void) | null;
}) {
  const exports = pageOf(exportsState);
  const closes = pageOf(closesState);
  return <>
    <section className="m14-panel" aria-labelledby="accounting-export-list-title">
      <h1 id="accounting-export-list-title">會計匯出</h1><StateMessage state={exportsState} noun="會計匯出" />
      {exportsState.kind === "stale" && <p role="status">{exportsState.message}<button onClick={onReload}>重新整理</button></p>}
      {exports && <table><thead><tr><th>期間</th><th>狀態</th><th>借方</th><th>貸方</th><th>回執</th></tr></thead><tbody>{exports.items.map((item) => <tr key={item.id}><td>{item.period_start} ～ {item.period_end}</td><td>{item.state}</td><td>{item.debit_total.amount} {item.debit_total.currency}</td><td>{item.credit_total.amount} {item.credit_total.currency}</td><td>{item.acknowledgement_ref ?? "尚無"}</td></tr>)}</tbody></table>}
      {exports && <CursorPager label="會計匯出" page={exports} pageNumber={exportPageNumber} onNextPage={onNextExportPage} onPreviousPage={onPreviousExportPage} />}
    </section>
    <section className="m14-panel" aria-labelledby="period-close-list-title">
      <h1 id="period-close-list-title">關帳就緒狀態</h1><StateMessage state={closesState} noun="關帳就緒狀態" />
      {closesState.kind === "stale" && <p role="status">{closesState.message}<button onClick={onReload}>重新整理</button></p>}
      {closes && <table><thead><tr><th>期間</th><th>狀態</th><th>收入批次</th><th>會計匯出</th><th>未解對帳</th></tr></thead><tbody>{closes.items.map((close) => <tr key={close.close_key}><td>{close.period_start} ～ {close.period_end}</td><td>{close.state}</td><td>{close.revenue_run_ids.length}</td><td>{close.accounting_export_ids.length}</td><td>{close.unresolved_reconciliation_count}</td></tr>)}</tbody></table>}
      {closes && <CursorPager label="關帳就緒狀態" page={closes} pageNumber={closePageNumber} onNextPage={onNextClosePage} onPreviousPage={onPreviousClosePage} />}
    </section>
  </>;
}
