import { useContext, useId, useLayoutEffect, useRef, useState } from "react";
import { Drafts, useDraft } from "../../shell/drafts";
import { ActionBar, confirmImpact, StatePanel } from "../../shell/states";
import type { Review } from "./api";
import type { LegendFlowRegistration, MergeCase, ViewState } from "./types";
import { isAllowed, localTime, ReceiptContext, useReview } from "./viewState";

type Decision = "approve" | "reject";
type Decide = (decision: Decision, reason: string) => Promise<void>;

function draftKey(customerId: string, merge: MergeCase, version = merge.version) {
  return JSON.stringify(["merge", merge.tenant_id, customerId, merge.id,
    merge.source_customer_id, merge.target_customer_id, version]);
}

type Submission = { draft: string; merge: MergeCase; choice: Decision; receipt: LegendFlowRegistration };
// Review survives a drawer remount, but is isolated by login and customer.
// Only the active command needs its choice. Never restore it to the form.
const inFlight = new WeakMap<Review, Submission>();

function confirmsDecision(sent: Submission, current: MergeCase) {
  return current.version > sent.merge.version && current.reviewer_id && current.reviewer_id !== current.proposer_id
    && draftKey(sent.receipt.customer_id, current, sent.merge.version) === sent.draft
    && (sent.choice === "approve" ? current.status === "applied" || current.status === "approved" : current.status === "rejected");
}

function DecisionForm({ merge, decide, draft }: { merge: MergeCase; decide: Decide; draft: string }) {
  const drafts = useContext(Drafts);
  const [edit, setEdit] = useDraft(draft + ":edit");
  const reason = edit || drafts?.get(draft) || "";
  const submitting = useRef(false);
  const [choice, choose] = useState<Decision>();
  const [attempted, setAttempted] = useState(false);
  const decisionId = useId();
  const reasonId = useId();
  const issue = !choice ? { id: decisionId, message: "請先核對本人驗證證據及關聯影響，再選擇判定。" }
    : !reason.trim() ? { id: reasonId, message: "請填寫覆核依據。" } : null;
  const submit = () => {
    if (submitting.current) return;
    setAttempted(true);
    if (issue || !choice || !confirmImpact({
      subject: `來源 ${merge.source_customer_id}・保留 ${merge.target_customer_id}`, version: merge.version,
      amount: "不移轉款項", effective: "以覆核結果為準",
      consequence: choice === "approve" ? "核准合併並保留原客戶編號關聯。歷史契約、款項與授權不重新編號。"
        : "拒絕合併，保留獨立主檔。",
    })) return;
    submitting.current = true;
    // Review unmounts the editor during preflight. Transfer the exact text
    // before releasing useDraft's unsaved edit and its discard prompt.
    if (drafts) {
      drafts.set(draft, reason);
      setEdit("");
    }
    void decide(choice, reason.trim());
  };
  return <>
    {attempted && issue && <StatePanel kind="invalid" issues={[issue]} />}
    <fieldset aria-describedby={attempted && !choice ? decisionId + "-error" : undefined}><legend>獨立覆核</legend>
      <label><input id={decisionId} type="radio" name="decision" value="approve"
        checked={choice === "approve"} onChange={() => choose("approve")} />確認為同一人，核准合併</label>
      <label><input type="radio" name="decision" value="reject"
        checked={choice === "reject"} onChange={() => choose("reject")} />不同客戶，拒絕合併</label>
      {attempted && !choice && <p id={decisionId + "-error"}>{issue?.message}</p>}
    </fieldset>
    <label>覆核理由<input id={reasonId} name="merge_reason" maxLength={80} value={reason}
      aria-describedby={attempted && issue?.id === reasonId ? reasonId + "-error" : undefined}
      onChange={event => { drafts?.delete(draft); setEdit(event.target.value); }} /></label>
    {attempted && issue?.id === reasonId && <p id={reasonId + "-error"}>{issue.message}</p>}
    <ActionBar primary={{ label: "送出身分判定", run: submit }} condition="" />
  </>;
}

export function MergeReview({ state, onDecision, onReload }: {
  state: ViewState<MergeCase>; onDecision: Decide; onReload: () => void;
}) {
  const { review, outcome, previous, accept } = useReview(state);
  const scope = useContext(ReceiptContext);
  const receipt = scope?.receipt;
  const drafts = useContext(Drafts);
  const dialog = useRef<HTMLDialogElement>(null);
  const awaitingConfirmation = useRef<Submission | null>(null);
  const merge = state.kind === "ready" ? state.value : null;
  const active = receipt && receipt.row.tenant_id === scope.tenantId && receipt.row.customer_id === scope.customerId;
  const inScope = active && merge && receipt.row.tenant_id === merge.tenant_id
    && [merge.source_customer_id, merge.target_customer_id].includes(receipt.row.customer_id)
    && outcome?.kind !== "denied";
  const visible = inScope && receipt.row.duplicate_review_case_ids.includes(merge.id);
  useLayoutEffect(() => {
    if (!review) return;
    let sending = review.snapshot().kind === "sending";
    return review.subscribe(() => {
      const kind = review.snapshot().kind;
      if (sending && kind === "reload") awaitingConfirmation.current = inFlight.get(review) ?? null;
      sending = kind === "sending";
    });
  }, [review]);
  useLayoutEffect(() => {
    const sent = awaitingConfirmation.current;
    if (!sent || !active || outcome?.kind === "reload") return;
    // Customer360Screen catches errors. Both 412 and success yield "reload",
    // but only success refreshes the registration as well as the case. Consume
    // this check once so a later manual lookup cannot turn a 412 into success.
    if (receipt.row === sent.receipt) {
      if (state.kind !== "loading") awaitingConfirmation.current = null;
      return;
    }
    // The new registration can arrive first. Once it drops this case,
    // readReview no longer permits the detail GET to expose its result.
    const removed = !receipt.row.duplicate_review_case_ids.includes(sent.merge.id);
    if (!removed && state.kind === "loading") return;
    awaitingConfirmation.current = null;
    if (receipt.row.id === sent.receipt.id && receipt.row.tenant_id === sent.receipt.tenant_id
        && receipt.row.customer_id === sent.receipt.customer_id && (removed || (inScope && confirmsDecision(sent, merge)))) {
      drafts?.delete(sent.draft);
    }
  }, [active, inScope, receipt, merge, state.kind, outcome, drafts]);
  useLayoutEffect(() => {
    if (visible && dialog.current && !dialog.current.open) dialog.current.showModal();
  }, [visible]);
  if (!receipt?.row.duplicate_review_case_ids.length) return null;
  if (state.kind === "loading") return <StatePanel kind="loading" title="載入合併覆核" />;
  if (state.kind === "error") return <StatePanel kind="failed" title="合併覆核載入失敗" reference={state.problem.correlation_id} retry={onReload} />;
  if (state.kind === "empty") return <StatePanel kind="empty" scope={state.message} updated="未提供" clear={receipt.close} />;
  if (state.kind === "processing") return <StatePanel kind="pending" request={state.receiptId}
    owner="資料覆核人" sent="未提供" last="未提供" next="重查原案" query={onReload} />;
  if (state.kind === "stale" || state.kind === "conflict") return <StatePanel kind="failed" title={state.message}
    reference="合併覆核" retry={onReload} />;
  if (!visible || !merge) return <StatePanel kind="denied" title="無法查看此合併案件" reference="資料覆核人" />;
  const allowed = merge.status === "proposed" && isAllowed(merge.allowed_actions, "decide_customer_merge");
  const draft = draftKey(receipt.row.customer_id, merge);
  const saved = allowed && drafts?.get(draft);
  const prior = allowed && previous && drafts?.get(draftKey(receipt.row.customer_id, merge, previous.version));
  const decide: Decide = async (choice, reason) => {
    if (!allowed || !review || previous || review.snapshot().kind !== "idle") return;
    awaitingConfirmation.current = null;
    inFlight.set(review, { draft, merge, choice, receipt: receipt.row });
    try {
      await review.submit(merge, () => onDecision(choice, reason));
      if (review.snapshot().kind === "reload") onReload();
    } finally {
      inFlight.delete(review);
    }
  };
  return <dialog className="m01-panel m01-drawer" aria-labelledby="merge-title" ref={dialog} onClose={receipt.close}>
    <h2 id="merge-title">重複身分判定・客戶合併異人覆核</h2>
    <button type="button" onClick={() => dialog.current?.close()}>關閉覆核</button>
    <dl className="m01-detail-list">
      <dt>來源客戶</dt><dd>{merge.source_customer_id}</dd><dt>保留客戶</dt><dd>{merge.target_customer_id}</dd>
      <dt>提案人</dt><dd>{merge.proposer_id}</dd><dt>覆核人</dt><dd>{merge.reviewer_id ?? "尚未覆核"}</dd>
      <dt>案件版本</dt><dd>{merge.version}</dd><dt>狀態</dt><dd>{merge.status}</dd>
    </dl>
    <p>相同電話或信箱僅是線索。此摘要未提供本人驗證原件與契約、款項、授權及權益影響表。
      身分待釐清或歸屬有衝突時請關閉覆核，交由資料責任人查證，勿核准合併。</p>
    {previous && <StatePanel kind="changed" viewed={String(previous.version)} current={String(merge.version)}
      differences={<><p>原案 {previous.status}・新版 {merge.status}。舊判定不沿用。</p>
        {prior && <p>原版覆核理由草稿（僅供參考）　{prior}</p>}
        <button onClick={accept}>重新核對身分</button></>} />}
    {outcome?.kind === "unknown" && <StatePanel kind="unknown" request={outcome.request} sent={localTime(outcome.sent)}
      owner="資料覆核人" last="尚未確認" guidance="請查詢原覆核案，確認最新判定。" query={onReload} />}
    {outcome?.kind === "failed" && <StatePanel kind="failed" title="未完成覆核" reference={outcome.reference} retry={onReload} />}
    {!previous && saved && (outcome?.kind === "failed" || outcome?.kind === "unknown") &&
      <p>本版覆核理由草稿（僅供參考）　{saved}</p>}
    {(outcome?.kind === "checking" || outcome?.kind === "sending" || outcome?.kind === "reload") &&
      <StatePanel kind="loading" title="核對判定結果" />}
    {!previous && outcome?.kind === "idle" && (allowed
      ? <DecisionForm key={draft} draft={draft} merge={merge} decide={decide} />
      : <ActionBar condition="僅限有權限且與提案人不同的覆核人決定待審案件。" />)}
  </dialog>;
}
