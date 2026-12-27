import { useEffect, useState, type FormEvent } from "react";
import { ActionBar, StatePanel, confirmImpact } from "../../shell/states";
import { navigate, taipeiTime } from "../../shell/runtime";
import { M13ApiError } from "../service_cases/api";
import type { AnnualReview, ScheduleItem, SchedulePage, ScheduleView, ServiceWorkspaceApi } from "./api";
import { CommandNotice } from "./CommandNotice";
import { useCommand } from "./useCommand";

const VIEWS: Record<ScheduleView, string> = {
  open: "到期", unscheduled: "待安排", waiting_customer: "待客戶", blocked: "阻塞", ended: "已結束",
};
const REVIEW: Record<ScheduleItem["review_status"], string> = {
  pending: "待安排", scheduled: "已約定", rescheduled: "已改期", no_response: "客戶未回覆", completed: "已完成", declined: "客戶拒絕",
};
const CAPACITY: Record<ScheduleItem["capacity"], string> = {
  open: "有可約時段", exceeded: "容量已滿", unassigned: "尚未指派顧問", unqualified: "顧問資格失效",
  unavailable: "無法讀取排程", closed: "義務已結束",
};
const STEP: Record<string, string> = {
  scheduled: "約定", rescheduled: "改期", no_response: "已送達，客戶未回覆", completed: "完成服務", declined: "客戶拒絕",
};

type View = { kind: "loading" } | { kind: "ready"; page: SchedulePage } | { kind: "denied" | "failed"; reference: string };

export function ServiceSchedule({ api, canArrange }: { api: ServiceWorkspaceApi; canArrange: boolean }) {
  const [view, setView] = useState<ScheduleView>("unscheduled");
  const [cursors, setCursors] = useState<string[]>([]);
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState<View>({ kind: "loading" });
  const [selected, setSelected] = useState("");
  const cursor = cursors[cursors.length - 1];
  const reload = () => setRevision(value => value + 1);

  useEffect(() => {
    let live = true;
    setState({ kind: "loading" });
    api.schedule(view, cursor).then(
      page => { if (live) setState({ kind: "ready", page }); },
      (error: unknown) => {
        if (!live) return;
        const problem = error instanceof M13ApiError ? error.problem : undefined;
        setState({ kind: problem?.status === 403 ? "denied" : "failed", reference: problem?.correlation_id ?? "未提供" });
      });
    return () => { live = false; };
  }, [api, view, cursor, revision]);

  function choose(next: ScheduleView) {
    setView(next);
    setCursors([]);
    setSelected("");
  }
  const page = state.kind === "ready" ? state.page : null;
  const item = page?.items.find(row => row.case_id === selected);
  return <section className="ux-service-stack" aria-label="履約日程與待安排工作">
    <nav aria-label="日程視圖" className="ux-service-actions">
      {Object.entries(VIEWS).map(([key, label]) =>
        <button key={key} type="button" aria-pressed={key === view} onClick={() => choose(key as ScheduleView)}>{label}</button>)}
    </nav>
    {state.kind === "loading" && <StatePanel kind="loading" title="正在載入履約日程" />}
    {state.kind === "denied" && <StatePanel kind="denied" title="目前無權查看履約日程" reference={state.reference} />}
    {state.kind === "failed" && <StatePanel kind="failed" title="履約日程載入失敗" reference={state.reference} retry={reload} />}
    {page && <>
      {page.source_state !== "complete" && <section className="panel worklist-state error" role="alert" data-state="source-incomplete">
        <h3>到期義務清單未完整載入</h3>
        <p>{page.source_state === "unavailable" ? "契約義務來源暫時無法連線，實際到期件數未知。"
          : `契約來源另有 ${page.missing_obligations} 筆到期義務尚未建立工作。`}以下只列出已收到的義務，不代表全部。</p>
        <button type="button" onClick={reload}>重新同步</button>
      </section>}
      <p>共 {page.total_estimate ?? page.items.length} 筆・資料更新 {taipeiTime(page.as_of)}</p>
      {page.items.length > 0 ? <ScheduleTable rows={page.items} selected={selected} select={setSelected} />
        : page.source_state === "complete" && (view === "open" || view === "unscheduled"
          ? <section className="panel worklist-state" role="status" data-state="empty">
            <h3>{view === "open" ? "目前沒有到期義務" : "目前沒有待安排的到期義務"}</h3>
            <p>契約來源已完整查詢至 {taipeiTime(page.as_of)}。沒有義務時不另建例行關懷。</p>
          </section>
          : <StatePanel kind="empty" scope={VIEWS[view]} updated={taipeiTime(page.as_of)} clear={() => choose("open")} />)}
      {(cursors.length > 0 || page.next_cursor) && <nav aria-label="日程分頁" className="ux-service-actions">
        <button disabled={!cursors.length} onClick={() => setCursors(cursors.slice(0, -1))}>上一頁</button>
        <button disabled={!page.next_cursor} onClick={() => page.next_cursor && setCursors([...cursors, page.next_cursor])}>下一頁</button>
      </nav>}
      {item && <ScheduleDetail key={`${item.case_id}:${item.version}`} api={api} item={item} canArrange={canArrange} onChanged={reload} />}
    </>}
  </section>;
}

function ScheduleTable({ rows, selected, select }: { rows: ScheduleItem[]; selected: string; select: (id: string) => void }) {
  return <table className="m13-table">
    <thead><tr><th>契約義務</th><th>服務目的</th><th>原到期日</th><th>約定時間</th><th>承辦資格與容量</th><th>權益已使用</th><th>狀態</th></tr></thead>
    <tbody>{rows.map(row => <tr key={row.case_id} aria-selected={row.case_id === selected}>
      <td><button type="button" onClick={() => select(row.case_id)}>義務 …{row.obligation_id.slice(-6)}</button></td>
      <td>{row.purpose}</td>
      <td>{taipeiTime(row.initial_due_at)}</td>
      <td>{row.appointment_at ? taipeiTime(row.appointment_at) : "尚未約定"}</td>
      <td>{CAPACITY[row.capacity]}</td>
      <td>{row.entitlement.used_count} 次</td>
      <td>{REVIEW[row.review_status]}</td>
    </tr>)}</tbody>
  </table>;
}

function ScheduleDetail({ api, item, canArrange, onChanged }: {
  api: ServiceWorkspaceApi; item: ScheduleItem; canArrange: boolean; onChanged: () => void;
}) {
  const command = useCommand(api, onChanged);
  const [review, setReview] = useState<AnnualReview | "failed" | null>(null);
  const [slot, setSlot] = useState("");
  const [reason, setReason] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let live = true;
    api.annualReview(item.case_id).then(value => { if (live) setReview(value); }, () => { if (live) setReview("failed"); });
    return () => { live = false; };
  }, [api, item.case_id]);

  const first = item.review_status === "pending";
  const action = first ? "安排服務" : "調整約定時間";
  const ended = item.views.includes("ended");
  const blocked = item.capacity === "unassigned" ? "尚未指派合格顧問，請開啟原案轉交。"
    : item.capacity === "unqualified" ? "原承辦顧問資格已失效，請主管改派合格顧問。原到期日與約定會保留。"
    : item.capacity === "exceeded" ? `顧問已無可約時段，服務期限至 ${taipeiTime(item.service_ends_at)}。請主管調整容量或改派，原承諾仍保留。`
    : item.capacity === "unavailable" ? "暫時讀不到顧問排程，無法確認時段。" : "";

  function book(event: FormEvent) {
    event.preventDefault();
    if (!slot || (!first && !reason.trim()) || command.locked) return;
    if (!confirmImpact({
      subject: `義務 ${item.obligation_id}`, version: item.version, amount: "不涉及金額", effective: taipeiTime(slot),
      consequence: `${action}，由承辦顧問提供「${item.purpose}」。原到期日不變，不會另外通知客戶。`,
    })) return;
    command.run(action, `/service-cases/${item.case_id}/annual-review`,
      first ? { action: "scheduled", appointment_at: slot } : { action: "rescheduled", appointment_at: slot, reason: reason.trim() },
      `"${item.version}"`);
  }
  return <section className="panel ux-service-stack" aria-label="選中義務">
    <h3>{item.purpose}・{REVIEW[item.review_status]}</h3>
    <dl className="ux-service-facts">
      <dt>觸發來源</dt><dd>契約 {item.contract_id}・義務 {item.obligation_id}・週期 {item.cycle_id}</dd>
      <dt>原到期日</dt><dd>{taipeiTime(item.initial_due_at)}（改期不會改寫）{item.due_at !== item.initial_due_at && `・契約更正後 ${taipeiTime(item.due_at)}`}</dd>
      <dt>服務期限</dt><dd>{taipeiTime(item.service_ends_at)}</dd>
      <dt>約定時間</dt><dd>{item.appointment_at ? taipeiTime(item.appointment_at) : "尚未約定"}</dd>
      <dt>承辦顧問</dt><dd>{item.assignee_id ?? "未指派"}・{item.assignee_qualified === null ? "待確認資格" : item.assignee_qualified ? "資格有效" : "資格失效"}</dd>
      <dt>權益</dt><dd>{item.entitlement.id}・已完成 {item.entitlement.used_count} 次（剩餘次數依契約，未提供）</dd>
      <dt>準備資料</dt><dd>{item.publication_id ?? "缺少正式研究引用，不假設已知持倉"}</dd>
    </dl>
    <h4>約定與客戶回覆</h4>
    {review === null ? <p role="status">正在載入歷程…</p> : review === "failed" ? <p role="alert">歷程載入失敗，請重新選取。</p>
      : review.history.length === 0 ? <p>尚無約定紀錄。</p> : <ol>{review.history.map((step, index) => <li key={index}>
        {STEP[step.action] ?? step.action}・{taipeiTime(step.recorded_at)}{step.appointment_at && `・時段 ${taipeiTime(step.appointment_at)}`}
        {step.reason && `・原因：${step.reason}`}
      </li>)}</ol>}
    {blocked && !ended && <p role="alert">{blocked}</p>}
    <CommandNotice command={command} />
    {canArrange && !ended && <>
      <form className="ux-service-form" onSubmit={book}>
        <label>可約時段<select value={slot} disabled={command.locked || !item.open_slots.length} required onChange={event => setSlot(event.target.value)}>
          <option value="">{item.open_slots.length ? "請選擇時段" : "目前沒有可約時段"}</option>
          {item.open_slots.map(at => <option key={at} value={at}>{taipeiTime(at)}</option>)}
        </select></label>
        {!first && <label>改期原因<input value={reason} disabled={command.locked} maxLength={200} required onChange={event => setReason(event.target.value)} /></label>}
        <button type="submit" disabled={command.locked || !slot || (!first && !reason.trim())}>{action}</button>
      </form>
      {item.appointment_at && <form className="ux-service-form" onSubmit={event => {
        event.preventDefault();
        if (notice.trim()) command.run("記錄客戶未回覆", `/service-cases/${item.case_id}/annual-review`,
          { action: "no_response", notice_id: notice.trim() }, `"${item.version}"`);
      }}>
        <label>已送達的邀約回執 ID<input value={notice} disabled={command.locked} required onChange={event => setNotice(event.target.value)} /></label>
        <button type="submit" disabled={command.locked || !notice.trim()}>記錄客戶未回覆</button>
        <p>未回覆不算已服務。客戶明確拒絕時，請在原案附上回覆後以「客戶拒絕」結案。</p>
      </form>}
    </>}
    <ActionBar condition="" primary={{ label: "開啟原案", run: () => navigate(`/support/${encodeURIComponent(item.case_id)}`) }} />
  </section>;
}
