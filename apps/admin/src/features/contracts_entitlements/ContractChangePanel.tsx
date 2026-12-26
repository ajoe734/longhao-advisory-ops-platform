import { useState } from "react";
import { taipeiTime } from "../../shell/runtime";
import { instantMicros } from "../analytics/AnalyticsTime";
import type { Contract, Entitlement, ViewState } from "./types";
import { isAllowed } from "./viewState";

export interface RefundTimeline { state: string; id: string | null; confirmed_at: string | null }
export interface RenewalRequest { effectiveAt: string; amount: string; consentId: string }
export interface TerminationRequest {
  requestedAt: string;
  effectiveAt: string;
  reasonCode: string;
  evidenceId: string;
  refundEvaluationRequired: boolean;
}

const entitlementLabels: Record<string, string> = {
  locked: "尚未開通", eligible: "等待起始", active: "使用中", suspended: "已暫停", expired: "已到期", revoked: "已失效",
};
const taipeiInput = (value: string) => new Date(Date.parse(value) + 8 * 3_600_000).toISOString().slice(0, 16);
const fromTaipei = (value: string) => new Date(value + "+08:00").toISOString();

// Original notices may have more precision than a native date picker or JS Date.
function noticeTime(value: string, original: boolean) {
  if (!value) return null;
  if (original) {
    const instant = instantMicros(value);
    if (instant === null) return null;
    if (value.endsWith("Z")) return value;
    // Send the UTC wire format. Only the whole seconds need timezone
    // conversion, so keep the notice's fractional digits outside JS Date.
    const seconds = new Date(value.slice(0, 19) + value.slice(-6)).toISOString().slice(0, 19);
    const utc = seconds + value.slice(19, -6) + "Z";
    return instantMicros(utc) === instant ? utc : null;
  }
  if (!Number.isFinite(Date.parse(value + "+08:00"))) return null;
  return fromTaipei(value);
}

function refundStatus(refund: RefundTimeline | null | undefined) {
  if (refund === null) return "無退款案件";
  if (!refund) return;
  const pendingReview = refund.state === "review_pending" && refund.id === null;
  if (!pendingReview && (typeof refund.id !== "string" || !refund.id)) return;
  if (refund.state === "confirmed" || refund.state === "accounting_adjusted") {
    if (typeof refund.confirmed_at !== "string" || instantMicros(refund.confirmed_at) === null) return;
    return "已確認退回 " + taipeiTime(refund.confirmed_at);
  }
  if (refund.confirmed_at !== null) return;
  if (refund.state === "rejected") return "不予退款";
  if (refund.state === "failed") return "退款失敗";
  if (["review_pending", "approval_pending", "approved", "submitted", "reconciliation_required"].includes(refund.state)) {
    return "退款待查，不影響終止日期";
  }
}

function beforeCutoff(time: string, cutoff: string | null | undefined) {
  if (!cutoff) return true;
  const start = instantMicros(time);
  const end = instantMicros(cutoff);
  return start !== null && end !== null && start < end;
}

/** Days between the current period and a requested start; negative means both periods would be charged. */
export function periodDifference(currentEnd: string, requestedStart: string): number {
  const end = instantMicros(currentEnd);
  const start = instantMicros(requestedStart);
  return start === null || end === null ? NaN : Number(start - end) / 86_400_000_000;
}

export function ContractChangePanel({ contract, entitlements, onReloadEntitlements, refund, loadingRefund, onReloadRefund, busy, error, onRenew, onTerminate }: {
  contract: Contract;
  /** Every contract of the customer, so the services that stay are visible next to the one that changes. */
  entitlements: ViewState<Entitlement[]>;
  onReloadEntitlements: () => void;
  refund: RefundTimeline | null | undefined;
  loadingRefund: boolean;
  onReloadRefund: () => void;
  busy: boolean;
  error: string | null;
  onRenew: (request: RenewalRequest) => void;
  onTerminate: (request: TerminationRequest) => void;
}) {
  const [relation, setRelation] = useState<"renewal" | "termination" | "parallel">("renewal");
  const cutoff = contract.terminated_at ?? contract.termination_effective_at;
  const services = (contract.services ?? []).filter(row => beforeCutoff(row.service_period_start, cutoff))
    .sort((a, b) => Date.parse(a.service_period_end) - Date.parse(b.service_period_end));
  const current = services.at(-1);
  const terms = contract.service_selections;
  // The latest period carries the price the customer last agreed to.
  const price = terms.length === 1 && current ? current.untaxed_service_amount.amount : "";
  const [start, setStart] = useState("");
  const [amount, setAmount] = useState(price);
  const [consent, setConsent] = useState("");
  const changeStart = (value: string) => {
    if (value !== start) setConsent("");
    setStart(value);
  };
  const changeAmount = (value: string) => {
    if (value !== amount) setConsent("");
    setAmount(value);
  };
  const [requested, setRequested] = useState("");
  const [end, setEnd] = useState("");
  const [originalTimes, setOriginalTimes] = useState(false);
  const requestedAt = noticeTime(requested, originalTimes);
  const effectiveAt = noticeTime(end, originalTimes);
  const [reason, setReason] = useState("");
  const [evidence, setEvidence] = useState("");
  const [refundEvaluationRequired, setRefundEvaluationRequired] = useState(true);
  const waiting = services.filter(row => Date.parse(row.service_period_start) > Date.now() && ["locked", "eligible"].includes(row.status));
  const difference = start && current ? periodDifference(current.service_period_end, start) : 0;
  const duration = Math.abs(difference) < 0.1 ? "不到 0.1 天" : Math.abs(difference).toFixed(1) + " 天";
  const canContinue = !!current && instantMicros(current.service_period_end) !== null;
  const priceChanged = amount.trim() !== price;
  const canRenew = isAllowed(contract.allowed_actions, "create_contract_amendment") && canContinue && terms.length === 1
    && !busy && !!start && difference === 0 && !!amount.trim() && (!priceChanged || !!consent.trim());
  const canTerminate = isAllowed(contract.allowed_actions, "terminate_contract");
  const scheduled = contract.termination_effective_at && contract.state !== "terminated";
  const refundText = refundStatus(refund);

  return <section className="m02-panel" aria-label="契約變更、續期與終止影響">
    <p>作用對象：契約 {contract.id}（版本 {contract.version}）。只影響這一份契約。</p>
    {contract.state === "terminated" && <dl aria-label="終止與退款時間線">
      <dt>權益截止</dt><dd>{taipeiTime(contract.terminated_at)}・終止已生效</dd>
      <dt>退款狀態</dt><dd>{refundText ?? "目前無法確認"}
        {refundText && refund?.id && <>・原退款 <a href={"#/finance/refunds/" + refund.id}>{refund.id}</a>（由財會處理，本頁不執行退款）</>}
        <button type="button" disabled={loadingRefund} onClick={onReloadRefund}>重新查詢退款</button></dd>
    </dl>}
    {scheduled && <p role="status">{current ? "已登記終止，服務至" : "已登記終止，預定生效時間為"} {taipeiTime(contract.termination_effective_at ?? null)}。
      {!current && !!contract.services?.length && "本契約不會啟用。"}退款另行追蹤，不改變終止日期。</p>}
    {contract.state !== "terminated" && waiting.map(row => <p role="status" key={row.contract_service_id}>
      續約尚未開始：{row.service_code} 於 {taipeiTime(row.service_period_start)} 起，原期間照原日期結束。</p>)}
    <EntitlementImpact contract={contract} state={entitlements} onReload={onReloadEntitlements} />

    <fieldset disabled={busy}>
      <legend>契約關係</legend>
      {([["renewal", "續約"], ["termination", "單約終止"], ["parallel", "並行增購／替換"]] as const).map(([value, text]) => <label key={value}>
        <input type="radio" name="relation" checked={relation === value} onChange={() => setRelation(value)} />{text}</label>)}
    </fieldset>
    {error && <p role="alert">{error}</p>}

    {relation === "parallel" && <p>並行增購或替換由客戶在網站提出新申辦，並獨立確認價金與期間。新約未成立或客戶不同意時，本契約不變。</p>}

    {relation === "renewal" && <form onSubmit={event => {
      event.preventDefault();
      if (canRenew) onRenew({ effectiveAt: start, amount: amount.trim(), consentId: consent.trim() });
    }}>
      {current && <p>{cutoff ? "原約定期間至" : "目前期間至"} {taipeiTime(current.service_period_end)}；固定費用 {price ? `${price} ${current.untaxed_service_amount.currency}` : "多項服務，請分別由新申辦處理"}</p>}
      <label>新期間起始（臺北時間）
        <input type="datetime-local" disabled={busy} required value={start && taipeiInput(start)} onChange={event => changeStart(event.target.value ? fromTaipei(event.target.value) : "")} /></label>
      <button type="button" disabled={!canContinue || busy} onClick={() => current && changeStart(current.service_period_end)}>接續目前期間</button>
      <label>固定費用<input disabled={busy} required inputMode="decimal" value={amount} onChange={event => changeAmount(event.target.value)} /></label>
      <label>客戶同意證據 ID<input disabled={busy} value={consent} required={priceChanged} onChange={event => setConsent(event.target.value)} /></label>
      {priceChanged && <p>固定費用須符合公司核定方案。變更費用或起始時間後，請核對客戶同意的新版證據。</p>}
      {current && !canContinue && <p role="alert">無法核對目前期間的截止時間，請重新載入契約。</p>}
      {difference < 0 && <p role="alert">與目前期間重疊 {duration}，會重複收費。請修正起始日或接續目前期間。</p>}
      {difference > 0 && <p role="alert">與目前期間相隔 {duration}沒有服務。請修正起始日或接續目前期間。</p>}
      {priceChanged && !consent.trim() && <p role="status">等待客戶同意：新價尚未生效，原有效服務繼續。請客戶在網站確認新版後填入同意證據。
        <button type="button" onClick={() => changeAmount(price)}>取消新價，維持原條件</button></p>}
      <button type="submit" disabled={!canRenew}>確認變更</button>
    </form>}

    {relation === "termination" && <form onSubmit={event => {
      event.preventDefault();
      if (canTerminate && !busy && requestedAt && effectiveAt && reason.trim() && evidence.trim()) {
        onTerminate({ requestedAt, effectiveAt, reasonCode: reason.trim(), evidenceId: evidence.trim(), refundEvaluationRequired });
      }
    }}>
      <label><input type="checkbox" checked={originalTimes} disabled={busy} onChange={event => {
        setOriginalTimes(event.target.checked);
        setRequested("");
        setEnd("");
        setEvidence("");
      }} />貼上原通知時間（含時區，可保留小數秒）</label>
      {originalTimes && <p>請保留原通知的時區與精度，例如 2026-12-20T10:00:17.123456+08:00 或 2026-12-20T02:00:17Z。</p>}
      <label>客戶請求收到時間（{originalTimes ? "含時區" : "臺北時間"}）
        <input type={originalTimes ? "text" : "datetime-local"} step={originalTimes ? undefined : 1} disabled={busy} required
          value={requested} onChange={event => { setRequested(event.target.value); setEvidence(""); }} /></label>
      <label>契約核定終止生效時間（{originalTimes ? "含時區" : "臺北時間"}）
        <input type={originalTimes ? "text" : "datetime-local"} step={originalTimes ? undefined : 1} disabled={busy} required
          value={end} onChange={event => { setEnd(event.target.value); setEvidence(""); }} /></label>
      {((requested && !requestedAt) || (end && !effectiveAt)) &&
        <p role="alert">請核對原通知日期、時間與時區，小數秒最多六位。</p>}
      <label>原因代碼<input disabled={busy} required maxLength={80} value={reason} onChange={event => { setReason(event.target.value); setEvidence(""); }} /></label>
      <label><input type="checkbox" name="refund_evaluation_required" disabled={busy} checked={refundEvaluationRequired}
        onChange={event => { setRefundEvaluationRequired(event.target.checked); setEvidence(""); }} />原通知要求財會評估退款</label>
      {!refundEvaluationRequired && <p>僅限原通知載明不需評估時取消勾選。這次不新增退款評估，既有退款仍由財會處理。</p>}
      <label>終止通知證據 ID<input disabled={busy} required value={evidence} onChange={event => setEvidence(event.target.value)} /></label>
      <p>權益於生效時間截止，不等退款完成；退款與收入調整由財會依原款項處理。</p>
      <button type="submit" disabled={!canTerminate || busy || !requestedAt || !effectiveAt || !reason.trim() || !evidence.trim()}>登記終止生效</button>
    </form>}
  </section>;
}

function EntitlementImpact({ contract, state, onReload }: {
  contract: Contract;
  state: ViewState<Entitlement[]>;
  onReload: () => void;
}) {
  if (state.kind === "loading") return <p role="status">權益載入中，目前無法確認本契約與其他契約的權益。</p>;
  if (state.kind !== "ready" && state.kind !== "empty") {
    const detail = state.kind === "denied" ? "無權限查看此客戶的權益。"
      : state.kind === "error" ? `${state.problem.code}（${state.problem.correlation_id}）`
      : state.kind === "processing" ? `處理中，收據 ${state.receiptId}` : state.message;
    return <p role="alert">目前無法確認本契約與其他契約的權益。{detail}
      <button type="button" onClick={onReload}>重新查詢權益</button></p>;
  }
  const entitlements = state.kind === "ready" ? state.value : [];
  const cutoff = contract.terminated_at ?? contract.termination_effective_at;
  const own = entitlements.filter(row => row.contract_id === contract.id);
  const others = entitlements.filter(row => row.contract_id !== contract.id && ["active", "eligible"].includes(row.state));
  return <>
    <h3>本契約受影響的權益</h3>
    {own.length ? <ul>{own.map(row => <li key={row.id}>{row.service_code}・{beforeCutoff(row.valid_from, cutoff)
      ? <>{entitlementLabels[row.state]}・{taipeiTime(row.valid_from)} 至 {taipeiTime(
        cutoff && beforeCutoff(cutoff, row.valid_until) ? cutoff : row.valid_until)}</>
      : <>{contract.state === "terminated" ? "已失效・" : ""}終止後不啟用（原訂 {taipeiTime(row.valid_from)} 起）</>}</li>)}</ul>
      : <p>本契約目前沒有權益紀錄。</p>}
    <h3>變更後仍保留的其他契約權益</h3>
    {others.length ? <ul>{others.map(row => <li key={row.id}>{row.service_code}・契約 {row.contract_id}・
      {entitlementLabels[row.state]}・至 {taipeiTime(row.valid_until)}</li>)}</ul> : <p>此客戶沒有其他有效契約權益。</p>}
  </>;
}
