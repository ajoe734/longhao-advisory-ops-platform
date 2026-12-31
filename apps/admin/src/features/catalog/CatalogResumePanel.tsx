import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import { CatalogApiError, isSettled } from "./api";
import { serviceStatus } from "./modelStatus";
import { formatTime, listingLabel } from "./PortfolioSourceDetails";
import { exclusions, ServiceDecisions, serviceDecisions, undecidedServices } from "./ServiceDecisions";
import { taipeiInstant, useFields, type Issue } from "./useFields";
import type {
  ApiProblem, PortfolioCatalogRecord, ResumeAttempt, ResumeClient, ResumeCommand, ResumeCondition,
  ResumeConditionName, ResumeOutcome, ResumeReadiness, ResumeReceipt, RiskConfirmation,
} from "./types";

type Reading = { status: "loading" } | { status: "error"; message: string } | { status: "ready"; value: ResumeReadiness };

const conditionLabels: Record<ResumeConditionName, string> = {
  pause_release: "暫停解除", current_approval: "最近核准版", source_recovery: "來源恢復", risk_level: "風險等級",
  product_review: "產品複核", research_review: "研究複核", compliance_review: "法遵複核", service_links: "服務關聯",
  data_freshness: "資料新鮮度", display_rights: "展示權利",
};
const statusLabels: Record<ResumeCondition["status"], string> = { satisfied: "已滿足", unmet: "未滿足", unknown: "未知" };
const reasonLabels = new Map([
  ["release_not_recorded", "尚無解除紀錄"], ["pause_evidence_missing", "缺少暫停紀錄"], ["pause_review_mismatch", "暫停紀錄已不是同一筆"],
  ["never_approved", "從未核准上架"], ["newer_source_revision", "已有較新的來源"], ["latest_source_quarantined", "最新來源遭隔離"],
  ["no_source_after_pause", "暫停後沒有新來源"], ["source_recovery_unverified", "缺少來源恢復佐證"],
  ["risk_level_changed", "風險等級已改變"], ["no_approved_baseline", "沒有核准版可比對"],
  ["no_review_after_pause", "暫停後尚未複核"], ["review_predates_pause", "複核早於暫停"],
  ["revision_changes_requested", "該修訂已退修"], ["revision_paused", "該修訂已暫停"],
  ["research_review_mismatch", "研究確認已不是同一筆"], ["research_supervisor_required", "須由研究主管確認"],
  ["unavailable", "暫時無法取得"], ["expired", "已過期"], ["incomplete", "資料不完整"], ["unverified", "無法驗證"],
  ["pending_approval", "待核定"], ["source_freshness_window_missing", "缺少有效期限"],
  ["source_freshness_expired", "有效期限已過"], ["source_freshness_window_invalid", "有效期限早於來源資料時間"],
  ["source_freshness_not_valid_at_resume", "資料有效期限須晚於恢復生效時間"],
]);
const roleLabels = new Map([
  ["product_operator", "產品營運"], ["research_supervisor", "研究主管"], ["compliance_reviewer", "法遵審查"],
]);
// How the command settles a condition that does not have to be satisfied first.
const settledBy: Partial<Record<ResumeConditionName, string>> = {
  pause_release: "由本次恢復決定解除", current_approval: "只能回到暫停前的審查狀態", source_recovery: "須附來源恢復佐證",
  risk_level: "以研究主管的暫停後確認為準", product_review: "提醒核對，不阻擋送出", compliance_review: "由執行恢復的法遵人員承擔",
  data_freshness: "須附核定依據及有效期限", display_rights: "須附核定依據",
};
const evidenceFields: [name: string, label: string][] = [
  ["reason_code", "恢復原因代碼"], ["evidence_ref", "恢復核定佐證"], ["source_recovery_evidence_ref", "來源恢復佐證"],
  ["source_freshness_valid_until", "資料有效期限（台北時間）"],
  ["data_freshness", "資料新鮮度核定依據"], ["display_rights", "展示權利核定依據"],
];

const conflicts: Record<string, string> = {
  catalog_listing_not_paused: "所選型錄已不在暫停狀態。",
  catalog_unapproved_scope_forbidden: "此版本從未核准，不能開放新訂閱或既有服務。",
  catalog_resume_scope_unsupported: "核准版恢復須包含新訂閱，生效且確認同步後才對客公開。",
  catalog_resume_scope_invalid: "恢復範圍含未核對的服務。",
  catalog_resume_scope_incomplete: "仍有既有服務未決定是否恢復。",
};

function reasonText(reason: string | null) {
  return reason === null ? "" : reasonLabels.get(reason) ?? `未辨識的原因（${reason}）`;
}

function problemText(problem: ApiProblem, version: number) {
  const trace = problem.correlation_id ? `（${problem.code}，追蹤碼 ${problem.correlation_id}）` : `（${problem.code}）`;
  switch (problem.status) {
    case 401: return "登入已失效，請重新登入。" + trace;
    case 403: return "權限不足。查詢與恢復都須具服務影響讀取權限，恢復另限法遵審查或法遵主管。" + trace;
    case 404: return "查無此型錄紀錄，或您無權檢視。" + trace;
    case 412: return (problem.current_version && problem.current_version !== version
      ? `版本已更新，您核對的是 v${version}，目前是 v${problem.current_version}。請重新載入型錄。`
      : `版本仍是 v${version}，但來源、服務關聯或決定上架的修訂已改變。請重新核對。`) + trace;
    case 409: {
      const failed = [...(problem.detail ?? "").matchAll(/([a-z_]+):([a-z_]+)/g)].map(([, name = "", reason = ""]) =>
        `${Object.hasOwn(conditionLabels, name) ? conditionLabels[name as ResumeConditionName] : name}：${reasonText(reason)}`);
      if (problem.code === "catalog_resume_conditions_unmet" && failed.length) return `恢復條件不齊。${failed.join("、")}。` + trace;
      return (Object.hasOwn(conflicts, problem.code) ? conflicts[problem.code] : "恢復條件或範圍不符，請重新核對。") + trace;
    }
    case 422: return "送出內容不符格式，請核對欄位。" + trace;
    default: return "伺服器無法完成這次請求。" + trace;
  }
}

/** UC-02-C step 4. Records that research reviewed the risk after the pause. The listing stays paused. */
function RiskReview({ record, pauseReviewId, onConfirm }: { record: PortfolioCatalogRecord; pauseReviewId: string; onConfirm: (body: RiskConfirmation) => void }) {
  const fields = useFields(record, "risk", { reason_code: "risk_reviewed_after_pause" });
  const { value, control, note } = fields;
  if (fields.guard) return fields.guard;
  function submit(event: FormEvent) {
    event.preventDefault();
    const issues = [["reason_code", "請填寫確認原因"], ["note", "請說明已核對的風險、資料時點與展示權利"]]
      .filter(([name = ""]) => !value(name)).map(([name = "", message = ""]) => ({ name, message }));
    fields.setIssues(issues);
    if (issues.length) return;
    fields.clear();
    onConfirm({ pause_review_id: pauseReviewId, reason_code: value("reason_code"), note: value("note") });
  }
  return <form noValidate onSubmit={submit} aria-label="研究風險確認">
    <h4>研究主管風險確認</h4>
    {fields.notice}
    {fields.summary}
    <p>來源連線恢復不等於風險已釐清。確認後模型仍維持暫停，須由法遵另行決定恢復範圍。</p>
    <label>確認原因<input type="text" autoComplete="off" maxLength={80} {...control("reason_code")} />{note("reason_code")}</label>
    <label>核對內容<textarea rows={3} maxLength={4000} {...control("note")} />{note("note")}</label>
    <button type="submit" className="primary">記錄風險確認</button>
  </form>;
}

/** Only a well-formed refusal settles a resume. See ``isSettled``. */
export function failedResume(error: unknown, version: number, resent: boolean): ResumeOutcome {
  if (!(error instanceof CatalogApiError) || typeof error.problem.code !== "string") return { kind: "unknown" };
  const { code } = error.problem;
  const message = problemText(error.problem, version);
  return { kind: isSettled(error, resent) && code !== "idempotency_payload_mismatch" ? "refused" : "unknown", message };
}

// Mirrors which conditions the command never settles by reference. The server still decides.
function blocks({ condition, status, reason, review }: ResumeCondition) {
  switch (condition) {
    case "pause_release": return review === null;
    case "current_approval": return status !== "satisfied" && reason !== "never_approved";
    case "source_recovery": return status === "unmet";
    case "risk_level": return status === "unmet" || reason === "latest_source_quarantined";
    case "research_review": return status !== "satisfied" || review?.role !== "research_supervisor";
    case "service_links": return status !== "satisfied";
    default: return false;
  }
}

function Conditions({ value }: { value: ResumeReadiness }) {
  return <div className="catalog-table-scroll"><table className="data">
    <caption>恢復條件（查詢於 {formatTime(value.as_of)}）</caption>
    <thead><tr><th scope="col">條件</th><th scope="col">狀態</th><th scope="col">原因</th><th scope="col">處理方式</th></tr></thead>
    <tbody>{value.conditions.map(item => <tr key={item.condition}>
      <th scope="row">{conditionLabels[item.condition]}</th>
      <td>{statusLabels[item.status]}</td>
      <td>{reasonText(item.reason) || "無"}</td>
      <td>{blocks(item) ? <strong className="catalog-danger">須先處理
        {item.pending_role && `，待${roleLabels.get(item.pending_role) ?? item.pending_role}`}</strong>
        : item.status === "satisfied" ? "無須處理" : settledBy[item.condition]}</td>
    </tr>)}</tbody>
  </table></div>;
}

function Receipt({ receipt, replayed }: { receipt: ResumeReceipt; replayed: boolean }) {
  const { resume_summary: summary } = receipt;
  const at = (id: string) => formatTime(receipt.reviews.find(review => review.id === id)?.decided_at);
  const resumed = summary.resumed_service_refs;
  const scheduled = summary.resume_scope.new_subscriptions === "resume" &&
    receipt.service_restriction?.review_id === summary.pause_review_id;
  const stopped = [
    ...summary.non_resumable_services.map(item => `${item.service_ref}（${exclusions[item.reason] ?? item.reason}）`),
    ...summary.deferred_application_refs.map(id => `${id}（待簽申辦，個別處理）`),
    ...(summary.resume_scope.existing_services === "keep_paused" ? ["既有服務維持暫停"] : []),
    ...(summary.resume_scope.new_subscriptions === "keep_paused" ? ["新訂閱維持暫停"] : []),
  ];
  return <>
    {scheduled ? <div role="status">
      <strong>恢復已排程</strong>，生效時間為 {formatTime(receipt.effective_at)}。生效前維持原限制。
      <p>核定恢復既有服務 {resumed.length} 件{resumed.length > 0 && `（${resumed.join("、")}）`}。</p>
      <p>仍停止：{stopped.join("、") || "無"}</p>
    </div> : <StatePanel kind="recovered" failedAt={`暫停於 ${at(summary.pause_review_id)}`} recoveredAt={at(summary.resume_review_id)}
      restored={`型錄 v${receipt.version}・${listingLabel(receipt)}${
        summary.resume_scope.new_subscriptions === "resume" ? "、新訂閱" : ""}${
        resumed.length ? `、既有服務 ${resumed.length} 件 ${resumed.join("、")}` : ""}`}
      stopped={stopped.join("、") || "無"} />}
    {summary.resume_scope.new_subscriptions === "resume" && !receipt.customer_visible &&
      <p>尚未確認會員可見。請重新載入，查核生效時間與對外目錄回執。</p>}
    <p>{replayed && "已取回原收據，未新增第二筆。"}暫停期間的過時訊號不補發。清單仍是送出前讀到的內容，請重新載入核對。</p>
  </>;
}

export function CatalogResumePanel({ record, client, attempt, pending, isCurrent, onConfirmRisk, onSend, onDiscard, onClose, onReload }: {
  record: PortfolioCatalogRecord;
  client: ResumeClient;
  attempt?: ResumeAttempt;
  pending: boolean;
  isCurrent: () => boolean;
  /** Present for a research supervisor only. The service checks the role again. */
  onConfirmRisk?: (body: RiskConfirmation) => void;
  onSend: (attempt: ResumeAttempt) => void;
  onDiscard: () => void;
  onClose: () => void;
  onReload: () => void;
}) {
  const title = useRef<HTMLHeadingElement>(null);
  const request = useRef<AbortController | null>(null);
  const [reading, setReading] = useState<Reading>({ status: "loading" });
  const [command, setCommand] = useState<ResumeCommand | null>(null);
  const [original, setOriginal] = useState({ at: "尚未查詢", text: "" });

  useLayoutEffect(() => {
    title.current?.focus();
    return () => request.current?.abort();
  }, []);
  useEffect(() => {
    if (!attempt) void load();
    // Only the first view reads on its own. Later reads follow an explicit choice.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Runs one read at a time and drops an answer that is no longer for this selection.
  async function latest<T>(read: (signal: AbortSignal) => Promise<T>, done: (value: T) => void, failed: (message: string) => void) {
    request.current?.abort();
    const { signal } = request.current = new AbortController();
    try {
      const value = await read(signal);
      if (!signal.aborted && isCurrent()) done(value);
    } catch (error) {
      if (!signal.aborted && isCurrent()) failed(error instanceof CatalogApiError && typeof error.problem.code === "string"
        ? problemText(error.problem, record.version) : "回應缺漏或與所選版本不符，請重新查詢。");
    }
  }

  function load() {
    fields.resetDecisions();
    setReading({ status: "loading" });
    setCommand(null);
    setIssues([]);
    return latest(signal => client.resumeReadiness(record, signal),
      value => setReading({ status: "ready", value }), message => setReading({ status: "error", message }));
  }

  function findOriginal({ record: sent }: ResumeAttempt) {
    const known = new Set((sent.reviews ?? []).map(review => review.id));
    return latest(() => client.get(sent.id), ({ value }) => {
      if (value.id !== sent.id || value.tenant_id !== sent.tenant_id || !Array.isArray(value.reviews)) throw new Error("Unexpected record");
      const resumed = value.reviews.some(review => (review.action as string) === "resume" && !known.has(review.id));
      setOriginal({ at: formatTime(new Date().toISOString()), text: value.version === sent.version
        ? `型錄目前仍是 v${sent.version}，尚未看到恢復紀錄，但原請求可能仍在處理。`
        : `型錄目前為 v${value.version}・${listingLabel(value)}，${resumed
          ? "有新的恢復紀錄，但無法證明出自這筆請求。" : "沒有新的恢復紀錄。"}請以原鍵重送取得這筆請求的結果。` });
    }, message => setOriginal({ at: formatTime(new Date().toISOString()), text: "查詢原筆失敗。" + message }));
  }

  const ready = !attempt && reading.status === "ready" ? reading.value : undefined;
  const impact = ready?.service_impact.status === "known" ? ready.service_impact : undefined;
  const pause = ready?.conditions.find(item => item.condition === "pause_release")?.review;
  const research = ready?.conditions.find(item => item.condition === "research_review")?.review;
  const open = ready && impact && pause && research && !ready.action_source && !ready.conditions.some(blocks)
    ? { impact, pause, research, approved: !ready.conditions.some(item => item.reason === "never_approved") } : undefined;
  // A paused row alone does not authorize the form. Keep local evidence across
  // retries, but only activate its draft after the dedicated readiness check.
  const fields = useFields(record, "resume", {}, { editable: !!open, submitted: attempt?.outcome.kind === "confirmed" });
  const { form, prefix, setIssues, value, control, note } = fields;
  const unreviewed = ready && pause && !ready.action_source && ready.conditions.some(item =>
    item.condition === "research_review" && item.status !== "satisfied" && item.pending_role === "research_supervisor") &&
    !ready.conditions.some(item => item.condition === "source_recovery" && item.status === "unmet") ? pause : undefined;
  const services = open?.approved && form.existing_services === "resume_verified" ? open.impact.active_services.items : [];

  function prepare(event: FormEvent) {
    event.preventDefault();
    if (!open || !isCurrent()) return;
    const until = taipeiInstant(value("source_freshness_valid_until"));
    const found: Issue[] = [];
    if (open.approved && !value("existing_services")) found.push({ name: "existing_services", message: "請選擇既有服務處理" });
    found.push(...undecidedServices(services, value));
    for (const [name, label] of evidenceFields) {
      if (!value(name)) found.push({ name, message: `請填寫${label}` });
      else if (name === "source_freshness_valid_until") {
        if (!(until > Date.now())) found.push({ name, message: `${label}須晚於現在` });
        else if (record.effective_at && until <= Date.parse(record.effective_at)) {
          found.push({ name, message: `${label}須晚於恢復生效時間` });
        }
      }
    }
    setIssues(found);
    if (found.length) return;
    setCommand({
      expected_portfolio_ref: record.portfolio_ref,
      expected_source_snapshot_sha256: record.source_snapshot_sha256,
      reason_code: value("reason_code"),
      evidence_ref: value("evidence_ref"),
      pause_review_id: open.pause.id,
      research_review_id: open.research.id,
      source_recovery_evidence_ref: value("source_recovery_evidence_ref"),
      source_freshness_valid_until: new Date(until).toISOString(),
      policy_decision_refs: { data_freshness: value("data_freshness"), display_rights: value("display_rights") },
      service_impact_sha256: open.impact.preview_sha256,
      resume_scope: {
        new_subscriptions: open.approved ? "resume" : "keep_paused",
        existing_services: open.approved && value("existing_services") === "resume_verified" ? "resume_verified" : "keep_paused",
        replay_stale_signals: false,
      },
      ...serviceDecisions(services, value),
      note: value("note") || null,
    });
    title.current?.focus();
  }

  function confirm() {
    if (!command || !impact || !isCurrent()) return;
    if (Date.parse(impact.association_snapshot.valid_until) <= Date.now()) {
      setCommand(null);
      setReading({ status: "error", message: "服務關聯證據已過期，尚未送出。請重新查詢。" });
      return;
    }
    setCommand(null);
    setOriginal({ at: "尚未查詢", text: "" });
    title.current?.focus();
    // Keep the values that were confirmed. The row object may change later.
    onSend({ key: idempotencyKey("resume_portfolio_catalog"), record: { ...record }, command,
      sent: new Date().toISOString(), outcome: { kind: "unknown" } });
  }

  function sentRequest(sent: ResumeAttempt) {
    const { outcome } = sent;
    const info = { request: `${sent.key}（${sent.record.portfolio_ref} v${sent.record.version}）`, sent: formatTime(sent.sent), owner: "目前登入者", last: original.at };
    if (pending) return <StatePanel kind="pending" {...info} next="等待伺服器回執" />;
    if (outcome.kind === "confirmed") return <Receipt receipt={outcome.receipt} replayed={outcome.replayed} />;
    if (outcome.kind === "refused") return <div role="alert" className="action-error">
      <strong>這筆請求未完成恢復。</strong><p>{outcome.message}</p>
    </div>;
    return <>
      <StatePanel kind="unknown" {...info} query={() => void findOriginal(sent)}
        guidance="原請求內容與冪等鍵已保留。請先查詢原筆，需要重送時只能用原鍵，伺服器不會因此產生第二筆恢復。" />
      {outcome.message && <p role="alert">{outcome.message}</p>}
      {original.text && <p role="status">{original.text}</p>}
    </>;
  }

  return <section className="panel workbench worklist-state work-item" aria-labelledby="catalog-resume-title">
    <h3 id="catalog-resume-title" ref={title} tabIndex={-1}>恢復訂閱條件與確認</h3>
    <dl>
      <div><dt>模型</dt><dd>{record.portfolio_name}（{record.portfolio_ref}）</dd></div>
      <div><dt>紀錄版本</dt><dd>v{record.version}・{listingLabel(record)}</dd></div>
      <div><dt>來源快照版本</dt><dd>v{record.snapshot_version}</dd></div>
      <div><dt>來源快照 SHA-256</dt><dd>{record.source_snapshot_sha256}</dd></div>
      {record.effective_at && <div><dt>原核准生效時間（台北）</dt><dd>{formatTime(record.effective_at)}</dd></div>}
      <div><dt>{attempt ? "送出前的限制與責任" : "目前的限制與責任"}</dt><dd>{serviceStatus(attempt?.record ?? record)}</dd></div>
    </dl>
    {attempt ? sentRequest(attempt)
      : reading.status === "loading" ? <p role="status">查詢恢復條件中…</p>
      : reading.status === "error" ? <p role="alert">無法確認恢復條件。{reading.message}</p>
      : <Conditions value={reading.value} />}

    {ready && !open && <p role="alert" className="catalog-boundary">
      尚未滿足恢復條件，暫停限制仍在。{ready.action_source &&
        `須先處理來源快照 v${ready.action_source.snapshot_version}。`}請完成標示「須先處理」的項目後重新查詢。
    </p>}

    {unreviewed && onConfirmRisk && <RiskReview record={record} pauseReviewId={unreviewed.id} onConfirm={onConfirmRisk} />}

    {open && fields.guard}
    {open && !fields.guard && !command && <form noValidate className="work-items" onSubmit={prepare}>
      {fields.notice}
      {fields.summary}
      <h4>恢復範圍</h4>
      <p>{open.approved ? "核准版生效且確認同步後才恢復新訂閱。生效前維持原限制。"
        : "此版本從未核准，只會回到暫停前的審查狀態。新訂閱與既有服務都維持暫停。"}</p>
      {open.approved && <div className="worklist-controls"><label>既有服務處理
        <select {...control("existing_services")}>
          <option value="">請選擇</option>
          <option value="resume_verified">逐件決定恢復</option>
          <option value="keep_paused">全部維持暫停</option>
        </select>{note("existing_services")}</label></div>}
      <ServiceDecisions services={services} fields={fields} />
      <p>待簽申辦 {open.impact.pending_applications.count} 件，維持個別處理。待交付 {open.impact.pending_deliveries.count} 件，過時訊號不補發。
        已終止或退訂 {open.impact.non_resumable_services.count} 件，不會重啟。</p>
      <h4>核定依據</h4>
      <div className="worklist-controls">
        {evidenceFields.map(([name, label]) => <label key={name}>{label}
          <input type={name === "source_freshness_valid_until" ? "datetime-local" : "text"} autoComplete="off" required {...control(name)} />
          {note(name)}</label>)}
        <label>補充說明（選填）<input type="text" autoComplete="off" {...control("note")} /></label>
      </div>
      <p>系統只檢查依據是否填寫，不驗證引用內容。請勿輸入會員資料。</p>
      <button type="submit" className="primary">核對恢復內容</button>
    </form>}

    {command && <section aria-labelledby={prefix + "confirm"}>
      <h4 id={prefix + "confirm"}>確認恢復內容</h4>
      <dl>
        <div><dt>生效後的新訂閱</dt><dd>{command.resume_scope.new_subscriptions === "resume" ? "恢復" : "維持暫停"}</dd></div>
        <div><dt>既有服務</dt><dd>{command.resume_scope.existing_services === "keep_paused" ? "全部維持暫停"
          : `恢復 ${command.resumed_service_refs.length} 件・不恢復 ${command.excluded_service_refs.length} 件`}</dd></div>
        {command.resumed_service_refs.length > 0 && <div><dt>恢復的服務</dt><dd>{command.resumed_service_refs.join("、")}</dd></div>}
        {command.excluded_service_refs.length > 0 && <div><dt>不恢復的服務</dt><dd>{command.excluded_service_refs
          .map(item => `${item.service_ref}（${exclusions[item.reason]}）`).join("、")}</dd></div>}
        {evidenceFields.map(([name, label]) => <div key={name}><dt>{label}</dt><dd>{name === "source_freshness_valid_until"
          ? formatTime(command.source_freshness_valid_until) : form[name]?.trim()}</dd></div>)}
        {command.note && <div><dt>補充說明</dt><dd>{command.note}</dd></div>}
      </dl>
      <p className="catalog-boundary">送出後伺服器會重新核對版本、來源、條件與服務關聯。暫停期間的過時訊號不補發。</p>
    </section>}

    <footer className="worklist-controls">
      <button type="button" onClick={onClose}>關閉</button>
      {!pending && (attempt ? attempt.outcome.kind === "refused" : reading.status !== "loading" && !command) &&
        <button type="button" onClick={() => { if (attempt) onDiscard(); void load(); }}>重新查詢恢復條件</button>}
      {!pending && attempt && attempt.outcome.kind !== "unknown" &&
        <button type="button" className={attempt.outcome.kind === "confirmed" ? "primary" : undefined} onClick={onReload}>重新載入型錄</button>}
      {!pending && attempt?.outcome.kind === "unknown" &&
        <button type="button" onClick={() => { if (isCurrent()) onSend(attempt); }}>以原鍵重送</button>}
      {command && <>
        <button type="button" onClick={() => setCommand(null)}>返回修改</button>
        <button type="button" className="primary" onClick={confirm}>確認恢復訂閱</button>
      </>}
    </footer>
  </section>;
}
