import { confirmImpact, StatePanel } from "../shell/states";
// UI-01..UI-10: customers, applications, contracts, KYC/suitability, AML (M01-M04).
import { useMemo, useState } from "react";
import { ApplicationQueue, ApplicationTimeline, Customer360View, CustomerSearch, FetchM01Api, LegendFlowRegistrationReceipt, MergeReview, failedState as m01Failed } from "../features/customer_identity_application";
import type { Application, Customer, Customer360, LegendFlowRegistration, MergeCase, Page as M01Page, ViewState as M01View } from "../features/customer_identity_application/types";
import { AcceptanceWorkbench, ContractEntitlementDetail, FetchM02Api, failedState as m02Failed } from "../features/contracts_entitlements";
import type { CompanyAcceptance, Contract, Entitlement, ViewState as M02View } from "../features/contracts_entitlements/types";
import type { GateSummary } from "../features/contracts_entitlements/AcceptanceWorkbench";
import { FetchM03Api, KycWorkbench, SuitabilityDetail, failedState as m03Failed } from "../features/kyc_suitability";
import type { KycSubmission, SuitabilityAssessment, ViewState as M03View } from "../features/kyc_suitability/types";
import { MemberPortfolioScreen } from "../features/member_portfolio/MemberPortfolioScreen";
export { AmlQueueScreen, AmlCaseScreen } from "../features/aml_cft/Screens";
import { addDays, attachSyntheticEvidence, idempotencyKey, navigate, routeParam, useViewState } from "../shell/runtime";
import { ActionError, IdLookup, describe, type ScreenProps } from "./common";

// ------------------------------------------------------------------- M01
export function CustomerSearchScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchM01Api("/api/v1", fetcher), [fetcher]);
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

export function Customer360Screen({ path, template, fetcher }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM01Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const [registrationId, setRegistrationId] = useState<string | null>(null);
  const [mergeCaseId, setMergeCaseId] = useState<string | null>(null);
  const [state, reload] = useViewState<M01View<Customer360>>(
    () => id ? api.getCustomer360(id).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m01Failed<Customer360>(failure)) : Promise.resolve({ kind: "empty", message: "請輸入客戶 ID。" }),
    { kind: "loading" }, [api, id],
  );
  const [registration, reloadRegistration] = useViewState<M01View<LegendFlowRegistration>>(
    () => registrationId ? api.getLegendFlowRegistration(registrationId).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m01Failed<LegendFlowRegistration>(failure)) : Promise.resolve({ kind: "empty" as const, message: "輸入 LegendFlow 註冊收件 ID 後可檢視來源版本與例外。" }),
    { kind: "loading" }, [api, registrationId],
  );
  const [merge, reloadMerge] = useViewState<M01View<MergeCase>>(
    () => mergeCaseId ? api.getMerge(mergeCaseId).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m01Failed<MergeCase>(failure)) : Promise.resolve({ kind: "empty" as const, message: "尚未選擇疑似重複覆核案件。" }),
    { kind: "loading" }, [api, mergeCaseId],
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
  const requestCorrection = async (requestedFields: string[], reasonCode: string) => {
    if (!registrationId) return;
    try {
      const current = await api.getLegendFlowRegistration(registrationId);
      await api.requestLegendFlowCorrection(registrationId, current.etag, { requested_fields: requestedFields, reason_code: reasonCode }, idempotencyKey("request_legendflow_correction"));
      setError(null);
      reloadRegistration();
    } catch (failure) { setError(describe(failure)); }
  };
  const decideMerge = async (decision: "approve" | "reject", reasonCode: string) => {
    if (!mergeCaseId) return;
    try {
      const current = await api.getMerge(mergeCaseId);
      await api.decideMerge(mergeCaseId, current.etag, { decision, reason_code: reasonCode }, idempotencyKey("decide_customer_merge"));
      setError(null);
      reloadMerge();
      reloadRegistration();
    } catch (failure) { setError(describe(failure)); }
  };
  const registrationPanel = <>
    <RegistrationLookup onOpen={(registration) => { setRegistrationId(registration); setMergeCaseId(null); }} />
    {registrationId && <LegendFlowRegistrationReceipt state={registration} onReload={reloadRegistration} onRequestCorrection={requestCorrection} onOpenMerge={setMergeCaseId} />}
    {mergeCaseId && <MergeReview state={merge} onReload={reloadMerge} onDecision={decideMerge} />}
  </>;
  return <><ActionError error={error} /><Customer360View state={state} onReload={reload} onEdit={edit} registrationPanel={registrationPanel} /></>;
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
function gatesFrom(application: Application | null): GateSummary {
  const item = application;
  return {
    kyc: item?.kyc_status === "approved" || item?.kyc_status === "rejected" || item?.kyc_status === "refresh_required" ? item.kyc_status : "pending",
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

export function AcceptanceScreen({ path, template, fetcher }: ScreenProps) {
  const id = routeParam(path, template);
  const m01 = useMemo(() => new FetchM01Api("/api/v1", fetcher), [fetcher]);
  const m02 = useMemo(() => new FetchM02Api("/api/v1", fetcher), [fetcher]);
  const m03 = useMemo(() => new FetchM03Api("/api/v1", fetcher), [fetcher]);
  const [application, setApplication] = useState<Application | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [state, reload, setState] = useViewState<M02View<CompanyAcceptance>>(
    () => id ? m01.getApplication(id).then((result) => {
      setApplication(result.value);
      return { kind: "empty" as const, message: result.value.company_accepted_at
        ? `申請已於 ${new Date(result.value.company_accepted_at).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" })} 由公司承接。`
        : `申請狀態：${result.value.state}。尚未作出公司承接決策。` };
    }).catch((failure) => m02Failed<CompanyAcceptance>(failure)) : Promise.resolve({ kind: "empty", message: "" }),
    { kind: "loading" }, [m01, id],
  );
  const [assessments, reloadAssessments] = useViewState<M03View<SuitabilityAssessment[]>>(
    () => id ? m03.listSuitabilityAssessments(id).then((result) => result.items.length
      ? { kind: "ready" as const, value: result.items }
      : { kind: "empty" as const, message: "此申請尚無適合度評估紀錄。" })
      .catch((failure) => m03Failed<SuitabilityAssessment[]>(failure))
      : Promise.resolve({ kind: "empty" as const, message: "" }),
    { kind: "loading" }, [m03, id],
  );
  if (!id) return <IdLookup label="申請 ID" base="/applications" />;
  const decide = async (decision: "accept" | "reject" | "request_changes", reasonCode: string) => {
    try {
      const current = await m01.getApplication(id);
      const value = current.value;
      if (!value.customer_signature_id) throw new Error("申請尚無客戶簽署紀錄，無法送出公司決策。");
      const body: Record<string, unknown> = {
        decision, reason_code: reasonCode, package_version_id: value.package_version_id,
        customer_signature_id: value.customer_signature_id,
      };
      if (decision === "accept") {
        if (!value.kyc_submission_id || !value.suitability_assessment_id || !value.business_clearance_id) {
          throw new Error("必要 gate 紀錄尚未齊全，無法接受申請。");
        }
        Object.assign(body, {
          kyc_submission_id: value.kyc_submission_id,
          suitability_assessment_id: value.suitability_assessment_id,
          business_clearance_id: value.business_clearance_id,
          intended_effective_at: new Date().toISOString(), payment_condition_version: "payment-terms-2026.11",
        });
      }
      const result = await m02.decideCompanyAcceptance(id, current.etag, body, idempotencyKey("decide_company_acceptance"));
      setState({ kind: "ready", value: result.value });
      setError(null);
    } catch (failure) { setError(describe(failure)); }
  };
  return (
    <>
      <ActionError error={error} />
      <AcceptanceWorkbench
        state={state}
        gates={gatesFrom(application)}
        applicationStatus={application ? {
          applicationState: application.state,
          companyAcceptedAt: application.company_accepted_at,
          contractId: application.contract_id ?? null,
        } : null}
        onDecide={decide}
        onReload={reload}
      />
      <SuitabilityHistory state={assessments} onReload={reloadAssessments} />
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

export function ContractScreen({ path, template, fetcher }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM02Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const [contract, reload] = useViewState<M02View<Contract>>(
    () => id ? api.getContract(id).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m02Failed<Contract>(failure)) : Promise.resolve({ kind: "empty", message: "" }),
    { kind: "loading" }, [api, id],
  );
  const customerId = contract.kind === "ready" ? (contract.value as unknown as { customer_id: string }).customer_id : null;
  const [entitlements, reloadEntitlements] = useViewState<M02View<Entitlement[]>>(
    () => customerId ? api.listCustomerEntitlements(customerId).then((page) => page.items.length
      ? { kind: "ready" as const, value: page.items.filter((row) => (row as unknown as { contract_id: string }).contract_id === id) }
      : { kind: "empty" as const, message: "此契約尚無服務權限。" }).catch((failure) => m02Failed<Entitlement[]>(failure))
      : Promise.resolve({ kind: "loading" }),
    { kind: "loading" }, [api, customerId],
  );
  if (!id) return <IdLookup label="契約 ID" base="/contracts" />;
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
  const terminate = async (reasonCode: string, evidenceId: string) => {
    try {
      const current = await api.getContract(id);
      if (contract.kind !== "ready" || contract.value.version !== current.value.version) {
        setError("契約已修改，請重新載入並比較後再決定。");
        return;
      }
      const effective = addDays(30);
      if (!confirmImpact({ subject: `契約 ${id}`, version: current.value.version,
        amount: "待財會評估", effective, consequence: "申請終止服務並啟動退費評估" })) return;
      const evidence = evidenceId || await attachSyntheticEvidence(fetcher, `termination request ${id}`, "customer_confidential");
      await api.terminateContract(id, current.etag, { requested_at: new Date().toISOString(), effective_at: effective, reason_code: reasonCode, customer_request_evidence_id: evidence, refund_evaluation_required: true }, idempotencyKey("terminate_contract"));
      setError(null);
      reload();
    } catch (failure) { setError(describe(failure)); }
  };
  return <><ActionError error={error} />
    {contract.kind === "ready" && contract.value.state === "terminated" &&
      <StatePanel kind="terminal" status="已終止" effective={contract.value.terminated_at ?? "未提供"}
        impact={`契約 ${id} 的對應服務`} />}
    <ContractEntitlementDetail contractState={contract} entitlementsState={entitlements} onSuspend={suspend} onTerminate={terminate} onReload={() => { reload(); reloadEntitlements(); }} /></>;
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
  return <ContractEntitlementDetail contractState={{ kind: "empty", message: "全客戶服務權限一覽（選擇契約可看單一契約）。" }} entitlementsState={state} onSuspend={() => undefined} onTerminate={() => undefined} onReload={() => undefined} />;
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
