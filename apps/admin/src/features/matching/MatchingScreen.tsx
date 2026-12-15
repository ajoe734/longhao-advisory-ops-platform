import { useEffect, useRef, useState, type FormEvent } from "react";
import { ActionError, describe, type ScreenProps } from "../../screens/common";
import { StatePanel } from "../../shell/states";
import { fetchDevIdentities, idempotencyKey } from "../../shell/runtime";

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

type Action = "evaluate" | "request_clarification";
type Attempt = {
  kind: "unknown" | "changed";
  scope: string;
  action: Action;
  key: string;
  sent: string;
  version: number;
  evaluation: number | null;
  reference?: string;
  minimumVersion?: number;
};
type Page = { endpoint: string; run: number | null; attempt?: Attempt } & (
  | { kind: "loading" | "sending" | "check" }
  | { kind: "denied"; reference: string }
  | { kind: "failed"; reference: string; previous?: { at: string; content: string } }
  | { kind: "ready"; scope: string; view: MatchingView; at: string; error?: string }
);

// App remounts UI-08 on selection changes. Snapshot the mounted selection
// after commit, since another tab may have changed the shell's preference.
// This checks the selector only. The roster can still disagree with App.
function mountedKey() {
  return document.querySelector<HTMLSelectElement>(".identity select")?.value ?? null;
}

async function requestScope(key: string | null, endpoint: string, signal: AbortSignal) {
  const identities = await fetchDevIdentities(signal);
  const actor = identities?.find(row => row.key === key);
  if (!key || mountedKey() !== key
    || !actor?.actor_id || !actor.roles.includes("suitability_reviewer")) return null;
  return JSON.stringify(["portfolio-matching:v1", actor.actor_id, endpoint]);
}

// The v1 command contract fixes POST, the /evaluations suffix and the entire
// single-field JSON body. Never deserialize arbitrary URLs, headers or responses.
function readAttempt(scope: string): Attempt | undefined {
  const raw = sessionStorage.getItem(scope);
  if (raw === null) return;
  const row: Attempt = JSON.parse(raw);
  if (row.scope !== scope || !["unknown", "changed"].includes(row.kind)
    || !["evaluate", "request_clarification"].includes(row.action)
    || typeof row.key !== "string" || !/^portfolio-matching:[a-f0-9-]{36}$/.test(row.key)
    || !Number.isSafeInteger(row.version) || row.version < 1
    || !(row.evaluation === null || Number.isSafeInteger(row.evaluation) && row.evaluation > 0)
    || typeof row.sent !== "string" || !Number.isFinite(Date.parse(row.sent))
    || (row.minimumVersion !== undefined && (!Number.isSafeInteger(row.minimumVersion) || row.minimumVersion < row.version))
    || (row.reference !== undefined && typeof row.reference !== "string")) throw new Error("MATCHING_RECORD");
  return row;
}

function replaceAttempt(scope: string, before?: Attempt, after?: Attempt) {
  if (JSON.stringify(readAttempt(scope)) !== JSON.stringify(before)) throw new Error("MATCHING_CHANGED");
  if (after) sessionStorage.setItem(scope, JSON.stringify(after));
  else sessionStorage.removeItem(scope);
}

function minimumVersion(attempt: Attempt) {
  return attempt.minimumVersion ?? attempt.version;
}

// Only authorized current reads advance the floor. Historical views and
// replay receipts can legitimately be older than the latest workspace.
function observeCurrent(scope: string, version: number) {
  const attempt = readAttempt(scope);
  if (!attempt || version <= minimumVersion(attempt)) return attempt;
  const updated = { ...attempt, minimumVersion: version };
  replaceAttempt(scope, attempt, updated);
  return updated;
}

function canClarify(view: MatchingView) {
  return !view.stale && view.evaluation_version !== null && !view.clarification_requested
    && (view.state === "needs_review" || view.candidates.some(row => row.state === "needs_review"));
}

function reference(response: Response) {
  return response.headers.get("X-Correlation-Id") ?? `HTTP ${response.status}`;
}

function denied(response: Response) {
  return [401, 403, 404].includes(response.status);
}

async function readView(response: Response): Promise<MatchingView> {
  const data: MatchingView = await response.json();
  if (response.status !== 200 || !Number.isSafeInteger(data?.version) || data.version < 1
    || !Object.hasOwn(labels, data.state) || typeof data.stale !== "boolean"
    || typeof data.clarification_requested !== "boolean"
    || !(data.evaluation_version === null || Number.isSafeInteger(data.evaluation_version) && data.evaluation_version > 0)
    || !Array.isArray(data.candidates) || !Array.isArray(data.history)) throw new Error("INVALID_MATCHING_VIEW");
  return data;
}

function summary(view: MatchingView) {
  return `評估 ${view.evaluation_version ?? "尚未建立"} · ${view.rule_version ?? "尚無規則版"}`;
}

export function MatchingScreen({ fetcher }: Pick<ScreenProps, "fetcher">) {
  const identityKey = useRef<string | null>(null);
  useEffect(() => { identityKey.current = mountedKey(); }, [fetcher]);
  const [lookup, setLookup] = useState("");
  const [page, setPage] = useState<Page | null>(null);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), [fetcher]);

  function begin() {
    active.current?.abort();
    active.current = new AbortController();
    return active.current.signal;
  }

  const view = page?.kind === "ready" ? page.view : null;
  const requestedRun = page?.run ?? null;
  const attempt = page?.attempt;
  const status = attempt?.kind === "changed" && view && view.version > attempt.version
    && view.version >= minimumVersion(attempt) ? "compare" : attempt?.kind;
  const clarified = attempt?.action === "request_clarification" && view && view.version > attempt.version
    && view.evaluation_version === attempt.evaluation && view.clarification_requested;
  const editable = view && requestedRun === null && !attempt;
  const allowed = {
    evaluate: editable,
    request_clarification: editable && canClarify(view),
  };

  async function load(endpoint: string, run: number | null = null) {
    const signal = begin();
    const target = { endpoint, run,
      attempt: page?.endpoint === endpoint && page.run === run && attempt?.kind === "changed" ? attempt : undefined };
    const previous = page?.endpoint !== endpoint || page.run !== run ? undefined
      : page.kind === "ready" ? { at: page.at, content: `${summary(page.view)} · 舊結果已過期，不可供新申辦` }
      : page.kind === "failed" ? page.previous : undefined;
    setPage({ endpoint, run, kind: "loading" });
    try {
      const response = await fetcher(endpoint + (run === null ? "" : `?evaluation_version=${run}`), { signal, cache: "no-store" });
      if (signal.aborted) return;
      if (denied(response)) {
        setPage({ endpoint, run, kind: "denied", reference: reference(response) });
      } else if (!response.ok) {
        setPage({ ...target, kind: "failed", reference: reference(response), previous });
      } else {
        const data = await readView(response);
        if (signal.aborted) return;
        if (run !== null && data.evaluation_version !== run) throw new Error("WRONG_MATCHING_RUN");
        const scope = await requestScope(identityKey.current, endpoint, signal);
        if (signal.aborted) return;
        if (!scope) {
          setPage({ endpoint, run, kind: "denied", reference: "MATCHING_IDENTITY" });
          return;
        }
        setPage({ endpoint, run, scope, attempt: run === null ? observeCurrent(scope, data.version) : undefined,
          kind: "ready", view: data, at: new Date().toISOString() });
      }
    } catch {
      if (!signal.aborted) setPage({ ...target, kind: "failed", reference: "MATCHING_READ", previous });
    }
  }

  function lookupCustomer(event: FormEvent) {
    event.preventDefault();
    const id = lookup.trim().toLowerCase();
    if (id) void load(`/api/v1/customers/${encodeURIComponent(id)}/portfolio-matching`);
  }

  // Ignore a second click from the same render once begin() replaces its signal.
  const renderedSignal = active.current?.signal;
  async function command(action: Action, replay?: Attempt) {
    if (page?.kind !== "ready" || page.run !== null || renderedSignal?.aborted) return;
    if (replay ? replay !== attempt || replay.kind !== "unknown" : !allowed[action]) return;
    const { endpoint, view, scope } = page;
    const signal = begin();
    let request: Attempt = replay ?? {
      scope, kind: "unknown", action, key: idempotencyKey("portfolio-matching"), sent: new Date().toISOString(),
      version: view.version, evaluation: view.evaluation_version,
    };
    const target = { endpoint, run: null };
    setPage({ ...target, kind: "sending" });
    try {
      if (replay) {
        // Replay can execute a never-received request. Require explicit intent
        // and a fresh authorized read of the original target before that POST.
        const current = await fetcher(endpoint, { signal, cache: "no-store" });
        if (signal.aborted) return;
        if (denied(current)) {
          setPage({ ...target, kind: "denied", reference: reference(current) });
          return;
        }
        const latest = await readView(current);
        if (latest.version < minimumVersion(replay)) throw new Error("MATCHING_STALE");
        const verified = await requestScope(identityKey.current, endpoint, signal);
        if (signal.aborted) return;
        if (verified !== scope) {
          setPage({ ...target, kind: "denied", reference: "MATCHING_IDENTITY" });
          return;
        }
        request = { ...replay, minimumVersion: latest.version };
      }
      replaceAttempt(scope, replay, request);
    } catch {
      if (!signal.aborted) setPage({ ...target, kind: "failed", reference: "MATCHING_RECOVERY" });
      return;
    }
    try {
      const response = await fetcher(endpoint + "/evaluations", {
        method: "POST", signal,
        headers: { "Content-Type": "application/json", "If-Match": `"${request.version}"`,
          "Idempotency-Key": request.key },
        body: JSON.stringify({ action: request.action }),
      });
      if (signal.aborted) return;
      if (response.status === 412) {
        const changed: Attempt = { ...request, kind: "changed", reference: reference(response) };
        replaceAttempt(scope, request, changed);
        setPage({ ...target, kind: "check", attempt: changed });
        return;
      }
      if (denied(response)) {
        if (!replay) {
          try { replaceAttempt(scope, request); } catch { /* Keep the view denied even if storage is unavailable. */ }
        }
        setPage({ ...target, kind: "denied", reference: reference(response) });
        return;
      }
      if (!replay && [400, 409, 422, 428, 429].includes(response.status)) {
        const problem = await response.json().catch(() => null);
        if (signal.aborted) return;
        replaceAttempt(scope, request);
        setPage({ ...page, error: problem?.code ? describe({ problem }) : `請核對資料後再操作（${reference(response)}）` });
        return;
      }
      if (response.ok) {
        const data = await readView(response);
        if (signal.aborted) return;
        if (data.version < request.version || (replay && !["true", "false"].includes(
          response.headers.get("Idempotency-Replayed") ?? ""))) throw new Error("MATCHING_RECEIPT");
        replaceAttempt(scope, request);
        // A receipt may be older than the currently displayed evaluation.
        if (replay) await load(endpoint);
        else setPage({ ...target, scope, kind: "ready", view: data, at: new Date().toISOString() });
        return;
      }
    } catch {
      if (signal.aborted) return;
      // A dropped response, including an unreadable 200, cannot prove the write failed.
    }
    setPage({ ...target, kind: "check", attempt: request });
  }

  const refresh = () => { if (page) void load(page.endpoint, page.run); };
  const checking = page?.kind === "check" || page?.kind === "ready";
  return <section className="panel" aria-labelledby="matching-title">
    <h3 id="matching-title">投資屬性與模型組合匹配</h3>
    <form className="lookup" onSubmit={lookupCustomer}>
      <label>客戶 ID<input required type="text" value={lookup}
        onChange={(event) => setLookup(event.target.value)} /></label>
      <button type="submit">查詢</button>
    </form>
    {page?.kind === "loading" && <StatePanel kind="loading" title="載入評估中" />}
    {page?.kind === "sending" && <p role="status">送出中，請勿重送。</p>}
    {page?.kind === "denied" && <StatePanel kind="denied" title="無權限或找不到評估" reference={page.reference} />}
    {page?.kind === "failed" && <StatePanel kind="failed" title="暫時無法評估" reference={page.reference}
      previous={page.previous} retry={refresh} />}
    {attempt && status === "unknown" && <StatePanel kind="unknown" request={attempt.key}
      sent={timestamp(attempt.sent)} owner="適合度授權人員" query={checking && !clarified ? refresh : undefined}
      last={page.kind === "ready" ? timestamp(page.at) : page.kind === "failed" ? "查詢失敗" : "尚未查詢"}
      guidance={`${attempt.action === "evaluate" ? "重新評估" : "請求釐清"}送出時為版本 ${attempt.version}，請查詢目前評估。`} />}
    {attempt && status === "changed" && <p role="alert">
      匹配版本衝突（412），送出版本 {attempt.version}。請重新載入並核對新版。參考代碼 {attempt.reference}
    </p>}
    {checking && (status !== "unknown" || clarified) && <button onClick={refresh}>重新整理</button>}
    {page?.kind === "ready" && view && <>
      <ActionError error={page.error ?? null} />
      {attempt && status === "unknown" && <>
        <p role="status">原客戶 {decodeURIComponent(page.endpoint.split("/")[4] ?? "")}。
          {(view.evaluation_version ?? 0) > (attempt.evaluation ?? 0) && "已查到較新的評估。"}
          目前資料無法確認原請求結果。若原請求未送達，重播將執行原操作。</p>
        <button disabled={view.version < minimumVersion(attempt)}
          onClick={() => void command(attempt.action, attempt)}>以原鍵重播</button>
      </>}
      {attempt && status === "compare" && <StatePanel kind="changed" viewed={String(attempt.version)} current={String(view.version)}
        differences={<>
          <p>版本衝突（412）· {attempt.reference}
            原評估 {attempt.evaluation ?? "尚未建立"} → {summary(view)} · {view.clarification_requested ? "已登記釐清" : "未登記釐清"}</p>
          <button onClick={() => {
            try {
              replaceAttempt(page.scope, attempt);
            } catch {
              refresh();
              return;
            }
            setPage({ ...page, attempt: undefined });
          }}>已核對最新版本</button>
        </>} />}
      <h4>{requestedRun !== null ? "歷史評估 · 唯讀" : view.stale ? "結果已過期"
        : view.reason === "source_unavailable" ? "暫時無法評估"
        : view.state === "no_match" ? "目前無可提供的合適組合" : labels[view.state]}</h4>
      <p role="status">{reasons[view.reason] ?? view.reason}</p>
      {(view.stale || requestedRun !== null) && <p>此結果不可供新申辦，請先核對目前評估。</p>}
      {view.evaluated_at && <p>評估 {view.evaluation_version} · {timestamp(view.evaluated_at)} · {view.rule_version}</p>}
      {view.assessment_ref && <p>適合度評估 {view.assessment_ref} · Profile 版本 {view.profile_version}</p>}
      {requestedRun === null && <div className="actions">
        <button disabled={!allowed.evaluate} onClick={() => void command("evaluate")}>重新評估</button>
        <button disabled={!allowed.request_clarification} onClick={() => void command("request_clarification")}>請求釐清</button>
      </div>}
      {view.clarification_requested && <p>已登記釐清，補齊來源後可重新評估。</p>}
      {view.candidates.length > 0 && <table>
        <caption>模型組合比較{(view.stale || requestedRun !== null) && "（當時結果，僅供查閱）"}</caption>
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
        <button disabled={requestedRun === null} onClick={() => void load(page.endpoint)}>回目前版本</button>
        <ul>{view.history.map((run) => <li key={run.evaluation_version}>
          <button disabled={requestedRun === run.evaluation_version}
            onClick={() => void load(page.endpoint, run.evaluation_version)}>
            第 {run.evaluation_version} 次 · {labels[run.state]} · {timestamp(run.evaluated_at)}
          </button>
        </li>)}</ul>
      </div>}
      {view.cohort && <MatchingMetrics key={`${page.endpoint}:${requestedRun}:${view.version}:${view.cohort}`}
        fetcher={fetcher} cohort={view.cohort} />}
    </>}
  </section>;
}

function MatchingMetrics({ fetcher, cohort }: { fetcher: typeof fetch; cohort: string }) {
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetcher(`/api/v1/portfolio-matching/metrics?cohort=${encodeURIComponent(cohort)}`, { signal: controller.signal })
      .then(response => {
        if (!response.ok) throw new Error("METRICS_UNAVAILABLE");
        return response.json();
      })
      .then(data => { if (!controller.signal.aborted) setMetrics(data); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [cohort, fetcher]);
  if (failed) return <p role="alert">暫時無法取得匹配統計。</p>;
  return metrics && <div>
    <h4>匹配與訂閱 · {cohort}</h4>
    <p>合資格匹配率 {percentage(metrics.match_rate)}（{metrics.matched_members}／{metrics.evaluated_members}）</p>
    <p>推薦接受率 {percentage(metrics.acceptance_rate)}（{metrics.subscribed_portfolios}／{metrics.recommended_portfolios}）</p>
  </div>;
}
