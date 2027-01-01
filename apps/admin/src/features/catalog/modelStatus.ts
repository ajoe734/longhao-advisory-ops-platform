// S02.1 and S02.2 wording for facts the service reports. Nothing here decides eligibility.
import type { CatalogListRow, ExistingServices, PortfolioCatalogRecord, SentCommand } from "./types";

export const newSubscriptionLabels = { open: "開放", pause: "暫停", stop: "停止" } as const;
export const existingServiceLabels: Record<ExistingServices, string> = {
  keep_active: "依核定範圍續行", manual_review: "待人工評估", stop_new_advice: "停止特定新建議",
};

export function serviceStatus(record: PortfolioCatalogRecord) {
  const limit = record.service_restriction;
  if (!limit) return record.published_listing_version === null ? "未曾上架，兩者都未開放" : "未提供";
  const owner = limit.follow_up_owner ? `；後續責任人 ${limit.follow_up_owner}` : "";
  return `新訂閱：${newSubscriptionLabels[limit.new_subscriptions]}；既有服務：${existingServiceLabels[limit.existing_services]}${owner}`;
}

export const changeLabels: Record<string, string> = {
  routine_snapshot: "僅更新指標", description_correction: "說明修正", material_change: "重大變更",
};
const fieldLabels: Record<string, string> = {
  "legal_entity.external_id": "法人識別", "legal_entity.legal_name": "法人名稱", "legal_entity.jurisdiction": "法人所在地",
  "pool.external_id": "Pool", "agent.external_id": "Agent", "portfolio.strategy_category": "策略類別", "portfolio.market": "市場",
  "portfolio.display_name": "模型名稱", "risk_snapshot.risk_level": "風險等級",
  "client_description.risk_disclosure_version": "風險揭露版本", "client_description.version": "說明版本",
  "client_description.text": "對客說明內容", "display_rights.evidence_ref": "展示權利依據",
};
export const riskLabels: Record<string, string> = { low: "低", moderate: "中", high: "高", very_high: "極高" };
export const roleLabels: Record<string, string> = {
  product_operator: "產品營運", research_supervisor: "研究主管", compliance_reviewer: "法遵審查員", compliance_supervisor: "法遵主管",
};

export const rowKey = (row: PortfolioCatalogRecord) => `${row.tenant_id}:${row.id}`;
export const isPending = (row: PortfolioCatalogRecord) => /^pending_/.test(row.listing_state);

export function changedFields(row: PortfolioCatalogRecord) {
  return (row.changed_fields ?? []).map(name => fieldLabels[name] ?? name).join("、");
}

/** Whose decision the revision is waiting for. */
export function reviewingRole(row: PortfolioCatalogRecord, baseline?: PortfolioCatalogRecord) {
  if (row.listing_state === "pending_compliance" && baseline?.listing_state === "paused") {
    const pause = baseline.reviews.findLast(review => review.action === "pause");
    const research = row.reviews.findLast(review => review.action === "research_verified");
    // The API supplies UTC instants with six fractional digits. Keep sub-millisecond precision.
    if (!pause || research?.role !== "research_supervisor" || research.decided_at <= pause.decided_at) {
      return "research_supervisor";
    }
  }
  return ({ pending_product: "product_operator", pending_research: "research_supervisor",
    pending_compliance: "compliance_reviewer" } as Record<string, string>)[row.listing_state];
}

export function revisionLabel(row: { snapshot_version: number; description_revision?: number }) {
  const text = row.description_revision ?? 1;
  return `v${row.snapshot_version}${text > 1 ? `・說明第 ${text} 版` : ""}`;
}

/** Follow the server's offer, including a scheduled or still unsynced approval. */
export function pauseGuidance(record: PortfolioCatalogRecord, records: PortfolioCatalogRecord[]) {
  const target = records.find(row => row.tenant_id === record.tenant_id && row.portfolio_ref === record.portfolio_ref &&
    row.listing_state === "approved" && row.allowed_actions?.includes("pause"));
  if (!target || target.id === record.id) return;
  return `本版無法限制模型服務。請在「全部版本」開啟最新核定版 ${revisionLabel(target)}（${target.description_version}），再評估暫停影響`;
}

/** Evidence the review needs that the source has not supplied. */
export function evidenceGaps(row: PortfolioCatalogRecord) {
  return [
    !row.display_rights?.evidence_ref && "展示權利依據",
    !row.performance_fee_basis && "績效費用口徑",
    !row.performance_trade_evidence_ref && "績效交易證據",
  ].filter((gap): gap is string => Boolean(gap));
}

export const performanceSupported = (row: PortfolioCatalogRecord) =>
  row.performance_verified === true && Boolean(row.performance_fee_basis && row.performance_trade_evidence_ref);

/** The revision in force. A corrected description shares its snapshot version with the one it replaces. */
export function isPublished(row: PortfolioCatalogRecord) {
  return row.listing_state === "approved" && (row.published_record_id
    ? row.published_record_id === row.id : row.published_listing_version === row.snapshot_version);
}

export const catalogViews = { all: "全部版本", pending: "待核定", open: "可新訂閱", existing: "僅既有服務", paused: "暫停" } as const;
export type CatalogView = keyof typeof catalogViews;

function hasCurrentPause(row: PortfolioCatalogRecord) {
  const limit = row.service_restriction;
  // Before first approval a workflow pause has no model-level restriction.
  if (!limit) return row.listing_state === "paused" && !row.reviews?.some(r => r.action === "compliance_approved");
  // Every revision carries the same restriction, including during a scheduled resume.
  return limit.new_subscriptions !== "open" && row.reviews?.some(r => r.id === limit.review_id && r.action === "pause");
}

function inView(row: PortfolioCatalogRecord, view: CatalogView) {
  switch (view) {
    case "all": return true;
    case "pending": return isPending(row);
    // While a new approval awaits its receipt, members may still see its predecessor.
    case "open": return row.customer_visible === true && row.service_restriction?.new_subscriptions === "open";
    case "existing": return row.service_restriction?.existing_services === "keep_active" && hasCurrentPause(row);
    case "paused": return hasCurrentPause(row);
  }
}

export interface CatalogFilter { view: CatalogView; risk: string; market: string }
export const noFilter: CatalogFilter = { view: "all", risk: "", market: "" };

export function filterRows(rows: CatalogListRow[], filter: CatalogFilter) {
  return rows.filter(row => inView(row, filter.view) && (!filter.risk || row.risk_level === filter.risk) &&
    (!filter.market || row.market === filter.market));
}

/** An unanswered command blocks its row until the version it was written for is gone. */
export function unanswered(commands: ReadonlyMap<string, SentCommand> | undefined, row: PortfolioCatalogRecord) {
  const sent = commands?.get(rowKey(row));
  return sent && sent.record.version >= row.version ? sent : undefined;
}
