import { useEffect, useState } from "react";
import { type AuditApi, type Plan, type SourcePage, outcomes } from "./api";
import { Action, Choice, Note, field } from "./forms";

export function SourceSelection({ api, base, plan, onSave }: { api: AuditApi; base: string; plan: Plan; onSave: (plan: Plan) => void }) {
  const [source, setSource] = useState<SourcePage>();
  const [error, setError] = useState("");
  const [cursor, setCursor] = useState("");
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : "";
    api.get<SourcePage>(`${base}/source-events${query}`, controller.signal).then((page) => {
      if (controller.signal.aborted) return;
      setSource(page);
    }, (failure: unknown) => {
      if (controller.signal.aborted) return;
      setError(failure instanceof Error && failure.message ? failure.message : "來源事件暫時無法載入。");
    });
    return () => controller.abort();
  }, [api, base, cursor, tick]);
  const next = (value: string) => { setSource(undefined); setError(""); setCursor(value); setTick((now) => now + 1); };
  const selectable = (source?.items ?? []).filter((row) => !plan.samples.some((sample) => sample.source.id === row.id));
  return <div>
    <h4>核定範圍內的來源事件</h4>
    <p>可選事件按頁顯示。母體是否齊全，須由系統核對來源證明。</p>
    {error ? <p role="alert">{error} <button type="button" onClick={() => next(cursor)}>重新載入來源</button></p> :
      !source ? <p role="status">載入來源中…</p> :
      selectable.length === 0 && <p>此頁沒有尚未選取的事件。</p>}
    {selectable.length > 0 && <Action
      label="選樣並保存取證工時" version={plan.version}
      onSaved={onSave} submit={(form, key) => api.post<Plan>(`${base}/samples`, {
        source_event_id: field(form, "source"), selection_reason: field(form, "reason"),
        collection_minutes: Number(field(form, "minutes")),
      }, key, plan.version)}>
      <Choice name="source" label="選取原始事件" options={Object.fromEntries(selectable.map((row) =>
        [row.id, `${row.action} · ${outcomes[row.outcome] ?? "結果未知"} · ${row.occurred_at} · ${row.aggregate_id}`]))} />
      <Note name="reason" label="選樣依據" max={1000} />
      <label>實際取證工時（分鐘）<input type="number" name="minutes" min={1} max={1440} required /></label>
    </Action>}
    {cursor && <button type="button" onClick={() => next("")}>回第一頁來源</button>}
    {source?.next_cursor && <button type="button" onClick={() => next(source.next_cursor!)}>下一頁來源</button>}
  </div>;
}
