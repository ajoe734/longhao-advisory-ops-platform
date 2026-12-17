import { useDraft } from "../shell/drafts";
import { StatePanel } from "../shell/states";
import { useId, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { navigate, type DevIdentity } from "../shell/runtime";

export interface ScreenProps {
  path: string;
  search?: string;
  template: string;
  fetcher: typeof fetch;
  identity: DevIdentity | null;
}

export type Screen = (props: ScreenProps) => ReactNode;

/** Detail screens reached without an id: look one up instead of showing an empty page. */
export function IdLookup({ label, base, hint }: { label: string; base: string; hint?: string }) {
  const [value, setValue] = useDraft(base);
  const fieldId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [emptyAttempts, setEmptyAttempts] = useState(0);
  const empty = emptyAttempts > 0;
  const errorId = useId();
  useLayoutEffect(() => {
    if (!emptyAttempts) return;
    input.current?.focus({ preventScroll: true });
    document.getElementById(errorId)?.scrollIntoView?.({ block: "center" });
  }, [emptyAttempts, errorId]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!value.trim()) return setEmptyAttempts(count => count + 1);
    setValue("");
    navigate(`${base}/${encodeURIComponent(value.trim())}`);
  };
  return (
    <section className="panel">
      <h3>輸入{label}</h3>
      {hint && <p>{hint}</p>}
      {empty && <StatePanel kind="invalid" issues={[{ id: fieldId, message: `請輸入${label}` }]} />}
      <form onSubmit={submit} className="lookup">
        <label>{label}
          <input id={fieldId} ref={input} value={value} placeholder="UUID" aria-invalid={empty} aria-describedby={empty ? errorId : undefined}
            onChange={(event) => { setValue(event.target.value); setEmptyAttempts(0); }} />
        </label>
        <button type="submit">開啟</button>
      </form>
      {empty && <p id={errorId} role="alert" className="action-error">請輸入{label}。</p>}
    </section>
  );
}

export function ApiGap({ children }: { children: ReactNode }) {
  return <p className="api-gap" role="note">API 缺口：{children}</p>;
}

export function ActionError({ error }: { error: string | null }) {
  return error ? <p role="alert" className="action-error">操作失敗：{error}</p> : null;
}

export function describe(error: unknown): string {
  if (error && typeof error === "object" && "problem" in error) {
    const problem = (error as { problem: { code?: string; detail?: string; correlation_id?: string } }).problem;
    return `${problem.code ?? "error"}${problem.detail ? `：${problem.detail}` : ""}${problem.correlation_id ? `（${problem.correlation_id}）` : ""}`;
  }
  return error instanceof Error ? error.message : String(error);
}

/**
 * Retains opaque server cursors so an operator can return to a prior page
 * without deriving one from a row ID. APIs with an `as_of` parameter pass the
 * snapshot back into `next`; M07 report versions simply omit it.
 */
export function useCursorPagination() {
  const [cursorTrail, setCursorTrail] = useState<{ cursor?: string; asOf?: string }[]>([{}]);
  const current = cursorTrail[cursorTrail.length - 1]!;
  return {
    cursor: current.cursor,
    asOf: current.asOf,
    pageNumber: cursorTrail.length,
    canGoPrevious: cursorTrail.length > 1,
    next: (cursor: string, asOf?: string) => setCursorTrail((trail) => {
      const previous = trail[trail.length - 1]!;
      const snapshotAsOf = asOf ?? previous.asOf;
      const stableTrail = snapshotAsOf && previous.asOf !== snapshotAsOf
        ? [...trail.slice(0, -1), { ...previous, asOf: snapshotAsOf }]
        : trail;
      return [...stableTrail, { cursor, asOf: snapshotAsOf }];
    }),
    previous: () => setCursorTrail((trail) => trail.length > 1 ? trail.slice(0, -1) : trail),
    reset: () => setCursorTrail([{}]),
  };
}
