import React, { FormEvent, useState } from "react";
import type { LegendFlowRegistration, ViewState } from "./types";
import { isAllowed } from "./viewState";

const stateLabel: Record<LegendFlowRegistration["state"], string> = {
  unsubmitted: "客戶尚未提交",
  sync_failed: "LegendFlow 同步失敗",
  attachment_unreadable: "附件無法讀取",
  data_inconsistent: "資料不一致",
  validated: "已自動檢核",
};

export function LegendFlowRegistrationReceipt({
  state,
  onReload,
  onRequestCorrection,
  onOpenMerge,
}: {
  state: ViewState<LegendFlowRegistration>;
  onReload: () => void;
  onRequestCorrection: (requestedFields: string[], reasonCode: string) => void;
  onOpenMerge: (mergeCaseId: string) => void;
}) {
  const [requestedFields, setRequestedFields] = useState("risk_tolerance");
  const [reasonCode, setReasonCode] = useState("source_data_inconsistent");
  if (state.kind === "loading") return <section className="m01-panel"><p role="status">正在載入 LegendFlow 收件…</p></section>;
  if (state.kind === "denied") return <section className="m01-panel"><p role="alert">無權限查看此收件。</p></section>;
  if (state.kind === "error") return <section className="m01-panel"><p role="alert">收件載入失敗：{state.problem.code}</p><button onClick={onReload}>重試</button></section>;
  if (state.kind === "empty") return <section className="m01-panel"><p>{state.message}</p></section>;
  if (state.kind === "processing") return <section className="m01-panel"><p role="status">處理中，收據：{state.receiptId}</p></section>;
  const receipt = state.value;
  const canCorrect = isAllowed(receipt.allowed_actions, "request_legendflow_correction");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const fields = requestedFields.split(",").map((field) => field.trim()).filter(Boolean);
    if (fields.length && reasonCode.trim()) onRequestCorrection(fields, reasonCode.trim());
  };
  return <section className="m01-panel" aria-labelledby="legendflow-receipt-title">
    <h2 id="legendflow-receipt-title">LegendFlow 註冊收件</h2>
    <p><strong>{stateLabel[receipt.state]}</strong> · 來源版次 {receipt.event_version}</p>
    <dl className="m01-detail-list">
      <dt>收件 ID</dt><dd>{receipt.id}</dd>
      <dt>客戶</dt><dd>{receipt.customer_id}</dd>
      <dt>問卷版本</dt><dd>{receipt.answers_version ?? "尚未提交"}</dd>
      <dt>問卷雜湊</dt><dd>{receipt.answer_sha256 ?? "尚未提交"}</dd>
      <dt>來源時間</dt><dd>{new Date(receipt.occurred_at).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" })}</dd>
    </dl>
    {receipt.inconsistency_codes.length > 0 && <p role="alert">需處理：{receipt.inconsistency_codes.join("、")}</p>}
    <table className="m01-data-table"><caption>附件版本（僅 metadata）</caption><thead><tr><th>版本</th><th>類型</th><th>讀取結果</th><th>雜湊</th></tr></thead>
      <tbody>{receipt.attachments.length ? receipt.attachments.map((attachment) => <tr key={`${attachment.asset_id}-${attachment.attachment_version}`}><td>{attachment.attachment_version}</td><td>{attachment.media_type}</td><td>{attachment.state}</td><td>{attachment.sha256}</td></tr>) : <tr><td colSpan={4}>沒有附件。</td></tr>}</tbody>
    </table>
    {receipt.duplicate_review_case_ids.length > 0 && <aside className="m01-callout" role="status"><strong>疑似重複資料</strong><p>系統已建立人員覆核；不會自動合併客戶。</p>{receipt.duplicate_review_case_ids.map((id) => <button key={id} onClick={() => onOpenMerge(id)}>開啟合併覆核 {id}</button>)}</aside>}
    <form className="m01-correction-form" onSubmit={submit}>
      <h3>請 LegendFlow 更正</h3>
      <p>此操作只回傳更正要求；不會覆寫原始問卷或附件版本。</p>
      <label>欄位代碼（以逗號分隔）<input value={requestedFields} onChange={(event) => setRequestedFields(event.target.value)} disabled={!canCorrect} required /></label>
      <label>原因代碼<input value={reasonCode} onChange={(event) => setReasonCode(event.target.value)} disabled={!canCorrect} maxLength={80} required /></label>
      <button type="submit" disabled={!canCorrect}>送出更正要求</button>
      {!canCorrect && <p>目前角色或收件狀態不能建立更正要求。</p>}
    </form>
  </section>;
}
