import { M04ApiError } from "./api";
import type { ViewState } from "./types";

type Failure = Extract<ViewState<never>, { kind: "denied" | "error" }>;
export type Conflict<T> = { kind: "conflict"; value: T; currentVersion: number | null; message: string };

export function failedState<T>(error: unknown): Failure;
export function failedState<T>(error: unknown, previous: T): Failure | Conflict<T>;
export function failedState<T>(error: unknown, previous?: T): Failure | Conflict<T> {
  if (error instanceof M04ApiError) {
    if ([401, 403, 404].includes(error.problem.status)) return { kind: "denied", correlationId: error.problem.correlation_id };
    if (error.problem.status === 412 && previous !== undefined) {
      const version = error.problem.current_version;
      const currentVersion = typeof version === "number" && Number.isSafeInteger(version) ? version : null;
      return { kind: "conflict", value: previous, currentVersion, message: "案件已被其他人更新，請重載並檢視差異後再送出核定。" };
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
