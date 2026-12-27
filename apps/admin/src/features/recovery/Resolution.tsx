import { useRef, useState } from "react";
import { StatePanel, confirmImpact } from "../../shell/states";
import { idempotencyKey } from "../../shell/runtime";
import { RecoveryProblem } from "./api";
import type { Command, FollowUp, Plan, RecoveryApi, RootCause, Step, Versioned } from "./api";
import { errorText, followUps, originalLabel, planLabel, roleLabel, rootCauses, stateLabel, time } from "./view";

const prerequisites: Record<Plan, string> = {
  attach_receipt: "供應商已有明確結果，本地缺正式回執", replay_event: "供應商確認原筆未成立",
  repair_data: "供應商已有明確結果，本地資料不一致", manual_resolution: "已交接業務負責人",
};
const steps: Record<Step["action"], string> = { propose_plan: "送核恢復方案", approve_plan: "核定恢復方案", close: "驗證結果並結案" };

// An unconfirmed command keeps its key for this identity until its receipt is known.
const unresolved = new WeakMap<RecoveryApi, Map<string, { command: Command; label: string; sent: string }>>();

/** UC-21-C steps 3 and 4. This panel records decisions; the owning module performs the business action. */
export function Resolution({ api, current, done }: { api: RecoveryApi; current: Versioned; done: (message: string) => void }) {
  const { value, etag } = current;
  const resolution = value.resolution!;
  const { plan, closure, plans, allowed_actions: allowed } = resolution;
  let pending = unresolved.get(api);
  if (!pending) unresolved.set(api, pending = new Map());
  const id = value.kind + ":" + value.id;
  const waiting = pending.get(id);
  const [choice, setChoice] = useState<Plan | "">("");
  const [cause, setCause] = useState<RootCause | "">("");
  const [followUp, setFollowUp] = useState<FollowUp | "">("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sending = useRef(false);

  async function send(step?: Step) {
    if (sending.current || !etag || (step ? waiting : !waiting)) return;
    let original = waiting;
    if (step) {
      const detail = step.action === "propose_plan" ? planLabel[step.plan]
        : step.action === "close" ? `${rootCauses[step.root_cause]} · ${followUps[step.follow_up]}` : planLabel[plan!.plan];
      if (!confirmImpact({
        subject: `${originalLabel(value)} ${value.id} · ${steps[step.action]} · ${detail}`, version: value.version,
        amount: "依原業務，不在此變更", effective: "核定後由原業務模組執行",
        consequence: step.action === "close" ? "核對原業務只成立一次後記錄根因與後續工作並結案。" : "只記錄方案與核定，不重送、不付款、不通知。",
      })) return;
      original = { label: steps[step.action], sent: time(new Date().toISOString()), command: {
        kind: value.kind, id: value.id, etag, body: JSON.stringify(step), key: idempotencyKey("recovery-" + step.action),
      } };
      pending!.set(id, original);
    }
    if (!original) return;
    sending.current = true;
    setBusy(true);
    setError("");
    try {
      await api.act(original.command);
      pending!.delete(id);
      done(`已記錄${original.label}。`);
    } catch (failure) {
      // Anything but an explicit refusal may have been recorded, so the same key must be checked.
      if (failure instanceof RecoveryProblem && failure.status < 500) {
        pending!.delete(id);
        if (failure.status === 412) return done("案件已有更新，請重新核對後再操作。");
      }
      setError(errorText(failure));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  return <section aria-labelledby="recovery-resolution">
    <h4 id="recovery-resolution">恢復方案與結案</h4>
    {closure && !closure.current && <p role="status">原筆結果在結案後改變，本案已重開。原結案保留如下。</p>}
    {closure && <p role={closure.current ? "status" : undefined}>已由{roleLabel[closure.actor_role]} {closure.actor_id} 於 {time(closure.at)} 結案。根因 {rootCauses[closure.root_cause]}，後續工作 {followUps[closure.follow_up]}，
      原業務成立 {closure.effects} 次，結案時狀態 {closure.domain_state}{closure.domain_state !== value.domain_state && `，目前狀態 ${value.domain_state}`}。</p>}
    {closure?.current ? <>
      {value.state === "succeeded" && <StatePanel kind="recovered" restored={originalLabel(value) + " " + value.id}
        stopped="原筆以外的重送" failedAt={time(value.started_at)} recoveredAt={time(closure.at)} />}
    </> : <>
      {plan ? <dl className="recovery-facts">
        <dt>方案</dt><dd>{planLabel[plan.plan]}{!plan.current && "（原筆已更新，須重新提案）"}</dd>
        <dt>提案</dt><dd>{roleLabel[plan.proposed_role]} {plan.proposed_by} · {time(plan.proposed_at)}</dd>
        <dt>前置證據</dt><dd>{plan.evidence ? `${stateLabel[plan.evidence.state]} · ${time(plan.evidence.at)} · ${plan.evidence.correlation_id}` : "依交接紀錄"}</dd>
        <dt>核定</dt><dd>{plan.approval ? `${roleLabel[plan.approval.actor_role]} ${plan.approval.actor_id} · ${time(plan.approval.at)}` : "待另一人核定"}</dd>
      </dl> : value.kind === "publication" || value.kind === "legendflow_sync" ? (
        <p>{value.state === "succeeded"
          ? "原業務已恢復，請由未參與查詢或交接的另一人核對結果並結案。結案職務待核定。"
          : (value.responsible_role ? "已交接，請追蹤原業務模組的處理結果。" : "請交接業務負責人核對原案。")
            + "本頁無法補寫回執或重送，原業務確認前不能結案。"}</p>
      ) : <p>{plans.length ? "可依前置證據提出方案，並由另一人核定。" : "結果未明前不能提出重播或補件，請先查原筆或交接。"}</p>}
      {plan?.approval && plan.current && !allowed.includes("close") && <p>方案已核定。請由原業務模組執行，結果確認後由非提案人結案。</p>}
    </>}
    {error && <p role="alert">{error}</p>}
    {waiting && !busy && <>
      <StatePanel kind="unknown" request={`${waiting.label} · ${waiting.command.key}`} owner="目前登入者" sent={waiting.sent}
        last={time(current.readAt)} guidance="以原鍵核對，不會重複記錄。" />
      <button type="button" onClick={() => void send()}>以原鍵核對操作回執</button>
    </>}
    {!waiting && !!allowed.length && <div className="recovery-actions">
      {allowed.includes("propose_plan") && <form onSubmit={event => { event.preventDefault(); if (choice) void send({ action: "propose_plan", plan: choice }); }}>
        <label>恢復方案
          <select required value={choice} disabled={busy} onChange={event => setChoice(event.target.value as Plan | "")}>
            <option value="">選擇方案</option>
            {plans.map(code => <option key={code} value={code}>{planLabel[code]}（{prerequisites[code]}）</option>)}
          </select>
        </label>
        <button type="submit" disabled={busy || !choice}>{steps.propose_plan}</button>
      </form>}
      {allowed.includes("approve_plan") && <button type="button" disabled={busy}
        onClick={() => void send({ action: "approve_plan" })}>{steps.approve_plan}</button>}
      {allowed.includes("close") && <form onSubmit={event => { event.preventDefault(); if (cause && followUp) void send({ action: "close", root_cause: cause, follow_up: followUp }); }}>
        <label>根因
          <select required value={cause} disabled={busy} onChange={event => {
            setCause(event.target.value as RootCause | "");
            // An unknown cause always leaves work to do.
            if (event.target.value === "undetermined" && followUp === "none") setFollowUp("");
          }}>
            <option value="">選擇根因</option>
            {Object.entries(rootCauses).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
        <label>後續工作
          <select required value={followUp} disabled={busy} onChange={event => setFollowUp(event.target.value as FollowUp | "")}>
            <option value="">選擇後續工作</option>
            {Object.entries(followUps).filter(([code]) => code !== "none" || cause !== "undetermined")
              .map(([code, label]) => <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
        <button type="submit" disabled={busy || !cause || !followUp}>{steps.close}</button>
      </form>}
    </div>}
  </section>;
}
