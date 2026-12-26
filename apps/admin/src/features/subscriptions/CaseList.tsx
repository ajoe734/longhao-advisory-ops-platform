import { useEffect, useState } from "react";
import { describe } from "../../screens/common";
import { taipeiTime } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import { request, type WorkPage } from "./api";
import { relations, settled, waiting } from "./work";
import "./styles.css";

const views = [
  ["company", "待公司決定"], ["external", "待外部結果"], ["customer", "待客戶"], ["technical", "技術未開通"], ["upcoming", "近期生效"],
  ["review", "審查中"], ["settled", "無待辦"],
] as const;

type Read = { fetcher: typeof fetch; view: string; cursor: string; attempt: number } &
  ({ page: WorkPage; error?: undefined } | { page?: undefined; error: string });

/** Cases by who acts next. The view is part of the address, so returning from a case keeps it. */
export function CaseList({ fetcher, search }: { fetcher: typeof fetch; search?: string }) {
  const requested = new URLSearchParams(search).get("view") ?? "";
  const view = views.some(([name]) => name === requested) ? requested : "company";
  const [position, setPosition] = useState({ view, cursors: [""] });
  const cursors = position.view === view ? position.cursors : [""];
  const cursor = cursors.at(-1) ?? "";
  const [attempt, setAttempt] = useState(0);
  const [read, setRead] = useState<Read>();
  useEffect(() => {
    let live = true;
    const source = { fetcher, view, cursor, attempt };
    const query = new URLSearchParams({ view, ...(cursor && { cursor }) });
    request<WorkPage>(fetcher, "/subscriptions/applications?" + query).then(
      ({ value }) => { if (live) setRead({ ...source, page: value }); },
      failure => { if (live) setRead({ ...source, error: describe(failure) }); });
    return () => { live = false; };
  }, [fetcher, view, cursor, attempt]);

  const current = read?.fetcher === fetcher && read.view === view && read.cursor === cursor && read.attempt === attempt ? read : undefined;
  const page = current?.page;
  const reload = () => setAttempt(value => value + 1);
  return <section className="panel" aria-labelledby="case-list-title">
    <h2 id="case-list-title">申辦案件</h2>
    <nav className="case-views" aria-label="申辦案件視圖">
      {views.map(([name, text]) => <a key={name} href={"#/applications?view=" + name} aria-current={name === view ? "page" : undefined}>
        {text}{page && `（${page.counts[name] ?? 0}）`}</a>)}
    </nav>
    {!current && <StatePanel kind="loading" title="申辦案件" />}
    {current?.error !== undefined && <StatePanel kind="failed" title="申辦清單載入失敗" reference={current.error} retry={reload} />}
    {page && !page.items.length && <p role="status">此視圖目前沒有申辦案件。資料更新 {taipeiTime(page.as_of)}</p>}
    {page && page.items.length > 0 && <>
      <p>資料更新 {taipeiTime(page.as_of)}・處理期限依核定時限（待核定），依申辦先後排列。</p>
      <div className="case-scroll" role="region" aria-label="申辦案件清單" tabIndex={0}><table className="case-matrix">
        <thead><tr><th scope="col">申辦／客戶</th><th scope="col">服務</th><th scope="col">目前卡在</th><th scope="col">負責</th>
          <th scope="col">下一步</th><th scope="col">服務起始</th><th scope="col">申辦時間</th></tr></thead>
        <tbody>{page.items.map(row => {
          const step = row.waiting_on ? waiting[row.waiting_on] ?? { label: row.waiting_on, owner: "契約營運", next: "開啟原案查明" } : settled;
          return <tr key={row.application_id}>
            <th scope="row"><a href={"#/applications/" + row.application_id}>{row.application_id}</a><br />客戶 {row.customer_id}</th>
            <td>{row.plan_title ?? "待核定方案"}<br />{relations[row.relation] ?? row.relation}</td>
            <td>{step.label}</td><td>{step.owner}</td><td>{step.next}</td>
            <td>{row.service_period ? taipeiTime(row.service_period.starts_at) : "尚未約定"}</td><td>{taipeiTime(row.created_at)}</td>
          </tr>;
        })}</tbody>
      </table></div>
    </>}
    {(cursors.length > 1 || page?.next_cursor) && <nav aria-label="申辦案件分頁">
      <button type="button" disabled={cursors.length === 1} onClick={() => setPosition({ view, cursors: cursors.slice(0, -1) })}>上一頁</button>
      <button type="button" disabled={!page?.next_cursor} onClick={() => page?.next_cursor && setPosition({ view, cursors: [...cursors, page.next_cursor] })}>下一頁</button>
    </nav>}
    <button type="button" className="worklist-reload" onClick={reload}>重新載入清單</button>
  </section>;
}
