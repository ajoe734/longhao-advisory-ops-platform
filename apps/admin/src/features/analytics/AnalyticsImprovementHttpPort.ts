import type { DataGapPort, DataGapRequest } from "./AnalyticsDataGaps";
import type { ImprovementComparison, ImprovementPort, ImprovementReader, Selection } from "./AnalyticsImprovementHandoff";

function selectionBody({ metric, group, start, end, as_of, record_id, source, service, rule_version }: Selection): Selection {
  return { metric, group, start, end, as_of, record_id, source, service, rule_version };
}

export function createImprovementReader(fetcher: typeof fetch, options?: Omit<ImprovementReader, "compare">): ImprovementReader {
  return {
    works: options?.works,
    listWorks: options?.listWorks,
    async compare(workId, asOf) {
      return await post(fetcher, "improvements/compare", { work_id: workId, as_of: asOf }, crypto.randomUUID()) as ImprovementComparison;
    },
  };
}

type Target = Readonly<{ expected_version: number }>;
type Endpoint = "improvements/preview" | "improvements/submit" | "improvements/compare" | "data-gaps/dispatch";

async function post(fetcher: typeof fetch, endpoint: Endpoint, body: object, key: string, lookupOnly = false, ifMatch?: string) {
  const response = await fetcher("/api/v1/analytics/" + endpoint, {
    method: "POST", mode: "same-origin", credentials: "same-origin", redirect: "error",
    headers: {
      Accept: "application/json", "Content-Type": "application/json", "Idempotency-Key": key,
      ...(ifMatch ? { "If-Match": ifMatch } : {}),
      ...(lookupOnly ? { "Analytics-Lookup-Only": "true" } : {}),
    },
    body: JSON.stringify(body), signal: AbortSignal.timeout(30_000),
  });
  if (response.status !== 200) throw Object.assign(new Error("Analytics request failed"), { status: response.status });
  return response.json();
}

async function command(fetcher: typeof fetch, endpoint: "data-gaps/dispatch" | "improvements/submit",
  body: Target & { idempotency_key: string }, version: number, lookupOnly: boolean) {
  if (!lookupOnly && body.expected_version !== version) {
    throw Object.assign(new Error("Target version changed"), { status: 409 });
  }
  const result = await post(fetcher, endpoint, body, body.idempotency_key, lookupOnly, '"' + body.expected_version + '"');
  if (result?.state === "confirmed" && typeof result.work_id === "string" && result.work_id.trim()) {
    return { state: "confirmed" as const, work_id: result.work_id };
  }
  if (result?.state === "not_connected" && result.work_id === null) return { state: "not_connected" as const };
  return { state: "unknown" as const };
}

export function createImprovementHttpPort(
  fetcher: typeof fetch, target: Target | undefined, options?: Omit<ImprovementReader, "compare">,
): ImprovementPort | undefined {
  const version = target?.expected_version;
  if (version === undefined || !Number.isSafeInteger(version) || version < 0) return;

  function send(request: Parameters<ImprovementPort["submit"]>[0], lookupOnly: boolean) {
    const { selection, module, fingerprint, owner_id, problem, measure, target,
      observe_from, observe_until, expected_version, idempotency_key } = request;
    const body = { selection: selectionBody(selection), module, fingerprint, owner_id, problem, measure, target,
      observe_from, observe_until, expected_version, idempotency_key };
    return command(fetcher, "improvements/submit", body, version!, lookupOnly);
  }

  return {
    expected_version: version,
    ...createImprovementReader(fetcher, options),
    async preview(selection) {
      const snapshot = await post(fetcher, "improvements/preview", selectionBody(selection), crypto.randomUUID());
      if (!snapshot?.selection || !Array.isArray(snapshot.evidence) ||
          !Array.isArray(snapshot.rule_versions) || typeof snapshot.fingerprint !== "string") {
        throw new Error("Invalid improvement preview");
      }
      return snapshot;
    },
    submit: request => send(request, false),
    recover: request => send(request, true),
  };
}

export function createDataGapHttpPort(fetcher: typeof fetch, target: Target | undefined): DataGapPort | undefined {
  const version = target?.expected_version;
  if (version === undefined || !Number.isSafeInteger(version) || version < 0) return;

  function send(request: DataGapRequest, lookupOnly: boolean) {
    const { scope, metric, group, source, service, rule_version, start, end, as_of, module, owner_id,
      gap_summary, expected_version, idempotency_key } = request;
    const body = { scope, metric, group, source, service, rule_version, start, end, as_of, module, owner_id,
      gap_summary, expected_version, idempotency_key };
    return command(fetcher, "data-gaps/dispatch", body, version!, lookupOnly);
  }

  return {
    expected_version: version,
    dispatch: request => send(request, false),
    recover: request => send(request, true),
  };
}
