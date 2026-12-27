import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { StatePanel } from "../../shell/states";
import { PrivacyRequestsWorkbench } from "./PrivacyRequestsWorkbench";
import { RecoveryDrillWorkbench } from "./RecoveryDrillWorkbench";
import { Resolution } from "./Resolution";
import { SecurityIncidentWorkbench } from "./SecurityIncidentWorkbench";
import { VendorGovernanceWorkbench } from "./VendorGovernanceWorkbench";
import { kinds, states } from "./api";
import type { CaseDetail, Kind, Reason, RecoveryProblem, State, Summary, Versioned } from "./api";
import {
  accessLost, canCheckReceipt, describe, duration, errorText, followUps, kindLabel, originalLabel, nextRole, planLabel, reasons, roleLabel,
  rootCauses, rowId, sessionFor, sourceLink, stateLabel, time, useRecoveryData, type Attempt, type RecoverySession,
} from "./view";
import "./styles.css";

const countStates = ["waiting", "unknown", "failed", "succeeded"] as const;
const missing = "未取得";
const modes = { vendor: "供應商風險與合約", drill: "備份與復原演練", incident: "資安事件", privacy: "個資請求" };
type Mode = keyof typeof modes;
const screens: [string, Mode[]][] = [["S21.2 系統營運", ["vendor", "drill"]], ["S21.3 資安與個資", ["incident", "privacy"]]];

function queuePosition(list: HTMLDivElement) {
  return { left: list.scrollLeft, top: list.scrollTop, x: window.scrollX, y: window.scrollY };
}

const readRoles: Record<Kind, string[]> = {
  publication: ["compliance_reviewer"],
  legendflow_sync: ["delivery_operator"],
  signature: ["analyst_signer", "analyst_reviewer", "compliance_reviewer"],
  delivery: ["delivery_operator", "delivery_supervisor"],
  refund: ["finance_operator", "finance_checker"],
  payment: ["finance_operator", "finance_checker"],
};

/** Link only users that may read the corresponding original transaction. */
export function RecoveryLink({ kind, roles }: { kind: Kind; roles?: string[] }) {
  return roles?.some((role) => readRoles[kind].includes(role))
    ? <p><a href="#/operations/jobs">查詢{kindLabel[kind]}原筆與安全恢復</a></p>
    : null;
}

export function RecoveryWorkbench({ fetcher, roles }: { fetcher: typeof fetch; roles: string[] }) {
  const session = sessionFor(fetcher);
  return <Inbox key={session.id} session={session} roles={roles} fetcher={fetcher} />;
}

function Inbox({ session, roles, fetcher }: { session: RecoverySession; roles: string[]; fetcher: typeof fetch }) {
  const { api } = session;
  const available = kinds.filter((source) => readRoles[source].some((role) => roles.includes(role)));
  const [mode, setMode] = useState<Mode | null>(null);
  const openers = useRef<Partial<Record<Mode, HTMLButtonElement | null>>>({});
  const restoreOpener = useRef<typeof mode>(null);
  useLayoutEffect(() => {
    if (!mode && restoreOpener.current) {
      const opener = openers.current[restoreOpener.current];
      restoreOpener.current = null;
      opener?.focus();
    }
  }, [mode]);
  const [kind, setKind] = useState<Kind | "">("");
  const [state, setState] = useState<State | "">("");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [cursors, setCursors] = useState<string[]>([]);
  const [selected, setSelected] = useState<Summary | null>(null);
  const [departure, setDeparture] = useState<{ id: string; leave: () => void } | null>(null);
  const prompt = useRef<HTMLDialogElement>(null);
  function guard(leave: () => void) {
    const id = selected && rowId(selected);
    if (id && session.drafts.has(id)) setDeparture({ id, leave });
    else leave();
  }
  useLayoutEffect(() => {
    if (departure && prompt.current && !prompt.current.open) prompt.current.showModal();
  }, [departure]);
  function decide(choice: "cancel" | "discard" | "keep") {
    if (!departure) return;
    prompt.current?.close();
    setDeparture(null);
    if (choice === "cancel") return;
    if (choice === "discard") session.drafts.delete(departure.id);
    departure.leave();
  }
  const [revision, setRevision] = useState(0);
  const title = useRef<HTMLHeadingElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const position = useRef<ReturnType<typeof queuePosition> | null>(null);
  const returnId = useRef<string | null>(null);
  // Refresh may replace a different button than the one that opened Detail.
  const refreshFocus = useRef<{ id: string; position: ReturnType<typeof queuePosition> | null } | null>(null);
  const loading = useRef<HTMLParagraphElement>(null);
  const queue = useRef<HTMLElement>(null);
  const refresh = useCallback(() => {
    // A command may finish after the user has already returned to the queue.
    const active = document.activeElement;
    if (active?.matches("button.recovery-link, .recovery-pagination button") && queue.current?.contains(active)) {
      refreshFocus.current = { id: active.id, position: list.current && queuePosition(list.current) };
    }
    setRevision((current) => current + 1);
  }, []);
  const load = useCallback((signal: AbortSignal) => {
    if (mode) return Promise.resolve(null);
    const params = new URLSearchParams();
    if (kind) params.set("kind", kind);
    if (state) params.set("state", state);
    if (search) params.set("q", search);
    const cursor = cursors.at(-1);
    if (cursor) params.set("after", cursor);
    return api.list(params, signal);
  }, [api, kind, state, search, cursors, revision, mode]);
  const data = useRecoveryData(load);

  useLayoutEffect(() => {
    session.refresh = refresh;
    return () => { delete session.refresh; };
  }, [session, refresh]);

  useLayoutEffect(() => {
    if (data.kind === "error" && accessLost(data.error)) {
      for (const [id, draft] of session.drafts) {
        if (data.error.status === 401 || !kind || draft.kind === kind) session.drafts.delete(id);
      }
      setDeparture(null);
      // A filtered 403 says nothing about pending commands in other domains.
      for (const [id, attempt] of session.attempts) {
        if (data.error.status === 401 || !kind || attempt.command.kind === kind) session.attempts.delete(id);
      }
      setSelected(null);
    }
  }, [data, session, kind]);

  // A fresh queue can withdraw a grant while Detail is still mounted.
  useLayoutEffect(() => {
    if (data.kind !== "ready" || !data.value) return;
    for (const row of data.value.items) {
      const id = rowId(row);
      if (!session.drafts.has(id) || session.matchesDraft(row)) continue;
      session.drafts.delete(id);
      if (session.detail?.id === id) {
        setDeparture(null);
        setSelected(null);
      }
    }
  }, [data, session]);

  // Only a refresh of the same queue may resume a pending return.
  useLayoutEffect(() => {
    refreshFocus.current = null;
    returnId.current = null;
    position.current = null;
  }, [api, kind, state, query, search, cursors]);

  useLayoutEffect(() => {
    const returning = selected === null && returnId.current !== null;
    const id = returning ? returnId.current : refreshFocus.current?.id;
    if (!id) return;
    if (data.kind === "loading") {
      // Keep a visible keyboard stop while stale rows are absent.
      loading.current?.focus();
      const cancel = () => {
        refreshFocus.current = null;
        returnId.current = null;
      };
      document.addEventListener("focusin", cancel, { once: true });
      return () => document.removeEventListener("focusin", cancel);
    }
    const button = data.kind === "ready" && document.getElementById(id);
    const saved = returning ? position.current : refreshFocus.current?.position;
    refreshFocus.current = null;
    returnId.current = null;
    if (returning) position.current = null;
    if (!button || !queue.current?.contains(button)) {
      title.current?.focus();
      return;
    }
    button.focus({ preventScroll: !!saved });
    if (saved) {
      if (list.current) {
        list.current.scrollLeft = saved.left;
        list.current.scrollTop = saved.top;
      }
      if (window.scrollX !== saved.x || window.scrollY !== saved.y) {
        window.scrollTo({ left: saved.x, top: saved.y, behavior: "instant" });
      }
    }
    // The row may have moved after sorting or a change in page height.
    button.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [selected, data.kind]);

  function open(next: Mode) {
    returnId.current = null;
    refreshFocus.current = null;
    setSelected(null);
    setMode(next);
  }
  function back() {
    restoreOpener.current = mode;
    setMode(null);
  }
  if (mode === "privacy") return <PrivacyRequestsWorkbench fetcher={fetcher} roles={roles} onBack={back} />;
  if (mode === "incident") return <SecurityIncidentWorkbench fetcher={fetcher} onBack={back} />;
  if (mode === "drill") return <RecoveryDrillWorkbench fetcher={fetcher} onBack={back} />;
  if (mode === "vendor") return <VendorGovernanceWorkbench fetcher={fetcher} onBack={back} />;
  const page = data.kind === "ready" ? data.value : null;
  return <div className="provider-recovery">
    <header>
      <h2 ref={title} tabIndex={-1}>系統異常與安全恢復中心</h2>
      <p>依原筆簽章、投遞、付款及退款追蹤供應商結果與待辦。</p>
      <div role="group" aria-label="切換工作頁"
        style={{ display: "flex", flexWrap: "wrap", gap: "var(--space-2)", marginTop: "var(--space-3)" }}>
        {screens.map(([screen, keys]) => <span key={screen} role="group" aria-label={screen}
          style={{ display: "inline-flex", flexWrap: "wrap", alignItems: "center", gap: "var(--space-2)" }}>
          <small>{screen}</small>
          {keys.map(key =>
            <button type="button" className="worklist-reload" key={key} ref={node => { openers.current[key] = node; }}
              onClick={() => guard(() => open(key))}>{modes[key]}</button>)}
        </span>)}
      </div>
    </header>
    {page && <dl className="recovery-counts" aria-label="篩選結果統計">
      {countStates.map((status) => <div key={status}><dt>{stateLabel[status]}</dt><dd>{page.counts[status]}</dd></div>)}
    </dl>}
    <section ref={queue} className="panel" aria-labelledby="recovery-queue">
      <h3 id="recovery-queue">異常佇列</h3>
      <form className="recovery-filters" onSubmit={(event) => { event.preventDefault(); setCursors([]); setSearch(query.trim()); }}>
        <label>原物件／Correlation ID／Provider
          <input type="search" maxLength={160} value={query} onChange={(event) => setQuery(event.target.value)} />
        </label>
        <label>業務
          <select value={kind} onChange={(event) => { setCursors([]); setKind(event.target.value as Kind | ""); }}>
            <option value="">全部可查業務</option>
            {available.map((value) => <option key={value} value={value}>{kindLabel[value]}</option>)}
          </select>
        </label>
        <label>結果
          <select value={state} onChange={(event) => { setCursors([]); setState(event.target.value as State | ""); }}>
            <option value="">全部結果</option>
            {states.map((value) => <option key={value} value={value}>{stateLabel[value]}</option>)}
          </select>
        </label>
        <button type="submit">搜尋</button>
        <button type="button" onClick={() => guard(() => { setSelected(null); setCursors([]); refresh(); })}>重新載入</button>
      </form>
      {data.kind === "loading" && <p ref={loading} tabIndex={-1} role="status">載入異常佇列中…</p>}
      {data.kind === "error" && <p role="alert">{errorText(data.error)}</p>}
      {page && <>
        {page.items.length > 0 ? <div ref={list} className="recovery-scroll">
          <table className="data" aria-label="外部 provider 異常">
            <thead><tr><th scope="col">原物件</th><th scope="col">Provider</th><th scope="col">結果</th>
              <th scope="col">等待時間</th><th scope="col">最後回執</th></tr></thead>
            <tbody>{page.items.map((row) => <tr key={`${row.kind}:${row.id}`}>
              <th scope="row"><button type="button" id={rowId(row)} className="recovery-link" aria-expanded={selected?.id === row.id && selected.kind === row.kind}
                onClick={() => {
                  if (selected && rowId(selected) === rowId(row)) return;
                  guard(() => {
                    returnId.current = null;
                    position.current = list.current && queuePosition(list.current);
                    setSelected(row);
                  });
                }}>
                {originalLabel(row)} <small>{row.id}</small>
              </button></th>
              <td>{row.provider ?? missing}</td><td><span className={`recovery-state ${row.state}`}>{stateLabel[row.state]}</span></td>
              <td>{duration(row.wait_seconds)}</td><td>{row.last_receipt ? time(row.last_receipt.at) : missing}</td>
            </tr>)}</tbody>
          </table>
        </div> : <p role="status">目前沒有符合條件的案件。</p>}
        <div className="recovery-pagination">
          {cursors.length > 0 && <button id="recovery-prev" type="button" onClick={() => setCursors(cursors.slice(0, -1))}>上一頁</button>}
          {page.next_after && <button id="recovery-next" type="button" onClick={() => {
            const next = page.next_after;
            if (next) setCursors([...cursors, next]);
          }}>下一頁</button>}
        </div>
      </>}
    </section>
    {selected && <Detail key={rowId(selected)} session={session} row={selected}
      queueLoading={data.kind === "loading"} onChanged={refresh} onClose={() => guard(() => {
        refreshFocus.current = null;
        returnId.current = rowId(selected);
        setSelected(null);
      })} />}
    {departure && <dialog ref={prompt} aria-labelledby="handoff-leave" onCancel={() => decide("cancel")}>
      <h3 id="handoff-leave">交接原因尚未送出，要保留草稿嗎？</h3>
      <p>草稿只保留在本次登入期間，重新整理網頁後會清除。</p>
      <div className="recovery-actions">
        <button type="button" onClick={() => decide("cancel")}>取消離開</button>
        <button type="button" onClick={() => decide("discard")}>捨棄草稿並離開</button>
        <button type="button" onClick={() => decide("keep")}>保留草稿並離開</button>
      </div>
    </dialog>}
  </div>;
}

function Detail({ session, row, queueLoading, onChanged, onClose }: {
  queueLoading: boolean;
  session: RecoverySession; row: Summary; onChanged: () => void; onClose: () => void;
}) {
  const id = rowId(row);
  const [attempt, setAttempt] = useState(() => session.attempts.get(id));
  const [reason, setReason] = useState<Reason | "">(attempt?.draft ?? "");
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [notice, setNotice] = useState("");
  const [denial, setDenial] = useState<RecoveryProblem | null>(null);
  const load = useCallback(async (signal: AbortSignal) => {
    const current = await session.api.get(row.kind, row.id, signal);
    const original = session.attempts.get(id);
    if (current.value.related_id !== row.related_id || (original && current.value.related_id !== original.relatedId)) {
      if (!signal.aborted) session.drafts.delete(id);
      throw new Error("RECOVERY_TARGET_CHANGED");
    }
    return current;
  }, [id, session, row.kind, row.id, row.related_id, revision]);
  const detail = useRecoveryData(load);
  const data = denial ? { kind: "error" as const, error: denial } : detail;
  const panel = useRef<HTMLElement>(null);
  const detailTitle = useRef<HTMLHeadingElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    // The queue above can change height after the detail has already settled.
    if (notice && back.current && document.activeElement === back.current) {
      back.current.scrollIntoView?.({ block: "center", inline: "nearest" });
    }
  }, [notice, queueLoading, data.kind]);
  useEffect(() => { detailTitle.current?.focus(); }, []);
  useLayoutEffect(() => {
    // A grant can disappear between the queue response and opening the detail.
    if (detail.kind === "error" && accessLost(detail.error)) {
      if (detail.error.status === 401) session.drafts.clear();
      else session.drafts.delete(id);
      session.attempts.delete(id);
      setAttempt(undefined);
      setNotice("");
      setReason("");
      setError("");
      onChanged();
    }
  }, [detail, session, id, onChanged]);

  useLayoutEffect(() => {
    if (detail.kind !== "ready" || session.attempts.has(id)) return;
    const current = detail.value;
    if (!current.etag || !session.matchesDraft(current.value)) session.drafts.delete(id);
    setReason(session.drafts.get(id)?.reason ?? "");
  }, [detail, session, id]);

  function edit(current: Versioned, next: Reason | "") {
    session.edit(current, next);
    setReason(next);
  }

  function preserveDetailFocus() {
    const active = document.activeElement;
    if (panel.current?.contains(active) && active !== detailTitle.current && active !== back.current) {
      back.current?.focus();
    }
  }

  // Only the mounted detail for this identity and original can receive results.
  useLayoutEffect(() => {
    session.detail = { id, receive(outcome) {
      setAttempt(session.attempts.get(id));
      setNotice("");
      setError("");
      if (outcome.kind === "pending") {
        if (document.activeElement?.closest(".recovery-actions, [data-state=unknown]")) back.current?.focus();
      } else if (outcome.kind === "denied") {
        preserveDetailFocus();
        setReason("");
        setDenial(outcome.error);
      } else if (outcome.kind === "saved" || outcome.kind === "changed") {
        preserveDetailFocus();
        setReason("");
        setNotice(outcome.kind === "saved" ? outcome.message : "案件已有更新，請比較後再確認。");
        setRevision(value => value + 1);
      } else if (outcome.kind === "failed") setError(outcome.message);
    } };
    return () => { delete session.detail; };
  }, [id, session]);

  function reload() {
    back.current?.focus();
    setDenial(null);
    setRevision(value => value + 1);
  }

  function confirm(current: Versioned, original: Attempt, restore: boolean) {
    if (session.attempts.get(id) !== original || current.value.version <= original.version || !current.etag) return;
    session.attempts.delete(id);
    setAttempt(undefined);
    setNotice("");
    edit(current, restore && current.value.allowed_actions.includes("handoff") ? original.draft : "");
    back.current?.focus();
  }

  return <section ref={panel} className="panel recovery-detail" aria-labelledby="recovery-detail">
    <div className="recovery-detail-title">
      <h3 id="recovery-detail" tabIndex={-1} ref={detailTitle}>異常詳情與安全恢復</h3>
      <button ref={back} type="button" onClick={onClose}>返回佇列</button>
    </div>
    {notice && data.kind !== "error" && <p role="status">{notice}</p>}
    {data.kind === "loading" && <p role="status">讀取原業務物件中…</p>}
    {data.kind === "error" && <>
      <p role="alert">{errorText(data.error)}</p>
      {!accessLost(data.error) && attempt && <p role="status">
        {attempt.kind === "changed" ? "案件已有更新，尚未取得可比較的版本。"
          : attempt.kind === "pending" ? "原操作仍在處理中。" : "原操作結果未知，待查原筆。"}
      </p>}
      <button type="button" onClick={reload}>重新載入詳情</button>
    </>}
    {data.kind === "ready" && <>
      <Facts value={data.value.value} />
      {!data.value.etag && <p role="alert">未取得有效版本，請先<button type="button" onClick={reload}>重新載入詳情</button>。</p>}
      {error && <p role="alert">{error}</p>}
      {attempt?.kind === "changed"
        ? <Conflict current={data.value} attempt={attempt} reload={reload}
            confirm={restore => confirm(data.value, attempt, restore)} />
        : <Actions session={session} current={data.value} attempt={attempt} reason={reason} setReason={next => edit(data.value, next)} reload={reload} />}
      {!attempt && data.value.value.resolution && <Resolution key={data.value.value.version} api={session.api}
        current={data.value} done={message => { setNotice(message); setRevision(value => value + 1); onChanged(); }} />}
    </>}
  </section>;
}

function Facts({ value }: { value: CaseDetail }) {
  const { last_receipt, last_lookup } = value;
  return <>
    <p><strong>{originalLabel(value)} · {stateLabel[value.state]}</strong> · 原業務狀態 {value.domain_state}</p>
    <dl className="recovery-facts">
      <dt>原物件 ID</dt><dd>{value.id}</dd>
      <dt>關聯業務物件</dt><dd>{sourceLink(value) ? <a href={sourceLink(value) ?? undefined}>{value.related_id}（開啟業務模組）</a> : value.related_id}</dd>
      <dt>Provider</dt><dd>{value.provider ?? missing}</dd>
      <dt>原 provider 參考</dt><dd>{value.provider_ref ?? missing}</dd>
      <dt>原查詢鍵指紋</dt><dd><code>{value.lookup_key_sha256 ?? missing}</code></dd>
      <dt>本筆 Correlation ID</dt><dd>{value.correlation_id ?? missing}</dd>
      <dt>起始時間／等待</dt><dd>{time(value.started_at)} · {duration(value.wait_seconds)}</dd>
      <dt>最後原業務回執</dt><dd>{last_receipt
        ? `${last_receipt.kind === "callback" ? "供應商回呼" : "原模組處理紀錄"} · ${last_receipt.state} · ${time(last_receipt.at)} · ${last_receipt.ref}`
        : missing}</dd>
      <dt>最後查詢觀察</dt><dd>{last_lookup
        ? `${last_lookup.unavailable ? "查詢服務暫時無法使用" : stateLabel[last_lookup.state]} · ${time(last_lookup.at)} · ${last_lookup.correlation_id}`
        : "尚未查原筆"}
        {last_lookup?.provider_ref && <small>查到的 provider 參考 {last_lookup.provider_ref}</small>}
      </dd>
      <dt>交接角色</dt><dd>{value.responsible_role ? roleLabel[value.responsible_role] : "待業務人員接手"}</dd>
    </dl>
    {last_lookup && last_lookup.state === "succeeded" && value.state !== "succeeded" &&
      <p role="status">供應商已回報成功，待原業務模組驗證正式回執。</p>}
    {value.state === "unknown" && last_lookup?.unavailable && <p className="unknown-result">依賴服務 {value.provider ?? missing} 目前無法查詢，影響業務物件 {value.related_id}。
      結果維持未知並持續阻擋重送，{value.responsible_role ? "已交接，等候原始回執。" : "請交接業務負責人或等候原始回執。"}</p>}
    {value.timeline.length > 0 && <details>
      <summary>查詢與交接紀錄（{value.timeline.length} 筆）</summary>
      <ol>{value.timeline.map((item) => <li key={item.id}>
        {time(item.at)} · {roleLabel[item.actor_role]} · {timelineText(item)}
        {item.reason && ` · ${reasons[item.reason]}`}
        <small>處理人 {item.actor_id} · 回執 {item.correlation_id}</small>
      </li>)}</ol>
    </details>}
  </>;
}

function timelineText(item: CaseDetail["timeline"][number]) {
  if (item.observation) return `查原筆：${stateLabel[item.observation]}`;
  if (item.plan) return `提出方案：${planLabel[item.plan]}`;
  if (item.root_cause) return `驗證結案：${rootCauses[item.root_cause]} · ${followUps[item.follow_up!]}`;
  return item.action === "approve_plan" ? "核定恢復方案" : `交接 ${roleLabel[item.assigned_role ?? ""]}`;
}

function intent(attempt: Attempt) {
  return attempt.input.action === "handoff" ? `人工核對 · ${reasons[attempt.input.reason]}` : "查詢原始結果";
}

function Conflict({ current, attempt, reload, confirm }: {
  current: Versioned; attempt: Attempt; reload: () => void; confirm: (restore: boolean) => void;
}) {
  const { value } = current;
  const newer = current.etag && value.version > attempt.version;
  const valid = newer && value.allowed_actions.includes(attempt.input.action);
  return <StatePanel kind="changed" viewed={`v${attempt.version}`} current={`v${value.version}`}
    differences={<>
      <p>原操作 · {intent(attempt)}</p>
      {attempt.input.action === "query_original" && attempt.draft && <p>交接草稿 · {reasons[attempt.draft]}</p>}
      <p>原版 · {attempt.viewed}</p>
      <p>目前 · {describe(value)}</p>
      {!newer && <p>尚未取得有效新版。<button type="button" onClick={reload}>查詢原筆</button></p>}
      {newer && <>
        <p>{valid ? "確認後可依新版重新操作，仍需另行送出。" : "原操作在此版本已不可用。"}</p>
        <button type="button" onClick={() => confirm(false)}>捨棄草稿，確認使用新版</button>
      </>}
    </>}
    reapplyValid={valid ? () => confirm(true) : undefined} />;
}

function Actions({ session, current, attempt, reason, setReason, reload }: {
  session: RecoverySession; current: Versioned; attempt?: Attempt; reason: Reason | "";
  setReason: (reason: Reason | "") => void; reload: () => void;
}) {
  const { value } = current;
  const request = attempt && {
    request: `${originalLabel(value)} ${value.id} · v${attempt.version} · ${intent(attempt)} · ${attempt.command.key}`,
    sent: attempt.sent, owner: "目前登入者", last: `案件讀取於 ${time(current.readAt)}`,
  };
  if (attempt?.kind === "unknown" && request) return <>
    <StatePanel kind="unknown" {...request} query={reload}
      guidance="查詢原筆只讀取案件。版本變化與供應商觀察無法確認本次操作。取得可核對的新版後，才能用原鍵查回執。" />
    {attempt.checkFailed && <p role="alert">未取得相符的原命令回執，仍待查證。</p>}
    {canCheckReceipt(attempt, current) && <div className="recovery-actions">
      <button type="button" onClick={() => void session.send(current, attempt)}>
        以原鍵核對操作回執
      </button>
    </div>}
  </>;
  if (!value.allowed_actions.length && !attempt) return null;

  const disabled = !!attempt || !current.etag;
  return <div className="recovery-actions">
    {value.allowed_actions.includes("query_original") && <button type="button" disabled={disabled}
      onClick={() => void session.send(current, { input: { action: "query_original" }, draft: reason })}>查詢原始結果</button>}
    {value.allowed_actions.includes("handoff") && <form onSubmit={(event) => {
      event.preventDefault();
      if (!disabled && reason) void session.send(current, { input: { action: "handoff", reason }, draft: reason });
    }}>
      <label>交接給{roleLabel[nextRole[value.kind]]}
        <select required value={reason} disabled={disabled} onChange={(event) => setReason(event.target.value as Reason | "")}>
          <option value="">選擇交接原因</option>
          {Object.entries(reasons).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
        </select>
      </label>
      <button type="submit" disabled={disabled || !reason}>開啟人工核對</button>
    </form>}
    {request && <StatePanel kind="pending" {...request} next="收到回應後核對原筆" />}
  </div>;
}
