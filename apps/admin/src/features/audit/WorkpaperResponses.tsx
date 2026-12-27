import { useEffect, useRef, useState } from "react";
import { type AuditApi, type WorkpaperResponses, evidenceStatuses, units } from "./api";

function matchesResponses(planId: string, workpaperId: string, data: WorkpaperResponses): boolean {
  return Boolean(
    data && data.plan_id === planId && data.workpaper_id === workpaperId
    && typeof data.version === "number" && Number.isInteger(data.version) && data.version >= 1
    && Array.isArray(data.responses),
  );
}

export function WorkpaperResponsesPanel({ api, planId, workpaperId }: {
  api: AuditApi;
  planId: string;
  workpaperId: string;
}) {
  const path = `/plans/${planId}/workpapers/${workpaperId}/responses`;
  const [data, setData] = useState<WorkpaperResponses>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  const load = async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setError("");
    setData(undefined);
    try {
      const result = await api.get<WorkpaperResponses>(path, controller.signal);
      if (controller.signal.aborted) return;
      if (!matchesResponses(planId, workpaperId, result)) {
        setError("責任單位說明與目前底稿不符，無法顯示。請按「查詢責任單位說明」重新查詢。");
        return;
      }
      setData(result);
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(failure instanceof Error && failure.message ? failure.message : "責任單位說明暫時無法載入。");
      }
    } finally {
      if (request.current === controller) request.current = null;
      if (!controller.signal.aborted) setLoading(false);
    }
  };

  return <section aria-label="責任單位說明">
    <h5>責任單位說明</h5>
    <p>責任單位說明僅供補充紀錄，不改寫原證據或內稽結論。</p>
    <button type="button" disabled={loading} onClick={load}>
      {loading ? "載入中…" : data ? "重新查詢責任單位說明" : "查詢責任單位說明"}
    </button>
    {error && <p role="alert">{error}</p>}
    {data && (data.responses.length === 0 ? <p>尚無責任單位說明。</p> : <ol>
      {data.responses.map((entry) => <li key={entry.id}>
        <p>
          {entry.at} · {units[entry.responsible_unit] ?? entry.responsible_unit} · {entry.actor_id} ·{" "}
          {evidenceStatuses[entry.evidence_status] ?? entry.evidence_status}
        </p>
        <p>{entry.explanation}</p>
        <p>
          對應底稿 SHA-256 <code>{entry.workpaper_sha256}</code> · 說明 SHA-256 <code>{entry.sha256}</code>
        </p>
      </li>)}
    </ol>)}
  </section>;
}
