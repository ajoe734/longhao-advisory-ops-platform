import { useEffect, useRef, useState, type FormEvent } from "react";
import { confirmImpact, StatePanel } from "../../shell/states";
import { PromiseReview } from "./PromiseReview";
import { useSourceCommand, useSourceQuery } from "./sourceApi";
import { activityTypes, conversionStates, label, serviceName, short, time } from "./sourceLabels";
import { CommandStatus, SourceError } from "./SourceStatus";
import type { Conversion, ConversionContext, Transaction } from "./types";

const REASONS = ["need_confirmed", "proposal_accepted", "obstacle_removed"];
const COMMISSION_ROLES = ["sales", "commission_operator", "commission_approver"];
const commissionStages = { none: "尚未試算", calculated: "已試算，待核准", approved: "已核准，尚未發放", paid: "已發放", adjusted: "已有沖回或調整" };
const money = (value: { amount: string; currency: string }) =>
  Number(value.amount).toLocaleString("zh-TW", { style: "currency", currency: value.currency });

function TransactionFacts({ row }: { row: Transaction }) {
  return <>{serviceName(row.service_code)}・服務契約 {short(row.contract_id)}
    {row.amount && `・${money(row.amount)}`}・{row.paid_at ? `收款 ${time(row.paid_at)}` : "收款待確認"}
    ・{row.effective_at ? `生效 ${time(row.effective_at)}` : "尚未生效"}</>;
}

/** S12.2: who really brought this deal about, from formal transactions and earlier contacts only. */
export function ConversionPanel({ id, version, fetcher, actorId, roles, onChanged }: {
  id: string; version?: number; fetcher: typeof fetch; actorId: string; roles: string[]; onChanged: () => void;
}) {
  const path = `/crm/opportunities/${encodeURIComponent(id)}/conversion-context`;
  const { result, reload } = useSourceQuery<ConversionContext>(fetcher, path);
  const command = useSourceCommand<Conversion>(fetcher, path);
  const [contract, setContract] = useState("");
  const [cited, setCited] = useState<string[]>([]);
  const [sent, setSent] = useState<number | null>(null);
  const [issue, setIssue] = useState("");
  const [receipt, setReceipt] = useState("");
  // Another form of this page changed the case. Claims need its current version.
  const seen = useRef(version);
  useEffect(() => {
    if (seen.current !== version) reload();
    seen.current = version;
  }, [version]);

  if (result.state === "loading") return <StatePanel kind="loading" title="成交歸屬" />;
  const data = result.state === "ready" ? result.data : result.previous;
  if (!data) return <SourceError error={result.state === "error" ? result.error : null} reload={reload} />;
  const { opportunity, conversion, commission } = data;
  const request = conversion?.evidence_request;
  const waiting = request && !request.answered_at ? request : null;
  const decided = conversion?.state === "approved" || conversion?.state === "reversed" || conversion?.state === "rejected";
  const own = data.claims.some((row) => row.salesperson_id === actorId);
  const ready = data.transactions.filter((row) => row.established && row.finance_transaction_ref
    && (!row.conversion_id || row.conversion_id === conversion?.id));
  // An answer stays on the deal that was claimed. It only adds existing records.
  const supplement = Boolean(waiting && own);
  const claimable = supplement || (opportunity.allowed_actions.includes("claim_conversion") && !own && !decided && conversion?.state !== "disputed");
  const chosen = supplement ? data.transactions.find((row) => row.contract_id === conversion?.contract_id)
    : ready.find((row) => row.contract_id === contract) ?? (ready.length === 1 ? ready[0] : undefined);
  const onClaim = new Set(data.claims.flatMap((row) => row.activity_ids));
  const reviewing = Boolean(conversion && !data.review_block && !decided);
  const busy = command.busy || result.state === "error" || command.error?.problem.status === 412;

  async function finish(response: Conversion | null, text: string) {
    if (!response) return;
    setReceipt(text);
    setCited([]);
    reload();
    onChanged();
  }
  async function send(url: string, version: number, body: object, title: string, text: string) {
    setIssue("");
    setReceipt("");
    setSent(version);
    await finish(await command.run(url, version, body, title), text);
  }
  function claim(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!chosen?.finance_transaction_ref) return setIssue("請選擇已成立的正式交易。");
    if (!cited.length) return setIssue("請勾選成交前的活動紀錄。");
    void send(`/crm/opportunities/${id}/conversion-claims`, opportunity.version, {
      application_id: chosen.application_id, contract_id: chosen.contract_id, finance_transaction_ref: chosen.finance_transaction_ref,
      sales_activity_ids: cited, conversion_type: opportunity.type, claimed_salesperson_id: actorId,
      reason_code: String(new FormData(event.currentTarget).get("reason")),
    }, supplement ? "補證" : "提交歸因", supplement ? "已補上既有紀錄，待覆核。" : "已送覆核。歸屬生效前不會計獎。");
  }
  function decide(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!conversion) return;
    const form = new FormData(event.currentTarget);
    const decision = String(form.get("decision"));
    const person = String(form.get("person") ?? "");
    if (decision === "approve" && !person) return setIssue("請選擇促成人，或選客戶自助。");
    if (decision === "approve" && !confirmImpact({
      subject: person === "none" ? "客戶自助，不計業務獎金" : `促成人 ${short(person)}`, version: conversion.version,
      amount: chosenAmount(data!, conversion), effective: "核准後立即", consequence: "歸屬生效並送財會；更正須另開版本",
    })) return;
    void send(`/crm/conversions/${conversion.id}/decision`, conversion.version, {
      decision, reason_code: String(form.get("reason")), causality_evidence_asset_id: String(form.get("evidence")),
      approved_salesperson_id: decision === "approve" && person !== "none" ? person : null,
    }, { approve: "確認歸屬", reject: "駁回歸因", dispute: "列為爭議" }[decision] ?? "裁定",
    { approve: "歸屬已生效。", reject: "已駁回，原申請保留。", dispute: "已列為爭議，爭議獎金凍結。" }[decision] ?? "");
  }
  const activities = data.activities.filter((row) => onClaim.has(row.id));

  return <section className="m10-stack" aria-label="成交歸屬、爭議與獎金連結">
    <h3>成交歸屬、爭議與獎金連結</h3>
    {result.state === "error" && <SourceError error={result.error} reload={reload} />}
    <CommandStatus command={command} version={sent} onReload={() => { command.clear(); reload(); onChanged(); }}
      onQuery={() => void command.query().then((response) => finish(response, "已查回原操作結果。"))} />
    {receipt && <p role="status">{receipt}</p>}

    {data.transactions_state === "unavailable" && <StatePanel kind="failed" title="正式交易暫時無法讀取" reference={short(id)} retry={reload} />}
    {data.transactions_state === "ready" && !ready.length && !decided && <section className="m10-notice" role="status"><h4>待確認交易</h4>
      {data.transactions.length === 0 ? <p>此客戶尚無這項服務的正式交易。業務手記成交不會產生歸因。</p>
        : <ul>{data.transactions.map((row) => <li key={row.contract_id}><TransactionFacts row={row} />・尚缺：{row.blockers.map(label).join("、") || "已由其他機會提出"}</li>)}</ul>}
      <p>只可查原案，不能先計獎。{data.transactions.some((row) => row.blockers.includes("payment_result_unknown")) && "原付款由財會查明，已成立的契約不受影響。"}</p></section>}
    {conversion?.state === "disputed" && <section className="m10-notice" role="alert"><h4>爭議中</h4>
      <p>有爭議的獎金已凍結。客戶服務不中止。請交無利益衝突的業務主管裁定。</p></section>}
    {waiting && <section className="m10-notice" role="status"><h4>補證中</h4>
      <p>承辦：{data.claims.map((row) => short(row.salesperson_id)).filter((name, index, all) => all.indexOf(name) === index).join("、")}・退回 {time(waiting.requested_at)}</p>
      <ul>{waiting.missing.map((item) => <li key={item}>缺件：{item}</li>)}</ul>
      <p>只能補既有紀錄，不可事後新造證據。原申請保留。</p></section>}
    {data.refunds.length > 0 && <section className="m10-notice" role="status"><h4>已生效後退費</h4>
      <p>原交易 {conversion && short(conversion.finance_transaction_ref)}・原歸屬與原批次保留，調整另列。</p>
      <ul>{data.refunds.map((row) => <li key={row.refund_id}>退款 {short(row.refund_id)}・調整金額 {money(row.amount)}
        ・{row.confirmed_at ? `確認 ${time(row.confirmed_at)}，由財會沖回原獎金批次` : "尚未確認，獎金不先沖回"}</li>)}</ul></section>}

    <section className="m10-panel" aria-label="歸屬角色">
      <h4>歸屬角色</h4>
      <dl className="m10-source-facts">
        <dt>維護人</dt><dd>{short(data.maintenance_owner_id)}</dd>
        <dt>承辦人</dt><dd>{short(opportunity.owner_id)}</dd>
        <dt>實際促成人</dt><dd>{data.facilitator_id ? short(data.facilitator_id) : decided && conversion?.state !== "rejected" ? "客戶自助，無業務促成" : "尚未裁定"}</dd>
        <dt>獎金受領人</dt><dd>{commission.recipient_ids.map(short).join("、") || "尚無"}</dd>
        <dt>歸因狀態</dt><dd>{conversion ? `${conversionStates[conversion.state]}・第 ${conversion.version} 版` : "尚未提出"}</dd>
        <dt>歸因比例</dt><dd>單一促成人 100%。拆分政策待核定</dd>
      </dl>
      {data.claims.length > 0 && <><h5>各方主張</h5><ol>{data.claims.map((row) => <li key={row.claimed_at}>
        申請者 {short(row.salesperson_id)}・{time(row.claimed_at)}・{label(row.reason_code)}
        ・引用 {row.activity_ids.map((key) => {
          const activity = data.activities.find((item) => item.id === key);
          return activity ? `${activityTypes[activity.activity_type]}（${time(activity.occurred_at)}）` : short(key);
        }).join("、")}</li>)}</ol></>}
    </section>

    {claimable && (supplement || ready.length > 0) && <form className="m10-panel" aria-label={supplement ? "補證" : "提交歸因"} onSubmit={claim}>
      <h4>{supplement ? "補既有證據" : "提交歸因"}</h4>
      <fieldset><legend>正式交易</legend>{(supplement && chosen ? [chosen] : ready).map((row) => <label key={row.contract_id}><span>
        <input type="radio" name="contract" value={row.contract_id} checked={chosen?.contract_id === row.contract_id}
          onChange={() => setContract(row.contract_id)} /> <TransactionFacts row={row} /></span></label>)}</fieldset>
      <fieldset><legend>事前活動</legend>
        {data.activities.length === 0 && <p>沒有成交前的活動紀錄，不能主張促成。</p>}
        {data.activities.map((row) => {
          const usable = supplement ? !onClaim.has(row.id) : row.qualifies_for_attribution;
          return <label key={row.id}><span><input type="checkbox" disabled={!usable} checked={cited.includes(row.id)}
            onChange={(event) => setCited(event.target.checked ? [...cited, row.id] : cited.filter((key) => key !== row.id))} />
            {" "}{activityTypes[row.activity_type]}・{time(row.occurred_at)}
            {row.attribution_review_reason && `・${label(row.attribution_review_reason)}`}{onClaim.has(row.id) && "・已引用"}</span></label>;
        })}</fieldset>
      <label>促成經過 <select name="reason">{REASONS.map((value) => <option key={value} value={value}>{label(value)}</option>)}</select></label>
      {issue && <p role="alert">{issue}</p>}
      <button type="submit" disabled={busy}>{supplement ? "送出補證" : "提交歸因"}</button>
    </form>}

    {conversion && !decided && !reviewing && <StatePanel kind="denied" reference={short(conversion.id)}
      title={data.review_block === "maker_checker_violation" ? "裁定權限不足：不能裁定自己的申請" : "裁定權限不足：轉交無利益衝突的業務主管"} />}
    {conversion && reviewing && <>
      <form className="m10-panel" aria-label="裁定歸屬" onSubmit={decide}>
        <h4>裁定歸屬</h4>
        <label>裁定 <select name="decision"><option value="approve">確認歸屬</option>
          {conversion.state !== "disputed" && <option value="dispute">列為爭議</option>}<option value="reject">駁回</option></select></label>
        <label>促成人 <select name="person" defaultValue=""><option value="">請選擇</option>
          {[...new Set(data.claims.map((row) => row.salesperson_id))].map((person) => <option key={person} value={person}>申請者 {short(person)}</option>)}
          <option value="none">客戶自助，不計業務獎金</option></select></label>
        <label>因果證據 <select name="evidence" required>{activities.map((row) => <option key={row.id} value={row.evidence_asset_id}>
          {activityTypes[row.activity_type]}・{time(row.occurred_at)}{row.attribution_review_reason && `・${label(row.attribution_review_reason)}`}</option>)}</select></label>
        <label>理由 <select name="reason">{[...REASONS, "evidence_insufficient"].map((value) => <option key={value} value={value}>{label(value)}</option>)}</select></label>
        {issue && <p role="alert">{issue}</p>}
        <button type="submit" disabled={busy}>送出裁定</button>
      </form>
      {!waiting && <form className="m10-panel" aria-label="退回補證" onSubmit={(event) => {
        event.preventDefault();
        const missing = String(new FormData(event.currentTarget).get("missing")).split("\n").map((row) => row.trim()).filter(Boolean);
        if (!missing.length) return setIssue("請指明需補哪一份原始依據。");
        void send(`/crm/conversions/${conversion.id}/evidence-requests`, conversion.version, { missing }, "退回補證", "已退回補證，原申請保留。");
      }}>
        <h4>退回補證</h4>
        <label>缺少的原始依據（每行一項） <textarea name="missing" maxLength={2000} required /></label>
        <button type="submit" disabled={busy}>退回補證</button>
      </form>}
    </>}

    {data.activities.filter((row) => row.promise_review).map((row) => <PromiseReview key={row.id} activity={row} opportunity={opportunity}
      actorId={actorId} roles={roles} fetcher={fetcher} onChanged={() => { reload(); onChanged(); }} />)}

    <section className="m10-panel" aria-label="獎金連結">
      <h4>獎金政策與進度</h4>
      <p role="status">計獎政策未核定（TBD）。可查看原收入與歸因，也可試算差異，不能核准付款。</p>
      <p>進度：{commissionStages[commission.state]}。試算、核准、發放與沖回分開記錄。</p>
      {roles.some((role) => COMMISSION_ROLES.includes(role)) ? <a href="#/commissions">查看獎金明細</a> : <p>獎金明細由財會與受領人查閱。</p>}
    </section>
  </section>;
}

function chosenAmount(data: ConversionContext, conversion: Conversion) {
  const row = data.transactions.find((item) => item.contract_id === conversion.contract_id);
  return row?.amount ? money(row.amount) : "未提供";
}
