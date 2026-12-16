import { useState } from "react";
import type { PortfolioCatalogRecord as Snapshot, SourceRef } from "./types";

const riskLabels: Record<string, string> = { low: "低", moderate: "中", high: "高", very_high: "極高" };
const percent = new Intl.NumberFormat("zh-TW", { style: "percent", maximumFractionDigits: 2 });
const owners = ["legal_entity", "pool", "agent", "portfolio"];
const sources = [...owners, "risk_snapshot", "performance_snapshot"];

function present(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function version(value: number) {
  return Number.isSafeInteger(value) && value > 0 ? `v${value}` : undefined;
}

function incomplete(row: Snapshot): string | undefined {
  if (!version(row.snapshot_version) || !version(row.version) ||
      !present(row.description_version) || !present(row.risk_disclosure_version)) {
    return "快照、紀錄、說明或風險揭露版本缺漏。";
  }
  if (![row.id, row.tenant_id, row.portfolio_ref, row.agent_ref, row.pool_ref].every(present) ||
      !/^[a-f0-9]{64}$/.test(row.source_snapshot_sha256)) return "來源識別或快照摘要缺漏。";
  for (const name of sources) {
    const ref = row.source_refs?.[name];
    if (ref?.system !== "pantheon" || !present(ref.kind) || !present(ref.external_id)) {
      return `來源引用缺漏或無效（${name}）。`;
    }
  }
  if (!Object.hasOwn(riskLabels, row.risk_level) || !present(row.risk_as_of) || !present(row.client_description)) {
    return "風險資料或對客說明缺漏。";
  }
}

function sameSource(base: Snapshot, current: Snapshot) {
  // Staff history is scoped by tenant and external portfolio ID. Check the
  // stable source chain too. Metric receipts can change on every revision.
  return base.tenant_id === current.tenant_id && base.portfolio_ref === current.portfolio_ref &&
    base.pool_ref === current.pool_ref && base.agent_ref === current.agent_ref &&
    owners.every(name => {
      const a = base.source_refs[name], b = current.source_refs[name];
      return a && b && a.system === b.system && a.kind === b.kind && a.external_id === b.external_id;
    });
}

function blocked(base?: Snapshot, current?: Snapshot) {
  const missing = (base && incomplete(base)) || (current && incomplete(current));
  if (missing) return missing + "請補齊後重新載入。";
  if (!base || !current) return;
  if (!sameSource(base, current)) return "來源不同，請選擇同一模型、法人、Pool 與 Agent 的快照。";
  if (base.id === current.id || base.snapshot_version >= current.snapshot_version) {
    return "請選擇兩筆不同快照，比較快照的版本須高於基準。";
  }
}

function summary(base: Snapshot, current: Snapshot) {
  if (base.risk_level !== current.risk_level || base.risk_disclosure_version !== current.risk_disclosure_version) {
    return "風險欄位變更，請另行評估對會員與契約的影響。";
  }
  if (base.risk_as_of !== current.risk_as_of || base.strategy_category !== current.strategy_category ||
      base.market !== current.market || base.pool_legal_entity_name !== current.pool_legal_entity_name ||
      base.performance_period_start !== current.performance_period_start ||
      base.performance_period_end !== current.performance_period_end ||
      base.performance_as_of !== current.performance_as_of || base.performance_return_bps !== current.performance_return_bps ||
      base.performance_verified !== current.performance_verified) {
    return "模型或風險、績效資料有更新，請逐項核對。";
  }
  if (base.description_version !== current.description_version || base.client_description !== current.client_description ||
      base.portfolio_name !== current.portfolio_name) return "僅說明變更，風險等級與揭露版本相同。";
  return "說明、風險等級與揭露版本相同。";
}

function reference(ref: SourceRef | null | undefined) {
  if (!ref) return "缺少來源";
  return [ref.system, ref.kind, ref.external_id, ref.version, ref.checksum_sha256].filter(present).join("／");
}

// One evidence view for both a single receipt and an explicitly chosen pair.
const fields: [string, (row: Snapshot) => string | undefined][] = [
  ["模型識別", row => row.portfolio_ref],
  ["模型名稱", row => row.portfolio_name],
  ["來源快照版本", row => version(row.snapshot_version)],
  ["說明版本", row => row.description_version],
  ["對客說明", row => row.client_description],
  ["風險等級", row => riskLabels[row.risk_level]],
  ["風險揭露版本", row => row.risk_disclosure_version],
  ["風險資料時間", row => row.risk_as_of],
  ["策略類別", row => row.strategy_category],
  ["市場", row => row.market],
  ["Pool 法人", row => row.pool_legal_entity_name],
  ["Pool", row => row.pool_ref],
  ["Agent", row => row.agent_ref],
  ["來源事件時間", row => row.source_occurred_at],
  ["來源快照 SHA-256", row => row.source_snapshot_sha256],
  ["績效期間", row => `${row.performance_period_start} 至 ${row.performance_period_end}`],
  ["績效時間", row => row.performance_as_of],
  ["來源報酬", row => row.performance_return_bps == null ? undefined : percent.format(row.performance_return_bps / 10_000)],
  ["績效驗證", row => row.performance_verified ? "已驗證" : "未驗證"],
  ...sources.map<[string, (row: Snapshot) => string]>(name => [`來源引用・${name}`, row => reference(row.source_refs?.[name])]),
];

function Evidence({ first, second }: { first: Snapshot; second?: Snapshot }) {
  return <div className="catalog-table-scroll">
    <table className="data" style={{ overflowWrap: "anywhere" }}>
      <caption>{second ? "同來源版本差異" : "快照核對"}</caption>
      <thead><tr><th scope="col">欄位</th><th scope="col">{second ? "基準快照" : "選取快照"}</th>
        {second && <th scope="col">比較快照</th>}</tr></thead>
      <tbody>{fields.map(([label, read]) => {
        const before = read(first), after = second && read(second);
        return <tr key={label}>
          <th scope="row">{label}{second && before !== after && <strong>（已變更）</strong>}</th>
          <td style={{ whiteSpace: "pre-wrap" }}>{before || "未提供"}</td>
          {second && <td style={{ whiteSpace: "pre-wrap" }}>{after || "未提供"}</td>}
        </tr>;
      })}</tbody>
    </table>
  </div>;
}

export function SourceRevisionComparison({ records }: { records: Snapshot[] }) {
  const empty = { records, base: "", current: "", compared: false };
  const [selection, setSelection] = useState(empty);
  // A fresh list replaces the entire authorization scope, even if IDs recur.
  // The normal loading/denied path unmounts this component altogether.
  if (selection.records !== records) setSelection(empty);

  const base = records.find(row => row.id === selection.base);
  const current = records.find(row => row.id === selection.current);
  const issue = blocked(base, current);
  const pair = base && current && !issue && selection.compared;
  const single = base && current ? undefined : base ?? current;

  function picker(side: "base" | "current", label: string) {
    return <label style={{ minWidth: 0, maxWidth: "100%" }}>{label}
      <select name={side} value={selection[side]} aria-describedby="revision-guidance"
        style={{ minWidth: 0, maxWidth: "100%" }}
        onChange={event => setSelection({ ...selection, [side]: event.target.value, compared: false })}>
        <option value="">請選擇快照</option>
        {records.map(row => <option key={row.id} value={row.id}>
          {row.portfolio_name} · {row.portfolio_ref} · {version(row.snapshot_version) ?? "版本缺漏"}
        </option>)}
      </select>
    </label>;
  }

  return <section className="panel workbench" aria-label="來源版本比較">
    <h3>來源版本比較</h3>
    <div className="worklist-controls">
      {picker("base", "基準快照")}
      {picker("current", "比較快照")}
      <button type="button" disabled={!base || !current || !!issue}
        onClick={() => setSelection({ ...selection, compared: true })}>比較版本</button>
    </div>
    <div id="revision-guidance" aria-live="polite">
      {issue ? <p role="alert">無法比較。{issue}</p> : pair ?
        <p><strong>{summary(base, current)}</strong> 此比較不代表核定，未建立會員重評。</p> :
        <p>選取一筆可核對來源與說明。選取同一來源的兩筆快照後按「比較版本」。重新載入後，原比較失效，請重新選取核對。</p>}
    </div>
    {single && <Evidence first={single} />}
    {pair && <Evidence first={base} second={current} />}
  </section>;
}
