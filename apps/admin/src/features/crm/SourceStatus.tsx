import type { ReactNode } from "react";
import { StatePanel } from "../../shell/states";
import { M10ApiError } from "./api";
import type { useSourceCommand } from "./sourceApi";
import { label, time } from "./sourceLabels";

/** Read failures of one CRM resource. */
export function SourceError({ error, reload, previous }: { error: unknown; reload: () => void; previous?: { at: string; content: ReactNode } }) {
  const problem = error instanceof M10ApiError ? error.problem : null;
  const reference = problem?.correlation_id ?? "尚未取得";
  if (problem && [401, 403, 404].includes(problem.status)) {
    return <StatePanel kind="denied" title={problem.status === 404 ? "查無此業務機會" : "此資源超出你的授權範圍"} reference={reference} />;
  }
  return <StatePanel kind="failed" title="來源資料載入失敗，候選數不可計算" reference={reference} retry={reload} previous={previous} />;
}

/** The result of the last command: refused, changed by someone else, or not known yet. */
export function CommandStatus({ command, version, onQuery, onReload, differences }: {
  command: ReturnType<typeof useSourceCommand>; version: number | null; onQuery: () => void; onReload?: () => void; differences?: ReactNode;
}) {
  const { unknown, error, sending } = command;
  if (unknown) {
    return <StatePanel kind="unknown" request={`${unknown.label}・第 ${unknown.version} 版`} owner="原送出人"
      sent={time(unknown.sent)} last={sending ? "查詢中" : "尚未查到結果"} query={sending ? undefined : onQuery}
      guidance="查詢沿用原操作編號，伺服器不會重複執行。" />;
  }
  if (!error) return null;
  const { problem } = error;
  if (problem.status === 412) {
    return <StatePanel kind="changed" viewed={String(version ?? "未知")} current={String(problem.current_version ?? "未知")}
      differences={differences ?? <p>重新載入後核對目前內容，再決定是否送出。你填寫的內容仍保留。</p>} reapplyValid={onReload} />;
  }
  if (problem.status === 403) return <StatePanel kind="denied" title={label(problem.code)} reference={problem.correlation_id} />;
  return <p role="alert" className="m10-refused">未執行：{label(problem.code)}{labelMissing(problem.code) && `（${problem.detail}）`}。參考代碼：{problem.correlation_id}</p>;
}

const labelMissing = (code: string) => label(code) === code;
