import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";

// The shell replaces the entire in-memory store when the actor changes.
export const Drafts = createContext<Map<string, string> | null>(null);

export function useDraft(key: string) {
  const drafts = useContext(Drafts);
  const [value, setValue] = useState(() => drafts?.get(key) ?? "");
  const edited = useRef(value);

  // A refresh or row switch can unmount a form without changing the URL.
  // Keep the latest edit synchronously so a successful submit can clear it
  // before React processes the reload. Ignore StrictMode's setup/cleanup probe.
  useLayoutEffect(() => {
    let mounted = false;
    queueMicrotask(() => { mounted = true; });
    return () => {
      if (!mounted || !edited.current || !drafts) return;
      if (window.confirm("尚有未送出內容。是否保留草稿以便返回？取消將捨棄草稿。")) {
        drafts.set(key, edited.current);
      } else drafts.delete(key);
    };
  }, [drafts, key]);

  useEffect(() => {
    if (!value) return;
    const unload = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true; };
    window.addEventListener("beforeunload", unload);
    return () => window.removeEventListener("beforeunload", unload);
  }, [value]);

  return [value, (next: string) => {
    edited.current = next;
    drafts?.delete(key);
    setValue(next);
  }] as const;
}
