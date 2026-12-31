import { useId, useState } from "react";
import { useCatalogDraft } from "./catalogDraft";
import { StatePanel } from "../../shell/states";

export type Issue = { name: string; message: string };

/** One form's values and its field-level errors, wired to labels and to the shared error summary. */
export function useFields(...args: Parameters<typeof useCatalogDraft>) {
  const prefix = useId();
  const { form, update, clear, guard, notice } = useCatalogDraft(...args);
  const [issues, setIssues] = useState<Issue[]>([]);
  const find = (name: string) => issues.find(item => item.name === name);

  return {
    form, prefix, setIssues, clear, guard, notice,
    value: (name: string) => (form[name] ?? "").trim(),
    control(name: string) {
      const issue = find(name);
      return {
        id: `${prefix}${name}`, name, value: form[name] ?? "", "aria-invalid": issue ? true : undefined,
        "aria-describedby": issue && `${prefix}${name}-issue`,
        onChange: (event: { target: { value: string } }) => {
          const { value } = event.target;
          update({ [name]: value });
        },
      };
    },
    note(name: string) {
      const issue = find(name);
      return issue && <span id={`${prefix}${name}-issue`} className="catalog-danger">{issue.message}</span>;
    },
    summary: issues.length > 0 && <StatePanel kind="invalid"
      issues={issues.map(({ name, message }) => ({ id: prefix + name, message })) as [{ id: string; message: string }]} />,
  };
}

export type Fields = ReturnType<typeof useFields>;

/** A date-time field has no zone. The label says Taipei, so do not use the browser's zone. */
export const taipeiInstant = (value: string) => Date.parse(value + "+08:00");
