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

// Runs one mutation against the shared, contract-keyed registry: registers it
// as pending (and marks the contract busy) BEFORE sending, not only once an
// unknown result comes back, so every entry point sharing this contract --
// including a remount of the very same entry -- sees the lock immediately and
// can never mint a second, distinct command while this one is in flight. Only
// this function (the original submission, or an explicit resend of the exact
// same command) may ever clear `pending`; a GET-driven reread never does.
async function runCommand(
  api: MemberPortfolioApi, contractId: string, command: Mutation,
  setPending: (command: Mutation | undefined) => void,
  setStale: (version: number) => void,
  setBusy: (busy: boolean) => void,
  setSettlement: (settlement: Settlement | undefined) => void,
): Promise<Outcome> {
  setBusy(true);
  setPending(command);
  // A brand-new attempt (the original submission, or an explicit resend)
  // supersedes whatever this contract last settled to -- it is about to be
  // replaced by THIS command's own outcome, whatever that turns out to be.
  setSettlement(undefined);
  const outcome = await send(api, contractId, command);
  setBusy(false);
  if (outcome.kind === "ok") {
    setPending(undefined);
    // A success proves the version this command's If-Match targeted is no
    // longer current -- any OTHER already-mounted view of this same contract
    // (a sibling entry point, or this one before it rereads) that still shows
    // that version must be locked until it verifiably reads a newer one. The
    // receipt here only speaks for this command's own target version; it is
    // not a claim about what the aggregate is now, which only a reread proves.
    // `setStale` itself ratchets against the registry's OWN current value at
    // the moment it actually runs (see `ContractSession.setStale`) -- never a
    // snapshot this call captured back when it started -- so a DIFFERENT,
    // slower command for the same contract that already raised the floor
    // higher in the meantime can never be pulled back down just because THIS
    // command's own target version happens to be lower.
    setStale(command.version);
    setSettlement({ command, outcome });
  } else if (outcome.kind === "conflict") {
    setPending(undefined);
    if (outcome.status === 412) setStale(command.version);
    setSettlement({ command, outcome });
  } else {
    setPending(command);
  }
  return outcome;
}

// Once a command has been definitively rejected (412) for a contract, the
// version it was rejected at never again counts as safe to edit from -- not
// just immediately after, but for as long as this screen holds state for the
// contract. `rejectedFloor` only ever ratchets up (on a new rejection); it is
// never cleared, so a later read that regresses back to or below it (a
// stale/lagged GET, not a real rollback -- versions never actually go
// backwards) is still caught, even across navigating away and reopening the
// same contract.
//
// `observedFloor` is a DIFFERENT, complementary floor: the highest version
// this session has plain-READ for the contract from ANY entry point (the
// withdrawable list, the main list, a workspace detail GET, or a post-command
// verification GET) -- not from a rejection. A version strictly BELOW it is
// provably a stale/lagging read (another read, somewhere, already saw
// something newer), even though no command was ever rejected at it; reading
// the exact observedFloor value again, by contrast, is not itself stale (it
// may simply be the unchanged current value), so this uses `<`, not `<=`.
function isLocked(rejectedFloor: number | undefined, observedFloor: number | undefined, version: number): boolean {
  if (rejectedFloor !== undefined && version <= rejectedFloor) return true;
  return observedFloor !== undefined && version < observedFloor;
}

type SessionState = {
  // Keyed by `slotKey(contractId, slot)` -- see the comment above `Slot` --
  // never by the bare contract id: a withdrawal and any other command kind
  // for the same contract are tracked, and resolved, completely
  // independently of one another.
  pendingBySlot: Record<string, Mutation>;
  busyBySlot: Record<string, boolean>;
  settlementBySlot: Record<string, Settlement>;
  // These three, by contrast, are genuinely about the shared aggregate
  // version itself (the CAS target every command kind competes over, and
  // every plain read observes) -- never about which kind of command produced
  // them -- so they stay keyed by the bare contract id, shared across slots.
  staleByContract: Record<string, number>;
  observedByContract: Record<string, number>;
  // The latest definitive, content-bearing read (not just a version number)
  // used to decide whether a settled WITHDRAWAL still holds as the CURRENT
  // authorization -- see `withdrawalMessage` in WithdrawalPanel -- keyed by
  // the highest floor it was last attempted against, so a genuinely newer
  // floor (observed through ANY entry point) reliably re-triggers a fresh
  // check instead of trusting a snapshot that predates it.
  verificationByContract: Record<string, { attemptedFloor: number; current: Workspace | undefined }>;
  // Incremented every time ANY command for this contract resolves with the
  // read-permission gate's own ambiguous 404 (see `readDenied` on `Outcome`)
  // -- regardless of which entry point's `execute()` closure happens to
  // receive it, and regardless of whether that closure's own component is
  // still mounted by the time the response arrives. A currently mounted
  // WorkspaceDetail for the SAME contract subscribes to this value (see the
  // effect in WorkspaceDetail below) so it can hide stale, now-inaccessible
  // content immediately -- not only the one instance that happened to
  // originate the command.
  readDeniedByContract: Record<string, number>;
};

const EMPTY_SESSION: SessionState = {
  pendingBySlot: {}, busyBySlot: {}, settlementBySlot: {},
  staleByContract: {}, observedByContract: {}, verificationByContract: {}, readDeniedByContract: {},
};

// This module's own entry (`#/entitlements`) is unmounted on every in-app
// navigation -- the shared App shell remounts the whole screen by React key on
// any route change, even back to the identical route. A command already in
// flight when that happens keeps running regardless (it belongs to the fetch
// promise, not to any React component instance), and must still be able to
// settle pending/stale/busy for whichever instance is live WHEN it settles --
// including a brand-new instance that only mounted after the command started.
// A plain useState snapshot copied once at mount time cannot do that: a
// mutation performed later by a since-unmounted instance's own `set*` closure
// updates this shared object, but a useState copy taken once has no way to
// learn about it. Exposing this as a proper external store (subscribe +
// snapshot, for useSyncExternalStore) instead means every mutation -- no
// matter which instance's closure performed it -- notifies every currently
// *subscribed* (i.e. currently mounted) instance, not just whichever instance
// happened to originate it.
class ContractSession {
  private state: SessionState = EMPTY_SESSION;
  private listeners = new Set<() => void>();
  // NOT part of `SessionState`/`patch` -- this never needs to trigger a
  // re-render by itself; it exists purely to let a verification GET's own
  // `.then`/`.catch` tell, once it finally resolves, whether a DIFFERENT,
  // later verification attempt for the same contract has since superseded
  // it (see `beginVerification`/`isCurrentVerification`, and the effect in
  // MemberPortfolioScreen that calls them). Shared on the session (not a
  // component-local ref) for the same reason every other registry here is:
  // the GET that started before a full-screen remount, and the one started
  // by the freshly mounted instance afterward, must be compared against the
  // SAME counter, not two unrelated ones that reset on every mount.
  private verificationGenerationByContract: Record<string, number> = {};

  snapshot = (): SessionState => this.state;
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private patch(updater: (state: SessionState) => SessionState) {
    this.state = updater(this.state);
    this.listeners.forEach((listener) => listener());
  }

  // `key` is a slot key (`slotKey(contractId, slot)`), not a bare contract id
  // -- see the comment above `Slot`.
  setPending(key: string, command: Mutation | undefined) {
    this.patch((prev) => {
      const next = { ...prev.pendingBySlot };
      if (command) next[key] = command; else delete next[key];
      return { ...prev, pendingBySlot: next };
    });
  }

  // Ratchets the contract's rejected/settled-version floor up to `version`;
  // a lower value is simply dropped, never lowering it -- exactly like
  // `recordVersion` below. This must never be a plain overwrite: `runCommand`
  // calls this with whatever version ITS OWN command targeted, and that call
  // can still be awaiting its response long after a DIFFERENT, faster command
  // for the same contract has already raised this floor higher (e.g. a real
  // 412 at a newer version). A plain overwrite would let that later-settling
  // but lower-versioned command silently pull an already-correct, higher
  // floor back down the moment its own (older) response finally arrives.
  setStale(contractId: string, version: number) {
    this.patch((prev) => {
      const floor = prev.staleByContract[contractId] ?? 0;
      if (version <= floor) return prev;
      return { ...prev, staleByContract: { ...prev.staleByContract, [contractId]: version } };
    });
  }

  // See the comment on `readDeniedByContract`. Returns the new count so a
  // caller whose OWN closure is still mounted (and about to call its own
  // `refresh()` directly anyway) can record that it has already "seen" this
  // exact occurrence -- see the `seenReadDenied` ref in WorkspaceDetail --
  // and so avoid a second, redundant refresh when the very state change this
  // call causes reaches that same instance through its subscribed props.
  markReadDenied(contractId: string): number {
    let next = 0;
    this.patch((prev) => {
      next = (prev.readDeniedByContract[contractId] ?? 0) + 1;
      return { ...prev, readDeniedByContract: { ...prev.readDeniedByContract, [contractId]: next } };
    });
    return next;
  }

  // Starts a new "latest verification attempt" for this contract and returns
  // its generation number; a later call for the SAME contract (from this
  // mount, a sibling entry point, or a brand-new mount after a full-screen
  // remount -- it makes no difference which) invalidates every earlier one.
  beginVerification(contractId: string): number {
    const next = (this.verificationGenerationByContract[contractId] ?? 0) + 1;
    this.verificationGenerationByContract[contractId] = next;
    return next;
  }

  // Whether `generation` (returned by an earlier `beginVerification` call for
  // this same contract) is still the latest one started. A verification GET
  // that finally resolves after losing this check is a stale/lagged response
  // -- possibly started before a full-screen remount, by a request whose own
  // effect-cleanup closure has long since run -- and must be dropped outright
  // rather than overwrite whatever a later, already-resolved attempt wrote.
  isCurrentVerification(contractId: string, generation: number): boolean {
    return this.verificationGenerationByContract[contractId] === generation;
  }

  setBusy(key: string, busy: boolean) {
    this.patch((prev) => {
      const next = { ...prev.busyBySlot };
      if (busy) next[key] = true; else delete next[key];
      return { ...prev, busyBySlot: next };
    });
  }

  // Ratchets the contract's observed-version floor up to `version`; a lower
  // (stale) observation is simply dropped, never lowering it. Safe to call
  // unconditionally from every plain read: a read that itself raises the
  // floor to exactly its own version is, by construction, never "behind
  // itself" (`version < max(priorFloor, version)` is only true when
  // `priorFloor` was already higher), so this never self-locks a fresh read.
  recordVersion(contractId: string, version: number) {
    this.patch((prev) => {
      const floor = prev.observedByContract[contractId] ?? 0;
      if (version <= floor) return prev;
      return { ...prev, observedByContract: { ...prev.observedByContract, [contractId]: version } };
    });
  }

  // `key` is a slot key, not a bare contract id -- see `setPending` above.
  setSettlement(key: string, settlement: Settlement | undefined) {
    this.patch((prev) => {
      const next = { ...prev.settlementBySlot };
      if (settlement) next[key] = settlement; else delete next[key];
      return { ...prev, settlementBySlot: next };
    });
  }

  setVerification(contractId: string, verification: { attemptedFloor: number; current: Workspace | undefined } | undefined) {
    this.patch((prev) => {
      const next = { ...prev.verificationByContract };
      if (verification) next[contractId] = verification; else delete next[contractId];
      return { ...prev, verificationByContract: next };
    });
  }
}

// Keyed by the `fetcher` function identity (stable for one login session, a
// fresh function for any new identity -- see authorizedFetch): persists
// registry state across a full-screen remount for the same session, while a
// different identity always starts from a fresh, empty entry: nothing to
// explicitly clear.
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
  const { pendingBySlot, staleByContract, busyBySlot, observedByContract, settlementBySlot, verificationByContract, readDeniedByContract } =
    useSyncExternalStore(session.subscribe, session.snapshot);
  // `key` is a slot key (`slotKey(contractId, slot)`) for pending/busy/
  // settlement -- a bare contract id for stale/observed/recordVersion, which
  // stay shared across slots (see the comment above `Slot`).
  const setPending = (key: string, command: Mutation | undefined) => session.setPending(key, command);
  const setStale = (contractId: string, version: number) => session.setStale(contractId, version);
  const setBusy = (key: string, busy: boolean) => session.setBusy(key, busy);
  const recordVersion = (contractId: string, version: number) => session.recordVersion(contractId, version);
  const setSettlement = (key: string, settlement: Settlement | undefined) => session.setSettlement(key, settlement);

  // Keeps re-checking the CURRENT authorization for every contract that just
  // settled a withdrawal "ok", as long as the session-wide observed-version
  // floor for that contract keeps advancing past what was last attempted --
  // e.g. a concurrent re-authorization landing (through the main list, the
  // withdrawable list, or a detail GET -- any entry point) after the first
  // check already ran and came back stale. Lives here (not inside
  // WithdrawalPanel) so it keeps running across WithdrawalPanel/WorkspaceDetail
  // toggling within this same screen -- the settlement that triggers it is
  // itself shared precisely so a reply is never lost just because the entry
  // point that submitted the command happens to be unmounted when it
  // arrives; the same must hold for this follow-up check. `verificationByContract`
  // is deliberately left out of the dependency array: this effect's own
  // writes to it must never retrigger itself at the SAME floor -- only a
  // genuinely higher `observedByContract` value (or a brand-new settlement)
  // may ever reopen it.
  useEffect(() => {
    // Nothing ever reads `verificationByContract` when WithdrawalPanel isn't
    // even rendered on this screen (it is the only consumer) -- skip the
    // extra round-trip entirely rather than fetch content nobody can show.
    // This also keeps a withdrawal submitted straight from WorkspaceDetail
    // (which only ever reports its OWN command outcome, never a "still
    // withdrawn?" claim) from unexpectedly consuming an extra GET.
    if (!showWithdrawal) return;
    Object.entries(settlementBySlot).forEach(([key, settlement]) => {
      if (settlement.outcome.kind !== "ok" || !isWithdrawal(settlement.command)) return;
      const contractId = contractOfSlotKey(key);
      const requiredFloor = Math.max(settlement.outcome.version, settlement.command.version, observedByContract[contractId] ?? 0);
      const existing = verificationByContract[contractId];
      // Skip re-fetching when EITHER the last attempt already reached at
      // least this floor (whether it succeeded or not -- a failed/stale
      // attempt must wait for a genuinely higher floor, never retry forever
      // against an unchanged one), OR -- the common case right after a
      // successful fetch -- that fetch's own content already satisfies the
      // floor it just (via `recordVersion` below) raised. Without this
      // second check, the very GET that discovers a newer version would
      // immediately re-trigger itself for that newer version, even though
      // its own already-fetched `current` already covers it.
      if ((existing?.attemptedFloor ?? -1) >= requiredFloor || (existing?.current?.version ?? -1) >= requiredFloor) return;
      // `generation` (shared on the session, not a local `let`/ref -- see
      // `beginVerification`'s own doc comment) is what actually discards a
      // stale response: a `return () => {...}` here would be the forEach
      // callback's own return value, which forEach always ignores -- it is
      // NOT this effect's cleanup, so it would never run, and every overlapping
      // GET (including one started before a full-screen remount, by an
      // instance that no longer exists) would otherwise unconditionally
      // overwrite whatever a later, already-resolved attempt wrote, with no
      // way to tell a stale response apart from a fresh one.
      const generation = session.beginVerification(contractId);
      api.get(contractId).then(
        (current) => {
          if (!session.isCurrentVerification(contractId, generation)) return;
          recordVersion(contractId, current.version);
          session.setVerification(contractId, { attemptedFloor: requiredFloor, current });
        },
        () => {
          if (!session.isCurrentVerification(contractId, generation)) return;
          session.setVerification(contractId, { attemptedFloor: requiredFloor, current: verificationByContract[contractId]?.current });
        },
      );
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showWithdrawal, settlementBySlot, observedByContract]);

  // The main contract list is a plain read like any other: every successful
  // load must feed this session's per-contract observed-version floor too
  // (previously it never did), the same as the withdrawable list and a
  // workspace detail GET already do. Without this, a version this list
  // already shows -- e.g. a re-authorization landing after an earlier
  // command's response was lost -- stays invisible to the floor, letting a
  // stale snapshot taken elsewhere pass as "fresh enough" when it is not.
  const read = useMemo(() => () => api.list(cursor), [api, cursor]);
  const [page, refreshPage] = useMemberResource(read, (data) => {
    data.items.forEach((item) => recordVersion(item.contract_id, item.version));
  });

  // A pending command's contract need not still appear in either list -- an
  // entitlement can be suspended (or the authorization withdrawn) after the
  // command was submitted but before its result was known, removing the row
  // from both the main contract list and WithdrawalPanel's own withdrawable
  // list. Without its own entry point here, that command's resendable key
  // would have nowhere left to be queried from at all. This never preloads
  // the (possibly now-inaccessible) workspace detail; it only ever offers to
  // resend the exact same stored command.
  const visibleContractIds = page.kind === "ready" ? new Set(page.data.items.map((item) => item.contract_id)) : null;
  // Each entry is its own slot key -- a withdrawal and a non-withdrawal
  // command for the SAME contract that are BOTH orphaned appear as two
  // independent entries here, each with its own resend, never merged.
  const orphanedPending = visibleContractIds
    ? Object.entries(pendingBySlot).filter(([key]) => !visibleContractIds.has(contractOfSlotKey(key)))
    : [];

  // Once resolved here, the orphaned entry's own `<li>` would otherwise vanish
  // the instant `pendingBySlot` drops this slot -- discarding the receipt
  // before anyone ever sees it. This keeps the resend's own outcome (a
  // settled version, or an explicit conflict) visible even after that, until
  // the contract becomes reachable through a normal list again (at which
  // point its own entry points take back over). Keyed by slot key for the
  // same reason `orphanedPending` is.
  const [orphanResults, setOrphanResults] = useState<Record<string, { kind: "ok" | "conflict"; text: string }>>({});
  useEffect(() => {
    if (page.kind !== "ready") return;
    const visible = new Set(page.data.items.map((item) => item.contract_id));
    setOrphanResults((prev) => {
      const next = Object.fromEntries(Object.entries(prev).filter(([key]) => !visible.has(contractOfSlotKey(key))));
      return Object.keys(next).length === Object.keys(prev).length ? prev : next;
    });
  }, [page]);
  const resolvedOrphans = visibleContractIds
    ? Object.entries(orphanResults).filter(([key]) => !visibleContractIds.has(contractOfSlotKey(key)) && !pendingBySlot[key])
    : [];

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
  const withdrawalPendingByContract = narrowToSlot(pendingBySlot, "withdrawal");
  const withdrawalBusyByContract = narrowToSlot(busyBySlot, "withdrawal");
  const withdrawalSettlementByContract = narrowToSlot(settlementBySlot, "withdrawal");
  const setWithdrawalPending = (contractId: string, command: Mutation | undefined) => setPending(slotKey(contractId, "withdrawal"), command);
  const setWithdrawalBusy = (contractId: string, busy: boolean) => setBusy(slotKey(contractId, "withdrawal"), busy);
  const setWithdrawalSettlement = (contractId: string, settlement: Settlement | undefined) => setSettlement(slotKey(contractId, "withdrawal"), settlement);

  return <section className="member-workspace" id="ux4-12" aria-labelledby="member-workspace-heading">
    <h1 id="member-workspace-heading">會員專屬 Portfolio</h1>
    {contract
      ? <WorkspaceDetail key={contract} api={api} contract={contract} onBack={() => { setContract(null); refreshPage(); }}
          actionPending={pendingBySlot[slotKey(contract, "action")]} actionBusy={!!busyBySlot[slotKey(contract, "action")]}
          withdrawalPending={pendingBySlot[slotKey(contract, "withdrawal")]} withdrawalBusy={!!busyBySlot[slotKey(contract, "withdrawal")]}
          actionSettlement={settlementBySlot[slotKey(contract, "action")]} withdrawalSettlement={settlementBySlot[slotKey(contract, "withdrawal")]}
          readDeniedSignal={readDeniedByContract[contract]} markReadDenied={() => session.markReadDenied(contract)}
          stale={staleByContract[contract]} observedVersion={observedByContract[contract]}
          setActionPending={(command) => setPending(slotKey(contract, "action"), command)}
          setActionBusy={(busy) => setBusy(slotKey(contract, "action"), busy)}
          setActionSettlement={(settlement) => setSettlement(slotKey(contract, "action"), settlement)}
          setWithdrawalPending={(command) => setWithdrawalPending(contract, command)}
          setWithdrawalBusy={(busy) => setWithdrawalBusy(contract, busy)}
          setWithdrawalSettlement={(settlement) => setWithdrawalSettlement(contract, settlement)}
          setStale={(version) => setStale(contract, version)} recordVersion={(version) => recordVersion(contract, version)} />
      : <>
        {(orphanedPending.length > 0 || resolvedOrphans.length > 0) && <section aria-labelledby="member-unresolved-heading">
          <h2 id="member-unresolved-heading">尚待查明的命令結果</h2>
          <ul>
            {orphanedPending.map(([key, command]) => {
              const contractId = contractOfSlotKey(key);
              return <li key={key}>
                <OrphanedCommand
                  api={api} contractId={contractId} command={command}
                  busy={!!busyBySlot[key]}
                  setPending={(next) => setPending(key, next)}
                  setStale={(version) => setStale(contractId, version)}
                  setBusy={(busy) => setBusy(key, busy)}
                  setSettlement={(settlement) => setSettlement(key, settlement)}
                  onResolved={(result) => {
                    setOrphanResults((prev) => ({ ...prev, [key]: result }));
                    refreshPage();
                  }}
                />
              </li>;
            })}
            {resolvedOrphans.map(([key, result]) => <li key={key}>
              <p role={result.kind === "conflict" ? "alert" : "status"}>契約 {contractOfSlotKey(key)}：{result.text}</p>
            </li>)}
          </ul>
        </section>}
        {showWithdrawal && <WithdrawalPanel api={api} onWithdrawn={refreshPage}
          pendingByContract={withdrawalPendingByContract} staleByContract={staleByContract} busyByContract={withdrawalBusyByContract}
          observedByContract={observedByContract} settlementByContract={withdrawalSettlementByContract} verificationByContract={verificationByContract}
          setPending={setWithdrawalPending} setStale={setStale} setBusy={setWithdrawalBusy} recordVersion={recordVersion} setSettlement={setWithdrawalSettlement} />}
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
function OrphanedCommand({ api, contractId, command, busy, setPending, setStale, setBusy, setSettlement, onResolved }: {
  api: MemberPortfolioApi; contractId: string; command: Mutation; busy: boolean;
  setPending: (command: Mutation | undefined) => void; setStale: (version: number) => void;
  setBusy: (busy: boolean) => void; setSettlement: (settlement: Settlement | undefined) => void;
  onResolved: (result: { kind: "ok" | "conflict"; text: string }) => void;
}) {
  async function resend() {
    const outcome = await runCommand(api, contractId, command, setPending, setStale, setBusy, setSettlement);
    if (outcome.kind === "ok") {
      onResolved({ kind: "ok", text: `原請求本身已於版本 ${outcome.version} 生效（可能為先前已送達、現在才重新確認的結果）。` });
    } else if (outcome.kind === "conflict") {
      onResolved({ kind: "conflict", text: outcome.message });
    }
  }

  return busy
    ? <p role="status">契約 {contractId} 送出中，請稍候…</p>
    : <>
      <p role="alert">契約 {contractId}{isWithdrawal(command) ? "的撤回" : "的操作"}命令結果尚無法確認；此契約目前已不在清單中，可直接重送原請求查明。</p>
      <button onClick={() => void resend()}>重送原請求</button>
    </>;
}

// `pendingByContract`/`busyByContract`/`settlementByContract` here are
// already narrowed to the withdrawal slot ONLY (see `narrowToSlot` in
// MemberPortfolioScreen) -- any unresolved, non-withdrawal command for the
// same contract (e.g. a grant or adoption report left pending by
// WorkspaceDetail) is invisible here by construction, so it can never block
// or be confused with an independent withdrawal through this panel.
function WithdrawalPanel({ api, onWithdrawn, pendingByContract, staleByContract, busyByContract, observedByContract, settlementByContract, verificationByContract, setPending, setStale, setBusy, recordVersion, setSettlement }: {
  api: MemberPortfolioApi; onWithdrawn: () => void;
  pendingByContract: Record<string, Mutation>; staleByContract: Record<string, number>; busyByContract: Record<string, boolean>;
  observedByContract: Record<string, number>;
  settlementByContract: Record<string, Settlement>;
  verificationByContract: Record<string, { attemptedFloor: number; current: Workspace | undefined }>;
  setPending: (contractId: string, command: Mutation | undefined) => void;
  setStale: (contractId: string, version: number) => void;
  recordVersion: (contractId: string, version: number) => void;
  setSettlement: (contractId: string, settlement: Settlement | undefined) => void;
  setBusy: (contractId: string, busy: boolean) => void;
}) {
  type Selected = { row: WithdrawableAuthorization; key: string; policy: Pick<WithdrawalPage, "policy_version" | "policy_sha256"> };
  const [cursor, setCursor] = useState<string>();
  const [selected, setSelected] = useState<Selected>();
  const load = useMemo(() => () => api.listWithdrawable(cursor), [api, cursor]);
  const [view, refresh] = useMemberResource(load, (data) => {
    data.items.forEach((row) => recordVersion(row.contract_id, row.version));
  });

  // A withdrawal's success receipt only proves what the command itself did,
  // possibly in the past (an idempotent replay of an already-applied
  // withdrawal) at the version it settled at -- never, by itself, proof of
  // the CURRENT authorization. A later, independent re-grant can have landed
  // since; only a FRESH read -- verifiably at or after BOTH this command's
  // own settled version AND the highest version observed anywhere in this
  // session for this contract (e.g. a list already showing a newer re-grant)
  // -- may be described as the data authorization right now. A failed read,
  // or one that comes back older than either of those (a lagging/stale
  // snapshot, not a real rollback -- versions never actually go backwards,
  // and a stale read can coincidentally match this command's own settled
  // version while still predating other, already known writes), proves
  // nothing about the current authorization either way: it reports only this
  // command's own historical outcome, never a guess dressed up as
  // "撤回/未撤回". Computed fresh on every render from live state -- never
  // cached as a string -- so a later floor advance (see the effect above)
  // immediately corrects what is shown, instead of a one-shot snapshot
  // quietly going stale underneath an unchanged banner.
  function withdrawalMessage(contractId: string): { error: boolean; text: string } | undefined {
    const settlement = settlementByContract[contractId];
    if (!settlement || !isWithdrawal(settlement.command)) return undefined;
    if (settlement.outcome.kind === "conflict") {
      return { error: true, text: "無法依原版本撤回，請核對重新載入的授權。" };
    }
    const settledVersion = settlement.outcome.version;
    const requiredFloor = Math.max(settledVersion, settlement.command.version, observedByContract[contractId] ?? 0);
    const current = verificationByContract[contractId]?.current;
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
    const outcome = await runCommand(
      api, contractId, command,
      (next) => setPending(contractId, next), (version) => setStale(contractId, version),
      (busy) => setBusy(contractId, busy), (settlement) => setSettlement(contractId, settlement),
    );
    // runCommand itself already recorded the settlement (ok or conflict) in
    // the shared registry -- that is what survives even if THIS panel is
    // unmounted before the response arrives (e.g. the user opened a
    // different contract's detail in the meantime). Only the side effects
    // specific to a withdrawal having been submitted belong here.
    if (outcome.kind === "ok" || outcome.kind === "conflict") {
      setSelected(undefined);
      refresh();
      if (outcome.kind === "ok") onWithdrawn();
    }
  }

  return <section className="member-workspace" aria-labelledby="member-withdrawal-heading">
    <h2 id="member-withdrawal-heading">撤回本人資料授權</h2>
    {Object.keys(settlementByContract).map((contractId) => {
      const message = withdrawalMessage(contractId);
      return message && <p key={contractId} role={message.error ? "alert" : "status"}>{message.text}</p>;
    })}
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

// A command's own shared settlement -- never derived from this mount's own
// local state -- reported in a uniform way regardless of which command kind
// (authorization, source bind, adoption report) it was. Unlike the local
// `result` state below (which only ever exists in the exact mount whose own
// `execute()` ran it), this reads straight from the registry every render,
// so it keeps reporting the right thing even in a mount that never itself
// submitted or awaited the command -- a fresh reopen of the same contract,
// or a brand-new instance after a full-screen remount, whose own component
// state has no memory of it at all.
function commandMessage(settlement: Settlement | undefined): { kind: "error" | "ok"; text: string } | undefined {
  if (!settlement) return undefined;
  if (settlement.outcome.kind === "conflict") return { kind: "error", text: settlement.outcome.message };
  return { kind: "ok", text: `本次命令本身已於版本 ${settlement.outcome.version} 生效（可能為先前已送達、現在才重新確認的結果）。` };
}

function WorkspaceDetail({
  api, contract, onBack, actionPending, actionBusy, withdrawalPending, withdrawalBusy,
  actionSettlement, withdrawalSettlement, readDeniedSignal, markReadDenied, stale, observedVersion,
  setActionPending, setActionBusy, setActionSettlement, setWithdrawalPending, setWithdrawalBusy, setWithdrawalSettlement,
  setStale, recordVersion,
}: {
  api: MemberPortfolioApi; contract: string; onBack: () => void;
  // Split by slot (see the comment above `Slot`): WorkspaceContent's own
  // "撤回資料授權" button submits a withdrawal just as much as any of its
  // other buttons submit a non-withdrawal command, and -- independently --
  // the self-service withdrawal entry (WithdrawalPanel) may have its own
  // withdrawal in flight for this very contract. Both must be visible here
  // (so this page locks/shows "送出中" for either one), but each is tracked,
  // and resolved, through its own dedicated pair of setters so neither can
  // overwrite or misdirect the other.
  actionPending: Mutation | undefined; actionBusy: boolean;
  withdrawalPending: Mutation | undefined; withdrawalBusy: boolean;
  actionSettlement: Settlement | undefined; withdrawalSettlement: Settlement | undefined;
  // Bumped on the shared registry every time ANY command for this contract --
  // from THIS mount's own `execute()`, or one submitted earlier by a
  // since-unmounted instance (e.g. before a full-screen remount) -- resolves
  // with the read-permission gate's own ambiguous 404 (see `readDenied` on
  // `Outcome`). A change (not merely a defined value -- see the effect below)
  // means THIS mount must immediately refresh and hide stale content, even
  // though it never itself submitted that exact command.
  readDeniedSignal: number | undefined; markReadDenied: () => number;
  stale: number | undefined; observedVersion: number | undefined;
  setActionPending: (command: Mutation | undefined) => void; setActionBusy: (busy: boolean) => void;
  setActionSettlement: (settlement: Settlement | undefined) => void;
  setWithdrawalPending: (command: Mutation | undefined) => void; setWithdrawalBusy: (busy: boolean) => void;
  setWithdrawalSettlement: (settlement: Settlement | undefined) => void;
  setStale: (version: number) => void; recordVersion: (version: number) => void;
}) {
  const read = useMemo(() => () => api.get(contract), [api, contract]);
  const [view, refresh] = useMemberResource(read, (data) => recordVersion(data.version));
  // A one-shot confirmation/conflict banner for whatever THIS mount's own
  // execute() just resolved. It is intentionally not derived from `pending` --
  // `pending` (and `busy`) already render their own persistent banners below,
  // sourced from the shared registry so they survive even a remount of this
  // very component (reopening the same contract, or a full-screen navigation).
  const [result, setResult] = useState<{ kind: "error" | "ok"; text: string } | undefined>();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);

  // Only a readDenied signal that CHANGES while this instance is mounted
  // must trigger its own extra refresh here -- the value this instance
  // already saw as of its own first render (whatever it was, even already
  // defined from an earlier denial) is accounted for by this mount's own
  // normal initial GET, and must not cause a second, redundant one.
  const seenReadDenied = useRef(readDeniedSignal);
  useEffect(() => {
    if (readDeniedSignal !== undefined && readDeniedSignal !== seenReadDenied.current) {
      seenReadDenied.current = readDeniedSignal;
      refresh();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [readDeniedSignal]);

  // This page can submit either kind of command (a plain "撤回資料授權"
  // button is one of WorkspaceContent's own actions); route each submission
  // to its own slot's setters based on what it actually is, decided fresh
  // for every command -- never which slot happened to be active before.
  const pending = actionPending ?? withdrawalPending;
  const busy = actionBusy || withdrawalBusy;

  const execute = async (command: Mutation) => {
    setResult(undefined);
    const [setPending, setBusy, setSettlement] = isWithdrawal(command)
      ? [setWithdrawalPending, setWithdrawalBusy, setWithdrawalSettlement]
      : [setActionPending, setActionBusy, setActionSettlement];
    const outcome = await runCommand(api, contract, command, setPending, setStale, setBusy, setSettlement);
    if (outcome.kind === "ok") {
      setResult({ kind: "ok", text: "已儲存。" });
      refresh();
    } else if (outcome.kind === "conflict") {
      setResult({ kind: "error", text: outcome.message });
      if ([412, 403, 404].includes(outcome.status)) refresh();
    } else {
      setResult({ kind: "error", text: UNKNOWN_RESULT_TEXT });
      // A `readDenied` unknown is ambiguous for the COMMAND (never treated as
      // its rejection -- `pending` above stays exactly as resendable as any
      // other unknown), but it is definitive for READING: this principal
      // cannot currently read the workspace. Stale "ready" content from
      // before must not keep rendering as current until the user happens to
      // click a separate manual reread -- this refresh is what flips `view`
      // to its own 403/404 state and clears it immediately. `markReadDenied`
      // additionally notifies the SHARED registry -- see its own doc comment
      // -- so a DIFFERENT, currently mounted instance for this same contract
      // (one that never itself called `execute()`, e.g. because this exact
      // resend was submitted by an instance that has since been unmounted by
      // a full-screen navigation) clears its own stale content too, instead
      // of waiting for the user to notice and click a manual reread.
      if (outcome.readDenied) { seenReadDenied.current = markReadDenied(); refresh(); }
    }
  };

  const locked = view.kind === "ready" && isLocked(stale, observedVersion, view.data.version);
  // The shared settlement for whichever slot's command most recently
  // resolved -- surfaced only once this mount's own `result` has nothing to
  // say (an in-progress submission or a definitive result observed by THIS
  // mount's own `execute()` always takes priority over a shared, possibly
  // stale-looking settlement) and neither slot is still pending. Two
  // independent commands (an action AND a withdrawal) can legitimately both
  // be settled for the same contract at once -- each gets its own banner.
  const settlementMessages = !busy && !actionPending && !withdrawalPending && !result
    ? [actionSettlement, withdrawalSettlement].map(commandMessage).filter((message): message is NonNullable<typeof message> => !!message)
    : [];

  return <div className="member-workspace">
    <button onClick={onBack} className="member-back" disabled={busy}>返回契約清單</button>
    <h2 tabIndex={-1} ref={heading}>契約 {contract}</h2>
    {busy && <p role="status">送出中，請稍候…</p>}
    {/* `pending` (an unresolved command, from THIS mount or any earlier one for
        this contract) is the one and only source of the unknown-result banner --
        never a GET reread, however convincing the data it shows looks. */}
    {!busy && pending && <>
      <p role="alert">{UNKNOWN_RESULT_TEXT}</p>
      <div className="member-actions">
        <button onClick={() => void execute(pending)}>重送原請求</button>
        <button onClick={refresh}>重讀資料</button>
      </div>
    </>}
    {!busy && !pending && result && <p role={result.kind === "error" ? "alert" : "status"}>{result.text}
      {locked && <> <button onClick={refresh}>重新讀取最新版本</button></>}
    </p>}
    {/* Whichever command(s) last settled for this contract, reported from the
        SHARED registry -- this is what lets a mount that never itself ran
        `execute()` (a fresh reopen, or a brand-new instance after a
        full-screen remount) still show the command's own success version or
        explicit rejection, instead of rendering nothing at all just because
        its own local `result` state has no memory of it. */}
    {settlementMessages.length > 0
      ? settlementMessages.map((message, index) => <p key={index} role={message.kind === "error" ? "alert" : "status"}>{message.text}
          {locked && <> <button onClick={refresh}>重新讀取最新版本</button></>}
        </p>)
      // A persisted lock with no settlement to explain it (e.g. this mount's
      // OWN earlier 412, before `result` itself reset) must keep showing the
      // reread path.
      : (!busy && !pending && !result && locked &&
          <p role="alert">工作區已更新。請重新讀取最新版本後再送出。 <button onClick={refresh}>重新讀取最新版本</button></p>)}
    {view.kind === "loading" && <p role="status">載入工作區…</p>}
    {view.kind === "failed" && <p role="alert">{loadError(view.error)} <button onClick={refresh}>重試</button></p>}
    {view.kind === "ready" && <WorkspaceContent
      key={view.data.version}
      data={view.data}
      disabled={busy || !!pending || locked}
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
