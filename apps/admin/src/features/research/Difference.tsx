import type { Comparison, Topic } from "./api";
import { topicLabels } from "./view";

const order = Object.keys(topicLabels) as Topic[];

/** A signal row names its channel. It has no line in the file. */
function shown(part: Comparison["lines"][number]["part"], line: number | null, text: string | null) {
  if (line === null) return "—";
  return part === "signal" ? text : `${line}：${text}`;
}

/** Figures, direction, source, risk and conclusion come first. Plain wording follows. */
export function Difference({ comparison }: { comparison: Comparison | null }) {
  if (!comparison) return <p>目前沒有可比較的文件。</p>;
  const found = order.filter((topic) => comparison.lines.some((row) => row.topics?.includes(topic)));
  // The client signal first, then lines with a flagged change. The sort is stable.
  const rank = (row: Comparison["lines"][number]) => row.part === "signal" ? 0 : row.topics?.length ? 1 : 2;
  const lines = [...comparison.lines].sort((a, b) => rank(a) - rank(b));
  return <>
    {found.length > 0 && <p><strong>重要變更：</strong>{found.map((topic) => topicLabels[topic]).join("、")}。請逐項核對，標示只是提示。</p>}
    {lines[0]?.part === "signal" && <p><strong>對客訊號有變更</strong>，列在最前面。</p>}
    {!comparison.change_count ? <p>文字內容與對客訊號無差異。</p> : <>
      <p>共 {comparison.change_count} 列有變更{comparison.truncated && "，顯示前 200 列"}。</p>
      <div className="research-diff">
        <table className="data">
          <thead><tr><th scope="col">變更前</th><th scope="col">變更後</th><th scope="col">檢查提示</th></tr></thead>
          <tbody>{lines.map((row) => <tr key={`${row.before_line}:${row.after_line}`}>
            <td>{shown(row.part, row.before_line, row.before)}</td>
            <td>{shown(row.part, row.after_line, row.after)}</td>
            <td>{row.classification === "table" ? "表格" : "文字"}{row.changed_numbers && " · 數值有變"}
              {row.topics?.filter((topic) => topic !== "figure").map((topic) => ` · ${topicLabels[topic]}`)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      {lines.some((row) => row.classification === "table") && <p>表格與圖表須開啟原檔人工對照。</p>}
    </>}
  </>;
}
