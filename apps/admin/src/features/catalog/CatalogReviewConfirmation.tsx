import { useLayoutEffect, useRef } from "react";
import { listingLabel, reviewLabel } from "./PortfolioSourceDetails";
import type { PortfolioCatalogRecord, ReviewAction } from "./types";

export function CatalogReviewConfirmation({ record, action, onCancel, onConfirm }: {
  record: PortfolioCatalogRecord;
  action: ReviewAction;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const title = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => { title.current?.focus(); }, []);

  return <section className="panel worklist-state work-item" aria-labelledby="catalog-review-title">
    <h3 id="catalog-review-title" ref={title} tabIndex={-1}>確認型錄審查版本</h3>
    <dl>
      <div><dt>模型</dt><dd>{record.portfolio_name}（{record.portfolio_ref}）</dd></div>
      <div><dt>紀錄 ID</dt><dd>{record.id}</dd></div>
      <div><dt>審查版本</dt><dd>v{record.version}</dd></div>
      <div><dt>來源快照版本</dt><dd>v{record.snapshot_version}</dd></div>
      <div><dt>來源快照 SHA-256</dt><dd>{record.source_snapshot_sha256}</dd></div>
      <div><dt>說明版本</dt><dd>{record.description_version}</dd></div>
      <div><dt>風險揭露版本</dt><dd>{record.risk_disclosure_version}</dd></div>
      <div><dt>目前狀態</dt><dd>{listingLabel(record)}</dd></div>
      <div><dt>預定動作</dt><dd>{reviewLabel(action)}</dd></div>
    </dl>
    <p className="catalog-boundary">本次只審查此型錄版本。會員與契約的服務影響需另行評估。</p>
    <footer className="worklist-controls">
      <button type="button" onClick={onCancel}>取消</button>
      <button type="button" className="primary" onClick={onConfirm}>確認{reviewLabel(action)}</button>
    </footer>
  </section>;
}
