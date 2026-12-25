import { useState } from "react";
import { revisionLabel } from "./modelStatus";
import type { PortfolioCatalogRecord as Snapshot, SourceRef } from "./types";

const riskLabels: Record<string, string> = { low: "低", moderate: "中", high: "高", very_high: "極高" };
const percent = new Intl.NumberFormat("zh-TW", { style: "percent", maximumFractionDigits: 2 });
const sourceLabels = {
  legal_entity: "法人", pool: "Pool", agent: "Agent", portfolio: "模型",
  risk_snapshot: "風險快照", performance_snapshot: "績效快照",
};
const stableSources = ["legal_entity", "pool", "agent", "portfolio"];

function present(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function version(value: number) {
  return Number.isSafeInteger(value) && value > 0 ? `v${value}` : undefined;
}

function incomplete(row: Snapshot): string | undefined {
  if (!version(row.snapshot_version)) return "來源快照版本缺漏。";
  if (!version(row.version)) return "審查紀錄版本缺漏。";
  if (!present(row.description_version)) return "說明版本缺漏。";
  if (!present(row.risk_disclosure_version)) return "風險揭露版本缺漏。";
  if (![row.id, row.tenant_id, row.portfolio_ref, row.agent_ref, row.pool_ref].every(present) ||
      !/^[a-f0-9]{64}$/.test(row.source_snapshot_sha256)) return "來源識別或快照摘要缺漏。";
  for (const [name, label] of Object.entries(sourceLabels)) {
    const ref = row.source_refs?.[name];
    if (ref?.system !== "pantheon" || !present(ref.kind) || !present(ref.external_id)) {
      return `${label}來源引用缺漏或無效。`;
    }
  }
  if (!present(row.source_occurred_at)) return "來源事件時間缺漏。";
  if (!present(row.risk_as_of)) return "風險資料時間缺漏。";
  if (!Object.hasOwn(riskLabels, row.risk_level)) return "風險等級缺漏或無效。";
  if (!present(row.client_description)) return "對客說明缺漏。";
  if (!present(row.strategy_category) || !present(row.market)) return "策略類別或市場缺漏。";
  if (!present(row.portfolio_name) || !present(row.pool_legal_entity_name)) return "模型或法人名稱缺漏。";
}

function sameSource(base: Snapshot, current: Snapshot) {
  // Staff history is scoped by tenant and external portfolio ID. Check the
  // stable source chain too. Metric receipts can change on every revision.
  return base.tenant_id === current.tenant_id && base.portfolio_ref === current.portfolio_ref &&
    base.pool_ref === current.pool_ref && base.agent_ref === current.agent_ref &&
    stableSources.every(name => {
      const a = base.source_refs[name], b = current.source_refs[name];
      return a && b && a.system === b.system && a.kind === b.kind && a.external_id === b.external_id;
    });
}

function blocked(base?: Snapshot, current?: Snapshot) {
  const baseIssue = base && incomplete(base);
  const currentIssue = current && incomplete(current);
  if (baseIssue) return "基準快照的" + baseIssue + "請補齊後重新載入。";
  if (currentIssue) return "比較快照的" + currentIssue + "請補齊後重新載入。";
  if (!base || !current) return;
  if (!sameSource(base, current)) return "來源不同，請選擇同一模型、法人、Pool 與 Agent 的快照。";
  // A corrected description keeps its source snapshot, so it is ordered by its own revision.
  const newer = current.snapshot_version - base.snapshot_version ||
    (current.description_revision ?? 1) - (base.description_revision ?? 1);
  if (base.id === current.id || newer <= 0) return "請選擇兩筆不同快照，比較快照的版本須高於基準。";
}

function summary(base: Snapshot, current: Snapshot) {
  const changed = (...keys: (keyof Snapshot)[]) => keys.some(key => base[key] !== current[key]);
  if (changed("risk_level", "risk_disclosure_version")) {
    return "風險欄位變更，請另行評估對會員與契約的影響。";
  }
  if (changed("risk_as_of", "strategy_category", "market", "pool_legal_entity_name",
      "performance_period_start", "performance_period_end", "performance_as_of",
      "performance_return_bps", "performance_verified")) {
    return "模型、風險時點或績效資料有更新，請逐項核對。";
  }
  if (changed("performance_fee_basis", "performance_trade_evidence_ref") ||
      base.display_rights?.evidence_ref !== current.display_rights?.evidence_ref) {
    return "績效依據或展示權利有更新，請逐項核對。";
  }
  if (changed("description_version", "client_description", "portfolio_name")) {
    return "僅說明變更，風險等級與揭露版本相同。";
  }
  return "說明、風險等級與揭露版本相同。";
}

function reference(ref: SourceRef | null | undefined) {
  if (!ref) return "缺少來源";
  return [ref.system, ref.kind, ref.external_id, ref.version && "版本 " + ref.version,
    ref.checksum_sha256 && "SHA-256 " + ref.checksum_sha256].filter(present).join("／");
}

// One evidence view for both a single receipt and an explicitly chosen pair.
type Field = [string, (row: Snapshot) => string | undefined];
const fields: Field[] = [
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
  ["績效期間起點", row => row.performance_period_start],
  ["績效期間終點", row => row.performance_period_end],
  ["績效時間", row => row.performance_as_of],
  ["來源報酬", row => row.performance_return_bps == null ? undefined : percent.format(row.performance_return_bps / 10_000)],
  ["績效驗證", row => row.performance_verified ? "已驗證" : "未驗證"],
  ["費用口徑", row => row.performance_fee_basis],
  ["交易證據", row => row.performance_trade_evidence_ref],
  ["展示權利依據", row => row.display_rights?.evidence_ref],
  ...Object.entries(sourceLabels).map<Field>(([name, label]) =>
    [`${label}來源引用`, row => reference(row.source_refs?.[name])]),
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
  if (selection.records !== records) {
    setSelection(empty);
    return null;
  }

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
          {version(row.snapshot_version) ? revisionLabel(row) : "版本缺漏"} · {row.portfolio_ref} · {row.portfolio_name}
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
        records.length === 1 ? <p>僅有一筆可見快照，可核對來源與說明。比較需要同一來源的另一版。</p> :
        <p>選取一筆可核對來源與說明。選取同一來源的兩筆快照後按「比較版本」。重新載入後，原比較失效，請重新選取核對。</p>}
    </div>
    {single && <Evidence first={single} />}
    {pair && <Evidence first={base} second={current} />}
  </section>;
}
