import { StatePanel } from "../../shell/states";
import { awaitingOriginal, hasConflict, recoveryKey, type Recovery } from "./api";
import type { Delivery, Page, ViewState } from "./types";

export const STATE_LABELS: Record<Delivery["state"], string> = {
  queued: "已排隊",
  accepted: "供應商已受理",
  sent: "已送出",
  delivered: "已送達",
  failed: "明確失敗",
  expired: "已過期（不可重送）",
  suppressed: "已停止",
  unknown: "結果未知（待對帳）",
};

const RECOVERY_LABELS: Record<Recovery["phase"], string> = {
  submitting: "處理中",
  unknown: "原請求待查",
  accepted: "重試已受理，等待回執",
  blocked: "操作已停止",
  conflict: "版本已變更",
  queried: "等待更新回執",
};

export function formatTime(value?: string | null): string {
  if (!value) return "未提供";
  return new Date(value).toLocaleString("zh-TW", { timeZone: "Asia/Taipei", timeZoneName: "short" });
}

export function DeliveryMonitor({
  state,
  attempts,
  selected,
  onClear,
  onReload,
  onSelect,
}: {
  state: ViewState<Page<Delivery>>;
  attempts: ReadonlyMap<string, Recovery>;
  selected?: Delivery;
  onClear: () => void;
  onReload: () => void;
  onSelect: (delivery: Delivery) => void;
}) {
  if (state.kind === "loading") return <StatePanel kind="loading" title="逐會員交付" />;
  if (state.kind === "denied") return <StatePanel kind="denied" reference={state.correlationId ?? "未提供"} />;
  if (state.kind === "error") return <StatePanel kind="failed" title="交付清單載入失敗"
    reference={`${state.problem.code}（${state.problem.correlation_id}）`} retry={onReload} />;
  if (state.kind === "empty") return <p role="status">{state.message}<button onClick={onReload}>更新回執</button></p>;
  if (state.kind === "processing") return <p role="status">背景處理中，收據 {state.receiptId}</p>;

  const page = state.value;
  const notices = page.items.filter(row => row.purpose === "withdrawn_notice" || row.purpose === "corrected_notice");
  const failures = notices.filter(row => row.state === "failed").length;
  const unknown = page.items.filter(row => row.state === "unknown").length;
  return (
    <section className="m09-stack">
      {state.kind === "stale" && <StatePanel kind="failed" title="更新失敗，以下為上次載入的交付紀錄"
        reference={state.message} retry={onReload} />}
      <header className="m09-panel">
        <button onClick={onReload}>更新回執</button><p className="m09-eyebrow">S08.1</p>
        <h1>發布詳情與逐會員交付工作台</h1>
        <p>快照時間：{formatTime(page.as_of)}・共 {page.total_estimate ?? page.items.length} 筆</p>
        {state.kind === "ready" && page.items.length > 0 && <div role="status">
          {page.items.every(row => row.delivered_at) && <p>目前清單全部送達，已讀另計。</p>}
          {unknown > 0 && <p>有 {unknown} 筆結果未知，請先查原筆。</p>}
          {failures > 0 && <p>通知失敗 {failures} 筆，請逐筆核對通知回執。</p>}
        </div>}
      </header>
      <div className="m09-panel">
        <h2 id="delivery-table">逐會員交付與回執</h2>
        {page.items.length === 0 ? (
          <StatePanel kind="empty" scope="目前交付篩選" updated={formatTime(page.as_of)} clear={onClear} />
        ) : (
          <div className="m09-table-scroll" role="region" aria-labelledby="delivery-table" tabIndex={0}>
            <table>
              <thead>
                <tr>
                  <th scope="col">發布與原交付</th>
                  <th scope="col">會員（遮罩）</th>
                  <th scope="col">渠道</th>
                  <th scope="col">狀態</th>
                  <th scope="col">受理</th>
                  <th scope="col">送出</th>
                  <th scope="col">送達</th>
                  <th scope="col">已讀</th>
                  <th scope="col">供應商識別碼</th>
                  <th scope="col">停止、失敗或未知原因</th>
                  <th scope="col">操作</th>
                </tr>
              </thead>
              <tbody>
                {page.items.map((delivery) => {
                  const attempt = attempts.get(recoveryKey(delivery));
                  return (
                    <tr key={recoveryKey(delivery)} aria-selected={selected === delivery}>
                      <td>{delivery.publication_id}<br />{delivery.purpose === "withdrawn_notice" ? "撤回通知" :
                        delivery.purpose === "corrected_notice" ? "更正通知" : "交付"} {delivery.id} · v{delivery.version}</td>
                      <td>{delivery.customer_id.slice(0, 8)}…{delivery.customer_id.slice(-4)}</td>
                      <td>{delivery.channel}
                        {delivery.adoption_status && <p>會員回報：{delivery.adoption_status === "adopted" ? "已採用" :
                          delivery.adoption_status === "not_adopted" ? "未採用" : "未知"}</p>}
                      </td>
                      <td>
                        <span className={`m09-state m09-state-${delivery.state}`} role="status">
                          {STATE_LABELS[delivery.state]}
                        </span>
                        {attempt && (hasConflict(delivery, attempt) || awaitingOriginal(delivery, attempt)) &&
                          <p>{RECOVERY_LABELS[attempt.phase]}</p>}
                      </td>
                      <td>{formatTime(delivery.accepted_at)}</td>
                      <td>{formatTime(delivery.sent_at)}</td>
                      <td>{formatTime(delivery.delivered_at)}</td>
                      <td>
                        {delivery.read_capability === "unsupported"
                          ? "此渠道不支援已讀回報"
                          : formatTime(delivery.read_at)}
                      </td>
                      <td>{delivery.provider_message_ref ?? "未提供"}</td>
                      <td>{delivery.last_error_code === "report_not_readable" ? "報告連結不可讀" :
                        delivery.last_error_code?.startsWith("entitlement_") && delivery.state === "suppressed"
                          ? "權益不符" : delivery.last_error_code ?? "—"}</td>
                      <td>
                        <button disabled={state.kind !== "ready"}
                          title={delivery.allowed_actions.includes("reconcile_delivery") ? "可查詢原交付" : "查看交付證據"} onClick={() => onSelect(delivery)}>查看原始回執與對帳
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
