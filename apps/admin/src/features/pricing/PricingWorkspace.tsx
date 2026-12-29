import { useEffect, useId, useMemo, useState } from "react";
import { StatePanel } from "../../shell/states";
import { taipeiTime } from "../../shell/runtime";
import {
  caseKind, changeBlocks, contractImpacts, planBlocks, QuoteError, readWorkspace, termLabel,
  type PricingWorkspaceView, type QuoteContext, type QuoteKind, type QuoteOption, type QuoteStatus,
} from "./api";
import { createAssessmentHostRead, createAssessmentSave } from "./assessmentHost";
import { FixedQuoteWorkbench, outcomeText, ServicePlanWorkbench, statusText, Terms } from "./FixedQuoteWorkbench";
import { ValueAssessmentPanel } from "./ValueAssessmentPanel";

const pages = { plan: "S13.1 服務方案及容量", assessment: "S13.2 內部評估", quote: "S13.3 報價與客戶決定" };
type Page = keyof typeof pages;
const unavailable: Record<string, string> = {
  plans: "方案、成本或容量的權威來源無法使用，不可提出新報價。",
  assessment: "內部評估的權威來源無法使用，不顯示試算。",
  quote: "固定報價的權威來源無法使用，不可核決、送出或確認同意。",
};

const unbound: Record<string, string> = {
  preceding_contract_mismatch: "原機會指定的契約查無此客戶的有效紀錄，不會改用其他契約。請先於原機會更正契約，再提出報價。",
  quote_binding_mismatch: "原機會目前指定的客戶或契約，與已存報價不同。為避免混用兩案資料，不顯示原報價、申辦或操作。請先於原機會查明並更正。",
  owner_unassigned: "原機會尚未指派承辦業務，請先指派後再提出報價。",
};
const kindText: Record<QuoteKind, string> = { next_term: "同服務下期固定報價", new_service: "新增服務" };
type Usable = Extract<QuoteOption, { work: unknown }>;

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
  const [chosen, choose] = useState<string>();
  const [reassessed, setReassessed] = useState(false);
  const assessments = useMemo(() => {
    const save = createAssessmentSave(fetcher);
    return { read: createAssessmentHostRead(fetcher), save: async (...args: Parameters<typeof save>) => {
      const version = await save(...args);
      setReassessed(true);
      return version;
    } };
  }, [fetcher]);
  useEffect(() => {
    const controller = new AbortController();
    setState({ kind: "loading" });
    setReassessed(false);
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
  const usable = (context?.options ?? []).filter((row): row is Usable => "work" in row);
  const option = usable.find(row => row.work.terms_ref === chosen) ?? (usable.length === 1 ? usable[0] : undefined);
  // The saved assessment was made for an earlier need. Assess again before the next version goes to review.
  const stale = !!assessment?.allowed && assessment.stale && !reassessed;
  const limits = option ?? context;
  const work = option ? stale ? undefined : option.work : context?.work;
  const current = context?.standing?.document;
  const offers = [...(current ? [{ label: "報價條件版 " + current.version, doc: current }] : []),
    ...(option ? [{ label: "待送核條件版 " + option.work.document.version, doc: option.work.document }] : [])]
    .map(({ label, doc }) => ({ label, ...doc.fixed_price, start: doc.service_start, end: doc.service_end }));
  const missing = (name: string) => <section className="panel notice" role="status">{unavailable[name]}</section>;
  return <section className="workbench" aria-label="定價工作區">
    <header>
      <h2>定價工作區</h2>
      <p>原案 {view.opportunity_id} · {caseKind(item.kind)} · 目標服務 {item.service_code} · 資料時點 {taipeiTime(at)}</p>
      <p>{contract ? <>原契約 {contract.id} · {contract.state === "effective" ? "有效" : "已終止或未生效，僅供查閱"} · 對應服務期間{" "}
        {contract.service_start ? taipeiTime(contract.service_start) : "待確認"} 至{" "}
        {contract.service_end ? taipeiTime(contract.service_end) : "待確認"}</> : "原契約待確認"}</p>
      <p>未成立新契約前，現行服務與權益不變。</p>
    </header>
    {context?.contract_impact !== "contract_review" && (item.contact_block || context?.refused) && <p className="panel notice" role="status">
      {item.contact_block === "opportunity_terminal" ? planBlocks.opportunity_terminal
        : context?.refused ? planBlocks.contact_restricted : "此案目前不可推介新方案，請先回原機會處理聯絡限制或案件狀態"}。</p>}
    <div className="worklist-controls">
      {internal && <nav aria-label="定價畫面">{(Object.keys(pages) as Page[]).map(key =>
        <button key={key} type="button" aria-pressed={key === shown} onClick={() => setPage(key)}>{pages[key]}</button>)}</nav>}
      <button type="button" onClick={reload}>重新取得原件</button>
    </div>
    {context?.standing && context.status && shown !== "plan" &&
      <Standing key={at} quote={context} status={context.status} locate={reload} track={onViewApplication} />}
    {internal && limits && shown !== "plan" && (option || context?.current) &&
      <Authority limits={limits} kind={item.quote_kind} pending={!option && context?.status === "pending_approval"} />}
    {internal && <div hidden={shown !== "plan"}>
      {plans === null ? missing("plans") : !plan ? <StatePanel kind="denied" title="無權查閱服務方案" reference="S13.1" /> : <>
        <label>方案 <select value={plan.id} onChange={event => setPlanId(event.target.value)}>
          {plans.map(row => <option key={row.id} value={row.id}>{row.service_code} · {row.version ? "狀態版 " + row.version : "尚未建立"}</option>)}
        </select></label>
        <ServicePlanWorkbench fetcher={fetcher} source={plan} confirmed={at} /></>}
    </div>}
    {internal && <div hidden={shown !== "assessment"}>
      {assessment === null ? missing("assessment") : <ValueAssessmentPanel
        allowed={assessment.allowed} caseId={assessment.allowed ? assessment.case_id : ""}
        identityScope={assessment.allowed ? assessment.identity_scope : ""} revision={assessment.allowed ? assessment.revision : ""}
        offers={offers} read={assessments.read} save={assessment.allowed && assessment.save ? assessments.save : undefined} />}
      {assessment?.allowed && assessment.need_only && <p className="panel notice" role="status">
        上次評估不適用於目前的需求或來源，且目前無法重新試算。新版本改以原機會現行需求及核定方案為據，金額仍以公司建檔的原件為準。</p>}
      {context?.options && <Proposals key={at} quote={context} kind={item.quote_kind} option={option} stale={stale} choose={choose}
        send={() => setPage("quote")} />}
    </div>}
    <div hidden={shown !== "quote"}>
      {quote === null ? missing("quote")
        : !context ? <section className="panel notice" role="status">
          {"blocked" in quote && unbound[quote.blocked] || "無法確認單一原契約，請先於原案指定契約，再提出報價。"}</section>
        : <>
          {usable.length > 1 && !option && <p className="panel notice" role="status">有多份固定條件原件，請先到 S13.2 選擇要送核的一份。</p>}
          {option && stale && <p className="panel notice" role="status">客戶需求或來源已變，請先到 S13.2 重新評估並保存，再送新版本。</p>}
          <FixedQuoteWorkbench fetcher={fetcher} confirmed={at} onLocateOriginal={reload} onViewApplication={onViewApplication}
            source={{ scope: context.scope, customer_id: context.customer_id, quote_id: context.quote_id, actor_type: context.actor_type,
              allowed_actions: context.allowed_actions, policy: limits?.policy, current: context.current, work }} />
        </>}
    </div>
  </section>;
}

/** S13.2 and S13.3 both depend on who may approve this price, if anyone may yet. */
function Authority({ limits, kind, pending }: {
  limits: Pick<QuoteContext, "policy" | "band">; kind: QuoteKind; pending: boolean;
}) {
  const { policy, band } = limits;
  return <section className={"panel" + (policy === "approved" && band && !band.exceeds ? "" : " notice")}
    role="status" aria-label="核決權限">
    {policy === "approved" ? <p>個別固定報價政策已核定，可送核。</p>
      : <p>僅可試算 · 個別固定報價政策尚未核定，可保存內部評估，不得對客報價或建立應收。</p>}
    <p>報價類型 · {kindText[kind]}</p>
    <p>{!band ? "授權帶尚未核定，無法核准此版。"
      : band.exceeds ? "超出授權帶 · 須由 " + band.approver + " 核決，業務不可自行突破。"
        : "授權帶內 · 核決者 " + band.approver}</p>
    {pending && <p>待決理由 · 尚無此版的核決原件。核准前不可對客承諾。</p>}
  </section>;
}

const guidance: Partial<Record<QuoteStatus, string>> = {
  awaiting_customer: "等待客戶決定。已送達、已讀或未回覆都不等於同意。",
  accepted: "客戶已接受此版。這不等於契約成立或已付款。",
  unknown: "請查原報價的交付與同意事件。查明前不重送、不改價，也不視為同意或拒絕。",
  rejected: "客戶已拒絕，新交易未成立，現行服務不變。取得新的有效要求後才可再提出。",
  expired: "已過期，不接受新的同意，現行服務不變。",
  withdrawn: "已撤回，不接受新的同意，現行服務不變。",
};
const deliveryText = {
  queued: "已登記，尚未交付供應端", unconfirmed: "已保留，是否送達待查，請由營運向供應端核對原件，勿重送", confirmed: "供應端已確認收件",
};

const unclear = {
  superseded: "與目前條件版不符", expired: "該版當時已過期", withdrawn: "該版當時已撤回",
};

/** The same facts for every role. Operators have no other way to tell the outcomes apart. */
function Standing({ quote, status, locate, track }: {
  quote: QuoteContext; status: QuoteStatus; locate: () => void; track?: (applicationId: string) => void;
}) {
  const [opened, open] = useState<string>();
  const standing = quote.standing!;
  const application = quote.application_id;
  const { document: doc, delivery, receipts } = standing;
  return <section className="panel" aria-label="報價現況">
    <h3>報價現況 · {statusText[status]}</h3>
    {quote.contract_impact !== "contract_review" && guidance[status] && <p>{guidance[status]}</p>}
    <dl>
      <dt>條件版</dt><dd>{doc.version} · {doc.service_scope} · {doc.fixed_price.amount} {doc.fixed_price.currency}</dd>
      <dt>有效期</dt><dd>{taipeiTime(standing.valid_from)} 至 {taipeiTime(standing.valid_until)}</dd>
      <dt>交付</dt><dd>{delivery ? deliveryText[delivery] : "尚未送出"}</dd>
      <dt>回執</dt><dd>{receipts.length ? <ol>{receipts.map((row, index) =>
        <li key={index}>{outcomeText[row.outcome]} · {taipeiTime(row.at)}</li>)}</ol> : "尚無回執"}</dd>
      {status === "rejected" && <><dt>客戶理由</dt><dd>{standing.customer_reason ?? "未提供"}</dd></>}
      {quote.contract_impact && <><dt>申辦與契約</dt><dd>{contractImpacts[quote.contract_impact]}</dd></>}
    </dl>
    {standing.blocked && <p className="notice">承接限制 · {planBlocks[standing.blocked] ?? "請查方案與容量"}。
      {status === "accepted" && "客戶的同意仍保留。"}</p>}
    {quote.hold && <p className="notice">修訂限制 · {changeBlocks[quote.hold]}。</p>}
    {standing.clarifications.map(item => <div key={item.evidence_id} className="notice">
      <p>同意待澄清 · 客戶於 {taipeiTime(item.at)} 同意的是條件版 {item.document.version}，{unclear[item.reason]}。
        此同意不推進報價，也不可移用到其他版本。原件 {item.evidence_id}</p>
      <button type="button" aria-expanded={opened === item.evidence_id}
        onClick={() => open(opened === item.evidence_id ? undefined : item.evidence_id)}>查原件 · 條件版 {item.document.version}</button>
      {opened === item.evidence_id && <Terms doc={item.document} />}
    </div>)}
    {application && status !== "accepted" && track && quote.allowed_actions.includes("check_accepted_quote") && <p>
      這份同意已不能用於新交易。原先開立的申辦仍可查閱進度。{" "}
      <button type="button" onClick={() => track(application)}>追蹤既有申辦</button></p>}
    <button type="button" onClick={locate}>重查原報價與回執</button>
  </section>;
}

/** The person picks one original the company filed. No amount can be typed here. */
function Proposals({ quote, kind, option, stale, choose, send }: {
  quote: QuoteContext; kind: QuoteKind; option?: Usable; stale: boolean; choose: (ref: string) => void; send: () => void;
}) {
  const [wanted, want] = useState(kind);
  const group = useId();
  const rows = quote.options ?? [];
  const usable = rows.filter((row): row is Usable => "work" in row && row.kind === wanted);
  const returned = quote.returned;
  return <section className="panel" aria-label="報價類型與固定條件">
    <h3>報價類型與固定條件</h3>
    <fieldset><legend>報價類型</legend>{(Object.keys(kindText) as QuoteKind[]).map(key =>
      <label key={key}><input type="radio" name={group + "kind"} checked={wanted === key} onChange={() => want(key)} />
        {kindText[key]}</label>)}</fieldset>
    {wanted !== kind && <p className="notice" role="status">原機會記錄的需求是{kindText[kind]}，不能以{kindText[wanted]}報價。
      需求不同時，請回原機會更正。</p>}
    {returned && <p className="notice">主管退回 · {returned.reason}
      {!!returned.fields.length && " · 須修改 " + returned.fields.map(termLabel).join("、")}</p>}
    {rows.some(row => "refused" in row) && <p className="notice" role="status">有原件不屬於此案的客戶、契約或服務，已拒用。</p>}
    {rows.map((row, index) => "unchanged" in row && row.kind === wanted &&
      <p key={index} className="notice" role="status">原件 {index + 1} · {row.document.fixed_price.amount} {row.document.fixed_price.currency}
        {" · 尚未修改 "}{row.unchanged.length ? row.unchanged.map(termLabel).join("、") : "退回條件"}，不能送核。</p>)}
    {quote.hold ? <p className="notice">{changeBlocks[quote.hold]}。</p>
      : quote.refused ? <p className="notice">{planBlocks.contact_restricted}。</p>
      : !usable.length && wanted === kind && <p>目前沒有可送核的固定條件原件。金額與條件須由公司建檔，不能在此輸入。</p>}
    {!!usable.length && <fieldset><legend>固定條件原件</legend>{usable.map(({ work, diff, policy, band }) => {
      const doc = work.document;
      return <div key={work.terms_ref}>
        <label><input type="radio" name={group + "terms"} checked={option?.work.terms_ref === work.terms_ref}
          onChange={() => choose(work.terms_ref)} />
          {doc.fixed_price.amount} {doc.fixed_price.currency} · {doc.service_scope} · {doc.service_start} 至 {doc.service_end}</label>
        <p>{policy === "approved" ? "政策已核定" : "政策未核定，僅可試算"} · {!band ? "授權帶尚未核定" : band.approver + (band.exceeds ? "（超出授權帶）" : "")}</p>
        {diff.map(item => <p key={item.field}>與條件版 {doc.version - 1} 的差異 · {termLabel(item.field)} · {item.before} → {item.after}</p>)}
      </div>;
    })}</fieldset>}
    {stale && <p className="notice" role="status">上次評估依據的需求或來源已變，請先重新評估並保存。</p>}
    <button type="button" disabled={!option || stale || wanted !== kind || option.policy !== "approved"} onClick={send}>送固定報價核准</button>
  </section>;
}
