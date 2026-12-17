import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { CatalogApiError } from "./api";
import { formatTime, listingLabel, reviewLabel } from "./PortfolioSourceDetails";
import type { CatalogListRow, ImpactDecision, ImpactGroup, KnownImpact, ReviewAction, ServiceImpact, UnknownImpact } from "./types";

type Preview = ServiceImpact | { status: "idle" | "loading" } | { status: "error"; message: string };

const reasons: Record<UnknownImpact["reason"], string> = {
  unavailable: "暫時無法取得關聯資料", expired: "關聯資料已過期",
  incomplete: "關聯資料不完整", unverified: "無法驗證關聯資料",
};
const decisions: Record<ImpactDecision, string> = {
  change_classification: "變更分類", new_subscription_handling: "新訂閱處理",
  existing_service_handling: "既有服務處理", pending_application_handling: "待簽申辦處理",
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
  const sameGroup = (a: ImpactGroup, b: ImpactGroup) => a.count === b.count &&
    a.items.every(({ id, version }, i) => {
      const item = b.items[i];
      return item?.id === id && item.version === version;
    });
  return source.source_version === latest.source_version && source.observed_at === latest.observed_at &&
    source.valid_until === latest.valid_until && sameGroup(before.active_services, after.active_services) &&
    sameGroup(before.pending_applications, after.pending_applications);
}

function References({ label, group }: { label: string; group: ImpactGroup }) {
  return <div>
    <dt>{label} {group.count} 件</dt>
    <dd>{group.items.length === 0 ? "無" : <ul>{group.items.map(item =>
      <li key={item.id}>{item.id}（v{item.version}）</li>)}</ul>}</dd>
  </div>;
}

function ImpactSummary({ preview }: { preview: Preview }) {
  switch (preview.status) {
    case "idle": return <p>尚未查詢既有服務及待簽申辦。</p>;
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
        </dl>
        <p>待判事項包括{preview.pending_decisions.map(key => decisions[key]).join("、")}。</p>
      </>;
    }
  }
}

export function CatalogReviewConfirmation({ record, action, isCurrent, onCancel, onConfirm }: {
  record: CatalogListRow;
  action: ReviewAction;
  isCurrent: () => boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const title = useRef<HTMLHeadingElement>(null);
  const request = useRef<AbortController | null>(null);
  const [preview, setPreview] = useState<Preview>({ status: "idle" });
  useLayoutEffect(() => {
    title.current?.focus();
    return () => request.current?.abort();
  }, []);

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

  async function readImpact(confirm: boolean) {
    if (!isCurrent() || request.current || !record.readServiceImpact) return;
    const previous = preview.status === "known" ? preview.preview_sha256 : undefined;
    const controller = new AbortController();
    request.current = controller;
    setPreview({ status: "loading" });
    try {
      const result = await record.readServiceImpact(previous, controller.signal);
      if (controller.signal.aborted || !isCurrent()) return;
      if (preview.status === "known" && !sameEvidence(preview, result)) throw new Error("Inconsistent service impact");
      if (confirm && preview.status === "known") onConfirm();
      else setPreview(result);
    } catch (error) {
      if (!controller.signal.aborted && isCurrent()) setPreview({ status: "error", message: impactError(error) });
    } finally {
      request.current = null;
    }
  }

  function confirm() {
    if (request.current) return;
    // Recheck evidence the reviewer actually saw. Preview access is not a review privilege.
    if (preview.status === "known") void readImpact(true);
    else onConfirm();
  }

  return <section className="panel worklist-state work-item" aria-labelledby="catalog-review-title">
    <h3 id="catalog-review-title" ref={title} tabIndex={-1}>確認型錄審查版本</h3>
    <dl>
      <div><dt>模型</dt><dd>{record.portfolio_name}（{record.portfolio_ref}）</dd></div>
      <div><dt>紀錄 ID</dt><dd>{record.id}</dd></div>
      <div><dt>審查版本</dt><dd>v{record.version}</dd></div>
      <div><dt>來源快照版本</dt><dd>v{record.snapshot_version}</dd></div>
      <div><dt>來源快照 SHA-256</dt><dd>{record.source_snapshot_sha256}</dd></div>
      <div><dt>說明版本</dt><dd>{record.description_version}</dd></div>
      <div><dt>風險揭露版本</dt><dd>{record.risk_disclosure_version}</dd></div>
      <div><dt>目前狀態</dt><dd>{listingLabel(record)}</dd></div>
      <div><dt>預定動作</dt><dd>{reviewLabel(action)}</dd></div>
    </dl>
    <section aria-labelledby="catalog-impact-title">
      <h4 id="catalog-impact-title">服務影響預覽</h4>
      <div aria-live="polite">{record.readServiceImpact
        ? <ImpactSummary preview={preview} />
        : <p>服務影響未知，這份清單未提供查詢連線。請重新載入型錄。</p>}</div>
      <p className="catalog-boundary">本次只審查此型錄版本。預覽不代表核定，也不會變更會員權益。</p>
    </section>
    <footer className="worklist-controls">
      <button type="button" onClick={onCancel}>取消</button>
      {record.readServiceImpact && <button type="button" disabled={preview.status === "loading"}
        onClick={() => void readImpact(false)}>{preview.status === "known" ? "重新查證服務影響" : "查詢服務影響"}</button>}
      <button type="button" className="primary" disabled={preview.status === "loading"} onClick={confirm}>確認{reviewLabel(action)}</button>
    </footer>
  </section>;
}
