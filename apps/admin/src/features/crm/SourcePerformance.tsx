import { label, percent, time } from "./sourceLabels";
import { SOURCE_NAMES, useSourceQuery, type Kpi, type Source, type SourceKpi } from "./sourceApi";
import { SourceError, SourceTabs, useSourceSelection } from "./SourceWorkbench";

function KpiCells({ row }: { row: Kpi }) {
  return <>
    <td>{row.assigned}（{row.immature} 未成熟）</td>
    <td>{row.sample}／{row.denominator}{row.sample < row.minimum_sample && <small>・樣本不足（至少 {row.minimum_sample}）</small>}</td>
    <td>{row.successes}・{percent(row.success_rate)}</td><td>{row.valid_demand}・{percent(row.demand_rate)}</td>
    <td>{time(row.assigned_from)} ～ {time(row.assigned_through)}</td>
  </>;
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
      <div className="m10-table-scroll"><table>
        <thead><tr><th scope="col">業務</th><th scope="col">指派數</th><th scope="col">樣本／分母</th>
          <th scope="col">成功數／率</th><th scope="col">有效需求數／率</th><th scope="col">指派時間</th></tr></thead>
        <tbody>
          <tr><th scope="row">來源整體</th><KpiCells row={row} /></tr>
          {row.salespeople.map((person) => <tr key={person.owner_id}><th scope="row">{person.owner_id.slice(0, 8)}</th><KpiCells row={person} /></tr>)}
        </tbody>
      </table></div>
      {row.opportunity_ids.length > 0 && <details>
        <summary>下鑽 {row.opportunity_ids.length} 筆機會</summary>
        <ul>{row.opportunity_ids.map((id) => <li key={id}><a href={`#/crm/opportunities/${id}`}>{id.slice(0, 8)}</a></li>)}</ul>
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
      {canDrill && <a href="#/crm/worklists">查看來源規則與候選</a>}
    </section>
    {canDrill && <section className="m10-panel">
      <h3>規則版本比較</h3>
      {data.comparisons.length === 0 ? <p>目前缺少相同方案、月份、客群、活動與觀察期的成熟比較樣本。</p>
        : <ul>{data.comparisons.map((item) =>
          <li key={JSON.stringify(item)}>{item.offer}／{item.month}／{item.segment}／{item.campaign}　
            v{item.baseline_number} → v{item.current_number}　
            {item.review_required ? "全體可比業務成功率下降，待檢討規則" : "未觀察到全體可比業務同步下降"}</li>)}</ul>}
    </section>}
  </>;
}

export function SourcePerformance({ fetcher, canDrill, search }: { fetcher: typeof fetch; canDrill: boolean; search?: string }) {
  const asked = new URLSearchParams(search);
  const { source, select } = useSourceSelection(asked.get("source"));
  const rule = asked.get("source") === source ? Number(asked.get("rule")) || null : null;
  return <section className="m10-stack" aria-label="原型 07 業務績效與篩選品質">
    <h2>業務績效與篩選品質</h2>
    <SourceTabs source={source} select={select} />
    <SourceReport key={source} fetcher={fetcher} source={source} canDrill={canDrill} rule={rule} />
  </section>;
}
