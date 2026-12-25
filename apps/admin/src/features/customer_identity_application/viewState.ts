import { createContext, type RefObject, useLayoutEffect, useState, useSyncExternalStore } from "react";
import { M01ApiError, reviewFor } from "./api";
import type { LegendFlowRegistration, MergeCase, ViewState } from "./types";

export function failedState<T>(error: unknown, previous?: T): ViewState<T> {
  if (error instanceof M01ApiError) {
    if (error.problem.status === 401 || error.problem.status === 403 || error.problem.status === 404) return { kind: "denied", correlationId: error.problem.correlation_id };
    if (error.problem.status === 412 && previous && error.problem.current_version) {
      return { kind: "conflict", value: previous, currentVersion: error.problem.current_version, message: "資料已被其他人更新，請重載並檢視差異。" };
    }
    return { kind: "error", problem: error.problem };
  }
  return {
    kind: "error",
    problem: { status: 500, code: "ui_unexpected_error", detail: "無法完成操作，請保留畫面並重試。", correlation_id: "unknown", retryable: true },
  };
}

export function isAllowed(allowedActions: string[], operationId: string): boolean {
  return allowedActions.includes(operationId);
}

export function localTime(value?: string | null) {
  return value ? new Date(value).toLocaleString("zh-TW", { timeZone: "Asia/Taipei", hour12: false }) + "（台北）" : "未提供";
}

/** What an identity review is opened from: a website receipt, or the customer record itself. */
export type ReviewSubject = Pick<LegendFlowRegistration, "id" | "tenant_id" | "customer_id" | "duplicate_review_case_ids">;
export type ActiveReceipt = { row: ReviewSubject; close: () => void };
export const ReceiptContext = createContext<{
  customerId: string;
  tenantId: string;
  receipt: ActiveReceipt | null;
  select: (receipt: ActiveReceipt | null) => void;
} | null>(null);

/**
 * Moves the unsent review opinion to its stored draft. The opinion form sets it while it is on the
 * page. Call it before a command that takes the form away, so nobody is asked about it afterwards.
 */
export const KeepOpinion = createContext<RefObject<(() => void) | null> | null>(null);

const noSubscription = () => () => {};
const noReview = () => undefined;

// Keep the version on screen through the shell's transient loading state.
// Changing record or losing access discards the previous comparison.
export function useReview<T extends LegendFlowRegistration | MergeCase>(state: ViewState<T>) {
  const current = state.kind === "ready" ? state.value : undefined;
  const review = current && reviewFor(current);
  const outcome = useSyncExternalStore(review?.subscribe ?? noSubscription, review?.snapshot ?? noReview);
  useLayoutEffect(() => {
    if (current && review) return () => review.detach(current);
  }, [current, review]);
  const [viewed, setViewed] = useState<T>();
  const changed = current && viewed && current.id === viewed.id && current.tenant_id === viewed.tenant_id
    && current.version !== viewed.version;
  useLayoutEffect(() => {
    if (state.kind === "denied" || outcome?.kind === "denied") setViewed(undefined);
    else if (current && !changed) setViewed(current);
  }, [current, changed, state.kind, outcome]);
  return { review, outcome, previous: changed ? viewed : undefined, accept: () => setViewed(current) };
}
