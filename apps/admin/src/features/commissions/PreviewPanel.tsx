import React, { FormEvent, useRef, useState } from "react";
import { M12ApiError, type M12Api } from "./api";
import { failedState, matchesComparison, newIdempotencyKey } from "./viewState";
import type { CommissionLineSnapshot, CommissionPreview, ComparisonSide, PolicyComparison, ViewState } from "./types";

interface PreviewForm {
  policyId: string;
  compareId: string;
  periodStart: string;
  periodEnd: string;
  revenueCutoffAt: string;
  recognitionIds: string;
}

const emptyForm: PreviewForm = { policyId: "", compareId: "", periodStart: "", periodEnd: "", revenueCutoffAt: "", recognitionIds: "" };

type Result = CommissionPreview | PolicyComparison;

export function PreviewPanel({ api }: { api: M12Api }) {
  const [form, setForm] = useState<PreviewForm>(emptyForm);
  const [state, setState] = useState<ViewState<Result>>({ kind: "empty", message: "尚未試算。試算結果永遠不可直接付款。" });

  const generation = useRef(0);
  function edit(change: Partial<PreviewForm>) {
    generation.current++;
    setForm({ ...form, ...change });
    setState({ kind: "empty", message: "請依目前條件重新試算。" });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const current = ++generation.current;
    setState({ kind: "loading" });
    try {
      const body = {
        policy_id: form.policyId.trim().toLowerCase(),
        period_start: form.periodStart,
        period_end: form.periodEnd,
        revenue_cutoff_at: new Date(form.revenueCutoffAt).toISOString(),
        recognition_ids: form.recognitionIds.split(",").map(v => v.trim().toLowerCase()).filter(Boolean),
      };
      let value: Result;
      if ((event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "compare") {
        const request = { ...body, compare_policy_id: form.compareId.trim().toLowerCase() };
        const comparison = await api.comparePolicies?.(request, newIdempotencyKey());
        if (!comparison || !matchesComparison(request, comparison)) throw new Error("invalid comparison");
        value = comparison;
      } else {
        value = (await api.previewCommissions(body, newIdempotencyKey())).value;
        if (value.live_payable !== false || value.policy_id !== body.policy_id) throw new Error("invalid preview");
      }
      if (generation.current === current) setState({ kind: "ready", value });
    } catch (error) {
      if (generation.current !== current) return;
      if (error instanceof M12ApiError) setState(failedState<Result>(error));
      else setState({ kind: "empty", message: "結果未知或共同基礎無法核對，請重新試算。" });
    }
  }

  return (
    <section aria-labelledby="m12-preview-title" className="m12-panel">
      <h2 id="m12-preview-title">試算（純比較，不入正式台帳）</h2>
      <form onSubmit={submit} className="m12-form-grid" aria-label="執行試算">
        <label>policy_id（政策 A）<input required value={form.policyId} onChange={e => edit({ policyId: e.target.value })} /></label>
        {api.comparePolicies && <label>政策 B（並排試算必填）<input value={form.compareId} onChange={e => edit({ compareId: e.target.value })} /></label>}
        <label>期間起<input required type="date" value={form.periodStart} onChange={e => edit({ periodStart: e.target.value })} /></label>
        <label>期間迄<input required type="date" value={form.periodEnd} onChange={e => edit({ periodEnd: e.target.value })} /></label>
        <label>收入截止時間<input required type="datetime-local" value={form.revenueCutoffAt} onChange={e => edit({ revenueCutoffAt: e.target.value })} /></label>
        <label>recognition_ids（逗號分隔，留空＝全部）<input value={form.recognitionIds} onChange={e => edit({ recognitionIds: e.target.value })} /></label>
        <button type="submit">試算 A</button>
        {api.comparePolicies && <button type="submit" value="compare" disabled={!form.compareId.trim() ||
          form.compareId.trim().toLowerCase() === form.policyId.trim().toLowerCase()}>執行 A/B 並排試算</button>}
      </form>
      <PreviewResult state={state} />
    </section>
  );
}

function PreviewResult({ state }: { state: ViewState<Result> }) {
  if (state.kind === "loading") return <p role="status">試算中…</p>;
  if (state.kind === "empty") return <p>{state.message}</p>;
  if (state.kind === "denied") return <p role="alert">沒有權限執行試算。{state.correlationId && ` 追蹤碼：${state.correlationId}`}</p>;
  if (state.kind === "error") return <p role="alert">試算失敗，請確認條件後重試：{state.problem.code}（{state.problem.correlation_id}）</p>;
  if (state.kind === "processing") return <p role="status">處理中…</p>;
  const preview = "value" in state ? state.value : undefined;
  if (!preview) return null;
  if ("snapshot" in preview) return <Comparison result={preview} />;
  return <div aria-live="polite">
    <p role={preview.unapproved_assumptions.length ? "alert" : undefined}>
      live_payable：{preview.live_payable ? "是" : "否（試算不可付款）"}
      {preview.unapproved_assumptions.length > 0 && ` ・ 含未核定假設：${preview.unapproved_assumptions.join(", ")}`}
    </p>
    <p>control_total：{preview.control_total.amount} {preview.control_total.currency}</p>
    <div className="m12-table-scroll">
      <table>
        <caption>逐筆拆分（marketing + sales + company = base_pool，無 float 誤差）</caption>
        <thead><tr>
          <th scope="col">recognition</th><th scope="col">basis</th><th scope="col">base_pool</th>
          <th scope="col">marketing</th><th scope="col">sales</th><th scope="col">company</th><th scope="col">規則軌跡</th>
        </tr></thead>
        <tbody>{preview.lines.map(line => <tr key={line.recognition_id}>
          <th scope="row">{line.recognition_id}</th>
          <td>{line.basis.amount} {line.basis.currency}</td>
          <td>{line.base_pool.amount}（rate {line.base_pool_rate}）</td>
          <td>{line.marketing_award.amount}（係數 {line.marketing_age_coefficient}）</td>
          <td>{line.sales_award.amount}</td>
          <td>{line.company_retained.amount}</td>
          <td>{line.rule_trace_codes.join(", ")}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </div>;
}

function PolicyHeading({ side, label }: { side: ComparisonSide; label: string }) {
  return <th scope="col">
    {label} · {side.policy_id} · 政策第 {side.policy_version} 版（資料版 {side.resource_version}）
    <div>{side.state === "draft" ? "草案，尚未核定" : side.state === "approved" ? "已核定" : "已停用"}</div>
    <div>生效範圍 {side.effective_from} 至 {side.effective_until ?? "未設截止"}</div>
    {side.unapproved_assumptions.length > 0 &&
      <div role="alert">未核定假設：{side.unapproved_assumptions.join("、")}</div>}
    <details><summary>政策摘要值</summary>{side.policy_sha256}</details>
  </th>;
}

function Awards({ line }: { line: CommissionLineSnapshot }) {
  return <td>
    <div>獎金池 {line.base_pool.amount}（率 {line.base_pool_rate}）</div>
    <div>行銷 {line.marketing_award.amount}（年期係數 {line.marketing_age_coefficient}）</div>
    <div>業務 {line.sales_award.amount} · 池內公司留存 {line.company_retained.amount}</div>
    <details><summary>計算規則</summary>{line.rule_trace_codes.join("、")}</details>
  </td>;
}

function Comparison({ result }: { result: PolicyComparison }) {
  const { snapshot, a, b, delta } = result;
  return <div aria-live="polite">
    <p>live_payable：否（試算不可付款）。逾期與離職結算規則待核定。</p>
    <p>{snapshot.period_start} 至 {snapshot.period_end}（不含迄日），截止 {snapshot.revenue_cutoff_at}</p>
    <details><summary>共同快照 · {snapshot.rows.length} 筆</summary>{result.basis_sha256}</details>
    <p>分拆差額（B − A，{delta.currency}）行銷 {result.split_delta.marketing_award.amount} · 業務 {result.split_delta.sales_award.amount} · 公司留存 {result.split_delta.company_retained.amount}</p>
    <div className="m12-table-scroll">
      <table>
        <caption>獎金池差額（B − A）{delta.amount} {delta.currency}</caption>
        <thead><tr><th scope="col">共同收入與歸因</th>
          <PolicyHeading side={a} label="A" /><PolicyHeading side={b} label="B" /></tr></thead>
        <tbody>{snapshot.rows.map((row, index) => <tr key={row.recognition_id}>
          <th scope="row">
            已認列未稅淨額 {row.basis.amount} {row.basis.currency} · 第 {row.customer_year} 年
            <div>{row.continuous_auto_renew ? "連續自動續約" : "非連續自動續約"}</div>
            <div>{row.conversion_approved ? "已核定促成" : "無已核定促成"}</div>
            <details><summary>來源與責任證據</summary>
              <div>認列 {row.recognition_id} · {row.occurred_at}</div>
              <div>契約 {row.contract_id} · 客戶 {row.customer_id}</div>
              <div>行銷歸因 {row.marketing_attribution_id ?? "無"}</div>
              <div>轉換 {row.conversion_id ?? "無"} · 業務 {row.salesperson_id ?? "無"}</div>
              <div>維護歸屬 {row.current_owner_id ?? "無"}</div>
            </details>
          </th>
          <Awards line={a.lines[index]!} /><Awards line={b.lines[index]!} />
        </tr>)}</tbody>
        <tfoot><tr><th scope="row">獎金池合計（{delta.currency}）</th>
          <td>{a.control_total.amount}</td><td>{b.control_total.amount}</td></tr></tfoot>
      </table>
    </div>
  </div>;
}
