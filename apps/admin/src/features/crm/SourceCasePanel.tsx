import { useEffect, useId, useState, type FormEvent } from "react";
import { useDraft } from "../../shell/drafts";
import { StatePanel } from "../../shell/states";
import { SOURCE_NAMES, sourceRequest, useSourceCommand, type CaseCommand, type SourceCase } from "./sourceApi";
import { activityTypes, fromTaipei, label, opportunityStates, serviceName, short, time } from "./sourceLabels";
import { FactList, PriorCase } from "./ScreeningDrawer";
import { CommandStatus, SourceError } from "./SourceStatus";

const CONTACTS = ["contacted", "unreachable", "interested", "deferred", "applying", "waitlisted"];
const FAILURES = ["declined", "unsuitable", "no_new_service_need", "withdrawn", "application_failed"];
const EMPTY = { outcome: "", contacted_at: "", channel: "", need_summary: "", next_step: "", next_step_due_at: "" };
type Draft = typeof EMPTY;

/** One headline for where this case stands and what may happen next. */
function CaseState({ entry }: { entry: SourceCase }) {
  const { opportunity, outreach_exclusion: blocked } = entry;
  const complaint = entry.service_cases.filter((row) => row.category === "complaint");
  if (opportunity.state === "converted") return <p role="status" className="m10-notice">成交已由契約與歸屬覆核確認。</p>;
  if (entry.failure_reason) {
    return <StatePanel kind="terminal" status={entry.failure_reason === "withdrawn" ? "已撤回" : "已終止"} effective={time(entry.withdrawn_at ?? opportunity.updated_at)}
      impact={`本次目標因「${label(entry.failure_reason)}」結束${entry.current_contract_id ? "。原服務與原契約不受影響" : ""}`} />;
  }
  if (blocked === "service_restricted" || blocked === "need_reconfirmation_required") {
    return <section className="m10-notice" role="alert"><h4>{label(blocked)}</h4>
      <ul>{complaint.map((row) => <li key={row.id}><a href={`#/support/${row.id}`}>服務案 {short(row.id)}</a>
        ・{row.open ? "處理中" : `已結案 ${row.resolved_at ? time(row.resolved_at) : ""}`}</li>)}</ul>
      <p>{blocked === "service_restricted" ? "先交客服完成原服務，不以此問題推銷加價方案。" : "請聯絡客戶，確認仍有新增需求後再繼續。"}</p></section>;
  }
  if (blocked) {
    return <section className="m10-notice" role="alert"><h4>{label(blocked)}</h4>
      <p>聯絡與報價已停止{entry.restricted_since && `，開始時間 ${time(entry.restricted_since)}`}。原案與歷史保留。
        {blocked === "payment_result_unknown" && "財會查明原付款前，不可再次收款，也不能視為失敗。"}
        {blocked === "payment_obstacle" && "請財會核對原付款，客服引導客戶自行更新付款資料。重扣與寬限政策待核定，不延長權益。"}
        {blocked === "non_renewal_registered" && "契約營運依原通知處理，客服繼續到期前的服務。"}
        {blocked === "contract_dates_conflict" && "請契約營運依正式契約更正到期日。"}</p></section>;
  }
  if (entry.next_step_due_at) {
    return <section className="m10-notice" role="status"><h4>等客戶回覆</h4>
      <p>約定時間 {time(entry.next_step_due_at)}・{entry.next_step}。到時回到本案，不另建機會。</p></section>;
  }
  if (!entry.contacts.length) {
    return <section className="m10-notice" role="status"><h4>待聯絡</h4>
      <p>這次要確認：{entry.demand?.summary ?? label(entry.condition)}。開啟本頁不算已聯絡。</p></section>;
  }
  return null;
}

const compared: [string, (entry: SourceCase) => string][] = [
  ["承辦", (entry) => short(entry.opportunity.owner_id)], ["狀態", (entry) => opportunityStates[entry.opportunity.state]],
  ["聯絡結果", (entry) => label(entry.outcome)], ["下一步", (entry) => entry.next_step ?? "—"],
  ["已確認需求", (entry) => entry.need_summary ?? (entry.need_confirmed ? "已確認" : "未確認")],
  ["聯絡限制", (entry) => entry.outreach_exclusion ? label(entry.outreach_exclusion) : "無"], ["來源事件", (entry) => String(entry.sources.length)],
];

export function SourceCasePanel({ entry, fetcher, replace, mayOpen }: {
  entry: SourceCase; fetcher: typeof fetch; replace: (entry: SourceCase) => void; mayOpen: (owner: string | null) => boolean;
}) {
  const { opportunity } = entry;
  const path = `/crm/opportunities/${opportunity.id}/source-case`;
  const command = useSourceCommand<SourceCase>(fetcher, path);
  const [stored, setStored] = useDraft(`crm-contact:${opportunity.id}`);
  const draft: Draft = stored ? { ...EMPTY, ...JSON.parse(stored) } : EMPTY;
  const change = (next: Partial<Draft>) => setStored(JSON.stringify({ ...draft, ...next }));
  const [issues, setIssues] = useState<{ id: string; message: string }[]>([]);
  const [closing, setClosing] = useState<CaseCommand | null>(null);
  const [latest, setLatest] = useState<SourceCase | null>(null);
  const [latestError, setLatestError] = useState<unknown>(null);
  const [failure, setFailure] = useState("");
  const base = useId();
  const id = (name: string) => `${base}-${name}`;
  const can = (action: string) => entry.allowed_actions.includes(action);
  const price = Number(entry.offer.amount).toLocaleString("zh-TW", { style: "currency", currency: entry.offer.currency });
  const conflict = command.error?.problem.status === 412;

  async function settle(response: SourceCase | null) {
    if (!response) return false;
    setLatest(null);
    replace(response);
    return true;
  }
  async function submit(body: CaseCommand, title: string) {
    const done = await settle(await command.run(path, opportunity.version, body, title));
    if (done && body.action === "record_outcome") setStored("");
    if (done) setClosing(null);
  }
  async function query() {
    const sent = command.unknown?.body;
    const done = await settle(await command.query());
    // Only the contact form's own command empties that form.
    if (done && sent && "action" in sent && sent.action === "record_outcome") setStored("");
  }
  async function compare() {
    setLatestError(null);
    try { setLatest(await sourceRequest<SourceCase>(fetcher, path)); } catch (error) { setLatestError(error); }
  }
  // Read the current version once the server refuses the old one. Nothing is sent again.
  useEffect(() => { if (conflict) void compare(); }, [conflict]);

  function record(event: FormEvent) {
    event.preventDefault();
    const reached = draft.outcome === "contacted" || draft.outcome === "interested";
    const found = [
      !draft.outcome && { id: id("outcome"), message: "請選擇聯絡結果" },
      (reached || draft.channel) && !draft.contacted_at && { id: id("contacted_at"), message: "請填實際聯絡時間" },
      draft.contacted_at && Date.parse(fromTaipei(draft.contacted_at)) > Date.now() && { id: id("contacted_at"), message: "聯絡時間不可晚於現在" },
      (reached || draft.contacted_at) && !draft.channel && { id: id("channel"), message: "請選擇聯絡通路" },
      draft.outcome === "interested" && !draft.need_summary.trim() && { id: id("need_summary"), message: "請記下客戶實際表達的需求" },
      !draft.next_step.trim() && { id: id("next_step"), message: "請填寫下一步" },
      draft.outcome === "deferred" && !draft.next_step_due_at && { id: id("next_step_due_at"), message: "暫緩須有約定的再接洽時間" },
      draft.next_step_due_at && Date.parse(fromTaipei(draft.next_step_due_at)) <= Date.now() && { id: id("next_step_due_at"), message: "再接洽時間須晚於現在" },
    ].filter((row) => typeof row === "object");
    setIssues(found);
    if (found.length) return;
    void submit({
      action: "record_outcome", outcome: draft.outcome, next_step: draft.next_step.trim(), need_summary: draft.need_summary.trim() || null,
      contacted_at: draft.contacted_at ? fromTaipei(draft.contacted_at) : null, channel: draft.channel || null,
      next_step_due_at: draft.next_step_due_at ? fromTaipei(draft.next_step_due_at) : null,
    }, "儲存聯絡結果");
  }
  const field = (name: keyof Draft) => ({
    id: id(name), value: draft[name], "aria-invalid": issues.some((row) => row.id === id(name)),
    "aria-describedby": issues.some((row) => row.id === id(name)) ? `${id(name)}-error` : undefined,
    onChange: (event: { target: { value: string } }) => change({ [name]: event.target.value }),
  });
  const hint = (name: string) => issues.filter((row) => row.id === id(name)).map((row) =>
    <small key={row.message} id={`${row.id}-error`} className="m10-refused">{row.message}</small>);

  const correction = entry.correction;
  const asked = correction?.state === "pending";

  return <section className="m10-stack" aria-label="機會詳情與聯絡結果">
    <a href="#/crm/worklists">返回業務機會中心</a>
    <h3>{entry.source} {SOURCE_NAMES[entry.source]}・規則 v{entry.rule_number}</h3>
    <CaseState entry={entry} />
    <CommandStatus command={command} version={opportunity.version} onQuery={() => void query()}
      onReload={latest ? () => { replace(latest); setLatest(null); command.clear(); } : undefined}
      differences={latest ? <table><caption>你的草稿仍保留，尚未送出</caption>
        <thead><tr><th scope="col">欄位</th><th scope="col">你開啟時</th><th scope="col">目前</th></tr></thead>
        <tbody>{compared.map(([name, read]) => <tr key={name}><th scope="row">{name}</th><td>{read(entry)}</td>
          <td>{read(latest)}{read(entry) !== read(latest) && "（已變更）"}</td></tr>)}</tbody></table>
        : <p>正在讀取目前版本。你的草稿仍保留，尚未送出。</p>} />
    {latestError !== null && <SourceError error={latestError} reload={() => void compare()} />}
    {failure && <p role="alert">{failure}</p>}
    <div className="m10-case-layout">
      <aside className="m10-panel" aria-label="同客戶現況">
        <h4>同客戶現況</h4>
        <dl className="m10-source-facts">
          <dt>現行契約</dt><dd>{entry.current_contract_id ? <a href={`#/contracts/${entry.current_contract_id}`}>{short(entry.current_contract_id)}</a> : "沒有"}
            {entry.current_service && `・${serviceName(entry.current_service)}`}
            {entry.original_service_active !== null && (entry.original_service_active ? "・有效" : "・目前無有效權益")}</dd>
          <dt>未結客服</dt><dd>{entry.service_cases.filter((row) => row.open).map((row) =>
            <a key={row.id} href={`#/support/${row.id}`}>{short(row.id)} </a>)}{entry.service_cases.every((row) => !row.open) && "沒有"}</dd>
          <dt>上次聯絡</dt><dd>{entry.contacts[0] ? `${label(entry.contacts[0].outcome)}・${time(entry.contacts[0].contacted_at ?? entry.contacts[0].recorded_at)}` : "尚未聯絡"}</dd>
          <dt>可聯絡依據</dt><dd>{label(entry.consent_purpose)}・{entry.consent_evidence_id ? short(entry.consent_evidence_id) : "沒有依據"}</dd>
          <dt>承辦／維護人</dt><dd>{short(opportunity.owner_id)}{entry.owner_available === false && "（已離職，待轉交）"}／{entry.current_maintenance_owner_id ? short(entry.current_maintenance_owner_id) : "未指派"}</dd>
          {entry.original_owner_id && entry.original_owner_id !== opportunity.owner_id && <><dt>原指派承辦</dt><dd>{short(entry.original_owner_id)}，績效仍計原批次</dd></>}
          {entry.contact_attempts !== undefined && <><dt>未接通次數</dt><dd>{entry.contact_attempts} 次・上限與冷卻期{entry.attempt_limit ? ` ${entry.attempt_limit} 次／${entry.attempt_cooldown_days} 天` : "待核定（TBD）"}</dd></>}
          <dt>分派／成熟</dt><dd>{time(entry.assigned_at)}／{time(entry.mature_at)}</dd>
        </dl>
      </aside>
      <div className="m10-stack">
        <section className="m10-panel" aria-label="入選依據">
          <h4>入選依據</h4>
          <dl className="m10-source-facts">
            {entry.prior_opportunity && <><dt>原案</dt><dd><PriorCase prior={entry.prior_opportunity} mayOpen={mayOpen(entry.prior_opportunity.owner_id)} /></dd></>}
            <dt>原始提問</dt><dd>{entry.demand ? `${entry.demand.summary}（${time(entry.demand.recorded_at)}）` : label(entry.condition)}</dd>
            <dt>已確認需求</dt><dd>{entry.need_summary ?? (entry.need_confirmed ? "客戶已提出要求" : "尚未確認")}{entry.need_confirmed_at && `・${time(entry.need_confirmed_at)}`}</dd>
            {entry.source !== "S05" && <><dt>需求與服務差距</dt><dd>{entry.existing_entitlement_id ? "原方案已包含，先依原案履約" : `原方案未包含${entry.offer.title}`}</dd></>}
            <FactList facts={entry} />
            <dt>成交與歸屬</dt><dd>{entry.conversion ? `申辦查核：公司承接${entry.conversion_progress.accepted ? "已" : "待"}確認、收款${entry.conversion_progress.paid ? "已" : "待"}確認、權益${entry.conversion_progress.active ? "已" : "待"}確認` : "尚未成交"}
              {entry.facilitator_id && `・促成人 ${short(entry.facilitator_id)}`}{entry.commission_recipient_id && `・獎金受領人 ${short(entry.commission_recipient_id)}`}</dd>
          </dl>
          <h5>來源事件 {entry.sources.length} 筆</h5>
          <ul>{entry.sources.map((row) => <li key={row.signal_id}>{row.source}・{row.campaign}・{label(row.condition)}・{time(row.occurred_at)}{row.original && "（原始來源）"}</li>)}</ul>
          {entry.date_corrections.length > 0 && <><h5>到期日更正</h5><ul>{entry.date_corrections.map((row) =>
            <li key={row.signal_id}>{time(row.before)} 改為 {time(row.after)}・{label(row.reason)}・{time(row.recorded_at)}</li>)}</ul></>}
          {entry.reclassified && <p role="status">分類更正：{label(entry.reclassified.classification)}・{entry.reclassified.reason}・更正人 {short(entry.reclassified.actor_id)}
            {entry.reclassified.service_case_id && <>・<a href={`#/support/${entry.reclassified.service_case_id}`}>服務案 {short(entry.reclassified.service_case_id)}</a></>}</p>}
        </section>
        {(entry.open_work?.length ?? 0) > 0 && <section className="m10-panel" aria-label="未完事項">
          <h4>未完事項</h4>
          <ul>{entry.open_work!.map((row) => <li key={row.id}>{label(row.next_action)}・約定時間 {time(row.due_at)}・承辦 {short(row.owner_id)}</li>)}</ul></section>}
        {entry.owner_available === false && <section className="m10-notice" role="alert"><h4>轉交中</h4>
          <p>原承辦 {short(opportunity.owner_id)} 已離職，權限已停止。接手人接續原案與未完事項，不另建機會。</p></section>}
        {can("transfer") && <form className="m10-panel" aria-label="申請轉交" onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          setClosing({ action: "transfer", owner_id: String(form.get("owner")), reason: String(form.get("reason")).trim() });
        }}>
          <h4>轉交承辦</h4>
          <label>接手人 <select required name="owner" defaultValue=""><option value="" disabled>請選擇</option>
            {(entry.transferees ?? []).map((value) => <option key={value} value={value}>業務 {short(value)}</option>)}</select></label>
          <label>轉交原因與交接摘要 <textarea required maxLength={500} name="reason" /></label>
          <button type="submit" disabled={command.busy || conflict}>檢查轉交</button>
        </form>}
        {correction && <section className={asked ? "m10-notice" : "m10-panel"} role="status" aria-label="分母更正申請">
          <h4>分母更正申請・{label(correction.state)}</h4>
          <p>{label(correction.classification)}・{correction.reason}・申請 {short(correction.requested_by)}・{time(correction.requested_at)}</p>
          {correction.reviewed_by && <p>覆核 {short(correction.reviewed_by)}・{time(correction.reviewed_at!)}・{correction.review_reason}</p>}
          {asked && <p>覆核前原分母不變。須由申請人與承辦以外的主管覆核，未成交不是排除理由。</p>}</section>}
        {can("request_correction") && <form className="m10-panel" aria-label="申請分母更正" onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          void submit({ action: "request_correction", classification: String(form.get("classification")), reason: String(form.get("reason")).trim() }, "申請分母更正");
        }}>
          <h4>申請分母更正</h4>
          <label>更正類別 <select required name="classification">{["confirmed_duplicate", "service_request", "source_corrected"].map((value) =>
            <option key={value} value={value}>{label(value)}</option>)}</select></label>
          <label>申請依據 <input required pattern=".*\S.*" maxLength={500} name="reason" /></label>
          <button type="submit" disabled={command.busy || conflict}>送出更正申請</button>
        </form>}
        {can("reject_correction") && <form className="m10-panel" aria-label="駁回更正申請" onSubmit={(event) => {
          event.preventDefault();
          void submit({ action: "reject_correction", reason: String(new FormData(event.currentTarget).get("reason")).trim() }, "駁回更正申請");
        }}>
          <h4>駁回更正申請</h4>
          <label>駁回原因 <input required pattern=".*\S.*" maxLength={500} name="reason" /></label>
          <button type="submit" disabled={command.busy || conflict}>駁回申請</button>
        </form>}
        {can("record_outcome") && <section className="m10-panel" aria-label="聯絡結果">
          <h4>聯絡結果</h4>
          {issues.length > 0 && <StatePanel kind="invalid" issues={[issues[0]!, ...issues.slice(1)]} />}
          <form className="m10-contact-form" noValidate onSubmit={record}>
            <label>聯絡結果 <select {...field("outcome")}><option value="">請選擇</option>
              {CONTACTS.map((value) => <option key={value} value={value}>{label(value)}</option>)}</select>{hint("outcome")}</label>
            <label>聯絡時間（台北） <input type="datetime-local" {...field("contacted_at")} />{hint("contacted_at")}</label>
            <label>通路 <select {...field("channel")}><option value="">未聯絡上</option>
              {["phone", "message", "email", "meeting"].map((value) => <option key={value} value={value}>{label(value)}</option>)}</select>{hint("channel")}</label>
            <label>主要需求（客戶實際表達，勿寫內部推估） <textarea maxLength={500} {...field("need_summary")} />{hint("need_summary")}</label>
            <label>下一步 <input maxLength={500} {...field("next_step")} />{hint("next_step")}</label>
            <label>約定再接洽時間（台北） <input type="datetime-local" {...field("next_step_due_at")} />{hint("next_step_due_at")}</label>
            <button type="submit" disabled={command.busy || conflict}>儲存聯絡結果</button>
          </form>
        </section>}
        {(can("record_outcome") || can("close_failed")) && <section className="m10-panel" aria-label="評估與報價">
          <h4>評估與報價</h4>
          <p>{entry.offer.title}・{entry.offer.version}・{price}／{label(entry.offer.billing_interval)}・{entry.offer.terms}</p>
          <button type="button" disabled={command.busy || conflict || !can("request_assessment")}
            onClick={() => void submit({ action: "request_assessment" }, "送需求評估")}>送需求評估</button>
          <button type="button" disabled={command.busy || conflict || !can("recommend")}
            onClick={() => void submit({ action: "recommend" }, "提出固定報價")}>提出固定報價</button>
          {entry.assessment_requested_at && <p role="status">已送需求評估・{time(entry.assessment_requested_at)}</p>}
          {entry.recommended_at ? <p role="status">已提出固定報價・{time(entry.recommended_at)}。由客戶在申辦流程確認。</p>
            : entry.offer_blockers.length > 0 && <p>提出報價前須排除：{entry.offer_blockers.map(label).join("、")}</p>}
        </section>}
        {can("close_failed") && <form className="m10-panel" aria-label="結束本次機會" onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          const outcome = String(form.get("reason"));
          const at = String(form.get("withdrawn_at") ?? "");
          if (outcome === "withdrawn" && (!at || Date.parse(fromTaipei(at)) > Date.now())) return setFailure("請填客戶撤回的時間，且不可晚於現在。");
          setFailure("");
          setClosing({ action: "close_failed", outcome, withdrawn_at: outcome === "withdrawn" ? fromTaipei(at) : null });
        }}>
          <h4>結束本次機會</h4>
          <label>結束原因 <select required name="reason" defaultValue=""><option value="" disabled>請選擇</option>
            {FAILURES.map((value) => <option key={value} value={value}>{label(value)}</option>)}</select></label>
          <label>客戶撤回時間（台北，僅撤回時填寫） <input type="datetime-local" name="withdrawn_at" /></label>
          <button type="submit" disabled={command.busy || conflict}>檢查結束機會</button>
        </form>}
        {can("reclassify") && <form className="m10-panel" aria-label="更正分類" onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          setClosing({ action: "reclassify", classification: String(form.get("classification")), reason: String(form.get("reason")).trim() });
        }}>
          <h4>更正分類</h4>
          <p>更正後原來源保留，並排除於業務有效分母。</p>
          <label>正確分類 <select required name="classification">{(asked ? [correction!.classification] : ["service_request", "source_corrected", "confirmed_duplicate"]).map((value) =>
            <option key={value} value={value}>{label(value)}</option>)}</select></label>
          <label>更正原因 <input required pattern=".*\S.*" maxLength={500} name="reason" /></label>
          <button type="submit" disabled={command.busy || conflict}>檢查更正分類</button>
        </form>}
        {closing?.action === "transfer" && <section className="m10-notice" aria-label="確認轉交">
          <p>由 {short(opportunity.owner_id)} 轉交 {short(closing.owner_id)}，第 {opportunity.version} 版。一併移交 {entry.open_work?.length ?? 0} 件未完事項。原指派日、分母與聯絡紀錄不變。</p>
          <button type="button" disabled={command.busy || conflict} onClick={() => void submit(closing, "轉交承辦")}>核准轉交</button>
          <button type="button" disabled={command.busy} onClick={() => setClosing(null)}>取消</button>
        </section>}
        {(entry.transfers?.length ?? 0) > 0 && <section className="m10-panel" aria-label="轉交紀錄"><h4>轉交紀錄</h4>
          <ol>{entry.transfers!.map((row) => <li key={row.at}>{short(row.from)} 轉交 {short(row.to)}・{row.reason}・核准 {short(row.actor_id)}・{time(row.at)}</li>)}</ol></section>}
        {closing && (closing.action === "close_failed" || closing.action === "reclassify") && <section className="m10-notice" aria-label="確認結束機會">
          <p>以「{label(closing.action === "close_failed" ? closing.outcome : closing.classification)}」結束本次機會並停止相關待辦。原契約與原服務不變。</p>
          <button type="button" disabled={command.busy || conflict} onClick={() => void submit(closing, "結束本次機會")}>確認結束本次機會</button>
          <button type="button" disabled={command.busy} onClick={() => setClosing(null)}>取消</button>
        </section>}
        {entry.contacts.length > 0 && <section className="m10-panel"><h4>聯絡紀錄</h4>
          <ol>{entry.contacts.map((row) => <li key={row.recorded_at}>{label(row.outcome)}・{row.contacted_at ? `${time(row.contacted_at)}・${label(row.channel ?? "")}` : `記錄於 ${time(row.recorded_at)}`}
            {row.need_summary && `・需求：${row.need_summary}`}・下一步：{row.next_step}</li>)}</ol></section>}
        {entry.activities.length > 0 && <details><summary>業務活動與歸因證據</summary>
          <ul>{entry.activities.map((activity) => <li key={activity.id}>
            {time(activity.occurred_at)}・{activityTypes[activity.activity_type]}・{activity.id}
            {activity.qualifies_for_attribution ? "・可提出歸因" : "・未達歸因條件"}</li>)}</ul>
        </details>}
      </div>
    </div>
  </section>;
}
