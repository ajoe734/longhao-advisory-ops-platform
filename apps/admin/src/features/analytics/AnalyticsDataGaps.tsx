import { useEffect, useId, useRef, useState, useSyncExternalStore } from "react";
import type { CohortView } from "./AnalyticsCohortFilter";
import { evidence, Gaps, indexRows } from "./AnalyticsComparison";
import { DataGapSession } from "./AnalyticsImprovementSession";
import type { Filters, Metrics, PeriodResult, Query } from "./AnalyticsWorkbench";

export type DataGapRequest = {
  scope: "metric" | "economics" | "customer_results" | "forecast";
  metric: string | null;
  group?: string | null;
  source?: string | null;
  service?: string | null;
  rule_version?: string | null;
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
  recover?(request: DataGapRequest): Promise<{ state: "not_connected" | "unknown" | "confirmed"; work_id?: string | null }>;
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
  scope: "metric" | "economics" | "customer_results" | "forecast";
  metric: string | null;
  group: string | null;
  label: string;
  defaultModule: DataGapRequest["module"];
};

function availableGapTargets(analysis: PeriodResult, view: CohortView): DispatchTarget[] {
  const column = analysis.column;
  if (!column) return [];
  const targets: DispatchTarget[] = [];
  if (column.data.can_view_economics && analysis.economicsResult.kind === "ready") {
    const econVal = analysis.economicsResult.value;
    if (econVal.state !== "complete" || econVal.gaps.length > 0) {
      targets.push({ key: "economics", scope: "economics", metric: null, group: null, label: "服務成本與貢獻（財務）", defaultModule: "M14" });
    }
    if (econVal.customer_results && (econVal.customer_results.state !== "complete" || econVal.customer_results.gaps.length > 0)) {
      targets.push({ key: "customer_results", scope: "customer_results", metric: null, group: null, label: "客戶授權實績（財務）", defaultModule: "M02" });
    }
    if (econVal.forecast && (econVal.forecast.state !== "complete" || econVal.forecast.gaps.length > 0)) {
      targets.push({ key: "forecast", scope: "forecast", metric: null, group: null, label: "獨立預測來源（財務）", defaultModule: "M02" });
    }
  }
  for (const metric of column.data.metrics) {
    if (metric.state === "restricted" || !metric.can_drill) continue;
    const defaultModule = METRIC_GAP_MODULES[metric.id] ?? "M14";
    if (metric.state === "unavailable" || metric.gaps.length > 0) {
      targets.push({
        key: "metric:" + metric.id,
        scope: "metric",
        metric: metric.id,
        group: null,
        label: metric.title,
        defaultModule,
      });
    }
    for (const group of metric.groups) {
      if (group.state === "restricted" || !view.visible(metric, group)) continue;
      if (group.state === "unavailable" || group.gaps.length > 0) {
        targets.push({
          key: `metric:${metric.id}|group:${group.key}`,
          scope: "metric",
          metric: metric.id,
          group: group.key,
          label: `${metric.title} · ${group.key}`,
          defaultModule,
        });
      }
    }
  }
  return targets;
}

const gapDispatchMessages = {
  idle: "",
  pending: "派工送出中，請勿重送。",
  confirmed: "已建立補件工作",
  unknown: "派工結果未知，請以原鍵查回。",
  unknown_changed: "派工結果未知（承接版本已變動），請以原鍵查回；若原件未成立則不會以舊版本新增。",
  not_connected: "補件承接端未接通，尚未建立工作。",
  denied: "權限不足，無法派工。",
  conflict: "版本或缺口狀態已變更，請重新查詢。",
  rejected: "派工欄位驗證未通過，請修正後重試。",
  failed: "派工失敗，請稍後再試。",
};

function gapTargetKey(request: DataGapRequest): string {
  return request.scope === "economics"
    ? "economics"
    : request.scope === "customer_results"
      ? "customer_results"
      : request.scope === "forecast"
        ? "forecast"
        : request.group
          ? `metric:${request.metric}|group:${request.group}`
          : "metric:" + request.metric;
}

function DataGapDispatch({ port, analysis, query, view, session }: {
  port: DataGapPort; analysis: PeriodResult; query: Query; view: CohortView; session: DataGapSession;
}) {
  const asOf = analysis.column?.data.period.as_of ?? "";
  // scopePrefix omits as_of only so pending/unknown attempts can be recovered across snapshot refreshes.
  // snapshotPrefix includes as_of so confirmed attempts stay scoped to their snapshot and never block new snapshots or other targets.
  const scopePrefix = JSON.stringify([query.analysis.period_start, query.analysis.period_end, analysis.dimensions]);
  const snapshotPrefix = JSON.stringify([query.analysis.period_start, query.analysis.period_end, asOf, analysis.dimensions]);
  const targets = availableGapTargets(analysis, view);
  const existing = session.activeAttempt(scopePrefix);
  const existingReq = existing?.read()?.request;
  const fallbackTarget: DispatchTarget | undefined = existingReq ? {
    key: gapTargetKey(existingReq),
    scope: existingReq.scope,
    metric: existingReq.metric,
    group: existingReq.group ?? null,
    label: existingReq.scope === "economics"
      ? "服務成本與貢獻（財務）"
      : existingReq.scope === "customer_results"
        ? "客戶授權實績（財務）"
        : existingReq.scope === "forecast"
          ? "獨立預測來源（財務）"
          : existingReq.group
            ? `${existingReq.metric ?? "指標缺口"} · ${existingReq.group}`
            : (existingReq.metric ?? "指標缺口"),
    defaultModule: existingReq.module,
  } : undefined;
  const allTargets = fallbackTarget && !targets.some(t => t.key === fallbackTarget.key)
    ? [fallbackTarget, ...targets] : targets;
  const [selectedKey, setSelectedKey] = useState(() => fallbackTarget?.key ?? allTargets[0]?.key ?? "");
  const activeTarget = allTargets.find(t => t.key === selectedKey) ?? allTargets[0];
  const desiredKey = snapshotPrefix + (activeTarget?.key ?? "none");
  // Hold the current attempt instance in state so terminal failures (403/409/422/not_connected)
  // remain visible after Attempt.finish releases them from the session map.
  const [attempt, setAttempt] = useState(() => existing ?? session.open(desiredKey, scopePrefix));
  const lastAsOf = useRef(asOf);
  useEffect(() => {
    const asOfChanged = lastAsOf.current !== asOf;
    lastAsOf.current = asOf;
    const active = session.activeAttempt(scopePrefix);
    if (active && active !== attempt) {
      setAttempt(active);
      const req = active.read()?.request;
      if (req) {
        setSelectedKey(gapTargetKey(req));
        setOwnerId(req.owner_id);
        setModule(req.module);
        setSummary(req.gap_summary);
      }
      return;
    }
    if (!active && attempt.key !== desiredKey) {
      const snap = attempt.read();
      const keepTerminal = Boolean(
        snap && (attempt.scope === scopePrefix || attempt.key.startsWith(snapshotPrefix)) && (
          snap.state === "denied" || snap.state === "conflict" || snap.state === "rejected"
          || snap.state === "not_connected"
          || (snap.state === "confirmed" && !asOfChanged)
        ) && gapTargetKey(snap.request) === (activeTarget?.key ?? "none"),
      );
      if (!keepTerminal) setAttempt(session.open(desiredKey, scopePrefix));
    }
  }, [session, scopePrefix, snapshotPrefix, desiredKey, attempt, activeTarget, asOf]);
  const submitted = useSyncExternalStore(attempt.subscribe, attempt.read);
  const [ownerId, setOwnerId] = useState(() => submitted?.request.owner_id ?? "");
  const [module, setModule] = useState<DataGapRequest["module"]>(() => submitted?.request.module ?? activeTarget?.defaultModule ?? "M14");
  const lastAutoTargetKey = useRef(activeTarget?.key ?? "");
  useEffect(() => {
    const nextKey = activeTarget?.key ?? "";
    if (!submitted && activeTarget && nextKey && nextKey !== lastAutoTargetKey.current) {
      lastAutoTargetKey.current = nextKey;
      setModule(activeTarget.defaultModule);
    }
  }, [activeTarget, submitted]);
  const [summary, setSummary] = useState(() => submitted?.request.gap_summary ?? "");
  const busy = useRef(false);

  if (!activeTarget && !submitted) {
    return <section className="analytics-gap-dispatch" aria-label="派補資料來源">
      <h4>派補資料來源</h4>
      <p>目前可見分析期間沒有可派補的資料缺口，無法派工。</p>
    </section>;
  }

  const changed = Boolean(submitted && submitted.request.expected_version !== port.expected_version);
  const rawState = submitted?.state ?? "idle";
  const replay = rawState === "unknown";
  const canRecoverChanged = replay && changed && Boolean(port.recover);
  const status: keyof typeof gapDispatchMessages = replay && changed
    ? (canRecoverChanged ? "unknown_changed" : "conflict")
    : (changed && rawState !== "confirmed" ? "conflict" : rawState);
  const workId = rawState === "confirmed" ? submitted?.work ?? null : null;
  const locked = rawState === "unknown" || rawState === "pending" || rawState === "confirmed" || status === "denied" || status === "conflict";
  const targetLocked = rawState === "unknown" || rawState === "pending" || status === "denied" || status === "conflict";
  const validOwner = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(ownerId) && /[1-9a-f]/.test(ownerId);
  const canSubmit = Boolean(asOf && activeTarget && validOwner && summary.trim() && !busy.current && !locked);
  const canReplay = replay && Boolean(port.recover);

  function selectTarget(nextKey: string) {
    if (targetLocked) return;
    setSelectedKey(nextKey);
    const nextAttempt = session.open(snapshotPrefix + nextKey, scopePrefix);
    const nextReq = nextAttempt.read()?.request;
    if (nextReq) {
      setModule(nextReq.module);
      setOwnerId(nextReq.owner_id);
      setSummary(nextReq.gap_summary);
    } else {
      const next = allTargets.find(t => t.key === nextKey);
      if (next) setModule(next.defaultModule);
      if (submitted) setSummary("");
    }
    setAttempt(nextAttempt);
  }

  async function submit(useReplay: boolean) {
    if (busy.current || !asOf) return;
    const isMetric = activeTarget?.scope === "metric";
    const req: DataGapRequest | undefined = useReplay ? submitted?.request : (activeTarget ? {
      scope: activeTarget.scope,
      metric: activeTarget.metric,
      ...(isMetric ? {
        group: activeTarget.group,
        source: query.analysis.source?.trim() || null,
        service: query.analysis.service?.trim() || null,
        rule_version: query.analysis.rule_version?.trim() || null,
      } : {}),
      start: query.analysis.period_start,
      end: query.analysis.period_end,
      as_of: asOf,
      module,
      owner_id: ownerId,
      gap_summary: summary.trim(),
      expected_version: port.expected_version,
      idempotency_key: crypto.randomUUID(),
    } : undefined);
    if (!req) return;
    if (!useReplay && req.expected_version !== port.expected_version) return;
    if (useReplay && !canReplay) return;
    if (!useReplay) attempt.reset();
    busy.current = true;
    try {
      await attempt.run(req, payload => port.dispatch(payload), port.recover?.bind(port));
    } finally {
      busy.current = false;
    }
  }

  return <section className="analytics-gap-dispatch" aria-label="派補資料來源">
    <h4>派補資料來源</h4>
    <div className="analytics-controls">
      <label>缺口對象<select name="gap_target" value={activeTarget?.key ?? ""} disabled={targetLocked}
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
      {canReplay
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
    if (economicsResult.kind === "ready") {
      const cr = economicsResult.value.customer_results;
      if (cr && (cr.state !== "complete" || cr.gaps.length > 0)) {
        rows.push(<li key="customer_results">
          <strong>客戶授權實績</strong>
          {cr.state === "unavailable" && <> · <small>不可計算（未知）</small></>}
          <Gaps gaps={cr.gaps} />
        </li>);
      }
      const fc = economicsResult.value.forecast;
      if (fc && (fc.state !== "complete" || fc.gaps.length > 0)) {
        rows.push(<li key="forecast">
          <strong>獨立預測</strong>
          {fc.state === "unavailable" && <> · <small>不可計算（未知）</small></>}
          <Gaps gaps={fc.gaps} />
        </li>);
      }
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

const sessionIds = new WeakMap<DataGapSession, number>();
let nextSessionId = 1;
function dataGapSessionKey(session: DataGapSession): number {
  let id = sessionIds.get(session);
  if (id === undefined) {
    id = nextSessionId++;
    sessionIds.set(session, id);
  }
  return id;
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
          ? <DataGapDispatch key={dataGapSessionKey(session)} port={dataGapPort} analysis={analysis} query={query} view={view} session={session} />
          : <p>合成對帳情境僅供核對，不可派補正式資料來源。</p>
      )}
    </section>}
  </div>;
}
