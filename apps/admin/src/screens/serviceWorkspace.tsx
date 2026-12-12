import { useEffect, useMemo, useState } from "react";
import { ServiceCaseQueue } from "../features/service_cases/ServiceCaseQueue";
import type { Page, ServiceCase, ViewState } from "../features/service_cases/types";
import { failedState } from "../features/service_cases/viewState";
import { CaseIntake } from "../features/service/CaseIntake";
import { ServiceWorkspaceApi, type PagePosition, type ServiceQueue } from "../features/service/api";
import { ServiceFulfillmentWorkbench } from "../features/service/ServiceFulfillmentWorkbench";
import { navigate, routeParam } from "../shell/runtime";
import { IdLookup, type ScreenProps } from "./common";
import { SupportCaseScreen } from "./operations";
import "../features/service_cases/styles.css";
import "../features/service/styles.css";

const QUEUES: { queue: ServiceQueue; label: string }[] = [
  { queue: "advisory", label: "顧問服務" },
  { queue: "support", label: "行政客服與申訴" },
];

export function ServiceWorkspaceQueueScreen({ fetcher, identity }: ScreenProps) {
  const api = useMemo(() => new ServiceWorkspaceApi(fetcher), [fetcher]);
  const storageKey = `m13-workspace-queue:${identity?.key ?? "default"}`;
  const [queue, setQueue] = useState<ServiceQueue>(() => {
    try { return sessionStorage.getItem(storageKey) === "advisory" ? "advisory" : "support"; }
    catch { return "support"; }
  });
  const [pages, setPages] = useState<PagePosition[]>([{}]);
  const [reload, setReload] = useState(0);
  const [view, setView] = useState<ViewState<Page<ServiceCase>>>({ kind: "loading" });
  const canIntake = identity?.roles.includes("service_agent");
  const position = pages[pages.length - 1];

  useEffect(() => {
    let active = true;
    setView({ kind: "loading" });
    api.list(queue, position).then(
      (data) => { if (active) setView({ kind: "ready", value: data }); },
      (failure: unknown) => { if (active) setView(failedState(failure)); },
    );
    return () => { active = false; };
  }, [api, queue, position, reload]);

  const page = view.kind === "ready" ? view.value : null;
  return <div className="ux-service-stack" id="ux4-14">
    <h2>服務與客服</h2>
    <nav aria-label="工作佇列" className="ux-service-actions">
      {QUEUES.map((tab) => <button key={tab.queue} type="button" aria-pressed={tab.queue === queue} onClick={() => {
        setQueue(tab.queue);
        setPages([{}]);
        try { sessionStorage.setItem(storageKey, tab.queue); } catch { /* optional local preference */ }
      }}>{tab.label}</button>)}
    </nav>
    {canIntake && page && <CaseIntake api={api} />}
    <ServiceCaseQueue state={view} onReload={() => setReload((value) => value + 1)} onOpenCase={(id) => navigate(`/support/${id}`)} />
    {page && <nav aria-label="佇列分頁" className="ux-service-actions">
      <button disabled={pages.length === 1} onClick={() => setPages(pages.slice(0, -1))}>上一頁</button>
      <span>第 {pages.length} 頁</span>
      <button disabled={!page.next_cursor} onClick={() => {
        if (page.next_cursor) setPages([...pages, { cursor: page.next_cursor, asOf: page.as_of }]);
      }}>下一頁</button>
    </nav>}
  </div>;
}

export function ServiceWorkspaceCaseScreen(props: ScreenProps) {
  const caseId = routeParam(props.path, props.template);
  const [tab, setTab] = useState<"work" | "history">("work");
  if (!caseId) return <IdLookup label="客服案件 ID" base="/support" />;
  return <div className="ux-service-stack">
    <a href="#/support">返回佇列</a>
    <nav className="ux-service-actions" aria-label="案件分頁">
      <button aria-pressed={tab === "work"} onClick={() => setTab("work")}>處理與履約</button>
      <button aria-pressed={tab === "history"} onClick={() => setTab("history")}>案件歷程</button>
    </nav>
    {tab === "work" ? <ServiceFulfillmentWorkbench caseId={caseId} fetcher={props.fetcher} /> : <SupportCaseScreen {...props} />}
  </div>;
}
