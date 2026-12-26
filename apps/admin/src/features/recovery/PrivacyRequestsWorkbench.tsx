import { useLayoutEffect, useRef, useState } from "react";
import { StatePanel, confirmImpact } from "../../shell/states";
import { RecoveryProblem } from "./api";
import { CaseQueue } from "./CaseQueue";
import { accessLost, time } from "./view";
import {
  categories, command, getPrivacy, isRequestId, kinds, missingLabels, operations, origins, purposes, reasons,
  results, retention, sendPrivacy, stages, type Action, type Command, type Input, type PrivacyRow, type PrivacyView,
} from "./privacyApi";

const labels: Record<Action, string> = {
  receive: "受理原案", refresh: "重查補正資料", assess: "送核處置或回覆", approve: "核准本版方案",
  process: "提交核准處置", reply: "提交安全回覆", lookup: "查原操作回執",
};
const impacts: Record<Action, string> = {
  receive: "從原案受理，保留原始時間。", refresh: "重查來源驗證，既有方案須重新評估。",
  assess: "依目前資料產生新版方案，須由另一人核決。", approve: "核准所示範圍、保留理由及回覆版本。",
  process: "建立核定範圍的處置及副本查核紀錄。刪除只做試算。", reply: "建立本版安全交付紀錄，仍須查送達回執。",
  lookup: "只查核這筆作業的回執。",
};
const missingContract = "個資請求路由尚未接線或契約不符，操作受阻。";

function explain(error: unknown) {
  const reference = error instanceof RecoveryProblem && error.correlation;
  return problemText(error) + (reference ? " 追蹤碼 " + reference : "");
}

function problemText(error: unknown) {
  if (!(error instanceof RecoveryProblem)) return "無法取得有效的原案、版本或回執，請查詢原筆。";
  const { status, message } = error;
  if (message === "EVENT_CONTRACT_NOT_REGISTERED") return "個資事件契約尚未登錄，操作受阻。";
  if (message === "PRIVACY_INDEPENDENT_APPROVAL_REQUIRED") return "評估人不得核准自己的方案，請由另一人核決。";
  if (message === "PRIVACY_REQUEST_NOT_FOUND") return "查無原案或已無權查看。";
  if (status === 401) return "登入已失效，請重新登入。";
  if (status === 403) return "已無權限，請洽授權承辦人。";
  if ([404, 405, 501].includes(status)) return missingContract;
  if (message.startsWith("PRIVACY_RECEIPT_")) return "回執不符或尚未確認，請查核原操作，不可重送。";
  if (message === "PRIVACY_SOURCE_CHANGED") return "來源已變更，請重新評估並核決。";
  if (message === "PRIVACY_ORIGIN_CHANGED") return "原案歸屬已變更，請重新查證。";
  if (message === "PRIVACY_TARGET_MISMATCH") return "核決版本或摘要不符，請重讀方案。";
  if (message === "PRIVACY_POLICY_UNKNOWN") return "保存依據或適用政策待確認，暫停處置。";
  if (message === "PRIVACY_COPY_SCOPE_UNKNOWN") return "外部副本範圍待確認，請洽資料權責人。";
  if (status === 412) return "原案版本已變更，請比較後重新確認。";
  return "操作受阻，請查核原案與權限。";
}

// Only the original wire request and comparison label survive a mode/route change.
// App scopes authorizedFetch to one identity. No credentials or views in browser storage.
type Outstanding = { original: Command; viewed: string; conflict?: string };
const sessions = new WeakMap<typeof fetch, Map<string, Outstanding>>();
function outstandingFor(fetcher: typeof fetch) {
  let requests = sessions.get(fetcher);
  if (!requests) {
    requests = new Map();
    sessions.set(fetcher, requests);
  }
  return requests;
}

function describe(view: PrivacyView) {
  return [stages[view.status], view.target && "方案 v" + view.target.revision, view.target?.digest].filter(Boolean).join(" · ");
}

export function PrivacyRequestsWorkbench({ fetcher, roles, onBack }: {
  fetcher: typeof fetch; roles: string[]; onBack: () => void;
}) {
  const operator = roles.includes("cms_operator");
  const canRead = operator || roles.includes("compliance_reviewer") || roles.includes("compliance_supervisor");
  const outstanding = outstandingFor(fetcher);
  const [input, setInput] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [view, setView] = useState<PrivacyView>();
  const [problem, setProblem] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState<"read" | "send">();
  const [revision, setRevision] = useState(0);
  const active = useRef<AbortController | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  const id = input.trim().toLowerCase();
  const waiting = outstanding.get(id);

  useLayoutEffect(() => {
    (field.current ?? back.current)?.focus();
    return () => { active.current?.abort(); };
  }, []);

  function reset(value: string) {
    setInput(value);
    setInvalid(false);
    setView(undefined);
    setProblem("");
    setNotice("");
  }

  function deny(error: RecoveryProblem, uid: string) {
    if (error.status === 401) outstanding.clear();
    else outstanding.delete(uid);
    reset("");
    setProblem(explain(error));
  }

  async function load(uid: string, controller: AbortController, receipt?: { version: number; status: string; replayed: boolean }) {
    const { signal } = controller;
    setBusy("read");
    setView(undefined);
    try {
      const fresh = await getPrivacy(fetcher, uid, signal);
      if (signal.aborted) return;
      if (receipt && (fresh.version < receipt.version ||
        (fresh.version === receipt.version && fresh.status !== receipt.status))) throw new Error("STALE_PRIVACY_READ");
      setView(fresh);
      setRevision(value => value + 1);
      if (receipt) {
        outstanding.delete(uid);
        setNotice(receipt.replayed ? "已核對原命令回執，以下為目前原案。" : "已記錄操作，請核對原案與回執。");
      }
    } catch (error) {
      if (signal.aborted) return;
      if (accessLost(error)) deny(error, uid);
      else setProblem(explain(error));
    } finally {
      if (!signal.aborted) {
        active.current = null;
        setBusy(undefined);
      }
    }
  }

  function query(uid = id) {
    if (active.current || !canRead) return;
    if (!isRequestId(uid)) { setInvalid(true); field.current?.focus(); return; }
    reset(uid);
    active.current = new AbortController();
    void load(uid, active.current);
  }

  // A newer, authorized GET makes the original If-Match stale. Only then can
  // the store's receipt-before-CAS path be used without executing a new write.
  const checkable = waiting && !waiting.conflict && view && view.version > waiting.original.version
    && (view.allowed_actions?.includes("lookup") || view.allowed_actions?.includes(waiting.original.action));

  async function submit(payload?: Input) {
    if (active.current || !canRead || outstanding.get(id) !== waiting) return;
    if (!isRequestId(id)) { setInvalid(true); field.current?.focus(); return; }
    let original: Command;
    if (payload) {
      if (waiting || (payload.action === "receive" ? !operator || view || problem : !view?.allowed_actions?.includes(payload.action))) return;
      if (payload.action !== "lookup" && !confirmImpact({
        subject: "個資請求 " + id + (view ? " · " + describe(view) : ""), version: view?.version ?? 0,
        amount: "不適用", effective: "依原案及核定政策", consequence: impacts[payload.action],
      })) return;
      original = command(id, view?.version ?? 0, payload);
    } else {
      if (!waiting || !checkable) return;
      original = waiting.original;
    }
    const attempt = waiting ?? { original, viewed: view ? describe(view) : "受理前" };
    const controller = new AbortController();
    active.current = controller;
    outstanding.set(id, attempt);
    setBusy("send");
    setNotice("");
    setProblem("");
    back.current?.focus();
    try {
      const receipt = await sendPrivacy(fetcher, original, controller.signal);
      if (controller.signal.aborted) return;
      if (waiting && (!receipt.replayed || !view || receipt.version > view.version
        || (receipt.version === view.version && receipt.status !== view.status))) throw new Error("UNCONFIRMED_REPLAY");
      await load(id, controller, receipt);
      return;
    } catch (error) {
      if (controller.signal.aborted) return;
      if (accessLost(error) || (error instanceof RecoveryProblem && error.message === "PRIVACY_ORIGIN_CHANGED")) {
        deny(error, id);
      } else if (!waiting && error instanceof RecoveryProblem && error.status === 412) {
        outstanding.set(id, { ...attempt, conflict: explain(error) });
        await load(id, controller);
        return;
      } else if (!waiting && error instanceof RecoveryProblem && ([400, 405, 409, 422, 428, 429, 501].includes(error.status)
        || error.message === "EVENT_CONTRACT_NOT_REGISTERED")) {
        outstanding.delete(id);
        setView(undefined);
        setProblem(explain(error));
      } else {
        setView(undefined);
        setProblem(waiting ? "未取得相符的原命令回執，請繼續查證。" : "命令回應未確認，請先重讀原案。");
      }
    }
    active.current = null;
    setBusy(undefined);
  }

  const request = waiting && {
    request: id + " · v" + waiting.original.version + " · " + labels[waiting.original.action] + " · " + waiting.original.key,
    owner: "目前登入者", sent: time(waiting.original.sent), last: view ? describe(view) : "待查原案",
  };
  return <section className="workbench" aria-labelledby="privacy-title">
    <header className="recovery-detail-title">
      <h2 id="privacy-title">S21.3 個資請求</h2>
      <button type="button" ref={back} onClick={onBack}>返回恢復清單</button>
    </header>
    {!canRead ? <StatePanel kind="denied" reference="PRIVACY_ACCESS_DENIED" /> :
      <div className="work-layout">
        <form className="panel work-items" onSubmit={event => { event.preventDefault(); query(); }}>
          <label htmlFor="privacy-id">原案請求識別碼（UUID）</label>
          <input id="privacy-id" ref={field} autoComplete="off" disabled={!!busy} value={input}
            aria-invalid={invalid} aria-describedby={invalid ? "privacy-error" : undefined}
            onChange={event => reset(event.target.value)} />
          {invalid && <p id="privacy-error" role="alert">請輸入原案的完整 UUID。</p>}
          <button type="submit" disabled={!!busy}>查詢個資原案</button>
          {operator && !view && !waiting && !busy && !problem &&
            <button type="button" onClick={() => void submit({ action: "receive" })}>受理原案</button>}
          {[...outstanding.keys()].filter(uid => uid !== id).map((uid, index) =>
            <button type="button" key={uid} disabled={!!busy} onClick={() => query(uid)}>查詢待核對原筆 {index + 1}</button>)}
          <p>僅供合成資料查證，勿輸入個資。期限依核定政策，尚未提供。</p>
          <CaseQueue<PrivacyRow> fetcher={fetcher} path="privacy-requests" title="個資請求清單" selected={id}
            revision={revision} disabled={!!busy} id={row => row.request_id}
            choose={row => { if (row.status === "new") reset(row.request_id); else query(row.request_id); }}
            label={row => kinds[row.kind] + " · " + (row.status === "new" ? "待受理" : stages[row.status])}
            detail={row => <>{origins[row.origin]} · 原受理 {time(row.received_at)}
              {row.missing.length > 0 && " · 待補 " + row.missing.map(code => missingLabels[code]).join("、")}</>} />
        </form>
        <div className="work-items">
          {busy === "read" && <StatePanel kind="loading" title="查詢個資原案" />}
          {busy === "send" && request && <StatePanel kind="pending" {...request} next="等待原命令回執" />}
          {problem && <p role="alert">{problem}</p>}
          {notice && <p role="status">{notice}</p>}
          {!busy && waiting && request && (waiting.conflict ? <>
            <p role="alert">{waiting.conflict}</p>
            {view && <StatePanel kind="changed" viewed={"v" + waiting.original.version} current={"v" + view.version}
              differences={<>
                <p>原操作 · {labels[waiting.original.action]} · {waiting.viewed}</p>
                <p>目前 · {describe(view)}</p>
                {view.version > waiting.original.version
                  ? <button type="button" onClick={() => { outstanding.delete(id); setNotice("已確認新版，請重新選擇操作。"); }}>確認使用新版</button>
                  : <p>尚無新版，請先由權責人重讀來源並重新評估。</p>}
              </>} />}
          </> : <>
            <StatePanel kind="unknown" {...request} query={() => query()}
              guidance="查詢原筆只讀取原案，版本增加不代表原命令已執行。" />
            {checkable && <button type="button" onClick={() => void submit()}>以原鍵核對操作回執</button>}
          </>)}
          {view && <RequestDetail view={view} roles={roles} submit={!busy && !waiting ? submit : undefined} />}
        </div>
      </div>}
  </section>;
}

function RequestDetail({ view, roles, submit }: {
  view: PrivacyView; roles: string[]; submit?: (input: Input) => void;
}) {
  const { target, approval, evidence, allowed_actions: allowed, status } = view;
  const operator = roles.includes("cms_operator");
  const missing = view.missing.map(code => missingLabels[code]).join("、");
  const can = (action: Action) => submit && allowed?.includes(action);
  return <article className="work-item" aria-labelledby="privacy-detail">
    <h3 id="privacy-detail">{kinds[view.kind]} · {stages[status]} · v{view.version}</h3>
    <dl>
      <div><dt>原案請求識別碼</dt><dd>{view.request_id}</dd></div>
      <div><dt>原受理時間</dt><dd>{time(view.received_at)}</dd></div>
      <div><dt>身分、範圍與安全通路</dt><dd>{missing ? "待補正 · " + missing : "來源未列缺項"}</dd></div>
      <div><dt>核決</dt><dd>{approval ? time(approval.at) + " · " + approval.actor_id : "尚未核准"}</dd></div>
    </dl>
    {missing && <StatePanel kind="returned" issue={missing + "，暫停資料交付"} owner="個資承辦"
      method="請當事人在核定安全通路補正" release="重查原案驗證" reviewPoint="原案範圍評估" />}
    {status === "returned" && <StatePanel kind="returned" issue="安全回覆退回" owner="個資承辦與法遵"
      method="在來源修正安全通路或回覆" release="修正版重新核決" reviewPoint="回覆審核，不重做資料處置" />}
    {target && evidence && <>
      <h3>方案 v{target.revision} · 處理範圍與保全</h3>
      <dl>
        {view.decisions.map(item => <div key={item.category}>
          <dt>{categories[item.category]} · {purposes[item.purpose]}</dt>
          <dd>{item.action === "retain" ? "保留" : operations[item.action]} · {reasons[item.reason]} · {retention[item.retention]}
            <br />副本 {item.copy_ids.length} 筆</dd>
        </div>)}
      </dl>
      <details>
        <summary>核定目標與來源證據（唯讀）</summary>
        <dl>
          <div><dt>方案摘要</dt><dd>{target.digest}</dd></div>
          <div><dt>本人驗證</dt><dd>{evidence.identity_evidence}</dd></div>
          <div><dt>範圍驗證</dt><dd>{evidence.scope_evidence}</dd></div>
          <div><dt>安全通路</dt><dd>{evidence.channel_id}</dd></div>
          <div><dt>回覆摘要</dt><dd>{evidence.reply_sha256}</dd></div>
          {evidence.correction_sha256 && <div><dt>更正摘要</dt><dd>{evidence.correction_sha256}</dd></div>}
          {view.decisions.map(item => <div key={item.category}>
            <dt>{categories[item.category]} · 資料版本與依據</dt><dd>{item.version_id} · {item.basis_id}</dd>
          </div>)}
        </dl>
      </details>
    </>}
    {!!view.operations.length && <h3>原操作與外部回執</h3>}
    {view.operations.map(op => <section key={op.operation_id}>
      <h4>{operations[op.kind]} · {results[op.status]} · 方案 v{op.target.revision}</h4>
      <p>{op.category && categories[op.category]} {op.operation_id}{op.copy_id && " · 副本 " + op.copy_id}</p>
      {!!op.observations.length && <details>
        <summary>回執歷程（{op.observations.length} 筆）</summary>
        <ol>{op.observations.map((o, i) => <li key={i}>
          查詢 {time(o.checked_at)} · {results[o.status]} {o.observed_at && " · 觀察 " + time(o.observed_at)}
          {o.evidence_id && " · 證據 " + o.evidence_id}{o.new_version_id && " · 新版 " + o.new_version_id}
        </li>)}</ol>
      </details>}
      {operator && can("lookup") && !["confirmed", "delivered", "returned"].includes(op.status) &&
        <button type="button" onClick={() => submit?.({ action: "lookup", operation_id: op.operation_id })}>
          查原操作回執 · {op.operation_id}
        </button>}
    </section>)}
    {!allowed ? <p role="alert">伺服器未提供個案操作權限，僅供查閱。</p>
      : !allowed.length && <p>目前沒有可執行的操作。</p>}
    <footer className="recovery-actions">
      {operator && can("refresh") && ["needs_supplement", "ready", "review", "approved"].includes(status) &&
        <button type="button" onClick={() => submit?.({ action: "refresh" })}>{labels.refresh}</button>}
      {roles.includes("compliance_reviewer") && can("assess") && ["ready", "review", "approved", "reply_ready", "returned"].includes(status) &&
        <button type="button" onClick={() => submit?.({ action: "assess" })}>{labels.assess}</button>}
      {roles.includes("compliance_supervisor") && can("approve") && status === "review" && target &&
        <button type="button" onClick={() => submit?.({ action: "approve", revision: target.revision, digest: target.digest })}>{labels.approve}</button>}
      {operator && can("process") && status === "approved" &&
        <button type="button" onClick={() => submit?.({ action: "process" })}>{labels.process}</button>}
      {operator && can("reply") && status === "reply_ready" &&
        <button type="button" onClick={() => submit?.({ action: "reply" })}>{labels.reply}</button>}
    </footer>
  </article>;
}
