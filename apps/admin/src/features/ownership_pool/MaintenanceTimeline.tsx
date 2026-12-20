import React, { useLayoutEffect, useRef, useState } from "react";
import { M11ApiError } from "./api";
import type { MaintenanceAssignment, ViewState } from "./types";
import { isAllowed } from "./viewState";

const assignmentKey = (row: MaintenanceAssignment) => `${row.tenant_id}:${row.customer_id}:${row.id}`;

type ReleaseCheck =
  | { kind: "stale" }
  | { kind: "conflict"; currentVersion?: number; reference?: string };
type ReleaseState = { version: number } & (ReleaseCheck | { kind: "pending" | "unconfirmed" });

function blocksRelease(request: ReleaseState | undefined, version: number) {
  if (!request) return false;
  if (request.kind === "pending" || version <= request.version) return true;
  return request.kind === "conflict" && request.currentVersion !== undefined && version < request.currentVersion;
}

export function MaintenanceTimeline({ state, onRelease, onReload }: {
  state: ViewState<MaintenanceAssignment[]>;
  onRelease: (assignmentId: string, etag: string) => Promise<void | ReleaseCheck>;
  onReload: () => void;
}) {
  // Reading history can replace every row while a release is still running.
  // Lock before invoking the callback, independently of React commits and ETags.
  const active = useRef(new Map<string, ReleaseState>());
  const [releases, setReleases] = useState<ReadonlyMap<string, ReleaseState>>(() => new Map());
  useLayoutEffect(() => {
    const requests = active.current;
    return () => requests.clear();
  }, []);

  async function release(row: MaintenanceAssignment) {
    const key = assignmentKey(row);
    const requests = active.current;
    if (blocksRelease(requests.get(key), row.version)) return;
    const request = { kind: "pending" as const, version: row.version };
    requests.set(key, request);
    setReleases(new Map(requests));
    try {
      const check = await onRelease(row.id, `"${row.version}"`);
      if (requests.get(key) !== request) return;
      // A selection change invalidates the refresh, not the submitted version.
      if (check) requests.set(key, { ...check, version: row.version });
      else requests.delete(key);
    } catch (failure) {
      if (requests.get(key) !== request) return;
      // A retry can unmount every row. Keep the rejected version fenced even
      // when the next read fails or returns the same allowed_actions.
      const problem = failure instanceof M11ApiError ? failure.problem : undefined;
      requests.set(key, problem?.status === 412 ? {
        kind: "conflict", version: row.version, currentVersion: problem.current_version ?? undefined,
        reference: `${problem.code}（${problem.correlation_id}）`,
      } : { kind: "unconfirmed", version: row.version });
    }
    setReleases(new Map(requests));
  }

  if (state.kind === "loading") return <p role="status">維護責任時間軸載入中…</p>;
  if (state.kind === "denied") return <p role="alert">沒有權限查看此客戶的維護歸屬。{state.correlationId && ` 追蹤碼：${state.correlationId}`}</p>;
  if (state.kind === "error") return <p role="alert">
    讀取失敗：{state.problem.code}（{state.problem.correlation_id}）
    <button type="button" onClick={onReload}>重試</button>
  </p>;
  if (state.kind === "empty") return <p>{state.message}</p>;
  if (state.kind === "processing") return <p role="status">處理中，收據：{state.receiptId}</p>;
  const rows = state.value;
  const current = rows.find(row => row.state === "active");
  return <section className="m11-panel" aria-labelledby="ownership-history-title">
    <h1 id="ownership-history-title">維護責任時間軸</h1>
    {state.kind === "stale" && <div role="status" className="m11-banner-stale"><p>{state.message}</p><button type="button" onClick={onReload}>重新整理</button></div>}
    {state.kind === "conflict" && <div role="alert"><p>{state.message}</p><button type="button" onClick={onReload}>重載與檢視差異</button></div>}
    <p>目前維護人：{current ? current.salesperson_id : "無（在公司Pool）"}</p>
    <ol className="m11-timeline">
      {rows.map(row => (
        <li key={assignmentKey(row)} aria-current={row.state === "active" ? "step" : undefined}>
          <strong>{row.salesperson_id}</strong>
          <span>{row.state}（{row.reason_code}）</span>
          <small>{row.valid_from} ～ {row.valid_until ?? "進行中"}</small>
          <small>此筆計獎歸屬不因後續移交改變——commission_entitlement_granted: {String(row.commission_entitlement_granted)}</small>
          {row.state === "active" && <ReleaseAction
            version={row.version}
            allowed={state.kind === "ready" && isAllowed(row.allowed_actions, "release_maintenance_owner")}
            request={releases.get(assignmentKey(row))}
            onSubmit={() => release(row)}
            onReload={onReload}
          />}
        </li>
      ))}
    </ol>
  </section>;
}

function ReleaseAction({ allowed, version, request, onSubmit, onReload }: {
  allowed: boolean;
  version: number;
  request?: ReleaseState;
  onSubmit: () => Promise<void>;
  onReload: () => void;
}) {
  const blocked = blocksRelease(request, version);

  return <>
    <button type="button" disabled={!allowed || blocked} onClick={onSubmit}
      title={!allowed ? "目前狀態或權限不可釋出" : undefined}>釋出維護關係</button>
    {request?.kind === "pending" && <span role="status">釋出處理中（送出版本 {request.version}）</span>}
    {allowed && blocked && request?.kind === "conflict" && <p role="alert" className="action-error">
      維護歸屬已更新。送出版本 {request.version}，{request.currentVersion === undefined
        ? "請重載確認目前版本" : `伺服器版本 ${request.currentVersion}`}。{request.reference}
      <button type="button" onClick={onReload}>重載與檢視差異</button>
    </p>}
    {allowed && blocked && (request?.kind === "unconfirmed" || request?.kind === "stale") && <span role="alert">
      {request.kind === "stale" ? "請重新整理時間軸，核對最新的維護歸屬。" : "尚未確認釋出結果，請重新整理時間軸核對。"}
      <button type="button" onClick={onReload}>重新整理</button>
    </span>}
    {!blocked && request?.kind === "conflict" && <span role="status">
      送出版本 {request.version}，重讀版本 {version}。{allowed ? "請核對變更後再決定是否釋出。" : "目前不可釋出。"}
    </span>}
  </>;
}
