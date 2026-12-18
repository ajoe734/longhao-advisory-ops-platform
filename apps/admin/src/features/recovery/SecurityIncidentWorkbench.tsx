import { useLayoutEffect, useRef, useState } from "react";
import { StatePanel } from "../../shell/states";
import { RecoveryProblem } from "./api";
import { accessLost, time } from "./view";
import {
  approvals, deadlines, getIncident, isId, notifications, repairs, type Incident,
} from "./security-incident-api";

function explain(error: Error) {
  if (!(error instanceof RecoveryProblem)) return "連線中斷或資料不符，請重查原案。";
  if (error.status === 401) return "登入已失效，請重新登入。";
  if (error.message === "INCIDENT_INDEPENDENT_APPROVAL_REQUIRED") return "製單與核定須由不同人員辦理。";
  if (error.status === 403) return "此身分無權執行本案操作。";
  if (error.message === "INCIDENT_NOT_FOUND") return "查無原案或已無權查看。";
  if ([404, 405, 501].includes(error.status)) return "資安事件路由尚未掛載或契約不符。";
  if (error.message === "EVENT_CONTRACT_NOT_REGISTERED") return "資安事件契約尚未登錄。";
  if (error.status === 412) return "案卷版本或影響資料已變更，請重讀原案。";
  if (error.status === 409) return "原核定、證明或通知操作不符，請重查原案。";
  if (error.status >= 500) return "資安事件服務暫時無法使用，請稍後重查。";
  return "請核對原案、版本及操作權限。";
}

export function SecurityIncidentWorkbench({ fetcher, onBack }: { fetcher: typeof fetch; onBack: () => void }) {
  const [input, setInput] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [current, setCurrent] = useState<{ view: Incident; at: string }>();
  const [error, setError] = useState<Error>();
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const id = input.trim().toLowerCase();
  const view = current?.view;
  useLayoutEffect(() => {
    field.current?.focus();
    return () => active.current?.abort();
  }, []);

  function clear(value: string) {
    active.current?.abort();
    active.current = null;
    setBusy(false);
    setInput(value);
    setInvalid(false);
    setCurrent(undefined);
    setError(undefined);
  }

  function fail(error: unknown) {
    if (accessLost(error)) clear("");
    setError(error instanceof Error ? error : new Error());
  }

  async function query() {
    if (active.current) return;
    if (!isId(id)) {
      setInvalid(true);
      field.current?.focus();
      return;
    }
    clear(id);
    const { signal } = active.current = new AbortController();
    setBusy(true);
    try {
      const fresh = await getIncident(fetcher, id, signal);
      if (!signal.aborted) setCurrent({ view: fresh, at: time(new Date().toISOString()) });
    } catch (error) {
      if (!signal.aborted) fail(error);
    } finally {
      if (!signal.aborted) {
        active.current = null;
        setBusy(false);
      }
    }
  }

  const reference = error instanceof RecoveryProblem && error.correlation || "未提供";
  return <section className="workbench" aria-labelledby="incident-title">
    <header className="recovery-detail-title">
      <h2 id="incident-title">S21.3 資安事件</h2>
      <button type="button" onClick={onBack}>返回恢復清單</button>
    </header>
    <div className="work-layout">
      <form className="panel work-items" onSubmit={event => { event.preventDefault(); void query(); }}>
        <label htmlFor="incident-id">資安事件案號（UUID）</label>
        <input id="incident-id" ref={field} autoComplete="off" value={input} aria-invalid={invalid}
          aria-describedby={invalid ? "incident-error" : "incident-hint"} onChange={event => clear(event.target.value)} />
        {invalid && <p role="alert" id="incident-error">請輸入完整的案號 UUID。</p>}
        <button type="submit" disabled={busy}>查詢資安原案</button>
        <p id="incident-hint">請使用合成案號。一般查詢僅顯示處理狀態，調查資料與核定通知須分別授權。</p>
      </form>
      <div className="work-items">
        {busy && <StatePanel kind="loading" title="查詢資安原案" />}
        {error && (accessLost(error) ? <StatePanel kind="denied" title={explain(error)} reference={reference} />
          : <StatePanel kind="failed" title={explain(error)} reference={reference} retry={query} />)}
        {view && <div className="work-detail">
          <article className="work-item" aria-labelledby="incident-summary">
            <h3 id="incident-summary" role="status">原案 v{view.version} · {view.complete ? "各軸均已核實" : "仍有待辦"}</h3>
            <dl>
              <div><dt>影響範圍</dt><dd>{view.impact === "known" ? "範圍已明" : "範圍待查，持續補證"}</dd></div>
              <div><dt>圍堵</dt><dd>{view.contained ? "已有圍堵證明" : "待核實圍堵"}</dd></div>
              <div><dt>證據保全</dt><dd>{view.preserved ? "已有保全證明" : "待核實保全"}</dd></div>
              <div><dt>方案核定</dt><dd>{approvals[view.approval]}</dd></div>
              <div><dt>修復</dt><dd>{repairs[view.repair]}</dd></div>
              <div><dt>通知</dt><dd>{notifications[view.notification]}</dd></div>
            </dl>
            {!view.allowed_actions?.length && <p>未取得逐案操作權限，僅供查閱。</p>}
          </article>
          <aside className="panel"><h3>本案上下文</h3><p>案號 {id}</p>
            <p>查詢時間 {current.at}</p><p>適用期限 · {deadlines[view.deadline]}</p></aside>
        </div>}
      </div>
    </div>
  </section>;
}
