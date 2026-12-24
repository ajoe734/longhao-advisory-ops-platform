import type { CustomerProfile, MatchingView } from "./MatchingScreen";
import { timestamp } from "./ClarificationDrawer";

const levels: Record<string, string> = { low: "低", medium: "中", moderate: "中", high: "高", very_high: "很高" };
const level = (code: string) => (Object.hasOwn(levels, code) ? levels[code] : null) ?? code;
// No default. A missing answer must never read as a medium risk.
const answer = (code: string | null) => code === null ? "尚未回答" : level(code);
const months = (value: number | null) => value === null ? "尚未回答" : `${value} 個月`;
const list = (codes: string[]) => codes.map(level).join("、");
const missing = "該次評估未保存";

type Candidate = MatchingView["candidates"][number];

export function requirementText({ min_horizon_months, liquidity_needs }: Candidate) {
  return <>期限 {min_horizon_months === null ? "未要求" : `至少 ${min_horizon_months} 個月`}
    <div>流動需求 {liquidity_needs === null ? "未要求" : list(liquidity_needs) || "均不接受"}</div></>;
}

// Each rule with what the model asks for and what the customer said, so a slip can be told from a real mismatch.
export function factsBehind(row: Candidate, profile: CustomerProfile | null): [string, string, string][] {
  const facts: [string, string, string][] = [["風險", level(row.risk_level) || "尚未取得", profile
    ? `${answer(profile.risk_tolerance)}（核定 ${list(profile.allowed_risks) || "尚未取得"}）` : missing]];
  if (row.min_horizon_months !== null) {
    facts.push(["投資期限", `至少 ${row.min_horizon_months} 個月`, profile ? months(profile.horizon_months) : missing]);
  }
  if (row.liquidity_needs !== null) {
    facts.push(["流動需求", list(row.liquidity_needs) || "均不接受", profile ? answer(profile.liquidity_need) : missing]);
  }
  return facts;
}

export function CustomerProfileFacts({ profile }: { profile: CustomerProfile | null }) {
  if (!profile) return <p>該次評估未保存客戶答案，不能推定風險或期限。</p>;
  return <dl>
    <div><dt>客戶答案・風險承受</dt><dd>{answer(profile.risk_tolerance)}</dd></div>
    <div><dt>客戶答案・投資期限</dt><dd>{months(profile.horizon_months)}</dd></div>
    <div><dt>客戶答案・流動需求</dt><dd>{answer(profile.liquidity_need)}</dd></div>
    <div><dt>客戶答案・偏好風險</dt><dd>{answer(profile.preferred_risk)}。只用來排序已合資格的組合，不代表勝率或收益</dd></div>
    <div><dt>核定可承受風險</dt><dd>{list(profile.allowed_risks) || "尚未取得"}</dd></div>
    <div><dt>市場及產品限制</dt><dd>{profile.restricted_markets.join("、")
      || (profile.allowed_risks.length > 0 ? "沒有已核定的市場限制" : "尚未取得")}。硬性限制不受偏好影響</dd></div>
    {profile.denied_services && <div><dt>不合適的服務</dt><dd>{profile.denied_services.join("、")}</dd></div>}
    <div><dt>答案核對時點</dt><dd>{profile.assessed_at ? timestamp(profile.assessed_at) : "尚未取得"}</dd></div>
  </dl>;
}
