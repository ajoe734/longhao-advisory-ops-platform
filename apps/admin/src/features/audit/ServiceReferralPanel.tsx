import { useEffect, useRef, useState, type FormEvent } from "react";
import { taipeiTime } from "../../shell/runtime";
import { AuditReadError, findingStates, referralStates, type AuditApi, type Inspection,
  type Plan, type PlanSummary, type Referral, type ReferralSource } from "./api";
import { PlanTenant, UnknownCommands } from "./forms";

type Context = { api: AuditApi; tenant: string; plans: PlanSummary[]; select: (plan: string, finding: string) => void };

function message(error: unknown) {
  return error instanceof AuditReadError && [401, 403, 404].includes(error.status)
    ? "無權查閱或找不到紀錄。請確認權限後再重讀。"
    : error instanceof Error ? error.message : "讀取失敗，請稍後重試。";
}

function Source({ source }: { source: ReferralSource }) {
  return <p>案件 <code>{source.case_id}</code> · {source.action === "reopened" ? "重開" : "轉交"}
    {" · "}{taipeiTime(source.occurred_at)} · {source.restricted !== false ? "受限事項" : source.reason_code}
    <br />{source.source_event_id_origin === "m13_event_id" ? "服務事件" : "歷史識別碼"} <code>{source.source_event_id}</code>
    {" · "}{source.case_version ? `案件版本 ${source.case_version}` : "事件版本未提供"}</p>;
}

function History({ row }: { row: Referral }) {
  const visible = row.visibility === "standard" && row.source.restricted === false;
  return <>
    <Source source={row.source} />
    <ol>{row.history.map((item, index) =>
      <li key={index}>{taipeiTime(item.at)} · {referralStates[item.state]}</li>)}</ol>
    {visible && row.decision?.rejection_reason && <p>不接受理由　{row.decision.rejection_reason}</p>}
    {visible && row.decision?.materiality_rationale && <p>重大性判定　{row.decision.materiality_rationale}</p>}
    {visible && row.finding_status && <p>原缺失進度　{row.finding_status.finding_state
      ? findingStates[row.finding_status.finding_state] : "目前無法查閱"}
      {row.finding_status.effective_due_on && ` · 期限 ${row.finding_status.effective_due_on}`}</p>}
  </>;
}

export function FindingReferrals({ api, plan, finding }: { api: AuditApi; plan: Plan; finding: string }) {
  const [revision, refresh] = useState(0);
  const [rows, setRows] = useState<Referral[]>();
  const [error, setError] = useState("");
  useEffect(() => {
    if (!revision) return;
    const abort = new AbortController();
    setRows(undefined);
    setError("");
    api.findingReferrals(plan.id, finding, abort.signal).then(data => {
      if (abort.signal.aborted) return;
      if (data.plan_id !== plan.id || data.finding_id !== finding || !data.referrals.every(row =>
        row.tenant_id === plan.tenant_id && row.linked_plan_id === plan.id && row.linked_finding_id === finding)) {
        throw new Error("轉介與本缺失不符，請重讀。");
      }
      setRows(data.referrals);
    }).catch(error => { if (!abort.signal.aborted) setError(message(error)); });
    return () => abort.abort();
  }, [api, plan.id, plan.version, plan.tenant_id, finding, revision]);
  return <section className="audit-referrals" aria-label="來源服務案件">
    <button type="button" onClick={() => refresh(n => n + 1)}>查閱來源服務案件</button>
    {error ? <p role="alert">{error}</p> : rows ? rows.length
      ? rows.map(row => <History key={row.id} row={row} />) : <p>尚無已連結的轉介。</p>
      : revision > 0 && <p role="status">正在核對來源…</p>}
  </section>;
}

function Decision({ api, tenant, plans, row, saved, denied }: Context & {
  row: Referral; saved: () => void; denied: (reason: string) => void;
}) {
  const [target, setTarget] = useState("");
  const [plan, setPlan] = useState<Plan>();
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(false);
  const [changed, setChanged] = useState(false);
  const [comparison, setComparison] = useState<Referral>();
  const [reject, setReject] = useState(false);
  const alive = useRef(false);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);
  useEffect(() => {
    if (!target) return;
    const abort = new AbortController();
    api.get<Plan>(`/plans/${target}`, abort.signal).then(result => {
      if (abort.signal.aborted) return;
      if (result.id !== target || result.tenant_id !== tenant) throw new Error("計畫與原選擇不符。");
      setPlan(result);
    }).catch(error => { if (!abort.signal.aborted) setFailure(message(error)); });
    return () => abort.abort();
  }, [target, tenant, api]);
  const available = plan?.findings.filter(item => item.state !== "closed") ?? [];
  function failed(error: unknown) {
    if (!alive.current) return;
    if (error instanceof AuditReadError) {
      if ([401, 403, 404].includes(error.status)) return denied(message(error));
      if ([409, 412].includes(error.status)) setChanged(true);
    }
    setFailure(message(error));
  }
  async function compare() {
    setBusy(true);
    try {
      const current = await api.referral(row.id, new AbortController().signal);
      if (current.tenant_id !== tenant || current.id !== row.id) return denied("轉介資料不符，請重讀。");
      if (alive.current) setComparison(current);
    } catch (error) { failed(error); }
    finally { if (alive.current) setBusy(false); }
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || changed) return;
    const data = new FormData(event.currentTarget);
    const reason = String(data.get("reason") ?? "").trim();
    const finding = available.find(item => item.id === data.get("finding"));
    if (!reason || (!reject && !finding)) return setFailure("請填寫理由，接受時須選擇未結案缺失。");
    setBusy(true);
    setFailure("");
    try {
      await api.decideReferral(row, !reject && finding
        ? { plan_id: target, finding_id: finding.id, materiality_rationale: reason }
        : { rejection_reason: reason });
      if (alive.current) saved();
    } catch (error) { failed(error); }
    finally { if (alive.current) setBusy(false); }
  }
  return <form className="audit-form" onSubmit={submit}>
    <fieldset disabled={busy || changed}>
      <legend>判定版本 {row.version} · 確認後保留原轉介與判定歷程</legend>
      <label>處理方式<select value={reject ? "reject" : "accept"} onChange={event => {
        setReject(event.target.value === "reject"); setFailure(""); setTarget(""); setPlan(undefined);
      }}>
        <option value="accept">接受並連結既有缺失</option><option value="reject">不接受</option>
      </select></label>
      {!reject && <>
        <label>本頁可查閱計畫<select required value={target} onChange={event => {
          setPlan(undefined); setTarget(event.target.value); setFailure("");
        }}>
          <option value="">選擇計畫</option>
          {plans.map(p => <option value={p.id} key={p.id}>{p.title}</option>)}
        </select></label>
        {target && !plan && !failure && <p role="status">讀取缺失中…</p>}
        {plan && (available.length ? <label>未結案缺失<select name="finding" required defaultValue="">
          <option value="">選擇缺失</option>
          {available.map(f => <option key={f.id} value={f.id}>{f.title} · {findingStates[f.state]}</option>)}
        </select></label> : <p>此計畫沒有可連結的未結案缺失。</p>)}
      </>}
      <label>{reject ? "不接受理由" : "重大性判定理由"}<textarea key={String(reject)} name="reason" maxLength={2000} required /></label>
      <button type="submit" disabled={!reject && !available.length}>{busy ? "處理中…" : reject ? "確認不接受" : "確認連結缺失"}</button>
    </fieldset>
    {failure && <p role="alert">{failure}</p>}
    {changed && <><p>保留原稿供比對，請重讀後再決定下一步。</p>
      <button type="button" onClick={compare} disabled={busy}>重讀並比較版本</button>
      {comparison && <p role="status">原版本 {row.version}（待判定）／目前版本 {comparison.version}（{referralStates[comparison.state]}）</p>}
    </>}
  </form>;
}

export function ServiceReferralPanel(props: Context) {
  const { api, tenant, select } = props;
  const [active, setActive] = useState(false);
  const [caseId, setCaseId] = useState("");
  const [revision, refresh] = useState(0);
  const [rows, setRows] = useState<Referral[]>();
  const [inspection, setInspection] = useState<Inspection>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("");
  const [notice, setNotice] = useState("");
  const denied = (reason: string) => { setRows(undefined); setInspection(undefined); setNotice(""); setError(reason); };
  useEffect(() => {
    if (!active) return;
    const abort = new AbortController();
    setRows(undefined); setInspection(undefined); setError("");
    async function load() {
      const data = caseId ? await api.inspectCase(caseId, abort.signal) : await api.referrals(abort.signal);
      if (abort.signal.aborted) return;
      const items = "referrals" in data ? data.referrals : data.items;
      if (!items.every(row => row.tenant_id === tenant && (!caseId || row.source.case_id === caseId)))
        throw new Error("轉介與查詢範圍不符。");
      if ("referrals" in data) {
        if (data.case_id !== caseId || data.candidates?.some(item => item.case_id !== caseId))
          throw new Error("來源案件與查詢不符。");
        setInspection(data);
      }
      setRows(items);
    }
    load().catch(error => { if (!abort.signal.aborted) denied(message(error)); });
    return () => abort.abort();
  }, [active, api, tenant, caseId, revision]);
  function reload() { refresh(n => n + 1); }
  function saved() { setNotice("已核對原請求回執。"); setFilter(""); reload(); }
  async function receive(source: ReferralSource) {
    if (busy) return;
    setBusy(true);
    try { await api.receiveReferral(source, tenant); saved(); }
    catch (error) { denied(message(error)); }
    finally { setBusy(false); }
  }
  const shown = rows?.filter(row => !filter || row.state === filter);
  return <PlanTenant.Provider value={tenant}><section className="audit-referrals" aria-label="服務案件轉介">
    <button type="button" aria-expanded={active} disabled={busy} onClick={() => setActive(!active)}>服務案件轉介</button>
    {active && <>
      <p>重大性門檻、改善期限與治理通報政策待核定（TBD）。請逐案判定。</p>
      <form className="audit-form" onSubmit={event => {
        event.preventDefault();
        const value = new FormData(event.currentTarget).get("case_id");
        setCaseId(String(value ?? "").trim().toLowerCase()); setFilter(""); setNotice(""); reload();
      }}>
        <fieldset disabled={busy}>
          <label>服務案件識別碼<input name="case_id" required pattern="[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}" /></label>
          <button type="submit">核對來源事件</button>
          <button type="button" onClick={() => { setCaseId(""); setNotice(""); reload(); }}>全部轉介</button>
          <button type="button" onClick={reload}>重讀轉介</button>
        </fieldset>
      </form>
      <UnknownCommands api={api} path="/service-referrals" nested />
      {notice && <p role="status">{notice}</p>}
      {error ? <p role="alert">{error}</p> : !rows ? <p role="status">載入轉介中…</p> : <>
        {inspection && (inspection.source_status !== "available" || !inspection.candidates
          ? <p role="alert">來源待查，尚無法確認事件。請重讀轉介。</p>
          : inspection.candidates.length === 0 ? <p>目前沒有可接收的新事件。</p>
          : inspection.candidates.map(source => rows.some(row => row.source.source_event_id === source.source_event_id)
            ? null : <article key={source.source_event_id}><Source source={source} />
              <button type="button" disabled={busy} onClick={() => receive(source)}>接收轉介</button></article>))}
        <label>判定狀態<select value={filter} onChange={event => setFilter(event.target.value)}>
          <option value="">全部</option>
          {Object.entries(referralStates).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
        </select></label>
        {!shown?.length && inspection?.source_status !== "pending_verification" && <p>目前沒有符合條件的轉介。</p>}
        {shown?.map(row => <article key={row.id}>
          <h4>{referralStates[row.state]} · 版本 {row.version}</h4>
          <History row={row} />
          {row.state === "pending_triage" && <Decision {...props} row={row} saved={saved} denied={denied} />}
          {row.linked_plan_id && row.linked_finding_id && row.visibility === "standard" &&
            <button type="button" onClick={() => select(row.linked_plan_id!, row.linked_finding_id!)}>開啟原缺失</button>}
        </article>)}
      </>}
    </>}
  </section></PlanTenant.Provider>;
}
