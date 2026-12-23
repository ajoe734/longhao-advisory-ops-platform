import { useEffect, useRef, useState } from "react";
import type { AuditApi, Finding, FindingExtensionReceipt, FindingExtensions } from "./api";
import { Action, Choice, Input, Note, UnknownCommands, field } from "./forms";

function matchesExtension(planId: string, finding: Finding, data: FindingExtensions): boolean {
  return Boolean(data && data.plan_id === planId && data.finding_id === finding.id
    && data.due_on === finding.due_on
    && typeof data.version === "number" && Number.isInteger(data.version) && data.version >= 1
    && typeof data.effective_due_on === "string"
    && typeof data.original_overdue === "boolean"
    && typeof data.effective_overdue === "boolean"
    && (data.pending_id === null || typeof data.pending_id === "string")
    && Array.isArray(data.extensions)
    && data.policy_status === "TBD");
}

function ExtensionHistory({ data }: { data: FindingExtensions }) {
  if (!data.extensions.length) return <p>尚無展延申請紀錄。</p>;
  return <ol>
    {data.extensions.map((entry) => {
      const decision = entry.decision;
      return <li key={entry.id}>
        <p>
          展延申請 {entry.at} · {entry.actor_id} · 申請新期限{" "}
          <time dateTime={entry.requested_due_on}>{entry.requested_due_on}</time>
          {entry.id === data.pending_id && !decision ? " · 待獨立核定" : ""}
        </p>
        <p>展延理由：{entry.reason}</p>
        <p>暫時控制措施：{entry.interim_controls}</p>
        <p>殘餘風險：{entry.residual_risk}</p>
        <p>
          申請時原期限 {entry.due_on}（{entry.original_overdue ? "已逾期" : "未逾期"}） ·
          申請時有效期限 {entry.effective_due_on}（{entry.effective_overdue ? "已逾期" : "未逾期"}）
        </p>
        <p>申請 SHA-256 <code>{entry.sha256}</code></p>
        {decision ? <div>
          <p>
            {decision.decision === "approve" ? "核准展延" : decision.decision === "reject" ? "退回展延" : "核定結果未知"}
            {" · "}{decision.at} · {decision.actor_id} · {decision.note}
          </p>
          <p>
            核定前原期限 {decision.due_on}（{decision.original_overdue ? "已逾期" : "未逾期"}） ·
            核定前有效期限 {decision.effective_due_on}（{decision.effective_overdue ? "已逾期" : "未逾期"}）
          </p>
          <p>對應申請 SHA-256 <code>{decision.request_sha256}</code></p>
        </div> : <p>核定狀態：待指定獨立複查者核定</p>}
      </li>;
    })}
  </ol>;
}

export function FindingExtension({ api, planId, finding, version, mode, canDecide = false, extension, onLoaded, onSaved }: {
  api: AuditApi;
  planId: string;
  finding: Finding;
  version: number;
  mode: "request" | "decide";
  canDecide?: boolean;
  extension?: FindingExtensions;
  onLoaded: (data: FindingExtensions | undefined) => void;
  onSaved: (saved: FindingExtensions, historical: boolean) => void;
}) {
  const path = `/plans/${planId}/findings/${finding.id}/extensions`;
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
    onLoaded(undefined);
    try {
      const data = await api.get<FindingExtensions>(path, controller.signal);
      if (controller.signal.aborted) return;
      if (!matchesExtension(planId, finding, data)) {
        setError("展延紀錄與目前缺失不符，無法顯示。請按「查詢展延紀錄」重新查詢。");
        return;
      }
      onLoaded(data);
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(failure instanceof Error && failure.message ? failure.message : "展延紀錄暫時無法載入。");
      }
    } finally {
      if (request.current === controller) request.current = null;
      if (!controller.signal.aborted) setLoading(false);
    }
  };

  const pendingEntry = extension?.pending_id
    ? extension.extensions.find((row) => row.id === extension.pending_id && row.decision === null)
    : undefined;
  const canRequest = Boolean(
    mode === "request" && extension && (extension.state === "open" || extension.state === "returned")
    && !extension.pending_id
    && (!extension.allowed_actions || extension.allowed_actions.includes("request_audit_finding_extension")),
  );
  const allowedToDecide = Boolean(
    canDecide || extension?.allowed_actions?.includes("decide_audit_finding_extension"),
  );

  return <section aria-label="展延申請與核定">
    <h5>展延紀錄與申請</h5>
    {mode === "request" && <UnknownCommands api={api} path={path} />}
    <button type="button" disabled={loading} onClick={load}>
      {loading ? "載入中…" : extension ? "重新查詢展延" : "查詢展延紀錄"}
    </button>
    {error && <p role="alert">{error}</p>}
    {extension && <>
      <p>展延政策狀態：{extension.policy_status}（上限與核決規則待核定）</p>
      {extension.version !== version && <p role="status">
        展延紀錄版本（{extension.version}）與目前計畫版本（{version}）不同，請按「重新查詢展延」核對最新狀態。
      </p>}
      <ExtensionHistory data={extension} />
      {canRequest && <Action scope="target" label="送出展延申請" version={extension.version}
        submit={(data, intent) => api.post<FindingExtensionReceipt>(path, {
          reason: field(data, "reason"),
          interim_controls: field(data, "interim_controls"),
          residual_risk: field(data, "residual_risk"),
          requested_due_on: field(data, "requested_due_on"),
        }, intent, extension.version)}
        onSaved={({ extension: saved }) => {
          if (saved?.plan_id !== planId || saved.finding_id !== finding.id) {
            throw new Error("回應與提交的缺失不符，請重新查詢展延紀錄。");
          }
          const historical = saved.version <= extension.version;
          if (!historical) onLoaded(saved);
          onSaved(saved, historical);
        }}>
        <Note name="reason" label="展延理由" />
        <Note name="interim_controls" label="暫時控制措施" />
        <Note name="residual_risk" label="殘餘風險" />
        <Input name="requested_due_on" label="申請新期限（UTC）" type="date" />
      </Action>}
      {mode === "decide" && pendingEntry && extension.state !== "closed" && (allowedToDecide ?
        <Action scope="target" label="送出展延核定" version={extension.version}
          submit={(data, intent) => api.post<FindingExtensionReceipt>(`${path}/${pendingEntry.id}/decision`, {
            decision: field(data, "decision"),
            note: field(data, "note"),
          }, intent, extension.version)}
          onSaved={({ extension: saved }) => {
            if (saved?.plan_id !== planId || saved.finding_id !== finding.id) {
              throw new Error("回應與核定的缺失不符，請重新查詢展延紀錄。");
            }
            const historical = saved.version <= extension.version;
            if (!historical) onLoaded(saved);
            onSaved(saved, historical);
          }}>
          <Choice name="decision" label="核定結果" options={{ approve: "核准展延", reject: "退回展延" }} />
          <Note name="note" label="核定說明" />
        </Action> : <p>目前身分無核定權限，僅供檢視展延歷程。</p>)}
    </>}
  </section>;
}
