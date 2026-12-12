import React, { useState } from "react";
import type { CompanyAcceptance, ViewState } from "./types";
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
}

const GATE_LABELS: Record<Exclude<keyof GateSummary, "references">, string> = {
  kyc: "KYC", suitability: "適合度", clearance: "AML 審查", payment: "付款條件",
};
const GATE_KEYS = ["kyc", "suitability", "clearance", "payment"] as const;
const PASSING = new Set(["approved", "suitable", "conditional", "authorized", "paid"]);

export function AcceptanceWorkbench({
  state, gates, applicationStatus, onDecide, onReload,
}: {
  state: ViewState<CompanyAcceptance>;
  gates: GateSummary;
  applicationStatus: ApplicationAcceptanceStatus | null;
  onDecide: (decision: "accept" | "reject" | "request_changes", reasonCode: string) => void;
  onReload: () => void;
}) {
  const [reasonCode, setReasonCode] = useState("");
  if (state.kind === "loading") return <p role="status">公司接受工作台載入中…</p>;
  if (state.kind === "denied") return <p role="alert">您無權限處理此公司接受決策（需 company_acceptor 職務，且不可為本契約條款製作／核准者）。</p>;
  if (state.kind === "error") return <p role="alert">{state.problem.code}（{state.problem.correlation_id}）</p>;
  if (state.kind === "empty" && !applicationStatus) return <p>{state.message}</p>;

  const allGatesPass = GATE_KEYS.every((key) => key === "payment" ? true : PASSING.has(gates[key]));
  const acceptance = state.kind === "conflict" || state.kind === "ready" || state.kind === "stale" ? state.value : undefined;
  const alreadyAccepted = Boolean(applicationStatus?.companyAcceptedAt);
  const canDecide = !alreadyAccepted && (acceptance ? isAllowed(acceptance.allowed_actions, "decide_company_acceptance") : true);
  const submit = (decision: "accept" | "reject" | "request_changes") => (event: React.FormEvent) => {
    event.preventDefault();
    if (reasonCode.trim()) onDecide(decision, reasonCode.trim());
  };

  return (
    <section className="m02-panel" aria-labelledby="acceptance-title">
      <h1 id="acceptance-title">公司接受工作台</h1>
      {state.kind === "conflict" && <div role="alert"><p>{state.message}</p><button onClick={onReload}>重載版本</button></div>}
      {state.kind === "processing" && <p role="status">決策處理中，收據：{state.receiptId}</p>}
      {acceptance && <p role="status">本次公司決策：{acceptance.decision}（{new Date(acceptance.decided_at).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" })}）</p>}
      {!acceptance && applicationStatus?.companyAcceptedAt && <section aria-label="公司承接狀態">
        <p role="status"><strong>公司已承接</strong>：{new Date(applicationStatus.companyAcceptedAt).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" })}</p>
        <p>此狀態來自申請讀取投影；申請狀態：{applicationStatus.applicationState}。{applicationStatus.contractId ? `已建立契約：${applicationStatus.contractId}` : "契約建立狀態請由後續契約流程查詢。"}</p>
      </section>}
      {!acceptance && !applicationStatus?.companyAcceptedAt && <p>尚未作出公司承接決策。</p>}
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
      <form>
        <label>
          理由代碼
          <input required maxLength={80} value={reasonCode} onChange={(event) => setReasonCode(event.target.value)} />
        </label>
        <button disabled={!canDecide || !allGatesPass || !reasonCode.trim()} onClick={submit("accept")}>接受</button>
        <button disabled={!canDecide || !reasonCode.trim()} onClick={submit("reject")}>拒絕（含已收款需觸發退款工作）</button>
        <button disabled={!canDecide || !reasonCode.trim()} onClick={submit("request_changes")}>要求補件</button>
        {!allGatesPass && <p>尚有審核項目未通過，無法接受；仍可拒絕或要求補件。</p>}
        {!canDecide && !alreadyAccepted && <p>依職務分離規則，製作或核准本方案條款者不可同時擔任本次公司接受決策。</p>}
        {alreadyAccepted && <p>此申請已承接，不能在此重複作成公司接受決策。</p>}
      </form>
    </section>
  );
}
