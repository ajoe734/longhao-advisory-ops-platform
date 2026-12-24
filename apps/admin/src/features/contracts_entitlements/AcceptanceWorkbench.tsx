import React, { useRef, useState } from "react";
import type { CompanyAcceptance, ViewState } from "./types";
import type { AcceptanceHold } from "./acceptanceCommand";
import { isAllowed } from "./viewState";

export interface GateSummary {
  kyc: "pending" | "approved" | "rejected" | "refresh_required";
  suitability: "pending" | "suitable" | "conditional" | "not_suitable";
  clearance: "pending" | "approved" | "denied" | "expired";
  payment: "not_required" | "pending" | "authorized" | "paid" | "refunded" | "disputed";
  references: {
    customerSignatureId: string | null;
    kycSubmissionId: string | null;
    suitabilityAssessmentId: string | null;
    businessClearanceId: string | null;
  };
}

/**
 * The M01 application projection is the only read contract available before a
 * company-acceptance detail has been materialised in this screen.  Keep it
 * distinct from the M02 command result so the UI never invents acceptance
 * evidence while still reflecting an already accepted application.
 */
export interface ApplicationAcceptanceStatus {
  applicationState: string;
  companyAcceptedAt: string | null;
  contractId: string | null;
  version?: number;
}

const GATE_LABELS: Record<Exclude<keyof GateSummary, "references">, string> = {
  kyc: "KYC", suitability: "適合度", clearance: "AML 審查", payment: "付款條件",
};
const GATE_KEYS = ["kyc", "suitability", "clearance", "payment"] as const;
const PASSING = new Set(["approved", "suitable", "conditional", "authorized", "paid"]);

export function AcceptanceWorkbench({
  state, gates, applicationStatus, hold, onDecide, onReload,
}: {
  state: ViewState<CompanyAcceptance>;
  gates: GateSummary;
  applicationStatus: ApplicationAcceptanceStatus | null;
  hold?: AcceptanceHold | null;
  /** Without ``startsAt`` the service starts on acceptance. */
  onDecide: (decision: CompanyAcceptance["decision"], reasonCode: string, startsAt?: string) => Promise<void>;
  onReload: () => void;
}) {
  const [reasonCode, setReasonCode] = useState("");
  const [startsAt, setStartsAt] = useState("");
  const submitting = useRef(false);
  const [busy, setBusy] = useState(false);
  const [unknown, setUnknown] = useState(false);
  if (state.kind === "loading") return <p role="status">公司接受工作台載入中…</p>;
  if (state.kind === "denied") return <p role="alert">您無權限處理此公司接受決策（需 company_acceptor 職務，且不可為本契約條款製作／核准者）。</p>;
  if (state.kind === "error") return <p role="alert">{state.problem.code}（{state.problem.correlation_id}）
    <button type="button" onClick={onReload}>重查申辦</button></p>;
  if (state.kind === "empty" && !applicationStatus) return <p>{state.message}</p>;

  const allGatesPass = GATE_KEYS.every(key => key === "payment" || PASSING.has(gates[key]))
    && Boolean(gates.references.kycSubmissionId && gates.references.suitabilityAssessmentId && gates.references.businessClearanceId);
  const acceptance = state.kind === "conflict" || state.kind === "ready" || state.kind === "stale" ? state.value : undefined;
  const alreadyAccepted = Boolean(applicationStatus?.companyAcceptedAt) || applicationStatus?.applicationState === "accepted";
  const pending = applicationStatus && ["customer_signed", "due_diligence_pending", "review_in_progress"].includes(applicationStatus.applicationState);
  const canDecide = !busy && !hold && !alreadyAccepted && pending && !applicationStatus.contractId && Boolean(gates.references.customerSignatureId)
    && (state.kind === "empty" || (state.kind === "ready" && isAllowed(state.value.allowed_actions, "decide_company_acceptance")));
  const submit = async (decision: CompanyAcceptance["decision"]) => {
    const reason = reasonCode.trim();
    if (submitting.current || !canDecide || !reason || (decision === "accept" && !allGatesPass)) return;
    submitting.current = true;
    setBusy(true);
    try {
      await onDecide(decision, reason, ...(startsAt ? [new Date(startsAt + ":00+08:00").toISOString()] : []));
    } catch {
      // An unexpected callback failure cannot prove the command was rejected.
      setUnknown(true);
      return;
    }
    submitting.current = false;
    setBusy(false);
  };

  return (
    <section className="m02-panel" aria-labelledby="acceptance-title">
      <h1 id="acceptance-title">公司接受工作台</h1>
      {state.kind === "conflict" && <div role="alert"><p>{state.message}</p><button onClick={onReload}>重載版本</button></div>}
      {state.kind === "processing" && <p role="status">決策處理中，收據：{state.receiptId}</p>}
      {applicationStatus?.version && <p>申辦版本 {applicationStatus.version} · {applicationStatus.applicationState}</p>}
      {unknown && <p role="alert">決策結果未知，請核對原件，勿重送。</p>}
      {hold?.kind === "busy" && <p role="status">決策處理中，請勿重送。</p>}
      {hold?.kind === "blocked" && <p role="alert">無法核對原操作，請由原承接人查明，勿重送。</p>}
      {hold?.kind === "changed" && <p role="alert">申辦內容已改變（原版本 {hold.version}），請重看新版再確認。
        <button type="button" onClick={onReload}>重載版本</button></p>}
      {hold?.kind === "unknown" && <p role="alert">決策結果未知，勿重送。原版本 {hold.version} · 原操作 {hold.key}
        {hold.reference && <> · 參考識別 {hold.reference}</>} <button type="button" onClick={onReload}>查詢原筆</button></p>}
      {hold?.kind === "confirmed" && <p role="status">原版本 {hold.version} · 決策收據 {hold.reference}
        <button type="button" onClick={onReload}>查詢原筆</button></p>}
      {acceptance && <p role="status">本次公司決策：{acceptance.decision}（{new Date(acceptance.decided_at).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" })}）</p>}
      {!acceptance && applicationStatus?.companyAcceptedAt && <section aria-label="公司承接狀態">
        <p role="status"><strong>公司已承接</strong>：{new Date(applicationStatus.companyAcceptedAt).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" })}</p>
        <p>此狀態來自申請讀取投影；申請狀態：{applicationStatus.applicationState}。{applicationStatus.contractId ? `已建立契約：${applicationStatus.contractId}` : "契約建立狀態請由後續契約流程查詢。"}</p>
      </section>}
      {state.kind === "empty" && !hold && pending && !alreadyAccepted && <p>尚未作出公司承接決策。</p>}
      <table>
        <caption>四項審核狀態（全部通過才可接受；付款不是必要前提，拒絕可在收款後發生）</caption>
        <thead><tr><th scope="col">項目</th><th scope="col">狀態</th></tr></thead>
        <tbody>
          {GATE_KEYS.map((key) => (
            <tr key={key}><th scope="row">{GATE_LABELS[key]}</th><td>{gates[key]}{key !== "payment" && !PASSING.has(gates[key]) ? "（未通過）" : ""}</td></tr>
          ))}
        </tbody>
      </table>
      <dl>
        <dt>客戶簽署紀錄</dt><dd>{gates.references.customerSignatureId ?? "尚未建立"}</dd>
        <dt>KYC 送件紀錄</dt><dd>{gates.references.kycSubmissionId ?? "尚未建立"}</dd>
        <dt>適合度評估紀錄</dt><dd>{gates.references.suitabilityAssessmentId ?? "尚未建立"}</dd>
        <dt>業務放行紀錄</dt><dd>{gates.references.businessClearanceId ?? "尚未建立"}</dd>
      </dl>
      <form onSubmit={event => event.preventDefault()}>
        <label>
          理由代碼
          <input readOnly={busy || !!hold || state.kind === "processing"} required maxLength={80} value={reasonCode} onChange={(event) => setReasonCode(event.target.value)} />
        </label>
        <button type="button" disabled={!canDecide || !allGatesPass || !reasonCode.trim()} onClick={() => void submit("accept")}>接受</button>
        <button type="button" disabled={!canDecide || !reasonCode.trim()} onClick={() => void submit("reject")}>拒絕（含已收款需觸發退款工作）</button>
        <button type="button" disabled={!canDecide || !reasonCode.trim()} onClick={() => void submit("request_changes")}>要求補件</button>
        <label>
          約定服務起始（臺北時間，留空為承接時）
          <input type="datetime-local" readOnly={busy || !!hold || state.kind === "processing"} value={startsAt} onChange={(event) => setStartsAt(event.target.value)} />
        </label>
        <p>延後約定起始前須先取得客戶同意。服務負責人與容量目前沒有核定的資料來源（TBD），請依原案證據判斷。</p>
        {gates.payment === "paid" && <p>已收款不是必須承接的理由。不承接時沿原筆交財會處理退回，不另建應收。</p>}
        {!allGatesPass && <p>尚有審核項目未通過，無法接受；仍可拒絕或要求補件。</p>}
        {state.kind === "ready" && !canDecide && !alreadyAccepted && <p>本次決策已記錄。</p>}
        {alreadyAccepted && <p>此申請已承接，不能在此重複作成公司接受決策。</p>}
      </form>
    </section>
  );
}
