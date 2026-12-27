import { useState, type FormEvent } from "react";
import { StatePanel } from "../../shell/states";
import { taipeiTime } from "../../shell/runtime";
import { CATEGORY, CHANNELS, PRIORITY, RETURN_REASON_CODES, reasonText } from "../service_cases/labels";
import type { CaseCategory } from "../service_cases/types";
import type { CaseContextValue, CaseEvent, ServiceWorkspaceCase } from "./api";

const EVENT: Record<string, string> = {
  started: "受理", assigned: "指派", escalated: "轉交", progress: "處理進度", returned: "退回補正", reopened: "重開",
  met: "結案", breached: "逾期結案", joined: "併入原案", research_requested: "送研究確認",
};
const QUEUE: Record<string, string> = {
  analyst: "合資格分析師", finance: "財會", compliance: "獨立法遵／申訴", technical: "資訊", service_supervisor: "客服主管",
};
const CONTRACT: Record<string, string> = { effective: "生效中", terminated: "已終止", accepted: "已核准，尚未生效", unavailable: "暫時讀不到" };
const PAYMENT: Record<string, string> = {
  pending: "結果待查，不可標為失敗或要求再付一次", authorized: "已授權，尚未確認入帳", paid: "已確認付款", failed: "已確認付款失敗",
  refunded: "已退款", unavailable: "暫時讀不到",
};
const REFUND: Record<string, string> = {
  approval_pending: "待財會核准", approved: "已核准，尚未出款", submitted: "已送出，等待結果", failed: "退款未成功，財會處理中", reconciliation_required: "退款結果待查，財會查原筆",
  confirmed: "已確認退款", accounting_adjusted: "已退款並完成帳務", closed: "已完成", rejected: "財會已拒絕", unavailable: "暫時讀不到",
};
const DELIVERY: Record<string, string> = {
  queued: "已排程", accepted: "通路已接受", sent: "已送出", delivered: "已送達，不代表已讀", failed: "送出失敗",
  expired: "已過期", suppressed: "已停止發送", unknown: "結果待查", unavailable: "暫時讀不到",
};
const RESEARCH: Record<string, string> = {
  published: "有效", withdrawn: "已撤回", replaced: "已有更正版", expired: "已過期", queued: "尚未發布", unavailable: "暫時讀不到",
};
const RELATION = { original: "原案", joined: "已併入本案", possible_duplicate: "可能同案" };

type Submit = (action: CaseAction, body: Record<string, unknown>) => void;
export type CaseAction = "save_case_progress" | "return_service_case" | "link_original_case" | "request_case_research";
type Saved = Record<string, Record<string, string>>;

function reader(event: FormEvent<HTMLFormElement>) {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  return (name: string) => String(form.get(name) ?? "").trim();
}

export function queueLabel(queue: string) {
  return QUEUE[queue] ?? queue;
}

/** Whether the queue holding this case may not be named here. Work saved after the hand-over does not reveal it. */
export function restrictedHandoff(item: ServiceWorkspaceCase): boolean {
  if (!item.handoff_queue) return false;
  const handoff = [...item.context?.events ?? []].reverse().find(row => row.target_queue);
  return handoff ? handoff.restricted : item.handoff_queue === "compliance";
}

/** The research this case can still cite in a reply. A withdrawn or replaced version is shown, never cited. */
export function citable(item: ServiceWorkspaceCase, draftPublication?: string | null): string[] {
  if (draftPublication) return [draftPublication];
  const state = item.context?.research?.state ?? "published";
  return item.linked_publication_id && state === "published" ? [item.linked_publication_id] : [];
}

export function CaseContext({ item, edits, run }: { item: ServiceWorkspaceCase; edits: Saved; run: Submit }) {
  const context = item.context;
  if (!context) return <p role="alert">原案脈絡未載入，無法確認原問題與前次承諾。請重讀原案。</p>;
  const can = (action: CaseAction) => item.allowed_actions.includes(action);
  return <>
    <CaseFacts item={item} context={context} />
    {item.work_queue === "advisory" && !context.contract && <p role="status">本案未連結有效契約服務。請先明確回覆可處理與超出的範圍；客戶另有新增需求時才交業務，不以升級作為處理原問題的條件。</p>}
    <OriginalProblem item={item} context={context} />
    <CaseHistory context={context} />
    {context.related_cases.length > 0 && <RelatedCases context={context} link={can("link_original_case")
      ? id => run("link_original_case", { original_case_id: id, reason_code: "same_problem_confirmed" }) : undefined} createdAt={item.created_at} />}
    {can("save_case_progress") && <ProgressForm item={item} context={context} run={run} saved={edits.save_case_progress} />}
    {can("request_case_research") && <form data-draft="request_case_research" className="panel ux-service-form" onSubmit={event => {
      const value = reader(event);
      run("request_case_research", { question: value("question"), scope: value("scope") });
    }}>
      <h3>新個別建議送研究確認</h3>
      <p>客戶需要的不只是說明既有研究時，請先送研究。發布前不能口頭先給建議，也不能結案。</p>
      <label>客戶的具體問題<textarea name="question" maxLength={2000} required /></label>
      <label>適用範圍<input name="scope" maxLength={1000} required /></label>
      <button type="submit">送研究確認</button>
    </form>}
    {can("return_service_case") && <form data-draft="return_service_case" className="panel ux-service-form" onSubmit={event => {
      const value = reader(event);
      run("return_service_case", { reason_code: value("gap"), note: value("missing") });
    }}>
      <h3>退回處理</h3>
      <label>缺漏類型<select name="gap">
        {Object.entries(RETURN_REASON_CODES).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
      </select></label>
      <label>具體缺漏<textarea name="missing" maxLength={4000} required /></label>
      <button type="submit">退回承辦補正</button>
    </form>}
  </>;
}

function CaseFacts({ item, context }: { item: ServiceWorkspaceCase; context: CaseContextValue }) {
  const returned = [...context.events].reverse().find(row => row.action === "returned" || row.action === "progress");
  const { research } = context;
  return <>
    {returned?.action === "returned" && <StatePanel kind="returned" issue={returned.note ?? (returned.reason_code ? reasonText(returned.reason_code) : "請洽覆核者")} owner="目前承辦"
      method="補正後儲存處理" release="已回應缺漏並記錄下一步" reviewPoint="結案確認" />}
    {restrictedHandoff(item) && !["resolved", "closed"].includes(item.state) && <p role="status">此事項由專責人員處理中，一般服務頁不顯示內容。請勿向客戶說明原因。</p>}
    {research && research.state && research.state !== "published" && <section className="panel worklist-state error" role="alert" data-state="research-unusable">
      <h3>研究{RESEARCH[research.state] ?? "目前不可引用"}，不能用於新的回覆</h3>
      <p>客戶當時收到的版本 {research.publication_id}{research.withdrawal_reason && `・撤回原因 ${reasonText(research.withdrawal_reason)}`}
        {research.replacement_publication_id && `・更正版 ${research.replacement_publication_id}`}</p>
      <p>請顧問改用有效研究，或送研究確認。原引用會保留。</p>
    </section>}
    {research?.request?.state === "pending" && <section className="panel worklist-state" role="status" data-state="research-pending">
      <h3>等待研究確認</h3><p>{research.request.question}・範圍：{research.request.scope}・送出 {taipeiTime(research.request.requested_at)}</p>
      <a href="#/reviews">查看研究覆核</a>
    </section>}
    <section className="panel ux-service-stack" aria-label="原交易與交付">
      <h3>原契約、款項、交付與研究</h3>
      <dl className="ux-service-facts">
        {context.contract && <><dt>契約</dt><dd>{context.contract.id}・{CONTRACT[context.contract.state] ?? context.contract.state}
          {context.contract.ended_at && `・終止於 ${taipeiTime(context.contract.ended_at)}`}</dd></>}
        {context.payment && <><dt>原付款</dt><dd>{context.payment.id}・{PAYMENT[context.payment.state] ?? context.payment.state}</dd></>}
        {context.refund && <><dt>原退款</dt><dd>{context.refund.id ?? "編號未知"}・{REFUND[context.refund.state] ?? context.refund.state}</dd></>}
        {context.delivery && <><dt>原交付</dt><dd>{context.delivery.id}・{DELIVERY[context.delivery.state] ?? context.delivery.state}
          ・受影響自 {taipeiTime(context.delivery.affected_at)}・{context.delivery.recovered_at ? `已於 ${taipeiTime(context.delivery.recovered_at)} 恢復` : "尚未確認恢復"}</dd></>}
        {research?.publication_id && <><dt>正式研究</dt><dd>{research.title ?? research.publication_id}・{RESEARCH[research.state ?? "unavailable"] ?? research.state}
          {research.review_case_id && <>・<a href={`#/reviews/${encodeURIComponent(research.review_case_id)}`}>研究原案</a></>}</dd></>}
        {context.activity && <><dt>來源活動</dt><dd>{context.activity.title}・{taipeiTime(context.activity.scheduled_at)}</dd></>}
      </dl>
      {!context.contract && !context.payment && !context.refund && !context.delivery && !research && !context.activity
        && <p>本案沒有引用契約、款項、交付或研究。</p>}
      {context.contract?.state === "terminated" && context.refund && !["confirmed", "accounting_adjusted", "closed", "rejected"].includes(context.refund.state)
        && <p role="status">契約已依有效日終止，退款仍待查。兩者分開處理，終止不等待退款。</p>}
    </section>
  </>;
}

function OriginalProblem({ item, context }: { item: ServiceWorkspaceCase; context: CaseContextValue }) {
  return <section className="panel ux-service-stack" aria-label="原始問題">
    <h3>原始問題（不可改寫）</h3>
    <p>{CHANNELS[item.intake_channel]}・首次收件 {taipeiTime(item.created_at)}・{CATEGORY[item.category]}</p>
    <blockquote>{context.description}</blockquote>
    {context.original_content_asset_id && <p>原始內容 {context.original_content_asset_id}</p>}
    {context.progress && <p><strong>約定下一步</strong>：{context.progress.next_step}・{context.progress.next_step_due_at
      ? taipeiTime(context.progress.next_step_due_at) : "未設期限"}</p>}
  </section>;
}

function eventText(row: CaseEvent) {
  if (row.restricted) return `${EVENT[row.action] ?? row.action}・專責處理中`;
  const target = row.target_queue ? `至${queueLabel(row.target_queue)}` : "";
  return `${EVENT[row.action] ?? row.action}${target}${row.reason_code && !["progress", "started"].includes(row.action) ? `・理由 ${reasonText(row.reason_code)}` : ""}`;
}

function CaseHistory({ context }: { context: CaseContextValue }) {
  return <details className="panel" open={context.resolutions.length > 0}>
    <summary>承諾、交接與處置歷程（{context.events.length}）</summary>
    <ol>{context.events.map((row, index) => <li key={index}>
      {taipeiTime(row.occurred_at)}・{eventText(row)}{row.note && <p>{row.note}</p>}{row.next_step && <p>下一步：{row.next_step}</p>}
    </li>)}</ol>
    {context.resolutions.length > 0 && <><h4>各次處置結果</h4><ol>{context.resolutions.map((row, index) => <li key={index}>
      {taipeiTime(row.resolved_at)}・{row.resolution_summary}{row.follow_up_due_at && `・後續 ${taipeiTime(row.follow_up_due_at)}`}
    </li>)}</ol></>}
  </details>;
}

function RelatedCases({ context, createdAt, link }: { context: CaseContextValue; createdAt: string; link?: (id: string) => void }) {
  const [confirmed, setConfirmed] = useState("");
  const earlier = (at: string) => Date.parse(at) < Date.parse(createdAt);
  return <section className="panel ux-service-stack" aria-label="相關案件">
    <h3>同一客戶的相關案件</h3>
    <p>系統只提示，不會自動合併。併入後本案原話與收件時間仍保留，後續在原案處理。</p>
    <ul>{context.related_cases.map(row => <li key={row.id}>
      <strong>{RELATION[row.relation]}</strong>・<a href={`#/support/${encodeURIComponent(row.id)}`}>{row.case_number}　{row.subject}</a>
      ・{CHANNELS[row.intake_channel]}・{taipeiTime(row.created_at)}
      {link && row.relation === "possible_duplicate" && earlier(row.created_at) && !["resolved", "closed"].includes(row.state) && <div className="ux-service-actions">
        <label><input type="checkbox" checked={confirmed === row.id} onChange={event => setConfirmed(event.target.checked ? row.id : "")} />
          已核對客戶身分與問題相同</label>
        <button type="button" disabled={confirmed !== row.id} onClick={() => link(row.id)}>併入這件原案</button>
      </div>}
      {row.relation === "possible_duplicate" && ["resolved", "closed"].includes(row.state) && <p>原案已結案。同一問題再發時請重開原案。</p>}
    </li>)}</ul>
  </section>;
}

function ProgressForm({ item, context, run, saved }: {
  item: ServiceWorkspaceCase; context: CaseContextValue; run: Submit; saved?: Record<string, string>;
}) {
  const [category, setCategory] = useState<CaseCategory>((saved?.category as CaseCategory) ?? item.category);
  const specialist = (value: string) => value === "research_question" || value === "complaint";
  const rerouted = category !== item.category && (specialist(category) || specialist(item.category));
  return <form data-draft="save_case_progress" className="panel ux-service-form" onSubmit={event => {
    const value = reader(event);
    run("save_case_progress", {
      note: value("note"), next_step: value("next"),
      ...(value("due") ? { next_step_due_at: new Date(value("due")).toISOString() } : {}),
      ...(category !== item.category ? { category } : {}),
      ...(value("priority") !== item.priority ? { priority: value("priority") } : {}),
      ...(value("contract") ? { contract_id: value("contract") } : {}),
      ...(value("payment") ? { payment_id: value("payment") } : {}),
    });
  }}>
    <h3>儲存處理</h3>
    <label>分類<select name="category" data-initial={item.category} value={category} disabled={item.service_origin === "annual_review"}
      onChange={event => setCategory(event.target.value as CaseCategory)}>
      {Object.entries(CATEGORY).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
    <label>優先層級<select name="priority" data-initial={item.priority} defaultValue={item.priority}>
      {Object.entries(PRIORITY).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
    {!context.contract && item.customer_id && <label>補連原契約 ID（選填）<input name="contract" /></label>}
    {!context.payment && item.customer_id && <label>補連原付款 ID（選填）<input name="payment" /></label>}
    <label>已查明的事實<textarea name="note" maxLength={4000} required /></label>
    <label>約定下一步<input name="next" maxLength={400} required /></label>
    <label>下一步期限（本地，選填）<input name="due" type="datetime-local" /></label>
    {rerouted && <p role="status">改為「{CATEGORY[category]}」後需重新指派合資格承辦，原承辦紀錄會保留。</p>}
    <button type="submit">儲存處理</button>
    <p>儲存只保留事實與下一步，不會結案，也不改首次收件與回應期限。</p>
  </form>;
}
