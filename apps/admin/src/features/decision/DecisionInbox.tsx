import { useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Drafts } from "../../shell/drafts";
import { StatePanel } from "../../shell/states";
import { DecisionApi } from "./api";
import type { CaseSummary, InboxPage } from "./api";
import { DecisionDetails } from "./DecisionDetails";
import {
  anomalyLabels, correctionFieldLabels, directionLabels, dueText, errorReference, errorText, inboxLink, isDenied, kindLabel, nextStepLabels,
  sourceReasonLabels, stateLabels, timeText, useDecisionQuery,
} from "./view";
import "./styles.css";

type ListPlace = { filter: { portfolio_kind: string; q: string }; cursors: string[]; scroll: number };
const LIST_PLACE = "decision-inbox:list";
const NO_FILTER = { portfolio_kind: "", q: "" };

export function DecisionInbox({ fetcher, initialCase, canReadCandidates }: {
  fetcher: typeof fetch;
  initialCase?: string;
  canReadCandidates: boolean;
}) {
  const api = useMemo(() => new DecisionApi(fetcher), [fetcher]);
  // Same store as unsent drafts: in memory, and replaced when the signed-in person changes.
  const memory = useContext(Drafts);
  const [returned] = useState<ListPlace | null>(() => JSON.parse(memory?.get(LIST_PLACE) ?? "null"));
  const [filter, setFilter] = useState(returned?.filter ?? NO_FILTER);
  const [search, setSearch] = useState(filter.q);
  const [cursors, setCursors] = useState<string[]>(returned?.cursors ?? []);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState(initialCase);
  const opener = useRef<HTMLButtonElement | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  const load = useCallback((signal: AbortSignal) => api.list({
    ...filter, after_id: cursors.at(-1),
  }, signal), [api, filter, cursors, revision]);
  const result = useDecisionQuery(load);
  // Kept to show, marked as old, when a later read fails. Never across a denial or another filter.
  const last = useRef<{ filter: typeof filter; at: string; value: InboxPage } | null>(null);
  useEffect(() => {
    if (result.kind === "ready") last.current = { filter, at: result.at, value: result.value };
    if (result.kind === "error" && isDenied(result.error)) last.current = null;
  }, [result, filter]);

  const place = useRef({ filter, cursors });
  place.current = { filter, cursors };
  useLayoutEffect(() => () => {
    memory?.set(LIST_PLACE, JSON.stringify({ ...place.current, scroll: window.scrollY }));
  }, [memory]);
  const scroll = useRef(initialCase ? 0 : returned?.scroll ?? 0);
  useEffect(() => {
    if (result.kind !== "ready" || !scroll.current) return;
    window.scrollTo(0, scroll.current);
    scroll.current = 0;
  }, [result]);

  function changeFilter(portfolio_kind: string, q: string) {
    setCursors([]);
    setFilter({ portfolio_kind, q });
  }

  function clearFilter() {
    setSearch("");
    changeFilter("", "");
  }

  function closeDetail() {
    setSelected(undefined);
    (opener.current?.isConnected ? opener.current : heading.current)?.focus();
  }

  const table = (page: InboxPage) => <div className="decision-scroll">
    <table aria-label="決策事件">
      <thead><tr>
        <th scope="col">事件編號／來源版本</th><th scope="col">來源類型／投資公司</th><th scope="col">標的、方向與配置</th>
        <th scope="col">資料／決策／收件時間</th><th scope="col">關聯研究</th><th scope="col">負責人與期限</th><th scope="col">狀態與下一步</th>
      </tr></thead>
      <tbody>{page.items.map((item) => <DecisionRow key={item.id} row={item} selected={item.id === selected}
        onOpen={(element) => { opener.current = element; setSelected(item.id); }} />)}</tbody>
    </table>
  </div>;
  const previous = last.current && last.current.filter === filter && last.current.value.items.length > 0
    ? { at: timeText(last.current.at), content: table(last.current.value) } : undefined;

  return <div className="decision-inbox">
    <header>
      {canReadCandidates
        ? <a href="#/research/candidates">研究候選佇列</a>
        : <p>查看研究候選佇列需要分析師或覆核員權限。</p>}
      <h2 ref={heading} tabIndex={-1}>決策收件與事件工作頁</h2>
      <p>決定這筆事件能否交給分析師，以及是否已有同一研究工作。投資公司成交不代表已對客建議。</p>
    </header>

    <div className="decision-toolbar">
      {result.kind === "ready" && <dl className="decision-counts" aria-label="篩選結果統計">
        <div><dt>待分析師處理</dt><dd>{result.value.counts.pending}</dd></div>
        <div><dt>待補充證據</dt><dd>{result.value.counts.needs_evidence}</dd></div>
        <div><dt>已退回來源</dt><dd>{result.value.counts.returned}</dd></div>
        {result.value.counts.quarantined > 0 && <div><dt>待查隔離</dt><dd>{result.value.counts.quarantined}</dd></div>}
      </dl>}
      <form className="decision-filter" onSubmit={(event) => {
        event.preventDefault();
        changeFilter(filter.portfolio_kind, search.trim());
      }}>
        <label>搜尋事件
          <input type="search" value={search} maxLength={100} placeholder="事件、Portfolio、Agent 或標的"
            onChange={(event) => setSearch(event.target.value)} />
        </label>
        <label>事件類型
          <select value={filter.portfolio_kind} onChange={(event) => changeFilter(event.target.value, search.trim())}>
            <option value="">全部</option><option value="model">模型組合</option><option value="member">會員專屬</option>
          </select>
        </label>
        <button type="submit">搜尋</button>
      </form>
    </div>

    <section className="panel" aria-labelledby="decision-events-heading">
      <div className="decision-heading">
        <h3 id="decision-events-heading">待處理事件</h3>
        {result.kind === "ready" && <small>資料更新 {timeText(result.at)}</small>}
        <button type="button" onClick={() => { setCursors([]); refresh(); }}>重新整理</button>
      </div>
      {result.kind === "loading" && <StatePanel kind="loading" title="決策事件" />}
      {result.kind === "error" && (isDenied(result.error)
        ? <StatePanel kind="denied" title={errorText(result.error)} reference={errorReference(result.error)} />
        : <StatePanel kind="failed" title="決策收件清單載入失敗，不代表沒有待辦" reference={errorReference(result.error)}
            retry={refresh} previous={previous} />)}
      {result.kind === "ready" && <>
        {result.value.items.length > 0 ? table(result.value)
          : <StatePanel kind="empty" updated={timeText(result.at)} clear={clearFilter}
              scope={[filter.portfolio_kind ? kindLabel(filter.portfolio_kind as "model" | "member") : "全部事件類型",
                filter.q && `搜尋「${filter.q}」`].filter(Boolean).join("、")} />}
        <div className="decision-pagination">
          {cursors.length > 0 && <button type="button" onClick={() => setCursors(cursors.slice(0, -1))}>上一頁</button>}
          {result.value.next_after_id && <button type="button"
            onClick={() => setCursors([...cursors, result.value.next_after_id!])}>下一頁</button>}
        </div>
        {result.value.source_quarantine.length > 0 && <details open={result.value.source_quarantine.some((row) => !row.resolved_at)}>
          <summary>來源隔離回執（尚未建立案件）</summary>
          <p>由產品或來源權責人修正上架、投資公司或會員歸屬資料。內容缺項或矛盾時，由來源更正列出的項目，平台不代填。修正後由來源以同一事件編號重送，會進入同一筆收件，不會重複建立研究工作。</p>
          <ul>{result.value.source_quarantine.map((row) => <li key={`${row.event_id}:${row.payload_sha256}`}>
            {sourceReasonLabels[row.reason_code] ?? row.reason_code}
            {" · "}異常分類 {row.system_classes?.map((name) => anomalyLabels[name]).join("、") || "未歸類"}
            {row.correction_fields?.length ? ` · 須更正或補上 ${row.correction_fields.map((name) => correctionFieldLabels[name]).join("、")}` : ""}
            {" · "}{kindLabel(row.portfolio_kind ?? "member")}
            {" · "}{row.event_id}{row.event_version && ` v${row.event_version}`} · {timeText(row.received_at)}
            {" · "}{row.correction_fields?.length ? row.resolved_at ? "已更正並建立案件" : "待來源更正"
              : row.resolved_at ? "來源查核已恢復" : "待來源查核"}<br />
            <code>{row.payload_sha256}</code><br /><small>回執 {row.correlation_id}</small>
          </li>)}</ul>
        </details>}
      </>}
    </section>
    {selected && <DecisionDetails key={selected} api={api} id={selected} onChanged={refresh} onClose={closeDetail} />}
  </div>;
}

function DecisionRow({ row, selected, onOpen }: {
  row: CaseSummary; selected: boolean; onOpen: (element: HTMLButtonElement) => void;
}) {
  const closed = row.next_step === "closed";
  const blocked = !closed && row.source_block && !row.source_block.resolved_at;
  return <tr data-selected={selected}>
    <th scope="row">
      <button className="decision-event-link" aria-expanded={selected} type="button" onClick={(event) => onOpen(event.currentTarget)}>{row.event_id}</button>
      <small>來源 v{row.event_version}</small>
    </th>
    <td>{kindLabel(row.portfolio.kind)}
      {row.portfolio.kind === "model" && <small>{row.portfolio.owner_ref}</small>}
      <small>{row.portfolio.portfolio_ref} · {row.portfolio.agent_ref}</small></td>
    <td>{directionLabels[row.decision_type]} {row.instrument.instrument_code}<small>{row.primary_change.before_pct}% → {row.primary_change.after_pct}%</small></td>
    <td><small>資料 {timeText(row.data_at)}</small><small>決策 {timeText(row.decided_at)}</small><small>收件 {timeText(row.received_at)}</small></td>
    <td>{row.linked_report_version_id
      ? <a href={`#/report-versions/${row.linked_report_version_id}/sign`}>已關聯正式研究</a>
      : row.review_case_id ? <a href={`#/reviews/${row.review_case_id}`}>補研案件</a> : "待確認"}</td>
    <td>{row.assigned_analyst_id ?? row.owner_actor_id ?? "未分派"}<small>期限 {dueText(row.due_at)}</small></td>
    <td><span className={`decision-state${!closed && (row.conflict_pending || blocked) ? " decision-quarantine" : ""}`}>
      {!closed && row.conflict_pending ? "來源衝突" : blocked ? "來源待查" : stateLabels[row.state]}
    </span><small>{nextStepLabels[row.next_step]}</small></td>
  </tr>;
}

export function DecisionReviewOrigin({ fetcher, reviewId }: { fetcher: typeof fetch; reviewId: string }) {
  const api = useMemo(() => new DecisionApi(fetcher), [fetcher]);
  const load = useCallback((signal: AbortSignal) => api.list({ review_case_id: reviewId }, signal), [api, reviewId]);
  const result = useDecisionQuery(load);
  const decision = result.kind === "ready" ? result.value.items[0] : undefined;
  return decision ? <section className="panel decision-inbox">
    <p><strong>決策來源</strong> · {kindLabel(decision.portfolio.kind)} · <a href={inboxLink(decision.id)}>{decision.event_id}</a></p>
    {decision.linked_report_version_id && <p>
      <a href={`#/report-versions/${decision.linked_report_version_id}/sign`}>開啟關聯正式研究</a>
    </p>}
    {decision.next_step === "closed"
      ? <p role="alert">{stateLabels[decision.state]}。本案不可再簽署或交付，新事實請由來源建立新事件。</p>
      : (decision.conflict_pending || decision.source_block && !decision.source_block.resolved_at)
        && <p role="alert">來源事件有未處置的衝突或待查結果，處置前不可簽署或交付。</p>}
  </section> : null;
}
