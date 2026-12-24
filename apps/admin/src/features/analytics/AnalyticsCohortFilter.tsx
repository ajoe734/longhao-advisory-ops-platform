import type { Metric, Metrics } from "./AnalyticsWorkbench";

type Group = Metric["groups"][number];
const fields = ["source", "offer", "rule"] as const;
const labels = { source: "來源代碼", offer: "方案與版本", rule: "規則號" };
export const allCohorts = { source: "", offer: "", rule: "" };
type Filter = typeof allCohorts;

function assignmentMetric(metric: Metric) {
  return metric.id === "same_source_upgrade_rate" || metric.id === "rule_conversion_rate";
}

// ModuleFacts._assigned joins CRM cohort_key with full-width separators.
// Never reconstruct a key from the three display dimensions.
export function cohort(data: Metrics, metric: Metric, group: Group): Filter | null {
  if (data.mode !== "module_data" || metric.source_version !== "m10-source-generation-v1" ||
      !assignmentMetric(metric) || metric.state !== "segmented" || metric.unit !== "ratio") return null;
  if (typeof group.key !== "string" || Array.from(group.key).length > 200) return null;
  const parts = group.key.split("／");
  if (parts.length !== 6 || parts.some(part => !part || part !== part.trim())) return null;
  const [source = "", offer = "", rule = "", month = ""] = parts;
  if (!/^S0[1-7]$/.test(source) || (metric.id === "same_source_upgrade_rate" && !/^S0[34]$/.test(source)) ||
      !/^[^@\s]+@[^@\s]+$/.test(offer) || !/^[1-9]\d*$/.test(rule) ||
      !/^\d{4}-(?:0[1-9]|1[0-2])$/.test(month) ||
      month < data.period.start.slice(0, 7) || month + "-01" >= data.period.end) return null;
  return { source, offer, rule };
}

export function readableGroups(metric: Metric) {
  if (metric.state === "restricted" || (assignmentMetric(metric) && metric.can_drill !== true)) return [];
  return metric.groups.filter(group => group.state !== "restricted");
}

export function cohortView(filter: Filter, ...periods: Metrics[]) {
  const options = { source: new Set<string>(), offer: new Set<string>(), rule: new Set<string>() };
  const active = fields.some(field => filter[field]);
  const matches = new Set<Group>();
  let unknown = false;
  for (const data of periods) {
    for (const metric of data.metrics) {
      if (!assignmentMetric(metric)) continue;
      for (const group of readableGroups(metric)) {
        const parsed = cohort(data, metric, group);
        if (!parsed) {
          unknown = true;
          continue;
        }
        for (const field of fields) options[field].add(parsed[field]);
        if (fields.every(field => !filter[field] || filter[field] === parsed[field])) matches.add(group);
      }
    }
  }
  // Keep other metrics (including service-chain costs) at their original scope.
  const visible = (metric: Metric, group?: Group) =>
    !active || !group || !assignmentMetric(metric) || matches.has(group);
  return { options, active, unknown, empty: !matches.size, visible };
}
export type CohortView = ReturnType<typeof cohortView>;

export function AnalyticsCohortFilter({ view, filter, onChange }: {
  view: CohortView; filter: Filter; onChange: (filter: Filter) => void;
}) {
  if (!view.options.source.size && !view.unknown) return null;
  return <>
    {view.options.source.size > 0 && <>
      <div className="analytics-controls" role="group" aria-label="指派群組篩選">
        {fields.map(field => <label key={field}>{labels[field]}
          <select name={field} value={filter[field]} onChange={event => onChange({ ...filter, [field]: event.target.value })}>
            <option value="">全部</option>
            {[...view.options[field]].sort().map(value => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>)}
        <button type="button" disabled={!view.active} onClick={() => onChange(allCohorts)}>清除群組篩選</button>
      </div>
      <p>僅篩選指派群組。總體指標、分母與財務數值維持各期完整母體。</p>
    </>}
    {view.unknown && <p role="note">部分指派群組的來源版本或六欄格式不可判讀，未列入篩選選項。</p>}
    {view.active && view.empty && <p role="status">無符合條件的指派群組，請調整或清除群組篩選。</p>}
  </>;
}
