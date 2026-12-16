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
  entries: { currency: string; kind: string; chain: string | null; amount: string; source: Source }[];
  allocations: { currency: string; category: string; source_cost: string; shares: { chain: string; amount: string; weight: number }[]; source: Source }[];
};
type Load<T> = { kind: "loading" } | { kind: "error"; forbidden: boolean; message: string } | { kind: "ready"; value: T };

/** A child response is only safe to render once it is pinned to the exact snapshot (period/mode/
 * metric_version, and for drill-downs the metric id/source_version) that the parent summary and the
 * request itself named — a backend that silently answers for a different snapshot must be rejected
 * rather than mixed into the current view. */
function snapshotMismatch(
  expected: { period_start: string; period_end: string; mode: Mode; metric_version?: string; as_of?: string },
  actual: Envelope,
): string | null {
  if (actual.period.timezone !== "Asia/Taipei" || actual.mode !== expected.mode || actual.period.start !== expected.period_start || actual.period.end !== expected.period_end) {
    return "回傳資料與目前篩選不一致，請重新查詢。";
  }
  if (expected.metric_version !== undefined && actual.metric_version !== expected.metric_version) {
    return "回傳資料的指標口徑版本已變更，請重新查詢。";
  }
  const snapshot = instantMicros(actual.period.as_of);
  if (snapshot === null || (expected.as_of !== undefined && snapshot !== instantMicros(expected.as_of))) {
    return "回傳資料的快照時間與目前查詢不一致，請重新查詢。";
  }
  return null;
}

/** `state` is the authoritative completeness signal; a value field must never be trusted once the
 * state says the number is unavailable, restricted or still segmented by group. */
function trusted<T>(state: string, value: T | null): T | null {
  return state === "complete" || state === "partial" ? value : null;
}

type CostCheck = "unchecked" | "pending" | "restricted" | "failed" | "complete" | "missing" | "incompleteTotals" | "allocationGap" | "currencyGap" | "conflict";

function sourceKey(source: Source) {
  return JSON.stringify([source.module, source.resource, source.id]);
}

function traceable(source: Source) {
  return Boolean(source.id.trim() && source.version.trim());
}

// Check conservation in exact cents, without deriving weights, costs or contributions.
function costCents(value: Amount) {
  if (!isAmount(value) || !/^\d+(?:\.\d{1,2}0*)?$/.test(value)) return null;
  const [whole = "", fraction = ""] = value.split(".");
  return BigInt(whole) * 100n + BigInt(fraction.padEnd(2, "0").slice(0, 2));
}

function validAllocation(row: Economics["allocations"][number]) {
  let remaining = costCents(row.source_cost);
  if (remaining === null || !traceable(row.source) || !row.shares.length) return false;
  const seen = new Set<string>();
  for (const share of row.shares) {
    const cents = costCents(share.amount);
    if (cents === null || !Object.hasOwn(chainLabels, share.chain) || seen.has(share.chain) ||
        !Number.isSafeInteger(share.weight) || share.weight <= 0) return false;
    seen.add(share.chain);
    remaining -= cents;
  }
  return remaining === 0n;
}

function ledgerCurrencyMatches(data: Economics) {
  return data.currency === "TWD" && data.entries.every(row => row.currency === data.currency);
}

function checkCosts(authorized: boolean, result: Load<Economics>): CostCheck {
  if (!authorized) return "unchecked";
  if (result.kind === "loading") return "pending";
  if (result.kind === "error") return result.forbidden ? "restricted" : "failed";
  // A revenue gap also nulls cost totals. Allocations still identify the cost categories.
  const data = result.value;
  if (!ledgerCurrencyMatches(data) || data.allocations.some(row => row.currency !== data.currency)) return "currencyGap";
  if (!data.allocations.every(validAllocation)) return "allocationGap";
  for (const category of Object.keys(costLabels)) {
    const rows = data.allocations.filter(row => row.category === category);
    if (!rows.length) return "missing";
    // A chain may legitimately have no share of a category (e.g. zero online labor).
    for (const chain of data.chains) {
      const cost = chain.costs[category];
      if (isAmount(cost) && Number(cost) !== 0 &&
          !rows.some(row => row.shares.some(s => s.chain === chain.id && Number(s.amount) > 0))) return "allocationGap";
    }
  }
  // An invalid aggregate blocks the cost summary but does not invalidate independent chain amounts.
  return data.state === "complete" && Object.keys(costLabels).some(key => !isAmount(data.cost_totals[key]))
    ? "incompleteTotals" : "complete";
}

// Both adapters emit one observed unit-cost sample per service chain. Compare
// only available evidence. A revenue gap can legitimately suppress finance totals.
function costConflict(summary: Metrics, data: Economics, page?: RecordPage) {
  const metric = summary.metrics.find(m => m.id === "service_cost_per_customer");
  if (!metric || metric.state === "restricted" || metric.state === "unavailable") return false;
  return metric.groups.some(group => {
    if (group.state !== "complete") return false;
    const total = data.chains.find(chain => chain.id === group.key)?.total_cost;
    const numerator = costCents(group.numerator);
    if (isAmount(total) && (numerator === null || numerator !== costCents(total))) return true;
    if (page?.metric !== metric.id) return false;
    return page.records.some(record => {
      if (record.group !== group.key || record.state !== "observed") return false;
      if (numerator === null || costCents(record.numerator) !== numerator) return true;
      return record.sources.some(ref => data.allocations.some(({ source }) =>
        sourceKey(source) === sourceKey(ref) && source.version !== ref.version));
    });
  });
}

function metricState(metric: Metric, row: Summary, costs: CostCheck): string {
  if (metric.state === "restricted") return metric.state;
  if (!metric.source_version?.trim()) return "unversioned";
  if (metric.state === "unavailable") return metric.state;
  if (metric.unit === "TWD" && (row.state === "complete" || row.state === "partial") && costs !== "complete") {
    // Summary access is independent of financial detail access and drill permission.
    if (costs === "incompleteTotals") return "missing";
    if (costs === "unchecked") return "partial";
    return costs === "pending" ? "checking" : costs;
  }
  return row.state;
}

// domain.wire emits up to six fractional digits. Parse the offset on whole seconds
// and keep the fraction out of Date so a one-microsecond difference survives.
function instantMicros(at: string): bigint | null {
  const parts = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(Z|[+-]\d{2}:\d{2})$/.exec(at);
  if (!parts) return null;
  const millis = Date.parse(parts[1]! + parts[3]!);
  if (!Number.isFinite(millis)) return null;
  return BigInt(millis) * 1000n + BigInt((parts[2] ?? "").padEnd(6, "0"));
}

function notAfterSnapshot(at: string, asOf: string): boolean {
  const instant = instantMicros(at);
  const cutoff = instantMicros(asOf);
  return instant !== null && cutoff !== null && instant <= cutoff;
}

// Only the record itself must be inside the Taipei period. Evidence can predate it.
const taipeiDay = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit",
});
function recordMatchesSnapshot(record: RecordPage["records"][number], period: Period): boolean {
  if (!notAfterSnapshot(record.at, period.as_of)) return false;
  const day = taipeiDay.format(new Date(record.at));
  return period.start <= day && day < period.end &&
    record.sources.every(source => notAfterSnapshot(source.at, period.as_of));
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
  conflict: "成本來源不一致，待核對", unversioned: "來源版本缺漏，無法核對，請重新套用篩選。",
  allocationGap: "不可計算（分攤來源或分鏈依據不完整）", currencyGap: "不可計算（幣別缺漏或與新臺幣口徑不符）",
  missing: "不可計算（成本缺類）", failed: "成本核對失敗", checking: "成本待核對", pending: "待結果", observed: "已納入", excluded: "已排除", diagnostic: "來源觀測",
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

// decimal_wire emits fixed-point strings. Number alone also accepts blanks and hex literals.
function isAmount(value: Amount | undefined): value is string {
  return typeof value === "string" && /^-?\d+(?:\.\d+)?$/.test(value) && Number.isFinite(Number(value));
}

function amount(value: Amount | undefined, unit?: Metric["unit"]): string {
  if (!isAmount(value)) return "—";
  if (unit === "ratio") return percentage.format(Number(value));
  return number.format(Number(value)) + (unit === "minutes" ? " 分鐘" : unit === "TWD" ? " 元" : "");
}

function apiPath(path: string, filters: Filters, options: Record<string, string> = {}) {
  return "/api/v1/analytics/" + path + "?" + new URLSearchParams({ ...filters, ...options });
}

function useAnalytics<T>(fetcher: typeof fetch, path: string | null, retry: number, validate: (value: T) => string | null, scope?: Metrics | Selection): Load<T> {
  const [result, setResult] = useState<{ path: string; fetcher: typeof fetch; retry: number; scope?: Metrics | Selection; state: Load<T> }>();
  useEffect(() => {
    if (path === null) return;
    const requestPath = path;
    const request = new AbortController();
    async function load() {
      let forbidden = false;
      try {
        const response = await fetcher(requestPath, { signal: request.signal, headers: { Accept: "application/json" } });
        forbidden = response.status === 403;
        if (forbidden) throw new Error("目前身分無權查看此資料。");
        const body = await response.json();
        if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "無法載入經營分析。");
        const mismatch = validate(body as T);
        if (mismatch) throw new Error(mismatch);
        if (!request.signal.aborted) setResult({ path: requestPath, fetcher, retry, scope, state: { kind: "ready", value: body as T } });
      } catch (error) {
        if (!request.signal.aborted) setResult({ path: requestPath, fetcher, retry, scope, state: { kind: "error", forbidden,
          message: error instanceof Error ? error.message : "無法載入經營分析。" } });
      }
    }
    void load();
    return () => request.abort();
  }, [fetcher, path, retry, scope]);
  return result?.path === path && result.fetcher === fetcher && result.retry === retry && result.scope === scope ? result.state : { kind: "loading" };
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

function useDrill(fetcher: typeof fetch, filters: Filters, envelope: Metrics | undefined, selected: Selection | null) {
  const [retry, setRetry] = useState(0);
  const options: Record<string, string> = { as_of: envelope?.period.as_of ?? "", offset: String(selected?.offset) };
  if (selected?.group) options.group = selected.group;
  const query = selected && envelope ? apiPath("metrics/" + encodeURIComponent(selected.metric.id) + "/records", filters, options) : null;
  const result = useAnalytics<RecordPage>(fetcher, query, retry, (value) => !selected || !envelope ? null :
    snapshotMismatch({ period_start: filters.period_start, period_end: filters.period_end, mode: filters.mode,
      metric_version: envelope.metric_version, as_of: envelope.period.as_of }, value)
    ?? (!value.source_version?.trim() || value.metric !== selected.metric.id || value.source_version !== selected.metric.source_version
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
      ? "回傳資料含不屬於目前查詢期間或快照的紀錄，請重新查詢。" : null), selected ?? undefined);
  return { result, onRetry: () => setRetry(retry + 1) };
}

function DrillRecords({ result, onRetry, selected, onSelect }: {
  result: Load<RecordPage>; onRetry: () => void; selected: Selection; onSelect: (selection: Selection | null) => void;
}) {
  return <section className="analytics-drill" aria-label="指標來源紀錄">
    <h4>{selected.metric.title}來源紀錄{selected.group && " · " + selected.group}</h4>
    <button type="button" onClick={() => onSelect(null)}>收合來源紀錄</button>
    <Status result={result} onRetry={onRetry} />
    {result.kind === "ready" && <>
      <Gaps gaps={result.value.gaps} />
      {result.value.total === 0 ? <p>這個期間沒有可檢視的來源紀錄。</p> :
        <div className="analytics-table"><table>
          <thead><tr><th scope="col">時間</th><th scope="col">狀態</th><th scope="col">分子 / 分母</th><th scope="col">來源識別、時間、版本</th></tr></thead>
          <tbody>{result.value.records.map((record) => <tr key={record.id}>
            <td>{time.format(new Date(record.at))}</td><td>{labels[record.state] ?? record.state}</td>
            <td>{amount(record.numerator)} / {amount(record.denominator)}</td>
            <td><ul>{record.sources.map((source) => <li key={sourceKey(source)}><SourceRef source={source} /></li>)}</ul></td>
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

function MetricRows({ data, costs, onSelect }: {
  data: Metrics; costs: CostCheck; onSelect: (selection: Selection) => void;
}) {
  return <div className="analytics-table"><table>
    <caption>指標與分母</caption>
    <thead><tr><th scope="col">指標</th><th scope="col">值與樣本</th><th scope="col">來源與完整性</th></tr></thead>
    <tbody>{data.metrics.map((metric) => {
      const state = metricState(metric, metric, costs);
      const canDrill = metric.can_drill && state !== "restricted" && state !== "unversioned" &&
        !(costs === "conflict" && metric.id === "service_cost_per_customer");
      const metricNote = completenessNote(state, metric.unit);
      return <tr key={metric.id}>
      <th scope="row"><strong>{metric.title}</strong><small>{metric.formula}</small></th>
      <td>
        <strong>{trusted(state, metric.value) === null ? labels[state] : amount(metric.value, metric.unit)}</strong>
        {metricNote && <small>（{metricNote}）</small>}
        {metric.observations !== null && <small>分母：{metric.denominator_label} {amount(metric.denominator)} · 觀測 {metric.observations} · 待結果 {metric.pending}</small>}
        {metric.groups.length > 0 && <ul>{metric.groups.map((group) => {
          const groupState = metricState(metric, group, costs);
          const groupNote = completenessNote(groupState, metric.unit);
          return <li key={group.key}>
            {group.key} · <strong>{trusted(groupState, group.value) === null ? labels[groupState] : amount(group.value, metric.unit)}</strong>
            {groupNote && <small>（{groupNote}）</small>}
            {" · "}分母 {amount(group.denominator)}
            {group.observations !== null && <small>觀測 {group.observations} · 待結果 {group.pending}</small>}
            <Gaps gaps={group.gaps.length || groupState === group.state ? group.gaps : metric.gaps} />
            {canDrill && <> <button type="button" onClick={() => onSelect({ metric, group: group.key, offset: 0 })}>查看分層來源</button></>}
          </li>;
        })}</ul>}
      </td>
      <td><strong>{labels[state]}</strong><small>{metric.source}{metric.source_version?.trim() && " · " + metric.source_version}</small>
        <Gaps gaps={metric.gaps} />
        {canDrill && <button type="button" onClick={() => onSelect({ metric, offset: 0 })}>查看{metric.title}來源</button>}
      </td>
    </tr>;
    })}</tbody>
  </table></div>;
}

function ServiceEconomics({ result, costs, onRetry }: { result: Load<Economics>; costs: CostCheck; onRetry: () => void }) {
  if (result.kind !== "ready") return <Status result={result} onRetry={onRetry} />;
  const data = result.value;
  const state = costs === "complete" || costs === "incompleteTotals" ? data.state : costs;
  const ledgerVerified = ledgerCurrencyMatches(data);
  // Zero revenue still requires a ledger entry for that chain. Never infer or recompute amounts.
  function hasRecognition(id: string) {
    const entries = data.entries.filter(row => row.kind === "recognized" && row.chain === id);
    return entries.length > 0 && entries.every(row => isAmount(row.amount) && traceable(row.source));
  }
  function contribution(total: Amount, categories: Record<string, Amount>, income: Amount | undefined, sourced: boolean, value: Amount) {
    if (state !== "complete" || !isAmount(total) || !isAmount(value) || !isAmount(income) || !sourced ||
        Object.keys(costLabels).some(key => !isAmount(categories[key]))) return null;
    return amount(value);
  }
  const contributions = [
    { id: "all", value: contribution(data.total_cost, data.cost_totals, data.consolidated.recognized,
      Object.keys(chainLabels).every(hasRecognition), data.contribution) },
    ...data.chains.map(chain => ({ id: chain.id, value: contribution(chain.total_cost, chain.costs,
      chain.flows.recognized, hasRecognition(chain.id), chain.contribution) })),
  ];
  const status = state === "complete" && contributions.some(item => item.value === null) ? "部分貢獻不可計算" : labels[state];
  return <section className="analytics-economics">
    <h3>三條服務鏈的收入與成本</h3>
    <p>幣別 {data.currency?.trim() || "待確認"} · 關帳 {data.close_state === "mock_closed" ? "合成已關帳" : data.close_state === "synthetic_cost_statement" ? "合成成本清冊，尚未關帳" : data.close_state === "closed" ? "已關帳" : "待來源確認"} · 制度 {data.policy_state} · {status}</p>
    <Gaps gaps={data.gaps} />
    <div className="analytics-table"><table>
      <thead><tr><th scope="col">項目</th><th scope="col">全體</th>
        {data.chains.map((chain) => <th scope="col" key={chain.id}>{chainLabels[chain.id]}</th>)}</tr></thead>
      <tbody>
        {Object.entries(flowLabels).map(([key, label]) => <tr key={key}>
          <th scope="row">{label}</th><td>{amount(ledgerVerified ? data.consolidated[key] : null)}</td>
          {data.chains.map((chain) => <td key={chain.id}>{amount(ledgerVerified ? chain.flows[key] : null)}</td>)}
        </tr>)}
        {Object.entries(costLabels).map(([key, label]) => <tr key={key}>
          <th scope="row">{label}</th><td>{amount(trusted(state, data.cost_totals[key]))}</td>
          {data.chains.map((chain) => <td key={chain.id}>{amount(trusted(state, chain.costs[key]))}</td>)}
        </tr>)}
        <tr><th scope="row">總服務成本</th><td>{amount(trusted(state, data.total_cost))}</td>
          {data.chains.map((chain) => <td key={chain.id}>{amount(trusted(state, chain.total_cost))}</td>)}</tr>
        <tr><th scope="row">服務貢獻</th>
          {contributions.map(({ id, value }) => <td key={id}>{value ?? labels.unavailable}</td>)}</tr>
      </tbody>
    </table></div>
    <details><summary>財務紀錄與分攤依據</summary>
      {data.entries.length === 0 ? <p>沒有可用財務紀錄。</p> : <ul>{data.entries.map((entry) => <li key={entry.kind + entry.source.id}>
        {flowLabels[entry.kind]} {entry.chain ? chainLabels[entry.chain] : "待歸屬"} {amount(entry.amount)} {entry.currency.trim() || "幣別待確認"} · <SourceRef source={entry.source} />
      </li>)}</ul>}
      {data.allocations.map((allocation) => <section key={sourceKey(allocation.source)}>
        <h4>{costLabels[allocation.category]} {amount(allocation.source_cost)} {allocation.currency.trim() || "幣別待確認"}</h4>
        {!allocation.source.id.trim() && <p>缺少分攤來源識別碼。</p>}
        {!allocation.source.version.trim() && <p>缺少分攤來源版本。</p>}
        {traceable(allocation.source) && !validAllocation(allocation) && <p>分攤金額、分鏈或權重無法核對。</p>}
        <SourceRef source={allocation.source} />
        <ul>{allocation.shares.map((share, index) => <li key={index}>{chainLabels[share.chain]}：{amount(share.amount)}，權重 {share.weight}</li>)}</ul>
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
  // Each parsed summary is a new request scope, even if its URL, version and as_of repeat.
  const summary = result.kind === "ready" ? result.value : undefined;
  const economicsPath = summary?.can_view_economics
    ? apiPath("service-economics", filters, { as_of: summary.period.as_of }) : null;
  const economicsResult = useAnalytics<Economics>(fetcher, economicsPath, econRetry, value =>
    snapshotMismatch({ ...filters, metric_version: summary?.metric_version, as_of: summary?.period.as_of }, value)
    ?? ([...value.entries, ...value.allocations].some(row => !notAfterSnapshot(row.source.at, value.period.as_of))
      ? "財務紀錄或分攤來源晚於目前快照，請重新查詢。" : null), summary);
  const drill = useDrill(fetcher, filters, summary, selection);
  const checked = checkCosts(!!summary?.can_view_economics, economicsResult);
  // Keep a discovered conflict until the entire summary is reread, even after closing the drill.
  const [disputed, setDisputed] = useState<Metrics>();
  const conflict = summary && (disputed === summary ||
    ((checked === "complete" || checked === "incompleteTotals") && economicsResult.kind === "ready" &&
      costConflict(summary, economicsResult.value, drill.result.kind === "ready" ? drill.result.value : undefined)));
  useEffect(() => {
    setDisputed(conflict ? summary : undefined);
  }, [conflict, summary]);
  const costs = conflict ? "conflict" : checked;
  function reload() {
    setSelection(null);
    setRetry(retry + 1);
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    setFilters(draft);
    reload();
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
    <Status result={result} onRetry={reload} />
    {result.kind === "ready" && <>
      {filters.mode === "mock_reconciliation" && <p role="note">合成對帳情境 · 固定測試資料 · 公司制度待核定</p>}
      <p>{result.value.period.start} 至 {result.value.period.end}（不含） · {result.value.period.timezone}
        {" · "}快照 {time.format(new Date(result.value.period.as_of))} · 指標口徑 {result.value.metric_version}</p>
      <MetricRows data={result.value} costs={costs} onSelect={setSelection} />
      {conflict && <div role="alert">成本來源不一致，請重讀摘要與財務資料。
        <button type="button" onClick={reload}>重新核對成本</button></div>}
      {selection && !(conflict && selection.metric.id === "service_cost_per_customer") &&
        <DrillRecords {...drill} selected={selection} onSelect={setSelection} />}
      {result.value.can_view_economics && <ServiceEconomics costs={costs} result={economicsResult} onRetry={() => setEconRetry(econRetry + 1)} />}
    </>}
  </section>;
}
