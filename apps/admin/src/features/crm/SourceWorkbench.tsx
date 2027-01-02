import { useState } from "react";
import { StatePanel } from "../../shell/states";
import { ScreeningDrawer } from "./ScreeningDrawer";
import {
  SOURCE_NAMES, SOURCES, useSourceCommand, useSourceQuery, type Candidate, type Generation, type Rule, type RuleCommand, type Source, type SourceView,
} from "./sourceApi";
import { handler, label, serviceName, short, time, viewOf, VIEWS, type View } from "./sourceLabels";
import { SourceRules } from "./SourceRules";
import { CommandStatus, SourceError } from "./SourceStatus";

export { SourceError } from "./SourceStatus";
const STORAGE_KEY = "longhao.crm.source";

export function useSourceSelection(asked: string | null = null) {
  const [source, setSource] = useState<Source>(() => {
    const stored = (asked ?? window.sessionStorage.getItem(STORAGE_KEY)) as Source | null;
    return stored && SOURCES.includes(stored) ? stored : "S01";
  });
  const select = (value: Source) => {
    window.sessionStorage.setItem(STORAGE_KEY, value);
    setSource(value);
  };
  return { source, select };
}

type Filter = { view: View | "all" | "transfer" | "correction"; version: number | null };
const ENDED = new Set(["converted", "lost"]);
const segmentsOf = (segments: Record<string, number>) => Object.entries(segments).map(([name, count]) => `${name} ${count}`).join("、") || "無";

/** Opening a case and coming back keeps the list the user was reading. */
function useFilter(source: Source) {
  const slot = `${STORAGE_KEY}.${source}`;
  const [filter, setFilter] = useState<Filter>(() => {
    const stored = JSON.parse(window.sessionStorage.getItem(slot) ?? "null") as Filter | null;
    return stored ?? { view: "all", version: null };
  });
  return [filter, (next: Filter) => {
    window.sessionStorage.setItem(slot, JSON.stringify(next));
    setFilter(next);
  }] as const;
}

export function SourceTabs({ source, select }: { source: Source; select: (value: Source) => void }) {
  return <nav className="m10-source-tabs" aria-label="業務來源">
    {SOURCES.map((value) => <button key={value} type="button" aria-pressed={value === source}
      onClick={() => select(value)}>{value} {SOURCE_NAMES[value]}</button>)}
  </nav>;
}

function Candidates({ rows, explain }: { rows: Candidate[]; explain: (id: string) => void }) {
  return <div className="m10-table-scroll"><table>
    <thead><tr><th scope="col">客戶與現行服務</th><th scope="col">來源事件</th><th scope="col">目標與入選原因</th>
      <th scope="col">聯絡依據</th><th scope="col">規則</th><th scope="col">維護人／承辦</th><th scope="col">指派／成熟</th><th scope="col">結果與負責</th><th scope="col">現有商機</th><th scope="col">說明</th></tr></thead>
    <tbody>{rows.map((row) => {
      const target = row.opportunity_id ?? row.linked_opportunity_id;
      return <tr key={row.signal_id}>
        <td>{short(row.customer_id)}<br />{row.current_service ? serviceName(row.current_service) : "尚無服務"}</td>
        <td>{row.campaign}<br />{time(row.occurred_at)}</td>
        <td>{row.offer?.title ?? "—"}<br />{row.demand?.summary ?? label(row.condition)}</td>
        <td>{row.consent_evidence_id ? label(row.consent_purpose) : "沒有依據"}</td>
        <td>v{row.rule_number}</td>
        <td>{short(row.maintenance_owner_id ?? null)}／{short(row.current_owner_id ?? row.owner_id)}
          {row.current_owner_id && row.owner_id !== row.current_owner_id && <><br />原承辦 {short(row.owner_id)}</>}</td>
        <td>{row.assigned_at ? <>{time(row.assigned_at)}<br />{time(row.mature_at!)}</> : "—"}</td>
        <td>{label(row.outcome ?? row.reason)}
          {row.next_step_due_at && <><br />再接洽 {time(row.next_step_due_at)}</>}
          {row.handler && !row.opportunity_id && <><br />負責：{handler(row.handler)}</>}</td>
        <td>{target ? <a href={`#/crm/opportunities/${target}`}>開啟 {short(target)}</a> : "—"}</td>
        <td><button type="button" onClick={() => explain(row.signal_id)}>篩選說明</button></td>
      </tr>;
    })}</tbody>
  </table></div>;
}

/** What each salesperson already carries and would receive, by customer group, before anything is assigned. */
function Workloads({ config, limits, change }: {
  config: SourceView; limits: Record<string, string> | null; change: (limits: Record<string, string> | null) => void;
}) {
  const loads = config.workloads ?? [];
  return <section aria-label="承辦容量與分層">
    <div className="m10-table-scroll"><table>
      <caption>各業務承接數與客群難度</caption>
      <thead><tr><th scope="col">業務</th><th scope="col">進行中</th><th scope="col">進行中客群</th><th scope="col">預計新增</th>
        <th scope="col">新增客群</th>{limits && <th scope="col">本次上限</th>}</tr></thead>
      <tbody>{loads.map((row) => <tr key={row.owner_id}><th scope="row">{short(row.owner_id)}</th><td>{row.open}</td><td>{segmentsOf(row.segments)}</td>
        <td>{row.proposed}</td><td>{segmentsOf(row.proposed_segments)}</td>
        {limits && <td><input type="number" min={0} required aria-label={`業務 ${short(row.owner_id)} 本次上限`} value={limits[row.owner_id] ?? ""}
          onChange={(event) => change({ ...limits, [row.owner_id]: event.target.value })} /></td>}</tr>)}</tbody>
    </table></div>
    <label><span><input type="checkbox" checked={limits !== null} onChange={(event) =>
      change(event.target.checked ? Object.fromEntries(loads.map((row) => [row.owner_id, String(row.proposed)])) : null)} /> 調整本次承接上限</span></label>
    <p>容量上限由主管逐次決定，正式容量標準待核定。未派者留在待派，不重置首次可派時間。</p>
  </section>;
}

function SourceBoard({ fetcher, source, actorId }: { fetcher: typeof fetch; source: Source; actorId: string }) {
  const path = `/crm/sources/${source}`;
  const { result, reload } = useSourceQuery<SourceView>(fetcher, path);
  const command = useSourceCommand<Rule | Generation>(fetcher, path);
  const [filter, setFilter] = useFilter(source);
  const [receipt, setReceipt] = useState("");
  const [previewed, setPreviewed] = useState(false);
  const [drawer, setDrawer] = useState<{ selected: string | null } | null>(null);
  const [sentVersion, setSentVersion] = useState<number | null>(null);
  const [limits, setLimits] = useState<Record<string, string> | null>(null);

  function finish(response: Rule | Generation | null) {
    if (!response) return;
    if ("decisions" in response) {
      const waiting = response.pending_signal_ids?.length ?? 0;
      setReceipt(`已處理 ${response.decisions.length} 筆，分派 ${response.decisions.filter((row) => row.opportunity_id).length} 筆。${
        waiting ? `容量不足，仍有 ${waiting} 筆待派，更新容量後以同批次續派。` : ""}`);
      setPreviewed(false);
      setLimits(null);
    } else setReceipt(`v${response.number}：${label(response.status)}。`);
    reload();
  }
  const submit = async (endpoint: "rules" | "generations", version: number, body: RuleCommand | { number: number; capacity?: Record<string, number> }, title: string) => {
    setReceipt("");
    setSentVersion(version);
    const response = await command.run(`${path}/${endpoint}`, version, body, title);
    finish(response);
    return response !== null;
  };

  if (result.state === "loading") return <StatePanel kind="loading" title={`${source} ${SOURCE_NAMES[source]}`} />;
  const config = result.state === "ready" ? result.data : result.previous;
  if (!config) return <SourceError error={result.state === "error" ? result.error : null} reload={reload} />;

  const canManage = config.allowed_actions.includes("generate");
  const active = config.rules.find((rule) => rule.number === config.active_rule);
  // A waiting event is in both lists. The fresh preview replaces its earlier result.
  const rows = [...new Map([...config.decisions, ...(canManage ? config.preview : [])].map((row) => [row.signal_id, row])).values()];
  const inVersion = rows.filter((row) => filter.version === null || row.rule_number === filter.version);
  const counted = (view: View) => inVersion.filter((row) => viewOf(row) === view).length;
  const away = new Set(config.unavailable_owner_ids ?? []);
  const open = (row: Candidate) => Boolean(row.opportunity_id) && !ENDED.has(row.opportunity_state ?? "");
  const handovers = inVersion.filter((row) => open(row) && away.has(row.current_owner_id ?? ""));
  const corrections = inVersion.filter((row) => open(row) && row.correction_state === "pending");
  const shown = filter.view === "transfer" ? handovers : filter.view === "correction" ? corrections
    : inVersion.filter((row) => filter.view === "all" || viewOf(row) === filter.view);
  const views = (Object.keys(VIEWS) as View[]).filter((view) => canManage || (view !== "ready" && view !== "excluded"));
  const available = config.feed_state !== "unavailable";
  const ready = rows.filter((row) => viewOf(row) === "ready").length;
  const nobody = ready > 0 && config.workloads !== undefined && config.workloads.length === 0;
  const invalid = limits !== null && Object.values(limits).some((value) => !/^\d{1,6}$/.test(value));
  const duplicated = config.preview?.filter((row) => row.linked_opportunity_id).length ?? 0;

  return <>
    {result.state === "error" && <SourceError error={result.error} reload={reload} />}
    <CommandStatus command={command} version={sentVersion} onReload={() => { command.clear(); reload(); }}
      onQuery={() => void command.query().then(finish)} />
    {receipt && <p role="status">{receipt}</p>}
    <section className="m10-panel" aria-label="機會來源清單">
      <h3>{source} {SOURCE_NAMES[source]}</h3>
      <p>{config.configuration === "synthetic" ? "合成資料" : "已接設定"}・資料時點 {time(config.as_of)}（台北）・
        生效規則 {active ? `v${active.number}` : "尚未核定"}・已分派 {rows.filter((row) => row.opportunity_id).length} 筆</p>
      {canManage && !available && <StatePanel kind="failed" title="來源尚未更新，候選數不可計算" reference={source} retry={reload} />}
      {canManage && !config.assignable && <p role="status" className="m10-notice">
        僅可檢視試算名單，不會分派：{config.blockers.map(label).join("、")}。請交規則負責人完成核定。</p>}
      {canManage && <div className="m10-actions">
        <button type="button" disabled={!config.assignable || !available || result.state === "error"}
          onClick={() => { setPreviewed(true); setFilter({ ...filter, view: "ready" }); }}>預覽可分派名單</button>
        <button type="button" onClick={() => setDrawer({ selected: null })}>查看排除原因</button>
      </div>}
      {previewed && active && <section className="m10-notice" aria-label="分派預覽">
        <p>可分派 {ready} 筆、排除或暫緩 {config.preview.length - ready} 筆，其中 {duplicated} 筆接回原案。</p>
        {nobody ? <p role="alert">無可用承辦。本批 {ready} 筆保留待派，請主管安排具資格的代理後再派。</p>
          : config.workloads && <Workloads config={config} limits={limits} change={setLimits} />}
        <p>確認後固定指派時間與批次分母。分派與接手都不產生成交或獎金。</p>
        <button type="button" disabled={command.busy || !config.preview.length || nobody || invalid}
          onClick={() => void submit("generations", active.revision, { number: active.number, ...(limits
            ? { capacity: Object.fromEntries(Object.entries(limits).map(([owner, value]) => [owner, Number(value)])) } : {}) }, "產生名單並分派")}>產生名單並公平分派</button>
        <button type="button" onClick={() => setPreviewed(false)}>取消</button>
      </section>}
      <div className="m10-source-tabs" role="group" aria-label="工作視圖">
        <button type="button" aria-pressed={filter.view === "all"} onClick={() => setFilter({ ...filter, view: "all" })}>全部 {inVersion.length}</button>
        {views.map((view) => <button key={view} type="button" aria-pressed={filter.view === view}
          onClick={() => setFilter({ ...filter, view })}>{VIEWS[view]} {available || view !== "ready" ? counted(view) : "不可計算"}</button>)}
        {canManage && <button type="button" aria-pressed={filter.view === "transfer"} onClick={() => setFilter({ ...filter, view: "transfer" })}>待轉交 {handovers.length}</button>}
        {canManage && <button type="button" aria-pressed={filter.view === "correction"} onClick={() => setFilter({ ...filter, view: "correction" })}>分母更正申請 {corrections.length}</button>}
      </div>
      <label>規則版本 <select value={filter.version ?? ""} onChange={(event) =>
        setFilter({ ...filter, version: event.target.value ? Number(event.target.value) : null })}>
        <option value="">全部版本</option>{config.rules.map((rule) => <option key={rule.number} value={rule.number}>v{rule.number}</option>)}
      </select></label>
      {canManage && handovers.length > 0 && <p role="status" className="m10-notice">
        轉交中：{handovers.length} 筆的承辦已離職，權限已停止。請開啟原案指定接手人，原指派與績效歷史保留。</p>}
      {shown.length > 0 ? <Candidates rows={shown} explain={(selected) => setDrawer({ selected })} />
        : available && <section role="status"><p>{rows.length ? "目前視圖沒有符合的機會。" : canManage ? "本次規則沒有符合者。" : "目前沒有指派給你的機會。"}
          資料時點 {time(config.as_of)}。{canManage && "可查看排除原因，不能繞過條件補名單。"}</p>
          {rows.length > 0 && <button type="button" onClick={() => setFilter({ view: "all", version: null })}>清除篩選</button>}</section>}
    </section>
    {config.rules.length > 0 || canManage
      ? <SourceRules config={config} source={source} actorId={actorId} busy={command.busy || result.state === "error"}
        send={(rule, body, title) => submit("rules", rule?.revision ?? 1, body, title)} />
      : <p>此來源尚無規則版本。</p>}
    {drawer && <ScreeningDrawer config={config} rows={rows} selected={drawer.selected} actorId={actorId} onClose={() => setDrawer(null)} />}
  </>;
}

export function SourceWorkbench({ fetcher, actorId }: { fetcher: typeof fetch; actorId: string }) {
  const { source, select } = useSourceSelection();
  return <section className="m10-stack" aria-label="業務機會中心">
    <h2>業務機會中心</h2>
    <SourceTabs source={source} select={select} />
    <SourceBoard key={source} fetcher={fetcher} source={source} actorId={actorId} />
  </section>;
}
