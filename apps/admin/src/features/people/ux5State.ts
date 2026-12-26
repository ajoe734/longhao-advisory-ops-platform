import type { DevIdentity } from "../../shell/runtime";
import { CHANGE_LABELS, ROLE_LABELS, formatTime, scoped, type Change, type StaffView, type Work } from "./api";

export type PeopleScreenMode = "overview" | "S19.1" | "S19.2" | "S19.3" | "S21.1";

export const PEOPLE_SCREEN_MODES: readonly { id: PeopleScreenMode; label: string; shortLabel: string; purpose: string }[] = [
  { id: "overview", label: "全部總覽", shortLabel: "全部總覽", purpose: "檢視人員資格、職權沿革與研究待辦。" },
  { id: "S19.1", label: "S19.1 人員資格與職務有效性", shortLabel: "S19.1 資格與職務", purpose: "確認可執行哪些職務，以及何時必須停用專業操作。" },
  { id: "S19.2", label: "S19.2 訓練指派、完成證明與缺口", shortLabel: "S19.2 訓練與缺口", purpose: "把必要課程連到任職及可執行能力，不只統計上課時數。" },
  { id: "S19.3", label: "S19.3 利益衝突與個人交易受限審查", shortLabel: "S19.3 衝突與交易", purpose: "發現研究、服務及個人利益交集，做揭露、限制或迴避並連動工作。" },
  { id: "S21.1", label: "S21.1 存取申請、權限定期複核與離職", shortLabel: "S21.1 存取與離職", purpose: "讓實際資料權限隨任職、職務、資格、目的與期間生效，撤權不等交接。" },
];

const VALID_MODES = new Set<PeopleScreenMode>(["overview", "S19.1", "S19.2", "S19.3", "S21.1"]);
const REQUIRED_SIGNING_COURSES = ["analyst_report"] as const;

export function parseScreenMode(hash: string): PeopleScreenMode {
  const idx = hash.indexOf("?");
  if (idx < 0) return "overview";
  const raw = new URLSearchParams(hash.slice(idx + 1)).get("mode");
  return raw && VALID_MODES.has(raw as PeopleScreenMode) ? (raw as PeopleScreenMode) : "overview";
}

export function effectiveTimeMs(change: Change): number {
  const eff = Date.parse(change.effective_at);
  const dec = Date.parse(change.decided_at ?? change.proposed_at);
  return Math.max(eff, dec);
}

export type DisclosureResolution = {
  resolved: boolean;
  original?: Change;
  reason?: string;
};

/**
 * Mirrors backend PeopleService._disclosure_resolved semantics.
 * Note: PeopleChange wire schema does not expose proposed_revision/decided_revision,
 * so returned-disclosure corrections use array order (proposal order) plus timestamp >= decided_at.
 * Backend remains the authoritative gate.
 */
export function isDisclosureResolved(history: Change[], disclosureId: string): DisclosureResolution {
  const origIdx = history.findIndex(
    (row) => row.id === disclosureId && (row.kind === "trade_declaration" || row.kind === "conflict_disclosure"),
  );
  if (origIdx < 0) {
    return { resolved: false, reason: "找不到同一人的原始申報。" };
  }
  const original = history[origIdx];
  if (!original) {
    return { resolved: false, reason: "找不到同一人的原始申報。" };
  }
  if (original.state === "approved") {
    return original.decided_at
      ? { resolved: true, original }
      : { resolved: false, original, reason: "原申報尚未完成核定。" };
  }
  if (original.state === "requested") {
    return { resolved: false, original, reason: "原申報尚未核定，不得核准解除利益衝突限制。" };
  }
  if (original.state !== "returned" || !original.decided_at) {
    return { resolved: false, original, reason: "原申報尚未核定，不得核准解除利益衝突限制。" };
  }
  const decidedMs = Date.parse(original.decided_at);
  const hasCorrection = history.some((candidate, idx) => {
    if (idx <= origIdx || candidate.kind !== original.kind || candidate.state !== "approved" || !candidate.decided_at) {
      return false;
    }
    if (original.kind === "trade_declaration" && candidate.details.period !== original.details.period) {
      return false;
    }
    return Number.isNaN(decidedMs) || Date.parse(candidate.proposed_at) >= decidedMs;
  });
  return hasCorrection
    ? { resolved: true, original }
    : { resolved: false, original, reason: "原申報已退回且尚未完成後續補正核定，不得核准解除利益衝突限制。" };
}

export function activeConflicts(history: Change[], nowMs: number): Change[] {
  const cleared = new Set<string>();
  for (const change of history) {
    if (change.kind !== "clear_conflict" || change.state !== "approved" || effectiveTimeMs(change) > nowMs) continue;
    const disclosureId = String(change.details.disclosure_id ?? "");
    if (disclosureId && isDisclosureResolved(history, disclosureId).resolved) {
      cleared.add(disclosureId);
    }
  }
  return history.filter((change) => {
    if (change.kind !== "trade_declaration" && change.kind !== "conflict_disclosure") return false;
    if (cleared.has(change.id)) return false;
    if (Date.parse(change.effective_at) > nowMs) return false;
    const instruments = change.details.instruments;
    return Array.isArray(instruments) && instruments.length > 0;
  });
}

export function activeConflictCount(view: StaffView, nowMs: number): number {
  return typeof view.active_conflict_count === "number"
    ? view.active_conflict_count
    : activeConflicts(view.history, nowMs).length;
}

export function canViewPersonalTrades(view: StaffView, identity: DevIdentity): boolean {
  return identity.actor_id === view.staff.staff_id
    || identity.roles.includes("compliance_reviewer")
    || identity.roles.includes("compliance_supervisor");
}

function roleLabelList(roles: string[]): string {
  if (!roles.length) return "—";
  return roles.map((role) => ROLE_LABELS[role as keyof typeof ROLE_LABELS] ?? role).join("、");
}

type OrderPoint = { effMs: number; decidedMs: number; idx: number };

function orderPoint(row: Change, idx: number): OrderPoint {
  return {
    effMs: effectiveTimeMs(row),
    decidedMs: Date.parse(row.decided_at ?? row.proposed_at),
    idx,
  };
}

function compareOrder(a: OrderPoint, b: OrderPoint): number {
  if (a.effMs !== b.effMs) return a.effMs - b.effMs;
  if (a.decidedMs !== b.decidedMs) return a.decidedMs - b.decidedMs;
  return a.idx - b.idx;
}

function isAfterBoundary(row: Change, idx: number, boundary: OrderPoint | null): boolean {
  if (!boundary) return true;
  return compareOrder(orderPoint(row, idx), boundary) > 0;
}

type ReplayEntry = { change: Change; validUntilMs: number };

type EmploymentReplay = {
  employment: "active" | "departed" | "unknown";
  lastEmploymentBoundary: OrderPoint | null;
  lastAccessBoundary: OrderPoint | null;
  credentials: Map<string, ReplayEntry>;
  training: Map<string, ReplayEntry>;
  liveAccess: Map<string, Change>;
  reviewedUntilMs: number | null;
  reviewedUntilIso: string | null;
};

/**
 * Mirrors backend PeopleService._role_state employment/transfer boundary replay:
 * - approved hire/departure resets credentials, training, grants, delegations, and review_due_at
 * - approved transfer (while active) resets grants, delegations, and review_due_at, preserving credentials and training
 * - approved revoke removes grants and delegations for the target role
 */
function replayEmploymentState(view: StaffView, nowMs: number): EmploymentReplay {
  let employment: "active" | "departed" | "unknown" = view.staff.employment === "unknown" ? "unknown" : "active";
  let lastEmploymentBoundary: OrderPoint | null = null;
  let lastAccessBoundary: OrderPoint | null = null;
  const credentials = new Map<string, ReplayEntry>();
  const training = new Map<string, ReplayEntry>();
  const liveAccess = new Map<string, Change>();
  let reviewedUntilMs: number | null = null;
  let reviewedUntilIso: string | null = null;

  const effectiveApproved = view.history
    .map((change, idx) => ({ change, idx, point: orderPoint(change, idx) }))
    .filter(({ change, point }) => change.state === "approved" && point.effMs <= nowMs)
    .sort((a, b) => compareOrder(a.point, b.point));

  for (const { change, point } of effectiveApproved) {
    const details = change.details;
    if (change.kind === "hire" || change.kind === "transfer" || change.kind === "departure") {
      if (change.kind === "transfer" && employment !== "active") continue;
      employment = change.kind === "departure" ? "departed" : "active";
      lastAccessBoundary = point;
      liveAccess.clear();
      reviewedUntilMs = null;
      reviewedUntilIso = null;
      if (change.kind !== "transfer") {
        lastEmploymentBoundary = point;
        credentials.clear();
        training.clear();
      }
    } else if (change.kind === "qualification") {
      const credId = String(details.credential_id ?? "");
      const validUntilMs = Date.parse(String(details.valid_until ?? ""));
      if (credId && !Number.isNaN(validUntilMs)) {
        credentials.set(credId, { change, validUntilMs });
      }
    } else if (change.kind === "training") {
      const course = String(details.course_code ?? "");
      const validUntilMs = Date.parse(String(details.valid_until ?? ""));
      if (course && !Number.isNaN(validUntilMs)) {
        training.set(course, { change, validUntilMs });
      }
    } else if (change.kind === "grant" || change.kind === "delegate") {
      liveAccess.set(change.id, change);
    } else if (change.kind === "revoke") {
      const role = String(details.role ?? "");
      const targetResource = typeof details.resource_id === "string" && details.resource_id
        ? details.resource_id
        : null;
      for (const [id, item] of liveAccess) {
        if (String(item.details.role ?? "") === role
          && (targetResource === null || item.details.resource_id === targetResource)) {
          liveAccess.delete(id);
        }
      }
    } else if (change.kind === "review") {
      const dueIso = details.review_due_at ? String(details.review_due_at) : null;
      const dueMs = dueIso ? Date.parse(dueIso) : Number.NaN;
      reviewedUntilMs = Number.isNaN(dueMs) ? null : dueMs;
      reviewedUntilIso = Number.isNaN(dueMs) ? null : dueIso;
    }
  }

  return {
    employment,
    lastEmploymentBoundary,
    lastAccessBoundary,
    credentials,
    training,
    liveAccess,
    reviewedUntilMs,
    reviewedUntilIso,
  };
}

export function hasReturnedQualification(view: StaffView, nowMs = Date.now()): boolean {
  const replay = replayEmploymentState(view, nowMs);
  return view.history.some(
    (row, idx) => row.kind === "qualification"
      && row.state === "returned"
      && isAfterBoundary(row, idx, replay.lastEmploymentBoundary),
  );
}

export type FieldRow = { label: string; value: string; note: string };

export type ScreenDerivation = {
  screen: Exclude<PeopleScreenMode, "overview">;
  state: string;
  secondaryState?: string;
  summary: string;
  recovery: string;
  restricted?: boolean;
  fields: FieldRow[];
};

export function deriveS191State(view: StaffView, nowMs = Date.now()): ScreenDerivation {
  const replay = replayEmploymentState(view, nowMs);
  const valid = [...replay.credentials.values()].filter((e) => e.validUntilMs > nowMs).map((e) => e.change);
  const expired = [...replay.credentials.values()].filter((e) => e.validUntilMs <= nowMs).map((e) => e.change);
  const future = view.history.filter((row) => row.kind === "qualification" && row.state === "approved"
    && effectiveTimeMs(row) > nowMs && Date.parse(String(row.details.valid_until ?? "")) > nowMs);
  const pending = view.history.filter((row, idx) =>
    ["qualification", "hire", "transfer"].includes(row.kind)
    && row.state === "requested"
    && isAfterBoundary(row, idx, replay.lastEmploymentBoundary));
  const returned = view.history.filter((row, idx) =>
    row.kind === "qualification"
    && row.state === "returned"
    && isAfterBoundary(row, idx, replay.lastEmploymentBoundary));
  const delegations = view.history.filter((row) => row.kind === "delegate" && row.state === "approved"
    && (view.effective_access ?? []).includes(row.id));
  const conflictCount = activeConflictCount(view, nowMs);

  let state: string;
  let summary: string;
  let recovery: string;
  if (view.staff.employment === "departed") {
    state = "資格過期";
    summary = "人員已離職，受影響專業操作已按時停用。";
    recovery = "保留原簽署歷史，不再恢復原帳號或資格。";
  } else if (valid.length === 0 && expired.length > 0) {
    state = "資格過期";
    summary = "受影響簽署等專業操作按時停用。";
    recovery = "補足核驗後重新授權，原簽署歷史保留。";
  } else if (valid.length === 0 && (future.length > 0 || pending.length > 0 || returned.length > 0
    || view.staff.qualification_required || view.staff.employment === "unknown")) {
    state = "待核驗／未生效";
    summary = "專業操作不啟用。";
    recovery = "補證或等權責核驗人核驗；不靠主管口頭跳過。";
  } else {
    state = "有效";
    summary = "顯示可執行職務及有效期。";
    recovery = "按權限與範圍接案。";
  }

  const latestValid = valid[valid.length - 1];
  const latestRef = latestValid ?? future[future.length - 1] ?? expired[expired.length - 1];
  const allowedOps = state === "有效" && view.staff.roles.length
    ? roleLabelList(view.staff.roles)
    : "受資格限制的專業操作目前停用";
  const pendingCheckText = pending.length
    ? `有 ${pending.length} 筆待核驗異動（上傳不等於核驗）`
    : returned.length
      ? `有 ${returned.length} 筆退回待補正（需重新送核）`
      : "無待補證據";

  return {
    screen: "S19.1",
    state,
    summary,
    recovery,
    fields: [
      { label: "人員／任職起訖", value: `${view.staff.name}（${view.staff.staff_id}）・${view.staff.employment === "active" ? "在職" : view.staff.employment === "departed" ? "離職" : "未核定任職"}`, note: "核定人事事件；真實身分唯一" },
      { label: "職務／代理期間", value: delegations.length ? `${roleLabelList(view.staff.roles)}・有效代理 ${delegations.length} 筆` : roleLabelList(view.staff.roles), note: "代理需明確範圍及期限" },
      { label: "資格／登錄狀態", value: `${state}${valid.length ? `（有效憑證 ${valid.length} 筆）` : ""}`, note: "證明與核實來源；未生效或過期不得顯示有效" },
      { label: "資格生效／到期", value: latestRef ? `${formatTime(latestRef.effective_at)} → ${formatTime(String(latestRef.details.valid_until ?? ""))}` : "尚未登錄有效期限", note: "依核定證明與當下時點判斷" },
      { label: "允許專業操作", value: allowedOps, note: "研究簽署與行政編輯分開" },
      { label: "待補證據／核驗人", value: pendingCheckText, note: "人資維護與獨立核驗；上傳不等於核驗" },
      // Restricted necessary summary only — never leak personal trade symbols or periods here.
      { label: "利益衝突狀態", value: conflictCount ? `有 ${conflictCount} 筆未解除限制（具體案情分權，影響工作時須迴避）` : "目前無未解除限制", note: "受限必要摘要，不含個人交易細節" },
    ],
  };
}

export function deriveS192State(view: StaffView, nowMs = Date.now()): ScreenDerivation {
  const replay = replayEmploymentState(view, nowMs);
  const valid = [...replay.training.values()].filter((e) => e.validUntilMs > nowMs).map((e) => e.change);
  const expired = [...replay.training.values()].filter((e) => e.validUntilMs <= nowMs).map((e) => e.change);
  const currentTrainings = view.history.filter((row, idx) =>
    row.kind === "training" && isAfterBoundary(row, idx, replay.lastEmploymentBoundary));
  const requested = currentTrainings.filter((row) => row.state === "requested");
  const returned = currentTrainings.filter((row) => row.state === "returned");
  const future = currentTrainings.filter((row) => row.state === "approved"
    && effectiveTimeMs(row) > nowMs && Date.parse(String(row.details.valid_until ?? "")) > nowMs);

  const expiredGap = expired.length > 0;
  const returnedGap = returned.some((row) => {
    const course = String(row.details.course_code ?? "");
    const retIdx = view.history.indexOf(row);
    const currentEntry = replay.training.get(course);
    return !currentEntry || currentEntry.validUntilMs <= nowMs || view.history.indexOf(currentEntry.change) <= retIdx;
  });
  const missingRequiredTraining = view.staff.qualification_required && !REQUIRED_SIGNING_COURSES.every((course) => {
    const entry = replay.training.get(course);
    return entry !== undefined && entry.validUntilMs > nowMs;
  });

  let state: string;
  let summary: string;
  let recovery: string;
  if (expiredGap) {
    state = "到期未完成";
    summary = "依政策觸發受影響權限與職務限制。";
    recovery = "補足後重新判定；不得把單純已讀當訓練完成，且不自動解除其他資格或衝突限制。";
  } else if (returnedGap) {
    state = "證明不足";
    summary = "退回補證，原提交與退回理由均保留。";
    recovery = "補齊核實來源後重送核實，不重複造課或覆寫原提交。";
  } else if (missingRequiredTraining || (valid.length === 0 && (view.staff.qualification_required || requested.length > 0 || future.length > 0))) {
    state = "待完成";
    summary = "顯示原因、期限與最小必要缺口。";
    recovery = "只產生必要待辦；正式訓練矩陣與時數期限依核定版本（TBD）。";
  } else if (valid.length > 0) {
    state = "已完成（有效）";
    summary = `有效訓練 ${valid.length} 筆，可追溯原核實紀錄。`;
    recovery = "到期前安排覆訓；補足訓練不自動解除其他限制。";
  } else {
    state = "待完成";
    summary = "目前無已核實訓練紀錄。";
    recovery = "正式訓練矩陣、時數與排課規則待公司核定（TBD）。";
  }

  const latest = currentTrainings[currentTrainings.length - 1];
  const courseList = [...new Set(currentTrainings.map((row) => String(row.details.course_code ?? "—")))].join("、") || "依角色矩陣（TBD）";
  return {
    screen: "S19.2",
    state,
    summary,
    recovery,
    fields: [
      { label: "課程／適用角色", value: `${courseList}・角色：${roleLabelList(view.staff.roles)}`, note: "正式訓練矩陣待公司核定（TBD）" },
      { label: "規範／制度版本", value: `${view.policy.version}（${view.policy.status}）`, note: "具體時數與期限依適用核定版本，UX 不亂設數字" },
      { label: "被指派人員", value: `${view.staff.name}・${view.staff.employment === "departed" ? "離職（不列在職逾期，歷史保留）" : "在職"}`, note: "依職務及任職事件" },
      { label: "排課／完成時間", value: latest ? `${formatTime(latest.effective_at)}・到期 ${formatTime(String(latest.details.valid_until ?? ""))}` : "尚未提交完成證明", note: "不回填虛假完成日" },
      { label: "出席／測驗／證明", value: latest ? `證據 ${latest.evidence_id}（${latest.state === "approved" ? "已核實" : latest.state === "returned" ? "退回補證" : "待核實"}）` : "無完成證明", note: "僅保存必要證據；時數欄位標準 TBD" },
      { label: "缺口與影響", value: state === "已完成（有效）" ? "目前無訓練缺口" : `狀態：${state}（補足後僅結清訓練缺口，不解除其他資格或衝突限制）`, note: "對應 S19.1 職務與代理安排" },
      { label: "核實人／異議", value: latest?.checker_id ? `核實人 ${latest.checker_id}・${latest.decision_reason ?? "—"}` : "待人資／主管獨立核實", note: "退回與補證保留原案版本" },
    ],
  };
}

export function deriveS193State(view: StaffView, identity: DevIdentity, nowMs = Date.now()): ScreenDerivation {
  const conflicts = activeConflicts(view.history, nowMs);
  const conflictCount = activeConflictCount(view, nowMs);
  if (!canViewPersonalTrades(view, identity)) {
    return {
      screen: "S19.3",
      state: "無權限",
      summary: "不回傳個人交易細節。",
      recovery: "一般主管僅見必要職務限制；請洽本人或法遵權責人員處理。",
      restricted: true,
      fields: [
        { label: "必要職務限制摘要", value: conflictCount ? `此人員目前有 ${conflictCount} 筆受限標的限制（明細已遮罩）` : "目前無未解除限制", note: "僅呈現職務影響，不揭露交易明細" },
        { label: "替代承辦／恢復條件", value: "受影響研究須由主管改派合格且無衝突人員", note: "涉及利害衝突者不得自行解除限制" },
      ],
    };
  }

  const disclosures = view.history.filter((row) => row.kind === "trade_declaration" || row.kind === "conflict_disclosure");
  const returnedUnresolved = disclosures.filter((row) => row.state === "returned" && !isDisclosureResolved(view.history, row.id).resolved);
  const pendingDisclosures = disclosures.filter((row) => row.state === "requested");
  const pendingClearances = view.history.filter((row) => row.kind === "clear_conflict" && row.state === "requested");

  let state: string;
  let summary: string;
  let recovery: string;
  if (returnedUnresolved.length > 0) {
    state = "資料矛盾／逾期";
    summary = "原申報已退回待補正，原限制仍維持生效。";
    recovery = "退回補正仍保留原提交與逾期事實；完成補正核定後才可核准解除。";
  } else if (conflicts.length > 0) {
    state = "需迴避";
    summary = `有 ${conflicts.length} 筆未解除的標的限制，相關簽署操作不可用。`;
    recovery = "改派合格且無衝突人員接手；原申報完成核定與異人解除後才可恢復。";
  } else if (pendingDisclosures.length > 0 || pendingClearances.length > 0) {
    state = "待審";
    summary = "顯示待核事實，必要限制依制度執行。";
    recovery = "核決前原申報未核定不得解除利益衝突限制。";
  } else {
    state = "無未決衝突";
    summary = "目前無待審或需迴避的申報。";
    recovery = "依核定週期（TBD）持續申報或遇新事實另行複核。";
  }

  const latest = disclosures[disclosures.length - 1];
  const instruments = latest && Array.isArray(latest.details.instruments) ? latest.details.instruments.join("、") || "無交易" : "—";
  return {
    screen: "S19.3",
    state,
    summary,
    recovery,
    fields: [
      { label: "申報人／適用期間", value: `${view.staff.name}・期間：${latest?.details.period ? String(latest.details.period) : "即時揭露／TBD"}`, note: "申報期限與適用範圍待公司核定（TBD）" },
      { label: "標的／交易日期／方向", value: instruments, note: "交易明細限本人與法遵查閱" },
      { label: "數量／關係／利益類型", value: latest ? CHANGE_LABELS[latest.kind] : "尚無申報", note: "細項欄位待核定政策擴充（TBD）" },
      { label: "相關研究／客戶案件", value: "依研究簽署待辦檢視（比對時點規則 TBD）", note: "同標的即限制簽署" },
      { label: "規則命中／理由", value: latest?.reason ?? "—", note: "命中為待判斷，不自動等同違規" },
      { label: "揭露／限制／迴避處置", value: `${state}・待審解除 ${pendingClearances.length} 筆`, note: "核定處置種類（揭露／限制／迴避／調查）待核定（TBD）" },
      { label: "替代承辦／恢復條件", value: conflicts.length ? "須原申報核定／補正核定且異人核准解除，或改派合格替代人" : "可依核定權限續行", note: "新證據另作複核，不修改舊決定" },
    ],
  };
}

export function deriveS211State(view: StaffView, nowMs = Date.now(), workItems?: Work[]): ScreenDerivation {
  const replay = replayEmploymentState(view, nowMs);
  const accessChanges = view.history.filter((row) => scoped(row.kind));
  const currentAccessChanges = view.history.filter((row, idx) =>
    scoped(row.kind) && isAfterBoundary(row, idx, replay.lastAccessBoundary));
  const requestedAccess = accessChanges.filter((row) => row.state === "requested");
  const approvedAccess = accessChanges.filter((row) => row.state === "approved");
  const effectiveIds = new Set(view.effective_access ?? []);
  const activeAccess = approvedAccess.filter((row) => effectiveIds.has(row.id));
  const approvedNotEffective = approvedAccess.filter((row) => {
    if (effectiveIds.has(row.id)) return false;
    const validUntilMs = Date.parse(String(row.details.valid_until ?? ""));
    if (Number.isNaN(validUntilMs) || validUntilMs <= nowMs) return false;
    if (row.policy_version !== view.policy.version) return false;
    if (effectiveTimeMs(row) > nowMs) return true;
    return replay.liveAccess.has(row.id);
  });
  const endedAccessCount = approvedAccess.length - activeAccess.length - approvedNotEffective.length;

  const effectiveReviewDueIso = replay.lastAccessBoundary !== null
    ? replay.reviewedUntilIso
    : (replay.reviewedUntilIso ?? view.staff.review_due_at);
  const effectiveReviewDueMs = effectiveReviewDueIso ? Date.parse(effectiveReviewDueIso) : null;
  const reviewExpired = effectiveReviewDueMs !== null && !Number.isNaN(effectiveReviewDueMs) && effectiveReviewDueMs <= nowMs;
  const reviewMissing = view.staff.qualification_required && (effectiveReviewDueMs === null || Number.isNaN(effectiveReviewDueMs));
  const stalePolicyPending = requestedAccess.some((row) => row.policy_version !== view.policy.version);
  const hasValidQual = [...replay.credentials.values()].some((entry) => entry.validUntilMs > nowMs);
  const hasValidRequiredTraining = REQUIRED_SIGNING_COURSES.every((course) => {
    const entry = replay.training.get(course);
    return entry !== undefined && entry.validUntilMs > nowMs;
  });
  const qualGap = view.staff.qualification_required && !hasValidQual;
  const trainingGap = view.staff.qualification_required && !hasValidRequiredTraining;
  const blockReasons = [
    reviewExpired ? "定期複核期限已到" : "",
    reviewMissing ? "尚未完成職權定期複核" : "",
    qualGap ? "簽署資格未生效或已過期" : "",
    trainingGap ? "未完成有效必要訓練" : "",
    stalePolicyPending ? "待核申請使用舊版授權政策" : "",
  ].filter(Boolean);

  const openWork = (workItems ?? []).filter((w) =>
    w.assignee_id === view.staff.staff_id && (w.state === "ready_to_sign" || w.state === "signature_pending"));

  let state: string;
  let secondaryState: string | undefined;
  let summary: string;
  let recovery: string;
  if (view.staff.employment === "departed") {
    state = "離職已生效／交接未完";
    secondaryState = "外部撤權未知";
    summary = "原人不可登入或操作，撤權不等交接完成；未驗證外部系統逐項列出。";
    recovery = "由主管接管未完工作，不恢復原帳號；外部 IdP 撤權狀態為 NOT_CONNECTED，不得標示全部完成。";
  } else if (blockReasons.length > 0) {
    state = "職責衝突／資格不足";
    summary = `${blockReasons.join("、")}。`;
    recovery = "退回縮範圍、重新核對政策或補齊資格、訓練與定期複核後再授權；職責互斥表待公司核定（TBD）。";
  } else if (requestedAccess.length > 0 || approvedNotEffective.length > 0) {
    state = "待核／待生效";
    summary = "申請、核准與實際生效三狀態分開顯示，未生效前不假稱已開通。";
    recovery = "由非本人權責核決人核定，並確認實際權限回執一致。";
  } else {
    state = "權限有效";
    summary = `目前生效限時授權／代理 ${activeAccess.length} 筆。`;
    recovery = "定期複核到期或臨時權限到期時自動停止。";
  }

  const latestAccess = currentAccessChanges[currentAccessChanges.length - 1];
  const scopeText = latestAccess
    ? `${ROLE_LABELS[String(latestAccess.details.role) as keyof typeof ROLE_LABELS] ?? latestAccess.details.role}・${latestAccess.details.purpose ?? "—"}・${latestAccess.details.classification ?? "—"}`
    : "尚無限時授權異動";
  return {
    screen: "S21.1",
    state,
    secondaryState,
    summary,
    recovery,
    fields: [
      { label: "人員／任職事件", value: `${view.staff.name}・${view.staff.employment === "active" ? "在職" : view.staff.employment === "departed" ? "離職已生效" : "未核定任職"}`, note: "離職生效時間獨立於交接完成" },
      { label: "角色／資源／操作", value: roleLabelList(view.staff.roles), note: "依已核定 RBAC／政策範圍（職責互斥表 TBD）" },
      { label: "目的／資料範圍", value: scopeText, note: "敏感調閱與跨範圍授權須具體目的" },
      { label: "生效／失效／代理期間", value: `複核期限：${formatTime(effectiveReviewDueIso)}`, note: "臨時權限與代理具到期自動停止" },
      { label: "資格／職責衝突檢查", value: blockReasons.length > 0 ? blockReasons.join("、") : "目前無阻擋（互斥規則 TBD）", note: "製單與覆核分離" },
      { label: "核准人／權限擁有人", value: latestAccess?.checker_id ? `核決人 ${latestAccess.checker_id}` : "須由非本人獨立核定", note: "本人不能核自己的權限" },
      { label: "實際授權／撤權回執", value: `待核 ${requestedAccess.length} 筆／已核准未生效 ${approvedNotEffective.length} 筆／目前生效 ${activeAccess.length} 筆${endedAccessCount > 0 ? `／已到期或失效 ${endedAccessCount} 筆` : ""}${view.staff.employment === "departed" ? "・外部撤權：外部撤權未知（NOT_CONNECTED）" : ""}`, note: "申請、核准與實際三狀態分開" },
      { label: "未交接工作／責任人", value: workItems ? `研究簽署未完待辦 ${openWork.length} 筆` : "請參閱下方研究簽署待辦（非研究類交接由原模組追蹤）", note: "不作延遲撤權條件" },
    ],
  };
}
