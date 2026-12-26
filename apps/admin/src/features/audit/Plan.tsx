import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  type AuditApi, type DirectoryActor, type Finding, type FindingExtensions, type Plan, type Sample, type Snapshot,
  findingStates, kinds, planStates, severities, sources, units,
} from "./api";
import { SourceSelection } from "./SourceSelection";
import { FindingDeadline } from "./FindingDeadline";
import { FindingExtension } from "./FindingExtension";
import { WorkpaperResponsesPanel } from "./WorkpaperResponses";
import type { CommandIntent } from "./CommandAttempts";
import { Action, Choice, Input, Note, PlanTenant, UnknownCommands, field } from "./forms";

function go(id: string) {
  const entry = document.getElementById(id);
  if (entry instanceof HTMLDetailsElement) entry.open = true;
  entry?.focus();
  entry?.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

export function NewPlan({ api, reviewers, onSave }: { api: AuditApi; reviewers: DirectoryActor[]; onSave: (plan: Plan) => void }) {
  const [scopes, setScopes] = useState([1]);
  return <Action scope="target" label="建立計畫並送核定" onSaved={onSave} submit={(data, intent) => api.post<Plan>("/plans", {
    kind: field(data, "kind"), title: field(data, "title"), objective: field(data, "objective"),
    period_start: field(data, "period_start"), period_end: field(data, "period_end"),
    reviewer_id: field(data, "reviewer"),
    scopes: scopes.map((scope) => ({ aggregate_type: field(data, `type-${scope}`), aggregate_id: field(data, `id-${scope}`) })),
  }, intent)}>
    <Choice name="kind" label="計畫類型" options={kinds} />
    <Input name="title" label="計畫名稱" />
    <Note name="objective" label="查核目的" />
    <Input name="period_start" label="來源期間起日（UTC，含）" type="date" />
    <Input name="period_end" label="來源期間迄日（UTC，不含）" type="date" />
    <Choice name="reviewer" label="獨立內稽複查員" options={Object.fromEntries(reviewers.map((row) => [row.id, row.label]))} />
    {scopes.map((scope) => <div className="audit-scope-row" key={scope}>
      <Choice name={`type-${scope}`} label="來源主體類型" options={sources} />
      <Input name={`id-${scope}`} label="來源主體 UUID" max={36} />
      {scopes.length > 1 && <button type="button" onClick={() => setScopes((current) => current.filter((item) => item !== scope))}>移除此主體</button>}
    </div>)}
    {scopes.length < 30 && <button type="button" onClick={() => setScopes((current) => [...current, Math.max(...current) + 1])}>增加來源主體</button>}
  </Action>;
}

export function FindingHistory({ finding, extension }: { finding: Finding; extension?: FindingExtensions }) {
  return <>
    <p>{finding.description}</p>
    <p>{severities[finding.severity]}級 · {units[finding.responsible_unit]} · <FindingDeadline finding={finding} extension={extension} /></p>
    {finding.submissions?.map((item) => <div key={item.id}>
      <p>改善提交紀錄 {item.at} · {item.actor_id} · {item.summary}</p>
      <p>{item.evidence_text}</p>
      <p>證據 SHA-256 <code>{item.sha256}</code></p>
    </div>)}
    {finding.reviews?.map((review) => <p key={review.submission_sha256}>
      {review.decision === "close" ? "複查結案" : review.decision === "return" ? "退回補正" : "複查結果未知"}
      {" · "}{review.at} · {review.actor_id} · {review.note}<br />
      證據 SHA-256 <code>{review.submission_sha256}</code>
    </p>)}
  </>;
}

// Compare the returned metadata with the locked sample. The digest is supplied by the server.
function matchesSample(sample: Sample, snapshot: Snapshot) {
  return snapshot?.id === sample.source.id
    && snapshot.aggregate_type === sample.source.aggregate_type
    && snapshot.aggregate_id === sample.source.aggregate_id
    && snapshot.source_sha256 === sample.source_sha256
    && snapshot.captured_at === sample.captured_at;
}

function SampleEvidence({ api, base, sample }: { api: AuditApi; base: string; sample: Sample }) {
  const [{ snapshot, loading, error }, setRead] = useState<{ snapshot?: Snapshot; loading?: boolean; error?: string }>({});
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const id = `audit-sample-${sample.id}`;
  const load = async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    // Rechecking access replaces the whole result, including the previous snapshot.
    setRead({ loading: true });
    try {
      const data = await api.get<Snapshot>(`${base}/samples/${sample.id}/evidence`, controller.signal);
      if (controller.signal.aborted) return;
      setRead(matchesSample(sample, data)
        ? { snapshot: data }
        : { error: "原始證據與鎖定樣本不符，無法顯示。請按「唯讀查看原始證據」重新查詢。" });
    } catch (failure) {
      if (!controller.signal.aborted) {
        setRead({ error: failure instanceof Error && failure.message ? failure.message : "證據暫時無法載入。" });
      }
    } finally {
      if (request.current === controller) request.current = null;
    }
  };
  return <details id={id} tabIndex={-1}>
    <summary>{sample.source.action} · {sample.source.occurred_at} · {sample.collection_minutes} 分鐘</summary>
    <p>{sample.selection_reason} · 選樣 {sample.captured_at} · {sample.captured_by}</p>
    <p>來源事件 <code>{sample.source.id}</code> · SHA-256 <code>{sample.source_sha256}</code></p>
    <button type="button" disabled={loading} onClick={load}>{loading ? "載入中…" : "唯讀查看原始證據"}</button>
    {error && <p role="alert">{error}</p>}
    {snapshot && <dl>
      <dt>原始主體／動作</dt><dd>{sources[snapshot.aggregate_type]} · {snapshot.aggregate_id} · {snapshot.action} · {snapshot.outcome}</dd>
      <dt>原始事件／關聯 ID</dt><dd>{snapshot.id} · {snapshot.correlation_id}</dd>
      <dt>原始證據引用</dt><dd>{snapshot.evidence_asset_ids.length ? snapshot.evidence_asset_ids.join("、") : "此事件無附件引用"}</dd>
      <dt>前後 SHA-256</dt><dd>{snapshot.before_sha256 ?? "未提供"} → {snapshot.after_sha256 ?? "未提供"}</dd>
    </dl>}
  </details>;
}

function PlanFindingItem({ api, plan, row, ownerLabel, paperLinks, canReview, reviewerId, onSavePlan, onExtensionSaved }: {
  api: AuditApi;
  plan: Plan;
  row: Plan["findings"][number];
  ownerLabel: string;
  paperLinks: ReactNode;
  canReview: boolean;
  reviewerId?: string;
  onSavePlan: (saved: Plan) => void;
  onExtensionSaved?: (saved: FindingExtensions, historical: boolean) => void;
}) {
  const [extension, setExtension] = useState<FindingExtensions>();
  return <details id={`audit-finding-${row.id}`} tabIndex={-1}>
    <summary>{row.title} · {severities[row.severity]} · {findingStates[row.state]}</summary>
    <FindingHistory finding={row} extension={extension} /><p>責任人 {ownerLabel}</p>
    <p>關聯底稿 {paperLinks}</p>
    {canReview && row.state === "submitted" &&
      <Action scope="target" label="提交獨立複查" version={plan.version} onSaved={onSavePlan} submit={(form, intent) => api.post<Plan>(
        `/plans/${plan.id}/findings/${row.id}/review`, {
          decision: field(form, "decision"), submission_sha256: row.submissions.at(-1)?.sha256,
          note: field(form, "note"),
        }, intent, plan.version,
      )}>
        <Choice name="decision" label="複查結果" options={{ return: "退回補正", close: "確認結案" }} />
        <Note label="複查依據或補正要求" />
      </Action>}
    <FindingExtension api={api} planId={plan.id} finding={row} version={plan.version} mode="decide"
      reviewerId={reviewerId} extension={extension} onLoaded={setExtension}
      onSaved={(saved, historical) => { onExtensionSaved?.(saved, historical); }} />
  </details>;
}

export function PlanDetail({ api, plan, owners, onSave, onExtensionSaved }: {
  api: AuditApi;
  plan: Plan;
  owners: DirectoryActor[];
  onSave: (plan: Plan) => void;
  onExtensionSaved?: (saved: FindingExtensions, historical: boolean) => void;
}) {
  // AuditApi is bound to the signed-in fetcher. Discard the previous reader's
  // cursor, form and evidence before rendering a new identity or plan.
  const [session, setSession] = useState({ api, key: 0 });
  if (session.api !== api) setSession({ api, key: session.key + 1 });
  const base = `/plans/${plan.id}`;
  const can = (action: string) => plan.allowed_actions.includes(action);
  // allowed_actions does not name the extension decision yet. The server returns
  // a plan only to its lead or named reviewer, and in these states a lead with a
  // workpaper always has create_audit_finding. The server still decides.
  const independentReviewer = ["fieldwork", "evidence_ready"].includes(plan.state) && plan.workpapers.length > 0
    && plan.reviewer_id !== plan.lead_id && !can("create_audit_finding");
  const post = (segment: string, body: Record<string, unknown>, intent: CommandIntent) =>
    api.post<Plan>(`${base}/${segment}`, body, intent, plan.version);
  const saveMatchingPlan = (saved: Plan) => {
    if (saved?.id !== plan.id) throw new Error("回應與提交的計畫不符，請重新載入計畫核對。");
    onSave(saved);
  };
  const names = (ids: string[]) => Object.fromEntries(ids.map((id) => [id, owners.find((person) => person.id === id)?.label ?? id]));
  const refLinks = (prefix: string, ids: string[], captions: Record<string, string>) =>
    ids.map((id) => <button type="button" key={id} onClick={() => go(`audit-${prefix}-${id}`)}>{captions[id] ?? id}</button>);
  const samples = Object.fromEntries(plan.samples.map((row) => [row.id, row.source.action + " · " + row.source.occurred_at]));
  const papers = Object.fromEntries(plan.workpapers.map((row) => [row.id, row.title]));
  const findings = Object.fromEntries(plan.findings.map((row) => [row.id, row.title]));
  const detail = <section className="panel" key={`${session.key}:${plan.tenant_id}:${plan.id}:${plan.scope_sha256}`}>
    <h3>{plan.title}</h3>
    <UnknownCommands api={api} path={base} nested />
    <p>{kinds[plan.kind]} · 計畫版本 {plan.version} · {planStates[plan.state]} · 制度狀態 {plan.policy_status} · {plan.objective}</p>
    <p>來源期間 {plan.period_start} 至 {plan.period_end}（UTC，含起日、不含迄日）</p>
    <p>主辦 {plan.lead_id} · 指定複查 {plan.reviewer_id}</p>
    <ul>{plan.scopes.map((scope) => <li key={`${scope.aggregate_type}:${scope.aggregate_id}`}>
      {sources[scope.aggregate_type]} <code>{scope.aggregate_id}</code></li>)}</ul>
    <p>範圍 SHA-256 <code>{plan.scope_sha256}</code></p>
    {plan.approval && <p>核定 {plan.approval.at} · {plan.approval.actor_id} · {plan.approval.note}</p>}
    {can("approve_audit_plan") && <Action scope="target" label="核定期間與主體" version={plan.version} onSaved={saveMatchingPlan}
      submit={(form, intent) => post("approval", { note: field(form, "note") }, intent)}><Note label="核定依據" /></Action>}
    {can("sample_audit_evidence") && <SourceSelection key={plan.version} api={api} base={base} plan={plan} onSave={saveMatchingPlan} />}
    <h4>證據索引與工時</h4>
    {!plan.samples.length && <p>尚未選樣。</p>}
    {plan.samples.map((row) => <SampleEvidence api={api} base={base} sample={row}
      key={[row.id, row.source.id, row.source.aggregate_type, row.source.aggregate_id, row.source_sha256, row.captured_at].join(":")} />)}
    {plan.evidence_pack && <dl>
      <dt>取證工時／範圍提出至證據可查耗時</dt>
      <dd>{plan.evidence_pack.collection_minutes} 分鐘／{plan.evidence_pack.elapsed_seconds} 秒</dd>
      <dt>證據包封存</dt><dd>{plan.evidence_pack.ready_at} · <code>{plan.evidence_pack.sha256}</code></dd>
    </dl>}
    {can("seal_audit_evidence_pack") && <Action scope="request" label="封存證據包" version={plan.version} onSaved={saveMatchingPlan}
      submit={(form, intent) => post("evidence-pack", { note: field(form, "note") }, intent)}><Note label="證據完整性說明" /></Action>}

    <h4>查核底稿</h4>
    {!plan.workpapers.length && <p>尚無底稿。</p>}
    {plan.workpapers.map((row) => <details id={`audit-paper-${row.id}`} tabIndex={-1} key={row.id}>
      <summary>{row.title}</summary><p>{row.procedure}</p><p>{row.conclusion}</p>
      <p>取證來源 {refLinks("sample", row.sample_ids, samples)}</p>
      <WorkpaperResponsesPanel api={api} planId={plan.id} workpaperId={row.id} />
    </details>)}
    {can("create_audit_workpaper") && <Action scope="target" label="新增底稿" version={plan.version} onSaved={saveMatchingPlan} submit={(form, intent) =>
      post("workpapers", {
        title: field(form, "title"), procedure: field(form, "procedure"), conclusion: field(form, "conclusion"),
        sample_ids: form.getAll("sample").map(String),
      }, intent)}>
      <Input label="底稿名稱" name="title" /><Note label="查核程序" name="procedure" /><Note label="查核結論" name="conclusion" />
      <label>關聯樣本（可多選）<select name="sample" required multiple>
        {Object.entries(samples).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
      </select></label>
    </Action>}

    <h4>缺失與改善</h4>
    {!plan.findings.length && <p>尚無缺失。</p>}
    {plan.findings.map((row) => <PlanFindingItem key={row.id} api={api} plan={plan} row={row}
      ownerLabel={names([row.owner_id])[row.owner_id] ?? row.owner_id}
      paperLinks={refLinks("paper", [row.workpaper_id], papers)}
      canReview={can("review_audit_finding")}
      reviewerId={independentReviewer && row.owner_id !== plan.reviewer_id ? plan.reviewer_id : undefined}
      onSavePlan={saveMatchingPlan} onExtensionSaved={onExtensionSaved} />)}
    {can("create_audit_finding") && owners.length > 0 && <Action scope="target" label="指派分級缺失" version={plan.version} onSaved={saveMatchingPlan} submit={(form, intent) => {
      const ownerId = field(form, "owner");
      return post("findings", {
        title: field(form, "title"), description: field(form, "description"), severity: field(form, "severity"),
        due_on: field(form, "due"), workpaper_id: field(form, "paper"), owner_id: ownerId,
        responsible_unit: owners.find((person) => person.id === ownerId)?.responsible_unit,
      }, intent);
    }}>
      <Input label="缺失名稱" name="title" /><Note label="缺失與改善要求" name="description" />
      <Choice label="缺失分級" name="severity" options={severities} /><Input label="改善期限（UTC）" name="due" type="date" />
      <Choice name="paper" label="關聯底稿" options={papers} />
      <Choice name="owner" label="責任單位／承辦" options={Object.fromEntries(owners.map((person) =>
        [person.id, `${person.responsible_unit ? units[person.responsible_unit] : ""}／${person.label}`]))} />
    </Action>}

    <h4>董事會查核報告</h4>
    {plan.report ? <section>
      <p>{plan.report.note} · {plan.report.issued_at} · {plan.report.issued_by}</p>
      <p>查核範圍 <code>{plan.report.scope_sha256}</code> · 證據包 <code>{plan.report.evidence_pack_sha256}</code></p>
      <p>報告 SHA-256 <code>{plan.report.report_sha256}</code></p>
      <p>工時 {plan.report.collection_minutes} 分鐘 · 取證耗時 {plan.report.elapsed_seconds} 秒</p>
      <p>樣本 {refLinks("sample", plan.report.sample_ids, samples)}</p>
      <p>底稿 {refLinks("paper", plan.report.workpaper_ids, papers)}</p>
      <p>缺失 {plan.report.finding_ids.length ? refLinks("finding", plan.report.finding_ids, findings) : "無"}</p>
    </section> : can("issue_audit_report") ?
      <Action scope="target" label="留存董事會報告" version={plan.version} onSaved={saveMatchingPlan}
        submit={(form, intent) => post("reports", { note: field(form, "note") }, intent)}><Note label="查核摘要" /></Action> :
      <p>證據封存、各樣本完成底稿且缺失皆經獨立結案後，由主辦留存報告。</p>}
  </section>;
  return <PlanTenant.Provider value={plan.tenant_id}>{detail}</PlanTenant.Provider>;
}
