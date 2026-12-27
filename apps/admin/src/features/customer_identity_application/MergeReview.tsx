import { type ReactNode, useContext, useId, useLayoutEffect, useRef, useState } from "react";
import { Drafts, useDraft } from "../../shell/drafts";
import { ActionBar, confirmImpact, StatePanel } from "../../shell/states";
import type { Review } from "./api";
import { blockerLabel } from "./labels";
import type { MergeCase, MergeImpactSide, MergeStatement, ViewState } from "./types";
import { useCommand } from "./useCommand";
import { isAllowed, localTime, ReceiptContext, type ReviewSubject, useReview } from "./viewState";

type Decision = "approve" | "reject" | "request_changes";
type Decide = (decision: Decision, reason: string) => Promise<void>;

function draftKey(customerId: string, merge: MergeCase, version = merge.version) {
  return JSON.stringify(["merge", merge.tenant_id, customerId, merge.id,
    merge.source_customer_id, merge.target_customer_id, version]);
}

type Submission = { draft: string; merge: MergeCase; choice: Decision; receipt: ReviewSubject };
// Review survives a drawer remount, but is isolated by login and customer.
// Only the active command needs its choice. Never restore it to the form.
const inFlight = new WeakMap<Review, Submission>();

function confirmsDecision(sent: Submission, current: MergeCase) {
  return current.version > sent.merge.version && current.reviewer_id && current.reviewer_id !== current.proposer_id
    && draftKey(sent.receipt.customer_id, current, sent.merge.version) === sent.draft
    && (sent.choice === "approve" ? current.status === "applied" || current.status === "approved"
      : current.status === (sent.choice === "reject" ? "rejected" : "evidence_requested"));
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
  const stopped = mergeBlockers(merge);
  const issue = !choice ? { id: decisionId, message: "請先核對本人驗證證據及關聯影響，再選擇判定。" }
    : !reason.trim() ? { id: reasonId, message: "請填寫覆核依據。" } : null;
  const submit = () => {
    if (submitting.current) return;
    setAttempted(true);
    if (issue || !choice || !confirmImpact({
      subject: `來源 ${merge.source_customer_id}・保留 ${merge.target_customer_id}`, version: merge.version,
      amount: "不移轉款項", effective: "以覆核結果為準",
      consequence: choice === "approve" ? "核准合併並保留原客戶編號關聯。歷史契約、款項與授權不重新編號。"
        : choice === "reject" ? "拒絕合併，保留獨立主檔。" : "身分待釐清，停止本次新承接，請客戶在網站完成身分驗證。",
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
        checked={choice === "approve"} disabled={stopped.length > 0} onChange={() => choose("approve")} />確認為同一人，核准合併</label>
      {stopped.length > 0 && <p className="m01-blocked">不能核准：{stopped.map(code => blockerLabel[code] ?? code).join("；")}</p>}
      <label><input type="radio" name="decision" value="reject"
        checked={choice === "reject"} onChange={() => choose("reject")} />不同客戶，拒絕合併</label>
      <label><input type="radio" name="decision" value="request_changes"
        checked={choice === "request_changes"} onChange={() => choose("request_changes")} />仍無法確定，要求補回本人驗證依據</label>
      {attempted && !choice && <p id={decisionId + "-error"}>{issue?.message}</p>}
    </fieldset>
    <label>覆核理由<input id={reasonId} name="merge_reason" maxLength={80} value={reason}
      aria-describedby={attempted && issue?.id === reasonId ? reasonId + "-error" : undefined}
      onChange={event => { drafts?.delete(draft); setEdit(event.target.value); }} /></label>
    {attempted && issue?.id === reasonId && <p id={reasonId + "-error"}>{issue.message}</p>}
    <ActionBar primary={{ label: "送出身分判定", run: submit }} condition="" />
  </>;
}

function mergeBlockers(merge: MergeCase): string[] {
  return [...merge.identity_evidence_required ? ["identity_evidence_required"] : [], ...merge.impact?.blockers ?? []];
}

/** Only the server's eligible proposal statements can supply identity evidence. */
function identityEvidence(merge: MergeCase): string {
  const proposals = (merge.statements ?? []).filter(row => row.role === "proposal");
  const evidence = [...new Set(proposals.flatMap(row => row.evidence_asset_ids))];
  if (!merge.identity_evidence_required && evidence.length) return evidence.join("、");
  if (proposals.length) return "尚無合格依據。請單獨補入本人驗證依據，勿混入帳號註冊紀錄。";
  if (merge.reason_code === "external_subject_conflict" || merge.reason_code?.startsWith("request_changes:external_subject_conflict:")) {
    return "尚未提供，帳號連結衝突仍待釐清";
  }
  return "尚未提供，目前只有聯絡資料相同的提示";
}

const statusLabel: Record<MergeCase["status"], string> = {
  proposed: "待獨立覆核", approved: "已核准", rejected: "不同客戶，未合併", applied: "已合併", evidence_requested: "身分待釐清，等待本人驗證依據",
};

function Impact({ sides }: { sides: MergeImpactSide[] }) {
  const list = <T,>(rows: T[] | null, show: (row: T) => string) =>
    rows === null ? <strong>來源無法取得</strong> : rows.length ? rows.map(show).join("；") : "無";
  const rows: Array<[string, (side: MergeImpactSide) => ReactNode]> = [
    ["客戶", side => side.customer_id + (side.linked_customer_ids.length ? `（含先前併入 ${side.linked_customer_ids.join("、")}）` : "")],
    ["契約", side => list(side.contracts, row => `${row.contract_id}・${row.state}`)],
    ["款項", side => side.unsettled_money === null ? <strong>來源無法取得</strong> : side.unsettled_money ? "有未了結款項" : "沒有未了結款項"],
    ["權益", side => list(side.portfolios, row => `${row.service_code}・${row.state}`)],
    ["申辦", side => list(side.applications, row => `${row.application_id}・${row.state}`)],
    ["授權", side => list(side.consents, row => `${row.purpose}・${row.document_version}・${row.granted ? "同意" : "未同意"}`)],
  ];
  return <div className="m01-table-scroll"><table className="m01-data-table"><caption>影響清單（唯讀，授權與檢核結論不移轉）</caption>
    <thead><tr><th>項目</th>{sides.map(side => <th key={side.side}>{side.side === "source" ? "來源客戶" : "保留客戶"}</th>)}</tr></thead>
    <tbody>{rows.map(([name, show]) => <tr key={name}><th scope="row">{name}</th>{sides.map(side => <td key={side.side}>{show(side)}</td>)}</tr>)}</tbody>
  </table></div>;
}

/** The first proposal, every added explanation and the decision, in the words of the person who wrote them. */
function Statements({ rows }: { rows: MergeStatement[] }) {
  if (!rows.length) return null;
  return <div className="m01-table-scroll"><table className="m01-data-table"><caption>判定理由紀錄（唯讀）</caption>
    <thead><tr><th>時間</th><th>人員</th><th>說明</th><th>依據</th></tr></thead>
    <tbody>{rows.map((row, index) => <tr key={index}><td>{localTime(row.recorded_at)}</td>
      <td>{row.role === "proposal" ? "提出依據" : "獨立覆核"}・{row.actor_id}</td>
      <td>{row.reason_code}{row.note && `・${row.note}`}</td><td>{row.evidence_asset_ids.join("、") || "未另附"}</td></tr>)}</tbody>
  </table></div>;
}

function EvidenceForm({ merge, propose, done, query }: {
  merge: MergeCase; propose: (body: Record<string, unknown>, key: string) => Promise<unknown>; done: () => void; query: () => void;
}) {
  const command = useCommand("propose_customer_merge", done);
  const [evidence, setEvidence] = useState("");
  const [reason, setReason] = useState("");
  const send = () => {
    const body = { source_customer_id: merge.source_customer_id, target_customer_id: merge.target_customer_id,
      evidence_asset_ids: [evidence.trim()], reason_code: reason.trim() };
    if (!confirmImpact({ subject: `來源 ${merge.source_customer_id}・保留 ${merge.target_customer_id}`, version: merge.version, amount: "不移轉款項",
      effective: "送交獨立覆核", consequence: "補入本人驗證依據後由另一位人員覆核，提出人不能自行核准。" })) return;
    void command.run(body, key => propose(body, key));
  };
  const { attempt } = command;
  return <fieldset><legend>補入本人驗證依據</legend>
    <p>請填客戶在網站完成身分驗證後產生的依據編號。員工勾選或相同電話不能取代本人驗證。</p>
    <label>依據編號<input name="identity_evidence" value={evidence} onChange={event => setEvidence(event.target.value)} /></label>
    <label>說明<input name="identity_reason" maxLength={80} value={reason} onChange={event => setReason(event.target.value)} /></label>
    <button type="button" disabled={!evidence.trim() || !reason.trim() || attempt.kind === "sending"} onClick={send}>送交覆核</button>
    {attempt.kind === "failed" && <StatePanel kind="failed" title={`未送出：${blockerLabel[attempt.code] ?? attempt.detail}`} reference={attempt.reference} retry={query} />}
    {attempt.kind === "unknown" && <StatePanel kind="unknown" request={attempt.request} sent={localTime(attempt.sent)} owner="契約營運"
      last="尚未確認" guidance="請重查原案。內容不變時再次送出會沿用同一筆。" query={query} />}
  </fieldset>;
}

export function MergeReview({ state, onDecision, onReload, onPropose }: {
  state: ViewState<MergeCase>; onDecision: Decide; onReload: () => void;
  onPropose?: (body: Record<string, unknown>, key: string) => Promise<unknown>;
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
      // A request for evidence keeps the case open here. It is this reviewer's own change, not a conflict.
      if (!removed) accept();
    }
  }, [active, inScope, receipt, merge, state.kind, outcome, drafts, accept]);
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
      <dt>案件版本</dt><dd>{merge.version}</dd><dt>狀態</dt><dd>{statusLabel[merge.status]}</dd>
      <dt>本人驗證依據</dt><dd>{identityEvidence(merge)}</dd>
    </dl>
    <Statements rows={merge.statements ?? []} />
    <p>相同電話或信箱僅是線索。身分待釐清或歸屬有衝突時請勿核准合併。</p>
    {merge.impact ? <Impact sides={merge.impact.customers} /> : merge.status === "proposed" && <p role="status">影響清單尚未取得，請重新讀取後再決定。</p>}
    {!previous && onPropose && (merge.status === "evidence_requested" || (merge.status === "proposed" && merge.identity_evidence_required)) &&
      <EvidenceForm merge={merge} propose={onPropose} done={receipt.close} query={onReload} />}
    {previous && <StatePanel kind="changed" viewed={String(previous.version)} current={String(merge.version)}
      differences={<><p>原案 {statusLabel[previous.status]}・新版 {statusLabel[merge.status]}。舊判定不沿用。</p>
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
