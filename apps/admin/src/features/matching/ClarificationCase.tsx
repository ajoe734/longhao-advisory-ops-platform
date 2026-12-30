import { useEffect, useState } from "react";
import { StatePanel } from "../../shell/states";
import { instantMicros } from "../analytics/AnalyticsTime";
import { timestamp } from "./ClarificationDrawer";
import { denied, isRecord, nullableString, positiveInteger, reference, strings, type MatchingView } from "./MatchingScreen";
import { handlingLabels, judgementLabels, type Handling, type Judgement, type JudgementAction } from "./judgements";

const submitLabels: Record<Exclude<JudgementAction, "propose_service_handling">, string> = {
  explain: "完成釐清", request_correction: "請客戶更正", confirm_no_match: "確認無可提供方案",
  report_source_failure: "回報資料傳輸失敗", propose_rule_review: "提出規則檢討",
};
const consequences: Record<keyof typeof submitLabels, string> = {
  explain: "保存說明後規則結果不變。取得新版資料、模型或核定規則後才會重評。",
  request_correction: "交給客戶作業員在註冊收件建立網站更正案，理由會列在對方的「我的工作」。後台不代填客戶答案。",
  confirm_no_match: "結束本次推薦，不建立申辦或成交。有新事實才會重評。",
  report_source_failure: "本次評估改列暫時無法評估，並移出有效評估統計。請轉交資料來源負責人調查。",
  propose_rule_review: "只記錄檢討需求，這位客戶的結論不變。",
};
const progressLabels = {
  clarifiable: ["可釐清", "請核對具體規則與事實依據，再寫下結論。不修改客戶原答案。"],
  correction_pending: ["待建立更正案", "尚未向客戶提出更正。客戶作業員的「我的工作」已列出此案，建立更正案後才開始等待客戶。"],
  correction_unverified: ["更正案待確認", "目前無法確認是否已向客戶提出更正，請稍後重新載入。"],
  waiting_customer: ["等待客戶", "等待客戶在網站更正。客戶回覆後會回到本案，不需重新開單。"],
  customer_replied: ["已回覆待重評", "客戶已在網站回覆，本次評估尚未使用新答案。請核對後建立新的適合度評估，系統會自動重評。"],
  rule_conflict: ["判斷與規則衝突", "專業說明不足以滿足硬性限制，規則結果不變。可提出規則檢討，不能單獨放行這位客戶。"],
  no_match_confirmed: ["已確認無可提供方案", "本次推薦已結束。資料、模型或核定規則變動後才會重評。"],
  source_failed: ["已回報資料傳輸失敗", "目前暫時無法評估，不是無匹配。來源恢復後請重新評估。"],
} as const;

interface Correction {
  id: string; status: string; requested_fields: string[]; requested_at: string; last_reply_at: string | null; related: boolean;
}
interface SavedJudgement {
  evaluation_version: number; action: JudgementAction; reason: string; recorded_at: string;
  contract_id: string | null; handling: Handling | null;
}
// The customer's own answers next to the approved limits, as one evaluation used them.
export interface CustomerProfile {
  assessed_at: string | null; risk_tolerance: string | null; horizon_months: number | null; liquidity_need: string | null;
  preferred_risk: string | null; allowed_risks: string[]; restricted_markets: string[]; denied_services: string[] | null;
}
export interface Requirement { portfolio_ref: string; min_horizon_months: number | null; liquidity_needs: string[] | null }
export interface Clarification {
  version: number; evaluation_version: number | null; stale: boolean;
  profile_updated_at: string | null; profile_valid_until: string | null;
  customer_profile: CustomerProfile | null; requirements: Requirement[];
  progress: keyof typeof progressLabels | null; website_corrections: Correction[] | null;
  judgements: SavedJudgement[]; allowed_actions: JudgementAction[];
}
export type CaseState = { kind: "loading" } | { kind: "changed" } | { kind: "failed"; reference: string; retry: () => void }
  | { kind: "ready"; data: Clarification };

const known = (labels: object, value: unknown) => typeof value === "string" && Object.hasOwn(labels, value);
const instant = (value: unknown) => typeof value === "string" && instantMicros(value) !== null;
const optional = (valid: (value: unknown) => boolean, value: unknown) => value === null || valid(value);

const months = (value: unknown) => value === 0 || positiveInteger(value);

function validProfile(row: unknown) {
  return isRecord(row) && optional(instant, row.assessed_at) && optional(months, row.horizon_months)
    && [row.risk_tolerance, row.liquidity_need, row.preferred_risk].every(nullableString)
    && strings(row.allowed_risks) && strings(row.restricted_markets) && optional(strings, row.denied_services);
}

export function validClarification(data: unknown, subject: string): data is Clarification {
  return isRecord(data) && data.customer_id === subject && positiveInteger(data.version)
    && optional(positiveInteger, data.evaluation_version) && typeof data.stale === "boolean"
    && optional(instant, data.profile_updated_at) && optional(instant, data.profile_valid_until)
    && optional(validProfile, data.customer_profile)
    && Array.isArray(data.requirements) && data.requirements.every(row => isRecord(row) && typeof row.portfolio_ref === "string"
      && optional(months, row.min_horizon_months) && optional(strings, row.liquidity_needs))
    && optional(value => known(progressLabels, value), data.progress)
    && (data.website_corrections === null || Array.isArray(data.website_corrections) && data.website_corrections.every(row =>
      isRecord(row) && typeof row.id === "string" && typeof row.status === "string" && strings(row.requested_fields)
      && instant(row.requested_at) && optional(instant, row.last_reply_at) && typeof row.related === "boolean"))
    && Array.isArray(data.judgements) && data.judgements.every(row => isRecord(row) && positiveInteger(row.evaluation_version)
      && known(judgementLabels, row.action) && typeof row.reason === "string" && instant(row.recorded_at)
      && optional(value => typeof value === "string", row.contract_id)
      && optional(value => known(handlingLabels, value), row.handling))
    && Array.isArray(data.allowed_actions) && data.allowed_actions.every(value => known(judgementLabels, value));
}

export function sameEvaluation(data: Clarification, view: MatchingView, historical: boolean) {
  return data.evaluation_version === view.evaluation_version
    && (historical || (data.version === view.version && data.stale === view.stale));
}

// Read once per evaluation on the page and once per opened drawer.
export function useClarification({ open, fetcher, endpoint, subject, run, onDenied }: {
  open: boolean; fetcher: typeof fetch; endpoint: string; subject: string; run: number | null;
  onDenied: (reference: string) => void;
}): CaseState {
  const [state, setState] = useState<CaseState>({ kind: "loading" });
  const [reads, setReads] = useState(0);
  useEffect(() => {
    if (!open) {
      setState({ kind: "loading" });
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    const retry = () => setReads(value => value + 1);
    async function load() {
      let code = "MATCHING_CLARIFICATION";
      try {
        const response = await fetcher(`${endpoint}/clarification${run === null ? "" : `?evaluation_version=${run}`}`,
          { signal, cache: "no-store" });
        if (signal.aborted) return;
        code = reference(response);
        if (denied(response)) {
          onDenied(code);
          return;
        }
        const data: unknown = response.status === 200 ? await response.json() : null;
        if (signal.aborted) return;
        setState(validClarification(data, subject) ? { kind: "ready", data } : { kind: "failed", reference: code, retry });
      } catch {
        if (!signal.aborted) setState({ kind: "failed", reference: code, retry });
      }
    }
    setState({ kind: "loading" });
    void load();
    return () => controller.abort();
  }, [open, fetcher, endpoint, subject, run, onDenied, reads]);
  return state;
}

export function correctionText(state: CaseState) {
  if (state.kind !== "ready") return state.kind === "loading" ? "載入中…" : "尚未取得";
  const rows = state.data.website_corrections;
  if (rows === null) return "尚未取得";
  if (rows.length === 0) return "沒有網站更正案";
  return <ul>{rows.map(row => <li key={row.id}>{row.id} · 要求 {timestamp(row.requested_at)} · 項目 {
    row.requested_fields.join("、") || "尚未取得"} · {row.last_reply_at ? `最後回覆 ${timestamp(row.last_reply_at)}` : "客戶尚未回覆"}{
    !row.related && " · 與本次評估無關"}</li>)}</ul>;
}

export function judgementText(state: CaseState) {
  if (state.kind !== "ready") return state.kind === "loading" ? "載入中…" : "尚未取得";
  const rows = state.data.judgements;
  return rows.length === 0 ? "尚無紀錄" : <ul>{rows.map((row, index) => <li key={index}>
    第 {row.evaluation_version} 次評估 · {judgementLabels[row.action]}{row.handling && ` · ${handlingLabels[row.handling]}`}
    {row.contract_id && ` · 契約 ${row.contract_id}`} · {timestamp(row.recorded_at)}<div>{row.reason}</div></li>)}</ul>;
}

export function timeText(state: CaseState, field: "profile_updated_at" | "profile_valid_until") {
  if (state.kind === "loading") return "載入中…";
  const value = state.kind === "ready" ? state.data[field] : null;
  return value ? timestamp(value) : "尚未取得";
}

export interface JudgementDraft { action: string; reason: string }

export function ClarificationCase({ state, version, readOnly, draft, onDraft, onSubmit }: {
  state: CaseState; version: number; readOnly: boolean; draft: JudgementDraft;
  onDraft: (draft: JudgementDraft) => void; onSubmit?: (judgement: Judgement) => void;
}) {
  if (state.kind === "changed") return <p role="alert">匹配資料已更新，請關閉後重新整理，再填寫判斷。</p>;
  if (state.kind === "loading") return <StatePanel kind="loading" title="載入更正案與專業判斷中" />;
  if (state.kind === "failed") {
    return <StatePanel kind="failed" title="暫時無法取得更正案與專業判斷" reference={state.reference} retry={state.retry} />;
  }
  const { data } = state;
  const changed = !readOnly && (data.version !== version || data.stale);
  const progress = data.progress && !readOnly && !changed ? progressLabels[data.progress] : null;
  const actions = (Object.keys(submitLabels) as (keyof typeof submitLabels)[]).filter(action => data.allowed_actions.includes(action));
  const chosen = actions.find(action => action === draft.action);
  return <>
    {changed && <p role="alert">匹配資料已更新，請關閉後重新整理，再填寫判斷。</p>}
    {progress && <p role="status"><strong>{progress[0]}</strong> · {progress[1]}</p>}
    {!readOnly && !changed && onSubmit && actions.length > 0 && <form onSubmit={event => {
      event.preventDefault();
      if (chosen && draft.reason.trim()) onSubmit({ action: chosen, reason: draft.reason.trim() });
    }}>
      <label>判斷結論<select required value={chosen ?? ""}
        onChange={event => onDraft({ ...draft, action: event.target.value })}>
        <option value="">請選擇</option>
        {actions.map(action => <option key={action} value={action}>{judgementLabels[action]}</option>)}
      </select></label>
      <label>理由與依據<textarea required maxLength={1000} value={draft.reason}
        onChange={event => onDraft({ ...draft, reason: event.target.value })} /></label>
      {chosen && <p>{consequences[chosen]}</p>}
      <button type="submit" disabled={!chosen || !draft.reason.trim()}>{chosen ? submitLabels[chosen] : "保存判斷"}</button>
    </form>}
  </>;
}
