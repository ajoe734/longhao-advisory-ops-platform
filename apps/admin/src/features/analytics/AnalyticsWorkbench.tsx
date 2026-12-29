import { createDataGapHttpPort, createImprovementHttpPort, createImprovementReader } from "./AnalyticsImprovementHttpPort";
import { dataGapSession, improvementSession } from "./AnalyticsImprovementSession";
import { AnalyticsImprovementComparison, AnalyticsImprovementHandoff, type ImprovementPort, type ImprovementWorkRef } from "./AnalyticsImprovementHandoff";
import { useCostEvidence } from "./AnalyticsCostEvidence";
import { instantMicros, validDay } from "./AnalyticsTime";
import { AnalyticsCohortFilter, allCohorts, cohortView } from "./AnalyticsCohortFilter";
import { restoreDrill, SourceNavigation, useEntry, useSourceReturn, type Side, type View } from "./AnalyticsViewContext";
import { useContext, useEffect, useLayoutEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { AnalyticsComparison, MetricRows, amount, Gaps, isAmount, labels, trusted } from "./AnalyticsComparison";
import { AnalyticsDataGaps, PeriodHeading, type DataGapPort } from "./AnalyticsDataGaps";
import "./analytics.css";

type Mode = "module_data" | "mock_reconciliation";
export type Amount = string | null;
export type Filters = { period_start: string; period_end: string; mode: Mode; source?: string; service?: string; rule_version?: string };
type Period = { start: string; end: string; timezone: string; as_of: string };
type Envelope = { period: Period; mode: Mode; metric_version: string };
export type Summary = { state: string; value: Amount; numerator: Amount; denominator: Amount; observations: number | null; pending: number | null; gaps: string[] };
export type Metric = Summary & {
  id: string; title: string; source: string; formula: string; denominator_label: string;
  unit: "ratio" | "minutes" | "TWD"; source_version: string | null; can_drill: boolean;
  groups: (Summary & { key: string })[];
};
export type Metrics = Envelope & {
  metrics: Metric[]; can_view_economics: boolean;
  handoff?: { improvement_version: number | null; data_gap_version: number | null; works: ImprovementWorkRef[] };
};
type Source = { module: string; resource: string; id: string; at: string; version: string; link: string | null };
export type Selection = { metric: Metric; group?: string; offset: number };
export type RecordPage = Envelope & {
  metric: string; source_version: string;
  records: {
    id: string; at: string; numerator: Amount; denominator: Amount; group: string | null; state: string; sources: Source[];
    outcome?: string | null; context?: Record<string, string | null> | null;
  }[];
  gaps: string[]; total: number; next_offset: number | null;
};
type Chain = {
  id: string; flows: Record<string, Amount>; costs: Record<string, Amount>;
  total_cost: Amount; contribution: Amount; direct_cost?: Amount; shared_cost?: Amount;
};
type Economics = Envelope & {
  currency: string | null; policy_state: string; close_state: string | null; state: string; gaps: string[];
  consolidated: Record<string, Amount>; chains: Chain[];
  cost_totals: Record<string, Amount>; total_cost: Amount; contribution: Amount;
  direct_cost?: Amount; shared_cost?: Amount;
  customer_results?: { state: string; value: Amount; currency?: string | null; gaps: string[]; sources: Source[] };
  forecast?: { state: string; expected_contribution: Amount; currency?: string | null; gaps: string[]; sources: Source[] };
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
  if (!actual.metric_version?.trim() || (expected.metric_version !== undefined && actual.metric_version !== expected.metric_version)) {
    return "回傳資料的指標口徑版本已變更，請重新查詢。";
  }
  const snapshot = instantMicros(actual.period.as_of);
  if (snapshot === null || (expected.as_of !== undefined && snapshot !== instantMicros(expected.as_of))) {
    return "回傳資料的快照時間與目前查詢不一致，請重新查詢。";
  }
  return null;
}

export type CostCheck = "unchecked" | "pending" | "restricted" | "failed" | "complete" | "missing" | "incompleteTotals" | "allocationGap" | "currencyGap" | "conflict";

function sourceKey(source: Source) {
  return JSON.stringify([source.module, source.resource, source.id]);
}

function traceable(source: Source) {
  return Boolean(source.module.trim() && source.resource.trim() && source.id.trim() && source.version.trim());
}

// Check conservation in exact cents, without deriving weights, costs or contributions.
function costCents(value: Amount) {
  if (!isAmount(value) || !/^\d+(?:\.\d{1,2}0*)?$/.test(value)) return null;
  const [whole = "", fraction = ""] = value.split(".");
  return BigInt(whole) * 100n + BigInt(fraction.padEnd(2, "0").slice(0, 2));
}

function verifiedAllocation(row: Economics["allocations"][number]) {
  const total = costCents(row.source_cost);
  if (total === null || !Object.hasOwn(costLabels, row.category) || !traceable(row.source) || !row.shares.length) return null;
  let remaining = total;
  const shares = new Map<string, bigint>();
  for (const share of row.shares) {
    const cents = costCents(share.amount);
    if (cents === null || !Object.hasOwn(chainLabels, share.chain) || shares.has(share.chain) ||
        !Number.isSafeInteger(share.weight) || share.weight <= 0) return null;
    shares.set(share.chain, cents);
    remaining -= cents;
  }
  return remaining === 0n ? { total, shares } : null;
}

function ledgerCurrencyMatches(data: Economics) {
  return data.currency === "TWD" && data.entries.every(row => row.currency === data.currency);
}

type CostEvidence = { checked: CostCheck; mismatch?: string; chainTotals?: ReadonlyMap<string, bigint> };

function checkCosts(authorized: boolean, result: Load<Economics>): CostEvidence {
  if (!authorized) return { checked: "unchecked" };
  if (result.kind === "loading") return { checked: "pending" };
  if (result.kind === "error") return { checked: result.forbidden ? "restricted" : "failed" };
  // A revenue gap also nulls cost totals. Allocations still identify the cost categories.
  const data = result.value;
  if (!ledgerCurrencyMatches(data) || data.allocations.some(row => row.currency !== data.currency)) return { checked: "currencyGap" };
  // Only compare reported amounts. An absent share contributes nothing to a
  // verified category, but an absent display value must stay unavailable.
  const differs = (value: Amount | undefined, expected: bigint) => isAmount(value) && costCents(value) !== expected;
  // Duplicate statement rows invalidate the display, not the independent allocation ledger.
  const duplicate = data.chains.find(({ id }, index) => data.chains.findIndex(row => row.id === id) !== index);
  const duplicateGap: CostEvidence | undefined = duplicate &&
    { checked: "allocationGap", mismatch: `${chainLabels[duplicate.id]} · 鏈別重複` };
  const chainTotals = new Map<string, bigint>();
  const categories = new Map<string, { total: bigint; shares: Map<string, bigint> }>();
  const sources = new Set<string>();
  for (const row of data.allocations) {
    const allocation = verifiedAllocation(row);
    if (!allocation) return duplicateGap ?? { checked: "allocationGap" };
    const key = sourceKey(row.source);
    if (sources.has(key)) return duplicateGap ?? { checked: "allocationGap", mismatch: `${costLabels[row.category]} · 分攤來源重複` };
    sources.add(key);
    const category = categories.get(row.category) ?? { total: 0n, shares: new Map<string, bigint>() };
    category.total += allocation.total;
    for (const [id, cents] of allocation.shares) {
      category.shares.set(id, (category.shares.get(id) ?? 0n) + cents);
      chainTotals.set(id, (chainTotals.get(id) ?? 0n) + cents);
    }
    categories.set(row.category, category);
  }
  if (Object.keys(costLabels).some(key => !categories.has(key))) return duplicateGap ?? { checked: "missing" };
  if (duplicateGap) return { ...duplicateGap, chainTotals };
  // A ledger gap can disable the statement without invalidating independent
  // unit-cost observations. Still flag inconsistent figures on the statement.
  const mismatch = (field: string): CostEvidence => ({
    checked: data.state === "unavailable" ? "complete" : "allocationGap", mismatch: field, chainTotals,
  });
  let grandTotal = 0n;
  for (const [category, { total: categoryTotal, shares }] of categories) {
    const label = costLabels[category];
    grandTotal += categoryTotal;
    if (differs(data.cost_totals[category], categoryTotal)) return mismatch(`全體 · ${label}`);
    for (const chain of data.chains) {
      if (differs(chain.costs[category], shares.get(chain.id) ?? 0n)) {
        return mismatch(`${chainLabels[chain.id]} · ${label}`);
      }
    }
  }
  if (differs(data.total_cost, grandTotal)) return mismatch("全體 · 總服務成本");
  for (const chain of data.chains) {
    if (differs(chain.total_cost, chainTotals.get(chain.id) ?? 0n)) {
      return mismatch(`${chainLabels[chain.id]} · 總服務成本`);
    }
  }
  if (data.state === "complete" && (data.direct_cost !== undefined || data.shared_cost !== undefined)) {
    const topDirect = costCents(data.direct_cost ?? null);
    const topShared = costCents(data.shared_cost ?? null);
    const topTotal = costCents(data.total_cost);
    if (topDirect === null || topShared === null || topTotal === null || topDirect + topShared !== topTotal) {
      return mismatch("全體 · 直接與共用成本守恆");
    }
    let sumDirect = 0n;
    let sumShared = 0n;
    for (const chain of data.chains) {
      if (chain.direct_cost !== undefined || chain.shared_cost !== undefined) {
        const d = costCents(chain.direct_cost ?? null);
        const s = costCents(chain.shared_cost ?? null);
        const t = costCents(chain.total_cost);
        if (d === null || s === null || t === null || d + s !== t) {
          return mismatch(`${chainLabels[chain.id]} · 直接與共用成本守恆`);
        }
        sumDirect += d;
        sumShared += s;
      }
    }
    if (data.chains.some(c => c.direct_cost !== undefined || c.shared_cost !== undefined) &&
        (sumDirect !== topDirect || sumShared !== topShared)) {
      return mismatch("三鏈合計 · 直接與共用成本守恆");
    }
  }
  // An invalid aggregate blocks the cost summary but does not invalidate independent chain amounts.
  const incomplete = data.state === "complete" && Object.keys(costLabels).some(key => !isAmount(data.cost_totals[key]));
  return { checked: incomplete ? "incompleteTotals" : "complete", chainTotals };
}

function customerCount(value: string | null) {
  if (!value || !/^\d+(?:\.0{1,6})?$/.test(value)) return null;
  const count = BigInt(value.replace(/\.0+$/, ""));
  return count > 0n ? count : null;
}

// summarize divides cents by a positive customer count. Compare the wire
// amount at six decimal places with Decimal's round-half-even, never backfill it.
function unitCostIssue(row: Summary) {
  if (row.state !== "complete" && row.state !== "partial") return null;
  const cents = costCents(row.numerator);
  const count = customerCount(row.denominator);
  if (cents === null || !isAmount(row.value) || count === null) return "missing";
  const micros = cents * 10_000n;
  const quotient = micros / count;
  const twiceRemainder = 2n * (micros % count);
  const roundUp = twiceRemainder > count || (twiceRemainder === count && quotient % 2n === 1n);
  const [whole, fraction = ""] = row.value.split(".");
  return BigInt(whole + fraction.padEnd(6, "0")) === quotient + (roundUp ? 1n : 0n) ? null : "conflict";
}

function costDisplay<T extends Summary>(row: T, hasGroups: boolean) {
  const issue = unitCostIssue(row);
  if (!issue) return row;
  const gap = issue === "missing" ? "每戶服務成本缺少有效的分子、戶數或金額。" : "成本來源不一致，每戶服務成本與分子、戶數不符。";
  return { ...row, value: null, state: hasGroups ? "segmented" : "unavailable", gaps: [...row.gaps, gap] };
}

// A revenue gap can legitimately suppress finance totals. Compare available evidence only.
function costConflict(summary: Metrics, data: Economics | undefined, chainTotals: CostEvidence["chainTotals"], records: ReadonlyMap<string, RecordPage["records"][number]>) {
  const metric = summary.metrics.find(m => m.id === "service_cost_per_customer");
  if (!metric || metric.state === "restricted") return false;
  // All five categories have been verified, even if reported totals disagree.
  const allocated = chainTotals && [...chainTotals.values()].reduce((sum, amount) => sum + amount, 0n);
  // Complete segmentation identifies each chain even if revenue gaps suppress
  // finance rows. A partial, multi-sample observation can be independent.
  const allChainsObserved = Object.keys(chainLabels).every(id =>
    metric.groups.some(group => group.key === id && group.state === "complete" && isAmount(group.numerator)));
  const comparable = data && metric.unit === data.currency && ledgerCurrencyMatches(data);
  function conflictsWithChain(key: string, numerator: bigint, coverage: "full" | "subset" | "summary") {
    if (!data) return false;
    const matches = data.chains.filter(row => row.id === key);
    const chain = matches.length === 1 ? matches[0] : undefined;
    if (chainTotals && Object.hasOwn(chainLabels, key)) {
      // Independent samples may cover less than this chain, never more.
      const limit = chainTotals.get(key) ?? 0n;
      const exact = coverage === "full" || (coverage === "summary" &&
        (data.state === "complete" || allChainsObserved || matches.length > 0));
      if (exact ? numerator !== limit : numerator > limit) return true;
    }
    if (!comparable || !isAmount(chain?.total_cost)) return false;
    const limit = costCents(chain.total_cost);
    return limit === null || (coverage === "subset" ? numerator > limit : numerator !== limit);
  }

  const complete = metric.state === "unavailable" ? [] : metric.groups.filter(group => group.state === "complete");
  if ((metric.state === "complete" && unitCostIssue(metric) === "conflict") || complete.some(group => unitCostIssue(group) === "conflict")) return true;
  // Only the allocated numerator is in cents. A per-customer quotient can be finer.
  // Groups and distinct records are separate subsets of the same complete parent.
  const parentAmount = metric.state === "complete" && isAmount(metric.numerator)
    ? costCents(metric.numerator) : undefined;
  if (parentAmount === null || (allocated !== undefined && parentAmount !== undefined && parentAmount > allocated)) return true;
  const subsetLimit = parentAmount ?? allocated;
  const parentCount = metric.state === "complete" ? customerCount(metric.denominator) : null;
  let groupCount = 0n;
  let subtotal = 0n;
  for (const group of complete) {
    const count = customerCount(group.denominator);
    if (count !== null) groupCount += count;
    if (parentCount !== null && groupCount > parentCount) return true;
    if (!isAmount(group.numerator)) continue;
    const numerator = costCents(group.numerator);
    if (numerator === null) return true;
    subtotal += numerator;
    if (subsetLimit !== undefined && subtotal > subsetLimit) return true;
    if (conflictsWithChain(group.key, numerator, group.observations === 1 ? "full" : "summary")) return true;
  }

  // Whole-metric and group drills can overlap. Count each observed ID once,
  // including unassigned costs in the overall upper bound.
  let observedCount = 0n;
  let missingCustomerCount = false;
  let observedTotal = 0n;
  const byChain = new Map<string, { amount: bigint; customers: bigint; rows: number; missingCount: boolean }>();
  const observed = [...records.values()].filter(record => record.state === "observed");
  if (metric.observations != null && observed.length > metric.observations) {
    if (metric.state === "complete") return true;
    if (metric.state === "segmented") {
      // Even without group counts, rows in listed complete groups share the
      // parent limit. Incomplete summaries can omit other groups.
      const keys = new Set(complete.map(group => group.key));
      const listed = observed.filter(row => row.group != null && keys.has(row.group));
      if (listed.length > metric.observations) return true;
    }
  }
  for (const record of observed) {
    const count = customerCount(record.denominator);
    if (count !== null) observedCount += count;
    else missingCustomerCount = true;
    if (parentCount !== null && observedCount > parentCount) return true;
    const numerator = costCents(record.numerator);
    if (numerator === null) return true;
    observedTotal += numerator;
    if (subsetLimit !== undefined && observedTotal > subsetLimit) return true;
    if (record.group) {
      const part = byChain.get(record.group) ?? { amount: 0n, customers: 0n, rows: 0, missingCount: false };
      part.amount += numerator;
      part.rows++;
      if (count === null) part.missingCount = true;
      else part.customers += count;
      byChain.set(record.group, part);
    }
    if (data && record.sources.some(ref => data.allocations.some(({ source }) =>
      traceable(source) && sourceKey(source) === sourceKey(ref) && source.version !== ref.version))) return true;
  }
  // Parent and group counts precede role filtering. The authorized page total
  // cannot prove coverage, but distinct, attributable observations can.
  const fullParent = observed.length === metric.observations &&
    observed.every(row => row.id.trim() && row.group && Object.hasOwn(chainLabels, row.group)) &&
    new Set(observed.map(row => row.id)).size === observed.length;
  if (fullParent) {
    if (parentAmount !== undefined && observedTotal !== parentAmount) return true;
    if (parentCount !== null && !missingCustomerCount && observedCount !== parentCount) return true;
    // Every declared complete group must account for its rows, even when absent.
    for (const group of complete) {
      const part = byChain.get(group.key);
      if (group.observations != null && (part?.rows ?? 0) !== group.observations) return true;
      if (part) continue;
      if (customerCount(group.denominator) !== null) return true;
      const amount = costCents(group.numerator);
      if (amount !== null && amount > 0n) return true;
    }
  }
  for (const [key, part] of byChain) {
    const group = metric.groups.find(row => row.key === key);
    const expected = group?.observations;
    const full = part.rows === expected || fullParent;
    if (expected != null && part.rows > expected) return true;
    if (group && complete.includes(group)) {
      const customers = customerCount(group.denominator);
      if (customers !== null && (part.customers > customers ||
          (full && !part.missingCount && part.customers !== customers))) return true;
      if (isAmount(group.numerator)) {
        const limit = costCents(group.numerator);
        if (limit === null || (full ? part.amount !== limit : part.amount > limit)) return true;
      }
    }
    if (conflictsWithChain(key, part.amount, full ? "full" : "subset")) return true;
  }
  return false;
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

const flowLabels: Record<string, string> = {
  receivable: "應收", collected: "實收", settled: "實際入帳", psp_fee: "金流手續費", prepaid: "預收",
  recognized: "已認列收入", refunded: "已退款", commission_paid: "已發佣金",
};
const costLabels: Record<string, string> = { shared_research: "共用研究", ai: "AI", data: "資料", labor: "人工", fulfilment: "履約" };
const chainLabels: Record<string, string> = { online_model: "線上訂閱", standard_advisory: "標準會員", guided_member: "親帶會員" };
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

const outcomeLabels: Record<string, string> = {
  converted: "已轉換", refunded: "核准後退款", declined: "拒絕", unsuitable: "不適合", unreachable: "未接通",
  application_failed: "申辦失敗", uncontacted: "未接觸", contacted: "已聯絡",
  interested: "有意願", deferred: "暫緩跟進", applying: "申辦中",
  lost: "到期未續約流失", renewed: "已續約", renewed_at_list_price: "原價續約", renewed_discounted: "折價續約",
  complaint: "客訴案件", non_complaint: "非客訴案件",
  first_contact_resolved: "一次解決", reopened: "已重開",
  owed: "待履約", fulfilled: "已履約",
  retained: "留存", churned: "流失",
};
const contextLabels: Record<string, string> = {
  owner_id: "負責人", signal_id: "需求訊號", condition: "條件", segment: "客群",
  offer_version: "報價版本", list_price_amount: "原價", actual_price_amount: "成交價",
  actual_price_currency: "成交幣別", price_basis: "價格基準",
  category: "類別", case_state: "案件狀態", obligation_id: "義務識別碼", cycle_id: "週期",
  window_days: "觀察天數", feature_code: "服務代碼",
};

function formatCurrencyAmount(value: Amount, currency: string | null | undefined): string | null {
  if (!isAmount(value) || !currency || !/^[A-Z]{3}$/.test(currency)) return null;
  if (currency === "TWD") return amount(value, "TWD");
  return `${amount(value)} ${currency}`;
}

function apiPath(path: string, filters: Filters, options: Record<string, string> = {}, includeDimensionFilters = true) {
  const params = new URLSearchParams({ period_start: filters.period_start, period_end: filters.period_end, mode: filters.mode, ...options });
  if (includeDimensionFilters) {
    if (filters.source?.trim()) params.set("source", filters.source.trim());
    if (filters.service?.trim()) params.set("service", filters.service.trim());
    if (filters.rule_version?.trim()) params.set("rule_version", filters.rule_version.trim());
  }
  return "/api/v1/analytics/" + path + "?" + params;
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
        const response = await fetcher(requestPath, { signal: request.signal, cache: "no-store", headers: { Accept: "application/json" } });
        forbidden = response.status === 401 || response.status === 403;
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

function SourceRef({ source, record }: { source: Source; record?: string }) {
  const navigation = useContext(SourceNavigation);
  const target = JSON.stringify([navigation?.side, record, sourceKey(source), source.version, source.link]);
  const ref = navigation?.restore.target === target ? navigation.restore.link : undefined;
  return <>{source.module} {source.resource}{" "}
    {source.link ? <a ref={ref} href={"#" + source.link} onClick={event => {
      if (navigation && !event.defaultPrevented && event.button === 0 && !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
        navigation.view.returnTo = { target, top: window.scrollY };
      }
    }}>{source.id}</a> : <code>{source.id}</code>}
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
  const hasDetails = result.kind === "ready" && result.value.records.some(r => r.outcome != null || r.context != null);
  return <section className="analytics-drill" aria-label="指標來源紀錄">
    <h4>{selected.metric.title}來源紀錄{selected.group && " · " + selected.group}</h4>
    <button type="button" onClick={() => onSelect(null)}>收合來源紀錄</button>
    <Status result={result} onRetry={onRetry} />
    {result.kind === "ready" && <>
      <Gaps gaps={result.value.gaps} />
      {result.value.total === 0 ? <p>這個期間沒有可檢視的來源紀錄。</p> :
        <div className="analytics-table"><table>
          <thead><tr><th scope="col">時間</th><th scope="col">狀態</th><th scope="col">分子 / 分母</th>
            {hasDetails && <th scope="col">結果與上下文</th>}
            <th scope="col">來源識別、時間、版本</th></tr></thead>
          <tbody>{result.value.records.map((record) => <tr key={record.id}>
            <td>{time.format(new Date(record.at))}</td><td>{labels[record.state] ?? record.state}</td>
            <td>{amount(record.numerator)} / {amount(record.denominator)}</td>
            {hasDetails && <td>
              {record.outcome && <strong>{outcomeLabels[record.outcome] ?? record.outcome}</strong>}
              {record.context && <small>{Object.entries(record.context)
                .filter(([, value]) => value != null && value !== "")
                .map(([key, value]) => `${contextLabels[key] ?? key}: ${value}`).join(" · ")}</small>}
            </td>}
            <td><ul>{record.sources.map((source) => <li key={sourceKey(source)}><SourceRef source={source} record={record.id} /></li>)}</ul></td>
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

function summarizeEconomics(data: Economics, costs: CostCheck, mismatch?: string) {
  const state = costs === "complete" || costs === "incompleteTotals" ? data.state : costs;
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
  const incomplete = contributions.some(item => item.value === null);
  const status = mismatch ? `不可計算（分攤金額不一致：${mismatch}）`
    : state === "complete" && incomplete ? "部分貢獻不可計算" : labels[state];
  const gap = costs === "incompleteTotals" ? labels.missing : state !== "complete" || incomplete ? status : null;
  return { state, contributions, status, gap };
}

function ServiceEconomics({ view, hasDimensionFilters }: { view: PeriodResult; hasDimensionFilters: boolean }) {
  const { economicsResult: result, economics, retryEconomics } = view;
  if (result.kind !== "ready" || !economics) return <Status result={result} onRetry={retryEconomics} />;
  const data = result.value;
  const { state, contributions, status } = economics;
  const ledgerVerified = ledgerCurrencyMatches(data);
  const hasSplit = data.direct_cost !== undefined || data.shared_cost !== undefined;
  return <section className="analytics-economics">
    <h3>三條服務鏈的收入與成本</h3>
    {hasDimensionFilters && <p>三條服務鏈財務與成本表維持全期間完整母體，不受來源／服務鏈／規則版本篩選影響。</p>}
    <p>幣別 {data.currency?.trim() || "待確認"} · 關帳 {data.close_state === "mock_closed" ? "合成已關帳" : data.close_state === "synthetic_cost_statement" ? "合成成本清冊，尚未關帳" : data.close_state === "closed" ? "已關帳" : "待來源確認"} · 制度 {data.policy_state === "approved" ? "已核定" : data.policy_state} · {status}</p>
    <Gaps gaps={data.gaps} />
    <div className="analytics-table"><table>
      <thead><tr><th scope="col">項目</th><th scope="col">全體</th>
        {data.chains.map((chain, index) => <th scope="col" key={index}>{chainLabels[chain.id]}</th>)}</tr></thead>
      <tbody>
        {Object.entries(flowLabels).map(([key, label]) => <tr key={key}>
          <th scope="row">{label}</th><td>{amount(ledgerVerified ? data.consolidated[key] : null)}</td>
          {data.chains.map((chain, index) => <td key={index}>{amount(ledgerVerified ? chain.flows[key] : null)}</td>)}
        </tr>)}
        {Object.entries(costLabels).map(([key, label]) => <tr key={key}>
          <th scope="row">{label}</th><td>{amount(trusted(state, data.cost_totals[key]))}</td>
          {data.chains.map((chain, index) => <td key={index}>{amount(trusted(state, chain.costs[key]))}</td>)}
        </tr>)}
        {hasSplit && <>
          <tr><th scope="row">直接成本</th><td>{amount(trusted(state, data.direct_cost ?? null))}</td>
            {data.chains.map((chain, index) => <td key={index}>{amount(trusted(state, chain.direct_cost ?? null))}</td>)}</tr>
          <tr><th scope="row">共同分攤成本</th><td>{amount(trusted(state, data.shared_cost ?? null))}</td>
            {data.chains.map((chain, index) => <td key={index}>{amount(trusted(state, chain.shared_cost ?? null))}</td>)}</tr>
        </>}
        <tr><th scope="row">總服務成本</th><td>{amount(trusted(state, data.total_cost))}</td>
          {data.chains.map((chain, index) => <td key={index}>{amount(trusted(state, chain.total_cost))}</td>)}</tr>
        <tr><th scope="row">服務貢獻</th>
          {contributions.map(({ value }, index) => <td key={index}>{value ?? labels.unavailable}</td>)}</tr>
      </tbody>
    </table></div>
    {data.customer_results && <section className="analytics-subsection" aria-label="客戶授權實績">
      <h4>客戶授權實績（不得以模型池績效代替）</h4>
      <p>{data.customer_results.state === "complete"
        ? (formatCurrencyAmount(data.customer_results.value, data.customer_results.currency) ?? "不可計算（未知或幣別缺漏）")
        : "不可計算（未知）"}</p>
      <Gaps gaps={data.customer_results.gaps} />
      {data.customer_results.sources.length > 0 && <ul>{data.customer_results.sources.map(src => <li key={sourceKey(src)}><SourceRef source={src} /></li>)}</ul>}
    </section>}
    {data.forecast && <section className="analytics-subsection" aria-label="獨立預測">
      <h4>獨立預測（與已實現分開）</h4>
      <p>{data.forecast.state === "complete"
        ? (formatCurrencyAmount(data.forecast.expected_contribution, data.forecast.currency) ?? "不可計算（未知或幣別缺漏）")
        : "不可計算（未知）"}</p>
      <Gaps gaps={data.forecast.gaps} />
      {data.forecast.sources.length > 0 && <ul>{data.forecast.sources.map(src => <li key={sourceKey(src)}><SourceRef source={src} /></li>)}</ul>}
    </section>}
    <details><summary>財務紀錄與分攤依據</summary>
      {data.entries.length === 0 ? <p>沒有可用財務紀錄。</p> : <ul>{data.entries.map((entry) => <li key={entry.kind + entry.source.id}>
        {flowLabels[entry.kind]} {entry.chain ? chainLabels[entry.chain] : "待歸屬"} {amount(entry.amount)} {entry.currency.trim() || "幣別待確認"} · <SourceRef source={entry.source} />
      </li>)}</ul>}
      {data.allocations.map((allocation, index) => <section key={index}>
        <h4>{costLabels[allocation.category]} {amount(allocation.source_cost)} {allocation.currency.trim() || "幣別待確認"}</h4>
        {!allocation.source.id.trim() && <p>缺少分攤來源識別碼。</p>}
        {!allocation.source.version.trim() && <p>缺少分攤來源版本。</p>}
        {traceable(allocation.source) && !verifiedAllocation(allocation) && <p>分攤金額、分鏈或權重無法核對。</p>}
        <SourceRef source={allocation.source} />
        <ul>{allocation.shares.map((share, index) => <li key={index}>{chainLabels[share.chain]}：{amount(share.amount)}，權重 {share.weight}</li>)}</ul>
      </section>)}
    </details>
  </section>;
}

function usePeriod(fetcher: typeof fetch, filters: Filters, enabled: boolean, saved: View, side: Side, anchor?: Metrics) {
  const [econRetry, setEconRetry] = useState(0);
  const [intent, setIntent] = useState(saved[side]);
  function setSelection(next: Selection | null) {
    saved[side] = next ? { id: next.metric.id, group: next.group, offset: next.offset } : undefined;
    setIntent(saved[side]);
  }
  const as_of = anchor?.period.as_of;
  const path = enabled ? apiPath("metrics", filters, as_of ? { as_of } : {}) : null;
  const result = useAnalytics<Metrics>(fetcher, path, 0, value => {
    const mismatch = snapshotMismatch({ ...filters, as_of }, value);
    if (mismatch) return mismatch;
    const ids = new Set(value.metrics.map(metric => metric.id));
    if (ids.size !== value.metrics.length || value.metrics.some(metric => !metric.id.trim() ||
        new Set(metric.groups.map(group => group.key)).size !== metric.groups.length)) {
      return "指標或分層識別不明確，請重新查詢。";
    }
    return null;
  }, anchor);
  // Each parsed summary is a new request scope, even if its URL, version and as_of repeat.
  const summary = result.kind === "ready" ? result.value : undefined;
  const economicsPath = summary?.can_view_economics
    ? apiPath("service-economics", filters, { as_of: summary.period.as_of }, false) : null;
  const economicsResult = useAnalytics<Economics>(fetcher, economicsPath, econRetry, value =>
    snapshotMismatch({ ...filters, metric_version: summary?.metric_version, as_of: summary?.period.as_of }, value)
    ?? ([...value.entries, ...value.allocations].some(row => !notAfterSnapshot(row.source.at, value.period.as_of))
      ? "財務紀錄或分攤來源晚於目前快照，請重新查詢。" : null), summary);
  const selection = useMemo(() => restoreDrill(summary, intent, saved.filter), [summary, intent, saved.filter]);
  const drill = useDrill(fetcher, filters, summary, selection);
  useLayoutEffect(() => {
    if ((summary && !selection) || result.kind === "error" ||
        (drill.result.kind === "error" && drill.result.forbidden)) saved[side] = undefined;
  }, [summary, selection, result, drill.result, saved, side]);
  const evidence = useCostEvidence(summary, drill.result.kind === "ready" ? drill.result.value : undefined);
  const { checked, mismatch, chainTotals } = checkCosts(!!summary?.can_view_economics, economicsResult);
  // Keep a discovered conflict until the entire summary is reread, even after closing the drill.
  const [disputed, setDisputed] = useState<Metrics>();
  // Preserve pending finance reads. A drill-only role can reconcile the
  // overview and observed rows without ever requesting the ledger.
  const ledger = summary?.can_view_economics && economicsResult.kind === "ready" ? economicsResult.value : undefined;
  const conflict = summary && (disputed === summary || evidence.conflict ||
    (checked !== "pending" && costConflict(summary, ledger, chainTotals, evidence.records)));
  useEffect(() => {
    setDisputed(conflict ? summary : undefined);
    if (conflict && saved[side]?.id === "service_cost_per_customer") saved[side] = undefined;
  }, [conflict, summary, saved, side]);
  const costs = conflict ? "conflict" : checked;
  const statementCosts = checked === "missing" || checked === "allocationGap" ? checked : costs;
  const economics = economicsResult.kind === "ready" ? summarizeEconomics(economicsResult.value, statementCosts, mismatch) : undefined;
  // Conflict disables the drill. Keep the statement's field-level reason visible alongside it.
  const allocationGap = conflict && statementCosts !== costs ? economics?.gap : null;
  // Keep the original evidence for drill and ledger checks. Suppress only
  // unsupported KPI values, leaving independently verified siblings visible.
  const display = summary && {
    ...summary,
    metrics: summary.metrics.map(metric => {
      if (metric.id !== "service_cost_per_customer" || metric.state === "restricted" || metric.state === "unavailable") return metric;
      const parent = costDisplay(metric, metric.groups.length > 0);
      return {
        ...parent, groups: metric.groups.map(group => costDisplay(group, false)),
        gaps: allocationGap ? [...parent.gaps, allocationGap] : parent.gaps,
      };
    }),
  };
  const policyState = economicsResult.kind === "ready" ? economicsResult.value.policy_state : undefined;
  const showDrill = selection && !(conflict && selection.metric.id === "service_cost_per_customer") ? selection : null;
  const dimensions = {
    ...(filters.source?.trim() && { source: filters.source.trim() }),
    ...(filters.service?.trim() && { service: filters.service.trim() }),
    ...(filters.rule_version?.trim() && { rule_version: filters.rule_version.trim() }),
  };
  return {
    economics, result, column: display && { data: display, costs, policyState, onSelect: setSelection },
    selection: showDrill, setSelection, drill, conflict, costs, economicsResult, dimensions, hasDimensionFilters: Object.keys(dimensions).length > 0,
    retryEconomics: () => setEconRetry(n => n + 1),
  };
}

export type PeriodResult = ReturnType<typeof usePeriod>;
export type Query = { analysis: Filters; baseline?: Filters };

function PeriodDetails({ view, reload, label, children }: {
  view: PeriodResult; reload: () => void; label?: string; children?: ReactNode;
}) {
  const { column, selection, conflict, setSelection, drill } = view;
  if (!column || (!selection && !column.data.can_view_economics && !conflict)) return null;
  return <div>
    {label && <h3>{label}來源與勾稽</h3>}
    {conflict && <div role="alert">{column.data.can_view_economics ? "成本來源不一致，請重讀摘要與財務資料。" : "成本來源不一致，請重讀摘要並核對來源。"}
      <button type="button" onClick={reload}>重新核對成本</button></div>}
    {selection &&
      <DrillRecords {...drill} selected={selection} onSelect={setSelection} />}
    {children}
    {column.data.can_view_economics && <ServiceEconomics view={view} hasDimensionFilters={view.hasDimensionFilters} />}
  </div>;
}

function layoutSettled(period: PeriodResult) {
  return period.result.kind !== "loading" &&
    (!period.selection || period.drill.result.kind !== "loading") &&
    (!period.column?.data.can_view_economics || period.economicsResult.kind !== "loading");
}

type ServerFilters = { source?: string; service?: string; rule_version?: string };

function AnalyticsServerFilter({ query, onApply }: {
  query: Filters; onApply: (next: ServerFilters) => void;
}) {
  const [source, setSource] = useState(query.source ?? "");
  const [service, setService] = useState(query.service ?? "");
  const [ruleVersion, setRuleVersion] = useState(query.rule_version ?? "");
  const hasAny = Boolean(
    source.trim() || service.trim() || ruleVersion.trim() ||
    query.source || query.service || query.rule_version,
  );
  function apply() {
    onApply({ source, service, rule_version: ruleVersion });
  }
  function clear() {
    setSource("");
    setService("");
    setRuleVersion("");
    onApply({});
  }
  function submitOnEnter(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") {
      event.preventDefault();
      apply();
    }
  }
  return <div className="analytics-controls" role="group" aria-label="來源與服務鏈查詢條件">
    <label>查詢來源<input type="text" name="source_filter" placeholder="例如 S01" value={source}
      onChange={event => setSource(event.target.value)} onKeyDown={submitOnEnter} /></label>
    <label>服務鏈<input type="text" name="service_filter" placeholder="例如 standard_advisory" value={service}
      onChange={event => setService(event.target.value)} onKeyDown={submitOnEnter} /></label>
    <label>規則版本<input type="text" name="rule_version_filter" placeholder="例如 S01@1.1" value={ruleVersion}
      onChange={event => setRuleVersion(event.target.value)} onKeyDown={submitOnEnter} /></label>
    <button type="button" onClick={apply}>套用來源篩選</button>
    <button type="button" disabled={!hasAny} onClick={clear}>清除來源篩選</button>
  </div>;
}

function Results({ fetcher, query, reload, saved, improvementPort, dataGapPort, onApplyServerFilters }: {
  improvementPort?: ImprovementPort; dataGapPort?: DataGapPort; saved: View; fetcher: typeof fetch; query: Query; reload: () => void;
  onApplyServerFilters: (next: ServerFilters) => void;
}) {
  const [filter, setFilter] = useState(saved.filter);
  const analysis = usePeriod(fetcher, query.analysis, true, saved, "analysis");
  const current = analysis.column;
  const session = improvementSession(fetcher);
  const gapSession = dataGapSession(fetcher);
  useLayoutEffect(() => {
    if ([analysis.result, analysis.drill.result].some(result => result.kind === "error" && result.forbidden)) {
      session.revoke();
      gapSession.revoke();
    } else if (current) {
      gapSession.revoke(request => request.scope === "metric"
        ? current.data.metrics.some(metric => metric.id === request.metric && metric.can_drill && metric.state !== "restricted")
        : current.data.can_view_economics);
      for (const metric of current.data.metrics) {
        if (!metric.can_drill || metric.state === "restricted") session.revoke(metric.id);
      }
    }
  }, [session, gapSession, analysis.result, analysis.drill.result, current]);
  // Only the first overview chooses the server cutoff. Every other GET is pinned
  // to it, even when the response uses an equivalent timezone offset.
  const anchor = analysis.result.kind === "ready" ? analysis.result.value : undefined;
  const baseline = usePeriod(fetcher, query.baseline ?? query.analysis, !!query.baseline && !!anchor, saved, "baseline", anchor);
  const access = anchor?.mode === "module_data" ? anchor.handoff : undefined;
  const ports = useMemo(() => {
    const target = (version?: number | null) => version == null ? undefined : { expected_version: version };
    const improvement = improvementPort ?? createImprovementHttpPort(fetcher, target(access?.improvement_version), access);
    return {
      improvement,
      reader: improvement ?? (access?.works.length ? createImprovementReader(fetcher, access) : undefined),
      gaps: dataGapPort ?? createDataGapHttpPort(fetcher, target(access?.data_gap_version)),
    };
  }, [access, fetcher, improvementPort, dataGapPort]);
  const previous = baseline.column;
  const restore = useSourceReturn(saved, layoutSettled(analysis) &&
    (!current || !query.baseline || layoutSettled(baseline)));
  const view = cohortView(filter, ...(current ? [current.data] : []), ...(previous ? [previous.data] : []));
  useLayoutEffect(() => {
    if (analysis.result.kind === "error") {
      saved.filter = allCohorts;
      saved.baseline = undefined;
      saved.returnTo = undefined;
    }
    if (!current || (query.baseline && baseline.result.kind === "loading")) return;
    if ((filter.source && !view.options.source.has(filter.source)) ||
        (filter.offer && !view.options.offer.has(filter.offer)) ||
        (filter.rule && !view.options.rule.has(filter.rule))) {
      saved.filter = allCohorts;
      setFilter(allCohorts);
    }
  }, [analysis.result, baseline.result, current, filter, query, saved, view]);
  const serverFilters = <AnalyticsServerFilter query={query.analysis} onApply={onApplyServerFilters} />;
  const gaps = <AnalyticsDataGaps key="gaps" analysis={analysis} baseline={baseline} query={query} view={view} dataGapPort={ports.gaps} dataGapSession={gapSession} />;
  if (!current) return <>
    {gaps}
    {query.baseline && analysis.result.kind === "error" && <p>不可比 · 分析期間無法取得資料。</p>}
    {analysis.result.kind === "error" && !analysis.result.forbidden && serverFilters}
    <Status result={analysis.result} onRetry={reload} />
  </>;
  return <>
    {query.analysis.mode === "mock_reconciliation" && <p role="note">合成對帳情境 · 固定測試資料 · 公司制度待核定</p>}
    <PeriodHeading data={current.data} formatted={time.format(new Date(current.data.period.as_of))} label={query.baseline && "分析期間"} />
    {query.baseline && !previous && <>
      <p>{baseline.result.kind === "error" ? "不可比 · 基準期間無法取得資料。" : "正在核對基準期間。"}</p>
      <Status result={baseline.result} onRetry={reload} />
    </>}
    {previous && <PeriodHeading data={previous.data} label="基準期間" />}
    {serverFilters}
    <AnalyticsCohortFilter view={view} filter={filter} onChange={next => {
      saved.filter = next;
      setFilter(next);
      analysis.setSelection(null);
      baseline.setSelection(null);
    }} />
    {gaps}
    {previous ? <AnalyticsComparison analysis={current} baseline={previous} view={view} />
      : <MetricRows {...current} view={view} />}
    <div className={previous ? "analytics-periods" : undefined}>
      <SourceNavigation.Provider value={{ side: "analysis", view: saved, restore }}>
        <PeriodDetails view={analysis} label={query.baseline && "分析期間"} reload={reload}>
          <AnalyticsImprovementHandoff session={session} view={analysis} port={ports.improvement} />
        </PeriodDetails>
      </SourceNavigation.Provider>
      {previous && <SourceNavigation.Provider value={{ side: "baseline", view: saved, restore }}>
        <PeriodDetails view={baseline} label="基準期間" reload={reload} />
      </SourceNavigation.Provider>}
    </div>
    {ports.reader?.compare && query.analysis.mode === "module_data" && (
      <AnalyticsImprovementComparison session={session} view={analysis} port={ports.reader} />
    )}
  </>;
}

function validRange({ period_start, period_end }: Filters) {
  return validDay(period_start) && validDay(period_end) && period_start < period_end &&
    Date.parse(period_end) - Date.parse(period_start) <= 366 * 86_400_000;
}

type QueryDraft = { analysis: Filters; baseStart: string; baseEnd: string };

export function AnalyticsWorkbench({ fetcher, improvementPort, dataGapPort }: {
  fetcher: typeof fetch; improvementPort?: ImprovementPort; dataGapPort?: DataGapPort;
}) {
  const { view: saved, draft: edits, saveDraft } = useEntry(fetcher, () => ({ analysis: initialFilters() }));
  // Empty fields are intentional edits. Only fall back to the applied query as a whole.
  const fields: QueryDraft = edits ? JSON.parse(edits) : {
    analysis: saved.query.analysis,
    baseStart: saved.query.baseline?.period_start ?? "",
    baseEnd: saved.query.baseline?.period_end ?? "",
  };
  const { analysis: draft, baseStart, baseEnd } = fields;
  function edit(changes: Partial<QueryDraft>) {
    saveDraft(JSON.stringify({ ...fields, ...changes }));
    setError("");
  }
  const [generation, setGeneration] = useState(0);
  const [error, setError] = useState("");
  const comparing = !!(baseStart || baseEnd);
  // Explicit retries and submissions start a new result set. Only navigation
  // back to the applied query should reopen its previous drill-downs.
  function reload() {
    saved.filter = allCohorts;
    saved.analysis = undefined;
    saved.baseline = undefined;
    saved.returnTo = undefined;
    setGeneration(n => n + 1);
  }
  function applyServerFilters(next: ServerFilters) {
    const clean = {
      ...(next.source?.trim() ? { source: next.source.trim() } : {}),
      ...(next.service?.trim() ? { service: next.service.trim() } : {}),
      ...(next.rule_version?.trim() ? { rule_version: next.rule_version.trim() } : {}),
    };
    const { source: _as, service: _av, rule_version: _ar, ...analysisBase } = saved.query.analysis;
    const baseline = saved.query.baseline
      ? (() => {
          const { source: _bs, service: _bv, rule_version: _br, ...base } = saved.query.baseline;
          return { ...base, ...clean };
        })()
      : undefined;
    saved.query = { analysis: { ...analysisBase, ...clean }, baseline };
    reload();
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    const dimensionFilters = {
      ...(draft.source ? { source: draft.source } : {}),
      ...(draft.service ? { service: draft.service } : {}),
      ...(draft.rule_version ? { rule_version: draft.rule_version } : {}),
    };
    const baseline = comparing ? { mode: draft.mode, period_start: baseStart, period_end: baseEnd, ...dimensionFilters } : undefined;
    if (!validRange(draft) || (baseline && !validRange(baseline))) {
      setError((validRange(draft) ? "基準" : "分析") + "期間請填完整日期，迄日須晚於起日，最長 366 天。");
      return;
    }
    saved.query = { analysis: draft, baseline };
    saveDraft("");
    reload();
  }
  return <section className="panel analytics" aria-label="經營分析與單位服務經濟">
    <h2>經營分析與單位服務經濟</h2>
    <form className="analytics-controls" onSubmit={submit} noValidate>
      <label>資料模式<select value={draft.mode} onChange={(event) => edit({ analysis: event.target.value === "mock_reconciliation"
        ? { mode: "mock_reconciliation", period_start: "2026-12-01", period_end: "2027-01-01" }
        : initialFilters() })}>
        <option value="module_data">已接通的模組資料</option><option value="mock_reconciliation">合成對帳情境</option>
      </select></label>
      <label>分析起始日<input type="date" required value={draft.period_start} aria-describedby="analytics-range"
        onChange={(event) => edit({ analysis: { ...draft, period_start: event.target.value } })} /></label>
      <label>分析結束日（不含）<input type="date" required value={draft.period_end} aria-describedby="analytics-range"
        onChange={(event) => edit({ analysis: { ...draft, period_end: event.target.value } })} /></label>
      <label>基準起日<input type="date" value={baseStart} required={comparing} aria-describedby="analytics-range"
        onChange={event => edit({ baseStart: event.target.value })} /></label>
      <label>基準迄日（不含）<input type="date" value={baseEnd} required={comparing} aria-describedby="analytics-range"
        onChange={event => edit({ baseEnd: event.target.value })} /></label>
      <button type="submit">{comparing ? "比較同口徑群組" : "套用"}</button>
      {comparing && <button type="button" onClick={() => edit({ baseStart: "", baseEnd: "" })}>清除基準</button>}
    </form>
    <p id="analytics-range" role={error ? "alert" : undefined}>
      {error || "依台北時間查詢，每期最長 366 天。基準期間留空可查單期。"}
    </p>
    {!edits && <Results improvementPort={improvementPort} dataGapPort={dataGapPort} saved={saved} key={generation} query={saved.query} fetcher={fetcher} reload={reload} onApplyServerFilters={applyServerFilters} />}
  </section>;
}
