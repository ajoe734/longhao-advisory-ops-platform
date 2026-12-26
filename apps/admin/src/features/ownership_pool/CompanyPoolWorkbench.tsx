import React, { useEffect, useRef, useState } from "react";
import { M11ApiError } from "./api";
import type { PoolEntry, ViewState } from "./types";
import { isAllowed } from "./viewState";

type Claim = (entry: PoolEntry, firstContactDueAt: string) => Promise<void>;
type PendingClaim = Pick<PoolEntry, "customer_id" | "version"> & { dueAt: string };
type ClaimFailureKind = "restriction_unavailable" | "not_available" | "stale_version" | "unconfirmed";
const entryKey = (entry: PoolEntry) => `${entry.tenant_id}:${entry.id}`;

function classifyClaimFailure(error: unknown): ClaimFailureKind {
  if (error instanceof M11ApiError) {
    if (error.problem.status === 503 && error.problem.code === "restriction_unavailable") return "restriction_unavailable";
    if (error.problem.status === 409 && error.problem.code === "pool_entry_not_available") return "not_available";
    if (error.problem.status === 412) return "stale_version";
  }
  return "unconfirmed";
}

function claimFailureMessage(kind: ClaimFailureKind): string {
  switch (kind) {
    case "restriction_unavailable":
      return "目前無法確認限制狀態，已暫停認領；請稍後重新整理再試。";
    case "not_available":
      return "目前名單狀態已變更或受限（不可促銷），本次未認領；請重新整理名單。";
    case "stale_version":
      return "名單版本已更新，本次未認領；請重新整理名單核對最新版本。";
    default:
      return "尚未確認認領結果，請重新整理名單核對。";
  }
}

export function CompanyPoolWorkbench({ state, onClaim, onReload }: {
  state: ViewState<PoolEntry[]>;
  onClaim: Claim;
  onReload: () => void;
}) {
  // Another row's reload can temporarily unmount every PoolRow. Lock the entry
  // synchronously across those renders, even if its server version changes.
  const active = useRef(new Map<string, PendingClaim>());
  const [pending, setPending] = useState<ReadonlyMap<string, PendingClaim>>(() => new Map());
  useEffect(() => {
    const claims = active.current;
    return () => claims.clear();
  }, []);

  async function claim(entry: PoolEntry, dueAt: string) {
    const key = entryKey(entry);
    const claims = active.current;
    if (claims.has(key)) return;
    claims.set(key, { customer_id: entry.customer_id, version: entry.version, dueAt });
    setPending(new Map(claims));
    try {
      await onClaim(entry, dueAt);
    } finally {
      if (claims.delete(key)) setPending(new Map(claims));
    }
  }

  if (state.kind === "loading") return <p role="status">公司Pool工作台載入中…</p>;
  if (state.kind === "denied") return <p role="alert">沒有權限查看公司Pool。{state.correlationId && ` 追蹤碼：${state.correlationId}`}</p>;
  if (state.kind === "error") return <p role="alert">
    讀取失敗：{state.problem.code}（{state.problem.correlation_id}）
    <button type="button" onClick={onReload}>重試</button>
  </p>;
  if (state.kind === "empty") return <p>{state.message}</p>;
  if (state.kind === "processing") return <p role="status">處理中，收據：{state.receiptId}</p>;
  const rows = state.value;
  return <section className="m11-panel" aria-labelledby="company-pool-title">
    <h1 id="company-pool-title">公司Pool工作台</h1>
    {state.kind === "stale" && <div role="status" className="m11-banner-stale"><p>{state.message}</p><button type="button" onClick={onReload}>重新整理</button></div>}
    {state.kind === "conflict" && <div role="alert"><p>{state.message}</p><button type="button" onClick={onReload}>重載與檢視差異</button></div>}
    <p id="company-pool-help">同時認領以版本鎖保證只有一位新維護人；先點不代表先得獎金。</p>
    <div className="m11-table-scroll"><table aria-describedby="company-pool-help">
      <caption>可重新開發的公司客戶池</caption>
      <thead><tr><th scope="col">客戶</th><th scope="col">來源</th><th scope="col">狀態</th><th scope="col">中斷起算</th><th scope="col">政策版本</th><th scope="col">操作</th></tr></thead>
      <tbody>{rows.map(entry => <PoolRow
        key={`${entryKey(entry)}:${entry.customer_id}:${entry.version}`}
        entry={entry} ready={state.kind === "ready"} pending={pending.get(entryKey(entry))} onClaim={claim} onReload={onReload}
      />)}</tbody>
    </table></div>
  </section>;
}

function PoolRow({ entry, ready, pending, onClaim, onReload }: {
  entry: PoolEntry;
  ready: boolean;
  pending?: PendingClaim;
  onClaim: Claim;
  onReload: () => void;
}) {
  const submitted = pending?.customer_id === entry.customer_id ? pending : undefined;
  const [dueAt, setDueAt] = useState(submitted && submitted.version === entry.version ? submitted.dueAt : "");
  const [failure, setFailure] = useState<ClaimFailureKind | null>(null);
  const claimable = ready && entry.state === "available" && isAllowed(entry.allowed_actions, "claim_pool_customer");
  const editable = claimable && !pending;
  async function submit() {
    if (!editable || !dueAt) return;
    setFailure(null);
    try {
      await onClaim(entry, dueAt);
    } catch (error) {
      setFailure(classifyClaimFailure(error));
    }
  }

  return <tr>
    <th scope="row">{entry.customer_id}</th>
    <td>{entry.entry_reason}</td>
    <td>{entry.state === "suppressed" ? "受限（不可促銷）" : entry.state}</td>
    <td>{entry.paid_service_lapse_started_at ?? "—"}</td>
    <td>{entry.policy_version}</td>
    <td>
      <label>
        首次聯絡期限
        <input type="datetime-local" disabled={!editable} value={submitted?.dueAt ?? dueAt}
          onChange={event => { if (editable) setDueAt(event.target.value); }} />
      </label>
      <button type="button" disabled={!editable || !dueAt} title={!claimable ? "目前狀態不可認領" : undefined} onClick={submit}>
        認領
      </button>
      {pending && <span role="status">認領處理中（送出版本 {pending.version}）</span>}
      {failure && claimable && <span role="alert" className="m11-inline-alert">
        {claimFailureMessage(failure)}
        {failure !== "unconfirmed" && <button type="button" onClick={onReload}>重新整理</button>}
      </span>}
    </td>
  </tr>;
}
