import { useId, useLayoutEffect, useRef, useState } from "react";
import { StatePanel } from "../../shell/states";
import { MemberPortfolioApi, MemberWorkspaceError } from "./api";
import type { BenchmarkReference, DecisionReference, ExecutionOutcomeView, Workspace } from "./types";

const ADOPTION_TEXT: Record<string, string> = { unknown: "尚無採納回報", adopted: "已採納", not_adopted: "未採納" };

const UNAVAILABLE_TEXT: Record<string, string> = {
  no_provider: "實際執行與報酬未知（尚未接上可信來源）",
  no_source: "實際執行與報酬未知（尚無可信來源紀錄）",
  access_denied: "沒有權限查閱此成交證據",
  provider_unavailable: "來源暫時無法連線，請稍後再試",
  invalid_source: "來源資料不完整或矛盾，已停止顯示細節",
};

const GAP_TEXT: Record<string, string> = {
  execution: "缺成交證據", period: "缺期間", valuation: "缺估值", cash_flow: "缺入出金",
  // Covers both "this period's costs are missing" and "this period's costs
  // are present but the historical cost chain feeding it is not complete" --
  // the API collapses both into the same `costs` gap with no amount, so the
  // wording must not claim only the current period's figure is missing.
  costs: "歷史成本或當期費用資料不完整",
};

const CORRECTION_TEXT: Record<string, string> = {
  fill_cancelled: "本版已撤銷先前成交", valuation_adjusted: "對帳期間或金額已更正", other: "本版內容已更正",
};

function money(minor: number, currency: string) {
  const sign = minor < 0 ? "-" : "";
  return `${currency} ${sign}${(Math.abs(minor) / 100).toFixed(2)}`;
}

function bps(value: number) {
  const sign = value < 0 ? "-" : "";
  return `${sign}${(Math.abs(value) / 100).toFixed(2)}%`;
}

type View =
  | { kind: "loading" }
  | { kind: "ready"; outcome: ExecutionOutcomeView }
  | { kind: "denied" }
  | { kind: "changed" }
  | { kind: "failed" };

// Mirrors ReportEvidencePanel's useReportEvidence: one on-demand read at a
// time, owned by the whole workspace, cancelled whenever the fetcher or the
// workspace snapshot it was read against changes -- never the decision row
// alone -- so a late response from a previous member or login can never
// surface under a newer work context.
export function useExecutionOutcome(api: MemberPortfolioApi, workspace: Workspace | null, onExpired: () => void) {
  const [selection, setSelection] = useState<{ row: DecisionReference; purpose: "service" | "internal_business_analysis"; view: View }>();
  const [staleWorkspace, setStaleWorkspace] = useState(false);
  const current = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    setSelection(undefined);
    setStaleWorkspace(false);
    return () => current.current?.abort();
  }, [api, workspace]);

  function close() {
    current.current?.abort();
    setSelection(undefined);
  }

  async function read(row: DecisionReference, purpose: "service" | "internal_business_analysis" = "service") {
    if (!workspace) return;
    current.current?.abort();
    if (staleWorkspace) {
      setSelection({ row, purpose, view: { kind: "changed" } });
      return;
    }
    const controller = new AbortController();
    current.current = controller;
    const { signal } = controller;
    setSelection({ row, purpose, view: { kind: "loading" } });
    try {
      const outcome = purpose === "internal_business_analysis"
        ? await api.commercialExecutionOutcome(workspace.contract_id, row.decision_id, signal)
        : await api.executionOutcome(workspace.contract_id, row.decision_id, signal);
      if (signal.aborted) return;
      if (
        purpose === "service"
        && (outcome.adoption_status !== row.adoption_status || outcome.execution_status !== row.execution_status)
      ) {
        setStaleWorkspace(true);
        setSelection({ row, purpose, view: { kind: "changed" } });
        return;
      }
      setSelection({ row, purpose, view: { kind: "ready", outcome } });
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof MemberWorkspaceError && error.status === 401) {
        close();
        onExpired();
        return;
      }
      if (error instanceof MemberWorkspaceError && error.status === 409) {
        setStaleWorkspace(true);
        setSelection({ row, purpose, view: { kind: "changed" } });
        return;
      }
      if (error instanceof MemberWorkspaceError && [403, 404].includes(error.status)) {
        setSelection({ row, purpose, view: { kind: "denied" } });
        return;
      }
      setSelection({ row, purpose, view: { kind: "failed" } });
    }
  }

  return { selection, read, close };
}

export function ExecutionOutcomesPanel({ row, outcome, onWorkspaceChanged, showCommercial = false }: {
  row: DecisionReference;
  outcome: ReturnType<typeof useExecutionOutcome>;
  onWorkspaceChanged: () => void;
  showCommercial?: boolean;
}) {
  const panelId = useId();
  const activeSelection = outcome.selection?.row === row ? outcome.selection : undefined;
  const view = activeSelection?.view;
  const openService = () => void outcome.read(row, "service");
  const openCommercial = () => void outcome.read(row, "internal_business_analysis");
  const requery = () => onWorkspaceChanged();
  return <>
    <div className="member-actions">
      <button type="button" aria-expanded={activeSelection?.purpose === "service"} aria-controls={activeSelection?.purpose === "service" ? panelId : undefined}
        aria-label={`${activeSelection?.purpose === "service" ? "收合" : "檢視"}實績證據・決策 ${row.decision_id}`}
        onClick={activeSelection?.purpose === "service" ? outcome.close : openService}>
        {activeSelection?.purpose === "service" ? "收合實績證據" : "檢視實績證據"}
      </button>
      {showCommercial && <button type="button"
        aria-expanded={activeSelection?.purpose === "internal_business_analysis"}
        aria-controls={activeSelection?.purpose === "internal_business_analysis" ? panelId : undefined}
        onClick={activeSelection?.purpose === "internal_business_analysis" ? outcome.close : openCommercial}>
        {activeSelection?.purpose === "internal_business_analysis" ? "收合商業分析實績" : "檢視商業分析實績"}
      </button>}
    </div>
    {view && <section id={panelId} aria-label={activeSelection?.purpose === "internal_business_analysis" ? "內部商業分析實績" : "實績證據"}>
      {view.kind === "loading" && <StatePanel kind="loading" title="正在查閱實績證據" />}
      {view.kind === "denied" && <StatePanel kind="denied" title="沒有權限查閱此實績證據" reference={row.decision_id} />}
      {view.kind === "failed" && <StatePanel kind="failed" title="實績證據讀取失敗" reference={row.decision_id} retry={activeSelection?.purpose === "internal_business_analysis" ? openCommercial : openService} />}
      {view.kind === "changed" && <p role="alert">工作區於查詢期間已變更，請重新查詢。 <button type="button" onClick={requery}>重新查詢</button></p>}
      {view.kind === "ready" && <OutcomeFields data={view.outcome} />}
    </section>}
  </>;
}

function BenchmarkCard({ title, item }: { title: string; item: BenchmarkReference }) {
  return <section aria-label={title}>
    <h6>{title}</h6>
    <dl className="member-fields">
      <div><dt>參照識別</dt><dd>{item.reference_id}</dd></div>
      <div><dt>名稱</dt><dd>{item.label}</dd></div>
      {item.period_start && item.period_end && <div><dt>期間</dt><dd>{item.period_start} ～ {item.period_end}</dd></div>}
      <div><dt>報酬率（僅供分欄參考，不取代本人實績）</dt><dd>{item.return_bps != null ? `${bps(item.return_bps)}（${item.policy_status}）` : "未知"}</dd></div>
    </dl>
  </section>;
}

function OutcomeFields({ data }: { data: ExecutionOutcomeView }) {
  const originalCurrency = data.original_currency ?? data.currency;
  const previousCurrency = data.previous_currency ?? data.currency;
  const showOriginal = data.version != null && data.version > 1
    && (
      (data.original_net_profit_minor != null && !!originalCurrency)
      || (data.previous_net_profit_minor != null && !!previousCurrency)
    );
  const returnPolicyLabel = data.return_method_status === "approved" ? "已核定" : `方法待核定 ${data.return_method_status ?? "TBD"}`;
  return <>
    {/* 本人自述與可信成交分行顯示，互不推導、互不合併。 */}
    <section aria-label="本人自述">
      <h5>{data.purpose === "internal_business_analysis" ? "本人自述（商業分析用途不帶入）" : "本人自述"}</h5>
      <dl className="member-fields">
        <div><dt>採納結果</dt><dd>{ADOPTION_TEXT[data.adoption_status]}</dd></div>
        <div><dt>執行狀態（自述）</dt><dd>{data.execution_status === "member_reported" ? "已自述執行" : "尚無自述"}</dd></div>
        {data.reported_at && <div><dt>自述時間</dt><dd>{data.reported_at}</dd></div>}
        {data.reported_execution_at && <div><dt>本人回報執行時間</dt><dd>{data.reported_execution_at}</dd></div>}
      </dl>
    </section>
    <section aria-label="可信成交">
      <h5>{data.purpose === "internal_business_analysis" ? "可信成交（內部商業分析）" : "可信成交"}</h5>
      {data.unavailable && <p>{UNAVAILABLE_TEXT[data.unavailable] ?? "實際執行與報酬未知"}</p>}
      {!data.unavailable && data.version == null && <p>實際執行與報酬未知（無成交證據）</p>}
      {!data.unavailable && data.version != null && <dl className="member-fields">
        <div><dt>驗證來源</dt><dd>{data.source_kind === "verified_member_statement" ? "已驗證本人對帳單" : data.source_kind ?? "未提供"}</dd></div>
        {data.verified_execution == null && <div><dt>目前成交</dt><dd>目前無有效成交，實際執行與報酬未知</dd></div>}
        {data.observed_at && <div><dt>資料時點</dt><dd>{data.observed_at}</dd></div>}
        {data.period_start && data.period_end && <div><dt>對帳期間</dt><dd>{data.period_start} ～ {data.period_end}</dd></div>}
        <div><dt>計算方法</dt><dd>{data.method ?? "未提供"}</dd></div>
        {data.gaps.length > 0 && <div><dt>缺資料清單</dt><dd>{data.gaps.map(gap => GAP_TEXT[gap] ?? gap).join("、")}</dd></div>}
        <div><dt>期間淨損益</dt><dd>{
          data.net_profit_minor != null && data.currency
            ? money(data.net_profit_minor, data.currency)
            : "缺資料，不顯示精準總獲利"
        }</dd></div>
        {data.member_return_bps != null && <div><dt>本人期間報酬率</dt><dd>{bps(data.member_return_bps)}（{returnPolicyLabel}）</dd></div>}
        {data.change_minor != null && data.currency && <div><dt>與前次報表差額</dt><dd>{money(data.change_minor, data.currency)}</dd></div>}
        <div><dt>版本</dt><dd>{data.version}{data.previous_version != null ? `（前版 ${data.previous_version}）` : ""}</dd></div>
        {data.correction_reason && <div><dt>更正類型</dt><dd>{CORRECTION_TEXT[data.correction_reason] ?? data.correction_reason}</dd></div>}
        {data.evidence_ref && <div><dt>證據雜湊參照</dt><dd>{data.evidence_ref}</dd></div>}
      </dl>}
      {showOriginal && <section aria-label="原版與更正版對照">
        <h6>原版與更正版對照</h6>
        <div className="member-comparison-grid">
          {data.original_net_profit_minor != null && originalCurrency && <dl className="member-fields">
            <div><dt>原版（第 {data.original_version ?? 1} 版）期間淨損益</dt><dd>{money(data.original_net_profit_minor, originalCurrency)}</dd></div>
            {data.original_period_start && data.original_period_end && <div><dt>原版期間</dt><dd>{data.original_period_start} ～ {data.original_period_end}</dd></div>}
          </dl>}
          {data.previous_net_profit_minor != null && previousCurrency && data.previous_version != null && data.previous_version !== data.original_version && <dl className="member-fields">
            <div><dt>前版（第 {data.previous_version} 版）期間淨損益</dt><dd>{money(data.previous_net_profit_minor, previousCurrency)}</dd></div>
            {data.previous_period_start && data.previous_period_end && <div><dt>前版期間</dt><dd>{data.previous_period_start} ～ {data.previous_period_end}</dd></div>}
          </dl>}
        </div>
      </section>}
    </section>
    {(data.model_reference || data.pool_reference) && <section aria-label="模型與投資公司 pool 分欄參照">
      <h5>模型與投資公司 pool 參照（與本人實績分欄）</h5>
      <div className="member-comparison-grid">
        {data.model_reference && <BenchmarkCard title="模型組合參照" item={data.model_reference} />}
        {data.pool_reference && <BenchmarkCard title="投資公司 pool 參照" item={data.pool_reference} />}
      </div>
    </section>}
  </>;
}
