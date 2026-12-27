import { useEffect, useRef, useState } from "react";
import { taipeiTime } from "../../shell/runtime";
import { StatePanel } from "../../shell/states";
import { M13ApiError } from "../service_cases/api";
import type { ServiceCostGap, ServiceCostItem, ServiceCosts } from "../service_cases/types";
import type { ServiceWorkspaceApi, ServiceWorkspaceCase } from "./api";

const gaps: Record<ServiceCostGap, string> = {
  no_fulfillment: "尚無履約紀錄",
  incomplete_finance_evidence: "財會證據不完整",
  missing_approved_rate: "缺少核定費率",
  incomplete_allocation: "分攤資料不完整",
  zero_denominator: "分攤權重合計為零",
  ambiguous_work_time: "工時可能重複，待核對",
};

type ReadState =
  | { kind: "idle" | "loading" }
  | { kind: "ready"; costs: ServiceCosts }
  | { kind: "denied" | "failed"; title: string; reference: string };

// FetchM13Api types the JSON but does not validate it at runtime. Reject contradictory
// amounts locally without estimating, rounding or recomputing any of the server's figures.
function hasCostEvidence(costs: ServiceCosts, serviceCase: ServiceWorkspaceCase) {
  const actual = costs.status === "actual";
  const record = (value: unknown) => value !== null && typeof value === "object" && !Array.isArray(value);
  const text = (value: unknown): value is string => typeof value === "string" && value.trim().length > 0;
  const positive = (value: number) => Number.isSafeInteger(value) && value > 0;
  const timestamp = (value: string) => text(value)
    && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)$/.test(value)
    && Number.isFinite(Date.parse(value));
  const money = (value: string | null) => value === null
    ? !actual
    : text(value) && /^\d{1,14}(?:\.\d{1,6})?$/.test(value);
  const digest = (value: string) => text(value) && /^[0-9a-f]{64}$/.test(value);

  if (!Array.isArray(costs.gaps) || !Array.isArray(costs.items)
      || costs.method !== "weighted_largest_remainder_v1"
      || (costs.revision === null ? actual : !digest(costs.revision))
      || (costs.finance_version === null ? actual : !positive(costs.finance_version))
      || (costs.currency === null ? actual : !text(costs.currency) || !/^[A-Z]{3}$/.test(costs.currency))) return false;
  if (actual) {
    if (!money(costs.total) || costs.gaps.length || !costs.items.length) return false;
  } else if ((costs.status !== "unknown" && costs.status !== "estimated") || costs.total !== null || !costs.gaps.length
      || (costs.status === "estimated" && (costs.estimate == null || costs.currency === null))
      || costs.gaps.some(gap => !text(gap) || !Object.hasOwn(gaps, gap))) return false;

  if (![costs.budget, costs.estimate].every(value => value == null || money(value))) return false;

  // One case can cover several service lines unless the original case pins one. Administrative work has none,
  // and may be older than the case's contract link or its move to the advisory queue.
  return costs.items.every(item => {
    if (!record(item) || !text(item.fulfillment_id) || !positive(item.version)
        || !text(serviceCase.customer_id) || (item.contract_id !== serviceCase.linked_contract_id && (item.contract_id !== null || item.contract_service_id !== null))
        || (item.contract_service_id === null) !== (item.entitlement_id === null)
        || (item.contract_service_id !== null && (!text(item.contract_id) || !text(item.contract_service_id) || !text(item.entitlement_id)
          || (serviceCase.contract_service_id && item.contract_service_id !== serviceCase.contract_service_id)))
        || !text(item.performed_by)
        || !positive(item.minutes_spent) || item.minutes_spent > 1440
        || !timestamp(item.occurred_at) || !timestamp(item.recorded_at) || !money(item.labor)) return false;

    const { rate } = item;
    if (rate === null) {
      if (actual) return false;
    } else if (!record(rate) || !text(rate.source_id) || !positive(rate.version)
        || !timestamp(rate.valid_from) || !timestamp(rate.valid_until)
        || rate.per_minute === null || !money(rate.per_minute)) return false;

    return Array.isArray(item.allocations) && item.allocations.every(row =>
      record(row) && text(row.activity_id) && text(row.source_id) && positive(row.version)
      && typeof row.policy_version === "string" && (!actual || text(row.policy_version))
      && typeof row.share_labor === "boolean" && digest(row.basis_sha256)
      && Number.isSafeInteger(row.weight) && row.weight >= 0
      && Number.isSafeInteger(row.denominator) && row.denominator >= row.weight
      && (!actual || row.denominator > 0) && money(row.amount) && money(row.share));
  });
}

function failure(error: unknown): ReadState {
  const problem = error instanceof M13ApiError ? error.problem : undefined;
  const reference = problem?.correlation_id ?? "未提供";
  switch (problem?.status) {
    case 401: return { kind: "denied", title: "請重新登入後查詢成本", reference };
    case 403: return { kind: "denied", title: "目前無權讀取原案成本", reference };
    case 404: return { kind: "failed", title: "查無可讀取的案件或成本版本", reference };
    case 409: return { kind: "failed", title: "成本來源版本衝突，請洽財會核對", reference };
    case 503: return { kind: "failed", title: "財會來源暫時無法連線，請稍後重查", reference };
    default: return { kind: "failed", title: "無法取得原案成本，請重新查詢", reference };
  }
}

function CostItem({ item }: { item: ServiceCostItem }) {
  const { rate } = item;
  return <li>
    <strong>履約原件 {item.fulfillment_id}・版本 {item.version}</strong>
    <p>{item.contract_service_id ? `契約 ${item.contract_id}・服務列 ${item.contract_service_id}・權益 ${item.entitlement_id}`
      : `行政客服投入・契約 ${item.contract_id ?? "未連結"}・不使用契約服務次數`}</p>
    <p>執行人 {item.performed_by}・{item.minutes_spent} 分鐘・履約 {taipeiTime(item.occurred_at)}・登錄 {taipeiTime(item.recorded_at)}</p>
    {rate ? <p>每分鐘費率 {rate.per_minute}・來源 {rate.source_id}・版本 {rate.version}・
      有效期間 {taipeiTime(rate.valid_from)} 至 {taipeiTime(rate.valid_until)}（不含）</p> : <p>核定費率未知</p>}
    <p>本案人工費 {item.labor ?? "未知"}</p>
    {item.allocations.length > 0 && <ul>{item.allocations.map(row => <li key={row.activity_id}>
      <p>活動 {row.activity_id}・費用來源 {row.source_id}・版本 {row.version}</p>
      <p>原費用 {row.amount ?? "未知"}・本案分攤 {row.share ?? "未知"}
        {row.budget != null && `・活動預算 ${row.budget}`}{row.estimate != null && `・活動暫估 ${row.estimate}`}</p>
      <p>分攤政策 {row.policy_version || "未提供"}・權重 {row.weight} / {row.denominator}・
        {row.share_labor ? "共用人工" : "未共用人工"}</p>
      <p>分攤依據摘要 {row.basis_sha256}</p>
    </li>)}</ul>}
  </li>;
}

function CostSummary({ costs }: { costs: ServiceCosts }) {
  return <>
    <p role="status">{costs.status === "actual"
      ? <strong>實際成本 {costs.total} {costs.currency}</strong>
      : costs.status === "estimated" ? <strong>暫估成本 {costs.estimate} {costs.currency}（費用未結，非實際成本）</strong>
      : <strong>成本總額未知</strong>}</p>
    {(costs.budget != null || costs.estimate != null) && <p>本案共同費用預算 {costs.budget ?? "未提供"}・含人工暫估 {costs.estimate ?? "未提供"}・
      實際 {costs.total ?? "未結"}</p>}
    {costs.gaps.length > 0 && <p className="unknown-result">待核對項目：{costs.gaps.map(gap => gaps[gap]).join("、")}</p>}
    <p>財會版本 {costs.finance_version ?? "未提供"}・幣別 {costs.currency ?? "未知"}</p>
    <p>成本版本摘要 {costs.revision ?? "未提供"}</p>
    {costs.items.length > 0 && <>
      <p>分攤方式 {costs.method}</p>
      <ol>{costs.items.map(item => <CostItem key={item.fulfillment_id} item={item} />)}</ol>
    </>}
  </>;
}

export function ServiceCostEvidence({ api, serviceCase }: {
  api: ServiceWorkspaceApi; serviceCase: ServiceWorkspaceCase;
}) {
  const [state, setState] = useState<ReadState>({ kind: "idle" });
  const [history, setHistory] = useState<string[]>([]);
  const [revision, setRevision] = useState<string>();
  const request = useRef(0);
  useEffect(() => () => { request.current++; }, []);

  // Keep only digests learned from this case. Every selection rechecks access on the server.
  async function read(selected?: string) {
    const current = ++request.current;
    setRevision(selected);
    setState({ kind: "loading" });
    try {
      const costs = await api.cases.getServiceCosts(serviceCase.id, selected);
      if (current !== request.current) return;
      const digest = costs.revision;
      if (costs.case_id !== serviceCase.id || costs.customer_id !== serviceCase.customer_id
          || (selected !== undefined && digest !== selected)) {
        setState({ kind: "failed", title: "成本資料與原案或指定版本不符", reference: "未提供" });
        return;
      }
      if (!hasCostEvidence(costs, serviceCase)) {
        setState({ kind: "failed", title: "無法核對原案成本證據，請重新查詢", reference: "未提供" });
        return;
      }
      if (digest) setHistory(known => known.includes(digest) ? known : [...known, digest]);
      setState({ kind: "ready", costs });
    } catch (error) {
      if (current !== request.current) return;
      const result = failure(error);
      if (result.kind === "denied") setHistory(selected ? [selected] : []);
      setState(result);
    }
  }

  const retry = () => void read(revision);
  return <section className="panel ux-service-stack" aria-label="原案成本" style={{ overflowWrap: "anywhere" }}>
    <h3>原案成本</h3>
    {history.length > 0 && <label className="ux-service-actions" style={{ minWidth: 0 }}>查詢版本
      <select value={revision ?? ""} className="worklist-reload" onChange={event => {
        const value = event.target.value;
        if (!value || history.includes(value)) void read(value || undefined);
      }}>
        <option value="">當前版本</option>
        {history.map(digest => <option key={digest} value={digest}>歷史版本 {digest}</option>)}
      </select>
    </label>}
    {state.kind !== "idle" && <p>{revision ? `指定歷史版本 ${revision}` : "當前版本"}</p>}
    {state.kind === "loading" && <StatePanel kind="loading" title="正在查詢原案成本" />}
    {state.kind === "denied" && <StatePanel kind="denied" title={state.title} reference={state.reference} />}
    {state.kind === "ready" && <CostSummary costs={state.costs} />}
    {state.kind === "failed"
      ? <StatePanel kind="failed" title={state.title} reference={state.reference} retry={retry} />
      : <div className="ux-service-actions">
        <button type="button" className="worklist-reload" disabled={state.kind === "loading"} onClick={retry}>
          {state.kind === "idle" ? "查看成本明細" : "重新查詢成本"}
        </button>
      </div>}
  </section>;
}
