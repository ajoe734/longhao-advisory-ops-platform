import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { navigate, type DevIdentity } from "./runtime";

export interface WorkspaceLink {
  key: string;
  label: string;
  path: string | null;
  frames?: readonly string[];
  requiredRoles: readonly string[];
  unavailableReason?: string;
}

export interface WorkItem {
  work_item_id: string;
  workspace: string;
  work_type: string;
  title: string;
  source: string;
  subject: string;
  reason: string;
  assignee: string;
  due_at: string | null;
  priority: "low" | "normal" | "high" | "urgent";
  status: "in_progress" | "ready_for_decision" | "waiting_person" | "waiting_external" | "blocked" | "unknown_external_result" | "completed";
  next_step: string;
  open_path: string;
  correlation_reference: string | null;
  safe_recovery: string | null;
}

interface WorklistResponse {
  items: WorkItem[];
  team_summary?: {
    generated_at: string;
    scope: string;
    open_count: number;
    unknown_external_count: number;
  };
}

type Filter = "all" | "ready_for_decision" | "waiting_external" | "blocked" | "unknown_external_result" | "completed";
type ViewState =
  | { kind: "loading" }
  | { kind: "ready"; value: WorklistResponse }
  | { kind: "denied"; reference: string }
  | { kind: "failed"; reference: string };

const WORKLIST_CONTEXT_KEY = "longhao.admin.worklist-context";

export const WORKSPACE_NAVIGATION: readonly WorkspaceLink[] = [
  { key: "work", label: "我的工作", frames: ["S00.1"], path: "/work", requiredRoles: [] },
  { key: "customer", label: "客戶與申辦", frames: ["S00.2", "S01.1", "S01.2", "S03.1", "S03.2", "S04.1", "S04.2", "S04.3"], path: "/customers", requiredRoles: ["cms_operator", "cms_supervisor", "contract_operator", "contract_supervisor", "company_acceptor", "kyc_reviewer", "suitability_reviewer"] },
  { key: "portfolio", label: "投資組合與訂閱", frames: ["S02.1", "S02.2", "S09.1", "S09.2", "S10.1", "S10.2"], path: "/catalog", requiredRoles: ["research_supervisor", "analyst", "compliance_reviewer"], unavailableReason: "模型 Portfolio 型錄尚待工作區掛載。" },
  { key: "research", label: "研究與決策", frames: ["S05.1", "S05.2", "S06.1", "S06.2", "S07.1", "S07.2"], path: "/research/candidates", requiredRoles: ["analyst", "analyst_reviewer", "analyst_signer", "research_supervisor"] },
  { key: "delivery", label: "發布與交付", frames: ["S08.1", "S08.2"], path: "/deliveries", requiredRoles: ["delivery_operator", "delivery_supervisor", "analyst_signer"] },
  { key: "crm", label: "業務機會與績效", frames: ["S11.1", "S11.2", "S11.3", "S12.1", "S12.2", "S12.3", "S12.4", "S13.1", "S13.2", "S13.3"], path: "/crm/worklists", requiredRoles: ["sales", "sales_supervisor", "marketing"] },
  { key: "support", label: "服務與客服", frames: ["S14.1", "S14.2", "S14.3"], path: "/support", requiredRoles: ["service_agent", "service_supervisor"] },
  { key: "finance", label: "財會與獎金", frames: ["S15.1", "S15.2", "S15.3", "S15.4", "S15.5", "S16.1", "S16.2", "S16.3"], path: "/finance/reconciliation", requiredRoles: ["finance_operator", "finance_checker", "commission_operator", "commission_approver", "payroll_operator"] },
  { key: "aml", label: "法遵與 AML", frames: ["S17.1", "S17.2", "S17.3", "S18.1", "S18.2", "S18.3"], path: "/aml/cases", requiredRoles: ["aml_officer", "aml_supervisor", "compliance_reviewer", "compliance_supervisor"] },
  { key: "people", label: "人員與權限", frames: ["S19.1", "S19.2", "S19.3", "S21.1"], path: "/admin/access", requiredRoles: ["hr_operator", "platform_admin"] },
  { key: "audit", label: "內部稽核", frames: ["S20.1", "S20.2", "S20.3"], path: "/audit/evidence", requiredRoles: ["internal_auditor"] },
  { key: "operations", label: "系統與資安", frames: ["S21.2", "S21.3"], path: "/operations/jobs", requiredRoles: ["platform_admin"] },
  { key: "analytics", label: "經營分析", frames: ["S21.4"], path: "/crm/funnel", requiredRoles: ["sales_supervisor", "finance_checker", "internal_auditor"] },
];

interface WorklistContext {
  filter: Filter;
  scrollY: number;
  focusId: string | null;
}

function loadContext(identityKey: string): WorklistContext {
  try {
    const parsed = JSON.parse(window.sessionStorage.getItem(`${WORKLIST_CONTEXT_KEY}:${identityKey}`) ?? "{}") as Partial<WorklistContext>;
    return {
      filter: isFilter(parsed.filter) ? parsed.filter : "all",
      scrollY: Number.isFinite(parsed.scrollY) ? Number(parsed.scrollY) : 0,
      focusId: typeof parsed.focusId === "string" ? parsed.focusId : null,
    };
  } catch {
    return { filter: "all", scrollY: 0, focusId: null };
  }
}

function isFilter(value: unknown): value is Filter {
  return value === "all" || value === "ready_for_decision" || value === "waiting_external" || value === "blocked" || value === "unknown_external_result" || value === "completed";
}

/** Public shell API for feature screens to retain list context before deep-linking. */
export function preserveWorkListContext(identityKey: string, filter: Filter, focusId: string | null): void {
  try {
    const next: WorklistContext = { filter, focusId, scrollY: window.scrollY };
    window.sessionStorage.setItem(`${WORKLIST_CONTEXT_KEY}:${identityKey}`, JSON.stringify(next));
  } catch {
    // The route still works when storage is unavailable; only enhanced restoration is lost.
  }
}

/** Public shell API for feature detail screens to return to the originating work list. */
export function returnToWorkList(): void {
  navigate("/work");
}

export function hasWorkListContext(identityKey: string): boolean {
  return loadContext(identityKey).focusId !== null;
}

export function hasAmlRole(identity: DevIdentity | null): boolean {
  return identity?.roles.some((role) => role === "aml_officer" || role === "aml_supervisor") ?? false;
}

export function workspaceNavigation(identity: DevIdentity | null, isMounted: (path: string) => boolean): readonly WorkspaceLink[] {
  if (!identity) return WORKSPACE_NAVIGATION.filter((entry) => entry.key === "work");
  const admin = identity.roles.includes("platform_admin");
  return WORKSPACE_NAVIGATION
    .filter((entry) => entry.key === "aml" ? hasAmlRole(identity)
      : admin || entry.requiredRoles.length === 0 || entry.requiredRoles.some((role) => identity.roles.includes(role)))
    .map((entry) => entry.path && !isMounted(entry.path) ? { ...entry, path: null } : entry);
}

function statusLabel(status: WorkItem["status"]): string {
  return {
    in_progress: "處理中",
    ready_for_decision: "待我決定",
    waiting_person: "等待人員",
    waiting_external: "等待外部結果",
    blocked: "逾期或阻塞",
    unknown_external_result: "外部結果未知",
    completed: "近期完成",
  }[status];
}

function dueAt(value: string | null): string {
  if (!value) return "未設定期限";
  return new Intl.DateTimeFormat("zh-TW", {
    dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Taipei",
  }).format(new Date(value));
}

async function readWorkItems(fetcher: typeof fetch, signal: AbortSignal): Promise<WorklistResponse> {
  const response = await fetcher("/api/v1/work-items", { headers: { Accept: "application/json" }, signal });
  const body = await response.json().catch(() => ({})) as WorklistResponse & { code?: string; correlation_id?: string };
  if (response.status === 401 || response.status === 403) throw new WorklistLoadError("denied", body.correlation_id ?? body.code ?? "WORKSPACE_ACCESS_DENIED");
  if (!response.ok) throw new WorklistLoadError("failed", body.correlation_id ?? body.code ?? `WORKLIST_HTTP_${response.status}`);
  if (!Array.isArray(body.items)) throw new WorklistLoadError("failed", "WORKLIST_RESPONSE_INVALID");
  return body;
}

class WorklistLoadError extends Error {
  constructor(readonly kind: "denied" | "failed", readonly reference: string) {
    super(reference);
  }
}

export function ReturnToWorkListButton() {
  return <button className="return-worklist" type="button" onClick={returnToWorkList}>返回原工作清單</button>;
}

export function Workbench({ fetcher, identity }: { fetcher: typeof fetch; identity: DevIdentity | null }) {
  const identityKey = identity?.key ?? "anonymous";
  const initialContext = useMemo(() => loadContext(identityKey), [identityKey]);
  const [filter, setFilter] = useState<Filter>(initialContext.filter);
  const [state, setState] = useState<ViewState>({ kind: "loading" });
  const [request, setRequest] = useState(0);
  const restoreConsumed = useRef(false);

  useEffect(() => {
    if (!identity) return;
    const controller = new AbortController();
    setState({ kind: "loading" });
    readWorkItems(fetcher, controller.signal)
      .then((value) => { if (!controller.signal.aborted) setState({ kind: "ready", value }); })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof WorklistLoadError) setState({ kind: error.kind, reference: error.reference });
        else setState({ kind: "failed", reference: error instanceof Error ? error.message : "WORKLIST_UNAVAILABLE" });
      });
    return () => controller.abort();
  }, [fetcher, identity, request]);

  useLayoutEffect(() => {
    if (!initialContext.focusId || restoreConsumed.current) return;
    if (state.kind === "ready") {
      restoreConsumed.current = true;
      document.getElementById(initialContext.focusId)?.focus({ preventScroll: true });
      window.scrollTo({ top: initialContext.scrollY, behavior: "auto" });
      return;
    }

    // The shorter loading view can clamp the detail scroll position and queue a
    // scroll event. Only a change from this layout (or fresh input) cancels return.
    const startY = window.scrollY;
    const cancel = () => { restoreConsumed.current = true; };
    const onScroll = () => { if (window.scrollY !== startY) cancel(); };
    const onKey = (event: KeyboardEvent) => {
      if (["Tab", "ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "].includes(event.key)) cancel();
    };
    const controller = new AbortController();
    const options = { capture: true, passive: true, signal: controller.signal };
    window.addEventListener("focusin", cancel, options);
    window.addEventListener("keydown", onKey, options);
    window.addEventListener("wheel", cancel, options);
    window.addEventListener("touchmove", cancel, options);
    window.addEventListener("scroll", onScroll, options);
    return () => controller.abort();
  }, [initialContext, state.kind]);

  const updateFilter = (next: Filter) => {
    setFilter(next);
    preserveWorkListContext(identityKey, next, null);
  };
  const open = (item: WorkItem) => {
    preserveWorkListContext(identityKey, filter, item.work_item_id);
    navigate(item.open_path);
  };

  if (!identity || state.kind === "loading") {
    return <section className="panel worklist-state" aria-busy="true"><h3>正在載入我的工作</h3><p>正在確認可見工作區與待辦。</p></section>;
  }
  if (state.kind === "denied") {
    return <section className="panel error worklist-state" role="alert"><h3>沒有工作台權限</h3><p>此身分無法查看內部待辦。參考代碼：{state.reference}</p></section>;
  }
  if (state.kind === "failed") {
    return <section className="panel error worklist-state" role="alert"><h3>工作清單載入失敗</h3><p>這不是空清單。參考代碼：{state.reference}</p><button type="button" onClick={() => setRequest((value) => value + 1)}>重新載入</button></section>;
  }

  const visible = filter === "all" ? state.value.items : state.value.items.filter((item) => item.status === filter);
  return (
    <section className="workbench" aria-label="我的工作">
      <div className="worklist-controls" aria-label="工作清單篩選">
        <label>顯示狀態
          <select value={filter} onChange={(event) => updateFilter(event.target.value as Filter)}>
            <option value="all">全部待辦</option>
            <option value="ready_for_decision">待我決定</option>
            <option value="waiting_external">等待外部結果</option>
            <option value="unknown_external_result">外部結果未知</option>
            <option value="blocked">逾期或阻塞</option>
            <option value="completed">近期完成</option>
          </select>
        </label>
        <span aria-live="polite">{visible.length} 項工作</span>
      </div>
      {state.value.team_summary && (
        <aside className="team-summary" aria-label="團隊成效摘要">
          <strong>團隊成效摘要</strong><span>{state.value.team_summary.open_count} 項可見工作／{state.value.team_summary.unknown_external_count} 項外部結果待查</span>
          <small>{state.value.team_summary.scope}・更新於 {dueAt(state.value.team_summary.generated_at)}</small>
        </aside>
      )}
      {visible.length === 0 ? (
        <section className="panel worklist-state"><h3>目前沒有符合條件的工作</h3><p>可調整篩選條件，或稍後重新載入。這個狀態只在清單成功載入後顯示。</p></section>
      ) : (
        <div className="work-items" aria-live="polite">
          {visible.map((item) => (
            <article className={`work-item status-${item.status}`} key={item.work_item_id} tabIndex={-1} id={item.work_item_id}>
              <header><span className="work-type">{item.workspace}・{item.work_type}</span><span className={`badge priority-${item.priority}`}>{statusLabel(item.status)}</span></header>
              <h3>{item.title}</h3>
              <dl>
                <div><dt>來源</dt><dd>{item.source}</dd></div><div><dt>對象</dt><dd>{item.subject}</dd></div>
                <div><dt>原因</dt><dd>{item.reason}</dd></div><div><dt>負責人</dt><dd>{item.assignee}</dd></div>
                <div><dt>期限</dt><dd>{dueAt(item.due_at)}</dd></div><div><dt>下一步</dt><dd>{item.next_step}</dd></div>
              </dl>
              {item.status === "unknown_external_result" && <p className="unknown-result"><strong>結果未知：</strong>{item.safe_recovery}（{item.correlation_reference}）</p>}
              <button type="button" onClick={() => open(item)}>開啟工作</button>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
