import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { ActionError, describe } from "../../screens/common";
import { idempotencyKey, taipeiTime } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import { request, SubscriptionApiError, type Progress, type SignatureLookup } from "./api";
import { Checkout } from "./Checkout";
import { canReadRefund, refundDisplay } from "./refund";
import { corrections, customerNotice, relations, settled, waiting, type Correction } from "./work";
import "./styles.css";

const labels: Record<string, string> = {
  withdrawn: "已放棄", draft: "草稿", pending: "待處理", verified: "已驗證", passed: "通過", failed: "未通過", accepted: "已承接", rejected: "拒絕",
  changes_requested: "待補件", locked: "尚未開通", active: "已開通", closed: "已關閉", unknown: "待查原回執",
  acknowledged: "已收到合成回執", confirmed: "已確認", effective: "已生效", terminated: "已終止",
  eligible: "前置條件已完成，等待服務起始", suspended: "已暫停", expired: "服務已到期", revoked: "權益已失效",
  stopped: "已停止開通", received: "已收款，待契約確認", not_required: "契約不以收款為啟用條件",
  refund_review: "款項處理中", refunded: "已退回原款", customer_signed: "客戶已簽署", review_in_progress: "審核中",
  due_diligence_pending: "盡職調查中",
};
const signatureLabels: Record<string, string> = {
  not_started: "尚未簽署", pending: "等待客戶簽署", unknown: "簽署結果待查", failed: "原簽署未成立", expired: "原簽署已逾期", verified: "已驗證",
};

const intervals: Record<string, string> = { month: "月", year: "年", one_time: "一次" };
const label = (state: string) => labels[state] ?? state;

const taipei = (at?: string | null) => at ? taipeiTime(at) : "未提供";

type PanelProps = {
  id: string; fetcher: typeof fetch; member: boolean;
  /** The server decides; this only avoids offering commands the role cannot run. */
  canRecover?: boolean;
  /** Reading a contract or the finance records needs its own role. */
  roles?: readonly string[];
  /** Changes when a decision made elsewhere on the page has to be shown here. */
  revision?: number;
};
const noRoles: readonly string[] = [];
type ReadResult = {
  source: PanelProps;
  attempt: number;
  last?: { at: string; version: number; state: string };
} & (
  | { kind: "ready"; progress: Progress }
  | { kind: "absent" }
  | { kind: "denied"; reference: string }
  | { kind: "failed"; reference: string }
);

// request<T> parses JSON without checking the case, version or required status groups.
function matchesApplication(value: Progress, id: string) {
  return typeof value?.application_id === "string" && value.application_id.toLowerCase() === id.toLowerCase()
    && Number.isSafeInteger(value.application_version) && value.application_version >= 1
    && [value.state, value.customer_signature?.state, value.checks?.kyc, value.checks?.suitability,
      value.checks?.business_clearance, value.company_acceptance, value.payment?.state,
      value.entitlement?.state, value.legendflow?.state].every(state => typeof state === "string" && state.length > 0)
    && Array.isArray(value.entitlement?.active_ids) && value.entitlement.active_ids.every(id => typeof id === "string")
    && Array.isArray(value.portfolios) && value.portfolios.every(row => typeof row?.portfolio_ref === "string"
      && Number.isSafeInteger(row.listing_version) && typeof row.offer_version === "string")
    && (value.other_contracts === undefined || (Array.isArray(value.other_contracts)
      && value.other_contracts.every(row => typeof row?.contract_id === "string" && typeof row.ends_at === "string"
        && Array.isArray(row.service_codes) && row.service_codes.length > 0 && row.service_codes.every(code => typeof code === "string"))))
    && (value.company_decision == null || (Array.isArray(value.company_decision.correction_items)
      && value.company_decision.correction_items.every(item => typeof item === "string")))
    && (value.can_revise === undefined || typeof value.can_revise === "boolean")
    && typeof value.can_withdraw === "boolean";
}

export function ProgressPanel({ id, fetcher, member, canRecover = false, roles = noRoles, revision = 0 }: PanelProps) {
  // App binds the authorized fetcher to the selected identity.
  const source = useMemo(() => ({ id, fetcher, member, canRecover, roles, revision }), [id, fetcher, member, canRecover, roles, revision]);
  const [attempt, setAttempt] = useState(0);
  // Refresh unmounts LoadedProgress. A draft projection cannot settle an outstanding signature.
  const [signatureHold, setSignatureHold] = useState<{ source: PanelProps; packageId: string; known: boolean }>();
  const [read, setRead] = useState<ReadResult>();
  const reload = () => setAttempt(value => value + 1);

  useEffect(() => {
    let active = true;
    const context = { source, attempt };
    request<Progress>(source.fetcher, "/subscriptions/applications/" + encodeURIComponent(source.id)).then(({ value }) => {
      if (!active) return;
      if (!matchesApplication(value, source.id)) {
        setRead(previous => ({ ...context, kind: "failed", reference: "無法核對申辦案件、版本或進度",
          last: previous?.source === source ? previous.last : undefined,
        }));
        return;
      }
      const last = { at: new Date().toISOString(), version: value.application_version, state: value.state };
      setRead(previous => previous?.source === source && previous.last && previous.last.version > last.version
        ? { ...context, kind: "failed", reference: "查得的申辦版本較舊", last: previous.last }
        : { ...context, kind: "ready", progress: value, last });
    }).catch(failure => {
      if (!active) return;
      const error = failure instanceof SubscriptionApiError ? failure : null;
      const reference = error?.problem?.correlation_id ?? error?.problem?.code ?? "未提供";
      if (error?.status === 401 || error?.status === 403) {
        setRead({ ...context, kind: "denied", reference });
      } else if (error?.status === 404 && !source.member) {
        // Non-subscription applications still have the staff acceptance workbench.
        setRead({ ...context, kind: "absent" });
      } else {
        const temporary = error ? error.status >= 500 || error.status === 429
          : failure?.name === "TypeError" || failure?.name === "SyntaxError";
        setRead(previous => ({ ...context, kind: "failed",
          reference: error?.problem ? describe(error) : "暫時無法讀取訂閱進度",
          last: temporary && previous?.source === source ? previous.last : undefined,
        }));
      }
    });
    return () => { active = false; };
  }, [source, attempt]);

  useEffect(() => {
    if (!member || read?.source !== source || read.kind !== "ready") return;
    const progress = read.progress;
    if (progress.customer_signature.state === "unknown") {
      setSignatureHold({ source, packageId: progress.package_version_id, known: true });
    } else if (progress.customer_signature.state === "verified" && !progress.can_revise) {
      setSignatureHold(undefined);
    }
  }, [member, read, source]);

  if (read?.source !== source || read.attempt !== attempt) return <StatePanel kind="loading" title="訂閱進度" />;
  if (read.kind === "absent") return null;
  if (read.kind === "denied") return <StatePanel kind="denied" title="目前無權查看訂閱進度" reference={read.reference} />;
  if (read.kind === "failed") return <section className="panel" aria-label="訂閱進度載入失敗">
    <h2>目前無法確認訂閱進度</h2>
    <ActionError error={read.reference} />
    {read.last && <p>舊資料・最後成功載入 <time dateTime={read.last.at}>
      {new Date(read.last.at).toLocaleString("zh-TW", { timeZone: "Asia/Taipei", timeZoneName: "short" })}
    </time>・申辦版本 {read.last.version}・{label(read.last.state)}</p>}
    <button type="button" onClick={reload}>重新查詢</button>
  </section>;
  const packageId = read.progress.package_version_id;
  const held = signatureHold?.source === source && signatureHold.packageId === packageId;
  return <LoadedProgress {...source} progress={read.progress} reload={reload}
    held={held && (read.progress.customer_signature.state !== "verified" || !!read.progress.can_revise)}
    knownSession={held && signatureHold.known}
    holdSignature={hold => setSignatureHold(previous => {
      const same = previous?.source === source && previous.packageId === packageId;
      if (!hold) return same ? undefined : previous;
      // An inconclusive request cannot erase evidence that a session exists.
      return { source, packageId, known: hold === "known" || (same && previous.known) };
    })} />;
}

function ActivationNotice({ progress, member }: { progress: Progress; member: boolean }) {
  const { entitlement, legendflow } = progress;
  if (legendflow.state === "stopped" && entitlement.state === "locked" && progress.termination_effective_at) {
    return <p role="status">終止時間不晚於服務起始時間，本契約不會啟用。其他契約不受影響。</p>;
  }
  if (legendflow.state === "stopped") return <p role="status">{entitlement.state === "closed"
    ? "本次申辦已結束，不會送出網站開通。"
    : "不可恢復：權益已失效。原開通事件已停止恢復，如需服務請建立新申辦。"}</p>;
  const firstLookup = legendflow.state === "pending" && entitlement.state === "active";
  if (legendflow.state !== "unknown" && !firstLookup) return null;
  const available = entitlement.state === "active"
    ? "內部權益有效，網站可用性待確認。不需再次付款或簽署。" : "網站可用性待確認。";
  if (member || !legendflow.event_ref) return <p role="status">{available}</p>;
  const plan = legendflow.next_check_at
    ? `下一次自動查詢 ${taipei(legendflow.next_check_at)}（間隔待核定）。` : "權益目前未啟用，自動查詢暫停。";
  const escalation = legendflow.escalation_required_at
    ? `排定查詢後仍無結果（${taipei(legendflow.escalation_required_at)} 起），請資訊維運向來源確認。` : "";
  if (firstLookup) return <p role="status">{available}首次查詢尚未取得回應，本系統尚未送出開通。
    查詢識別 {legendflow.event_ref}。{plan}{escalation}</p>;
  return <StatePanel kind="unknown" request={legendflow.event_ref} sent={taipei(legendflow.submitted_at)} owner="資訊維運"
    last={taipei(legendflow.last_checked_at)} guidance={available + plan + escalation} />;
}

type Row = { name: string; state: ReactNode; basis: ReactNode; owner: string; next?: ReactNode; blocking?: boolean };

function canReadContract(member: boolean, roles: readonly string[]) {
  return member || roles.includes("contract_operator");
}

function conditions(progress: Progress, member: boolean, roles: readonly string[]): Row[] {
  const { customer_signature: signature, checks, payment, entitlement, legendflow } = progress;
  const ended = ["closed", "revoked", "expired"].includes(entitlement.state);
  const check = (name: string, state: string, owner: string, open: string): Row => ({
    name, state: label(state), basis: "目前有效的審查結論", owner, blocking: !ended && state !== "passed",
    next: state === "passed" ? undefined : state === "failed" ? "條件未通過，請依原案處理" : open,
  });
  const signed = signature.state === "verified";
  const accepted = progress.company_acceptance === "accepted";
  const contract = label(progress.contract_state ?? "pending");
  const finance = roles.some(role => ["finance_operator", "finance_checker"].includes(role));
  const awaitingReceipt = payment.state === "pending" && !!payment.id;
  const awaitingWebsite = legendflow.state === "unknown" || (legendflow.state === "pending" && entitlement.state === "active");
  const unmatched = accepted && payment.state === "received" && progress.waiting_on === "payment";
  const period = progress.service_period;
  return [
    { name: "客簽", state: signatureLabels[signature.state] ?? label(signature.state), owner: "客戶",
      basis: signature.at ? <>簽署時間 {taipei(signature.at)}</> : "網站簽署流程與來源回執", blocking: !ended && !signed,
      next: signed ? undefined : signature.state === "unknown" ? "先查原簽署，查明前不可重新簽署"
        : signature.state === "pending" ? "等待客戶完成簽署" : "由客戶在網站重新簽署正確版本" },
    check("KYC", checks.kyc, "KYC 審查", "等待審查結論"),
    check("適合度", checks.suitability, "適合度審查", "等待評估結論"),
    // Neutral on purpose: the reason stays with the authorized reviewers.
    check("AML 業務准入", checks.business_clearance, "授權審查人員", "中性查核中"),
    { name: "公司承接", state: label(progress.company_acceptance), owner: "公司授權承接人", basis: "公司承接決定，與客戶簽署分開記錄",
      blocking: !ended && !accepted, next: accepted || ended ? undefined : progress.company_acceptance === "changes_requested"
        ? "依補正項目修正後重新判斷" : "條件具備後由授權承接人決定" },
    { name: "契約生效", owner: "契約營運", state: progress.contract_id && (canReadContract(member, roles))
        ? <a href={"#/contracts/" + progress.contract_id}>{contract}</a> : contract,
      basis: <>{progress.effective_at ? <>生效 {taipei(progress.effective_at)}</> : "依核定契約條件計算"}
        {period && <>・服務 {taipei(period.starts_at)} 至 {taipei(period.ends_at)}</>}</>,
      next: progress.termination_effective_at && progress.contract_state !== "terminated"
        ? <>已登記終止，預定於 {taipei(progress.termination_effective_at)} 生效</> : undefined },
    { name: "財會收款", state: unmatched ? "已收款，待核對契約明細" : awaitingReceipt ? "款項待查" : label(payment.state), owner: "財會",
      basis: payment.id ? <>原款項 {payment.id}</> : "財會確認；付款頁成功不等於入帳",
      blocking: !ended && accepted && (payment.state === "pending" || unmatched),
      next: awaitingReceipt || unmatched ? <>由財會查核原交易，請勿再次付款。{finance && !member && <a href="#/finance/reconciliation">收款與對帳</a>}</>
        : payment.state === "pending" && !ended ? "等待財會確認原交易" : payment.state === "received" ? "已收款不代表公司必須承接"
        : payment.state === "refund_review" ? <>沿原筆款項處理退回，不另建應收{finance && !member && <> · <a href="#/finance/refunds">開啟退款工作</a></>}</> : undefined },
    { name: "訊號權益", state: label(entitlement.state), owner: "系統", basis: entitlement.active_ids.length
        ? <>權益 {entitlement.active_ids.join("、")}</> : "依契約、條件及服務期間計算",
      next: entitlement.state === "eligible" ? "到期自動重驗後啟用，不需手動開通" : undefined },
    { name: "LegendFlow 同步", state: label(legendflow.state), owner: member ? "系統" : "資訊維運",
      basis: <>
        {!member && legendflow.receipt && legendflow.event_ref && <div>原開通事件 {legendflow.event_ref}</div>}
        {!member && legendflow.retried_at && <div>最近重送 {taipei(legendflow.retried_at)}</div>}
        {legendflow.receipt ? <>{legendflow.receipt.receipt_ref}<span> · {legendflow.receipt.received_at}</span>
          {!member && legendflow.backfilled_at && <span> · 本地回補 {taipei(legendflow.backfilled_at)}</span>}</> : "網站可用回執"}
      </>,
      blocking: awaitingWebsite,
      next: !awaitingWebsite ? undefined : member ? "等待網站確認" : "查原開通事件" },
  ];
}

function EndedNotice({ progress, linkRefund }: { progress: Progress; linkRefund: boolean }) {
  const { payment, termination_effective_at: end } = progress;
  if (progress.company_acceptance === "rejected") return <p role="status">{payment.state === "refund_review"
    ? "不承接／款項處理中。款項處理不會改變不承接結論，其他有效契約不受影響。"
    : payment.state === "refunded" ? "不承接，原款項已退回。其他有效契約不受影響。" : "本次申辦不承接。其他有效契約不受影響。"}</p>;
  if (!end) return null;
  const refund = refundDisplay(progress.refund);
  return <dl aria-label="終止與退款時間線">
    <dt>權益截止</dt><dd>{taipei(end)}（{progress.contract_state === "terminated" ? "終止已生效"
      : progress.entitlement.state === "active" ? "尚未到期，服務繼續" : "終止尚未生效"}）</dd>
    <dt>退款狀態</dt><dd>{refund.overview}
      {refund.id && <> · {linkRefund ? <a href={"#/finance/refunds/" + refund.id}>{refund.id}</a> : refund.id}</>}</dd>
  </dl>;
}

/** One reading of the case: what holds it, who acts, and what stays untouched. */
function CaseSummary({ progress, member, roles }: { progress: Progress; member: boolean; roles: readonly string[] }) {
  const { waiting_on: blocker, company_decision: decision, other_contracts: others } = progress;
  const step = blocker ? waiting[blocker] ?? { label: blocker, owner: "契約營運", next: "開啟原案查明" } : settled;
  const items = blocker === "correction" ? (decision?.correction_items ?? []).filter((item): item is Correction => item in corrections) : [];
  return <>
    {progress.as_of && <dl className="case-summary" aria-label="案件摘要">
      {([["服務類型", relations[progress.relation ?? ""] ?? "待確認"], ["目前卡在", step.label],
        ["負責人", items.length ? [...new Set(items.map(item => corrections[item].owner))].join("；") : step.owner], ["下一步", step.next],
        ["期限", blocker ? "依核定時限（待核定）" : "不適用"], ["資料時點", taipei(progress.as_of)]] as const).map(([name, value]) =>
        <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
    </dl>}
    {decision && decision.decision !== "accept" && (blocker === "correction" || progress.company_acceptance === "rejected") &&
      <section aria-label="公司決定">
        <h3>{member ? "公司回覆" : "公司決定與對客說明"}</h3>
        <p>{taipei(decision.decided_at)}・{customerNotice(decision.decision, { items: decision.correction_items,
          paid: ["refund_review", "received"].includes(progress.payment.state) })}</p>
        {!member && decision.reason_code && <p>理由代碼（不對客）：{decision.reason_code}</p>}
        {items.length > 0 && <ul aria-label="補正項目">{items.map(item => <li key={item}>{corrections[item].label}：{corrections[item].owner}</li>)}</ul>}
      </section>}
    {others && <section aria-label="同客戶其他有效契約">
      <h3>同客戶其他有效契約</h3>
      {others.length ? <ul>{others.map(row => <li key={row.contract_id}>{canReadContract(member, roles)
        ? <a href={"#/contracts/" + row.contract_id}>{row.contract_id}</a> : row.contract_id}・
        {row.service_codes.join("、")}・至 {taipei(row.ends_at)}</li>)}</ul> : <p>目前沒有其他有效契約。</p>}
      <p>本申辦的承接、補正、不承接或終止都不改變上列契約。</p>
    </section>}
  </>;
}

function matchesSignature(value: SignatureLookup, id: string) {
  if (value?.application_id !== id || !Object.hasOwn(signatureLabels, value.state) || !Number.isFinite(Date.parse(value.checked_at))) return false;
  if (value.state === "not_started") return value.session === null;
  return typeof value.session?.provider_session_ref === "string" && !!value.session.provider_session_ref.trim()
    && Number.isFinite(Date.parse(value.session.created_at));
}

function LoadedProgress({ id, fetcher, member, canRecover, roles = noRoles, progress, reload, held, knownSession, holdSignature }: PanelProps & {
  progress: Progress; reload: () => void; held: boolean; knownSession: boolean; holdSignature: (hold: false | "known" | "uncertain") => void;
}) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [signingUrl, setSigningUrl] = useState<string | null>(null);
  const [lookup, setLookup] = useState<SignatureLookup | null>(null);
  const [signatureUncertain, setSignatureUncertain] = useState(held);
  const [revising, setRevising] = useState(false);
  // A lost response has to be retried as the same request.
  const [retryKey] = useState(() => idempotencyKey("retry_subscription_activation"));
  const activationEvent = progress.legendflow.event_ref;
  const canLookUp = (member || canRecover || roles.includes("company_acceptor"))
    && (progress.customer_signature.state !== "verified" || progress.can_revise)
    && !["withdrawn", "rejected"].includes(progress.state);
  const signatureState = signatureUncertain ? "unknown" : signingUrl ? "pending"
    : lookup && lookup.state !== "not_started" ? lookup.state : progress.customer_signature.state;
  const maySign = !signingUrl && signatureState !== "unknown" && (!lookup || ["not_started", "failed", "expired"].includes(lookup.state));
  const displayed = signatureState === progress.customer_signature.state ? progress : {
    ...progress, customer_signature: { state: signatureState, id: null, at: null },
    waiting_on: signatureState === "unknown" ? "signature_result"
      : progress.waiting_on === "signature_result" ? "customer_signature" : progress.waiting_on,
  };
  const path = "/applications/" + encodeURIComponent(id);
  const invoke = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (failure) {
      setError(describe(failure));
    } finally {
      setBusy(false);
    }
  };

  const sign = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const consentId = new FormData(event.currentTarget).get("consent");
    if (busy || !maySign || !progress.package_sha256) return;
    void invoke(async () => {
      try {
        const result = await request<{ redirect_url: string }>(fetcher, path + "/customer-signature", {
          body: { package_version_id: progress.package_version_id, package_sha256: progress.package_sha256,
            electronic_signing_consent_id: consentId, return_route: "application_progress" },
          key: idempotencyKey("create_customer_signature"), etag: '"' + progress.application_version + '"',
        });
        if (!result.value?.redirect_url) throw new Error("未取得簽署連結，請查詢原簽署。");
        setLookup(null);
        holdSignature("known");
        setSigningUrl(result.value.redirect_url);
      } catch (failure) {
        if (!(failure instanceof SubscriptionApiError) || failure.status >= 500 || failure.status === 409) {
          setLookup(null);
          holdSignature("uncertain");
          setSignatureUncertain(true);
        }
        throw failure;
      }
    });
  };

  return <section className="panel" aria-labelledby="subscription-progress">
    <h2 id="subscription-progress">訂閱進度</h2>
    <ActionError error={error} />
    <button type="button" disabled={busy} onClick={reload}>重新查詢</button>
    <CaseSummary progress={displayed} member={member} roles={roles} />
    <dl>
      <dt>申辦 ID</dt><dd>{progress.application_id}</dd>
      <dt>申辦版本</dt><dd>{progress.application_version}</dd>
      <dt>申辦狀態</dt><dd>{label(progress.state)}</dd>
      <dt>方案</dt><dd>{progress.plan_title ?? "待核定"}</dd>
      <dt>方案成交總額</dt><dd>{progress.fixed_total ? progress.fixed_total.amount + " " + progress.fixed_total.currency : "待核定"}
        {progress.billing_interval && "／" + (intervals[progress.billing_interval] ?? progress.billing_interval)}（依客戶確認版本）</dd>
      {!!progress.evaluation_version && <><dt>匹配評估版本</dt><dd>{progress.evaluation_version}（承接時再次驗證）</dd></>}
      {progress.shared_model_ref && <><dt>共用模型</dt><dd>{progress.shared_model_ref}</dd></>}
      {progress.preceding_contract_id && <><dt>原契約</dt><dd>{canReadContract(member, roles)
        ? <a href={"#/contracts/" + progress.preceding_contract_id}>{progress.preceding_contract_id}</a> : progress.preceding_contract_id}</dd></>}
    </dl>
    <table className="case-matrix">
      <caption>條件矩陣：正常條件自動推進，只有真正阻塞需要處理</caption>
      <thead><tr><th scope="col">條件</th><th scope="col">目前狀態</th><th scope="col">依據</th><th scope="col">責任</th><th scope="col">下一步</th></tr></thead>
      <tbody>{conditions(displayed, member, roles).map(row => <tr key={row.name} data-blocking={Boolean(row.blocking)}>
        <th scope="row">{row.name}</th><td>{row.state}</td><td>{row.basis}</td><td>{row.owner}</td><td>{row.next ?? "無"}</td>
      </tr>)}</tbody>
    </table>
    <EndedNotice progress={progress} linkRefund={!member && canReadRefund(roles)} />
    {canLookUp && <button type="button" disabled={busy} onClick={() => void invoke(async () => {
      setLookup(null);
      holdSignature("uncertain");
      setSignatureUncertain(true);
      const { value } = await request<SignatureLookup>(fetcher, path + "/customer-signature");
      if (!matchesSignature(value, id) || ((knownSession || progress.customer_signature.state === "unknown") && !value.session)) {
        throw new Error("無法核對原簽署，請重新查詢。");
      }
      if (value.state !== "pending") setSigningUrl(null);
      holdSignature(["not_started", "failed", "expired"].includes(value.state) ? false : "known");
      setLookup(value);
      setSignatureUncertain(false);
    })}>查詢原簽署</button>}
    {lookup && <p role="status">{lookup.session
      ? <>原簽署事件 {lookup.session.provider_session_ref} · {signatureLabels[lookup.state] ?? lookup.state} · 送出 {taipei(lookup.session.created_at)}</>
      : "尚無簽署事件"} · 最後查詢 {taipei(lookup.checked_at)}{lookup.state === "unknown" && "。結果查明前不可要求客戶重新簽署。"}</p>}
    <ActivationNotice progress={progress} member={member} />
    {canRecover && progress.legendflow.state === "unknown" && progress.entitlement.state === "active" &&
      (typeof activationEvent === "string" && activationEvent.trim() ? <div>
      <button type="button" disabled={busy} onClick={() => void invoke(async () => {
        await request<Progress>(fetcher, "/subscriptions/applications/" + encodeURIComponent(id) + "/activation-sync/retry",
          { body: { reason_code: "provider_confirmed_not_executed", event_ref: activationEvent }, key: retryKey });
        reload();
      })}>恢復原開通事件</button>
      <p>只有來源確認原事件未執行，且契約與權益仍有效時才會重送；不會另建訂閱、契約或付款。</p>
    </div> : <p role="status">缺少原開通事件識別，請重新查詢後再恢復。</p>)}
    {!!progress.portfolios.length && <ul aria-label="申辦的模型">
      {progress.portfolios.map(row => <li key={row.portfolio_ref}>{row.portfolio_ref} · 上架 v{row.listing_version} · 方案 {row.offer_version}</li>)}
    </ul>}
    {member && progress.can_revise && <section aria-label="重新確認申辦內容">
      <h3>重新確認申辦內容</h3>
      <p>公司已退回原簽署，原簽署不再使用。您可以改選方案或模型，或以相同內容重新簽署。申辦編號不變，現有其他服務不受影響。</p>
      <button type="button" aria-expanded={revising} onClick={() => setRevising(open => !open)}>{revising ? "維持原內容" : "改選方案或模型"}</button>
      {revising && <>
        <p>變更後須重新評估適合度並重新簽署；身分審查結果保留。</p>
        <Checkout fetcher={fetcher} member revising={{ id, version: progress.application_version, onRevised: reload }} />
      </>}
    </section>}
    {member && maySign && (progress.state === "draft" || (progress.can_revise && !revising)) && progress.package_sha256 && <form onSubmit={sign}>
      <label>電子簽署同意證據 ID <input name="consent" required /></label>
      <button type="submit" disabled={busy}>{progress.can_revise ? "以相同內容重新簽署" : "建立契約客簽"}</button>
    </form>}
    {member && signingUrl && !signatureUncertain && <p>簽署端回傳連結 <code>{signingUrl}</code></p>}
    {member && progress.can_withdraw && <button disabled={busy} onClick={() => {
      void invoke(async () => {
        await request(fetcher, path + "/withdrawal", {
          body: { reason_code: "member_declined_subscription" }, key: idempotencyKey("withdraw_application"),
          etag: '"' + progress.application_version + '"',
        });
        reload();
      });
    }}>放棄本次申辦</button>}
  </section>;
}
