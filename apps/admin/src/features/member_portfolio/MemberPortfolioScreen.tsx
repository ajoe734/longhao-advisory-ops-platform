import { useEffect, useMemo, useRef, useState } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { MemberPortfolioApi, MemberWorkspaceError } from "./api";
import type { AdoptionStatus, DecisionReference, Purpose, WithdrawableAuthorization, WithdrawalPage, Workspace, WorkspaceState, WorkspaceSummary } from "./types";
import "./styles.css";

const ANALYSIS: Purpose = "member_portfolio_analysis";
const REPORTING: Purpose = "member_execution_reporting";

const STATE: Record<WorkspaceState, string> = {
  service_inactive: "親帶權益未生效或已停止",
  authorization_required: "待會員確認資料用途",
  source_required: "待主管關聯來源與 Agent",
  source_stale: "來源已到期，待更新",
  active: "專屬投組可使用",
};

const ADOPTION = { unknown: "尚無採納回報", adopted: "已採納", not_adopted: "未採納" };
const EXECUTION = { unknown: "執行狀態未知", member_reported: "會員已回報執行" };

const ERROR_TEXT: Record<string, string> = {
  MEMBER_POLICY_STALE: "授權條款已變更，請重讀後確認。",
  MEMBER_SERVICE_INACTIVE: "親帶服務目前未生效，或有效權益已終止。",
  MEMBER_AUTHORIZATION_REQUIRED: "需要會員授權目前的 Profile 版本。",
  MEMBER_ADVISOR_NOT_AUTHORIZED: "指定人員沒有親帶顧問權限。",
  MEMBER_SOURCE_NOT_FOUND: "找不到屬於本會員的已驗證資料來源。",
  MEMBER_SOURCE_STALE_OR_UNVERIFIED: "來源、Profile 版本或資料時點需要重新確認。",
  MEMBER_SOURCE_OUT_OF_ORDER: "新來源早於已關聯的資料時點，請確認最新資料。",
  MEMBER_REPORTING_NOT_AUTHORIZED: "目前沒有有效的回報授權。",
  MEMBER_EXECUTION_TIME_INVALID: "執行時間需在專屬決策發布後，且早於目前時間。",
};

type View<T> = { kind: "loading" } | { kind: "ready"; data: T } | { kind: "failed"; error: unknown };

function useMemberResource<T>(load: () => Promise<T>) {
  const [view, setView] = useState<View<T>>({ kind: "loading" });
  const [reload, setReload] = useState(0);
  useEffect(() => {
    let active = true;
    setView({ kind: "loading" });
    load().then(
      (data) => { if (active) setView({ kind: "ready", data }); },
      (error: unknown) => { if (active) setView({ kind: "failed", error }); },
    );
    return () => { active = false; };
  }, [load, reload]);
  return [view, () => setReload((value) => value + 1)] as const;
}

function loadError(error: unknown) {
  if (error instanceof MemberWorkspaceError && (error.status === 403 || error.status === 404)) {
    return "無法檢視此工作區。請確認使用身分及契約。";
  }
  return "讀取失敗，請重試。";
}

const UNKNOWN_RESULT_TEXT = "尚無法確認儲存結果。可重送原請求查明結果；重讀資料僅更新顯示，讀取失敗或版本未變時不會解除待查。";

// `baseline` is the sub-resource's own identifying count/version as of the
// moment this command was submitted -- e.g. authorization.version, or how
// many source-binding / adoption-report entries already existed. It is what
// lets effectVisible tell "this command's own new record landed" apart from
// "the value already looked like that before I even sent anything".
type Mutation = { path: string; body: object; version: number; key: string; baseline: number };
type Outcome =
  | { kind: "ok" }
  | { kind: "conflict"; status: number; message: string }
  | { kind: "unknown" };

// A command's own definitive rejection (never applied) can be told apart from a
// lost/ambiguous outcome; 429 is a transport-level throttle that may have been
// applied before or after the throttle decision, so -- like a network failure --
// it must never be treated as proof the command did not take effect.
async function send(api: MemberPortfolioApi, contract: string, command: Mutation): Promise<Outcome> {
  try {
    await api.mutate(contract, command.path, command.version, command.key, command.body);
    return { kind: "ok" };
  } catch (error) {
    if (error instanceof MemberWorkspaceError && error.status < 500 && error.status !== 429) {
      return {
        kind: "conflict", status: error.status,
        message: error.status === 412 ? "工作區已更新。請確認最新版本後再送出。" : ERROR_TEXT[error.code] ?? "無法儲存，請核對輸入與使用身分。",
      };
    }
    return { kind: "unknown" };
  }
}

function sameScopes(a: Purpose[], b: Purpose[]): boolean {
  const left = [...a].sort();
  const right = [...b].sort();
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

// Computed at submission time, from the data then on screen -- the baseline a
// later reread must be shown to have moved past before THIS command's own
// effect can be believed visible (see effectVisible below).
function baselineFor(path: string, data: Workspace): number {
  if (path === "/authorization") return data.authorization?.version ?? 0;
  if (path === "/portfolio") return data.source_history.length;
  const decision = /^\/decisions\/([^/]+)\/adoption-reports$/.exec(path);
  if (decision) {
    const decisionId = decodeURIComponent(decision[1]!);
    return data.adoption_reports.filter((row) => row.decision_id === decisionId).length;
  }
  return 0;
}

// A withdrawal is specifically an /authorization command that sets scopes to
// empty -- never any other command kind, and never an /authorization command
// that grants or changes (non-empty) scopes.
function isWithdrawal(command: Mutation): boolean {
  const scopes = (command.body as { scopes?: Purpose[] }).scopes;
  return command.path === "/authorization" && Array.isArray(scopes) && scopes.length === 0;
}

// The workspace's aggregate version is shared across three unrelated command
// types (authorization, source binding, adoption reporting), so a newer
// aggregate version alone never proves THIS pending command's effect -- an
// unrelated command can just as easily have produced it, and the sub-resource
// can already have held the submitted values before this command was ever
// sent (nothing to do with it). Only a NEW sub-resource record (version/count
// past this command's own baseline) that also matches the submitted body
// counts as a verified result of this specific command.
function effectVisible(command: Mutation, data: Workspace): boolean {
  if (data.version <= command.version) return false;
  if (command.path === "/authorization") {
    const scopes = (command.body as { scopes?: Purpose[] }).scopes ?? [];
    return !!data.authorization && data.authorization.version > command.baseline && sameScopes(scopes, data.authorization.scopes);
  }
  if (command.path === "/portfolio") {
    const body = command.body as { source_snapshot_id: string; advisor_id: string };
    return data.source_history.length > command.baseline
      && data.portfolio?.source_snapshot_id === body.source_snapshot_id && data.portfolio?.advisor_id === body.advisor_id;
  }
  const decision = /^\/decisions\/([^/]+)\/adoption-reports$/.exec(command.path);
  if (decision) {
    const decisionId = decodeURIComponent(decision[1]!);
    const body = command.body as { adoption: AdoptionStatus; executed_at: string | null };
    const forDecision = data.adoption_reports.filter((row) => row.decision_id === decisionId);
    if (forDecision.length <= command.baseline) return false;
    const latest = forDecision[forDecision.length - 1]!;
    return latest.adoption === body.adoption && !!latest.execution_evidence === !!body.executed_at;
  }
  return false;
}

// Once a command has been definitively rejected (412) for a contract, the
// version it was rejected at never again counts as safe to edit from -- not
// just immediately after, but for as long as this screen holds state for the
// contract. `floor` only ever ratchets up (on a new rejection); it is never
// cleared, so a later read that regresses back to or below it (a stale/lagged
// GET, not a real rollback -- versions never actually go backwards) is still
// caught, even across navigating away and reopening the same contract.
function isLocked(floor: number | undefined, version: number): boolean {
  return floor !== undefined && version <= floor;
}

export function MemberPortfolioScreen({ fetcher, showWithdrawal }: { fetcher: typeof fetch; showWithdrawal: boolean }) {
  const api = useMemo(() => new MemberPortfolioApi(fetcher), [fetcher]);
  const [contract, setContract] = useState<string | null>(null);
  const [cursor, setCursor] = useState<string>();
  const read = useMemo(() => () => api.list(cursor), [api, cursor]);
  const [page, refreshPage] = useMemberResource(read);
  const focusedContract = useRef<string | null>(null);
  const table = useRef<HTMLTableElement>(null);

  // Keyed by contract_id so an unresolved command survives navigating away and
  // back -- WorkspaceDetail and WithdrawalPanel both unmount on navigation -- and
  // is shared by both entry points, since they can both mutate the very same
  // authorization for the same contract. Reset on identity switch (a new fetcher).
  const [pendingByContract, setPendingByContract] = useState<Record<string, Mutation>>({});
  const [staleByContract, setStaleByContract] = useState<Record<string, number>>({});
  useEffect(() => { setPendingByContract({}); setStaleByContract({}); }, [api]);
  const setPending = (contractId: string, command: Mutation | undefined) =>
    setPendingByContract((prev) => {
      const next = { ...prev };
      if (command) next[contractId] = command; else delete next[contractId];
      return next;
    });
  const setStale = (contractId: string, version: number | undefined) =>
    setStaleByContract((prev) => {
      const next = { ...prev };
      if (version !== undefined) next[contractId] = version; else delete next[contractId];
      return next;
    });

  useEffect(() => {
    if (!contract && page.kind === "ready" && focusedContract.current) {
      const button = Array.from(table.current?.querySelectorAll("button") ?? [])
        .find((candidate) => candidate.dataset.contract === focusedContract.current);
      button?.focus();
    }
  }, [contract, page]);

  return <section className="member-workspace" id="ux4-12" aria-labelledby="member-workspace-heading">
    <h1 id="member-workspace-heading">會員專屬 Portfolio</h1>
    {contract
      ? <WorkspaceDetail key={contract} api={api} contract={contract} onBack={() => { setContract(null); refreshPage(); }}
          pending={pendingByContract[contract]} stale={staleByContract[contract]}
          setPending={(command) => setPending(contract, command)} setStale={(version) => setStale(contract, version)} />
      : <>
        {showWithdrawal && <WithdrawalPanel api={api} onWithdrawn={refreshPage}
          pendingByContract={pendingByContract} staleByContract={staleByContract} setPending={setPending} setStale={setStale}
          onOpenContract={(id) => { focusedContract.current = id; setContract(id); }} />}
        {page.kind === "loading" && <p role="status">載入親帶契約…</p>}
        {page.kind === "failed" && <p role="alert">{loadError(page.error)} <button onClick={refreshPage}>重試</button></p>}
        {page.kind === "ready" && <>
          {page.data.items.length === 0 ? <p>目前沒有可檢視的親帶契約。</p> : <div className="member-table">
            <table ref={table}>
              <thead><tr><th scope="col">親帶契約</th><th scope="col">工作區狀態</th></tr></thead>
              <tbody>{page.data.items.map((row: WorkspaceSummary) => <tr key={row.contract_id}>
                <td><button data-contract={row.contract_id} onClick={() => {
                  focusedContract.current = row.contract_id; setContract(row.contract_id);
                }}>{row.contract_id}</button></td>
                <td>{STATE[row.status]}</td>
              </tr>)}</tbody>
            </table>
          </div>}
          <div className="member-actions">
            {cursor && <button onClick={() => setCursor(undefined)}>回第一頁</button>}
            {page.data.next_cursor && <button onClick={() => setCursor(page.data.next_cursor ?? undefined)}>下一頁</button>}
          </div>
        </>}
      </>}
  </section>;
}

function WithdrawalPanel({ api, onWithdrawn, pendingByContract, staleByContract, setPending, setStale, onOpenContract }: {
  api: MemberPortfolioApi; onWithdrawn: () => void;
  pendingByContract: Record<string, Mutation>; staleByContract: Record<string, number>;
  setPending: (contractId: string, command: Mutation | undefined) => void;
  setStale: (contractId: string, version: number | undefined) => void;
  onOpenContract: (contractId: string) => void;
}) {
  type Selected = { row: WithdrawableAuthorization; key: string; policy: Pick<WithdrawalPage, "policy_version" | "policy_sha256"> };
  const [cursor, setCursor] = useState<string>();
  const [selected, setSelected] = useState<Selected>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ error: boolean; text: string }>();
  const load = useMemo(() => () => api.listWithdrawable(cursor), [api, cursor]);
  const [view, refresh] = useMemberResource(load);

  function withdrawCommand(row: WithdrawableAuthorization, key: string, policy: Pick<WithdrawalPage, "policy_version" | "policy_sha256">): Mutation {
    return {
      path: "/authorization", version: row.version, key, baseline: row.authorization_version,
      body: { scopes: [], policy_version: policy.policy_version, policy_sha256: policy.policy_sha256 },
    };
  }

  async function submit(contractId: string, command: Mutation) {
    setBusy(true);
    setMessage(undefined);
    // Register the command as pending BEFORE sending it, not only once an
    // unknown result comes back -- WorkspaceDetail, mounted for the same
    // contract, shares this registry and must see the lock immediately, not
    // only after this request resolves, so it cannot start a second command
    // against the same contract while this one is still in flight.
    setPending(contractId, command);
    const outcome = await send(api, contractId, command);
    if (outcome.kind === "ok") {
      setPending(contractId, undefined);
      setSelected(undefined);
      setMessage({ error: false, text: "已撤回資料授權。" });
      refresh();
      onWithdrawn();
    } else if (outcome.kind === "conflict") {
      setPending(contractId, undefined);
      setSelected(undefined);
      setMessage({ error: true, text: "無法依原版本撤回，請核對重新載入的授權。" });
      if (outcome.status === 412) setStale(contractId, Math.max(staleByContract[contractId] ?? 0, command.version));
      refresh();
    } else {
      // Unknown result: keep the exact same key/version/body resendable under the
      // shared contract-keyed registry. A "取消" here only hides this local form --
      // it must never forget the pending command (that is what loses the key).
      setPending(contractId, command);
      setMessage({ error: true, text: "尚無法確認撤回結果，可重送原請求。" });
    }
    setBusy(false);
  }

  return <section className="member-workspace" aria-labelledby="member-withdrawal-heading">
    <h2 id="member-withdrawal-heading">撤回本人資料授權</h2>
    {message && <p role={message.error ? "alert" : "status"}>{message.text}</p>}
    {view.kind === "loading" && <p role="status">載入可撤回授權…</p>}
    {view.kind === "failed" && <p role="alert">無法讀取授權。 <button onClick={refresh}>重試</button></p>}
    {view.kind === "ready" && <>
      {view.data.items.length === 0 ? <p>目前沒有可撤回的資料授權。</p> : <ul>
        {view.data.items.map((row) => {
          const pending = pendingByContract[row.contract_id];
          const stale = staleByContract[row.contract_id];
          const locked = isLocked(stale, row.version);
          return <li key={row.contract_id}>
            <p>契約 {row.contract_id} · 授權第 {row.authorization_version} 版 · {
              row.scopes.map((scope) => scope === ANALYSIS ? "專屬投組分析" : "會員執行回報").join("、")
            }</p>
            {selected?.row.contract_id === row.contract_id ? <div className="member-actions">
              <button disabled={busy} onClick={() => void submit(row.contract_id, withdrawCommand(selected.row, selected.key, selected.policy))}>確認撤回資料授權</button>
              <button disabled={busy} onClick={() => setSelected(undefined)}>取消</button>
            </div> : pending ? (
              // A pending command here is not necessarily a withdrawal -- the same
              // contract-keyed registry is shared with WorkspaceDetail, which can
              // leave behind an unresolved grant, source bind, or adoption report.
              // Resending it under this panel's own "確認撤回資料授權" label and
              // declaring "已撤回資料授權" on success would misreport what the
              // command actually did; only an actual withdrawal command may be
              // offered and labelled here.
              isWithdrawal(pending) ? <div className="member-actions">
                <p role="alert">尚無法確認撤回結果，可重送原請求。</p>
                <button disabled={busy} onClick={() => void submit(row.contract_id, pending)}>確認撤回資料授權</button>
              </div> : <div className="member-actions">
                <p role="alert">此契約另有操作結果尚待查明，請至工作區詳情頁處理後再撤回。</p>
                <button disabled={busy} onClick={() => onOpenContract(row.contract_id)}>前往工作區查明</button>
              </div>
            ) : <div className="member-actions">
              <button disabled={busy || !!selected || locked} onClick={() => setSelected({
                row, key: idempotencyKey("member_authorization_withdrawal"), policy: view.data,
              })}>撤回這筆授權</button>
              {locked && <button disabled={busy} onClick={refresh}>重新讀取</button>}
            </div>}
          </li>;
        })}
      </ul>}
      <div className="member-actions">
        {cursor && <button disabled={busy || !!selected} onClick={() => setCursor(undefined)}>回授權第一頁</button>}
        {view.data.next_cursor && <button disabled={busy || !!selected}
          onClick={() => setCursor(view.data.next_cursor ?? undefined)}>下一頁授權</button>}
      </div>
    </>}
  </section>;
}

function WorkspaceDetail({ api, contract, onBack, pending, stale, setPending, setStale }: {
  api: MemberPortfolioApi; contract: string; onBack: () => void;
  pending: Mutation | undefined; stale: number | undefined;
  setPending: (command: Mutation | undefined) => void; setStale: (version: number | undefined) => void;
}) {
  const read = useMemo(() => () => api.get(contract), [api, contract]);
  const [view, refresh] = useMemberResource(read);
  const [busy, setBusy] = useState(false);
  // Reopening a contract with an already-pending command (e.g. left unresolved
  // from a previous visit, or from the withdrawal entry) must show the same
  // unresolved banner right away -- not just the bare resend/reread buttons.
  const [result, setResult] = useState<{ kind: "error" | "ok"; text: string } | undefined>(
    () => (pending ? { kind: "error", text: UNKNOWN_RESULT_TEXT } : undefined),
  );
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);

  const execute = async (command: Mutation) => {
    setBusy(true);
    setResult(undefined);
    // Register as pending BEFORE sending, not only once an unknown result comes
    // back -- the withdrawal entry shares this same contract-keyed registry and
    // must see the lock immediately, so it cannot start a second command
    // against the same contract while this one is still in flight.
    setPending(command);
    const outcome = await send(api, contract, command);
    if (outcome.kind === "ok") {
      setPending(undefined);
      setResult({ kind: "ok", text: "已儲存。" });
      refresh();
    } else if (outcome.kind === "conflict") {
      setPending(undefined);
      setResult({ kind: "error", text: outcome.message });
      if ([412, 403, 404].includes(outcome.status)) refresh();
      if (outcome.status === 412) setStale(Math.max(stale ?? 0, command.version));
    } else {
      setPending(command);
      setResult({ kind: "error", text: UNKNOWN_RESULT_TEXT });
    }
    setBusy(false);
  };

  // Only a verifiable effect of THIS pending command -- not merely a newer shared
  // aggregate version, which an unrelated command (source binding, adoption
  // report) can just as easily produce -- proves its outcome. A failed reread or
  // one that still shows the pre-command state must not clear it (a bare click on
  // "重讀資料" is not itself an authoritative result).
  useEffect(() => {
    if (pending && view.kind === "ready" && effectVisible(pending, view.data)) {
      setPending(undefined);
      setResult({ kind: "ok", text: "重讀確認已有新版本，原請求結果已反映於目前資料。" });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending, view]);

  const locked = view.kind === "ready" && isLocked(stale, view.data.version);

  return <div className="member-workspace">
    <button onClick={onBack} className="member-back" disabled={busy}>返回契約清單</button>
    <h2 tabIndex={-1} ref={heading}>契約 {contract}</h2>
    {result && <p role={result.kind === "error" ? "alert" : "status"}>{result.text}
      {!pending && locked && <> <button disabled={busy} onClick={refresh}>重新讀取最新版本</button></>}
    </p>}
    {/* A persisted lock (set by an earlier 412, possibly in a prior mount of this
        very contract) must keep showing the reread path even once `result` itself
        has reset -- e.g. right after reopening the same contract fresh. */}
    {!result && !pending && locked &&
      <p role="alert">工作區已更新。請重新讀取最新版本後再送出。 <button disabled={busy} onClick={refresh}>重新讀取最新版本</button></p>}
    {pending && <div className="member-actions">
      <button disabled={busy} onClick={() => void execute(pending)}>重送原請求</button>
      <button disabled={busy} onClick={refresh}>重讀資料</button>
    </div>}
    {view.kind === "loading" && <p role="status">載入工作區…</p>}
    {view.kind === "failed" && <p role="alert">{loadError(view.error)} <button onClick={refresh}>重試</button></p>}
    {view.kind === "ready" && <WorkspaceContent
      key={view.data.version}
      data={view.data}
      disabled={busy || !!pending || locked}
      submit={(path, body) => void execute({
        path, body, version: view.data.version, key: idempotencyKey("member_workspace"), baseline: baselineFor(path, view.data),
      })}
    />}
  </div>;
}

function WorkspaceContent({ data, disabled, submit }: {
  data: Workspace; disabled: boolean; submit: (path: string, body: object) => void;
}) {
  const [reporting, setReporting] = useState(data.authorization?.scopes.includes(REPORTING) ?? false);
  const [source, setSource] = useState("");
  const [advisor, setAdvisor] = useState(data.portfolio?.advisor_id ?? "");
  const updateAuthorization = (scopes: Purpose[]) => submit("/authorization", {
    scopes, policy_version: data.policy_version, policy_sha256: data.policy_sha256,
  });

  return <>
    <p role="status">{STATE[data.status]}・工作區版本 {data.version}</p>
    {data.entitlement_valid_until && <p>親帶權益效期 <time>{data.entitlement_valid_until}</time></p>}
    <section className="panel member-workspace">
      <h3>資料授權</h3>
      <p>{data.policy_text} 正式政策待核定（{data.policy_status}）。</p>
      <dl className="member-fields">
        <div><dt>授權用途</dt><dd>{data.authorization?.scopes.includes(ANALYSIS) ? "專屬投組分析" : "尚無有效用途授權"}
          {data.authorization?.scopes.includes(REPORTING) ? "、會員執行回報" : ""}</dd></div>
        <div><dt>政策版次</dt><dd>{data.policy_version}</dd></div>
        {data.authorization && <>
          <div><dt>授權版本</dt><dd>{data.authorization.version}</dd></div>
          <div><dt>授權 Profile 版本</dt><dd>{data.authorization.profile_version ?? "未取得"}</dd></div>
          <div><dt>最近變更</dt><dd>{data.authorization.recorded_at}</dd></div>
        </>}
      </dl>
      {data.allowed_actions.includes("set_member_portfolio_authorization") && <div className="member-workspace">
        <label><input type="checkbox" disabled={disabled} checked={reporting} onChange={(event) => setReporting(event.target.checked)} />
          同時允許本人回報採納與執行狀態</label>
        <div className="member-actions">
          {data.entitlement_id && <button disabled={disabled} onClick={() => updateAuthorization(reporting ? [ANALYSIS, REPORTING] : [ANALYSIS])}>確認授權用途</button>}
          {!!data.authorization?.scopes.length && <button disabled={disabled} onClick={() => updateAuthorization([])}>撤回資料授權</button>}
        </div>
      </div>}
      {data.authorization_history.length > 0 && <details>
        <summary>授權履歷</summary>
        <ul>{[...data.authorization_history].reverse().map((row) => <li key={row.id}>
          版本 {row.version}・{row.recorded_at}・{!row.scopes.length ? "撤回" : row.scopes.includes(REPORTING) ? "分析與回報" : "分析"}
        </li>)}</ul>
      </details>}
    </section>
    <section className="panel member-workspace">
      <h3>Agent 與資料來源</h3>
      {data.portfolio ? <dl className="member-fields">
        <div><dt>Member Portfolio reference</dt><dd>{data.portfolio.member_portfolio_ref}</dd></div>
        <div><dt>Pantheon Agent reference</dt><dd>{data.portfolio.agent_ref}</dd></div>
        <div><dt>會員持倉來源</dt><dd>{data.portfolio.source_kind === "member_self_report" ? "會員自行提供" : "會員授權來源"}・{data.portfolio.source_ref}</dd></div>
        <div><dt>投資條件引用</dt><dd>{data.portfolio.investment_condition_ref}</dd></div>
        <div><dt>資料時點</dt><dd>{data.portfolio.source_as_of}</dd></div>
        <div><dt>來源收件時間</dt><dd>{data.portfolio.source_received_at}</dd></div>
        <div><dt>關聯時間</dt><dd>{data.portfolio.bound_at}</dd></div>
        <div><dt>來源效期</dt><dd>{data.portfolio.source_valid_until}</dd></div>
      </dl> : <p>目前沒有可使用的來源與 Agent 關聯。</p>}
      {data.source_history.length > 1 && <details>
        <summary>來源關聯履歷</summary>
        <ul>{[...data.source_history].reverse().map((row) => <li key={row.bound_at}>
          {row.bound_at}・{row.source_ref}・{row.agent_ref}・Profile {row.profile_version}
        </li>)}</ul>
      </details>}
      {data.allowed_actions.includes("bind_member_portfolio_source") && <form className="lookup" onSubmit={(event) => {
        event.preventDefault();
        submit("/portfolio", { source_snapshot_id: source.trim(), advisor_id: advisor.trim() });
      }}>
        <label>已驗證來源快照 ID<input value={source} onChange={(event) => setSource(event.target.value)} required disabled={disabled} /></label>
        <label>指派顧問 ID<input value={advisor} onChange={(event) => setAdvisor(event.target.value)} required disabled={disabled} /></label>
        <button type="submit" disabled={disabled || !source.trim() || !advisor.trim()}>儲存來源與 Agent 關聯</button>
      </form>}
    </section>
    <section className="panel member-workspace">
      <h3>專屬決策與採納回報</h3>
      {!data.decisions.length && <p>目前沒有可檢視的專屬決策。</p>}
      {data.decisions.map((row) => <DecisionCard key={row.decision_id} row={row}
        canReport={!!row.publication_id && data.allowed_actions.includes("report_member_portfolio_adoption")}
        disabled={disabled}
        submit={(body) => submit(`/decisions/${encodeURIComponent(row.decision_id)}/adoption-reports`, body)} />)}
      {!!data.adoption_reports.length && <details>
        <summary>回報歷史</summary>
        <ul>{[...data.adoption_reports].reverse().map((row) => <li key={row.id}>
          {row.recorded_at}・{ADOPTION[row.adoption]}・決策 {row.decision_id}・授權版本 {row.authorization_version}
          <p>{row.research_kind === "shared" ? "共用研究" : "個別補充分析"}・報告版本 {row.report_version_id}</p>
          {row.execution_evidence
            ? <p>會員執行證據 {row.execution_evidence.id}，自行回報執行時間 {row.execution_evidence.executed_at}</p>
            : <p>執行狀態未知</p>}
        </li>)}</ul>
      </details>}
    </section>
  </>;
}

function DecisionCard({ row, canReport, disabled, submit }: {
  row: DecisionReference; canReport: boolean; disabled: boolean; submit: (body: object) => void;
}) {
  const [adoption, setAdoption] = useState<AdoptionStatus>("adopted");
  const [executedAt, setExecutedAt] = useState("");

  return <article className="member-decision">
    <h4>決策 {row.decision_id}</h4>
    <p>決策時間 {row.decided_at}</p>
    <p>{row.research_kind === "shared" ? "共用研究" : row.research_kind === "supplemental" ? "個別補充分析" : "待研究關聯"}
      {row.report_version_id && `・報告版本 ${row.report_version_id}`}</p>
    <p>{ADOPTION[row.adoption_status]}・{EXECUTION[row.execution_status]}</p>
    {canReport && <form className="lookup" onSubmit={(event) => {
      event.preventDefault();
      submit({
        adoption,
        executed_at: adoption === "adopted" && executedAt ? new Date(executedAt).toISOString() : null,
      });
    }}>
      <label>採納結果<select value={adoption} disabled={disabled} onChange={(event) => setAdoption(event.target.value as AdoptionStatus)}>
        <option value="adopted">已採納</option>
        <option value="not_adopted">未採納</option>
      </select></label>
      {adoption === "adopted" && <label>本人執行時間（本地時間，可留空）
        <input type="datetime-local" disabled={disabled} value={executedAt} onChange={(event) => setExecutedAt(event.target.value)} />
      </label>}
      <button type="submit" disabled={disabled}>送出本人回報</button>
    </form>}
  </article>;
}
