import { useRef, useState, type FormEvent } from "react";
import { M10ApiError } from "./api";
import {
  commandKey, SOURCE_NAMES, SOURCES, sourceRequest, useSourceQuery,
  type Candidate, type Rule, type RuleCommand, type Source, type SourceView,
} from "./sourceApi";
import { label, time } from "./sourceLabels";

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

export function SourceTabs({ source, select }: { source: Source; select: (value: Source) => void }) {
  return <nav className="m10-source-tabs" aria-label="業務來源">
    {SOURCES.map((value) => <button key={value} type="button" aria-pressed={value === source}
      onClick={() => select(value)}>{value} {SOURCE_NAMES[value]}</button>)}
  </nav>;
}

export function SourceError({ error, reload }: { error: unknown; reload: () => void }) {
  const problem = error instanceof M10ApiError ? error.problem : null;
  return <div role="alert">
    <p>{problem?.status === 403 ? "此資源超出你的授權範圍。"
      : problem?.status === 412 ? `資料已更新，目前版本 ${problem.current_version ?? "未知"}。請重新載入並核對後再送出。`
      : problem ? `${label(problem.code)}（${problem.correlation_id}）`
      : "目前無法確認結果。可重新載入查原筆，或重送相同操作。"}</p>
    <button type="button" onClick={reload}>重新載入</button>
  </div>;
}

function Candidates({ title, rows }: { title: string; rows: Candidate[] }) {
  return <section className="m10-panel">
    <h3>{title}</h3>
    {rows.length === 0 ? <p>此來源目前沒有符合查詢條件的資料。</p> : <div className="m10-table-scroll"><table>
      <thead><tr><th scope="col">客戶</th><th scope="col">客群</th><th scope="col">規則</th><th scope="col">方案</th>
        <th scope="col">同意證據</th><th scope="col">分派／成熟</th><th scope="col">結果</th><th scope="col">商機</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={row.signal_id}>
        <td>{row.customer_id.slice(0, 8)}</td><td>{row.segment}</td><td>v{row.rule_number}</td>
        <td>{row.offer?.title ?? "—"}</td><td>{row.consent_evidence_id ? row.consent_evidence_id.slice(0, 8) : "未提供"}</td>
        <td>{row.owner_id?.slice(0, 8) ?? "—"}{row.assigned_at && <><br />{time(row.assigned_at)}</>}
          {row.mature_at && <><br />成熟 {time(row.mature_at)}</>}</td>
        <td>{label(row.outcome ?? row.reason)}</td><td>{row.opportunity_id
          ? <a href={`#/crm/opportunities/${row.opportunity_id}`}>開啟 {row.opportunity_id.slice(0, 8)}</a> : "—"}</td>
      </tr>)}</tbody>
    </table></div>}
  </section>;
}

function RuleTable({ config, actorId, busy, send }: {
  config: SourceView; actorId: string; busy: boolean; send: (rule: Rule, action: "simulate" | "approve" | "return") => void;
}) {
  const canManage = config.allowed_actions.includes("draft");
  return <div className="m10-table-scroll"><table>
    <thead><tr><th scope="col">版本</th><th scope="col">生效時間</th><th scope="col">狀態</th>
      <th scope="col">條件／聯絡目的</th><th scope="col">合成參數</th><th scope="col">模擬結果／操作</th></tr></thead>
    <tbody>{[...config.rules].reverse().map((rule) => <tr key={rule.number}>
      <td>v{rule.number}</td><td>{time(rule.effective_from)}</td>
      <td>{rule.number === config.active_rule ? "生效中" : label(rule.status)}</td>
      <td>{label(rule.condition)}／{label(rule.consent_purpose)}</td>
      <td>成熟 {rule.settings.maturity_days} 天、至少 {rule.settings.minimum_sample} 筆、訊號 {rule.settings.minimum_signals}
        {rule.settings.renewal_window_days && `、續約 ${rule.settings.renewal_window_days} 天內`}</td>
      <td>
        {rule.simulation && <details>
          <summary>{rule.simulation.sample} 筆・{time(rule.simulation.at)}</summary>
          <p>基準{rule.simulation.baseline_number ? ` v${rule.simulation.baseline_number}` : ""}　
            {rule.simulation.baseline.map((row) => `${label(row.reason)} ${row.count}`).join("、") || "無資料"}</p>
          <p>草稿　{rule.simulation.draft.map((row) => `${label(row.reason)} ${row.count}`).join("、") || "無資料"}</p>
        </details>}
        {canManage && (rule.status === "draft" || rule.status === "simulated") && (rule.maker_id === actorId
          ? <button type="button" disabled={busy} onClick={() => send(rule, "simulate")}>模擬</button>
          : <>
            <button type="button" disabled={busy || !rule.simulation?.sample} onClick={() => send(rule, "approve")}>核准生效排程</button>
            <button type="button" disabled={busy} onClick={() => send(rule, "return")}>退回</button>
          </>)}
      </td>
    </tr>)}</tbody>
  </table></div>;
}

function SourceBoard({ fetcher, source, actorId }: { fetcher: typeof fetch; source: Source; actorId: string }) {
  const path = `/crm/sources/${source}`;
  const { result, reload } = useSourceQuery<SourceView>(fetcher, path);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [receipt, setReceipt] = useState("");
  const [versionFilter, setVersionFilter] = useState<number | null>(null);
  const pending = useRef<{ request: string; key: string } | null>(null);

  async function submit(endpoint: "rules" | "generations", version: number, body: RuleCommand | { number: number }, message: string) {
    setBusy(true);
    setError(null);
    setReceipt("");
    const url = `${path}/${endpoint}`;
    const key = commandKey("crm-source", pending, [url, body]);
    try {
      const response = await sourceRequest<Rule | { decisions: Candidate[] }>(fetcher, url, undefined, { version, body, key });
      const recorded = "decisions" in response
        ? `已處理 ${response.decisions.length} 筆，分派 ${response.decisions.filter((row) => row.opportunity_id).length} 筆。`
        : `v${response.number} ${message}`;
      pending.current = null;
      setReceipt(recorded);
      reload();
    } catch (failure) {
      setError(failure);
    } finally { setBusy(false); }
  }

  if (result.state === "loading") return <p role="status">載入來源資料中…</p>;
  if (result.state === "error") return <SourceError error={result.error} reload={reload} />;
  const config = result.data;
  const latest = config.rules.at(-1);
  const active = config.rules.find((rule) => rule.number === config.active_rule);
  const canManage = config.allowed_actions.includes("draft");

  function draft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void submit("rules", latest?.revision ?? 1, {
      action: "draft", number: (latest?.number ?? 0) + 1,
      effective_from: new Date(String(form.get("effective_from")) + "+08:00").toISOString(),
      settings: {
        maturity_days: Number(form.get("maturity_days")), minimum_sample: Number(form.get("minimum_sample")),
        minimum_signals: Number(form.get("minimum_signals")),
        ...(source === "S05" ? { renewal_window_days: Number(form.get("renewal_window_days")) } : {}),
      },
    }, "草稿已建立。");
  }

  return <>
    {error !== null && <SourceError error={error} reload={reload} />}
    {receipt && <p role="status">{receipt}</p>}
    <section className="m10-panel">
      <h3>來源規則與版本</h3>
      <p>正式政策 {config.policy_state}・{config.configuration === "synthetic" ? "目前使用合成設定" : "已接設定"}・{time(config.as_of)}（台北）</p>
      {latest ? <RuleTable config={config} actorId={actorId} busy={busy}
        send={(rule, action) => void submit("rules", rule.revision, { action, number: rule.number },
          { simulate: "模擬已記錄。", approve: "已核准並排程。", return: "已退回。" }[action])} />
        : <p>此來源尚無規則版本。</p>}
      {canManage && (!latest || latest.status === "approved" || latest.status === "returned") && <details>
        <summary>建立下一版草稿</summary>
        <form onSubmit={draft} className="m10-source-form">
          <label>生效時間（台北）<input required name="effective_from" type="datetime-local" step="60" /></label>
          <label>成熟天數<input required name="maturity_days" type="number" min={1} max={3650} defaultValue={active?.settings.maturity_days} /></label>
          <label>最低樣本<input required name="minimum_sample" type="number" min={1} max={100000} defaultValue={active?.settings.minimum_sample} /></label>
          <label>最低訊號數<input required name="minimum_signals" type="number" min={0} max={100000} defaultValue={active?.settings.minimum_signals} /></label>
          {source === "S05" && <label>續約窗口天數<input required name="renewal_window_days" type="number" min={1} max={3650}
            defaultValue={active?.settings.renewal_window_days ?? undefined} /></label>}
          <button type="submit" disabled={busy}>儲存草稿</button>
        </form>
      </details>}
    </section>
    {config.allowed_actions.includes("generate") && <>
      <Candidates title="名單預覽與排除原因" rows={config.preview} />
      <button type="button" disabled={busy || !active || !config.preview.length}
        onClick={() => active && void submit("generations", active.revision, { number: active.number }, "")}>
        產生名單並公平分派
      </button>
    </>}
    <label>篩選已處理結果的規則版本 <select value={versionFilter ?? ""} onChange={(event) =>
      setVersionFilter(event.target.value ? Number(event.target.value) : null)}>
      <option value="">全部版本</option>{config.rules.map((rule) => <option key={rule.number} value={rule.number}>v{rule.number}</option>)}
    </select></label>
    <Candidates title={canManage ? "已處理候選與商機" : "指派給我的商機"}
      rows={config.decisions.filter((row) => versionFilter === null || row.rule_number === versionFilter)} />
  </>;
}

export function SourceWorkbench({ fetcher, actorId }: { fetcher: typeof fetch; actorId: string }) {
  const { source, select } = useSourceSelection();
  return <section className="m10-stack" aria-label="原型 06 業務機會中心">
    <h2>業務機會中心</h2>
    <SourceTabs source={source} select={select} />
    <SourceBoard key={source} fetcher={fetcher} source={source} actorId={actorId} />
  </section>;
}
