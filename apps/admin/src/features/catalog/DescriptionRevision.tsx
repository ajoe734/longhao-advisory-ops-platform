import { useLayoutEffect, useRef, type FormEvent } from "react";
import { revisionLabel } from "./modelStatus";
import type { CatalogListRow, DescriptionDraft } from "./types";
import { useFields, type Issue } from "./useFields";

/** S02.1「建立說明新版」. The source snapshot and the version in force stay as they are. */
export function DescriptionRevision({ record, pending, sent, onCancel, onSubmit }: {
  record: CatalogListRow;
  pending: boolean;
  sent: boolean;
  onCancel: () => void;
  /** ``saved`` runs before the screen reloads, so a stored draft does not ask to be kept. */
  onSubmit: (draft: DescriptionDraft, saved: () => void) => void;
}) {
  const title = useRef<HTMLHeadingElement>(null);
  const fields = useFields(record, "description", {
    version: "", text: record.client_description, risk_disclosure_version: record.risk_disclosure_version,
    reason_code: "client_description_revised",
  }, { submitted: sent });
  const { value, control, note } = fields;
  useLayoutEffect(() => title.current?.focus(), [!!fields.guard]);

  if (fields.guard) return fields.guard;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (pending || sent) return;
    const issues: Issue[] = [];
    const version = value("version");
    if (!version) issues.push({ name: "version", message: "請填寫新的說明版本" });
    else if (version === record.description_version) issues.push({ name: "version", message: "新版說明須使用不同的版本名稱" });
    if (!value("risk_disclosure_version")) issues.push({ name: "risk_disclosure_version", message: "請填寫風險揭露版本" });
    if (!value("text")) issues.push({ name: "text", message: "請填寫對客說明" });
    if (!value("reason_code")) issues.push({ name: "reason_code", message: "請填寫修改原因" });
    fields.setIssues(issues);
    if (issues.length) return;
    onSubmit({
      client_description: { version, risk_disclosure_version: value("risk_disclosure_version"), text: value("text") },
      reason_code: value("reason_code"),
    }, fields.clear);
  }

  return <section className="panel worklist-state work-item catalog-review" aria-labelledby="catalog-revision-title">
    <h3 id="catalog-revision-title" ref={title} tabIndex={-1}>建立說明新版</h3>
    <p>以 {revisionLabel(record)}（{record.description_version}）為底另存草稿並重新送審。來源快照與 Pool 不變，現行版繼續適用。</p>
    <form noValidate onSubmit={submit}>
      {fields.notice}
      {fields.summary}
      <label>說明版本名稱<input type="text" autoComplete="off" maxLength={80} disabled={pending || sent} {...control("version")} />{note("version")}</label>
      <label>風險揭露版本<input type="text" autoComplete="off" maxLength={80} disabled={pending || sent} {...control("risk_disclosure_version")} />
        {note("risk_disclosure_version")}</label>
      <p>改變風險揭露版本會列為重大變更，核定時須處理受影響客戶。</p>
      <label>對客說明<textarea disabled={pending || sent} {...control("text")} rows={8} maxLength={12000} />{note("text")}</label>
      <label>修改原因<input type="text" autoComplete="off" maxLength={80} disabled={pending || sent} {...control("reason_code")} />{note("reason_code")}</label>
      {pending && <p role="status">儲存中…</p>}
      <footer className="worklist-controls">
        <button type="button" onClick={onCancel}>取消</button>
        <button type="submit" className="primary" disabled={pending || sent}>存成新版草稿</button>
      </footer>
    </form>
  </section>;
}
