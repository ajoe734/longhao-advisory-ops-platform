import { StatePanel, confirmImpact } from "../shell/states";
import { useMemo, useState } from "react";
import { CatalogApiError, CatalogWorkbench, FetchCatalogApi, failedState } from "../features/catalog";
import type { PortfolioCatalogRecord, ReviewAction, ViewState } from "../features/catalog";
import { attachSyntheticEvidence, idempotencyKey, useViewState } from "../shell/runtime";
import { ActionError, describe, type ScreenProps } from "./common";

export function PortfolioCatalogScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchCatalogApi("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState<{
    before: PortfolioCatalogRecord; now: PortfolioCatalogRecord; correctionReason?: string;
  }>();
  const [correction, setCorrection] = useState<{ id: string; version: number; reason: string }>();
  const [state, reload] = useViewState<ViewState<PortfolioCatalogRecord[]>>(
    () => api.list().then((page) => page.items.length ? { kind: "ready" as const, value: page.items } : { kind: "empty" as const, message: "尚未收到可核對的 Pantheon 模型 Portfolio 快照。" })
      .catch((failure) => failedState<PortfolioCatalogRecord[]>(failure)),
    { kind: "loading" }, [api],
  );
  const review = async (record: PortfolioCatalogRecord, action: ReviewAction) => {
    if (!record.allowed_actions.includes(action)) return;
    if (action === "pause" && !confirmImpact({ subject: record.portfolio_ref, version: record.version,
      amount: "不適用", effective: "暫停命令生效時", consequence: "暫停此模型上架" })) return;
    const restored = correction?.id === record.id && correction.version === record.version ? correction.reason : undefined;
    const initial = action === "request_changes" ? restored ?? "source_or_description_correction"
      : action === "pause" ? "temporary_listing_pause" : "catalog_review_completed";
    const reason = window.prompt("請輸入核對／退修／暫停原因代碼", initial);
    if (!reason?.trim()) return;
    try {
      const evidence = await attachSyntheticEvidence(fetcher, `catalog ${action} ${record.portfolio_ref}`, "research_confidential");
      await api.review(record.id, '"' + record.version + '"', action, reason.trim(), evidence, idempotencyKey("review_portfolio_catalog"));
      if (correction?.id === record.id) setCorrection(undefined);
      setError(null);
      reload();
    } catch (failure) {
      if (failure instanceof CatalogApiError && failure.problem.status === 412) {
        try {
          const { value } = await api.get(record.id);
          setCorrection(undefined);
          const correctionReason = action === "request_changes" && value.id === record.id &&
            value.allowed_actions.includes(action) ? reason.trim() : undefined;
          setConflict({ before: record, now: value, correctionReason });
          setError(null);
        } catch (readError) {
          setError(describe(readError));
          reload();
        }
      } else setError(describe(failure));
    }
  };
  if (conflict) return <>
    <StatePanel kind="changed" viewed={`v${conflict.before.version}`} current={`v${conflict.now.version}`}
      reapplyValid={conflict.correctionReason ? () => {
        if (!conflict.correctionReason) return;
        setCorrection({ id: conflict.now.id, version: conflict.now.version, reason: conflict.correctionReason });
        setConflict(undefined);
        reload();
      } : undefined}
      differences={<dl>
        {conflict.correctionReason && <><dt>可套回的退修理由（須再次選擇退回補正）</dt><dd>{conflict.correctionReason}</dd></>}
        <dt>上架狀態</dt><dd>{conflict.before.listing_state} → {conflict.now.listing_state}</dd>
        <dt>來源摘要</dt><dd>{conflict.before.source_snapshot_sha256} → {conflict.now.source_snapshot_sha256}</dd>
        <dt>風險等級</dt><dd>{conflict.before.risk_level} → {conflict.now.risk_level}</dd>
      </dl>} />
    <button type="button" className="worklist-reload" onClick={() => { setConflict(undefined); reload(); }}>重新載入並核對新版</button>
  </>;
  return <><ActionError error={error} /><CatalogWorkbench state={state} onReview={review} onReload={reload} /></>;
}
