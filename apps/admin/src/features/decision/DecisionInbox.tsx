import { useCallback, useMemo, useRef, useState } from "react";
import { DecisionApi } from "./api";
import type { CaseSummary } from "./api";
import { DecisionDetails } from "./DecisionDetails";
import { directionLabels, errorText, inboxLink, kindLabel, stateLabels, timeText, useDecisionQuery } from "./view";
import "./styles.css";

const isolationReason: Record<string, string> = {
  DECISION_MEMBER_BINDING_MISSING: "查無權威會員投組",
  DECISION_MEMBER_BINDING_MISMATCH: "會員／Agent 歸屬不符",
  DECISION_MEMBER_BINDING_INACTIVE: "授權或權益已失效",
};

export function DecisionInbox({ fetcher, initialCase, canReadCandidates }: {
  fetcher: typeof fetch;
  initialCase?: string;
  canReadCandidates: boolean;
}) {
  const api = useMemo(() => new DecisionApi(fetcher), [fetcher]);
  const [filter, setFilter] = useState({ portfolio_kind: "", q: "" });
  const [search, setSearch] = useState("");
  const [cursors, setCursors] = useState<string[]>([]);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState(initialCase);
  const opener = useRef<HTMLButtonElement | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  const load = useCallback((signal: AbortSignal) => api.list({
    ...filter, after_id: cursors.at(-1),
  }, signal), [api, filter, cursors, revision]);
  const result = useDecisionQuery(load);

  function changeFilter(portfolio_kind: string, q: string) {
    setCursors([]);
    setFilter({ portfolio_kind, q });
  }

  function closeDetail() {
    setSelected(undefined);
    (opener.current?.isConnected ? opener.current : heading.current)?.focus();
  }

  return <div className="decision-inbox">
    <header>
      {canReadCandidates
        ? <a href="#/research/candidates">研究候選佇列</a>
        : <p>查看研究候選佇列需要分析師或覆核員權限。</p>}
      <h2 ref={heading} tabIndex={-1}>投資決策事件佇列</h2>
      <p>追蹤 Pantheon 模型與會員專屬投組的決策、證據和研究進度。</p>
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
        <h3 id="decision-events-heading">Decision Events</h3>
        <button type="button" onClick={() => { setCursors([]); refresh(); }}>重新整理</button>
      </div>
      {result.kind === "loading" && <p role="status">載入決策事件中…</p>}
      {result.kind === "error" && <p role="alert">{errorText(result.error)}</p>}
      {result.kind === "ready" && <>
        {result.value.items.length > 0 ? <div className="decision-scroll">
          <table aria-label="決策事件">
            <thead><tr><th scope="col">事件／Portfolio</th><th scope="col">Agent／類型</th><th scope="col">決策內容</th><th scope="col">研究依據</th><th scope="col">狀態</th></tr></thead>
            <tbody>{result.value.items.map((item) => <DecisionRow key={item.id} row={item} selected={item.id === selected}
              onOpen={(element) => { opener.current = element; setSelected(item.id); }} />)}</tbody>
          </table>
        </div> : <p role="status">沒有符合條件的決策事件。</p>}
        <div className="decision-pagination">
          {cursors.length > 0 && <button type="button" onClick={() => setCursors(cursors.slice(0, -1))}>上一頁</button>}
          {result.value.next_after_id && <button type="button"
            onClick={() => setCursors([...cursors, result.value.next_after_id!])}>下一頁</button>}
        </div>
        {result.value.source_quarantine.length > 0 && <details>
          <summary>會員來源隔離回執</summary>
          <ul>{result.value.source_quarantine.map((row) => <li key={`${row.event_id}:${row.payload_sha256}`}>
            {isolationReason[row.reason_code] ?? row.reason_code} · {row.event_id} · {timeText(row.received_at)}
            {" · "}{row.resolved_at ? "來源查核已恢復" : "待來源查核"}<br />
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
  return <tr data-selected={selected}>
    <th scope="row">
      <button className="decision-event-link" aria-expanded={selected} type="button" onClick={(event) => onOpen(event.currentTarget)}>{row.event_id}</button>
      <small>{row.portfolio.portfolio_ref} · {timeText(row.decided_at)}</small>
    </th>
    <td>{row.portfolio.agent_ref}<small>{kindLabel(row.portfolio.kind)}</small></td>
    <td>{directionLabels[row.decision_type]} {row.instrument.instrument_code}<small>{row.primary_change.before_pct}% → {row.primary_change.after_pct}%</small></td>
    <td>{row.linked_report_version_id
      ? <a href={`#/report-versions/${row.linked_report_version_id}/sign`}>已關聯正式研究</a>
      : row.review_case_id ? <a href={`#/reviews/${row.review_case_id}`}>補研案件</a> : "待確認"}</td>
    <td><span className={`decision-state${row.conflict_pending ? " decision-quarantine" : ""}`}>
      {row.conflict_pending ? "異 hash 隔離" : stateLabels[row.state]}
    </span></td>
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
    {decision.conflict_pending && <p role="alert">來源事件出現異 hash 回報，待研究主管核對原件。</p>}
  </section> : null;
}
