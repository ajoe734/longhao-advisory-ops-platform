import { StatePanel } from "../../shell/states";
import { taipeiTime } from "../../shell/runtime";
import { CustomerNotice, customerNotice } from "./CaseForms";
import { SCREENING_LABEL } from "./EvidenceSelection";
import { CLEARANCE_LABEL, DELIVERY_LABEL, ITEM_LABEL, RECOMMENDATION_LABEL, SCOPE_LABEL, TRIGGER_LABEL, list } from "./labels";
import type { AmlCaseInvestigation, CaseActionEntry, RestrictionScope } from "./types";

type Props = { item: AmlCaseInvestigation };

const latest = (item: AmlCaseInvestigation, ...actions: string[]) =>
  item.actions.filter(row => actions.includes(row.action)).at(-1);

// The most recent request with named items. A later decision settles it.
function openRequest(item: AmlCaseInvestigation) {
  const request = item.actions.filter(row => row.requested_items?.length).at(-1);
  const settled = latest(item, "decision_approve", "decision_deny");
  if (!request || settled && item.actions.indexOf(settled) > item.actions.indexOf(request)) return null;
  const due = request.due_at ?? (request.action === "decision_request_information" ? null : item.next_review_due_at);
  const submission = item.customer_submission;
  return {
    request, due, arrived: submission && Date.parse(submission.received_at) > Date.parse(request.occurred_at) ? submission : null,
    overdue: !!due && Date.parse(due) <= Date.now(),
  };
}

/** S17.1: verified customer data beside the candidate, each with its own source. */
export function MatchPanel({ item }: Props) {
  return <section aria-label="調查來源" className="m04-stack">
    <h2>命中比對</h2>
    {item.screenings.map((row) => <article key={row.id} className="m04-stack">
      <h3>{SCREENING_LABEL[row.result]}</h3>
      <dl className="m04-summary">
        <div><dt>觸發事件</dt><dd>{row.trigger ?? "未提供"}{row.requested_at && `・${taipeiTime(row.requested_at)}`}</dd></div>
        <div><dt>名單版本</dt><dd>{row.list_version ?? "未提供，不能視為無命中"}</dd></div>
        <div><dt>政策版本</dt><dd>{row.policy_version}</dd></div>
        <div><dt>檢核時點</dt><dd>{taipeiTime(row.screened_at)}</dd></div>
      </dl>
      <div className="m04-compare">
        <Compared title="客戶核實資料" source="受控客戶主檔，唯讀原始" assetId={row.identity_asset_id} text={row.identity_preview} />
        <Compared title="命中候選" source={`${row.provider || "合成篩檢"}，唯讀原始`} assetId={row.result_asset_id} text={row.result_preview} />
      </div>
    </article>)}
    {item.third_party_payments.map((row) => <article key={row.original_payment_id}>
      <h3>第三人付款</h3>
      <p>原付款 {row.original_payment_id}・政策 {row.policy_version}</p>
    </article>)}
    {!item.screenings.length && !item.third_party_payments.length && <p>本案由原案關聯複核建立，沒有新的檢核或原付款。</p>}
    <p>名稱相似不代表確認命中。請依資料差異寫下判斷，不以查無資料當作已排除。</p>
  </section>;
}

function Compared({ title, source, assetId, text }: { title: string; source: string; assetId?: string | null; text?: string | null }) {
  return <div className="m04-compared">
    <strong>{title}</strong><small>{source}</small>
    <p className="m04-compare-text">{text || "內容無法讀取，請先取得授權證據。"}</p>
    <small>證據 {assetId ?? "未提供"}</small>
  </div>;
}

/** S17.2: what is still missing, what arrived, and what was proposed and decided. */
export function EddPanel({ item }: Props) {
  const recommendation = latest(item, "escalate");
  const decision = latest(item, "decision_approve", "decision_deny", "decision_request_information");
  const request = openRequest(item);
  const submission = item.customer_submission;
  const returned = item.actions.at(-1)?.action === "decision_request_information" ? decision : null;
  return <section aria-label="調查與處置" className="m04-stack">
    <h2>調查與處置</h2>
    {returned && <StatePanel kind="returned" owner="AML 專責" method="補足項目後送出新建議，原判斷保留"
      issue={`${returned.reason_code}${returned.requested_items?.length ? `（${list(ITEM_LABEL, returned.requested_items)}）` : ""}`}
      release="主管核決新建議" reviewPoint="主管核決" />}
    {recommendation?.recommendation === "unable_to_complete" && item.state === "escalated"
      && <p role="alert">無法完成審查，結論尚未成立，不等於通過。由主管判斷後續處置。</p>}
    {item.third_party_payments.map((row) => <p key={row.original_payment_id}>原付款 {row.original_payment_id}・政策 {row.policy_version}</p>)}
    <h3>客戶補件</h3>
    {submission ? <>
      <p>第 {submission.version} 版・{taipeiTime(submission.received_at)}・{submission.state === "received" ? "已收件" : "缺少文件"}。
        客戶自述須經核實才能採用。</p>
      <ul className="m04-list">{submission.documents.map(row => <li key={row.asset_id}>
        <p className="m04-compare-text">{row.text || "內容無法讀取"}</p>
        <small>證據 {row.asset_id}・{item.restricted_evidence_ids.includes(row.asset_id) ? "本案已引用" : "尚未引用"}</small>
      </li>)}</ul>
    </> : <p>客戶尚未在網站提供補件。</p>}
    <h3>承辦建議</h3>
    {recommendation ? <Recorded row={recommendation}
      title={recommendation.recommendation ? RECOMMENDATION_LABEL[recommendation.recommendation] : "未註明建議"} />
      : <p>尚未提出。</p>}
    <h3>主管決定</h3>
    {decision ? <Recorded row={decision} title={{ decision_approve: "核定解除", decision_deny: "核定限制" }[decision.action] ?? "退回補正"} />
      : <p>尚未核決。{request && "可先核對補件。"}</p>}
  </section>;
}

function Recorded({ row, title }: { row: CaseActionEntry; title: string }) {
  return <div>
    <p><strong>{title}</strong>・{row.reason_code}・{taipeiTime(row.occurred_at)}</p>
    <Restriction scope={row.restriction_scope} conditions={row.release_conditions} />
  </div>;
}

function Restriction({ scope = [], conditions = [] }: { scope?: RestrictionScope[]; conditions?: string[] }) {
  return <>
    {scope.length > 0 && <p>範圍：{list(SCOPE_LABEL, scope)}</p>}
    {conditions.length > 0 && <><p>解除條件</p><ul className="m04-list">{conditions.map(text => <li key={text}>{text}</li>)}</ul></>}
  </>;
}

/** Left column: open questions and their dates. */
export function RequestPanel({ item }: Props) {
  const request = openRequest(item);
  return <section className="panel m04-stack" aria-label="調查項目與缺口">
    <h3>調查項目與缺口</h3>
    {item.triggers?.length ? <p>觸發：{list(TRIGGER_LABEL, item.triggers)}</p> : null}
    {request ? <>
      <ul className="m04-list">{request.request.requested_items?.map(code => <li key={code}>{ITEM_LABEL[code] ?? code}</li>)}</ul>
      <p>期限 {request.due ? taipeiTime(request.due) : "未設定"}</p>
      <p role="status">{request.arrived ? `客戶第 ${request.arrived.version} 版補件已到，待專責核對。`
        : request.overdue ? "已逾期限，客戶尚未補件。請交主管判斷後續。" : "等待客戶在網站補件。"}</p>
    </> : <p>目前沒有待補項目。</p>}
  </section>;
}

/** Right column: what others see, and the decision this case reviews. */
export function ContextPanel({ item }: Props) {
  const { neutral_status: neutral, original_decision: original } = item;
  const notice = item.actions.filter(row => row.requested_items?.length && row.action !== "decision_request_information").at(-1);
  return <aside className="panel m04-stack" aria-label="本案上下文">
    <h3>本案上下文</h3>
    {neutral && <div>
      <p><strong>業務端可見狀態：{CLEARANCE_LABEL[neutral.decision]}</strong></p>
      <p>第 {neutral.version} 版・{DELIVERY_LABEL[neutral.delivery]}</p>
    </div>}
    {original && <div>
      <p><strong>原核決：{original.decision === "approve" ? "核定解除" : original.decision === "deny" ? "核定限制" : "未記錄"}</strong></p>
      <p>{original.reason_code}・{taipeiTime(original.decided_at)}</p>
      <Restriction scope={original.restriction_scope} conditions={original.release_conditions} />
      <a href={`#/aml/cases/${original.case_id}`}>查看原案</a>
    </div>}
    {notice?.requested_items && <CustomerNotice text={customerNotice(notice.requested_items, notice.due_at)} />}
    <p>保存期限待法遵核定。未屆期或調查保全中不得刪除。</p>
  </aside>;
}
