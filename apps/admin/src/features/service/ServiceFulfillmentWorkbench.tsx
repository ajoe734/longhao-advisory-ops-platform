import { useEffect, useMemo, useState, type FormEvent } from "react";
import { addDays, idempotencyKey } from "../../shell/runtime";
import { M13ApiError } from "../service_cases/api";
import type { CaseState, InteractionDirection, ServiceResponse } from "../service_cases/types";
import { ServiceWorkspaceApi, type PagePosition, type ServiceWorkspaceCase } from "./api";
import { CHANNELS, SERVICE_ORIGINS } from "./CaseIntake";

type Command = (key: string) => Promise<unknown>;
type Execute = (command: Command) => void;
type Snapshot = {
  caseRow: Awaited<ReturnType<ServiceWorkspaceApi["get"]>>;
  contacts: Awaited<ReturnType<ServiceWorkspaceApi["interactions"]>>;
  workflow: Awaited<ReturnType<ServiceWorkspaceApi["workflow"]>>;
  fulfillments: Awaited<ReturnType<ServiceWorkspaceApi["fulfillments"]>>;
};
type Pending = { key: string; command: Command };
type Pager = { position: PagePosition; first: () => void; next: (cursor: string, asOf: string) => void };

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

function usePager(): Pager {
  const [position, setPosition] = useState<PagePosition>({});
  return { position, first: () => setPosition({}), next: (cursor, asOf) => setPosition({ cursor, asOf }) };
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

function readable(error: unknown) {
  if (error instanceof M13ApiError && error.problem.status === 412) return "案件已更新，請核對新版本後再送出。";
  return error instanceof Error ? error.message : "作業失敗，請重試。";
}

async function hashText(text: string) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function ServiceFulfillmentWorkbench({ caseId, fetcher }: { caseId: string; fetcher: typeof fetch }) {
  const api = useMemo(() => new ServiceWorkspaceApi(fetcher), [fetcher]);
  const contactPager = usePager();
  const workflowPager = usePager();
  const fulfillmentPager = usePager();
  const [revision, setRevision] = useState(0);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [loadError, setLoadError] = useState("");
  const [notice, setNotice] = useState("");
  const [commandError, setCommandError] = useState("");
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const positions = [contactPager.position, workflowPager.position, fulfillmentPager.position] as const;

  useEffect(() => {
    let active = true;
    setLoadError("");
    setSnapshot(null);
    Promise.all([api.get(caseId), api.interactions(caseId, positions[0]), api.workflow(caseId, positions[1]), api.fulfillments(caseId, positions[2])])
      .then(([caseRow, contacts, workflow, fulfillments]) => {
        if (active) setSnapshot({ caseRow, contacts, workflow, fulfillments });
      }, (error: unknown) => { if (active) setLoadError(readable(error)); });
    return () => { active = false; };
    // The position objects are stable until their own timeline is changed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, caseId, revision, ...positions]);

  const refresh = () => setRevision((value) => value + 1);
  const execute = async ({ command, key }: Pending) => {
    setBusy(true);
    setCommandError("");
    setNotice("");
    try {
      await command(key);
      setPending(null);
      setNotice("作業已記錄。");
      refresh();
    } catch (failure) {
      if (failure instanceof M13ApiError && failure.problem.status < 500) {
        setPending(null);
        setCommandError(readable(failure));
        if (failure.problem.status === 412 || failure.problem.status === 403) refresh();
      } else {
        setPending({ command, key });
        setCommandError("結果尚未確認。請重讀案件或沿用原請求重試。");
      }
    } finally {
      setBusy(false);
    }
  };
  const run: Execute = (command) => void execute({ command, key: idempotencyKey("service_workspace") });

  if (loadError) return <p role="alert">{loadError} <button onClick={refresh}>重新整理</button></p>;
  if (!snapshot) return <p role="status">正在載入案件及證據…</p>;
  const { caseRow, contacts, workflow, fulfillments } = snapshot;
  const item = caseRow.value;

  return <div className="ux-service-stack">
    <header>
      <h2>{item.subject}</h2>
      <p>{item.work_queue === "advisory" ? "顧問服務" : "行政客服與申訴"}・{item.service_origin && `${SERVICE_ORIGINS[item.service_origin]}・`}{CASE_STATE[item.state]}</p>
      <p>承辦人 {item.assignee_id ?? "未指派"}・首次回應期限 {item.first_response_due_at}</p>
      {item.linked_contract_id && <p>關聯契約 {item.linked_contract_id}</p>}
      {item.handoff_queue && <p>交接佇列 {queueLabel(item.handoff_queue)}</p>}
      {item.handoff_context_asset_id && <p>交接證據 {item.handoff_context_asset_id}</p>}
    </header>
    {notice && <p role="status">{notice}</p>}
    {commandError && <p role="alert">{commandError}</p>}
    {pending && <div className="ux-service-actions">
      <button disabled={busy} onClick={() => void execute(pending)}>重送原請求</button>
      <button disabled={busy} onClick={() => { setPending(null); refresh(); }}>重讀原案件</button>
    </div>}
    <fieldset className="ux-service-stack ux-service-fieldset" disabled={busy || !!pending}>
      <section className="panel ux-service-stack">
        <h3>跨通路受理</h3>
        {contacts.items.length > 0 ? <ul className="ux-service-channels">
          {contacts.items.map((row) => <li key={row.id}>
            <strong>{DIRECTION[row.direction]}</strong>・{CHANNELS[row.channel]}・{row.occurred_at}
            <p>{row.summary}</p>
          </li>)}
        </ul> : <p>目前沒有附加互動。</p>}
        <TimelinePaging label="互動分頁" next={contacts.next_cursor} asOf={contacts.as_of} pager={contactPager} />
        {item.allowed_actions.includes("add_case_interaction") && <InteractionForm submit={(body) => run((key) => api.cases.addInteraction(caseId, caseRow.etag, body, key))} />}
      </section>
      <CaseHandoff item={item}
        escalate={(body) => run((key) => api.cases.escalateCase(caseId, caseRow.etag, body, key))}
        assign={(body) => run((key) => api.cases.assignCase(caseId, caseRow.etag, body, key))} />
      <section className="panel ux-service-stack">
        <h3>實際履約</h3>
        {fulfillments.items.length ? <ol>{fulfillments.items.map((row) => <li key={row.id}>
          <strong>{OUTCOME[row.outcome]}</strong>・{row.minutes_spent} 分鐘・{row.occurred_at}
          <p>{row.outcome_summary}</p>
          <p>契約服務 {row.contract_service_id}{row.report_version_id && `・研究版本 ${row.report_version_id}`}</p>
        </li>)}</ol> : <p>尚無履約紀錄。</p>}
        <TimelinePaging label="履約分頁" next={fulfillments.next_cursor} asOf={fulfillments.as_of} pager={fulfillmentPager} />
        {item.allowed_actions.includes("record_service_fulfillment") && <FulfillmentForm item={item}
          submit={(body) => run((key) => api.recordFulfillment(caseId, caseRow.etag, body, key))} />}
      </section>
      <ResponseFlow api={api} caseId={caseId} item={item} etag={caseRow.etag}
        workflow={workflow} pager={workflowPager} run={run} />
      {item.allowed_actions.includes("resolve_service_case") && <form className="panel ux-service-form" onSubmit={(event) => {
        const value = formReader(event);
        const body = { resolution_code: value("code"), resolution_summary: value("summary"), customer_notice_evidence_id: value("notice") };
        run((key) => api.cases.resolveCase(caseId, caseRow.etag, body, key));
      }}>
        <h3>結案</h3>
        <label>結案代碼<input name="code" maxLength={80} required /></label>
        <label>處理結果<textarea name="summary" maxLength={4000} required /></label>
        <label>客戶通知證據 ID<input name="notice" required /></label>
        <button type="submit">記錄結案</button>
      </form>}
      {item.allowed_actions.includes("reopen_service_case") && <form className="panel ux-service-form" onSubmit={(event) => {
        const value = formReader(event);
        const body = { reason_code: value("reason") };
        run((key) => api.cases.reopenCase(caseId, caseRow.etag, body, key));
      }}>
        <label>重開原因<input name="reason" maxLength={80} required /></label>
        <button type="submit">重開原案件</button>
      </form>}
    </fieldset>
  </div>;
}

function queueLabel(queue: string) {
  return { analyst: "合資格分析師", finance: "財會", compliance: "獨立法遵／申訴", technical: "資訊", service_supervisor: "客服主管" }[queue] ?? queue;
}

function InteractionForm({ submit }: { submit: (body: Record<string, unknown>) => void }) {
  const [channel, setChannel] = useState("web");
  const [direction, setDirection] = useState("inbound");
  return <form className="ux-service-form" onSubmit={(event) => {
    const value = formReader(event);
    submit({
      channel, direction, occurred_at: toUtc(value("occurred")),
      content_asset_id: value("asset"), summary: value("summary"),
      ...(value("external") ? { external_message_id: value("external") } : {}),
      ...(value("consent") ? { recording_consent_evidence_id: value("consent") } : {}),
    });
  }}>
    <label>沿用本案的通路<select value={channel} onChange={(event) => setChannel(event.target.value)}>
      {Object.entries(CHANNELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select></label>
    <label>摘要可見範圍<select value={direction} onChange={(event) => setDirection(event.target.value)}>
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
    {canEscalate && <form className="ux-service-form" onSubmit={(event) => {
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
    {canAssign && (!specialist || item.handoff_queue) && <form className="ux-service-form" onSubmit={(event) => {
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

function FulfillmentForm({ item, submit }: { item: ServiceWorkspaceCase; submit: (body: Record<string, unknown>) => void }) {
  const [outcome, setOutcome] = useState<keyof typeof OUTCOME>(
    item.category === "research_question" ? "research_explained" : "request_addressed",
  );
  return <form className="ux-service-form" onSubmit={(event) => {
    const value = formReader(event);
    submit({
      occurred_at: toUtc(value("occurred")), minutes_spent: Number(value("minutes")), outcome,
      outcome_summary: value("summary"), publication_id: value("publication") || null, contract_service_id: value("service") || null,
    });
  }}>
    <label>實際完成時間（本地）<input name="occurred" type="datetime-local" required /></label>
    <label>實際分鐘數<input name="minutes" type="number" min={1} max={1440} step={1} required /></label>
    <label>服務成果<select value={outcome} onChange={(event) => setOutcome(event.target.value as keyof typeof OUTCOME)}>
      {Object.entries(OUTCOME).filter(([key]) => key !== "research_explained" || item.category === "research_question")
        .map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select></label>
    <label>契約服務列 ID（選填）<input name="service" defaultValue={item.contract_service_id ?? ""} /></label>
    <label>核准發布 ID<input name="publication" defaultValue={item.linked_publication_id ?? ""} required={outcome === "research_explained"} /></label>
    <label>成果摘要<textarea name="summary" maxLength={2000} required /></label>
    <button type="submit">記錄實際履約</button>
  </form>;
}

function ResponseFlow({ api, caseId, item, etag, workflow, pager, run }: {
  api: ServiceWorkspaceApi; caseId: string; item: ServiceWorkspaceCase; etag: string;
  workflow: Snapshot["workflow"]; pager: Pager; run: Execute;
}) {
  const [receipt, setReceipt] = useState<ServiceResponse | null>(null);
  const [receiptError, setReceiptError] = useState("");
  const drafts = workflow.items.flatMap((entry) => "record_type" in entry && entry.record_type === "draft" ? [entry.draft] : []);
  const approvals = workflow.items.flatMap((entry) => "record_type" in entry && entry.record_type === "approval" && entry.approval.decision === "approve" ? [entry.approval] : []);
  const responses = workflow.items.flatMap((entry) => "record_type" in entry && entry.record_type === "response" ? [entry.response] : []);
  const approvedPublications = item.linked_publication_id ? [item.linked_publication_id] : [];
  const canSend = item.allowed_actions.includes("send_service_response");
  return <section className="panel ux-service-stack">
    <h3>回覆草稿、覆核與回執</h3>
    {item.allowed_actions.includes("draft_service_response") && <form className="ux-service-form" onSubmit={(event) => {
      const value = formReader(event);
      const body = {
        knowledge_version: value("kb_version"), approved_source_refs: value("refs").split(/[\s,]+/).filter(Boolean),
        intent: value("intent"), requested_tone: "professional", model_policy_version: "local-drafting-v1",
      };
      run((key) => api.cases.draftResponse(caseId, etag, body, key));
    }}>
      <label>知識版本<input name="kb_version" defaultValue="kb-2026.11" maxLength={80} required /></label>
      <label>核准來源 ID（用空白或逗號分隔）<input name="refs" required /></label>
      <label>回覆用途<select name="intent">
        <option value="status">案件狀態</option><option value="procedure">作業流程</option>
        <option value="billing_explanation">帳務說明</option><option value="approved_report_explanation">已核准研究說明</option>
      </select></label>
      <button type="submit">建立草稿</button>
    </form>}
    {drafts.length > 0 && <ul>{drafts.map((draft) => <li key={draft.id}>
      <strong>草稿 {draft.id}</strong>
      <p>{draft.text ?? "需要合資格人工處理。"}</p>
      {draft.allowed_actions.includes("approve_service_response_draft") && <form className="ux-service-form" onSubmit={(event) => {
        const value = formReader(event);
        const decision = value("decision");
        const reason = value("reason");
        if (draft.text === null) return;
        const text = draft.text;
        const expiry = addDays(1);
        run(async (key) => api.cases.approveDraft(draft.id, `"${draft.version}"`, {
          draft_content_sha256: await hashText(text), decision,
          approval_mode: "human_reviewed", template_version: "manual", policy_version: "synthetic-m13-service-v1",
          reason_code: reason, publication_reference_ids: approvedPublications, valid_until: expiry,
        }, key));
      }}>
        <label>覆核結果<select name="decision"><option value="approve">核准</option><option value="reject">退回</option></select></label>
        <label>覆核理由<input name="reason" maxLength={80} required /></label>
        <button type="submit">記錄覆核</button>
      </form>}
    </li>)}</ul>}
    {canSend && !!approvals.length && <form className="ux-service-form" onSubmit={(event) => {
      const value = formReader(event);
      const approval = approvals.find((row) => row.id === value("approval"));
      if (!approval) return;
      const body = {
        draft_id: approval.draft_id, draft_content_sha256: approval.draft_content_sha256,
        approval_mode: approval.approval_mode, approval_id: approval.id, template_version: approval.template_version,
        channel_binding_id: value("binding"), channel: value("channel"),
        publication_reference_ids: approvedPublications, valid_until: approval.valid_until,
      };
      run((key) => api.cases.sendResponse(caseId, etag, body, key));
    }}>
      <label>核准紀錄<select name="approval" required>{approvals.map((row) => <option key={row.id} value={row.id}>草稿 {row.draft_id}</option>)}</select></label>
      <label>通路<select name="channel"><option value="email">電子郵件</option><option value="web">網站</option>
        <option value="line">LINE</option><option value="sms">簡訊</option></select></label>
      <label>已驗證通路綁定 ID<input name="binding" required /></label>
      <button type="submit">排程已核准回覆</button>
    </form>}
    <ul>{responses.map((row) => <li key={row.id}>
      {row.id}・{DELIVERY[row.state]} <button onClick={async () => {
        try {
          setReceiptError("");
          setReceipt((await api.cases.getResponse(row.id)).value);
        } catch (failure) { setReceipt(null); setReceiptError(readable(failure)); }
      }}>查原回執</button>
    </li>)}</ul>
    {receipt && <p role="status">回覆 {receipt.id}・{DELIVERY[receipt.state]}
      {receipt.delivered_at && `・送達時間 ${receipt.delivered_at}`}{receipt.read_at && `・讀取時間 ${receipt.read_at}`}</p>}
    {receiptError && <p role="alert">{receiptError}</p>}
    <TimelinePaging label="回覆分頁" next={workflow.next_cursor} asOf={workflow.as_of} pager={pager} />
  </section>;
}
