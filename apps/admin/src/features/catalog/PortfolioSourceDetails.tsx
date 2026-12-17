import type { CatalogReview, PortfolioCatalogRecord as Record_, SourceRef } from "./types";

const sources: [string, string][] = [
  ["legal_entity", "法人"], ["pool", "Pool"], ["agent", "Agent"], ["portfolio", "模型"],
  ["risk_snapshot", "風險快照"], ["performance_snapshot", "績效快照"],
];
const risk: Record<string, string> = { low: "低", moderate: "中", high: "高", very_high: "極高" };
const percent = new Intl.NumberFormat("zh-TW", { style: "percent", maximumFractionDigits: 2 });
const text = (value: unknown): value is string => typeof value === "string" && value.trim().length > 0;
const unknown = "未提供";

function when(value?: string | null) {
  if (!text(value)) return unknown;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-TW", { timeZone: "Asia/Taipei" });
}

function ref(value: SourceRef | null | undefined) {
  if (!value || !text(value.system) || !text(value.kind) || !text(value.external_id)) return undefined;
  return [value.system, value.kind, value.external_id, value.version && `版本 ${value.version}`,
    value.checksum_sha256 && `SHA-256 ${value.checksum_sha256}`].filter(text).join("／");
}

export function sourceGaps(record: Record_): string[] {
  const gaps = sources.filter(([name]) => !ref(record.source_refs?.[name])).map(([, label]) => `${label}來源引用缺漏`);
  if (!text(record.client_description)) gaps.push("對客說明缺漏");
  if (!text(record.description_version)) gaps.push("說明版本缺漏");
  if (!text(record.risk_disclosure_version)) gaps.push("風險揭露版本缺漏");
  if (!text(record.pool_legal_entity_name)) gaps.push("法人名稱缺漏");
  if (!/^[a-f0-9]{64}$/.test(record.source_snapshot_sha256 ?? "")) gaps.push("來源快照雜湊缺漏");
  return gaps;
}

export function PortfolioSourceDetails({ record, onClose }: { record: Record_; onClose: () => void }) {
  const gaps = sourceGaps(record);
  const rows: [string, string][] = [
    ["法人", record.pool_legal_entity_name || unknown],
    ["Pool", record.pool_ref || unknown],
    ["Agent", record.agent_ref || unknown],
    ["模型", `${record.portfolio_name || unknown}（${record.portfolio_ref || unknown}）`],
    ["來源事件時間", when(record.source_occurred_at)],
    ["來源快照版本", record.snapshot_version > 0 ? `v${record.snapshot_version}` : unknown],
    ["來源快照 SHA-256", record.source_snapshot_sha256 || unknown],
    ["說明版本", record.description_version || unknown],
    ["風險揭露版本", record.risk_disclosure_version || unknown],
    ["風險等級", risk[record.risk_level] ?? unknown],
    ["風險資料時間", when(record.risk_as_of)],
    ["績效期間", `${when(record.performance_period_start)} 至 ${when(record.performance_period_end)}`],
    ["績效資料時間", when(record.performance_as_of)],
    ["來源報酬", record.performance_return_bps == null ? unknown : percent.format(record.performance_return_bps / 10_000)],
    ["績效驗證", record.performance_verified ? "來源標示已驗證" : "未驗證"],
    ...sources.map<[string, string]>(([name, label]) => [`${label}來源引用`, ref(record.source_refs?.[name]) ?? "缺少來源"]),
  ];
  return <section className="panel catalog-details" aria-labelledby="catalog-details-title">
    <header className="catalog-header">
      <h3 id="catalog-details-title">選中版本來源與對客揭露詳情</h3>
      <button type="button" onClick={onClose}>關閉詳情</button>
    </header>
    <p className="catalog-boundary">來源引用僅供核對出處，不代表已取得展示授權；是否可上架以審查狀態與後端授權為準。此處不新增核准或審查。</p>
    {gaps.length > 0 && <p role="alert" className="catalog-danger">資料不完整：{gaps.join("、")}。請勿視為可展示，補齊後重新載入。</p>}
    {!record.performance_verified && <p role="alert" className="catalog-danger">績效尚未驗證，不得作為已查證績效對客展示。</p>}
    <div className="catalog-table-scroll"><table className="data" style={{ overflowWrap: "anywhere" }}>
      <caption>來源與揭露版本</caption>
      <tbody>{rows.map(([label, value]) => <tr key={label}><th scope="row">{label}</th><td>{value}</td></tr>)}</tbody>
    </table></div>
    <h4>對客說明</h4>
    <p style={{ whiteSpace: "pre-wrap" }}>{text(record.client_description) ? record.client_description : "對客說明缺漏"}</p>
    <h4>既有審查紀錄</h4>
    {record.reviews?.length ? <ol>{record.reviews.map((review: CatalogReview) => <li key={review.id}>
      {when(review.decided_at)}・{review.role}・{review.actor_id}・{review.action}・{review.reason_code}・證據 {review.evidence_ref}{review.note ? `・${review.note}` : ""}
    </li>)}</ol> : <p>尚無審查紀錄。</p>}
  </section>;
}
