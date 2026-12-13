import { useMemo, useState } from "react";
import { CatalogApiError, CatalogWorkbench, FetchCatalogApi, failedState } from "../features/catalog";
import type { PortfolioCatalogRecord, ReviewAction, ViewState } from "../features/catalog";
import { attachSyntheticEvidence, idempotencyKey, useViewState } from "../shell/runtime";
import { ActionError, describe, type ScreenProps } from "./common";

export function PortfolioCatalogScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new FetchCatalogApi("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  const [state, reload] = useViewState<ViewState<PortfolioCatalogRecord[]>>(
    () => api.list().then((page) => page.items.length ? { kind: "ready" as const, value: page.items } : { kind: "empty" as const, message: "尚未收到可核對的 Pantheon 模型 Portfolio 快照。" })
      .catch((failure) => failedState<PortfolioCatalogRecord[]>(failure)),
    { kind: "loading" }, [api],
  );
  const review = async (record: PortfolioCatalogRecord, action: ReviewAction) => {
    const reason = window.prompt("請輸入核對／退修／暫停原因代碼", action === "request_changes" ? "source_or_description_correction" : action === "pause" ? "temporary_listing_pause" : "catalog_review_completed");
    if (!reason?.trim()) return;
    try {
      const evidence = await attachSyntheticEvidence(fetcher, `catalog ${action} ${record.portfolio_ref}`, "research_confidential");
      await api.review(record.id, '"' + record.version + '"', action, reason.trim(), evidence, idempotencyKey("review_portfolio_catalog"));
      setError(null);
      reload();
    } catch (failure) {
      setError(failure instanceof CatalogApiError && failure.problem.status === 412
        ? "型錄資料已更新，請重新載入並核對後再送出。"
        : describe(failure));
    }
  };
  return <><ActionError error={error} /><CatalogWorkbench state={state} onReview={review} onReload={reload} /></>;
}
