import type { FormEvent } from "react";
import { useSourceCommand } from "./sourceApi";
import { short, time } from "./sourceLabels";
import { CommandStatus } from "./SourceStatus";
import type { Opportunity, SalesActivity } from "./types";

const steps: Record<string, string> = { pending: "待審核", returned: "已退回更正", approved: "已核定，待客戶重新同意", consented: "客戶已同意核定內容" };

/** A promise beyond the approved service: reviewed, corrected and agreed again before any quote. */
export function PromiseReview({ activity, opportunity, actorId, roles, fetcher, onChanged }: {
  activity: SalesActivity; opportunity: Opportunity; actorId: string; roles: string[]; fetcher: typeof fetch; onChanged: () => void;
}) {
  const path = `/crm/activities/${activity.id}/promise-review`;
  const command = useSourceCommand<SalesActivity>(fetcher, path);
  const state = activity.review_state ?? "pending";
  const open = !["converted", "lost"].includes(opportunity.state);
  const reviewer = open && roles.includes("sales_supervisor") && ![activity.actor_id, opportunity.owner_id].includes(actorId)
    && activity.promise_review === "supervisor" && state === "pending";
  const owner = open && roles.includes("sales") && opportunity.owner_id === actorId;
  const busy = command.busy || command.error?.problem.status === 412;
  async function send(body: object, title: string) {
    if (await command.run(path, opportunity.version, body, title)) onChanged();
  }
  const submit = (build: (form: FormData) => object, title: string) => (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void send(build(new FormData(event.currentTarget)), title);
  };
  const text = (form: FormData, name: string) => String(form.get(name)).trim();

  return <section className="m10-panel" aria-label="超出核定服務的承諾">
    <h4>超出核定服務的承諾・{steps[state]}</h4>
    <CommandStatus command={command} version={opportunity.version} onReload={() => { command.clear(); onChanged(); }}
      onQuery={() => void command.query().then((response) => { if (response) onChanged(); })} />
    <ol>{(activity.promise_steps ?? []).map((row) => <li key={row.at}>{steps[row.state]}・{short(row.actor_id)}・{time(row.at)}
      {(row.content ?? row.note) && `・${row.content ?? row.note}`}{row.consent_evidence_id && `・同意依據 ${short(row.consent_evidence_id)}`}</li>)}</ol>
    {state !== "consented" && <p role="status">完成審核並取得客戶重新同意前，不能提出報價，也不能作為促成證據。</p>}
    {activity.promise_review === "compliance" && state === "pending" && <p>指定法遵處理。審核窗口待公司核定（TBD），維持待審。</p>}
    {reviewer && <>
      <form onSubmit={submit((form) => ({ action: "approve", content: text(form, "content") }), "核定承諾內容")}>
        <label>核定的對客內容 <textarea name="content" required maxLength={2000} /></label><button type="submit" disabled={busy}>核定內容</button></form>
      <form onSubmit={submit((form) => ({ action: "return", note: text(form, "note") }), "退回承諾更正")}>
        <label>退回原因 <input name="note" required pattern=".*\S.*" maxLength={2000} /></label><button type="submit" disabled={busy}>退回更正</button></form></>}
    {owner && state === "returned" && <form onSubmit={submit((form) => ({ action: "correct", content: text(form, "content") }), "更正承諾內容")}>
      <label>更正後的對客內容 <textarea name="content" required maxLength={2000} /></label><button type="submit" disabled={busy}>重新送審</button></form>}
    {owner && state === "approved" && <form onSubmit={submit((form) => ({ action: "consent", consent_evidence_id: text(form, "evidence") }), "登錄客戶重新同意")}>
      <label>客戶重新同意的證據檔案編號 <input name="evidence" required /></label><button type="submit" disabled={busy}>登錄重新同意</button></form>}
  </section>;
}
