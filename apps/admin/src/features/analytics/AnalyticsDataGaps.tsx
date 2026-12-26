import { useId, useRef, useState, useSyncExternalStore } from "react";
import type { CohortView } from "./AnalyticsCohortFilter";
import { evidence, Gaps, indexRows } from "./AnalyticsComparison";
import { DataGapSession } from "./AnalyticsImprovementSession";
import type { Filters, Metrics, PeriodResult, Query } from "./AnalyticsWorkbench";

export type DataGapRequest = {
  scope: "metric" | "economics";
  metric: string | null;
  start: string;
  end: string;
  as_of: string;
  module: "M02" | "M06" | "M10" | "M13" | "M14";
  owner_id: string;
  gap_summary: string;
  expected_version: number;
  idempotency_key: string;
};

export type DataGapPort = {
  expected_version: number;
  dispatch(request: DataGapRequest): Promise<{ state: "not_connected" | "unknown" | "confirmed"; work_id?: string | null }>;
};

const METRIC_GAP_MODULES: Record<string, DataGapRequest["module"]> = {
  eligible_match_rate: "M02",
  recommendation_acceptance_rate: "M02",
  signal_processing_time: "M06",
  research_basis_completeness: "M06",
  valid_delivery_rate: "M13",
  same_source_upgrade_rate: "M10",
  rule_conversion_rate: "M10",
  renewal_rate: "M10",
  retention_rate: "M02",
  automatic_reconciliation_rate: "M14",
  refund_completion_time: "M14",
  service_cost_per_customer: "M13",
  audit_evidence_time: "M14",
  unknown_resolution_time: "M14",
  complaint_rate: "M13",
  first_contact_resolution_rate: "M13",
  obligation_completion_rate: "M13",
};

type DispatchTarget = {
  key: string;
  scope: "metric" | "economics";
  metric: string | null;
  label: string;
  defaultModule: DataGapRequest["module"];
};

function availableGapTargets(analysis: PeriodResult, view: CohortView): DispatchTarget[] {
  const column = analysis.column;
  if (!column) return [];
  const targets: DispatchTarget[] = [];
  if (column.data.can_view_economics) {
    const econHasGap = (analysis.economicsResult.kind === "ready"
      && (analysis.economicsResult.value.state !== "complete" || analysis.economicsResult.value.gaps.length > 0))
      || Boolean(analysis.economics?.gap);
    if (econHasGap) {
      targets.push({ key: "economics", scope: "economics", metric: null, label: "服務成本與貢獻（財務）", defaultModule: "M14" });
    }
  }
  for (const metric of column.data.metrics) {
    if (metric.state === "restricted") continue;
    const hasMetricGap = metric.state === "unavailable" || metric.gaps.length > 0
      || metric.groups.some(group => view.visible(metric, group) && (group.state === "unavailable" || group.gaps.length > 0));
    if (hasMetricGap) {
      targets.push({
        key: "metric:" + metric.id,
        scope: "metric",
        metric: metric.id,
        label: metric.title,
        defaultModule: METRIC_GAP_MODULES[metric.id] ?? "M14",
      });
    }
  }
  return targets;
}

const gapDispatchMessages = {
  idle: "",
  pending: "派工送出中，請勿重送。",
  confirmed: "已建立補件工作",
  unknown: "派工結果未知，請以原鍵查回。",
  not_connected: "補件承接端未接通，尚未建立工作。",
  denied: "權限不足，無法派工。",
  conflict: "版本或缺口狀態已變更，請重新查詢。",
  rejected: "派工欄位驗證未通過，請修正後重試。",
  failed: "派工失敗，請稍後再試。",
};

function DataGapDispatch({ port, analysis, query, view, session }: {
  port: DataGapPort; analysis: PeriodResult; query: Query; view: CohortView; session: DataGapSession;
}) {
  const asOf = analysis.column?.data.period.as_of ?? "";
  const prefix = `${query.analysis.period_start}|${query.analysis.period_end}|${asOf}|`;
  const targets = availableGapTargets(analysis, view);
  const existing = session.activeAttempt(prefix);
  const existingReq = existing?.read()?.request;
  const fallbackTarget: DispatchTarget | undefined = existingReq ? {
    key: existingReq.scope === "economics" ? "economics" : "metric:" + existingReq.metric,
    scope: existingReq.scope,
    metric: existingReq.metric,
    label: existingReq.scope === "economics" ? "服務成本與貢獻（財務）" : (existingReq.metric ?? "指標缺口"),
    defaultModule: existingReq.module,
  } : undefined;
  const allTargets = fallbackTarget && !targets.some(t => t.key === fallbackTarget.key)
    ? [fallbackTarget, ...targets] : targets;
  const [selectedKey, setSelectedKey] = useState(() => fallbackTarget?.key ?? allTargets[0]?.key ?? "");
  const activeTarget = allTargets.find(t => t.key === selectedKey) ?? allTargets[0];
  const attempt = existing ?? session.open(prefix + (activeTarget?.key ?? "none"));
  const submitted = useSyncExternalStore(attempt.subscribe, attempt.read);
  const [ownerId, setOwnerId] = useState(() => submitted?.request.owner_id ?? "");
  const [module, setModule] = useState<DataGapRequest["module"]>(() => submitted?.request.module ?? activeTarget?.defaultModule ?? "M14");
  const [summary, setSummary] = useState(() => submitted?.request.gap_summary ?? "");
  const busy = useRef(false);

  if (!activeTarget && !submitted) return null;

  const changed = submitted && submitted.request.expected_version !== port.expected_version;
  const status: keyof typeof gapDispatchMessages = changed ? "conflict" : submitted?.state ?? "idle";
  const workId = !changed ? submitted?.work ?? null : null;
  const locked = status === "unknown" || status === "pending";
  const replay = status === "unknown";
  const validOwner = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(ownerId) && /[1-9a-f]/.test(ownerId);
  const canSubmit = Boolean(asOf && activeTarget && validOwner && summary.trim() && !busy.current && !changed);

  function selectTarget(nextKey: string) {
    setSelectedKey(nextKey);
    const next = allTargets.find(t => t.key === nextKey);
    if (next) setModule(next.defaultModule);
  }

  async function submit(useReplay: boolean) {
    if (busy.current || !asOf) return;
    const req: DataGapRequest | undefined = useReplay ? submitted?.request : (activeTarget ? {
      scope: activeTarget.scope,
      metric: activeTarget.metric,
      start: query.analysis.period_start,
      end: query.analysis.period_end,
      as_of: asOf,
      module,
      owner_id: ownerId,
      gap_summary: summary.trim(),
      expected_version: port.expected_version,
      idempotency_key: crypto.randomUUID(),
    } : undefined);
    if (!req || req.expected_version !== port.expected_version) return;
    if (!useReplay) attempt.reset();
    busy.current = true;
    try {
      await attempt.dispatch(port, req);
    } finally {
      busy.current = false;
    }
  }

  return <section className="analytics-gap-dispatch" aria-label="派補資料來源">
    <h4>派補資料來源</h4>
    <div className="analytics-controls">
      <label>缺口對象<select name="gap_target" value={activeTarget?.key ?? ""} disabled={locked}
        onChange={event => selectTarget(event.target.value)}>
        {allTargets.map(target => <option key={target.key} value={target.key}>{target.label}</option>)}
      </select></label>
      <label>責任模組<select name="gap_module" value={module} disabled={locked}
        onChange={event => setModule(event.target.value as DataGapRequest["module"])}>
        {(["M02", "M06", "M10", "M13", "M14"] as const).map(code => <option key={code} value={code}>{code}</option>)}
      </select></label>
      <label>資料責任人 UUID<input name="gap_owner_id" value={ownerId} readOnly={locked}
        onChange={event => setOwnerId(event.target.value)} /></label>
      <label>缺口說明<input name="gap_summary" value={summary} readOnly={locked}
        onChange={event => setSummary(event.target.value)} /></label>
      {replay
        ? <button type="button" onClick={() => void submit(true)}>以原鍵查回</button>
        : <button type="button" disabled={!canSubmit} onClick={() => void submit(false)}>派補資料來源</button>}
    </div>
    {status !== "idle" && <p role="status">{gapDispatchMessages[status]}{workId ? " · " + workId : ""}</p>}
  </section>;
}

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
  const { column, selection, drill, economics, economicsResult } = period;
  if (!column) return <p><strong>{label}</strong> {filters.period_start} 至 {filters.period_end}（不含） · Asia/Taipei ·
    {waiting ? "尚未取得分析期快照，未查詢基準期。" : readStatus(period.result)}</p>;

  const rows = [];
  for (const [key, entry] of indexRows(column.data)) {
    const { metric, group } = entry;
    if (!view.visible(metric, group)) continue;
    const { state, issues, gaps } = evidence(column, entry);
    if (!issues.length && !gaps.length) continue;
    rows.push(<li key={"metric:" + key}>
      <strong>{metric.title}</strong>
      {state === "restricted" ? " · 權限不足" : <>
        {group && <> · {group.key}</>}
        <small>{metric.source} · {metric.source_version?.trim() || "來源版本缺漏"}</small>
        {(group ?? metric).state === "unavailable" && <small>不可計算（NA）</small>}
        <Gaps gaps={issues} />
        {gaps.length > 0 && <>來源缺口<Gaps gaps={gaps} /></>}
      </>}
    </li>);
  }
  if (column.data.can_view_economics) {
    const gaps = economicsResult.kind === "ready" ? economicsResult.value.gaps : [];
    const status = readStatus(economicsResult) ?? economics?.gap;
    if (status || gaps.length) {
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

export function AnalyticsDataGaps({ analysis, baseline, query, view, dataGapPort, dataGapSession }: {
  analysis: PeriodResult; baseline: PeriodResult; query: Query; view: CohortView;
  dataGapPort?: DataGapPort; dataGapSession?: DataGapSession;
}) {
  const [open, setOpen] = useState(false);
  const [fallbackSession] = useState(() => new DataGapSession());
  const session = dataGapSession ?? fallbackSession;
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
      {dataGapPort && analysis.column && (
        query.analysis.mode === "module_data"
          ? <DataGapDispatch port={dataGapPort} analysis={analysis} query={query} view={view} session={session} />
          : <p>合成對帳情境僅供核對，不可派補正式資料來源。</p>
      )}
    </section>}
  </div>;
}
