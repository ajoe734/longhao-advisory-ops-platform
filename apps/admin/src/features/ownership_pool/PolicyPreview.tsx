import React, { useState } from "react";
import type { CompanyPoolPolicyVersion, PoolEvaluationResult, ViewState } from "./types";

function taipeiTimestamp(value: string): string | null {
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(?::(\d{2})(?:\.0{1,3})?)?$/.exec(value);
  if (!match || value.startsWith("0000-")) return null;
  const wallTime = `${match[1]}:${match[2] ?? "00"}`;
  // Round-trip the calendar fields in UTC to reject rollover without using the browser zone.
  const check = new Date(wallTime + "Z");
  if (!Number.isFinite(check.getTime()) || check.toISOString() !== wallTime + ".000Z") return null;
  return wallTime + "+08:00";
}

export function PolicyPreview({ policyState, state, onPreview }: {
  policyState: ViewState<CompanyPoolPolicyVersion>;
  state: ViewState<PoolEvaluationResult>;
  onPreview: (policyVersion: string, asOf: string) => void;
}) {
  const [asOf, setAsOf] = useState("");
  const policy = policyState.kind === "ready" || policyState.kind === "stale" || policyState.kind === "conflict" ? policyState.value : null;
  const timestamp = taipeiTimestamp(asOf);
  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (policy && timestamp) onPreview(policy.policy_version, timestamp);
  };
  return <section className="m11-panel" aria-labelledby="policy-preview-title">
    <h1 id="policy-preview-title">政策預演</h1>
    <PolicyState state={policyState} />
    <p id="policy-preview-help">依目前已核准的政策讀取服務中斷規則；預演不會實際回收客戶。</p>
    <form onSubmit={submit} aria-describedby="policy-preview-help">
      <label>政策版本<input value={policy?.policy_version ?? ""} readOnly aria-readonly="true" /></label>
      <label>評估時間（台北時間 UTC+08:00）<input type="datetime-local" step="1" value={asOf} onChange={event => setAsOf(event.target.value)} required /></label>
      <button type="submit" disabled={!policy || !timestamp}>預演（dry_run）</button>
    </form>
    <Result state={state} />
  </section>;
}

function PolicyState({ state }: { state: ViewState<CompanyPoolPolicyVersion> }) {
  if (state.kind === "loading") return <p role="status">正在讀取目前公司 Pool 政策…</p>;
  if (state.kind === "denied") return <p role="alert">沒有權限讀取目前公司 Pool 政策。</p>;
  if (state.kind === "error") return <p role="alert">政策讀取失敗：{state.problem.code}（{state.problem.correlation_id}）</p>;
  if (state.kind === "empty") return <p role="status">{state.message}</p>;
  if (state.kind === "processing") return <p role="status">政策資料處理中，收據：{state.receiptId}</p>;
  const policy = state.value;
  return <dl>
    <dt>目前政策</dt><dd>{policy.policy_version}（{policy.approval_status === "approved" ? "已核准" : "草稿"}）</dd>
    <dt>中斷基準</dt><dd>全部付費服務結束後 {policy.lapse_days} 日</dd>
    <dt>離職處理</dt><dd>{policy.departure_immediate ? "立即回 Pool" : "依排程評估"}</dd>
  </dl>;
}

function Result({ state }: { state: ViewState<PoolEvaluationResult> }) {
  if (state.kind === "loading") return <p role="status">評估中…</p>;
  if (state.kind === "denied") return <p role="alert">沒有權限執行政策預演。{state.correlationId && ` 追蹤碼：${state.correlationId}`}</p>;
  if (state.kind === "error") return <p role="alert">{state.problem.code}（{state.problem.correlation_id}）{state.problem.code === "policy_not_approved" && "：政策尚未核准，無法正式執行，只能預演。"}</p>;
  if (state.kind === "empty") return <p>{state.message}</p>;
  if (state.kind === "processing") return <p role="status">處理中，收據：{state.receiptId}</p>;
  const result = state.value;
  return <>
    {state.kind === "stale" && <div role="status" className="m11-banner-stale"><p>{state.message}</p></div>}
    {state.kind === "conflict" && <div role="alert"><p>{state.message}</p></div>}
    <dl>
      <dt>規則狀態</dt><dd>{result.rule_status === "approved" ? "已核准" : "待核定（僅供預演）"}</dd>
      <dt>評估人數</dt><dd>{result.evaluated_count}</dd>
      <dt>符合候選</dt><dd>{result.eligible_count}</dd>
      <dt>受限（不列入促銷）</dt><dd>{result.blocked_count}</dd>
    </dl>
  </>;
}
