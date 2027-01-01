import { ImprovementSession } from "./AnalyticsImprovementSession";
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { ComparisonSummary, hasVersion, isAmount } from "./AnalyticsComparison";
import { instantMicros, validDay } from "./AnalyticsTime";
import type { PeriodResult, RecordPage } from "./AnalyticsWorkbench";

export type Selection = PeriodResult["dimensions"] & { metric: string; group: string | null; record_id: string; start: string; end: string; as_of: string };
type Evidence = Omit<RecordPage["records"][number]["sources"][number], "link">;
type Source = {
  selection: Selection; metric_version: string; source_version: string; rule_versions: string[];
  value: string; numerator: string; denominator: string; unit: string; evidence: Evidence[];
};
const empty = { owner_id: "", problem: "", measure: "", target: "", observe_from: "", observe_until: "" };
type Draft = typeof empty;
export type ImprovementModule = "M10" | "M13" | "M06" | "M14";
type Request = Draft & {
  selection: Selection; module: ImprovementModule; fingerprint: string; expected_version: number; idempotency_key: string;
};
export type ComparisonPeriod = {
  start: string; end: string; as_of: string; group: string | null;
  metric_version: string; source_version: string; rule_versions: string[];
  record_ids: string[]; population_digest: string; numerator: string; denominator: string;
  accounting: null | {
    policy_state: "TBD" | "approved"; currency: string | null; statement_version: string | null;
    recognized: string | null; collected: string | null; refunded: string | null; commission_paid: string | null;
    direct_cost: string | null; shared_cost: string | null; total_cost: string | null; contribution: string | null;
    evidence_digest: string; gaps: string[];
  };
  quality: { metric: string; group: string | null; source_version: string; value: string; numerator: string; denominator: string }[];
};

export type ImprovementComparison = {
  selection: Selection | null;
  baseline: ComparisonPeriod | null;
  followup: ComparisonPeriod | null;
  contribution_delta: string | null;
  state: "not_connected" | "comparable" | "immature" | "not_comparable";
  comparable: boolean;
  work_id: string;
  metric: string | null;
  unit: "TWD" | "minutes" | "ratio" | null;
  as_of: string | null;
  baseline_value: string | null;
  followup_value: string | null;
  delta: string | null;
  target: string | null;
  target_met: boolean | null;
  policy_state: string | null;
  reasons: string[];
};

const MODULE_OWNERS: Record<string, ImprovementModule> = {
  same_source_upgrade_rate: "M10",
  rule_conversion_rate: "M10",
  renewal_rate: "M10",
  retention_rate: "M10",
  service_cost_per_customer: "M13",
  complaint_rate: "M13",
  first_contact_resolution_rate: "M13",
  obligation_completion_rate: "M13",
  research_basis_completeness: "M06",
  automatic_reconciliation_rate: "M14",
};
const GROUPED_COHORT_METRICS = new Set(["same_source_upgrade_rate", "rule_conversion_rate", "renewal_rate"]);
const UNGROUPED_HANDOFF_METRICS = new Set([
  "research_basis_completeness",
  "automatic_reconciliation_rate",
  "complaint_rate",
  "first_contact_resolution_rate",
  "obligation_completion_rate",
]);

export type ImprovementWorkRef = {
  work_id: string;
  metric?: string | null;
  selection?: Selection;
  label?: string | null;
  observe_from?: string | null;
  observe_until?: string | null;
};

export type ImprovementReader = {
  compare?(workId: string, asOf?: string): Promise<ImprovementComparison>;
  works?: readonly ImprovementWorkRef[];
  listWorks?(): Promise<readonly ImprovementWorkRef[]>;
};

export type ImprovementPort = ImprovementReader & {
  expected_version: number;
  preview(selection: Selection): Promise<Source & { fingerprint: string }>;
  submit(request: Request): Promise<{ state: "not_connected" | "unknown" | "confirmed"; work_id?: string | null }>;
  recover?(request: Request): Promise<{ state: "not_connected" | "unknown" | "confirmed"; work_id?: string | null }>;
};

function bind(view: PeriodResult) {
  const { selection, drill, column } = view;
  if (!column || !selection || drill.result.kind !== "ready") return;
  const metric = column.data.metrics.find(item => item.id === selection.metric.id);
  if (!metric || !MODULE_OWNERS[metric.id]) return;
  const { period, metric_version, mode } = column.data;
  const cost = metric.id === "service_cost_per_customer";
  const ungrouped = UNGROUPED_HANDOFF_METRICS.has(metric.id);
  const groupedCohort = GROUPED_COHORT_METRICS.has(metric.id);
  if (ungrouped) {
    if (selection.group !== undefined || metric.groups.length > 0 || metric.unit !== "ratio") return;
  } else {
    if (!selection.group) return;
    if (cost ? !column.data.can_view_economics || view.costs !== "complete" || metric.unit !== "TWD" :
      !(groupedCohort || metric.id === "retention_rate") || metric.unit !== "ratio") return;
  }
  const target = ungrouped ? metric : metric.groups.find(g => g.key === selection.group);
  const page = drill.result.value;
  if (mode !== "module_data" || !metric.can_drill || metric.state === "unavailable" || target?.state !== "complete" ||
      (!ungrouped && Array.from(selection.group!).length > 200) || target.pending !== 0 || target.gaps.length || page.gaps.length ||
      !isAmount(target.value) || !isAmount(target.numerator) || !isAmount(target.denominator) ||
      page.total !== target.observations || !page.records.length || new Set(page.records.map(r => r.id)).size !== page.records.length ||
      page.records.some(r => !r.id.trim() || r.state !== "observed" || !r.sources.length ||
        r.sources.some(s => !s.version.trim() || !s.id.trim() || !s.module.trim() || !s.resource.trim()))) return;
  const rules = new Set<string>();
  for (const row of page.records) {
    if (cost) {
      if (!["online_model", "standard_advisory", "guided_member"].includes(selection.group!) || row.id !== selection.group || !row.sources.some(s => s.module === "M14" &&
        s.resource === "active_contract_service" && s.version === metric.source_version)) return;
      rules.add(metric_version);
    } else if (groupedCohort) {
      // Only the extended record contract carries the S05 decision rule revision.
      const resource = metric.id === "renewal_rate" && "outcome" in row ? "source_rule" : "source_generation";
      const refs = row.sources.filter(s => s.module === "M10" && s.resource === resource);
      if (!refs.length) return;
      refs.forEach(s => rules.add(s.version));
    } else {
      rules.add(metric_version);
    }
  }
  if (rules.size !== 1) return;
  const { value, numerator, denominator } = target;
  const groupKey = ungrouped ? null : selection.group!;
  const sources: Source[] = page.records.map(row => ({
    selection: { ...view.dimensions, metric: metric.id, group: groupKey, record_id: row.id, start: period.start, end: period.end, as_of: period.as_of },
    metric_version, source_version: page.source_version, rule_versions: [...rules], unit: metric.unit,
    value, numerator, denominator,
    evidence: row.sources.map(({ module, resource, id, version, at }) => ({ module, resource, id, version, at })),
  }));
  return sources;
}

function sameSelection(a: Selection, b: Selection) {
  return a.metric === b.metric && a.group === b.group && a.record_id === b.record_id &&
    a.start === b.start && a.end === b.end && a.as_of === b.as_of &&
    a.source === b.source && a.service === b.service && a.rule_version === b.rule_version;
}

function matches(source: Source, preview: Source) {
  const same = <T extends object>(a: T, b: T) => (Object.keys(a) as (keyof T)[]).every(k => a[k] === b[k]);
  return sameSelection(source.selection, preview.selection) && source.metric_version === preview.metric_version &&
    source.source_version === preview.source_version && source.unit === preview.unit && source.value === preview.value &&
    source.numerator === preview.numerator && source.denominator === preview.denominator &&
    preview.rule_versions.length === 1 && preview.rule_versions[0] === source.rule_versions[0] &&
    source.evidence.length === preview.evidence.length && source.evidence.every((ref, i) => same(ref, preview.evidence[i]!));
}

function validate(d: Draft, source: Source) {
  if (!/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(d.owner_id) || !/[1-9a-f]/.test(d.owner_id))
    return "請填寫責任人的非零小寫 UUID。";
  if (![d.problem, d.measure].every(text => text.trim() && Array.from(text).length <= 1000))
    return "請填寫問題與措施，各限 1000 字。";
  if (!/^\d{1,18}(\.\d{1,6})?$/.test(d.target) || (source.unit === "ratio" && Number(d.target) > 1))
    return "請填寫非負目標，整數最多 18 位、小數最多 6 位，比例不得超過 1。";
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Taipei" }).format(new Date(source.selection.as_of));
  if (!validDay(d.observe_from) || !validDay(d.observe_until) || d.observe_from >= d.observe_until ||
      d.observe_from < source.selection.end || d.observe_from <= day ||
      Date.parse(d.observe_until) - Date.parse(d.observe_from) > 366 * 86_400_000)
    return "觀察起日須在台北快照日之後且不早於分析迄日，迄日須晚於起日，最長 366 天。";
}

const messages = {
  draft: "草稿僅留在本畫面，切換來源或離開將清除。",
  checking: "正在核對完整群組與來源。", ready: "來源已核對，請確認提案。",
  pending: "送出中，請勿重送。", unknown: "結果未知。僅以原鍵查回，不會新增工作。",
  unknown_changed: "結果未知（承接版本已變動）。僅以原鍵查回，不會新增工作。",
  denied: "權限不足，請重新核對權限並套用查詢。", conflict: "版本或來源不一致，請重新套用查詢。",
  rejected: "提案驗證未通過，請修正草稿後重新核對來源。",
  failed: "無法核對來源，請稍後再核對。", not_connected: "承接端未接通，尚未建立工作。",
  confirmed: "已確認改善工作",
};

function compareErrorMessage(failure: unknown): string {
  const status = (failure as { status?: number } | null)?.status;
  if (status === 401 || status === 403) return "權限不足，無法比較此改善工作。";
  if (status === 404) return "找不到指定的改善工作。";
  return "無法讀取改善觀察期比較，請稍後再試。";
}

function validAccounting(ledger: ComparisonPeriod["accounting"], canView: boolean) {
  if (!ledger) return true;
  if (!canView || !/^[a-f0-9]{64}$/.test(ledger.evidence_digest)) return false;
  if (ledger.policy_state !== "approved" || !hasVersion(ledger.statement_version)) {
    return [ledger.direct_cost, ledger.shared_cost, ledger.total_cost, ledger.contribution].every(v => v === null);
  }
  return ledger.contribution === null || (isAmount(ledger.contribution) && !ledger.gaps.length && !!ledger.currency &&
    isAmount(ledger.refunded) && isAmount(ledger.commission_paid) && isAmount(ledger.total_cost) && isAmount(ledger.recognized));
}

function matchesWork(result: ImprovementComparison, work: ImprovementWorkRef, canViewEconomics: boolean, asOf?: string) {
  if (result.work_id !== work.work_id || (result.metric && work.metric && result.metric !== work.metric)) return false;
  if (!result.comparable) return result.state !== "comparable" && Array.isArray(result.reasons);
  const { baseline: before, followup: after, selection } = result;
  if (result.state !== "comparable" || !before || !after || !selection || !result.as_of ||
      (asOf && instantMicros(result.as_of) !== instantMicros(asOf)) ||
      (work.selection && !sameSelection(work.selection, selection)) || result.metric !== selection.metric ||
      (work.observe_from && work.observe_from !== after.start) || (work.observe_until && work.observe_until !== after.end) ||
      selection.start !== before.start || selection.end !== before.end || selection.as_of !== before.as_of ||
      selection.group !== before.group || before.end > after.start || after.as_of !== result.as_of ||
      !before.record_ids.includes(selection.record_id) || before.population_digest === after.population_digest ||
      before.metric_version !== after.metric_version || before.source_version !== after.source_version ||
      before.rule_versions.length !== 1 || after.rule_versions.length !== 1 || before.rule_versions[0] !== after.rule_versions[0]) return false;
  if (GROUPED_COHORT_METRICS.has(selection.metric)) {
    const ids = new Set(before.record_ids);
    if (after.record_ids.some(id => ids.has(id))) return false;
  }
  if (result.contribution_delta !== null) {
    const a = before.accounting, b = after.accounting;
    if (!a || !b || !isAmount(result.contribution_delta) || !isAmount(a.contribution) || !isAmount(b.contribution) ||
        a.currency !== b.currency || a.statement_version !== b.statement_version) return false;
  }
  return [before, after].every(period =>
    validDay(period.start) && validDay(period.end) && period.start < period.end &&
    instantMicros(period.as_of) !== null && Date.parse(period.as_of) >= Date.parse(period.end + "T00:00:00+08:00") &&
    hasVersion(period.metric_version) && hasVersion(period.source_version) && hasVersion(period.rule_versions[0]) &&
    period.record_ids.length > 0 && period.record_ids.every(id => id.trim()) &&
    new Set(period.record_ids).size === period.record_ids.length && /^[a-f0-9]{64}$/.test(period.population_digest) &&
    Array.isArray(period.quality) && period.quality.every(q => hasVersion(q.source_version) && isAmount(q.value)) &&
    validAccounting(period.accounting, canViewEconomics));
}

function useGuardedComparison(
  work: ImprovementWorkRef | undefined,
  asOf: string | undefined,
  port: ImprovementReader | undefined,
  session: ImprovementSession,
  canViewEconomics: boolean,
) {
  const workId = work?.work_id ?? "";
  const [comparison, setComparison] = useState<ImprovementComparison | null>(null);
  const [compareError, setCompareError] = useState("");
  const seqRef = useRef(0);
  const ctxRef = useRef({ workId, asOf, port, session, mounted: true });
  ctxRef.current = { workId, asOf, port, session, mounted: true };

  useEffect(() => () => {
    ctxRef.current.mounted = false;
    seqRef.current += 1;
  }, []);

  useEffect(() => {
    seqRef.current += 1;
    setComparison(null);
    setCompareError("");
  }, [workId, asOf, port, session, canViewEconomics]);

  async function runCompare() {
    if (!port?.compare || !work || !workId) return;
    const reqSeq = ++seqRef.current;
    const reqWorkId = workId;
    const reqAsOf = asOf;
    const reqPort = port;
    const reqSession = session;
    const isCurrent = () =>
      ctxRef.current.mounted &&
      seqRef.current === reqSeq &&
      ctxRef.current.workId === reqWorkId &&
      ctxRef.current.asOf === reqAsOf &&
      ctxRef.current.port === reqPort &&
      ctxRef.current.session === reqSession;
    setCompareError("");
    setComparison(null);
    try {
      const result = await reqPort.compare!(reqWorkId, reqAsOf);
      if (!isCurrent()) return;
      if (!matchesWork(result, work, canViewEconomics, reqAsOf)) {
        setComparison(null);
        setCompareError("無法讀取改善觀察期比較，請稍後再試。");
        return;
      }
      setComparison(result);
    } catch (failure) {
      if (!isCurrent()) return;
      setComparison(null);
      setCompareError(compareErrorMessage(failure));
    }
  }

  return { comparison, compareError, runCompare };
}

type Connection = { port?: ImprovementPort; session: ImprovementSession };

function viewFilters({ source, service, rule_version }: Selection) {
  return (source || service || rule_version) && <p>來源 {source ?? "全部"} · 服務 {service ?? "全部"} · 規則篩選 {rule_version ?? "全部"}</p>;
}

export type ProposalSourceSummary = Pick<
  Source,
  "metric_version" | "source_version" | "rule_versions" | "value" | "numerator" | "denominator" | "unit"
>;

function sourceSummary(source: Source): ProposalSourceSummary {
  return {
    metric_version: source.metric_version,
    source_version: source.source_version,
    rule_versions: [...source.rule_versions],
    value: source.value,
    numerator: source.numerator,
    denominator: source.denominator,
    unit: source.unit,
  };
}

function proposalScope(source: Source) {
  const { as_of: _asOf, record_id: _recordId, ...rest } = source.selection;
  return JSON.stringify({
    selection: rest,
    metric_version: source.metric_version,
    source_version: source.source_version,
    rule_versions: source.rule_versions,
    unit: source.unit,
  });
}

function Proposal({ source, port, session, close, canViewEconomics }: Connection & { source: Source; close: () => void; canViewEconomics: boolean }) {
  // Recover unresolved proposals across advancing as_of snapshots and record selection changes
  // within the same cohort/source version, while scoping confirmed proposals to their exact snapshot.
  const [attempt] = useState(() =>
    (port ? session : new ImprovementSession()).openPendingOrKey(proposalScope(source), JSON.stringify(source)),
  );
  const submitted = useSyncExternalStore(attempt.subscribe, attempt.read);
  const [draft, setDraft] = useState<Draft>(() => {
    if (!submitted) return empty;
    const { owner_id, problem, measure, target, observe_from, observe_until } = submitted.request;
    return { owner_id, problem, measure, target, observe_from, observe_until };
  });
  const [local, setState] = useState<keyof typeof messages>("draft");
  const changed = Boolean(submitted && submitted.request.expected_version !== port?.expected_version);
  const canRecoverChanged = Boolean(changed && submitted?.state === "unknown" && port?.recover);
  const state: keyof typeof messages = canRecoverChanged
    ? "unknown_changed"
    : (changed && submitted?.state !== "confirmed" ? "conflict" : submitted?.state ?? local);
  const busy = useRef(false);
  const prepared = useRef<{ request: Request; meta: ProposalSourceSummary } | undefined>(undefined);
  const { selection } = source;
  const activeSelection = submitted ? submitted.request.selection : selection;
  const activeSource: ProposalSourceSummary = submitted?.meta ?? source;
  const module: ImprovementModule = MODULE_OWNERS[activeSelection.metric]!;
  const editable = state === "draft" || state === "rejected" || state === "failed" || state === "not_connected";
  const replay = state === "unknown" || state === "unknown_changed";
  const error = replay ? undefined : validate(draft, source);
  const send = state === "ready" || replay;
  async function act() {
    if (!port || busy.current || error || (!editable && !send)) return;
    busy.current = true;
    try {
      if (!send) {
        attempt.reset();
        setState("checking");
        const version = port.expected_version;
        const preview = await port.preview({ ...selection });
        if (!matches(source, preview) || !/^[a-f0-9]{64}$/.test(preview.fingerprint) ||
            !Number.isSafeInteger(version) || version < 0) return setState("conflict");
        prepared.current = {
          request: { ...draft, module, selection: { ...selection }, fingerprint: preview.fingerprint,
            expected_version: version, idempotency_key: crypto.randomUUID() },
          meta: sourceSummary(source),
        };
        return setState("ready");
      }
      const request = replay ? submitted?.request : prepared.current?.request;
      const meta = replay ? submitted?.meta : prepared.current?.meta;
      if (!request || (!canRecoverChanged && request.expected_version !== port.expected_version)) return setState("conflict");
      await attempt.run(request, payload => port.submit(payload), port.recover?.bind(port), meta);
    } catch (failure) {
      const status = (failure as { status?: number } | null)?.status;
      if (status === 401 || status === 403) setState("denied");
      else if (status === 409 || status === 412) setState("conflict");
      else setState("failed");
    } finally {
      busy.current = false;
    }
  }
  function field(name: keyof Draft, label: string, type = "text") {
    return <label>{label}<input name={name} type={type} required value={draft[name]} readOnly={!editable}
      aria-describedby="improvement-validation" onChange={e => setDraft({ ...draft, [name]: e.target.value })} /></label>;
  }
  const { comparison, compareError, runCompare } = useGuardedComparison(
    submitted?.work ? { work_id: submitted.work, selection: submitted.request.selection, observe_from: submitted.request.observe_from,
      observe_until: submitted.request.observe_until } : undefined,
    undefined, port, session, canViewEconomics,
  );
  return <><form aria-label="改善提案" onSubmit={event => event.preventDefault()}>
    <h4>改善提案 · 責任模組 {module}</h4>
    <p>{activeSelection.metric} · 群組 {activeSelection.group ?? "整體"} · 紀錄 {activeSelection.record_id}</p>
    <p>台北時間 {activeSelection.start} 至 {activeSelection.end}（不含） · 快照 {activeSelection.as_of}</p>
    {viewFilters(activeSelection)}
    <p>指標版本 {activeSource.metric_version} · 來源版本 {activeSource.source_version} · 規則 {activeSource.rule_versions.join("、")}</p>
    <p>原值 {activeSource.value} {activeSource.unit}（{activeSource.numerator} / {activeSource.denominator}）</p>
    <div className="analytics-controls">
      {field("owner_id", "責任人 UUID")}{field("problem", "問題")}{field("measure", "改善措施")}
      {field("target", activeSource.unit === "ratio" ? "目標比例（0–1）" : "目標（新臺幣）")}
      {field("observe_from", "觀察起日（台北）", "date")}{field("observe_until", "觀察迄日（不含）", "date")}
    </div>
    <p id="improvement-validation" aria-live="polite">{error}</p>
    <p role="status">{messages[port ? state : "not_connected"]} {state === "confirmed" && submitted?.work} {!port && messages.draft}</p>
    <div className="analytics-controls">
      {port && (editable || send) && <button type="button" disabled={!!error || (replay && !port.recover)} onClick={act}>
        {replay ? "以原提案查回並續辦" : send ? "送出改善提案" : "核對改善來源"}
      </button>}
      {state === "ready" && <button type="button" onClick={() => setState("draft")}>返回編輯</button>}
      {!replay && state !== "pending" && <button type="button" onClick={() => { if (state === "confirmed") attempt.release(); close(); }}>關閉提案</button>}
    </div>
  </form>
  {state === "confirmed" && submitted?.work && port?.compare && <section className="analytics-subsection" aria-label="改善觀察期比較">
    <button type="button" onClick={() => void runCompare()}>比較觀察期結果</button>
    {compareError && <p role="alert">{compareError}</p>}
    {comparison && <ComparisonSummary comparison={comparison} />}
  </section>}</>;
}

export function AnalyticsImprovementComparison({ view, port, session }: { port: ImprovementReader; session: ImprovementSession; view: PeriodResult }) {
  const sessionWorks = useSyncExternalStore(session.subscribeWorks, session.readWorks);
  const [loadedWorks, setLoadedWorks] = useState<readonly ImprovementWorkRef[]>([]);
  const [loadError, setLoadError] = useState("");
  useEffect(() => {
    setLoadedWorks([]);
    setLoadError("");
    if (!port?.listWorks) return;
    let cancelled = false;
    void port.listWorks().then(items => {
      if (!cancelled) setLoadedWorks(Array.isArray(items) ? items : []);
    }).catch(failure => {
      if (!cancelled) {
        setLoadedWorks([]);
        setLoadError(compareErrorMessage(failure));
      }
    });
    return () => { cancelled = true; };
  }, [port, session]);

  const metricsById = useMemo(() => {
    const map = new Map<string, { state: string; can_drill: boolean; title: string }>();
    for (const metric of view.column?.data.metrics ?? []) {
      map.set(metric.id, { state: metric.state, can_drill: metric.can_drill, title: metric.title });
    }
    return map;
  }, [view.column]);

  const works = useMemo(() => {
    const merged = new Map<string, ImprovementWorkRef>();
    for (const ref of [...(port?.works ?? []), ...loadedWorks, ...sessionWorks]) {
      const id = ref.work_id?.trim();
      if (!id) continue;
      if (ref.metric) {
        if (ref.metric === "service_cost_per_customer" && !view.column?.data.can_view_economics) continue;
        const meta = metricsById.get(ref.metric);
        if (!meta || meta.state === "restricted" || !meta.can_drill) continue;
      }
      const existing = merged.get(id);
      if (!existing) merged.set(id, { ...ref, work_id: id });
      else if (ref.selection && !existing.selection) merged.set(id, { ...existing, selection: ref.selection });
    }
    return [...merged.values()];
  }, [port?.works, loadedWorks, sessionWorks, metricsById, view.column?.data.can_view_economics]);

  const [selectedWorkId, setSelectedWorkId] = useState("");
  const activeWorkId = works.some(w => w.work_id === selectedWorkId) ? selectedWorkId : (works[0]?.work_id ?? "");
  const asOf = view.column?.data.period.as_of;
  const { comparison, compareError, runCompare } = useGuardedComparison(
    works.find(work => work.work_id === activeWorkId), asOf, port, session, !!view.column?.data.can_view_economics,
  );

  if (!port?.compare || !view.column) return null;

  return <section className="analytics-subsection" aria-label="既有改善觀察期比較">
    <h4>既有改善觀察期比較</h4>
    {loadError && <p role="alert">{loadError}</p>}
    {works.length === 0 ? <p>目前沒有可比較的既有改善工作。</p> : <div className="analytics-controls">
      <label>既有改善工作<select name="improvement_work_id" value={activeWorkId}
        onChange={event => setSelectedWorkId(event.target.value)}>
        {works.map(work => {
          const metricLabel = work.metric ? (metricsById.get(work.metric)?.title ?? work.metric) : "";
          const windowLabel = work.observe_from && work.observe_until ? `${work.observe_from}～${work.observe_until}` : "";
          const text = [work.work_id, work.label || metricLabel, windowLabel].filter(Boolean).join(" · ");
          return <option key={work.work_id} value={work.work_id}>{text}</option>;
        })}
      </select></label>
      <button type="button" onClick={() => void runCompare()}>比較觀察期結果</button>
    </div>}
    {compareError && <p role="alert">{compareError}</p>}
    {comparison && <ComparisonSummary comparison={comparison} />}
  </section>;
}

export function AnalyticsImprovementHandoff({ view, port, session }: Connection & { view: PeriodResult }) {
  const sources = bind(view);
  if (!sources) return null;
  return <SourcePicker key={JSON.stringify(sources)} sources={sources} canViewEconomics={!!view.column?.data.can_view_economics} port={port} session={session} />;
}

function SourcePicker({ sources, port, session, canViewEconomics }: Connection & { sources: Source[]; canViewEconomics: boolean }) {
  const record = useRef<HTMLSelectElement>(null);
  const [opened, setOpened] = useState<Connection & { index: number }>();
  const active = opened && opened.port === port && opened.session === session && sources[opened.index];
  if (active) return <Proposal canViewEconomics={canViewEconomics} session={session} source={active} port={port} close={() => setOpened(undefined)} />;
  return <div className="analytics-controls">
    <label>改善依據<select ref={record} name="record">
      {sources.map(({ selection }, index) => <option key={selection.record_id} value={index}>{selection.record_id}</option>)}
    </select></label>
    <button type="button" onClick={() => {
      if (record.current) setOpened({ index: record.current.selectedIndex, port, session });
    }}>提出改善</button>
  </div>;
}
