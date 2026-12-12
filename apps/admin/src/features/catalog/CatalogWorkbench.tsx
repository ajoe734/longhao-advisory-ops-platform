import type { PortfolioCatalogRecord, ReviewAction, ViewState } from "./types";

const LABEL: Record<string, string> = {
  pending_product: "待產品核對",
  pending_research: "待研究核對",
  pending_compliance: "待法遵核准",
  approved: "已核准上架",
  changes_requested: "已退修",
  paused: "已暫停",
  quarantined: "來源／績效隔離",
  product_verified: "產品核對完成",
  research_verified: "研究核對完成",
  compliance_approved: "法遵核准上架",
  request_changes: "退回補正",
  pause: "暫停上架",
};

export function CatalogWorkbench({ state, onReview, onReload }: {
  state: ViewState<PortfolioCatalogRecord[]>;
  onReview: (record: PortfolioCatalogRecord, action: ReviewAction) => void;
  onReload: () => void;
}) {
  if (state.kind === "loading") return <p role="status">載入模型 Portfolio 型錄中…</p>;
  if (state.kind === "empty") return <section className="panel"><h3>尚無可檢視型錄</h3><p>{state.message}</p><button onClick={onReload}>重新載入</button></section>;
  if (state.kind === "denied") return <p role="alert">沒有此型錄工作區權限。{state.correlationId && ` 追蹤碼：${state.correlationId}`}</p>;
  if (state.kind === "error") return <section className="panel error" role="alert"><h3>型錄讀取失敗</h3><p>{state.problem.code}：{state.problem.detail}</p><button onClick={onReload}>重試</button></section>;
  if (state.kind === "conflict") return <section className="panel notice" role="alert"><p>{state.message}（目前版本 {state.currentVersion}）</p><button onClick={onReload}>重新載入</button></section>;
  return <section aria-labelledby="portfolio-catalog-title" className="catalog-workbench">
    <header className="catalog-header">
      <div><p className="eyebrow">UX4-02 · Pantheon adapter</p><h1 id="portfolio-catalog-title">模型 Portfolio Catalog</h1></div>
      <button onClick={onReload}>重新載入</button>
    </header>
    <p className="catalog-boundary">僅保存 Pantheon 來源快照與上架審查；本系統不能修改交易、不能將投資公司 Pool 視為會員資產，也沒有代客下單按鈕。</p>
    <div className="catalog-table-scroll"><table className="data">
      <caption>法人、Pool、Agent、Portfolio、風險／績效及上架狀態</caption>
      <thead><tr><th scope="col">Portfolio</th><th scope="col">Agent／Pool 法人</th><th scope="col">風險／績效來源時間</th><th scope="col">狀態</th><th scope="col">已上架版本</th><th scope="col">操作</th></tr></thead>
      <tbody>{state.value.map((record) => <tr key={record.id}>
        <th scope="row">{record.portfolio_name}<small>{record.strategy_category} · {record.market} · 快照 v{record.snapshot_version}</small></th>
        <td>{record.agent_ref}<small>{record.pool_ref} · {record.pool_legal_entity_name}</small></td>
        <td>{formatTime(record.risk_as_of)}<small>績效至 {formatTime(record.performance_as_of)} · {record.performance_verified ? "已驗證" : "未驗證"}</small></td>
        <td><strong>{LABEL[record.listing_state] ?? record.listing_state}</strong>{record.integrity_codes.length > 0 && <small className="catalog-danger">{record.integrity_codes.join("、")}</small>}</td>
        <td>{record.published_listing_version ? `v${record.published_listing_version}` : "尚未上架"}</td>
        <td><div className="catalog-actions">{record.allowed_actions.map((action) => <button key={action} onClick={() => onReview(record, action)}>{LABEL[action]}</button>)}</div></td>
      </tr>)}</tbody>
    </table></div>
  </section>;
}

function formatTime(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-TW", { timeZone: "Asia/Taipei" });
}
