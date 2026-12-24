import { useSyncExternalStore } from "react";
import { type Finding, type FindingExtensions, findingStates } from "./api";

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

export function FindingDeadline({ finding, extension }: { finding: Finding; extension?: FindingExtensions }) {
  const { due_on, state } = finding;
  const active = state === "open" || state === "submitted" || state === "returned";
  const hasExtension = Boolean(extension && extension.finding_id === finding.id && extension.due_on === due_on
    && validDate(extension.effective_due_on));
  const showExtension = hasExtension && extension && (extension.effective_due_on !== due_on || extension.extensions.length > 0);
  const extendedDate = showExtension && extension.effective_due_on !== due_on;
  return <>
    原改善期限（UTC）{validDate(due_on) ? <>
      <time dateTime={due_on}>{due_on}</time>
      {active && <> · {showExtension && extension.original_overdue ? <strong>已逾期</strong> : <DeadlineStatus due={due_on} />}</>}
      {state === "closed" && showExtension && extension.original_overdue && <> · <strong>原期限已逾期</strong></>}
    </> : "未知"}
    {showExtension && (extendedDate ? <>
      {" · "}展延後有效期限（UTC）<time dateTime={extension.effective_due_on}>{extension.effective_due_on}</time>
      {active && <> · {extension.effective_overdue ? <strong>已逾期</strong> : <DeadlineStatus due={extension.effective_due_on} />}</>}
      {state === "closed" && extension.effective_overdue && <> · <strong>有效期限已逾期</strong></>}
    </> : <>
      {" · "}目前有效期限（UTC）<time dateTime={extension.effective_due_on}>{extension.effective_due_on}</time>（沿用原期限）
    </>)}
    {" · "}{reviewStatus(finding)}
  </>;
}
