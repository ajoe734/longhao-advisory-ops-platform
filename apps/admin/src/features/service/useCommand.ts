import { useRef, useState } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { M13ApiError } from "../service_cases/api";
import { problemText } from "../service_cases/labels";
import type { ServiceWorkspaceApi } from "./api";

type Request = Readonly<{ label: string; path: string; body: object; etag?: string; key: string; sent: string }>;
export type CommandState =
  | { phase: "idle" }
  | { phase: "sending"; request: Request }
  | { phase: "unknown"; request: Request }
  | { phase: "refused"; message: string }
  | { phase: "done"; message: string };

const REFUSED: Record<string, string> = {
  annual_slot_unavailable: "這個時段已不可用，請改選其他時段。",
  annual_appointment_conflict: "已有相同約定，請核對目前排程。",
  annual_review_ended: "這項義務已結束，請重讀日程。",
  annual_invitation_required: "目前沒有有效邀約，無法記錄未回覆。",
  customer_no_response_unsupported: "需要已送達的回執，且已過核定觀察期仍無回覆。",
  case_assignee_not_eligible: "承辦顧問資格不符或已到期，請主管改派。",
  dependency_unavailable: "來源暫時無法連線，尚未記錄。",
  activity_participant_not_entitled: "名單中有人當日沒有有效契約服務，請補正名單。",
  activity_participant_unknown: "這位會員不在活動名單。",
  activity_attendance_unconfirmed: "請核對會員活動，確認出席後再建立聯絡案。",
  activity_not_started: "活動尚未開始，不能登錄出席或缺席。",
  activity_already_attended: "已有會員出席，不能取消活動。",
  activity_cancelled: "活動已取消。",
  publication_not_usable: "研究已撤回、更正、過期或未發布給名單上的會員。",
  service_contact_consent_required: "缺少這位會員目前有效的聯絡同意。",
  contract_reference_mismatch: "這份契約不屬於本案客戶，或本案已連結其他契約。",
  payment_reference_mismatch: "這筆付款不屬於本案客戶，或本案已連結其他付款。",
  original_case_ended: "原案已結案，請先重開原案再合併。",
  original_case_mismatch: "原案與本案必須是同一位客戶的同一問題，請核對原案。",
  maker_checker_violation: "請由草擬人以外的合資格人員獨立覆核。",
  approval_expired: "核准已過期，請重新送審。",
  approval_mismatch: "核准內容與回覆或研究依據不符，請核對版本並重新送審。",
  channel_binding_not_verified: "聯絡通路尚未驗證，請核對客戶與通路綁定。",
  new_investment_judgment_blocked: "回覆包含新的投資判斷，請先提出研究需求。",
  research_already_requested: "本案已提出研究需求，請查閱原需求進度。",
  work_time_already_recorded: "這筆工時已登錄，請查閱原紀錄並視需要校正。",
  refund_outcome_pending: "退款結果尚未確認，請待財會核實後再結案。",
  evidence_not_found: "找不到這份證據，請核對證據 ID。",
};

export function refusal(error: M13ApiError) {
  if (error.problem.status === 412) return "資料已由他人更新，請重讀後核對再送出。";
  return REFUSED[error.problem.code] ?? problemText(error.problem, "作業遭拒，請核對資料與權限。");
}

/** One command at a time. An unanswered request can only be repeated unchanged, never replaced by a new one. */
export function useCommand(api: ServiceWorkspaceApi, onDone: () => void) {
  const [state, setState] = useState<CommandState>({ phase: "idle" });
  const outstanding = useRef<Request | null>(null);

  async function execute(request: Request, retrying = false) {
    outstanding.current = request;
    setState({ phase: "sending", request });
    try {
      await api.post(request.path, request.body, request.key, request.etag);
      outstanding.current = null;
      setState({ phase: "done", message: `${request.label}已記錄。` });
      onDone();
    } catch (failure) {
      const status = failure instanceof M13ApiError ? failure.problem.status : 0;
      const refused = status >= 400 && status < 500 && status !== 408;
      // Losing access while checking says nothing about whether the original was recorded.
      const unsettled = retrying && [401, 403, 404, 429].includes(status);
      if (failure instanceof M13ApiError && !unsettled && (refused || failure.problem.code === "dependency_unavailable")) {
        outstanding.current = null;
        setState({ phase: "refused", message: refusal(failure) });
      } else setState({ phase: "unknown", request });
    }
  }
  return {
    state,
    locked: state.phase === "sending" || state.phase === "unknown",
    run(label: string, path: string, body: object, etag?: string) {
      if (outstanding.current) return;
      void execute(Object.freeze({ label, path, body: Object.freeze(body), etag, key: idempotencyKey("service"), sent: new Date().toISOString() }));
    },
    retry() { if (state.phase === "unknown") void execute(state.request, true); },
  };
}
