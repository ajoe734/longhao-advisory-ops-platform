import { StatePanel } from "../shell/states";
import { useMemo, useRef, useState } from "react";
import {
  CatalogApiError, CatalogWorkbench, FetchCatalogApi, failedState, isSettled, rowKey, unanswered, UnconfirmedCommand,
} from "../features/catalog";
import type {
  CatalogListRow, DescriptionDraft, OpenRequest, PortfolioCatalogRecord, ReviewAction, ReviewDraft, RiskConfirmation, SentCommand,
  SyncAnswer, ViewState,
} from "../features/catalog";
import { attachSyntheticEvidence, idempotencyKey, useViewState } from "../shell/runtime";
import { ActionError, describe, type ScreenProps } from "./common";

function samePortfolio(a: PortfolioCatalogRecord, b: PortfolioCatalogRecord) {
  return a.tenant_id === b.tenant_id && a.id === b.id && a.portfolio_ref === b.portfolio_ref;
}

export function PortfolioCatalogScreen({ fetcher, identity }: ScreenProps) {
  return <CatalogSession key={identity?.key} fetcher={fetcher} roles={identity?.roles ?? []} />;
}

interface Command {
  label: string;
  operation: string;
  /** Names the evidence upload. */
  purpose: string;
  record: PortfolioCatalogRecord;
  isCurrent: () => boolean;
  send: (evidence: string, key: string) => Promise<{ value: PortfolioCatalogRecord }>;
  /** Whether the answer belongs to this command. An unrecognized answer leaves the result unknown. */
  accepts: (value: PortfolioCatalogRecord) => boolean;
  open?: OpenRequest["view"];
  saved?: () => void;
  draft?: { action: ReviewAction; value: ReviewDraft };
}

function CatalogSession({ fetcher, roles }: Pick<ScreenProps, "fetcher"> & { roles: string[] }) {
  const api = useMemo(() => new FetchCatalogApi("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<{
    before: PortfolioCatalogRecord; now: PortfolioCatalogRecord; correction?: ReviewDraft;
  }>();
  const [draft, setDraft] = useState<{ target: PortfolioCatalogRecord; action: ReviewAction; value: ReviewDraft }>();
  const [opened, setOpened] = useState<OpenRequest>();
  const [sync, setSync] = useState<{ id: string } & SyncAnswer>();
  const [syncing, setSyncing] = useState<{ id: string; isCurrent: () => boolean }>();
  const syncSequence = useRef(0);
  // Commands on the wire. Only those left without an answer are shown as unknown.
  const [sending, setSending] = useState<ReadonlySet<string>>(() => new Set());
  const [state, reload, replace] = useViewState<ViewState<CatalogListRow[]>>(
    () => api.list().then((page) => page.items.length ? { kind: "ready" as const, value: page.items } : { kind: "empty" as const, message: "尚未收到可核對的 Pantheon 模型 Portfolio 快照。" })
      .catch((failure) => failedState<CatalogListRow[]>(failure)),
    { kind: "loading" }, [api],
  );

  function refresh(next: { draft?: typeof draft; open?: OpenRequest } = {}) {
    setDraft(next.draft);
    setOpened(next.open);
    setConflict(undefined);
    setError(null);
    setSync(undefined);
    replace({ kind: "loading" });
    reload();
  }

  function takeDraft(row: PortfolioCatalogRecord, action: ReviewAction) {
    setDraft(undefined);
    if (!draft || action !== draft.action) return;
    const { target } = draft;
    if (samePortfolio(target, row) && target.version === row.version &&
        target.snapshot_version === row.snapshot_version && target.source_snapshot_sha256 === row.source_snapshot_sha256 &&
        target.description_version === row.description_version && target.risk_disclosure_version === row.risk_disclosure_version &&
        target.listing_state === row.listing_state && row.allowed_actions.includes(action)) return draft.value;
  }

  function track(key: string, active: boolean) {
    setSending(current => {
      const next = new Set(current);
      if (active) next.add(key);
      else next.delete(key);
      return next;
    });
  }

  async function run(command: Command): Promise<void | "refresh"> {
    const { record, isCurrent, label } = command;
    if (!isCurrent()) return;
    let evidence: string;
    try {
      evidence = await attachSyntheticEvidence(fetcher, `catalog ${command.purpose} ${record.portfolio_ref}`, "research_confidential");
      if (!evidence?.trim()) throw new Error("缺少審查證據");
    } catch (failure) {
      if (!isCurrent()) return;
      setError(`證據上傳失敗，未送出${label}。` + describe(failure));
      return "refresh";
    }
    if (!isCurrent()) return;
    const key = idempotencyKey(command.operation);
    return deliver({
      key, label, record: { ...record }, sent: new Date().toISOString(),
      send: async () => {
        const answer = await command.send(evidence, key);
        if (!command.accepts(answer.value)) throw new Error("無法核對原筆回應");
        return answer;
      },
    }, command, false);
  }

  // The request is stored before it is sent, so any interruption keeps its key and body.
  async function deliver(sent: SentCommand, command: Pick<Command, "isCurrent" | "open" | "saved" | "draft">,
    resent: boolean): Promise<void | "refresh"> {
    const { isCurrent } = command;
    const row = rowKey(sent.record);
    api.unconfirmed.set(row, sent);
    track(sent.key, true);
    try {
      const { value } = await sent.send();
      api.unconfirmed.delete(row);
      if (!isCurrent()) return "refresh";
      command.saved?.();
      refresh({ open: command.open && { id: value.id, view: command.open } });
    } catch (failure) {
      if (!isSettled(failure, resent)) return "refresh";
      api.unconfirmed.delete(row);
      if (!isCurrent()) return "refresh";
      return refused(failure, sent.record, isCurrent, command.draft);
    } finally {
      track(sent.key, false);
    }
  }

  async function refused(failure: CatalogApiError, record: PortfolioCatalogRecord, isCurrent: () => boolean,
    draft?: Command["draft"]): Promise<void | "refresh"> {
    const { status, correlation_id } = failure.problem;
    if ([401, 403, 404].includes(status)) return replace({ kind: "denied", correlationId: correlation_id });
    if (status === 409 && ["catalog_not_controlling_revision", "catalog_newer_revision_scheduled"].includes(failure.problem.code)) {
      refresh({ open: { id: record.id, view: "details" } });
      setError("本次限制未生效。請重新核對最新核定版及目前限制。" + describe(failure));
      return;
    }
    const recheck = failure.problem.code === "catalog_resume_conditions_unmet" && draft?.action === "compliance_approved";
    if (status === 409 && (recheck || failure.problem.code === "catalog_snapshot_quarantined")) {
      // A pause or a new source can invalidate the offer without changing this draft's version.
      refresh({ open: { id: record.id, view: "review" } });
      setError((recheck ? "前版已暫停，請先由研究主管重新核對。" : "來源已隔離，請核對補證版本。") + describe(failure));
      return;
    }
    if (status !== 412) {
      setError(describe(failure));
      // The version did not move. The same row can be corrected and sent as a new command.
      if (draft) setDraft({ target: record, ...draft });
      return;
    }
    try {
      const { value } = await api.get(record.id);
      if (!isCurrent()) return "refresh";
      if (!samePortfolio(record, value) || !Number.isSafeInteger(value.version)) throw new Error("無法核對原筆新版");
      if (value.version <= record.version) {
        setError("來源或服務影響已變更，請重新載入後再核對。" + describe(failure));
        return "refresh";
      }
      setConflict({ before: record, now: value,
        // A verification belongs to the version it was made on. Only a correction may be carried over.
        correction: draft?.action === "request_changes" && value.allowed_actions.includes(draft.action) ? draft.value : undefined });
    } catch (readError) {
      if (!isCurrent()) return "refresh";
      replace(failedState(readError));
    }
  }

  const review = (record: PortfolioCatalogRecord, action: ReviewAction, value: ReviewDraft, isCurrent: () => boolean) =>
    record.allowed_actions.includes(action) ? run({
      label: "審查", operation: "review_portfolio_catalog", purpose: action, record, isCurrent,
      send: (evidence, key) => api.review(record, action, value, evidence, key),
      accepts: answer => samePortfolio(record, answer) && answer.version > record.version,
      // S02.1 step 2 hands the frozen revision over to S02.2.
      open: action === "product_verified" ? "review" : undefined,
      draft: { action, value },
    }) : undefined;

  const revise = (record: PortfolioCatalogRecord, value: DescriptionDraft, isCurrent: () => boolean, saved: () => void) => run({
    label: "說明新版", operation: "revise_portfolio_catalog_description", purpose: "description_revised", record, isCurrent, saved, open: "details",
    send: (evidence, key) => api.reviseDescription(record, value, evidence, key),
    accepts: answer => answer.tenant_id === record.tenant_id && answer.portfolio_ref === record.portfolio_ref &&
      answer.id !== record.id && answer.description_version === value.client_description.version,
  });

  const confirmRisk = (record: PortfolioCatalogRecord, body: RiskConfirmation, isCurrent: () => boolean) => run({
    label: "風險確認", operation: "confirm_resume_risk", purpose: "resume_risk_confirmed", record, isCurrent, open: "details",
    send: (evidence, key) => api.confirmResumeRisk(record, body, evidence, key),
    accepts: answer => samePortfolio(record, answer) && answer.version > record.version,
  });

  // A lookup of the original delivery. Asking again is always safe, so nothing is held.
  async function checkSync(record: PortfolioCatalogRecord, view: OpenRequest["view"], isCurrent: () => boolean) {
    if (!isCurrent()) return;
    const request = ++syncSequence.current;
    const current = () => request === syncSequence.current && isCurrent();
    setSyncing({ id: record.id, isCurrent: current });
    setError(null);
    try {
      const { value } = await api.checkSync(record, idempotencyKey("check_portfolio_catalog_sync"));
      if (!current()) return;
      if (value.sync_check.result === "unknown") setSync({ id: record.id, at: new Date().toISOString(), ...value.sync_check });
      else refresh({ open: { id: record.id, view } });
    } catch (failure) {
      if (!current()) return;
      if (isSettled(failure, false)) await refused(failure, record, current);
      else setSync({ id: record.id, at: new Date().toISOString(), result: "unknown", reason: "unavailable" });
    } finally {
      if (request === syncSequence.current) setSyncing(undefined);
    }
  }

  if (conflict) return <>
    <StatePanel kind="changed" viewed={`v${conflict.before.version}`} current={`v${conflict.now.version}`}
      reapplyValid={conflict.correction ? () => {
        if (!conflict.correction) return;
        refresh({ draft: { target: conflict.now, action: "request_changes", value: conflict.correction } });
      } : undefined}
      differences={<dl>
        {conflict.correction && <><dt>可套回的退修理由（須再次選擇退回修正）</dt>
          <dd>{conflict.correction.reason_code}{conflict.correction.note && `：${conflict.correction.note}`}</dd></>}
        <dt>上架狀態</dt><dd>{conflict.before.listing_state} → {conflict.now.listing_state}</dd>
        <dt>來源摘要</dt><dd>{conflict.before.source_snapshot_sha256} → {conflict.now.source_snapshot_sha256}</dd>
        <dt>風險等級</dt><dd>{conflict.before.risk_level} → {conflict.now.risk_level}</dd>
      </dl>} />
    <button type="button" className="worklist-reload" onClick={() => refresh()}>重新載入並核對新版</button>
  </>;
  const rows = state.kind === "ready" ? state.value : [];
  const unknown = rows.map(row => unanswered(api.unconfirmed, row)).filter(sent => sent && !sending.has(sent.key)) as SentCommand[];
  return <>
    <ActionError error={error} />
    {unknown.map(sent => <UnconfirmedCommand key={sent.key} command={sent} find={id => api.get(id)}
      resend={async command => { await deliver(command, { isCurrent: () => true }, true); }} />)}
    <CatalogWorkbench state={state} roles={roles} opened={opened} unconfirmed={api.unconfirmed} sync={sync} syncing={syncing}
      onReview={review} onRevise={revise} onConfirmRisk={confirmRisk} onCheckSync={checkSync}
      takeDraft={takeDraft} onReload={() => refresh()} />
  </>;
}
