import { useState } from "react";
import { useDraft } from "../../shell/drafts";
import { confirmImpact, StatePanel } from "../../shell/states";
import { awaitingOriginal, canCompareNewVersion, commandVersion, hasConflict, recoveryAction, recoveryKey,
  type FetchM09Api, type Recovery } from "./api";
import { formatTime, STATE_LABELS } from "./DeliveryMonitor";
import type { Delivery } from "./types";

const LINK_STATUS = {
  readable: "原版本連結可讀", unreadable: "報告連結不可讀，請交維運修復原版本",
  not_entitled: "舊連結權益不足，請客服核對原契約與歷史保留政策", revoked: "簽章已撤銷",
  withdrawn: "撤回完成，連結已停止", corrected: "已有更正版本，保留原連結紀錄",
  changed: "交付已變更，請重讀原交付", unavailable: "暫時無法查核，請稍後再試",
};

function failureReason(issue: string) {
  if (issue.startsWith("content_expired_cannot_redrive")) return "內容已過期，停止重試。請交分析師評估新建議。";
  if (issue.startsWith("entitlement_not_active_cannot_redrive")) return "權益不符，停止重試。請先核對原契約與權益。";
  return "請核對原交付與操作權限。";
}

function VersionConflict({ delivery, attempt, reapply, onUseCurrent, onReload }: {
  delivery: Delivery;
  attempt: Recovery;
  reapply?: () => void;
  onUseCurrent?: () => void;
  onReload: () => void;
}) {
  const { original, operation } = attempt;
  const viewed = commandVersion(original, operation);
  if (!canCompareNewVersion(delivery, attempt)) {
    return <section className="panel" role="alert" data-state="changed">
      <h3>版本已變更</h3>
      <p>您看的版本 v{viewed}・目前版本 {attempt.currentVersion ? `v${attempt.currentVersion}` : "待重讀"}</p>
      <p>清單尚未取得可比較的新版，請重讀原交付。</p>
      <button onClick={onReload}>重讀原交付</button>
    </section>;
  }
  return <>
    <StatePanel kind="changed" viewed={`v${viewed}`} current={`v${commandVersion(delivery, operation)}`}
      differences={<p>{operation === "redrive_delivery_event" ? "死信工作" : "交付"}版本已變更。
        {STATE_LABELS[original.state]} → {STATE_LABELS[delivery.state]}。
        {onUseCurrent ? <>原查詢原因不適用，請改用新版交付並重新填寫重試原因。
          <button type="button" onClick={onUseCurrent}>使用新版交付</button></>
          : reapply ? "只可套回原因，請重新確認操作。" : "目前無法重新操作。"}</p>}
      reapplyValid={reapply} />
    <button onClick={onReload}>重讀原交付</button>
  </>;
}

export function RedriveReconciliation({ delivery, reportVersion, api, attempt, onReload, stale }: {
  delivery: Delivery;
  reportVersion?: string;
  api: FetchM09Api;
  attempt?: Recovery;
  onReload: () => void;
  stale: boolean;
}) {
  const [check, setCheck] = useState<{ row: Delivery; label: string }>();
  const job = delivery.dead_letter;
  const notice = delivery.purpose === "withdrawn_notice" || delivery.purpose === "corrected_notice";
  const version = delivery.report_version_id ?? reportVersion;
  const [reason, setReason] = useDraft(`m09:${recoveryKey(delivery)}:${delivery.version}:${job?.event_id ?? ""}`);
  const action = stale ? null : recoveryAction(delivery, api.actor, attempt);
  const nextAction = !stale && attempt?.phase === "conflict" ? recoveryAction(delivery, api.actor) : null;
  const waiting = attempt && awaitingOriginal(delivery, attempt);
  const replay = waiting && attempt.phase === "unknown" && action === "reconcile_delivery";
  const reasonCode = (replay ? attempt.reason : reason).trim();
  const valid = reasonCode.length > 0 && reasonCode.length <= 80;
  const run = () => {
    if (!action || !valid) return;
    if (action === "redrive_delivery_event" && !confirmImpact({
      subject: `會員 ${delivery.customer_id}・${delivery.channel}・交付 ${delivery.id}`,
      version: `發布 ${delivery.publication_id}・報告 ${version ?? "未提供"}・交付 v${delivery.version}・工作 v${job?.version}`,
      amount: "不適用", effective: notice ? "核對原收件人與通知目的後" : "伺服器重驗權益與內容時效後",
      consequence: "只將這筆明確失敗的交付重新入列，可能再次通知此會員。",
    })) return;
    void api.recover(delivery, reasonCode);
    setReason("");
  };

  return (
    <section className="m09-stack" style={{ overflowWrap: "anywhere" }}>
      <header className="m09-panel">
        <p className="m09-eyebrow">逐會員交付與原始證據</p>
        <h3>會員 {delivery.customer_id} · {delivery.channel}</h3>
        <p>發布 {delivery.publication_id} · 報告版本 {version ?? "未提供"}</p>
        <p>交付 {delivery.id} · v{delivery.version} · 內容 SHA-256 {delivery.content_sha256 ?? "未提供"}</p>
        {!notice && delivery.link_check_available && delivery.report_version_id && <>
          <button type="button" disabled={stale || (check?.row === delivery && check.label === "查核中")}
            onClick={async () => {
              setCheck({ row: delivery, label: "查核中" });
              try {
                const status = await api.checkReport(delivery);
                setCheck({ row: delivery, label: LINK_STATUS[status] });
              } catch {
                setCheck({ row: delivery, label: LINK_STATUS.unavailable });
              }
            }}>查核原報告連結</button>
          {!stale && check?.row === delivery && <p role="status">{check.label}</p>}
        </>}
        {notice && <p>必要通知，只核對原收件人，不開通新建議。</p>}
        {delivery.replaces_delivery_id && <p>{notice ? "通知所指原交付" : "更正原交付"} {delivery.replaces_delivery_id}</p>}
        {delivery.publication_state === "withdrawn" && <p>撤回完成，原版僅供查核。</p>}
        {delivery.correction_publication_id && <p>更正後發布 {delivery.correction_publication_id}</p>}
        {delivery.last_error_code === "report_not_readable" && <p>報告連結不可讀，請修復原版本後再查核。</p>}
        <p>權益 {delivery.entitlement_id ?? "未提供"} · 快照版本 {delivery.entitlement_version ?? "未提供"}
          ・權益判定 {delivery.last_entitlement_decision_id ?? "未提供"}</p>
        <p role="status">{STATE_LABELS[delivery.state]} · 嘗試紀錄 {delivery.attempt_count} 次（含查詢）
          ・供應商識別碼 {delivery.provider_message_ref ?? "未提供"} · 更新 {formatTime(delivery.updated_at)}</p>
        {delivery.last_error_code && <p>上次原因 {delivery.last_error_code}</p>}
        {delivery.state === "unknown" && <p>結果未明，僅查詢原交付，不重送。</p>}
        {delivery.state === "expired" && <p>建議已過期，請交分析師評估新建議。</p>}
        {delivery.state === "suppressed" && <p>請先核對權益與限制，解除後仍須重驗內容時效。</p>}
      </header>
      <section className="m09-panel">
        <h2>原始回執</h2>
        {!delivery.receipts?.length && <p>尚未收到供應商回呼</p>}
        {delivery.receipts?.map(row => <article key={row.id}>
          <h3>{row.state} · {row.applied ? "已套用" : "留存未套用"}</h3>
          <p>發生 {formatTime(row.occurred_at)} · 收件 {formatTime(row.received_at)}</p>
          <p>回執 {row.id} · 事件 {row.event_id}</p>
          <p>原始資產 {row.asset_id} · SHA-256 {row.sha256}</p>
        </article>)}
      </section>
      {attempt && <section className="m09-panel">
        <h3>{attempt.operation === "redrive_delivery_event" ? "重試原交付" : "查原交付"}紀錄</h3>
        <p>原請求 {attempt.key} · {formatTime(attempt.sent)} · 原交付 v{attempt.original.version}
          ・{STATE_LABELS[attempt.original.state]}（{attempt.original.last_error_code ?? "未提供"}）</p>
        <p>原紀錄更新 {formatTime(attempt.original.updated_at)} · 最後查原交付 {formatTime(attempt.lastQuery)}</p>
        {attempt.receipt && <p>工作受理回執 {attempt.receipt.receipt_id} · 原事件 {attempt.receipt.event_id}
          ・{formatTime(attempt.receipt.received_at)}。受理後仍需核對交付結果。</p>}
        {attempt.issue && <p role={attempt.phase === "queried" ? "status" : "alert"}>
          {attempt.operation === "reconcile_delivery" ? "先前查詢失敗" : "重試未確認"}
          ・{attempt.issue} {attempt.phase === "blocked" && failureReason(attempt.issue)}</p>}
        {hasConflict(delivery, attempt) ?
          <VersionConflict delivery={delivery} attempt={attempt} onReload={onReload}
            reapply={nextAction === attempt.operation ? () => {
                api.releaseConflict(delivery, attempt);
                setReason(attempt.reason);
              } : undefined}
            onUseCurrent={attempt.operation === "reconcile_delivery" && nextAction === "redrive_delivery_event" ? () => {
                api.releaseConflict(delivery, attempt);
                setReason("");
              } : undefined} />
          : waiting && attempt.phase !== "blocked" ?
          <StatePanel request={attempt.key} owner="交付營運" sent={formatTime(attempt.sent)}
            last={formatTime(attempt.lastQuery)}
            query={stale || attempt.phase === "submitting" || replay ? undefined : onReload}
            {...(attempt.phase === "unknown" ? { kind: "unknown", guidance: "請查原交付。" } :
              { kind: "pending", next: "等待原請求完成或更新回執" })} />
          : !waiting && <p role="status">原交付更新為 v{delivery.version} · {STATE_LABELS[delivery.state]}</p>}
      </section>}
      <section aria-labelledby="reconcile-form" className="m09-panel">
        <h3 id="reconcile-form">查原交付與部分恢復</h3>
        <p>不提供一鍵盲發全部。只有獲授權的明確失敗項，才能由伺服器重驗當前權益與內容時效後重新入列。</p>
        {action && <>
          <label htmlFor="m09-reason">操作原因（必填，1–80 字）</label>
          <input id="m09-reason" value={replay ? attempt.reason : reason} readOnly={!!replay}
            onChange={event => setReason(event.target.value)} maxLength={80} required />
        </>}
        {action === "redrive_delivery_event" ? <>
          <p>登入核准者 {api.actor} · 原事件 {job?.event_id} · 工作 v{job?.version}</p>
          <button disabled={!valid} onClick={run}>重試已確認失敗項</button>
        </> : <>
          {!action && <p>目前僅能查看交付證據。請依原交付狀態及授權處理。</p>}
          <button disabled={!action || !valid} onClick={run}>查詢供應商並對帳</button>
        </>}
      </section>
    </section>
  );
}
