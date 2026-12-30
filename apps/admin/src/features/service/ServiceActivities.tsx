import { CaseIntake } from "./CaseIntake";
import { useEffect, useState, type FormEvent } from "react";
import { StatePanel } from "../../shell/states";
import { navigate, taipeiTime } from "../../shell/runtime";
import { M13ApiError } from "../service_cases/api";
import type { Page } from "../service_cases/types";
import type { PagePosition, ServiceActivity, ServiceWorkspaceApi } from "./api";
import { CommandNotice } from "./CommandNotice";
import { useCommand } from "./useCommand";

const ATTENDANCE = { unknown: "未知", attended: "已出席", absent: "缺席" };
const FOLLOW_UP = { unknown: "未知", granted: "同意後續聯絡", declined: "不同意" };

type View = { kind: "loading" } | { kind: "ready"; page: Page<ServiceActivity> } | { kind: "denied" | "failed"; reference: string };

export function ServiceActivities({ api, canManage }: { api: ServiceWorkspaceApi; canManage: boolean }) {
  const [state, setState] = useState<View>({ kind: "loading" });
  const [pages, setPages] = useState<PagePosition[]>([{}]);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState("");
  const position = pages[pages.length - 1];
  const reload = () => setRevision(value => value + 1);
  useEffect(() => {
    let live = true;
    setState({ kind: "loading" });
    api.activities(position).then(
      page => { if (live) setState({ kind: "ready", page }); },
      (error: unknown) => {
        if (!live) return;
        const problem = error instanceof M13ApiError ? error.problem : undefined;
        setState({ kind: problem?.status === 403 ? "denied" : "failed", reference: problem?.correlation_id ?? "未提供" });
      });
    return () => { live = false; };
  }, [api, position, revision]);
  const page = state.kind === "ready" ? state.page : null;
  const activity = page?.items.find(row => row.id === selected);
  return <section className="ux-service-stack" aria-label="會員活動履約">
    {canManage && <ActivityForm api={api} onDone={reload} />}
    {state.kind === "loading" && <StatePanel kind="loading" title="正在載入會員活動" />}
    {state.kind === "denied" && <StatePanel kind="denied" title="目前無權查看會員活動" reference={state.reference} />}
    {state.kind === "failed" && <StatePanel kind="failed" title="會員活動載入失敗" reference={state.reference} retry={reload} />}
    {page && (page.items.length === 0 ? <p role="status">目前沒有會員活動。</p> : <table className="m13-table">
      <thead><tr><th>活動</th><th>時間</th><th>已出席</th><th>缺席</th><th>未知</th><th>預算</th><th>狀態</th></tr></thead>
      <tbody>{page.items.map(row => <tr key={row.id} aria-selected={row.id === selected}>
        <td><button type="button" onClick={() => setSelected(row.id)}>{row.title}</button></td>
        <td>{taipeiTime(row.scheduled_at)}</td><td>{row.attended_count}</td><td>{row.absent_count}</td><td>{row.unknown_count}</td>
        <td>{row.budget.amount} {row.budget.currency}</td>
        <td>{row.state === "cancelled" ? `已取消：${row.cancel_reason}` : "進行中"}</td>
      </tr>)}</tbody>
    </table>)}
    {page && (pages.length > 1 || page.next_cursor) && <nav aria-label="活動分頁" className="ux-service-actions">
      <button disabled={pages.length === 1} onClick={() => setPages(pages.slice(0, -1))}>上一頁</button>
      <button disabled={!page.next_cursor} onClick={() => page.next_cursor && setPages([...pages, { cursor: page.next_cursor, asOf: page.as_of }])}>下一頁</button>
    </nav>}
    {activity && <ActivityDetail key={`${activity.id}:${activity.version}`} api={api} canManage={canManage} activity={activity} onDone={reload} />}
  </section>;
}

function reader(event: FormEvent<HTMLFormElement>) {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  return (name: string) => String(form.get(name) ?? "").trim();
}

function ActivityForm({ api, onDone }: { api: ServiceWorkspaceApi; onDone: () => void }) {
  const command = useCommand(api, onDone);
  const [error, setError] = useState("");
  return <details className="panel"><summary>建立會員活動</summary>
    <p>只限已簽約會員。素材使用已發布的正式研究；名單權益由系統核對，不符時無法建立。</p>
    <form onSubmit={event => {
      const value = reader(event);
      const participants = value("participants").split("\n").map(line => line.trim()).filter(Boolean).map(line => {
        const [customer_id, contract_id] = line.split(/[\s,]+/);
        return { customer_id, contract_id };
      });
      if (!participants.length || participants.some(row => !row.contract_id)) return setError("每行請填一位會員的客戶 ID 與契約 ID。");
      setError("");
      command.run("建立活動", "/service-activities", {
        title: value("title"), scheduled_at: new Date(value("scheduled")).toISOString(), publication_id: value("publication"),
        budget: { amount: value("budget"), currency: "TWD" }, participants,
      });
    }}>
      <fieldset className="ux-service-form ux-service-fieldset" disabled={command.locked}>
        <label>活動名稱<input name="title" maxLength={200} required /></label>
        <label>活動時間（本地）<input name="scheduled" type="datetime-local" required /></label>
        <label>正式研究發布 ID<input name="publication" required /></label>
        <label>成本預算（TWD）<input name="budget" inputMode="decimal" pattern="\d+(\.\d{1,6})?" required /></label>
        <label>會員名單（每行：客戶 ID 契約 ID）<textarea name="participants" required /></label>
        <button type="submit">核對名單並建立</button>
      </fieldset>
    </form>
    {error && <p role="alert">{error}</p>}
    <CommandNotice command={command} />
  </details>;
}

function ActivityDetail({ api, activity, canManage, onDone }: { canManage: boolean; api: ServiceWorkspaceApi; activity: ServiceActivity; onDone: () => void }) {
  const command = useCommand(api, onDone);
  const [followUp, setFollowUp] = useState("unknown");
  const [customer, setCustomer] = useState("");
  const eligible = (row: ServiceActivity["participants"][number]) => canManage && activity.state === "planned"
    && row.attendance === "attended" && row.follow_up === "granted" && !!row.contact_consent_id;
  const attendee = activity.participants.find(row => row.customer_id === customer && eligible(row));
  const path = `/service-activities/${activity.id}`;
  const etag = `"${activity.version}"`;
  const canRecord = activity.allowed_actions.includes("record_activity_attendance");
  return <section className="panel ux-service-stack" aria-label="選中活動">
    <h3>{activity.title}</h3>
    <p>正式研究 {activity.publication_id}。出席、缺席與後續聯絡意願分開記錄；沒有簽到或平台紀錄一律為未知。</p>
    <table className="m13-table">
      <thead><tr><th>會員</th><th>出席</th><th>後續聯絡意願</th><th>登錄歷程</th><th>後續</th></tr></thead>
      <tbody>{activity.participants.map(row => <tr key={row.customer_id}>
        <td>客戶 …{row.customer_id.slice(-6)}</td><td>{ATTENDANCE[row.attendance]}</td><td>{FOLLOW_UP[row.follow_up]}</td>
        <td>{row.revisions.length === 0 ? "尚未登錄" : <ol>{row.revisions.map((step, index) => <li key={index}>
          {taipeiTime(step.recorded_at)}・{ATTENDANCE[step.attendance]}・{FOLLOW_UP[step.follow_up]}・{step.reason}</li>)}</ol>}</td>
        <td>{eligible(row)
          ? <button type="button" onClick={() => setCustomer(row.customer_id)}>受理活動後聯絡</button> : "僅保存履約成果，不派銷售案"}</td>
      </tr>)}</tbody>
    </table>
    {attendee?.contact_consent_id && <CaseIntake key={customer} api={api} followUp={{
      customer_id: customer, activity_id: activity.id, contact_consent_id: attendee.contact_consent_id,
    }} />}
    <CommandNotice command={command} />
    {canRecord && <form onSubmit={event => {
      const value = reader(event);
      command.run("出席登錄", `${path}/attendance`, {
        customer_id: value("customer"), attendance: value("attendance"), follow_up: followUp,
        evidence_asset_id: value("evidence"), reason: value("reason"),
        ...(followUp === "granted" ? { contact_consent_id: value("consent") } : {}),
      }, etag);
    }}>
      <fieldset className="ux-service-form ux-service-fieldset" disabled={command.locked}>
        <label>會員<select name="customer" required>{activity.participants.map(row =>
          <option key={row.customer_id} value={row.customer_id}>客戶 …{row.customer_id.slice(-6)}</option>)}</select></label>
        <label>出席<select name="attendance">{Object.entries(ATTENDANCE).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        <label>後續聯絡意願<select value={followUp} onChange={event => setFollowUp(event.target.value)}>
          {Object.entries(FOLLOW_UP).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        {followUp === "granted" && <label>有效聯絡同意 ID<input name="consent" required /></label>}
        <label>簽到或平台紀錄證據 ID<input name="evidence" required /></label>
        <label>登錄或修正理由<input name="reason" maxLength={400} required /></label>
        <button type="submit">登錄本次紀錄</button>
      </fieldset>
    </form>}
    {activity.allowed_actions.includes("cancel_service_activity") && <form onSubmit={event => {
      const value = reader(event);
      command.run("取消活動", `${path}/cancellation`, { reason: value("cancel") }, etag);
    }}>
      <fieldset className="ux-service-form ux-service-fieldset" disabled={command.locked}>
        <label>停止原因<input name="cancel" maxLength={400} required /></label>
        <button type="submit">停止這項安排</button>
      </fieldset>
    </form>}
    <div className="ux-service-actions">
      <button type="button" onClick={() => navigate("/crm/funnel")}>查看來源成效</button>
    </div>
  </section>;
}
