import { useSyncExternalStore } from "react";
import { type Finding, findingStates } from "./api";

// Share one midnight update across all visible plans and assignments.
const listeners = new Set<() => void>();
let midnight: ReturnType<typeof setTimeout>;

function scheduleMidnight() {
  const now = Date.now();
  const next = new Date(now).setUTCHours(24, 0, 0, 0);
  midnight = setTimeout(() => {
    scheduleMidnight();
    listeners.forEach(notify => notify());
  }, next - now);
}

function subscribe(notify: () => void) {
  listeners.add(notify);
  if (listeners.size === 1) scheduleMidnight();
  return () => {
    listeners.delete(notify);
    if (!listeners.size) clearTimeout(midnight);
  };
}

const utcToday = () => new Date().toISOString().slice(0, 10);

function DeadlineStatus({ due }: { due: string }) {
  const today = useSyncExternalStore(subscribe, utcToday, utcToday);
  return <strong>{due < today ? "已逾期" : due === today ? "今日到期" : "未到期"}</strong>;
}

function validDate(value: unknown): value is string {
  // Reject impossible dates that JavaScript would roll forward into another month.
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value) && !value.startsWith("0000")
    && new Date(value + "T00:00:00Z").toJSON()?.slice(0, 10) === value;
}

function reviewStatus({ state, submissions, reviews }: Finding) {
  // A return on an earlier submission stays in history after resubmission.
  const latest = submissions?.at(-1);
  const review = reviews?.at(-1);
  const latestDecision = latest?.sha256 && review?.submission_sha256 === latest.sha256 ? review.decision : undefined;
  switch (state) {
    case "open": return findingStates.open;
    case "submitted": return `${latest ? "已提交改善證據" : "提交紀錄未知"}，${findingStates.submitted}`;
    case "returned": return latestDecision === "return"
      ? `${findingStates.returned}，待責任人重新提交` : `${findingStates.returned}，對應複查紀錄未知`;
    case "closed": return latestDecision === "close"
      ? findingStates.closed : `${findingStates.closed}，對應複查紀錄未知`;
    default: return "缺失狀態未知";
  }
}

export function FindingDeadline({ finding }: { finding: Finding }) {
  const { due_on, state } = finding;
  const active = state === "open" || state === "submitted" || state === "returned";
  return <>
    原改善期限（UTC）{validDate(due_on) ? <>
      <time dateTime={due_on}>{due_on}</time>
      {active && <> · <DeadlineStatus due={due_on} /></>}
    </> : "未知"} · {reviewStatus(finding)}
  </>;
}
