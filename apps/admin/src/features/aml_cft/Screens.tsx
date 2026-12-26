import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ActionError, describe, type ScreenProps } from "../../screens/common";
import { idempotencyKey, navigate, routeParam, useViewState } from "../../shell/runtime";
import { AmlCaseDetail } from "./AmlWorkbench";
import { OfficerActionForm } from "./CaseForms";
import { CheckStatusPanel } from "./CheckStatusPanel";
import { useCaseDraft } from "./caseDraft";
import { canCite } from "./EvidenceSelection";
import { FilingWorkbench, filingReader, type FilingMemory } from "./FilingWorkbench";
import { RestrictedLists, listMemory } from "./RestrictedLists";
import { FetchM04Api, M04ApiError, type CaseSnapshot, type Versioned } from "./api";
import { REFUSAL_TEXT, RISK_LABEL } from "./labels";
import type { ActionDetail, AmlCase, AmlCaseInvestigation, BusinessClearance, DecisionDetail, InvestigationAction, ReviewAction,
  ViewState } from "./types";
import { failedState, isAllowed, type Conflict } from "./viewState";
import "./styles.css";

export function AmlQueueScreen({ fetcher, identity }: ScreenProps) {
  const api = useMemo(() => new FetchM04Api("/api/v1", fetcher), [fetcher]);
  const roles = identity?.roles ?? [];
  const restricted = roles.includes("aml_officer") || roles.includes("aml_supervisor")
    || (roles.includes("internal_auditor") && !roles.includes("platform_admin"));
  return restricted ? <RestrictedLists key={identity?.key} api={api} identity={identity} session={identity ?? fetcher} />
    : <CheckStatusPanel api={api} />;
}

type Comparison = Pick<AmlCase, "tenant_id" | "id" | "application_id" | "customer_id" | "version" | "risk_level">
  & { actionCount: number };

type CaseCommand = {
  readonly original: Comparison;
  readonly evidenceIds: readonly string[];
  readonly send: () => Promise<Versioned<AmlCase | BusinessClearance>>;
} & (
  | { operation: "add_aml_case_action"; action: InvestigationAction; expectedState: AmlCase["state"] }
  | { operation: "decide_aml_case"; expectedDecision: BusinessClearance["decision"] }
);

function matchesReceipt(command: CaseCommand, receipt: AmlCase | BusinessClearance) {
  const original = command.original;
  if (typeof receipt?.id !== "string" || !receipt.id || receipt.tenant_id !== original.tenant_id
    || receipt.application_id !== original.application_id || receipt.customer_id !== original.customer_id
    || !Number.isSafeInteger(receipt.version) || receipt.version < 1) return false;
  if (command.operation === "add_aml_case_action") {
    // The service increments once under CAS and includes the note even without history.
    // A linked review is a new case. The decided case it came from keeps its version.
    const review = command.action === "open_related_review";
    return (review ? receipt.id !== original.id && receipt.version === 1
      : receipt.id === original.id && receipt.version === original.version + 1)
      && "state" in receipt && receipt.state === command.expectedState
      && Array.isArray(receipt.restricted_evidence_ids) && command.evidenceIds.every(id => receipt.restricted_evidence_ids.includes(id));
  }
  return "decision" in receipt && receipt.decision === command.expectedDecision;
}

const RESOLVED = ["cleared", "rejected", "closed"];
const ACTIVE_ACTIONS: InvestigationAction[] = ["record_investigation", "request_edd", "request_information", "escalate"];

function offered(item: AmlCaseInvestigation, command: CaseCommand) {
  return command.operation === "add_aml_case_action" ? !!item.available_case_actions?.includes(command.action)
    : isAllowed(item.allowed_actions, command.operation);
}

type CaseAuthority = Pick<AmlCase, "version" | "allowed_actions"> & { state?: AmlCase["state"]; evidenceAvailable: boolean };

function authorityFor(item: AmlCaseInvestigation, recovery?: Recovery): CaseAuthority {
  const { version, state, allowed_actions } = item;
  return { version, state, allowed_actions,
    evidenceAvailable: recovery?.kind !== "unknown" || canCite(item, recovery.command.evidenceIds) };
}

function canReplay(item: CaseAuthority, command: CaseCommand) {
  // Resolved cases offer no new actions. The server still authorizes receipt lookup.
  return item.evidenceAvailable && (!!item.state && RESOLVED.includes(item.state) || isAllowed(item.allowed_actions, command.operation));
}

type CaseVersion = Pick<AmlCase, "tenant_id" | "version">;
type CaseView = Exclude<ViewState<AmlCaseInvestigation>, { kind: "conflict" }> | Conflict<Comparison> | { kind: "waiting"; value: CaseVersion }
  | { kind: "missingEvidence" }
  | { kind: "incomplete"; value: CaseVersion & { allowed_actions?: string[] } }
  | { kind: "unavailable"; olderVersion?: number; constraint?: CaseAuthority };
type Recovery = Conflict<Comparison> | { kind: "unknown"; command: CaseCommand };
type CaseMemory = { tenant?: string; floor: number; authority?: CaseAuthority; recovery?: Recovery; filing: FilingMemory };

// App retains identity objects across routes and memoizes the authorized fetcher
// for a cookie session. No case data goes into browser storage.
const sessions = new WeakMap<object, Map<string, CaseMemory>>();

function hasSubject(item: CaseSnapshot) {
  return !!(item.tenant_id && item.application_id && item.customer_id);
}

function checkedCase(snapshot: CaseSnapshot, id: string, memory: CaseMemory): CaseView {
  const { tenant, floor, recovery } = memory;
  if (snapshot.id !== id || (tenant && snapshot.tenant_id !== tenant) || !Number.isSafeInteger(snapshot.version)
    || snapshot.version < 1) return { kind: "denied" };
  const original = recovery?.kind === "unknown" ? recovery.command.original : recovery?.value;
  if (original && (snapshot.application_id !== original.application_id || snapshot.customer_id !== original.customer_id
    || snapshot.tenant_id !== original.tenant_id)) return { kind: "denied" };
  // A case with no restricted references needs no previews. Never substitute
  // empty history or reuse previously authorized evidence for a partial GET.
  const { actions, screenings, third_party_payments, tenant_id, version } = snapshot;
  const previews = snapshot.evidence_previews ?? (snapshot.restricted_evidence_ids?.length === 0 ? [] : undefined);
  if (!Array.isArray(actions) || !Array.isArray(screenings) || !Array.isArray(third_party_payments)
    || !Array.isArray(snapshot.allowed_actions) || !Array.isArray(snapshot.restricted_evidence_ids) || !Array.isArray(previews)) {
    const allowed_actions = Array.isArray(snapshot.allowed_actions) ? snapshot.allowed_actions : undefined;
    return { kind: "incomplete", value: { tenant_id, version, allowed_actions } };
  }
  const value: AmlCaseInvestigation = {
    ...snapshot, actions, screenings, third_party_payments, evidence_previews: previews,
    policy_status: snapshot.policy_status ?? "TBD",
    // An older response names no actions. Withdrawn permission always wins over the list.
    available_case_actions: RESOLVED.includes(snapshot.state) ? snapshot.available_case_actions ?? []
      : isAllowed(snapshot.allowed_actions, "add_aml_case_action") ? snapshot.available_case_actions ?? ACTIVE_ACTIONS : [],
  };
  // A worklist summary without ownership can show the empty, read-only shell
  // only. It cannot authorize evidence, recovery, or an operation.
  if (!hasSubject(value) && (recovery || actions.length || screenings.length || third_party_payments.length
    || previews.length || value.restricted_evidence_ids.length || value.customer_submission)) return { kind: "denied" };
  // An authorized lookup of the original key remains possible on a lagging read.
  if (recovery?.kind === "unknown") {
    if (version < floor) return {
      kind: "unavailable", olderVersion: version,
      constraint: authorityFor(value, recovery),
    };
    return { kind: "ready", value };
  }
  if (!recovery) return version < floor ? { kind: "waiting", value: { tenant_id, version } } : { kind: "ready", value };
  if (version <= recovery.value.version || version < floor) {
    return { ...recovery, currentVersion: floor > recovery.value.version ? floor : null,
      message: "重讀尚未取得最新版本，請稍後再試。" };
  }
  const before = recovery.value;
  return {
    kind: "stale", value,
    message: `原送出版本 ${before.version}，目前版本 ${value.version}。`
      + `風險等級 ${RISK_LABEL[before.risk_level]} → ${RISK_LABEL[value.risk_level]}，`
      + `處理紀錄 ${before.actionCount} → ${value.actions.length} 筆。請檢視新版內容後確認。`,
  };
}

export function AmlCaseScreen({ path, template, fetcher, identity }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM04Api("/api/v1", fetcher), [fetcher]);
  const session = identity ?? fetcher;
  const [memory] = useState<CaseMemory>(() => (id && sessions.get(session)?.get(id)) || { floor: 0, filing: {} });
  const lists = listMemory(session);
  const [filing, setFiling] = useState(lists.opened?.id === id && !!lists.opened?.filing);
  const [recovery, setRecovery] = useState(memory.recovery);
  const draft = useCaseDraft(`aml:${id}`);
  const active = useRef(false);
  useLayoutEffect(() => {
    active.current = true;
    if (id) {
      const cases = sessions.get(session) ?? new Map<string, CaseMemory>();
      cases.set(id, memory);
      sessions.set(session, cases);
    }
    return () => { active.current = false; };
  }, [id, session, memory]);
  const remember = (next?: Recovery) => {
    memory.recovery = next;
    setRecovery(next);
  };
  const [pending, setPending] = useState(false);
  // Re-entry already performs a GET. On the submitting screen require a
  // lookup before offering a separate, explicit same-key replay.
  const [needsLookup, setNeedsLookup] = useState(false);
  const [message, setMessage] = useState("");
  const [readError, setReadError] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [state, reload, setState] = useViewState<CaseView>(
    () => id ? api.getCase(id).then(({ value }) => checkedCase(value, id, memory))
      .catch((failure) => failedState<AmlCaseInvestigation>(failure))
      : Promise.resolve({ kind: "empty", message: "請由工作佇列選擇一筆案件。" }),
    { kind: "loading" }, [api, id],
  );
  // Commit version hints only from live reads. A GET 412 can raise the
  // comparison floor, but cannot supply a snapshot for confirmation.
  const noteVersion = useCallback((version?: number | null) => {
    if (active.current && typeof version === "number" && Number.isSafeInteger(version)) {
      memory.floor = Math.max(memory.floor, version);
    }
  }, [memory]);
  useLayoutEffect(() => {
    if (state.kind === "denied") {
      // Keep the pending command and version floor. Only a complete, current
      // read can grant replay authority again after access was denied.
      delete memory.authority;
      draft.discard();
      return;
    }
    if (state.kind === "ready" || state.kind === "stale" || state.kind === "waiting" || state.kind === "incomplete") {
      if (!state.value.tenant_id || (state.kind === "ready" && !hasSubject(state.value))) return;
      memory.tenant = state.value.tenant_id;
      noteVersion(state.value.version);
    }
    // A 412 can advance the floor without returning any permissions. Track
    // restrictions by their own version, even between the last GET and that floor.
    const previous = memory.authority;
    if (state.kind === "ready" || state.kind === "stale") {
      memory.authority = authorityFor(state.value, memory.recovery);
    } else {
      const limit = state.kind === "incomplete" ? state.value
        : state.kind === "unavailable" ? state.constraint : undefined;
      // Neither partial nor lagging reads may reinstate a revoked operation.
      if (limit?.allowed_actions && limit.version >= (previous?.version ?? 0)) {
        const allowed = limit.allowed_actions;
        memory.authority = {
          version: limit.version,
          allowed_actions: previous?.allowed_actions.filter(action => allowed.includes(action)) ?? [],
          evidenceAvailable: !!previous?.evidenceAvailable && "evidenceAvailable" in limit && limit.evidenceAvailable,
        };
      }
    }
    if (state.kind === "error" && state.problem.status === 412) noteVersion(state.problem.current_version);
    if (state.kind === "conflict") noteVersion(state.currentVersion);
  }, [state, memory, noteVersion]);
  const missingSubject = state.kind === "ready" && !hasSubject(state.value);
  const retry = (state.kind === "ready" || state.kind === "unavailable") && recovery?.kind === "unknown" ? recovery.command : null;
  const replayAllowed = !!retry && !needsLookup && (state.kind === "ready" ? canReplay(authorityFor(state.value, recovery), retry)
    : state.kind === "unavailable" && !!memory.authority && canReplay(memory.authority, retry)
      && (!state.constraint || canReplay(state.constraint, retry)));
  // GET has no command identifier. Even matching history cannot release the key.
  const reread = async () => {
    if (!id || pending) return;
    setReadError("");
    setError(null);
    if (!recovery || state.kind === "error") return reload();
    setMessage("");
    setPending(true);
    try {
      const { value } = await api.getCase(id);
      if (!active.current) return;
      const next = checkedCase(value, id, memory);
      setState(next);
      if (next.kind === "ready" && recovery.kind === "unknown") {
        setMessage(canReplay(authorityFor(next.value, recovery), recovery.command)
          ? "原請求結果仍未確認。可沿用原請求重送，或稍後再查。"
          : "原請求結果仍未確認。原操作或證據目前不可用，請稍後再查。");
      }
    } catch (failure) {
      if (!active.current) return;
      const reason = recovery.kind === "conflict" ? failedState(failure, recovery.value) : failedState(failure);
      if (reason.kind === "denied") return setState(reason);
      if (reason.kind === "error" && reason.problem.status === 412) noteVersion(reason.problem.current_version);
      if (reason.kind === "conflict" && recovery.kind === "conflict") {
        const known = Math.max(reason.currentVersion ?? 0, memory.floor);
        setState({ ...recovery, currentVersion: known > recovery.value.version ? known : null });
      }
      // Drop the snapshot, including previews. Keep only access to the original request.
      if (retry) return setState({ kind: "unavailable", constraint: state.kind === "unavailable" ? state.constraint : undefined });
      setReadError(recovery.kind === "conflict" ? "重讀案件失敗，請稍後重載並檢視差異。"
        : "重讀案件失敗，原請求仍待查。請稍後再查。");
    } finally {
      setNeedsLookup(false);
      setPending(false);
    }
  };
  const submit = async (command: CaseCommand) => {
    if (!active.current || !id || pending) return;
    if (retry ? command !== retry || !replayAllowed
      : state.kind !== "ready" || !offered(state.value, command)) return;
    // A route change while POST is in flight also leaves its result unknown.
    if (!retry) draft.send(command.operation === "decide_aml_case" ? "review" : "investigation");
    remember({ kind: "unknown", command });
    setReadError("");
    setPending(true);
    setError(null);
    setMessage("");
    try {
      const receipt = await command.send();
      if (!active.current) return;
      if (!matchesReceipt(command, receipt.value)) throw new Error("unverified receipt");
      // The decision body versions a clearance. Only the aggregate ETag
      // (absent on replay) and investigation body can advance the case floor.
      const etag = Number(/^"(\d+)"$/.exec(receipt.etag)?.[1]);
      noteVersion(etag);
      noteVersion(command.operation === "add_aml_case_action" ? receipt.value.version : command.original.version + 1);
      remember();
      if (command.operation === "add_aml_case_action" && command.action === "open_related_review") {
        return navigate(`/aml/cases/${receipt.value.id}`);
      }
      setMessage("作業已記錄。");
      setState({ kind: "loading" });
      reload();
    } catch (failure) {
      if (!active.current) return;
      const reason = failedState(failure, command.original);
      if (reason.kind === "conflict") {
        const known = Math.max(reason.currentVersion ?? 0, memory.floor);
        reason.currentVersion = known > command.original.version ? known : null;
        if (!retry) draft.refused();
        remember(reason);
        setState(reason);
      } else if (reason.kind === "denied") {
        if (!retry) remember();
        setState(reason);
      } else if (reason.problem.status === 422 && reason.problem.code === "evidence_not_found") {
        // Evidence validation precedes receipt lookup. A rejected replay
        // cannot establish that the original request failed.
        if (!retry) {
          draft.refused();
          remember();
        }
        delete memory.authority;
        setState({ kind: "missingEvidence" });
      } else if (retry || !(failure instanceof M04ApiError) || failure.problem.retryable || failure.problem.status >= 500) {
        setNeedsLookup(!retry);
        setMessage("原請求待查，結果尚未確認。請查原案件核對處理紀錄。");
      } else {
        draft.refused();
        remember();
        setError(REFUSAL_TEXT[failure.problem.code] ?? describe(failure));
      }
    } finally {
      setPending(false);
    }
  };
  const act = async (...[scope, kind, reason, evidence, detail]:
    ["investigation", InvestigationAction, string, string, ActionDetail] | ["review", ReviewAction, string, string[], DecisionDetail]) => {
    if (!id || pending || state.kind !== "ready" || missingSubject || memory.recovery || state.value.version < memory.floor) return;
    // The officer or supervisor must explicitly designate usable restricted
    // evidence for this exact command. No evidence selected means no command.
    const evidenceIds = scope === "investigation" ? [evidence] : [...evidence];
    if (!reason.trim() || !canCite(state.value, evidenceIds)) return;
    const { tenant_id, application_id, customer_id, version, risk_level, actions } = state.value;
    const original = { id, tenant_id, application_id, customer_id, version, risk_level, actionCount: actions.length };
    const etag = `"${original.version}"`;
    const key = idempotencyKey("aml_case");
    if (scope === "investigation") {
      const body = { action: kind, reason_code: reason, restricted_note_asset_id: evidence, ...detail };
      const expectedState = kind === "escalate" ? "escalated" : kind === "close_case" ? "closed"
        : kind === "open_related_review" ? "open"
        : kind === "record_investigation" && state.value.state !== "open" ? state.value.state : "under_review";
      await submit({ original, operation: "add_aml_case_action", action: kind, expectedState, evidenceIds,
        send: () => api.addCaseAction(id, etag, body, key) });
    } else {
      const body = {
        decision: kind, risk_level: kind === "deny" ? "high" : original.risk_level,
        reason_code: reason, restricted_evidence_ids: evidenceIds, ...detail,
      };
      // Sending a review back never lifts the restriction that already stands.
      const returned = state.value.neutral_status?.decision === "denied" ? "denied" : "pending";
      const expectedDecision = { approve: "approved", deny: "denied", request_information: returned } as const;
      await submit({ original, operation: "decide_aml_case", expectedDecision: expectedDecision[kind], evidenceIds,
        send: () => api.decideCase(id, etag, body, key) });
    }
  };
  // Filing shares the case version. Replace the investigation form and read
  // both resources again after writes, including on return to investigation.
  const reader = filingReader(identity);
  if (filing && state.kind === "ready" && !missingSubject && reader && !recovery) {
    const refresh = () => {
      setState({ kind: "loading" });
      reload();
    };
    const leave = () => {
      if (lists.opened) lists.opened.filing = false;
      setFiling(false);
      refresh();
    };
    return <div className="m04-stack">
      {message && <p role="status">{message}</p>}
      <ActionError error={error} />
      <FilingWorkbench item={state.value} api={api} identity={reader} memory={memory.filing} draft={draft}
        noteVersion={noteVersion} refresh={refresh} leave={leave}
        settle={RESOLVED.includes(state.value.state) && !!state.value.available_case_actions?.length
          && <OfficerActionForm key={state.value.version} state={{ kind: "ready", value: state.value }} busy={pending} draft={draft}
            onSubmit={(kind, reason, note, detail) => act("investigation", kind, reason, note, detail)} />} />
    </div>;
  }
  return <div className="m04-stack">
    <a href="#/aml/cases">返回工作佇列</a>
    {message && <p role="status">{message}</p>}
    <ActionError error={error} />
    {missingSubject && <div role="alert">案件歸屬資料不完整，請重新讀取。<button onClick={reload}>重新載入</button></div>}
    {readError && <p role="alert">{readError}</p>}
    {recovery?.kind === "unknown" && (state.kind === "ready" || state.kind === "error") && !pending && !message && !readError
      && <p role="status">原請求結果仍未確認，請查原案件。</p>}
    {retry && !pending && <div className="m04-buttons">
      {replayAllowed && <button onClick={() => void submit(retry)}>重送原請求</button>}
      <button onClick={() => void reread()}>查原案件</button>
    </div>}
    {state.kind === "stale" && recovery?.kind === "conflict" && <button onClick={() => {
      remember();
      setState({ kind: "ready", value: state.value });
    }}>確認差異並使用新版</button>}
    {state.kind === "unavailable" ? <section className="m04-panel m04-stack">
      <h1>案件 {id}</h1>
      <p role="alert">
        {state.olderVersion ? `查原僅取得舊版（版本 ${state.olderVersion}）` : "重讀案件失敗"}，已知版本 {memory.floor}。
        原請求仍待查，請稍後再查。
      </p>
    </section> : state.kind === "missingEvidence" ? <div role="alert">
      <p>所選證據已無法使用。{recovery ? "原請求仍待查，請查原案件。" : "請重新讀取案件並選取證據。"}</p>
      <button disabled={pending} onClick={() => void reread()}>{recovery ? "查原案件" : "重新載入"}</button>
    </div> : state.kind === "incomplete" ? <div role="alert">
      <p>案件明細不完整，請重新讀取。{recovery?.kind === "unknown" && "原請求仍待查。"}</p>
      {recovery?.kind === "conflict" && <p>原送出版本 {recovery.value.version}，目前版本：{Math.max(state.value.version, memory.floor)}</p>}
      <button disabled={pending} onClick={() => void reread()}>
        {recovery?.kind === "unknown" ? "查原案件" : recovery?.kind === "conflict" ? "重載並檢視差異" : "重新載入"}
      </button>
    </div> : state.kind === "waiting" ? <div role="alert">
      <p>尚未讀到最新案件版本，請稍後重試。</p>
      <button onClick={reload}>重新載入</button>
    </div> : state.kind === "conflict" ? <section className="m04-panel m04-stack">
      <h1>案件 {id}</h1>
      <div role="alert">
        <p>原送出版本 {state.value.version}，{state.message}（目前版本：{state.currentVersion ?? "待重讀"}）</p>
        <button disabled={pending} onClick={() => void reread()}>重載並檢視差異</button>
      </div>
    </section> : <AmlCaseDetail key={recovery?.kind === "unknown" ? "unknown" : state.kind} state={state} draft={draft}
      busy={pending || !!recovery || missingSubject}
      onFiling={reader && !missingSubject && state.kind === "ready" && !recovery ? () => setFiling(true) : undefined}
      onInvestigate={(kind, reason, note, detail) => act("investigation", kind, reason, note, detail)}
      onReview={(kind, reason, ids, detail) => act("review", kind, reason, ids, detail)} onReload={reread} />}
  </div>;
}
