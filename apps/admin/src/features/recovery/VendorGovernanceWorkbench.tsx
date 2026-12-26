import { useLayoutEffect, useRef, useState } from "react";
import { ActionBar, StatePanel, confirmImpact } from "../../shell/states";
import { RecoveryProblem } from "./api";
import { CaseQueue } from "./CaseQueue";
import { accessLost, time } from "./view";
import {
  command, controls, getEligibility, getVendor, isEngagementId, outcomes, sendVendor, stages,
  type Action, type Command, type Receipt, type VendorRow, type VendorView,
} from "./vendor-api";

const labels: Record<Action, string> = {
  submit: "送審供應商方案", approve: "核定本版方案", begin_exit: "啟動退出查證", check_exit: "查證未完成項目",
  escalate: "轉資安事件處理",
};
const impacts: Record<Action, string> = {
  submit: "依原案範圍與條款建立提案，缺件須補正，齊備後由另一人核定。",
  approve: "核定所列提案與合約範圍。取用前仍須重查資格，不會開通帳號。",
  begin_exit: "停止取用資格，逐版建立資料與存取查證項目，不會對外撤權或停付。",
  check_exit: "只查尚缺證明的原操作，證明齊備才結案。",
  escalate: "將尚缺證明的項目交資安事件處理。退出仍維持未完成。",
};

function explain(error: unknown) {
  if (!(error instanceof RecoveryProblem)) {
    return error instanceof Error && error.message === "INVALID_EXIT_EVIDENCE"
      ? "退出證明不完整或不一致，請重查資料返還、刪除與撤權紀錄。"
      : "無法核對案件、版本或回執，請重新查詢。";
  }
  if (error.status === 401) return "登入已失效，請重新登入。";
  if (error.message === "VENDOR_INDEPENDENT_APPROVAL_REQUIRED") return "送審、評估與核定須由不同人員辦理。";
  if (error.message === "VENDOR_SERVICE_ALREADY_ENGAGED") return "同一供應商與服務已有未退出案件，請在原案續約、變更或退出。";
  if (error.message === "VENDOR_TERM_EXPIRED") return "合約期間已屆滿，請由來源提供續約版本或辦理退出。";
  if (error.status === 403) return "此身分無權執行本案操作，請洽授權人員。";
  if (error.message === "VENDOR_NOT_FOUND") return "查無原案或已無權查看。";
  if ([404, 405, 501].includes(error.status)) return "供應商路由尚未掛載或契約不符。";
  if (error.message === "EVENT_CONTRACT_NOT_REGISTERED") return "供應商事件契約尚未登錄，操作受阻。";
  if (error.status === 412) return "版本、範圍或評估已變更，請比較後重新確認。";
  if (error.status === 409) return "狀態、提案或證明不符，請重查原案。";
  if (error.status >= 500) return "供應商服務暫時無法使用，請稍後重查。";
  return "操作受阻，請核對原案與權限。";
}

function describe(view: VendorView) {
  return [stages[view.status], "範圍 v" + view.scope.version, view.scope_digest,
    view.target && "提案 v" + view.target.revision, view.target?.digest].filter(Boolean).join(" · ");
}

// App replaces authorizedFetch on identity changes. Retain only unresolved requests
// across navigation in that session, never a credential or an authorized view.
type Attempt = {
  original: Command; source: string; viewed: string; scopeDigest: string; status: VendorView["status"];
  conflict?: string; receipt?: Receipt;
};
const sessions = new WeakMap<typeof fetch, Map<string, Attempt>>();
function requestsFor(fetcher: typeof fetch) {
  let requests = sessions.get(fetcher);
  if (!requests) {
    requests = new Map();
    sessions.set(fetcher, requests);
  }
  return requests;
}
function source({ scope }: VendorView) {
  return [scope.tenant_id, scope.vendor_id, scope.service_id].join("/");
}

// A source change can invalidate the latest proposal without changing the
// aggregate version. A receipt for that proposal is still historical evidence.
function consistent(view: VendorView, receipt: Receipt) {
  return view.version > receipt.version || (view.version === receipt.version &&
    (view.status === receipt.status || (view.status === "review_required" && ["submit", "approve"].includes(receipt.action))));
}

function changed(view: VendorView, attempt: Attempt) {
  return view.version > attempt.original.version || (view.version === attempt.original.version &&
    (view.scope_digest !== attempt.scopeDigest || view.status !== attempt.status));
}

function nextAction(view: VendorView, eligible?: boolean): Action | undefined {
  const { status, allowed_actions } = view;
  if (!allowed_actions) return;
  if ((status === "new" || status === "review_required") && allowed_actions.includes("submit")) return "submit";
  if (status === "review" && allowed_actions.includes("approve")) return "approve";
  if (status === "approved" && eligible === true && allowed_actions.includes("begin_exit")) return "begin_exit";
  if (status === "review_required" && allowed_actions.includes("begin_exit")) return "begin_exit";
  if (status === "exiting" && allowed_actions.includes("check_exit")) return "check_exit";
}

// The other valid course for the same state. It never replaces the primary action.
function otherAction(view: VendorView, primary?: Action): Action | undefined {
  const other = view.status === "exiting" ? "escalate" : view.status === "review_required" ? "begin_exit" : undefined;
  return other && other !== primary && view.allowed_actions?.includes(other) ? other : undefined;
}

export function VendorGovernanceWorkbench({ fetcher, onBack }: { fetcher: typeof fetch; onBack: () => void }) {
  const requests = requestsFor(fetcher);
  const [input, setInput] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [current, setCurrent] = useState<{ view: VendorView; at: string }>();
  const [eligible, setEligible] = useState<boolean>();
  const [error, setError] = useState<Error>();
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState<"read" | "eligible" | "send">();
  const active = useRef<AbortController | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  const id = input.trim().toLowerCase();
  const waiting = requests.get(id);
  const view = current?.view;
  const action = view && !waiting && !busy ? nextAction(view, eligible) : undefined;
  const other = view && !waiting && !busy ? otherAction(view, action) : undefined;

  useLayoutEffect(() => {
    field.current?.focus();
    return () => active.current?.abort();
  }, []);

  function clear(value: string) {
    setInput(value);
    setInvalid(false);
    setCurrent(undefined);
    setEligible(undefined);
    setError(undefined);
    setNotice("");
  }

  function fail(error: unknown) {
    if (accessLost(error)) {
      if (error.status === 401) requests.clear();
      else requests.delete(id);
      clear("");
    }
    setError(error instanceof Error ? error : new Error());
  }

  async function load(signal: AbortSignal, uid = id) {
    setBusy("read");
    setCurrent(undefined);
    try {
      const fresh = await getVendor(fetcher, uid, signal);
      if (signal.aborted) return;
      const attempt = requests.get(uid);
      if (attempt && source(fresh) !== attempt.source) throw new RecoveryProblem(404, "VENDOR_NOT_FOUND");
      const receipt = attempt?.receipt;
      if (receipt) {
        if (!consistent(fresh, receipt)) throw new Error("STALE_VENDOR_READ");
        requests.delete(uid);
        setNotice("已核對操作回執，以下為目前原案。");
      }
      setCurrent({ view: fresh, at: time(new Date().toISOString()) });
    } catch (error) {
      if (!signal.aborted) fail(error);
    } finally {
      if (!signal.aborted) {
        active.current = null;
        setBusy(undefined);
      }
    }
  }

  function query(uid = id) {
    if (active.current) return;
    if (!isEngagementId(uid)) {
      setInvalid(true);
      field.current?.focus();
      return;
    }
    clear(uid);
    active.current = new AbortController();
    void load(active.current.signal, uid);
  }

  async function checkEligibility() {
    if (active.current || waiting || view?.status !== "approved" || !view.target) return;
    const { signal } = active.current = new AbortController();
    setEligible(undefined);
    setError(undefined);
    setNotice("");
    setBusy("eligible");
    try {
      const result = await getEligibility(fetcher, id, view.target, signal);
      if (!signal.aborted) setEligible(result);
    } catch (error) {
      if (!signal.aborted) {
        setCurrent(undefined);
        fail(error);
      }
    } finally {
      if (!signal.aborted) {
        active.current = null;
        setBusy(undefined);
      }
    }
  }

  // The store checks a scoped receipt before CAS. A strictly newer authorized
  // view prevents a missing receipt from causing a first execution on replay.
  const replayable = waiting && !waiting.conflict && !waiting.receipt && view && view.version > waiting.original.version;
  async function send(chosen = action) {
    if (active.current || !view || requests.get(id) !== waiting || (!chosen && !replayable)) return;
    let attempt = waiting;
    if (chosen) {
      const { scope } = view;
      if (!confirmImpact({
        subject: [labels[chosen], id, scope.purpose, scope.contract_version_id, ...scope.data_classes,
          ...scope.access_scope, describe(view)].join(" · "),
        version: view.version, amount: scope.currency + " " + scope.cost, effective: "依核定合約", consequence: impacts[chosen],
      })) return;
      attempt = { original: command(view, chosen), source: source(view), viewed: describe(view),
        scopeDigest: view.scope_digest, status: view.status };
      requests.set(id, attempt);
    }
    if (!attempt) return;
    const { signal } = active.current = new AbortController();
    clear(id);
    setBusy("send");
    back.current?.focus();
    try {
      const receipt = await sendVendor(fetcher, attempt.original, signal);
      if (signal.aborted) return;
      if (waiting && (!receipt.replayed || !consistent(view, receipt))) throw new Error("UNCONFIRMED_REPLAY");
      attempt.receipt = receipt;
      await load(signal);
      return;
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof RecoveryProblem && error.status === 412) {
        attempt.conflict = explain(error) + (error.correlation ? " 追蹤碼 " + error.correlation : "");
        await load(signal);
        return;
      }
      if (!waiting && error instanceof RecoveryProblem && ([400, 405, 409, 422, 428, 501].includes(error.status)
        || error.message === "EVENT_CONTRACT_NOT_REGISTERED")) requests.delete(id);
      fail(error);
      active.current = null;
      setBusy(undefined);
    }
  }

  const request = waiting && {
    request: [id, "v" + waiting.original.version, labels[waiting.original.action], waiting.original.key].join(" · "),
    sent: time(waiting.original.sent), last: current?.at ?? "待查原案", owner: "目前登入者",
  };
  const reference = error instanceof RecoveryProblem && error.correlation || "未提供";
  return <section className="workbench" aria-labelledby="vendor-title">
    <header className="recovery-detail-title">
      <h2 id="vendor-title">S21.2 供應商風險與合約</h2>
      <button type="button" ref={back} onClick={onBack}>返回恢復清單</button>
    </header>
    <div className="work-layout">
      <form className="panel work-items" onSubmit={event => { event.preventDefault(); query(); }}>
        <label htmlFor="vendor-id">供應商服務案號（UUID）</label>
        <input id="vendor-id" ref={field} autoComplete="off" value={input} disabled={!!busy}
          aria-invalid={invalid} aria-describedby={invalid ? "vendor-error" : "vendor-hint"}
          onChange={event => clear(event.target.value)} />
        {invalid && <p role="alert" id="vendor-error">請輸入完整的案號 UUID。</p>}
        <button type="submit" disabled={!!busy}>查詢供應商原案</button>
        <p id="vendor-hint">使用來源目錄的既有案號。僅供合成資料查證，請勿輸入客戶資料或密鑰。</p>
        {[...requests.keys()].filter(uid => uid !== id).map((uid, index) =>
          <button type="button" key={uid} disabled={!!busy} onClick={() => { clear(uid); field.current?.focus(); }}>
            帶入待核對案號 {index + 1}
          </button>)}
        <CaseQueue<VendorRow> fetcher={fetcher} path="vendor-engagements" title="供應商服務清單" selected={id}
          revision={current?.at} disabled={!!busy} id={row => row.engagement_id} choose={row => query(row.engagement_id)}
          label={row => row.purpose}
          detail={row => <>{stages[row.status]}{row.remaining > 0 && ` · 待返還或撤權 ${row.remaining} 項`}
            {" · "}{row.expired ? "合約已屆期" : row.valid_until ? "到期 " + time(row.valid_until) : "到期日未提供"}</>} />
      </form>
      <div className="work-items">
        {busy && busy !== "send" && <StatePanel kind="loading" title={busy === "read" ? "查詢供應商原案" : "查核本版取用資格"} />}
        {busy === "send" && request && <StatePanel kind="pending" {...request} next="等待命令回執" />}
        {error && (accessLost(error) ? <StatePanel kind="denied" title={explain(error)} reference={reference} />
          : <StatePanel kind="failed" title={explain(error)} reference={reference} retry={() => query()} />)}
        {notice && <p role="status">{notice}</p>}
        {!busy && waiting && request && (waiting.conflict ? <>
          <p role="alert">{waiting.conflict}</p>
          {view && <StatePanel kind="changed" viewed={"v" + waiting.original.version} current={"v" + view.version}
            differences={<>
              <p>原操作 · {labels[waiting.original.action]} · {waiting.viewed}</p>
              <p>目前 · {describe(view)}</p>
              {changed(view, waiting) ? <button type="button" onClick={() => {
                requests.delete(id);
                setNotice("已確認目前版本，請重新選擇操作。");
              }}>確認目前版本</button> : <p>尚未讀到變更，請重新查詢供應商原案。</p>}
            </>} />}
        </> : waiting.receipt ? <p role="status">已收到回執，待重新查詢原案。{request.request}</p> : <>
          <StatePanel kind="unknown" {...request} query={() => query()}
            guidance="先重讀原案。版本增加無法證實這筆命令，須以原鍵核對回執。" />
          {replayable && <button type="button" onClick={() => void send()}>以原鍵核對操作回執</button>}
        </>)}
        {current && <VendorDetail view={current.view} at={current.at} eligible={eligible}
          unresolved={!!waiting && !waiting.conflict} action={action} other={other} send={send}
          check={!waiting && !busy ? checkEligibility : undefined} />}
      </div>
    </div>
  </section>;
}

function VendorDetail({ view, at, eligible, unresolved, action, other, send, check }: {
  view: VendorView; at: string; eligible?: boolean; unresolved: boolean; action?: Action; other?: Action;
  send: (action?: Action) => Promise<void>; check?: () => void;
}) {
  const { scope, status, target, assessment, obligations, remaining } = view;
  const context = <>
    <h3>本案上下文</h3>
    <p>查詢時間 {at}</p>
    <p>合約版本 {scope.contract_version_id}</p>
    <p>範圍摘要 {view.scope_digest}</p>
    {target && <p>提案 v{target.revision} · 摘要 {target.digest}</p>}
    {assessment && <>
      <p>評估識別碼 {assessment.assessment_id}</p>
      <p>評估人 {assessment.assessor_id}</p>
    </>}
    <p>合約期限 {scope.valid_until ? time(scope.valid_until) : "來源未提供"}{view.expired && "，已屆期"}。費用由財會核對，帳號與密鑰由權限管理人員處理。</p>
  </>;
  const closed = status === "exited" && !unresolved;
  const condition = unresolved ? "原命令尚待核對。" : closed ? "本案已結案，僅供查閱。"
    : !view.allowed_actions ? "伺服器未提供逐案操作權限，僅供查閱。"
    : "目前沒有符合條件的操作。";
  return <div className="work-detail">
    <article className="work-item" aria-labelledby="vendor-detail">
      <h3 id="vendor-detail" role="status">{unresolved && status === "exited" ? "退出結果待核對" : stages[status]} · v{view.version}</h3>
      <dl>
        <div><dt>案號</dt><dd>{scope.engagement_id}</dd></div>
        <div><dt>用途</dt><dd>{scope.purpose}</dd></div>
        <div><dt>供應商</dt><dd>{scope.vendor_id}</dd></div>
        <div><dt>服務</dt><dd>{scope.service_id}</dd></div>
        <div><dt>委外範圍</dt><dd>版本 {scope.version}</dd></div>
        <div><dt>合約成本</dt><dd>{scope.currency} {scope.cost}</dd></div>
        <div><dt>資料類別</dt><dd>{scope.data_classes.join("、")}</dd></div>
        <div><dt>存取範圍</dt><dd>{scope.access_scope.join("、")}</dd></div>
      </dl>
      <p>以上為唯讀來源。未核定不得接入正式客戶資料。</p>
      {status === "new" && <p>送審時由伺服器重查範圍及五項合約條款。</p>}
      {target && <>
        <h3>提案 v{target.revision} · 條款評估</h3>
        <dl>{(Object.keys(controls) as (keyof typeof controls)[]).map(key =>
          <div key={key}><dt>{controls[key]}</dt><dd>{assessment?.[key] === true ? "符合"
            : assessment?.[key] === false ? "不符合" : "尚未確認"}</dd></div>)}</dl>
      </>}
      {status === "pending" && <StatePanel kind="returned" issue={"缺少條款 · " + view.missing.map(key => controls[key]).join("、")}
        owner="服務權責人" method="在來源補足條款或縮限範圍" release="重查新版評估並重新送審" reviewPoint="供應商方案" />}
      {status === "review" && <p>送審、評估與核定須由不同人員辦理。待核定期間不得取用資料。</p>}
      {status === "review_required" && <p className="unknown-result">{view.expired ? "合約期間已屆滿，已停止取用資格。請由來源提供續約版本後重新送審，或辦理退出。"
        : "原核定不適用目前範圍，請核對合約及成本後重新送審。"}</p>}
      {status === "approved" && <>
        <p role="status">{eligible === true ? "本次查核符合取用資格，僅適用所示提案與查詢當下。"
          : eligible === false ? "本版已不符合取用資格，請重查原案。" : "取用資格尚未查核。核定不代表已開通帳號。"}</p>
        {check && <button type="button" onClick={check}>查核本版取用資格</button>}
      </>}
      {!!obligations.length && <>
        <h3>歷次核定範圍的退出證明</h3>
        <p>{closed ? "各版資料已返還或刪除，所有存取均已撤銷。" : "已停止取用資格，停付不能取代退出證明。"}</p>
        <p>待返還或刪除 {remaining.filter(op => op.kind === "data").length} 項 · 待撤權 {remaining.filter(op => op.kind === "access").length} 項</p>
        {obligations.map(op => <section key={op.operation_id}>
          <h4>提案 v{op.revision} · {op.kind === "data" ? "資料" : "存取"} · {op.item}</h4>
          <p>{op.evidence_id ? "證明 " + op.evidence_id : op.kind === "access" ? "缺撤權證明" : "缺返還或刪除證明"}
            {" · "}{op.observations.length ? outcomes[op.observations.at(-1)!.outcome] : "尚未查證"}</p>
          <details>
            <summary>原操作與查證歷程（{op.observations.length} 筆）</summary>
            <p>原操作 {op.operation_id}</p><p>核定摘要 {op.digest}</p>
            <ol>{op.observations.map((o, i) => <li key={i}>
              {time(o.checked_at)} · {outcomes[o.outcome]}{o.observed_at && " · 觀察 " + time(o.observed_at)}
            </li>)}</ol>
          </details>
        </section>)}
      </>}
      {view.escalation && <p role="status">已於 {time(view.escalation.at)} 轉資安事件 {view.escalation.incident_id}，
        交辦 {view.escalation.operation_ids.length} 項。退出證明齊備前不結案。</p>}
      {!!view.proposals.length && <details>
        <summary>送審與評估歷程（{view.proposals.length} 版）</summary>
        <ol>{view.proposals.map(item => <li key={item.target.revision}>
          範圍 v{item.scope_version} · 合約 {item.contract_version_id} · 評估 {item.assessment?.assessment_id ?? "尚未提供"}
          {" · "}{item.missing.length ? "待補 " + item.missing.map(key => controls[key]).join("、") : "條款齊備"}
          {" · "}{item.approval ? "核定 " + time(item.approval.at) + " · " + item.approval.actor_id : "未核定"}
        </li>)}</ol>
      </details>}
      {other && <button type="button" onClick={() => void send(other)}>{labels[other]}</button>}
    </article>
    <aside className="panel work-context" tabIndex={0}>{context}</aside>
    <details className="work-drawer" onKeyDown={event => {
      if (event.key === "Escape") event.currentTarget.open = false;
    }}><summary>查看本案上下文</summary><aside className="panel">{context}</aside></details>
    <ActionBar primary={action && { label: labels[action], run: () => void send() }} condition={condition} />
  </div>;
}
