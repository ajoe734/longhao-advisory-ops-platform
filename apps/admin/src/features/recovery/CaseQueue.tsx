import { useCallback, useState, type ReactNode } from "react";
import { StatePanel } from "../../shell/states";
import { RecoveryProblem } from "./api";
import { time, useRecoveryData } from "./view";

type Inbox<Row> = { items: Row[]; unreadable: number };

/** Read a governance inventory. A malformed or partial reply is an error, never an empty queue. */
export async function readInbox<T extends { items: unknown[] }>(fetcher: typeof fetch, path: string, signal: AbortSignal) {
  const response = await fetcher("/api/v1/operations/" + path, { signal, cache: "no-store" });
  const body = await response.json().catch(() => null) as (T & { code?: string; correlation_id?: string }) | null;
  if (!response.ok) {
    throw new RecoveryProblem(response.status, String(body?.code ?? ""),
      response.headers.get("X-Correlation-Id") ?? body?.correlation_id);
  }
  if (response.status !== 200 || !Array.isArray(body?.items)) throw new Error("INVALID_CASE_LIST");
  return body as T;
}

/** The left list of S21.2 and S21.3. Choosing a row only fills in and reads that case. */
export function CaseQueue<Row>({ fetcher, path, title, revision, selected, disabled, id, label, detail, choose }: {
  fetcher: typeof fetch; path: string; title: string; revision: unknown; selected: string; disabled: boolean;
  id: (row: Row) => string; label: (row: Row) => string; detail: (row: Row) => ReactNode; choose: (row: Row) => void;
}) {
  const [attempt, setAttempt] = useState(0);
  const load = useCallback(async (signal: AbortSignal) => {
    const page = await readInbox<Inbox<Row>>(fetcher, path, signal);
    if (!Number.isSafeInteger(page.unreadable) || page.unreadable < 0) throw new Error("INVALID_CASE_LIST");
    return { page, at: time(new Date().toISOString()) };
    // A new revision means a command was recorded, so the queue must be read again.
  }, [fetcher, path, attempt, revision]);
  const data = useRecoveryData(load);
  const retry = () => setAttempt(value => value + 1);
  if (data.kind === "loading") return <p role="status">載入{title}中…</p>;
  if (data.kind === "error") {
    const problem = data.error instanceof RecoveryProblem ? data.error : null;
    const reference = problem?.correlation ?? "未提供";
    return problem?.status === 401 || problem?.status === 403
      ? <StatePanel kind="denied" title={"此身分沒有可查的" + title} reference={reference} />
      : <StatePanel kind="failed" title={title + "無法載入"} reference={reference} retry={retry} />;
  }
  const { page, at } = data.value;
  return <section aria-label={title} className="work-items">
    <h3>{title}（{page.items.length} 件）</h3>
    <p>資料更新 {at} <button type="button" onClick={retry}>更新清單</button></p>
    {page.unreadable > 0 && <p role="alert">另有 {page.unreadable} 件目前無法讀取，請稍後更新或以案號查詢。</p>}
    {!page.items.length && !page.unreadable && <p role="status">目前沒有案件。</p>}
    {page.items.map(row => {
      const uid = id(row);
      return <button type="button" className="recovery-link" key={uid} disabled={disabled}
        aria-current={uid === selected || undefined} onClick={() => choose(row)}>
        {label(row)}<small>{detail(row)}</small><small>{uid}</small>
      </button>;
    })}
  </section>;
}
