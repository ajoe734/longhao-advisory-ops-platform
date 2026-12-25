import { StatePanel } from "../../shell/states";
import type { Anomaly, Conflict, DecisionCase, EvidenceRequest, FormalResearch, QueryResult, SourceStatus } from "./api";
import {
  anomalyLabels, directionLabels, dueText, errorReference, evidenceFieldLabels, isUnanswered, kindLabel, nextStepLabels,
  sourceReasonLabels, sourceStateLabels, stateLabels, timeText,
} from "./view";
import type { Result } from "./view";

const verificationLabels: Record<QueryResult, string> = {
  confirmed: "權威摘要相符", not_found: "原事件查無", identity_mismatch: "來源身分不符",
  evidence_invalid: "證據無效", content_invalid: "內容未通過驗證", digest_mismatch: "權威摘要不符",
};
const fieldLabels: Record<string, string> = {
  event_version: "來源版次", rationale: "決策理由", instrument: "標的", portfolio: "來源身分",
  decision_type: "決策方向", data_at: "資料時點", decided_at: "決策時點", executed_at: "執行時點",
  research_at: "研究時點", before: "原持倉", after: "新持倉", evidence: "證據",
};
const resolutionLabels = { retained: "維持原版", adopted: "採用新版", declined: "不採用並結案" };
const receiptLabels = { original: "首次收件", duplicate: "相同內容重送", conflict: "同編號不同內容，已隔離" };
const evidenceStates = { available: "可讀取", missing: "缺件或超出範圍", unknown: "查詢未完成" };

const itemText = (item: EvidenceRequest["items"][number]) => [
  evidenceFieldLabels[item.field], item.data_period && `資料期 ${item.data_period}`,
  item.reference && `引用 ${item.reference}`, item.note,
].filter(Boolean).join("，");

export function impactText(impact: SourceStatus["impact"] | null): string {
  if (!impact || impact.state === "unknown") return "對客影響尚未查明，不可視為未對客";
  const reports = `已簽研究 ${impact.signed_reports ?? 0} 件、未簽研究 ${impact.unsigned_reports ?? 0} 件`;
  if (impact.state === "none") return `${reports}；尚未對客`;
  const sent = impact.publications.filter((row) => row.published_at);
  return `${reports}；已對客發布 ${sent.length} 件，受眾合計 ${sent.reduce((sum, row) => sum + row.recipient_count, 0)} 位`;
}

/** What the reader needs before anything else: who holds the case, what moves it on, and by when. */
export function CaseBrief({ detail }: { detail: DecisionCase }) {
  const { event } = detail;
  const deadline = detail.deadline;
  return <dl className="decision-brief" aria-label="案件摘要">
    <div><dt>物件</dt><dd>{event.event_id} · v{event.event_version}</dd></div>
    <div><dt>狀態</dt><dd>{detail.conflict_pending && detail.next_step !== "closed" ? "來源衝突" : stateLabels[detail.state]}</dd></div>
    <div><dt>負責人</dt><dd>{detail.assigned_analyst_id ?? detail.owner_actor_id ?? "待接手"}</dd></div>
    <div><dt>下一步</dt><dd>{detail.next_step ? nextStepLabels[detail.next_step] : "請重新載入案件"}</dd></div>
    <div><dt>期限</dt><dd>{dueText(deadline?.due_at)}
      {deadline && <small>研究主管 {deadline.approved_by} 於 {timeText(deadline.approved_at)} 核定：{deadline.reason}</small>}</dd></div>
    <div><dt>資料時點</dt><dd>{timeText(event.data_at)}</dd></div>
  </dl>;
}

/** The screen's own states, in the shared state component. */
export function CaseState({ detail, impact, query }: {
  detail: DecisionCase; impact: SourceStatus["impact"] | null; query?: () => void;
}) {
  const block = detail.source_block && !detail.source_block.resolved_at ? detail.source_block : null;
  if (detail.state === "declined" || detail.state === "source_withdrawn" || detail.state === "source_expired") {
    const declined = detail.timeline.findLast((row) => row.action === "decline");
    return <StatePanel kind="terminal"
      status={detail.state === "declined" ? "不採用" : detail.state === "source_withdrawn" ? "已撤回" : "已終止"}
      effective={timeText(detail.state === "declined" ? declined?.recorded_at ?? null : block?.source_time ?? block?.blocked_at ?? null)}
      impact={`${stateLabels[detail.state]}；${impactText(impact)}`} />;
  }
  const request = `${detail.event.event_id} v${detail.event.event_version}`;
  const owner = detail.owner_actor_id ?? "研究主管";
  const waiting = detail.conflicts.find((row) => !row.resolved_at && !row.query_state);
  if (waiting || block && isUnanswered(block.reason_code)) {
    return <StatePanel kind="unknown" request={request} owner={owner}
      sent={timeText(waiting?.received_at ?? block!.blocked_at)} last={timeText(waiting ? waiting.queried_at : block!.blocked_at)}
      guidance="連線逾時是待查，不代表原事件不存在。查明前維持阻擋。" query={query} />;
  }
  if (detail.state === "needs_evidence") {
    const asked = detail.evidence_requests?.findLast((row) => !row.resolved_at);
    return <StatePanel kind="returned" owner="來源權責人" reviewPoint="決策收件"
      issue={asked?.items.length ? asked.items.map(itemText).join("；") : asked?.reason ?? "見處理紀錄"}
      method="由來源重新提供附件或送出新版，平台不代填原始內容"
      release={`補件可讀取並重新驗證；要求回覆時間 ${asked?.due_at ? timeText(asked.due_at) : "未提供"}`} />;
  }
  return null;
}

export function anomalyName(row: Anomaly, detail: DecisionCase): string {
  if (!row.target_payload_sha256) return "本案來源";
  const resent = detail.conflicts.find((item) => item.payload_sha256 === row.target_payload_sha256);
  return `重送版本${resent ? ` v${resent.event_version}` : ""} · ${row.target_payload_sha256.slice(0, 12)}…`;
}

/** What is wrong, as the system found it, with whatever a person added kept apart. */
export function AnomalyClasses({ detail }: { detail: DecisionCase }) {
  const rows = detail.anomalies ?? [];
  if (!rows.length) return null;
  return <section aria-label="異常分類">
    <h4>異常分類</h4>
    <dl className="decision-facts">{rows.map((row) => <div className="decision-evidence" key={row.target_payload_sha256 ?? "case"}>
      <dt>{anomalyName(row, detail)}</dt>
      <dd>系統分類：{row.system_classes.map((name) => anomalyLabels[name]).join("、") || "未歸類，原因見來源阻擋與處理紀錄"}
        {!row.open && "（已結束）"}
        {row.added.length > 0 && <ul>{row.added.map((note) => <li key={note.anomaly_class}>
          承辦補充：{anomalyLabels[note.anomaly_class]} · {note.recorded_by} · {timeText(note.recorded_at)}：{note.reason}
        </li>)}</ul>}</dd>
    </div>)}</dl>
  </section>;
}

function Disposition({ row, current }: { row: Conflict; current: number }) {
  if (!row.resolved_at) return <>尚未處置</>;
  const kept = row.resolution === "adopted" ? `採用新版 v${row.event_version}`
    : row.resolution === "declined" ? resolutionLabels.declined : `維持原版${current < row.event_version ? ` v${current}` : ""}`;
  return <>{kept} · 決定人 {row.resolved_by ?? "未留存"} · {timeText(row.resolved_at)}
    <p>{row.resolution_reason ?? "理由未留存"}</p></>;
}

/** Both originals stay side by side. Nothing here can be edited. */
export function VersionHistory({ detail }: { detail: DecisionCase }) {
  const { event } = detail;
  const replaced = detail.superseded_versions ?? [];
  if (!detail.conflicts.length && !replaced.length) return null;
  return <details open>
    <summary>原事件與重送版本對照（唯讀原始）</summary>
    <p>目前採用 v{event.event_version} · 收件 {timeText(detail.event_received_at ?? detail.received_at)}</p>
    <ul>{detail.conflicts.map((row) => <li key={row.payload_sha256}>
      <strong>重送版本 v{row.event_version}</strong> · 收件 {timeText(row.received_at)}
      <dl className="decision-facts">
        <dt>重送內容摘要</dt><dd><code>{row.payload_sha256}</code></dd>
        <dt>與目前版本差異</dt><dd>{row.changed_fields?.map((name) => fieldLabels[name] ?? name).join("、")
          || (row.resolution === "adopted" ? "已成為目前版本" : "未提供")}</dd>
        {row.conflicting_rationale && <><dt>重送理由</dt><dd>{row.conflicting_rationale}</dd></>}
        <dt>核驗結果</dt><dd>{row.query_state ? verificationLabels[row.query_state]
          : row.resolved_at ? "未留存核驗結果" : "待查"}{row.query_reason && ` · ${row.query_reason}`}</dd>
        <dt>查詢時間</dt><dd>{timeText(row.queried_at)}</dd>
        <dt>來源時點</dt><dd>{timeText(row.source_time)}</dd>
        {row.authority_sha256 && <><dt>權威摘要</dt><dd><code>{row.authority_sha256}</code></dd></>}
        <dt>處置決定</dt><dd><Disposition row={row} current={event.event_version} /></dd>
      </dl>
      {row.query_state === "not_found" && !row.resolved_at
        && <p>來源已明確回覆查無此版本。請查傳輸與來源，不可自行建立來源事件。</p>}
    </li>)}</ul>
    {replaced.map((row) => <section key={row.event.payload_sha256}>
      <h5>被取代的版本 v{row.event.event_version}</h5>
      <dl className="decision-facts">
        <dt>內容摘要</dt><dd><code>{row.event.payload_sha256}</code></dd>
        <dt>收件／取代時間</dt><dd>{timeText(row.received_at)}／{timeText(row.replaced_at)}</dd>
        <dt>資料／決策時點</dt><dd>{timeText(row.event.data_at)}／{timeText(row.event.decided_at)}</dd>
        <dt>方向與理由</dt><dd>{directionLabels[row.event.decision_type]} {row.event.instrument.instrument_code}：{row.event.rationale}</dd>
        <dt>配置</dt><dd>{row.changes.map((change) => `${change.instrument.instrument_code} ${change.before_pct}% → ${change.after_pct}%`).join("、")}</dd>
        <dt>附件</dt><dd>{row.event.evidence.map((item) => item.asset_id).join("、")}</dd>
        {row.linked_research && <><dt>當時引用</dt><dd>{row.linked_research.title} v{row.linked_research.version_number}</dd></>}
        <dt>採版決定</dt><dd>{row.replaced_by}：{row.reason}</dd>
      </dl>
    </section>)}
  </details>;
}

export function EvidenceRequests({ rows }: { rows: EvidenceRequest[] }) {
  if (!rows.length) return null;
  return <details open={rows.some((row) => !row.resolved_at)}>
    <summary>補充要求（{rows.length} 次）</summary>
    <ul>{rows.map((row, index) => <li key={index}>
      {timeText(row.requested_at)} · 要求人 {row.requested_by} · 要求回覆 {row.due_at ? timeText(row.due_at) : "未提供"}
      {" · "}{row.resolved_at ? `已結束 ${timeText(row.resolved_at)}` : "待來源補齊"}
      {row.items.length > 0 && <ul>{row.items.map((item, position) => <li key={position}>{itemText(item)}</li>)}</ul>}
      <p>{row.reason}</p>
    </li>)}</ul>
  </details>;
}

export function SourceBlocks({ detail }: { detail: DecisionCase }) {
  if (!detail.source_block) return null;
  const closed = detail.state === "source_expired" || detail.state === "source_withdrawn";
  return <details open>
    <summary>來源阻擋紀錄</summary>
    {[...(detail.source_history ?? []), detail.source_block].map((block, index) =>
      <dl className="decision-facts" key={index}>
        <dt>原因</dt><dd>{sourceReasonLabels[block.reason_code] ?? "來源阻擋"} · {block.reason_code}</dd>
        <dt>來源版次</dt><dd>{block.source_version ? `v${block.source_version}` : "未提供"}</dd>
        <dt>來源時點</dt><dd>{timeText(block.source_time)}</dd>
        <dt>阻擋時點</dt><dd>{timeText(block.blocked_at)}</dd>
        <dt>狀態</dt><dd>{block.resolved_at ? `已恢復 ${timeText(block.resolved_at)}`
          : block !== detail.source_block ? "歷史紀錄"
          : closed ? `${stateLabels[detail.state]}，此事件停止派工` : "待來源權威重新確認"}</dd>
      </dl>)}
  </details>;
}

export function ResearchFit({ report }: { report: FormalResearch }) {
  const { support } = report;
  if (!support) return <p>此引用建立時未留存方向與假設，請開啟原報告核對。</p>;
  return <dl className="decision-facts">
    <dt>方向與決策類型</dt><dd>{support.direction === "long" ? "偏多" : "偏空"} · {support.supported_decision_types.map((type) => directionLabels[type]).join("、")}</dd>
    <dt>適用時間</dt><dd>{timeText(support.as_of)} 至 {timeText(support.valid_until)}</dd>
    <dt>重要假設</dt><dd><ul>{support.assumptions.map((row) => <li key={row.id}>{row.statement}（有效至 {timeText(row.valid_until)}）</li>)}</ul></dd>
    <dt>風險</dt><dd><ul>{support.risks.map((row) => <li key={row.code}>{row.summary}</li>)}</ul></dd>
  </dl>;
}

export function ExcludedResearch({ status }: { status: SourceStatus | null }) {
  if (!status?.excluded_research.length) return null;
  return <details open>
    <summary>同標的但不適用的報告（{status.excluded_research.length} 份）</summary>
    <ul>{status.excluded_research.map((row) => <li key={row.report_version_id}>
      {row.title} v{row.version_number}：{row.reasons.join("、")}
    </li>)}</ul>
    <p>排除只影響本次決策，原報告的閱讀資格不變。</p>
  </details>;
}

export function SourceStatusPanel({ detail, result, wanted, refresh }: {
  detail: DecisionCase; result: Result<SourceStatus | null>; wanted: boolean; refresh: () => void;
}) {
  const status = result.kind === "ready" ? result.value : null;
  return <section aria-label="來源現況與對客影響">
    <div className="decision-heading">
      <h4>來源現況與對客影響</h4>
      <button type="button" onClick={refresh}>{wanted ? "重新查詢來源現況" : "查詢來源現況"}</button>
    </div>
    {wanted && result.kind === "loading" && <StatePanel kind="loading" title="來源現況" />}
    {result.kind === "error" && <StatePanel kind="failed" title="來源現況載入失敗，對客影響尚未查明"
      reference={errorReference(result.error)} retry={refresh} />}
    {!wanted && <p>接手前可先查詢；接手時系統會再次核驗來源與附件。</p>}
    {status && <>
      <dl className="decision-facts">
        <dt>查詢時間</dt><dd>{timeText(status.checked_at)}</dd>
        <dt>{kindLabel(detail.event.portfolio.kind)}來源</dt><dd>{sourceStateLabels[status.source.state]}
          {status.source.reason_code && ` · ${sourceReasonLabels[status.source.reason_code] ?? status.source.reason_code}`}
          {status.source.source_time && ` · 來源時點 ${timeText(status.source.source_time)}`}</dd>
        <dt>附件</dt><dd><ul>{status.evidence.map((row) => <li key={row.asset_id}>{row.asset_id}：{evidenceStates[row.state]}</li>)}</ul></dd>
        <dt>已簽研究／交付影響</dt><dd>{impactText(status.impact)}</dd>
      </dl>
      {status.impact.publications.length > 0 && <>
        <ul>{status.impact.publications.map((row) => <li key={row.publication_id}>
          <a href={`#/publications/${row.publication_id}`}>發布件 {row.publication_id}</a>
          {" · "}{row.published_at ? `發布 ${timeText(row.published_at)} · 受眾 ${row.recipient_count} 位` : "尚未發布"}
          {row.event_sha256 && row.event_sha256 !== detail.event.payload_sha256 && " · 依據已被取代的來源版本"}
        </li>)}</ul>
        <p>已對客內容不能在此清除。請開啟發布件，由有權人員評估更正或撤回。</p>
      </>}
      <details>
        <summary>收件回執（{status.receipt_count} 筆）</summary>
        <ul>{status.receipts.map((row, index) => <li key={index}>
          {timeText(row.received_at)} · {receiptLabels[row.kind]} · <code>{row.payload_sha256.slice(0, 12)}…</code>
        </li>)}</ul>
        {status.receipt_count > status.receipts.length && <p>僅列最近 {status.receipts.length} 筆。</p>}
      </details>
    </>}
  </section>;
}
