import { useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { idempotencyKey, navigate } from "../../shell/runtime";
import { confirmImpact, StatePanel } from "../../shell/states";
import type { Issue, IssueCategory, IssueInput, IssueOwner, ResearchApi, Revision, Snapshot, StepBody, StepName, Workspace } from "./api";
import { useCommand } from "./command";
import { Difference } from "./Difference";
import {
  attachmentRoles, denialLabels, issueCategories, issueOwners, issueSides, issueStates, reviewLabels, stages, time,
} from "./view";

type Panel = { api: ResearchApi; snapshot: Snapshot; onChanged: (text: string) => void };
const may = (workspace: Workspace, action: NonNullable<Workspace["allowed_actions"]>[number]) =>
  (!workspace.report || workspace.selected_version_id === workspace.report.current_version_id)
  && (workspace.allowed_actions?.includes(action) ?? false);

/** Object, state, owner, next step, deadline and data time, in the order of the design. */
export function WorkSummary({ workspace, selected }: { workspace: Workspace; selected?: Revision }) {
  if (!workspace.stage) return null;
  const stage = stages[workspace.stage];
  const current = workspace.versions.find((row) => row.id === workspace.report?.current_version_id);
  const rows: Array<[string, ReactNode]> = [
    ["物件", `${workspace.report?.title ?? "研究原稿"}${current ? ` v${current.version_number}` : ""}`],
    ["狀態", <strong key="state">{stage.label}</strong>],
    ["負責人", workspace.stage === "closed" ? "無" : stage.owner],
    ["下一步", stage.next],
    ["期限", workspace.due_at ? time(workspace.due_at) : "尚未核定"],
    ["資料時點", workspace.decision ? time(workspace.decision.data_at) : workspace.adoption ? time(workspace.adoption.available_at) : "見來源"],
  ];
  return <>
    <dl className="research-brief">{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    {selected && current && selected.id !== current.id &&
      <p role="status">目前檢視歷史版本 v{selected.version_number}，只能閱讀。現行版本為 v{current.version_number}。</p>}
  </>;
}

/** Why the page stops, before anything else on it. */
export function StopPanels({ api, snapshot, onChanged }: Panel) {
  const { value } = snapshot;
  return <>
    {value.closure && <Closure workspace={value} />}
    {value.continued_from && <p role="status">本案接續來源的前一版。
      <a href={`#/reviews/${value.continued_from.review_case_id}`}>開啟前一版研究案</a>，舊結論可供參考，不能沿用確認。</p>}
    <Eligibility api={api} snapshot={snapshot} onChanged={onChanged} />
    {value.source_changes && <SourceChanges api={api} snapshot={snapshot} onChanged={onChanged} />}
    {value.takeover?.required && value.selected_version_id && value.selected_version_id === value.report?.current_version_id && <Takeover key={value.selected_version_id} api={api} snapshot={snapshot} onChanged={onChanged} />}
  </>;
}

function Closure({ workspace }: { workspace: Workspace }) {
  const closure = workspace.closure!;
  const stopped = closure.stopped_version_ids.length;
  return <section aria-label="研究終態">
    <StatePanel kind="terminal" status={closure.status === "not_adopted" ? "不採用" : "已終止"} effective={time(closure.effective_at)}
      impact={stopped ? `停止 ${stopped} 個未簽署版本，沒有發布` : "沒有發布"} />
    <p>理由：{closure.reason ?? "未提供"}</p>
    {closure.decision_state === "awaiting_supervisor" && <p role="status">
      研究已停止，不會再簽署或發布。關聯決策待研究主管結案。<a href={`#/research/candidates/decision-inbox?case=${closure.decision_case_id}`}>開啟原決策</a>
    </p>}
    {closure.decision_state === "stopped" && <p>關聯決策已同步停止。</p>}
  </section>;
}

function Eligibility({ api, snapshot, onChanged }: Panel) {
  const { value } = snapshot;
  const state = value.eligibility;
  const [to, setTo] = useState("");
  const command = useCommand((body: string, key: string) => api.reassign(value.case_version!, body, key), onChanged);
  if (!state || value.closure) return null;
  const blocked = state.assignee_state === "blocked";
  const reassign = may(value, "reassign") && state.assignee_state !== "clear";
  if (!blocked && !state.own_denial && !state.awaiting_qualified_analyst && !reassign) return null;
  return <section className="panel error" role="alert">
    <h3>資格或利益衝突阻擋</h3>
    {state.own_denial && <p>{denialLabels[state.own_denial] ?? "您目前不適任本案。"}
      {" "}<a href="#/admin/access">前往人員資格與利益衝突揭露</a>，或由研究主管改派。</p>}
    {!state.own_denial && blocked && <p>承辦分析師目前不適任本案，須由研究主管改派。已完成的來源與版本會保留在同一案。</p>}
    {state.awaiting_qualified_analyst && <p><strong>待合格人員。</strong>目前沒有可接手的分析師，本案不會簽署或交付。</p>}
    {reassign && state.available_analysts.length > 0 && <form onSubmit={(event) => {
      event.preventDefault();
      if (to) void command.send(to, idempotencyKey("assign_review_case"), "已改派。接手分析師須重新確認目前版本。");
    }}>
      <fieldset className="research-form" disabled={command.busy || !!command.retry}>
        <legend>改派合格分析師</legend>
        <label>接手分析師<select required value={to} onChange={(event) => setTo(event.target.value)}>
          <option value="">請選擇</option>
          {state.available_analysts.filter((row) => row.actor_id !== value.assignee_id)
            .map((row) => <option key={row.actor_id} value={row.actor_id}>{row.label}</option>)}
        </select></label>
        <button type="submit" disabled={!to}>確認改派</button>
      </fieldset>
    </form>}
    <CommandState command={command} working="正在改派…" retry="重試同一筆改派" />
  </section>;
}

const changedFields: Record<string, string> = {
  version: "來源版次", content: "本文摘要", data_at: "資料時點", created_at: "建立時間", license: "授權範圍",
  event_sha256: "事件摘要", decision_type: "方向", rationale: "決策理由", decided_at: "決策時間",
};

function SourceChanges({ api, snapshot, onChanged }: Panel) {
  const { value, etag } = snapshot;
  const changes = value.source_changes!;
  const command = useCommand((_: null, key: string) => api.continueOnSource(etag, key)
    .then((next) => navigate(`/reviews/${next.review_case_id}`)), onChanged);
  return <section className="panel error" role="alert">
    <h3>審查依據已改變</h3>
    <p>{changes.kind === "candidate" ? "來源已有新版。本案停止編修、覆核與簽署，既有版本完整保留。"
      : "決策來源已採用新版。舊版的確認不能沿用，請依新版建立研究版本並重新覆核。"}</p>
    {changes.fields.length > 0 && <table className="data">
      <caption>變動內容</caption>
      <thead><tr><th scope="col">項目</th><th scope="col">審查時</th><th scope="col">目前</th></tr></thead>
      <tbody>{changes.fields.map((row) => <tr key={row.field}>
        <th scope="row">{changedFields[row.field] ?? row.field}</th>
        {[row.before, row.after].map((text, index) => <td key={index}>
          {text && row.field.endsWith("_at") ? time(text) : text ?? "無"}</td>)}
      </tr>)}</tbody>
    </table>}
    {changes.comparison && <details><summary>比較新舊原稿（{changes.comparison.change_count} 列有變更）</summary>
      <Difference comparison={changes.comparison} /></details>}
    {may(value, "continue_on_source") && <button type="button" disabled={command.busy || !!command.retry}
      onClick={() => void command.send(null, idempotencyKey("research-continue"), "已接續新版來源。")}>以新版來源接續研究</button>}
    {changes.kind === "candidate" && !changes.ready && <p>新版來源尚未完成驗證，或已由其他分析師承辦。</p>}
    <CommandState command={command} working="正在開啟新版研究案…" retry="重試同一筆接續" />
  </section>;
}

function Takeover({ api, snapshot, onChanged }: Panel) {
  const { value, etag } = snapshot;
  const current = value.report?.current_version_id ?? "";
  const command = useStep(api, etag, onChanged);
  return <section className="panel">
    <h3>接手確認</h3>
    <p>本案由其他分析師改派而來。既有版本與覆核可供參考，您須對目前版本重新確認後才能繼續。</p>
    {may(value, "confirm_takeover") ? <form onSubmit={(event) => {
      event.preventDefault();
      const note = String(new FormData(event.currentTarget).get("takeover_note") ?? "").trim();
      void command.send(["takeover-confirmation", { report_version_id: current, note }], idempotencyKey("research-takeover"), "已確認接手目前版本。");
    }}>
      <fieldset className="research-form" disabled={command.busy || !!command.retry}>
        <legend>我已重新核對來源、數字、風險與結論</legend>
        <label>專業判斷<textarea name="takeover_note" required maxLength={200} rows={2} /></label>
        <button type="submit">確認目前版本</button>
      </fieldset>
    </form> : <p role="status">待接手分析師確認。</p>}
    <CommandState command={command} working="正在記錄接手確認…" retry="重試同一筆確認" />
  </section>;
}

/** Every round of every issue. A resolved one stays readable. */
export function IssueList({ api, snapshot, onChanged }: Panel) {
  const { value, etag } = snapshot;
  const open = value.open_issues ?? [], done = value.resolved_issues ?? [];
  const answer = useStep(api, etag, onChanged);
  const [text, setText] = useState<Record<string, string>>({});
  const waiting = open.filter((row) => row.state === "open");
  if (!open.length && !done.length) return null;
  const complete = waiting.every((row) => text[row.id]?.trim());
  return <section className="panel" aria-labelledby="research-issues">
    <h3 id="research-issues">退修問題（未解決 {open.length}，已解決 {done.length}）</h3>
    {open.length > 0 && <ol className="research-issues">{open.map((row) => <li key={row.id}>
      <IssueText issue={row} />
      {value.report && value.selected_version_id === value.report.current_version_id && value.allowed_upload &&
        row.raised_as === "analyst" && row.state === "answered" && may(value, "resolve_issues") &&
        <fieldset disabled={answer.busy || !!answer.retry}>
          <legend>核對本題補件</legend>
          <label>確認依據或再次退回原因
            <textarea rows={2} maxLength={200} value={text[row.id] ?? ""}
              onChange={(event) => setText((now) => ({ ...now, [row.id]: event.target.value }))} /></label>
          <button type="button" disabled={!text[row.id]?.trim()}
            onClick={() => void answer.send(["issue-resolutions", { issue_ids: [row.id], note: text[row.id]!.trim() }],
              idempotencyKey("research-resolve"), "已確認本題解決。")}>確認本題已解決</button>
          {may(value, "return_to_source") && <button type="button" disabled={!text[row.id]?.trim()}
            onClick={() => void answer.send(["return-to-source", { issues: [{ issue_id: row.id, category: row.category,
              responsible_role: row.responsible_role, description: text[row.id]!.trim() }] }],
              idempotencyKey("research-return"), "已退回同一問題，待補件後再核對。")}>退回同一問題</button>}
        </fieldset>}
      {may(value, "respond_issues") && row.state === "open" && <label>回覆與變更位置
        <textarea rows={2} maxLength={200} value={text[row.id] ?? ""} disabled={answer.busy || !!answer.retry}
          onChange={(event) => setText((now) => ({ ...now, [row.id]: event.target.value }))} /></label>}
    </li>)}</ol>}
    {may(value, "respond_issues") && <p>
      <button type="button" disabled={!complete || answer.busy || !!answer.retry} aria-describedby="research-answer-rule"
        onClick={() => void answer.send(["issue-responses", {
          responses: waiting.map((row) => ({ issue_id: row.id, response: text[row.id]!.trim() })) }],
        idempotencyKey("research-answer"), "已送回原覆核點。")}>送回覆核</button>
      <span id="research-answer-rule"> 所有待回覆問題都填寫後才能送回。回覆不會自動解除問題。</span>
    </p>}
    <CommandState command={answer} working="正在送出…" retry="重試同一筆操作" />
    {done.length > 0 && <details><summary>已解決的問題（{done.length}）</summary>
      <ol className="research-issues">{done.map((row) => <li key={row.id}><IssueText issue={row} /></li>)}</ol></details>}
  </section>;
}

const roundLabels = { raised: "提出", answered: "回覆", returned: "再次退回", resolved: "確認解決" };

function IssueText({ issue }: { issue: Issue }) {
  return <>
    <p><strong>{issueCategories[issue.category]}：{issue.description}</strong><br />
      {issueSides[issue.raised_as]}提出 · {issue.version_number ? `v${issue.version_number}` : "原稿"} · 負責 {issueOwners[issue.responsible_role]}
      {" · "}{issueStates[issue.state]}</p>
    {issue.rounds.length > 1 && <ul>{issue.rounds.map((round, index) => <li key={index}>
      {time(round.at)} · {roundLabels[round.kind]}{round.version_number ? `（v${round.version_number}）` : ""}：{round.text}</li>)}</ul>}
  </>;
}

/** Issues to return. The first may be left to the overall reason. */
export function IssueFields({ rows, setRows, open = [], optional = false }: {
  rows: IssueInput[]; setRows: (rows: IssueInput[]) => void; open?: Issue[]; optional?: boolean;
}) {
  const edit = (index: number, change: Partial<IssueInput>) =>
    setRows(rows.map((row, position) => position === index ? { ...row, ...change } : row));
  return <fieldset className="research-form">
    <legend>具體問題與負責對象</legend>
    {rows.map((row, index) => <div className="research-form-row" key={index}>
      {open.length > 0 && <label>對應問題<select value={row.issue_id ?? ""} onChange={(event) => {
        const found = open.find((item) => item.id === event.target.value);
        const { issue_id: _, ...rest } = row;
        setRows(rows.map((item, position) => position !== index ? item : found
          ? { ...rest, issue_id: found.id, category: found.category, responsible_role: found.responsible_role } : rest));
      }}>
        <option value="">新問題</option>
        {open.map((item) => <option key={item.id} value={item.id}>再次退回：{item.description}</option>)}
      </select></label>}
      <label>類別<select value={row.category} disabled={!!row.issue_id}
        onChange={(event) => edit(index, { category: event.target.value as IssueCategory })}>
        {Object.entries(issueCategories).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
      </select></label>
      <label>負責對象<select value={row.responsible_role}
        onChange={(event) => edit(index, { responsible_role: event.target.value as IssueOwner })}>
        {Object.entries(issueOwners).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
      </select></label>
      <label>須補充或修正的內容<input value={row.description} maxLength={200} required={!optional || index > 0}
        placeholder={optional && index === 0 ? "未填時沿用覆核原因" : undefined}
        onChange={(event) => edit(index, { description: event.target.value })} /></label>
      {rows.length > 1 && <button type="button" onClick={() => setRows(rows.filter((_, position) => position !== index))}>移除</button>}
    </div>)}
    {rows.length < 20 && <button type="button" onClick={() => setRows([...rows, newIssue()])}>新增問題</button>}
  </fieldset>;
}

export const newIssue = (): IssueInput => ({ category: "source", description: "", responsible_role: "analyst" });

/** "要求補充／不採用". Neither needs a conversation with an outside tool first. */
export function CaseChoices({ api, snapshot, onChanged }: Panel) {
  const { value, etag } = snapshot;
  const [rows, setRows] = useState<IssueInput[]>([newIssue()]);
  const [reason, setReason] = useState("");
  const returning = useStep(api, etag, onChanged), ending = useStep(api, etag, onChanged);
  const busy = returning.busy || ending.busy || !!returning.retry || !!ending.retry;
  if (!may(value, "return_to_source") && !may(value, "not_adopt")) return null;
  const current = value.versions.find((row) => row.id === value.report?.current_version_id);
  function end(event: FormEvent) {
    event.preventDefault();
    if (!reason.trim() || !confirmImpact({
      subject: `${value.report?.title ?? "研究原稿"}${value.decision ? `與決策 ${value.decision.event_id}` : ""}`,
      version: current ? `v${current.version_number}` : "原稿", amount: "不適用", effective: "送出後立即",
      consequence: "結束研究並停止衍生建議，不能復原。新事實須由來源建立新事件",
    })) return;
    void ending.send(["not-adopt", { reason: reason.trim() }], idempotencyKey("research-not-adopt"), "已記錄不採用，本研究結束。");
  }
  return <details className="panel">
    <summary>要求補充或不採用</summary>
    {may(value, "return_to_source") && <form onSubmit={(event) => {
      event.preventDefault();
      void returning.send(["return-to-source", { issues: rows.map((row) => ({ ...row, description: row.description.trim() })) }],
        idempotencyKey("research-return"), "已退回補充，原稿與檢視紀錄保留。");
    }}>
      <fieldset className="research-form" disabled={busy}>
        <legend>依據不足時退回補充</legend>
        <IssueFields rows={rows} setRows={setRows}
          open={value.open_issues?.filter((issue) => issue.raised_as === "analyst")} />
        <button type="submit" disabled={rows.some((row) => !row.description.trim())}>要求補充</button>
      </fieldset>
    </form>}
    {may(value, "not_adopt") && <form onSubmit={end}>
      <fieldset className="research-form" disabled={busy}>
        <legend>決策失效或不值得再補時不採用</legend>
        <label>不採用理由<textarea required maxLength={200} rows={2} value={reason} onChange={(event) => setReason(event.target.value)} /></label>
        <button type="submit" disabled={!reason.trim()}>不採用並結束研究</button>
      </fieldset>
    </form>}
    <CommandState command={returning} working="正在退回…" retry="重試同一筆退回" />
    <CommandState command={ending} working="正在結束…" retry="重試同一筆不採用" />
  </details>;
}

/** The one step from S06.1 to S07.1. It fixes the content the analyst just reviewed. */
export function ConfirmContent({ api, snapshot, onChanged }: Panel) {
  const { value } = snapshot;
  const { signing } = value;
  const current = value.versions.find((row) => row.id === signing?.report_version_id);
  const [checked, setChecked] = useState(false);
  const command = useCommand((body: Revision, key: string) => api.freeze(body, key)
    .then(() => navigate(`/report-versions/${body.id}/sign`)), onChanged);
  if (!signing || !current || value.closure) return null;
  const missing = value.review_requirement?.missing ?? [];
  if (current.state === "ready_to_sign" && missing.length > 0) return <section className="panel">
    <h3>簽署暫停</h3>
    {signing.blocker && signing.blocker.code !== "research_reviewer_unavailable" && <p role="alert">{signing.blocker.detail}</p>}
    <p role="alert">v{current.version_number} 尚缺{missing.map((kind) => reviewLabels[kind]).join("、")}。
      請由法遵主管核對覆核人資格與利益衝突，處理後重新載入。原覆核紀錄已保留。</p>
    <button type="button" onClick={() => onChanged("")}>重新載入覆核狀態</button>
  </section>;
  const open = <a href={`#/report-versions/${current.id}/sign`}>{
    current.state === "ready_to_sign" ? "前往簽署" : "檢視簽署結果"}</a>;
  if (current.state === "ready_to_sign" && (signing.blocker || value.takeover?.required)) return <section className="panel">
    <h3>簽署</h3>
    <p role="alert">v{current.version_number} 的內容已固定，但目前不可前往簽署：{signing.blocker?.detail ?? "案件已改派，請由接手分析師先重新確認目前版本。"}</p>
  </section>;
  if (["ready_to_sign", "signature_pending", "signed"].includes(current.state)) return <section className="panel">
    <h3>簽署</h3><p>v{current.version_number} 的內容已固定。{open}</p></section>;
  return <section className="panel">
    <h3>確認內容並前往簽署</h3>
    {signing.blocker && <p role="alert">{signing.blocker.detail}</p>}
    {!signing.blocker && missing.length > 0 && <p role="status">尚缺{missing.map((kind) => reviewLabels[kind]).join("、")}。</p>}
    {signing.can_freeze && <>
      <label className="research-check"><input type="checkbox" checked={checked} disabled={command.busy || !!command.retry}
        onChange={(event) => setChecked(event.target.checked)} />
        我已核對依據、適用性與必要覆核，本版支持這次決策</label>
      <button type="button" className="research-primary" disabled={!checked || command.busy || !!command.retry}
        onClick={() => void command.send(current, idempotencyKey("freeze_report_version"), "內容已固定，前往簽署。")}>確認內容並前往簽署</button>
      <p>下一頁會顯示同一份確切內容，由合格本人簽署。簽署前內容再有變動，須重新確認。</p>
    </>}
    <CommandState command={command} working="正在固定內容…" retry="重試同一筆確認" />
  </section>;
}

/** Which files may go to the analyst's own tool. */
export function DownloadScope({ workspace }: { workspace: Workspace }) {
  const rows = workspace.download_scope ?? [];
  if (!rows.length) return null;
  const count = (role: keyof typeof attachmentRoles) => rows.filter((row) => row.role === role).length;
  return <div>
    <h4>下載範圍</h4>
    <p>內部來源 {count("internal_source")} 件 · 共用正式研究 {count("common_research")} 份 · 本人私密補充 {count("member_private")} 份。
      系統只記錄下載的版本與時間，不追蹤個人工具內容。使用外部工具須在公司核定的資料範圍內。</p>
    <table className="data">
      <thead><tr><th scope="col">檔案</th><th scope="col">用途</th><th scope="col">可否下載</th></tr></thead>
      <tbody>{rows.map((row, index) => <tr key={index}>
        <td>{row.name}</td><td>{attachmentRoles[row.role]}</td><td>{row.downloadable ? "可下載" : "不提供"}{row.reason && `。${row.reason}`}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

function useStep(api: ResearchApi, etag: string, onChanged: (text: string) => void) {
  return useCommand(([name, body]: [StepName, StepBody], key: string) => api.step(name, body, etag, key), onChanged);
}

export function CommandState({ command, working, retry }: {
  command: { error: string; busy: boolean; retry: (() => void) | null }; working: string; retry: string;
}) {
  return <>
    {command.error && <p role="alert">{command.error}</p>}
    {command.busy && <p role="status">{working}</p>}
    {command.retry && <button type="button" disabled={command.busy} onClick={command.retry}>{retry}</button>}
  </>;
}
