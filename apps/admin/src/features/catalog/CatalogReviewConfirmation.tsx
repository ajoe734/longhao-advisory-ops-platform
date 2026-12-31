import { useEffect, useLayoutEffect, useRef, type FormEvent } from "react";
import { StatePanel } from "../../shell/states";
import { SyncField, type SyncProps } from "./ListingOverview";
import { changedFields, changeLabels, isPending, pauseGuidance, reviewingRole, revisionLabel, riskLabels, roleLabels, serviceStatus } from "./modelStatus";
import { actionLabel, formatTime, listingLabel, SourceChangeNotice } from "./PortfolioSourceDetails";
import { initialFields, needsImpact, readDecision, ReviewDecisionFields, type Subject } from "./ReviewDecision";
import { ImpactSummary, useServiceImpact } from "./serviceImpact";
import type { CatalogListRow, PortfolioCatalogRecord, ReviewAction, ReviewDraft } from "./types";
import { useFields } from "./useFields";

const compared: [string, (row: PortfolioCatalogRecord) => string | undefined][] = [
  ["說明版本", row => row.description_version], ["對客說明", row => row.client_description],
  ["風險揭露", row => row.risk_disclosure_version], ["風險等級", row => riskLabels[row.risk_level]],
  ["模型名稱", row => row.portfolio_name], ["策略與市場", row => `${row.strategy_category}／${row.market}`],
  ["資金持有法人", row => row.pool_legal_entity_name], ["展示權利依據", row => row.display_rights?.evidence_ref],
];

function Differences({ record, baseline }: Subject) {
  return <section aria-labelledby="catalog-difference-title">
    <h4 id="catalog-difference-title">變更前後描述及揭露差異</h4>
    {record.baseline ? <p>系統比對為{changeLabels[record.change_classification ?? ""] ?? "未提供"}
      {changedFields(record) && `，變更欄位：${changedFields(record)}`}。</p>
      : <p>新模型，沒有前一核准版可比對。</p>}
    {record.baseline && !baseline && <p>前一核准版 {revisionLabel(record.baseline)} 不在目前清單，請重新載入後比對。</p>}
    <div className="catalog-table-scroll"><table className="data">
      <caption>{baseline ? `${revisionLabel(baseline)} 與 ${revisionLabel(record)}` : revisionLabel(record)}</caption>
      <thead><tr><th scope="col">欄位</th>{baseline && <th scope="col">前一核准版</th>}<th scope="col">本版</th></tr></thead>
      <tbody>{compared.map(([label, read]) => {
        const before = baseline && read(baseline), after = read(record);
        return <tr key={label}><th scope="row">{label}{baseline && before !== after && <strong>（已變更）</strong>}</th>
          {baseline && <td>{before || "未提供"}</td>}<td>{after || "未提供"}</td></tr>;
      })}</tbody>
    </table></div>
  </section>;
}

/** S02.2. Without ``action`` it is the review summary. The service decides who may do what. */
export function CatalogReviewConfirmation({
  record, records, baseline, action, initialDraft, isCurrent, onChoose, onCancel, onConfirm, ...sync
}: Subject & SyncProps & {
  record: CatalogListRow;
  records: PortfolioCatalogRecord[];
  action?: ReviewAction;
  initialDraft?: ReviewDraft;
  isCurrent: () => boolean;
  onChoose?: (action: ReviewAction) => void;
  onCancel: () => void;
  onConfirm: (draft: ReviewDraft) => void;
}) {
  const subject = { record, baseline };
  const title = useRef<HTMLHeadingElement>(null);
  // The screen hands over a refused command or an explicitly compared correction once.
  const fields = useFields(record, action, initialFields(action), {
    correction: initialDraft && initialFields(action, initialDraft),
  });
  const impact = useServiceImpact(record, isCurrent);
  useLayoutEffect(() => title.current?.focus(), [!!fields.guard]);
  useEffect(() => {
    // These decisions are about affected services, so the evidence is read without another click.
    if (needsImpact(subject, action) && !fields.guard) void impact.read();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [!!fields.guard]);
  if (fields.guard) return fields.guard;

  function confirm(event: FormEvent) {
    event.preventDefault();
    if (!action || impact.reading() || !isCurrent()) return;
    const { issues, draft } = readDecision(subject, action, fields, impact.known);
    fields.setIssues(issues);
    if (issues.length) return;
    // Recheck evidence the reviewer actually saw. Preview access is not a review privilege.
    const send = () => {
      fields.clear();
      onConfirm(draft);
    };
    if (impact.known) void impact.read(send);
    else send();
  }

  const role = reviewingRole(record, baseline);
  const recheck = record.listing_state === "pending_compliance" && role === "research_supervisor";
  const waiting = role ? roleLabels[role] : undefined;
  const forward = record.allowed_actions.some(item => item !== "request_changes" && item !== "pause");
  const denied = !action && isPending(record) && !record.source_change && !recheck && !forward;
  const guidance = !action && pauseGuidance(record, records);
  return <section className="panel worklist-state work-item catalog-review" aria-labelledby="catalog-review-title">
    <h3 id="catalog-review-title" ref={title} tabIndex={-1}>上架審查與服務影響確認</h3>
    <dl>
      <div><dt>模型</dt><dd>{record.portfolio_name}（{record.portfolio_ref}）</dd></div>
      <div><dt>紀錄 ID</dt><dd>{record.id}</dd></div>
      <div><dt>審查版本</dt><dd>v{record.version}</dd></div>
      <div><dt>來源快照版本</dt><dd>v{record.snapshot_version}</dd></div>
      <div><dt>來源快照 SHA-256</dt><dd>{record.source_snapshot_sha256}</dd></div>
      <div><dt>說明版本</dt><dd>{record.description_version}</dd></div>
      <div><dt>風險揭露版本</dt><dd>{record.risk_disclosure_version}</dd></div>
      <div><dt>目前狀態</dt><dd>{listingLabel(record)}</dd></div>
      <div><dt>目前新訂閱／既有交付狀態</dt><dd>{serviceStatus(record)}</dd></div>
      <div><dt>預定動作</dt><dd>{action ? actionLabel(action) : "尚未選擇"}</dd></div>
      <div><dt>生效時間</dt><dd>{record.effective_at ? formatTime(record.effective_at) : "待核定"}</dd></div>
      <div><dt>期限</dt><dd>依核定時限（待核定）</dd></div>
      {!action && !denied && <SyncField record={record} {...sync} />}
    </dl>
    {guidance && <p>{guidance}。</p>}
    {record.source_change
      ? <SourceChangeNotice record={record} records={records} />
      : recheck ? <p role="status">暫停後須由研究主管重新核對本版來源、風險與展示權利，法遵才能核定。原限制仍有效。</p>
      : denied ? <StatePanel kind="denied" title="權限不足，只顯示審查摘要"
          reference={`待${waiting ?? "權責人員"}決定，請轉交處理`} />
      : !action && isPending(record) && <p role="status" data-state="approvable"><strong>可審查</strong>，請核對差異與影響後決定。</p>}
    {denied ? <Differences {...subject} /> : <div className="catalog-review-columns">
      <Differences {...subject} />
      <form noValidate aria-label="審查決定" onSubmit={confirm} id="catalog-review-form">
        <h4>{action ? actionLabel(action) : "審查結論"}</h4>
        {fields.notice}
        {fields.summary}
        {action ? <ReviewDecisionFields {...subject} action={action} fields={fields} impact={impact.known} />
          : record.allowed_actions.length === 0 ? <p>您在這一版沒有可執行的審查動作。</p>
            : <div className="catalog-actions-inline">{record.allowed_actions.map(item =>
              <button key={item} type="button" onClick={() => onChoose?.(item)}>選擇{actionLabel(item)}</button>)}</div>}
      </form>
      <section aria-labelledby="catalog-impact-title">
        <h4 id="catalog-impact-title">服務影響預覽</h4>
        <div aria-live="polite">{record.readServiceImpact
          ? <ImpactSummary preview={impact.preview} />
          : <p>服務影響未知，這份清單未提供查詢連線。請重新載入型錄。</p>}</div>
        {record.readServiceImpact && <button type="button" disabled={impact.busy}
          onClick={() => { fields.resetDecisions(); void impact.read(); }}>{impact.known ? "重新查證服務影響" : "查詢服務影響"}</button>}
        <p className="catalog-boundary">本次只審查此型錄版本。預覽不代表核定，也不會變更會員權益。</p>
      </section>
    </div>}
    <footer className="worklist-controls">
      <button type="button" onClick={onCancel}>取消</button>
      {action && <button type="submit" form="catalog-review-form" className="primary" disabled={impact.busy}>
        {action === "pause" ? "確認限制範圍" : `確認${actionLabel(action)}`}</button>}
    </footer>
  </section>;
}
