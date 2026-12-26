import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ActionError, describe } from "../../screens/common";
import { useDraft } from "../../shell/drafts";
import { StatePanel } from "../../shell/states";
import { idempotencyKey, navigate, taipeiTime, useViewState, type DevIdentity } from "../../shell/runtime";
import { AmlCaseList } from "./AmlWorkbench";
import { M04ApiError, type FetchM04Api } from "./api";
import { SCREENING_LABEL } from "./EvidenceSelection";
import { CASE_STATE_LABEL, CASE_VIEW_LABEL, FILING_STATE_LABEL, FILING_VIEW_LABEL, codes } from "./labels";
import type { AmlCase, AmlScreening, CaseListView, CursorList, FilingListView, FilingWorkItem, Page, ScreeningEntry, ViewState } from "./types";
import { failedState, isAllowed } from "./viewState";

type Restart = { key: string; body: Record<string, unknown>; application: string; sent: string };

// Restricted filters and an unresolved recheck survive navigation for one
// signed-in identity. Nothing here is written to browser storage.
export type ListMemory = {
  list: "cases" | "checks" | "filings";
  cases: { reference?: string; view?: CaseListView; cursor?: string; asOf?: string };
  checks: { application_id?: string; cursor?: string };
  filings: { view?: FilingListView; cursor?: string };
  opened?: { id: string; filing: boolean };
  restart?: Restart;
};
const memories = new WeakMap<object, ListMemory>();

export function listMemory(session: object): ListMemory {
  const memory = memories.get(session) ?? { list: "cases", cases: {}, checks: {}, filings: {} };
  memories.set(session, memory);
  return memory;
}

const TABS = { cases: "例外案件", checks: "未完成檢核", filings: "受限申報" };

function Views<K extends string>({ label, labels, value, onChange }: {
  label: string; labels: Record<K, string>; value?: K; onChange: (view?: K) => void;
}) {
  return <div className="m04-buttons" role="group" aria-label={label}>
    <button type="button" aria-pressed={!value} onClick={() => onChange()}>全部</button>
    {codes(labels).map(code => <button type="button" key={code} aria-pressed={value === code} onClick={() => onChange(code)}>{labels[code]}</button>)}
  </div>;
}

export function RestrictedLists({ api, identity, session }: { api: FetchM04Api; identity: DevIdentity | null; session: object }) {
  const memory = listMemory(session);
  const [tab, setTab] = useState(memory.list);
  const heading = useRef<HTMLHeadingElement>(null);
  // An audit grant opens single cases only. Unfinished checks and filings stay with the AML roles.
  const full = identity?.roles.some(role => role === "aml_officer" || role === "aml_supervisor") ?? false;
  const open = (id: string, filing: boolean) => {
    memory.opened = { id, filing };
    navigate(`/aml/cases/${id}`);
  };
  const props = { api, memory, open, toHeading: () => heading.current?.focus() };
  return <section className="m04-stack m04-lists">
    <h2 ref={heading} tabIndex={-1}>AML/CFT 受限工作區</h2>
    {full && <div className="m04-buttons" role="group" aria-label="受限工作清單">
      {codes(TABS).map(key => <button type="button" key={key} aria-pressed={tab === key} onClick={() => {
        memory.list = key;
        setTab(key);
      }}>{TABS[key]}</button>)}
    </div>}
    {tab === "checks" && full ? <CheckList {...props} /> : tab === "filings" && full ? <FilingList {...props} /> : <CaseList {...props} />}
  </section>;
}

type ListProps = { api: FetchM04Api; memory: ListMemory; open: (id: string, filing: boolean) => void; toHeading: () => void };

// Returning from a case puts the operator back on the row they opened.
// It runs with the commit: a late effect would forget the row that was opened in the meantime.
function useReturnFocus(memory: ListMemory, ready: boolean) {
  useLayoutEffect(() => {
    if (!ready || !memory.opened) return;
    const { id } = memory.opened;
    memory.opened = undefined;
    [...document.querySelectorAll<HTMLElement>("[data-case]")].find(node => node.dataset.case === id)?.focus();
  }, [memory, ready]);
}

function CaseList({ api, memory, open, toHeading }: ListProps) {
  const [query, setQuery] = useState(memory.cases);
  const [reference, setReference] = useState(query.reference ?? "");
  const change = (next: ListMemory["cases"]) => {
    memory.cases = next;
    setQuery(next);
  };
  const [state, reload] = useViewState<ViewState<Page<AmlCase>>>(
    () => api.listCases({ ...query, limit: 25 }).then((value) => ({ kind: "ready" as const, value }))
      .catch((failure: unknown) => failedState(failure)),
    { kind: "loading" }, [api, query],
  );
  useReturnFocus(memory, state.kind === "ready");
  const page = state.kind === "ready" ? state.value : null;
  const clear = () => { setReference(""); change({}); };
  return <>
    {state.kind !== "denied" && <>
      <Views label="例外類型" labels={CASE_VIEW_LABEL} value={query.view} onChange={view => change({ reference: query.reference, view })} />
      <form className="lookup" onSubmit={(event) => {
        event.preventDefault();
        toHeading();
        change({ view: query.view, reference: reference.trim() || undefined });
      }}>
        <label>案件、申請或原付款 ID<input value={reference} onChange={(event) => setReference(event.target.value)} /></label>
        <button type="submit">搜尋受限案件</button>
        <button type="button" onClick={clear}>清除搜尋</button>
      </form>
    </>}
    <AmlCaseList state={state} scope={query.view ? CASE_VIEW_LABEL[query.view] : "全部受限案件"} onSelect={id => open(id, false)}
      onReload={reload} onClear={clear} />
    {page?.next_cursor && <button onClick={() => change({
      reference: query.reference, view: query.view, cursor: page.next_cursor ?? undefined, asOf: page.as_of,
    })}>下一頁</button>}
  </>;
}

type Listed<T> = CursorList<T> & { at: string };

function ListState<T>({ state, title, scope, reload, clear }: {
  state: ViewState<Listed<T>>; title: string; scope: string; reload: () => void; clear: () => void;
}) {
  if (state.kind === "loading") return <StatePanel kind="loading" title={title} />;
  if (state.kind === "denied") return <StatePanel kind="denied" reference={state.correlationId ?? "未提供"} />;
  if (state.kind === "error") return <StatePanel kind="failed" title={`${title}載入失敗`} reference={state.problem.correlation_id} retry={reload} />;
  if (state.kind === "ready" && !state.value.items.length) return <StatePanel kind="empty" scope={scope} updated={taipeiTime(state.value.at)} clear={clear} />;
  return null;
}

function useCursorList<T>(load: () => Promise<CursorList<T>>, deps: unknown[]) {
  const [state, reload] = useViewState<ViewState<Listed<T>>>(
    () => load().then(value => ({ kind: "ready" as const, value: { ...value, at: new Date().toISOString() } }))
      .catch((failure: unknown) => failedState(failure)),
    { kind: "loading" }, deps,
  );
  return [state, reload] as const;
}

function FilingList({ api, memory, open }: ListProps) {
  const [query, setQuery] = useState(memory.filings);
  const change = (next: ListMemory["filings"]) => {
    memory.filings = next;
    setQuery(next);
  };
  const [state, reload] = useCursorList<FilingWorkItem>(() => api.listFilings({ ...query, limit: 25 }), [api, query]);
  useReturnFocus(memory, state.kind === "ready");
  const items = state.kind === "ready" ? state.value.items : [];
  return <>
    <Views label="申報階段" labels={FILING_VIEW_LABEL} value={query.view} onChange={view => change({ view })} />
    <ListState state={state} title="受限申報清單" scope={query.view ? FILING_VIEW_LABEL[query.view] : "全部受限申報"}
      reload={reload} clear={() => change({})} />
    {items.length > 0 && <section className="m04-panel" aria-label="受限申報清單">
      <p>等待外部結果的申報不算完成。法定時限與適用來源待法遵核定。</p>
      <div className="m04-table-scroll"><table>
        <thead><tr><th>案件</th><th>申報階段</th><th>稿版</th><th>案件階段</th><th>下次覆核</th></tr></thead>
        <tbody>{items.map(item => <tr key={item.case_id}>
          <td><button data-case={item.case_id} onClick={() => open(item.case_id, true)}>{item.case_id}</button></td>
          <td>{FILING_STATE_LABEL[item.state]}</td>
          <td>{item.revision ? `第 ${item.revision} 版` : "尚未建稿"}</td>
          <td>{CASE_STATE_LABEL[item.case_state]}</td>
          <td>{item.next_review_due_at ? taipeiTime(item.next_review_due_at) : "未排定"}</td>
        </tr>)}</tbody>
      </table></div>
      <button onClick={reload}>重新整理</button>
    </section>}
    {state.kind === "ready" && state.value.next_cursor && <button onClick={() => change({ view: query.view, cursor: state.value.next_cursor ?? undefined })}>下一頁</button>}
  </>;
}

function checkProgress(row: ScreeningEntry) {
  if (row.dispatch_state === "dead_letter" && row.state === "error") return "供應商中斷，檢核未完成";
  if (row.state === "error") return "供應商回報異常，檢核未完成";
  if (row.state !== "pending") return SCREENING_LABEL[row.state];
  return row.dispatch_state === "done" ? "已送出，等待供應商結果" : "檢核處理中";
}

function matchesRestart(row: AmlScreening, restart: Restart) {
  return typeof row?.id === "string" && row.application_id === restart.application
    && row.customer_id === restart.body.customer_id && row.policy_version === restart.body.screening_policy_version;
}

/** S17.1: checks without an answer, and one application's complete check history. */
function CheckList({ api, memory, toHeading }: ListProps) {
  const [query, setQuery] = useState(memory.checks);
  const [application, setApplication] = useState(query.application_id ?? "");
  const change = (next: ListMemory["checks"]) => {
    memory.checks = next;
    setQuery(next);
    setApplication(next.application_id ?? "");
  };
  const [state, reload] = useCursorList<ScreeningEntry>(() => api.listScreenings({ ...query, limit: 25 }), [api, query]);
  const [restart, setRestart] = useState(memory.restart);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState<string | null>(null);
  const live = useRef(false);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);
  const keep = (next?: Restart) => {
    memory.restart = next;
    if (live.current) setRestart(next);
  };

  // Resolves to true only when a first request was refused and nothing changed.
  async function send(request: Restart, first: boolean) {
    if (busy || (first ? memory.restart : memory.restart !== request)) return;
    // Reserve before dispatch. Leaving the page or losing the reply must not free the key.
    keep(request);
    setBusy(true);
    setMessage("");
    setError(null);
    try {
      const { value } = await api.startScreening(request.body, request.key);
      if (!matchesRestart(value, request)) throw new Error("unverified receipt");
      keep();
      if (!live.current) return;
      setMessage("已送出新檢核。原檢核紀錄保留，取得結果前仍視為未完成。");
      reload();
    } catch (failure) {
      const problem = failure instanceof M04ApiError ? failure.problem : null;
      // A refused first request changed nothing. A refused lookup proves nothing about the original.
      const refused = first && !!problem && problem.status < 500 && !problem.retryable;
      if (refused) keep();
      if (live.current && problem && problem.status < 500) setError(describe(failure));
      return refused;
    } finally {
      if (live.current) setBusy(false);
    }
  }

  const items = state.kind === "ready" ? state.value.items : [];
  return <>
    {state.kind !== "denied" && <form className="lookup" onSubmit={(event) => {
      event.preventDefault();
      toHeading();
      change({ application_id: application.trim() || undefined });
    }}>
      <label>申請 ID<input value={application} onChange={(event) => setApplication(event.target.value)} /></label>
      <button type="submit">查檢核歷程</button>
      {query.application_id && <button type="button" onClick={() => change({})}>返回未完成檢核</button>}
    </form>}
    {message && <p role="status">{message}</p>}
    <ActionError error={error} />
    {restart && !busy && <>
      <StatePanel kind="unknown" request={`申請 ${restart.application} 重新檢核`} sent={taipeiTime(restart.sent)} owner="原操作人"
        last="尚待確認" guidance="請先查檢核歷程，再核對原請求。" query={() => change({ application_id: restart.application })} />
      <div className="m04-buttons"><button onClick={() => void send(restart, false)}>核對原請求</button></div>
    </>}
    <ListState state={state} title="檢核紀錄" scope={query.application_id ? "指定申請的檢核歷程" : "未完成檢核"} reload={reload} clear={() => change({})} />
    {items.length > 0 && <section className="m04-panel m04-stack" aria-label={query.application_id ? "檢核歷程" : "未完成檢核"}>
      <p>{query.application_id ? "由新到舊。重新檢核只新增紀錄，不改原結果。" : "未完成檢核不代表無命中，關係狀態維持待處理或原限制。"}</p>
      <div className="m04-table-scroll"><table>
        <thead><tr><th>申請</th><th>結果</th><th>觸發事件</th><th>名單／政策版本</th><th>時點</th><th>操作</th></tr></thead>
        <tbody>{items.map(row => <tr key={row.id}>
          <td>{row.application_id}</td>
          <td>{checkProgress(row)}{row.dispatch_error_code && <small>{row.dispatch_error_code}</small>}</td>
          <td>{row.reason_code}</td>
          <td>{row.list_version ?? "尚無名單版本"}<small>政策 {row.policy_version}</small></td>
          <td>送出 {taipeiTime(row.created_at)}<small>{row.screened_at ? `檢核 ${taipeiTime(row.screened_at)}` : "尚無檢核時點"}</small></td>
          <td>{!query.application_id ? <button onClick={() => change({ application_id: row.application_id })}>查原檢核</button>
            : row.case_id ? <a href={`#/aml/cases/${row.case_id}`}>開啟案件</a> : "無需處理"}</td>
        </tr>)}</tbody>
      </table></div>
      {query.application_id && items.filter(row => isAllowed(row.allowed_actions, "start_aml_screening") && row.restricted_identity_asset_id)
        .map(row => <RecheckForm key={row.id} row={row} disabled={busy || !!restart} onSend={(body) => send({
          key: idempotencyKey("aml_screening"), body, application: row.application_id, sent: new Date().toISOString(),
        }, true)} />)}
      <button onClick={reload}>重新整理</button>
    </section>}
    {state.kind === "ready" && state.value.next_cursor && <button onClick={() => change({ ...query, cursor: state.value.next_cursor ?? undefined })}>下一頁</button>}
  </>;
}

function RecheckForm({ row, disabled, onSend }: { row: ScreeningEntry; disabled: boolean; onSend: (body: Record<string, unknown>) => Promise<boolean | void> }) {
  const [saved, save] = useDraft(`aml-recheck:${row.id}`);
  const { policy = "", reason = "" } = (saved ? JSON.parse(saved) : {}) as { policy?: string; reason?: string };
  const change = (next: { policy: string; reason: string }) => save(next.policy || next.reason ? JSON.stringify(next) : "");
  const missing = !policy.trim() || !reason.trim();
  return <form className="m04-stack" aria-label="重新檢核" onSubmit={(event) => {
    event.preventDefault();
    if (disabled || missing) return;
    save("");
    void onSend({
      application_id: row.application_id, customer_id: row.customer_id, kyc_submission_id: row.kyc_submission_id,
      scope: row.scope, restricted_identity_asset_id: row.restricted_identity_asset_id,
      screening_policy_version: policy.trim(), reason_code: reason.trim(),
    }).then(refused => { if (refused) save(saved); });
  }}>
    <div className="m04-decision-grid">
      <label>目前有效的政策版本（原檢核 {row.policy_version}）
        <input maxLength={80} disabled={disabled} value={policy} onChange={(event) => change({ policy: event.target.value, reason })} required /></label>
      <label>重新檢核理由<input maxLength={80} disabled={disabled} value={reason} onChange={(event) => change({ policy, reason: event.target.value })} required /></label>
    </div>
    <p>沿用原送件與身分資料。資料不足時，請先由客戶在網站補正。</p>
    <div className="m04-buttons"><button type="submit" disabled={disabled || missing}>重新檢核</button></div>
  </form>;
}
