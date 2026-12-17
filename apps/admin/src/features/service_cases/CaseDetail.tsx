import React, { useEffect, useState } from "react";
import type { CaseInteraction, CaseInteractionTimelineItem, CaseResponseTimelineItem, Page, ServiceCase, ViewState } from "./types";
import { isAllowed } from "./viewState";

export interface CaseDetailModel {
  case: ServiceCase;
  interactions: Page<CaseInteractionTimelineItem>;
  responses: Page<CaseResponseTimelineItem>;
}

// S14.3 結案類型: 已解決／已提供服務／客戶拒絕／撤回／無法處理 -- distinct
// quality denominators, never a default "success". customer_no_response and
// refund_rejected each assert a specific result resolve_service_case
// verifies against the case's own evidence before accepting it.
const RESOLUTION_CODES: { value: string; label: string }[] = [
  { value: "resolved", label: "已解決" },
  { value: "service_provided", label: "已提供服務" },
  { value: "customer_no_response", label: "已送達，客戶無回覆（滿意度未知）" },
  { value: "refund_rejected", label: "退款已確認拒絕" },
  { value: "customer_rejected", label: "客戶拒絕" },
  { value: "withdrawn", label: "客戶撤回" },
  { value: "cannot_process", label: "無法處理" },
];

const REOPEN_REASON_CODES: { value: string; label: string }[] = [
  { value: "same_problem_recurred", label: "同一問題再次發生" },
  { value: "resolution_incomplete", label: "原處置不足或未完成" },
  { value: "customer_disputes_resolution", label: "客戶不認同處置結果" },
];

// S14.3 "仍待退款／技術結果": the operator must be able to tell *which*
// necessary result is still missing and what to do next, not just a single
// generic "不可結案" -- refund and technical cases block for different
// reasons and need different next steps.
function resolveBlockedReason(model: CaseDetailModel): { reason: string; nextStep: string } {
  // Report the actual observed condition before falling back to a
  // category-based guess -- a "billing"/"technical" case can be blocked by
  // an unconfirmed delivery result that has nothing to do with a refund,
  // and labelling it "仍待退款結果" regardless would mislead the operator
  // about what to actually do next.
  const hasUnknownDeliveryResult = model.responses.items.some(
    (entry) => "record_type" in entry && entry.response?.state === "unknown",
  );
  if (hasUnknownDeliveryResult) {
    return { reason: "回覆送達結果未知：尚有一筆通路結果未確認", nextStep: "請查原筆發送紀錄，確認供應商實際結果後再結案，勿直接重送" };
  }
  const { category, linked_refund_id: linkedRefundId } = model.case;
  if (category === "refund" || category === "billing") {
    return linkedRefundId
      ? { reason: "仍待退款結果：已連結的退款尚未確認終態", nextStep: "請等候財會確認退款結果（成功、拒絕或失敗）後再結案" }
      : { reason: "仍待退款結果：尚未連結對應的退款紀錄", nextStep: "請先將本案連結至對應退款，待財會確認結果後再結案" };
  }
  if (category === "technical" || category === "access") {
    return { reason: "仍待技術結果：尚未產生已處理的客服回覆", nextStep: "請先完成技術處置並送出回覆，確認送達結果後再結案" };
  }
  return { reason: "仍待退款／技術結果確認", nextStep: "請先確認相關必要子任務已有明確結果" };
}

// UC-14/S14.3 "對客交付與回執...通路證據": resolve must cite a notice that
// is a real, already-recorded outbound contact with the customer this
// round -- never one resolve itself conjures from the resolution summary.
// The only source for that evidence client-side is this case's own
// currently-loaded outbound interactions (the existing, independent
// add_case_interaction entry point); the most recent one is this round's
// own result, matching the server's own "_case_notice_candidates".
function latestNoticeCandidate(model: CaseDetailModel): { assetId: string; occurredAt: string } | null {
  const outbound = model.interactions.items.filter(
    (item): item is CaseInteraction => "direction" in item && item.direction === "outbound",
  );
  if (outbound.length === 0) return null;
  const latest = [...outbound].sort((a, b) => a.occurred_at.localeCompare(b.occurred_at)).pop();
  return latest ? { assetId: latest.content_asset_id, occurredAt: latest.occurred_at } : null;
}

export function CaseDetail({
  state, onReload, onEscalate, onResolve, onReopen, onDraftResponse, onLogContact,
  interactionPageNumber, responsePageNumber, onNextInteractionPage, onPreviousInteractionPage, onNextResponsePage, onPreviousResponsePage,
}: {
  state: ViewState<CaseDetailModel>;
  onReload: () => void;
  onEscalate: () => void;
  onResolve: (resolutionCode: string, resolutionSummary: string, noticeAssetId: string) => void;
  onReopen: (reasonCode: string, note: string) => void;
  onDraftResponse: () => void;
  onLogContact: (summary: string) => void;
  interactionPageNumber: number;
  responsePageNumber: number;
  onNextInteractionPage: (cursor: string, asOf: string) => void;
  onPreviousInteractionPage: (() => void) | null;
  onNextResponsePage: (cursor: string, asOf: string) => void;
  onPreviousResponsePage: (() => void) | null;
}) {
  const [resolutionCode, setResolutionCode] = useState("");
  const [resolutionSummary, setResolutionSummary] = useState("");
  const [reopenReasonCode, setReopenReasonCode] = useState("");
  const [reopenNote, setReopenNote] = useState("");
  const [contactSummary, setContactSummary] = useState("");
  // Reset the operator's in-progress selections whenever the case's own
  // version actually changes on screen -- after a successful resolve/reopen
  // (so a stale resolution type/summary is not left sitting ready to
  // resubmit against the case's next round) and after reloading past a 412
  // (so a decision made against the old version is not silently carried
  // forward once the newer one is displayed for comparison).
  const currentVersion = state.kind === "loading" || state.kind === "denied" || state.kind === "error"
    || state.kind === "empty" || state.kind === "processing" ? null : state.value.case.version;
  useEffect(() => {
    setResolutionCode(""); setResolutionSummary(""); setReopenReasonCode(""); setReopenNote(""); setContactSummary("");
  }, [currentVersion]);
  if (state.kind === "loading") return <main aria-busy="true"><p role="status">正在載入案件詳情…</p></main>;
  if (state.kind === "denied") return <main><h1>無權限</h1><p>此案件不存在或尚未完成身份驗證，無法顯示契約／付款細節。</p></main>;
  if (state.kind === "error") return <main><h1>資料載入失敗</h1><p role="alert">{state.problem.code}（{state.problem.correlation_id}）</p><button onClick={onReload}>重試</button></main>;
  if (state.kind === "empty") return <main><p>{state.message}</p></main>;
  if (state.kind === "processing") return <main><p role="status">背景處理中，收據：{state.receiptId}</p></main>;
  const model = state.value;
  const unverified = model.case.customer_id === null;
  // A version conflict means what is on screen is not what the server
  // actually holds -- resolve/reopen must stop for the operator to reload
  // and compare, not stay enabled against a case that has since moved.
  const isConflicted = state.kind === "conflict";
  const resolveAllowed = !isConflicted && isAllowed(model.case.allowed_actions, "resolve_service_case");
  const reopenAllowed = !isConflicted && isAllowed(model.case.allowed_actions, "reopen_service_case");
  const canLogContact = !isConflicted && isAllowed(model.case.allowed_actions, "add_case_interaction");
  const noticeCandidate = latestNoticeCandidate(model);
  const contactReady = canLogContact && contactSummary.trim() !== "";
  const resolveReady = resolveAllowed && resolutionCode !== "" && resolutionSummary.trim() !== "" && noticeCandidate !== null;
  const reopenReady = reopenAllowed && reopenReasonCode !== "" && reopenNote.trim() !== "";
  const resolveBlocked = resolveAllowed || isConflicted ? null : resolveBlockedReason(model);
  const noticeMissingTitle = "結案需引用本案本輪已記錄的客戶聯繫；請先使用「記錄客戶聯繫」送出聯繫摘要，再回來結案";
  return <main className="m13-stack">
    {isConflicted && <aside role="alert"><strong>版本衝突</strong><p>{state.message} 伺服器版本：{state.currentVersion}</p><button onClick={onReload}>重載並比較</button></aside>}
    {state.kind === "stale" && <aside role="status"><strong>部分資料已過期</strong><p>{state.message}</p></aside>}
    <header className="m13-panel">
      <p className="m13-eyebrow">案件詳情</p>
      <h1>{model.case.subject}</h1>
      <p>{model.case.id} · {model.case.state} · {model.case.priority}</p>
      {unverified && <p role="alert" className="m13-warning">尚未完成客戶身份驗證：契約、付款與研究引用暫不顯示。</p>}
      <div className="m13-actions">
        <button disabled={!isAllowed(model.case.allowed_actions, "escalate_service_case")} title={!isAllowed(model.case.allowed_actions, "escalate_service_case") ? "目前角色或狀態不允許升級" : undefined} onClick={onEscalate}>升級案件</button>
        <button disabled={!isAllowed(model.case.allowed_actions, "draft_service_response")} title={!isAllowed(model.case.allowed_actions, "draft_service_response") ? "目前角色或狀態不允許起草回覆" : undefined} onClick={onDraftResponse}>起草回覆</button>
        <button disabled={!resolveReady} title={resolveBlocked ? `${resolveBlocked.reason}；下一步：${resolveBlocked.nextStep}` : (!noticeCandidate && resolveAllowed ? noticeMissingTitle : (resolveReady ? "依選定結案類型送出；伺服器會依案件實際證據核對" : "請先選擇結案類型並填寫處置摘要"))} onClick={() => noticeCandidate && onResolve(resolutionCode, resolutionSummary.trim(), noticeCandidate.assetId)}>結案</button>
        <button disabled={!reopenReady} title={!reopenAllowed ? "目前角色或狀態不允許重開案件" : (reopenReady ? "同問題重開沿用原案，不另建新案" : "請先選擇重開原因並說明原處置不足之處")} onClick={() => onReopen(reopenReasonCode, reopenNote.trim())}>重開案件</button>
      </div>
      <fieldset className="m13-contact" disabled={!canLogContact}>
        <legend>記錄客戶聯繫</legend>
        <p>結案前須先在此記錄一筆本輪實際對客聯繫，結案時會引用這筆紀錄作為通知證據，不由結案自行推定。</p>
        {noticeCandidate && <p role="status">本輪最新聯繫紀錄：{noticeCandidate.occurredAt}</p>}
        <label>聯繫摘要
          <textarea aria-label="聯繫摘要" value={contactSummary} placeholder="說明實際聯繫內容，例如已以email告知處置結果"
            onChange={(event) => setContactSummary(event.target.value)} />
        </label>
        {/* Mirrors 結案/重開案件: the typed summary is only cleared once the
            case's own version actually changes (the useEffect above), i.e.
            once add_case_interaction has really succeeded -- not
            optimistically on click, which would silently drop a retry of
            the identical attempt after a transient failure. */}
        <button disabled={!contactReady} onClick={() => onLogContact(contactSummary.trim())}>送出聯繫紀錄</button>
      </fieldset>
      <fieldset className="m13-resolution" disabled={!resolveAllowed}>
        <legend>結案類型與處置摘要</legend>
        <label>結案類型
          <select aria-label="結案類型" value={resolutionCode} onChange={(event) => setResolutionCode(event.target.value)}>
            <option value="">請選擇結案類型</option>
            {RESOLUTION_CODES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select>
        </label>
        <label>對客處置摘要
          <textarea aria-label="對客處置摘要" value={resolutionSummary} placeholder="說明實際處置結果，不預設已滿意或已成功"
            onChange={(event) => setResolutionSummary(event.target.value)} />
        </label>
      </fieldset>
      <fieldset className="m13-reopen" disabled={!reopenAllowed}>
        <legend>重開原因</legend>
        <label>重開類別
          <select aria-label="重開類別" value={reopenReasonCode} onChange={(event) => setReopenReasonCode(event.target.value)}>
            <option value="">請選擇重開原因</option>
            {REOPEN_REASON_CODES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select>
        </label>
        <label>原處置不足的具體原因
          <textarea aria-label="原處置不足的具體原因" value={reopenNote} placeholder="說明同問題再次發生或原處置不足之處"
            onChange={(event) => setReopenNote(event.target.value)} />
        </label>
      </fieldset>
    </header>
    <section aria-labelledby="contract-refs" className="m13-panel">
      <h2 id="contract-refs">關聯契約／研究／退款</h2>
      <p>契約：{model.case.linked_contract_id ?? "（未揭露或未連結）"}</p>
      <p>研究引用：{model.case.linked_publication_id ?? "（未揭露或未連結）"}</p>
      <p>退款：{model.case.linked_refund_id ?? "（尚未由 M14 確認）"}</p>
    </section>
    <section aria-labelledby="timeline" className="m13-panel">
      <h2 id="timeline">跨通路時間軸</h2>
      <ol className="m13-timeline">
        {model.interactions.items.map(interaction => (
          <li key={interaction.id} data-direction={"direction" in interaction ? interaction.direction : "customer-visible"}>
            <span role="status">{interaction.channel} · {"direction" in interaction ? interaction.direction : "客戶可見"} · {interaction.occurred_at}</span>
            <p>{"direction" in interaction && interaction.direction === "internal" ? `內部筆記：${interaction.summary}` : interaction.summary}</p>
          </li>
        ))}
      </ol>
      {model.interactions.items.length === 0 && <p role="status">尚無互動紀錄。</p>}
      <TimelinePager label="跨通路時間軸" page={model.interactions} pageNumber={interactionPageNumber} onNextPage={onNextInteractionPage} onPreviousPage={onPreviousInteractionPage} />
    </section>
    <section aria-labelledby="response-timeline" className="m13-panel">
      <h2 id="response-timeline">回覆與送達時間軸</h2>
      <ol className="m13-timeline">
        {model.responses.items.map((entry) => <ResponseTimelineEntry key={entry.id} entry={entry} />)}
      </ol>
      {model.responses.items.length === 0 && <p role="status">尚無回覆流程紀錄。</p>}
      <TimelinePager label="回覆與送達時間軸" page={model.responses} pageNumber={responsePageNumber} onNextPage={onNextResponsePage} onPreviousPage={onPreviousResponsePage} />
    </section>
  </main>;
}

function TimelinePager<T>({ label, page, pageNumber, onNextPage, onPreviousPage }: {
  label: string;
  page: Page<T>;
  pageNumber: number;
  onNextPage: (cursor: string, asOf: string) => void;
  onPreviousPage: (() => void) | null;
}) {
  return <nav aria-label={`${label}分頁`}>
    <p role="status">第 {pageNumber} 頁；資料快照：{page.as_of}{page.total_estimate != null ? `；共 ${page.total_estimate} 筆` : ""}</p>
    <button disabled={!onPreviousPage} onClick={() => onPreviousPage?.()}>上一頁</button>
    <button disabled={!page.next_cursor} onClick={() => page.next_cursor && onNextPage(page.next_cursor, page.as_of)}>下一頁</button>
  </nav>;
}

function ResponseTimelineEntry({ entry }: { entry: CaseResponseTimelineItem }) {
  if ("record_type" in entry) {
    if (entry.record_type === "draft" && entry.draft) return <li><span role="status">{entry.occurred_at} · 回覆草稿</span><p>狀態：{entry.draft.state}</p></li>;
    if (entry.record_type === "approval" && entry.approval) return <li><span role="status">{entry.occurred_at} · 草稿核定</span><p>{entry.approval.decision} · {entry.approval.approval_mode}</p></li>;
    if (entry.response) return <li><span role="status">{entry.occurred_at} · {entry.response.channel} 回覆</span><p>送達狀態：{entry.response.state}{entry.response.sent_at ? `；已送出 ${entry.response.sent_at}` : ""}{entry.response.delivered_at ? `；已送達 ${entry.response.delivered_at}` : ""}</p></li>;
    return <li><span role="status">{entry.occurred_at} · 回覆流程紀錄</span></li>;
  }
  return <li><span role="status">{entry.occurred_at} · {entry.channel} 回覆 {entry.state}</span><p>{entry.text}</p></li>;
}
