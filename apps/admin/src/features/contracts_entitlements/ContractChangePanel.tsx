import { useState } from "react";
import { taipeiTime } from "../../shell/runtime";
import { instantMicros } from "../analytics/AnalyticsTime";
import type { Progress } from "../subscriptions/api";
import { refundDisplay } from "../subscriptions/refund";
import { canRecord, evidenceUuid, latestServices, renewalBillingLabel, renewalPeriod, type RenewalPeriod } from "./renewalInstruction";
import type { Contract, Entitlement, RenewalInstruction, ViewState } from "./types";
import { isAllowed } from "./viewState";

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

export function ContractChangePanel({ contract, entitlements, onReloadEntitlements, refund, linkRefund, loadingRefund, onReloadRefund, busy, error, onRenew, onTerminate, onInstruction }: {
  contract: Contract;
  /** Every contract of the customer, so the services that stay are visible next to the one that changes. */
  entitlements: ViewState<Entitlement[]>;
  onReloadEntitlements: () => void;
  refund: Progress["refund"];
  linkRefund: boolean;
  loadingRefund: boolean;
  onReloadRefund: () => void;
  busy: boolean;
  error: string | null;
  onRenew: (request: RenewalRequest) => void;
  onTerminate: (request: TerminationRequest) => void;
  onInstruction?: (request: RenewalInstruction) => void;
}) {
  const [relation, setRelation] = useState<"renewal" | "instruction" | "termination" | "parallel">("renewal");
  const cutoff = contract.terminated_at ?? contract.termination_effective_at;
  const services = (contract.services ?? []).filter(row => beforeCutoff(row.service_period_start, cutoff));
  const current = latestServices(contract)?.find(row => beforeCutoff(row.service_period_start, cutoff));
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
  const billing = renewalBillingLabel(contract);
  const canContinue = !!current && !cutoff && !!billing;
  const period = renewalPeriod(contract);
  const hasInstructions = isAllowed(contract.allowed_actions, "record_renewal_instruction")
    || services.some(row => typeof row.auto_renew === "boolean");
  const declined = period?.decision === "declined";
  const priceChanged = amount.trim() !== price;
  // Money.amount (DEC) stays a decimal string through confirmation and submission.
  const validAmount = /^-?(?:0|[1-9]\d{0,13})(?:\.\d{1,6})?$/.test(amount.trim());
  const consentRequired = priceChanged || declined;
  const invalidConsent = !!consent.trim() && !evidenceUuid.test(consent.trim());
  const canRenew = isAllowed(contract.allowed_actions, "create_contract_amendment") && canContinue
    && !busy && !!start && difference === 0 && validAmount && !invalidConsent && (!consentRequired || !!consent.trim());
  const canTerminate = isAllowed(contract.allowed_actions, "terminate_contract") && !busy
    && !!requestedAt && !!effectiveAt && !!reason.trim() && evidenceUuid.test(evidence.trim());
  const scheduled = contract.termination_effective_at && contract.state !== "terminated";
  const timeline = refundDisplay(refund);

  return <section className="m02-panel" aria-label="契約變更、續期與終止影響">
    <p>作用對象：契約 {contract.id}（版本 {contract.version}）。只影響這一份契約。</p>
    {contract.state === "terminated" && <dl aria-label="終止與退款時間線">
      <dt>權益截止</dt><dd>{taipeiTime(contract.terminated_at)}・終止已生效</dd>
      <dt>退款狀態</dt><dd>{timeline.impact}
        {timeline.id && <>・原退款 {linkRefund ? <a href={"#/finance/refunds/" + timeline.id}>{timeline.id}</a> : timeline.id}（由財會處理，本頁不執行退款）</>}
        <button type="button" disabled={loadingRefund} onClick={onReloadRefund}>重新查詢退款</button></dd>
    </dl>}
    {scheduled && <p role="status">{services.length ? "已登記終止，服務至" : "已登記終止，預定生效時間為"} {taipeiTime(contract.termination_effective_at ?? null)}。
      {!services.length && !!contract.services?.length && "本契約不會啟用。"}退款另行追蹤，不改變終止日期。</p>}
    {contract.state !== "terminated" && waiting.map(row => <p role="status" key={row.contract_service_id}>
      續約尚未開始：{row.service_code} 於 {taipeiTime(row.service_period_start)} 起，原期間照原日期結束。</p>)}
    <EntitlementImpact contract={contract} state={entitlements} onReload={onReloadEntitlements} />

    {period && !cutoff && !["terminated", "expired"].includes(contract.state) && <p role="status">最新一期至 {taipeiTime(period.end)}。
      {declined ? "已登記不續約，已付服務仍依原約履行。"
        : period.autoRenew ? "已授權自動續訂。" : "未啟用自動續訂。"}</p>}
    <fieldset disabled={busy}>
      <legend>契約關係</legend>
      {([["renewal", "續約"], ["instruction", "自動續訂意願"], ["termination", "單約終止"], ["parallel", "並行增購／替換"]] as const)
        .filter(([value]) => value !== "instruction" || hasInstructions)
        .map(([value, text]) => <label key={value}>
          <input type="radio" name="relation" checked={relation === value} onChange={() => setRelation(value)} />{text}</label>)}
    </fieldset>
    {error && <p role="alert">{error}</p>}

    {relation === "instruction" && (period
      ? <InstructionForm contract={contract} period={period} busy={busy} onRecord={onInstruction} />
      : <p role="alert">無法核對最新一期的完整服務與意願，請重新載入契約。勿以終止替代取消自動續訂。</p>)}

    {relation === "parallel" && <p>並行增購或替換由客戶在網站提出新申辦，並獨立確認價金與期間。新約未成立或客戶不同意時，本契約不變。</p>}

    {relation === "renewal" && !billing && <p role="status">
      {terms.length === 1 && terms[0]?.billing_interval === "one_time"
        ? "一次性服務無法直接續約。"
        : "僅可直接續約單項月繳或年繳服務。"}如需另購，請客戶在網站提出新申辦。
    </p>}
    {relation === "renewal" && billing && <form onSubmit={event => {
      event.preventDefault();
      if (canRenew) onRenew({ effectiveAt: start, amount: amount.trim(), consentId: consent.trim() });
    }}>
      {current && <p>{cutoff ? "原約定期間至" : "目前期間至"} {taipeiTime(current.service_period_end)}；{billing}固定費用 {price} {current.untaxed_service_amount.currency}</p>}
      <label>新期間起始（臺北時間）
        <input type="datetime-local" disabled={busy} required value={start && taipeiInput(start)} onChange={event => changeStart(event.target.value ? fromTaipei(event.target.value) : "")} /></label>
      <button type="button" disabled={!canContinue || busy} onClick={() => current && changeStart(current.service_period_end)}>接續目前期間</button>
      <label>固定費用<input disabled={busy} required inputMode="decimal" value={amount} onChange={event => changeAmount(event.target.value)} /></label>
      {amount && !validAmount && <p role="alert">固定費用請填十進位金額，整數最多 14 位、小數最多 6 位，請勿使用多餘前導零、逗號或百分比。</p>}
      <label>客戶同意證據 ID<input disabled={busy} value={consent} required={consentRequired} onChange={event => setConsent(event.target.value)} /></label>
      {invalidConsent && <p role="alert">請核對客戶同意證據的 UUID 格式。</p>}
      {declined && <p>客戶已明示不續約。另行申辦下一期，請先取得新的本人同意並填入證據 ID。</p>}
      {priceChanged && <p>固定費用須符合公司核定方案。變更費用或起始時間後，請核對客戶同意的新版證據。</p>}
      {!cutoff && !current && <p role="alert">無法核對目前期間的截止時間或服務項目，請重新載入契約。</p>}
      {difference < 0 && <p role="alert">與目前期間重疊 {duration}，會重複收費。請修正起始日或接續目前期間。</p>}
      {difference > 0 && <p role="alert">與目前期間相隔 {duration}沒有服務。請修正起始日或接續目前期間。</p>}
      {priceChanged && !consent.trim() && <p role="status">
        {validAmount && "等待客戶同意：新價尚未生效，原有效服務繼續。請客戶在網站確認新版後填入同意證據。"}
        <button type="button" onClick={() => changeAmount(price)}>取消新價，維持原條件</button></p>}
      <button type="submit" disabled={!canRenew}>確認變更</button>
    </form>}

    {relation === "termination" && <form onSubmit={event => {
      event.preventDefault();
      if (canTerminate) {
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
      {evidence && !evidenceUuid.test(evidence.trim()) && <p role="alert">請核對終止通知證據的 UUID 格式。</p>}
      <p>權益於生效時間截止，不等退款完成；退款與收入調整由財會依原款項處理。</p>
      <button type="submit" disabled={!canTerminate}>登記終止生效</button>
    </form>}
  </section>;
}

function InstructionForm({ contract, period, busy, onRecord }: {
  contract: Contract;
  period: RenewalPeriod;
  busy: boolean;
  onRecord?: (body: RenewalInstruction) => void;
}) {
  const [decision, setDecision] = useState<RenewalInstruction["decision"]>();
  const [requested, setRequested] = useState("");
  const [evidence, setEvidence] = useState("");
  const [verified, setVerified] = useState(false);
  const requestedAt = noticeTime(requested.trim(), true);
  const canAuthorize = canRecord(contract, period, "authorized");
  const canDecline = canRecord(contract, period, "declined");
  const editable = !!onRecord && !busy && (canAuthorize || canDecline);
  const valid = editable && decision && canRecord(contract, period, decision) && requestedAt
    && evidenceUuid.test(evidence.trim()) && verified;
  const choose = (value: RenewalInstruction["decision"]) => {
    setDecision(value);
    setEvidence("");
    setVerified(false);
  };

  return <form className="m02-instruction" aria-label="依本人原件登錄續訂意願" onSubmit={event => {
    event.preventDefault();
    if (valid && decision && requestedAt) onRecord?.({
      decision, contract_service_ids: period.ids, requested_at: requestedAt, customer_request_evidence_id: evidence.trim(),
    });
  }}>
    <p>本次適用 {taipeiTime(period.start)} 至 {taipeiTime(period.end)} 的全部服務。</p>
    <ul>{period.ids.map((id, i) => <li key={id}>{period.codes[i]} · {id}</li>)}</ul>
    <p>收到不續約原件後，請結束本次續約提案，保留原約與已付期間的權益。登錄意願不新增期間、不扣款，也不終止契約。</p>
    <p>涉及申訴或 AML 限制時，請先交專責人員處理。</p>
    {(!onRecord || !contract.allowed_actions.includes("record_renewal_instruction"))
      && <p role="alert">目前無法代登，請由有權限的契約營運人員核對契約及原件。</p>}
    <fieldset disabled={!editable}>
      <legend>客戶本人明示的選擇</legend>
      <label><input type="radio" name="instruction" disabled={!canDecline} checked={decision === "declined"}
        onChange={() => choose("declined")} />明示不續約／取消自動續訂</label>
      <label><input type="radio" name="instruction" disabled={!canAuthorize} checked={decision === "authorized"}
        onChange={() => choose("authorized")} />授權自動續訂</label>
    </fieldset>
    <p>僅可在本期付款前登錄授權，未取得本人明確同意時不得代為勾選。</p>
    <label>本人原件時間（含時區）
      <input type="text" required disabled={!editable} value={requested} placeholder="2026-12-21T14:00:09+08:00"
        onChange={event => { setRequested(event.target.value); setEvidence(""); setVerified(false); }} /></label>
    {requested && !requestedAt && <p role="alert">請保留原件日期、時間與時區，小數秒最多六位。</p>}
    <label>本人原件證據 ID（UUID）
      <input required disabled={!editable} value={evidence} onChange={event => { setEvidence(event.target.value); setVerified(false); }} /></label>
    {evidence && !evidenceUuid.test(evidence.trim()) && <p role="alert">請核對原件證據的 UUID 格式。</p>}
    <label><input type="checkbox" disabled={!editable} checked={verified} onChange={event => setVerified(event.target.checked)} />
      已核對本人原件、意願及全部服務，且未涉申訴或 AML 限制</label>
    <button type="submit" disabled={!valid}>登錄續訂意願</button>
  </form>;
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
