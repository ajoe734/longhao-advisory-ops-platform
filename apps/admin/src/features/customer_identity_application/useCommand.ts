import { useEffect, useRef, useState } from "react";
import { idempotencyKey } from "../../shell/runtime";
import { M01ApiError } from "./api";

export type Attempt =
  | { kind: "idle" | "sending" | "stale" }
  | { kind: "failed"; code: string; detail: string; reference: string }
  | { kind: "unknown"; request: string; sent: string };

/**
 * One command at a time. A lost reply is neither a failure nor a success: the
 * same content keeps its key, so asking again can only return the first result.
 */
export function useCommand(operation: string, onDone: () => void) {
  const [attempt, setAttempt] = useState<Attempt>({ kind: "idle" });
  const keys = useRef(new Map<string, string>());
  const busy = useRef(false);
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);
  const run = async (body: unknown, send: (key: string) => Promise<unknown>) => {
    if (busy.current) return false;
    busy.current = true;
    const content = JSON.stringify(body);
    const key = keys.current.get(content) ?? idempotencyKey(operation);
    keys.current.set(content, key);
    const sent = new Date().toISOString();
    setAttempt({ kind: "sending" });
    try {
      await send(key);
      keys.current.delete(content);
      if (active.current) {
        setAttempt({ kind: "idle" });
        onDone();
      }
      return true;
    } catch (error) {
      const problem = error instanceof M01ApiError ? error.problem : null;
      if (!problem || problem.status >= 500 || problem.status === 408) {
        if (active.current) setAttempt({ kind: "unknown", request: key, sent });
        return false;
      }
      keys.current.delete(content);
      if (active.current) setAttempt(problem.status === 412 ? { kind: "stale" }
        : { kind: "failed", code: problem.code, detail: problem.detail, reference: problem.correlation_id });
      return false;
    } finally {
      busy.current = false;
    }
  };
  return { attempt, run, reset: () => setAttempt({ kind: "idle" }) };
}
