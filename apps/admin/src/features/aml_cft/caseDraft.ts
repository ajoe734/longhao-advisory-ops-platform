import { useRef, useState } from "react";
import { useDraft } from "../../shell/drafts";

type Fields = Record<string, string | string[] | undefined>;

const filled = (fields: Fields) => Object.entries(fields).some(([name, value]) => name !== "kind" && !!value?.length);

/**
 * Unsent text and choices of one case, kept in memory for the signed-in person only.
 * Leaving the case asks before keeping them. Evidence is never kept: a selection is
 * only valid for the exact detail response the operator saw.
 */
export function useCaseDraft(key: string) {
  const [saved, save] = useDraft(key);
  const sections = useRef<Record<string, Fields>>(null);
  sections.current ??= saved ? JSON.parse(saved) as Record<string, Fields> : {};
  const held = useRef<Record<string, Fields>>({});
  const set = (section: string, fields?: Fields) => {
    const next = { ...sections.current };
    delete next[section];
    if (fields && filled(fields)) next[section] = fields;
    sections.current = next;
    save(Object.keys(next).length ? JSON.stringify(next) : "");
  };
  return {
    read: (section: string) => sections.current?.[section],
    set,
    // A command being sent is no longer a draft. Only a refusal gives it back.
    send: (section: string) => {
      const fields = sections.current?.[section];
      held.current = fields ? { [section]: fields } : {};
      set(section);
    },
    refused: () => {
      for (const [section, fields] of Object.entries(held.current)) set(section, fields);
      held.current = {};
    },
    discard: () => {
      held.current = {};
      if (!Object.keys(sections.current ?? {}).length) return;
      sections.current = {};
      save("");
    },
  };
}

export type CaseDraft = ReturnType<typeof useCaseDraft>;

export function useDraftFields<T extends Fields>(draft: CaseDraft, section: string, empty: T) {
  const [fields, setFields] = useState<T>(() => ({ ...empty, ...draft.read(section) as Partial<T> | undefined }));
  const [restored] = useState(() => !!draft.read(section));
  const change = (patch: Partial<T>) => {
    const next = { ...fields, ...patch };
    setFields(next);
    draft.set(section, next);
  };
  return [fields, change, restored] as const;
}
