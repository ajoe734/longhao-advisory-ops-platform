import { ComplianceApi, documents, services, states, target, type PolicyBoard, type PolicyLine, type PolicyVersion } from "./api";
import { ActionForm, Asset, Choices, DecisionRecord, Notes, leaveEditors, sameEvidence, useCommands, value, type Commands } from "./forms";

const roleNames: Record<string, string> = {
  compliance_supervisor: "法遵主管", compliance_reviewer: "法遵審查員", contract_supervisor: "契約主管",
};

function VersionSummary({ row }: { row: PolicyVersion }) {
  return <>
    v{row.revision} · {states[row.state]} · {row.state === "approved"
      ? `合成生效時間 ${row.effective_at ?? "未提供"}` : "尚未生效"}
    {" · "}{row.change_summary} · SHA-256 <code>{row.revision_sha256}</code>
  </>;
}

function DocumentLine({ commands, board, line, actorId }: {
  commands: Commands<PolicyBoard>; board: PolicyBoard; line: PolicyLine; actorId?: string;
}) {
  const { api } = commands;
  const approved = Array.isArray(line.versions) && line.versions.filter(row => row?.state === "approved");
  if (!approved || approved.length > 1 || line.versions.some(row =>
    row?.service_scope !== line.service_scope || row.document !== line.document)) {
    return <p role="alert">{documents[line.document]}的版本資料不完整或不一致，請重新載入。</p>;
  }
  const [current] = approved;
  // Returned revisions stay in history. Only the latest can still need attention.
  const latest = line.versions.at(-1);
  const revision = latest?.state === "submitted" || latest?.state === "returned" ? latest : undefined;
  const subject = `${services[line.service_scope]}／${documents[line.document]}`;
  const versions = (view: PolicyBoard) => view.lines.find(item =>
    item.service_scope === line.service_scope && item.document === line.document)?.versions;
  const describe = (view: PolicyBoard) => {
    const row = versions(view)?.at(-1);
    return row ? `v${row.revision} · ${states[row.state]} · ${row.change_summary} · ${row.revision_sha256}` : "無版本";
  };
  const canPropose = (view: PolicyBoard) => {
    const rows = versions(view);
    return !!actorId && !!rows && rows.at(-1)?.state !== "submitted" && view.allowed_actions.includes("propose_compliance_policy");
  };
  const canDecide = (view: PolicyBoard) => {
    const row = versions(view)?.at(-1);
    return !!actorId && row?.state === "submitted" && row.created_by !== actorId && view.allowed_actions.includes("decide_compliance_policy");
  };
  const selector = { service_scope: line.service_scope, document: line.document };
  const draft = { policy: selector, actorId, row: latest };
  const sameVersion = (view: PolicyBoard) => {
    const row = versions(view)?.at(-1);
    return row?.revision === latest?.revision && row?.revision_sha256 === latest?.revision_sha256;
  };
  return <details>
    <summary style={{ overflowWrap: "anywhere" }}>
      {documents[line.document]} · 公司核定 {line.company_status}
      <br /><span><strong>現行合成適用版</strong> · {current ? <VersionSummary row={current} /> : "尚無核准版本"}</span>
      <br /><span><strong>最新改版</strong> · {revision ? <VersionSummary row={revision} /> : latest ? "無進行中改版" : "待提出版本"}</span>
    </summary>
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
    {canPropose(board) &&
      <ActionForm commands={commands} draft={draft} label="建立制度版本並送審" complete="已送交法遵主管。"
        operation="propose_compliance_policy"
        subject={subject} describe={describe} path="/policies/versions"
        reapply={{ fields: ["summary", "applicability", "impact", "filing_note"], allowed: next =>
          canPropose(next) && sameVersion(next) }}
        prepare={async data => {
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
          return { body, verifyResult: (next, actor) => {
            const row = versions(next)?.at(-1);
            return !!row && row.document === line.document && row.service_scope === line.service_scope
              && row.state === "submitted" && (!actor || actor === actorId)
              && row.revision === line.versions.length + 1 && row.created_by === actorId
              && row.change_summary === body.change_summary && row.applicability === body.applicability
              && row.system_impact === body.system_impact && row.filing_note === body.filing_note
              && sameEvidence(row.document_evidence, document) && sameEvidence(row.training_evidence, training)
              && (filing ? !!row.filing_receipt && sameEvidence(row.filing_receipt, filing) : row.filing_receipt === null);
          } };
      }}>
        <Notes name="summary" label="修訂內容" initial={latest?.change_summary} />
        <Notes name="applicability" label="適用判斷" initial={latest?.applicability} />
        <Notes name="impact" label="制度／契約／系統影響" initial={latest?.system_impact} />
        <Notes name="document" label="合成文件版本證據" />
        <Notes name="training" label="合成訓練證據" />
        <Notes name="filing_note" label="送件狀態與依據" initial={latest?.filing_note} maxLength={1000} />
        <Notes name="filing" label="合成送件回執（選填）" required={false} />
      </ActionForm>}
    {latest && canDecide(board) &&
      <ActionForm commands={commands} draft={draft} label="提交制度覆核" complete="已保存合成覆核。"
        operation="decide_compliance_policy"
        subject={subject} describe={describe} path="/policies/decisions"
        reapply={{ fields: ["reason"], allowed: next => canDecide(next) && sameVersion(next) }}
        prepare={async data => {
          const evidence = await api.evidence(`${documents[line.document]}覆核`, value(data, "evidence"));
          const body = { ...selector, ...target(latest), decision: value(data, "decision"),
            reason: value(data, "reason"), evidence_asset_id: evidence.asset_id };
          return { body, verifyResult: (next, actor) => {
            const row = versions(next)?.at(-1);
            const record = row?.decision;
            return !!row && row.document === line.document && row.service_scope === line.service_scope
              && row.state === (body.decision === "approve" ? "approved" : "returned")
              && row.created_by === latest.created_by && (!actor || actor === actorId)
              && row.revision === latest.revision && row.revision_sha256 === latest.revision_sha256
              && !!record && record.actor_id === actorId && record.decision === body.decision
              && record.reason === body.reason && sameEvidence(record.evidence, evidence);
          } };
      }}>
        <Choices name="decision" label="覆核結果" options={{ return: "退回補正", approve: "合成核准" }} />
        <Notes name="reason" label="決定依據或補正要求" />
        <Notes name="evidence" label="合成覆核證據" />
      </ActionForm>}
  </details>;
}

export function Policies({ api, actorId }: { api: ComplianceApi; actorId?: string }) {
  const { commands, current: board, panel, reload } = useCommands<PolicyBoard>(api, "/policies");
  return <section className="panel">
    <h3>制度版本與公司核定</h3>
    <p>合成核准僅供演練。正式對客顯示與服務啟用須分別核對公司核定結果。</p>
    <button type="button" onClick={() => { if (leaveEditors(commands.slot, "制度改版表單")) reload(); }}>重新載入</button>
    {panel}
    {board && board.service_gates.items.map(gate => <section key={`${gate.service_scope}:${board.version}`}>
        <h4>{services[gate.service_scope]}</h4>
        <p>公司核定 {gate.company_status === "approved" ? "已核定" : "TBD"} · 對客顯示 {gate.customer_display_allowed ? "已允許" : "關閉"} · 服務啟用 {gate.service_activation_allowed ? "已允許" : "關閉"}</p>
        {board.lines.filter((line) => line.service_scope === gate.service_scope).map((line) =>
          <DocumentLine key={line.document} commands={commands} board={board} line={line} actorId={actorId} />)}
      </section>)}
  </section>;
}
