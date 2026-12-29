import { useLayoutEffect } from "react";
import { StatePanel } from "../../shell/states";
import { useClarification, type CaseState, type Clarification } from "./ClarificationCase";
import { timestamp } from "./ClarificationDrawer";
import type { MatchingView } from "./MatchingScreen";

const levels: Record<string, string> = { low: "低", medium: "中", moderate: "中", high: "高", very_high: "很高" };
const level = (code: string) => (Object.hasOwn(levels, code) ? levels[code] : null) ?? code;
// No default. A missing answer must never read as a medium risk.
const answer = (code: string | null) => code === null ? "尚未回答" : level(code);
const months = (value: number | null) => value === null ? "尚未回答" : `${value} 個月`;
const list = (codes: string[]) => codes.map(level).join("、");
const missing = "該次評估未保存";
type Candidate = MatchingView["candidates"][number];

// Each rule with what the model asks for and what the customer said, so a slip can be told from a real mismatch.
function factsBehind(row: Candidate, { customer_profile: profile, requirements }: Clarification) {
  const model = requirements.find(item => item.portfolio_ref === row.portfolio_ref);
  if (!model) return null;
  const facts = [["風險", level(row.risk_level) || "尚未取得", profile
    ? `${answer(profile.risk_tolerance)}（核定 ${list(profile.allowed_risks) || "尚未取得"}）` : missing]];
  if (model.min_horizon_months !== null) {
    facts.push(["投資期限", `至少 ${model.min_horizon_months} 個月`, profile ? months(profile.horizon_months) : missing]);
  }
  if (model.liquidity_needs !== null) {
    facts.push(["流動需求", list(model.liquidity_needs) || "均不接受", profile ? answer(profile.liquidity_need) : missing]);
  }
  return facts;
}

export function RequirementFacts({ row, state }: { row: Candidate; state: CaseState }) {
  if (state.kind === "loading") return "載入中…";
  const facts = state.kind === "ready" ? factsBehind(row, state.data) : null;
  return facts ? facts.map(([name, requirement, said]) => <div key={name}>{name}：要求 {requirement}／客戶 {said}</div>) : "尚未取得";
}

export function CustomerProfileFacts({ state }: { state: CaseState }) {
  if (state.kind !== "ready") return <p>{state.kind === "loading" ? "載入中…" : "尚未取得"}</p>;
  const profile = state.data.customer_profile;
  if (!profile) return <p>該次評估未保存客戶答案，不能推定風險或期限。</p>;
  return <dl>
    <div><dt>客戶答案・風險承受</dt><dd>{answer(profile.risk_tolerance)}</dd></div>
    <div><dt>客戶答案・投資期限</dt><dd>{months(profile.horizon_months)}</dd></div>
    <div><dt>客戶答案・流動需求</dt><dd>{answer(profile.liquidity_need)}</dd></div>
    <div><dt>客戶答案・偏好風險</dt><dd>{answer(profile.preferred_risk)}。只用來排序已合資格的組合，不代表勝率或收益</dd></div>
    <div><dt>核定可承受風險</dt><dd>{list(profile.allowed_risks) || "尚未取得"}</dd></div>
    <div><dt>市場限制</dt><dd>{profile.restricted_markets.join("、")
      || (profile.allowed_risks.length > 0 ? "沒有已核定的市場限制" : "尚未取得")}。硬性限制不受偏好影響</dd></div>
    {profile.denied_services && <div><dt>不合適的服務</dt><dd>{profile.denied_services.join("、")}</dd></div>}
    <div><dt>答案核對時點</dt><dd>{profile.assessed_at ? timestamp(profile.assessed_at) : "尚未取得"}</dd></div>
  </dl>;
}

// S03.1. The evaluation on the page stays readable when this record cannot be read.
export function EvaluationFacts({ view, subject, historical, fetcher, endpoint, onDenied, onVerified }: {
  view: MatchingView; subject: string; historical: boolean; fetcher: typeof fetch; endpoint: string;
  onDenied: (reference: string) => void; onVerified?: (view: MatchingView | null) => void;
}) {
  const state = useClarification({ open: true, fetcher, endpoint, subject, onDenied,
    run: historical ? view.evaluation_version : null });
  const changed = state.kind === "ready" && (state.data.evaluation_version !== view.evaluation_version
    || (!historical && (state.data.version !== view.version || state.data.stale !== view.stale)));
  useLayoutEffect(() => {
    onVerified?.(state.kind === "ready" && !changed ? view : null);
  }, [onVerified, state, changed, view]);
  return <section aria-labelledby="evaluation-facts-title">
    <h4 id="evaluation-facts-title">該次評估使用的客戶答案與模型要求</h4>
    {state.kind === "failed" ? <StatePanel kind="failed" title="暫時無法取得客戶答案與模型要求"
      reference={state.reference} retry={state.retry} />
      : changed ? <p role="status">匹配資料已更新，請重新整理後再核對。</p> : <>
        <CustomerProfileFacts state={state} />
        {state.kind === "ready" && view.candidates.length > 0 && <ul>{view.candidates.map(row =>
          <li key={row.portfolio_ref}>{row.name}<RequirementFacts row={row} state={state} /></li>)}</ul>}
      </>}
  </section>;
}
