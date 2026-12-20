import React, { useEffect, useRef, useState } from "react";
import type { MaintenanceAssignment, ViewState } from "./types";
import { isAllowed } from "./viewState";

const assignmentKey = (row: MaintenanceAssignment) => `${row.tenant_id}:${row.customer_id}:${row.id}`;

export function MaintenanceTimeline({ state, onRelease, onReload }: {
  state: ViewState<MaintenanceAssignment[]>;
  onRelease: (assignmentId: string, etag: string) => Promise<void>;
  onReload: () => void;
}) {
  // Reading history can replace every row while a release is still running.
  // Lock before invoking the callback, independently of React commits and ETags.
  const active = useRef(new Map<string, number>());
  const [pending, setPending] = useState<ReadonlyMap<string, number>>(() => new Map());
  useEffect(() => {
    const requests = active.current;
    return () => requests.clear();
  }, []);

  async function release(row: MaintenanceAssignment) {
    const key = assignmentKey(row);
    const requests = active.current;
    if (requests.has(key)) return;
    requests.set(key, row.version);
    setPending(new Map(requests));
    try {
      await onRelease(row.id, `"${row.version}"`);
    } finally {
      if (requests.delete(key)) setPending(new Map(requests));
    }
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
            key={row.version}
            allowed={state.kind === "ready" && isAllowed(row.allowed_actions, "release_maintenance_owner")}
            pendingVersion={pending.get(assignmentKey(row))}
            onSubmit={() => release(row)}
            onReload={onReload}
          />}
        </li>
      ))}
    </ol>
  </section>;
}

// Only this displayed assignment/version may show a rejected callback's warning.
// The screen handles HTTP errors itself, so resolution never implies success.
function ReleaseAction({ allowed, pendingVersion, onSubmit, onReload }: {
  allowed: boolean;
  pendingVersion?: number;
  onSubmit: () => Promise<void>;
  onReload: () => void;
}) {
  const [unconfirmed, setUnconfirmed] = useState(false);
  const disabled = !allowed || pendingVersion !== undefined || unconfirmed;
  async function submit() {
    if (disabled) return;
    try {
      await onSubmit();
    } catch {
      setUnconfirmed(true);
    }
  }

  return <>
    <button type="button" disabled={disabled} onClick={submit}
      title={!allowed ? "目前狀態或權限不可釋出" : undefined}>釋出維護關係</button>
    {pendingVersion !== undefined && <span role="status">釋出處理中（送出版本 {pendingVersion}）</span>}
    {allowed && unconfirmed && <span role="alert">
      尚未確認釋出結果，請重新整理時間軸核對。
      <button type="button" onClick={onReload}>重新整理</button>
    </span>}
  </>;
}
