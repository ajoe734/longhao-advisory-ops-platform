import { useEffect, useMemo, useState } from "react";
import { StatePanel } from "../../shell/states";
import { taipeiTime } from "../../shell/runtime";
import { caseKind, planBlocks, QuoteError, readWorkspace, type PricingWorkspaceView, type QuoteContext } from "./api";
import { createAssessmentHostRead, createAssessmentSave } from "./assessmentHost";
import { FixedQuoteWorkbench, ServicePlanWorkbench } from "./FixedQuoteWorkbench";
import { ValueAssessmentPanel } from "./ValueAssessmentPanel";

const pages = { plan: "S13.1 服務方案及容量", assessment: "S13.2 內部評估", quote: "S13.3 報價與客戶決定" };
type Page = keyof typeof pages;
const unavailable: Record<string, string> = {
  plans: "方案、成本或容量的權威來源無法使用，不可提出新報價。",
  assessment: "內部評估的權威來源無法使用，不顯示試算。",
  quote: "固定報價的權威來源無法使用，不可核決、送出或確認同意。",
};

export interface PricingWorkspaceProps {
  opportunityId: string;
  fetcher: typeof fetch;
  onViewApplication?: (applicationId: string) => void;
}

type State = { kind: "loading" } | { kind: "ready"; view: PricingWorkspaceView; at: string }
  | { kind: "error"; error: QuoteError };

/** One opportunity across S13.1 to S13.3. Remount it for another person or another opportunity. */
export function PricingWorkspace({ opportunityId, fetcher, onViewApplication }: PricingWorkspaceProps) {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [page, setPage] = useState<Page>();
  const [planId, setPlanId] = useState<string>();
  const assessments = useMemo(() => ({ read: createAssessmentHostRead(fetcher), save: createAssessmentSave(fetcher) }), [fetcher]);
  useEffect(() => {
    const controller = new AbortController();
    setState({ kind: "loading" });
    readWorkspace(fetcher, opportunityId, controller.signal).then(
      view => { if (!controller.signal.aborted) setState({ kind: "ready", view, at: new Date().toISOString() }); },
      cause => {
        if (!controller.signal.aborted) {
          setState({ kind: "error", error: cause instanceof QuoteError ? cause : new QuoteError(0, "NETWORK") });
        }
      });
    return () => controller.abort();
  }, [fetcher, opportunityId, attempt]);
  const reload = () => setAttempt(n => n + 1);

  if (state.kind === "loading") return <StatePanel kind="loading" title="正在取得定價原件" />;
  if (state.kind === "error") {
    const { status, reference } = state.error;
    return [401, 403, 404].includes(status)
      ? <StatePanel kind="denied" title="無權查閱此案的定價資料，或查無此案" reference={reference} />
      : <StatePanel kind="failed" title="定價原件載入失敗" reference={reference} retry={reload} />;
  }
  const { view, at } = state;
  const { case: item, plans, assessment, quote } = view;
  const contract = item.preceding_contract;
  const internal = plans !== null || assessment !== null || ["plans", "assessment"].some(name => view.unavailable.includes(name));
  const shown = internal ? page ?? "quote" : "quote";
  const plan = plans?.find(row => row.id === planId) ?? plans?.[0];
  const context = quote && !("blocked" in quote) ? quote : undefined;
  const application = context?.application_id;
  const missing = (name: string) => <section className="panel notice" role="status">{unavailable[name]}</section>;
  return <section className="workbench" aria-label="定價工作區">
    <header>
      <h2>定價工作區</h2>
      <p>原案 {view.opportunity_id} · {caseKind(item.kind)} · 目標服務 {item.service_code} · 資料時點 {taipeiTime(at)}</p>
      <p>{contract ? <>原契約 {contract.id} · {contract.state === "effective" ? "有效" : "非有效"} · 服務迄日{" "}
        {contract.service_end ? taipeiTime(contract.service_end) : "待確認"}</> : "原契約待確認"}</p>
      <p>未成立新契約前，現行服務與權益不變。</p>
    </header>
    {(item.contact_block || context?.refused) && <p className="panel notice" role="status">
      {context?.refused ? planBlocks.contact_restricted : "此案目前不可推介新方案，請先回原機會處理聯絡限制或案件狀態"}。</p>}
    <div className="worklist-controls">
      {internal && <nav aria-label="定價畫面">{(Object.keys(pages) as Page[]).map(key =>
        <button key={key} type="button" aria-pressed={key === shown} onClick={() => setPage(key)}>{pages[key]}</button>)}</nav>}
      <button type="button" onClick={reload}>重新取得原件</button>
    </div>
    {internal && context && shown !== "plan" && <Authority quote={context} current={item.active_services} />}
    {internal && <div hidden={shown !== "plan"}>
      {plans === null ? missing("plans") : !plan ? <StatePanel kind="denied" title="無權查閱服務方案" reference="S13.1" /> : <>
        <label>方案 <select value={plan.id} onChange={event => setPlanId(event.target.value)}>
          {plans.map(row => <option key={row.id} value={row.id}>{row.service_code} · {row.version ? "狀態版 " + row.version : "尚未建立"}</option>)}
        </select></label>
        <ServicePlanWorkbench fetcher={fetcher} source={plan} /></>}
    </div>}
    {internal && <div hidden={shown !== "assessment"}>
      {assessment === null ? missing("assessment") : <ValueAssessmentPanel
        allowed={assessment.allowed} caseId={assessment.allowed ? assessment.case_id : ""}
        identityScope={assessment.allowed ? assessment.identity_scope : ""} revision={assessment.allowed ? assessment.revision : ""}
        read={assessments.read} save={assessment.allowed && assessment.save ? assessments.save : undefined} />}
    </div>}
    <div hidden={shown !== "quote"}>
      {quote === null ? missing("quote")
        : !context ? <section className="panel notice" role="status">無法確認單一原契約，請先於原案指定契約，再提出報價。</section>
        : <><FixedQuoteWorkbench fetcher={fetcher} source={context} onLocateOriginal={reload}
            onViewApplication={application && onViewApplication ? () => onViewApplication(application) : undefined} />
          {context.status === "accepted" && !application &&
            <p role="status">接受不等於契約成立。尚未取得 UC-04 申辦引用，請由營運核對原申辦。</p>}</>}
    </div>
  </section>;
}

/** S13.2 and S13.3 both depend on who may approve this price, if anyone may yet. */
function Authority({ quote, current }: { quote: QuoteContext; current: string[] }) {
  if (!quote.work && !quote.current) return null;
  const code = quote.work?.document.service_code;
  return <section className={"panel" + (quote.policy === "approved" && quote.band && !quote.band.exceeds ? "" : " notice")}
    role="status" aria-label="核決權限">
    {quote.policy !== "approved" && <p>僅可試算 · 個別固定報價政策尚未核定，可保存內部評估，不得對客報價或建立應收。</p>}
    {code && <p>報價類型 · {current.includes(code) ? "同服務下期固定報價" : "新增服務"}</p>}
    <p>{!quote.band ? "授權帶尚未核定，無法核准此版。"
      : quote.band.exceeds ? "超出授權帶 · 須由 " + quote.band.approver + " 核決，業務不可自行突破。"
        : "授權帶內 · 核決者 " + quote.band.approver}</p>
    {quote.status === "pending_approval" && <p>待決理由 · 尚無此版的核決原件。核准前不可對客承諾。</p>}
  </section>;
}
