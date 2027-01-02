import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { ActionError, describe } from "../../screens/common";
import { idempotencyKey, navigate } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import { request, SubscriptionApiError, type MatchingChoice, type Plan, type Progress } from "./api";

const interval = { month: "月", year: "年", one_time: "次" };
const matchingPath = "/member/portfolio-matching";

const explain = (failure: unknown, lost: string) => failure instanceof SubscriptionApiError ? describe(failure) : lost;

export function Checkout({ fetcher, member, revising }: {
  fetcher: typeof fetch; member: boolean;
  /** Changes the terms of this returned application instead of starting another one. */
  revising?: { id: string; version: number; onRevised: () => void };
}) {
  const [plans, setPlans] = useState<Plan[] | null>(null);
  const [choice, setChoice] = useState<Plan | null>(null);
  const [preceding, setPreceding] = useState("");
  const [quote, setQuote] = useState({ id: "", version: "" });
  const [matching, setMatching] = useState<{ value: MatchingChoice; etag: string } | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [precedingError, setPrecedingError] = useState<string | null>(null);
  const precedingInput = useRef<HTMLInputElement>(null);
  const section = useRef<HTMLElement>(null);
  const errorBox = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState<{ request: string; key: string } | null>(null);

  useEffect(() => {
    let active = true;
    setLoadError(null);
    request<{ items: Plan[] }>(fetcher, "/subscriptions/plans").then(result => {
      if (active) setPlans(result.value.items);
    }).catch(failure => {
      if (active) setLoadError(explain(failure, "連線中斷或回應無法讀取"));
    });
    return () => { active = false; };
  }, [fetcher, attempt]);

  useLayoutEffect(() => {
    const input = precedingInput.current;
    if (busy || !precedingError || !input) return;
    // Disabling the fieldset can leave focus on BODY. Respect moves to another form.
    if (document.activeElement !== document.body && !input.form?.contains(document.activeElement)) return;
    input.focus({ preventScroll: true });
    document.getElementById("preceding-contract-error")?.scrollIntoView?.({ block: "center" });
  }, [busy, precedingError]);

  useLayoutEffect(() => {
    const box = errorBox.current;
    if (busy || !error || !box) return;
    // The form can sit below the fold of the plan list. Respect moves outside this section.
    if (document.activeElement !== document.body && !section.current?.contains(document.activeElement)) return;
    box.focus({ preventScroll: true });
    box.scrollIntoView?.({ block: "center" });
  }, [busy, error]);

  const execute = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setPrecedingError(null);
    try {
      await action();
    } catch (failure) {
      if (failure instanceof SubscriptionApiError && failure.field === "preceding_contract_id") {
        setPrecedingError(failure.message);
      } else {
        setError(explain(failure, "連線中斷或回應無法讀取，結果尚未確認。內容已保留，請稍後再試。"));
      }
    } finally {
      setBusy(false);
    }
  };

  const pick = (plan: Plan) => {
    setChoice(plan);
    setSelected([]);
    setMatching(null);
    setError(null);
    setPrecedingError(null);
    if (plan.plan_id === "model_signal") {
      void execute(async () => setMatching(await request<MatchingChoice>(fetcher, matchingPath)));
    }
  };

  const chooseModels = async (action: "select" | "decline" | "resume") => {
    if (!matching) return null;
    const result = await request<MatchingChoice>(fetcher, matchingPath + "/selection", {
      body: { action, portfolio_refs: action === "select" ? selected : [] },
      key: idempotencyKey("choose_member_portfolio_matching"), etag: matching.etag,
    });
    setMatching(result);
    return result.value.handoff_id;
  };

  const compatible = (offer: MatchingChoice["candidates"][number]["offer"]) =>
    !!offer && !!choice?.fixed_price && offer.currency === choice.fixed_price.currency &&
    Number(offer.amount) === Number(choice.fixed_price.amount) && offer.term_months === 1 &&
    offer.billing_interval === choice.billing_interval;

  // M03 prices each model, so only the other plans can follow an individual quote.
  const quotable = !revising && !!choice && choice.plan_id !== "model_signal";
  const quoted = quotable && !!(quote.id.trim() || quote.version);

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!choice || busy) return;
    void execute(async () => {
      const handoff = choice.plan_id === "model_signal" ?
        matching?.value.handoff_id ?? await chooseModels("select") : null;
      if (choice.plan_id === "model_signal" && !handoff) return;
      const body = { plan_id: choice.plan_id, handoff_id: handoff,
        ...(revising ? {} : { preceding_contract_id: preceding.trim() || null }),
        ...(quoted ? { accepted_quote: { id: quote.id.trim(), version: Number(quote.version) } } : {}) };
      const fingerprint = JSON.stringify(body);
      const key = retry?.request === fingerprint ? retry.key
        : idempotencyKey(revising ? "revise_subscription_application" : "create_subscription_application");
      setRetry({ key, request: fingerprint });
      if (revising) {
        await request<Progress>(fetcher, "/subscriptions/applications/" + encodeURIComponent(revising.id) + "/revision",
          { body, key, etag: '"' + revising.version + '"' });
        revising.onRevised();
        return;
      }
      const { value } = await request<Progress>(fetcher, "/subscriptions/applications", { body, key });
      navigate("/applications/" + value.application_id);
    });
  };

  return <section className="panel" aria-labelledby="subscription-catalog" ref={section}>
    <h2 id="subscription-catalog">固定服務方案</h2>
    <p>合成方案 · 正式制度核定 TBD</p>
    {!plans && (loadError
      ? <StatePanel kind="failed" title="固定服務方案載入失敗" reference={loadError} retry={() => setAttempt(count => count + 1)} />
      : <p role="status">載入固定方案…</p>)}
    {plans && <div className="data-grid">
      {plans.map(plan => <section className="panel" key={plan.plan_id}>
        <h3>{plan.title ?? "公司核定中"}</h3>
        {plan.service_scope && <p>{plan.service_scope}</p>}
        {plan.fixed_price && plan.billing_interval && <p>{plan.fixed_price.amount} {plan.fixed_price.currency}／{interval[plan.billing_interval]}</p>}
        {plan.capacity && <p>容量 {plan.capacity} {plan.plan_id === "model_signal" ? "個模型" : "個服務"}</p>}
        {plan.shared_model_ref && <p>共用模型 {plan.shared_model_ref}</p>}
        <p>{plan.available ? "可受理合成申辦" : plan.customer_display_allowed && plan.service_activation_allowed ? "待核准契約包" : "待公司核定"}</p>
        {member && plan.available && <button type="button" disabled={busy} onClick={() => pick(plan)}>選擇{plan.title}</button>}
      </section>)}
    </div>}
    {choice && <form onSubmit={submit} className="panel">
      <h3>{revising ? "變更原申辦" : "訂閱申辦"} · {choice.title}</h3>
      <fieldset disabled={busy}>
        {!revising && <label>原契約 ID（僅升級填寫）
          <input ref={precedingInput} value={preceding} aria-invalid={!!precedingError}
            aria-describedby={precedingError ? "preceding-contract-error" : undefined}
            onChange={event => { setPreceding(event.target.value); setPrecedingError(null); setError(null); }} />
        </label>}
        {precedingError && <p id="preceding-contract-error" role="alert" className="action-error">{precedingError}</p>}
        {quotable && <>
          <label>已同意的報價編號（依個別報價申辦時填寫）
            <input name="quote-id" value={quote.id} required={quoted} onChange={event => { setQuote({ ...quote, id: event.target.value }); setError(null); }} />
          </label>
          <label>報價文件版本
            <input name="quote-version" type="number" min={1} step={1} value={quote.version} required={quoted}
              onChange={event => { setQuote({ ...quote, version: event.target.value }); setError(null); }} />
          </label>
          {quoted && <p role="status">費用、期間與服務內容以您同意的報價為準，不採用上方方案價格。建立後仍需簽署、公司承接與付款條件。</p>}
        </>}
        {choice.plan_id === "model_signal" && matching && <section>
          {matching.value.handoff_id ? <>
            <p>模型選擇已確認 · {matching.value.handoff_id}</p>
            <button type="button" onClick={() => void execute(async () => { await chooseModels("decline"); setSelected([]); })}>放棄模型選擇</button>
          </> : matching.value.declined ? (
            <button type="button" onClick={() => void execute(async () => { await chooseModels("resume"); })}>重新選擇模型</button>
          ) : <>
            <p>可選一個或多個合資格模型。</p>
            {matching.value.candidates.length === 0 && <p>目前沒有可申辦的模型。</p>}
            {matching.value.candidates.map(candidate => <label key={candidate.portfolio_ref}>
              <input type="checkbox" checked={selected.includes(candidate.portfolio_ref)} disabled={!compatible(candidate.offer) ||
                (!selected.includes(candidate.portfolio_ref) && selected.length >= (choice.capacity ?? 0))}
                onChange={event => setSelected(ids => event.target.checked
                  ? [...ids, candidate.portfolio_ref] : ids.filter(id => id !== candidate.portfolio_ref))} />
              {candidate.name} · {candidate.description}
              {candidate.offer && <> · {candidate.offer.amount} {candidate.offer.currency} · {candidate.offer.term_months} 個月</>}
              {!compatible(candidate.offer) && " · 條款待確認"}
            </label>)}
            {choice.fixed_price && selected.length > 0 && <p role="status">
              已選 {selected.length} 個模型 · 每月合計 {(Number(choice.fixed_price.amount) * selected.length).toFixed(2)} {choice.fixed_price.currency}
            </p>}
          </>}
        </section>}
        {error && <div ref={errorBox} tabIndex={-1}><ActionError error={error} /></div>}
        <button type="submit" disabled={choice.plan_id === "model_signal" && (!matching ||
          (!matching.value.handoff_id && selected.length === 0))}>{revising ? "確認變更" : "建立申辦"}</button>
        <button type="button" onClick={() => setChoice(null)}>返回方案</button>
      </fieldset>
    </form>}
  </section>;
}
