import { useEffect, useRef, useState } from "react";
import { CatalogApiError } from "./api";
import { formatTime } from "./PortfolioSourceDetails";
import { exclusions } from "./ServiceDecisions";
import type { CatalogListRow, EndedServices, ImpactDecision, ImpactGroup, KnownImpact, ServiceImpact, UnknownImpact } from "./types";

type Preview = ServiceImpact | { status: "idle" | "loading" } | { status: "error"; message: string };

const reasons: Record<UnknownImpact["reason"], string> = {
  unavailable: "暫時無法取得關聯資料", expired: "關聯資料已過期",
  incomplete: "關聯資料不完整", unverified: "無法驗證關聯資料",
};
const decisions: Record<ImpactDecision, string> = {
  change_classification: "變更分類", new_subscription_handling: "新訂閱處理",
  existing_service_handling: "既有服務處理", pending_application_handling: "待簽申辦處理",
  pending_delivery_handling: "待交付處理",
};

function impactError(error: unknown) {
  if (error instanceof CatalogApiError) {
    const { status, correlation_id } = error.problem;
    const trace = correlation_id ? `（追蹤碼 ${correlation_id}）` : "";
    if ([401, 403, 404].includes(status)) return "無法檢視服務影響，請確認權限及紀錄。" + trace;
    if ([409, 412].includes(status)) return "來源或服務影響已變更，請重新載入型錄並核對。" + trace;
  }
  return "服務影響未知，無法驗證最新資料，請重新查詢。";
}

// The service returns references in stable order. A repeated digest must still
// describe the same evidence the reviewer saw, including its validity window.
function sameEvidence(before: KnownImpact, after: ServiceImpact) {
  if (after.status !== "known" || after.preview_sha256 !== before.preview_sha256) return false;
  const source = before.association_snapshot;
  const latest = after.association_snapshot;
  const sameGroup = (a: ImpactGroup | EndedServices, b: ImpactGroup | EndedServices) =>
    JSON.stringify(a.items) === JSON.stringify(b.items);
  return source.source_version === latest.source_version && source.observed_at === latest.observed_at &&
    source.valid_until === latest.valid_until && sameGroup(before.active_services, after.active_services) &&
    sameGroup(before.pending_applications, after.pending_applications) &&
    sameGroup(before.pending_deliveries, after.pending_deliveries) &&
    sameGroup(before.non_resumable_services, after.non_resumable_services);
}

export const affectedCount = (impact: KnownImpact) =>
  impact.active_services.count + impact.pending_applications.count + impact.pending_deliveries.count;

/** One bound read at a time. Evidence that expired or changed is dropped, never shown as zero. */
export function useServiceImpact(record: CatalogListRow, isCurrent: () => boolean) {
  const request = useRef<AbortController | null>(null);
  const [preview, setPreview] = useState<Preview>({ status: "idle" });
  useEffect(() => () => request.current?.abort(), []);

  useEffect(() => {
    if (preview.status !== "known") return;
    const expires = Date.parse(preview.association_snapshot.valid_until);
    let timer: number;
    function checkExpiry() {
      const remaining = expires - Date.now();
      if (remaining <= 0) {
        setPreview(current => current === preview
          ? { status: "error", message: "服務影響未知，關聯資料已過期。請重新查詢。" } : current);
      } else {
        timer = window.setTimeout(checkExpiry, Math.min(remaining, 2147483647));
      }
    }
    checkExpiry();
    return () => window.clearTimeout(timer);
  }, [preview]);

  /** ``confirmed`` runs instead of a new preview when the evidence on screen still holds. */
  async function read(confirmed?: () => void) {
    if (!isCurrent() || request.current || !record.readServiceImpact) return;
    const shown = preview.status === "known" ? preview : undefined;
    const controller = new AbortController();
    request.current = controller;
    setPreview({ status: "loading" });
    try {
      const result = await record.readServiceImpact(shown?.preview_sha256, controller.signal);
      if (controller.signal.aborted || !isCurrent()) return;
      if (shown && !sameEvidence(shown, result)) throw new Error("Inconsistent service impact");
      if (confirmed && shown) confirmed();
      else setPreview(result);
    } catch (error) {
      if (!controller.signal.aborted && isCurrent()) setPreview({ status: "error", message: impactError(error) });
    } finally {
      request.current = null;
    }
  }

  return { preview, read, known: preview.status === "known" ? preview : undefined, busy: preview.status === "loading",
    reading: () => request.current !== null };
}

function References({ label, group }: { label: string; group: ImpactGroup | EndedServices }) {
  return <div>
    <dt>{label} {group.count} 件</dt>
    <dd>{group.items.length === 0 ? "無" : <ul>{group.items.map(item =>
      <li key={item.id}>{item.id}（v{item.version}{"reason" in item && `・${exclusions[item.reason]}，不可恢復`}）</li>)}</ul>}</dd>
  </div>;
}

export function ImpactSummary({ preview }: { preview: Preview }) {
  switch (preview.status) {
    case "idle": return <p>尚未查詢既有服務、待簽申辦及待交付建議。</p>;
    case "loading": return <p role="status">查詢服務影響中…</p>;
    case "error": return <p role="alert">{preview.message}</p>;
    case "unknown": return <p role="status">服務影響未知，{reasons[preview.reason]}。請重新查詢。</p>;
    case "known": {
      const source = preview.association_snapshot;
      return <>
        <p>來源版本 v{source.source_version}（台北時間）<br />
          觀測於 <time dateTime={source.observed_at}>{formatTime(source.observed_at)}</time>，
          有效至 <time dateTime={source.valid_until}>{formatTime(source.valid_until)}</time></p>
        <dl>
          <References label="既有服務" group={preview.active_services} />
          <References label="待簽申辦" group={preview.pending_applications} />
          <References label="待交付建議" group={preview.pending_deliveries} />
          <References label="已終止或退訂" group={preview.non_resumable_services} />
        </dl>
        <p>待判事項包括{preview.pending_decisions.map(key => decisions[key]).join("、")}。</p>
      </>;
    }
  }
}
