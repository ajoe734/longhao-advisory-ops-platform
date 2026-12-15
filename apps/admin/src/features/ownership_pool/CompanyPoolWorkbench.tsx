import React, { useEffect, useRef, useState } from "react";
import type { PoolEntry, ViewState } from "./types";
import { isAllowed } from "./viewState";

type Claim = (entry: PoolEntry, firstContactDueAt: string) => Promise<void>;
type PendingClaim = Pick<PoolEntry, "customer_id" | "version"> & { dueAt: string };
const entryKey = (entry: PoolEntry) => `${entry.tenant_id}:${entry.id}`;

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
  if (state.kind === "error") return <p role="alert">讀取失敗：{state.problem.code}（{state.problem.correlation_id}）</p>;
  if (state.kind === "empty") return <p>{state.message}</p>;
  if (state.kind === "processing") return <p role="status">處理中，收據：{state.receiptId}</p>;
  const rows = state.value;
  return <section className="m11-panel" aria-labelledby="company-pool-title">
    <h1 id="company-pool-title">公司Pool工作台</h1>
    {state.kind === "stale" && <div role="status" className="m11-banner-stale"><p>{state.message}</p><button onClick={onReload}>重新整理</button></div>}
    {state.kind === "conflict" && <div role="alert"><p>{state.message}</p><button onClick={onReload}>重載與檢視差異</button></div>}
    <p id="company-pool-help">同時認領以版本鎖保證只有一位新維護人；先點不代表先得獎金。</p>
    <div className="m11-table-scroll"><table aria-describedby="company-pool-help">
      <caption>可重新開發的公司客戶池</caption>
      <thead><tr><th scope="col">客戶</th><th scope="col">來源</th><th scope="col">狀態</th><th scope="col">中斷起算</th><th scope="col">政策版本</th><th scope="col">操作</th></tr></thead>
      <tbody>{rows.map(entry => <PoolRow
        key={`${entryKey(entry)}:${entry.customer_id}:${entry.version}`}
        entry={entry} ready={state.kind === "ready"} pending={pending.get(entryKey(entry))} onClaim={claim}
      />)}</tbody>
    </table></div>
  </section>;
}

function PoolRow({ entry, ready, pending, onClaim }: {
  entry: PoolEntry;
  ready: boolean;
  pending?: PendingClaim;
  onClaim: Claim;
}) {
  const submitted = pending?.customer_id === entry.customer_id ? pending : undefined;
  const [dueAt, setDueAt] = useState(submitted && submitted.version === entry.version ? submitted.dueAt : "");
  const [unconfirmed, setUnconfirmed] = useState(false);
  const claimable = ready && entry.state === "available" && isAllowed(entry.allowed_actions, "claim_pool_customer");
  const editable = claimable && !pending;
  async function submit() {
    if (!editable || !dueAt) return;
    setUnconfirmed(false);
    try {
      await onClaim(entry, dueAt);
    } catch {
      setUnconfirmed(true);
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
      <button disabled={!editable || !dueAt} title={!claimable ? "目前狀態不可認領" : undefined} onClick={submit}>
        認領
      </button>
      {pending && <span role="status">認領處理中（送出版本 {pending.version}）</span>}
      {unconfirmed && claimable && <span role="alert">尚未確認認領結果，請重新整理名單核對。</span>}
    </td>
  </tr>;
}
