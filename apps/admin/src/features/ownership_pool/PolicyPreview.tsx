import React, { useEffect, useRef, useState } from "react";
import { confirmImpact } from "../../shell/states";
import type {
  CompanyPoolPolicyVersion,
  PoolEvaluationCandidate,
  PoolEvaluationCandidateOutcome,
  PoolEvaluationCandidateReason,
  PoolEvaluationResult,
  ViewState,
} from "./types";

const OUTCOME_LABELS: Record<PoolEvaluationCandidateOutcome, string> = {
  eligible: "模擬候選（符合條件）",
  ineligible: "不符合回收條件",
  blocked: "受限（不列入促銷）",
  not_applicable: "無已知付費服務",
};

const REASON_LABELS: Record<PoolEvaluationCandidateReason, string> = {
  all_paid_services_lapsed: "全部付費服務已結束且滿評估期間",
  active_paid_service_present: "仍有有效付費服務涵蓋",
  lapse_window_not_elapsed: "尚未滿政策評估天數",
  compliance_hold: "受限制事項阻擋，交由專責處理",
  restriction_status_unknown: "限制狀態無法確認，已採保護阻擋",
  no_known_paid_service: "目前無已知付費服務期間紀錄",
  unknown: "未提供詳細原因",
};

function taipeiTimestamp(value: string): string | null {
  const match = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(?::(\d{2})(?:\.0{1,3})?)?$/.exec(value);
  if (!match || value.startsWith("0000-")) return null;
  const wallTime = `${match[1]}:${match[2] ?? "00"}`;
  // Round-trip the calendar fields in UTC to reject rollover without using the browser zone.
  const check = new Date(wallTime + "Z");
  if (!Number.isFinite(check.getTime()) || check.toISOString() !== wallTime + ".000Z") return null;
  return wallTime + "+08:00";
}

export function PolicyPreview({ policyState, state, onPreview, onConfirm }: {
  policyState: ViewState<CompanyPoolPolicyVersion>;
  state: ViewState<PoolEvaluationResult>;
  onPreview: (policyVersion: string, asOf: string) => void | Promise<void>;
  /** Returns the named customers to the company. Only offered for an approved policy and a time already reached. */
  onConfirm?: (policyVersion: string, asOf: string, customerIds: string[]) => Promise<void>;
}) {
  const [previewedAt, setPreviewedAt] = useState<string | null>(null);
  const [asOf, setAsOf] = useState("");
  const [pending, setPending] = useState<{ policyVersion: string; timestamp: string } | null>(null);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const inFlight = useRef(false);
  useEffect(() => () => { inFlight.current = false; }, []);

  const policy = policyState.kind === "ready" || policyState.kind === "stale" || policyState.kind === "conflict" ? policyState.value : null;
  const timestamp = taipeiTimestamp(asOf);
  const submitted = policy && pending;
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    // A second submit can arrive before React commits the disabled controls.
    if (inFlight.current || !policy || !timestamp) return;
    inFlight.current = true;
    const request = { policyVersion: policy.policy_version, timestamp };
    setPending(request);
    setUnconfirmed(false);
    try {
      const completion = onPreview(request.policyVersion, request.timestamp);
      if (completion && typeof completion.then === "function") await completion;
      if (inFlight.current) setPreviewedAt(request.timestamp);
    } catch {
      if (inFlight.current) setUnconfirmed(true);
    } finally {
      if (inFlight.current) {
        inFlight.current = false;
        setPending(null);
      }
    }
  };
  return <section className="m11-panel" aria-labelledby="policy-preview-title">
    <h1 id="policy-preview-title">政策預演</h1>
    <PolicyState state={policyState} />
    <p id="policy-preview-help">依目前已核准的政策讀取服務中斷規則；預演不會實際回收客戶。</p>
    <form onSubmit={submit} aria-describedby="policy-preview-help" aria-busy={!!pending}>
      <label>政策版本<input value={submitted?.policyVersion ?? policy?.policy_version ?? ""} readOnly aria-readonly="true" /></label>
      <label>評估時間（台北時間 UTC+08:00）
        <input type="datetime-local" step="1" value={asOf} disabled={!!pending}
          onChange={event => { if (!inFlight.current) setAsOf(event.target.value); }} required />
      </label>
      <button type="submit" disabled={!!pending || !policy || !timestamp}>預演（dry_run）</button>
    </form>
    {pending ? <p role="status">政策預演中…{submitted && `送出版本 ${submitted.policyVersion}，評估時間 ${submitted.timestamp}`}</p>
      : unconfirmed ? <p role="alert">無法確認預演結果，請核對政策版本與評估時間後再試。</p>
      : <Result state={state} policyVersion={policy?.policy_version} at={previewedAt} onConfirm={onConfirm} />}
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
    <dt>寬限、hold 與復訂</dt><dd>處理方式待核定（TBD），不以未聯絡天數判斷</dd>
    <dt>離職處理</dt><dd>{policy.departure_immediate ? "立即回 Pool" : "依排程評估"}</dd>
  </dl>;
}

function Result({ state, policyVersion, at, onConfirm }: {
  state: ViewState<PoolEvaluationResult>; policyVersion: string | undefined; at: string | null;
  onConfirm?: (policyVersion: string, asOf: string, customerIds: string[]) => Promise<void>;
}) {
  if (state.kind === "loading") return <p role="status">評估中…</p>;
  if (state.kind === "denied") return <p role="alert">沒有權限執行政策預演。{state.correlationId && ` 追蹤碼：${state.correlationId}`}</p>;
  if (state.kind === "error") {
    const { code, correlation_id: correlationId } = state.problem;
    const hint = code === "policy_not_approved"
      ? "：政策尚未核准，無法正式執行，只能預演。"
      : code === "future_as_of_not_allowed"
        ? "：正式回收不可使用未來時間，請改用模擬預演或有效基準時間。"
        : code === "restriction_unavailable"
          ? "：限制狀態暫時無法確認，已採保護阻擋，請稍後重試。"
          : "";
    return <p role="alert">{code}（{correlationId}）{hint}</p>;
  }
  if (state.kind === "empty") return <p>{state.message}</p>;
  if (state.kind === "processing") return <p role="status">處理中，收據：{state.receiptId}</p>;
  const result = state.value;
  if (!policyVersion) return <p role="status">目前無法讀取政策，已隱藏預演結果。</p>;
  if (result.policy_version !== policyVersion) {
    return <p role="status">預演結果與目前政策版本不符，請核對版本後重新預演。</p>;
  }
  return <>
    {state.kind === "stale" && <div role="status" className="m11-banner-stale"><p>{state.message}</p></div>}
    {state.kind === "conflict" && <div role="alert"><p>{state.message}</p></div>}
    {result.rule_status === "proposed" && <p role="note" className="m11-banner-proposed">
      未核定政策草案僅供模擬預演，不會執行正式移轉，也不產生獎金。
    </p>}
    <dl>
      <dt>預演政策版本</dt><dd>{result.policy_version}</dd>
      <dt>規則狀態</dt><dd>{result.rule_status === "approved" ? "已核准" : "待核定（僅供預演）"}</dd>
      <dt>評估人數</dt><dd>{result.evaluated_count}</dd>
      <dt>符合候選</dt><dd>{result.eligible_count}</dd>
      <dt>受限（不列入促銷）</dt><dd>{result.blocked_count}</dd>
    </dl>
    {!result.dry_run && <p role="status">已依核定政策回收 {result.eligible_count} 位客戶。原歸屬與歷史保留，不產生獎金。</p>}
    {Array.isArray(result.candidates) && result.candidates.length > 0 && <CandidateList candidates={result.candidates} />}
    {onConfirm && at && result.dry_run && result.rule_status === "approved" && result.eligible_count > 0 && Array.isArray(result.candidates) &&
      <ReturnForm key={result.evaluation_id} at={at} policyVersion={policyVersion} onConfirm={onConfirm}
        customers={result.candidates.filter((row) => row.outcome === "eligible").map((row) => row.customer_id)} />}
  </>;
}

function ReturnForm({ at, policyVersion, customers, onConfirm }: {
  at: string; policyVersion: string; customers: string[]; onConfirm: (policyVersion: string, asOf: string, customerIds: string[]) => Promise<void>;
}) {
  const [chosen, setChosen] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  if (Date.parse(at) > Date.now()) return <p role="status">未來時點只供模擬，不能確認回收。</p>;
  return <form aria-label="確認政策內回收" onSubmit={async (event) => {
    event.preventDefault();
    if (busy || !chosen.length || !confirmImpact({
      subject: `${chosen.length} 位客戶`, version: policyVersion, amount: "不涉及金額", effective: at, consequence: "主要維護回公司；送出時重新核對服務與限制，歷史保留",
    })) return;
    setBusy(true);
    try { await onConfirm(policyVersion, at, chosen); } finally { setBusy(false); }
  }}>
    <fieldset disabled={busy}><legend>確認政策內回收的客戶</legend>
      {customers.map((id) => <label key={id}><input type="checkbox" checked={chosen.includes(id)}
        onChange={(event) => setChosen(event.target.checked ? [...chosen, id] : chosen.filter((value) => value !== id))} /> {id}</label>)}</fieldset>
    <button type="submit" disabled={busy || !chosen.length}>確認政策內回收</button>
  </form>;
}

function CandidateList({ candidates }: { candidates: PoolEvaluationCandidate[] }) {
  return <div className="m11-table-scroll">
    <table className="m11-candidate-table">
      <caption>評估候選與中性原因明細（僅供追溯，模擬不移轉歸屬）</caption>
      <thead><tr>
        <th scope="col">客戶</th>
        <th scope="col">判定結果</th>
        <th scope="col">原因說明</th>
        <th scope="col">中斷起算</th>
      </tr></thead>
      <tbody>{candidates.map(candidate => (
        <tr key={candidate.customer_id}>
          <th scope="row">{candidate.customer_id}</th>
          <td>{OUTCOME_LABELS[candidate.outcome] ?? candidate.outcome}</td>
          <td>{REASON_LABELS[candidate.reason] ?? "未提供詳細原因"}</td>
          <td>{candidate.lapse_started_at ?? "—"}</td>
        </tr>
      ))}</tbody>
    </table>
  </div>;
}
