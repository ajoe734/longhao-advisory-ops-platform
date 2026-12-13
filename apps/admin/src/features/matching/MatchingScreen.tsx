import { useEffect, useState, type FormEvent } from "react";
import { ActionError, describe, type ScreenProps } from "../../screens/common";
import { idempotencyKey } from "../../shell/runtime";

type MatchingState = "eligible" | "needs_review" | "excluded" | "no_match";

interface MatchingRun {
  evaluation_version: number;
  evaluated_at: string;
  state: MatchingState;
  rule_version: string;
}

interface Candidate {
  portfolio_ref: string;
  listing_version: number;
  name: string;
  market: string;
  risk_level: string;
  risk_as_of: string;
  description_version: string;
  description: string;
  state: MatchingState;
  reason: string;
  offer: {
    offer_version: string;
    service_name: string;
    term_months: number;
    amount: string;
    currency: string;
    billing_interval: string;
  } | null;
}

interface MatchingView {
  version: number;
  evaluation_version: number | null;
  evaluated_at: string | null;
  rule_version: string | null;
  profile_version: string | null;
  assessment_ref: string | null;
  cohort: string | null;
  state: MatchingState;
  reason: string;
  stale: boolean;
  clarification_requested: boolean;
  candidates: Candidate[];
  history: MatchingRun[];
}

interface Metrics {
  evaluated_members: number;
  matched_members: number;
  recommended_portfolios: number;
  subscribed_portfolios: number;
  match_rate: number | null;
  acceptance_rate: number | null;
}

const labels: Record<MatchingState, string> = {
  eligible: "符合資格", needs_review: "需釐清", no_match: "無匹配", excluded: "已排除",
};
const reasons: Record<string, string> = {
  evaluation_pending: "尚未評估",
  evaluation_stale: "來源已更新，請重新評估",
  profile_incomplete: "適合度尚未確認或缺少授權的屬性",
  profile_expired_or_incomplete: "投資屬性已到期或資料不足",
  suitability_denied: "適合度未通過，停止推薦",
  source_unavailable: "型錄或固定方案來源暫不可用",
  ambiguous_listing: "型錄存在衝突版本",
  listing_unavailable: "型錄未開放新訂閱",
  risk_snapshot_unavailable: "風險資料不足或已到期",
  market_restricted: "市場受限制",
  risk_outside_profile: "超出有效風險範圍",
  fixed_offer_unavailable: "固定方案或上架版本待確認",
  qualification_required: "尚未具備方案資格",
  service_not_assessed: "適合度尚未涵蓋該服務",
  meets_versioned_rules: "符合目前規則",
  eligible_listings: "已有符合資格的既有模型組合",
  clarification_required: "請釐清缺件，補齊後重新評估",
  no_eligible_listing: "目前沒有可推薦的組合",
};
const intervalLabels: Record<string, string> = { year: "年繳", month: "月繳", one_time: "單次" };
const riskLabels: Record<string, string> = { low: "低", moderate: "中", high: "高", very_high: "很高" };
const timestamp = (value: string) => new Date(value).toLocaleString("zh-TW");
const percentage = (value: number | null) => value === null ? "不可計算" : new Intl.NumberFormat("zh-TW", {
  style: "percent", maximumFractionDigits: 1,
}).format(value);

async function readResponse<T>(response: Response): Promise<T> {
  const body = await response.json();
  if (!response.ok) throw { problem: body };
  return body as T;
}

export function MatchingScreen({ fetcher }: Pick<ScreenProps, "fetcher">) {
  const [lookup, setLookup] = useState("");
  const [customerId, setCustomerId] = useState("");
  const [requestedRun, setRequestedRun] = useState<number | null>(null);
  const [view, setView] = useState<MatchingView | null>(null);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [mutating, setMutating] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const endpoint = customerId ? `/api/v1/customers/${encodeURIComponent(customerId)}/portfolio-matching` : "";

  useEffect(() => {
    if (!endpoint) return;
    const controller = new AbortController();
    const query = requestedRun === null ? "" : `?evaluation_version=${requestedRun}`;
    setLoading(true);
    setError(null);
    setView(null);
    fetcher(endpoint + query, { signal: controller.signal }).then(readResponse<MatchingView>)
      .then((data) => { if (!controller.signal.aborted) setView(data); })
      .catch((failure) => { if (!controller.signal.aborted) setError(describe(failure)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [endpoint, fetcher, refresh, requestedRun]);

  const cohort = view?.cohort;
  useEffect(() => {
    setMetrics(null);
    if (!cohort) return;
    const controller = new AbortController();
    fetcher(`/api/v1/portfolio-matching/metrics?cohort=${encodeURIComponent(cohort)}`, { signal: controller.signal })
      .then(readResponse<Metrics>)
      .then((data) => { if (!controller.signal.aborted) setMetrics(data); })
      .catch((failure) => { if (!controller.signal.aborted) setError(describe(failure)); });
    return () => controller.abort();
  }, [cohort, fetcher, view?.version]);

  function lookupCustomer(event: FormEvent) {
    event.preventDefault();
    setRequestedRun(null);
    setCustomerId(lookup.trim());
    setRefresh((value) => value + 1);
  }

  async function command(action: "evaluate" | "request_clarification") {
    if (!view || !endpoint || mutating || requestedRun !== null) return;
    setMutating(true);
    setError(null);
    try {
      const response = await fetcher(endpoint + "/evaluations", {
        method: "POST",
        headers: { "Content-Type": "application/json", "If-Match": `"${view.version}"`,
          "Idempotency-Key": idempotencyKey("portfolio-matching") },
        body: JSON.stringify({ action }),
      });
      if (response.status === 401 || response.status === 403) setView(null);
      setView(await readResponse<MatchingView>(response));
    } catch (failure) {
      setError(describe(failure));
    } finally {
      setMutating(false);
    }
  }

  return <section className="panel" aria-labelledby="matching-title">
    <h3 id="matching-title">投資屬性與模型組合匹配</h3>
    <form className="lookup" onSubmit={lookupCustomer}>
      <label>客戶 ID<input required type="text" value={lookup}
        onChange={(event) => setLookup(event.target.value)} /></label>
      <button type="submit" disabled={mutating}>查詢</button>
    </form>
    <ActionError error={error} />
    {loading && <p role="status">載入評估中</p>}
    {endpoint && <button disabled={loading || mutating} onClick={() => setRefresh((value) => value + 1)}>重新整理</button>}
    {view && <>
      <h4>{labels[view.state]}</h4>
      <p role="status">{reasons[view.reason] ?? view.reason}</p>
      {view.evaluated_at && <p>評估 {view.evaluation_version} · {timestamp(view.evaluated_at)} · {view.rule_version}</p>}
      {view.assessment_ref && <p>適合度評估 {view.assessment_ref} · Profile 版本 {view.profile_version}</p>}
      {requestedRun === null && <div className="actions">
        <button disabled={mutating} onClick={() => void command("evaluate")}>重新評估</button>
        <button disabled={mutating || view.stale || (view.state !== "needs_review" && !view.candidates.some((row) => row.state === "needs_review"))
          || !view.evaluation_version
          || view.clarification_requested} onClick={() => void command("request_clarification")}>請求釐清</button>
      </div>}
      {view.clarification_requested && <p>已登記釐清，補齊來源後可重新評估。</p>}
      {view.candidates.length > 0 && <table>
        <caption>模型組合比較</caption>
        <thead><tr><th>組合與核准說明</th><th>市場／風險</th><th>狀態／原因</th><th>固定方案</th></tr></thead>
        <tbody>{view.candidates.map((row) => <tr key={row.portfolio_ref}>
          <td><strong>{row.name}</strong><div>{row.description}</div>
            <small>上架版 {row.listing_version} · 說明版 {row.description_version}</small></td>
          <td>{row.market}／{riskLabels[row.risk_level] ?? row.risk_level}<div>{timestamp(row.risk_as_of)}</div></td>
          <td>{labels[row.state]} · {reasons[row.reason] ?? row.reason}</td>
          <td>{row.offer ? <>{row.offer.service_name}<div>{row.offer.currency} {row.offer.amount} · {
            intervalLabels[row.offer.billing_interval]}</div><small>{row.offer.term_months} 個月 · {
            row.offer.offer_version}</small></> : "—"}</td>
        </tr>)}</tbody>
      </table>}
      {view.history.length > 0 && <div>
        <h4>歷次評估</h4>
        <button disabled={mutating || requestedRun === null} onClick={() => setRequestedRun(null)}>回目前版本</button>
        <ul>{view.history.map((run) => <li key={run.evaluation_version}>
          <button disabled={mutating || requestedRun === run.evaluation_version}
            onClick={() => setRequestedRun(run.evaluation_version)}>
            第 {run.evaluation_version} 次 · {labels[run.state]} · {timestamp(run.evaluated_at)}
          </button>
        </li>)}</ul>
      </div>}
      {metrics && <div>
        <h4>匹配與訂閱 · {cohort}</h4>
        <p>合資格匹配率 {percentage(metrics.match_rate)}（{metrics.matched_members}／{metrics.evaluated_members}）</p>
        <p>推薦接受率 {percentage(metrics.acceptance_rate)}（{metrics.subscribed_portfolios}／{metrics.recommended_portfolios}）</p>
      </div>}
    </>}
  </section>;
}
