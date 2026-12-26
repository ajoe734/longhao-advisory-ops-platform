import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { FormEvent } from "react";
import { useDraft } from "../../shell/drafts";
import { idempotencyKey } from "../../shell/runtime";
import { confirmImpact, StatePanel } from "../../shell/states";
import { DecisionApi, DecisionProblem } from "./api";
import type { ActionRequest, AddedClass, DecisionCase, EvidenceField, InboxAction, SourceStatus, VersionedCase } from "./api";
import {
  AnomalyClasses, anomalyName, CaseBrief, CaseState, EvidenceRequests, ExcludedResearch, impactText, ResearchFit, SourceBlocks, SourceStatusPanel,
  VersionHistory,
} from "./SourceRepair";
import {
  actionLabels, addedClassLabels, directionLabels, errorReference, errorText, evidenceFieldLabels, isDenied, kindLabel, roleLabels,
  timeText, useDecisionQuery,
} from "./view";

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

type DetailsProps = { api: DecisionApi; id: string; onChanged: () => void; onClose: () => void };

export function DecisionDetails(props: DetailsProps) {
  return <CaseDetails key={props.id} {...props} />;
}

function CaseDetails({ api, id, onChanged, onClose }: DetailsProps) {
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
  // It also survives leaving the case, through the shell's unsent-draft store.
  const [stored, store] = useDraft(`decision-case:${id}`);
  const latest = useRef(stored);
  latest.current = stored;
  const draft: Draft = stored ? JSON.parse(stored) as Draft : EMPTY_DRAFT;
  const setDraft = (update: Draft | ((current: Draft) => Draft)) => {
    const next = typeof update === "function" ? update(latest.current ? JSON.parse(latest.current) as Draft : EMPTY_DRAFT) : update;
    latest.current = next === EMPTY_DRAFT ? "" : JSON.stringify(next);
    store(latest.current);
  };
  // A query is sent without a draft. There is then nothing to compare or to keep.
  const compareFrom = (version: number) =>
    setDraft((current) => current === EMPTY_DRAFT ? current : { ...current, seenVersion: version });
  const opened = useRef(slot);

  useEffect(() => {
    title.current?.focus();
    const saved = slot.read();
    const body = saved?.attempt.body;
    if (body && body.action !== "query_source") {
      setDraft({
        ...EMPTY_DRAFT, action: body.action, reason: body.reason,
        target: body.target_payload_sha256 ?? (body.action === "classify_anomaly" ? OWN_SOURCE : ""), anomaly: body.anomaly_class ?? "",
        report: body.report_version_id ?? "", analyst: body.analyst_id ?? "",
        items: (body.items ?? []).map((item) => ({ ...BLANK_ITEM, ...item })), due: dueInput(body.due_at),
      });
    } else if (opened.current !== slot) setDraft(EMPTY_DRAFT); // Another signed-in identity.
    opened.current = slot;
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
    compareFrom(pending.attempt.version);
    setFailure(pending.error);
    setNotice("已查得更新版本，請核對處理紀錄與目前可用操作。");
    slot.write(null);
  }, [current, pending, slot]);

  // Nothing downstream exists before a case is taken, so an untouched one is asked only on request.
  const [asked, setAsked] = useState(0);
  const detail = denied ? null : current?.value ?? null;
  const wanted = detail !== null
    && (asked > 0 || detail.state !== "received" || detail.conflict_pending || Boolean(detail.source_block));
  const loadStatus = useCallback((signal: AbortSignal): Promise<SourceStatus | null> =>
    wanted ? api.status(id, signal) : Promise.resolve(null), [api, id, wanted, asked, current]);
  const statusResult = useDecisionQuery(loadStatus);
  const status = statusResult.kind === "ready" ? statusResult.value : null;

  function fail(message: string, forbidden?: boolean) {
    setFailure(message);
    setNotice("");
    if (forbidden) { setDenied(true); setDraft(EMPTY_DRAFT); }
  }

  async function send(command: NewCommand | Pending) {
    const attempt = slot.acquire(command);
    if (!attempt) return;
    fail("");
    const { action } = attempt.body;
    try {
      const updated = await api.act(attempt.id, attempt.etag, attempt.key, attempt.body);
      const handedOver = action === "link_research" || action === "supplement";
      setNotice(handedOver && updated.review_case_id ? "已建立研究覆核交接，可開啟研究案件。"
        : action === "query_source" ? "原事件查詢已記錄，請看下方核驗結果。"
        : action === "classify_anomaly" ? "已補充異常分類，案件仍維持原來的阻擋與處置步驟。"
        : action === "adopt_version" ? "已採用新版並重新校驗，原版本保留於對照區。"
        : "已更新案件，請查看紀錄。");
      // Asking the source is not the action the person was drafting.
      if (action !== "query_source") setDraft(EMPTY_DRAFT);
      onChanged();
      reload();
      slot.write(null);
    } catch (error) {
      if (error instanceof DecisionProblem && (error.status === 412 || error.status === 409)) {
        // Either the version moved (412) or the case changed under the
        // request in some other way the server could detect (409, e.g. the
        // chosen retain_original target no longer exists) -- both need the
        // same "compare and reconfirm" recovery, not a bare retry.
        slot.write(null);
        fail(errorText(error));
        compareFrom(attempt.version);
        setNotice("請核對目前版本與操作條件，原草稿已保留。");
        onChanged();
        reload();
      } else if (!(error instanceof DecisionProblem) || error.status >= 500) {
        slot.write({ attempt, checked: false, error: errorText(error) });
      } else {
        slot.write(null);
        fail(errorText(error), [401, 403, 404].includes(error.status));
      }
    }
  }
  const query = current?.etag && current.value.allowed_actions.includes("query_source") && !pending
    ? () => void send({
      id, version: current.value.version, etag: current.etag, body: { action: "query_source", reason: "續查同一原事件" },
    }) : undefined;

  return <section className="panel decision-detail" aria-labelledby="decision-detail-title">
    <div className="decision-heading">
      <h3 id="decision-detail-title" tabIndex={-1} ref={title}>事件詳情</h3>
      <button type="button" onClick={onClose}>返回佇列</button>
    </div>
    {denied && <>
      <StatePanel kind="denied" title={failure} reference={id} />
      <button type="button" onClick={() => { setDenied(false); setFailure(""); reload(); }}>重新載入案件</button>
    </>}
    {result.kind === "loading" && <StatePanel kind="loading" title="決策案件" />}
    {result.kind === "error" && <>
      {isDenied(result.error) ? <StatePanel kind="denied" title={errorText(result.error)} reference={errorReference(result.error)} />
        : <p role="alert">案件載入失敗 · {errorText(result.error)}</p>}
      <button type="button" onClick={reload}>重新載入案件</button>
    </>}
    {!denied && result.kind === "ready" && <>
      {notice && <p role="status">{notice}</p>}
      {failure && <p role="alert">{failure}</p>}
      <CaseBrief detail={result.value.value} />
      <CaseState detail={result.value.value} impact={status?.impact ?? null} query={query} />
      {pending?.error && <p role="alert">結果未知 · {pending.error} · 原操作 {actionLabels[pending.attempt.body.action]}
        {" · "}v{pending.attempt.version} · <code>{pending.attempt.key}</code>。請先查詢原案與處理紀錄。</p>}
      <DecisionFacts detail={result.value.value} status={status} />
      <SourceStatusPanel detail={result.value.value} result={statusResult} wanted={wanted}
        refresh={() => setAsked((count) => count + 1)} />
      <DecisionActionForm snapshot={result.value} status={status} draft={draft} setDraft={setDraft}
        pending={pending} send={send} query={query}
        onRefresh={() => {
          if (!pending?.error || slot.read() !== pending) return;
          slot.write({ ...pending, checked: true });
          onChanged();
          reload();
        }} />
    </>}
  </section>;
}

type DraftItem = { field: EvidenceField | ""; data_period: string; reference: string; note: string };
type Draft = {
  action: InboxAction | ""; reason: string; report: string; analyst: string; target: string; anomaly: AddedClass | "";
  items: DraftItem[]; due: string; seenVersion: number | null;
};
const BLANK_ITEM: DraftItem = { field: "", data_period: "", reference: "", note: "" };
// Stands for the case's own source where a resent version would be named by its digest.
const OWN_SOURCE = "case";
const EMPTY_DRAFT: Draft = {
  action: "", reason: "", report: "", analyst: "", target: "", anomaly: "", items: [], due: "", seenVersion: null,
};

function DecisionFacts({ detail, status }: { detail: DecisionCase; status: SourceStatus | null }) {
  const { event, member_binding, linked_research } = detail;
  const { portfolio } = event;
  return <>
    <p className="decision-ids"><strong>{kindLabel(portfolio.kind)} · {portfolio.portfolio_ref}</strong> · 原始事件唯讀，平台不可修改方向、配置或時點</p>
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
          {portfolio.kind === "model" && <><dt>模型成交</dt><dd>{timeText(event.executed_at)}</dd></>}
          <dt>來源研究</dt><dd>{timeText(event.research_at)}</dd>
          <dt>平台收件</dt><dd>{timeText(detail.event_received_at ?? detail.received_at)}</dd>
          <dt>負責人</dt><dd>{detail.owner_actor_id ?? "待接手"}</dd>
        </dl>
      </section>
    </div>
    <details open>
      <summary>來源附件（收件時驗證 {event.evidence.length} 筆）</summary>
      <p>內部來源 {event.evidence.length} 件 · 共用正式研究 {linked_research ? 1 : 0} 份。來源附件僅供內部取證，引用不會自動公開。</p>
      <dl className="decision-facts">
        <dt>事件 SHA-256</dt><dd><code>{event.payload_sha256}</code></dd>
        {event.evidence.map(({ asset_id, sha256 }) => <div className="decision-evidence" key={asset_id}>
          <dt>證據資產</dt><dd>{asset_id}</dd><dt>SHA-256</dt><dd><code>{sha256}</code></dd>
        </div>)}
      </dl>
    </details>
    <AnomalyClasses detail={detail} />
    <VersionHistory detail={detail} />
    <EvidenceRequests rows={detail.evidence_requests ?? []} />
    <SourceBlocks detail={detail} />
    <section>
      <h4>研究關聯與交接</h4>
      {linked_research && <p>
        <a href={`#/report-versions/${linked_research.report_version_id}/sign`}>{linked_research.title} v{linked_research.version_number}</a>
        {" · "}已簽署 {timeText(linked_research.signed_at)}
      </p>}
      {linked_research && <ResearchFit report={linked_research} />}
      {detail.formal_research.length > 0 && detail.state === "opened" && <ul>
        {detail.formal_research.map((report) => <li key={report.report_version_id}>
          <a href={`#/report-versions/${report.report_version_id}/sign`}>{report.title} v{report.version_number}</a>
          {" · "}簽署 {timeText(report.signed_at)} · 發布 {timeText(report.published_at)}
          <ResearchFit report={report} />
        </li>)}
      </ul>}
      {(linked_research || detail.formal_research.length > 0) && <p>引用不代表已簽署本次決策。原報告的簽署只涵蓋原範圍，本次仍須覆核並確認。</p>}
      <ExcludedResearch status={status} />
      {detail.state === "opened" && !detail.formal_research.length && !detail.conflict_pending && !detail.source_block && <p>目前沒有完整支持本次決策的正式研究。可建立補研工作。</p>}
      {detail.assigned_analyst_id && <p>已指派分析師 {detail.assigned_analyst_id}</p>}
      {detail.review_case_id && <p>
        <a href={`#/reviews/${detail.review_case_id}`}>開啟研究覆核案件</a>
        {portfolio.kind === "member" && " · 本案限已授權會員範圍"}
      </p>}
    </section>
    <details>
      <summary>處理紀錄（{detail.timeline.length} 筆）</summary>
      <ol>{detail.timeline.map((row, index) => <li key={`${row.correlation_id}:${index}`}>
        {timeText(row.recorded_at)} · {row.action === "receive" ? "驗證收件" : row.action === "quarantine" ? "隔離待查" : actionLabels[row.action]}
        {" · "}{roleLabels[row.actor_role]}{row.next_role && ` → ${roleLabels[row.next_role]}`}
        {row.reason && <p>{row.reason}</p>}
        <small>操作人 {row.actor_id} · 回執 {row.correlation_id}</small>
      </li>)}</ol>
    </details>
  </>;
}

// datetime-local carries no zone. These screens show and take Taipei wall time, and the contract takes UTC.
// Neither direction uses the browser's zone. A value that is not a real minute becomes "" and is never sent.
const TAIPEI_OFFSET = 8 * 60 * 60 * 1000;

function dueInput(dueAt?: string): string {
  const at = dueAt ? Date.parse(dueAt) : NaN;
  return Number.isNaN(at) ? "" : new Date(at + TAIPEI_OFFSET).toISOString().slice(0, 16);
}

function dueTime(due: string): string {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(due)) return "";
  const at = Date.parse(`${due}:00+08:00`);
  if (Number.isNaN(at)) return "";
  const sent = new Date(at).toISOString();
  return dueInput(sent) === due ? sent : ""; // Date rolls 30 February over to March.
}

function unavailable(detail: DecisionCase): string {
  if (detail.next_step === "closed") return "本案已結案。新事實請由來源建立新事件，不可在此重開。";
  if (detail.conflict_pending) return "來源衝突待研究主管處置，處置前不可簽署或交付。";
  if (detail.state === "handed_off") return "已交研究。請由上方研究覆核案件接續。";
  return "目前身分沒有可用操作。請由案件負責人或研究主管接續。";
}

function DecisionActionForm({ snapshot, status, draft, setDraft, pending, send, query, onRefresh }: {
  snapshot: VersionedCase; status: SourceStatus | null; draft: Draft; setDraft: (update: (current: Draft) => Draft) => void;
  pending: Pending | null; send: (command: NewCommand | Pending) => Promise<void>; query?: () => void; onRefresh: () => void;
}) {
  const { value, etag } = snapshot;
  const classifiable = (value.anomalies ?? []).filter((row) => row.open).map((row) => ({
    key: row.target_payload_sha256 ?? OWN_SOURCE, name: anomalyName(row, value),
    classes: (Object.keys(addedClassLabels) as AddedClass[]).filter((name) =>
      !row.system_classes.includes(name) && !row.added.some((note) => note.anomaly_class === name)),
  })).filter((row) => row.classes.length > 0);
  const choices = value.allowed_actions.filter((item) => item !== "query_source" &&
    (item !== "classify_anomaly" || classifiable.length > 0) &&
    (item !== "link_research" || value.formal_research.length > 0) &&
    (item !== "assign_research" || value.eligible_analysts.length > 0),
  );
  const { action, reason, report, analyst, target, anomaly, items, due } = draft;
  // The first edit pins the version it was written against, so a later one is always compared.
  const edit = (change: Partial<Draft>) =>
    setDraft((current) => ({ ...current, seenVersion: current.seenVersion ?? value.version, ...change }));
  const editItem = (index: number, change: Partial<DraftItem>) =>
    edit({ items: items.map((item, position) => position === index ? { ...item, ...change } : item) });
  const busy = pending?.error === null;
  const unresolved = value.conflicts.filter((row) => !row.resolved_at);
  const targetsFor = (item: InboxAction | "") => item === "adopt_version"
    ? unresolved.filter((row) => row.query_state === "confirmed" && row.event_version >= value.event.event_version) : unresolved;
  const targeted = action === "retain_original" || action === "adopt_version";
  const pendingConflicts = targetsFor(action);
  const addable = classifiable.find((row) => row.key === target)?.classes ?? [];
  // A target pinned against an earlier read of the case (including the one
  // auto-filled below when only a single version was pending) must still be
  // one of the CURRENT pending versions after any reload; otherwise the
  // operator's typed reason would silently resolve a different, unreviewed
  // version instead of the one they actually looked at.
  useEffect(() => {
    if (targeted && target && !pendingConflicts.some((row) => row.payload_sha256 === target)
      || action === "classify_anomaly" && target && !classifiable.some((row) => row.key === target)) {
      setDraft((current) => ({ ...current, action: "", target: "", anomaly: "" }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value.version]);
  const dueField = useRef<HTMLInputElement>(null);
  const needsSelection = !action || !choices.includes(action)
    || (action === "link_research" && !value.formal_research.some((row) => row.report_version_id === report))
    || (action === "assign_research" && !value.eligible_analysts.some((row) => row.actor_id === analyst))
    || (targeted && !pendingConflicts.some((row) => row.payload_sha256 === target))
    || (action === "classify_anomaly" && (!anomaly || !addable.includes(anomaly)))
    || (action === "request_evidence" && (!items.length || items.some((item) => !item.field) || !due))
    || (action === "set_deadline" && !due);
  const overdue = due !== "" && !(new Date(dueTime(due)).getTime() > Date.now());
  const versionChanged = draft.seenVersion !== null && draft.seenVersion !== value.version;
  if (!choices.length && !pending && !query) return <p className="decision-unavailable">{unavailable(value)}</p>;
  const canReplay = pending?.checked && value.id === pending.attempt.id && value.version === pending.attempt.version
    && etag === pending.attempt.etag
    && (pending.attempt.body.action === "query_source" || !needsSelection && action === pending.attempt.body.action);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!action || !reason.trim() || !etag || needsSelection) return;
    if (overdue) { dueField.current?.focus(); return; }
    const body: ActionRequest = { action, reason: reason.trim() };
    if (action === "link_research") body.report_version_id = report;
    if (action === "assign_research") body.analyst_id = analyst;
    if (targeted && target) body.target_payload_sha256 = target;
    if (action === "classify_anomaly" && anomaly) {
      body.anomaly_class = anomaly;
      if (target !== OWN_SOURCE) body.target_payload_sha256 = target;
    }
    if (action === "request_evidence") {
      body.items = items.map((item) => ({
        field: item.field as EvidenceField,
        ...Object.fromEntries((["data_period", "reference", "note"] as const)
          .map((name) => [name, item[name].trim()]).filter(([, text]) => text)),
      }));
    }
    if (action === "request_evidence" || action === "set_deadline") body.due_at = dueTime(due);
    if (action === "adopt_version" || action === "decline") {
      const adopted = pendingConflicts.find((row) => row.payload_sha256 === target);
      if (!confirmImpact({
        subject: `${value.event.event_id} ${directionLabels[value.event.decision_type]} ${value.event.instrument.instrument_code}`,
        version: adopted ? `v${value.event.event_version} 改採 v${adopted.event_version}` : `v${value.event.event_version}`,
        amount: "不適用", effective: "送出後立即生效",
        consequence: (action === "decline" ? "本案結案且不能重開；" : "舊版保留，依舊版完成的研究須重新覆核；")
          + impactText(status?.impact ?? null),
      })) return;
    }
    void send({ id: value.id, version: value.version, etag, body });
  }

  return <form onSubmit={submit}>
    {query && <p><button type="button" onClick={query}>查詢原事件</button> 只向來源查詢並記錄結果，不變更原始內容，也不處置衝突。</p>}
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
          const targets = next === "retain_original" || next === "adopt_version" ? targetsFor(next).map((row) => row.payload_sha256)
            : next === "classify_anomaly" ? classifiable.map((row) => row.key) : [];
          edit({
            action: next, target: targets.length === 1 ? targets[0] ?? "" : "", anomaly: "",
            items: next === "request_evidence" && !items.length ? [BLANK_ITEM] : items,
          });
        }}>
          <option value="">請選擇</option>
          {choices.map((choice) => <option key={choice} value={choice}>{actionLabels[choice]}</option>)}
        </select>
      </label>
      {action === "link_research" && <label>正式研究版本
        <select required value={report} onChange={(event) => edit({ report: event.target.value })}>
          <option value="">請選擇已確認可支持本次決策的版本</option>
          {value.formal_research.map((row) => <option key={row.report_version_id} value={row.report_version_id}>
            {row.title} v{row.version_number}
          </option>)}
        </select>
      </label>}
      {action === "assign_research" && <label>接手分析師
        <select required value={analyst} onChange={(event) => edit({ analyst: event.target.value })}>
          <option value="">請選擇</option>
          {value.eligible_analysts.map((actor) => <option key={actor.actor_id} value={actor.actor_id}>{actor.label}</option>)}
        </select>
      </label>}
      {targeted && pendingConflicts.length > 1 && <label>指定處置的衝突版本
        <select required value={target} onChange={(event) => edit({ target: event.target.value })}>
          <option value="">請選擇要處置的版本</option>
          {pendingConflicts.map((row) => <option key={row.payload_sha256} value={row.payload_sha256}>
            v{row.event_version} · {row.payload_sha256.slice(0, 12)}…
          </option>)}
        </select>
      </label>}
      {action === "classify_anomaly" && <>
        {classifiable.length > 1 && <label>分類對象
          <select required value={target} onChange={(event) => edit({ target: event.target.value, anomaly: "" })}>
            <option value="">請選擇異常對象</option>
            {classifiable.map((row) => <option key={row.key} value={row.key}>{row.name}</option>)}
          </select>
        </label>}
        <label>補充分類
          <select required value={anomaly} onChange={(event) => edit({ anomaly: event.target.value as AddedClass | "" })}>
            <option value="">請選擇</option>
            {addable.map((name) => <option key={name} value={name}>{addedClassLabels[name]}</option>)}
          </select>
        </label>
        <p>系統分類保留不變。補充後不能移除，也不會處置衝突或修改原始內容。</p>
      </>}
      {action === "request_evidence" && <>
        {items.map((item, index) => <fieldset className="decision-item" key={index}>
          <legend>補充項目 {index + 1}</legend>
          <label>缺少的欄位
            <select required value={item.field} onChange={(event) => editItem(index, { field: event.target.value as DraftItem["field"] })}>
              <option value="">請選擇</option>
              {Object.entries(evidenceFieldLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <label>資料期<input value={item.data_period} maxLength={80} onChange={(event) => editItem(index, { data_period: event.target.value })} /></label>
          <label>引用<input value={item.reference} maxLength={200} onChange={(event) => editItem(index, { reference: event.target.value })} /></label>
          <label>補充說明<input value={item.note} maxLength={300} onChange={(event) => editItem(index, { note: event.target.value })} /></label>
          {items.length > 1 && <button type="button" onClick={() => edit({ items: items.filter((_, position) => position !== index) })}>移除此項</button>}
        </fieldset>)}
        {items.length < 20 && <button type="button" onClick={() => edit({ items: [...items, BLANK_ITEM] })}>新增補充項目</button>}
      </>}
      {(action === "request_evidence" || action === "set_deadline") && <label>
        {action === "request_evidence" ? "要求回覆時間（台北時間）" : "處理期限（台北時間）"}
        <input ref={dueField} type="datetime-local" required value={due} aria-invalid={overdue}
          aria-describedby={overdue ? "decision-due-error" : undefined} onChange={(event) => edit({ due: event.target.value })} />
        {overdue && <span id="decision-due-error" role="alert">時間必須晚於現在，請重新選擇。</span>}
      </label>}
      {action === "set_deadline" && <p>公司時效規則仍待核定。此處只記錄研究主管對本案的核定，系統不推算期限。</p>}
      <label>操作原因<textarea required value={reason} maxLength={1000} rows={3} onChange={(event) => edit({ reason: event.target.value })} /></label>
      <button type="submit" disabled={!action || !reason.trim() || !etag || needsSelection || overdue}>確認送出</button>
    </fieldset>}
    {busy && <p role="status">處理中…</p>}
    {pending?.error && <>
      {canReplay && <button type="button" disabled={busy} onClick={() => void send(pending)}>重送原操作</button>}
      {" "}
      <button type="button" disabled={busy} onClick={onRefresh}>查看原筆目前狀態</button>
    </>}
  </form>;
}
