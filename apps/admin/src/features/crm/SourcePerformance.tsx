import { useEffect, useState } from "react";
import { label, percent, short, time } from "./sourceLabels";
import { SOURCE_NAMES, SOURCES, useSourceQuery, type Kpi, type Source, type SourceKpi } from "./sourceApi";
import { SourceError, SourceTabs, useSourceSelection } from "./SourceWorkbench";

function KpiCells({ row }: { row: Kpi }) {
  return <>
    <td>{row.assigned}（{row.immature} 未成熟）</td>
    <td>{row.sample}／{row.denominator}{row.sample < row.minimum_sample && <small>・樣本不足（至少 {row.minimum_sample}）</small>}</td>
    <td>{row.successes}・{percent(row.success_rate)}</td><td>{row.valid_demand}・{percent(row.demand_rate)}</td>
    <td>{time(row.assigned_from)} ～ {time(row.assigned_through)}</td>
  </>;
}

type Cohort = SourceKpi["cohorts"][number];
const amount = (value: string, currency: string) => Number(value).toLocaleString("zh-TW", { style: "currency", currency });
const countOf = (row: Cohort, ...names: string[]) => (row.outcomes ?? []).filter((item) => names.includes(item.outcome)).reduce((sum, item) => sum + item.count, 0);

/** One state per batch. An immature or small one is described, never ranked. */
function CohortState({ row }: { row: Cohort }) {
  if (row.immature > 0) return <p role="status" className="m10-notice">尚未成熟：{row.immature} 筆仍在觀察期，預計成熟日 {row.matures_through ? time(row.matures_through) : "待確認"}。可看進度，不排名最終成功率。</p>;
  if (row.sample < row.minimum_sample) return <p role="status" className="m10-notice">樣本不足：{row.sample} 筆，至少 {row.minimum_sample} 筆才計算。不可直接排名，只看描述值。拆分建議：依客群逐案檢視並延長觀察期。</p>;
  return <p role="status">正常成熟批次・{time(row.assigned_from)} ～ {time(row.assigned_through)} 指派，可比較與下鑽。</p>;
}

/** Where a shortfall sits. Counts point to the cases to read; they are not a score of a person. */
function Differences({ row, screening }: { row: Cohort; screening: SourceKpi["screening"] }) {
  const reasons = screening.filter((item) => item.rule_number === row.rule_number && item.month === row.month && item.segment === row.segment)
    .flatMap((item) => item.reasons);
  const excluded = (...names: string[]) => reasons.filter((item) => names.includes(item.reason)).reduce((sum, item) => sum + item.count, 0);
  const rows: [string, number, string][] = [
    ["名單不準（無需求、不適合、分類更正）", countOf(row, "no_new_service_need", "unsuitable", "reclassified"), "規則負責人"],
    ["業務未執行（未聯絡）", countOf(row, "uncontacted"), "業務主管"],
    ["客戶拒絕（價格或其他原因，須逐案核對）", countOf(row, "declined", "declined_service_kept"), "服務方案負責人"],
    ["服務量能不足", excluded("capacity_insufficient", "capacity_unknown"), "服務主管"],
    ["資料缺漏", excluded("data_required", "demand_confirmation_required", "contract_dates_conflict"), "來源資料負責人"],
  ];
  return <div className="m10-table-scroll"><table><caption>差異來源與負責人</caption>
    <thead><tr><th scope="col">差異來源</th><th scope="col">筆數</th><th scope="col">負責人</th></tr></thead>
    <tbody>{rows.map(([name, count, owner]) => <tr key={name}><th scope="row">{name}</th><td>{count}</td><td>{owner}</td></tr>)}</tbody></table>
    <p>可行動的差異請於本頁「經營分析」提出改善工作並指定負責人。不以總分自動獎懲。</p></div>;
}

function Money({ row }: { row: Cohort }) {
  const money = row.realized;
  if (!money) return <p role="status">此批次的收入與成本不可計算，不以零代替。</p>;
  return <dl className="m10-source-facts" aria-label="批次收入與成本">
    <dt>實收</dt><dd>{amount(money.collected, money.currency)}</dd>
    <dt>已認列收入</dt><dd>{amount(money.recognized, money.currency)}</dd>
    <dt>已退款</dt><dd>{amount(money.refunded, money.currency)}</dd>
    <dt>履約及取得成本</dt><dd>{money.cost === null ? "未入帳，待財會結算" : amount(money.cost, money.currency)}</dd>
    <dt>實際貢獻</dt><dd>{money.contribution === null ? "暫估，成本結算前不可計算" : amount(money.contribution, money.currency)}</dd>
    <dt>事前預期</dt><dd>待核定（TBD），僅能試算，不能計算達成差</dd>
    <dt>客戶投資結果</dt><dd>未知。沒有授權實績來源，不以模型或投組報酬代替</dd>
  </dl>;
}

function SourceReport({ fetcher, source, canDrill, rule }: { fetcher: typeof fetch; source: Source; canDrill: boolean; rule: number | null }) {
  const { result, reload } = useSourceQuery<SourceKpi>(fetcher, `/crm/sources/${source}/cohorts`);
  if (result.state === "loading") return <p role="status">載入成熟 cohort 中…</p>;
  if (result.state === "error") return <SourceError error={result.error} reload={reload} />;
  const data = result.data;
  const cohorts = data.cohorts.filter((row) => rule === null || row.rule_number === rule);
  const screening = data.screening.filter((row) => rule === null || row.rule_number === rule);
  return <>
    {rule !== null && <p role="status">只顯示規則 v{rule} 的原批次。<a href="#/crm/funnel">顯示全部版本</a></p>}
    <p role="status">{SOURCE_NAMES[source]}・{time(data.as_of)} 更新（台北）
      {data.data_state === "synthetic" && "・合成資料"}</p>
    <p>分母為指派時符合規則且已過觀察期的有效機會。分子採觀察期內經核決的有效轉換或有證據的客戶需求。</p>
    {cohorts.length === 0 && <p>{rule === null ? "此來源" : `規則 v${rule} `}尚無已分派 cohort，成功率不可計算。</p>}
    {cohorts.map((row) => <section className="m10-panel" key={JSON.stringify([row.offer, row.rule_number, row.month, row.segment, row.campaign])}>
      <h3>{row.offer}・v{row.rule_number}・{row.month}</h3>
      <p>{row.segment}／{row.campaign}・{row.maturity_days} 天觀察期</p>
      <CohortState row={row} />
      {row.original_denominator !== undefined && <p>原分母 {row.original_denominator}・更正排除 {row.original_denominator - row.denominator}・有效分母 {row.denominator}
        ・成功 {row.successes}・退款調整 {row.refund_adjustments}・淨成功 {row.net_successes}</p>}
      <div className="m10-table-scroll"><table>
        <thead><tr><th scope="col">業務</th><th scope="col">指派數</th><th scope="col">樣本／分母</th>
          <th scope="col">成功數／率</th><th scope="col">有效需求數／率</th><th scope="col">指派時間</th></tr></thead>
        <tbody>
          <tr><th scope="row">來源整體</th><KpiCells row={row} /></tr>
          {row.salespeople.map((person) => <tr key={person.owner_id}><th scope="row">{person.owner_id.slice(0, 8)}</th><KpiCells row={person} /></tr>)}
        </tbody>
      </table></div>
      {row.outcomes && <section aria-label="整批結果分布"><h4>整批結果分布</h4>
        <ul>{row.outcomes.map((item) => <li key={item.outcome}>{label(item.outcome)} {item.count} 筆</li>)}
          {(row.unreported_outcomes ?? []).map((name) => <li key={name}>{label(name)}：沒有資料來源，無法判定</li>)}</ul></section>}
      {canDrill && <><Money row={row} /><Differences row={row} screening={data.screening} /></>}
      {row.opportunity_ids.length > 0 && <details>
        <summary>下鑽 {row.opportunity_ids.length} 筆機會</summary>
        {row.cases?.length ? <div className="m10-table-scroll"><table><caption>整批名單，含未聯絡、拒絕、退款與流失</caption>
          <thead><tr><th scope="col">機會</th><th scope="col">原承辦</th><th scope="col">結果</th><th scope="col">原服務</th><th scope="col">成熟</th></tr></thead>
          <tbody>{row.cases.map((item) => <tr key={item.opportunity_id}><td><a href={`#/crm/opportunities/${item.opportunity_id}`}>{short(item.opportunity_id)}</a></td>
            <td>{short(item.owner_id)}</td><td>{label(item.outcome)}</td>
            <td>{item.original_service_active === null ? "無原服務" : item.original_service_active ? "有效" : "已中止"}</td><td>{item.mature ? "已成熟" : "未成熟"}</td></tr>)}</tbody></table></div>
          : <ul>{row.opportunity_ids.map((id) => <li key={id}><a href={`#/crm/opportunities/${id}`}>{id.slice(0, 8)}</a></li>)}</ul>}
      </details>}
    </section>)}
    <section className="m10-panel">
      <h3>篩選品質</h3>
      {screening.length === 0 ? <p>{rule === null ? "此來源" : `規則 v${rule} `}尚無已評估候選。</p> : <div className="m10-table-scroll"><table>
        <thead><tr><th scope="col">版本</th><th scope="col">方案／期間／客群</th><th scope="col">排除／已評估</th>
          <th scope="col">排除率</th><th scope="col">原因</th></tr></thead>
        <tbody>{screening.map((row) => <tr key={JSON.stringify([row.offer, row.rule_number, row.month, row.segment, row.campaign])}>
          <td>v{row.rule_number}</td><td>{row.offer}／{row.month}／{row.segment}／{row.campaign}</td>
          <td>{row.excluded}／{row.sample}</td><td>{percent(row.exclusion_rate)}</td>
          <td>{row.reasons.map((reason) => `${label(reason.reason)} ${reason.count} 筆`).join("、") || "—"}</td>
        </tr>)}</tbody>
      </table></div>}
      {canDrill && <a href="#/crm/worklists">抽查命中與排除樣本，或提出規則修訂</a>}
    </section>
    {canDrill && <section className="m10-panel">
      <h3>規則版本比較</h3>
      {data.comparisons.length === 0 ? <p>目前缺少相同方案、月份、客群、活動與觀察期的成熟比較樣本。</p>
        : <ul>{data.comparisons.map((item) =>
          <li key={JSON.stringify(item)}>{item.offer}／{item.month}／{item.segment}／{item.campaign}　
            v{item.baseline_number} → v{item.current_number}　
            {item.review_required ? "全體可比業務成功率下降，待檢討規則" : "未觀察到全體可比業務同步下降"}</li>)}</ul>}
      <p>若所有業務同步變差，先核對來源、價格、季節與服務容量，不直接歸責個人。</p>
      {(data.comparison_limits?.length ?? 0) > 0 && <section role="status" className="m10-notice" aria-label="比較限制"><h4>多重變動，不可直接歸因</h4>
        <ul>{data.comparison_limits!.map((item) => <li key={JSON.stringify(item)}>v{item.baseline_number} → v{item.current_number}・{item.month}：
          {item.changed.map((name) => `${label(name)} ${item.before[name]} → ${item.after[name]}`).join("；")}</li>)}</ul>
        <p>只標示描述差異。調整為可比設計後，才據以擴大新版。</p></section>}
    </section>}
  </>;
}

/** All sources side by side. Counts add up; success rates of different sources never do. */
function AllSources({ fetcher }: { fetcher: typeof fetch }) {
  return <section className="m10-panel"><h3>不同來源合計</h3>
    <p>總收入可以合計，成功率只按來源分列。不以混合轉換率比較業務能力。</p>
    <div className="m10-table-scroll"><table><thead><tr><th scope="col">來源</th><th scope="col">指派數</th><th scope="col">有效分母</th>
      <th scope="col">淨成功</th><th scope="col">實收</th><th scope="col">已認列收入</th><th scope="col">成功率</th></tr></thead>
      <SourceRows fetcher={fetcher} /></table></div></section>;
}

function SourceRows({ fetcher }: { fetcher: typeof fetch }) {
  const [loaded, setLoaded] = useState<Partial<Record<Source, SourceKpi | null>>>({});
  const rows = SOURCES.filter((source) => source !== "S06");
  const batches = rows.flatMap((source) => loaded[source]?.cohorts ?? []);
  const complete = rows.every((source) => loaded[source]);
  const total = (name: "collected" | "recognized") => batches.reduce((sum, row) => sum + Number(row.realized?.[name] ?? 0), 0);
  const currencies = new Set(batches.flatMap((row) => row.realized ? [row.realized.currency] : []));
  const money = (name: "collected" | "recognized") => !complete || currencies.size > 1 ? "不可計算" : amount(String(total(name)), [...currencies][0] ?? "TWD");
  return <tbody>{rows.map((source) => <SourceRow key={source} fetcher={fetcher} source={source}
      done={(data) => setLoaded((old) => old[source] === data ? old : { ...old, [source]: data })} />)}
    <tr><th scope="row">合計</th><td>{complete ? batches.reduce((sum, row) => sum + row.assigned, 0) : "不可計算"}</td>
      <td>{complete ? batches.reduce((sum, row) => sum + row.denominator, 0) : "不可計算"}</td>
      <td>{complete ? batches.reduce((sum, row) => sum + (row.net_successes ?? 0), 0) : "不可計算"}</td>
      <td>{money("collected")}</td><td>{money("recognized")}</td><td>不合計，請看各來源</td></tr></tbody>;
}

function SourceRow({ fetcher, source, done }: { fetcher: typeof fetch; source: Source; done: (data: SourceKpi | null) => void }) {
  const { result, reload } = useSourceQuery<SourceKpi>(fetcher, `/crm/sources/${source}/cohorts`);
  const data = result.state === "ready" ? result.data : null;
  useEffect(() => { if (result.state !== "loading") done(data); }, [result.state, data]);
  const name = <th scope="row">{source} {SOURCE_NAMES[source]}</th>;
  if (result.state === "loading") return <tr>{name}<td colSpan={6}>載入中…</td></tr>;
  if (!data) return <tr>{name}<td colSpan={6} role="alert">讀取失敗，合計不可計算 <button type="button" onClick={reload}>重新載入</button></td></tr>;
  const sum = (read: (row: Cohort) => number) => data.cohorts.reduce((total, row) => total + read(row), 0);
  return <tr>{name}<td>{sum((row) => row.assigned)}</td><td>{sum((row) => row.denominator)}</td><td>{sum((row) => row.net_successes ?? 0)}</td>
    <td>{sum((row) => Number(row.realized?.collected ?? 0)).toLocaleString("zh-TW")}</td><td>{sum((row) => Number(row.realized?.recognized ?? 0)).toLocaleString("zh-TW")}</td>
    <td>{data.cohorts.length === 1 ? percent(data.cohorts[0]!.success_rate) : data.cohorts.length ? "依批次分列" : "尚無批次"}</td></tr>;
}

export function SourcePerformance({ fetcher, canDrill, search }: { fetcher: typeof fetch; canDrill: boolean; search?: string }) {
  const asked = new URLSearchParams(search);
  const [all, setAll] = useState(false);
  const { source, select } = useSourceSelection(asked.get("source"));
  const rule = asked.get("source") === source ? Number(asked.get("rule")) || null : null;
  return <section className="m10-stack" aria-label="原型 07 業務績效與篩選品質">
    <h2>業務績效與篩選品質</h2>
    {canDrill && <label><span><input type="checkbox" checked={all} onChange={(event) => setAll(event.target.checked)} /> 顯示不同來源合計</span></label>}
    {all && canDrill && <AllSources fetcher={fetcher} />}
    <SourceTabs source={source} select={select} />
    <SourceReport key={source} fetcher={fetcher} source={source} canDrill={canDrill} rule={rule} />
  </section>;
}
