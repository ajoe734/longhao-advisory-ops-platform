import type { Comparison, Topic } from "./api";
import { topicLabels } from "./view";

const order = Object.keys(topicLabels) as Topic[];

/** Figures, direction, source, risk and conclusion come first. Plain wording follows. */
export function Difference({ comparison }: { comparison: Comparison | null }) {
  if (!comparison) return <p>目前沒有可比較的文件。</p>;
  const { signal } = comparison;
  const found = order.filter((topic) => signal?.topics.includes(topic) || comparison.lines.some((row) => row.topics?.includes(topic)));
  const lines = [...comparison.lines].sort((a, b) => Number(!a.topics?.length) - Number(!b.topics?.length));
  return <>
    {found.length > 0 && <p><strong>重要變更：</strong>{found.map((topic) => topicLabels[topic]).join("、")}。請逐項核對，標示只是提示。</p>}
    {signal?.changed && <section>
      <h4>對客訊號有變更</h4>
      <dl className="research-facts"><dt>變更前</dt><dd>{signal.before ?? "無"}</dd><dt>變更後</dt><dd>{signal.after}</dd></dl>
    </section>}
    {!comparison.change_count ? <p>文字內容無差異。</p> : <>
      <p>共 {comparison.change_count} 列有變更{comparison.truncated && "，顯示前 200 列"}。</p>
      <div className="research-diff">
        <table className="data">
          <thead><tr><th scope="col">變更前</th><th scope="col">變更後</th><th scope="col">檢查提示</th></tr></thead>
          <tbody>{lines.map((row) => <tr key={`${row.before_line}:${row.after_line}`}>
            <td>{row.before_line === null ? "—" : `${row.before_line}：${row.before}`}</td>
            <td>{row.after_line === null ? "—" : `${row.after_line}：${row.after}`}</td>
            <td>{row.classification === "table" ? "表格" : "文字"}{row.changed_numbers && " · 數值有變"}
              {row.topics?.filter((topic) => topic !== "figure").map((topic) => ` · ${topicLabels[topic]}`)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      {lines.some((row) => row.classification === "table") && <p>表格與圖表須開啟原檔人工對照。</p>}
    </>}
  </>;
}
