import { StatePanel } from "../shell/states";
import { canReadCompanyPool } from "../shell/workbench";
import { RecoveryLink, RecoveryWorkbench } from "../features/recovery/RecoveryWorkbench";
// UI-19..UI-34: CRM, ownership, commissions, service, finance (M10-M14) and platform screens.
import { useEffect, useMemo, useRef, useState } from "react";
import { AnalyticsWorkbench } from "../features/analytics/AnalyticsWorkbench";
import { FetchM10Api, FunnelDashboard, OpportunityDetail, SalesWorkbench, failedState as m10Failed } from "../features/crm";
import { PeopleWorkbench } from "../features/people/PeopleWorkbench";
import "../features/people/styles.css";
import { SourceWorkbench, SourceError } from "../features/crm/SourceWorkbench";
import { SourcePerformance } from "../features/crm/SourcePerformance";
import { SourceCasePanel } from "../features/crm/SourceCasePanel";
import { useSourceQuery, type SourceCase } from "../features/crm/sourceApi";
import { M10ApiError } from "../features/crm/api";
import type { CrmWorkItem, FunnelMetrics, NextActionRequest, Opportunity, Page as M10Page, ViewState as M10View } from "../features/crm/types";
import { CompanyPoolWorkbench, FetchM11Api, MaintenanceTimeline, PolicyPreview, failedState as m11Failed } from "../features/ownership_pool";
import type { CompanyPoolPolicyVersion, MaintenanceAssignment, Page as M11Page, PoolEntry, PoolEvaluationResult, ViewState as M11View } from "../features/ownership_pool/types";
import { CommissionWorkbench, EntriesView, FetchM12Api } from "../features/commissions";
import { AppealRefundPanel, CaseDetail, FetchM13Api, M13ApiError, ServiceCaseQueue, failedState as m13Failed, isAllowed, type AppealRefundModel, type CaseDetailModel } from "../features/service_cases";
import type { CaseResponseTimelineItem, Page as M13Page, ResponseDraft, ServiceCase, ServiceResponse, ViewState as M13View } from "../features/service_cases/types";
import { AuditEvidenceWorkbench, CloseReadinessList, FetchM14Api, FinanceWorkbench, RefundApproval, RefundList, RevenueRunList, failedState as m14Failed } from "../features/finance_control";
import type { AccountingExport, AuditEventRow, EvidenceExport, Page as M14Page, PeriodClose, ReconciliationItem, Refund, RevenueRun, ViewState as M14View } from "../features/finance_control/types";
import { addDays, attachSyntheticEvidence, fetchDevIdentities, idempotencyKey, navigate, routeParam, useViewState, type DevIdentity } from "../shell/runtime";
import { ActionError, IdLookup, describe, type ScreenProps, useCursorPagination } from "./common";

const etagOf = (row: unknown) => `"${(row as { version?: number }).version ?? 1}"`;

// ------------------------------------------------------------------- M10
async function loadWorklist(api: FetchM10Api, target: string | null, signal: AbortSignal): Promise<M10View<M10Page<CrmWorkItem>>> {
  const seen = new Set<string>();
  let cursor: string | undefined;
  let asOf: string | undefined;
  do {
    signal.throwIfAborted();
    const page = await api.listWorklists({ limit: 50, cursor, asOf });
    if (target === null) return page.items.length ? { kind: "ready", value: page }
      : { kind: "empty", message: "工作清單沒有待辦。" };
    if (!page.as_of || (asOf && page.as_of !== asOf)) throw new Error("Invalid CRM snapshot");
    asOf = page.as_of;
    const row = page.items.find(item => item.id === target);
    if (row) return { kind: "ready", value: { ...page, items: [row], total_estimate: 1, next_cursor: null } };
    if (page.next_cursor === null) return { kind: "empty", message: "此工作已不在清單，請返回我的工作更新清單。" };
    cursor = page.next_cursor;
    if (!cursor || seen.has(cursor)) throw new Error("Invalid CRM cursor");
    seen.add(cursor);
  } while (true);
}

export function WorklistScreen({ fetcher, identity, search }: ScreenProps) {
  const api = useMemo(() => new FetchM10Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const target = new URLSearchParams(search).get("item");
  const [state, setState] = useState<M10View<M10Page<CrmWorkItem>>>({ kind: "loading" });
  const [revision, setRevision] = useState(0);
  const reload = () => setRevision(value => value + 1);
  useEffect(() => {
    const controller = new AbortController();
    setState({ kind: "loading" });
    loadWorklist(api, target, controller.signal).catch(m10Failed<M10Page<CrmWorkItem>>).then(result => {
      if (!controller.signal.aborted) setState(result);
    });
    return () => controller.abort();
  }, [api, target, revision]);
  const assign = async (item: CrmWorkItem, body: NextActionRequest) => {
    try {
      const opportunityId = (item as unknown as { opportunity_id: string }).opportunity_id;
      const current = await api.getOpportunity(opportunityId);
      await api.setNextAction(opportunityId, current.etag, body, idempotencyKey("set_next_action"));
      setError(null);
      reload();
    } catch (failure) { setError(describe(failure)); throw failure; }
  };
  const showSource = identity?.roles.some((role) => role === "sales" || role === "sales_supervisor");
  return <>{showSource && <SourceWorkbench fetcher={fetcher} actorId={identity?.actor_id ?? ""} />}
    <ActionError error={error} /><SalesWorkbench state={state} currentActorId={identity?.actor_id ?? ""} onReload={reload} onAssign={assign} /></>;
}

export function OpportunityScreen({ path, template, fetcher }: ScreenProps) {
  const id = routeParam(path, template);
  if (!id) return <IdLookup label="業務機會 ID" base="/crm/opportunities" hint="也可以從業務機會中心開啟。" />;
  return <OpportunityRoute id={id} fetcher={fetcher} />;
}

function OpportunityRoute({ id, fetcher }: { id: string; fetcher: typeof fetch }) {
  const path = `/crm/opportunities/${encodeURIComponent(id)}/source-case`;
  const { result, reload } = useSourceQuery<SourceCase>(fetcher, path);
  if (result.state === "loading") return <p role="status">載入業務機會中…</p>;
  if (result.state === "error") {
    if (result.error instanceof M10ApiError && result.error.problem.status === 404) return <OpportunityForms id={id} fetcher={fetcher} />;
    return <SourceError error={result.error} reload={reload} />;
  }
  return <><SourceCasePanel entry={result.data} fetcher={fetcher} reload={reload} />
    <OpportunityForms id={id} fetcher={fetcher} source={result.data} refreshSource={reload} /></>;
}

function OpportunityForms({ id, fetcher, source, refreshSource }: {
  id: string; fetcher: typeof fetch; source?: SourceCase; refreshSource?: () => void;
}) {
  const api = useMemo(() => new FetchM10Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const [state, reload] = useViewState<M10View<Opportunity>>(
    () => source ? Promise.resolve({ kind: "ready", value: source.opportunity })
      : api.getOpportunity(id).then((result) => ({ kind: "ready" as const, value: result.value }))
        .catch((failure) => m10Failed<Opportunity>(failure)),
    { kind: "loading" }, [api, id, source],
  );
  async function submit(run: () => Promise<unknown>) {
    try {
      await run();
      setError(null);
      (refreshSource ?? reload)();
    } catch (failure) { setError(describe(failure)); }
  }
  const withEtag = (run: (etag: string) => Promise<unknown>) => submit(async () => {
    const etag = source ? etagOf(source.opportunity) : (await api.getOpportunity(id)).etag;
    await run(etag);
  });
  return <><ActionError error={error} /><OpportunityDetail state={state} conversion={source?.conversion ?? null}
    closeLabel={source ? "本次商機已結束" : undefined} onReload={refreshSource ?? reload}
    onRecordActivity={(body) => withEtag((etag) => api.recordSalesActivity(id, etag, body, idempotencyKey("record_sales_activity")))}
    onSetNextAction={(body) => withEtag((etag) => api.setNextAction(id, etag, body, idempotencyKey("set_next_action")))}
    onClaimConversion={(body) => withEtag((etag) => api.claimConversion(id, etag, body, idempotencyKey("claim_conversion")))}
    onDecideConversion={async (body) => {
      const conversion = source?.conversion;
      if (conversion) await submit(() => api.decideConversion(conversion.id, etagOf(conversion), body, idempotencyKey("decide_conversion")));
    }} /></>;
}

export function FunnelScreen(props: ScreenProps) {
  if (props.identity && !props.identity.roles.some(role => role === "sales_supervisor" || role === "marketing")) {
    return <AnalyticsWorkbench fetcher={props.fetcher} />;
  }
  return <SalesFunnel {...props} />;
}

function SalesFunnel({ fetcher, identity }: ScreenProps) {
  const api = useMemo(() => new FetchM10Api("/api/v1", fetcher), [fetcher]);
  const [state, reload] = useViewState<M10View<FunnelMetrics>>(
    () => api.getFunnelMetrics().then((value) => ({ kind: "ready" as const, value })).catch((failure) => m10Failed<FunnelMetrics>(failure)),
    { kind: "loading" }, [api],
  );
  const canDrill = Boolean(identity?.roles.includes("sales_supervisor"));
  const showSource = canDrill || identity?.roles.includes("marketing");
  return <><AnalyticsWorkbench fetcher={fetcher} />{showSource && <SourcePerformance fetcher={fetcher} canDrill={canDrill} />}
    <FunnelDashboard state={state} onReload={reload} /></>;
}

// ------------------------------------------------------------------- M11
export function CompanyPoolScreen(props: ScreenProps) {
  if (!canReadCompanyPool(props.identity)) {
    return <StatePanel kind="denied" title="公司名單限業務或業務主管查閱" reference="M11" />;
  }
  return <CompanyPoolContent {...props} />;
}

async function loadPool(api: FetchM11Api, customer: string | null, signal: AbortSignal): Promise<M11View<PoolEntry[]>> {
  const seen = new Set<string>();
  let cursor: string | undefined;
  let asOf: string | undefined;
  do {
    signal.throwIfAborted();
    const page = await api.listCompanyPool({ limit: 50, cursor, asOf });
    if (customer === null) return page.items.length ? { kind: "ready", value: page.items }
      : { kind: "empty", message: "公司 Pool 目前沒有客戶。" };
    if (!page.as_of || (asOf && page.as_of !== asOf)) throw new Error("Invalid pool snapshot");
    asOf = page.as_of;
    const entry = page.items.find(row => row.customer_id === customer &&
      (row.state === "available" || row.state === "suppressed"));
    if (entry) return { kind: "ready", value: [entry] };
    if (page.next_cursor === null) return { kind: "empty", message: "此客戶已不在公司名單，請返回我的工作更新清單。" };
    cursor = page.next_cursor;
    if (!cursor || seen.has(cursor)) throw new Error("Invalid pool cursor");
    seen.add(cursor);
  } while (true);
}

function CompanyPoolContent({ fetcher, identity, search }: ScreenProps) {
  const api = useMemo(() => new FetchM11Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const customer = new URLSearchParams(search).get("customer");
  const [state, setState] = useState<M11View<PoolEntry[]>>({ kind: "loading" });
  const [revision, setRevision] = useState(0);
  const reload = () => setRevision(value => value + 1);
  useEffect(() => {
    const controller = new AbortController();
    setState({ kind: "loading" });
    loadPool(api, customer, controller.signal).catch(m11Failed<PoolEntry[]>).then(result => {
      if (!controller.signal.aborted) setState(result);
    });
    return () => controller.abort();
  }, [api, customer, revision]);
  const claim = async (entry: PoolEntry, firstContactDueAt: string) => {
    try {
      // datetime-local supplies wall time, independent of the browser's timezone.
      const local = firstContactDueAt.length === 16 ? firstContactDueAt + ":00" : firstContactDueAt;
      await api.claimPoolCustomer(entry.id, etagOf(entry), {
        salesperson_id: identity?.actor_id, first_contact_due_at: local + "+08:00", reason_code: "pool_claim",
      }, idempotencyKey("claim_pool_customer"));
      setError(null);
      reload();
    } catch (failure) { setError(describe(failure)); }
  };
  return <><ActionError error={error} />
    {state.kind === "ready" && state.value.some(row => row.allowed_actions.includes("claim_pool_customer")) &&
      <p>首次聯絡期限請填台北時間（UTC+08:00）。</p>}
    {state.kind === "error"
      ? <StatePanel kind="failed" reference={state.problem.correlation_id} retry={reload} />
      : <CompanyPoolWorkbench state={state} onClaim={claim} onReload={reload} />}
    {identity?.roles.includes("sales_supervisor") && <CompanyPoolPolicy api={api} />}</>;
}

function CompanyPoolPolicy({ api }: { api: FetchM11Api }) {
  const [preview, setPreview] = useState<M11View<PoolEvaluationResult>>({ kind: "empty", message: "選擇政策版本與基準時間後試算。" });
  const [policy] = useViewState<M11View<CompanyPoolPolicyVersion>>(
    () => api.getCurrentCompanyPoolPolicy().then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m11Failed<CompanyPoolPolicyVersion>(failure)),
    { kind: "loading" }, [api],
  );
  const runPreview = async (policyVersion: string, asOf: string) => {
    try {
      const result = await api.evaluateCompanyPool({ as_of: asOf, policy_version: policyVersion, dry_run: true }, idempotencyKey("evaluate_company_pool"));
      setPreview({ kind: "ready", value: result.value });
    } catch (failure) { setPreview(m11Failed<PoolEvaluationResult>(failure)); }
  };
  return <PolicyPreview policyState={policy} state={preview} onPreview={runPreview} />;
}

export function OwnershipTransfersScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchM11Api("/api/v1", fetcher), [fetcher]);
  const [customerId, setCustomerId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const poolPagination = useCursorPagination();
  const [pool, reloadPool] = useViewState<M11View<M11Page<PoolEntry>>>(
    () => api.listCompanyPool({ limit: 50, cursor: poolPagination.cursor, asOf: poolPagination.asOf })
      .then((value) => ({ kind: "ready" as const, value })).catch((failure) => m11Failed<M11Page<PoolEntry>>(failure)),
    { kind: "loading" }, [api, poolPagination.cursor, poolPagination.asOf],
  );
  const [state, reload] = useViewState<M11View<MaintenanceAssignment[]>>(
    () => customerId ? api.getOwnershipHistory(customerId).then((page) => page.items.length ? { kind: "ready" as const, value: page.items }
      : { kind: "empty" as const, message: "此客戶沒有維護歸屬紀錄。" }).catch((failure) => m11Failed<MaintenanceAssignment[]>(failure))
      : Promise.resolve({ kind: "empty", message: "選擇公司 Pool 客戶或輸入客戶 ID，以檢視維護歸屬與交接。" }),
    { kind: "loading" }, [api, customerId],
  );
  const selectCustomer = (id: string) => {
    if (!id) return;
    setError(null);
    if (id === customerId) reload();
    else setCustomerId(id);
  };
  const release = async (assignmentId: string, etag: string) => {
    try {
      await api.releaseMaintenanceOwner(assignmentId, etag, { reason_code: "handoff" }, idempotencyKey("release_maintenance_owner"));
      setError(null);
      poolPagination.reset();
      reloadPool();
      reload();
    } catch (failure) { setError(describe(failure)); }
  };
  const page = (pool.kind === "ready" || pool.kind === "stale" || pool.kind === "conflict") ? pool.value : null;
  const nextCursor = page?.next_cursor;
  return (
    <>
      <section className="panel"><h3>公司 Pool 客戶</h3>
        {pool.kind === "loading" && <p role="status">正在載入可交接客戶…</p>}
        {pool.kind === "denied" && <p role="alert">沒有權限讀取公司 Pool。</p>}
        {pool.kind === "error" && <p role="alert">{pool.problem.code}（{pool.problem.correlation_id}）<button onClick={reloadPool}>重試</button></p>}
        {page && (page.items.length === 0 ? <p>目前公司 Pool 沒有可選客戶。</p>
          : <ul>{page.items.map((entry) => <li key={entry.id}><button type="button" onClick={() => selectCustomer(entry.customer_id)}>{entry.customer_id}</button> · {entry.entry_reason} · {entry.claimed_by ?? "尚無維護人"}</li>)}</ul>)}
        {(poolPagination.canGoPrevious || nextCursor) && (
          <nav aria-label="公司 Pool 客戶分頁">
            <button type="button" onClick={poolPagination.previous} disabled={!poolPagination.canGoPrevious || pool.kind === "loading"}>上一頁</button>
            <span>第 {poolPagination.pageNumber} 頁</span>
            <button type="button" onClick={() => { if (nextCursor && page) poolPagination.next(nextCursor, page.as_of); }} disabled={!nextCursor}>下一頁</button>
          </nav>
        )}
        <form className="lookup" onSubmit={(event) => {
          event.preventDefault();
          selectCustomer(String(new FormData(event.currentTarget).get("customer") ?? "").trim());
        }}>
          <label>客戶 ID<input name="customer" placeholder="UUID" required /></label>
          <button type="submit">查詢</button>
        </form>
      </section>
      <ActionError error={error} />
      <MaintenanceTimeline state={state} onRelease={release} onReload={reload} />
    </>
  );
}

// ------------------------------------------------------------------- M12
export function CommissionsScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchM12Api("/api/v1", fetcher), [fetcher]);
  return <CommissionWorkbench api={api} />;
}

export function CommissionEntryScreen({ path, template, fetcher }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM12Api("/api/v1", fetcher), [fetcher]);
  return <EntriesView api={api} focusEntryId={id ?? undefined} />;
}

// ------------------------------------------------------------------- M13
export function SupportQueueScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchM13Api("/api/v1", fetcher), [fetcher]);
  const [state, reload] = useViewState<M13View<M13Page<ServiceCase>>>(
    () => api.listCases({ limit: 50 }).then((page) => page.items.length ? { kind: "ready" as const, value: page }
      : { kind: "empty" as const, message: "沒有客服案件。" }).catch((failure) => m13Failed<M13Page<ServiceCase>>(failure)),
    { kind: "loading" }, [api],
  );
  return <ServiceCaseQueue state={state} onReload={reload} onOpenCase={(id) => navigate(`/support/${id}`)} />;
}

export function SupportCaseScreen({ path, template, fetcher }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM13Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const interactionPagination = useCursorPagination();
  const responsePagination = useCursorPagination();
  // Keyed by "operation:version:requestSignature" so a user retrying the
  // exact same attempt (e.g. after a 503) replays the same Idempotency-Key
  // instead of minting a fresh one every click; a genuinely new attempt
  // (different input, or the case moved to a new version) gets its own key.
  const idempotencyKeyCache = useRef(new Map<string, string>());
  const stableIdempotencyKey = (operation: string, signature: string): string => {
    const cacheKey = `${operation}:${signature}`;
    const existing = idempotencyKeyCache.current.get(cacheKey);
    if (existing) return existing;
    const fresh = idempotencyKey(operation);
    idempotencyKeyCache.current.set(cacheKey, fresh);
    return fresh;
  };
  // Keyed the same way as stableIdempotencyKey, so a retried resolve attempt
  // (e.g. after a 503) cites the exact same notice it logged the first time
  // instead of minting a fresh, unlinked asset on every click -- that asset
  // churn is what turned a lost-response retry into an idempotency_conflict
  // (same key, different body) rather than a clean replay.
  const resolutionNoticeCache = useRef(new Map<string, { assetId: string; occurredAt: string }>());
  const stableResolutionNotice = async (signature: string, label: string): Promise<{ assetId: string; occurredAt: string }> => {
    const existing = resolutionNoticeCache.current.get(signature);
    if (existing) return existing;
    const assetId = await attachSyntheticEvidence(fetcher, label);
    const notice = { assetId, occurredAt: new Date().toISOString() };
    resolutionNoticeCache.current.set(signature, notice);
    return notice;
  };
  const [state, reload, setState] = useViewState<M13View<CaseDetailModel>>(
    () => id ? Promise.all([
      api.getCase(id),
      api.listCaseInteractions(id, { limit: 50, cursor: interactionPagination.cursor, asOf: interactionPagination.asOf }),
      api.listCaseResponses(id, { limit: 50, cursor: responsePagination.cursor, asOf: responsePagination.asOf }),
    ])
      .then(([current, interactions, responses]) => ({ kind: "ready" as const, value: { case: current.value, interactions, responses } }))
      .catch((failure) => m13Failed<CaseDetailModel>(failure)) : Promise.resolve({ kind: "empty", message: "" }),
    { kind: "loading" }, [api, id, interactionPagination.cursor, interactionPagination.asOf, responsePagination.cursor, responsePagination.asOf],
  );
  if (!id) return <IdLookup label="客服案件 ID" base="/support" />;
  // The ETag sent with each command must be the version actually displayed
  // (states.txt "他人已修改": compare against what the user saw, never
  // silently re-fetch the latest version right before mutating it) -- using
  // a fresh GET here defeats optimistic concurrency, since the If-Match
  // would then always match whatever the server currently holds.
  const previousModel = (): CaseDetailModel | undefined =>
    state.kind === "ready" || state.kind === "stale" || state.kind === "conflict" ? state.value : undefined;
  const currentCase = previousModel()?.case ?? null;
  // Guards against a double-click firing a second, concurrent attempt (e.g.
  // on a slow attachSyntheticEvidence call) before the first one's result
  // lands -- two concurrent attempts against the same signature could each
  // mint their own evidence asset and race to use the same Idempotency-Key
  // with different bodies, turning a single click into an idempotency_conflict.
  const actionInFlight = useRef(false);
  const act = async (operation: string, signature: string, run: (etag: string, key: string) => Promise<unknown>) => {
    if (!currentCase || actionInFlight.current) return;
    actionInFlight.current = true;
    try {
      await run(etagOf(currentCase), stableIdempotencyKey(operation, signature));
      setError(null);
      interactionPagination.reset();
      responsePagination.reset();
      reload();
    } catch (failure) {
      if (failure instanceof M13ApiError && failure.problem.status === 412) {
        // Stop and let the operator compare, per S14.3 "他人已修改"; do not
        // retry with a newer version behind their back.
        setState(m13Failed<CaseDetailModel>(failure, previousModel()));
        return;
      }
      setError(describe(failure));
    } finally {
      actionInFlight.current = false;
    }
  };
  const escalate = () => act(
    "escalate_service_case", `escalate:${currentCase?.version ?? ""}`,
    async (etag, key) => api.escalateCase(id, etag, { target_queue: "service_supervisor", reason_code: "needs_supervisor", due_at: addDays(1), minimum_necessary_context_asset_id: await attachSyntheticEvidence(fetcher, `escalation context ${id}`) }, key),
  );
  const resolve = (resolutionCode: string, resolutionSummary: string) => {
    const signature = `resolve:${currentCase?.version ?? ""}:${resolutionCode}:${resolutionSummary}`;
    return act(
      "resolve_service_case", signature,
      async (etag, key) => {
        // customer_notice_evidence_id must cite a notice that actually
        // belongs to this case's current round (UC-14/S14.3 "對客交付與回執
        // ...通路證據"), not a floating asset nobody can trace back to the
        // case. Not every actor who may resolve a case may also log one
        // (e.g. a compliance_reviewer specialist handling a complaint has
        // only resolve_service_case in allowed_actions): attempting the
        // interaction call for them would 403 and block a legitimate
        // resolution, so they instead cite the case's own handoff evidence
        // (visible to them as the assigned specialist) as the record of
        // what was actually reviewed.
        const canLogNotice = isAllowed(currentCase?.allowed_actions ?? [], "add_case_interaction");
        let noticeAssetId: string;
        let notice: { assetId: string; occurredAt: string } | null = null;
        if (canLogNotice) {
          notice = await stableResolutionNotice(signature, `resolution notice ${id}: ${resolutionSummary}`);
          noticeAssetId = notice.assetId;
        } else {
          const handoffEvidence = (currentCase as unknown as { handoff_context_asset_id?: string | null } | null)?.handoff_context_asset_id;
          if (!handoffEvidence) {
            throw new Error("此身分無法記錄客戶聯繫證據，且案件沒有可引用的交接證據，請改由客服人員記錄回覆內容後再結案。");
          }
          noticeAssetId = handoffEvidence;
        }
        const resolved = await api.resolveCase(id, etag, {
          resolution_code: resolutionCode, resolution_summary: resolutionSummary,
          customer_notice_evidence_id: noticeAssetId,
        }, key);
        if (notice) {
          // Only record this round's notice in the customer-visible timeline
          // once resolve has actually accepted it as this round's own result
          // -- logging the interaction *before* resolve let a rejected
          // attempt (e.g. an unsupported closure claim) leave a fabricated
          // "customer was emailed" record behind even though the case never
          // actually closed (UC-14 拒絕不寫歷程). A failure here is
          // best-effort only: the case is already resolved by this point,
          // so it must not be reported as if the resolve itself failed.
          await api.addInteraction(id, resolved.etag, {
            channel: "email", direction: "outbound", occurred_at: notice.occurredAt,
            content_asset_id: notice.assetId, summary: `已回覆客戶，處置結果：${resolutionSummary}`,
          }, stableIdempotencyKey("log_resolution_notice", signature)).catch(() => {});
        }
        return resolved;
      },
    );
  };
  const reopen = (reasonCode: string, note: string) => act(
    "reopen_service_case", `reopen:${currentCase?.version ?? ""}:${reasonCode}:${note}`,
    (etag, key) => api.reopenCase(id, etag, { reason_code: reasonCode, note }, key),
  );
  const draft = () => act(
    "draft_service_response", `draft:${currentCase?.version ?? ""}`,
    (etag, key) => api.draftResponse(id, etag, { knowledge_version: "kb-2026.11", approved_source_refs: [], intent: "status", requested_tone: "professional", model_policy_version: "local-drafting-v1" }, key),
  );
  const panel: M13View<AppealRefundModel> = state.kind === "ready" ? {
    kind: "ready", value: {
      case: state.value.case,
      draft: latestDraft(state.value.responses.items),
      response: latestResponse(state.value.responses.items),
    },
  } : { kind: "loading" };
  return <><ActionError error={error} /><CaseDetail
    state={state}
    onReload={reload}
    onEscalate={escalate}
    onResolve={resolve}
    onReopen={reopen}
    onDraftResponse={draft}
    interactionPageNumber={interactionPagination.pageNumber}
    responsePageNumber={responsePagination.pageNumber}
    onNextInteractionPage={interactionPagination.next}
    onPreviousInteractionPage={interactionPagination.canGoPrevious ? interactionPagination.previous : null}
    onNextResponsePage={responsePagination.next}
    onPreviousResponsePage={responsePagination.canGoPrevious ? responsePagination.previous : null}
  /><AppealRefundPanel state={panel} onReload={reload} onApproveDraft={() => setError("請在草稿產生後由不同客服人員核准。")} onSendResponse={() => setError("回覆需引用已核准的草稿。")} /></>;
}

function latestDraft(entries: CaseResponseTimelineItem[]): ResponseDraft | null {
  for (const entry of [...entries].reverse()) {
    if ("record_type" in entry && entry.draft) return entry.draft;
  }
  return null;
}

function latestResponse(entries: CaseResponseTimelineItem[]): ServiceResponse | null {
  for (const entry of [...entries].reverse()) {
    if ("record_type" in entry && entry.response) return entry.response;
  }
  return null;
}

// ------------------------------------------------------------------- M14
export function ReconciliationScreen({ fetcher, identity }: ScreenProps) {
  const api = useMemo(() => new FetchM14Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const [state, reload] = useViewState<M14View<M14Page<ReconciliationItem>>>(
    () => api.listReconciliationItems({ limit: 50 }).then((page) => page.items.length ? { kind: "ready" as const, value: page }
      : { kind: "empty" as const, message: "沒有待對帳項目（匯入清算檔後產生）。" }).catch((failure) => m14Failed<M14Page<ReconciliationItem>>(failure)),
    { kind: "loading" }, [api],
  );
  const resolve = async (itemId: string, decision: "match" | "correct_mapping" | "accept_timing" | "reject" | "escalate", reasonCode: string) => {
    try {
      const row = state.kind === "ready" ? state.value.items.find((item) => (item as unknown as { id: string }).id === itemId) : undefined;
      await api.resolveReconciliationItem(itemId, etagOf(row), { decision, reason_code: reasonCode, evidence_asset_id: await attachSyntheticEvidence(fetcher, `reconciliation ${itemId}`) }, idempotencyKey("resolve_reconciliation_item"));
      setError(null);
      reload();
    } catch (failure) { setError(describe(failure)); }
  };
  return <><ActionError error={error} /><RecoveryLink kind="refund" roles={identity?.roles} /><FinanceWorkbench state={state} onResolve={resolve} onReload={reload} /></>;
}

export function RefundScreen({ path, template, fetcher, identity }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM14Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const refundPagination = useCursorPagination();
  const [list, reloadList] = useViewState<M14View<M14Page<Refund>>>(
    () => api.listRefunds({ limit: 50, cursor: refundPagination.cursor, asOf: refundPagination.asOf }).then((page) => page.items.length ? { kind: "ready" as const, value: page }
      : { kind: "empty" as const, message: "目前沒有退款案件。" }).catch((failure) => m14Failed<M14Page<Refund>>(failure)),
    { kind: "loading" }, [api, refundPagination.cursor, refundPagination.asOf],
  );
  const [state, reload] = useViewState<M14View<Refund>>(
    () => id ? api.getRefund(id).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m14Failed<Refund>(failure)) : Promise.resolve({ kind: "empty", message: "" }),
    { kind: "loading" }, [api, id],
  );
  const decide = async (decision: "approve" | "reject" | "request_changes", reasonCode: string) => {
    if (!id) return;
    try {
      const current = await api.getRefund(id);
      await api.approveRefund(id, current.etag, { decision, reason_code: reasonCode }, idempotencyKey("approve_refund"));
      setError(null);
      refundPagination.reset();
      reloadList();
      reload();
    } catch (failure) { setError(describe(failure)); }
  };
  return <><ActionError error={error} /><RecoveryLink kind="refund" roles={identity?.roles} /><RefundList
    state={list}
    onOpen={(refundId) => navigate(`/finance/refunds/${refundId}`)}
    onReload={reloadList}
    pageNumber={refundPagination.pageNumber}
    onNextPage={refundPagination.next}
    onPreviousPage={refundPagination.canGoPrevious ? refundPagination.previous : null}
  />{id && <RefundApproval state={state} onDecision={decide} onReload={reload} />}</>;
}

export function RevenueScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchM14Api("/api/v1", fetcher), [fetcher]);
  const revenuePagination = useCursorPagination();
  const [state, reload] = useViewState<M14View<M14Page<RevenueRun>>>(
    () => api.listRevenueRuns({ limit: 50, cursor: revenuePagination.cursor, asOf: revenuePagination.asOf }).then((page) => page.items.length ? { kind: "ready" as const, value: page }
      : { kind: "empty" as const, message: "目前沒有收入認列批次。" }).catch((failure) => m14Failed<M14Page<RevenueRun>>(failure)),
    { kind: "loading" }, [api, revenuePagination.cursor, revenuePagination.asOf],
  );
  return <RevenueRunList
    state={state}
    onReload={reload}
    pageNumber={revenuePagination.pageNumber}
    onNextPage={revenuePagination.next}
    onPreviousPage={revenuePagination.canGoPrevious ? revenuePagination.previous : null}
  />;
}

export function CloseScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchM14Api("/api/v1", fetcher), [fetcher]);
  const exportPagination = useCursorPagination();
  const closePagination = useCursorPagination();
  const [exportsState, reloadExports] = useViewState<M14View<M14Page<AccountingExport>>>(
    () => api.listAccountingExports({ limit: 50, cursor: exportPagination.cursor, asOf: exportPagination.asOf }).then((page) => page.items.length ? { kind: "ready" as const, value: page }
      : { kind: "empty" as const, message: "目前沒有會計匯出。" }).catch((failure) => m14Failed<M14Page<AccountingExport>>(failure)),
    { kind: "loading" }, [api, exportPagination.cursor, exportPagination.asOf],
  );
  const [closesState, reloadCloses] = useViewState<M14View<M14Page<PeriodClose>>>(
    () => api.listPeriodCloses({ limit: 50, cursor: closePagination.cursor, asOf: closePagination.asOf }).then((page) => page.items.length ? { kind: "ready" as const, value: page }
      : { kind: "empty" as const, message: "尚無可計算的關帳期間。" }).catch((failure) => m14Failed<M14Page<PeriodClose>>(failure)),
    { kind: "loading" }, [api, closePagination.cursor, closePagination.asOf],
  );
  return <CloseReadinessList
    exportsState={exportsState}
    closesState={closesState}
    onReload={() => { reloadExports(); reloadCloses(); }}
    exportPageNumber={exportPagination.pageNumber}
    closePageNumber={closePagination.pageNumber}
    onNextExportPage={exportPagination.next}
    onPreviousExportPage={exportPagination.canGoPrevious ? exportPagination.previous : null}
    onNextClosePage={closePagination.next}
    onPreviousClosePage={closePagination.canGoPrevious ? closePagination.previous : null}
  />;
}

export function AuditEvidenceScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchM14Api("/api/v1", fetcher), [fetcher]);
  const [exportState, setExportState] = useState<M14View<EvidenceExport> | null>(null);
  const [state, reload] = useViewState<M14View<M14Page<AuditEventRow>>>(
    () => api.listAuditEvents({ limit: 50 }).then((page) => page.items.length ? { kind: "ready" as const, value: page }
      : { kind: "empty" as const, message: "沒有稽核事件。" }).catch((failure) => m14Failed<M14Page<AuditEventRow>>(failure)),
    { kind: "loading" }, [api],
  );
  const createExport = async (scope: string, subjectId: string, purpose: string) => {
    try {
      const approval = await attachSyntheticEvidence(fetcher, `evidence export approval ${subjectId}`);
      const result = await api.createEvidenceExport({ scope, subject_id: subjectId, purpose, include_restricted_aml: false, approval_record_id: approval, expires_at: addDays(7) }, idempotencyKey("create_evidence_export"));
      setExportState({ kind: "ready", value: result.value });
    } catch (failure) { setExportState(m14Failed<EvidenceExport>(failure)); }
  };
  return <AuditEvidenceWorkbench auditState={state} exportState={exportState} onCreateExport={createExport} onReload={reload} />;
}

// --------------------------------------------------------------- platform
export function AccessScreen({ fetcher, identity }: ScreenProps) {
  return <><PeopleWorkbench fetcher={fetcher} identity={identity} />{identity?.roles.includes("platform_admin") && <LegacyAccessDirectory />}</>;
}

function LegacyAccessDirectory() {
  const [identities, setIdentities] = useState<DevIdentity[] | null>(null);
  useEffect(() => { fetchDevIdentities().then(setIdentities).catch(() => setIdentities(null)); }, []);
  if (!identities) return <section className="panel"><p>此環境未提供開發身分；存取由正式身分提供者管理。</p></section>;
  const groups = [...new Set(identities.map((row) => row.group))];
  return (
    <details className="panel">
      <summary>開發用合成身分（{identities.length}）</summary>
      <p>右上角可切換身分；每個身分只具備表列角色，職責分離由各模組在伺服器端檢查。</p>
      {groups.map((group) => (
        <table key={group} className="data">
          <caption>{group}</caption>
          <thead><tr><th>身分</th><th>角色</th><th>類型</th></tr></thead>
          <tbody>{identities.filter((row) => row.group === group).map((row) => (
            <tr key={row.key}><td>{row.label}</td><td>{row.roles.join(", ")}</td><td>{row.actor_type}</td></tr>
          ))}</tbody>
        </table>
      ))}
    </details>
  );
}

interface WorldStatus {
  bound_modules: string[];
  workers: string[];
  relayed_events: number;
  pending_retries: { event_id: string; target: string; attempts: number }[];
  recent_deliveries: { event_type: string; producer: string; target: string; status: string; code: string; at: string }[];
  failures: { event_type: string | null; target: string }[];
}

export function OperationsScreen({ fetcher, identity }: ScreenProps) {
  const showTelemetry = identity?.roles.some((role) => ["platform_admin", "internal_auditor", "platform_worker"].includes(role));
  return <>
    <RecoveryWorkbench key={identity?.actor_id} fetcher={fetcher} roles={identity?.roles ?? []} />
    {showTelemetry && <details className="panel">
      <summary>平台事件與背景作業</summary>
      <OperationsTelemetry fetcher={fetcher} />
    </details>}
  </>;
}

function OperationsTelemetry({ fetcher }: { fetcher: typeof fetch }) {
  const [status, setStatus] = useState<WorldStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = () => fetcher("/internal/platform/world").then(async (response) => {
    if (!response.ok) throw new Error(response.status === 403 ? "需要平台管理或稽核角色" : `HTTP ${response.status}`);
    setStatus((await response.json()) as WorldStatus);
    setError(null);
  }).catch((failure: unknown) => setError(describe(failure)));
  useEffect(() => { void load(); }, [fetcher]);  // eslint-disable-line react-hooks/exhaustive-deps
  if (error) return <section className="panel error" role="alert"><p>{error}</p></section>;
  if (!status) return <section className="panel" aria-busy="true"><p>載入中…</p></section>;
  return (
    <>
      <section className="panel">
        <h3>模組事件轉送（開發環境）</h3>
        <p>已轉送事件 {status.relayed_events}・背景作業 {status.workers.length}・等待重送 {status.pending_retries.length}・失敗 {status.failures.length}</p>
        <button onClick={() => void load()}>重新整理</button>
      </section>
      {status.failures.length > 0 && (
        <section className="panel error"><h3>失敗</h3><ul>{status.failures.map((row, index) => <li key={index}>{row.target} · {row.event_type ?? "背景作業"}</li>)}</ul></section>
      )}
      <section className="panel">
        <h3>最近投遞</h3>
        <table className="data">
          <thead><tr><th>事件</th><th>來源</th><th>目的</th><th>結果</th><th>代碼</th></tr></thead>
          <tbody>{[...status.recent_deliveries].reverse().map((row, index) => (
            <tr key={index}><td>{row.event_type}</td><td>{row.producer}</td><td>{row.target}</td><td>{row.status}</td><td>{row.code}</td></tr>
          ))}</tbody>
        </table>
      </section>
      <section className="panel"><h3>背景作業</h3><p>{status.workers.join("、")}</p></section>
    </>
  );
}
