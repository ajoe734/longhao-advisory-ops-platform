import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  type AccessRequestEntry, type AccessRequestList, type AuditApi, type DirectoryActor, type Finding,
  type FindingExtensions, type Plan, type PopulationBasis, type Sample, type Snapshot, type SourcePage,
  accessRequestStates, findingStates, kinds, missingEvidenceStatuses, outcomes, planStates, recheckHint, severities, sources, units,
} from "./api";
import type { AuditEventRow, Page } from "../finance_control/types";
import { SourceSelection } from "./SourceSelection";
import { FindingReferrals } from "./ServiceReferralPanel";
import { FindingDeadline } from "./FindingDeadline";
import { FindingExtension } from "./FindingExtension";
import { WorkpaperResponsesPanel } from "./WorkpaperResponses";
import type { CommandIntent } from "./CommandAttempts";
import { Action, Choice, Input, Note, PlanTenant, UnknownCommands, field } from "./forms";

type ScreenMode = "all" | "S20.1" | "S20.2" | "S20.3";

function lines(value: string): string[] {
  return value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
}

function fmtRate(rate: string | null | undefined): string {
  if (typeof rate !== "string" || !rate) return "不適用";
  const parsed = Number(rate);
  return Number.isFinite(parsed) ? `${(parsed * 100).toFixed(1)}%` : "不適用";
}

function go(id: string) {
  const entry = document.getElementById(id);
  if (entry instanceof HTMLDetailsElement) entry.open = true;
  entry?.focus();
  entry?.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

const planningLabels = {
  legal_entity: "受查法人", sampling_method: "抽樣方法與依據", resources: "查核人力與資源",
  schedule: "查核排程", exclusion_reason: "排除理由（無排除項目亦請敘明）",
} as const;
const planningKeys = Object.keys(planningLabels) as Array<keyof typeof planningLabels>;

function planningData(form: FormData) {
  return Object.fromEntries(planningKeys.map((key) => [key, field(form, key)]));
}

function PlanningFields({ plan }: { plan?: Plan }) {
  return <fieldset>
    <legend>送核條件 · 方法與資源完整</legend>
    {planningKeys.map((key) => <Note key={key} name={key} label={planningLabels[key]} defaultValue={plan?.[key]}
      max={key === "legal_entity" ? 160 : key === "sampling_method" ? 500 : 2000} />)}
  </fieldset>;
}

function readScopes(form: FormData) {
  return Array.from(form.keys()).filter((key) => /^type-\d+$/.test(key)).map((key) => ({
    aggregate_type: field(form, key), aggregate_id: field(form, key.replace("type-", "id-")),
  }));
}

// Date.parse truncates M14 timestamps to milliseconds. Compare the remaining
// microseconds when events share a millisecond with submission or page as_of.
function compareEventTime(left: string, right: string): number {
  const remainder = (stamp: string) => Number((stamp.match(/\.(\d+)/)?.[1] ?? "").padEnd(6, "0").slice(3, 6));
  const delta = Date.parse(left) - Date.parse(right);
  return delta === 0 ? remainder(left) - remainder(right) : delta;
}

const readAction = /(?:^|\.)(?:get|list|read|view|query|search|download)(?:_[^.]*)?$/;

function matchesControl(source: Sample["source"], row: AuditEventRow): boolean {
  if (source.aggregate_type !== row.aggregate_type) return false;
  if (readAction.test(row.action)) {
    if (source.action !== row.action || !row.actor_id) return false;
  } else if (readAction.test(source.action)) return false;
  return source.aggregate_id === row.aggregate_id
    || (source.classification === "internal" && source.action === row.action);
}

function SubjectPicker({ api, scope, recheck }: { api: AuditApi; scope?: number;
  recheck?: { plan: Plan; finding: Plan["findings"][number] } }) {
  const [page, setPage] = useState<Page<AuditEventRow> | SourcePage>();
  const granted = recheck?.plan.access_requests?.some(entry => entry.state === "approve"
    && entry.scope === "restricted_aml" && entry.purpose === "internal_audit");
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  async function load(next = false, restricted = false) {
    setLoading(true);
    setFailed(false);
    const params = new URLSearchParams({ limit: "50" });
    if (next && page?.next_cursor) {
      params.set("cursor", page.next_cursor);
      if ("as_of" in page) params.set("as_of", page.as_of);
    }
    try {
      if (restricted && recheck && granted) {
        params.set("recheck_finding_id", recheck.finding.id);
        setPage(await api.get<SourcePage>(`/plans/${recheck.plan.id}/source-events?${params}`));
      } else {
        setPage(await api.get<Page<AuditEventRow>>(`/events?${params}`));
      }
    } catch {
      setPage(undefined);
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }
  // M14 substitutes the event ID for a masked target. It cannot identify a subject.
  const latest = recheck?.finding.submissions.at(-1);
  const paper = recheck?.plan.workpapers.find(item => item.id === recheck.finding.workpaper_id);
  // Restricted pages contain only server-validated candidates and omit actor identifiers.
  const rows = !page ? [] : !("as_of" in page)
    ? page.items.filter(row => granted && row.classification === "aml_restricted" && row.action !== "restricted"
      && recheck?.plan.scopes.some(s => s.aggregate_type === row.aggregate_type && s.aggregate_id === row.aggregate_id))
    : page.items.filter(row => row.action !== "restricted" && row.classification !== "aml_restricted"
    && row.aggregate_id && Object.hasOwn(sources, row.aggregate_type)
    && (!recheck || (latest && row.classification === "internal"
      && compareEventTime(row.occurred_at, latest.at) > 0
      && compareEventTime(row.occurred_at, page.as_of) <= 0
      && !recheck.plan.samples.some(item => item.source.id === row.id || item.id === row.id)
      && row.actor_id?.toLowerCase() !== recheck.plan.reviewer_id.toLowerCase()
      && (paper?.sample_ids.length === 0 && paper.missing_evidence?.length
        ? !readAction.test(row.action) && recheck.plan.scopes.some(s =>
          s.aggregate_type === row.aggregate_type && s.aggregate_id === row.aggregate_id)
        : recheck.plan.samples.some(item => paper?.sample_ids.includes(item.id)
          && matchesControl(item.source, row))))));
  return <div>
    <button type="button" disabled={loading} onClick={() => load()}>{recheck ? "查詢複查新事件" : "查詢授權來源"}</button>
    {granted && (latest?.control_period_start && latest.control_period_end
      ? <button type="button" disabled={loading} onClick={() => load(false, true)}>查詢受限複查新事件</button>
      : <p>缺少控制運作期間，請退回補正後再查詢受限事件。</p>)}
    {loading && <span role="status">查詢中…</span>}
    {failed && <span role="alert">無法取得來源，請確認權限後重試。</span>}
    {page && !loading && <>
      {!recheck && <p>依可見事件帶入主體，請核對期間。完整母體於核定後查驗。</p>}
      {rows.length ? <select aria-label="選取授權來源" value="" onChange={event => {
        const row = rows.find(item => item.id === event.currentTarget.value);
        const fields = event.currentTarget.form?.elements;
        if (fields && row && recheck) {
          const input = fields.namedItem("recheck_sample_ids") as HTMLTextAreaElement;
          input.value = [...new Set([...lines(input.value), row.id])].join("\n");
        } else if (fields && row?.aggregate_id) {
          (fields.namedItem(`type-${scope}`) as HTMLSelectElement).value = row.aggregate_type;
          (fields.namedItem(`id-${scope}`) as HTMLInputElement).value = row.aggregate_id;
        }
      }}>
        <option value="">選取授權來源</option>
        {rows.map(row => <option key={row.id} value={row.id}>
          {sources[row.aggregate_type as keyof typeof sources]} · {row.action} · {row.occurred_at} · {row.aggregate_id}{recheck && ` · ${outcomes[row.outcome]} · ${row.id}`}
        </option>)}
      </select> : <span>本頁無可選主體。</span>}
      {page.next_cursor && <button type="button" onClick={() => load(true, !("as_of" in page))}>下一頁來源</button>}
    </>}
  </div>;
}

function ScopeEditor({ api, initial = [] }: { api: AuditApi; initial?: Plan["scopes"] }) {
  const [scopes, setScopes] = useState(() => initial.length ? initial.map((_, i) => i + 1) : [1]);
  return <>
    {scopes.map((scope) => <div className="audit-scope-row" key={scope}>
      <SubjectPicker api={api} scope={scope} />
      <Choice name={`type-${scope}`} label="來源主體類型" options={sources} defaultValue={initial[scope - 1]?.aggregate_type} />
      <Input name={`id-${scope}`} label="來源主體 UUID" max={36} defaultValue={initial[scope - 1]?.aggregate_id} />
      {scopes.length > 1 && <button type="button" onClick={() => setScopes((current) => current.filter((item) => item !== scope))}>移除此主體</button>}
    </div>)}
    {scopes.length < 30 && <button type="button" onClick={() => setScopes((current) => [...current, Math.max(initial.length, ...current) + 1])}>增加來源主體</button>}
  </>;
}

function PlanScopeFields({ api, plan, reviewers }: { api: AuditApi; plan: Plan; reviewers: DirectoryActor[] }) {
  return <>
    <Input name="period_start" label="來源期間起日（UTC，含）" type="date" defaultValue={plan.period_start} />
    <Input name="period_end" label="來源期間迄日（UTC，不含）" type="date" defaultValue={plan.period_end} />
    <Choice name="reviewer" label="獨立內稽複查員" defaultValue={plan.reviewer_id}
      options={{ [plan.reviewer_id]: plan.reviewer_id, ...Object.fromEntries(reviewers.map((row) => [row.id, row.label])) }} />
    <ScopeEditor api={api} initial={plan.scopes} />
    <PlanningFields plan={plan} />
  </>;
}

export function NewPlan({ api, reviewers, onSave }: { api: AuditApi; reviewers: DirectoryActor[]; onSave: (plan: Plan) => void }) {
  return <Action scope="target" label="建立計畫並送核定" onSaved={onSave} submit={(data, intent) => {
    const payload: Record<string, unknown> = {
      kind: field(data, "kind"), title: field(data, "title"), objective: field(data, "objective"),
      period_start: field(data, "period_start"), period_end: field(data, "period_end"),
      reviewer_id: field(data, "reviewer"),
      scopes: readScopes(data), ...planningData(data),
    };
    const supersedes = field(data, "supersedes_plan_id");
    const resourceImpact = field(data, "resource_impact");
    if (supersedes) payload.supersedes_plan_id = supersedes;
    if (resourceImpact) payload.resource_impact = resourceImpact;
    return api.post<Plan>("/plans", payload, intent);
  }}>
    <Choice name="kind" label="計畫類型" options={kinds} />
    <Input name="title" label="計畫名稱" />
    <Note name="objective" label="查核目的" />
    <Input name="period_start" label="來源期間起日（UTC，含）" type="date" />
    <Input name="period_end" label="來源期間迄日（UTC，不含）" type="date" />
    <Choice name="reviewer" label="獨立內稽複查員" options={Object.fromEntries(reviewers.map((row) => [row.id, row.label]))} />
    <ScopeEditor api={api} />
    <PlanningFields />
    <Input name="supersedes_plan_id" label="關聯原計畫 UUID（變更／緊急版選填）" max={36} required={false} />
    <Note name="resource_impact" label="範圍與資源影響（變更／緊急版必填）" required={false} />
  </Action>;
}

export function FindingHistory({ finding, extension }: { finding: Finding; extension?: FindingExtensions }) {
  return <>
    <p>{finding.description}</p>
    {finding.related_finding_id && <p>再發關聯前次缺失：<code>{finding.related_finding_id}</code></p>}
    <p>{severities[finding.severity]}級 · {units[finding.responsible_unit]} · <FindingDeadline finding={finding} extension={extension} /></p>
    {finding.submissions?.map((item) => <div key={item.id}>
      <p>改善提交紀錄 {item.at} · {item.actor_id} · {item.summary}</p>
      <p>{item.evidence_text}</p>
      {item.root_cause && <p>根因分析：{item.root_cause}</p>}
      {item.corrective_actions && item.corrective_actions.length > 0 && <p>改善措施：{item.corrective_actions.join("；")}</p>}
      {item.evidence_asset_ids && item.evidence_asset_ids.length > 0 && <p>運作證明附件：{item.evidence_asset_ids.join("、")}</p>}
      {(item.control_period_start || item.control_period_end) && <p>新控制運作期間：{item.control_period_start ?? "未填"} 至 {item.control_period_end ?? "未填"}</p>}
      <p>證據 SHA-256 <code>{item.sha256}</code></p>
    </div>)}
    {finding.reviews?.map((review) => <p key={review.submission_sha256}>
      {review.decision === "close" ? "複查結案" : review.decision === "return" ? "退回補正" : "複查結果未知"}
      {" · "}{review.at} · {review.actor_id} · {review.note}
      {review.recheck_sample_ids?.length ? <><br />複查樣本：{review.recheck_sample_ids.join("、")}</> : null}
      {review.unmet_conditions && review.unmet_conditions.length > 0 && <><br />未滿足條件：{review.unmet_conditions.join("；")}</>}
      <br />證據 SHA-256 <code>{review.submission_sha256}</code>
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

function PopulationBasisPanel({ api, planId }: { api: AuditApi; planId: string }) {
  const [basis, setBasis] = useState<PopulationBasis>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const load = async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setError("");
    setBasis(undefined);
    try {
      const data = await api.get<PopulationBasis>(`/plans/${planId}/population`, controller.signal);
      if (controller.signal.aborted) return;
      if (data?.plan_id !== planId) {
        setError("母體與鎖樣資料與目前計畫不符，無法顯示。");
        return;
      }
      setBasis(data);
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(failure instanceof Error && failure.message ? failure.message : "母體與鎖樣依據暫時無法載入。");
      }
    } finally {
      if (request.current === controller) request.current = null;
      if (!controller.signal.aborted) setLoading(false);
    }
  };
  return <section className="audit-section" aria-label="母體證明與鎖樣依據">
    <h5>母體證明與鎖樣依據</h5>
    <button type="button" disabled={loading} onClick={load}>
      {loading ? "載入中…" : basis ? "重新查詢母體與鎖樣依據" : "查詢母體與鎖樣依據"}
    </button>
    {error && <p role="alert">{error}</p>}
    {basis && <div>
      <p>政策狀態：{basis.policy_status}（抽樣參數待公司核定）</p>
      <p>母體快照：{basis.population ? `筆數 ${String(basis.population.count ?? "")} · 來源版本 ${String(basis.population.source_version ?? "")}` : "尚未保存完整母體"}</p>
      {basis.sample_lock && <p>鎖定樣本：鎖樣版本 {String(basis.sample_lock.lock_version ?? "")} · 母體摘要 <code>{String(basis.sample_lock.population_sha256 ?? "")}</code></p>}
      {basis.population_gaps.length > 0 && <ol>
        {basis.population_gaps.map((gap) => <li key={gap.id}>
          {gap.missing_scopes?.map((scope) => <p key={scope.aggregate_type + scope.aggregate_id}>
            缺漏主體：{sources[scope.aggregate_type]} · {scope.aggregate_id}
          </p>)}
          {gap.at} · {gap.code} · 缺漏結果：{gap.missing_outcomes.map((o) => outcomes[o] ?? o).join("、") || "無"} · {gap.note}
        </li>)}
      </ol>}
    </div>}
  </section>;
}

function AccessRequestsPanel({ api, plan, onSavePlan }: {
  api: AuditApi;
  plan: Plan;
  onSavePlan: (saved: Plan) => void;
}) {
  const [list, setList] = useState<AccessRequestList>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const path = `/plans/${plan.id}/access-requests`;
  const load = async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setError("");
    setList(undefined);
    try {
      const data = await api.get<AccessRequestList>(path, controller.signal);
      if (controller.signal.aborted) return;
      if (data?.plan_id !== plan.id) {
        setError("調閱申請紀錄與目前計畫不符，無法顯示。");
        return;
      }
      setList(data);
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(failure instanceof Error && failure.message ? failure.message : "調閱申請紀錄暫時無法載入。");
      }
    } finally {
      if (request.current === controller) request.current = null;
      if (!controller.signal.aborted) setLoading(false);
    }
  };
  const entries: AccessRequestEntry[] = list?.access_requests ?? plan.access_requests ?? [];
  const hasPending = entries.some((item) => item.state === "pending");
  const canRequest = (plan.state === "evidence_ready" && plan.allowed_actions.includes("create_audit_workpaper")) || plan.state === "fieldwork"
    && (plan.allowed_actions.includes("sample_audit_evidence") || plan.allowed_actions.includes("seal_audit_evidence_pack"));
  return <section className="audit-section" aria-label="受限證據調閱申請">
    <h5>受限證據限目的調閱申請</h5>
    <p>AML 等受限證據未獲獨立主管核准前不載入敏感內容；申請中仍維持隔離。</p>
    <button type="button" disabled={loading} onClick={load}>
      {loading ? "載入中…" : list ? "重新查詢調閱申請" : "查詢調閱申請紀錄"}
    </button>
    {error && <p role="alert">{error}</p>}
    {entries.length === 0 ? <p>尚無調閱申請紀錄。</p> : <ol>
      {entries.map((entry) => <li key={entry.id}>
        <p>{entry.at} · {accessRequestStates[entry.state] ?? entry.state} · {entry.purpose} / {entry.scope} · {entry.reason}</p>
        {entry.decision && <p>核定結果：{entry.decision.decision === "approve" ? "已核准" : "已駁回"} · {entry.decision.actor_id} · {entry.decision.note}</p>}
      </li>)}
    </ol>}
    {canRequest && !hasPending && !entries.some((entry) => entry.state === "approve") && <Action scope="target" label="申請限目的調閱權限" version={plan.version}
      submit={(form, intent) => api.post<Plan>(path, {
        purpose: "internal_audit", scope: "restricted_aml", reason: field(form, "reason"),
      }, intent, plan.version)}
      onSaved={onSavePlan}>
      <Note name="reason" label="調閱目的與範圍說明" />
    </Action>}
  </section>;
}

function PlanFindingItem({ showReferrals, api, plan, owners, row, ownerLabel, paperLinks, canReview, canCreateRecurrence, reviewerId, onSavePlan, onExtensionSaved }: {
  api: AuditApi;
  plan: Plan;
  showReferrals?: boolean;
  owners: DirectoryActor[];
  row: Plan["findings"][number];
  ownerLabel: string;
  paperLinks: ReactNode;
  canReview: boolean;
  canCreateRecurrence: boolean;
  reviewerId?: string;
  onSavePlan: (saved: Plan) => void;
  onExtensionSaved?: (saved: FindingExtensions, historical: boolean) => void;
}) {
  const [extension, setExtension] = useState<FindingExtensions>();
  return <details id={`audit-finding-${row.id}`} tabIndex={-1}>
    <summary>{row.title} · {severities[row.severity]} · {findingStates[row.state]}{row.related_finding_id ? " · 再發" : ""}</summary>
    <FindingHistory finding={row} extension={extension} /><p>責任人 {ownerLabel}</p>
    <p>關聯底稿 {paperLinks}</p>
    {showReferrals && <FindingReferrals api={api} plan={plan} finding={row.id} />}
    {row.related_finding_id && <p>再發來源：{row.related_plan_id ?? plan.id} ／ {row.related_finding_id}</p>}
    {canReview && row.state === "submitted" &&
      <Action scope="target" label="提交獨立複查" version={plan.version} onSaved={onSavePlan} submit={(form, intent) => {
        const decision = field(form, "decision");
        const unmet = lines(field(form, "unmet_conditions"));
        const payload: Record<string, unknown> = {
          decision, submission_sha256: row.submissions.at(-1)?.sha256, note: field(form, "note"),
        };
        if (decision === "return") {
          if (!unmet.length) throw new Error("退回須列出未滿足條件。");
          payload.unmet_conditions = unmet;
        } else {
          const samples = lines(field(form, "recheck_sample_ids"));
          if (!samples.length) throw new Error("結案須選擇複查樣本。");
          payload.recheck_sample_ids = samples;
        }
        return api.post<Plan>(`/plans/${plan.id}/findings/${row.id}/review`, payload, intent, plan.version);
      }}>
        <Choice name="decision" label="複查結果" options={{ return: "退回補正", close: "確認結案" }} />
        <Note label="複查依據或補正要求" />
        <fieldset><legend>複查樣本（結案必選）</legend>
          <p>{recheckHint}結案時另存快照，不變更原封存包。</p>
          <SubjectPicker key={`${plan.id}:${plan.version}:${row.id}`} api={api} recheck={{ plan, finding: row }} />
          <Note name="recheck_sample_ids" label="複查事件識別碼（每行一筆，可手填）" required={false} />
        </fieldset>
        <Note name="unmet_conditions" label="未滿足條件（退回時必填，每行一項）" required={false} />
      </Action>}
    {canCreateRecurrence && row.state === "closed" && owners.length > 0 &&
      <Action scope="target" label="建立再發關聯缺失" version={plan.version} onSaved={onSavePlan} submit={(form, intent) => {
        const ownerId = field(form, "owner");
        return api.post<Plan>(`/plans/${plan.id}/findings/${row.id}/recurrence`, {
          title: field(form, "title"), description: field(form, "description"), severity: field(form, "severity"),
          due_on: field(form, "due"), workpaper_id: row.workpaper_id, owner_id: ownerId,
          responsible_unit: owners.find((person) => person.id === ownerId)?.responsible_unit,
        }, intent, plan.version);
      }}>
        <Input label="再發缺失名稱" name="title" />
        <Note label="再發事實與要求" name="description" />
        <Choice label="缺失分級" name="severity" options={severities} defaultValue={row.severity} />
        <Input label="改善期限（UTC）" name="due" type="date" />
        <Choice name="owner" label="責任單位／承辦" options={Object.fromEntries(owners.map((person) =>
          [person.id, `${person.responsible_unit ? units[person.responsible_unit] : ""}／${person.label}`]))} />
      </Action>}
    <FindingExtension api={api} planId={plan.id} finding={row} version={plan.version} mode="decide"
      reviewerId={reviewerId} extension={extension} onLoaded={setExtension}
      onSaved={(saved, historical) => { onExtensionSaved?.(saved, historical); }} />
  </details>;
}

export function PlanDetail({ showReferrals, api, plan, owners, reviewers = [], onSave, onCreated, onExtensionSaved }: {
  api: AuditApi;
  plan: Plan;
  showReferrals?: boolean;
  owners: DirectoryActor[];
  onSave: (plan: Plan) => void;
  reviewers?: DirectoryActor[];
  onCreated?: (plan: Plan) => void;
  onExtensionSaved?: (saved: FindingExtensions, historical: boolean) => void;
}) {
  // AuditApi is bound to the signed-in fetcher. Discard the previous reader's
  // cursor, form and evidence before rendering a new identity or plan.
  const [session, setSession] = useState({ api, key: 0 });
  if (session.api !== api) setSession({ api, key: session.key + 1 });
  const [mode, setMode] = useState<ScreenMode>("all");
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

  const latestGap = plan.population_gaps?.at(-1);
  const latestSample = plan.samples.at(-1);
  const s201Badge = plan.state === "draft"
    ? { text: "計畫待核定", status: "warning" }
    : plan.evidence_pack
      ? { text: "樣本已鎖", status: "ready" }
      : latestGap && (!latestSample || Date.parse(latestGap.at) > Date.parse(latestSample.captured_at))
        ? { text: "母體不全", status: "warning" }
        : { text: planStates[plan.state], status: "normal" };
  const documented = new Set(plan.workpapers.flatMap((paper) => paper.sample_ids));
  const s202Badge = plan.access_requests?.length && !plan.access_requests.some((item) => item.state === "approve")
    ? { text: "調閱權限不足", status: "restricted" }
    : plan.workpapers.some((paper) => (paper.missing_evidence?.length ?? 0) > 0)
      ? { text: "原證據缺失", status: "warning" }
      : plan.evidence_pack && plan.samples.length > 0 && plan.samples.every((sample) => documented.has(sample.id))
        ? { text: "證據齊備", status: "ready" }
        : { text: "尚待取證", status: "normal" };
  const s203Badge = plan.findings.some((item) => Boolean(item.related_finding_id))
    ? { text: "已結案後再發", status: "restricted" }
    : plan.findings.some((item) => item.state === "returned" || item.original_overdue)
      ? { text: "逾期／退回", status: "warning" }
      : plan.findings.some((item) => item.state === "open" || item.state === "submitted")
        ? { text: "待改善／待複查", status: "normal" }
        : { text: plan.findings.length > 0 ? "缺失皆已結案" : "尚無缺失", status: "ready" };
  const showS201 = mode === "all" || mode === "S20.1";
  const showS202 = mode === "all" || mode === "S20.2";
  const showS203 = mode === "all" || mode === "S20.3";

  const detail = <section className="panel" key={`${session.key}:${plan.tenant_id}:${plan.id}:${plan.scope_sha256}`}>
    <h3>{plan.title}</h3>
    <UnknownCommands api={api} path={base} nested />
    <div className="audit-mode-bar" role="tablist" aria-label="稽核畫面模式">
      {([
        ["all", "全部模式"],
        ["S20.1", "S20.1 年度稽核計畫與抽樣"],
        ["S20.2", "S20.2 查核底稿與證據索引"],
        ["S20.3", "S20.3 缺失改善、獨立複查與報告"],
      ] as const).map(([key, label]) => <button key={key} type="button" role="tab" aria-selected={mode === key}
        onClick={() => setMode(key)}>{label}</button>)}
    </div>
    <div className="audit-badges" role="group" aria-label="畫面狀態摘要">
      <span className="audit-badge" data-status={s201Badge.status}>S20.1：{s201Badge.text}</span>
      <span className="audit-badge" data-status={s202Badge.status}>S20.2：{s202Badge.text}</span>
      <span className="audit-badge" data-status={s203Badge.status}>S20.3：{s203Badge.text}</span>
    </div>
    <p>{kinds[plan.kind]} · 計畫版本 {plan.version} · {planStates[plan.state]} · 制度狀態 {plan.policy_status} · {plan.objective}</p>
    {plan.supersedes_plan_id && <p>變更／緊急關聯原計畫：<code>{plan.supersedes_plan_id}</code> · 資源影響：{plan.resource_impact ?? "未填"}</p>}
    <p>來源期間 {plan.period_start} 至 {plan.period_end}（UTC，含起日、不含迄日）</p>
    <p>主辦 {plan.lead_id} · 指定複查 {plan.reviewer_id}</p>
    <ul>{plan.scopes.map((scope) => <li key={`${scope.aggregate_type}:${scope.aggregate_id}`}>
      {sources[scope.aggregate_type]} <code>{scope.aggregate_id}</code></li>)}</ul>
    <p>範圍 SHA-256 <code>{plan.scope_sha256}</code></p>

    {showS201 && <section aria-label="S20.1 年度稽核計畫與抽樣">
      <dl>{planningKeys.map((key) => <div key={key}><dt>{planningLabels[key]}</dt><dd>{plan[key] || "待補"}</dd></div>)}</dl>
      <p>方法與資源完整：{planningKeys.every((key) => plan[key]?.trim()) ? "是" : "否，須補齊後才能核定"}</p>
      {plan.approval && <p>核定 {plan.approval.at} · {plan.approval.actor_id} · {plan.approval.note}</p>}
      {plan.approval_returns && plan.approval_returns.length > 0 && <div className="audit-section">
        <h5>計畫退回修正紀錄</h5>
        <ol>{plan.approval_returns.map((entry) => <li key={entry.id}>
          {entry.at} · {entry.actor_id} · {entry.note}
        </li>)}</ol>
      </div>}
      {can("approve_audit_plan") && <>
        <Action scope="target" label="核定期間與主體" version={plan.version} onSaved={saveMatchingPlan}
          submit={(form, intent) => post("approval", { note: field(form, "note") }, intent)}><Note label="核定依據" /></Action>
        <Action scope="target" label="退回修正計畫" version={plan.version} onSaved={saveMatchingPlan}
          submit={(form, intent) => post("approval", { decision: "return", note: field(form, "note") }, intent)}>
          <Note label="退回原因與應補資源" />
        </Action>
      </>}
      {can("revise_audit_plan") && <Action scope="target" label="修正計畫草案" version={plan.version} onSaved={saveMatchingPlan}
        submit={(form, intent) => api.patch<Plan>(base, {
          kind: field(form, "kind"), title: field(form, "title"), objective: field(form, "objective"),
          period_start: field(form, "period_start"), period_end: field(form, "period_end"),
          reviewer_id: field(form, "reviewer"), scopes: readScopes(form), ...planningData(form),
        }, intent, plan.version)}>
        <Choice name="kind" label="計畫類型" options={kinds} defaultValue={plan.kind} />
        <Input name="title" label="計畫名稱" defaultValue={plan.title} />
        <Note name="objective" label="查核目的" defaultValue={plan.objective} />
        <PlanScopeFields api={api} key={plan.version} plan={plan} reviewers={reviewers} />
      </Action>}
      {can("sample_audit_evidence") && <>
        <SourceSelection key={plan.version} api={api} base={base} plan={plan} onSave={saveMatchingPlan} />
        <Action scope="target" label="要求補足母體" version={plan.version} onSaved={saveMatchingPlan}
          submit={(form, intent) => post("population-gaps", { note: field(form, "note") }, intent)}>
          <Note label="母體缺口說明與要求補足事項" />
        </Action>
      </>}
      <PopulationBasisPanel api={api} planId={plan.id} />
      {!independentReviewer && ["fieldwork", "evidence_ready", "reported"].includes(plan.state) && <Action scope="target" label="建立變更／緊急版本"
        version={plan.version} onSaved={onCreated ?? onSave}
        submit={(form, intent) => {
          const payload: Record<string, unknown> = {
            resource_impact: field(form, "resource_impact"), scopes: readScopes(form), ...planningData(form),
            period_start: field(form, "period_start"), period_end: field(form, "period_end"),
            reviewer_id: field(form, "reviewer"),
          };
          const nextTitle = field(form, "title");
          const nextObjective = field(form, "objective");
          if (nextTitle) payload.title = nextTitle;
          if (nextObjective) payload.objective = nextObjective;
          return api.post<Plan>(`${base}/amendments`, payload, intent, plan.version);
        }}>
        <PlanScopeFields api={api} key={plan.version} plan={plan} reviewers={reviewers} />
        <Input name="title" label="新版本名稱（選填）" required={false} />
        <Note name="objective" label="新範圍或緊急查核目的（選填）" required={false} />
        <Note name="resource_impact" label="範圍與資源影響" />
      </Action>}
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
    </section>}

    {showS202 && <section className="audit-section" aria-label="S20.2 查核底稿與證據索引">
      <AccessRequestsPanel api={api} plan={plan} onSavePlan={saveMatchingPlan} />
      <h4>查核底稿</h4>
      {!plan.workpapers.length && <p>尚無底稿。</p>}
      {plan.workpapers.map((row) => <details id={`audit-paper-${row.id}`} tabIndex={-1} key={row.id}>
        <summary>{row.title}{row.missing_evidence?.length ? " · 原證據缺失" : ""}</summary>
        <p>{row.procedure}</p>
        <p>{row.conclusion}</p>
        {typeof row.control_precedence_verified === "boolean" && <p>控制先於行為成立：{row.control_precedence_verified ? "是" : "否（查有後補或時序缺口）"}</p>}
        {row.limitations && <p>查核限制：{row.limitations}</p>}
        {row.missing_evidence && row.missing_evidence.length > 0 && <p>缺失原證據：{row.missing_evidence.map((item) =>
          `${item.kind}（${missingEvidenceStatuses[item.status] ?? item.status}${item.note ? `：${item.note}` : ""}）`).join("、")}</p>}
        <p>取證來源 {row.sample_ids.length ? refLinks("sample", row.sample_ids, samples) : "無（已記錄原證據缺失）"}</p>
        <WorkpaperResponsesPanel api={api} planId={plan.id} workpaperId={row.id} />
      </details>)}
      {can("create_audit_workpaper") && <Action scope="target" label="新增底稿" version={plan.version} onSaved={saveMatchingPlan} submit={(form, intent) => {
        const payload: Record<string, unknown> = {
          title: field(form, "title"), procedure: field(form, "procedure"), conclusion: field(form, "conclusion"),
          sample_ids: form.getAll("sample").map(String).filter(Boolean),
        };
        const precedence = field(form, "control_precedence_verified");
        if (precedence === "true") payload.control_precedence_verified = true;
        if (precedence === "false") payload.control_precedence_verified = false;
        const limitations = field(form, "limitations");
        if (limitations) payload.limitations = limitations;
        const missingKind = field(form, "missing_kind");
        const requested = field(form, "requested_owner_id");
        if (requested && !missingKind) throw new Error("要求原證據時須指出缺失原證據類型。");
        if (requested) payload.requested_owner_id = requested;
        if (missingKind) {
          const entry: Record<string, string> = { kind: missingKind, status: field(form, "missing_status") || "not_found" };
          const missingNote = field(form, "missing_note");
          if (missingNote) entry.note = missingNote;
          payload.missing_evidence = [entry];
        }
        return post("workpapers", payload, intent);
      }}>
        <Input label="底稿名稱" name="title" /><Note label="查核程序" name="procedure" /><Note label="查核結論" name="conclusion" />
        <label>關聯樣本（可多選；若無原證據請填寫下方缺失項目）<select name="sample" multiple>
          {Object.entries(samples).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
        </select></label>
        <label>控制是否先於行為成立（選填）<select name="control_precedence_verified" defaultValue="">
          <option value="">未指定</option>
          <option value="true">是</option>
          <option value="false">否（後補或時序缺口）</option>
        </select></label>
        <Note name="limitations" label="查核限制說明（選填）" required={false} />
        <Input name="missing_kind" label="缺失原證據類型（選填，例如 research_signature）" required={false} />
        <label>缺失狀態（選填）<select name="missing_status" defaultValue="not_found">
          {Object.entries(missingEvidenceStatuses).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
        </select></label>
        <label>要求原證據（新增底稿時指派）<select name="requested_owner_id" defaultValue="">
          <option value="">不另行要求</option>
          {owners.filter((owner) => owner.id !== plan.reviewer_id && owner.id !== plan.lead_id).map((owner) =>
            <option key={owner.id} value={owner.id}>{owner.label}</option>)}
        </select></label>
        <Note name="missing_note" label="缺失說明（選填）" required={false} />
      </Action>}
    </section>}

    {showS203 && <section className="audit-section" aria-label="S20.3 缺失改善、獨立複查與報告">
      <h4>缺失與改善</h4>
      {!plan.findings.length && <p>尚無缺失。</p>}
      {plan.findings.map((row) => <PlanFindingItem showReferrals={showReferrals} key={row.id} api={api} plan={plan} owners={owners} row={row}
        ownerLabel={names([row.owner_id])[row.owner_id] ?? row.owner_id}
        paperLinks={refLinks("paper", [row.workpaper_id], papers)}
        canReview={can("review_audit_finding")}
        canCreateRecurrence={can("create_audit_finding") || can("create_audit_recurrence_finding")}
        reviewerId={independentReviewer && row.owner_id !== plan.reviewer_id ? plan.reviewer_id : undefined}
        onSavePlan={saveMatchingPlan} onExtensionSaved={onExtensionSaved} />)}
      {can("create_audit_finding") && owners.length > 0 && <Action scope="target" label="指派分級缺失" version={plan.version} onSaved={saveMatchingPlan} submit={(form, intent) => {
        const ownerId = field(form, "owner");
        const priorPlan = field(form, "related_plan_id");
        const priorFinding = field(form, "related_finding_id");
        if (Boolean(priorPlan) !== Boolean(priorFinding)) throw new Error("請同時填寫原計畫及缺失編號。");
        return post("findings", {
          ...(priorPlan ? { related_plan_id: priorPlan, related_finding_id: priorFinding } : {}),
          title: field(form, "title"), description: field(form, "description"), severity: field(form, "severity"),
          due_on: field(form, "due"), workpaper_id: field(form, "paper"), owner_id: ownerId,
          responsible_unit: owners.find((person) => person.id === ownerId)?.responsible_unit,
        }, intent);
      }}>
        <Input label="缺失名稱" name="title" /><Note label="缺失與改善要求" name="description" />
        <Choice label="缺失分級" name="severity" options={severities} /><Input label="改善期限（UTC）" name="due" type="date" />
        <Input name="related_plan_id" label="跨計畫再發 · 原計畫 UUID（選填）" required={false} />
        <Input name="related_finding_id" label="跨計畫再發 · 原結案缺失 UUID（選填）" required={false} />
        <Choice name="paper" label="關聯底稿" options={papers} />
        <Choice name="owner" label="責任單位／承辦" options={Object.fromEntries(owners.map((person) =>
          [person.id, `${person.responsible_unit ? units[person.responsible_unit] : ""}／${person.label}`]))} />
      </Action>}

      <h4>董事會查核報告</h4>
      {[...(plan.report_history ?? []), ...(plan.report ? [plan.report] : [])].map((report) =>
        <details key={report.id}>
          <summary>董事會／申報回執 · {report.issued_at} · {report.note}</summary>
          <p>請依實際提交結果登錄。此處不會傳送報告給外部機構。</p>
          {(["board", "filing"] as const).map((channel) => {
            const entries = plan.report_deliveries?.filter((row) => row.report_id === report.id && row.channel === channel) ?? [];
            const stage = entries.length ? "received" : "sent";
            const destination = channel === "board" ? "董事會" : "申報";
            return <section key={channel}>
              <h5>{destination}</h5>
              {entries.map((row) => <p key={row.id}>{row.stage === "sent" ? "已送件" : "已收件"} · {row.reference} · {row.at} · {row.actor_id} · 附件 {row.asset_id}</p>)}
              {can("record_audit_report_delivery") && entries.length < 2 &&
                <Action scope="target" label={destination + (stage === "sent" ? "登錄送件" : "登錄收件")}
                  version={plan.version} onSaved={saveMatchingPlan} submit={(form, intent) => post("report-deliveries", {
                    report_id: report.id, report_sha256: report.report_sha256, channel, stage,
                    reference: field(form, "reference"), asset_id: field(form, "asset_id").toLowerCase(),
                  }, intent)}>
                  <Input name="reference" label="實際送件或收件編號" />
                  <Input name="asset_id" label="證明附件 UUID" max={36} />
                </Action>}
            </section>;
          })}
        </details>)}
      {plan.report_history?.map((report) => <details key={report.id}>
        <summary>{report.interim ? "期中風險報告" : "歷次結案報告"} · {report.issued_at} · 殘餘高風險 {report.residual_high_risk_count}</summary>
        <p>{report.note} · 當期到期 {report.due_count} · 按期改善率 {fmtRate(report.on_time_rate)}</p>
        <p>缺失 {refLinks("finding", report.finding_ids, findings)}</p>
        <code>{report.report_sha256}</code>
      </details>)}
      {plan.report ? <section>
        <p>{plan.report.note} · {plan.report.issued_at} · {plan.report.issued_by}</p>
        <p>查核範圍 <code>{plan.report.scope_sha256}</code> · 證據包 <code>{plan.report.evidence_pack_sha256}</code></p>
        <p>報告 SHA-256 <code>{plan.report.report_sha256}</code></p>
        <p>工時 {plan.report.collection_minutes} 分鐘 · 取證耗時 {plan.report.elapsed_seconds} 秒</p>
        {plan.report.policy_status && <p>
          治理指標（政策 {plan.report.policy_status}）：逾期數 {plan.report.overdue_count ?? 0} · 展延數 {plan.report.extended_count ?? 0} ·{" "}
          當期到期 {plan.report.due_count ?? "未記錄"} · 按期結案 {plan.report.on_time_closed_count ?? 0}（按期改善率 {fmtRate(plan.report.on_time_rate)}） ·{" "}
          再發數 {plan.report.recurrence_count ?? 0}（再發率 {fmtRate(plan.report.recurrence_rate)}） ·{" "}
          殘餘高風險 {plan.report.residual_high_risk_count ?? 0}
        </p>}
        <p>樣本 {refLinks("sample", plan.report.sample_ids, samples)}</p>
        <p>底稿 {refLinks("paper", plan.report.workpaper_ids, papers)}</p>
        <p>缺失 {plan.report.finding_ids.length ? refLinks("finding", plan.report.finding_ids, findings) : "無"}</p>
      </section> : can("issue_audit_report") ?
        <Action scope="target" label={plan.findings.some((item) => item.state !== "closed") ? "留存期中風險報告" : "留存董事會報告"}
          version={plan.version} onSaved={saveMatchingPlan} submit={(form, intent) => {
            const interim = plan.findings.some((item) => item.state !== "closed");
            const start = field(form, "due_start"), end = field(form, "due_end");
            if (Boolean(start) !== Boolean(end)) throw new Error("請填寫完整統計期間。");
            return post("reports", { note: field(form, "note"), ...(interim ? { interim } : {}),
              ...(start ? { due_start: start, due_end: end } : {}) }, intent);
          }}>
          <Note label="查核摘要" />
          <p>到期統計預設使用核定計畫期間。期中報告保留未結風險，不變更改善狀態。</p>
          <Input name="due_start" label="到期統計起日（含）" type="date" required={false} />
          <Input name="due_end" label="到期統計迄日（不含）" type="date" required={false} />
        </Action> :
        <p>證據封存、各樣本完成底稿且缺失皆經獨立結案後，由主辦留存報告。</p>}
    </section>}
  </section>;
  return <PlanTenant.Provider value={plan.tenant_id}>{detail}</PlanTenant.Provider>;
}
