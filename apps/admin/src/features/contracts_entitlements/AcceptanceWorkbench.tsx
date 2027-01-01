import React, { useRef, useState } from "react";
import { corrections, customerNotice, type Correction } from "../subscriptions/work";
import { taipeiTime } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import type { AcceptanceReview, CompanyAcceptance, ViewState } from "./types";
import type { AcceptanceHold } from "./acceptanceCommand";
import { evidenceUuid } from "./renewalInstruction";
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

/** Whether the case is already decided. The accepted timestamp, not a missing record, marks it complete. */
export interface ApplicationAcceptanceStatus {
  applicationState: string;
  companyAcceptedAt: string | null;
  contractId: string | null;
}

export interface DecisionDraft {
  reasonCode: string;
  /** Without it the service starts on acceptance. */
  startsAt?: string;
  capacity?: "confirmed" | "later_start";
  consentId?: string;
  items?: Correction[];
  /** Website items the customer has to correct. Only with customer_data. */
  requestedFields?: string[];
}

const GATE_LABELS: Record<Exclude<keyof GateSummary, "references">, string> = {
  kyc: "KYC", suitability: "適合度", clearance: "業務准入（中性結論）", payment: "收款",
};
const GATE_VALUES: Record<string, string> = {
  pending: "待處理", approved: "通過", rejected: "未通過", refresh_required: "需更新", suitable: "適合", conditional: "有條件適合",
  not_suitable: "不適合", denied: "未通過", expired: "已逾期", not_required: "不以收款為條件", authorized: "已授權", paid: "已收款",
  refunded: "已退款", disputed: "爭議中",
};
const STATE_LABELS: Record<string, string> = {
  draft: "草稿", customer_signed: "客戶已簽署", due_diligence_pending: "盡職調查中", review_in_progress: "審核中",
  accepted: "公司已承接", rejected: "不承接", withdrawn: "客戶已放棄",
};
const DECISIONS = { accept: "確認承接", request_changes: "退回補正", reject: "不承接" } as const;
/** Why M01 keeps the question without asking the customer now. */
const HELD: Record<string, string> = {
  no_registration: "網站尚無收件，等待客戶首次送出資料並核對", newer_version_received: "客戶已送出較新版本，等待核對",
  registration_not_submitted: "客戶正在網站修改，等待重新送出", source_check_required: "來源原件待查明，暫不向客戶索取",
  application_closed: "原申辦已結束，疑點保留至新版資料核對",
};
const GATE_KEYS = ["kyc", "suitability", "clearance", "payment"] as const;
const PASSING = new Set(["approved", "suitable", "conditional", "authorized", "paid"]);

export function AcceptanceWorkbench({ state, gates, applicationStatus, review, hold, transfer, onDecide, onReload }: {
  state: ViewState<CompanyAcceptance>;
  gates: GateSummary;
  applicationStatus: ApplicationAcceptanceStatus | null;
  review: AcceptanceReview | null;
  transfer?: { send?: () => void; status: React.ReactNode };
  hold?: AcceptanceHold | null;
  onDecide: (decision: CompanyAcceptance["decision"], draft: DecisionDraft) => Promise<void>;
  onReload: () => void;
}) {
  const [decision, setDecision] = useState<CompanyAcceptance["decision"] | "">("");
  const [reasonCode, setReasonCode] = useState("");
  const [startsAt, setStartsAt] = useState("");
  const [capacity, setCapacity] = useState<"" | "confirmed" | "later_start" | "none">("");
  const [consentId, setConsentId] = useState("");
  const [items, setItems] = useState<Correction[]>([]);
  const [chosen, setChosen] = useState<string[]>([]);
  const submitting = useRef(false);
  const [busy, setBusy] = useState(false);
  const [unknown, setUnknown] = useState(false);
  if (state.kind === "loading") return <p role="status">公司承接決定載入中…</p>;
  if (state.kind === "denied") return <><StatePanel transfer={transfer?.send} kind="denied" title="待授權承接人處理"
    reference="需公司承接職務，且不可為本契約條款的製作或核准者。財會收款確認不能替代承接" />{transfer?.status}</>;
  if (state.kind === "error") return <p role="alert">{state.problem.code}（{state.problem.correlation_id}）
    <button type="button" onClick={onReload}>重查申辦</button></p>;
  if (state.kind === "empty" && !applicationStatus) return <p>{state.message}</p>;

  const missing = GATE_KEYS.filter(key => key !== "payment" && !PASSING.has(gates[key]));
  const { references } = gates;
  // A signature returned for new terms or signing cannot carry an acceptance; the server refuses it too.
  const resign = !!review?.decisions.some(row => row.decision === "request_changes"
    && row.correction_items?.some(item => item === "contract_terms" || item === "customer_signature")
    && row.decision_evidence_ids.includes(references.customerSignatureId ?? ""));
  const allGatesPass = !missing.length && !resign
    && Boolean(references.kycSubmissionId && references.suitabilityAssessmentId && references.businessClearanceId);
  const acceptance = state.kind === "conflict" || state.kind === "ready" || state.kind === "stale" ? state.value : undefined;
  const alreadyAccepted = Boolean(applicationStatus?.companyAcceptedAt) || applicationStatus?.applicationState === "accepted";
  const pending = applicationStatus && ["customer_signed", "due_diligence_pending", "review_in_progress"].includes(applicationStatus.applicationState);
  const canDecide = !busy && !unknown && !hold && !alreadyAccepted && pending && !applicationStatus.contractId && Boolean(references.customerSignatureId)
    && (state.kind === "empty" || (state.kind === "ready" && isAllowed(state.value.allowed_actions, "decide_company_acceptance")));
  const locked = busy || unknown || !!hold || !canDecide;
  const paid = gates.payment === "paid";
  const source = review?.registration_items;
  const returnable = source?.state === "available" ? source.items : null;
  // The website has sent nothing, so there is no item to name. The return then says so by itself.
  const noReceipt = source?.state === "no_registration";
  const asked = review?.customer_data_return;
  const itemName = (code: string) => returnable?.find(row => row.code === code)?.name ?? code;
  const asksCustomer = decision === "request_changes" && items.includes("customer_data");
  // A list read again can have lost an item that was chosen before.
  const fields = chosen.filter(code => returnable?.some(row => row.code === code));
  const startMs = Date.parse(startsAt + "+08:00");
  const agreedStart = Number.isFinite(startMs) ? new Date(startMs).toISOString() : undefined;
  const invalidStart = !!startsAt && (!agreedStart || (capacity === "later_start" && startMs <= Date.now()));
  const validConsent = evidenceUuid.test(consentId.trim());
  const ready = decision === "accept"
    ? allGatesPass && !invalidStart && (capacity === "confirmed" || (capacity === "later_start" && !!agreedStart && validConsent))
    : decision === "request_changes" ? items.length > 0 && (!asksCustomer || noReceipt || (fields.length > 0 && fields.length <= 20)) : decision === "reject";
  const submit = async () => {
    if (submitting.current || !canDecide || !decision || !ready || !reasonCode.trim()) return;
    // The agreed time may have passed while the drawer was open.
    if (decision === "accept" && capacity === "later_start" && startMs <= Date.now()) {
      setConsentId("");
      return;
    }
    submitting.current = true;
    setBusy(true);
    try {
      await onDecide(decision, { reasonCode: reasonCode.trim(), ...(decision === "request_changes" ? { items } : {}),
        ...(asksCustomer ? { requestedFields: fields } : {}),
        ...(decision === "accept" && capacity && capacity !== "none" ? { startsAt: agreedStart, capacity,
          ...(capacity === "later_start" ? { consentId: consentId.trim() } : {}) } : {}) });
    } catch {
      // An unexpected callback failure cannot prove the command was rejected.
      setUnknown(true);
      return;
    } finally {
      setBusy(false);
    }
    submitting.current = false;
  };

  return (
    <section className="m02-panel" aria-label="公司承接決定">
      {review?.transfer && <p>本案轉派承接人：{review.transfer.assignee_id}</p>}
      {state.kind === "conflict" && <div role="alert"><p>{state.message}</p><button type="button" onClick={onReload}>重載版本</button></div>}
      {state.kind === "processing" && <p role="status">決策處理中，收據：{state.receiptId}</p>}
      {unknown && <p role="alert">決策結果未知，請核對原件，勿重送。</p>}
      {hold?.kind === "busy" && <p role="status">決策處理中，請勿重送。</p>}
      {hold?.kind === "blocked" && <p role="alert">無法核對原操作，請由原承接人查明，勿重送。</p>}
      {hold?.kind === "changed" && <p role="alert">申辦內容已改變（原版本 {hold.version}），請重看新版再確認。草稿已保留。
        <button type="button" onClick={onReload}>重載版本</button></p>}
      {hold?.kind === "unknown" && <p role="alert">決策結果未知，勿重送。原版本 {hold.version} · 原操作 {hold.key}
        {hold.reference && <> · 參考識別 {hold.reference}</>} <button type="button" onClick={onReload}>查詢原筆</button></p>}
      {hold?.kind === "confirmed" && <p role="status">原版本 {hold.version} · 決策收據 {hold.reference}
        <button type="button" onClick={onReload}>查詢原筆</button></p>}
      {acceptance && <p role="status">本次公司決策：{DECISIONS[acceptance.decision]}（{taipeiTime(acceptance.decided_at)}）</p>}
      {review && <dl aria-label="決定對象">
        <dt>決定對象</dt><dd>申辦 {review.id}・版本 {review.version}・{STATE_LABELS[review.state] ?? review.state}</dd>
        <dt>契約包版本</dt><dd>{review.package_version_id}</dd>
        <dt>適用範圍</dt><dd>只適用本申辦，不影響同客戶其他契約</dd>
        <dt>待決原因</dt><dd>{alreadyAccepted ? "無，公司已承接" : missing.length ? missing.map(key => GATE_LABELS[key]).join("、") + "尚未通過"
          : resign ? "原簽署已退回，等待客戶重新簽署"
          : "必要審查已具備，待確認服務容量與承接決定"}</dd>
        {asked && <><dt>客戶資料更正</dt><dd>{asked.state === "correction_requested" ? "已向客戶提出更正，等待新版資料與核對"
          : asked.state === "held" ? HELD[asked.held_reason ?? ""] ?? "已保留疑點，等待客戶資料核對"
          : asked.state === "failed" ? "更正要求未被接受，請契約營運查明；查明前不可承接" : "更正要求結果待確認，確認前不可承接"}</dd></>}
        <dt>已收款處理</dt><dd>{paid ? <>原款項 {review.payment_id}。已收款不是必須承接的理由；不承接時沿原筆交財會處理，不另建應收</> : "尚無已確認款項"}</dd>
      </dl>}
      {alreadyAccepted && applicationStatus && <p role="status"><strong>公司已承接</strong>
        {applicationStatus.companyAcceptedAt && <>：{taipeiTime(applicationStatus.companyAcceptedAt)}</>}
        {applicationStatus.contractId && <>・契約 {applicationStatus.contractId}</>}。此申請不能重複承接。</p>}
      <table>
        <caption>承接條件：必要審查全部通過才可承接；收款不是承接前提</caption>
        <thead><tr><th scope="col">項目</th><th scope="col">狀態</th><th scope="col">依據紀錄</th></tr></thead>
        <tbody>
          <tr><th scope="row">客戶簽署</th><td>{resign ? "已退回，待重新簽署" : references.customerSignatureId ? "已核驗" : "尚未具備"}</td><td>{references.customerSignatureId ?? "尚未建立"}</td></tr>
          {GATE_KEYS.map(key => <tr key={key}><th scope="row">{GATE_LABELS[key]}</th><td>{GATE_VALUES[gates[key]] ?? gates[key]}</td>
            <td>{{ kyc: references.kycSubmissionId, suitability: references.suitabilityAssessmentId,
              clearance: references.businessClearanceId, payment: review?.payment_id }[key] ?? "尚未建立"}</td></tr>)}
        </tbody>
      </table>
      {!!review?.decisions.length && <section aria-label="先前決定"><h3>先前決定</h3><ul>{review.decisions.map(row => <li key={row.id}>
        {taipeiTime(row.decided_at)}・{DECISIONS[row.decision]}{!!row.correction_items?.length && "："
          + row.correction_items.map(item => (corrections[item as Correction]?.label ?? item)
            + (item !== "customer_data" ? "" : row.requested_fields?.length ? `（${row.requested_fields.map(itemName).join("、")}）`
              : row.no_items_reason ? "（網站尚無收件，未指定項目）" : "")).join("、")}</li>)}</ul></section>}

      {pending && !alreadyAccepted && <form onSubmit={event => { event.preventDefault(); void submit(); }}>
        <fieldset disabled={locked}>
          <legend>決定</legend>
          {(Object.keys(DECISIONS) as CompanyAcceptance["decision"][]).map(value => <label key={value}>
            <input type="radio" name="decision" checked={decision === value} onChange={() => setDecision(value)} />{DECISIONS[value]}</label>)}
        </fieldset>
        {decision === "accept" && <>
          <fieldset disabled={locked}>
            <legend>服務負責人與容量</legend>
            {([["confirmed", "已確認合資格人員與容量"], ["later_start", "目前無合格容量，客戶已同意較晚起始"], ["none", "沒有可行的承接安排"]] as const)
              .map(([value, text]) => <label key={value}>
                <input type="radio" name="capacity" checked={capacity === value} onChange={() => {
                  setCapacity(value);
                  setStartsAt("");
                  setConsentId("");
                }} />{text}</label>)}
            <p>容量目前沒有核定的系統來源（待核定），由承接人依主管確認判斷。</p>
          </fieldset>
          {capacity === "none" && <p role="alert">無法承接。請退回補正重新約定起始，或作成不承接；不可先開通再補足人員。</p>}
          {resign ? <p role="alert">原簽署已退回補正，客戶重新簽署前無法承接；仍可退回補正或不承接。</p>
            : !allGatesPass && <p role="alert">尚有必要審查未通過，無法承接；仍可退回補正或不承接。</p>}
          <label>約定服務起始（臺北時間{capacity === "later_start" ? "" : "，留空為承接時"}）
            <input type="datetime-local" readOnly={locked || !capacity || capacity === "none"} required={capacity === "later_start"} value={startsAt} onChange={event => { setStartsAt(event.target.value); setConsentId(""); }} /></label>
          {invalidStart && <p role="alert">{capacity === "later_start"
            ? "延後起始必須選擇未來時間。請與客戶重新約定，並提供新日期的同意證據。"
            : "請核對約定服務起始時間。"}</p>}
          {capacity === "later_start" && <label>客戶同意新起始的證據 ID
            <input readOnly={locked} required value={consentId} onChange={event => setConsentId(event.target.value)} /></label>}
          {capacity === "later_start" && consentId && !validConsent && <p role="alert">請核對新起始同意證據的 UUID 格式。</p>}
        </>}
        {decision === "request_changes" && <fieldset disabled={locked}>
          <legend>補正項目（至少一項）</legend>
          {(Object.entries(corrections) as [Correction, { label: string; owner: string }][]).map(([value, row]) => <label key={value}>
            <input type="checkbox" checked={items.includes(value)} onChange={event => setItems(event.target.checked
              ? [...items, value] : items.filter(item => item !== value))} />{row.label}<small>由{row.owner}處理</small></label>)}
        </fieldset>}
        {asksCustomer && <fieldset disabled={locked}>
          <legend>請客戶更正的資料（1 至 20 項）</legend>
          {returnable?.map(row => <label key={row.code}>
            <input type="checkbox" checked={chosen.includes(row.code)} onChange={event => setChosen(event.target.checked
              ? [...chosen, row.code] : chosen.filter(code => code !== row.code))} />{row.name}</label>)}
          {noReceipt && <p role="status">網站尚無此客戶的收件，沒有項目可選。退回後會記為「等待首次收件」，客戶在網站送出資料並核對後才可承接。</p>}
          {!returnable && !noReceipt && <p role="alert">可更正的項目未知，暫時不能以客戶基本資料退回。讀到項目前請勿送出，也不代表沒有項目。</p>}
          {returnable?.length === 0 && <p role="alert">來源沒有列出可更正的項目，暫時不能以客戶基本資料退回。</p>}
          <button type="button" onClick={onReload}>重新讀取項目</button>
        </fieldset>}
        <label>理由代碼（內部，不對客）
          <input readOnly={locked} required maxLength={80} value={reasonCode} onChange={event => setReasonCode(event.target.value)} />
        </label>
        {decision && <section aria-label="對客說明預覽"><h3>對客說明預覽</h3>
          <p>{decision === "accept" && (!ready || locked)
            ? "目前無法確認承接，暫不顯示承接通知。"
            : customerNotice(decision, { items, startsAt: agreedStart && taipeiTime(agreedStart), paid })}</p>
          <p><small>文案待核定（TBD）。不含理由代碼與審查內部資料。</small></p></section>}
        <button type="submit" disabled={locked || !decision || !ready || !reasonCode.trim()}>{decision ? DECISIONS[decision] : "請先選擇決定"}</button>
      </form>}
    </section>
  );
}
