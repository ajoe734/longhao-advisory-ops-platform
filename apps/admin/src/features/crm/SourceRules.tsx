import { useId, useState, type FormEvent } from "react";
import { StatePanel } from "../../shell/states";
import type { Finding, Rule, RuleCommand, RuleSettings, Source, SourceView } from "./sourceApi";
import { checkLabels, EXCLUSIONS, fromTaipei, label, ruleState, short, SOURCE_CHECKS, time } from "./sourceLabels";

type Send = (rule: Rule | undefined, body: RuleCommand, title: string) => Promise<boolean>;
const PARAMETERS = ["maturity_days", "minimum_sample", "minimum_signals", "observation_window_days", "contact_cooldown_days", "renewal_window_days"] as const;
type Parameter = typeof PARAMETERS[number];
const FILTERS = { all: "全部", draft: "草案", submitted: "待核定", approved: "生效", retired: "停用" } as const;
type RuleFilter = keyof typeof FILTERS;

const value = (settings: RuleSettings, name: Parameter) => settings[name] ?? null;
const parametersOf = (source: Source) => PARAMETERS.filter((name) => name !== "renewal_window_days" || source === "S05");
const local = (iso: string) => new Date(Date.parse(iso) + 8 * 3_600_000).toISOString().slice(0, 16);

function filterOf(rule: Rule, config: SourceView): RuleFilter {
  if (rule.status === "submitted") return "submitted";
  if (rule.status !== "approved") return "draft";
  return ruleState(rule, config.active_rule, config.as_of) === "已停用" ? "retired" : "approved";
}

function DraftForm({ source, config, base, editing, restore = false, busy, send, done }: {
  source: Source; config: SourceView; base?: Rule; editing: boolean; restore?: boolean; busy: boolean; send: Send; done: () => void;
}) {
  const latest = config.rules.at(-1);
  const required = config.rules[0]?.data_fields ?? [];
  const errorId = useId();
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const number = (name: string) => form.get(name) ? Number(form.get(name)) : null;
    const effective = fromTaipei(String(form.get("effective_from")));
    if (Date.parse(effective) <= Date.now()) return setError("生效時間須晚於現在。");
    setError("");
    const settings: RuleSettings = {
      maturity_days: number("maturity_days")!, minimum_sample: number("minimum_sample")!, minimum_signals: Number(form.get("minimum_signals")),
      observation_window_days: number("observation_window_days"), contact_cooldown_days: number("contact_cooldown_days"),
      ...(source === "S05" ? { renewal_window_days: number("renewal_window_days") } : {}),
    };
    if (await send(latest, {
      action: editing ? "revise" : "draft", number: editing ? base!.number : (latest?.number ?? 0) + 1,
      settings, effective_from: effective, data_fields: form.getAll("data_fields").map(String),
      hypothesis: String(form.get("hypothesis")).trim(),
    }, editing ? "修改規則草稿" : "建立規則草稿")) done();
  }
  const optional = (name: Parameter) => name === "observation_window_days" || name === "contact_cooldown_days";
  return <form onSubmit={(event) => void submit(event)} className="m10-source-form">
    <label>生效時間（台北）<input required name="effective_from" type="datetime-local" step="60" aria-describedby={error ? errorId : undefined}
      aria-invalid={Boolean(error)} defaultValue={editing && base ? local(base.effective_from) : undefined} /></label>
    {parametersOf(source).map((name) => <label key={name}>{label(name)}{optional(name) && "，未核定請留空"}
      <input name={name} type="number" required={!optional(name)} min={name === "minimum_signals" ? 0 : 1} max={name.endsWith("days") ? 3650 : 100000}
        defaultValue={base ? value(base.settings, name) ?? undefined : undefined} /></label>)}
    <label>改版假設與預期改進指標 <textarea name="hypothesis" required maxLength={500}
      defaultValue={restore ? `回復 v${base!.number} 的核定條件` : editing ? base?.hypothesis ?? "" : ""} /></label>
    <fieldset><legend>使用的資料欄位</legend>
      {config.data_uses.map((use) => <label key={use.field}><span>
        <input type="checkbox" name="data_fields" value={use.field} defaultChecked={(base?.data_fields ?? required).includes(use.field)} />
        {label(use.field)}{!use.approved && "（未核准此用途）"}</span></label>)}
    </fieldset>
    {error && <p id={errorId} role="alert">{error}</p>}
    <button type="submit" disabled={busy}>{editing ? "儲存修改" : "儲存草稿"}</button>
  </form>;
}

function SampleForm({ rule, busy, send }: { rule: Rule; busy: boolean; send: Send }) {
  const [rows, setRows] = useState<Record<string, { finding: Finding | ""; reason: string }>>({});
  const [note, setNote] = useState("");
  const [issue, setIssue] = useState("");
  const base = useId();
  const candidates = rule.simulation?.candidates ?? [];
  const sample = candidates.flatMap(({ signal_id }) => {
    const row = rows[signal_id];
    return row?.finding ? [{ signal_id, finding: row.finding, reason: row.reason.trim() || null }] : [];
  });
  function submit(event: FormEvent) {
    event.preventDefault();
    const unexplained = sample.find((row) => row.finding !== "valid" && !row.reason);
    if (!sample.length) return setIssue("至少核對一筆候選。");
    if (unexplained) return setIssue(`請說明客戶 ${short(candidates.find((row) => row.signal_id === unexplained.signal_id)!.customer_id)} 的誤判或缺漏原因。`);
    if (!note.trim()) return setIssue("請填寫抽樣說明。");
    setIssue("");
    void send(rule, { action: "submit", number: rule.number, note: note.trim(), sample }, "送規則覆核");
  }
  return <form onSubmit={submit} aria-label="抽樣與送覆核">
    <h5>人工抽樣</h5>
    <div className="m10-table-scroll"><table>
      <thead><tr><th scope="col">客戶</th><th scope="col">試算結果</th><th scope="col">人工判斷</th><th scope="col">原因</th></tr></thead>
      <tbody>{candidates.map((row) => {
        const current = rows[row.signal_id] ?? { finding: "" as const, reason: "" };
        const change = (next: Partial<typeof current>) => setRows({ ...rows, [row.signal_id]: { ...current, ...next } });
        return <tr key={row.signal_id}><td>{short(row.customer_id)}</td><td>{label(row.reason)}</td>
          <td><select aria-label={`客戶 ${short(row.customer_id)} 人工判斷`} value={current.finding}
            onChange={(event) => change({ finding: event.target.value as Finding | "" })}>
            <option value="">未抽樣</option><option value="valid">有效需求</option><option value="misjudged">誤判</option>
            <option value="data_missing">資料缺漏</option></select></td>
          <td><input aria-label={`客戶 ${short(row.customer_id)} 原因`} maxLength={500} value={current.reason}
            onChange={(event) => change({ reason: event.target.value })} /></td></tr>;
      })}</tbody>
    </table></div>
    <label htmlFor={`${base}-note`}>抽樣說明</label>
    <textarea id={`${base}-note`} maxLength={500} value={note} onChange={(event) => setNote(event.target.value)} />
    {issue && <p role="alert">{issue}</p>}
    <button type="submit" disabled={busy}>送規則覆核</button>
    <p>可接受的誤判比例待公司核定，目前任何一筆誤判都會退回修訂。</p>
  </form>;
}

function RuleDetail({ rule, config, source, actorId, busy, send }: {
  rule: Rule; config: SourceView; source: Source; actorId: string; busy: boolean; send: Send;
}) {
  const [editing, setEditing] = useState(false);
  const [reason, setReason] = useState("");
  const previous = config.rules.filter((row) => row.number < rule.number && row.status === "approved").at(-1);
  const supervisor = config.allowed_actions.includes("simulate");
  const maker = supervisor && rule.maker_id === actorId;
  const open = rule.status !== "approved" && rule.status !== "returned";
  const denied = config.data_uses.filter((use) => !use.approved && rule.data_fields.includes(use.field));
  const state = ruleState(rule, config.active_rule, config.as_of);
  const checks = SOURCE_CHECKS[source];
  const misjudged = rule.sample_review?.rows.filter((row) => row.finding === "misjudged") ?? [];
  const active = rule.number === config.active_rule;
  const act = (body: RuleCommand, title: string) => void send(rule, body, title);
  return <article aria-label={`規則 v${rule.number}`}>
    <h4>v{rule.number}・{state}</h4>
    {rule.stop && <section role="alert" className="m10-notice"><h5>已停止新派案</h5>
      <p>{rule.stop.reason}・{short(rule.stop.actor_id)}・{time(rule.stop.at)}。已派名單保留原版本，逐一處置。請以前一核定版本建立回復草稿，核定後供未來批次使用。</p></section>}
    {open && <p role="status" className="m10-notice">尚未生效，名單不會派給業務。</p>}
    {denied.length > 0 && <section role="alert" className="m10-notice"><h5>資料用途不符</h5>
      <ul>{denied.map((use) => <li key={use.field}>{label(use.field)}：{use.reason}</li>)}</ul>
      <p>移除欄位或完成資料治理後重新試算。</p></section>}
    {rule.status === "sample_failed" && <section role="alert" className="m10-notice"><h5>抽樣不合格</h5>
      <ul>{misjudged.map((row) => <li key={row.signal_id}>客戶 {short(row.customer_id)}：{row.reason}</li>)}</ul>
      <p>請規則負責人修訂草稿後重新試算。</p></section>}
    {rule.return_reason && <p role="status">退回原因：{rule.return_reason}</p>}
    <dl className="m10-source-facts">
      <dt>改版假設</dt><dd>{rule.hypothesis ?? "未記錄"}</dd>
      <dt>目的服務</dt><dd>{label(rule.condition)}</dd>
      <dt>資料用途</dt><dd>{label(rule.consent_purpose)}・{rule.data_fields.map(label).join("、")}</dd>
      <dt>必要條件</dt><dd>{checks.filter((code) => !EXCLUSIONS.has(code)).map((code) => checkLabels[code]).join("；") || "依 M02 年度回顧義務，交服務案處理"}</dd>
      <dt>排除條件</dt><dd>{checks.filter((code) => EXCLUSIONS.has(code)).map((code) => checkLabels[code]).join("；") || "—"}</dd>
      {parametersOf(source).map((name) => <div key={name} className="m10-parameter"><dt>{label(name)}</dt><dd>
        {value(rule.settings, name) ?? "待公司核定（TBD）"}
        {previous && value(previous.settings, name) !== value(rule.settings, name) && `　v${previous.number} 為 ${value(previous.settings, name) ?? "待核定"}`}</dd></div>)}
      <dt>評估與去重</dt><dd>以來源事件發生時已生效的版本評估，同一事件只計一次，改版不改舊批次</dd>
      <dt>生效時間</dt><dd>{time(rule.effective_from)}{rule.first_batch_at ? `・首個批次 ${time(rule.first_batch_at)}` : "・尚無批次"}</dd>
      <dt>提出／核定</dt><dd>{short(rule.maker_id)}／{rule.checker_id ? short(rule.checker_id) : "尚未核定"}</dd>
    </dl>
    {rule.simulation && <section aria-label="試算結果"><h5>試算結果・{time(rule.simulation.at)}・{rule.simulation.sample} 筆</h5>
      <p>僅供審閱，沒有分派，也沒有聯絡客戶。</p>
      <p>生效版本{rule.simulation.baseline_number ? ` v${rule.simulation.baseline_number}` : ""}：
        {rule.simulation.baseline.map((row) => `${label(row.reason)} ${row.count}`).join("、") || "無資料"}</p>
      <p>這個版本：{rule.simulation.draft.map((row) => `${label(row.reason)} ${row.count}`).join("、") || "無資料"}</p>
      {(rule.simulation.examples?.length ?? 0) > 0 && <details><summary>判斷改變的候選 {rule.simulation.examples!.length} 筆</summary>
        <ul>{rule.simulation.examples!.map((row) => <li key={row.signal_id}>事件 {short(row.signal_id)}：{label(row.before)} → {label(row.after)}</li>)}</ul></details>}
      <p>僅為同批候選的描述差異，不代表新版有效。</p></section>}
    {rule.sample_review && <section><h5>抽樣紀錄・{time(rule.sample_review.at)}</h5><p>{rule.sample_review.note}</p>
      <ul>{rule.sample_review.rows.map((row) => <li key={row.signal_id}>客戶 {short(row.customer_id)}：
        {row.finding === "valid" ? "有效需求" : label(row.finding)}{row.reason && `，${row.reason}`}</li>)}</ul></section>}
    <div className="m10-actions">
      {maker && open && rule.status !== "submitted" && <>
        <button type="button" disabled={busy || denied.length > 0} onClick={() => act({ action: "simulate", number: rule.number }, "試算這個版本")}>試算這個版本</button>
        <button type="button" disabled={busy} aria-expanded={editing} onClick={() => setEditing(!editing)}>修改草稿</button></>}
      {supervisor && <a href={`#/crm/funnel?source=${source}&rule=${rule.number}`}>查看歷史結果</a>}
    </div>
    {supervisor && active && !rule.stop && <form aria-label="停止新派案" onSubmit={(event) => {
      event.preventDefault();
      act({ action: "stop", number: rule.number, reason: String(new FormData(event.currentTarget).get("reason")).trim() }, "停止新派案");
    }}>
      <label>重大誤派原因 <input name="reason" required pattern=".*\S.*" maxLength={500} /></label>
      <button type="submit" disabled={busy}>停止新派案</button></form>}
    {maker && editing && <DraftForm source={source} config={config} base={rule} editing busy={busy} send={send} done={() => setEditing(false)} />}
    {maker && rule.status === "simulated" && <SampleForm key={rule.revision} rule={rule} busy={busy} send={send} />}
    {maker && rule.status === "submitted" && <p role="status">已送覆核。提出人不能核定自己的版本。</p>}
    {supervisor && !maker && open && <section aria-label="規則覆核"><h5>規則覆核</h5>
      {rule.undecided_parameters.length > 0 && <p role="status">{rule.undecided_parameters.map(label).join("、")}待公司核定，不能核准。</p>}
      <button type="button" disabled={busy || rule.status !== "submitted" || rule.undecided_parameters.length > 0 || denied.length > 0}
        onClick={() => act({ action: "approve", number: rule.number }, "核准規則")}>核准生效排程</button>
      <label>退回原因 <input maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} /></label>
      <button type="button" disabled={busy || !reason.trim()}
        onClick={() => act({ action: "return", number: rule.number, reason: reason.trim() }, "退回規則")}>退回</button></section>}
  </article>;
}

/** S11.3: what each version checks, its trial, the human sample and its review. */
export function SourceRules({ config, source, actorId, busy, send }: {
  config: SourceView; source: Source; actorId: string; busy: boolean; send: Send;
}) {
  const latest = config.rules.at(-1);
  const [filter, setFilter] = useState<RuleFilter>("all");
  const [selected, setSelected] = useState<number | null>(null);
  const [drafting, setDrafting] = useState<"next" | "restore" | null>(null);
  const stopped = config.rules.find((rule) => rule.number === config.active_rule && rule.stop);
  const earlier = stopped && config.rules.filter((rule) => rule.status === "approved" && rule.number < stopped.number).at(-1);
  const rules = config.rules.filter((rule) => filter === "all" || filterOf(rule, config) === filter).reverse();
  const shown = rules.find((rule) => rule.number === selected) ?? rules[0];
  const canDraft = config.allowed_actions.includes("draft") && (!latest || latest.status === "approved" || latest.status === "returned");
  return <section className="m10-panel" aria-label="來源規則與逐筆入選證據">
    <h3>來源規則與版本</h3>
    <p>正式政策 {config.policy_state}。{config.configuration === "synthetic" && "數值為合成設定，不是公司政策。"}</p>
    <div className="m10-source-tabs" role="group" aria-label="規則狀態">{(Object.keys(FILTERS) as RuleFilter[]).map((key) =>
      <button key={key} type="button" aria-pressed={filter === key} onClick={() => setFilter(key)}>{FILTERS[key]}</button>)}</div>
    <div className="m10-rule-layout">
      <ul className="m10-rule-list" aria-label="版本清單">{rules.map((rule) => <li key={rule.number}>
        <button type="button" aria-pressed={rule.number === shown?.number} onClick={() => setSelected(rule.number)}>
          v{rule.number}　{ruleState(rule, config.active_rule, config.as_of)}</button></li>)}
        {canDraft && <li><button type="button" aria-expanded={drafting === "next"} onClick={() => setDrafting(drafting === "next" ? null : "next")}>建立下一版草稿</button></li>}
        {canDraft && earlier && <li><button type="button" aria-expanded={drafting === "restore"}
          onClick={() => setDrafting(drafting === "restore" ? null : "restore")}>以 v{earlier.number} 建立回復草稿</button></li>}</ul>
      <div>
        {drafting && canDraft && <DraftForm key={drafting} source={source} config={config} base={drafting === "restore" ? earlier : latest}
          restore={drafting === "restore"} editing={false} busy={busy} send={send}
          done={() => { setDrafting(null); setSelected(null); setFilter("all"); }} />}
        {shown ? <RuleDetail key={shown.number} rule={shown} config={config} source={source} actorId={actorId} busy={busy} send={send} />
          : <StatePanel kind="empty" scope={`${source} ${FILTERS[filter]}規則`} updated={time(config.as_of)} clear={() => setFilter("all")} />}
      </div>
    </div>
  </section>;
}
