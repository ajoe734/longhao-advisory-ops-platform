import { useEffect, useState } from "react";
import { type AccessRequestList, type Assignment, type AuditApi, type FindingExtensions, type Plan, type Workspace, findingStates, kinds, planStates } from "./api";
import { Action, Choice, CommandView, Input, Note, UnknownCommands, field } from "./forms";
import { FindingExtension } from "./FindingExtension";
import { FindingHistory, NewPlan, PlanDetail } from "./Plan";
import { ServiceReferralPanel } from "./ServiceReferralPanel";
import "./audit.css";

function EvidenceReply({ api, row, onResponse }: {
  api: AuditApi;
  row: NonNullable<Workspace["evidence_requests"]>[number];
  onResponse: () => void;
}) {
  const responsePath = `/plans/${row.plan_id}/workpapers/${row.response_workpaper_id}/responses`;
  return <section>
      <p>要求原證據：{row.requested_evidence?.join("、")}</p>
      <UnknownCommands api={api} path={responsePath} />
      <Action scope="target" label="回覆底稿" version={row.version} onSaved={onResponse}
        submit={(form, intent) => api.post(responsePath, {
          evidence_status: field(form, "evidence_status"), explanation: field(form, "explanation"),
        }, intent, row.version)}>
        <Choice name="evidence_status" label="原紀錄狀態" options={{ supplemental_explanation: "補充原紀錄索引與說明", original_not_found: "原紀錄不存在" }} />
        <Note name="explanation" label="原紀錄索引或不存在的說明" />
      </Action>
  </section>;
}

function AssignmentPanel({ api, row, onResponse, onSaved, onExtensionSaved }: {
  api: AuditApi;
  row: Assignment;
  onResponse: () => void;
  onSaved: (historical: boolean) => void;
  onExtensionSaved: (saved: FindingExtensions, historical: boolean) => void;
}) {
  const path = `/plans/${row.plan_id}/findings/${row.id}/remediation`;
  const [extension, setExtension] = useState<FindingExtensions>();
  return <details>
    <summary>{row.title} · {findingStates[row.state]}</summary>
    <UnknownCommands api={api} path={path} />
    <FindingHistory finding={row} extension={extension} />
    {row.response_workpaper_id && row.state !== "closed" && <EvidenceReply api={api} row={row} onResponse={onResponse} />}
    {(row.state === "open" || row.state === "returned") &&
      <Action scope="target" label={row.state === "returned" ? "重新提送補正" : "提交改善證據"} version={row.version}
        submit={(data, intent) => {
          const rootCause = field(data, "root_cause");
          const actions = field(data, "corrective_actions").split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
          const assetIds = field(data, "evidence_asset_ids").split(/[\s,，]+/).map((item) => item.trim()).filter(Boolean);
          const controlStart = field(data, "control_period_start");
          const controlEnd = field(data, "control_period_end");
          const payload: Record<string, unknown> = {
            summary: field(data, "summary"), evidence_text: field(data, "evidence"),
          };
          if (rootCause) payload.root_cause = rootCause;
          if (actions.length) payload.corrective_actions = actions;
          if (assetIds.length) payload.evidence_asset_ids = assetIds;
          if (controlStart) payload.control_period_start = controlStart;
          if (controlEnd) payload.control_period_end = controlEnd;
          return api.post<{ finding: Assignment }>(path, payload, intent, row.version);
        }}
        onSaved={({ finding }) => {
          if (finding?.plan_id !== row.plan_id || finding.id !== row.id) {
            throw new Error("回應與提交的缺失不符，請重新載入工作區核對。");
          }
          onSaved(finding.version <= row.version);
        }}>
        <Note name="summary" label="改善說明" /><Note name="evidence" label="合成改善證據" max={4000} />
        <Note name="root_cause" label="根因分析（結案必備）" required={false} />
        <Note name="corrective_actions" label="可檢驗改善措施（結案必備，每行一項）" required={false} />
        <Note name="evidence_asset_ids" label="運作證明附件 UUID（結案必備，逗號或換行分隔）" required={false} />
        <p>請填寫已實際運作的期間，限缺失建立日至提交當日（UTC）。獨立複查另取提交後的新事件。</p>
        <Input name="control_period_start" label="新控制運作起日（結案必備，UTC）" type="date" required={false} />
        <Input name="control_period_end" label="新控制運作迄日（結案必備，UTC）" type="date" required={false} />
      </Action>}
    <FindingExtension api={api} planId={row.plan_id} finding={row} version={row.version} mode="request"
      extension={extension} onLoaded={setExtension} onSaved={onExtensionSaved} />
  </details>;
}

export function AuditWorkbench({ api }: { api: AuditApi }) {
  // The caller binds each API to its authorized fetcher. Reset the whole
  // session before children can render or request the previous user's plan.
  const [session, setSession] = useState({ api, key: 0 });
  if (session.api !== api) setSession({ api, key: session.key + 1 });
  return <AuditSession key={session.key} api={api} />;
}

function AuditSession({ api }: { api: AuditApi }) {
  const [workspace, setWorkspace] = useState<Workspace>();
  const [cursor, setCursor] = useState("");
  const [workspaceError, setWorkspaceError] = useState("");
  const [detailError, setDetailError] = useState("");
  const [tick, setTick] = useState(0);
  const [detailTick, setDetailTick] = useState(0);
  const [selected, setSelected] = useState("");
  const [plan, setPlan] = useState<Plan>();
  const [creating, setCreating] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const abort = new AbortController();
    const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : "";
    api.get<Workspace>(`/workspace${query}`, abort.signal).then((data) => {
      if (abort.signal.aborted) return;
      setWorkspaceError("");
      setWorkspace(data);
    }, (failure: unknown) => {
      if (abort.signal.aborted) return;
      setWorkspace(undefined);
      setWorkspaceError(failure instanceof Error && failure.message ? failure.message : "稽核工作區暫時無法載入。");
    });
    return () => abort.abort();
  }, [api, cursor, tick]);

  useEffect(() => {
    if (!selected) return;
    const abort = new AbortController();
    api.get<Plan>(`/plans/${selected}`, abort.signal).then((data) => {
      if (abort.signal.aborted) return;
      setDetailError("");
      setPlan(data);
    }, (failure: unknown) => {
      if (abort.signal.aborted) return;
      setPlan(undefined);
      setDetailError(failure instanceof Error && failure.message ? failure.message : "計畫暫時無法載入。");
    });
    return () => abort.abort();
  }, [api, selected, detailTick]);

  const [focusFinding, setFocusFinding] = useState("");
  useEffect(() => {
    if (!focusFinding || !plan || !plan.findings.some(row => row.id === focusFinding)) return;
    const element = document.getElementById(`audit-finding-${focusFinding}`);
    if (element) {
      element.setAttribute("open", "");
      element.focus();
      setFocusFinding("");
    }
  }, [plan, focusFinding]);
  const select = (id: string, finding = "") => {
    setFocusFinding(finding);
    setSelected(id);
    setPlan(undefined);
    setDetailError("");
    setDetailTick((n) => n + 1);
    setNotice("");
  };
  const changePage = (next: string) => {
    if (next !== cursor) select("");
    setWorkspaceError("");
    setWorkspace(undefined);
    setCursor(next);
    setTick((n) => n + 1);
  };
  const refresh = () => {
    changePage(cursor);
    select(selected);
  };
  const savedPlan = (saved: Plan) => {
    // Replaying an earlier command can return a valid but historical receipt.
    const historical = plan?.id === saved.id && saved.version <= plan.version;
    if (!historical) setPlan(saved);
    setDetailError("");
    setNotice(historical ? `已核對原請求回執（版本 ${saved.version}）。請以最新計畫為準。`
      : `已保存 ${saved.title} · ${planStates[saved.state]}`);
    setTick((n) => n + 1);
    setDetailTick((n) => n + 1);
  };
  const createdPlan = (saved: Plan) => {
    setSelected(saved.id);
    setCreating(false);
    savedPlan(saved);
  };
  const savedFinding = (historical: boolean) => {
    setNotice(historical ? "已核對原請求回執。請以最新改善紀錄為準。" : "已提交改善證據，等候指定內稽複查。");
    setTick((n) => n + 1);
  };
  const savedExtension = (saved: FindingExtensions, historical: boolean, fromPlan: boolean) => {
    setNotice(historical
      ? `已核對原請求回執（版本 ${saved.version}）。請以最新展延紀錄為準。`
      : fromPlan ? "已保存展延核定結果。" : "已提交展延申請，等候指定獨立複查者核定。");
    setTick((n) => n + 1);
    if (fromPlan) setDetailTick((n) => n + 1);
  };

  const content = <div className="audit-workspace">
    <section className="panel">
      <h3>年度／專案稽核</h3>
      {!workspaceError && <button type="button" onClick={refresh}>重新載入</button>}
      {notice && <p role="status">{notice}</p>}
      {workspaceError ? <p role="alert">{workspaceError} <button type="button" onClick={() => changePage(cursor)}>重新載入工作區</button></p> :
        !workspace ? <p role="status">載入稽核工作區中…</p> : <>
        {workspace.service_referral_tenant_id && <ServiceReferralPanel api={api} tenant={workspace.service_referral_tenant_id}
          plans={workspace.plans} select={select} />}
        {workspace.reviewers.length > 0 && <UnknownCommands api={api} path="/plans" />}
        {workspace.reviewers.length > 0 &&
          <button type="button" onClick={() => setCreating((show) => !show)}>{creating ? "關閉新增計畫" : "新增稽核計畫"}</button>}
        {creating && workspace.reviewers.length > 0 && <NewPlan api={api} reviewers={workspace.reviewers} onSave={createdPlan} />}
        {workspace.plans.length > 0 && <ul>
          {workspace.plans.map((row) => <li key={row.id}><button type="button" aria-pressed={row.id === selected} onClick={() => select(row.id)}>
            {row.title} · {kinds[row.kind]} · {planStates[row.state]}</button></li>)}
        </ul>}
        {workspace.evidence_requests?.map((row) => <EvidenceReply key={row.response_workpaper_id}
          api={api} row={row} onResponse={refresh} />)}
        {workspace.access_inbox?.map((list) => list.access_requests.map((entry) => {
          const path = `/plans/${list.plan_id}/access-requests`;
          return <section key={entry.id}>
            <h4>調閱申請 · {list.plan_id}</h4>
            <p>{entry.applicant_id} · {entry.purpose} / {entry.scope} · {entry.reason}</p>
            <UnknownCommands api={api} path={`${path}/${entry.id}/decision`} />
            <Action scope="target" label="核定調閱申請" version={list.version}
              submit={(form, intent) => api.post<AccessRequestList>(`${path}/${entry.id}/decision`, {
                decision: field(form, "decision"), note: field(form, "note"),
              }, intent, list.version)}
              onSaved={refresh}>
              <Choice name="decision" label="調閱核定" options={{ approve: "核准限目的調閱", reject: "駁回申請" }} />
              <Note name="note" label="核定依據" />
            </Action>
          </section>;
        }))}
        {workspace.assignments.length > 0 && <section aria-label="我的缺失改善">
          <h4>我的缺失改善</h4>
          {workspace.assignments.map((row) => <AssignmentPanel key={`${row.plan_id}:${row.id}`} api={api} row={row}
            onResponse={refresh} onSaved={savedFinding} onExtensionSaved={(saved, historical) => savedExtension(saved, historical, false)} />)}
        </section>}
        {!workspace.evidence_requests?.length && !workspace.access_inbox?.length && !workspace.plans.length && !workspace.assignments.length && <p>尚無指派的計畫或改善事項。</p>}
        {cursor && <button type="button" onClick={() => changePage("")}>回第一頁</button>}
        {workspace.next_cursor && <button type="button" onClick={() => changePage(workspace.next_cursor!)}>下一頁</button>}
      </>}
    </section>
    {detailError ? <p role="alert">{detailError} <button type="button" onClick={() => select(selected)}>重新載入計畫</button></p> :
      plan && workspace ? <PlanDetail key={plan.id} api={api} plan={plan} showReferrals={plan.tenant_id === workspace.service_referral_tenant_id && !!plan.tenant_id} owners={workspace.owners} reviewers={workspace.reviewers} onSave={savedPlan} onCreated={createdPlan}
        onExtensionSaved={(saved, historical) => savedExtension(saved, historical, true)} /> :
      selected && workspace && <p role="status">載入計畫中…</p>}
  </div>;
  // select advances detailTick on every selection, page change and reload.
  // Opening or closing the creation form also changes the active work.
  return <CommandView.Provider value={`${detailTick}:${creating}`}>{content}</CommandView.Provider>;
}
