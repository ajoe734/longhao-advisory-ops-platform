import { createContext, useContext, useLayoutEffect, useRef, useState, useSyncExternalStore, type FormEvent, type ReactNode } from "react";
import type { AuditApi } from "./api";
import type { CommandIntent } from "./CommandAttempts";

export function field(form: FormData, name: string) {
  return String(form.get(name) ?? "").trim();
}

export const CommandView = createContext("");
export const PlanTenant = createContext<string | undefined>(undefined);

export function UnknownCommands({ api, path, nested = false }: { api: AuditApi; path: string; nested?: boolean }) {
  const tenantId = useContext(PlanTenant);
  const unknown = useSyncExternalStore(api.attempts.subscribe, () => api.attempts.unknown(path, tenantId, nested));
  return unknown ? <p data-state="unknown" aria-live="polite">
    {unknown}送出結果未知。請按「重新載入」核對紀錄。重讀無法確認原交易。若仍有操作權限，請以原內容手動重試。
  </p> : null;
}

export function Action<T>({ label, version, scope = "request", children, submit, onSaved }: {
  label: string; version?: number; children?: ReactNode;
  scope?: CommandIntent["scope"];
  submit: (data: FormData, intent: CommandIntent) => Promise<T>;
  onSaved: (result: T) => void;
}) {
  const view = useContext(CommandView);
  const tenantId = useContext(PlanTenant);
  const form = useRef<HTMLFormElement>(null);
  const generation = useRef(0);
  // A form can stay mounted across navigation, even back to the same view.
  useLayoutEffect(() => { generation.current++; }, [view, version]);
  const busy = useRef(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const run = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy.current) return;
    const element = event.currentTarget;
    const started = generation.current;
    const current = () => form.current === element && generation.current === started;
    const data = new FormData(element);
    busy.current = true;
    setPending(true);
    setError("");
    try {
      const result = await submit(data, { label, scope, tenantId });
      if (!current()) return;
      onSaved(result);
      element.reset();
    } catch (failure) {
      if (current()) setError(failure instanceof Error ? failure.message : "作業暫時無法完成，請重讀並核對紀錄。");
    } finally {
      // Keep a retained form locked until its POST settles, even if the user moved on.
      if (form.current === element) {
        busy.current = false;
        setPending(false);
      }
    }
  };
  return <form ref={form} className="audit-form" onSubmit={run}>
    <fieldset disabled={pending}>{children}<button type="submit">{pending ? "處理中…" : label}</button></fieldset>
    {error && <p role="alert">{error}</p>}
  </form>;
}

export function Input({ name, label, type = "text", max = 160, required = true, defaultValue }: {
  name: string; label: string; type?: "text" | "date"; max?: number; required?: boolean; defaultValue?: string;
}) {
  return <label>{label}<input name={name} type={type} maxLength={max} required={required} defaultValue={defaultValue} /></label>;
}

export function Note({ name = "note", label, max = 2000, required = true, defaultValue }: {
  name?: string; label: string; max?: number; required?: boolean; defaultValue?: string;
}) {
  return <label>{label}<textarea rows={3} name={name} maxLength={max} required={required} defaultValue={defaultValue} /></label>;
}

export function Choice({ name, label, options, defaultValue }: {
  name: string; label: string; options: Record<string, string>; defaultValue?: string;
}) {
  return <label>{label}<select name={name} defaultValue={defaultValue} required>
    {Object.entries(options).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
  </select></label>;
}
