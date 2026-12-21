import { M12ApiError } from "./api";
import type { ComparisonRequest, ComparisonSide, Money, PolicyComparison, ViewState } from "./types";

export function failedState<T>(error: unknown, previous?: T): ViewState<T> {
  if (error instanceof M12ApiError) {
    if (error.problem.status === 403 || error.problem.status === 404) return { kind: "denied", correlationId: error.problem.correlation_id };
    if (error.problem.status === 412 && previous && error.problem.current_version) {
      return { kind: "conflict", value: previous, currentVersion: error.problem.current_version, message: "資料已被其他人更新，請重載並檢視差異。" };
    }
    if (error.problem.status === 503 && previous !== undefined) {
      return { kind: "stale", value: previous, message: "相依資料來源暫時失效，顯示的是最後成功結果。" };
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

export function newIdempotencyKey(): string {
  const random = Array.from(crypto.getRandomValues(new Uint8Array(16)))
    .map(byte => byte.toString(16).padStart(2, "0"))
    .join("");
  return `m12-${random}`;
}

// Treat the two sides as one response. A partial or older envelope cannot be rendered.
export function matchesComparison(request: ComparisonRequest, result: PolicyComparison): boolean {
  const { snapshot, basis_sha256, delta } = result;
  const currency = delta.currency;
  const validMoney = (m: Money) => m.currency === currency && typeof m.amount === "string" && /^-?\d+(\.\d{1,6})?$/.test(m.amount);
  const digest = (value: string) => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
  const positive = (n: number) => Number.isSafeInteger(n) && n > 0;
  const ref = (value: string | null) => value === null || (typeof value === "string" && value.length > 0);
  if (!result.preview_id || result.live_payable !== false || !digest(basis_sha256) ||
      !/^[A-Z]{3}$/.test(currency) || !validMoney(delta) || !snapshot.rows.length ||
      snapshot.period_start !== request.period_start || snapshot.period_end !== request.period_end ||
      Date.parse(snapshot.revenue_cutoff_at) !== Date.parse(request.revenue_cutoff_at)) return false;
  const split = result.split_delta;
  if (![split.sales_award, split.marketing_award, split.company_retained].every(validMoney)) return false;
  const ids = new Set(snapshot.rows.map(row => row.recognition_id));
  if (ids.size !== snapshot.rows.length || (request.recognition_ids.length &&
      (ids.size !== request.recognition_ids.length || request.recognition_ids.some(id => !ids.has(id))))) return false;

  function validSide(side: ComparisonSide, id: string) {
    return side.policy_id === id && positive(side.policy_version) && positive(side.resource_version) &&
      digest(side.policy_sha256) && side.basis_sha256 === basis_sha256 && side.live_payable === false &&
      ["draft", "approved", "retired"].includes(side.state) && Number.isFinite(Date.parse(side.effective_from)) &&
      (side.effective_until === null || Number.isFinite(Date.parse(side.effective_until))) &&
      Array.isArray(side.unapproved_assumptions) && side.unapproved_assumptions.every(v => typeof v === "string") &&
      validMoney(side.control_total) && side.lines.length === snapshot.rows.length &&
      side.lines.every((line, index) => {
        const row = snapshot.rows[index]!;
        return line.policy_id === id && row.recognition_id && row.contract_id && row.customer_id &&
          line.recognition_id === row.recognition_id && line.customer_id === row.customer_id &&
          line.contract_id === row.contract_id && validMoney(row.basis) && line.basis.amount === row.basis.amount &&
          [line.basis, line.base_pool, line.marketing_award, line.sales_award, line.company_retained].every(validMoney) &&
          typeof line.base_pool_rate === "string" && typeof line.marketing_age_coefficient === "string" &&
          Number.isFinite(Date.parse(row.occurred_at)) && Date.parse(row.occurred_at) <= Date.parse(request.revenue_cutoff_at) &&
          positive(row.customer_year) && typeof row.continuous_auto_renew === "boolean" &&
          ref(row.current_owner_id) && ref(row.marketing_attribution_id) && ref(row.conversion_id) && ref(row.salesperson_id) &&
          (row.conversion_id ? typeof row.conversion_approved === "boolean" && row.salesperson_id !== null :
            row.conversion_approved === null && row.salesperson_id === null) &&
          line.conversion_id === row.conversion_id && line.salesperson_id === row.salesperson_id &&
          line.marketing_attribution_id === row.marketing_attribution_id &&
          Array.isArray(line.rule_trace_codes) && line.rule_trace_codes.every(v => typeof v === "string");
      });
  }
  return request.policy_id !== request.compare_policy_id && validSide(result.a, request.policy_id) &&
    validSide(result.b, request.compare_policy_id);
}
