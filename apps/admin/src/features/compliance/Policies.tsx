import {
  areas, changeSources, ComplianceApi, documents, services, states, target, type Evidence, type PolicyBoard, type PolicyLine, type PolicyVersion,
} from "./api";
import {
  ActionForm, Asset, Choices, DecisionRecord, Incomplete, Notes, Text, When, leaveEditors, moment, sameEvidence, together, useCommands, value, type Commands,
} from "./forms";

const roleNames: Record<string, string> = {
  compliance_supervisor: "法遵主管", compliance_reviewer: "法遵審查員", contract_supervisor: "契約主管",
};

const missing: Record<string, string> = {
  change_source: "變更來源",
  transition: "舊契約與在途案件的過渡規則", training_evidence: "必要訓練證據", filing_receipt: "申報回執", effective_from: "核定生效日尚未到",
};
const owed = (code: string) => missing[code]
  ?? `${areas[code.replace("impact:", "") as keyof typeof areas] ?? code}影響尚未判斷`;
const matches = (saved: Evidence | null, sent: Evidence | null) => sent ? !!saved && sameEvidence(saved, sent) : saved === null;
const missingSource = (row: PolicyVersion) => !row.change_source || !Object.hasOwn(changeSources, row.change_source.type)
  || typeof row.change_source.ref !== "string" || !row.change_source.ref.trim();

// Older boards may have no open items even when a submitted or pending assessment is incomplete.
function assessmentIssue(row: PolicyVersion, versions: PolicyVersion[]) {
  if (missingSource(row)) return "缺少變更來源";
  if (row.applies === false) return;
  if (Object.keys(areas).some(area => !row.impacts?.some(item => item.area === area))) return "六類影響尚未逐項確認";
  if (!row.transition && versions.some(item => item.revision < row.revision && item.effective_at)) return "缺少過渡安排";
}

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
  const issue = latest && assessmentIssue(latest, line.versions);
  const revision = latest && ["submitted", "returned", "pending_effective", "not_applicable"].includes(latest.state) ? latest : undefined;
  const owing = (view: PolicyBoard) => (view.open_items ?? []).filter(item =>
    item.service_scope === line.service_scope && item.document === line.document);
  const open = owing(board);
  const subject = `${services[line.service_scope]}／${documents[line.document]}`;
  const versions = (view: PolicyBoard) => view.lines.find(item =>
    item.service_scope === line.service_scope && item.document === line.document)?.versions;
  const describe = (view: PolicyBoard) => {
    const row = versions(view)?.at(-1);
    return row ? `v${row.revision} · ${states[row.state]} · ${row.change_summary} · ${row.revision_sha256}` : "無版本";
  };
  const canPropose = (view: PolicyBoard) => {
    const rows = versions(view);
    return !!actorId && !!rows && rows.at(-1)?.state !== "submitted" && prepares(view, "propose_compliance_policy");
  };
  // Historical boards can omit the document grants. Never infer them from a board-wide action.
  const prepares = (view: PolicyBoard, action: string) => view.allowed_actions.includes(action)
    && view.owned_documents?.includes(line.document) === true;
  const pending = (view: PolicyBoard) => {
    const rows = versions(view);
    const row = rows?.at(-1);
    return actorId && rows && row?.state === "pending_effective" && !assessmentIssue(row, rows) ? row : undefined;
  };
  const canSupplement = (view: PolicyBoard) => !!pending(view) && prepares(view, "supplement_compliance_policy")
    && owing(view).some(item => ["training_evidence", "filing_receipt"].includes(item.code));
  const canActivate = (view: PolicyBoard) => {
    const row = pending(view);
    return !!row && view.allowed_actions.includes("activate_compliance_policy") && !!view.open_items && !owing(view).length
      && ![row.created_by, ...(row.supplements ?? []).map(item => item.actor_id)].some(id => id === actorId);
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
    {latest?.state === "pending_effective" && <p role="status">v{latest.revision} 已核定但尚未生效。{
      current ? "現行版本繼續適用。" : "目前沒有適用版本。"}</p>}
    {latest && issue && ["submitted", "pending_effective"].includes(latest.state) &&
      <p role="alert">{issue}，請{latest.state === "submitted" ? "退回補正" : "另立新版"}後重新送審。</p>}
    {open.length > 0 && <section aria-label="前置未完成"><h5>前置未完成</h5><ul>{open.map(item => <li key={item.code}>
      v{item.revision} 缺 {owed(item.code)} · 責任 {roleNames[item.responsible_role] ?? item.responsible_role}</li>)}</ul></section>}
    {line.versions.slice().reverse().map((row) => <details key={row.revision} open={row === latest || undefined}>
      <summary>v{row.revision} · {states[row.state]} · 提案人 {row.created_by}</summary>
      <p>{row.created_at}{row.effective_at && ` · 合成生效 ${row.effective_at}`}</p>
      <p>版次 SHA-256 <code>{row.revision_sha256}</code></p>
      <dl><dt>修訂內容</dt><dd>{row.change_summary}</dd><dt>適用判斷</dt><dd>{row.applicability}</dd>
        {row.change_source && <><dt>變更來源</dt><dd>{changeSources[row.change_source.type]} · {row.change_source.ref}</dd></>}
        {row.applies !== undefined && <><dt>適用結論</dt><dd>{row.applies ? "適用" : "不適用"}</dd></>}
        <dt>制度／契約／系統影響</dt><dd>{row.system_impact}</dd>
        {row.impacts && <><dt>逐項影響</dt><dd><ul>{row.impacts.map(item => <li key={item.area}>
          {areas[item.area]} · {item.affected ? "受影響" : "不受影響"} · {item.reference} · {item.detail}</li>)}</ul></dd></>}
        {row.transition && <><dt>過渡安排</dt><dd>舊契約：{row.transition.existing_contracts}<br />在途案件：{row.transition.in_flight_cases}</dd></>}
        {row.effective_from && <><dt>擬核定生效時間</dt><dd>{row.effective_from}</dd></>}
        <dt>版本證據</dt><dd><Asset evidence={row.document_evidence} /></dd>
        <dt>訓練證據</dt><dd>{row.training_evidence ? <Asset evidence={row.training_evidence} /> : "送審時未附"}</dd>
        <dt>送件判斷及回執</dt><dd>{row.filing_note}{row.filing_receipt && <><br /><Asset evidence={row.filing_receipt} /></>}</dd>
      </dl>
      {row.decision && <DecisionRecord decision={row.decision} />}
      {row.supplements?.map((item, index) => <p key={index}>補件 {item.at} · {item.actor_id} · {item.note}
        {item.training_evidence && <> · 訓練 <Asset evidence={item.training_evidence} /></>}
        {item.filing_receipt && <> · 回執 <Asset evidence={item.filing_receipt} /></>}</p>)}
      {row.activation && <p>生效查核 {row.activation.at} · {row.activation.actor_id} · {row.activation.reason}
        {" · "}<Asset evidence={row.activation.evidence} /></p>}
    </details>)}
    {canPropose(board) &&
      <ActionForm commands={commands} draft={draft} label="建立制度版本並送審" complete="已送交法遵主管。"
        operation="propose_compliance_policy"
        subject={subject} describe={describe} path="/policies/versions"
        reapply={{ fields: ["summary", "applicability", "impact", "filing_note", "source_ref", "existing_contracts", "in_flight_cases",
          ...Object.keys(areas).flatMap(area => [`${area}_reference`, `${area}_detail`])], allowed: next =>
          canPropose(next) && sameVersion(next) }}
        prepare={async data => {
          const filename = documents[line.document];
          const answers = assessment(data);
          const filingContent = value(data, "filing");
          const trainingContent = value(data, "training");
          const [document, training, filing] = await Promise.all([
            api.evidence(`${filename}修訂`, value(data, "document")),
            trainingContent ? api.evidence(`${filename}訓練`, trainingContent) : Promise.resolve(null),
            filingContent ? api.evidence(`${filename}送件回執`, filingContent) : Promise.resolve(null),
          ]);
          const body = { ...selector, change_summary: value(data, "summary"), applicability: value(data, "applicability"),
            system_impact: value(data, "impact"), filing_note: value(data, "filing_note"), document_asset_id: document.asset_id,
            training_asset_id: training?.asset_id ?? null, filing_receipt_asset_id: filing?.asset_id ?? null, ...answers };
          return { body, verifyResult: (next, actor) => {
            const row = versions(next)?.at(-1);
            return !!row && row.document === line.document && row.service_scope === line.service_scope
              && row.state === "submitted" && (!actor || actor === actorId)
              && row.revision === line.versions.length + 1 && row.created_by === actorId
              && row.change_summary === body.change_summary && row.applicability === body.applicability
              && row.system_impact === body.system_impact && row.filing_note === body.filing_note
              && sameEvidence(row.document_evidence, document) && matches(row.training_evidence, training)
              && matches(row.filing_receipt, filing) && row.applies === body.applies && row.effective_from === body.effective_from
              && row.change_source?.type === body.change_source?.type && row.change_source?.ref === body.change_source?.ref
              && row.impacts?.length === body.impacts?.length && (body.impacts ?? []).every((item, index) => {
                const saved = row.impacts?.[index];
                return saved?.area === item.area && saved.affected === item.affected && saved.reference === item.reference
                  && saved.detail === item.detail;
              })
              && row.transition?.existing_contracts === body.transition?.existing_contracts
              && row.transition?.in_flight_cases === body.transition?.in_flight_cases;
          } };
      }}>
        <Notes name="summary" label="修訂內容" initial={latest?.change_summary} />
        <Notes name="applicability" label="適用判斷" initial={latest?.applicability} />
        <Notes name="impact" label="制度／契約／系統影響" initial={latest?.system_impact} />
        <Assessment latest={latest} revising={line.versions.some(row => row.effective_at)} />
        <Notes name="document" label="合成文件版本證據" />
        <Notes name="training" label="合成訓練證據（未完成可先留空，核定後仍不生效）" required={false} />
        <Notes name="filing_note" label="送件狀態與依據" initial={latest?.filing_note} maxLength={1000} />
        <Notes name="filing" label="合成送件回執（選填）" required={false} />
      </ActionForm>}
    {latest && canDecide(board) &&
      <ActionForm commands={commands} draft={draft} label="提交制度覆核"
        complete={saved => versions(saved)?.at(-1)?.state === "pending_effective" ? "已核定，前置未齊，尚未生效。" : "已保存合成覆核。"}
        operation="decide_compliance_policy"
        subject={subject} describe={describe} path="/policies/decisions"
        reapply={{ fields: ["reason"], allowed: next => canDecide(next) && sameVersion(next) }}
        prepare={async data => {
          const decision = value(data, "decision");
          if (issue && decision !== "return") throw new Incomplete(`${issue}，請退回補正`);
          const evidence = await api.evidence(`${documents[line.document]}覆核`, value(data, "evidence"));
          const body = { ...selector, ...target(latest), decision,
            reason: value(data, "reason"), evidence_asset_id: evidence.asset_id };
          return { body, verifyResult: (next, actor) => {
            const row = versions(next)?.at(-1);
            const record = row?.decision;
            return !!row && row.document === line.document && row.service_scope === line.service_scope
              && (body.decision === "return" ? row.state === "returned" : row.applies === false ? row.state === "not_applicable"
                : ["approved", "pending_effective"].includes(row.state))
              && row.created_by === latest.created_by && (!actor || actor === actorId)
              && row.revision === latest.revision && row.revision_sha256 === latest.revision_sha256
              && !!record && record.actor_id === actorId && record.decision === body.decision
              && record.reason === body.reason && sameEvidence(record.evidence, evidence);
          } };
      }}>
        <Choices name="decision" label="覆核結果" options={issue
          ? { return: "退回補正" } : { return: "退回補正", approve: "合成核准" }} />
        <Notes name="reason" label="決定依據或補正要求" />
        <Notes name="evidence" label="合成覆核證據" />
      </ActionForm>}
    {latest && canSupplement(board) &&
      <ActionForm commands={commands} draft={draft} label="補生效前置" complete="已補件。須由未參與準備者查核後才生效。"
        operation="supplement_compliance_policy" subject={subject} describe={describe} path="/policies/supplements"
        reapply={{ fields: ["note"], allowed: next => canSupplement(next) && sameVersion(next) }}
        prepare={async data => {
          const [training, filing] = await Promise.all((["training", "filing"] as const).map(name => {
            const text = value(data, name);
            return text ? api.evidence(`${documents[line.document]}${name === "training" ? "訓練" : "送件回執"}補件`, text) : null;
          }));
          const body = { ...selector, ...target(latest), note: value(data, "note"),
            training_asset_id: training?.asset_id ?? null, filing_receipt_asset_id: filing?.asset_id ?? null };
          return { body, verifyResult: (next, actor) => {
            const row = versions(next)?.at(-1);
            const record = row?.supplements?.at(-1);
            return !!row && row.state === "pending_effective" && row.revision_sha256 === latest.revision_sha256 && !!record
              && row.supplements?.length === (latest.supplements?.length ?? 0) + 1 && record.note === body.note
              && (!actor || record.actor_id === actor) && matches(record.training_evidence, training ?? null)
              && matches(record.filing_receipt, filing ?? null);
          } };
      }}>
        {open.some(item => item.code === "training_evidence") && <Notes name="training" label="合成訓練證據" required={false} />}
        {open.some(item => item.code === "filing_receipt") && <Notes name="filing" label="合成送件回執" required={false} />}
        <Notes name="note" label="補件說明" maxLength={1000} />
      </ActionForm>}
    {latest && canActivate(board) &&
      <ActionForm commands={commands} draft={draft} label="查核前置並標為合成生效" complete="已標為合成生效。舊案仍依原版本。"
        operation="activate_compliance_policy" subject={subject} describe={describe} path="/policies/activations"
        reapply={{ fields: ["reason"], allowed: next => canActivate(next) && sameVersion(next) }}
        prepare={async data => {
          const evidence = await api.evidence(`${documents[line.document]}生效查核`, value(data, "evidence"));
          const body = { ...selector, ...target(latest), reason: value(data, "reason"), evidence_asset_id: evidence.asset_id };
          return { body, verifyResult: (next, actor) => {
            const row = versions(next)?.at(-1);
            return !!row?.activation && row.state === "approved" && row.revision_sha256 === latest.revision_sha256
              && row.activation.reason === body.reason && (!actor || row.activation.actor_id === actor)
              && sameEvidence(row.activation.evidence, evidence);
          } };
      }}>
        <Notes name="reason" label="前置與回執查核結論" />
        <Notes name="evidence" label="合成查核證據" />
      </ActionForm>}
  </details>;
}

function Assessment({ latest, revising }: { latest?: PolicyVersion; revising: boolean }) {
  const impact = (area: string) => latest?.impacts?.find(item => item.area === area);
  return <>
    <Choices name="source_type" label="變更來源（必填）" options={{ "": "未指定來源", ...changeSources }} initial={latest?.change_source?.type} />
    <Text name="source_ref" label="來源文件或決策識別碼（必填）" initial={latest?.change_source?.ref} required={false} />
    <Choices name="applies" label="適用結論（理由填於適用判斷）" options={{ yes: "適用", no: "不適用，留存理由" }}
      initial={latest?.applies === false ? "no" : "yes"} />
    <fieldset><legend>影響清單（適用時須逐項判斷）</legend>
      {Object.entries(areas).map(([area, name]) => {
        const saved = impact(area);
        return <div key={area}>
          <Choices name={`${area}_affected`} label={`${name}影響`} options={{ "": "尚未判斷", yes: "受影響", no: "不受影響" }}
            initial={saved && (saved.affected ? "yes" : "no")} />
          <Text name={`${area}_reference`} label={`${name}文件或流程`} initial={saved?.reference} required={false} maxLength={200} />
          <Text name={`${area}_detail`} label={`${name}說明`} initial={saved?.detail} required={false} maxLength={1000} />
        </div>;
      })}
    </fieldset>
    {revising && <p>此文件已有生效版本，須說明舊契約與在途案件如何過渡，否則無法核定。</p>}
    <Notes name="existing_contracts" label="舊契約適用版本" initial={latest?.transition?.existing_contracts} maxLength={1000} required={false} />
    <Notes name="in_flight_cases" label="在途案件適用版本" initial={latest?.transition?.in_flight_cases} maxLength={1000} required={false} />
    <When name="effective_from" label="擬核定生效時間（選填）" initial={latest?.effective_from} />
  </>;
}

function assessment(data: FormData) {
  const type = value(data, "source_type") as keyof typeof changeSources | "";
  const source_ref = value(data, "source_ref");
  if (!together("變更來源與來源識別碼須一併填寫", type, source_ref) || !type) {
    throw new Incomplete("請先指定變更來源與來源識別碼");
  }
  const applies = value(data, "applies") !== "no";
  if (!value(data, "applicability")) throw new Incomplete("請填寫適用判斷與理由");
  const impacts = (Object.keys(areas) as Array<keyof typeof areas>).flatMap(area => {
    const affected = value(data, `${area}_affected`);
    const reference = value(data, `${area}_reference`), detail = value(data, `${area}_detail`);
    return together(`${areas[area]}影響的判斷、文件與說明須一併填寫`, affected, reference, detail) ? [{ area, affected: affected === "yes", reference, detail }] : [];
  });
  const existing_contracts = value(data, "existing_contracts"), in_flight_cases = value(data, "in_flight_cases");
  const effective_from = moment(data, "effective_from");
  const transition = together("舊契約與在途案件的適用版本須一併填寫", existing_contracts, in_flight_cases)
    ? { existing_contracts, in_flight_cases } : undefined;
  if (applies && impacts.length !== Object.keys(areas).length) throw new Incomplete("請逐項確認六類影響");
  return {
    change_source: { type, ref: source_ref }, applies, impacts: impacts.length ? impacts : undefined,
    effective_from, transition,
  };
}

export function Policies({ api, actorId }: { api: ComplianceApi; actorId?: string }) {
  const { commands, current: board, panel, reload } = useCommands<PolicyBoard>(api, "/policies");
  return <section className="panel">
    <h3>制度版本與公司核定</h3>
    <p>合成核准僅供演練。正式對客顯示與服務啟用須分別核對公司核定結果。</p>
    <button type="button" onClick={() => { if (leaveEditors([commands.slot], "制度改版表單")) reload(); }}>重新載入</button>
    {panel}
    {board && !board.owned_documents && board.allowed_actions.some(action =>
      action === "propose_compliance_policy" || action === "supplement_compliance_policy") &&
      <p role="alert">缺少負責文件範圍，暫停送審與補件。請重新載入。</p>}
    {board && !board.open_items && board.allowed_actions.includes("activate_compliance_policy") &&
      <p role="alert">缺少生效前置清單，暫停生效查核。請重新載入。</p>}
    {board && board.service_gates.items.map(gate => <section key={`${gate.service_scope}:${board.version}`}>
        <h4>{services[gate.service_scope]}</h4>
        <p>公司核定 {gate.company_status === "approved" ? "已核定" : "TBD"} · 對客顯示 {gate.customer_display_allowed ? "已允許" : "關閉"} · 服務啟用 {gate.service_activation_allowed ? "已允許" : "關閉"}</p>
        {board.lines.filter((line) => line.service_scope === gate.service_scope).map((line) =>
          <DocumentLine key={line.document} commands={commands} board={board} line={line} actorId={actorId} />)}
      </section>)}
  </section>;
}
