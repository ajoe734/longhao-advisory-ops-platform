import { useLayoutEffect, useRef, useState } from "react";
import { StatePanel } from "../../shell/states";
import { CatalogReviewConfirmation } from "./CatalogReviewConfirmation";
import { DescriptionRevision } from "./DescriptionRevision";
import { ListingOverview, type SyncAnswer } from "./ListingOverview";
import { catalogViews, evidenceGaps, filterRows, noFilter, pauseGuidance, riskLabels, rowKey, unanswered, type CatalogView } from "./modelStatus";
import { actionLabel, formatTime, listingLabel, PortfolioSourceDetails, publishedVersion, sourceGaps } from "./PortfolioSourceDetails";
import { SourceRevisionComparison } from "./SourceRevisionComparison";
import { CatalogResumePanel, failedResume } from "./CatalogResumePanel";
import { useClearResumeDraft } from "./catalogDraft";
import type {
  CatalogListRow, DescriptionDraft, ListingState, PortfolioCatalogRecord, ResumeAttempt, ResumeOutcome, ReviewAction,
  ReviewDraft, RiskConfirmation, SentCommand, ViewState,
} from "./types";

type ReviewStatus =
  | { kind: "pending" }
  | { kind: "refresh"; version: number }
  | { kind: "unconfirmed"; version: number; action: ReviewAction | undefined };

function needsRefresh(status: ReviewStatus | undefined, version: number) {
  return status?.kind === "refresh" && status.version === version;
}

type ReviewChoice = {
  records: CatalogListRow[];
  record: CatalogListRow;
  binding: string;
  /** Undefined opens the review summary without a decision. */
  action: ReviewAction | undefined;
  /** Missing when the screen opened the panel after a command. */
  trigger?: HTMLButtonElement;
  sequence: number;
  initialDraft?: ReviewDraft;
};

// Only recognize values in the catalog contract. Eligibility still comes from allowed_actions.
const listingStates = new Set<ListingState>([
  "pending_product", "pending_research", "pending_compliance", "approved", "changes_requested", "paused", "quarantined",
  "snapshot_retained",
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
  if (row === choice.record && reviewBinding(row) === choice.binding && (choice.action === undefined ||
      (supportedActions.has(choice.action) && row.allowed_actions.includes(choice.action)))) return row;
}

const isOffered = (row: PortfolioCatalogRecord, action: ReviewAction) =>
  Array.isArray(row.allowed_actions) && row.allowed_actions.includes(action);

/** A revision without its source, disclosure or rights evidence cannot enter review. */
const isIncomplete = (row: PortfolioCatalogRecord) => sourceGaps(row).length > 0 || evidenceGaps(row).length > 0;

/** What the screen wants open once the list is read again. */
export interface OpenRequest { id: string; view: "details" | "review" }

export function CatalogWorkbench({
  state, roles = [], opened, unconfirmed, sync, syncing, onReview, onRevise, onConfirmRisk, onCheckSync, onReload, takeDraft,
}: {
  state: ViewState<CatalogListRow[]>;
  roles?: readonly string[];
  opened?: OpenRequest;
  unconfirmed?: ReadonlyMap<string, SentCommand>;
  sync?: { id: string } & SyncAnswer;
  syncing?: { id: string; isCurrent: () => boolean };
  takeDraft?: (record: PortfolioCatalogRecord, action: ReviewAction) => ReviewDraft | undefined;
  onReview: (record: PortfolioCatalogRecord, action: ReviewAction, draft: ReviewDraft,
    isCurrent: () => boolean) => void | Promise<void | "refresh">;
  onRevise?: (record: PortfolioCatalogRecord, draft: DescriptionDraft, isCurrent: () => boolean,
    saved: () => void) => Promise<void | "refresh">;
  onConfirmRisk?: (record: PortfolioCatalogRecord, body: RiskConfirmation, isCurrent: () => boolean) => Promise<void | "refresh">;
  onCheckSync?: (record: PortfolioCatalogRecord, view: OpenRequest["view"], isCurrent: () => boolean) => void;
  onReload: () => void;
}) {
  // Claim the row synchronously, before React commits disabled.
  const reviews = useRef(new Map<string, ReviewStatus>());
  const clearResumeDraft = useClearResumeDraft();
  const [statuses, setStatuses] = useState<ReadonlyMap<string, ReviewStatus>>(() => new Map());
  const [picked, setPicked] = useState<{ records: PortfolioCatalogRecord[]; id: string } | null>(null);
  const [choice, setChoice] = useState<ReviewChoice | null>(null);
  const [revising, setRevising] = useState<ResumeChoice | null>(null);
  const [filter, setFilter] = useState(noFilter);
  const sequence = useRef(0);
  useLayoutEffect(() => {
    const active = reviews.current;
    return () => { sequence.current++; active.clear(); };
  }, []);

  const rows = state.kind === "ready" ? state.value : undefined;
  useLayoutEffect(() => {
    for (const [key, status] of reviews.current) {
      if (status.kind === "refresh") reviews.current.delete(key);
    }
    setStatuses(new Map(reviews.current));
    const row = rows && opened && rows.find(item => item.id === opened.id);
    const binding = row && reviewBinding(row);
    if (row) {
      setPicked({ records: rows, id: row.id });
      if (opened.view === "review" && binding) {
        setChoice({ records: rows, record: row, binding, action: undefined, sequence: ++sequence.current });
      }
    }
    return () => { sequence.current++; };
    // ``opened`` belongs to the reload that produced these rows.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows]);

  function dismiss() {
    // Invalidate the old button synchronously, even before React commits a new view.
    sequence.current++;
    setChoice(null);
    setResuming(null);
    setRevising(null);
  }

  function checkSelection(choice: ReviewChoice) {
    if (sequence.current !== choice.sequence) return false;
    if (currentReview(state, choice)) return true;
    // An in-place permission or revision change may precede the next parent render.
    dismiss();
    return false;
  }

  /** Holds the row for one command. Only the version it was written for stays blocked afterwards. */
  async function hold(record: CatalogListRow, action: ReviewAction | undefined, work: () => void | Promise<void | "refresh">) {
    const key = rowKey(record);
    const active = reviews.current;
    if (active.get(key)?.kind === "pending" || needsRefresh(active.get(key), record.version) || unanswered(unconfirmed, record)) return;
    active.set(key, { kind: "pending" });
    setStatuses(new Map(active));
    let failure: ReviewStatus | undefined;
    try {
      if (await work() === "refresh") failure = { kind: "refresh", version: record.version };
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

  function confirm(choice: ReviewChoice, draft: ReviewDraft) {
    if (sequence.current !== choice.sequence) return;
    dismiss();
    const record = currentReview(state, choice);
    const { action } = choice;
    if (!record || !action) return;
    const generation = sequence.current;
    void hold(record, action, () => onReview(record, action, draft,
      () => generation === sequence.current && !!currentReview(state, choice)));
  }

  const [resuming, setResuming] = useState<ResumeChoice | null>(null);

  // Details can stay mounted behind a form. Only the foreground, read-only
  // panel may refresh the list. Closing details alone needn't cancel a review.
  const syncPanel = revising || resuming || choice?.action ? null : choice ?? picked;
  const activePanel = useRef(syncPanel);
  useLayoutEffect(() => { activePanel.current = syncPanel; }, [syncPanel]);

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
    if (latest?.key === attempt.key && latest.outcome.kind !== "confirmed") {
      attempts.set(key, { ...attempt, outcome });
      if (outcome.kind === "confirmed") clearResumeDraft(attempt.record);
    }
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
          setRevising(null);
          // The list already shows what a settled attempt led to, so start again from the conditions.
          if (!attempt) record.resumeClient?.resumeAttempts.delete(key);
          setResuming({ records, record, binding, trigger: event.currentTarget, sequence: ++sequence.current });
        }}>{label}</button>
    </div>;
  }

  function choose(record: CatalogListRow, records: CatalogListRow[], action: ReviewAction | undefined, trigger?: HTMLButtonElement) {
    const lock = reviews.current.get(rowKey(record));
    const binding = reviewBinding(record);
    if (!binding || lock?.kind === "pending" || needsRefresh(lock, record.version) || (action && unanswered(unconfirmed, record))) return;
    if (picked && picked.id !== record.id) setPicked(null);
    setRevising(null);
    setChoice({ records, record, binding, action, initialDraft: action && takeDraft?.(record, action), trigger, sequence: ++sequence.current });
  }

  /** S02.1 footer. Each control says why it is closed. */
  function detailActions(record: CatalogListRow, records: CatalogListRow[]) {
    const status = statuses.get(rowKey(record));
    const held = status?.kind === "pending" || needsRefresh(status, record.version) || !!unanswered(unconfirmed, record);
    const submit = isOffered(record, "product_verified");
    const incomplete = isIncomplete(record);
    const revise = roles.includes("product_operator") && record.listing_state !== "quarantined" && !!reviewBinding(record) && !!onRevise;
    const closed = [
      !submit ? "送出上架審查限產品營運，且版本須待產品核對" : incomplete && "送出上架審查須先補齊來源、風險、揭露與授權",
      !revise && "建立說明新版限產品營運，且來源未遭隔離",
      !isOffered(record, "pause") && (pauseGuidance(record, records) ??
        "評估暫停影響限產品或法遵角色，請核對最新核定版及目前限制"),
    ].filter(Boolean);
    return <footer className="catalog-detail-actions" aria-label="型錄操作">
      <button type="button" className="primary" disabled={held || !submit || incomplete}
        onClick={event => choose(record, records, "product_verified", event.currentTarget)}>送出上架審查</button>
      <button type="button" disabled={held || !revise} onClick={event => {
        setChoice(null);
        setResuming(null);
        setRevising({ records, record, binding: reviewBinding(record), trigger: event.currentTarget, sequence: ++sequence.current });
      }}>建立說明新版</button>
      <button type="button" disabled={held || !isOffered(record, "pause")}
        onClick={event => choose(record, records, "pause", event.currentTarget)}>評估暫停影響</button>
      <button type="button" onClick={event => choose(record, records, undefined, event.currentTarget)}>查看上架審查</button>
      {closed.length > 0 && <small>{closed.join("；")}。</small>}
    </footer>;
  }

  function reviewActions(record: CatalogListRow, records: CatalogListRow[]) {
    const key = `${record.tenant_id}:${record.id}`;
    const status = statuses.get(key);
    const pending = status?.kind === "pending";
    const actions = Array.isArray(record.allowed_actions) ? record.allowed_actions : [];
    const binding = actions.length ? reviewBinding(record) : undefined;
    const sent = unanswered(unconfirmed, record);

    return <div className="catalog-actions">
      {actions.map(action => <button key={action} type="button" disabled={pending || !!sent || needsRefresh(status, record.version) || !binding || !supportedActions.has(action) ||
          (action === "product_verified" && isIncomplete(record))}
        aria-pressed={choice?.record === record && choice.action === action}
        onClick={event => choose(record, records, action, event.currentTarget)}>{actionLabel(action)}</button>)}
      {!binding && actions.length > 0 && <span role="alert">審查版本資料不完整，請重新載入核對。</span>}
      {actions.includes("product_verified") && isIncomplete(record) && <small>送審缺項請見詳情。</small>}
      {sent && !pending && <span role="alert">{sent.label}結果未知，請先查證原筆。</span>}
      {pending && actions.length > 0 && <span role="status">審查處理中…</span>}
      {needsRefresh(status, record.version) && <span role="alert">請重新載入核對原筆審查結果。</span>}
      {status?.kind === "unconfirmed" && status.version === record.version && (!status.action || actions.includes(status.action)) &&
        <span role="alert">無法確認審查結果，請重新載入核對。</span>}
    </div>;
  }

  function syncProps(record: CatalogListRow, view: OpenRequest["view"]) {
    const answer = sync?.id === record.id ? sync : undefined;
    const panel = view === "details" ? picked : choice;
    const binding = reviewBinding(record);
    const key = rowKey(record);
    if (!onCheckSync || !panel || panel !== syncPanel || !binding ||
        unanswered(unconfirmed, record) || statuses.get(key)?.kind === "pending") return { sync: answer };

    const generation = sequence.current;
    const isCurrent = () => generation === sequence.current && activePanel.current === panel &&
      !!rows?.includes(record) && reviewBinding(record) === binding && !unanswered(unconfirmed, record) &&
      reviews.current.get(key)?.kind !== "pending";
    return {
      sync: answer,
      syncing: syncing?.id === record.id && syncing.isCurrent(),
      onCheckSync: () => onCheckSync(record, view, isCurrent),
    };
  }

  const selected = state.kind === "ready" && picked?.records === state.value
    ? state.value.find(row => row.id === picked.id) : undefined;
  if (picked && !selected) setPicked(null);
  const reviewing = choice && currentReview(state, choice);
  if (choice && !reviewing) setChoice(null);
  // A review chosen later replaces the resume panel. Only one selection is open at a time.
  const restoring = resuming && !(choice && choice.sequence > resuming.sequence) ? currentResume(state, resuming) : undefined;
  if (resuming && !restoring) setResuming(null);
  const revisingRow = revising && state.kind === "ready" && state.value === revising.records &&
    state.value.find(row => row === revising.record && reviewBinding(row) === revising.binding);
  if (revising && !revisingRow) setRevising(null);

  if (state.kind === "loading") return <StatePanel kind="loading" title="載入模型 Portfolio 型錄" />;
  if (state.kind === "empty") return <section className="panel"><h3>尚無可檢視型錄</h3><p>{state.message}</p><button onClick={onReload}>重新載入</button></section>;
  if (state.kind === "denied") return <section className="panel error" role="alert" data-state="denied">
    <p>沒有此型錄工作區權限。{state.correlationId && ` 追蹤碼：${state.correlationId}`}</p>
    請洽授權人員確認權限。<a href="#/catalog" onClick={event => { event.preventDefault(); onReload(); }}>權限恢復後重新查詢</a>
  </section>;
  if (state.kind === "error") return <StatePanel kind="failed" title="型錄讀取失敗" reference={state.problem.correlation_id} retry={onReload} />;
  if (state.kind === "conflict") return <section className="panel notice" role="alert"><p>{state.message}（目前版本 {state.currentVersion}）</p><button onClick={onReload}>重新載入</button></section>;
  const shown = filterRows(state.value, filter);
  const newest = state.value.map(row => row.source_occurred_at).filter(Boolean).sort().at(-1);
  return <section aria-labelledby="portfolio-catalog-title" className="workbench catalog-workbench">
    <header className="catalog-header">
      <div><p className="eyebrow">S02.1・S02.2 · Pantheon adapter</p><h1 id="portfolio-catalog-title">模型 Portfolio Catalog</h1></div>
      <button onClick={() => { dismiss(); onReload(); }}>重新載入</button>
    </header>
    <p className="catalog-boundary">僅保存 Pantheon 來源快照與上架審查；本系統不能修改交易、不能將投資公司 Pool 視為會員資產，也沒有代客下單按鈕。</p>
    {resuming && restoring?.resumeClient && <CatalogResumePanel key={resuming.sequence} record={restoring} client={restoring.resumeClient}
      attempt={restoring.resumeClient.resumeAttempts.get(rowKey(restoring))}
      pending={statuses.get(rowKey(restoring))?.kind === "pending"}
      isCurrent={() => checkResume(resuming)}
      onConfirmRisk={roles.includes("research_supervisor") && onConfirmRisk ? body => {
        if (!checkResume(resuming)) return;
        dismiss();
        const generation = sequence.current;
        void hold(restoring, undefined, () => onConfirmRisk(restoring, body, () => generation === sequence.current));
      } : undefined}
      onSend={attempt => void sendResume(resuming, attempt)}
      onDiscard={() => {
        restoring.resumeClient?.resumeAttempts.delete(rowKey(restoring));
        setStatuses(new Map(reviews.current));
      }}
      onClose={() => { dismiss(); resuming.trigger?.focus(); }} onReload={() => { dismiss(); onReload(); }} />}
    <SourceRevisionComparison records={state.value} />
    {selected && <PortfolioSourceDetails record={selected} onClose={() => setPicked(null)}>
      <ListingOverview key={`${rowKey(selected)}:${selected.version}`} record={selected} records={state.value}
        isCurrent={() => state.value.includes(selected)} {...syncProps(selected, "details")} />
      {detailActions(selected, state.value)}
    </PortfolioSourceDetails>}
    {revising && revisingRow && <DescriptionRevision key={revising.sequence} record={revisingRow}
      sent={!!unanswered(unconfirmed, revisingRow)}
      pending={statuses.get(rowKey(revisingRow))?.kind === "pending"}
      onCancel={() => { dismiss(); revising.trigger?.focus(); }}
      onSubmit={(draft, saved) => {
        const { sequence: generation } = revising;
        if (sequence.current !== generation || !onRevise) return;
        void hold(revisingRow, undefined, () => onRevise(revisingRow, draft, () => generation === sequence.current, saved));
      }} />}
    {choice && reviewing && <CatalogReviewConfirmation key={choice.sequence} record={reviewing} action={choice.action}
      {...syncProps(reviewing, "review")}
      records={state.value} baseline={state.value.find(row => row.id === reviewing.baseline?.record_id)}
      initialDraft={choice.initialDraft} isCurrent={() => checkSelection(choice)}
      onChoose={action => choose(reviewing, state.value, action, choice.trigger)}
      onCancel={() => { dismiss(); choice.trigger?.focus(); }} onConfirm={draft => confirm(choice, draft)} />}
    <div className="worklist-controls" role="search" aria-label="型錄篩選">
      <label>視圖<select value={filter.view} onChange={event => setFilter({ ...filter, view: event.target.value as CatalogView })}>
        {Object.entries(catalogViews).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <label>風險類別<select value={filter.risk} onChange={event => setFilter({ ...filter, risk: event.target.value })}>
        <option value="">全部</option>
        {Object.entries(riskLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <label>市場<select value={filter.market} onChange={event => setFilter({ ...filter, market: event.target.value })}>
        <option value="">全部</option>
        {[...new Set(state.value.map(row => row.market).filter(Boolean))].map(market => <option key={market}>{market}</option>)}</select></label>
      <span>共 {shown.length} 筆符合・最新資料 {formatTime(newest)}</span>
    </div>
    {shown.length === 0 && <StatePanel kind="empty" scope={catalogViews[filter.view]} updated={formatTime(newest)}
      clear={() => setFilter(noFilter)} />}
    <div className="catalog-table-scroll"><table className="data">
      <caption>法人、Pool、Agent、Portfolio、風險／績效及上架狀態</caption>
      <thead><tr><th scope="col">Portfolio</th><th scope="col">Agent／Pool 法人</th><th scope="col">風險／績效來源時間</th><th scope="col">狀態</th><th scope="col">快照／目前上架版本</th><th scope="col">詳情</th><th scope="col">操作</th></tr></thead>
      <tbody>{shown.map((record) => <tr key={record.id}>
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
