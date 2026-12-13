import { CatalogApiError } from "./api";
import type { ViewState } from "./types";

export function failedState<T>(error: unknown, previous?: T): ViewState<T> {
  if (error instanceof CatalogApiError) {
    if (error.problem.status === 403 || error.problem.status === 404) return { kind: "denied", correlationId: error.problem.correlation_id };
    if (error.problem.status === 412 && previous && error.problem.current_version) {
      return { kind: "conflict", value: previous, currentVersion: error.problem.current_version, message: "型錄已被其他角色更新；請重新載入後再決定。" };
    }
    return { kind: "error", problem: error.problem };
  }
  return { kind: "error", problem: { status: 500, code: "ui_unexpected_error", detail: "無法讀取 Portfolio 型錄。", correlation_id: "unknown", retryable: true } };
}
