import { canReadResearchCandidates } from "../shell/workbench";
import { confirmImpact, StatePanel } from "../shell/states";
import { ResearchWorkbench } from "../features/research/ResearchWorkbench";
// UI-11..UI-18: research candidates, review, report signature, publication, delivery (M05-M09).
import { useCandidateDecisions } from "./candidateDecisions";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { DecisionInbox, DecisionReviewOrigin } from "../features/decision/DecisionInbox";
import { INBOX_PATH, inboxLink } from "../features/decision/view";
import { M05ApiError, CandidateQueue, EvidenceInspector, FetchM05Api, failedState as m05Failed } from "../features/pantheon_intake";
import type { ResearchCandidate, ViewState as M05View } from "../features/pantheon_intake/types";
import { M06ApiError, FetchM06Api, ReviewCaseWorkspaceView, ReviewQueue, failedState as m06Failed } from "../features/agora_review";
import type { ReviewCase, ReviewCaseWorkspaceModel, ViewState as M06View } from "../features/agora_review/types";
import { FetchM07Api, M07ApiError, ReportWorkbenchView, SignatureConfirmation, SignatureRequestUnknown, failedState as m07Failed, querySigningQualification } from "../features/report_signature";
import type { ReportVersion, ReportWorkbench as ReportWorkbenchModel, ViewState as M07View } from "../features/report_signature/types";
import type { SigningCredential, SigningQualification, Versioned } from "../features/report_signature";
import { CorrectionWorkspace, FetchM08Api, PublicationMonitor, failedState as m08Failed } from "../features/publication";
import type { Page as M08Page, Publication, ViewState as M08View } from "../features/publication/types";
import { DeliveryMonitor, deliveryClient, recoveryKey, RedriveReconciliation, failedState as m09Failed } from "../features/legendflow_delivery";
import type { Delivery, Page as M09Page, ViewState as M09View } from "../features/legendflow_delivery/types";
import { attachSyntheticEvidence, idempotencyKey, navigate, routeParam, useViewState } from "../shell/runtime";
import { ActionError, IdLookup, describe, type ScreenProps, useCursorPagination } from "./common";
import { RecoveryLink } from "../features/recovery/RecoveryWorkbench";

// ------------------------------------------------------------------- M05
const candidateStage = { received: "已收件", validating: "驗證中", accepted: "通過", quarantined: "隔離", rejected: "已拒絕" };

const rejectionImpact = "停止後續候選驗證。請分別核對既有報告的簽署與發布狀態。拒絕候選無法保證停止或撤回發布。";

function canReject(row: ResearchCandidate) {
  return row.state !== "rejected" && row.allowed_actions.includes("reject_research_candidate");
}

type ConflictProps = { viewed: ResearchCandidate; reject: (row: ResearchCandidate) => void };

function QueueConflict({ api, viewed, reject }: ConflictProps & { api: FetchM05Api }) {
  const [state, reload] = useViewState<M05View<ResearchCandidate>>(
    () => api.getCandidate(viewed.id).then(({ value }) => ({ kind: "ready" as const, value }))
      .catch(failure => m05Failed<ResearchCandidate>(failure)), { kind: "loading" }, [api, viewed.id],
  );
  if (state.kind === "denied") return <p role="alert">已無權查看此候選。</p>;
  if (state.kind === "loading") return <p role="status">正在重讀候選權限與版本…</p>;
  if (state.kind !== "ready") return <StatePanel kind="failed" title="候選新版載入失敗" reference={viewed.id} retry={reload} />;
  return <CandidateConflict current={state.value} viewed={viewed} reject={reject} reload={reload} />;
}

function CandidateConflict({ current, viewed, reject, reload }: ConflictProps & {
  current: ResearchCandidate; reload: () => void;
}) {
  if (current.id !== viewed.id || current.version <= viewed.version)
    return <StatePanel kind="failed" title="候選新版載入失敗" reference={viewed.id} retry={reload} />;
  return <section>
    <p>候選 {current.id}・{candidateStage[current.state]}・{canReject(current) ? "比較後可重新決定" : "不可拒絕"}</p>
    <StatePanel kind="changed" viewed={`v${viewed.version}`} current={`v${current.version}`} differences={<>
      <p>狀態：{candidateStage[viewed.state]} → {candidateStage[current.state]}。
        驗證旗標：{viewed.validation_failure_codes.join("、") || "無"} → {current.validation_failure_codes.join("、") || "無"}。
        拒絕權限：可拒絕 → {canReject(current) ? "可拒絕" : "不可拒絕"}</p>
      {canReject(current) && <button type="button" onClick={() => reject(current)}>拒絕</button>}
    </>} />
    <button type="button" className="worklist-reload" onClick={reload}>重新載入候選</button>
  </section>;
}

function useCandidateRejection(api: FetchM05Api, reload: () => void, detailId?: string | null, detail?: ResearchCandidate, rows?: ResearchCandidate[]) {
  const { session, decisions } = useCandidateDecisions(reload, detailId);
  useLayoutEffect(() => {
    if (detail && detail.id === detailId) session.observe(detail);
    rows?.forEach(row => session.observe(row));
  }, [session, detailId, detail, rows]);
  const reject = async (candidate: ResearchCandidate) => {
    const { id, version } = candidate;
    const previous = session.snapshot().get(id);
    if (!canReject(candidate) || previous === "pending" || (previous && "unknown" in previous)) return;
    if (!confirmImpact({ subject: `研究候選 ${id}`, version,
      amount: "不適用", effective: "拒絕生效時", consequence: rejectionImpact })) return;
    const key = idempotencyKey("reject_research_candidate");
    const sent = new Date().toISOString();
    session.update(id, "pending");
    try {
      await api.rejectCandidate(id, `"${version}"`, { reason_code: "analyst_rejected" }, key);
    } catch (failure) {
      const status = failure instanceof M05ApiError ? failure.problem?.status : undefined;
      if (status === 412) session.update(id, { conflict: candidate });
      else if (status && status >= 400 && status < 500 && status !== 408)
        session.update(id, { error: describe(failure) });
      else session.update(id, { unknown: candidate, key, sent });
      return;
    }
    session.update(id);
  };
  const feedback = [...decisions].map(([id, decision]) => {
    if (detailId && (detailId !== id || detail?.id !== id)) return null;
    if (decision === "pending") return <p key={id} role="status">候選 {id} 拒絕送出中…</p>;
    if ("error" in decision) return <ActionError key={id} error={decision.error} />;
    if ("unknown" in decision) return <StatePanel key={id} kind="unknown"
      request={`候選 ${id} v${decision.unknown.version}・${decision.key}`} owner="研究覆核員"
      sent={decision.sent} last={decision.last ?? "尚無查詢結果"} guidance="請查詢候選目前狀態。"
      query={detail ? reload : () => navigate("/research/candidates/" + encodeURIComponent(id))} />;
    return detail ? <CandidateConflict key={id} current={detail} viewed={decision.conflict} reject={reject} reload={reload} />
      : <QueueConflict key={id} api={api} viewed={decision.conflict} reject={reject} />;
  });
  const available = (row: ResearchCandidate) => {
    const decision = decisions.get(row.id);
    return canReject(row) && (!decision || (decision !== "pending" && "error" in decision));
  };
  return { reject, feedback, available };
}

export function CandidateQueueScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchM05Api("/api/v1", fetcher), [fetcher]);
  const [filter, setFilter] = useState<string>("");
  const [state, reload, setView] = useViewState<M05View<ResearchCandidate[]>>(
    () => api.listCandidates({ state: filter || undefined, limit: 50 }).then((page) => page.items.length
      ? { kind: "ready" as const, value: page.items } : { kind: "empty" as const, message: "沒有研究候選。" })
      .catch((failure) => m05Failed<ResearchCandidate[]>(failure)),
    { kind: "loading" }, [api, filter],
  );
  const { reject, feedback, available } = useCandidateRejection(api, () => { setView({ kind: "loading" }); reload(); },
    undefined, undefined, state.kind === "ready" ? state.value : undefined);
  const queue = state.kind === "ready" ? { ...state, value: state.value.map(row => available(row) ? row :
    { ...row, allowed_actions: row.allowed_actions.filter(action => action !== "reject_research_candidate") }) } : state;
  return <>
    <p><a href={inboxLink()}>投資決策事件佇列</a></p>
    {(state.kind === "ready" || state.kind === "empty") && feedback}
    <CandidateQueue state={queue} onSearch={filters => filters.state === filter ? reload() : setFilter(filters.state)}
      onOpen={id => navigate(`/research/candidates/${id}`)} onReject={reject} />
  </>;
}

export function CandidateDetailScreen(props: ScreenProps) {
  if (props.path === INBOX_PATH) {
    const initialCase = new URLSearchParams(props.search).get("case") ?? undefined;
    return <DecisionInbox key={`${props.identity?.actor_id}:${initialCase ?? ""}`}
      fetcher={props.fetcher} initialCase={initialCase}
      canReadCandidates={canReadResearchCandidates(props.identity)} />;
  }
  return <CandidateEvidenceScreen {...props} />;
}

// M05 establishes candidate status only. Linked reports have independent lifecycles.
function RejectedEvidence({ candidate }: { candidate: ResearchCandidate }) {
  return <section aria-labelledby="pantheon-evidence-title" className="m05-panel">
    <h2 id="pantheon-evidence-title">證據檢視：{candidate.artifact_ref.external_id}</h2>
    <div role="status" data-state="terminal">
      <h3>已拒絕・版本 v{candidate.version}</h3>
      <p>候選 {candidate.id}・來源最後更新時間：<time dateTime={candidate.updated_at}>{candidate.updated_at}</time></p>
      <p>{rejectionImpact}保留原始收件及證據供追查。</p>
    </div>
    <p>驗證與授權旗標：{candidate.validation_failure_codes.join("、") || "無"}</p>
    <div className="m05-table-scroll">
      <table>
        <caption>每一來源引用、授權範圍與雜湊驗證</caption>
        <thead><tr><th scope="col">來源系統</th><th scope="col">識別碼</th><th scope="col">類型</th><th scope="col">雜湊驗證</th></tr></thead>
        <tbody>{candidate.evidence_bundle_refs.map((ref, index) => <tr key={index}>
          <td>{ref.system}</td><td>{ref.external_id}</td><td>{ref.kind}</td>
          <td>{ref.checksum_sha256 ?? "缺失（待補）"}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </section>;
}

function CandidateEvidenceScreen({ path, template, fetcher }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM05Api("/api/v1", fetcher), [fetcher]);
  const [state, reload, setView] = useViewState<M05View<ResearchCandidate>>(
    () => id ? api.getCandidate(id).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m05Failed<ResearchCandidate>(failure)) : Promise.resolve({ kind: "empty", message: "" }),
    { kind: "loading" }, [api, id],
  );
  const { reject, feedback, available } = useCandidateRejection(api, () => { setView({ kind: "loading" }); reload(); }, id, state.kind === "ready" ? state.value : undefined);
  if (!id) return <IdLookup label="候選 ID" base="/research/candidates" />;
  return <>
    {state.kind === "ready" && state.value.id === id && state.value.state === "rejected"
      ? <RejectedEvidence candidate={state.value} /> : <EvidenceInspector state={state} />}
    {state.kind === "error" && <button type="button" className="worklist-reload" onClick={reload}>重新載入候選</button>}
    {state.kind === "ready" && feedback}
    {state.kind === "ready" && state.value.id === id && available(state.value) &&
      <button type="button" onClick={() => reject(state.value)}>拒絕</button>}
  </>;
}

// ------------------------------------------------------------------- M06
export function ReviewQueueScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchM06Api("/api/v1", fetcher), [fetcher]);
  const [filter, setFilter] = useState("");
  const [state] = useViewState<M06View<ReviewCase[]>>(
    () => api.listReviewCases({ state: filter || undefined, limit: 50 }).then((page) => page.items.length
      ? { kind: "ready" as const, value: page.items } : { kind: "empty" as const, message: "沒有覆核案件。" })
      .catch((failure) => m06Failed<ReviewCase[]>(failure)),
    { kind: "loading" }, [api, filter],
  );
  return <ReviewQueue state={state} onSearch={(filters) => setFilter(filters.state)} onOpen={(id) => navigate(`/reviews/${id}`)} />;
}

export function ReviewWorkspaceScreen({ path, template, fetcher, identity }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM06Api("/api/v1", fetcher), [fetcher]);
  const candidateApi = useMemo(() => new FetchM05Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const [conversation, setConversation] = useState<{ reviewId: string; actor: string | undefined; reference: string } | null>(null);
  const [state, reload, setView] = useViewState<M06View<ReviewCaseWorkspaceModel>>(
    () => id ? api.getReviewCase(id).then((result) => ({
      kind: "ready" as const,
      value: { case: result.value, servant_health: { status: "unknown" }, conversations: [], revisions: [] } as unknown as ReviewCaseWorkspaceModel,
    })).catch((failure) => m06Failed<ReviewCaseWorkspaceModel>(failure)) : Promise.resolve({ kind: "empty", message: "" }),
    { kind: "loading" }, [api, id],
  );
  const [assigning, setAssigning] = useState(false);
  const [conflict, setConflict] = useState<ReviewCase | null>(null);
  if (!id) return <IdLookup label="覆核案件 ID" base="/reviews" />;
  const current = state.kind === "ready" && state.value.case.id === id ? state.value.case : null;
  const assignToMe = async () => {
    if (!current || current.assignee_id || !identity || assigning || !current.allowed_actions.includes("assign_review_case")) return;
    setAssigning(true);
    setError(null);
    try {
      await api.assignReviewCase(id, `"${current.version}"`, { assignee_id: identity.actor_id, reason_code: "self_assigned" },
        idempotencyKey("assign_review_case"));
      setView({ kind: "loading" });
      setConflict(null);
      reload();
    } catch (failure) {
      if (failure instanceof M06ApiError && failure.problem.status === 412) {
        setView({ kind: "loading" });
        setConflict(current);
        reload();
      } else setError(describe(failure));
    } finally { setAssigning(false); }
  };
  const openConversation = async () => {
    try {
      const current = await api.getReviewCase(id);
      const value = current.value;
      const candidate = await candidateApi.getCandidate(value.candidate_id);
      const opened = await api.openServantConversation(id, current.etag, {
        candidate_id: value.candidate_id, artifact_ref: value.current_artifact_ref, existing_conversation_ref: null,
        allowed_evidence_refs: candidate.value.evidence_bundle_refs, purpose: "review",
      }, idempotencyKey("open_servant_conversation"));
      setConversation({ reviewId: id, actor: identity?.actor_id, reference: opened.value.external_conversation_ref.external_id });
      setError(null);
      reload();
    } catch (failure) { setError(describe(failure)); }
  };
  const assignment = current && identity && current.allowed_actions.includes("assign_review_case") && !current.assignee_id &&
    <p>案件版本 v{current.version} <button disabled={assigning} onClick={assignToMe}>指派給我</button></p>;
  return (
    <>
      <DecisionReviewOrigin key={id} fetcher={fetcher} reviewId={id} />
      {current && conflict?.id === id && <>
        <StatePanel kind="changed" viewed={`v${conflict.version}`} current={`v${current.version}`}
          differences={<><p>承辦人：未指派 → {current.assignee_id ?? "未指派"}。階段：{conflict.state} → {current.state}</p>
            {current.version > conflict.version && assignment}</>} />
        <button type="button" className="worklist-reload" onClick={reload}>重新載入案件</button>
      </>}
      {conflict?.id !== id && assignment}
      <ActionError error={error} />
      <ResearchWorkbench key={`${id}:${identity?.actor_id ?? ""}`} fetcher={fetcher} caseId={id} />
      <ReviewCaseWorkspaceView
        state={state}
        onOpenConversation={openConversation}
        onRequestRevision={() => setError("請先開啟 Servant 對話；修訂請求需引用對話 ID。")}
        onOpenReportVersion={(reportVersionId) => navigate(`/report-versions/${reportVersionId}/sign`)}
        onReload={reload}
      />
      {conversation?.reviewId === id && conversation.actor === identity?.actor_id &&
        <p role="status">已開啟 Servant 對話 {conversation.reference}</p>}
    </>
  );
}

// ------------------------------------------------------------------- M07
export function ReportVersionsScreen({ path, template, fetcher }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM07Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const versionPagination = useCursorPagination();
  const [state, reload] = useViewState<M07View<ReportWorkbenchModel>>(
    () => id ? Promise.all([api.getReport(id), api.listReportVersions(id, { limit: 50, cursor: versionPagination.cursor })])
      .then(([report, versions]) => ({
        kind: "ready" as const,
        value: { report: report.value, versions: versions.items.map((version) => ({ ...version, reviews: [] })), version_page: versions },
      }))
      .catch((failure) => m07Failed<ReportWorkbenchModel>(failure))
      : Promise.resolve({ kind: "empty" as const, message: "請從研究案件或既有深連結開啟報告版本。" }),
    { kind: "loading" }, [api, id, versionPagination.cursor],
  );
  const freeze = async (versionId: string) => {
    try {
      const current = await api.getReportVersion(versionId);
      await api.freezeReportVersion(versionId, current.etag, {
        report_content_sha256: current.value.report_content_sha256,
        bundle_manifest_sha256: current.value.bundle_manifest_sha256,
        required_review_ids: current.value.required_review_ids,
        canonicalization: "RFC8785",
      }, idempotencyKey("freeze_report_version"));
      setError(null);
      versionPagination.reset();
      reload();
    } catch (failure) { setError(describe(failure)); }
  };
  return <><ActionError error={error} /><ReportWorkbenchView
    state={state}
    onReload={reload}
    onOpenVersion={(versionId) => navigate(`/report-versions/${versionId}/sign`)}
    onFreeze={freeze}
    pageNumber={versionPagination.pageNumber}
    onNextPage={versionPagination.next}
    onPreviousPage={versionPagination.canGoPrevious ? versionPagination.previous : null}
  /></>;
}

export function SignScreen({ path, template, fetcher, identity }: ScreenProps) {
  const id = routeParam(path, template);
  if (!id) return <IdLookup label="報告版本 ID" base="/report-versions" hint="網址格式為 /report-versions/{id}/sign。" />;
  // Another version or signer starts over. No credential, qualification or consent carries across.
  return <SignWorkspace key={JSON.stringify([id, identity?.key, identity?.actor_id])} id={id} fetcher={fetcher} identity={identity} />;
}

type SignPage = { view: M07View<ReportVersion>; reviewed?: Versioned<ReportVersion> };
type SigningCheck = SigningQualification | { kind: "none" } | { kind: "loading" };

function SignWorkspace({ id, fetcher, identity }: Pick<ScreenProps, "fetcher" | "identity"> & { id: string }) {
  const api = useMemo(() => new FetchM07Api("/api/v1", fetcher), [fetcher]);
  const actorId = identity?.actor_id;
  const [credentialId, setCredentialId] = useState("");
  const [check, setCheck] = useState<SigningCheck>({ kind: "none" });
  const [pending, setPending] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [{ view, reviewed }, reread, setPage] = useViewState<SignPage>(
    () => api.getReportVersion(id).then((result) => ({ view: { kind: "ready" as const, value: result.value }, reviewed: result }))
      .catch((failure) => ({ view: m07Failed<ReportVersion>(failure) })),
    { view: { kind: "loading" } }, [api, id],
  );
  // Replies to a superseded attempt are dropped, and a superseded signature stops before dispatch.
  const attempt = useRef(0);
  useLayoutEffect(() => {
    setCheck({ kind: "none" });
    setPending(false);
    return () => { attempt.current++; };
  }, [api]);

  const drop = (next: SigningCheck = { kind: "none" }) => {
    attempt.current++;
    setCheck(next);
    setCredentialId("");
    setPending(false);
  };
  const reload = () => {
    drop();
    setUnknown(false);
    setError(null);
    reread();
  };

  const approved = check.kind === "qualified" ? check : null;
  const deadline = approved && reviewed
    ? Math.min(Date.parse(approved.validUntil), Date.parse(reviewed.value.valid_until)) : null;
  const expired: SigningCheck = { kind: "blocked", reason: "簽署資格或報告期限已到，請重新查詢" };
  useEffect(() => {
    if (deadline === null || pending) return;
    let timer: ReturnType<typeof setTimeout>;
    const wait = () => {
      const remaining = deadline - Date.now();
      if (remaining > 0) timer = setTimeout(wait, Math.min(remaining, 2_147_483_647));
      else drop(expired);
    };
    wait();
    return () => clearTimeout(timer);
  }, [deadline, pending]);

  const reviewMissing = view.kind === "ready" && !view.value.required_review_ids.length;
  const signable = view.kind === "ready" && view.value.state === "ready_to_sign" && !reviewMissing &&
    view.value.allowed_actions.includes("request_analyst_signature");
  const query = async () => {
    if (!reviewed || !actorId) return;
    // Repeating the lookup takes the credential from the new answer, not from the previous one.
    const entered = approved ? "" : credentialId.trim();
    drop({ kind: "loading" });
    setCredentialId(entered);
    setError(null);
    const current = attempt.current;
    const result = await querySigningQualification(fetcher, reviewed, actorId);
    if (current !== attempt.current) return;
    if (result.kind === "qualified" && entered && entered.toLowerCase() !== result.credentialId.toLowerCase()) {
      setCheck({ kind: "blocked", reason: "輸入的憑證未經核定。請清空後重新查詢，以帶入本人核定憑證" });
      return;
    }
    setCheck(result);
    if (result.kind === "qualified") setCredentialId(result.credentialId);
  };

  const sign = async () => {
    if (!approved || !reviewed || !actorId || deadline === null) return;
    if (Date.now() >= deadline) return drop(expired);
    const { value, etag } = reviewed;
    const current = ++attempt.current;
    setPending(true);
    setError(null);
    try {
      const latest = await api.getReportVersion(id);
      if (current !== attempt.current) return;
      if (JSON.stringify([latest.etag, latest.value]) !== JSON.stringify([etag, value])) {
        drop();
        setPage({ view: { kind: "conflict", value, currentVersion: latest.value.version, message: "報告內容或版本已變更，請重載並重新檢視後再確認。" } });
        return;
      }
      const again = await querySigningQualification(fetcher, reviewed, actorId);
      if (current !== attempt.current) return;
      if (again.kind !== "qualified" || again.credentialId !== approved.credentialId) {
        drop(again.kind === "blocked" ? again : { kind: "blocked", reason: "核定憑證已變更，請重新查詢並確認" });
        return;
      }
      // Always the package the signer reviewed. A later version is rejected, never substituted.
      await api.requestSignature(id, etag, {
        report_content_sha256: value.report_content_sha256, bundle_manifest_sha256: value.bundle_manifest_sha256,
        credential_id: approved.credentialId, required_review_ids: value.required_review_ids, signing_intent_confirmed: true,
      }, idempotencyKey("request_analyst_signature"));
      if (current === attempt.current) reload();
    } catch (failure) {
      if (current !== attempt.current) return;
      drop();
      const failed = m07Failed(failure, value);
      if (failed.kind === "conflict") return setPage({ view: failed });
      setError(describe(failure));
      if (failure instanceof SignatureRequestUnknown) setUnknown(true);
      else if (!(failure instanceof M07ApiError) || failure.problem.status === 412) {
        setPage({ view: { kind: "stale", value, message: "請重載並重新檢視後再確認。" } });
      }
    }
  };
  const recover = async () => {
    const current = ++attempt.current;
    setPending(true);
    setError(null);
    try {
      const original = await api.recoverSignatureRequest(id);
      if (current !== attempt.current) return;
      if (!original || (original.state !== "waiting" && original.state !== "unknown")) return reload();
      setError("原筆簽署尚待確認，請稍後再查。");
    } catch (failure) {
      if (current !== attempt.current) return;
      setError(describe(failure));
    }
    setPending(false);
  };

  const signer: SigningCredential = {
    signerDisplayName: identity?.label ?? "未登入",
    credentialId: approved?.credentialId ?? (credentialId || "（請輸入資格憑證 ID）"),
    qualificationStatus: approved ? "qualified" : "unknown",
    validUntil: approved?.validUntil,
    blockingReason: unknown ? "簽署結果待查，請先查詢原筆" : check.kind === "loading" ? "正在查詢本人簽署資格，暫不能簽署"
      : check.kind === "blocked" ? check.reason : reviewMissing ? "缺任一必要覆核，暫不能簽署" : undefined,
  };
  return (
    <>
      <RecoveryLink kind="signature" roles={identity?.roles} />
      {view.kind === "ready" && <p><button onClick={() => navigate(`/reports/${encodeURIComponent(view.value.report_id)}/versions`)}>查看所有報告版本</button></p>}
      <section className="panel">
        <label>資格憑證 ID<input value={credentialId} disabled={pending || unknown} onChange={(event) => {
          drop();
          setCredentialId(event.target.value);
        }} /></label>
        {unknown ? <button type="button" disabled={pending} onClick={recover}>查詢原筆簽署</button>
          : <button type="button" disabled={!signable || !actorId || pending} onClick={query}>
            {check.kind === "none" ? "查詢本人簽署資格" : "重新查詢簽署資格"}</button>}
      </section>
      <ActionError error={error} />
      <SignatureConfirmation state={view} signer={signer} onConfirmSign={sign} onReload={reload} />
    </>
  );
}

// ------------------------------------------------------------------- M08
export function PublicationScreen({ path, template, fetcher, identity }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM08Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const [list, reloadList] = useViewState<M08View<M08Page<Publication>>>(
    () => api.listPublications({ limit: 50 }).then((page) => page.items.length ? { kind: "ready" as const, value: page }
      : { kind: "empty" as const, message: "尚無已簽章發布。" }).catch((failure) => m08Failed<M08Page<Publication>>(failure)),
    { kind: "loading" }, [api],
  );
  const [original, reload] = useViewState<M08View<Publication>>(
    () => id ? api.getPublication(id).then((result) => ({ kind: "ready" as const, value: result.value }))
      .catch((failure) => m08Failed<Publication>(failure)) : Promise.resolve({ kind: "empty", message: "" }),
    { kind: "loading" }, [api, id],
  );
  const [replacement, setReplacement] = useState<M08View<Publication> | null>(null);
  const lookup = async (replacementId: string) => {
    setReplacement({ kind: "loading" });
    try {
      const response = await api.getPublication(replacementId);
      setReplacement({ kind: "ready", value: response.value });
    } catch (failure) { setReplacement(m08Failed<Publication>(failure)); }
  };
  const withdraw = async (publication: Publication) => {
    try {
      const publicationId = publication.id;
      if (!confirmImpact({ subject: `發布 ${publicationId} 的 ${publication.recipient_count} 位收件人`, version: publication.version,
        amount: "不適用", effective: "撤回生效時", consequence: "撤回發布並通知收件人" })) return;
      const evidence = await attachSyntheticEvidence(fetcher, `withdrawal ${publicationId}`);
      await api.withdrawPublication(publicationId, `"${publication.version}"`, { reason_code: "analyst_withdrawal", evidence_asset_id: evidence, notify_recipients: true, notice_template_version: "withdrawal-notice-v1" }, idempotencyKey("withdraw_publication"));
      setError(null);
      reloadList();
    } catch (failure) { setError(describe(failure)); }
  };
  if (!id) {
    return <><ActionError error={error} /><PublicationMonitor
      state={list} onReload={reloadList} onWithdraw={withdraw}
      onDeliveries={identity?.roles.includes("service_agent") ? (publication) => navigate(`/deliveries?publication=${encodeURIComponent(publication)}`) : undefined}
      onOpenReportVersion={(versionId) => navigate(`/report-versions/${encodeURIComponent(versionId)}/sign`)}
      onLinkCorrection={(publication) => navigate(`/publications/${publication.id}`)}
    /></>;
  }
  const correct = async (replacementPublicationId: string, replacementReportVersionId: string, reasonCode: string) => {
    try {
      if (original.kind !== "ready" || original.value.id !== id) return;
      await api.linkCorrection(id, `"${original.value.version}"`, { replacement_publication_id: replacementPublicationId, replacement_report_version_id: replacementReportVersionId, reason_code: reasonCode }, idempotencyKey("link_publication_correction"));
      setError(null);
      reload();
    } catch (failure) { setError(describe(failure)); }
  };
  return <><ActionError error={error} />
    {original.kind === "ready" && <p><button onClick={() => navigate(`/report-versions/${encodeURIComponent(original.value.report_version_id)}/sign`)}>開啟發布報告</button></p>}
    <CorrectionWorkspace key={id} original={original} replacement={replacement} onLookup={lookup} onReload={reload} onSubmit={correct} />
  </>;
}

// ------------------------------------------------------------------- M09
export function DeliveriesScreen(props: ScreenProps) {
  return <DeliveryWorkspace key={JSON.stringify([props.identity?.key, props.identity?.actor_id, props.search])} {...props} />;
}

function DeliveryWorkspace({ fetcher, search, identity }: ScreenProps) {
  const params = new URLSearchParams(search);
  const publication = params.get("publication");
  const original = params.get("delivery");
  const [member, setMember] = useState("");
  const [filter, setFilter] = useState("");
  const [selectedId, setSelectedId] = useState(original);
  const api = deliveryClient(identity, fetcher);
  const { attempts, refresh } = useSyncExternalStore(api.subscribe, api.snapshot);
  const [revision, setRevision] = useState(0);
  const reload = () => setRevision(n => n + 1);
  const [state, setState] = useState<M09View<M09Page<Delivery>>>({ kind: "loading" });
  const [updating, setUpdating] = useState(false);
  useEffect(() => {
    let live = true;
    setUpdating(true);
    api.listDeliveries(publication, original).then(page => {
      if (!live) return;
      setState(original && !page.items.length
        ? { kind: "empty", message: "目前查無這筆交付，請返回原工作清單確認。" }
        : { kind: "ready", value: page });
    }).catch(error => {
      if (!live) return;
      const failed = m09Failed<M09Page<Delivery>>(error);
      setState(previous => {
        if (failed.kind !== "error") return failed;
        if (failed.problem.status === 401) return { kind: "denied", correlationId: failed.problem.correlation_id };
        if (previous.kind !== "ready" && previous.kind !== "stale") return failed;
        return { kind: "stale", value: previous.value, message: `${failed.problem.code}（${failed.problem.correlation_id}）` };
      });
    }).finally(() => { if (live) setUpdating(false); });
    return () => { live = false; };
  }, [api, original, publication, revision, refresh]);

  const page = state.kind === "ready" || state.kind === "stale" ? state.value : undefined;
  const members = page?.items.filter(row => row.customer_id.toLowerCase().startsWith(member.trim().toLowerCase())) ?? [];
  const visible = members.filter(row => !filter || row.state === filter ||
    (filter === "stopped" && ["suppressed", "expired"].includes(row.state)));
  // A resolved row may leave the exception filter. Keep its outcome in the
  // detail until the operator changes filters or selects another member.
  const selected = members.find(row => row.id === selectedId);
  const selectedPublication = selected?.publication_id;
  const mayReadPublication = identity?.roles.some(role => ["analyst", "service_agent", "compliance_reviewer"].includes(role));
  const [source] = useViewState<M08View<Publication>>(
    () => selectedPublication && mayReadPublication
      ? new FetchM08Api("/api/v1", fetcher).getPublication(selectedPublication)
        .then(({ value }) => ({ kind: "ready" as const, value })).catch(error => m08Failed<Publication>(error))
      : Promise.resolve({ kind: "empty", message: "" }),
    { kind: "loading" }, [fetcher, selectedPublication, mayReadPublication],
  );
  const reportVersion = source.kind === "ready" && source.value.id === selectedPublication &&
    source.value.tenant_id === selected?.tenant_id ? source.value.report_version_id : undefined;

  return <>
    <RecoveryLink kind="delivery" roles={identity?.roles} />
    <section className="panel">
      {publication && <p>發布 {publication}</p>}
      <label>會員 ID<input value={member} onChange={event => { setMember(event.target.value); setSelectedId(null); }} /></label>
      <label>交付狀態<select value={filter} onChange={event => { setFilter(event.target.value); setSelectedId(null); }}>
        <option value="">全部</option><option value="unknown">結果未知</option>
        <option value="failed">明確失敗</option><option value="stopped">已停止或過期</option>
      </select></label>
      {updating && page && <p role="status">更新回執中…</p>}
      {state.kind === "ready" && <p>共 {visible.length} 筆 · 未知 {visible.filter(row => row.state === "unknown").length} ·
        失敗 {visible.filter(row => row.state === "failed").length} · 停止 {visible.filter(row => ["suppressed", "expired"].includes(row.state)).length} ·
        受理 {visible.filter(row => row.accepted_at).length} · 送出 {visible.filter(row => row.sent_at).length} ·
        已送達 {visible.filter(row => row.delivered_at).length} · 已讀回執 {visible.filter(row => row.read_at).length}</p>}
    </section>
    <DeliveryMonitor state={state.kind === "ready" || state.kind === "stale" ? { ...state, value: { ...state.value, items: visible, total_estimate: visible.length } } : state}
      attempts={attempts} selected={selected} onReload={reload} onSelect={row => setSelectedId(row.id)}
      onClear={() => { setMember(""); setFilter(""); setSelectedId(original); }} />
    {selected && <RedriveReconciliation key={JSON.stringify([recoveryKey(selected), selected.version, selected.dead_letter?.event_id])}
      delivery={selected} reportVersion={reportVersion} attempt={attempts.get(recoveryKey(selected))}
      api={api} stale={updating || state.kind !== "ready"} onReload={reload} />}
  </>;
}
