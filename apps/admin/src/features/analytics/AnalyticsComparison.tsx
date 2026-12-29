import type { ComparisonPeriod, ImprovementComparison } from "./AnalyticsImprovementHandoff";
import { cohort, readableGroups, type CohortView } from "./AnalyticsCohortFilter";
import type { Amount, CostCheck, Metric, Metrics, Selection, Summary } from "./AnalyticsWorkbench";

/** `state` is the authoritative completeness signal; a value field must never be trusted once the
 * state says the number is unavailable, restricted or still segmented by group. */
export function trusted<T>(state: string, value: T | null): T | null {
  return state === "complete" || state === "partial" ? value : null;
}

export function hasVersion(value: string | null | undefined) {
  return Boolean(value?.trim() && !/^(TBD|unknown|N\/A)$/i.test(value.trim()));
}

function metricState(metric: Metric, row: Summary, costs: CostCheck): string {
  if (metric.state === "restricted" || row.state === "restricted") return "restricted";
  if (!hasVersion(metric.source_version)) return "unversioned";
  if (metric.state === "unavailable") return metric.state;
  if (metric.unit === "TWD" && (row.state === "complete" || row.state === "partial") && costs !== "complete") {
    // Summary access is independent of financial detail access and drill permission.
    if (costs === "incompleteTotals") return "missing";
    if (costs === "unchecked") return "partial";
    return costs === "pending" ? "checking" : costs;
  }
  return row.state;
}

/** A trusted "partial" number is real but not final: for a ratio/time metric it is disclosed as
 * observation-only, for a cost (TWD) figure it is an estimate pending the samples still missing.
 * Parent rows and their groups share this same judgment so a group's own completeness is never
 * silently flattened into its parent's (a "segmented" parent can still have a "partial" group). */
function completenessNote(state: string, unit?: Metric["unit"]): string | null {
  return state === "partial" ? (unit === "TWD" ? "暫估" : "僅供觀察") : null;
}

export const labels: Record<string, string> = {
  complete: "完整", partial: "含未完成樣本", unavailable: "不可計算", restricted: "權限不足", segmented: "依分層呈現",
  conflict: "成本來源不一致，待核對", unversioned: "來源版本缺漏，無法核對，請重新套用篩選。",
  allocationGap: "不可計算（分攤來源或分鏈依據不完整）", currencyGap: "不可計算（幣別缺漏或與新臺幣口徑不符）",
  missing: "不可計算（成本缺類）", failed: "成本核對失敗", checking: "成本待核對", pending: "待結果", observed: "已納入", excluded: "已排除", diagnostic: "來源觀測",
};
export function Gaps({ gaps }: { gaps: string[] }) {
  return gaps.length > 0 ? <ul>{gaps.map((gap, index) => <li key={index}>{gap}</li>)}</ul> : null;
}

// domain.decimal_wire is fixed point, rounded to six places. Never coerce a ledger
// amount or the difference of two wire values to a binary floating-point number.
const scale = 1_000_000n;
const integer = new Intl.NumberFormat("zh-TW");
export function isAmount(value: Amount | undefined): value is string {
  return typeof value === "string" && /^-?\d+(?:\.\d{1,6})?$/.test(value);
}

function units(value: string) {
  const [whole, fraction = ""] = value.split(".");
  return BigInt(whole + fraction.padEnd(6, "0"));
}

function formatUnits(value: bigint) {
  const magnitude = value < 0n ? -value : value;
  const fraction = String(magnitude % scale).padStart(6, "0").replace(/0+$/, "");
  return (value < 0n ? "-" : "") + integer.format(magnitude / scale) + (fraction ? "." + fraction : "");
}

export function amount(value: Amount | undefined, unit?: Metric["unit"]): string {
  if (!isAmount(value)) return "—";
  if (unit === "ratio") return formatUnits(units(value) * 100n) + "%";
  return formatUnits(units(value)) + (unit === "minutes" ? " 分鐘" : unit === "TWD" ? " 元" : "");
}

type Column = { data: Metrics; costs: CostCheck; policyState?: string; onSelect: (selection: Selection) => void };
type Group = Metric["groups"][number];

function Value({ metric, row, state, compare }: { metric: Metric; row: Summary; state: string; compare?: boolean }) {
  const note = completenessNote(state, metric.unit);
  return <>
    <strong>{trusted(state, row.value) === null ? labels[state] : amount(row.value, metric.unit)}</strong>
    {note && <small>（{note}）</small>}
    {state !== "restricted" && <>
      {compare && <small>分子 / 分母（{metric.denominator_label}） {amount(trusted(state, row.numerator))} / {amount(row.denominator)}</small>}
      {row.observations !== null && <small>
        {!compare && <>分母：{metric.denominator_label} {amount(row.denominator)} · </>}
        觀測 {row.observations} · 待結果 {row.pending ?? "未知"}
      </small>}
    </>}
  </>;
}

function Source({ column, metric, group, state, period }: {
  column: Column; metric: Metric; group?: Group; state: string; period?: string;
}) {
  if (state === "restricted") return null;
  const drill = metric.can_drill && state !== "unversioned" && (!group || !!group.key.trim()) &&
    !(column.costs === "conflict" && metric.id === "service_cost_per_customer");
  return <>
    {(!group || period) && <small>{metric.source}{metric.source_version?.trim() && " · " + metric.source_version}</small>}
    <Gaps gaps={group?.gaps.length || group?.state === state ? group.gaps : metric.gaps} />
    {drill && <button type="button" onClick={() => column.onSelect({ metric, group: group?.key, offset: 0 })}>
      {period ? "查看" + period + "來源" : group ? "查看分層來源" : "查看" + metric.title + "來源"}
    </button>}
  </>;
}

export function MetricRows(column: Column & { view: CohortView }) {
  const { data, costs } = column;
  return <div className="analytics-table"><table>
    <caption>指標與分母</caption>
    <thead><tr><th scope="col">指標</th><th scope="col">值與樣本</th><th scope="col">來源與完整性</th></tr></thead>
    <tbody>{data.metrics.map(metric => {
      const state = metricState(metric, metric, costs);
      const groups = readableGroups(metric).filter(group => column.view.visible(metric, group));
      return <tr key={metric.id}>
        <th scope="row"><strong>{metric.title}</strong><small>{metric.formula}</small></th>
        <td>
          <Value metric={metric} row={metric} state={state} />
          {groups.length > 0 && <ul>{groups.map(group => {
            const groupState = metricState(metric, group, costs);
            return <li key={group.key}>
              {group.key} · <Value metric={metric} row={group} state={groupState} />
              <Source column={column} metric={metric} group={group} state={groupState} />
            </li>;
          })}</ul>}
        </td>
        <td><strong>{labels[state]}</strong><Source column={column} metric={metric} state={state} /></td>
      </tr>;
    })}</tbody>
  </table></div>;
}

type Entry = { metric: Metric; group?: Group; populationGap?: boolean };

function populationMatches(metric: Metric) {
  // AnalyticsService.view partitions all observations (including pending and
  // unsuccessful assignments) before suppressing the segmented parent value.
  for (const field of ["observations", "pending"] as const) {
    let count = 0;
    for (const group of metric.groups) {
      const n = group[field];
      if (n === null || !Number.isSafeInteger(n) || n < 0) return false;
      count += n;
    }
    if (!Number.isSafeInteger(count) || count !== metric[field]) return false;
  }
  return true;
}

export function indexRows(data: Metrics) {
  const rows = new Map<string, Entry>();
  for (const metric of data.metrics) {
    rows.set(metric.id, { metric });
    if (metric.state === "restricted") continue;
    const populationGap = metric.state === "segmented" && !populationMatches(metric);
    for (const group of readableGroups(metric)) rows.set(JSON.stringify([metric.id, group.key]), { metric, group, populationGap });
  }
  return rows;
}

// Comparison takes the first blocker in its established order. The gap view
// also needs concurrent issues and every original message at its own level.
export function evidence(column: Column, { metric, group, populationGap }: Entry) {
  const row = group ?? metric;
  const state = metricState(metric, row, column.costs);
  if (state === "restricted") return { state, reason: "權限不足", issues: ["權限不足"], gaps: [] };
  const issues: string[] = [];
  if (state === "unversioned") issues.push("缺少來源版本");
  if (row.state === "partial" || (row.pending ?? 0) > 0) issues.push("仍有待結果樣本，僅供觀察");
  const raw = row.gaps.length || metric.gaps.length ? row.gaps[0] || metric.gaps[0] || "來源有缺口" : null;
  const reason = issues[0] ?? raw ?? (state === "segmented" ? "請核對各分層" : null);
  if (populationGap) issues.push("分層與母體觀測數或待結果筆數不符");
  if (metric.unit === "TWD" || metric.id === "service_cost_per_customer") {
    if (column.costs === "unchecked") issues.push("無權核對財務來源");
    else if (state !== "complete" && state !== "segmented" && state !== "unversioned") {
      issues.push(labels[state] ?? "成本缺證");
    }
  } else if (!reason && !populationGap) {
    // An upstream gap can suppress every number. Nulls alone then say
    // nothing about sample size, so preserve the reported cause instead.
    const issue = sampleGap(column, metric, group, row, state);
    if (issue) issues.push(issue);
  }
  return { state, reason: reason ?? issues[0], issues, gaps: row.gaps };
}

function sampleGap(column: Column, metric: Metric, group: Group | undefined, row: Summary, state: string) {
  if (metric.unit !== "minutes" && metric.unit !== "ratio") return "無法確認單位";
  if (state !== "complete" || row.pending !== 0 || !Number.isSafeInteger(row.observations) || !row.observations ||
      row.observations < 0 || !isAmount(row.denominator) || units(row.denominator) <= 0n) return "成熟樣本或分母不足";
  if (!isAmount(row.value) || !isAmount(row.numerator)) return "缺少指標數值或分子";
  const value = units(row.value), numerator = units(row.numerator), denominator = units(row.denominator);
  if (value < 0n || numerator < 0n || denominator % scale !== 0n ||
      (metric.unit === "ratio" && (value > scale || numerator > denominator || numerator % scale !== 0n))) {
    return "數值與分母口徑不符";
  }
  // Both the numerator and quotient can have been rounded by decimal_wire.
  const residual = value * denominator - numerator * scale;
  if (2n * (residual < 0n ? -residual : residual) > denominator + (metric.unit === "minutes" ? scale : 0n)) {
    return "數值與分子、分母不符";
  }
  if (group || metric.groups.length || ["same_source_upgrade_rate", "rule_conversion_rate",
      "renewal_rate", "recommendation_acceptance_rate", "retention_rate"].includes(metric.id)) {
    if (!group || !cohort(column.data, metric, group) || denominator !== BigInt(row.observations) * scale) {
      return "無法確認來源、方案、規則與群組成熟度";
    }
  }
  return null;
}

// Compare closed Taipei windows of equal duration, or the same number of
// whole calendar months (February and March do not have equal day counts).
function periodGap(a: Metrics["period"], b: Metrics["period"]) {
  for (const period of [a, b]) {
    if (Date.parse(period.as_of) < Date.parse(period.end + "T00:00:00+08:00")) {
      return (period === a ? "分析" : "基準") + "期間在快照時尚未結束";
    }
  }
  const days = (p: typeof a) => Date.parse(p.end) - Date.parse(p.start);
  const month = (day: string) => Number(day.slice(0, 4)) * 12 + Number(day.slice(5, 7));
  const months = (p: typeof a) => month(p.end) - month(p.start);
  if (days(a) !== days(b) && !([a.start, a.end, b.start, b.end].every(day => day.endsWith("-01")) && months(a) === months(b))) {
    return "期間長度與整月口徑不同";
  }
  return null;
}

function difference(analysis: Column, baseline: Column, periodIssue: string | null, a?: Entry, b?: Entry) {
  if (!a || !b) return "不可比 · " + (a ? "基準" : "分析") + "期間缺少相同指標或分層";
  if (!hasVersion(analysis.data.metric_version) || !hasVersion(baseline.data.metric_version)) return "不可比 · 缺少指標口徑版本";
  if (analysis.data.metric_version !== baseline.data.metric_version) return "不可比 · 指標口徑版本不同";
  const left = a.metric, right = b.metric;
  if (left.state === "restricted" || right.state === "restricted") return "不可比 · 權限不足";
  if (left.source_version && right.source_version && left.source_version !== right.source_version) return "不可比 · 來源版本不同";
  if (!left.source.trim() || !left.formula.trim() || !left.denominator_label.trim() ||
      left.source !== right.source || left.formula !== right.formula || left.denominator_label !== right.denominator_label ||
      left.unit !== right.unit) return "不可比 · 來源、公式、分母或單位不一致";
  const currentGap = evidence(analysis, a).reason;
  const baseGap = evidence(baseline, b).reason;
  if (currentGap || baseGap) return "不可比 · " + (currentGap ? "分析期間" + currentGap : "基準期間" + baseGap);
  // Lift the policy gate only when both periods report an approved allocation policy.
  if (left.unit === "TWD" || left.id === "service_cost_per_customer") {
    if (analysis.policyState !== "approved" || baseline.policyState !== "approved") {
      return "不可比 · 成本分攤政策版本待核定";
    }
  }
  if (periodIssue) return "不可比 · " + periodIssue;
  const current = (a.group ?? left).value, base = (b.group ?? right).value;
  if (!isAmount(current) || !isAmount(base)) return "不可比 · 缺少數值";
  const delta = units(current) - units(base);
  const suffix = left.unit === "ratio" ? " 個百分點" : left.unit === "minutes" ? " 分鐘" : left.unit === "TWD" ? " 元" : "";
  if (!suffix) return "不可比 · 無法確認單位";
  return (delta > 0n ? "+" : "") + (left.unit === "ratio" ? formatUnits(delta * 100n) : formatUnits(delta)) + suffix;
}

function Cell({ column, entry, period }: { column: Column; entry?: Entry; period: string }) {
  if (!entry) return <td>無相同指標或分層</td>;
  const { metric, group } = entry;
  const state = metricState(metric, group ?? metric, column.costs);
  return <td>
    <Value metric={metric} row={group ?? metric} state={state} compare />
    {state === "partial" && <small>{labels[state]}</small>}
    <Source column={column} metric={metric} group={group} state={state} period={period} />
  </td>;
}

export function AnalyticsComparison({ analysis, baseline, view }: { analysis: Column; baseline: Column; view: CohortView }) {
  const current = indexRows(analysis.data), previous = indexRows(baseline.data);
  const periodIssue = periodGap(analysis.data.period, baseline.data.period);
  const keys = new Set([...current.keys(), ...previous.keys()]);
  if (!keys.size) return <p role="status">兩期都沒有可核對的指標。</p>;
  return <div className="analytics-table analytics-comparison" tabIndex={0} role="region" aria-label="兩期指標對照">
    <table>
      <caption>比較同口徑群組 · 差額為分析期間減基準期間</caption>
      <thead><tr><th scope="col">指標與分層</th><th scope="col">分析期間</th><th scope="col">基準期間</th><th scope="col">差額或不可比原因</th></tr></thead>
      <tbody>{Array.from(keys, key => {
        const a = current.get(key), b = previous.get(key);
        const delta = difference(analysis, baseline, periodIssue, a, b);
        const showA = a && view.visible(a.metric, a.group);
        const showB = b && view.visible(b.metric, b.group);
        if (!showA && !showB) return null;
        const { metric, group } = (showA ? a : b)!;
        return <tr key={key}>
          <th scope="row">{metric.title}<small>{group ? group.key : metric.formula}</small>
            {a && b && a.metric.formula !== b.metric.formula && <small>基準期公式 · {b.metric.formula}</small>}
          </th>
          {a && !showA ? <td>群組不可判讀</td> : <Cell column={analysis} entry={a} period="分析期" />}
          {b && !showB ? <td>群組不可判讀</td> : <Cell column={baseline} entry={b} period="基準期" />}
          <td>{delta}</td>
        </tr>;
      })}</tbody>
    </table>
  </div>;
}

const qualityLabels: Record<string, string> = {
  complaint_rate: "客訴率", first_contact_resolution_rate: "一次解決率",
  obligation_completion_rate: "服務義務完成率", retention_rate: "留存率",
};

function PeriodEvidence({ label, period }: { label: string; period: ComparisonPeriod }) {
  const ledger = period.accounting;
  const money = (value: string | null | undefined) =>
    isAmount(value) && ledger?.currency ? amount(value) + " " + ledger.currency : "未知";
  return <section aria-label={label + "依據"}>
    <h5>{label} · {period.start} 至 {period.end}（台北，迄日不含）</h5>
    <p>快照 {period.as_of} · 群組 {period.group ?? "整體"} · 分子 / 分母 {amount(period.numerator)} / {amount(period.denominator)}</p>
    <p>指標版本 {period.metric_version} · 來源版本 {period.source_version} · 規則 {period.rule_versions.join("、")}</p>
    <details><summary>母體 {period.record_ids.length} 筆</summary>
      <p>母體摘要 {period.population_digest}</p><p>{period.record_ids.join("、")}</p>
    </details>
    {ledger ? <>
      <p>全期間三鏈帳務 · 清冊 {ledger.statement_version ?? "未知"} · {ledger.policy_state === "approved" ? "政策已核定" : "政策待核定"}</p>
      <p>已認列收入 {money(ledger.recognized)} · 實收 {money(ledger.collected)} · 已退款 {money(ledger.refunded)}</p>
      <p>直接成本 {money(ledger.direct_cost)} · 共同分攤成本 {money(ledger.shared_cost)} · 總成本 {money(ledger.total_cost)}</p>
      <p>已付佣金 {money(ledger.commission_paid)} · 淨服務貢獻 {money(ledger.contribution)}</p>
      <details><summary>帳務證據摘要</summary>{ledger.evidence_digest}</details>
      <Gaps gaps={ledger.gaps} />
    </> : <p>收入、退款、成本與淨服務貢獻未知，未提供可見帳務。</p>}
    {Object.entries(qualityLabels).map(([metric, title]) => {
      const values = period.quality.filter(q => q.metric === metric);
      return <p key={metric}>{title} {values.length ? values.map(q =>
        <span key={q.group ?? metric}>{q.group} {amount(q.value, "ratio")}（{q.numerator} / {q.denominator}，來源 {q.source_version}） </span>
      ) : "未知"}</p>;
    })}
  </section>;
}

export function ComparisonSummary({ comparison }: { comparison: ImprovementComparison }) {
  const { baseline, followup, selection, target_met, unit, contribution_delta } = comparison;
  if (!comparison.comparable || !baseline || !followup || !selection || !unit) {
    return <p role="status">不可比較 · {comparison.reasons.join("；")}</p>;
  }
  return <div aria-live="polite">
    <p>可比較 · 基期 {amount(comparison.baseline_value, unit)} → 觀察期 {amount(comparison.followup_value, unit)} · 差額 {amount(comparison.delta, unit)}
      {target_met === null ? "" : target_met ? " · 指標已達標" : " · 指標未達標"}</p>
    <p>工作 {comparison.work_id} · 原紀錄 {selection.record_id} · 來源 {selection.source ?? "全部"} · 服務 {selection.service ?? "全部"} · 規則篩選 {selection.rule_version ?? "全部"}</p>
    <p>全期間淨服務貢獻差額 {isAmount(contribution_delta) && followup.accounting?.currency
      ? amount(contribution_delta) + " " + followup.accounting.currency : "未知"}。單項指標不能代表整體改善成效。</p>
    <div className="analytics-periods">
      <PeriodEvidence label="基期" period={baseline} />
      <PeriodEvidence label="觀察期" period={followup} />
    </div>
  </div>;
}
