import { useId, useRef, useState } from "react";
import type { CohortView } from "./AnalyticsCohortFilter";
import { evidence, Gaps, indexRows, labels } from "./AnalyticsComparison";
import type { Filters, Metrics, PeriodResult, Query } from "./AnalyticsWorkbench";

export function PeriodHeading({ data, label, formatted }: { data: Metrics; label?: string; formatted?: string }) {
  const { start, end, timezone, as_of } = data.period;
  return <p>{label && <strong>{label} </strong>}{start} 至 {end}（不含） · {timezone}
    {" · "}快照 {label ? as_of : formatted} · 指標口徑 {data.metric_version}</p>;
}

function readStatus(result: PeriodResult["result"] | PeriodResult["economicsResult"] | PeriodResult["drill"]["result"]) {
  if (result.kind === "loading") return "載入中…";
  if (result.kind === "error") return result.forbidden ? "權限不足" : "讀取失敗，請重試。";
  return null;
}

function PeriodGaps({ period, filters, label, view, waiting }: {
  period: PeriodResult; filters: Filters; label: string; view: CohortView; waiting?: boolean;
}) {
  const { column, selection, drill, economics, economicsResult, costs } = period;
  if (!column) return <p><strong>{label}</strong> {filters.period_start} 至 {filters.period_end}（不含） · Asia/Taipei ·
    {waiting ? "尚未取得分析期快照，未查詢基準期。" : readStatus(period.result)}</p>;

  const rows = [];
  for (const [key, entry] of indexRows(column.data)) {
    const { metric, group } = entry;
    if (!view.visible(metric, group)) continue;
    const { state, issues, gaps } = evidence(column, entry);
    if (!issues.length && !gaps.length) continue;
    rows.push(<li key={key}>
      <strong>{metric.title}</strong>
      {state === "restricted" ? " · 權限不足" : <>
        {group && <> · {group.key}</>}
        <small>{metric.source} · {metric.source_version?.trim() || "來源版本缺漏"}</small>
        {state === "unavailable" && <small>不可計算（NA）</small>}
        <Gaps gaps={issues} />
        {gaps.length > 0 && <>來源回報<Gaps gaps={gaps} /></>}
      </>}
    </li>);
  }
  if (column.data.can_view_economics) {
    const gaps = economicsResult.kind === "ready" ? economicsResult.value.gaps : [];
    const status = readStatus(economicsResult) ?? (costs === "incompleteTotals" ? labels.missing : economics?.status);
    if (costs !== "complete" || status !== labels.complete || gaps.length) {
      rows.push(<li key="finance"><strong>服務成本與貢獻</strong> · {status}<Gaps gaps={gaps} /></li>);
    }
  }
  if (selection) {
    const gaps = drill.result.kind === "ready" ? drill.result.value.gaps : [];
    const status = readStatus(drill.result);
    if (status || gaps.length) rows.push(<li key="records">
      <strong>{selection.metric.title}來源紀錄</strong> · {selection.metric.source_version}
      {status ? " · " + status : selection.group && " · " + selection.group}
      <Gaps gaps={gaps} />
    </li>);
  }
  return <div>
    <PeriodHeading data={column.data} label={label} />
    {rows.length ? <ul>{rows}</ul> : <p>{column.data.metrics.length ? "目前可見資料未列出缺口。" : "沒有可核對的指標。"}</p>}
  </div>;
}

export function AnalyticsDataGaps({ analysis, baseline, query, view }: {
  analysis: PeriodResult; baseline: PeriodResult; query: Query; view: CohortView;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  function close() {
    setOpen(false);
    trigger.current?.focus();
  }
  return <div onKeyDown={event => {
    if (open && event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
    }
  }}>
    <div className="analytics-controls">
      <button type="button" ref={trigger} aria-expanded={open} aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}>查資料缺口</button>
    </div>
    {open && <section id={id} aria-label="資料缺口">
      <h3>資料缺口</h3>
      <button type="button" autoFocus onClick={close}>關閉資料缺口</button>
      <div aria-live="polite" className={query.baseline ? "analytics-periods" : undefined}>
        <PeriodGaps label="分析期間" period={analysis} filters={query.analysis} view={view} />
        {query.baseline && <PeriodGaps label="基準期間" period={baseline} filters={query.baseline}
          waiting={!analysis.column} view={view} />}
      </div>
    </section>}
  </div>;
}
