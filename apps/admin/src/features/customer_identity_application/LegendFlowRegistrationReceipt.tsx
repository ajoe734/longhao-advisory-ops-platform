import { type ReactNode, useContext, useId, useLayoutEffect, useRef, useState } from "react";
import { Drafts, useDraft } from "../../shell/drafts";
import { ActionBar, confirmImpact, StatePanel } from "../../shell/states";
import type { Review } from "./api";
import { codeLabel } from "./labels";
import type { LegendFlowRegistration as Receipt, OpenCorrection, ViewState } from "./types";
import { isAllowed, KeepOpinion, localTime, ReceiptContext, useReview } from "./viewState";

const stateLabel: Record<Receipt["state"], string> = {
  unsubmitted: "客戶尚未提交",
  sync_failed: "網站同步失敗",
  attachment_unreadable: "文件不可讀",
  data_inconsistent: "資料不一致",
  validated: "已自動檢核",
};

type RequestCorrection = (fields: string[], reason: string, note?: string) => Promise<void>;
type Correction = { fields: string[]; reason: string; note?: string };
/** Items a reviewer marked in the original answers, handed over to the correction drawer. */
export type Marked = { fields: string[]; reason: string };

function draftKey(row: Receipt, version = row.version) {
  return JSON.stringify(["correction", row.tenant_id, row.customer_id, row.id, version]);
}

function correction(draft?: string): Correction {
  return draft ? JSON.parse(draft) : { fields: [], reason: "" };
}

function savedCorrection(drafts: Map<string, string> | null, row: Receipt) {
  const key = draftKey(row);
  return correction(drafts?.get(key + ":edit") ?? drafts?.get(key));
}

// Review is scoped to the login, customer and receipt. An open request resets
// its outcome to idle, so keep the 202 identity across reloads of that Review.
type Submission = {
  key: string; draft: string; version: number; answers: string | null; request?: string;
};
const submissions = new WeakMap<Review, Submission>();

function confirmsCorrection(row: Receipt, sent: Submission) {
  if (!sent.request || draftKey(row, sent.version) !== sent.key) return false;
  const { fields, reason } = correction(sent.draft);
  return row.open_corrections?.some(({ request, original_registration_version }) =>
    request.id === sent.request && original_registration_version === sent.version
    && request.original_answers_version === sent.answers && request.reason_code === reason.trim()
    // M01 sorts the fields on write. Preserve the operator's order in Drafts.
    && request.requested_fields.length === fields.length && fields.every(field => request.requested_fields.includes(field)));
}

function sourceIssue(row: Receipt) {
  // The same rule as the server: until an investigation confirms damage, a file that is
  // missing or different here is a transfer problem. A file the website reports as broken is not.
  const codes = row.inconsistency_codes;
  if (codes.includes("source_damage_confirmed")) return null;
  if (row.state === "sync_failed") return "同步待查";
  if (codes.some(code => code === "attachment_unreadable" || code === "answer_snapshot_unreadable")) return "文件不可讀";
  if (codes.some(code => code.endsWith("_mismatch"))) return "文件校驗不符";
  if (codes.includes("attachment_source_damaged")) return null;
  return row.state === "attachment_unreadable" || row.attachments.some(item => item.state === "unreadable") ? "文件不可讀" : null;
}

function evidence(row: Receipt) {
  return <ul>
    <li>問卷 {row.answers_version ?? "未提供"}・雜湊 {row.answer_sha256 ?? "未提供"}</li>
    {!row.attachments.length && <li>本次未列附件</li>}
    {!row.consents.length && <li>本次未列授權紀錄</li>}
    {row.attachments.map(item => <li key={item.asset_id + ":" + item.attachment_version}>
      附件 {item.asset_id}・{item.media_type}・版本 {item.attachment_version}・{item.state === "readable" ? "可讀" : "不可讀"}・{item.sha256}
    </li>)}
    {row.consents.map((item, index) => <li key={index}>
      {item.purpose}・{item.document_version}・{item.granted ? "同意" : "未同意"}
    </li>)}
    <li>{stateLabel[row.state]} {row.inconsistency_codes.map(code => codeLabel[code] ?? code).join("、")}</li>
  </ul>;
}

function CorrectionForm({ receipt, marked, send }: { receipt: Receipt; marked?: Marked; send: RequestCorrection }) {
  const key = draftKey(receipt);
  const drafts = useContext(Drafts);
  const [edit, setEdit] = useDraft(key + ":edit");
  const draft = edit || drafts?.get(key);
  const { fields, reason, note } = correction(draft);
  const setDraft = (next: Partial<Correction>) => {
    drafts?.delete(key);
    setEdit(JSON.stringify({ reason, fields, ...(note ? { note } : {}), ...next }));
  };
  const keeper = useContext(KeepOpinion);
  const submitting = useRef(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const first = useId();
  const reasonId = useId();
  const [attempted, setAttempted] = useState(false);
  const options = [
    ...(receipt.answers_version ? [["answers_version", "問卷版本 " + receipt.answers_version] as const] : []),
    ...(receipt.attachments.length ? [["attachments", "附件"] as const] : []),
    ...(receipt.consents.length ? [["consents", "授權紀錄"] as const] : []),
  ];
  const known = new Set<string>(options.map(([field]) => field));
  const items = [...options, ...[...new Set([...marked?.fields ?? [], ...fields])].filter(field => !known.has(field))
    .map(field => [field, receipt.attachments.some(row => row.asset_id === field) ? "附件 " + field : "題目 " + field] as const)];
  const taken = useRef<Marked | undefined>(undefined);
  useLayoutEffect(() => {
    if (!marked || taken.current === marked) return;
    taken.current = marked;
    setDraft({ fields: [...new Set([...fields, ...marked.fields])], reason: reason || marked.reason });
    if (!dialog.current?.open) dialog.current?.showModal();
  });
  const issue = !fields.length ? { id: first, message: "請選擇至少一項已確認的內容問題。" }
    : !reason.trim() ? { id: reasonId, message: "請填寫原因與可接受的修正方式。" } : null;
  const submit = () => {
    if (submitting.current) return;
    setAttempted(true);
    if (issue || !draft || !confirmImpact({
      subject: `客戶 ${receipt.customer_id}・收件 ${receipt.id}`, version: receipt.version, amount: "不適用",
      effective: "以網站回執為準", consequence: `向網站提出 ${fields.join("、")} 更正要求。${reason.trim()}。原始資料不變。`,
    })) return;
    submitting.current = true;
    // Preflight unmounts the editor and the review opinion below it. Preserve the exact input of
    // both before releasing useDraft's unsaved edit so the unmount cannot prompt for its disposal.
    keeper?.current?.();
    if (drafts) {
      drafts.set(key, draft);
      setEdit("");
    }
    dialog.current?.close();
    void send(fields, reason.trim(), note?.trim() || undefined);
  };
  return <>
    <ActionBar primary={{ label: "提出更正要求", run: () => dialog.current?.showModal() }} condition="" />
    <dialog ref={dialog} className="m01-panel m01-drawer" aria-labelledby="correction-title">
      <h3 id="correction-title">資料更正要求・待送出</h3>
      <button type="button" onClick={() => dialog.current?.close()}>關閉並保留草稿</button>
      <p>收件 {receipt.id}・來源版本 {receipt.event_version}。只選已確認的內容問題，技術缺漏請查來源。</p>
      {attempted && issue && <StatePanel kind="invalid" issues={[issue]} />}
      <fieldset><legend>更正項目</legend>
        {items.map(([field, label], index) => <label key={field}>
          <input type="checkbox" id={index === 0 ? first : undefined} value={field} checked={fields.includes(field)}
            aria-describedby={attempted && issue?.id === first ? first + "-error" : undefined}
            onChange={event => setDraft({ fields: event.target.checked
              ? [...fields, field] : fields.filter(item => item !== field) })} />{label}
        </label>)}
        {attempted && issue?.id === first && <p id={first + "-error"}>{issue.message}</p>}
      </fieldset>
      <label>原因與可接受修正方式（對客，勿填內部註記）
        <input id={reasonId} name="reason_code" value={reason} maxLength={80}
          aria-describedby={attempted && issue?.id === reasonId ? reasonId + "-error" : undefined}
          onChange={event => setDraft({ reason: event.target.value })} />
      </label>
      {attempted && issue?.id === reasonId && <p id={reasonId + "-error"}>{issue.message}</p>}
      <h4>送往網站的要求預覽</h4>
      <p>{items.filter(([field]) => fields.includes(field)).map(([, label]) => label).join("、")}　{reason}</p>
      <p>網站通知文案與連結尚無回傳，提出要求不代表已聯絡。</p>
      <label>內部註記（不寄給客戶）
        <input name="internal_note" value={note ?? ""} maxLength={4000} onChange={event => setDraft({ note: event.target.value })} />
      </label>
      <ActionBar primary={{ label: "送出更正要求", run: submit }} condition="" />
    </dialog>
  </>;
}

function CorrectionStatus({ request, sent, queued, query }: {
  request: string; sent: string; queued: boolean; query: () => void;
}) {
  const info = { request, sent: localTime(sent), owner: "契約營運", last: "未取得通知回執", query };
  return queued
    ? <StatePanel kind="pending" {...info} next="已有未結要求，請查原通知回執" />
    : <StatePanel kind="unknown" {...info} guidance="通知結果待查。請查詢原筆，核對網站回執。" />;
}

function OriginalCorrection({ item, query }: { item: OpenCorrection; query: () => void }) {
  const { request, job_id, original_registration_version } = item;
  const reference = request.provider_reference;
  const confirmed = request.state === "sent" && typeof reference === "string"
    && reference.trim().length > 0 && reference.length <= 256;
  return <section>
    <h3>已有未結要求・{request.id}</h3>
    <dl className="m01-detail-list">
      <dt>原收件版本</dt><dd>{original_registration_version ?? "未提供"}・問卷 {request.original_answers_version ?? "未提供"}</dd>
      <dt>更正項目</dt><dd>{request.requested_fields.join("、")}</dd>
      <dt>原因與修正方式</dt><dd>{request.reason_code}</dd>
      <dt>提出時間</dt><dd>{localTime(request.created_at)}</dd>
      <dt>通知工作</dt><dd>{job_id ?? "待查"}</dd>
    </dl>
    {confirmed ? <>
      <p role="status">網站通知已送出・原通知回執 {reference}。仍須人工核對，要求尚未結案。</p>
      <button type="button" onClick={query}>查詢原筆</button>
    </> : <CorrectionStatus request={request.id} sent={request.created_at} queued={request.state === "queued"} query={query} />}
  </section>;
}

export function LegendFlowRegistrationReceipt({ state, onReload, onRequestCorrection, onOpenMerge, renderReview }: {
  state: ViewState<Receipt>;
  onReload: () => void;
  onRequestCorrection: RequestCorrection;
  /** Without a question handler this receipt has no correction drawer to open. */
  renderReview?: (receipt: Receipt, question?: (fields: string[], reason: string) => void) => ReactNode;
  onOpenMerge: (mergeCaseId: string | null) => void;
}) {
  const { review, outcome, previous, accept } = useReview(state);
  const drafts = useContext(Drafts);
  const scope = useContext(ReceiptContext);
  const select = scope?.select;
  const outside = state.kind === "ready" &&
    (state.value.customer_id !== scope?.customerId || state.value.tenant_id !== scope.tenantId);
  const active = state.kind === "ready" && !outside && outcome?.kind !== "denied" ? state.value : null;
  const submittedHere = useRef<Review | null>(null);
  const [marked, setMarked] = useState<Marked>();
  const keeper = useRef<(() => void) | null>(null);
  const sent = review && submissions.get(review);
  const confirmed = active && sent && drafts?.get(sent.key) === sent.draft && confirmsCorrection(active, sent) ? sent : null;
  useLayoutEffect(() => {
    if (!active || !review) return;
    // The original screen reloads after a lost response, unless it was
    // unmounted. Only the screen still viewing this Review can recover it.
    if (outcome?.kind === "reload" || (outcome?.kind === "reconciling" && submittedHere.current !== review)) {
      onReload();
    }
  }, [active, review, outcome, onReload]);
  useLayoutEffect(() => {
    if (!review || !confirmed || submissions.get(review) !== confirmed) return;
    if (drafts?.get(confirmed.key) === confirmed.draft) drafts.delete(confirmed.key);
    submissions.delete(review);
  }, [review, confirmed, drafts]);
  useLayoutEffect(() => {
    select?.(active ? { row: active, close: () => onOpenMerge(null) } : null);
    return () => select?.(null);
  }, [active, select, onOpenMerge]);

  if (state.kind === "loading") return <StatePanel kind="loading" title="載入網站註冊收件" />;
  if (outside || state.kind === "denied" || outcome?.kind === "denied") return <>
    <StatePanel kind="denied" title="無權限查看此收件，請洽契約營運"
      reference={state.kind === "denied" ? state.correlationId ?? "契約營運" : "契約營運"} />
    <button type="button" onClick={onReload}>重新核對收件權限</button>
  </>;
  if (state.kind === "error") return <StatePanel kind="failed" title={state.problem.code === "awaiting_new_version" ? "新版尚未可讀，原版已停止送出" : "收件載入失敗"} reference={state.problem.correlation_id} retry={onReload} />;
  if (state.kind === "empty") return <StatePanel kind="empty" scope={state.message} updated="未提供" clear={onReload} />;
  if (state.kind === "processing") return <StatePanel kind="pending" request={state.receiptId} owner="契約營運"
    sent="未提供" last="未提供" next="重查收件" query={onReload} />;
  const receipt = state.value;
  if (state.kind === "stale" || state.kind === "conflict") return <StatePanel kind="failed" title={state.message}
    retry={onReload} reference={receipt.id} />;
  const issue = sourceIssue(receipt);
  const permitted = isAllowed(receipt.allowed_actions, "request_legendflow_correction");
  const open = receipt.open_corrections ?? [];
  const editable = !open.length && permitted && receipt.submission_state === "submitted" && !issue
    && receipt.state !== "unsubmitted";
  const draftReference = (row: Receipt, label: string) => {
    if ((!permitted && !open.length) || row.customer_id !== receipt.customer_id) return null;
    const key = draftKey(row);
    const draft = savedCorrection(drafts, row);
    if (!draft.reason || confirmed?.key === key) return null;
    const unsent = sent?.key !== key && outcome?.kind === "idle";
    return <p>{label}{unsent ? "未送出" : "更正"}草稿（僅供參考）　{draft.fields.join("、")}　{draft.reason}</p>;
  };
  const send: RequestCorrection = async (fields, reason, note) => {
    if (!review || !editable || previous || review.snapshot().kind !== "idle") return;
    const key = draftKey(receipt);
    const draft = drafts?.get(key);
    submittedHere.current = review;
    submissions.delete(review);
    // Capture the acknowledgment before the screen's automatic GET can
    // replace it. A lost response has no request ID to match, even if the
    // next GET returns an identical request from another operator.
    const unsubscribe = review.subscribe(() => {
      const result = review.snapshot();
      if (draft && (result.kind === "acknowledged" || result.kind === "reconciling")) {
        submissions.set(review, { key, draft, version: result.version, answers: receipt.answers_version,
          request: result.kind === "acknowledged" ? result.request : undefined });
      }
    });
    try {
      await review.submit(receipt, () => onRequestCorrection(fields, reason, note));
    } finally {
      unsubscribe();
    }
  };
  return <section className="m01-panel" aria-labelledby="legendflow-receipt-title">
    <h2 id="legendflow-receipt-title">客戶 360・資料核對模式</h2>
    {open.map(item => <OriginalCorrection key={item.request.id} item={item} query={onReload} />)}
    {(open.length > 0 || outcome?.kind !== "idle") && draftReference(receipt, "本版")}
    {!open.length && (permitted || receipt.open_corrections) &&
      (outcome?.kind === "unknown" || outcome?.kind === "acknowledged") &&
      <CorrectionStatus request={outcome.request} sent={outcome.sent} queued={outcome.kind === "acknowledged"} query={onReload} />}
    {previous && <>
      <p>網站已有新版，請重新核對受影響項目。檢視新版不會完成核對或關閉更正要求。</p>
      <StatePanel kind="changed" viewed={`v${previous.version}`} current={`v${receipt.version}`} differences={<>
        <h3>原版</h3>{evidence(previous)}
        {draftReference(previous, "原版")}
        <h3>新版</h3>{evidence(receipt)}
        <button type="button" onClick={accept}>核對新版</button>
      </>} />
    </>}
    <p><strong>{stateLabel[receipt.state]}</strong>・來源版次 {receipt.event_version}。自動檢核不代表人員覆核或開通服務。</p>
    <dl className="m01-detail-list">
      <dt>收件 ID</dt><dd>{receipt.id}</dd>
      <dt>客戶</dt><dd>{receipt.customer_id}</dd>
      <dt>來源事件</dt><dd>{receipt.event_id}</dd>
      <dt>網站提交時間</dt><dd>{receipt.submission_state === "submitted" ? localTime(receipt.occurred_at) : "尚無提交證據"}</dd>
      <dt>本地接收時間</dt><dd>{localTime(receipt.created_at)}</dd>
    </dl>
    <h3>原始問卷、附件與授權（唯讀摘要）</h3>
    {evidence(receipt)}
    {issue && <StatePanel kind="returned" issue={`${issue}・來源待查 ${receipt.reason_code ?? ""}`}
      owner="資訊維運" method="先查網站原件與本地同步，核對版本及雜湊。請勿要求客戶重送。"
      release="驗證來源可讀且一致後再核對。確認源檔損壞才轉內容更正。" reviewPoint="本筆收件" />}
    {outcome?.kind === "failed" && <StatePanel kind="failed" title="更正要求未送出" reference={outcome.reference} retry={onReload} />}
    {(outcome?.kind === "checking" || outcome?.kind === "sending" || outcome?.kind === "reconciling" || outcome?.kind === "reload") &&
      <StatePanel kind="loading" title="正在核對更正要求" />}
    {!open.length && outcome?.kind === "idle" &&
      <button type="button" onClick={onReload}>查來源證據</button>}
    {!previous && receipt.duplicate_review_case_ids.length > 0 && <aside className="m01-callout" role="status">
        <strong>身分疑似重複・身分待釐清</strong>
        <p>聯絡資料相同不足以認定本人。釐清前請停止本次新承接，依網站身分驗證程序補回證據。</p>
        {receipt.duplicate_review_case_ids.map(id => <button key={id} onClick={() => onOpenMerge(id)}>開啟合併覆核 {id}</button>)}
      </aside>}
    <KeepOpinion.Provider value={keeper}>
      {!previous && !open.length && outcome?.kind === "idle" && <>
        {editable ? <CorrectionForm key={draftKey(receipt)} receipt={receipt} marked={marked} send={send} /> :
          !issue && <p>目前角色或收件狀態不能建立更正要求。</p>}
      </>}
      {!previous && outcome?.kind === "idle" && renderReview?.(receipt, editable ? (fields, reason) => setMarked({ fields, reason }) : undefined)}
    </KeepOpinion.Provider>
  </section>;
}
