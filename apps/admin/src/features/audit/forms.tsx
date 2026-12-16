import { createContext, useContext, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { idempotencyKey } from "../../shell/runtime";

export function field(form: FormData, name: string) {
  return String(form.get(name) ?? "").trim();
}

export const CommandView = createContext("");

export function Action<T>({ label, version, children, submit, onSaved }: {
  label: string; version?: number; children?: ReactNode;
  submit: (data: FormData, key: string) => Promise<T>;
  onSaved: (result: T) => void;
}) {
  const view = useContext(CommandView);
  const form = useRef<HTMLFormElement>(null);
  const generation = useRef(0);
  // A form can stay mounted across navigation, even back to the same view.
  useLayoutEffect(() => { generation.current++; }, [view, version]);
  const attempt = useRef<{ fingerprint: string; key: string } | undefined>(undefined);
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
    const fingerprint = JSON.stringify([version, [...data.entries()]]);
    if (attempt.current?.fingerprint !== fingerprint) attempt.current = { fingerprint, key: idempotencyKey("uc20") };
    busy.current = true;
    setPending(true);
    setError("");
    try {
      const result = await submit(data, attempt.current.key);
      if (!current()) return;
      onSaved(result);
      attempt.current = undefined;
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

export function Input({ name, label, type = "text", max = 160 }: { name: string; label: string; type?: "text" | "date"; max?: number }) {
  return <label>{label}<input name={name} type={type} maxLength={max} required /></label>;
}

export function Note({ name = "note", label, max = 2000 }: { name?: string; label: string; max?: number }) {
  return <label>{label}<textarea rows={3} name={name} maxLength={max} required /></label>;
}

export function Choice({ name, label, options, defaultValue }: {
  name: string; label: string; options: Record<string, string>; defaultValue?: string;
}) {
  return <label>{label}<select name={name} defaultValue={defaultValue} required>
    {Object.entries(options).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
  </select></label>;
}
