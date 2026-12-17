import { useState, type ReactNode } from "react";

type Action = () => void;
type RequestInfo = { request: string; owner: string; sent: string; last: string; query?: Action };

export type SharedState =
  | { kind: "loading"; title: string }
  | { kind: "empty"; scope: string; updated: string; clear: Action }
  | { kind: "failed"; title?: string; reference: string; retry: Action; previous?: { at: string; content: ReactNode } }
  | { kind: "invalid"; issues: readonly [{ id: string; message: string }, ...{ id: string; message: string }[]] }
  | { kind: "denied"; title?: string; reference: string; transfer?: Action }
  | { kind: "changed"; viewed: string; current: string; differences: ReactNode; reapplyValid?: Action }
  | ({ kind: "pending"; next: string } & RequestInfo)
  | ({ kind: "unknown"; guidance: string } & RequestInfo)
  | { kind: "returned"; issue: string; owner: string; method: string; release: string; reviewPoint: string }
  | { kind: "recovered"; restored: string; stopped: string; failedAt: string; recoveredAt: string }
  | { kind: "terminal"; status: "不採用" | "已撤回" | "已終止"; effective: string; impact: string; createReferenced?: Action };

export function StatePanel(props: SharedState) {
  const panel = (title: string, content?: ReactNode, alert = false) =>
    <section data-state={props.kind} className={`panel worklist-state${alert ? " error" : ""}`}
      role={alert ? "alert" : "status"} aria-busy={props.kind === "loading"}>
      <h3>{title}</h3>{content}
    </section>;
  switch (props.kind) {
    case "loading": return panel(props.title, "載入中…");
    case "empty": return panel("目前沒有符合條件的工作", <>
      <p>範圍：{props.scope}・無待辦・資料更新 {props.updated}</p>
      <button type="button" onClick={props.clear}>清除篩選</button></>);
    case "failed": return panel(props.title ?? "工作清單載入失敗", <>
      <p>此區資料無法取得。參考代碼：{props.reference}</p>
      <button type="button" onClick={props.retry}>重新載入</button>
      {props.previous && <><p>舊資料・最後成功載入 {props.previous.at}</p><div inert>{props.previous.content}</div></>}</>, true);
    case "invalid": return panel(`有 ${props.issues.length} 個欄位需要修正`,
      <button type="button" onClick={() => document.getElementById(props.issues[0].id)?.focus()}>
        前往第一個錯誤：{props.issues[0].message}</button>, true);
    case "denied": return panel(props.title ?? "此區內容需要授權角色", <>
      <p>請洽授權人員接手。參考代碼：{props.reference}</p>
      {props.transfer && <button type="button" onClick={props.transfer}>轉授權角色接手</button>}</>, true);
    case "changed": return <Comparison key={JSON.stringify([props.viewed, props.current])} {...props} />;
    case "pending":
    case "unknown": return panel(props.kind === "pending" ? "外部處理中" : "結果未知", <>
      <p>原請求 {props.request}・送出 {props.sent}・負責 {props.owner}・最後查詢 {props.last}</p>
      <p>{props.kind === "pending" ? `下一次查詢：${props.next}。請等待，勿重送。`
        : `外部是否已發生尚未確定，確認未成立前不可重送。${props.guidance}`}</p>
      {props.query && <button type="button" onClick={props.query}>查詢原筆</button>}</>);
    case "returned": return panel("退回補正", <>
      <p>問題：{props.issue}・負責：{props.owner}・修正方式：{props.method}・解除條件：{props.release}</p>
      <p>僅回到原覆核點「{props.reviewPoint}」，重驗受影響項目。</p></>);
    case "recovered": return panel("恢復完成", <>
      <p>已恢復：{props.restored}・仍停止：{props.stopped}</p>
      <p>原失敗 {props.failedAt}・恢復 {props.recoveredAt}</p></>);
    case "terminal": return panel(props.status, <>
      <p>有效時間 {props.effective}・影響 {props.impact}。新事實請建立有引用的新案。</p>
      {props.createReferenced && <button type="button" onClick={props.createReferenced}>引用建立新案</button>}</>);
  }
}

function Comparison(props: Extract<SharedState, { kind: "changed" }>) {
  const [compared, setCompared] = useState(false);
  return <section className="panel worklist-state" data-state="changed" role="alert">
    <h3>他人已修改此物件</h3><p>您看的版本 {props.viewed}・目前版本 {props.current}</p>
    <button type="button" className="primary" onClick={() => setCompared(true)}>比較差異</button>
    {compared && <>{props.differences}
      {props.reapplyValid && <button type="button" onClick={props.reapplyValid}>重新套入仍有效內容</button>}</>}
  </section>;
}

export function ActionBar({ primary, condition }: { primary?: { label: string; run: Action }; condition: string }) {
  return <footer className="work-actions">{primary
    ? <button type="button" onClick={primary.run}>{primary.label}</button>
    : <span>{condition}</span>}</footer>;
}

export function confirmImpact(impact: {
  subject: string; version: string | number; amount: string; effective: string; consequence: string;
}) {
  return window.confirm([
    `影響對象：${impact.subject}`, `版本：${impact.version}`, `金額：${impact.amount}`,
    `有效日：${impact.effective}`, `後果：${impact.consequence}`, "確認繼續？",
  ].join("\n"));
}
