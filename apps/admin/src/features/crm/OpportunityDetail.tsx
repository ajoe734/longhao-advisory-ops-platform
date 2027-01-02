import { useState } from "react";
import type {
  NextActionRequest,
  Opportunity,
  SalesActivityCreate,
  ViewState,
} from "./types";
import { isAllowed } from "./viewState";
import { activityTypes, opportunityStates, opportunityTypes, serviceName } from "./sourceLabels";

function formatTime(value: string | null): string {
  if (!value) return "未提供";
  return new Date(value).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" });
}

export function OpportunityDetail({
  state,
  closeLabel,
  onReload,
  onRecordActivity,
  onSetNextAction,
}: {
  state: ViewState<Opportunity>;
  closeLabel?: string;
  onReload: () => void;
  onRecordActivity: (body: SalesActivityCreate) => Promise<void>;
  onSetNextAction: (body: NextActionRequest) => Promise<void>;
}) {
  const [busy, setBusy] = useState<string | null>(null);

  if (state.kind === "loading") return <main aria-busy="true"><p role="status">正在載入業務機會…</p></main>;
  if (state.kind === "denied") return <main><h1>無權限</h1><p>此機會不存在或不在你的授權範圍。</p></main>;
  if (state.kind === "error") return <main><h1>資料載入失敗</h1><p role="alert">{state.problem.code}（{state.problem.correlation_id}）</p><button onClick={onReload}>重試</button></main>;
  if (state.kind === "processing") return <main><p role="status">背景處理中，收據：{state.receiptId}</p></main>;
  if (state.kind === "empty") return <main><p>{state.message}</p></main>;

  const opportunity = state.value;

  async function withBusy(key: string, action: () => Promise<void>) {
    setBusy(key);
    try {
      await action();
    } finally {
      setBusy(null);
    }
  }

  return (
    <main className="m10-stack">
      {state.kind === "conflict" && (
        <aside role="alert"><strong>版本衝突</strong><p>{state.message} 伺服器版本：{state.currentVersion}</p><button onClick={onReload}>重載並比較</button></aside>
      )}
      {state.kind === "stale" && <aside role="status"><strong>資料可能已過期</strong><p>{state.message}</p></aside>}
      <header className="m10-panel">
        <p className="m10-eyebrow">業務機會・{opportunityTypes[opportunity.type]}</p>
        <h1>{serviceName(opportunity.service_code)}</h1>
        <p>
          客戶（遮罩）：{opportunity.customer_id.slice(0, 8)}…・
          <span className={`m10-state m10-state-${opportunity.state}`} role="status">{opportunity.state === "lost" && closeLabel ? closeLabel : opportunityStates[opportunity.state]}</span>
          ・到期：{formatTime(opportunity.due_at)}
          {opportunity.converted_at && <>・轉換時間：{formatTime(opportunity.converted_at)}</>}
        </p>
      </header>

      <section aria-labelledby="activity-form" className="m10-panel">
        <h2 id="activity-form">記錄業務活動</h2>
        {!isAllowed(opportunity.allowed_actions, "record_sales_activity") ? (
          <p>目前狀態或角色不允許記錄活動。</p>
        ) : (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              const form = new FormData(event.currentTarget);
              void withBusy("activity", () =>
                onRecordActivity({
                  activity_type: form.get("activity_type") as SalesActivityCreate["activity_type"],
                  occurred_at: new Date(String(form.get("occurred_at"))).toISOString(),
                  activity_evidence_asset_id: String(form.get("activity_evidence_asset_id")),
                  customer_response_evidence_id: String(form.get("customer_response_evidence_id") || "") || null,
                  needs_summary: String(form.get("needs_summary")),
                  next_action: String(form.get("next_action")),
                  next_action_due_at: new Date(String(form.get("next_action_due_at"))).toISOString(),
                  outcome: form.get("outcome") as SalesActivityCreate["outcome"],
                  ...(form.get("promise_review") ? { promise_review: form.get("promise_review") as SalesActivityCreate["promise_review"] } : {}),
                })
              );
            }}
          >
            <label>
              活動類型
              <select name="activity_type" required defaultValue="completed_call">
                {Object.entries(activityTypes).map(([value, title]) => <option key={value} value={value}>{title}</option>)}
              </select>
            </label>
            <label>發生時間 <input name="occurred_at" type="datetime-local" required /></label>
            <label>活動證據檔案編號 <input name="activity_evidence_asset_id" required /></label>
            <label>客戶回應證據檔案編號（無則留空，將標記證據不足） <input name="customer_response_evidence_id" /></label>
            <label>客戶需求摘要 <textarea name="needs_summary" required maxLength={2000} /></label>
            <label>下一步 <input name="next_action" required maxLength={500} /></label>
            <label>下一步到期 <input name="next_action_due_at" type="datetime-local" required /></label>
            <label>
              結果
              <select name="outcome" required defaultValue="contacted">
                <option value="contacted">已聯繫</option>
                <option value="needs_identified">已確認需求</option>
                <option value="proposal_requested">客戶要求提案</option>
                <option value="follow_up">需再追蹤</option>
                <option value="declined">客戶拒絕</option>
                <option value="converted">已成交</option>
              </select>
            </label>
            <label>
              是否有超出核定服務的承諾
              <select name="promise_review" defaultValue="">
                <option value="">沒有</option>
                <option value="supervisor">有，送業務主管審核</option>
                <option value="compliance">有，送法遵審核（窗口待核定）</option>
              </select>
            </label>
            <button type="submit" disabled={busy === "activity"}>{busy === "activity" ? "送出中…" : "記錄活動"}</button>
          </form>
        )}
      </section>

      <section aria-labelledby="next-action-form" className="m10-panel">
        <h2 id="next-action-form">指定下一步</h2>
        {!isAllowed(opportunity.allowed_actions, "set_next_action") ? (
          <p>目前狀態或角色不允許指定下一步。</p>
        ) : (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              const form = new FormData(event.currentTarget);
              void withBusy("next_action", () =>
                onSetNextAction({
                  owner_id: String(form.get("owner_id")),
                  action_type: form.get("action_type") as NextActionRequest["action_type"],
                  due_at: new Date(String(form.get("due_at"))).toISOString(),
                  reason_code: String(form.get("reason_code")),
                  note: String(form.get("note") || "") || undefined,
                })
              );
            }}
          >
            <label>負責人編號 <input name="owner_id" required /></label>
            <label>
              動作
              <select name="action_type" required defaultValue="call">
                <option value="call">致電</option>
                <option value="message">傳訊息</option>
                <option value="meeting">安排會談</option>
                <option value="complete_documents">協助補件</option>
                <option value="renewal_offer">提供續約方案</option>
                <option value="upgrade_assessment">升級適合度重評</option>
                <option value="resolve_issue">處理客服問題（抑制期間唯一允許）</option>
              </select>
            </label>
            <label>到期時間 <input name="due_at" type="datetime-local" required /></label>
            <label>原因代碼 <input name="reason_code" required maxLength={80} /></label>
            <label>備註 <textarea name="note" maxLength={2000} /></label>
            <button type="submit" disabled={busy === "next_action"}>{busy === "next_action" ? "送出中…" : "指定下一步"}</button>
          </form>
        )}
      </section>
    </main>
  );
}
