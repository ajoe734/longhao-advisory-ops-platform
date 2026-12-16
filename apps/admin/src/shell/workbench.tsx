import { useCandidateDecisions } from "../screens/candidateDecisions";
import { INBOX_PATH } from "../features/decision/view";
import { ActionBar, StatePanel } from "./states";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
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
  assigned_to_other?: boolean;
  due_at: string | null;
  priority: "low" | "normal" | "high" | "urgent";
  status: "in_progress" | "ready_for_decision" | "waiting_person" | "waiting_external" | "blocked" | "unknown_external_result" | "completed";
  next_step: string;
  open_path: string;
  pool_customer_id?: string;
  review_case_id?: string;
  correlation_reference: string | null;
  sent_at?: string | null;
  last_query_at?: string | null;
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

type Sort = "source" | "due" | "priority";
type Filter = "mine" | "overdue" | "all" | "ready_for_decision" | "waiting_external" | "blocked" | "unknown_external_result" | "completed";
type ViewState =
  | { kind: "loading" }
  | { kind: "ready"; value: WorklistResponse; refreshing?: boolean }
  | { kind: "denied"; reference: string }
  | { kind: "failed"; reference: string };

const WORKLIST_CONTEXT_KEY = "longhao.admin.worklist-context";

// M05 list_research_candidates has a narrower role set than the decision inbox.
const candidateReaderRoles = ["analyst", "analyst_reviewer"] as const;

export function canReadResearchCandidates(identity: DevIdentity | null): boolean {
  return identity !== null && candidateReaderRoles.some(role => identity.roles.includes(role));
}

export const WORKSPACE_NAVIGATION: readonly WorkspaceLink[] = [
  { key: "work", label: "我的工作", frames: ["S00.1"], path: "/work", requiredRoles: [] },
  { key: "customer", label: "客戶與申辦", frames: ["S00.2", "S01.1", "S01.2", "S03.1", "S03.2", "S04.1", "S04.2", "S04.3"], path: "/customers", requiredRoles: ["cms_operator", "sales", "service_agent", "contract_operator", "company_acceptor"] },
  { key: "portfolio", label: "投資組合與訂閱", frames: ["S02.1", "S02.2", "S09.1", "S09.2", "S10.1", "S10.2"], path: "/catalog", requiredRoles: ["product_operator", "research_supervisor", "compliance_reviewer", "compliance_supervisor", "member_portfolio_advisor", "member_portfolio_supervisor"] },
  { key: "research", label: "研究與決策", frames: ["S05.1", "S05.2", "S06.1", "S06.2", "S07.1", "S07.2"], path: "/research/candidates", requiredRoles: [...candidateReaderRoles, "research_supervisor"] },
  { key: "delivery", label: "發布與交付", frames: ["S08.1", "S08.2"], path: "/deliveries", requiredRoles: ["delivery_operator", "service_agent"] },
  { key: "crm", label: "業務機會與績效", frames: ["S11.1", "S11.2", "S11.3", "S12.1", "S12.2", "S12.3", "S12.4", "S13.1", "S13.2", "S13.3"], path: "/crm/worklists", requiredRoles: ["sales", "sales_supervisor", "marketing"] },
  { key: "support", label: "服務與客服", frames: ["S14.1", "S14.2", "S14.3"], path: "/support", requiredRoles: ["service_agent", "service_supervisor", "analyst", "compliance_reviewer"] },
  { key: "finance", label: "財會與獎金", frames: ["S15.1", "S15.2", "S15.3", "S15.4", "S15.5", "S16.1", "S16.2", "S16.3"], path: "/finance/reconciliation", requiredRoles: ["finance_operator", "finance_checker", "commission_operator", "commission_approver", "payroll_operator"] },
  { key: "aml", label: "法遵與 AML", frames: ["S17.1", "S17.2", "S17.3", "S18.1", "S18.2", "S18.3"], path: "/aml/cases", requiredRoles: ["aml_officer", "aml_supervisor", "compliance_reviewer", "compliance_supervisor", "marketing", "internal_auditor"] },
  { key: "people", label: "人員與權限", frames: ["S19.1", "S19.2", "S19.3", "S21.1"], path: "/admin/access", requiredRoles: ["hr_operator", "hr_supervisor", "platform_admin", "cms_supervisor", "contract_supervisor", "kyc_reviewer", "suitability_reviewer", "suitability_authorizer", "analyst_signer", "delivery_supervisor"] },
  { key: "audit", label: "內部稽核", frames: ["S20.1", "S20.2", "S20.3"], path: "/audit/evidence", requiredRoles: ["internal_auditor", "control_remediation_owner"] },
  { key: "operations", label: "系統與資安", frames: ["S21.2", "S21.3"], path: "/operations/jobs", requiredRoles: ["platform_admin"] },
  { key: "analytics", label: "經營分析", frames: ["S21.4"], path: "/crm/funnel", requiredRoles: ["finance_operator", "finance_checker", "research_supervisor", "analyst_reviewer", "suitability_reviewer", "sales_supervisor", "marketing", "delivery_operator", "service_agent", "service_supervisor", "internal_auditor", "platform_admin"] },
];

interface WorklistContext {
  sort?: Sort;
  filter: Filter;
  scrollY: number;
  focusId: string | null;
}

function loadContext(identityKey: string): WorklistContext {
  try {
    const parsed = JSON.parse(window.sessionStorage.getItem(`${WORKLIST_CONTEXT_KEY}:${identityKey}`) ?? "{}") as Partial<WorklistContext>;
    return {
      sort: parsed.sort === "priority" || parsed.sort === "due" ? parsed.sort : "source",
      filter: isFilter(parsed.filter) ? parsed.filter : "all",
      scrollY: Number.isFinite(parsed.scrollY) ? Number(parsed.scrollY) : 0,
      focusId: typeof parsed.focusId === "string" ? parsed.focusId : null,
    };
  } catch {
    return { filter: "all", scrollY: 0, focusId: null };
  }
}

function isFilter(value: unknown): value is Filter {
  return value === "mine" || value === "overdue" || value === "all" || value === "ready_for_decision" || value === "waiting_external" || value === "blocked" || value === "unknown_external_result" || value === "completed";
}

/** Public shell API for feature screens to retain list context before deep-linking. */
export function preserveWorkListContext(identityKey: string, filter: Filter, focusId: string | null, sort: Sort = "source"): void {
  try {
    const next: WorklistContext = { filter, focusId, sort, scrollY: window.scrollY };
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
  const has = (...roles: string[]) => roles.some(role => identity.roles.includes(role));
  return WORKSPACE_NAVIGATION
    .filter(entry => !entry.requiredRoles.length || has(...entry.requiredRoles))
    .map(entry => {
      if (entry.key === "research" && !canReadResearchCandidates(identity)) return { ...entry, path: INBOX_PATH };
      if (entry.key === "aml" && !hasAmlRole(identity)) return { ...entry, path: "/compliance" };
      if (entry.key === "finance" && !has("finance_operator", "finance_checker")) return { ...entry, path: "/commissions" };
      if (entry.key === "customer" && !has("cms_operator", "sales", "service_agent")) return { ...entry, path: "/applications" };
      if (entry.key === "portfolio" && has("member_portfolio_advisor", "member_portfolio_supervisor") &&
        !has("product_operator", "research_supervisor", "compliance_reviewer", "compliance_supervisor")) {
        return { ...entry, path: "/entitlements" };
      }
      return entry;
    })
    .map((entry) => entry.path && !isMounted(entry.path) ? { ...entry, path: null } : entry);
}

function statusLabel(status: WorkItem["status"]): string {
  return {
    in_progress: "處理中",
    ready_for_decision: "待我決定",
    waiting_person: "等待人員",
    waiting_external: "等待外部結果",
    blocked: "阻塞",
    unknown_external_result: "外部結果未知",
    completed: "近期完成",
  }[status];
}

function dueAt(value: string | null): string {
  if (!value || !Number.isFinite(Date.parse(value))) return "未設定期限";
  return new Intl.DateTimeFormat("zh-TW", {
    dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Taipei",
  }).format(new Date(value)) + "（臺北）";
}

async function readWorkItems(fetcher: typeof fetch, signal: AbortSignal): Promise<WorklistResponse> {
  const response = await fetcher("/api/v1/work-items", { headers: { Accept: "application/json" }, signal });
  const body = await response.json().catch(() => null) as (WorklistResponse & { code?: string; correlation_id?: string }) | null;
  if (response.status === 401 || response.status === 403) throw new WorklistLoadError("denied", body?.correlation_id ?? body?.code ?? "WORKSPACE_ACCESS_DENIED");
  if (!response.ok) throw new WorklistLoadError("failed", body?.correlation_id ?? body?.code ?? `WORKLIST_HTTP_${response.status}`);
  if (!Array.isArray(body?.items) || body.items.some(item => !item ||
    ![item.work_item_id, item.title, item.source, item.reason, item.assignee, item.subject, item.next_step,
      item.workspace, item.work_type, item.open_path].every(field => typeof field === "string") ||
    !item.open_path.startsWith("/") || !Object.hasOwn(priority, item.priority) || typeof statusLabel(item.status) !== "string" ||
    [item.review_case_id, item.safe_recovery, item.correlation_reference, item.due_at, item.sent_at, item.last_query_at]
      .some(value => value != null && typeof value !== "string"))) throw new WorklistLoadError("failed", "WORKLIST_RESPONSE_INVALID");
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

const priority = { urgent: 0, high: 1, normal: 2, low: 3 };
const filters: Record<Filter, string> = {
  all: "全部工作", mine: "待我處理", ready_for_decision: "待我決定", waiting_external: "等待外部結果",
  overdue: "逾期", blocked: "阻塞", unknown_external_result: "外部結果未知", completed: "近期完成",
};

// Queries can contain identifiers. Keep them out of URLs and web storage.
const searches = new WeakMap<DevIdentity, string>();

export function canReadCompanyPool(identity: DevIdentity | null) {
  return identity?.roles.some(role => role === "sales" || role === "sales_supervisor") ?? false;
}

export function Workbench({ fetcher, identity }: { fetcher: typeof fetch; identity: DevIdentity | null }) {
  const identityKey = identity?.key ?? "anonymous";
  const initialContext = useMemo(() => loadContext(identityKey), [identityKey]);
  const [filter, setFilter] = useState<Filter>(initialContext.filter);
  const [state, setState] = useState<ViewState>({ kind: "loading" });
  const [sort, setSort] = useState<Sort>(initialContext.sort ?? "source");
  const [query, setQuery] = useState(() => identity ? searches.get(identity) ?? "" : "");
  const [selected, setSelected] = useState(initialContext.focusId);
  const [snapshot, setSnapshot] = useState<{ at: string; items: WorkItem[] }>();
  const [request, setRequest] = useState(0);
  const restoreConsumed = useRef(false);
  // Tracks the work-item row the current return/refresh cycle intends to keep focused.
  // Seeded from the saved return context; updated to whatever row the user focuses next,
  // and cleared once focus moves outside the list (search, nav, …) so a later disappearance
  // never steals focus back from somewhere the user chose deliberately.
  const trackedRowId = useRef<string | null>(initialContext.focusId);
  // Set whenever the user scrolls/pages/wheels while a fetch (initial or refresh) is in
  // flight: they are already navigating on their own, so the redirect effect below must not
  // pull focus back once that fetch lands. Reset at the start of every such cycle.
  const suppressFocusRedirect = useRef(false);
  const reload = () => setRequest(value => value + 1);
  const { decisions } = useCandidateDecisions(reload);

  useLayoutEffect(() => {
    if (!identity) return;
    const controller = new AbortController();
    // App keys the workbench by identity. Keep this session's controls and keyed rows mounted.
    setState(previous => previous.kind === "ready" ? { ...previous, refreshing: true } : { kind: "loading" });
    readWorkItems(fetcher, controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        setSnapshot({ at: new Date().toISOString(), items: value.items });
        setState({ kind: "ready", value });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof WorklistLoadError && error.kind === "denied") {
          setSnapshot(undefined);
          searches.delete(identity);
          setQuery("");
        }
        if (error instanceof WorklistLoadError) setState({ kind: error.kind, reference: error.reference });
        else setState({ kind: "failed", reference: error instanceof Error ? error.message : "WORKLIST_UNAVAILABLE" });
      });
    return () => controller.abort();
  }, [fetcher, identity, identityKey, request]);

  useLayoutEffect(() => {
    if (!initialContext.focusId || restoreConsumed.current) return;
    if (state.kind === "ready") {
      restoreConsumed.current = true;
      // The saved row may be gone (filtered out, or resolved away while the user was reading
      // elsewhere) even though the rest of a long list kept its order and the old scroll
      // coordinate is still a meaningful reading position. Restore it regardless — the browser
      // clamps to what a shorter page can actually scroll to — and let the redirect effect
      // below hand focus to whatever row occupies that position when the exact row is
      // missing, instead of snapping back to the top.
      window.scrollTo({ top: initialContext.scrollY, behavior: "auto" });
      document.getElementById(initialContext.focusId)?.focus({ preventScroll: true });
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

  useLayoutEffect(() => {
    const onFocusIn = (event: FocusEvent) => {
      const target = event.target instanceof HTMLElement ? event.target : null;
      trackedRowId.current = target?.closest<HTMLElement>(".work-item[id]")?.id ?? null;
    };
    window.addEventListener("focusin", onFocusIn);
    return () => window.removeEventListener("focusin", onFocusIn);
  }, []);

  // Give every loading/refresh cycle its own chance to be cancelled: scrolling, paging or
  // wheeling while a fetch is in flight means the user is already navigating on their own, so
  // the redirect effect below must not pull focus back once that fetch lands.
  const isLoadingOrRefreshing = state.kind === "loading" || (state.kind === "ready" && Boolean(state.refreshing));
  useLayoutEffect(() => {
    if (!isLoadingOrRefreshing) return;
    suppressFocusRedirect.current = false;
    const startY = window.scrollY;
    const cancel = () => { suppressFocusRedirect.current = true; };
    const onScroll = () => { if (window.scrollY !== startY) cancel(); };
    const onKey = (event: KeyboardEvent) => {
      if (["Tab", "ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "].includes(event.key)) cancel();
    };
    const controller = new AbortController();
    const options = { capture: true, passive: true, signal: controller.signal };
    window.addEventListener("keydown", onKey, options);
    window.addEventListener("wheel", cancel, options);
    window.addEventListener("touchmove", cancel, options);
    window.addEventListener("scroll", onScroll, options);
    return () => controller.abort();
  }, [isLoadingOrRefreshing]);

  // Returning to (or refreshing) the worklist can remove the row that currently holds
  // focus — the saved row never matched after a filter/status change, or a decision that
  // resolved after the user navigated back excluded it. The browser then drops focus to
  // <body>. Hand it to the first visible row, or the empty state's control if none remain,
  // without touching focus the user has already moved elsewhere, the scroll position, or a
  // cycle the user explicitly cancelled by scrolling/paging themselves.
  useLayoutEffect(() => {
    if (state.kind !== "ready" || state.refreshing) return;
    if (document.activeElement !== document.body) return;
    const lost = trackedRowId.current;
    if (!lost || document.getElementById(lost)) return;
    if (suppressFocusRedirect.current) { trackedRowId.current = null; return; }
    // Stay where the user is reading: take the row that moved into the lost row's place,
    // not the top of a long list that may be thousands of pixels off screen.
    const rows = [...document.querySelectorAll<HTMLElement>(".workbench .work-item")];
    const row = rows.find(item => item.getBoundingClientRect().top >= 0) ?? rows[rows.length - 1];
    if (row) {
      trackedRowId.current = row.id;
      row.focus({ preventScroll: true });
      return;
    }
    trackedRowId.current = null;
    document.querySelector<HTMLElement>('.workbench [data-state="empty"] button')?.focus({ preventScroll: true });
  });

  const update = (next: Filter, order: Sort, text: string) => {
    setFilter(next);
    setSort(order);
    setQuery(text);
    if (identity) searches.set(identity, text);
    setSelected(null);
    preserveWorkListContext(identityKey, next, null, order);
  };
  const openAction = (item: WorkItem, openReview = item.status !== "ready_for_decision") => {
    if (item.work_type === "company_pool" && (item.open_path === "/crm/worklists" || !canReadCompanyPool(identity))) {
      return undefined;
    }
    return () => {
      preserveWorkListContext(identityKey, filter, item.work_item_id, sort);
      if (item.review_case_id && openReview) {
        navigate("/reviews/" + encodeURIComponent(item.review_case_id));
        return;
      }
      if (item.open_path === "/crm/worklists" && item.work_item_id.startsWith("crm:")) {
        navigate(item.open_path + "?" + new URLSearchParams({ item: item.work_item_id.slice(4) }));
        return;
      }
      const customer = item.open_path === "/ownership/pool" && item.pool_customer_id;
      navigate(customer ? item.open_path + "?" + new URLSearchParams({ customer }) : item.open_path);
    };
  };
  if (!identity || state.kind === "loading") return <StatePanel kind="loading" title="正在載入我的工作" />;
  if (state.kind === "denied") return <StatePanel kind="denied" title="沒有工作台權限" reference={state.reference} />;
  const matching = (item: WorkItem) => {
    if (![item.title, item.source, item.subject, item.reason, item.assignee, item.next_step]
      .some(text => text.toLowerCase().includes(query.trim().toLowerCase()))) return false;
    if (filter === "mine") return (item.assigned_to_other === false || item.assignee === identity.actor_id) && item.status === "in_progress";
    if (filter === "overdue") return item.status !== "completed" && item.due_at && Date.parse(item.due_at) < Date.now();
    return filter === "all" || item.status === filter;
  };
  if (state.kind === "failed") return <StatePanel kind="failed" reference={state.reference} retry={reload}
    previous={snapshot && { at: dueAt(snapshot.at), content: <ul>{snapshot.items.filter(matching).map(item =>
      <li key={item.work_item_id}>{item.title}・{item.assignee}・{statusLabel(item.status)}</li>)}</ul> }} />;

  const refreshing = state.refreshing ?? false;
  const visible = state.value.items.filter(matching);
  if (sort === "priority") visible.sort((a, b) => priority[a.priority] - priority[b.priority]);
  if (sort === "due") visible.sort((a, b) =>
    (a.due_at ? Date.parse(a.due_at) : Infinity) - (b.due_at ? Date.parse(b.due_at) : Infinity));
  const current = visible.find(item => item.work_item_id === selected) ?? visible[0];
  const updated = dueAt(snapshot?.at ?? null);
  return (
    <section className="workbench" aria-label="我的工作">
      <div className="worklist-controls" aria-label="工作清單篩選">
        <label>搜尋工作<input type="search" value={query} onChange={e => update(filter, sort, e.target.value)} /></label>
        <label>顯示狀態
          <select value={filter} onChange={e => update(e.target.value as Filter, sort, query)}>
            {Object.entries(filters).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <label>排序<select value={sort} onChange={e => update(filter, e.target.value as Sort, query)}>
          <option value="source">原始順序</option><option value="due">期限先後</option><option value="priority">優先序</option>
        </select></label>
        <span aria-live="polite">{refreshing && "更新中，暫停開啟工作・"}{visible.length} 項工作・資料更新 {updated}</span>
        <button type="button" onClick={reload}>更新清單</button>
      </div>
      {[...decisions].map(([id, decision]) => {
        if (decision === "pending") return <p key={id} role="status">候選 {id} 拒絕送出中，完成後將更新清單。</p>;
        const conflict = "conflict" in decision;
        return <p key={id} role="alert">
          候選 {id} {conflict ? "版本已更新，請先比較差異。" : "unknown" in decision ? "拒絕結果未知，請查詢原件，勿重送。" : "拒絕失敗，請查詢原件。"}
          <button type="button" onClick={() => {
            preserveWorkListContext(identityKey, filter, "research:" + id, sort);
            navigate("/research/candidates/" + encodeURIComponent(id));
          }}>{conflict ? "開啟原件比較" : "查詢原件"}</button>
        </p>;
      })}
      {!current ? <StatePanel kind="empty" scope={filters[filter] + (query ? "・" + query : "")}
        updated={updated} clear={() => update("all", "source", "")} /> :
        <div className="work-layout" aria-busy={refreshing} aria-disabled={refreshing}
          onClickCapture={event => {
            if (!refreshing) return;
            event.preventDefault();
            event.stopPropagation();
          }}>
          <div className="work-items" aria-label="角色工作清單">
            {visible.map(item => {
              const open = openAction(item);
              return <article className="work-item" key={item.work_item_id} tabIndex={-1} id={item.work_item_id}>
                <header><span className="work-type">{item.workspace}・{item.work_type}</span>
                  <span className={`badge priority-${item.priority}`}>{statusLabel(item.status)}</span></header>
                <h3><button type="button" aria-pressed={item === current} onClick={() => setSelected(item.work_item_id)}>{item.title}</button></h3>
                <dl>
                  <div><dt>來源</dt><dd>{item.source}</dd></div><div><dt>對象</dt><dd>{item.subject}</dd></div>
                  <div><dt>原因</dt><dd>{item.reason}</dd></div><div><dt>負責人</dt><dd>{item.assignee}</dd></div>
                  <div><dt>期限</dt><dd>{dueAt(item.due_at)}</dd></div><div><dt>下一步</dt><dd>{item.next_step}</dd></div>
                </dl>
                {item.safe_recovery && <p>{item.safe_recovery}</p>}
                {open && <button type="button" onClick={open}>開啟工作</button>}
              </article>;
            })}
          </div>
          <WorkDetails key={current.work_item_id} item={current}
            related={current.review_case_id ? openAction(current, current.status === "ready_for_decision") : undefined}
            open={openAction(current)} summary={state.value.team_summary} />
        </div>}
    </section>
  );
}

function WorkDetails({ item, open, related, summary }: {
  item: WorkItem; open?: () => void; related?: () => void; summary?: WorklistResponse["team_summary"];
}) {
  const other = item.status !== "completed" && item.assigned_to_other;
  const request = {
    request: item.correlation_reference ?? item.work_item_id, owner: item.assignee,
    sent: item.sent_at ? dueAt(item.sent_at) : "未提供", last: item.last_query_at ? dueAt(item.last_query_at) : "未提供",
  };
  const context = <>
    <h3>本案上下文</h3>
    <p>原始來源：{item.source}</p><p>目前承辦人：{item.assignee}</p>
    {related && <button type="button" onClick={related}>
      {item.status === "ready_for_decision" ? "查看研究覆核" : "查看候選證據"}
    </button>}
    {other && <p role="status">被他人接手・請查看權責狀態，不可覆寫。</p>}
    {summary && <section className="team-summary" aria-label="團隊成效摘要">
      <strong>團隊成效摘要</strong><span>{summary.open_count} 項可見工作／{summary.unknown_external_count} 項外部結果待查</span>
      <small>{summary.scope}・更新於 {dueAt(summary.generated_at)}</small>
    </section>}
  </>;
  return <div className="work-detail">
    <section className="panel" tabIndex={0} aria-label="選中項目的工作資料">
      <h3>{item.title}</h3>
      <p>觸發原因：{item.reason}</p><p>優先序：{["緊急", "高", "一般", "低"][priority[item.priority]]}</p>
      <p>期限：{dueAt(item.due_at)}</p><p>下一步：{item.next_step}</p>
      {item.status === "waiting_external" && <StatePanel kind="pending" {...request} next="等待外部回覆或查詢原筆" />}
      {item.status === "unknown_external_result" && <StatePanel kind="unknown" {...request} guidance={item.safe_recovery ?? "請洽授權人員"} />}
    </section>
    <aside className="panel work-context" tabIndex={0}>{context}</aside>
    <details className="work-drawer" onKeyDown={event => {
      if (event.key === "Escape") event.currentTarget.open = false;
    }}><summary>查看本案上下文</summary><aside className="panel">{context}</aside></details>
    <ActionBar primary={open && { label: other ? "查看權責狀態" :
      ["waiting_external", "unknown_external_result"].includes(item.status) ? "查看原筆" : "開啟工作", run: open }}
      condition="此摘要為唯讀，須具備業務權限及來源授權才能開啟工作" />
  </div>;
}
