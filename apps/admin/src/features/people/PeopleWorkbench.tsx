import { useRef, useState, type FormEvent } from "react";
import { attachSyntheticEvidence, idempotencyKey, type DevIdentity } from "../../shell/runtime";
import {
  CHANGE_LABELS, ROLE_LABELS, PeopleError, formatTime, peopleRequest, usePeopleQuery,
  type Change, type ChangeKind, type Policy, type Staff, type StaffView, type Work,
} from "./api";

const REVIEW_ROLES = ["analyst", "analyst_signer", "research_supervisor"];
const STAFF_STATES = { active: "在職", departed: "離職", unknown: "未核定任職" };
const WORK_STATES: Record<Work["state"], string> = {
  draft: "草稿", in_review: "覆核中", changes_requested: "退修", ready_to_sign: "待簽署",
  signature_pending: "等待簽署回呼", signed: "已簽署", superseded: "已被新版取代", withdrawn: "已撤回", expired: "已過期",
};
const CHANGE_STATES = { requested: "待覆核", approved: "已核准", returned: "已退回" };
const BLOCKS: Record<string, string> = {
  PEOPLE_EMPLOYMENT_INACTIVE: "任職未生效或已離職",
  PEOPLE_ROLE_OUT_OF_SCOPE: "職務或核准資源範圍不符",
  PEOPLE_SCOPE_DENIED: "用途或資料分類不符",
  PEOPLE_ACCESS_REVIEW_EXPIRED: "職權複核期限已到",
  PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING: "資格缺少或已到期",
  PEOPLE_TRAINING_EXPIRED_OR_MISSING: "未完成有效訓練",
  PEOPLE_INSTRUMENT_CONFLICT: "有未解除的標的利益衝突",
  PEOPLE_WORK_RECUSED: "本人已迴避",
  PEOPLE_WORK_ASSIGNED_ELSEWHERE: "已由其他人承辦",
};

function Failure({ error, refresh }: { error: unknown; refresh?: () => void }) {
  const problem = error instanceof PeopleError ? error : null;
  return <div role="alert" className="action-error"><p>
    {problem ? `${problem.message}${problem.reference ? `（${problem.reference}）` : ""}` : "無法確認結果。可重新查詢或重送相同操作。"}
    {problem?.status === 412 && " 重新載入後請核對案件版本。"}
  </p>{refresh && <button type="button" onClick={refresh}>重新載入</button>}</div>;
}

function usePeopleCommand(fetcher: typeof fetch) {
  const [busy, setBusy] = useState(false);
  const [receipt, setReceipt] = useState("");
  const [error, setError] = useState<unknown>(null);
  const pending = useRef<{ fingerprint: string; key: string } | null>(null);

  async function submit(path: string, revision: number, body: unknown, message: string, refresh: () => void) {
    setBusy(true);
    setError(null);
    setReceipt("");
    const fingerprint = JSON.stringify([path, body]);
    if (pending.current?.fingerprint !== fingerprint) {
      pending.current = { fingerprint, key: idempotencyKey("people") };
    }
    try {
      await peopleRequest(fetcher, path, { body, revision, key: pending.current.key });
      pending.current = null;
      setReceipt(message);
      refresh();
    } catch (failure) { setError(failure); }
    finally { setBusy(false); }
  }
  return { submit, busy, receipt, error };
}

function EvidenceField({ fetcher }: { fetcher: typeof fetch }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function create() {
    setBusy(true);
    setError(null);
    try { setValue(await attachSyntheticEvidence(fetcher, "UX4 人員與權限合成證據")); }
    catch (failure) { setError(failure); }
    finally { setBusy(false); }
  }
  return <>
    <label>證據 ID <input name="evidence_id" required value={value} onChange={(event) => setValue(event.target.value)} /></label>
    <button type="button" disabled={busy} onClick={() => void create()}>建立合成證據</button>
    {error !== null && <Failure error={error} />}
  </>;
}

function RoleSelect({ name }: { name: string }) {
  return <select name={name} required>{Object.entries(ROLE_LABELS).map(([code, label]) => <option key={code} value={code}>{label}</option>)}</select>;
}

function ChangeFields({ kind }: { kind: ChangeKind }) {
  if (kind === "hire" || kind === "transfer") return <fieldset>
    <legend>生效職務</legend>
    {Object.entries(ROLE_LABELS).map(([code, title]) => <label key={code}><input name="roles" type="checkbox" value={code} /> {title}</label>)}
  </fieldset>;
  if (kind === "departure") return <p>生效後撤除職務與代理，歷史紀錄保留。</p>;
  if (kind === "revoke") return <label>撤除的職務 <RoleSelect name="role" /></label>;
  if (kind === "review") return <label>下一次複核期限（台北時間）<input required name="review_due_at" type="datetime-local" /></label>;
  if (kind === "clear_conflict") return <label>原申報 ID <input required name="disclosure_id" /></label>;
  if (kind === "trade_declaration" || kind === "conflict_disclosure") return <>
    {kind === "trade_declaration" && <label>申報期間 <input required name="period" type="month" /></label>}
    <label>關聯標的（例如 TWSE:2330，多筆用逗號）<input name="instruments" required={kind === "conflict_disclosure"} /></label>
  </>;
  return <>
    {kind === "qualification" && <label>現有簽署憑證 ID <input required name="credential_id" /></label>}
    {kind === "training" && <label>課程代碼 <input required name="course_code" defaultValue="analyst_report" /></label>}
    {(kind === "grant" || kind === "delegate") && <>
      <p>用途為研究報告簽署，資料分類為研究機密。</p>
      {kind === "delegate" && <label>被代理人 ID <input required name="delegator_id" /></label>}
      <label>限用的報告版本 ID <input name="resource_id" placeholder="留白依本租戶授權" /></label>
    </>}
    <label>有效期限（台北時間）<input required name="valid_until" type="datetime-local" /></label>
  </>;
}

const taipeiDate = (value: string) => new Date(`${value}+08:00`).toISOString();

function changeDetails(kind: ChangeKind, fields: FormData): Record<string, unknown> {
  const value = (name: string) => String(fields.get(name) ?? "").trim();
  switch (kind) {
    case "hire":
    case "transfer": return { roles: fields.getAll("roles") };
    case "departure": return {};
    case "qualification": return { credential_id: value("credential_id"), valid_until: taipeiDate(value("valid_until")) };
    case "training": return { course_code: value("course_code"), valid_until: taipeiDate(value("valid_until")) };
    case "revoke": return { role: value("role") };
    case "review": return { review_due_at: taipeiDate(value("review_due_at")) };
    case "clear_conflict": return { disclosure_id: value("disclosure_id") };
    case "trade_declaration":
    case "conflict_disclosure": return {
      instruments: value("instruments").toUpperCase().split(/[,、，]/).map((symbol) => symbol.trim()).filter(Boolean),
      ...(kind === "trade_declaration" ? { period: value("period") } : {}),
    };
    case "delegate":
    case "grant": return {
      role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential",
      resource_id: value("resource_id") || null, valid_until: taipeiDate(value("valid_until")),
      ...(kind === "delegate" ? { delegator_id: value("delegator_id") } : {}),
    };
  }
}

function StaffDetail({ id, fetcher, identity, onRefresh }: {
  id: string; fetcher: typeof fetch; identity: DevIdentity | null; onRefresh: () => void;
}) {
  const route = `/staff/${encodeURIComponent(id)}`;
  const { result, refresh } = usePeopleQuery<StaffView>(fetcher, route);
  const command = usePeopleCommand(fetcher);
  const [selected, setSelected] = useState<ChangeKind | null>(null);
  if (result.kind === "loading") return <p role="status">正在載入人員資格與職權歷史…</p>;
  if (result.kind === "error") return <Failure error={result.error} refresh={refresh} />;
  const view = result.value;
  const kind = selected && view.allowed_changes.includes(selected) ? selected : view.allowed_changes[0];
  const thisActor = identity?.actor_id;
  const reload = () => { refresh(); onRefresh(); };

  function propose(event: FormEvent<HTMLFormElement>, proposal: ChangeKind) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void command.submit(route + "/changes", view.staff.revision, {
      kind: proposal, effective_at: taipeiDate(String(fields.get("effective_at"))), details: changeDetails(proposal, fields),
      reason: fields.get("reason"), evidence_id: fields.get("evidence_id"),
    }, "異動已送出，等待獨立覆核。", reload);
  }

  function review(event: FormEvent<HTMLFormElement>, change: Change) {
    event.preventDefault();
    const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value");
    if (!action) return;
    const fields = new FormData(event.currentTarget);
    void command.submit(`/changes/${change.id}/decision`, change.revision,
      { decision: action, reason: fields.get("reason") }, action === "approve" ? "核准已記錄。" : "退回原因已記錄。", reload);
  }

  return <section className="panel people-stack">
    <h3>{view.staff.name}・{STAFF_STATES[view.staff.employment]}</h3>
    <p>人員 ID {view.staff.staff_id}・版本 {view.staff.revision}</p>
    <p>有效職務 {view.staff.roles.join("、") || "—"}・複核期限 {formatTime(view.staff.review_due_at)}</p>
    {command.receipt && <p role="status">{command.receipt}</p>}
    {command.error !== null && <Failure error={command.error} refresh={reload} />}
    {kind && <details>
      <summary>提出人員異動或申報</summary>
      <form className="people-form" onSubmit={(event) => propose(event, kind)}>
        <label>異動類型 <select value={kind} onChange={(event) => setSelected(event.target.value as ChangeKind)}>
          {view.allowed_changes.map((item) => <option key={item} value={item}>{CHANGE_LABELS[item]}</option>)}
        </select></label>
        <label>預定生效時間（台北時間）<input required name="effective_at" type="datetime-local" /></label>
        <ChangeFields key={kind} kind={kind} />
        <label>提出原因 <input required name="reason" maxLength={400} /></label>
        <EvidenceField fetcher={fetcher} />
        <button type="submit" disabled={command.busy}>送出異動</button>
      </form>
    </details>}
    <h4>沿革與證據</h4>
    {view.history.length === 0 && <p>目前沒有已記錄的異動。</p>}
    {[...view.history].reverse().map((item) => <details key={item.id}>
      <summary>{CHANGE_LABELS[item.kind]}・{CHANGE_STATES[item.state]}・{formatTime(item.proposed_at)}</summary>
      <p>異動編號 {item.id}・預定生效 {formatTime(item.effective_at)}</p>
      <p>提出人 {item.maker_id}・證據 {item.evidence_id}・{item.reason}</p>
      {item.checker_id && <p>核決人 {item.checker_id}・{formatTime(item.decided_at)}・{item.decision_reason}</p>}
      <dl>{Object.entries(item.details).filter(([, value]) => value !== null).map(([field, value]) =>
        <div key={field}><dt>{detailLabel(field)}</dt><dd>{Array.isArray(value) ? (value.join("、") || "—") : value}</dd></div>)}</dl>
      {view.can_review && item.state === "requested" && item.maker_id !== thisActor && id !== thisActor &&
        (!["trade_declaration", "conflict_disclosure", "clear_conflict"].includes(item.kind) || identity?.roles.includes("compliance_supervisor")) &&
        <form className="people-form" onSubmit={(event) => review(event, item)}>
          <label>決定原因 <input required name="reason" maxLength={400} /></label>
          <button type="submit" value="approve" disabled={command.busy}>核准</button>
          <button type="submit" value="return" disabled={command.busy}>退回</button>
        </form>}
    </details>)}
  </section>;
}

function detailLabel(value: string) {
  const labels: Record<string, string> = {
    roles: "職務", role: "職務", purpose: "用途", classification: "資料分類", resource_id: "報告版本",
    valid_until: "有效期限", credential_id: "憑證", course_code: "課程", delegator_id: "被代理人",
    review_due_at: "下次複核", period: "期間", instruments: "標的", disclosure_id: "原申報",
  };
  return labels[value] ?? value;
}

function ResearchWork({ fetcher }: { fetcher: typeof fetch }) {
  const { result, refresh } = usePeopleQuery<{ items: Work[] }>(fetcher, "/work-items");
  const command = usePeopleCommand(fetcher);
  if (result.kind === "loading") return <p role="status">正在載入研究簽署待辦…</p>;
  if (result.kind === "error") return <Failure error={result.error} refresh={refresh} />;
  const items = result.value.items;
  return <section className="panel people-stack">
    <h3>研究簽署待辦與沿革</h3>
    {items.length === 0 && <p>目前沒有可處理的簽署待辦。</p>}
    {command.receipt && <p role="status">{command.receipt}</p>}
    {command.error !== null && <Failure error={command.error} refresh={refresh} />}
    {items.map((work) => <section className="people-work" key={work.report_version_id}>
      <h4>{work.title}</h4>
      <p>{work.instruments.join("、")}・{WORK_STATES[work.state]}・{formatTime(work.expires_at)}</p>
      <p>承辦 {work.assignee_id ?? "待安排"}{work.signing_block ? `・本人簽署狀態：${BLOCKS[work.signing_block] ?? work.signing_block}` : ""}</p>
      {!work.signing_block && work.state === "ready_to_sign" && <a href={`#/report-versions/${work.report_version_id}/sign`}>開啟簽署</a>}
      {work.allowed_actions.length > 0 && <details>
        <summary>記錄迴避或改派</summary>
        <form className="people-form" onSubmit={(event) => {
          event.preventDefault();
          const fields = new FormData(event.currentTarget);
          const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value");
          if (!action) return;
          void command.submit(`/work-items/${work.report_version_id}/actions`, work.revision, {
            action, reason: fields.get("reason"), evidence_id: fields.get("evidence_id"),
            ...(action === "assign" ? { assignee_id: fields.get("assignee_id") } : {}),
          }, action === "assign" ? "改派已記錄。" : "迴避已記錄。", refresh);
        }}>
          {work.allowed_actions.includes("assign") && <label>可改派的人員 <select name="assignee_id">
            <option value="">選擇承辦人</option>{work.eligible_assignees.map((person) =>
              <option key={person.staff_id} value={person.staff_id}>{person.name}</option>)}
          </select></label>}
          <label>原因 <input required name="reason" maxLength={400} /></label>
          <EvidenceField fetcher={fetcher} />
          {work.allowed_actions.includes("recuse") && <button type="submit" value="recuse" disabled={command.busy}>迴避此件</button>}
          {work.allowed_actions.includes("assign") && <button type="submit" value="assign" disabled={command.busy || !work.eligible_assignees.length}>改派</button>}
        </form>
      </details>}
      {work.history.length > 0 && <details>
        <summary>待辦異動歷史</summary>
        <ul>{work.history.map((row) => <li key={row.revision}>{row.action === "recuse" ? "迴避" : "改派"}・{formatTime(row.at)}
          ・{row.reason}・證據 {row.evidence_id}</li>)}</ul>
      </details>}
    </section>)}
  </section>;
}

export function PeopleWorkbench({ fetcher, identity }: { fetcher: typeof fetch; identity: DevIdentity | null }) {
  const staff = usePeopleQuery<{ items: Staff[]; policy: Policy }>(fetcher, "/staff");
  const [chosen, setChosen] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const list = staff.result.kind === "ready" ? staff.result.value.items : [];
  const selected = list.some((row) => row.staff_id === chosen) ? chosen : list[0]?.staff_id;
  return <section className="people-stack" aria-label="人員資格與權限">
    <h2>人員資格與權限</h2>
    {staff.result.kind === "loading" && <p role="status">載入人員名錄…</p>}
    {staff.result.kind === "error" && <Failure error={staff.result.error} refresh={staff.refresh} />}
    {staff.result.kind === "ready" && <>
      <p>公司制度 {staff.result.value.policy.status}・合成規則 {staff.result.value.policy.version}。</p>
      <details><summary>待公司核定項目</summary>
        <ul>{staff.result.value.policy.pending_company_decisions.map((item) => <li key={item}>{item}</li>)}</ul>
      </details>
      {selected ? <label>選擇人員 <select value={selected} onChange={(event) => setChosen(event.target.value)}>
        {list.map((row) => <option key={row.staff_id} value={row.staff_id}>{row.name}（{STAFF_STATES[row.employment]}）</option>)}
      </select></label> : <p>沒有可檢視的人員。</p>}
    </>}
    {selected && <StaffDetail key={selected} id={selected} fetcher={fetcher} identity={identity}
      onRefresh={() => { staff.refresh(); setReloadKey((value) => value + 1); }} />}
    {identity?.roles.some((role) => REVIEW_ROLES.includes(role)) &&
      <ResearchWork key={reloadKey} fetcher={fetcher} />}
  </section>;
}
