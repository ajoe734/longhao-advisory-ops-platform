import { Fragment, useEffect, useId, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { idempotencyKey, taipeiTime } from "../../shell/runtime";
import { ActionBar, confirmImpact, StatePanel } from "../../shell/states";
import {
  changeBlocks, checkAcceptance, contractImpacts, costKinds, publicDocument, planActions, planBlocks, planDetails, planGap, planStates, planRequest, termLabel, type PlanRelease, type PlanSource, type PlanAction, type PlanReview, validTarget, matchesRequest, matchesTerms, prepareQuote, previewQuote, QuoteError, readQuote, submitQuote,
  validHead, validId, validVersion, validWork,
  type Outcome, type QuoteDocument, type QuoteHead, type QuoteRead, type QuoteRequest, type QuoteResult,
  type QuoteStatus, type QuoteWork,
} from "./api";

// An authorized host must supply the case, grants and originals. GET /quotes does not return a policy,
// a document for review, a verified decision, an adapter receipt or an application link.
export interface QuoteSource {
  customer_id?: string;
  scope: string; // opaque tenant + actor + assignment boundary, stable for this session
  quote_id: string;
  actor_type: "human" | "service";
  allowed_actions: readonly ("read_quote" | "preview_quote" | "check_accepted_quote" | QuoteWork["operation"])[];
  policy?: "approved" | "pending";
  current?: QuoteHead;
  work?: QuoteWork;
}

export interface FixedQuoteWorkbenchProps {
  fetcher: typeof fetch;
  source?: QuoteSource;
  // When the server last issued this source. A newer one lifts a definite refusal, never an unknown write.
  confirmed?: string;
  onLocateOriginal?: (quoteId: string) => void;
  onViewApplication?: (applicationId: string) => void;
}

export const outcomeText: Record<Outcome, string> = {
  sent: "已送出", delivered: "已送達", read: "已讀", unknown: "回執未知", accepted: "接受回執", rejected: "拒絕回執",
};
export const statusText: Record<QuoteStatus, string> = {
  delivery_requested: "已登記送出，待核對原回執", pending_approval: "待核准", scheduled: "核准後尚未到報價起始日", awaiting_customer: "待客戶決定",
  internal_simulation: "政策未核定，僅供內部試算", policy_unavailable: "政策已失效，請重新確認核定版本",
  returned: "已退回，請修訂新版本", withdrawn: "報價已撤回", expired: "報價已過期",
  conflict: "決定衝突，請核對原件", accepted: "收到接受回執，仍須重查當前同意", rejected: "客戶已拒絕", unknown: "回執未知",
};
const decisions = { approve: "核准此版", return: "退回修訂", withdraw: "撤回此版" };
function label(work: QuoteWork) {
  switch (work.operation) {
    case "send_quote": return "送出此版報價";
    case "create_quote": return "建立固定報價";
    case "revise_quote": return "建立修訂版";
    case "decide_quote": return decisions[work.action];
    case "receive_quote_receipt": return "核對並登錄回執";
  }
}

export function Terms({ doc }: { doc: QuoteDocument }) {
  const interval = { month: "每月", year: "每年", one_time: "一次性" }[doc.billing_interval];
  const relationship = { parallel: "並行", replace: "取代", next_term: "下期切換" }[doc.relationship];
  return <dl>
    <dt>報價</dt><dd>{doc.quote_id} · 條件版 {doc.version}</dd>
    <dt>服務內容</dt><dd>{doc.service_code} · {doc.service_scope}</dd>
    <dt>固定費用</dt><dd>{interval} {doc.fixed_price.amount} {doc.fixed_price.currency}</dd>
    <dt>服務期間</dt><dd>{doc.service_start} 至 {doc.service_end} · 與原約{relationship}</dd>
    <dt>開始條件</dt><dd>{doc.start_condition}</dd>
    <dt>撤回條件</dt><dd>{doc.withdrawal_condition}</dd>
    <dt>報價有效期</dt><dd>{doc.valid_from} 至 {doc.valid_until}（截止時刻不含在內）</dd>
  </dl>;
}

function version(head: QuoteHead) {
  return `狀態版 ${head.version}（ETag ${head.etag}） · 條件版 ${head.number}`;
}

// History can show observations, never current validity or a consumable consent.
function observation(read: QuoteRead) {
  if (read.withdrawn) return "withdrawn";
  if (read.review === "return") return "returned";
  if (read.receipts.includes("rejected")) return read.receipts.includes("accepted") ? "conflict" : "rejected";
  return read.receipts.findLast(r => r === "accepted" || r === "unknown");
}

const conditionLabels: Record<string, string> = {
  application: "申辦", signature: "客戶簽署", company: "公司承接", payment: "付款條件",
  contract: "契約生效", kyc: "客戶審查", suitability: "適合度", business_clearance: "業務放行", unknown: "待查原申辦",
};
function Conditions({ items }: { items?: string[] }) {
  return items?.length ? <p>尚待確認 · {items.map(key => conditionLabels[key] ?? "待查").join("、")}</p> : null;
}

function History({ read, archived }: { read: QuoteRead; archived: boolean }) {
  const outcome = observation(read);
  return <section className="panel" aria-label="內部報價紀錄">
    <h3>{archived ? "歷史版本 · 僅供查閱" : "原報價紀錄"}</h3>
    <p>{version(read)}</p>
    <p>條件摘要 <code>{read.digest}</code></p>
    <p>{outcome ? statusText[outcome] : read.review === "approve" ? "有核准紀錄，尚無接受回執" : "尚無核決紀錄"}
      {" · 有效期與現行政策須另行核對"}</p>
    {!archived && read.status && <p>{statusText[read.status]}</p>}
    {read.delivery_requested && !read.receipts.length && <p>送出結果待查，請勿重送。</p>}
    {!!read.changes?.length && <p>修訂欄位 · {read.changes.map(termLabel).join("、")}</p>}
    {read.diff?.map(item => <p key={item.field}>{termLabel(item.field)} · {item.before} → {item.after}</p>)}
    {read.period_conflict && <p>原約期間{read.period_conflict.status === "overlap" ? "重疊" :
      read.period_conflict.status === "break" ? "空窗" : "待查"} {Number.isInteger(read.period_conflict.affected_days)
        ? read.period_conflict.affected_days + " 天" : ""}，費用影響待核定。</p>}
    {read.clarifications?.map(item => <p key={item.evidence_id}>舊版同意待澄清 · 狀態版 {item.version} · 原件 {item.evidence_id}，不可移用。</p>)}
    <Conditions items={read.application_conditions} />
    {read.contract_impact && <p>{contractImpacts[read.contract_impact]}。撤回報價不終止原約。</p>}
    {read.receipts.includes("rejected") && <p>客戶拒絕理由：{read.customer_reason ?? "未提供"}</p>}
    {read.reason && <p>內部核決理由：{read.reason}</p>}
    {!!read.returned_fields?.length && <p>退回須修改 · {read.returned_fields.map(termLabel).join("、")}</p>}
    {read.receipts.length > 0 && <p>回執順序：{read.receipts.map(r => outcomeText[r]).join(" → ")}</p>}
  </section>;
}

function errorOf(cause: unknown) {
  return cause instanceof QuoteError ? cause : new QuoteError(0, "NETWORK");
}

function accessDenied(error?: QuoteError) {
  return error && [401, 403, 404].includes(error.status);
}

// Missing router composition fails before dispatch. Transport or persistence failure may follow commit.
function uncertainWrite(error: QuoteError) {
  return !error.status || error.status === 408 || (error.status >= 500 && error.code !== "QUOTE_AUTHORITY_UNAVAILABLE");
}

function message(error: QuoteError) {
  if (error.status === 401 || error.status === 403) return "身分失效或無權操作，請由授權人員核對原件。";
  if (error.status === 404) return "查無報價或此版本不可見，請核對原案件。";
  const known = error.detail && (planBlocks[error.detail] ?? changeBlocks[error.detail]);
  if (known) return known + "。";
  if (error.code === "QUOTE_TERMS_MISMATCH") return "固定條件原件不屬於此案的客戶、契約或服務，已拒用，請由原機會重新確認。";
  if (error.status === 409 || error.status === 412) return "版本、有效期或原件衝突，請重新檢視最新報價與核定條件。";
  if (error.code === "QUOTE_ORIGINAL_CHANGED") return "原件、固定條件或核決理由已變更，請重新取得原件並核對。";
  if (error.code === "QUOTE_AUTHORITY_UNAVAILABLE") return "權威來源目前無法使用，請稍後查原報價。";
  if (error.status === 503) return "報價服務暫時無法使用，請查詢原件。";
  if (error.code === "QUOTE_TERMS_UNAVAILABLE") return "找不到固定條件原件，請由原機會重新確認。";
  if (error.code === "INVALID_QUOTE_RESPONSE") return "報價、版本或回應不符，請重新檢視原件。";
  return "無法確認報價，請核對原件與版本。";
}

// The server answered and stored nothing. After a newer reading of the case the person may decide again.
function refusedWrite(error: QuoteError) {
  return error.status >= 400 && !uncertainWrite(error);
}

type Attempt = { command: QuoteRequest; sent: string; confirmed?: string } & (
  | { kind: "pending" }
  | { kind: "result"; result: QuoteResult }
  | { kind: "error"; error: QuoteError }
);

// Keep one outstanding command across remounts of the same authenticated case. A late completion
// updates only that case. No POST is dispatched by rendering, refreshing or reading an original.
let nextSlot = 0;
function createSlot() {
  const listeners = new Set<() => void>();
  const submittedReceipts = new Set<string>();
  let value: { last?: Attempt; readDenial?: { error: QuoteError; confirmed?: string } } = {};
  function update(next: typeof value) {
    value = next;
    listeners.forEach(listener => listener());
  }
  return {
    id: ++nextSlot,
    get: () => value,
    hasReceipt: (id: string) => submittedReceipts.has(id),
    set(last: Attempt) {
      if (last.command.receiptId && (last.kind === "result" || (last.kind === "error" && uncertainWrite(last.error)))) {
        submittedReceipts.add(last.command.receiptId);
      }
      update({ ...value, last });
    },
    setReadDenial(readDenial?: typeof value.readDenial) { update({ ...value, readDenial }); },
    subscribe(listener: () => void) { listeners.add(listener); return () => listeners.delete(listener); },
  };
}
type Slot = ReturnType<typeof createSlot>;
const sessions = new WeakMap<typeof fetch, Map<string, Slot>>();

export function FixedQuoteWorkbench(props: FixedQuoteWorkbenchProps) {
  const { source, fetcher } = props;
  if (typeof source?.scope !== "string" || !source.scope.trim() || !validId(source.quote_id) || !Array.isArray(source.allowed_actions)
    || !["human", "service"].includes(source.actor_type)) {
    return <section className="panel notice" role="status">缺少報價權威來源或有效的案件授權，請從原機會重新開啟。</section>;
  }
  if (!source.allowed_actions.some(action => source.actor_type === "service"
    ? action === "receive_quote_receipt" : action !== "receive_quote_receipt")) {
    return <StatePanel kind="denied" title="無權查閱或處理此報價" reference="未提供" />;
  }
  let session = sessions.get(fetcher);
  if (!session) sessions.set(fetcher, session = new Map());
  const key = JSON.stringify([source.scope, source.actor_type, source.quote_id]);
  let slot = session.get(key);
  if (!slot) session.set(key, slot = createSlot());
  // Reset sensitive reads synchronously on a new fetcher, permission set, case or document.
  const renderedSource = JSON.stringify(source);
  return <Case {...props} source={source} slot={slot} renderedSource={renderedSource} key={slot.id + renderedSource} />;
}

type CaseProps = FixedQuoteWorkbenchProps & { source: QuoteSource; slot: Slot; renderedSource: string };

type QueryResult =
  | { kind: "read"; read: QuoteRead; archived: boolean; at: string }
  | { kind: "preview"; doc: QuoteDocument; recipient: string }
  | { kind: "absent" }
  | ({ kind: "acceptance" } & Awaited<ReturnType<typeof checkAcceptance>>);
type View = QueryResult | { kind: "failed"; query?: QueryResult["kind"]; error: QuoteError; previous?: string };

function Case({ fetcher, source, slot, renderedSource, confirmed, onLocateOriginal, onViewApplication }: CaseProps) {
  const { current, quote_id: id, work, allowed_actions: grants } = source;
  const human = source.actor_type === "human";
  const canRead = human && grants.includes("read_quote");
  const approved = source.policy === "approved";
  const pinned = current && validHead(current, id) ? current : undefined;
  const snapshot = useSyncExternalStore(slot.subscribe, slot.get);
  // A denial or a command in another mount invalidates this mount's earlier reads synchronously.
  const [loaded, setLoaded] = useState<{ snapshot: typeof snapshot; view: View }>();
  const view = loaded?.snapshot === snapshot ? loaded.view : undefined;
  function setView(next?: View) {
    setLoaded(next && { snapshot: slot.get(), view: next });
  }
  const [loading, setLoading] = useState(false);
  const [history, setHistory] = useState("");
  const [invalid, setInvalid] = useState(false);
  const field = useId();
  const reading = useRef(false);
  const highest = useRef(pinned?.version ?? 0);
  const { last } = snapshot;
  const readDenial = snapshot.readDenial?.confirmed === confirmed ? snapshot.readDenial?.error : undefined;
  const settled = last?.kind === "error" && refusedWrite(last.error) && last.confirmed !== confirmed;
  const pending = last?.kind === "pending";
  const busy = loading || pending;
  const allowed = work && grants.includes(work.operation) && (human
    ? work.operation !== "receive_quote_receipt" : work.operation === "receive_quote_receipt");
  const valid = allowed && validWork(id, work, current);
  const receipt = valid && work.operation === "receive_quote_receipt" ? work : undefined;
  const submitted = receipt && slot.hasReceipt(receipt.evidence_id);
  // Quote.receive may acknowledge a duplicate without advancing the aggregate. Only a different
  // original for those same terms may proceed, and only while the quote still accepts observations.
  const nextReceipt = receipt && !submitted && pinned && last?.kind === "result" && !last.result.replayed
    && last.result.version === last.command.version && ["awaiting_customer", "accepted", "rejected"].includes(last.result.status)
    && matchesTerms(last.command, receipt, pinned);
  const attempt = last && !nextReceipt && !settled && (pending || last.command.version >= (pinned?.version ?? 0)) ? last : undefined;
  const visible = attempt && grants.includes(attempt.command.operation);
  const result = visible && attempt.kind === "result" ? attempt.result : undefined;
  const failure = visible && attempt.kind === "error" ? attempt.error : undefined;
  const latest = view?.kind === "read" && !view.archived ? view.read : undefined;
  const compared = result ?? pinned;
  const mismatch = latest && compared && (latest.version !== compared.version
    || latest.number !== compared.number || latest.digest !== compared.digest);
  const canRecover = failure?.status === 503 && failure.code === "QUOTE_AUTHORITY_UNAVAILABLE"
    && attempt && latest && !mismatch && pinned && valid && !readDenial;
  const retry = canRecover && matchesRequest(attempt.command, work, pinned) ? attempt.command : undefined;
  const recoveryError = canRecover && !retry ? new QuoteError(0, "QUOTE_ORIGINAL_CHANGED") : undefined;
  const error = view?.kind === "failed" ? view.error : readDenial ?? recoveryError ?? (retry ? undefined : failure);
  const denied = readDenial || accessDenied(error) || accessDenied(failure);
  // Only awaiting_customer can be previewed. Acceptance is a separate, versioned check.
  const previewUnavailable = view?.kind === "failed" && view.query === "preview"
    && view.error.status === 409 && view.error.code === "QUOTE_PREVIEW_UNAVAILABLE";
  const conflict = error && !previewUnavailable && [409, 412].includes(error.status);
  const uncertain = failure && uncertainWrite(failure);
  // The reply to an expired version stays in its history. It no longer stops a new version.
  const unknown = uncertain || (latest ? observation(latest) === "unknown" && latest.status !== "expired"
    : result?.status === "unknown");

  async function query(kind: QueryResult["kind"], load: () => Promise<QueryResult>) {
    if (reading.current || slot.get().last?.kind === "pending") return;
    reading.current = true;
    setLoading(true);
    setInvalid(false);
    setView();
    try {
      const next = await load();
      // A history lookup or a stale response cannot restore access to the current original.
      if (slot.get() !== snapshot) return;
      if (readDenial && next.kind === "read" && !next.archived) slot.setReadDenial();
      setView(next);
    } catch (cause) {
      const error = errorOf(cause);
      // The server offered to create it, so nothing being there yet is the expected answer.
      if (kind === "read" && !pinned && valid && work.operation === "create_quote"
        && error.status === 404 && error.code === "QUOTE_NOT_FOUND" && slot.get() === snapshot) {
        setView({ kind: "absent" });
        return;
      }
      if (canRead && accessDenied(error)) {
        slot.setReadDenial({ error, confirmed });
        return;
      }
      if (slot.get() !== snapshot) return;
      const previous = view?.kind === "read" ? version(view.read) + " · " + view.at
        : view?.kind === "failed" ? view.previous : undefined;
      setView({ kind: "failed", query: kind, error,
        previous: !denied && (!error.status || error.status >= 500) ? previous : undefined });
    } finally {
      reading.current = false;
      setLoading(false);
    }
  }
  function read(v?: number) {
    if (!canRead) return;
    void query("read", async () => {
      const read = await readQuote(fetcher, id, v);
      if (v === undefined && read.version < highest.current) throw new QuoteError(0, "INVALID_QUOTE_RESPONSE");
      highest.current = Math.max(highest.current, read.version);
      return { kind: "read", read, archived: v !== undefined, at: new Date().toISOString() };
    });
  }
  function loadHistory() {
    if (!/^[1-9]\d{0,9}$/.test(history) || !validVersion(Number(history))) {
      setInvalid(true);
      return;
    }
    read(Number(history));
  }

  const locate = canRead ? () => read() : onLocateOriginal ? () => onLocateOriginal(id) : undefined;
  function blockReason() {
    if (!approved) return "個別報價政策未核定，僅供內部試算。";
    if (!work) return "尚未提供可執行的條件或核決、回執原件。";
    if (!allowed) return "此身分無權執行這項報價操作。";
    if (!valid) return "缺少有效的固定條件、核決理由或同版原件，請核對權威來源。";
    if (work.operation === "decide_quote" && work.hold) return changeBlocks[work.hold] + "。";
    if (!locate) return "缺少原報價查詢入口，請由授權人員接回。";
    if (submitted || (attempt && !retry) || error || mismatch || unknown) return "請查詢原報價並取得最新授權，原操作不會重送。";
    if (view?.kind === "read" && view.archived) return "歷史版本不能執行命令。";
    if (work.operation === "send_quote") {
      if (view?.kind !== "preview" || !current || view.recipient !== source.customer_id ||
          JSON.stringify(publicDocument(work.document)) !== JSON.stringify(view.doc)) {
        return "請先核對同版對客預覽。";
      }
      return null;
    }
    if (human && current && !latest) return "請先讀取最新報價，核對狀態版與條件版。";
    if (work.operation === "revise_quote" && latest?.status === "accepted") return changeBlocks.accepted_open + "。";
    if (work.operation === "create_quote" && latest) return "已有報價，請重新檢視版本。";
    if (work.operation === "decide_quote" && latest?.status &&
        ["expired", "conflict", "rejected", "withdrawn", "returned"].includes(latest.status)) {
      return "報價已結束或有衝突，請核對原件。";
    }
    if (work.operation === "decide_quote" && latest && (latest.withdrawn || latest.review === "return"
      || latest.receipts.includes("rejected") || (latest.review && work.action !== "withdraw"))) {
      return "此版已有核決或終止紀錄，請重新檢視。";
    }
    return null;
  }
  const blocked = blockReason();

  async function submit() {
    if (blocked || !work || busy || reading.current || slot.get() !== snapshot) return;
    // Also reject in-place host changes between the last render and this click.
    if (JSON.stringify(source) !== renderedSource) {
      setView({ kind: "failed", error: new QuoteError(0, "QUOTE_ORIGINAL_CHANGED") });
      return;
    }
    const command = retry ?? prepareQuote(id, work, current);
    const doc = work.document;
    const consequence = work.operation === "receive_quote_receipt" ? "由服務查驗原回執，不代客決定。"
      : work.operation === "send_quote" ? "將此版提交對客傳送，結果未知時請查原件。"
      : "只登錄此版原件，不改原約、不扣款。";
    if (!confirmImpact({ subject: (work.operation === "send_quote" ? "收件人 · " + source.customer_id + " · " : "") + id + " · " + doc.service_scope,
      version: "狀態版 " + command.version + " · 條件版 " + command.number,
      amount: doc.fixed_price.amount + " " + doc.fixed_price.currency, effective: doc.valid_from,
      consequence: label(work) + "。" + consequence })) return;
    const request = { command, sent: new Date().toISOString(), confirmed };
    slot.set({ ...request, kind: "pending" });
    setView();
    try {
      slot.set({ ...request, kind: "result", result: await submitQuote(fetcher, command) });
    } catch (cause) {
      slot.set({ ...request, kind: "error", error: errorOf(cause) });
    }
  }

  const canCheck = human && pinned && approved && !attempt && !denied && !conflict && !mismatch && !unknown
    && !(view?.kind === "read" && view.archived);
  const closed = latest?.status && ["expired", "conflict", "rejected", "withdrawn", "returned"].includes(latest.status);
  const showWork = valid && approved && (!closed || work.operation === "revise_quote") && !denied && !submitted && (!attempt || retry) && !error && !mismatch && view?.kind !== "preview"
    && !(view?.kind === "read" && view.archived);
  return <section className="workbench" aria-label="固定報價" aria-busy={busy}>
    <header>
      <h2>固定報價</h2>
      <p>報價編號 {id}</p>
      {pinned && !denied && <p>工作來源 · {version(pinned)}</p>}
      <p>拒絕、過期或撤回均不改原契約及權益。客戶接受後仍須由 UC-04 核對原申辦、簽約、承接及付款。</p>
    </header>
    {canRead && <div className="worklist-controls">
      <button type="button" disabled={busy} onClick={() => read()}>讀取最新報價</button>
      <label>歷史狀態版
        <input inputMode="numeric" value={history} disabled={busy} aria-invalid={invalid}
          aria-describedby={invalid ? field : undefined}
          onChange={event => { setHistory(event.target.value); setInvalid(false); }} />
      </label>
      <button type="button" disabled={busy} onClick={loadHistory}>查閱歷史版</button>
      {invalid && <p id={field} role="alert">請輸入 1 至 2147483647 的整數，不可有前導零。</p>}
    </div>}
    {loading && <StatePanel kind="loading" title="正在核對報價" />}
    {pending && <StatePanel kind="pending" request={id} owner="原案件承辦人" sent={last.sent} last="尚未查詢" next="待回應後核對原件" />}
    {error && !loading && (accessDenied(error) && error.status !== 404
      ? <StatePanel kind="denied" title={message(error)} reference={error.reference} />
      : <p className="panel error" role="alert">
        {previewUnavailable && !error.detail ? "目前無法預覽，只有待客戶決定的報價可供預覽。" : message(error)} 參考代碼：{error.reference}
      </p>)}
    {view?.kind === "failed" && view.previous && <p className="notice">舊資料 · {view.previous}</p>}
    {mismatch && <StatePanel kind="changed" viewed={version(compared)} current={version(latest)}
      differences={<p>原條件摘要 {compared.digest} · 最新摘要 {latest.digest}。請從原機會重新取得授權與原件。</p>} />}
    {view?.kind === "read" && <History read={view.read} archived={view.archived} />}
    {view?.kind === "absent" && <p role="status">此案尚未建立報價，可核對下列原件後建立。</p>}
    {result && !denied && <section className="panel" role="status">
      <h3>{result.replayed ? "原命令重播 · 非當前狀態" : "命令回應"}</h3>
      <p>{version(result)} · {statusText[result.status]}</p>
    </section>}
    {!busy && unknown && <StatePanel kind="unknown" request={id} owner="原案件承辦人"
      sent={attempt?.sent ?? "未提供"} last={view?.kind === "read" ? view.at : "尚未查詢"} query={locate}
      guidance="回執未知或命令結果待查。請由有讀權人員核對原報價與回執。" />}
    {!busy && !unknown && (attempt || submitted || conflict || previewUnavailable) && locate &&
      <button type="button" onClick={locate}>查詢原筆</button>}
    {canCheck && <div className="lookup">
      {grants.includes("preview_quote") && <button type="button" disabled={busy}
        onClick={() => query("preview", async () => ({ kind: "preview", ...await previewQuote(fetcher, pinned) }))}>預覽對客報價</button>}
      {grants.includes("check_accepted_quote") && <button type="button" disabled={busy}
        onClick={() => query("acceptance", async () => ({ kind: "acceptance", ...await checkAcceptance(fetcher, pinned) }))}>重查接受證據</button>}
    </div>}
    {view?.kind === "preview" && <section className="work-item" aria-label="對客報價預覽">
      <h3>對客報價預覽</h3><p>收件人 · {view.recipient}</p>
      {source.customer_id && view.recipient !== source.customer_id && <p role="alert">收件人與原案不符，請重查原件。</p>}
      <Terms doc={view.doc} />
    </section>}
    {view?.kind === "acceptance" && <section className="panel" role="status">
      <h3>{view.accepted ? "同版接受證據有效，待 UC-04 重驗" : "目前沒有有效的同版接受證據 · " + statusText[view.status]}</h3>
      {view.status === "unknown" && <p>回執未知不等於拒絕。請查原報價的交付與同意事件，勿重送。</p>}
      <Conditions items={view.conditions} />
      {view.blocked && <p>客戶已同意，但目前無法承接 · {planBlocks[view.blocked] ?? "請查容量與停售狀態"}。</p>}
      {view.accepted && !view.application && !view.conditions.includes("application") &&
        <p>尚未核對到條件相符的申辦，不提供連結。同意仍保留，請由營運查原申辦。</p>}
      <p>此查詢不會建立申辦。契約生效、付款與權益狀態請查原案。</p>
      {view.application && onViewApplication &&
        <button type="button" onClick={() => onViewApplication(view.application!)}>查看申辦</button>}
    </section>}
    {showWork && <section className="work-item" aria-label="待核對原件">
      <h3>{label(work)} · 待伺服器查驗</h3>
      {retry && <p className="notice">前次未執行。已核對同版原件，再次確認將沿用原命令識別碼。</p>}
      {work.operation === "create_quote" && <p>原機會 {work.opportunity_id}</p>}
      <Terms doc={work.document} />
      {work.operation === "decide_quote" && work.reason && <p>原件理由：{work.reason}</p>}
      {work.operation === "decide_quote" && !!work.fields?.length && <p>須修改 · {work.fields.map(termLabel).join("、")}</p>}
    </section>}
    {(!pinned && !canRead && work?.operation !== "create_quote") &&
      <p role="status">缺少可核對的狀態版與條件版，請回原機會查詢。</p>}
    <ActionBar primary={!busy && !blocked && work ? { label: label(work), run: submit } : undefined}
      condition={busy ? "正在核對，請勿重送。" : blocked ?? ""} />
  </section>;
}

const planGuidance: Record<string, string> = {
  draft: "草案不能對客採用，可繼續修改與試算成本。",
  pending_approval: "等待核決，核准前業務不可選用。",
  returned: "請依退回理由建立修訂版，既有契約不變。",
  scheduled: "已核准，生效前業務不可選用。",
  effective: "業務可選用。已核准內容不可直接修改，變更請建立修訂版。",
  suspended: "已停止新承接，既有契約繼續履行。",
  capacity_insufficient: "已停止新承接，不強制變更既有契約。",
  expired: "舊報價依有效期與撤銷政策判斷，已簽契約不會因方案下架自動終止。",
  superseded: "舊報價依有效期與撤銷政策判斷，已簽契約不會因方案下架自動終止。",
  source_unavailable: "無法確認有效價格與容量，不可提出新報價，請重取原版本。",
};

type PlanProps = { fetcher: typeof fetch; source: PlanSource; confirmed?: string };

type PlanAttempt = {key: string; sent: string; confirmed?: string; refused?: boolean};
type PlanSession = { id: number; attempted: Map<string, PlanAttempt> };
const planSessions = new WeakMap<typeof fetch, PlanSession>();

export function ServicePlanWorkbench(props: PlanProps) {
  const {source, fetcher} = props;
  if (typeof source?.scope !== "string" || !source.scope.trim() || source.scope.trim() !== source.scope
    || !validId(source.id)) return <StatePanel kind="denied" reference="S13.1" />;
  let session = planSessions.get(fetcher);
  if (!session) planSessions.set(fetcher, session = {id: ++nextSlot, attempted: new Map()});
  return <ServicePlan key={session.id + JSON.stringify(source)} {...props} session={session} />;
}

function Reviewed({ review, returned }: { review: PlanReview; returned: boolean }) {
  return <p>{returned ? "退回人" : "核定人"} {review.actor_id} · {review.decided_at}{review.reason && " · " + review.reason}</p>;
}

/** One version with its own conditions, unit and numbers. asOf is the server time of the reading. */
function PlanVersion({ title, release, asOf, children }: {
  title: string; release: PlanRelease; asOf?: string; children?: ReactNode;
}) {
  const { terms, status, capacity } = release;
  const [lapsed, lapse] = useState(false);
  // Without a live reading nobody knows that this version can still take business.
  const state = lapsed && ["effective", "capacity_insufficient"].includes(status) ? "source_unavailable" : status;
  const life = capacity && asOf ? Date.parse(capacity.valid_until) - Date.parse(asOf) : undefined;
  useEffect(() => {
    if (life === undefined) return;
    const timer = setTimeout(() => lapse(true), Math.min(life, 2 ** 31 - 1));
    return () => clearTimeout(timer);
  }, [life]);
  return <section className="panel" aria-label={title}>
    <h3>{title} · {terms.name} · 第 {release.number} 版 · {planStates[state] ?? "待確認"}</h3>
    <p>{planGuidance[state]}</p>
    {release.review && <Reviewed review={release.review} returned={status === "returned"} />}
    {children}
    <dl>
      <dt>服務與頻率</dt><dd>{terms.service_scope} · {terms.frequency ?? "未定"}</dd>
      <dt>固定價格</dt><dd>{terms.amount ?? "未定"} {terms.currency}</dd>
      <dt>承接上限</dt><dd>{terms.capacity_limit ?? "未定"} {terms.capacity_unit} · {terms.capacity_source_ref}</dd>
      <dt>已承接</dt><dd>{!capacity ? "無此版的有效讀值" : lapsed ? "讀值已失效，請重新查詢"
        : <>{capacity.committed} {terms.capacity_unit}{capacity.overloaded && " · 服務超負荷"}
          {" "}· 可承接日期 {capacity.next_available_on ?? "待確認"} · 讀值 {taipeiTime(capacity.observed_at)}，
          有效至 {taipeiTime(capacity.valid_until)}</>}</dd>
      {(Object.keys(planDetails) as (keyof typeof planDetails)[]).map(name =>
        <Fragment key={name}><dt>{planDetails[name]}</dt><dd>{terms[name] ?? "未定"}</dd></Fragment>)}
      <dt>生效期間</dt><dd>{terms.effective_from ?? "未定"} 至 {terms.valid_until ?? "未定"}</dd>
      <dt>成本假設</dt><dd>{terms.costs?.map(cost => <p key={cost.source_ref}>{cost.category && costKinds[cost.category]}
        {" "}{cost.amount} {cost.currency} · {cost.source_ref}{cost.allocation_ref && " · 分攤依據 " + cost.allocation_ref}</p>)}</dd>
    </dl>
  </section>;
}

function ServicePlan({ fetcher, source, confirmed, session }: PlanProps & {session: PlanSession}) {
  const [record, show] = useState<Awaited<ReturnType<typeof planRequest>>>();
  const [message, report] = useState("");
  const [busy, pending] = useState(false);
  const [failure, fail] = useState<"failed" | "denied" | "changed" | "unknown">();
  const [readAt, timestamp] = useState("");
  const running = useRef(false);
  const { operation, version, target } = source;
  const token = JSON.stringify([source.scope, source.id, version]);
  const creating = operation === "create_service_plan" && version === 0;
  const attempted = session.attempted.get(token);
  const locked = attempted && !(attempted.refused && attempted.confirmed !== confirmed);
  const ready = !failure && !busy && !locked && operation && validTarget(target)
    && Object.hasOwn(planActions, operation) && (creating ? !record : record?.version === version);
  const current = record?.selling;
  async function request(write: boolean) {
    if (running.current || (write && !ready)) return;
    if (write) {
      if (!operation || !target) return;
      // A decision can be about the version on sale while a newer draft is open. Confirm the one it names.
      if (!confirmImpact({subject: source.id + " · " + source.summary,
        version: `狀態版 ${version} · 第 ${target.number} 版（${target.offer_version ?? "版本未定"}）`,
        amount: target.amount ? target.amount + " " + target.currency : "未定", effective: target.effective_from ?? "未定",
        consequence: planActions[operation] + "，不變更現有契約。"})) return;
      session.attempted.set(token, {key: idempotencyKey(operation), sent: new Date().toISOString(), confirmed});
    }
    running.current = true;
    pending(true);
    fail(undefined);
    report("");
    try {
      const result = await planRequest(fetcher, source, write ? session.attempted.get(token)!.key : undefined);
      if (write) report(`已登記，請查閱最新方案 · 第 ${result.number} 版 · ${planStates[result.status]}`);
      else {
        show(result);
        timestamp(new Date().toISOString());
        if (version !== result.version) fail("changed");
      }
    } catch (error) {
      const status = error instanceof QuoteError ? error.status : 0;
      if (write && error instanceof QuoteError && refusedWrite(error)) session.attempted.get(token)!.refused = true;
      if (!write && status === 404 && creating && error instanceof QuoteError && error.code === "PLAN_NOT_FOUND") {
        show(undefined);
        report("尚未建立此方案");
      } else if ([401, 403, 404].includes(status)) {
        show(undefined);
        fail("denied");
      } else if ([409, 412].includes(status)) {
        fail("changed");
        report("方案版本或條件已變更，請重查原件" + (error instanceof QuoteError && error.detail ? " · " + error.detail : ""));
      } else fail(write ? "unknown" : "failed");
    } finally {
      running.current = false;
      pending(false);
    }
  }
  return <section className="workbench" aria-label="服務方案及容量版本" aria-busy={busy}>
    <h2>服務方案及容量版本</h2>
    <button type="button" disabled={busy} onClick={() => request(false)}>查詢方案原件</button>
    {busy && <StatePanel kind="loading" title="正在核對方案原件" />}
    {failure === "denied" && <StatePanel kind="denied" reference="S13.1" />}
    {failure === "failed" && <StatePanel kind="failed" title="方案查詢失敗" reference="S13.1" retry={() => request(false)} />}
    {failure === "failed" && <p role="status">無法確認有效價格與容量，取得原版本前不可提出新報價。</p>}
    {failure === "changed" && <StatePanel kind="changed" viewed={String(version)}
      current={record && record.version !== version ? String(record.version) : "待重查"} differences={source.summary} />}
    {failure === "unknown" && <StatePanel kind="unknown" owner="原承辦人" request={source.id}
      sent={session.attempted.get(token)?.sent ?? "待核對"} last={readAt || "尚未查詢"} guidance="請查詢原件，勿重送" />}
    {message && <p role="status">{message}</p>}
    {record && <p>上次查詢 · {readAt}</p>}
    {record && <PlanVersion key={readAt + "latest"} title={current ? "修訂中版本" : "方案版本"} release={record} asOf={record.as_of}>
      {!!record.gaps?.length && <p>尚缺 · {record.gaps.map(planGap).join("、")}</p>}
      <p>變更欄位 · {record.changes?.map(planGap).join("、") || "無"}</p>
    </PlanVersion>}
    {current && <PlanVersion key={readAt + "selling"} title="現行銷售版本" release={current} asOf={record?.as_of} />}
    {record && <section className="panel" aria-label="方案紀錄"><h3>方案紀錄</h3>
      <ol>{record.history.map((item: {aggregate_version: number; evidence_id?: string; operation: PlanAction}) =>
        <li key={item.aggregate_version}>{item.aggregate_version} · {planActions[item.operation]} · {item.evidence_id}</li>)}</ol>
    </section>}
    {ready && target && <p>待核對原件 · {source.summary} · 狀態版 {version} · 對象第 {target.number} 版 · {target.name} ·{" "}
      {target.amount ?? "費用未定"} {target.currency} · 生效 {target.effective_from ?? "未定"}</p>}
    <ActionBar primary={ready && operation ? {label: planActions[operation], run: () => request(true)} : undefined}
      condition="請核對最新方案與授權，原操作不會重送。" />
  </section>;
}
