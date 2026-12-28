import React, { useState, useSyncExternalStore } from "react";
import { FetchM13Api, M13ApiError } from "./api";
import { idempotencyKey, taipeiTime } from "../../shell/runtime";
import type { CaseInteractionTimelineItem, CaseResponseTimelineItem, Page, ServiceCase, ViewState } from "./types";
import { isAllowed } from "./viewState";

export interface CaseDetailModel {
  case: ServiceCase;
  closure: Closure;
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

type Closure = {
  block: string | null;
  notice: { id: string; state: string; at: string } | null;
};

// Read the limited closure projection from the same authorized detail response as the ETag.
// Neither the staff nor the specialist timeline is an authority for delivery.
export async function getCaseWithClosure(fetcher: typeof fetch, id: string) {
  let closure: Closure = { block: null, notice: null };
  const api = new FetchM13Api("/api/v1", async (input, init) => {
    const response = await fetcher(input, init);
    const headers = response.headers;
    const asset = headers.get("X-Service-Notice-Id");
    const state = headers.get("X-Service-Notice-State");
    const at = headers.get("X-Service-Notice-At");
    closure = {
      block: headers.get("X-Service-Closure-Block"),
      notice: asset && at && state && ["sent", "delivered", "read", "offline"].includes(state)
        ? { id: asset, state, at } : null,
    };
    return response;
  });
  const row = await api.getCase(id);
  if (row.value.id !== id || row.etag !== '"' + row.value.version + '"') throw new Error("案件或版本不符，請重讀原案。");
  return { ...row, closure };
}

function closureMessage(item: ServiceCase, closure: Closure) {
  if (item.state === "resolved" || item.state === "closed") return "本案已結案。";
  switch (closure.block) {
    case "refund_ownership_mismatch": return item.linked_contract_id
      ? "退款歸屬待查，請財會核對原案、客戶、契約與原款。"
      : "退款歸屬待查，本案尚未連結原契約。請先在「儲存處理」補連原契約與原付款。";
    case "refund_outcome_pending": return item.linked_refund_id
      ? "仍待退款結果，請財會查明已連結的原退款。"
      : "仍待退款結果，請財會核對並連結原退款。";
    case "technical_result_pending": return "仍待技術結果，請資訊人員確認原修復任務。";
    case "payment_outcome_pending": return "仍待查明原付款結果，請財會查原筆，勿請客戶再付一次。";
    case "research_pending": return "已送研究確認，正式研究發布並說明後才能結案。";
    case "returned_work_pending": return "覆核者已退回，請先補正缺漏並儲存處理。";
    case "response_outcome_unknown": return "回覆結果未知，請查原筆發送紀錄，勿重送。";
    case "notice_required": return "尚無本輪通知證據，請查原筆回執或請客服核實電話、現場聯繫。";
  }
  if (!isAllowed(item.allowed_actions, "resolve_service_case")) return "目前身分或案件狀態不允許結案。";
  if (!closure.notice) return "無法核對本輪通知證據，請重讀原案。";
  return "";
}

type Attempt = {
  action: "resolve_service_case" | "reopen_service_case";
  key: string;
  started: string;
  version: number;
  state: ServiceCase["state"];
  assignee: string | null;
  body: Record<string, string>;
  phase: "sending" | "unknown" | "conflict";
  compared?: Awaited<ReturnType<typeof getCaseWithClosure>>;
};

// The authorized fetch function belongs to one login. Keep only outstanding commands
// across the two tabs, never persist customer text or share it across logins.
const pending = new WeakMap<typeof fetch, Map<string, Attempt>>();
const listeners = new Set<() => void>();
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
function save(fetcher: typeof fetch, id: string, attempt?: Attempt) {
  const entries = pending.get(fetcher) ?? new Map<string, Attempt>();
  if (attempt) entries.set(id, attempt);
  else entries.delete(id);
  pending.set(fetcher, entries);
  listeners.forEach(listener => listener());
}

export function CaseDecision({ item, closure, fetcher, onReload, disabled = false }: {
  item: ServiceCase; closure: Closure; fetcher: typeof fetch; onReload: () => void; disabled?: boolean;
}) {
  const id = item.id;
  const [resolutionCode, setResolutionCode] = useState("");
  const [resolutionSummary, setResolutionSummary] = useState("");
  const [reopenReasonCode, setReopenReasonCode] = useState("");
  const [reopenNote, setReopenNote] = useState("");
  const [error, setError] = useState("");
  const [reading, setReading] = useState(false);
  const attempt = useSyncExternalStore(subscribe, () => pending.get(fetcher)?.get(id));
  const message = closureMessage(item, closure);
  const locked = disabled || !!attempt;
  const resolveAllowed = !locked && !message && !!closure.notice;
  const reopenAllowed = !locked && isAllowed(item.allowed_actions, "reopen_service_case");
  const resolveReady = resolveAllowed && !!resolutionCode && !!resolutionSummary.trim();
  const reopenReady = reopenAllowed && !!reopenReasonCode && !!reopenNote.trim();
  const compared = attempt?.compared;
  const unchanged = attempt && compared && compared.value.version === attempt.version;
  const replayable = unchanged && attempt.phase === "unknown" && item.version === attempt.version
    && item.allowed_actions.includes(attempt.action) && compared.value.allowed_actions.includes(attempt.action)
    && (attempt.action === "reopen_service_case" || (compared.closure.notice?.id === attempt.body.customer_notice_evidence_id
      && closure.notice?.id === attempt.body.customer_notice_evidence_id));

  async function execute(request: Attempt) {
    const active = pending.get(fetcher)?.get(id);
    if (disabled || (active && (active !== request || !replayable))) return;
    const api = new FetchM13Api("/api/v1", fetcher);
    const etag = '"' + request.version + '"';
    const original = { ...request, compared: undefined };
    save(fetcher, id, { ...original, phase: "sending" });
    setError("");
    try {
      if (request.action === "resolve_service_case") await api.resolveCase(id, etag, request.body, request.key);
      else await api.reopenCase(id, etag, request.body, request.key);
      save(fetcher, id);
      onReload();
    } catch (failure) {
      if (failure instanceof M13ApiError && failure.problem.status === 412) {
        save(fetcher, id, { ...original, phase: "conflict" });
      } else if (failure instanceof M13ApiError && failure.problem.status < 500 && failure.problem.status !== 408) {
        save(fetcher, id);
        if ([401, 403, 404].includes(failure.problem.status)) onReload();
        else {
          const guidance: Record<string, string> = {
            customer_no_response_unsupported: "請核對原筆送達時間、核定觀察期及客戶回覆。",
            customer_rejected_unsupported: "請核對客戶明確拒絕的原始回覆與確認紀錄。",
            withdrawn_unsupported: "請核對客戶明確撤回的原始回覆與確認紀錄。",
            refund_rejected_unsupported: "請核對原退款結果與所選結案類型。",
            customer_notice_mismatch: "本輪通知證據不符，請重讀原案。",
            customer_notice_stale: "舊輪通知不能沿用，請取得本輪的通知證據。",
            technical_result_pending: "請資訊人員核對原修復任務結果後重讀原案。",
            response_outcome_unknown: "回覆結果未知，請查原筆發送紀錄，勿重送。",
            refund_outcome_pending: "請財會查明原退款結果後重讀原案。",
            payment_outcome_pending: "請財會查明原付款結果後重讀原案。",
            research_pending: "正式研究尚未發布，請先完成研究確認。",
            returned_work_pending: "請先補正覆核者指出的缺漏並儲存處理。",
            refund_ownership_mismatch: "請先補連原契約與原付款；仍不符時請財會核對退款歸屬。",
          };
          setError(guidance[failure.problem.code] ?? failure.problem.detail);
        }
      } else {
        save(fetcher, id, { ...original, phase: "unknown" });
      }
    }
  }
  function submit(action: Attempt["action"], body: Attempt["body"]) {
    if (locked || pending.get(fetcher)?.has(id)) return;
    void execute({ action, key: idempotencyKey(action), body, state: item.state, version: item.version, assignee: item.assignee_id,
      started: new Date().toISOString(), phase: "sending" });
  }
  async function compare(request: Attempt) {
    setReading(true);
    setError("");
    const checking = { ...request, compared: undefined };
    save(fetcher, id, checking);
    try {
      const row = await getCaseWithClosure(fetcher, id);
      if (pending.get(fetcher)?.get(id) === checking) save(fetcher, id, { ...request, compared: row });
    } catch (failure) {
      if (failure instanceof M13ApiError && [401, 403, 404].includes(failure.problem.status)) onReload();
      else setError("未能核對原案，請稍後再查。");
    } finally { setReading(false); }
  }
  const states = {
    new: "新受理", triaged: "已分流", assigned: "已指派", waiting_customer: "待客戶回覆",
    waiting_internal: "待內部處理", resolved: "已結案", closed: "已關閉", reopened: "已重開",
  };
  const notice = closure.notice;
  const labels: Record<string, string> = { offline: "線下通知已核實", sent: "已送出", delivered: "已送達", read: "已讀" };
  return <section className="m13-stack" aria-label="結案與重開">
    <p>案件版本 v{item.version}</p>
    {message && <p role="status">{message}</p>}
    {notice && <p>本輪通知・{labels[notice.state]}・{taipeiTime(notice.at)}・滿意度未知</p>}
    {error && <p role="alert">{error}</p>}
    {attempt && <aside role="alert">
      <strong>{attempt.phase === "sending" ? "送出中" : attempt.phase === "conflict" ? "版本衝突" : "結果未知"}</strong>
      <p>原請求 {attempt.key}・{taipeiTime(attempt.started)}・v{attempt.version}</p>
      {attempt.phase !== "sending" && <button disabled={reading} onClick={() => void compare(attempt)}>查詢原案並比較</button>}
      {compared && <>
        <p>原案 v{attempt.version}（{states[attempt.state]}）→ 目前 v{compared.value.version}（{states[compared.value.state]}）</p>
        <p>承辦人{attempt.assignee === compared.value.assignee_id ? "未變更" : "已變更"}，
          {compared.value.allowed_actions.includes(attempt.action) ? "新版仍提供原操作" : "新版已不提供原操作"}。</p>
        {replayable ? <button disabled={reading} onClick={() => void execute(attempt)}>沿用原請求重試</button>
          : !unchanged && compared.value.version > attempt.version
            ? <button onClick={() => { save(fetcher, id); onReload(); }}>核對差異，重讀並重新填寫</button>
            : <p>尚未確認原請求結果，請查原案，勿重送。</p>}
      </>}
    </aside>}
    <fieldset className="m13-resolution" disabled={!resolveAllowed}>
      <legend>結案類型與處置摘要</legend>
      <label>結案類型
        <select aria-label="結案類型" value={resolutionCode} onChange={event => setResolutionCode(event.target.value)}>
          <option value="">請選擇結案類型</option>
          {RESOLUTION_CODES.map(row => <option key={row.value} value={row.value}
            disabled={row.value === "customer_no_response" && !["delivered", "read"].includes(notice?.state ?? "")}>{row.label}</option>)}
        </select>
      </label>
      <label>對客處置摘要<textarea aria-label="對客處置摘要" maxLength={4000} value={resolutionSummary}
        onChange={event => setResolutionSummary(event.target.value)} /></label>
      <button disabled={!resolveReady} title={message || "請選擇結案類型並填寫處置摘要"} onClick={() => notice && submit("resolve_service_case", {
        resolution_code: resolutionCode, resolution_summary: resolutionSummary.trim(), customer_notice_evidence_id: notice.id,
      })}>結案</button>
    </fieldset>
    <fieldset className="m13-reopen" disabled={!reopenAllowed}>
      <legend>重開原因</legend>
      <label>重開類別
        <select aria-label="重開類別" value={reopenReasonCode} onChange={event => setReopenReasonCode(event.target.value)}>
          <option value="">請選擇重開原因</option>
          {REOPEN_REASON_CODES.map(row => <option key={row.value} value={row.value}>{row.label}</option>)}
        </select>
      </label>
      <label>原處置不足的具體原因<textarea aria-label="原處置不足的具體原因" maxLength={4000} value={reopenNote}
        onChange={event => setReopenNote(event.target.value)} /></label>
      <button disabled={!reopenReady} title="請先選擇重開原因並說明原處置不足之處" onClick={() => submit("reopen_service_case", {
        reason_code: reopenReasonCode, note: reopenNote.trim(),
      })}>重開案件</button>
    </fieldset>
    {!attempt && <button onClick={onReload}>重讀原案</button>}
  </section>;
}

export function CaseDetail({
  state, fetcher, onReload, onEscalate, onDraftResponse,
  interactionPageNumber, responsePageNumber, onNextInteractionPage, onPreviousInteractionPage, onNextResponsePage, onPreviousResponsePage,
}: {
  state: ViewState<CaseDetailModel>;
  onReload: () => void;
  onEscalate: () => void;
  fetcher: typeof fetch;
  onDraftResponse: () => void;
  interactionPageNumber: number;
  responsePageNumber: number;
  onNextInteractionPage: (cursor: string, asOf: string) => void;
  onPreviousInteractionPage: (() => void) | null;
  onNextResponsePage: (cursor: string, asOf: string) => void;
  onPreviousResponsePage: (() => void) | null;
}) {
  if (state.kind === "loading") return <main aria-busy="true"><p role="status">正在載入案件詳情…</p></main>;
  if (state.kind === "denied") return <main><h1>無權限</h1><p>此案件不存在或尚未完成身份驗證，無法顯示契約／付款細節。</p></main>;
  if (state.kind === "error") return <main><h1>資料載入失敗</h1><p role="alert">{state.problem.code}（{state.problem.correlation_id}）</p><button onClick={onReload}>重試</button></main>;
  if (state.kind === "empty") return <main><p>{state.message}</p></main>;
  if (state.kind === "processing") return <main><p role="status">背景處理中，收據：{state.receiptId}</p></main>;
  const model = state.value;
  const unverified = model.case.customer_id === null;
  const isConflicted = state.kind === "conflict";
  return <main className="m13-stack">
    {isConflicted && <aside role="alert"><strong>版本衝突</strong><p>{state.message} 伺服器版本：{state.currentVersion}</p><button onClick={onReload}>重載並比較</button></aside>}
    {state.kind === "stale" && <aside role="status"><strong>部分資料已過期</strong><p>{state.message}</p></aside>}
    <header className="m13-panel">
      <p className="m13-eyebrow">案件詳情</p>
      <h1>{model.case.subject}</h1>
      <p>{model.case.id} · {model.case.state} · {model.case.priority}</p>
      {unverified && <p role="alert" className="m13-warning">尚未完成客戶身份驗證：契約、付款與研究引用暫不顯示。</p>}
      <div className="m13-actions">
        <button disabled={state.kind !== "ready" || !isAllowed(model.case.allowed_actions, "escalate_service_case")} title={!isAllowed(model.case.allowed_actions, "escalate_service_case") ? "目前角色或狀態不允許升級" : undefined} onClick={onEscalate}>升級案件</button>
        <button disabled={state.kind !== "ready" || !isAllowed(model.case.allowed_actions, "draft_service_response")} title={!isAllowed(model.case.allowed_actions, "draft_service_response") ? "目前角色或狀態不允許起草回覆" : undefined} onClick={onDraftResponse}>起草回覆</button>
      </div>
      <CaseDecision key={model.case.id + model.case.version} item={model.case} closure={model.closure}
        fetcher={fetcher} onReload={onReload} disabled={state.kind !== "ready"} />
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
            <span role="status">{interaction.channel} · {"direction" in interaction ? interaction.direction : "客戶可見"} · {taipeiTime(interaction.occurred_at)}</span>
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
    <p role="status">第 {pageNumber} 頁；資料快照：{taipeiTime(page.as_of)}{page.total_estimate != null ? `；共 ${page.total_estimate} 筆` : ""}</p>
    <button disabled={!onPreviousPage} onClick={() => onPreviousPage?.()}>上一頁</button>
    <button disabled={!page.next_cursor} onClick={() => page.next_cursor && onNextPage(page.next_cursor, page.as_of)}>下一頁</button>
  </nav>;
}

function ResponseTimelineEntry({ entry }: { entry: CaseResponseTimelineItem }) {
  if ("record_type" in entry) {
    if (entry.record_type === "draft" && entry.draft) return <li><span role="status">{taipeiTime(entry.occurred_at)} · 回覆草稿</span><p>狀態：{entry.draft.state}</p></li>;
    if (entry.record_type === "approval" && entry.approval) return <li><span role="status">{taipeiTime(entry.occurred_at)} · 草稿核定</span><p>{entry.approval.decision} · {entry.approval.approval_mode}</p></li>;
    if (entry.response) return <li><span role="status">{taipeiTime(entry.occurred_at)} · {entry.response.channel} 回覆</span><p>送達狀態：{entry.response.state}{entry.response.sent_at ? `；已送出 ${taipeiTime(entry.response.sent_at)}` : ""}{entry.response.delivered_at ? `；已送達 ${taipeiTime(entry.response.delivered_at)}` : ""}</p></li>;
    return <li><span role="status">{taipeiTime(entry.occurred_at)} · 回覆流程紀錄</span></li>;
  }
  return <li><span role="status">{taipeiTime(entry.occurred_at)} · {entry.channel} 回覆 {entry.state}</span><p>{entry.text}</p></li>;
}
