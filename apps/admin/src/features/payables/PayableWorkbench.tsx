import { useEffect, useId, useState, useSyncExternalStore } from "react";
import { idempotencyKey, type DevIdentity } from "../../shell/runtime";
import { ActionBar, confirmImpact, StatePanel } from "../../shell/states";
import { decidePayable, PayableError, readPayable, validId, type Decision, type Payable, type Review } from "./api";

// The host supplies a stable App session object across navigation and transport renewal,
// and an authenticated fetcher paired with the currently verified principal.
// The router does not project allowed_actions. All roles and participation are checked again there.
type Identity = Pick<DevIdentity, "actor_id" | "actor_type" | "roles"> & { tenant_id: string; enabled: boolean };
export interface PayableWorkbenchProps {
  session: object;
  payableId: string;
  identity: Identity | null;
  fetcher: typeof fetch;
}

const status = { draft: "草稿", verified: "已核對", submitted: "待異人覆核", approved: "已核准" };
export const payments: Record<Payable["payment_status"], string> = {
  not_initiated: "尚未支付", in_batch: "已入批次，待覆核", unknown: "結果未知，待查原筆", not_executed: "確認未執行，待重送",
  failed: "付款失敗，待修正", paid: "已付款" };
export const costs: Record<Payable["cost_status"], string> = {
  pending: "待歸集，缺成本動因或分攤版本", basis_recorded: "已有分攤依據，待歸集", assigned: "已核准歸集" };
const actions = { verification: "核對憑證與驗收", submission: "送核請款", approval: "核准應付" };
const problems: Record<string, string> = {
  PAYABLE_VOUCHER_NOT_FOUND: "查無原憑證，請向來源確認。",
  PAYABLE_ACCEPTANCE_NOT_FOUND: "查無驗收，請補齊原件引用。",
  PAYABLE_ACCEPTANCE_MISMATCH: "驗收與憑證不符，請確認供應商和版本。",
  PAYABLE_NOT_ACCEPTED: "驗收未通過，請先補齊驗收。",
  PAYABLE_BUDGET_BLOCKED: "預算未通過，請待來源補正。",
  PAYABLE_ACCOUNT_UNVERIFIED: "帳戶未核實，須由獨立來源核實。",
  PAYABLE_POLICY_REQUIRED: "缺少核決或稅務政策，請洽財會主管。",
  PAYABLE_OUTSIDE_AUTHORITY: "幣別或金額超出核決範圍。",
  PAYABLE_TAX_MISMATCH: "稅額或稅碼不符政策。",
  PAYABLE_SOURCE_UNAVAILABLE: "原件來源暫時失聯，請待恢復後重查。",
  PAYABLE_SOURCE_INVALID: "來源資料不完整，請洽來源單位。",
  PAYABLE_VOUCHER_CHANGED: "憑證已變更，請製單人取得新版後重新核對。",
  PAYABLE_ACCEPTANCE_CHANGED: "驗收已變更，請製單人取得新版後重新核對。",
  PAYABLE_POLICY_CHANGED: "政策已變更，請製單人重新核對及送核。",
  STALE_AGGREGATE_VERSION: "應付案件已變版，請查詢原筆並比較差異。",
};

function summary(row: Review) {
  const { voucher: v, acceptance: a, policy: p } = row;
  return `第 ${row.version} 版・${status[row.status]}・${v.gross.currency} ${v.gross.amount}・憑證 v${v.version}`
    + (a ? `・驗收 ${a.acceptance_id} v${a.version}` : "・尚未核對驗收")
    + (p ? `・核決 ${p.approval_version}・稅務 ${p.tax_version}` : "・未鎖定政策");
}

function Evidence({ row }: { row: Review }) {
  const { voucher: v, acceptance: a, policy: p, submitted_by } = row;
  return <dl>
    <div><dt>原憑證</dt><dd>{v.voucher_id} v{v.version}</dd></div>
    <div><dt>供應商</dt><dd>{v.supplier_id} v{v.supplier_version}</dd></div>
    <div><dt>費用期間</dt><dd>{v.period_start} 至 {v.period_end}</dd></div>
    <div><dt>費用類別與成本中心</dt><dd>{v.expense_category} · {v.cost_center}</dd></div>
    <div><dt>含稅總額</dt><dd>{v.gross.currency} {v.gross.amount}</dd></div>
    <div><dt>未稅額與稅額</dt><dd>{v.gross.currency} {v.untaxed_amount} ＋ {v.tax_amount}（{v.tax_code}）</dd></div>
    <div><dt>成本動因</dt><dd>{v.cost_driver ?? "待歸集"}</dd></div>
    <div><dt>分攤版本</dt><dd>{v.allocation_version ?? "未提供，無法核算"}</dd></div>
    <div><dt>預算</dt><dd>{v.budget_cleared ? "已通過" : "預算未通過，阻擋送核"}</dd></div>
    <div><dt>收款帳戶</dt><dd>{v.account_verified ? "已核實" : "帳戶未核實，阻擋送核"}</dd></div>
    <div><dt>驗收</dt><dd>{a ? `${a.acceptance_id} v${a.version} · 已通過 · 憑證 v${a.voucher_version}` : "尚未核對驗收"}</dd></div>
    <div><dt>送核人</dt><dd>{submitted_by ?? "尚未送核"}</dd></div>
    <div><dt>核決政策與上限</dt><dd>{p ? `${p.approval_version} · ${p.ceiling.currency} ${p.ceiling.amount}` : "送核時由伺服器核對並鎖定"}</dd></div>
    <div><dt>稅務政策與稅率</dt><dd>{p ? `${p.tax_version} · ${p.tax_code} · ${p.tax_rate}` : "未鎖定"}</dd></div>
  </dl>;
}

function Details({ row }: { row: Payable }) {
  return <article className="work-item">
    <h3>{row.purpose} · {status[row.status]}</h3>
    <dl>
      <div><dt>應付案件</dt><dd>{row.payable_id}</dd></div>
      <div><dt>案件版本</dt><dd>{row.version}（ETag {row.etag}）</dd></div>
      <div><dt>付款</dt><dd>{payments[row.payment_status]}{row.payment_batch_id && <> · <a
        href={"#/finance/close?view=expenditure&tab=batches&item=" + row.payment_batch_id}>原付款批次</a></>}</dd></div>
      <div><dt>成本歸集</dt><dd>{costs[row.cost_status]}</dd></div>
      <div><dt>製單人</dt><dd>{row.created_by}</dd></div>
      <div><dt>核准人</dt><dd>{row.approved_by ?? "尚未核准"}</dd></div>
    </dl>
    {row.similar_payable_ids.length > 0 && <p role="alert">疑似重複憑證，請先比對既有應付：{row.similar_payable_ids.map(other =>
      <a key={other} href={"#/finance/close?view=expenditure&item=" + other}>{other} </a>)}</p>}
    <Evidence row={row} />
    <details><summary>歷次核對前的覆核紀錄（{row.previous_reviews.length}）</summary>
      {row.previous_reviews.map(prior => <section key={prior.version}>
        <h3>第 {prior.version} 版 · {status[prior.status]}</h3><Evidence row={prior} />
      </section>)}
    </details>
  </article>;
}

type Attempt = { key: string; sent: string; version: number; viewed: string; action: Decision["action"] } & (
  | { kind: "pending" }
  | { kind: "saved"; replayed: boolean }
  | { kind: "unknown" | "rejected"; error: PayableError }
);
type View = { query: boolean; attempt?: Attempt };

// Keep the command fence when navigating away and back. Never retain a response body or an editable POST.
let serial = 0;
function createCase() {
  const listeners = new Set<() => void>();
  let view: View = { query: true };
  return {
    id: ++serial,
    get: () => view,
    set(next: View) { view = next; listeners.forEach(notify => notify()); },
    subscribe(notify: () => void) { listeners.add(notify); return () => listeners.delete(notify); },
  };
}
type Case = ReturnType<typeof createCase>;
const sessions = new WeakMap<object, Map<string, Case>>();

export function PayableWorkbench({ session, payableId, identity, fetcher }: PayableWorkbenchProps) {
  if (!session || typeof session !== "object" || !identity || !validId(identity.actor_id) || !validId(identity.tenant_id) || identity.enabled !== true
    || identity.actor_type !== "human" || !Array.isArray(identity.roles)
    || !identity.roles.some(role => role === "finance_operator" || role === "finance_checker")) {
    return <StatePanel kind="denied" title="無權查閱應付案件" reference="未提供" />;
  }
  if (!validId(payableId)) return <p role="alert">請從原請款開啟有效的應付案件 ID。</p>;
  const id = payableId.toLowerCase();
  const scope = [identity.tenant_id, identity.actor_id, id].join("/").toLowerCase();
  let cases = sessions.get(session);
  if (!cases) sessions.set(session, cases = new Map());
  let entry = cases.get(scope);
  if (!entry) cases.set(scope, entry = createCase());
  return <OpenCase key={entry.id + JSON.stringify(identity.roles)} entry={entry} identity={identity} fetcher={fetcher} id={id} />;
}

function errorOf(cause: unknown) {
  return cause instanceof PayableError ? cause : new PayableError(0, "NETWORK");
}
function denied(error: PayableError) {
  return [401, 403].includes(error.status) || (error.status === 404 && error.code === "PAYABLE_NOT_FOUND");
}

function OpenCase({ entry, identity, fetcher, id }: {
  entry: Case; identity: Identity; fetcher: typeof fetch; id: string;
}) {
  const view = useSyncExternalStore(entry.subscribe, entry.get);
  const { attempt } = view;
  const tenant = identity.tenant_id.toLowerCase();
  const [read, setRead] = useState<{ view: View; fetcher: typeof fetch } & (
    { at: string; row: Payable } | { error: PayableError; previous?: { at: string; content: string } }
  )>();
  const reload = () => {
    if (entry.get() === view) entry.set({ query: true, attempt });
  };
  // A new authenticated mount can recheck access. A denied command alone never triggers another request.
  useEffect(() => {
    const last = entry.get().attempt;
    if (last?.kind === "rejected" && denied(last.error)) entry.set({ query: true });
  }, [entry, fetcher]);

  useEffect(() => {
    if (!view.query) return;
    const controller = new AbortController();
    readPayable(fetcher, tenant, id, controller.signal).then(row => {
      if (controller.signal.aborted) return;
      if (attempt && row.version < attempt.version + Number(attempt.kind === "saved")) {
        setRead({ view, fetcher, error: new PayableError(0, "INVALID_PAYABLE_RESPONSE") });
      } else setRead({ view, fetcher, row, at: new Date().toISOString() });
    }, cause => {
      if (controller.signal.aborted) return;
      const error = errorOf(cause);
      setRead(prior => {
        const retain = prior?.fetcher === fetcher && (error.status >= 500 || error.code === "NETWORK");
        const previous = retain && ("row" in prior ? { at: prior.at, content: summary(prior.row) } : prior.previous);
        return { view, fetcher, error, previous: previous || undefined };
      });
    });
    return () => controller.abort();
  }, [fetcher, tenant, id, view, attempt]);

  async function send(row: Payable, decision: Decision) {
    if (entry.get() !== view || !confirmDecision(row, decision)) return;
    const { action } = decision;
    const base = { key: idempotencyKey("payable." + action), version: row.version,
      sent: new Date().toISOString(), viewed: summary(row), action };
    entry.set({ query: false, attempt: { ...base, kind: "pending" } });
    try {
      const result = await decidePayable(fetcher, row, decision, base.key);
      entry.set({ query: true, attempt: { ...base, kind: "saved", replayed: result.replayed } });
    } catch (cause) {
      const error = errorOf(cause);
      const unknown = !error.status || error.status === 408
        || (error.status >= 500 && !(error.status === 503 && error.code === "PAYABLE_SOURCE_UNAVAILABLE"));
      entry.set({ query: false, attempt: { ...base, kind: unknown ? "unknown" : "rejected", error } });
    }
  }

  const current = read?.view === view && read.fetcher === fetcher ? read : undefined;
  const failure = current && "error" in current ? current.error : undefined;
  const result = current && "row" in current ? current : undefined;
  const row = result?.row;
  const rejected = attempt?.kind === "rejected" ? attempt.error : undefined;
  const denial = failure ?? (!view.query ? rejected : undefined);
  if (denial && (denied(denial) || (failure && denial.status === 404))) {
    return <StatePanel kind="denied" reference={denial.reference}
      title={denial.status === 404 ? "查無可見的應付案件" : "身分失效或無權操作，已清除案件資料"} />;
  }
  const waiting = view.query && !current;
  const unknown = attempt?.kind === "unknown" && (!row || row.version === attempt.version);
  const conflict = rejected?.status === 412 || (attempt?.kind === "unknown" && !unknown);
  return <section className="workbench screen" aria-label="應付案件核對與覆核">
    <div className="team-summary" role="status">
      <strong>僅合成試算 · {row ? payments[row.payment_status] : "尚未支付"}</strong>
      核准只記錄應付決定，不會出款、過帳或認列成本。
    </div>
    {attempt?.kind === "pending" && <p role="status" aria-busy="true">{actions[attempt.action]}送出中，請勿重送。</p>}
    {attempt?.kind === "saved" && <p role="status">{actions[attempt.action]}{attempt.replayed ? "取得原收據" : "已儲存"}，收據版本 {attempt.version + 1}。</p>}
    {rejected && !denied(rejected) && <p className="action-error" role="alert">
      {Object.hasOwn(problems, rejected.code) ? problems[rejected.code] : "命令未成立，請核對原件及版本。"} 參考代碼 {rejected.reference}
    </p>}
    {unknown && <StatePanel kind="unknown" request={`${attempt.key} · 第 ${attempt.version} 版`} owner="財會"
      sent={attempt.sent} last={result?.at ?? "尚無可確認的結果"} guidance="僅查詢原應付案件。相同版本仍須等待。"
      query={waiting || failure ? undefined : reload} />}
    {waiting && <StatePanel kind="loading" title="讀取應付案件" />}
    {current && "error" in current && <StatePanel kind="failed" title="無法確認原應付案件及版本"
      reference={current.error.reference} previous={current.previous} retry={reload} />}
    {row && <Details row={row} />}
    {(row || rejected) && !unknown && !waiting && !failure && <button type="button" onClick={reload}>查詢原筆</button>}
    {row && !unknown && (conflict && attempt
      ? <StatePanel kind="changed" viewed={attempt.viewed} current={summary(row)} differences={<>
          <p>{row.version === attempt.version ? "案件仍是原版，來源新版須另取原件核對。" : "請依上方最新原件重新判斷。"}
            {attempt.kind === "unknown" && "無法由新版本推定原命令的執行人。"}</p>
          <Decisions row={row} identity={identity} send={send}
            correctionOnly={row.version === attempt.version && rejected?.status === 412} />
        </>} />
      : <Decisions row={row} identity={identity} send={send} />)}
  </section>;
}

type Send = (row: Payable, decision: Decision) => void;

function confirmDecision(row: Payable, decision: Decision) {
  const v = row.voucher;
  const verifying = decision.action === "verification";
  const evidence = verifying
    ? `憑證 ${v.voucher_id} v${decision.voucher_version}，驗收 ${decision.acceptance_id} v${decision.acceptance_version}`
    : summary(row);
  return confirmImpact({
    subject: `${actions[decision.action]} · ${row.payable_id} · 供應商 ${v.supplier_id}`,
    version: `案件 ${row.etag} · ${evidence}`,
    amount: `原快照 ${v.gross.currency} ${v.gross.amount}`,
    effective: `費用期間 ${v.period_start} 至 ${v.period_end}`,
    consequence: verifying ? "依來源重新核對並撤銷既有送核，請核對回傳金額後再送核。"
      : decision.action === "submission" ? "鎖定試算政策，交由其他財會覆核人核准。" : "僅合成試算，核准後仍未支付，不會過帳。",
  });
}

function Decisions({ row, identity, send, correctionOnly }: {
  row: Payable; identity: Identity; send: Send; correctionOnly?: boolean;
}) {
  const [correct, setCorrect] = useState(false);
  const actor = identity.actor_id.toLowerCase();
  const self = actor === row.created_by || actor === row.submitted_by;
  const maker = actor === row.created_by && identity.roles.includes("finance_operator");
  const checker = !self && identity.roles.includes("finance_checker");
  if (row.status === "approved") return <ActionBar condition="應付已核准，僅供查閱。" />;

  if (maker && (row.status === "draft" || correct || correctionOnly)) {
    return <Verification row={row} decide={decision => send(row, decision)} cancel={correct ? () => setCorrect(false) : undefined} />;
  }
  const submit = row.status === "verified" && maker && row.voucher.budget_cleared && row.voucher.account_verified;
  const approve = row.status === "submitted" && checker && !correctionOnly;
  const action = submit ? "submission" : approve ? "approval" : undefined;
  return <>
    {maker && <button type="button" onClick={() => setCorrect(true)}>補件重新核對</button>}
    <ActionBar primary={action && { label: actions[action], run: () => send(row, { action }) }}
      condition={correctionOnly ? "來源已變更，請由製單人重新核對並送核。"
        : row.status === "submitted" ? (self ? "製單人及送核人不可自核。" : "等待財會覆核人核准。")
        : maker ? "請先補正預算與帳戶核實資料。" : "僅原製單人可核對及送核。"} />
  </>;
}

function Verification({ row, decide, cancel }: { row: Payable; decide: (decision: Decision) => void; cancel?: () => void }) {
  const prefix = useId();
  const [voucher, setVoucher] = useState(String(row.voucher.version));
  const [id, setId] = useState(row.acceptance?.acceptance_id ?? "");
  const [revision, setRevision] = useState(String(row.acceptance?.version ?? ""));
  const [checked, setChecked] = useState(false);
  const positive = (s: string) => /^[1-9]\d*$/.test(s) && Number.isSafeInteger(Number(s));
  const fields = [
    { label: "憑證版次", value: voucher, change: setVoucher, valid: positive(voucher) && Number(voucher) >= row.voucher.version },
    { label: "驗收 ID", value: id, change: setId, valid: validId(id.trim()) },
    { label: "驗收版次", value: revision, change: setRevision, valid: positive(revision) },
  ];
  const [first, ...rest] = fields.flatMap((field, i) => field.valid ? [] : [{ id: prefix + i, message: field.label }]);
  return <>
    {checked && first && <StatePanel kind="invalid" issues={[first, ...rest]} />}
    <div className="worklist-controls">{fields.map((field, i) =>
      <label key={field.label} htmlFor={prefix + i}>{field.label}
        <input id={prefix + i} value={field.value} onChange={e => field.change(e.target.value)} autoComplete="off"
          aria-invalid={checked && !field.valid} aria-describedby={checked && !field.valid ? prefix + i + "-error" : undefined} />
        {checked && !field.valid && <span id={prefix + i + "-error"}>{i === 1 ? "請輸入原驗收 UUID" : "請輸入有效的正整數版次"}</span>}
      </label>)}
      {cancel && <button type="button" onClick={cancel}>取消補件</button>}
    </div>
    <ActionBar condition="" primary={{ label: actions.verification, run: () => {
      setChecked(true);
      if (!first) decide({ action: "verification", voucher_version: Number(voucher),
        acceptance_id: id.trim().toLowerCase(), acceptance_version: Number(revision) });
    } }} />
  </>;
}
