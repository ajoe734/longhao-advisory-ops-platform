import { useEffect, useState, type FormEvent } from "react";
import "./analytics.css";

type Mode = "module_data" | "mock_reconciliation";
type Amount = string | null;
type Filters = { period_start: string; period_end: string; mode: Mode };
type Period = { start: string; end: string; timezone: string; as_of: string };
type Envelope = { period: Period; mode: Mode; metric_version: string };
type Summary = { state: string; value: Amount; numerator: Amount; denominator: Amount; observations: number | null; pending: number | null; gaps: string[] };
type Metric = Summary & {
  id: string; title: string; source: string; formula: string; denominator_label: string;
  unit: "ratio" | "minutes" | "TWD"; source_version: string | null; can_drill: boolean;
  groups: (Summary & { key: string })[];
};
type Metrics = Envelope & { metrics: Metric[]; can_view_economics: boolean };
type Source = { module: string; resource: string; id: string; at: string; version: string; link: string | null };
type Selection = { metric: Metric; group?: string; offset: number };
type RecordPage = Envelope & {
  metric: string; source_version: string;
  records: { id: string; at: string; numerator: Amount; denominator: Amount; group: string | null; state: string; sources: Source[] }[];
  gaps: string[]; total: number; next_offset: number | null;
};
type Chain = { id: string; flows: Record<string, Amount>; costs: Record<string, Amount>; total_cost: Amount; contribution: Amount };
type Economics = Envelope & {
  currency: string | null; policy_state: string; close_state: string | null; state: string; gaps: string[];
  consolidated: Record<string, Amount>; chains: Chain[];
  cost_totals: Record<string, Amount>; total_cost: Amount; contribution: Amount;
  entries: { kind: string; chain: string | null; amount: string; source: Source }[];
  allocations: { category: string; source_cost: string; shares: { chain: string; amount: string; weight: number }[]; source: Source }[];
};
type Load<T> = { kind: "loading" } | { kind: "error"; message: string } | { kind: "ready"; value: T };

/** A child response is only safe to render once it is pinned to the exact snapshot (period/mode/
 * metric_version, and for drill-downs the metric id/source_version) that the parent summary and the
 * request itself named — a backend that silently answers for a different snapshot must be rejected
 * rather than mixed into the current view. */
function snapshotMismatch(
  expected: { period_start: string; period_end: string; mode: Mode; metric_version?: string; as_of?: string },
  actual: Envelope,
): string | null {
  if (actual.mode !== expected.mode || actual.period.start !== expected.period_start || actual.period.end !== expected.period_end) {
    return "回傳資料與目前篩選不一致，請重新查詢。";
  }
  if (expected.metric_version !== undefined && actual.metric_version !== expected.metric_version) {
    return "回傳資料的指標口徑版本已變更，請重新查詢。";
  }
  if (expected.as_of !== undefined && actual.period.as_of !== expected.as_of) {
    return "回傳資料的快照時間與目前查詢不一致，請重新查詢。";
  }
  return null;
}

/** `state` is the authoritative completeness signal; a value field must never be trusted once the
 * state says the number is unavailable, restricted or still segmented by group. */
function trusted<T>(state: string, value: T | null): T | null {
  return state === "complete" || state === "partial" ? value : null;
}

type Group = Summary & { key: string };

/** A grouped metric's own groups are slices of the same underlying metric, not independent facts:
 * (a) if the parent itself is a hard failure (unavailable/restricted) a group that still claims
 * "complete" shares the same declared-incomplete data and must not render a confident number, and
 * (b) for a TWD (cost) metric specifically, `metric()`'s own per-row samples have no category-
 * completeness check of their own (unlike `economics()`), so a same-snapshot, already-authorized
 * service-economics response that never allocated a required cost category is the only signal
 * available — without touching the backend — that a "complete" cost group is actually short a
 * category. A revenue-only gap must never trigger this: it is gated on `missingCostCategories`,
 * which is derived purely from the cost `allocations` list, never from revenue/ledger fields. */
function groupCompleteness(metric: Metric, group: Group, missingCostCategories: string[]): { state: string; gaps: string[] } {
  if (metric.state === "unavailable" || metric.state === "restricted") {
    return { state: "unavailable", gaps: group.gaps.length > 0 ? group.gaps : metric.gaps };
  }
  if (metric.unit === "TWD" && group.state === "complete" && missingCostCategories.length > 0) {
    return { state: "unavailable", gaps: ["五類必要成本尚未完整歸集。"] };
  }
  return { state: group.state, gaps: group.gaps };
}

/** Mirrors `Period.contains` (domain.py) and the `sources` filter in `records()` (service.py):
 * a record must fall inside the queried Taipei half-open period and not be later than the
 * snapshot; a source reference is only checked against the snapshot, since a legitimate source
 * may predate the period it is cited from. */
function withinPeriod(at: string, period: Period): boolean {
  const date = new Date(at);
  if (Number.isNaN(date.getTime()) || date > new Date(period.as_of)) return false;
  const localDate = new Intl.DateTimeFormat("en-CA", { timeZone: period.timezone, year: "numeric", month: "2-digit", day: "2-digit" }).format(date);
  return period.start <= localDate && localDate < period.end;
}
function notAfterSnapshot(at: string, asOf: string): boolean {
  const date = new Date(at);
  return !Number.isNaN(date.getTime()) && date <= new Date(asOf);
}
function recordMatchesSnapshot(record: RecordPage["records"][number], period: Period): boolean {
  return withinPeriod(record.at, period) && record.sources.every((source) => notAfterSnapshot(source.at, period.as_of));
}

/** A trusted "partial" number is real but not final: for a ratio/time metric it is disclosed as
 * observation-only, for a cost (TWD) figure it is an estimate pending the samples still missing.
 * Parent rows and their groups share this same judgment so a group's own completeness is never
 * silently flattened into its parent's (a "segmented" parent can still have a "partial" group). */
function completenessNote(state: string, unit?: Metric["unit"]): string | null {
  return state === "partial" ? (unit === "TWD" ? "暫估" : "僅供觀察") : null;
}

const labels: Record<string, string> = {
  complete: "完整", partial: "含未完成樣本", unavailable: "不可計算", restricted: "權限不足", segmented: "依分層呈現",
  pending: "待結果", observed: "已納入", excluded: "已排除", diagnostic: "來源觀測",
};
const flowLabels: Record<string, string> = {
  receivable: "應收", collected: "實收", settled: "實際入帳", psp_fee: "金流手續費", prepaid: "預收",
  recognized: "已認列收入", refunded: "已退款", commission_paid: "已發佣金",
};
const costLabels: Record<string, string> = { shared_research: "共用研究", ai: "AI", data: "資料", labor: "人工", fulfilment: "履約" };
const chainLabels: Record<string, string> = { online_model: "線上訂閱", standard_advisory: "標準會員", guided_member: "親帶會員" };
const number = new Intl.NumberFormat("zh-TW", { maximumFractionDigits: 6 });
const percentage = new Intl.NumberFormat("zh-TW", { style: "percent", maximumFractionDigits: 2 });
const time = new Intl.DateTimeFormat("zh-TW", { timeZone: "Asia/Taipei", dateStyle: "short", timeStyle: "medium" });

function initialFilters(): Filters {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Taipei", year: "numeric", month: "numeric" }).formatToParts();
  const year = Number(parts.find(({ type }) => type === "year")?.value);
  const month = Number(parts.find(({ type }) => type === "month")?.value);
  return {
    period_start: new Date(Date.UTC(year, month - 1, 1)).toISOString().slice(0, 10),
    period_end: new Date(Date.UTC(year, month, 1)).toISOString().slice(0, 10),
    mode: "module_data",
  };
}

function amount(value: Amount | undefined, unit?: Metric["unit"]): string {
  if (value == null) return "—";
  if (unit === "ratio") return percentage.format(Number(value));
  return number.format(Number(value)) + (unit === "minutes" ? " 分鐘" : unit === "TWD" ? " 元" : "");
}

function apiPath(path: string, filters: Filters, options: Record<string, string> = {}) {
  return "/api/v1/analytics/" + path + "?" + new URLSearchParams({ ...filters, ...options });
}

function useAnalytics<T>(fetcher: typeof fetch, path: string | null, retry: number, validate?: (value: T) => string | null): Load<T> {
  const [result, setResult] = useState<{ path: string; fetcher: typeof fetch; retry: number; state: Load<T> }>();
  useEffect(() => {
    if (path === null) return;
    const requestPath = path;
    const request = new AbortController();
    async function load() {
      try {
        const response = await fetcher(requestPath, { signal: request.signal, headers: { Accept: "application/json" } });
        const body = await response.json();
        if (!response.ok) throw new Error(response.status === 403 ? "目前身分無權查看此資料。"
          : typeof body.detail === "string" ? body.detail : "無法載入經營分析。");
        const mismatch = validate?.(body as T);
        if (mismatch) throw new Error(mismatch);
        if (!request.signal.aborted) setResult({ path: requestPath, fetcher, retry, state: { kind: "ready", value: body as T } });
      } catch (error) {
        if (!request.signal.aborted) setResult({ path: requestPath, fetcher, retry, state: { kind: "error",
          message: error instanceof Error ? error.message : "無法載入經營分析。" } });
      }
    }
    void load();
    return () => request.abort();
  }, [fetcher, path, retry]);
  return result?.path === path && result.fetcher === fetcher && result.retry === retry ? result.state : { kind: "loading" };
}

function Status<T>({ result, onRetry }: { result: Load<T>; onRetry: () => void }) {
  if (result.kind === "loading") return <p role="status">載入中…</p>;
  if (result.kind === "error") return <div role="alert"><p>{result.message}</p><button type="button" onClick={onRetry}>重試</button></div>;
  return null;
}

function Gaps({ gaps }: { gaps: string[] }) {
  return gaps.length > 0 ? <ul>{gaps.map((gap) => <li key={gap}>{gap}</li>)}</ul> : null;
}

function SourceRef({ source }: { source: Source }) {
  return <>{source.module} {source.resource}{" "}
    {source.link ? <a href={"#" + source.link}>{source.id}</a> : <code>{source.id}</code>}
    {" · "}{time.format(new Date(source.at))}{" · "}{source.version}</>;
}

function DrillRecords({ fetcher, filters, envelope, selected, onSelect }: {
  fetcher: typeof fetch; filters: Filters; envelope: Envelope; selected: Selection; onSelect: (selection: Selection | null) => void;
}) {
  const [retry, setRetry] = useState(0);
  const options: Record<string, string> = { as_of: envelope.period.as_of, offset: String(selected.offset) };
  if (selected.group) options.group = selected.group;
  const query = apiPath("metrics/" + encodeURIComponent(selected.metric.id) + "/records", filters, options);
  const result = useAnalytics<RecordPage>(fetcher, query, retry, (value) =>
    snapshotMismatch({ period_start: filters.period_start, period_end: filters.period_end, mode: filters.mode,
      metric_version: envelope.metric_version, as_of: envelope.period.as_of }, value)
    ?? (value.metric !== selected.metric.id || value.source_version !== selected.metric.source_version
      ? "回傳資料的來源版本與目前指標不一致，請重新查詢。" : null)
    // A drill into one group must never render another group's records, even when the snapshot,
    // metric id and source version all line up — the backend is expected to scope `records` by
    // `group` itself, but a stale cache or a future backend bug must not reach the screen either.
    ?? (selected.group !== undefined && value.records.some((record) => record.group !== selected.group)
      ? "回傳資料的分層與目前查詢的分層不一致，請重新查詢。" : null)
    // The envelope (period/mode/metric_version/metric/source_version) lining up is not enough on
    // its own: a record or one of its sources can still be timed outside the period/snapshot the
    // response itself claims to answer for (e.g. a stale snapshot's records spliced into an
    // otherwise-correct envelope). Reject per-record, matching the backend's own Period.contains
    // and source-at-snapshot rules instead of trusting the envelope alone.
    ?? (value.records.some((record) => !recordMatchesSnapshot(record, envelope.period))
      ? "回傳資料含不屬於目前查詢期間或快照的紀錄，請重新查詢。" : null));
  return <section className="analytics-drill" aria-label="指標來源紀錄">
    <h4>{selected.metric.title}來源紀錄{selected.group && " · " + selected.group}</h4>
    <button type="button" onClick={() => onSelect(null)}>收合來源紀錄</button>
    <Status result={result} onRetry={() => setRetry(retry + 1)} />
    {result.kind === "ready" && <>
      <Gaps gaps={result.value.gaps} />
      {result.value.total === 0 ? <p>這個期間沒有可檢視的來源紀錄。</p> :
        <div className="analytics-table"><table>
          <thead><tr><th scope="col">時間</th><th scope="col">狀態</th><th scope="col">分子 / 分母</th><th scope="col">來源識別、時間、版本</th></tr></thead>
          <tbody>{result.value.records.map((record) => <tr key={record.id}>
            <td>{time.format(new Date(record.at))}</td><td>{labels[record.state] ?? record.state}</td>
            <td>{amount(record.numerator)} / {amount(record.denominator)}</td>
            <td><ul>{record.sources.map((source) => <li key={source.resource + source.id}><SourceRef source={source} /></li>)}</ul></td>
          </tr>)}</tbody>
        </table></div>}
      <div className="analytics-controls">
        <button type="button" disabled={selected.offset === 0} onClick={() => onSelect({ ...selected, offset: Math.max(0, selected.offset - 20) })}>上一頁</button>
        <span>共 {result.value.total} 筆授權紀錄</span>
        <button type="button" disabled={result.value.next_offset === null} onClick={() => {
          if (result.value.next_offset !== null) onSelect({ ...selected, offset: result.value.next_offset });
        }}>下一頁</button>
      </div>
    </>}
  </section>;
}

function MetricRows({ data, missingCostCategories, onSelect }: {
  data: Metrics; missingCostCategories: string[]; onSelect: (selection: Selection) => void;
}) {
  return <div className="analytics-table"><table>
    <caption>指標與分母</caption>
    <thead><tr><th scope="col">指標</th><th scope="col">值與樣本</th><th scope="col">來源與完整性</th></tr></thead>
    <tbody>{data.metrics.map((metric) => {
      const metricNote = completenessNote(metric.state, metric.unit);
      return <tr key={metric.id}>
      <th scope="row"><strong>{metric.title}</strong><small>{metric.formula}</small></th>
      <td>
        <strong>{trusted(metric.state, metric.value) === null ? labels[metric.state] : amount(metric.value, metric.unit)}</strong>
        {metricNote && <small>（{metricNote}）</small>}
        {metric.observations !== null && <small>分母：{metric.denominator_label} {amount(metric.denominator)} · 觀測 {metric.observations} · 待結果 {metric.pending}</small>}
        {metric.groups.length > 0 && <ul>{metric.groups.map((group) => {
          const effective = groupCompleteness(metric, group, missingCostCategories);
          const groupNote = completenessNote(effective.state, metric.unit);
          return <li key={group.key}>
            {group.key} · <strong>{trusted(effective.state, group.value) === null ? labels[effective.state] : amount(group.value, metric.unit)}</strong>
            {groupNote && <small>（{groupNote}）</small>}
            {" · "}分母 {amount(group.denominator)}
            {group.observations !== null && <small>觀測 {group.observations} · 待結果 {group.pending}</small>}
            <Gaps gaps={effective.gaps} />
            {metric.can_drill && <> <button type="button" onClick={() => onSelect({ metric, group: group.key, offset: 0 })}>查看分層來源</button></>}
          </li>;
        })}</ul>}
      </td>
      <td><strong>{labels[metric.state]}</strong><small>{metric.source}{metric.source_version && " · " + metric.source_version}</small>
        <Gaps gaps={metric.gaps} />
        {metric.can_drill && <button type="button" onClick={() => onSelect({ metric, offset: 0 })}>查看{metric.title}來源</button>}
      </td>
    </tr>;
    })}</tbody>
  </table></div>;
}

function ServiceEconomics({ result, onRetry }: { result: Load<Economics>; onRetry: () => void }) {
  if (result.kind !== "ready") return <Status result={result} onRetry={onRetry} />;
  const data = result.value;
  return <section className="analytics-economics">
    <h3>三條服務鏈的收入與成本</h3>
    <p>幣別 {data.currency ?? "待確認"} · 關帳 {data.close_state === "mock_closed" ? "合成已關帳" : data.close_state === "synthetic_cost_statement" ? "合成成本清冊，尚未關帳" : data.close_state === "closed" ? "已關帳" : "待來源確認"} · 制度 {data.policy_state} · {labels[data.state]}</p>
    <Gaps gaps={data.gaps} />
    <div className="analytics-table"><table>
      <thead><tr><th scope="col">項目</th><th scope="col">全體</th>
        {data.chains.map((chain) => <th scope="col" key={chain.id}>{chainLabels[chain.id]}</th>)}</tr></thead>
      <tbody>
        {Object.entries(flowLabels).map(([key, label]) => <tr key={key}>
          <th scope="row">{label}</th><td>{amount(data.consolidated[key])}</td>
          {data.chains.map((chain) => <td key={chain.id}>{amount(chain.flows[key])}</td>)}
        </tr>)}
        {Object.entries(costLabels).map(([key, label]) => <tr key={key}>
          <th scope="row">{label}</th><td>{amount(trusted(data.state, data.cost_totals[key]))}</td>
          {data.chains.map((chain) => <td key={chain.id}>{amount(trusted(data.state, chain.costs[key]))}</td>)}
        </tr>)}
        <tr><th scope="row">總服務成本</th><td>{amount(trusted(data.state, data.total_cost))}</td>
          {data.chains.map((chain) => <td key={chain.id}>{amount(trusted(data.state, chain.total_cost))}</td>)}</tr>
        <tr><th scope="row">服務貢獻</th><td>{amount(trusted(data.state, data.contribution))}</td>
          {data.chains.map((chain) => <td key={chain.id}>{amount(trusted(data.state, chain.contribution))}</td>)}</tr>
      </tbody>
    </table></div>
    <details><summary>財務紀錄與分攤依據</summary>
      {data.entries.length === 0 ? <p>沒有可用財務紀錄。</p> : <ul>{data.entries.map((entry) => <li key={entry.kind + entry.source.id}>
        {flowLabels[entry.kind]} {entry.chain ? chainLabels[entry.chain] : "待歸屬"} {amount(entry.amount)} · <SourceRef source={entry.source} />
      </li>)}</ul>}
      {data.allocations.map((allocation) => <section key={allocation.source.id}>
        <h4>{costLabels[allocation.category]} {amount(allocation.source_cost)}</h4>
        <SourceRef source={allocation.source} />
        <ul>{allocation.shares.map((share) => <li key={share.chain}>{chainLabels[share.chain]}：{amount(share.amount)}，權重 {share.weight}</li>)}</ul>
      </section>)}
    </details>
  </section>;
}

export function AnalyticsWorkbench({ fetcher }: { fetcher: typeof fetch }) {
  const [draft, setDraft] = useState(initialFilters);
  const [filters, setFilters] = useState(draft);
  const [retry, setRetry] = useState(0);
  const [econRetry, setEconRetry] = useState(0);
  const [selection, setSelection] = useState<Selection | null>(null);
  const result = useAnalytics<Metrics>(fetcher, apiPath("metrics", filters), retry, (value) =>
    snapshotMismatch({ period_start: filters.period_start, period_end: filters.period_end, mode: filters.mode }, value));
  // Lifted above MetricRows (rather than left inside ServiceEconomics, which only renders further
  // down the page) so a TWD cost metric's groups can be cross-checked against this same-snapshot
  // economics response's `allocations` before MetricRows ever renders them — see
  // `groupCompleteness()`. `path` is null whenever there is nothing to fetch yet, which
  // `useAnalytics` already treats as "loading" rather than issuing a request.
  const topEnvelope = result.kind === "ready"
    ? { period: result.value.period, mode: result.value.mode, metric_version: result.value.metric_version } : null;
  const canViewEconomics = result.kind === "ready" && result.value.can_view_economics;
  const economicsPath = canViewEconomics && topEnvelope ? apiPath("service-economics", filters, { as_of: topEnvelope.period.as_of }) : null;
  const economicsResult = useAnalytics<Economics>(fetcher, economicsPath, econRetry, (value) => topEnvelope
    ? snapshotMismatch({ period_start: filters.period_start, period_end: filters.period_end, mode: filters.mode,
        metric_version: topEnvelope.metric_version, as_of: topEnvelope.period.as_of }, value)
    : null);
  const missingCostCategories = economicsResult.kind === "ready"
    ? Object.keys(costLabels).filter((category) => !economicsResult.value.allocations.some((allocation) => allocation.category === category))
    : [];
  function submit(event: FormEvent) {
    event.preventDefault();
    setSelection(null);
    setFilters(draft);
    setRetry(retry + 1);
  }
  return <section className="panel analytics" aria-label="經營分析與單位服務經濟">
    <h2>經營分析與單位服務經濟</h2>
    <form className="lookup analytics-controls" onSubmit={submit}>
      <label>資料模式<select value={draft.mode} onChange={(event) => setDraft(event.target.value === "mock_reconciliation"
        ? { mode: "mock_reconciliation", period_start: "2026-12-01", period_end: "2027-01-01" }
        : initialFilters())}>
        <option value="module_data">已接通的模組資料</option><option value="mock_reconciliation">合成對帳情境</option>
      </select></label>
      <label>起始日<input type="date" required value={draft.period_start}
        onChange={(event) => setDraft({ ...draft, period_start: event.target.value })} /></label>
      <label>結束日（不含）<input type="date" required value={draft.period_end}
        onChange={(event) => setDraft({ ...draft, period_end: event.target.value })} /></label>
      <button type="submit">套用</button>
    </form>
    <Status result={result} onRetry={() => { setSelection(null); setRetry(retry + 1); }} />
    {result.kind === "ready" && <>
      {filters.mode === "mock_reconciliation" && <p role="note">合成對帳情境 · 固定測試資料 · 公司制度待核定</p>}
      <p>{result.value.period.start} 至 {result.value.period.end}（不含） · {result.value.period.timezone}
        {" · "}快照 {time.format(new Date(result.value.period.as_of))} · 指標口徑 {result.value.metric_version}</p>
      <MetricRows data={result.value} missingCostCategories={missingCostCategories} onSelect={setSelection} />
      {selection && <DrillRecords fetcher={fetcher} filters={filters} selected={selection}
        envelope={{ period: result.value.period, mode: result.value.mode, metric_version: result.value.metric_version }} onSelect={setSelection} />}
      {result.value.can_view_economics && <ServiceEconomics result={economicsResult} onRetry={() => setEconRetry(econRetry + 1)} />}
    </>}
  </section>;
}
