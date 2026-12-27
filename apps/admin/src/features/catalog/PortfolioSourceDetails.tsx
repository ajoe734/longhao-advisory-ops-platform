import type { ReactNode } from "react";
import { isPublished, revisionLabel } from "./modelStatus";
import type { HistoryAction, ListingState, PortfolioCatalogRecord, ReviewAction, SourceRef } from "./types";

const sources: [string, string][] = [
  ["legal_entity", "法人"], ["pool", "Pool"], ["agent", "Agent"], ["portfolio", "模型"],
  ["risk_snapshot", "風險快照"], ["performance_snapshot", "績效快照"],
];
const risk = new Map([["low", "低"], ["moderate", "中"], ["high", "高"], ["very_high", "極高"]]);
const percent = new Intl.NumberFormat("zh-TW", { style: "percent", maximumFractionDigits: 2 });
const text = (value: unknown): value is string => typeof value === "string" && value.trim().length > 0;
const unknown = "未提供";
const shown = (value: unknown) => (text(value) ? value.trim() : unknown);
const positive = (value: unknown): value is number => typeof value === "number" && Number.isSafeInteger(value) && value > 0;
const validTime = (value: unknown) => text(value) && !Number.isNaN(new Date(value).getTime());
const listing: Record<ListingState, string> = {
  pending_product: "待產品核對", pending_research: "待研究核對", pending_compliance: "待法遵核准", approved: "已核准上架",
  changes_requested: "已退修", paused: "已暫停", quarantined: "來源／績效隔離",
  snapshot_retained: "僅留存指標快照",
};
// What the history says was decided. The control that asks for it uses actionLabel.
const action: Record<HistoryAction, string> = {
  product_verified: "產品核對完成", research_verified: "研究核對完成", compliance_approved: "法遵核准上架",
  request_changes: "退回補正", pause: "暫停上架",
  resume: "恢復訂閱", external_sync_accepted: "對外目錄已接收", external_sync_rejected: "對外目錄拒收",
};
const control: Record<ReviewAction, string> = {
  product_verified: "送出上架審查", research_verified: "研究核對完成", compliance_approved: "核定此版本",
  request_changes: "退回修正", pause: "評估暫停影響",
};
const integrity: Record<string, string> = {
  model_member_funds_mixed: "模型資金與會員資產混用", performance_not_verified: "績效未驗證",
  performance_period_invalid: "績效期間無效", performance_time_before_risk_snapshot: "績效時間早於風險快照",
  metric_time_after_source_snapshot: "指標時間晚於來源快照", source_version_stale: "來源版本過舊",
  source_occurred_at_stale: "來源事件時間過舊", missing_display_rights: "展示權利依據缺漏",
  missing_performance_fee_basis: "績效費用口徑缺漏", missing_performance_trade_evidence_ref: "績效交易證據缺漏",
};

export function listingLabel(record: PortfolioCatalogRecord) {
  if (!Object.hasOwn(listing, record.listing_state)) return unknown;
  if (record.listing_state === "approved") {
    const published = record.published_listing_version;
    if (!positive(record.snapshot_version) || (published !== null && !positive(published))) {
      return "已核准・現行上架版本未提供";
    }
    if (!isPublished(record)) {
      return record.effective_at && Date.parse(record.effective_at) > Date.now() ? "已核准・尚未生效" : "已核准・非現行上架";
    }
  }
  return listing[record.listing_state];
}

export function publishedVersion(value: number | null) {
  if (value === null) return "目前未上架";
  return positive(value) ? `v${value}` : unknown;
}

export function reviewLabel(value: HistoryAction) {
  return Object.hasOwn(action, value) ? action[value] : unknown;
}

export function actionLabel(value: ReviewAction) {
  return Object.hasOwn(control, value) ? control[value] : unknown;
}

export function formatTime(value?: string | null) {
  if (!text(value)) return unknown;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value.trim() : date.toLocaleString("zh-TW", { timeZone: "Asia/Taipei" });
}

function ref(value: SourceRef | null | undefined) {
  if (!value || value.system !== "pantheon" || !text(value.kind) || !text(value.external_id)) return undefined;
  return [value.system, value.kind, value.external_id.trim(), text(value.version) && `版本 ${value.version.trim()}`,
    text(value.checksum_sha256) && `SHA-256 ${value.checksum_sha256.trim()}`].filter(text).join("／");
}

function integrityLabel(code: string) {
  const [, source] = /^missing_or_invalid_(.+)_source$/.exec(code) ?? [];
  const label = sources.find(([name]) => name === source)?.[1];
  if (label) return `${label}來源引用無效（${code}）`;
  return Object.hasOwn(integrity, code) ? `${integrity[code]}（${code}）` : shown(code);
}

/** Both screens follow the blocking receipt selected by the server, even for a late older source. */
export function SourceChangeNotice({ record, records }: {
  record: PortfolioCatalogRecord; records: PortfolioCatalogRecord[];
}) {
  const change = record.source_change;
  if (!change) return null;
  const source = records.find(row => row.id === change.record_id && row.tenant_id === record.tenant_id &&
    row.portfolio_ref === record.portfolio_ref);
  if (source?.listing_state === "quarantined") {
    return <div role="alert" data-state="source-quarantined" className="catalog-boundary">
      <strong>來源隔離</strong>，{revisionLabel(change)} 於 {formatTime(change.received_at)} 收件。
      {source.integrity_codes.map(integrityLabel).join("、")}。未補證前不能核定或恢復服務。請來源人員補證，再核對完整新版。
    </div>;
  }
  return <div role="alert" data-state="source-changed" className="catalog-boundary">
    <strong>送審後來源已變更</strong>，{revisionLabel(change)} 於 {formatTime(change.received_at)} 收件。
    本版不能核定。請先比對來源與展示權利，再審查新版。原審查理由保留。
  </div>;
}

export function sourceGaps(record: PortfolioCatalogRecord): string[] {
  const gaps = sources.filter(([name]) => !ref(record.source_refs?.[name])).map(([, label]) => `${label}來源引用缺漏`);
  const required: [unknown, string][] = [
    [record.client_description, "對客說明缺漏"], [record.description_version, "說明版本缺漏"],
    [record.risk_disclosure_version, "風險揭露版本缺漏"], [record.pool_legal_entity_name, "法人名稱缺漏"],
    [record.pool_ref, "Pool 缺漏"], [record.agent_ref, "Agent 缺漏"], [record.portfolio_ref, "模型代號缺漏"],
    [record.portfolio_name, "模型名稱缺漏"], [record.strategy_category, "策略類別缺漏"], [record.market, "市場缺漏"],
  ];
  for (const [value, gap] of required) if (!text(value)) gaps.push(gap);
  if (!risk.has(record.risk_level)) gaps.push("風險等級缺漏或無效");
  if (!Object.hasOwn(listing, record.listing_state)) gaps.push("上架狀態缺漏或無效");
  if (!positive(record.snapshot_version)) gaps.push("來源快照版本無效");
  if (!positive(record.version)) gaps.push("版本無效");
  if (record.published_listing_version !== null && !positive(record.published_listing_version)) gaps.push("發布版本缺漏或無效");
  if (!/^[a-f0-9]{64}$/.test(record.source_snapshot_sha256 ?? "")) gaps.push("來源快照雜湊缺漏");
  const times: [unknown, string][] = [
    [record.source_occurred_at, "來源事件時間"], [record.risk_as_of, "風險資料時間"], [record.performance_as_of, "績效資料時間"],
    [record.performance_period_start, "績效期間起"], [record.performance_period_end, "績效期間迄"],
  ];
  for (const [value, label] of times) if (!validTime(value)) gaps.push(`${label}缺漏或無效`);
  if (typeof record.performance_return_bps !== "number" || !Number.isFinite(record.performance_return_bps)) gaps.push("來源報酬缺漏");
  if (!Array.isArray(record.integrity_codes)) gaps.push("完整性代碼缺漏");
  if (!Array.isArray(record.reviews)) gaps.push("審查紀錄未提供");
  return gaps;
}

export function PortfolioSourceDetails({ record, onClose, children }: {
  record: PortfolioCatalogRecord; onClose: () => void; children?: ReactNode;
}) {
  const gaps = sourceGaps(record);
  const codes = Array.isArray(record.integrity_codes) ? record.integrity_codes.map(integrityLabel).join("、") : undefined;
  const rows: [string, string][] = [
    ["上架狀態", listingLabel(record)],
    ["完整性代碼", codes === undefined ? unknown : codes || "無"],
    ["目前版本", positive(record.version) ? `v${record.version}` : unknown],
    ["已發布上架版本", publishedVersion(record.published_listing_version)],
    ["法人", shown(record.pool_legal_entity_name)],
    ["Pool", shown(record.pool_ref)],
    ["Agent", shown(record.agent_ref)],
    ["模型", `${shown(record.portfolio_name)}（${shown(record.portfolio_ref)}）`],
    ["策略類別", shown(record.strategy_category)],
    ["市場", shown(record.market)],
    ["來源事件時間", formatTime(record.source_occurred_at)],
    ["來源快照版本", positive(record.snapshot_version) ? `v${record.snapshot_version}` : unknown],
    ["來源快照 SHA-256", shown(record.source_snapshot_sha256)],
    ["說明版本", shown(record.description_version)],
    ["風險揭露版本", shown(record.risk_disclosure_version)],
    ["風險等級", risk.get(record.risk_level) ?? unknown],
    ["風險資料時間", formatTime(record.risk_as_of)],
    ["績效期間", `${formatTime(record.performance_period_start)} 至 ${formatTime(record.performance_period_end)}`],
    ["績效資料時間", formatTime(record.performance_as_of)],
    ["來源報酬", typeof record.performance_return_bps === "number" ? percent.format(record.performance_return_bps / 10_000) : unknown],
    ["績效驗證", record.performance_verified === true ? "來源標示已驗證" : "未驗證"],
    ...sources.map<[string, string]>(([name, label]) => [`${label}來源引用`, ref(record.source_refs?.[name]) ?? "缺少來源"]),
  ];
  return <section className="panel workbench catalog-details" aria-labelledby="catalog-details-title">
    <header className="catalog-header">
      <h3 id="catalog-details-title">選中版本來源與對客揭露詳情</h3>
      <button type="button" onClick={onClose}>關閉詳情</button>
    </header>
    <p className="catalog-boundary">來源引用僅供核對出處，不代表已取得展示授權；是否可上架以審查狀態與後端授權為準。此處不新增核准或審查。</p>
    {(codes || record.listing_state === "quarantined") && <p role="alert" className="catalog-danger">來源隔離或完整性異常：{codes || "原因未提供"}。請勿視為可展示。</p>}
    {gaps.length > 0 && <p role="alert" className="catalog-danger">資料不完整：{gaps.join("、")}。請勿視為可展示，補齊後重新載入。</p>}
    {record.performance_verified !== true && <p role="alert" className="catalog-danger">績效尚未驗證，不得作為已查證績效對客展示。</p>}
    {children}
    <div className="catalog-table-scroll"><table className="data" style={{ overflowWrap: "anywhere" }}>
      <caption>來源與揭露版本</caption>
      <tbody>{rows.map(([label, value]) => <tr key={label}><th scope="row">{label}</th><td>{value}</td></tr>)}</tbody>
    </table></div>
    <h4>對客說明</h4>
    <p style={{ whiteSpace: "pre-wrap" }}>{text(record.client_description) ? record.client_description : "對客說明缺漏"}</p>
    <h4>既有審查紀錄</h4>
    {!Array.isArray(record.reviews) ? <p>審查紀錄未提供。</p> : record.reviews.length ? <ol>{record.reviews.map(review => <li key={review.id}>
      {formatTime(review.decided_at)}・{shown(review.role)}・{shown(review.actor_id)}・{reviewLabel(review.action)}・{shown(review.reason_code)}・證據 {shown(review.evidence_ref)}{text(review.note) ? `・${review.note.trim()}` : ""}
    </li>)}</ol> : <p>尚無審查紀錄。</p>}
  </section>;
}
