import { useEffect, useState } from "react";
import { ComplianceApi, documents, services, states, target, type PolicyBoard, type PolicyLine } from "./api";
import { ActionForm, Asset, Choices, DecisionRecord, Notes, value } from "./forms";

const roleNames: Record<string, string> = {
  compliance_supervisor: "法遵主管", compliance_reviewer: "法遵審查員", contract_supervisor: "契約主管",
};

function DocumentLine({ api, board, line, actorId, onSaved }: {
  api: ComplianceApi; board: PolicyBoard; line: PolicyLine; actorId?: string; onSaved: (board: PolicyBoard) => void;
}) {
  const latest = line.versions.at(-1);
  const selector = { service_scope: line.service_scope, document: line.document };
  return <details>
    <summary>{documents[line.document]} · {latest ? `v${latest.revision} ${states[latest.state]}` : "待提出版本"} · 公司核定 {line.company_status}</summary>
    <dl><dt>基準</dt><dd>{line.baseline_source}</dd><dt>待核定差異</dt><dd>{line.gap}</dd>
      <dt>責任職務</dt><dd>{roleNames[line.responsible_role] ?? line.responsible_role}</dd></dl>
    {line.versions.slice().reverse().map((row) => <details key={row.revision} open={row === latest || undefined}>
      <summary>v{row.revision} · {states[row.state]} · 提案人 {row.created_by}</summary>
      <p>{row.created_at}{row.effective_at && ` · 合成生效 ${row.effective_at}`}</p>
      <p>版次 SHA-256 <code>{row.revision_sha256}</code></p>
      <dl><dt>修訂內容</dt><dd>{row.change_summary}</dd><dt>適用判斷</dt><dd>{row.applicability}</dd>
        <dt>制度／契約／系統影響</dt><dd>{row.system_impact}</dd>
        <dt>版本證據</dt><dd><Asset evidence={row.document_evidence} /></dd>
        <dt>訓練證據</dt><dd><Asset evidence={row.training_evidence} /></dd>
        <dt>送件判斷及回執</dt><dd>{row.filing_note}{row.filing_receipt && <><br /><Asset evidence={row.filing_receipt} /></>}</dd>
      </dl>
      {row.decision && <DecisionRecord decision={row.decision} />}
    </details>)}
    {latest?.state !== "submitted" && board.allowed_actions.includes("propose_compliance_policy") &&
      <ActionForm key={`propose:${board.version}`} label="建立制度版本並送審" complete="已送交法遵主管。" submit={async (data, key) => {
        const filename = documents[line.document];
        const filingContent = value(data, "filing");
        const [document, training, filing] = await Promise.all([
          api.evidence(`${filename}修訂`, value(data, "document")),
          api.evidence(`${filename}訓練`, value(data, "training")),
          filingContent ? api.evidence(`${filename}送件回執`, filingContent) : Promise.resolve(null),
        ]);
        const body = { ...selector, change_summary: value(data, "summary"), applicability: value(data, "applicability"),
          system_impact: value(data, "impact"), filing_note: value(data, "filing_note"), document_asset_id: document.asset_id,
          training_asset_id: training.asset_id, filing_receipt_asset_id: filing?.asset_id ?? null };
        return async () => onSaved(await api.post<PolicyBoard>("/policies/versions", body, key, board.version));
      }}>
        <Notes name="summary" label="修訂內容" initial={latest?.change_summary} />
        <Notes name="applicability" label="適用判斷" initial={latest?.applicability} />
        <Notes name="impact" label="制度／契約／系統影響" initial={latest?.system_impact} />
        <Notes name="document" label="合成文件版本證據" />
        <Notes name="training" label="合成訓練證據" />
        <Notes name="filing_note" label="送件狀態與依據" initial={latest?.filing_note} maxLength={1000} />
        <Notes name="filing" label="合成送件回執（選填）" required={false} />
      </ActionForm>}
    {latest?.state === "submitted" && latest.created_by !== actorId && board.allowed_actions.includes("decide_compliance_policy") &&
      <ActionForm key={`decide:${board.version}`} label="提交制度覆核" complete="已保存合成覆核。" submit={async (data, key) => {
        const evidence = await api.evidence(`${documents[line.document]}覆核`, value(data, "evidence"));
        const body = { ...selector, ...target(latest), decision: value(data, "decision"),
          reason: value(data, "reason"), evidence_asset_id: evidence.asset_id };
        return async () => onSaved(await api.post<PolicyBoard>("/policies/decisions", body, key, board.version));
      }}>
        <Choices name="decision" label="覆核結果" options={{ return: "退回補正", approve: "合成核准" }} />
        <Notes name="reason" label="決定依據或補正要求" />
        <Notes name="evidence" label="合成覆核證據" />
      </ActionForm>}
  </details>;
}

export function Policies({ api, actorId }: { api: ComplianceApi; actorId?: string }) {
  const [board, setBoard] = useState<PolicyBoard>();
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    const abort = new AbortController();
    api.get<PolicyBoard>("/policies", abort.signal).then(setBoard).catch((failure: Error) => {
      if (!abort.signal.aborted) setError(failure.message);
    });
    return () => abort.abort();
  }, [api, version]);
  return <section className="panel">
    <h3>制度版本與公司核定</h3>
    <button type="button" onClick={() => { setBoard(undefined); setError(""); setNotice(""); setVersion((n) => n + 1); }}>重新載入</button>
    {notice && <p role="status">{notice}</p>}
    {error ? <p role="alert">{error}</p> : !board ? <p role="status">載入制度版本中…</p> :
      board.service_gates.items.map((gate) => <section key={gate.service_scope}>
        <h4>{services[gate.service_scope]}</h4>
        <p>公司核定 {gate.company_status === "approved" ? "已核定" : "TBD"} · 對客顯示 {gate.customer_display_allowed ? "已允許" : "關閉"} · 服務啟用 {gate.service_activation_allowed ? "已允許" : "關閉"}</p>
        {board.lines.filter((line) => line.service_scope === gate.service_scope).map((line) =>
          <DocumentLine key={line.document} api={api} board={board} line={line} actorId={actorId}
            onSaved={(next) => { setBoard(next); setNotice("已保存制度版本作業。"); }} />)}
      </section>)}
  </section>;
}
