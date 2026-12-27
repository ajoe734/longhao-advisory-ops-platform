import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import { MemberPortfolioApi, MemberWorkspaceError } from "./api";
import { ExecutionOutcomesPanel, useExecutionOutcome } from "./ExecutionOutcomesPanel";
import { ReportEvidencePanel, useReportEvidence } from "./ReportEvidencePanel";
import type { AdoptionStatus, DecisionReference, Purpose, WithdrawableAuthorization, WithdrawalPage, Workspace, WorkspaceState, WorkspaceSummary } from "./types";
import "./styles.css";

const ANALYSIS: Purpose = "member_portfolio_analysis";
const REPORTING: Purpose = "member_execution_reporting";
const COMMERCIAL: Purpose = "internal_business_analysis";

const STATE: Record<WorkspaceState, string> = {
  service_inactive: "親帶權益未生效或已停止",
  authorization_required: "待會員確認資料用途",
  source_required: "待主管關聯來源與 Agent",
  mapping_pending: "映射待查（外部參照建立結果未知）",
  reference_confirmed: "外部參照已確認，待關聯來源並啟用",
  source_conflict: "來源矛盾，新建議已暫停",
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
  MEMBER_SOURCE_CONFLICT_APPROVAL_REQUIRED: "來源矛盾尚未經核定解除，需提供核定理由並綁定較新可信快照。",
  MEMBER_SOURCE_PRECEDES_REAUTHORIZATION: "撤回期間或重授權前取得之資料快照不可於重新授權後回溯使用。",
  MEMBER_REPORTING_NOT_AUTHORIZED: "目前沒有有效的回報授權。",
  MEMBER_EXECUTION_TIME_INVALID: "執行時間需在專屬決策發布後，且早於目前時間。",
  MEMBER_AGENT_REF_CONFLICT: "此專屬外部參照已歸屬其他會員，不可共用。",
  MEMBER_REFERENCE_REQUEST_PENDING: "原建立請求結果待查，請查原請求，勿重複建立。",
  MEMBER_REFERENCE_ALREADY_EXISTS: "本契約已建立專屬外部參照。",
  MEMBER_REFERENCE_OWNER_MISMATCH: "外部參照回執與本會員歸屬不符，已阻擋。",
  MEMBER_REFERENCE_PROVIDER_UNAVAILABLE: "外部參照來源暫時無法連線，請稍後查詢原請求。",
};

function latestById<T extends { id: string }>(rows?: T[]): T[] {
  const latest = new Map<string, T>();
  for (const row of rows ?? []) {
    latest.set(row.id, row);
  }
  return [...latest.values()];
}

const DELIVERY_STAGE_TEXT: Record<string, string> = {
  queued: "排隊待送出",
  accepted: "已接受（尚未送達）",
  delivered: "已送達",
  unknown: "交付結果未知（待查原交付）",
  failed: "交付失敗（待查原交付）",
  suppressed: "已停止發送",
};

type View<T> = { kind: "loading" } | { kind: "ready"; data: T } | { kind: "failed"; error: unknown };

// `onLoaded`, when given, runs for every successful read (not just the first)
// -- callers use it to feed this read's own version into the shared,
// contract-keyed "observed version" floor (see ContractSession.recordVersion
// below), so a DIFFERENT, later read that regresses behind it -- even one
// that looks fresh enough by any other measure -- can be told apart from one
// that is genuinely caught up.
function useMemberResource<T>(session: ContractSession, load: () => Promise<T>, onLoaded?: (data: T) => void) {
  const [view, setView] = useState<View<T>>({ kind: "loading" });
  const [readEpoch, setReadEpoch] = useState(session.snapshot().authEpoch);
  const [reload, setReload] = useState(0);
  useEffect(() => {
    let active = true;
    const epoch = session.snapshot().authEpoch;
    setReadEpoch(epoch);
    setView({ kind: "loading" });
    load().then(
      (data) => { if (active && epoch === session.snapshot().authEpoch) { setView({ kind: "ready", data }); onLoaded?.(data); } },
      (error: unknown) => {
        if (!active || epoch !== session.snapshot().authEpoch) return;
        if (error instanceof MemberWorkspaceError && error.status === 401) session.expireLogin();
        setView({ kind: "failed", error });
      },
    );
    return () => { active = false; };
  }, [load, reload, session]);
  const visible: View<T> = readEpoch === session.snapshot().authEpoch
    ? view : { kind: "failed", error: new MemberWorkspaceError(401, "AUTHENTICATION_REQUIRED") };
  return [visible, () => setReload((value) => value + 1)] as const;
}

function loadError(error: unknown) {
  if (error instanceof MemberWorkspaceError && [401, 403, 404].includes(error.status)) {
    return "無法檢視此工作區。請確認使用身分及契約。";
  }
  return "讀取失敗，請重試。";
}

const UNKNOWN_RESULT_TEXT = "尚無法確認儲存結果。可重送原請求查明結果；重讀資料僅更新顯示，絕不會自行解除待查。";

type Mutation = { path: string; body: object; version: number; key: string };
type Outcome =
  | { kind: "ok"; version: number }
  | { kind: "conflict"; status: number; message: string }
  // A failed access check invalidates the view without settling the command.
  | { kind: "unknown"; readDenied: boolean; unauthenticated?: boolean };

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
async function send(api: MemberPortfolioApi, contract: string, command: Mutation, retry: boolean): Promise<Outcome> {
  try {
    const receipt = await api.mutate(contract, command.path, command.version, command.key, command.body);
    return { kind: "ok", version: receipt.version };
  } catch (error) {
    // Ownership (withdrawal) or workspace access (all other commands)
    // is checked before the command bus can look up the original receipt.
    // A refusal of this attempt says nothing about a prior lost response.
    if (retry && error instanceof MemberWorkspaceError && [401, 403].includes(error.status)) {
      return { kind: "unknown", readDenied: true, unauthenticated: error.status === 401 };
    }
    const ambiguousNotFound = error instanceof MemberWorkspaceError
      && error.status === 404 && error.code === "MEMBER_WORKSPACE_NOT_FOUND";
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

// A member may still withdraw while an unrelated report is unresolved.
// Keep separate keys and receipts even when both responses were lost.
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

type Settlement = { command: Mutation; outcome: Extract<Outcome, { kind: "ok" } | { kind: "conflict" }> };

type SourceDraft = { version: number; source: string; advisor: string };
type SourceEditor = { draft?: SourceDraft; edit: (next: SourceDraft) => void };
type Verification = { attemptedFloor: number; current?: Pick<Workspace, "version" | "authorization"> };
type SessionState = {
  sourceDraftByContract: Record<string, SourceDraft>;
  pendingBySlot: Record<string, Mutation>;
  busyBySlot: Record<string, boolean>;
  settlementBySlot: Record<string, Settlement>;
  staleByContract: Record<string, number>;
  observedByContract: Record<string, number>;
  verificationByContract: Record<string, Verification>;
  deniedByContract: Record<string, boolean>;
  authEpoch: number;
  listRevision: number;
  ownershipEpoch: number;
};

function requiredVersion(state: SessionState, id: string) {
  return Math.max((state.staleByContract[id] ?? -1) + 1, state.observedByContract[id] ?? 0);
}

// A lost withdrawal can already have stopped use of the input snapshot.
// A newer read can display current data but cannot settle the command.
function withdrawalUnverified(state: SessionState, id: string, version: number) {
  const command = state.pendingBySlot[slotKey(id, "withdrawal")];
  return !!command && version <= command.version;
}

// Non-empty changes keep the analysis scope. A lost change to reporting
// must not make the previous consent look current on an input-version read.
function reportingUnverified(state: SessionState, id: string, version: number, scopes: Purpose[]) {
  const command = state.pendingBySlot[slotKey(id, "action")];
  if (command?.path !== "/authorization" || version > command.version) return false;
  const requested = (command.body as { scopes: Purpose[] }).scopes;
  return requested.includes(REPORTING) !== scopes.includes(REPORTING);
}

// Only a successful command gated on workspace access can justify an
// automatic detail read after denial. Withdrawal only checks ownership.
function canAutoRead(state: SessionState, id: string, command?: Mutation) {
  return !state.deniedByContract[id] || (command !== undefined && !isWithdrawal(command));
}

// A fetcher belongs to one login. Publish each transition as a single snapshot
// so a remount never sees an unlocked slot before its receipt or version floor.
class ContractSession {
  private state: SessionState = {
    sourceDraftByContract: {},
    pendingBySlot: {}, busyBySlot: {}, settlementBySlot: {}, staleByContract: {},
    observedByContract: {}, verificationByContract: {}, deniedByContract: {},
    authEpoch: 0, listRevision: 0, ownershipEpoch: 0,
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

  setSourceDraft(id: string, draft?: SourceDraft) {
    const sourceDraftByContract = { ...this.state.sourceDraftByContract };
    if (draft) sourceDraftByContract[id] = draft;
    else delete sourceDraftByContract[id];
    this.patch({ sourceDraftByContract });
  }

  // A previous visit or a read started before the receipt cannot establish
  // current authorization, even at the same aggregate version.
  private invalidateChecks(ids: string[], deny = false) {
    const verification = { ...this.state.verificationByContract };
    const denied = { ...this.state.deniedByContract };
    for (const id of ids) {
      this.generations[id] = (this.generations[id] ?? 0) + 1;
      delete verification[id];
      if (deny) denied[id] = true;
    }
    this.patch({ verificationByContract: verification, deniedByContract: denied });
  }

  beginVisit() {
    this.invalidateChecks(Object.keys(this.generations));
  }

  expireLogin() {
    this.invalidateChecks(Object.keys(this.generations), true);
    this.patch({ authEpoch: this.state.authEpoch + 1, sourceDraftByContract: {} });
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
    const outcome = await send(api, id, command, !!previous.pendingBySlot[key]);
    const expired = outcome.kind === "unknown" ? outcome.unauthenticated
      : outcome.kind === "conflict" && outcome.status === 401;
    if (expired) this.expireLogin();
    if ((outcome.kind === "unknown" && outcome.readDenied)
        || (outcome.kind === "conflict" && [401, 403].includes(outcome.status))) {
      this.invalidateChecks([id], true);
    }
    if (outcome.kind === "ok" && isWithdrawal(command)) this.invalidateChecks([id]);
    const state = this.state;
    const busyBySlot = { ...state.busyBySlot };
    delete busyBySlot[key];
    if (outcome.kind === "unknown") {
      // A refused replay can mean ownership changed or only company
      // approval lapsed. Drop pre-refusal reads and confirmations, then
      // let the independent self list establish withdrawal access again.
      const refused = !expired && outcome.readDenied;
      this.patch({
        busyBySlot,
        listRevision: state.listRevision + Number(refused),
        ownershipEpoch: state.ownershipEpoch + Number(refused),
      });
      return outcome;
    }
    const pendingBySlot = { ...state.pendingBySlot };
    delete pendingBySlot[key];
    // Retire the draft with its bind receipt, even if the form has unmounted.
    const sourceDraftByContract = { ...state.sourceDraftByContract };
    if (outcome.kind === "ok" && command.path === "/portfolio") delete sourceDraftByContract[id];
    const stale = outcome.kind === "ok" || outcome.status === 412;
    this.patch({
      busyBySlot, pendingBySlot, sourceDraftByContract,
      settlementBySlot: { ...state.settlementBySlot, [key]: { command, outcome } },
      staleByContract: stale ? { ...state.staleByContract, [id]: Math.max(state.staleByContract[id] ?? -1, command.version) } : state.staleByContract,
      observedByContract: outcome.kind === "ok"
        ? { ...state.observedByContract, [id]: Math.max(state.observedByContract[id] ?? 0, outcome.version) }
        : state.observedByContract,
      listRevision: state.listRevision + (expired ? 0 : 1),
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
      // Discard superseded responses at the boundary used by the view too.
      // An ordinary stale read can support a locked comparison, but cannot
      // establish access again after a denial.
      if (generation !== this.generations[id]) throw new Error("Superseded workspace read");
      if (data.contract_id !== id) throw new Error("Unexpected workspace contract");
      if (data.version < requiredVersion(this.state, id)) {
        if (this.state.deniedByContract[id]) throw new Error("Workspace access unverified");
        this.noteAttempt(id, autoFloor ?? requiredVersion(this.state, id));
      } else {
        this.recordVersion(id, data.version);
        const current = { version: data.version, authorization: data.authorization };
        this.patch({
          deniedByContract: { ...this.state.deniedByContract, [id]: false },
          verificationByContract: { ...this.state.verificationByContract, [id]: { attemptedFloor: data.version, current } },
        });
      }
      return data;
    } catch (error) {
      if (generation === this.generations[id]) {
        if (error instanceof MemberWorkspaceError && error.status === 401) this.expireLogin();
        else if (error instanceof MemberWorkspaceError && [403, 404].includes(error.status)) this.invalidateChecks([id], true);
        else this.noteAttempt(id, autoFloor ?? requiredVersion(this.state, id));
      }
      throw error;
    }
  }

  private noteAttempt(id: string, attemptedFloor: number) {
    const checks = this.state.verificationByContract;
    this.patch({ verificationByContract: { ...checks, [id]: { attemptedFloor } } });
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
  const { settlementBySlot, listRevision } = state;
  useEffect(() => session.beginVisit(), [session]);
  const read = useMemo(() => async () => {
    const revision = session.snapshot().listRevision;
    return { ...await api.list(cursor), revision };
  }, [api, cursor, session]);
  const [page, refreshPage] = useMemberResource(session, read, (data) => {
    data.items.forEach(item => session.recordVersion(item.contract_id, item.version));
  });
  const seenRevision = useRef(listRevision);
  useEffect(() => {
    if (seenRevision.current === listRevision) return;
    seenRevision.current = listRevision;
    if (!contract) refreshPage();
  }, [listRevision, contract, refreshPage]);

  const currentPage = page.kind === "ready" && page.data.revision === listRevision ? page.data : undefined;
  const startedChecks = useRef<Record<string, number>>({});
  useEffect(() => {
    if (!showWithdrawal || contract || !currentPage) return;
    for (const row of currentPage.items) {
      const id = row.contract_id;
      const settlement = settlementBySlot[slotKey(id, "withdrawal")];
      if (settlement?.outcome.kind !== "ok" || !canAutoRead(state, id)) continue;
      const floor = requiredVersion(state, id);
      if ((state.verificationByContract[id]?.attemptedFloor ?? -1) >= floor) continue;
      if (startedChecks.current[id] === floor) continue;
      startedChecks.current[id] = floor;
      void session.read(api, id, floor).catch(() => { /* The session records failed attempts. */ });
    }
  }, [api, showWithdrawal, contract, currentPage, session, settlementBySlot, state]);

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
      ? <WorkspaceDetail key={contract}
          api={api} fetcher={fetcher} contract={contract} session={session} state={state}
          isMember={showWithdrawal}
          onBack={() => { setContract(null); refreshPage(); }} />
      : <>
        <CommandResults api={api} session={session} state={state} visibleRows={currentPage?.items} />
        {showWithdrawal && <WithdrawalPanel key={state.ownershipEpoch} api={api} session={session} state={state} />}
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
                <td>{state.deniedByContract[row.contract_id] ? "讀取權限待確認"
                  : withdrawalUnverified(state, row.contract_id, row.version) ? "撤回後的授權狀態待核對"
                  : row.version < requiredVersion(state, row.contract_id)
                    ? <>狀態已過時。<button onClick={refreshPage}>重新讀取最新版本</button></>
                    : STATE[row.status]}</td>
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

type SessionProps = { api: MemberPortfolioApi; session: ContractSession; state: SessionState };

function WithdrawalPanel({ api, session, state }: SessionProps) {
  const { listRevision } = state;
  type Selected = { row: WithdrawableAuthorization; key: string; policy: Pick<WithdrawalPage, "policy_version" | "policy_sha256"> };
  const [cursor, setCursor] = useState<string>();
  const [selected, setSelected] = useState<Selected>();
  const load = useMemo(() => () => api.listWithdrawable(cursor), [api, cursor, listRevision]);
  const [view, refresh] = useMemberResource(session, load, (data) => {
    data.items.forEach((row) => session.recordVersion(row.contract_id, row.version));
    // Only the confirmation belongs to this page. Pending commands survive
    // a removed row and remain independently accessible in CommandResults.
    setSelected(selection => selection && data.items.some(row =>
      row.contract_id === selection.row.contract_id && row.version === selection.row.version
    ) ? selection : undefined);
  });

  useEffect(() => setSelected(undefined), [state.authEpoch]);

  // A definitive outcome from any entry also retires the original confirmation.
  useEffect(() => {
    if (!selected) return;
    const id = selected.row.contract_id;
    const key = slotKey(id, "withdrawal");
    const pending = state.pendingBySlot[key];
    if ((pending && pending.key !== selected.key) || state.settlementBySlot[key]?.command.key === selected.key
        || selected.row.version < requiredVersion(state, id)) setSelected(undefined);
  }, [selected, state]);

  function withdrawCommand(row: WithdrawableAuthorization, key: string, policy: Pick<WithdrawalPage, "policy_version" | "policy_sha256">): Mutation {
    return {
      path: "/authorization", version: row.version, key,
      body: { scopes: [], policy_version: policy.policy_version, policy_sha256: policy.policy_sha256 },
    };
  }

  return <section className="member-workspace" aria-labelledby="member-withdrawal-heading">
    <h2 id="member-withdrawal-heading">撤回本人資料授權</h2>
    {view.kind === "loading" && <p role="status">載入可撤回授權…</p>}
    {view.kind === "failed" && <p role="alert">無法讀取授權。 <button onClick={refresh}>重試</button></p>}
    {view.kind === "ready" && <>
      {/* Empty pages carry no contract version. Detail can show a newer
          grant, but only this independent list can offer withdrawal. */}
      {view.data.items.length === 0 ? <p>
        本頁清單未列出可撤回的資料授權。 <button onClick={refresh}>重新讀取本人授權</button>
      </p> : <ul>
        {view.data.items.map((row) => {
          const key = slotKey(row.contract_id, "withdrawal");
          const pending = state.pendingBySlot[key];
          const busy = !!state.busyBySlot[key];
          const locked = row.version < requiredVersion(state, row.contract_id);
          const action = slotKey(row.contract_id, "action");
          return <li key={row.contract_id}>
            <details key={row.version}>
              <summary>另案申請刪除歷史資料</summary>
              <form className="lookup" onSubmit={event => {
                event.preventDefault();
                const reason = (event.currentTarget.elements.namedItem("reason") as HTMLInputElement).value.trim();
                if (reason) void session.run(api, row.contract_id, {
                  path: "/privacy-requests", version: row.version, key: idempotencyKey("member_privacy_deletion"),
                  body: { kind: "delete", reason },
                });
              }}>
                <label>申請原因（依保存規範另案核定）<input name="reason" maxLength={500} required /></label>
                <button disabled={locked || busy || !!state.pendingBySlot[action] || !!state.busyBySlot[action]}>
                  送出歷史資料刪除申請
                </button>
              </form>
            </details>
            {withdrawalUnverified(state, row.contract_id, row.version) || locked
              ? <p>契約 {row.contract_id} · 授權現況待核對</p>
              : reportingUnverified(state, row.contract_id, row.version, row.scopes)
              ? <p>契約 {row.contract_id} · 專屬投組分析、會員執行回報待核對</p>
              : <p>契約 {row.contract_id} · 授權第 {row.authorization_version} 版 · {
              row.scopes.map((scope) => scope === ANALYSIS ? "專屬投組分析" : "會員執行回報").join("、")
            }</p>}
            {(() => {
              const activeSelection = selected?.row.contract_id === row.contract_id && selected.row.version === row.version
                && state.settlementBySlot[key]?.command.key !== selected.key ? selected : undefined;
              const showSelected = !!activeSelection && (!pending || pending.key === activeSelection.key) && !locked;
              if (busy) return <p role="status">送出中，請稍候…</p>;
              if (showSelected && activeSelection) return <div className="member-actions">
                {pending && <p role="alert">尚無法確認撤回結果，可重送原請求。</p>}
                <button onClick={() => void session.run(api, row.contract_id, pending ?? withdrawCommand(activeSelection.row, activeSelection.key, activeSelection.policy))}>確認撤回資料授權</button>
                <button onClick={() => setSelected(undefined)}>取消</button>
              </div>;
              if (pending) return <div className="member-actions">
                <p role="alert">尚無法確認撤回結果，可重送原請求。</p>
                <button onClick={() => void session.run(api, row.contract_id, pending)}>確認撤回資料授權</button>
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
  if (command.path === "/privacy-requests") return "提出刪除歷史資料請求";
  if (command.path === "/reference-requests") return "申請外部參照";
  if (command.path.endsWith("/reconcile")) return "查原建立結果";
  if (command.path === "/data-requests") return "請求資料更新";
  if (command.path.endsWith("/supplement")) return "補件資料更新請求";
  if (command.path.includes("/data-requests/") && command.path.endsWith("/resolve")) return "結案資料更新請求";
  if (command.path.includes("/discrepancies/") && command.path.endsWith("/resolve")) return "核定資料差異";
  if (command.path.endsWith("/discrepancies")) return "提出資料差異";
  return command.path === "/portfolio" ? "關聯來源" : "本人回報";
}

// A receipt proves a historical change. Only a read at the current floor
// can also tell the member whether that authorization is still withdrawn.
function withdrawalMessage(state: SessionState, contractId: string, settlement: Settlement, visible: boolean) {
  if (settlement.outcome.kind === "conflict") {
    return { error: true, text: "無法依原版本撤回，請核對重新載入的授權。" + settlement.outcome.message };
  }
  const settledVersion = settlement.outcome.version;
  const requiredFloor = requiredVersion(state, contractId);
  const current = visible ? state.verificationByContract[contractId]?.current : undefined;
  const pending = state.pendingBySlot[slotKey(contractId, "action")];
  // A grant may already have committed. A snapshot at its input version
  // still describes the previous authorization, even after a failed reread.
  const pendingGrant = pending?.path === "/authorization" && pending.version >= (current?.version ?? 0);
  if (!current || current.version < requiredFloor || pendingGrant) {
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

function CommandResults({ api, session, state, contract, execute, visibleRows, canBind }: SessionProps & {
  visibleRows?: WorkspaceSummary[];
  canBind?: boolean;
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
            {command.path === "/portfolio" && !canBind
              ? <p>{contract ? "請重讀資料以核對來源綁定權限。" : "請先開啟契約並核對來源綁定權限。"}</p>
              : <button aria-label={`重送原請求 · ${label}`} onClick={() => execute ? execute(command) : void session.run(api, id, command)}>重送原請求</button>}
          </>}
        </li>;
      })}
      {settled.map(([key, settlement]) => {
        const id = contractOfSlotKey(key);
        const { command, outcome } = settlement;
        const message = !contract && isWithdrawal(command)
          ? withdrawalMessage(state, id, settlement, !!visibleRows?.some(row => row.contract_id === id))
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

function WorkspaceDetail({ api, fetcher, session, state, contract, isMember, onBack }: SessionProps & {
  fetcher: typeof fetch; contract: string; isMember: boolean; onBack: () => void;
}) {
  const read = useMemo(() => () => session.read(api, contract), [api, contract, session]);
  const [view, refresh] = useMemberResource(session, read);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  const keys = [slotKey(contract, "action"), slotKey(contract, "withdrawal")];
  const busy = keys.some(key => state.busyBySlot[key]);
  const pending = keys.some(key => state.pendingBySlot[key]);
  const locked = view.kind === "ready" && view.data.version < requiredVersion(state, contract);
  const uncertain = view.kind === "ready" && withdrawalUnverified(state, contract, view.data.version);
  const canBind = view.kind === "ready" && !state.deniedByContract[contract] && !locked && !uncertain
    && view.data.allowed_actions.includes("bind_member_portfolio_source");
  const draft = canBind ? state.sourceDraftByContract[contract] : undefined;
  const execute = async (command: Mutation) => {
    const outcome = await session.run(api, contract, command);
    if (!outcome || outcome.kind === "unknown") return;
    if (outcome.kind === "conflict" && ![412, 403, 404].includes(outcome.status)) return;
    if (canAutoRead(session.snapshot(), contract, outcome.kind === "ok" ? command : undefined)) refresh();
  };

  return <div className="member-workspace">
    <button onClick={onBack} className="member-back" disabled={busy}>返回契約清單</button>
    {draft && !pending && <div className="member-actions">
      <span role="status">返回清單或切換工作區會保留本次登入的來源草稿。</span>
      <button onClick={() => session.setSourceDraft(contract)}>捨棄來源草稿</button>
    </div>}
    <h2 tabIndex={-1} ref={heading}>契約 {contract}</h2>
    <CommandResults api={api} session={session} state={state} contract={contract} execute={execute} canBind={canBind} />
    {pending && <button onClick={refresh}>重讀資料</button>}
    {uncertain && <p role="alert">撤回後的授權、來源與決策待核對。</p>}
    {locked && <p role="alert">工作區已更新。請重新讀取最新版本後再送出。 <button onClick={refresh}>重新讀取最新版本</button></p>}
    {state.deniedByContract[contract] && <p role="alert">
      無法檢視此工作區。{view.kind === "failed" && view.error instanceof MemberWorkspaceError && view.error.status === 401
        ? "請重新登入後再試。" : "請確認使用身分及契約。"}{!pending && <button onClick={refresh}>重試</button>}
    </p>}
    {view.kind === "loading" && <p role="status">載入工作區…</p>}
    {view.kind === "failed" && !state.deniedByContract[contract] && <p role="alert">{loadError(view.error)} <button onClick={refresh}>重試</button></p>}
    {view.kind === "ready" && !state.deniedByContract[contract] && <WorkspaceContent
      key={view.data.version}
      data={view.data}
      api={api}
      fetcher={fetcher}
      isMember={isMember}
      onExpired={() => session.expireLogin()}
      onWorkspaceChanged={refresh}
      sourceEditor={canBind ? { draft, edit: next => session.setSourceDraft(contract, next) } : undefined}
      stale={locked || uncertain}
      reportingPending={reportingUnverified(state, contract, view.data.version, view.data.authorization?.scopes ?? [])}
      disabled={pending || locked}
      submit={(path, body) => void execute({
        path, body, version: view.data.version, key: idempotencyKey("member_workspace"),
      })}
    />}
  </div>;
}

function SourceBindingForm({ data, draft, disabled, edit, submit }: SourceEditor & {
  data: Workspace; disabled: boolean; submit: (body: object) => void;
}) {
  const [resolutionReason, setResolutionReason] = useState("");
  const hasActiveConflict = !!data.source_conflict && !data.source_conflict.resolved_at;
  if (draft && draft.version !== data.version) {
    return <StatePanel kind="changed" viewed={String(draft.version)} current={String(data.version)}
      differences={<dl className="member-fields">
        <div><dt>草稿來源快照 ID</dt><dd>{draft.source || "未填寫"}</dd></div>
        <div><dt>目前來源快照 ID</dt><dd>{data.portfolio?.source_snapshot_id ?? "未關聯"}</dd></div>
        <div><dt>草稿顧問 ID</dt><dd>{draft.advisor || "未填寫"}</dd></div>
        <div><dt>目前顧問 ID</dt><dd>{data.portfolio?.advisor_id ?? "未指派"}</dd></div>
      </dl>}
      reapplyValid={disabled ? undefined : () => edit({ ...draft, version: data.version })}
    />;
  }
  const { version } = data;
  const { source, advisor } = draft ?? { source: "", advisor: data.portfolio?.advisor_id ?? "" };
  const canSubmit = !disabled && !!source.trim() && !!advisor.trim() && (!hasActiveConflict || !!resolutionReason.trim());
  return <form className="lookup" onSubmit={event => {
    event.preventDefault();
    if (canSubmit) submit({
      source_snapshot_id: source.trim(),
      advisor_id: advisor.trim(),
      ...(hasActiveConflict && resolutionReason.trim() ? { conflict_resolution_reason: resolutionReason.trim() } : {}),
    });
  }}>
    <label>已驗證來源快照 ID<input value={source} onChange={event => edit({ version, source: event.target.value, advisor })} required disabled={disabled} /></label>
    <label>指派顧問 ID<input value={advisor} onChange={event => edit({ version, source, advisor: event.target.value })} required disabled={disabled} /></label>
    {hasActiveConflict && <label>解除來源矛盾核定理由<input value={resolutionReason} onChange={event => setResolutionReason(event.target.value)} required disabled={disabled} /></label>}
    <button type="submit" disabled={!canSubmit}>{hasActiveConflict ? "核定解除矛盾並關聯來源" : "儲存來源與 Agent 關聯"}</button>
  </form>;
}

function WorkspaceContent({ data, api, fetcher, isMember, onExpired, onWorkspaceChanged, sourceEditor, stale, reportingPending, disabled, submit }: {
  api: MemberPortfolioApi; fetcher: typeof fetch; isMember: boolean; onExpired: () => void; onWorkspaceChanged: () => void;
  sourceEditor?: SourceEditor;
  data: Workspace; stale: boolean; reportingPending: boolean; disabled: boolean; submit: (path: string, body: object) => void;
}) {
  const [reporting, setReporting] = useState(data.authorization?.scopes.includes(REPORTING) ?? false);
  const [commercial, setCommercial] = useState(data.authorization?.scopes.includes(COMMERCIAL) ?? false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [dataRequestReason, setDataRequestReason] = useState("");
  const [privacyReason, setPrivacyReason] = useState("");
  const [refAdvisorId, setRefAdvisorId] = useState(data.portfolio?.advisor_id ?? "");
  const evidence = useReportEvidence(fetcher, stale ? null : data, onExpired);
  const outcomes = useExecutionOutcome(api, stale ? null : data, onExpired);
  const canViewOutcome = !stale && !reportingPending && (data.authorization?.scopes.includes(REPORTING) ?? false);
  const latestRefs = latestById(data.reference_requests);
  const pendingRef = [...latestRefs].reverse().find(row => row.status === "pending_unknown" || row.status === "mismatch");
  const confirmedRef = [...latestRefs].reverse().find(row => row.status === "confirmed");
  const lastRef = latestRefs[latestRefs.length - 1];
  const latestDataRequests = latestById(data.data_requests);
  const latestDiscrepancies = latestById(data.discrepancies);
  const canRequestRef = !stale && !pendingRef && !confirmedRef
    && data.allowed_actions.includes("request_member_external_reference");
  const canReconcileRef = !stale && !!pendingRef
    && data.allowed_actions.includes("reconcile_member_external_reference");
  const canRequestDataUpdate = !stale
    && data.allowed_actions.includes("request_member_data_update");
  const canReportDiscrepancy = !stale
    && data.allowed_actions.includes("report_member_execution_discrepancy");
  const canBind = !stale && data.allowed_actions.includes("bind_member_portfolio_source");
  const canResolveDiscrepancy = !stale && data.allowed_actions.includes("resolve_member_execution_discrepancy");
  const canUpdate = !stale && data.allowed_actions.includes(isMember ? "supplement_member_data_update" : "resolve_member_data_update");
  const updateAuthorization = (scopes: Purpose[]) => submit("/authorization", {
    scopes, policy_version: data.policy_version, policy_sha256: data.policy_sha256,
  });
  const selectedScopes = (): Purpose[] => {
    const next: Purpose[] = [ANALYSIS];
    if (reporting) next.push(REPORTING);
    if (commercial) next.push(COMMERCIAL);
    return next;
  };
  const showEmptyService = data.status === "service_inactive" && !data.entitlement_id;
  const drawerStatus = pendingRef?.status === "mismatch" ? "回執錯配待查" : data.status === "mapping_pending"
    ? "建立結果未知"
    : data.status === "reference_confirmed" || (!!confirmedRef && data.status !== "active")
      ? "外部參照已確認，待關聯來源並確認啟用"
      : data.status === "authorization_required"
        ? "授權不足"
        : data.status === "active"
          ? "可啟用／運作中"
          : data.status === "source_conflict" || data.status === "source_stale"
            ? "撤回／限制待處理"
            : lastRef?.status === "not_found"
              ? "原請求查無建立結果，可重新申請參照"
              : "尚未申請參照";

  return <>
    <p role="status">{stale ? "資料已過時，僅供比對" : STATE[data.status]}・工作區版本 {data.version}</p>
    {data.entitlement_valid_until && <p>親帶權益效期 <time>{data.entitlement_valid_until}</time></p>}
    {!stale && data.allowed_actions.includes("resolve_member_remaining_review") && data.remaining_reviews?.map(review =>
      <section className="panel member-workspace" key={review.review_id}>
        <h3>剩餘服務評估</h3>
        <p>{review.recorded_at}・{({
          member_declined_initial_consent: "未同意授權", member_withdrew_consent: "撤回授權",
          member_partially_withdrew_consent: "撤回部分用途", explicit_deletion_request: "申請刪除資料",
          service_suspended: "暫停服務", service_terminated: "契約終止",
        } as Record<string, string>)[review.reason] ?? "需核對服務範圍"}</p>
        <p>剩餘用途：{review.remaining_scopes.map(scope => ({
          member_portfolio_analysis: "投組分析", member_execution_reporting: "執行回報",
          internal_business_analysis: "內部商業分析",
        })[scope]).join("、") || "無"}</p>
        <CaseResponse kind="review" disabled={disabled}
          submit={body => submit("/remaining-review-resolutions", { ...body, review_id: review.review_id })} />
      </section>)}
    {showEmptyService && <div className="member-banner member-banner-warning" role="status">
      沒有專屬服務：目前僅有既有模型訂閱或未生效，不可建立獨立 Agent。
    </div>}
    {data.fresh_source_notice && data.status === "authorization_required" && <div className="member-banner member-banner-warning" role="status">
      <strong>資料新鮮但使用權限不足</strong>・來源類型 {data.fresh_source_notice.source_kind === "member_self_report" ? "會員自行提供" : "會員授權來源"}・資料時點 {data.fresh_source_notice.observed_at}・效期 {data.fresh_source_notice.valid_until}・尚不可使用（需本人授權）。
    </div>}
    {data.source_conflict && !data.source_conflict.resolved_at && <div className="member-banner member-banner-danger" role="alert">
      <strong>來源矛盾，新建議已暫停</strong>・資料時點 {data.source_conflict.source_as_of}・衝突快照：{data.source_conflict.source_snapshot_ids.join("、")}。
    </div>}
    {pendingRef && <div className="member-banner member-banner-warning" role="status">
      <strong>{pendingRef.status === "mismatch" ? "回執錯配待查" : "映射待查"}</strong>・原建立請求 {pendingRef.id} 結果未知；已鎖住重複建立，請查原建立結果。
    </div>}
    <div className="member-actions">
      <button type="button" aria-expanded={drawerOpen} onClick={() => setDrawerOpen(open => !open)}>
        {drawerOpen ? "關閉啟用條件抽屜" : "檢視啟用條件"}
      </button>
      {canReconcileRef && pendingRef && <button type="button" disabled={disabled}
        onClick={() => submit(`/reference-requests/${encodeURIComponent(pendingRef.id)}/reconcile`, {})}>
        查原建立結果
      </button>}
      {!isMember && ["active", "source_stale", "source_conflict"].includes(data.status) && <button type="button" onClick={() => setDrawerOpen(true)}>
        檢視／限制資料使用
      </button>}
    </div>
    {drawerOpen && <aside className="member-drawer" aria-label="S09.2 專屬服務啟用與授權變更抽屜">
      <div className="member-actions">
        <h3>專屬服務啟用與授權變更抽屜</h3>
        <button type="button" onClick={() => setDrawerOpen(false)}>關閉</button>
      </div>
      <dl className="member-fields">
        <div><dt>啟用／變更狀態</dt><dd>{drawerStatus}</dd></div>
        <div><dt>投資條件／Profile 版本</dt><dd>{data.portfolio?.investment_condition_ref ?? "待確認條件版本"}・Profile v{data.authorization?.profile_version ?? "未取得"}</dd></div>
        <div><dt>專業負責人與資格</dt><dd>{data.portfolio?.advisor_id ?? lastRef?.advisor_id ?? "未指派"}{data.portfolio || confirmedRef ? "（已指派）" : "（待指派合格負責人）"}</dd></div>
        <div><dt>使用權範圍</dt><dd>僅限分析建議與資料讀取；無券商密碼、無交易執行權限、與投資公司 pool 分欄。</dd></div>
        <div><dt>資料更新門檻</dt><dd>政策 {data.policy_status === "approved" ? "已核定" : `待核定（${data.policy_status}）`}，未核定前不自造固定小時數。</dd></div>
        {confirmedRef && <div><dt>已確認外部參照</dt><dd>{confirmedRef.agent_ref ?? confirmedRef.id}（請求 {confirmedRef.id}）</dd></div>}
      </dl>
      {canRequestRef && <form className="lookup" onSubmit={event => {
        event.preventDefault();
        if (refAdvisorId.trim()) submit("/reference-requests", { advisor_id: refAdvisorId.trim() });
      }}>
        <label>負責分析師 ID<input value={refAdvisorId} onChange={event => setRefAdvisorId(event.target.value)} required disabled={disabled} /></label>
        <button type="submit" disabled={disabled || !refAdvisorId.trim()}>確認資料並申請參照</button>
      </form>}
      {canReconcileRef && pendingRef && <button type="button" disabled={disabled}
        onClick={() => submit(`/reference-requests/${encodeURIComponent(pendingRef.id)}/reconcile`, {})}>
        查原建立結果
      </button>}
      {!stale && data.status === "reference_confirmed" && canBind && <p role="status">外部參照已確認，請於「Agent 與資料來源」表單關聯已驗證來源並確認啟用。</p>}
      {canRequestDataUpdate && <button type="button" disabled={disabled}
        onClick={() => submit("/data-requests", {
          reason: data.status === "source_conflict" ? "退回資料釐清：來源矛盾待確認" : "退回資料釐清：請更新或確認最新來源",
          ...(data.portfolio?.source_snapshot_id ? { source_snapshot_id: data.portfolio.source_snapshot_id } : {}),
        })}>
        退回資料釐清
      </button>}
      {!isMember && ["source_conflict", "source_stale", "authorization_required"].includes(data.status) && <p role="status">
        確認限制：新建議已立即限制；歷史法定證據維持保存，不可由營運一鍵刪除。
      </p>}
    </aside>}
    <section className="panel member-workspace">
      <h3>資料授權</h3>
      <p>{data.policy_text} 正式政策待核定（{data.policy_status}）。</p>
      <dl className="member-fields">
        <div><dt>{stale ? "歷史授權用途" : "授權用途"}</dt><dd>{data.authorization?.scopes.includes(ANALYSIS) ? "專屬投組分析" : "尚無有效用途授權"}
          {reportingPending ? "、會員執行回報待核對" : data.authorization?.scopes.includes(REPORTING) ? "、會員執行回報" : ""}
          {data.authorization?.scopes.includes(COMMERCIAL) ? "、內部商業分析（獨立用途）" : ""}</dd></div>
        <div><dt>政策版次</dt><dd>{data.policy_version}</dd></div>
        {data.authorization && <>
          <div><dt>授權版本</dt><dd>{data.authorization.version}</dd></div>
          <div><dt>授權 Profile 版本</dt><dd>{data.authorization.profile_version ?? "未取得"}</dd></div>
          <div><dt>最近變更</dt><dd>{data.authorization.recorded_at}</dd></div>
        </>}
      </dl>
      {data.allowed_actions.includes("set_member_portfolio_authorization") && <div className="member-workspace">
        <label><input type="checkbox" disabled={disabled} checked={!reportingPending && reporting} onChange={(event) => setReporting(event.target.checked)} />
          同時允許本人回報採納與執行狀態</label>
        <label><input type="checkbox" disabled={disabled} checked={commercial} onChange={(event) => setCommercial(event.target.checked)} />
          另行同意內部商業分析用途（未核定政策 TBD，可不勾選）</label>
        <div className="member-actions">
          {data.entitlement_id && <button disabled={disabled} onClick={() => updateAuthorization(selectedScopes())}>確認授權用途</button>}
          {!data.authorization && <button disabled={disabled} onClick={() => updateAuthorization([])}>不提供資料授權</button>}
          {!!data.authorization?.scopes.length && <button disabled={disabled} onClick={() => updateAuthorization([])}>撤回資料授權</button>}
        </div>
        <form className="lookup" onSubmit={event => {
          event.preventDefault();
          if (privacyReason.trim()) {
            submit("/privacy-requests", { kind: "delete", reason: privacyReason.trim() });
            setPrivacyReason("");
          }
        }}>
          <label>提出刪除歷史資料權利請求原因（另案交權責單位依保存規範核定）<input value={privacyReason} disabled={disabled}
            onChange={event => setPrivacyReason(event.target.value)} /></label>
          <button type="submit" disabled={disabled || !privacyReason.trim()}>提出刪除資料請求</button>
        </form>
      </div>}
      {data.authorization_history.length > 0 && <details>
        <summary>授權履歷</summary>
        <ul>{[...data.authorization_history].reverse().map((row) => <li key={row.id}>
          版本 {row.version}・{row.recorded_at}・{!row.scopes.length ? "撤回／不提供" : [
            row.scopes.includes(ANALYSIS) ? "分析" : null,
            row.scopes.includes(REPORTING) ? "回報" : null,
            row.scopes.includes(COMMERCIAL) ? "商業分析" : null,
          ].filter(Boolean).join("與")}
        </li>)}</ul>
      </details>}
    </section>
    <section className="panel member-workspace">
      <h3>Agent 與資料來源</h3>
      {!stale && data.portfolio && <p>本會員使用專屬 Agent（非 pool）。</p>}
      {stale ? <p>請重新讀取以核對目前來源。</p> : data.portfolio ? <dl className="member-fields">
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
      {sourceEditor && <SourceBindingForm {...sourceEditor} data={data} disabled={disabled}
        submit={body => submit("/portfolio", body)} />}
      {canRequestDataUpdate && <form className="lookup" onSubmit={event => {
        event.preventDefault();
        if (dataRequestReason.trim()) {
          submit("/data-requests", {
            reason: dataRequestReason.trim(),
            ...(data.portfolio?.source_snapshot_id ? { source_snapshot_id: data.portfolio.source_snapshot_id } : {}),
          });
          setDataRequestReason("");
        }
      }}>
        <label>請求資料更新原因<input value={dataRequestReason} disabled={disabled}
          onChange={event => setDataRequestReason(event.target.value)} required /></label>
        <button type="submit" disabled={disabled || !dataRequestReason.trim()}>請求資料更新</button>
      </form>}
      {latestDataRequests.length > 0 && <details open>
        <summary>資料更新請求紀錄</summary>
        <ul>{[...latestDataRequests].reverse().map(req => <li key={req.id}>
          {req.requested_at}・{req.reason}・{req.status}
          {req.supplement_note && `・補件：${req.supplement_note}`}
          {req.resolution_note && `・結案：${req.resolution_note}`}
          {canUpdate && req.status !== "resolved" && <CaseResponse
            kind={isMember ? "supplement" : "resolve"} disabled={disabled}
            submit={body => submit(`/data-requests/${encodeURIComponent(req.id)}/${isMember ? "supplement" : "resolve"}`, body)} />}
        </li>)}</ul>
      </details>}
    </section>
    <section className="panel member-workspace">
      <h3>專屬決策與採納回報</h3>
      {stale && <p>請重新讀取以核對目前決策。</p>}
      {!stale && !data.decisions.length && <p>目前沒有可檢視的專屬決策。</p>}
      {!stale && data.decision_history?.map(item => <p key={item.decision_id}>
        歷史決策 {item.decision_id}・原報告版本 {item.report_version_id}・{item.restriction}
      </p>)}
      {!stale && data.decisions.map((row) => <DecisionCard key={row.decision_id} row={row}
        api={api} customerId={data.customer_id} contractId={data.contract_id} isMember={isMember}
        evidence={evidence} outcomes={outcomes} onWorkspaceChanged={onWorkspaceChanged}
        canViewOutcome={canViewOutcome && !!row.publication_id}
        canReport={!!row.publication_id && data.allowed_actions.includes("report_member_portfolio_adoption")}
        canFollowUp={!!row.publication_id && row.follow_up_allowed === true && data.allowed_actions.includes("open_member_follow_up")}
        canReconcileDelivery={data.allowed_actions.includes("reconcile_delivery")}
        canReportDiscrepancy={canReportDiscrepancy && !!row.publication_id}
        disabled={disabled}
        submit={(body) => submit(`/decisions/${encodeURIComponent(row.decision_id)}/adoption-reports`, body)}
        submitDiscrepancy={(body) => submit(`/decisions/${encodeURIComponent(row.decision_id)}/discrepancies`, body)} />)}
      {latestDiscrepancies.length > 0 && <details open>
        <summary>資料差異回報紀錄</summary>
        <ul>{[...latestDiscrepancies].reverse().map(item => <li key={item.id}>
          {item.reported_at}・決策 {item.decision_id}・{item.reason}・{item.status === "closed_administratively" ? "已行政結案" : item.status}
          {item.resolution_note && `・處理：${item.resolution_note}`}
          {item.corrected_evidence_version && `・更正版次 ${item.corrected_evidence_version}`}
          {item.restriction && <p>{item.restriction}</p>}
          {canResolveDiscrepancy && item.status === "open" && item.closure_mode !== "blocked" &&
            <CaseResponse kind={item.closure_mode === "administrative" ? "administrative" : "discrepancy"} disabled={disabled}
            submit={body => submit(`/discrepancies/${encodeURIComponent(item.id)}/resolve`, body)} />}
        </li>)}</ul>
      </details>}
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

function CaseResponse({ kind, disabled, submit }: {
  kind: "supplement" | "resolve" | "discrepancy" | "administrative" | "review";
  disabled: boolean;
  submit: (body: object) => void;
}) {
  const [note, setNote] = useState("");
  const [snapshot, setSnapshot] = useState("");
  const [corrected, setCorrected] = useState(false);
  const [version, setVersion] = useState("");
  const supplement = kind === "supplement";
  const discrepancy = kind === "discrepancy";
  const valid = !disabled && !!note.trim() && (!corrected || (Number.isSafeInteger(+version) && +version >= 2));
  return <form className="lookup" onSubmit={event => {
    event.preventDefault();
    if (!valid) return;
    if (discrepancy || kind === "administrative") {
      submit({
        resolution: corrected ? "resolved_corrected" : "resolved_no_change",
        resolution_note: note.trim(),
        ...(corrected ? { corrected_evidence_version: +version } : {}),
      });
    } else {
      submit({
        [supplement ? "note" : "resolution_note"]: note.trim(),
        ...(snapshot.trim() ? { [supplement ? "source_snapshot_id" : "resolved_source_snapshot_id"]: snapshot.trim() } : {}),
      });
    }
  }}>
    <label>{supplement ? "補件說明" : "核對及結案說明"}
      <input required maxLength={500} disabled={disabled} value={note} onChange={event => setNote(event.target.value)} />
    </label>
    {discrepancy ? <>
      <label>核對結果<select disabled={disabled} value={corrected ? "correct" : "keep"}
        onChange={event => setCorrected(event.target.value === "correct")}>
        <option value="keep">維持原版</option><option value="correct">確認更正版</option>
      </select></label>
      {corrected && <label>已核對的更正版次<input type="number" min={2} required disabled={disabled}
        value={version} onChange={event => setVersion(event.target.value)} /></label>}
    </> : kind === "review" || kind === "administrative" ? null : <label>來源快照 ID（選填）<input disabled={disabled} value={snapshot}
      onChange={event => setSnapshot(event.target.value)} /></label>}
    <button type="submit" disabled={!valid}>{kind === "review" ? "核定剩餘服務" : kind === "administrative" ? "行政結案（未核對成交）" : supplement ? "回報補件完成" : discrepancy ? "結案差異" : "結案更新請求"}</button>
  </form>;
}

function DecisionCard({ row, api, customerId, contractId, isMember, evidence, outcomes, onWorkspaceChanged, canViewOutcome, canReport, canReportDiscrepancy, canFollowUp, canReconcileDelivery, disabled, submit, submitDiscrepancy }: {
  api: MemberPortfolioApi;
  customerId: string;
  contractId: string;
  isMember: boolean;
  evidence: ReturnType<typeof useReportEvidence>;
  outcomes: ReturnType<typeof useExecutionOutcome>;
  onWorkspaceChanged: () => void;
  row: DecisionReference; canViewOutcome: boolean; canReport: boolean; canReportDiscrepancy: boolean; disabled: boolean;
  submit: (body: object) => void;
  canFollowUp: boolean;
  canReconcileDelivery: boolean;
  submitDiscrepancy: (body: object) => void;
}) {
  const [adoption, setAdoption] = useState<AdoptionStatus>("adopted");
  const [executedAt, setExecutedAt] = useState("");
  const [discrepancyReason, setDiscrepancyReason] = useState("");
  const [deliveryNotice, setDeliveryNotice] = useState("");
  const [followUpSubject, setFollowUpSubject] = useState("");
  const [followUpNotice, setFollowUpNotice] = useState("");
  const deliveredUnread = !!row.delivered_at && !row.read_at;
  const deliveryUnknown = row.delivery_state === "unknown" || row.delivery_state === "failed";

  const handleReconcileDelivery = async () => {
    if (!canReconcileDelivery || !row.delivery_id || !row.delivery_version || disabled) return;
    setDeliveryNotice("正在查詢原交付狀態…");
    try {
      const result = await api.reconcileDelivery(row.delivery_id, row.delivery_version, idempotencyKey("reconcile_delivery"));
      setDeliveryNotice(`已查詢原交付 ${result.id}，狀態：${DELIVERY_STAGE_TEXT[result.state] ?? result.state}`);
    } catch (error) {
      setDeliveryNotice(error instanceof MemberWorkspaceError && error.status === 403
        ? "目前角色無權執行交付對帳，請洽交付作業員查詢原交付。"
        : "查原交付暫時失敗，請稍後再試或由交付作業員處理。");
    }
  };

  const handleOpenFollowUp = async () => {
    if (!followUpSubject.trim()) return;
    setFollowUpNotice("正在建立／續接服務後續案件…");
    try {
      const result = await api.openFollowUpCase({
        customer_id: customerId,
        contract_id: contractId,
        publication_id: row.publication_id,
        intake_channel: "phone",
        category: "research_question",
        subject: followUpSubject.trim(),
        description: `決策 ${row.decision_id} 之專業問題後續追蹤`,
        priority: "normal",
      }, idempotencyKey("member_followup"));
      setFollowUpNotice(`已${result.continued ? "續接既有案件" : "建立新案件"}：${result.id}`);
      setFollowUpSubject("");
    } catch (error) {
      setFollowUpNotice(error instanceof MemberWorkspaceError && error.status === 403
        ? "無權限建立此客戶之服務後續案件。"
        : "建立服務後續案件失敗，請稍後再試。");
    }
  };

  return <article className="member-decision">
    <h4>決策 {row.decision_id}</h4>
    <p>決策時間 {row.decided_at}</p>
    {row.delivery_state && <ul className="member-stage-list" aria-label="交付分階回執">
      <li className="member-stage-chip">
        狀態：{DELIVERY_STAGE_TEXT[row.delivery_state] ?? row.delivery_state}
      </li>
      <li className={`member-stage-chip${row.accepted_at ? " member-stage-chip-ok" : ""}`}>
        已接受：{row.accepted_at ?? (deliveryUnknown ? "結果未知（待查原交付）" : "未提供")}
      </li>
      <li className={`member-stage-chip${row.delivered_at ? " member-stage-chip-ok" : ""}`}>
        已送達：{row.delivered_at ?? (deliveryUnknown ? "交付結果未知（待查原交付）" : "未送達")}
      </li>
      <li className={`member-stage-chip${row.read_at ? " member-stage-chip-ok" : ""}`}>
        {deliveredUnread ? "送達未讀（非失敗）" : `已讀：${row.read_at ?? (deliveryUnknown ? "未知" : "未讀")}`}
      </li>
    </ul>}
    {deliveryUnknown && row.delivery_id && !isMember && <div className="member-actions">
      {canReconcileDelivery && row.delivery_version
        ? <button type="button" disabled={disabled} onClick={() => void handleReconcileDelivery()}>查原交付</button>
        : <p>請洽交付作業員查詢原交付，請勿重送。</p>}
    </div>}
    {deliveryNotice && <p role="status">{deliveryNotice}</p>}
    <ReportEvidencePanel row={row} evidence={evidence} />
    <p>{ADOPTION[row.adoption_status]}・{EXECUTION[row.execution_status]}</p>
    {canViewOutcome && <ExecutionOutcomesPanel row={row} outcome={outcomes} onWorkspaceChanged={onWorkspaceChanged} showCommercial={!isMember} />}
    {row.follow_up_allowed === false && <p>來源已更新，無法用這份舊報告建立或續接服務案。</p>}
    {canFollowUp && <form className="lookup" onSubmit={(event) => {
      event.preventDefault();
      void handleOpenFollowUp();
    }}>
      <label>專業問題後續主旨<input value={followUpSubject} disabled={disabled}
        onChange={event => setFollowUpSubject(event.target.value)} /></label>
      <button type="submit" disabled={disabled || !followUpSubject.trim()}>建立／續接專業問題服務案</button>
      {followUpNotice && <p role="status">{followUpNotice}</p>}
    </form>}
    {canReportDiscrepancy && <form className="lookup" onSubmit={(event) => {
      event.preventDefault();
      if (discrepancyReason.trim()) {
        const selected = outcomes.selection;
        const statement = selected?.row === row && selected.purpose === "service" && selected.view.kind === "ready"
          ? selected.view.outcome : undefined;
        submitDiscrepancy({
          reason: discrepancyReason.trim(),
          ...(statement?.evidence_ref && statement.version
            ? { evidence_ref: statement.evidence_ref, evidence_version: statement.version } : {}),
        });
        setDiscrepancyReason("");
      }
    }}>
      <label>資料差異說明<input value={discrepancyReason} disabled={disabled}
        onChange={event => setDiscrepancyReason(event.target.value)} required /></label>
      <button type="submit" disabled={disabled || !discrepancyReason.trim()}>提出資料差異</button>
    </form>}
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
