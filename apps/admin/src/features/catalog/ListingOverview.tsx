import type { ReactNode } from "react";
import { StatePanel } from "../../shell/states";
import {
  changeLabels, evidenceGaps, existingServiceLabels, isPending, performanceSupported, reviewingRole,
  revisionLabel, riskLabels, roleLabels, serviceStatus,
} from "./modelStatus";
import { formatTime, SourceChangeNotice, sourceGaps } from "./PortfolioSourceDetails";
import { useServiceImpact } from "./serviceImpact";
import type { CatalogListRow, PortfolioCatalogRecord, SyncCheck } from "./types";

const syncLabels = {
  not_connected: "尚未接上對外目錄", pending: "待同步", accepted: "對外目錄已接收", rejected: "對外目錄拒收",
} as const;
const syncReasons: Record<NonNullable<SyncCheck["sync_check"]["reason"]>, string> = {
  no_receipt: "對外目錄尚無回執", not_connected: "尚未接上對外目錄", unavailable: "對外目錄暫時無法查詢",
  unverified: "回執與原核定不符",
};

export type SyncAnswer = { at: string } & SyncCheck["sync_check"];
export interface SyncProps {
  sync?: SyncAnswer;
  syncing?: boolean;
  onCheckSync?: () => void;
}

function Field({ label, kind, children }: { label: string; kind: "唯讀原始" | "系統計算"; children: ReactNode }) {
  return <div><dt>{label}<small className="catalog-kind">{kind}</small></dt><dd>{children}</dd></div>;
}

/** Both views check the original decision, never create a new approval. */
export function SyncField({ record, sync, syncing, onCheckSync }: SyncProps & { record: PortfolioCatalogRecord }) {
  const status = record.external_sync_status;
  if (!status) return null;
  return <Field label="對外目錄" kind="系統計算">{syncLabels[status]}；{record.customer_visible
    ? "會員可見" : "尚無會員可見的證明"}{record.effective_at && `；生效 ${formatTime(record.effective_at)}`}
    {status !== "accepted" && <>
      <p role="status" data-state={status === "rejected" ? "sync-rejected" : "sync-unknown"}>
        {status === "rejected" ? "對外目錄拒收這筆上架決定，原核定保留。"
          : <><strong>同步未知</strong>，目錄核定已保存，外部是否更新待查。</>}
        查詢只找原筆回執，不會重建核定版本。
        {syncing ? "查詢中…" : sync && `最後查詢 ${formatTime(sync.at)}，${sync.result === "unknown"
          ? `結果未知，${sync.reason ? syncReasons[sync.reason] : "原因未提供"}` : syncLabels[sync.result]}。`}</p>
      {onCheckSync && <button type="button" disabled={syncing} onClick={onCheckSync}>查原目錄同步</button>}
    </>}
  </Field>;
}

/** The newest usable performance date of this model. A failed read never stands in for a zero return. */
function lastReliable(record: PortfolioCatalogRecord, records: PortfolioCatalogRecord[]) {
  const times = records.filter(row => row.portfolio_ref === record.portfolio_ref && performanceSupported(row) &&
    row.performance_return_bps != null && Number.isFinite(Date.parse(row.performance_as_of)))
    .map(row => row.performance_as_of).sort();
  return times.at(-1);
}

/** S02.1: states, the seven design fields and context. Reading a source is separate from permission to show it. */
export function ListingOverview({ record, records, isCurrent, ...sync }: SyncProps & {
  record: CatalogListRow;
  records: CatalogListRow[];
  isCurrent: () => boolean;
}) {
  const impact = useServiceImpact(record, isCurrent);
  const gaps = evidenceGaps(record);
  const missing = [...sourceGaps(record), ...gaps.map(gap => gap + "缺漏")];
  const limit = record.service_restriction;
  const role = reviewingRole(record, records.find(row => row.id === record.baseline?.record_id));
  const returned = record.listing_state === "changes_requested"
    ? record.reviews?.findLast(review => review.action === "request_changes") : undefined;
  const performanceKnown = record.performance_return_bps != null && Number.isFinite(Date.parse(record.performance_as_of));
  return <div className="catalog-overview work-item">
    {isPending(record) && <p role="status" data-state="pending-review"><strong>待審</strong>，待核定版本 {revisionLabel(record)}，
      由{role ? roleLabels[role] : "權責人員"}處理。{missing.length ? `缺項：${missing.join("、")}。`
        : record.source_change ? "請核對來源異動。"
          : record.listing_state === "pending_compliance" && role === "research_supervisor"
            ? "暫停後須重新核對本版風險與展示權利。" : "必要資料齊備。"}
      可補資料，或以「退回修正」撤回草稿。</p>}
    {!performanceKnown && <p role="status" data-state="performance-unavailable"><strong>來源資料載入失敗</strong>，
      最後可靠時點 {formatTime(lastReliable(record, records))}。請向來源查證，不以零報酬或零持倉代替。</p>}
    {(!record.pool_legal_entity_name?.trim() || gaps.length > 0 || record.listing_state === "quarantined") &&
      <p role="status" data-state="source-unverified"><strong>來源未驗證</strong>，缺少{[
        !record.pool_legal_entity_name?.trim() && "資金持有法人", ...gaps].filter(Boolean).join("、") || "可信的來源資料"}。
        禁止送審，請來源人員補證後以新版重送。</p>}
    {limit && limit.new_subscriptions !== "open" && <p role="status" data-state="new-subscriptions-limited">
      <strong>{limit.new_subscriptions === "stop" ? "停止新訂閱" : "暫停新訂閱"}</strong>，既有服務另依「{
        existingServiceLabels[limit.existing_services]}」處理，沒有終止全部契約。歷史版本仍可查。</p>}
    <SourceChangeNotice record={record} records={records} />
    {returned && <StatePanel kind="returned" issue={returned.note?.trim() || returned.reason_code}
      owner={roleLabels.product_operator!} method="建立說明新版，或請來源人員補證後重送" release="新版重新送審並核定"
      reviewPoint="上架審查" />}
    <dl>
      <Field label="Portfolio／Agent／Pool ID" kind="唯讀原始">{record.portfolio_ref}／{record.agent_ref}／{record.pool_ref}</Field>
      <Field label="資金持有法人" kind="唯讀原始">{record.pool_legal_entity_name?.trim() || "未提供"}。
        這是另一投資公司的資金，不是本公司或會員資產</Field>
      <Field label="策略與投資範圍" kind="唯讀原始">{record.strategy_category}・{record.market}，對客說明 {record.description_version}</Field>
      <Field label="風險指標／資料時點" kind="系統計算">{riskLabels[record.risk_level] ?? "未提供"}，{formatTime(record.risk_as_of)}。
        過期門檻待產品政策核定（TBD）</Field>
      <Field label="績效性質／期間／費用口徑" kind="系統計算">投資公司 Pool 紀錄，不是模型回測或客戶實績；
        {performanceSupported(record) ? "已具費用口徑與交易證據" : "未驗證，禁止以實績宣稱"}；費用口徑 {record.performance_fee_basis ?? "未提供"}；
        交易證據 {record.performance_trade_evidence_ref ?? "未提供"}</Field>
      <Field label="資料與展示權利" kind="唯讀原始">{record.display_rights
        ? `依據 ${record.display_rights.evidence_ref}；原始研究全文不公開` : "未提供依據，不推定已授權"}</Field>
      <Field label="目前新訂閱／既有交付狀態" kind="唯讀原始">{serviceStatus(record)}</Field>
      {record.change_classification && <Field label="變更分類" kind="系統計算">{changeLabels[record.change_classification]}</Field>}
      <Field label="已訂閱件數" kind="系統計算">{impact.known ? `有效服務 ${impact.known.active_services.count} 件`
        : impact.preview.status === "idle" ? "尚未查詢" : impact.busy ? "查詢中…" : "未知，無法取得已查證的件數"}
        {record.readServiceImpact && <button type="button" disabled={impact.busy} onClick={() => void impact.read()}>查詢已訂閱件數</button>}
      </Field>
      <SyncField record={record} {...sync} />
    </dl>
  </div>;
}
