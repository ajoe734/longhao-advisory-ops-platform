import { Fragment, useEffect, useRef, useState } from "react";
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

type ReviewStatus =
  | { kind: "pending" }
  | { kind: "unconfirmed"; version: number; action: ReviewAction };

export function CatalogWorkbench({ state, onReview, onReload }: {
  state: ViewState<PortfolioCatalogRecord[]>;
  onReview: (record: PortfolioCatalogRecord, action: ReviewAction) => void | Promise<void>;
  onReload: () => void;
}) {
  // Claim the row before onReview can open a prompt or React can commit disabled.
  const reviews = useRef(new Map<string, ReviewStatus>());
  const [statuses, setStatuses] = useState<ReadonlyMap<string, ReviewStatus>>(() => new Map());
  useEffect(() => {
    const active = reviews.current;
    return () => active.clear();
  }, []);

  function reviewActions(record: PortfolioCatalogRecord) {
    const key = `${record.tenant_id}:${record.id}`;
    const status = statuses.get(key);
    const pending = status?.kind === "pending";

    async function submit(action: ReviewAction) {
      const active = reviews.current;
      if (active.get(key)?.kind === "pending" || !record.allowed_actions.includes(action)) return;
      active.set(key, { kind: "pending" });
      setStatuses(new Map(active));
      let failure: ReviewStatus | undefined;
      try {
        await onReview(record, action);
      } catch {
        // The screen handles API errors. An unexpected rejection cannot confirm a decision.
        failure = { kind: "unconfirmed", version: record.version, action };
      } finally {
        if (active.delete(key)) {
          if (failure) active.set(key, failure);
          setStatuses(new Map(active));
        }
      }
    }

    return <div className="catalog-actions">
      {record.allowed_actions.map(action => <button key={action} type="button" disabled={pending}
        onClick={() => submit(action)}>{LABEL[action]}</button>)}
      {pending && record.allowed_actions.length > 0 && <span role="status">審查處理中…</span>}
      {status?.kind === "unconfirmed" && status.version === record.version && record.allowed_actions.includes(status.action) &&
        <span role="alert">無法確認審查結果，請重新載入核對。</span>}
    </div>;
  }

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
      <thead><tr><th scope="col">Portfolio</th><th scope="col">Agent／Pool 法人</th><th scope="col">風險／績效來源時間</th><th scope="col">狀態</th><th scope="col">目前上架版本</th><th scope="col">操作</th></tr></thead>
      <tbody>{state.value.map((record) => <Fragment key={record.id}><tr>
        <th scope="row">{record.portfolio_name}<small>{record.strategy_category} · {record.market} · 快照 v{record.snapshot_version}</small></th>
        <td>{record.agent_ref}<small>{record.pool_ref} · {record.pool_legal_entity_name}</small></td>
        <td>{formatTime(record.risk_as_of)}<small>績效至 {formatTime(record.performance_as_of)} · {record.performance_verified ? "已驗證" : "未驗證"}</small></td>
        <td><strong>{record.listing_state === "approved" && record.published_listing_version !== record.snapshot_version
          ? "已核准・非現行上架" : LABEL[record.listing_state]}</strong>{record.integrity_codes.length > 0 && <small className="catalog-danger">{record.integrity_codes.join("、")}</small>}</td>
        <td>{record.published_listing_version ? `v${record.published_listing_version}` : "尚未上架"}</td>
        <td>{reviewActions(record)}</td>
      </tr>
      <tr><td colSpan={6}><CatalogReviewEvidence record={record} /></td></tr></Fragment>)}</tbody>
    </table></div>
  </section>;
}

const RISK_LABEL: Record<string, string> = { low: "低", moderate: "中", high: "高", very_high: "極高" };
const percent = new Intl.NumberFormat("zh-TW", { style: "percent", maximumFractionDigits: 2 });

function CatalogReviewEvidence({ record }: { record: PortfolioCatalogRecord }) {
  return <details>
    <summary>核對來源、績效與對客說明</summary>
    <dl>
      <dt>來源事件時間</dt><dd>{formatTime(record.source_occurred_at)}</dd>
      <dt>核對來源快照 SHA-256</dt><dd><code>{record.source_snapshot_sha256}</code></dd>
      <dt>風險等級</dt><dd>{RISK_LABEL[record.risk_level] ?? record.risk_level}・{formatTime(record.risk_as_of)}</dd>
      <dt>績效期間</dt><dd>{formatTime(record.performance_period_start)} 至 {formatTime(record.performance_period_end)}</dd>
      <dt>來源報酬</dt><dd>{record.performance_return_bps == null ? "未提供" : percent.format(record.performance_return_bps / 10_000)}
        ・{record.performance_verified ? "已驗證" : "未驗證"}・{formatTime(record.performance_as_of)}</dd>
      <dt>說明與風險揭露版次</dt><dd>{record.description_version}・{record.risk_disclosure_version}</dd>
      <dt>對客說明</dt><dd>{record.client_description}</dd>
    </dl>
    <ul aria-label="來源引用">{Object.entries(record.source_refs).map(([kind, source]) => <li key={kind}>
      {kind}・{source ? <>{source.system}／{source.kind}／{source.external_id}{source.version ? "・" + source.version : ""}</> : "缺少來源"}
    </li>)}</ul>
  </details>;
}

function formatTime(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-TW", { timeZone: "Asia/Taipei" });
}
