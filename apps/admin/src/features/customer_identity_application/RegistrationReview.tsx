import { type ReactNode, useContext, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { Drafts, useDraft } from "../../shell/drafts";
import { confirmImpact, StatePanel } from "../../shell/states";
import type { M01Api } from "./api";
import { answerText, blockerLabel, codeLabel, reviewLabel, heldLabel } from "./labels";
import type { Application, LegendFlowRegistration, ReviewWorkspace, SyncInvestigation, ViewState } from "./types";
import { type Attempt, useCommand } from "./useCommand";
import { failedState, isAllowed, KeepOpinion, localTime } from "./viewState";

type Opinion = { fields: string[]; reason: string };

function draftKey(row: LegendFlowRegistration, version = row.version) {
  return JSON.stringify(["review", row.tenant_id, row.customer_id, row.id, version]);
}

function opinion(draft?: string): Opinion {
  return draft ? JSON.parse(draft) : { fields: [], reason: "" };
}

function AttemptState({ attempt, title, query }: { attempt: Attempt; title: string; query: () => void }) {
  if (attempt.kind === "sending") return <StatePanel kind="loading" title={`${title}處理中`} />;
  if (attempt.kind === "stale") return <StatePanel kind="failed" title="網站已有新版，本次結果尚未送出。意見已保留為草稿"
    reference="stale_version" retry={query} />;
  if (attempt.kind === "failed") return <StatePanel kind="failed" title={`${title}未完成：${blockerLabel[attempt.code] ?? attempt.detail}`}
    reference={attempt.reference} retry={query} />;
  if (attempt.kind === "unknown") return <StatePanel kind="unknown" request={attempt.request} sent={localTime(attempt.sent)}
    owner="契約營運" last="尚未確認" guidance="請先查詢原筆。內容不變時再次送出會沿用同一筆，不會重複建立。" query={query} />;
  return null;
}

/** S01.1. The original answers are only read when a reviewer starts, and that read has its own audit. */
export function RegistrationReviewPanel({ api, receipt, started, onStart, onChanged, onQuestion }: {
  api: M01Api;
  receipt: LegendFlowRegistration;
  /** The page keeps this, because every reload of the receipt mounts the panel again. */
  started: boolean;
  onStart: () => void;
  onChanged: () => void;
  onQuestion?: (fields: string[], reason: string) => void;
}) {
  const [state, setState] = useState<ViewState<ReviewWorkspace> | null>(null);
  const latest = useRef(0);
  const load = () => {
    const turn = ++latest.current;
    setState({ kind: "loading" });
    api.getRegistrationReview(receipt.id).then(
      result => { if (turn === latest.current) setState({ kind: "ready", value: result.value }); },
      error => { if (turn === latest.current) setState(failedState<ReviewWorkspace>(error)); },
    );
  };
  const title = useId();
  const resume = useRef(started);
  useEffect(() => { if (resume.current) load(); }, []);
  if (!state) return resume.current ? null : <p className="work-actions">
    <button type="button" onClick={() => { onStart(); load(); }}>開始核對</button>
  </p>;
  return <section className="m01-review" aria-labelledby={title}>
    <h3 id={title}>核對工作區</h3>
    {state.kind === "loading" && <StatePanel kind="loading" title="載入原始答案與版本差異" />}
    {state.kind === "denied" && <StatePanel kind="denied" title="無權限核對此收件，請洽契約營運" reference={state.correlationId ?? "契約營運"} />}
    {state.kind === "error" && <StatePanel kind="failed" title="核對資料載入失敗" reference={state.problem.correlation_id} retry={load} />}
    {state.kind === "ready" && (state.value.version === receipt.version
      ? <Workspace key={draftKey(receipt)} api={api} receipt={receipt} work={state.value} reload={onChanged} onQuestion={onQuestion} />
      : <StatePanel kind="failed" title="網站已有新版，本次結果尚未送出" reference="stale_version" retry={onChanged} />)}
  </section>;
}

function Workspace({ api, receipt, work, reload: reread, onQuestion }: {
  api: M01Api; receipt: LegendFlowRegistration; work: ReviewWorkspace; reload: () => void;
  onQuestion?: (fields: string[], reason: string) => void;
}) {
  const drafts = useContext(Drafts);
  const key = draftKey(receipt);
  const [edit, setEdit] = useDraft(key + ":edit");
  const draft = edit || drafts?.get(key);
  const { fields, reason } = opinion(draft);
  const save = (next: Partial<Opinion>) => {
    drafts?.delete(key);
    setEdit(JSON.stringify({ fields, reason, ...next }));
  };
  // A reload or a correction request unmounts this form. Move the opinion to the stored draft
  // first, so it survives without a question and stays tied to the version it was written on.
  const keep = () => {
    if (drafts && draft) {
      drafts.set(key, draft);
      setEdit("");
    }
  };
  const keeper = useContext(KeepOpinion);
  useLayoutEffect(() => {
    if (!keeper) return;
    keeper.current = keep;
    return () => { keeper.current = null; };
  });
  const reload = () => {
    keep();
    reread();
  };
  const toggle = (field: string) => save({ fields: fields.includes(field) ? fields.filter(item => item !== field) : [...fields, field] });
  const done = useRef(false);
  const review = useCommand("complete_registration_review", () => done.current ? reread() : reload());
  const transfer = useCommand("request_registration_sync_investigation", reload);
  const [attempted, setAttempted] = useState<"accepted" | "not_accepted">();
  const fieldsId = useId();
  const reasonId = useId();
  const etag = `"${work.version}"`;
  const decides = isAllowed(work.allowed_actions, "complete_registration_review");
  const corrects = isAllowed(work.allowed_actions, "request_legendflow_correction");
  const investigates = isAllowed(work.allowed_actions, "request_registration_sync_investigation");
  const waiting = work.corrections.filter(row => !row.resolution);
  const accepts = decides && work.blockers.length === 0;
  const issue = !fields.length ? "不接受時請在原始答案或附件勾選至少一個項目。"
    : !reason.trim() ? "不接受時請填寫理由。" : null;
  const earlier = work.versions.filter(row => row.version < work.version).map(row => row.version).reverse()
    .find(version => drafts?.has(draftKey(receipt, version)));
  const old = earlier === undefined ? null : opinion(drafts?.get(draftKey(receipt, earlier)));

  const conclude = (conclusion: "accepted" | "not_accepted") => {
    const returned = conclusion === "not_accepted";
    setAttempted(conclusion);
    if (returned && issue) return document.getElementById(fields.length ? reasonId : fieldsId)?.focus();
    if (!confirmImpact({
      subject: `客戶 ${work.customer_id}・收件 ${work.registration_id}`, version: work.version, amount: "不適用",
      effective: "送出後立即生效",
      consequence: returned ? `本版不接受 ${fields.join("、")}。原始資料不變，更正要求仍須另外送出。`
        : `完成第 ${work.version} 版核對${waiting.length ? `，並結束 ${waiting.length} 筆更正要求` : ""}。進行中的申辦恢復適用既有 KYC 決定。不代表已簽約、付款或開通。`,
    })) return;
    const body = { conclusion, ...(returned ? { item_codes: fields } : {}), ...(reason.trim() ? { reason_code: reason.trim() } : {}) };
    void review.run(body, async key => {
      await api.completeRegistrationReview(work.registration_id, etag, body, key);
      drafts?.delete(draftKey(receipt));
      setEdit("");
      done.current = true;
    });
  };
  const investigate = () => {
    if (!confirmImpact({ subject: `客戶 ${work.customer_id}・收件 ${work.registration_id}`, version: work.version, amount: "不適用",
      effective: "送出後立即生效", consequence: "附原事件與檔案識別交資訊維運查修，不向客戶索件。" })) return;
    const body = { reason_code: work.state === "sync_failed" ? "source_sync_failed" : "local_original_unverified" };
    void transfer.run(body, key => api.requestSyncInvestigation(work.registration_id, etag, body, key));
  };
  const problem = attempted === "not_accepted" && issue;
  return <>
    <p role="status"><strong>{reviewLabel[work.review_state]}</strong>・固定核對第 {work.version} 版。
      {work.blockers.length > 0 && ` 目前不能完成核對：${work.blockers.map(code => blockerLabel[code] ?? code).join("；")}。`}</p>
    {work.doubts.length > 0 && <div className="m01-callout" role="status">
      <p><strong>尚未釐清的疑點</strong>　本版不可用於新承接，目前也沒有向客戶追問。請提出更正要求，客戶送新版並完成核對後才解除。</p>
      <ul>{work.doubts.map(row => <li key={row.correction_request_id ?? row.decision_id}>{row.decision_id ? "公司承接退回　" : "已取消申辦的更正要求　"}{row.item_codes.join("、")}　{row.decision_id ? "" : row.reason_code + "　"}{localTime(row.raised_at)}</li>)}</ul>
    </div>}
    <div className="m01-review-grid">
      <Checklist receipt={receipt} work={work} />
      <div className="m01-stack">
        <Answers work={work} fields={fields} toggle={decides || corrects ? toggle : undefined} />
        <Files work={work} fields={fields} toggle={decides || corrects ? toggle : undefined} />
        {work.conflicts.length > 0 && <Conflicts work={work} />}
        {decides && <fieldset id={fieldsId} tabIndex={-1} className="m01-opinion"><legend>審查意見與理由（可編輯判斷）</legend>
          {old && <p>第 {earlier} 版未送出的意見（僅供參考）　{old.fields.join("、")}　{old.reason}</p>}
          <p>已勾選疑點 {fields.length ? fields.join("、") : "無"}。自動檢核結果不代表人工結論。</p>
          <label>理由（不接受時必填）<input id={reasonId} name="review_reason" maxLength={80} value={reason}
            aria-describedby={problem ? fieldsId + "-error" : undefined}
            onChange={event => save({ reason: event.target.value })} /></label>
          {problem && <p id={fieldsId + "-error"} role="alert">{problem}</p>}
        </fieldset>}
        <AttemptState attempt={review.attempt} title="核對結論" query={reload} />
        <AttemptState attempt={transfer.attempt} title="同步調查" query={reload} />
        <Actions rows={[
          ["完成本次核對", accepts, () => conclude("accepted"), blockerLabel[work.blockers[0] ?? ""] ?? "目前角色不能作核對結論"],
          ["記錄本版不接受", decides, () => conclude("not_accepted"), work.blockers.includes("review_already_recorded")
            ? "本版已完成核對，不能撤回。事後發現疑點請提出更正要求" : "限有權審查人，且原件已通過校驗"],
          ["帶入更正要求", corrects && !waiting.length && !!onQuestion, () => onQuestion?.(fields, reason.trim()),
            waiting.length ? "已有未結要求，請在下方補充原要求" : corrects ? "收件狀態已變更，請重新讀取"
              : work.blockers.includes("source_check_required") ? blockerLabel.source_check_required! : "須先確認是內容問題，並具契約營運權限"],
          ["轉同步調查", investigates, investigate,
            work.investigations.some(row => row.state === "open") ? "已轉同步調查，等待技術修復" : "僅限網站有提交證據但本地無法驗證的收件"],
        ]} />
      </div>
      <Context receipt={receipt} work={work} />
    </div>
    <Investigations api={api} rows={work.investigations} reload={reload} />
    <CompanyReturns work={work} />
    <Corrections api={api} work={work} fields={fields} supplement={corrects} reload={reload} />
    <History work={work} />
  </>;
}

/** The condition of an unavailable action stays readable instead of the button disappearing. */
function Actions({ rows }: { rows: Array<[label: string, enabled: boolean, run: () => void, condition: string]> }) {
  return <table className="m01-data-table m01-actions"><caption>本版可執行的操作</caption><tbody>
    {rows.map(([label, enabled, run, condition]) => <tr key={label}>
      <th scope="row"><button type="button" className="worklist-reload" disabled={!enabled} onClick={run}>{label}</button></th>
      <td>{enabled ? "可執行" : condition}</td>
    </tr>)}
  </tbody></table>;
}

function Checklist({ receipt, work }: { receipt: LegendFlowRegistration; work: ReviewWorkspace }) {
  const codes = work.inconsistency_codes;
  const problems = (part: string) => codes.filter(code => code.startsWith(part)).map(code => codeLabel[code] ?? code).join("、");
  const damaged = codes.includes("source_damage_confirmed") ? `、${codeLabel.source_damage_confirmed}` : "";
  const rows = [
    ["網站提交", receipt.submission_state === "submitted" ? "已提交" : receipt.submission_state === "sync_failed" ? "同步待查" : "尚未提交"],
    ["身分", work.blockers.includes("identity_review_pending") ? "身分待釐清" : "已由網站驗證"],
    ["問卷", problems("answer_") || (receipt.answers_version ? "檢核通過" : "未提供")],
    ["附件", problems("attachment_") ? problems("attachment_") + damaged : receipt.attachments.length ? `${receipt.attachments.length} 份可讀` : "本次未列附件"],
    ["授權", problems("consent_") || (receipt.consents.length ? `${receipt.consents.length} 項有證據` : "本次未列授權")],
    ["來源版本", work.blockers.includes("source_conflict_open") ? "同版內容衝突" : "一致"],
  ];
  return <table className="m01-data-table"><caption>待核對項目（系統檢核）</caption><tbody>
    {rows.map(([name, status]) => <tr key={name}><th scope="row">{name}</th><td>{status}</td></tr>)}
  </tbody></table>;
}

const sheetNote: Record<string, string> = {
  unstructured: "原件可讀，但沒有逐題格式，請依原件核對。",
  unverified: "原件缺件或雜湊不符，未核對前不顯示內容。",
  restricted: "目前角色只能查看技術資訊，不顯示客戶答案。",
};

function Answers({ work, fields, toggle }: { work: ReviewWorkspace; fields: string[]; toggle?: (field: string) => void }) {
  const [current, previous] = work.answers;
  if (!current || current.registration_version !== work.version) return <p>本版沒有客戶提交的答案。</p>;
  if (current.status !== "available") return <section><h4>原始答案（唯讀）</h4><p role="status">{sheetNote[current.status]}</p></section>;
  const before = previous?.status === "available" ? previous : undefined;
  const ids = [...new Set([...current.items, ...before?.items ?? []].map(row => row.question_id))];
  return <div className="m01-table-scroll"><table className="m01-data-table">
    <caption>原始答案（唯讀）・問卷 {current.answers_version}{previous && !before && "。前次提交無法逐題比較"}</caption>
    <thead><tr><th>題目</th>{before && <th>第 {before.registration_version} 版</th>}<th>第 {current.registration_version} 版</th>
      {before && <th>差異</th>}{toggle && <th>疑點</th>}</tr></thead>
    <tbody>{ids.map(id => {
      const now = answerText(current.items.find(row => row.question_id === id));
      const was = before && answerText(before.items.find(row => row.question_id === id));
      return <tr key={id}><th scope="row">{id}</th>{before && <td>{was}</td>}<td>{now}</td>
        {before && <td>{was === now ? "相同" : <strong>已變更</strong>}</td>}
        {toggle && <td><input type="checkbox" aria-label={`標記疑點 ${id}`} checked={fields.includes(id)} onChange={() => toggle(id)} /></td>}</tr>;
    })}</tbody></table></div>;
}

function Files({ work, fields, toggle }: { work: ReviewWorkspace; fields: string[]; toggle?: (field: string) => void }) {
  const current = work.versions.at(-1);
  if (!current || current.submission_state !== "submitted") return null;
  const before = work.versions.slice(0, -1).reverse().find(row => row.submission_state === "submitted");
  const known = new Map(before?.attachments.map(row => [row.asset_id, row.sha256]));
  const change = (id: string, sha: string) => !before ? "首次提交" : !known.has(id) ? "新附件" : known.get(id) === sha ? "相同" : "內容已變更";
  return <>
    <div className="m01-table-scroll"><table className="m01-data-table"><caption>附件與可讀狀態（唯讀）</caption>
      <thead><tr><th>附件</th><th>版本</th><th>狀態</th><th>與前次比較</th>{toggle && <th>疑點</th>}</tr></thead>
      <tbody>{current.attachments.map(row => <tr key={row.asset_id}><td>{row.asset_id}</td><td>{row.attachment_version}</td>
        <td>{row.state === "readable" ? "可讀" : "不可讀"}</td><td>{change(row.asset_id, row.sha256)}</td>
        {toggle && <td><input type="checkbox" aria-label={`標記疑點 ${row.asset_id}`} checked={fields.includes(row.asset_id)}
          onChange={() => toggle(row.asset_id)} /></td>}</tr>)}</tbody></table>
      {!current.attachments.length && <p>本次未列附件。</p>}</div>
    <div className="m01-table-scroll"><table className="m01-data-table"><caption>授權目的與告知版本（唯讀）</caption>
      <thead><tr><th>目的</th><th>告知版本</th><th>客戶選擇</th></tr></thead>
      <tbody>{current.consents.map(row => <tr key={row.purpose + row.document_version}><td>{row.purpose}</td><td>{row.document_version}</td>
        <td>{row.granted ? "同意" : "未同意"}</td></tr>)}</tbody></table>
      <p>{current.consents.length ? "" : "本次未列授權紀錄。"}未列出的用途視為未確認，不能沿用其他授權。</p></div>
  </>;
}

function Conflicts({ work }: { work: ReviewWorkspace }) {
  return <div className="m01-table-scroll"><table className="m01-data-table"><caption>來源衝突原件（未覆蓋已收版本）</caption>
    <thead><tr><th>收到時間</th><th>來源事件</th><th>宣稱版本</th><th>問卷雜湊</th><th>狀態</th></tr></thead>
    <tbody>{work.conflicts.map(row => <tr key={row.id}><td>{localTime(row.received_at)}</td><td>{row.event_id}</td><td>{row.event_version}</td>
      <td>{row.answer_sha256 ?? "未提供"}</td><td>{row.kept_version === work.version ? "待來源釐清"
        : row.kept_version === null ? "所指版本未保存，不影響本版" : `牴觸第 ${row.kept_version} 版，已由後續版本取代`}</td></tr>)}</tbody></table></div>;
}

function Context({ receipt, work }: { receipt: LegendFlowRegistration; work: ReviewWorkspace }) {
  return <aside aria-label="本案上下文"><h4>本案上下文</h4><dl className="m01-detail-list">
    <dt>客戶</dt><dd>{work.customer_id}</dd>
    <dt>網站收件</dt><dd>{work.registration_id}</dd>
    <dt>來源事件</dt><dd>{receipt.event_id}</dd>
    <dt>資料版本</dt><dd>第 {work.version} 版・問卷 {receipt.answers_version ?? "未提供"}</dd>
    <dt>網站提交</dt><dd>{receipt.submission_state === "submitted" ? localTime(receipt.occurred_at) : "尚無提交證據"}</dd>
    <dt>本地接收</dt><dd>{localTime(receipt.created_at)}</dd>
    <dt>期限</dt><dd>依核定時限（待核定）</dd>
    <dt>覆核制度</dt><dd>是否須第二人覆核待核定</dd>
  </dl></aside>;
}

function Investigations({ api, rows, reload }: { api: M01Api; rows: SyncInvestigation[]; reload: () => void }) {
  if (!rows.length) return null;
  const outcome = { open: "等待技術修復", repaired: "原檔已重新通過檢核", source_damaged: "已確認源檔損壞，轉內容更正",
    superseded: "網站已有新版，本次調查未作結論" };
  return <section aria-label="同步調查"><h4>同步調查</h4>
    {rows.map(row => <article key={row.id} className="m01-callout">
      <p><strong>{outcome[row.state]}</strong>・調查 {row.id}・第 {row.registration_version} 版</p>
      <p>來源事件 {row.source_event_id}・原檔 {row.asset_ids.join("、") || "未列檔案"}・轉入 {localTime(row.created_at)}
        {row.resolved_at && `・結束 ${localTime(row.resolved_at)}`}</p>
      {isAllowed(row.allowed_actions, "resolve_registration_sync_investigation") && <Resolution api={api} row={row} reload={reload} />}
    </article>)}</section>;
}

function Resolution({ api, row, reload }: { api: M01Api; row: SyncInvestigation; reload: () => void }) {
  const command = useCommand("resolve_registration_sync_investigation", reload);
  const [reason, setReason] = useState("");
  const settle = (outcome: "repaired" | "source_damaged") => {
    if (!reason.trim() || !confirmImpact({ subject: `同步調查 ${row.id}`, version: row.version, amount: "不適用", effective: "送出後立即生效",
      consequence: outcome === "repaired" ? "系統會重新核對原檔版本、雜湊與大小，相符才解除。" : "本版改列內容待更正，由契約營運向客戶要求重新提交。" })) return;
    const body = { outcome, reason_code: reason.trim() };
    void command.run(body, key => api.resolveSyncInvestigation(row.id, `"${row.version}"`, body, key));
  };
  return <><label>處理說明<input name="investigation_reason" maxLength={80} value={reason} onChange={event => setReason(event.target.value)} /></label>
    <button type="button" disabled={!reason.trim()} onClick={() => settle("repaired")}>重新驗證原檔並解除</button>
    <button type="button" disabled={!reason.trim()} onClick={() => settle("source_damaged")}>確認源檔損壞</button>
    <AttemptState attempt={command.attempt} title="調查結果" query={reload} /></>;
}

/** Where a question came from. The company's own reason stays with the contract decision. */
function CompanyReturns({ work }: { work: ReviewWorkspace }) {
  if (!work.company_returns.length) return null;
  return <section aria-label="公司承接退回"><h4>公司承接退回的客戶資料</h4>
    <div className="m01-table-scroll"><table className="m01-data-table">
      <thead><tr><th>決定</th><th>申辦</th><th>待更正項目</th><th>更正追蹤</th></tr></thead>
      <tbody>{work.company_returns.map(row => <tr key={row.decision_id}><td>{row.decision_id}<br />第 {row.registration_version} 版・{localTime(row.decided_at)}</td>
        <td>{row.application_id}</td><td>{row.item_codes.join("、")}</td>
        <td>{row.correction_request_id ? `併入要求 ${row.correction_request_id}` : heldLabel[row.held_reason ?? ""] ?? row.held_reason}</td></tr>)}</tbody></table></div>
  </section>;
}

function Corrections({ api, work, fields, supplement, reload }: {
  api: M01Api; work: ReviewWorkspace; fields: string[]; supplement: boolean; reload: () => void;
}) {
  const waiting = work.corrections.filter(row => !row.resolution);
  const original = waiting.find(row => !row.supplements_request_id);
  const notice = { queued: "通知處理中", retry: "通知結果待查", sent: "已送出", manual_recovery: "通知結果待人工查核" };
  if (!work.corrections.length) return null;
  const messages = work.customer_messages;
  return <section aria-label="更正要求"><h4>更正要求與客戶回覆</h4>
    <div className="m01-table-scroll"><table className="m01-data-table">
      <thead><tr><th>要求</th><th>項目</th><th>原因與修正方式（對客）</th><th>內部註記</th><th>通知</th><th>結果</th></tr></thead>
      <tbody>{work.corrections.map(row => <tr key={row.id}><td>{row.id}<br />第 {row.original_registration_version ?? "—"} 版{row.supplements_request_id && "・補充原要求"}</td>
        <td>{row.requested_fields.join("、")}</td><td>{row.reason_code}</td><td>{row.note ?? "—"}</td><td>{notice[row.state]}</td>
        <td>{row.resolution === "resolved" ? "已由核對結論結案" : row.resolution
          ? `申辦已取消，停止追蹤${work.doubts.some(item => item.correction_request_id === row.id) ? "・疑點未釐清" : ""}` : "未結"}</td></tr>)}</tbody></table></div>
    {messages?.status === "unavailable" && <p role="status">客服來源暫時無法取得，不代表客戶沒有回覆。</p>}
    {messages?.status === "available" && (messages.items.length ? <div role="status">
      <p><strong>已收到客戶訊息，但網站原欄位尚未更正。</strong>客服不可代客修改，請以下列案件為背景補充指引。</p>
      <table className="m01-data-table"><tbody>{messages.items.map(row => <tr key={row.case_id}><td>{row.case_id}</td><td>{row.category}</td>
        <td>{row.state}</td><td>{localTime(row.opened_at)}</td></tr>)}</tbody></table>
    </div> : waiting.length > 0 && <p>提出要求後尚無客戶訊息。</p>)}
    {original && supplement && <Supplement api={api} work={work} original={original.id} marked={fields} reload={reload} />}
    {waiting.length > 0 && !supplement && <p>前一則通知確認送達前不能再送出補充。</p>}
    {waiting.length > 0 && <CancelApplication api={api} customerId={work.customer_id} reload={reload} />}
  </section>;
}

function Dialog({ label, title, disabled, children }: { label: string; title: string; disabled?: boolean; children: (close: () => void) => ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  const close = () => dialog.current?.close();
  return <><button type="button" className="worklist-reload" disabled={disabled} onClick={() => dialog.current?.showModal()}>{label}</button>
    <dialog ref={dialog} className="m01-panel m01-drawer" aria-labelledby={id}><h3 id={id}>{title}</h3>
      <button type="button" onClick={close}>返回核對</button>{children(close)}</dialog></>;
}

function Supplement({ api, work, original, marked, reload }: {
  api: M01Api; work: ReviewWorkspace; original: string; marked: string[]; reload: () => void;
}) {
  const command = useCommand("supplement_legendflow_correction", reload);
  const request = work.corrections.find(row => row.id === original)!;
  const [draft, setDraft] = useDraft(JSON.stringify(["supplement", work.tenant_id, original, work.version]));
  const fields = marked.length ? marked : request.requested_fields;
  const send = (close: () => void) => {
    const body = { requested_fields: fields, reason_code: draft.trim(), supplements_request_id: original };
    if (!draft.trim() || !confirmImpact({ subject: `客戶 ${work.customer_id}・原要求 ${original}`, version: work.version, amount: "不適用",
      effective: "以網站回執為準", consequence: `在原要求補充 ${fields.join("、")} 的說明。${draft.trim()}` })) return;
    close();
    void command.run(body, async key => {
      await api.supplementCorrection(work.registration_id, `"${work.version}"`, body, key);
      setDraft("");
    });
  };
  return <><Dialog label="補充原更正要求" title="補充原更正要求・待送出">{close => <>
    <p>原要求　{request.requested_fields.join("、")}　{request.reason_code}</p>
    <p>本次補充項目　{fields.join("、")}</p>
    <label>更精確的修正方式（對客，勿填內部註記）<input name="supplement_reason" maxLength={80} value={draft} onChange={event => setDraft(event.target.value)} /></label>
    <h4>送往網站的補充預覽</h4><p>{fields.join("、")}　{draft}</p>
    <button type="button" disabled={!draft.trim()} onClick={() => send(close)}>送出補充</button></>}</Dialog>
    <AttemptState attempt={command.attempt} title="補充更正要求" query={reload} /></>;
}

function CancelApplication({ api, customerId, reload }: { api: M01Api; customerId: string; reload: () => void }) {
  const command = useCommand("withdraw_application", reload);
  const [state, setState] = useState<ViewState<Application[]>>();
  const [chosen, choose] = useState<string>();
  const [reason, setReason] = useState("");
  const [reply, setReply] = useState("");
  const load = () => {
    setState({ kind: "loading" });
    choose(undefined);
    api.listApplications({ customerId, limit: 200 }).then(
      page => setState({ kind: "ready", value: page.items.filter(row => isAllowed(row.allowed_actions, "withdraw_application")) }),
      error => setState(failedState<Application[]>(error)));
  };
  const cancel = (close: () => void) => {
    const row = state?.kind === "ready" && state.value.find(item => item.id === chosen);
    if (!row || !reason.trim() || !confirmImpact({ subject: `申辦 ${row.id}`, version: row.version, amount: "已付款項由財務另行處理",
      effective: "送出後立即生效", consequence: "只取消這一件申辦。客戶歷史、其他申辦與有效契約不受影響。未釐清的疑點會保留，客戶送新版並完成核對前不可用於新承接。" })) return;
    const body = { reason_code: reason.trim(), ...(reply.trim() ? { note: reply.trim() } : {}) };
    close();
    void command.run({ id: row.id, ...body }, key => api.withdrawApplication(row.id, `"${row.version}"`, body, key));
  };
  return <><Dialog label="客戶取消本次申辦" title="取消本次申辦">{close => <>
    {!state && <button type="button" onClick={load}>載入可取消的申辦</button>}
    {state?.kind === "loading" && <StatePanel kind="loading" title="載入申辦" />}
    {state && state.kind !== "loading" && state.kind !== "ready" && <StatePanel kind="failed" title="申辦載入失敗" reference="M01" retry={load} />}
    {state?.kind === "ready" && (state.value.length ? <>
      <fieldset><legend>選擇要取消的申辦</legend>{state.value.map(row => <label key={row.id}>
        <input type="radio" name="application" checked={chosen === row.id} onChange={() => choose(row.id)} />{row.id}・{row.state}・{localTime(row.created_at)}</label>)}</fieldset>
      <label>取消原因<input name="cancel_reason" maxLength={80} value={reason} onChange={event => setReason(event.target.value)} /></label>
      <label>對客回覆<input name="cancel_reply" maxLength={4000} value={reply} onChange={event => setReply(event.target.value)} /></label>
      <button type="button" disabled={!chosen || !reason.trim()} onClick={() => cancel(close)}>確認取消此申辦</button>
    </> : <p>此客戶目前沒有進行中的申辦。</p>)}</>}</Dialog>
    <AttemptState attempt={command.attempt} title="取消申辦" query={reload} /></>;
}

function History({ work }: { work: ReviewWorkspace }) {
  const rows = [
    ...work.versions.map(row => ({ at: row.created_at, version: row.version, text: `收到網站資料・問卷 ${row.answers_version ?? "未提供"}` })),
    ...work.checks.map(row => ({ at: row.checked_at, version: row.registration_version,
      text: `系統重新檢核・${row.inconsistency_codes.map(code => codeLabel[code] ?? code).join("、") || "通過"}` })),
    ...work.reviews.map(row => ({ at: row.reviewed_at, version: row.registration_version,
      text: `${row.conclusion === "accepted" ? "人工核對完成" : `不接受 ${row.item_codes.join("、")}`}・${row.reviewer_id}・${row.reason_code ?? ""}（${row.ruleset_version}）` })),
  ].sort((a, b) => a.at.localeCompare(b.at));
  return <details><summary>版本與核對紀錄（{rows.length}）</summary><table className="m01-data-table"><thead><tr><th>時間</th><th>版本</th><th>紀錄</th></tr></thead>
    <tbody>{rows.map((row, index) => <tr key={index}><td>{localTime(row.at)}</td><td>第 {row.version} 版</td><td>{row.text}</td></tr>)}</tbody></table></details>;
}
