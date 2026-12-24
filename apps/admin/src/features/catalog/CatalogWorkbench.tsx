import { useEffect, useRef, useState } from "react";
import { CatalogReviewConfirmation } from "./CatalogReviewConfirmation";
import { formatTime, listingLabel, PortfolioSourceDetails, publishedVersion, reviewLabel } from "./PortfolioSourceDetails";
import { SourceRevisionComparison } from "./SourceRevisionComparison";
import { CatalogResumePanel, failedResume } from "./CatalogResumePanel";
import type { CatalogListRow, ListingState, PortfolioCatalogRecord, ResumeAttempt, ResumeOutcome, ReviewAction, ViewState } from "./types";

type ReviewStatus =
  | { kind: "pending" }
  | { kind: "unconfirmed"; version: number; action: ReviewAction };

type ReviewChoice = {
  records: CatalogListRow[];
  record: CatalogListRow;
  binding: string;
  action: ReviewAction;
  trigger: HTMLButtonElement;
  sequence: number;
};

// Only recognize values in the catalog contract. Eligibility still comes from allowed_actions.
const listingStates = new Set<ListingState>([
  "pending_product", "pending_research", "pending_compliance", "approved", "changes_requested", "paused", "quarantined",
]);
const supportedActions = new Set<ReviewAction>([
  "product_verified", "research_verified", "compliance_approved", "request_changes", "pause",
]);

// Capture values, not just object references. The same row may change before a click.
function reviewBinding(row: PortfolioCatalogRecord) {
  if (![row.tenant_id, row.id, row.portfolio_ref, row.portfolio_name, row.description_version,
      row.risk_disclosure_version].every(value => typeof value === "string" && value.trim()) ||
      ![row.version, row.snapshot_version].every(value => Number.isSafeInteger(value) && value > 0) ||
      typeof row.source_snapshot_sha256 !== "string" || !/^[a-f0-9]{64}$/.test(row.source_snapshot_sha256) ||
      !listingStates.has(row.listing_state) || !Array.isArray(row.allowed_actions)) return;
  return JSON.stringify([row.tenant_id, row.id, row.portfolio_ref, row.portfolio_name, row.version,
    row.snapshot_version, row.source_snapshot_sha256, row.description_version, row.risk_disclosure_version,
    row.listing_state, row.published_listing_version, row.allowed_actions]);
}

type ResumeChoice = Omit<ReviewChoice, "action" | "binding"> & { binding: string | undefined };

const rowKey = (row: PortfolioCatalogRecord) => `${row.tenant_id}:${row.id}`;

// Resume is not a review action, so allowed_actions says nothing about it. The server decides who may.
function currentResume(state: ViewState<CatalogListRow[]>, choice: ResumeChoice) {
  if (state.kind !== "ready" || state.value !== choice.records) return;
  const row = state.value.find(item => item.id === choice.record.id && item.tenant_id === choice.record.tenant_id);
  if (row === choice.record && reviewBinding(row) === choice.binding && row.resumeClient &&
      (row.listing_state === "paused" || row.resumeClient.resumeAttempts.has(rowKey(row)))) return row;
}

// An unknown result stays open whatever the list says. A settled one is only news until the list catches up.
function openAttempt(record: CatalogListRow) {
  const attempt = record.resumeClient?.resumeAttempts.get(rowKey(record));
  if (!attempt || attempt.outcome.kind === "unknown") return attempt;
  const settled = attempt.outcome.kind === "confirmed" ? attempt.outcome.receipt.version : attempt.record.version + 1;
  return record.version < settled ? attempt : undefined;
}

function currentReview(state: ViewState<CatalogListRow[]>, choice: ReviewChoice) {
  if (state.kind !== "ready" || state.value !== choice.records) return;
  const row = state.value.find(item => item.id === choice.record.id && item.tenant_id === choice.record.tenant_id);
  if (row === choice.record && reviewBinding(row) === choice.binding &&
      supportedActions.has(choice.action) && row.allowed_actions.includes(choice.action)) return row;
}

export function CatalogWorkbench({ state, onReview, onReload }: {
  state: ViewState<CatalogListRow[]>;
  onReview: (record: PortfolioCatalogRecord, action: ReviewAction) => void | Promise<void>;
  onReload: () => void;
}) {
  // Claim the row before onReview can open a prompt or React can commit disabled.
  const reviews = useRef(new Map<string, ReviewStatus>());
  const [statuses, setStatuses] = useState<ReadonlyMap<string, ReviewStatus>>(() => new Map());
  const [picked, setPicked] = useState<{ records: PortfolioCatalogRecord[]; id: string } | null>(null);
  const [choice, setChoice] = useState<ReviewChoice | null>(null);
  const sequence = useRef(0);
  useEffect(() => {
    const active = reviews.current;
    return () => active.clear();
  }, []);

  function dismiss() {
    // Invalidate the old button synchronously, even before React commits a new view.
    sequence.current++;
    setChoice(null);
    setResuming(null);
  }

  function checkSelection(choice: ReviewChoice) {
    if (sequence.current !== choice.sequence) return false;
    if (currentReview(state, choice)) return true;
    // An in-place permission or revision change may precede the next parent render.
    dismiss();
    return false;
  }

  async function confirm(choice: ReviewChoice) {
    if (sequence.current !== choice.sequence) return;
    dismiss();
    const record = currentReview(state, choice);
    if (!record) return;
    const key = `${record.tenant_id}:${record.id}`;
    const active = reviews.current;
    if (active.get(key)?.kind === "pending") return;
    active.set(key, { kind: "pending" });
    setStatuses(new Map(active));
    let failure: ReviewStatus | undefined;
    try {
      await onReview(record, choice.action);
    } catch {
      // The screen handles API errors. An unexpected rejection cannot confirm a decision.
      failure = { kind: "unconfirmed", version: record.version, action: choice.action };
    } finally {
      if (active.delete(key)) {
        if (failure) active.set(key, failure);
        setStatuses(new Map(active));
      }
    }
  }

  const [resuming, setResuming] = useState<ResumeChoice | null>(null);

  function checkResume(choice: ResumeChoice) {
    if (sequence.current !== choice.sequence) return false;
    if (currentResume(state, choice)) return true;
    dismiss();
    return false;
  }

  // Shares the row lock with reviews. The attempt is stored before it is sent, so any
  // interruption leaves the original request and key instead of a lost command.
  async function sendResume(choice: ResumeChoice, attempt: ResumeAttempt) {
    const client = checkResume(choice) && choice.record.resumeClient;
    if (!client) return;
    const attempts = client.resumeAttempts;
    const key = rowKey(choice.record);
    const active = reviews.current;
    const earlier = attempts.get(key);
    const resent = earlier?.key === attempt.key;
    if (active.get(key)?.kind === "pending" || (earlier?.outcome.kind === "unknown" && !resent)) return;
    active.set(key, { kind: "pending" });
    attempts.set(key, attempt);
    setStatuses(new Map(active));
    let outcome: ResumeOutcome;
    try {
      const { value, replayed } = await client.resume(attempt.record, attempt.command, attempt.key);
      outcome = { kind: "confirmed", receipt: value, replayed };
    } catch (error) {
      outcome = failedResume(error, attempt.record.version, resent);
    }
    // Another mount may have resent the same request. A receipt is final.
    const latest = attempts.get(key);
    if (latest?.key === attempt.key && latest.outcome.kind !== "confirmed") attempts.set(key, { ...attempt, outcome });
    if (active.delete(key)) setStatuses(new Map(active));
  }

  function resumeEntry(record: CatalogListRow, records: CatalogListRow[]) {
    const attempt = openAttempt(record);
    if (!record.resumeClient || (record.listing_state !== "paused" && !attempt)) return null;
    const key = rowKey(record);
    const pending = statuses.get(key)?.kind === "pending";
    const binding = reviewBinding(record);
    const [label, notice] = !attempt ? ["查看恢復條件"]
      : pending ? ["查看恢復進度", "恢復處理中…"]
      : attempt.outcome.kind === "unknown" ? ["查證恢復結果", "恢復結果未知，原請求已保留。"]
      : attempt.outcome.kind === "refused" ? ["查看未完成原因", "前次請求未完成恢復。"]
      : ["查看恢復收據", "已取得恢復收據，請重新載入核對。"];
    return <div>
      {notice && <span role={pending || attempt?.outcome.kind === "confirmed" ? "status" : "alert"}>{notice}</span>}
      {!attempt && !binding && <span role="alert">恢復版本資料不完整，請重新載入核對。</span>}
      <button type="button" disabled={!attempt && (pending || !binding)} aria-pressed={resuming?.record === record}
        onClick={event => {
          if (picked && picked.id !== record.id) setPicked(null);
          setChoice(null);
          // The list already shows what a settled attempt led to, so start again from the conditions.
          if (!attempt) record.resumeClient?.resumeAttempts.delete(key);
          setResuming({ records, record, binding, trigger: event.currentTarget, sequence: ++sequence.current });
        }}>{label}</button>
    </div>;
  }

  function reviewActions(record: CatalogListRow, records: CatalogListRow[]) {
    const key = `${record.tenant_id}:${record.id}`;
    const status = statuses.get(key);
    const pending = status?.kind === "pending";
    const actions = Array.isArray(record.allowed_actions) ? record.allowed_actions : [];
    const binding = actions.length ? reviewBinding(record) : undefined;

    return <div className="catalog-actions">
      {actions.map(action => <button key={action} type="button" disabled={pending || !binding || !supportedActions.has(action)}
        aria-pressed={choice?.record === record && choice.action === action}
        onClick={event => {
          if (!binding || reviews.current.get(key)?.kind === "pending") return;
          if (picked && picked.id !== record.id) setPicked(null);
          setChoice({ records, record, binding, action, trigger: event.currentTarget, sequence: ++sequence.current });
        }}>{reviewLabel(action)}</button>)}
      {!binding && actions.length > 0 && <span role="alert">審查版本資料不完整，請重新載入核對。</span>}
      {pending && actions.length > 0 && <span role="status">審查處理中…</span>}
      {status?.kind === "unconfirmed" && status.version === record.version && actions.includes(status.action) &&
        <span role="alert">無法確認審查結果，請重新載入核對。</span>}
    </div>;
  }

  const selected = state.kind === "ready" && picked?.records === state.value
    ? state.value.find(row => row.id === picked.id) : undefined;
  if (picked && !selected) setPicked(null);
  const reviewing = choice && currentReview(state, choice);
  if (choice && !reviewing) setChoice(null);
  // A review chosen later replaces the resume panel. Only one selection is open at a time.
  const restoring = resuming && !(choice && choice.sequence > resuming.sequence) ? currentResume(state, resuming) : undefined;
  if (resuming && !restoring) setResuming(null);

  if (state.kind === "loading") return <p role="status">載入模型 Portfolio 型錄中…</p>;
  if (state.kind === "empty") return <section className="panel"><h3>尚無可檢視型錄</h3><p>{state.message}</p><button onClick={onReload}>重新載入</button></section>;
  if (state.kind === "denied") return <section className="panel error" role="alert">
    <p>沒有此型錄工作區權限。{state.correlationId && ` 追蹤碼：${state.correlationId}`}</p>
    請洽授權人員確認權限。<a href="#/catalog" onClick={event => { event.preventDefault(); onReload(); }}>權限恢復後重新查詢</a>
  </section>;
  if (state.kind === "error") return <section className="panel error worklist-state" role="alert">
    <h3>型錄讀取失敗</h3>
    <p>查詢結果未知，請重試並重新核對快照。追蹤碼：{state.problem.correlation_id}</p>
    <button type="button" onClick={onReload}>重試</button>
  </section>;
  if (state.kind === "conflict") return <section className="panel notice" role="alert"><p>{state.message}（目前版本 {state.currentVersion}）</p><button onClick={onReload}>重新載入</button></section>;
  return <section aria-labelledby="portfolio-catalog-title" className="workbench catalog-workbench">
    <header className="catalog-header">
      <div><p className="eyebrow">UX4-02 · Pantheon adapter</p><h1 id="portfolio-catalog-title">模型 Portfolio Catalog</h1></div>
      <button onClick={() => { dismiss(); onReload(); }}>重新載入</button>
    </header>
    <p className="catalog-boundary">僅保存 Pantheon 來源快照與上架審查；本系統不能修改交易、不能將投資公司 Pool 視為會員資產，也沒有代客下單按鈕。</p>
    {resuming && restoring?.resumeClient && <CatalogResumePanel key={resuming.sequence} record={restoring} client={restoring.resumeClient}
      attempt={restoring.resumeClient.resumeAttempts.get(rowKey(restoring))}
      pending={statuses.get(rowKey(restoring))?.kind === "pending"}
      isCurrent={() => checkResume(resuming)}
      onSend={attempt => void sendResume(resuming, attempt)}
      onDiscard={() => {
        restoring.resumeClient?.resumeAttempts.delete(rowKey(restoring));
        setStatuses(new Map(reviews.current));
      }}
      onClose={() => { dismiss(); resuming.trigger.focus(); }} onReload={() => { dismiss(); onReload(); }} />}
    <SourceRevisionComparison records={state.value} />
    {selected && <PortfolioSourceDetails record={selected} onClose={() => setPicked(null)} />}
    {choice && reviewing && <CatalogReviewConfirmation key={choice.sequence} record={reviewing} action={choice.action}
      isCurrent={() => checkSelection(choice)}
      onCancel={() => { dismiss(); choice.trigger.focus(); }} onConfirm={() => confirm(choice)} />}
    <div className="catalog-table-scroll"><table className="data">
      <caption>法人、Pool、Agent、Portfolio、風險／績效及上架狀態</caption>
      <thead><tr><th scope="col">Portfolio</th><th scope="col">Agent／Pool 法人</th><th scope="col">風險／績效來源時間</th><th scope="col">狀態</th><th scope="col">快照／目前上架版本</th><th scope="col">詳情</th><th scope="col">操作</th></tr></thead>
      <tbody>{state.value.map((record) => <tr key={record.id}>
        <th scope="row">{record.portfolio_name}<small>{record.strategy_category} · {record.market} · {record.portfolio_ref}</small></th>
        <td>{record.agent_ref}<small>{record.pool_ref} · {record.pool_legal_entity_name}</small></td>
        <td>{formatTime(record.risk_as_of)}<small>績效至 {formatTime(record.performance_as_of)} · {record.performance_verified === true ? "已驗證" : "未驗證"}</small></td>
        <td><strong>{listingLabel(record)}</strong>
          {!Array.isArray(record.integrity_codes) ? <small className="catalog-danger">完整性代碼缺漏</small>
            : record.integrity_codes.length > 0 && <small className="catalog-danger">{record.integrity_codes.join("、")}</small>}</td>
        <td>{record.snapshot_version ? `v${record.snapshot_version}` : "版本缺漏"}／{publishedVersion(record.published_listing_version)}</td>
        <td><button type="button" aria-pressed={selected?.id === record.id}
          onClick={() => {
            dismiss();
            setPicked(selected?.id === record.id ? null : { records: state.value, id: record.id });
          }}>核對詳情</button></td>
        <td>{reviewActions(record, state.value)}{resumeEntry(record, state.value)}</td>
      </tr>)}</tbody>
    </table></div>
  </section>;
}
