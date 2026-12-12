import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { idempotencyKey } from "../../shell/runtime";
import type { Decision, Evidence } from "./api";

// Preserve the request and uploaded evidence after a transient error. Changing the
// input or reloading a fresher CAS version starts a distinct operation.
export function ActionForm({ label, submit, complete, disabled, children }: {
  label: string; submit: (data: FormData, key: string) => Promise<() => Promise<void>>;
  complete: string; disabled?: boolean; children?: ReactNode;
}) {
  const attempt = useRef<{ fingerprint: string; command: Promise<() => Promise<void>> } | null>(null);
  const busy = useRef(false);
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string }>();
  const run = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy.current) return;
    busy.current = true;
    setPending(true);
    setResult(undefined);
    const element = event.currentTarget;
    const data = new FormData(element);
    const fingerprint = JSON.stringify(Array.from(data.entries()));
    try {
      if (attempt.current?.fingerprint !== fingerprint) {
        attempt.current = { fingerprint, command: submit(data, idempotencyKey("uc18")).catch((error: unknown) => {
          attempt.current = null;
          throw error;
        }) };
      }
      const command = await attempt.current.command;
      await command();
      element.reset();
      attempt.current = null;
      setResult({ ok: true, text: complete });
    } catch (error) {
      setResult({ ok: false, text: error instanceof Error ? error.message : "操作未完成，請重讀並核對紀錄。" });
    } finally {
      busy.current = false;
      setPending(false);
    }
  };
  return <form onSubmit={run} className="compliance-form">
    <fieldset disabled={pending || disabled}>{children}<button type="submit">{pending ? "處理中…" : label}</button></fieldset>
    {result && <p role={result.ok ? "status" : "alert"}>{result.text}</p>}
  </form>;
}
export function value(data: FormData, key: string): string {
  return String(data.get(key) ?? "").trim();
}
export function Text({ name, label, initial, maxLength = 160 }: { name: string; label: string; initial?: string; maxLength?: number }) {
  return <label>{label}<input name={name} required maxLength={maxLength} defaultValue={initial} /></label>;
}
export function Notes({ name, label, initial, maxLength = 2000, required = true }: {
  name: string; label: string; initial?: string; maxLength?: number; required?: boolean;
}) {
  return <label>{label}<textarea name={name} required={required} maxLength={maxLength} defaultValue={initial} rows={3} /></label>;
}
export function Choices({ name, label, options, initial }: {
  name: string; label: string; options: Record<string, string>; initial?: string;
}) {
  return <label>{label}<select name={name} defaultValue={initial}>
    {Object.entries(options).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
  </select></label>;
}
export function Asset({ evidence }: { evidence: Evidence }) {
  return <>{evidence.label}（<code>{evidence.asset_id}</code>，SHA-256 <code>{evidence.sha256}</code>）</>;
}
export function DecisionRecord({ decision }: { decision: Decision }) {
  const labels = { approve: "核准", return: "退修", withdraw: "撤回" };
  return <p>{labels[decision.decision]} · {decision.at} · {decision.actor_id}<br />
    {decision.reason}<br /><Asset evidence={decision.evidence} /></p>;
}
