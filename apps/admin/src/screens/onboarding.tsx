import { confirmImpact, StatePanel } from "../shell/states";
// UI-01..UI-10: customers, applications, contracts, KYC/suitability, AML (M01-M04).
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { ApplicationQueue, ApplicationTimeline, Customer360View, CustomerSearch, FetchM01Api, LegendFlowRegistrationReceipt, MergeReview, ReceiptContext, RegistrationQueue, RegistrationReviewPanel, failedState as m01Failed } from "../features/customer_identity_application";
import type { Application, Customer, Customer360, LegendFlowRegistration, MergeCase, Page as M01Page, ViewState as M01View } from "../features/customer_identity_application/types";
import { M02ApiError, AcceptanceWorkbench, ContractChangePanel, ContractEntitlementDetail, FetchM02Api, failedState as m02Failed } from "../features/contracts_entitlements";
import { canRecord, matchesManualRenewal, matchesPeriod, renewalBillingLabel, renewalPeriod } from "../features/contracts_entitlements/renewalInstruction";
import type { RenewalInstruction, RenewalRequest, TerminationRequest } from "../features/contracts_entitlements";
import { request as subscriptionRequest, type Progress } from "../features/subscriptions/api";
import { canReadRefund } from "../features/subscriptions/refund";
import { CaseDrawer } from "../features/subscriptions/CaseDrawer";
import { instantMicros } from "../features/analytics/AnalyticsTime";
import type { AcceptanceReview, ChangeLookup, CompanyAcceptance, Contract, Entitlement, ViewState as M02View } from "../features/contracts_entitlements/types";
import { acquire, reconcile, scopeOf, useAcceptanceHold } from "../features/contracts_entitlements/acceptanceCommand";
import { changeDigest, reconcileChange, reserveChange, useChangeHold, type ChangeOperation } from "../features/contracts_entitlements/contractCommand";
import type { DecisionDraft, GateSummary } from "../features/contracts_entitlements/AcceptanceWorkbench";
import { FetchM03Api, KycWorkbench, SuitabilityDetail, failedState as m03Failed } from "../features/kyc_suitability";
import { AvailableServices } from "../features/matching/AvailableServices";
import type { KycSubmission, SuitabilityAssessment, ViewState as M03View } from "../features/kyc_suitability/types";
import { MemberPortfolioScreen } from "../features/member_portfolio/MemberPortfolioScreen";
export { AmlQueueScreen, AmlCaseScreen } from "../features/aml_cft/Screens";
import { addDays, attachSyntheticEvidence, idempotencyKey, navigate, routeParam, useViewState } from "../shell/runtime";
import { ActionError, IdLookup, describe, type ScreenProps } from "./common";

// ------------------------------------------------------------------- M01
const registrationReaders = ["cms_operator", "cms_supervisor", "kyc_reviewer", "suitability_reviewer", "internal_auditor", "platform_admin"];

type ReceiptScope = { identity: NonNullable<ScreenProps["identity"]>; fetcher: typeof fetch; api: FetchM01Api };

function canReadRegistrations(identity: ScreenProps["identity"]): identity is ReceiptScope["identity"] {
  return !!identity?.roles.some(role => registrationReaders.includes(role));
}

function ReceiptQueue({ api, identity, fetcher, customerId }: ReceiptScope & { customerId?: string }) {
  return <RegistrationQueue api={api} identityKey={identity.key} session={fetcher} customerId={customerId}
    allowCorrectionFilter={identity.roles.includes("cms_operator")} onOpen={row => {
      const query = new URLSearchParams({ registration: row.id, version: String(row.version) });
      if (!customerId) query.set("from", "registrations");
      navigate(`/customers/${encodeURIComponent(row.customer_id)}?${query}`);
    }} />;
}

export function CustomerSearchScreen({ fetcher, search, identity }: ScreenProps) {
  const api = useMemo(() => new FetchM01Api("/api/v1", fetcher), [fetcher]);
  if (!canReadRegistrations(identity)) return <CustomerDirectory api={api} />;
  if (search === "registrations") return <>
    <button type="button" onClick={() => navigate("/customers")}>返回客戶搜尋</button>
    <ReceiptQueue api={api} identity={identity} fetcher={fetcher} />
  </>;
  return <>
    <button type="button" className="worklist-reload" onClick={() => navigate("/customers?registrations")}>網站註冊收件</button>
    <CustomerDirectory api={api} />
  </>;
}

function CustomerDirectory({ api }: { api: FetchM01Api }) {
  const [filters, setFilters] = useState({ customerNumber: "", name: "", phoneTail: "" });
  const [state] = useViewState<M01View<Customer[]>>(
    () => api.listCustomers({ limit: 50 }).then((page) => {
      const items = page.items.filter((row) => {
        const text = JSON.stringify(row);
        return (!filters.name || text.includes(filters.name)) && (!filters.phoneTail || text.includes(filters.phoneTail))
          && (!filters.customerNumber || text.includes(filters.customerNumber));
      });
      return items.length ? { kind: "ready" as const, value: items } : { kind: "empty" as const, message: "沒有符合條件的客戶。" };
    }).catch((error) => m01Failed<Customer[]>(error)),
    { kind: "loading" }, [api, filters],
  );
  return <CustomerSearch state={state} onSearch={setFilters} onOpen={(id) => navigate(`/customers/${id}`)} />;
}

export function Customer360Screen({ path, template, fetcher, identity, search }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM01Api("/api/v1", fetcher), [fetcher, id]);
  const [error, setError] = useState<string | null>(null);
  const [state, reload, setState] = useViewState<M01View<Customer360>>(
    () => id ? api.getCustomer360(id).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m01Failed<Customer360>(failure)) : Promise.resolve({ kind: "empty", message: "請輸入客戶 ID。" }),
    { kind: "loading" }, [api, id],
  );
  if (!id) return <IdLookup label="客戶 ID" base="/customers" hint="也可以從「客戶搜尋與總覽」點選客戶。" />;
  const edit = async () => {
    const name = window.prompt("新的顯示名稱");
    if (!name) return;
    try {
      const current = await api.getCustomer(id);
      await api.updateCustomer(id, current.etag, { display_name: name }, idempotencyKey("update_customer"));
      setError(null);
      reload();
    } catch (failure) { setError(describe(failure)); }
  };
  // Update the summary around a review without unmounting the review itself.
  const refresh = () => api.getCustomer360(id).then(result => setState({ kind: "ready", value: result.value }),
    (failure) => setState(m01Failed<Customer360>(failure)));
  // Customer360View mounts the panel only after the authorized customer GET.
  const registrationPanel = identity &&
    <RegistrationPanel api={api} customerId={id.toLowerCase()} identity={identity} fetcher={fetcher} search={search} onReviewed={refresh} />;
  const cases = state.kind === "ready" ? state.value.identity_review?.case_ids ?? [] : [];
  const identityPanel = state.kind === "ready" && identity && cases.length > 0 &&
    <IdentityCases api={api} customer={state.value.customer} cases={cases} identity={identity} onReload={reload} />;
  return <>
    <ActionError error={error} />
    <Customer360View state={state} onReload={reload} onEdit={edit} registrationPanel={registrationPanel}
      identityPanel={identityPanel} roles={identity?.roles} />
    {identity?.roles.includes("sales") && <AvailableServices key={`${identity.key}:${id}`} fetcher={fetcher} customerId={id.toLowerCase()} />}
  </>;
}

// A duplicate can be suspected before the website sends any registration, so the review also opens from the customer.
function IdentityCases({ api, customer, cases, identity, onReload }: {
  api: FetchM01Api; customer: Customer; cases: string[]; identity: ReceiptScope["identity"]; onReload: () => void;
}) {
  const [caseId, setCaseId] = useState<string | null>(null);
  const subject = useMemo(() => ({ row: { id: customer.id, tenant_id: customer.tenant_id, customer_id: customer.id, duplicate_review_case_ids: cases },
    close: () => setCaseId(null) }), [customer, cases]);
  const { error, drawer } = useMergeCase(api, caseId, identity, onReload);
  return <ReceiptContext.Provider value={{ customerId: customer.id, tenantId: customer.tenant_id, receipt: subject, select: () => undefined }}>
    <div className="work-actions">{cases.map(id => <button key={id} type="button" onClick={() => setCaseId(id)}>核對身分案 {id}</button>)}</div>
    <ActionError error={error} />
    {drawer}
  </ReceiptContext.Provider>;
}

// The drawer can be closed while a decision is on its way. Its state stays with the page that opened it.
function useMergeCase(api: FetchM01Api, caseId: string | null, identity: ReceiptScope["identity"], onDecided: () => void) {
  const [error, setError] = useState<string | null>(null);
  const [merge, reloadMerge] = useViewState<M01View<MergeCase>>(
    () => caseId ? api.getMerge(caseId).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m01Failed<MergeCase>(failure)) : Promise.resolve({ kind: "empty" as const, message: "尚未選擇疑似重複覆核案件。" }),
    { kind: "loading" }, [api, caseId],
  );
  const decide = async (decision: "approve" | "reject" | "request_changes", reasonCode: string) => {
    if (!caseId) return;
    try {
      const current = await api.getMerge(caseId);
      await api.decideMerge(caseId, current.etag, { decision, reason_code: reasonCode }, idempotencyKey("decide_customer_merge"));
      setError(null);
      reloadMerge();
      onDecided();
    } catch (failure) { setError(describe(failure)); }
  };
  const propose = identity.roles.includes("cms_operator") ? async (body: Record<string, unknown>, key: string) => {
    await api.proposeMerge(body, key);
    onDecided();
  } : undefined;
  return { error, drawer: caseId && <MergeReview state={merge} onReload={reloadMerge} onDecision={decide} onPropose={propose} /> };
}

function RegistrationPanel({ api, customerId, identity, fetcher, search, onReviewed }: ReceiptScope & {
  customerId: string; search?: string; onReviewed: () => Promise<void>;
}) {
  const [manual, setManual] = useState({ id: "", attempt: 0 });
  const path = "/customers/" + encodeURIComponent(customerId);
  const query = new URLSearchParams(search);
  const pinned = query.has("registration") || query.has("version");
  const canBrowse = canReadRegistrations(identity);
  // A 360 reader may still submit the original lookup for an API decision.
  // Never preload a queue or linked receipt for a non-reader.
  if (!canBrowse && (pinned || search === "registrations")) {
    return <StatePanel kind="denied" title="無權限查看網站註冊收件" reference="M01" />;
  }
  if (search === "registrations") return <>
    <button type="button" onClick={() => navigate(path)}>返回客戶總覽</button>
    <ReceiptQueue api={api} identity={identity} fetcher={fetcher} customerId={customerId} />
  </>;
  const registrationId = pinned ? query.get("registration") : manual.id;
  const version = query.get("version") ?? "";
  const invalid = pinned && (query.getAll("registration").length !== 1 || query.getAll("version").length !== 1
    || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(registrationId ?? "")
    || !/^[1-9][0-9]*$/.test(version) || !Number.isSafeInteger(Number(version)));
  return <>
    {canBrowse && <nav className="work-actions" aria-label="註冊收件清單">
      {query.get("from") === "registrations" &&
        <button type="button" onClick={() => navigate("/customers?registrations")}>返回收件清單</button>}
      <button type="button" onClick={() => navigate(path + "?registrations")}>查看本戶收件清單</button>
    </nav>}
    {!pinned && <RegistrationLookup onOpen={id => setManual(last => ({ id, attempt: last.attempt + 1 }))} />}
    {invalid ? <StatePanel kind="failed" title="收件連結缺少有效的收件編號或版本" reference="M01"
      retry={() => navigate(path + "?registrations")} /> : registrationId &&
      <ReceiptReview key={pinned ? search : manual.attempt} api={api} identity={identity} registrationId={registrationId} expected={pinned ? Number(version) : undefined}
        onReviewed={onReviewed} />}
  </>;
}

function ReceiptReview({ api, identity, registrationId, expected, onReviewed }: {
  api: FetchM01Api; identity: ReceiptScope["identity"]; registrationId: string; expected?: number; onReviewed: () => Promise<void>;
}) {
  const [reviewing, setReviewing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mergeCaseId, setMergeCaseId] = useState<string | null>(null);
  const [registration, reloadRegistration] = useViewState<M01View<LegendFlowRegistration>>(
    () => api.getLegendFlowRegistration(registrationId).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m01Failed<LegendFlowRegistration>(failure)),
    { kind: "loading" }, [api, registrationId],
  );
  // No original was viewed yet on a stale link. After opening the exact row,
  // keep the receipt mounted so its existing version diff can retain drafts.
  const [opened, setOpened] = useState(false);
  useLayoutEffect(() => {
    if (registration.kind === "denied") {
      setOpened(false);
      setReviewing(false);
    }
    if (registration.kind === "ready" && registration.value.version === expected) setOpened(true);
  }, [registration, expected]);
  const merge = useMergeCase(api, mergeCaseId, identity, reloadRegistration);
  const requestCorrection = async (requestedFields: string[], reasonCode: string, note?: string) => {
    try {
      const current = await api.getLegendFlowRegistration(registrationId);
      await api.requestLegendFlowCorrection(registrationId, current.etag, { requested_fields: requestedFields, reason_code: reasonCode, ...(note ? { note } : {}) }, idempotencyKey("request_legendflow_correction"));
      setError(null);
      reloadRegistration();
    } catch (failure) { setError(describe(failure)); }
  };
  if (!opened && expected !== undefined && registration.kind === "ready" && registration.value.version !== expected) {
    return <StatePanel kind="changed" viewed={String(expected)} current={String(registration.value.version)}
      differences={<p>收件版本已變更。請從本戶收件清單重新選取原件，舊版結論不會套用。</p>} />;
  }
  return <>
    <ActionError error={error ?? merge.error} />
    <LegendFlowRegistrationReceipt state={registration} onReload={reloadRegistration} onRequestCorrection={requestCorrection} onOpenMerge={setMergeCaseId}
      renderReview={canReadRegistrations(identity) ? (receipt, question) => <RegistrationReviewPanel key={receipt.id} api={api} receipt={receipt}
        started={reviewing} onStart={() => setReviewing(true)} onQuestion={question}
        onChanged={() => { void onReviewed().then(reloadRegistration); }} /> : undefined} />
    {merge.drawer}
  </>;
}

function RegistrationLookup({ onOpen }: { onOpen: (id: string) => void }) {
  const [value, setValue] = useState("");
  return <section className="m01-panel"><h2>註冊收件／補正與疑似重複</h2><form className="lookup" onSubmit={(event) => { event.preventDefault(); if (value.trim()) onOpen(value.trim()); }}>
    <label>LegendFlow 註冊收件 ID<input value={value} onChange={(event) => setValue(event.target.value)} placeholder="UUID" /></label><button type="submit">開啟收件</button>
  </form></section>;
}

export function ApplicationScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchM01Api("/api/v1", fetcher), [fetcher]);
  const [cursorTrail, setCursorTrail] = useState<(string | undefined)[]>([undefined]);
  const cursor = cursorTrail[cursorTrail.length - 1];
  const [state, reload] = useViewState<M01View<M01Page<Application>>>(
    () => api.listApplications({ limit: 50, cursor }).then((page) => page.items.length
      ? { kind: "ready" as const, value: page }
      : { kind: "empty" as const, message: "目前沒有申請案件。" })
      .catch((failure) => m01Failed<M01Page<Application>>(failure)),
    { kind: "loading" }, [api, cursor],
  );
  return <ApplicationQueue
    state={state}
    onOpen={(id) => navigate(`/applications/${id}`)}
    onReload={reload}
    pageNumber={cursorTrail.length}
    onNextPage={(nextCursor) => setCursorTrail((trail) => [...trail, nextCursor])}
    onPreviousPage={cursorTrail.length > 1 ? () => setCursorTrail((trail) => trail.slice(0, -1)) : null}
  />;
}

// ------------------------------------------------------------------- M02
function gatesFrom(application: AcceptanceReview | null): GateSummary {
  const item = application;
  return {
    kyc: item?.kyc_status ?? "pending",
    suitability: item?.suitability_status ?? "pending",
    clearance: item?.business_clearance ?? "pending",
    payment: item?.payment_status ?? "pending",
    references: {
      customerSignatureId: item?.customer_signature_id ?? null,
      kycSubmissionId: item?.kyc_submission_id ?? null,
      suitabilityAssessmentId: item?.suitability_assessment_id ?? null,
      businessClearanceId: item?.business_clearance_id ?? null,
    },
  };
}

function checkedApplication(result: Awaited<ReturnType<FetchM02Api["getAcceptanceReview"]>>, id: string) {
  const row = result.value;
  if (!row?.tenant_id || row.id?.toLowerCase() !== id.toLowerCase() || !row.customer_id || !row.package_version_id
      || !Number.isSafeInteger(row.version) || row.version < 1 || result.etag !== '"' + row.version + '"') {
    throw new Error("無法核對原申辦與版本。");
  }
  return row;
}

function acceptanceDenied(error: unknown) {
  return error instanceof M02ApiError && [401, 403, 404].includes(error.problem.status);
}

const returnErrors: Record<string, string> = {
  registration_items_unknown: "可更正的項目未知，未送出退回。請重新讀取項目。",
  item_not_in_original: "所選項目已不在客戶原件內，未送出退回。請重新讀取項目後再選。",
};

function decisionFailure(failure: unknown) {
  const known = failure instanceof M02ApiError ? returnErrors[failure.problem.code] : undefined;
  return known ? `${known}（${describe(failure)}）` : describe(failure);
}

export function AcceptanceScreen({ path, template, fetcher, identity, onDecided }: ScreenProps & { onDecided?: () => void }) {
  const id = routeParam(path, template);
  const actor = identity?.actor_type === "human" && identity.roles.includes("company_acceptor") ? identity.actor_id : "";
  const m02 = useMemo(() => new FetchM02Api("/api/v1", fetcher), [fetcher]);
  const m03 = useMemo(() => new FetchM03Api("/api/v1", fetcher), [fetcher]);
  const [loaded, setLoaded] = useState<{ source: FetchM02Api; row: AcceptanceReview }>();
  const application = loaded?.source === m02 ? loaded.row : null;
  const [error, setError] = useState<string | null>(null);
  const [state, setState] = useState<M02View<CompanyAcceptance>>({ kind: "loading" });
  const [revision, setRevision] = useState(0);
  const reload = () => setRevision(n => n + 1);
  const session = useMemo(() => ({ live: false }), [id, actor, identity?.key, m02, revision]);
  const scope = application && actor ? scopeOf(application) : null;
  const hold = useAcceptanceHold(scope, actor);

  useLayoutEffect(() => {
    if (!id) return;
    session.live = true;
    let cancelled = false;
    setError(null);
    setState({ kind: "loading" });
    if (!actor) {
      setState({ kind: "denied" });
      return;
    }
    m02.getAcceptanceReview(id).then(result => {
      if (cancelled) return;
      const row = checkedApplication(result, id);
      reconcile(row, actor);
      setLoaded({ source: m02, row });
      setState({ kind: "empty", message: result.value.company_accepted_at
        ? `申請已於 ${new Date(result.value.company_accepted_at).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" })} 由公司承接。`
        : `申請狀態：${result.value.state}。尚未作出公司承接決策。` });
    }).catch(failure => {
      if (!cancelled) setState(m02Failed<CompanyAcceptance>(failure));
    });
    return () => { cancelled = true; session.live = false; };
  }, [session, m02, id, actor]);
  const [assessments, reloadAssessments] = useViewState<M03View<SuitabilityAssessment[]>>(
    () => id && identity?.roles.includes("suitability_reviewer") ? m03.listSuitabilityAssessments(id).then((result) => result.items.length
      ? { kind: "ready" as const, value: result.items }
      : { kind: "empty" as const, message: "此申請尚無適合度評估紀錄。" })
      .catch((failure) => m03Failed<SuitabilityAssessment[]>(failure))
      : Promise.resolve({ kind: "empty" as const, message: "" }),
    { kind: "loading" }, [m03, id],
  );
  if (!id) return <IdLookup label="申請 ID" base="/applications" />;
  const decide = async (decision: CompanyAcceptance["decision"], draft: DecisionDraft) => {
    if (!session.live || !actor || !application || !scope || state.kind !== "empty" || hold || !draft.reasonCode) return;
    const reservation = acquire(scope);
    if (!reservation) return;
    const original = { actor, version: application.version, decision, key: reservation.key };
    setError(null);
    let sent = false;
    try {
      const current = await m02.getAcceptanceReview(id);
      if (!session.live) return reservation.finish();
      const value = checkedApplication(current, id);
      if (scopeOf(value) !== scope || value.customer_id !== application.customer_id) {
        setState({ kind: "denied" });
        return reservation.finish();
      }
      const applicationChanged = value.version !== application.version || value.package_version_id !== application.package_version_id
          || value.state !== application.state || value.company_accepted_at || value.contract_id
          || value.customer_signature_id !== application.customer_signature_id;
      if (applicationChanged || JSON.stringify(gatesFrom(value)) !== JSON.stringify(gatesFrom(application))) {
        reservation.save({ ...original, kind: "changed", gatesOnly: !applicationChanged });
        return reservation.finish();
      }
      if (!value.customer_signature_id) throw new Error("申請尚無客戶簽署紀錄，無法送出公司決策。");
      const body: Record<string, unknown> = {
        decision, reason_code: draft.reasonCode, package_version_id: value.package_version_id,
        customer_signature_id: value.customer_signature_id, ...(draft.items ? { correction_items: draft.items } : {}),
        ...(draft.requestedFields ? { requested_fields: draft.requestedFields } : {}),
      };
      if (decision === "accept") {
        if (!value.kyc_submission_id || !value.suitability_assessment_id || !value.business_clearance_id) {
          throw new Error("必要 gate 紀錄尚未齊全，無法接受申請。");
        }
        Object.assign(body, {
          kyc_submission_id: value.kyc_submission_id,
          suitability_assessment_id: value.suitability_assessment_id,
          business_clearance_id: value.business_clearance_id,
          intended_effective_at: draft.startsAt ?? new Date().toISOString(), payment_condition_version: "payment-terms-2026.11",
          service_capacity: draft.capacity, ...(draft.consentId ? { start_consent_evidence_id: draft.consentId } : {}),
        });
      }
      // Install the recovery marker before the write. No retry or lookup
      // may substitute a new key or a newer version for this decision.
      reservation.save({ ...original, kind: "unknown" });
      sent = true;
      const result = await m02.decideCompanyAcceptance(id, current.etag, body, original.key);
      const receipt = result.value;
      if (typeof receipt?.id === "string" && receipt.id && receipt.application_id === value.id && receipt.tenant_id === value.tenant_id
          && Number.isSafeInteger(receipt.version) && receipt.version > 0 && result.etag === '"' + receipt.version + '"'
          && receipt.actor_id === actor && receipt.decision === decision && Array.isArray(receipt.allowed_actions)
          && Array.isArray(receipt.decision_evidence_ids) && receipt.decision_evidence_ids.includes(value.customer_signature_id)
          && Number.isFinite(Date.parse(receipt.decided_at))) {
        reservation.save({ ...original, kind: "confirmed", reference: receipt.id });
        if (session.live) {
          setState({ kind: "ready", value: receipt });
          setError(null);
          onDecided?.();
        }
      }
    } catch (failure) {
      const denied = acceptanceDenied(failure);
      const problem = sent && failure instanceof M02ApiError ? failure.problem : null;
      const rejected = problem && [400, 422, 428].includes(problem.status);
      if (problem) {
        if (problem.status === 412) reservation.save({ ...original, kind: "changed" });
        else if (denied || rejected) reservation.save(null);
        else if (problem.correlation_id) reservation.save({ ...original, kind: "unknown", reference: problem.correlation_id });
      }
      if (session.live) {
        if (denied) setState({ kind: "denied" });
        else if (!sent) setState(m02Failed<CompanyAcceptance>(failure));
        else if (rejected) setError(decisionFailure(failure));
      }
    }
    reservation.finish();
  };
  return (
    <>
      <ActionError error={error} />
      {!application && state.kind === "loading" ? <p role="status">公司承接決定載入中…</p> : <AcceptanceWorkbench
        key={JSON.stringify([id, identity?.key, actor])}
        hold={hold}
        state={state}
        gates={gatesFrom(application)}
        applicationStatus={application ? {
          applicationState: application.state,
          companyAcceptedAt: application.company_accepted_at,
          contractId: application.contract_id,
        } : null}
        review={application}
        onDecide={decide}
        onReload={reload}
      />}
      {identity?.roles.includes("suitability_reviewer") && <SuitabilityHistory state={assessments} onReload={reloadAssessments} />}
    </>
  );
}

function SuitabilityHistory({ state, onReload }: { state: M03View<SuitabilityAssessment[]>; onReload: () => void }) {
  if (state.kind === "loading") return <section className="panel" aria-busy="true"><p role="status">正在讀取適合度評估紀錄…</p></section>;
  if (state.kind === "denied") return <section className="panel"><p role="alert">目前身分沒有讀取適合度評估紀錄的權限。</p></section>;
  if (state.kind === "error") return <section className="panel"><p role="alert">{state.problem.code}（{state.problem.correlation_id}）<button onClick={onReload}>重試</button></p></section>;
  if (state.kind === "empty") return <section className="panel"><h3>適合度評估紀錄</h3><p>{state.message}</p></section>;
  if (state.kind === "processing") return <section className="panel"><p role="status">適合度資料處理中，收據：{state.receiptId}</p></section>;
  return <section className="panel"><h3>適合度評估紀錄</h3>
    {(state.kind === "stale" || state.kind === "conflict") && <p role={state.kind === "conflict" ? "alert" : "status"}>{state.message}<button onClick={onReload}>重新整理</button></p>}
    <table><thead><tr><th>評估時間</th><th>結果</th><th>規則版本</th><th>開啟</th></tr></thead><tbody>{state.value.map((assessment) => (
      <tr key={assessment.id}><td>{assessment.assessed_at ?? "尚未完成"}</td><td>{assessment.state}</td><td>{assessment.rule_version}</td><td><button onClick={() => navigate(`/suitability/assessments/${assessment.id}`)}>查看評估</button></td></tr>
    ))}</tbody></table>
  </section>;
}

const changeErrors: Record<string, string> = {
  renewal_specialist_required: "暫停代登，請先交專責人員處理。既有服務仍依原約履行。",
  renewal_period_mismatch: "服務期間或項目有變，請重新載入契約並核對本期全部服務。",
  renewal_notice_mismatch: "未儲存，請核對本人原件、意願及時間。",
  renewal_authorization_unavailable: "本期已付款或無法授權，未變更續訂意願。",
  renewal_instruction_unchanged: "此意願已登記，請重新載入契約查核。",
  service_period_overlap: "新期間與目前期間重疊，會重複收費，未儲存。請修正起始日。",
  service_period_gap: "新期間與目前期間之間有空窗，未儲存。請修正起始日。",
  customer_consent_required: "條件已變更，需先取得客戶同意，未儲存。",
  company_capability_not_approved: "此服務尚未獲准啟用，未儲存。請核對公司核准狀態。",
  subscription_terms_unavailable: "請重新核對核定方案與固定費用，未儲存。",
  contract_not_amendable: "契約目前不可變更，未儲存。",
  termination_already_registered: "此契約已登記終止，請重新載入。",
  contract_termination_registered: "此契約已登記終止，不能再續約。",
  stale_version: "契約已修改，請重新載入並比較後再決定。",
};

function changeFailure(failure: unknown) {
  const known = failure instanceof M02ApiError ? changeErrors[failure.problem.code] : undefined;
  if (failure instanceof M02ApiError && known && failure.problem.code.startsWith("renewal_")) {
    return known + (failure.problem.correlation_id ? `（參考識別 ${failure.problem.correlation_id}）` : "");
  }
  if (known) return `${known}（${describe(failure)}）`;
  return describe(failure);
}

function sameInstant(actual: string | null | undefined, expected: string | null) {
  if (typeof actual !== "string" || typeof expected !== "string") return false;
  const instant = instantMicros(actual);
  return instant !== null && instant === instantMicros(expected);
}

function readableEntitlement(row: Entitlement, contract: Contract) {
  const start = instantMicros(row.valid_from);
  const end = instantMicros(row.valid_until);
  return typeof row.id === "string" && !!row.id && typeof row.contract_id === "string" && !!row.contract_id
    && typeof row.service_code === "string" && !!row.service_code && Number.isSafeInteger(row.version) && row.version > 0
    && start !== null && end !== null && start < end
    && Array.isArray(row.allowed_actions) && Array.isArray(row.restriction_codes)
    && ["locked", "eligible", "active", "suspended", "expired", "revoked"].includes(row.state)
    && (row.contract_id !== contract.id || contract.state !== "terminated" || ["revoked", "expired"].includes(row.state));
}

export function ContractScreen(props: ScreenProps) {
  const id = routeParam(props.path, props.template);
  if (!id) return <IdLookup label="契約 ID" base="/contracts" />;
  const operator = props.identity?.actor_type === "human" && props.identity.roles.includes("contract_operator");
  return <ContractCase key={JSON.stringify([id, props.identity?.key, props.identity?.actor_id, operator])} operator={operator}
    linkRefund={props.identity?.actor_type === "human" && canReadRefund(props.identity.roles)}
    id={id} fetcher={props.fetcher} actor={props.identity?.actor_id ?? ""} />;
}

function ContractCase({ id, fetcher, actor, operator, linkRefund }: { id: string; fetcher: typeof fetch; actor: string; operator: boolean; linkRefund: boolean }) {
  const api = useMemo(() => new FetchM02Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const session = useMemo<{ live: boolean; lookup?: ChangeLookup }>(() => ({ live: false }), [api, id, actor]);
  const [recovered, setRecovered] = useState<ChangeOperation>();
  const recoveryStatus = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    session.live = true;
    return () => { session.live = false; };
  }, [session]);
  const [contract, reload] = useViewState<M02View<Contract>>(
    async () => {
      const lookup = session.lookup;
      session.lookup = undefined;
      try {
        const { value, etag } = await api.getContract(id, lookup);
        if (value.id !== id || !value.tenant_id || !value.customer_id || !Number.isSafeInteger(value.version)
          || value.version < 1 || etag !== '"' + value.version + '"') throw new Error("無法核對契約版本。");
        if (session.live) setRecovered(reconcileChange(value, actor, lookup));
        return { kind: "ready", value };
      } catch (failure) { return m02Failed<Contract>(failure); }
    },
    { kind: "loading" }, [session],
  );
  const currentContract = contract.kind === "ready" ? contract.value : null;
  useLayoutEffect(() => {
    // The original query button disappears after verification.
    if (recovered && currentContract) recoveryStatus.current?.focus();
  }, [recovered, currentContract]);
  const [entitlements, reloadEntitlements] = useViewState<M02View<Entitlement[]>>(
    async () => {
      if (!currentContract) return { kind: "loading" };
      try {
        const rows = new Map<string, Entitlement>();
        const { customer_id, tenant_id } = currentContract;
        let page = await api.listCustomerEntitlements(customer_id);
        const asOf = page.as_of;
        const cursors = new Set<string>();
        for (;;) {
          if (!sameInstant(page.as_of, asOf) || !Array.isArray(page.items)) throw new Error("無法核對權益資料時點。");
          if (page.items.some(row => row.customer_id !== customer_id || row.tenant_id !== tenant_id)) return { kind: "denied" };
          for (const row of page.items) {
            if (rows.has(row.id) || !readableEntitlement(row, currentContract)) throw new Error("無法核對權益明細。");
            rows.set(row.id, row);
          }
          if (page.next_cursor === null) break;
          if (typeof page.next_cursor !== "string" || !page.next_cursor || cursors.has(page.next_cursor)) {
            throw new Error("無法確認完整權益。");
          }
          cursors.add(page.next_cursor);
          page = await api.listCustomerEntitlements(customer_id, { cursor: page.next_cursor, asOf });
        }
        return rows.size ? { kind: "ready", value: [...rows.values()] } : { kind: "empty", message: "此契約尚無服務權限。" };
      } catch (failure) { return m02Failed<Entitlement[]>(failure); }
    }, { kind: "loading" }, [api, currentContract],
  );
  // Each successful contract read starts a fresh lookup, even for the same
  // application. Never show the previous snapshot's refund during that lookup.
  const [refund, reloadRefund] = useViewState<{ source: Contract; value?: Progress["refund"] } | null>(
    async () => {
      if (!currentContract?.application_id) return null;
      const source = currentContract;
      try {
        const { value } = await subscriptionRequest<Progress>(fetcher, `/subscriptions/applications/${encodeURIComponent(source.application_id)}`);
        if (value.application_id !== source.application_id || value.contract_id !== source.id) return { source };
        // A lagging projection of the same application can still say refund=null
        // until it has observed this particular termination.
        if (source.state === "terminated" && (value.contract_state !== "terminated"
          || !sameInstant(value.termination_effective_at, source.terminated_at))) return { source };
        return { source, value: value.refund };
      } catch { /* The contract may already be terminated while finance is unavailable. */ }
      return { source };
    }, null, [fetcher, currentContract],
  );
  const freshRefund = refund?.source === currentContract ? refund : null;
  const hold = useChangeHold(currentContract, actor);
  const changing = hold?.kind === "busy";
  const [changeError, setChangeError] = useState<string | null>(null);
  const [specialistHold, setSpecialistHold] = useState<Contract>();
  const suspend = async (entitlementId: string, etag: string, reasonCode: string, evidenceRef: string) => {
    try {
      if (!confirmImpact({ subject: `契約 ${id} 的服務權限 ${entitlementId}`, version: etag,
        amount: "不適用", effective: "暫停命令生效時", consequence: "停止此項服務權限" })) return;
      const evidence = evidenceRef || await attachSyntheticEvidence(fetcher, `suspension evidence ${entitlementId}`);
      await api.suspendEntitlement(entitlementId, etag, { reason_code: reasonCode, evidence_ref: evidence }, idempotencyKey("suspend_entitlement"));
      setError(null);
      reloadEntitlements();
    } catch (failure) { setError(describe(failure)); }
  };
  const change = async (request: TerminationRequest | RenewalRequest | RenewalInstruction) => {
    const instruction = "decision" in request;
    const termination = "evidenceId" in request;
    const operation: ChangeOperation = instruction ? "record_renewal_instruction" : termination ? "terminate_contract" : "create_contract_amendment";
    if (!session.live || !currentContract || !actor || hold || (instruction && !operator)) return;
    const reservation = reserveChange(currentContract, operation);
    if (!reservation) return;
    const original = { actor, operation, version: currentContract.version, key: reservation.key, sent: new Date().toISOString(), digest: "" };
    setChangeError(null);
    setRecovered(undefined);
    let sent = false;
    try {
      const { value, etag } = await api.getContract(id);
      if (!session.live) return;
      if (value.id !== id || value.tenant_id !== currentContract.tenant_id || value.customer_id !== currentContract.customer_id
        || value.application_id !== currentContract.application_id || !value.allowed_actions.includes(operation)) {
        setChangeError("無法核對本契約或操作權限，未送出。請重新載入。");
        return;
      }
      if (original.version !== value.version || etag !== '"' + original.version + '"') {
        reservation.save({ ...original, kind: "changed" });
        return;
      }
      const [terms] = value.service_selections;
      if (!terms) throw new Error("契約條件尚未確認。");
      const period = renewalPeriod(value);
      if (!instruction && !termination && !matchesManualRenewal(currentContract, value)) {
        setChangeError("續約條件已變更，未送出。請重新載入並核對方案、服務期間、費用與客戶意願。");
        return;
      }
      if (instruction) {
        const shown = renewalPeriod(currentContract);
        if (!period || !shown || !matchesPeriod(shown, period)
          || shown.decision !== period.decision || shown.autoRenew !== period.autoRenew
          || !canRecord(value, period, request.decision)) {
          setChangeError("續訂條件已變更，未送出。請重新載入並核對本期服務及授權資格。");
          return;
        }
        if (!confirmImpact({ subject: `契約 ${id}，本期全部服務 ${period.codes.join("、")}`, version: value.version,
          effective: `原件 ${request.requested_at}，本期至 ${period.end}`, amount: "不扣款、不退款",
          consequence: (request.decision === "declined" ? "登記不續約並取消自動續訂" : "依本人原件授權自動續訂")
            + "，保留已付期間權益，不終止契約" })) return;
      } else if (!confirmImpact({ subject: `契約 ${id}`, version: value.version, effective: request.effectiveAt,
        amount: termination ? (request.refundEvaluationRequired ? "待財會評估" : "依原通知不新增退款評估")
          : `${renewalBillingLabel(value)} ${request.amount} ${terms.quoted_price.currency}`,
        consequence: termination ? "於生效時間終止此契約的服務，其他契約不受影響" : "新增接續期間；目前期間與其他契約不變" })) return;

      const body = instruction ? request : termination ? {
        requested_at: request.requestedAt, effective_at: request.effectiveAt, reason_code: request.reasonCode,
        customer_request_evidence_id: request.evidenceId, refund_evaluation_required: request.refundEvaluationRequired,
      } : {
        amendment_type: "renewal", new_package_version_id: value.package_version_id, effective_at: request.effectiveAt,
        service_selections: [{ ...terms, quoted_price: { ...terms.quoted_price, amount: request.amount } }],
        ...(request.consentId ? { customer_consent_evidence_id: request.consentId } : {}),
      };
      original.digest = await changeDigest(id, body);
      if (!session.live) return;
      original.sent = new Date().toISOString();
      reservation.save({ ...original, kind: "unknown" });
      sent = true;
      if (instruction) {
        const result = await api.recordRenewalInstruction(id, etag, request, original.key);
        const receipt = result.value;
        const recorded = receipt && renewalPeriod(receipt);
        if (receipt?.id !== id || receipt.tenant_id !== value.tenant_id || receipt.customer_id !== value.customer_id
          || receipt.application_id !== value.application_id || receipt.version !== value.version + 1
          || result.etag !== '"' + receipt.version + '"' || !period || !recorded || !matchesPeriod(period, recorded)
          || recorded.decision !== request.decision || recorded.autoRenew !== (request.decision === "authorized")) {
          if (session.live) reload();
          return;
        }
      } else if (termination) {
        const result = await api.terminateContract(id, etag, body, original.key);
        const receipt = result.value;
        if (receipt?.id !== id || receipt.tenant_id !== value.tenant_id || receipt.customer_id !== value.customer_id
          || receipt.application_id !== value.application_id || receipt.version !== value.version + 1
          || result.etag !== '"' + receipt.version + '"'
          || !sameInstant(receipt.termination_requested_at, request.requestedAt)
          || !sameInstant(receipt.termination_effective_at, request.effectiveAt)) {
          // Refresh the two timelines even if the response cannot identify the
          // original write. A GET does not release the unknown marker.
          if (session.live) reload();
          return;
        }
      } else {
        const result = await api.createContractAmendment(id, etag, body, original.key);
        const receipt = result.value;
        if (!receipt?.id || receipt.contract_id !== id || receipt.tenant_id !== value.tenant_id || receipt.customer_id !== value.customer_id
          || receipt.package_version_id !== value.package_version_id || result.etag !== '"' + (value.version + 1) + '"') return;
      }
      reservation.save({ ...original, kind: "confirmed" });
      if (session.live) reload();
    } catch (failure) {
      const problem = failure instanceof M02ApiError ? failure.problem : null;
      if (sent && problem?.status === 412) {
        reservation.save({ ...original, kind: "changed" });
      } else if (!sent || (problem && ([400, 401, 403, 404, 422, 428].includes(problem.status)
          || (problem.status === 409 && Object.hasOwn(changeErrors, problem.code))))) {
        if (sent) reservation.save(null);
        if (session.live && instruction && problem?.code === "renewal_specialist_required") setSpecialistHold(currentContract);
        if (session.live) setChangeError(sent ? changeFailure(failure) : "未送出，請核對原契約與操作儲存狀態。");
      } else if (problem?.correlation_id) {
        reservation.save({ ...original, kind: "unknown", reference: problem.correlation_id });
      }
    } finally {
      reservation.finish();
    }
  };
  return <><ActionError error={error} />
    {contract.kind === "ready" && contract.value.state === "terminated" &&
      <StatePanel kind="terminal" status="已終止" effective={contract.value.terminated_at ?? "未提供"}
        impact={`契約 ${id} 的對應服務`} />}
    {contract.kind === "error" && <button type="button" onClick={reload}>重試讀取契約</button>}
    <CaseDrawer available={contract.kind === "ready"} open="契約變更、續期與終止" title="契約變更、續期與終止影響">
      {hold?.kind === "unknown" && <StatePanel kind="unknown" request={hold.key} sent={hold.sent}
        owner="契約營運" last="尚無命令回執" query={() => {
          session.lookup = { operation: hold.operation, key: hold.key };
          reload();
        }}
        guidance={`結果尚未確認，請以原操作鍵核對回執。原版本 ${hold.version}，重新載入契約不會解除鎖定。${hold.reference ? "參考識別 " + hold.reference : ""}`} />}
      {hold?.kind === "blocked" && <p role="alert">無法核對原操作，請由原操作人查明，勿重送。</p>}
      {hold?.kind === "changed" && <p role="alert">契約已修改，請重新載入並比較後再決定。</p>}
      {hold?.kind === "confirmed" && <p role="status">已收到操作回執，請重新載入新版契約。</p>}
      {recovered && !hold && currentContract && <p ref={recoveryStatus} tabIndex={-1} role="status">已核對原操作回執，{recovered === "record_renewal_instruction"
        ? "續訂意願已登記，請核對最新一期的狀態。" : recovered === "terminate_contract"
        ? "終止通知已登記，請核對生效時間與退款狀態。" : "續約已登記，請核對新期間。"}</p>}
      {contract.kind === "ready" ? <ContractChangePanel key={contract.value.version} contract={contract.value}
        entitlements={entitlements} onReloadEntitlements={reloadEntitlements}
        linkRefund={linkRefund} refund={freshRefund?.value} loadingRefund={!freshRefund && !!contract.value.application_id} onReloadRefund={reloadRefund}
        busy={!actor || !!hold} error={changeError} onRenew={change} onTerminate={change} onInstruction={operator && specialistHold !== currentContract ? change : undefined} />
        : <p role="status">{contract.kind === "loading" ? "契約載入中…" : "契約目前無法確認。"}</p>}
      <button type="button" disabled={changing || contract.kind === "loading"} onClick={() => { setChangeError(null); reload(); }}>重新載入契約</button>
    </CaseDrawer>
    <ContractEntitlementDetail contractState={contract} entitlementsState={entitlements.kind === "ready"
      ? { ...entitlements, value: entitlements.value.filter((row) => row.contract_id === id) } : entitlements}
      onSuspend={suspend} onReload={reload} /></>;
}

export function EntitlementsScreen(props: ScreenProps) {
  const roles = props.identity?.roles ?? [];
  if (roles.some((role) => ["member", "member_portfolio_advisor", "member_portfolio_supervisor"].includes(role))) {
    return <MemberPortfolioScreen key={props.identity?.key} fetcher={props.fetcher} showWithdrawal={roles.includes("member")} />;
  }
  return <EntitlementDirectory fetcher={props.fetcher} />;
}

function EntitlementDirectory({ fetcher }: Pick<ScreenProps, "fetcher">) {
  const m01 = useMemo(() => new FetchM01Api("/api/v1", fetcher), [fetcher]);
  const m02 = useMemo(() => new FetchM02Api("/api/v1", fetcher), [fetcher]);
  const [state] = useViewState<M02View<Entitlement[]>>(
    async () => {
      try {
        const customers = await m01.listCustomers({ limit: 50 });
        const rows: Entitlement[] = [];
        for (const customer of customers.items) {
          const page = await m02.listCustomerEntitlements((customer as unknown as { id: string }).id);
          rows.push(...page.items);
        }
        return rows.length ? { kind: "ready", value: rows } : { kind: "empty", message: "目前沒有任何服務權限。" };
      } catch (failure) { return m02Failed<Entitlement[]>(failure); }
    },
    { kind: "loading" }, [m01, m02],
  );
  return <ContractEntitlementDetail contractState={{ kind: "empty", message: "全客戶服務權限一覽（選擇契約可看單一契約）。" }} entitlementsState={state} onSuspend={() => undefined} onReload={() => undefined} />;
}

// ------------------------------------------------------------------- M03
export function KycScreen({ path, template, fetcher }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM03Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const [state, reload] = useViewState<M03View<KycSubmission>>(
    () => id ? api.getKycSubmission(id).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m03Failed<KycSubmission>(failure)) : Promise.resolve({ kind: "empty", message: "" }),
    { kind: "loading" }, [api, id],
  );
  if (!id) return <IdLookup label="KYC 送件 ID" base="/kyc/submissions" />;
  const documentIds = state.kind === "ready" ? ((state.value as unknown as { document_ids?: string[] }).document_ids ?? []) : [];
  const decide = async (decision: "approve" | "reject" | "request_information") => {
    try {
      const current = await api.getKycSubmission(id);
      const evidence = documentIds.length ? documentIds : [await attachSyntheticEvidence(fetcher, `kyc verification ${id}`, "customer_confidential")];
      await api.decideKyc(id, current.etag, {
        decision, identity_verification_method: "manual_document_review", verification_evidence_ids: evidence,
        reason_code: decision === "approve" ? "evidence_confirmed" : "information_insufficient",
        ...(decision === "approve" ? { next_review_due_at: addDays(365) } : {}),
      }, idempotencyKey("decide_kyc"));
      setError(null);
      reload();
    } catch (failure) { setError(describe(failure)); }
  };
  return <><ActionError error={error} /><KycWorkbench state={state} documents={[]} onReload={reload} onDecide={decide} /></>;
}

export function SuitabilityScreen({ path, template, fetcher }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM03Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const [state, reload] = useViewState<M03View<SuitabilityAssessment>>(
    () => id ? api.getSuitabilityAssessment(id).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m03Failed<SuitabilityAssessment>(failure))
      : Promise.resolve({ kind: "empty" as const, message: "請由申請或既有深連結開啟適合度評估。" }),
    { kind: "loading" }, [api, id],
  );
  return <><ActionError error={error} /><SuitabilityDetail state={state} onReload={reload} onReassess={() => setError("重新評估需要原申請的問卷與版本資料；請從申請審查流程重新發起。")} /></>;
}
