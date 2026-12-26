import type { DataGapPort, DataGapRequest } from "./AnalyticsDataGaps";
import type { ImprovementComparison, ImprovementPort, ImprovementWorkRef, Selection } from "./AnalyticsImprovementHandoff";

function selectionBody({ metric, group, start, end, as_of, record_id }: Selection): Selection {
  return { metric, group, start, end, as_of, record_id };
}

export type ImprovementHttpPortOptions = {
  /** Enable once the host/gateway promotes the ux5_extended OpenAPI contract requiring Idempotency-Key on all POSTs. */
  sendIdempotencyHeader?: boolean;
  /** Authorized existing improvement work references for mature-day return comparison. */
  works?: readonly ImprovementWorkRef[];
  /** Optional lazy loader returning authorized existing improvement work references. */
  listWorks?: () => Promise<readonly ImprovementWorkRef[]>;
};

// Supply the shell's authorized fetch and the authorized target snapshot together.
// Without a target version the workbench keeps its draft-only behavior.
export function createImprovementHttpPort(
  fetcher: typeof fetch,
  target: Readonly<Pick<ImprovementPort, "expected_version">> | undefined,
  options?: ImprovementHttpPortOptions,
): ImprovementPort | undefined {
  const version = target?.expected_version;
  if (version === undefined || !Number.isSafeInteger(version) || version < 0) return;

  async function post(action: "preview" | "submit" | "compare", body: object, idempotencyKey?: string) {
    const headers: Record<string, string> = { Accept: "application/json", "Content-Type": "application/json" };
    if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
    const response = await fetcher("/api/v1/analytics/improvements/" + action, {
      method: "POST", mode: "same-origin", credentials: "same-origin", redirect: "error",
      headers,
      body: JSON.stringify(body), signal: AbortSignal.timeout(30_000),
    });
    if (response.status !== 200) {
      throw Object.assign(new Error("Improvement request failed"), { status: response.status });
    }
    return response.json();
  }

  async function sendSubmit(request: Parameters<ImprovementPort["submit"]>[0]) {
    const { selection, module, fingerprint, owner_id, problem, measure, target,
      observe_from, observe_until, expected_version, idempotency_key } = request;
    const result = await post("submit", {
      selection: selectionBody(selection), module, fingerprint, owner_id, problem, measure, target,
      observe_from, observe_until, expected_version, idempotency_key,
    }, options?.sendIdempotencyHeader ? idempotency_key : undefined);
    if (result?.state === "confirmed" && typeof result.work_id === "string" && result.work_id.trim()) {
      return { state: "confirmed" as const, work_id: result.work_id };
    }
    if (result?.state === "not_connected" && result.work_id === null) return { state: "not_connected" as const };
    return { state: "unknown" as const };
  }

  return {
    expected_version: version,
    works: options?.works,
    listWorks: options?.listWorks,
    async preview(selection) {
      const key = options?.sendIdempotencyHeader ? crypto.randomUUID() : undefined;
      const snapshot = await post("preview", selectionBody(selection), key);
      // Proposal.matches compares the actual selection, evidence and values.
      if (!snapshot?.selection || !Array.isArray(snapshot.evidence) ||
          !Array.isArray(snapshot.rule_versions) || typeof snapshot.fingerprint !== "string") {
        throw new Error("Invalid improvement preview");
      }
      return snapshot;
    },
    async submit(request) {
      if (request.expected_version !== version) {
        throw Object.assign(new Error("Target version changed"), { status: 409 });
      }
      return sendSubmit(request);
    },
    async recover(request) {
      // Send the exact original request so backend lookup-first can recover an already-accepted
      // receipt even after target.expected_version advances; backend still rejects new stale writes.
      return sendSubmit(request);
    },
    async compare(workId, asOf) {
      const payload = asOf ? { work_id: workId, as_of: asOf } : { work_id: workId };
      return await post("compare", payload, crypto.randomUUID()) as ImprovementComparison;
    },
  };
}

/** Same-origin HTTP adapter for POST /api/v1/analytics/data-gaps/dispatch. */
export function createDataGapHttpPort(
  fetcher: typeof fetch,
  target: Readonly<Pick<DataGapPort, "expected_version">> | undefined,
): DataGapPort | undefined {
  const version = target?.expected_version;
  if (version === undefined || !Number.isSafeInteger(version) || version < 0) return;

  async function sendDispatch(request: DataGapRequest) {
    const { scope, metric, group, source, service, rule_version, start, end, as_of, module, owner_id, gap_summary, expected_version, idempotency_key } = request;
    const body: Record<string, unknown> = {
      scope, metric, start, end, as_of, module, owner_id, gap_summary, expected_version, idempotency_key,
    };
    if (group !== undefined) body.group = group;
    if (source !== undefined) body.source = source;
    if (service !== undefined) body.service = service;
    if (rule_version !== undefined) body.rule_version = rule_version;
    const response = await fetcher("/api/v1/analytics/data-gaps/dispatch", {
      method: "POST", mode: "same-origin", credentials: "same-origin", redirect: "error",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "Idempotency-Key": idempotency_key,
      },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(30_000),
    });
    if (response.status !== 200) {
      throw Object.assign(new Error("Data gap dispatch failed"), { status: response.status });
    }
    const result = await response.json();
    if (result?.state === "confirmed" && typeof result.work_id === "string" && result.work_id.trim()) {
      return { state: "confirmed" as const, work_id: result.work_id };
    }
    if (result?.state === "not_connected" && result.work_id === null) return { state: "not_connected" as const };
    return { state: "unknown" as const };
  }

  return {
    expected_version: version,
    async dispatch(request: DataGapRequest) {
      if (request.expected_version !== version) {
        throw Object.assign(new Error("Target version changed"), { status: 409 });
      }
      return sendDispatch(request);
    },
    async recover(request: DataGapRequest) {
      // Allow lookup-first recovery of an already-accepted receipt across version changes;
      // backend refuses creating a new item with a stale expected_version.
      return sendDispatch(request);
    },
  };
}
