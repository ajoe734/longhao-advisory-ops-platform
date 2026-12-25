import { useLayoutEffect, useState } from "react";
import { StatePanel } from "../../shell/states";
import type { M01Api } from "./api";
import { reviewLabel } from "./labels";
import type { LegendFlowRegistrationSummary, RegistrationPage, RegistrationQuery, ViewState } from "./types";
import { failedState, localTime } from "./viewState";

const labels: Record<LegendFlowRegistrationSummary["state"], string> = {
  unsubmitted: "客戶尚未提交",
  sync_failed: "網站同步失敗",
  attachment_unreadable: "文件不可讀",
  data_inconsistent: "資料不一致",
  validated: "已自動檢核",
};

type Props = {
  api: M01Api;
  identityKey: string;
  session?: typeof fetch;
  allowCorrectionFilter?: boolean;
  customerId?: string;
  onOpen: (row: LegendFlowRegistrationSummary) => void;
};

type Request = {
  filters: Pick<RegistrationQuery, "state" | "hasOpenCorrection" | "reviewState">;
  cursors: string[];
  focus?: string;
  restarted?: boolean;
  previous?: { api: M01Api; at: string; content: string };
};

// The App replaces authorizedFetch on every login. Only retain navigation
// state for the return trip, never the rows or the operator's previous count.
const returns = new WeakMap<typeof fetch, { scope: string; request: Request }>();

// Remount before paint even when a new login reuses the same client.
export function RegistrationQueue(props: Props) {
  return <Queue key={JSON.stringify([props.identityKey, props.customerId, props.allowCorrectionFilter])} {...props} />;
}

function Queue({ api, identityKey, customerId, session, allowCorrectionFilter = true, onOpen }: Props) {
  const scope = JSON.stringify([identityKey, customerId, allowCorrectionFilter]);
  const [request, setRequest] = useState<Request | null>(() => {
    const saved = session && returns.get(session);
    return saved?.scope === scope ? saved.request : { filters: {}, cursors: [] };
  });
  const [result, setResult] = useState<ViewState<RegistrationPage>>({ kind: "loading" });
  const { filters, cursors, restarted } = request ?? { filters: {}, cursors: [] };
  const cursor = cursors.at(-1);

  useLayoutEffect(() => {
    if (!request) return;
    let current = true;
    if (session) returns.delete(session);
    setResult({ kind: "loading" });
    const { filters, restarted } = request;
    api.listLegendFlowRegistrations({ ...filters, customerId, cursor }).then(page => {
      if (current) setResult({ kind: "ready", value: page });
    }, error => {
      if (!current) return;
      const failure = failedState<RegistrationPage>(error);
      if (failure.kind === "error" && failure.problem.status === 409 && !restarted) {
        setRequest({ filters, cursors: [], restarted: true });
      } else {
        if (failure.kind === "denied") setRequest(null);
        setResult(failure);
      }
    });
    return () => { current = false; };
  }, [api, customerId, session, request, cursor]);

  const first = (next: Request["filters"]) => setRequest({ filters: next, cursors: [] });
  const go = (next: string[]) => setRequest({ filters, cursors: next });
  const page = result.kind === "ready" ? result.value : undefined;
  const next = page?.next_cursor;
  const previous = request?.previous?.api === api ? request.previous : undefined;
  const refresh = () => setRequest({
    filters, cursors: [],
    previous: page ? { api, at: localTime(page.as_of), content: `本頁 ${page.items.length} 筆` } : undefined,
  });
  return <section className="m01-panel m01-stack" aria-label="網站註冊收件">
    <h2>網站註冊收件</h2>
    <div className="worklist-controls">
      <label>來源檢核狀態
        <select name="state" value={filters.state ?? ""} onChange={event =>
          first({ ...filters, state: (event.target.value || undefined) as RegistrationQuery["state"] })}>
          <option value="">全部狀態</option>
          {Object.entries(labels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <label>人工核對進度
        <select name="review_state" value={filters.reviewState ?? ""} onChange={event =>
          first({ ...filters, reviewState: (event.target.value || undefined) as RegistrationQuery["reviewState"] })}>
          <option value="">全部進度</option>
          {Object.entries(reviewLabel).filter(([value]) => allowCorrectionFilter || !["awaiting_correction", "doubt_unresolved"].includes(value))
            .map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      {allowCorrectionFilter && <label>未結更正要求
        <select name="has_open_correction" value={String(filters.hasOpenCorrection ?? "")} onChange={event =>
          first({ ...filters, hasOpenCorrection: event.target.value === "" ? undefined : event.target.value === "true" })}>
          <option value="">不限</option><option value="true">有</option><option value="false">無</option>
        </select>
      </label>}
      <button type="button" onClick={refresh}>更新清單</button>
    </div>
    {restarted && result.kind !== "denied" && <p role="status">收件清單已變更，已捨棄舊分頁並重新查詢首頁。</p>}
    {result.kind === "loading" && <StatePanel kind="loading" title="載入網站註冊收件" />}
    {result.kind === "denied" && <StatePanel kind="denied" title="無權限查看網站註冊收件" reference={result.correlationId ?? "M01"} />}
    {result.kind === "error" && <StatePanel kind="failed" title="註冊收件清單載入失敗"
      reference={result.problem.correlation_id} previous={result.problem.status === 503 ? previous : undefined}
      retry={() => setRequest({ filters, cursors, previous })} />}
    {page && (page.items.length === 0
      ? <StatePanel kind="empty" scope={filters.reviewState && filters.reviewState !== "checked" ? "目前沒有待核對資料" : "網站註冊收件"} updated={localTime(page.as_of)} clear={() => first({})} />
      : <>
        <p role="status">截至 {localTime(page.as_of)}，本頁 {page.items.length} 筆。自動檢核結果仍需人工核對。</p>
        <div className="m01-table-scroll"><table>
          <thead><tr><th>客戶</th><th>收件／版本</th><th>收件時間</th><th>問卷版本</th>
            <th>來源檢核狀態</th><th>未結更正要求</th><th>人工核對進度</th><th>操作</th></tr></thead>
          <tbody>{page.items.map(row => <tr key={row.id}>
            <td>{row.customer_id}</td><td>{row.id}／第 {row.version} 版</td>
            <td>{localTime(row.created_at)}</td><td>{row.answers_version ?? "未提供"}</td>
            <td>{labels[row.state]}</td>
            <td>{row.has_open_correction === undefined ? "未提供" : row.has_open_correction ? "有" : "無"}</td>
            <td>{[reviewLabel[row.review_state], row.has_source_conflict && "來源衝突待釐清",
              row.has_open_investigation && "同步調查中", row.identity_review_pending && "身分待釐清"].filter(Boolean).join("・")}</td>
            <td><button type="button" className="worklist-reload" aria-label={`開啟收件 ${row.id}`}
              autoFocus={row.id === request?.focus} onClick={() => {
                if (session) returns.set(session, { scope, request: { filters, cursors, focus: row.id } });
                onOpen(row);
              }}>開啟收件</button></td>
          </tr>)}</tbody>
        </table></div>
        <nav className="work-actions" aria-label="註冊收件分頁">
          {cursor && <button type="button" onClick={() => go(cursors.slice(0, -1))}>上一頁</button>}
          <span>第 {cursors.length + 1} 頁</span>
          {next && <button type="button" onClick={() => go([...cursors, next])}>下一頁</button>}
        </nav>
      </>)}
  </section>;
}
