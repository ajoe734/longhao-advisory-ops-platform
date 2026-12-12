import { useRef, useState } from "react";
import { commandKey, SOURCE_NAMES, sourceRequest, type CaseCommand, type SourceCase } from "./sourceApi";
import { label, time } from "./sourceLabels";
import { SourceError } from "./SourceWorkbench";

export function SourceCasePanel({ entry, fetcher, reload }: { entry: SourceCase; fetcher: typeof fetch; reload: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [pendingClose, setPendingClose] = useState<string | null>(null);
  const pending = useRef<{ request: string; key: string } | null>(null);
  const can = (action: string) => entry.allowed_actions.includes(action);
  const price = Number(entry.offer.amount).toLocaleString("zh-TW", { style: "currency", currency: entry.offer.currency });
  async function submit(body: CaseCommand) {
    setBusy(true);
    setError(null);
    const key = commandKey("crm-source-case", pending, body);
    try {
      await sourceRequest<SourceCase>(fetcher, `/crm/opportunities/${entry.opportunity.id}/source-case`, undefined,
        { version: entry.opportunity.version, body, key });
      pending.current = null;
      setPendingClose(null);
      reload();
    } catch (failure) { setError(failure); }
    finally { setBusy(false); }
  }

  return <section className="m10-panel m10-stack" aria-label="來源商機與方案推薦">
    <a href="#/crm/worklists">返回業務機會中心</a>
    <h3>{entry.source} {SOURCE_NAMES[entry.source]}・v{entry.rule_number}</h3>
    <dl className="m10-source-facts">
      <dt>入選條件</dt><dd>{label(entry.condition)}・{entry.segment}</dd>
      <dt>聯絡同意</dt><dd>{label(entry.consent_purpose)}・{entry.consent_evidence_id ?? "缺少證據"}　
        {entry.outreach_exclusion && label(entry.outreach_exclusion)}</dd>
      <dt>指派時間／成熟時間</dt><dd>{time(entry.assigned_at)}／{time(entry.mature_at)}</dd>
      <dt>機會承辦</dt><dd>{entry.opportunity.owner_id ?? "未分派"}</dd>
      <dt>維護人</dt><dd>{entry.maintenance_owner_id ?? "未指派"}（分派時）／{entry.current_maintenance_owner_id ?? "未指派"}（目前）</dd>
      <dt>實際促成人</dt><dd>{entry.facilitator_id ?? "尚無已核決歸因"}</dd>
      <dt>獎金受領人</dt><dd>{entry.commission_recipient_id ?? "尚無銷售獎金紀錄"}</dd>
      <dt>原服務</dt><dd>{entry.current_service ?? "無"} {entry.original_service_active === null ? "" : entry.original_service_active ? "・有效" : "・目前無有效權益"}</dd>
      {entry.current_contract_id && <><dt>原契約／權益</dt><dd>
        <a href={`#/contracts/${entry.current_contract_id}`}>{entry.current_contract_id}</a>／{entry.current_entitlement_id ?? "—"}</dd></>}
      {entry.conversion && <><dt>申辦查核</dt><dd>
        公司承接 {entry.conversion_progress.accepted ? "已確認" : "待確認"}／
        收款 {entry.conversion_progress.paid ? "已確認" : "待確認"}／
        權益開通 {entry.conversion_progress.active ? "已確認" : "待確認"}</dd></>}
      <dt>結果</dt><dd>{entry.opportunity.state === "converted" ? "成交" : label(entry.failure_reason ?? entry.outcome)}
        {entry.next_step ? `・下一步：${entry.next_step}` : ""}</dd>
    </dl>
    <div>
      <h4>固定方案推薦</h4>
      <p>{entry.offer.title}・{entry.offer.version}・{price}／{label(entry.offer.billing_interval)}・{entry.offer.terms}</p>
      {entry.recommended_at && <p role="status">已記錄推薦・{time(entry.recommended_at)}。由客戶在申辦流程確認方案。</p>}
      {can("recommend") && <button type="button" disabled={busy} onClick={() => void submit({ action: "recommend" })}>
        記錄此固定方案推薦
      </button>}
    </div>
    {entry.failure_reason && <p role="status">本次商機已結束{entry.current_contract_id && "，原契約與原權益由契約服務繼續管理"}。</p>}
    {error !== null && <SourceError error={error} reload={reload} />}
    {can("record_outcome") && <form className="m10-source-form" onSubmit={(event) => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      void submit({ action: "record_outcome", outcome: String(fields.get("outcome")), next_step: String(fields.get("next_step")) });
    }}>
      <label>聯絡結果 <select required name="outcome">
        {["contacted", "unreachable", "interested", "deferred", "applying"].map((value) =>
          <option key={value} value={value}>{label(value)}</option>)}
      </select></label>
      <label>下一步 <input required name="next_step" maxLength={500} defaultValue={entry.next_step ?? ""} /></label>
      <button type="submit" disabled={busy}>記錄結果</button>
    </form>}
    {can("close_failed") && <form className="m10-source-form" onSubmit={(event) => {
      event.preventDefault();
      setPendingClose(String(new FormData(event.currentTarget).get("reason")));
    }}>
      <label>結束原因 <select required name="reason">
        {["declined", "unsuitable", "application_failed"].map((value) => <option key={value} value={value}>{label(value)}</option>)}
      </select></label>
      <button type="submit" disabled={busy}>檢查結束商機</button>
    </form>}
    {pendingClose && <section aria-label="確認結束商機">
      <p>確認以「{label(pendingClose)}」結束此商機。原契約與權益維持各自流程。</p>
      <button type="button" disabled={busy} onClick={() => void submit({ action: "close_failed", outcome: pendingClose })}>確認結束</button>
      <button type="button" disabled={busy} onClick={() => setPendingClose(null)}>取消</button>
    </section>}
    {entry.activities.length > 0 && <details><summary>業務活動與歸因證據</summary>
      <ul>{entry.activities.map((activity) => <li key={activity.id}>
        {time(activity.occurred_at)}・{activity.activity_type}・{activity.id}
        {activity.qualifies_for_attribution ? "・可提出歸因" : "・未達歸因條件"}</li>)}</ul>
    </details>}
  </section>;
}
