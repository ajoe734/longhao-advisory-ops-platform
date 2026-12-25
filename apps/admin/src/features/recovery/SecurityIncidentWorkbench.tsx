import { useLayoutEffect, useRef, useState } from "react";
import { StatePanel, confirmImpact } from "../../shell/states";
import { RecoveryProblem } from "./api";
import { CaseQueue } from "./CaseQueue";
import { accessLost, time } from "./view";
import {
  actions, approvals, command, deadlines, dimensions, getIncident, getNotice, investigate, isId, notifications,
  origins, outcomeLabel, repairs, sendIncident, type Action, type Axes, type Command, type Incident, type IncidentRow, type Investigation,
} from "./security-incident-api";

function explain(error: Error) {
  if (!(error instanceof RecoveryProblem)) return "連線中斷或資料不符，請重查原案。";
  if (error.status === 401) return "登入已失效，請重新登入。";
  if (error.message === "INCIDENT_INDEPENDENT_APPROVAL_REQUIRED") return "製單與核定須由不同人員辦理。";
  if (error.message === "INCIDENT_INDEPENDENT_VERIFICATION_REQUIRED") return "圍堵人員不得驗證本案修復，請由另一人驗證。";
  if (error.status === 403) return "此身分無權執行本案操作。";
  if (error.message === "INCIDENT_NOT_FOUND") return "查無原案或已無權查看。";
  if ([404, 405, 501].includes(error.status)) return "資安事件路由尚未掛載或契約不符。";
  if (error.message === "EVENT_CONTRACT_NOT_REGISTERED") return "資安事件契約尚未登錄。";
  if (error.status === 412) return "案卷版本或影響資料已變更，請重讀原案。";
  if (error.status === 409) return "原核定、證明或通知操作不符，請重查原案。";
  if (error.status >= 500) return "資安事件服務暫時無法使用，請稍後重查。";
  return "請核對原案、版本及操作權限。";
}

function axes(view: Axes) {
  return {
    影響範圍: view.impact === "known" ? "範圍已明" : "範圍待查，持續補證",
    圍堵: view.contained ? "已有圍堵證明"
      : view.containment === "earlier_scope" ? "原範圍已圍堵，新範圍待補" : "待核實圍堵",
    證據保全: view.preserved ? "已有保全證明" : "待核實保全",
    方案核定: approvals[view.approval], 修復: repairs[view.repair], 通知: notifications[view.notification],
    適用期限: deadlines[view.deadline],
  };
}
function describe(view: Axes) {
  return Object.values(axes(view)).join(" · ");
}

const consequences: Record<Action, string> = {
  assess: "記錄本版影響，前版核定不能沿用。",
  contain: "只記錄已查驗的限定圍堵證明，不操作帳號或系統。",
  preserve: "只記錄已查驗的保全證明，不刪除或釋放證據。",
  approve: "由伺服器核實本版異人核定證明，不代為批准或發送。",
  verify: "依最新驗證更新修復結果，失敗須退回修補。",
  lookup: "查回並記錄這一筆原通知的回執，不發送通知。",
};

function available(view: Incident, detail?: Investigation) {
  const allowed = view.allowed_actions ?? [];
  const choices: Action[] = [];
  if (detail && detail.material.revision > (detail.revisions.at(-1)?.material.revision ?? 0)) choices.push("assess");
  if (view.approval === "pending" && view.version > 0) {
    if (!view.contained) choices.push("contain");
    if (!view.preserved) choices.push("preserve");
    const m = detail?.material;
    if (view.impact === "known" && view.contained && view.preserved && m?.policy_version && m.repair_sha256
      && m.notices?.every(n => n.due_at) && detail?.digest === detail?.revisions.at(-1)?.digest) choices.push("approve");
  }
  if (view.approval === "approved") {
    choices.push("verify");
    if (view.deadline === "specified") choices.push("lookup");
  }
  return choices.filter(action => allowed.includes(action));
}

// As in sessionFor, App creates a new fetcher for every identity. Keep unresolved
// intents per case across navigation, never an authorized investigation or notice.
type Attempt = {
  original: Command; viewed: string; digest?: string;
  conflict?: string; receipt?: number;
};
const sessions = new WeakMap<typeof fetch, Map<string, Attempt>>();
function requestsFor(fetcher: typeof fetch) {
  let pending = sessions.get(fetcher);
  if (!pending) {
    pending = new Map();
    sessions.set(fetcher, pending);
  }
  return pending;
}

export function SecurityIncidentWorkbench({ fetcher, onBack }: { fetcher: typeof fetch; onBack: () => void }) {
  const requests = requestsFor(fetcher);
  const [input, setInput] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [current, setCurrent] = useState<{ view: Incident; at: string }>();
  const [detail, setDetail] = useState<Investigation>();
  const [operationInput, setOperationInput] = useState("");
  const [operationError, setOperationError] = useState(false);
  const [notice, setNotice] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState<Error>();
  const [previous, setPrevious] = useState<{ at: string; content: string }>();
  const [busy, setBusy] = useState<"read" | "investigation" | "notice" | "send">();
  const active = useRef<AbortController | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const operationField = useRef<HTMLInputElement>(null);
  const id = input.trim().toLowerCase();
  const operation = operationInput.trim().toLowerCase();
  const waiting = requests.get(id);
  const view = current?.view;
  const choices = view && !waiting ? available(view, detail) : [];
  const canReadNotice = view?.approval === "approved" && view.deadline === "specified"
    && view.allowed_actions?.includes("notice");
  const canInvestigate = view?.allowed_actions?.includes("investigation");

  useLayoutEffect(() => {
    field.current?.focus();
    return () => active.current?.abort();
  }, []);

  function selectOperation(value: string) {
    setOperationInput(value);
    setOperationError(false);
    setNotice("");
  }

  function clear(value: string) {
    active.current?.abort();
    active.current = null;
    setBusy(undefined);
    setInput(value);
    setInvalid(false);
    setCurrent(undefined);
    setPrevious(undefined);
    setDetail(undefined);
    selectOperation("");
    setError(undefined);
    setMessage("");
  }

  function fail(error: unknown, readOnly = false) {
    if (accessLost(error)) {
      if (error.status === 401) requests.clear();
      else requests.delete(id);
      clear("");
    } else {
      if (readOnly && current && (error instanceof TypeError || (error instanceof RecoveryProblem && error.status >= 500))) {
        setPrevious({ at: current.at, content: "v" + current.view.version + " · " + describe(current.view) });
      }
      setCurrent(undefined);
      setDetail(undefined);
      selectOperation("");
    }
    setError(error instanceof Error ? error : new Error());
  }

  function finish(signal: AbortSignal) {
    if (!signal.aborted) {
      active.current = null;
      setBusy(undefined);
    }
  }

  async function load(signal: AbortSignal, uid = id) {
    setBusy("read");
    try {
      const fresh = await getIncident(fetcher, uid, signal);
      if (signal.aborted) return;
      const prior = requests.get(uid);
      if (prior?.receipt) {
        if (fresh.version < prior.receipt) throw new Error("STALE_INCIDENT_VIEW");
        requests.delete(uid);
        setMessage("已核對操作回執，以下為重查的原案狀態。");
      }
      setCurrent({ view: fresh, at: time(new Date().toISOString()) });
    } catch (error) {
      if (!signal.aborted) fail(error, !requests.has(uid));
    } finally {
      finish(signal);
    }
  }

  function query(uid = id) {
    if (active.current) return;
    if (!isId(uid)) {
      setInvalid(true);
      field.current?.focus();
      return;
    }
    clear(uid);
    active.current = new AbortController();
    void load(active.current.signal, uid);
  }

  function validOperation() {
    if (isId(operation)) return true;
    setOperationError(true);
    operationField.current?.focus();
    return false;
  }

  async function readRestricted(kind: "investigation" | "notice") {
    if (!view || active.current || (kind === "notice" && !validOperation())) return;
    const { signal } = active.current = new AbortController();
    setBusy(kind);
    setMessage("");
    setNotice("");
    try {
      if (kind === "investigation") {
        setDetail(undefined);
        const data = await investigate(fetcher, id, view, signal);
        if (!signal.aborted) setDetail(data);
      } else {
        const hash = await getNotice(fetcher, id, view, operation, signal);
        if (!signal.aborted) setNotice(hash);
      }
    } catch (error) {
      if (!signal.aborted) fail(error, true);
    } finally {
      finish(signal);
    }
  }

  // DEV-9 checks a stored receipt before CAS. Only a strictly later version
  // prevents an unseen original from being executed for the first time.
  const replayable = waiting && !waiting.conflict && !waiting.receipt && view && view.version > waiting.original.version
    && view.allowed_actions?.includes(waiting.original.action);

  async function send(action?: Action) {
    if (active.current || !view || requests.get(id) !== waiting) return;
    let attempt = waiting;
    if (action) {
      if (!choices.includes(action) || (action === "lookup" && !validOperation())) return;
      const digest = action === "assess" || action === "approve" ? detail?.digest : undefined;
      const subject = [actions[action], id, action === "lookup" && operation, digest, describe(view)].filter(Boolean);
      if (!confirmImpact({ subject: subject.join(" · "), version: view.version, amount: "不適用",
        effective: deadlines[view.deadline], consequence: consequences[action] })) return;
      attempt = { original: command(id, view, action, detail, operation), viewed: describe(view), digest };
      requests.set(id, attempt);
    } else if (!replayable) return;
    if (!attempt) return;
    clear(id);
    const { signal } = active.current = new AbortController();
    setBusy("send");
    field.current?.focus();
    try {
      const receipt = await sendIncident(fetcher, attempt.original, signal);
      if (signal.aborted) return;
      if (waiting && !receipt.replayed) throw new Error("UNCONFIRMED_REPLAY");
      attempt.receipt = receipt.version;
      await load(signal);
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
      finish(signal);
    }
  }

  const reference = error instanceof RecoveryProblem && error.correlation || "未提供";
  const request = waiting && {
    request: [id, "v" + waiting.original.version, actions[waiting.original.action], waiting.original.key].join(" · "),
    sent: time(waiting.original.sent), last: current?.at ?? "待查原案", owner: "目前登入者",
  };
  const changed = waiting && view && (view.version > waiting.original.version || (view.version === waiting.original.version
    && (describe(view) !== waiting.viewed || (waiting.digest && detail && waiting.digest !== detail.digest))));
  return <section className="workbench" aria-labelledby="incident-title">
    <header className="recovery-detail-title">
      <h2 id="incident-title">S21.3 資安事件</h2>
      <button type="button" onClick={onBack}>返回恢復清單</button>
    </header>
    <div className="work-layout">
      <form className="panel work-items" onSubmit={event => { event.preventDefault(); query(); }}>
        <label htmlFor="incident-id">資安事件案號（UUID）</label>
        <input id="incident-id" ref={field} autoComplete="off" value={input} aria-invalid={invalid}
          aria-describedby={invalid ? "incident-error" : "incident-hint"} onChange={event => clear(event.target.value)} />
        {invalid && <p role="alert" id="incident-error">請輸入完整的案號 UUID。</p>}
        <button type="submit" disabled={!!busy}>查詢資安原案</button>
        <p id="incident-hint">請使用合成案號。一般查詢僅顯示處理狀態，調查資料與核定通知須分別授權。</p>
        {[...requests.keys()].filter(uid => uid !== id).map((uid, index) =>
          <button type="button" key={uid} onClick={() => { clear(uid); field.current?.focus(); }}>
            帶入待核對案號 {index + 1}
          </button>)}
        <CaseQueue<IncidentRow> fetcher={fetcher} path="security-incidents" title="資安事件清單" selected={id}
          revision={current?.at} disabled={!!busy} id={row => row.incident_id} choose={row => query(row.incident_id)}
          label={row => row.complete ? "已完成" : row.version === 0 ? "待評估" : "處理中"}
          detail={row => <>{origins[row.origin]} · 偵測 {time(row.detected_at)} · {axes(row).影響範圍}</>} />
      </form>
      <div className="work-items">
        {busy && busy !== "send" && <StatePanel kind="loading" title={busy === "read" ? "查詢資安原案"
          : busy === "notice" ? "查詢核定通知" : "查詢受限調查"} />}
        {busy === "send" && request && <StatePanel kind="pending" {...request} next="等待操作回執" />}
        {error && (accessLost(error) ? <StatePanel kind="denied" title={explain(error)} reference={reference} />
          : <StatePanel kind="failed" title={explain(error)} reference={reference} retry={() => query()} previous={previous} />)}
        {message && <p role="status">{message}</p>}
        {!busy && waiting && request && (waiting.conflict ? <>
          <p role="alert">{waiting.conflict}</p>
          {view && <StatePanel kind="changed" viewed={"v" + waiting.original.version} current={"v" + view.version}
            differences={<>
              <p>原操作 · {actions[waiting.original.action]} · {waiting.viewed}</p>
              <p>目前 · {describe(view)}</p>
              {waiting.digest && detail && <p>原材料摘要 {waiting.digest} · 目前摘要 {detail.digest}</p>}
              {changed ? <button type="button" onClick={() => {
                requests.delete(id);
                setMessage("已確認目前版本，請重新選擇操作。");
              }}>確認目前版本</button> : <p>尚未讀到差異，請重查原案或依權限核對調查材料。</p>}
            </>} />}
        </> : waiting.receipt ? <p role="status">已收到回執，待重查原案。{request.request}</p> : <>
          <StatePanel kind="unknown" {...request} query={() => query()}
            guidance="先重讀原案。版本增加不代表原命令成功，須以原鍵核對回執。" />
          {replayable && <button type="button" onClick={() => void send()}>以原鍵核對操作回執</button>}
        </>)}
        {view && <div className="work-detail">
          <article className="work-item" aria-labelledby="incident-summary">
            <h3 id="incident-summary" role="status">原案 v{view.version} · {waiting ? "原命令待核對"
              : view.complete ? "各軸均已核實" : "仍有待辦"}</h3>
            <dl>{Object.entries(axes(view)).map(([label, value]) =>
              <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
            {!view.allowed_actions?.length && <p>未取得逐案操作權限，僅供查閱。</p>}
            {view.repair === "failed" && <StatePanel kind="returned" issue="修復驗證失敗"
              owner="維運人員" method="修補後補上驗證證明" release="重新驗證通過" reviewPoint="原案修復驗證" />}
            {canInvestigate && <button type="button" disabled={!!busy} onClick={() => void readRestricted("investigation")}>
              查閱受限調查
            </button>}
            {detail && <InvestigationDetail detail={detail} pick={choices.includes("lookup") || canReadNotice ? selectOperation : undefined} />}
            {(canReadNotice || choices.includes("lookup")) && <section className="work-items" aria-label="原通知查證">
              <label htmlFor="incident-operation">原通知操作識別碼（UUID）</label>
              <input ref={operationField} id="incident-operation" disabled={!!busy} value={operationInput}
                autoComplete="off" onChange={event => selectOperation(event.target.value)}
                aria-invalid={operationError} aria-describedby={operationError ? "operation-error" : undefined} />
              {operationError && <p id="operation-error" role="alert">請輸入完整的原通知操作 UUID。</p>}
              {canReadNotice && <button type="button" disabled={!!busy} onClick={() => void readRestricted("notice")}>
                查核定通知摘要
              </button>}
              {notice && <p role="status">核定內容 SHA-256 · {notice}。送達狀態須另查回執。</p>}
              {choices.includes("lookup") && <button type="button" disabled={!!busy} onClick={() => void send("lookup")}>
                {actions.lookup}
              </button>}
            </section>}
          </article>
          <aside className="panel work-items">
            <h3>本案上下文</h3><p>案號 {id}</p><p>查詢時間 {current.at}</p>
            {view.version === 0 && <p>尚未記錄評估，須先核對影響材料。</p>}
            <p>僅查驗原始證明。圍堵、保全、核定及修復各自留存，這裡不會停用帳號或發送通知。</p>
            {choices.filter(action => action !== "lookup").map(action =>
              <button type="button" key={action} disabled={!!busy} onClick={() => void send(action)}>{actions[action]}</button>)}
          </aside>
        </div>}
      </div>
    </div>
  </section>;
}

function InvestigationDetail({ detail, pick }: { detail: Investigation; pick?: (operation: string) => void }) {
  const { material: m, digest, revisions } = detail;
  return <section aria-labelledby="incident-investigation">
    <h3 id="incident-investigation">受限調查 · 材料 v{m.revision}</h3>
    <p>{origins[m.origin]} · 偵測時間 {time(m.detected_at)} · 分級 {m.severity}</p>
    <p>負責人 {m.owner_id} · 調查原件 {m.investigation_id}</p>
    <dl>{(Object.keys(dimensions) as (keyof typeof dimensions)[]).map(k =>
      <div key={k}><dt>已知{dimensions[k]}</dt><dd>{m[k].join("、") || (m.unresolved.includes(k) ? "待查" : "未列項目")}</dd></div>)}</dl>
    <p>待查範圍 · {m.unresolved.map(k => dimensions[k]).join("、") || "未列待查項目"}</p>
    <p>依據政策 {m.policy_version ?? "待核定"} · 修復方案 {m.repair_sha256 ?? "待核定"}</p>
    <p>材料摘要 {digest}</p>
    <h4>通知方案與期限</h4>
    {!m.notices ? <p>通知對象待判定</p> : !m.notices.length ? <p>未列通知對象，免通知仍須核定。</p>
      : <ul>{m.notices.map(n => <li key={n.operation_id}>原操作 {n.operation_id} · 對象 {n.audience_id}
        {" · "}{n.due_at ? time(n.due_at) : "期限待核定"}
        {pick && <button type="button" onClick={() => pick(n.operation_id)}>帶入查證</button>}</li>)}</ul>}
    <details><summary>評估與處置歷程（{revisions.length} 版）</summary>
      {revisions.map(r => <section key={r.material.revision}>
        <h4>材料 v{r.material.revision} · 製單人 {r.maker}</h4>
        <p>待查範圍 · {r.material.unresolved.map(k => dimensions[k]).join("、") || "未列待查項目"}</p>
        <ol>{r.history.map(item => <li key={item.version}>
          v{item.version} · {time(item.at)} · {actions[item.action]} · 人員 {item.actor_id}
          {item.operation_id && " · 原操作 " + item.operation_id}
          {item.outcome && " · " + outcomeLabel(item)}
          {item.evidence_id && " · 證明 " + item.evidence_id}
          {item.observed_at && " · 觀察 " + time(item.observed_at)}
          {" · 追蹤碼 " + item.correlation_id}
        </li>)}</ol>
      </section>)}
    </details>
  </section>;
}
