import { useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useDraft } from "../../shell/drafts";
import { addDays, idempotencyKey, taipeiTime } from "../../shell/runtime";
import { CaseDecision, getCaseWithClosure } from "../service_cases/CaseDetail";
import { M13ApiError } from "../service_cases/api";
import type { CaseState, InteractionDirection, ServiceResponse } from "../service_cases/types";
import { ServiceWorkspaceApi, type PagePosition, type ServiceWorkspaceCase } from "./api";
import { CaseContext, citable, type CaseAction } from "./CaseContext";
import { CHANNELS, SERVICE_ORIGINS } from "./CaseIntake";
import { ServiceCostEvidence } from "./ServiceCostEvidence";

type Command =
  | { action: "add_case_interaction" | "escalate_service_case" | "assign_service_case" | "record_service_fulfillment" | "draft_service_response" }
  | { action: CaseAction }
  | { action: "correct_fulfillment_time"; fulfillmentId: string }
  | { action: "approve_service_response_draft"; draftId: string; draftVersion: number; text: string }
  | { action: "send_service_response"; approvalVersion: number };
type Execute = (command: Command, body: Record<string, unknown>) => void;
type Original = Readonly<Command & {
  caseId: string; tenantId: string; customerId: string | null; version: number; etag: string;
  key: string; body: Readonly<Record<string, unknown>>;
}>;
type Pending = { phase: "sending" } | { phase: "unknown"; request: Original; refused?: number };
type Snapshot = {
  observed?: Pending;
  caseRow: Awaited<ReturnType<typeof getCaseWithClosure>>;
  contacts: Awaited<ReturnType<ServiceWorkspaceApi["interactions"]>>;
  workflow: Awaited<ReturnType<ServiceWorkspaceApi["workflow"]>>;
  fulfillments: Awaited<ReturnType<ServiceWorkspaceApi["fulfillments"]>>;
};
type Pager = { position: PagePosition; first: () => void; next: (cursor: string, asOf: string) => void };

// App memoizes authorizedFetch per login. Only unresolved commands survive leaving the work tab.
type Result = { error?: string; reload?: boolean; notice?: string };
type Session = {
  id: number;
  pending: Map<string, Pending>;
  listeners: Set<(id: string, result: Result) => void>;
};
const sessions = new WeakMap<typeof fetch, Session>();
let nextSession = 0;

const ACTIONS = {
  add_case_interaction: "附加互動", escalate_service_case: "交接原案件", assign_service_case: "指派承辦人",
  record_service_fulfillment: "記錄實際履約", draft_service_response: "建立草稿",
  approve_service_response_draft: "記錄覆核", send_service_response: "排程已核准回覆",
  save_case_progress: "儲存處理", return_service_case: "退回處理", link_original_case: "併入原案",
  request_case_research: "送研究確認", correct_fulfillment_time: "校正工時",
};

function workspaceFetch(fetcher: typeof fetch): typeof fetch {
  return async (input, init) => {
    const writing = init?.method === "POST";
    const response = await fetcher(input, writing ? init : { ...init, cache: "no-store" });
    // Both clients otherwise expose only the problem body's status, which a gateway can contradict.
    if (writing && (response.status === 408 || response.status >= 500)) throw new Error("結果尚未確認");
    return response;
  };
}

function send(api: ServiceWorkspaceApi, request: Original) {
  const { caseId, etag, body, key } = request;
  switch (request.action) {
    case "add_case_interaction": return api.cases.addInteraction(caseId, etag, body, key);
    case "escalate_service_case": return api.cases.escalateCase(caseId, etag, body, key);
    case "assign_service_case": return api.cases.assignCase(caseId, etag, body, key);
    case "record_service_fulfillment": return api.recordFulfillment(caseId, etag, body, key);
    case "draft_service_response": return api.cases.draftResponse(caseId, etag, body, key);
    case "approve_service_response_draft": return api.cases.approveDraft(request.draftId, `"${request.draftVersion}"`, body, key);
    case "send_service_response": return api.cases.sendResponse(caseId, etag, body, key);
    case "save_case_progress": return api.caseCommand(caseId, "progress", etag, body, key);
    case "return_service_case": return api.caseCommand(caseId, "returns", etag, body, key);
    case "link_original_case": return api.caseCommand(caseId, "original-case", etag, body, key);
    case "request_case_research": return api.caseCommand(caseId, "research-requests", etag, body, key);
    case "correct_fulfillment_time":
      return api.caseCommand(caseId, `fulfillments/${encodeURIComponent(request.fulfillmentId)}/corrections`, etag, body, key);
  }
}

function replayBlock(pending: Pending, snapshot: Snapshot) {
  if (pending.phase !== "unknown" || snapshot.observed !== pending) return "請先重讀原案件，核對版本及操作權限。";
  const { request } = pending;
  const { caseRow, workflow } = snapshot;
  const item: ServiceWorkspaceCase = caseRow.value;
  if (item.id !== request.caseId || item.tenant_id !== request.tenantId || item.customer_id !== request.customerId)
    return "案件歸屬已變更，請洽主管核對原案，勿重送。";
  if (caseRow.etag !== request.etag)
    return `原案 v${request.version}，目前 v${item.version}。請核對案件歷程及原筆紀錄，勿重送。`;
  if (request.action === "approve_service_response_draft") {
    const row = workflow.items.find(entry => entry.id === request.draftId);
    const draft = row && "record_type" in row && row.record_type === "draft" && row.draft;
    if (!draft || draft.id !== request.draftId || draft.case_id !== request.caseId || draft.tenant_id !== request.tenantId
        || draft.version !== request.draftVersion || draft.text !== request.text
        || !draft.allowed_actions.includes(request.action))
      return "無法確認原草稿版本或覆核權限，請核對原草稿與覆核紀錄，勿重送。";
  } else if (request.action === "correct_fulfillment_time") {
    const row = snapshot.fulfillments.items.find(entry => entry.id === request.fulfillmentId);
    if (!row?.allowed_actions.includes(request.action))
      return "無法確認原履約紀錄或校正權限，請核對原筆紀錄與執行人，勿重送。";
  } else if (!item.allowed_actions.includes(request.action)) {
    return "目前沒有原操作權限，請洽主管核對權限及原筆紀錄，勿重送。";
  }
  if (item.category === "complaint" || item.category === "research_question") {
    const target = request.body.assignee_id ?? request.body.target_actor_id;
    if (target && !item.eligible_handlers?.some(handler => handler.actor_id === target))
      return "原承辦人已不在合資格名單，請洽主管核對資格及交接紀錄，勿重送。";
  }
  if (request.action === "send_service_response") {
    const row = workflow.items.find(entry => entry.id === request.body.approval_id);
    const approval = row && "record_type" in row && row.record_type === "approval" && row.approval;
    if (!approval || approval.id !== request.body.approval_id || approval.tenant_id !== request.tenantId
        || approval.version !== request.approvalVersion || approval.approval_mode !== request.body.approval_mode
        || approval.template_version !== request.body.template_version
        || approval.decision !== "approve" || approval.draft_id !== request.body.draft_id
        || approval.draft_content_sha256 !== request.body.draft_content_sha256 || approval.valid_until !== request.body.valid_until)
      return "無法確認原核准紀錄，請核對原草稿與通路回執，勿重送。";
  }
  if (request.action === "approve_service_response_draft" || request.action === "send_service_response") {
    if (!(Date.parse(String(request.body.valid_until)) > Date.now()))
      return "原請求已逾有效期限，請核對覆核紀錄與回執，勿重送。";
    const draftId = request.action === "approve_service_response_draft" ? request.draftId : request.body.draft_id;
    const publications = citable(item, draftPublication(workflow, draftId));
    if (JSON.stringify(publications) !== JSON.stringify(request.body.publication_reference_ids))
      return "案件引用已變更，請核對原發布版本與覆核紀錄，勿重送。";
  }
  if (pending.refused === 412) return "重送遭拒，原版本已失效。請洽主管核對案件歷程與原筆紀錄，勿重送。";
  if (pending.refused === 401 || pending.refused === 403 || pending.refused === 404)
    return "重送遭拒，請洽主管核對原筆紀錄與操作權限，勿重送。";
  return "";
}

function draftPublication(workflow: Snapshot["workflow"], id: unknown) {
  const row = workflow.items.find(entry => entry.id === id);
  return row && "record_type" in row && row.record_type === "draft" ? row.draft.publication_id : undefined;
}

const OUTCOME = {
  research_explained: "已說明核准研究",
  review_completed: "已完成回顧",
  request_addressed: "已處理服務需求",
  follow_up_required: "需後續處理",
};

const CASE_STATE: Record<CaseState, string> = {
  new: "新受理", triaged: "已分流", assigned: "已指派", waiting_customer: "待客戶回覆",
  waiting_internal: "待內部處理", resolved: "已結案", closed: "已關閉", reopened: "已重開",
};

const DIRECTION: Record<InteractionDirection, string> = {
  inbound: "客戶來訊", outbound: "對客發送", internal: "內部筆記",
};

const DELIVERY = {
  queued: "已排程", accepted: "通路已接受", sent: "已送出", delivered: "已送達",
  failed: "送出失敗", unknown: "結果待查", cancelled: "已取消", expired: "已過期",
};

type Edits = Record<string, Record<string, string>>;

// Keep unsent controls above the loading/error branches. Only opted-in forms
// participate, and workflow rows must still refer to the same review target.
function useWorkspaceDrafts(key: string, snapshot: Snapshot | null) {
  const [saved, save] = useDraft(key);
  const fieldset = useRef<HTMLFieldSetElement>(null);
  const item = snapshot?.caseRow.value;
  const owner = JSON.stringify([item?.tenant_id, item?.customer_id, item?.id]);
  const edits = useMemo<Edits>(() => {
    const stored = saved && JSON.parse(saved);
    return stored && stored.owner === owner ? stored.edits : {};
  }, [saved, owner]);

  function capture(submitted?: string, changed?: HTMLFormElement) {
    if (!fieldset.current || fieldset.current.disabled) return;
    const next = { ...edits };
    const forms = changed ? [changed] : fieldset.current.querySelectorAll<HTMLFormElement>("form[data-draft]");
    for (const form of forms) {
      const purpose = form.dataset.draft!;
      delete next[purpose];
      if (purpose === submitted) continue;
      const values: Record<string, string> = {};
      for (const [name, value] of new FormData(form)) {
        const control = form.elements.namedItem(name) as HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
        const initial = "options" in control ? control.dataset.initial ?? control.options[0]?.value : control.defaultValue;
        if (typeof value === "string" && value !== initial) values[name] = value;
      }
      if (Object.keys(values).length) next[purpose] = values;
    }
    save(Object.keys(next).length ? JSON.stringify({ owner, edits: next }) : "");
  }

  useLayoutEffect(() => {
    // Restore once per read. Never overwrite a live edit on a keystroke.
    if (!snapshot || !fieldset.current) return;
    for (const form of fieldset.current.querySelectorAll<HTMLFormElement>("form[data-draft]")) {
      for (const [name, value] of Object.entries(edits[form.dataset.draft!] ?? {})) {
        const control = form.elements.namedItem(name);
        if (control && "value" in control) control.value = value;
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [snapshot]);
  function onChange(event: FormEvent<HTMLFieldSetElement>) {
    const form = (event.target as Element).closest<HTMLFormElement>("form[data-draft]");
    if (form) capture(undefined, form);
  }
  return { fieldset, capture, edits, onChange };
}

function usePager(beforePage: () => void): Pager {
  const [position, setPosition] = useState<PagePosition>({});
  function move(next: PagePosition) {
    beforePage();
    setPosition(next);
  }
  return { position, first: () => move({}), next: (cursor, asOf) => move({ cursor, asOf }) };
}

function TimelinePaging({ label, next, asOf, pager }: { label: string; next: string | null; asOf: string; pager: Pager }) {
  return <nav aria-label={label} className="ux-service-actions">
    {pager.position.cursor && <button onClick={pager.first}>回首頁</button>}
    {next && <button onClick={() => pager.next(next, asOf)}>下一頁</button>}
  </nav>;
}

function formReader(event: FormEvent<HTMLFormElement>) {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  return (field: string) => String(form.get(field) ?? "").trim();
}

function toUtc(local: string) { return new Date(local).toISOString(); }

function readable(error: unknown, interrupted = "作業失敗，請重試。") {
  if (error instanceof M13ApiError && error.problem.status === 412) return "案件已更新，請核對新版本後再送出。";
  // The browser words a lost connection or a cut-off body in its own language.
  if (error instanceof TypeError || error instanceof SyntaxError) return interrupted;
  return error instanceof Error && error.message ? error.message : interrupted;
}

async function hashText(text: string) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

type WorkbenchProps = { caseId: string; fetcher: typeof fetch };

export function ServiceFulfillmentWorkbench(props: WorkbenchProps) {
  let session = sessions.get(props.fetcher);
  if (!session) {
    session = { id: ++nextSession, pending: new Map(), listeners: new Set() };
    sessions.set(props.fetcher, session);
  }
  // Changing case or login discards the view, form values, pagination and prior results together.
  return <CaseWorkbench key={session.id + ":" + props.caseId} {...props} session={session} />;
}

function CaseWorkbench({ caseId, fetcher, session }: WorkbenchProps & { session: Session }) {
  const transport = useMemo(() => workspaceFetch(fetcher), [fetcher]);
  const api = useMemo(() => new ServiceWorkspaceApi(transport), [transport]);
  const [revision, setRevision] = useState(0);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const drafts = useWorkspaceDrafts(`service:${session.id}:${caseId}`, snapshot);
  const contactPager = usePager(drafts.capture);
  const workflowPager = usePager(drafts.capture);
  const fulfillmentPager = usePager(drafts.capture);
  const [loadError, setLoadError] = useState("");
  const [result, setResult] = useState<Result>({});
  const [pending, setPending] = useState(() => session.pending.get(caseId));
  const positions = [contactPager.position, workflowPager.position, fulfillmentPager.position] as const;

  function refresh() {
    setSnapshot(null);
    setRevision(value => value + 1);
  }

  // A response may land after unmount or after another reader has opened this same case.
  useLayoutEffect(() => {
    function receive(id: string, outcome: Result) {
      if (id !== caseId) return;
      setPending(session.pending.get(id));
      setResult(outcome);
      if (outcome.reload) refresh();
    }
    session.listeners.add(receive);
    return () => { session.listeners.delete(receive); };
  }, [session, caseId]);

  function update(attempt?: Pending, outcome: Result = {}) {
    if (attempt) session.pending.set(caseId, attempt);
    else session.pending.delete(caseId);
    session.listeners.forEach(receive => receive(caseId, outcome));
  }

  useEffect(() => {
    let active = true;
    // A GET begun before the last uncertain outcome cannot authorize a replay.
    const observed = session.pending.get(caseId);
    setLoadError("");
    setSnapshot(null);
    Promise.all([getCaseWithClosure(transport, caseId), api.interactions(caseId, positions[0]), api.workflow(caseId, positions[1]), api.fulfillments(caseId, positions[2])])
      .then(([caseRow, contacts, workflow, fulfillments]) => {
        if (!active) return;
        // A malformed string also has .includes(), but cannot establish permission.
        if (!Array.isArray(caseRow.value.allowed_actions) || workflow.items.some(entry =>
          "record_type" in entry && entry.record_type === "draft" && !Array.isArray(entry.draft?.allowed_actions))
            || fulfillments.items.some(row => !Array.isArray(row.allowed_actions))) {
          setLoadError("無法確認操作權限，請重新整理。");
          return;
        }
        setSnapshot({ observed, caseRow, contacts, workflow, fulfillments });
      }, (error: unknown) => {
        if (active) setLoadError(readable(error, "原案未完整載入，無法確認原問題與前次承諾。未送出的內容仍會保留。"));
      });
    return () => { active = false; };
    // The position objects are stable until their own timeline is changed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, transport, caseId, session, revision, ...positions]);

  if (loadError) return <p role="alert">{pending ? "原請求結果尚未確認，請確認查閱權限後重新整理。" : loadError} <button onClick={refresh}>重新整理</button></p>;
  if (!snapshot) return <p role="status">正在載入案件及證據…</p>;
  const { caseRow, contacts, workflow, fulfillments } = snapshot;
  const item: ServiceWorkspaceCase = caseRow.value;
  const blocked = pending && replayBlock(pending, snapshot);

  async function execute(request: Original, retry: boolean) {
    try {
      await send(api, request);
      update(undefined, { notice: "作業已記錄。", reload: true });
    } catch (failure) {
      const status = failure instanceof M13ApiError ? failure.problem.status : undefined;
      if (status && status >= 400 && status < 500 && status !== 408) {
        const reload = [401, 403, 404, 412].includes(status);
        if (!retry) {
          update(undefined, { error: readable(failure), reload });
          return;
        }
        // A refused retry alone cannot settle the original, possibly committed POST.
        update({ phase: "unknown", request, refused: status }, {
          error: reload ? undefined : "重送遭拒，請核對原筆紀錄與權限。", reload,
        });
        return;
      }
      update({ phase: "unknown", request });
    }
  }

  const act = (action: CaseAction, body: Record<string, unknown>) => run({ action }, body);
  const run: Execute = async (command, body) => {
    if (session.pending.has(caseId)) return;
    // From here the original request belongs exclusively to session.pending.
    drafts.capture(command.action === "approve_service_response_draft"
      ? reviewKey(command.draftId, command.draftVersion)
      : command.action === "send_service_response" ? dispatchKey(workflow)
      : command.action === "correct_fulfillment_time" ? correctionKey(command.fulfillmentId) : command.action);
    update({ phase: "sending" });
    if (command.action === "approve_service_response_draft") {
      try {
        body = { ...body, draft_content_sha256: await hashText(command.text) };
      } catch {
        update(undefined, { error: "無法核對草稿內容，尚未送出覆核。" });
        return;
      }
    }
    await execute(Object.freeze({
      ...command, caseId, tenantId: item.tenant_id, customerId: item.customer_id, version: item.version,
      etag: caseRow.etag, key: idempotencyKey("service_workspace"), body: Object.freeze(body),
    }), false);
  };

  function retry(attempt: Pending, current: Snapshot) {
    if (attempt.phase !== "unknown" || session.pending.get(caseId) !== attempt || replayBlock(attempt, current)) return;
    update({ phase: "sending" });
    void execute(attempt.request, true);
  }

  return <div className="ux-service-stack">
    <header>
      <h2>{item.subject}</h2>
      <p>{item.work_queue === "advisory" ? "顧問服務" : "行政客服與申訴"}・{item.service_origin && `${SERVICE_ORIGINS[item.service_origin]}・`}{CASE_STATE[item.state]}</p>
      <p>承辦人 {item.assignee_id ?? "未指派"}・首次回應期限 {taipeiTime(item.first_response_due_at)}</p>
      {item.linked_contract_id && <p>關聯契約 {item.linked_contract_id}</p>}
      {item.handoff_queue && <p>交接佇列 {queueLabel(item.handoff_queue)}</p>}
      {item.handoff_context_asset_id && <p>交接證據 {item.handoff_context_asset_id}</p>}
    </header>
    {result.notice && <p role="status">{result.notice}</p>}
    {result.error && <p role="alert">{result.error}</p>}
    {pending?.phase === "sending" && <p role="status">作業送出中，請勿重複送出。</p>}
    {pending?.phase === "unknown" && <aside role="alert">
      <p>{ACTIONS[pending.request.action]}（原案 v{pending.request.version}）結果尚未確認。
        {blocked || "版本及權限已核對，僅可沿用原請求重送。"}</p>
      <div className="ux-service-actions">
        <button onClick={refresh}>重讀原案件</button>
        {!blocked && <button onClick={() => retry(pending, snapshot)}>重送原請求</button>}
      </div>
    </aside>}
    <fieldset ref={drafts.fieldset} onChange={drafts.onChange} className="ux-service-stack ux-service-fieldset" disabled={!!pending}>
      <CaseContext item={item} edits={drafts.edits} run={act} />
      <section className="panel ux-service-stack">
        <h3>跨通路受理</h3>
        {contacts.items.length > 0 ? <ul className="ux-service-channels">
          {contacts.items.map((row) => <li key={row.id}>
            <strong>{DIRECTION[row.direction]}</strong>・{CHANNELS[row.channel]}・{taipeiTime(row.occurred_at)}
            <p>{row.summary}</p>
          </li>)}
        </ul> : <p>目前沒有附加互動。</p>}
        <TimelinePaging label="互動分頁" next={contacts.next_cursor} asOf={contacts.as_of} pager={contactPager} />
        {item.allowed_actions.includes("add_case_interaction") && <InteractionForm initial={drafts.edits.add_case_interaction} submit={(body) => run({ action: "add_case_interaction" }, body)} />}
      </section>
      <CaseHandoff item={item}
        escalate={(body) => run({ action: "escalate_service_case" }, body)}
        assign={(body) => run({ action: "assign_service_case" }, body)} />
      <section className="panel ux-service-stack">
        <h3>實際履約</h3>
        {fulfillments.items.length ? <ol>{fulfillments.items.map((row) => <li key={row.id}>
          <strong>{OUTCOME[row.outcome]}</strong>・{row.minutes_spent} 分鐘・{taipeiTime(row.occurred_at)}
          {row.superseded_by && "・已由校正後紀錄取代，不計入成本"}
          <p>{row.outcome_summary}</p>
          {row.source_minutes != null && <p>來源紀錄 {row.source_minutes} 分鐘{row.correction_reason && `・校正理由：${row.correction_reason}`}</p>}
          {row.allowed_actions.includes("correct_fulfillment_time")
            && <CorrectionForm key={row.id} minutes={row.minutes_spent} id={row.id}
              submit={(body) => run({ action: "correct_fulfillment_time", fulfillmentId: row.id }, body)} />}
          <p>{row.contract_service_id ? `契約服務 ${row.contract_service_id}` : "行政客服工時，不使用契約服務次數"}{row.report_version_id && `・研究版本 ${row.report_version_id}`}</p>
        </li>)}</ol> : <p>尚無履約紀錄。</p>}
        <TimelinePaging label="履約分頁" next={fulfillments.next_cursor} asOf={fulfillments.as_of} pager={fulfillmentPager} />
        {item.allowed_actions.includes("record_service_fulfillment") && <FulfillmentForm item={item} initial={drafts.edits.record_service_fulfillment}
          submit={(body) => run({ action: "record_service_fulfillment" }, body)} />}
      </section>
      <ServiceCostEvidence api={api} serviceCase={item} />
      <ResponseFlow api={api} item={item}
        workflow={workflow} pager={workflowPager} run={run} />
      <CaseDecision key={item.id + item.version} item={item} closure={caseRow.closure}
        fetcher={fetcher} onReload={refresh} disabled={!!pending} />
    </fieldset>
  </div>;
}

function queueLabel(queue: string) {
  return { analyst: "合資格分析師", finance: "財會", compliance: "獨立法遵／申訴", technical: "資訊", service_supervisor: "客服主管" }[queue] ?? queue;
}

function InteractionForm({ initial, submit }: { initial?: Record<string, string>; submit: (body: Record<string, unknown>) => void }) {
  const [channel, setChannel] = useState(initial?.channel ?? "web");
  const [direction, setDirection] = useState(initial?.direction ?? "inbound");
  return <form data-draft="add_case_interaction" className="ux-service-form" onSubmit={(event) => {
    const value = formReader(event);
    submit({
      channel, direction, occurred_at: toUtc(value("occurred")),
      content_asset_id: value("asset"), summary: value("summary"),
      ...(value("external") ? { external_message_id: value("external") } : {}),
      ...(value("consent") ? { recording_consent_evidence_id: value("consent") } : {}),
    });
  }}>
    <label>沿用本案的通路<select name="channel" value={channel} onChange={(event) => setChannel(event.target.value)}>
      {Object.entries(CHANNELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select></label>
    <label>摘要可見範圍<select name="direction" value={direction} onChange={(event) => setDirection(event.target.value)}>
      <option value="inbound">客戶可見的來訊摘要</option><option value="internal">內部筆記</option>
    </select></label>
    <label>互動時間（本地）<input name="occurred" type="datetime-local" required /></label>
    <label>原始證據 ID<input name="asset" required /></label>
    {direction === "inbound" && <label>已驗證外部訊息 ID（選填）<input name="external" maxLength={200} /></label>}
    {(channel === "phone" || channel === "onsite") && <label>同意證據 ID<input name="consent" required /></label>}
    <label>{direction === "internal" ? "內部筆記" : "對客摘要"}<textarea name="summary" maxLength={4000} required /></label>
    <button type="submit">附加於原案件</button>
  </form>;
}

function CaseHandoff({ item, escalate, assign }: {
  item: ServiceWorkspaceCase; escalate: (body: Record<string, unknown>) => void; assign: (body: Record<string, unknown>) => void;
}) {
  const specialist = item.category === "research_question" || item.category === "complaint";
  const queues = item.category === "research_question" ? ["analyst"] : item.category === "complaint"
    ? ["compliance", "service_supervisor"] : ["service_supervisor", "finance", "technical", "compliance"];
  const canEscalate = item.allowed_actions.includes("escalate_service_case");
  const canAssign = item.allowed_actions.includes("assign_service_case");
  if (!canEscalate && !canAssign) return null;
  return <section className="panel ux-service-stack">
    <h3>原案件交接</h3>
    {canEscalate && <form data-draft="escalate_service_case" className="ux-service-form" onSubmit={(event) => {
      const value = formReader(event);
      escalate({
        target_queue: value("queue"), reason_code: value("reason"), due_at: toUtc(value("due")),
        minimum_necessary_context_asset_id: value("context"), ...(value("handler") ? { target_actor_id: value("handler") } : {}),
      });
    }}>
      <label>交接佇列<select name="queue">{queues.map((queue) => <option key={queue} value={queue}>{queueLabel(queue)}</option>)}</select></label>
      {specialist && <label>指派合資格承辦<select name="handler">
        <option value="">先交佇列，待指派</option>
        {item.eligible_handlers?.map((handler) => <option key={handler.actor_id} value={handler.actor_id}>{handler.label}</option>)}
      </select></label>}
      <label>交接理由<input name="reason" maxLength={80} required /></label>
      <label>處理期限（本地）<input name="due" type="datetime-local" required /></label>
      <label>必要案情證據 ID<input name="context" required /></label>
      <button type="submit">交接原案件</button>
    </form>}
    {canAssign && (!specialist || item.handoff_queue) && <form data-draft="assign_service_case" className="ux-service-form" onSubmit={(event) => {
      const value = formReader(event);
      assign({ assignee_id: value("handler"), reason_code: value("reason") });
    }}>
      {specialist ? <label>佇列承辦人<select name="handler" required>
        <option value="">選擇合資格承辦</option>
        {item.eligible_handlers?.map((handler) => <option key={handler.actor_id} value={handler.actor_id}>{handler.label}</option>)}
      </select></label> : <label>承辦人 ID<input name="handler" required /></label>}
      <label>指派理由<input name="reason" maxLength={80} required /></label>
      <button type="submit">核對並指派</button>
    </form>}
  </section>;
}

function FulfillmentForm({ item, initial, submit }: { initial?: Record<string, string>; item: ServiceWorkspaceCase; submit: (body: Record<string, unknown>) => void }) {
  const defaultOutcome = item.category === "research_question" ? "research_explained" : "request_addressed";
  const [outcome, setOutcome] = useState<keyof typeof OUTCOME>(() => {
    const saved = initial?.outcome;
    return saved && Object.hasOwn(OUTCOME, saved) && saved !== "research_explained"
      ? saved as keyof typeof OUTCOME : defaultOutcome;
  });
  const sessions = item.context?.work_sessions;
  const [source, setSource] = useState(initial?.source ?? "");
  // The input stays uncontrolled like every other draft field. This only decides whether a reason is needed.
  const [typed, setTyped] = useState(initial?.minutes ?? "");
  const session = sessions?.find((row) => row.source_id === source && !row.recorded);
  const corrected = !!session && !!typed && Number(typed) !== session.minutes;
  return <form data-draft="record_service_fulfillment" className="ux-service-form" onSubmit={(event) => {
    const value = formReader(event);
    submit({
      occurred_at: session ? session.occurred_at : toUtc(value("occurred")), minutes_spent: Number(value("minutes")), outcome,
      outcome_summary: value("summary"), publication_id: value("publication") || null, contract_service_id: value("service") || null,
      ...(session ? { work_source_id: session.source_id, ...(corrected ? { time_correction_reason: value("correction") } : {}) } : {}),
    });
  }}>
    {sessions === null && <p role="status">通話或會議工時來源暫時讀不到。可稍後重讀，或依實際投入填寫。</p>}
    {!!sessions?.some((row) => !row.recorded) && <label>帶入通話或會議紀錄<select name="source" value={source} onChange={(event) => {
      setSource(event.target.value);
      setTyped("");
    }}>
      <option value="">不使用紀錄，自行填寫</option>
      {sessions.filter((row) => !row.recorded).map((row) =>
        <option key={row.source_id} value={row.source_id}>{row.minutes} 分鐘・{taipeiTime(row.occurred_at)}</option>)}
    </select></label>}
    {session ? <p>實際時間 {taipeiTime(session.occurred_at)}（來源紀錄）</p>
      : <label>實際完成時間（本地）<input name="occurred" type="datetime-local" required /></label>}
    <label>實際分鐘數<input key={source} name="minutes" type="number" min={1} max={1440} step={1} required
      defaultValue={session?.minutes} onChange={(event) => setTyped(event.target.value)} /></label>
    {corrected && <label>與來源不同的理由<input name="correction" maxLength={400} required /></label>}
    <label>服務成果<select name="outcome" data-initial={defaultOutcome} value={outcome} onChange={(event) => setOutcome(event.target.value as keyof typeof OUTCOME)}>
      {Object.entries(OUTCOME).filter(([key]) => key !== "research_explained" || item.category === "research_question")
        .filter(([key]) => key !== "review_completed" || item.work_queue !== "support")
        .map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select></label>
    {item.work_queue === "support" ? <p>行政客服只計入本案實際投入，不扣契約服務次數。</p>
      : <label>契約服務列 ID（選填）<input name="service" defaultValue={item.contract_service_id ?? ""} /></label>}
    <label>核准發布 ID<input name="publication" defaultValue={item.linked_publication_id ?? ""} required={outcome === "research_explained"} /></label>
    <label>成果摘要<textarea name="summary" maxLength={2000} required /></label>
    <button type="submit">記錄實際履約</button>
  </form>;
}

function CorrectionForm({ id, minutes, submit }: { id: string; minutes: number; submit: (body: Record<string, unknown>) => void }) {
  return <details><summary>校正工時</summary>
    <form data-draft={correctionKey(id)} className="ux-service-form" onSubmit={(event) => {
      const value = formReader(event);
      submit({ minutes_spent: Number(value("minutes")), reason: value("reason") });
    }}>
      <label>正確分鐘數（原 {minutes}）<input name="minutes" type="number" min={1} max={1440} step={1} required /></label>
      <label>校正理由<input name="reason" maxLength={400} required /></label>
      <button type="submit">送出校正，保留原值</button>
    </form>
  </details>;
}

function correctionKey(id: string) {
  return `correct:${id}`;
}

function reviewKey(id: string, version: number) {
  return JSON.stringify(["review", id, version]);
}

function approvedRows(workflow: Snapshot["workflow"]) {
  return workflow.items.flatMap(entry =>
    "record_type" in entry && entry.record_type === "approval" && entry.approval.decision === "approve" ? [entry.approval] : []);
}

function dispatchKey(workflow: Snapshot["workflow"]) {
  return JSON.stringify(["dispatch", ...approvedRows(workflow).map(row => [row.id, row.version])]);
}

function ResponseFlow({ api, item, workflow, pager, run }: {
  api: ServiceWorkspaceApi; item: ServiceWorkspaceCase;
  workflow: Snapshot["workflow"]; pager: Pager; run: Execute;
}) {
  const [lookup, setLookup] = useState<
    | { status: "pending"; id: string }
    | { status: "ready"; receipt: ServiceResponse }
    | { status: "failed"; id: string; message: string }
    | null
  >(null);
  const latest = useRef(0);
  // CaseWorkbench remounts on case or login change. Invalidate outstanding reads on teardown.
  useLayoutEffect(() => () => { latest.current++; }, []);

  async function lookupReceipt(id: string) {
    const request = ++latest.current;
    setLookup({ status: "pending", id });
    try {
      const { value } = await api.cases.getResponse(id);
      if (request !== latest.current) return;
      if (value.id !== id || value.case_id !== item.id || value.tenant_id !== item.tenant_id) {
        setLookup({ status: "failed", id, message: "回執與目前案件或回覆不符，請重新查閱。" });
        return;
      }
      setLookup({ status: "ready", receipt: value });
    } catch (failure) {
      if (request === latest.current) setLookup({ status: "failed", id, message: readable(failure, "回執未能載入，請重新查閱。") });
    }
  }

  const receipt = lookup?.status === "ready" ? lookup.receipt : null;
  const drafts = workflow.items.flatMap((entry) => "record_type" in entry && entry.record_type === "draft" ? [entry.draft] : []);
  const approvals = approvedRows(workflow);
  const responses = workflow.items.flatMap((entry) => "record_type" in entry && entry.record_type === "response" ? [entry.response] : []);
  const cited = (draftId: string) => Object.freeze(citable(item, draftPublication(workflow, draftId)));
  const specialist = item.category === "research_question" || item.category === "complaint";
  const [advice, setAdvice] = useState(false);
  const canSend = item.allowed_actions.includes("send_service_response");
  return <section className="panel ux-service-stack">
    <h3>回覆草稿、覆核與回執</h3>
    {item.allowed_actions.includes("draft_service_response") && <form data-draft="draft_service_response" className="ux-service-form" onSubmit={(event) => {
      const value = formReader(event);
      const body = {
        knowledge_version: value("kb_version"), approved_source_refs: Object.freeze(value("refs").split(/[\s,]+/).filter(Boolean)),
        intent: value("intent"), requested_tone: "professional", model_policy_version: "local-drafting-v1",
        ...(value("text") ? {
          text: value("text"), ...(value("publication") ? { publication_id: value("publication") } : {}),
          ...(advice ? { contains_new_advice: true } : {}),
        } : {}),
      };
      run({ action: "draft_service_response" }, body);
    }}>
      <label>知識版本<input name="kb_version" defaultValue="kb-2026.11" maxLength={80} required /></label>
      <label>核准來源 ID（用空白或逗號分隔）<input name="refs" required /></label>
      <label>回覆用途<select name="intent">
        <option value="status">案件狀態</option><option value="procedure">作業流程</option>
        <option value="billing_explanation">帳務說明</option><option value="approved_report_explanation">已核准研究說明</option>
      </select></label>
      <label>自行撰寫的回覆（{specialist ? "限指派的合資格承辦" : "選填，未填時由核准知識起草"}）<textarea name="text" maxLength={8000} /></label>
      {item.category === "research_question" && <>
        <label>所依據的正式研究發布 ID<input name="publication" defaultValue={citable(item)[0] ?? ""} /></label>
        <label><input type="checkbox" checked={advice} onChange={(event) => setAdvice(event.target.checked)} />內容包含新的個別投資建議</label>
        {advice && <p role="status">新的個別建議不能直接送客戶。草稿只供留存，請另送研究確認。</p>}
      </>}
      <button type="submit">建立草稿</button>
    </form>}
    {drafts.length > 0 && <ul>{drafts.map((draft) => <li key={draft.id}>
      <strong>草稿 {draft.id}</strong>
      <p>{draft.text ?? "需要合資格人工處理。"}</p>
      {draft.contains_new_investment_judgment && draft.text && <p role="status">含新的個別建議，需研究確認，不能核准或送出。</p>}
      {draft.publication_id && <p>引用研究 {draft.publication_id}</p>}
      {draft.allowed_actions.includes("approve_service_response_draft") && <form data-draft={reviewKey(draft.id, draft.version)} className="ux-service-form" onSubmit={(event) => {
        const value = formReader(event);
        const decision = value("decision");
        const reason = value("reason");
        if (draft.text === null) return;
        const text = draft.text;
        const expiry = addDays(1);
        run({ action: "approve_service_response_draft", draftId: draft.id, draftVersion: draft.version, text }, {
          decision,
          approval_mode: "human_reviewed", template_version: "manual", policy_version: "synthetic-m13-service-v1",
          reason_code: reason, publication_reference_ids: cited(draft.id), valid_until: expiry,
        });
      }}>
        <label>覆核結果<select name="decision"><option value="approve">核准</option><option value="reject">退回</option></select></label>
        <label>覆核理由<input name="reason" maxLength={80} required /></label>
        <button type="submit">記錄覆核</button>
      </form>}
    </li>)}</ul>}
    {canSend && !!approvals.length && <form data-draft={dispatchKey(workflow)} className="ux-service-form" onSubmit={(event) => {
      const value = formReader(event);
      const approval = approvals.find((row) => row.id === value("approval"));
      if (!approval) return;
      const body = {
        draft_id: approval.draft_id, draft_content_sha256: approval.draft_content_sha256,
        approval_mode: approval.approval_mode, approval_id: approval.id, template_version: approval.template_version,
        channel_binding_id: value("binding"), channel: value("channel"),
        publication_reference_ids: cited(approval.draft_id), valid_until: approval.valid_until,
      };
      run({ action: "send_service_response", approvalVersion: approval.version }, body);
    }}>
      <label>核准紀錄<select name="approval" required>{approvals.map((row) => <option key={row.id} value={row.id}>草稿 {row.draft_id}</option>)}</select></label>
      <label>通路<select name="channel"><option value="email">電子郵件</option><option value="web">網站</option>
        <option value="line">LINE</option><option value="sms">簡訊</option></select></label>
      <label>已驗證通路綁定 ID<input name="binding" required /></label>
      <button type="submit">排程已核准回覆</button>
    </form>}
    <ul>{responses.map((row) => <li key={row.id}>
      {row.id}・{DELIVERY[row.state]} <button type="button" onClick={() => lookupReceipt(row.id)}>查原回執</button>
    </li>)}</ul>
    {lookup?.status === "pending" && <p role="status">正在查詢回覆 {lookup.id} 的原回執…</p>}
    {receipt && <p role="status">回覆 {receipt.id}・{DELIVERY[receipt.state]}
      {receipt.delivered_at && `・送達時間 ${taipeiTime(receipt.delivered_at)}`}{receipt.read_at && `・讀取時間 ${taipeiTime(receipt.read_at)}`}</p>}
    {lookup?.status === "failed" && <p role="alert">回覆 {lookup.id}：{lookup.message}</p>}
    <TimelinePaging label="回覆分頁" next={workflow.next_cursor} asOf={workflow.as_of} pager={pager} />
  </section>;
}
