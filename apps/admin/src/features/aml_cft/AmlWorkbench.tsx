import { useState } from "react";
import { StatePanel } from "../../shell/states";
import { taipeiTime } from "../../shell/runtime";
import { DecisionForm, OfficerActionForm } from "./CaseForms";
import type { CaseDraft } from "./caseDraft";
import { ContextPanel, EddPanel, MatchPanel, RequestPanel } from "./CasePanels";
import { ACTION_LABEL } from "./EvidenceSelection";
import { CASE_STATE_LABEL, RISK_LABEL, TRIGGER_LABEL, list } from "./labels";
import type { ActionDetail, AmlCase, AmlCaseInvestigation, DecisionDetail, InvestigationAction, Page, ReviewAction,
  ViewState } from "./types";
import { isAllowed } from "./viewState";

// This workbench is a separate, permission-gated navigation surface: it is
// never indexed by platform-wide search, and every view/decision here is
// audited server-side. No raw hit detail ever leaves this component.
export function AmlCaseList({ state, scope, onSelect, onReload, onClear }: {
  state: ViewState<Page<AmlCase>>; scope: string; onSelect: (caseId: string) => void; onReload: () => void; onClear: () => void;
}) {
  if (state.kind === "loading") return <StatePanel kind="loading" title="受限案件佇列" />;
  if (state.kind === "denied") return <StatePanel kind="denied" reference={state.correlationId ?? "未提供"}
    title="無權限檢視 AML 受限案件；本畫面禁止全平台搜尋索引。" />;
  if (state.kind === "error") return <StatePanel kind="failed" title="受限案件佇列載入失敗"
    reference={state.problem.correlation_id} retry={onReload} />;
  if (state.kind !== "ready") return null;
  const page = state.value;
  if (!page.items.length) return <StatePanel kind="empty" scope={scope} updated={taipeiTime(page.as_of)} clear={onClear} />;
  return (
    <section className="m04-panel" aria-labelledby="aml-case-queue-title">
      <h1 id="aml-case-queue-title">AML 受限案件工作佇列</h1>
      <p>{scope}・共 {page.total_estimate ?? page.items.length} 筆・資料更新 {taipeiTime(page.as_of)}</p>
      <div className="m04-table-scroll">
        <table>
          <thead><tr><th>案件</th><th>觸發事件</th><th>目前階段</th><th>風險等級</th><th>下次覆核</th></tr></thead>
          <tbody>
            {page.items.map((item) => (
              <tr key={item.id} className="m04-case-row" data-state={item.state}>
                <td><button data-case={item.id} onClick={() => onSelect(item.id)}>{item.id}</button></td>
                <td>{item.triggers?.length ? list(TRIGGER_LABEL, item.triggers) : "未提供"}</td>
                <td>目前階段：{CASE_STATE_LABEL[item.state]}</td>
                <td>{RISK_LABEL[item.risk_level]}</td>
                <td>{item.next_review_due_at ? taipeiTime(item.next_review_due_at) : "未排定"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <button onClick={onReload}>重新整理</button>
    </section>
  );
}

export function AmlCaseDetail({
  state,
  busy,
  draft,
  onInvestigate,
  onReview,
  onReload,
  onFiling,
}: {
  state: ViewState<AmlCaseInvestigation>;
  busy: boolean;
  draft: CaseDraft;
  onInvestigate: (kind: InvestigationAction, reasonCode: string, noteAssetId: string, detail: ActionDetail) => void;
  onReview: (kind: ReviewAction, reasonCode: string, evidenceIds: string[], detail: DecisionDetail) => void;
  onReload: () => void;
  onFiling?: () => void;
}) {
  const [chosen, setMode] = useState<"match" | "edd">();

  if (state.kind === "loading") return <StatePanel kind="loading" title="受限案件" />;
  if (state.kind === "denied") return <p role="alert">無權限檢視此資料，或資料不存在。</p>;
  if (state.kind === "error") return <StatePanel kind="failed" title="案件讀取失敗" reference={state.problem.correlation_id} retry={onReload} />;
  if (state.kind === "empty") return <p>{state.message}</p>;
  if (state.kind !== "ready" && state.kind !== "stale") return null;
  const item = state.value;
  // A new match starts at the comparison (S17.1). Everything later is disposition work (S17.2).
  const mode = chosen ?? (item.screenings.length > 0 && item.state === "open" ? "match" : "edd");
  const canAct = state.kind === "ready" && (item.available_case_actions ?? []).length > 0;
  const canDecide = state.kind === "ready" && isAllowed(item.allowed_actions, "decide_aml_case");
  const next = { open: "AML 專責調查", under_review: "AML 專責補正或移交覆核", escalated: "AML 主管覆核",
    cleared: "AML 專責登錄下次覆核後結案", rejected: "限制已核定，AML 專責登錄下次覆核後結案", closed: "已受限結案，紀錄仍保留" }[item.state];

  return (
    <section className="m04-panel m04-stack" aria-labelledby="aml-case-detail-title">
      <h1 id="aml-case-detail-title">案件 {item.id}</h1>
      <p role="status">目前階段：{CASE_STATE_LABEL[item.state]}（版本 {item.version}）</p>
      <div className="m04-buttons" role="group" aria-label="工作頁">
        <button type="button" aria-pressed={mode === "match"} onClick={() => setMode("match")}>命中比對</button>
        <button type="button" aria-pressed={mode === "edd"} onClick={() => setMode("edd")}>調查與處置</button>
        {onFiling && <button type="button" disabled={busy} onClick={onFiling}>受限申報</button>}
      </div>
      <dl className="m04-summary">
        <div><dt>下一步</dt><dd>{next}</dd></div>
        <div><dt>申請 ID</dt><dd>{item.application_id}</dd></div>
        <div><dt>風險等級</dt><dd>{RISK_LABEL[item.risk_level]}</dd></div>
        <div><dt>下次覆核</dt><dd>{item.next_review_due_at ? taipeiTime(item.next_review_due_at) : "未排定"}</dd></div>
        <div><dt>正式政策及申報</dt><dd>待核定（{item.policy_status}）</dd></div>
      </dl>
      {state.kind === "stale" && <p role="alert">{state.message}</p>}
      <div className="m04-case-layout">
        <RequestPanel item={item} />
        <div className="m04-stack">
          {mode === "match" ? <MatchPanel item={item} /> : <EddPanel item={item} />}
          <section aria-label="處理紀錄" className="m04-stack">
            <h2>處理紀錄</h2>
            {item.actions.length ? <ol className="m04-timeline">
              {item.actions.map((row) => <li key={row.id}>
                <strong>{ACTION_LABEL[row.action] ?? row.action}</strong>・{taipeiTime(row.occurred_at)}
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
          {canAct && <OfficerActionForm state={state} busy={busy} draft={draft} onSubmit={onInvestigate} />}
          {canDecide && <DecisionForm state={state} busy={busy} draft={draft} onSubmit={onReview} />}
        </div>
        <ContextPanel item={item} />
      </div>
    </section>
  );
}
