import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { idempotencyKey, taipeiTime, type DevIdentity } from "../../shell/runtime";
import { confirmImpact, StatePanel } from "../../shell/states";
import { RestoredDraft } from "./CaseForms";
import { useDraftFields, type CaseDraft } from "./caseDraft";
import { EvidenceSelection, canCite, evidenceCandidates } from "./EvidenceSelection";
import { FILING_STATE_LABEL } from "./labels";
import { filingId, M04ApiError, validNoFiling, validSummary, type FetchM04Api, type Versioned } from "./api";
import type { AmlCaseInvestigation, FilingCommand, FilingHistory, FilingRevision, FilingSummary, NoFilingDecision } from "./types";

export function filingReader(identity: DevIdentity | null) {
  return identity?.actor_type === "human" && filingId(identity.actor_id) && identity.authorization?.trim()
    && Array.isArray(identity.roles) && (identity.roles.includes("aml_officer") || identity.roles.includes("aml_supervisor"))
    ? identity : null;
}

type Request = {
  key: string; version: number; body: FilingCommand; sent: string; actor: string;
  revision: number; document?: string; submission?: string; confirmedPending?: boolean;
};

// Owned by Screens' identity-scoped case memory. Only unresolved commands
// survive navigation. No history, authorizations or form drafts are cached.
export type FilingMemory = {
  subject?: string;
  pending?: Request;
  conflict?: Request;
};

type Props = {
  item: AmlCaseInvestigation;
  api: FetchM04Api;
  identity: DevIdentity;
  memory: FilingMemory;
  draft: CaseDraft;
  noteVersion: (version: number) => void;
  refresh: () => void;
  leave: () => void;
  settle?: ReactNode;
};

type Read = { kind: "loading" | "denied" | "failed" | "changed" | "unknown" }
  | { kind: "ready"; history: FilingHistory };

// DEV-4 has no allowed_actions in the filing body. Require the dedicated
// authorized GET, the authenticated staff role AND current case scope. After
// the relationship decision only command_aml_filing remains. Whoever
// investigated the case cannot review its filing, even with both roles.
function authority({ item, identity }: Props, history: FilingHistory) {
  const filing = item.allowed_actions.includes("command_aml_filing");
  const officer = identity.roles.includes("aml_officer") && (filing || item.allowed_actions.includes("add_aml_case_action"));
  const reviewer = identity.roles.includes("aml_supervisor") && (filing || item.allowed_actions.includes("decide_aml_case"))
    && item.actions.every(row => row.actor_id !== identity.actor_id || row.action.startsWith("decision_"))
    && (item.assignee_id === null || (filingId(item.assignee_id) && item.assignee_id !== identity.actor_id))
    && history.revisions.every(row => row.document.maker_id !== identity.actor_id);
  return { officer, reviewer };
}

const settledStates = ["cleared", "rejected", "closed"];

// As in the service, a decision not to file holds until a draft is added after it.
const standingNoFiling = (history: FilingHistory) =>
  history.no_filing_decisions?.find(row => (row.revision ?? 0) === history.revisions.length);

// A sent filing without an accepted receipt cannot be declared unnecessary, not even behind a later draft.
function canDecline(item: AmlCaseInvestigation, history: FilingHistory) {
  const sent = history.revisions.filter(row => row.intent).at(-1);
  return settledStates.includes(item.state) && !standingNoFiling(history)
    && (!sent || sent.state === "accepted" && sent !== history.revisions.at(-1));
}

function allowed(props: Props, history: FilingHistory, body: FilingCommand) {
  const { officer, reviewer } = authority(props, history);
  const current = history.revisions.at(-1);
  const item = props.item;
  switch (body.action) {
    case "draft":
    case "correct":
      return officer && !!body.content.trim() && body.restricted_evidence_ids.every(filingId)
        && canCite(item, body.restricted_evidence_ids)
        && (body.action === "correct" ? !!current?.receipt && body.correction_of === current.revision : !current?.intent);
    case "return":
    case "approve":
      return reviewer && !!body.reason.trim() && current?.state === "draft" && current.version === item.version
        && body.revision === current.revision && body.document_sha256 === current.document_sha256;
    case "submit":
      return officer && current?.state === "approved" && current.version === item.version
        && current.decision?.case_version === item.version && current.revision === body.revision
        && current.approval_sha256 === body.approval_sha256;
    case "no_filing":
      return reviewer && canDecline(item, history) && !!body.reason.trim() && canCite(item, body.restricted_evidence_ids);
  }
}

function canRecover(props: Props, history: FilingHistory, request: Request) {
  const { officer, reviewer } = authority(props, history);
  const { body, actor } = request;
  if (actor !== props.identity.actor_id) return false;
  if (body.action === "submit") {
    // Never let a lookup become a first submission. GET alone cannot prove
    // which key committed the intent. The service resolves that original key.
    const row = history.revisions[body.revision - 1];
    return officer && row?.intent?.submitted_by === actor && row.document_sha256 === request.document
      && row.approval_sha256 === body.approval_sha256 && row.decision?.case_version === request.version
      && (!request.submission || row.submission_id === request.submission);
  }
  if (body.action === "draft" || body.action === "correct") {
    return officer && canCite(props.item, body.restricted_evidence_ids);
  }
  return reviewer;
}

function matches(props: Props, history: FilingHistory, request: Request, response: Versioned<FilingSummary | NoFilingDecision>, lookup: boolean) {
  const { value, replayed } = response;
  const { body, version, revision } = request;
  if (value.state === "no_filing" || body.action === "no_filing") {
    return value.state === "no_filing" && body.action === "no_filing" && validNoFiling(value) && value.version === version + 1
      && (value.revision ?? 0) === revision && value.reviewer_id === request.actor && value.reason === body.reason
      && value.restricted_evidence_ids.join() === body.restricted_evidence_ids.join();
  }
  if (!validSummary(value, props.item.tenant_id) || value.revision !== revision || value.version <= version) return false;
  if (body.action === "submit") {
    const original = history.revisions[revision - 1];
    return value.approval_sha256 === body.approval_sha256 && value.document_sha256 === request.document
      && !!value.submission_id && (!lookup || (replayed && original?.submission_id === value.submission_id
        && (!value.receipt || original.intent?.provider === value.receipt.provider)
        && (!original.receipt || original.receipt.receipt_id === value.receipt?.receipt_id
          && original.state === value.state)));
  }
  if (value.version !== version + 1) return false;
  if (body.action === "draft" || body.action === "correct") return value.state === "draft";
  return value.document_sha256 === body.document_sha256 && value.state === (body.action === "approve" ? "approved" : "returned");
}

export function FilingWorkbench(props: Props) {
  const { item, identity, api, memory, draft, refresh, leave, noteVersion, settle } = props;
  const [read, setRead] = useState<Read>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const active = useRef(false);
  const sending = useRef(false);
  const subject = JSON.stringify([item.tenant_id, item.id, item.customer_id, item.application_id, identity.actor_id]);
  useLayoutEffect(() => {
    let live = true;
    active.current = true;
    if (!filingId(item.id) || !filingId(item.tenant_id) || (memory.subject && memory.subject !== subject)) {
      setRead({ kind: "denied" });
    } else {
      memory.subject = subject;
      api.getFiling(item).then(({ value }) => {
        if (!live) return;
        noteVersion(value.version);
        setRead(value.version === item.version ? { kind: "ready", history: value } : { kind: "changed" });
      }).catch(failure => {
        if (!live) return;
        const status = failure instanceof M04ApiError ? failure.problem.status : 0;
        if (status === 412) noteVersion(failure.problem.current_version);
        setRead({ kind: [401, 403, 404].includes(status) ? "denied" : status === 412 ? "changed" : "failed" });
      });
    }
    return () => { live = false; active.current = false; };
  }, [api, item, memory, noteVersion, subject]);

  async function send(body: FilingCommand, original?: Request) {
    if (!active.current || read.kind !== "ready" || sending.current || memory.conflict) return;
    const history = read.history;
    if (original ? memory.pending !== original || !canRecover(props, history, original)
      : memory.pending || !allowed(props, history, body)) return;
    const current = history.revisions.at(-1);
    const revision = "revision" in body ? body.revision : history.revisions.length + (body.action === "no_filing" ? 0 : 1);
    const consequence = {
      draft: "保留原稿，將新稿送主管核決。", correct: "保留原申報與回執，補正稿須重新核決。",
      approve: "核准本版全文與附件，供授權人員提交。", return: "保留本版與理由，退回專責補正。",
      submit: "依核准版本提交。未取得回執前，請只查詢原申報。",
      no_filing: "記錄整案不申報及理由。未提交的稿件不再可用，關係狀態不變。其後建立新稿時須重新判斷。",
    };
    if (!original && !confirmImpact({
      subject: "受限案件 " + item.id, version: "案件 " + item.version + "・" + draftName(revision),
      amount: "不適用", effective: "依核定流程", consequence: consequence[body.action],
    })) return;
    const request: Request = original ?? {
      key: idempotencyKey("aml_filing"), version: item.version, actor: identity.actor_id,
      body, revision, document: current?.document_sha256, sent: new Date().toISOString(),
    };
    // Reserve before dispatch: unmount or a lost response must not free a key.
    if (!original && body.action !== "submit") {
      draft.send(body.action === "approve" || body.action === "return" ? reviewSection(revision)
        : body.action === "no_filing" ? "filing-none" : "filing");
    }
    request.confirmedPending = false;
    memory.pending = request;
    sending.current = true;
    setBusy(true);
    setError("");
    try {
      const response = await api.commandFiling(item.id, `"${request.version}"`, request.body, request.key);
      if (!active.current) return;
      if (!matches(props, history, request, response, !!original)) throw new Error("Unverified filing response");
      noteVersion(response.value.version);
      if (response.value.state === "pending" && response.value.submission_id) {
        request.submission = response.value.submission_id;
        request.confirmedPending = true;
      } else delete memory.pending;
      refresh();
    } catch (failure) {
      if (!active.current) return;
      const problem = failure instanceof M04ApiError ? failure.problem : undefined;
      const status = problem?.status;
      if (status === 412 && typeof problem?.current_version === "number") noteVersion(problem.current_version);
      if (status === 401 || status === 403 || status === 404) {
        if (!original) delete memory.pending;
        setRead({ kind: "denied" });
      } else if (status === 412 && !original) {
        delete memory.pending;
        // The original text stays available for comparison only, never prefilled over a newer revision.
        memory.conflict = request;
        setRead({ kind: "changed" });
      } else if (!original && status && [400, 422, 428].includes(status)) {
        delete memory.pending;
        draft.refused();
        setError("申報未受理，請核對全文、理由及引用證據。");
      } else if (!original && status === 409 && body.action !== "submit") {
        delete memory.pending;
        draft.refused();
        setError("申報版本或證據不符，請重新讀取並核對補正內容。");
      } else {
        setRead({ kind: "unknown" });
      }
    } finally {
      sending.current = false;
      if (active.current) setBusy(false);
    }
  }

  const { pending, conflict } = memory;
  return <section className="m04-filing m04-stack" aria-labelledby="m04-filing-title">
    <div className="m04-buttons">
      <button onClick={leave} disabled={busy}>返回案件明細</button>
      <button onClick={refresh} disabled={busy || read.kind === "loading"}>重讀申報紀錄</button>
    </div>
    <h1 id="m04-filing-title">受限申報、留存與後續覆核</h1>
    {read.kind === "loading" && <StatePanel kind="loading" title="讀取受限申報" />}
    {read.kind === "denied" && <StatePanel kind="denied" title="申報功能目前不可用" reference="無權限或未提供服務" />}
    {read.kind === "failed" && <StatePanel kind="failed" title="無法驗證申報紀錄" reference="請重讀原案" retry={refresh} />}
    {read.kind === "changed" && <p role="alert">案件版本已變更，請重讀申報紀錄並比較差異。{conflict && `原案件版本 ${conflict.version}。`}</p>}
    {read.kind === "unknown" && pending && <StatePanel kind="unknown" request={draftName(pending.revision)} sent={pending.sent}
      owner="原操作人" last="尚待確認" guidance="請先重讀申報紀錄，再核對原請求。" query={refresh} />}
    {busy && <p role="status">處理中，請勿重複操作。</p>}
    {error && <p role="alert">{error}</p>}
    {read.kind === "ready" && <FilingDetail {...props} history={read.history} busy={busy} send={send} />}
    {read.kind === "ready" && settle && !memory.pending && <section className="panel m04-stack" aria-label="受限結案與後續覆核">
      <h3>受限結案與後續覆核</h3>
      {item.state !== "closed" && <p>{closingBasis(read.history)}</p>}
      {settle}
    </section>}
  </section>;
}

const draftName = (revision: number) => revision ? `稿版 ${revision}` : "尚未建稿";

function closingBasis(history: FilingHistory) {
  if (history.revisions.at(-1)?.state === "accepted") return "申報已取得收件回執。";
  if (standingNoFiling(history)) return "主管已決定不申報。";
  return "尚未取得收件回執，主管也沒有決定不申報，目前不能結案。";
}

// A reason belongs to the exact revision it was written for.
const reviewSection = (revision: number) => `filing-review-${revision}`;

type DetailProps = Props & {
  history: FilingHistory;
  busy: boolean;
  send: (body: FilingCommand, original?: Request) => Promise<void>;
};

function FilingDetail(props: DetailProps) {
  const { item, history, memory, draft: unsent, busy, send } = props;
  const rows = history.revisions;
  const latest = rows.at(-1);
  const [selected, select] = useState(rows.length);
  const row = rows[selected - 1];
  const [{ content }, write, restoredContent] = useDraftFields(unsent, "filing", { content: "" });
  const [ids, setIds] = useState<string[]>([]);
  const [{ reason }, explain, restoredReason] = useDraftFields(unsent, reviewSection(rows.length), { reason: "" });
  const [compared, setCompared] = useState(false);
  const { officer, reviewer } = authority(props, history);
  const { pending, conflict } = memory;
  const recovering = pending && canRecover(props, history, pending);
  const needsComparison = conflict && !compared;
  const current = selected === rows.length;
  const available = !pending && !needsComparison && current;
  const draft: FilingCommand = latest?.receipt
    ? { action: "correct", correction_of: latest.revision, content, restricted_evidence_ids: ids }
    : { action: "draft", content, restricted_evidence_ids: ids };
  const decision = row && { revision: row.revision, document_sha256: row.document_sha256, reason };
  const submit: FilingCommand | undefined = row?.approval_sha256
    ? { action: "submit", revision: row.revision, approval_sha256: row.approval_sha256 } : undefined;
  const editable = available && officer && (!latest?.intent || latest.receipt);
  const declined = standingNoFiling(history);
  const stale = row && (row.state === "approved" || row.state === "draft") && row.version !== item.version;
  // An intent ID from an earlier 202 still binds future lookups. It cannot
  // authenticate the receipt when the lookup response itself was lost.
  const confirmedPending = pending?.confirmedPending && rows[pending.revision - 1]?.state === "pending";
  const hiddenReceipt = pending?.body.action === "submit" && !confirmedPending;
  return <>
    {pending && !busy && <StatePanel kind={confirmedPending ? "pending" : "unknown"}
      request={pending.submission ?? `${draftName(pending.revision)}・案件版本 ${pending.version}`}
      owner="原操作人" sent={pending.sent} last="本次讀取僅核對已存紀錄"
      next="請查原申報" guidance="待核對原鍵，歷程不能證明這次請求已完成。" />}
    {pending && !busy && (recovering
      ? <div className="m04-buttons"><button onClick={() => void send(pending.body, pending)}>
        {pending.body.action === "submit" ? "查原申報／回存回執" : "核對原請求"}
      </button></div>
      : <p role="alert">無法核對原意圖或操作權限，請由原操作人查明。禁止另送。</p>)}
    {needsComparison && <StatePanel kind="changed" viewed={String(conflict.version)} current={String(item.version)}
      differences={<>
        <p>原操作{draftName(conflict.revision)}，目前稿版 {latest?.revision ?? "無"}。原全文摘要 {conflict.document ?? "無"}。</p>
        {officer && "content" in conflict.body && <details><summary>原輸入內容（僅供比對）</summary>
          <p className="m04-evidence-preview">{conflict.body.content}</p></details>}
        {item.version > conflict.version
          ? <button onClick={() => { delete memory.conflict; setCompared(true); }}>確認差異並使用新版</button>
          : <p>尚未取得新版，請稍後重讀。</p>}
      </>} />}
    <div className="m04-filing-layout">
      <section className="panel m04-stack" aria-label="申報版本">
        <h3>申報版本</h3>
        {!rows.length && <p>尚未建稿</p>}
        {rows.slice().reverse().map(rev => <button key={rev.revision} aria-pressed={selected === rev.revision}
          disabled={busy} onClick={() => select(rev.revision)}>
          第 {rev.revision} 版・{hiddenReceipt && pending.revision === rev.revision ? "原請求待查" : FILING_STATE_LABEL[rev.state]}
        </button>)}
      </section>
      <section className="panel m04-stack" aria-label="申報內容與核決">
        {row && <Revision row={row} awaiting={!!hiddenReceipt && pending.revision === row.revision} />}
        {!current && <p>歷史版本僅供核對。請選擇最新稿版辦理。</p>}
        {history.no_filing_decisions?.map(decision => <NoFiling key={decision.version} decision={decision} standing={decision === declined} />)}
        {available && stale && !declined && <p role="alert">案件已異動，須重建稿件並重新核決。</p>}
        {available && !officer && !reviewer && <p>目前無可確認的申報操作權限，僅供調閱。</p>}
        {available && reviewer && !stale && row?.state === "draft" && decision && <>
          <RestoredDraft shown={restoredReason} />
          <label>核決理由或退回缺項
            <textarea required autoComplete="off" spellCheck={false} value={reason} disabled={busy}
              onChange={event => explain({ reason: event.target.value })} />
          </label>
          <div className="m04-buttons">
            <button disabled={busy || !reason.trim()} onClick={() => void send({ action: "return", ...decision })}>退回申報稿</button>
            <button className="primary" disabled={busy || !reason.trim()} onClick={() => void send({ action: "approve", ...decision })}>核准此版本</button>
          </div>
        </>}
        {available && submit && allowed(props, history, submit) && <div className="m04-buttons">
          <button className="primary" disabled={busy} onClick={() => void send(submit)}>提交核准版本</button>
        </div>}
        {available && row?.state === "pending" && <p>請由持有原請求的提交人查詢。此處只能重讀已存紀錄。</p>}
        {available && reviewer && canDecline(item, history) && <NoFilingForm item={item} unsent={unsent} busy={busy} first={!rows.length} send={send} />}
        {editable && <details open={restoredContent || !latest || latest.state === "returned" || latest.state === "correction_required" || stale}>
          <summary>{latest?.receipt ? "製作補正版本" : "建立新稿"}</summary>
          <div className="m04-stack">
            <RestoredDraft shown={restoredContent} />
            <label>申報全文（依據、類別與事實時間線）
              <textarea rows={5} required autoComplete="off" spellCheck={false} value={content} disabled={busy}
                onChange={event => write({ content: event.target.value })} />
            </label>
            <EvidenceSelection mode="multiple" legend="本稿引用受限附件" disabled={busy}
              candidates={evidenceCandidates(item).filter(({ asset_id, source }) => filingId(asset_id) && source !== "submission")}
              selected={ids} onChange={setIds} />
            <p>請填妥全文並依序選取附件。新稿須重新核決，原稿與回執保留。</p>
            <div className="m04-buttons">
              <button disabled={busy} onClick={() => { write({ content: "" }); setIds([]); }}>取消建稿</button>
              <button className={latest?.state === "approved" && !stale ? "" : "primary"}
                disabled={busy || !allowed(props, history, draft)} onClick={() => void send(draft)}>送申報核決</button>
            </div>
          </div>
        </details>}
      </section>
      <aside className="panel m04-stack" aria-label="本案上下文">
        <h3>本案上下文</h3>
        <p>案件 {item.id}・版本 {item.version}</p>
        <p>資料時點 {item.updated_at}</p>
        <p>法定時限、適用來源及保存政策待法遵核定。</p>
        <p>下次覆核 {item.next_review_due_at ? taipeiTime(item.next_review_due_at) : "未排定"}</p>
        {item.state === "closed" && <p role="status">已受限結案，核決、申報與回執仍受限保存。到覆核日會自動建立關聯複核，新證據到達時也可由專責建立。</p>}
        <p>限授權人員調閱。申報不會自動結案或解除限制。</p>
      </aside>
    </div>
  </>;
}

function NoFiling({ decision, standing }: { decision: NoFilingDecision; standing: boolean }) {
  return <section className="m04-stack" aria-label="不申報決定">
    <h3>不申報，改採其他處置・{standing ? "有效" : "已有新稿，須重新判斷"}</h3>
    <p>核決人 {decision.reviewer_id}・{taipeiTime(decision.decided_at)}・決定時{draftName(decision.revision ?? 0)}</p>
    <p className="m04-evidence-preview">{decision.reason}</p>
    <p>依據 {decision.restricted_evidence_ids.join("、")}</p>
  </section>;
}

function NoFilingForm({ item, unsent, busy, first, send }: Pick<DetailProps, "item" | "busy" | "send"> & { unsent: CaseDraft; first: boolean }) {
  const [{ reason }, explain, restored] = useDraftFields(unsent, "filing-none", { reason: "" });
  const [ids, setIds] = useState<string[]>([]);
  return <details open={first || restored}>
    <summary>決定不申報，改採其他處置</summary>
    <div className="m04-stack">
      <RestoredDraft shown={restored} />
      <label>不申報的理由與改採的處置
        <textarea required autoComplete="off" spellCheck={false} value={reason} disabled={busy}
          onChange={event => explain({ reason: event.target.value })} />
      </label>
      <EvidenceSelection mode="multiple" legend="本次判斷依據" disabled={busy}
        candidates={evidenceCandidates(item).filter(({ source }) => source !== "submission")} selected={ids} onChange={setIds} />
      <p>適用標準待法遵核定（TBD）。此決定只在受限申報內可見，不解除限制。</p>
      <div className="m04-buttons">
        <button disabled={busy || !reason.trim() || !canCite(item, ids)}
          onClick={() => void send({ action: "no_filing", reason, restricted_evidence_ids: ids })}>決定不申報</button>
      </div>
    </div>
  </details>;
}

function Revision({ row, awaiting }: { row: FilingRevision; awaiting: boolean }) {
  const { document: doc, decision, intent, receipt } = row;
  return <>
    <h3>第 {row.revision} 版・{awaiting ? "原請求待查" : FILING_STATE_LABEL[row.state]}</h3>
    <p>建稿人 {doc.maker_id}・{doc.created_at}</p>
    {doc.correction_of && <p>補正第 {doc.correction_of} 版・原回執 {doc.original_receipt_id}</p>}
    <p className="m04-evidence-preview">{doc.content}</p>
    <p>全文摘要（SHA-256） {row.document_sha256}</p>
    <details>
      <summary>原始附件及摘要（{doc.evidence.length}）</summary>
      <ol>{doc.evidence.map(([id, hash]) => <li key={id}>{id}・{hash}</li>)}</ol>
    </details>
    {decision && <>
      <p>核決人 {decision.reviewer_id}・案件版本 {decision.case_version}・{decision.decided_at}</p>
      {decision.decision === "return"
        ? <StatePanel kind="returned" issue={decision.reason} owner="AML 專責" method="補足事實並另建新稿"
          release="新稿重新核准" reviewPoint="主管核決" />
        : <><p className="m04-evidence-preview">核准理由 {decision.reason}</p><p>核准摘要 {row.approval_sha256}</p></>}
    </>}
    {intent && <p>提交識別 {intent.submission_id}・{intent.provider}・提交人 {intent.submitted_by}・{intent.submitted_at}</p>}
    {receipt && !awaiting && <p>原申報回執 {receipt.receipt_id}・回存 {row.received_at}</p>}
    {!awaiting && row.state === "correction_required" && <p>補正項目與期限請核對通路通知，另建補正稿送核。</p>}
  </>;
}
