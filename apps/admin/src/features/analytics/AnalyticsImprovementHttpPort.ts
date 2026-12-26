import type { ImprovementComparison, ImprovementPort, Selection } from "./AnalyticsImprovementHandoff";

function selectionBody({ metric, group, start, end, as_of, record_id }: Selection): Selection {
  return { metric, group, start, end, as_of, record_id };
}

// Supply the shell's authorized fetch and the authorized target snapshot together.
// Without a target version the workbench keeps its draft-only behavior.
export function createImprovementHttpPort(
  fetcher: typeof fetch,
  target: Readonly<Pick<ImprovementPort, "expected_version">> | undefined,
): ImprovementPort | undefined {
  const version = target?.expected_version;
  if (version === undefined || !Number.isSafeInteger(version) || version < 0) return;

  async function post(action: "preview" | "submit" | "compare", body: object) {
    const response = await fetcher("/api/v1/analytics/improvements/" + action, {
      method: "POST", mode: "same-origin", credentials: "same-origin", redirect: "error",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify(body), signal: AbortSignal.timeout(30_000),
    });
    if (response.status !== 200) {
      throw Object.assign(new Error("Improvement request failed"), { status: response.status });
    }
    return response.json();
  }

  return {
    expected_version: version,
    async preview(selection) {
      const snapshot = await post("preview", selectionBody(selection));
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
      const { selection, module, fingerprint, owner_id, problem, measure, target,
        observe_from, observe_until, expected_version, idempotency_key } = request;
      const result = await post("submit", {
        selection: selectionBody(selection), module, fingerprint, owner_id, problem, measure, target,
        observe_from, observe_until, expected_version, idempotency_key,
      });
      if (result?.state === "confirmed" && typeof result.work_id === "string" && result.work_id.trim()) {
        return { state: "confirmed", work_id: result.work_id };
      }
      if (result?.state === "not_connected" && result.work_id === null) return { state: "not_connected" };
      return { state: "unknown" };
    },
    async compare(workId, asOf) {
      const payload = asOf ? { work_id: workId, as_of: asOf } : { work_id: workId };
      return await post("compare", payload) as ImprovementComparison;
    },
  };
}
