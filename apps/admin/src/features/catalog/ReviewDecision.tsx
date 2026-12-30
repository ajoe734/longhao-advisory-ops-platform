import { changeLabels, existingServiceLabels, isPending } from "./modelStatus";
import { formatTime } from "./PortfolioSourceDetails";
import { ServiceDecisions, serviceDecisions, undecidedServices } from "./ServiceDecisions";
import { affectedCount } from "./serviceImpact";
import type {
  CatalogListRow, ChangeClass, ExistingServices, KnownImpact, PauseScope, PortfolioCatalogRecord, ReviewAction, ReviewDraft,
  TreatmentPlan,
} from "./types";
import { taipeiInstant, type Fields, type Issue } from "./useFields";

const defaultReasons: Record<ReviewAction, string> = {
  product_verified: "catalog_review_completed", research_verified: "catalog_review_completed",
  compliance_approved: "catalog_review_completed", request_changes: "source_or_description_correction",
  pause: "temporary_listing_pause",
};

export function initialFields(action: ReviewAction | undefined, draft?: ReviewDraft): Record<string, string> {
  return action ? { reason_code: draft?.reason_code ?? defaultReasons[action], note: draft?.note ?? "" } : {};
}

/** ``baseline`` is the approved revision this one would replace, when the list holds it. */
export interface Subject { record: CatalogListRow; baseline: PortfolioCatalogRecord | undefined }

const isMaterial = (record: CatalogListRow) => record.change_classification === "material_change";
/** Approving a newer revision ends the pause of the one it replaces. */
const endsPause = (baseline: Subject["baseline"]) => baseline?.listing_state === "paused";
function scheduledStart(baseline: Subject["baseline"], now: number) {
  const start = baseline?.effective_at;
  return start && Date.parse(start) > now ? start : undefined;
}

export const needsImpact = ({ record, baseline }: Subject, action?: ReviewAction) =>
  action === "pause" || (action === "compliance_approved" && (isMaterial(record) || endsPause(baseline)));

const planFields: [string, string][] = [["contract_basis_ref", "契約依據"], ["notification_plan_ref", "通知方案"]];

function required(fields: Fields, names: [string, string][]): Issue[] {
  return names.filter(([name]) => !fields.value(name)).map(([name, label]) => ({ name, message: `請填寫${label}` }));
}

/** Turns the form into the command body, or lists what still has to be corrected. */
export function readDecision(
  { record, baseline }: Subject, action: ReviewAction, fields: Fields, impact: KnownImpact | undefined,
): { issues: Issue[]; draft: ReviewDraft } {
  const { value } = fields;
  const issues = required(fields, [["reason_code", "原因代碼"]]);
  const draft: ReviewDraft = { reason_code: value("reason_code") };
  if (value("note")) draft.note = value("note");
  if (action === "request_changes") issues.push(...required(fields, [["note", "具體退修項目"]]));
  if (action === "research_verified" && value("change_classification")) {
    draft.change_classification = value("change_classification") as ChangeClass;
  }
  if (action === "compliance_approved") {
    const now = Date.now();
    const start = scheduledStart(baseline, now);
    const stated = value("effective_at");
    const at = stated ? taipeiInstant(stated) : now;
    if (start && at < Date.parse(start)) {
      issues.push({ name: "effective_at", message: `不得早於前一版的生效時間（台北時間 ${formatTime(start)}）` });
    } else if (stated && (!Number.isFinite(at) || at <= now)) {
      issues.push({ name: "effective_at", message: "生效時間須晚於現在，不可回填" });
    } else if (stated) draft.effective_at = new Date(at).toISOString();
    if (impact) draft.service_impact_sha256 = impact.preview_sha256;
    if (isMaterial(record) && impact && affectedCount(impact)) {
      issues.push(...required(fields, [["plan_existing", "既有訂閱處理"], ["plan_applications", "待簽申辦處理"], ...planFields]));
      draft.treatment_plan = {
        existing_services: value("plan_existing") as ExistingServices,
        pending_applications: value("plan_applications") as TreatmentPlan["pending_applications"],
        contract_basis_ref: value("contract_basis_ref"), notification_plan_ref: value("notification_plan_ref"),
      };
    }
    if (endsPause(baseline) && impact && value("resume_existing") === "resume_verified") {
      const services = impact.active_services.items;
      issues.push(...undecidedServices(services, value));
      draft.resume_scope = { new_subscriptions: "resume", existing_services: "resume_verified", replay_stale_signals: false };
      Object.assign(draft, serviceDecisions(services, value));
    }
  }
  if (action === "pause") {
    issues.push(...required(fields, [["new_subscriptions", "新訂閱處理"], ["existing_services", "既有訂閱處理"]]));
    const scope: PauseScope = {
      new_subscriptions: value("new_subscriptions") as PauseScope["new_subscriptions"],
      existing_services: value("existing_services") as ExistingServices,
    };
    if (value("follow_up_owner")) scope.follow_up_owner = value("follow_up_owner");
    if (scope.existing_services === "stop_new_advice") issues.push(...required(fields, planFields));
    for (const name of ["contract_basis_ref", "notification_plan_ref"] as const) if (value(name)) scope[name] = value(name);
    draft.pause_scope = scope;
    if (impact) draft.service_impact_sha256 = impact.preview_sha256;
    else if (value("emergency") !== "yes") {
      issues.push({ name: "emergency", message: "影響尚未查證。請先查詢，或確認以緊急限制先行生效" });
    }
  }
  return { issues, draft };
}

function Existing({ name, label, fields }: { name: string; label: string; fields: Fields }) {
  return <label>{label}
    <select {...fields.control(name)}>
      <option value="">請選擇</option>
      {Object.entries(existingServiceLabels).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
    </select>{fields.note(name)}</label>;
}

function PlanEvidence({ fields }: { fields: Fields }) {
  return planFields.map(([name, label]) => <label key={name}>{label}引用
    <input type="text" autoComplete="off" maxLength={500} {...fields.control(name)} />{fields.note(name)}</label>);
}

/** S02.2 middle column: only the choices this action can record. */
export function ReviewDecisionFields({ record, baseline, action, fields, impact }: Subject & {
  action: ReviewAction; fields: Fields; impact: KnownImpact | undefined;
}) {
  const { control, note, value } = fields;
  const start = scheduledStart(baseline, Date.now());
  return <>
    {action === "product_verified" && <p>送審會凍結這一版的說明與來源快照，仍不可新訂閱。要改內容請另存說明新版。</p>}
    {action === "research_verified" && (record.baseline
      ? <label>變更是否影響適合度或契約承諾
        <select {...control("change_classification")}>
          <option value="">依系統比對（{changeLabels[record.change_classification ?? ""] ?? "未提供"}）</option>
          {!isMaterial(record) && <option value="description_correction">說明修正，不影響</option>}
          <option value="material_change">重大變更，須處理受影響客戶</option>
        </select>{note("change_classification")}</label>
      : <p>這是新模型，沒有前一核准版可判定變更。</p>)}
    {action === "compliance_approved" && <>
      <label>生效時間（台北時間，{start ? `最早為 ${formatTime(start)}` : "留空為核定當下"}）
        <input type="datetime-local" {...control("effective_at")} />{note("effective_at")}</label>
      {isMaterial(record) && (impact && affectedCount(impact)
        ? <>
          <p>重大變更影響 {affectedCount(impact)} 件，須核定處理方案。系統不會把客戶移到其他模型。</p>
          <Existing name="plan_existing" label="既有訂閱處理" fields={fields} />
          <label>待簽申辦處理<select {...control("plan_applications")}>
            <option value="">請選擇</option>
            <option value="reassess">重新評估適合度</option>
            <option value="hold">暫停申辦，待個別處理</option>
          </select>{note("plan_applications")}</label>
          <PlanEvidence fields={fields} />
        </>
        : <p>{impact ? "已查證沒有受影響服務，不需處理方案，也不會建立重評工作。"
          : "這是重大變更，須先查證服務影響才能核定。"}</p>)}
      {endsPause(baseline) && <>
        <p>此模型目前限制中。核定版生效且確認同步後才恢復新訂閱，既有服務預設維持原限制
          （{existingServiceLabels[record.service_restriction?.existing_services ?? "manual_review"]}）。過時訊號不補發。</p>
        {impact && <label>既有服務恢復範圍<select {...control("resume_existing")}>
          <option value="">維持原限制</option>
          <option value="resume_verified">{impact.active_services.count > 0
            ? "逐件決定恢復" : "解除原限制（無有效服務）"}</option>
        </select></label>}
        {impact && impact.active_services.count > 0 && value("resume_existing") === "resume_verified" &&
          <ServiceDecisions services={impact.active_services.items} fields={fields} />}
      </>}
      <p>目錄核定是服務產品治理，每次對客建議仍須分析師確認。</p>
    </>}
    {action === "pause" && <>
      <p>{isPending(record)
        ? "首次核定前，暫停只會中止本版上架審查。模型尚未開放訂閱。"
        : "限制在伺服器接受時立即生效。歷史報告與回執保留，不會移轉客戶到其他模型。"}</p>
      <label>新訂閱處理<select {...control("new_subscriptions")}>
        <option value="">請選擇</option>
        <option value="pause">暫停新訂閱</option>
        <option value="stop">停止新訂閱</option>
      </select>{note("new_subscriptions")}</label>
      <Existing name="existing_services" label="既有訂閱處理" fields={fields} />
      <PlanEvidence fields={fields} />
      {value("existing_services") === "stop_new_advice" && <p>停止特定新建議須附契約依據與通知方案。</p>}
      <label>後續處理責任人（留空為本人）
        <input type="text" autoComplete="off" maxLength={120} {...control("follow_up_owner")} /></label>
      {!impact && <label>影響未查證時<select {...control("emergency")}>
        <option value="">先查詢服務影響</option>
        <option value="yes">{isPending(record) ? "先暫停本版審查，事後補查" : "緊急限制先行生效，事後補查"}</option>
      </select>{note("emergency")}</label>}
    </>}
    {action === "request_changes" && record.listing_state === "approved" &&
      <p>這一版已上架。退回會停止新訂閱，既有服務轉人工評估。</p>}
    <label>原因代碼
      <input type="text" autoComplete="off" maxLength={80} {...control("reason_code")} />{note("reason_code")}</label>
    <label>{action === "request_changes" ? "具體退修項目（要改的說明、風險或來源）" : "補充說明（選填）"}
      <textarea rows={3} maxLength={4000} {...control("note")} />{note("note")}</label>
  </>;
}
