import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { instantMicros } from "../analytics/AnalyticsTime";
import {
  ClarificationCase, correctionText, judgementText, sameEvaluation, timeText, useClarification, type JudgementDraft,
} from "./ClarificationCase";
import { CustomerProfileFacts, RequirementFacts } from "./CustomerProfileFacts";
import type { Judgement } from "./judgements";
import type { MatchingState, MatchingView } from "./MatchingScreen";

export const labels: Record<MatchingState, string> = {
  eligible: "符合資格", needs_review: "需釐清", no_match: "無匹配", excluded: "已排除",
};
const reasons: Record<string, string> = {
  evaluation_pending: "尚未評估",
  evaluation_stale: "來源已更新，請重新評估",
  profile_incomplete: "適合度尚未確認或缺少授權的屬性",
  profile_expired_or_incomplete: "投資屬性已到期或資料不足",
  suitability_denied: "適合度未通過，停止推薦",
  service_not_denied: "不合適結論未涵蓋此契約的服務",
  source_unavailable: "型錄或固定方案來源暫不可用",
  ambiguous_listing: "型錄存在衝突版本",
  listing_unavailable: "型錄未開放新訂閱",
  risk_snapshot_unavailable: "風險資料不足或已到期",
  market_restricted: "市場受限制",
  risk_outside_profile: "超出有效風險範圍",
  horizon_not_provided: "客戶尚未提供投資期限",
  horizon_too_short: "投資期限短於模型要求",
  liquidity_not_provided: "客戶尚未提供資金流動需求",
  liquidity_mismatch: "資金流動需求與模型不符",
  fixed_offer_unavailable: "固定方案或上架版本待確認",
  qualification_required: "尚未具備方案資格",
  service_not_assessed: "適合度尚未涵蓋該服務",
  meets_versioned_rules: "符合該次評估規則",
  eligible_listings: "已有符合資格的既有模型組合",
  clarification_required: "請釐清缺件，補齊後重新評估",
  no_eligible_listing: "該次評估沒有符合資格的組合",
};

export const reasonText = (code: string) => Object.hasOwn(reasons, code) ? reasons[code] : code || "尚未取得";
const dateTime = new Intl.DateTimeFormat("zh-TW", {
  timeZone: "Asia/Taipei", dateStyle: "medium", timeStyle: "medium", hour12: false,
});
export const timestamp = (value: string) => Number.isFinite(Date.parse(value))
  ? `${dateTime.format(new Date(value))}（臺北時間）` : "尚未取得";

const riskLabels: Record<string, string> = { low: "低", moderate: "中", high: "高", very_high: "很高" };
type Candidate = MatchingView["candidates"][number];
const knownRisk = (code: string) => Object.hasOwn(riskLabels, code);

export function marketRisk({ market, risk_level }: Candidate) {
  const risk = knownRisk(risk_level) ? riskLabels[risk_level]
    : risk_level?.trim() ? `未知（${risk_level}）` : "尚未取得";
  return `${market?.trim() || "尚未取得"}／${risk}`;
}

// Guard positive display only. Command authorization still uses the server state.
export function supportsEligibility(view: MatchingView, row: Candidate) {
  return Boolean(row.state === "eligible" && row.reason === "meets_versioned_rules"
    && view.evaluation_version && view.rule_version?.trim() && view.profile_version?.trim()
    && view.assessment_ref?.trim() && view.evaluated_at && Number.isFinite(Date.parse(view.evaluated_at))
    && row.portfolio_ref?.trim() && row.market?.trim() && knownRisk(row.risk_level) && Number.isFinite(Date.parse(row.risk_as_of))
    && Number.isSafeInteger(row.listing_version) && row.listing_version > 0
    && row.description_version?.trim() && row.offer?.offer_version?.trim());
}

export function resultLabel(view: MatchingView, row?: Candidate, includeReason = false) {
  const { state, reason } = row ?? view;
  if (state === "eligible") {
    const supported = row ? supportsEligibility(view, row)
      : reason === "eligible_listings" && view.candidates.some(item => supportsEligibility(view, item));
    if (!supported) return "依據不足";
  }
  const label = !row && reason === "source_unavailable" ? "暫時無法評估" : labels[state];
  return includeReason ? `${label} · ${reasonText(reason)}` : label;
}

export function historyLabel(view: MatchingView, run: MatchingView["history"][number], previous?: string) {
  if (run.evaluation_version !== view.evaluation_version) {
    return run.state === "eligible" ? previous ?? "待查看依據" : labels[run.state];
  }
  if (view.stale && view.reason === "evaluation_stale") {
    return originalRunLabel(view);
  }
  return resultLabel(view);
}

// The stale latest run retains its state in history, but not its original reason.
function originalRunLabel(view: MatchingView) {
  const matches = view.history.filter(run => run.evaluation_version === view.evaluation_version);
  const [run] = matches;
  if (!run || matches.length !== 1 || run.rule_version !== view.rule_version) return "依據不足";
  // Offset spelling can differ. Compare the full instant and never match two invalid times.
  const evaluatedAt = view.evaluated_at === null ? null : instantMicros(view.evaluated_at);
  if (evaluatedAt === null || instantMicros(run.evaluated_at) !== evaluatedAt) return "依據不足";
  if (run.state === "eligible" && !view.candidates.some(row => supportsEligibility(view, row))) return "依據不足";
  return labels[run.state] ?? "依據不足";
}

interface DrawerProps {
  view: MatchingView;
  subject: string;
  historical: boolean;
  needsReview: boolean;
  pending?: "unknown" | "changed";
  fetcher: typeof fetch;
  endpoint: string;
  draft: JudgementDraft;
  onDraft: (draft: JudgementDraft) => void;
  onJudge?: (judgement: Judgement) => void;
  onDenied: (reference: string) => void;
  children: ReactNode;
}

// Mounted only for an authorized ready page. Leaving that page discards the
// open state as well as the evidence. Commands and recovery stay with the page.
export function ClarificationDrawer({ view, subject, historical, needsReview, pending, fetcher, endpoint,
  draft, onDraft, onJudge, onDenied, children }: DrawerProps) {
  const [open, setOpen] = useState(false);
  const response = useClarification({ open, fetcher, endpoint, subject, onDenied,
    run: historical ? view.evaluation_version : null });
  const changed = response.kind === "ready" && !sameEvaluation(response.data, view, historical);
  // Never label another run's answers or saved judgements as the open evaluation.
  const record = changed ? { kind: "changed" as const } : response;
  const trigger = useRef<HTMLButtonElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const readOnly = historical || view.stale;
  const unavailable = view.reason === "source_unavailable";

  useLayoutEffect(() => {
    const modal = dialog.current;
    if (!open || !modal) return;
    const root = document.getElementById("root");
    const wasInert = root?.hasAttribute("inert");
    const scroll = document.documentElement.style;
    const previousOverflow = scroll.overflow;
    modal.showModal();
    root?.setAttribute("inert", "");
    scroll.overflow = "hidden";
    close.current?.focus({ preventScroll: true });
    return () => {
      if (modal.open) modal.close();
      if (!wasInert) root?.removeAttribute("inert");
      scroll.overflow = previousOverflow;
      trigger.current?.focus({ preventScroll: true });
    };
  }, [open]);

  return <div className="lookup">
    {view.evaluation_version !== null && <button type="button" className="worklist-reload" ref={trigger}
      aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(true)}>
      {needsReview && !readOnly && !unavailable ? "檢視需釐清事項" : "檢視評估依據"}
    </button>}
    {!open && children}
    {open && createPortal(
      <dialog ref={dialog} aria-labelledby="clarification-title" aria-modal="true" className="work-item matching-clarification"
        onClose={() => setOpen(false)} onCancel={event => { event.preventDefault(); setOpen(false); }}>
        {/* The portal is outside .app-shell and its shared focus-ring selector. */}
        <style>{`
          .work-item.matching-clarification {
            margin: 0 0 0 auto; width: min(100%, 48rem); max-width: 100%; height: 100%; max-height: 100%;
            color: var(--text-primary); box-shadow: var(--shadow-overlay); overflow-wrap: anywhere;
            overscroll-behavior: contain; padding-top: 0;
          }
          .matching-clarification :focus-visible {
            outline: var(--focus-width) solid var(--focus-color); outline-offset: var(--focus-width);
          }
          .matching-clarification > header {
            position: sticky; top: 0; z-index: 1; background: var(--surface);
            padding-block: calc(var(--space-4) + var(--space-1)) var(--space-1);
          }
        `}</style>
        <header>
          <h3 id="clarification-title">適合度釐清與重大變動處理</h3>
          <button type="button" className="worklist-reload" ref={close} onClick={() => setOpen(false)}>關閉</button>
        </header>
        <p>{historical ? "歷史評估 · 唯讀" : view.stale ? "結果已過期 · 唯讀" : "原評估依據 · 唯讀"}</p>
        {readOnly && <p>當時結果不可供新申辦。</p>}
        <dl>
          <div><dt>客戶 ID</dt><dd>{subject}</dd></div>
          {!historical && <div><dt>目前匹配資料版本</dt><dd>{view.version}</dd></div>}
          <div><dt>Profile 版本</dt><dd>{view.profile_version ?? "尚未取得"}</dd></div>
          <div><dt>適合度評估引用</dt><dd>{view.assessment_ref ?? "尚未取得"}</dd></div>
          <div><dt>評估版本</dt><dd>{view.evaluation_version}</dd></div>
          <div><dt>規則版本</dt><dd>{view.rule_version ?? "尚未取得"}</dd></div>
          <div><dt>評估時點</dt><dd>{view.evaluated_at ? timestamp(view.evaluated_at) : "尚未取得"}</dd></div>
          <div><dt>Profile 更新時點</dt><dd>{timeText(record, "profile_updated_at")}</dd></div>
          <div><dt>資料有效期限</dt><dd>{timeText(record, "profile_valid_until")}</dd></div>
        </dl>
        <h3>觸發規則與疑點</h3>
        <p>{historical && view.stale && view.reason === "evaluation_stale"
          ? originalRunLabel(view) : resultLabel(view, undefined, true)}</p>
        {view.candidates.length > 0 && <table className="data">
          <caption>逐項評估依據</caption>
          <thead><tr><th scope="col">模型與來源版本</th><th scope="col">市場／風險級別與資料時點</th><th scope="col">模型要求與客戶答案</th><th scope="col">狀態與原因</th></tr></thead>
          <tbody>{view.candidates.map(row => <tr key={row.portfolio_ref}>
            <th scope="row">{row.name}<div>{row.portfolio_ref?.trim() ? row.portfolio_ref : "尚未取得"}</div>
              <div>上架版 {row.listing_version ?? "尚未取得"} · 說明版 {row.description_version?.trim() || "尚未取得"}</div>
              {row.offer && <div>方案版 {row.offer.offer_version?.trim() || "尚未取得"}</div>}</th>
            <td>{marketRisk(row)}<div>{timestamp(row.risk_as_of)}</div></td>
            <td><RequirementFacts row={row} state={record} /></td>
            <td>{resultLabel(view, row, true)}</td>
          </tr>)}</tbody>
        </table>}
        <h3>客戶答案與核定限制</h3>
        <CustomerProfileFacts state={record} />
        <h3>釐清與既有服務</h3>
        <dl>
          <div><dt>釐清登記</dt><dd>{view.clarification_requested ? "已登記釐清" : "未登記釐清"}</dd></div>
          <div><dt>網站更正案與最後回覆</dt><dd>{correctionText(record)}</dd></div>
          <div><dt>專業判斷結論</dt><dd>{judgementText(record)}</dd></div>
          <div><dt>契約與既有服務影響</dt><dd>請關閉抽屜，在「重評對契約與既有服務的影響」查詢並提出處理建議。</dd></div>
          <div><dt>對客處理說明</dt><dd>核定模板待核定（TBD），目前不會自動通知客戶。{!readOnly && view.state === "no_match"
            && "可說明目前無可提供的合適組合。"}請勿提供規則代碼、內部判斷或 AML 資訊。</dd></div>
          <div><dt>重新評估條件</dt><dd>客戶資料、模型目錄或核定規則有新版。重新評估週期待核定。</dd></div>
        </dl>
        <p>原答案如有誤，須由客戶在網站更正。取得新版資料或規則後再重新評估。</p>
        {pending && <p role="status">{pending === "unknown" ? "原請求結果未知" : "版本衝突"}，請關閉後核對原請求。</p>}
        <ClarificationCase state={record} version={view.version} readOnly={readOnly} draft={draft} onDraft={onDraft}
          onSubmit={onJudge} />
        {!readOnly && record.kind === "ready" && <footer className="lookup">{children}</footer>}
      </dialog>, document.body)}
  </div>;
}
