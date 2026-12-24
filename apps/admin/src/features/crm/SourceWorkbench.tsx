import { useState } from "react";
import { StatePanel } from "../../shell/states";
import { ScreeningDrawer } from "./ScreeningDrawer";
import {
  SOURCE_NAMES, SOURCES, useSourceCommand, useSourceQuery, type Candidate, type Rule, type RuleCommand, type Source, type SourceView,
} from "./sourceApi";
import { handler, label, serviceNames, short, time, viewOf, VIEWS, type View } from "./sourceLabels";
import { SourceRules } from "./SourceRules";
import { CommandStatus, SourceError } from "./SourceStatus";

export { SourceError } from "./SourceStatus";
const STORAGE_KEY = "longhao.crm.source";

export function useSourceSelection() {
  const [source, setSource] = useState<Source>(() => {
    const stored = window.sessionStorage.getItem(STORAGE_KEY) as Source | null;
    return stored && SOURCES.includes(stored) ? stored : "S01";
  });
  const select = (value: Source) => {
    window.sessionStorage.setItem(STORAGE_KEY, value);
    setSource(value);
  };
  return { source, select };
}

type Filter = { view: View | "all"; version: number | null };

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
      <th scope="col">聯絡依據</th><th scope="col">規則</th><th scope="col">結果與負責</th><th scope="col">現有商機</th><th scope="col">說明</th></tr></thead>
    <tbody>{rows.map((row) => {
      const target = row.opportunity_id ?? row.linked_opportunity_id;
      return <tr key={row.signal_id}>
        <td>{short(row.customer_id)}<br />{row.current_service ? serviceNames[row.current_service] ?? row.current_service : "尚無服務"}</td>
        <td>{row.campaign}<br />{time(row.occurred_at)}</td>
        <td>{row.offer?.title ?? "—"}<br />{row.demand?.summary ?? label(row.condition)}</td>
        <td>{row.consent_evidence_id ? label(row.consent_purpose) : "沒有依據"}</td>
        <td>v{row.rule_number}</td>
        <td>{label(row.outcome ?? row.reason)}
          {row.next_step_due_at && <><br />再接洽 {time(row.next_step_due_at)}</>}
          {row.handler && !row.opportunity_id && <><br />負責：{handler(row.handler)}</>}</td>
        <td>{target ? <a href={`#/crm/opportunities/${target}`}>開啟 {short(target)}</a> : "—"}</td>
        <td><button type="button" onClick={() => explain(row.signal_id)}>篩選說明</button></td>
      </tr>;
    })}</tbody>
  </table></div>;
}

function SourceBoard({ fetcher, source, actorId }: { fetcher: typeof fetch; source: Source; actorId: string }) {
  const path = `/crm/sources/${source}`;
  const { result, reload } = useSourceQuery<SourceView>(fetcher, path);
  const command = useSourceCommand<Rule | { decisions: Candidate[] }>(fetcher, path);
  const [filter, setFilter] = useFilter(source);
  const [receipt, setReceipt] = useState("");
  const [previewed, setPreviewed] = useState(false);
  const [drawer, setDrawer] = useState<{ selected: string | null } | null>(null);
  const [sentVersion, setSentVersion] = useState<number | null>(null);

  function finish(response: Rule | { decisions: Candidate[] } | null) {
    if (!response) return;
    if ("decisions" in response) {
      setReceipt(`已處理 ${response.decisions.length} 筆，分派 ${response.decisions.filter((row) => row.opportunity_id).length} 筆。`);
      setPreviewed(false);
    } else setReceipt(`v${response.number}：${label(response.status)}。`);
    reload();
  }
  const submit = async (endpoint: "rules" | "generations", version: number, body: RuleCommand | { number: number }, title: string) => {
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
  const shown = inVersion.filter((row) => filter.view === "all" || viewOf(row) === filter.view);
  const views = (Object.keys(VIEWS) as View[]).filter((view) => canManage || (view !== "ready" && view !== "excluded"));
  const available = config.feed_state !== "unavailable";
  const ready = rows.filter((row) => viewOf(row) === "ready").length;
  const duplicated = config.preview?.filter((row) => row.reason === "duplicate_open_opportunity").length ?? 0;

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
        <button type="button" disabled={command.busy || !config.preview.length}
          onClick={() => void submit("generations", active.revision, { number: active.number }, "產生名單並分派")}>產生名單並公平分派</button>
        <button type="button" onClick={() => setPreviewed(false)}>取消</button>
      </section>}
      <div className="m10-source-tabs" role="group" aria-label="工作視圖">
        <button type="button" aria-pressed={filter.view === "all"} onClick={() => setFilter({ ...filter, view: "all" })}>全部 {inVersion.length}</button>
        {views.map((view) => <button key={view} type="button" aria-pressed={filter.view === view}
          onClick={() => setFilter({ ...filter, view })}>{VIEWS[view]} {available || view !== "ready" ? counted(view) : "不可計算"}</button>)}
      </div>
      <label>規則版本 <select value={filter.version ?? ""} onChange={(event) =>
        setFilter({ ...filter, version: event.target.value ? Number(event.target.value) : null })}>
        <option value="">全部版本</option>{config.rules.map((rule) => <option key={rule.number} value={rule.number}>v{rule.number}</option>)}
      </select></label>
      {shown.length > 0 ? <Candidates rows={shown} explain={(selected) => setDrawer({ selected })} />
        : available && <section role="status"><p>{rows.length ? "目前視圖沒有符合的機會。" : canManage ? "本次規則沒有符合者。" : "目前沒有指派給你的機會。"}
          資料時點 {time(config.as_of)}。{canManage && "可查看排除原因，不能繞過條件補名單。"}</p>
          {rows.length > 0 && <button type="button" onClick={() => setFilter({ view: "all", version: null })}>清除篩選</button>}</section>}
    </section>
    {config.rules.length > 0 || canManage
      ? <SourceRules config={config} source={source} actorId={actorId} busy={command.busy || result.state === "error"}
        send={(rule, body, title) => submit("rules", rule?.revision ?? 1, body, title)}
        showHistory={(version) => setFilter({ view: "all", version })} />
      : <p>此來源尚無規則版本。</p>}
    {drawer && <ScreeningDrawer config={config} rows={rows} selected={drawer.selected} onClose={() => setDrawer(null)} />}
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
