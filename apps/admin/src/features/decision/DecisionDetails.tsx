import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { FormEvent } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { DecisionApi, DecisionProblem } from "./api";
import type { ActionRequest, DecisionCase, InboxAction, QueryResult, VersionedCase } from "./api";
import { actionLabels, directionLabels, errorText, kindLabel, roleLabels, stateLabels, timeText, useDecisionQuery } from "./view";

// The queue and detail read the same label table.
Object.assign(stateLabels, { source_expired: "來源已過期", source_withdrawn: "來源已撤銷" });

const verificationLabels: Record<QueryResult, string> = {
  confirmed: "權威摘要相符", not_found: "原事件查無", identity_mismatch: "來源身分不符",
  evidence_invalid: "證據無效", content_invalid: "內容未通過驗證", digest_mismatch: "權威摘要不符",
};
const fieldLabels: Record<string, string> = {
  event_version: "來源版次", rationale: "決策理由", instrument: "標的", portfolio: "來源身分",
  decision_type: "決策方向", data_at: "資料時點", decided_at: "決策時點", executed_at: "執行時點",
  research_at: "研究時點", before: "原持倉", after: "新持倉", evidence: "證據",
};
type Attempt = { id: string; etag: string; key: string; body: ActionRequest; version: number };
type NewCommand = Omit<Attempt, "key">;
type Pending = { attempt: Attempt; checked: boolean; error: string | null };

// DecisionInbox owns one API instance per signed-in identity. Navigating to
// another row must not drop an in-flight command or permit a second issue.
class CommandSlot {
  private current: Pending | null = null;
  private readonly listeners = new Set<() => void>();
  read = () => this.current;
  subscribe = (notify: () => void) => {
    this.listeners.add(notify);
    return () => { this.listeners.delete(notify); };
  };
  // React may dispatch multiple events against the same render. Claim the
  // live slot before sending, and only replay the exact checked snapshot.
  acquire(command: NewCommand | Pending): Attempt | null {
    let attempt: Attempt;
    if ("attempt" in command) {
      if (this.current !== command || !command.error || !command.checked) return null;
      attempt = command.attempt;
    } else {
      if (this.current) return null;
      attempt = { ...command, key: idempotencyKey("decision-action") };
    }
    this.write({ attempt, checked: false, error: null });
    return attempt;
  }

  write = (next: Pending | null) => {
    this.current = next;
    this.listeners.forEach((notify) => notify());
  };
}

const sessions = new WeakMap<DecisionApi, Map<string, CommandSlot>>();
function commandSlot(api: DecisionApi, id: string) {
  let cases = sessions.get(api);
  if (!cases) {
    cases = new Map();
    sessions.set(api, cases);
  }
  let slot = cases.get(id);
  if (!slot) {
    slot = new CommandSlot();
    cases.set(id, slot);
  }
  return slot;
}

export function DecisionDetails({ api, id, onChanged, onClose }: {
  api: DecisionApi; id: string; onChanged: () => void; onClose: () => void;
}) {
  const [revision, setRevision] = useState(0);
  const [notice, setNotice] = useState("");
  const [failure, setFailure] = useState("");
  const [denied, setDenied] = useState(false);
  const slot = commandSlot(api, id);
  const pending = useSyncExternalStore(slot.subscribe, slot.read);
  const title = useRef<HTMLHeadingElement>(null);
  const reload = () => setRevision((number) => number + 1);
  const load = useCallback((signal: AbortSignal) => api.get(id, signal), [api, id, revision]);
  const result = useDecisionQuery(load);
  // Lifted so a 412/503 reload (which briefly unmounts the ready view) does not
  // silently discard the operator's typed reason, target or selection -- the
  // design requires keeping the draft and comparing versions, not clearing it.
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);

  useEffect(() => {
    title.current?.focus();
    const saved = slot.read();
    const body = saved?.attempt.body;
    setDraft(body ? {
      action: body.action, reason: body.reason, target: body.target_payload_sha256 ?? "",
      report: body.report_version_id ?? "", analyst: body.analyst_id ?? "", seenVersion: null,
    } : EMPTY_DRAFT);
    // Opening a row always triggers an authorized GET. No controls render until it succeeds.
    if (saved?.error) slot.write({ ...saved, checked: true });
    setNotice("");
    setFailure("");
    setDenied(false);
  }, [slot]);

  const current = result.kind === "ready" ? result.value : null;
  useEffect(() => {
    if (slot.read() !== pending || !pending?.checked || !pending.error || !current || current.value.id !== pending.attempt.id ||
        current.value.version <= pending.attempt.version || !current.etag) return;
    // A new CAS version prevents the old command from executing again.
    // It does not prove who changed the case or that our request succeeded.
    setDraft((draft) => ({ ...draft, seenVersion: pending.attempt.version }));
    setFailure(pending.error);
    setNotice("已查得更新版本，請核對處理紀錄與目前可用操作。");
    slot.write(null);
  }, [current, pending, slot]);

  return <section className="panel decision-detail" aria-labelledby="decision-detail-title">
    <div className="decision-heading">
      <h3 id="decision-detail-title" tabIndex={-1} ref={title}>事件詳情</h3>
      <button type="button" onClick={onClose}>返回佇列</button>
    </div>
    {denied && <>
      <p role="alert">{failure}</p>
      <button type="button" onClick={() => { setDenied(false); setFailure(""); reload(); }}>重新載入案件</button>
    </>}
    {result.kind === "loading" && <p role="status">載入案件中…</p>}
    {result.kind === "error" && <>
      <p role="alert">{errorText(result.error)}</p>
      <button type="button" onClick={reload}>重新載入案件</button>
    </>}
    {!denied && result.kind === "ready" && <>
      {notice && <p role="status">{notice}</p>}
      {failure && <p role="alert">{failure}</p>}
      <DecisionFacts detail={result.value.value} />
      {pending?.error && <p role="alert">結果未知 · {pending.error} · 原操作 {actionLabels[pending.attempt.body.action]}
        {" · "}v{pending.attempt.version} · <code>{pending.attempt.key}</code>。請先查詢原案與處理紀錄。</p>}
      <DecisionActionForm api={api} snapshot={result.value} draft={draft} setDraft={setDraft}
        pending={pending} slot={slot}
        onFailure={(message, forbidden) => {
          setFailure(message);
          setNotice("");
          if (forbidden) { setDenied(true); setDraft(EMPTY_DRAFT); }
        }}
        onSuccess={(updated) => {
          setNotice(updated.review_case_id ? "已建立研究覆核交接，可開啟研究案件。" : "已更新案件，請查看紀錄。");
          setDraft(EMPTY_DRAFT);
          onChanged();
          reload();
        }}
        onStale={(seenVersion) => {
          setDraft((current) => ({ ...current, seenVersion }));
          setNotice("請核對目前版本與操作條件，原草稿已保留。");
          onChanged();
          reload();
        }}
        onRefresh={() => {
          if (!pending?.error || slot.read() !== pending) return;
          slot.write({ ...pending, checked: true });
          onChanged();
          reload();
        }} />
    </>}
  </section>;
}

type Draft = {
  action: InboxAction | ""; reason: string; report: string; analyst: string; target: string;
  seenVersion: number | null;
};
const EMPTY_DRAFT: Draft = { action: "", reason: "", report: "", analyst: "", target: "", seenVersion: null };

function DecisionFacts({ detail }: { detail: DecisionCase }) {
  const { event, member_binding, linked_research } = detail;
  const { portfolio } = event;
  const closed = detail.state === "source_expired" || detail.state === "source_withdrawn";
  return <>
    <p className="decision-ids"><strong>{kindLabel(portfolio.kind)} · {portfolio.portfolio_ref}</strong> · {!closed && detail.conflict_pending ? "異 hash 隔離中" : stateLabels[detail.state]}</p>
    <div className="decision-columns">
      <section>
        <h4>決策與持倉</h4>
        <p><strong>{directionLabels[event.decision_type]} {event.instrument.market} {event.instrument.instrument_code}</strong></p>
        <p>{event.rationale}</p>
        <table>
          <caption>權重差異</caption>
          <thead><tr><th scope="col">市場／標的</th><th scope="col">變動前</th><th scope="col">變動後</th><th scope="col">百分點差</th></tr></thead>
          <tbody>{detail.changes.map((row) => <tr key={`${row.instrument.market}:${row.instrument.instrument_code}`}>
            <th scope="row">{row.instrument.market} {row.instrument.instrument_code}</th>
            <td>{row.before_pct}%</td><td>{row.after_pct}%</td><td>{row.delta_pct}</td>
          </tr>)}</tbody>
        </table>
        <details>
          <summary>前後持倉快照</summary>
          {(["before", "after"] as const).map((key) => <section key={key}>
            <h5>{key === "before" ? "變動前" : "變動後"}</h5>
            {event[key].length ? <ul>{event[key].map(({ instrument, weight_pct }) =>
              <li key={`${instrument.market}:${instrument.instrument_code}`}>{instrument.market} {instrument.instrument_code} · {weight_pct}%</li>,
            )}</ul> : <p>空持倉</p>}
          </section>)}
        </details>
      </section>
      <section>
        <h4>來源與時點</h4>
        <dl className="decision-facts">
          <dt>Event ID／來源版次</dt><dd>{event.event_id} · v{event.event_version}</dd>
          <dt>Agent</dt><dd>{portfolio.agent_ref}{portfolio.agent_ref_version && ` · v${portfolio.agent_ref_version}`}</dd>
          <dt>{portfolio.kind === "model" ? "投資公司／Pool" : "會員歸屬"}</dt>
          <dd>{portfolio.owner_ref}{portfolio.pool_ref && ` · ${portfolio.pool_ref}`}</dd>
          {member_binding && <>
            <dt>核對版本</dt><dd>授權 v{member_binding.authorization_version} · Profile v{member_binding.profile_version} · 權益 v{member_binding.entitlement_version}</dd>
          </>}
          <dt>資料時點</dt><dd>{timeText(event.data_at)}</dd>
          <dt>決策時間</dt><dd>{timeText(event.decided_at)}</dd>
          {portfolio.kind === "model" && <><dt>模型執行</dt><dd>{timeText(event.executed_at)}</dd></>}
          <dt>來源研究</dt><dd>{timeText(event.research_at)}</dd>
          <dt>平台收件</dt><dd>{timeText(detail.received_at)}</dd>
          <dt>負責人</dt><dd>{detail.owner_actor_id ?? "待接手"}</dd>
        </dl>
      </section>
    </div>
    <details open>
      <summary>Evidence（收件時驗證 {event.evidence.length} 筆）</summary>
      <dl className="decision-facts">
        <dt>事件 SHA-256</dt><dd><code>{event.payload_sha256}</code></dd>
        {event.evidence.map(({ asset_id, sha256 }) => <div className="decision-evidence" key={asset_id}>
          <dt>證據資產</dt><dd>{asset_id}</dd><dt>SHA-256</dt><dd><code>{sha256}</code></dd>
        </div>)}
      </dl>
    </details>
    {detail.conflicts.length > 0 && <details open>
      <summary>異 hash 隔離回執</summary>
      <ul>{detail.conflicts.map((row) => <li key={row.payload_sha256}>
        <strong>異稿 v{row.event_version}</strong> · 收件 {timeText(row.received_at)}
        <dl className="decision-facts">
          <dt>異稿摘要</dt><dd><code>{row.payload_sha256}</code></dd>
          <dt>與原稿差異</dt><dd>{row.changed_fields?.map((name) => fieldLabels[name] ?? name).join("、") || "未提供"}</dd>
          {row.conflicting_rationale && <><dt>異稿理由</dt><dd>{row.conflicting_rationale}</dd></>}
          <dt>核驗結果</dt><dd>{row.query_state ? verificationLabels[row.query_state]
            : row.resolved_at ? "未留存核驗結果" : "待查"}{row.query_reason && ` · ${row.query_reason}`}</dd>
          <dt>查詢時間</dt><dd>{timeText(row.queried_at)}</dd>
          <dt>來源時點</dt><dd>{timeText(row.source_time)}</dd>
          {row.authority_sha256 && <><dt>權威摘要</dt><dd><code>{row.authority_sha256}</code></dd></>}
          <dt>處置決定</dt><dd>{row.resolved_at
            ? <>保留原稿 v{event.event_version} · {row.resolved_by ?? "決定人未留存"} · {timeText(row.resolved_at)}
              <p>{row.resolution_reason ?? "理由未留存"}</p></> : "尚未處置"}</dd>
        </dl>
      </li>)}</ul>
    </details>}
    {detail.source_block && <details open>
      <summary>來源權威阻擋</summary>
      {[...(detail.source_history ?? []), detail.source_block].map((block, index) =>
        <dl className="decision-facts" key={index}>
          <dt>原因</dt><dd>{block.reason_code}</dd>
          <dt>來源版次</dt><dd>{block.source_version ? `v${block.source_version}` : "未提供"}</dd>
          <dt>來源時點</dt><dd>{timeText(block.source_time)}</dd>
          <dt>阻擋時點</dt><dd>{timeText(block.blocked_at)}</dd>
          <dt>狀態</dt><dd>{block.resolved_at ? `已恢復 ${timeText(block.resolved_at)}`
            : block !== detail.source_block ? "歷史紀錄"
            : closed ? `${stateLabels[detail.state]}，此事件停止派工` : "待來源權威重新確認"}</dd>
        </dl>)}
    </details>}
    <section>
      <h4>研究關聯與交接</h4>
      {linked_research && <p>
        <a href={`#/report-versions/${linked_research.report_version_id}/sign`}>{linked_research.title} v{linked_research.version_number}</a>
        {" · "}已簽署 {timeText(linked_research.signed_at)}
      </p>}
      {detail.formal_research.length > 0 && detail.state === "opened" && <ul>
        {detail.formal_research.map((report) => <li key={report.report_version_id}>
          <a href={`#/report-versions/${report.report_version_id}/sign`}>{report.title} v{report.version_number}</a>
          {" · "}簽署 {timeText(report.signed_at)} · 發布 {timeText(report.published_at)}
        </li>)}
      </ul>}
      {detail.state === "opened" && !detail.formal_research.length && !detail.conflict_pending && !detail.source_block && <p>目前沒有符合標的的可用正式研究。可建立補研工作。</p>}
      {detail.assigned_analyst_id && <p>已指派分析師 {detail.assigned_analyst_id}</p>}
      {detail.review_case_id && <p>
        <a href={`#/reviews/${detail.review_case_id}`}>開啟研究覆核案件</a>
        {portfolio.kind === "member" && " · 本案限已授權會員範圍"}
      </p>}
    </section>
    <details>
      <summary>處理紀錄（{detail.timeline.length} 筆）</summary>
      <ol>{detail.timeline.map((row, index) => <li key={`${row.correlation_id}:${index}`}>
        {timeText(row.recorded_at)} · {row.action === "receive" ? "驗證收件" : row.action === "quarantine" ? "隔離衝突" : actionLabels[row.action]}
        {" · "}{roleLabels[row.actor_role]}{row.next_role && ` → ${roleLabels[row.next_role]}`}
        {row.reason && <p>{row.reason}</p>}
        <small>操作人 {row.actor_id} · 回執 {row.correlation_id}</small>
      </li>)}</ol>
    </details>
  </>;
}

function DecisionActionForm({ api, snapshot, draft, setDraft, pending, slot, onFailure, onSuccess, onStale, onRefresh }: {
  api: DecisionApi; snapshot: VersionedCase; draft: Draft; setDraft: (update: (current: Draft) => Draft) => void;
  pending: Pending | null; slot: CommandSlot;
  onFailure: (message: string, forbidden?: boolean) => void;
  onSuccess: (value: DecisionCase) => void; onStale: (seenVersion: number) => void; onRefresh: () => void;
}) {
  const { value, etag } = snapshot;
  const choices = value.allowed_actions.filter((item) =>
    (item !== "link_research" || value.formal_research.length > 0) &&
    (item !== "assign_research" || value.eligible_analysts.length > 0),
  );
  const { action, reason, report, analyst, target } = draft;
  const setReason = (next: string) => setDraft((current) => ({ ...current, reason: next }));
  const setReport = (next: string) => setDraft((current) => ({ ...current, report: next }));
  const setAnalyst = (next: string) => setDraft((current) => ({ ...current, analyst: next }));
  const setTarget = (next: string) => setDraft((current) => ({ ...current, target: next }));
  const busy = pending?.error === null;
  const pendingConflicts = value.conflicts.filter((row) => !row.resolved_at);
  // A target pinned against an earlier read of the case (including the one
  // auto-filled below when only a single version was pending) must still be
  // one of the CURRENT pending versions after any reload; otherwise the
  // operator's typed reason would silently resolve a different, unreviewed
  // version instead of the one they actually looked at.
  useEffect(() => {
    if (action === "retain_original" && target && !pendingConflicts.some((row) => row.payload_sha256 === target)) {
      setDraft((current) => ({ ...current, action: "", target: "" }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value.version]);
  const needsSelection = !action || !choices.includes(action)
    || (action === "link_research" && !value.formal_research.some((row) => row.report_version_id === report))
    || (action === "assign_research" && !value.eligible_analysts.some((row) => row.actor_id === analyst))
    || (action === "retain_original" && !pendingConflicts.some((row) => row.payload_sha256 === target));
  const versionChanged = draft.seenVersion !== null && draft.seenVersion !== value.version;
  if (!choices.length && !pending) return null;
  const canReplay = pending?.checked && value.id === pending.attempt.id && value.version === pending.attempt.version
    && etag === pending.attempt.etag && !needsSelection && action === pending.attempt.body.action;

  async function send(command: NewCommand | Pending) {
    const attempt = slot.acquire(command);
    if (!attempt) return;
    onFailure("");
    try {
      onSuccess(await api.act(attempt.id, attempt.etag, attempt.key, attempt.body));
      slot.write(null);
    } catch (error) {
      if (error instanceof DecisionProblem && (error.status === 412 || error.status === 409)) {
        // Either the version moved (412) or the case changed under the
        // request in some other way the server could detect (409, e.g. the
        // chosen retain_original target no longer exists) -- both need the
        // same "compare and reconfirm" recovery, not a bare retry.
        slot.write(null);
        onFailure(errorText(error));
        onStale(value.version);
      } else {
        const retryable = !(error instanceof DecisionProblem) || error.status >= 500;
        if (retryable) {
          slot.write({ attempt, checked: false, error: errorText(error) });
        } else {
          slot.write(null);
          onFailure(errorText(error), [401, 403, 404].includes(error.status));
        }
      }
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!action || !reason.trim() || !etag || needsSelection) return;
    const body: ActionRequest = { action, reason: reason.trim() };
    if (action === "link_research") body.report_version_id = report;
    if (action === "assign_research") body.analyst_id = analyst;
    if (action === "retain_original" && target) body.target_payload_sha256 = target;
    void send({ id: value.id, version: value.version, etag, body });
  }

  return <form onSubmit={submit}>
    {versionChanged && <p role="status">案件已從 v{draft.seenVersion} 更新到 v{value.version}，請核對差異後再送出；原草稿未清除。</p>}
    {choices.length > 0 && <fieldset disabled={pending !== null} className="decision-command">
      <legend>案件 v{value.version} 操作</legend>
      <label>選擇操作
        <select required value={action} onChange={(event) => {
          const next = event.target.value as InboxAction | "";
          // Pin the single pending version as the target the moment the
          // operator chooses this action, even when the selector below is
          // hidden because there is only one -- later reconfirmation then
          // has something concrete to re-validate against, instead of a
          // blank slot the server silently fills with whatever is pending.
          const pin = next === "retain_original" && pendingConflicts.length === 1 ? pendingConflicts[0]?.payload_sha256 ?? "" : "";
          setDraft((current) => ({ ...current, action: next, target: pin }));
        }}>
          <option value="">請選擇</option>
          {choices.map((choice) => <option key={choice} value={choice}>{actionLabels[choice]}</option>)}
        </select>
      </label>
      {action === "link_research" && <label>正式研究版本
        <select required value={report} onChange={(event) => setReport(event.target.value)}>
          <option value="">請選擇已確認可支持本次決策的版本</option>
          {value.formal_research.map((row) => <option key={row.report_version_id} value={row.report_version_id}>
            {row.title} v{row.version_number}
          </option>)}
        </select>
      </label>}
      {action === "assign_research" && <label>接手分析師
        <select required value={analyst} onChange={(event) => setAnalyst(event.target.value)}>
          <option value="">請選擇</option>
          {value.eligible_analysts.map((actor) => <option key={actor.actor_id} value={actor.actor_id}>{actor.label}</option>)}
        </select>
      </label>}
      {action === "retain_original" && pendingConflicts.length > 1 && <label>指定處置的衝突版本
        <select required value={target} onChange={(event) => setTarget(event.target.value)}>
          <option value="">請選擇要處置的版本</option>
          {pendingConflicts.map((row) => <option key={row.payload_sha256} value={row.payload_sha256}>
            v{row.event_version} · {row.payload_sha256.slice(0, 12)}…
          </option>)}
        </select>
      </label>}
      <label>操作原因<textarea required value={reason} maxLength={1000} rows={3} onChange={(event) => setReason(event.target.value)} /></label>
      <button type="submit" disabled={!action || !reason.trim() || !etag || needsSelection}>確認送出</button>
    </fieldset>}
    {busy && <p role="status">處理中…</p>}
    {pending?.error && <>
      {canReplay && <button type="button" disabled={busy} onClick={() => void send(pending)}>重送原操作</button>}
      {" "}
      <button type="button" disabled={busy} onClick={onRefresh}>查看原筆目前狀態</button>
    </>}
  </form>;
}
