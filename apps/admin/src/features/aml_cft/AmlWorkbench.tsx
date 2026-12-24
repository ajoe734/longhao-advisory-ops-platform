import React, { useState } from "react";
import { ACTION_LABEL, EvidenceSelection, SCREENING_LABEL, evidenceCandidates } from "./EvidenceSelection";
import type { AmlCase, AmlCaseInvestigation, InvestigationAction, Page, ReviewAction, ViewState } from "./types";
import { isAllowed } from "./viewState";

const CASE_STATE_LABEL: Record<AmlCase["state"], string> = {
  open: "待分派",
  under_review: "審查中",
  escalated: "已升級",
  cleared: "已解除",
  rejected: "已拒絕",
  closed: "已結案",
};

// This workbench is a separate, permission-gated navigation surface: it is
// never indexed by platform-wide search, and every view/decision here is
// audited server-side. No raw hit detail ever leaves this component.
export function AmlCaseList({ state, onSelect, onReload }: { state: ViewState<Page<AmlCase>>; onSelect: (caseId: string) => void; onReload: () => void }) {
  if (state.kind === "loading") return <p role="status">受限案件佇列載入中…</p>;
  if (state.kind === "denied") return <p role="alert">無權限檢視 AML 受限案件；本畫面禁止全平台搜尋索引。</p>;
  if (state.kind === "error") return <div role="alert"><p>讀取失敗（參考：{state.problem.correlation_id}）</p><button onClick={onReload}>重試</button></div>;
  if (state.kind === "empty") return <p>{state.message}</p>;
  if (state.kind === "processing") return <p role="status">處理中，收據：{state.receiptId}</p>;
  const page = state.value;
  return (
    <section className="m04-panel" aria-labelledby="aml-case-queue-title">
      <h1 id="aml-case-queue-title">AML 受限案件工作佇列</h1>
      {state.kind === "stale" && <p role="alert">{state.message}{state.lastSuccessAt ? `（最後成功：${state.lastSuccessAt}）` : ""}</p>}
      <div className="m04-table-scroll">
        <table>
          <thead><tr><th>案件</th><th>目前階段</th><th>風險等級</th><th>下次覆核</th></tr></thead>
          <tbody>
            {page.items.map((item) => (
              <tr key={item.id} className="m04-case-row" data-state={item.state}>
                <td><button onClick={() => onSelect(item.id)}>{item.id}</button></td>
                <td>目前階段：{CASE_STATE_LABEL[item.state]}</td>
                <td>{item.risk_level}</td>
                <td>{item.next_review_due_at ?? "未排定"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <button onClick={onReload}>重新整理</button>
    </section>
  );
}

// Even a same-version reread may have different permissions or previews.
// A selection belongs to the exact detail response that the operator saw.
function useEvidenceSelection(state: ViewState<AmlCaseInvestigation>) {
  const [selection, select] = useState<{ snapshot: AmlCaseInvestigation; ids: string[] }>();
  const snapshot = state.kind === "ready" ? state.value : undefined;
  return [
    snapshot && selection?.snapshot === snapshot ? selection.ids : [],
    (ids: string[]) => select(snapshot ? { snapshot, ids } : undefined),
  ] as const;
}

export function AmlCaseDetail({
  state,
  busy,
  onInvestigate,
  onReview,
  onReload,
  onFiling,
}: {
  state: ViewState<AmlCaseInvestigation>;
  busy: boolean;
  onInvestigate: (kind: InvestigationAction, reasonCode: string, noteAssetId: string) => void;
  onReview: (kind: ReviewAction, reasonCode: string, evidenceIds: string[]) => void;
  onReload: () => void;
  onFiling?: () => void;
}) {
  const [investigation, setInvestigation] = useState<InvestigationAction>("record_investigation");
  const [reason, setReason] = useState("");
  const [decisionReason, setDecisionReason] = useState("");
  const [noteIds, setNoteIds] = useEvidenceSelection(state);
  const [decisionEvidenceIds, setDecisionEvidenceIds] = useEvidenceSelection(state);

  if (state.kind === "loading") return <p role="status">案件載入中…</p>;
  if (state.kind === "denied") return <p role="alert">無權限檢視此資料，或資料不存在。</p>;
  if (state.kind === "error") return <div role="alert"><p>讀取失敗（參考：{state.problem.correlation_id}）</p><button onClick={onReload}>重試</button></div>;
  if (state.kind === "empty") return <p>{state.message}</p>;
  if (state.kind === "processing") return <p role="status">處理中，收據：{state.receiptId}</p>;
  const item = state.value;
  const canAct = state.kind === "ready" && isAllowed(item.allowed_actions, "add_aml_case_action");
  const canDecide = state.kind === "ready" && isAllowed(item.allowed_actions, "decide_aml_case");
  const next = { open: "AML 專責調查", under_review: "AML 專責補正或移交覆核", escalated: "AML 主管覆核",
    cleared: "已恢復一般作業", rejected: "限制已核定", closed: "已結案" }[item.state];
  const candidates = evidenceCandidates(item);

  return (
    <section className="m04-panel m04-stack" aria-labelledby="aml-case-detail-title">
      <h1 id="aml-case-detail-title">案件 {item.id}</h1>
      <p role="status">目前階段：{CASE_STATE_LABEL[item.state]}（版本 {item.version}）</p>
      {onFiling && <div className="m04-buttons">
        <button type="button" className="worklist-reload" disabled={busy} onClick={onFiling}>受限申報</button>
      </div>}
      <dl className="m04-summary">
        <div><dt>下一步</dt><dd>{next}</dd></div>
        <div><dt>申請 ID</dt><dd>{item.application_id}</dd></div>
        <div><dt>風險等級</dt><dd>{{ low: "低", standard: "一般", high: "高" }[item.risk_level]}</dd></div>
        <div><dt>下次覆核</dt><dd>{item.next_review_due_at ?? "未排定"}</dd></div>
        <div><dt>正式政策及申報</dt><dd>待核定（{item.policy_status}）</dd></div>
      </dl>
      {state.kind === "stale" && <p role="alert">{state.message}</p>}
      {state.kind === "conflict" && <div role="alert">
        <p>{state.message}（目前版本：{state.currentVersion}）</p>
        <button onClick={onReload}>重載並檢視差異</button>
      </div>}
      <section aria-label="調查來源" className="m04-stack">
        <h2>調查來源</h2>
        {item.screenings.map((row) => <div key={row.id}>
          <strong>{SCREENING_LABEL[row.result]}</strong>
          <p>{row.provider || "合成篩檢"}・名單 {row.list_version ?? "未提供"}・政策 {row.policy_version}・{row.screened_at}</p>
          {row.result_asset_id && <p>比對證據 {row.result_asset_id}</p>}
        </div>)}
        {item.third_party_payments.map((row) => <div key={row.original_payment_id}>
          <strong>第三人付款</strong>
          <p>原付款 {row.original_payment_id}・政策 {row.policy_version}</p>
        </div>)}
      </section>
      <section aria-label="處理紀錄" className="m04-stack">
        <h2>處理紀錄</h2>
        {item.actions.length ? <ol className="m04-timeline">
          {item.actions.map((row) => <li key={row.id}>
            <strong>{ACTION_LABEL[row.action] ?? row.action}</strong>・{row.occurred_at}
            <p>{row.reason_code}</p>
            <small>處理人 {row.actor_id}・證據 {row.note_asset_id}</small>
          </li>)}
        </ol> : <p>目前沒有調查或核決紀錄。</p>}
      </section>
      {item.restricted_evidence_ids.length > 0 && <details>
        <summary>受限證據引用（{item.restricted_evidence_ids.length}）</summary>
        <ul>{item.restricted_evidence_ids.map((ref) => {
          const preview = item.evidence_previews.find(({ asset_id }) => asset_id === ref);
          return <li key={ref}>
            {ref}
            {preview && <pre className="m04-evidence-preview">{preview.text}</pre>}
          </li>;
        })}</ul>
      </details>}
      {(canAct || canDecide) && <p className="m04-restricted-banner">不可同一人完成受限例外製作與核定。</p>}
      {canAct && <form className="m04-decision-grid" onSubmit={(event) => {
        event.preventDefault();
        if (busy || !reason.trim() || !noteIds[0]) return;
        onInvestigate(investigation, reason.trim(), noteIds[0]);
      }}>
        <label>調查動作
          <select disabled={busy} value={investigation} onChange={(event) => {
            setInvestigation(event.target.value as InvestigationAction);
            setNoteIds([]);
          }}>
            <option value="record_investigation">記錄調查</option>
            <option value="request_edd">要求加強審查</option>
            <option value="escalate">移交主管</option>
          </select>
        </label>
        <label>調查或處置理由<input disabled={busy} maxLength={80} value={reason} onChange={(event) => setReason(event.target.value)} required /></label>
        <EvidenceSelection legend="本次調查引用的受限筆記" mode="single" disabled={busy}
          candidates={candidates} selected={noteIds} onChange={setNoteIds} />
        <button type="submit" disabled={busy || !reason.trim() || !noteIds[0]}>送出調查作業</button>
      </form>}
      {canDecide && <div className="m04-stack">
        <label>核定或退回理由<input disabled={busy} maxLength={80} value={decisionReason} onChange={(event) => setDecisionReason(event.target.value)} /></label>
        <EvidenceSelection legend="本次核決引用的受限證據" mode="multiple" disabled={busy}
          candidates={candidates} selected={decisionEvidenceIds} onChange={setDecisionEvidenceIds} />
        <div className="m04-buttons">
          <button disabled={busy || !decisionReason.trim() || !decisionEvidenceIds.length}
            onClick={() => onReview("request_information", decisionReason.trim(), decisionEvidenceIds)}>退回補正</button>
          <button disabled={busy || !decisionReason.trim() || !decisionEvidenceIds.length}
            onClick={() => onReview("approve", decisionReason.trim(), decisionEvidenceIds)}>核定解除</button>
          <button disabled={busy || !decisionReason.trim() || !decisionEvidenceIds.length}
            onClick={() => onReview("deny", decisionReason.trim(), decisionEvidenceIds)}>核定限制</button>
        </div>
      </div>}
    </section>
  );
}
