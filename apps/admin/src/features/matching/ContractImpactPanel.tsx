import { useEffect, useState } from "react";
import type { ScreenProps } from "../../screens/common";
import { StatePanel } from "../../shell/states";
import { instantMicros } from "../analytics/AnalyticsTime";
import { reasonText, timestamp } from "./ClarificationDrawer";
import { denied, isRecord, positiveInteger, reference, requestScope, type MatchingView } from "./MatchingScreen";
import { handlingLabels, type Handling, type Judgement } from "./judgements";

const conclusions = { supported: "支持", not_supported: "不支持", undetermined: "無法判斷" };
const followUps = {
  contract_adjustment_review: "檢討契約調整", upgrade_not_supported: "升級申辦不符合，原契約另行判斷",
  own_terms_review: "依原契約條件另行判斷", awaiting_data: "待補資料",
};
const inForce = {
  pending_company_acceptance: "待公司承接", accepted: "公司已承接", effective: "生效中", suspended: "暫停中",
};
const ended = { expired: "已到期", terminated: "已終止" };
const unknownReasons = {
  unavailable: "暫時無法取得契約資料", incomplete: "契約資料不完整",
  expired: "契約資料已過期", unverified: "無法驗證契約資料",
};
const riskLabels: Record<string, string> = { low: "低", moderate: "中", high: "高", very_high: "很高" };

interface Conclusion { conclusion: keyof typeof conclusions; reason: string }
interface ModelSide extends Conclusion { listing_version: number | null; risk_level: string | null }
interface Model { portfolio_ref: string; previous: ModelSide; current: ModelSide; changed: boolean }
interface LinkedModel {
  portfolio_ref: string; previous: Conclusion; current: Conclusion;
  affected: boolean; follow_up: keyof typeof followUps | null;
}
interface Basis {
  evaluation_version: number; evaluated_at: string; rule_version: string; profile_version: string | null;
}
interface Contract { id: string; version: number; status: keyof typeof inForce; portfolios: LinkedModel[] }
interface OtherContract { id: string; version: number; status: keyof typeof inForce; service_codes: string[] }
interface EndedContract { id: string; version: number; status: keyof typeof ended; portfolio_refs: string[] }
interface Upgrade { id: string; version: number; preceding_contract_id: string; portfolios: LinkedModel[] }
interface Group<T> { items: T[]; count: number }
interface Comparison {
  previous: Basis; current: Basis; is_latest: boolean; stale: boolean; portfolios: Model[];
}
interface Known {
  status: "known";
  association_snapshot: { source_version: number; observed_at: string; valid_until: string };
  affected_contracts: Group<Contract>; unaffected_contracts: Group<Contract>;
  other_contracts: Group<OtherContract>; ended_contracts: Group<EndedContract>; upgrade_requests: Group<Upgrade>;
}
type Impact = Comparison & (Known | { status: "unknown"; reason: keyof typeof unknownReasons });
type Result = { kind: "idle" | "loading" } | { kind: "denied" | "failed"; reference: string }
  | { kind: "ready"; data: Impact };

const oneOf = (labels: object, value: unknown) => typeof value === "string" && Object.hasOwn(labels, value);
const text = (value: unknown): value is string => typeof value === "string" && value.trim() !== "";
const instant = (value: unknown): value is string => typeof value === "string" && instantMicros(value) !== null;

function validConclusion(row: unknown): row is Record<string, unknown> {
  return isRecord(row) && oneOf(conclusions, row.conclusion) && text(row.reason);
}

function validSide(row: unknown) {
  return validConclusion(row) && (row.listing_version === null || positiveInteger(row.listing_version))
    && (row.risk_level === null || text(row.risk_level));
}

function validModel(row: unknown) {
  return isRecord(row) && text(row.portfolio_ref) && validSide(row.previous) && validSide(row.current)
    && typeof row.changed === "boolean";
}

function validBasis(row: unknown, version: number) {
  return isRecord(row) && row.evaluation_version === version && instant(row.evaluated_at)
    && text(row.rule_version) && (row.profile_version === null || text(row.profile_version));
}

// Only a supported model needs no follow-up, so a row cannot contradict its own conclusion.
function validLinkedModel(row: unknown) {
  return isRecord(row) && text(row.portfolio_ref) && validConclusion(row.previous) && validConclusion(row.current)
    && row.affected === (row.current.conclusion !== "supported")
    && (row.affected ? oneOf(followUps, row.follow_up) : row.follow_up === null);
}

function group(value: unknown, valid: (row: Record<string, unknown>) => boolean): Record<string, unknown>[] | null {
  return isRecord(value) && Array.isArray(value.items) && value.count === value.items.length
    && value.items.every(row => isRecord(row) && text(row.id) && positiveInteger(row.version) && valid(row))
    ? value.items : null;
}

function linkedModels(row: Record<string, unknown>) {
  return Array.isArray(row.portfolios) && row.portfolios.length > 0 && row.portfolios.every(validLinkedModel);
}

function reaches(row: Record<string, unknown>) {
  return (row.portfolios as LinkedModel[]).some(model => model.affected);
}

// One malformed, repeated or misplaced link leaves every list unproven.
function validLinks(data: Record<string, unknown>) {
  const source = data.association_snapshot;
  if (data.reason !== null || !isRecord(source) || source.complete !== true || !positiveInteger(source.source_version)
    || !instant(source.observed_at) || !instant(source.valid_until)) return false;
  const affected = group(data.affected_contracts, row => oneOf(inForce, row.status) && linkedModels(row) && reaches(row));
  const unaffected = group(data.unaffected_contracts, row => oneOf(inForce, row.status) && linkedModels(row) && !reaches(row));
  const closed = group(data.ended_contracts, row => oneOf(ended, row.status)
    && Array.isArray(row.portfolio_refs) && row.portfolio_refs.every(text));
  // A contract without a model is neither affected nor cleared by these evaluations.
  const other = group(data.other_contracts, row => oneOf(inForce, row.status) && row.follow_up === "own_terms_review"
    && Array.isArray(row.service_codes) && row.service_codes.length > 0 && row.service_codes.every(text));
  if (!affected || !unaffected || !other || !closed) return false;
  const rows = [...affected, ...unaffected, ...other, ...closed];
  const contracts = new Set(rows.map(row => row.id));
  const upgrades = group(data.upgrade_requests, row => linkedModels(row) && contracts.has(row.preceding_contract_id));
  return contracts.size === rows.length && !!upgrades && new Set(upgrades.map(row => row.id)).size === upgrades.length;
}

function validImpact(data: unknown, subject: string, previous: number, current: number): data is Impact {
  if (!isRecord(data) || data.customer_id !== subject || !validBasis(data.previous, previous)
    || !validBasis(data.current, current) || typeof data.is_latest !== "boolean" || typeof data.stale !== "boolean"
    || !Array.isArray(data.portfolios) || !data.portfolios.every(validModel)) return false;
  if (data.status === "known") return validLinks(data);
  return data.status === "unknown" && oneOf(unknownReasons, data.reason)
    && [data.association_snapshot, data.affected_contracts, data.unaffected_contracts, data.other_contracts, data.ended_contracts,
      data.upgrade_requests].every(value => value === null);
}

interface PanelProps {
  fetcher: typeof fetch;
  identity: ScreenProps["identity"];
  scope: string;
  endpoint: string;
  subject: string;
  view: MatchingView;
  historical: boolean;
  onDenied: (reference: string) => void;
  draft: HandlingDraft;
  onDraft: (draft: HandlingDraft) => void;
  onPropose?: (judgement: Judgement) => void;
}

export interface HandlingDraft { contract_id: string; handling: string; reason: string }

// Contract links describe today only. A historical evaluation never reads them.
export function ContractImpactPanel({ view, historical, ...request }: PanelProps) {
  const current = view.evaluation_version;
  if (current === null) return null;
  const previous = Math.max(0, ...view.history.map(run => run.evaluation_version).filter(version => version < current));
  return <section className="work-item" aria-labelledby="contract-impact-title">
    <h4 id="contract-impact-title">重評對契約與既有服務的影響</h4>
    {historical ? <p>契約資料只反映查詢當下，不是這次歷史評估的依據。請回目前版本查詢。</p>
      : previous === 0 ? <p>沒有較早的評估可比較，契約影響未知。</p>
      : <CurrentImpact {...request} view={view} previous={previous} current={current} />}
  </section>;
}

function CurrentImpact({ fetcher, identity, scope, endpoint, subject, view, previous, current, onDenied, draft, onDraft, onPropose }:
  Omit<PanelProps, "historical"> & { previous: number; current: number }) {
  const [result, setResult] = useState<Result>({ kind: "idle" });
  const [reads, setReads] = useState(0);
  const read = () => setReads(value => value + 1);

  useEffect(() => {
    if (reads === 0) return;
    const controller = new AbortController();
    const replaced = controller.signal;
    // A timeout is a failed read. Only a replaced request is silent.
    const signal = AbortSignal.any([replaced, AbortSignal.timeout(30_000)]);
    async function load() {
      let code = "MATCHING_CONTRACT_IMPACT";
      try {
        const response = await fetcher(
          `${endpoint}/contract-impact?previous_version=${previous}&current_version=${current}`,
          { signal, cache: "no-store" });
        if (replaced.aborted) return;
        code = reference(response);
        if (denied(response)) {
          const problem: unknown = await response.json().catch(() => null);
          if (replaced.aborted) return;
          // The contract source can refuse a reviewer who may still read the evaluation.
          if (response.status === 403 && isRecord(problem) && problem.code === "matching_contract_access_denied") {
            setResult({ kind: "denied", reference: code });
          } else onDenied(code);
          return;
        }
        const data: unknown = response.status === 200 ? await response.json() : null;
        if (replaced.aborted) return;
        if (!validImpact(data, subject, previous, current)) {
          setResult({ kind: "failed", reference: code });
          return;
        }
        const verified = await requestScope(identity, endpoint, signal);
        if (replaced.aborted) return;
        if (verified === scope) setResult({ kind: "ready", data });
        else onDenied("MATCHING_IDENTITY");
      } catch {
        if (!replaced.aborted) setResult({ kind: "failed", reference: code });
      }
    }
    setResult({ kind: "loading" });
    void load();
    return () => controller.abort();
  }, [current, endpoint, fetcher, identity, onDenied, previous, reads, scope, subject]);

  useEffect(() => {
    if (result.kind !== "ready" || result.data.status !== "known") return;
    const { data } = result;
    const expires = Date.parse(data.association_snapshot.valid_until);
    let timer: number;
    function checkExpiry() {
      const remaining = expires - Date.now();
      if (remaining > 0) timer = window.setTimeout(checkExpiry, Math.min(remaining, 2147483647));
      else setResult({ kind: "ready", data: {
        previous: data.previous, current: data.current, is_latest: data.is_latest, stale: data.stale,
        portfolios: data.portfolios, status: "unknown", reason: "expired",
      } });
    }
    checkExpiry();
    return () => window.clearTimeout(timer);
  }, [result]);

  switch (result.kind) {
    case "idle": return <>
      <p>尚未查詢評估 {previous} 與評估 {current} 之間的契約影響。</p>
      <button type="button" className="worklist-reload" onClick={read}>查詢受影響契約</button>
    </>;
    case "loading": return <StatePanel kind="loading" title="查詢受影響契約中" />;
    case "denied": return <StatePanel kind="denied" title="無權限讀取客戶契約" reference={result.reference} />;
    case "failed": return <StatePanel kind="failed" title="契約影響未知" reference={result.reference} retry={read} />;
    case "ready": return <>
      <ImpactDetails data={result.data} view={view} />
      {result.data.status === "known" && result.data.is_latest && !result.data.stale && onPropose
        && <HandlingForm data={result.data} draft={draft} onDraft={onDraft} onPropose={onPropose} />}
      <button type="button" className="worklist-reload" onClick={read}>重新查詢受影響契約</button>
    </>;
  }
}

function ImpactDetails({ data, view }: { data: Impact; view: MatchingView }) {
  const { previous, current } = data;
  if (!data.is_latest) {
    return <p role="alert">評估 {current.evaluation_version} 已不是最新評估，契約影響未知。請重新整理目前評估後再查詢。</p>;
  }
  const names = new Map(view.candidates.map(row => [row.portfolio_ref, row.name]));
  const model = (ref: string) => names.get(ref)?.trim() ? `${names.get(ref)}（${ref}）` : ref;
  const basis = (row: Basis) => <>評估 {row.evaluation_version} · {timestamp(row.evaluated_at)}
    <div>規則版本 {row.rule_version} · Profile 版本 {row.profile_version ?? "尚未取得"}</div></>;
  const changed = data.portfolios.filter(row => row.changed);
  const known = data.status === "known" ? data : null;
  const source = known?.association_snapshot;
  return <>
    {data.stale && <p role="alert">來源資料在評估 {current.evaluation_version} 之後已有變動，以下結果需重新評估後再確認。</p>}
    {data.status === "unknown" && <p role="status" className="unknown-result">
      契約影響未知，{unknownReasons[data.reason]}。請重新查詢，不可視為沒有影響。</p>}
    <dl>
      <div><dt>前次評估</dt><dd>{basis(previous)}</dd></div>
      <div><dt>本次評估</dt><dd>{basis(current)}</dd></div>
      <div><dt>契約資料時點</dt><dd>{source ? timestamp(source.observed_at) : "尚未取得"}</dd></div>
      <div><dt>契約來源版本與有效期限</dt><dd>{source
        ? `${source.source_version} · ${timestamp(source.valid_until)}` : "尚未取得"}</dd></div>
    </dl>
    {known && <>
      {known.affected_contracts.count > 0 && <p role="status"><strong>既有服務待決</strong> · 受影響契約 {
        known.affected_contracts.count} 件，請逐件提出處理建議。其餘服務照常，重評不會終止契約或下單賣出。</p>}
      <Links title="受影響契約" rows={known.affected_contracts.items} model={model}
        describe={row => inForce[row.status]} />
      <Links title="不受影響服務" rows={known.unaffected_contracts.items} model={model}
        describe={row => inForce[row.status]} />
      {known.other_contracts.count > 0 && <>
        <p>未使用模型的契約 {known.other_contracts.count} 件，依原契約條件另行判斷。</p>
        <ul>{known.other_contracts.items.map(row => <li key={row.id}>
          {row.id} · 版本 {row.version} · {inForce[row.status]} · {row.service_codes.join("、")}</li>)}</ul>
      </>}
      <Links title="升級申辦" rows={known.upgrade_requests.items} model={model}
        describe={row => `原契約 ${row.preceding_contract_id}`} />
      {known.ended_contracts.count > 0 && <>
        <p>已結束契約 {known.ended_contracts.count} 件，重評不會恢復其效力。</p>
        <ul>{known.ended_contracts.items.map(row => <li key={row.id}>
          {row.id} · 版本 {row.version} · {ended[row.status]} · {row.portfolio_refs.map(model).join("、") || "未使用模型"}</li>)}</ul>
      </>}
    </>}
    {changed.length === 0 ? <p>兩次評估的模型條件相同。</p> : <table className="data">
      <caption>模型條件變動 {changed.length} 項</caption>
      <thead><tr><th scope="col">模型</th><th scope="col">前次評估</th><th scope="col">本次評估</th></tr></thead>
      <tbody>{changed.map(row => <tr key={row.portfolio_ref}>
        <th scope="row">{model(row.portfolio_ref)}</th>
        {[row.previous, row.current].map((side, index) => <td key={index}>{conclusionText(side)}
          <div>上架版 {side.listing_version ?? "尚未取得"} · 風險 {side.risk_level === null ? "尚未取得"
            : riskLabels[side.risk_level] ?? `未知（${side.risk_level}）`}</div></td>)}
      </tr>)}</tbody>
    </table>}
  </>;
}

// A proposal only. The contract owner decides, and nothing here changes a contract or an entitlement.
function HandlingForm({ data, draft, onDraft, onPropose }: {
  data: Known; draft: HandlingDraft; onDraft: (draft: HandlingDraft) => void; onPropose: (judgement: Judgement) => void;
}) {
  const contracts = [...data.affected_contracts.items, ...data.unaffected_contracts.items, ...data.other_contracts.items];
  if (contracts.length === 0) return null;
  const contract = contracts.find(row => row.id === draft.contract_id);
  const ready = contract && Object.hasOwn(handlingLabels, draft.handling) && draft.reason.trim();
  return <form aria-label="既有服務處理建議" onSubmit={event => {
    event.preventDefault();
    if (ready) onPropose({ action: "propose_service_handling", reason: draft.reason.trim(), contract_id: contract.id,
      handling: draft.handling as Handling });
  }}>
    <label>契約<select required value={contract?.id ?? ""} onChange={event => onDraft({ ...draft, contract_id: event.target.value })}>
      <option value="">請選擇</option>
      {contracts.map(row => <option key={row.id} value={row.id}>{row.id}（{inForce[row.status]}）</option>)}
    </select></label>
    <label>建議處理<select required value={draft.handling} onChange={event => onDraft({ ...draft, handling: event.target.value })}>
      <option value="">請選擇</option>
      {Object.entries(handlingLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select></label>
    <label>建議理由<textarea required maxLength={1000} value={draft.reason}
      onChange={event => onDraft({ ...draft, reason: event.target.value })} /></label>
    <p>送出後，契約作業員的「我的工作」會列出此建議與理由，由對方依契約核定。建議本身不會變更契約。</p>
    <button type="submit" disabled={!ready}>提出處理建議</button>
  </form>;
}

function conclusionText({ conclusion, reason }: Conclusion) {
  return `${conclusions[conclusion]} · ${reason === "portfolio_not_evaluated" ? "該次評估未涵蓋此模型" : reasonText(reason)}`;
}

function Links<T extends Contract | Upgrade>({ title, rows, model, describe }: {
  title: string; rows: T[]; model: (ref: string) => string; describe: (row: T) => string;
}) {
  if (rows.length === 0) return <p>{title} 0 件</p>;
  return <table className="data">
    <caption>{title} {rows.length} 件</caption>
    <thead><tr><th scope="col">編號與狀態</th><th scope="col">模型</th><th scope="col">前次結論</th>
      <th scope="col">本次結論</th><th scope="col">後續</th></tr></thead>
    {rows.map(row => <tbody key={row.id}>{row.portfolios.map((item, index) => <tr key={item.portfolio_ref}>
      {index === 0 && <th scope="rowgroup" rowSpan={row.portfolios.length}>{row.id}
        <div>版本 {row.version} · {describe(row)}</div></th>}
      <td>{model(item.portfolio_ref)}</td>
      <td>{conclusionText(item.previous)}</td>
      <td>{conclusionText(item.current)}</td>
      <td>{item.follow_up === null ? "不受影響" : followUps[item.follow_up]}</td>
    </tr>)}</tbody>)}
  </table>;
}
