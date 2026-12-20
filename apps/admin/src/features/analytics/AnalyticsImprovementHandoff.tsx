import { ImprovementSession } from "./AnalyticsImprovementSession";
import { useRef, useState, useSyncExternalStore } from "react";
import { isAmount } from "./AnalyticsComparison";
import { validDay } from "./AnalyticsTime";
import type { PeriodResult, RecordPage } from "./AnalyticsWorkbench";

export type Selection = { metric: string; group: string; record_id: string; start: string; end: string; as_of: string };
type Evidence = Omit<RecordPage["records"][number]["sources"][number], "link">;
type Source = {
  selection: Selection; metric_version: string; source_version: string; rule_versions: string[];
  value: string; numerator: string; denominator: string; unit: string; evidence: Evidence[];
};
const empty = { owner_id: "", problem: "", measure: "", target: "", observe_from: "", observe_until: "" };
type Draft = typeof empty;
type Request = Draft & {
  selection: Selection; module: "M10" | "M13"; fingerprint: string; expected_version: number; idempotency_key: string;
};

// Local adapter seam only. Target version must come from authorized target state.
export type ImprovementPort = {
  expected_version: number;
  preview(selection: Selection): Promise<Source & { fingerprint: string }>;
  submit(request: Request): Promise<{ state: "not_connected" | "unknown" | "confirmed"; work_id?: string | null }>;
};

function bind(view: PeriodResult) {
  const { selection, drill, column } = view;
  if (!column || !selection?.group || drill.result.kind !== "ready") return;
  const metric = column.data.metrics.find(item => item.id === selection.metric.id);
  if (!metric) return;
  const { period, metric_version, mode } = column.data;
  const group = metric.groups.find(g => g.key === selection.group);
  const page = drill.result.value;
  const cost = metric.id === "service_cost_per_customer";
  if (cost ? view.costs !== "complete" || metric.unit !== "TWD" :
    !["same_source_upgrade_rate", "rule_conversion_rate", "renewal_rate"].includes(metric.id) || metric.unit !== "ratio") return;
  if (mode !== "module_data" || !metric.can_drill || metric.state === "unavailable" || group?.state !== "complete" ||
      Array.from(group.key).length > 200 || group.pending !== 0 || group.gaps.length || page.gaps.length ||
      !isAmount(group.value) || !isAmount(group.numerator) || !isAmount(group.denominator) ||
      page.total !== group.observations || !page.records.length || new Set(page.records.map(r => r.id)).size !== page.records.length ||
      page.records.some(r => !r.id.trim() || r.state !== "observed" || !r.sources.length ||
        r.sources.some(s => !s.version.trim() || !s.id.trim() || !s.module.trim() || !s.resource.trim()))) return;
  const rules = new Set<string>();
  for (const row of page.records) {
    if (cost) {
      if (!["online_model", "standard_advisory", "guided_member"].includes(group.key) || row.id !== group.key || !row.sources.some(s => s.module === "M14" &&
        s.resource === "active_contract_service" && s.version === metric.source_version)) return;
      rules.add(metric_version);
    } else {
      const refs = row.sources.filter(s => s.module === "M10" && s.resource === "source_generation");
      if (!refs.length) return;
      refs.forEach(s => rules.add(s.version));
    }
  }
  if (rules.size !== 1) return;
  const { value, numerator, denominator } = group;
  const sources: Source[] = page.records.map(row => ({
    selection: { metric: metric.id, group: group.key, record_id: row.id, start: period.start, end: period.end, as_of: period.as_of },
    metric_version, source_version: page.source_version, rule_versions: [...rules], unit: metric.unit,
    value, numerator, denominator,
    evidence: row.sources.map(({ module, resource, id, version, at }) => ({ module, resource, id, version, at })),
  }));
  return sources;
}

function matches(source: Source, preview: Source) {
  const same = <T extends object>(a: T, b: T) => (Object.keys(a) as (keyof T)[]).every(k => a[k] === b[k]);
  return same(source.selection, preview.selection) && source.metric_version === preview.metric_version &&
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
      d.observe_from < source.selection.end || d.observe_from <= day)
    return "觀察起日須在台北快照日之後且不早於分析迄日，迄日須晚於起日。";
}

const messages = {
  draft: "草稿僅留在本畫面，切換來源或離開將清除。",
  checking: "正在核對完整群組與來源。", ready: "來源已核對，請確認提案。",
  pending: "送出中，請勿重送。", unknown: "結果未知。請用原提案查回，確認不存在時才會建立。",
  denied: "權限不足，請重新核對權限並套用查詢。", conflict: "版本或來源不一致，請重新套用查詢。",
  rejected: "提案驗證未通過，請修正草稿後重新核對來源。",
  failed: "無法核對來源，請稍後再核對。", not_connected: "承接端未接通，尚未建立工作。",
  confirmed: "已確認改善工作",
};

type Connection = { port?: ImprovementPort; session: ImprovementSession };

function Proposal({ source, port, session, close }: Connection & { source: Source; close: () => void }) {
  // bind constructs the complete snapshot in a fixed order, including evidence and versions.
  const [attempt] = useState(() => (port ? session : new ImprovementSession()).open(JSON.stringify(source)));
  const submitted = useSyncExternalStore(attempt.subscribe, attempt.read);
  const [draft, setDraft] = useState<Draft>(() => {
    if (!submitted) return empty;
    const { owner_id, problem, measure, target, observe_from, observe_until } = submitted.request;
    return { owner_id, problem, measure, target, observe_from, observe_until };
  });
  const [local, setState] = useState<keyof typeof messages>("draft");
  const changed = submitted && submitted.request.expected_version !== port?.expected_version;
  const state = changed ? "conflict" : submitted?.state ?? local;
  const busy = useRef(false);
  const prepared = useRef<Request | undefined>(undefined);
  const { selection } = source;
  const module = source.unit === "ratio" ? "M10" : "M13";
  const error = validate(draft, source);
  const editable = state === "draft" || state === "rejected" || state === "failed" || state === "not_connected";
  const replay = state === "unknown";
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
        prepared.current = { ...draft, module, selection: { ...selection }, fingerprint: preview.fingerprint,
          expected_version: version, idempotency_key: crypto.randomUUID() };
        return setState("ready");
      }
      const request = replay ? submitted?.request : prepared.current;
      if (!request || request.expected_version !== port.expected_version) return setState("conflict");
      await attempt.submit(port, request);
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
  return <form aria-label="改善提案" onSubmit={event => event.preventDefault()}>
    <h4>改善提案 · 責任模組 {module}</h4>
    <p>{selection.metric} · 群組 {selection.group} · 紀錄 {selection.record_id}</p>
    <p>台北時間 {selection.start} 至 {selection.end}（不含） · 快照 {selection.as_of}</p>
    <p>指標版本 {source.metric_version} · 來源版本 {source.source_version} · 規則 {source.rule_versions.join("、")}</p>
    <p>原值 {source.value} {source.unit}（{source.numerator} / {source.denominator}）</p>
    <div className="analytics-controls">
      {field("owner_id", "責任人 UUID")}{field("problem", "問題")}{field("measure", "改善措施")}
      {field("target", module === "M10" ? "目標比例（0–1）" : "目標（新臺幣）")}
      {field("observe_from", "觀察起日（台北）", "date")}{field("observe_until", "觀察迄日（不含）", "date")}
    </div>
    <p id="improvement-validation" aria-live="polite">{error}</p>
    <p role="status">{messages[port ? state : "not_connected"]} {!changed && submitted?.work} {!port && messages.draft}</p>
    <div className="analytics-controls">
      {port && (editable || send) && <button type="button" disabled={!!error} onClick={act}>
        {replay ? "以原提案查回並續辦" : send ? "送出改善提案" : "核對改善來源"}
      </button>}
      {state === "ready" && <button type="button" onClick={() => setState("draft")}>返回編輯</button>}
      {!replay && state !== "pending" && <button type="button" onClick={() => { if (state === "confirmed") attempt.release(); close(); }}>關閉提案</button>}
    </div>
  </form>;
}

export function AnalyticsImprovementHandoff({ view, port, session }: Connection & { view: PeriodResult }) {
  const sources = bind(view);
  if (!sources) return null;
  return <SourcePicker key={JSON.stringify(sources)} sources={sources} port={port} session={session} />;
}

function SourcePicker({ sources, port, session }: Connection & { sources: Source[] }) {
  const record = useRef<HTMLSelectElement>(null);
  const [opened, setOpened] = useState<Connection & { index: number }>();
  const active = opened && opened.port === port && opened.session === session && sources[opened.index];
  if (active) return <Proposal session={session} source={active} port={port} close={() => setOpened(undefined)} />;
  return <div className="analytics-controls">
    <label>改善依據<select ref={record} name="record">
      {sources.map(({ selection }, index) => <option key={selection.record_id} value={index}>{selection.record_id}</option>)}
    </select></label>
    <button type="button" onClick={() => {
      if (record.current) setOpened({ index: record.current.selectedIndex, port, session });
    }}>提出改善</button>
  </div>;
}
