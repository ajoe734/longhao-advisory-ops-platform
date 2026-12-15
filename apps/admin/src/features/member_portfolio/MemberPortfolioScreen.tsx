import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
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

// `onLoaded`, when given, runs for every successful read (not just the first)
// -- callers use it to feed this read's own version into the shared,
// contract-keyed "observed version" floor (see ContractSession.recordVersion
// below), so a DIFFERENT, later read that regresses behind it -- even one
// that looks fresh enough by any other measure -- can be told apart from one
// that is genuinely caught up.
function useMemberResource<T>(load: () => Promise<T>, onLoaded?: (data: T) => void) {
  const [view, setView] = useState<View<T>>({ kind: "loading" });
  const [reload, setReload] = useState(0);
  useEffect(() => {
    let active = true;
    setView({ kind: "loading" });
    load().then(
      (data) => { if (active) { setView({ kind: "ready", data }); onLoaded?.(data); } },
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

const UNKNOWN_RESULT_TEXT = "尚無法確認儲存結果。可重送原請求查明結果；重讀資料僅更新顯示，絕不會自行解除待查。";

type Mutation = { path: string; body: object; version: number; key: string };
type Outcome =
  | { kind: "ok"; version: number }
  | { kind: "conflict"; status: number; message: string }
  // `readDenied` is true only for the ambiguous-404 case below (a
  // non-withdrawal MEMBER_WORKSPACE_NOT_FOUND): whether THIS command itself
  // ever applied stays unknown, but the read-permission gate having just
  // rejected a read IS definitive, and callers that hold stale "ready" data
  // for this contract may act on that much immediately. Every other
  // "unknown" cause (timeout, 429, 408, a dropped response) carries no such
  // information and must always carry `readDenied: false`.
  | { kind: "unknown"; readDenied: boolean };

// A command's own definitive rejection (never applied) can be told apart from a
// lost/ambiguous outcome; 429 (throttled) and 408 (transport timeout) may each
// have been applied before or after the ambiguous signal reached the client,
// so -- like a network failure -- neither may ever be treated as proof the
// command did not take effect.
//
// There is deliberately no GET-based inference of "did this command's effect
// land" anywhere in this module. The workspace's aggregate version, and even
// a sub-resource's own version/count, are shared with unrelated concurrent
// commands (another session's grant, bind, or report) and can advance, or
// produce a value identical to what THIS command submitted, with no relation
// to this command at all -- there is no reread, however many sub-resource
// fields it compares, that can tell those apart from this command's own
// effect. Only resending the *exact* same request (same contract/path,
// If-Match version, Idempotency-Key and body) and reading its receipt is
// authoritative: the command bus either replays this exact command's own
// past success (whatever version it actually settled at), rejects it with a
// definitive conflict, or -- if it never reached the server at all -- applies
// it for real, for the first time, right now. A plain reread must only ever
// refresh what is shown; it must never resolve a pending command.
async function send(api: MemberPortfolioApi, contract: string, command: Mutation): Promise<Outcome> {
  try {
    const receipt = await api.mutate(contract, command.path, command.version, command.key, command.body);
    return { kind: "ok", version: receipt.version };
  } catch (error) {
    // For every command EXCEPT a withdrawal, the backend checks read/visibility
    // (entitlement effective, profile linked, etc.) BEFORE ever consulting the
    // command bus for a possible idempotent replay -- so MEMBER_WORKSPACE_NOT_FOUND
    // here says only "this read-permission gate rejected the request", never
    // "the command bus rejected (or even saw) this command". If entitlement was
    // suspended AFTER this exact command already succeeded, resending it hits
    // this same gate and 404s without the bus ever being asked whether it has a
    // receipt to replay -- which cannot be told apart from a command that never
    // took effect at all. (A withdrawal bypasses this gate -- member ownership,
    // not entitlement, is all it depends on -- so its own 404 remains definitive.)
    const ambiguousNotFound = error instanceof MemberWorkspaceError
      && error.status === 404 && error.code === "MEMBER_WORKSPACE_NOT_FOUND" && !isWithdrawal(command);
    if (
      error instanceof MemberWorkspaceError && error.status < 500 && error.status !== 429 && error.status !== 408
      && !ambiguousNotFound
    ) {
      return {
        kind: "conflict", status: error.status,
        message: error.status === 412 ? "工作區已更新。請確認最新版本後再送出。" : ERROR_TEXT[error.code] ?? "無法儲存，請核對輸入與使用身分。",
      };
    }
    return { kind: "unknown", readDenied: ambiguousNotFound };
  }
}

// A withdrawal is specifically an /authorization command that sets scopes to
// empty -- never any other command kind, and never an /authorization command
// that grants or changes (non-empty) scopes.
function isWithdrawal(command: Mutation): boolean {
  const scopes = (command.body as { scopes?: Purpose[] }).scopes;
  return command.path === "/authorization" && Array.isArray(scopes) && scopes.length === 0;
}

// A withdrawal and every OTHER command kind (grant, source bind, adoption
// report) for the SAME contract are independent actions: the backend command
// bus already treats them as unrelated commands (a withdrawal's own CAS only
// ever competes with another command's version, never with "being the same
// kind"), and the self-service withdrawal entry must be able to act on a
// contract's authorization regardless of whatever unrelated, unresolved
// command WorkspaceDetail happens to be sitting on for that same contract --
// see `isWithdrawal`'s own doc comment on why a withdrawal bypasses the
// read-permission gate non-withdrawal commands depend on. Pending/busy/
// settlement are therefore tracked per (contract, slot) pair, never per
// contract alone, so the two commands can never overwrite, misdirect, or
// block each other, and each stays independently resendable by its own key
// even while both are simultaneously unresolved for the same contract.
type Slot = "withdrawal" | "action";
const SLOT_SEPARATOR = "::";

function slotOf(command: Mutation): Slot {
  return isWithdrawal(command) ? "withdrawal" : "action";
}

function slotKey(contractId: string, slot: Slot): string {
  return `${contractId}${SLOT_SEPARATOR}${slot}`;
}

function contractOfSlotKey(key: string): string {
  return key.slice(0, key.indexOf(SLOT_SEPARATOR));
}

// Narrows a slot-keyed registry down to one slot, re-keyed back to the plain
// contract id -- used wherever a consumer (WithdrawalPanel) only ever cares
// about ONE slot across every contract, not the contract it happens to be
// mounted for.
function narrowToSlot<T>(bySlot: Record<string, T>, slot: Slot): Record<string, T> {
  const result: Record<string, T> = {};
  for (const [key, value] of Object.entries(bySlot)) {
    if (key.endsWith(SLOT_SEPARATOR + slot)) result[contractOfSlotKey(key)] = value;
  }
  return result;
}

// A command's definitive settlement (never "unknown" -- that is `pending`'s
// job): the exact command submitted, together with its own receipt or
// rejection. Kept in the SAME shared, contract-keyed registry as
// pending/stale/busy, for the same reason: whichever entry point originated
// the command (WorkspaceDetail, WithdrawalPanel, or the orphaned-command
// entry) may be unmounted entirely by the time the response actually
// arrives -- a settlement reply reaching a since-unmounted component's own
// local state would be silently lost; only a shared, subscribed store
// notifies whichever entry point is CURRENTLY mounted when it settles.
type Settlement = { command: Mutation; outcome: Extract<Outcome, { kind: "ok" } | { kind: "conflict" }> };

function isLocked(stale: number | undefined, observed: number | undefined, version: number) {
  return version <= (stale ?? -1) || version < (observed ?? 0);
}

type Verification = { attemptedFloor: number; current?: Pick<Workspace, "version" | "authorization"> };
type SessionState = {
  pendingBySlot: Record<string, Mutation>;
  busyBySlot: Record<string, boolean>;
  settlementBySlot: Record<string, Settlement>;
  staleByContract: Record<string, number>;
  observedByContract: Record<string, number>;
  verificationByContract: Record<string, Verification>;
  deniedByContract: Record<string, boolean>;
  denialRevision: Record<string, number>;
  listRevision: number;
};

function requiredVersion(state: SessionState, id: string) {
  return Math.max((state.staleByContract[id] ?? -1) + 1, state.observedByContract[id] ?? 0);
}

// A fetcher belongs to one login. Publish each transition as a single snapshot
// so a remount never sees an unlocked slot before its receipt or version floor.
class ContractSession {
  private state: SessionState = {
    pendingBySlot: {}, busyBySlot: {}, settlementBySlot: {}, staleByContract: {},
    observedByContract: {}, verificationByContract: {}, deniedByContract: {},
    denialRevision: {}, listRevision: 0,
  };
  private listeners = new Set<() => void>();
  private generations: Record<string, number> = {};

  snapshot = () => this.state;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private patch(change: Partial<SessionState>) {
    this.state = { ...this.state, ...change };
    this.listeners.forEach(listener => listener());
  }

  recordVersion(id: string, version: number) {
    const observed = this.state.observedByContract;
    if (version > (observed[id] ?? 0)) this.patch({ observedByContract: { ...observed, [id]: version } });
  }

  private deny(id: string, invalidateDetail: boolean) {
    this.generations[id] = (this.generations[id] ?? 0) + 1;
    const { verificationByContract, deniedByContract, denialRevision } = this.state;
    const verification = { ...verificationByContract };
    delete verification[id];
    this.patch({
      deniedByContract: { ...deniedByContract, [id]: true },
      verificationByContract: verification,
      denialRevision: invalidateDetail ? { ...denialRevision, [id]: (denialRevision[id] ?? 0) + 1 } : denialRevision,
    });
  }

  async run(api: MemberPortfolioApi, id: string, command: Mutation) {
    const key = slotKey(id, slotOf(command));
    const previous = this.state;
    if (previous.busyBySlot[key] || (previous.pendingBySlot[key] && previous.pendingBySlot[key] !== command)) return;
    const settlements = { ...previous.settlementBySlot };
    delete settlements[key];
    this.patch({
      busyBySlot: { ...previous.busyBySlot, [key]: true },
      pendingBySlot: { ...previous.pendingBySlot, [key]: command },
      settlementBySlot: settlements,
    });
    const outcome = await send(api, id, command);
    const state = this.state;
    const busyBySlot = { ...state.busyBySlot };
    delete busyBySlot[key];
    if (outcome.kind === "unknown") {
      if (outcome.readDenied) this.deny(id, true);
      this.patch({ busyBySlot });
      return outcome;
    }
    const pendingBySlot = { ...state.pendingBySlot };
    delete pendingBySlot[key];
    const stale = outcome.kind === "ok" || outcome.status === 412;
    this.patch({
      busyBySlot, pendingBySlot,
      settlementBySlot: { ...state.settlementBySlot, [key]: { command, outcome } },
      staleByContract: stale ? { ...state.staleByContract, [id]: Math.max(state.staleByContract[id] ?? -1, command.version) } : state.staleByContract,
      observedByContract: outcome.kind === "ok"
        ? { ...state.observedByContract, [id]: Math.max(state.observedByContract[id] ?? 0, outcome.version) }
        : state.observedByContract,
      listRevision: state.listRevision + 1,
    });
    return outcome;
  }

  // Explicit detail reads can repair an automatic check that failed at the
  // same floor. Only auto checks are suppressed after an attempt.
  async read(api: MemberPortfolioApi, id: string, autoFloor?: number) {
    const generation = (this.generations[id] ?? 0) + 1;
    this.generations[id] = generation;
    try {
      const data = await api.get(id);
      if (generation === this.generations[id]) {
        this.recordVersion(id, data.version);
        if (data.version >= requiredVersion(this.state, id)) {
          const current = { version: data.version, authorization: data.authorization };
          this.patch({
            deniedByContract: { ...this.state.deniedByContract, [id]: false },
            verificationByContract: { ...this.state.verificationByContract, [id]: { attemptedFloor: data.version, current } },
          });
        } else if (autoFloor !== undefined) this.noteAttempt(id, autoFloor);
      }
      return data;
    } catch (error) {
      if (generation === this.generations[id]) {
        if (error instanceof MemberWorkspaceError && [403, 404].includes(error.status)) this.deny(id, false);
        else if (autoFloor !== undefined) this.noteAttempt(id, autoFloor);
      }
      throw error;
    }
  }

  private noteAttempt(id: string, attemptedFloor: number) {
    const checks = this.state.verificationByContract;
    this.patch({ verificationByContract: { ...checks, [id]: { ...checks[id], attemptedFloor } } });
  }
}

const sessionByFetcher = new WeakMap<typeof fetch, ContractSession>();

function sessionFor(fetcher: typeof fetch): ContractSession {
  let session = sessionByFetcher.get(fetcher);
  if (!session) {
    session = new ContractSession();
    sessionByFetcher.set(fetcher, session);
  }
  return session;
}

export function MemberPortfolioScreen({ fetcher, showWithdrawal }: { fetcher: typeof fetch; showWithdrawal: boolean }) {
  const api = useMemo(() => new MemberPortfolioApi(fetcher), [fetcher]);
  const [contract, setContract] = useState<string | null>(null);
  const [cursor, setCursor] = useState<string>();
  const focusedContract = useRef<string | null>(null);
  const table = useRef<HTMLTableElement>(null);

  // Keyed by contract_id so an unresolved command, or a known-rejected version
  // floor, survives navigating away and back -- WorkspaceDetail and
  // WithdrawalPanel both unmount on in-screen navigation, and the whole screen
  // unmounts on in-app navigation -- and is shared by both entry points, since
  // they can both mutate the very same authorization for the same contract.
  const session = useMemo(() => sessionFor(fetcher), [fetcher]);
  const state = useSyncExternalStore(session.subscribe, session.snapshot);
  const { settlementBySlot, listRevision, denialRevision } = state;
  const read = useMemo(() => () => api.list(cursor), [api, cursor]);
  const [page, refreshPage] = useMemberResource(read, (data) => {
    data.items.forEach(item => session.recordVersion(item.contract_id, item.version));
  });
  const seenRevision = useRef(listRevision);
  useEffect(() => {
    if (seenRevision.current === listRevision) return;
    seenRevision.current = listRevision;
    if (!contract) refreshPage();
  }, [listRevision, contract, refreshPage]);

  const startedChecks = useRef<Record<string, number>>({});
  useEffect(() => {
    if (!showWithdrawal || contract || page.kind !== "ready") return;
    for (const row of page.data.items) {
      const id = row.contract_id;
      const settlement = settlementBySlot[slotKey(id, "withdrawal")];
      if (settlement?.outcome.kind !== "ok" || state.deniedByContract[id]) continue;
      const floor = requiredVersion(state, id);
      if ((state.verificationByContract[id]?.attemptedFloor ?? -1) >= floor) continue;
      if (startedChecks.current[id] === floor) continue;
      startedChecks.current[id] = floor;
      void session.read(api, id, floor).catch(() => { /* The session records failed attempts. */ });
    }
  }, [api, showWithdrawal, contract, page, session, settlementBySlot, state.observedByContract, state.staleByContract]);

  useEffect(() => {
    if (!contract && page.kind === "ready" && focusedContract.current) {
      const button = Array.from(table.current?.querySelectorAll("button") ?? [])
        .find((candidate) => candidate.dataset.contract === focusedContract.current);
      button?.focus();
    }
  }, [contract, page]);

  // WithdrawalPanel only ever acts on the withdrawal slot, across every
  // contract it lists -- narrow the slot-keyed registries down once here
  // rather than have it reason about slot keys itself.
  return <section className="member-workspace" id="ux4-12" aria-labelledby="member-workspace-heading">
    <h1 id="member-workspace-heading">會員專屬 Portfolio</h1>
    {contract
      ? <WorkspaceDetail key={contract + ":" + (denialRevision[contract] ?? 0)}
          api={api} contract={contract} session={session} state={state}
          onBack={() => { setContract(null); refreshPage(); }} />
      : <>
        <CommandResults api={api} session={session} state={state} />
        {showWithdrawal && <WithdrawalPanel api={api} session={session} state={state} />}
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

// A dedicated entry for a command whose contract has no row left in any
// list. Its own result (a definitive receipt or conflict) is reported via
// `onResolved` instead of being discarded -- the parent keeps it visible
// (see `orphanResults` above) even after this component's own `<li>`
// disappears the moment `pending` clears. This never preloads the workspace
// detail itself (which may now be inaccessible); it only ever resends the
// exact stored command.
type SessionProps = { api: MemberPortfolioApi; session: ContractSession; state: SessionState };

function WithdrawalPanel({ api, session, state }: SessionProps) {
  const { staleByContract, observedByContract, listRevision } = state;
  const pendingByContract = narrowToSlot(state.pendingBySlot, "withdrawal");
  const busyByContract = narrowToSlot(state.busyBySlot, "withdrawal");
  type Selected = { row: WithdrawableAuthorization; key: string; policy: Pick<WithdrawalPage, "policy_version" | "policy_sha256"> };
  const [cursor, setCursor] = useState<string>();
  const [selected, setSelected] = useState<Selected>();
  const load = useMemo(() => () => api.listWithdrawable(cursor), [api, cursor, listRevision]);
  const [view, refresh] = useMemberResource(load, (data) => {
    data.items.forEach((row) => session.recordVersion(row.contract_id, row.version));
  });

  // A `selected` confirmation targets one exact (version, key) pair, chosen
  // when "撤回這筆授權" was first clicked. Once the SHARED registry learns --
  // through ANY entry point, including the orphaned-command section above --
  // that this exact version is no longer safe (a 412, or a newer version
  // observed anywhere), that stale selection must stop being offered; it
  // would otherwise still render below (a leftover local state nothing else
  // clears) and let "確認撤回資料授權" resubmit the identical, already-dead
  // request a second time. A still-pending command for the very same
  // contract is handled the same way, since resolving it is more urgent than
  // honouring a stale local selection.
  useEffect(() => {
    if (!selected) return;
    const contractId = selected.row.contract_id;
    const stillMatchesSelection = pendingByContract[contractId]?.key === selected.key;
    const nowLocked = isLocked(staleByContract[contractId], observedByContract[contractId], selected.row.version);
    if ((pendingByContract[contractId] && !stillMatchesSelection) || nowLocked) setSelected(undefined);
  }, [selected, pendingByContract, staleByContract, observedByContract]);

  function withdrawCommand(row: WithdrawableAuthorization, key: string, policy: Pick<WithdrawalPage, "policy_version" | "policy_sha256">): Mutation {
    return {
      path: "/authorization", version: row.version, key,
      body: { scopes: [], policy_version: policy.policy_version, policy_sha256: policy.policy_sha256 },
    };
  }

  async function submit(contractId: string, command: Mutation) {
    const outcome = await session.run(api, contractId, command);
    if (outcome && outcome.kind !== "unknown") setSelected(prev => prev?.key === command.key ? undefined : prev);
  }

  return <section className="member-workspace" aria-labelledby="member-withdrawal-heading">
    <h2 id="member-withdrawal-heading">撤回本人資料授權</h2>
    {view.kind === "loading" && <p role="status">載入可撤回授權…</p>}
    {view.kind === "failed" && <p role="alert">無法讀取授權。 <button onClick={refresh}>重試</button></p>}
    {view.kind === "ready" && <>
      {view.data.items.length === 0 ? <p>目前沒有可撤回的資料授權。</p> : <ul>
        {view.data.items.map((row) => {
          const pending = pendingByContract[row.contract_id];
          const busy = !!busyByContract[row.contract_id];
          const stale = staleByContract[row.contract_id];
          const observed = observedByContract[row.contract_id];
          const locked = isLocked(stale, observed, row.version);
          return <li key={row.contract_id}>
            <p>契約 {row.contract_id} · 授權第 {row.authorization_version} 版 · {
              row.scopes.map((scope) => scope === ANALYSIS ? "專屬投組分析" : "會員執行回報").join("、")
            }</p>
            {/* `selected` only still drives the confirm/cancel form while it
                remains VALID: not locked, and -- once a submission is in
                flight or unresolved -- only while that pending command is
                still exactly the one `selected` itself produced. Once a
                DIFFERENT entry point (e.g. the orphaned-command section
                above) learns, through the shared registry, that this exact
                version is now locked (rejected, or a newer one is already
                known), `selected` stops being honoured here immediately --
                not just once the effect above gets around to clearing it --
                so the very next paint never offers a resubmission of a
                request already known to be dead. */}
            {(() => {
              const activeSelection = selected?.row.contract_id === row.contract_id ? selected : undefined;
              const showSelected = !!activeSelection && (!pending || pending.key === activeSelection.key) && !locked;
              if (busy) return <p role="status">送出中，請稍候…</p>;
              if (showSelected && activeSelection) return <div className="member-actions">
                {/* `pending` here (when present) is, by `showSelected`'s own
                    condition above, this exact selection's own command --
                    i.e. its previous submission came back unknown. Driven
                    directly off the shared, reactive registry (never a local
                    copy), this disappears the instant ANY entry point learns
                    a definitive result for it, instead of lingering stale. */}
                {pending && <p role="alert">尚無法確認撤回結果，可重送原請求。</p>}
                <button onClick={() => void submit(row.contract_id, pending ?? withdrawCommand(activeSelection.row, activeSelection.key, activeSelection.policy))}>確認撤回資料授權</button>
                <button onClick={() => setSelected(undefined)}>取消</button>
              </div>;
              // `pending` here is always a withdrawal command -- this panel is
              // only ever given the withdrawal slot (see the comment above
              // `WithdrawalPanel`). An unresolved, non-withdrawal command for
              // the same contract (left behind by WorkspaceDetail) lives in a
              // completely separate slot and is simply invisible here; it
              // neither blocks nor is ever offered under this label.
              if (pending) return <div className="member-actions">
                <p role="alert">尚無法確認撤回結果，可重送原請求。</p>
                <button onClick={() => void submit(row.contract_id, pending)}>確認撤回資料授權</button>
              </div>;
              if (locked) return <div className="member-actions">
                <button disabled>撤回這筆授權</button>
                <button onClick={refresh}>重新讀取</button>
              </div>;
              return <div className="member-actions">
                <button disabled={!!selected} onClick={() => setSelected({
                  row, key: idempotencyKey("member_authorization_withdrawal"), policy: view.data,
                })}>撤回這筆授權</button>
              </div>;
            })()}
          </li>;
        })}
      </ul>}
      <div className="member-actions">
        {cursor && <button disabled={!!selected} onClick={() => setCursor(undefined)}>回授權第一頁</button>}
        {view.data.next_cursor && <button disabled={!!selected}
          onClick={() => setCursor(view.data.next_cursor ?? undefined)}>下一頁授權</button>}
      </div>
    </>}
  </section>;
}

function operation(command: Mutation) {
  if (isWithdrawal(command)) return "撤回資料授權";
  if (command.path === "/authorization") return "確認授權用途";
  return command.path === "/portfolio" ? "關聯來源" : "本人回報";
}

// A receipt proves a historical change. Only a read at the current floor
// can also tell the member whether that authorization is still withdrawn.
function withdrawalMessage(state: SessionState, contractId: string, settlement: Settlement) {
  if (settlement.outcome.kind === "conflict") {
    return { error: true, text: "無法依原版本撤回，請核對重新載入的授權。" + settlement.outcome.message };
  }
  const settledVersion = settlement.outcome.version;
  const requiredFloor = requiredVersion(state, contractId);
  const current = state.verificationByContract[contractId]?.current;
  if (!current || current.version < requiredFloor) {
    return {
      error: true,
      text: `本次撤回命令本身確實已於版本 ${settledVersion} 生效，但目前無法核對現行授權是否仍維持此結果，現況待查，請重新整理後再確認。`,
    };
  }
  const stillWithdrawn = !current.authorization || current.authorization.scopes.length === 0;
  return stillWithdrawn
    ? { error: false, text: `已撤回資料授權（本次命令已於版本 ${settledVersion} 生效）。` }
    : {
      error: true,
      text: `本次撤回命令本身確實已於版本 ${settledVersion} 生效，但契約目前已有新的授權（版本 ${current.authorization?.version ?? "未知"}）`
        + "，資料授權目前仍為有效，並非目前已撤回。請至工作區詳情頁確認現行授權。",
    };
}

function CommandResults({ api, session, state, contract, execute }: SessionProps & {
  contract?: string; execute?: (command: Mutation) => void;
}) {
  const matches = (key: string) => !contract || contractOfSlotKey(key) === contract;
  const pending = Object.entries(state.pendingBySlot).filter(([key]) => matches(key));
  const settled = Object.entries(state.settlementBySlot).filter(([key]) => matches(key));
  if (!pending.length && !settled.length) return null;
  return <section aria-labelledby="member-unresolved-heading">
    <h2 id="member-unresolved-heading">命令結果</h2>
    <ul>
      {pending.map(([key, command]) => {
        const id = contractOfSlotKey(key);
        const label = `契約 ${id} · ${operation(command)} · 版本 ${command.version}`;
        return <li key={key}>
          {state.busyBySlot[key] ? <p role="status">{label} · 送出中，請稍候…</p> : <>
            <p role="alert">{label} · {!contract && isWithdrawal(command) ? "尚無法確認撤回結果，可重送原請求。" : UNKNOWN_RESULT_TEXT}</p>
            <button aria-label={`重送原請求 · ${label}`} onClick={() => execute ? execute(command) : void session.run(api, id, command)}>重送原請求</button>
          </>}
        </li>;
      })}
      {settled.map(([key, settlement]) => {
        const id = contractOfSlotKey(key);
        const { command, outcome } = settlement;
        const message = !contract && isWithdrawal(command)
          ? withdrawalMessage(state, id, settlement)
          : outcome.kind === "ok"
            ? { error: false, text: `已儲存。本次命令本身已於版本 ${outcome.version} 生效。` }
            : { error: true, text: outcome.message };
        return <li key={key}>
          <p role={message.error ? "alert" : "status"}>
            契約 {id} · {operation(command)} · 原版本 {command.version} · {message.text}
          </p>
        </li>;
      })}
    </ul>
  </section>;
}

function WorkspaceDetail({ api, session, state, contract, onBack }: SessionProps & {
  contract: string; onBack: () => void;
}) {
  const read = useMemo(() => () => session.read(api, contract), [api, contract, session]);
  const [view, refresh] = useMemberResource(read);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  const keys = [slotKey(contract, "action"), slotKey(contract, "withdrawal")];
  const busy = keys.some(key => state.busyBySlot[key]);
  const pending = keys.some(key => state.pendingBySlot[key]);
  const locked = view.kind === "ready" && view.data.version < requiredVersion(state, contract);
  const execute = async (command: Mutation) => {
    const outcome = await session.run(api, contract, command);
    if (outcome?.kind === "ok" || (outcome?.kind === "conflict" && [412, 403, 404].includes(outcome.status))) refresh();
  };

  return <div className="member-workspace">
    <button onClick={onBack} className="member-back" disabled={busy}>返回契約清單</button>
    <h2 tabIndex={-1} ref={heading}>契約 {contract}</h2>
    <CommandResults api={api} session={session} state={state} contract={contract} execute={execute} />
    {pending && <button onClick={refresh}>重讀資料</button>}
    {locked && <p role="alert">工作區已更新。請重新讀取最新版本後再送出。 <button onClick={refresh}>重新讀取最新版本</button></p>}
    {view.kind === "loading" && <p role="status">載入工作區…</p>}
    {view.kind === "failed" && <p role="alert">{loadError(view.error)} <button onClick={refresh}>重試</button></p>}
    {view.kind === "ready" && <WorkspaceContent
      key={view.data.version}
      data={view.data}
      disabled={pending || locked}
      submit={(path, body) => void execute({
        path, body, version: view.data.version, key: idempotencyKey("member_workspace"),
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
