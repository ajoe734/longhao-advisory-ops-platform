import type { DevIdentity } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import type { ChangeKind, StaffView, Work } from "./api";
import {
  deriveS191State, deriveS192State, deriveS193State, deriveS211State,
  isDisclosureResolved, type PeopleScreenMode, type ScreenDerivation,
} from "./ux5State";

type Props = {
  mode: PeopleScreenMode;
  view: StaffView;
  identity: DevIdentity;
  allowed: ChangeKind[];
  locked: boolean;
  workItems?: Work[];
  onSelectMode: (mode: PeopleScreenMode) => void;
  onStartProposal: (kind: ChangeKind) => void;
  onRefresh: () => void;
  onFocusWork: () => void;
};

function badgeTone(state: string): string {
  if (state === "有效" || state === "已完成（有效）" || state === "無未決衝突" || state === "權限有效") return "ok";
  if (state === "資格過期" || state === "到期未完成" || state === "無權限" || state === "離職已生效／交接未完"
    || state === "外部撤權未知" || state === "職責衝突／資格不足" || state === "需迴避" || state === "核驗來源故障") return "warn";
  return "pending";
}

function StatusChip({ state }: { state: string }) {
  return <span className={`people-chip people-chip-${badgeTone(state)}`}>{state}</span>;
}

function canApproveInHistory(view: StaffView, identity: DevIdentity, kinds: ChangeKind[]): boolean {
  return view.can_review && view.history.some((row) =>
    kinds.includes(row.kind)
    && row.state === "requested"
    && row.staff_id === view.staff.staff_id
    && row.maker_id !== identity.actor_id
    && row.staff_id !== identity.actor_id
    && (!["trade_declaration", "conflict_disclosure", "clear_conflict"].includes(row.kind)
      || identity.roles.includes("compliance_supervisor"))
    && (row.kind !== "clear_conflict"
      || isDisclosureResolved(view.history, String(row.details.disclosure_id ?? "")).resolved));
}

function ScreenActions({ mode, view, identity, allowed, locked, onStartProposal, onRefresh, onFocusWork }: Omit<Props, "workItems" | "onSelectMode">) {
  const has = (kind: ChangeKind) => allowed.includes(kind);
  const pickFirst = (candidates: ChangeKind[]) => candidates.find((kind) => has(kind));
  const qualProposal = pickFirst(["qualification", "hire", "transfer"]);
  const hasReturnedQual = view.history.some((row) => row.kind === "qualification" && row.state === "returned");
  const trainingReviewable = canApproveInHistory(view, identity, ["training"]);
  const trainingSchedule = pickFirst(["training", "delegate"]);
  const conflictSubmit = pickFirst(["trade_declaration", "conflict_disclosure"]);
  const conflictReviewable = canApproveInHistory(view, identity, ["trade_declaration", "conflict_disclosure", "clear_conflict"]);
  const accessSubmit = pickFirst(["grant", "delegate"]);
  const accessReviewable = canApproveInHistory(view, identity, ["grant", "delegate", "review"]);
  const revokeAction = pickFirst(["departure", "revoke"]);
  const canWorkReassign = identity.roles.some((role) => ["analyst", "analyst_signer", "research_supervisor"].includes(role));

  if (mode === "S19.1") return <div className="people-actions-bar" role="group" aria-label="S19.1 操作列">
    <button type="button" disabled={locked || !qualProposal} onClick={() => qualProposal && onStartProposal(qualProposal)}>送核資格／職務</button>
    <button type="button" disabled={locked || !hasReturnedQual || !has("qualification")} onClick={() => onStartProposal("qualification")}>補正資格證明</button>
    <button type="button" disabled={locked || !has("delegate")} onClick={() => onStartProposal("delegate")}>指定合格代理</button>
  </div>;

  if (mode === "S19.2") return <div className="people-actions-bar" role="group" aria-label="S19.2 操作列">
    <button type="button" disabled={locked || !trainingReviewable} onClick={() => onFocusHistory(view, "training")}>核實完成證明</button>
    <button type="button" disabled={locked || !trainingReviewable} onClick={() => onFocusHistory(view, "training")}>退回補證</button>
    <button type="button" disabled={locked || !trainingSchedule} onClick={() => trainingSchedule && onStartProposal(trainingSchedule)}>改排課與代理</button>
  </div>;

  if (mode === "S19.3") return <div className="people-actions-bar" role="group" aria-label="S19.3 操作列">
    <button type="button" disabled={locked || !conflictSubmit} onClick={() => conflictSubmit && onStartProposal(conflictSubmit)}>送審申報</button>
    <button type="button" disabled={locked || !conflictReviewable} onClick={() => onFocusHistory(view, "clear_conflict", "conflict_disclosure", "trade_declaration")}>核定處置</button>
    <button type="button" disabled={locked || !canWorkReassign} onClick={onFocusWork}>改派相關工作</button>
    <button type="button" disabled={locked || !has("conflict_disclosure")} onClick={() => onStartProposal("conflict_disclosure")}>提出新證據複核</button>
  </div>;

  if (mode === "S21.1") return <div className="people-actions-bar" role="group" aria-label="S21.1 操作列">
    <button type="button" disabled={locked || !accessSubmit} onClick={() => accessSubmit && onStartProposal(accessSubmit)}>送核權限變更</button>
    <button type="button" disabled={locked || !accessReviewable} onClick={() => onFocusHistory(view, "grant", "delegate", "review")}>核定並套用</button>
    <button type="button" disabled={locked || !revokeAction} onClick={() => revokeAction && onStartProposal(revokeAction)}>立即撤銷／限制</button>
    <button type="button" disabled={locked} onClick={onRefresh}>核對實際權限</button>
  </div>;

  return null;
}

function onFocusHistory(view: StaffView, ...kinds: ChangeKind[]) {
  const target = [...view.history].reverse().find((row) => row.state === "requested" && kinds.includes(row.kind));
  if (!target) return;
  const node = document.querySelector<HTMLDetailsElement>(`[data-change-id="${target.id}"]`);
  if (node) {
    node.open = true;
    node.scrollIntoView?.({ block: "nearest" });
  }
}

function ScreenDetailCard({ data, props }: { data: ScreenDerivation; props: Props }) {
  return <section className="people-screen-panel" data-ux5-screen={data.screen} data-specific-state={data.state}>
    <header className="people-screen-header">
      <div>
        <h4>{data.screen} 專屬狀態</h4>
        <div className="people-chips">
          <StatusChip state={data.state} />
          {data.secondaryState && <StatusChip state={data.secondaryState} />}
        </div>
      </div>
      <p className="people-screen-summary">{data.summary} {data.recovery}</p>
    </header>
    {data.restricted && <StatePanel kind="denied" title="無權限檢視個人交易細節" reference="PEOPLE_TRADE_RESTRICTED" />}
    <dl className="people-kv-grid">
      {data.fields.map((field) => <div key={field.label}>
        <dt>{field.label}</dt>
        <dd>{field.value}</dd>
        <small>{field.note}</small>
      </div>)}
    </dl>
    <ScreenActions
      mode={props.mode}
      view={props.view}
      identity={props.identity}
      allowed={props.allowed}
      locked={props.locked}
      onStartProposal={props.onStartProposal}
      onRefresh={props.onRefresh}
      onFocusWork={props.onFocusWork}
    />
  </section>;
}

export function Ux5ScreenPanel(props: Props) {
  const s191 = deriveS191State(props.view);
  const s192 = deriveS192State(props.view);
  const s193 = deriveS193State(props.view, props.identity);
  const s211 = deriveS211State(props.view, Date.now(), props.workItems);

  if (props.mode === "overview") {
    const summaries = [s191, s192, s193, s211];
    return <div className="people-state-strip" aria-label="UX5 專屬狀態摘要">
      {summaries.map((item) => <button key={item.screen} type="button" className="people-summary-card"
        data-ux5-summary={item.screen} data-specific-state={item.state}
        onClick={() => props.onSelectMode(item.screen)}>
        <span className="people-summary-id">{item.screen}</span>
        <StatusChip state={item.state} />
        {item.secondaryState && <StatusChip state={item.secondaryState} />}
      </button>)}
    </div>;
  }

  const active = props.mode === "S19.1" ? s191 : props.mode === "S19.2" ? s192 : props.mode === "S19.3" ? s193 : s211;
  return <ScreenDetailCard data={active} props={props} />;
}
