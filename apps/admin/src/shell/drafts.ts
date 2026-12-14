import { createContext, useContext, useEffect, useState } from "react";

// The shell replaces the entire in-memory store when the actor changes.
export const Drafts = createContext<Map<string, string> | null>(null);

export function useDraft(key: string) {
  const drafts = useContext(Drafts);
  const [value, setValue] = useState(() => drafts?.get(key) ?? "");
  useEffect(() => {
    if (!value) return;
    const leave = () => {
      if (window.confirm("尚有未送出內容。是否保留草稿以便返回？取消將捨棄草稿。")) drafts?.set(key, value);
      else drafts?.delete(key);
    };
    const unload = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true; };
    window.addEventListener("hashchange", leave);
    window.addEventListener("beforeunload", unload);
    return () => {
      window.removeEventListener("hashchange", leave);
      window.removeEventListener("beforeunload", unload);
    };
  }, [value, drafts, key]);
  return [value, (next: string) => { drafts?.delete(key); setValue(next); }] as const;
}
